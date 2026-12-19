// Gửi lại các thao tác đã lưu khi có mạng.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../../core/database/app_database.dart';
import '../../../core/network/dio_client.dart';
import '../../../core/network/network_service.dart';

class SyncEngine {
  static final SyncEngine _instance = SyncEngine._internal();
  // Khởi tạo tiến trình gửi dữ liệu chờ.
  factory SyncEngine() => _instance;

  final Dio _dio = DioClient().dio;
  bool _isSyncing = false;

  // Khởi tạo đối tượng dùng nội bộ.
  SyncEngine._internal();
  // Phản ứng khi thay đổi kết nối mạng.
  void _onNetworkChange() {
    if (NetworkService().isOnline) {
      triggerSync();
    }
  }

  // Khởi tạo các thành phần cần thiết.
  void init() {
    NetworkService().addListener(_onNetworkChange);
    if (NetworkService().isOnline) {
      triggerSync();
    }
  }

  // Giải phóng tài nguyên khi kết thúc vòng đời.
  void dispose() {
    NetworkService().removeListener(_onNetworkChange);
  }

  // Khởi động một lượt đồng bộ khi đủ điều kiện.
  // TRA CỨU | Đồng bộ ngoại tuyến. Bắt đầu gửi thao tác đang chờ.
  Future<void> triggerSync() async {
    if (_isSyncing || !NetworkService().isOnline) return;
    _isSyncing = true;

    try {
      final prefs = await SharedPreferences.getInstance();
      final tenantId = prefs.getString('tenantId') ?? '';
      if (tenantId.isEmpty) {
        _isSyncing = false;
        return;
      }

      final pendingTasks = await AppDatabase.instance.syncQueueDao.getPendingSyncs(tenantId);
      
      final failedWoIds = <String>{};
      for (final task in pendingTasks) {
        // Hàng đợi có thể còn việc của lần đăng nhập trước. Chỉ xử lý dữ liệu đúng doanh nghiệp.
        if (task.tenantId != tenantId) {
          // Tenant isolation: preserve offline tasks for other tenant, do NOT delete!
          continue;
        }
        if (task.status == 'CONFLICT') continue; // Skip conflicted records

        // Dependency management within same Work Order
        String? woId;
        try {
          final payload = jsonDecode(task.payload) as Map<String, dynamic>;
          woId = payload['woId'] as String?;
        } catch (_) {}

        // Nếu bước trước thất bại, hoãn đổi trạng thái để phiếu không đi trước dữ liệu kiểm tra.
        if (woId != null && failedWoIds.contains(woId) && task.actionType == 'UPDATE_STATUS') {
          // Defer status completion until prior tasks for this WO succeed
          continue;
        }

        final bool ok = await _processTask(task);
        if (!ok && woId != null) {
          failedWoIds.add(woId);
        }
      }
    } catch (e) {
      debugPrint('SyncEngine error: $e');
    } finally {
      _isSyncing = false;
    }
  }

  // Đưa tác vụ lỗi vào diện gửi lại.
  // TRA CỨU | Đồng bộ ngoại tuyến. Thử lại các thao tác bị lỗi.
  Future<void> retryFailedTasks() async {
    final prefs = await SharedPreferences.getInstance();
    final tenantId = prefs.getString('tenantId') ?? '';
    await AppDatabase.instance.syncQueueDao.retryFailedTasks(tenantId.isNotEmpty ? tenantId : null);
    await triggerSync();
  }

  // Gửi từng thao tác theo loại dữ liệu.
  // TRA CỨU | Đồng bộ ngoại tuyến. Phân loại thao tác để gọi hàm gửi tương ứng.
  Future<bool> _processTask(SyncQueueEntity task) async {
    try {
      if (task.retryCount >= 3) {
        await _updateTaskStatus(task, 'FAILED');
        return false;
      }

      // Exponential backoff if it's a retry
      if (task.retryCount > 0) {
        final delaySeconds = pow(2, task.retryCount).toInt();
        await Future.delayed(Duration(seconds: delaySeconds));
      }

      await _updateTaskStatus(task, 'IN_PROGRESS');

      final payload = jsonDecode(task.payload) as Map<String, dynamic>;
      final idempotencyKey = task.idempotencyKey ?? '';

      final options = Options(headers: {
        // Giữ nguyên mã của thao tác qua các lần gửi lại để máy chủ nhận biết yêu cầu trùng.
        if (idempotencyKey.isNotEmpty) 'Idempotency-Key': idempotencyKey,
      });

      bool success = false;

      switch (task.actionType) {
        case 'UPDATE_CHECKLIST':
          success = await _syncChecklist(payload, options);
          break;
        case 'DELETE_CHECKLIST':
          success = await _syncDeleteChecklist(payload, options);
          break;
        case 'UPLOAD_PHOTO':
          success = await _syncPhoto(payload, options);
          break;
        case 'UPDATE_STATUS':
          success = await _syncStatus(payload, options);
          break;
        case 'UPDATE_NOTES':
          success = await _syncNotes(payload, options);
          break;
        default:
          debugPrint('Unknown actionType: ${task.actionType}, marking task as FAILED');
          await _updateTaskStatus(task, 'FAILED');
          return false;
      }

      if (success) {
        // Thành công thì xóa khỏi hàng đợi
        await AppDatabase.instance.syncQueueDao.deleteSyncTask(task.id);
        return true;
      } else {
        // If operation returned false, increment retry and update status
        await _handleFailure(task);
        return false;
      }
    } on DioException catch (e) {
      if (e.response?.statusCode == 409) {
        // Xung đột
        await _updateTaskStatus(task, 'CONFLICT');
      } else if (e.response?.statusCode == 400 || e.response?.statusCode == 403 || e.response?.statusCode == 404) {
        // Deterministic error (e.g. invalid status transition, missing notes)
        // No point in retrying automatically
        debugPrint('Sync task failed deterministically: ${e.response?.data}');
        await AppDatabase.instance.syncQueueDao.updateSyncTask(
          task.copyWith(status: 'FAILED', retryCount: 3),
        );
      } else {
        // Lỗi mạng hoặc máy chủ
        await _handleFailure(task);
      }
      return false;
    } catch (e) {
      debugPrint('Sync task failed: $e');
      await _handleFailure(task);
      return false;
    }
  }

  // Đồng bộ việc xóa bước kiểm tra.
  Future<bool> _syncDeleteChecklist(Map<String, dynamic> payload, Options options) async {
    final String woId = payload['woId'];
    final String checklistId = payload['checklistId'];
    final response = await _dio.delete(
      '/api/v1/work-orders/$woId/checklists/$checklistId',
      options: options,
    );
    return response.statusCode == 200 && response.data['success'] == true;
  }

  // Xử lý lỗi khi gửi lại.
  Future<void> _handleFailure(SyncQueueEntity task) async {
    final newRetryCount = task.retryCount + 1;
    final newStatus = newRetryCount >= 3 ? 'FAILED' : 'PENDING';
    await AppDatabase.instance.syncQueueDao.updateSyncTask(
      task.copyWith(status: newStatus, retryCount: newRetryCount),
    );
  }

  // Ghi trạng thái tác vụ vào máy.
  Future<void> _updateTaskStatus(SyncQueueEntity task, String status) async {
    await AppDatabase.instance.syncQueueDao.updateSyncTask(
      task.copyWith(status: status),
    );
  }

  // Đồng bộ kết quả từng bước.
  Future<bool> _syncChecklist(Map<String, dynamic> payload, Options options) async {
    final String woId = payload['woId'];
    final data = <String, dynamic>{
      'itemName': payload['itemName'],
      'isCompleted': payload['isCompleted'] ?? false,
    };
    if (payload.containsKey('id') && payload['id'] != null) data['id'] = payload['id'];
    if (payload.containsKey('actualValue')) data['actualValue'] = payload['actualValue'];
    if (payload.containsKey('inputType')) data['inputType'] = payload['inputType'];
    if (payload.containsKey('expectedValue')) data['expectedValue'] = payload['expectedValue'];
    if (payload.containsKey('isMandatory')) data['isMandatory'] = payload['isMandatory'];

    final response = await _dio.post(
      '/api/v1/work-orders/$woId/checklists',
      data: data,
      options: options,
    );
    return response.statusCode == 200 && response.data['success'] == true;
  }

  // Chuyển ảnh minh chứng lên máy chủ.
  // TRA CỨU | Đồng bộ ngoại tuyến. Gửi ảnh minh chứng đã lưu.
  Future<bool> _syncPhoto(Map<String, dynamic> payload, Options options) async {
    final String woId = payload['woId'];
    final String filePath = payload['filePath'];
    
    final file = File(filePath);
    if (!await file.exists()) {
      debugPrint('Photo sync file not found: $filePath');
      return false; // Do NOT claim success if proof photo is missing!
    }

    final formData = FormData.fromMap({
      'file': await MultipartFile.fromFile(filePath),
    });

    final response = await _dio.post(
      '/api/v1/work-orders/$woId/attachments',
      data: formData,
      options: options,
    );
    return response.statusCode == 200 && response.data['success'] == true;
  }

  // Đồng bộ trạng thái phiếu.
  Future<bool> _syncStatus(Map<String, dynamic> payload, Options options) async {
    final String woId = payload['woId'];
    final data = <String, dynamic>{
      'status': payload['status'],
    };
    if (payload.containsKey('resolutionNotes') && payload['resolutionNotes'] != null) {
      data['resolutionNotes'] = payload['resolutionNotes'];
    }
    if (payload.containsKey('machineState') && payload['machineState'] != null) {
      data['machineState'] = payload['machineState'];
    }
    if (payload.containsKey('postRepairLoadFactor') && payload['postRepairLoadFactor'] != null) {
      data['postRepairLoadFactor'] = payload['postRepairLoadFactor'];
    }
    if (payload.containsKey('postRepairVibration') && payload['postRepairVibration'] != null) {
      data['postRepairVibration'] = payload['postRepairVibration'];
    }
    if (payload.containsKey('postRepairTemperature') && payload['postRepairTemperature'] != null) {
      data['postRepairTemperature'] = payload['postRepairTemperature'];
    }

    final response = await _dio.put(
      '/api/v1/work-orders/$woId/status',
      data: data,
      options: options,
    );
    return response.statusCode == 200 && response.data['success'] == true;
  }

  // Đồng bộ ghi chú xử lý.
  Future<bool> _syncNotes(Map<String, dynamic> payload, Options options) async {
    final String woId = payload['woId'];
    final response = await _dio.put(
      '/api/v1/work-orders/$woId/notes',
      data: {
        'resolutionNotes': payload['notes'],
      },
      options: options,
    );
    return response.statusCode == 200 && response.data['success'] == true;
  }
}
