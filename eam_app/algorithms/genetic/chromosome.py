# [Lập lịch di truyền GA] Biểu diễn một lịch và các khoảng thời gian của ca.
"""
Chromosome Representation and Individual Abstractions for GA Scheduling.
"""
from typing import List, Dict, Any, Optional, Set
from datetime import datetime, timedelta, date
from decimal import Decimal
from zoneinfo import ZoneInfo
from django.utils import timezone
from .constants import (
    PRIORITY_WEIGHTS, DEFAULT_SHIFT_MINUTES, GENERAL_ZONE_TOKENS,
    DEFAULT_PLANNING_HORIZON_DAYS, MIN_INTER_SHIFT_REST_HOURS
)

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


class ShiftWindow:
    """Discrete shift window on a specific calendar date for multi-day GA scheduling."""
    # Khởi tạo ShiftWindow từ work_date, shift_code, shift_name.
    def __init__(self, work_date: date, shift_code: str, shift_name: str,
                 start_dt: datetime, end_dt: datetime,
                 is_overnight: bool = False, duty_zone_id: str = "",
                 rest_adjusted: bool = False):
        self.work_date = work_date
        self.shift_code = shift_code
        self.shift_name = shift_name
        self.start_dt = start_dt
        self.end_dt = end_dt
        self.is_overnight = bool(is_overnight)
        self.duty_zone_id = duty_zone_id or ""
        self.rest_adjusted = rest_adjusted
        self.max_minutes = max(0, int((end_dt - start_dt).total_seconds() // 60))
        self.local_date_str = work_date.strftime("%Y-%m-%d")
        self.display_date = work_date.strftime("%d/%m")


# Gắn múi giờ Việt Nam khi xử lý mốc thời gian của ca.
def _to_vn_aware(dt_val: Optional[datetime]) -> Optional[datetime]:
    if dt_val is None:
        return None
    if timezone.is_aware(dt_val):
        return dt_val.astimezone(VN_TZ)
    return dt_val.replace(tzinfo=VN_TZ)


# Xác định khoảng bắt đầu và kết thúc từng ca.
def build_shift_windows(schedules: List[Any],
                        current_time: Optional[datetime] = None,
                        planning_start_date: Optional[date] = None,
                        planning_horizon_days: int = DEFAULT_PLANNING_HORIZON_DAYS,
                        min_rest_hours: float = MIN_INTER_SHIFT_REST_HOURS):
    """
    Converts TechnicianSchedule rows across multiple days into ordered legal ShiftWindow objects,
    skipping OFF/LEAVE/ended shifts and enforcing minimum inter-shift rest hours.
    Returns (windows, off_dates, leave_dates, rest_warnings).
    """
    now = _to_vn_aware(current_time or timezone.now())
    start_d = planning_start_date or now.date()
    end_d = start_d + timedelta(days=max(1, int(planning_horizon_days or 1)) - 1)

    off_dates: Set[date] = set()
    leave_dates: Set[date] = set()
    raw_on_duty = []

    for sched in (schedules or []):
        st_status = getattr(sched, 'status', 'ON_DUTY')
        w_date = getattr(sched, 'work_date', None)
        if w_date is None:
            continue
        if st_status == 'OFF':
            off_dates.add(w_date)
            continue
        if st_status == 'LEAVE':
            leave_dates.add(w_date)
            continue
        if st_status == 'ON_DUTY':
            raw_on_duty.append(sched)

    # Chronological order by work_date and template start_time
    # Tạo khóa so sánh khi sắp xếp.
    def _sort_key(s):
        tmpl = getattr(s, 'shift_template', None)
        st_t = getattr(tmpl, 'start_time', None) if tmpl else None
        return (s.work_date, st_t.hour if st_t else 8, st_t.minute if st_t else 0)

    raw_on_duty.sort(key=_sort_key)

    windows: List[ShiftWindow] = []
    rest_warnings: List[str] = []

    for sched in raw_on_duty:
        tmpl = getattr(sched, 'shift_template', None)
        if tmpl and getattr(tmpl, 'is_active', True) is False:
            continue

        w_date = sched.work_date
        # Ignore past dates outside [start_d - 1, end_d] (yesterday only if overnight extends past now)
        if w_date > end_d or w_date < (start_d - timedelta(days=1)):
            continue

        if tmpl:
            st_t = tmpl.start_time
            et_t = tmpl.end_time
            shift_code = tmpl.code
            shift_name = tmpl.name
            is_ov = bool(getattr(tmpl, 'is_overnight', False))
        else:
            from datetime import time as dt_time
            st_t = dt_time(8, 0)
            et_t = dt_time(17, 0)
            shift_code = 'DEFAULT'
            shift_name = 'Ca hành chính'
            is_ov = False

        raw_start = datetime(w_date.year, w_date.month, w_date.day, st_t.hour, st_t.minute, st_t.second, tzinfo=VN_TZ)
        raw_end = datetime(w_date.year, w_date.month, w_date.day, et_t.hour, et_t.minute, et_t.second, tzinfo=VN_TZ)
        if is_ov or raw_end <= raw_start:
            raw_end += timedelta(days=1)

        # Yesterday's row is only relevant if it's an overnight shift still running at current_time
        if w_date < start_d and raw_end <= now:
            continue
        if raw_end <= now:
            continue

        eff_start = max(raw_start, now)
        rest_adjusted = False

        # Enforce minimum rest gap after previous scheduled window (skip same window date guard)
        if windows:
            prev = windows[-1]
            rest_ready = prev.end_dt + timedelta(hours=min_rest_hours)
            if eff_start < rest_ready:
                rest_adjusted = True
                if rest_ready >= raw_end:
                    rest_warnings.append(
                        f"Bỏ qua ca {shift_name} ({w_date.strftime('%d/%m')}) do không đủ {int(min_rest_hours)}h nghỉ sau ca trước."
                    )
                    continue
                eff_start = rest_ready
                rest_warnings.append(
                    f"Lùi giờ bắt đầu ca {shift_name} ({w_date.strftime('%d/%m')}) tới {eff_start.strftime('%H:%M')} để đảm bảo {int(min_rest_hours)}h nghỉ."
                )

        if (raw_end - eff_start).total_seconds() < 60:
            continue

        windows.append(ShiftWindow(
            work_date=w_date,
            shift_code=shift_code,
            shift_name=shift_name,
            start_dt=eff_start,
            end_dt=raw_end,
            is_overnight=is_ov,
            duty_zone_id=getattr(sched, 'duty_zone_id', '') or '',
            rest_adjusted=rest_adjusted
        ))

    return windows, off_dates, leave_dates, rest_warnings


class GATask:
    """Lightweight representation of a Work Order for fast GA fitness evaluation."""
    # Khởi tạo GATask từ wo, catalog, allow_reassign.
    def __init__(self, wo, catalog=None, allow_reassign: Optional[bool] = None):
        self.id = str(wo.id)
        self.code = getattr(wo, 'code', f"WO-{str(wo.id)[:8].upper()}")
        self.title = wo.title or ""
        self.status = getattr(wo, 'status', 'CREATED') or 'CREATED'
        self.priority = wo.priority or 'MEDIUM'
        self.priority_weight = PRIORITY_WEIGHTS.get(self.priority, 1.0)
        self.required_skill = wo.required_skill or ""
        self.min_skill_level = int(wo.min_skill_level or 1)
        self.required_certification = wo.required_certification or ""
        self.required_tools = wo.required_tools or []

        self.original_assignee_id = str(wo.assigned_to_id) if getattr(wo, 'assigned_to_id', None) else None
        orig_user = getattr(wo, 'assigned_to', None)
        if orig_user:
            full_n = orig_user.get_full_name() if hasattr(orig_user, 'get_full_name') and callable(orig_user.get_full_name) else ""
            self.original_assignee_name = full_n or getattr(orig_user, 'username', '')
        else:
            self.original_assignee_name = ""

        # Check spare parts: either JSON list or related materials
        has_spare_parts = False
        parts_list = getattr(wo, 'required_spare_parts', None)
        if parts_list and isinstance(parts_list, list) and len(parts_list) > 0:
            has_spare_parts = True
        elif hasattr(wo, 'materials') and wo.materials.exists():
            has_spare_parts = True
        self.has_spare_parts = has_spare_parts
        self.required_spare_parts = parts_list or []

        self.estimated_duration_minutes = int(wo.estimated_duration_minutes or 60)
        self.actual_start_time = getattr(wo, 'actual_start_time', None)
        self.hold_accumulated_seconds = int(getattr(wo, 'hold_accumulated_seconds', 0) or 0)
        self.remaining_minutes = self.estimated_duration_minutes
        if self.status == 'IN_PROGRESS' and self.actual_start_time:
            elapsed_sec = max(0.0, (timezone.now() - self.actual_start_time).total_seconds() - self.hold_accumulated_seconds)
            self.remaining_minutes = max(10, self.estimated_duration_minutes - int(elapsed_sec // 60))

        self.allow_reassign = bool(allow_reassign) if allow_reassign is not None else (self.status in ('CREATED', 'PENDING'))
        self.is_fixed = (self.status == 'IN_PROGRESS') or (self.status == 'ASSIGNED' and not self.allow_reassign)
        self.due_date = getattr(wo, 'due_date', None) or getattr(wo, 'deadline', None)
        
        # 3-Tier Spatial Fallback (WorkOrder -> Asset -> Location)
        coords_x = wo.coords_x
        coords_y = wo.coords_y
        floor_level = wo.floor_level
        zone_id = wo.zone_id

        asset_obj = getattr(wo, 'asset', None)
        loc_obj = getattr(asset_obj, 'location', None) if asset_obj else None

        if coords_x is None and asset_obj and getattr(asset_obj, 'coords_x', None) is not None:
            coords_x = asset_obj.coords_x
            coords_y = getattr(asset_obj, 'coords_y', 0.0)
            floor_level = getattr(asset_obj, 'floor_level', floor_level)
            if not zone_id and getattr(asset_obj, 'zone_id', None):
                zone_id = asset_obj.zone_id

        if coords_x is None and loc_obj and getattr(loc_obj, 'center_x', None) is not None:
            coords_x = loc_obj.center_x
            coords_y = getattr(loc_obj, 'center_y', 0.0)
            floor_level = getattr(loc_obj, 'floor_level', floor_level)
            if not zone_id and getattr(loc_obj, 'code', None):
                zone_id = loc_obj.code

        self.coords_x = float(coords_x if coords_x is not None else 0.0)
        self.coords_y = float(coords_y if coords_y is not None else 0.0)
        self.floor_level = int(floor_level or 1)
        self.zone_id = zone_id or ""
        
        # Resolve Floorplan ID from Asset Location parent or catalog
        self.floorplan_id = ""
        if catalog and self.zone_id:
            zone_to_fp = catalog.get('zone_to_floorplan', {})
            from algorithms.hungarian.cost_matrix import normalize_text_token
            self.floorplan_id = zone_to_fp.get(normalize_text_token(self.zone_id), "")
            
        if not self.floorplan_id and loc_obj:
            if getattr(loc_obj, 'zone_type', '') == 'FLOORPLAN':
                self.floorplan_id = str(loc_obj.id)
            elif getattr(loc_obj, 'parent_id', None):
                self.floorplan_id = str(loc_obj.parent_id)

        self.depends_on_wo_id = str(wo.depends_on_wo_id) if getattr(wo, 'depends_on_wo_id', None) else None
        self.is_crew_task = bool(getattr(wo, 'is_crew_task', False))


class GATechnician:
    """Lightweight representation of a Technician across single or multi-day shift horizons."""
    # Khởi tạo GATechnician từ profile, current_time, catalog.
    def __init__(self, profile, current_time=None, catalog=None, today_schedule=None, active_wo=None,
                 schedules: Optional[List[Any]] = None,
                 committed_wos: Optional[List[Any]] = None,
                 on_hold_wos: Optional[List[Any]] = None,
                 planning_start_date: Optional[date] = None,
                 planning_horizon_days: int = DEFAULT_PLANNING_HORIZON_DAYS):
        self.user_id = str(profile.user_id)
        self.user = getattr(profile, 'user', None)
        self.username = getattr(profile.user, 'username', self.user_id) if self.user else self.user_id
        if self.user and hasattr(self.user, 'get_full_name') and callable(self.user.get_full_name):
            self.name = self.user.get_full_name() or self.username
        else:
            self.name = self.username

        self.skills = profile.skills or []
        self.skill_level = int(profile.skill_level or 1)
        self.certifications = profile.certifications or []
        self.availability_status = getattr(profile, 'availability_status', 'AVAILABLE')
        self.has_explicit_schedule_context = (schedules is not None)

        # Multi-day shift windows when schedule rows are supplied
        self.shift_windows: List[ShiftWindow] = []
        self.off_dates: Set[date] = set()
        self.leave_dates: Set[date] = set()
        self.rest_warnings: List[str] = []

        if schedules is not None:
            self.shift_windows, self.off_dates, self.leave_dates, self.rest_warnings = build_shift_windows(
                schedules=schedules,
                current_time=current_time,
                planning_start_date=planning_start_date,
                planning_horizon_days=planning_horizon_days,
            )

        # Effective single-shift duration fallback (Rule 8 / legacy compatibility)
        ref_sched = today_schedule
        if ref_sched is None and schedules:
            ref_sched = next((s for s in schedules if getattr(s, 'status', '') == 'ON_DUTY'), None)

        max_shift = getattr(profile, 'max_shift_minutes', None) or DEFAULT_SHIFT_MINUTES
        if ref_sched and getattr(ref_sched, 'shift_template', None):
            tmpl = ref_sched.shift_template
            st = tmpl.start_time
            et = tmpl.end_time
            dur = (et.hour * 60 + et.minute) - (st.hour * 60 + st.minute)
            if getattr(tmpl, 'is_overnight', False) or dur <= 0:
                dur += 24 * 60
            if dur > 0:
                max_shift = dur
        self.max_shift_minutes = int(max_shift)

        if self.shift_windows:
            self.total_horizon_minutes = sum(w.max_minutes for w in self.shift_windows)
        elif self.has_explicit_schedule_context:
            self.total_horizon_minutes = 0
        else:
            self.total_horizon_minutes = self.max_shift_minutes

        # Base origin position (Priority: Current active/today schedule duty zone -> Profile zone)
        effective_zone = profile.zone_id or ""
        if self.shift_windows and self.shift_windows[0].duty_zone_id:
            effective_zone = self.shift_windows[0].duty_zone_id
        elif ref_sched and getattr(ref_sched, 'duty_zone_id', None):
            effective_zone = ref_sched.duty_zone_id

        self.zone_id = effective_zone
        self.coords_x = float(profile.coords_x if profile.coords_x is not None else 0.0)
        self.coords_y = float(profile.coords_y if profile.coords_y is not None else 0.0)
        self.floor_level = int(profile.floor_level or 1)

        # Fixed existing obligations (IN_PROGRESS and non-reassigned ASSIGNED WOs)
        self.committed_tasks: List[GATask] = []
        seen_committed = set()
        now_ref = current_time or timezone.now()

        for c_wo in (committed_wos or []):
            cid = str(c_wo.id)
            if cid in seen_committed:
                continue
            seen_committed.add(cid)
            ct = GATask(c_wo, catalog=catalog, allow_reassign=False)
            ct.is_fixed = True
            if c_wo.status == 'IN_PROGRESS' and c_wo.actual_start_time:
                hold_sec = int(getattr(c_wo, 'hold_accumulated_seconds', 0) or 0)
                el_sec = max(0.0, (now_ref - c_wo.actual_start_time).total_seconds() - hold_sec)
                ct.remaining_minutes = max(10, ct.estimated_duration_minutes - int(el_sec // 60))
            self.committed_tasks.append(ct)

        # Sort committed tasks: IN_PROGRESS first, then earliest due_date
        self.committed_tasks.sort(
            key=lambda t: (
                0 if t.status == 'IN_PROGRESS' else 1,
                t.due_date.timestamp() if t.due_date else float('inf')
            )
        )
        self.committed_minutes = sum(
            t.remaining_minutes if t.status == 'IN_PROGRESS' else t.estimated_duration_minutes
            for t in self.committed_tasks
        )

        # On-hold risk obligations (kept separate from active slot clock so warning is surfaced)
        self.on_hold_tasks: List[GATask] = [
            GATask(h_wo, catalog=catalog, allow_reassign=False)
            for h_wo in (on_hold_wos or [])
        ]

        # In-progress dynamic anchoring (legacy single-WO field + multi-WO compatibility)
        self.in_progress_remaining_minutes = 0
        self.active_machine_coords = None
        primary_active = active_wo
        if primary_active is None and self.committed_tasks:
            in_prog_committed = [t for t in (committed_wos or []) if getattr(t, 'status', '') == 'IN_PROGRESS']
            if in_prog_committed:
                primary_active = in_prog_committed[0]

        if primary_active:
            dur = int(getattr(primary_active, 'estimated_duration_minutes', 60) or 60)
            elapsed = 0
            if getattr(primary_active, 'actual_start_time', None):
                hold_sec = int(getattr(primary_active, 'hold_accumulated_seconds', 0) or 0)
                elapsed = max(0, int(((now_ref - primary_active.actual_start_time).total_seconds() - hold_sec) / 60.0))
            self.in_progress_remaining_minutes = max(10, dur - elapsed)
            # Include sum of any additional IN_PROGRESS committed tasks if not double counted
            extra_in_prog = sum(
                t.remaining_minutes for t in self.committed_tasks
                if t.status == 'IN_PROGRESS' and t.id != str(getattr(primary_active, 'id', ''))
            )
            self.in_progress_remaining_minutes += extra_in_prog
            # Anchor current technician location to active work order equipment
            if getattr(primary_active, 'coords_x', None) is not None:
                self.coords_x = float(primary_active.coords_x)
                self.coords_y = float(primary_active.coords_y or 0.0)
                self.floor_level = int(getattr(primary_active, 'floor_level', 1) or 1)
                self.zone_id = getattr(primary_active, 'zone_id', None) or self.zone_id
                self.active_machine_coords = (self.coords_x, self.coords_y, self.floor_level, self.zone_id)

        # Check if Roving / Plant-wide technician
        from algorithms.hungarian.cost_matrix import normalize_text_token
        tz_tok = normalize_text_token(self.zone_id)
        self.is_roving = (
            tz_tok in GENERAL_ZONE_TOKENS or
            any(g in tz_tok for g in {'TOAN_NHA_MAY', 'TOAN_CONG_TY', 'CO_DONG', 'ROVING'})
        )

        # Floorplan ID (also cover duty zones across shift_windows)
        self.floorplan_id = ""
        self.shift_floorplan_ids: Dict[str, str] = {}
        if catalog:
            zone_to_fp = catalog.get('zone_to_floorplan', {})
            if self.zone_id:
                self.floorplan_id = zone_to_fp.get(tz_tok, "")
            for win in self.shift_windows:
                wtok = normalize_text_token(win.duty_zone_id)
                if wtok and wtok in zone_to_fp:
                    self.shift_floorplan_ids[win.local_date_str] = zone_to_fp[wtok]
                    if not self.floorplan_id:
                        self.floorplan_id = zone_to_fp[wtok]

        self.monthly_accumulated_hours = float(profile.monthly_accumulated_hours or Decimal("0.0"))


class GAIndividual:
    """Represents a candidate assignment solution across all M work orders."""
    # Khởi tạo GAIndividual từ genes.
    def __init__(self, genes: List[int]):
        self.genes = list(genes)  # Array of length M, values in [0, N] (N = Virtual Tech)
        self.fitness = 0.0
        self.skill_score = 0.0
        self.workload_score = 0.0
        self.travel_score = 0.0
        self.penalties = {
            'overload': 0.0,
            'late': 0.0,
            'backlog': 0.0,
            'frag': 0.0,
            'floorplan': 0.0
        }
        self.schedules = {}     # tech_idx -> dict of timeline & ordered tasks
        self.backlog_tasks = [] # list of task indices assigned to Virtual Tech N

    # Sao chép phương án để thử thay đổi mà vẫn giữ bản gốc.
    def clone(self) -> 'GAIndividual':
        ind = GAIndividual(self.genes)
        ind.fitness = self.fitness
        ind.skill_score = self.skill_score
        ind.workload_score = self.workload_score
        ind.travel_score = self.travel_score
        ind.penalties = dict(self.penalties)
        ind.schedules = self.schedules
        ind.backlog_tasks = list(self.backlog_tasks)
        return ind
