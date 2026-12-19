// Các phiếu trên trang chính.
import 'package:material_ui/material_ui.dart';
import 'package:phosphoricons_flutter/phosphoricons_flutter.dart';
import 'package:provider/provider.dart';
import 'package:go_router/go_router.dart';
import '../../../core/theme/app_theme.dart';
import '../../../core/providers/user_provider.dart';
import '../../work_orders/providers/work_order_provider.dart';
import '../../work_orders/screens/work_order_detail_screen.dart';
import '../../work_orders/screens/work_order_list_screen.dart';
import 'notifications_screen.dart';
import '../services/notification_service.dart';

class HomeScreen extends StatefulWidget {
  // Khởi tạo trang công việc.
  const HomeScreen({super.key});

  // Tạo đối tượng quản lý trạng thái giao diện.
  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  int _unreadCount = 0;
  final NotificationService _notificationService = NotificationService();
  String? _lastOpenedMessageId;

  // Thiết lập dữ liệu khi màn hình được tạo.
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      context.read<WorkOrderProvider>().fetchHomeWorkOrders();
      _fetchUnreadCount();
      _notificationService.initFCM(
        onMessageReceived: (_) {
          _fetchUnreadCount();
          if (mounted) {
            context.read<WorkOrderProvider>().fetchHomeWorkOrders();
          }
        },
        onNotificationOpened: (message) {
          _fetchUnreadCount();
          if (mounted) {
            context.read<WorkOrderProvider>().fetchHomeWorkOrders();
            final msgId = message.messageId;
            if (msgId != null && msgId.isNotEmpty && msgId == _lastOpenedMessageId) {
              return;
            }
            _lastOpenedMessageId = msgId;

            final data = message.data;
            final woId = data['work_order_id'] ?? data['workOrderId'] ?? data['wo_id'] ?? data['woId'];
            if (woId != null && woId.toString().isNotEmpty) {
              context.push('/work-order-detail/$woId');
            } else {
              context.push('/notifications');
            }
          }
        },
      );
    });
  }

  // Lấy số thông báo chưa đọc.
  Future<void> _fetchUnreadCount() async {
    final count = await _notificationService.getUnreadCount();
    if (mounted) {
      setState(() {
        _unreadCount = count;
      });
    }
  }

  // Nạp lại dữ liệu khi làm mới.
  Future<void> _handleRefresh() async {
    await Future.wait([
      context.read<WorkOrderProvider>().fetchHomeWorkOrders(),
      _fetchUnreadCount(),
    ]);
  }

  // Hiện thông tin tài khoản và phiếu được giao.
  @override
  Widget build(BuildContext context) {
    final userProvider = context.watch<UserProvider>();
    final woProvider = context.watch<WorkOrderProvider>();

    final username = userProvider.shortName;
    final workOrders = woProvider.homeWorkOrders;
    final isLoading = woProvider.isLoadingHome;

    final hour = DateTime.now().hour;
    String greeting = 'Chào buổi sáng,';
    if (hour >= 12 && hour < 18) {
      greeting = 'Chào buổi chiều,';
    } else if (hour >= 18) {
      greeting = 'Chào buổi tối,';
    }

    return Scaffold(
      backgroundColor: AppTheme.neutral50,
      floatingActionButton: Padding(
        padding: const EdgeInsets.only(bottom: 116.0),
        child: FloatingActionButton.extended(
          heroTag: 'home_assistant_fab',
          onPressed: () => context.push('/assistant'),
          backgroundColor: const Color(0xFF0F172A),
          elevation: 4,
          icon: Icon(
            PhosphorIconsFill.sparkle,
            color: const Color(0xFF38BDF8),
            size: 18,
          ),
          label: const Text(
            'Trợ lý AI',
            style: TextStyle(
              color: Colors.white,
              fontWeight: FontWeight.bold,
              fontSize: 13,
            ),
          ),
        ),
      ),
      floatingActionButtonLocation: FloatingActionButtonLocation.endFloat,
      appBar: AppBar(
        backgroundColor: Colors.white,
        elevation: 0,
        titleSpacing: 16,
        toolbarHeight: 64,
        title: Row(
          children: [
            Container(
              width: 40,
              height: 40,
              decoration: const BoxDecoration(
                shape: BoxShape.circle,
                gradient: LinearGradient(
                  colors: [Colors.blue, AppTheme.primaryColor],
                  begin: Alignment.topRight,
                  end: Alignment.bottomLeft,
                ),
                boxShadow: [
                  BoxShadow(
                    color: Color(0x1A000000),
                    blurRadius: 2,
                    offset: Offset(0, 1),
                  ),
                ],
              ),
              child: Center(
                child: Text(
                  username.isNotEmpty ? username[0].toUpperCase() : 'U',
                  style: const TextStyle(
                    color: Colors.white,
                    fontWeight: FontWeight.bold,
                    fontSize: 15,
                  ),
                ),
              ),
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  Text(
                    greeting,
                    style: const TextStyle(
                      fontSize: 11,
                      color: AppTheme.neutral500,
                      fontWeight: FontWeight.w500,
                    ),
                  ),
                  Text(
                    username,
                    style: const TextStyle(
                      fontSize: 15,
                      color: AppTheme.neutral900,
                      fontWeight: FontWeight.w900,
                      height: 1.2,
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
        actions: [
          Padding(
            padding: const EdgeInsets.only(right: 16.0),
            child: Center(
              child: Stack(
                clipBehavior: Clip.none,
                children: [
                  Container(
                    width: 38,
                    height: 38,
                    decoration: const BoxDecoration(
                      color: AppTheme.neutral100,
                      shape: BoxShape.circle,
                    ),
                    child: IconButton(
                      icon: Icon(
                        PhosphorIconsRegular.bell,
                        color: AppTheme.neutral700,
                        size: 19,
                      ),
                      onPressed: () async {
                        await Navigator.push(
                          context,
                          MaterialPageRoute(
                            builder: (context) => const NotificationsScreen(),
                          ),
                        );
                        _fetchUnreadCount();
                      },
                    ),
                  ),
                  if (_unreadCount > 0)
                    Positioned(
                      top: -2,
                      right: -2,
                      child: Container(
                        padding: const EdgeInsets.all(3),
                        constraints: const BoxConstraints(
                          minWidth: 16,
                          minHeight: 16,
                        ),
                        decoration: BoxDecoration(
                          color: AppTheme.dangerColor,
                          shape: BoxShape.circle,
                          border: Border.all(color: Colors.white, width: 2),
                        ),
                        child: Center(
                          child: Text(
                            '$_unreadCount',
                            style: const TextStyle(
                              color: Colors.white,
                              fontSize: 9,
                              fontWeight: FontWeight.bold,
                              height: 1,
                            ),
                          ),
                        ),
                      ),
                    ),
                ],
              ),
            ),
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _handleRefresh,
        color: AppTheme.primaryColor,
        backgroundColor: Colors.white,
        child: SingleChildScrollView(
          physics: const AlwaysScrollableScrollPhysics(),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16.0, vertical: 12.0),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              // Dòng thống kê
              Row(
                children: [
                  Expanded(
                    child: Container(
                      padding: const EdgeInsets.all(16),
                      decoration: BoxDecoration(
                        color: Colors.white,
                        borderRadius: BorderRadius.circular(20),
                        boxShadow: [
                          BoxShadow(
                            color: AppTheme.neutral900.withValues(alpha: 0.04),
                            blurRadius: 12,
                            offset: const Offset(0, 4),
                          ),
                        ],
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          const Text(
                            'TỔNG SỐ PHIẾU',
                            style: TextStyle(
                              fontSize: 10,
                              fontWeight: FontWeight.w800,
                              color: AppTheme.neutral400,
                              letterSpacing: 1.1,
                            ),
                          ),
                          const SizedBox(height: 8),
                          Text(
                            '${woProvider.homeTotalCount > 0 ? woProvider.homeTotalCount : workOrders.length}',
                            style: const TextStyle(
                              fontSize: 30,
                              fontWeight: FontWeight.w900,
                              color: AppTheme.neutral900,
                              height: 1,
                            ),
                          ),
                          const SizedBox(height: 10),
                          Row(
                            children: [
                              Expanded(
                                child: Container(
                                  height: 6,
                                  decoration: BoxDecoration(
                                    color: AppTheme.neutral100,
                                    borderRadius: BorderRadius.circular(3),
                                  ),
                                  child: FractionallySizedBox(
                                    alignment: Alignment.centerLeft,
                                    widthFactor: woProvider.homeTotalCount > 0
                                        ? (woProvider.homeCompletedCount / woProvider.homeTotalCount).clamp(0.0, 1.0)
                                        : 0.0,
                                    child: Container(
                                      decoration: BoxDecoration(
                                        color: AppTheme.successColor,
                                        borderRadius: BorderRadius.circular(3),
                                      ),
                                    ),
                                  ),
                                ),
                              ),
                              const SizedBox(width: 8),
                              Text(
                                '${woProvider.homeCompletedCount}/${woProvider.homeTotalCount}',
                                style: const TextStyle(
                                  fontSize: 11,
                                  fontWeight: FontWeight.bold,
                                  color: AppTheme.successColor,
                                ),
                              ),
                            ],
                          ),
                        ],
                      ),
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Container(
                      padding: const EdgeInsets.all(16),
                      decoration: BoxDecoration(
                        gradient: const LinearGradient(
                          colors: [AppTheme.primaryColor, Color(0xFF0080b5)],
                          begin: Alignment.topLeft,
                          end: Alignment.bottomRight,
                        ),
                        borderRadius: BorderRadius.circular(20),
                        boxShadow: [
                          BoxShadow(
                            color: AppTheme.primaryColor.withValues(alpha: 0.3),
                            blurRadius: 12,
                            offset: const Offset(0, 4),
                          ),
                        ],
                      ),
                      child: Stack(
                        clipBehavior: Clip.hardEdge,
                        children: [
                          Positioned(
                            top: -24,
                            right: -24,
                            child: Container(
                              width: 80,
                              height: 80,
                              decoration: BoxDecoration(
                                color: Colors.white.withValues(alpha: 0.1),
                                shape: BoxShape.circle,
                              ),
                            ),
                          ),
                          Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              const Text(
                                'ĐANG LÀM',
                                style: TextStyle(
                                  fontSize: 10,
                                  fontWeight: FontWeight.w800,
                                  color: Colors.white70,
                                  letterSpacing: 1.1,
                                ),
                              ),
                              const SizedBox(height: 8),
                              Text(
                                (() {
                                  final inProg = workOrders.where((w) => w.status == 'IN_PROGRESS');
                                  if (inProg.isEmpty) return 'Chưa có';
                                  final first = inProg.first;
                                  final c = first.code;
                                  if (c != null && c.isNotEmpty) return c;
                                  final id = first.id;
                                  return id.length >= 4 ? 'WO-${id.substring(0, 4)}' : 'WO-$id';
                                })(),
                                style: const TextStyle(
                                  fontSize: 20,
                                  fontWeight: FontWeight.w900,
                                  color: Colors.white,
                                  height: 1.2,
                                ),
                              ),
                              const SizedBox(height: 6),
                              Text(
                                workOrders
                                        .where((w) => w.status == 'IN_PROGRESS')
                                        .isNotEmpty
                                    ? workOrders
                                          .firstWhere(
                                            (w) => w.status == 'IN_PROGRESS',
                                          )
                                          .title
                                    : 'Bấm vào việc bên dưới',
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  fontSize: 11,
                                  fontWeight: FontWeight.w500,
                                  color: Colors.white.withValues(alpha: 0.9),
                                ),
                              ),
                            ],
                          ),
                        ],
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 14),

              // Banner Sơ đồ & Lộ trình di chuyển KTV
              InkWell(
                onTap: () {
                  context.push('/technician-route');
                },
                borderRadius: BorderRadius.circular(16),
                child: Container(
                  padding: const EdgeInsets.all(16),
                  decoration: BoxDecoration(
                    gradient: const LinearGradient(
                      colors: [Color(0xFFf0f9ff), Color(0xFFe0f2fe)],
                      begin: Alignment.topLeft,
                      end: Alignment.bottomRight,
                    ),
                    borderRadius: BorderRadius.circular(16),
                    border: Border.all(color: const Color(0xFFbae6fd), width: 1.2),
                    boxShadow: [
                      BoxShadow(
                        color: const Color(0xFF0284c7).withValues(alpha: 0.08),
                        blurRadius: 12,
                        offset: const Offset(0, 4),
                      ),
                    ],
                  ),
                  child: Row(
                    children: [
                      Container(
                        padding: const EdgeInsets.all(10),
                        decoration: BoxDecoration(
                          color: const Color(0xFF0284c7),
                          shape: BoxShape.circle,
                          boxShadow: [
                            BoxShadow(
                              color: const Color(0xFF0284c7).withValues(alpha: 0.3),
                              blurRadius: 6,
                              offset: const Offset(0, 2),
                            ),
                          ],
                        ),
                        child: Icon(
                          PhosphorIconsFill.navigationArrow,
                          color: Colors.white,
                          size: 22,
                        ),
                      ),
                      const SizedBox(width: 14),
                      const Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Row(
                              children: [
                                Text(
                                  'Sơ đồ Lộ trình KTV',
                                  style: TextStyle(
                                    color: Color(0xFF0f172a),
                                    fontSize: 14,
                                    fontWeight: FontWeight.bold,
                                  ),
                                ),
                                SizedBox(width: 6),
                                DecoratedBox(
                                  decoration: BoxDecoration(
                                    color: Color(0xFF0284c7),
                                    borderRadius: BorderRadius.all(Radius.circular(6)),
                                  ),
                                  child: Padding(
                                    padding: EdgeInsets.symmetric(horizontal: 6, vertical: 1.5),
                                    child: Text(
                                      '2D CAD',
                                      style: TextStyle(
                                        color: Colors.white,
                                        fontSize: 9,
                                        fontWeight: FontWeight.w900,
                                      ),
                                    ),
                                  ),
                                ),
                              ],
                            ),
                            SizedBox(height: 3),
                            Text(
                              'Định tuyến trực giao Manhattan & chặng tiếp vận',
                              style: TextStyle(
                                color: Color(0xFF475569),
                                fontSize: 11,
                                fontWeight: FontWeight.w500,
                              ),
                            ),
                          ],
                        ),
                      ),
                      const Icon(
                        Icons.arrow_forward_ios,
                        size: 14,
                        color: Color(0xFF0284c7),
                      ),
                    ],
                  ),
                ),
              ),

              const SizedBox(height: 18),

              // Tiêu đề mục
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                crossAxisAlignment: CrossAxisAlignment.center,
                children: [
                  Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      const Text(
                        'Danh sách công việc',
                        style: TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.bold,
                          color: AppTheme.neutral900,
                          height: 1.2,
                        ),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        '${workOrders.length} phiếu được giao',
                        style: const TextStyle(
                          fontSize: 11,
                          color: AppTheme.neutral500,
                        ),
                      ),
                    ],
                  ),
                  GestureDetector(
                    onTap: () {
                      Navigator.of(context).push(
                        MaterialPageRoute(
                          builder: (_) => const WorkOrderListScreen(),
                        ),
                      );
                    },
                    child: Row(
                      children: [
                        const Text(
                          'Tất cả',
                          style: TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.bold,
                            color: AppTheme.primaryColor,
                          ),
                        ),
                        const SizedBox(width: 2),
                        Icon(
                          PhosphorIconsRegular.arrowRight,
                          size: 13,
                          color: AppTheme.primaryColor,
                        ),
                      ],
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 10),

              // Thẻ phiếu công việc
              if (isLoading)
                const Center(child: CircularProgressIndicator())
              else if (workOrders.isEmpty)
                const Center(
                  child: Padding(
                    padding: EdgeInsets.all(20.0),
                    child: Text(
                      'Chưa có công việc nào',
                      style: TextStyle(color: AppTheme.neutral500),
                    ),
                  ),
                )
              else
                ...workOrders.map((wo) {
                  final statusUI = wo.getStatusUI();
                  return Padding(
                    padding: const EdgeInsets.only(bottom: 10.0),
                    child: _buildWOCard(
                      context: context,
                      status: statusUI['label'],
                      statusColor: statusUI['color'],
                      statusBgColor: statusUI['bgColor'],
                      statusTextColor: statusUI['textColor'],
                      id: wo.id,
                      code: (wo.code != null && wo.code!.isNotEmpty) ? wo.code! : (wo.id.length >= 4 ? 'WO-${wo.id.substring(0, 4)}' : 'WO-${wo.id}'),
                      title: wo.title,
                      location: wo.assetName ?? 'Chưa gắn thiết bị',
                      timeOrInfo: wo.getFormattedTime(),
                      timeOrInfoColor: wo.status == 'IN_PROGRESS'
                          ? const Color(0xFFea580c)
                          : AppTheme.neutral400,
                    ),
                  );
                }),

              const SizedBox(height: 140), // Padding for bottom nav and FAB
            ],
          ),
        ),
      ),
    ),
  );
  }

  // Hiển thị thông tin tóm tắt phiếu.
  Widget _buildWOCard({
    required BuildContext context,
    required String status,
    required Color statusColor,
    required Color statusBgColor,
    required Color statusTextColor,
    required String id,
    required String code,
    required String title,
    required String location,
    required String timeOrInfo,
    required Color timeOrInfoColor,
  }) {
    return GestureDetector(
      onTap: () async {
        await Navigator.of(context).push(
          MaterialPageRoute(
            builder: (_) =>
                WorkOrderDetailScreen(workOrderId: id, workOrderCode: code),
          ),
        );
        if (context.mounted) {
          context.read<WorkOrderProvider>().fetchHomeWorkOrders();
        }
      },
      child: Container(
        padding: const EdgeInsets.all(16),
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(20),
          boxShadow: [
            BoxShadow(
              color: AppTheme.neutral900.withValues(alpha: 0.04),
              blurRadius: 12,
              offset: const Offset(0, 4),
            ),
          ],
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 8,
                    vertical: 2,
                  ),
                  decoration: BoxDecoration(
                    color: statusBgColor,
                    borderRadius: BorderRadius.circular(6),
                  ),
                  child: Row(
                    children: [
                      Container(
                        width: 6,
                        height: 6,
                        decoration: BoxDecoration(
                          color: statusColor,
                          shape: BoxShape.circle,
                        ),
                      ),
                      const SizedBox(width: 4),
                      Text(
                        status.toUpperCase(),
                        style: TextStyle(
                          fontSize: 10,
                          fontWeight: FontWeight.bold,
                          color: statusTextColor,
                          letterSpacing: 0.5,
                        ),
                      ),
                    ],
                  ),
                ),
                Text(
                  code,
                  style: const TextStyle(
                    fontSize: 11,
                    fontWeight: FontWeight.bold,
                    color: AppTheme.neutral500,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 8),
            Text(
              title,
              style: const TextStyle(
                fontSize: 15,
                fontWeight: FontWeight.bold,
                color: AppTheme.neutral900,
                height: 1.3,
              ),
            ),
            const SizedBox(height: 10),
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Expanded(
                  child: Row(
                    children: [
                      Icon(
                        PhosphorIconsRegular.mapPin,
                        size: 14,
                        color: AppTheme.neutral500,
                      ),
                      const SizedBox(width: 4),
                      Flexible(
                        child: Text(
                          location,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 11,
                            color: AppTheme.neutral500,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(width: 8),
                Text(
                  timeOrInfo,
                  style: TextStyle(
                    fontSize: 10,
                    fontWeight: FontWeight.bold,
                    color: timeOrInfoColor,
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
