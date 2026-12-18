# EAM Mobile (`mobile_app`)

Ứng dụng Flutter dành cho kỹ thuật viên hiện trường thuộc hệ thống **EAM (Enterprise Asset Management)**, kết nối với backend Django/DRF tại `eam_app/`.

## Kiến trúc & Công nghệ chính

- **Ngôn ngữ & SDK**: Flutter / Dart (`sdk: ^3.13.0`).
- **State Management**: `provider` (`UserProvider`, `WorkOrderProvider`, `AssistantProvider`, `NetworkService`).
- **Điều hướng**: `go_router` (`lib/core/routes/app_router.dart`), kiểm tra trạng thái đăng nhập qua `SharedPreferences`.
- **Mạng & API**: `dio` (`lib/core/network/dio_client.dart`) kết nối tới `ApiConstants.baseUrl`.
- **Offline-first & Đồng bộ**: `drift` + `sqlite3_flutter_libs` (`lib/core/database/app_database.dart`) kết hợp `SyncEngine` (`lib/features/sync/services/sync_engine.dart`) và `connectivity_plus` để lưu cục bộ và tự động đồng bộ khi có mạng.
- **Phần cứng & Thông báo**: `mobile_scanner` (quét QR), `camera` / `image_picker`, `flutter_blue_plus` (BLE Beacon), `firebase_core` & `firebase_messaging` (FCM push notifications).

## Cấu trúc thư mục `lib/`

- `lib/main.dart`: Điểm khởi chạy, khởi tạo `SyncEngine`, Firebase Messaging (nếu cấu hình) và `MultiProvider`.
- `lib/core/`:
  - `constants/api_constants.dart`: Cấu hình `baseUrl` và hàm resolve URL tệp đính kèm.
  - `database/`: Định nghĩa bảng Drift (`app_database.dart`, `app_database.g.dart`) và `database_mapper.dart`.
  - `network/`: `DioClient` và `NetworkService`.
  - `providers/`: `UserProvider`.
  - `routes/`: `AppRouter` với các route `/login`, `/`, `/work-orders`, `/create-work-order`, `/work-order-detail/:id`, `/floorplan-viewer`, `/qr-scanner`, `/equipment-detail`, `/notifications`, `/technician-route`, `/assistant`.
  - `theme/`: `AppTheme`.
- `lib/features/`:
  - `auth/`: Đăng nhập (`LoginScreen`, `AuthService`).
  - `dashboard/`: `MainLayout` (Home, Calendar, Equipment, Profile), chi tiết thiết bị, sơ đồ mặt bằng (`FloorplanViewerScreen`), thông báo.
  - `work_orders/`: Danh sách, tạo mới, chi tiết phiếu công việc (checklist vuốt, chấm công hiện trường `FieldAttendanceScreen`, BLE beacon `BleBeaconService`), tối ưu lộ trình kỹ thuật viên (`TechnicianRouteScreen`, `TspRoutingService`).
  - `scanner/`: Quét mã QR thiết bị (`QRScannerScreen`).
  - `sync/`: Hàng đợi đồng bộ offline (`SyncEngine`, `OfflineSyncIndicator`).
  - `assistant/`: Trợ lý AI bảo trì RAG (`AssistantChatScreen`, `AssistantProvider`, `AssistantService`).

## Cách chạy dự án

1. **Cấu hình địa chỉ Backend** trong `lib/core/constants/api_constants.dart` (`ApiConstants.baseUrl`):
   - Android Emulator: `http://10.0.2.2:8000`.
   - Thiết bị thật qua USB: `http://127.0.0.1:8000`. Sau mỗi lần kết nối lại cáp, chạy `.\connect_usb.cmd` trong thư mục `mobile_app` để nối cả API (8000) và ảnh Minh chứng trên MinIO (9900). Nếu phiếu đang mở, hãy đóng và mở lại phiếu để tải lại ảnh.
   - Mạng Wi-Fi nội bộ: `http://<LAN_IP>:8000`.
2. **Cài đặt dependencies & chạy**:
   ```bash
   cd mobile_app
   flutter pub get
   flutter run
   ```
3. *(Nếu chỉnh sửa schema Drift trong `app_database.dart`)* chạy lại code generator:
   ```bash
   dart run build_runner build --delete-conflicting-outputs
   ```
