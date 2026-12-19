# [Lập lịch di truyền GA] Điều phối các bước xử lý về lập lịch nhiều ca.
"""
Facade Orchestration Service for Task 11.2 Genetic Algorithm Optimization.
Handles Job Lifecycle, Multi-Floorplan Scoping, Background Dispatch (Celery/Thread),
Progress Persistence, and Transactional Apply with Real-time Notifications.
"""
import logging
import threading
from datetime import datetime, timedelta, date as dt_date
from typing import List, Dict, Any, Optional
from zoneinfo import ZoneInfo
from django.utils import timezone
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.core.exceptions import ValidationError

from core.models import Tenant
from users.models import TechnicianProfile, TechnicianSchedule
from assets.models import Location
from workorders.models import WorkOrder, GAOptimizationJob
from algorithms.hungarian.cost_matrix import build_tenant_competency_catalog, normalize_text_token
from algorithms.hungarian.service import ConcurrencyConflictError, get_user_display_name
from .solver import MaintenanceGAScheduler
from .constants import (
    DEFAULT_MAX_GENERATIONS, DEFAULT_POPULATION_SIZE,
    GENERAL_ZONE_TOKENS, DEFAULT_PLANNING_HORIZON_DAYS
)

logger = logging.getLogger(__name__)
VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


# Đọc ngày nếu người dùng có cung cấp.
def _parse_optional_date(val) -> Optional[dt_date]:
    if not val:
        return None
    if isinstance(val, dt_date) and not isinstance(val, datetime):
        return val
    try:
        return datetime.strptime(str(val)[:10], '%Y-%m-%d').date()
    except Exception:
        return None


# Lọc quan hệ phụ thuộc khi lập lịch theo lô.
def _filter_ga_batch_dependencies(work_orders: List[Any]):
    """
    Allows chained WOs (B depends on A) to be co-scheduled inside the same GA batch
    whenever parent A is also in the batch and unblocked. Blocks WOs whose prerequisite
    is incomplete and NOT part of the GA batch.
    """
    by_id = {str(w.id): w for w in work_orders}
    eligible = []
    blocked = []
    blocked_ids = set()

    # Check iteratively so chains blocked at root block downstream
    remaining = list(work_orders)
    # 1st pass: external blockers
    unresolved = []
    for wo in remaining:
        dep = getattr(wo, 'depends_on_wo', None)
        if not dep or getattr(dep, 'status', 'COMPLETED') == 'COMPLETED':
            eligible.append(wo)
        elif str(dep.id) in by_id and getattr(dep, 'status', '') not in ('CANCELLED',):
            unresolved.append(wo)
        else:
            blocked_ids.add(str(wo.id))
            blocked.append({
                "workOrderId": str(wo.id),
                "workOrderCode": getattr(wo, 'code', ''),
                "title": wo.title,
                "blockedByCode": getattr(dep, 'code', ''),
                "blockedByStatus": getattr(dep, 'status', 'UNKNOWN'),
                "reason": f"Chờ phiếu tiên quyết {getattr(dep, 'code', '')} ({getattr(dep, 'status', '')}) hoàn tất."
            })

    # Propagate if dependency in batch itself was blocked
    changed = True
    while changed and unresolved:
        changed = False
        still_unresolved = []
        for wo in unresolved:
            dep_id = str(wo.depends_on_wo_id)
            if dep_id in blocked_ids:
                blocked_ids.add(str(wo.id))
                dep = getattr(wo, 'depends_on_wo', None)
                blocked.append({
                    "workOrderId": str(wo.id),
                    "workOrderCode": getattr(wo, 'code', ''),
                    "title": wo.title,
                    "blockedByCode": getattr(dep, 'code', ''),
                    "blockedByStatus": getattr(dep, 'status', 'BLOCKED'),
                    "reason": f"Phiếu tiên quyết {getattr(dep, 'code', '')} bị chặn khỏi phạm vi lập lịch."
                })
                changed = True
            else:
                still_unresolved.append(wo)
        unresolved = still_unresolved

    eligible.extend(unresolved)
    return eligible, blocked


class GASchedulingService:
    """
    Facade Service managing asynchronous multi-day GA optimization and assignment application.
    """

    # Khởi tạo lượt lập lịch và dữ liệu theo dõi.
    @classmethod
    def initiate_optimization(cls, tenant: Tenant, user,
                              floorplan_id: Optional[str] = None,
                              work_order_ids: Optional[List[str]] = None,
                              max_generations: int = DEFAULT_MAX_GENERATIONS,
                              population_size: int = DEFAULT_POPULATION_SIZE,
                              horizon_days: int = DEFAULT_PLANNING_HORIZON_DAYS,
                              start_date: Optional[str] = None,
                              end_date: Optional[str] = None,
                              allow_reassign_assigned: bool = False) -> GAOptimizationJob:
        """
        Creates GAOptimizationJob and dispatches background worker execution with multi-day config.
        """
        floorplan_obj = None
        if floorplan_id:
            floorplan_obj = Location.objects.filter(tenant=tenant, id=floorplan_id, is_active=True).first()

        job = GAOptimizationJob.objects.create(
            tenant=tenant,
            created_by=user,
            floorplan=floorplan_obj,
            status='PENDING',
            current_generation=0,
            max_generations=max_generations,
            best_fitness=0.0,
            work_order_ids=[str(x) for x in work_order_ids] if work_order_ids else [],
            convergence_history=[],
            pareto_solutions=[]
        )

        planning_cfg = {
            'horizon_days': max(1, min(60, int(horizon_days or DEFAULT_PLANNING_HORIZON_DAYS))),
            'start_date': str(start_date) if start_date else None,
            'end_date': str(end_date) if end_date else None,
            'allow_reassign_assigned': bool(allow_reassign_assigned),
        }
        try:
            cache.set(f"ga_job_cfg:{job.id}", planning_cfg, timeout=86400)
        except Exception:
            pass

        dispatched_celery = False
        try:
            from config.celery import app
            active_workers = app.control.ping(timeout=0.3)
            if active_workers:
                from workorders.tasks import run_ga_optimization_task
                run_ga_optimization_task.delay(str(job.id), population_size=population_size, planning_config=planning_cfg)
                dispatched_celery = True
        except Exception as ex:
            logger.warning(f"Celery ping or dispatch warning: {ex}")

        if not dispatched_celery:
            import sys
            if 'test' not in sys.argv:
                logger.info(f"Dispatching GA job {job.id} via background daemon thread.")
                thread = threading.Thread(
                    target=cls.execute_job_sync,
                    args=(str(job.id), population_size, planning_cfg),
                    daemon=True
                )
                thread.start()
            else:
                logger.info(f"Testing environment detected: skipping auto background thread for GA job {job.id}.")

        return job

    # Thực hiện lượt tính ngay trong tiến trình hiện tại.
    @classmethod
    def execute_job_sync(cls, job_id: str, population_size: Optional[int] = None,
                         planning_config: Optional[Dict[str, Any]] = None,
                         current_time=None):
        """
        Executes multi-day GA optimization pipeline for the given job ID.
        Respects TechnicianSchedule across the planning horizon, committed IN_PROGRESS / ASSIGNED
        obligations, ON_HOLD risks, rest gaps, overnight shifts, dependencies, and tool stocks.
        """
        try:
            try:
                job = GAOptimizationJob.objects.select_related('tenant', 'floorplan', 'created_by').get(id=job_id)
            except GAOptimizationJob.DoesNotExist:
                logger.error(f"GAOptimizationJob {job_id} not found.")
                return

            job.status = 'PROCESSING'
            job.save(update_fields=['status', 'updated_at'])

            tenant = job.tenant
            now = current_time or timezone.now()
            local_now = timezone.localtime(now)

            cfg = dict(planning_config or {})
            if not cfg:
                try:
                    cfg = dict(cache.get(f"ga_job_cfg:{job.id}") or {})
                except Exception:
                    cfg = {}

            allow_reassign_assigned = bool(cfg.get('allow_reassign_assigned', False))
            start_d = _parse_optional_date(cfg.get('start_date')) or local_now.date()
            explicit_end_d = _parse_optional_date(cfg.get('end_date'))
            if explicit_end_d and explicit_end_d >= start_d:
                end_d = explicit_end_d
                horizon_days = max(1, (end_d - start_d).days + 1)
            else:
                horizon_days = max(1, min(60, int(cfg.get('horizon_days') or DEFAULT_PLANNING_HORIZON_DAYS)))
                end_d = start_d + timedelta(days=horizon_days - 1)

            horizon_cutoff_dt = datetime(end_d.year, end_d.month, end_d.day, 23, 59, 59, tzinfo=VN_TZ)

            try:
                # 1. Query Optimizable Work Orders
                wo_qs = WorkOrder.objects.filter(tenant=tenant)
                if job.work_order_ids and len(job.work_order_ids) > 0:
                    allowed_statuses = ['CREATED', 'PENDING']
                    if allow_reassign_assigned:
                        allowed_statuses.append('ASSIGNED')
                    wo_qs = wo_qs.filter(id__in=job.work_order_ids, status__in=allowed_statuses)
                else:
                    time_window_q = Q(deadline__isnull=True) | Q(deadline__lte=horizon_cutoff_dt)
                    if allow_reassign_assigned:
                        target_qs = wo_qs.filter(status__in=['CREATED', 'PENDING', 'ASSIGNED'])
                    else:
                        target_qs = wo_qs.filter(status__in=['CREATED', 'PENDING'])

                    target_in_window = target_qs.filter(time_window_q)
                    wo_qs = target_in_window if target_in_window.exists() else target_qs

                if job.floorplan:
                    fp_id_str = str(job.floorplan.id)
                    wo_qs = wo_qs.filter(
                        Q(asset__location__parent_id=fp_id_str) |
                        Q(asset__location_id=fp_id_str) |
                        Q(zone_id=job.floorplan.code)
                    )

                all_wos = list(
                    wo_qs.select_related('asset__location', 'depends_on_wo', 'assigned_to')
                    .prefetch_related('materials__spare_part')
                    .order_by('deadline', 'created_at')
                )
                eligible_wos, blocked_wos = _filter_ga_batch_dependencies(all_wos)

                if not eligible_wos:
                    job.status = 'COMPLETED'
                    job.best_fitness = 0.0
                    job.pareto_solutions = []
                    job.error_message = "Không có phiếu công việc hợp lệ cần phân công trong phạm vi đã chọn."
                    job.save()
                    return

                # 2. Query Schedules in [start_d - 1, end_d] & Candidate Technicians
                sched_start_q = start_d - timedelta(days=1)
                schedules_by_tech: Dict[Any, List[TechnicianSchedule]] = {}
                today_schedules: Dict[Any, TechnicianSchedule] = {}
                has_any_tenant_schedules = False
                try:
                    sched_rows = list(
                        TechnicianSchedule.objects.filter(
                            tenant=tenant,
                            work_date__range=(sched_start_q, end_d)
                        ).select_related('shift_template').order_by('work_date')
                    )
                    has_any_tenant_schedules = len(sched_rows) > 0
                    for ts in sched_rows:
                        schedules_by_tech.setdefault(ts.user_id, []).append(ts)
                        if ts.work_date == start_d and ts.status == 'ON_DUTY':
                            today_schedules[ts.user_id] = ts
                except Exception:
                    pass

                # Eligible executors in tenant (includes BUSY/currently-today-OFF if scheduled later in horizon!)
                tech_qs = TechnicianProfile.objects.filter(
                    tenant=tenant,
                    user__status='ACTIVE'
                ).filter(
                    Q(user__roles__permissions__id='work_order:execute') |
                    Q(user__roles__isnull=True) |
                    Q(user__roles__permissions__isnull=True, user__roles__name__icontains='TECH')
                ).distinct().select_related('user')

                technicians_list = list(tech_qs)
                competency_catalog = build_tenant_competency_catalog(tenant)

                # Attach available physical tool stock for time-overlap contention detection
                tool_stock = {}
                try:
                    from assets.models import Tool, ToolInstance
                    for t_obj in Tool.objects.filter(tenant=tenant, is_active=True):
                        has_inst = ToolInstance.objects.filter(tool=t_obj, tenant=tenant).exists()
                        if has_inst:
                            valid_cnt = (
                                ToolInstance.objects.filter(tool=t_obj, tenant=tenant, status__in=['AVAILABLE', 'IN_USE'])
                                .exclude(inspection_status='EXPIRED')
                                .filter(Q(calibration_due_date__isnull=True) | Q(calibration_due_date__gte=start_d))
                                .count()
                            )
                            tool_stock[t_obj.code] = valid_cnt
                        else:
                            tool_stock[t_obj.code] = max(0, int(t_obj.available_quantity or 0))
                except Exception:
                    pass
                competency_catalog['tool_stock'] = tool_stock

                # Pre-filter technicians with active shift windows (or legacy fallback when no schedules seeded)
                from .chromosome import build_shift_windows
                schedulable_techs = []
                for t in technicians_list:
                    t_scheds = schedules_by_tech.get(t.user_id, [])
                    if has_any_tenant_schedules:
                        wins, _, _, _ = build_shift_windows(
                            t_scheds, current_time=now, planning_start_date=start_d, planning_horizon_days=horizon_days
                        )
                        if not wins:
                            continue
                    else:
                        if not t.is_on_duty or t.availability_status != 'AVAILABLE':
                            continue

                    # Synchronize duty_zone_id cleanly
                    sched_td = today_schedules.get(t.user_id)
                    if sched_td and getattr(sched_td, 'duty_zone_id', None):
                        t.zone_id = sched_td.duty_zone_id
                    elif t_scheds:
                        first_on = next((s for s in t_scheds if s.status == 'ON_DUTY' and s.duty_zone_id), None)
                        if first_on:
                            t.zone_id = first_on.duty_zone_id

                    schedulable_techs.append(t)

                # Floorplan filter for Technicians (if floorplan specified)
                filtered_techs = []
                for t in schedulable_techs:
                    tz_tok = normalize_text_token(t.zone_id)
                    is_roving = (
                        tz_tok in GENERAL_ZONE_TOKENS or
                        any(g in tz_tok for g in {'TOAN_NHA_MAY', 'TOAN_CONG_TY', 'CO_DONG', 'ROVING'})
                    )
                    if job.floorplan:
                        fp_id_str = str(job.floorplan.id)
                        zone_to_fp = competency_catalog.get('zone_to_floorplan', {})
                        t_fp = zone_to_fp.get(tz_tok, "")
                        # Also check any future shift duty zones
                        other_zone_match = any(
                            zone_to_fp.get(normalize_text_token(s.duty_zone_id), "") == fp_id_str
                            for s in schedules_by_tech.get(t.user_id, []) if getattr(s, 'duty_zone_id', None)
                        )
                        if t_fp == fp_id_str or other_zone_match or is_roving or not t_fp:
                            filtered_techs.append(t)
                    else:
                        filtered_techs.append(t)

                if not filtered_techs:
                    filtered_techs = schedulable_techs

                if not filtered_techs:
                    job.status = 'COMPLETED'
                    job.best_fitness = 0.0
                    job.pareto_solutions = []
                    job.error_message = "Không có kỹ thuật viên nào có ca trực khả dụng trong phạm vi ngày đã chọn."
                    job.save()
                    return

                # 3. Query ALL pre-existing technician obligations (IN_PROGRESS, non-reassigned ASSIGNED, ON_HOLD)
                optimizable_ids = {str(w.id) for w in eligible_wos}
                committed_wos_by_tech: Dict[str, List[WorkOrder]] = {}
                on_hold_wos_by_tech: Dict[str, List[WorkOrder]] = {}
                in_progress_wos: Dict[str, WorkOrder] = {}

                active_qs = (
                    WorkOrder.objects.filter(
                        tenant=tenant,
                        status__in=['IN_PROGRESS', 'ASSIGNED', 'ON_HOLD'],
                        assigned_to__isnull=False
                    )
                    .select_related('asset__location', 'assigned_to')
                    .order_by('deadline', 'created_at')
                )
                for a_wo in active_qs:
                    uid_str = str(a_wo.assigned_to_id)
                    if str(a_wo.id) in optimizable_ids:
                        continue  # Currently up for reassignment in GA
                    if a_wo.status == 'ON_HOLD':
                        on_hold_wos_by_tech.setdefault(uid_str, []).append(a_wo)
                    else:
                        committed_wos_by_tech.setdefault(uid_str, []).append(a_wo)
                        if a_wo.status == 'IN_PROGRESS' and uid_str not in in_progress_wos:
                            in_progress_wos[uid_str] = a_wo

                # 4. Locate Warehouse Location
                warehouse_coords = None
                try:
                    wh_loc = Location.objects.filter(
                        tenant=tenant,
                        is_active=True
                    ).filter(
                        Q(code__icontains='WAREHOUSE') | Q(code__icontains='KHO') |
                        Q(name__icontains='KHO') | Q(zone_type__in=['STORAGE', 'WAREHOUSE'])
                    ).first()
                    if wh_loc:
                        warehouse_coords = (
                            float(wh_loc.center_x or 0.0),
                            float(wh_loc.center_y or 0.0),
                            int(wh_loc.floor_level or 1),
                            wh_loc.code or "ZONE_WAREHOUSE"
                        )
                except Exception:
                    pass

                # 5. Progress Callback
                # Báo tiến độ sau khi đánh giá lịch.
                def on_progress(gen, max_g, best_fit, history):
                    try:
                        job.current_generation = gen
                        job.best_fitness = best_fit
                        job.convergence_history = history
                        job.save(update_fields=['current_generation', 'best_fitness', 'convergence_history', 'updated_at'])
                    except Exception as e:
                        logger.debug(f"Progress save skipped: {e}")

                # 6. Execute Multi-Day Genetic Algorithm Evolution
                scheduler = MaintenanceGAScheduler(
                    work_orders=eligible_wos,
                    technicians=filtered_techs,
                    config={
                        'maxGenerations': job.max_generations,
                        'populationSize': population_size or (50 if job.max_generations <= 60 else 100)
                    },
                    catalog=competency_catalog,
                    warehouse_coords=warehouse_coords,
                    current_time=now,
                    today_schedules=today_schedules,
                    in_progress_wos=in_progress_wos,
                    progress_callback=on_progress,
                    schedules_by_tech=schedules_by_tech if has_any_tenant_schedules else None,
                    committed_wos_by_tech=committed_wos_by_tech,
                    on_hold_wos_by_tech=on_hold_wos_by_tech,
                    planning_start_date=start_d,
                    planning_horizon_days=horizon_days,
                    allow_reassign_assigned=allow_reassign_assigned
                )

                result = scheduler.run()

                pareto_solutions = result['paretoSolutions']
                if blocked_wos:
                    for sol in pareto_solutions:
                        sol['blockedWorkOrders'] = blocked_wos

                job.status = 'COMPLETED'
                job.current_generation = job.max_generations
                job.best_fitness = result['bestFitness']
                job.convergence_history = result['convergenceHistory']
                job.pareto_solutions = pareto_solutions
                job.error_message = None
                job.save()
                logger.info(f"GA Job {job.id} completed successfully with best fitness {job.best_fitness}.")

            except Exception as e:
                logger.exception(f"GA Job {job.id} failed: {e}")
                job.status = 'FAILED'
                job.error_message = str(e)
                job.save(update_fields=['status', 'error_message', 'updated_at'])

        finally:
            if threading.current_thread() != threading.main_thread():
                try:
                    from django.db import connection
                    connection.close()
                except Exception:
                    pass

    # Ghi phương án đã chọn vào các phiếu liên quan.
    @classmethod
    @transaction.atomic
    def apply_solution(cls, tenant: Tenant,
                       assignments_data: List[Dict[str, Any]],
                       current_user=None,
                       allow_reassign_assigned: bool = False) -> Dict[str, Any]:
        """
        Atomically applies approved Pareto schedule to the database.
        Locks candidate WorkOrders and Technicians via select_for_update(of=('self',)).
        Preserves IN_PROGRESS & non-reassigned ASSIGNED WOs, validates schedules/competencies,
        reserves calibrated ToolInstances, and dispatches real-time notifications.
        """
        from notifications.services import notify_work_order_assigned
        from algorithms.hungarian.cost_matrix import (
            is_skill_satisfied, is_certification_satisfied,
            check_floorplan_hard_constraint, build_tenant_competency_catalog
        )

        now = timezone.now()
        local_today = timezone.localtime(now).date()
        wo_ids = [str(item['workOrderId']) for item in assignments_data]
        tech_ids = [str(item['technicianId']) for item in assignments_data]

        # Khóa các phiếu khi áp dụng lịch vì giữa lúc tính và lúc duyệt có thể đã có người khác nhận việc.
        wo_qs = WorkOrder.objects.select_for_update(of=('self',)).select_related('asset__location', 'depends_on_wo').filter(tenant=tenant, id__in=wo_ids)
        wos = {str(wo.id): wo for wo in wo_qs}

        tech_qs = TechnicianProfile.objects.select_for_update(of=('self',)).filter(tenant=tenant, user_id__in=tech_ids).select_related('user')
        techs = {str(t.user_id): t for t in tech_qs}

        catalog = build_tenant_competency_catalog(tenant)

        # Fetch active IN_PROGRESS status per tech before updating
        in_prog_tech_ids = set(
            str(uid) for uid in WorkOrder.objects.filter(
                tenant=tenant, assigned_to_id__in=tech_ids, status='IN_PROGRESS'
            ).values_list('assigned_to_id', flat=True)
        )

        # Validate existence, permissions, status, schedule, and hard constraints
        seen_wo_ids = set()
        for item in assignments_data:
            wo_id = str(item['workOrderId'])
            tech_id = str(item['technicianId'])
            if wo_id in seen_wo_ids:
                raise ValidationError(f"Trùng lặp phiếu công việc {wo_id} trong danh sách phân công.")
            seen_wo_ids.add(wo_id)

            if wo_id not in wos:
                raise ValidationError(f"Phiếu công việc {wo_id} không tồn tại hoặc không thuộc tổ chức hiện tại.")
            if tech_id not in techs:
                raise ValidationError(f"Kỹ thuật viên {tech_id} không tồn tại hoặc không thuộc tổ chức hiện tại.")

            wo = wos[wo_id]
            tech = techs[tech_id]
            tech_name = get_user_display_name(tech.user)

            if wo.status in ['IN_PROGRESS', 'COMPLETED', 'CANCELLED', 'ON_HOLD']:
                raise ConcurrencyConflictError(
                    f"Phiếu công việc {wo.code} đang xử lý ({wo.status}), tạm dừng hoặc đã kết thúc, không thể phân công đè."
                )

            if wo.status == 'ASSIGNED' and str(wo.assigned_to_id or '') != tech_id and not allow_reassign_assigned:
                raise ConcurrencyConflictError(
                    f"Phiếu công việc {wo.code} đã được giao trước đó và không ở chế độ tái phân công."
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
                raise ValidationError(f"Kỹ thuật viên {tech_name} không có quyền thực hiện phiếu (work_order:execute).")

            target_work_date = _parse_optional_date(item.get('workDate'))
            if target_work_date:
                sched_day = TechnicianSchedule.objects.filter(
                    tenant=tenant, user=tech.user, work_date=target_work_date
                ).first()
                if sched_day and sched_day.status in ('OFF', 'LEAVE'):
                    raise ConcurrencyConflictError(
                        f"Kỹ thuật viên {tech_name} có lịch nghỉ ({sched_day.status}) vào ngày {target_work_date.strftime('%d/%m/%Y')}."
                    )
            else:
                if tech.availability_status == 'ON_LEAVE' or (not tech.is_on_duty and tech.availability_status != 'AVAILABLE'):
                    raise ConcurrencyConflictError(
                        f"Kỹ thuật viên {tech_name} hiện không khả dụng (Trực: {tech.is_on_duty}, Trạng thái: {tech.availability_status})."
                    )

            if wo.required_skill and not is_skill_satisfied(wo.required_skill, tech.skills, catalog=catalog):
                raise ValidationError(f"Kỹ thuật viên {tech_name} thiếu chuyên môn '{wo.required_skill}' cho phiếu {wo.code}.")
            if wo.required_certification and not is_certification_satisfied(
                wo.required_certification, tech.certifications, tech_user=tech.user, catalog=catalog
            ):
                raise ValidationError(f"Kỹ thuật viên {tech_name} thiếu chứng chỉ an toàn '{wo.required_certification}' cho phiếu {wo.code}.")
            req_min_level = getattr(wo, 'min_skill_level', 1) or 1
            if getattr(tech, 'skill_level', 1) < req_min_level:
                raise ValidationError(f"Kỹ thuật viên {tech_name} bậc {tech.skill_level} không đạt yêu cầu bậc {req_min_level} cho phiếu {wo.code}.")
            is_fp_hard, fp_reason = check_floorplan_hard_constraint(tech, wo, catalog=catalog)
            if is_fp_hard:
                raise ValidationError(f"Vi phạm mặt bằng: {fp_reason}")

        applied_list = []

        for item in assignments_data:
            wo_id = str(item['workOrderId'])
            tech_id = str(item['technicianId'])
            wo = wos[wo_id]
            tech = techs[tech_id]
            was_reassigned = (wo.status == 'ASSIGNED' and str(wo.assigned_to_id or '') != tech_id)

            wo.assigned_to = tech.user
            wo.assigned_at = now
            wo.status = 'ASSIGNED'
            wo.save()

            target_work_date = _parse_optional_date(item.get('workDate'))
            # Only mark BUSY immediately if task runs today (or no future date specified) or tech already has IN_PROGRESS
            if tech_id in in_prog_tech_ids or target_work_date is None or target_work_date <= local_today:
                tech.availability_status = 'BUSY'
                tech.save(update_fields=['availability_status', 'updated_at'])

            # Tool Reservation Concurrency Handling (only if not already reserved for reassigned WO)
            if wo.required_tools and isinstance(wo.required_tools, list):
                from assets.models import Tool, ToolReservation, ToolInstance
                already_reserved = ToolReservation.objects.filter(work_order=wo, status='RESERVED').exists()
                if not already_reserved:
                    for tool_item in wo.required_tools:
                        if isinstance(tool_item, dict):
                            t_code = tool_item.get('code')
                            req_qty = int(tool_item.get('quantity', 1))
                        else:
                            t_code = str(tool_item)
                            req_qty = 1

                        if not t_code or req_qty <= 0:
                            continue

                        # Giữ khóa khi kiểm tra dụng cụ để các lượt phân công không cùng sử dụng một tài nguyên.
                        tool_obj = Tool.objects.select_for_update().filter(tenant=tenant, code=t_code, is_active=True).first()
                        if tool_obj:
                            if tool_obj.available_quantity < req_qty:
                                raise ValidationError(
                                    f"Dụng cụ '{tool_obj.name}' ({t_code}) không đủ số lượng khả dụng (yêu cầu: {req_qty}, hiện có: {tool_obj.available_quantity})."
                                )
                            has_tracked = ToolInstance.objects.filter(tool=tool_obj, tenant=tenant).exists()
                            if has_tracked:
                                inst_list = list(
                                    ToolInstance.objects.select_for_update()
                                    .filter(tool=tool_obj, tenant=tenant, status='AVAILABLE')
                                    .exclude(inspection_status='EXPIRED')
                                    .filter(Q(calibration_due_date__isnull=True) | Q(calibration_due_date__gte=local_today))[:req_qty]
                                )
                                if len(inst_list) < req_qty:
                                    raise ValidationError(
                                        f"Dụng cụ '{tool_obj.name}' ({t_code}) không đủ thiết bị đạt chuẩn hiệu chuẩn khả dụng."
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

            try:
                notify_work_order_assigned(wo, assignee=tech.user, is_reassigned=was_reassigned, sender=current_user)
            except Exception:
                pass

            applied_list.append({
                "workOrderId": str(wo.id),
                "workOrderCode": wo.code,
                "technicianId": str(tech.user_id),
                "technicianName": get_user_display_name(tech.user),
                "status": wo.status,
                "workDate": item.get('workDate', ''),
                "wasReassigned": was_reassigned,
            })

        return {
            "appliedCount": len(applied_list),
            "assignments": applied_list
        }
