# Thao tác trình duyệt dùng lại khi kiểm thử bảng tổng quan KPI.
from playwright.sync_api import Page, expect
from .base_page import BasePage

class DashboardPage(BasePage):
    # Khởi tạo DashboardPage từ page, base_url.
    def __init__(self, page: Page, base_url: str):
        super().__init__(page, base_url)

    # Mở trang cần kiểm thử.
    def go_to(self):
        self.navigate("/")

    # Kiểm tra các chỉ số tổng hợp đã xuất hiện.
    def verify_kpis_visible(self):
        expect(self.page.locator('h3:has-text("Work Order Trends")')).to_be_visible(timeout=5000)
        
    # Kiểm tra vùng biểu đồ đã hiển thị.
    def verify_chart_visible(self):
        expect(self.page.locator('svg').first).to_be_visible()
