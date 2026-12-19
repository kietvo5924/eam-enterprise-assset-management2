# Kết nối tác vụ nền với cấu hình Django.
import os
from celery import Celery
from django.conf import settings

# Đặt mô-đun cấu hình Django mặc định cho Celery.
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

app = Celery('config')

# Truyền đường dẫn dạng chuỗi để tiến trình xử lý không cần tuần tự hóa
# đối tượng cấu hình khi chuyển cho các tiến trình con.
# - Với namespace='CELERY', mọi khóa cấu hình Celery
#   cần có tiền tố CELERY_.
app.config_from_object('django.conf:settings', namespace='CELERY')

# Tìm tác vụ trong các ứng dụng Django đã đăng ký.
app.autodiscover_tasks()

# Đăng ký lịch gọi các tác vụ nền.
@app.on_after_configure.connect
def setup_periodic_tasks(sender, **kwargs):
    from maintenance.tasks import evaluate_triggers
    # Chạy mỗi 60 giây
    sender.add_periodic_task(60.0, evaluate_triggers.s(), name='evaluate-pm-triggers-every-60s')

    # Quét các trường hợp cần báo cấp trên do vi phạm SLA nghiêm trọng mỗi 60 giây
    try:
        from notifications.tasks import periodic_escalation_scan
        sender.add_periodic_task(60.0, periodic_escalation_scan.s(), name='scan-critical-escalations-every-60s')
    except ImportError:
        pass

# Kiểm tra khả năng nhận việc của Celery.
@app.task(bind=True, ignore_result=True)
def debug_task(self):
    print(f'Request: {self.request!r}')
