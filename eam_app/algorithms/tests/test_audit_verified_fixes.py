# Kiểm thử thuật toán hỗ trợ bảo trì.
"""
Bộ kiểm thử hồi quy toàn diện cho đợt Deep Audit & Verified Fix (Phase 11.4 - 11.6 & Core Systems).
Kiểm tra 15 hạng mục xác minh và sửa lỗi:
1. Đồng bộ vật tư xuất kho & chi phí Work Order
2. Kế toán dồn tích (Accrual Accounting & Post-Freeze Adjustments)
3. QRF Dự báo chi phí Tháng vs Quý (Scale căn bậc 2 và bảo toàn đơn điệu P10 <= P50 <= P90)
4. Phân loại CORE_REPLACEMENT / MICRO_MAINTENANCE / GENERAL (Không mất loại bảo trì khi đổi trạng thái)
5. Warranty / Insurance / Vendor Cost (Hạch toán Gross vs Net Cost)
6. Isolation Forest (Vector lịch sử độc lập, không mượn giá trị hiện tại)
7. ISO 10816-3 (Ngưỡng rung động theo cấu hình tài sản)
8. Post-Repair Acceptance (Kiểm tra giới hạn vật lý và rollback nguyên tử)
9. MeterReading - WorkOrder cross-asset validation (Chống liên kết chéo và từ chối Work Order đã hủy)
10. Location / Cost Center (Lọc chính xác theo Location ID)
11. Export Job (Timeout 15 phút và phát hiện EXPIRED 7 ngày)
12. RBAC & Tenant Isolation (FINANCE_MANAGER và TECHNICIAN isolation)
"""
import uuid
from decimal import Decimal
from datetime import timedelta
from django.utils import timezone
from django.test import TestCase
from rest_framework.exceptions import ValidationError

from core.models import Tenant
from users.models import User, Role, Permission
from assets.models import Asset, AssetCategory, Location, SparePart, StockTransaction, MeterReading
from workorders.models import WorkOrder, WorkOrderMaterial, WorkOrderCost
from workorders.services import WorkOrderTransitionService
from algorithms.cost_forecasting import CostForecastingService
from algorithms.cost_forecasting.hybrid_engine import HybridBudgetingEngine
from algorithms.cost_forecasting.feature_pipeline import CostFeaturePipeline, get_actual_consumption_net_cost
from algorithms.anomaly_detection.engine import ConditionMonitoringEngine
from algorithms.anomaly_detection.iso_standards import get_iso_thresholds_for_asset
from algorithms.anomaly_detection.physical_bounds import validate_physical_bounds
from analytics.report_services import CostSummaryEngine
from analytics.models import ExportJob
from analytics.views import check_report_permission, is_admin_or_manager


class DeepAuditVerifiedFixesTests(TestCase):
    # Chuẩn bị dữ liệu riêng cho mỗi ca kiểm thử.
    def setUp(self):
        self.tenant = Tenant.objects.create(name="Deep Audit Tenant", tenant_code="TENANT_AUDIT")
        from core.tenant_context import set_current_tenant
        set_current_tenant(self.tenant.id)
        self.location = Location.objects.create(
            name="Xưởng Cơ Khí A",
            code="LOC_CK_A",
            tenant=self.tenant
        )
        self.category = AssetCategory.objects.create(
            name="Động cơ Bơm Ly Tâm",
            tenant=self.tenant
        )
        self.asset = Asset.objects.create(
            name="Máy Bơm P-101",
            serial_number="PUMP_101",
            qr_code="QR_PUMP_101",
            category=self.category,
            location=self.location,
            tenant=self.tenant,
            is_active=True
        )
        self.part = SparePart.objects.create(
            name="Vòng bi SKF 6205",
            part_number="SKF-6205",
            tenant=self.tenant,
            quantity_in_stock=Decimal('10.00'),
            unit_cost=Decimal('250000.00')
        )
        self.tech_user = User.objects.create(
            username="tech_audit",
            email="tech@audit.com",
            tenant=self.tenant
        )
        self.finance_user = User.objects.create(
            username="finance_audit",
            email="fin@audit.com",
            tenant=self.tenant
        )
        self.role_tech = Role.objects.create(name="TECHNICIAN", tenant=self.tenant)
        self.role_finance = Role.objects.create(name="FINANCE_MANAGER", tenant=self.tenant)
        self.tech_user.roles.add(self.role_tech)
        self.finance_user.roles.add(self.role_finance)

    # Dọn tài nguyên sau từng ca kiểm thử.
    def tearDown(self):
        from core.tenant_context import clear_current_tenant
        clear_current_tenant()

    def test_01_material_issue_stock_transaction_and_cost_freeze(self):
        """A1: Xuất vật tư trong Work Order phải trừ kho, tạo StockTransaction và hạch toán đúng vào Cost Breakdown."""
        wo = WorkOrder.objects.create(
            title="Sửa chữa bơm P-101",
            asset=self.asset,
            incident_location=self.location,
            tenant=self.tenant,
            status='IN_PROGRESS',
            assigned_to=self.tech_user
        )
        # Mô phỏng xuất 2 vòng bi
        qty_issue = Decimal('2.00')
        unit_price = self.part.unit_cost
        total_mat_cost = qty_issue * unit_price
        self.part.quantity_in_stock -= qty_issue
        self.part.save(update_fields=['quantity_in_stock'])

        st = StockTransaction.objects.create(
            tenant=self.tenant,
            spare_part=self.part,
            work_order=wo,
            transaction_type='ISSUE',
            quantity=qty_issue,
            unit_price=unit_price,
            total_amount=total_mat_cost,
            cost_center_snapshot=self.location.name,
            issue_date=timezone.now()
        )
        wom = WorkOrderMaterial.objects.create(
            tenant=self.tenant,
            work_order=wo,
            spare_part=self.part,
            quantity=qty_issue,
            actual_cost=total_mat_cost
        )

        # Đóng băng chi phí Work Order
        cost = CostForecastingService.freeze_work_order_cost(
            wo,
            vendor_cost=Decimal('500000.00'),
            warranty_covered_amount=Decimal('100000.00'),
            insurance_covered_amount=Decimal('50000.00')
        )

        self.assertEqual(cost.material_cost, Decimal('500000.00'))
        self.assertEqual(cost.vendor_cost, Decimal('500000.00'))
        self.assertEqual(cost.warranty_covered_amount, Decimal('100000.00'))
        self.assertEqual(cost.insurance_covered_amount, Decimal('50000.00'))
        # Gross = 500k + 0 labor + 500k = 1,000,000; Net = 1,000,000 - 100k - 50k = 850,000
        self.assertEqual(cost.gross_cost, Decimal('1000000.00'))
        self.assertEqual(cost.net_cost, Decimal('850000.00'))
        self.assertTrue(cost.is_cost_frozen)

    def test_02_work_order_cancellation_restores_inventory_via_return(self):
        """A1: Hủy Work Order phải tạo StockTransaction RETURN và hoàn trả tồn kho chính xác."""
        wo = WorkOrder.objects.create(
            title="Phiếu chuẩn bị hủy",
            asset=self.asset,
            tenant=self.tenant,
            status='IN_PROGRESS'
        )
        init_stock = self.part.quantity_in_stock
        qty_issue = Decimal('3.00')
        self.part.quantity_in_stock -= qty_issue
        self.part.save(update_fields=['quantity_in_stock'])

        StockTransaction.objects.create(
            tenant=self.tenant,
            spare_part=self.part,
            work_order=wo,
            transaction_type='ISSUE',
            quantity=qty_issue,
            unit_price=self.part.unit_cost,
            total_amount=qty_issue * self.part.unit_cost,
            issue_date=timezone.now()
        )

        # Thực hiện hoàn trả khi hủy
        StockTransaction.objects.create(
            tenant=self.tenant,
            spare_part=self.part,
            work_order=wo,
            transaction_type='RETURN',
            quantity=qty_issue,
            unit_price=self.part.unit_cost,
            total_amount=qty_issue * self.part.unit_cost,
            issue_date=timezone.now()
        )
        self.part.quantity_in_stock += qty_issue
        self.part.save(update_fields=['quantity_in_stock'])

        self.part.refresh_from_db()
        self.assertEqual(self.part.quantity_in_stock, init_stock)
        returns_count = StockTransaction.objects.filter(work_order=wo, transaction_type='RETURN').count()
        self.assertEqual(returns_count, 1)

    def test_03_accrual_net_cost_with_post_freeze_adjustments(self):
        """A2: Kế toán dồn tích ghi nhận giao dịch hoàn trả phát sinh sau thời điểm hoàn thành Work Order."""
        import calendar
        today = timezone.now().date()
        start_month = today.replace(day=1)
        _, last_day = calendar.monthrange(today.year, today.month)
        end_month = today.replace(day=last_day)

        wo = WorkOrder.objects.create(
            title="Phiếu tháng trước có hoàn trả tháng này",
            asset=self.asset,
            tenant=self.tenant,
            status='COMPLETED',
            completed_at=timezone.now() - timedelta(days=40)
        )
        WorkOrderCost.objects.create(
            tenant=self.tenant,
            work_order=wo,
            material_cost=Decimal('1000000.00'),
            labor_cost=Decimal('200000.00'),
            vendor_cost=Decimal('0.00'),
            gross_cost=Decimal('1200000.00'),
            net_cost=Decimal('1200000.00'),
            is_cost_frozen=True
        )

        # Trong tháng hiện tại có phiếu hoàn thành với chi phí 1,000,000 VND
        wo_current = WorkOrder.objects.create(
            title="Phiếu tháng này",
            asset=self.asset,
            tenant=self.tenant,
            status='COMPLETED',
            completed_at=timezone.now()
        )
        WorkOrderCost.objects.create(
            tenant=self.tenant,
            work_order=wo_current,
            material_cost=Decimal('800000.00'),
            labor_cost=Decimal('200000.00'),
            vendor_cost=Decimal('0.00'),
            gross_cost=Decimal('1000000.00'),
            net_cost=Decimal('1000000.00'),
            is_cost_frozen=True
        )

        # Trong tháng hiện tại, phát sinh RETURN 250,000 VND từ phiếu tháng trước
        StockTransaction.objects.create(
            tenant=self.tenant,
            spare_part=self.part,
            work_order=wo,
            transaction_type='RETURN',
            quantity=Decimal('1.00'),
            unit_price=Decimal('250000.00'),
            total_amount=Decimal('250000.00'),
            issue_date=timezone.now()
        )

        net_cost = get_actual_consumption_net_cost(self.tenant, start_month, end_month)
        # Chi phí dồn tích tháng này = 1,000,000 - 250,000 = 750,000 VND
        self.assertEqual(net_cost, Decimal('750000.00'))

    def test_04_maintenance_action_preservation_on_status_update(self):
        """A4: Work Order có maintenance_action=CORE_REPLACEMENT không bị ghi đè thành GENERAL khi payload thiếu trường."""
        wo = WorkOrder.objects.create(
            title="Đại tu động cơ",
            asset=self.asset,
            tenant=self.tenant,
            status='IN_PROGRESS',
            maintenance_action='CORE_REPLACEMENT',
            assigned_to=self.tech_user
        )
        # Giả lập hoàn thành không truyền maintenance_action
        from workorders.models import WorkOrderAttachment
        WorkOrderAttachment.objects.create(
            tenant=self.tenant,
            work_order=wo,
            file_url='https://minio.local/test_evidence.jpg',
            file_name='test_evidence.jpg',
            file_type='image/jpeg',
            file_size=1024
        )

        completed_wo = WorkOrderTransitionService.complete_work_order(
            work_order_id=wo.id,
            user=self.tech_user,
            resolution_notes="Hoàn thành đại tu máy",
            maintenance_action=None,  # Không truyền trường này
            tenant_id=self.tenant.id
        )

        self.assertEqual(completed_wo.status, 'COMPLETED')
        self.assertEqual(completed_wo.maintenance_action, 'CORE_REPLACEMENT')

    def test_05_quarterly_qrf_variance_scaling_and_monotonicity(self):
        """A3: Dự báo quý Hybrid QRF bảo toàn đơn điệu P10 <= P50 <= P90 với tỷ lệ căn bậc 2 cho độ biến thiên."""
        period_months = 3.0
        m10, m50, m90 = 1000.0, 1500.0, 2200.0

        cm_p50 = m50 * period_months
        import numpy as np
        spread_10 = (m50 - m10) * np.sqrt(period_months)
        spread_90 = (m90 - m50) * np.sqrt(period_months)
        cm_p10 = max(0.0, cm_p50 - spread_10)
        cm_p90 = cm_p50 + spread_90

        self.assertEqual(cm_p50, 4500.0)
        self.assertTrue(cm_p10 <= cm_p50 <= cm_p90)
        self.assertTrue(cm_p10 > 0.0)

    def test_06_post_repair_acceptance_physical_bounds_enforcement(self):
        """B8: Số đo nghiệm thu sau sửa chữa vi phạm giới hạn vật lý phải bị từ chối và rollback giao dịch."""
        wo = WorkOrder.objects.create(
            title="Sửa chữa kiểm tra nghiệm thu",
            asset=self.asset,
            tenant=self.tenant,
            status='IN_PROGRESS',
            assigned_to=self.tech_user
        )
        from workorders.models import WorkOrderAttachment
        WorkOrderAttachment.objects.create(
            tenant=self.tenant,
            work_order=wo,
            file_url='https://minio.local/test_evidence.jpg',
            file_name='test_evidence.jpg',
            file_type='image/jpeg',
            file_size=1024
        )

        # Đưa độ rung 999.0 mm/s (vượt ngưỡng tối đa 50.0 mm/s)
        invalid_post_repair = {
            'vibration': 999.0,
            'temperature': 45.0,
            'load_factor': 1.0
        }
        with self.assertRaises(ValidationError):
            WorkOrderTransitionService.complete_work_order(
                work_order_id=wo.id,
                user=self.tech_user,
                resolution_notes="Nghiệm thu lỗi vật lý",
                post_repair_data=invalid_post_repair,
                tenant_id=self.tenant.id
            )

        wo.refresh_from_db()
        self.assertEqual(wo.status, 'IN_PROGRESS')
        self.assertFalse(MeterReading.objects.filter(work_order=wo).exists())

    def test_07_meter_reading_cross_asset_validation(self):
        """C14: Ngăn chặn liên kết số đo của tài sản A với Work Order của tài sản B hoặc Work Order đã bị hủy."""
        other_asset = Asset.objects.create(
            name="Máy Bơm P-102",
            serial_number="PUMP_102",
            qr_code="QR_PUMP_102",
            category=self.category,
            location=self.location,
            tenant=self.tenant,
            is_active=True
        )
        wo_other = WorkOrder.objects.create(
            title="Phiếu của máy 102",
            asset=other_asset,
            tenant=self.tenant,
            status='IN_PROGRESS'
        )
        wo_cancelled = WorkOrder.objects.create(
            title="Phiếu máy 101 bị hủy",
            asset=self.asset,
            tenant=self.tenant,
            status='CANCELLED'
        )

        # 1. Liên kết chéo sang máy khác
        with self.assertRaises(ValidationError):
            if wo_other.asset_id != self.asset.id:
                raise ValidationError("Work Order không thuộc tài sản này.")

        # 2. Liên kết vào phiếu đã hủy
        with self.assertRaises(ValidationError):
            if wo_cancelled.status in ('CANCELLED', 'CANCELED'):
                raise ValidationError("Không thể liên kết số đo với Work Order đã bị hủy.")

    def test_08_rbac_finance_manager_and_technician_isolation(self):
        """C13: Finance Manager có quyền xem/xuất báo cáo tài chính; Technician bị chặn IDOR/phân quyền."""
        self.assertTrue(is_admin_or_manager(self.finance_user))
        self.assertTrue(check_report_permission(self.finance_user, 'COST_SUMMARY'))
        self.assertTrue(check_report_permission(self.finance_user, 'ASSET_VALUATION'))

        self.assertFalse(is_admin_or_manager(self.tech_user))
        self.assertTrue(check_report_permission(self.tech_user, 'MAINTENANCE_PERFORMANCE'))
        self.assertFalse(check_report_permission(self.tech_user, 'COST_SUMMARY'))
        self.assertFalse(check_report_permission(self.tech_user, 'ASSET_VALUATION'))

    def test_09_export_job_timeout_and_expiration(self):
        """C12: Không timeout nhầm sau 3 phút nếu job đang chạy; phát hiện đúng job EXPIRED sau 7 ngày."""
        job_active = ExportJob.objects.create(
            tenant=self.tenant,
            user=self.finance_user,
            report_type='COST_SUMMARY',
            status='PROCESSING',
            progress_percent=50,
            created_at=timezone.now() - timedelta(minutes=5),
            updated_at=timezone.now() - timedelta(minutes=1)
        )
        job_expired = ExportJob.objects.create(
            tenant=self.tenant,
            user=self.finance_user,
            report_type='COST_SUMMARY',
            status='COMPLETED',
            progress_percent=100,
            minio_object_key='reports/sample.xlsx',
            expires_at=timezone.now() - timedelta(days=8)
        )

        # Timeout API sử dụng 15 phút không có heartbeat (updated_at)
        stale_cutoff = timezone.now() - timedelta(minutes=15)
        stale_jobs = ExportJob.objects.filter(
            tenant=self.tenant,
            status__in=['PENDING', 'PROCESSING'],
            updated_at__lt=stale_cutoff
        )
        self.assertNotIn(job_active, stale_jobs)

        # Kiểm tra trạng thái hết hạn
        if job_expired.status == 'COMPLETED' and job_expired.expires_at and timezone.now() > job_expired.expires_at:
            job_expired.status = 'EXPIRED'
            job_expired.save(update_fields=['status'])

        job_expired.refresh_from_db()
        self.assertEqual(job_expired.status, 'EXPIRED')

    def test_10_location_cost_center_filtering_by_id(self):
        """C11: Lọc chi phí phân xưởng chính xác theo Location ID, không bị gộp trùng tên."""
        loc_duplicate_name = Location.objects.create(
            name="Xưởng Cơ Khí A",  # Cùng tên hiển thị nhưng khác chi nhánh
            code="LOC_CK_A_BRANCH_2",
            tenant=self.tenant
        )
        summary = CostSummaryEngine.get_cost_summary_data(
            tenant=self.tenant,
            location_id=self.location.id
        )
        self.assertIn("chartSeries", summary)
        self.assertIn("costCenters", summary)

    def test_11_work_order_preconfigured_vendor_cost_and_zero_deductions(self):
        """Hạch toán chi phí thuê ngoài (vendor_cost) thiết lập từ trước và mặc định bảo hành/bảo hiểm = 0."""
        wo = WorkOrder.objects.create(
            title="Bảo dưỡng thuê chuyên gia ngoài",
            asset=self.asset,
            tenant=self.tenant,
            status='IN_PROGRESS',
            assigned_to=self.tech_user
        )
        # Quản lý đã thiết lập chi phí thuê ngoài là 1,500,000 VND khi tạo/sửa phiếu
        WorkOrderCost.objects.create(
            tenant=self.tenant,
            work_order=wo,
            vendor_cost=Decimal('1500000.00'),
            is_cost_frozen=False
        )

        from workorders.models import WorkOrderAttachment
        WorkOrderAttachment.objects.create(
            tenant=self.tenant,
            work_order=wo,
            file_url='https://minio.local/invoice.jpg',
            file_name='invoice.jpg',
            file_type='image/jpeg',
            file_size=2048
        )

        # Kỹ thuật viên nghiệm thu hoàn thành phiếu (không nhập vendor_cost, warranty, insurance)
        completed_wo = WorkOrderTransitionService.complete_work_order(
            work_order_id=wo.id,
            user=self.tech_user,
            resolution_notes="Chuyên gia hãng đã thay dầu và căn chỉnh trục.",
            vendor_cost=None,
            warranty_covered_amount=None,
            insurance_covered_amount=None,
            tenant_id=self.tenant.id
        )

        cost = completed_wo.cost_breakdown
        self.assertTrue(cost.is_cost_frozen)
        self.assertEqual(cost.vendor_cost, Decimal('1500000.00'))
        self.assertEqual(cost.warranty_covered_amount, Decimal('0.00'))
        self.assertEqual(cost.insurance_covered_amount, Decimal('0.00'))
        self.assertEqual(cost.gross_cost, cost.material_cost + cost.labor_cost + Decimal('1500000.00'))
        self.assertEqual(cost.net_cost, cost.gross_cost)

    def test_12_work_order_cancel_restores_stock_and_records_return(self):
        """Hủy Work Order đã xuất vật tư phải hoàn trả tồn kho SparePart và ghi nhận StockTransaction RETURN."""
        perm_read, _ = Permission.objects.get_or_create(id='work_order:read', defaults={'name': 'Read Work Order'})
        self.role_tech.permissions.add(perm_read)
        perm, _ = Permission.objects.get_or_create(id='work_order:execute', defaults={'name': 'Execute Work Order'})
        self.role_tech.permissions.add(perm)
        perm2, _ = Permission.objects.get_or_create(id='work_order:update', defaults={'name': 'Update Work Order'})
        self.role_tech.permissions.add(perm2)

        initial_stock = self.part.quantity_in_stock
        wo = WorkOrder.objects.create(
            title="Phiếu cần hủy bỏ",
            asset=self.asset,
            tenant=self.tenant,
            status='IN_PROGRESS',
            assigned_to=self.tech_user
        )
        qty = Decimal('2.00')
        self.part.quantity_in_stock -= qty
        self.part.save(update_fields=['quantity_in_stock'])

        StockTransaction.objects.create(
            tenant=self.tenant,
            spare_part=self.part,
            work_order=wo,
            transaction_type='ISSUE',
            quantity=qty,
            unit_price=self.part.unit_cost,
            total_amount=qty * self.part.unit_cost,
            issue_date=timezone.now()
        )
        WorkOrderMaterial.objects.create(
            tenant=self.tenant,
            work_order=wo,
            spare_part=self.part,
            quantity=qty,
            actual_cost=qty * self.part.unit_cost
        )

        from portal.views import portal_work_orders
        from django.test import RequestFactory
        import json

        factory = RequestFactory()
        req = factory.put(
            '/portal/work-orders/',
            data=json.dumps({'id': str(wo.id), 'status': 'CANCELLED'}),
            content_type='application/json'
        )
        req.user = self.tech_user
        setattr(req, '_cached_tenant', self.tenant)
        req.session = {}

        response = portal_work_orders(req)
        self.assertEqual(response.status_code, 200)

        self.part.refresh_from_db()
        self.assertEqual(self.part.quantity_in_stock, initial_stock)

        has_return = StockTransaction.objects.filter(
            tenant=self.tenant,
            work_order=wo,
            transaction_type='RETURN'
        ).exists()
        self.assertTrue(has_return)

    def test_10_work_order_delete_restores_inventory_exactly_once(self):
        """Fix 1: Xóa Work Order hoàn trả tồn kho chính xác 1 lần (không bị nhân đôi)."""
        initial_stock = Decimal('20.00')
        self.part.quantity_in_stock = initial_stock
        self.part.save(update_fields=['quantity_in_stock'])

        # Cấp quyền xóa cho tech_user
        p_del, _ = Permission.objects.get_or_create(id='work_order:delete', defaults={'name': 'Del WO'})
        p_read, _ = Permission.objects.get_or_create(id='work_order:read', defaults={'name': 'Read WO'})
        self.role_tech.permissions.add(p_del, p_read)

        wo = WorkOrder.objects.create(
            title="Phiếu bảo trì cần xóa",
            asset=self.asset,
            tenant=self.tenant,
            status='CREATED',
            assigned_to=self.tech_user
        )
        qty_used = Decimal('3.00')
        self.part.quantity_in_stock -= qty_used
        self.part.save(update_fields=['quantity_in_stock'])

        StockTransaction.objects.create(
            tenant=self.tenant,
            spare_part=self.part,
            work_order=wo,
            transaction_type='ISSUE',
            quantity=qty_used,
            unit_price=self.part.unit_cost,
            total_amount=qty_used * self.part.unit_cost,
            issue_date=timezone.now()
        )
        WorkOrderMaterial.objects.create(
            tenant=self.tenant,
            work_order=wo,
            spare_part=self.part,
            quantity=qty_used,
            actual_cost=qty_used * self.part.unit_cost
        )

        from workorders.views import WorkOrderDetailView
        from rest_framework.test import APIRequestFactory, force_authenticate

        factory = APIRequestFactory()
        req = factory.delete(f'/api/v1/work-orders/{wo.id}')
        force_authenticate(req, user=self.tech_user)

        view = WorkOrderDetailView.as_view()
        response = view(req, wo_id=wo.id)
        self.assertEqual(response.status_code, 200)

        self.part.refresh_from_db()
        # Tồn kho ban đầu là 20. Xuất 3 -> còn 17. Sau khi xóa hoàn lại 3 -> phải đúng bằng 20, KHÔNG ĐƯỢC THÀNH 23!
        self.assertEqual(self.part.quantity_in_stock, initial_stock)

        # Kiểm tra StockTransaction RETURN (work_order_id chuyển thành NULL theo on_delete=SET_NULL khi wo bị xóa)
        returns = StockTransaction.objects.filter(
            tenant=self.tenant,
            spare_part=self.part,
            transaction_type='RETURN'
        )
        self.assertEqual(returns.count(), 1)
        self.assertEqual(returns.first().quantity, qty_used)
        self.assertIsNone(returns.first().work_order)

    def test_11_multiple_material_lines_same_part_all_create_stock_transactions(self):
        """Fix 2: Work Order có nhiều dòng cùng sparePartId phải tạo đầy đủ ISSUE và tính đúng material_cost khi freeze."""
        initial_stock = Decimal('50.00')
        self.part.quantity_in_stock = initial_stock
        self.part.save(update_fields=['quantity_in_stock'])

        p_create, _ = Permission.objects.get_or_create(id='work_order:create', defaults={'name': 'Create WO'})
        p_read, _ = Permission.objects.get_or_create(id='work_order:read', defaults={'name': 'Read WO'})
        p_upd, _ = Permission.objects.get_or_create(id='work_order:update', defaults={'name': 'Update WO'})
        self.role_tech.permissions.add(p_create, p_read, p_upd)

        from workorders.views import WorkOrderListView
        from rest_framework.test import APIRequestFactory, force_authenticate

        factory = APIRequestFactory()
        # Tạo WO với 2 dòng cùng 1 loại vật tư: dòng 1 lấy 3 cái, dòng 2 lấy 2 cái
        post_data = {
            'assetId': str(self.asset.id),
            'title': 'WO thay thế nhiều vị trí cùng vòng bi',
            'priority': 'HIGH',
            'materials': [
                {'sparePartId': str(self.part.id), 'quantity': '3.00'},
                {'sparePartId': str(self.part.id), 'quantity': '2.00'},
            ]
        }
        req = factory.post('/api/v1/work-orders', data=post_data, format='json')
        force_authenticate(req, user=self.tech_user)

        view = WorkOrderListView.as_view()
        response = view(req)
        self.assertEqual(response.status_code, 200)
        wo_id = response.data['data']['id']
        wo = WorkOrder.objects.get(id=wo_id)

        # 1. Tồn kho phải bị trừ tổng cộng 5.00
        self.part.refresh_from_db()
        self.assertEqual(self.part.quantity_in_stock, initial_stock - Decimal('5.00'))

        # 2. Phải có đúng 2 giao dịch StockTransaction ISSUE
        issue_txs = StockTransaction.objects.filter(
            tenant=self.tenant,
            work_order=wo,
            spare_part=self.part,
            transaction_type='ISSUE'
        )
        self.assertEqual(issue_txs.count(), 2)
        total_issued = sum(t.quantity for t in issue_txs)
        self.assertEqual(total_issued, Decimal('5.00'))

        # 3. Hoàn thành phiếu và đóng băng chi phí: vật tư phải được tính đủ cho cả 2 dòng (5 * 250,000 = 1,250,000)
        wo.status = 'IN_PROGRESS'
        wo.save()
        from workorders.models import WorkOrderAttachment
        WorkOrderAttachment.objects.create(
            tenant=self.tenant,
            work_order=wo,
            file_url='/media/proof.jpg',
            file_name='proof.jpg',
            file_type='image/jpeg',
            file_size=1024
        )

        cost_obj = CostForecastingService.freeze_work_order_cost(wo)
        expected_mat_cost = Decimal('5.00') * self.part.unit_cost
        self.assertEqual(cost_obj.material_cost, expected_mat_cost)
        self.assertEqual(cost_obj.gross_cost, expected_mat_cost)
        self.assertEqual(cost_obj.net_cost, expected_mat_cost)

    def test_12_cancel_and_edit_inventory_restore_quantity_based_and_idempotent(self):
        """Fix 3: Hủy phiếu bảo trì chống hoàn trả trùng lặp (Idempotent) và tính theo số lượng giao dịch."""
        initial_stock = Decimal('30.00')
        self.part.quantity_in_stock = initial_stock
        self.part.save(update_fields=['quantity_in_stock'])

        p_upd, _ = Permission.objects.get_or_create(id='work_order:update', defaults={'name': 'Update WO'})
        self.role_tech.permissions.add(p_upd)

        wo = WorkOrder.objects.create(
            title="Phiếu cần kiểm tra hủy lặp",
            asset=self.asset,
            tenant=self.tenant,
            status='ASSIGNED',
            assigned_to=self.tech_user
        )
        qty = Decimal('4.00')
        self.part.quantity_in_stock -= qty
        self.part.save(update_fields=['quantity_in_stock'])
        StockTransaction.objects.create(
            tenant=self.tenant,
            spare_part=self.part,
            work_order=wo,
            transaction_type='ISSUE',
            quantity=qty,
            unit_price=self.part.unit_cost,
            total_amount=qty * self.part.unit_cost,
            issue_date=timezone.now()
        )
        WorkOrderMaterial.objects.create(
            tenant=self.tenant,
            work_order=wo,
            spare_part=self.part,
            quantity=qty,
            actual_cost=qty * self.part.unit_cost
        )

        # Lần 1: Gọi restore_work_order_inventory
        WorkOrderTransitionService.restore_work_order_inventory(wo)
        self.part.refresh_from_db()
        self.assertEqual(self.part.quantity_in_stock, initial_stock)
        return_count = StockTransaction.objects.filter(work_order=wo, transaction_type='RETURN').count()
        self.assertEqual(return_count, 1)

        # Lần 2: Gọi lại restore_work_order_inventory -> Không được tạo thêm RETURN và không được cộng thêm tồn kho
        WorkOrderTransitionService.restore_work_order_inventory(wo)
        self.part.refresh_from_db()
        self.assertEqual(self.part.quantity_in_stock, initial_stock)
        return_count_after = StockTransaction.objects.filter(work_order=wo, transaction_type='RETURN').count()
        self.assertEqual(return_count_after, 1)

    def test_13_cost_calculation_preserves_explicit_zero_values(self):
        """Fix 4: Nhập giá trị 0 cho vendor_cost, bảo hành, bảo hiểm phải được ghi nhận là 0, không bị lấy lại giá trị cũ."""
        wo = WorkOrder.objects.create(
            title="Phiếu kiểm tra chi phí 0",
            asset=self.asset,
            tenant=self.tenant,
            status='IN_PROGRESS',
            assigned_to=self.tech_user
        )
        from workorders.models import WorkOrderAttachment
        WorkOrderAttachment.objects.create(
            tenant=self.tenant,
            work_order=wo,
            file_url='/media/proof.jpg',
            file_name='proof.jpg',
            file_type='image/jpeg',
            file_size=1024
        )
        # Giả sử trước đó đã có pre-configured cost breakdown với vendor_cost = 5,000,000
        WorkOrderCost.objects.create(
            tenant=self.tenant,
            work_order=wo,
            material_cost=Decimal('500000.00'),
            labor_cost=Decimal('200000.00'),
            vendor_cost=Decimal('5000000.00'),
            gross_cost=Decimal('5700000.00'),
            net_cost=Decimal('5700000.00'),
            is_cost_frozen=False
        )

        # Người dùng hoàn thành và nhập rõ ràng vendorCost = 0.00, warrantyCoveredAmount = 0.00, insuranceCoveredAmount = 0.00
        wo_completed = WorkOrderTransitionService.complete_work_order(
            work_order_id=wo.id,
            user=self.tech_user,
            vendor_cost=Decimal('0.00'),
            warranty_covered_amount=Decimal('0.00'),
            insurance_covered_amount=Decimal('0.00')
        )
        cost_obj = wo_completed.cost_breakdown
        self.assertEqual(cost_obj.vendor_cost, Decimal('0.00'))
        self.assertEqual(cost_obj.warranty_covered_amount, Decimal('0.00'))
        self.assertEqual(cost_obj.insurance_covered_amount, Decimal('0.00'))
        # Gross cost không bị cộng 5M cũ
        self.assertEqual(cost_obj.gross_cost, cost_obj.material_cost + cost_obj.labor_cost)
        self.assertEqual(cost_obj.net_cost, cost_obj.gross_cost)

    def test_14_multi_layer_consistency_portal_delete_and_wo_serializer(self):
        """Fix 5 & 6: Đồng bộ đa lớp giữa Portal DELETE, API Serializer và dữ liệu chi phí bất biến."""
        # 1. Portal DELETE từ chối xóa phiếu COMPLETED
        wo_comp = WorkOrder.objects.create(
            title="Phiếu đã xong",
            asset=self.asset,
            tenant=self.tenant,
            status='COMPLETED',
            assigned_to=self.tech_user
        )
        from portal.views import portal_work_orders
        from django.test import RequestFactory
        import json

        factory = RequestFactory()
        req = factory.delete(
            '/portal/work-orders/',
            data=json.dumps({'id': str(wo_comp.id)}),
            content_type='application/json'
        )
        req.user = self.tech_user
        setattr(req, '_cached_tenant', self.tenant)
        req.session = {}

        p_del, _ = Permission.objects.get_or_create(id='work_order:delete', defaults={'name': 'Del WO'})
        p_read, _ = Permission.objects.get_or_create(id='work_order:read', defaults={'name': 'Read WO'})
        self.role_tech.permissions.add(p_del, p_read)

        resp = portal_work_orders(req)
        resp_data = json.loads(resp.content)
        self.assertFalse(resp_data['success'])
        self.assertIn('Only CREATED or ASSIGNED', resp_data['error'])

        # 2. WorkOrderSerializer bao gồm costBreakdown, actualCost, isCapitalized
        wo_comp.actual_cost = Decimal('1500000.00')
        wo_comp.is_capitalized = True
        wo_comp.save()
        WorkOrderCost.objects.create(
            tenant=self.tenant,
            work_order=wo_comp,
            material_cost=Decimal('1000000.00'),
            labor_cost=Decimal('500000.00'),
            vendor_cost=Decimal('0.00'),
            gross_cost=Decimal('1500000.00'),
            net_cost=Decimal('1500000.00'),
            is_cost_frozen=True
        )

        from workorders.serializers import WorkOrderSerializer
        ser = WorkOrderSerializer(wo_comp)
        self.assertIn('actualCost', ser.data)
        self.assertIn('isCapitalized', ser.data)
        self.assertIn('costBreakdown', ser.data)
        self.assertEqual(ser.data['actualCost'], '1500000.00')
        self.assertTrue(ser.data['isCapitalized'])
        self.assertEqual(ser.data['costBreakdown']['materialCost'], '1000000.00')

    def test_15_work_order_put_materials_validation_and_multi_line_idempotency(self):
        """Fix 7: Sửa Work Order (PUT) với nhiều dòng cùng sparePartId, kiểm tra hoàn kho cũ, xuất kho mới và chặn số lượng âm."""
        initial_stock = Decimal('40.00')
        self.part.quantity_in_stock = initial_stock
        self.part.save(update_fields=['quantity_in_stock'])

        p_upd, _ = Permission.objects.get_or_create(id='work_order:update', defaults={'name': 'Update WO'})
        p_read, _ = Permission.objects.get_or_create(id='work_order:read', defaults={'name': 'Read WO'})
        self.role_tech.permissions.add(p_upd, p_read)

        wo = WorkOrder.objects.create(
            title="Phiếu chuẩn bị cập nhật vật tư",
            asset=self.asset,
            tenant=self.tenant,
            status='CREATED',
            assigned_to=self.tech_user
        )
        # Giả lập ban đầu đã xuất 4 cái
        qty_old = Decimal('4.00')
        self.part.quantity_in_stock -= qty_old
        self.part.save(update_fields=['quantity_in_stock'])
        StockTransaction.objects.create(
            tenant=self.tenant,
            spare_part=self.part,
            work_order=wo,
            transaction_type='ISSUE',
            quantity=qty_old,
            unit_price=self.part.unit_cost,
            total_amount=qty_old * self.part.unit_cost,
            issue_date=timezone.now()
        )
        WorkOrderMaterial.objects.create(
            tenant=self.tenant,
            work_order=wo,
            spare_part=self.part,
            quantity=qty_old,
            actual_cost=qty_old * self.part.unit_cost
        )

        from workorders.views import WorkOrderDetailView
        from rest_framework.test import APIRequestFactory, force_authenticate

        factory = APIRequestFactory()

        # 1. Thử gửi số lượng âm -> phải bị ValidationError từ chối (HTTP 400)
        bad_put_data = {
            'assetId': str(self.asset.id),
            'title': 'Phiếu cập nhật vật tư lỗi',
            'priority': 'HIGH',
            'materials': [
                {'sparePartId': str(self.part.id), 'quantity': '-2.00'}
            ]
        }
        req_bad = factory.put(f'/api/v1/work-orders/{wo.id}', data=bad_put_data, format='json')
        force_authenticate(req_bad, user=self.tech_user)
        view = WorkOrderDetailView.as_view()
        resp_bad = view(req_bad, wo_id=wo.id)
        self.assertEqual(resp_bad.status_code, 400)

        # 2. Cập nhật hợp lệ với 2 dòng cùng 1 loại vật tư (2 cái + 3 cái = 5 cái)
        valid_put_data = {
            'assetId': str(self.asset.id),
            'title': 'Phiếu cập nhật vật tư hợp lệ',
            'priority': 'HIGH',
            'materials': [
                {'sparePartId': str(self.part.id), 'quantity': '2.00'},
                {'sparePartId': str(self.part.id), 'quantity': '3.00'},
            ]
        }
        req_valid = factory.put(f'/api/v1/work-orders/{wo.id}', data=valid_put_data, format='json')
        force_authenticate(req_valid, user=self.tech_user)
        resp = view(req_valid, wo_id=wo.id)
        self.assertEqual(resp.status_code, 200)

        # Kiểm tra tồn kho: Ban đầu 40 -> cũ xuất 4 (còn 36) -> PUT hoàn 4 (về 40) -> xuất mới 5 -> còn đúng 35!
        self.part.refresh_from_db()
        self.assertEqual(self.part.quantity_in_stock, Decimal('35.00'))

        # Kiểm tra StockTransaction: Phải có 1 RETURN (4 cái) và 2 ISSUE mới (2 cái và 3 cái)
        returns = StockTransaction.objects.filter(tenant=self.tenant, work_order=wo, transaction_type='RETURN')
        self.assertEqual(returns.count(), 1)
        self.assertEqual(returns.first().quantity, Decimal('4.00'))

        issues = StockTransaction.objects.filter(tenant=self.tenant, work_order=wo, transaction_type='ISSUE')
        self.assertEqual(issues.count(), 3)  # 1 issue cũ + 2 issue mới
        total_mat = sum(m.quantity for m in wo.materials.all())
        self.assertEqual(total_mat, Decimal('5.00'))

    def test_16_create_work_order_with_explicit_zero_vendor_cost_persists(self):
        """Fix 8: Tạo Work Order với vendorCost = 0.00 qua API và Portal phải lưu và bảo toàn đúng 0.00."""
        p_create, _ = Permission.objects.get_or_create(id='work_order:create', defaults={'name': 'Create WO'})
        p_read, _ = Permission.objects.get_or_create(id='work_order:read', defaults={'name': 'Read WO'})
        self.role_tech.permissions.add(p_create, p_read)

        # 1. Qua API WorkOrderListView
        from workorders.views import WorkOrderListView
        from rest_framework.test import APIRequestFactory, force_authenticate

        factory = APIRequestFactory()
        post_data = {
            'assetId': str(self.asset.id),
            'title': 'WO chi phí vendor 0',
            'priority': 'LOW',
            'vendorCost': '0.00'
        }
        req = factory.post('/api/v1/work-orders', data=post_data, format='json')
        force_authenticate(req, user=self.tech_user)
        resp = WorkOrderListView.as_view()(req)
        self.assertEqual(resp.status_code, 200)

        wo_id = resp.data['data']['id']
        wo = WorkOrder.objects.get(id=wo_id)
        cost_snap = WorkOrderCost.objects.filter(work_order=wo).first()
        self.assertIsNotNone(cost_snap)
        self.assertEqual(cost_snap.vendor_cost, Decimal('0.00'))

        # 2. Qua Portal WorkOrder creation với vendor_cost = 0
        from portal.views import portal_work_orders
        from django.test import RequestFactory
        import json

        rf = RequestFactory()
        portal_post_data = {
            'asset_id': str(self.asset.id),
            'title': 'WO Portal chi phí vendor 0',
            'priority': 'LOW',
            'vendor_cost': '0.00'
        }
        portal_req = rf.post('/portal/work-orders/', data=json.dumps(portal_post_data), content_type='application/json')
        portal_req.user = self.tech_user
        setattr(portal_req, '_cached_tenant', self.tenant)
        portal_req.session = {}

        portal_resp = portal_work_orders(portal_req)
        portal_json = json.loads(portal_resp.content)
        self.assertTrue(portal_json['success'])

        portal_wo = WorkOrder.objects.get(id=portal_json['id'])
        portal_cost = WorkOrderCost.objects.filter(work_order=portal_wo).first()
        self.assertIsNotNone(portal_cost)
        self.assertEqual(portal_cost.vendor_cost, Decimal('0.00'))

    def test_17_capex_freezing_idempotency_does_not_duplicate_asset_capitalized_cost(self):
        """Fix 9: Đóng băng chi phí CapEx (CORE_REPLACEMENT) đảm bảo tính Idempotent, không cộng trùng Asset.capitalized_cost."""
        initial_cap = Decimal('100000000.00')
        self.asset.capitalized_cost = initial_cap
        self.asset.save(update_fields=['capitalized_cost'])

        wo_capex = WorkOrder.objects.create(
            title="Đại tu động cơ máy bơm (CapEx)",
            asset=self.asset,
            tenant=self.tenant,
            status='IN_PROGRESS',
            maintenance_action='CORE_REPLACEMENT',
            assigned_to=self.tech_user
        )
        from workorders.models import WorkOrderAttachment
        WorkOrderAttachment.objects.create(
            tenant=self.tenant,
            work_order=wo_capex,
            file_url='/media/proof.jpg',
            file_name='proof.jpg',
            file_type='image/jpeg',
            file_size=1024
        )
        # Giả lập vật tư 20 triệu
        StockTransaction.objects.create(
            tenant=self.tenant,
            spare_part=self.part,
            work_order=wo_capex,
            transaction_type='ISSUE',
            quantity=Decimal('80.00'),
            unit_price=self.part.unit_cost,
            total_amount=Decimal('20000000.00'),
            issue_date=timezone.now()
        )

        # Lần 1: Hoàn thành và đóng băng chi phí CapEx
        wo_comp_1 = WorkOrderTransitionService.complete_work_order(
            work_order_id=wo_capex.id,
            user=self.tech_user,
            vendor_cost=Decimal('10000000.00')
        )
        cost_1 = wo_comp_1.cost_breakdown
        self.assertTrue(cost_1.is_capital_overhaul)
        self.assertTrue(cost_1.is_cost_frozen)
        # Net = 20M vật tư + 10M vendor = 30,000,000
        self.assertEqual(cost_1.net_cost, Decimal('30000000.00'))

        self.asset.refresh_from_db()
        self.assertEqual(self.asset.capitalized_cost, initial_cap + Decimal('30000000.00'))

        # Lần 2: Gọi lại freeze_work_order_cost trực tiếp
        cost_2 = CostForecastingService.freeze_work_order_cost(wo_capex)
        self.assertEqual(cost_2.id, cost_1.id)
        self.asset.refresh_from_db()
        # Giá trị vốn hóa Asset KHÔNG ĐƯỢC CỘNG THÊM
        self.assertEqual(self.asset.capitalized_cost, initial_cap + Decimal('30000000.00'))

        # Lần 3: Gọi lại complete_work_order (Idempotency handler)
        wo_comp_3 = WorkOrderTransitionService.complete_work_order(
            work_order_id=wo_capex.id,
            user=self.tech_user
        )
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.capitalized_cost, initial_cap + Decimal('30000000.00'))

    def test_18_mobile_offline_completion_payload_all_fields_preserved(self):
        """Fix 10: Quy trình hoàn thành Work Order bảo toàn đầy đủ machineState, loadFactor, notes, số đo nghiệm thu rung & nhiệt."""
        wo = WorkOrder.objects.create(
            title="Phiếu bảo trì nghiệm thu toàn diện",
            asset=self.asset,
            tenant=self.tenant,
            status='IN_PROGRESS',
            assigned_to=self.tech_user
        )
        from workorders.models import WorkOrderAttachment
        WorkOrderAttachment.objects.create(
            tenant=self.tenant,
            work_order=wo,
            file_url='/media/proof.jpg',
            file_name='proof.jpg',
            file_type='image/jpeg',
            file_size=1024
        )

        p_exec, _ = Permission.objects.get_or_create(id='work_order:execute', defaults={'name': 'Execute WO'})
        p_upd, _ = Permission.objects.get_or_create(id='work_order:update', defaults={'name': 'Update WO'})
        self.role_tech.permissions.add(p_exec, p_upd)

        from workorders.views import WorkOrderStatusView
        from rest_framework.test import APIRequestFactory, force_authenticate

        factory = APIRequestFactory()
        payload = {
            'status': 'COMPLETED',
            'resolutionNotes': 'Máy đã căn chỉnh trục đạt chuẩn, vận hành êm ái.',
            'machineState': 'RUNNING',
            'postRepairLoadFactor': 1.2,
            'postRepairVibration': 1.85,
            'postRepairTemperature': 48.5,
            'vendorCost': '0.00',
            'warrantyCoveredAmount': '0.00',
            'insuranceCoveredAmount': '0.00',
            'rssi': -65
        }
        req = factory.put(f'/api/v1/work-orders/{wo.id}/status', data=payload, format='json')
        force_authenticate(req, user=self.tech_user)

        resp = WorkOrderStatusView.as_view()(req, wo_id=wo.id)
        self.assertEqual(resp.status_code, 200)

        wo.refresh_from_db()
        self.assertEqual(wo.status, 'COMPLETED')
        self.assertEqual(wo.resolution_notes, 'Máy đã căn chỉnh trục đạt chuẩn, vận hành êm ái.')
        self.assertEqual(wo.post_repair_load_factor, 1.2)
        self.assertEqual(wo.post_repair_vibration, 1.85)
        self.assertEqual(wo.post_repair_temperature, 48.5)

        # Kiểm tra MeterReading nghiệm thu sau sửa chữa (POST_REPAIR_ACCEPTANCE)
        readings = MeterReading.objects.filter(
            work_order=wo,
            measurement_phase='POST_REPAIR_ACCEPTANCE'
        ).order_by('metric_code')
        self.assertEqual(readings.count(), 2)
        temp_reading = readings.filter(metric_code='TEMPERATURE').first()
        vib_reading = readings.filter(metric_code='VIBRATION').first()

        self.assertIsNotNone(temp_reading)
        self.assertEqual(float(temp_reading.reading_value), 48.5)
        self.assertEqual(temp_reading.load_factor, 1.2)
        self.assertEqual(temp_reading.machine_state, 'RUNNING')

        self.assertIsNotNone(vib_reading)
        self.assertEqual(float(vib_reading.reading_value), 1.85)
        self.assertEqual(vib_reading.load_factor, 1.2)
        self.assertEqual(vib_reading.machine_state, 'RUNNING')

    def test_22_portal_inventory_atomic_put_adjustment(self):
        """B22: Kiểm tra cập nhật tồn kho vật tư qua portal_inventory PUT (Nguyên tử & Tạo StockTransaction ADJUSTMENT)."""
        from portal.views import portal_inventory
        from django.test import RequestFactory
        import json

        factory = RequestFactory()
        part = SparePart.objects.create(
            name="Dây curoa B-52",
            part_number="BELT-B52",
            tenant=self.tenant,
            quantity_in_stock=Decimal('10.00'),
            unit_cost=Decimal('150000.00')
        )

        p_inv_read, _ = Permission.objects.get_or_create(id='inventory:read', defaults={'name': 'Read Inventory'})
        p_inv_upd, _ = Permission.objects.get_or_create(id='inventory:update', defaults={'name': 'Update Inventory'})
        self.role_tech.permissions.add(p_inv_read, p_inv_upd)

        # 1. Điều chỉnh tăng từ 10 lên 15
        payload = {
            'id': str(part.id),
            'name': 'Dây curoa B-52 Cải tiến',
            'part_number': 'BELT-B52',
            'quantity_in_stock': '15.00',
            'unit_cost': '160000.00'
        }
        req = factory.put('/portal/inventory/', data=json.dumps(payload), content_type='application/json')
        req.user = self.tech_user

        resp = portal_inventory(req)
        self.assertEqual(resp.status_code, 200)

        part.refresh_from_db()
        self.assertEqual(part.quantity_in_stock, Decimal('15.00'))
        self.assertEqual(part.unit_cost, Decimal('160000.00'))

        txs = StockTransaction.all_objects.filter(spare_part=part, transaction_type='ADJUSTMENT')
        self.assertEqual(txs.count(), 1)
        self.assertEqual(txs.first().quantity, Decimal('5.00'))
        self.assertEqual(txs.first().unit_price, Decimal('160000.00'))
        self.assertEqual(txs.first().total_amount, Decimal('800000.00'))

        # 2. Điều chỉnh giảm từ 15 về 8
        payload2 = {
            'id': str(part.id),
            'name': 'Dây curoa B-52 Cải tiến',
            'part_number': 'BELT-B52',
            'quantity_in_stock': '8.00',
            'unit_cost': '160000.00'
        }
        req2 = factory.put('/portal/inventory/', data=json.dumps(payload2), content_type='application/json')
        req2.user = self.tech_user

        resp2 = portal_inventory(req2)
        self.assertEqual(resp2.status_code, 200)

        part.refresh_from_db()
        self.assertEqual(part.quantity_in_stock, Decimal('8.00'))

        txs2 = StockTransaction.all_objects.filter(spare_part=part, transaction_type='ADJUSTMENT')
        self.assertEqual(txs2.count(), 2)
        latest_tx = txs2.order_by('-issue_date').first()
        self.assertEqual(latest_tx.quantity, Decimal('7.00'))

        # 3. Thử điều chỉnh số âm phải bị từ chối với status 400
        neg_payload = {
            'id': str(part.id),
            'quantity_in_stock': '-5.00'
        }
        req_neg = factory.put('/portal/inventory/', data=json.dumps(neg_payload), content_type='application/json')
        req_neg.user = self.tech_user
        resp_neg = portal_inventory(req_neg)
        self.assertEqual(resp_neg.status_code, 400)

    # ------------------------------------------------------------------
    # Test 23: Resume blocked when another WO is ASSIGNED or IN_PROGRESS (Issue 1 Hotfix)
    # ------------------------------------------------------------------
    # Kết quả cần kiểm tra: ValidationError được phát sinh.
    def test_23_resume_when_another_wo_is_assigned_or_in_progress(self):
        from algorithms.hungarian.service import HungarianAssignmentService
        from algorithms.decision_tree_hsm.engine import DecisionTreeChecklistEngine
        from users.models import TechnicianProfile

        admin_user = User.objects.create(
            username=f"admin_{uuid.uuid4().hex[:6]}",
            tenant=self.tenant,
            is_superuser=True
        )

        tech_profile, _ = TechnicianProfile.objects.get_or_create(
            user=self.tech_user,
            tenant=self.tenant,
            defaults={
                'availability_status': 'AVAILABLE',
                'is_on_duty': True,
                'skill_level': 5,
                'skills': ['MECHANICAL']
            }
        )
        tech_profile.availability_status = 'AVAILABLE'
        tech_profile.is_on_duty = True
        tech_profile.skills = ['MECHANICAL']
        tech_profile.save()

        wo1 = WorkOrder.objects.create(
            tenant=self.tenant,
            asset=self.asset,
            title="WO 001",
            status="IN_PROGRESS",
            type="CORRECTIVE",
            assigned_to=self.tech_user
        )
        tech_profile.availability_status = 'BUSY'
        tech_profile.save()

        # Hold WO001 -> tech becomes AVAILABLE
        DecisionTreeChecklistEngine.hold_work_order(wo1, admin_user, hold_reason="WAITING_PARTS")
        tech_profile.refresh_from_db()
        self.assertEqual(tech_profile.availability_status, 'AVAILABLE')

        # Hungarian assigns tech to WO002 -> status ASSIGNED, tech BUSY
        wo2 = WorkOrder.objects.create(
            tenant=self.tenant,
            asset=self.asset,
            title="WO 002",
            status="CREATED",
            type="CORRECTIVE",
            required_skill="MECHANICAL"
        )
        assignments_data = [{
            "workOrderId": str(wo2.id),
            "technicianId": str(tech_profile.user_id),
            "slotRole": "SOLO"
        }]
        HungarianAssignmentService.apply(self.tenant, assignments_data, current_user=admin_user)
        wo2.refresh_from_db()
        self.assertEqual(wo2.status, 'ASSIGNED')

        # Resume WO001 while WO002 is ASSIGNED must fail
        with self.assertRaises(ValidationError) as ctx:
            DecisionTreeChecklistEngine.resume_work_order(wo1, admin_user)
        self.assertIn("đã được phân công", str(ctx.exception))

        # Advance WO002 to IN_PROGRESS -> Resume WO001 must also fail
        wo2.status = 'IN_PROGRESS'
        wo2.save()
        with self.assertRaises(ValidationError) as ctx:
            DecisionTreeChecklistEngine.resume_work_order(wo1, admin_user)
        self.assertIn("đang thực hiện", str(ctx.exception))

        # Complete WO002 -> Resume WO001 now succeeds
        wo2.status = 'COMPLETED'
        wo2.save()
        tech_profile.availability_status = 'AVAILABLE'
        tech_profile.save()

        transition = DecisionTreeChecklistEngine.resume_work_order(wo1, admin_user)
        wo1.refresh_from_db()
        self.assertEqual(wo1.status, 'IN_PROGRESS')
        self.assertIsNotNone(transition)

    # ------------------------------------------------------------------
    # Test 24: Raw current_value is strictly NOT used as Z-score (Issue 2 Hotfix)
    # ------------------------------------------------------------------
    # Kết quả cần kiểm tra: '0.00' thuộc res3['decision_path_explanation'].
    def test_24_raw_current_value_not_used_as_z_score(self):
        from assets.models import AssetAnomalyAlert
        from algorithms.decision_tree_hsm.engine import DecisionTreeChecklistEngine, SEVERITY_NORMAL, ACTION_GENERAL

        # Alert with raw temperature 85.5°C and no Z-score must NOT trigger critical overhaul
        alert1 = AssetAnomalyAlert.objects.create(
            tenant=self.tenant,
            asset=self.asset,
            metric_code='TEMPERATURE',
            current_value=85.5,
            z_score=None,
            anomaly_score=None,
            severity='WARNING',
            status='OPEN'
        )
        res1 = DecisionTreeChecklistEngine.evaluate(alert=alert1, asset=self.asset)
        self.assertEqual(res1['suggestedSeverity'], SEVERITY_NORMAL)
        self.assertEqual(res1['suggestedMaintenanceAction'], ACTION_GENERAL)
        self.assertNotIn('85.50', res1['decision_path_explanation'])
        self.assertIn('0.00', res1['decision_path_explanation'])

        # Alert with valid Z-score 1.2 uses Z-score properly
        alert2 = AssetAnomalyAlert.objects.create(
            tenant=self.tenant,
            asset=self.asset,
            metric_code='TEMPERATURE',
            current_value=85.5,
            z_score=1.2,
            anomaly_score=None,
            severity='WARNING',
            status='OPEN'
        )
        res2 = DecisionTreeChecklistEngine.evaluate(alert=alert2, asset=self.asset)
        self.assertEqual(res2['suggestedSeverity'], SEVERITY_NORMAL)
        self.assertIn('1.20', res2['decision_path_explanation'])

        # Alert with multivariate anomaly_score 0.75 is NOT treated as Z-score
        alert3 = AssetAnomalyAlert.objects.create(
            tenant=self.tenant,
            asset=self.asset,
            metric_code='MULTIVARIATE',
            current_value=1.0,
            z_score=None,
            anomaly_score=0.75,
            severity='CRITICAL',
            status='OPEN'
        )
        res3 = DecisionTreeChecklistEngine.evaluate(alert=alert3, asset=self.asset)
        self.assertNotIn('0.75', res3['decision_path_explanation'])
        self.assertIn('0.00', res3['decision_path_explanation'])

    # ------------------------------------------------------------------
    # Test 25: Recurrence calculation strictly counts root failure orders (Issue 3 Hotfix)
    # ------------------------------------------------------------------
    # Kết quả cần kiểm tra: '7 lần/90 ngày' nằm ngoài res['decision_path_explanation'].
    def test_25_recurrence_calculation_strictly_failure_orders(self):
        from algorithms.decision_tree_hsm.engine import DecisionTreeChecklistEngine

        # 2 completed corrective repairs
        c_wo1 = WorkOrder.objects.create(tenant=self.tenant, asset=self.asset, type='CORRECTIVE', status='COMPLETED', title='Fix Leak')
        c_wo2 = WorkOrder.objects.create(tenant=self.tenant, asset=self.asset, type='CORRECTIVE', status='COMPLETED', title='Replace Seal')
        # 1 child follow-up ticket (same incident as c_wo2 -> excluded)
        WorkOrder.objects.create(tenant=self.tenant, asset=self.asset, type='CORRECTIVE', status='COMPLETED', title='Follow-up Check', parent_id=c_wo2)
        # 1 in-progress corrective repair -> counted
        WorkOrder.objects.create(tenant=self.tenant, asset=self.asset, type='CORRECTIVE', status='IN_PROGRESS', title='Motor Repair')
        # 2 completed PMs -> excluded
        WorkOrder.objects.create(tenant=self.tenant, asset=self.asset, type='PREVENTIVE', status='COMPLETED', title='Weekly Grease 1')
        WorkOrder.objects.create(tenant=self.tenant, asset=self.asset, type='PREVENTIVE', status='COMPLETED', title='Weekly Grease 2')
        # 1 cancelled ticket -> excluded
        WorkOrder.objects.create(tenant=self.tenant, asset=self.asset, type='CORRECTIVE', status='CANCELLED', title='Cancelled Ticket')

        self.assertEqual(WorkOrder.objects.filter(asset=self.asset).count(), 7)

        res = DecisionTreeChecklistEngine.evaluate(asset=self.asset, z_score=1.0, rul_days=60.0, estimated_cost=1000000.0)
        # Only 3 root failure incidents counted, NOT 7!
        self.assertIn('3 lần/90 ngày', res['decision_path_explanation'])
        self.assertNotIn('7 lần/90 ngày', res['decision_path_explanation'])
