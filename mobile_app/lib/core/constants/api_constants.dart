// Địa chỉ dịch vụ và tệp đính kèm.
class ApiConstants {
  // Django Backend Server URL:
  // - Máy ảo Android Emulator: 'http://10.0.2.2:8000' (Chuẩn kết nối Emulator)
  // - Cáp USB kèm adb reverse: 'http://127.0.0.1:8000'
  // - Mạng Wi-Fi nội bộ: 'http://192.168.1.7:8000'
  static const String baseUrl = 'http://127.0.0.1:8000';

  // Standard Network Timeouts
  static const Duration connectTimeout = Duration(seconds: 15);
  static const Duration receiveTimeout = Duration(seconds: 15);

  // Chuẩn hóa địa chỉ ảnh minh chứng để điện thoại tải được.
  static String resolveAttachmentUrl(String rawUrl) {
    if (rawUrl.isEmpty) return '';
    final apiUri = Uri.parse(baseUrl);
    String resolved = rawUrl;
    if (rawUrl.startsWith('http://') || rawUrl.startsWith('https://')) {
      resolved = rawUrl;
    } else if (rawUrl.startsWith('/media/') || rawUrl.startsWith('media/')) {
      final path = rawUrl.startsWith('/') ? rawUrl : '/$rawUrl';
      resolved = '$baseUrl$path';
    } else {
      final path = rawUrl.startsWith('/') ? rawUrl : '/$rawUrl';
      resolved = 'http://${apiUri.host}:9900$path';
    }
    if (resolved.contains('localhost')) {
      resolved = resolved.replaceAll('localhost', apiUri.host);
    }
    if (resolved.contains('127.0.0.1')) {
      resolved = resolved.replaceAll('127.0.0.1', apiUri.host);
    }
    return resolved;
  }
}
