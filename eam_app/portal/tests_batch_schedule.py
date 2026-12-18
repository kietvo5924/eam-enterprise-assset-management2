# Kiểm thử cổng quản lý.
"""
Comprehensive Test Suite for Batch Technician Shift Scheduling (Section 7.3)
and Availability / Workflow Consistency across Assign, Start, Hold, Complete.
Covers all 13 batch roster scenarios + status consistency.
"""
import json
from datetime import date, time, timedelta
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from django.contrib.auth import get_user_model

from core.models import Tenant
from core.tenant_context import clear_current_tenant
from users.models import (
    Role, Permission, TechnicianProfile, ShiftTemplate, TechnicianSchedule
)
from assets.models import Asset, Location
from workorders.models import WorkOrder
from workorders.services import WorkOrderTransitionService

User = get_user_model()


class BatchScheduleAndConsistencyTests(TestCase):
    # Chuẩn bị dữ liệu riêng cho mỗi ca kiểm thử.
    def setUp(self):
        clear_current_tenant()
        self.tenant_a = Tenant.objects.create(name="Plant A", tenant_code="BS_A")
        self.tenant_b = Tenant.objects.create(name="Plant B", tenant_code="BS_B")

        perm_user_upd, _ = Permission.objects.get_or_create(id="user:update", defaults={"name": "Update User"})
        perm_wo_exec, _ = Permission.objects.get_or_create(id="work_order:execute", defaults={"name": "Execute WO"})
        perm_wo_read, _ = Permission.objects.get_or_create(id="work_order:read", defaults={"name": "Read WO"})

        role_admin = Role.objects.create(name="TENANT_ADMIN_BS", tenant=self.tenant_a)
        role_admin.permissions.add(perm_user_upd, perm_wo_read)

        role_viewer = Role.objects.create(name="VIEWER_BS", tenant=self.tenant_a)
        role_viewer.permissions.add(perm_wo_read)

        self.role_field_tech = Role.objects.create(name="FIELD_TECH_BS", tenant=self.tenant_a)
        self.role_field_tech.permissions.add(perm_wo_exec)

        self.admin = User.objects.create_user(
            username="bs_admin", email="bs_admin@local", password="Password123!", tenant=self.tenant_a
        )
        self.admin.roles.add(role_admin)

        self.viewer = User.objects.create_user(
            username="bs_viewer", email="bs_viewer@local", password="Password123!", tenant=self.tenant_a
        )
        self.viewer.roles.add(role_viewer)

        self.fp1 = Location.objects.create(tenant=self.tenant_a, code="FP1", name="Xưởng 1", zone_type="FLOORPLAN")
        self.fp2 = Location.objects.create(tenant=self.tenant_a, code="FP2", name="Xưởng 2", zone_type="FLOORPLAN")
        self.zone_fp1 = Location.objects.create(
            tenant=self.tenant_a, code="Z_LINE_1", name="Line 1", zone_type="STANDARD", parent_id=str(self.fp1.id)
        )
        self.zone_fp2 = Location.objects.create(
            tenant=self.tenant_a, code="Z_LINE_2", name="Line 2", zone_type="STANDARD", parent_id=str(self.fp2.id)
        )
        self.asset1 = Asset.objects.create(
            tenant=self.tenant_a, name="Press P1", qr_code="QR-P1", location=self.zone_fp1, zone_id="Z_LINE_1"
        )

        self.tech = User.objects.create_user(
            username="bs_tech1", email="bs_tech1@local", password="Password123!",
            tenant=self.tenant_a
        )
        self.tech.roles.add(self.role_field_tech)
        self.prof = TechnicianProfile.objects.create(
            user=self.tech, tenant=self.tenant_a, floorplan=self.fp1,
            zone_id="Z_LINE_1", availability_status="AVAILABLE", is_on_duty=True
        )

        self.tech_b = User.objects.create_user(
            username="bs_tech_b", email="bs_techb@local", password="Password123!", tenant=self.tenant_b
        )
        TechnicianProfile.objects.create(user=self.tech_b, tenant=self.tenant_b)

        self.s1 = ShiftTemplate.objects.create(
            tenant=self.tenant_a, code="SHIFT_1", name="Ca 1 (06-14)",
            start_time=time(6, 0), end_time=time(14, 0), is_overnight=False, is_active=True
        )
        self.s2 = ShiftTemplate.objects.create(
            tenant=self.tenant_a, code="SHIFT_2", name="Ca 2 (14-22)",
            start_time=time(14, 0), end_time=time(22, 0), is_overnight=False, is_active=True
        )
        self.s3_night = ShiftTemplate.objects.create(
            tenant=self.tenant_a, code="SHIFT_3", name="Ca 3 (22-06)",
            start_time=time(22, 0), end_time=time(6, 0), is_overnight=True, is_active=True
        )
        self.s_inactive = ShiftTemplate.objects.create(
            tenant=self.tenant_a, code="SHIFT_OLD", name="Ca Cu (Da Tat)",
            start_time=time(7, 0), end_time=time(15, 0), is_overnight=False, is_active=False
        )

        self.client = Client()
        self.client.force_login(self.admin)
        session = self.client.session
        session["tenant_id"] = str(self.tenant_a.id)
        session.save()

        self.preview_url = reverse("portal_schedules_batch_preview_api")
        self.save_url = reverse("portal_schedules_batch_save_api")

    # Dọn tài nguyên sau từng ca kiểm thử.
    def tearDown(self):
        clear_current_tenant()

    # Gửi yêu cầu thử nghiệm.
    def _post(self, url, data):
        return self.client.post(url, data=json.dumps(data), content_type="application/json")

    # Kết quả cần kiểm tra: s_resp.json()['created_count'] = 5.
    def test_01_week_mode_a_repeat_shift_mon_to_fri(self):
        """Case 1: Mode A repeats Shift 1 Mon-Fri for 1 week cleanly (5 days)."""
        mon = date(2026, 12, 7)
        sun = date(2026, 12, 13)
        payload = {
            "user_id": str(self.tech.id),
            "start_date": mon.isoformat(),
            "end_date": sun.isoformat(),
            "mode": "REPEAT_SHIFT",
            "weekdays": [0, 1, 2, 3, 4],
            "status": "ON_DUTY",
            "shift_template_id": str(self.s1.id),
            "duty_zone_id": "Z_LINE_1",
        }
        p_resp = self._post(self.preview_url, payload)
        self.assertEqual(p_resp.status_code, 200)
        p_data = p_resp.json()["data"]
        self.assertTrue(p_data["can_save"])
        self.assertEqual(p_data["summary"]["create_count"], 5)

        s_resp = self._post(self.save_url, payload)
        self.assertEqual(s_resp.status_code, 200)
        self.assertEqual(s_resp.json()["created_count"], 5)
        self.assertEqual(
            TechnicianSchedule.objects.filter(tenant=self.tenant_a, user=self.tech, work_date__range=(mon, sun)).count(),
            5
        )

    # Kết quả cần kiểm tra: s_resp.json()['created_count'] = expected_workdays.
    def test_02_full_month_mode_a_scheduling(self):
        """Case 2: 31-day month scheduling (Dec 2026) persists exact working weekdays cleanly."""
        payload = {
            "user_id": str(self.tech.id),
            "start_date": "2026-12-01",
            "end_date": "2026-12-31",
            "mode": "REPEAT_SHIFT",
            "weekdays": [0, 1, 2, 3, 4],
            "status": "ON_DUTY",
            "shift_template_id": str(self.s2.id),
            "duty_zone_id": "Z_LINE_1",
        }
        s_resp = self._post(self.save_url, payload)
        self.assertEqual(s_resp.status_code, 200)
        expected_workdays = sum(1 for d in range(1, 32) if date(2026, 12, d).weekday() < 5)
        self.assertEqual(s_resp.json()["created_count"], expected_workdays)
        self.assertEqual(
            TechnicianSchedule.objects.filter(
                tenant=self.tenant_a, user=self.tech, work_date__range=(date(2026, 12, 1), date(2026, 12, 31))
            ).count(),
            expected_workdays
        )

    # Kết quả cần kiểm tra: s_resp.json()['created_count'] = 10.
    def test_03_mode_b_weekly_pattern_across_multiple_weeks(self):
        """Case 3: Mode B heterogeneous weekly pattern (Mon/Tue S1, Wed/Thu S2, Fri OFF) across 2 weeks."""
        payload = {
            "user_id": str(self.tech.id),
            "start_date": "2026-12-07",
            "end_date": "2026-12-20",
            "mode": "WEEKLY_PATTERN",
            "weekly_pattern": {
                "0": {"enabled": True, "status": "ON_DUTY", "shift_template_id": str(self.s1.id), "duty_zone_id": "Z_LINE_1"},
                "1": {"enabled": True, "status": "ON_DUTY", "shift_template_id": str(self.s1.id), "duty_zone_id": "Z_LINE_1"},
                "2": {"enabled": True, "status": "ON_DUTY", "shift_template_id": str(self.s2.id), "duty_zone_id": "Z_LINE_1"},
                "3": {"enabled": True, "status": "ON_DUTY", "shift_template_id": str(self.s2.id), "duty_zone_id": "Z_LINE_1"},
                "4": {"enabled": True, "status": "OFF"},
            }
        }
        s_resp = self._post(self.save_url, payload)
        self.assertEqual(s_resp.status_code, 200)
        self.assertEqual(s_resp.json()["created_count"], 10)
        self.assertEqual(TechnicianSchedule.objects.get(user=self.tech, work_date=date(2026, 12, 7)).shift_template, self.s1)
        self.assertEqual(TechnicianSchedule.objects.get(user=self.tech, work_date=date(2026, 12, 9)).shift_template, self.s2)
        self.assertEqual(TechnicianSchedule.objects.get(user=self.tech, work_date=date(2026, 12, 11)).status, "OFF")

    # Kết quả cần kiểm tra: body['skipped_count'] = 3.
    def test_04_skip_existing_preserves_leave_off_and_old_shift(self):
        """Case 4: SKIP_EXISTING preserves existing ON_DUTY, OFF, and LEAVE rows untouched."""
        TechnicianSchedule.objects.create(tenant=self.tenant_a, user=self.tech, work_date=date(2026, 12, 7), status="LEAVE")
        TechnicianSchedule.objects.create(tenant=self.tenant_a, user=self.tech, work_date=date(2026, 12, 8), status="OFF")
        TechnicianSchedule.objects.create(tenant=self.tenant_a, user=self.tech, work_date=date(2026, 12, 9), status="ON_DUTY", shift_template=self.s2, duty_zone_id="Z_LINE_1")

        payload = {
            "user_id": str(self.tech.id),
            "start_date": "2026-12-07",
            "end_date": "2026-12-11",
            "mode": "REPEAT_SHIFT",
            "weekdays": [0, 1, 2, 3, 4],
            "status": "ON_DUTY",
            "shift_template_id": str(self.s1.id),
            "duty_zone_id": "Z_LINE_1",
            "conflict_policy": "SKIP_EXISTING",
        }
        s_resp = self._post(self.save_url, payload)
        self.assertEqual(s_resp.status_code, 200)
        body = s_resp.json()
        self.assertEqual(body["created_count"], 2)
        self.assertEqual(body["skipped_count"], 3)
        self.assertEqual(TechnicianSchedule.objects.get(user=self.tech, work_date=date(2026, 12, 7)).status, "LEAVE")
        self.assertEqual(TechnicianSchedule.objects.get(user=self.tech, work_date=date(2026, 12, 9)).shift_template, self.s2)

    # Kết quả cần kiểm tra: ok_save.json()['updated_count'] = 1.
    def test_05_overwrite_requires_explicit_confirmation(self):
        """Case 5: OVERWRITE_CONFIRMED only overwrites dates explicitly listed in confirmed_overwrite_dates."""
        TechnicianSchedule.objects.create(tenant=self.tenant_a, user=self.tech, work_date=date(2026, 12, 7), status="LEAVE")
        TechnicianSchedule.objects.create(tenant=self.tenant_a, user=self.tech, work_date=date(2026, 12, 8), status="OFF")

        base_payload = {
            "user_id": str(self.tech.id),
            "start_date": "2026-12-07",
            "end_date": "2026-12-08",
            "mode": "REPEAT_SHIFT",
            "weekdays": [0, 1],
            "status": "ON_DUTY",
            "shift_template_id": str(self.s1.id),
            "duty_zone_id": "Z_LINE_1",
            "conflict_policy": "OVERWRITE_CONFIRMED",
        }
        # Without confirmation -> nothing savable -> 400
        bad_save = self._post(self.save_url, {**base_payload, "confirmed_overwrite_dates": []})
        self.assertEqual(bad_save.status_code, 400)

        # Confirm only Dec 8 (keep Dec 7 LEAVE intact)
        ok_save = self._post(self.save_url, {**base_payload, "confirmed_overwrite_dates": ["2026-12-08"]})
        self.assertEqual(ok_save.status_code, 200)
        self.assertEqual(ok_save.json()["updated_count"], 1)
        self.assertEqual(TechnicianSchedule.objects.get(user=self.tech, work_date=date(2026, 12, 7)).status, "LEAVE")
        self.assertEqual(TechnicianSchedule.objects.get(user=self.tech, work_date=date(2026, 12, 8)).shift_template, self.s1)

    # Kết quả cần kiểm tra: TechnicianSchedule.objects.filter(user=self.tech).count() = 0.
    def test_06_07_08_duty_zone_floorplan_and_inactive_shift_validation(self):
        """Cases 6, 7, 8: Rejects missing zone, wrong-floorplan zone, and inactive shift template."""
        # Case 6: Missing duty zone
        r6 = self._post(self.save_url, {
            "user_id": str(self.tech.id), "start_date": "2026-12-07", "end_date": "2026-12-07",
            "mode": "REPEAT_SHIFT", "weekdays": [0], "status": "ON_DUTY",
            "shift_template_id": str(self.s1.id), "duty_zone_id": ""
        })
        self.assertEqual(r6.status_code, 400)

        # Case 7: Zone belonging to Floorplan 2
        r7 = self._post(self.save_url, {
            "user_id": str(self.tech.id), "start_date": "2026-12-07", "end_date": "2026-12-07",
            "mode": "REPEAT_SHIFT", "weekdays": [0], "status": "ON_DUTY",
            "shift_template_id": str(self.s1.id), "duty_zone_id": "Z_LINE_2"
        })
        self.assertEqual(r7.status_code, 400)

        # Case 8: Disabled ShiftTemplate
        r8 = self._post(self.save_url, {
            "user_id": str(self.tech.id), "start_date": "2026-12-07", "end_date": "2026-12-07",
            "mode": "REPEAT_SHIFT", "weekdays": [0], "status": "ON_DUTY",
            "shift_template_id": str(self.s_inactive.id), "duty_zone_id": "Z_LINE_1"
        })
        self.assertEqual(r8.status_code, 400)
        self.assertEqual(TechnicianSchedule.objects.filter(user=self.tech).count(), 0)

    # Kết quả cần kiểm tra: night_ok.json()['created_count'] = 2.
    def test_09_overnight_clash_blocked_and_consecutive_night_allowed(self):
        """Case 9: Overnight Ca 3 (22-06) -> Morning Ca 1 (06-14) blocked; repeating Ca 3 -> Ca 3 (16h rest) allowed."""
        # Overnight on Sunday Dec 6 in DB clashes with Morning Ca 1 on Monday Dec 7!
        TechnicianSchedule.objects.create(
            tenant=self.tenant_a, user=self.tech, work_date=date(2026, 12, 6),
            status="ON_DUTY", shift_template=self.s3_night, duty_zone_id="Z_LINE_1"
        )
        clash_resp = self._post(self.save_url, {
            "user_id": str(self.tech.id), "start_date": "2026-12-07", "end_date": "2026-12-08",
            "mode": "REPEAT_SHIFT", "weekdays": [0, 1], "status": "ON_DUTY",
            "shift_template_id": str(self.s1.id), "duty_zone_id": "Z_LINE_1"
        })
        self.assertEqual(clash_resp.status_code, 400)
        self.assertEqual(TechnicianSchedule.objects.filter(user=self.tech, work_date=date(2026, 12, 8)).count(), 0)

        # Repeating Ca 3 (22-06) -> Ca 3 (22-06 next day) gives 16h rest -> valid!
        night_ok = self._post(self.save_url, {
            "user_id": str(self.tech.id), "start_date": "2026-12-07", "end_date": "2026-12-08",
            "mode": "REPEAT_SHIFT", "weekdays": [0, 1], "status": "ON_DUTY",
            "shift_template_id": str(self.s3_night.id), "duty_zone_id": "Z_LINE_1"
        })
        self.assertEqual(night_ok.status_code, 200)
        self.assertEqual(night_ok.json()["created_count"], 2)

    # Kết quả cần kiểm tra: rbac_resp.status_code = 403.
    def test_10_11_permissions_and_tenant_isolation(self):
        """Cases 10 & 11: RBAC user:update enforced (403) and cross-tenant technician blocked (404)."""
        # Tenant B tech rejected by Tenant A admin
        cross_resp = self._post(self.save_url, {
            "user_id": str(self.tech_b.id), "start_date": "2026-12-07", "end_date": "2026-12-08",
            "mode": "REPEAT_SHIFT", "weekdays": [0, 1], "status": "OFF"
        })
        self.assertEqual(cross_resp.status_code, 404)

        # Viewer without user:update gets 403
        self.client.force_login(self.viewer)
        s = self.client.session
        s["tenant_id"] = str(self.tenant_a.id)
        s.save()
        rbac_resp = self._post(self.preview_url, {
            "user_id": str(self.tech.id), "start_date": "2026-12-07", "end_date": "2026-12-08",
            "mode": "REPEAT_SHIFT", "weekdays": [0], "status": "OFF"
        })
        self.assertEqual(rbac_resp.status_code, 403)

    # Kết quả cần kiểm tra: TechnicianSchedule.objects.filter(user=self.tech).count() = 0.
    def test_12_atomic_rollback_on_partial_invalid_days(self):
        """Case 12: When 1 weekday in Mode B is invalid, ZERO rows across the entire batch are persisted."""
        payload = {
            "user_id": str(self.tech.id),
            "start_date": "2026-12-07",
            "end_date": "2026-12-18",
            "mode": "WEEKLY_PATTERN",
            "weekly_pattern": {
                "0": {"enabled": True, "status": "ON_DUTY", "shift_template_id": str(self.s1.id), "duty_zone_id": "Z_LINE_1"},
                "1": {"enabled": True, "status": "ON_DUTY", "shift_template_id": str(self.s1.id), "duty_zone_id": "Z_LINE_1"},
                # Friday missing required duty zone!
                "4": {"enabled": True, "status": "ON_DUTY", "shift_template_id": str(self.s1.id), "duty_zone_id": ""},
            }
        }
        resp = self._post(self.save_url, payload)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(TechnicianSchedule.objects.filter(user=self.tech).count(), 0)

    # Kết quả cần kiểm tra: self.prof.availability_status = 'AVAILABLE'.
    def test_13_end_to_end_availability_status_consistency(self):
        """Case 13: Batch schedule today + multi-WO IN_PROGRESS completion keeps BUSY vs AVAILABLE accurate."""
        local_today = timezone.localtime(timezone.now()).date()
        wo1 = WorkOrder.objects.create(tenant=self.tenant_a, asset=self.asset1, title="WO 1", status="IN_PROGRESS", assigned_to=self.tech)
        wo2 = WorkOrder.objects.create(tenant=self.tenant_a, asset=self.asset1, title="WO 2", status="IN_PROGRESS", assigned_to=self.tech)
        self.prof.availability_status = "BUSY"
        self.prof.save()

        # Scheduling today ON_DUTY must NOT wipe BUSY while wo1/wo2 are IN_PROGRESS!
        resp = self._post(self.save_url, {
            "user_id": str(self.tech.id),
            "start_date": local_today.isoformat(),
            "end_date": (local_today + timedelta(days=2)).isoformat(),
            "mode": "REPEAT_SHIFT",
            "weekdays": [local_today.weekday(), (local_today + timedelta(days=1)).weekday()],
            "status": "ON_DUTY",
            "shift_template_id": str(self.s1.id),
            "duty_zone_id": "Z_LINE_1",
        })
        self.assertEqual(resp.status_code, 200)
        self.prof.refresh_from_db()
        self.assertEqual(self.prof.availability_status, "BUSY")

        # Complete wo1 while wo2 still IN_PROGRESS -> stays BUSY!
        wo1.status = "COMPLETED"
        wo1.save()
        WorkOrderTransitionService._position_technician_on_complete(wo1, self.tech, timezone.now())
        self.prof.refresh_from_db()
        self.assertEqual(self.prof.availability_status, "BUSY")

        # Complete final wo2 -> now becomes AVAILABLE!
        wo2.status = "COMPLETED"
        wo2.save()
        WorkOrderTransitionService._position_technician_on_complete(wo2, self.tech, timezone.now())
        self.prof.refresh_from_db()
        self.assertEqual(self.prof.availability_status, "AVAILABLE")

    # Kết quả cần kiểm tra: self.prof.availability_status = 'BUSY'.
    def test_14_admin_start_wo_syncs_assigned_tech_busy(self):
        """Regression: Admin/Supervisor starting an ASSIGNED WO via portal_work_orders PUT sets assignee BUSY."""
        perm_wo_upd, _ = Permission.objects.get_or_create(id="work_order:update", defaults={"name": "Update WO"})
        perm_wo_exec, _ = Permission.objects.get_or_create(id="work_order:execute", defaults={"name": "Execute WO"})
        self.admin.roles.first().permissions.add(perm_wo_upd, perm_wo_exec)

        wo = WorkOrder.objects.create(
            tenant=self.tenant_a,
            asset=self.asset1,
            title="Admin Start Sync Test",
            status="ASSIGNED",
            assigned_to=self.tech,
        )
        self.prof.availability_status = "AVAILABLE"
        self.prof.save()

        resp = self.client.put(
            "/portal/work-orders/",
            data=json.dumps({"id": str(wo.id), "status": "IN_PROGRESS"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json().get("success"))
        wo.refresh_from_db()
        self.prof.refresh_from_db()
        self.assertEqual(wo.status, "IN_PROGRESS")
        self.assertEqual(self.prof.availability_status, "BUSY")
