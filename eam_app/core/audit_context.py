# Theo dõi người thao tác trong phạm vi yêu cầu.
import threading

_thread_local = threading.local()

# Gắn người thao tác vào ngữ cảnh ghi nhật ký.
def set_current_user_id(user_id):
    _thread_local.user_id = user_id

# Lấy mã người đang thao tác.
def get_current_user_id():
    return getattr(_thread_local, 'user_id', None)

# Xóa thông tin người thao tác khi kết thúc xử lý.
def clear_current_user_id():
    if hasattr(_thread_local, 'user_id'):
        del _thread_local.user_id
