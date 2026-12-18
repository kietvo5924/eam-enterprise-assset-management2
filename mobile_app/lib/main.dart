// Khởi động ứng dụng và nhận thông báo nền.
import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';
import 'core/theme/app_theme.dart';
import 'core/providers/user_provider.dart';
import 'core/routes/app_router.dart';
import 'features/work_orders/providers/work_order_provider.dart';
import 'features/assistant/providers/assistant_provider.dart';
import 'core/network/network_service.dart';
import 'features/sync/presentation/widgets/offline_sync_indicator.dart';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'features/sync/services/sync_engine.dart';

// Xử lý thông báo khi ứng dụng chạy nền.
@pragma('vm:entry-point')
Future<void> _firebaseMessagingBackgroundHandler(RemoteMessage message) async {
  try {
    await Firebase.initializeApp();
  } catch (_) {}
  debugPrint("Handling background FCM message: ${message.messageId} - ${message.notification?.title}");
}

// Khởi động ứng dụng Flutter.
void main() async {
  WidgetsFlutterBinding.ensureInitialized();
  SyncEngine().init();
  
  try {
    await Firebase.initializeApp();
    FirebaseMessaging.onBackgroundMessage(_firebaseMessagingBackgroundHandler);
  } catch (e) {
    debugPrint("Firebase initialization bypassed: $e");
  }

  runApp(
    MultiProvider(
      providers: [
        ChangeNotifierProvider(create: (_) => UserProvider()..loadUser()),
        ChangeNotifierProvider(create: (_) => WorkOrderProvider()),
        ChangeNotifierProvider(create: (_) => AssistantProvider()),
        ChangeNotifierProvider.value(value: NetworkService()),
      ],
      child: const MyApp(),
    ),
  );
}

class MyApp extends StatelessWidget {
  // Khởi tạo giao diện gốc.
  const MyApp({super.key});

  // Thiết lập giao diện gốc và điều hướng của ứng dụng.
  @override
  Widget build(BuildContext context) {
    return MaterialApp.router(
      title: 'EAM Mobile',
      debugShowCheckedModeBanner: false,
      theme: AppTheme.lightTheme,
      routerConfig: AppRouter.router,
      builder: (context, child) {
        return Material(
          type: MaterialType.transparency,
          child: Column(
            children: [
              const OfflineSyncIndicator(),
              Expanded(child: child ?? const SizedBox()),
            ],
          ),
        );
      },
    );
  }
}
