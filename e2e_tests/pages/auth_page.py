# Thao tác trình duyệt dùng lại khi kiểm thử đăng nhập và đăng xuất.
from playwright.sync_api import Page, expect
from .base_page import BasePage

class AuthPage(BasePage):
    # Khởi tạo AuthPage từ page, base_url.
    def __init__(self, page: Page, base_url: str):
        super().__init__(page, base_url)

    # Gửi thông tin đăng nhập.
    def login(self, username, password):
        self.navigate("/login/")
        self.page.fill('input[name="username"]', username)
        self.page.fill('input[name="password"]', password)
        self.page.click('button[type="submit"]')

    # Kết thúc phiên hiện tại.
    def logout(self):
        self.page.click('button:has-text("Logout")')
