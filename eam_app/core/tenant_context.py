# Quản lý doanh nghiệp hiện tại trong ngữ cảnh xử lý.
import threading

_thread_local = threading.local()

# Gắn doanh nghiệp vào ngữ cảnh xử lý.
def set_current_tenant(tenant_id):
    _thread_local.tenant_id = tenant_id

# Đọc doanh nghiệp của yêu cầu hiện tại.
def get_current_tenant():
    return getattr(_thread_local, 'tenant_id', None)

# Xóa ngữ cảnh để yêu cầu sau không dùng nhầm doanh nghiệp.
def clear_current_tenant():
    if hasattr(_thread_local, 'tenant_id'):
        del _thread_local.tenant_id
