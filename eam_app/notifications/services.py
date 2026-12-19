# Các thao tác nghiệp vụ về thông báo.
import logging
from django.utils import timezone
from django.db import models
from django.core.cache import cache
from django.contrib.auth import get_user_model
from notifications.models import Notification, NotificationPreference

logger = logging.getLogger(__name__)
User = get_user_model()


class NotificationRouter:
    """
    Role-Based Notification Router (Rule 3).
    Collects and filters recipients based on organizational roles and active status.
    """

    # Chỉ giữ tài khoản đang hoạt động.
    @staticmethod
    def filter_active_users(users_qs):
        """Ensure recipient accounts are active (Rule 3 & TC-EDGE-02)."""
        return [u for u in users_qs if getattr(u, 'status', 'ACTIVE') == 'ACTIVE' and getattr(u, 'is_active', True)]

    # Tra quản lý bảo trì.
    @staticmethod
    def get_maintenance_managers(tenant_id):
        """Find Maintenance Managers and supervisors in tenant."""
        users = User.all_objects.filter(
            tenant_id=tenant_id,
            status='ACTIVE'
        ).filter(
            models.Q(roles__permissions__id__in=['work_order:approve', 'maintenance:update']) |
            models.Q(roles__name__icontains='manager') |
            models.Q(roles__name__icontains='admin') |
            models.Q(is_superuser=True)
        ).distinct()
        return NotificationRouter.filter_active_users(users)

    # Tìm người phụ trách kho.
    @staticmethod
    def get_warehouse_keepers(tenant_id):
        """Find warehouse/inventory keepers in tenant."""
        users = User.all_objects.filter(
            tenant_id=tenant_id,
            status='ACTIVE'
        ).filter(
            models.Q(roles__permissions__id__in=['inventory:update', 'inventory:read']) |
            models.Q(roles__name__icontains='inventory') |
            models.Q(roles__name__icontains='warehouse') |
            models.Q(roles__name__icontains='admin') |
            models.Q(is_superuser=True)
        ).distinct()
        return NotificationRouter.filter_active_users(users)

    # Tìm quản trị viên và cán bộ tài chính của doanh nghiệp.
    @staticmethod
    def get_tenant_admins_and_finance(tenant_id):
        """Find Tenant Administrators and Finance Managers."""
        users = User.all_objects.filter(
            tenant_id=tenant_id,
            status='ACTIVE'
        ).filter(
            models.Q(roles__permissions__id__in=['tenant:admin', 'reports:read', 'finance:read']) |
            models.Q(roles__name__icontains='admin') |
            models.Q(roles__name__icontains='finance') |
            models.Q(is_superuser=True)
        ).distinct()
        return NotificationRouter.filter_active_users(users)


# Kiểm tra sự kiện trùng trước khi gửi.
# TRA CỨU | Kiểm tra trùng lặp trước khi gửi thông báo.
def check_and_apply_deduplication(tenant_id, event_type, entity_id, recipient_id, window_seconds=300):
    """
    Sliding-Window Deduplication (Rule 2).
    Unique key: notif_dedup:{tenant_id}:{event_type}:{entity_id}:{recipient_id}
    """
    if not entity_id or not recipient_id:
        return None, False

    clean_entity_str = str(entity_id)
    if ' ' in clean_entity_str or any(ord(c) > 127 for c in clean_entity_str):
        import hashlib
        clean_entity_str = hashlib.md5(clean_entity_str.encode('utf-8')).hexdigest()
    cache_key = f"notif_dedup:{tenant_id}:{event_type}:{clean_entity_str}:{recipient_id}"
    existing_notif_id = cache.get(cache_key)

    # Nếu đã có thông báo cùng khóa, kiểm tra bản ghi còn tồn tại trước khi dùng lại.
    if existing_notif_id:
        try:
            existing = Notification.all_objects.filter(id=existing_notif_id).first()
            if existing:
                existing.occurrence_count += 1
                existing.save(update_fields=['occurrence_count', 'updated_at'])
                logger.info(f"Deduplicated event {event_type} for recipient {recipient_id}. Count: {existing.occurrence_count}")
                return existing, True
        except Exception as e:
            logger.warning(f"Error updating deduplicated notification: {e}")

    return cache_key, False


# Tra người được ủy quyền khi người nhận vắng mặt.
def check_ooo_delegation(recipient, tenant_id):
    """
    Check Out-of-Office delegation status (Rule 5 & TC-OOO-01).
    """
    if not recipient:
        return None

    try:
        pref = NotificationPreference.all_objects.filter(
            user=recipient,
            tenant_id=tenant_id,
            is_out_of_office=True
        ).first()
        if pref and pref.delegated_to_user:
            delegate = pref.delegated_to_user
            if getattr(delegate, 'status', 'ACTIVE') == 'ACTIVE' and getattr(delegate, 'is_active', True):
                return delegate
    except Exception as e:
        logger.warning(f"Error checking OOO preference: {e}")

    return None


# Tạo thông báo cho người nhận.
# TRA CỨU | Gửi thông báo đến người nhận theo cấu hình.
def send_notification(
    recipient,
    title,
    message,
    link=None,
    tenant=None,
    sender=None,
    event_type='GENERAL',
    category='SYSTEM',
    severity='INFO',
    is_actionable=False,
    action_status='NOT_APPLICABLE',
    metadata=None,
    sla_minutes=None,
    async_channels=True
):
    """
    Safely creates a notification for a recipient in a multi-tenant environment.
    Supports in-place backward compatibility for all existing callers.
    """
    if not recipient:
        return None

    # Check recipient active status (TC-EDGE-02)
    if getattr(recipient, 'status', 'ACTIVE') != 'ACTIVE' or not getattr(recipient, 'is_active', True):
        logger.warning(f"Skipping notification '{title}' to inactive recipient {recipient}.")
        return None

    resolved_tenant = tenant or getattr(recipient, 'tenant', None)
    if not resolved_tenant:
        logger.warning(f"Cannot dispatch notification '{title}': recipient {recipient} has no tenant.")
        return None

    try:
        meta = metadata.copy() if isinstance(metadata, dict) else {}

        # Sender snapshots
        sender_name = sender.username if sender else ''
        sender_role = ''
        if sender and hasattr(sender, 'roles'):
            first_role = sender.roles.first()
            if first_role:
                sender_role = first_role.name

        # Calculate SLA escalation timestamp for CRITICAL or URGENT
        escalate_at = None
        if severity in ('CRITICAL', 'URGENT'):
            default_sla = sla_minutes if sla_minutes is not None else 20
            escalate_at = timezone.now() + timezone.timedelta(minutes=default_sla)

        notification = Notification.all_objects.create(
            tenant=resolved_tenant,
            recipient=recipient,
            sender=sender,
            sender_name_snapshot=sender_name,
            sender_role_snapshot=sender_role,
            event_type=event_type,
            category=category,
            severity=severity,
            title=title,
            message=message,
            link=link or '',
            metadata=meta,
            is_read=False,
            is_actionable=is_actionable,
            action_status=action_status if is_actionable else 'NOT_APPLICABLE',
            escalate_at=escalate_at
        )

        # Invalidate unread count cache
        cache_key = f"notif_unread_count:{resolved_tenant.id}:{recipient.id}"
        cache.delete(cache_key)

        logger.info(f"Dispatched notification {notification.id} to user {recipient.username}: '{title}' [{event_type}]")

        # Async FCM and Email dispatch via Celery
        if async_channels:
            try:
                from notifications.tasks import async_dispatch_notification_channels
                from django.db import transaction
                notif_id_str = str(notification.id)
                transaction.on_commit(lambda: async_dispatch_notification_channels.delay(notif_id_str))
            except Exception as ex:
                logger.debug(f"Celery dispatch queued inline or skipped in eager mode: {ex}")

        return notification
    except Exception as e:
        logger.error(f"Failed to dispatch notification '{title}' to {recipient}: {e}", exc_info=True)
        return None


# Chọn cách gửi tương ứng với sự kiện.
def dispatch_event_notification(
    event_type,
    tenant,
    entity_type,
    entity_id,
    recipients,
    title,
    message,
    link='',
    sender=None,
    category='SYSTEM',
    severity='INFO',
    is_actionable=False,
    sla_minutes=None,
    metadata=None,
    async_channels=True
):
    """
    Central Event Dispatcher:
    - Deduplicates sliding-window alerts
    - Dispatches to primary recipients
    - Handles Out-of-Office (OOO) delegation
    """
    if not recipients or not tenant:
        return []

    if not isinstance(recipients, (list, tuple, set)):
        recipients = [recipients]

    dispatched = []
    meta = metadata.copy() if isinstance(metadata, dict) else {}
    meta['entity_type'] = entity_type
    meta['entity_id'] = str(entity_id) if entity_id else ''

    for user in recipients:
        if not user or getattr(user, 'status', 'ACTIVE') != 'ACTIVE' or not getattr(user, 'is_active', True):
            continue

        # 1. Deduplication check (Rule 2)
        dedup_res, is_dup = check_and_apply_deduplication(
            tenant_id=tenant.id,
            event_type=event_type,
            entity_id=entity_id,
            recipient_id=user.id
        )
        if is_dup:
            dispatched.append(dedup_res)
            continue

        # 2. Check OOO delegation (Rule 5)
        delegated_user = check_ooo_delegation(user, tenant.id)

        # 3. Create primary notification
        notif = send_notification(
            recipient=user,
            title=title,
            message=message,
            link=link,
            tenant=tenant,
            sender=sender,
            event_type=event_type,
            category=category,
            severity=severity,
            is_actionable=is_actionable,
            action_status='PENDING' if is_actionable else 'NOT_APPLICABLE',
            metadata=meta,
            sla_minutes=sla_minutes,
            async_channels=async_channels
        )

        if notif:
            dispatched.append(notif)
            # Register deduplication cache key for 5 minutes (300s)
            if isinstance(dedup_res, str):
                cache.set(dedup_res, str(notif.id), timeout=300)

        # 4. If user is OOO, create forwarded notification for delegated user (Rule 5 & TC-OOO-01)
        if delegated_user and delegated_user.id != user.id:
            del_meta = meta.copy()
            del_meta['delegated_from_user_id'] = str(user.id)
            del_meta['delegated_from_username'] = user.username
            del_meta['delegation_reason'] = 'Out of Office'

            del_notif = send_notification(
                recipient=delegated_user,
                title=f"[Ủy quyền] {title}",
                message=f"(Chuyển tiếp từ {user.username} do vắng mặt) {message}",
                link=link,
                tenant=tenant,
                sender=sender,
                event_type='TASK_DELEGATED',
                category=category,
                severity=severity,
                is_actionable=is_actionable,
                action_status='PENDING' if is_actionable else 'NOT_APPLICABLE',
                metadata=del_meta,
                sla_minutes=sla_minutes,
                async_channels=async_channels
            )
            if del_notif:
                dispatched.append(del_notif)

    return dispatched


# -------------------------------------------------------------------------
# 15 Standard Event Triggers (Specification Matrix Section 3)
# -------------------------------------------------------------------------

# Báo cho người vừa được giao phiếu.
def notify_work_order_assigned(work_order, assignee=None, is_reassigned=False, sender=None):
    """Event 1: WO_ASSIGNED (Enriched with Spatial Location, Equipment & Floorplan Context)"""
    recipient = assignee or getattr(work_order, 'assigned_to', None)
    if not recipient:
        return None

    action_text = "tái phân công" if is_reassigned else "phân công"
    priority = getattr(work_order, 'priority', 'MEDIUM')
    is_urgent = priority in ('URGENT', 'CRITICAL')
    severity = 'URGENT' if is_urgent else 'INFO'

    # Spatial & Equipment Context
    asset = getattr(work_order, 'asset', None)
    asset_name = asset.name if asset else 'Chung'
    asset_qr = asset.qr_code if asset else ''
    
    # Zone & Location metadata
    zone_name = work_order.zone_id or (asset.zone_id if asset else '') or 'Khu vực Chung'
    floor_level = work_order.floor_level or (asset.floor_level if asset else 1)
    coords_x = work_order.coords_x or (asset.coords_x if asset else 0.0)
    coords_y = work_order.coords_y or (asset.coords_y if asset else 0.0)

    # Floorplan image lookup from Location model
    floorplan_image = ''
    has_floorplan = False
    loc_obj = getattr(asset, 'location', None)
    if not loc_obj and work_order.zone_id:
        from assets.models import Location
        loc_obj = Location.objects.filter(tenant=work_order.tenant, code=work_order.zone_id).first()
    if loc_obj:
        floorplan_image = loc_obj.floorplan_image or ''
        has_floorplan = bool(loc_obj.floorplan_image)
        if loc_obj.name:
            zone_name = f"{loc_obj.name} [{loc_obj.code or work_order.zone_id}]"

    # Deadline formatted
    deadline_str = work_order.deadline.strftime('%H:%M %d/%m/%Y') if getattr(work_order, 'deadline', None) else 'Trong ngày'

    # Title & Message with rich location details
    if is_urgent:
        title = f"🚨 [KHẨN CẤP] Phân công công việc: {work_order.title}"
    else:
        title = f"Phân công công việc: {work_order.title}"

    msg_lines = [
        f"Bạn đã được {action_text} thực hiện phiếu #{work_order.code}: {work_order.title} (Ưu tiên: {priority}).",
        f"📍 Vị trí: {zone_name} (Tầng {floor_level}) - Thiết bị: {asset_name} ({asset_qr or 'N/A'}).",
        f"⏱ Hạn hoàn thành: {deadline_str}."
    ]
    if coords_x or coords_y:
        msg_lines.append(f"🗺 Tọa độ mặt bằng: X={coords_x}m, Y={coords_y}m.")
    if getattr(work_order, 'is_crew_task', False):
        msg_lines.append("👥 Nhiệm vụ tổ đội (Crew Task): Vui lòng phối hợp cùng đồng đội phân công.")

    message = "\n".join(msg_lines)
    link = f"/portal/work-orders/{work_order.id}/"

    metadata = {
        'work_order_id': str(work_order.id),
        'work_order_code': work_order.code,
        'priority': priority,
        'asset_id': str(asset.id) if asset else None,
        'asset_name': asset_name,
        'asset_qr': asset_qr,
        'zone_id': work_order.zone_id or '',
        'zone_name': zone_name,
        'floor_level': floor_level,
        'coords_x': float(coords_x or 0.0),
        'coords_y': float(coords_y or 0.0),
        'has_floorplan': has_floorplan,
        'floorplan_image': floorplan_image,
        'is_crew_task': bool(getattr(work_order, 'is_crew_task', False)),
    }

    notifs = dispatch_event_notification(
        event_type='WO_ASSIGNED',
        tenant=work_order.tenant,
        entity_type='WorkOrder',
        entity_id=work_order.id,
        recipients=[recipient],
        title=title,
        message=message,
        link=link,
        sender=sender or getattr(work_order, 'created_by', None),
        category='WORK_ORDER',
        severity=severity,
        is_actionable=True,
        metadata=metadata
    )
    return notifs[0] if notifs else None


# Thông báo khi phiếu đổi trạng thái.
def notify_work_order_status_changed(work_order, old_status, new_status, actor=None):
    """Event 2: WO_STATUS_CHANGED"""
    recipients = []
    if work_order.assigned_to:
        recipients.append(work_order.assigned_to)
    if work_order.created_by and work_order.created_by not in recipients:
        recipients.append(work_order.created_by)

    title = f"Cập nhật trạng thái phiếu công việc: {work_order.title}"
    message = f"Phiếu công việc '{work_order.title}' đã chuyển trạng thái từ {old_status} sang {new_status}."
    link = f"/portal/work-orders/{work_order.id}/"

    return dispatch_event_notification(
        event_type='WO_STATUS_CHANGED',
        tenant=work_order.tenant,
        entity_type='WorkOrder',
        entity_id=work_order.id,
        recipients=recipients,
        title=title,
        message=message,
        link=link,
        sender=actor,
        category='WORK_ORDER',
        severity='INFO',
        is_actionable=False
    )


# Nhắc phiếu đã quá hạn.
def notify_work_order_overdue(work_order):
    """Event 3: WO_OVERDUE"""
    recipients = []
    if work_order.assigned_to:
        recipients.append(work_order.assigned_to)
    managers = NotificationRouter.get_maintenance_managers(work_order.tenant_id)
    recipients.extend([m for m in managers if m not in recipients])

    title = f"Phiếu công việc quá hạn: {work_order.title}"
    message = f"Phiếu công việc '{work_order.title}' đã vượt quá thời hạn cam kết xử lý ({work_order.deadline})."
    link = f"/portal/work-orders/{work_order.id}/"

    return dispatch_event_notification(
        event_type='WO_OVERDUE',
        tenant=work_order.tenant,
        entity_type='WorkOrder',
        entity_id=work_order.id,
        recipients=recipients,
        title=title,
        message=message,
        link=link,
        category='WORK_ORDER',
        severity='URGENT',
        is_actionable=True,
        sla_minutes=15
    )


# Thông báo có phiếu khẩn mới.
def notify_work_order_emergency_created(work_order, creator=None):
    """Event 4: WO_EMERGENCY_CREATED"""
    recipients = NotificationRouter.get_maintenance_managers(work_order.tenant_id)

    title = f"Sự cố khẩn cấp: {work_order.title}"
    message = f"Phát sinh phiếu công việc khẩn cấp (Dừng máy/Nguy cơ cao): '{work_order.title}'."
    link = f"/portal/work-orders/{work_order.id}/"

    return dispatch_event_notification(
        event_type='WO_EMERGENCY_CREATED',
        tenant=work_order.tenant,
        entity_type='WorkOrder',
        entity_id=work_order.id,
        recipients=recipients,
        title=title,
        message=message,
        link=link,
        sender=creator or getattr(work_order, 'created_by', None),
        category='WORK_ORDER',
        severity='CRITICAL',
        is_actionable=True,
        sla_minutes=15
    )


# Báo cấp phụ trách khi sự việc cần chuyển cấp.
def notify_escalation_alert(notification, original_wo=None):
    """Event 5: WO_ESCALATED"""
    managers = NotificationRouter.get_maintenance_managers(notification.tenant_id)
    title = f"Cảnh báo leo thang sự cố: {notification.title}"
    message = f"Sự cố nghiêm trọng '{notification.title}' chưa có kỹ thuật viên tiếp nhận quá thời hạn SLA."
    link = notification.link or (f"/portal/work-orders/{original_wo.id}/" if original_wo else "/portal/work-orders/")

    return dispatch_event_notification(
        event_type='WO_ESCALATED',
        tenant=notification.tenant,
        entity_type='Notification',
        entity_id=notification.id,
        recipients=managers,
        title=title,
        message=message,
        link=link,
        category='WORK_ORDER',
        severity='CRITICAL',
        is_actionable=True
    )


# Báo cho người nhận việc được ủy quyền.
def notify_task_delegated(work_order, original_assignee, delegated_user):
    """Event 6: TASK_DELEGATED (explicit trigger helper)"""
    title = f"Ủy quyền công việc: {work_order.title}"
    message = f"Bạn được ủy quyền thực hiện phiếu công việc '{work_order.title}' do {original_assignee.username} vắng mặt."
    link = f"/portal/work-orders/{work_order.id}/"

    return dispatch_event_notification(
        event_type='TASK_DELEGATED',
        tenant=work_order.tenant,
        entity_type='WorkOrder',
        entity_id=work_order.id,
        recipients=[delegated_user],
        title=title,
        message=message,
        link=link,
        category='WORK_ORDER',
        severity='INFO',
        is_actionable=True,
        metadata={'delegated_from': original_assignee.username}
    )


# Thông báo phiếu tạo từ lịch định kỳ.
def notify_pm_work_order_generated(pm_plan, work_order, asset=None):
    """Event 7: PM_SCHEDULE_TRIGGERED (backward-compatible signature)"""
    recipients = []
    if pm_plan.assignee:
        recipients.append(pm_plan.assignee)
    creator = getattr(pm_plan, 'created_by', None)
    if creator and creator not in recipients:
        recipients.append(creator)

    if not recipients:
        recipients = NotificationRouter.get_maintenance_managers(work_order.tenant_id)

    asset_name = asset.name if asset else (getattr(work_order.asset, 'name', 'Thiết bị') if getattr(work_order, 'asset', None) else 'Thiết bị')
    title = f"Phiếu bảo trì định kỳ: {work_order.title}"
    message = f"Phiếu công việc định kỳ '{work_order.title}' cho thiết bị '{asset_name}' đã được hệ thống tự động khởi tạo theo kế hoạch '{pm_plan.name}'."
    link = f"/portal/work-orders/{work_order.id}/"

    return dispatch_event_notification(
        event_type='PM_SCHEDULE_TRIGGERED',
        tenant=work_order.tenant,
        entity_type='PmPlan',
        entity_id=pm_plan.id,
        recipients=recipients,
        title=title,
        message=message,
        link=link,
        category='MAINTENANCE',
        severity='INFO',
        is_actionable=False
    )


# Nhắc trước hạn bảo trì.
def notify_pm_upcoming_reminder(pm_plan, due_date):
    """Event 8: PM_UPCOMING_REMINDER"""
    recipients = []
    if pm_plan.assignee:
        recipients.append(pm_plan.assignee)
    managers = NotificationRouter.get_maintenance_managers(pm_plan.tenant_id)
    recipients.extend([m for m in managers if m not in recipients])

    title = f"Nhắc nhở bảo trì định kỳ sắp đến hạn: {pm_plan.name}"
    message = f"Kế hoạch bảo trì '{pm_plan.name}' dự kiến đến hạn vào {due_date}. Vui lòng chuẩn bị vật tư và nhân sự."
    link = f"/portal/maintenance/pm-plans/{pm_plan.id}/"

    return dispatch_event_notification(
        event_type='PM_UPCOMING_REMINDER',
        tenant=pm_plan.tenant,
        entity_type='PmPlan',
        entity_id=pm_plan.id,
        recipients=recipients,
        title=title,
        message=message,
        link=link,
        category='MAINTENANCE',
        severity='INFO',
        is_actionable=False
    )


# Cảnh báo tồn kho phụ tùng thấp.
def notify_spare_part_low_stock(spare_part, threshold=10):
    """Event 9: SPARE_PART_LOW_STOCK (upgraded with Redis sliding-window dedup)"""
    if spare_part.quantity_in_stock is None:
        return []

    try:
        qty = float(spare_part.quantity_in_stock)
    except (ValueError, TypeError):
        return []

    if qty > threshold:
        return []

    recipients = NotificationRouter.get_warehouse_keepers(spare_part.tenant_id)
    if not recipients:
        recipients = NotificationRouter.get_maintenance_managers(spare_part.tenant_id)

    part_no = f" (Mã: {spare_part.part_number})" if getattr(spare_part, 'part_number', None) else ""
    title = f"Cảnh báo tồn kho thấp: {spare_part.name}"
    message = f"Vật tư '{spare_part.name}'{part_no} hiện chỉ còn {int(qty)} trong kho, chạm ngưỡng tối thiểu ({threshold}). Vui lòng lập kế hoạch nhập hàng."
    link = f"/portal/inventory/parts/{spare_part.id}/"

    dispatched = dispatch_event_notification(
        event_type='SPARE_PART_LOW_STOCK',
        tenant=spare_part.tenant,
        entity_type='SparePart',
        entity_id=spare_part.id,
        recipients=recipients,
        title=title,
        message=message,
        link=link,
        category='INVENTORY',
        severity='WARNING',
        is_actionable=True
    )
    # Deduplication suppression: return only newly created notifications
    return [n for n in dispatched if getattr(n, 'occurrence_count', 1) == 1]


# Thông báo yêu cầu cấp phụ tùng.
def notify_spare_part_requested(spare_part, work_order, quantity_requested, requester=None):
    """Event 10: SPARE_PART_REQUESTED"""
    keepers = NotificationRouter.get_warehouse_keepers(spare_part.tenant_id)
    title = f"Yêu cầu xuất kho vật tư: {spare_part.name}"
    message = f"Kỹ thuật viên yêu cầu xuất {quantity_requested} {spare_part.name} cho phiếu '{work_order.title}'."
    link = f"/portal/inventory/requests/{work_order.id}/"

    return dispatch_event_notification(
        event_type='SPARE_PART_REQUESTED',
        tenant=spare_part.tenant,
        entity_type='SparePart',
        entity_id=spare_part.id,
        recipients=keepers,
        title=title,
        message=message,
        link=link,
        sender=requester,
        category='INVENTORY',
        severity='INFO',
        is_actionable=True
    )


# Gửi cảnh báo số đo bất thường.
def notify_sensor_anomaly(asset, anomaly_type, metric_value, threshold_value, severity='CRITICAL', work_order=None, suggested_technician=None, alert_id=None, days_remaining=None, slope=None):
    """Event 11: SENSOR_ANOMALY_DETECTED"""
    tenant = getattr(asset, 'tenant', None)
    if tenant and not getattr(tenant, 'enable_ai_anomaly_detection', True):
        return []
    managers = NotificationRouter.get_maintenance_managers(asset.tenant_id)
    
    if severity == 'CRITICAL':
        title = f"KHẨN CẤP: Bất thường cảm biến tại {asset.name}"
        if work_order and getattr(work_order, 'assigned_to', None):
            assigned_name = work_order.assigned_to.get_full_name() or work_order.assigned_to.username
            message = (
                f"Phát hiện {anomaly_type} vượt ngưỡng nguy hiểm tại '{asset.name}': {metric_value} (Ngưỡng: {threshold_value}). "
                f"Đã tự động tạo phiếu {work_order.code} và điều phối tức thời qua Hungarian cho kỹ thuật viên {assigned_name}."
            )
        elif work_order:
            message = (
                f"Phát hiện {anomaly_type} vượt ngưỡng nguy hiểm tại '{asset.name}': {metric_value} (Ngưỡng: {threshold_value}). "
                f"Đã tự động tạo phiếu {work_order.code} (đang chờ phân công khẩn cấp)."
            )
        else:
            message = f"Cảm biến phát hiện {anomaly_type} bất thường tại thiết bị '{asset.name}': {metric_value} (Ngưỡng: {threshold_value})."
        
        sla_val = 15
        link = f"/portal/work-orders/?wo_id={work_order.id}" if work_order else f"/portal/assets/{asset.id}/"
    else:
        title = f"CẢNH BÁO HIGH: Bất thường cảm biến tại {asset.name}"
        tech_note = f" (Đề xuất phân công: {suggested_technician})" if suggested_technician else ""
        if work_order:
            message = (
                f"Cảnh báo {anomaly_type} tại '{asset.name}': {metric_value} (Ngưỡng: {threshold_value}). "
                f"Đã tạo bản thảo phiếu {work_order.code}{tech_note}."
            )
            link = f"/portal/work-orders/?wo_id={work_order.id}"
        else:
            message = (
                f"Cảnh báo {anomaly_type} tại '{asset.name}': Giá trị đo {metric_value} (Ngưỡng: {threshold_value}). "
                f"Bấm vào đây để mở biểu mẫu và tạo phiếu bảo trì với thông tin được điền sẵn{tech_note}."
            )
            import urllib.parse
            params = {
                'create_pm': '1',
                'asset_id': str(asset.id),
                'metric': str(anomaly_type),
                'val': str(metric_value),
                'threshold': str(threshold_value)
            }
            if alert_id:
                params['alert_id'] = str(alert_id)
            if days_remaining is not None:
                params['days_rem'] = str(days_remaining)
            if slope:
                params['slope'] = str(slope)
            if suggested_technician:
                params['suggested_tech'] = str(suggested_technician)
            
            link = f"/portal/work-orders/?{urllib.parse.urlencode(params)}"
        
        sla_val = 120

    dedup_entity_id = f"{work_order.id}:{anomaly_type}" if work_order else f"{asset.id}:{anomaly_type}"
    return dispatch_event_notification(
        event_type='SENSOR_ANOMALY_DETECTED',
        tenant=asset.tenant,
        entity_type='WorkOrder' if work_order else 'Asset',
        entity_id=dedup_entity_id,
        recipients=managers,
        title=title,
        message=message,
        link=link,
        category='WORK_ORDER' if (work_order or 'create_pm=1' in link) else 'ASSET',
        severity=severity,
        is_actionable=True,
        sla_minutes=sla_val
    )


# Báo thiết bị ngừng hoạt động.
def notify_asset_status_down(asset, reason=None, reporter=None):
    """Event 12: ASSET_STATUS_DOWN"""
    managers = NotificationRouter.get_maintenance_managers(asset.tenant_id)
    title = f"Thiết bị dừng máy: {asset.name}"
    reason_text = f" (Lý do: {reason})" if reason else ""
    message = f"Thiết bị '{asset.name}' đã chuyển sang trạng thái DỪNG MÁY (DOWN){reason_text}."
    link = f"/portal/assets/{asset.id}/"

    return dispatch_event_notification(
        event_type='ASSET_STATUS_DOWN',
        tenant=asset.tenant,
        entity_type='Asset',
        entity_id=asset.id,
        recipients=managers,
        title=title,
        message=message,
        link=link,
        sender=reporter,
        category='ASSET',
        severity='URGENT',
        is_actionable=True,
        sla_minutes=20
    )


# Cảnh báo vượt ngân sách.
def notify_budget_exceeded(tenant, department_name, current_spend, budget_limit):
    """Event 13: BUDGET_THRESHOLD_EXCEEDED"""
    admins = NotificationRouter.get_tenant_admins_and_finance(tenant.id)
    title = f"Cảnh báo vượt ngưỡng ngân sách: {department_name}"
    message = f"Chi phí bảo trì thực tế ({current_spend:,.0f}) đã vượt ngưỡng định mức ngân sách quy định ({budget_limit:,.0f})."
    link = "/portal/reports/costs/"

    return dispatch_event_notification(
        event_type='BUDGET_THRESHOLD_EXCEEDED',
        tenant=tenant,
        entity_type='Budget',
        entity_id=department_name,
        recipients=admins,
        title=title,
        message=message,
        link=link,
        category='FINANCE',
        severity='WARNING',
        is_actionable=False
    )


# Báo người dùng đã nhận lời mời.
def notify_user_invitation_accepted(new_user, invited_by=None):
    """Event 14: USER_INVITATION_ACCEPTED"""
    recipients = []
    if invited_by and getattr(invited_by, 'status', 'ACTIVE') == 'ACTIVE':
        recipients.append(invited_by)
    admins = NotificationRouter.get_tenant_admins_and_finance(new_user.tenant_id)
    recipients.extend([a for a in admins if a not in recipients])

    title = "Thành viên mới gia nhập tổ chức"
    message = f"Người dùng '{new_user.username}' đã chấp nhận lời mời và kích hoạt thành công tài khoản thành viên."
    link = "/portal/admin/users/"

    return dispatch_event_notification(
        event_type='USER_INVITATION_ACCEPTED',
        tenant=new_user.tenant,
        entity_type='User',
        entity_id=new_user.id,
        recipients=recipients,
        title=title,
        message=message,
        link=link,
        category='SYSTEM',
        severity='INFO',
        is_actionable=False
    )


# Thông báo lịch bảo trì hệ thống.
def notify_system_maintenance(title, message, scheduled_time=None):
    """Event 15: SYSTEM_MAINTENANCE_ALERT"""
    from core.models import Tenant
    all_tenants = Tenant.objects.filter(status='ACTIVE')
    dispatched = []

    time_str = f" lúc {scheduled_time}" if scheduled_time else ""
    full_msg = f"Kế hoạch bảo trì hệ thống máy chủ{time_str}: {message}"

    for t in all_tenants:
        admins = NotificationRouter.get_tenant_admins_and_finance(t.id)
        if not admins:
            admins = NotificationRouter.get_maintenance_managers(t.id)
        if not admins:
            admins = NotificationRouter.filter_active_users(User.all_objects.filter(tenant_id=t.id, status='ACTIVE'))

        if admins:
            res = dispatch_event_notification(
                event_type='SYSTEM_MAINTENANCE_ALERT',
                tenant=t,
                entity_type='System',
                entity_id='MAINTENANCE',
                recipients=admins,
                title=f"[Hệ Thống] {title}",
                message=full_msg,
                link="/portal/announcements/",
                category='SYSTEM',
                severity='WARNING',
                is_actionable=False
            )
            dispatched.extend(res)

    return dispatched


# Thông báo ca trực vừa được phân.
def notify_technician_shift_assigned(schedule, actor=None, is_update=False):
    """Event 16: SCHEDULE_ASSIGNED / SCHEDULE_UPDATED (Workforce Shift & Duty Zone Assignment)"""
    recipient = getattr(schedule, 'user', None)
    if not recipient:
        return None

    tenant = schedule.tenant
    work_date = schedule.work_date
    date_str = work_date.strftime('%d/%m/%Y')
    status = schedule.status
    shift_tmpl = getattr(schedule, 'shift_template', None)

    # Resolve Duty Zone & Floorplan Metadata
    duty_zone_code = schedule.duty_zone_id or ''
    duty_zone_name = 'Chốt trực chưa phân định'
    floorplan_image = ''
    has_floorplan = False
    center_x = 0.0
    center_y = 0.0
    floor_level = 1
    zone_type = 'STANDARD'

    if duty_zone_code:
        from assets.models import Location
        loc_obj = Location.objects.filter(tenant=tenant, code=duty_zone_code, is_active=True).first()
        if not loc_obj:
            try:
                import uuid
                loc_obj = Location.objects.filter(tenant=tenant, id=uuid.UUID(duty_zone_code)).first()
            except Exception:
                loc_obj = None
        if loc_obj:
            duty_zone_name = loc_obj.name
            duty_zone_code = loc_obj.code or duty_zone_code
            floorplan_image = loc_obj.floorplan_image or ''
            has_floorplan = bool(loc_obj.floorplan_image)
            center_x = float(loc_obj.center_x or 0.0)
            center_y = float(loc_obj.center_y or 0.0)
            floor_level = loc_obj.floor_level or 1
            zone_type = loc_obj.zone_type

    if status == 'ON_DUTY':
        shift_name = shift_tmpl.name if shift_tmpl else 'Ca làm việc'
        time_start = shift_tmpl.start_time.strftime('%H:%M') if shift_tmpl and shift_tmpl.start_time else ''
        time_end = shift_tmpl.end_time.strftime('%H:%M') if shift_tmpl and shift_tmpl.end_time else ''
        time_range = f"{time_start} - {time_end}" if time_start and time_end else "Cả ca"

        action_str = "Cập nhật ca trực" if is_update else "Phân công ca trực mới"
        title = f"{action_str}: {shift_name} ({date_str})"
        msg_lines = [
            f"Bạn đã được phân công {shift_name} ({time_range}) ngày {date_str}.",
            f"📍 Chốt trực phân xưởng: {duty_zone_name} [{duty_zone_code}] (Tầng {floor_level})."
        ]
        if has_floorplan:
            msg_lines.append("🗺 Đã có sơ đồ mặt bằng chi tiết của phân xưởng trên ứng dụng di động.")
        msg_lines.append("Vui lòng kiểm tra nhiệm vụ và có mặt đúng giờ nhận ca.")
        message = "\n".join(msg_lines)
        event_type = 'SCHEDULE_UPDATED' if is_update else 'SCHEDULE_ASSIGNED'
    elif status == 'OFF':
        title = f"Cập nhật ca trực: Nghỉ ca ngày {date_str}"
        message = f"Lịch trực ngày {date_str} của bạn đã được cập nhật thành: Nghỉ ca (OFF)."
        event_type = 'SCHEDULE_UPDATED'
    elif status == 'LEAVE':
        title = f"Cập nhật ca trực: Nghỉ phép ngày {date_str}"
        message = f"Lịch trực ngày {date_str} của bạn đã được ghi nhận: Nghỉ phép (LEAVE)."
        event_type = 'SCHEDULE_UPDATED'
    else:
        title = f"Cập nhật lịch trực: Ngày {date_str}"
        message = f"Lịch trực ngày {date_str} của bạn có thay đổi trạng thái: {status}."
        event_type = 'SCHEDULE_UPDATED'

    link = f"/portal/workforce-tools/?tab=roster"

    metadata = {
        'schedule_id': str(schedule.id),
        'work_date': work_date.isoformat(),
        'status': status,
        'shift_name': shift_tmpl.name if shift_tmpl else '',
        'shift_code': shift_tmpl.code if shift_tmpl else '',
        'duty_zone_id': duty_zone_code,
        'duty_zone_name': duty_zone_name,
        'floor_level': floor_level,
        'center_x': center_x,
        'center_y': center_y,
        'zone_type': zone_type,
        'has_floorplan': has_floorplan,
        'floorplan_image': floorplan_image,
    }

    notifs = dispatch_event_notification(
        event_type=event_type,
        tenant=tenant,
        entity_type='TechnicianSchedule',
        entity_id=schedule.id,
        recipients=[recipient],
        title=title,
        message=message,
        link=link,
        sender=actor,
        category='WORKFORCE',
        severity='INFO',
        is_actionable=False,
        metadata=metadata
    )
    return notifs[0] if notifs else None


# Báo phiếu bắt đầu thực hiện.
def notify_work_order_started(work_order, technician=None, sender=None):
    """Event 17: WO_STARTED (Informs Supervisor & Creator when Tech begins execution and snaps coords)"""
    tenant = work_order.tenant
    asset = work_order.asset
    tech_user = technician or work_order.assigned_to
    tech_name = getattr(tech_user, 'full_name', '') or getattr(tech_user, 'username', 'KTV') if tech_user else 'KTV'
    asset_name = asset.name if asset else 'Thiết bị'
    zone_name = work_order.zone_id or (asset.zone_id if asset else 'Chung')

    recipients = []
    if work_order.created_by and work_order.created_by != tech_user:
        recipients.append(work_order.created_by)
    managers = NotificationRouter.get_maintenance_managers(tenant.id)
    for m in managers:
        if m not in recipients and m != tech_user:
            recipients.append(m)

    if not recipients:
        return []

    title = f"KTV bắt đầu xử lý phiếu: #{work_order.code}"
    coords_text = f" (X={work_order.coords_x}m, Y={work_order.coords_y}m)" if work_order.coords_x or work_order.coords_y else ""
    message = (
        f"Kỹ thuật viên {tech_name} đã bắt đầu xử lý phiếu #{work_order.code} ({work_order.title}) "
        f"tại {asset_name} - Phân xưởng {zone_name}{coords_text}. "
        f"Tọa độ KTV đã được snap vào vị trí máy móc."
    )
    link = f"/portal/work-orders/{work_order.id}/"

    return dispatch_event_notification(
        event_type='WO_STARTED',
        tenant=tenant,
        entity_type='WorkOrder',
        entity_id=work_order.id,
        recipients=recipients,
        title=title,
        message=message,
        link=link,
        sender=tech_user,
        category='WORK_ORDER',
        severity='INFO',
        is_actionable=False
    )


# Báo phiếu đã hoàn thành.
def notify_work_order_completed(work_order, technician=None, sender=None):
    """Event 18: WO_COMPLETED (Informs Supervisor & Creator when WO is completed and Tech returns to Duty Zone)"""
    tenant = work_order.tenant
    asset = work_order.asset
    tech_user = technician or work_order.assigned_to
    tech_name = getattr(tech_user, 'full_name', '') or getattr(tech_user, 'username', 'KTV') if tech_user else 'KTV'

    duty_zone_info = ""
    if tech_user and hasattr(tech_user, 'technician_profile'):
        tp = tech_user.technician_profile
        if tp.zone_id:
            duty_zone_info = f" KTV đã trở về chốt trực ca [{tp.zone_id}] và sẵn sàng nhận việc."

    recipients = []
    if work_order.created_by and work_order.created_by != tech_user:
        recipients.append(work_order.created_by)
    managers = NotificationRouter.get_maintenance_managers(tenant.id)
    for m in managers:
        if m not in recipients and m != tech_user:
            recipients.append(m)

    if not recipients:
        return []

    title = f"Hoàn thành phiếu công việc: #{work_order.code}"
    message = (
        f"Kỹ thuật viên {tech_name} đã hoàn thành phiếu #{work_order.code} ({work_order.title})."
        f"{duty_zone_info}"
    )
    link = f"/portal/work-orders/{work_order.id}/"

    return dispatch_event_notification(
        event_type='WO_COMPLETED',
        tenant=tenant,
        entity_type='WorkOrder',
        entity_id=work_order.id,
        recipients=recipients,
        title=title,
        message=message,
        link=link,
        sender=tech_user,
        category='WORK_ORDER',
        severity='INFO',
        is_actionable=False
    )


# Chuyển báo cáo sự cố đến người phụ trách.
def notify_work_order_incident_reported(work_order, technician, incident_description, proposed_action='CORE_REPLACEMENT', priority='HIGH'):
    """
    Event: WO_INCIDENT_REPORTED (Field incident anomaly reported by technician requiring supervisor review & Follow-up Work Order)
    """
    import urllib.parse
    tenant = work_order.tenant
    asset = work_order.asset
    tech_user = technician or work_order.assigned_to
    tech_name = getattr(tech_user, 'full_name', '') or getattr(tech_user, 'username', 'KTV') if tech_user else 'KTV'

    recipients = list(NotificationRouter.get_maintenance_managers(tenant.id))
    if work_order.created_by and work_order.created_by not in recipients and work_order.created_by != tech_user:
        recipients.append(work_order.created_by)

    if not recipients:
        return []

    asset_name = asset.name if asset else "Thiết bị"
    title = f"Phát sinh sự cố: {asset_name} cần đại tu"
    message = (
        f"Kỹ thuật viên {tech_name} báo cáo sự cố tại phiếu {work_order.code} ({work_order.title}): {incident_description}"
    )
    # Keep the full report in message. URL-encoded Vietnamese can exceed link's 500 characters.
    link = '/portal/work-orders/?' + urllib.parse.urlencode({
        'create_followup': 1, 'parent_id': work_order.id, 'asset_id': work_order.asset_id,
        'action': proposed_action, 'priority': priority,
    })

    return dispatch_event_notification(
        event_type='WO_INCIDENT_REPORTED',
        tenant=tenant,
        entity_type='WorkOrder',
        entity_id=work_order.id,
        recipients=recipients,
        title=title,
        message=message,
        link=link,
        sender=tech_user,
        category='WORK_ORDER',
        severity='URGENT',
        is_actionable=True
    )


# Chuyển yêu cầu phân công lại cho người có quyền xử lý.
def notify_work_order_reassignment_requested(work_order, technician, reason):
    """
    Event: WO_REASSIGNMENT_REQUESTED (Technician requests work order reassignment with reason)
    """
    tenant = work_order.tenant
    tech_user = technician or work_order.assigned_to
    tech_name = getattr(tech_user, 'full_name', '') or getattr(tech_user, 'username', 'KTV') if tech_user else 'KTV'

    recipients = list(NotificationRouter.get_maintenance_managers(tenant.id))
    if work_order.created_by and work_order.created_by not in recipients and work_order.created_by != tech_user:
        recipients.append(work_order.created_by)

    if not recipients:
        return []

    title = f"Yêu cầu phân công lại: #{work_order.code}"
    message = (
        f"Kỹ thuật viên {tech_name} yêu cầu phân công lại phiếu #{work_order.code} ({work_order.title}). Lý do: {reason}"
    )
    link = f"/portal/work-orders/?reassign_wo={work_order.id}&ref_code={work_order.code}"

    return dispatch_event_notification(
        event_type='WO_REASSIGNMENT_REQUESTED',
        tenant=tenant,
        entity_type='WorkOrder',
        entity_id=work_order.id,
        recipients=recipients,
        title=title,
        message=message,
        link=link,
        sender=tech_user,
        category='WORK_ORDER',
        severity='WARNING',
        is_actionable=True
    )



