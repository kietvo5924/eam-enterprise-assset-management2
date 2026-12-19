# Tiếp nhận yêu cầu và trả kết quả về thông báo.
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.db.models import Case, When, Value
from django.utils import timezone

from assets.views import success_response
from notifications.models import Notification, NotificationPreference, DevicePushToken
from notifications.serializers import (
    NotificationSerializer,
    NotificationPreferenceSerializer,
    DevicePushTokenSerializer
)


# Lọc theo tính năng được bật cho doanh nghiệp.
def apply_ai_toggles_filter(qs, tenant):
    """
    Ẩn thông báo của các giải thuật AI đang tạm tắt theo cài đặt của tổ chức (Tenant).
    """
    if not tenant:
        return qs
    excluded_events = []
    if not getattr(tenant, 'enable_ai_anomaly_detection', True):
        excluded_events.append('SENSOR_ANOMALY_DETECTED')
    if excluded_events:
        qs = qs.exclude(event_type__in=excluded_events)
    return qs


# TRA CỨU | API danh sách thông báo.
class NotificationListView(APIView):
    """
    List notifications for authenticated user with multi-tenant isolation,
    filtering by read status, actionable status, category, severity, and pagination.
    Anti-IDOR: Scoped exclusively to request.user within the active tenant.
    """
    permission_classes = [IsAuthenticated]

    # Đọc dữ liệu qua NotificationListView (truy vấn Notification).
    def get(self, request):
        tenant = getattr(request.user, 'tenant', None)
        qs = Notification.objects.filter(
            recipient=request.user,
            is_deleted=False
        )
        if tenant:
            qs = qs.filter(tenant=tenant)
        qs = apply_ai_toggles_filter(qs, tenant)

        # Filter by read status
        unread_only = request.query_params.get('unread_only', '').strip().lower() in ('true', '1')
        is_read_param = request.query_params.get('is_read', '').strip().lower()
        if unread_only or is_read_param in ('false', '0'):
            qs = qs.filter(is_read=False)
        elif is_read_param in ('true', '1'):
            qs = qs.filter(is_read=True)

        # Filter by actionable status (Rule 7)
        is_actionable_param = request.query_params.get('is_actionable', '').strip().lower()
        if is_actionable_param in ('true', '1'):
            qs = qs.filter(is_actionable=True)
        elif is_actionable_param in ('false', '0'):
            qs = qs.filter(is_actionable=False)

        action_status_param = request.query_params.get('action_status', '').strip().upper()
        if action_status_param:
            qs = qs.filter(action_status=action_status_param)

        # Filter by category (single or comma-separated)
        category_param = request.query_params.get('category', '').strip().upper()
        if category_param:
            categories = [c.strip() for c in category_param.split(',') if c.strip()]
            if len(categories) == 1:
                qs = qs.filter(category=categories[0])
            elif len(categories) > 1:
                qs = qs.filter(category__in=categories)

        # Filter by severity (single or comma-separated)
        severity_param = request.query_params.get('severity', '').strip().upper()
        if severity_param:
            severities = [s.strip() for s in severity_param.split(',') if s.strip()]
            if len(severities) == 1:
                qs = qs.filter(severity=severities[0])
            elif len(severities) > 1:
                qs = qs.filter(severity__in=severities)

        # Filter by event_type (single or comma-separated)
        event_type_param = request.query_params.get('event_type', '').strip()
        if event_type_param:
            events = [e.strip() for e in event_type_param.split(',') if e.strip()]
            if len(events) == 1:
                qs = qs.filter(event_type=events[0])
            elif len(events) > 1:
                qs = qs.filter(event_type__in=events)

        # Calculate unread count for badge indicators (honoring tenant & AI toggles)
        unread_qs = Notification.objects.filter(
            recipient=request.user,
            is_read=False,
            is_deleted=False
        )
        if tenant:
            unread_qs = unread_qs.filter(tenant=tenant)
        unread_qs = apply_ai_toggles_filter(unread_qs, tenant)
        unread_count = unread_qs.count()

        # Phân trang
        try:
            page = max(0, int(request.query_params.get('page', 0)))
            size = max(1, int(request.query_params.get('size', 20)))
        except (ValueError, TypeError):
            page = 0
            size = 20

        total_elements = qs.count()
        total_pages = (total_elements + size - 1) // size if size > 0 else 1
        is_last = (page + 1) >= total_pages or total_elements == 0

        start = page * size
        end = start + size
        # Future-dated demo records must not displace newly delivered notifications.
        paged_items = qs.order_by(
            Case(When(created_at__gt=timezone.now(), then=Value(1)), default=Value(0)),
            '-created_at', '-id',
        )[start:end]

        serializer = NotificationSerializer(paged_items, many=True)
        return success_response({
            "content": serializer.data,
            "unread_count": unread_count,
            "unreadCount": unread_count,
            "totalElements": total_elements,
            "totalPages": total_pages,
            "page": page,
            "size": size,
            "last": is_last
        })


# TRA CỨU | API đếm thông báo chưa đọc.
class NotificationUnreadCountView(APIView):
    """
    Lightweight polling endpoint returning unread count and critical alert indicator.
    """
    permission_classes = [IsAuthenticated]

    # Đọc dữ liệu qua NotificationUnreadCountView (truy vấn Notification).
    def get(self, request):
        tenant = getattr(request.user, 'tenant', None)
        base_qs = Notification.objects.filter(
            recipient=request.user,
            is_read=False,
            is_deleted=False
        )
        if tenant:
            base_qs = base_qs.filter(tenant=tenant)
        base_qs = apply_ai_toggles_filter(base_qs, tenant)

        unread_count = base_qs.count()
        has_critical = base_qs.filter(severity='CRITICAL').exists()

        return success_response({
            "unread_count": unread_count,
            "unreadCount": unread_count,
            "has_critical": has_critical
        })


class NotificationMarkAsReadView(APIView):
    """
    Mark a single notification as read by ID.
    Anti-IDOR: Rejects requests if notification does not belong to request.user (returns 404).
    """
    permission_classes = [IsAuthenticated]

    # Tiếp nhận và xử lý dữ liệu gửi lên qua NotificationMarkAsReadView.
    @transaction.atomic
    def post(self, request, notification_id):
        tenant = getattr(request.user, 'tenant', None)
        lookup = {'id': notification_id, 'recipient': request.user}
        if tenant:
            lookup['tenant'] = tenant

        notification = get_object_or_404(Notification, **lookup)
        notification.mark_as_read(save=True)
        serializer = NotificationSerializer(notification)
        return success_response(serializer.data, message="Notification marked as read")


class NotificationMarkAllAsReadView(APIView):
    """
    Mark all unread notifications of the currently authenticated user as read.
    Optionally filters by category in request body.
    """
    permission_classes = [IsAuthenticated]

    # Tiếp nhận và xử lý dữ liệu gửi lên qua NotificationMarkAllAsReadView (truy vấn Notification).
    @transaction.atomic
    def post(self, request):
        tenant = getattr(request.user, 'tenant', None)
        qs = Notification.objects.filter(
            recipient=request.user,
            is_read=False,
            is_deleted=False
        )
        if tenant:
            qs = qs.filter(tenant=tenant)

        category = request.data.get('category') if isinstance(request.data, dict) else None
        if category:
            qs = qs.filter(category=category.strip().upper())

        updated_count = qs.update(is_read=True, read_at=timezone.now())

        return success_response({
            "updated_count": updated_count,
            "updatedCount": updated_count
        }, message="All notifications marked as read")


class NotificationResolveActionView(APIView):
    """
    Resolve or update actionable notification state (Rule 7).
    """
    permission_classes = [IsAuthenticated]

    # Tiếp nhận và xử lý dữ liệu gửi lên qua NotificationResolveActionView.
    @transaction.atomic
    def post(self, request, notification_id):
        tenant = getattr(request.user, 'tenant', None)
        lookup = {'id': notification_id, 'recipient': request.user}
        if tenant:
            lookup['tenant'] = tenant

        notification = get_object_or_404(Notification, **lookup)
        status_to_set = request.data.get('action_status', 'RESOLVED').strip().upper()
        if status_to_set not in ('PENDING', 'RESOLVED', 'EXPIRED'):
            status_to_set = 'RESOLVED'

        notification.resolve_action(status=status_to_set, save=True)
        serializer = NotificationSerializer(notification)
        return success_response(serializer.data, message=f"Action marked as {status_to_set}")


class NotificationDeleteView(APIView):
    """
    Soft-delete a notification (Rule 4).
    Anti-IDOR: Rejects requests if notification does not belong to request.user.
    """
    permission_classes = [IsAuthenticated]

    # Xử lý yêu cầu xóa qua NotificationDeleteView.
    @transaction.atomic
    def delete(self, request, notification_id):
        tenant = getattr(request.user, 'tenant', None)
        lookup = {'id': notification_id, 'recipient': request.user}
        if tenant:
            lookup['tenant'] = tenant

        notification = get_object_or_404(Notification, **lookup)
        notification.is_deleted = True
        notification.save(update_fields=['is_deleted'])
        return success_response({"success": True}, message="Notification deleted")


class NotificationPreferenceView(APIView):
    """
    Get or update user delivery channel preferences and OOO delegation (Rule 5).
    """
    permission_classes = [IsAuthenticated]

    # Đọc dữ liệu qua NotificationPreferenceView (truy vấn NotificationPreference).
    def get(self, request):
        tenant = getattr(request.user, 'tenant', None)
        pref, _ = NotificationPreference.objects.get_or_create(
            user=request.user,
            tenant=tenant,
            category='ALL'
        )
        serializer = NotificationPreferenceSerializer(pref)
        return success_response(serializer.data)

    # Cập nhật bản ghi qua NotificationPreferenceView (truy vấn NotificationPreference).
    @transaction.atomic
    def put(self, request):
        tenant = getattr(request.user, 'tenant', None)
        pref, _ = NotificationPreference.objects.get_or_create(
            user=request.user,
            tenant=tenant,
            category='ALL'
        )

        data = request.data or {}
        if 'in_app_enabled' in data:
            pref.in_app_enabled = bool(data['in_app_enabled'])
        if 'email_enabled' in data:
            pref.email_enabled = bool(data['email_enabled'])
        if 'push_enabled' in data:
            pref.push_enabled = bool(data['push_enabled'])
        if 'quiet_hours_start' in data:
            pref.quiet_hours_start = data['quiet_hours_start'] or None
        if 'quiet_hours_end' in data:
            pref.quiet_hours_end = data['quiet_hours_end'] or None
        if 'is_out_of_office' in data:
            pref.is_out_of_office = bool(data['is_out_of_office'])
        if 'delegated_to_user' in data:
            del_id = data['delegated_to_user']
            if del_id:
                pref.delegated_to_user_id = del_id
            else:
                pref.delegated_to_user = None

        pref.save()
        serializer = NotificationPreferenceSerializer(pref)
        return success_response(serializer.data, message="Notification preferences updated")


# TRA CỨU | API đăng ký thiết bị nhận thông báo đẩy.
class DevicePushTokenView(APIView):
    """
    Register or refresh a mobile FCM / APNs device push token (Section 4.1 C & 4.2).
    """
    permission_classes = [IsAuthenticated]

    # Tiếp nhận và xử lý dữ liệu gửi lên qua DevicePushTokenView (truy vấn DevicePushToken).
    @transaction.atomic
    def post(self, request):
        token = request.data.get('device_token', '').strip()
        device_type = request.data.get('device_type', 'ANDROID').strip().upper()

        if not token:
            return success_response({"success": False, "error": "device_token is required"}, message="Missing device token")

        tenant = getattr(request.user, 'tenant', None)
        token_obj, created = DevicePushToken.all_objects.update_or_create(
            user=request.user,
            device_token=token,
            defaults={
                'tenant': tenant,
                'device_type': device_type if device_type in ('ANDROID', 'IOS', 'WEB') else 'ANDROID',
                'is_active': True
            }
        )

        serializer = DevicePushTokenSerializer(token_obj)
        return success_response(serializer.data, message="Device registered successfully")
