// Nhãn tiếng Việt cho mã nghiệp vụ phiếu.
/// Display only. Keep the original values in API requests and local storage.
// Đổi mã phiếu thành nhãn tiếng Việt.
String workOrderLabel(String code) => switch (code) {
  'LOW' => 'Thấp',
  'MEDIUM' => 'Trung bình',
  'HIGH' => 'Cao',
  'URGENT' || 'CRITICAL' => 'Khẩn cấp',
  'PASS' => 'Đạt',
  'FAIL' => 'Không đạt',
  _ => code,
};
