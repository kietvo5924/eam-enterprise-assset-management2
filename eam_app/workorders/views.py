# Tiếp nhận yêu cầu và trả kết quả về phiếu công việc.
import logging
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView
from django.utils import timezone
from decimal import Decimal
from django.shortcuts import get_object_or_404
from django.core.exceptions import ValidationError
from rest_framework.exceptions import NotFound
from django.db import transaction, models
from workorders.models import WorkOrder

logger = logging.getLogger(__name__)
from workorders.serializers import (
    WorkOrderSerializer, WorkOrderCreateSerializer,
    WorkOrderAssignSerializer, WorkOrderStatusUpdateSerializer,
    WorkOrderRequestReassignmentSerializer,
    WorkOrderAutoAssignPreviewRequestSerializer,
    WorkOrderAutoAssignApplyRequestSerializer,
    WorkOrderGAAutoAssignInitiateRequestSerializer,
    WorkOrderGAApplyRequestSerializer,
    WorkOrderAlgorithmReadinessRequestSerializer
)
from algorithms.hungarian.service import HungarianAssignmentService, ConcurrencyConflictError
from algorithms.genetic.service import GASchedulingService
from workorders.models import GAOptimizationJob
from users.models import User
from users.permissions import HasPermission
from rest_framework.permissions import IsAuthenticated
from assets.views import success_response

# TRA CỨU | API danh sách và tạo phiếu công việc. Tìm select_for_update để xem cách khóa dòng tồn kho.
class WorkOrderListView(APIView):
    permission_classes = [IsAuthenticated]
    
    # Đọc dữ liệu qua WorkOrderListView (truy vấn WorkOrder).
    def get(self, request):
        if not HasPermission('work_order:read')().has_permission(request, self):
            self.permission_denied(request)
            
        wos = WorkOrder.objects.all().order_by('-created_at')
        tenant = getattr(request.user, 'tenant', None)
        if tenant:
            wos = wos.filter(tenant=tenant)
            
        can_view_all = request.user.is_superuser or HasPermission('work_order:reassign')().has_permission(request, self) or HasPermission('system:admin')().has_permission(request, self)
        if not can_view_all:
            wos = wos.filter(models.Q(assigned_to=request.user) | models.Q(created_by=request.user))

        assigned_to_param = request.query_params.get('assignedTo') or request.query_params.get('assignee') or request.query_params.get('assigned_to')
        if assigned_to_param:
            if assigned_to_param in ('me', 'my', '@me'):
                wos = wos.filter(assigned_to=request.user)
            else:
                wos = wos.filter(models.Q(assigned_to__username=assigned_to_param) | models.Q(assigned_to__id=assigned_to_param))
        
        try:
            page = int(request.query_params.get('page', 0))
            size = int(request.query_params.get('size', 20))
        except ValueError:
            page = 0
            size = 20
            
        start = page * size
        end = start + size
        
        total_elements = wos.count()
        total_pages = (total_elements + size - 1) // size if size > 0 else 1
        is_last = (page + 1) >= total_pages or total_elements == 0

        serializer = WorkOrderSerializer(wos[start:end], many=True)
        return success_response({
            "content": serializer.data,
            "totalElements": total_elements,
            "totalPages": total_pages,
            "page": page,
            "size": size,
            "last": is_last
        })
        
    # Tiếp nhận và xử lý dữ liệu gửi lên qua WorkOrderListView (truy vấn Asset, WorkOrder, WorkOrderChecklistItem).
    @transaction.atomic
    def post(self, request):
        if not HasPermission('work_order:create')().has_permission(request, self):
            self.permission_denied(request)
            
        serializer = WorkOrderCreateSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)
        data = serializer.validated_data
        
        priority = data['priority']
        deadline = data.get('deadline')
        if not deadline:
            now_dt = timezone.now()
            from datetime import timedelta
            if priority == 'URGENT':
                deadline = now_dt + timedelta(hours=2)
            elif priority == 'HIGH':
                deadline = now_dt + timedelta(hours=4)
            elif priority == 'LOW':
                deadline = now_dt + timedelta(hours=72)
            else:  # MEDIUM
                deadline = now_dt + timedelta(hours=24)

        from assets.models import Asset
        asset_obj = Asset.objects.filter(id=data['assetId']).first()
        if not asset_obj:
            raise ValidationError({'assetId': 'Tài sản không tồn tại hoặc không thuộc tổ chức của bạn.'})

        coords_x = float(asset_obj.coords_x) if asset_obj.coords_x is not None else 0.0
        coords_y = float(asset_obj.coords_y) if asset_obj.coords_y is not None else 0.0
        floor_level = int(asset_obj.floor_level) if asset_obj.floor_level is not None else 1
        zone_id = asset_obj.zone_id if asset_obj.zone_id else ''

        wo = WorkOrder.objects.create(
            asset_id=data['assetId'],
            title=data['title'],
            description=data.get('description'),
            priority=priority,
            deadline=deadline,
            estimated_duration_minutes=data.get('estimatedDurationMinutes'),
            parent_id_id=data.get('parentId'),
            source_reference=data.get('sourceReference'),
            status='CREATED',
            coords_x=coords_x,
            coords_y=coords_y,
            floor_level=floor_level,
            zone_id=zone_id,
            required_skill=data.get('requiredSkill', 'GENERAL') or 'GENERAL',
            incident_location_id=data.get('incidentLocationId'),
            maintenance_window_start=data.get('maintenanceWindowStart'),
            maintenance_window_end=data.get('maintenanceWindowEnd'),
            maintenance_action=data.get('maintenanceAction', 'GENERAL'),
            severity_level=data.get('severityLevel'),
            marginal_boundary_warning=data.get('marginalBoundaryWarning', False),
            decision_path_explanation=data.get('decisionPathExplanation'),
            override_reason=data.get('overrideReason'),
        )
        
        # Lưu danh sách kiểm tra
        from workorders.models import WorkOrderChecklistItem, WorkOrderMaterial
        from assets.models import SparePart
        from algorithms.decision_tree_hsm import DecisionTreeChecklistEngine
        from algorithms.decision_tree_hsm.constants import (
            STAGE_DIAGNOSIS, STAGE_STAGING_PARTS,
            STAGE_OVERHAUL_EXECUTION, STAGE_TRIAL_ACCEPTANCE
        )
        
        checklists = data.get('checklists', [])
        if checklists:
            for pc in checklists:
                WorkOrderChecklistItem.objects.create(
                    work_order=wo,
                    item_name=pc.get('itemName') or pc.get('item_name'),
                    input_type=pc.get('inputType') or pc.get('input_type') or 'PASS_FAIL',
                    expected_value=pc.get('expectedValue') or pc.get('expected_value'),
                    is_mandatory=pc.get('isMandatory') if 'isMandatory' in pc else pc.get('is_mandatory', False),
                    stage=pc.get('stage'),
                    is_completed=False
                )

        # Đảm bảo phiếu đại tu CORE_REPLACEMENT luôn có đủ 4 giai đoạn chuẩn
        is_overhaul = (wo.maintenance_action == 'CORE_REPLACEMENT' or wo.severity_level == 'CRITICAL_OVERHAUL')
        if is_overhaul:
            required_stages = {STAGE_DIAGNOSIS, STAGE_STAGING_PARTS, STAGE_OVERHAUL_EXECUTION, STAGE_TRIAL_ACCEPTANCE}
            existing_stages = set(wo.checklists.values_list('stage', flat=True))
            if not checklists:
                DecisionTreeChecklistEngine.apply_overhaul_checklist(wo, user=request.user)
            elif (required_stages - existing_stages):
                templates = DecisionTreeChecklistEngine.get_overhaul_checklist_templates(asset_obj)
                for t in templates:
                    if not wo.checklists.filter(stage=t['stage']).exists():
                        WorkOrderChecklistItem.objects.create(
                            work_order=wo,
                            item_name=t['itemName'],
                            input_type=t['inputType'],
                            expected_value=t['expectedValue'],
                            is_mandatory=t['isMandatory'],
                            stage=t['stage'],
                            is_completed=False
                        )

        # Audit trail nếu người dùng ghi nhận overrideReason
        if data.get('overrideReason'):
            DecisionTreeChecklistEngine.record_override(
                work_order=wo,
                user=request.user,
                original_severity='CRITICAL_OVERHAUL' if wo.severity_level != 'CRITICAL_OVERHAUL' else 'NORMAL_MAINTENANCE',
                assigned_severity=wo.severity_level or 'NORMAL_MAINTENANCE',
                override_reason=data['overrideReason']
            )
            
        # Khóa dòng bằng select_for_update khi lưu vật tư và trừ tồn kho để tránh cập nhật đồng thời
        materials = data.get('materials', [])
        for pm in materials:
            part_id = pm.get('sparePartId')
            # Khóa dòng phụ tùng trước khi thay đổi số tồn. Lọc theo doanh nghiệp của phiếu.
            part = SparePart.objects.select_for_update().filter(id=part_id, tenant_id=wo.tenant_id).first()
            if not part:
                raise ValidationError(f"Phụ tùng/vật tư không tồn tại trong kho của tổ chức: {part_id}")
            from decimal import Decimal
            req_qty = pm.get('quantity')
            if req_qty is None:
                raise ValidationError(f"Số lượng yêu cầu cho vật tư {part.name} không được để trống.")
            try:
                dec_qty = Decimal(str(req_qty))
            except Exception:
                raise ValidationError(f"Số lượng yêu cầu không hợp lệ: {req_qty}")
            if dec_qty <= Decimal('0'):
                raise ValidationError(f"Số lượng yêu cầu cho vật tư {part.name} phải lớn hơn 0.")
            unit_cost = part.unit_cost or Decimal('0.00')
            mat_cost = (dec_qty * unit_cost).quantize(Decimal('0.01'))
            if part.quantity_in_stock is not None:
                if part.quantity_in_stock < dec_qty:
                    raise ValidationError(f"Không đủ số lượng trong kho cho vật tư: {part.name} (Tồn hiện tại: {part.quantity_in_stock}, Yêu cầu: {dec_qty})")
                part.quantity_in_stock -= dec_qty
                part.save()
                from notifications.services import notify_spare_part_low_stock
                notify_spare_part_low_stock(part)
                
            WorkOrderMaterial.objects.create(
                work_order=wo,
                spare_part=part,
                quantity=dec_qty,
                actual_cost=mat_cost
            )

            # Tạo StockTransaction ISSUE tương ứng (chống trừ kho mà không ghi nhận sổ kế toán vật tư)
            from assets.models import StockTransaction
            cost_center_str = wo.incident_location.name if wo.incident_location else (wo.asset.location.name if wo.asset and wo.asset.location else '')
            StockTransaction.all_objects.create(
                tenant=wo.tenant,
                spare_part=part,
                work_order=wo,
                transaction_type='ISSUE',
                quantity=dec_qty,
                unit_price=unit_cost,
                total_amount=mat_cost,
                cost_center_snapshot=cost_center_str,
                issue_date=timezone.now(),
                is_variance_adjustment=False
            )

        # Khởi tạo vendor_cost nếu có chi phí nhà cung cấp khi tạo phiếu
        if 'vendorCost' in data and data['vendorCost'] is not None:
            from workorders.models import WorkOrderCost
            WorkOrderCost.objects.update_or_create(
                work_order=wo,
                tenant=wo.tenant,
                defaults={'vendor_cost': data['vendorCost']}
            )
        
        # Mô phỏng sự kiện bất đồng bộ
        import logging
        logger = logging.getLogger(__name__)
        logger.info(f"[KAFKA MOCK] workorder.events - WorkOrderCreatedEvent: wo_id={wo.id}")
        
        return success_response(WorkOrderSerializer(wo).data)

# TRA CỨU | API chi tiết phiếu công việc. Tìm RETURN để xem phần hoàn kho khi thay đổi vật tư.
class WorkOrderDetailView(APIView):
    permission_classes = [IsAuthenticated]
    
    # Đọc dữ liệu qua WorkOrderDetailView (truy vấn WorkOrder).
    def get(self, request, wo_id):
        if not HasPermission('work_order:read')().has_permission(request, self):
            self.permission_denied(request)
            
        try:
            wo = WorkOrder.objects.get(id=wo_id)
        except WorkOrder.DoesNotExist:
            raise NotFound("Work Order not found")
            
        return success_response(WorkOrderSerializer(wo).data)
        
    # Cập nhật bản ghi qua WorkOrderDetailView (truy vấn WorkOrder, WorkOrderChecklistItem, SparePart).
    @transaction.atomic
    def put(self, request, wo_id):
        if not HasPermission('work_order:update')().has_permission(request, self):
            self.permission_denied(request)
            
        try:
            wo = WorkOrder.objects.get(id=wo_id)
        except WorkOrder.DoesNotExist:
            raise NotFound("Work Order not found")
            
        if wo.status not in ['CREATED', 'ASSIGNED']:
            raise ValidationError('Cannot edit a Work Order that is in progress, completed or canceled')
            
        serializer = WorkOrderCreateSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)
        data = serializer.validated_data
        
        wo.asset_id = data['assetId']
        wo.title = data['title']
        wo.description = data.get('description')
        wo.priority = data['priority']
        wo.deadline = data.get('deadline')
        wo.estimated_duration_minutes = data.get('estimatedDurationMinutes')
        wo.save()
        
        from workorders.models import WorkOrderChecklistItem, WorkOrderMaterial
        from assets.models import SparePart
        
        # Cập nhật danh sách kiểm tra
        if 'checklists' in data:
            wo.checklists.all().delete()
            for pc in data['checklists']:
                WorkOrderChecklistItem.objects.create(
                    work_order=wo,
                    item_name=pc.get('itemName'),
                    input_type=pc.get('inputType', 'PASS_FAIL'),
                    expected_value=pc.get('expectedValue'),
                    is_mandatory=pc.get('isMandatory', False),
                    is_completed=False
                )
                
        # Cập nhật vật tư
        if 'materials' in data:
            from decimal import Decimal
            from assets.models import StockTransaction
            cost_center_str = wo.incident_location.name if wo.incident_location else (wo.asset.location.name if wo.asset and wo.asset.location else '')
            # Hoàn kho vật tư cũ và ghi giao dịch RETURN sao cho gọi lại không hoàn trùng
            from workorders.services import WorkOrderTransitionService
            WorkOrderTransitionService.restore_work_order_inventory(wo)
            wo.materials.all().delete()
            
            # Lưu danh sách vật tư mới
            for pm in data['materials']:
                part_id = pm.get('sparePartId')
                part = SparePart.objects.select_for_update().filter(id=part_id, tenant_id=wo.tenant_id).first()
                if not part:
                    raise ValidationError(f"Phụ tùng/vật tư không tồn tại trong kho của tổ chức: {part_id}")
                req_qty_raw = pm.get('quantity')
                if req_qty_raw is None:
                    raise ValidationError(f"Số lượng yêu cầu cho vật tư {part.name} không được để trống.")
                try:
                    req_qty = Decimal(str(req_qty_raw))
                except Exception:
                    raise ValidationError(f"Số lượng yêu cầu không hợp lệ: {req_qty_raw}")
                if req_qty <= Decimal('0'):
                    raise ValidationError(f"Số lượng yêu cầu cho vật tư {part.name} phải lớn hơn 0.")
                new_u_cost = part.unit_cost or Decimal('0.00')
                new_mat_cost = (req_qty * new_u_cost).quantize(Decimal('0.01'))
                if part.quantity_in_stock is not None:
                    if part.quantity_in_stock < req_qty:
                        raise ValidationError(f"Không đủ số lượng trong kho cho vật tư: {part.name}")
                    part.quantity_in_stock -= req_qty
                    part.save()
                    from notifications.services import notify_spare_part_low_stock
                    notify_spare_part_low_stock(part)
                    
                WorkOrderMaterial.objects.create(
                    work_order=wo,
                    spare_part=part,
                    quantity=req_qty,
                    actual_cost=new_mat_cost
                )
                StockTransaction.all_objects.create(
                    tenant=wo.tenant,
                    spare_part=part,
                    work_order=wo,
                    transaction_type='ISSUE',
                    quantity=req_qty,
                    unit_price=new_u_cost,
                    total_amount=new_mat_cost,
                    cost_center_snapshot=cost_center_str,
                    issue_date=timezone.now(),
                    is_variance_adjustment=False
                )

        if 'vendorCost' in data and data['vendorCost'] is not None:
            from workorders.models import WorkOrderCost
            WorkOrderCost.objects.update_or_create(
                work_order=wo,
                tenant=wo.tenant,
                defaults={'vendor_cost': data['vendorCost']}
            )
        
        return success_response(WorkOrderSerializer(wo).data)
        
    # Xử lý yêu cầu xóa qua WorkOrderDetailView (truy vấn WorkOrder).
    @transaction.atomic
    def delete(self, request, wo_id):
        if not HasPermission('work_order:delete')().has_permission(request, self):
            self.permission_denied(request)
            
        try:
            wo = WorkOrder.objects.get(id=wo_id)
        except WorkOrder.DoesNotExist:
            raise NotFound("Work Order not found")
            
        if wo.status not in ['CREATED', 'ASSIGNED']:
            raise ValidationError('Only CREATED or ASSIGNED Work Orders can be deleted')
            
        # Hoàn kho và hủy đặt dụng cụ
        from workorders.services import WorkOrderTransitionService
        WorkOrderTransitionService.restore_work_order_inventory(wo)
        WorkOrderTransitionService.cancel_work_order_reservations(wo)
            
        wo.delete()
        return success_response(None)

# TRA CỨU | API phân công kỹ thuật viên cho phiếu công việc.
class WorkOrderAssignView(APIView):
    permission_classes = [IsAuthenticated]
    
    # Cập nhật bản ghi qua WorkOrderAssignView (truy vấn WorkOrder, User).
    @transaction.atomic
    def put(self, request, wo_id):
        if not HasPermission('work_order:update')().has_permission(request, self):
            self.permission_denied(request)
            
        try:
            wo = WorkOrder.objects.get(id=wo_id)
        except WorkOrder.DoesNotExist:
            raise NotFound("Work Order not found")
            
        if wo.status in ['COMPLETED', 'CANCELLED']:
            raise ValidationError('Cannot reassign a completed or canceled work order')
            
        serializer = WorkOrderAssignSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)
            
        assignee_id = serializer.validated_data['assignedTo']
        try:
            assignee = User.objects.get(id=assignee_id)
        except User.DoesNotExist:
            raise ValidationError("Assignee not found")
            
        is_reassigned = wo.assigned_to is not None
        wo.assigned_to = assignee
        wo.assigned_at = timezone.now()
        
        if is_reassigned and wo.status == 'IN_PROGRESS':
            wo.status = 'ASSIGNED'
            wo.actual_start_time = None
        elif wo.status == 'CREATED':
            wo.status = 'ASSIGNED'
            
        wo.save()
        
        # Gửi thông báo cho người được phân công
        from notifications.services import notify_work_order_assigned
        notify_work_order_assigned(wo, assignee=assignee, is_reassigned=is_reassigned)

        # Mô phỏng sự kiện bất đồng bộ
        import logging
        logger = logging.getLogger(__name__)
        event_type = "work_order.reassigned" if is_reassigned else "work_order.assigned"
        logger.info(f"[KAFKA MOCK] work_orders_topic - {event_type}: wo_id={wo.id}, assignee={assignee_id}")
        
        return success_response(WorkOrderSerializer(wo).data)

# TRA CỨU | API đổi trạng thái phiếu công việc.
class WorkOrderStatusView(APIView):
    permission_classes = [IsAuthenticated]
    
    # Cập nhật bản ghi qua WorkOrderStatusView (truy vấn WorkOrder, LaborLog, TenantFinancialSetting).
    @transaction.atomic
    def put(self, request, wo_id):
        has_exec = HasPermission('work_order:execute')().has_permission(request, self)
        has_upd = HasPermission('work_order:update')().has_permission(request, self)
        if not (has_exec or has_upd):
            self.permission_denied(request)
            
        try:
            wo = WorkOrder.objects.get(id=wo_id)
        except WorkOrder.DoesNotExist:
            raise NotFound("Work Order not found")
            
        serializer = WorkOrderStatusUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)
        data = serializer.validated_data
        new_status = data['status']
        if new_status == 'CANCELED':
            new_status = 'CANCELLED'

        if wo.status == new_status or (wo.status in ('CANCELLED', 'CANCELED') and new_status == 'CANCELLED'):
            if new_status == 'COMPLETED':
                incoming_notes = str(data.get('resolutionNotes') or '').strip()
                existing_notes = str(wo.resolution_notes or '').strip()
                incoming_vib = data.get('postRepairVibration')
                incoming_temp = data.get('postRepairTemperature')
                has_diff_notes = bool(incoming_notes and existing_notes and incoming_notes != existing_notes)
                has_diff_vib = bool(incoming_vib is not None and wo.post_repair_vibration is not None and abs(float(incoming_vib) - float(wo.post_repair_vibration)) > 0.001)
                has_diff_temp = bool(incoming_temp is not None and wo.post_repair_temperature is not None and abs(float(incoming_temp) - float(wo.post_repair_temperature)) > 0.001)
                if has_diff_notes or has_diff_vib or has_diff_temp:
                    return Response({
                        "success": False,
                        "error": {
                            "code": "WORK_ORDER_ALREADY_COMPLETED_CONFLICT",
                            "message": "Xung đột dữ liệu nghiệm thu: Phiếu việc đã được nghiệm thu hoàn thành trước đó với dữ liệu khác. Vui lòng làm mới dữ liệu."
                        }
                    }, status=status.HTTP_409_CONFLICT)
            return success_response(WorkOrderSerializer(wo).data)
            
        if new_status == 'ASSIGNED':
            raise ValidationError('Cannot manually change status to ASSIGNED')
            
        if new_status == 'IN_PROGRESS':
            if wo.status not in ('ASSIGNED', 'ON_HOLD'):
                raise ValidationError('Work Order can only be started from ASSIGNED or ON_HOLD state')
            if wo.assigned_to_id != request.user.id and not has_upd:
                raise ValidationError('Only the assignee can start the Work Order')

            if wo.status == 'ON_HOLD' or wo.is_on_hold:
                from algorithms.decision_tree_hsm import DecisionTreeChecklistEngine
                r_notes = data.get('notes') or request.data.get('notes') or ''
                DecisionTreeChecklistEngine.resume_work_order(wo, request.user, r_notes)
                wo.refresh_from_db()
                return success_response(WorkOrderSerializer(wo).data)
            else:
                # Phase 11.7: Cổng 1 - Khóa 15 phút điểm danh sinh trắc học & định vị hiện trường khi BẮT ĐẦU
                from algorithms.biometric.gatekeeper import verify_start_work_order_gate
                # Kiểm tra bằng chứng điểm danh ở phía máy chủ trước khi chuyển sang đang thực hiện.
                gate_resp = verify_start_work_order_gate(wo, request.user)
                if gate_resp is not None:
                    return gate_resp

                if not wo.actual_start_time:
                    wo.actual_start_time = timezone.now()

            # Cập nhật tọa độ và khu vực của kỹ thuật viên theo vị trí máy khi có sự kiện
            assigned_user = wo.assigned_to or request.user
            if hasattr(assigned_user, 'technician_profile'):
                tp = assigned_user.technician_profile
                snap_x = wo.coords_x or (wo.asset.coords_x if wo.asset else None)
                snap_y = wo.coords_y or (wo.asset.coords_y if wo.asset else None)
                snap_zone = wo.zone_id or (wo.asset.zone_id if wo.asset else None)
                snap_floor = wo.floor_level or (wo.asset.floor_level if wo.asset else None)
                if snap_x is not None: tp.coords_x = snap_x
                if snap_y is not None: tp.coords_y = snap_y
                if snap_zone: tp.zone_id = snap_zone
                if snap_floor: tp.floor_level = snap_floor
                tp.availability_status = 'BUSY'
                tp.save()

            # Thông báo ngay cho giám sát viên hoặc người tạo phiếu
            try:
                from notifications.services import notify_work_order_started
                notify_work_order_started(wo, technician=assigned_user)
            except Exception:
                pass

        if new_status == 'ON_HOLD':
            if wo.status != 'IN_PROGRESS':
                raise ValidationError('Chỉ có thể tạm dừng phiếu đang thực hiện (IN_PROGRESS)')
            from algorithms.decision_tree_hsm import DecisionTreeChecklistEngine
            h_reason = data.get('holdReason') or data.get('hold_reason') or request.data.get('holdReason') or request.data.get('hold_reason') or 'WAITING_PARTS'
            h_notes = data.get('notes') or request.data.get('notes') or ''
            DecisionTreeChecklistEngine.hold_work_order(
                wo,
                request.user,
                hold_reason=h_reason,
                notes=h_notes
            )
            wo.refresh_from_db()
            return success_response(WorkOrderSerializer(wo).data)
            
        if new_status == 'COMPLETED':
            if wo.assigned_to_id != request.user.id and not has_upd:
                raise ValidationError('Only the assignee can complete the Work Order')

            # Phase 11.7: Cổng 2 - Khóa kiểm tra hiện diện tại máy móc trước khi nghiệm thu
            from algorithms.biometric.gatekeeper import verify_complete_work_order_gate
            ble_check_data = data.get('bleVerificationData')
            if not ble_check_data:
                rssi_in = data.get('rssi')
                if rssi_in is not None:
                    ble_check_data = {
                        'rssi': rssi_in,
                        'beaconId': data.get('bleBeaconId') or data.get('beaconId') or 'EAM-UNIVERSAL-BEACON'
                    }

            # Đây là lần kiểm tra khi kết thúc. Việc đã bắt đầu phiếu không thay thế điều kiện này.
            comp_gate_resp = verify_complete_work_order_gate(wo, request.user, ble_check_data)
            if comp_gate_resp is not None:
                return comp_gate_resp

            # Tách giá trị cần xử lý.
            def _extract_val(d, *keys, default=None):
                for k in keys:
                    if k in d and d[k] is not None:
                        return d[k]
                return default

            # Đọc số thập phân.
            def _extract_decimal(d, *keys):
                for k in keys:
                    if k in d and d[k] is not None:
                        v = d[k]
                        if str(v).strip() != '':
                            from decimal import Decimal
                            return Decimal(str(v))
                return None

            post_repair_payload = None
            if any(k in data for k in ('postRepairVibration', 'postRepairTemperature', 'postRepairLoadFactor', 'machineState', 'postRepairMachineState')):
                post_repair_payload = {
                    'vibration': _extract_val(data, 'postRepairVibration'),
                    'temperature': _extract_val(data, 'postRepairTemperature'),
                    'load_factor': _extract_val(data, 'postRepairLoadFactor', default=1.0),
                    'machine_state': _extract_val(data, 'machineState', 'postRepairMachineState', default='RUNNING'),
                }

            from workorders.models import LaborLog
            from analytics.models import TenantFinancialSetting
            if wo.assigned_to and not LaborLog.all_objects.filter(work_order=wo).exists():
                fin_setting = TenantFinancialSetting.objects.filter(tenant=wo.tenant).first()
                rate = fin_setting.default_labor_hourly_rate if (fin_setting and fin_setting.default_labor_hourly_rate) else Decimal('200000.00')
                LaborLog.objects.create(
                    tenant=wo.tenant,
                    work_order=wo,
                    technician=wo.assigned_to,
                    work_date=timezone.now().date(),
                    hours_worked=Decimal('1.0'),
                    hourly_rate=rate,
                )

            from workorders.services import WorkOrderTransitionService
            wo = WorkOrderTransitionService.complete_work_order(
                work_order_id=wo.id,
                user=request.user,
                resolution_notes=data.get('resolutionNotes', ''),
                maintenance_action=_extract_val(data, 'maintenanceAction', default=wo.maintenance_action or 'GENERAL'),
                actual_duration_minutes=_extract_val(data, 'actualDurationMinutes'),
                post_repair_data=post_repair_payload,
                tenant_id=request.user.tenant_id,
                warranty_covered_amount=_extract_decimal(data, 'warrantyCoveredAmount', 'warranty_covered_amount'),
                insurance_covered_amount=_extract_decimal(data, 'insuranceCoveredAmount', 'insurance_covered_amount'),
                vendor_cost=_extract_decimal(data, 'vendorCost', 'vendorServiceCost', 'vendor_cost')
            )
            return success_response(WorkOrderSerializer(wo).data)

        if new_status in ['CANCELLED', 'CANCELED']:
            if wo.status == 'COMPLETED':
                raise ValidationError('Cannot cancel a COMPLETED Work Order')
            if wo.status in ['CANCELLED', 'CANCELED']:
                return success_response(WorkOrderSerializer(wo).data)
            from workorders.services import WorkOrderTransitionService
            WorkOrderTransitionService.restore_work_order_inventory(wo)
            WorkOrderTransitionService.cancel_work_order_reservations(wo)
            new_status = 'CANCELLED'
                
        wo.status = new_status
        wo.save()
        return success_response(WorkOrderSerializer(wo).data)

# TRA CỨU | API báo cáo sự cố tại hiện trường.
class WorkOrderReportIncidentView(APIView):
    permission_classes = [IsAuthenticated]

    # Tiếp nhận và xử lý dữ liệu gửi lên qua WorkOrderReportIncidentView (truy vấn WorkOrder).
    @transaction.atomic
    def post(self, request, wo_id):
        try:
            wo = WorkOrder.objects.get(id=wo_id)
        except WorkOrder.DoesNotExist:
            raise NotFound("Work Order not found")

        tenant_id = getattr(request.user, 'tenant_id', None)
        if tenant_id and str(wo.tenant_id) != str(tenant_id):
            return Response({'success': False, 'error': 'Permission denied'}, status=status.HTTP_403_FORBIDDEN)

        description = str(request.data.get('description', '') or '').strip()
        if not description:
            return Response({'success': False, 'error': 'Vui lòng nhập mô tả chi tiết tình trạng sự cố phát sinh.'}, status=status.HTTP_400_BAD_REQUEST)

        proposed_action = request.data.get('proposedAction') or request.data.get('proposed_action') or 'CORE_REPLACEMENT'
        priority = request.data.get('priority') or 'HIGH'

        from notifications.services import notify_work_order_incident_reported
        notifs = notify_work_order_incident_reported(
            work_order=wo,
            technician=request.user,
            incident_description=description,
            proposed_action=proposed_action,
            priority=priority
        )
        if not notifs:
            return Response({'success': False, 'error': 'Không gửi được thông báo đến quản lý.'},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)

        return success_response({
            'message': 'Đã gửi báo cáo phát sinh sự cố tới Quản đốc bảo trì thành công.',
            'notifications_sent': len(notifs) if isinstance(notifs, list) else 1
        })


# TRA CỨU | API yêu cầu đổi kỹ thuật viên.
class WorkOrderRequestReassignmentView(APIView):
    permission_classes = [IsAuthenticated]

    # Tiếp nhận và xử lý dữ liệu gửi lên qua WorkOrderRequestReassignmentView (truy vấn WorkOrder).
    @transaction.atomic
    def post(self, request, wo_id):
        try:
            wo = WorkOrder.objects.get(id=wo_id)
        except WorkOrder.DoesNotExist:
            raise NotFound("Work Order not found")

        tenant_id = getattr(request.user, 'tenant_id', None)
        if tenant_id and str(wo.tenant_id) != str(tenant_id):
            return Response({'success': False, 'error': 'Permission denied'}, status=status.HTTP_403_FORBIDDEN)

        if wo.status in ['COMPLETED', 'CANCELLED']:
            return Response({'success': False, 'error': 'Không thể yêu cầu phân công lại phiếu đã hoàn thành hoặc đã hủy'}, status=status.HTTP_400_BAD_REQUEST)

        serializer = WorkOrderRequestReassignmentSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({'success': False, 'error': serializer.errors.get('reason', ['Lý do không hợp lệ'])[0]}, status=status.HTTP_400_BAD_REQUEST)

        reason = serializer.validated_data['reason'].strip()

        # Chuyển sang ON_HOLD để tạm dừng trong lúc chờ duyệt đổi người thực hiện
        wo.status = 'ON_HOLD'
        wo.save()

        # Chỉ đánh dấu kỹ thuật viên rảnh khi không còn phiếu IN_PROGRESS nào khác
        if hasattr(request.user, 'technician_profile'):
            tp = request.user.technician_profile
            still_busy = WorkOrder.objects.filter(
                tenant=wo.tenant,
                assigned_to=request.user,
                status='IN_PROGRESS'
            ).exclude(id=wo.id).exists()
            tp.availability_status = 'BUSY' if still_busy else 'AVAILABLE'
            tp.save()

        # Thông báo cho giám sát viên hoặc quản lý bảo trì
        from notifications.services import notify_work_order_reassignment_requested
        notifs = notify_work_order_reassignment_requested(wo, technician=request.user, reason=reason)

        return success_response({
            'message': 'Đã gửi yêu cầu phân công lại tới Quản đốc/Supervisor thành công.',
            'notifications_sent': len(notifs) if isinstance(notifs, list) else 1
        })


# TRA CỨU | API cập nhật danh sách kiểm tra trên phiếu.
class WorkOrderChecklistView(APIView):
    permission_classes = [IsAuthenticated]
    
    # Tiếp nhận và xử lý dữ liệu gửi lên qua WorkOrderChecklistView (truy vấn WorkOrder).
    @transaction.atomic
    def post(self, request, wo_id):
        has_exec = HasPermission('work_order:execute')().has_permission(request, self)
        has_upd = HasPermission('work_order:update')().has_permission(request, self)
        if not (has_exec or has_upd):
            self.permission_denied(request)
            
        try:
            wo = WorkOrder.objects.get(id=wo_id)
        except WorkOrder.DoesNotExist:
            raise NotFound("Work Order not found")
            
        if wo.status in ['COMPLETED', 'CANCELLED', 'CANCELED']:
            raise ValidationError("Không thể chỉnh sửa danh mục kiểm tra của phiếu bảo trì đã hoàn thành hoặc đã huỷ.")

        if wo.assigned_to_id != request.user.id and not has_upd:
            self.permission_denied(request)
            
        from workorders.serializers import WorkOrderChecklistItemRequestSerializer, WorkOrderChecklistItemSerializer
        serializer = WorkOrderChecklistItemRequestSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)
        data = serializer.validated_data
        
        from workorders.models import WorkOrderChecklistItem
        item_id = data.get('id') or data.get('itemId')
        item_name = data.get('itemName') or data.get('item_name')
        item = None
        if item_id:
            item = wo.checklists.filter(id=item_id).first()
        if not item and item_name:
            item = wo.checklists.filter(item_name=item_name).first()

        if not item:
            if not item_name:
                raise ValidationError({'itemName': 'Tên mục kiểm tra không được để trống.'})
            item = WorkOrderChecklistItem(
                work_order=wo,
                item_name=item_name,
                is_mandatory=data.get('isMandatory', False),
                input_type=data.get('inputType', 'PASS_FAIL'),
                expected_value=data.get('expectedValue'),
                stage=data.get('stage')
            )
        else:
            if 'inputType' in data:
                item.input_type = data['inputType']
            if 'expectedValue' in data:
                item.expected_value = data['expectedValue']
            if 'isMandatory' in data and data['isMandatory'] is not None:
                if item.is_mandatory and data['isMandatory'] is False and (wo.maintenance_action == 'CORE_REPLACEMENT' or wo.severity_level == 'CRITICAL_OVERHAUL'):
                    raise ValidationError("Không thể chuyển mục checklist bắt buộc của quy trình đại tu CORE_REPLACEMENT thành không bắt buộc.")
                item.is_mandatory = data['isMandatory']
            if 'stage' in data and data['stage']:
                item.stage = data['stage']
            
        is_completed = data.get('isCompleted', item.is_completed)
        actual_val = data.get('actualValue', item.actual_value)
        if is_completed and item.input_type == 'NUMBER':
            val_str = str(actual_val or '').strip().replace(',', '.')
            if not val_str:
                raise ValidationError(f"Mục '{item.item_name}' yêu cầu phải nhập số liệu đo kiểm trước khi đánh dấu hoàn thành.")
            try:
                float(val_str)
            except ValueError:
                raise ValidationError(f"Số liệu đo kiểm của mục '{item.item_name}' phải là một số hợp lệ.")

        item.is_completed = is_completed
        if 'actualValue' in data:
            item.actual_value = data['actualValue']
        item.save()

        # Tự động đồng bộ số đo cảm biến vào Condition Monitoring nếu là loại NUMBER
        if item.input_type == 'NUMBER' and item.actual_value is not None and str(item.actual_value).strip() != '' and wo.asset:
            try:
                num_val = float(str(item.actual_value).strip().replace(',', '.'))
                lower_name = item.item_name.lower()
                metric_code = 'VIBRATION'
                unit_str = 'mm/s'
                if 'nhiệt' in lower_name or 'temp' in lower_name:
                    metric_code = 'TEMPERATURE'
                    unit_str = '°C'
                elif 'áp' in lower_name or 'press' in lower_name:
                    metric_code = 'PRESSURE'
                    unit_str = 'bar'
                elif 'dòng' in lower_name or 'current' in lower_name:
                    metric_code = 'CURRENT'
                    unit_str = 'A'
                elif 'vòng' in lower_name or 'rpm' in lower_name or 'tốc độ' in lower_name or 'speed' in lower_name:
                    metric_code = 'RPM'
                    unit_str = 'RPM'
                elif 'lưu lượng' in lower_name or 'flow' in lower_name:
                    metric_code = 'FLOW_RATE'
                    unit_str = 'm3/h'
                elif 'điện áp' in lower_name or 'volt' in lower_name:
                    metric_code = 'VOLTAGE'
                    unit_str = 'V'
                elif 'dầu' in lower_name or 'oil' in lower_name:
                    metric_code = 'OIL_LEVEL'
                    unit_str = '%'
                elif 'ồn' in lower_name or 'noise' in lower_name:
                    metric_code = 'NOISE'
                    unit_str = 'dB'
                elif 'rung' in lower_name or 'vibrat' in lower_name:
                    metric_code = 'VIBRATION'
                    unit_str = 'mm/s'

                from algorithms.anomaly_detection import ConditionMonitoringEngine
                from django.utils import timezone
                mach_state = data.get('machineState') or 'RUNNING'
                amb_temp = data.get('ambientTemperature')
                if amb_temp is not None:
                    try:
                        amb_temp = float(amb_temp)
                    except (ValueError, TypeError):
                        amb_temp = None

                ConditionMonitoringEngine.process_readings(
                    asset=wo.asset,
                    readings_data=[{
                        'metricCode': metric_code,
                        'value': num_val,
                        'unit': unit_str,
                        'remarks': f"Ghi nhận từ phiếu bảo trì {wo.code or wo.title} - mục {item.item_name}"
                    }],
                    machine_state=mach_state,
                    ambient_temperature=amb_temp,
                    recorded_at=timezone.now(),
                    recorded_by=request.user if request.user and request.user.is_authenticated else None,
                    tenant=wo.tenant,
                    work_order=wo,
                    checklist_item=item,
                    measurement_phase='PRE_REPAIR_DIAGNOSTIC' if wo.status == 'IN_PROGRESS' else 'ROUTINE',
                    round_id=data.get('roundId')
                )
            except Exception as ex:
                logger.warning(f"Lỗi khi đồng bộ chỉ số checklist vào condition monitoring: {ex}")
        
        return success_response(WorkOrderChecklistItemSerializer(item).data)

class WorkOrderChecklistDeleteView(APIView):
    permission_classes = [IsAuthenticated]
    
    # Xử lý yêu cầu xóa qua WorkOrderChecklistDeleteView (truy vấn WorkOrder, WorkOrderChecklistItem).
    @transaction.atomic
    def delete(self, request, wo_id, checklist_id):
        has_exec = HasPermission('work_order:execute')().has_permission(request, self)
        has_upd = HasPermission('work_order:update')().has_permission(request, self)
        if not (has_exec or has_upd):
            self.permission_denied(request)
            
        try:
            wo = WorkOrder.objects.get(id=wo_id)
        except WorkOrder.DoesNotExist:
            raise NotFound("Work Order not found")
            
        if wo.status in ['COMPLETED', 'CANCELLED', 'CANCELED']:
            raise ValidationError("Không thể xoá danh mục kiểm tra của phiếu bảo trì đã hoàn thành hoặc đã huỷ.")

        if wo.assigned_to_id != request.user.id and not has_upd:
            self.permission_denied(request)
            
        from workorders.models import WorkOrderChecklistItem
        import uuid
        is_uuid = False
        try:
            uuid.UUID(str(checklist_id))
            is_uuid = True
        except ValueError:
            is_uuid = False

        item = None
        if is_uuid:
            item = WorkOrderChecklistItem.objects.filter(id=checklist_id, work_order=wo).first()
        if not item:
            item = WorkOrderChecklistItem.objects.filter(item_name=str(checklist_id), work_order=wo).first()

        if item:
            if item.is_mandatory and (wo.maintenance_action == 'CORE_REPLACEMENT' or wo.severity_level == 'CRITICAL_OVERHAUL'):
                raise ValidationError("Không thể xóa mục checklist bắt buộc trong quy trình đại tu cốt lõi (CORE_REPLACEMENT).")
            item.delete()
            return success_response(None)
            
        raise ValidationError("Checklist item not found")

class WorkOrderNoteUpdateView(APIView):
    permission_classes = [IsAuthenticated]
    
    # Cập nhật bản ghi qua WorkOrderNoteUpdateView (truy vấn WorkOrder).
    @transaction.atomic
    def put(self, request, wo_id):
        has_exec = HasPermission('work_order:execute')().has_permission(request, self)
        has_upd = HasPermission('work_order:update')().has_permission(request, self)
        if not (has_exec or has_upd):
            self.permission_denied(request)
            
        try:
            wo = WorkOrder.objects.get(id=wo_id)
        except WorkOrder.DoesNotExist:
            raise NotFound("Work Order not found")
            
        if wo.assigned_to_id != request.user.id and not has_upd:
            self.permission_denied(request)
            
        from workorders.serializers import WorkOrderNoteUpdateRequestSerializer
        serializer = WorkOrderNoteUpdateRequestSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)
            
        wo.resolution_notes = serializer.validated_data.get('resolutionNotes') or serializer.validated_data.get('notes', '')
        wo.save()
        return success_response(WorkOrderSerializer(wo).data)

# TRA CỨU | API đính kèm minh chứng cho phiếu công việc.
class WorkOrderAttachmentView(APIView):
    permission_classes = [IsAuthenticated]
    
    # Tiếp nhận và xử lý dữ liệu gửi lên qua WorkOrderAttachmentView (truy vấn WorkOrder, WorkOrderAttachment).
    @transaction.atomic
    def post(self, request, wo_id):
        has_exec = HasPermission('work_order:execute')().has_permission(request, self)
        has_upd = HasPermission('work_order:update')().has_permission(request, self)
        if not (has_exec or has_upd):
            self.permission_denied(request)
            
        try:
            wo = WorkOrder.objects.get(id=wo_id)
        except WorkOrder.DoesNotExist:
            raise NotFound("Work Order not found")
            
        if wo.assigned_to_id != request.user.id and not has_upd:
            self.permission_denied(request)
            
        file_obj = request.FILES.get('file')
        if not file_obj:
            raise ValidationError("File cannot be empty")
            
        if file_obj.size > 5 * 1024 * 1024:
            raise ValidationError("File size exceeds 5MB limit")
            
        content_type = file_obj.content_type
        if not content_type or not content_type.startswith('image/'):
            raise ValidationError("Only image files are allowed")

        # Chống tạo trùng lặp ảnh bằng SHA-256 Content Hash & Concurrency Lock
        import os
        import hashlib
        from django.conf import settings
        from workorders.models import WorkOrderAttachment
        from workorders.serializers import WorkOrderAttachmentSerializer

        file_obj.seek(0)
        file_bytes = file_obj.read()
        file_obj.seek(0)
        content_hash = hashlib.sha256(file_bytes).hexdigest()

        # Kiểm tra nhanh trước khi upload MinIO (Fast path)
        existing_att = WorkOrderAttachment.objects.filter(
            work_order=wo,
            file_url__contains=content_hash
        ).first()
        if existing_att:
            return success_response(WorkOrderAttachmentSerializer(existing_att).data)

        file_url = None
        bucket_name = getattr(settings, 'MINIO_BUCKET_NAME', 'tenant-assets')
        extension = os.path.splitext(file_obj.name)[1]
        object_name = f"tenant-{wo.tenant_id}/work-orders/{wo.id}/{content_hash}{extension}"

        # Tải lên MinIO với tên xác định trước để tránh tạo tệp trùng không được tham chiếu
        try:
            from minio import Minio
            client = Minio(
                settings.MINIO_ENDPOINT,
                access_key=settings.MINIO_ACCESS_KEY,
                secret_key=settings.MINIO_SECRET_KEY,
                secure=getattr(settings, 'MINIO_SECURE', False)
            )
            if not client.bucket_exists(bucket_name):
                client.make_bucket(bucket_name)
                import json
                policy = {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Principal": {"AWS": "*"},
                            "Action": ["s3:GetObject"],
                            "Resource": [f"arn:aws:s3:::{bucket_name}/*"]
                        }
                    ]
                }
                client.set_bucket_policy(bucket_name, json.dumps(policy))

            file_obj.seek(0)
            client.put_object(
                bucket_name,
                object_name,
                file_obj,
                length=file_obj.size,
                content_type=content_type
            )
            file_url = f"/{bucket_name}/{object_name}"
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(f"MinIO upload failed, falling back to default_storage: {e}")
            from django.core.files.storage import default_storage
            file_obj.seek(0)
            storage_path = f"tenant-{wo.tenant_id}/work-orders/{wo.id}/{content_hash}_{file_obj.name}"
            if not default_storage.exists(storage_path):
                file_path = default_storage.save(storage_path, file_obj)
            else:
                file_path = storage_path
            file_url = default_storage.url(file_path)
            if not file_url.startswith('/') and not file_url.startswith('http'):
                file_url = f"/{file_url}"

        # Tạo bản ghi đính kèm an toàn đa luồng (select_for_update phòng chống race condition)
        with transaction.atomic():
            WorkOrder.objects.select_for_update().get(id=wo.id)
            existing_att = WorkOrderAttachment.objects.filter(
                work_order=wo,
                file_url__contains=content_hash
            ).first()
            if existing_att:
                return success_response(WorkOrderAttachmentSerializer(existing_att).data)

            attachment = WorkOrderAttachment.objects.create(
                work_order=wo,
                tenant=wo.tenant,
                file_url=file_url,
                file_name=file_obj.name,
                file_type=content_type,
                file_size=file_obj.size,
                created_by=request.user,
                updated_by=request.user
            )

        return success_response(WorkOrderAttachmentSerializer(attachment).data)

class WorkOrderAttachmentDeleteView(APIView):
    permission_classes = [IsAuthenticated]
    
    # Xử lý yêu cầu xóa qua WorkOrderAttachmentDeleteView (truy vấn WorkOrder, WorkOrderAttachment).
    @transaction.atomic
    def delete(self, request, wo_id, attachment_id):
        has_exec = HasPermission('work_order:execute')().has_permission(request, self)
        has_upd = HasPermission('work_order:update')().has_permission(request, self)
        if not (has_exec or has_upd):
            self.permission_denied(request)
            
        try:
            wo = WorkOrder.objects.get(id=wo_id)
        except WorkOrder.DoesNotExist:
            raise ValidationError("Work Order not found")
            
        if wo.assigned_to_id != request.user.id and not has_upd:
            self.permission_denied(request)
            
        from workorders.models import WorkOrderAttachment
        try:
            attachment = WorkOrderAttachment.objects.get(id=attachment_id, work_order=wo)
            # Chỗ dự kiến xóa tệp khỏi kho lưu trữ khi triển khai thực tế
            attachment.delete()
        except WorkOrderAttachment.DoesNotExist:
            raise ValidationError("Attachment not found")
            
        return success_response(None)

class WorkOrderKpiView(APIView):
    permission_classes = [IsAuthenticated]

    # Đọc dữ liệu qua WorkOrderKpiView (truy vấn WorkOrder).
    def get(self, request):
        if not HasPermission('work_order:read')().has_permission(request, self):
            self.permission_denied(request)

        tenant = request.user.tenant
        
        total = WorkOrder.objects.filter(tenant=tenant).count()
        in_progress = WorkOrder.objects.filter(tenant=tenant, status='IN_PROGRESS').count()
        completed = WorkOrder.objects.filter(tenant=tenant, status='COMPLETED').count()
        
        overdue = WorkOrder.objects.filter(
            tenant=tenant,
            deadline__lt=timezone.now(),
        ).exclude(status__in=['COMPLETED', 'CANCELLED']).count()

        return success_response({
            "totalWorkOrders": total,
            "inProgressWorkOrders": in_progress,
            "completedWorkOrders": completed,
            "overdueWorkOrders": overdue
        })

# TRA CỨU | API lịch bảo trì. Ghép phiếu công việc và kế hoạch định kỳ.
class MaintenanceCalendarView(APIView):
    from rest_framework.authentication import SessionAuthentication
    from rest_framework_simplejwt.authentication import JWTAuthentication
    authentication_classes = [JWTAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated]

    # Đọc dữ liệu qua MaintenanceCalendarView (truy vấn WorkOrder, PmPlanAssignment).
    def get(self, request):
        if not HasPermission('work_order:read')().has_permission(request, self):
            self.permission_denied(request)

        tenant = request.user.tenant
        start_date_str = request.query_params.get('startDate')
        end_date_str = request.query_params.get('endDate')
        asset_id = request.query_params.get('assetId')
        category_id = request.query_params.get('categoryId')
        status = request.query_params.get('status')

        from django.utils.dateparse import parse_date, parse_datetime
        from datetime import datetime as dt_cls
        
        if start_date_str:
            parsed_dt = parse_datetime(start_date_str)
            if not parsed_dt:
                parsed_d = parse_date(start_date_str)
                if parsed_d:
                    parsed_dt = timezone.make_aware(dt_cls.combine(parsed_d, dt_cls.min.time()))
            start_date = parsed_dt if parsed_dt else timezone.now().replace(day=1)
        else:
            start_date = timezone.now().replace(day=1)

        if end_date_str:
            parsed_dt = parse_datetime(end_date_str)
            if not parsed_dt:
                parsed_d = parse_date(end_date_str)
                if parsed_d:
                    parsed_dt = timezone.make_aware(dt_cls.combine(parsed_d, dt_cls.max.time()))
            end_date = parsed_dt if parsed_dt else timezone.now()
        else:
            end_date = timezone.now()

        events = []

        wo_qs = WorkOrder.objects.filter(tenant=tenant)
        if asset_id:
            wo_qs = wo_qs.filter(asset_id=asset_id)
        if category_id:
            wo_qs = wo_qs.filter(asset__category_id=category_id)
        
        if status and status != 'SCHEDULED':
            wo_qs = wo_qs.filter(status=status)
            
        wo_qs = wo_qs.filter(
            models.Q(deadline__range=(start_date, end_date)) | 
            models.Q(completed_at__range=(start_date, end_date)) |
            models.Q(actual_start_time__range=(start_date, end_date)) |
            models.Q(created_at__range=(start_date, end_date))
        )

        for wo in wo_qs:
            event_date = wo.completed_at or wo.actual_start_time or wo.deadline or wo.created_at
            events.append({
                "id": str(wo.id),
                "title": wo.title,
                "eventDate": event_date.isoformat() if event_date else None,
                "eventType": "WORK_ORDER",
                "status": wo.status,
                "priority": wo.priority,
                "assetId": str(wo.asset_id) if wo.asset_id else None,
                "assetName": wo.asset.name if wo.asset else None,
                "originalData": WorkOrderSerializer(wo).data
            })

        if status and status != 'SCHEDULED':
            return success_response(events)

        # Bổ sung kế hoạch bảo trì định kỳ
        from maintenance.models import PmPlanAssignment
        from dateutil.relativedelta import relativedelta
        import time
        
        pm_qs = PmPlanAssignment.objects.filter(tenant=tenant, status='ACTIVE', pm_plan__trigger_type='TIME')
        if asset_id:
            pm_qs = pm_qs.filter(asset_id=asset_id)
        if category_id:
            pm_qs = pm_qs.filter(asset__category_id=category_id)

        for assignment in pm_qs:
            plan = assignment.pm_plan
            interval = plan.interval_value
            unit = plan.interval_unit
            if not interval or interval <= 0 or not unit:
                continue

            ref_date = assignment.last_triggered_at or assignment.created_at
            due_date = ref_date

            while due_date <= end_date:
                if unit == 'DAYS':
                    due_date += relativedelta(days=int(interval))
                elif unit == 'WEEKS':
                    due_date += relativedelta(weeks=int(interval))
                elif unit == 'MONTHS':
                    due_date += relativedelta(months=int(interval))
                elif unit == 'YEARS':
                    due_date += relativedelta(years=int(interval))
                else:
                    break

                if due_date >= start_date and due_date <= end_date:
                    ts = int(time.mktime(due_date.timetuple()) * 1000)
                    
                    # Tạo originalData cho PM_PLAN
                    materials_list = []
                    for mat in plan.materials.all():
                        materials_list.append({
                            "id": str(mat.id),
                            "sparePartId": str(mat.spare_part.id) if mat.spare_part else None,
                            "sparePartName": mat.spare_part.name if mat.spare_part else None,
                            "quantity": float(mat.quantity)
                        })
                        
                    assignee_data = None
                    if plan.assignee:
                        assignee_data = {
                            "username": plan.assignee.username,
                            "fullName": plan.assignee.get_full_name() if hasattr(plan.assignee, 'get_full_name') else None
                        }
                    
                    original_data = {
                        "estimatedDurationMinutes": plan.estimated_duration_minutes,
                        "assignee": assignee_data,
                        "materials": materials_list
                    }
                    
                    events.append({
                        "id": f"{assignment.id}_proj_{ts}",
                        "title": f"PM: {plan.name}",
                        "eventDate": due_date.isoformat(),
                        "eventType": "PM_PLAN",
                        "status": "SCHEDULED",
                        "priority": "MEDIUM",
                        "assetId": str(assignment.asset_id) if assignment.asset_id else None,
                        "assetName": assignment.asset.name if assignment.asset else None,
                        "originalData": original_data
                    })

        return success_response(events)


# TRA CỨU | Phân công Hungarian. Xem trước ma trận chi phí và các cặp đề xuất.
class WorkOrderAutoAssignPreviewView(APIView):
    """
    POST /api/v1/work-orders/auto-assign/preview/
    Tìm phương án phân công Kuhn-Munkres với 10 điều kiện kiểm soát.
    Trả về ma trận chi phí kèm giải thích, đề xuất phân công và cảnh báo xung đột.
    """
    permission_classes = [IsAuthenticated]

    # Tiếp nhận và xử lý dữ liệu gửi lên qua WorkOrderAutoAssignPreviewView.
    def post(self, request):
        if not HasPermission('work_order:read')().has_permission(request, self):
            self.permission_denied(request)

        serializer = WorkOrderAutoAssignPreviewRequestSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)

        work_order_ids = serializer.validated_data.get('workOrderIds')
        tenant = getattr(request.user, 'tenant', None)

        if tenant and not getattr(tenant, 'enable_ai_hungarian', True):
            return Response({
                "success": False,
                "error": {
                    "code": "AI_FEATURE_DISABLED",
                    "message": "Thuật toán phân công tối ưu (Hungarian) đang tạm tắt theo cài đặt tổ chức. Vui lòng sử dụng tính năng phân công thủ công."
                }
            }, status=status.HTTP_400_BAD_REQUEST)

        preview_result = HungarianAssignmentService.preview(
            tenant=tenant,
            work_order_ids=work_order_ids
        )
        return success_response(preview_result)


# TRA CỨU | Phân công Hungarian. Ghi phương án đã duyệt và xử lý xung đột.
class WorkOrderAutoAssignApplyView(APIView):
    """
    POST /api/v1/work-orders/auto-assign/apply/
    Khóa các bản ghi liên quan và áp dụng phương án đã duyệt trong cùng giao dịch.
    Gửi thông báo phân công qua Kafka, WebSocket và cơ sở dữ liệu.
    """
    permission_classes = [IsAuthenticated]

    # Tiếp nhận và xử lý dữ liệu gửi lên qua WorkOrderAutoAssignApplyView.
    def post(self, request):
        if not HasPermission('work_order:update')().has_permission(request, self):
            self.permission_denied(request)

        serializer = WorkOrderAutoAssignApplyRequestSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)

        assignments_data = serializer.validated_data.get('assignments')
        tenant = getattr(request.user, 'tenant', None)

        if tenant and not getattr(tenant, 'enable_ai_hungarian', True):
            return Response({
                "success": False,
                "error": {
                    "code": "AI_FEATURE_DISABLED",
                    "message": "Thuật toán phân công tối ưu (Hungarian) đang tạm tắt theo cài đặt tổ chức. Vui lòng phân công thủ công."
                }
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            apply_result = HungarianAssignmentService.apply(
                tenant=tenant,
                assignments_data=assignments_data,
                current_user=request.user
            )
            return success_response(apply_result, message="Phân công công việc tối ưu thành công.")
        except ConcurrencyConflictError as e:
            return Response({
                "success": False,
                "error": {
                    "code": "CONCURRENT_DISPATCH_CONFLICT",
                    "message": str(e)
                }
            }, status=status.HTTP_409_CONFLICT)
        except ValidationError as e:
            return Response({
                "success": False,
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": str(e)
                }
            }, status=status.HTTP_400_BAD_REQUEST)


# TRA CỨU | Lập lịch di truyền GA. Khởi chạy tác vụ tối ưu.
class WorkOrderGAAutoAssignInitiateView(APIView):
    """
    POST /api/v1/work-orders/ga-auto-assign/
    Khởi chạy tác vụ nền lập lịch đa mục tiêu bằng thuật toán di truyền.
    """
    permission_classes = [IsAuthenticated]

    # Tiếp nhận và xử lý dữ liệu gửi lên qua WorkOrderGAAutoAssignInitiateView.
    def post(self, request):
        if not HasPermission('work_order:read')().has_permission(request, self):
            self.permission_denied(request)

        serializer = WorkOrderGAAutoAssignInitiateRequestSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)

        tenant = getattr(request.user, 'tenant', None)

        if tenant and not getattr(tenant, 'enable_ai_genetic', True):
            return Response({
                "success": False,
                "error": {
                    "code": "AI_FEATURE_DISABLED",
                    "message": "Thuật toán điều độ di truyền (GA) đang tạm tắt theo cài đặt tổ chức. Lịch bảo trì tuân theo chu kỳ kế hoạch định kỳ."
                }
            }, status=status.HTTP_400_BAD_REQUEST)

        floorplan_id = serializer.validated_data.get('floorplanId')
        work_order_ids = serializer.validated_data.get('workOrderIds')
        max_generations = serializer.validated_data.get('maxGenerations', 150)
        population_size = serializer.validated_data.get('populationSize', 100)
        horizon_days = serializer.validated_data.get('horizonDays', 7)
        start_date = serializer.validated_data.get('startDate')
        end_date = serializer.validated_data.get('endDate')
        allow_reassign_assigned = serializer.validated_data.get('allowReassignAssigned', False)

        job = GASchedulingService.initiate_optimization(
            tenant=tenant,
            user=request.user,
            floorplan_id=str(floorplan_id) if floorplan_id else None,
            work_order_ids=work_order_ids,
            max_generations=max_generations,
            population_size=population_size,
            horizon_days=horizon_days,
            start_date=start_date.strftime('%Y-%m-%d') if start_date else None,
            end_date=end_date.strftime('%Y-%m-%d') if end_date else None,
            allow_reassign_assigned=allow_reassign_assigned
        )

        return Response({
            "success": True,
            "data": {
                "taskId": str(job.id),
                "status": job.status,
                "message": "Tác vụ tối ưu hóa phân công nhiều ca/ngày GA đã được khởi tạo và đang xử lý ngầm."
            }
        }, status=status.HTTP_202_ACCEPTED)


# TRA CỨU | Lập lịch di truyền GA. Tra cứu tiến độ và đường hội tụ.
class WorkOrderGAAutoAssignProgressView(APIView):
    """
    GET /api/v1/work-orders/ga-auto-assign/<task_id>/progress/
    Đọc tiến độ qua từng thế hệ, đường hội tụ và các phương án trên biên Pareto.
    Giới hạn truy cập theo doanh nghiệp để ngăn truy xuất chéo bằng mã định danh (IDOR).
    """
    permission_classes = [IsAuthenticated]

    # Đọc dữ liệu qua WorkOrderGAAutoAssignProgressView (truy vấn GAOptimizationJob).
    def get(self, request, task_id):
        tenant = getattr(request.user, 'tenant', None)
        try:
            job = GAOptimizationJob.objects.select_related('floorplan').get(id=task_id, tenant=tenant)
        except GAOptimizationJob.DoesNotExist:
            return Response({
                "success": False,
                "error": {
                    "code": "JOB_NOT_FOUND",
                    "message": "Tác vụ GA không tồn tại hoặc bạn không có quyền truy cập."
                }
            }, status=status.HTTP_404_NOT_FOUND)

        floorplan_name = job.floorplan.name if job.floorplan else "Tất cả mặt bằng (Toàn nhà máy)"

        return success_response({
            "taskId": str(job.id),
            "status": job.status,
            "floorplanId": str(job.floorplan_id) if job.floorplan_id else None,
            "floorplanName": floorplan_name,
            "currentGeneration": job.current_generation,
            "maxGenerations": job.max_generations,
            "bestFitness": round(job.best_fitness, 1),
            "convergenceHistory": job.convergence_history or [],
            "paretoSolutions": job.pareto_solutions or [],
            "errorMessage": job.error_message
        })


# TRA CỨU | Lập lịch di truyền GA. Lưu phương án Pareto được chọn.
class WorkOrderGAAutoAssignApplyView(APIView):
    """
    POST /api/v1/work-orders/ga-auto-assign/apply/
    Ghi phương án Pareto đã duyệt vào cơ sở dữ liệu trong một giao dịch.
    Gửi cảnh báo theo thời gian thực.
    """
    permission_classes = [IsAuthenticated]

    # Tiếp nhận và xử lý dữ liệu gửi lên qua WorkOrderGAAutoAssignApplyView.
    def post(self, request):
        if not HasPermission('work_order:update')().has_permission(request, self):
            self.permission_denied(request)

        serializer = WorkOrderGAApplyRequestSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)

        assignments_data = serializer.validated_data.get('assignments')
        allow_reassign_assigned = serializer.validated_data.get('allowReassignAssigned', False)
        tenant = getattr(request.user, 'tenant', None)

        if tenant and not getattr(tenant, 'enable_ai_genetic', True):
            return Response({
                "success": False,
                "error": {
                    "code": "AI_FEATURE_DISABLED",
                    "message": "Thuật toán điều độ di truyền (GA) đang tạm tắt theo cài đặt tổ chức."
                }
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            apply_result = GASchedulingService.apply_solution(
                tenant=tenant,
                assignments_data=assignments_data,
                current_user=request.user,
                allow_reassign_assigned=allow_reassign_assigned
            )
            return success_response(apply_result, message="Phân công công việc bằng giải thuật GA thành công.")
        except ConcurrencyConflictError as e:
            return Response({
                "success": False,
                "error": {
                    "code": "CONCURRENT_DISPATCH_CONFLICT",
                    "message": str(e)
                }
            }, status=status.HTTP_409_CONFLICT)
        except ValidationError as e:
            return Response({
                "success": False,
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": str(e)
                }
            }, status=status.HTTP_400_BAD_REQUEST)


# TRA CỨU | Kiểm tra điều kiện phân công tự động trước khi chạy Hungarian hoặc GA.
class WorkOrderAlgorithmReadinessView(APIView):
    """
    POST /api/v1/work-orders/algorithm-readiness/
    Kiểm tra điều kiện trước khi chạy Hungarian hoặc thuật toán di truyền.
    - Doanh nghiệp đã có kỹ thuật viên chưa?
    - Có kỹ thuật viên đang trực và sẵn sàng nhận việc không?
    - Có phiếu đủ điều kiện và không bị chặn không?
    - Kiểm tra giới hạn mặt bằng nếu có.
    Nếu thiếu điều kiện, trả về lý do và gợi ý xử lý.
    """
    permission_classes = [IsAuthenticated]

    # Tiếp nhận và xử lý dữ liệu gửi lên qua WorkOrderAlgorithmReadinessView (truy vấn User, TechnicianProfile, TechnicianSchedule).
    def post(self, request):
        if not HasPermission('work_order:read')().has_permission(request, self):
            self.permission_denied(request)

        serializer = WorkOrderAlgorithmReadinessRequestSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)

        algorithm = serializer.validated_data.get('algorithm', 'HUNGARIAN')
        work_order_ids = serializer.validated_data.get('workOrderIds', [])
        floorplan_id = serializer.validated_data.get('floorplanId')
        horizon_days = serializer.validated_data.get('horizonDays', 7)
        start_date = serializer.validated_data.get('startDate')
        end_date = serializer.validated_data.get('endDate')
        allow_reassign_assigned = serializer.validated_data.get('allowReassignAssigned', False)
        tenant = getattr(request.user, 'tenant', None)
        now = timezone.now()
        local_now = timezone.localtime(now)
        local_today = local_now.date()

        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo
        from users.models import User, TechnicianProfile, TechnicianSchedule
        from assets.models import Location
        from django.db.models import Q
        from algorithms.hungarian.service import filter_task_dependencies
        from algorithms.genetic.service import _filter_ga_batch_dependencies
        from algorithms.genetic.chromosome import build_shift_windows

        issues = []
        warnings = []

        # 1. Đánh giá kỹ thuật viên
        base_tech_users = User.objects.filter(
            tenant=tenant,
            status='ACTIVE'
        ).filter(
            Q(roles__permissions__id='work_order:execute') |
            Q(roles__isnull=True) |
            Q(roles__permissions__isnull=True, roles__name__icontains='TECH')
        ).distinct()
        total_techs = base_tech_users.count()

        if total_techs == 0:
            issues.append("Hệ thống chưa có tài khoản kỹ thuật viên nào được phân quyền thực hiện công việc (work_order:execute).")

        if algorithm == 'HUNGARIAN':
            available_tech_profiles = TechnicianProfile.objects.filter(
                tenant=tenant,
                is_on_duty=True,
                availability_status='AVAILABLE',
                user__status='ACTIVE'
            ).filter(
                Q(user__roles__permissions__id='work_order:execute') |
                Q(user__roles__isnull=True) |
                Q(user__roles__permissions__isnull=True, user__roles__name__icontains='TECH')
            ).distinct().select_related('user')

            yesterday = local_today - timedelta(days=1)
            try:
                off_tech_ids = set(TechnicianSchedule.objects.filter(
                    tenant=tenant,
                    work_date=local_today,
                    status__in=['OFF', 'LEAVE']
                ).values_list('user_id', flat=True))
                if off_tech_ids:
                    active_overnight_ids = set(TechnicianSchedule.objects.filter(
                        tenant=tenant,
                        user_id__in=off_tech_ids,
                        work_date=yesterday,
                        status='ON_DUTY',
                        shift_template__is_overnight=True
                    ).values_list('user_id', flat=True))
                    off_tech_ids -= active_overnight_ids
                if off_tech_ids:
                    available_tech_profiles = available_tech_profiles.exclude(user_id__in=off_tech_ids)
            except Exception:
                pass

            available_techs_count = available_tech_profiles.count()
            if total_techs > 0 and available_techs_count == 0:
                issues.append(f"Không có kỹ thuật viên nào đang rảnh (AVAILABLE) và đang trong ca trực để tiếp nhận khẩn cấp ngay (Tổng số KTV: {total_techs}).")

            # Cảnh báo nếu kỹ thuật viên đang rảnh vẫn còn nhiều công việc phải xử lý
            if available_techs_count > 0:
                avail_user_ids = list(available_tech_profiles.values_list('user_id', flat=True))
                heavy_count = WorkOrder.objects.filter(
                    tenant=tenant,
                    assigned_to_id__in=avail_user_ids,
                    status__in=['ASSIGNED', 'IN_PROGRESS']
                ).count()
                if heavy_count > 0:
                    warnings.append(f"Lưu ý: Có {heavy_count} phiếu ASSIGNED/IN_PROGRESS đang tồn đọng trên nhóm KTV khả dụng; Hungarian sẽ tính toán dư địa giờ công & deadline để tránh quá tải.")
        else:
            # Kiểm tra lịch kỹ thuật viên trong nhiều ngày cho thuật toán di truyền
            start_d = start_date or local_today
            end_d = end_date if (end_date and end_date >= start_d) else (start_d + timedelta(days=horizon_days - 1))
            eff_horizon = max(1, (end_d - start_d).days + 1)

            sched_rows = list(
                TechnicianSchedule.objects.filter(
                    tenant=tenant,
                    work_date__range=(start_d - timedelta(days=1), end_d)
                ).select_related('shift_template')
            )
            has_any_sched = len(sched_rows) > 0
            sched_by_user = {}
            for s in sched_rows:
                sched_by_user.setdefault(s.user_id, []).append(s)

            candidate_profiles = TechnicianProfile.objects.filter(
                tenant=tenant,
                user__status='ACTIVE'
            ).filter(
                Q(user__roles__permissions__id='work_order:execute') |
                Q(user__roles__isnull=True) |
                Q(user__roles__permissions__isnull=True, user__roles__name__icontains='TECH')
            ).distinct().select_related('user')

            available_techs_count = 0
            for tp in candidate_profiles:
                if has_any_sched:
                    wins, _, _, _ = build_shift_windows(
                        sched_by_user.get(tp.user_id, []),
                        current_time=now,
                        planning_start_date=start_d,
                        planning_horizon_days=eff_horizon
                    )
                    if wins:
                        available_techs_count += 1
                else:
                    if tp.is_on_duty and tp.availability_status == 'AVAILABLE':
                        available_techs_count += 1

            if total_techs > 0 and available_techs_count == 0:
                issues.append(f"Không có kỹ thuật viên nào có ca trực khả dụng trong khoảng {start_d.strftime('%d/%m')} – {end_d.strftime('%d/%m')} (Tổng số KTV: {total_techs}).")

        # 2. Đánh giá phiếu công việc
        eligible_wos_count = 0
        blocked_wos_count = 0

        if work_order_ids and len(work_order_ids) > 0:
            selected_wos = list(
                WorkOrder.objects.filter(tenant=tenant, id__in=work_order_ids)
                .select_related('depends_on_wo', 'asset')
            )
            if algorithm == 'GENETIC':
                allowed_sel = ['CREATED', 'PENDING'] + (['ASSIGNED'] if allow_reassign_assigned else [])
                active_selected = [w for w in selected_wos if w.status in allowed_sel]
                if not active_selected:
                    issues.append("Các phiếu đã chọn không ở trạng thái CREATED/PENDING" + (" (hoặc ASSIGNED khi bật tái phân công)." if not allow_reassign_assigned else "."))
                else:
                    eligible_wos, blocked_wos = _filter_ga_batch_dependencies(active_selected)
                    eligible_wos_count = len(eligible_wos)
                    blocked_wos_count = len(blocked_wos)
                    if not eligible_wos:
                        issues.append(f"Tất cả {len(active_selected)} phiếu được chọn đều bị chặn bởi phiếu tiên quyết ngoài phạm vi.")
            else:
                active_selected = [w for w in selected_wos if w.status == 'CREATED']
                if not active_selected:
                    issues.append("Các phiếu công việc được chọn không còn ở trạng thái CREATED để điều phối tức thời 1-1.")
                else:
                    eligible_wos, blocked_wos = filter_task_dependencies(active_selected)
                    eligible_wos_count = len(eligible_wos)
                    blocked_wos_count = len(blocked_wos)
                    if not eligible_wos:
                        issues.append(f"Tất cả {len(active_selected)} phiếu được chọn đều đang bị khóa do phụ thuộc vào công việc khác chưa hoàn tất.")
        else:
            if algorithm == 'HUNGARIAN':
                created_wos = list(
                    WorkOrder.objects.filter(tenant=tenant, status='CREATED')
                    .select_related('depends_on_wo', 'asset')
                )
                if not created_wos:
                    issues.append("Không có phiếu công việc nào ở trạng thái chờ phân công (CREATED). Hãy tạo phiếu mới hoặc tích chọn cụ thể các phiếu cần gán.")
                else:
                    eligible_wos, blocked_wos = filter_task_dependencies(created_wos)
                    eligible_wos_count = len(eligible_wos)
                    blocked_wos_count = len(blocked_wos)
                    if not eligible_wos:
                        issues.append(f"Tất cả {len(created_wos)} phiếu công việc mới đều đang bị khóa do phụ thuộc vào công việc khác chưa hoàn tất.")
            else:
                start_d = start_date or local_today
                end_d = end_date if (end_date and end_date >= start_d) else (start_d + timedelta(days=horizon_days - 1))
                vn_tz = ZoneInfo("Asia/Ho_Chi_Minh")
                horizon_cutoff_dt = datetime(end_d.year, end_d.month, end_d.day, 23, 59, 59, tzinfo=vn_tz)
                time_window_q = Q(deadline__isnull=True) | Q(deadline__lte=horizon_cutoff_dt)

                ga_wo_qs = WorkOrder.objects.filter(tenant=tenant).exclude(status__in=['COMPLETED', 'CANCELED', 'CANCELLED', 'IN_PROGRESS', 'ON_HOLD'])
                if floorplan_id:
                    fp_id_str = str(floorplan_id)
                    ga_wo_qs = ga_wo_qs.filter(
                        Q(asset__location__parent_id=fp_id_str) |
                        Q(asset__location_id=fp_id_str) |
                        Q(zone_id__in=list(Location.objects.filter(parent_id=fp_id_str).values_list('code', flat=True)))
                    )

                target_statuses = ['CREATED', 'PENDING'] + (['ASSIGNED'] if allow_reassign_assigned else [])
                candidate_qs = ga_wo_qs.filter(status__in=target_statuses)
                candidate_in_window = candidate_qs.filter(time_window_q)
                target_wos = list((candidate_in_window if candidate_in_window.exists() else candidate_qs).select_related('depends_on_wo'))

                if not target_wos:
                    issues.append("Không có phiếu công việc CREATED/PENDING nào cần lập lịch trong phạm vi đã chọn.")
                else:
                    eligible_wos, blocked_wos = _filter_ga_batch_dependencies(target_wos)
                    eligible_wos_count = len(eligible_wos)
                    blocked_wos_count = len(blocked_wos)
                    if not eligible_wos:
                        issues.append(f"Tất cả {len(target_wos)} phiếu công việc đều bị khóa bởi phiếu tiên quyết ngoài phạm vi.")

        can_run = (len(issues) == 0)
        algo_display_name = "Điều phối tức thời 1-1 (Hungarian)" if algorithm == 'HUNGARIAN' else "Lập lịch nhiều ca / nhiều ngày (Genetic Algorithm)"

        return success_response({
            "canRun": can_run,
            "algorithm": algorithm,
            "algorithmName": algo_display_name,
            "issues": issues,
            "warnings": warnings,
            "summary": {
                "totalTechnicians": total_techs,
                "availableTechnicians": available_techs_count,
                "eligibleWorkOrders": eligible_wos_count,
                "blockedWorkOrders": blocked_wos_count
            }
        })


class WorkOrderEvaluateAlertView(APIView):
    """
    Task 11.8: Cây quyết định phân tích dữ liệu cảnh báo và sinh gợi ý Checklist
    POST /api/v1/work-orders/evaluate-alert/
    """
    permission_classes = [IsAuthenticated]

    # Tiếp nhận và xử lý dữ liệu gửi lên qua WorkOrderEvaluateAlertView (truy vấn Asset, AssetAnomalyAlert).
    def post(self, request):
        if not (HasPermission('work_order:create')().has_permission(request, self) or
                HasPermission('work_order:update')().has_permission(request, self) or
                request.user.is_superuser or
                HasPermission('system:admin')().has_permission(request, self)):
            self.permission_denied(request)

        data = request.data or {}
        asset_id = data.get('assetId') or data.get('asset_id')
        alert_id = data.get('alertId') or data.get('alert_id')
        z_score_raw = data.get('anomalyZscore') or data.get('anomaly_zscore') or data.get('z_score')
        rul_raw = data.get('currentRulDays') or data.get('current_rul_days') or data.get('rul_days')
        cost_raw = data.get('estimatedCost') or data.get('estimated_cost')
        recurrence_raw = data.get('recurrenceCount') or data.get('recurrence_count')

        tenant = getattr(request.user, 'tenant', None)
        from assets.models import Asset, AssetAnomalyAlert
        from algorithms.decision_tree_hsm import DecisionTreeChecklistEngine

        asset = None
        if asset_id:
            asset_qs = Asset.objects.all()
            if tenant:
                asset_qs = asset_qs.filter(tenant=tenant)
            asset = asset_qs.filter(id=asset_id).first()

        alert = None
        if alert_id:
            alert_qs = AssetAnomalyAlert.objects.all()
            if tenant:
                alert_qs = alert_qs.filter(tenant=tenant)
            alert = alert_qs.filter(id=alert_id).first()
            if alert and not asset:
                asset = alert.asset

        # Đọc số thực và xử lý đầu vào thiếu.
        def _safe_float(val):
            if val is not None and str(val).strip() != '':
                try:
                    return float(val)
                except (ValueError, TypeError):
                    return None
            return None

        # Đọc số nguyên và xử lý đầu vào thiếu.
        def _safe_int(val):
            if val is not None and str(val).strip() != '':
                try:
                    return int(val)
                except (ValueError, TypeError):
                    return None
            return None

        evaluation = DecisionTreeChecklistEngine.evaluate(
            asset=asset,
            alert=alert,
            z_score=_safe_float(z_score_raw),
            rul_days=_safe_float(rul_raw),
            estimated_cost=_safe_float(cost_raw),
            recurrence_count=_safe_int(recurrence_raw),
            tenant=tenant
        )

        return success_response(evaluation, message="Đánh giá Cây quyết định thành công")


# TRA CỨU | API lùi bước đại tu trong máy trạng thái HSM.
class WorkOrderHsmRollbackView(APIView):
    """
    Task 11.8: Quản đốc yêu cầu làm lại (Rollback checklist chạy thử về sửa chữa)
    POST /api/v1/work-orders/{wo_id}/hsm-rollback/
    """
    permission_classes = [IsAuthenticated]

    # Tiếp nhận và xử lý dữ liệu gửi lên qua WorkOrderHsmRollbackView (truy vấn WorkOrder).
    def post(self, request, wo_id):
        if not (HasPermission('work_order:reassign')().has_permission(request, self) or
                HasPermission('work_order:update')().has_permission(request, self) or
                request.user.is_superuser or
                HasPermission('system:admin')().has_permission(request, self)):
            self.permission_denied(request)

        tenant = getattr(request.user, 'tenant', None)
        query = WorkOrder.objects.all()
        if tenant:
            query = query.filter(tenant=tenant)
        wo = query.filter(id=wo_id).first()
        if not wo:
            return Response({"success": False, "message": "Work Order không tồn tại"}, status=status.HTTP_404_NOT_FOUND)

        data = request.data or {}
        reason = data.get('reason')
        if not reason:
            return Response({"success": False, "message": "Lý do lùi bước kỹ thuật là bắt buộc."}, status=status.HTTP_400_BAD_REQUEST)

        vib_raw = (
            data.get('recheckVibration') or data.get('recheck_vibration') or
            data.get('vibrationReading') or data.get('vibration_reading')
        )
        temp_raw = (
            data.get('recheckTemperature') or data.get('recheck_temperature') or
            data.get('temperatureReading') or data.get('temperature_reading')
        )

        # Chuyển dữ liệu nhập thành số thực.
        def _parse_flt(val):
            if val is not None and str(val).strip() != '':
                try:
                    return float(val)
                except (ValueError, TypeError):
                    return None
            return None

        from algorithms.decision_tree_hsm import DecisionTreeChecklistEngine
        try:
            transition, reverted_count = DecisionTreeChecklistEngine.rollback_work_order(
                work_order=wo,
                user=request.user,
                reason=reason,
                vibration_reading=_parse_flt(vib_raw),
                temperature_reading=_parse_flt(temp_raw)
            )
        except ValidationError as val_err:
            return Response({"success": False, "message": str(val_err.message if hasattr(val_err, 'message') else val_err)}, status=status.HTTP_400_BAD_REQUEST)

        updated_checklists = list(wo.checklists.all().values(
            'id', 'item_name', 'is_completed', 'input_type', 'expected_value', 'actual_value', 'is_mandatory', 'stage'
        ))
        for c in updated_checklists:
            c['id'] = str(c['id'])

        return success_response({
            "workOrderId": str(wo.id),
            "status": wo.status,
            "revertedChecklistsCount": reverted_count,
            "transitionId": str(transition.id),
            "checklists": updated_checklists
        }, message="Đã thực hiện lùi bước quy trình (Rollback) thành công.")


# TRA CỨU | API tạm dừng quy trình đại tu HSM.
class WorkOrderHsmHoldView(APIView):
    """
    Task 11.8: Kích hoạt tạm hoãn ON_HOLD hoặc tiếp tục RESUME
    POST /api/v1/work-orders/{wo_id}/hsm-hold/
    """
    permission_classes = [IsAuthenticated]

    # Tiếp nhận và xử lý dữ liệu gửi lên qua WorkOrderHsmHoldView (truy vấn WorkOrder).
    def post(self, request, wo_id):
        if not (HasPermission('work_order:update')().has_permission(request, self) or
                HasPermission('work_order:reassign')().has_permission(request, self) or
                request.user.is_superuser or
                HasPermission('system:admin')().has_permission(request, self)):
            self.permission_denied(request)

        tenant = getattr(request.user, 'tenant', None)
        query = WorkOrder.objects.all()
        if tenant:
            query = query.filter(tenant=tenant)
        wo = query.filter(id=wo_id).first()
        if not wo:
            return Response({"success": False, "message": "Work Order không tồn tại"}, status=status.HTTP_404_NOT_FOUND)

        data = request.data or {}
        action = data.get('action')
        if not action:
            action = 'RESUME' if wo.is_on_hold else 'HOLD'
        action = str(action).upper().strip()

        from algorithms.decision_tree_hsm import DecisionTreeChecklistEngine
        notes = data.get('notes', '')

        if action == 'HOLD':
            if wo.status != 'IN_PROGRESS':
                return Response({"success": False, "message": "Chỉ có thể tạm hoãn phiếu đang thực hiện (IN_PROGRESS)"}, status=status.HTTP_400_BAD_REQUEST)
            hold_reason = data.get('holdReason') or data.get('hold_reason') or 'WAITING_PARTS'
            transition = DecisionTreeChecklistEngine.hold_work_order(wo, request.user, hold_reason=hold_reason, notes=notes)
            msg = "Đã tạm hoãn Work Order và đóng băng thời gian tính SLA."
        elif action == 'RESUME':
            if not wo.is_on_hold and wo.status != 'ON_HOLD':
                return Response({"success": False, "message": "Phiếu hiện không ở trạng thái tạm hoãn"}, status=status.HTTP_400_BAD_REQUEST)
            transition = DecisionTreeChecklistEngine.resume_work_order(wo, request.user, notes=notes)
            msg = "Đã tiếp tục thực hiện Work Order."
        else:
            return Response({"success": False, "message": f"Action '{action}' không hợp lệ. Phải là HOLD hoặc RESUME."}, status=status.HTTP_400_BAD_REQUEST)

        return success_response({
            "workOrderId": str(wo.id),
            "isOnHold": wo.is_on_hold,
            "status": wo.status,
            "holdReason": wo.hold_reason,
            "holdAccumulatedSeconds": wo.hold_accumulated_seconds,
            "transitionId": str(transition.id)
        }, message=msg)



