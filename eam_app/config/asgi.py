# Cung cấp ứng dụng Django cho máy chủ ASGI.
"""
Cấu hình ASGI của dự án.

Máy chủ ASGI gọi biến cấp mô-đun ``application``.

Xem thêm tài liệu tại
https://docs.djangoproject.com/en/6.1/howto/deployment/asgi/
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

application = get_asgi_application()
