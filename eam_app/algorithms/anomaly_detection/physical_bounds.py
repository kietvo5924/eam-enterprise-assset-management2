# [Bất thường cảm biến] Giới hạn vật lý và trường hợp tài sản tĩnh.
from rest_framework.exceptions import ValidationError

# Giới hạn vật lý khả thi cho các chỉ số đo đạc công nghiệp (Quy Tắc 10 & TC-ANOM-09)
PHYSICAL_BOUNDS = {
    'TEMPERATURE': (-50.0, 250.0),    # °C (hỗ trợ cả kho lạnh âm sâu và máy sấy công nghiệp)
    'VIBRATION': (0.0, 50.0),         # mm/s (hỗ trợ máy dừng nghỉ hoặc cân bằng chuẩn 0.0 mm/s)
    'PRESSURE': (-1.0, 100.0),        # bar (hỗ trợ áp suất chân không và áp suất cao)
    'CURRENT': (0.0, 1000.0),         # A
    'VOLTAGE': (0.0, 1000.0),         # V (hạ thế / động cơ công nghiệp tiêu chuẩn)
    'RPM': (0.0, 50000.0),            # v/p
    'FLOW_RATE': (0.0, 10000.0),      # m³/h
    'OIL_LEVEL': (0.0, 100.0),        # %
    'LEVEL': (0.0, 100.0),            # %
    'RUN_HOURS': (0.0, 1000000.0),    # h
    'NOISE': (0.0, 160.0),            # dB
}

STATIC_CATEGORY_KEYWORDS = [
    'bàn ghế',
    'giường bệnh',
    'tủ tài liệu',
    'tài sản tĩnh',
    'furniture',
    'static',
    'fixtures',
    'office furniture',
    'văn phòng phẩm'
]


# Loại giá trị vô lý về mặt vật lý trước khi xét bất thường.
# TRA CỨU | Kiểm tra giới hạn vật lý để nhận diện số đo vô lý.
def validate_physical_bounds(metric_code: str, value: float) -> bool:
    """
    Kiểm tra tính hợp lệ về mặt vật lý của giá trị đo (Quy Tắc 10).
    Nếu vượt quá ngưỡng vật lý khả thi, ném ngoại lệ ValidationError (HTTP 400 Bad Request).
    Trả về True nếu giá trị hợp lệ.
    """
    if metric_code is None:
        return True

    code = str(metric_code).strip().upper()
    try:
        val = float(value)
        import math
        if math.isnan(val) or math.isinf(val):
            raise ValidationError(f"Giá trị đo không được là NaN hoặc vô cực.")
    except (ValueError, TypeError):
        raise ValidationError(f"Giá trị đo không hợp lệ: {value}")

    if code in PHYSICAL_BOUNDS:
        min_val, max_val = PHYSICAL_BOUNDS[code]
        if val < min_val or val > max_val:
            raise ValidationError(
                f"Giá trị đo {val} vượt giới hạn vật lý khả thi cho chỉ số {code} [{min_val}, {max_val}]."
            )

    return True


# Nhận diện tài sản tĩnh để tránh áp dụng tiêu chí của máy đang vận hành.
def is_static_asset(asset) -> bool:
    """
    Nhận diện tài sản tĩnh (bàn ghế, tủ tài liệu, giường bệnh...) (Quy Tắc 10 & TC-ANOM-10).
    Tài sản tĩnh không chạy các mô hình AI rung nhiệt, mà chuyển sang checklist định tính.
    """
    if asset is None:
        return False

    # 1. Kiểm tra thuộc tính tường minh asset_type do người dùng cấu hình
    asset_type = getattr(asset, 'asset_type', None)
    if asset_type == 'STATIC':
        return True
    if asset_type == 'MACHINERY':
        return False

    # Nếu cờ is_trackable bị tắt
    if hasattr(asset, 'is_trackable') and asset.is_trackable is False:
        return True

    # Nếu có thuộc tính is_static trực tiếp
    if getattr(asset, 'is_static', False):
        return True

    return False


# Chọn nội dung kiểm tra phù hợp với tài sản tĩnh.
def get_static_asset_checklist(asset) -> dict:
    """
    Tạo cấu trúc phiếu kiểm tra định tính (Pass/Fail Checklist) cho tài sản tĩnh.
    """
    return {
        "isStatic": True,
        "assetId": str(asset.id) if asset else None,
        "assetName": asset.name if asset else "",
        "message": "Tài sản tĩnh: Áp dụng phiếu kiểm tra ngoại quan định tính (Pass/Fail). Không kích hoạt mô hình AI rung/nhiệt.",
        "checklist": [
            {"id": "CHK_01", "name": "Kiểm tra ngoại quan, trầy xước, móp méo", "status": "PENDING"},
            {"id": "CHK_02", "name": "Độ vững chắc của kết cấu và chân đế", "status": "PENDING"},
            {"id": "CHK_03", "name": "Vệ sinh công nghiệp và môi trường xung quanh", "status": "PENDING"},
            {"id": "CHK_04", "name": "Tem nhãn tài sản & mã QR nhận diện", "status": "PENDING"},
        ]
    }
