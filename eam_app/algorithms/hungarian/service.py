# [Phân công Hungarian] Điều phối các bước xử lý về ghép kỹ thuật viên với vị trí trên phiếu.
"""
Facade Service for Task 11.1 Hungarian Assignment Optimization
"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import List, Dict, Any, Optional
from django.utils import timezone
from django.db import transaction
from django.db.models import F, Q
from users.models import TechnicianProfile, TechnicianSchedule
from workorders.models import WorkOrder
from .constants import BIG_M, PRIORITY_MULTIPLIERS
from .guardrails import (
    filter_task_dependencies,
    decompose_crew_slots,
    sort_technicians_tie_breaker,
    detect_shared_tool_conflicts,
    WorkOrderSlot
)
from .cost_matrix import (
    evaluate_pair_cost,
    compute_technician_workload_profile,
    build_tenant_competency_catalog,
)
from .solver import solve_kuhn_munkres


# Chọn tên hiển thị của tài khoản.
def get_user_display_name(user) -> str:
    if not user:
        return ""
    if hasattr(user, 'get_full_name') and callable(user.get_full_name):
        name = user.get_full_name()
        if name:
            return name
    return getattr(user, 'username', str(user))


# Xác định ai đang trong ca tại thời điểm điều phối.
def resolve_instant_shift_statuses(tech_profiles: List[TechnicianProfile], tenant, current_time) -> Dict[Any, Dict[str, Any]]:
    """
    Resolves exact active shift window & status for each technician at `current_time`
    using local timezone dates, supporting overnight shifts from yesterday and preventing
    ended day shifts from rolling over to tomorrow.
    """
    local_now = timezone.localtime(current_time)
    local_today = local_now.date()
    yesterday = local_today - timedelta(days=1)

    tech_user_ids = [t.user_id for t in tech_profiles]
    statuses: Dict[Any, Dict[str, Any]] = {}
    if not tech_user_ids:
        return statuses

    sched_by_user_date = {}
    managed_user_ids = set()
    tenant_has_on_duty_today = False
    try:
        scheds = list(
            TechnicianSchedule.objects.filter(
                tenant=tenant,
                user_id__in=tech_user_ids,
                work_date__in=[yesterday, local_today]
            ).select_related('shift_template')
        )
        for s in scheds:
            sched_by_user_date[(s.user_id, s.work_date)] = s
        managed_user_ids = set(
            TechnicianSchedule.objects.filter(
                tenant=tenant,
                user_id__in=tech_user_ids
            ).values_list('user_id', flat=True)
        )
        tenant_has_on_duty_today = TechnicianSchedule.objects.filter(
            tenant=tenant,
            work_date=local_today,
            status='ON_DUTY'
        ).exists()
    except Exception:
        pass

    # Dựng khoảng thời gian kiểm tra ca.
    def _build_window(work_date, sh_tmpl):
        st = sh_tmpl.start_time
        et = sh_tmpl.end_time
        start_dt = local_now.replace(
            year=work_date.year, month=work_date.month, day=work_date.day,
            hour=st.hour, minute=st.minute, second=st.second, microsecond=0
        )
        is_overnight = bool(getattr(sh_tmpl, 'is_overnight', False) or et <= st)
        end_date = work_date + timedelta(days=1) if is_overnight else work_date
        end_dt = local_now.replace(
            year=end_date.year, month=end_date.month, day=end_date.day,
            hour=et.hour, minute=et.minute, second=et.second, microsecond=0
        )
        return start_dt, end_dt, f"{st.strftime('%H:%M')} - {et.strftime('%H:%M')}", et.strftime('%H:%M')

    for t in tech_profiles:
        uid = t.user_id
        sched_y = sched_by_user_date.get((uid, yesterday))
        sched_t = sched_by_user_date.get((uid, local_today))

        # 1. Check yesterday's overnight shift still active at local_now
        if sched_y and sched_y.status == 'ON_DUTY' and sched_y.shift_template and sched_y.shift_template.is_active:
            sh_y = sched_y.shift_template
            if getattr(sh_y, 'is_overnight', False) or sh_y.end_time <= sh_y.start_time:
                y_start, y_end, y_win, y_end_lbl = _build_window(yesterday, sh_y)
                if y_start <= local_now < y_end:
                    t.shift_end_time = y_end
                    if getattr(sched_y, 'duty_zone_id', None):
                        t.zone_id = sched_y.duty_zone_id
                    statuses[uid] = {
                        'status': 'ON_SHIFT',
                        'shift_code': sh_y.code,
                        'shift_name': sh_y.name,
                        'start_dt': y_start,
                        'end_dt': y_end,
                        'end_label': y_end_lbl,
                        'window_label': y_win,
                    }
                    continue

        # 2. Check today's schedule
        if sched_t:
            if sched_t.status in ('OFF', 'LEAVE'):
                statuses[uid] = {'status': sched_t.status}
                continue

            if sched_t.status == 'ON_DUTY':
                if getattr(sched_t, 'duty_zone_id', None):
                    t.zone_id = sched_t.duty_zone_id
                sh_t = sched_t.shift_template
                if sh_t:
                    if not sh_t.is_active:
                        statuses[uid] = {'status': 'ENDED', 'end_label': 'Mẫu ca đã vô hiệu hóa'}
                        continue
                    t_start, t_end, t_win, t_end_lbl = _build_window(local_today, sh_t)
                    t.shift_end_time = t_end
                    if t_start <= local_now < t_end:
                        statuses[uid] = {
                            'status': 'ON_SHIFT',
                            'shift_code': sh_t.code,
                            'shift_name': sh_t.name,
                            'start_dt': t_start,
                            'end_dt': t_end,
                            'end_label': t_end_lbl,
                            'window_label': t_win,
                        }
                    elif local_now >= t_end:
                        statuses[uid] = {
                            'status': 'ENDED',
                            'shift_code': sh_t.code,
                            'shift_name': sh_t.name,
                            'start_dt': t_start,
                            'end_dt': t_end,
                            'end_label': t_end_lbl,
                            'window_label': t_win,
                        }
                    else:
                        statuses[uid] = {
                            'status': 'NOT_STARTED',
                            'shift_code': sh_t.code,
                            'shift_name': sh_t.name,
                            'start_dt': t_start,
                            'end_dt': t_end,
                            'end_label': t_end_lbl,
                            'window_label': t_win,
                        }
                else:
                    statuses[uid] = {'status': 'ON_SHIFT'}
                continue

        # 3. No schedule for today and no active overnight shift from yesterday
        if uid in managed_user_ids and tenant_has_on_duty_today and not getattr(t, 'shift_end_time', None):
            statuses[uid] = {'status': 'NO_SCHEDULE'}
        else:
            statuses[uid] = {'status': 'PROFILE_FALLBACK'}

    return statuses


# TRA CỨU | Phân công Hungarian. Xem trước bằng preview và ghi phương án được duyệt bằng apply.
class HungarianAssignmentService:
    """
    Main Orchestration Service for Linear Sum Assignment Problem (LSAP)
    in Enterprise Asset Management (Instant 1-1 Emergency Dispatch).
    """

    # Tính phương án để quản lý xem trước khi ghi.
    @classmethod
    def preview(cls, tenant, work_order_ids: Optional[List[str]] = None, current_time=None) -> Dict[str, Any]:
        """
        Calculates optimal 1-1 instant assignment plan and returns explainable cost matrix,
        existing backlog / deadline risks, breakdown tooltips, and shared tool warnings.
        """
        now = current_time or timezone.now()
        local_today = timezone.localtime(now).date()

        # Step 1: Query Work Orders (Only CREATED work orders are eligible for auto-assignment)
        wo_qs = WorkOrder.objects.filter(tenant=tenant, status='CREATED')
        if work_order_ids:
            wo_qs = wo_qs.filter(id__in=work_order_ids)

        all_work_orders = list(
            wo_qs.select_related('asset', 'depends_on_wo').order_by(F('deadline').asc(nulls_last=True), 'created_at')
        )

        # Step 2: Rule 4 - Task Dependency Filtering
        eligible_wos, blocked_wos = filter_task_dependencies(all_work_orders)

        # Step 3: Rule 6 - Crew Task Slot Decomposition
        all_slots: List[WorkOrderSlot] = decompose_crew_slots(eligible_wos)

        # Step 4: Query Available Technicians (Rules 8 & 10 - Filtered strictly by 'work_order:execute' permission)
        tech_qs = TechnicianProfile.objects.filter(
            tenant=tenant,
            is_on_duty=True,
            availability_status='AVAILABLE',
            user__status='ACTIVE',
        ).filter(
            Q(user__roles__permissions__id='work_order:execute') | Q(user__roles__isnull=True)
        ).distinct().select_related('user')

        # Rule 8: Exclude technicians scheduled as OFF or LEAVE for local_today (unless working active overnight from yesterday)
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
                tech_qs = tech_qs.exclude(user_id__in=off_tech_ids)
        except Exception:
            pass

        sorted_techs = sort_technicians_tie_breaker(tech_qs)
        shift_statuses = resolve_instant_shift_statuses(sorted_techs, tenant, now)

        # Early return if no technicians or no slots
        if not sorted_techs or not all_slots:
            return {
                "totalOptimalCost": 0.0,
                "assignmentsCount": 0,
                "unassignedCount": len(all_slots),
                "assignments": [],
                "unassignedSlots": [
                    {
                        "workOrderId": s.original_id,
                        "workOrderCode": s.display_code,
                        "title": s.title,
                        "role": s.slot_role,
                        "reason": "Không có kỹ thuật viên khả dụng đang trong ca trực." if not sorted_techs else "Không có phiếu công việc cần phân công."
                    }
                    for s in all_slots
                ],
                "blockedWorkOrders": blocked_wos,
                "sharedToolConflicts": [],
                "availableTechnicians": [],
                "technicianWorkloads": {},
                "matrixHeader": {
                    "technicians": [get_user_display_name(t.user) for t in sorted_techs],
                    "workOrders": [s.display_name for s in all_slots] + [f"{b.get('workOrderCode') or b.get('workOrderTitle', '')} (Bị khóa)" for b in blocked_wos]
                },
                "costMatrix": []
            }

        # Step 5: Gather Full Existing Workload Obligations (IN_PROGRESS, ASSIGNED, ON_HOLD)
        tech_user_ids = [t.user_id for t in sorted_techs]
        active_wos_qs = WorkOrder.objects.filter(
            tenant=tenant,
            assigned_to_id__in=tech_user_ids,
            status__in=['ASSIGNED', 'IN_PROGRESS', 'ON_HOLD']
        ).order_by(F('deadline').asc(nulls_last=True), 'created_at')

        wos_by_tech = defaultdict(list)
        for awo in active_wos_qs:
            wos_by_tech[awo.assigned_to_id].append(awo)

        workload_profiles = {
            uid: compute_technician_workload_profile(wos_by_tech[uid], current_time=now)
            for uid in tech_user_ids
        }

        # Step 6: Handle Surplus Work Orders (M > N) - Rule 7
        priority_rank = {'URGENT': 0, 'HIGH': 1, 'MEDIUM': 2, 'LOW': 3}
        active_slots = list(all_slots)
        overflow_unassigned_slots = []

        if len(active_slots) > len(sorted_techs):
            max_dt = datetime.max.replace(tzinfo=dt_timezone.utc)
            active_slots.sort(key=lambda s: (
                priority_rank.get(s.priority, 9),
                s.due_date or max_dt
            ))
            n_techs = len(sorted_techs)
            cutoff = n_techs
            crew_counts = {}
            for s in active_slots[:cutoff]:
                if getattr(s, 'slot_role', 'SOLO') in ('LEAD', 'ASSIST'):
                    crew_counts[s.original_id] = crew_counts.get(s.original_id, 0) + 1
            for s in list(active_slots[:cutoff]):
                if getattr(s, 'slot_role', 'SOLO') in ('LEAD', 'ASSIST'):
                    if crew_counts.get(s.original_id, 0) < 2:
                        cutoff -= 1
                        crew_counts[s.original_id] = 0

            overflow_unassigned_slots = active_slots[cutoff:]
            active_slots = active_slots[:cutoff]

        # Step 7: Build Multi-Factor Cost Matrix
        competency_catalog = build_tenant_competency_catalog(tenant)

        n = len(sorted_techs)
        m = len(active_slots)
        raw_matrix = []
        breakdown_matrix = []
        explanation_matrix = []

        for i, tech in enumerate(sorted_techs):
            row_costs = []
            row_breakdowns = []
            row_explanations = []
            uid = tech.user_id
            wl_info = workload_profiles[uid]
            s_info = shift_statuses.get(uid, {})
            active_loc = wl_info.get('active_job_location')

            effective_tech = tech
            if active_loc:
                class EffectiveTechProxy:
                    # Khởi tạo EffectiveTechProxy từ base, loc.
                    def __init__(self, base, loc):
                        self._base = base
                        self.user = base.user
                        self.user_id = base.user_id
                        self.tenant = base.tenant
                        self.skills = base.skills
                        self.skill_level = base.skill_level
                        self.certifications = base.certifications
                        self.shift_end_time = base.shift_end_time
                        self.monthly_accumulated_hours = base.monthly_accumulated_hours
                        self.coords_x = loc['coords_x'] if loc.get('coords_x') is not None else base.coords_x
                        self.coords_y = loc['coords_y'] if loc.get('coords_y') is not None else base.coords_y
                        self.floor_level = loc['floor_level'] if loc.get('floor_level') is not None else base.floor_level
                        self.zone_id = loc['zone_id'] if loc.get('zone_id') else base.zone_id

                    # Tra thuộc tính chưa được tìm thấy trực tiếp trên đối tượng.
                    def __getattr__(self, name):
                        return getattr(self._base, name)

                effective_tech = EffectiveTechProxy(tech, active_loc)

            for j, slot in enumerate(active_slots):
                cost, bdown, expl = evaluate_pair_cost(
                    tech_profile=effective_tech,
                    wo_slot=slot,
                    active_workload=wl_info['active_count'],
                    has_in_progress=wl_info['has_in_progress'],
                    current_time=now,
                    catalog=competency_catalog,
                    workload_info=wl_info,
                    shift_status_info=s_info
                )
                tie_break_epsilon = float(i) * 0.0001
                effective_cost = round(cost + tie_break_epsilon, 4)
                row_costs.append(effective_cost)
                row_breakdowns.append(bdown)
                row_explanations.append(expl)

            raw_matrix.append(row_costs)
            breakdown_matrix.append(row_breakdowns)
            explanation_matrix.append(row_explanations)

        # Step 8: Solve via Kuhn-Munkres
        valid_pairs, total_optimal_cost, padded_matrix = solve_kuhn_munkres(
            raw_cost_matrix=raw_matrix,
            num_real_techs=n,
            num_real_slots=m
        )

        # Step 9: Assemble Result Assignments (Never include Big-M infeasible pairs in valid assignments)
        assignments = []
        assigned_slot_objects = []
        assigned_slot_indices = set()
        infeasible_slot_reasons = {}

        # Also enforce atomic crew tasks: if one half (LEAD or ASSIST) of a crew WO is Big-M infeasible,
        # do not assign only half the crew!
        raw_pair_lookup = {c_idx: (r_idx, raw_matrix[r_idx][c_idx]) for r_idx, c_idx in valid_pairs}
        infeasible_crew_wo_ids = set()
        for c_idx, (r_idx, cost_val) in raw_pair_lookup.items():
            slot = active_slots[c_idx]
            # Nếu thiếu người đủ điều kiện ở một vai trò bắt buộc, phải xét lại cả nhóm của phiếu.
            if cost_val >= (BIG_M / 2.0) and getattr(slot, 'slot_role', 'SOLO') in ('LEAD', 'ASSIST'):
                infeasible_crew_wo_ids.add(slot.original_id)

        for r_idx, c_idx in valid_pairs:
            tech = sorted_techs[r_idx]
            slot = active_slots[c_idx]
            cost_val = raw_matrix[r_idx][c_idx]
            bdown = breakdown_matrix[r_idx][c_idx]
            expl = explanation_matrix[r_idx][c_idx]

            is_hard_violation = (cost_val >= (BIG_M / 2.0)) or (slot.original_id in infeasible_crew_wo_ids)
            if is_hard_violation:
                # Aggregate distinct reasons across all candidate techs for this slot
                reasons = []
                for row_idx in range(n):
                    vr = breakdown_matrix[row_idx][c_idx].get('violationReason')
                    if vr:
                        t_name = get_user_display_name(sorted_techs[row_idx].user)
                        reasons.append(f"{t_name}: {vr}")
                if slot.original_id in infeasible_crew_wo_ids and cost_val < (BIG_M / 2.0):
                    reasons.insert(0, "Thiếu cặp kỹ thuật viên đủ điều kiện cho công việc nhóm (LEAD + ASSIST)")
                infeasible_slot_reasons[c_idx] = " | ".join(reasons[:3]) if reasons else (bdown.get('violationReason') or "Không có kỹ thuật viên đạt ràng buộc cứng")
                continue

            assignment_item = {
                "technicianId": str(tech.user_id),
                "technicianName": get_user_display_name(tech.user),
                "workOrderId": slot.original_id,
                "workOrderCode": slot.display_code,
                "workOrderTitle": slot.title,
                "slotRole": slot.slot_role,
                "priority": slot.priority,
                "cost": cost_val,
                "isSafetyViolation": False,
                "breakdown": bdown,
                "explanation": expl
            }
            assignments.append(assignment_item)
            assigned_slot_indices.add(c_idx)
            assigned_slot_objects.append((tech, slot))

        total_optimal_cost = round(sum(a["cost"] for a in assignments), 2)

        # Identify any unassigned slots (infeasible or unallocated)
        unassigned_slots_list = []
        for j in range(m):
            if j not in assigned_slot_indices:
                slot = active_slots[j]
                reason = infeasible_slot_reasons.get(j)
                if not reason:
                    reasons = []
                    for row_idx in range(n):
                        vr = breakdown_matrix[row_idx][j].get('violationReason')
                        if vr:
                            reasons.append(f"{get_user_display_name(sorted_techs[row_idx].user)}: {vr}")
                    reason = " | ".join(reasons[:3]) if reasons else "Các kỹ thuật viên đạt chuẩn đã được ưu tiên gán phiếu có độ khẩn cao hơn."
                unassigned_slots_list.append({
                    "workOrderId": slot.original_id,
                    "workOrderCode": slot.display_code,
                    "title": slot.title,
                    "role": slot.slot_role,
                    "reason": reason,
                    "isInfeasible": j in infeasible_slot_reasons
                })

        unassigned_slots_list.extend([
            {
                "workOrderId": s.original_id,
                "workOrderCode": s.display_code,
                "title": s.title,
                "role": s.slot_role,
                "reason": "Vượt số lượng kỹ thuật viên có thể ghép cặp 1-1 tức thời trong đợt này (chuyển hàng chờ hoặc dùng GA nhiều việc).",
                "isInfeasible": False
            }
            for s in overflow_unassigned_slots
        ])

        # Step 10: Rule 5 - Shared Tool Bottleneck Detection
        shared_tool_conflicts = detect_shared_tool_conflicts(assigned_slot_objects, tenant=tenant)

        # Step 11: Format Response
        matrix_header = {
            "technicians": [get_user_display_name(t.user) for t in sorted_techs],
            "workOrders": [s.display_name for s in active_slots] + [f"{b.get('workOrderCode') or b.get('workOrderTitle', '')} (Bị khóa)" for b in blocked_wos]
        }

        technician_workloads = {}
        available_techs = []
        for t in sorted_techs:
            uid = t.user_id
            wl = workload_profiles[uid]
            s_info = shift_statuses.get(uid, {})
            rem_shift = round((t.shift_end_time - now).total_seconds() / 3600.0, 2) if t.shift_end_time else None
            wl_summary = {
                "activeWorkloadCount": wl["active_count"],
                "inProgressCount": wl["in_progress_count"],
                "assignedCount": wl["assigned_count"],
                "onHoldCount": wl["on_hold_count"],
                "backlogHours": wl["total_backlog_hours"],
                "overdueCount": wl["overdue_count"],
                "atRiskCount": wl["at_risk_count"],
                "atRiskWarnings": [x["reason"] for x in (wl["overdue_wos"] + wl["at_risk_wos"])],
                "shiftStatus": s_info.get("status", "ACTIVE"),
                "shiftWindow": s_info.get("window_label", ""),
                "remainingShiftHours": rem_shift,
            }
            technician_workloads[str(uid)] = wl_summary
            available_techs.append({
                "id": str(uid),
                "name": get_user_display_name(t.user),
                "username": t.user.username,
                "skillLevel": t.skill_level,
                "skills": t.skills or [],
                "zoneId": t.zone_id or "",
                **wl_summary
            })

        return {
            "totalOptimalCost": total_optimal_cost,
            "assignmentsCount": len(assignments),
            "unassignedCount": len(unassigned_slots_list),
            "assignments": assignments,
            "unassignedSlots": unassigned_slots_list,
            "blockedWorkOrders": blocked_wos,
            "sharedToolConflicts": shared_tool_conflicts,
            "availableTechnicians": available_techs,
            "technicianWorkloads": technician_workloads,
            "matrixHeader": matrix_header,
            "costMatrix": raw_matrix
        }

    # Áp dụng phương án đã xác nhận.
    @classmethod
    @transaction.atomic
    def apply(cls, tenant, assignments_data: List[Dict[str, Any]], current_user=None, current_time=None) -> Dict[str, Any]:
        """
        Applies validated optimal assignments to the database.
        Implements strict concurrency locking (select_for_update) and full re-validation of
        work order status, dependency, shift schedule, competency, backlog/SLA feasibility,
        Big-M guardrails, and tool reservations.
        """
        from notifications.services import notify_work_order_assigned
        from django.core.exceptions import ValidationError

        now = current_time or timezone.now()
        wo_ids = [str(item['workOrderId']) for item in assignments_data]
        tech_ids = [str(item['technicianId']) for item in assignments_data]

        # Concurrency Lock (Rule 10): select_for_update(of=('self',)) on candidate WOs & Technicians
        wo_qs = WorkOrder.objects.select_for_update(of=('self',)).select_related('depends_on_wo', 'asset')
        if tenant is not None:
            wo_qs = wo_qs.filter(tenant=tenant)
        wos = {str(wo.id): wo for wo in wo_qs.filter(id__in=wo_ids)}

        tech_qs = TechnicianProfile.objects.select_for_update(of=('self',)).select_related('user')
        if tenant is not None:
            tech_qs = tech_qs.filter(tenant=tenant)
        techs = {str(t.user_id): t for t in tech_qs.filter(user_id__in=tech_ids)}

        # Lock existing active workloads for involved technicians to prevent concurrent overload races
        existing_active_qs = WorkOrder.objects.select_for_update(of=('self',)).filter(
            assigned_to_id__in=tech_ids,
            status__in=['ASSIGNED', 'IN_PROGRESS', 'ON_HOLD']
        )
        if tenant is not None:
            existing_active_qs = existing_active_qs.filter(tenant=tenant)
        existing_wos_by_tech = defaultdict(list)
        for ewo in existing_active_qs:
            existing_wos_by_tech[str(ewo.assigned_to_id)].append(ewo)

        catalog = build_tenant_competency_catalog(tenant)
        shift_statuses = resolve_instant_shift_statuses(list(techs.values()), tenant, now)

        # Simulated running queue per tech to catch duplicate manual overrides within the same apply batch
        running_wos_by_tech = {tid: list(existing_wos_by_tech.get(tid, [])) for tid in tech_ids}
        seen_wo_roles = set()

        for item in assignments_data:
            wo_id_str = str(item['workOrderId'])
            tech_id_str = str(item['technicianId'])
            role = item.get('slotRole', 'SOLO')

            if (wo_id_str, role) in seen_wo_roles:
                raise ValidationError(f"Trùng lặp slot phân công cho phiếu {wo_id_str} ({role}).")
            seen_wo_roles.add((wo_id_str, role))

            if wo_id_str not in wos:
                raise ValidationError(f"Phiếu công việc {wo_id_str} không tồn tại hoặc không thuộc tổ chức hiện tại.")
            if tech_id_str not in techs:
                raise ValidationError(f"Kỹ thuật viên {tech_id_str} không tồn tại hoặc không thuộc tổ chức hiện tại.")

            wo = wos[wo_id_str]
            tech = techs[tech_id_str]
            tech_name = get_user_display_name(tech.user)

            if wo.status != 'CREATED':
                raise ConcurrencyConflictError(
                    f"Phiếu công việc {wo.code} đã được phân công hoặc chuyển trạng thái ({wo.status}) bởi điều phối viên khác."
                )

            dep = getattr(wo, 'depends_on_wo', None)
            if dep and getattr(dep, 'status', 'COMPLETED') != 'COMPLETED':
                raise ValidationError(
                    f"Phiếu công việc {wo.code} đang bị khóa do phụ thuộc vào phiếu {dep.code} ({dep.status})."
                )

            if getattr(tech.user, 'status', 'ACTIVE') != 'ACTIVE':
                raise ConcurrencyConflictError(
                    f"Tài khoản kỹ thuật viên {tech_name} hiện không hoạt động ({tech.user.status})."
                )

            has_exec_perm = (
                tech.user.roles.filter(permissions__id='work_order:execute').exists()
                or not tech.user.roles.exists()
                or tech.user.roles.filter(permissions__isnull=True, name__icontains='TECH').exists()
            )
            if not has_exec_perm:
                raise ValidationError(f"Kỹ thuật viên {tech_name} không có quyền thực hiện phiếu công việc (work_order:execute).")

            if tech.availability_status != 'AVAILABLE' or not tech.is_on_duty:
                raise ConcurrencyConflictError(
                    f"Kỹ thuật viên {tech_name} hiện không khả dụng (Trạng thái: {tech.availability_status}, Trực: {tech.is_on_duty})."
                )

            s_info = shift_statuses.get(tech.user_id, {})
            if s_info.get('status') in ('OFF', 'LEAVE'):
                raise ConcurrencyConflictError(
                    f"Kỹ thuật viên {tech_name} đang có lịch nghỉ ({s_info.get('status')}) trong ngày."
                )

            # Re-validate all hard constraints (competency, schedule, backlog, SLA, floorplan, Big-M) under lock
            wl_info = compute_technician_workload_profile(running_wos_by_tech.get(tech_id_str, []), current_time=now)
            slot_proxy = WorkOrderSlot(
                wo,
                slot_role=role,
                min_skill_level=(
                    max(4, wo.min_skill_level or 1) if role == 'LEAD'
                    else (max(2, (wo.min_skill_level or 2) - 1) if role == 'ASSIST' else (wo.min_skill_level or 1))
                )
            )
            pair_cost, bdown, _ = evaluate_pair_cost(
                tech_profile=tech,
                wo_slot=slot_proxy,
                active_workload=wl_info['active_count'],
                has_in_progress=wl_info['has_in_progress'],
                current_time=now,
                catalog=catalog,
                workload_info=wl_info,
                shift_status_info=s_info
            )
            # Kiểm tra lại lúc ghi vì dữ liệu kỹ năng, ca trực hoặc vị trí có thể đã đổi sau lần xem trước.
            if bdown.get('isHardViolation') or pair_cost >= (BIG_M / 2.0):
                raise ValidationError(
                    f"Không thể phân công phiếu {wo.code} cho {tech_name}: {bdown.get('violationReason') or 'Vi phạm ràng buộc cứng Big-M'}."
                )

            # Append virtual ASSIGNED obligation to running batch simulation for this tech
            if role in ('SOLO', 'LEAD'):
                running_wos_by_tech.setdefault(tech_id_str, []).append({
                    'id': str(wo.id),
                    'code': wo.code,
                    'title': wo.title,
                    'status': 'ASSIGNED',
                    'priority': wo.priority,
                    'deadline': wo.deadline,
                    'estimated_duration_minutes': wo.estimated_duration_minutes,
                    'coords_x': wo.coords_x,
                    'coords_y': wo.coords_y,
                    'floor_level': wo.floor_level,
                    'zone_id': wo.zone_id,
                })

        # Group assignments by work order to apply LEAD/SOLO before ASSIST deterministically
        assignments_by_wo = {}
        for item in assignments_data:
            assignments_by_wo.setdefault(str(item['workOrderId']), []).append(item)

        # Apply assignments
        applied_list = []

        for wo_id_str, items in assignments_by_wo.items():
            wo = wos[wo_id_str]
            items.sort(key=lambda x: 0 if x.get('slotRole') in ('LEAD', 'SOLO') else 1)

            for item in items:
                tech_id_str = str(item['technicianId'])
                role = item.get('slotRole', 'SOLO')
                tech = techs[tech_id_str]

                if role == 'ASSIST' and wo.assigned_to:
                    wo.description = f"{wo.description or ''}\n[Crew Assist]: {get_user_display_name(tech.user)}".strip()
                else:
                    wo.assigned_to = tech.user

                wo.assigned_at = now
                wo.status = 'ASSIGNED'
                wo.save()

                tech.availability_status = 'BUSY'
                tech.save()

                try:
                    notify_work_order_assigned(wo, assignee=tech.user, is_reassigned=False, sender=current_user)
                except Exception:
                    pass

                applied_list.append({
                    "workOrderId": str(wo.id),
                    "workOrderCode": wo.code,
                    "technicianId": str(tech.user_id),
                    "technicianName": get_user_display_name(tech.user),
                    "slotRole": role,
                    "status": wo.status
                })

            # Tool Reservation Concurrency Handling (Once per WorkOrder, even for crew tasks)
            if wo.required_tools and isinstance(wo.required_tools, list):
                from assets.models import Tool, ToolReservation, ToolInstance
                for tool_item in wo.required_tools:
                    if isinstance(tool_item, dict):
                        t_code = tool_item.get('code')
                        req_qty = int(tool_item.get('quantity', 1))
                    else:
                        t_code = str(tool_item)
                        req_qty = 1

                    if not t_code or req_qty <= 0:
                        continue

                    tool_obj = Tool.objects.select_for_update().filter(tenant=tenant, code=t_code, is_active=True).first()
                    if tool_obj:
                        if tool_obj.available_quantity < req_qty:
                            raise ValidationError(
                                f"Dụng cụ '{tool_obj.name}' ({t_code}) không đủ số lượng khả dụng (yêu cầu: {req_qty}, hiện có: {tool_obj.available_quantity})."
                            )
                        has_tracked_instances = ToolInstance.objects.filter(tool=tool_obj, tenant=tenant).exists()
                        if has_tracked_instances:
                            inst_list = list(
                                ToolInstance.objects.select_for_update()
                                .filter(tool=tool_obj, tenant=tenant, status='AVAILABLE')
                                .exclude(inspection_status='EXPIRED')
                                .filter(Q(calibration_due_date__isnull=True) | Q(calibration_due_date__gte=now.date()))[:req_qty]
                            )
                            if len(inst_list) < req_qty:
                                raise ValidationError(
                                    f"Dụng cụ '{tool_obj.name}' ({t_code}) không đủ thiết bị đạt chuẩn hiệu chuẩn khả dụng (yêu cầu: {req_qty}, đạt chuẩn khả dụng: {len(inst_list)})."
                                )
                            for inst in inst_list:
                                ToolReservation.objects.create(
                                    tenant=tenant,
                                    tool=tool_obj,
                                    tool_instance=inst,
                                    work_order=wo,
                                    reserved_quantity=1,
                                    status='RESERVED'
                                )
                                inst.status = 'IN_USE'
                                inst.save(update_fields=['status', 'updated_at'])
                        else:
                            ToolReservation.objects.create(
                                tenant=tenant,
                                tool=tool_obj,
                                tool_instance=None,
                                work_order=wo,
                                reserved_quantity=req_qty,
                                status='RESERVED'
                            )
                        tool_obj.available_quantity -= req_qty
                        tool_obj.save(update_fields=['available_quantity', 'updated_at'])

        return {
            "appliedCount": len(applied_list),
            "assignments": applied_list
        }


class ConcurrencyConflictError(Exception):
    """Raised when a concurrent dispatch or state conflict occurs."""
    pass

