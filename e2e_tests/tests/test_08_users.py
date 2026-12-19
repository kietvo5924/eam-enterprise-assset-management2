# Kiểm thử người dùng trên trình duyệt.
import re
import pytest
from playwright.sync_api import expect
from faker import Faker
from pages.users_page import UsersPage

fake = Faker()

# Chuẩn bị hồ sơ người dùng.
@pytest.fixture(scope="module")
def user_data():
    return {
        "username": f"e2e_user_{fake.user_name()}",
        "email": f"e2e_{fake.email()}",
        "password": "Password123!",
        "username_edited": f"e2e_user_edited_{fake.user_name()}",
        "email_edited": f"e2e_edited_{fake.email()}"
    }

# Kiểm tra quản lý tài khoản.
def test_users_crud(auth_page, base_url, user_data):
    users_page = UsersPage(auth_page, base_url)
    users_page.go_to()
    
    # Tạo người dùng
    users_page.open_create_modal()
    users_page.fill_user_form(
        user_data["username"], 
        user_data["email"], 
        user_data["password"], 
        "ACTIVE"
    )
    users_page.submit_form()
    
    # Chờ tải lại trang
    auth_page.wait_for_url(re.compile(r".*\/users\/.*"))
    
    # Kiểm tra người dùng vừa tạo
    users_page.verify_user_exists(user_data["username"])
    users_page.verify_user_status(user_data["username"], "ACTIVE")
    
    # Sửa người dùng
    users_page.edit_user(
        user_data["username"], 
        user_data["username_edited"], 
        user_data["email_edited"]
    )
    
    # Chờ tải lại trang
    auth_page.wait_for_url(re.compile(r".*\/users\/.*"))
    
    # Kiểm tra người dùng sau khi sửa
    users_page.verify_user_exists(user_data["username_edited"])
    
    # Vô hiệu hóa người dùng
    users_page.disable_user(user_data["username_edited"])
    
    # Chờ tải lại
    auth_page.wait_for_url(re.compile(r".*\/users\/.*"))
    
    # Kiểm tra tài khoản đã bị vô hiệu hóa
    users_page.verify_user_status(user_data["username_edited"], "INACTIVE")
