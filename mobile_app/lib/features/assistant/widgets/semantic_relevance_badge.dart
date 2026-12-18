// Hiển thị mức độ khớp tài liệu.
import 'package:material_ui/material_ui.dart';
import 'package:phosphoricons_flutter/phosphoricons_flutter.dart';
import '../models/assistant_message.dart';

class SemanticRelevanceBadge extends StatelessWidget {
  final SemanticRelevance relevance;

  // Khởi tạo nhãn mức khớp.
  const SemanticRelevanceBadge({
    super.key,
    required this.relevance,
  });

  // Biểu diễn mức độ khớp bằng nhãn trên màn hình.
  @override
  Widget build(BuildContext context) {
    final percent = (relevance.score * 100).clamp(0, 100).round();

    Color bgColor;
    Color textColor;
    Color borderColor;
    IconData iconData;
    String label;

    if (relevance.isEmergency) {
      bgColor = const Color(0xFFFEE2E2);
      textColor = const Color(0xFFDC2626);
      borderColor = const Color(0xFFFCA5A5);
      iconData = PhosphorIconsFill.warningOctagon;
      label = 'KHẨN CẤP: Giao thức an toàn sinh mạng';
    } else if (relevance.isHighConfidence) {
      bgColor = const Color(0xFFECFDF5);
      textColor = const Color(0xFF059669);
      borderColor = const Color(0xFFA7F3D0);
      iconData = PhosphorIconsFill.sealCheck;
      label = 'Độ tin cậy cao ($percent% khớp ngữ nghĩa)';
    } else if (relevance.isMediumConfidence) {
      bgColor = const Color(0xFFFFFBEB);
      textColor = const Color(0xFFD97706);
      borderColor = const Color(0xFFFDE68A);
      iconData = PhosphorIconsFill.warning;
      label = 'Độ tin cậy trung bình ($percent% - Cần đối chiếu)';
    } else {
      bgColor = const Color(0xFFF1F5F9);
      textColor = const Color(0xFF64748B);
      borderColor = const Color(0xFFCBD5E1);
      iconData = PhosphorIconsFill.info;
      label = 'Độ tin cậy thấp ($percent% - Ngưỡng an toàn)';
    }

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: bgColor,
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: borderColor, width: 1),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(iconData, size: 14, color: textColor),
          const SizedBox(width: 6),
          Flexible(
            child: Text(
              label,
              style: TextStyle(
                color: textColor,
                fontSize: 11,
                fontWeight: FontWeight.w700,
              ),
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
            ),
          ),
        ],
      ),
    );
  }
}
