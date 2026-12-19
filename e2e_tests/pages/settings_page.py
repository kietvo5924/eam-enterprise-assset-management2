# Thao tác trình duyệt dùng lại khi kiểm thử cài đặt hệ thống.
from playwright.sync_api import Page, expect
from .base_page import BasePage

class SettingsPage(BasePage):
    # Khởi tạo SettingsPage từ page, base_url.
    def __init__(self, page: Page, base_url: str):
        super().__init__(page, base_url)

    # Mở trang cần kiểm thử.
    def go_to(self):
        self.navigate("/settings/")

    # Lưu thay đổi cấu hình.
    def update_settings(self, name, timezone, logo_url=None):
        self.page.fill('input[name="name"]', name)
        self.page.select_option('select[name="timezone"]', value=timezone)
        if logo_url is not None:
            self.page.fill('input[name="logoUrl"]', logo_url)
        self.page.click('#save-btn')
        
    # Chờ giao diện xác nhận thao tác thành công.
    def wait_for_success(self):
        expect(self.page.locator('#settings-message').filter(has_text="Settings updated successfully!")).to_be_visible()
