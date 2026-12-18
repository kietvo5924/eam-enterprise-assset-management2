// Trạng thái danh sách phiếu của người dùng.
import 'dart:async';
import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';
import '../models/work_order.dart';
import '../services/work_order_service.dart';
import '../../../core/database/app_database.dart';
import '../../../core/database/database_mapper.dart';
class WorkOrderProvider extends ChangeNotifier {
  final WorkOrderService _service = WorkOrderService();

  List<WorkOrder> _homeWorkOrders = [];
  // Lấy phiếu cho trang chính.
  List<WorkOrder> get homeWorkOrders => _homeWorkOrders;

  int _homeCompletedCount = 0;
  // Đếm phiếu đã hoàn thành trên trang chính.
  int get homeCompletedCount => _homeCompletedCount;

  int _homeTotalCount = 0;
  // Đếm tổng phiếu trên trang chính.
  int get homeTotalCount => _homeTotalCount;

  List<WorkOrder> _myWorkOrders = [];
  // Lấy các phiếu được giao.
  List<WorkOrder> get myWorkOrders => _myWorkOrders;

  bool _isLoadingHome = false;
  // Kiểm tra trang chính đang tải.
  bool get isLoadingHome => _isLoadingHome;

  bool _isLoadingList = false;
  // Kiểm tra danh sách đang tải.
  bool get isLoadingList => _isLoadingList;

  StreamSubscription<List<WorkOrderEntity>>? _homeSub;

  // Giải phóng tài nguyên khi kết thúc vòng đời.
  @override
  void dispose() {
    _homeSub?.cancel();
    super.dispose();
  }

  // Nạp các phiếu trên trang chính.
  Future<void> fetchHomeWorkOrders() async {
    _isLoadingHome = true;
    // Removed notifyListeners() to prevent blocking UI during background sync

    try {
      final prefs = await SharedPreferences.getInstance();
      final myUsername = prefs.getString('username') ?? '';
      final tenantId = prefs.getString('tenantId') ?? '';
      
      // 1. Listen to Local DB Stream for real-time offline-first updates
      if (tenantId.isNotEmpty && myUsername.isNotEmpty) {
        _homeSub?.cancel();
        _homeSub = AppDatabase.instance.workOrderDao.watchMyWorkOrders(myUsername, tenantId).listen((entities) {
          final validEntities = entities.where((e) => e.status != 'CANCELLED' && e.status != 'CANCELED').toList();
          _homeCompletedCount = validEntities.where((e) => e.status == 'COMPLETED').length;
          _homeTotalCount = validEntities.length;
          final mapped = entities.map((e) => DatabaseMapper.fromWorkOrderEntity(e)).toList();
          _homeWorkOrders = mapped.where((wo) => wo.status != 'COMPLETED' && wo.status != 'CANCELED' && wo.status != 'CANCELLED').toList();
          notifyListeners();
        });
      }

      // 2. Trigger API fetch to update local DB
      await _service.getMobileHomeWorkOrders();
      
    } catch (e) {
      debugPrint('Error fetching home work orders: $e');
    } finally {
      _isLoadingHome = false;
      notifyListeners();
    }
  }

  int _currentPage = 0;
  bool _hasMore = true;
  // Kiểm tra còn trang tiếp theo hay không.
  bool get hasMore => _hasMore;

  bool _isFetchingMore = false;
  // Kiểm tra có lượt tải tiếp đang chạy.
  bool get isFetchingMore => _isFetchingMore;

  // Nạp danh sách việc của tài khoản.
  Future<void> fetchMyWorkOrders({bool refresh = false}) async {
    if (refresh) {
      _currentPage = 0;
      _hasMore = true;
      _isLoadingList = true;
      _myWorkOrders.clear();
      notifyListeners();
    } else {
      if (!_hasMore || _isFetchingMore || _isLoadingList) return;
      _isFetchingMore = true;
      notifyListeners();
    }

    try {
      final result = await _service.getMyWorkOrders(page: _currentPage, size: 20);
      final newItems = result['data'] as List<WorkOrder>;
      final isLast = result['last'] as bool;

      if (refresh) {
        _myWorkOrders = newItems;
      } else {
        _myWorkOrders.addAll(newItems);
      }

      _hasMore = !isLast;
      if (_hasMore) {
        _currentPage++;
      }
    } catch (e) {
      debugPrint('Error fetching my work orders: $e');
    } finally {
      _isLoadingList = false;
      _isFetchingMore = false;
      notifyListeners();
    }
  }
}
