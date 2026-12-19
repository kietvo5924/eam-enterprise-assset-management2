// Hồ sơ và quyền của người đang đăng nhập.
import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';
import '../database/app_database.dart';

class UserProvider extends ChangeNotifier {
  String _username = '';
  String _roles = '';
  String _tenantId = '';

  // Tên đăng nhập hiện tại.
  String get username => _username;
  // Các vai trò của tài khoản.
  String get roles => _roles;
  // Mã doanh nghiệp sở hữu dữ liệu.
  String get tenantId => _tenantId;

  // Tên rút gọn trên giao diện.
  String get shortName {
    if (_username.isEmpty) return 'Kỹ thuật viên';
    final parts = _username.split('@');
    return parts[0];
  }

  // Xác định có hiển thị thao tác tạo phiếu hay không.
  bool get canCreateWorkOrder {
    final r = _roles.toLowerCase();
    return r.contains('admin') ||
        r.contains('manager') ||
        r.contains('supervisor');
  }

  // Nạp hồ sơ của người đang đăng nhập.
  Future<void> loadUser() async {
    final prefs = await SharedPreferences.getInstance();
    _username = prefs.getString('username') ?? '';
    _roles = prefs.getString('roles') ?? '';
    _tenantId = prefs.getString('tenantId') ?? '';
    notifyListeners();

    // Trigger local DB cleanup in background
    if (_tenantId.isNotEmpty) {
      try {
        AppDatabase.instance.workOrderDao
            .deleteOldCompletedWorkOrders(_tenantId)
            .catchError((_) => 0);
        AppDatabase.instance.assetDao
            .deleteOrphanedAssets(_tenantId)
            .catchError((_) => 0);
      } catch (e) {
        // Bỏ qua lỗi khởi tạo hoặc dọn cơ sở dữ liệu
      }
    }
  }
}
