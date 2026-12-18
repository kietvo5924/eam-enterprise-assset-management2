// Theo dõi thay đổi kết nối mạng.
import 'dart:async';
import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:flutter/foundation.dart';

class NetworkService extends ChangeNotifier {
  static final NetworkService _instance = NetworkService._internal();
  // Khởi tạo theo dõi mạng.
  factory NetworkService() => _instance;
  
  final Connectivity _connectivity = Connectivity();
  late StreamSubscription<List<ConnectivityResult>> _subscription;
  
  bool _isOnline = true;
  // Đọc trạng thái kết nối hiện tại.
  bool get isOnline => _isOnline;

  // Khởi tạo đối tượng dùng nội bộ.
  NetworkService._internal() {
    _init();
  }

  // Khởi tạo trạng thái ban đầu.
  Future<void> _init() async {
    try {
      final results = await _connectivity.checkConnectivity();
      _updateStatus(results);
    } catch (e) {
      // Ignore errors on unsupported platforms or permission issues initially
    }
    _subscription = _connectivity.onConnectivityChanged.listen(_updateStatus);
  }

  // Cập nhật trạng thái kết nối.
  void _updateStatus(List<ConnectivityResult> results) {
    bool online = results.any((r) => r != ConnectivityResult.none);
    if (_isOnline != online) {
      _isOnline = online;
      notifyListeners();
    }
  }

  // Giải phóng tài nguyên khi kết thúc vòng đời.
  @override
  void dispose() {
    _subscription.cancel();
    super.dispose();
  }
}
