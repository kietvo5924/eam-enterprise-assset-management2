# Kiểm thử nhật ký thao tác trên trình duyệt.
import pytest
from playwright.sync_api import expect
from pages.audit_logs_page import AuditLogsPage

# Kiểm tra tra cứu nhật ký.
def test_audit_logs_view(auth_page, base_url):
    page = AuditLogsPage(auth_page, base_url)
    page.go_to()
    
    # Kiểm tra trang tải thành công
    page.verify_page_loads()
    
    # Kiểm tra bảng nhật ký xuất hiện
    page.verify_logs_present()
