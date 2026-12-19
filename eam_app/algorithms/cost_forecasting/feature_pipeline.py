# [Dự báo chi phí QRF] Chuẩn bị dữ liệu lịch sử cho dự báo chi phí.
"""
Feature Engineering Pipeline cho Dự báo Chi phí & Ngân sách Bảo trì (Task 11.6).
Trích xuất 16 đặc trưng chuỗi thời gian đa biến, bóc tách nợ kỹ thuật tồn đọng,
nghĩa vụ tài chính RUL 11.5, loại trừ CapEx và cắt tỉa tài sản đã thanh lý.
"""
import calendar
import datetime
import math
from decimal import Decimal
from typing import Dict, List, Optional, Tuple, Any

import numpy as np
from django.db.models import Sum, Q, Count, F
from django.utils import timezone

from assets.models import Asset, SparePart, StockTransaction
from workorders.models import WorkOrder, WorkOrderCost, LaborLog
from algorithms.cost_forecasting.constants import (
    FEATURE_NAMES,
    MIN_MONTHS_TRAINING_DATA,
    DEFAULT_LABOR_HOURLY_RATE,
    PM_WORK_ORDER_TYPES,
    CM_WORK_ORDER_TYPES,
    normalize_rate_coefficient,
)


# Tính chi phí vật tư thực dùng sau khi trừ phần hoàn kho.
def get_actual_consumption_net_cost(
    tenant,
    start_date: datetime.date,
    end_date: datetime.date,
    cost_center: Optional[str] = None,
    wo_types: Optional[Tuple[str, ...]] = None,
    exclude_pm: bool = False,
) -> Decimal:
    """
    Quy tắc 5 & 6: Tính chi phí tiêu hao thực tế (loại bỏ 100% nhập kho lưu trữ RECEIPT).
    Chỉ lấy phụ tùng đã xuất vào WorkOrder completed trừ đi nhập trả thừa,
    cộng giờ công thợ theo kế toán dồn tích, bóc tách CapEx và khấu trừ tài sản đã thanh lý.
    Hỗ trợ lọc tách biệt theo loại Work Order (wo_types / exclude_pm) trên CẢ completed_wos
    và prior_completed_wos để tách bạch PM vs CM, tuyệt đối không cộng trùng hoặc trừ chéo RETURN/ADJUSTMENT.
    """
    # 1. Danh sách ID tài sản đã thanh lý cần cắt tỉa (Rule 7)
    disposed_asset_ids = set(Asset.all_objects.filter(
        tenant=tenant,
        status__in=['DISPOSED', 'RETIRED', 'SCRAPPED', 'SOLD']
    ).values_list('id', flat=True))

    # 2. Toàn bộ Work Order hoàn tất trong kỳ (loại trừ tài sản đã thanh lý)
    completed_wos = WorkOrder.all_objects.filter(
        tenant=tenant,
        status='COMPLETED',
        completed_at__date__gte=start_date,
        completed_at__date__lte=end_date
    ).exclude(asset_id__in=disposed_asset_ids).select_related('asset', 'incident_location', 'asset__location')

    # Hạch toán các giao dịch biến động sau nghiệm thu (RETURN, ADJUSTMENT) phát sinh TRONG KỲ [start_date, end_date]
    # đối với các Work Order đã hoàn thành trước start_date
    prior_completed_wos = WorkOrder.all_objects.filter(
        tenant=tenant,
        status='COMPLETED',
        completed_at__date__lt=start_date
    ).exclude(asset_id__in=disposed_asset_ids)

    if wo_types:
        completed_wos = completed_wos.filter(type__in=list(wo_types))
        prior_completed_wos = prior_completed_wos.filter(type__in=list(wo_types))
    elif exclude_pm:
        completed_wos = completed_wos.exclude(type__in=list(PM_WORK_ORDER_TYPES))
        prior_completed_wos = prior_completed_wos.exclude(type__in=list(PM_WORK_ORDER_TYPES))

    if cost_center:
        prior_completed_wos = prior_completed_wos.filter(
            (Q(cost_breakdown__is_cost_frozen=True) & Q(cost_breakdown__cost_center_snapshot=cost_center)) |
            (
                (Q(cost_breakdown__isnull=True) | Q(cost_breakdown__is_cost_frozen=False)) & (
                    Q(incident_location__name=cost_center) |
                    (Q(incident_location__isnull=True) & Q(asset__location__name=cost_center))
                )
            )
        )

    prior_completed_wos = prior_completed_wos.exclude(
        Q(is_capitalized=True) |
        Q(maintenance_action='CORE_REPLACEMENT') |
        Q(cost_breakdown__is_capital_overhaul=True)
    )

    prior_post_txs = StockTransaction.all_objects.filter(
        tenant=tenant,
        work_order__in=prior_completed_wos,
        transaction_type__in=['ISSUE', 'ADJUSTMENT', 'RETURN'],
        issue_date__date__gte=start_date,
        issue_date__date__lte=end_date
    ).filter(
        Q(work_order__cost_breakdown__isnull=True) |
        Q(work_order__cost_breakdown__is_cost_frozen=False) |
        Q(work_order__cost_breakdown__cost_frozen_at__isnull=True) |
        Q(issue_date__gt=F('work_order__cost_breakdown__cost_frozen_at')) |
        Q(created_at__gt=F('work_order__cost_breakdown__cost_frozen_at'))
    )

    if not completed_wos.exists() and not prior_post_txs.exists():
        return Decimal('0.00')

    # Bản đồ snapshot chi phí đã khóa
    frozen_costs_map = {
        fc.work_order_id: fc
        for fc in WorkOrderCost.all_objects.filter(
            tenant=tenant,
            work_order__in=completed_wos,
            is_cost_frozen=True
        )
    }

    total_net = Decimal('0.00')

    for wo in completed_wos:
        # Trường hợp 1: Đã khóa snapshot
        if wo.id in frozen_costs_map:
            fc = frozen_costs_map[wo.id]
            # Loại trừ CapEx
            if fc.is_capital_overhaul:
                continue
            # Lọc theo Cost Center snapshot
            if cost_center and fc.cost_center_snapshot != cost_center:
                continue
            base_net = fc.net_cost or Decimal('0.00')

            # Rule 1, Điểm 4: Xử lý biến động sau nghiệm thu (RETURN, ADJUSTMENT, is_variance_adjustment)
            # Không sửa đè snapshot gốc nhưng hạch toán chính xác giao dịch điều chỉnh phát sinh sau mốc cost_frozen_at.
            # Ràng buộc issue_date__date__lte=end_date để hạch toán chuẩn dồn tích và chống rò rỉ dữ liệu tương lai.
            if fc.cost_frozen_at:
                post_txs = StockTransaction.all_objects.filter(
                    tenant=tenant,
                    work_order=wo,
                    transaction_type__in=['ISSUE', 'ADJUSTMENT', 'RETURN']
                ).filter(
                    Q(issue_date__gt=fc.cost_frozen_at) | Q(created_at__gt=fc.cost_frozen_at)
                ).filter(
                    issue_date__date__gte=start_date,
                    issue_date__date__lte=end_date
                )
                post_adjustment = Decimal('0.00')
                for tx in post_txs:
                    amt = tx.total_amount or Decimal('0.00')
                    if tx.transaction_type == 'RETURN':
                        post_adjustment -= amt
                    else:
                        post_adjustment += amt
                base_net = max(Decimal('0.00'), base_net + post_adjustment)

            total_net += base_net

        # Trường hợp 2: Chưa khóa snapshot
        else:
            # Loại trừ CapEx
            if wo.is_capitalized or wo.maintenance_action == 'CORE_REPLACEMENT':
                continue

            # Xác định Cost Center của WO
            wo_cc = getattr(wo, 'cost_center_snapshot', None)
            if not wo_cc:
                if wo.incident_location and wo.incident_location.name:
                    wo_cc = wo.incident_location.name
                elif wo.asset and wo.asset.location and wo.asset.location.name:
                    wo_cc = wo.asset.location.name

            if cost_center and wo_cc != cost_center:
                continue

            # Tính vật tư: Chỉ ISSUE, ADJUSTMENT (+), trừ RETURN (-) gắn với WO, hạch toán theo issue_date dồn tích
            mat_qs = StockTransaction.all_objects.filter(
                tenant=tenant,
                work_order=wo,
                issue_date__date__lte=end_date,
                transaction_type__in=['ISSUE', 'ADJUSTMENT', 'RETURN']
            )
            mat_total = Decimal('0.00')
            for tx in mat_qs:
                amt = tx.total_amount or Decimal('0.00')
                if tx.transaction_type == 'RETURN':
                    mat_total -= amt
                else:
                    mat_total += amt

            # Tính giờ công thợ
            lab_total = LaborLog.all_objects.filter(
                tenant=tenant,
                work_order=wo,
                work_date__lte=end_date
            ).aggregate(s=Sum('total_cost'))['s'] or Decimal('0.00')

            gross = max(Decimal('0.00'), mat_total + lab_total)
            w_cov = getattr(wo, 'warranty_covered_amount', None) or Decimal('0.00')
            i_cov = getattr(wo, 'insurance_covered_amount', None) or Decimal('0.00')
            net = max(Decimal('0.00'), gross - (w_cov + i_cov))

            total_net += net

    # Cộng dồn biến động điều chỉnh phát sinh trong kỳ đối với các WO hoàn thành trước đó (không phụ thuộc thứ tự bản ghi)
    prior_delta = Decimal('0.00')
    for ptx in prior_post_txs:
        p_amt = ptx.total_amount or Decimal('0.00')
        if ptx.transaction_type == 'RETURN':
            prior_delta -= p_amt
        else:
            prior_delta += p_amt

    total_net = max(Decimal('0.00'), total_net + prior_delta)
    return total_net.quantize(Decimal('0.01'))


# Tách chi phí vật tư sửa chữa khỏi bảo trì định kỳ.
def get_cm_consumption_net_cost(tenant, start_date: datetime.date, end_date: datetime.date, cost_center: Optional[str] = None) -> Decimal:
    """Chi phí tiêu hao thực tế CHỈ tính các phiếu sửa chữa/sự cố (CM: CORRECTIVE, EMERGENCY, BREAKDOWN)."""
    return get_actual_consumption_net_cost(
        tenant=tenant,
        start_date=start_date,
        end_date=end_date,
        cost_center=cost_center,
        wo_types=CM_WORK_ORDER_TYPES,
    )


# Tính chi phí vật tư thực dùng cho bảo trì định kỳ.
def get_pm_consumption_net_cost(tenant, start_date: datetime.date, end_date: datetime.date, cost_center: Optional[str] = None) -> Decimal:
    """Chi phí tiêu hao thực tế CHỈ tính các phiếu bảo trì định kỳ/dự đoán (PM: PREVENTIVE, PREDICTIVE_PM)."""
    return get_actual_consumption_net_cost(
        tenant=tenant,
        start_date=start_date,
        end_date=end_date,
        cost_center=cost_center,
        wo_types=PM_WORK_ORDER_TYPES,
    )


# Đếm ngày làm việc trong kỳ.
def count_working_days(year: int, month: int) -> int:
    """Tính số ngày làm việc thực tế trong tháng (loại trừ Thứ 7 và Chủ nhật)."""
    _, num_days = calendar.monthrange(year, month)
    working_days = 0
    for day in range(1, num_days + 1):
        dt = datetime.date(year, month, day)
        if dt.weekday() < 5:  # 0: Thứ 2, ..., 4: Thứ 6
            working_days += 1
    return working_days


class CostFeaturePipeline:
    """
    Pipeline trích xuất 16 đặc trưng chuỗi thời gian đa biến phục vụ mô hình QRF.
    """

    # Tổng hợp chi phí lịch sử theo tháng.
    @classmethod
    def get_monthly_historical_costs(
        cls,
        tenant,
        reference_date: datetime.date,
        months_back: int = 12,
        cost_center: Optional[str] = None,
        cost_scope: str = 'ALL'
    ) -> List[Tuple[str, Decimal]]:
        """
        Lấy danh sách (chuỗi thời gian) chi phí ròng OpEx thực tế theo từng tháng trong quá khứ.
        cost_scope:
        - 'CM_ONLY': Chỉ lấy chi phí sự cố CM (CORRECTIVE, EMERGENCY, BREAKDOWN) cho mục tiêu huấn luyện QRF và SMA3 CM.
        - 'PM_ONLY': Chỉ lấy chi phí bảo trì định kỳ/dự đoán đã hoàn tất.
        - 'ALL': Tổng OpEx (PM + CM) phục vụ biểu đồ đối soát tổng chi phí.
        """
        wo_types = None
        if cost_scope == 'CM_ONLY':
            wo_types = CM_WORK_ORDER_TYPES
        elif cost_scope == 'PM_ONLY':
            wo_types = PM_WORK_ORDER_TYPES

        results = []
        cur_year = reference_date.year
        cur_month = reference_date.month

        for i in range(months_back, 0, -1):
            # Tính lùi tháng
            m = cur_month - i
            y = cur_year
            while m <= 0:
                m += 12
                y -= 1

            start_d = datetime.date(y, m, 1)
            _, last_day = calendar.monthrange(y, m)
            end_d = datetime.date(y, m, last_day)

            period_label = f"{y}-{m:02d}"
            cost = get_actual_consumption_net_cost(tenant, start_d, end_d, cost_center, wo_types=wo_types)
            results.append((period_label, cost))

        return results

    # Tạo các biến đầu vào cho mô hình dự báo.
    @classmethod
    def extract_features(
        cls,
        tenant,
        target_date: Optional[datetime.date] = None,
        cost_center: Optional[str] = None,
        cost_scope: str = 'CM_ONLY'
    ) -> Dict[str, Any]:
        """
        Trích xuất đầy đủ 16 đặc trưng cho kỳ dự báo sự cố (CM) tiếp theo.
        Các đặc trưng trễ và trung bình trượt dùng đúng chuỗi CM để không cộng trùng PM vào dự báo CM.
        """
        if not target_date:
            target_date = timezone.now().date()

        # 1. Lấy chuỗi lịch sử 6 tháng gần nhất (CHỈ CM khi cost_scope='CM_ONLY') để tính độ trễ và trung bình trượt
        monthly_costs = cls.get_monthly_historical_costs(
            tenant, reference_date=target_date, months_back=6, cost_center=cost_center, cost_scope=cost_scope
        )
        costs_float = [float(cost) for _, cost in monthly_costs]
        while len(costs_float) < 6:
            costs_float.insert(0, 0.0)

        # 1 - 3: Lags
        net_cost_lag_1 = costs_float[-1]
        net_cost_lag_2 = costs_float[-2]
        net_cost_lag_3 = costs_float[-3]

        # 4 - 5: SMA 3 & 6
        sma_3_cost = float(np.mean(costs_float[-3:])) if len(costs_float) >= 3 else net_cost_lag_1
        sma_6_cost = float(np.mean(costs_float[-6:])) if len(costs_float) >= 6 else sma_3_cost

        # 6: Rolling Std Dev 3
        rolling_std_3 = float(np.std(costs_float[-3:])) if len(costs_float) >= 3 else 0.0

        # 7 - 8: Bẫy bảo trì hoãn lại (Deferred Maintenance Trap - Rule 3)
        # Tính toán Backlog chuẩn xác tại mốc target_date (chống rò rỉ dữ liệu tương lai)
        target_dt = timezone.make_aware(
            datetime.datetime.combine(target_date, datetime.time.max)
        ) if timezone.is_naive(datetime.datetime.combine(target_date, datetime.time.max)) else datetime.datetime.combine(target_date, datetime.time.max)

        overdue_wo_qs = WorkOrder.all_objects.filter(
            tenant=tenant,
            created_at__lte=target_dt,
            deadline__lt=target_dt
        ).filter(
            Q(completed_at__isnull=True) | Q(completed_at__gt=target_dt)
        ).exclude(
            Q(status__in=['CANCELLED', 'CANCELED']) & Q(updated_at__lte=target_dt)
        )
        if cost_center:
            overdue_wo_qs = overdue_wo_qs.filter(
                Q(incident_location__name=cost_center) | Q(asset__location__name=cost_center)
            )

        backlog_orders_count = overdue_wo_qs.count()
        deferred_hours_val = overdue_wo_qs.aggregate(
            s=Sum('estimated_duration_minutes')
        )['s'] or 0
        deferred_maintenance_hours = round(float(deferred_hours_val) / 60.0, 1)

        # 9: Tổng số lượng thiết bị đang hoạt động tại thời điểm target_date (loại bỏ tài sản thanh lý, hủy bỏ, dừng hoạt động hoặc nháp)
        active_assets_qs = Asset.all_objects.filter(
            tenant=tenant
        ).filter(
            Q(purchase_date__lte=target_date) | Q(created_at__date__lte=target_date)
        ).exclude(
            Q(status__in=['DISPOSED', 'RETIRED', 'SCRAPPED', 'SOLD', 'DECOMMISSIONED', 'LOST', 'DRAFT']) & Q(updated_at__date__lte=target_date)
        )
        if cost_center:
            active_assets_qs = active_assets_qs.filter(location__name=cost_center)
        active_assets_count = active_assets_qs.count()

        # 10: Độ tuổi trung bình dàn máy móc (năm) tính tại target_date
        assets_with_date = active_assets_qs.exclude(purchase_date__isnull=True)
        total_age_days = 0
        valid_assets_count = 0
        for ast in assets_with_date:
            age = (target_date - ast.purchase_date).days
            if age > 0:
                total_age_days += age
                valid_assets_count += 1
        if valid_assets_count > 0:
            avg_asset_age_years = round((total_age_days / (valid_assets_count * 365.25)), 1)
        else:
            # Fallback: Tính theo ngày tạo hồ sơ tài sản (created_at) tại mốc target_date
            created_age_days = 0
            created_count = 0
            for ast in active_assets_qs:
                c_date = ast.created_at.date() if hasattr(ast, 'created_at') and ast.created_at else None
                if c_date:
                    age = (target_date - c_date).days
                    if age > 0:
                        created_age_days += age
                        created_count += 1
            avg_asset_age_years = round((created_age_days / (created_count * 365.25)), 1) if created_count > 0 else 0.0

        # 11: Tỷ lệ sự cố đột xuất 3 tháng gần nhất tính ngược từ target_date (Rule 8)
        recent_90d = target_date - datetime.timedelta(days=90)
        recent_wos = WorkOrder.all_objects.filter(
            tenant=tenant,
            created_at__date__gte=recent_90d,
            created_at__date__lte=target_date
        )
        if cost_center:
            recent_wos = recent_wos.filter(
                Q(incident_location__name=cost_center) | Q(asset__location__name=cost_center)
            )
        total_recent_wos = recent_wos.count()
        cm_wos = recent_wos.filter(type__in=['CORRECTIVE', 'EMERGENCY', 'BREAKDOWN']).count()
        breakdown_cm_ratio = round(float(cm_wos) / total_recent_wos, 2) if total_recent_wos > 0 else 0.0

        # 12: Nghĩa vụ tài chính vật tư từ máy RUL Critical Task 11.5 (Rule 10)
        # Sử dụng lịch sử dự đoán RUL tại thời điểm target_date để chống rò rỉ tương lai
        from analytics.models import TenantFinancialSetting
        fin_setting = TenantFinancialSetting.all_objects.filter(tenant=tenant).first()
        spare_ratio = normalize_rate_coefficient(fin_setting.critical_spare_part_ratio if fin_setting else None, 0.05)

        today = timezone.now().date()
        is_current_or_future = (target_date >= today.replace(day=1))
        critical_assets_list = []

        if is_current_or_future:
            critical_assets_qs = active_assets_qs.filter(
                Q(rul_risk_level='CRITICAL') | Q(rapid_degradation_alert=True)
            ).select_related('primary_spare_part')
            critical_assets_list = list(critical_assets_qs)
        else:
            # Tra cứu từ bảng AssetRulPrediction tính đến mốc target_dt
            from assets.models import AssetRulPrediction
            # Bulk query để tránh N+1 queries khi duyệt qua danh sách tài sản
            hist_preds = AssetRulPrediction.all_objects.filter(
                tenant=tenant,
                asset__in=active_assets_qs,
                created_at__lte=target_dt
            ).order_by('-created_at')
            latest_pred_map = {}
            for p in hist_preds:
                if p.asset_id not in latest_pred_map:
                    latest_pred_map[p.asset_id] = p

            for ast in active_assets_qs.select_related('primary_spare_part'):
                latest_pred = latest_pred_map.get(ast.id)
                if latest_pred and latest_pred.risk_level == 'CRITICAL':
                    critical_assets_list.append(ast)

        rul_critical_liability = Decimal('0')
        for ca in critical_assets_list:
            if ca.primary_spare_part and ca.primary_spare_part.unit_cost:
                rul_critical_liability += ca.primary_spare_part.unit_cost
            else:
                base_c = ca.effective_purchase_cost or Decimal('0')
                if not isinstance(base_c, Decimal):
                    base_c = Decimal(str(base_c))
                if base_c > Decimal('0'):
                    rul_critical_liability += (base_c * Decimal(str(spare_ratio))).quantize(Decimal('1'))
                else:
                    rul_critical_liability += Decimal('0.00')

        # 13: Tổng giá trị thay thế toàn bộ dàn máy (Total Fleet RAV)
        total_rav_decimal = Decimal('0')
        for ast in active_assets_qs:
            base_val = ast.effective_purchase_cost
            if not isinstance(base_val, Decimal):
                base_val = Decimal(str(base_val or 0))
            cap_val = ast.capitalized_cost or Decimal('0')
            if not isinstance(cap_val, Decimal):
                cap_val = Decimal(str(cap_val or 0))
            total_rav_decimal += (base_val + cap_val)
        total_fleet_rav = float(total_rav_decimal)

        # 14: Tỷ trọng chi phí thuộc nhóm thiết bị Class A / Bad Actors (%)
        # Tái dựng Point-in-Time Reconstruction để loại trừ hoàn toàn rò rỉ dữ liệu tương lai (Data Leakage)
        class_a_cost_ratio = 0.0
        if total_recent_wos > 0:
            if is_current_or_future:
                bad_actor_ids = set(active_assets_qs.filter(
                    Q(rul_risk_level='CRITICAL') | Q(rapid_degradation_alert=True)
                ).values_list('id', flat=True))
            else:
                # Tại mốc lịch sử, lấy các máy từng có dự đoán CRITICAL tại hoặc trước target_dt
                from assets.models import AssetRulPrediction
                hist_preds_bad = AssetRulPrediction.all_objects.filter(
                    tenant=tenant,
                    asset__in=active_assets_qs,
                    created_at__lte=target_dt
                ).order_by('-created_at')
                bad_map = {}
                for p in hist_preds_bad:
                    if p.asset_id not in bad_map:
                        bad_map[p.asset_id] = p
                bad_actor_ids = {aid for aid, p in bad_map.items() if p.risk_level == 'CRITICAL'}

            recent_costs_all = WorkOrderCost.all_objects.filter(
                tenant=tenant,
                work_order__in=recent_wos,
                is_capital_overhaul=False
            ).aggregate(s=Sum('net_cost'))['s'] or Decimal('0')

            recent_costs_bad = WorkOrderCost.all_objects.filter(
                tenant=tenant,
                work_order__in=recent_wos,
                work_order__asset_id__in=bad_actor_ids,
                is_capital_overhaul=False
            ).aggregate(s=Sum('net_cost'))['s'] or Decimal('0')

            if recent_costs_all > Decimal('0'):
                class_a_cost_ratio = round(float(recent_costs_bad / recent_costs_all), 2)
            else:
                class_a_wos = recent_wos.filter(asset_id__in=bad_actor_ids).count()
                class_a_cost_ratio = round(float(class_a_wos) / total_recent_wos, 2)

        # 15: Hệ số mùa vụ (Tháng 1 - 12)
        seasonality_month = float(target_date.month)

        # 16: Số ngày làm việc thực tế trong tháng
        working_days_in_month = float(count_working_days(target_date.year, target_date.month))

        feature_vector = [
            net_cost_lag_1,
            net_cost_lag_2,
            net_cost_lag_3,
            sma_3_cost,
            sma_6_cost,
            rolling_std_3,
            float(backlog_orders_count),
            deferred_maintenance_hours,
            float(active_assets_count),
            avg_asset_age_years,
            breakdown_cm_ratio,
            float(rul_critical_liability),
            total_fleet_rav,
            class_a_cost_ratio,
            seasonality_month,
            working_days_in_month
        ]

        feature_dict = dict(zip(FEATURE_NAMES, feature_vector))

        return {
            "feature_vector": feature_vector,
            "feature_dict": feature_dict,
            "backlog_orders_count": backlog_orders_count,
            "deferred_maintenance_hours": deferred_maintenance_hours,
            "rul_critical_liability": rul_critical_liability,
            "total_fleet_rav": total_rav_decimal,
            "historical_costs": monthly_costs
        }

    # Ghép đầu vào với chi phí thực tế của các kỳ đã qua.
    @classmethod
    def build_historical_training_dataset(
        cls,
        tenant,
        reference_date: Optional[datetime.date] = None,
        months_back: int = 24,
        cost_center: Optional[str] = None
    ) -> Tuple[np.ndarray, np.ndarray, List[Dict[str, Any]]]:
        """
        Xây dựng tập dữ liệu huấn luyện ML thực sự từ chuỗi thời gian lịch sử:
        Mỗi mẫu (X_t, y_t):
        - Target y_t: Chi phí tiêu hao thực tế của tháng t.
        - Features X_t: 16 đặc trưng tính toán nghiêm ngặt tại thời điểm bắt đầu tháng t
          (chỉ dùng thông tin trước ngày 1 của tháng t, không data leakage tương lai).
        Chỉ trả về các mẫu có dữ liệu lịch sử hợp lệ.
        """
        if not reference_date:
            reference_date = timezone.now().date()

        X_samples = []
        y_samples = []
        metadata = []

        cur_year = reference_date.year
        cur_month = reference_date.month

        # Mốc ngày bắt đầu vận hành bảo trì thực tế của tenant (tránh gắn nhãn 0 trước ngày go-live)
        earliest_wo = WorkOrder.all_objects.filter(tenant=tenant).order_by('created_at').first()
        earliest_activity_date = earliest_wo.created_at.date().replace(day=1) if earliest_wo else None

        for i in range(months_back, 0, -1):
            m = cur_month - i
            y = cur_year
            while m <= 0:
                m += 12
                y -= 1

            start_t = datetime.date(y, m, 1)
            _, last_day = calendar.monthrange(y, m)
            end_t = datetime.date(y, m, last_day)

            # 1. Bỏ qua các tháng trước khi doanh nghiệp bắt đầu triển khai/ghi nhận dữ liệu bảo trì thực tế
            if earliest_activity_date and end_t < earliest_activity_date:
                continue

            # 2. Kiểm tra xem trong kỳ này có tài sản nào thuộc đối tượng bảo trì hay không (chống coi kỳ chưa có thiết bị là nhãn 0)
            assets_existed = Asset.all_objects.filter(
                tenant=tenant
            ).filter(
                Q(purchase_date__lte=end_t) | (Q(purchase_date__isnull=True) & Q(created_at__date__lte=end_t))
            ).exists()
            if not assets_existed:
                continue

            # Target y_t: Chi phí sự cố CM thực tế tháng t (tuyệt đối loại trừ PM để chống cộng trùng)
            target_cost = get_cm_consumption_net_cost(tenant, start_t, end_t, cost_center)
            pm_reference_cost = get_pm_consumption_net_cost(tenant, start_t, end_t, cost_center)

            # Feature vector X_t trích xuất tại ngày đầu tháng t (start_t) trên chuỗi CM
            feat_data = cls.extract_features(
                tenant=tenant,
                target_date=start_t,
                cost_center=cost_center,
                cost_scope='CM_ONLY'
            )
            vec = feat_data["feature_vector"]

            X_samples.append(vec)
            y_samples.append(float(target_cost))
            metadata.append({
                "period": f"{y}-{m:02d}",
                "target_cost": float(target_cost),
                "target_cm_cost": float(target_cost),
                "pm_reference_cost": float(pm_reference_cost),
                "total_actual_opex": float(target_cost + pm_reference_cost),
                "features": feat_data["feature_dict"]
            })

        X_arr = np.array(X_samples, dtype=float) if X_samples else np.empty((0, len(FEATURE_NAMES)))
        y_arr = np.array(y_samples, dtype=float) if y_samples else np.empty((0,))

        return X_arr, y_arr, metadata

    # Tạo dữ liệu mô phỏng để thử mô hình.
    @classmethod
    def generate_synthetic_training_data(
        cls,
        base_features: List[float],
        base_cost: float,
        num_samples: int = 48
    ) -> Tuple[np.ndarray, np.ndarray]:
        """
        [CHỈ DÙNG TRONG UNIT TEST / BENCHMARK]:
        Sinh dữ liệu mô phỏng tăng cường quanh một vector đặc trưng để kiểm thử thuật toán.
        Tuyệt đối không sử dụng trong luồng chạy dự báo thực tế (production forecasting).
        """
        np.random.seed(42)
        X_samples = []
        y_samples = []

        base_f = np.array(base_features, dtype=float)
        base_c = max(1000000.0, base_cost if base_cost > 0 else 50000000.0)

        for i in range(num_samples):
            # Tạo biến thiên ngẫu nhiên có kiểm soát
            noise_scale = np.random.uniform(0.85, 1.18)
            sample_x = base_f.copy()

            # Nhiễu nợ kỹ thuật và độ trễ
            sample_x[0] = sample_x[0] * np.random.uniform(0.8, 1.2)  # lag 1
            sample_x[6] = max(0.0, sample_x[6] + np.random.randint(-4, 5)) # backlog count
            sample_x[7] = max(0.0, sample_x[7] + np.random.uniform(-15.0, 20.0)) # deferred hours
            sample_x[14] = float((i % 12) + 1) # Seasonality month

            # Chi phí thực tế tương ứng có tương quan dương với nợ kỹ thuật
            surge_multiplier = 1.0 + (sample_x[6] * 0.035) + (sample_x[7] * 0.002)
            sample_y = base_c * noise_scale * surge_multiplier

            X_samples.append(sample_x)
            y_samples.append(sample_y)

        return np.array(X_samples), np.array(y_samples)

