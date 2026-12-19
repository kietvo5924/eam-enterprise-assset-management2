# Ghi nhận hoặc tra cứu lịch sử thao tác.
from core.audit_context import set_current_user_id, clear_current_user_id

class AuditMiddleware:
    # Khởi tạo AuditMiddleware từ get_response.
    def __init__(self, get_response):
        self.get_response = get_response

    # Xử lý yêu cầu trước và sau khi gọi tầng tiếp theo.
    def __call__(self, request):
        user_id = 'system'
        
        # Xác thực bằng phiên đăng nhập
        if hasattr(request, 'user') and request.user.is_authenticated:
            user_id = str(request.user.id)
        else:
            # Kiểm tra mã JWT
            auth_header = request.headers.get('Authorization')
            if auth_header and auth_header.startswith('Bearer '):
                token = auth_header.split(' ')[1]
                try:
                    from rest_framework_simplejwt.tokens import AccessToken
                    access_token = AccessToken(token)
                    # Trường USER_ID_CLAIM được cấu hình là 'sub' để chứa tên đăng nhập.
                    # Mã JWT có thể không chứa UUID người dùng.
                    # Đối chiếu cách gán username và sub trong authentication.py.
                    # Dùng tên đăng nhập làm user_id trong nhật ký thao tác.
                    # Bản Java chuyển mã người dùng thành chuỗi bằng getId().toString().
                    user_id = access_token.get('userId', 'system')
                except Exception:
                    pass

        set_current_user_id(user_id)
        
        response = self.get_response(request)
        
        clear_current_user_id()
        return response
