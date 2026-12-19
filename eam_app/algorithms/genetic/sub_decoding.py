# [Lập lịch di truyền GA] Chuyển lịch phân công thành thứ tự và mốc giờ từng việc.
"""
Sub-decoding Routing Heuristics and Timeline Simulation Engine for Task 11.2 GA.
Implements Rule 1 (Nearest Neighbor + Due Date), Rule 2 (Travel Time Workload),
Rule 4 (Due Date SLA), Rule 7 (Warehouse Pickup), and Lunch Break windows.
"""
from typing import List, Dict, Tuple, Any, Optional, Set
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from django.utils import timezone
from .constants import (
    WALKING_SPEED_METERS_PER_MIN, FLOOR_PENALTY_METERS,
    WAREHOUSE_PICKUP_BUFFER_MINUTES, SHIFT_LUNCH_BREAK_MINUTES
)
from algorithms.hungarian.cost_matrix import calculate_zone_penalty, normalize_text_token


# Đổi mốc giờ về giờ Việt Nam.
def to_local_vn_time(dt: Optional[datetime]) -> Optional[datetime]:
    """Converts a timezone-aware or naive datetime to Vietnam local time (UTC+7)."""
    if dt is None:
        return None
    try:
        vn_tz = ZoneInfo("Asia/Ho_Chi_Minh")
        if timezone.is_aware(dt):
            return dt.astimezone(vn_tz)
        return dt.replace(tzinfo=ZoneInfo("UTC")).astimezone(vn_tz)
    except Exception:
        return dt


# Tính khoảng cách trên mặt bằng có xét chênh lệch tầng.
def calculate_spatial_distance_meters(x1: float, y1: float, f1: int,
                                      x2: float, y2: float, f2: int) -> float:
    """Calculates Multi-Floor Manhattan distance in meters."""
    if x1 is None or y1 is None or x2 is None or y2 is None:
        if x1 is None and x2 is None:
            return 0.0
        dz = abs(int(f1 or 1) - int(f2 or 1))
        return 50.0 + (FLOOR_PENALTY_METERS * dz)
    dx = abs(float(x1) - float(x2))
    dy = abs(float(y1) - float(y2))
    dz = abs(int(f1 or 1) - int(f2 or 1))
    return dx + dy + (FLOOR_PENALTY_METERS * dz)


# Ước lượng thời gian đi lại giữa hai vị trí.
def estimate_transit_minutes(x1: float, y1: float, f1: int, z1: str,
                             x2: float, y2: float, f2: int, z2: str) -> float:
    """Estimates walking transit minutes including spatial distance and zone transitions."""
    dist_meters = calculate_spatial_distance_meters(x1, y1, f1, x2, y2, f2)
    travel_mins = dist_meters / max(10.0, WALKING_SPEED_METERS_PER_MIN)

    # Zone transition penalty conversion (e.g. Cleanroom gowning = 15 min, Standard = 3 min)
    zone_pen = calculate_zone_penalty(z1, z2)
    if zone_pen >= 40.0:
        travel_mins += 15.0  # Controlled cleanroom gowning / sterilization
    elif zone_pen >= 15.0:
        travel_mins += 3.0   # Inter-workshop transit

    return round(travel_mins, 2)


# Tính phần thời gian vượt hạn cam kết.
def _compute_sla_lateness(task, start_ref_dt: datetime, finish_dt: datetime) -> Tuple[bool, bool, int, int]:
    """Evaluates whether a scheduled task misses its deadline/due_date."""
    if not task.due_date:
        return False, False, 0, 0
    due_local = to_local_vn_time(task.due_date)
    start_local = to_local_vn_time(start_ref_dt)
    finish_local = to_local_vn_time(finish_dt)
    if not due_local or not start_local or not finish_local:
        return False, False, 0, 0

    if due_local < start_local:
        mins_into_shift = int(max(0.0, (finish_local - start_local).total_seconds() / 60.0))
        return True, True, mins_into_shift, min(90, mins_into_shift)
    if finish_local > due_local:
        delta_mins = int((finish_local - due_local).total_seconds() / 60.0)
        return True, False, delta_mins, min(120, delta_mins)
    return False, False, 0, 0


# Tạo nhãn nhận diện lần phân công.
def _build_assignment_tag(task, tech_user_id: str) -> Tuple[str, bool, str]:
    status = getattr(task, 'status', 'CREATED')
    orig_id = getattr(task, 'original_assignee_id', None)
    orig_name = getattr(task, 'original_assignee_name', '') or ''
    if status == 'IN_PROGRESS':
        return 'DANG_THUC_HIEN', False, orig_name
    if getattr(task, 'is_fixed', False) and status == 'ASSIGNED':
        return 'GIU_NGUYEN', False, orig_name
    if orig_id and str(orig_id) != str(tech_user_id):
        return 'TAI_PHAN_CONG', True, orig_name
    if orig_id and str(orig_id) == str(tech_user_id) and status == 'ASSIGNED':
        return 'GIU_NGUYEN', False, orig_name
    return 'DE_XUAT_MOI', False, orig_name


# Chọn điểm gần tiếp theo khi dựng lộ trình trong lịch.
def sub_decode_route_nearest_neighbor(tech, assigned_tasks: List[Any],
                                      current_time=None) -> List[Any]:
    """
    Rule 1: Sub-decoding Routing Guardrail.
    Orders assigned tasks respecting intra-route prerequisites (depends_on_wo_id),
    due-date SLA urgency, priority weight, and shortest spatial transit.
    """
    if not assigned_tasks:
        return []
    if len(assigned_tasks) == 1:
        return list(assigned_tasks)

    now = current_time or timezone.now()
    remaining = list(assigned_tasks)
    ordered = []

    curr_x = tech.coords_x
    curr_y = tech.coords_y
    curr_floor = tech.floor_level
    curr_zone = tech.zone_id

    while remaining:
        remaining_ids: Set[str] = {t.id for t in remaining}
        # Only allow picking tasks whose unresolved predecessor isn't still waiting in remaining
        eligible_indices = [
            idx for idx, t in enumerate(remaining)
            if not getattr(t, 'depends_on_wo_id', None) or t.depends_on_wo_id not in remaining_ids
        ]
        if not eligible_indices:
            eligible_indices = list(range(len(remaining)))  # Cycle breaker safety

        best_idx = eligible_indices[0]
        best_score = float('inf')

        for idx in eligible_indices:
            task = remaining[idx]
            travel_mins = estimate_transit_minutes(
                curr_x, curr_y, curr_floor, curr_zone,
                task.coords_x, task.coords_y, task.floor_level, task.zone_id
            )

            due_urgency_penalty = 0.0
            if task.due_date:
                diff_hours = (task.due_date - now).total_seconds() / 3600.0
                if diff_hours <= 0.0:
                    due_urgency_penalty = -700.0 * max(1.0, getattr(task, 'priority_weight', 1.0))
                elif diff_hours <= 2.0:
                    due_urgency_penalty = -500.0
                elif diff_hours <= 4.0:
                    due_urgency_penalty = -200.0
                elif diff_hours <= 24.0:
                    due_urgency_penalty = -80.0 * getattr(task, 'priority_weight', 1.0)
                elif diff_hours <= 72.0:
                    due_urgency_penalty = -25.0 * getattr(task, 'priority_weight', 1.0)
            else:
                due_urgency_penalty = -10.0 * getattr(task, 'priority_weight', 1.0)

            composite_distance_cost = travel_mins + due_urgency_penalty
            if composite_distance_cost < best_score:
                best_score = composite_distance_cost
                best_idx = idx

        next_task = remaining.pop(best_idx)
        ordered.append(next_task)
        curr_x = next_task.coords_x
        curr_y = next_task.coords_y
        curr_floor = next_task.floor_level
        curr_zone = next_task.zone_id

    return ordered


# Mô phỏng một ca theo cách tính cũ.
def _simulate_single_shift_legacy(tech, ordered_tasks: List[Any],
                                  warehouse_coords: Optional[Tuple[float, float, int, str]],
                                  shift_start_time,
                                  dep_completion_map: Optional[Dict[str, datetime]]) -> Dict[str, Any]:
    """Preserves exact single-shift cumulative calculation when no multi-day ShiftWindows are attached."""
    start_dt = shift_start_time or timezone.now()
    current_dt = start_dt

    curr_x = tech.coords_x
    curr_y = tech.coords_y
    curr_floor = tech.floor_level
    curr_zone = tech.zone_id

    if getattr(tech, 'in_progress_remaining_minutes', 0) > 0:
        current_dt += timedelta(minutes=tech.in_progress_remaining_minutes)

    total_repair_mins = 0
    total_travel_mins = 0.0
    total_warehouse_mins = 0
    total_distance_meters = 0.0
    zone_hops = 0
    last_zone = curr_zone

    task_timeline = []
    has_taken_lunch = False
    unscheduled_overflow = 0

    for task in ordered_tasks:
        task_travel_mins = 0.0
        if task.zone_id and last_zone and task.zone_id != last_zone:
            zone_hops += 1
            last_zone = task.zone_id

        if dep_completion_map and getattr(task, 'depends_on_wo_id', None):
            dep_end = dep_completion_map.get(task.depends_on_wo_id)
            if dep_end and dep_end > current_dt:
                current_dt = dep_end

        if task.has_spare_parts:
            w_x, w_y, w_floor, w_zone = warehouse_coords or (curr_x, curr_y, curr_floor, "ZONE_WAREHOUSE")
            to_warehouse_mins = estimate_transit_minutes(curr_x, curr_y, curr_floor, curr_zone, w_x, w_y, w_floor, w_zone)
            dist_w = calculate_spatial_distance_meters(curr_x, curr_y, curr_floor, w_x, w_y, w_floor)
            total_distance_meters += dist_w
            task_travel_mins += to_warehouse_mins
            total_warehouse_mins += WAREHOUSE_PICKUP_BUFFER_MINUTES
            current_dt += timedelta(minutes=to_warehouse_mins + WAREHOUSE_PICKUP_BUFFER_MINUTES)
            curr_x, curr_y, curr_floor, curr_zone = w_x, w_y, w_floor, w_zone

        direct_travel_mins = estimate_transit_minutes(curr_x, curr_y, curr_floor, curr_zone,
                                                      task.coords_x, task.coords_y, task.floor_level, task.zone_id)
        dist_direct = calculate_spatial_distance_meters(curr_x, curr_y, curr_floor,
                                                        task.coords_x, task.coords_y, task.floor_level)
        total_distance_meters += dist_direct
        task_travel_mins += direct_travel_mins
        total_travel_mins += task_travel_mins
        current_dt += timedelta(minutes=direct_travel_mins)

        task_start_dt = current_dt
        local_cand = to_local_vn_time(task_start_dt)
        local_shift_start = to_local_vn_time(start_dt)
        if not has_taken_lunch and local_shift_start and local_cand and local_shift_start.hour < 13:
            task_est_finish = local_cand + timedelta(minutes=task.estimated_duration_minutes)
            crosses_lunch = (
                (local_cand.hour == 12) or
                (local_cand.hour < 12 and (task_est_finish.hour > 12 or (task_est_finish.hour == 12 and task_est_finish.minute >= 30)))
            )
            if crosses_lunch and local_cand.hour <= 13:
                current_dt += timedelta(minutes=SHIFT_LUNCH_BREAK_MINUTES)
                task_start_dt = current_dt
                has_taken_lunch = True

        repair_mins = task.estimated_duration_minutes
        total_repair_mins += repair_mins
        current_dt += timedelta(minutes=repair_mins)
        task_finish_dt = current_dt

        if dep_completion_map is not None:
            dep_completion_map[task.id] = task_finish_dt

        is_late, is_backlog_past_due, lateness_minutes, lateness_penalty_minutes = _compute_sla_lateness(
            task, start_dt, task_finish_dt
        )
        local_start = to_local_vn_time(task_start_dt)
        local_finish = to_local_vn_time(task_finish_dt)
        local_due = to_local_vn_time(task.due_date) if task.due_date else None
        tag, was_reassigned, prev_name = _build_assignment_tag(task, tech.user_id)

        task_timeline.append({
            "taskId": task.id,
            "taskCode": task.code,
            "taskTitle": task.title,
            "taskStatus": getattr(task, 'status', 'CREATED'),
            "priority": task.priority,
            "priorityWeight": task.priority_weight,
            "workDate": local_start.strftime("%Y-%m-%d") if local_start else "",
            "workDateDisplay": local_start.strftime("%d/%m") if local_start else "",
            "shiftCode": "CURRENT",
            "shiftName": "Ca hiện tại",
            "isOvernight": False,
            "startTime": local_start.strftime("%H:%M") if local_start else "--:--",
            "finishTime": local_finish.strftime("%H:%M") if local_finish else "--:--",
            "startDateTimeIso": local_start.isoformat() if local_start else "",
            "finishDateTimeIso": local_finish.isoformat() if local_finish else "",
            "dueTime": local_due.strftime("%H:%M") if local_due else "N/A",
            "dueDateDisplay": local_due.strftime("%d/%m") if local_due else "",
            "isLate": is_late,
            "isBacklogPastDue": is_backlog_past_due,
            "latenessMinutes": lateness_minutes,
            "latenessPenaltyMinutes": lateness_penalty_minutes,
            "travelMinutes": round(task_travel_mins, 1),
            "repairMinutes": repair_mins,
            "hasSpareParts": task.has_spare_parts,
            "requiredTools": list(getattr(task, 'required_tools', []) or []),
            "isFixed": False,
            "wasReassigned": was_reassigned,
            "previousAssigneeName": prev_name,
            "assignmentTag": tag,
            "unscheduledInHorizon": False,
        })

        curr_x, curr_y, curr_floor, curr_zone = task.coords_x, task.coords_y, task.floor_level, task.zone_id

    in_prog_remaining = getattr(tech, 'in_progress_remaining_minutes', 0) or 0
    total_shift_time_mins = int(round(total_repair_mins + total_travel_mins + total_warehouse_mins + in_prog_remaining))

    if getattr(tech, 'has_explicit_schedule_context', False) and not getattr(tech, 'shift_windows', None):
        # Explicitly OFF/LEAVE across the entire horizon -> any newly assigned task is overloaded
        overload_mins = total_shift_time_mins if ordered_tasks else 0
    else:
        overload_mins = max(0, total_shift_time_mins - tech.max_shift_minutes)

    return {
        "technicianId": tech.user_id,
        "technicianName": tech.name,
        "taskCount": len(ordered_tasks),
        "committedTaskCount": len(getattr(tech, 'committed_tasks', []) or []),
        "totalMinutes": total_shift_time_mins,
        "committedMinutes": getattr(tech, 'committed_minutes', 0) or in_prog_remaining,
        "newAssignedMinutes": int(round(total_repair_mins + total_travel_mins + total_warehouse_mins)),
        "capacityMinutes": 0 if getattr(tech, 'has_explicit_schedule_context', False) else tech.max_shift_minutes,
        "repairMinutes": total_repair_mins,
        "travelMinutes": round(total_travel_mins, 1),
        "warehouseMinutes": total_warehouse_mins,
        "inProgressMinutes": in_prog_remaining,
        "totalDistanceMeters": round(total_distance_meters, 1),
        "overloadMinutes": overload_mins + unscheduled_overflow,
        "zoneHops": zone_hops,
        "shiftsSummary": [],
        "onHoldTasks": [
            {"taskId": h.id, "taskCode": h.code, "taskTitle": h.title, "estimatedMinutes": h.estimated_duration_minutes}
            for h in (getattr(tech, 'on_hold_tasks', []) or [])
        ],
        "orderedTasks": task_timeline
    }


# Ghép thời gian di chuyển và làm việc để kiểm tra lịch của từng người.
# TRA CỨU | Mô phỏng lịch kỹ thuật viên qua các ca để tính thời gian thực hiện và di chuyển.
def simulate_technician_timeline(tech, ordered_tasks: List[Any],
                                 warehouse_coords: Optional[Tuple[float, float, int, str]] = None,
                                 shift_start_time=None,
                                 dep_completion_map: Optional[Dict[str, datetime]] = None) -> Dict[str, Any]:
    """
    Simulates timeline across either discrete multi-day ShiftWindows (committed obligations first,
    non-interruptible tasks, rest & OFF/LEAVE exclusions) or single-shift legacy mode.
    """
    windows = getattr(tech, 'shift_windows', None)
    if not windows:
        return _simulate_single_shift_legacy(tech, ordered_tasks, warehouse_coords, shift_start_time, dep_completion_map)

    start_ref = to_local_vn_time(shift_start_time or timezone.now())
    slot_states = []
    for w in windows:
        if w.end_dt > start_ref:
            eff_cursor = max(w.start_dt, start_ref)
            slot_states.append({
                'win': w,
                'cursor': eff_cursor,
                'lunch_taken': False,
                'used_mins': 0,
                'task_count': 0,
                'prev_pos': None,
                'last_zone': w.duty_zone_id or tech.zone_id,
            })

    if not slot_states:
        return _simulate_single_shift_legacy(tech, ordered_tasks, warehouse_coords, shift_start_time, dep_completion_map)

    committed_tasks = list(getattr(tech, 'committed_tasks', []) or [])
    in_prog_committed = [t for t in committed_tasks if t.status == 'IN_PROGRESS']
    assigned_committed = [t for t in committed_tasks if t.status != 'IN_PROGRESS']

    total_repair_mins = 0
    total_travel_mins = 0.0
    total_warehouse_mins = 0
    committed_total_mins = 0
    new_assigned_total_mins = 0
    total_distance_meters = 0.0
    zone_hops = 0
    overload_mins = 0
    unscheduled_new_count = 0

    timeline_entries: List[Dict[str, Any]] = []

    # 1. Anchor IN_PROGRESS obligations immediately at start_ref (fixed, unmovable)
    ip_cursor = start_ref
    for ip_task in in_prog_committed:
        rem_mins = max(10, getattr(ip_task, 'remaining_minutes', ip_task.estimated_duration_minutes))
        ip_start = ip_cursor
        ip_finish = ip_start + timedelta(minutes=rem_mins)
        ip_cursor = ip_finish
        committed_total_mins += rem_mins

        if dep_completion_map is not None:
            dep_completion_map[ip_task.id] = ip_finish

        # Advance any overlapping shift slot cursors so future tasks cannot overlap IN_PROGRESS
        matched_win = slot_states[0]['win']
        for st in slot_states:
            if st['win'].start_dt <= ip_finish and st['win'].end_dt > ip_start:
                st['cursor'] = max(st['cursor'], min(st['win'].end_dt, ip_finish))
                st['used_mins'] += rem_mins
                st['task_count'] += 1
                st['prev_pos'] = (ip_task.coords_x, ip_task.coords_y, ip_task.floor_level, ip_task.zone_id)
                st['last_zone'] = ip_task.zone_id or st['last_zone']
                matched_win = st['win']

        is_late, is_backlog_past_due, lateness_minutes, lateness_penalty_minutes = _compute_sla_lateness(
            ip_task, start_ref, ip_finish
        )
        local_due = to_local_vn_time(ip_task.due_date) if ip_task.due_date else None
        timeline_entries.append({
            "taskId": ip_task.id,
            "taskCode": ip_task.code,
            "taskTitle": ip_task.title,
            "taskStatus": "IN_PROGRESS",
            "priority": ip_task.priority,
            "priorityWeight": ip_task.priority_weight,
            "workDate": matched_win.local_date_str,
            "workDateDisplay": matched_win.display_date,
            "shiftCode": matched_win.shift_code,
            "shiftName": matched_win.shift_name,
            "isOvernight": matched_win.is_overnight,
            "startTime": ip_start.strftime("%H:%M"),
            "finishTime": ip_finish.strftime("%H:%M"),
            "startDateTimeIso": ip_start.isoformat(),
            "finishDateTimeIso": ip_finish.isoformat(),
            "dueTime": local_due.strftime("%H:%M") if local_due else "N/A",
            "dueDateDisplay": local_due.strftime("%d/%m") if local_due else "",
            "isLate": is_late,
            "isBacklogPastDue": is_backlog_past_due,
            "latenessMinutes": lateness_minutes,
            "latenessPenaltyMinutes": lateness_penalty_minutes,
            "travelMinutes": 0.0,
            "repairMinutes": rem_mins,
            "hasSpareParts": ip_task.has_spare_parts,
            "requiredTools": list(getattr(ip_task, 'required_tools', []) or []),
            "isFixed": True,
            "wasReassigned": False,
            "previousAssigneeName": "",
            "assignmentTag": "DANG_THUC_HIEN",
            "unscheduledInHorizon": False,
        })

    # Helper to place non-interruptible task inside the earliest fitting ShiftWindow
    # Tìm khoảng trống sớm nhất có thể nhận thêm việc.
    def _place_in_earliest_slot(task, is_fixed_flag: bool) -> None:
        nonlocal total_repair_mins, total_travel_mins, total_warehouse_mins
        nonlocal committed_total_mins, new_assigned_total_mins, total_distance_meters
        nonlocal zone_hops, overload_mins, unscheduled_new_count

        earliest_dt = start_ref
        if dep_completion_map and getattr(task, 'depends_on_wo_id', None):
            dep_end = dep_completion_map.get(task.depends_on_wo_id)
            if dep_end and dep_end > earliest_dt:
                earliest_dt = dep_end

        repair_mins = task.estimated_duration_minutes
        placed = False

        for st in slot_states:
            win = st['win']
            if st['cursor'] >= win.end_dt or earliest_dt >= win.end_dt:
                continue

            if st['prev_pos']:
                bx, by, bf, bz = st['prev_pos']
            else:
                bx, by, bf = tech.coords_x, tech.coords_y, tech.floor_level
                bz = win.duty_zone_id or tech.zone_id

            step_travel_mins = 0.0
            step_dist_meters = 0.0
            step_wh_mins = 0
            ax, ay, af, az = bx, by, bf, bz

            if task.has_spare_parts:
                w_x, w_y, w_floor, w_zone = warehouse_coords or (ax, ay, af, "ZONE_WAREHOUSE")
                to_wh = estimate_transit_minutes(ax, ay, af, az, w_x, w_y, w_floor, w_zone)
                d_wh = calculate_spatial_distance_meters(ax, ay, af, w_x, w_y, w_floor)
                step_travel_mins += to_wh
                step_dist_meters += d_wh
                step_wh_mins = WAREHOUSE_PICKUP_BUFFER_MINUTES
                ax, ay, af, az = w_x, w_y, w_floor, w_zone

            direct_mins = estimate_transit_minutes(ax, ay, af, az, task.coords_x, task.coords_y, task.floor_level, task.zone_id)
            d_direct = calculate_spatial_distance_meters(ax, ay, af, task.coords_x, task.coords_y, task.floor_level)
            step_travel_mins += direct_mins
            step_dist_meters += d_direct

            cand_start = max(st['cursor'], earliest_dt) + timedelta(minutes=step_travel_mins + step_wh_mins)
            took_lunch = False
            if not st['lunch_taken'] and not win.is_overnight and win.start_dt.hour < 13:
                est_fin = cand_start + timedelta(minutes=repair_mins)
                crosses_lunch = (
                    (cand_start.hour == 12) or
                    (cand_start.hour < 12 and (est_fin.hour > 12 or (est_fin.hour == 12 and est_fin.minute >= 30)))
                )
                if crosses_lunch and cand_start.hour <= 13:
                    cand_start += timedelta(minutes=SHIFT_LUNCH_BREAK_MINUTES)
                    took_lunch = True

            cand_finish = cand_start + timedelta(minutes=repair_mins)
            if cand_finish <= win.end_dt:
                # Fits cleanly unbroken within this shift window!
                st['cursor'] = cand_finish
                if took_lunch:
                    st['lunch_taken'] = True
                if task.zone_id and st['last_zone'] and task.zone_id != st['last_zone']:
                    zone_hops += 1
                    st['last_zone'] = task.zone_id
                st['prev_pos'] = (task.coords_x, task.coords_y, task.floor_level, task.zone_id)
                st['task_count'] += 1
                slot_mins = int(round(repair_mins + step_travel_mins + step_wh_mins))
                st['used_mins'] += slot_mins

                if is_fixed_flag:
                    committed_total_mins += slot_mins
                else:
                    new_assigned_total_mins += slot_mins
                    total_repair_mins += repair_mins
                    total_travel_mins += step_travel_mins
                    total_warehouse_mins += step_wh_mins
                    total_distance_meters += step_dist_meters

                if dep_completion_map is not None:
                    dep_completion_map[task.id] = cand_finish

                is_late, is_backlog_past_due, lateness_minutes, lateness_penalty_minutes = _compute_sla_lateness(
                    task, start_ref, cand_finish
                )
                local_due = to_local_vn_time(task.due_date) if task.due_date else None
                tag, was_reassigned, prev_name = _build_assignment_tag(task, tech.user_id)
                timeline_entries.append({
                    "taskId": task.id,
                    "taskCode": task.code,
                    "taskTitle": task.title,
                    "taskStatus": getattr(task, 'status', 'CREATED'),
                    "priority": task.priority,
                    "priorityWeight": task.priority_weight,
                    "workDate": win.local_date_str,
                    "workDateDisplay": win.display_date,
                    "shiftCode": win.shift_code,
                    "shiftName": win.shift_name,
                    "isOvernight": win.is_overnight,
                    "startTime": cand_start.strftime("%H:%M"),
                    "finishTime": cand_finish.strftime("%H:%M"),
                    "startDateTimeIso": cand_start.isoformat(),
                    "finishDateTimeIso": cand_finish.isoformat(),
                    "dueTime": local_due.strftime("%H:%M") if local_due else "N/A",
                    "dueDateDisplay": local_due.strftime("%d/%m") if local_due else "",
                    "isLate": is_late,
                    "isBacklogPastDue": is_backlog_past_due,
                    "latenessMinutes": lateness_minutes,
                    "latenessPenaltyMinutes": lateness_penalty_minutes,
                    "travelMinutes": round(step_travel_mins, 1),
                    "repairMinutes": repair_mins,
                    "hasSpareParts": task.has_spare_parts,
                    "requiredTools": list(getattr(task, 'required_tools', []) or []),
                    "isFixed": is_fixed_flag,
                    "wasReassigned": was_reassigned,
                    "previousAssigneeName": prev_name,
                    "assignmentTag": tag,
                    "unscheduledInHorizon": False,
                })
                placed = True
                break

        if not placed:
            # Overflowed beyond all remaining unbroken ShiftWindows
            overload_mins += repair_mins
            if not is_fixed_flag:
                unscheduled_new_count += 1
                total_repair_mins += repair_mins
                new_assigned_total_mins += repair_mins
            else:
                committed_total_mins += repair_mins
            local_due = to_local_vn_time(task.due_date) if task.due_date else None
            tag, was_reassigned, prev_name = _build_assignment_tag(task, tech.user_id)
            timeline_entries.append({
                "taskId": task.id,
                "taskCode": task.code,
                "taskTitle": task.title,
                "taskStatus": getattr(task, 'status', 'CREATED'),
                "priority": task.priority,
                "priorityWeight": task.priority_weight,
                "workDate": "OVERFLOW",
                "workDateDisplay": "Quá tải ca",
                "shiftCode": "OVERFLOW",
                "shiftName": "Vượt lịch ca trực",
                "isOvernight": False,
                "startTime": "--:--",
                "finishTime": "--:--",
                "startDateTimeIso": "",
                "finishDateTimeIso": "",
                "dueTime": local_due.strftime("%H:%M") if local_due else "N/A",
                "dueDateDisplay": local_due.strftime("%d/%m") if local_due else "",
                "isLate": True,
                "isBacklogPastDue": True if (local_due and local_due < start_ref) else False,
                "latenessMinutes": 120,
                "latenessPenaltyMinutes": 120,
                "travelMinutes": 0.0,
                "repairMinutes": repair_mins,
                "hasSpareParts": task.has_spare_parts,
                "requiredTools": list(getattr(task, 'required_tools', []) or []),
                "isFixed": is_fixed_flag,
                "wasReassigned": was_reassigned,
                "previousAssigneeName": prev_name,
                "assignmentTag": tag,
                "unscheduledInHorizon": True,
            })

    # 2. Place fixed kept ASSIGNED obligations BEFORE optimizing new GA work orders
    for c_task in assigned_committed:
        _place_in_earliest_slot(c_task, is_fixed_flag=True)

    # 3. Place newly GA-assigned work orders across remaining multi-day slots
    for task in ordered_tasks:
        _place_in_earliest_slot(task, is_fixed_flag=False)

    # Chronological timeline order
    timeline_entries.sort(key=lambda e: (1 if e.get('unscheduledInHorizon') else 0, e.get('startDateTimeIso') or '9999'))

    capacity_minutes = sum(st['win'].max_minutes for st in slot_states)
    total_time_mins = committed_total_mins + new_assigned_total_mins
    in_prog_mins = sum(max(10, getattr(t, 'remaining_minutes', t.estimated_duration_minutes)) for t in in_prog_committed)
    if in_prog_mins == 0:
        in_prog_mins = getattr(tech, 'in_progress_remaining_minutes', 0) or 0

    shifts_summary = [
        {
            "workDate": st['win'].local_date_str,
            "workDateDisplay": st['win'].display_date,
            "shiftCode": st['win'].shift_code,
            "shiftName": st['win'].shift_name,
            "isOvernight": st['win'].is_overnight,
            "dutyZoneId": st['win'].duty_zone_id,
            "capacityMinutes": st['win'].max_minutes,
            "usedMinutes": min(st['win'].max_minutes, st['used_mins']),
            "taskCount": st['task_count'],
            "restAdjusted": st['win'].rest_adjusted,
        }
        for st in slot_states
    ]

    return {
        "technicianId": tech.user_id,
        "technicianName": tech.name,
        "taskCount": len(ordered_tasks),
        "committedTaskCount": len(committed_tasks),
        "unscheduledOverflowCount": unscheduled_new_count,
        "totalMinutes": int(round(total_time_mins)),
        "committedMinutes": int(round(committed_total_mins)),
        "newAssignedMinutes": int(round(new_assigned_total_mins)),
        "capacityMinutes": int(capacity_minutes),
        "utilizationPercent": round(min(100.0, (total_time_mins / capacity_minutes) * 100.0), 1) if capacity_minutes > 0 else 0.0,
        "repairMinutes": total_repair_mins,
        "travelMinutes": round(total_travel_mins, 1),
        "warehouseMinutes": total_warehouse_mins,
        "inProgressMinutes": in_prog_mins,
        "totalDistanceMeters": round(total_distance_meters, 1),
        "overloadMinutes": int(overload_mins),
        "zoneHops": zone_hops,
        "shiftsSummary": shifts_summary,
        "restWarnings": list(getattr(tech, 'rest_warnings', []) or []),
        "offDates": sorted(d.strftime("%d/%m") for d in (getattr(tech, 'off_dates', set()) or set())),
        "leaveDates": sorted(d.strftime("%d/%m") for d in (getattr(tech, 'leave_dates', set()) or set())),
        "onHoldTasks": [
            {"taskId": h.id, "taskCode": h.code, "taskTitle": h.title, "estimatedMinutes": h.estimated_duration_minutes}
            for h in (getattr(tech, 'on_hold_tasks', []) or [])
        ],
        "orderedTasks": timeline_entries
    }
