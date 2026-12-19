# Kiểm thử điều phối kỹ thuật viên bằng Hungarian.
"""
Comprehensive Audit Test Suite for Upgraded Hungarian Dispatch (1-1 Instant Dispatch).
Covers all 10 business cases in Section 7.1:
1. AVAILABLE tech with overloaded ASSIGNED backlog (< deadline feasibility) blocked/penalized
2. Tech with IN_PROGRESS WO + imminent deadline impact
3. Overdue ASSIGNED backlog blocks new non-viable dispatch
4. Weighted duration (4h vs 20m backlog) differentiates workload penalty vs flat count
5. OFF / LEAVE schedule exclusion using local VN date
6. Shift capacity boundary check (backlog + new WO > remaining shift)
7. Mandatory safety cert & expired UserCertification Big-M hard blocks in preview + apply
8. Priority / urgent deadline handling + preview-to-apply concurrency & overload validation
9. Multi-tenant isolation across techs, WOs, and ShiftTemplates
10. Big-M hard blocks rejected atomically on apply()
"""
from datetime import timedelta, time
from django.test import TestCase
from django.utils import timezone
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from rest_framework.test import APIClient
from rest_framework import status

from core.models import Tenant
from core.tenant_context import clear_current_tenant
from users.models import (
    TechnicianProfile, Role, Permission, ShiftTemplate,
    TechnicianSchedule, CertificationType, UserCertification
)
from assets.models import Asset, Location
from workorders.models import WorkOrder
from algorithms.hungarian.service import HungarianAssignmentService, ConcurrencyConflictError
from algorithms.hungarian.constants import BIG_M

User = get_user_model()


class HungarianDispatchAuditTests(TestCase):
    # Chuẩn bị dữ liệu riêng cho mỗi ca kiểm thử.
    def setUp(self):
        clear_current_tenant()
        self.tenant_a = Tenant.objects.create(name="Audit Plant A", tenant_code="AUDIT_A")
        self.tenant_b = Tenant.objects.create(name="Audit Plant B", tenant_code="AUDIT_B")

        self.dispatcher = User.objects.create_user(
            username="dispatcher_audit", email="disp@audit.local",
            password="Password123!", tenant=self.tenant_a
        )
        disp_role = Role.objects.create(name="DISPATCHER_AUDIT", tenant=self.tenant_a)
        for pid in ("work_order:read", "work_order:update"):
            perm, _ = Permission.objects.get_or_create(id=pid, defaults={"name": pid})
            disp_role.permissions.add(perm)
        self.dispatcher.roles.add(disp_role)

        self.exec_perm, _ = Permission.objects.get_or_create(
            id="work_order:execute", defaults={"name": "Execute WO"}
        )
        self.tech_role = Role.objects.create(name="TECH_AUDIT_ROLE", tenant=self.tenant_a)
        self.tech_role.permissions.add(self.exec_perm)

        self.client = APIClient()
        self.client.force_authenticate(user=self.dispatcher)

        self.loc_fp = Location.objects.create(
            tenant=self.tenant_a, code="FP_AUDIT", name="Floorplan A", zone_type="FLOORPLAN"
        )
        self.loc_zone = Location.objects.create(
            tenant=self.tenant_a, code="ZONE_1", name="Zone 1", zone_type="STANDARD",
            parent_id=str(self.loc_fp.id), center_x=10.0, center_y=10.0, floor_level=1
        )
        self.asset = Asset.objects.create(
            tenant=self.tenant_a, name="CNC-01", qr_code="QR-CNC-01",
            location=self.loc_zone, coords_x=10.0, coords_y=10.0, floor_level=1, zone_id="ZONE_1"
        )
        self.asset_b = Asset.objects.create(
            tenant=self.tenant_b, name="Blower B", qr_code="QR-B-01",
            coords_x=5.0, coords_y=5.0, floor_level=1, zone_id="ZONE_1"
        )
        self.now = timezone.now()

    # Dọn tài nguyên sau từng ca kiểm thử.
    def tearDown(self):
        clear_current_tenant()

    # Tạo người nhận việc với các điều kiện cần kiểm tra.
    def _make_tech(self, uname, tenant=None, zone="ZONE_1", skills=None, skill_level=4,
                   certs=None, hours_left=8.0, monthly_hours=10.0):
        t = tenant or self.tenant_a
        u = User.objects.create_user(
            username=uname, email=f"{uname}@audit.local", password="Password123!", tenant=t
        )
        if t == self.tenant_a:
            u.roles.add(self.tech_role)
        end_dt = self.now + timedelta(hours=hours_left) if hours_left is not None else None
        p = TechnicianProfile.objects.create(
            user=u, tenant=t, is_on_duty=True, availability_status="AVAILABLE",
            zone_id=zone, coords_x=10.0, coords_y=10.0, floor_level=1,
            skills=skills if skills is not None else ["MECHANICAL"],
            skill_level=skill_level, certifications=certs or [],
            shift_end_time=end_dt, monthly_accumulated_hours=monthly_hours
        )
        return u, p

    # Dựng phiếu theo điều kiện kiểm thử.
    def _make_wo(self, title, tenant=None, status_val="CREATED", assignee=None,
                 dur_mins=60, deadline_hours=24, skill="MECHANICAL", min_lvl=1,
                 cert=None, priority="HIGH", dep=None):
        t = tenant or self.tenant_a
        dl = self.now + timedelta(hours=deadline_hours) if deadline_hours is not None else None
        asset_obj = self.asset if t == self.tenant_a else self.asset_b
        return WorkOrder.objects.create(
            tenant=t, title=title, status=status_val, assigned_to=assignee,
            asset=asset_obj, priority=priority, required_skill=skill,
            min_skill_level=min_lvl, required_certification=cert,
            estimated_duration_minutes=dur_mins, deadline=dl,
            coords_x=12.0, coords_y=12.0, floor_level=1, zone_id="ZONE_1",
            depends_on_wo=dep
        )

    # Kết quả cần kiểm tra: preview_only_heavy['unassignedCount'] = 1.
    def test_01_available_tech_with_heavy_backlog_causing_sla_breach_rejected(self):
        """Case 1: AVAILABLE tech with 2 ASSIGNED WOs (1 due in 1h taking 3h) cannot absorb an urgent WO."""
        u_heavy, _ = self._make_tech("tech_heavy_sla")
        self._make_wo("Old Due Soon 3h", status_val="ASSIGNED", assignee=u_heavy, dur_mins=180, deadline_hours=1)
        self._make_wo("Old Normal 1h", status_val="ASSIGNED", assignee=u_heavy, dur_mins=60, deadline_hours=5)

        u_idle, _ = self._make_tech("tech_idle_ok")
        wo_urgent = self._make_wo("Emergency Valve", dur_mins=60, deadline_hours=2, priority="URGENT")

        preview = HungarianAssignmentService.preview(self.tenant_a, [wo_urgent.id], current_time=self.now)
        self.assertEqual(preview["assignmentsCount"], 1)
        self.assertEqual(preview["assignments"][0]["technicianId"], str(u_idle.id))

        # When u_idle is offline, u_heavy must NOT silently accept wo_urgent (moved to unassignedSlots)
        TechnicianProfile.objects.filter(user=u_idle).update(is_on_duty=False)
        preview_only_heavy = HungarianAssignmentService.preview(self.tenant_a, [wo_urgent.id], current_time=self.now)
        self.assertEqual(preview_only_heavy["assignmentsCount"], 0)
        self.assertEqual(preview_only_heavy["unassignedCount"], 1)

    # Kết quả cần kiểm tra: preview['assignments'][0]['technicianId'] = str(u_free.id).
    def test_02_in_progress_backlog_duration_and_sla_protection(self):
        """Case 2: Tech holding IN_PROGRESS work prioritizes waiting gap and prevents new SLA delay."""
        u_busy_avail, _ = self._make_tech("tech_in_prog_dirty")
        in_prog = self._make_wo("Ongoing Repair 2h", status_val="IN_PROGRESS", assignee=u_busy_avail, dur_mins=120, deadline_hours=6)
        in_prog.actual_start_time = self.now - timedelta(minutes=20)
        in_prog.save()

        u_free, _ = self._make_tech("tech_truly_free")
        wo_urgent = self._make_wo("Tight SLA 90m", dur_mins=90, deadline_hours=2.5, priority="URGENT")

        preview = HungarianAssignmentService.preview(self.tenant_a, [wo_urgent.id], current_time=self.now)
        self.assertEqual(preview["assignments"][0]["technicianId"], str(u_free.id))

    # Kết quả cần kiểm tra: preview['costMatrix'][0][0] ≥ BIG_M / 2.0.
    def test_03_overdue_existing_wo_blocks_further_dispatch(self):
        """Case 3: Tech holding already overdue ASSIGNED work order is disqualified via Big-M."""
        u_overdue, _ = self._make_tech("tech_overdue_old")
        self._make_wo("Past Due Repair", status_val="ASSIGNED", assignee=u_overdue, dur_mins=60, deadline_hours=-2)

        wo_new = self._make_wo("New Pump Fix", dur_mins=45, deadline_hours=10)
        preview = HungarianAssignmentService.preview(self.tenant_a, [wo_new.id], current_time=self.now)
        self.assertEqual(preview["assignmentsCount"], 0)
        self.assertEqual(preview["unassignedCount"], 1)
        self.assertGreaterEqual(preview["costMatrix"][0][0], BIG_M / 2.0)

    # Kết quả cần kiểm tra: cost_4h > cost_20m + 20.0.
    def test_04_duration_weighted_backlog_4h_vs_20m(self):
        """Case 4: Two techs both holding 1 ASSIGNED WO (4h vs 20m) — 20m tech has much lower cost & wins."""
        u_4h, _ = self._make_tech("tech_4h", monthly_hours=10.0)
        u_20m, _ = self._make_tech("tech_20m", monthly_hours=10.0)
        self._make_wo("Long Overhaul 4h", status_val="ASSIGNED", assignee=u_4h, dur_mins=240, deadline_hours=24)
        self._make_wo("Quick Inspect 20m", status_val="ASSIGNED", assignee=u_20m, dur_mins=20, deadline_hours=24)

        wo_new = self._make_wo("Sensor Swap", dur_mins=45, deadline_hours=12)
        preview = HungarianAssignmentService.preview(self.tenant_a, [wo_new.id], current_time=self.now)
        self.assertEqual(preview["assignmentsCount"], 1)
        self.assertEqual(preview["assignments"][0]["technicianId"], str(u_20m.id))

        names = preview["matrixHeader"]["technicians"]
        cost_4h = preview["costMatrix"][names.index("tech_4h")][0]
        cost_20m = preview["costMatrix"][names.index("tech_20m")][0]
        self.assertGreater(cost_4h, cost_20m + 20.0)

    # Kết quả cần kiểm tra: str(u_leave.id) nằm ngoài tech_ids_in_pool.
    def test_05_off_and_leave_schedule_exclusion_local_date(self):
        """Case 5: Technician scheduled OFF or LEAVE on local VN date is excluded cleanly."""
        local_today = timezone.localtime(self.now).date()
        u_off, _ = self._make_tech("tech_off")
        u_leave, _ = self._make_tech("tech_leave")
        u_work, _ = self._make_tech("tech_on_duty")

        TechnicianSchedule.objects.create(tenant=self.tenant_a, user=u_off, work_date=local_today, status="OFF")
        TechnicianSchedule.objects.create(tenant=self.tenant_a, user=u_leave, work_date=local_today, status="LEAVE")

        wo = self._make_wo("Daily Task")
        preview = HungarianAssignmentService.preview(self.tenant_a, [wo.id], current_time=self.now)
        self.assertEqual(preview["assignmentsCount"], 1)
        self.assertEqual(preview["assignments"][0]["technicianId"], str(u_work.id))
        tech_ids_in_pool = [t["id"] for t in preview["availableTechnicians"]]
        self.assertNotIn(str(u_off.id), tech_ids_in_pool)
        self.assertNotIn(str(u_leave.id), tech_ids_in_pool)

    # Kết quả cần kiểm tra: preview['costMatrix'][0][0] ≥ BIG_M / 2.0.
    def test_06_shift_remaining_capacity_with_backlog(self):
        """Case 6: Backlog + new WO exceeding remaining shift + 2h overtime limit triggers Big-M exclusion."""
        u_short, _ = self._make_tech("tech_short_shift", hours_left=1.0)
        self._make_wo("Existing 120m", status_val="ASSIGNED", assignee=u_short, dur_mins=120, deadline_hours=12)

        # 2.0h backlog + 1.5h new = 3.5h > 1.0h remaining + 2.0h overtime limit -> BIG_M infeasible!
        wo_90m = self._make_wo("90m Bearing Change", dur_mins=90, deadline_hours=12)
        preview = HungarianAssignmentService.preview(self.tenant_a, [wo_90m.id], current_time=self.now)
        self.assertEqual(preview["assignmentsCount"], 0)
        self.assertEqual(preview["unassignedCount"], 1)
        self.assertGreaterEqual(preview["costMatrix"][0][0], BIG_M / 2.0)

    # Kết quả cần kiểm tra: ValidationError được phát sinh.
    def test_07_expired_user_certification_blocked_in_preview_and_apply(self):
        """Case 7: Missing or expired UserCertification produces Big-M and raises ValidationError on apply."""
        cert_type = CertificationType.objects.create(tenant=self.tenant_a, code="HIGH_VOLT", name="High Voltage")
        u_exp, _ = self._make_tech("tech_cert_exp", certs=["HIGH_VOLT"])
        UserCertification.objects.create(
            tenant=self.tenant_a, user=u_exp, certification_type=cert_type,
            status="EXPIRED", expiry_date=timezone.localtime(self.now).date() - timedelta(days=5)
        )
        wo_hv = self._make_wo("Switchgear Inspect", cert="HIGH_VOLT")

        preview = HungarianAssignmentService.preview(self.tenant_a, [wo_hv.id], current_time=self.now)
        self.assertEqual(preview["assignmentsCount"], 0)
        self.assertGreaterEqual(preview["costMatrix"][0][0], BIG_M / 2.0)

        with self.assertRaises(ValidationError):
            HungarianAssignmentService.apply(
                self.tenant_a,
                [{"workOrderId": str(wo_hv.id), "technicianId": str(u_exp.id), "slotRole": "SOLO"}],
                current_user=self.dispatcher,
                current_time=self.now
            )

    # Kết quả cần kiểm tra: ValidationError được phát sinh.
    def test_08_apply_revalidates_overload_and_schedule_concurrency(self):
        """Case 8: Concurrent ASSIGNED backlog added after preview is caught and blocked at apply()."""
        u1, _ = self._make_tech("tech_race", hours_left=4.0)
        wo_emerg = self._make_wo("Urgent Seal Leak", dur_mins=120, deadline_hours=3.0)

        preview = HungarianAssignmentService.preview(self.tenant_a, [wo_emerg.id], current_time=self.now)
        self.assertEqual(preview["assignmentsCount"], 1)

        # Concurrently another manager gives u1 a 3.5h urgent WO!
        self._make_wo("Concurrent Heavy", status_val="ASSIGNED", assignee=u1, dur_mins=210, deadline_hours=2.5)

        with self.assertRaises(ValidationError):
            HungarianAssignmentService.apply(
                self.tenant_a,
                [{"workOrderId": str(wo_emerg.id), "technicianId": str(u1.id), "slotRole": "SOLO"}],
                current_user=self.dispatcher,
                current_time=self.now
            )
        wo_emerg.refresh_from_db()
        self.assertEqual(wo_emerg.status, "CREATED")

    # Kết quả cần kiểm tra: ValidationError được phát sinh.
    def test_09_multi_tenant_isolation(self):
        """Case 9: Tenant B's WOs and technicians never cross into Tenant A preview or apply."""
        u_a, _ = self._make_tech("tech_t_a")
        u_b, _ = self._make_tech("tech_t_b", tenant=self.tenant_b)
        wo_b = self._make_wo("Tenant B Motor", tenant=self.tenant_b)

        preview_a = HungarianAssignmentService.preview(self.tenant_a, current_time=self.now)
        self.assertEqual(preview_a["assignmentsCount"], 0)

        with self.assertRaises(ValidationError):
            HungarianAssignmentService.apply(
                self.tenant_a,
                [{"workOrderId": str(wo_b.id), "technicianId": str(u_a.id), "slotRole": "SOLO"}],
                current_time=self.now
            )

    # Kết quả cần kiểm tra: preview['costMatrix'][0][0] ≥ BIG_M / 2.0.
    def test_10_ended_day_shift_does_not_roll_to_tomorrow(self):
        """Case 10: Already-ended daytime shift template today does NOT pretend shift ends tomorrow."""
        from zoneinfo import ZoneInfo
        vn_tz = ZoneInfo("Asia/Ho_Chi_Minh")
        fixed_now = self.now.astimezone(vn_tz).replace(hour=16, minute=30, second=0, microsecond=0)
        local_today = fixed_now.date()

        shift_morning = ShiftTemplate.objects.create(
            tenant=self.tenant_a, code="S_MORNING", name="Ca Sang 06-14",
            start_time=time(6, 0), end_time=time(14, 0), is_overnight=False, is_active=True
        )
        u_ended, prof_ended = self._make_tech("tech_ended_shift", hours_left=None)
        prof_ended.shift_end_time = None
        prof_ended.save()
        TechnicianSchedule.objects.create(
            tenant=self.tenant_a, user=u_ended, work_date=local_today,
            status="ON_DUTY", shift_template=shift_morning, duty_zone_id="ZONE_1"
        )
        wo = self._make_wo("Afternoon Breakdown", dur_mins=60, deadline_hours=10)
        preview = HungarianAssignmentService.preview(self.tenant_a, [wo.id], current_time=fixed_now)
        self.assertEqual(preview["assignmentsCount"], 0)
        self.assertGreaterEqual(preview["costMatrix"][0][0], BIG_M / 2.0)
