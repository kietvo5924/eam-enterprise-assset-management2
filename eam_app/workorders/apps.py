# Đăng ký phân hệ phiếu công việc.
from django.apps import AppConfig


class WorkordersConfig(AppConfig):
    name = 'workorders'

    # Đăng ký xử lý khi ứng dụng Django sẵn sàng.
    def ready(self):
        import workorders.signals  # noqa
