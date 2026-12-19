# Kiểm tra quyền thực hiện thao tác theo vai trò.
from rest_framework.permissions import BasePermission

# TRA CỨU | Phân quyền API theo vai trò của người dùng.
class HasPermission:
    """
    Tạo lớp BasePermission để kiểm tra
    người dùng có quyền yêu cầu thông qua các vai trò hay không.
    """
    # Tạo đối tượng trước khi khởi tạo thuộc tính.
    def __new__(cls, required_permission):
        class _HasPermission(BasePermission):
            # Kiểm tra quyền trước khi cho phép thao tác.
            def has_permission(self, request, view):
                if not request.user or not request.user.is_authenticated:
                    return False
                
                # Cho phép siêu quản trị hoặc tài khoản có quyền system:admin bỏ qua bước kiểm tra
                if request.user.is_superuser:
                    return True
                    
                # Lưu tạm danh sách quyền trên request đến khi xử lý xong yêu cầu
                if not hasattr(request, '_user_permissions_cache'):
                    perms = set()
                    for role in request.user.roles.prefetch_related('permissions').all():
                        for perm in role.permissions.all():
                            perms.add(perm.id)
                    request._user_permissions_cache = perms
                
                if 'system:admin' in request._user_permissions_cache:
                    return True
                    
                # Quyền được cấp trực tiếp
                if required_permission in request._user_permissions_cache:
                    return True

                # Ánh xạ phân quyền theo vai trò RBAC của trợ lý (mục 5)
                user_roles = [r.name.upper() for r in request.user.roles.all()]
                if required_permission == 'assistant:chat':
                    # Mọi người dùng đã đăng nhập đều có thể trò chuyện với trợ lý hiện trường
                    return True
                elif required_permission == 'assistant:manage_knowledge':
                    if 'tenant:update' in request._user_permissions_cache:
                        return True
                    if any(r in user_roles for r in ['ADMIN', 'TENANT_ADMIN', 'MAINTENANCE_MANAGER', 'CHIEF_ENGINEER']):
                        return True
                elif required_permission == 'assistant:curate_qa':
                    if any(r in user_roles for r in ['CHIEF_ENGINEER', 'MAINTENANCE_MANAGER', 'ADMIN', 'TENANT_ADMIN']):
                        return True
                elif required_permission == 'assistant:configure_safety':
                    if any(r in user_roles for r in ['SAFETY_OFFICER', 'ADMIN', 'TENANT_ADMIN']):
                        return True

                return False
                
        return _HasPermission

