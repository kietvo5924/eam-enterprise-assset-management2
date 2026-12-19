# Tiếp nhận yêu cầu và trả kết quả về cổng quản lý.
from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_http_methods
from users.decorators import permission_required
from django.contrib import messages
import json

# Đối chiếu quyền thao tác trên trang.
def check_perm(request, perm):
    if not request.user or not request.user.is_authenticated:
        return False
    if request.user.is_superuser:
        return True
    if not hasattr(request, '_user_permissions_cache'):
        perms = set()
        roles = list(request.user.roles.prefetch_related('permissions').all())
        for role in roles:
            for p in role.permissions.all():
                perms.add(p.id)
        if any(r.name == 'TENANT_ADMIN' for r in roles) and len(perms) <= 2:
            from users.models import Permission
            tenant_perms = set(Permission.objects.exclude(id='system:admin').values_list('id', flat=True))
            perms.update(tenant_perms)
        request._user_permissions_cache = perms
    if 'system:admin' in request._user_permissions_cache:
        return True
    if isinstance(perm, (list, tuple, set)):
        return any(p in request._user_permissions_cache for p in perm)
    return perm in request._user_permissions_cache

# Xử lý đăng nhập trang quản lý.
# TRA CỨU | Đăng nhập trên web. Theo dõi cách xử lý biểu mẫu và phiên làm việc.
def portal_login(request):
    if request.user.is_authenticated:
        return redirect('portal_dashboard')

    if request.method == 'POST':
        u = request.POST.get('username')
        p = request.POST.get('password')
        user = authenticate(request, username=u, password=p)
        if user is None and u and '@' in u:
            from users.models import User
            found_user = User.all_objects.filter(email__iexact=u).first()
            if found_user:
                user = authenticate(request, username=found_user.username, password=p)
        if user is not None:
            login(request, user)
            resp = redirect('portal_dashboard')
            pref_lang = getattr(user, 'preferred_language', 'vi') or 'vi'
            host = request.get_host().split(':')[0]
            if pref_lang == 'vi':
                resp.delete_cookie('googtrans', path='/')
                resp.delete_cookie('googtrans', domain=host, path='/')
            else:
                resp.set_cookie('googtrans', f'/vi/{pref_lang}', path='/')
                resp.set_cookie('googtrans', f'/vi/{pref_lang}', domain=host, path='/')
            return resp
        else:
            messages.error(request, 'Invalid username or password')

    return render(request, 'login.html')

# Kết thúc phiên quản lý.
def portal_logout(request):
    logout(request)
    resp = redirect('portal_login')
    host = request.get_host().split(':')[0]
    resp.delete_cookie('googtrans', path='/')
    resp.delete_cookie('googtrans', domain=host, path='/')
    return resp

# Hiển thị trang giới thiệu.
def portal_landing(request):
    """Public landing page with EAM overview and System Super Admin contact form."""
    return render(request, 'landing.html')


# Chọn trang đích khi truy cập cổng quản lý.
def portal_root(request):
    """
    Serve the public landing page for unauthenticated visitors at `/`,
    while keeping `/portal/` protected and showing the dashboard for signed-in users.
    """
    if request.user.is_authenticated:
        return portal_dashboard(request)
    if request.path_info.startswith('/portal'):
        return redirect('portal_login')
    return portal_landing(request)


# Tiếp nhận liên hệ từ trang giới thiệu.
@require_http_methods(['POST'])
def portal_contact(request):
    """Handle public contact form submissions and forward email to System Super Admin."""
    from django.http import JsonResponse
    from portal.contact_service import (
        ContactConfigurationError,
        ContactDeliveryError,
        ContactValidationError,
        check_and_increment_contact_rate_limit,
        get_client_ip,
        send_super_admin_contact_email,
        validate_contact_payload,
    )

    client_ip = get_client_ip(request)
    allowed, _ = check_and_increment_contact_rate_limit(client_ip)
    if not allowed:
        return JsonResponse(
            {
                'success': False,
                'error': 'Bạn đã gửi quá nhiều yêu cầu liên hệ. Vui lòng thử lại sau ít phút.',
            },
            status=429,
        )

    content_type = (request.content_type or '').lower()
    if 'application/json' in content_type:
        try:
            raw_data = json.loads(request.body.decode('utf-8') or '{}')
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JsonResponse(
                {'success': False, 'error': 'Định dạng dữ liệu JSON không hợp lệ.'},
                status=400,
            )
    else:
        raw_data = request.POST.dict()

    try:
        cleaned_data = validate_contact_payload(raw_data)
        send_super_admin_contact_email(cleaned_data)
    except ContactValidationError as exc:
        return JsonResponse({'success': False, 'error': exc.message}, status=exc.status_code)
    except ContactConfigurationError as exc:
        return JsonResponse({'success': False, 'error': str(exc)}, status=503)
    except ContactDeliveryError as exc:
        return JsonResponse({'success': False, 'error': str(exc)}, status=502)

    return JsonResponse(
        {
            'success': True,
            'message': 'Yêu cầu liên hệ của bạn đã được gửi thành công tới Quản trị viên hệ thống.',
        }
    )


# Tập hợp số liệu cho trang tổng quan.
# TRA CỨU | Bảng tổng quan trên web. Tìm DashboardSummaryView để xem API chỉ số.
@login_required(login_url='portal_login')
def portal_dashboard(request):
    from analytics.services import DashboardCacheService
    import json

    tenant = getattr(request.user, 'tenant', None)
    if tenant:
        summary_data = DashboardCacheService.get_summary(tenant)
        trends_data = DashboardCacheService.get_trends(tenant)
        activities = DashboardCacheService.get_activity_feed(tenant)
    else:
        summary_data = {
            "kpis": {
                "totalAssets": {"value": 0, "delta": "0", "deltaType": "neutral", "deltaLabel": "N/A", "label": "Thiết bị đang quản lý", "drillDownUrl": "/portal/assets/"},
                "activeWorkOrders": {"value": 0, "delta": "0", "deltaType": "neutral", "deltaLabel": "N/A", "label": "Phiếu đang xử lý", "drillDownUrl": "/portal/work-orders/"},
                "completedWorkOrders": {"value": 0, "delta": "0", "deltaType": "neutral", "deltaLabel": "N/A", "label": "Phiếu hoàn tất (30 ngày)", "drillDownUrl": "/portal/work-orders/"},
                "plantAvailability": {"value": "100.0%", "delta": "0", "deltaType": "neutral", "deltaLabel": "N/A", "label": "Độ sẵn sàng vận hành", "drillDownUrl": None},
                "pmComplianceRate": {"value": "100.0%", "delta": "0", "deltaType": "neutral", "deltaLabel": "N/A", "label": "Tuân thủ bảo trì định kỳ", "drillDownUrl": "/portal/work-orders/?type=PREVENTIVE"}
            },
            "assetHealth": {
                "totalActive": 0,
                "operating": {"count": 0, "percentage": 0.0},
                "maintenance": {"count": 0, "percentage": 0.0},
                "down": {"count": 0, "percentage": 0.0},
                "plantStatus": "NORMAL",
                "plantStatusLabel": "Bình thường"
            },
            "reliability": {
                "mtbfHours": None,
                "mtbfDisplay": "100% Khả dụng (0 Sự cố)",
                "isZeroFailure": True,
                "mttrHours": None,
                "mttrDisplay": "N/A",
                "ongoingDownCount": 0
            }
        }
        trends_data = {"timezone": "Asia/Ho_Chi_Minh", "series": []}
        activities = []

    kpis = summary_data.get("kpis", {})
    context = {
        'summary': summary_data,
        'kpis': kpis,
        'asset_health': summary_data.get("assetHealth", {}),
        'reliability': summary_data.get("reliability", {}),
        'trends': trends_data,
        'trends_json': json.dumps(trends_data.get("series", [])),
        'activities': activities,
        # Backward-compatible keys
        'total_assets': kpis.get("totalAssets", {}).get("value", 0),
        'operational_assets': summary_data.get("assetHealth", {}).get("operating", {}).get("count", 0),
        'active_work_orders': kpis.get("activeWorkOrders", {}).get("value", 0),
        'completed_work_orders': kpis.get("completedWorkOrders", {}).get("value", 0),
    }
    return render(request, 'dashboard.html', context)

# Quản lý danh sách doanh nghiệp.
@login_required(login_url='portal_login')
@permission_required('system:admin')
def portal_tenants(request):
    from core.models import Tenant
    import json
    from django.http import JsonResponse, HttpResponseForbidden


    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            t = Tenant.objects.create(
                name=data.get('name'),
                tenant_code=data.get('tenant_code'),
                service_plan=data.get('service_plan', 'FREE'),
                status=data.get('status', 'ACTIVE')
            )
            return JsonResponse({'success': True, 'id': str(t.id)})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'PUT':
        try:
            data = json.loads(request.body)
            t = Tenant.objects.get(id=data.get('id'))
            t.name = data.get('name')
            t.tenant_code = data.get('tenant_code')
            t.service_plan = data.get('service_plan', 'FREE')
            t.status = data.get('status', 'ACTIVE')
            t.save()

            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'DELETE':
        try:
            data = json.loads(request.body)
            t = Tenant.objects.get(id=data.get('id'))
            # Don't delete the super admin tenant
            if str(t.id) == '00000000-0000-0000-0000-000000000000':
                return JsonResponse({'success': False, 'error': 'Cannot delete System Tenant'}, status=400)
            t.delete()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    tenants = Tenant.objects.all().order_by('-created_at')
    return render(request, 'tenants.html', {'tenants': tenants})

# Quản lý tài khoản quản trị của từng doanh nghiệp.
@login_required(login_url='portal_login')
@permission_required('system:admin')
def portal_tenant_admins(request):
    from users.models import User, Role, Permission
    from core.models import Tenant
    import json
    from django.http import JsonResponse, HttpResponseForbidden
    from django.contrib.auth.hashers import make_password


    if request.method == 'GET':
        tenant_id = request.GET.get('tenant_id')
        if not tenant_id:
            return JsonResponse({'success': False, 'error': 'tenant_id is required'}, status=400)

        admins = User.all_objects.filter(tenant_id=tenant_id, roles__name='TENANT_ADMIN').distinct()
        data = []
        for a in admins:
            data.append({
                'id': str(a.id),
                'username': a.username,
                'status': a.status,
                'created_at': a.created_at.isoformat() if a.created_at else None
            })
        return JsonResponse({'success': True, 'data': data})

    elif request.method == 'POST':
        try:
            data = json.loads(request.body)
            tenant_id = data.get('tenant_id')
            username = data.get('username')
            password = data.get('password')

            if User.all_objects.filter(tenant_id=tenant_id, username=username).exists():
                return JsonResponse({'success': False, 'error': 'Username already exists in this tenant'}, status=400)

            tenant = Tenant.objects.get(id=tenant_id)

            admin_role, created = Role.all_objects.get_or_create(
                tenant_id=tenant_id,
                name='TENANT_ADMIN',
                defaults={
                    'description': 'Administrator for Tenant',
                    'is_system': True
                }
            )

            if created:
                perms = Permission.objects.exclude(id='system:admin')
                admin_role.permissions.set(perms)

            u = User.all_objects.create(
                tenant_id=tenant_id,
                username=username,
                email=username,
                password=make_password(password),
                status='ACTIVE'
            )
            u.roles.add(admin_role)

            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'PUT':
        try:
            data = json.loads(request.body)
            admin_id = data.get('id')
            u = User.all_objects.get(id=admin_id)

            if data.get('status'):
                if str(u.id) == '00000000-0000-0000-0000-000000000000':
                    return JsonResponse({'success': False, 'error': 'Cannot modify the Super Admin'}, status=400)
                u.status = data.get('status')

            if data.get('username'):
                u.username = data.get('username')
                u.email = data.get('username')

            if data.get('password'):
                u.password = make_password(data.get('password'))

            u.save()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)
    return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)



# Xử lý cấu hình của doanh nghiệp.
@login_required(login_url='portal_login')
@permission_required('tenant:read')
def portal_settings(request):
    from core.models import Tenant
    import json
    from django.http import JsonResponse, HttpResponseForbidden
    from users.permissions import HasPermission

    tenant = request.user.tenant

    if request.method == 'POST':
        checker = HasPermission('tenant:update')()
        if not checker.has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied: tenant:update required'}, status=403)

        try:
            data = json.loads(request.body)
            tenant.name = data.get('name', tenant.name)
            raw_logo = data.get('logoUrl', data.get('logo_url', tenant.logo_url))
            tenant.logo_url = str(raw_logo).strip() if raw_logo and str(raw_logo).strip() else None
            tenant.timezone = data.get('timezone', tenant.timezone)

            # Theme color
            if 'themeColor' in data or 'theme_color' in data:
                tenant.theme_color = data.get('themeColor', data.get('theme_color', tenant.theme_color))

            # AI algorithm toggles
            if 'enableTspRouting' in data or 'enable_tsp_routing' in data:
                tenant.enable_tsp_routing = bool(data.get('enableTspRouting', data.get('enable_tsp_routing', tenant.enable_tsp_routing)))
            if 'enableAiHungarian' in data or 'enable_ai_hungarian' in data:
                tenant.enable_ai_hungarian = bool(data.get('enableAiHungarian', data.get('enable_ai_hungarian', tenant.enable_ai_hungarian)))
            if 'enableAiGenetic' in data or 'enable_ai_genetic' in data:
                tenant.enable_ai_genetic = bool(data.get('enableAiGenetic', data.get('enable_ai_genetic', tenant.enable_ai_genetic)))
            if 'enableAiRul' in data or 'enable_ai_rul' in data:
                tenant.enable_ai_rul = bool(data.get('enableAiRul', data.get('enable_ai_rul', tenant.enable_ai_rul)))
            if 'enableAiAnomalyDetection' in data or 'enable_ai_anomaly_detection' in data:
                tenant.enable_ai_anomaly_detection = bool(data.get('enableAiAnomalyDetection', data.get('enable_ai_anomaly_detection', tenant.enable_ai_anomaly_detection)))
            if 'enableAiCostForecasting' in data or 'enable_ai_cost_forecasting' in data:
                tenant.enable_ai_cost_forecasting = bool(data.get('enableAiCostForecasting', data.get('enable_ai_cost_forecasting', tenant.enable_ai_cost_forecasting)))

            tenant.save()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    # GET method

    return render(request, 'settings.html', {'tenant': tenant})


# Tiếp nhận yêu cầu đổi mật khẩu.
@login_required(login_url='portal_login')
def portal_change_password(request):
    import json
    from django.http import JsonResponse
    from django.contrib.auth import update_session_auth_hash

    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            old_password = data.get('oldPassword')
            new_password = data.get('newPassword')

            if not request.user.check_password(old_password):
                return JsonResponse({'success': False, 'error': 'Invalid current password'}, status=400)

            request.user.set_password(new_password)
            request.user.save()
            update_session_auth_hash(request, request.user) # Keep user logged in

            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)
    return JsonResponse({'success': False, 'error': 'Invalid method'}, status=405)

# Khởi tạo quy trình lấy lại mật khẩu.
# TRA CỨU | Quên mật khẩu trên web. Bước yêu cầu mã xác nhận.
def portal_forgot_password(request):
    import json
    import random
    import datetime
    import logging
    from django.utils import timezone
    from django.http import JsonResponse
    from users.models import User
    from django.core.mail import send_mail
    from django.conf import settings
    logger = logging.getLogger(__name__)

    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            email = (data.get('email') or '').strip()
            if not email:
                return JsonResponse({'success': False, 'error': 'Vui lòng nhập địa chỉ email hợp lệ.'}, status=400)

            user = User.all_objects.filter(email__iexact=email).first()
            if not user:
                # Neutral response to prevent account enumeration
                return JsonResponse({'success': True, 'message': 'Nếu email tồn tại trong hệ thống, mã xác nhận đã được gửi đi.'})

            # Generate random 6-digit code
            code = f"{random.randint(100000, 999999):06d}"
            user.reset_token = code
            user.reset_token_expiry = timezone.now() + datetime.timedelta(minutes=15)
            user.save(update_fields=['reset_token', 'reset_token_expiry'])

            # Attempt to send real email via SMTP
            try:
                send_mail(
                    subject="[EAM System] Password Reset Code",
                    message=(
                        f"Hello {user.username},\n\n"
                        f"You requested a password reset for your EAM account.\n"
                        f"Your 6-digit verification code is: {code}\n\n"
                        f"This code will expire in 15 minutes.\n"
                        f"If you did not request this, please ignore this email.\n\n"
                        f"Best regards,\nEAM Technical Team"
                    ),
                    from_email=settings.DEFAULT_FROM_EMAIL or 'noreply@eam.local',
                    recipient_list=[email],
                    fail_silently=False,
                )
            except Exception as mail_err:
                logger.error(f"Failed to send password reset email: {mail_err}")
                return JsonResponse({
                    'success': False,
                    'error': 'Không thể gửi email xác nhận vào lúc này. Vui lòng thử lại sau hoặc liên hệ quản trị viên.'
                }, status=500)

            return JsonResponse({'success': True})
        except Exception as e:
            logger.error(f"Forgot password processing error: {e}")
            return JsonResponse({'success': False, 'error': 'Yêu cầu không hợp lệ. Vui lòng thử lại.'}, status=400)
    return JsonResponse({'success': False, 'error': 'Invalid method'}, status=405)

# Xử lý bước đặt lại mật khẩu.
# TRA CỨU | Đặt lại mật khẩu trên web sau khi nhận mã.
def portal_reset_password(request):
    import json
    from django.utils import timezone
    from django.http import JsonResponse
    from users.models import User

    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            code = str(data.get('code') or '').strip()
            new_password = data.get('newPassword')

            if not code or len(code) != 6:
                return JsonResponse({'success': False, 'error': 'Please enter a valid 6-digit code.'}, status=400)
            if not new_password or len(new_password) < 6:
                return JsonResponse({'success': False, 'error': 'New password must be at least 6 characters long.'}, status=400)

            email = (data.get('email') or '').strip()
            if not email:
                return JsonResponse({'success': False, 'error': 'Vui lòng cung cấp địa chỉ email.'}, status=400)

            user = User.all_objects.filter(email__iexact=email, reset_token=code).first()
            if not user:
                return JsonResponse({'success': False, 'error': 'Invalid or incorrect reset code.'}, status=400)

            if user.reset_token_expiry and user.reset_token_expiry < timezone.now():
                return JsonResponse({'success': False, 'error': 'Reset code has expired (15 minutes). Please request a new one.'}, status=400)

            user.set_password(new_password)
            user.reset_token = None
            user.reset_token_expiry = None
            user.save(update_fields=['password', 'reset_token', 'reset_token_expiry'])

            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)
    return JsonResponse({'success': False, 'error': 'Invalid method'}, status=405)

FIELD_WORKFORCE_PERMISSIONS = {'work_order:execute', 'work_order:update', 'work_order:reassign', 'workforce:read'}
TECH_ROLE_KEYWORDS = ['TECH', 'OPERATOR', 'MAINTENANCE', 'THO', 'KY_THUAT', 'BAO_TRI', 'VAN_HANH', 'HIEN_TRUONG', 'SUA_CHUA', 'CO_DIEN']

# Xác định vai trò làm việc tại hiện trường.
def is_field_workforce_role(role):
    name_upper = (getattr(role, 'name', '') or '').upper()
    if name_upper in ['SUPER_ADMIN', 'SYSTEM_ADMIN']:
        return False
    if role.permissions.filter(id__in=FIELD_WORKFORCE_PERMISSIONS).exists():
        return True
    return any(k in name_upper for k in TECH_ROLE_KEYWORDS)

# Quản lý tài khoản và người dùng.
# TRA CỨU | Quản lý tài khoản người dùng trên web.
@login_required(login_url='portal_login')
@permission_required('user:read')
def portal_users(request):
    from users.models import User, Role
    from users.permissions import HasPermission
    import json
    from django.http import JsonResponse, HttpResponseForbidden

    tenant_id = request.session.get('tenant_id') or getattr(request.user, 'tenant_id', None)

    if request.method == 'POST':
        if not HasPermission('user:create')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)

        action = request.GET.get('action')
        if action == 'import':
            file = request.FILES.get('file')
            if not file:
                return JsonResponse({'success': False, 'error': 'No file uploaded'}, status=400)
            return JsonResponse({'success': True, 'data': {'successCount': 0, 'failureCount': 1, 'errors': ['Import functionality is not fully implemented in this demo']}})

        try:
            data = json.loads(request.body)
            if action == 'invite':
                # Mock invite behavior
                username = data.get('username')
                if User.objects.filter(username=username).exists():
                    return JsonResponse({'success': False, 'error': 'Username already exists'}, status=400)
                u = User.objects.create(
                    username=username,
                    email=data.get('email'),
                    status='PENDING',
                    tenant_id=tenant_id
                )
                if data.get('password'):
                    u.set_password(data.get('password'))
                    u.save()
                role_ids = data.get('roleIds', [])
                if role_ids:
                    roles = list(Role.objects.filter(id__in=role_ids, tenant_id=tenant_id))
                    for r in roles:
                        is_super = request.user.is_superuser or request.user.roles.filter(name='SUPER_ADMIN').exists()
                        if r.name == 'SUPER_ADMIN' and not is_super:
                            return JsonResponse({'success': False, 'error': 'You do not have permission to assign the SUPER_ADMIN role'}, status=403)
                    u.roles.set(roles)
                return JsonResponse({'success': True})

            username = data.get('username')
            if User.all_objects.filter(tenant_id=tenant_id, username=username).exists():
                return JsonResponse({'success': False, 'error': 'Username already exists in this organization'}, status=400)
            email = data.get('email')
            if email and User.all_objects.filter(tenant_id=tenant_id, email=email).exists():
                return JsonResponse({'success': False, 'error': 'Email already exists in this organization'}, status=400)

            from django.db import transaction
            with transaction.atomic():
                u = User.all_objects.create(
                    username=username,
                    email=email,
                    status=data.get('status', 'ACTIVE'),
                    tenant_id=tenant_id
                )
                if data.get('password'):
                    u.set_password(data.get('password'))
                    u.save()

                is_super = request.user.is_superuser or request.user.roles.filter(name='SUPER_ADMIN').exists()
                role_ids = data.get('roles', [])
                roles = []
                if role_ids:
                    if is_super or str(tenant_id) == '00000000-0000-0000-0000-000000000000':
                        roles = list(Role.all_objects.filter(id__in=role_ids).prefetch_related('permissions'))
                    else:
                        roles = list(Role.objects.filter(id__in=role_ids, tenant_id=tenant_id).prefetch_related('permissions'))
                    for r in roles:
                        if r.name == 'SUPER_ADMIN' and not is_super:
                            transaction.set_rollback(True)
                            return JsonResponse({'success': False, 'error': 'You do not have permission to assign the SUPER_ADMIN role'}, status=403)
                    u.roles.set(roles)
                else:
                    u.roles.clear()

                # PERMISSION-BASED TECHNICIAN PROFILE (RBAC)
                # Expanded: Check for field workforce permissions (execute, update, reassign, workforce:read) or technical roles
                has_exec_perm = any(is_field_workforce_role(r) for r in roles)
                tech_payload = data.get('technicianProfile')
                if has_exec_perm or tech_payload:
                    from users.models import TechnicianProfile
                    from assets.models import Location
                    from datetime import timedelta
                    from django.utils import timezone

                    tech_data = tech_payload or {}
                    shift_code = tech_data.get('shift_code', 'SHIFT_1')
                    now = timezone.now()
                    if shift_code == 'SHIFT_1':
                        shift_end = now.replace(hour=14, minute=0, second=0, microsecond=0)
                        if shift_end < now:
                            shift_end += timedelta(days=1)
                    elif shift_code == 'SHIFT_2':
                        shift_end = now.replace(hour=22, minute=0, second=0, microsecond=0)
                        if shift_end < now:
                            shift_end += timedelta(days=1)
                    elif shift_code == 'SHIFT_3':
                        shift_end = now.replace(hour=6, minute=0, second=0, microsecond=0) + timedelta(days=1)
                    else:
                        shift_end = now + timedelta(hours=8)

                    floorplan_id = tech_data.get('floorplan_id') or None
                    fp_obj = None
                    if floorplan_id:
                        fp_obj = Location.objects.filter(id=floorplan_id, tenant_id=tenant_id).first()

                    effective_zone = tech_data.get('zone_id', '') or (fp_obj.code if fp_obj else '')
                    coords_x = float(fp_obj.center_x if (fp_obj and fp_obj.center_x is not None) else tech_data.get('coords_x', 20.0))
                    coords_y = float(fp_obj.center_y if (fp_obj and fp_obj.center_y is not None) else tech_data.get('coords_y', 20.0))
                    floor_level = int(fp_obj.floor_level if fp_obj else tech_data.get('floor_level', 1))

                    TechnicianProfile.objects.update_or_create(
                        user=u,
                        defaults={
                            'tenant_id': tenant_id,
                            'skill_level': int(tech_data.get('skill_level', 1)),
                            'skills': tech_data.get('skills', ['GENERAL']),
                            'certifications': tech_data.get('certifications', []),
                            'floorplan': fp_obj,
                            'zone_id': effective_zone,
                            'floor_level': floor_level,
                            'coords_x': coords_x,
                            'coords_y': coords_y,
                            'shift_end_time': shift_end,
                            'is_on_duty': True,
                            'availability_status': 'AVAILABLE'
                        }
                    )

                # Đăng ký hồ sơ sinh trắc học khuôn mặt nếu có ảnh đính kèm (bắt buộc ảnh thật)
                face_img = data.get('faceImage') or data.get('faceImageBase64')
                if face_img:
                    import base64
                    from algorithms.biometric.enrollment import enroll_user_face
                    try:
                        b64_str = str(face_img)
                        if ',' in b64_str:
                            b64_str = b64_str.split(',', 1)[1]
                        raw_bytes = base64.b64decode(b64_str, validate=True)
                        enroll_user_face(u, raw_bytes, enrolled_by=request.user, allow_precomputed=False)
                    except Exception as ex:
                        transaction.set_rollback(True)
                        return JsonResponse({'success': False, 'error': f"Lỗi sinh trắc học: {str(ex)}"}, status=400)

            return JsonResponse({'success': True, 'id': str(u.id)})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'PUT':
        if not HasPermission('user:update')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)

        action = request.GET.get('action')
        try:
            if action in ['disable', 'enable']:
                user_id = request.GET.get('id')
                if not user_id:
                    return JsonResponse({'success': False, 'error': 'Missing ID'}, status=400)
                u = User.objects.get(id=user_id, tenant_id=tenant_id)
                if u.id == request.user.id and action == 'disable':
                    return JsonResponse({'success': False, 'error': 'Cannot block yourself'}, status=400)
                if u.is_superuser and action == 'disable':
                    return JsonResponse({'success': False, 'error': 'Cannot block superuser'}, status=400)
                u.status = 'INACTIVE' if action == 'disable' else 'ACTIVE'
                u.save()
                return JsonResponse({'success': True})

            data = json.loads(request.body)
            from django.db import transaction
            with transaction.atomic():
                u = User.objects.get(id=data.get('id'), tenant_id=tenant_id)

                new_username = data.get('username')
                if new_username != u.username and User.objects.filter(username=new_username).exists():
                    return JsonResponse({'success': False, 'error': 'Username already exists'}, status=400)

                u.username = new_username
                u.email = data.get('email')
                if 'status' in data:
                    u.status = data.get('status')

                if data.get('password'):
                    u.set_password(data.get('password'))
                u.save()

                is_super = request.user.is_superuser or request.user.roles.filter(name='SUPER_ADMIN').exists()
                role_ids = data.get('roles', [])
                roles = []
                if role_ids:
                    if is_super or str(tenant_id) == '00000000-0000-0000-0000-000000000000':
                        roles = list(Role.all_objects.filter(id__in=role_ids).prefetch_related('permissions'))
                    else:
                        roles = list(Role.objects.filter(id__in=role_ids, tenant_id=u.tenant_id).prefetch_related('permissions'))
                    for r in roles:
                        if r.name == 'SUPER_ADMIN' and not is_super:
                            transaction.set_rollback(True)
                            return JsonResponse({'success': False, 'error': 'You do not have permission to assign the SUPER_ADMIN role'}, status=403)
                    u.roles.set(roles)
                else:
                    u.roles.clear()

                # PERMISSION-BASED TECHNICIAN PROFILE (RBAC)
                # Expanded: Check for field workforce permissions (execute, update, reassign, workforce:read) or technical roles
                has_exec_perm = any(is_field_workforce_role(r) for r in roles)
                tech_payload = data.get('technicianProfile')
                if has_exec_perm or tech_payload:
                    from users.models import TechnicianProfile
                    from assets.models import Location
                    from datetime import timedelta
                    from django.utils import timezone

                    tech_data = tech_payload or {}
                    shift_code = tech_data.get('shift_code', 'SHIFT_1')
                    now = timezone.now()
                    if shift_code == 'SHIFT_1':
                        shift_end = now.replace(hour=14, minute=0, second=0, microsecond=0)
                        if shift_end < now:
                            shift_end += timedelta(days=1)
                    elif shift_code == 'SHIFT_2':
                        shift_end = now.replace(hour=22, minute=0, second=0, microsecond=0)
                        if shift_end < now:
                            shift_end += timedelta(days=1)
                    elif shift_code == 'SHIFT_3':
                        shift_end = now.replace(hour=6, minute=0, second=0, microsecond=0) + timedelta(days=1)
                    else:
                        shift_end = now + timedelta(hours=8)

                    floorplan_id = tech_data.get('floorplan_id') or None
                    fp_obj = None
                    if floorplan_id:
                        fp_obj = Location.objects.filter(id=floorplan_id, tenant_id=tenant_id).first()

                    effective_zone = tech_data.get('zone_id', '') or (fp_obj.code if fp_obj else '')
                    coords_x = float(fp_obj.center_x if (fp_obj and fp_obj.center_x is not None) else tech_data.get('coords_x', 20.0))
                    coords_y = float(fp_obj.center_y if (fp_obj and fp_obj.center_y is not None) else tech_data.get('coords_y', 20.0))
                    floor_level = int(fp_obj.floor_level if fp_obj else tech_data.get('floor_level', 1))

                    TechnicianProfile.objects.update_or_create(
                        user=u,
                        defaults={
                            'tenant_id': tenant_id,
                            'skill_level': int(tech_data.get('skill_level', 1)),
                            'skills': tech_data.get('skills', ['GENERAL']),
                            'certifications': tech_data.get('certifications', []),
                            'floorplan': fp_obj,
                            'zone_id': effective_zone,
                            'floor_level': floor_level,
                            'coords_x': coords_x,
                            'coords_y': coords_y,
                            'shift_end_time': shift_end,
                            'is_on_duty': True,
                            'availability_status': 'AVAILABLE'
                        }
                    )

                # Cập nhật hồ sơ sinh trắc học khuôn mặt nếu người dùng tải ảnh mới khi chỉnh sửa
                face_img = data.get('faceImage') or data.get('faceImageBase64')
                if face_img:
                    import base64
                    from algorithms.biometric.enrollment import enroll_user_face
                    try:
                        b64_str = str(face_img)
                        if ',' in b64_str:
                            b64_str = b64_str.split(',', 1)[1]
                        raw_bytes = base64.b64decode(b64_str, validate=True)
                        enroll_user_face(u, raw_bytes, enrolled_by=request.user, allow_precomputed=False)
                    except Exception as ex:
                        transaction.set_rollback(True)
                        return JsonResponse({'success': False, 'error': f"Lỗi sinh trắc học: {str(ex)}"}, status=400)

            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'DELETE':
        if not HasPermission('user:update')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            data = json.loads(request.body)
            u = User.objects.get(id=data.get('id'), tenant_id=tenant_id)
            if u.id == request.user.id:
                return JsonResponse({'success': False, 'error': 'Cannot block your own account'}, status=400)
            if u.is_superuser:
                return JsonResponse({'success': False, 'error': 'Cannot block superuser'}, status=400)
            u.status = 'INACTIVE'
            u.save()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    from assets.models import Asset

    from django.db.models import Prefetch
    roles_prefetch = Prefetch('roles', queryset=Role.all_objects.all().prefetch_related('permissions'))
    if str(tenant_id) == '00000000-0000-0000-0000-000000000000' or request.user.is_superuser:
        users = User.all_objects.exclude(id='00000000-0000-0000-0000-000000000000').select_related('tenant', 'technician_profile').prefetch_related(roles_prefetch).order_by('-created_at')
    else:
        users = User.objects.filter(tenant_id=tenant_id).select_related('tenant', 'technician_profile').prefetch_related(roles_prefetch).order_by('-created_at')

    # Calculate metrics
    total_users = users.count()
    active_users = users.filter(status='ACTIVE').count()
    blocked_users = users.filter(status='INACTIVE').count()
    pending_users = users.filter(status='PENDING').count()

    # Ensure standard TENANT_ADMIN role exists for tenant
    from users.models import Permission
    ta_role, created = Role.all_objects.get_or_create(
        tenant_id=tenant_id,
        name='TENANT_ADMIN',
        defaults={'description': 'Administrator for Tenant', 'is_system': True}
    )
    if created or not ta_role.permissions.exists():
        ta_role.permissions.set(Permission.objects.exclude(id='system:admin'))

    is_super = request.user.is_superuser or request.user.roles.filter(name='SUPER_ADMIN').exists()
    if is_super or str(tenant_id) == '00000000-0000-0000-0000-000000000000':
        roles = Role.all_objects.all().select_related('tenant').prefetch_related('permissions')
    else:
        roles = Role.objects.filter(tenant_id=tenant_id).select_related('tenant').prefetch_related('permissions')
    if not is_super:
        roles = roles.exclude(name='SUPER_ADMIN')
    roles = roles.order_by('-is_system', 'name')

    # RBAC: Compute permission map and user profile data for frontend
    roles_can_execute_map = {}
    for r in roles:
        can_exec = is_field_workforce_role(r)
        r.can_execute_wo = can_exec
        roles_can_execute_map[str(r.id)] = can_exec

    # Available Locations Master Data needed for profile resolution
    from assets.models import Location
    locations_list = list(Location.objects.filter(tenant_id=tenant_id, is_active=True).values('id', 'code', 'name', 'zone_type', 'floor_level', 'center_x', 'center_y', 'floorplan_image', 'parent_id'))

    from users.models import BiometricProfile
    import os
    from pathlib import Path
    from django.conf import settings

    enrolled_uids = set(str(uid) for uid in BiometricProfile.all_objects.filter(is_active=True).values_list('user_id', flat=True))
    audit_dir = os.path.join(settings.MEDIA_ROOT, 'biometric_audits')
    enc_filenames = [p.name for p in Path(audit_dir).rglob('*.enc')] if os.path.isdir(audit_dir) else []

    user_profiles_dict = {}
    for u in users:
        uid_str = str(u.id)
        u.has_biometric = uid_str in enrolled_uids
        u.has_face_photo = any(uid_str in fname for fname in enc_filenames)
        tp = getattr(u, 'technician_profile', None)
        u.can_execute_wo = any(roles_can_execute_map.get(str(r.id), False) for r in u.roles.all()) or (tp is not None)
        fp_id_str = str(tp.floorplan_id) if (tp and tp.floorplan_id) else ''
        fp_name_str = tp.floorplan.name if (tp and tp.floorplan) else ''
        if tp and not fp_id_str and tp.zone_id:
            matched_loc = next((l for l in locations_list if l['code'] == tp.zone_id or str(l['id']) == str(tp.zone_id)), None)
            if matched_loc and matched_loc.get('parent_id'):
                fp_id_str = str(matched_loc['parent_id'])
                parent_fp = next((l for l in locations_list if str(l['id']) == fp_id_str), None)
                if parent_fp:
                    fp_name_str = parent_fp['name']
        user_profiles_dict[uid_str] = {
            'skill_level': tp.skill_level if tp else 1,
            'skills': (tp.skills or []) if tp else [],
            'certifications': (tp.certifications or []) if tp else [],
            'floorplan_id': fp_id_str,
            'floorplan_name': fp_name_str,
            'zone_id': (tp.zone_id or '') if tp else '',
            'floor_level': (tp.floor_level or 1) if tp else 1,
            'coords_x': (tp.coords_x or 0.0) if tp else 0.0,
            'coords_y': (tp.coords_y or 0.0) if tp else 0.0,
            'has_biometric': u.has_biometric,
            'has_face_photo': u.has_face_photo,
            'photo_url': f'/portal/users/{u.id}/face-photo/' if u.has_face_photo else '',
        }

    # Available Zones & Locations Master Data
    loc_codes = [l['code'] for l in locations_list if l['code']]
    asset_zones = list(Asset.objects.filter(tenant_id=tenant_id).exclude(zone_id='').values_list('zone_id', flat=True).distinct())
    available_zones = sorted(list(set(loc_codes + asset_zones)))
    if not available_zones:
        available_zones = ['ZONE_MAIN', 'ZONE_PRESS', 'ZONE_CLEANROOM', 'ZONE_WAREHOUSE']

    floorplans_list = [l for l in locations_list if l['zone_type'] == 'FLOORPLAN']
    if not floorplans_list:
        fps_objs = Location.objects.filter(tenant_id=tenant_id, zone_type='FLOORPLAN', is_active=True)
        if not fps_objs.exists():
            default_fp = Location.objects.create(
                tenant_id=tenant_id,
                name='Mặt Bằng Nhà Máy Chính',
                code='MB-MAIN-' + str(tenant_id)[:4].upper(),
                zone_type='FLOORPLAN',
                floor_level=1,
                is_active=True
            )
            floorplans_list = [{'id': default_fp.id, 'name': default_fp.name, 'code': default_fp.code, 'zone_type': 'FLOORPLAN'}]

    from users.models import WorkforceSkill, CertificationType, ShiftTemplate
    workforce_skills = list(WorkforceSkill.objects.filter(tenant_id=tenant_id, is_active=True).values('code', 'name', 'category'))
    certification_types = list(CertificationType.objects.filter(tenant_id=tenant_id, is_active=True).values('code', 'name'))
    shift_templates = list(ShiftTemplate.objects.filter(tenant_id=tenant_id, is_active=True).values('id', 'code', 'name', 'start_time', 'end_time', 'is_overnight'))

    return render(request, 'users.html', {
        'users': users,
        'roles': roles,
        'roles_can_execute_map': roles_can_execute_map,
        'user_profiles_dict': user_profiles_dict,
        'roles_can_execute_json': json.dumps(roles_can_execute_map).replace('<', '\\u003c').replace('>', '\\u003e'),
        'user_profiles_json': json.dumps(user_profiles_dict).replace('<', '\\u003c').replace('>', '\\u003e'),
        'available_zones': available_zones,
        'locations_list': locations_list,
        'locations_json': json.dumps(locations_list, default=str),
        'floorplans_list': floorplans_list,
        'floorplans_json': json.dumps(floorplans_list, default=str),
        'workforce_skills': workforce_skills,
        'certification_types': certification_types,
        'shift_templates': shift_templates,
        'total_users': total_users,
        'active_users': active_users,
        'blocked_users': blocked_users,
        'pending_users': pending_users
    })

# Đọc ảnh đăng ký khuôn mặt của người dùng.
@login_required(login_url='portal_login')
def portal_user_face_photo(request, user_id):
    """
    Trả về ảnh chân dung khuôn mặt đã giải mã từ lưu trữ sinh trắc học AES-256 an toàn.
    """
    from users.models import User
    from users.permissions import HasPermission
    from algorithms.biometric.enrollment import decrypt_image_snapshot
    from pathlib import Path
    import os
    from django.conf import settings
    from django.http import HttpResponse, HttpResponseForbidden, Http404

    try:
        target_user = User.all_objects.get(id=user_id)
    except User.DoesNotExist:
        raise Http404("User not found")

    if not request.user.is_superuser:
        if str(target_user.tenant_id) != str(request.user.tenant_id):
            return HttpResponseForbidden("Không có quyền truy cập ảnh sinh trắc học của đơn vị khác.")
        if str(target_user.id) != str(request.user.id) and not HasPermission('user:read')().has_permission(request, None):
            return HttpResponseForbidden("Không có quyền xem ảnh sinh trắc học của người dùng khác.")

    audit_dir = os.path.join(settings.MEDIA_ROOT, 'biometric_audits')
    files = sorted(
        list(Path(audit_dir).rglob(f"*{target_user.id}*.enc")),
        key=os.path.getmtime,
        reverse=True
    )
    if not files:
        raise Http404("Face photo not found")

    try:
        decrypted_bytes = decrypt_image_snapshot(str(files[0]))
        if not decrypted_bytes:
            raise ValueError("Ảnh giải mã rỗng")
        response = HttpResponse(decrypted_bytes, content_type='image/jpeg')
        response['Cache-Control'] = 'private, max-age=300'
        return response
    except Exception as ex:
        import logging
        logging.getLogger(__name__).error(f"Biometric snapshot decryption failed for user={target_user.id}: {ex}")
        return HttpResponse("Không thể giải mã dữ liệu ảnh sinh trắc học an toàn.", status=500, content_type='text/plain; charset=utf-8')


# Quản lý vai trò và các quyền đi kèm.
# TRA CỨU | Quản lý vai trò và phân quyền trên web.
@login_required(login_url='portal_login')
@permission_required('role:read')
def portal_roles(request):
    from users.models import Role, Permission
    import json
    from django.http import JsonResponse, HttpResponseForbidden
    from users.permissions import HasPermission

    tenant_id = request.user.tenant_id

    if request.method == 'POST':
        if not HasPermission('role:create')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            data = json.loads(request.body)
            name = data.get('name')

            if Role.objects.filter(name=name, tenant_id=tenant_id).exists():
                return JsonResponse({'success': False, 'error': f'Role with name {name} already exists in this tenant'}, status=400)

            r = Role.objects.create(
                name=name,
                description=data.get('description'),
                is_system=False,
                tenant_id=tenant_id
            )

            perm_ids = data.get('permissions', [])
            if perm_ids:
                perms = Permission.objects.filter(id__in=perm_ids)
                r.permissions.set(perms)

            return JsonResponse({'success': True, 'id': str(r.id)})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'PUT':
        if not HasPermission('role:update')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            data = json.loads(request.body)
            r = Role.objects.get(id=data.get('id'), tenant_id=tenant_id)

            if r.is_system:
                return JsonResponse({'success': False, 'error': 'Cannot edit system roles'}, status=400)

            new_name = data.get('name')
            if new_name != r.name and Role.objects.filter(name=new_name, tenant_id=tenant_id).exists():
                return JsonResponse({'success': False, 'error': 'Role name already exists'}, status=400)

            r.name = new_name
            r.description = data.get('description')
            r.save()

            perm_ids = data.get('permissions', [])
            perms = Permission.objects.filter(id__in=perm_ids)
            r.permissions.set(perms)

            return JsonResponse({'success': True})
        except Role.DoesNotExist:
            return JsonResponse({'success': False, 'error': 'Role not found in this tenant'}, status=400)
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'DELETE':
        if not HasPermission('role:delete')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            from users.models import User
            data = json.loads(request.body)
            r = Role.objects.get(id=data.get('id'), tenant_id=tenant_id)
            if r.is_system:
                return JsonResponse({'success': False, 'error': 'Cannot delete system roles'}, status=400)

            fallback_role_id = data.get('fallbackRoleId')
            users_with_role = User.objects.filter(roles=r, tenant_id=tenant_id)

            if users_with_role.exists():
                if not fallback_role_id:
                    return JsonResponse({'success': False, 'error': 'ROLE_HAS_USERS'}, status=400)

                try:
                    fallback_role = Role.objects.get(id=fallback_role_id, tenant_id=tenant_id)
                    for user in users_with_role:
                        user.roles.remove(r)
                        user.roles.add(fallback_role)
                except Role.DoesNotExist:
                    return JsonResponse({'success': False, 'error': 'Fallback role not found in this tenant'}, status=400)

            r.delete()
            return JsonResponse({'success': True})
        except Role.DoesNotExist:
            return JsonResponse({'success': False, 'error': 'Role not found in this tenant'}, status=400)
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)


    # Ensure standard TENANT_ADMIN role exists for tenant
    ta_role, created = Role.all_objects.get_or_create(
        tenant_id=tenant_id,
        name='TENANT_ADMIN',
        defaults={'description': 'Administrator for Tenant', 'is_system': True}
    )
    if created or not ta_role.permissions.exists():
        ta_role.permissions.set(Permission.objects.exclude(id='system:admin'))

    roles = Role.objects.filter(tenant_id=tenant_id)
    is_super = request.user.is_superuser or request.user.roles.filter(name='SUPER_ADMIN').exists()
    if not is_super:
        roles = roles.exclude(name='SUPER_ADMIN')

    roles = roles.order_by('-is_system', 'name')
    permissions = Permission.objects.exclude(id='system:admin').order_by('name')
    return render(request, 'roles.html', {'roles': roles, 'permissions': permissions})

# Quản lý phân loại tài sản và sơ đồ mặt bằng.
@login_required(login_url='portal_login')
@permission_required(('asset_category:read', 'asset:read'))
def portal_asset_categories(request):
    from assets.models import AssetCategory
    import json
    from django.http import JsonResponse, HttpResponseForbidden
    from users.permissions import HasPermission

    tenant_id = request.user.tenant_id

    if request.method == 'POST':
        if not HasPermission('asset_category:create')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            data = json.loads(request.body)
            name = data.get('name')

            if AssetCategory.objects.filter(tenant_id=tenant_id, name=name).exists():
                return JsonResponse({'success': False, 'error': 'Category name already exists in this tenant'}, status=400)

            c = AssetCategory.objects.create(
                tenant_id=tenant_id,
                name=name,
                description=data.get('description'),
                is_active=data.get('is_active', True)
            )
            return JsonResponse({'success': True, 'id': str(c.id)})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'PUT':
        if not HasPermission('asset_category:update')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            data = json.loads(request.body)
            c = AssetCategory.objects.get(id=data.get('id'), tenant_id=tenant_id)
            new_name = data.get('name')

            if new_name != c.name and AssetCategory.objects.filter(tenant_id=tenant_id, name=new_name).exists():
                return JsonResponse({'success': False, 'error': 'Category name already exists in this tenant'}, status=400)

            c.name = new_name
            c.description = data.get('description')
            c.is_active = data.get('is_active', True)
            c.save()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'DELETE':
        if not HasPermission('asset_category:delete')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            data = json.loads(request.body)
            c = AssetCategory.objects.get(id=data.get('id'), tenant_id=tenant_id)
            c.is_active = False
            c.save()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)


    categories = AssetCategory.objects.filter(tenant_id=tenant_id)
    from assets.models import HierarchyTemplate, Location, Asset
    templates = HierarchyTemplate.objects.filter(tenant_id=tenant_id)
    locations = Location.objects.filter(tenant_id=tenant_id).exclude(code__startswith='__').order_by('floor_level', 'name', 'id')
    import re
    # Process locations for template hierarchy & visual floorplan
    loc_list = []
    for loc in locations:
        dim_match = re.search(r'\[DIM:([\d\.]+)x([\d\.]+)\]', loc.description or '')
        w_m = float(dim_match.group(1)) if dim_match else 36.0
        h_m = float(dim_match.group(2)) if dim_match else 26.0
        raw_desc = loc.description or ''
        clean_d = raw_desc
        if raw_desc.strip().startswith('{'):
            try:
                parsed_desc = json.loads(raw_desc)
                if isinstance(parsed_desc, dict):
                    clean_d = parsed_desc.get('description') or ''
            except Exception:
                pass
        loc_list.append({
            'id': str(loc.id),
            'name': loc.name,
            'code': loc.code or '',
            'zone_type': loc.zone_type,
            'description': clean_d,
            'raw_description': raw_desc,
            'parent_id': loc.parent_id or '',
            'center_x': loc.center_x,
            'center_y': loc.center_y,
            'width_m': w_m,
            'height_m': h_m,
            'floor_level': loc.floor_level or 1,
            'floorplan_image': loc.floorplan_image or '',
            'is_active': loc.is_active
        })

    # Query active assets for drag-and-drop floorplan studio
    assets_qs = Asset.objects.filter(tenant_id=tenant_id, is_active=True).order_by('name', 'id').values(
        'id', 'name', 'qr_code', 'model', 'serial_number', 'status', 'location_id',
        'coords_x', 'coords_y', 'floor_level', 'zone_id'
    )
    assets_list = list(assets_qs)
    for a in assets_list:
        a['id'] = str(a['id'])
        if a.get('location_id'):
            a['location_id'] = str(a['location_id'])

    # Active technicians & roster duty stations today (for Floorplan Worker Simulation)
    from users.models import TechnicianSchedule
    from workorders.models import WorkOrder
    from django.utils import timezone
    today = timezone.now().date()

    today_scheds = TechnicianSchedule.objects.filter(
        tenant_id=tenant_id,
        work_date=today,
        status='ON_DUTY'
    ).select_related('user', 'shift_template')

    techs_list = []
    for s in today_scheds:
        tp = getattr(s.user, 'technician_profile', None)
        techs_list.append({
            'user_id': str(s.user.id),
            'name': s.user.get_full_name() or s.user.username,
            'duty_zone': s.duty_zone_id or (tp.zone_id if tp else ''),
            'shift_name': s.shift_template.name if s.shift_template else 'Ca trực',
            'coords_x': tp.coords_x if tp else 0.0,
            'coords_y': tp.coords_y if tp else 0.0,
            'floor_level': tp.floor_level if tp else 1,
            'availability': tp.availability_status if tp else 'AVAILABLE'
        })

    # In-progress work orders (for live machine status indicator)
    active_wos = list(WorkOrder.objects.filter(
        tenant_id=tenant_id,
        status='IN_PROGRESS',
        asset_id__isnull=False
    ).values('id', 'title', 'asset_id', 'assigned_to__username'))
    for w in active_wos:
        w['id'] = str(w['id'])
        w['asset_id'] = str(w['asset_id'])

    spatials_loc = Location.objects.filter(tenant_id=tenant_id, code='__SPATIAL_ELEMENTS__').first()
    spatials_json = spatials_loc.description if (spatials_loc and spatials_loc.description) else '[]'

    factory_dim_loc = Location.objects.filter(tenant_id=tenant_id, code='__FACTORY_DIMENSIONS__').first()
    factory_dim_json = factory_dim_loc.description if (factory_dim_loc and factory_dim_loc.description) else '{}'

    # Multi-Floorplan Master Data
    floorplans_qs = Location.objects.filter(tenant_id=tenant_id, zone_type='FLOORPLAN', is_active=True).order_by('name')
    floorplans_list = []
    for fp in floorplans_qs:
        fp_desc = {}
        raw_desc = fp.description or ''
        try:
            fp_desc = json.loads(raw_desc) if raw_desc else {}
            if not isinstance(fp_desc, dict): fp_desc = {'description': raw_desc}
        except Exception:
            fp_desc = {'description': raw_desc}
        floorplans_list.append({
            'id': str(fp.id),
            'name': fp.name,
            'code': fp.code or '',
            'description': fp_desc.get('description') or raw_desc or '',
            'floor_level': fp.floor_level or 1,
            'width_m': float(fp_desc.get('width_m') or 120.0),
            'height_m': float(fp_desc.get('height_m') or 80.0),
            'building_shape': fp_desc.get('building_shape') or 'RECTANGLE',
            'polygon_points': fp_desc.get('polygon_points') or [],
            'spatials': fp_desc.get('spatials') or [],
            'floorplan_image': fp.floorplan_image or '',
            'is_active': fp.is_active
        })

    if not floorplans_list:
        default_fp = Location.objects.create(
            tenant_id=tenant_id,
            name='Mặt Bằng Nhà Máy Chính',
            code='MB-MAIN-' + str(tenant_id)[:4].upper(),
            zone_type='FLOORPLAN',
            floor_level=1,
            is_active=True,
            description=json.dumps({
                'is_floorplan': True,
                'width_m': 120.0,
                'height_m': 80.0,
                'building_shape': 'RECTANGLE',
                'spatials': []
            })
        )
        floorplans_list.append({
            'id': str(default_fp.id),
            'name': default_fp.name,
            'code': default_fp.code,
            'floor_level': 1,
            'width_m': 120.0,
            'height_m': 80.0,
            'building_shape': 'RECTANGLE',
            'polygon_points': [],
            'spatials': [],
            'floorplan_image': '',
            'is_active': True
        })

    return render(request, 'asset_categories.html', {
        'categories': categories,
        'templates': templates,
        'locations': loc_list,
        'locations_json': json.dumps(loc_list, default=str),
        'floorplans': floorplans_list,
        'floorplans_json': json.dumps(floorplans_list, default=str),
        'assets_list': assets_list,
        'assets_json': json.dumps(assets_list, default=str),
        'technicians_list': techs_list,
        'technicians_json': json.dumps(techs_list, default=str),
        'active_wos_list': active_wos,
        'active_wos_json': json.dumps(active_wos, default=str),
        'spatials_json': spatials_json,
        'factory_dim_json': factory_dim_json,
    })

# Quản lý mẫu phân cấp tài sản.
@login_required(login_url='portal_login')
@permission_required(('asset_category:read', 'asset:read'))
def portal_hierarchy_templates(request):
    from assets.models import HierarchyTemplate, AssetCategory
    import json
    from django.http import JsonResponse
    from users.permissions import HasPermission

    tenant_id = request.user.tenant_id


    if request.method == 'POST':
        if not HasPermission('asset_category:create')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            data = json.loads(request.body)
            name = data.get('name')
            if HierarchyTemplate.objects.filter(tenant_id=tenant_id, name=name).exists():
                return JsonResponse({'success': False, 'error': 'Hierarchy template name already exists in this tenant'}, status=400)

            t = HierarchyTemplate.objects.create(
                tenant_id=tenant_id,
                name=name,
                description=data.get('description'),
                path=data.get('path', '/'),
                is_active=data.get('is_active', True)
            )
            return JsonResponse({'success': True, 'id': str(t.id)})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'PUT':
        if not HasPermission('asset_category:update')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            data = json.loads(request.body)
            t = HierarchyTemplate.objects.get(id=data.get('id'), tenant_id=tenant_id)
            name = data.get('name')
            if name != t.name and HierarchyTemplate.objects.filter(tenant_id=tenant_id, name=name).exists():
                return JsonResponse({'success': False, 'error': 'Hierarchy template name already exists in this tenant'}, status=400)

            t.name = name
            if 'description' in data:
                t.description = data.get('description')
            if 'path' in data:
                t.path = data.get('path', '/')
            if 'is_active' in data:
                t.is_active = data.get('is_active')
            t.save()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'DELETE':
        if not HasPermission('asset_category:delete')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            data = json.loads(request.body)
            t = HierarchyTemplate.objects.get(id=data.get('id'), tenant_id=tenant_id)
            t.is_active = False
            t.save()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    templates = HierarchyTemplate.objects.filter(tenant_id=tenant_id)
    category_count = AssetCategory.objects.filter(tenant_id=tenant_id).count()
    return render(request, 'hierarchy_templates.html', {
        'templates': templates,
        'category_count': category_count
    })

# Xử lý danh mục vị trí.
@login_required(login_url='portal_login')
@permission_required(('asset_category:read', 'asset:read'))
def portal_locations(request):
    from assets.models import Location
    import json
    from django.http import JsonResponse, HttpResponseForbidden
    from users.permissions import HasPermission

    tenant_id = request.user.tenant_id


    action = request.GET.get('action')
    if request.method == 'POST' and action == 'place_asset':
        try:
            data = json.loads(request.body)
            asset_id = data.get('asset_id')
            loc_id = data.get('location_id')
            cx = float(data.get('coords_x') or 0.0)
            cy = float(data.get('coords_y') or 0.0)
            fl = int(data.get('floor_level') or 1)

            from assets.models import Asset
            asset_obj = Asset.objects.filter(id=asset_id, tenant_id=tenant_id).first()
            if not asset_obj:
                return JsonResponse({'success': False, 'error': 'Asset not found'}, status=404)

            if loc_id:
                loc = Location.objects.filter(id=loc_id, tenant_id=tenant_id).first()
                if loc:
                    asset_obj.location = loc
                    asset_obj.zone_id = loc.code or loc.name
            else:
                asset_obj.location = None
                asset_obj.zone_id = ''

            asset_obj.coords_x = cx
            asset_obj.coords_y = cy
            asset_obj.floor_level = fl
            asset_obj.save()
            return JsonResponse({
                'success': True,
                'asset_id': str(asset_obj.id),
                'location_id': str(asset_obj.location_id) if asset_obj.location_id else None,
                'coords_x': asset_obj.coords_x,
                'coords_y': asset_obj.coords_y,
                'zone_id': asset_obj.zone_id
            })
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    if request.method == 'POST':
        if not HasPermission('asset_category:create')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            import uuid
            data = json.loads(request.body)
            name = (data.get('name') or '').strip()
            parent_id = data.get('parentId') or data.get('parent_id') or None
            code = (data.get('code') or '').strip().upper()
            zone_type = data.get('zone_type', 'STANDARD')
            floor_level = int(data.get('floor_level') or 1)
            center_x = float(data.get('center_x') or 25.0)
            center_y = float(data.get('center_y') or 20.0)
            floorplan_image = data.get('floorplan_image', '')

            if not name:
                return JsonResponse({'success': False, 'error': 'Tên không được để trống.'}, status=400)

            if zone_type == 'FLOORPLAN':
                parent_id = None
                code = code or ('MB-' + str(uuid.uuid4())[:6].upper())
                desc_val = data.get('description')
                if any(k in data for k in ('width_m', 'height_m', 'building_shape', 'polygon_points', 'spatials')):
                    desc_obj = {
                        'is_floorplan': True,
                        'width_m': float(data.get('width_m') or 120.0),
                        'height_m': float(data.get('height_m') or 80.0),
                        'building_shape': data.get('building_shape') or 'RECTANGLE',
                        'description': (desc_val or '').strip(),
                        'polygon_points': data.get('polygon_points') or [],
                        'spatials': data.get('spatials') or []
                    }
                    description_to_save = json.dumps(desc_obj, ensure_ascii=False)
                else:
                    description_to_save = desc_val
            else:
                # MANDATORY: Zone MUST belong to a Floorplan
                if not parent_id:
                    return JsonResponse({'success': False, 'error': 'Khu vực bắt buộc phải trực thuộc một Mặt Bằng.'}, status=400)
                parent_fp = Location.objects.filter(id=parent_id, tenant_id=tenant_id, is_active=True).first()
                if not parent_fp:
                    return JsonResponse({'success': False, 'error': 'Mặt Bằng được chọn không tồn tại hoặc đã bị khóa.'}, status=400)
                code = code or ('LOC-' + str(uuid.uuid4())[:6].upper())
                description_to_save = data.get('description')

            if Location.objects.filter(tenant_id=tenant_id, name=name, parent_id=parent_id).exists():
                return JsonResponse({'success': False, 'error': 'Tên này đã tồn tại trong cùng cấp phân nhóm.'}, status=400)

            l = Location.objects.create(
                tenant_id=tenant_id,
                name=name,
                code=code,
                zone_type=zone_type,
                floor_level=floor_level,
                center_x=center_x,
                center_y=center_y,
                floorplan_image=floorplan_image or '',
                description=description_to_save,
                parent_id=parent_id,
                is_active=data.get('is_active', True)
            )
            return JsonResponse({'success': True, 'id': str(l.id)})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'PUT':
        if not HasPermission('asset_category:update')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            data = json.loads(request.body)
            l = Location.objects.get(id=data.get('id'), tenant_id=tenant_id)
            name = (data.get('name') or l.name).strip()
            zone_type = data.get('zone_type', l.zone_type)
            parent_id = data.get('parentId') if 'parentId' in data else (data.get('parent_id') if 'parent_id' in data else l.parent_id)

            if zone_type != 'FLOORPLAN' and l.zone_type != 'FLOORPLAN':
                if not parent_id:
                    return JsonResponse({'success': False, 'error': 'Khu vực bắt buộc phải trực thuộc một Mặt Bằng.'}, status=400)

            if (name != l.name or parent_id != l.parent_id) and Location.objects.filter(tenant_id=tenant_id, name=name, parent_id=parent_id).exclude(id=l.id).exists():
                return JsonResponse({'success': False, 'error': 'Tên này đã tồn tại trong cùng cấp phân nhóm.'}, status=400)

            l.name = name
            if (zone_type == 'FLOORPLAN' or l.zone_type == 'FLOORPLAN') and any(k in data for k in ('width_m', 'height_m', 'building_shape', 'polygon_points', 'spatials')):
                try:
                    cur_desc = json.loads(l.description) if l.description else {}
                    if not isinstance(cur_desc, dict): cur_desc = {'description': l.description or ''}
                except Exception:
                    cur_desc = {'description': l.description or ''}
                if 'description' in data: cur_desc['description'] = data.get('description')
                if 'width_m' in data: cur_desc['width_m'] = float(data.get('width_m') or 120.0)
                if 'height_m' in data: cur_desc['height_m'] = float(data.get('height_m') or 80.0)
                if 'building_shape' in data: cur_desc['building_shape'] = data.get('building_shape') or 'RECTANGLE'
                if 'polygon_points' in data: cur_desc['polygon_points'] = data.get('polygon_points')
                if 'spatials' in data: cur_desc['spatials'] = data.get('spatials')
                l.description = json.dumps(cur_desc, ensure_ascii=False)
            elif 'description' in data:
                l.description = data.get('description')
            if 'parentId' in data or 'parent_id' in data:
                l.parent_id = parent_id
            if 'is_active' in data:
                l.is_active = data.get('is_active')
            if 'code' in data and data.get('code'):
                l.code = data.get('code').strip().upper()
            if 'zone_type' in data:
                l.zone_type = data.get('zone_type')
            if 'floor_level' in data:
                l.floor_level = int(data.get('floor_level') or 1)
            if 'center_x' in data and data.get('center_x') is not None:
                l.center_x = float(data.get('center_x'))
            if 'center_y' in data and data.get('center_y') is not None:
                l.center_y = float(data.get('center_y'))
            if 'floorplan_image' in data:
                l.floorplan_image = data.get('floorplan_image') or ''
            l.save()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'DELETE':
        if not HasPermission('asset_category:delete')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            data = json.loads(request.body)
            l = Location.objects.get(id=data.get('id'), tenant_id=tenant_id)
            l.is_active = False
            l.save()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    locations = Location.objects.filter(tenant_id=tenant_id)
    return JsonResponse({'success': True, 'data': [{
        'id': str(loc.id),
        'name': loc.name,
        'code': loc.code or '',
        'zone_type': loc.zone_type,
        'center_x': loc.center_x,
        'center_y': loc.center_y,
        'floor_level': loc.floor_level,
        'floorplan_image': loc.floorplan_image or '',
        'description': loc.description,
        'parentId': loc.parent_id,
        'isActive': loc.is_active
    } for loc in locations]})

# Quản lý hồ sơ máy và dữ liệu kiểm tra.
# TRA CỨU | Sổ tài sản trên web. Đối chiếu với asset_registry.html để theo dõi thao tác trên từng máy.
@login_required(login_url='portal_login')
@permission_required('asset:read')
def portal_asset_registry(request):
    from assets.models import Asset, AssetCategory, Location, HierarchyTemplate
    import json
    import uuid
    from django.http import JsonResponse, HttpResponseForbidden
    from users.permissions import HasPermission

    tenant_id = request.user.tenant_id

    if request.method == 'POST':
        if not HasPermission('asset:create')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            data = json.loads(request.body)
            category_id = data.get('category_id')
            location_id = data.get('location_id')
            template_id = data.get('hierarchy_template_id')
            zone_id_val = data.get('zone_id') or ''
            if location_id and not zone_id_val:
                t_loc = Location.objects.filter(id=location_id, tenant_id=tenant_id).first()
                if t_loc and t_loc.zone_type != 'FLOORPLAN':
                    zone_id_val = t_loc.code or t_loc.name

            asset_type_val = data.get('asset_type') or data.get('assetType')
            if not asset_type_val or asset_type_val not in ['MACHINERY', 'STATIC']:
                return JsonResponse({'success': False, 'error': 'Vui lòng chọn Loại tài sản hợp lệ (Thiết bị cơ điện hoặc Tài sản tĩnh).'}, status=400)

            a = Asset.objects.create(
                tenant_id=tenant_id,
                name=data.get('name'),
                model=data.get('model'),
                serial_number=data.get('serial_number'),
                qr_code=data.get('qr_code') or ("AST-" + str(uuid.uuid4())[:8].upper()),
                status=data.get('status', 'OPERATIONAL'),
                category_id=category_id if category_id else None,
                location_id=location_id if location_id else None,
                zone_id=zone_id_val,
                hierarchy_template_id=template_id if template_id else None,
                parent_id=data.get('parent_id') or None,
                manufacturer=data.get('manufacturer') or None,
                purchase_date=data.get('purchase_date') or None,
                value=data.get('value') or None,
                duty_cycle_ratio=float(data.get('duty_cycle_ratio') or 1.0),
                asset_type=asset_type_val,
                is_active=data.get('is_active', True),
                require_ble_beacon=bool(data.get('require_ble_beacon', True) if data.get('require_ble_beacon') is not None else True),
                ble_beacon_uuid=data.get('ble_beacon_uuid') or 'e2c56db5-dffb-48d2-b060-d0f5a71096e0',
                ble_mac_address=data.get('ble_mac_address') or None,
            )
            return JsonResponse({'success': True, 'id': str(a.id)})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'PUT':
        if not HasPermission('asset:update')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            data = json.loads(request.body)
            a = Asset.objects.get(id=data.get('id'), tenant_id=tenant_id)

            if 'name' in data: a.name = data.get('name')
            if 'model' in data: a.model = data.get('model')
            if 'serial_number' in data: a.serial_number = data.get('serial_number')
            if data.get('qr_code'): a.qr_code = data.get('qr_code')
            if 'status' in data: a.status = data.get('status')
            if 'asset_type' in data or 'assetType' in data:
                a.asset_type = data.get('asset_type') or data.get('assetType') or 'MACHINERY'

            if 'category_id' in data:
                category_id = data.get('category_id')
                a.category_id = category_id if category_id else None

            if 'location_id' in data:
                location_id = data.get('location_id')
                a.location_id = location_id if location_id else None
                if location_id:
                    t_loc = Location.objects.filter(id=location_id, tenant_id=tenant_id).first()
                    if t_loc and t_loc.zone_type != 'FLOORPLAN':
                        a.zone_id = t_loc.code or t_loc.name

            if 'hierarchy_template_id' in data:
                template_id = data.get('hierarchy_template_id')
                a.hierarchy_template_id = template_id if template_id else None

            if 'parent_id' in data:
                a.parent_id = data.get('parent_id') or None
            if 'manufacturer' in data:
                a.manufacturer = data.get('manufacturer') or None
            if 'purchase_date' in data:
                a.purchase_date = data.get('purchase_date') or None
            if 'is_active' in data:
                a.is_active = data.get('is_active', True)
            if 'require_ble_beacon' in data:
                a.require_ble_beacon = bool(data.get('require_ble_beacon'))
            if 'ble_beacon_uuid' in data:
                a.ble_beacon_uuid = data.get('ble_beacon_uuid')
            if 'ble_mac_address' in data:
                a.ble_mac_address = data.get('ble_mac_address')
            if 'duty_cycle_ratio' in data and data.get('duty_cycle_ratio') is not None:
                try:
                    dc_val = float(data.get('duty_cycle_ratio'))
                    a.duty_cycle_ratio = max(0.1, min(1.0, dc_val))
                    if a.current_rul_days is not None:
                        a.current_rul_calendar_days = round(a.current_rul_days / a.duty_cycle_ratio, 1)
                except (ValueError, TypeError):
                    pass
            if 'coords_x' in data and data.get('coords_x') is not None:
                a.coords_x = float(data.get('coords_x') or 0.0)
            if 'coords_y' in data and data.get('coords_y') is not None:
                a.coords_y = float(data.get('coords_y') or 0.0)
            if 'floor_level' in data and data.get('floor_level') is not None:
                a.floor_level = int(data.get('floor_level') or 1)
            if 'zone_id' in data and data.get('zone_id') is not None:
                a.zone_id = str(data.get('zone_id') or '')

            a.save()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'DELETE':
        if not HasPermission('asset:delete')().has_permission(request, None):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            data = json.loads(request.body)
            a = Asset.objects.get(id=data.get('id'), tenant_id=tenant_id, is_active=True)
            a.is_active = False # Soft delete to match DRF API
            a.save()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)


    assets = Asset.objects.filter(tenant_id=tenant_id, is_active=True).select_related('category', 'location', 'hierarchy_template')
    categories = AssetCategory.objects.filter(tenant_id=tenant_id)
    locations_list = list(Location.objects.filter(tenant_id=tenant_id, is_active=True))

    import unicodedata
    import re
    # Đổi đường dẫn phân cấp sang dạng ltree.
    def format_to_ltree(input_str):
        if not input_str: return ""
        normalized = unicodedata.normalize('NFD', input_str)
        no_diacritics = ''.join(c for c in normalized if unicodedata.category(c) != 'Mn')
        ltree = re.sub(r'[^a-zA-Z0-9\.]', '_', no_diacritics)
        ltree = re.sub(r'_+', '_', ltree)
        ltree = re.sub(r'\.+', '.', ltree)
        ltree = re.sub(r'^[\._]+|[\._]+$', '', ltree)
        return ltree

    floorplans = [l for l in locations_list if l.zone_type == 'FLOORPLAN']
    zones = [l for l in locations_list if l.zone_type != 'FLOORPLAN' and not l.code.startswith('__')]

    floorplans_data = [{'id': str(fp.id), 'name': fp.name, 'code': fp.code} for fp in floorplans]
    zones_data = [{'id': str(z.id), 'name': z.name, 'code': z.code, 'parent_id': str(z.parent_id or ''), 'floor_level': z.floor_level, 'center_x': z.center_x, 'center_y': z.center_y} for z in zones]

    # Build 2-Tier Tree Data (Floorplan -> Zones)
    # Dựng cây vị trí theo quan hệ cha con.
    def build_location_tree(parent_fp_id=None):
        nodes = []
        if parent_fp_id is None:
            # Root level: Floorplans
            for fp in floorplans:
                child_zones_of_fp = [z for z in zones if str(z.parent_id) == str(fp.id)]
                child_zone_codes = {z.code for z in child_zones_of_fp if z.code}
                child_zone_names = {z.name for z in child_zones_of_fp if z.name}
                child_zone_ids = {str(z.id) for z in child_zones_of_fp}

                # Kiểm tra tài sản thuộc khu vực con.
                def asset_belongs_to_child(a):
                    if a.location_id and str(a.location_id) in child_zone_ids:
                        return True
                    if a.zone_id and (a.zone_id in child_zone_codes or a.zone_id in child_zone_names):
                        return True
                    return False

                # Only assets assigned to fp that DO NOT belong to any child zone
                fp_assets = [
                    a for a in assets
                    if a.location and str(a.location.id) == str(fp.id) and not asset_belongs_to_child(a)
                ]
                nodes.append({
                    'id': str(fp.id),
                    'name': fp.name,
                    'code': fp.code,
                    'zone_type': 'FLOORPLAN',
                    'is_active': fp.is_active,
                    'assets': fp_assets,
                    'children': build_location_tree(str(fp.id))
                })
            # Also catch any legacy zones without parent
            orphan_zones = [z for z in zones if not z.parent_id or not any(str(fp.id) == str(z.parent_id) for fp in floorplans)]
            for oz in orphan_zones:
                oz_assets = [
                    a for a in assets
                    if str(a.location_id) == str(oz.id) or (
                        not a.location_id and a.zone_id and (a.zone_id == oz.code or a.zone_id == oz.name)
                    )
                ]
                nodes.append({
                    'id': str(oz.id),
                    'name': oz.name,
                    'code': oz.code,
                    'zone_type': oz.zone_type,
                    'is_active': oz.is_active,
                    'assets': oz_assets,
                    'children': []
                })
        else:
            # Child level: Zones under this floorplan
            child_zones = [z for z in zones if str(z.parent_id) == str(parent_fp_id)]
            for z in child_zones:
                z_assets = [
                    a for a in assets
                    if str(a.location_id) == str(z.id) or (
                        (not a.location_id or str(a.location_id) == str(parent_fp_id)) and
                        a.zone_id and (a.zone_id == z.code or a.zone_id == z.name)
                    )
                ]
                nodes.append({
                    'id': str(z.id),
                    'name': z.name,
                    'code': z.code,
                    'zone_type': z.zone_type,
                    'is_active': z.is_active,
                    'assets': z_assets,
                    'children': []
                })
        return nodes

    tree_locations = build_location_tree(None)
    assigned_in_tree_ids = set()
    # Thu thập mã tài sản trong nhánh đang xét.
    def collect_tree_asset_ids(tree_nodes):
        for n in tree_nodes:
            for a in n.get('assets', []):
                assigned_in_tree_ids.add(str(a.id))
            collect_tree_asset_ids(n.get('children', []))
    collect_tree_asset_ids(tree_locations)

    unassigned_assets = [a for a in assets if str(a.id) not in assigned_in_tree_ids]

    context = {
        'assets': assets,
        'categories': categories,
        'tree_locations': tree_locations,
        'unassigned_assets': unassigned_assets,
        'locations': locations_list,
        'floorplans': floorplans,
        'floorplans_json': json.dumps(floorplans_data, default=str),
        'zones_json': json.dumps(zones_data, default=str),
        'templates': HierarchyTemplate.objects.filter(tenant_id=tenant_id, is_active=True)
    }
    return render(request, 'asset_registry.html', context)

# Điều phối các thao tác trên phiếu từ trang quản lý.
# TRA CỨU | Trang phiếu công việc. Đối chiếu với work_orders.html để tìm các nút trên giao diện.
@login_required(login_url='portal_login')
@permission_required('work_order:read')
def portal_work_orders(request):
    from workorders.models import WorkOrder, WorkOrderChecklistItem
    from assets.models import Asset
    from users.models import User
    import json
    from django.http import JsonResponse
    from django.utils.dateparse import parse_datetime
    from django.utils import timezone

    tenant_id = request.user.tenant_id

    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            action = data.get('action')
            if action == 'report_incident':
                wo_id = data.get('work_order_id') or data.get('id') or data.get('wo_id')
                wo = WorkOrder.objects.filter(id=wo_id, tenant_id=tenant_id).first()
                if not wo:
                    return JsonResponse({'success': False, 'error': 'Phiếu công việc không tồn tại'}, status=404)
                description = str(data.get('description', '') or '').strip()
                if not description:
                    return JsonResponse({'success': False, 'error': 'Vui lòng nhập mô tả chi tiết sự cố phát sinh.'}, status=400)
                proposed_action = data.get('proposed_action') or data.get('proposedAction') or 'CORE_REPLACEMENT'
                priority = data.get('priority') or 'HIGH'
                from notifications.services import notify_work_order_incident_reported
                notifs = notify_work_order_incident_reported(
                    work_order=wo,
                    technician=request.user,
                    incident_description=description,
                    proposed_action=proposed_action,
                    priority=priority
                )
                return JsonResponse({'success': True, 'message': 'Đã gửi báo cáo phát sinh sự cố tới Quản đốc bảo trì thành công.', 'count': len(notifs) if isinstance(notifs, list) else 1})

            if action == 'toggle_checklist':
                if not check_perm(request, ('work_order:execute', 'work_order:update')):
                    return JsonResponse({'success': False, 'error': 'Permission denied: work_order:execute required'}, status=403)
                item = WorkOrderChecklistItem.objects.get(id=data.get('item_id'), tenant_id=tenant_id)
                is_completed = bool(data.get('is_completed'))
                actual_val = data.get('actual_value')
                if actual_val is None:
                    actual_val = item.actual_value

                if is_completed and item.input_type == 'NUMBER':
                    val_str = str(actual_val or '').strip().replace(',', '.')
                    if not val_str:
                        return JsonResponse({'success': False, 'error': f"Mục '{item.item_name}' yêu cầu phải nhập số liệu đo kiểm trước khi đánh dấu hoàn thành."}, status=400)
                    try:
                        float(val_str)
                    except ValueError:
                        return JsonResponse({'success': False, 'error': f"Số liệu đo kiểm của mục '{item.item_name}' phải là một số hợp lệ."}, status=400)

                item.is_completed = is_completed
                if 'actual_value' in data:
                    item.actual_value = data.get('actual_value')
                item.save()

                if item.input_type == 'NUMBER' and item.actual_value and item.work_order and item.work_order.asset:
                    try:
                        num_val = float(str(item.actual_value).strip().replace(',', '.'))
                        lower_name = item.item_name.lower()
                        metric_code = 'VIBRATION'
                        unit_str = 'mm/s'
                        if 'nhiệt' in lower_name or 'temp' in lower_name:
                            metric_code = 'TEMPERATURE'
                            unit_str = '°C'
                        elif 'áp' in lower_name or 'press' in lower_name:
                            metric_code = 'PRESSURE'
                            unit_str = 'bar'
                        elif 'dòng' in lower_name or 'current' in lower_name:
                            metric_code = 'CURRENT'
                            unit_str = 'A'
                        elif 'vòng' in lower_name or 'rpm' in lower_name or 'tốc độ' in lower_name or 'speed' in lower_name:
                            metric_code = 'RPM'
                            unit_str = 'RPM'
                        elif 'rung' in lower_name or 'vibrat' in lower_name:
                            metric_code = 'VIBRATION'
                            unit_str = 'mm/s'

                        from algorithms.anomaly_detection import ConditionMonitoringEngine
                        ConditionMonitoringEngine.process_readings(
                            asset=item.work_order.asset,
                            readings_data=[{
                                'metricCode': metric_code,
                                'value': num_val,
                                'unit': unit_str,
                                'remarks': f"Ghi nhận từ phiếu bảo trì {item.work_order.code or item.work_order.title} - mục {item.item_name}"
                            }],
                            machine_state='RUNNING',
                            ambient_temperature=None,
                            recorded_at=timezone.now(),
                            recorded_by=request.user if request.user and request.user.is_authenticated else None,
                            tenant=item.work_order.tenant,
                            work_order=item.work_order,
                            checklist_item=item,
                            measurement_phase='PRE_REPAIR_DIAGNOSTIC' if item.work_order and item.work_order.status == 'IN_PROGRESS' else 'ROUTINE'
                        )
                    except Exception:
                        pass

                return JsonResponse({'success': True})

            elif action == 'add_checklist':
                if not check_perm(request, 'work_order:update'):
                    return JsonResponse({'success': False, 'error': 'Permission denied: work_order:update required'}, status=403)
                wo_target_id = data.get('work_order_id') or data.get('wo_id')
                wo = WorkOrder.objects.get(id=wo_target_id, tenant_id=tenant_id)
                item = WorkOrderChecklistItem.objects.create(
                    tenant_id=tenant_id,
                    work_order=wo,
                    item_name=data.get('item_name'),
                    input_type=data.get('input_type', 'PASS_FAIL'),
                    expected_value=data.get('expected_value') or None,
                    is_mandatory=bool(data.get('is_mandatory', False)),
                    stage=str(data.get('stage') or '').strip()
                )
                return JsonResponse({'success': True, 'id': str(item.id)})

            else:
                if not check_perm(request, 'work_order:create'):
                    return JsonResponse({'success': False, 'error': 'Permission denied: work_order:create required'}, status=403)
                asset_id = data.get('asset_id')
                if not asset_id:
                    return JsonResponse({'success': False, 'error': 'Vui lòng chọn thiết bị cho phiếu công việc.'}, status=400)
                assigned_to_id = data.get('assigned_to_id')

                # Auto-inherit location from asset if not manually supplied
                asset_obj = Asset.objects.filter(id=asset_id, tenant_id=tenant_id).first() if asset_id else None
                zone_id = data.get('zone_id') if data.get('zone_id') else (asset_obj.zone_id if asset_obj else '')
                floor_level = int(data.get('floor_level') if data.get('floor_level') is not None else (asset_obj.floor_level if asset_obj else 1))
                coords_x = float(data.get('coords_x') if data.get('coords_x') is not None else (asset_obj.coords_x if asset_obj else 0.0))
                coords_y = float(data.get('coords_y') if data.get('coords_y') is not None else (asset_obj.coords_y if asset_obj else 0.0))

                priority_val = data.get('priority', 'MEDIUM')
                raw_deadline = data.get('deadline')
                deadline_dt = parse_datetime(raw_deadline) if raw_deadline else None
                if not deadline_dt and raw_deadline:
                    try:
                        from datetime import datetime
                        deadline_dt = timezone.make_aware(datetime.strptime(raw_deadline, '%Y-%m-%d').replace(hour=17, minute=0, second=0))
                    except Exception:
                        deadline_dt = None

                # SLA Deadline Auto-fallback Matrix
                if not deadline_dt:
                    now_dt = timezone.now()
                    from datetime import timedelta
                    if priority_val == 'URGENT':
                        deadline_dt = now_dt + timedelta(hours=2)
                    elif priority_val == 'HIGH':
                        deadline_dt = now_dt + timedelta(hours=4)
                    elif priority_val == 'LOW':
                        deadline_dt = now_dt + timedelta(hours=72)
                    else:  # MEDIUM
                        deadline_dt = now_dt + timedelta(hours=24)

                # Phase 11.3 TSP routing fields
                incident_loc_id = data.get('incident_location_id')
                if not incident_loc_id and zone_id:
                    from assets.models import Location
                    import uuid
                    loc_match = None
                    try:
                        uuid.UUID(str(zone_id))
                        loc_match = Location.objects.filter(tenant_id=tenant_id, id=zone_id).first()
                    except (ValueError, TypeError, Exception):
                        loc_match = None
                    if not loc_match:
                        loc_match = Location.objects.filter(tenant_id=tenant_id, code=zone_id).first()
                    if loc_match:
                        incident_loc_id = loc_match.id

                # Đọc giá trị giờ từ dữ liệu nhập.
                def parse_time_val(t_val):
                    if not t_val:
                        return None
                    try:
                        from datetime import datetime
                        return datetime.strptime(str(t_val).strip()[:5], '%H:%M').time()
                    except Exception:
                        return None

                req_tools = data.get('required_tools', [])
                if req_tools and isinstance(req_tools, list):
                    from assets.models import Tool
                    for t_code in req_tools:
                        t_obj = Tool.objects.filter(tenant_id=tenant_id, code=t_code, is_active=True).first()
                        if t_obj and t_obj.available_quantity <= 0:
                            return JsonResponse({'success': False, 'error': f"Dụng cụ '{t_obj.name}' ({t_obj.code}) hiện đã hết số lượng khả dụng."}, status=400)

                req_parts = data.get('required_spare_parts', [])
                if req_parts and isinstance(req_parts, list):
                    from assets.models import SparePart
                    for sp_id in req_parts:
                        sp_obj = SparePart.objects.filter(tenant_id=tenant_id, id=sp_id).first()
                        if sp_obj and sp_obj.quantity_in_stock <= 0:
                            return JsonResponse({'success': False, 'error': f"Vật tư '{sp_obj.name}' hiện đã hết hàng tồn kho."}, status=400)

                wo = WorkOrder.objects.create(
                    tenant_id=tenant_id,
                    title=data.get('title'),
                    description=data.get('description'),
                    priority=priority_val,
                    status='ASSIGNED' if (assigned_to_id and data.get('status') in ('CREATED', None, '')) else data.get('status', 'CREATED'),
                    type=data.get('type', 'CORRECTIVE'),
                    maintenance_action=data.get('maintenance_action') or data.get('maintenanceAction') or 'GENERAL',
                    parent_id_id=data.get('parent_id') if data.get('parent_id') else None,
                    asset_id=asset_id,
                    assigned_to_id=assigned_to_id if assigned_to_id else None,
                    deadline=deadline_dt,
                    created_by=request.user,
                    # Hungarian & Optimization fields
                    required_skill=data.get('required_skill', '') or '',
                    min_skill_level=int(data.get('min_skill_level', 1)) if data.get('min_skill_level') else 1,
                    required_certification=data.get('required_certification', '') or '',
                    required_tools=data.get('required_tools', []),
                    required_spare_parts=data.get('required_spare_parts', []),
                    is_crew_task=bool(data.get('is_crew_task', False)),
                    depends_on_wo_id=data.get('depends_on_wo_id') if data.get('depends_on_wo_id') else None,
                    zone_id=zone_id or '',
                    floor_level=floor_level,
                    coords_x=coords_x,
                    coords_y=coords_y,
                    incident_location_id=incident_loc_id,
                    tool_pickup_location_id=data.get('tool_pickup_location_id') or None,
                    maintenance_window_start=parse_time_val(data.get('maintenance_window_start')),
                    maintenance_window_end=parse_time_val(data.get('maintenance_window_end')),
                    # Phase 11.8 Decision Tree & HSM fields
                    severity_level='NORMAL_MAINTENANCE' if (data.get('severity_level') in ('NORMAL', None, '')) else data.get('severity_level'),
                    marginal_boundary_warning=bool(data.get('marginal_boundary_warning', False)),
                    decision_path_explanation=data.get('decision_path_explanation', '') or '',
                    override_reason=data.get('override_reason', '') or '',
                )

                # Initialize vendor_cost if specified during Work Order creation by supervisor
                raw_vcost = data.get('vendor_cost') if 'vendor_cost' in data else data.get('vendorCost')
                if raw_vcost is not None and str(raw_vcost).strip() != '':
                    try:
                        from decimal import Decimal
                        v_dec = Decimal(str(raw_vcost))
                        if v_dec >= Decimal('0'):
                            from workorders.models import WorkOrderCost
                            WorkOrderCost.objects.update_or_create(
                                work_order=wo,
                                tenant=wo.tenant,
                                defaults={'vendor_cost': v_dec}
                            )
                    except Exception:
                        pass

                # Save initial checklists if provided
                if 'checklists' in data and isinstance(data['checklists'], list):
                    from workorders.models import WorkOrderChecklistItem
                    for pc in data['checklists']:
                        c_name = str(pc.get('item_name') or pc.get('itemName') or '').strip()
                        if not c_name:
                            continue
                        c_type = str(pc.get('input_type') or pc.get('inputType') or 'PASS_FAIL').upper()
                        if c_type not in ('PASS_FAIL', 'NUMBER', 'TEXT'):
                            c_type = 'PASS_FAIL'
                        c_exp = str(pc.get('expected_value') or pc.get('expectedValue') or '').strip() or None
                        c_mand = bool(pc.get('is_mandatory') if 'is_mandatory' in pc else pc.get('isMandatory', False))
                        c_stage = str(pc.get('stage') or '').strip()
                        WorkOrderChecklistItem.objects.create(
                            tenant_id=tenant_id,
                            work_order=wo,
                            item_name=c_name,
                            input_type=c_type,
                            expected_value=c_exp,
                            is_mandatory=c_mand,
                            stage=c_stage,
                            is_completed=False
                        )

                # Link to AssetAnomalyAlert if created from anomaly alert
                alert_id = data.get('alert_id')
                if alert_id:
                    try:
                        from assets.models import AssetAnomalyAlert, SparePart
                        alert_obj = AssetAnomalyAlert.objects.filter(id=alert_id, tenant_id=tenant_id).first()
                        if alert_obj:
                            alert_obj.draft_work_order = wo
                            alert_obj.save(update_fields=['draft_work_order'])
                            from workorders.models import WorkOrderMaterial
                            # Giai đoạn 2 HSM: Chuẩn bị vật tư vòng bi cốt lõi
                            skf_part = SparePart.objects.filter(tenant_id=tenant_id, part_number='VF-BEAR-6205').first()
                            if skf_part:
                                WorkOrderMaterial.objects.create(
                                    tenant_id=tenant_id,
                                    work_order=wo,
                                    spare_part=skf_part,
                                    quantity=Decimal('1.0'),
                                    actual_cost=skf_part.unit_cost
                                )
                    except Exception:
                        pass

                return JsonResponse({'success': True, 'id': str(wo.id)})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'PUT':
        try:
            data = json.loads(request.body)
            wo_id = data.get('id') or request.GET.get('id')
            wo = WorkOrder.objects.get(id=wo_id, tenant_id=tenant_id)
            from django.utils import timezone

            # 1. Update Status Action
            if 'status' in data and data.get('status') in ['ASSIGNED', 'IN_PROGRESS', 'ON_HOLD', 'COMPLETED', 'CANCELED', 'CANCELLED']:
                if not check_perm(request, ('work_order:execute', 'work_order:update')):
                    return JsonResponse({'success': False, 'error': 'Permission denied: work_order:execute required'}, status=403)
                new_status = data.get('status')
                current_status = wo.status
                if data.get('resolution_notes'):
                    wo.resolution_notes = data.get('resolution_notes')

                if current_status == new_status or (current_status in ['CANCELED', 'CANCELLED'] and new_status in ['CANCELED', 'CANCELLED']):
                    if new_status == 'COMPLETED':
                        incoming_notes = str(data.get('resolution_notes') or data.get('resolutionNotes') or '').strip()
                        existing_notes = str(wo.resolution_notes or '').strip()
                        incoming_vib = data.get('postRepairVibration') or data.get('post_repair_vibration')
                        incoming_temp = data.get('postRepairTemperature') or data.get('post_repair_temperature')
                        has_diff_notes = bool(incoming_notes and existing_notes and incoming_notes != existing_notes)
                        has_diff_vib = bool(incoming_vib is not None and wo.post_repair_vibration is not None and abs(float(incoming_vib) - float(wo.post_repair_vibration)) > 0.001)
                        has_diff_temp = bool(incoming_temp is not None and wo.post_repair_temperature is not None and abs(float(incoming_temp) - float(wo.post_repair_temperature)) > 0.001)
                        if has_diff_notes or has_diff_vib or has_diff_temp:
                            return JsonResponse({
                                'success': False,
                                'error': 'Xung đột dữ liệu nghiệm thu: Phiếu việc đã được nghiệm thu hoàn thành trước đó với dữ liệu khác. Vui lòng làm mới dữ liệu.',
                                'code': 'WORK_ORDER_ALREADY_COMPLETED_CONFLICT'
                            }, status=409)
                    return JsonResponse({'success': True})

                if current_status != new_status:
                    if new_status == 'ASSIGNED':
                        raise Exception("Cannot manually change status to ASSIGNED")
                    elif new_status == 'IN_PROGRESS':
                        if current_status not in ['ASSIGNED', 'ON_HOLD']:
                            raise Exception("Work Order can only be started from ASSIGNED or ON_HOLD state")
                        if str(wo.assigned_to_id) != str(request.user.id) and not check_perm(request, 'work_order:update'):
                            raise Exception("Only the assignee can start the Work Order")
                        if current_status == 'ON_HOLD' or getattr(wo, 'is_on_hold', False):
                            from algorithms.decision_tree_hsm import DecisionTreeChecklistEngine
                            DecisionTreeChecklistEngine.resume_work_order(wo, request.user, data.get('notes', ''))
                        else:
                            wo.actual_start_time = timezone.now()

                        # Cập nhật tọa độ và khu vực của kỹ thuật viên theo vị trí máy khi có sự kiện
                        assigned_user = wo.assigned_to or request.user
                        if hasattr(assigned_user, 'technician_profile'):
                            tp = assigned_user.technician_profile
                            snap_x = wo.coords_x or (wo.asset.coords_x if wo.asset else None)
                            snap_y = wo.coords_y or (wo.asset.coords_y if wo.asset else None)
                            snap_zone = wo.zone_id or (wo.asset.zone_id if wo.asset else None)
                            snap_floor = wo.floor_level or (wo.asset.floor_level if wo.asset else None)
                            if snap_x is not None: tp.coords_x = snap_x
                            if snap_y is not None: tp.coords_y = snap_y
                            if snap_zone: tp.zone_id = snap_zone
                            if snap_floor: tp.floor_level = snap_floor
                            tp.availability_status = 'BUSY'
                            tp.save()

                        # Thông báo ngay cho giám sát viên hoặc người tạo phiếu
                        try:
                            from notifications.services import notify_work_order_started
                            notify_work_order_started(wo, technician=request.user)
                        except Exception:
                            pass

                    elif new_status == 'ON_HOLD':
                        if current_status != 'IN_PROGRESS':
                            raise Exception("Chỉ có thể tạm dừng phiếu đang thực hiện (IN_PROGRESS)")
                        assigned_user = wo.assigned_to or request.user
                        if hasattr(assigned_user, 'technician_profile'):
                            tp = assigned_user.technician_profile
                            still_busy = WorkOrder.objects.filter(
                                tenant_id=wo.tenant_id,
                                assigned_to=assigned_user,
                                status='IN_PROGRESS'
                            ).exclude(id=wo.id).exists()
                            tp.availability_status = 'BUSY' if still_busy else 'AVAILABLE'
                            tp.save()
                        from algorithms.decision_tree_hsm import DecisionTreeChecklistEngine
                        hold_reason = data.get('holdReason') or data.get('hold_reason') or 'WAITING_PARTS'
                        DecisionTreeChecklistEngine.hold_work_order(
                            wo, request.user, hold_reason=hold_reason, notes=data.get('notes', '')
                        )

                    elif new_status == 'COMPLETED':
                        if str(wo.assigned_to_id) != str(request.user.id) and not check_perm(request, 'work_order:update'):
                            raise Exception("Only the assignee can complete the Work Order")

                        # Tách giá trị cần xử lý.
                        def _extract_val(d, *keys, default=None):
                            for k in keys:
                                if k in d and d[k] is not None:
                                    return d[k]
                            return default

                        # Đọc số thập phân.
                        def _extract_decimal(d, *keys):
                            for k in keys:
                                if k in d and d[k] is not None:
                                    v = d[k]
                                    if str(v).strip() != '':
                                        from decimal import Decimal
                                        dec_val = Decimal(str(v))
                                        if dec_val < Decimal('0.00'):
                                            raise Exception(f"Giá trị {k} không được là số âm ({dec_val}).")
                                        return dec_val
                            return None

                        m_state = _extract_val(data, 'machine_state', 'machineState', 'postRepairMachineState', default='RUNNING')
                        post_repair_payload = None
                        if any(k in data for k in ('postRepairVibration', 'postRepairTemperature', 'postRepairLoadFactor', 'post_repair_vibration', 'post_repair_temperature', 'machine_state', 'machineState', 'postRepairMachineState')):
                            post_repair_payload = {
                                'vibration': _extract_val(data, 'postRepairVibration', 'post_repair_vibration'),
                                'temperature': _extract_val(data, 'postRepairTemperature', 'post_repair_temperature'),
                                'load_factor': _extract_val(data, 'postRepairLoadFactor', 'post_repair_load_factor', default=1.0),
                                'machine_state': m_state,
                            }

                        from workorders.services import WorkOrderTransitionService
                        wo = WorkOrderTransitionService.complete_work_order(
                            work_order_id=wo.id,
                            user=request.user,
                            resolution_notes=data.get('resolution_notes', '') or data.get('resolutionNotes', ''),
                            maintenance_action=_extract_val(data, 'maintenance_action', 'maintenanceAction', default=wo.maintenance_action or 'GENERAL'),
                            actual_duration_minutes=_extract_val(data, 'actual_duration_minutes', 'actualDurationMinutes'),
                            post_repair_data=post_repair_payload,
                            tenant_id=tenant_id,
                            warranty_covered_amount=_extract_decimal(data, 'warranty_covered_amount', 'warrantyCoveredAmount'),
                            insurance_covered_amount=_extract_decimal(data, 'insurance_covered_amount', 'insuranceCoveredAmount'),
                            vendor_cost=_extract_decimal(data, 'vendor_cost', 'vendorCost', 'vendorServiceCost')
                        )

                    elif new_status in ['CANCELED', 'CANCELLED']:
                        if current_status == 'COMPLETED':
                            raise Exception("Cannot cancel a COMPLETED Work Order")
                        if current_status not in ['CANCELED', 'CANCELLED']:
                            from workorders.services import WorkOrderTransitionService
                            WorkOrderTransitionService.restore_work_order_inventory(wo)
                            WorkOrderTransitionService.cancel_work_order_reservations(wo)
                        new_status = 'CANCELLED'

                    wo.status = new_status
                    wo.save()
                return JsonResponse({'success': True})

            # 2. Assign Action
            elif 'assigned_to_id' in data and 'title' not in data:
                if not check_perm(request, ('work_order:reassign', 'work_order:update')):
                    return JsonResponse({'success': False, 'error': 'Permission denied: work_order:reassign required'}, status=403)
                if wo.status in ['COMPLETED', 'CANCELED', 'CANCELLED']:
                    raise Exception("Cannot reassign a completed or canceled work order")

                new_assignee_id = data.get('assigned_to_id')
                if str(wo.assigned_to_id) != str(new_assignee_id):
                    wo.assigned_to_id = new_assignee_id if new_assignee_id else None
                    if new_assignee_id:
                        wo.assigned_at = timezone.now()
                        if wo.status == 'IN_PROGRESS':
                            wo.status = 'ASSIGNED'
                            wo.actual_start_time = None
                        elif wo.status == 'CREATED':
                            wo.status = 'ASSIGNED'
                    wo.save()
                return JsonResponse({'success': True})

            # 3. Full Update Action
            else:
                if not check_perm(request, 'work_order:update'):
                    return JsonResponse({'success': False, 'error': 'Permission denied: work_order:update required'}, status=403)
                asset_id = data.get('asset_id')
                if not asset_id:
                    return JsonResponse({'success': False, 'error': 'Vui lòng chọn thiết bị cho phiếu công việc.'}, status=400)
                assigned_to_id = data.get('assigned_to_id')

                wo.title = data.get('title')
                wo.description = data.get('description')
                wo.priority = data.get('priority')
                wo.status = data.get('status')
                wo.asset_id = asset_id
                wo.assigned_to_id = assigned_to_id if assigned_to_id else None

                if data.get('deadline'):
                    wo.deadline = parse_datetime(data.get('deadline'))
                else:
                    wo.deadline = None

                # Hungarian & Optimization fields in PUT
                if 'required_skill' in data:
                    wo.required_skill = data.get('required_skill') or ''
                if 'min_skill_level' in data:
                    wo.min_skill_level = int(data.get('min_skill_level', 1)) if data.get('min_skill_level') else 1
                if 'required_certification' in data:
                    wo.required_certification = data.get('required_certification') or ''
                if 'required_tools' in data:
                    wo.required_tools = data.get('required_tools', [])
                if 'required_spare_parts' in data:
                    wo.required_spare_parts = data.get('required_spare_parts', [])
                if 'is_crew_task' in data:
                    wo.is_crew_task = bool(data.get('is_crew_task', False))
                if 'depends_on_wo_id' in data:
                    wo.depends_on_wo_id = data.get('depends_on_wo_id') if data.get('depends_on_wo_id') else None
                if 'zone_id' in data:
                    wo.zone_id = data.get('zone_id') or ''
                if 'floor_level' in data:
                    wo.floor_level = int(data.get('floor_level', 1))
                if 'coords_x' in data and data.get('coords_x') is not None:
                    wo.coords_x = float(data.get('coords_x'))
                if 'coords_y' in data and data.get('coords_y') is not None:
                    wo.coords_y = float(data.get('coords_y'))
                if 'incident_location_id' in data:
                    wo.incident_location_id = data.get('incident_location_id') or None
                if 'tool_pickup_location_id' in data:
                    wo.tool_pickup_location_id = data.get('tool_pickup_location_id') or None
                if 'maintenance_window_start' in data:
                    raw_s = data.get('maintenance_window_start')
                    if raw_s:
                        try:
                            from datetime import datetime
                            wo.maintenance_window_start = datetime.strptime(str(raw_s).strip()[:5], '%H:%M').time()
                        except Exception:
                            pass
                    else:
                        wo.maintenance_window_start = None
                if 'maintenance_window_end' in data:
                    raw_e = data.get('maintenance_window_end')
                    if raw_e:
                        try:
                            from datetime import datetime
                            wo.maintenance_window_end = datetime.strptime(str(raw_e).strip()[:5], '%H:%M').time()
                        except Exception:
                            pass
                    else:
                        wo.maintenance_window_end = None
                if 'maintenance_action' in data or 'maintenanceAction' in data:
                    wo.maintenance_action = data.get('maintenance_action') or data.get('maintenanceAction') or wo.maintenance_action
                if 'severity_level' in data:
                    s_raw = data.get('severity_level')
                    wo.severity_level = 'NORMAL_MAINTENANCE' if (s_raw in ('NORMAL', None, '')) else s_raw
                if 'marginal_boundary_warning' in data:
                    wo.marginal_boundary_warning = bool(data.get('marginal_boundary_warning', False))
                if 'decision_path_explanation' in data:
                    wo.decision_path_explanation = data.get('decision_path_explanation') or ''
                if 'override_reason' in data:
                    wo.override_reason = data.get('override_reason') or ''

                wo.save()

                # Update vendor_cost if modified during Work Order editing
                if 'vendor_cost' in data or 'vendorCost' in data:
                    raw_vcost = data.get('vendor_cost') if 'vendor_cost' in data else data.get('vendorCost')
                    if raw_vcost is not None and str(raw_vcost).strip() != '':
                        from decimal import Decimal
                        try:
                            v_dec = Decimal(str(raw_vcost))
                        except Exception:
                            return JsonResponse({'success': False, 'error': f'Định dạng chi phí thuê ngoài không hợp lệ: {raw_vcost}'}, status=400)
                        if v_dec < Decimal('0.00'):
                            return JsonResponse({'success': False, 'error': 'Chi phí thuê ngoài (vendor_cost) không được là số âm.'}, status=400)
                        from workorders.models import WorkOrderCost
                        WorkOrderCost.objects.update_or_create(
                            work_order=wo,
                            tenant=wo.tenant,
                            defaults={'vendor_cost': v_dec}
                        )

                # Sync checklists if provided
                if 'checklists' in data and isinstance(data['checklists'], list):
                    from workorders.models import WorkOrderChecklistItem
                    kept_ids = set()
                    for pc in data['checklists']:
                        cid = pc.get('id')
                        c_name = str(pc.get('item_name') or pc.get('itemName') or '').strip()
                        if not c_name:
                            continue
                        c_type = str(pc.get('input_type') or pc.get('inputType') or 'PASS_FAIL').upper()
                        if c_type not in ('PASS_FAIL', 'NUMBER', 'TEXT'):
                            c_type = 'PASS_FAIL'
                        c_exp = str(pc.get('expected_value') or pc.get('expectedValue') or '').strip() or None
                        c_mand = bool(pc.get('is_mandatory') if 'is_mandatory' in pc else pc.get('isMandatory', False))
                        c_stage = str(pc.get('stage') or '').strip()

                        if cid:
                            existing_item = WorkOrderChecklistItem.objects.filter(id=cid, work_order=wo, tenant_id=tenant_id).first()
                            if existing_item:
                                existing_item.item_name = c_name
                                existing_item.input_type = c_type
                                existing_item.expected_value = c_exp
                                existing_item.is_mandatory = c_mand
                                existing_item.stage = c_stage
                                existing_item.save()
                                kept_ids.add(str(existing_item.id))
                                continue

                        new_item = WorkOrderChecklistItem.objects.create(
                            tenant_id=tenant_id,
                            work_order=wo,
                            item_name=c_name,
                            input_type=c_type,
                            expected_value=c_exp,
                            is_mandatory=c_mand,
                            stage=c_stage,
                            is_completed=False
                        )
                        kept_ids.add(str(new_item.id))

                    wo.checklists.exclude(id__in=kept_ids).filter(is_completed=False).delete()

                return JsonResponse({'success': True})
        except Exception as e:
            err_msg = str(e)
            if hasattr(e, 'detail'):
                detail = e.detail
                if isinstance(detail, list) and len(detail) > 0:
                    err_msg = str(detail[0])
                elif isinstance(detail, dict):
                    err_msg = '; '.join([f"{k}: {v[0] if isinstance(v, list) else v}" for k, v in detail.items()])
                elif isinstance(detail, str):
                    err_msg = detail
            return JsonResponse({'success': False, 'error': err_msg}, status=400)

    elif request.method == 'DELETE':
        try:
            data = json.loads(request.body)
            action = data.get('action')
            if action == 'delete_checklist':
                if not check_perm(request, 'work_order:update'):
                    return JsonResponse({'success': False, 'error': 'Permission denied: work_order:update required'}, status=403)
                item = WorkOrderChecklistItem.objects.get(id=data.get('item_id'), tenant_id=tenant_id)
                wo = item.work_order
                if item.is_mandatory and (wo.maintenance_action == 'CORE_REPLACEMENT' or getattr(wo, 'severity_level', None) == 'CRITICAL_OVERHAUL'):
                    return JsonResponse({'success': False, 'error': 'Không thể xóa bước kiểm tra bắt buộc của quy trình đại tu CORE_REPLACEMENT.'}, status=400)
                item.delete()
            else:
                if not check_perm(request, 'work_order:delete'):
                    return JsonResponse({'success': False, 'error': 'Permission denied: work_order:delete required'}, status=403)
                wo = WorkOrder.objects.get(id=data.get('id'), tenant_id=tenant_id)
                if wo.status not in ['CREATED', 'ASSIGNED']:
                    return JsonResponse({'success': False, 'error': 'Only CREATED or ASSIGNED Work Orders can be deleted'}, status=400)
                from workorders.services import WorkOrderTransitionService
                WorkOrderTransitionService.restore_work_order_inventory(wo)
                WorkOrderTransitionService.cancel_work_order_reservations(wo)
                wo.delete()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    from django.utils import timezone
    from assets.models import Tool
    now = timezone.now()

    work_orders = WorkOrder.objects.filter(tenant_id=tenant_id).select_related('asset', 'assigned_to', 'parent_id', 'created_by', 'cost_breakdown').prefetch_related('checklists', 'follow_up_work_orders').order_by('-created_at')

    # Permission-based scope filtering (strictly permission-based, no role checks):
    # Users with 'work_order:reassign' or 'system:admin' (dispatchers/managers) can view all work orders in the tenant.
    # Users without 'work_order:reassign' (technicians/executors) can only view work orders assigned to them or created by them.
    can_view_all_wos = check_perm(request, ('work_order:reassign', 'system:admin'))
    if not can_view_all_wos:
        from django.db.models import Q
        work_orders = work_orders.filter(Q(assigned_to=request.user) | Q(created_by=request.user))

    total_wos = work_orders.count()
    in_progress = sum(1 for wo in work_orders if wo.status == 'IN_PROGRESS')
    overdue = sum(1 for wo in work_orders if wo.deadline and wo.deadline < now and wo.status not in ['COMPLETED', 'CANCELED', 'CANCELLED'])
    completed = sum(1 for wo in work_orders if wo.status == 'COMPLETED')

    wo_data = []
    wo_metadata = {}
    for wo in work_orders:
        checklists = list(wo.checklists.all().values('id', 'item_name', 'is_completed', 'input_type', 'expected_value', 'actual_value', 'is_mandatory', 'stage'))
        # Need to cast UUIDs to strings
        for c in checklists:
            c['id'] = str(c['id'])

        follow_ups = list(wo.follow_up_work_orders.all().values('id'))

        wo_data.append({
            'wo': wo,
            'checklists_json': json.dumps(checklists),
            'follow_ups_count': len(follow_ups)
        })

        cb = getattr(wo, 'cost_breakdown', None)
        wo_metadata[str(wo.id)] = {
            'checklists': checklists,
            'maintenance_action': getattr(wo, 'maintenance_action', 'GENERAL') or 'GENERAL',
            'vendor_cost': float(cb.vendor_cost) if cb and cb.vendor_cost is not None else 0.0,
            'material_cost': float(cb.material_cost) if cb and cb.material_cost is not None else 0.0,
            'labor_cost': float(cb.labor_cost) if cb and cb.labor_cost is not None else 0.0,
            'gross_cost': float(cb.gross_cost) if cb and cb.gross_cost is not None else 0.0,
            'net_cost': float(cb.net_cost) if cb and cb.net_cost is not None else (float(wo.actual_cost) if wo.actual_cost else 0.0),
            'warranty_covered_amount': float(cb.warranty_covered_amount) if cb and cb.warranty_covered_amount is not None else 0.0,
            'insurance_covered_amount': float(cb.insurance_covered_amount) if cb and cb.insurance_covered_amount is not None else 0.0,
            'is_cost_frozen': bool(cb and cb.is_cost_frozen),
            'is_capital_overhaul': bool(cb and cb.is_capital_overhaul) or bool(wo.is_capitalized),
            'required_skill': wo.required_skill or '',
            'min_skill_level': wo.min_skill_level if wo.min_skill_level is not None else '',
            'required_certification': wo.required_certification or '',
            'required_tools': wo.required_tools or [],
            'required_spare_parts': wo.required_spare_parts or [],
            'is_crew_task': bool(wo.is_crew_task),
            'depends_on_wo_id': str(wo.depends_on_wo_id) if wo.depends_on_wo_id else '',
            'zone_id': wo.zone_id or '',
            'floor_level': wo.floor_level or 1,
            'coords_x': wo.coords_x if wo.coords_x is not None else 0.0,
            'coords_y': wo.coords_y if wo.coords_y is not None else 0.0,
            'tool_pickup_location_id': str(wo.tool_pickup_location_id) if wo.tool_pickup_location_id else '',
            'tool_pickup_location_name': wo.tool_pickup_location.name if wo.tool_pickup_location else '',
            # Các trường của giai đoạn 11.8
            'severity_level': wo.severity_level or 'NORMAL_MAINTENANCE',
            'marginal_boundary_warning': bool(wo.marginal_boundary_warning),
            'decision_path_explanation': wo.decision_path_explanation or '',
            'override_reason': wo.override_reason or '',
            'is_on_hold': bool(wo.is_on_hold),
            'hold_reason': wo.hold_reason or '',
            'hold_accumulated_seconds': wo.hold_accumulated_seconds or 0,
        }

    prof = getattr(request.user, 'technician_profile', None)
    user_fp_id = str(prof.floorplan_id) if (prof and prof.floorplan_id) else None
    user_fp_name = prof.floorplan.name if (prof and prof.floorplan) else ''
    is_admin = request.user.is_superuser or request.user.roles.filter(permissions__id='system:admin').exists()
    user_is_restricted_floorplan = bool(user_fp_id) and not is_admin

    assets = Asset.objects.filter(tenant_id=tenant_id).select_related('location')
    if user_is_restricted_floorplan:
        from django.db.models import Q
        assets = assets.filter(Q(location__parent_id=user_fp_id) | Q(location_id=user_fp_id))

    assets_dict = {}
    for a in assets:
        fp_id = ''
        if a.location:
            fp_id = str(a.location.parent_id or (a.location.id if a.location.zone_type == 'FLOORPLAN' else ''))
        assets_dict[str(a.id)] = {
            'name': a.name,
            'zone_id': a.zone_id or '',
            'location_id': str(a.location_id) if a.location_id else '',
            'floorplan_id': fp_id,
            'floor_level': a.floor_level or 1,
            'coords_x': a.coords_x if a.coords_x is not None else 0.0,
            'coords_y': a.coords_y if a.coords_y is not None else 0.0,
        }

    # Strict RBAC: Technicians assignable must have permission 'work_order:execute'
    technicians = User.objects.filter(
        tenant_id=tenant_id,
        roles__permissions__id='work_order:execute'
    ).distinct().select_related('technician_profile')

    technicians_data = []
    for u in technicians:
        tp = getattr(u, 'technician_profile', None)
        f_name = u.get_full_name() if hasattr(u, 'get_full_name') and u.get_full_name() else u.username
        technicians_data.append({
            'id': str(u.id),
            'username': u.username,
            'full_name': f_name,
            'skill_level': tp.skill_level if tp else 1,
            'skills': tp.skills if (tp and tp.skills) else [],
            'certifications': tp.certifications if (tp and tp.certifications) else [],
            'availability_status': getattr(tp, 'availability_status', 'AVAILABLE') if tp else 'AVAILABLE',
            'is_on_duty': getattr(tp, 'is_on_duty', True) if tp else True,
        })

    from assets.models import Tool, SparePart
    from django.utils import timezone
    today = timezone.now().date()
    tools_qs = Tool.objects.filter(tenant_id=tenant_id, is_active=True).select_related('location').prefetch_related('instances')
    tools = []
    for t in tools_qs:
        instances = list(t.instances.all())
        is_expired = False
        if instances:
            has_valid = any(
                inst.inspection_status != 'EXPIRED' and
                (not inst.calibration_due_date or inst.calibration_due_date >= today)
                for inst in instances
            )
            is_expired = not has_valid

        tools.append({
            'id': str(t.id),
            'code': t.code,
            'name': t.name,
            'available_quantity': t.available_quantity,
            'is_disabled': (t.available_quantity <= 0) or is_expired,
            'is_expired': is_expired,
            'location_id': str(t.location_id) if t.location_id else '',
            'location__name': t.location.name if t.location else '',
            'location__code': t.location.code if t.location else '',
            'location__floor_level': t.location.floor_level if t.location else None
        })
    spare_parts = list(SparePart.objects.filter(tenant_id=tenant_id).values('id', 'name', 'part_number', 'quantity_in_stock', 'location_id', 'location__name', 'location__code', 'location__floor_level'))
    for sp in spare_parts:
        sp['id'] = str(sp['id'])
        sp['quantity_in_stock'] = float(sp['quantity_in_stock'])

    from users.models import WorkforceSkill, CertificationType
    skills = list(WorkforceSkill.objects.filter(tenant_id=tenant_id, is_active=True).values('code', 'name', 'category'))
    cert_types = list(CertificationType.objects.filter(tenant_id=tenant_id, is_active=True).values('code', 'name'))

    # Available Zones & Locations Master Data
    from assets.models import Location
    locations_list = list(Location.objects.filter(tenant_id=tenant_id, is_active=True).values('id', 'code', 'name', 'zone_type', 'floor_level', 'center_x', 'center_y', 'floorplan_image', 'parent_id', 'description'))
    loc_codes = [l['code'] for l in locations_list if l['code']]
    asset_zones = list(Asset.objects.filter(tenant_id=tenant_id).exclude(zone_id='').values_list('zone_id', flat=True).distinct())
    available_zones = sorted(list(set(loc_codes + asset_zones)))
    if not available_zones:
        available_zones = ['ZONE_MAIN', 'ZONE_PRESS', 'ZONE_CLEANROOM', 'ZONE_WAREHOUSE']

    floorplans_list = [l for l in locations_list if l['zone_type'] == 'FLOORPLAN']
    if user_is_restricted_floorplan:
        floorplans_list = [l for l in floorplans_list if str(l['id']) == user_fp_id]

    kpis = {
        'total': total_wos,
        'in_progress': in_progress,
        'overdue': overdue,
        'completed': completed
    }

    return render(request, 'work_orders.html', {
        'work_orders_data': wo_data,
        'assets': assets,
        'assets_json': json.dumps(assets_dict),
        'users': technicians,
        'technicians': technicians,
        'technicians_list': technicians,
        'technicians_json': json.dumps(technicians_data, default=str),
        'tools': tools,
        'spare_parts': spare_parts,
        'skills': skills,
        'cert_types': cert_types,
        'available_zones': available_zones,
        'locations_list': locations_list,
        'locations_json': json.dumps(locations_list, default=str),
        'floorplans_list': floorplans_list,
        'floorplans_json': json.dumps(floorplans_list, default=str),
        'wo_metadata_json': json.dumps(wo_metadata),
        'kpis': kpis,
        'user_floorplan_id': user_fp_id or '',
        'user_floorplan_name': user_fp_name or '',
        'user_is_restricted_floorplan': user_is_restricted_floorplan,
        'is_system_admin': is_admin,
        'current_user_id': str(request.user.id),
    })

# Xử lý nghiệp vụ vật tư tại kho.
# TRA CỨU | Kho vật tư trên web. Tìm RECEIPT để xem nhập kho, WorkOrderListView để xem xuất kho theo phiếu.
@login_required(login_url='portal_login')
@permission_required('inventory:read')
def portal_inventory(request):
    from decimal import Decimal
    from assets.models import SparePart
    import json
    from django.http import JsonResponse, HttpResponseForbidden

    tenant_id = request.user.tenant_id
    is_admin = request.user.is_superuser or request.user.roles.filter(permissions__id='system:admin').exists()


    if request.method == 'POST':
        if not (is_admin or request.user.roles.filter(permissions__id='inventory:create').exists()):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            from django.db import transaction
            with transaction.atomic():
                data = json.loads(request.body)
                qty = data.get('quantity_in_stock')
                cost = data.get('unit_cost')

                if qty is not None and float(qty) < 0:
                    return JsonResponse({'success': False, 'error': 'Số lượng tồn kho phải lớn hơn hoặc bằng 0.'}, status=400)
                if cost is not None and float(cost) < 0:
                    return JsonResponse({'success': False, 'error': 'Đơn giá phải lớn hơn hoặc bằng 0.'}, status=400)

                cost_raw = data.get('unit_cost')
                unit_cost_val = Decimal(str(cost_raw)) if cost_raw is not None and str(cost_raw).strip() != '' else None

                sp = SparePart.objects.create(
                    tenant_id=tenant_id,
                    name=data.get('name'),
                    part_number=data.get('part_number'),
                    description=data.get('description'),
                    location_id=data.get('location_id') or None,
                    quantity_in_stock=qty if qty is not None else 0,
                    unit_cost=unit_cost_val
                )
                if qty is not None and Decimal(str(qty)) > Decimal('0'):
                    from assets.models import StockTransaction
                    from django.utils import timezone
                    u_c = unit_cost_val if unit_cost_val is not None else Decimal('0.00')
                    q_dec = Decimal(str(qty))
                    StockTransaction.all_objects.create(
                        tenant_id=tenant_id,
                        spare_part=sp,
                        transaction_type='RECEIPT',
                        quantity=q_dec,
                        unit_price=u_c,
                        total_amount=(q_dec * u_c).quantize(Decimal('0.01')),
                        cost_center_snapshot='INITIAL_STOCK',
                        issue_date=timezone.now(),
                        is_variance_adjustment=False
                    )
            return JsonResponse({'success': True, 'id': str(sp.id)})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'PUT':
        if not (is_admin or request.user.roles.filter(permissions__id='inventory:update').exists()):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            from django.db import transaction
            data = json.loads(request.body)
            qty = data.get('quantity_in_stock')
            cost = data.get('unit_cost')

            if qty is not None and float(qty) < 0:
                return JsonResponse({'success': False, 'error': 'Số lượng tồn kho phải lớn hơn hoặc bằng 0.'}, status=400)
            if cost is not None and float(cost) < 0:
                return JsonResponse({'success': False, 'error': 'Đơn giá phải lớn hơn hoặc bằng 0.'}, status=400)

            with transaction.atomic():
                # Khóa dòng phụ tùng của đúng doanh nghiệp trong lúc cập nhật tồn kho.
                sp = SparePart.objects.select_for_update().get(id=data.get('id'), tenant_id=tenant_id)
                if 'name' in data and data['name']:
                    sp.name = data['name']
                if 'part_number' in data:
                    sp.part_number = data['part_number']
                if 'description' in data:
                    sp.description = data['description']
                if 'location_id' in data:
                    sp.location_id = data.get('location_id') or None

                if data.get('quantity_in_stock') is not None:
                    old_q = sp.quantity_in_stock or Decimal('0.00')
                    new_q = Decimal(str(data['quantity_in_stock']))
                    if new_q != old_q:
                        delta_q = new_q - old_q
                        sp.quantity_in_stock = new_q
                        from assets.models import StockTransaction
                        from django.utils import timezone
                        u_c = Decimal(str(cost)) if cost is not None and str(cost).strip() != '' else (sp.unit_cost or Decimal('0.00'))
                        StockTransaction.all_objects.create(
                            tenant_id=tenant_id,
                            spare_part=sp,
                            transaction_type='ADJUSTMENT',
                            quantity=abs(delta_q),
                            unit_price=u_c,
                            total_amount=abs(delta_q * u_c).quantize(Decimal('0.01')),
                            cost_center_snapshot='ADJUSTMENT_INCREASE' if delta_q > 0 else 'ADJUSTMENT_DECREASE',
                            issue_date=timezone.now(),
                            is_variance_adjustment=True
                        )

                if 'unit_cost' in data:
                    cost_raw = data.get('unit_cost')
                    sp.unit_cost = Decimal(str(cost_raw)) if cost_raw is not None and str(cost_raw).strip() != '' else None
                sp.save()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'DELETE':
        if not (is_admin or request.user.roles.filter(permissions__id='inventory:delete').exists()):
            return JsonResponse({'success': False, 'error': 'Permission denied'}, status=403)
        try:
            data = json.loads(request.body)
            sp = SparePart.objects.get(id=data.get('id'), tenant_id=tenant_id)
            sp.delete()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    from assets.models import Location
    locations = list(Location.objects.filter(tenant_id=tenant_id, is_active=True).order_by('name'))
    locations_data = [
        {
            'id': str(l.id),
            'code': l.code,
            'name': l.name,
            'zone_type': l.zone_type,
            'floor_level': l.floor_level,
            'parent_id': str(l.parent_id) if l.parent_id else '',
        }
        for l in locations
    ]
    floorplans_list = [l for l in locations_data if l['zone_type'] == 'FLOORPLAN']

    prof = getattr(request.user, 'technician_profile', None)
    user_fp_id = str(prof.floorplan_id) if (prof and prof.floorplan_id) else None
    user_is_restricted_floorplan = bool(user_fp_id) and not is_admin
    if user_is_restricted_floorplan:
        floorplans_list = [fp for fp in floorplans_list if str(fp['id']) == user_fp_id]

    spare_parts = SparePart.objects.filter(tenant_id=tenant_id).select_related('location').order_by('name')
    return render(request, 'inventory.html', {
        'spare_parts': spare_parts,
        'locations': locations,
        'locations_json': json.dumps(locations_data, default=str),
        'floorplans': floorplans_list,
        'floorplans_json': json.dumps(floorplans_list, default=str),
    })

# Quản lý kế hoạch bảo trì định kỳ.
# TRA CỨU | Trang kế hoạch bảo trì định kỳ. Tìm evaluate_triggers để xem điều kiện sinh phiếu.
@login_required(login_url='portal_login')
@permission_required('pm_plan:read')
def portal_pm_plans(request):
    from maintenance.models import PmPlan
    import json
    from django.http import JsonResponse
    from django.db import transaction

    tenant_id = request.user.tenant_id

    if request.method == 'POST':
        if not check_perm(request, 'pm_plan:create'):
            return JsonResponse({'success': False, 'error': 'Permission denied: pm_plan:create required'}, status=403)
        try:
            data = json.loads(request.body)
            with transaction.atomic():
                pm = PmPlan.objects.create(
                    tenant_id=tenant_id,
                    name=data.get('name'),
                    description=data.get('description'),
                    trigger_type=data.get('trigger_type', 'TIME'),
                    interval_value=data.get('interval_value') or None,
                    interval_unit=data.get('interval_unit') or None,
                    is_active=data.get('is_active', True),
                    is_floating_schedule=data.get('is_floating_schedule', False),
                    suppress_if_pending=data.get('suppress_if_pending', True),
                    lead_time_days=data.get('lead_time_days', 0),
                    estimated_duration_minutes=data.get('estimated_duration_minutes') or None,
                    maintenance_action=data.get('maintenance_action') or data.get('maintenanceAction') or 'GENERAL',
                    required_tools=data.get('required_tools', []) or [],
                    assignee_id=None
                )

                from maintenance.models import PmPlanChecklistItem, PmPlanMaterial, PmPlanAssignment
                from assets.models import SparePart

                # Auto-assign selected assets directly with PM Plan
                asset_ids = data.get('asset_ids', [])
                for aid in asset_ids:
                    if aid:
                        PmPlanAssignment.objects.get_or_create(
                            tenant_id=tenant_id,
                            pm_plan=pm,
                            asset_id=aid,
                            defaults={'status': 'ACTIVE'}
                        )

                if 'checklists' in data:
                    for pc in data['checklists']:
                        PmPlanChecklistItem.objects.create(
                            pm_plan=pm,
                            item_name=pc.get('item_name'),
                            input_type=pc.get('input_type', 'PASS_FAIL'),
                            expected_value=pc.get('expected_value') or None,
                            is_mandatory=pc.get('is_mandatory', False)
                        )

                if 'materials' in data:
                    for pm_mat in data['materials']:
                        sp = SparePart.objects.get(id=pm_mat.get('spare_part_id'), tenant_id=tenant_id)
                        PmPlanMaterial.objects.create(
                            pm_plan=pm,
                            spare_part=sp,
                            quantity=pm_mat.get('quantity')
                        )

            return JsonResponse({'success': True, 'id': str(pm.id)})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'PUT':
        if not check_perm(request, 'pm_plan:update'):
            return JsonResponse({'success': False, 'error': 'Permission denied: pm_plan:update required'}, status=403)
        try:
            data = json.loads(request.body)
            with transaction.atomic():
                pm = PmPlan.objects.get(id=data.get('id'), tenant_id=tenant_id)
                pm.name = data.get('name')
                pm.description = data.get('description')
                pm.trigger_type = data.get('trigger_type')
                pm.interval_value = data.get('interval_value') or None
                pm.interval_unit = data.get('interval_unit') or None
                pm.is_active = data.get('is_active', True)
                pm.is_floating_schedule = data.get('is_floating_schedule', False)
                pm.suppress_if_pending = data.get('suppress_if_pending', True)
                pm.lead_time_days = data.get('lead_time_days', 0)
                pm.estimated_duration_minutes = data.get('estimated_duration_minutes') or None
                if 'maintenance_action' in data or 'maintenanceAction' in data:
                    pm.maintenance_action = data.get('maintenance_action') or data.get('maintenanceAction') or pm.maintenance_action
                if 'required_tools' in data:
                    pm.required_tools = data.get('required_tools', []) or []
                pm.assignee_id = None
                pm.save()

                from maintenance.models import PmPlanChecklistItem, PmPlanMaterial, PmPlanAssignment
                from assets.models import SparePart

                # Sync asset assignments
                if 'asset_ids' in data:
                    new_asset_ids = set(str(aid) for aid in data.get('asset_ids', []) if aid)
                    pm.assignments.exclude(asset_id__in=new_asset_ids).delete()
                    for aid in new_asset_ids:
                        PmPlanAssignment.objects.get_or_create(
                            tenant_id=tenant_id,
                            pm_plan=pm,
                            asset_id=aid,
                            defaults={'status': 'ACTIVE'}
                        )

                if 'checklists' in data:
                    pm.checklists.all().delete()
                    for pc in data['checklists']:
                        PmPlanChecklistItem.objects.create(
                            pm_plan=pm,
                            item_name=pc.get('item_name'),
                            input_type=pc.get('input_type', 'PASS_FAIL'),
                            expected_value=pc.get('expected_value') or None,
                            is_mandatory=pc.get('is_mandatory', False)
                        )

                if 'materials' in data:
                    pm.materials.all().delete()
                    for pm_mat in data['materials']:
                        sp = SparePart.objects.get(id=pm_mat.get('spare_part_id'), tenant_id=tenant_id)
                        PmPlanMaterial.objects.create(
                            pm_plan=pm,
                            spare_part=sp,
                            quantity=pm_mat.get('quantity')
                        )

            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'DELETE':
        if not check_perm(request, 'pm_plan:delete'):
            return JsonResponse({'success': False, 'error': 'Permission denied: pm_plan:delete required'}, status=403)
        try:
            data = json.loads(request.body)
            pm = PmPlan.objects.get(id=data.get('id'), tenant_id=tenant_id)
            pm.delete()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    pm_plans = PmPlan.objects.filter(tenant_id=tenant_id)

    # Calculate KPIs
    from workorders.models import WorkOrder
    from django.utils import timezone
    total_plans = pm_plans.count()
    missed_pms = WorkOrder.objects.filter(
        tenant_id=tenant_id,
        source_reference__startswith="PM_",
        deadline__lt=timezone.now()
    ).exclude(status__in=['COMPLETED', 'CANCELLED']).count()

    total_pm_wos = WorkOrder.objects.filter(tenant_id=tenant_id, source_reference__startswith="PM_").count()
    completed_pm_wos = WorkOrder.objects.filter(tenant_id=tenant_id, source_reference__startswith="PM_", status='COMPLETED').count()

    compliance_rate = 100.0
    if total_pm_wos > 0:
        compliance_rate = (completed_pm_wos / total_pm_wos) * 100.0

    upcoming_pms_count = 0
    from maintenance.models import PmPlanAssignment
    from datetime import timedelta
    from dateutil.relativedelta import relativedelta
    now = timezone.now()
    next_week = now + timedelta(days=7)

    active_assignments = PmPlanAssignment.objects.filter(
        tenant_id=tenant_id,
        status='ACTIVE',
        pm_plan__trigger_type='TIME'
    ).select_related('pm_plan')

    for assignment in active_assignments:
        plan = assignment.pm_plan
        interval = plan.interval_value
        unit = plan.interval_unit
        if not interval or interval <= 0 or not unit:
            continue

        ref_date = assignment.last_triggered_at or assignment.created_at
        due_date = ref_date
        if unit == 'DAYS':
            due_date += relativedelta(days=int(interval))
        elif unit == 'WEEKS':
            due_date += relativedelta(weeks=int(interval))
        elif unit == 'MONTHS':
            due_date += relativedelta(months=int(interval))
        elif unit == 'YEARS':
            due_date += relativedelta(years=int(interval))

        if now <= due_date <= next_week:
            upcoming_pms_count += 1


    kpis = {
        'totalPlans': total_plans,
        'upcomingIn7Days': upcoming_pms_count,
        'missedPms': missed_pms,
        'complianceRate': round(compliance_rate, 1)
    }

    prof = getattr(request.user, 'technician_profile', None)
    user_fp_id = str(prof.floorplan_id) if (prof and prof.floorplan_id) else None
    user_fp_name = prof.floorplan.name if (prof and prof.floorplan) else ''
    is_admin = request.user.is_superuser or request.user.roles.filter(permissions__id='system:admin').exists()
    user_is_restricted_floorplan = bool(user_fp_id) and not is_admin

    from assets.models import Asset, SparePart, Location, Tool
    from django.db.models import Q
    from django.utils import timezone
    today = timezone.now().date()
    assets = Asset.objects.filter(tenant_id=tenant_id, is_active=True).select_related('location')
    floorplans_list = list(Location.objects.filter(tenant_id=tenant_id, zone_type='FLOORPLAN', is_active=True).values('id', 'name', 'code'))
    if user_is_restricted_floorplan:
        assets = assets.filter(Q(location__parent_id=user_fp_id) | Q(location_id=user_fp_id))
        floorplans_list = [fp for fp in floorplans_list if str(fp['id']) == user_fp_id]

    zones_list = list(Location.objects.filter(tenant_id=tenant_id, is_active=True).exclude(zone_type='FLOORPLAN').values('id', 'name', 'code', 'parent_id').order_by('name'))
    if user_is_restricted_floorplan:
        zones_list = [z for z in zones_list if str(z.get('parent_id') or '') == user_fp_id]

    pm_plans_data = []
    for pm in pm_plans.prefetch_related('checklists', 'materials', 'assignments__asset'):
        assigned_asset_ids = [str(a.asset_id) for a in pm.assignments.all()]
        assigned_assets_names = [a.asset.name for a in pm.assignments.all() if a.asset]
        pm_plans_data.append({
            'pm': pm,
            'assigned_asset_ids': assigned_asset_ids,
            'assigned_asset_ids_json': json.dumps(assigned_asset_ids),
            'assigned_assets_names': assigned_assets_names,
            'assigned_count': len(assigned_asset_ids),
            'required_tools_json': json.dumps(getattr(pm, 'required_tools', []) or []),
            'checklists_json': json.dumps([
                {
                    'id': str(c.id),
                    'item_name': c.item_name,
                    'input_type': c.input_type,
                    'expected_value': c.expected_value,
                    'is_mandatory': c.is_mandatory
                } for c in pm.checklists.all()
            ]),
            'materials_json': json.dumps([
                {
                    'id': str(m.id),
                    'spare_part_id': str(m.spare_part_id),
                    'quantity': float(m.quantity)
                } for m in pm.materials.all()
            ])
        })

    tools_qs = Tool.objects.filter(tenant_id=tenant_id, is_active=True).select_related('location').prefetch_related('instances')
    tools = []
    for t in tools_qs:
        instances = list(t.instances.all())
        is_expired = False
        if instances:
            has_valid = any(
                inst.inspection_status != 'EXPIRED' and
                (not inst.calibration_due_date or inst.calibration_due_date >= today)
                for inst in instances
            )
            is_expired = not has_valid

        tools.append({
            'id': str(t.id),
            'code': t.code,
            'name': t.name,
            'available_quantity': t.available_quantity,
            'is_disabled': (t.available_quantity <= 0) or is_expired,
            'is_expired': is_expired,
            'location_id': str(t.location_id) if t.location_id else '',
            'location__name': t.location.name if t.location else '',
            'location__code': t.location.code if t.location else '',
            'location__floor_level': t.location.floor_level if t.location else None
        })

    spare_parts = list(SparePart.objects.filter(tenant_id=tenant_id).values('id', 'name', 'part_number', 'quantity_in_stock', 'location_id', 'location__name', 'location__code', 'location__floor_level'))
    for sp in spare_parts:
        sp['id'] = str(sp['id'])
        sp['quantity_in_stock'] = float(sp['quantity_in_stock'])

    return render(request, 'pm_plans.html', {
        'pm_plans_data': pm_plans_data,
        'kpis': kpis,
        'assets': assets,
        'floorplans_list': floorplans_list,
        'zones_list': zones_list,
        'tools': tools,
        'spare_parts': spare_parts,
        'user_floorplan_id': user_fp_id or '',
        'user_floorplan_name': user_fp_name or '',
        'user_is_restricted_floorplan': user_is_restricted_floorplan,
    })

# Gắn kế hoạch với tài sản cần bảo trì.
@login_required(login_url='portal_login')
@permission_required('pm_plan:read')
def portal_pm_plan_assignments(request, plan_id=None, assignment_id=None):
    from maintenance.models import PmPlanAssignment, PmPlan
    from assets.models import Asset
    import json
    from django.http import JsonResponse

    tenant_id = request.user.tenant_id

    if request.method == 'GET' and plan_id:
        assignments = PmPlanAssignment.objects.filter(pm_plan_id=plan_id, tenant_id=tenant_id).select_related('asset')
        data = []
        for a in assignments:
            data.append({
                'id': str(a.id),
                'assetId': str(a.asset_id),
                'assetName': a.asset.name,
                'status': a.status
            })
        return JsonResponse({'success': True, 'data': data})

    elif request.method == 'POST' and plan_id:
        if not check_perm(request, ('pm_plan:create', 'pm_plan:update')):
            return JsonResponse({'success': False, 'error': 'Permission denied: pm_plan:create required'}, status=403)
        try:
            data = json.loads(request.body)
            asset_ids = data.get('asset_ids', [])
            pm = PmPlan.objects.get(id=plan_id, tenant_id=tenant_id)
            for aid in asset_ids:
                asset = Asset.objects.get(id=aid, tenant_id=tenant_id)
                PmPlanAssignment.objects.get_or_create(
                    pm_plan=pm,
                    asset=asset,
                    tenant_id=tenant_id,
                    defaults={'status': 'ACTIVE'}
                )
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'PATCH' and assignment_id:
        if not check_perm(request, 'pm_plan:update'):
            return JsonResponse({'success': False, 'error': 'Permission denied: pm_plan:update required'}, status=403)
        try:
            data = json.loads(request.body)
            assignment = PmPlanAssignment.objects.get(id=assignment_id, tenant_id=tenant_id)
            if 'status' in data:
                assignment.status = data['status']
                assignment.save()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    elif request.method == 'DELETE' and assignment_id:
        if not check_perm(request, 'pm_plan:delete'):
            return JsonResponse({'success': False, 'error': 'Permission denied: pm_plan:delete required'}, status=403)
        try:
            assignment = PmPlanAssignment.objects.get(id=assignment_id, tenant_id=tenant_id)
            assignment.delete()
            return JsonResponse({'success': True})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=400)

    return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)



# Tra cứu lịch sử thao tác.
# TRA CỨU | Tra cứu nhật ký thao tác trên web.
@login_required(login_url='portal_login')
@permission_required('audit_logs:read')
def portal_audit_logs(request):
    from core.models import AuditLog
    logs = AuditLog.objects.all().order_by('-timestamp')[:500]

    creates = sum(1 for log in logs if log.action_type == 'CREATE')
    updates = sum(1 for log in logs if log.action_type == 'UPDATE')
    deletes = sum(1 for log in logs if log.action_type == 'DELETE')

    return render(request, 'audit_logs.html', {
        'logs': logs,
        'creates': creates,
        'updates': updates,
        'deletes': deletes
    })

# Mở trang báo cáo theo phạm vi được phép.
@login_required(login_url='portal_login')
@permission_required('reports:read')
def portal_reports(request):
    from assets.models import AssetCategory, Location
    from django.utils import timezone
    tenant = getattr(request.user, 'tenant', None)
    categories = AssetCategory.objects.filter(tenant=tenant, is_active=True) if tenant else []
    locations = Location.objects.filter(tenant=tenant, is_active=True) if tenant else []

    today = timezone.now().date()
    first_day_of_month = today.replace(day=1)

    context = {
        'categories': categories,
        'locations': locations,
        'default_date_from': first_day_of_month.strftime('%Y-%m-%d'),
        'default_date_to': today.strftime('%Y-%m-%d'),
    }
    return render(request, 'reports.html', context)

# Hiển thị phần dự báo chi phí.
def portal_cost_forecasting(request):
    if not request.user.is_authenticated:
        return redirect('portal_login')
    from analytics.cost_forecasting_views import has_cost_forecasting_read_permission, has_cost_forecasting_write_permission
    if not has_cost_forecasting_read_permission(request.user):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Bạn không có quyền truy cập trang Dự báo Chi phí & Ngân sách Bảo trì.")
    from assets.models import Location
    from django.utils import timezone
    from algorithms.cost_forecasting import CostForecastingService
    tenant = getattr(request.user, 'tenant', None)
    locations = Location.objects.filter(tenant=tenant, is_active=True) if tenant else []
    readiness = CostForecastingService.check_readiness(tenant=tenant) if tenant else {}
    can_write = has_cost_forecasting_write_permission(request.user)

    today = timezone.now().date()
    quarter = (today.month - 1) // 3 + 1
    current_period = f"{today.year}-Q{quarter}"

    context = {
        'locations': locations,
        'current_period': current_period,
        'readiness': readiness,
        'ai_enabled': getattr(tenant, 'enable_ai_cost_forecasting', True) if tenant else False,
        'can_write': can_write,
        'theme_color': getattr(tenant, 'theme_color', 'cyan') if tenant else 'cyan',
    }
    return render(request, 'cost_forecasting.html', context)


# Chuyển tới phiếu được liên kết.
def portal_work_order_redirect(request, wo_id):
    return redirect(f"/portal/work-orders/?id={wo_id}")


# Chuyển tới hồ sơ tài sản.
def portal_asset_redirect(request, asset_id):
    return redirect(f"/portal/assets/?assetId={asset_id}")


# Xử lý thông báo trên cổng quản lý.
def portal_notifications(request):
    if not request.user.is_authenticated:
        return redirect('portal_login')
    return redirect('/portal/?open_notifications=1')


# Hiển thị trang từ chối truy cập.
def custom_403_view(request, exception=None):
    import re
    error_msg = str(exception) if exception else "Bạn không có quyền truy cập tài nguyên này."
    match = re.search(r'\((.*?)\s+required\)', error_msg)
    required_perm = match.group(1) if match else None

    perm_names = {
        'user:read': 'Xem danh sách người dùng',
        'user:create': 'Tạo người dùng mới',
        'role:read': 'Xem danh sách vai trò',
        'role:create': 'Tạo & phân quyền vai trò',
        'tenant:read': 'Cấu hình doanh nghiệp',
        'asset:read': 'Xem danh mục tài sản',
        'work_order:read': 'Xem phiếu công việc',
        'work_order:execute': 'Thực thi phiếu công việc',
        'pm_plan:read': 'Xem kế hoạch bảo trì PM',
        'inventory:read': 'Xem kho & phụ tùng',
        'audit_logs:read': 'Xem nhật ký kiểm toán',
        'reports:read': 'Xem báo cáo doanh nghiệp',
        'reports:export': 'Xuất báo cáo doanh nghiệp',
        'system:admin': 'Quản trị viên toàn hệ thống',
        'asset_category:read': 'Cấu hình phân loại tài sản',
        'workforce:read': 'Quản lý lực lượng & công cụ',
        'cost_forecast:read': 'Dự báo chi phí & ngân sách',
        'assistant:manage_knowledge': 'Quản trị Tri thức AI',
    }

    context = {
        'error_message': error_msg,
        'required_perm': required_perm,
        'required_perm_title': perm_names.get(required_perm, required_perm),
        'requested_path': request.path,
    }
    return render(request, '403.html', context, status=403)


# ==============================================================================
# WORKFORCE & TOOLS (MAINTENANCE RESOURCES MANAGEMENT)
# ==============================================================================

# Quản lý nhân lực và dụng cụ.
@login_required(login_url='portal_login')
def portal_workforce_tools(request):
    """
    Unified Hub for Maintenance Workforce Competency, Shifts, Specialized Tools & Calibration.
    Accessible with 'workforce:read', 'work_order:read', or 'user:read'.
    """
    if not check_perm(request, ['workforce:read', 'work_order:read', 'user:read']):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Bạn không có quyền truy cập trang Quản lý Lực lượng & Công cụ chuyên dụng (workforce:read required).")

    from users.models import (
        WorkforceSkill, CertificationType, ShiftTemplate,
        TechnicianSchedule, User
    )
    from assets.models import Tool, ToolInstance, ToolReservation
    from datetime import timedelta
    from django.utils import timezone

    tenant_id = request.session.get('tenant_id') or getattr(request.user, 'tenant_id', None)
    now = timezone.now()
    local_now = timezone.localtime(now)
    today = local_now.date()

    # Active Tab
    active_tab = request.GET.get('tab', 'skills')

    # Week & Month calculation for Roster Matrix
    import calendar
    roster_view = 'month' if request.GET.get('view') == 'month' else 'week'
    try:
        week_offset = int(request.GET.get('week_offset', 0))
    except (TypeError, ValueError):
        week_offset = 0
    base_monday = (today - timedelta(days=today.weekday())) + timedelta(weeks=week_offset)
    days_of_week = [base_monday + timedelta(days=i) for i in range(7)]

    month_param = (request.GET.get('month') or '').strip()
    try:
        m_parts = month_param.split('-')
        sel_year, sel_month = int(m_parts[0]), int(m_parts[1])
        if not (1 <= sel_month <= 12):
            raise ValueError()
    except Exception:
        sel_year, sel_month = today.year, today.month
    month_str = f"{sel_year:04d}-{sel_month:02d}"
    num_days_in_month = calendar.monthrange(sel_year, sel_month)[1]
    from datetime import date as dt_date
    month_days = [dt_date(sel_year, sel_month, dd) for dd in range(1, num_days_in_month + 1)]
    prev_y, prev_m = (sel_year - 1, 12) if sel_month == 1 else (sel_year, sel_month - 1)
    next_y, next_m = (sel_year + 1, 1) if sel_month == 12 else (sel_year, sel_month + 1)
    prev_month_str = f"{prev_y:04d}-{prev_m:02d}"
    next_month_str = f"{next_y:04d}-{next_m:02d}"
    month_display = f"Tháng {sel_month:02d}/{sel_year}"
    roster_days = month_days if roster_view == 'month' else days_of_week

    # 1. Skills & Certifications Data
    skills = list(WorkforceSkill.objects.filter(tenant_id=tenant_id).order_by('category', 'name'))
    cert_types = list(CertificationType.objects.filter(tenant_id=tenant_id).order_by('name'))

    # 2. Shift Templates & Weekly Roster
    shift_templates = list(ShiftTemplate.objects.filter(tenant_id=tenant_id).order_by('start_time'))
    active_shift_templates = [sh for sh in shift_templates if sh.is_active]
    tech_qs = User.all_objects.filter(
        tenant_id=tenant_id,
        status='ACTIVE',
        technician_profile__isnull=False
    ).distinct().select_related('technician_profile__floorplan').prefetch_related('roles__permissions').order_by('username')
    technicians = list(tech_qs)

    schedules_qs = TechnicianSchedule.objects.filter(
        tenant_id=tenant_id,
        work_date__in=roster_days
    ).select_related('shift_template', 'user')

    schedule_lookup = {}
    for sc in schedules_qs:
        schedule_lookup[(str(sc.user_id), sc.work_date.isoformat())] = sc

    # Query master locations for fallback resolution
    from assets.models import Location
    all_locs = list(Location.objects.filter(tenant_id=tenant_id, is_active=True).values('id', 'code', 'name', 'parent_id', 'zone_type'))

    FIELD_WORKFORCE_PERMS = {'work_order:execute', 'work_order:update', 'work_order:reassign', 'workforce:read'}

    roster_rows = []
    for tech in technicians:
        profile = getattr(tech, 'technician_profile', None)
        fp_id_str = ''
        fp_name_str = ''
        if profile:
            if profile.floorplan:
                fp_id_str = str(profile.floorplan_id)
                fp_name_str = profile.floorplan.name
            elif profile.zone_id:
                matched_z = next((l for l in all_locs if l['code'] == profile.zone_id or str(l['id']) == str(profile.zone_id)), None)
                if matched_z and matched_z.get('parent_id'):
                    fp_id_str = str(matched_z['parent_id'])
                    parent_fp = next((l for l in all_locs if str(l['id']) == fp_id_str), None)
                    if parent_fp:
                        fp_name_str = parent_fp['name']

        has_field_permission = any(is_field_workforce_role(r) for r in tech.roles.all())

        day_cells = []
        for d in roster_days:
            d_str = d.isoformat()
            sc = schedule_lookup.get((str(tech.id), d_str))
            day_cells.append({
                'date': d,
                'date_str': d_str,
                'is_today': (d == today),
                'schedule': sc,
                'status': sc.status if sc else 'UNASSIGNED',
                'duty_zone_id': getattr(sc, 'duty_zone_id', '') if sc else '',
                'shift_name': sc.shift_template.name if (sc and sc.shift_template) else ('Nghỉ ca' if (sc and sc.status == 'OFF') else ('Nghỉ phép' if (sc and sc.status == 'LEAVE') else 'Chưa xếp ca')),
                'shift_color': sc.shift_template.color_code if (sc and sc.shift_template) else ('#94a3b8' if (sc and sc.status in ['OFF', 'LEAVE']) else '#cbd5e1'),
                'is_overnight': sc.shift_template.is_overnight if (sc and sc.shift_template) else False,
            })
        roster_rows.append({
            'tech': tech,
            'profile': profile,
            'assigned_floorplan_id': fp_id_str,
            'assigned_floorplan_name': fp_name_str,
            'requires_duty_zone': has_field_permission,
            'days': day_cells
        })

    # 3. Specialized Tools & Calibration Instances
    tools = list(Tool.objects.filter(tenant_id=tenant_id).select_related('location').order_by('name'))
    tool_instances = list(
        ToolInstance.objects.filter(tenant_id=tenant_id)
        .select_related('tool')
        .order_by('tool__name', 'serial_number')
    )

    total_instances = len(tool_instances)
    passed_count = sum(1 for ti in tool_instances if ti.inspection_status == 'PASSED' and ti.status == 'AVAILABLE')
    expired_count = sum(1 for ti in tool_instances if ti.inspection_status == 'EXPIRED' or (ti.calibration_due_date and ti.calibration_due_date < today))
    due_soon_count = sum(1 for ti in tool_instances if ti.inspection_status == 'DUE_SOON' or (ti.calibration_due_date and 0 <= (ti.calibration_due_date - today).days <= 30 and ti.inspection_status != 'EXPIRED'))

    # 4. Tool Reservations
    all_reservations = list(
        ToolReservation.objects.filter(tenant_id=tenant_id)
        .select_related('tool', 'tool_instance', 'work_order')
        .order_by('-reserved_at')
    )
    active_reservations_count = sum(1 for r in all_reservations if r.status in ['RESERVED', 'IN_USE'])

    from django.core.paginator import Paginator
    tools_page_obj = Paginator(tool_instances, 10).get_page(request.GET.get('tools_page'))
    reservations_page_obj = Paginator(all_reservations, 10).get_page(request.GET.get('res_page'))

    # 5. Locations & Zones (Master Data for Spatial & Shift Duty)
    from assets.models import Location
    locations = list(Location.objects.filter(tenant_id=tenant_id, is_active=True).order_by('name'))
    locations_data = [
        {
            'id': str(l.id),
            'code': l.code,
            'name': l.name,
            'zone_type': l.zone_type,
            'zone_type_display': dict(Location.ZONE_TYPE_CHOICES).get(l.zone_type, l.zone_type),
            'floor_level': l.floor_level,
            'center_x': l.center_x,
            'center_y': l.center_y,
            'description': l.description or '',
            'parent_id': l.parent_id or '',
            'has_floorplan': bool(l.floorplan_image),
            'floorplan_image': l.floorplan_image or '',
        }
        for l in locations
    ]

    floorplans_list = [l for l in locations_data if l['zone_type'] == 'FLOORPLAN']

    # Permission flags
    can_manage_workforce = check_perm(request, ['user:update', 'tenant:update'])
    can_manage_tools = check_perm(request, ['work_order:update', 'inventory:update'])

    context = {
        'active_tab': active_tab,
        'skills': skills,
        'cert_types': cert_types,
        'shift_templates': shift_templates,
        'active_shift_templates': active_shift_templates,
        'roster_rows': roster_rows,
        'roster_view': roster_view,
        'roster_days': roster_days,
        'days_of_week': days_of_week,
        'base_monday': base_monday,
        'week_offset': week_offset,
        'month_str': month_str,
        'month_display': month_display,
        'prev_month': prev_month_str,
        'next_month': next_month_str,
        'today': today,
        'tools': tools,
        'tool_instances': tools_page_obj,
        'tools_page_obj': tools_page_obj,
        'reservations': reservations_page_obj,
        'reservations_page_obj': reservations_page_obj,
        'locations': locations,
        'locations_data': locations_data,
        'locations_json': json.dumps(locations_data, default=str),
        'floorplans': floorplans_list,
        'floorplans_json': json.dumps(floorplans_list, default=str),
        'stats': {
            'total_tools': len(tools),
            'total_instances': total_instances,
            'passed_count': passed_count,
            'expired_count': expired_count,
            'due_soon_count': due_soon_count,
            'active_reservations': active_reservations_count,
        },
        'can_manage_workforce': can_manage_workforce,
        'can_manage_tools': can_manage_tools,
    }
    return render(request, 'workforce_tools.html', context)


# Xử lý dữ liệu kỹ năng.
@login_required(login_url='portal_login')
def portal_workforce_skills_api(request):
    """API for Managing Skills (Create, Update, Toggle Active)"""
    from django.http import JsonResponse
    import json
    from users.models import WorkforceSkill

    tenant_id = request.session.get('tenant_id') or getattr(request.user, 'tenant_id', None)
    if not check_perm(request, ['user:update', 'tenant:update']):
        return JsonResponse({'success': False, 'error': 'Bạn không có quyền cập nhật danh mục kỹ năng (Yêu cầu: user:update hoặc tenant:update)'}, status=403)

    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            code = (data.get('code') or '').strip().upper()
            name = (data.get('name') or '').strip()
            category = (data.get('category') or 'GENERAL').strip()
            description = (data.get('description') or '').strip()
            is_active = bool(data.get('is_active', True))
            skill_id = data.get('id')

            if not code or not name:
                return JsonResponse({'success': False, 'error': 'Mã và Tên kỹ năng không được để trống.'}, status=400)

            if skill_id:
                skill = WorkforceSkill.objects.filter(id=skill_id, tenant_id=tenant_id).first()
                if not skill:
                    return JsonResponse({'success': False, 'error': 'Kỹ năng không tồn tại.'}, status=404)
                skill.code = code
                skill.name = name
                skill.category = category
                skill.description = description
                skill.is_active = is_active
                skill.save()
            else:
                if WorkforceSkill.objects.filter(code=code, tenant_id=tenant_id).exists():
                    return JsonResponse({'success': False, 'error': f"Mã kỹ năng '{code}' đã tồn tại trong tổ chức."}, status=400)
                skill = WorkforceSkill.objects.create(
                    tenant_id=tenant_id,
                    code=code,
                    name=name,
                    category=category,
                    description=description,
                    is_active=is_active
                )

            return JsonResponse({'success': True, 'id': str(skill.id), 'code': skill.code, 'name': skill.name})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=500)

    elif request.method == 'DELETE':
        try:
            skill_id = request.GET.get('id')
            skill = WorkforceSkill.objects.filter(id=skill_id, tenant_id=tenant_id).first()
            if skill:
                skill.delete()
                return JsonResponse({'success': True})
            return JsonResponse({'success': False, 'error': 'Kỹ năng không tồn tại.'}, status=404)
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=500)

    return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)




# Quản lý loại chứng chỉ.
@login_required(login_url='portal_login')
def portal_cert_types_api(request):
    """API for Managing Certification Types"""
    from django.http import JsonResponse
    import json
    from users.models import CertificationType

    tenant_id = request.session.get('tenant_id') or getattr(request.user, 'tenant_id', None)
    if not check_perm(request, ['user:update', 'tenant:update']):
        return JsonResponse({'success': False, 'error': 'Bạn không có quyền cập nhật danh mục chứng chỉ.'}, status=403)

    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            code = (data.get('code') or '').strip().upper()
            name = (data.get('name') or '').strip()
            issuing_body = (data.get('issuing_body') or '').strip()
            validity_months = int(data.get('validity_months') or 12)
            description = (data.get('description') or '').strip()
            is_active = bool(data.get('is_active', True))
            cert_id = data.get('id')

            if not code or not name:
                return JsonResponse({'success': False, 'error': 'Mã và Tên chứng chỉ không được để trống.'}, status=400)

            if cert_id:
                cert = CertificationType.objects.filter(id=cert_id, tenant_id=tenant_id).first()
                if not cert:
                    return JsonResponse({'success': False, 'error': 'Loại chứng chỉ không tồn tại.'}, status=404)
                cert.code = code
                cert.name = name
                cert.issuing_body = issuing_body
                cert.validity_months = validity_months
                cert.description = description
                cert.is_active = is_active
                cert.save()
            else:
                if CertificationType.objects.filter(code=code, tenant_id=tenant_id).exists():
                    return JsonResponse({'success': False, 'error': f"Mã chứng chỉ '{code}' đã tồn tại."}, status=400)
                cert = CertificationType.objects.create(
                    tenant_id=tenant_id,
                    code=code,
                    name=name,
                    issuing_body=issuing_body,
                    validity_months=validity_months,
                    description=description,
                    is_active=is_active
                )
            return JsonResponse({'success': True, 'id': str(cert.id), 'code': cert.code, 'name': cert.name})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=500)

    return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)




# Quản lý mẫu ca trực.
@login_required(login_url='portal_login')
def portal_shift_templates_api(request):
    """API for Managing Shift Templates"""
    from django.http import JsonResponse
    import json
    from users.models import ShiftTemplate

    tenant_id = request.session.get('tenant_id') or getattr(request.user, 'tenant_id', None)
    if not check_perm(request, ['tenant:update', 'user:update']):
        return JsonResponse({'success': False, 'error': 'Bạn không có quyền cấu hình mẫu ca trực.'}, status=403)

    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            code = (data.get('code') or '').strip().upper()
            name = (data.get('name') or '').strip()
            start_time = data.get('start_time')
            end_time = data.get('end_time')
            is_overnight = bool(data.get('is_overnight', False))
            color_code = (data.get('color_code') or '#3b82f6').strip()
            shift_id = data.get('id')

            if not code or not name or not start_time or not end_time:
                return JsonResponse({'success': False, 'error': 'Vui lòng điền đủ Mã, Tên, Giờ bắt đầu và Giờ kết thúc.'}, status=400)

            if shift_id:
                sh = ShiftTemplate.objects.filter(id=shift_id, tenant_id=tenant_id).first()
                if not sh:
                    return JsonResponse({'success': False, 'error': 'Mẫu ca trực không tồn tại.'}, status=404)
                sh.code = code
                sh.name = name
                sh.start_time = start_time
                sh.end_time = end_time
                sh.is_overnight = is_overnight
                sh.color_code = color_code
                sh.save()
            else:
                if ShiftTemplate.objects.filter(code=code, tenant_id=tenant_id).exists():
                    return JsonResponse({'success': False, 'error': f"Mã ca trực '{code}' đã tồn tại."}, status=400)
                sh = ShiftTemplate.objects.create(
                    tenant_id=tenant_id,
                    code=code,
                    name=name,
                    start_time=start_time,
                    end_time=end_time,
                    is_overnight=is_overnight,
                    color_code=color_code,
                    is_active=True
                )
            return JsonResponse({'success': True, 'id': str(sh.id), 'name': sh.name})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=500)

    return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)




# Xử lý lịch làm việc.
@login_required(login_url='portal_login')
def portal_schedules_api(request):
    """API for Updating Technician Schedules on Specific Dates"""
    from django.http import JsonResponse
    import json
    from users.models import TechnicianSchedule, ShiftTemplate, User
    from datetime import datetime

    tenant_id = request.session.get('tenant_id') or getattr(request.user, 'tenant_id', None)
    if not check_perm(request, 'user:update'):
        return JsonResponse({'success': False, 'error': 'Bạn không có quyền xếp lịch trực cho kỹ thuật viên (Yêu cầu: user:update)'}, status=403)

    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            user_id = data.get('user_id')
            work_date_str = data.get('work_date')
            shift_template_id = data.get('shift_template_id')
            status = data.get('status', 'ON_DUTY')
            notes = data.get('notes', '')

            if not user_id or not work_date_str:
                return JsonResponse({'success': False, 'error': 'Thiếu user_id hoặc work_date.'}, status=400)

            user = User.all_objects.filter(id=user_id, tenant_id=tenant_id).first()
            if not user:
                return JsonResponse({'success': False, 'error': 'Kỹ thuật viên không tồn tại.'}, status=404)

            work_date = datetime.strptime(work_date_str, '%Y-%m-%d').date()
            shift_template = None
            if status == 'ON_DUTY':
                if not shift_template_id:
                    return JsonResponse({'success': False, 'error': 'Vui lòng chọn ca trực cho trạng thái ON_DUTY.'}, status=400)
                shift_template = ShiftTemplate.objects.filter(id=shift_template_id, tenant_id=tenant_id, is_active=True).first()
                if not shift_template:
                    return JsonResponse({'success': False, 'error': 'Mẫu ca trực không tồn tại hoặc đã bị vô hiệu hóa.'}, status=400)

            duty_zone_id = (data.get('duty_zone_id') or '').strip()

            # Validation for field workforce roles:
            # Check if user has permissions requiring mandatory duty zone within their assigned floorplan
            has_field_permission = any(is_field_workforce_role(r) for r in user.roles.all())

            if status == 'ON_DUTY' and has_field_permission:
                prof = getattr(user, 'technician_profile', None)
                if not duty_zone_id:
                    tech_display = user.get_full_name() or user.username
                    return JsonResponse({
                        'success': False,
                        'error': f'Kỹ thuật viên {tech_display} bắt buộc phải được chỉ định Khu vực trực (Duty Zone) trong ca làm việc.'
                    }, status=400)

                # Validate duty_zone_id belongs to user's assigned floorplan
                user_fp_id = str(prof.floorplan_id) if (prof and prof.floorplan_id) else None
                if not user_fp_id and prof and prof.zone_id:
                    from assets.models import Location
                    prev_loc = Location.objects.filter(tenant_id=tenant_id, code=prof.zone_id).first()
                    if prev_loc and prev_loc.parent_id:
                        user_fp_id = str(prev_loc.parent_id)

                if user_fp_id:
                    from assets.models import Location
                    zone_loc = Location.objects.filter(tenant_id=tenant_id, code=duty_zone_id).first()
                    if zone_loc and zone_loc.parent_id and str(zone_loc.parent_id) != user_fp_id and zone_loc.zone_type != 'GENERAL':
                        assigned_fp = Location.objects.filter(tenant_id=tenant_id, id=user_fp_id).first()
                        fp_name = assigned_fp.name if assigned_fp else 'mặt bằng đã gán'
                        return JsonResponse({
                            'success': False,
                            'error': f'Khu vực [{zone_loc.name}] không thuộc {fp_name} đã được gán cho nhân viên này.'
                        }, status=400)

            sched, created = TechnicianSchedule.objects.update_or_create(
                tenant_id=tenant_id,
                user=user,
                work_date=work_date,
                defaults={
                    'shift_template': shift_template,
                    'status': status,
                    'duty_zone_id': duty_zone_id,
                    'notes': notes
                }
            )

            # If today (local timezone), sync with technician profile without clobbering active IN_PROGRESS BUSY state
            from django.utils import timezone
            from datetime import timedelta
            from workorders.models import WorkOrder
            now = timezone.now()
            local_now = timezone.localtime(now)
            if work_date == local_now.date():
                profile = getattr(user, 'technician_profile', None)
                if profile:
                    has_in_progress = WorkOrder.objects.filter(
                        tenant_id=tenant_id,
                        assigned_to=user,
                        status='IN_PROGRESS'
                    ).exists()
                    if status == 'OFF':
                        profile.is_on_duty = False
                        profile.availability_status = 'BUSY' if has_in_progress else 'AVAILABLE'
                    elif status == 'LEAVE':
                        profile.is_on_duty = False
                        profile.availability_status = 'ON_LEAVE'
                    elif status == 'ON_DUTY' and shift_template:
                        profile.is_on_duty = True
                        profile.availability_status = 'BUSY' if has_in_progress else 'AVAILABLE'
                        start_t = shift_template.start_time
                        end_t = shift_template.end_time
                        start_dt = local_now.replace(hour=start_t.hour, minute=start_t.minute, second=start_t.second, microsecond=0)
                        end_dt = local_now.replace(hour=end_t.hour, minute=end_t.minute, second=end_t.second, microsecond=0)
                        if shift_template.is_overnight or end_dt <= start_dt:
                            end_dt += timedelta(days=1)
                        profile.shift_start_time = start_dt
                        profile.shift_end_time = end_dt
                        if duty_zone_id:
                            profile.zone_id = duty_zone_id
                    profile.save()

            # Trigger real-time & mobile push notification for the technician
            try:
                from notifications.services import notify_technician_shift_assigned
                notify_technician_shift_assigned(sched, actor=request.user, is_update=not created)
            except Exception as notif_ex:
                import logging
                logging.getLogger(__name__).error(f"Failed to dispatch schedule notification: {notif_ex}")

            return JsonResponse({
                'success': True,
                'schedule_id': str(sched.id),
                'status': sched.status,
                'duty_zone_id': sched.duty_zone_id,
                'shift_name': shift_template.name if shift_template else sched.status
            })
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=500)

    return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

# Tính trước các thay đổi khi xếp ca hàng loạt.
# TRA CỨU | Xếp lịch trực hàng loạt. Tính phương án dùng cho cả xem trước và lưu lịch.
def _compute_batch_schedule_plan(tenant_id, data):
    """
    Shared validator and planner for Batch Technician Shift Scheduling (Preview & Atomic Save).
    Supports Mode A (REPEAT_SHIFT across selected weekdays) and Mode B (WEEKLY_PATTERN Mon-Sun).
    Validates active ShiftTemplates, floorplan/duty-zone rules, existing OFF/LEAVE/ON_DUTY
    conflicts, and overnight shift carry-over overlaps (< 4h rest or overlapping intervals).
    """
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from users.models import User, ShiftTemplate, TechnicianSchedule
    from assets.models import Location

    user_id = data.get('user_id')
    start_date_str = data.get('start_date')
    end_date_str = data.get('end_date')
    mode = (data.get('mode') or 'REPEAT_SHIFT').upper()
    conflict_policy = (data.get('conflict_policy') or 'SKIP_EXISTING').upper()
    confirmed_dates = set(str(x) for x in (data.get('confirmed_overwrite_dates') or []))
    confirm_overwrite_all = bool(data.get('confirm_overwrite_all', False))

    if not user_id or not start_date_str or not end_date_str:
        return None, 'Vui lòng chọn kỹ thuật viên, ngày bắt đầu và ngày kết thúc.', 400

    if conflict_policy not in ('SKIP_EXISTING', 'OVERWRITE_CONFIRMED'):
        return None, f'Chính sách xử lý xung đột không hợp lệ: {conflict_policy}.', 400

    try:
        start_date = datetime.strptime(str(start_date_str)[:10], '%Y-%m-%d').date()
        end_date = datetime.strptime(str(end_date_str)[:10], '%Y-%m-%d').date()
    except ValueError:
        return None, 'Định dạng ngày không hợp lệ (yêu cầu YYYY-MM-DD).', 400

    if start_date > end_date:
        return None, 'Ngày bắt đầu phải nhỏ hơn hoặc bằng ngày kết thúc.', 400

    total_days = (end_date - start_date).days + 1
    if total_days > 62:
        return None, 'Phạm vi xếp lịch hàng loạt tối đa 62 ngày mỗi lần để đảm bảo độ chính xác.', 400

    user = (
        User.all_objects.filter(id=user_id, tenant_id=tenant_id)
        .select_related('technician_profile__floorplan')
        .prefetch_related('roles__permissions')
        .first()
    )
    if not user:
        return None, 'Kỹ thuật viên không tồn tại hoặc không thuộc tổ chức hiện tại.', 404
    if getattr(user, 'status', 'ACTIVE') != 'ACTIVE':
        return None, f'Tài khoản kỹ thuật viên hiện không hoạt động ({user.status}).', 400

    prof = getattr(user, 'technician_profile', None)
    if not prof:
        return None, 'Nhân viên được chọn chưa có hồ sơ kỹ thuật viên.', 400

    has_field_permission = any(is_field_workforce_role(r) for r in user.roles.all())

    # Resolve technician assigned floorplan
    all_locs = {
        loc.code: loc
        for loc in Location.objects.filter(tenant_id=tenant_id, is_active=True)
        if loc.code
    }
    user_fp_id = str(prof.floorplan_id) if prof.floorplan_id else None
    if not user_fp_id and prof.zone_id and prof.zone_id in all_locs:
        z_obj = all_locs[prof.zone_id]
        if z_obj.parent_id:
            user_fp_id = str(z_obj.parent_id)
    assigned_fp_name = ''
    if user_fp_id:
        fp_obj = Location.objects.filter(tenant_id=tenant_id, id=user_fp_id).first()
        assigned_fp_name = fp_obj.name if fp_obj else 'mặt bằng đã gán'

    # Load all tenant shift templates once
    templates_by_id = {
        str(st.id): st for st in ShiftTemplate.objects.filter(tenant_id=tenant_id)
    }

    # Parse day specifications by weekday (0=Mon..6=Sun)
    day_spec_by_weekday = {}
    if mode == 'REPEAT_SHIFT':
        weekdays_raw = data.get('weekdays')
        if not weekdays_raw or not isinstance(weekdays_raw, list):
            return None, 'Vui lòng chọn ít nhất 1 thứ trong tuần (Thứ 2 – Chủ nhật).', 400
        try:
            selected_weekdays = {int(w) for w in weekdays_raw if 0 <= int(w) <= 6}
        except (TypeError, ValueError):
            return None, 'Danh sách thứ trong tuần không hợp lệ (0..6).', 400
        if not selected_weekdays:
            return None, 'Vui lòng chọn ít nhất 1 thứ trong tuần hợp lệ.', 400

        st_status = (data.get('status') or 'ON_DUTY').upper()
        if st_status not in ('ON_DUTY', 'OFF', 'LEAVE'):
            return None, f'Trạng thái lịch trực không hợp lệ: {st_status}.', 400
        tmpl_id = str(data.get('shift_template_id') or '').strip()
        zone_id = (data.get('duty_zone_id') or '').strip()
        notes = (data.get('notes') or '').strip()
        for wd in selected_weekdays:
            day_spec_by_weekday[wd] = {
                'status': st_status,
                'shift_template_id': tmpl_id if st_status == 'ON_DUTY' else None,
                'duty_zone_id': zone_id if st_status == 'ON_DUTY' else '',
                'notes': notes,
            }
    elif mode == 'WEEKLY_PATTERN':
        pattern = data.get('weekly_pattern')
        if not pattern or not isinstance(pattern, dict):
            return None, 'Thiếu dữ liệu mẫu tuần (weekly_pattern).', 400
        for wd_key, cfg in pattern.items():
            try:
                wd = int(wd_key)
            except (TypeError, ValueError):
                return None, f'Mã thứ trong tuần không hợp lệ: {wd_key}.', 400
            if not (0 <= wd <= 6):
                return None, f'Mã thứ trong tuần ngoài phạm vi 0..6: {wd}.', 400
            if not isinstance(cfg, dict) or not cfg.get('enabled', True):
                continue
            st_status = (cfg.get('status') or 'ON_DUTY').upper()
            if st_status not in ('ON_DUTY', 'OFF', 'LEAVE'):
                return None, f'Trạng thái không hợp lệ ở thứ {wd}: {st_status}.', 400
            tmpl_id = str(cfg.get('shift_template_id') or '').strip()
            zone_id = (cfg.get('duty_zone_id') or '').strip()
            notes = (cfg.get('notes') or data.get('notes') or '').strip()
            day_spec_by_weekday[wd] = {
                'status': st_status,
                'shift_template_id': tmpl_id if st_status == 'ON_DUTY' else None,
                'duty_zone_id': zone_id if st_status == 'ON_DUTY' else '',
                'notes': notes,
            }
        if not day_spec_by_weekday:
            return None, 'Mẫu tuần chưa kích hoạt ngày làm việc/nghỉ nào.', 400
    else:
        return None, f'Chế độ xếp lịch không hợp lệ: {mode}.', 400

    # Query existing schedules across [start_date - 1 day, end_date + 1 day] to check both conflicts & overnight carry-over
    ext_start = start_date - timedelta(days=1)
    ext_end = end_date + timedelta(days=1)
    existing_by_date = {
        sc.work_date: sc
        for sc in TechnicianSchedule.objects.filter(
            tenant_id=tenant_id,
            user=user,
            work_date__range=(ext_start, ext_end)
        ).select_related('shift_template')
    }

    WEEKDAY_LABELS = ['Thứ 2', 'Thứ 3', 'Thứ 4', 'Thứ 5', 'Thứ 6', 'Thứ 7', 'Chủ nhật']
    VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")

    # Tính mốc bắt đầu và kết thúc ca.
    def _shift_interval(d, tmpl):
        if not tmpl:
            return None, None
        s_t = tmpl.start_time
        e_t = tmpl.end_time
        s_dt = datetime(d.year, d.month, d.day, s_t.hour, s_t.minute, s_t.second, tzinfo=VN_TZ)
        e_dt = datetime(d.year, d.month, d.day, e_t.hour, e_t.minute, e_t.second, tzinfo=VN_TZ)
        if tmpl.is_overnight or e_dt <= s_dt:
            e_dt += timedelta(days=1)
        return s_dt, e_dt

    rows = []
    blocking_errors = []
    warnings = []
    matched_count = 0

    # Effective schedule state per date inside [ext_start, ext_end] for overnight overlap analysis
    effective_by_date = {}
    for b_d in (ext_start, ext_end):
        ex = existing_by_date.get(b_d)
        if ex:
            effective_by_date[b_d] = (ex.status, ex.shift_template)

    for offset in range(total_days):
        cur_d = start_date + timedelta(days=offset)
        d_str = cur_d.isoformat()
        wd = cur_d.weekday()
        spec = day_spec_by_weekday.get(wd)
        ex = existing_by_date.get(cur_d)

        existing_summary = None
        if ex:
            ex_label = ex.shift_template.name if (ex.status == 'ON_DUTY' and ex.shift_template) else ('Nghỉ ca' if ex.status == 'OFF' else ('Nghỉ phép' if ex.status == 'LEAVE' else ex.status))
            existing_summary = {
                'status': ex.status,
                'shift_template_id': str(ex.shift_template_id) if ex.shift_template_id else None,
                'shift_name': ex_label,
                'duty_zone_id': ex.duty_zone_id or '',
            }

        if not spec:
            if ex:
                effective_by_date[cur_d] = (ex.status, ex.shift_template)
            rows.append({
                'work_date': d_str,
                'date_display': cur_d.strftime('%d/%m/%Y'),
                'weekday': wd,
                'weekday_label': WEEKDAY_LABELS[wd],
                'action': 'NOT_SELECTED',
                'conflict_type': None,
                'valid': True,
                'messages': [],
                'existing': existing_summary,
                'proposed': None,
            })
            continue

        matched_count += 1
        row_errors = []
        row_warnings = []
        target_status = spec['status']
        target_tmpl = None
        target_zone = spec['duty_zone_id']

        if target_status == 'ON_DUTY':
            if not spec['shift_template_id']:
                row_errors.append('Thiếu mẫu ca trực cho trạng thái Đi ca (ON_DUTY).')
            else:
                target_tmpl = templates_by_id.get(spec['shift_template_id'])
                if not target_tmpl or not target_tmpl.is_active:
                    row_errors.append('Mẫu ca trực không tồn tại hoặc đã bị vô hiệu hóa.')

            if has_field_permission and not target_zone:
                row_errors.append('KTV hiện trường bắt buộc chọn Khu vực trực (Duty Zone).')
            elif target_zone:
                z_loc = all_locs.get(target_zone)
                if not z_loc:
                    row_errors.append(f'Khu vực trực [{target_zone}] không tồn tại hoặc đã ngừng hoạt động.')
                elif user_fp_id and z_loc.parent_id and str(z_loc.parent_id) != user_fp_id and z_loc.zone_type != 'GENERAL':
                    row_errors.append(f'Khu vực [{z_loc.name}] không thuộc {assigned_fp_name}.')

        # Conflict & Policy resolution
        conflict_type = None
        will_apply = True
        action = 'CREATE'

        if ex:
            if ex.status == 'LEAVE':
                conflict_type = 'EXISTING_LEAVE'
                row_warnings.append('Đã có lịch Nghỉ phép (LEAVE).')
            elif ex.status == 'OFF':
                conflict_type = 'EXISTING_OFF'
                row_warnings.append('Đã có lịch Nghỉ ca (OFF).')
            else:
                ex_s_name = ex.shift_template.name if ex.shift_template else 'ON_DUTY'
                conflict_type = 'EXISTING_ON_DUTY'
                row_warnings.append(f'Đã có ca {ex_s_name}' + (f' ({ex.duty_zone_id})' if ex.duty_zone_id else '') + '.')

            if conflict_policy == 'SKIP_EXISTING':
                action = 'SKIP_CONFLICT'
                will_apply = False
                effective_by_date[cur_d] = (ex.status, ex.shift_template)
            else:
                if confirm_overwrite_all or (d_str in confirmed_dates):
                    action = 'UPDATE'
                    will_apply = True
                    effective_by_date[cur_d] = (target_status, target_tmpl)
                else:
                    action = 'CONFLICT_NEEDS_CONFIRM'
                    will_apply = False
                    effective_by_date[cur_d] = (ex.status, ex.shift_template)
        else:
            effective_by_date[cur_d] = (target_status, target_tmpl)

        if row_errors:
            blocking_errors.append(f"{cur_d.strftime('%d/%m')}: " + '; '.join(row_errors))

        rows.append({
            'work_date': d_str,
            'date_display': cur_d.strftime('%d/%m/%Y'),
            'weekday': wd,
            'weekday_label': WEEKDAY_LABELS[wd],
            'action': action,
            'will_apply': will_apply and len(row_errors) == 0,
            'conflict_type': conflict_type,
            'valid': len(row_errors) == 0,
            'messages': row_errors + row_warnings,
            'errors': row_errors,
            'warnings': row_warnings,
            'existing': existing_summary,
            'proposed': {
                'status': target_status,
                'shift_template_id': str(target_tmpl.id) if target_tmpl else None,
                'shift_name': target_tmpl.name if target_tmpl else ('Nghỉ ca' if target_status == 'OFF' else 'Nghỉ phép'),
                'shift_time': f"{target_tmpl.start_time.strftime('%H:%M')}-{target_tmpl.end_time.strftime('%H:%M')}" if target_tmpl else '',
                'is_overnight': bool(target_tmpl.is_overnight) if target_tmpl else False,
                'duty_zone_id': target_zone,
                'notes': spec['notes'],
            }
        })

    if matched_count == 0:
        return None, 'Không có ngày nào trong khoảng thời gian đã chọn khớp với các thứ đã chọn.', 400

    # Check consecutive overnight overlaps / insufficient inter-shift rest across effective timeline
    row_by_date = {r['work_date']: r for r in rows}
    all_check_dates = sorted(effective_by_date.keys())
    for i in range(len(all_check_dates) - 1):
        d1 = all_check_dates[i]
        d2 = all_check_dates[i + 1]
        if (d2 - d1).days != 1:
            continue
        st1, tmpl1 = effective_by_date[d1]
        st2, tmpl2 = effective_by_date[d2]
        if st1 != 'ON_DUTY' or st2 != 'ON_DUTY' or not tmpl1 or not tmpl2:
            continue
        _, end1 = _shift_interval(d1, tmpl1)
        start2, _ = _shift_interval(d2, tmpl2)
        if end1 and start2:
            gap_hours = (start2 - end1).total_seconds() / 3600.0
            if gap_hours < 4.0:
                msg = (
                    f"Xung đột ca qua đêm: {tmpl1.name} ({d1.strftime('%d/%m')}) kết thúc {end1.strftime('%H:%M')} "
                    f"trùng/sát giờ {tmpl2.name} ({d2.strftime('%d/%m')}) bắt đầu {start2.strftime('%H:%M')} (nghỉ {max(0.0, gap_hours):.1f}h < 4h)."
                )
                blocking_errors.append(msg)
                for target_d in (d2.isoformat(), d1.isoformat()):
                    if target_d in row_by_date and row_by_date[target_d].get('will_apply'):
                        row_by_date[target_d]['valid'] = False
                        row_by_date[target_d]['will_apply'] = False
                        row_by_date[target_d]['errors'].append(msg)
                        row_by_date[target_d]['messages'].append(msg)
            elif gap_hours < 8.0:
                w_msg = f"Cảnh báo nghỉ ngắn ({gap_hours:.1f}h < 8h) giữa {tmpl1.name} ({d1.strftime('%d/%m')}) và {tmpl2.name} ({d2.strftime('%d/%m')})."
                warnings.append(w_msg)
                d2_str = d2.isoformat()
                if d2_str in row_by_date:
                    row_by_date[d2_str]['warnings'].append(w_msg)
                    row_by_date[d2_str]['messages'].append(w_msg)

    create_count = sum(1 for r in rows if r['action'] == 'CREATE' and r['valid'])
    update_count = sum(1 for r in rows if r['action'] == 'UPDATE' and r['valid'])
    skip_count = sum(1 for r in rows if r['action'] in ('SKIP_CONFLICT', 'CONFLICT_NEEDS_CONFIRM'))
    invalid_count = sum(1 for r in rows if not r['valid'])

    can_save = (len(blocking_errors) == 0) and (create_count + update_count > 0)

    return {
        'user_id': str(user.id),
        'technician_name': user.get_full_name() or user.username,
        'assigned_floorplan_id': user_fp_id or '',
        'assigned_floorplan_name': assigned_fp_name,
        'requires_duty_zone': has_field_permission,
        'start_date': start_date.isoformat(),
        'end_date': end_date.isoformat(),
        'mode': mode,
        'conflict_policy': conflict_policy,
        'can_save': can_save,
        'blocking_errors': blocking_errors,
        'warnings': warnings,
        'summary': {
            'total_days_in_range': total_days,
            'matched_pattern_days': matched_count,
            'create_count': create_count,
            'update_count': update_count,
            'skip_or_conflict_count': skip_count,
            'invalid_count': invalid_count,
        },
        'rows': rows,
    }, None, 200


# Trả kết quả xếp ca để kiểm tra trước khi lưu.
@login_required(login_url='portal_login')
def portal_schedules_batch_preview_api(request):
    """POST /portal/workforce-tools/api/schedules/batch-preview/"""
    from django.http import JsonResponse
    import json

    tenant_id = request.session.get('tenant_id') or getattr(request.user, 'tenant_id', None)
    if not check_perm(request, 'user:update'):
        return JsonResponse({'success': False, 'error': 'Bạn không có quyền xếp lịch trực cho kỹ thuật viên (Yêu cầu: user:update)'}, status=403)
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    try:
        data = json.loads(request.body)
        plan, err_msg, err_code = _compute_batch_schedule_plan(tenant_id, data)
        if err_msg:
            return JsonResponse({'success': False, 'error': err_msg}, status=err_code)
        return JsonResponse({'success': True, 'data': plan})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=500)

# Lưu lịch phân ca hàng loạt.
# TRA CỨU | Lưu lịch trực hàng loạt sau khi xem trước.
@login_required(login_url='portal_login')
def portal_schedules_batch_save_api(request):
    """POST /portal/workforce-tools/api/schedules/batch-save/ — Atomic multi-day schedule persistence."""
    from django.http import JsonResponse
    from django.db import transaction
    from django.utils import timezone
    from datetime import datetime, timedelta
    import json
    from users.models import User, ShiftTemplate, TechnicianSchedule, TechnicianProfile
    from workorders.models import WorkOrder

    tenant_id = request.session.get('tenant_id') or getattr(request.user, 'tenant_id', None)
    if not check_perm(request, 'user:update'):
        return JsonResponse({'success': False, 'error': 'Bạn không có quyền xếp lịch trực cho kỹ thuật viên (Yêu cầu: user:update)'}, status=403)
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'success': False, 'error': 'Dữ liệu JSON không hợp lệ.'}, status=400)

    try:
        with transaction.atomic():
            # Acquire row lock on technician profile & schedules in range to avoid concurrent races
            user_id = data.get('user_id')
            if user_id:
                TechnicianProfile.objects.select_for_update(of=('self',)).filter(
                    tenant_id=tenant_id, user_id=user_id
                ).first()
                list(TechnicianSchedule.objects.select_for_update().filter(
                    tenant_id=tenant_id, user_id=user_id
                ))

            plan, err_msg, err_code = _compute_batch_schedule_plan(tenant_id, data)
            if err_msg:
                transaction.set_rollback(True)
                return JsonResponse({'success': False, 'error': err_msg}, status=err_code)

            if plan['blocking_errors']:
                transaction.set_rollback(True)
                return JsonResponse({
                    'success': False,
                    'error': plan['blocking_errors'][0],
                    'blocking_errors': plan['blocking_errors'],
                    'data': plan
                }, status=400)

            rows_to_apply = [r for r in plan['rows'] if r.get('will_apply') and r.get('proposed')]
            if not rows_to_apply:
                transaction.set_rollback(True)
                return JsonResponse({
                    'success': False,
                    'error': 'Không có ngày hợp lệ nào cần tạo mới hoặc cập nhật (tất cả ngày đều đang bỏ qua hoặc chưa xác nhận ghi đè).',
                    'data': plan
                }, status=400)

            user = User.all_objects.get(id=plan['user_id'], tenant_id=tenant_id)
            templates_by_id = {str(st.id): st for st in ShiftTemplate.objects.filter(tenant_id=tenant_id, is_active=True)}

            created_count = 0
            updated_count = 0
            skipped_count = sum(1 for r in plan['rows'] if r['action'] in ('SKIP_CONFLICT', 'CONFLICT_NEEDS_CONFIRM'))
            last_saved_sched = None
            now = timezone.now()
            local_now = timezone.localtime(now)
            local_today = local_now.date()

            for r in rows_to_apply:
                w_date = datetime.strptime(r['work_date'], '%Y-%m-%d').date()
                prop = r['proposed']
                st_status = prop['status']
                tmpl = templates_by_id.get(prop['shift_template_id']) if (st_status == 'ON_DUTY' and prop.get('shift_template_id')) else None

                sched, created = TechnicianSchedule.objects.update_or_create(
                    tenant_id=tenant_id,
                    user=user,
                    work_date=w_date,
                    defaults={
                        'shift_template': tmpl,
                        'status': st_status,
                        'duty_zone_id': prop.get('duty_zone_id') or '',
                        'notes': prop.get('notes') or ''
                    }
                )
                if created:
                    created_count += 1
                else:
                    updated_count += 1
                last_saved_sched = sched

                # Sync today's schedule cleanly to TechnicianProfile without clobbering IN_PROGRESS BUSY
                if w_date == local_today:
                    profile = getattr(user, 'technician_profile', None)
                    if profile:
                        has_in_progress = WorkOrder.objects.filter(
                            tenant_id=tenant_id,
                            assigned_to=user,
                            status='IN_PROGRESS'
                        ).exists()
                        if st_status == 'OFF':
                            profile.is_on_duty = False
                            profile.availability_status = 'BUSY' if has_in_progress else 'AVAILABLE'
                        elif st_status == 'LEAVE':
                            profile.is_on_duty = False
                            profile.availability_status = 'ON_LEAVE'
                        elif st_status == 'ON_DUTY' and tmpl:
                            profile.is_on_duty = True
                            profile.availability_status = 'BUSY' if has_in_progress else 'AVAILABLE'
                            s_t = tmpl.start_time
                            e_t = tmpl.end_time
                            s_dt = local_now.replace(hour=s_t.hour, minute=s_t.minute, second=s_t.second, microsecond=0)
                            e_dt = local_now.replace(hour=e_t.hour, minute=e_t.minute, second=e_t.second, microsecond=0)
                            if tmpl.is_overnight or e_dt <= s_dt:
                                e_dt += timedelta(days=1)
                            profile.shift_start_time = s_dt
                            profile.shift_end_time = e_dt
                            if prop.get('duty_zone_id'):
                                profile.zone_id = prop['duty_zone_id']
                        profile.save()

            if last_saved_sched:
                try:
                    from notifications.services import notify_technician_shift_assigned
                    notify_technician_shift_assigned(last_saved_sched, actor=request.user, is_update=(updated_count > 0))
                except Exception:
                    pass

            return JsonResponse({
                'success': True,
                'message': f'Đã xếp lịch thành công cho {plan["technician_name"]}: {created_count} mới, {updated_count} ghi đè, {skipped_count} bỏ qua.',
                'created_count': created_count,
                'updated_count': updated_count,
                'skipped_count': skipped_count,
                'applied_dates': [r['work_date'] for r in rows_to_apply],
            })
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=500)




# Cung cấp dữ liệu vị trí.
@login_required(login_url='portal_login')
def portal_locations_api(request):
    """API for Managing Locations / Zones with Floorplan & Spatial Coordinates"""
    from django.http import JsonResponse
    import json
    from assets.models import Location

    tenant_id = request.session.get('tenant_id') or getattr(request.user, 'tenant_id', None)
    if not check_perm(request, ['asset:read', 'work_order:read', 'user:read']):
        return JsonResponse({'success': False, 'error': 'Bạn không có quyền truy cập danh mục khu vực.'}, status=403)

    if request.method == 'GET':
        locs = Location.objects.filter(tenant_id=tenant_id, is_active=True).exclude(code__startswith='__').order_by('name')

        # Floorplans list
        fps = Location.objects.filter(tenant_id=tenant_id, zone_type='FLOORPLAN', is_active=True).order_by('name')
        fps_data = []
        for fp in fps:
            fp_desc = {}
            try:
                fp_desc = json.loads(fp.description or '{}') if fp.description else {}
                if not isinstance(fp_desc, dict): fp_desc = {}
            except Exception:
                fp_desc = {}
            fps_data.append({
                'id': str(fp.id),
                'name': fp.name,
                'code': fp.code or '',
                'floor_level': fp.floor_level or 1,
                'width_m': float(fp_desc.get('width_m') or 120.0),
                'height_m': float(fp_desc.get('height_m') or 80.0),
                'building_shape': fp_desc.get('building_shape') or 'RECTANGLE',
                'polygon_points': fp_desc.get('polygon_points') or [],
                'spatials': fp_desc.get('spatials') or [],
                'floorplan_image': fp.floorplan_image or '',
            })

        req_type = request.GET.get('type')
        if req_type == 'floorplans':
            return JsonResponse({'success': True, 'data': fps_data})

        req_fp_id = request.GET.get('floorplan_id')
        if req_fp_id:
            locs = locs.filter(parent_id=req_fp_id)

        data = [
            {
                'id': str(l.id),
                'code': l.code,
                'name': l.name,
                'zone_type': l.zone_type,
                'zone_type_display': dict(Location.ZONE_TYPE_CHOICES).get(l.zone_type, l.zone_type),
                'parent_id': l.parent_id or '',
                'floor_level': l.floor_level,
                'center_x': l.center_x,
                'center_y': l.center_y,
                'description': l.description or '',
                'has_floorplan': bool(l.floorplan_image),
                'floorplan_image': l.floorplan_image or '',
            }
            for l in locs
        ]
        spatials_loc = Location.objects.filter(tenant_id=tenant_id, code='__SPATIAL_ELEMENTS__').first()
        spatials_data = json.loads(spatials_loc.description) if (spatials_loc and spatials_loc.description) else []
        factory_dim_loc = Location.objects.filter(tenant_id=tenant_id, code='__FACTORY_DIMENSIONS__').first()
        factory_dim_data = json.loads(factory_dim_loc.description) if (factory_dim_loc and factory_dim_loc.description) else {}
        return JsonResponse({
            'success': True,
            'data': data,
            'floorplans': fps_data,
            'spatials': spatials_data,
            'factory_dim': factory_dim_data
        })

    if not check_perm(request, ['asset:update', 'tenant:update', 'user:update', 'asset_category:update', 'asset_category:delete', 'asset_category:create']):
        return JsonResponse({'success': False, 'error': 'Bạn không có quyền quản lý khu vực.'}, status=403)

    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            action = request.GET.get('action') or data.get('action')
            if action == 'place_asset':
                asset_id = data.get('asset_id')
                target_loc_id = data.get('location_id')
                cx = float(data.get('coords_x')) if data.get('coords_x') is not None else None
                cy = float(data.get('coords_y')) if data.get('coords_y') is not None else None
                fl = int(data.get('floor_level') or 1)

                from assets.models import Asset
                asset_obj = Asset.objects.filter(id=asset_id, tenant_id=tenant_id).first()
                if not asset_obj:
                    return JsonResponse({'success': False, 'error': 'Thiết bị không tồn tại.'}, status=404)

                if target_loc_id:
                    target_loc = Location.objects.filter(id=target_loc_id, tenant_id=tenant_id).first()
                    if target_loc:
                        asset_obj.location = target_loc
                        asset_obj.zone_id = target_loc.code or target_loc.name
                # Note: Assets must always belong to a specific location (Asset Register requirement), never set to None

                asset_obj.coords_x = cx
                asset_obj.coords_y = cy
                asset_obj.floor_level = fl
                asset_obj.save()
                return JsonResponse({
                    'success': True,
                    'asset_id': str(asset_obj.id),
                    'location_id': str(asset_obj.location_id) if asset_obj.location_id else None,
                    'coords_x': asset_obj.coords_x,
                    'coords_y': asset_obj.coords_y,
                    'zone_id': asset_obj.zone_id
                })

            if action == 'update_zone_position':
                loc_id = data.get('location_id') or data.get('id')
                cx = float(data.get('center_x') or 0.0)
                cy = float(data.get('center_y') or 0.0)
                fl = int(data.get('floor_level') or 1)
                target_loc = Location.objects.filter(id=loc_id, tenant_id=tenant_id).first()
                if not target_loc:
                    return JsonResponse({'success': False, 'error': 'Phân xưởng không tồn tại.'}, status=404)
                target_loc.center_x = cx
                target_loc.center_y = cy
                target_loc.floor_level = fl
                target_loc.save()
                return JsonResponse({
                    'success': True,
                    'location_id': str(target_loc.id),
                    'center_x': target_loc.center_x,
                    'center_y': target_loc.center_y,
                    'floor_level': target_loc.floor_level
                })

            if action == 'delete_zone':
                loc_id = data.get('location_id') or data.get('id')
                import uuid
                loc = None
                try:
                    uuid_val = uuid.UUID(str(loc_id))
                    loc = Location.objects.filter(id=uuid_val, tenant_id=tenant_id).first()
                except (ValueError, TypeError):
                    loc = None

                if loc:
                    from assets.models import Asset
                    # Nếu yêu cầu chỉ gỡ khỏi sơ đồ (xoá toạ độ X, Y), không xoá hẳn khỏi DB
                    if data.get('only_coords') or data.get('from_studio'):
                        loc.center_x = None
                        loc.center_y = None
                        loc.save()
                        # Đồng thời gỡ toạ độ tất cả tài sản trực thuộc khu vực này khỏi sơ đồ
                        Asset.objects.filter(location=loc, tenant_id=tenant_id).update(coords_x=None, coords_y=None)
                        return JsonResponse({
                            'success': True,
                            'message': f'Đã gỡ phân xưởng "{loc.name}" và các tài sản trực thuộc khỏi sơ đồ.'
                        })

                    # Check if there are active assets directly belonging to this workshop zone
                    assigned_count = Asset.objects.filter(location=loc, tenant_id=tenant_id, is_active=True).count()
                    if assigned_count > 0:
                        return JsonResponse({
                            'success': False,
                            'error': f'Không thể xóa phân xưởng "{loc.name}" vì đang có {assigned_count} tài sản trực thuộc. Theo quy định, mọi tài sản bắt buộc luôn phải thuộc về một kho xưởng cụ thể.'
                        }, status=400)
                    loc.is_active = False
                    loc.save()
                    return JsonResponse({
                        'success': True,
                        'message': f'Đã xóa phân xưởng "{loc.name}".'
                    })
                else:
                    return JsonResponse({
                        'success': True,
                        'message': 'Đã xóa phân xưởng khỏi sơ đồ.'
                    })

            if action == 'delete_asset':
                return JsonResponse({
                    'success': False,
                    'error': 'Không được phép xóa tài sản từ sơ đồ mặt bằng. Vui lòng thực hiện tại trang Danh mục tài sản (Asset Register).'
                }, status=400)

            if action == 'batch_save':
                from assets.models import Asset
                from django.db import transaction
                import uuid
                import re
                saved_assets = 0
                saved_zones = 0
                new_zone_map = {}
                with transaction.atomic():
                    for a_item in data.get('assets', []):
                        a_id = a_item.get('id')
                        if not a_id:
                            continue
                        a_obj = None
                        try:
                            a_uuid = uuid.UUID(str(a_id))
                            a_obj = Asset.objects.filter(id=a_uuid, tenant_id=tenant_id).first()
                        except (ValueError, TypeError, Exception):
                            a_obj = None

                        if a_obj:
                            t_loc_id = a_item.get('location_id')
                            if t_loc_id:
                                try:
                                    t_loc_uuid = uuid.UUID(str(t_loc_id))
                                    t_loc = Location.objects.filter(id=t_loc_uuid, tenant_id=tenant_id).first()
                                except (ValueError, TypeError, Exception):
                                    t_loc = None
                                if t_loc:
                                    a_obj.location = t_loc
                                    a_obj.zone_id = t_loc.code or t_loc.name
                            if 'coords_x' in a_item:
                                a_obj.coords_x = float(a_item['coords_x']) if a_item['coords_x'] is not None else None
                            if 'coords_y' in a_item:
                                a_obj.coords_y = float(a_item['coords_y']) if a_item['coords_y'] is not None else None
                            if 'floor_level' in a_item and a_item['floor_level'] is not None:
                                a_obj.floor_level = int(a_item['floor_level'])
                            a_obj.save()
                            saved_assets += 1

                    for z_item in data.get('zones', []):
                        z_id = z_item.get('id')
                        z_obj = None
                        if z_id:
                            try:
                                z_uuid = uuid.UUID(str(z_id))
                                z_obj = Location.objects.filter(id=z_uuid, tenant_id=tenant_id).first()
                            except (ValueError, TypeError, Exception):
                                z_obj = None

                        if z_obj:
                            if 'name' in z_item and z_item['name']:
                                z_obj.name = z_item['name']
                            if 'code' in z_item and z_item['code']:
                                z_obj.code = z_item['code']
                            if 'parent_id' in z_item:
                                z_obj.parent_id = z_item['parent_id'] if z_item['parent_id'] else None
                            if 'center_x' in z_item:
                                z_obj.center_x = float(z_item['center_x']) if z_item['center_x'] is not None else None
                            if 'center_y' in z_item:
                                z_obj.center_y = float(z_item['center_y']) if z_item['center_y'] is not None else None
                            if 'floor_level' in z_item and z_item['floor_level'] is not None:
                                z_obj.floor_level = int(z_item['floor_level'])
                            poly_pts = z_item.get('polygon_points')
                            if 'width_m' in z_item and 'height_m' in z_item:
                                w_m = float(z_item['width_m'])
                                h_m = float(z_item['height_m'])
                                cur_desc = z_obj.description or ''
                                clean_desc = re.sub(r'\[DIM:[\d\.]+x[\d\.]+\]', '', cur_desc).strip()
                                clean_desc = re.sub(r'\[POLYGON:.*?\]', '', clean_desc).strip()
                                poly_str = f" [POLYGON:{json.dumps(poly_pts)}]" if poly_pts else ""
                                z_obj.description = f"{clean_desc} [DIM:{w_m}x{h_m}]{poly_str}".strip()
                            elif poly_pts:
                                cur_desc = z_obj.description or ''
                                clean_desc = re.sub(r'\[POLYGON:.*?\]', '', cur_desc).strip()
                                z_obj.description = f"{clean_desc} [POLYGON:{json.dumps(poly_pts)}]".strip()
                            z_obj.save()
                            saved_zones += 1
                        elif z_item.get('is_new'):
                            new_name = z_item.get('name') or 'Phòng trống'
                            new_code = z_item.get('code') or ('ROOM-' + str(uuid.uuid4())[:4].upper())
                            w_m = float(z_item.get('width_m') or 36.0)
                            h_m = float(z_item.get('height_m') or 26.0)
                            poly_pts = z_item.get('polygon_points')
                            poly_str = f" [POLYGON:{json.dumps(poly_pts)}]" if poly_pts else ""
                            desc = (z_item.get('description') or 'Khu vực mặt bằng mới') + f" [DIM:{w_m}x{h_m}]{poly_str}"
                            current_fp_id = data.get('floorplan_id')
                            if not current_fp_id:
                                first_fp = Location.objects.filter(tenant_id=tenant_id, zone_type='FLOORPLAN', is_active=True).first()
                                if first_fp:
                                    current_fp_id = str(first_fp.id)

                            new_loc = Location.objects.create(
                                tenant_id=tenant_id,
                                name=new_name,
                                code=new_code,
                                parent_id=z_item.get('parent_id') or current_fp_id or None,
                                zone_type=z_item.get('zone_type', 'STANDARD'),
                                floor_level=int(z_item.get('floor_level', 1)),
                                center_x=float(z_item.get('center_x', 25.0)),
                                center_y=float(z_item.get('center_y', 20.0)),
                                description=desc,
                                is_active=True
                            )
                            if z_id:
                                new_zone_map[str(z_id)] = str(new_loc.id)
                            saved_zones += 1

                    # Lưu các thành phần cấu trúc không gian (Đường đi xe nâng, lối đi bộ, vách ngăn, dock...)
                    spatials = data.get('spatials')
                    factory_dim = data.get('factory_dim')
                    current_fp_id = data.get('floorplan_id')

                    if current_fp_id:
                        fp_target = Location.objects.filter(id=current_fp_id, tenant_id=tenant_id).first()
                        if fp_target:
                            fp_desc = {}
                            try:
                                fp_desc = json.loads(fp_target.description or '{}') if fp_target.description else {}
                                if not isinstance(fp_desc, dict): fp_desc = {}
                            except Exception:
                                fp_desc = {}
                            fp_desc['is_floorplan'] = True
                            if factory_dim:
                                fp_desc['width_m'] = float(factory_dim.get('width_m') or 120.0)
                                fp_desc['height_m'] = float(factory_dim.get('height_m') or 80.0)
                                fp_desc['building_shape'] = factory_dim.get('shape') or 'RECTANGLE'
                                if 'polygon_points' in factory_dim:
                                    fp_desc['polygon_points'] = factory_dim['polygon_points']
                            if spatials is not None:
                                fp_desc['spatials'] = spatials
                            fp_target.description = json.dumps(fp_desc)
                            fp_target.save()

                    if spatials is not None:
                        sp_loc, _ = Location.objects.get_or_create(
                            tenant_id=tenant_id,
                            code='__SPATIAL_ELEMENTS__',
                            defaults={'name': 'Spatial Layout', 'is_active': False, 'floor_level': 1}
                        )
                        sp_loc.description = json.dumps(spatials)
                        sp_loc.save()

                    # Lưu thông số kích thước nhà xưởng
                    if factory_dim:
                        fd_loc, _ = Location.objects.get_or_create(
                            tenant_id=tenant_id,
                            code='__FACTORY_DIMENSIONS__',
                            defaults={'name': 'Factory Dimensions', 'is_active': False, 'floor_level': 1}
                        )
                        fd_loc.description = json.dumps(factory_dim)
                        fd_loc.save()

                return JsonResponse({
                    'success': True,
                    'saved_assets': saved_assets,
                    'saved_zones': saved_zones,
                    'new_zone_map': new_zone_map,
                    'message': f'Đã lưu thành công {saved_assets} thiết bị và {saved_zones} phân xưởng.'
                })

            loc_id = data.get('id')
            code = (data.get('code') or '').strip().upper()
            name = (data.get('name') or '').strip()
            zone_type = data.get('zone_type', 'STANDARD')
            floor_level = int(data.get('floor_level') or 1)
            center_x = float(data.get('center_x') or 0.0)
            center_y = float(data.get('center_y') or 0.0)
            description = (data.get('description') or '').strip()
            floorplan_image = data.get('floorplan_image', '')

            if not code or not name:
                return JsonResponse({'success': False, 'error': 'Mã và Tên khu vực không được để trống.'}, status=400)

            if loc_id:
                loc = Location.objects.filter(id=loc_id, tenant_id=tenant_id).first()
                if not loc:
                    return JsonResponse({'success': False, 'error': 'Khu vực không tồn tại.'}, status=404)
                loc.code = code
                loc.name = name
                loc.zone_type = zone_type
                loc.floor_level = floor_level
                loc.center_x = center_x
                loc.center_y = center_y
                loc.description = description
                if floorplan_image is not None and floorplan_image != '':
                    loc.floorplan_image = floorplan_image
                loc.is_active = True
                loc.save()
            else:
                existing = Location.objects.filter(code=code, tenant_id=tenant_id, is_active=True).first()
                if existing:
                    return JsonResponse({'success': False, 'error': f"Mã khu vực '{code}' đã tồn tại."}, status=400)
                loc = Location.objects.create(
                    tenant_id=tenant_id,
                    code=code,
                    name=name,
                    zone_type=zone_type,
                    floor_level=floor_level,
                    center_x=center_x,
                    center_y=center_y,
                    description=description,
                    floorplan_image=floorplan_image or '',
                    is_active=True
                )

            return JsonResponse({'success': True, 'id': str(loc.id), 'code': loc.code, 'name': loc.name})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=500)

    elif request.method == 'DELETE':
        try:
            data = json.loads(request.body)
            loc_id = data.get('id') or data.get('location_id')
            loc = Location.objects.filter(id=loc_id, tenant_id=tenant_id).first()
            if loc:
                from assets.models import Asset
                Asset.objects.filter(location=loc, tenant_id=tenant_id).update(
                    location=None,
                    zone_id='',
                    coords_x=0.0,
                    coords_y=0.0
                )
                loc.is_active = False
                loc.save()
            return JsonResponse({'success': True, 'message': 'Đã xóa phân xưởng và giải phóng thiết bị thành công.'})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=500)

    return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)




# Xử lý danh mục dụng cụ.
@login_required(login_url='portal_login')
def portal_tools_api(request):
    """API for Managing Specialized Tools"""
    from django.http import JsonResponse
    import json
    from assets.models import Tool

    tenant_id = request.session.get('tenant_id') or getattr(request.user, 'tenant_id', None)
    if not check_perm(request, ['work_order:update', 'inventory:update']):
        return JsonResponse({'success': False, 'error': 'Bạn không có quyền quản lý công cụ chuyên dụng.'}, status=403)

    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            code = (data.get('code') or '').strip().upper()
            name = (data.get('name') or '').strip()
            qty = int(data.get('available_quantity') or 1)
            tool_id = data.get('id')

            if not code or not name:
                return JsonResponse({'success': False, 'error': 'Mã và Tên công cụ không được để trống.'}, status=400)

            location_id = data.get('location_id') or None

            if tool_id:
                tool = Tool.objects.filter(id=tool_id, tenant_id=tenant_id).first()
                if not tool:
                    return JsonResponse({'success': False, 'error': 'Công cụ không tồn tại.'}, status=404)
                tool.code = code
                tool.name = name
                tool.available_quantity = qty
                if 'location_id' in data:
                    tool.location_id = location_id
                tool.save()
            else:
                if Tool.objects.filter(code=code, tenant_id=tenant_id).exists():
                    return JsonResponse({'success': False, 'error': f"Mã công cụ '{code}' đã tồn tại."}, status=400)
                tool = Tool.objects.create(
                    tenant_id=tenant_id,
                    code=code,
                    name=name,
                    available_quantity=qty,
                    location_id=location_id,
                    is_active=True
                )
            return JsonResponse({'success': True, 'id': str(tool.id), 'code': tool.code, 'name': tool.name})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=500)

    return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)




# Quản lý từng dụng cụ vật lý.
@login_required(login_url='portal_login')
def portal_tool_instances_api(request):
    """API for Managing Tool Instances (Serial Numbers & Calibration)"""
    from django.http import JsonResponse
    import json
    from assets.models import Tool, ToolInstance
    from datetime import datetime

    tenant_id = request.session.get('tenant_id') or getattr(request.user, 'tenant_id', None)
    if not check_perm(request, ['work_order:update', 'inventory:update']):
        return JsonResponse({'success': False, 'error': 'Bạn không có quyền cập nhật serial/hiệu chuẩn công cụ.'}, status=403)

    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            tool_id = data.get('tool_id')
            serial_number = (data.get('serial_number') or '').strip()
            asset_tag = (data.get('asset_tag') or '').strip()
            cal_date_str = data.get('calibration_date')
            due_date_str = data.get('calibration_due_date')
            inspection_status = data.get('inspection_status', 'PASSED')
            status = data.get('status', 'AVAILABLE')
            notes = data.get('notes', '')
            instance_id = data.get('id')

            if not tool_id or not serial_number:
                return JsonResponse({'success': False, 'error': 'Vui lòng chọn công cụ cha và nhập số Serial.'}, status=400)

            tool = Tool.objects.filter(id=tool_id, tenant_id=tenant_id).first()
            if not tool:
                return JsonResponse({'success': False, 'error': 'Công cụ cha không tồn tại.'}, status=404)

            cal_date = datetime.strptime(cal_date_str, '%Y-%m-%d').date() if cal_date_str else None
            due_date = datetime.strptime(due_date_str, '%Y-%m-%d').date() if due_date_str else None

            if instance_id:
                inst = ToolInstance.objects.filter(id=instance_id, tenant_id=tenant_id).first()
                if not inst:
                    return JsonResponse({'success': False, 'error': 'Thiết bị không tồn tại.'}, status=404)
                inst.tool = tool
                inst.serial_number = serial_number
                inst.asset_tag = asset_tag
                inst.calibration_date = cal_date
                inst.calibration_due_date = due_date
                inst.inspection_status = inspection_status
                inst.status = status
                inst.notes = notes
                inst.save()
            else:
                if ToolInstance.objects.filter(tool=tool, serial_number=serial_number, tenant_id=tenant_id).exists():
                    return JsonResponse({'success': False, 'error': f"Serial '{serial_number}' đã tồn tại cho công cụ này."}, status=400)
                inst = ToolInstance.objects.create(
                    tenant_id=tenant_id,
                    tool=tool,
                    serial_number=serial_number,
                    asset_tag=asset_tag,
                    calibration_date=cal_date,
                    calibration_due_date=due_date,
                    inspection_status=inspection_status,
                    status=status,
                    notes=notes
                )
            return JsonResponse({'success': True, 'id': str(inst.id), 'serial': inst.serial_number})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=500)

    return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)




# Xử lý lượt giữ chỗ dụng cụ.
# TRA CỨU | Đặt và hoàn trả dụng cụ cho công việc.
@login_required(login_url='portal_login')
def portal_tool_reservations_api(request):
    """API for Managing Tool Reservations (Mark Returned, Cancel)"""
    from django.http import JsonResponse
    import json
    from assets.models import ToolReservation
    from django.utils import timezone
    from django.db import transaction

    tenant_id = request.session.get('tenant_id') or getattr(request.user, 'tenant_id', None)
    if not check_perm(request, ['work_order:update', 'inventory:update']):
        return JsonResponse({'success': False, 'error': 'Bạn không có quyền quản lý cấp phát công cụ.'}, status=403)

    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            res_id = data.get('id')
            action = data.get('action', 'RETURN')  # 'RETURN' or 'CANCEL'

            with transaction.atomic():
                # Đọc lại lượt giữ chỗ có khóa trước khi ghi nhận trả dụng cụ.
                res = ToolReservation.objects.select_for_update().filter(id=res_id, tenant_id=tenant_id).first()
                if not res:
                    return JsonResponse({'success': False, 'error': 'Bản ghi giữ chỗ không tồn tại.'}, status=404)

                tool = res.tool
                if action == 'RETURN' and res.status in ['RESERVED', 'IN_USE']:
                    res.status = 'RETURNED'
                    res.returned_at = timezone.now()
                    res.save()
                    # Increment tool available quantity
                    tool.available_quantity = tool.available_quantity + res.reserved_quantity
                    tool.save()
                elif action == 'CANCEL' and res.status == 'RESERVED':
                    res.status = 'CANCELLED'
                    res.returned_at = timezone.now()
                    res.save()
                    tool.available_quantity = tool.available_quantity + res.reserved_quantity
                    tool.save()

            return JsonResponse({'success': True, 'status': res.status})
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)}, status=500)

    return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)




# Quản lý tài liệu dùng cho trợ lý kỹ thuật.
# TRA CỨU | Quản trị kho tri thức cho chatbot RAG trên web.
@login_required(login_url='portal_login')
def portal_rag_knowledge(request):
    """
    Admin RAG Knowledge Hub view (Phase 11.9).
    Located in Admin Portal, under General Settings (/admin/rag-knowledge/).
    Features 4 business tabs:
    1. Curated Q&A Knowledge (Equipment vs Global System Guides)
    2. Chief Engineer Curation Queue
    3. OEM & System Documents Library
    4. Slang Dictionary & Life-Safety Interlock Configuration
    """
    from django.db.models import Q
    from users.permissions import HasPermission
    from assistant.models import TechnicalDocument, DocumentChunk, CuratedQAKnowledge, CurationQueueItem
    from algorithms.rag_chatbot.constants import SLANG_TECHNICAL_DICTIONARY, EMERGENCY_HAZARDS
    from algorithms.rag_chatbot.safety_config import ensure_safety_config_loaded

    ensure_safety_config_loaded()

    # Check permission: assistant:manage_knowledge OR assistant:configure_safety OR superuser
    checker_manage = HasPermission('assistant:manage_knowledge')()
    checker_safety = HasPermission('assistant:configure_safety')()
    can_manage = bool(checker_manage.has_permission(request, None) or request.user.is_superuser)
    can_configure_safety = bool(checker_safety.has_permission(request, None) or request.user.is_superuser)

    if not (can_manage or can_configure_safety):
        return render(request, '403.html', {'error': 'Yêu cầu quyền hạn: assistant:manage_knowledge hoặc assistant:configure_safety'}, status=403)

    tenant_id = getattr(request.user, 'tenant_id', None)

    curated_qa_list = []
    curation_queue_list = []
    technical_docs = []

    if can_manage:
        # Tab 1: Curated Q&A
        curated_qa_qs = CuratedQAKnowledge.all_objects.all()
        if tenant_id:
            curated_qa_qs = curated_qa_qs.filter(
                Q(tenant_id=tenant_id) | Q(is_system_guide=True, tenant_id__isnull=True)
            )
        curated_qa_list = list(curated_qa_qs.order_by('-created_at'))

        # Tab 2: Curation Queue
        queue_qs = CurationQueueItem.all_objects.filter(status='PENDING')
        if tenant_id:
            queue_qs = queue_qs.filter(tenant_id=tenant_id)
        curation_queue_list = list(queue_qs.order_by('-created_at'))

        # Tab 3: Technical Documents
        doc_qs = TechnicalDocument.all_objects.all()
        if tenant_id:
            doc_qs = doc_qs.filter(
                Q(tenant_id=tenant_id) | Q(is_system_guide=True, tenant_id__isnull=True)
            )
        technical_docs = list(doc_qs.prefetch_related('chunks').order_by('-created_at'))

    default_tab = 'qa' if can_manage else 'safety'
    active_tab = request.GET.get('tab', default_tab)
    if active_tab not in ['qa', 'queue', 'docs', 'safety']:
        active_tab = default_tab
    if not can_manage and active_tab in ['qa', 'queue', 'docs']:
        active_tab = 'safety'
    if not can_configure_safety and active_tab == 'safety':
        active_tab = default_tab
    can_curate = can_manage

    from assets.models import Asset
    asset_qs = Asset.objects.all()
    if tenant_id:
        asset_qs = asset_qs.filter(tenant_id=tenant_id)
    available_models = list(asset_qs.exclude(model__isnull=True).exclude(model='').values_list('model', flat=True).distinct().order_by('model'))
    if not available_models:
        available_models = ['PUMP-X100', 'COMP-Z50', 'CONV-01', 'GEN-A200']

    context = {
        'curated_qa_list': curated_qa_list,
        'curation_queue_list': curation_queue_list,
        'technical_docs': technical_docs,
        'slang_dict': SLANG_TECHNICAL_DICTIONARY,
        'emergency_hazards': EMERGENCY_HAZARDS,
        'can_manage': can_manage,
        'can_curate': can_curate,
        'can_configure_safety': can_configure_safety,
        'available_models': available_models,
        'active_tab': active_tab,
    }
    return render(request, 'rag_knowledge.html', context)









