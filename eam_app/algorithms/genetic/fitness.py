# [Lập lịch di truyền GA] Đánh giá lịch theo tay nghề, tải việc và các khoản phạt.
"""
Multi-Objective Fitness Evaluation Function with Enterprise Guardrail Penalties.
Implements Rule 2 (Overload Penalty), Rule 3 (Virtual Tech / Backlog Penalty),
Rule 4 (Late SLA Penalty), Rule 8 (Heterogeneous Shifts), Rule 10 (Clustering / Frag Penalty),
and Multi-Floorplan Isolation.
"""
import math
import numpy as np
from datetime import datetime
from typing import List, Dict, Any, Tuple, Optional
from .constants import (
    WEIGHTS_BALANCED, PENALTY_OVERLOAD_BETA, PENALTY_LATE_GAMMA,
    PENALTY_BACKLOG_BASE, PENALTY_ZONE_FRAG, PENALTY_FLOORPLAN_MISMATCH,
    PENALTY_TOOL_CONFLICT, PENALTY_DEPENDENCY_ORDER, MAX_TASKS_PER_TECH_QUOTA
)
from .sub_decoding import sub_decode_route_nearest_neighbor, simulate_technician_timeline
from algorithms.hungarian.cost_matrix import is_skill_satisfied, is_certification_satisfied


# Đánh giá tay nghề so với yêu cầu của phiếu.
def calculate_task_skill_score(task, tech, catalog=None) -> float:
    """Evaluates skill compatibility on a scale of 0 to 100."""
    # Safety Certification Hard Check: Missing required cert incurs 0 score
    if task.required_certification and not is_certification_satisfied(
        task.required_certification, tech.certifications, tech_user=getattr(tech, 'user', None), catalog=catalog
    ):
        return 0.0

    if not task.required_skill:
        return 100.0

    # Skill match check: Missing required skill is a hard violation (score 0.0)
    if not is_skill_satisfied(task.required_skill, tech.skills, catalog=catalog):
        return 0.0

    # Skill level delta: Level_tech - Level_req
    req_level = getattr(task, 'min_skill_level', None) or 1
    delta = getattr(tech, 'skill_level', 1) - req_level
    if delta >= 0:
        return max(80.0, 100.0 - (delta * 5.0))
    return 0.0


# Xác định nguyên nhân một việc chưa xếp được lịch.
def _diagnose_backlog_reason(b_tsk, technicians: List[Any], catalog: Dict[str, Any],
                             backlog_id_set: set, task_by_id: Dict[str, Any]) -> str:
    """Generates a specific operational explanation for why a task landed in Backlog."""
    dep_id = getattr(b_tsk, 'depends_on_wo_id', None)
    if dep_id and dep_id in backlog_id_set:
        dep_obj = task_by_id.get(dep_id)
        dep_code = dep_obj.code if dep_obj else dep_id
        return f"Chờ phiếu tiên quyết {dep_code} được xếp lịch"

    active_pool = [
        t for t in technicians
        if not (getattr(t, 'has_explicit_schedule_context', False) and (getattr(t, 'total_horizon_minutes', 0) or 0) <= 0)
    ]
    if not active_pool:
        return "Không có kỹ thuật viên có ca trực khả dụng trong phạm vi lập lịch"

    cert_ok = [
        t for t in active_pool
        if not b_tsk.required_certification or is_certification_satisfied(
            b_tsk.required_certification, t.certifications, tech_user=getattr(t, 'user', None), catalog=catalog
        )
    ]
    if not cert_ok:
        return f"Không có KTV đạt chứng chỉ an toàn '{b_tsk.required_certification}'"

    req_lvl = getattr(b_tsk, 'min_skill_level', None) or 1
    skill_ok = [
        t for t in cert_ok
        if (not b_tsk.required_skill or is_skill_satisfied(b_tsk.required_skill, t.skills, catalog=catalog))
        and getattr(t, 'skill_level', 1) >= req_lvl
    ]
    if not skill_ok:
        skill_lbl = b_tsk.required_skill or "phù hợp"
        return f"Không có KTV đủ kỹ năng '{skill_lbl}' (tối thiểu bậc {req_lvl})"

    fp_ok = [
        t for t in skill_ok
        if t.is_roving or not t.floorplan_id or not b_tsk.floorplan_id or t.floorplan_id == b_tsk.floorplan_id
    ]
    if not fp_ok:
        return "Không có KTV phụ trách đúng mặt bằng / khu vực thiết bị"

    req_mins = b_tsk.estimated_duration_minutes
    can_fit_unbroken = False
    for t in fp_ok:
        wins = getattr(t, 'shift_windows', None)
        if wins:
            if any(w.max_minutes >= req_mins for w in wins):
                can_fit_unbroken = True
                break
        elif getattr(t, 'max_shift_minutes', 480) >= req_mins:
            can_fit_unbroken = True
            break
    if not can_fit_unbroken:
        return f"Thời lượng {req_mins}p vượt độ dài một ca trực liên tục"

    return "Vượt tổng năng lực ca làm việc (Quá tải các ca trực / không đủ khung giờ liền mạch trong phạm vi lập lịch)"


# Tìm các lần dùng cùng dụng cụ bị trùng giờ.
def _evaluate_tool_time_overlap_conflicts(tech_schedules: Dict[int, Dict[str, Any]],
                                          tool_stock: Dict[str, int]) -> float:
    """
    Detects concurrent demand exceeding available tool stock across all technicians' timelines.
    """
    if not tool_stock:
        return 0.0

    # Collect (start_dt, finish_dt, tool_code, qty, entry_ref)
    events_by_tool: Dict[str, List[Tuple[datetime, datetime, int, Dict[str, Any]]]] = {}
    for _, sched in tech_schedules.items():
        for entry in sched.get('orderedTasks', []):
            if entry.get('unscheduledInHorizon'):
                continue
            tools = entry.get('requiredTools') or []
            s_iso = entry.get('startDateTimeIso')
            f_iso = entry.get('finishDateTimeIso')
            if not tools or not s_iso or not f_iso:
                continue
            try:
                s_dt = datetime.fromisoformat(s_iso)
                f_dt = datetime.fromisoformat(f_iso)
            except Exception:
                continue
            for item in tools:
                if isinstance(item, dict):
                    code = str(item.get('code') or '').strip()
                    qty = max(1, int(item.get('quantity', 1) or 1))
                else:
                    code = str(item).strip()
                    qty = 1
                if code:
                    events_by_tool.setdefault(code, []).append((s_dt, f_dt, qty, entry))

    pen_tool = 0.0
    for code, usages in events_by_tool.items():
        stock_qty = int(tool_stock.get(code, 999))
        if stock_qty >= 999 or len(usages) <= 1:
            continue
        # Sweep-line timestamps
        points = []
        for idx, (s_dt, f_dt, qty, entry) in enumerate(usages):
            points.append((s_dt, 1, qty, idx))
            points.append((f_dt, -1, -qty, idx))
        points.sort(key=lambda p: (p[0], p[1]))  # End events before start at exact boundary

        active_qty = 0
        active_indices = set()
        for _, kind, delta, idx in points:
            active_qty += delta
            if kind > 0:
                active_indices.add(idx)
            else:
                active_indices.discard(idx)
            if active_qty > stock_qty:
                excess = active_qty - stock_qty
                pen_tool += PENALTY_TOOL_CONFLICT * excess
                for ai in active_indices:
                    usages[ai][3]['hasToolConflict'] = True
                    usages[ai][3]['toolConflictCode'] = code
    return pen_tool


# Chấm điểm cả lịch sau khi trừ điểm vi phạm ràng buộc.
# TRA CỨU | Thuật toán di truyền GA. Hàm thích nghi chấm điểm một phương án phân công.
def evaluate_individual_fitness(individual,
                                tasks: List[Any],
                                technicians: List[Any],
                                weights: Dict[str, float] = None,
                                catalog: Dict[str, Any] = None,
                                warehouse_coords: Optional[Tuple[float, float, int, str]] = None,
                                current_time=None) -> float:
    """
    Evaluates multi-objective fitness score F(X) in range [0, 100] for a GA individual.
    Computes Skill, Workload balance, Travel minimization, and operational penalties across
    single-shift or multi-day shift horizons.
    """
    w = weights or WEIGHTS_BALANCED
    w_skill = w.get('skill', 0.35)
    w_workload = w.get('workload', 0.35)
    w_travel = w.get('travel', 0.30)

    n_techs = len(technicians)
    m_tasks = len(tasks)
    genes = individual.genes

    tech_assignments = {t_idx: [] for t_idx in range(n_techs)}
    backlog_indices = []

    for task_idx, gene_val in enumerate(genes):
        if gene_val < n_techs:
            tech_assignments[gene_val].append(tasks[task_idx])
        else:
            backlog_indices.append(task_idx)

    # -------------------------------------------------------------
    # 1. Sub-decoding & Multi-Day Timeline Simulation
    # -------------------------------------------------------------
    tech_schedules = {}
    shift_times = []
    utilization_rates = []
    has_any_multi_shift = any(bool(getattr(t, 'shift_windows', None)) for t in technicians)

    total_travel_meters = 0.0
    total_skill_points = 0.0
    assigned_tasks_count = 0

    pen_overload = 0.0
    pen_late = 0.0
    pen_frag = 0.0
    pen_floorplan = 0.0
    pen_skill_cert = 0.0
    pen_dependency = 0.0

    dep_completion_map: Dict[str, datetime] = {}
    task_time_map: Dict[str, Tuple[Optional[datetime], Optional[datetime]]] = {}

    for t_idx, tech in enumerate(technicians):
        assigned_wos = tech_assignments[t_idx]
        committed_wos = getattr(tech, 'committed_tasks', []) or []
        tech_windows = getattr(tech, 'shift_windows', None)

        if not assigned_wos and not committed_wos and not tech_windows:
            tech_schedules[t_idx] = {
                "technicianId": tech.user_id,
                "technicianName": tech.name,
                "taskCount": 0,
                "committedTaskCount": 0,
                "totalMinutes": 0,
                "committedMinutes": 0,
                "newAssignedMinutes": 0,
                "capacityMinutes": 0 if getattr(tech, 'has_explicit_schedule_context', False) else tech.max_shift_minutes,
                "repairMinutes": 0,
                "travelMinutes": 0.0,
                "warehouseMinutes": 0,
                "totalDistanceMeters": 0.0,
                "overloadMinutes": 0,
                "zoneHops": 0,
                "shiftsSummary": [],
                "onHoldTasks": [
                    {"taskId": h.id, "taskCode": h.code, "taskTitle": h.title, "estimatedMinutes": h.estimated_duration_minutes}
                    for h in (getattr(tech, 'on_hold_tasks', []) or [])
                ],
                "orderedTasks": []
            }
            shift_times.append(0)
            continue

        # Rule 1: Sub-decoding Nearest Neighbor + Due Date + Dependencies
        ordered = sub_decode_route_nearest_neighbor(tech, assigned_wos, current_time=current_time)

        # Rule 2, 7 & Multi-day Window Simulation
        sim_res = simulate_technician_timeline(
            tech, ordered,
            warehouse_coords=warehouse_coords,
            shift_start_time=current_time,
            dep_completion_map=dep_completion_map
        )
        tech_schedules[t_idx] = sim_res
        shift_times.append(sim_res["totalMinutes"])

        cap_m = sim_res.get("capacityMinutes") or 0
        if cap_m > 0:
            utilization_rates.append((sim_res["totalMinutes"] / float(cap_m)) * 100.0)

        total_travel_meters += sim_res["totalDistanceMeters"]

        # Record simulated windows for cross-tech dependency checks
        for ot in sim_res["orderedTasks"]:
            s_iso = ot.get("startDateTimeIso")
            f_iso = ot.get("finishDateTimeIso")
            try:
                s_dt = datetime.fromisoformat(s_iso) if s_iso else None
                f_dt = datetime.fromisoformat(f_iso) if f_iso else None
            except Exception:
                s_dt, f_dt = None, None
            task_time_map[ot["taskId"]] = (s_dt, f_dt)

        # Skill & Floorplan Evaluation for assigned tasks
        for tsk in ordered:
            score = calculate_task_skill_score(tsk, tech, catalog=catalog)
            if score == 0.0:
                pen_skill_cert += 50.0
            total_skill_points += score
            assigned_tasks_count += 1

            # Multi-Floorplan Isolation Check (ISA-95)
            if not tech.is_roving and tech.floorplan_id and tsk.floorplan_id:
                if tech.floorplan_id != tsk.floorplan_id:
                    pen_floorplan += PENALTY_FLOORPLAN_MISMATCH

        # Rule 2: Overload Penalty (Quadratic on shift capacity violations)
        ov_mins = sim_res["overloadMinutes"]
        if ov_mins > 0:
            pen_overload += PENALTY_OVERLOAD_BETA * (ov_mins ** 2)

        # Soft daily task quota scaled by active shift count
        num_shifts = max(1, len(tech_windows) if tech_windows else 1)
        effective_quota = MAX_TASKS_PER_TECH_QUOTA * num_shifts
        if len(ordered) > effective_quota:
            pen_overload += (len(ordered) - effective_quota) * 10.0

        # Rule 4: Late SLA Penalty (both committed & newly assigned risk misses)
        for ot in sim_res["orderedTasks"]:
            if ot.get("isLate") and not ot.get("isFixed"):
                p_mins = ot.get("latenessPenaltyMinutes", min(60, ot.get("latenessMinutes", 0)))
                pen_late += min(4.0, PENALTY_LATE_GAMMA * ot.get("priorityWeight", 1.0) * (p_mins / 30.0))

        # Rule 10: Anti-fragmentation penalty scaled cleanly by number of shifts
        allowed_hops = 2 * num_shifts
        if sim_res["zoneHops"] > allowed_hops:
            pen_frag += min(10.0, PENALTY_ZONE_FRAG * (sim_res["zoneHops"] - allowed_hops))

    # Cross-technician prerequisite dependency verification
    task_by_id = {t.id: t for t in tasks}
    backlog_id_set = {tasks[b_idx].id for b_idx in backlog_indices}

    for task_idx, gene_val in enumerate(genes):
        if gene_val >= n_techs:
            continue
        tsk = tasks[task_idx]
        dep_id = getattr(tsk, 'depends_on_wo_id', None)
        if not dep_id or dep_id not in task_by_id:
            continue
        if dep_id in backlog_id_set:
            pen_dependency += PENALTY_DEPENDENCY_ORDER
            continue
        p_times = task_time_map.get(dep_id)
        c_times = task_time_map.get(tsk.id)
        if p_times and c_times and p_times[1] and c_times[0]:
            if c_times[0] < p_times[1]:
                pen_dependency += PENALTY_DEPENDENCY_ORDER

    # Shared tool time-overlap contention check across technicians
    tool_stock = (catalog or {}).get('tool_stock', {}) if catalog else {}
    pen_tool = _evaluate_tool_time_overlap_conflicts(tech_schedules, tool_stock)

    # -------------------------------------------------------------
    # 2. Rule 3: Virtual Technician (Backlog) Penalty + Root Reasons
    # -------------------------------------------------------------
    pen_backlog = 0.0
    backlog_tasks_data = []
    for b_idx in backlog_indices:
        b_tsk = tasks[b_idx]
        pen_backlog += min(15.0, b_tsk.priority_weight * 5.0)
        reason_str = _diagnose_backlog_reason(b_tsk, technicians, catalog, backlog_id_set, task_by_id)
        backlog_tasks_data.append({
            "workOrderId": b_tsk.id,
            "code": b_tsk.code,
            "title": b_tsk.title,
            "priority": b_tsk.priority,
            "requiredSkill": b_tsk.required_skill,
            "estimatedMinutes": b_tsk.estimated_duration_minutes,
            "reason": reason_str
        })

    # -------------------------------------------------------------
    # 3. Objective Normalized Scores [0, 100]
    # -------------------------------------------------------------
    if assigned_tasks_count > 0:
        f_skill = round(total_skill_points / assigned_tasks_count, 2)
    else:
        f_skill = 50.0

    # Workload Balance Score: Utilization-weighted in multi-day mode, shift_times in legacy mode
    if has_any_multi_shift and len(utilization_rates) >= 2 and max(utilization_rates) > 0:
        mean_u = np.mean(utilization_rates)
        std_u = np.std(utilization_rates)
        cv = (std_u / (mean_u + 1e-5)) * 100.0
        f_workload = round(max(0.0, min(100.0, 100.0 - cv)), 2)
    elif shift_times and max(shift_times) > 0:
        mean_time = np.mean(shift_times)
        std_time = np.std(shift_times)
        cv = (std_time / (mean_time + 1e-5)) * 100.0
        f_workload = round(max(0.0, min(100.0, 100.0 - cv)), 2)
    else:
        f_workload = 100.0

    max_possible_dist = max(1000.0, m_tasks * 250.0)
    travel_ratio = min(1.0, total_travel_meters / max_possible_dist)
    f_travel = round(max(0.0, 100.0 * (1.0 - travel_ratio)), 2)

    # -------------------------------------------------------------
    # 4. Total Composite Fitness Calculation
    # -------------------------------------------------------------
    total_penalties = (
        min(40.0, pen_overload) +
        min(30.0, pen_late) +
        min(40.0, pen_backlog) +
        min(20.0, pen_frag) +
        min(100.0, pen_skill_cert) +
        min(100.0, pen_dependency) +
        min(80.0, pen_tool) +
        min(1000.0, pen_floorplan)
    )

    base_objectives = (w_skill * f_skill) + (w_workload * f_workload) + (w_travel * f_travel)
    raw_fitness = base_objectives - total_penalties
    final_fitness = round(max(0.0, min(100.0, raw_fitness)), 2)

    individual.fitness = final_fitness
    individual.skill_score = f_skill
    individual.workload_score = f_workload
    individual.travel_score = f_travel
    individual.penalties = {
        'overload': round(pen_overload, 2),
        'late': round(pen_late, 2),
        'backlog': round(pen_backlog, 2),
        'frag': round(pen_frag, 2),
        'floorplan': round(pen_floorplan, 2),
        'skill_cert': round(pen_skill_cert, 2),
        'dependency': round(pen_dependency, 2),
        'tool': round(pen_tool, 2),
    }
    individual.schedules = tech_schedules
    individual.backlog_tasks = backlog_tasks_data

    return final_fitness
