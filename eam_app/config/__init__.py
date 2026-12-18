# Khởi tạo gói cấu hình hệ thống.
from .celery import app as celery_app

__all__ = ('celery_app',)