# Kiểm thử đăng nhập và đăng xuất trên trình duyệt.
import pytest
from playwright.sync_api import expect
from pages.auth_page import AuthPage

# Kiểm tra đăng nhập thành công.
def test_login_success(page, base_url, admin_user):
    auth_page = AuthPage(page, base_url)
    auth_page.login(admin_user["username"], admin_user["password"])
    
    # Chờ chuyển tới bảng tổng quan
    page.wait_for_url(f"{base_url}/")
    
    # Verify Dashboard elements (look for the "Chào buổi sáng" text or the sidebar Dashboard item)
    expect(page.locator("h1").filter(has_text="Chào buổi sáng")).to_be_visible()
    
# Kiểm tra từ chối thông tin đăng nhập sai.
def test_login_failure(page, base_url):
    auth_page = AuthPage(page, base_url)
    auth_page.login("wronguser", "wrongpass")
    
    # Tìm thông báo lỗi
    # Django hiển thị thông báo. Kiểm tra trình duyệt có ở lại trang đăng nhập không.
    expect(page).to_have_url(f"{base_url}/login/")

# Kiểm tra đăng xuất.
def test_logout(page, base_url, admin_user):
    auth_page = AuthPage(page, base_url)
    auth_page.login(admin_user["username"], admin_user["password"])
    page.wait_for_url(f"{base_url}/")
    
    # Mở trình đơn tài khoản
    page.locator('#user-menu-btn').first.click()
    # Nhấn đăng xuất
    auth_page.logout()
    
    # Kiểm tra chuyển về trang đăng nhập
    page.wait_for_url(f"{base_url}/login/")
