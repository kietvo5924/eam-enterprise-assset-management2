# Nhãn tiếng Việt dùng trong các mẫu giao diện.
"""Vietnamese labels for built-in roles and permissions. Keep custom names intact."""
from django import template

register = template.Library()

ROLES = {
    'TENANT_ADMIN': 'Quản trị viên doanh nghiệp',
    'MAINTENANCE_MANAGER': 'Quản lý bảo trì',
    'TECHNICIAN': 'Kỹ thuật viên',
    'VIEWER': 'Người xem',
    'SUPER_ADMIN': 'Quản trị viên hệ thống',
    'Super Admin': 'Quản trị viên hệ thống',
    'Guest': 'Khách',
}
RESOURCES = {
    'asset': 'tài sản', 'asset_category': 'loại tài sản', 'location': 'vị trí',
    'role': 'vai trò', 'user': 'tài khoản', 'work_order': 'phiếu công việc',
    'tenant': 'cấu hình doanh nghiệp', 'inventory': 'vật tư trong kho',
    'audit_logs': 'nhật ký thao tác', 'pm_plan': 'kế hoạch bảo trì',
    'reports': 'báo cáo doanh nghiệp', 'workforce': 'nhân sự và dụng cụ',
}
ACTIONS = {
    'read': 'Xem', 'create': 'Thêm', 'update': 'Cập nhật', 'delete': 'Xóa',
    'execute': 'Nhận và thực hiện', 'reassign': 'Phân công lại', 'export': 'Xuất',
}
DESCRIPTIONS = {
    'system:admin': 'Quản lý doanh nghiệp và cài đặt hệ thống.',
    'role:read': 'Xem danh sách vai trò và các quyền được cấp.',
    'reports:export': 'Xuất báo cáo ra tệp Excel, PDF hoặc CSV.',
    'reports:read': 'Xem báo cáo phân tích và định giá tài sản.',
    'work_order:execute': 'Cho phép người dùng nhận phân công và thực hiện công việc.',
    'inventory:create': 'Thêm phụ tùng mới vào kho.',
    'inventory:delete': 'Xóa phụ tùng khỏi danh mục kho.',
}


# Đổi mã đối tượng thành nhãn hiển thị.
@register.filter
def entity_label(value):
    return {
        'User': 'Người dùng', 'Role': 'Vai trò', 'Tenant': 'Doanh nghiệp',
        'Asset': 'Tài sản', 'AssetCategory': 'Loại tài sản', 'Location': 'Vị trí',
        'WorkOrder': 'Phiếu công việc', 'PMPlan': 'Kế hoạch bảo trì',
        'SparePart': 'Phụ tùng', 'Permission': 'Quyền',
    }.get(value, value)


# Tra tên vai trò.
@register.filter
def role_label(value):
    return ', '.join(ROLES.get(name, name) for name in str(value).split(', '))


# Tra tên quyền.
@register.filter
def permission_label(permission):
    if permission.id == 'system:admin':
        return 'Quản trị hệ thống'
    resource, _, action = str(permission.id).partition(':')
    if resource in RESOURCES and action in ACTIONS:
        return f'{ACTIONS[action]} {RESOURCES[resource]}'
    return permission.name


# Giải thích phạm vi của quyền.
@register.filter
def permission_description(permission):
    description = permission.description or ''
    if not description.isascii():
        return description
    if permission.id in DESCRIPTIONS:
        return DESCRIPTIONS[permission.id]
    if description.startswith('Soft delete'):
        return 'Ẩn mục đã xóa và giữ lại dữ liệu trong hệ thống.'
    if permission_label(permission) != permission.name:
        return ''
    return description
