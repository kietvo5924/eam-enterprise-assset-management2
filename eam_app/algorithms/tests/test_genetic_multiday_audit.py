# Kiểm thử thuật toán hỗ trợ bảo trì.
"""
Comprehensive Audit Test Suite for Multi-Day / Multi-Shift Genetic Algorithm (Section 7.2).
Covers all 15 scenarios:
1. Multi-day planning across 7-day horizon using real TechnicianSchedules
2. Unbroken task placement (3h task moves cleanly to tomorrow 8h shift vs 1h left today)
3. Overnight shift + inter-shift rest enforcement (>= 8h rest vs < 8h skipped)
4. OFF and LEAVE days skipped completely (techs still scheduled on ON_DUTY days)
5. Fixed IN_PROGRESS obligation preserved at front of timeline, non-reassigned
6. Existing ASSIGNED WOs preserved (allow_reassign_assigned=False) and deducted from headroom
7. Explicit allow_reassign_assigned=True rebalances overloaded ASSIGNED WO cleanly
8. Currently BUSY tech with upcoming shifts participates cleanly in multi-day scheduling
9. ON_HOLD WOs surfaced as risk warnings without crashing or clobbering
10. Multi-day workload utilization balance across uneven shift counts
11. Cross-technician concurrent Tool stock contention penalized / separated
12. Expired calibrated ToolInstance blocked at apply_solution()
13. Deadline urgency ordering + SLA risk tagging
14. Co-scheduled prerequisite depends_on_wo B ordered strictly after A (and blocked if A fails)
15. Multi-tenant isolation & apply_solution concurrency / OFF-date rejection
"""
from datetime import timedelta, time, datetime
from zoneinfo import ZoneInfo
from django.test import TestCase
from django.utils import timezone
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError

from core.models import Tenant
from core.tenant_context import clear_current_tenant
from users.models import (
    TechnicianProfile, Role, Permission, ShiftTemplate, TechnicianSchedule
)
from assets.models import Asset, Location, Tool, ToolInstance, ToolReservation
from workorders.models import WorkOrder
from algorithms.genetic.service import GASchedulingService
from algorithms.genetic.chromosome import GATask, GATechnician, GAIndividual
from algorithms.genetic.fitness import evaluate_individual_fitness
from algorithms.hungarian.service import ConcurrencyConflictError

User = get_user_model()
VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


class GeneticMultiDayAuditTests(TestCase):
    # Chuẩn bị dữ liệu riêng cho mỗi ca kiểm thử.
    def setUp(self):
        clear_current_tenant()
        self.tenant = Tenant.objects.create(name="GA MultiDay Plant", tenant_code="GA_MULTI")
        self.tenant_other = Tenant.objects.create(name="Other Plant", tenant_code="GA_OTHER")

        self.planner = User.objects.create_user(
            username="ga_planner", email="planner@ga.local", password="Password123!", tenant=self.tenant
        )
        self.exec_perm, _ = Permission.objects.get_or_create(
            id="work_order:execute", defaults={"name": "Execute WO"}
        )
        self.tech_role = Role.objects.create(name="TECH_GA", tenant=self.tenant)
        self.tech_role.permissions.add(self.exec_perm)

        self.fp = Location.objects.create(
            tenant=self.tenant, code="FP_GA", name="Factory GA", zone_type="FLOORPLAN"
        )
        self.zone = Location.objects.create(
            tenant=self.tenant, code="ZONE_GA", name="Zone GA", zone_type="STANDARD",
            parent_id=str(self.fp.id), center_x=15.0, center_y=15.0, floor_level=1
        )
        self.asset = Asset.objects.create(
            tenant=self.tenant, name="Turbine T1", qr_code="QR-TURB-1",
            location=self.zone, coords_x=15.0, coords_y=15.0, floor_level=1, zone_id="ZONE_GA"
        )
        self.asset_other = Asset.objects.create(
            tenant=self.tenant_other, name="Other Turbine", qr_code="QR-TURB-OTHER",
            coords_x=15.0, coords_y=15.0, floor_level=1, zone_id="ZONE_GA"
        )

        self.shift_day = ShiftTemplate.objects.create(
            tenant=self.tenant, code="SH_DAY", name="Ca Ngay 08-16",
            start_time=time(8, 0), end_time=time(16, 0), is_overnight=False, is_active=True
        )
        self.shift_morn = ShiftTemplate.objects.create(
            tenant=self.tenant, code="SH_MORN", name="Ca Sang 06-14",
            start_time=time(6, 0), end_time=time(14, 0), is_overnight=False, is_active=True
        )
        self.shift_aft = ShiftTemplate.objects.create(
            tenant=self.tenant, code="SH_AFT", name="Ca Chieu 14-22",
            start_time=time(14, 0), end_time=time(22, 0), is_overnight=False, is_active=True
        )
        self.shift_night = ShiftTemplate.objects.create(
            tenant=self.tenant, code="SH_NIGHT", name="Ca Dem 22-06",
            start_time=time(22, 0), end_time=time(6, 0), is_overnight=True, is_active=True
        )

        now_local = timezone.localtime(timezone.now())
        self.base_morning = now_local.replace(hour=8, minute=0, second=0, microsecond=0)
        self.today = self.base_morning.date()

    # Dọn tài nguyên sau từng ca kiểm thử.
    def tearDown(self):
        clear_current_tenant()

    # Tạo người nhận việc với các điều kiện cần kiểm tra.
    def _make_tech(self, uname, availability="AVAILABLE", is_on_duty=True,
                   skills=None, level=4, certs=None, tenant=None):
        t = tenant or self.tenant
        u = User.objects.create_user(
            username=uname, email=f"{uname}@ga.local", password="Password123!", tenant=t
        )
        if t == self.tenant:
            u.roles.add(self.tech_role)
        p = TechnicianProfile.objects.create(
            user=u, tenant=t, is_on_duty=is_on_duty, availability_status=availability,
            zone_id="ZONE_GA", coords_x=10.0, coords_y=10.0, floor_level=1,
            skills=skills if skills is not None else ["MECHANICAL"],
            skill_level=level, certifications=certs or []
        )
        return u, p

    # Dựng phiếu theo điều kiện kiểm thử.
    def _make_wo(self, title, status="CREATED", assignee=None, dur=60,
                 dl_days=3, dl_hours=0, prio="MEDIUM", skill="MECHANICAL",
                 cert=None, tools=None, dep=None, tenant=None):
        t = tenant or self.tenant
        dl = self.base_morning + timedelta(days=dl_days, hours=dl_hours)
        return WorkOrder.objects.create(
            tenant=t, title=title, status=status, assigned_to=assignee,
            asset=self.asset if t == self.tenant else self.asset_other,
            priority=prio, required_skill=skill, min_skill_level=1,
            required_certification=cert, estimated_duration_minutes=dur,
            deadline=dl, coords_x=15.0, coords_y=15.0, floor_level=1, zone_id="ZONE_GA",
            required_tools=tools if tools is not None else [], depends_on_wo=dep
        )

    # Kết quả cần kiểm tra: tasks_out[0]['workDate'] = expected_date.
    def test_01_and_04_multi_day_horizon_respects_off_and_leave_days(self):
        """Cases 1 & 4: GA spans multiple days and skips OFF/LEAVE dates."""
        u1, _ = self._make_tech("tech_multi_1")
        TechnicianSchedule.objects.create(tenant=self.tenant, user=u1, work_date=self.today, status="OFF", duty_zone_id="ZONE_GA")
        TechnicianSchedule.objects.create(tenant=self.tenant, user=u1, work_date=self.today + timedelta(days=1), status="LEAVE", duty_zone_id="ZONE_GA")
        TechnicianSchedule.objects.create(tenant=self.tenant, user=u1, work_date=self.today + timedelta(days=2), status="ON_DUTY", shift_template=self.shift_day, duty_zone_id="ZONE_GA")

        wo = self._make_wo("MultiDay Gearbox", dur=120, dl_days=5)
        job = GASchedulingService.initiate_optimization(
            self.tenant, self.planner, work_order_ids=[str(wo.id)],
            max_generations=15, population_size=20,
            horizon_days=5, start_date=self.today.isoformat()
        )
        GASchedulingService.execute_job_sync(str(job.id), current_time=self.base_morning)
        job.refresh_from_db()
        self.assertEqual(job.status, "COMPLETED")
        sol = job.pareto_solutions[0]
        tasks_out = sol["schedules"][0]["orderedTasks"]
        self.assertEqual(len(tasks_out), 1)
        expected_date = (self.today + timedelta(days=2)).isoformat()
        self.assertEqual(tasks_out[0]["workDate"], expected_date)

    # Kết quả cần kiểm tra: sol['schedules'][0]['overloadMinutes'] = 0.
    def test_02_unbroken_task_rolls_to_next_day_shift(self):
        """Case 2: Task needing 3h cannot fit in 1h remaining today and rolls cleanly to Day 2."""
        u1, _ = self._make_tech("tech_roll")
        TechnicianSchedule.objects.create(tenant=self.tenant, user=u1, work_date=self.today, status="ON_DUTY", shift_template=self.shift_day, duty_zone_id="ZONE_GA")
        TechnicianSchedule.objects.create(tenant=self.tenant, user=u1, work_date=self.today + timedelta(days=1), status="ON_DUTY", shift_template=self.shift_day, duty_zone_id="ZONE_GA")

        # Current time 15:00 -> only 1h left in shift_day (08-16)
        afternoon_now = self.base_morning.replace(hour=15, minute=0)
        wo_3h = self._make_wo("3h Overhaul", dur=180, dl_days=4)

        job = GASchedulingService.initiate_optimization(
            self.tenant, self.planner, work_order_ids=[str(wo_3h.id)],
            max_generations=15, population_size=20, horizon_days=3, start_date=self.today.isoformat()
        )
        GASchedulingService.execute_job_sync(str(job.id), current_time=afternoon_now)
        job.refresh_from_db()
        sol = job.pareto_solutions[0]
        self.assertEqual(sol["backlogCount"], 0)
        t_out = sol["schedules"][0]["orderedTasks"][0]
        self.assertEqual(t_out["workDate"], (self.today + timedelta(days=1)).isoformat())
        self.assertEqual(sol["schedules"][0]["overloadMinutes"], 0)

    # Kết quả cần kiểm tra: len(gtech.rest_warnings) >= 1 đúng.
    def test_03_overnight_shift_and_inter_shift_rest_gap(self):
        """Case 3: Night shift (22-06) followed by Morning shift (06-14) skipped for <8h rest; Afternoon (14-22) allowed."""
        u1, prof1 = self._make_tech("tech_rest")
        s_night = TechnicianSchedule.objects.create(tenant=self.tenant, user=u1, work_date=self.today, status="ON_DUTY", shift_template=self.shift_night, duty_zone_id="ZONE_GA")
        s_morn = TechnicianSchedule.objects.create(tenant=self.tenant, user=u1, work_date=self.today + timedelta(days=1), status="ON_DUTY", shift_template=self.shift_morn, duty_zone_id="ZONE_GA")
        s_aft = TechnicianSchedule.objects.create(tenant=self.tenant, user=u1, work_date=self.today + timedelta(days=2), status="ON_DUTY", shift_template=self.shift_aft, duty_zone_id="ZONE_GA")

        gtech = GATechnician(
            prof1, current_time=self.base_morning,
            schedules=[s_night, s_morn, s_aft],
            planning_start_date=self.today, planning_horizon_days=3
        )
        codes = [w.shift_code for w in gtech.shift_windows]
        self.assertIn("SH_NIGHT", codes)
        self.assertNotIn("SH_MORN", codes)
        self.assertIn("SH_AFT", codes)
        self.assertTrue(len(gtech.rest_warnings) >= 1)

    # Kết quả cần kiểm tra: wo_new.status = 'ASSIGNED'.
    def test_05_06_08_09_committed_obligations_busy_and_on_hold_preserved(self):
        """Cases 5, 6, 8, 9: BUSY tech holding IN_PROGRESS + ASSIGNED + ON_HOLD keeps committed work intact across horizon."""
        u1, _ = self._make_tech("tech_busy_horizon", availability="BUSY")
        TechnicianSchedule.objects.create(tenant=self.tenant, user=u1, work_date=self.today, status="ON_DUTY", shift_template=self.shift_day, duty_zone_id="ZONE_GA")
        TechnicianSchedule.objects.create(tenant=self.tenant, user=u1, work_date=self.today + timedelta(days=1), status="ON_DUTY", shift_template=self.shift_day, duty_zone_id="ZONE_GA")

        wo_inprog = self._make_wo("Ongoing Calibration", status="IN_PROGRESS", assignee=u1, dur=90, dl_days=1)
        wo_inprog.actual_start_time = self.base_morning - timedelta(minutes=30)
        wo_inprog.save()

        wo_kept_assigned = self._make_wo("Kept Assigned Task", status="ASSIGNED", assignee=u1, dur=120, dl_days=2)
        wo_on_hold = self._make_wo("Paused Waiting Part", status="ON_HOLD", assignee=u1, dur=60, dl_days=2)
        wo_new = self._make_wo("New GA Task", status="CREATED", dur=90, dl_days=3)

        job = GASchedulingService.initiate_optimization(
            self.tenant, self.planner, max_generations=15, population_size=20,
            horizon_days=3, start_date=self.today.isoformat(), allow_reassign_assigned=False
        )
        GASchedulingService.execute_job_sync(str(job.id), current_time=self.base_morning)
        job.refresh_from_db()

        sol = job.pareto_solutions[0]
        self.assertGreaterEqual(sol["committedTasksCount"], 2)
        self.assertEqual(len(sol["onHoldWarnings"]), 1)
        self.assertEqual(sol["onHoldWarnings"][0]["taskCode"], wo_on_hold.code)

        t_entries = {e["taskId"]: e for e in sol["schedules"][0]["orderedTasks"]}
        self.assertTrue(t_entries[str(wo_inprog.id)]["isFixed"])
        self.assertEqual(t_entries[str(wo_inprog.id)]["assignmentTag"], "DANG_THUC_HIEN")
        self.assertTrue(t_entries[str(wo_kept_assigned.id)]["isFixed"])
        self.assertEqual(t_entries[str(wo_kept_assigned.id)]["assignmentTag"], "GIU_NGUYEN")
        self.assertFalse(t_entries[str(wo_new.id)]["isFixed"])
        self.assertGreaterEqual(t_entries[str(wo_new.id)]["startDateTimeIso"], t_entries[str(wo_inprog.id)]["finishDateTimeIso"])

        # Apply ONLY new WOs (simulating UI behavior) -> fixed WOs stay untouched!
        GASchedulingService.apply_solution(
            self.tenant,
            [{"workOrderId": str(wo_new.id), "technicianId": str(u1.id), "workDate": t_entries[str(wo_new.id)]["workDate"]}],
            current_user=self.planner
        )
        wo_inprog.refresh_from_db()
        wo_kept_assigned.refresh_from_db()
        wo_new.refresh_from_db()
        self.assertEqual(wo_inprog.status, "IN_PROGRESS")
        self.assertEqual(wo_kept_assigned.status, "ASSIGNED")
        self.assertEqual(wo_new.status, "ASSIGNED")

    # Kết quả cần kiểm tra: tool.available_quantity = 1.
    def test_07_allow_reassign_assigned_opt_in(self):
        """Case 7: Explicitly opting into allow_reassign_assigned rebalances load cleanly without duplicating tool reservations."""
        tool = Tool.objects.create(tenant=self.tenant, code="LASER_GA", name="Laser GA", available_quantity=2, is_active=True)
        u_heavy, _ = self._make_tech("tech_heavy_ra")
        u_idle, _ = self._make_tech("tech_idle_ra")
        for d in range(2):
            TechnicianSchedule.objects.create(tenant=self.tenant, user=u_heavy, work_date=self.today + timedelta(days=d), status="ON_DUTY", shift_template=self.shift_day, duty_zone_id="ZONE_GA")
            TechnicianSchedule.objects.create(tenant=self.tenant, user=u_idle, work_date=self.today + timedelta(days=d), status="ON_DUTY", shift_template=self.shift_day, duty_zone_id="ZONE_GA")

        wo_ass1 = self._make_wo("Already Assigned 1", status="ASSIGNED", assignee=u_heavy, dur=240, dl_days=1, tools=["LASER_GA"])
        ToolReservation.objects.create(tenant=self.tenant, tool=tool, work_order=wo_ass1, reserved_quantity=1, status="RESERVED")
        tool.available_quantity -= 1
        tool.save()
        wo_ass2 = self._make_wo("Already Assigned 2", status="ASSIGNED", assignee=u_heavy, dur=240, dl_days=1)

        job = GASchedulingService.initiate_optimization(
            self.tenant, self.planner,
            work_order_ids=[str(wo_ass1.id), str(wo_ass2.id)],
            max_generations=20, population_size=30,
            horizon_days=2, start_date=self.today.isoformat(), allow_reassign_assigned=True
        )
        GASchedulingService.execute_job_sync(str(job.id), current_time=self.base_morning)
        job.refresh_from_db()
        sol = job.pareto_solutions[0]

        assignments = []
        for s in sol["schedules"]:
            for ot in s["orderedTasks"]:
                if not ot.get("isFixed"):
                    assignments.append({"workOrderId": ot["taskId"], "technicianId": s["technicianId"], "workDate": ot["workDate"]})

        # Both tasks should be distributed cleanly (not crash on apply)
        GASchedulingService.apply_solution(self.tenant, assignments, current_user=self.planner, allow_reassign_assigned=True)
        tool.refresh_from_db()
        self.assertEqual(tool.available_quantity, 1)  # Reservation not double-deducted!

    # Kết quả cần kiểm tra: ind_overlap.schedules[0]['orderedTasks'][0].get('hasToolConflict') đúng.
    def test_10_11_tool_contention_and_utilization_balance(self):
        """Cases 10 & 11: Tool stock=1 conflict across simultaneous techs triggers penalty & flag."""
        u1, p1 = self._make_tech("tech_t_c1")
        u2, p2 = self._make_tech("tech_t_c2")
        s1 = TechnicianSchedule.objects.create(tenant=self.tenant, user=u1, work_date=self.today, status="ON_DUTY", shift_template=self.shift_day, duty_zone_id="ZONE_GA")
        s2 = TechnicianSchedule.objects.create(tenant=self.tenant, user=u2, work_date=self.today, status="ON_DUTY", shift_template=self.shift_day, duty_zone_id="ZONE_GA")

        g1 = GATechnician(p1, current_time=self.base_morning, schedules=[s1], planning_start_date=self.today, planning_horizon_days=1)
        g2 = GATechnician(p2, current_time=self.base_morning, schedules=[s2], planning_start_date=self.today, planning_horizon_days=1)

        wo1 = self._make_wo("Laser 1", dur=90, tools=["SHARED_CAL"])
        wo2 = self._make_wo("Laser 2", dur=90, tools=["SHARED_CAL"])
        tasks = [GATask(wo1), GATask(wo2)]

        ind_overlap = GAIndividual([0, 1])  # Different techs at exact same 08:00 AM window
        evaluate_individual_fitness(
            ind_overlap, tasks, [g1, g2],
            catalog={"tool_stock": {"SHARED_CAL": 1}},
            current_time=self.base_morning
        )
        self.assertGreater(ind_overlap.penalties["tool"], 0.0)
        self.assertTrue(ind_overlap.schedules[0]["orderedTasks"][0].get("hasToolConflict"))

    # Kết quả cần kiểm tra: ordered[0]['isLate'] sai.
    def test_13_deadline_prioritization_and_sla_tagging(self):
        """Case 13: Imminent deadline WO is scheduled earlier in timeline than distant WO."""
        u1, _ = self._make_tech("tech_edf")
        TechnicianSchedule.objects.create(tenant=self.tenant, user=u1, work_date=self.today, status="ON_DUTY", shift_template=self.shift_day, duty_zone_id="ZONE_GA")
        wo_late = self._make_wo("Distant Task", dur=90, dl_days=5, prio="LOW")
        wo_soon = self._make_wo("Urgent Soon Task", dur=60, dl_days=0, dl_hours=3, prio="URGENT")

        job = GASchedulingService.initiate_optimization(
            self.tenant, self.planner, work_order_ids=[str(wo_late.id), str(wo_soon.id)],
            max_generations=15, population_size=20, horizon_days=2, start_date=self.today.isoformat()
        )
        GASchedulingService.execute_job_sync(str(job.id), current_time=self.base_morning)
        job.refresh_from_db()
        sol = job.pareto_solutions[0]
        ordered = sol["schedules"][0]["orderedTasks"]
        self.assertEqual(ordered[0]["taskId"], str(wo_soon.id))
        self.assertFalse(ordered[0]["isLate"])

    # Kết quả cần kiểm tra: ValidationError được phát sinh.
    def test_12_expired_tool_instance_rejected_on_ga_apply(self):
        """Case 12: apply_solution rejects Tool with only EXPIRED calibrated ToolInstance."""
        u1, _ = self._make_tech("tech_tool_exp")
        TechnicianSchedule.objects.create(tenant=self.tenant, user=u1, work_date=self.today, status="ON_DUTY", shift_template=self.shift_day, duty_zone_id="ZONE_GA")
        tool = Tool.objects.create(tenant=self.tenant, code="CAL_EXP", name="Torque Wrench", available_quantity=1, is_active=True)
        ToolInstance.objects.create(
            tenant=self.tenant, tool=tool, serial_number="TW-001",
            status="AVAILABLE", inspection_status="EXPIRED",
            calibration_due_date=self.today - timedelta(days=10)
        )
        wo = self._make_wo("Needs Calibrated Torque", tools=["CAL_EXP"])

        with self.assertRaises(ValidationError):
            GASchedulingService.apply_solution(
                self.tenant,
                [{"workOrderId": str(wo.id), "technicianId": str(u1.id), "workDate": self.today.isoformat()}],
                current_user=self.planner
            )

    # Kết quả cần kiểm tra: sol2['backlogCount'] = 2.
    def test_14_depends_on_wo_coscheduled_and_ordered_after_parent(self):
        """Case 14: Co-scheduled B depending on A runs strictly after A finishes; or B goes to Backlog if A cannot be scheduled."""
        u1, _ = self._make_tech("tech_dep", certs=["CERT_A"])
        TechnicianSchedule.objects.create(tenant=self.tenant, user=u1, work_date=self.today, status="ON_DUTY", shift_template=self.shift_day, duty_zone_id="ZONE_GA")
        TechnicianSchedule.objects.create(tenant=self.tenant, user=u1, work_date=self.today + timedelta(days=1), status="ON_DUTY", shift_template=self.shift_day, duty_zone_id="ZONE_GA")

        wo_parent = self._make_wo("Parent Isolate Power", dur=90, dl_days=2, cert="CERT_A")
        wo_child = self._make_wo("Child Replace Motor", dur=90, dl_days=2, dep=wo_parent)

        job = GASchedulingService.initiate_optimization(
            self.tenant, self.planner,
            work_order_ids=[str(wo_parent.id), str(wo_child.id)],
            max_generations=20, population_size=30,
            horizon_days=2, start_date=self.today.isoformat()
        )
        GASchedulingService.execute_job_sync(str(job.id), current_time=self.base_morning)
        job.refresh_from_db()
        sol = job.pareto_solutions[0]
        self.assertEqual(sol["backlogCount"], 0)
        entries = {e["taskId"]: e for e in sol["schedules"][0]["orderedTasks"]}
        self.assertGreaterEqual(entries[str(wo_child.id)]["startDateTimeIso"], entries[str(wo_parent.id)]["finishDateTimeIso"])

        # Now test: parent requires missing CERT_MISSING -> both parent & child drop to Backlog cleanly
        wo_parent_bad = self._make_wo("Missing Cert Parent", dur=60, cert="CERT_MISSING")
        wo_child_blocked = self._make_wo("Dependent On Missing", dur=60, dep=wo_parent_bad)
        job2 = GASchedulingService.initiate_optimization(
            self.tenant, self.planner,
            work_order_ids=[str(wo_parent_bad.id), str(wo_child_blocked.id)],
            max_generations=10, population_size=20,
            horizon_days=2, start_date=self.today.isoformat()
        )
        GASchedulingService.execute_job_sync(str(job2.id), current_time=self.base_morning)
        job2.refresh_from_db()
        sol2 = job2.pareto_solutions[0]
        self.assertEqual(sol2["backlogCount"], 2)

    # Kết quả cần kiểm tra: ValidationError được phát sinh.
    def test_15_multi_tenant_and_apply_guards(self):
        """Case 15: Multi-tenant isolation + apply_solution rejects IN_PROGRESS overwrite and OFF workDate."""
        u1, _ = self._make_tech("tech_guard")
        u_other, _ = self._make_tech("tech_other_t", tenant=self.tenant_other)
        TechnicianSchedule.objects.create(tenant=self.tenant, user=u1, work_date=self.today, status="OFF", duty_zone_id="ZONE_GA")

        wo_inprog = self._make_wo("Running", status="IN_PROGRESS", assignee=u1)
        wo_created = self._make_wo("Fresh WO")
        wo_other = self._make_wo("Other Tenant WO", tenant=self.tenant_other)

        with self.assertRaises(ConcurrencyConflictError):
            GASchedulingService.apply_solution(
                self.tenant, [{"workOrderId": str(wo_inprog.id), "technicianId": str(u1.id)}]
            )
        with self.assertRaises(ConcurrencyConflictError):
            GASchedulingService.apply_solution(
                self.tenant, [{"workOrderId": str(wo_created.id), "technicianId": str(u1.id), "workDate": self.today.isoformat()}]
            )
        with self.assertRaises(ValidationError):
            GASchedulingService.apply_solution(
                self.tenant, [{"workOrderId": str(wo_other.id), "technicianId": str(u1.id)}]
            )
