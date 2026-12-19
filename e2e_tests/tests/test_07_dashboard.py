# Kiểm thử bảng tổng quan KPI trên trình duyệt.
import pytest
from playwright.sync_api import expect
from pages.dashboard_page import DashboardPage

# Kiểm tra các thành phần của trang tổng quan.
def test_dashboard_elements(auth_page, base_url):
    page = DashboardPage(auth_page, base_url)
    page.go_to()
    
    # Chờ tải bảng tổng quan
    expect(auth_page.locator("h3").filter(has_text="Work Order Trends")).to_be_visible()
    
    # Kiểm tra thẻ KPI và biểu đồ
    # Kiểm tra bố cục giao diện và vùng vẽ biểu đồ
    page.verify_kpis_visible()
    page.verify_chart_visible()
