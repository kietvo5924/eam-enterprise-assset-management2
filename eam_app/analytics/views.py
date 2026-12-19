# Tiếp nhận yêu cầu và trả kết quả về báo cáo và thống kê.
import logging
from datetime import datetime, timedelta
from django.utils import timezone
from urllib.parse import quote
from django.http import HttpResponseRedirect, FileResponse, HttpResponse
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework.authentication import SessionAuthentication

from analytics.services import DashboardCacheService
from analytics.models import ExportJob
from analytics.report_services import (
    AssetValuationEngine,
    MaintenancePerformanceEngine,
    SparePartsValuationEngine,
    CostSummaryEngine,
    parse_date_safe
)
from analytics.export_engine import MinIOStorageService, REPORT_BUCKET_NAME
from analytics.tasks import generate_export_report

logger = logging.getLogger(__name__)


# Đóng gói phản hồi thành công.
def success_response(data=None, message="Success", http_status=status.HTTP_200_OK):
    return Response({
        "success": True,
        "message": message,
        "data": data
    }, status=http_status)


# Chuẩn hóa phản hồi khi có lỗi.
def error_response(code: str, message: str, http_status=status.HTTP_400_BAD_REQUEST):
    return Response({
        "success": False,
        "error": {
            "code": code,
            "message": message
        }
    }, status=http_status)


# Kiểm tra vai trò quản trị hoặc quản lý.
def is_admin_or_manager(user) -> bool:
    """Helper to check if user has admin or manager level privileges."""
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or user.is_staff:
        return True
    raw_names = set(r.name for r in user.roles.all()) if hasattr(user, 'roles') else set()
    role_names = set(n.upper().strip() for n in raw_names) | set(n.upper().strip().replace(' ', '_') for n in raw_names)
    if any(r in role_names for r in [
        'ADMIN', 'TENANT_ADMIN', 'MAINTENANCE_MANAGER', 'FINANCE_MANAGER',
        'SYSTEM_ADMIN', 'PLANT_MANAGER', 'CFO', 'CHIEF_ACCOUNTANT', 'FINANCE_DIRECTOR'
    ]):
        return True
    perms = set()
    if hasattr(user, 'roles'):
        for role in user.roles.prefetch_related('permissions').all():
            for perm in role.permissions.all():
                perms.add(perm.id)
    if 'system:admin' in perms or 'tenant:update' in perms:
        return True
    return False


# Đối chiếu quyền truy cập báo cáo.
def check_report_permission(user, report_type: str) -> bool:
    """
    Enforces Section 5 RBAC rules per scenarios/phase_10_3_reports_export_engine.md:
    - Superusers / Admins / Maintenance Managers / Finance Managers: Full access to relevant reports.
    - Finance Managers: Access to COST_SUMMARY, ASSET_VALUATION, SPARE_PARTS, MAINTENANCE_PERFORMANCE.
    - Warehouse Keepers: Access to SPARE_PARTS only.
    - Technicians: Access to MAINTENANCE_PERFORMANCE only (Forbidden from ASSET_VALUATION & COST_SUMMARY).
    - Unauthenticated, unhandled or unauthorized roles: Access denied (return False).
    """
    if not user or not user.is_authenticated:
        return False
    if is_admin_or_manager(user):
        return True

    raw_names = set(r.name for r in user.roles.all()) if hasattr(user, 'roles') else set()
    role_names = set(n.upper().strip() for n in raw_names) | set(n.upper().strip().replace(' ', '_') for n in raw_names)
    is_warehouse = any('WAREHOUSE' in r or 'KEEPER' in r for r in role_names)
    is_technician = any('TECHNICIAN' in r for r in role_names)
    is_finance = any('FINANCE' in r or 'ACCOUNTANT' in r or 'CFO' in r for r in role_names)

    if is_warehouse:
        return report_type == 'SPARE_PARTS'

    if is_technician:
        return report_type == 'MAINTENANCE_PERFORMANCE'

    if is_finance:
        return report_type in ('COST_SUMMARY', 'ASSET_VALUATION', 'SPARE_PARTS', 'MAINTENANCE_PERFORMANCE')

    # Check explicit permission reports:read if user is not in a restricted role
    perms = set()
    if hasattr(user, 'roles'):
        for role in user.roles.prefetch_related('permissions').all():
            for perm in role.permissions.all():
                perms.add(perm.id)
    if 'reports:read' in perms:
        return True

    return False


# TRA CỨU | API tổng hợp chỉ số KPI trên bảng điều khiển.
class DashboardSummaryView(APIView):
    authentication_classes = [JWTAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated]

    # Đọc dữ liệu qua DashboardSummaryView.
    def get(self, request):
        tenant = getattr(request.user, 'tenant', None)
        if not tenant:
            return error_response("NO_TENANT", "Tenant not associated with user")

        summary_data = DashboardCacheService.get_summary(tenant)
        return success_response(summary_data)


# TRA CỨU | API dữ liệu biểu đồ xu hướng.
class DashboardTrendsView(APIView):
    authentication_classes = [JWTAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated]

    # Đọc dữ liệu qua DashboardTrendsView.
    def get(self, request):
        tenant = getattr(request.user, 'tenant', None)
        if not tenant:
            return error_response("NO_TENANT", "Tenant not associated with user")

        trends_data = DashboardCacheService.get_trends(tenant)
        return success_response(trends_data)


class DashboardActivityFeedView(APIView):
    authentication_classes = [JWTAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated]

    # Đọc dữ liệu qua DashboardActivityFeedView.
    def get(self, request):
        tenant = getattr(request.user, 'tenant', None)
        if not tenant:
            return error_response("NO_TENANT", "Tenant not associated with user")

        activities = DashboardCacheService.get_activity_feed(tenant)
        return success_response({"activities": activities})


# =========================================================================
# Phase 10.3: Enterprise Reports & Export Engine Endpoints
# =========================================================================

class ReportPreviewView(APIView):
    """
    POST /api/v1/reports/preview/
    Returns live aggregated summary KPIs, chart series, and preview data (max 50 rows).
    """
    authentication_classes = [JWTAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated]

    # Tiếp nhận và xử lý dữ liệu gửi lên qua ReportPreviewView (truy vấn Location).
    def post(self, request):
        tenant = getattr(request.user, 'tenant', None)
        if not tenant:
            return error_response("NO_TENANT", "Tenant not associated with user")

        data = request.data or {}
        report_type = data.get('reportType', 'ASSET_VALUATION').upper()
        filters = data.get('filters', {})

        if not check_report_permission(request.user, report_type):
            return error_response(
                "FORBIDDEN_REPORT_ACCESS",
                "Bạn không có quyền truy cập phân hệ báo cáo tài chính này.",
                http_status=status.HTTP_403_FORBIDDEN
            )

        try:
            if report_type == 'ASSET_VALUATION':
                result = AssetValuationEngine.get_asset_valuation_data(
                    tenant=tenant,
                    category_id=filters.get('categoryId'),
                    location_id=filters.get('locationId'),
                    search=filters.get('search')
                )
                preview_items = result.get('items', [])[:50]
                result['items'] = preview_items

            elif report_type == 'MAINTENANCE_PERFORMANCE':
                result = MaintenancePerformanceEngine.get_performance_data(
                    tenant=tenant,
                    date_from=parse_date_safe(filters.get('dateFrom')),
                    date_to=parse_date_safe(filters.get('dateTo')),
                    location_id=filters.get('locationId')
                )
                preview_items = result.get('items', [])[:50]
                result['items'] = preview_items

            elif report_type == 'SPARE_PARTS':
                result = SparePartsValuationEngine.get_spare_parts_data(
                    tenant=tenant,
                    date_from=parse_date_safe(filters.get('dateFrom')),
                    date_to=parse_date_safe(filters.get('dateTo')),
                    search=filters.get('search')
                )
                result['parts'] = result.get('parts', [])[:50]
                result['transactions'] = result.get('transactions', [])[:50]

            elif report_type == 'COST_SUMMARY':
                cost_center = filters.get('costCenter')
                location_id = filters.get('locationId')
                if not cost_center and location_id:
                    from assets.models import Location
                    loc = Location.all_objects.filter(id=location_id, tenant=tenant).first()
                    if loc:
                        cost_center = loc.name

                result = CostSummaryEngine.get_cost_summary_data(
                    tenant=tenant,
                    date_from=parse_date_safe(filters.get('dateFrom')),
                    date_to=parse_date_safe(filters.get('dateTo')),
                    cost_center=cost_center,
                    location_id=location_id,
                    include_capex=filters.get('includeCapex', False)
                )
                result['costCenters'] = result.get('costCenters', [])[:50]

            else:
                return error_response("INVALID_REPORT_TYPE", f"Loại báo cáo không hợp lệ: {report_type}")

            return success_response(result)

        except Exception as e:
            logger.exception(f"Error generating report preview: {e}")
            return error_response("PREVIEW_ERROR", f"Lỗi tạo bản xem trước: {str(e)}")


# TRA CỨU | API yêu cầu xuất báo cáo. Tìm generate_export_report để theo dõi tác vụ nền.
class ReportExportView(APIView):
    """
    POST /api/v1/reports/export/
    Initiates asynchronous export pipeline with Celery, enforcing max 3 concurrent jobs per tenant.
    """
    authentication_classes = [JWTAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated]

    # Tiếp nhận và xử lý dữ liệu gửi lên qua ReportExportView (truy vấn Location, ExportJob).
    def post(self, request):
        tenant = getattr(request.user, 'tenant', None)
        if not tenant:
            return error_response("NO_TENANT", "Tenant not associated with user")

        data = request.data or {}
        report_type = data.get('reportType', 'ASSET_VALUATION').upper()
        file_format = data.get('fileFormat', 'XLSX').upper()
        filters = data.get('filters', {})

        if report_type == 'COST_SUMMARY' and filters.get('locationId') and not filters.get('costCenter'):
            from assets.models import Location
            loc = Location.all_objects.filter(id=filters.get('locationId'), tenant=tenant).first()
            if loc:
                filters['costCenter'] = loc.name

        if not check_report_permission(request.user, report_type):
            return error_response(
                "FORBIDDEN_REPORT_EXPORT",
                "Bạn không có quyền xuất phân hệ báo cáo này.",
                http_status=status.HTTP_403_FORBIDDEN
            )

        # Rule 7: Concurrency Limit (Max 3 concurrent jobs per tenant)
        # Auto-recover zombie jobs that had no progress/heartbeat update for > 15 minutes
        stale_cutoff = timezone.now() - timedelta(minutes=15)
        ExportJob.all_objects.filter(
            tenant=tenant,
            status__in=['PENDING', 'PROCESSING'],
            updated_at__lt=stale_cutoff
        ).update(status='FAILED', error_message='Tác vụ quá thời gian chờ (Timeout)')

        active_jobs_count = ExportJob.all_objects.filter(
            tenant=tenant,
            status__in=['PENDING', 'PROCESSING']
        ).count()

        if active_jobs_count >= 3:
            return Response({
                "success": False,
                "error": {
                    "code": "CONCURRENT_EXPORT_LIMIT_EXCEEDED",
                    "message": "Bạn đang có 3 tác vụ xuất đang xử lý. Vui lòng chờ tác vụ trước hoàn tất."
                }
            }, status=status.HTTP_429_TOO_MANY_REQUESTS)

        # Initialize ExportJob
        job = ExportJob.all_objects.create(
            tenant=tenant,
            user=request.user,
            report_type=report_type,
            file_format=file_format,
            filter_params=filters,
            status='PENDING',
            progress_percent=0,
            file_name=f"{report_type}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.{file_format.lower()}"
        )

        # Dispatch execution: Celery worker if active, or background thread fallback
        import threading

        # Chạy xuất báo cáo trên luồng riêng.
        def run_thread_export():
            try:
                generate_export_report(str(job.id))
            except Exception as ex:
                logger.exception(f"Background thread export failed: {ex}")

        dispatched = False
        try:
            from config.celery import app
            active_workers = app.control.ping(timeout=0.3)
            if active_workers:
                generate_export_report.delay(str(job.id))
                dispatched = True
        except Exception as e:
            logger.warning(f"Celery check/dispatch error: {e}")

        if not dispatched:
            logger.info(f"No active Celery worker listening. Running export job {job.id} in background thread.")
            thread = threading.Thread(target=run_thread_export, daemon=True)
            thread.start()

        return Response({
            "success": True,
            "data": {
                "jobId": str(job.id),
                "status": "PENDING",
                "message": "Yêu cầu xuất báo cáo đã được tiếp nhận và đang xử lý ngầm."
            }
        }, status=status.HTTP_202_ACCEPTED)


class ReportExportJobDetailView(APIView):
    """
    GET /api/v1/reports/export-jobs/<uuid:id>/
    Polls job progress and returns Presigned URL (24h) when completed.
    Enforces strict Multi-Tenant isolation (chống IDOR).
    """
    authentication_classes = [JWTAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated]

    # Đọc dữ liệu qua ReportExportJobDetailView (truy vấn ExportJob).
    def get(self, request, id):
        tenant = getattr(request.user, 'tenant', None)
        if not tenant:
            return error_response("NO_TENANT", "Tenant not associated with user")

        try:
            # Multi-Tenant isolation: Must belong to requesting user's tenant
            job = ExportJob.all_objects.get(id=id, tenant=tenant)
        except ExportJob.DoesNotExist:
            return error_response(
                "JOB_NOT_FOUND",
                "Tác vụ xuất không tồn tại hoặc bạn không có quyền truy cập.",
                http_status=status.HTTP_404_NOT_FOUND
            )

        # RBAC and IDOR guard: Verify permission for this report type
        if not check_report_permission(request.user, job.report_type):
            return error_response(
                "FORBIDDEN_REPORT_ACCESS",
                "Bạn không có quyền truy cập loại báo cáo này.",
                http_status=status.HTTP_403_FORBIDDEN
            )

        # Non-managers cannot view or download other users' jobs
        if not is_admin_or_manager(request.user) and job.user_id != request.user.id:
            return error_response(
                "FORBIDDEN_REPORT_ACCESS",
                "Bạn chỉ có thể xem thông tin tác vụ xuất do chính bạn khởi tạo.",
                http_status=status.HTTP_403_FORBIDDEN
            )

        # Check if job has expired (7 days retention)
        if job.status == 'COMPLETED' and job.expires_at and timezone.now() > job.expires_at:
            job.status = 'EXPIRED'
            job.save(update_fields=['status', 'updated_at'])

        download_url = None
        friendly_filename = job.file_name or f"{job.report_type}_{str(job.id)[:8]}.{job.file_format.lower()}"
        if job.status == 'COMPLETED' and job.minio_object_key:
            try:
                download_url = MinIOStorageService.generate_presigned_url(
                    job.minio_object_key,
                    expires_hours=24,
                    response_filename=friendly_filename
                )
            except Exception as e:
                logger.error(f"Failed to generate presigned URL for job {job.id}: {e}")

        return success_response({
            "jobId": str(job.id),
            "reportType": job.report_type,
            "fileFormat": job.file_format,
            "status": job.status,
            "progressPercent": job.progress_percent,
            "fileName": friendly_filename,
            "fileSizeBytes": job.file_size_bytes,
            "downloadUrl": download_url,
            "expiresAt": job.expires_at.isoformat() if job.expires_at else None,
            "errorMessage": job.error_message
        })


# TRA CỨU | API tải tệp báo cáo đã xuất.
class ReportExportJobDownloadView(APIView):
    """
    GET /api/v1/reports/export-jobs/<uuid:id>/download/
    Direct download redirect with enforced Content-Disposition attachment filename.
    """
    authentication_classes = [JWTAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated]

    # Đọc dữ liệu qua ReportExportJobDownloadView (truy vấn ExportJob).
    def get(self, request, id, filename=None):
        tenant = getattr(request.user, 'tenant', None)
        if not tenant:
            return error_response("NO_TENANT", "Tenant not associated with user")

        try:
            job = ExportJob.all_objects.get(id=id, tenant=tenant)
        except ExportJob.DoesNotExist:
            return error_response(
                "JOB_NOT_FOUND",
                "Tác vụ xuất không tồn tại hoặc bạn không có quyền truy cập.",
                http_status=status.HTTP_404_NOT_FOUND
            )

        # RBAC and IDOR guard: Verify permission for this report type
        if not check_report_permission(request.user, job.report_type):
            return error_response(
                "FORBIDDEN_REPORT_ACCESS",
                "Bạn không có quyền truy cập hoặc tải báo cáo này.",
                http_status=status.HTTP_403_FORBIDDEN
            )

        # Non-managers cannot download other users' jobs
        if not is_admin_or_manager(request.user) and job.user_id != request.user.id:
            return error_response(
                "FORBIDDEN_REPORT_ACCESS",
                "Bạn chỉ có thể tải báo cáo do chính bạn khởi tạo.",
                http_status=status.HTTP_403_FORBIDDEN
            )

        if job.status == 'EXPIRED' or (job.expires_at and timezone.now() > job.expires_at):
            if job.status != 'EXPIRED':
                job.status = 'EXPIRED'
                job.save(update_fields=['status', 'updated_at'])
            return error_response(
                "JOB_EXPIRED",
                "Tệp báo cáo đã hết hạn lưu trữ (7 ngày). Vui lòng tạo yêu cầu xuất mới.",
                http_status=status.HTTP_410_GONE
            )

        if job.status != 'COMPLETED' or not job.minio_object_key:
            return error_response(
                "JOB_NOT_READY",
                "Tệp báo cáo chưa hoàn tất hoặc đã bị hủy.",
                http_status=status.HTTP_400_BAD_REQUEST
            )

        client = MinIOStorageService.get_client()
        try:
            minio_obj = client.get_object(REPORT_BUCKET_NAME, job.minio_object_key)
            file_data = minio_obj.read()
            minio_obj.close()
            minio_obj.release_conn()
        except Exception as e:
            logger.error(f"Failed to fetch object {job.minio_object_key} from MinIO: {e}")
            return error_response(
                "FILE_FETCH_ERROR",
                "Không thể tải tệp từ kho lưu trữ.",
                http_status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        content_types = {
            'XLSX': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'PDF': 'application/pdf',
            'CSV': 'text/csv; charset=utf-8'
        }
        content_type = content_types.get(job.file_format.upper(), 'application/octet-stream')

        friendly_filename = filename or job.file_name or f"{job.report_type}_{str(job.id)[:8]}.{job.file_format.lower()}"
        if not friendly_filename.lower().endswith(f".{job.file_format.lower()}"):
            friendly_filename = f"{friendly_filename}.{job.file_format.lower()}"

        import io
        response = FileResponse(
            io.BytesIO(file_data),
            as_attachment=True,
            filename=friendly_filename,
            content_type=content_type
        )
        return response


class ReportExportJobHistoryView(APIView):
    """
    GET /api/v1/reports/export-jobs/
    Returns recent export jobs history for the user and tenant.
    """
    authentication_classes = [JWTAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated]

    # Đọc dữ liệu qua ReportExportJobHistoryView (truy vấn ExportJob).
    def get(self, request):
        tenant = getattr(request.user, 'tenant', None)
        if not tenant:
            return error_response("NO_TENANT", "Tenant not associated with user")

        qs = ExportJob.all_objects.filter(tenant=tenant)
        if not is_admin_or_manager(request.user):
            qs = qs.filter(user=request.user)

        # Filter out report types user lacks permission to access
        allowed_types = [
            rtype for rtype, _ in ExportJob.REPORT_TYPE_CHOICES
            if check_report_permission(request.user, rtype)
        ]
        jobs = qs.filter(report_type__in=allowed_types).order_by('-created_at')[:20]

        data = []
        for j in jobs:
            data.append({
                "jobId": str(j.id),
                "reportType": j.report_type,
                "reportTypeName": j.get_report_type_display(),
                "fileFormat": j.file_format,
                "status": j.status,
                "progressPercent": j.progress_percent,
                "fileName": j.file_name,
                "fileSizeBytes": j.file_size_bytes,
                "createdAt": j.created_at.strftime('%d/%m/%Y %H:%M'),
                "expiresAt": j.expires_at.strftime('%d/%m/%Y %H:%M') if j.expires_at else None
            })

        return success_response(data)
