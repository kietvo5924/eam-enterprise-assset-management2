// Trao đổi phiếu công việc với máy chủ và bộ nhớ cục bộ.
import 'package:path/path.dart' as p;
import 'package:dio/dio.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:uuid/uuid.dart';
import '../../../core/network/dio_client.dart';
import '../models/work_order.dart';
import '../../../core/database/app_database.dart';
import '../../../core/database/database_mapper.dart';
import 'dart:io';
import 'dart:convert';
import 'package:flutter/foundation.dart';
import 'package:drift/drift.dart' as drift;
import 'package:path_provider/path_provider.dart';
import 'package:flutter_cache_manager/flutter_cache_manager.dart';
import '../../../core/network/network_service.dart';
import '../../../core/constants/api_constants.dart';

class WorkOrderService {
  final Dio _dio = DioClient().dio;
  bool _isSyncingAssets = false;
  bool _isSyncingWos = false;

  // Nhận diện lỗi khó khắc phục bằng cách gửi lại cùng dữ liệu.
  bool _isDeterministicError(dynamic e) {
    if (e is DioException) {
      return e.response?.statusCode == 400 ||
          e.response?.statusCode == 403 ||
          e.response?.statusCode == 404;
    }
    return false;
  }

  // Làm mới danh sách máy trong nền.
  Future<void> syncAssetsInBackground() async {
    if (_isSyncingAssets) return;
    _isSyncingAssets = true;
    try {
      final prefs = await SharedPreferences.getInstance();
      final tenantId = prefs.getString('tenantId') ?? '';
      if (tenantId.isEmpty) return;

      int page = 0;
      bool hasNext = true;
      while (hasNext) {
        if (page > 50) break; // Defensive max limit
        final response = await _dio.get(
          '/api/v1/assets',
          queryParameters: {
            'page': page,
            'size': 100, // chunking
          },
        );
        if (response.statusCode == 200 && response.data['success'] == true) {
          final data = response.data['data'];
          if (data == null) break;
          final List<dynamic> content = data['content'] ?? [];
          final isLast = data['last'] as bool? ?? true;

          final entities = content
              .map(
                (e) => DatabaseMapper.toAssetEntity(
                  e as Map<String, dynamic>,
                  tenantId,
                ),
              )
              .whereType<AssetEntity>()
              .toList();
          if (entities.isNotEmpty) {
            await AppDatabase.instance.assetDao.insertAllAssets(entities);
          }

          hasNext = !isLast;
          page++;
        } else {
          hasNext = false;
        }
      }
    } catch (e) {
      debugPrint('syncAssetsInBackground error: $e');
    } finally {
      _isSyncingAssets = false;
    }
  }

  // Lấy danh sách thiết bị.
  Future<List<Map<String, dynamic>>> getAssets() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final tenantId = prefs.getString('tenantId') ?? '';

      var assets = await AppDatabase.instance.assetDao.getAllAssets(tenantId);

      // Nếu trống thì yêu cầu đồng bộ và chờ
      if (assets.isEmpty) {
        await syncAssetsInBackground();
        assets = await AppDatabase.instance.assetDao.getAllAssets(tenantId);
      } else {
        // Otherwise sync in background without awaiting
        syncAssetsInBackground();
      }

      return assets.map((e) => DatabaseMapper.fromAssetEntity(e)).toList();
    } catch (e) {
      // Phương án dự phòng
    }
    return [];
  }

  // Tra máy theo mã vừa quét.
  // TRA CỨU | Tra cứu tài sản bằng mã QR.
  Future<Map<String, dynamic>?> getAssetByQrCode(String qrCode) async {
    if (qrCode.trim().isEmpty) return null;
    try {
      final prefs = await SharedPreferences.getInstance();
      final tenantId = prefs.getString('tenantId') ?? '';

      // Thử đọc bộ nhớ đệm cục bộ trước
      if (tenantId.isNotEmpty) {
        final localAsset = await AppDatabase.instance.assetDao.getAssetByQrCode(
          qrCode,
          tenantId,
        );
        if (localAsset != null) {
          // Trigger async update but return fast cache
          final encodedQr = Uri.encodeComponent(qrCode);
          _dio
              .get('/api/v1/assets/qr/$encodedQr')
              .then((res) {
                if (res.statusCode == 200 && res.data['success'] == true) {
                  final entity = DatabaseMapper.toAssetEntity(
                    res.data['data'],
                    tenantId,
                  );
                  if (entity != null) {
                    AppDatabase.instance.assetDao.insertOrUpdateAsset(entity);
                  }
                }
              })
              .catchError((_) {});
          return DatabaseMapper.fromAssetEntity(localAsset);
        }
      }

      // API dự phòng
      final encodedQr = Uri.encodeComponent(qrCode);
      final response = await _dio.get('/api/v1/assets/qr/$encodedQr');
      if (response.statusCode == 200 && response.data['success'] == true) {
        final assetData = response.data['data'] as Map<String, dynamic>?;
        if (assetData == null) return null;

        // Lưu vào bộ nhớ đệm
        if (tenantId.isNotEmpty && assetData.isNotEmpty) {
          final entity = DatabaseMapper.toAssetEntity(assetData, tenantId);
          if (entity != null) {
            await AppDatabase.instance.assetDao.insertOrUpdateAsset(entity);
          }
        }
        return assetData;
      }
    } catch (e) {
      if (e is DioException) {
        if (e.response?.statusCode == 404 || e.response?.statusCode == 400) {
          return null;
        }
        // Tiếp tục sang bước sau
      }
      // Tiếp tục sang bước sau
    }
    return null;
  }

  // Tạo phiếu từ điện thoại.
  // TRA CỨU | Tạo phiếu công việc trên điện thoại.
  Future<bool> createWorkOrder(Map<String, dynamic> data) async {
    try {
      final response = await _dio.post('/api/v1/work-orders', data: data);
      return response.statusCode == 201 || response.statusCode == 200;
    } catch (e) {
      return false;
    }
  }

  // Làm mới phiếu trong nền.
  Future<void> syncWorkOrdersInBackground() async {
    if (_isSyncingWos) return;
    _isSyncingWos = true;
    try {
      final prefs = await SharedPreferences.getInstance();
      final myUsername = prefs.getString('username') ?? '';
      final tenantId = prefs.getString('tenantId') ?? '';
      if (myUsername.isEmpty || tenantId.isEmpty) return;

      int page = 0;
      bool hasNext = true;
      List<String> remoteIds = [];

      bool isTruncated = false;

      while (hasNext) {
        if (page > 50) {
          isTruncated = true;
          break;
        }
        final response = await _dio.get(
          '/api/v1/work-orders',
          queryParameters: {'page': page, 'size': 100, 'assignedTo': 'me'},
        );

        if (response.statusCode == 200 && response.data['success'] == true) {
          final data = response.data['data'];
          if (data == null) break;
          final List<dynamic> content = data['content'] ?? [];
          final isLast = data['last'] as bool? ?? true;

          final allWos = content
              .map((json) => WorkOrder.fromJson(json as Map<String, dynamic>))
              .toList();
          final filteredWos = allWos
              .where((wo) => wo.assigneeUsername == myUsername)
              .toList();

          if (filteredWos.isNotEmpty) {
            remoteIds.addAll(filteredWos.map((e) => e.id));

            // Do NOT overwrite local DB if there are pending sync tasks for a WO
            final pendingTasks = await AppDatabase.instance.syncQueueDao
                .getPendingSyncs();
            final pendingWoIds = pendingTasks
                .map((t) {
                  try {
                    final payload = jsonDecode(t.payload);
                    return payload['woId'] as String?;
                  } catch (_) {
                    return null;
                  }
                })
                .where((id) => id != null)
                .toSet();

            final safeToUpdateWos = filteredWos
                .where((wo) => !pendingWoIds.contains(wo.id))
                .toList();

            final entities = safeToUpdateWos
                .map((wo) => DatabaseMapper.toWorkOrderEntity(wo, tenantId))
                .toList();
            await AppDatabase.instance.workOrderDao.insertAllWorkOrders(
              entities,
            );

            // Precache attachments for offline viewing
            for (var wo in safeToUpdateWos) {
              for (var att in wo.attachments) {
                if (!att.isLocal) {
                  String imageUrl = ApiConstants.resolveAttachmentUrl(att.fileUrl);
                  // Silent download without awaiting so it doesn't block sync
                  // ignore: invalid_return_type_for_catch_error
                  DefaultCacheManager()
                      .downloadFile(imageUrl)
                      .catchError(
                        // ignore: invalid_return_type_for_catch_error
                        (_) => DefaultCacheManager().getFileFromCache(imageUrl),
                      );
                }
              }
            }
          }

          hasNext = !isLast;
          page++;
        } else {
          hasNext = false;
        }
      }

      // Dọn các phiếu công việc đã cũ
      if (!isTruncated) {
        await AppDatabase.instance.workOrderDao.deleteStaleWorkOrders(
          remoteIds,
          myUsername,
          tenantId,
        );
      }
    } catch (e) {
      debugPrint('syncWorkOrdersInBackground error: $e');
    } finally {
      _isSyncingWos = false;
    }
  }

  // Đọc các phiếu của người dùng.
  Future<Map<String, dynamic>> getMyWorkOrders({
    int page = 0,
    int size = 20,
  }) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final tenantId = prefs.getString('tenantId') ?? '';

      final response = await _dio.get(
        '/api/v1/work-orders',
        queryParameters: {'page': page, 'size': size, 'assignedTo': 'me'},
      );

      if (response.statusCode == 200 && response.data['success'] == true) {
        final data = response.data['data'];
        final content = data?['content'] as List<dynamic>? ?? [];
        final last = data?['last'] as bool? ?? true;

        final allWos = content
            .map((json) => WorkOrder.fromJson(json as Map<String, dynamic>))
            .toList();
        final filteredWos = allWos;

        // Caching is handled by syncWorkOrdersInBackground for full sync
        // But we can also insert these just in case
        if (tenantId.isNotEmpty && filteredWos.isNotEmpty) {
          final entities = filteredWos
              .map((wo) => DatabaseMapper.toWorkOrderEntity(wo, tenantId))
              .toList();
          await AppDatabase.instance.workOrderDao.insertAllWorkOrders(entities);
        }

        return {'data': filteredWos, 'last': last};
      }
      return {'data': <WorkOrder>[], 'last': true};
    } catch (e) {
      // Fallback to local DB if network error
      try {
        final prefs = await SharedPreferences.getInstance();
        final myUsername = prefs.getString('username') ?? '';
        final tenantId = prefs.getString('tenantId') ?? '';
        if (myUsername.isNotEmpty && tenantId.isNotEmpty) {
          final entities = await AppDatabase.instance.workOrderDao
              .getMyWorkOrders(myUsername, tenantId);
          var wos = entities
              .map((e) => DatabaseMapper.fromWorkOrderEntity(e))
              .toList();

          // Phân trang trên thiết bị
          int start = page * size;
          int end = start + size;
          if (start >= wos.length) return {'data': <WorkOrder>[], 'last': true};
          if (end > wos.length) end = wos.length;

          return {'data': wos.sublist(start, end), 'last': end >= wos.length};
        }
      } catch (dbError) {
        // Bỏ qua lỗi cơ sở dữ liệu
      }
      return {'data': <WorkOrder>[], 'last': true};
    }
  }

  // Hàm dành riêng cho Mobile (Lọc theo user và bỏ qua CANCELED/COMPLETED)
  // Lấy phiếu cho trang chính của điện thoại.
  Future<List<WorkOrder>> getMobileHomeWorkOrders() async {
    try {
      syncWorkOrdersInBackground();
      final prefs = await SharedPreferences.getInstance();
      final myUsername = prefs.getString('username') ?? '';
      final tenantId = prefs.getString('tenantId') ?? '';
      if (myUsername.isNotEmpty && tenantId.isNotEmpty) {
        final entities = await AppDatabase.instance.workOrderDao.getMyWorkOrders(myUsername, tenantId);
        return entities
            .map((e) => DatabaseMapper.fromWorkOrderEntity(e))
            .where((wo) => wo.status != 'COMPLETED' && wo.status != 'CANCELLED' && wo.status != 'CANCELED')
            .toList();
      }
      return [];
    } catch (e) {
      return [];
    }
  }

  // Tìm phiếu đã lưu theo mã.
  Future<WorkOrder?> getWorkOrderById(String id) async {
    try {
      // Priority 1: If there are pending sync tasks for this WO, the local DB has the latest un-synced state.
      // We must NOT fetch from the server, otherwise we will overwrite the UI with stale data.
      final prefs = await SharedPreferences.getInstance();
      final tenantId = prefs.getString('tenantId') ?? '';
      final pendingTasks = await AppDatabase.instance.syncQueueDao
          .getPendingSyncs();
      final hasPendingForThisWO = pendingTasks.any((t) {
        if (tenantId.isNotEmpty && t.tenantId != tenantId) return false;
        try {
          final payload = jsonDecode(t.payload);
          return payload['woId'] == id;
        } catch (_) {
          return false;
        }
      });

      if (hasPendingForThisWO) {
        debugPrint('WO $id has pending sync tasks. Serving from local DB.');
        final entity = await AppDatabase.instance.workOrderDao.getWorkOrderById(
          id,
        );
        if (entity != null) return DatabaseMapper.fromWorkOrderEntity(entity);
      }

      // Ưu tiên 2. Lấy từ máy chủ
      final response = await _dio.get('/api/v1/work-orders/$id');
      if (response.statusCode == 200 && response.data['success'] == true) {
        final wo = WorkOrder.fromJson(response.data['data']);
        // Cache the latest server version if no pending mutations
        final prefs = await SharedPreferences.getInstance();
        final tenantId = prefs.getString('tenantId') ?? '';
        await AppDatabase.instance.workOrderDao.insertOrUpdateWorkOrder(
          DatabaseMapper.toWorkOrderEntity(wo, tenantId),
        );
        return wo;
      }
      return null;
    } catch (e) {
      // Ưu tiên 3. Dùng dữ liệu ngoại tuyến
      try {
        final entity = await AppDatabase.instance.workOrderDao.getWorkOrderById(
          id,
        );
        if (entity != null) {
          return DatabaseMapper.fromWorkOrderEntity(entity);
        }
      } catch (dbError) {
        // Bỏ qua lỗi cơ sở dữ liệu
      }
      return null;
    }
  }

  // Ghi thay đổi phiếu vào máy.
  Future<void> _updateLocalWorkOrder(String woId) async {
    try {
      final wo = await getWorkOrderById(woId);
      if (wo != null) {
        final prefs = await SharedPreferences.getInstance();
        final tenantId = prefs.getString('tenantId') ?? '';
        if (tenantId.isNotEmpty) {
          final entity = DatabaseMapper.toWorkOrderEntity(wo, tenantId);
          await AppDatabase.instance.workOrderDao.insertOrUpdateWorkOrder(
            entity,
          );
        }
      }
    } catch (e) {
      // Bỏ qua
    }
  }

  // Cập nhật một bước kiểm tra.
  // TRA CỨU | Cập nhật một bước kiểm tra của phiếu công việc.
  Future<bool> updateChecklist(
    String woId,
    String itemName,
    bool isCompleted, [
    String? actualValue,
    String? inputType,
    String? expectedValue,
    bool? isMandatory,
    String? checklistId,
    String? stage,
  ]) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final tenantId = prefs.getString('tenantId') ?? '';
      bool apiSuccess = false;

      // Có mạng mới thử gửi ngay. Nếu không gửi được, cần phân biệt lỗi dữ liệu với mất kết nối.
      if (NetworkService().isOnline) {
        try {
          final payload = <String, dynamic>{
            if (checklistId != null && checklistId.isNotEmpty) 'id': checklistId,
            'itemName': itemName,
            'isCompleted': isCompleted,
            if (actualValue != null) 'actualValue': actualValue,
            if (inputType != null) 'inputType': inputType,
            if (expectedValue != null) 'expectedValue': expectedValue,
            if (isMandatory != null) 'isMandatory': isMandatory,
            if (stage != null) 'stage': stage,
          };
          final response = await _dio.post(
            '/api/v1/work-orders/$woId/checklists',
            data: payload,
          );
          if (response.statusCode == 200 && response.data['success'] == true) {
            apiSuccess = true;
          }
        } catch (e) {
          if (_isDeterministicError(e)) return false;
          debugPrint('updateChecklist API failed: $e, falling back to offline');
        }
      }

      if (apiSuccess) {
        _updateLocalWorkOrder(woId);
        return true;
      } else {
        final payload = jsonEncode({
          'woId': woId,
          if (checklistId != null && checklistId.isNotEmpty) 'id': checklistId,
          'itemName': itemName,
          'isCompleted': isCompleted,
          if (actualValue != null) 'actualValue': actualValue,
          if (inputType != null) 'inputType': inputType,
          if (expectedValue != null) 'expectedValue': expectedValue,
          if (isMandatory != null) 'isMandatory': isMandatory,
          if (stage != null) 'stage': stage,
        });
        await AppDatabase.instance.transaction(() async {
          final existingTasks = await (AppDatabase.instance.select(AppDatabase.instance.syncQueues)
            ..where((t) => t.actionType.equals('UPDATE_CHECKLIST') & t.tenantId.equals(tenantId))).get();
          SyncQueueEntity? matchingTask;
          for (final t in existingTasks) {
            try {
              // Chỉ gộp task ở trạng thái PENDING hoặc FAILED; không thay đổi payload của task IN_PROGRESS
              if (t.status != 'PENDING' && t.status != 'FAILED') continue;

              final p = jsonDecode(t.payload) as Map<String, dynamic>;
              final sameWo = p['woId'] == woId;
              if (!sameWo) continue;

              final bool hasId = checklistId != null && checklistId.isNotEmpty;
              final bool taskHasId = p['id'] != null && (p['id'] as String).isNotEmpty;
              final bool isSameItem;
              if (hasId) {
                // Bắt buộc so khớp ID chính xác khi có checklistId, chống gộp nhầm 2 checklist trùng tên
                isSameItem = taskHasId && p['id'] == checklistId;
              } else {
                isSameItem = !taskHasId && p['itemName'] == itemName;
              }

              if (isSameItem) {
                matchingTask = t;
                break;
              }
            } catch (_) {}
          }

          if (matchingTask != null) {
            final existingKey = matchingTask.idempotencyKey;
            await AppDatabase.instance.syncQueueDao.updateSyncTask(
              matchingTask.copyWith(
                payload: payload,
                status: 'PENDING',
                retryCount: 0,
                idempotencyKey: (existingKey != null && existingKey.isNotEmpty)
                    ? drift.Value(existingKey)
                    : drift.Value(const Uuid().v4()),
              ),
            );
          } else {
            await AppDatabase.instance.syncQueueDao.addSyncTask(
              SyncQueuesCompanion.insert(
                actionType: 'UPDATE_CHECKLIST',
                payload: payload,
                tenantId: tenantId,
                idempotencyKey: drift.Value(const Uuid().v4()),
              ),
            );
          }
          final wo = await AppDatabase.instance.workOrderDao.getWorkOrderById(
            woId,
          );
          if (wo != null) {
            List<dynamic> checklists = List.from(wo.checklists);
            bool found = false;
            for (var i = 0; i < checklists.length; i++) {
              var item = checklists[i];
              final bool matchesId = checklistId != null && checklistId.isNotEmpty && item['id'] == checklistId;
              final bool matchesName = (checklistId == null || checklistId.isEmpty) && item['itemName'] == itemName;
              if (matchesId || matchesName) {
                item = Map<String, dynamic>.from(item);
                item['completed'] = isCompleted;
                if (actualValue != null) item['actualValue'] = actualValue;
                if (inputType != null) item['inputType'] = inputType;
                if (expectedValue != null) item['expectedValue'] = expectedValue;
                if (isMandatory != null) item['isMandatory'] = isMandatory;
                if (stage != null) item['stage'] = stage;
                checklists[i] = item;
                found = true;
                break;
              }
            }
            if (!found) {
              checklists.add({
                'itemName': itemName,
                'completed': isCompleted,
                if (actualValue != null) 'actualValue': actualValue,
                if (inputType != null) 'inputType': inputType,
                if (expectedValue != null) 'expectedValue': expectedValue,
                if (isMandatory != null) 'isMandatory': isMandatory,
                if (stage != null) 'stage': stage,
              });
            }
            await AppDatabase.instance.workOrderDao.insertOrUpdateWorkOrder(
              wo.copyWith(checklists: checklists),
            );
          }
        });
        return true;
      }
    } catch (e) {
      return false;
    }
  }

  // Gửi tệp đính kèm phiếu.
  // TRA CỨU | Tải tệp minh chứng lên phiếu công việc.
  Future<bool> uploadAttachment(String woId, String filePath) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final tenantId = prefs.getString('tenantId') ?? '';
      bool apiSuccess = false;

      if (NetworkService().isOnline) {
        try {
          final formData = FormData.fromMap({
            'file': await MultipartFile.fromFile(filePath),
          });
          final response = await _dio.post(
            '/api/v1/work-orders/$woId/attachments',
            data: formData,
          );
          if (response.statusCode == 200 && response.data['success'] == true) {
            apiSuccess = true;
            final attData = response.data['data'];
            final woEntity = await AppDatabase.instance.workOrderDao.getWorkOrderById(woId);
            if (woEntity != null && attData != null) {
              List<dynamic> attachments = List.from(woEntity.attachments);
              final attId = attData['id'];
              final fileUrl = attData['fileUrl'] ?? attData['file_url'];
              final existingIndex = attachments.indexWhere((a) =>
                  (attId != null && a['id'] == attId) ||
                  (fileUrl != null && a['fileUrl'] == fileUrl));
              final itemMap = {
                'id': attId,
                'fileUrl': fileUrl,
                'fileName': attData['fileName'] ?? attData['file_name'],
                'fileType': attData['fileType'] ?? attData['file_type'],
                'fileSize': attData['fileSize'] ?? attData['file_size'],
                'isLocal': false,
              };
              if (existingIndex >= 0) {
                attachments[existingIndex] = itemMap;
              } else {
                attachments.add(itemMap);
              }
              await AppDatabase.instance.workOrderDao.insertOrUpdateWorkOrder(
                woEntity.copyWith(attachments: attachments),
              );
            }
          }
        } catch (e) {
          if (_isDeterministicError(e)) return false;
          debugPrint(
            'uploadAttachment API failed: $e, falling back to offline',
          );
        }
      }

      if (apiSuccess) {
        return true;
      } else {
        // Lưu tệp an toàn vào bộ nhớ đệm
        final appDir = await getApplicationDocumentsDirectory();
        final fileName = '${const Uuid().v4()}_${p.basename(filePath)}';
        final localFile = File(filePath);
        final savedImage = await localFile.copy('${appDir.path}/$fileName');
        final safePath = savedImage.path;

        final payload = jsonEncode({'woId': woId, 'filePath': safePath});
        await AppDatabase.instance.syncQueueDao.addSyncTask(
          SyncQueuesCompanion.insert(
            actionType: 'UPLOAD_PHOTO',
            payload: payload,
            tenantId: tenantId,
            idempotencyKey: drift.Value(const Uuid().v4()),
          ),
        );

        final wo = await AppDatabase.instance.workOrderDao.getWorkOrderById(
          woId,
        );
        if (wo != null) {
          List<dynamic> attachments = List.from(wo.attachments);
          final existingLocalIndex =
              attachments.indexWhere((a) => a['fileUrl'] == safePath);
          if (existingLocalIndex < 0) {
            attachments.add({
              'fileUrl': safePath,
              'fileName': fileName,
              'isLocal': true,
            });
            await AppDatabase.instance.workOrderDao.insertOrUpdateWorkOrder(
              wo.copyWith(attachments: attachments),
            );
          }
          return true;
        }
        return false;
      }
    } catch (e) {
      return false;
    }
  }

  // Chuyển trạng thái phiếu.
  Future<bool> updateStatus(
    String woId,
    String status, {
    String? resolutionNotes,
    String? machineState,
    double? loadFactor,
    double? postRepairVibration,
    double? postRepairTemperature,
    Map<String, dynamic>? bleVerificationData,
    bool? isLocationVerified,
    int? rssi,
  }) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final tenantId = prefs.getString('tenantId') ?? '';
      bool apiSuccess = false;

      // Local Validation for COMPLETED status
      if (status == 'COMPLETED') {
        final wo = await AppDatabase.instance.workOrderDao.getWorkOrderById(
          woId,
        );
        if (wo != null) {
          bool missingMandatory = false;
          for (var item in wo.checklists) {
            final isMandatory = item['isMandatory'] == true || item['is_mandatory'] == true;
            if (isMandatory) {
              final isCompleted = item['completed'] == true;
              final inputType = item['inputType'] ?? item['input_type'] ?? 'PASS_FAIL';
              final actualValue = (item['actualValue'] ?? item['actual_value'] ?? '').toString().trim().replaceAll(',', '.');
              if (!isCompleted) {
                missingMandatory = true;
                break;
              }
              if (inputType == 'NUMBER' && (actualValue.isEmpty || double.tryParse(actualValue) == null)) {
                missingMandatory = true;
                break;
              }
            }
          }
          final hasAttachments = wo.attachments.isNotEmpty;
          if (missingMandatory || !hasAttachments) {
            debugPrint(
              'Local validation failed: Missing attachments or incomplete mandatory checklists/measurements.',
            );
            return false;
          }
        }
      }

      if (NetworkService().isOnline) {
        try {
          final putData = <String, dynamic>{'status': status};
          if (resolutionNotes != null && resolutionNotes.trim().isNotEmpty) {
            putData['resolutionNotes'] = resolutionNotes.trim();
          }
          if (machineState != null && machineState.trim().isNotEmpty) {
            putData['machineState'] = machineState.trim();
          }
          if (loadFactor != null) {
            putData['postRepairLoadFactor'] = loadFactor;
          }
          if (postRepairVibration != null) {
            putData['postRepairVibration'] = postRepairVibration;
          }
          if (postRepairTemperature != null) {
            putData['postRepairTemperature'] = postRepairTemperature;
          }
          if (bleVerificationData != null) {
            putData['bleVerificationData'] = bleVerificationData;
          }
          if (isLocationVerified != null) {
            putData['isLocationVerified'] = isLocationVerified;
          }
          if (rssi != null) {
            putData['rssi'] = rssi;
          }

          final response = await _dio.put(
            '/api/v1/work-orders/$woId/status',
            data: putData,
          );
          if (response.statusCode == 200 && response.data['success'] == true) {
            apiSuccess = true;
          }
        } catch (e) {
          if (_isDeterministicError(e)) return false;
          debugPrint('updateStatus API failed: $e, falling back to offline');
        }
      }

      if (apiSuccess) {
        _updateLocalWorkOrder(woId);
        return true;
      } else {
        final Map<String, dynamic> statusPayload = {
          'woId': woId,
          'status': status,
          if (resolutionNotes != null && resolutionNotes.trim().isNotEmpty)
            'resolutionNotes': resolutionNotes.trim(),
          if (machineState != null && machineState.trim().isNotEmpty)
            'machineState': machineState.trim(),
          if (loadFactor != null)
            'postRepairLoadFactor': loadFactor,
          if (postRepairVibration != null)
            'postRepairVibration': postRepairVibration,
          if (postRepairTemperature != null)
            'postRepairTemperature': postRepairTemperature,
        };
        final payload = jsonEncode(statusPayload);
        await AppDatabase.instance.syncQueueDao.addSyncTask(
          SyncQueuesCompanion.insert(
            actionType: 'UPDATE_STATUS',
            payload: payload,
            tenantId: tenantId,
            idempotencyKey: drift.Value(const Uuid().v4()),
          ),
        );
        final wo = await AppDatabase.instance.workOrderDao.getWorkOrderById(
          woId,
        );
        if (wo != null) {
          await AppDatabase.instance.workOrderDao.insertOrUpdateWorkOrder(
            wo.copyWith(
              status: status,
              resolutionNotes: resolutionNotes != null && resolutionNotes.trim().isNotEmpty
                  ? drift.Value(resolutionNotes.trim())
                  : const drift.Value.absent(),
            ),
          );
          return true;
        }
        return false;
      }
    } catch (e) {
      return false;
    }
  }

  // Gửi yêu cầu phân công lại.
  Future<bool> requestReassignment(String woId, {required String reason}) async {
    try {
      if (NetworkService().isOnline) {
        final response = await _dio.post(
          '/api/v1/work-orders/$woId/request-reassignment',
          data: {'reason': reason},
        );
        if (response.statusCode == 200 && response.data['success'] == true) {
          _updateLocalWorkOrder(woId);
          return true;
        }
      }
      return false;
    } catch (e) {
      debugPrint('requestReassignment failed: $e');
      return false;
    }
  }

  // Lưu ghi chú xử lý.
  Future<bool> updateNotes(String woId, String notes) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final tenantId = prefs.getString('tenantId') ?? '';
      bool apiSuccess = false;

      if (NetworkService().isOnline) {
        try {
          final response = await _dio.put(
            '/api/v1/work-orders/$woId/notes',
            data: {'resolutionNotes': notes},
          );
          if (response.statusCode == 200 && response.data['success'] == true) {
            apiSuccess = true;
          }
        } catch (e) {
          if (_isDeterministicError(e)) return false;
          debugPrint('updateNotes API failed: $e, falling back to offline');
        }
      }

      if (apiSuccess) {
        _updateLocalWorkOrder(woId);
        return true;
      } else {
        final payload = jsonEncode({'woId': woId, 'notes': notes});
        await AppDatabase.instance.transaction(() async {
          final existingNotesTasks = await (AppDatabase.instance.select(AppDatabase.instance.syncQueues)
            ..where((t) => t.actionType.equals('UPDATE_NOTES') & t.tenantId.equals(tenantId))).get();
          SyncQueueEntity? matchingNotesTask;
          for (final t in existingNotesTasks) {
            try {
              if (t.status != 'PENDING' && t.status != 'FAILED') continue;
              final p = jsonDecode(t.payload) as Map<String, dynamic>;
              if (p['woId'] == woId) {
                matchingNotesTask = t;
                break;
              }
            } catch (_) {}
          }

          if (matchingNotesTask != null) {
            final existingKey = matchingNotesTask.idempotencyKey;
            await AppDatabase.instance.syncQueueDao.updateSyncTask(
              matchingNotesTask.copyWith(
                payload: payload,
                status: 'PENDING',
                retryCount: 0,
                idempotencyKey: (existingKey != null && existingKey.isNotEmpty)
                    ? drift.Value(existingKey)
                    : drift.Value(const Uuid().v4()),
              ),
            );
          } else {
            await AppDatabase.instance.syncQueueDao.addSyncTask(
              SyncQueuesCompanion.insert(
                actionType: 'UPDATE_NOTES',
                payload: payload,
                tenantId: tenantId,
                idempotencyKey: drift.Value(const Uuid().v4()),
              ),
            );
          }
          final wo = await AppDatabase.instance.workOrderDao.getWorkOrderById(
            woId,
          );
          if (wo != null) {
            await AppDatabase.instance.workOrderDao.insertOrUpdateWorkOrder(
              wo.copyWith(resolutionNotes: drift.Value(notes)),
            );
          }
        });
        return true;
      }
    } catch (e) {
      return false;
    }
  }

  // Xóa bước khỏi phiếu.
  Future<bool> deleteChecklist(String woId, String checklistId) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final tenantId = prefs.getString('tenantId') ?? '';
      bool apiSuccess = false;

      if (NetworkService().isOnline) {
        try {
          final response = await _dio.delete(
            '/api/v1/work-orders/$woId/checklists/$checklistId',
          );
          if (response.statusCode == 200 && response.data['success'] == true) {
            apiSuccess = true;
          }
        } catch (e) {
          if (_isDeterministicError(e)) return false;
          debugPrint('deleteChecklist API failed: $e, falling back to offline');
        }
      }

      if (apiSuccess) {
        _updateLocalWorkOrder(woId);
        return true;
      } else {
        final payload = jsonEncode({'woId': woId, 'checklistId': checklistId});
        await AppDatabase.instance.syncQueueDao.addSyncTask(
          SyncQueuesCompanion.insert(
            actionType: 'DELETE_CHECKLIST',
            payload: payload,
            tenantId: tenantId,
            idempotencyKey: drift.Value(const Uuid().v4()),
          ),
        );

        final wo = await AppDatabase.instance.workOrderDao.getWorkOrderById(
          woId,
        );
        if (wo != null) {
          List<dynamic> checklists = List.from(wo.checklists);
          checklists.removeWhere(
            (item) =>
                item['id'] == checklistId || item['itemName'] == checklistId,
          ); // Fallback to itemName if id is missing locally
          await AppDatabase.instance.workOrderDao.insertOrUpdateWorkOrder(
            wo.copyWith(checklists: checklists),
          );
          return true;
        }
        return false;
      }
    } catch (e) {
      return false;
    }
  }

  // Ghi chỉ số đo của thiết bị.
  Future<bool> logMeterReading(
    String assetId,
    Map<String, dynamic> data,
  ) async {
    try {
      if (NetworkService().isOnline) {
        final response = await _dio.post(
          '/api/v1/assets/$assetId/meter-readings',
          data: data,
        );
        return response.statusCode == 201 || response.statusCode == 200;
      }
      return false; // For now, we don't support offline meter reading logging
    } catch (e) {
      debugPrint('logMeterReading API failed: $e');
      return false;
    }
  }

  // Gửi báo cáo sự cố.
  Future<bool> reportIncident(
    String woId, {
    required String description,
    String proposedAction = 'CORE_REPLACEMENT',
    String priority = 'HIGH',
  }) async {
    try {
      if (NetworkService().isOnline) {
        final response = await _dio.post(
          '/api/v1/work-orders/$woId/report-incident/',
          data: {
            'description': description,
            'proposed_action': proposedAction,
            'priority': priority,
          },
        );
        return response.statusCode == 200 && response.data['success'] == true;
      }
      return false;
    } catch (e) {
      debugPrint('reportIncident API error: $e');
      return false;
    }
  }

  // Ghi nhận có mặt tại hiện trường.
  // TRA CỨU | Chấm công tại hiện trường trên điện thoại.
  Future<Map<String, dynamic>?> checkIn({
    required String workOrderId,
    String? faceImageBase64,
    List<double>? liveEmbedding,
    int? rssi,
    String? bleBeaconId,
  }) async {
    try {
      final response = await _dio.post(
        '/api/v1/attendance/check-in/',
        data: {
          'workOrderId': workOrderId,
          if (faceImageBase64 != null) 'faceImageBase64': faceImageBase64,
          if (liveEmbedding != null) 'liveEmbedding': liveEmbedding,
          if (rssi != null) 'rssi': rssi,
          if (bleBeaconId != null) 'bleBeaconId': bleBeaconId,
        },
      );
      if (response.statusCode == 200 && response.data['success'] == true) {
        await _updateLocalWorkOrder(workOrderId);
        return response.data['data'] as Map<String, dynamic>?;
      }
      return null;
    } on DioException catch (dioErr) {
      final serverMsg = dioErr.response?.data?['error'] ?? dioErr.response?.data?['message'];
      debugPrint('checkIn DioException: ');
      throw Exception(serverMsg ?? 'Lỗi xác thực ()');
    } catch (e) {
      debugPrint('checkIn API error: ');
      rethrow;
    }
  }
  // Kiểm tra hiện diện trước khi tiếp tục.
  // TRA CỨU | Xác minh hiện diện của kỹ thuật viên.
  Future<Map<String, dynamic>?> verifyPresence({
    required String workOrderId,
    int? rssi,
    String? bleBeaconId,
  }) async {
    try {
      final response = await _dio.post(
        '/api/v1/attendance/verify-presence/',
        data: {
          'workOrderId': workOrderId,
          if (rssi != null) 'rssi': rssi,
          if (bleBeaconId != null) 'bleBeaconId': bleBeaconId,
        },
      );
      if (response.statusCode == 200 && response.data['success'] == true) {
        return response.data['data'] as Map<String, dynamic>?;
      }
      return null;
    } catch (e) {
      debugPrint('verifyPresence API error: $e');
      return null;
    }
  }
}
