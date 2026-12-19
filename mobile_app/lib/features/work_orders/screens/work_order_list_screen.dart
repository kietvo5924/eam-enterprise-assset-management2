// Tra cứu danh sách phiếu.
import 'package:material_ui/material_ui.dart';
import 'package:phosphoricons_flutter/phosphoricons_flutter.dart';
import 'package:provider/provider.dart';
import 'package:go_router/go_router.dart';
import '../../../core/theme/app_theme.dart';
import '../../../core/providers/user_provider.dart';
import '../providers/work_order_provider.dart';
import '../models/work_order.dart';

class WorkOrderListScreen extends StatefulWidget {
  // Khởi tạo danh sách phiếu.
  const WorkOrderListScreen({super.key});

  // Tạo đối tượng quản lý trạng thái giao diện.
  @override
  State<WorkOrderListScreen> createState() => _WorkOrderListScreenState();
}

class _WorkOrderListScreenState extends State<WorkOrderListScreen> {
  String _searchQuery = '';
  String _selectedStatus = 'ALL';
  
  final List<Map<String, String>> _statusFilters = [
    {'value': 'ALL', 'label': 'Tất cả'},
    {'value': 'ASSIGNED', 'label': 'Được giao'},
    {'value': 'IN_PROGRESS', 'label': 'Đang làm'},
    {'value': 'COMPLETED', 'label': 'Hoàn thành'},
    {'value': 'CANCELLED', 'label': 'Đã hủy'},
  ];

  final ScrollController _scrollController = ScrollController();

  // Thiết lập dữ liệu khi màn hình được tạo.
  @override
  void initState() {
    super.initState();
    _scrollController.addListener(_onScroll);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      context.read<WorkOrderProvider>().fetchMyWorkOrders(refresh: true);
    });
  }

  // Giải phóng tài nguyên khi kết thúc vòng đời.
  @override
  void dispose() {
    _scrollController.dispose();
    super.dispose();
  }

  // Xử lý khi cuộn danh sách.
  void _onScroll() {
    if (_scrollController.position.pixels >= _scrollController.position.maxScrollExtent - 200) {
      final provider = context.read<WorkOrderProvider>();
      if (provider.hasMore && !provider.isFetchingMore && !provider.isLoadingList) {
        provider.fetchMyWorkOrders();
      }
    }
  }

  // Lọc phiếu theo lựa chọn hiện tại.
  List<WorkOrder> _getFilteredWorkOrders(List<WorkOrder> workOrders) {
    return workOrders.where((wo) {
      final matchesSearch = wo.title.toLowerCase().contains(_searchQuery.toLowerCase()) || 
                            (wo.assetName?.toLowerCase().contains(_searchQuery.toLowerCase()) ?? false) ||
                            wo.id.toLowerCase().contains(_searchQuery.toLowerCase());
      final matchesStatus = _selectedStatus == 'ALL' || (_selectedStatus == 'CANCELLED' ? (wo.status == 'CANCELLED' || wo.status == 'CANCELED') : wo.status == _selectedStatus);
      return matchesSearch && matchesStatus;
    }).toList();
  }

  // Hiện các phiếu phù hợp với bộ lọc đang chọn.
  @override
  Widget build(BuildContext context) {
    final userProvider = context.watch<UserProvider>();
    final woProvider = context.watch<WorkOrderProvider>();
    
    final bool canCreate = userProvider.canCreateWorkOrder;
    final bool isLoading = woProvider.isLoadingList;
    final List<WorkOrder> filteredWorkOrders = _getFilteredWorkOrders(woProvider.myWorkOrders);

    return Scaffold(
      backgroundColor: AppTheme.neutral50,
      appBar: AppBar(
        title: const Text('Danh sách Công việc', style: TextStyle(color: AppTheme.neutral900, fontWeight: FontWeight.bold, fontSize: 18)),
        backgroundColor: Colors.white,
        elevation: 0,
        iconTheme: const IconThemeData(color: AppTheme.neutral900),
        actions: [
          IconButton(
            icon: Icon(PhosphorIconsFill.navigationArrow, color: AppTheme.primaryColor),
            tooltip: 'Sơ đồ lộ trình KTV',
            onPressed: () => context.push('/technician-route'),
          ),
        ],
      ),
      floatingActionButton: canCreate
          ? FloatingActionButton(
              onPressed: () async {
                final result = await context.push('/create-work-order');
                if (result == true && context.mounted) {
                  context.read<WorkOrderProvider>().fetchMyWorkOrders(refresh: true);
                }
              },
              backgroundColor: AppTheme.primaryColor,
              child: Icon(PhosphorIconsRegular.plus, color: Colors.white),
            )
          : null,
      body: isLoading  
        ? const Center(child: CircularProgressIndicator())
        : Column(
            children: [
              // Tìm kiếm và lọc
              Container(
                padding: const EdgeInsets.all(16),
                decoration: const BoxDecoration(
                  color: Colors.white,
                  border: Border(bottom: BorderSide(color: AppTheme.neutral200)),
                ),
                child: Column(
                  children: [
                    // Thanh tìm kiếm
                    Container(
                      decoration: BoxDecoration(
                        color: AppTheme.neutral100,
                        borderRadius: BorderRadius.circular(12),
                      ),
                      child: TextField(
                        onChanged: (val) {
                          setState(() { _searchQuery = val; });
                        },
                        decoration: InputDecoration(
                          hintText: 'Tìm kiếm công việc, thiết bị...',
                          hintStyle: const TextStyle(color: AppTheme.neutral400, fontSize: 14),
                          prefixIcon: Icon(PhosphorIconsRegular.magnifyingGlass, color: AppTheme.neutral400),
                          border: InputBorder.none,
                          contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
                        ),
                      ),
                    ),
                    const SizedBox(height: 12),
                    // Lọc theo trạng thái
                    SingleChildScrollView(
                      scrollDirection: Axis.horizontal,
                      child: Row(
                        children: _statusFilters.map((filter) {
                          final isSelected = _selectedStatus == filter['value'];
                          return Padding(
                            padding: const EdgeInsets.only(right: 8),
                            child: FilterChip(
                              label: Text(filter['label']!),
                              labelStyle: TextStyle(
                                color: isSelected ? Colors.white : AppTheme.neutral600,
                                fontWeight: isSelected ? FontWeight.bold : FontWeight.normal,
                                fontSize: 13,
                              ),
                              backgroundColor: AppTheme.neutral100,
                              selectedColor: AppTheme.primaryColor,
                              selected: isSelected,
                              showCheckmark: false,
                              side: BorderSide.none,
                              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
                              onSelected: (selected) {
                                setState(() {
                                  _selectedStatus = filter['value']!;
                                });
                              },
                            ),
                          );
                        }).toList(),
                      ),
                    ),
                  ],
                ),
              ),
              // Danh sách
              Expanded(
                child: filteredWorkOrders.isEmpty
                  ? const Center(
                      child: Text('Không tìm thấy công việc phù hợp', style: TextStyle(color: AppTheme.neutral500))
                    )
                  : RefreshIndicator(
                      onRefresh: () async {
                        await context.read<WorkOrderProvider>().fetchMyWorkOrders(refresh: true);
                      },
                      child: ListView.builder(
                        controller: _scrollController,
                        physics: const AlwaysScrollableScrollPhysics(),
                        padding: const EdgeInsets.only(left: 16, right: 16, top: 16, bottom: 80),
                        itemCount: filteredWorkOrders.length + (woProvider.isFetchingMore ? 1 : 0),
                        itemBuilder: (context, index) {
                          if (index == filteredWorkOrders.length) {
                            return const Padding(
                              padding: EdgeInsets.symmetric(vertical: 16),
                              child: Center(child: CircularProgressIndicator()),
                            );
                          }
                          final wo = filteredWorkOrders[index];
                          final statusUI = wo.getStatusUI();
                          return _buildWOCard(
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
                            timeOrInfoColor: wo.status == 'IN_PROGRESS' ? const Color(0xFFea580c) : AppTheme.neutral400,
                          );
                        },
                      ),
                    ),
              ),
            ],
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
        await context.push('/work-order-detail/$id', extra: code);
        if (context.mounted) {
          context.read<WorkOrderProvider>().fetchMyWorkOrders(refresh: true);
        }
      },
      child: Container(
        margin: const EdgeInsets.only(bottom: 12),
        padding: const EdgeInsets.all(16),
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(20),
          boxShadow: [
            BoxShadow(
              color: AppTheme.neutral900.withValues(alpha: 0.04),
              blurRadius: 12,
              offset: const Offset(0, 4),
            )
          ],
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                  decoration: BoxDecoration(color: statusBgColor, borderRadius: BorderRadius.circular(6)),
                  child: Row(
                    children: [
                      Container(width: 6, height: 6, decoration: BoxDecoration(color: statusColor, shape: BoxShape.circle)),
                      const SizedBox(width: 4),
                      Text(status.toUpperCase(), style: TextStyle(fontSize: 10, fontWeight: FontWeight.bold, color: statusTextColor, letterSpacing: 0.5)),
                    ],
                  ),
                ),
                Text(code, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.bold, color: AppTheme.neutral400)),
              ],
            ),
            const SizedBox(height: 12),
            Text(title, style: const TextStyle(fontSize: 16, fontWeight: FontWeight.bold, color: AppTheme.neutral900)),
            const SizedBox(height: 4),
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Expanded(
                  child: Text(
                    location,
                    style: const TextStyle(fontSize: 12, color: AppTheme.neutral500),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
                const SizedBox(width: 8),
                Text(timeOrInfo, style: TextStyle(fontSize: 12, fontWeight: FontWeight.bold, color: timeOrInfoColor)),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
