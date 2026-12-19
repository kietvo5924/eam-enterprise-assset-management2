# Thao tác trình duyệt dùng lại khi kiểm thử phiếu công việc.
from playwright.sync_api import Page, expect
from .base_page import BasePage

class WorkOrdersPage(BasePage):
    # Khởi tạo WorkOrdersPage từ page, base_url.
    def __init__(self, page: Page, base_url: str):
        super().__init__(page, base_url)

    # Mở trang cần kiểm thử.
    def go_to(self):
        self.navigate("/work-orders/")

    # Tạo phiếu công việc.
    def create_work_order(self, title, asset_name, priority="HIGH"):
        self.page.evaluate('openWoModal()')
        expect(self.page.locator('#wo-modal')).to_be_visible()
        self.page.fill('#wo-title', title)
        
        # Chọn tài sản từ danh sách hoặc ô tìm kiếm
        # Tạm dùng danh sách chọn đơn giản, cần khớp cấu trúc DOM thực tế
        self.page.select_option('#wo-asset', index=1)
        self.page.select_option('#wo-priority', value=priority)
        
        self.page.click('#btn-save-wo')

    # Chuyển trạng thái phiếu.
    def change_status(self, title, new_status):
        row = self.page.locator(f'tr:has-text("{title}")').first
        # Nhấn nút sửa
        row.locator('button[title="Chỉnh sửa"]').click()
        
        expect(self.page.locator('#wo-modal')).to_be_visible()
        
        # Tùy giao diện, có thể đổi trạng thái bằng nút hoặc danh sách chọn
        # Ví dụ dùng nút chuyển trạng thái trực tiếp
        status_btn = self.page.locator(f'button:has-text("{new_status}")').first
        if status_btn.is_visible():
            status_btn.click()
        else:
            self.page.select_option('#wo-status', value=new_status)
            self.page.click('#btn-save-wo')
