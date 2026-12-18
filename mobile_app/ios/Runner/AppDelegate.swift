// Khởi động phần tích hợp Flutter trên iOS.
import Flutter
import UIKit

@main
@objc class AppDelegate: FlutterAppDelegate {
  // Đăng ký các phần mở rộng trước khi chuyển quyền điều khiển cho Flutter.
  override func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
  ) -> Bool {
    GeneratedPluginRegistrant.register(with: self)
    return super.application(application, didFinishLaunchingWithOptions: launchOptions)
  }
}
