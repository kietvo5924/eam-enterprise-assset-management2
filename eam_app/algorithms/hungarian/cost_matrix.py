# [Phân công Hungarian] Chấm điểm từng cặp kỹ thuật viên và vị trí cần giao.
import re
import unicodedata
import math
from datetime import datetime, timedelta
from typing import Dict, Any, Tuple, List, Optional
from django.utils import timezone
from .constants import (
    BIG_M, PRIORITY_MULTIPLIERS,
    NORM_WEIGHT_DISTANCE, NORM_WEIGHT_SKILL, NORM_WEIGHT_WORKLOAD,
    WORKLOAD_HOURS_WEIGHT, WORKLOAD_COUNT_WEIGHT, WORKLOAD_SLA_PRESSURE_BONUS,
    DEFAULT_WO_DURATION_HOURS, IN_PROGRESS_WAIT_PENALTY_PER_HOUR,
    PENALTY_ZONE_SAME, PENALTY_ZONE_DIFF, PENALTY_ZONE_CONTROLLED, CONTROLLED_ZONES,
    PENALTY_SHIFT_HANDOVER, SHIFT_OVERTIME_LIMIT_HOURS, PENALTY_DISRUPTION,
    MAX_DISTANCE_SCORE, FLOOR_PENALTY_METERS, METERS_TO_SCORE_FACTOR
)

# Common/General plant-wide pool keywords (incur 0 zone transition penalty)
GENERAL_ZONE_TOKENS = {
    'CHUNG', 'ALL', 'ANY', 'DEFAULT', 'TOAN_NHA_MAY', 'TOAN_CONG_TY',
    'CO_DONG', 'COMMON', 'PLANT_WIDE', 'GENERAL', 'NONE', ''
}

# Controlled/Cleanroom zone keywords requiring special gowning/decontamination (+40)
CONTROLLED_ZONE_KEYWORDS = {
    'CLEANROOM', 'PHONG_SACH', 'VO_TRUNG', 'CACH_LY', 'ISOLATION', 'BIO_SAFETY',
    'NGUY_HIEM', 'STERILE', 'PAINT_SHOP'
}


# Bỏ dấu tiếng Việt trước khi so khớp tên.
def strip_vietnamese_accents(text: str) -> str:
    """Strips Vietnamese accents/diacritics to ensure resilient cross-matching."""
    if not text:
        return ""
    text = text.replace('đ', 'd').replace('Đ', 'D')
    nfkd = unicodedata.normalize('NFKD', text)
    return ''.join(c for c in nfkd if not unicodedata.combining(c))


# Chuẩn hóa chuỗi dùng làm khóa đối chiếu.
def normalize_text_token(val: Any) -> str:
    """
    Normalize string token for resilient matching across case, spaces, and diacritics.
    Handles Vietnamese accents, hyphens, and whitespace consistently.
    """
    if val is None:
        return ""
    text = str(val).strip().upper()
    text = strip_vietnamese_accents(text)
    text = re.sub(r'[^A-Z0-9]+', '_', text)
    return text.strip('_')


# Quy đổi quãng đường thành điểm chi phí.
def calculate_distance_score(tech_x: float, tech_y: float, tech_floor: int,
                             wo_x: float, wo_y: float, wo_floor: int) -> float:
    """
    D_ij: Multi-floor Manhattan Distance normalized to [0, 100].
    D_ij = min(100.0, 0.1 * (|dx| + |dy| + 50 * |dz|))
    If either party has unconfigured/null coordinates, returns 0.0 (non-spatial layout).
    """
    if tech_x is None or tech_y is None or wo_x is None or wo_y is None:
        return 0.0

    # Non-coordinate fallback: If either side has unconfigured (0, 0) coordinates,
    # distance defaults to 0.0 so matching relies entirely on Zone (Pen_zone)
    if (float(tech_x or 0.0) == 0.0 and float(tech_y or 0.0) == 0.0) or \
       (float(wo_x or 0.0) == 0.0 and float(wo_y or 0.0) == 0.0):
        return 0.0

    dx = abs(float(tech_x) - float(wo_x))
    dy = abs(float(tech_y) - float(wo_y))
    dz = abs(int(tech_floor or 1) - int(wo_floor or 1))

    raw_dist = dx + dy + (FLOOR_PENALTY_METERS * dz)
    score = METERS_TO_SCORE_FACTOR * raw_dist
    return round(min(MAX_DISTANCE_SCORE, score), 2)


# Chấm mức phù hợp về tay nghề.
def calculate_skill_score(tech_level: int, req_level: int) -> float:
    """
    S_ij: Skill gap score.
    Delta = Level_tech - Level_req
    Delta < 0 (under-qualified): 20 * |Delta|
    Delta > 0 (over-qualified): 5 * Delta
    Delta == 0: 0
    """
    t_lvl = int(tech_level or 1)
    r_lvl = int(req_level or 1)
    delta = t_lvl - r_lvl

    if delta < 0:
        return float(20 * abs(delta))
    elif delta > 0:
        return float(5 * delta)
    return 0.0


# Tính điểm phạt theo khu vực phụ trách.
def calculate_zone_penalty(tech_zone: str, wo_zone: str) -> float:
    """
    Pen_zone: Zone transition penalty.
    - Same zone: 0.0
    - General/plant-wide zones (CHUNG, TOÀN NHÀ MÁY, CƠ ĐỘNG): 0.0
    - Controlled/cleanroom zones: 40.0
    - Different standard zones: 15.0
    Resilient to case, spaces, and Vietnamese diacritics.
    """
    tz = normalize_text_token(tech_zone)
    wz = normalize_text_token(wo_zone)

    # Both empty or exact normalized match
    if not tz or not wz or tz == wz:
        return PENALTY_ZONE_SAME

    # General plant-wide pool (roving tech or plant-wide ticket)
    if tz in GENERAL_ZONE_TOKENS or wz in GENERAL_ZONE_TOKENS:
        return PENALTY_ZONE_SAME

    if any(g in tz for g in {'TOAN_NHA_MAY', 'TOAN_CONG_TY', 'CO_DONG'}) or \
       any(g in wz for g in {'TOAN_NHA_MAY', 'TOAN_CONG_TY', 'CO_DONG'}):
        return PENALTY_ZONE_SAME

    # Controlled/Cleanroom zone check
    if tz in CONTROLLED_ZONES or wz in CONTROLLED_ZONES or \
       any(k in tz for k in CONTROLLED_ZONE_KEYWORDS) or \
       any(k in wz for k in CONTROLLED_ZONE_KEYWORDS):
        return PENALTY_ZONE_CONTROLLED

    return PENALTY_ZONE_DIFF


# Tính điểm phạt khi thời gian làm việc không phù hợp.
def calculate_shift_penalty(shift_end_time, duration_hours: float, current_time=None) -> Tuple[float, bool]:
    """
    Pen_shift: Shift handover clash penalty.
    Returns: (penalty_score, is_hard_violation)
    If shift_end_time <= current_time -> shift already ended -> is_hard_violation = True (Big-M)
    If duration > remaining_shift + 2.0h -> is_hard_violation = True (Big-M)
    If duration > remaining_shift -> penalty = 40.0
    Else -> penalty = 0.0
    """
    if not shift_end_time:
        return 0.0, False

    now = current_time or timezone.now()
    rem_seconds = (shift_end_time - now).total_seconds()
    if rem_seconds <= 0:
        return BIG_M, True
    rem_hours = rem_seconds / 3600.0

    dur = float(duration_hours or 0.0)

    if dur > rem_hours + SHIFT_OVERTIME_LIMIT_HOURS:
        return BIG_M, True

    if dur > rem_hours:
        return PENALTY_SHIFT_HANDOVER, False

    return 0.0, False


# Đọc thuộc tính phiếu từ dữ liệu đầu vào.
def _get_wo_attr(wo_item: Any, key: str, default=None):
    if isinstance(wo_item, dict):
        return wo_item.get(key, default)
    return getattr(wo_item, key, default)


# Xác định số giờ cần để hoàn thành phiếu.
def _resolve_wo_duration_hours(wo_obj: Any) -> float:
    """Returns duration in hours, defaulting to DEFAULT_WO_DURATION_HOURS if unset/zero on a WorkOrder."""
    raw_mins = _get_wo_attr(wo_obj, 'estimated_duration_minutes', None)
    if raw_mins is None and hasattr(wo_obj, 'work_order') and wo_obj.work_order is not None:
        raw_mins = getattr(wo_obj.work_order, 'estimated_duration_minutes', None)
    if raw_mins is not None and float(raw_mins) > 0:
        return round(float(raw_mins) / 60.0, 2)
    est_h = _get_wo_attr(wo_obj, 'estimated_duration_hours', None)
    if est_h is not None and float(est_h) > 0:
        return float(est_h)
    return DEFAULT_WO_DURATION_HOURS


# Tổng hợp khối lượng việc hiện có của kỹ thuật viên.
def compute_technician_workload_profile(active_wos: List[Any], current_time=None) -> Dict[str, Any]:
    """
    Computes rich remaining-duration, deadline, and SLA-risk profile for a technician's
    existing IN_PROGRESS, ASSIGNED, and ON_HOLD obligations.
    """
    now = current_time or timezone.now()
    priority_rank = {'URGENT': 0, 'HIGH': 1, 'MEDIUM': 2, 'LOW': 3}

    in_progress_items = []
    assigned_items = []
    on_hold_items = []

    for w in (active_wos or []):
        status_val = _get_wo_attr(w, 'status', '')
        wo_id = str(_get_wo_attr(w, 'id', ''))
        wo_code = _get_wo_attr(w, 'source_reference', None) or _get_wo_attr(w, 'code', None) or (f"WO-{wo_id[:8].upper()}" if wo_id else "WO")
        wo_title = _get_wo_attr(w, 'title', '') or wo_code
        deadline = _get_wo_attr(w, 'deadline', None) or _get_wo_attr(w, 'due_date', None)
        priority = _get_wo_attr(w, 'priority', 'MEDIUM') or 'MEDIUM'
        est_mins_raw = _get_wo_attr(w, 'estimated_duration_minutes', None)
        est_mins = float(est_mins_raw) if est_mins_raw and float(est_mins_raw) > 0 else (DEFAULT_WO_DURATION_HOURS * 60.0)

        if status_val == 'IN_PROGRESS':
            actual_start = _get_wo_attr(w, 'actual_start_time', None)
            hold_acc_sec = float(_get_wo_attr(w, 'hold_accumulated_seconds', 0) or 0)
            elapsed_mins = 0.0
            if actual_start:
                net_sec = max(0.0, (now - actual_start).total_seconds() - hold_acc_sec)
                elapsed_mins = net_sec / 60.0
            rem_hours = round(max(0.25, (est_mins - elapsed_mins) / 60.0), 2)
            in_progress_items.append({
                'id': wo_id,
                'code': wo_code,
                'title': wo_title,
                'status': 'IN_PROGRESS',
                'priority': priority,
                'deadline': deadline,
                'remainingHours': rem_hours,
                'coords_x': _get_wo_attr(w, 'coords_x', None),
                'coords_y': _get_wo_attr(w, 'coords_y', None),
                'floor_level': _get_wo_attr(w, 'floor_level', 1),
                'zone_id': _get_wo_attr(w, 'zone_id', ''),
            })
        elif status_val == 'ASSIGNED':
            rem_hours = round(max(0.25, est_mins / 60.0), 2)
            assigned_items.append({
                'id': wo_id,
                'code': wo_code,
                'title': wo_title,
                'status': 'ASSIGNED',
                'priority': priority,
                'deadline': deadline,
                'remainingHours': rem_hours,
                'coords_x': _get_wo_attr(w, 'coords_x', None),
                'coords_y': _get_wo_attr(w, 'coords_y', None),
                'floor_level': _get_wo_attr(w, 'floor_level', 1),
                'zone_id': _get_wo_attr(w, 'zone_id', ''),
            })
        elif status_val == 'ON_HOLD':
            rem_hours = round(max(0.25, est_mins / 60.0), 2)
            on_hold_items.append({
                'id': wo_id,
                'code': wo_code,
                'title': wo_title,
                'status': 'ON_HOLD',
                'priority': priority,
                'deadline': deadline,
                'remainingHours': rem_hours,
            })

    max_dt = datetime.max.replace(tzinfo=now.tzinfo) if now.tzinfo else datetime.max
    in_progress_items.sort(key=lambda x: (x['deadline'] or max_dt, priority_rank.get(x['priority'], 9)))
    assigned_items.sort(key=lambda x: (x['deadline'] or max_dt, priority_rank.get(x['priority'], 9)))

    in_prog_hours = round(sum(x['remainingHours'] for x in in_progress_items), 2)
    assigned_hours = round(sum(x['remainingHours'] for x in assigned_items), 2)
    total_backlog_hours = round(in_prog_hours + assigned_hours, 2)

    sim_dt = now
    overdue_wos = []
    at_risk_wos = []
    tight_sla_count = 0

    for item in in_progress_items + assigned_items:
        item_finish = sim_dt + timedelta(hours=item['remainingHours'])
        sim_dt = item_finish
        dl = item['deadline']
        if isinstance(dl, datetime):
            hrs_to_dl = round((dl - now).total_seconds() / 3600.0, 2)
            if dl < now:
                overdue_wos.append({
                    'id': item['id'],
                    'code': item['code'],
                    'title': item['title'],
                    'status': item['status'],
                    'remainingHours': item['remainingHours'],
                    'hoursUntilDeadline': hrs_to_dl,
                    'deadlineIso': dl.isoformat(),
                    'reason': f"Phiếu {item['code']} ({item['status']}) đã quá hạn {abs(hrs_to_dl):.1f}h (còn {item['remainingHours']}h việc)"
                })
            elif item_finish > dl:
                at_risk_wos.append({
                    'id': item['id'],
                    'code': item['code'],
                    'title': item['title'],
                    'status': item['status'],
                    'remainingHours': item['remainingHours'],
                    'hoursUntilDeadline': hrs_to_dl,
                    'deadlineIso': dl.isoformat(),
                    'reason': f"Phiếu {item['code']} ({item['status']}) cần {item['remainingHours']}h thực hiện nhưng chỉ còn {max(0.0, hrs_to_dl):.1f}h trước hạn chót"
                })
            elif ((dl - item_finish).total_seconds() / 3600.0) < 1.5:
                tight_sla_count += 1

    active_loc = None
    if in_progress_items:
        for ip in in_progress_items:
            if ip.get('coords_x') is not None or ip.get('zone_id'):
                active_loc = {
                    'coords_x': ip.get('coords_x'),
                    'coords_y': ip.get('coords_y'),
                    'floor_level': ip.get('floor_level'),
                    'zone_id': ip.get('zone_id'),
                }
                break

    return {
        'active_count': len(in_progress_items) + len(assigned_items),
        'in_progress_count': len(in_progress_items),
        'assigned_count': len(assigned_items),
        'on_hold_count': len(on_hold_items),
        'has_in_progress': len(in_progress_items) > 0,
        'in_progress_remaining_hours': in_prog_hours,
        'assigned_remaining_hours': assigned_hours,
        'total_backlog_hours': total_backlog_hours,
        'earliest_available_time': sim_dt,
        'in_progress_end_time': now + timedelta(hours=in_prog_hours),
        'in_progress_items': in_progress_items,
        'assigned_items': assigned_items,
        'on_hold_items': on_hold_items,
        'overdue_count': len(overdue_wos),
        'overdue_wos': overdue_wos,
        'at_risk_count': len(at_risk_wos),
        'at_risk_wos': at_risk_wos,
        'tight_sla_count': tight_sla_count,
        'active_job_location': active_loc,
    }


# Thử thêm việc để kiểm tra khả năng kịp hạn.
def simulate_new_wo_sla_feasibility(
    workload_info: Dict[str, Any],
    wo_slot: Any,
    new_dur_hours: float,
    current_time=None
) -> Tuple[bool, str, Optional[datetime]]:
    """
    Uses Earliest-Deadline-First (EDF) simulation starting after any active IN_PROGRESS work
    to verify whether accepting `wo_slot` causes the new WO or any existing ASSIGNED WO to miss its deadline.
    Returns: (is_sla_violation, violation_reason, expected_new_wo_start_dt)
    """
    now = current_time or timezone.now()
    max_dt = datetime.max.replace(tzinfo=now.tzinfo) if now.tzinfo else datetime.max
    priority_rank = {'URGENT': 0, 'HIGH': 1, 'MEDIUM': 2, 'LOW': 3}

    in_prog_end = workload_info.get('in_progress_end_time') or now
    assigned_items = workload_info.get('assigned_items') or []
    new_due = getattr(wo_slot, 'due_date', None)
    new_code = getattr(wo_slot, 'display_code', 'WO mới')
    new_prio = getattr(wo_slot, 'priority', 'MEDIUM') or 'MEDIUM'

    if isinstance(new_due, datetime) and new_due < now:
        # New WO is already overdue; only a technician free immediately (or minimal delay) should handle it,
        # and anyone already busy or backlogged cannot start it immediately.
        if workload_info.get('in_progress_remaining_hours', 0.0) > 0.0 or workload_info.get('assigned_remaining_hours', 0.0) > 0.0:
            return (
                True,
                f"Phiếu mới {new_code} đã quá hạn SLA nhưng KTV đang có {workload_info.get('total_backlog_hours', 0.0):.1f}h việc tồn đọng",
                in_prog_end
            )

    queue = []
    for item in assigned_items:
        queue.append({
            'is_new': False,
            'code': item['code'],
            'dur': float(item['remainingHours']),
            'deadline': item.get('deadline'),
            'priority': item.get('priority', 'MEDIUM'),
        })
    queue.append({
        'is_new': True,
        'code': new_code,
        'dur': float(new_dur_hours),
        'deadline': new_due if isinstance(new_due, datetime) else None,
        'priority': new_prio,
    })

    # EDF guarantees minimum maximum lateness if any feasible non-preemptive order exists
    queue.sort(key=lambda x: (x['deadline'] or max_dt, priority_rank.get(x['priority'], 9), 1 if x['is_new'] else 0))

    sim_dt = in_prog_end
    expected_new_start = in_prog_end
    for entry in queue:
        start_dt = sim_dt
        finish_dt = sim_dt + timedelta(hours=entry['dur'])
        sim_dt = finish_dt
        if entry['is_new']:
            expected_new_start = start_dt

        dl = entry['deadline']
        if isinstance(dl, datetime) and finish_dt > dl:
            late_hrs = round((finish_dt - dl).total_seconds() / 3600.0, 2)
            if entry['is_new']:
                return (
                    True,
                    f"KTV đang có {workload_info.get('total_backlog_hours', 0.0):.1f}h việc tồn đọng, không kịp hoàn thành {new_code} trước hạn chót (trễ {late_hrs:.1f}h)",
                    expected_new_start
                )
            return (
                True,
                f"Giao thêm {new_code} sẽ đẩy phiếu đã giao {entry['code']} trễ hạn chót {late_hrs:.1f}h",
                expected_new_start
            )

    return False, "", expected_new_start


GENERAL_SKILL_TOKENS = {
    'GENERAL', 'NONE', 'ALL', 'ANY', 'CHUNG', 'PHO_THONG', 'TONG_HOP',
    'BAO_TRI_CHUNG', 'BAO_TRI_CO_DIEN_TONG_HOP', 'BAO_DUONG_CHUNG', 'BAO_DUONG',
    'CO_BAN', ''
}

CATEGORY_SYNONYMS = {
    'MECHANICAL': {'CO_KHI', 'MECHANICAL', 'GIA_CONG', 'CHE_TAO', 'BAO_DUONG_MAY'},
    'ELECTRICAL': {'DIEN', 'ELECTRICAL', 'DIEN_CONG_NGHIEP', 'TU_DIEN', 'HA_THE'},
    'HVAC': {'NHIET_LANH', 'HVAC', 'DIEN_LANH', 'THONG_GIO', 'LAM_LANH'},
    'HYDRAULIC': {'THUY_LUC', 'KHI_NEN', 'HYDRAULIC', 'PNEUMATIC'},
    'AUTOMATION': {'TU_DONG_HOA', 'AUTOMATION', 'PLC', 'SCADA', 'ROBOT'},
}


# Tập hợp năng lực đã khai báo trong doanh nghiệp.
def build_tenant_competency_catalog(tenant) -> Dict[str, Any]:
    """
    Precomputes tenant's master skills and certification equivalence maps
    to make Hungarian matching 100% resilient to custom enterprise naming.
    """
    catalog = {
        'skill_code_to_names': {},     # code_token -> set of (name_token, category_token)
        'skill_name_to_codes': {},     # name_token -> set of code_tokens
        'category_to_codes': {},       # category_token -> set of code_tokens
        'cert_code_to_names': {},      # code_token -> set of name_tokens
        'cert_name_to_codes': {},      # name_token -> set of code_tokens
        'user_valid_certs': {},        # user_id -> {'valid': set(), 'expired': set()}
        'zone_to_floorplan': {},       # zone_token -> floorplan_id (str)
        'floorplan_names': {},         # floorplan_id -> floorplan_name (str)
        'floorplan_ids': set(),        # set of all floorplan IDs as str
    }
    if not tenant:
        return catalog

    try:
        from users.models import WorkforceSkill, CertificationType, UserCertification
        # 1. Workforce skills
        skills = WorkforceSkill.objects.filter(tenant=tenant, is_active=True)
        for s in skills:
            c_tok = normalize_text_token(s.code)
            n_tok = normalize_text_token(s.name)
            cat_tok = normalize_text_token(s.category)

            catalog['skill_code_to_names'].setdefault(c_tok, set()).update([n_tok, cat_tok])
            catalog['skill_name_to_codes'].setdefault(n_tok, set()).add(c_tok)
            if cat_tok:
                catalog['category_to_codes'].setdefault(cat_tok, set()).add(c_tok)

        # 2. Certification types
        certs = CertificationType.objects.filter(tenant=tenant, is_active=True)
        for c in certs:
            c_tok = normalize_text_token(c.code)
            n_tok = normalize_text_token(c.name)
            catalog['cert_code_to_names'].setdefault(c_tok, set()).add(n_tok)
            catalog['cert_name_to_codes'].setdefault(n_tok, set()).add(c_tok)

        # 3. User certifications
        user_certs = UserCertification.objects.filter(tenant=tenant).select_related('certification_type')
        for uc in user_certs:
            uid = str(uc.user_id)
            c_tok = normalize_text_token(uc.certification_type.code)
            n_tok = normalize_text_token(uc.certification_type.name)
            if uid not in catalog['user_valid_certs']:
                catalog['user_valid_certs'][uid] = {'valid': set(), 'expired': set()}

            if uc.is_valid:
                catalog['user_valid_certs'][uid]['valid'].update([c_tok, n_tok])
            else:
                catalog['user_valid_certs'][uid]['expired'].update([c_tok, n_tok])

        # 4. Spatial Floorplans & Zones mapping (Multi-Facility ISA-95 Separation)
        from assets.models import Location
        locations = Location.objects.filter(tenant=tenant, is_active=True)
        for loc in locations:
            c_tok = normalize_text_token(loc.code)
            n_tok = normalize_text_token(loc.name)
            lid_tok = str(loc.id)
            if loc.zone_type == 'FLOORPLAN':
                catalog['floorplan_ids'].add(str(loc.id))
                catalog['floorplan_names'][str(loc.id)] = loc.name
                if c_tok:
                    catalog['zone_to_floorplan'][c_tok] = str(loc.id)
                if n_tok:
                    catalog['zone_to_floorplan'][n_tok] = str(loc.id)
                catalog['zone_to_floorplan'][lid_tok] = str(loc.id)
            elif loc.parent_id:
                pid = str(loc.parent_id)
                if c_tok:
                    catalog['zone_to_floorplan'][c_tok] = pid
                if n_tok:
                    catalog['zone_to_floorplan'][n_tok] = pid
                catalog['zone_to_floorplan'][lid_tok] = pid
    except Exception:
        pass

    return catalog


# Đối chiếu kỹ năng với yêu cầu công việc.
def is_skill_satisfied(required_skill: str, tech_skills_list: list, catalog: Dict[str, Any] = None) -> bool:
    """
    Evaluates whether a technician's skills satisfy the required work order skill.
    Hỗ trợ
    - Default 'GENERAL' / common maintenance (all techs qualify)
    - Code <-> Name bidirectional matching from tenant Master Data
    - Category & domain synonym matching (e.g. AUTOMATION <-> TỰ ĐỘNG HÓA)
    - Case-insensitive and trimmed token comparison
    """
    if not required_skill:
        return True

    req_tok = normalize_text_token(required_skill)
    if req_tok in GENERAL_SKILL_TOKENS:
        return True

    tech_tokens = set()
    for s in (tech_skills_list or []):
        st = normalize_text_token(s)
        if not st:
            continue
        tech_tokens.add(st)
        if catalog:
            names_and_cats = catalog.get('skill_code_to_names', {}).get(st)
            if names_and_cats:
                tech_tokens.update(names_and_cats)
            codes = catalog.get('skill_name_to_codes', {}).get(st)
            if codes:
                tech_tokens.update(codes)

    # 1. Direct or expanded match
    if req_tok in tech_tokens:
        return True

    # 2. Check if req_tok is a name mapped to a code the technician has
    if catalog:
        mapped_codes = catalog.get('skill_name_to_codes', {}).get(req_tok)
        if mapped_codes and any(c in tech_tokens for c in mapped_codes):
            return True

        cat_codes = catalog.get('category_to_codes', {}).get(req_tok)
        if cat_codes and any(c in tech_tokens for c in cat_codes):
            return True

    # 3. Check domain category synonyms
    for cat_key, synonyms in CATEGORY_SYNONYMS.items():
        if req_tok == cat_key or req_tok in synonyms:
            if any(t in synonyms or t == cat_key for t in tech_tokens):
                return True

    return False


# Kiểm tra chứng chỉ mà công việc yêu cầu.
def is_certification_satisfied(required_cert: str, tech_certs_list: list, tech_user=None, catalog: Dict[str, Any] = None) -> bool:
    """
    Evaluates whether a technician has the required safety certification.
    Hỗ trợ
    - Code <-> Name equivalence
    - Structured UserCertification check with expiration tracking
    - Case-insensitive comparison
    """
    if not required_cert:
        return True

    req_tok = normalize_text_token(required_cert)
    if not req_tok or req_tok in {'NONE', 'CHUNG', 'KHONG'}:
        return True

    valid_tokens = set(normalize_text_token(c) for c in (tech_certs_list or []))

    if catalog and tech_user:
        uid = str(getattr(tech_user, 'id', tech_user))
        user_cert_data = catalog.get('user_valid_certs', {}).get(uid)
        if user_cert_data:
            valid_tokens.update(user_cert_data.get('valid', set()))
            valid_tokens.difference_update(user_cert_data.get('expired', set()))
    elif tech_user:
        try:
            from users.models import UserCertification
            ucs = UserCertification.objects.filter(user=tech_user).select_related('certification_type')
            for uc in ucs:
                c_tok = normalize_text_token(uc.certification_type.code)
                n_tok = normalize_text_token(uc.certification_type.name)
                if uc.is_valid:
                    valid_tokens.update([c_tok, n_tok])
                else:
                    valid_tokens.difference_update([c_tok, n_tok])
        except Exception:
            pass

    if catalog:
        expanded = set(valid_tokens)
        for vt in valid_tokens:
            names = catalog.get('cert_code_to_names', {}).get(vt)
            if names:
                expanded.update(names)
            codes = catalog.get('cert_name_to_codes', {}).get(vt)
            if codes:
                expanded.update(codes)
        valid_tokens = expanded

    if req_tok in valid_tokens:
        return True

    if catalog:
        mapped_codes = catalog.get('cert_name_to_codes', {}).get(req_tok)
        if mapped_codes and any(c in valid_tokens for c in mapped_codes):
            return True

    return False


# Kiểm tra giới hạn bắt buộc về mặt bằng.
def check_floorplan_hard_constraint(tech, wo, catalog: Dict[str, Any] = None) -> Tuple[bool, str]:
    """
    Evaluates whether technician and work order are in conflicting Floorplans.
    If both belong to identified but different Floorplans, returns (True, violation_reason).
    Exemptions:
    - Technician zone is in GENERAL_ZONE_TOKENS (plant-wide / roving)
    - WO zone is empty or in GENERAL_ZONE_TOKENS
    - Either party has no assigned floorplan
    """
    if not catalog:
        return False, ""

    tech_zone_tok = normalize_text_token(getattr(tech, 'zone_id', ''))
    wo_zone_tok = normalize_text_token(getattr(wo, 'zone_id', ''))

    if not tech_zone_tok or not wo_zone_tok:
        return False, ""
    if tech_zone_tok in GENERAL_ZONE_TOKENS or wo_zone_tok in GENERAL_ZONE_TOKENS:
        return False, ""
    if any(g in tech_zone_tok for g in {'TOAN_NHA_MAY', 'TOAN_CONG_TY', 'CO_DONG', 'ROVING', 'ALL', 'CHUNG'}):
        return False, ""
    if any(g in wo_zone_tok for g in {'TOAN_NHA_MAY', 'TOAN_CONG_TY', 'CO_DONG', 'ROVING', 'ALL', 'CHUNG'}):
        return False, ""

    zone_to_fp = catalog.get('zone_to_floorplan', {})
    fp_names = catalog.get('floorplan_names', {})

    tech_fp = zone_to_fp.get(tech_zone_tok)
    wo_fp = zone_to_fp.get(wo_zone_tok)

    if not wo_fp:
        raw_wo = getattr(wo, 'work_order', None)
        if raw_wo:
            asset = getattr(raw_wo, 'asset', None)
            if asset and getattr(asset, 'location', None) and asset.location.parent_id:
                wo_fp = str(asset.location.parent_id)

    if tech_fp and wo_fp and tech_fp != wo_fp:
        tech_name = fp_names.get(tech_fp, getattr(tech, 'zone_id', 'Mặt bằng hiện tại'))
        wo_name = fp_names.get(wo_fp, getattr(wo, 'zone_id', 'Mặt bằng phiếu'))
        return True, f"Khác mặt bằng cơ sở ({tech_name} ≠ {wo_name})"

    return False, ""


# Tách điều kiện loại trừ khỏi các tiêu chí có thể bù trừ bằng điểm.
# TRA CỨU | Phân công Hungarian. Tính chi phí ghép một kỹ thuật viên với một công việc.
def evaluate_pair_cost(tech_profile, wo_slot, active_workload: int = 0,
                       has_in_progress: bool = False, current_time=None,
                       catalog: Dict[str, Any] = None,
                       workload_info: Optional[Dict[str, Any]] = None,
                       shift_status_info: Optional[Dict[str, Any]] = None) -> Tuple[float, Dict[str, Any], str]:
    """
    Evaluates total composite cost C_ij between a technician profile and a work order slot.
    Checks hard safety, competency, shift-schedule, backlog-overload, and SLA-deadline guardrails.
    Returns: (final_cost, breakdown_dict, explanation_text)
    """
    now = current_time or timezone.now()
    tech = tech_profile
    wo = wo_slot

    if catalog is None and getattr(tech, 'tenant', None):
        catalog = build_tenant_competency_catalog(tech.tenant)

    new_dur_hours = _resolve_wo_duration_hours(wo)

    # Extract rich workload metadata (if passed) or synthesize compatible fallback
    if workload_info is not None:
        wl_count = int(workload_info.get('active_count', 0))
        in_prog_count = int(workload_info.get('in_progress_count', 0))
        assigned_count = int(workload_info.get('assigned_count', 0))
        on_hold_count = int(workload_info.get('on_hold_count', 0))
        in_prog_hours = float(workload_info.get('in_progress_remaining_hours', 0.0))
        assigned_hours = float(workload_info.get('assigned_remaining_hours', 0.0))
        total_backlog_hours = float(workload_info.get('total_backlog_hours', 0.0))
        overdue_wos = workload_info.get('overdue_wos') or []
        at_risk_wos = workload_info.get('at_risk_wos') or []
        tight_sla_count = int(workload_info.get('tight_sla_count', 0))
        effective_has_in_prog = bool(workload_info.get('has_in_progress', has_in_progress))
    else:
        wl_count = int(max(0, active_workload or 0))
        in_prog_count = 1 if has_in_progress else 0
        assigned_count = max(0, wl_count - in_prog_count)
        on_hold_count = 0
        in_prog_hours = 0.0
        assigned_hours = 0.0
        total_backlog_hours = 0.0
        overdue_wos = []
        at_risk_wos = []
        tight_sla_count = 0
        effective_has_in_prog = bool(has_in_progress)

    committed_total_hours = round(total_backlog_hours + new_dur_hours, 2)

    rem_shift_hours = None
    if getattr(tech, 'shift_end_time', None):
        rem_shift_hours = round((tech.shift_end_time - now).total_seconds() / 3600.0, 2)

    # 1. HARD CONSTRAINT CHECKS (Big-M Guardrails)
    reasons_hard = []

    # 1.0 Shift Schedule Status Hard Check (OFF / LEAVE / ENDED / NOT_STARTED / NO_SCHEDULE)
    s_status = (shift_status_info or {}).get('status')
    if s_status in ('OFF', 'LEAVE'):
        reasons_hard.append(f"KTV đang có lịch nghỉ ({s_status}) trong ngày")
    elif s_status == 'ENDED':
        end_lbl = (shift_status_info or {}).get('end_label', '')
        reasons_hard.append(f"Ca trực hôm nay đã kết thúc{f' lúc {end_lbl}' if end_lbl else ''}")
    elif s_status == 'NOT_STARTED':
        window_lbl = (shift_status_info or {}).get('window_label', '')
        reasons_hard.append(f"Chưa đến giờ vào ca trực{f' ({window_lbl})' if window_lbl else ''}")
    elif s_status == 'NO_SCHEDULE':
        reasons_hard.append("KTV không có lịch trực ON_DUTY tại thời điểm hiện tại")

    # 1.1 Required Skill check (Rule 8 - Flexible & Tenant-Aware)
    if wo.required_skill and not is_skill_satisfied(wo.required_skill, tech.skills, catalog=catalog):
        reasons_hard.append(f"Thiếu chuyên môn '{wo.required_skill}'")

    # 1.2 Safety Certification check (Rule 8 - Flexible & Tenant-Aware)
    if wo.required_certification and not is_certification_satisfied(
        wo.required_certification, tech.certifications, tech_user=getattr(tech, 'user', None), catalog=catalog
    ):
        reasons_hard.append(f"Thiếu chứng chỉ an toàn '{wo.required_certification}'")

    # 1.2b Crew Role Minimum Skill Level Hard Check (aligned with apply() validation)
    slot_role = getattr(wo, 'slot_role', 'SOLO')
    tech_lvl = int(getattr(tech, 'skill_level', 1) or 1)
    wo_min_lvl = int(getattr(wo, 'min_skill_level', 1) or 1)
    if slot_role == 'LEAD' and tech_lvl < max(4, wo_min_lvl):
        reasons_hard.append(f"Bậc thợ {tech_lvl} chưa đạt chuẩn Trưởng nhóm (cần bậc {max(4, wo_min_lvl)})")
    elif slot_role == 'ASSIST' and tech_lvl < max(2, wo_min_lvl - 1):
        reasons_hard.append(f"Bậc thợ {tech_lvl} chưa đạt chuẩn Trợ tá (cần bậc {max(2, wo_min_lvl - 1)})")

    # 1.3 Existing Overdue or SLA-Breaching Obligations Hard Check
    if overdue_wos:
        reasons_hard.append(overdue_wos[0]['reason'])
    elif at_risk_wos:
        reasons_hard.append(at_risk_wos[0]['reason'])

    # 1.4 New WO + Existing ASSIGNED/IN_PROGRESS Deadline Feasibility Check (EDF simulation)
    expected_new_start = now
    if workload_info is not None:
        sla_conflict, sla_reason, expected_new_start = simulate_new_wo_sla_feasibility(
            workload_info, wo, new_dur_hours, current_time=now
        )
        if sla_conflict:
            reasons_hard.append(sla_reason)
    else:
        # Even without detailed workload_info, verify new WO itself isn't impossible within its own deadline
        due_dt = getattr(wo, 'due_date', None)
        if isinstance(due_dt, datetime) and (now + timedelta(hours=new_dur_hours)) > due_dt and due_dt > now:
            # Note: only flag if tech cannot possibly complete within deadline even starting immediately
            pass

    # 1.5 Shift Overtime Hard Limit check INCLUDING existing backlog (Rule 3)
    shift_pen, is_shift_hard = calculate_shift_penalty(
        tech.shift_end_time,
        committed_total_hours,
        current_time=now
    )
    if is_shift_hard:
        if rem_shift_hours is not None and rem_shift_hours <= 0:
            if s_status != 'ENDED':
                reasons_hard.append("Ca trực của KTV đã hết giờ")
        elif total_backlog_hours > 0:
            reasons_hard.append(
                f"Tổng tải tồn đọng ({total_backlog_hours:.1f}h) + phiếu mới ({new_dur_hours:.1f}h) = {committed_total_hours:.1f}h "
                f"vượt quá thời gian ca còn lại ({max(0.0, rem_shift_hours or 0.0):.1f}h + {SHIFT_OVERTIME_LIMIT_HOURS:.0f}h tăng ca)"
            )
        else:
            reasons_hard.append(f"Thời gian việc {new_dur_hours}h vượt quá ca trực hơn {SHIFT_OVERTIME_LIMIT_HOURS:.0f}h tăng ca")

    # 1.6 Multi-Floorplan Hard Constraint (ISA-95 Multi-Facility Separation)
    is_fp_hard, fp_reason = check_floorplan_hard_constraint(tech, wo, catalog=catalog)
    if is_fp_hard:
        reasons_hard.append(fp_reason)

    if reasons_hard:
        breakdown = {
            "distanceScore": 0.0,
            "skillScore": 0.0,
            "workloadScore": 0.0,
            "priorityMultiplier": PRIORITY_MULTIPLIERS.get(wo.priority, 1.0),
            "zonePenalty": 0.0,
            "shiftPenalty": BIG_M,
            "disruptionPenalty": 0.0,
            "isHardViolation": True,
            "violationReason": "; ".join(reasons_hard),
            "activeWorkloadCount": wl_count,
            "inProgressCount": in_prog_count,
            "assignedCount": assigned_count,
            "onHoldCount": on_hold_count,
            "backlogHours": total_backlog_hours,
            "newTaskHours": new_dur_hours,
            "committedTotalHours": committed_total_hours,
            "remainingShiftHours": rem_shift_hours,
            "overdueCount": len(overdue_wos),
            "atRiskCount": len(at_risk_wos),
            "tightSlaCount": tight_sla_count,
            "earliestStartIso": expected_new_start.isoformat() if expected_new_start else None,
            "shiftStatus": s_status or "ACTIVE",
            "distance_cost": 0.0,
            "skill_cost": 0.0,
            "workload_cost": 0.0,
            "priority_multiplier": PRIORITY_MULTIPLIERS.get(wo.priority, 1.0),
            "zone_penalty": 0.0,
            "shift_penalty": BIG_M,
            "disruption_penalty": 0.0,
        }
        explanation = f"VI PHẠM RÀNG BUỘC CỨNG Big-M: {'; '.join(reasons_hard)}."
        return BIG_M, breakdown, explanation

    # 2. SOFT COMPONENT SCORES
    dist_score = calculate_distance_score(
        tech.coords_x, tech.coords_y, tech.floor_level,
        wo.coords_x, wo.coords_y, wo.floor_level
    )
    skill_score = calculate_skill_score(tech.skill_level, wo.min_skill_level)

    if workload_info is not None:
        workload_score = round(
            (WORKLOAD_HOURS_WEIGHT * total_backlog_hours) +
            (WORKLOAD_COUNT_WEIGHT * wl_count) +
            (WORKLOAD_SLA_PRESSURE_BONUS * tight_sla_count),
            2
        )
    else:
        workload_score = float(25.0 * max(0, active_workload))

    zone_pen = calculate_zone_penalty(tech.zone_id, wo.zone_id)
    disrupt_pen = (PENALTY_DISRUPTION + round(IN_PROGRESS_WAIT_PENALTY_PER_HOUR * in_prog_hours, 2)) if effective_has_in_prog else 0.0

    multiplier = PRIORITY_MULTIPLIERS.get(wo.priority, 1.0)

    # Core Formula (Spec 4.1):
    # C_base = Priority_Multiplier * (w_d * D_ij + w_s * S_ij) + w_w * W_i + Pen_zone + Pen_shift + Pen_disrupt
    weighted_dist_skill = (NORM_WEIGHT_DISTANCE * dist_score) + (NORM_WEIGHT_SKILL * skill_score)
    amplified_dist_skill = multiplier * weighted_dist_skill
    weighted_workload = NORM_WEIGHT_WORKLOAD * workload_score

    total_cost = round(
        amplified_dist_skill + weighted_workload + zone_pen + shift_pen + disrupt_pen,
        2
    )

    breakdown = {
        "distanceScore": dist_score,
        "skillScore": skill_score,
        "workloadScore": workload_score,
        "priorityMultiplier": multiplier,
        "zonePenalty": zone_pen,
        "shiftPenalty": shift_pen,
        "disruptionPenalty": disrupt_pen,
        "isHardViolation": False,
        "violationReason": "",
        "activeWorkloadCount": wl_count,
        "inProgressCount": in_prog_count,
        "assignedCount": assigned_count,
        "onHoldCount": on_hold_count,
        "backlogHours": total_backlog_hours,
        "newTaskHours": new_dur_hours,
        "committedTotalHours": committed_total_hours,
        "remainingShiftHours": rem_shift_hours,
        "overdueCount": len(overdue_wos),
        "atRiskCount": len(at_risk_wos),
        "tightSlaCount": tight_sla_count,
        "earliestStartIso": expected_new_start.isoformat() if expected_new_start else None,
        "shiftStatus": s_status or "ACTIVE",
        "distance_cost": dist_score,
        "skill_cost": skill_score,
        "workload_cost": workload_score,
        "priority_multiplier": multiplier,
        "zone_penalty": zone_pen,
        "shift_penalty": shift_pen,
        "disruption_penalty": disrupt_pen,
    }

    # Generate Explainable Narrative for UI Tooltip
    narrative_parts = []
    if multiplier > 1.0:
        narrative_parts.append(f"Việc {wo.priority} (hệ số x{multiplier})")
    narrative_parts.append(f"Khoảng cách {dist_score}đ")

    delta_lvl = (tech.skill_level or 1) - (wo.min_skill_level or 1)
    if delta_lvl == 0:
        narrative_parts.append(f"đúng bậc thợ - Bậc {tech.skill_level}")
    elif delta_lvl > 0:
        narrative_parts.append(f"thừa {delta_lvl} bậc thợ")
    else:
        narrative_parts.append(f"thiếu {abs(delta_lvl)} bậc thợ")

    if zone_pen == 0.0:
        narrative_parts.append("cùng khu vực")
    elif zone_pen >= PENALTY_ZONE_CONTROLLED:
        narrative_parts.append("phạt qua phòng sạch: +40đ")
    else:
        narrative_parts.append("khác phân xưởng: +15đ")

    if wl_count > 0:
        narrative_parts.append(f"tải tồn đọng {wl_count} phiếu ({total_backlog_hours:.1f}h)")
    else:
        narrative_parts.append("không có việc tồn đọng")

    if shift_pen > 0:
        narrative_parts.append("phạt gần hết ca: +40đ")
    else:
        narrative_parts.append("đủ thời gian ca trực")

    due_date = getattr(wo, 'due_date', None)
    if isinstance(due_date, datetime):
        diff_hours = (due_date - now).total_seconds() / 3600.0
        if diff_hours <= 0:
            narrative_parts.append("Đã quá hạn SLA")
        elif diff_hours <= 2.0:
            narrative_parts.append(f"Hạn chót SLA khẩn cấp ({round(diff_hours, 1)}h)")
        else:
            narrative_parts.append(f"còn {round(diff_hours, 1)}h tới hạn chót")

    if disrupt_pen > 0:
        narrative_parts.append(f"đang có việc dở dang ({in_prog_hours:.1f}h): +{disrupt_pen}đ")

    explanation = ". ".join(narrative_parts) + "."

    return total_cost, breakdown, explanation
