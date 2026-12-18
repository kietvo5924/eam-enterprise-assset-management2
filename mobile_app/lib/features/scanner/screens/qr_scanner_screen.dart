// Quét mã để nhận diện tài sản.
import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:mobile_scanner/mobile_scanner.dart';
import 'package:go_router/go_router.dart';
import 'package:phosphoricons_flutter/phosphoricons_flutter.dart';
import '../../../core/theme/app_theme.dart';
import '../../work_orders/services/work_order_service.dart';

class QRScannerScreen extends StatefulWidget {
  // Khởi tạo màn hình quét mã.
  const QRScannerScreen({super.key});

  // Tạo đối tượng quản lý trạng thái giao diện.
  @override
  State<QRScannerScreen> createState() => _QRScannerScreenState();
}

class _QRScannerScreenState extends State<QRScannerScreen> {
  final MobileScannerController controller = MobileScannerController(
    detectionSpeed: DetectionSpeed.noDuplicates,
    facing: CameraFacing.back,
  );

  bool _isScanning = true;
  bool _isLoading = false;
  final WorkOrderService _workOrderService = WorkOrderService();

  // Giải phóng tài nguyên khi kết thúc vòng đời.
  @override
  void dispose() {
    controller.dispose();
    super.dispose();
  }

  // Xử lý mã vừa nhận diện.
  void _onDetect(BarcodeCapture capture) async {
    if (!_isScanning || _isLoading) return;

    final List<Barcode> barcodes = capture.barcodes;
    if (barcodes.isNotEmpty) {
      final String? code = barcodes.first.rawValue;
      if (code != null) {
        setState(() {
          _isScanning = false;
          _isLoading = true;
        });

        HapticFeedback.vibrate();

        Map<String, dynamic>? asset;
        try {
          asset = await _workOrderService.getAssetByQrCode(code);
        } catch (e) {
          if (!mounted) return;
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(
              content: Text('Lỗi kết nối mạng, vui lòng thử lại'),
              backgroundColor: AppTheme.dangerColor,
            ),
          );
          setState(() {
            _isScanning = true;
            _isLoading = false;
          });
          return;
        }
        
        if (!mounted) return;

        if (asset == null) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(
              content: Text('Không tìm thấy thiết bị'),
              backgroundColor: AppTheme.dangerColor,
            ),
          );
          setState(() {
            _isScanning = true;
            _isLoading = false;
          });
          return;
        }

        final myWorkOrders = await _workOrderService.getMobileHomeWorkOrders();
        final assignedWos = myWorkOrders.where((wo) => wo.assetId == asset!['id']).toList();

        if (!mounted) return;
        setState(() {
          _isLoading = false;
        });

        if (assignedWos.isNotEmpty) {
          context.pushReplacement('/work-order-detail/${assignedWos.first.id}');
        } else {
          context.pushReplacement('/equipment-detail', extra: asset);
        }
      }
    }
  }

  // Đặt vùng quét mã trên khung hình camera.
  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: AppTheme.neutral50,
      appBar: AppBar(
        backgroundColor: Colors.white,
        surfaceTintColor: Colors.white,
        elevation: 0,
        centerTitle: true,
        leading: IconButton(
          icon: Container(
            width: 36,
            height: 36,
            decoration: BoxDecoration(
              color: AppTheme.neutral100,
              shape: BoxShape.circle,
              border: Border.all(color: AppTheme.neutral200),
            ),
            child: Icon(PhosphorIconsRegular.x, color: AppTheme.neutral800, size: 20),
          ),
          onPressed: () => context.pop(),
        ),
        title: const Text(
          'Quét mã thiết bị',
          style: TextStyle(
            color: AppTheme.neutral900,
            fontSize: 17,
            fontWeight: FontWeight.bold,
            letterSpacing: 0.2,
          ),
        ),
        bottom: PreferredSize(
          preferredSize: const Size.fromHeight(1),
          child: Container(height: 1, color: AppTheme.neutral200),
        ),
      ),
      body: Stack(
        children: [
          // Camera feed thực tế
          MobileScanner(controller: controller, onDetect: _onDetect),

          // Lớp phủ sáng bán trong suốt bên ngoài khung quét
          QRScannerOverlay(overlayColour: AppTheme.neutral50.withValues(alpha: 0.80)),

          // Vùng thông tin hướng dẫn & nút đèn pin trên nền sáng
          Positioned(
            bottom: 32,
            left: 20,
            right: 20,
            child: SafeArea(
              top: false,
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 16),
                decoration: BoxDecoration(
                  color: Colors.white.withValues(alpha: 0.96),
                  borderRadius: BorderRadius.circular(20),
                  border: Border.all(color: AppTheme.neutral200),
                  boxShadow: [
                    BoxShadow(
                      color: Colors.black.withValues(alpha: 0.08),
                      blurRadius: 18,
                      offset: const Offset(0, 6),
                    ),
                  ],
                ),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Row(
                      mainAxisAlignment: MainAxisAlignment.center,
                      children: [
                        Container(
                          padding: const EdgeInsets.all(8),
                          decoration: BoxDecoration(
                            color: AppTheme.primaryLightColor,
                            borderRadius: BorderRadius.circular(10),
                          ),
                          child: Icon(
                            PhosphorIconsRegular.qrCode,
                            color: AppTheme.primaryColor,
                            size: 20,
                          ),
                        ),
                        const SizedBox(width: 12),
                        const Expanded(
                          child: Text(
                            'Di chuyển camera vào khung để quét mã QR trên thiết bị',
                            style: TextStyle(
                              color: AppTheme.neutral800,
                              fontSize: 13.5,
                              fontWeight: FontWeight.w600,
                              height: 1.4,
                            ),
                          ),
                        ),
                      ],
                    ),
                    ValueListenableBuilder(
                      valueListenable: controller,
                      builder: (context, state, child) {
                        switch (state.torchState) {
                          case TorchState.off:
                            return Column(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                const SizedBox(height: 14),
                                _buildFlashButton(
                                  icon: PhosphorIconsRegular.flashlight,
                                  label: 'Bật đèn flash',
                                  onPressed: () => controller.toggleTorch(),
                                ),
                              ],
                            );
                          case TorchState.on:
                            return Column(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                const SizedBox(height: 14),
                                _buildFlashButton(
                                  icon: PhosphorIconsFill.flashlight,
                                  label: 'Tắt đèn flash',
                                  isActive: true,
                                  onPressed: () => controller.toggleTorch(),
                                ),
                              ],
                            );
                          case TorchState.unavailable:
                          case TorchState.auto:
                            return const SizedBox.shrink();
                        }
                      },
                    ),
                  ],
                ),
              ),
            ),
          ),

          // Loading Overlay
          if (_isLoading)
            Container(
              color: Colors.white.withValues(alpha: 0.72),
              child: Center(
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 20),
                  decoration: BoxDecoration(
                    color: Colors.white,
                    borderRadius: BorderRadius.circular(16),
                    border: Border.all(color: AppTheme.neutral200),
                    boxShadow: [
                      BoxShadow(
                        color: Colors.black.withValues(alpha: 0.08),
                        blurRadius: 16,
                      ),
                    ],
                  ),
                  child: const Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      CircularProgressIndicator(
                        color: AppTheme.primaryColor,
                      ),
                      SizedBox(height: 16),
                      Text(
                        'Đang tra cứu dữ liệu...',
                        style: TextStyle(
                          color: AppTheme.neutral900,
                          fontSize: 15,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }

  // Dựng nút bật đèn.
  Widget _buildFlashButton({
    required IconData icon,
    required String label,
    bool isActive = false,
    required VoidCallback onPressed,
  }) {
    return InkWell(
      onTap: onPressed,
      borderRadius: BorderRadius.circular(24),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 10),
        decoration: BoxDecoration(
          color: isActive ? AppTheme.primaryColor : AppTheme.neutral100,
          borderRadius: BorderRadius.circular(24),
          border: Border.all(
            color: isActive ? AppTheme.primaryColor : AppTheme.neutral300,
            width: 1.2,
          ),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
              icon,
              color: isActive ? Colors.white : AppTheme.neutral800,
              size: 20,
            ),
            const SizedBox(width: 8),
            Text(
              label,
              style: TextStyle(
                color: isActive ? Colors.white : AppTheme.neutral800,
                fontSize: 13,
                fontWeight: FontWeight.w600,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class QRScannerOverlay extends StatelessWidget {
  final Color overlayColour;

  // Khởi tạo lớp phủ vùng quét.
  const QRScannerOverlay({super.key, required this.overlayColour});

  // Vẽ lớp phủ hướng dẫn căn mã vào khung.
  @override
  Widget build(BuildContext context) {
    double scanArea =
        (MediaQuery.of(context).size.width < 400 ||
            MediaQuery.of(context).size.height < 400)
        ? 250.0
        : 300.0;

    return Stack(
      children: [
        ColorFiltered(
          colorFilter: ColorFilter.mode(overlayColour, BlendMode.srcOut),
          child: Stack(
            children: [
              Container(
                decoration: const BoxDecoration(color: Colors.transparent),
                child: Align(
                  alignment: Alignment.center,
                  child: Container(
                    width: scanArea,
                    height: scanArea,
                    decoration: BoxDecoration(
                      color: Colors.black,
                      borderRadius: BorderRadius.circular(24),
                    ),
                  ),
                ),
              ),
            ],
          ),
        ),
        Align(
          alignment: Alignment.center,
          child: CustomPaint(
            foregroundPainter: BorderPainter(scanArea: scanArea),
            child: SizedBox(width: scanArea + 4, height: scanArea + 4),
          ),
        ),
      ],
    );
  }
}

class BorderPainter extends CustomPainter {
  final double scanArea;

  // Khởi tạo bộ vẽ đường viền.
  BorderPainter({required this.scanArea});

  // Vẽ các lớp theo tọa độ khung.
  @override
  void paint(Canvas canvas, Size size) {
    final width = size.width;
    final height = size.height;
    final borderLength = scanArea * 0.2;
    const strokeWidth = 4.5;
    const radius = 24.0;

    final framePaint = Paint()
      ..color = Colors.white.withValues(alpha: 0.75)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.5;
    canvas.drawRRect(
      RRect.fromRectAndRadius(
        Rect.fromLTWH(0, 0, width, height),
        const Radius.circular(radius),
      ),
      framePaint,
    );

    final paint = Paint()
      ..color = AppTheme.primaryColor
      ..style = PaintingStyle.stroke
      ..strokeWidth = strokeWidth
      ..strokeCap = StrokeCap.round;

    // Top Left
    canvas.drawArc(
      Rect.fromCircle(center: const Offset(radius, radius), radius: radius),
      -3.14,
      1.57,
      false,
      paint,
    );
    canvas.drawLine(const Offset(0, radius), Offset(0, borderLength), paint);
    canvas.drawLine(const Offset(radius, 0), Offset(borderLength, 0), paint);

    // Top Right
    canvas.drawArc(
      Rect.fromCircle(center: Offset(width - radius, radius), radius: radius),
      -1.57,
      1.57,
      false,
      paint,
    );
    canvas.drawLine(
      Offset(width - borderLength, 0),
      Offset(width - radius, 0),
      paint,
    );
    canvas.drawLine(Offset(width, radius), Offset(width, borderLength), paint);

    // Bottom Left
    canvas.drawArc(
      Rect.fromCircle(center: Offset(radius, height - radius), radius: radius),
      1.57,
      1.57,
      false,
      paint,
    );
    canvas.drawLine(
      Offset(0, height - borderLength),
      Offset(0, height - radius),
      paint,
    );
    canvas.drawLine(
      Offset(radius, height),
      Offset(borderLength, height),
      paint,
    );

    // Bottom Right
    canvas.drawArc(
      Rect.fromCircle(
        center: Offset(width - radius, height - radius),
        radius: radius,
      ),
      0,
      1.57,
      false,
      paint,
    );
    canvas.drawLine(
      Offset(width - borderLength, height),
      Offset(width - radius, height),
      paint,
    );
    canvas.drawLine(
      Offset(width, height - borderLength),
      Offset(width, height - radius),
      paint,
    );
  }

  // Kiểm tra có cần vẽ lại khi dữ liệu đổi.
  @override
  bool shouldRepaint(CustomPainter oldDelegate) => false;
}
