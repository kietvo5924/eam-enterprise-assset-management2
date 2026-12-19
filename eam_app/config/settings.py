# Khai báo kết nối và tham số cho cấu hình hệ thống.
"""
Cấu hình Django của dự án.

Tạo bằng 'django-admin startproject' với Django 6.1.

Xem thêm tài liệu tại
https://docs.djangoproject.com/en/6.1/topics/settings/

Danh sách đầy đủ các thiết lập và giá trị nằm tại
https://docs.djangoproject.com/en/6.1/ref/settings/
"""

import environ
from pathlib import Path

# Ghép đường dẫn trong dự án bằng BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(
    # Khai báo kiểu và giá trị mặc định
    DEBUG=(bool, False)
)
# Đọc biến môi trường từ tệp .env
environ.Env.read_env(BASE_DIR / '.env')


# Cấu hình chạy thử khi phát triển, không dùng khi vận hành chính thức
# See https://docs.djangoproject.com/en/6.1/howto/deployment/checklist/

SECRET_KEY = env('SECRET_KEY', default='django-insecure-o-vpz0i87++$s)sl9y4&0n80ux*241i^ht#y356h+frf4v9e0=')

# Cảnh báo bảo mật! Tắt chế độ gỡ lỗi khi triển khai chính thức.
DEBUG = env('DEBUG', default=False)

ALLOWED_HOSTS = env.list('ALLOWED_HOSTS', default=['localhost', '127.0.0.1', '10.0.2.2', 'testserver'])
if DEBUG and '*' not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append('*')


# Khai báo ứng dụng

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.postgres',
    'rest_framework',
    'rest_framework_simplejwt',
    
    # Ứng dụng nội bộ
    'core',
    'users',
    'assets',
    'workorders',
    'maintenance',
    'portal',
    'notifications',
    'analytics',
    'assistant',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'core.middleware.tenant.TenantMiddleware',
    'core.middleware.audit.AuditMiddleware',
    'core.middleware.permission_denied.PermissionDeniedMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'users.context_processors.user_permissions',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'


# Cơ sở dữ liệu
# https://docs.djangoproject.com/en/6.1/ref/settings/#databases

_db_user = env('POSTGRES_USER', default=env('DB_USER', default='postgres'))
_db_pass = env('POSTGRES_PASSWORD', default=env('DB_PASSWORD', default='postgres'))
_db_host = env('POSTGRES_HOST', default=env('DB_HOST', default='localhost'))
_db_port = env('POSTGRES_PORT', default=env('DB_PORT', default='5432'))
_db_name = env('POSTGRES_DB', default=env('DB_NAME', default='eam_db'))

_default_db = env.db('DATABASE_URL', default=f"postgres://{_db_user}:{_db_pass}@{_db_host}:{_db_port}/{_db_name}")
_default_db.setdefault('USER', _db_user)
_default_db.setdefault('PASSWORD', _db_pass)
_default_db.setdefault('HOST', _db_host)
_default_db.setdefault('PORT', _db_port)
_default_db.setdefault('NAME', _db_name)

# Tường minh cấu hình TEST database để test runner luôn kết nối đúng role postgres
_default_db['TEST'] = {
    'NAME': f"test_{_default_db.get('NAME') or _db_name}",
    'USER': _default_db.get('USER') or _db_user,
    'PASSWORD': _default_db.get('PASSWORD') or _db_pass,
    'HOST': _default_db.get('HOST') or _db_host,
    'PORT': _default_db.get('PORT') or _db_port,
}

DATABASES = {
    'default': _default_db
}


# Kiểm tra mật khẩu
# https://docs.djangoproject.com/en/6.1/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Ngôn ngữ và múi giờ
# https://docs.djangoproject.com/en/6.1/topics/i18n/

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'Asia/Ho_Chi_Minh'

USE_I18N = True

USE_TZ = True


# Tệp tĩnh gồm CSS, JavaScript và hình ảnh
# https://docs.djangoproject.com/en/6.1/howto/static-files/

STATIC_URL = 'static/'

SILENCED_SYSTEM_CHECKS = ['auth.E003']

STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'


# Cấu hình thư điện tử
EMAIL_BACKEND = env('EMAIL_BACKEND', default='django.core.mail.backends.smtp.EmailBackend')
EMAIL_HOST = env('EMAIL_HOST', default='smtp.gmail.com')
EMAIL_PORT = env('EMAIL_PORT', default=587, cast=int)
EMAIL_USE_TLS = env('EMAIL_USE_TLS', default=True, cast=bool)
EMAIL_HOST_USER = env('EMAIL_HOST_USER', default='')
EMAIL_HOST_PASSWORD = env('EMAIL_HOST_PASSWORD', default='')
EMAIL_TIMEOUT = env('EMAIL_TIMEOUT', default=15, cast=int)
DEFAULT_FROM_EMAIL = env('DEFAULT_FROM_EMAIL', default=env('EMAIL_HOST_USER', default='webmaster@localhost'))
SYSTEM_ADMIN_CONTACT_EMAIL = env('SYSTEM_ADMIN_CONTACT_EMAIL', default='')

AUTH_USER_MODEL = 'users.User'

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'rest_framework_simplejwt.authentication.JWTAuthentication',
        'rest_framework.authentication.SessionAuthentication',
    ),
    'EXCEPTION_HANDLER': 'core.exceptions.global_exception_handler',
}

from datetime import timedelta
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(days=1),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    'ROTATE_REFRESH_TOKENS': False,
    'BLACKLIST_AFTER_ROTATION': False,
    'UPDATE_LAST_LOGIN': False,
    'ALGORITHM': 'HS256',
    'SIGNING_KEY': SECRET_KEY,
    'VERIFYING_KEY': "",
    'AUDIENCE': None,
    'ISSUER': None,
    'JSON_ENCODER': None,
    'JWK_URL': None,
    'LEEWAY': 0,
    'AUTH_HEADER_TYPES': ('Bearer',),
    'AUTH_HEADER_NAME': 'HTTP_AUTHORIZATION',
    'USER_ID_FIELD': 'username',
    'USER_ID_CLAIM': 'sub',
    'USER_AUTHENTICATION_RULE': 'rest_framework_simplejwt.authentication.default_user_authentication_rule',
    'AUTH_TOKEN_CLASSES': ('rest_framework_simplejwt.tokens.AccessToken',),
    'TOKEN_TYPE_CLAIM': None,
    'TOKEN_USER_CLASS': 'rest_framework_simplejwt.models.TokenUser',
    'JTI_CLAIM': 'jti',
}

# Cấu hình kho tệp MinIO
MINIO_URL = env('MINIO_URL', default='http://localhost:9900')
MINIO_ENDPOINT = MINIO_URL.replace('http://', '').replace('https://', '') # Tách địa chỉ máy chủ từ URL theo định dạng python-minio yêu cầu
MINIO_ACCESS_KEY = env('MINIO_ACCESS_KEY', default='minioadmin')
MINIO_SECRET_KEY = env('MINIO_SECRET_KEY', default='minioadmin')
MINIO_BUCKET_NAME = env('MINIO_BUCKET_NAME', default='tenant-assets')
MINIO_SECURE = env('MINIO_SECURE', default=False, cast=bool)
MINIO_PUBLIC_URL = env('MINIO_PUBLIC_URL', default='http://localhost:9900')

RESEND_API_KEY = env('RESEND_API_KEY', default='')

# Cấu hình Redis và hàng đợi Celery
REDIS_URL = env('REDIS_URL', default='redis://127.0.0.1:6379/0')
CELERY_BROKER_URL = env('CELERY_BROKER_URL', default=REDIS_URL)
CELERY_RESULT_BACKEND = env('CELERY_RESULT_BACKEND', default=REDIS_URL)
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_DEFAULT_QUEUE = 'default'
CELERY_TASK_QUEUES = {
    'default': {},
    'notifications': {},
    'periodic': {},
    'reports_export': {},
}
CELERY_TASK_ROUTES = {
    'notifications.async_send_notification': {'queue': 'notifications'},
    'notifications.async_dispatch_notification_channels': {'queue': 'notifications'},
    'notifications.periodic_escalation_scan': {'queue': 'periodic'},
    'maintenance.tasks.evaluate_triggers': {'queue': 'periodic'},
    'analytics.tasks.generate_export_report': {'queue': 'reports_export'},
    'analytics.tasks.cleanup_zombie_export_jobs': {'queue': 'periodic'},
    'analytics.tasks.purge_expired_export_files': {'queue': 'periodic'},
    'core.tasks.sync_and_purge_local_fallback_files': {'queue': 'periodic'},
}

CELERY_BEAT_SCHEDULE = {
    'cleanup-zombie-export-jobs': {
        'task': 'analytics.tasks.cleanup_zombie_export_jobs',
        'schedule': timedelta(minutes=5),
    },
    'purge-expired-export-files': {
        'task': 'analytics.tasks.purge_expired_export_files',
        'schedule': timedelta(days=1),
    },
    'sync-and-purge-local-fallback': {
        'task': 'core.tasks.sync_and_purge_local_fallback_files',
        'schedule': timedelta(minutes=5),
    },
}

# Cấu hình bộ nhớ đệm Redis
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.redis.RedisCache',
        'LOCATION': REDIS_URL,
        'TIMEOUT': 300,
    }
}

# Cấu hình Firebase Admin SDK
FIREBASE_CREDENTIALS_PATH = BASE_DIR / 'config' / 'firebase_credentials.json'
