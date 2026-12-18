# Ánh xạ đường dẫn tới hàm tiếp nhận yêu cầu về cấu hình hệ thống.
"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, re_path, include
from django.http import HttpResponse
from django.conf import settings
from django.views.static import serve

from portal import views as portal_views

urlpatterns = [
    path('admin/rag-knowledge/', portal_views.portal_rag_knowledge, name='portal_rag_knowledge'),
    path('admin/', admin.site.urls),
    path('', include('portal.urls')),
    path('portal/', include('portal.urls')),
    path('favicon.ico', lambda r: HttpResponse(status=204)),
    path('api/v1/', include('users.urls')),
    path('api/v1/', include('core.urls')),
    path('api/v1/', include('assets.urls')),
    path('api/v1/', include('workorders.urls')),
    path('api/v1/', include('maintenance.urls')),
    path('api/v1/', include('notifications.urls')),
    path('api/v1/assistant/', include('assistant.urls')),
    path('api/v1/dashboard/', include('analytics.urls')),
    path('api/v1/reports/', include('analytics.report_urls')),
    path('api/v1/cost-forecasting/', include('analytics.cost_forecasting_urls')),
    path('api/v1/routing/', include('algorithms.tsp_routing.urls')),
    re_path(r'^media/(?P<path>.*)$', serve, {'document_root': settings.MEDIA_ROOT}),
]

handler403 = 'portal.views.custom_403_view'

