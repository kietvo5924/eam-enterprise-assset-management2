// Đồng bộ thông báo và đăng ký nhận tin.
import 'dart:io' show Platform;
import 'package:flutter/foundation.dart';
import 'package:dio/dio.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import '../../../core/network/dio_client.dart';
import '../models/notification_model.dart';

class NotificationService {
  final Dio _dio = DioClient().dio;

  /// Fetch paginated notifications with optional filter tabs ('all', 'unread', 'actionable')
  // Yêu cầu danh sách thông báo.
  Future<Map<String, dynamic>> getNotifications({
    String tab = 'all',
    int page = 0,
    int size = 20,
  }) async {
    try {
      final Map<String, dynamic> queryParams = {
        'page': page,
        'size': size,
      };

      if (tab == 'unread') {
        queryParams['unread_only'] = 'true';
      } else if (tab == 'actionable') {
        queryParams['is_actionable'] = 'true';
      }

      final response = await _dio.get(
        '/api/v1/notifications/',
        queryParameters: queryParams,
      );

      if (response.statusCode == 200 && response.data != null) {
        final data = response.data['data'] ?? response.data;
        final rawList = (data['content'] as List?) ?? [];
        final items = rawList
            .map((item) => NotificationItem.fromJson(item as Map<String, dynamic>))
            .toList();

        final unreadCount = data['unread_count'] ?? data['unreadCount'] ?? 0;
        final totalElements = data['totalElements'] ?? items.length;
        final isLast = data['last'] ?? true;

        return {
          'items': items,
          'unreadCount': unreadCount,
          'totalElements': totalElements,
          'isLast': isLast,
        };
      }
      return {
        'items': <NotificationItem>[],
        'unreadCount': 0,
        'totalElements': 0,
        'isLast': true,
      };
    } catch (e) {
      return {
        'items': <NotificationItem>[],
        'unreadCount': 0,
        'totalElements': 0,
        'isLast': true,
        'error': e.toString(),
      };
    }
  }

  /// Lấy số thông báo chưa đọc hiện tại
  // Đọc số mục chưa xem.
  Future<int> getUnreadCount() async {
    try {
      final response = await _dio.get('/api/v1/notifications/unread-count/');
      if (response.statusCode == 200 && response.data != null) {
        final data = response.data['data'] ?? response.data;
        return data['unread_count'] ?? data['unreadCount'] ?? 0;
      }
    } catch (_) {}
    return 0;
  }

  /// Đánh dấu đã đọc một thông báo
  // Đánh dấu một mục đã đọc.
  Future<bool> markAsRead(String id) async {
    try {
      final response = await _dio.post('/api/v1/notifications/$id/read/');
      return response.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  /// Đánh dấu đã đọc tất cả thông báo
  // Đánh dấu mọi mục đã đọc.
  Future<bool> markAllAsRead() async {
    try {
      final response = await _dio.post('/api/v1/notifications/read-all/');
      return response.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  /// Xử lý thông báo yêu cầu thao tác
  // Gửi quyết định lên máy chủ.
  Future<bool> resolveAction(String id) async {
    try {
      final response = await _dio.post('/api/v1/notifications/$id/resolve-action/');
      return response.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  /// Initialize FCM listeners and request permissions
  // Khởi tạo nhận thông báo đẩy.
  Future<void> initFCM({
    void Function(RemoteMessage)? onMessageReceived,
    void Function(RemoteMessage)? onNotificationOpened,
  }) async {
    try {
      final messaging = FirebaseMessaging.instance;

      // Request push notification permissions (required for iOS and Android 13+)
      final settings = await messaging.requestPermission(
        alert: true,
        badge: true,
        sound: true,
        provisional: false,
      );
      debugPrint('User notification permission status: ${settings.authorizationStatus}');

      // Đăng ký mã thiết bị
      await registerDeviceToken();

      // Theo dõi khi mã thiết bị thay đổi
      messaging.onTokenRefresh.listen((newToken) {
        debugPrint('FCM Token refreshed: $newToken');
        _syncDeviceToken(newToken);
      });

      // Nhận tin khi ứng dụng đang mở
      FirebaseMessaging.onMessage.listen((RemoteMessage message) {
        debugPrint('Foreground FCM notification: ${message.notification?.title}');
        if (onMessageReceived != null) {
          onMessageReceived(message);
        }
      });

      // Listen for notification tap when app is in background
      FirebaseMessaging.onMessageOpenedApp.listen((RemoteMessage message) {
        debugPrint('FCM notification opened app: ${message.messageId}');
        if (onNotificationOpened != null) {
          onNotificationOpened(message);
        }
      });

      // Check if app opened from terminated state by a notification
      final initialMessage = await messaging.getInitialMessage();
      if (initialMessage != null && onNotificationOpened != null) {
        onNotificationOpened(initialMessage);
      }
    } catch (e) {
      debugPrint('initFCM bypassed or error: $e');
      // Still ensure a device token is registered (e.g. fallback UUID)
      await registerDeviceToken();
    }
  }

  // Xác định nền tảng điện thoại.
  String _resolveDeviceType() {
    if (kIsWeb) return 'WEB';
    try {
      if (Platform.isIOS) return 'IOS';
      if (Platform.isAndroid) return 'ANDROID';
    } catch (_) {}
    return 'ANDROID';
  }

  /// Helper to send device token to backend
  // Đồng bộ mã nhận tin của máy.
  Future<bool> _syncDeviceToken(String token) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString('push_device_token', token);

      final response = await _dio.post('/api/v1/notifications/devices/', data: {
        'device_token': token,
        'device_type': _resolveDeviceType(),
      });
      return response.statusCode == 200 || response.statusCode == 201;
    } catch (e) {
      debugPrint('Failed to sync device token to backend: $e');
      return false;
    }
  }

  /// Register device push token to backend for push notifications
  // Đăng ký thiết bị nhận thông báo.
  Future<bool> registerDeviceToken() async {
    String? deviceToken;

    try {
      // 1. Thử lấy mã FCM từ nền tảng
      deviceToken = await FirebaseMessaging.instance.getToken();
      if (deviceToken != null && deviceToken.isNotEmpty) {
        debugPrint('Retrieved native FCM Token: $deviceToken');
      }
    } catch (e) {
      debugPrint('Could not retrieve FCM token: $e');
    }

    // 2. Fall back to cached token if previously obtained
    if (deviceToken == null || deviceToken.isEmpty) {
      final prefs = await SharedPreferences.getInstance();
      deviceToken = prefs.getString('push_device_token');
    }

    if (deviceToken == null || deviceToken.isEmpty) {
      debugPrint('No valid FCM device token available; skipping registration');
      return false;
    }

    return await _syncDeviceToken(deviceToken);
  }
}
