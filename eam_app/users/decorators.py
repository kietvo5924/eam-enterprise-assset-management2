# Gắn điều kiện phân quyền vào hàm xử lý.
# pyrefly: ignore [missing-import]
from django.core.exceptions import PermissionDenied
# pyrefly: ignore [missing-import]
from django.http import JsonResponse
from functools import wraps

# Yêu cầu quyền tương ứng trước khi xử lý.
# TRA CỨU | Phân quyền trang web. Kiểm tra quyền trước khi chạy hàm xử lý.
def permission_required(perm):
    """
    Kiểm tra quyền người dùng trước khi gọi hàm xử lý.
    Nếu perm là danh sách, chỉ cần có một trong các quyền đã nêu. Cũng có thể truyền một chuỗi.
    Trả JsonResponse cho AJAX, còn các yêu cầu khác sẽ phát sinh PermissionDenied.
    """
    # Gắn bước kiểm tra vào hàm xử lý.
    def decorator(view_func):
        # Kiểm tra điều kiện trước khi chuyển yêu cầu vào hàm gốc.
        @wraps(view_func)
        def _wrapped_view(request, *args, **kwargs):
            is_ajax = request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept', '') or request.content_type == 'application/json'
            
            if not request.user or not request.user.is_authenticated:
                if is_ajax:
                    return JsonResponse({'success': False, 'error': 'You must be logged in.'}, status=401)
                raise PermissionDenied("You must be logged in.")

            if request.user.is_superuser:
                return view_func(request, *args, **kwargs)

            # Lưu tạm danh sách quyền trên request đến khi xử lý xong yêu cầu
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
                return view_func(request, *args, **kwargs)
                
            has_perm = False
            if isinstance(perm, (list, tuple)):
                if any(p in request._user_permissions_cache for p in perm):
                    has_perm = True
            else:
                if perm in request._user_permissions_cache:
                    has_perm = True
                    
            if has_perm:
                return view_func(request, *args, **kwargs)

            error_msg = f"You do not have permission to access this resource ({perm} required)."
            if is_ajax:
                return JsonResponse({'success': False, 'error': error_msg}, status=403)
            raise PermissionDenied(error_msg)
            
        return _wrapped_view
    return decorator
