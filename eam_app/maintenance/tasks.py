# Tác vụ chạy nền phục vụ bảo trì định kỳ.
from celery import shared_task
from django.utils import timezone
from django.db import transaction
from maintenance.models import PmPlanAssignment, PmPlan
from workorders.models import WorkOrder, WorkOrderChecklistItem, WorkOrderMaterial
from assets.models import MeterReading, SparePart
import logging

logger = logging.getLogger(__name__)

# Xét điều kiện đến hạn để quyết định tạo phiếu bảo trì.
# TRA CỨU | Bảo trì định kỳ. Kiểm tra điều kiện đến hạn để sinh phiếu công việc.
@shared_task
def evaluate_triggers():
    active_assignments = PmPlanAssignment.objects.filter(status='ACTIVE')
    now = timezone.now()
    
    for assignment in active_assignments:
        pm_plan = assignment.pm_plan
        should_trigger = False
        next_due_date = now
        
        source_reference = f"PM_{pm_plan.id}_ASSET_{assignment.asset_id}"
        
        if pm_plan.trigger_type == 'TIME':
            reference_date = assignment.last_triggered_at or assignment.created_at
            
            if pm_plan.is_floating_schedule:
                last_completed_wo = WorkOrder.objects.filter(
                    source_reference=source_reference, 
                    status='COMPLETED'
                ).order_by('-completed_at').first()
                if last_completed_wo and last_completed_wo.completed_at:
                    reference_date = last_completed_wo.completed_at
                    
            due_date = reference_date
            if pm_plan.interval_unit and pm_plan.interval_value:
                interval = int(pm_plan.interval_value)
                if interval > 0:
                    from dateutil.relativedelta import relativedelta
                    if pm_plan.interval_unit == 'DAYS':
                        due_date += relativedelta(days=interval)
                    elif pm_plan.interval_unit == 'WEEKS':
                        due_date += relativedelta(weeks=interval)
                    elif pm_plan.interval_unit == 'MONTHS':
                        due_date += relativedelta(months=interval)
                    elif pm_plan.interval_unit == 'YEARS':
                        due_date += relativedelta(years=interval)
                        
            generation_date = due_date
            if pm_plan.lead_time_days > 0:
                generation_date = due_date - timezone.timedelta(days=pm_plan.lead_time_days)
                
            if generation_date <= now:
                should_trigger = True
                next_due_date = due_date
                
        elif pm_plan.trigger_type in ['METER', 'USAGE']:
            latest_reading = MeterReading.objects.filter(asset_id=assignment.asset_id).order_by('-reading_date').first()
            if latest_reading:
                current_reading = latest_reading.reading_value
                reference_reading = assignment.last_triggered_meter or assignment.baseline_meter_reading or 0
                threshold = pm_plan.interval_value or 0
                
                if current_reading - reference_reading >= threshold and threshold > 0:
                    should_trigger = True
                    next_due_date = now
                    
        if should_trigger:
            if pm_plan.suppress_if_pending:
                has_pending = WorkOrder.objects.filter(
                    source_reference=source_reference
                ).exclude(status__in=['COMPLETED', 'CANCELLED']).exists()
                if has_pending:
                    continue
                    
            with transaction.atomic():
                # Khóa lượt phân công trong giao dịch để hai tác vụ không cùng sửa mốc đến hạn.
                assignment = PmPlanAssignment.all_objects.select_for_update().filter(id=assignment.id, status='ACTIVE').first()
                if not assignment:
                    continue
                # Khi bật tùy chọn này, phiếu cùng nguồn chưa kết thúc sẽ chặn việc tạo thêm phiếu.
                if pm_plan.suppress_if_pending:
                    has_pending = WorkOrder.objects.filter(
                        source_reference=source_reference
                    ).exclude(status__in=['COMPLETED', 'CANCELLED']).exists()
                    if has_pending:
                        continue

                # Cập nhật phân công
                assignment.last_triggered_at = next_due_date
                if pm_plan.trigger_type in ['METER', 'USAGE']:
                    latest_reading = MeterReading.objects.filter(asset_id=assignment.asset_id).order_by('-reading_date').first()
                    if latest_reading:
                        assignment.last_triggered_meter = latest_reading.reading_value
                assignment.save()
                
                # Xác định tọa độ và khu vực từ tài sản hoặc vị trí đặt máy
                target_asset = assignment.asset
                asset_loc = getattr(target_asset, 'location', None)
                coords_x = target_asset.coords_x if target_asset.coords_x is not None else (float(asset_loc.center_x) if asset_loc and asset_loc.center_x is not None else 0.0)
                coords_y = target_asset.coords_y if target_asset.coords_y is not None else (float(asset_loc.center_y) if asset_loc and asset_loc.center_y is not None else 0.0)
                floor_level = int(target_asset.floor_level if target_asset.floor_level is not None else (asset_loc.floor_level if asset_loc and asset_loc.floor_level is not None else 1))
                zone_id = target_asset.zone_id or (asset_loc.code if asset_loc else '')
                
                # Lấy mã phụ tùng cần dùng để GA tính lộ trình qua kho
                spare_part_ids = [str(m.spare_part_id) for m in pm_plan.materials.all()]

                # Tạo phiếu công việc
                wo = WorkOrder.objects.create(
                    tenant_id=assignment.tenant_id,
                    asset_id=assignment.asset_id,
                    title=f"PM: {pm_plan.name} for {target_asset.name}",
                    description=pm_plan.description,
                    type="PREVENTIVE",
                    priority="MEDIUM",
                    status="CREATED",
                    maintenance_action=getattr(pm_plan, 'maintenance_action', 'GENERAL'),
                    deadline=next_due_date,
                    estimated_duration_minutes=pm_plan.estimated_duration_minutes,
                    source_reference=source_reference,
                    assigned_to=pm_plan.assignee,
                    coords_x=coords_x,
                    coords_y=coords_y,
                    floor_level=floor_level,
                    zone_id=zone_id,
                    required_skill='GENERAL',
                    min_skill_level=1,
                    required_tools=getattr(pm_plan, 'required_tools', []) or [],
                    required_spare_parts=spare_part_ids
                )
                
                # Gửi thông báo sinh phiếu bảo trì định kỳ
                from notifications.services import notify_pm_work_order_generated, notify_spare_part_low_stock
                notify_pm_work_order_generated(pm_plan, wo, asset=target_asset)
                
                # Tạo danh sách kiểm tra
                for pc in pm_plan.checklists.all():
                    WorkOrderChecklistItem.objects.create(
                        tenant_id=assignment.tenant_id,
                        work_order=wo,
                        item_name=pc.item_name,
                        input_type=pc.input_type,
                        expected_value=pc.expected_value,
                        is_mandatory=pc.is_mandatory,
                        is_completed=False
                    )
                    
                # Tạo danh sách vật tư
                from decimal import Decimal
                from assets.models import StockTransaction
                for pm in pm_plan.materials.all():
                    part = SparePart.all_objects.select_for_update().filter(id=pm.spare_part_id).first()
                    if not part:
                        continue
                    req_qty = Decimal(str(pm.quantity))
                    if req_qty <= Decimal('0'):
                        continue

                    deducted_qty = Decimal('0')
                    if part.quantity_in_stock is not None:
                        # Chống âm kho bằng cách chỉ trừ khi đủ vật tư
                        if part.quantity_in_stock >= req_qty:
                            part.quantity_in_stock -= req_qty
                            part.save(update_fields=['quantity_in_stock'])
                            deducted_qty = req_qty
                        else:
                            logger.warning(f"Not enough stock for {part.name} in PM {pm_plan.name} (available={part.quantity_in_stock}, required={req_qty})")

                        # Kiểm tra cảnh báo tồn kho thấp
                        notify_spare_part_low_stock(part)
                    else:
                        deducted_qty = req_qty

                    if deducted_qty > Decimal('0'):
                        unit_c = part.unit_cost or Decimal('0.00')
                        pm_mat_cost = (deducted_qty * unit_c).quantize(Decimal('0.01'))

                        WorkOrderMaterial.objects.create(
                            tenant_id=assignment.tenant_id,
                            work_order=wo,
                            spare_part=part,
                            quantity=deducted_qty,
                            actual_cost=pm_mat_cost
                        )
                        cost_center_str = wo.incident_location.name if wo.incident_location else (wo.asset.location.name if wo.asset and wo.asset.location else '')
                        StockTransaction.all_objects.create(
                            tenant=wo.tenant,
                            spare_part=part,
                            work_order=wo,
                            transaction_type='ISSUE',
                            quantity=deducted_qty,
                            unit_price=unit_c,
                            total_amount=pm_mat_cost,
                            cost_center_snapshot=cost_center_str,
                            issue_date=timezone.now(),
                            is_variance_adjustment=False
                        )
                
                logger.info(f"Created PM Work Order {wo.id} from Plan {pm_plan.id}")
