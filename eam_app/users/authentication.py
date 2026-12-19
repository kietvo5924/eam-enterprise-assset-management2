# Xác minh người gửi yêu cầu.
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.views import TokenObtainPairView
from rest_framework.response import Response
from rest_framework import status

# TRA CỨU | Đăng nhập API. Kiểm tra tài khoản và tạo thông tin trả về cho ứng dụng.
class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    # Kiểm tra tính hợp lệ giữa các trường dữ liệu.
    def validate(self, attrs):
        # Ghi đè validate để giữ cách đăng nhập như phiên bản Java
        username = attrs.get(self.username_field)
        password = attrs.get('password')

        from users.models import User
        
        # Bản Java lần lượt tìm người dùng trong từng doanh nghiệp.
        # Trong Django, truy vấn all_objects để tìm tài khoản trước khi biết doanh nghiệp
        user = User.all_objects.filter(username=username).first()
        
        if user and user.check_password(password):
            tenant = user.tenant
            if tenant.status == 'INACTIVE':
                return {'error': 'Organization account is currently locked or inactive'}
            if user.status == 'INACTIVE':
                return {'error': 'User account is inactive'}
            
            # Tạo mã xác thực
            refresh = self.get_token(user)
            access_token = refresh.access_token
            
            # Vai trò và quyền hạn
            roles_str = ",".join(user.roles.values_list('name', flat=True))
            perms_set = set()
            for role in user.roles.prefetch_related('permissions').all():
                for perm in role.permissions.all():
                    perms_set.add(perm.id)
            perms_str = ",".join(perms_set)
            
            return {
                'token': str(access_token),
                'refreshToken': str(refresh),
                'tenantId': str(tenant.id),
                'roles': roles_str,
                'permissions': perms_str,
                'user': {
                    'id': str(user.id),
                    'username': user.username,
                    'email': user.email,
                    'roles': roles_str,
                }
            }
        
        return {'error': 'Account does not exist' if not user else 'Incorrect password'}

    # Tạo mã xác thực cho tài khoản.
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token['tenantId'] = str(user.tenant_id)
        token['username'] = user.username
        token['userId'] = str(user.id)
        return token

class CustomTokenObtainPairView(TokenObtainPairView):
    serializer_class = CustomTokenObtainPairSerializer

    # Tiếp nhận và xử lý dữ liệu gửi lên qua CustomTokenObtainPairView.
    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=False)
        
        data = serializer.validated_data
        
        if data and 'error' in data:
            return Response({
                "success": False,
                "message": data['error'],
                "data": None
            }, status=status.HTTP_200_OK) # Bản Java thường trả mã 200 và đặt lỗi trong ApiResponse
            
        if data is None:
             return Response({
                "success": False,
                "message": "Account does not exist",
                "data": None
            }, status=status.HTTP_200_OK)
            
        return Response({
            "success": True,
            "message": "Success",
            "data": data
        }, status=status.HTTP_200_OK)

from rest_framework_simplejwt.views import TokenRefreshView
from rest_framework_simplejwt.exceptions import TokenError, InvalidToken

class CustomTokenRefreshView(TokenRefreshView):
    # Tiếp nhận và xử lý dữ liệu gửi lên qua CustomTokenRefreshView.
    def post(self, request, *args, **kwargs):
        # Chấp nhận cả 'refreshToken' của Flutter và 'refresh' của SimpleJWT
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        if 'refreshToken' in data and 'refresh' not in data:
            data['refresh'] = data['refreshToken']
        
        serializer = self.get_serializer(data=data)
        try:
            serializer.is_valid(raise_exception=True)
        except TokenError as e:
            raise InvalidToken(e.args[0])
            
        res_data = serializer.validated_data
        if 'access' in res_data:
            res_data['token'] = res_data['access']
        if 'refresh' in res_data and 'refreshToken' not in res_data:
            res_data['refreshToken'] = res_data['refresh']
        elif 'refreshToken' not in res_data:
            res_data['refreshToken'] = data.get('refresh') or data.get('refreshToken')
            
        return Response(res_data, status=status.HTTP_200_OK)
