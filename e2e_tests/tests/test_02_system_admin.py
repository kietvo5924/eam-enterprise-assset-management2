# Kiểm thử quản trị hệ thống trên trình duyệt.
import pytest
from playwright.sync_api import expect
from faker import Faker
from pages.settings_page import SettingsPage
from pages.roles_page import RolesPage

fake = Faker()

# Chuẩn bị dữ liệu quản trị.
@pytest.fixture(scope="module")
def admin_data():
    return {
        "org_name": f"E2E Corp {fake.company()}",
        "role_name": f"E2E Role {fake.job()}",
        "role_name_edited": f"E2E Role Edited {fake.job()}",
        "role_desc": "Automated role for E2E testing",
        "fallback_role": "SUPER_ADMIN" # Dự phòng dùng tài khoản siêu quản trị để thử thao tác xóa
    }

# Kiểm tra thiết lập doanh nghiệp.
def test_tenant_settings(auth_page, base_url, admin_data):
    settings_page = SettingsPage(auth_page, base_url)
    settings_page.go_to()
    
    # Chờ tải dữ liệu hiện tại
    expect(auth_page.locator('#input-name')).not_to_be_empty(timeout=5000)
    
    # Cập nhật cài đặt
    logo_url = "https://example.com/logo.png"
    settings_page.update_settings(admin_data["org_name"], "Asia/Ho_Chi_Minh", logo_url)
    
    # Chờ thông báo thành công để biết API đã xử lý xong
    settings_page.wait_for_success()
    
    # Tải lại trang để kiểm tra dữ liệu đã được lưu
    auth_page.reload()
    
    # Chờ tải lại xong
    expect(auth_page.locator('#input-name')).not_to_be_empty(timeout=5000)
    
    # Kiểm tra tên mới ở bảng bên trái
    expect(auth_page.locator('#display-name')).to_have_text(admin_data["org_name"])
    expect(auth_page.locator('#display-timezone')).to_have_text("Asia/Ho_Chi_Minh")
    
    # Kiểm tra các ô nhập còn giữ giá trị đã lưu
    expect(auth_page.locator('#input-name')).to_have_value(admin_data["org_name"])
    expect(auth_page.locator('#input-timezone')).to_have_value("Asia/Ho_Chi_Minh")
    expect(auth_page.locator('#input-logoUrl')).to_have_value(logo_url)

# Kiểm tra thêm, sửa và xóa vai trò.
def test_roles_crud(auth_page, base_url, admin_data):
    roles_page = RolesPage(auth_page, base_url)
    roles_page.go_to()
    
    # Tạo vai trò
    # Giả định hệ thống đã có quyền như asset:read và work_order:read
    roles_page.create_role(admin_data["role_name"], admin_data["role_desc"], ["Read Assets", "Read Work Orders"])
    
    # Chờ tải lại rồi kiểm tra vai trò trong danh sách
    roles_page.verify_role_exists(admin_data["role_name"])
    
    # Sửa vai trò
    roles_page.edit_role(admin_data["role_name"], admin_data["role_name_edited"])
    roles_page.verify_role_exists(admin_data["role_name_edited"])
    
    # Xóa vai trò
    roles_page.delete_role(admin_data["role_name_edited"])
    
    # Kiểm tra kết quả xóa
    expect(auth_page.locator(f'tr:has-text("{admin_data["role_name_edited"]}")').first).not_to_be_visible()
