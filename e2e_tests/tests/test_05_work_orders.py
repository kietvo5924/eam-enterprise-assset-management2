# Kiểm thử phiếu công việc trên trình duyệt.
import re
import pytest
from playwright.sync_api import expect
from faker import Faker
from pages.work_orders_page import WorkOrdersPage
from pages.assets_page import AssetsPage

fake = Faker()

# Chuẩn bị phiếu công việc.
@pytest.fixture(scope="module")
def wo_data():
    return {
        "title": f"E2E WO {fake.word()}",
        "asset": "E2E Asset", # Dùng giá trị có sẵn hoặc nhập trực tiếp
        "priority": "HIGH",
        "new_status": "IN_PROGRESS"
    }

# Kiểm tra vòng đời của phiếu công việc.
def test_work_order_crud_and_lifecycle(auth_page, base_url, wo_data):
    page = WorkOrdersPage(auth_page, base_url)
    page.go_to()
    
    page.create_work_order(wo_data["title"], "E2E Asset", wo_data["priority"])
    auth_page.wait_for_url(re.compile(r".*\/work-orders\/.*"))
    
    # Kiểm tra phiếu công việc đã có trong bảng
    expect(auth_page.locator(f'tr:has-text("{wo_data["title"]}")').first).to_be_visible()
    
    # Chuyển sang trạng thái đang thực hiện IN_PROGRESS
    page.change_status(wo_data["title"], wo_data["new_status"])
    auth_page.wait_for_url(re.compile(r".*\/work-orders\/.*"))
    
    # Kiểm tra nhãn trạng thái mới
    row = auth_page.locator(f'tr:has-text("{wo_data["title"]}")').first
    expect(row.locator('td:nth-child(4)')).to_have_text(wo_data["new_status"])
