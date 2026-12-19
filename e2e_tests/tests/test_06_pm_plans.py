# Kiểm thử kế hoạch bảo trì định kỳ trên trình duyệt.
import re
import pytest
from playwright.sync_api import expect
from faker import Faker
from pages.pm_plans_page import PmPlansPage

fake = Faker()

# Chuẩn bị lịch bảo trì.
@pytest.fixture(scope="module")
def pm_data():
    return {
        "title": f"E2E PM {fake.word()}",
        "frequency": "MONTHS"
    }

# Kiểm tra cập nhật kế hoạch định kỳ.
def test_pm_plans_crud(auth_page, base_url, pm_data):
    page = PmPlansPage(auth_page, base_url)
    page.go_to()
    
    page.create_pm_plan(pm_data["title"], pm_data["frequency"])
    auth_page.wait_for_url(re.compile(r".*\/pm-plans\/.*"))
    page.switch_to_plans_view()
    
    # Kiểm tra kế hoạch bảo trì định kỳ đã xuất hiện
    expect(auth_page.locator(f'tr:has-text("{pm_data["title"]}")').first).to_be_visible()

    # Sửa kế hoạch bảo trì định kỳ
    page.edit_pm_plan(pm_data["title"], f"{pm_data['title']} Edited")
    auth_page.reload()
    page.switch_to_plans_view()
    
    expect(auth_page.locator(f'tr:has-text("{pm_data["title"]} Edited")').first).to_be_visible()

    # Xóa kế hoạch bảo trì định kỳ
    page.delete_pm_plan(f"{pm_data['title']} Edited")
    auth_page.reload()
    page.switch_to_plans_view()
    
    expect(auth_page.locator(f'tr:has-text("{pm_data["title"]} Edited")')).not_to_be_visible()
