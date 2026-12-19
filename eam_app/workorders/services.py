# Các thao tác nghiệp vụ về phiếu công việc.
import uuid
import logging
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError, NotFound

from workorders.models import WorkOrder
from assets.models import Asset, MeterReading, ToolReservation, AssetAnomalyAlert
from users.models import TechnicianSchedule
from assets.models import Location

logger = logging.getLogger(__name__)


class WorkOrderTransitionService:
    """
    Đầu mối chuyển trạng thái phiếu công việc.
    Đảm bảo tính Idempotent, chống race-condition qua select_for_update,
    phân loại chính xác bảo dưỡng vi mô (MICRO_MAINTENANCE) và đại tu (CORE_REPLACEMENT),
    bảo toàn số đo nghiệm thu sau sửa chữa (POST_REPAIR_ACCEPTANCE).
    """

    # Xử lý các cập nhật liên quan khi hoàn tất phiếu.
    # TRA CỨU | Hoàn thành phiếu công việc. Điểm kiểm tra nghiệm thu và cập nhật trạng thái liên quan.
    @classmethod
    @transaction.atomic
    def complete_work_order(
        cls,
        work_order_id=None,
        user=None,
        resolution_notes='',
        maintenance_action=None,
        actual_duration_minutes=None,
        post_repair_data=None,
        tenant_id=None,
        warranty_covered_amount=None,
        insurance_covered_amount=None,
        vendor_cost=None,
        work_order=None,
        performed_by=None
    ):
        if work_order is not None and work_order_id is None:
            work_order_id = work_order.id if hasattr(work_order, 'id') else work_order
        if performed_by is not None and user is None:
            user = performed_by

        # Khóa phiếu khi đọc trong giao dịch để các yêu cầu hoàn tất đồng thời được xử lý lần lượt.
        query = WorkOrder.objects.select_for_update()
        if tenant_id:
            query = query.filter(tenant_id=tenant_id)

        wo = query.filter(id=work_order_id).first()
        if not wo:
            raise NotFound("Work Order not found")

        # Lấy vendor_cost từ chi phí đã cấu hình khi yêu cầu không truyền giá trị này
        from decimal import Decimal
        from algorithms.cost_forecasting import CostForecastingService
        if vendor_cost is None:
            if hasattr(wo, 'cost_breakdown') and wo.cost_breakdown and wo.cost_breakdown.vendor_cost is not None:
                vendor_cost = wo.cost_breakdown.vendor_cost
            else:
                vendor_cost = Decimal('0.00')
        else:
            vendor_cost = Decimal(str(vendor_cost))

        if vendor_cost < Decimal('0.00'):
            raise ValidationError("Chi phí thuê ngoài (vendor_cost) không được là số âm.")

        if warranty_covered_amount is None:
            if hasattr(wo, 'cost_breakdown') and wo.cost_breakdown and wo.cost_breakdown.warranty_covered_amount is not None:
                warranty_covered_amount = wo.cost_breakdown.warranty_covered_amount
            else:
                warranty_covered_amount = Decimal('0.00')
        else:
            warranty_covered_amount = Decimal(str(warranty_covered_amount))

        if warranty_covered_amount < Decimal('0.00'):
            raise ValidationError("Chi phí bảo hành (warranty_covered_amount) không được là số âm.")

        if insurance_covered_amount is None:
            if hasattr(wo, 'cost_breakdown') and wo.cost_breakdown and wo.cost_breakdown.insurance_covered_amount is not None:
                insurance_covered_amount = wo.cost_breakdown.insurance_covered_amount
            else:
                insurance_covered_amount = Decimal('0.00')
        else:
            insurance_covered_amount = Decimal(str(insurance_covered_amount))

        if insurance_covered_amount < Decimal('0.00'):
            raise ValidationError("Chi phí bảo hiểm (insurance_covered_amount) không được là số âm.")

        # 1. Idempotency Check: Nếu đã COMPLETED trước đó
        # Khi nhận lại một phiếu đã hoàn thành, xử lý riêng để tránh ghi nhận hai lần.
        if wo.status == 'COMPLETED':
            # Cơ chế tự phục hồi (self-healing): nếu snapshot chi phí bị thiếu do lỗi trước đó, đóng băng ngay
            cost_obj = CostForecastingService.freeze_work_order_cost(
                wo,
                warranty_covered_amount=warranty_covered_amount,
                insurance_covered_amount=insurance_covered_amount,
                vendor_cost=vendor_cost
            )
            wo.actual_cost = cost_obj.net_cost
            if cost_obj.is_capital_overhaul:
                wo.is_capitalized = True
            wo.cost_breakdown = cost_obj
            return wo

        # 2. State Validation: Chỉ có thể hoàn thành từ IN_PROGRESS
        if wo.status != 'IN_PROGRESS':
            raise ValidationError("Work Order can only be completed from IN_PROGRESS state")

        # 3. Kiểm tra mục bắt buộc và giá trị số trong danh sách kiểm tra
        is_hsm_overhaul = (
            wo.severity_level == 'CRITICAL_OVERHAUL' or
            (wo.maintenance_action == 'CORE_REPLACEMENT' and wo.checklists.filter(stage__isnull=False).exists())
        )
        if (wo.severity_level == 'CRITICAL_OVERHAUL') and not wo.checklists.exists():
            raise ValidationError("Không thể hoàn thành phiếu đại tu (CORE_REPLACEMENT): Phiếu chưa có danh mục kiểm tra (Checklist) quy trình.")

        import math

        for item in wo.checklists.all():
            # Kiểm tra ở máy chủ vì trạng thái đánh dấu trên điện thoại có thể chưa đồng bộ đầy đủ.
            if item.is_mandatory:
                if not item.is_completed:
                    raise ValidationError(f"Không thể hoàn thành: Chưa hoàn thành bước bắt buộc '{item.item_name}'")
                if item.input_type == 'NUMBER':
                    val_str = str(item.actual_value or '').strip().replace(',', '.')
                    if not val_str:
                        raise ValidationError(f"Không thể hoàn thành: Mục bắt buộc '{item.item_name}' chưa có số liệu đo kiểm.")
                    try:
                        num_val = float(val_str)
                    except ValueError:
                        raise ValidationError(f"Không thể hoàn thành: Số liệu đo kiểm của mục '{item.item_name}' phải là một số hợp lệ.")

                    if math.isnan(num_val) or math.isinf(num_val):
                        raise ValidationError(f"Không thể hoàn thành: Số liệu đo kiểm của mục '{item.item_name}' không được là NaN hoặc Infinity.")

                    # Chỉ cấm số âm đối với các phép đo độ rung (vibration RMS mm/s) theo ISO 10816
                    is_vibration = any(w in item.item_name.lower() for w in ['rung', 'vibration', 'rms'])
                    if is_vibration and num_val < 0.0:
                        raise ValidationError(f"Không thể hoàn thành: Độ rung của mục '{item.item_name}' không được là số âm ({num_val}).")

                    if item.expected_value:
                        exp_clean = item.expected_value.strip()
                        if exp_clean.startswith('<='):
                            try:
                                threshold = float(exp_clean[2:].strip())
                                if num_val > threshold:
                                    raise ValidationError(
                                        f"Không thể hoàn thành: Giá trị đo '{item.item_name}' ({num_val}) "
                                        f"vượt ngưỡng an toàn cho phép ({item.expected_value}). "
                                        f"Vui lòng thực hiện Lùi bước (Rollback) để căn chỉnh lại."
                                    )
                            except (ValueError, TypeError):
                                pass
                        elif exp_clean.startswith('<'):
                            try:
                                threshold = float(exp_clean[1:].strip())
                                if num_val >= threshold:
                                    raise ValidationError(
                                        f"Không thể hoàn thành: Giá trị đo '{item.item_name}' ({num_val}) "
                                        f"vượt ngưỡng an toàn cho phép ({item.expected_value}). "
                                        f"Vui lòng thực hiện Lùi bước (Rollback) để căn chỉnh lại."
                                    )
                            except (ValueError, TypeError):
                                pass
                        elif exp_clean.startswith('>='):
                            try:
                                threshold = float(exp_clean[2:].strip())
                                if num_val < threshold:
                                    raise ValidationError(
                                        f"Không thể hoàn thành: Giá trị đo '{item.item_name}' ({num_val}) "
                                        f"chưa đạt ngưỡng tối thiểu ({item.expected_value})."
                                    )
                            except (ValueError, TypeError):
                                pass
                        elif exp_clean.startswith('>'):
                            try:
                                threshold = float(exp_clean[1:].strip())
                                if num_val <= threshold:
                                    raise ValidationError(
                                        f"Không thể hoàn thành: Giá trị đo '{item.item_name}' ({num_val}) "
                                        f"chưa đạt ngưỡng tối thiểu ({item.expected_value})."
                                    )
                            except (ValueError, TypeError):
                                pass

        # 4. Kiểm tra yêu cầu đính kèm minh chứng
        if not wo.attachments.exists():
            raise ValidationError("Bắt buộc phải tải lên ít nhất một hình ảnh minh chứng trước khi hoàn thành công việc.")

        now = timezone.now()
        wo.completed_at = now
        # Dấu thời gian này phân biệt phiếu đã xử lý các nghiệp vụ khi hoàn thành với phiếu chỉ mới đổi trạng thái.
        wo.completion_processed_at = now
        wo.status = 'COMPLETED'
        if resolution_notes:
            wo.resolution_notes = resolution_notes.strip()
        if actual_duration_minutes is not None:
            wo.actual_duration_minutes = actual_duration_minutes
        elif wo.actual_start_time:
            net_sec = max(0, int((now - wo.actual_start_time).total_seconds()) - (wo.hold_accumulated_seconds or 0))
            wo.actual_duration_minutes = int(round(net_sec / 60.0))
        
        # Kiểm tra loại bảo trì và giữ nguyên wo.maintenance_action nếu không truyền giá trị mới
        if maintenance_action in ('GENERAL', 'MICRO_MAINTENANCE', 'CORE_REPLACEMENT'):
            wo.maintenance_action = maintenance_action
        elif not wo.maintenance_action:
            if wo.severity_level == 'CRITICAL_OVERHAUL':
                wo.maintenance_action = 'CORE_REPLACEMENT'
            else:
                wo.maintenance_action = 'GENERAL'
        elif wo.severity_level == 'CRITICAL_OVERHAUL':
            wo.maintenance_action = 'CORE_REPLACEMENT'

        # Lấy số đo sau sửa chữa từ bước 4 nếu yêu cầu không gửi số đo trực tiếp
        if not post_repair_data or not isinstance(post_repair_data, dict):
            post_repair_data = {}
        if 'vibration' not in post_repair_data or post_repair_data['vibration'] is None:
            chk_vib = wo.checklists.filter(input_type='NUMBER', item_name__icontains='rung').first()
            if chk_vib and chk_vib.actual_value:
                try:
                    post_repair_data['vibration'] = float(str(chk_vib.actual_value).strip().replace(',', '.'))
                except Exception:
                    pass
        if 'temperature' not in post_repair_data or post_repair_data['temperature'] is None:
            chk_temp = wo.checklists.filter(input_type='NUMBER', item_name__icontains='nhiệt').first()
            if chk_temp and chk_temp.actual_value:
                try:
                    post_repair_data['temperature'] = float(str(chk_temp.actual_value).strip().replace(',', '.'))
                except Exception:
                    pass

        # Ghi nhận số đo sau sửa chữa nếu có
        if post_repair_data and isinstance(post_repair_data, dict):
            if 'vibration' in post_repair_data and post_repair_data['vibration'] is not None:
                vib_f = float(post_repair_data['vibration'])
                if math.isnan(vib_f) or math.isinf(vib_f) or vib_f < 0.0:
                    raise ValidationError("Độ rung nghiệm thu sau sửa chữa không hợp lệ (NaN, Infinity hoặc âm).")
                if vib_f >= 4.5 and wo.maintenance_action == 'CORE_REPLACEMENT':
                    raise ValidationError(
                        f"Không thể hoàn thành: Độ rung nghiệm thu sau sửa chữa ({vib_f} mm/s) vượt ngưỡng an toàn cho phép (<= 4.5 mm/s theo ISO 10816). "
                        f"Vui lòng thực hiện Lùi bước (Rollback) để căn chỉnh lại."
                    )
                wo.post_repair_vibration = vib_f
            if 'temperature' in post_repair_data and post_repair_data['temperature'] is not None:
                temp_f = float(post_repair_data['temperature'])
                if math.isnan(temp_f) or math.isinf(temp_f):
                    raise ValidationError("Nhiệt độ nghiệm thu sau sửa chữa không hợp lệ (NaN hoặc Infinity).")
                if temp_f >= 75.0 and wo.maintenance_action == 'CORE_REPLACEMENT':
                    raise ValidationError(
                        f"Không thể hoàn thành: Nhiệt độ nghiệm thu sau sửa chữa ({temp_f} °C) vượt ngưỡng an toàn cho phép (< 75.0 °C). "
                        f"Vui lòng thực hiện Lùi bước (Rollback) để căn chỉnh lại."
                    )
                wo.post_repair_temperature = temp_f
            if 'load_factor' in post_repair_data and post_repair_data['load_factor'] is not None:
                wo.post_repair_load_factor = float(post_repair_data['load_factor'])

        wo.save()

        # 5. Ghi nhận số đo nghiệm thu sau sửa chữa (POST_REPAIR_ACCEPTANCE) nếu có
        if post_repair_data and isinstance(post_repair_data, dict) and wo.asset:
            cls._record_post_repair_acceptance(wo, post_repair_data, user, now)

        # 6. Điều kiện đặt lại cửa sổ số đo sau sửa chữa
        # CHỈ KHI CORE_REPLACEMENT mới đóng băng dữ liệu cũ và reset baseline RUL!
        if wo.maintenance_action == 'CORE_REPLACEMENT' and wo.asset_id:
            # Đóng băng các số đo cũ trước thời điểm hoàn thành (loại trừ nghiệm thu)
            MeterReading.objects.filter(
                asset_id=wo.asset_id,
                reading_date__lte=now
            ).exclude(
                measurement_phase='POST_REPAIR_ACCEPTANCE'
            ).update(is_pre_repair=True)

            # Cập nhật mốc đại tu và đưa RUL về chế độ hiệu chuẩn lại
            Asset.objects.filter(id=wo.asset_id).update(
                last_core_overhaul_at=now,
                is_phantom_recovery=False,
                rul_risk_level='CALIBRATING'
            )
            from assets.models import AssetRulPrediction
            AssetRulPrediction.objects.filter(
                asset_id=wo.asset_id
            ).update(
                risk_level='CALIBRATING',
                action_taken='CALIBRATING',
                is_phantom_recovery=False
            )

        # 7. Tự động hoàn trả dụng cụ (Auto-return ToolReservations)
        cls._release_tool_reservations(wo, now)

        # 8. Xác định vị trí kỹ thuật viên
        assigned_user = wo.assigned_to or user
        if assigned_user:
            cls._position_technician_on_complete(wo, assigned_user, now)

        # 9. Gửi thông báo hoàn thành
        try:
            from notifications.services import notify_work_order_completed
            notify_work_order_completed(wo, technician=assigned_user)
        except Exception as ex:
            logger.warning(f"Error dispatching work order completion notification: {ex}")

        # 10. Đóng vòng đời AssetAnomalyAlert
        if wo.asset_id:
            if wo.maintenance_action == 'CORE_REPLACEMENT':
                AssetAnomalyAlert.objects.filter(
                    asset_id=wo.asset_id,
                    status__in=['OPEN', 'ACKNOWLEDGED', 'ACTIVE'],
                    created_at__lte=now
                ).filter(
                    Q(draft_work_order=wo) | Q(draft_work_order__isnull=True)
                ).update(
                    status='RESOLVED',
                    message='Đã tự động giải quyết sau khi hoàn thành đại tu bổ máy'
                )
            else:
                # Phiếu bảo trì thông thường chỉ đóng cảnh báo đích danh liên kết với phiếu này
                AssetAnomalyAlert.objects.filter(
                    asset_id=wo.asset_id,
                    status__in=['OPEN', 'ACKNOWLEDGED', 'ACTIVE'],
                    draft_work_order=wo
                ).update(
                    status='RESOLVED',
                    message=f'Đã tự động giải quyết sau khi hoàn thành công việc bảo trì {wo.code}'
                )

        # 11. Task 11.6: Đóng băng bất biến snapshot chi phí và phân tách Gross vs Net Cost (Atomic)
        from algorithms.cost_forecasting import CostForecastingService
        cost_obj = CostForecastingService.freeze_work_order_cost(
            wo,
            warranty_covered_amount=warranty_covered_amount,
            insurance_covered_amount=insurance_covered_amount,
            vendor_cost=vendor_cost
        )
        wo.actual_cost = cost_obj.net_cost
        if cost_obj.is_capital_overhaul:
            wo.is_capitalized = True
        wo.cost_breakdown = cost_obj

        logger.info(f"[KAFKA MOCK] work_orders_topic - work_order.completed: wo_id={wo.id}, action={wo.maintenance_action}")
        return wo

    # Kiểm tra điều kiện chuyển trạng thái của phiếu.
    @classmethod
    def transition(cls, work_order, new_status, user, **kwargs):
        """
        Hàm dùng chung để chuyển trạng thái.
        """
        if new_status == 'COMPLETED':
            return cls.complete_work_order(work_order=work_order, user=user, **kwargs)
        work_order.status = new_status
        work_order.save(update_fields=['status', 'updated_at'])
        return work_order

    # Lưu kết quả kiểm tra sau sửa chữa.
    @classmethod
    def _record_post_repair_acceptance(cls, wo, post_repair_data, user, recorded_at):
        from algorithms.anomaly_detection.physical_bounds import validate_physical_bounds

        round_uuid = uuid.uuid4()
        load_f_raw = post_repair_data.get('load_factor')
        load_f = float(load_f_raw) if load_f_raw is not None else 1.0
        import math
        if math.isnan(load_f) or math.isinf(load_f) or load_f < 0.0:
            raise ValidationError("Hệ số tải trọng (load_factor) không hợp lệ.")

        amb_t = post_repair_data.get('ambient_temperature')
        amb_t_val = None
        if amb_t is not None and str(amb_t).strip() != '':
            amb_t_val = float(amb_t)
            validate_physical_bounds('TEMPERATURE', amb_t_val)

        m_state = str(post_repair_data.get('machine_state') or 'RUNNING')

        # Rung sau sửa chữa (kiểm tra giới hạn vật lý bắt buộc)
        vib_val = post_repair_data.get('vibration')
        if vib_val is not None and str(vib_val).strip() != '':
            vib_f = float(vib_val)
            validate_physical_bounds('VIBRATION', vib_f)
            MeterReading.objects.create(
                tenant=wo.tenant,
                asset=wo.asset,
                work_order=wo,
                metric_code='VIBRATION',
                reading_value=vib_f,
                reading_date=recorded_at,
                unit='mm/s',
                ambient_temperature=amb_t_val,
                load_factor=load_f,
                machine_state=m_state,
                measurement_phase='POST_REPAIR_ACCEPTANCE',
                is_pre_repair=False,
                recorded_by=user if (user and user.is_authenticated) else None,
                round_id=round_uuid,
                remarks=f"Nghiệm thu sau sửa chữa cho phiếu {wo.code or wo.title}"
            )

        # Nhiệt độ sau sửa chữa (kiểm tra giới hạn vật lý bắt buộc)
        temp_val = post_repair_data.get('temperature')
        if temp_val is not None and str(temp_val).strip() != '':
            temp_f = float(temp_val)
            validate_physical_bounds('TEMPERATURE', temp_f)
            MeterReading.objects.create(
                tenant=wo.tenant,
                asset=wo.asset,
                work_order=wo,
                metric_code='TEMPERATURE',
                reading_value=temp_f,
                reading_date=recorded_at,
                unit='°C',
                ambient_temperature=amb_t_val,
                load_factor=load_f,
                machine_state=m_state,
                measurement_phase='POST_REPAIR_ACCEPTANCE',
                is_pre_repair=False,
                recorded_by=user if (user and user.is_authenticated) else None,
                round_id=round_uuid,
                remarks=f"Nghiệm thu sau sửa chữa cho phiếu {wo.code or wo.title}"
            )

    # Giải phóng dụng cụ đã giữ cho phiếu.
    @classmethod
    def _release_tool_reservations(cls, wo, returned_at):
        try:
            active_res = ToolReservation.objects.filter(
                tenant=wo.tenant,
                work_order=wo,
                status__in=['RESERVED', 'IN_USE']
            )
            for r in active_res:
                r.status = 'RETURNED'
                r.returned_at = returned_at
                r.save(update_fields=['status', 'returned_at', 'updated_at'])
                if r.tool:
                    r.tool.available_quantity = r.tool.available_quantity + r.reserved_quantity
                    r.tool.save(update_fields=['available_quantity', 'updated_at'])
                if r.tool_instance:
                    r.tool_instance.status = 'AVAILABLE'
                    r.tool_instance.save(update_fields=['status', 'updated_at'])
        except Exception as ex:
            logger.warning(f"Lỗi hoàn trả dụng cụ cho WO {wo.id}: {ex}")

    # Cập nhật vị trí kỹ thuật viên sau khi hoàn tất.
    @classmethod
    def _position_technician_on_complete(cls, wo, technician_user, now):
        try:
            if hasattr(technician_user, 'technician_profile'):
                from django.utils import timezone as dj_tz
                from workorders.models import WorkOrder
                local_today = dj_tz.localtime(now).date()
                tp = technician_user.technician_profile
                still_in_progress = WorkOrder.objects.filter(
                    tenant=wo.tenant,
                    assigned_to=technician_user,
                    status='IN_PROGRESS'
                ).exclude(id=wo.id).exists()
                tp.availability_status = 'BUSY' if still_in_progress else 'AVAILABLE'
                today_sched = TechnicianSchedule.objects.filter(
                    tenant=wo.tenant,
                    user=technician_user,
                    work_date=local_today,
                    status='ON_DUTY'
                ).first()
                if today_sched and today_sched.duty_zone_id:
                    loc = Location.objects.filter(tenant=wo.tenant, code=today_sched.duty_zone_id).first()
                    if loc:
                        tp.zone_id = loc.code
                        tp.coords_x = loc.center_x or 25.0
                        tp.coords_y = loc.center_y or 20.0
                        tp.floor_level = loc.floor_level or 1
                tp.save()
        except Exception as ex:
            logger.warning(f"Lỗi định vị kỹ thuật viên sau hoàn thành WO {wo.id}: {ex}")

    # Hoàn vật tư đã xuất, đối chiếu lượng đã trả để tránh cộng trùng.
    @classmethod
    @transaction.atomic
    def restore_work_order_inventory(cls, wo):
        """
        Hoàn trả tồn kho an toàn, lũy kế theo số lượng giao dịch (quantity-based),
        tạo StockTransaction RETURN và chống hoàn trả trùng lặp (Idempotent).
        Hỗ trợ nhiều dòng vật tư cùng spare_part.
        """
        from decimal import Decimal
        from django.db.models import Sum
        from assets.models import SparePart, StockTransaction
        cost_center_str = wo.incident_location.name if wo.incident_location else (wo.asset.location.name if wo.asset and wo.asset.location else '')

        part_ids = set(wo.materials.values_list('spare_part_id', flat=True))
        issue_part_ids = set(StockTransaction.all_objects.filter(
            tenant=wo.tenant,
            work_order=wo,
            transaction_type='ISSUE'
        ).values_list('spare_part_id', flat=True))
        all_part_ids = part_ids | issue_part_ids

        for pid in all_part_ids:
            # Khóa đúng dòng vật tư của doanh nghiệp trước khi cộng trả, tránh ghi đè một lần xuất kho khác.
            part = SparePart.objects.select_for_update().filter(id=pid, tenant=wo.tenant).first()
            if not part:
                continue

            issued_qty = StockTransaction.all_objects.filter(
                tenant=wo.tenant,
                work_order=wo,
                spare_part=part,
                transaction_type='ISSUE'
            ).aggregate(s=Sum('quantity'))['s'] or Decimal('0')

            returned_qty = StockTransaction.all_objects.filter(
                tenant=wo.tenant,
                work_order=wo,
                spare_part=part,
                transaction_type='RETURN'
            ).aggregate(s=Sum('quantity'))['s'] or Decimal('0')

            # Fallback cho WO kế thừa / chưa có StockTransaction ISSUE riêng:
            # Nếu hoàn toàn không có ISSUE nhưng có WorkOrderMaterial, lấy mat_qty làm mức xuất ban đầu
            if issued_qty <= Decimal('0'):
                mat_qty = wo.materials.filter(spare_part=part).aggregate(s=Sum('quantity'))['s'] or Decimal('0')
                if mat_qty > Decimal('0'):
                    issued_qty = mat_qty
                    issued_amt = mat_qty * (part.unit_cost or Decimal('0.00'))
                else:
                    continue
            else:
                issued_amt = StockTransaction.all_objects.filter(
                    tenant=wo.tenant,
                    work_order=wo,
                    spare_part=part,
                    transaction_type='ISSUE'
                ).aggregate(s=Sum('total_amount'))['s'] or Decimal('0')

            remaining = max(Decimal('0'), issued_qty - returned_qty)
            if remaining > Decimal('0'):
                # Định giá RETURN dựa trên giao dịch ISSUE gốc hoặc unit_cost lịch sử
                returned_amt = StockTransaction.all_objects.filter(
                    tenant=wo.tenant,
                    work_order=wo,
                    spare_part=part,
                    transaction_type='RETURN'
                ).aggregate(s=Sum('total_amount'))['s'] or Decimal('0')

                remaining_amt = max(Decimal('0'), issued_amt - returned_amt)
                unit_c = (remaining_amt / remaining).quantize(Decimal('0.01')) if remaining > Decimal('0') else Decimal('0.00')
                ret_amt = remaining_amt

                StockTransaction.all_objects.create(
                    tenant=wo.tenant,
                    spare_part=part,
                    work_order=wo,
                    transaction_type='RETURN',
                    quantity=remaining,
                    unit_price=unit_c,
                    total_amount=ret_amt,
                    cost_center_snapshot=cost_center_str,
                    issue_date=timezone.now(),
                    is_variance_adjustment=False
                )
                if part.quantity_in_stock is not None:
                    part.quantity_in_stock += remaining
                    part.save(update_fields=['quantity_in_stock'])

    # Hủy các lượt giữ chỗ theo phiếu.
    @classmethod
    def cancel_work_order_reservations(cls, wo):
        """
        Hủy đặt dụng cụ và giải phóng tài nguyên dụng cụ về trạng thái AVAILABLE.
        """
        from assets.models import ToolReservation
        try:
            active_res = ToolReservation.objects.filter(
                tenant=wo.tenant,
                work_order=wo,
                status__in=['RESERVED', 'IN_USE']
            )
            for r in active_res:
                r.status = 'CANCELLED'
                r.save(update_fields=['status'])
                if r.tool:
                    r.tool.available_quantity = r.tool.available_quantity + r.reserved_quantity
                    r.tool.save(update_fields=['available_quantity'])
                if r.tool_instance:
                    r.tool_instance.status = 'AVAILABLE'
                    r.tool_instance.save(update_fields=['status'])
        except Exception as ex:
            logger.warning(f"Error cancelling tool reservations for WO {wo.id}: {ex}")
