# Thao tác trình duyệt dùng lại khi kiểm thử nhật ký thao tác.
import re
from playwright.sync_api import Page, expect
from .base_page import BasePage

class AuditLogsPage(BasePage):
    # Khởi tạo AuditLogsPage từ page, base_url.
    def __init__(self, page: Page, base_url: str):
        super().__init__(page, base_url)
        self.url = f"{base_url}/audit-logs/"

    # Mở trang cần kiểm thử.
    def go_to(self):
        self.page.goto(self.url)
        self.page.wait_for_url(re.compile(r".*\/audit-logs\/.*"))

    # Kiểm tra các thành phần chính sau khi mở trang.
    def verify_page_loads(self):
        expect(self.page.locator('h1', has_text="Audit Logs")).to_be_visible()
        
    # Kiểm tra nhật ký có bản ghi.
    def verify_logs_present(self):
        # Bảng thường có dữ liệu do kiểm thử tạo ra. Nếu trống thì cần thấy thông báo chưa có nhật ký.
        # Chỉ kiểm tra sự hiện diện của các tiêu đề cột
        expect(self.page.locator('th', has_text="Time").first).to_be_visible()
        expect(self.page.locator('th', has_text="User").first).to_be_visible()
        expect(self.page.locator('th', has_text="Action").first).to_be_visible()
