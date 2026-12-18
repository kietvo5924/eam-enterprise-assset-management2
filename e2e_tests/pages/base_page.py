# Các thao tác trình duyệt dùng lại khi kiểm thử base.
from playwright.sync_api import Page, expect

class BasePage:
    # Khởi tạo BasePage từ page, base_url.
    def __init__(self, page: Page, base_url: str):
        self.page = page
        self.base_url = base_url

    # Chuyển tới địa chỉ cần kiểm tra.
    def navigate(self, path: str):
        self.page.goto(f"{self.base_url}{path}")

    # Đọc thông báo phản hồi trên màn hình.
    def get_toast(self, type="success"):
        # We look for elements containing the success or danger classes that our UI templates use
        if type == "success":
            return self.page.locator('.text-success').first
        return self.page.locator('.text-danger').first
