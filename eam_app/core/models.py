# Cấu trúc bản ghi và quan hệ dữ liệu về dữ liệu dùng chung.
import uuid
from django.db import models
from core.tenant_context import get_current_tenant

# Đơn vị dùng để tách dữ liệu giữa các doanh nghiệp.
class Tenant(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255)
    logo_url = models.URLField(max_length=1024, null=True, blank=True)
    timezone = models.CharField(max_length=100, default='UTC')
    tenant_code = models.CharField(max_length=100, unique=True, null=True, blank=True)
    service_plan = models.CharField(max_length=50, default='FREE')
    status = models.CharField(max_length=50, default='ACTIVE')
    enable_tsp_routing = models.BooleanField(default=True, help_text='Bật/tắt tính năng tối ưu hóa lộ trình di chuyển TSP')
    theme_color = models.CharField(max_length=50, default='cyan', help_text='Màu sắc chủ đạo thương hiệu (cyan, emerald, navy, indigo, amber)')
    enable_ai_hungarian = models.BooleanField(default=True, help_text='Bật/tắt tối ưu phân công công việc Hungarian')
    enable_ai_genetic = models.BooleanField(default=True, help_text='Bật/tắt điều độ lịch bảo trì di truyền GA')
    enable_ai_rul = models.BooleanField(default=True, help_text='Bật/tắt dự đoán tuổi thọ còn lại RUL')
    enable_ai_anomaly_detection = models.BooleanField(default=True, help_text='Bật/tắt phát hiện dị thường cảm biến và ISO 10816')
    enable_ai_cost_forecasting = models.BooleanField(default=True, help_text='Bật/tắt dự báo chi phí bảo trì tương lai')
    enable_geofencing = models.BooleanField(default=True, help_text='Bật/tắt kiểm soát không gian vi định vị BLE ESP32')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'tenants'

    # Tạo nhãn hiển thị từ name.
    def __str__(self):
        return self.name

# Áp dụng phạm vi doanh nghiệp cho truy vấn mặc định.
# TRA CỨU | Lọc dữ liệu theo doanh nghiệp hiện tại để cách ly dữ liệu nhiều khách hàng.
class TenantManager(models.Manager):
    # Giới hạn tập bản ghi dùng cho yêu cầu.
    def get_queryset(self):
        queryset = super().get_queryset()
        tenant_id = get_current_tenant()
        # Bộ lọc chỉ có hiệu lực khi đã đặt ngữ cảnh. Tác vụ ngoài yêu cầu web cần xác định rõ doanh nghiệp.
        if tenant_id:
            return queryset.filter(tenant_id=tenant_id)
        return queryset

# Các trường dùng chung cho bản ghi thuộc một doanh nghiệp.
class BaseTenantModel(models.Model):
    # Using a string to refer to 'core.Tenant' prevents circular imports
    # In Java, this is just a raw tenant_id string converted to UUID. We map it nicely using Django ORM.
    tenant = models.ForeignKey(
        'core.Tenant', 
        on_delete=models.CASCADE, 
        db_column='tenant_id',
        related_name='%(class)s_set'
    )

    objects = TenantManager()
    all_objects = models.Manager() # useful for bypassing tenant filter (e.g. background tasks or admin)

    class Meta:
        abstract = True

    # Ghi thay đổi của bản ghi.
    def save(self, *args, **kwargs):
        is_new = self._state.adding
        if not self.tenant_id:
            current_tenant_id = get_current_tenant()
            if current_tenant_id:
                self.tenant_id = current_tenant_id
        super().save(*args, **kwargs)
# Bỏ qua bản ghi nhật ký để việc ghi nhật ký không tự gọi lại chính nó.

        if self.__class__.__name__ != 'AuditLog':
            from core.models import AuditLog
            from core.audit_context import get_current_user_id
            user_id = get_current_user_id() or 'system'
            action = 'CREATE' if is_new else 'UPDATE'
            # Use all_objects to bypass tenant check when creating audit logs internally
            AuditLog.all_objects.create(
                tenant_id=self.tenant_id,
                user_id=user_id,
                action_type=action,
                entity_type=self.__class__.__name__,
                entity_id=str(self.pk)
            )

    # Xóa bản ghi.
    def delete(self, *args, **kwargs):
        # Giữ mã bản ghi trước khi xóa vì Django có thể đặt lại khóa chính sau thao tác này.
        tenant_id = self.tenant_id
        pk = str(self.pk)
        class_name = self.__class__.__name__
        
        super().delete(*args, **kwargs)
        
        if class_name != 'AuditLog':
            from core.models import AuditLog
            from core.audit_context import get_current_user_id
            user_id = get_current_user_id() or 'system'
            AuditLog.all_objects.create(
                tenant_id=tenant_id,
                user_id=user_id,
                action_type='DELETE',
                entity_type=class_name,
                entity_id=pk
            )

# Bản ghi mẫu dùng để thử cơ chế tách dữ liệu.
class DummyTenantModel(BaseTenantModel):
    name = models.CharField(max_length=50)

    class Meta:
        db_table = 'dummy_tenant_models'

# Lưu dấu vết người thao tác và thay đổi đã thực hiện.
# TRA CỨU | Nhật ký thao tác. Cấu trúc bản ghi dùng để truy vết thay đổi.
class AuditLog(BaseTenantModel):
    ACTION_CHOICES = (
        ('CREATE', 'Create'),
        ('UPDATE', 'Update'),
        ('DELETE', 'Delete'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user_id = models.CharField(max_length=255, null=True, blank=True)
    action_type = models.CharField(max_length=50)
    entity_type = models.CharField(max_length=255)
    entity_id = models.CharField(max_length=255)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'audit_logs'
