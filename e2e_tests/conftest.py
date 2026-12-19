# Thiết lập trình duyệt và dữ liệu dùng chung cho kiểm thử giao diện.
import pytest
from playwright.sync_api import Browser, Page

# Chuẩn bị tài khoản quản trị để chạy thử.
@pytest.fixture(scope="session")
def admin_user():
    # Thông tin đăng nhập do seed_core tạo
    return {
        "username": "superadmin@eam.local",
        "password": "admin123"
    }

# Thiết lập môi trường trình duyệt cho từng lượt kiểm thử.
@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    return {
        **browser_context_args,
        "viewport": {
            "width": 1280,
            "height": 720,
        }
    }

# Cung cấp trang đã đăng nhập cho ca kiểm thử.
@pytest.fixture
def auth_page(page: Page, base_url: str, admin_user: dict):
    """
    Đăng nhập và trả về trang đã xác thực.
    Các ca kiểm thử cần đăng nhập bắt đầu ở bảng tổng quan.
    """
    page.goto(f"{base_url}/login/")
    page.fill('input[name="username"]', admin_user["username"])
    page.fill('input[name="password"]', admin_user["password"])
    page.click('button[type="submit"]')
    page.wait_for_url(f"{base_url}/")
    return page
