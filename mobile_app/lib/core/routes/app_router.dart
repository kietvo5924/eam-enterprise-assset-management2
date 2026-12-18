// Khai báo đường dẫn tới các màn hình.
import '../../features/dashboard/screens/notifications_screen.dart';
import 'package:material_ui/material_ui.dart';
import 'package:go_router/go_router.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../features/auth/screens/login_screen.dart';
import '../../features/dashboard/screens/main_layout.dart';
import '../../features/work_orders/screens/work_order_list_screen.dart';
import '../../features/work_orders/screens/create_work_order_screen.dart';
import '../../features/work_orders/screens/work_order_detail_screen.dart';
import '../../features/scanner/screens/qr_scanner_screen.dart';
import '../../features/dashboard/screens/equipment_detail_screen.dart';
import '../../features/dashboard/screens/floorplan_viewer_screen.dart';
import '../../features/work_orders/screens/technician_route_screen.dart';
import '../../features/assistant/screens/assistant_chat_screen.dart';

class AppRouter {
  static final rootNavigatorKey = GlobalKey<NavigatorState>();

  static final GoRouter router = GoRouter(
    navigatorKey: rootNavigatorKey,
    initialLocation: '/',
    redirect: (context, state) async {
      final prefs = await SharedPreferences.getInstance();
      final isLoggedIn = prefs.getBool('isLoggedIn') ?? false;
      
      final isGoingToLogin = state.matchedLocation == '/login';

      if (!isLoggedIn && !isGoingToLogin) {
        return '/login';
      }
      
      if (isLoggedIn && isGoingToLogin) {
        return '/';
      }

      return null;
    },
    routes: [
      GoRoute(
        path: '/login',
        builder: (context, state) => const LoginScreen(),
      ),
      GoRoute(
        path: '/',
        builder: (context, state) => const MainLayout(),
        routes: [
          GoRoute(
            path: 'work-orders',
            builder: (context, state) => const WorkOrderListScreen(),
          ),
          GoRoute(
            path: 'create-work-order',
            builder: (context, state) => const CreateWorkOrderScreen(),
          ),
          GoRoute(
            path: 'work-order-detail/:id',
            builder: (context, state) {
              final id = state.pathParameters['id']!;
              final code = state.extra as String? ?? (id.length >= 4 ? 'WO-${id.substring(0, 4)}' : 'WO-$id');
              return WorkOrderDetailScreen(workOrderId: id, workOrderCode: code);
            },
          ),
          GoRoute(
            path: 'floorplan-viewer',
            builder: (context, state) {
              final extra = state.extra as Map<String, dynamic>? ?? {};
              return FloorplanViewerScreen(
                locationId: extra['locationId'] ?? '',
                locationName: extra['locationName'],
                focusAssetId: extra['focusAssetId'],
                targetCoordsX: (extra['targetCoordsX'] as num?)?.toDouble(),
                targetCoordsY: (extra['targetCoordsY'] as num?)?.toDouble(),
                dutyZoneCoordsX: (extra['dutyZoneCoordsX'] as num?)?.toDouble(),
                dutyZoneCoordsY: (extra['dutyZoneCoordsY'] as num?)?.toDouble(),
              );
            },
          ),
          GoRoute(
            path: 'qr-scanner',
            builder: (context, state) => const QRScannerScreen(),
          ),
          GoRoute(
            path: 'equipment-detail',
            builder: (context, state) {
              final equipment = (state.extra as Map<String, dynamic>?) ?? <String, dynamic>{};
              return EquipmentDetailScreen(equipment: equipment);
            },
          ),
          GoRoute(
            path: 'notifications',
            builder: (context, state) => const NotificationsScreen(),
          ),
          GoRoute(
            path: 'technician-route',
            builder: (context, state) {
              final extra = state.extra as Map<String, dynamic>?;
              final workOrderIds = (extra?['workOrderIds'] as List?)?.map((e) => e.toString()).toList();
              return TechnicianRouteScreen(initialWorkOrderIds: workOrderIds);
            },
          ),
          GoRoute(
            path: 'assistant',
            builder: (context, state) {
              final extra = state.extra;
              Map<String, dynamic>? assetContext;
              if (extra is Map<String, dynamic>) {
                if (extra.containsKey('assetContext') && extra['assetContext'] is Map<String, dynamic>) {
                  assetContext = extra['assetContext'] as Map<String, dynamic>;
                } else {
                  assetContext = extra;
                }
              }
              return AssistantChatScreen(initialAssetContext: assetContext);
            },
          ),
        ],
      ),
    ],
  );
}
