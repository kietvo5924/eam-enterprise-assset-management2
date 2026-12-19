# Cấu trúc bản ghi và quan hệ dữ liệu về tài sản và vị trí.
from django.db import models
from core.models import BaseTenantModel
import uuid

# Một cấp trong cây vị trí, dùng để xác định nơi đặt máy.
class Location(BaseTenantModel):
    ZONE_TYPE_CHOICES = (
        ('FLOORPLAN', 'Mặt bằng tổng thể'),
        ('STANDARD', 'Tiêu chuẩn'),
        ('CONTROLLED', 'Kiểm soát đặc thù / Phòng sạch'),
        ('GENERAL', 'Chung / Toàn nhà máy'),
        ('PRODUCTION', 'Khu vực sản xuất'),
        ('CLEANROOM', 'Phòng sạch'),
        ('WAREHOUSE', 'Kho hàng'),
        ('OFFICE', 'Văn phòng'),
        ('OUTDOOR', 'Ngoài trời'),
        ('RESTRICTED', 'Khu hạn chế'),
        ('STAIRS', 'Cầu thang bộ / Lối chuyển tầng'),
        ('ELEVATOR', 'Thang máy'),
    )

    LOCATION_TYPE_CHOICES = (
        ('SITE', 'Cơ sở'),
        ('BUILDING', 'Tòa nhà'),
        ('FLOOR', 'Tầng'),
        ('ROOM', 'Phòng / Phân khu'),
        ('WAREHOUSE', 'Kho vật tư'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    parent_id = models.CharField(max_length=255, null=True, blank=True)
    code = models.CharField(max_length=64, blank=True, default='')
    name = models.CharField(max_length=255)
    zone_type = models.CharField(max_length=32, choices=ZONE_TYPE_CHOICES, default='STANDARD')
    location_type = models.CharField(max_length=20, choices=LOCATION_TYPE_CHOICES, default='ROOM', blank=True, help_text='Phân loại theo cây tô-pô phân cấp')
    description = models.TextField(null=True, blank=True)
    floorplan_image = models.TextField(blank=True, default='', help_text='URL hoặc Data URI ảnh sơ đồ mặt bằng')
    center_x = models.FloatField(default=0.0, null=True, blank=True)
    center_y = models.FloatField(default=0.0, null=True, blank=True)
    floor_level = models.SmallIntegerField(default=1)
    pixel_to_meter_ratio = models.FloatField(default=10.0, null=True, blank=True, help_text='Tỷ lệ quy đổi pixel sang mét trên sơ đồ mặt bằng (mặc định 10px = 1m)')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+', db_column='created_by', db_constraint=False)
    updated_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+', db_column='updated_by', db_constraint=False)
    
    # Lấy số tầng của vị trí.
    @property
    def floor_number(self):
        return self.floor_level

    # Lấy số tầng của vị trí.
    @floor_number.setter
    def floor_number(self, value):
        self.floor_level = value

    # Tra khu vực cấp trên.
    def get_parent_location(self):
        """Trả về thực thể Location cha một cách an toàn."""
        if not self.parent_id:
            return None
        return Location.objects.filter(tenant=self.tenant, id=self.parent_id).first()

    class Meta:
        db_table = 'locations'
        indexes = [
            models.Index(fields=['tenant', 'code']),
            models.Index(fields=['tenant', 'zone_type']),
            models.Index(fields=['tenant', 'location_type']),
        ]

    # Tạo nhãn hiển thị từ name, code.
    def __str__(self):
        return f"{self.name} ({self.code})" if self.code else self.name

# Nhóm các tài sản cùng loại.
class AssetCategory(BaseTenantModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255)
    description = models.TextField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+', db_column='created_by', db_constraint=False)
    updated_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+', db_column='updated_by', db_constraint=False)
    
    class Meta:
        db_table = 'asset_categories'
        unique_together = (('name', 'tenant'),)

    # Tạo nhãn hiển thị từ name.
    def __str__(self):
        return self.name

# Mẫu quy định các cấp khi tổ chức cây tài sản.
class HierarchyTemplate(BaseTenantModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255)
    path = models.CharField(max_length=255, null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+', db_column='created_by', db_constraint=False)
    updated_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+', db_column='updated_by', db_constraint=False)
    
    class Meta:
        db_table = 'hierarchy_templates'
        unique_together = (('name', 'tenant'),)

    # Tạo nhãn hiển thị từ name.
    def __str__(self):
        return self.name

# Danh mục và tồn kho của một phụ tùng.
class SparePart(BaseTenantModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255)
    part_number = models.CharField(max_length=255, null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    location = models.ForeignKey(Location, on_delete=models.SET_NULL, null=True, blank=True, related_name='spare_parts')
    quantity_in_stock = models.DecimalField(max_digits=19, decimal_places=2, default=0.00)
    unit_cost = models.DecimalField(max_digits=19, decimal_places=2, null=True, blank=True)
    lead_time_days = models.IntegerField(default=7, help_text='Thời gian chờ nhập hàng (ngày)')
    min_stock_level = models.DecimalField(max_digits=19, decimal_places=2, default=1.00, help_text='Mức tồn kho an toàn tối thiểu')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'spare_parts'

    # Tạo nhãn hiển thị từ name.
    def __str__(self):
        return self.name

# Hồ sơ máy liên kết vị trí với lịch sử đo và bảo trì.
class Asset(BaseTenantModel):
    STATUS_CHOICES = (
        ('OPERATIONAL', 'Operational'),
        ('OPERATING', 'Operating'),
        ('DOWN', 'Down'),
        ('MAINTENANCE', 'Maintenance'),
        ('RETIRED', 'Retired'),
        ('SCRAPPED', 'Scrapped'),
        ('DISPOSED', 'Disposed'),
        ('DECOMMISSIONED', 'Decommissioned'),
        ('DRAFT', 'Draft'),
        ('LOST', 'Lost'),
        ('SOLD', 'Sold'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    category = models.ForeignKey(AssetCategory, on_delete=models.SET_NULL, null=True, blank=True, related_name='assets')
    parent_id = models.CharField(max_length=255, null=True, blank=True)
    name = models.CharField(max_length=255)
    serial_number = models.CharField(max_length=100, null=True, blank=True)
    model = models.CharField(max_length=100, null=True, blank=True)
    manufacturer = models.CharField(max_length=100, null=True, blank=True)
    purchase_date = models.DateField(null=True, blank=True)
    value = models.DecimalField(max_digits=19, decimal_places=2, null=True, blank=True)
    purchase_cost = models.DecimalField(max_digits=19, decimal_places=2, null=True, blank=True)
    salvage_value = models.DecimalField(max_digits=19, decimal_places=2, default=0.00)
    useful_life_years = models.IntegerField(default=5)
    capitalized_cost = models.DecimalField(max_digits=19, decimal_places=2, default=0.00)
    capitalized_date = models.DateField(null=True, blank=True)
    ASSET_TYPE_CHOICES = (
        ('MACHINERY', 'Machinery & Rotating Equipment / Thiết bị cơ điện'),
        ('STATIC', 'Static & Passive Asset / Tài sản tĩnh, nội thất'),
    )

    status = models.CharField(max_length=50, choices=STATUS_CHOICES, default='OPERATIONAL')
    asset_type = models.CharField(
        max_length=20,
        choices=ASSET_TYPE_CHOICES,
        default='MACHINERY',
        db_index=True,
        help_text='Bản chất tài sản: MACHINERY (đo rung nhiệt, RUL LSTM) hoặc STATIC (kiểm tra định tính, khấu hao)'
    )
    location = models.ForeignKey(Location, on_delete=models.SET_NULL, null=True, blank=True, related_name='assets')
    hierarchy_template = models.ForeignKey(HierarchyTemplate, on_delete=models.SET_NULL, null=True, blank=True, related_name='assets')
    qr_code = models.CharField(max_length=100)
    is_trackable = models.BooleanField(default=True, db_index=True)
    is_active = models.BooleanField(default=True)
    coords_x = models.FloatField(default=0.0, null=True, blank=True)
    coords_y = models.FloatField(default=0.0, null=True, blank=True)
    floor_level = models.SmallIntegerField(default=1)
    zone_id = models.CharField(max_length=64, blank=True, default='')

    # 11.7. Chấm công sinh trắc học và kiểm tra phạm vi BLE bằng ESP32
    require_ble_beacon = models.BooleanField(default=True, help_text='Bắt buộc quét sóng ESP32 BLE Beacon 50m khi điểm danh')
    ble_beacon_uuid = models.CharField(max_length=64, null=True, blank=True, default='e2c56db5-dffb-48d2-b060-d0f5a71096e0')
    ble_mac_address = models.CharField(max_length=32, null=True, blank=True)

    # 11.5. Dữ liệu dự đoán tuổi thọ còn lại RUL bằng LSTM
    RUL_RISK_CHOICES = (
        ('CALIBRATING', 'Calibrating'),
        ('LOW', 'Low Risk'),
        ('MEDIUM', 'Medium Risk'),
        ('HIGH', 'High Risk'),
        ('CRITICAL', 'Critical Risk'),
        ('HEALTHY', 'Healthy'),
        ('WARNING', 'Warning'),
        ('STANDBY', 'Standby'),
        ('UNHEALTHY_BASELINE', 'Unhealthy Baseline'),
    )
    primary_spare_part = models.ForeignKey(
        'assets.SparePart',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='primary_assets',
        help_text='Vật tư / Vòng bi phụ tùng cốt lõi chính của tài sản'
    )
    current_rul_days = models.FloatField(null=True, blank=True, help_text='Thời gian hoạt động hữu ích còn lại dự đoán (ngày vận hành)')
    current_rul_calendar_days = models.FloatField(null=True, blank=True, help_text='Thời gian còn lại quy đổi theo ngày dương lịch')
    duty_cycle_ratio = models.FloatField(default=1.0, help_text='Hệ số chu kỳ phụ tải luân phiên (0.1 - 1.0, mặc định 1.0)')
    rul_confidence_lower = models.FloatField(null=True, blank=True, help_text='Cận dưới khoảng tin cậy 90% (ngày)')
    rul_confidence_upper = models.FloatField(null=True, blank=True, help_text='Cận trên khoảng tin cậy 90% (ngày)')
    rul_risk_level = models.CharField(max_length=20, choices=RUL_RISK_CHOICES, default='CALIBRATING', db_index=True)
    is_phantom_recovery = models.BooleanField(default=False, help_text='Cờ phát hiện bẫy hồi phục ảo sau bôi trơn/siết ốc')
    rapid_degradation_alert = models.BooleanField(default=False, help_text='Cờ cảnh báo gia tốc suy thoái đột biến')
    last_core_overhaul_at = models.DateTimeField(null=True, blank=True, help_text='Thời điểm đại tu / thay thế cụm cốt lõi gần nhất')
    last_rul_predicted_at = models.DateTimeField(null=True, blank=True, help_text='Thời điểm chạy mô hình dự đoán RUL gần nhất')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+', db_column='created_by', db_constraint=False)
    updated_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+', db_column='updated_by', db_constraint=False)

    # Lấy số tầng của vị trí.
    @property
    def floor_number(self):
        return self.floor_level

    # Lấy số tầng của vị trí.
    @floor_number.setter
    def floor_number(self, value):
        self.floor_level = value

    # Xác định giá mua dùng để tính toán.
    @property
    def effective_purchase_cost(self):
        if self.purchase_cost is not None:
            return self.purchase_cost
        return self.value or 0

    class Meta:
        db_table = 'assets'
        unique_together = (('qr_code', 'tenant'),)
        indexes = [
            models.Index(fields=['tenant', 'is_trackable', 'status']),
        ]

    # Tạo nhãn hiển thị từ name.
    def __str__(self):
        return self.name

    # Ghi thay đổi của bản ghi.
    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.tenant_id:
            try:
                from analytics.services import DashboardCacheService
                DashboardCacheService.invalidate_all(self.tenant_id)
            except Exception:
                pass

# Một giá trị của một chỉ số tại thời điểm đo.
class MeterReading(BaseTenantModel):
    MACHINE_STATE_CHOICES = (
        ('RUNNING', 'Running'),
        ('WARM_UP', 'Warm-Up'),
        ('IDLE', 'Idle'),
        ('STANDBY', 'Standby'),
    )

    MEASUREMENT_PHASE_CHOICES = (
        ('ROUTINE', 'Routine / Giám sát tuần tra định kỳ'),
        ('PRE_REPAIR_DIAGNOSTIC', 'Pre-Repair Diagnostic / Đo chẩn đoán ban đầu'),
        ('POST_REPAIR_ACCEPTANCE', 'Post-Repair Acceptance / Đo nghiệm thu sau sửa chữa'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    round_id = models.UUIDField(null=True, blank=True, db_index=True, help_text='Mã UUID phiên đo đồng bộ đa kênh')
    checklist_item = models.ForeignKey(
        'workorders.WorkOrderChecklistItem',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='meter_readings',
        help_text='Mục checklist liên kết sinh ra số đo này'
    )
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name='meter_readings')
    metric_code = models.CharField(max_length=64, default='VIBRATION')
    reading_value = models.DecimalField(max_digits=19, decimal_places=2)
    reading_date = models.DateTimeField()
    unit = models.CharField(max_length=50, null=True, blank=True)
    ambient_temperature = models.FloatField(null=True, blank=True)
    load_factor = models.FloatField(default=1.0, null=True, blank=True, help_text='Hệ số phụ tải của máy tại thời điểm đo (0.0 - 2.0, định mức 1.0)')
    motor_current_amp = models.FloatField(null=True, blank=True, help_text='Dòng điện động cơ đo được (Ampe)')
    shaft_rpm = models.FloatField(null=True, blank=True, help_text='Tốc độ vòng quay trục (RPM)')
    machine_state = models.CharField(max_length=20, choices=MACHINE_STATE_CHOICES, default='RUNNING')
    measurement_phase = models.CharField(max_length=32, choices=MEASUREMENT_PHASE_CHOICES, default='ROUTINE', db_index=True)
    is_pre_repair = models.BooleanField(default=False)
    is_suppressed = models.BooleanField(default=False)
    recorded_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='recorded_meter_readings')
    work_order = models.ForeignKey('workorders.WorkOrder', on_delete=models.SET_NULL, null=True, blank=True, related_name='meter_readings')
    remarks = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'meter_readings'
        indexes = [
            models.Index(fields=['tenant', 'asset', 'metric_code', 'reading_date']),
            models.Index(fields=['tenant', 'asset', 'machine_state']),
            models.Index(fields=['tenant', 'asset', 'round_id']),
            models.Index(fields=['tenant', 'asset', 'measurement_phase']),
        ]

    # Tạo nhãn hiển thị từ asset, metric_code, reading_value, unit.
    def __str__(self):
        return f"{self.asset.name} - {self.metric_code}: {self.reading_value} {self.unit or ''}"

    # Đọc giá trị đo.
    @property
    def value(self):
        return float(self.reading_value) if self.reading_value is not None else 0.0

    # Đọc giá trị đo.
    @value.setter
    def value(self, val):
        self.reading_value = val

    # Lấy thời điểm ghi số đo.
    @property
    def recorded_at(self):
        return self.reading_date

    # Lấy thời điểm ghi số đo.
    @recorded_at.setter
    def recorded_at(self, val):
        self.reading_date = val


# Theo dõi bất thường từ khi phát hiện đến khi xử lý.
class AssetAnomalyAlert(BaseTenantModel):
    STATUS_CHOICES = (
        ('OPEN', 'Open'),
        ('ACKNOWLEDGED', 'Acknowledged'),
        ('RESOLVED', 'Resolved'),
        ('FALSE_ALARM', 'False Alarm'),
    )

    SEVERITY_CHOICES = (
        ('WARNING', 'Warning'),
        ('CRITICAL', 'Critical'),
    )

    METRIC_TYPE_CHOICES = (
        ('SINGLE_METRIC', 'Single Metric'),
        ('MULTIVARIATE', 'Multivariate'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name='anomaly_alerts')
    reading = models.ForeignKey(MeterReading, on_delete=models.SET_NULL, null=True, blank=True, related_name='anomaly_alerts')
    metric_type = models.CharField(max_length=32, choices=METRIC_TYPE_CHOICES, default='SINGLE_METRIC')
    metric_code = models.CharField(max_length=64, default='VIBRATION')
    current_value = models.FloatField()
    z_score = models.FloatField(null=True, blank=True)
    anomaly_score = models.FloatField(null=True, blank=True)
    trend_slope = models.FloatField(null=True, blank=True)
    predicted_failure_date = models.DateField(null=True, blank=True)
    days_remaining = models.IntegerField(null=True, blank=True)
    severity = models.CharField(max_length=16, choices=SEVERITY_CHOICES, default='WARNING')
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default='OPEN')
    occurrence_count = models.IntegerField(default=1)
    is_suppressed = models.BooleanField(default=False)
    draft_work_order = models.ForeignKey('workorders.WorkOrder', on_delete=models.SET_NULL, null=True, blank=True, related_name='anomaly_alerts')
    message = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_detected_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'asset_anomaly_alerts'
        ordering = ['-last_detected_at']
        indexes = [
            models.Index(fields=['tenant', 'asset', 'status']),
            models.Index(fields=['tenant', 'status']),
        ]

    # Tạo nhãn hiển thị từ asset, metric_code, severity, status.
    def __str__(self):
        return f"Alert {self.asset.name} - {self.metric_code} ({self.severity} / {self.status})"

# Dấu vết biến động kho để đối chiếu số lượng và nguồn xuất nhập.
class StockTransaction(BaseTenantModel):
    TRANSACTION_TYPE_CHOICES = (
        ('ISSUE', 'Issue / Xuất kho'),
        ('RECEIPT', 'Receipt / Nhập kho GRN'),
        ('RETURN', 'Return / Hoàn trả'),
        ('ADJUSTMENT', 'Adjustment / Điều chỉnh'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    spare_part = models.ForeignKey(SparePart, on_delete=models.CASCADE, related_name='stock_transactions')
    work_order = models.ForeignKey('workorders.WorkOrder', on_delete=models.SET_NULL, null=True, blank=True, related_name='stock_transactions')
    transaction_type = models.CharField(max_length=50, choices=TRANSACTION_TYPE_CHOICES, default='ISSUE')
    quantity = models.DecimalField(max_digits=19, decimal_places=2)
    unit_price = models.DecimalField(max_digits=19, decimal_places=2, default=0.00)
    total_amount = models.DecimalField(max_digits=19, decimal_places=2, default=0.00)
    cost_center_snapshot = models.CharField(max_length=255, null=True, blank=True)
    issue_date = models.DateTimeField()
    is_variance_adjustment = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'stock_transactions'
        indexes = [
            models.Index(fields=['tenant', 'transaction_type', 'issue_date']),
            models.Index(fields=['tenant', 'work_order']),
        ]

    # Tạo nhãn hiển thị từ transaction_type, spare_part, quantity.
    def __str__(self):
        return f"{self.transaction_type} - {self.spare_part.name} - Qty: {self.quantity}"


# Loại dụng cụ dùng chung cho nhiều thiết bị vật lý.
class Tool(BaseTenantModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=255)
    location = models.ForeignKey(Location, on_delete=models.SET_NULL, null=True, blank=True, related_name='tools')
    available_quantity = models.IntegerField(default=1)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'tools'
        unique_together = (('code', 'tenant'),)
        indexes = [
            models.Index(fields=['tenant', 'code']),
        ]

    # Tạo nhãn hiển thị từ name, code, available_quantity.
    def __str__(self):
        return f"{self.name} ({self.code}) - Avail: {self.available_quantity}"


# Một dụng cụ cụ thể có thể cấp phát và theo dõi hiệu chuẩn.
class ToolInstance(BaseTenantModel):
    INSPECTION_CHOICES = (
        ('PASSED', 'Đạt chuẩn'),
        ('DUE_SOON', 'Sắp đến hạn'),
        ('EXPIRED', 'Quá hạn kiểm định'),
    )
    STATUS_CHOICES = (
        ('AVAILABLE', 'Khả dụng'),
        ('IN_USE', 'Đang sử dụng'),
        ('MAINTENANCE', 'Đang bảo dưỡng'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tool = models.ForeignKey(Tool, on_delete=models.CASCADE, related_name='instances')
    serial_number = models.CharField(max_length=100)
    asset_tag = models.CharField(max_length=100, blank=True, default='')
    calibration_date = models.DateField(null=True, blank=True, help_text='Ngày kiểm định/hiệu chuẩn gần nhất')
    calibration_due_date = models.DateField(null=True, blank=True, help_text='Ngày đến hạn hiệu chuẩn tiếp theo')
    inspection_status = models.CharField(max_length=20, choices=INSPECTION_CHOICES, default='PASSED')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='AVAILABLE')
    notes = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'tool_instances'
        unique_together = (('tenant', 'tool', 'serial_number'),)
        indexes = [
            models.Index(fields=['tenant', 'inspection_status']),
            models.Index(fields=['tenant', 'status']),
            models.Index(fields=['tenant', 'calibration_due_date']),
        ]

    # Tạo nhãn hiển thị từ tool, serial_number, status.
    def __str__(self):
        return f"{self.tool.name} - SN: {self.serial_number} ({self.status})"

    # Kiểm tra hiệu lực hiệu chuẩn dụng cụ.
    @property
    def is_calibration_valid(self):
        from django.utils import timezone
        if self.inspection_status == 'EXPIRED':
            return False
        if self.calibration_due_date and self.calibration_due_date < timezone.now().date():
            return False
        return True


# Khoảng thời gian giữ dụng cụ cho công việc.
class ToolReservation(BaseTenantModel):
    STATUS_CHOICES = (
        ('RESERVED', 'Reserved / Đã giữ chỗ'),
        ('IN_USE', 'In Use / Đang xuất dùng'),
        ('RETURNED', 'Returned / Đã hoàn trả'),
        ('CANCELLED', 'Cancelled / Đã hủy'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tool = models.ForeignKey(Tool, on_delete=models.CASCADE, related_name='reservations')
    tool_instance = models.ForeignKey(ToolInstance, on_delete=models.SET_NULL, null=True, blank=True, related_name='reservations')
    work_order = models.ForeignKey('workorders.WorkOrder', on_delete=models.CASCADE, related_name='tool_reservations')
    reserved_quantity = models.IntegerField(default=1)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='RESERVED')
    reserved_at = models.DateTimeField(auto_now_add=True)
    returned_at = models.DateTimeField(null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'tool_reservations'
        indexes = [
            models.Index(fields=['tenant', 'work_order', 'status']),
            models.Index(fields=['tenant', 'tool', 'status']),
        ]

    # Tạo nhãn hiển thị từ tool, reserved_quantity, work_order_id, status.
    def __str__(self):
        return f"Reservation of {self.tool.code} (x{self.reserved_quantity}) for WO-{str(self.work_order_id)[:8]} [{self.status}]"


# Kết quả ước tính tuổi thọ tại một lần dự báo.
class AssetRulPrediction(BaseTenantModel):
    TRIGGER_SOURCE_CHOICES = (
        ('MANUAL', 'Manual User Trigger / Kích hoạt thủ công'),
        ('ANOMALY_TRIGGER_11_4', 'Phase 11.4 Anomaly Trigger / Kích hoạt từ phát hiện dị biệt'),
        ('METER_LOG', 'Meter Log Routine / Lưu số đo định kỳ'),
        ('WEEKLY_SCAN', 'Weekly Scheduled Scan / Quét định kỳ hàng tuần'),
    )

    ACTION_TAKEN_CHOICES = (
        ('CALIBRATING', 'Calibrating / Đang hiệu chuẩn'),
        ('NORMAL_MONITORING', 'Normal Monitoring / Theo dõi bình thường'),
        ('CHECK_INVENTORY', 'Check Inventory / Kiểm tra phụ tùng kho'),
        ('DRAFT_PM_CREATED', 'Draft PM Created / Tự động tạo bản thảo PM đón đầu'),
        ('URGENT_PM_CREATED', 'Urgent PM Created / Tạo phiếu PM khẩn cấp do suy thoái đột biến'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name='rul_predictions')
    predicted_rul_op_days = models.FloatField(help_text='RUL dự đoán tính theo ngày vận hành thực tế')
    predicted_rul_cal_days = models.FloatField(help_text='RUL dự đoán tính theo ngày dương lịch')
    confidence_lower = models.FloatField(help_text='Cận dưới khoảng tin cậy 90%')
    confidence_upper = models.FloatField(help_text='Cận trên khoảng tin cậy 90%')
    std_deviation = models.FloatField(default=0.0, help_text='Độ lệch chuẩn Monte Carlo Dropout')
    risk_level = models.CharField(max_length=20, choices=Asset.RUL_RISK_CHOICES, db_index=True)
    trigger_source = models.CharField(max_length=32, choices=TRIGGER_SOURCE_CHOICES, default='MANUAL')
    load_factor_average = models.FloatField(default=1.0, help_text='Hệ số phụ tải trung bình trong cửa sổ 30 mẫu')
    input_window_samples_count = models.IntegerField(default=30, help_text='Số lượng mẫu đo hợp lệ đưa vào mô hình')
    is_phantom_recovery = models.BooleanField(default=False, help_text='Cờ phát hiện bẫy hồi phục ảo')
    rapid_degradation_rate = models.FloatField(null=True, blank=True, help_text='Tốc độ sụt giảm RUL (ngày sụt giảm/lần đo)')
    action_taken = models.CharField(max_length=64, choices=ACTION_TAKEN_CHOICES, default='NORMAL_MONITORING')
    work_order = models.ForeignKey('workorders.WorkOrder', on_delete=models.SET_NULL, null=True, blank=True, related_name='rul_predictions')
    model_version = models.CharField(max_length=32, default='v1.0.0-cpu')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'asset_rul_predictions'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['tenant', 'asset', '-created_at']),
            models.Index(fields=['tenant', 'risk_level']),
        ]

    # Tạo nhãn hiển thị từ asset, predicted_rul_op_days, risk_level, created_at.
    def __str__(self):
        return f"{self.asset.name} RUL: {self.predicted_rul_op_days}d ({self.risk_level}) [{self.created_at}]"


