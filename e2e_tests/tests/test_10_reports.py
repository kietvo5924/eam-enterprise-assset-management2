# Kiểm thử báo cáo trên trình duyệt.
import pytest
from pages.reports_page import ReportsPage

# Kiểm tra mở báo cáo.
def test_reports_view(auth_page, base_url):
    reports_page = ReportsPage(auth_page, base_url)
    reports_page.go_to()
    
    # Kiểm tra trang và các khung biểu đồ đã hiển thị
    reports_page.verify_page_loads()
