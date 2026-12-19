# Tiếp nhận yêu cầu và trả kết quả về tài sản và vị trí.
import unicodedata
import re
from decimal import Decimal
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from django.db import transaction, models
from django.core.exceptions import ValidationError
from rest_framework.exceptions import NotFound
from assets.models import (
    Location, AssetCategory, HierarchyTemplate, SparePart, Asset,
    MeterReading, AssetAnomalyAlert, AssetRulPrediction
)
from assets.serializers import (
    LocationSerializer, LocationCreateUpdateSerializer,
    AssetCategorySerializer, AssetCategoryCreateUpdateSerializer,
    HierarchyTemplateSerializer, HierarchyTemplateCreateUpdateSerializer,
    SparePartSerializer, SparePartCreateUpdateSerializer,
    AssetSerializer, AssetCreateUpdateSerializer,
    MeterReadingSerializer, MeterReadingCreateSerializer,
    AssetAnomalyAlertSerializer
)
from users.permissions import HasPermission
from algorithms.anomaly_detection import ConditionMonitoringEngine, is_static_asset, evaluate_trend_drift

# Đóng gói phản hồi thành công.
def success_response(data=None, message="Success"):
    return Response({
        "success": True,
        "message": message,
        "data": data
    }, status=status.HTTP_200_OK)

# Chuẩn hóa phản hồi khi có lỗi.
def error_response(message="Error", status_code=status.HTTP_400_BAD_REQUEST, errors=None):
    return Response({
        "success": False,
        "message": message,
        "errors": errors
    }, status=status_code)

# Đổi đường dẫn phân cấp sang dạng ltree.
def format_to_ltree(input_str):
    if not input_str:
        return None
    # Bỏ dấu tiếng Việt
    normalized = unicodedata.normalize('NFD', input_str)
    no_diacritics = ''.join(c for c in normalized if unicodedata.category(c) != 'Mn')
    # Đổi ký tự ngoài chữ, số và dấu chấm thành gạch dưới
    ltree = re.sub(r'[^a-zA-Z0-9\.]', '_', no_diacritics)
    # Gộp dấu gạch dưới và dấu chấm liên tiếp
    ltree = re.sub(r'_+', '_', ltree)
    ltree = re.sub(r'\.+', '.', ltree)
    # Bỏ dấu chấm và gạch dưới ở hai đầu
    ltree = re.sub(r'^[\._]+|[\._]+$', '', ltree)
    return ltree

class LocationListView(APIView):
    # Đọc dữ liệu qua LocationListView (truy vấn Location).
    def get(self, request):
        has_loc = HasPermission('location:read')().has_permission(request, self)
        has_asset = HasPermission('asset:read')().has_permission(request, self)
        if not (has_loc or has_asset):
            self.permission_denied(request)
            
        locations = Location.objects.all()

        try:
            page = int(request.query_params.get('page', 0))
            size = int(request.query_params.get('size', 20))
        except ValueError:
            page, size = 0, 20

        total_elements = locations.count()
        start = page * size
        end = start + size
        locations_page = locations[start:end]

        serializer = LocationSerializer(locations_page, many=True)
        return success_response({
            "content": serializer.data,
            "totalElements": total_elements,
            "page": page,
            "size": size
        })

    # Tiếp nhận và xử lý dữ liệu gửi lên qua LocationListView (truy vấn Location).
    @transaction.atomic
    def post(self, request):
        if not HasPermission('location:create')().has_permission(request, self):
            self.permission_denied(request)

        serializer = LocationCreateUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)
            
        data = serializer.validated_data
        
        parent_id = data.get('parentId')
        if parent_id and not parent_id.strip():
            parent_id = None
        elif parent_id:
            parent_id = format_to_ltree(parent_id)
            
        location = Location.objects.create(
            name=data['name'],
            parent_id=parent_id,
            description=data.get('description'),
            is_active=data.get('isActive', True)
        )
        return success_response(LocationSerializer(location).data, message="Created")

class LocationDetailView(APIView):
    # Đọc dữ liệu qua LocationDetailView (truy vấn Location).
    def get(self, request, location_id):
        has_loc = HasPermission('location:read')().has_permission(request, self)
        has_asset = HasPermission('asset:read')().has_permission(request, self)
        if not (has_loc or has_asset):
            self.permission_denied(request)
            
        try:
            location = Location.objects.get(id=location_id)
        except Location.DoesNotExist:
            raise ValidationError("Location not found")
            
        return success_response(LocationSerializer(location).data)

    # Cập nhật bản ghi qua LocationDetailView (truy vấn Location).
    @transaction.atomic
    def put(self, request, location_id):
        if not HasPermission('location:update')().has_permission(request, self):
            self.permission_denied(request)

        try:
            location = Location.objects.get(id=location_id)
        except Location.DoesNotExist:
            raise ValidationError("Location not found")
            
        serializer = LocationCreateUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)
            
        data = serializer.validated_data
        
        location.name = data['name']
        
        parent_id = data.get('parentId')
        if parent_id and not parent_id.strip():
            parent_id = None
        elif parent_id:
            parent_id = format_to_ltree(parent_id)
            
        location.parent_id = parent_id
        
        if 'description' in data:
            location.description = data['description']
        if 'isActive' in data:
            location.is_active = data['isActive']
            
        location.save()
        return success_response(LocationSerializer(location).data)

    # Xử lý yêu cầu xóa qua LocationDetailView (truy vấn Location).
    @transaction.atomic
    def delete(self, request, location_id):
        if not HasPermission('location:delete')().has_permission(request, self):
            self.permission_denied(request)

        try:
            location = Location.objects.get(id=location_id)
        except Location.DoesNotExist:
            raise NotFound("Location not found")
            
        location.is_active = False
        location.save()
        return success_response(None)


# TRA CỨU | API sơ đồ mặt bằng theo vị trí.
class LocationFloorplanDetailView(APIView):
    """
    API Mobile & Web: Xem Sơ đồ Mặt bằng Chi tiết của Phân xưởng/Doanh nghiệp kèm danh sách máy móc đã lắp đặt
    """
    # Đọc dữ liệu qua LocationFloorplanDetailView (truy vấn Location, Asset, WorkOrder).
    def get(self, request, location_id=None):
        has_loc = HasPermission('location:read')().has_permission(request, self)
        has_asset = HasPermission('asset:read')().has_permission(request, self)
        has_wo = HasPermission('work_order:read')().has_permission(request, self)
        if not (has_loc or has_asset or has_wo):
            self.permission_denied(request)

        import uuid
        location = None
        target_loc_id = location_id or request.query_params.get('location_id') or request.query_params.get('locationId')

        if target_loc_id and str(target_loc_id).strip():
            try:
                loc_uuid = uuid.UUID(str(target_loc_id).strip())
                location = Location.objects.filter(id=loc_uuid).first()
            except (ValueError, TypeError):
                location = None

            if not location:
                # Tìm theo mã vị trí trong doanh nghiệp nếu chưa có kết quả
                tenant = getattr(request.user, 'tenant', None)
                location = Location.objects.filter(code=str(target_loc_id).strip(), is_active=True)
                if tenant:
                    location = location.filter(tenant=tenant)
                location = location.first()

        if not location:
            # Tìm theo vị trí tài sản trong doanh nghiệp, trừ tài khoản siêu quản trị
            asset_id = request.query_params.get('focusAssetId') or request.query_params.get('asset_id') or request.query_params.get('assetId')
            if asset_id and str(asset_id).strip():
                is_super = getattr(request.user, 'is_superuser', False)
                tenant = getattr(request.user, 'tenant', None)
                try:
                    if is_super:
                        asset = Asset.all_objects.filter(id=str(asset_id).strip()).first()
                    elif tenant is not None:
                        asset = Asset.all_objects.filter(id=str(asset_id).strip(), tenant=tenant).first()
                    else:
                        asset = Asset.objects.filter(id=str(asset_id).strip()).first()
                except Exception:
                    asset = None
                if not asset:
                    raise NotFound("Asset not found")
                if asset.location:
                    location = asset.location

        if not location:
            # Dùng vị trí chính đang hoạt động của doanh nghiệp nếu chưa tìm thấy
            tenant = getattr(request.user, 'tenant', None)
            if tenant:
                location = Location.objects.filter(tenant=tenant, is_active=True).first() or Location.all_objects.filter(tenant=tenant).first()

        if not location and (getattr(request.user, 'is_superuser', False) or getattr(request.user, 'tenant', None) is None):
            location = Location.objects.filter(is_active=True).first()

        if not location:
            raise ValidationError("Location not found")

        # Chọn mẫu đồ họa theo mã hoặc tên khi doanh nghiệp chưa tải bản vẽ CAD lên
        code_upper = (location.code or '').upper()
        name_upper = (location.name or '').upper()
        vector_preset = 'STANDARD'
        if any(k in code_upper or k in name_upper for k in ['DAP', 'PRESS', 'DẬP', 'STAMPING']):
            vector_preset = 'PRESS'
        elif any(k in code_upper or k in name_upper for k in ['SACH', 'CLEAN', 'SẠCH', 'CHIP', 'YELLOW']):
            vector_preset = 'CLEANROOM'
        elif any(k in code_upper or k in name_upper for k in ['KHO', 'WAREHOUSE', 'STORAGE', 'PALLET', 'DOCK']):
            vector_preset = 'WAREHOUSE'

        # Lấy các tài sản đang hoạt động trong vị trí hoặc vùng này
        from workorders.models import WorkOrder
        from django.db.models import Q

        assets_qs = Asset.objects.filter(
            Q(location=location) | Q(zone_id=location.code),
            is_active=True
        ).select_related('category')
        if location.tenant:
            assets_qs = assets_qs.filter(tenant=location.tenant)

        # Nạp trước các phiếu đang mở của nhóm tài sản vừa tìm
        active_wo_qs = WorkOrder.objects.filter(
            status__in=['CREATED', 'ASSIGNED', 'IN_PROGRESS']
        )
        if location.tenant:
            active_wo_qs = active_wo_qs.filter(tenant=location.tenant)
        active_wo_qs = active_wo_qs.values('id', 'asset_id')

        active_wo_by_asset = {}
        for w in active_wo_qs:
            aid = str(w['asset_id'])
            if aid not in active_wo_by_asset:
                active_wo_by_asset[aid] = {
                    'id': str(w['id']),
                    'code': f"WO-{str(w['id'])[:8].upper()}"
                }

        equipment_list = []
        for a in assets_qs:
            wo_info = active_wo_by_asset.get(str(a.id))
            equipment_list.append({
                "id": str(a.id),
                "name": a.name,
                "serialNumber": a.serial_number or "",
                "qrCode": a.qr_code,
                "model": a.model or "",
                "manufacturer": a.manufacturer or "",
                "status": a.status,
                "coordsX": float(a.coords_x or 0.0),
                "coordsY": float(a.coords_y or 0.0),
                "floorLevel": a.floor_level or location.floor_level or 1,
                "categoryName": a.category.name if a.category else "",
                "hasActiveWorkOrder": bool(wo_info),
                "activeWorkOrderId": wo_info['id'] if wo_info else None,
                "activeWorkOrderCode": wo_info['code'] if wo_info else None
            })

        data = {
            "locationId": str(location.id),
            "code": location.code or "",
            "name": location.name,
            "zoneType": location.zone_type,
            "floorLevel": location.floor_level or 1,
            "centerX": float(location.center_x or 0.0),
            "centerY": float(location.center_y or 0.0),
            "floorplanImage": location.floorplan_image or "",
            "hasFloorplan": bool(location.floorplan_image),
            "vectorPreset": vector_preset,
            "dimensions": {
                "widthMeters": 100.0,
                "heightMeters": 70.0
            },
            "equipmentList": equipment_list
        }
        return success_response(data)


class AssetCategoryListView(APIView):
    # Đọc dữ liệu qua AssetCategoryListView (truy vấn AssetCategory).
    def get(self, request):
        has_cat = HasPermission('asset_category:read')().has_permission(request, self)
        has_asset = HasPermission('asset:read')().has_permission(request, self)
        if not (has_cat or has_asset):
            self.permission_denied(request)
            
        categories = AssetCategory.objects.all()

        try:
            page = int(request.query_params.get('page', 0))
            size = int(request.query_params.get('size', 20))
        except ValueError:
            page, size = 0, 20

        total_elements = categories.count()
        start = page * size
        end = start + size
        categories_page = categories[start:end]

        serializer = AssetCategorySerializer(categories_page, many=True)
        return success_response({
            "content": serializer.data,
            "totalElements": total_elements,
            "page": page,
            "size": size
        })

    # Tiếp nhận và xử lý dữ liệu gửi lên qua AssetCategoryListView (truy vấn AssetCategory).
    @transaction.atomic
    def post(self, request):
        if not HasPermission('asset_category:create')().has_permission(request, self):
            self.permission_denied(request)

        serializer = AssetCategoryCreateUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)
            
        data = serializer.validated_data
        
        if AssetCategory.objects.filter(name=data['name']).exists():
            raise ValidationError("Category name already exists in this tenant")
            
        category = AssetCategory.objects.create(
            name=data['name'],
            description=data.get('description'),
            is_active=data.get('isActive', True)
        )
        
        return success_response(AssetCategorySerializer(category).data, message="Created")

class AssetCategoryDetailView(APIView):
    # Đọc dữ liệu qua AssetCategoryDetailView (truy vấn AssetCategory).
    def get(self, request, category_id):
        has_cat = HasPermission('asset_category:read')().has_permission(request, self)
        has_asset = HasPermission('asset:read')().has_permission(request, self)
        if not (has_cat or has_asset):
            self.permission_denied(request)
            
        try:
            category = AssetCategory.objects.get(id=category_id)
        except AssetCategory.DoesNotExist:
            raise NotFound("Asset category not found")
            
        return success_response(AssetCategorySerializer(category).data)

    # Cập nhật bản ghi qua AssetCategoryDetailView (truy vấn AssetCategory).
    @transaction.atomic
    def put(self, request, category_id):
        if not HasPermission('asset_category:update')().has_permission(request, self):
            self.permission_denied(request)

        try:
            category = AssetCategory.objects.get(id=category_id)
        except AssetCategory.DoesNotExist:
            raise NotFound("Asset category not found")
            
        serializer = AssetCategoryCreateUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)
            
        data = serializer.validated_data
        
        if category.name != data['name'] and AssetCategory.objects.filter(name=data['name']).exists():
            raise ValidationError("Category name already exists in this tenant")
            
        category.name = data['name']
        if 'description' in data:
            category.description = data['description']
        if 'isActive' in data:
            category.is_active = data['isActive']
            
        category.save()
        return success_response(AssetCategorySerializer(category).data)

    # Xử lý yêu cầu xóa qua AssetCategoryDetailView (truy vấn AssetCategory).
    @transaction.atomic
    def delete(self, request, category_id):
        if not HasPermission('asset_category:delete')().has_permission(request, self):
            self.permission_denied(request)

        try:
            category = AssetCategory.objects.get(id=category_id)
        except AssetCategory.DoesNotExist:
            raise ValidationError("Asset category not found")
            
        category.is_active = False
        category.save()
        return success_response(None)


class HierarchyTemplateListView(APIView):
    # Đọc dữ liệu qua HierarchyTemplateListView (truy vấn HierarchyTemplate).
    def get(self, request):
        has_cat = HasPermission('asset_category:read')().has_permission(request, self)
        has_asset = HasPermission('asset:read')().has_permission(request, self)
        if not (has_cat or has_asset):
            self.permission_denied(request)
            
        templates = HierarchyTemplate.objects.all().order_by('path')

        try:
            page = int(request.query_params.get('page', 0))
            size = int(request.query_params.get('size', 20))
        except ValueError:
            page, size = 0, 20

        total_elements = templates.count()
        start = page * size
        end = start + size
        templates_page = templates[start:end]

        serializer = HierarchyTemplateSerializer(templates_page, many=True)
        return success_response({
            "content": serializer.data,
            "totalElements": total_elements,
            "page": page,
            "size": size
        })

    # Tiếp nhận và xử lý dữ liệu gửi lên qua HierarchyTemplateListView (truy vấn HierarchyTemplate).
    @transaction.atomic
    def post(self, request):
        if not HasPermission('asset_category:create')().has_permission(request, self):
            self.permission_denied(request)

        serializer = HierarchyTemplateCreateUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)
            
        data = serializer.validated_data
        
        if HierarchyTemplate.objects.filter(name=data['name']).exists():
            raise ValidationError("Hierarchy template name already exists in this tenant")
            
        path = data.get('path')
        if path and not path.strip():
            path = None
        elif path:
            path = format_to_ltree(path)
            
        template = HierarchyTemplate.objects.create(
            name=data['name'],
            path=path,
            description=data.get('description'),
            is_active=data.get('isActive', True)
        )
        
        return success_response(HierarchyTemplateSerializer(template).data, message="Created")

class HierarchyTemplateDetailView(APIView):
    # Đọc dữ liệu qua HierarchyTemplateDetailView (truy vấn HierarchyTemplate).
    def get(self, request, template_id):
        has_cat = HasPermission('asset_category:read')().has_permission(request, self)
        has_asset = HasPermission('asset:read')().has_permission(request, self)
        if not (has_cat or has_asset):
            self.permission_denied(request)
            
        try:
            template = HierarchyTemplate.objects.get(id=template_id)
        except HierarchyTemplate.DoesNotExist:
            raise ValidationError("Hierarchy template not found")
            
        return success_response(HierarchyTemplateSerializer(template).data)

    # Cập nhật bản ghi qua HierarchyTemplateDetailView (truy vấn HierarchyTemplate).
    @transaction.atomic
    def put(self, request, template_id):
        if not HasPermission('asset_category:update')().has_permission(request, self):
            self.permission_denied(request)

        try:
            template = HierarchyTemplate.objects.get(id=template_id)
        except HierarchyTemplate.DoesNotExist:
            raise NotFound("Hierarchy template not found")
            
        serializer = HierarchyTemplateCreateUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)
            
        data = serializer.validated_data
        
        if template.name != data['name'] and HierarchyTemplate.objects.filter(name=data['name']).exists():
            raise ValidationError("Hierarchy template name already exists in this tenant")
            
        template.name = data['name']
        
        path = data.get('path')
        if path and not path.strip():
            path = None
        elif path:
            path = format_to_ltree(path)
            
        if 'path' in data:
            template.path = path
            
        if 'description' in data:
            template.description = data['description']
            
        if 'isActive' in data:
            template.is_active = data['isActive']
            
        template.save()
        return success_response(HierarchyTemplateSerializer(template).data)

    # Xử lý yêu cầu xóa qua HierarchyTemplateDetailView (truy vấn HierarchyTemplate).
    @transaction.atomic
    def delete(self, request, template_id):
        if not HasPermission('asset_category:delete')().has_permission(request, self):
            self.permission_denied(request)

        try:
            template = HierarchyTemplate.objects.get(id=template_id)
        except HierarchyTemplate.DoesNotExist:
            raise NotFound("Hierarchy template not found")
            
        template.is_active = False
        template.save()
        return success_response(None)

# TRA CỨU | API danh mục phụ tùng và vật tư.
class SparePartListView(APIView):
    # Đọc dữ liệu qua SparePartListView (truy vấn SparePart).
    def get(self, request):
        is_sys_admin = hasattr(request, '_user_permissions_cache') and 'system:admin' in request._user_permissions_cache
        if not (is_sys_admin or HasPermission('inventory:read')().has_permission(request, self)):
            self.permission_denied(request)
            
        parts = SparePart.objects.all()
        serializer = SparePartSerializer(parts, many=True)
        return success_response(serializer.data)

    # Tiếp nhận và xử lý dữ liệu gửi lên qua SparePartListView (truy vấn SparePart, StockTransaction).
    @transaction.atomic
    def post(self, request):
        is_sys_admin = hasattr(request, '_user_permissions_cache') and 'system:admin' in request._user_permissions_cache
        if not (is_sys_admin or HasPermission('inventory:create')().has_permission(request, self)):
            self.permission_denied(request)

        serializer = SparePartCreateUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)
            
        data = serializer.validated_data
        
        loc_id = request.data.get('locationId') or request.data.get('location_id')
        init_qty = Decimal(str(data.get('quantityInStock', 0.0) or 0.0))
        part = SparePart.objects.create(
            name=data['name'],
            part_number=data.get('partNumber'),
            description=data.get('description'),
            location_id=loc_id or None,
            quantity_in_stock=init_qty,
            unit_cost=data.get('unitCost')
        )
        if init_qty > Decimal('0'):
            from assets.models import StockTransaction
            from django.utils import timezone
            u_cost = part.unit_cost or Decimal('0.00')
            StockTransaction.all_objects.create(
                tenant=part.tenant,
                spare_part=part,
                transaction_type='RECEIPT',
                quantity=init_qty,
                unit_price=u_cost,
                total_amount=(init_qty * u_cost).quantize(Decimal('0.01')),
                cost_center_snapshot='INITIAL_STOCK',
                issue_date=timezone.now(),
                is_variance_adjustment=False
            )
        
        return success_response(SparePartSerializer(part).data, message="Created")


class SparePartDetailView(APIView):
    # Cập nhật bản ghi qua SparePartDetailView (truy vấn SparePart, StockTransaction).
    @transaction.atomic
    def put(self, request, part_id):
        is_sys_admin = hasattr(request, '_user_permissions_cache') and 'system:admin' in request._user_permissions_cache
        if not (is_sys_admin or HasPermission('inventory:update')().has_permission(request, self)):
            self.permission_denied(request)

        try:
            part = SparePart.objects.get(id=part_id)
        except SparePart.DoesNotExist:
            raise NotFound("Spare part not found")
            
        serializer = SparePartCreateUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)
            
        data = serializer.validated_data
        
        if 'name' in request.data and data.get('name'):
            part.name = data['name']
        if 'partNumber' in request.data:
            part.part_number = data.get('partNumber')
        if 'description' in request.data:
            part.description = data.get('description')
        if 'locationId' in request.data or 'location_id' in request.data:
            loc_id = request.data.get('locationId') or request.data.get('location_id')
            part.location_id = loc_id or None
        if 'quantityInStock' in request.data and data.get('quantityInStock') is not None:
            old_qty = part.quantity_in_stock or Decimal('0.00')
            new_qty = Decimal(str(data['quantityInStock']))
            if new_qty != old_qty:
                delta_qty = new_qty - old_qty
                part.quantity_in_stock = new_qty
                from assets.models import StockTransaction
                from django.utils import timezone
                u_cost = data.get('unitCost') if ('unitCost' in request.data and data.get('unitCost') is not None) else (part.unit_cost or Decimal('0.00'))
                StockTransaction.all_objects.create(
                    tenant=part.tenant,
                    spare_part=part,
                    transaction_type='ADJUSTMENT',
                    quantity=abs(delta_qty),
                    unit_price=u_cost,
                    total_amount=abs(delta_qty * u_cost).quantize(Decimal('0.01')),
                    cost_center_snapshot='ADJUSTMENT_INCREASE' if delta_qty > 0 else 'ADJUSTMENT_DECREASE',
                    issue_date=timezone.now(),
                    is_variance_adjustment=True
                )
        if 'unitCost' in request.data:
            part.unit_cost = data.get('unitCost')
            
        part.save()

        from notifications.services import notify_spare_part_low_stock
        notify_spare_part_low_stock(part)

        return success_response(SparePartSerializer(part).data)

    # Xử lý yêu cầu xóa qua SparePartDetailView (truy vấn SparePart).
    @transaction.atomic
    def delete(self, request, part_id):
        is_sys_admin = hasattr(request, '_user_permissions_cache') and 'system:admin' in request._user_permissions_cache
        if not (is_sys_admin or HasPermission('inventory:delete')().has_permission(request, self)):
            self.permission_denied(request)

        try:
            part = SparePart.objects.get(id=part_id)
        except SparePart.DoesNotExist:
            raise ValidationError("Spare part not found")
            
        part.delete()
        return success_response(None)

# TRA CỨU | API danh sách tài sản và tạo tài sản.
class AssetListView(APIView):
    # Đọc dữ liệu qua AssetListView (truy vấn Asset).
    def get(self, request):
        if not HasPermission('asset:read')().has_permission(request, self):
            self.permission_denied(request)
            
        assets = Asset.objects.filter(is_active=True)

        try:
            page = int(request.query_params.get('page', 0))
            size = int(request.query_params.get('size', 20))
        except ValueError:
            page, size = 0, 20

        total_elements = assets.count()
        total_pages = (total_elements + size - 1) // size if size > 0 else 1
        is_last = (page + 1) >= total_pages or total_elements == 0

        start = page * size
        end = start + size
        assets_page = assets[start:end]

        serializer = AssetSerializer(assets_page, many=True)
        return success_response({
            "content": serializer.data,
            "totalElements": total_elements,
            "totalPages": total_pages,
            "page": page,
            "size": size,
            "last": is_last
        })

    # Tiếp nhận và xử lý dữ liệu gửi lên qua AssetListView (truy vấn Asset).
    @transaction.atomic
    def post(self, request):
        if not HasPermission('asset:create')().has_permission(request, self):
            self.permission_denied(request)

        serializer = AssetCreateUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)
            
        data = serializer.validated_data
        
        qr_code = data.get('qrCode')
        if not qr_code:
            import uuid
            qr_code = "AST-" + str(uuid.uuid4())[:8].upper()
            while Asset.objects.filter(qr_code=qr_code).exists():
                qr_code = "AST-" + str(uuid.uuid4())[:8].upper()

        if Asset.objects.filter(qr_code=qr_code).exists():
            raise ValidationError("QR Code must be unique")
            
        parent_id = data.get('parentId')
        if parent_id:
            parent_id = format_to_ltree(parent_id)
            
        asset = Asset.objects.create(
            name=data['name'],
            category_id=data.get('categoryId'),
            parent_id=parent_id,
            serial_number=data.get('serialNumber'),
            model=data.get('model'),
            manufacturer=data.get('manufacturer'),
            purchase_date=data.get('purchaseDate'),
            value=data.get('value'),
            status=data.get('status', 'OPERATIONAL'),
            asset_type=data.get('assetType', 'MACHINERY'),
            duty_cycle_ratio=data.get('dutyCycleRatio', 1.0),
            location_id=data.get('locationId'),
            hierarchy_template_id=data.get('hierarchyTemplateId'),
            qr_code=qr_code,
            is_active=data.get('isActive', True),
            require_ble_beacon=data.get('requireBleBeacon', True),
            ble_beacon_uuid=data.get('bleBeaconUuid') or 'e2c56db5-dffb-48d2-b060-d0f5a71096e0',
            ble_mac_address=data.get('bleMacAddress')
        )
        
        return success_response(AssetSerializer(asset).data, message="Created")


# TRA CỨU | API xử lý một tài sản theo mã định danh.
class AssetDetailView(APIView):
    # Đọc dữ liệu qua AssetDetailView (truy vấn Asset).
    def get(self, request, asset_id):
        if not HasPermission('asset:read')().has_permission(request, self):
            self.permission_denied(request)
            
        try:
            asset = Asset.objects.get(id=asset_id, is_active=True)
        except Asset.DoesNotExist:
            raise NotFound("Asset not found")
            
        return success_response(AssetSerializer(asset).data)

    # Cập nhật bản ghi qua AssetDetailView (truy vấn Asset).
    @transaction.atomic
    def put(self, request, asset_id):
        if not HasPermission('asset:update')().has_permission(request, self):
            self.permission_denied(request)

        try:
            asset = Asset.objects.get(id=asset_id, is_active=True)
        except Asset.DoesNotExist:
            raise NotFound("Asset not found")
            
        serializer = AssetCreateUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(serializer.errors)
            
        data = serializer.validated_data
        
        if 'qrCode' in data and data['qrCode'] != asset.qr_code:
            if Asset.objects.filter(qr_code=data['qrCode']).exists():
                raise ValidationError("QR Code must be unique")
            asset.qr_code = data['qrCode']
            
        asset.name = data['name']
        
        if 'categoryId' in data:
            asset.category_id = data['categoryId']
            
        if 'parentId' in data:
            parent_id = data['parentId']
            if parent_id:
                parent_id = format_to_ltree(parent_id)
            asset.parent_id = parent_id
            
        if 'serialNumber' in data:
            asset.serial_number = data['serialNumber']
            
        if 'model' in data:
            asset.model = data['model']
            
        if 'manufacturer' in data:
            asset.manufacturer = data['manufacturer']
            
        if 'purchaseDate' in data:
            asset.purchase_date = data['purchaseDate']
            
        if 'value' in data:
            asset.value = data['value']
            
        if 'status' in data:
            asset.status = data['status']
            
        if 'locationId' in data:
            asset.location_id = data['locationId']
            
        if 'hierarchyTemplateId' in data:
            asset.hierarchy_template_id = data['hierarchyTemplateId']
            
        if 'isActive' in data:
            asset.is_active = data['isActive']
            
        if 'assetType' in data:
            asset.asset_type = data['assetType']

        if 'dutyCycleRatio' in data:
            asset.duty_cycle_ratio = data['dutyCycleRatio']

        if 'requireBleBeacon' in data:
            asset.require_ble_beacon = data['requireBleBeacon']
        if 'bleBeaconUuid' in data:
            asset.ble_beacon_uuid = data['bleBeaconUuid']
        if 'bleMacAddress' in data:
            asset.ble_mac_address = data['bleMacAddress']
            
        asset.save()
        return success_response(AssetSerializer(asset).data)

    # Xử lý yêu cầu xóa qua AssetDetailView (truy vấn Asset).
    @transaction.atomic
    def delete(self, request, asset_id):
        if not HasPermission('asset:delete')().has_permission(request, self):
            self.permission_denied(request)

        try:
            asset = Asset.objects.get(id=asset_id, is_active=True)
        except Asset.DoesNotExist:
            raise NotFound("Asset not found")
            
        asset.is_active = False
        asset.save()
        return success_response(None)

# TRA CỨU | API số đo cảm biến của tài sản.
class MeterReadingListView(APIView):
    # Đọc dữ liệu qua MeterReadingListView (truy vấn Asset, MeterReading).
    def get(self, request, asset_id):
        if not HasPermission('asset:read')().has_permission(request, self):
            self.permission_denied(request)
            
        try:
            asset = Asset.objects.get(id=asset_id, is_active=True)
        except Asset.DoesNotExist:
            raise NotFound("Asset not found")
            
        readings = MeterReading.objects.filter(asset=asset).order_by('-reading_date')
        serializer = MeterReadingSerializer(readings, many=True)
        return success_response(serializer.data)

    # Tiếp nhận và xử lý dữ liệu gửi lên qua MeterReadingListView (truy vấn Asset, WorkOrder).
    @transaction.atomic
    def post(self, request, asset_id):
        if not (HasPermission('asset:update')().has_permission(request, self) or HasPermission('work_order:execute')().has_permission(request, self)):
            self.permission_denied(request)
            
        try:
            asset = Asset.objects.get(id=asset_id, is_active=True)
        except Asset.DoesNotExist:
            raise NotFound("Asset not found")

        serializer = MeterReadingCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
            
        data = serializer.validated_data
        from django.utils import timezone

        # Chuẩn bị danh sách chỉ số đo kiểm tra
        if data.get('readings'):
            readings_data = data['readings']
        else:
            val = data.get('value')
            if val is None:
                val = data.get('readingValue')
            if val is None:
                raise ValidationError("Thiếu giá trị đo đạc (value hoặc readingValue).")
            readings_data = [{
                'metricCode': data.get('metricCode', 'VIBRATION'),
                'value': val,
                'unit': data.get('unit'),
                'remarks': data.get('remarks')
            }]

        machine_state = data.get('machineState', 'RUNNING')
        ambient_temp = data.get('ambientTemperature')
        load_factor = None
        for _lf_k in ('loadFactor', 'load_factor'):
            if _lf_k in data and data[_lf_k] is not None:
                load_factor = data[_lf_k]
                break
            if _lf_k in request.data and request.data[_lf_k] is not None:
                load_factor = request.data[_lf_k]
                break
        if load_factor is None:
            load_factor = 1.0
        rec_time = data.get('recordedAt') or data.get('readingDate') or timezone.now()

        # Liên kết với Work Order nếu được gửi lên từ quy trình bảo dưỡng
        work_order = None
        work_order_id = data.get('workOrderId') or data.get('work_order_id') or request.data.get('workOrderId') or request.data.get('work_order_id')
        if work_order_id:
            from workorders.models import WorkOrder
            work_order = WorkOrder.objects.filter(id=work_order_id, tenant_id=asset.tenant_id).first()
            if not work_order:
                raise ValidationError("Work Order không tồn tại hoặc không thuộc phân vùng dữ liệu của tài sản.")
            if work_order.asset_id != asset.id:
                raise ValidationError(f"Work Order {work_order.code or work_order_id} không thuộc tài sản này ({asset.code or asset.id}).")
            if work_order.status in ('CANCELLED', 'CANCELED'):
                raise ValidationError(f"Không thể liên kết số đo với Work Order đã bị hủy ({work_order.code or work_order_id}).")

        # Thực thi qua ConditionMonitoringEngine
        result = ConditionMonitoringEngine.process_readings(
            asset=asset,
            readings_data=readings_data,
            machine_state=machine_state,
            ambient_temperature=ambient_temp,
            load_factor=float(load_factor),
            recorded_at=rec_time,
            recorded_by=request.user if request.user and request.user.is_authenticated else None,
            tenant=asset.tenant,
            work_order=work_order
        )

        return success_response(result, message="Created")


class AssetAnomalyHistoryView(APIView):
    # Đọc dữ liệu qua AssetAnomalyHistoryView (truy vấn Asset, MeterReading, AssetAnomalyAlert).
    def get(self, request, asset_id):
        if not HasPermission('asset:read')().has_permission(request, self):
            self.permission_denied(request)

        try:
            asset = Asset.objects.get(id=asset_id, is_active=True)
        except Asset.DoesNotExist:
            raise NotFound("Asset not found")

        readings = MeterReading.objects.filter(asset=asset).order_by('-reading_date')[:50]
        alerts = AssetAnomalyAlert.objects.filter(asset=asset).order_by('-last_detected_at')[:20]

        # Tính toán đường xu hướng Theil-Sen cho độ rung
        vib_readings = list(MeterReading.objects.filter(
            asset=asset,
            metric_code='VIBRATION',
            machine_state='RUNNING',
            is_pre_repair=False,
            is_suppressed=False
        ).order_by('reading_date'))

        from algorithms.anomaly_detection.iso_standards import get_iso_thresholds_for_asset
        iso_cfg = get_iso_thresholds_for_asset(asset)
        ab_lim = iso_cfg.get("zone_ab_limit", 2.8)
        c_lim = iso_cfg.get("zone_c_limit", 7.1)
        std_name = iso_cfg.get("standard", "ISO 10816-3")

        trend_summary = None
        if len(vib_readings) >= 5:
            trend_summary = evaluate_trend_drift(
                timestamps=[r.reading_date for r in vib_readings],
                values=[float(r.reading_value) for r in vib_readings],
                limit_value=c_lim
            )

        data = {
            "assetId": str(asset.id),
            "assetName": asset.name,
            "isStaticAsset": is_static_asset(asset),
            "readings": MeterReadingSerializer(readings, many=True).data,
            "alerts": AssetAnomalyAlertSerializer(alerts, many=True).data,
            "trendDrift": trend_summary,
            "isoBenchmark": {
                "standard": std_name,
                "metric": "VIBRATION",
                "zones": [
                    {"zone": "ZONE_AB", "range": f"< {ab_lim} mm/s", "label": "Tốt / Đạt chuẩn", "color": "green"},
                    {"zone": "ZONE_C", "range": f"{ab_lim} - {c_lim} mm/s", "label": "Cảnh báo - Cần theo dõi", "color": "yellow"},
                    {"zone": "ZONE_D", "range": f"> {c_lim} mm/s", "label": "Nguy hiểm - Dừng máy khẩn cấp", "color": "red"}
                ]
            }
        }
        return success_response(data)


# TRA CỨU | API phản hồi cảnh báo bất thường cảm biến.
class ConditionMonitoringAlertFeedbackView(APIView):
    # Tiếp nhận và xử lý dữ liệu gửi lên qua ConditionMonitoringAlertFeedbackView (truy vấn AssetAnomalyAlert).
    def post(self, request, alert_id):
        if not (HasPermission('asset:update')().has_permission(request, self) or HasPermission('work_order:update')().has_permission(request, self)):
            self.permission_denied(request)

        user_tenant = getattr(request.user, 'tenant', None)
        try:
            if user_tenant and not getattr(request.user, 'is_superuser', False):
                alert = AssetAnomalyAlert.objects.get(id=alert_id, tenant=user_tenant)
            else:
                alert = AssetAnomalyAlert.objects.get(id=alert_id)
        except AssetAnomalyAlert.DoesNotExist:
            raise ValidationError("Alert not found")

        feedback = str(request.data.get('feedback') or request.data.get('status') or '').strip().upper()
        notes = request.data.get('notes', '')

        # Quy Tắc 8 & TC-ANOM-08: Quản đốc đánh dấu Báo động giả
        if feedback in ('FALSE_ALARM', 'FALSE_POSITIVE', 'SPURIOUS'):
            alert.status = 'FALSE_ALARM'
            alert.is_suppressed = True
            if alert.reading:
                alert.reading.is_suppressed = True
                alert.reading.save()
            if notes:
                alert.message = f"{alert.message or ''} [Quản đốc phản hồi: {notes}]".strip()
            alert.save()
        elif feedback in ('CONFIRMED', 'ACKNOWLEDGED'):
            alert.status = 'ACKNOWLEDGED'
            if notes:
                alert.message = f"{alert.message or ''} [Quản đốc xác nhận: {notes}]".strip()
            alert.save()
        elif feedback == 'RESOLVED':
            alert.status = 'RESOLVED'
            alert.save()
        else:
            raise ValidationError(f"Phản hồi không hợp lệ: {feedback}. Hỗ trợ: FALSE_ALARM, CONFIRMED, RESOLVED")

        return success_response(AssetAnomalyAlertSerializer(alert).data, message="Phản hồi đã được ghi nhận")

# TRA CỨU | API cây phân cấp tài sản và vị trí.
class AssetTreeView(APIView):
    # Đọc dữ liệu qua AssetTreeView (truy vấn Location, Asset).
    def get(self, request):
        if not HasPermission('asset:read')().has_permission(request, self):
            self.permission_denied(request)

        all_locations = list(Location.objects.filter(is_active=True))
        loc_map = {loc.id: loc for loc in all_locations}
        
        assets_qs = Asset.objects.filter(is_active=True)
        status_param = request.query_params.get('status')
        if status_param:
            assets_qs = assets_qs.filter(status=status_param.upper())
            
        category_id = request.query_params.get('categoryId')
        if category_id:
            assets_qs = assets_qs.filter(category_id=category_id)
            
        filtered_assets = list(assets_qs)
        search = request.query_params.get('search')
        search_lower = search.lower() if search else None
        
        matching_assets = []
        
        # Ghép đường dẫn đầy đủ theo các cấp cha.
        def get_full_path(l):
            if not l: return ""
            if l.parent_id:
                return f"{l.parent_id}.{format_to_ltree(l.name)}"
            return format_to_ltree(l.name)

        for a in filtered_assets:
            matches = True
            if search_lower:
                asset_matches = False
                if a.name and search_lower in a.name.lower(): asset_matches = True
                elif a.serial_number and search_lower in a.serial_number.lower(): asset_matches = True
                elif a.qr_code and search_lower in a.qr_code.lower(): asset_matches = True
                
                if not asset_matches:
                    ancestor_matches = False
                    loc = a.location
                    while loc:
                        if loc.name and search_lower in loc.name.lower():
                            ancestor_matches = True
                            break
                        if loc.parent_id:
                            parent_path = loc.parent_id
                            loc = next((l for l in all_locations if get_full_path(l) == parent_path), None)
                        else:
                            loc = None
                    if not ancestor_matches:
                        matches = False
                        
            if matches:
                matching_assets.append(a)
                
        visible_loc_ids = set()
        
        for a in matching_assets:
            if a.location_id:
                loc = loc_map.get(a.location_id)
                while loc:
                    visible_loc_ids.add(loc.id)
                    if loc.parent_id:
                        parent_path = loc.parent_id
                        loc = next((l for l in all_locations if get_full_path(l) == parent_path), None)
                    else:
                        loc = None
                        
        if search_lower:
            for loc in all_locations:
                if loc.name and search_lower in loc.name.lower():
                    curr = loc
                    while curr:
                        visible_loc_ids.add(curr.id)
                        if curr.parent_id:
                            parent_path = curr.parent_id
                            curr = next((l for l in all_locations if get_full_path(l) == parent_path), None)
                        else:
                            curr = None
        else:
            if not status_param and not category_id:
                for l in all_locations:
                    visible_loc_ids.add(l.id)
                    
        root_nodes = []
        node_map = {}
        
        serialized_assets_cache = {a.id: AssetSerializer(a).data for a in matching_assets}
        
        for loc in all_locations:
            if loc.id not in visible_loc_ids: continue
            
            loc_assets = [serialized_assets_cache[a.id] for a in matching_assets if a.location_id == loc.id]
            
            node = {
                "id": loc.id,
                "name": loc.name,
                "parentId": loc.parent_id,
                "isActive": loc.is_active,
                "assets": loc_assets,
                "children": []
            }
            node_map[loc.id] = node
            
        for loc in all_locations:
            if loc.id not in visible_loc_ids: continue
            
            node = node_map[loc.id]
            if not loc.parent_id:
                root_nodes.append(node)
            else:
                parent_node = None
                parent_path = loc.parent_id
                for p_loc in all_locations:
                    if p_loc.id in visible_loc_ids:
                        if get_full_path(p_loc) == parent_path:
                            parent_node = node_map.get(p_loc.id)
                            break
                if parent_node:
                    parent_node['children'].append(node)
                else:
                    root_nodes.append(node)
                    
        unassigned_assets = [serialized_assets_cache[a.id] for a in matching_assets if not a.location_id]
        
        return success_response({
            "locations": root_nodes,
            "unassignedAssets": unassigned_assets
        })

# TRA CỨU | API tạo mã QR tài sản.
class AssetQRCodeView(APIView):
    # Đọc dữ liệu qua AssetQRCodeView (truy vấn Asset).
    def get(self, request, qr_code):
        if not HasPermission('asset:read')().has_permission(request, self):
            self.permission_denied(request)
            
        try:
            asset = Asset.objects.get(qr_code=qr_code, is_active=True)
        except Asset.DoesNotExist:
            raise ValidationError("Asset not found")
            
        return success_response(AssetSerializer(asset).data)

# TRA CỨU | API nhập danh sách tài sản từ tệp.
class AssetImportView(APIView):
    # Tiếp nhận và xử lý dữ liệu gửi lên qua AssetImportView (truy vấn AssetCategory, HierarchyTemplate, Location).
    @transaction.atomic
    def post(self, request):
        if not HasPermission('asset:create')().has_permission(request, self):
            self.permission_denied(request)
            
        file_obj = request.FILES.get('file')
        if not file_obj:
            raise ValidationError("No file uploaded")

        import csv
        import io
        from datetime import datetime
        import uuid
        
        success_count = 0
        failure_count = 0
        errors = []
        
        try:
            decoded_file = file_obj.read().decode('utf-8')
            io_string = io.StringIO(decoded_file)
            reader = csv.reader(io_string, delimiter=',', quotechar='"')
            
            is_first = True
            line_number = 0
            
            for line in reader:
                line_number += 1
                if is_first:
                    is_first = False
                    continue
                    
                if not line or (len(line) == 1 and not line[0].strip()):
                    continue
                    
                if len(line) < 1:
                    failure_count += 1
                    errors.append(f"Line {line_number}: Missing asset name")
                    continue
                    
                name = line[0].strip()
                if not name:
                    failure_count += 1
                    errors.append(f"Line {line_number}: Asset name cannot be empty")
                    continue
                    
                asset = Asset(name=name)
                
                if len(line) > 1 and line[1].strip():
                    cat = AssetCategory.objects.filter(name=line[1].strip()).first()
                    if cat: asset.category = cat
                    
                if len(line) > 2 and line[2].strip():
                    tmp = HierarchyTemplate.objects.filter(name=line[2].strip()).first()
                    if tmp: asset.hierarchy_template = tmp
                    
                if len(line) > 3: asset.serial_number = line[3].strip()
                if len(line) > 4: asset.model = line[4].strip()
                if len(line) > 5: asset.manufacturer = line[5].strip()
                
                if len(line) > 6 and line[6].strip():
                    try:
                        asset.purchase_date = datetime.strptime(line[6].strip(), '%Y-%m-%d').date()
                    except ValueError:
                        pass
                        
                if len(line) > 7 and line[7].strip():
                    try:
                        from decimal import Decimal
                        asset.value = Decimal(line[7].strip())
                    except Exception:
                        pass
                        
                if len(line) > 8 and line[8].strip():
                    status_val = line[8].strip().upper()
                    if status_val in dict(Asset.STATUS_CHOICES):
                        asset.status = status_val
                    else:
                        asset.status = 'OPERATIONAL'
                else:
                    asset.status = 'OPERATIONAL'
                    
                if len(line) > 9 and line[9].strip():
                    loc = Location.objects.filter(name=line[9].strip()).first()
                    if loc: asset.location = loc
                    
                is_active = True
                if len(line) > 11 and line[11].strip():
                    is_active_str = line[11].strip().lower()
                    if is_active_str == 'false':
                        is_active = False
                asset.is_active = is_active
                
                asset.qr_code = "AST-" + str(uuid.uuid4())[:8].upper()
                asset.save()
                success_count += 1
                
        except Exception as e:
            failure_count += 1
            errors.append(f"Failed to parse CSV file: {str(e)}")
            
        return success_response({
            "totalProcessed": success_count + failure_count,
            "successCount": success_count,
            "errorCount": failure_count,
            "errors": errors
        })

# TRA CỨU | API xuất danh sách tài sản.
class AssetExportView(APIView):
    # Đọc dữ liệu qua AssetExportView (truy vấn Asset).
    def get(self, request):
        if not HasPermission('asset:read')().has_permission(request, self):
            self.permission_denied(request)
            
        from django.http import HttpResponse
        import csv
        
        response = HttpResponse(content_type='text/csv; charset=UTF-8')
        response['Content-Disposition'] = 'attachment; filename="assets_export.csv"'
        
        writer = csv.writer(response, delimiter=',', quotechar='"', quoting=csv.QUOTE_MINIMAL)
        header = [
            "Name", "Category", "Template", "Serial Number", "Model", 
            "Manufacturer", "Purchase Date", "Value", "Status", "Location", 
            "QR Code", "IsActive"
        ]
        writer.writerow(header)
        
        assets = Asset.objects.all()
        for a in assets:
            row = [
                a.name or "",
                a.category.name if a.category else "",
                a.hierarchy_template.name if a.hierarchy_template else "",
                a.serial_number or "",
                a.model or "",
                a.manufacturer or "",
                str(a.purchase_date) if a.purchase_date else "",
                str(a.value) if a.value else "",
                a.status or "",
                a.location.name if a.location else "",
                a.qr_code or "",
                "true" if a.is_active else "false"
            ]
            writer.writerow(row)
            
        return response

class AssetImportTemplateView(APIView):
    # Đọc dữ liệu qua AssetImportTemplateView.
    def get(self, request):
        if not HasPermission('asset:create')().has_permission(request, self):
            self.permission_denied(request)
            
        from django.http import HttpResponse
        import csv
        
        response = HttpResponse(content_type='text/csv; charset=UTF-8')
        response['Content-Disposition'] = 'attachment; filename="assets_import_template.csv"'
        
        writer = csv.writer(response, delimiter=',', quotechar='"', quoting=csv.QUOTE_MINIMAL)
        header = [
            "Name", "Category", "Template", "Serial Number", "Model", 
            "Manufacturer", "Purchase Date", "Value", "Status", "Location", 
            "QR Code", "IsActive"
        ]
        writer.writerow(header)
        
        # Dòng mẫu minh họa định dạng nhập liệu
        sample_row = [
            "Sample Asset", "Category Name", "Template Name", "SN-12345", "Model-X",
            "Manufacturer Y", "2023-01-01", "1000.50", "OPERATIONAL", "Location Z",
            "", "true"
        ]
        writer.writerow(sample_row)
        
        return response


from algorithms.predictive_rul import RULPredictiveService, PredictiveRULGuardrails
from algorithms.predictive_rul.model import NumpyLSTMRULPredictor
from algorithms.predictive_rul.constants import COLD_START_MIN_SAMPLES
from assets.serializers import AssetRulPredictionSerializer

class AssetRulPredictionDetailView(APIView):
    # Đọc dữ liệu qua AssetRulPredictionDetailView (truy vấn Asset, AssetRulPrediction, MeterReading).
    def get(self, request, asset_id):
        if not HasPermission('asset:read')().has_permission(request, self):
            self.permission_denied(request)

        try:
            asset = Asset.objects.get(id=asset_id, is_active=True)
        except Asset.DoesNotExist:
            raise NotFound("Asset not found")

        tenant = getattr(request.user, 'tenant', None)
        if tenant and not getattr(tenant, 'enable_ai_rul', True):
            return success_response({
                "assetId": str(asset.id),
                "assetName": asset.name,
                "currentStatus": asset.status,
                "aiEnabled": False,
                "operatingRulDays": None,
                "calendarRulDays": None,
                "riskLevel": "DISABLED",
                "message": "Thuật toán AI Dự đoán Tuổi thọ Còn lại (RUL) đang tạm tắt theo cài đặt tổ chức. Hệ thống áp dụng quy trình bảo trì định kỳ truyền thống.",
                "recommendedAction": "Thuật toán AI Dự đoán Tuổi thọ Còn lại (RUL) đang tạm tắt theo cài đặt tổ chức. Hệ thống áp dụng quy trình bảo trì định kỳ truyền thống.",
                "modelMetadata": NumpyLSTMRULPredictor.get_model_metadata(),
                "sensorDiagnostics": None,
                "history": []
            })

        # Kiểm tra tài sản tĩnh
        is_machinery, static_err = PredictiveRULGuardrails.validate_asset_machinery_type(asset)
        if not is_machinery:
            return error_response(message=static_err, status_code=400)

        # Lấy bản ghi dự đoán RUL gần nhất (nếu có)
        latest_pred = AssetRulPrediction.objects.filter(asset=asset).order_by('-created_at').first()
        
        # Nếu chưa có bản ghi nào và chưa từng tính RUL
        if not latest_pred and asset.current_rul_days is None and asset.rul_risk_level != 'CALIBRATING':
            try:
                result = RULPredictiveService.predict_asset_rul(asset=asset, trigger_source='MANUAL', current_user=request.user)
                return success_response(result.get('data', {}))
            except Exception:
                pass

        # Thống kê chuẩn xác chu kỳ đo đa kênh RUNNING hiện có trên thiết bị
        readings_qs = MeterReading.objects.filter(asset=asset, is_suppressed=False).order_by('reading_date')
        raw_readings_list = list(readings_qs)
        raw_running_count = sum(
            1 for r in raw_readings_list
            if str(getattr(r, 'machine_state', 'RUNNING') or 'RUNNING').upper().strip() == 'RUNNING'
            and not getattr(r, 'is_pre_repair', False)
            and not getattr(r, 'is_suppressed', False)
        )
        grouped_cycles = PredictiveRULGuardrails.filter_running_meter_readings(raw_readings_list)
        running_count = len(grouped_cycles)
        sensor_diagnostics = PredictiveRULGuardrails.analyze_grouped_channel_completeness(
            grouped_cycles,
            raw_running_count=raw_running_count
        )
        model_metadata = NumpyLSTMRULPredictor.get_model_metadata()

        # Lấy lịch sử 10 lần dự đoán gần nhất để vẽ biểu đồ suy thoái
        history = list(AssetRulPrediction.objects.filter(asset=asset).order_by('-created_at')[:10])
        history.reverse()

        spare_part = asset.primary_spare_part
        lead_time = int(spare_part.lead_time_days) if spare_part else 7
        crit_threshold = PredictiveRULGuardrails.calculate_dynamic_critical_threshold(lead_time)
        stock_qty = float(spare_part.quantity_in_stock) if spare_part else 0.0

        is_cold_start, cold_msg = PredictiveRULGuardrails.check_cold_start_bypass(running_count)
        if is_cold_start:
            rec_message = cold_msg
        elif asset.rul_risk_level == 'CALIBRATING':
            rec_message = (
                "Đã đủ chu kỳ đo RUNNING tối thiểu. Nhấn 'Chạy AI RUL' để kích hoạt đánh giá tham khảo "
                "từ nguyên mẫu NumpyLSTMRULPredictor."
            )
        else:
            rec_message = (
                "Kết quả tham khảo từ nguyên mẫu NumpyLSTMRULPredictor (trọng số khởi tạo + hiệu chỉnh heuristic theo rung/nhiệt). "
                "Cần đối chiếu với ngưỡng ISO 10816 và tình trạng kiểm định hiện trường."
            )

        effective_op_rul = None if is_cold_start else asset.current_rul_days
        effective_cal_rul = None if is_cold_start else asset.current_rul_calendar_days
        effective_conf_lower = None if is_cold_start else asset.rul_confidence_lower
        effective_conf_upper = None if is_cold_start else asset.rul_confidence_upper
        effective_std_dev = 0.0 if is_cold_start else (latest_pred.std_deviation if latest_pred else 0.0)
        effective_high_uncertainty = False if is_cold_start else (bool(latest_pred.std_deviation > 10.0) if latest_pred else False)
        effective_risk_level = 'CALIBRATING' if is_cold_start else asset.rul_risk_level
        effective_phantom = False if is_cold_start else asset.is_phantom_recovery
        effective_rapid = False if is_cold_start else asset.rapid_degradation_alert
        effective_rapid_rate = None if is_cold_start else (latest_pred.rapid_degradation_rate if latest_pred else None)

        data = {
            "assetId": str(asset.id),
            "assetName": asset.name,
            "currentStatus": asset.status,
            "aiEnabled": True,
            "operatingRulDays": effective_op_rul,
            "calendarRulDays": effective_cal_rul,
            "dutyCycleRatio": asset.duty_cycle_ratio,
            "validRunningSamples": running_count,
            "rawRunningReadingsCount": raw_running_count,
            "requiredSamplesThreshold": COLD_START_MIN_SAMPLES,
            "confidenceInterval": {
                "lower": effective_conf_lower,
                "upper": effective_conf_upper,
                "stdDeviation": effective_std_dev,
                "isHighUncertainty": effective_high_uncertainty,
            },
            "riskLevel": effective_risk_level,
            "isPhantomRecovery": effective_phantom,
            "rapidDegradationAlert": effective_rapid,
            "rapidDegradationRate": effective_rapid_rate,
            "lastEvaluatedAt": asset.last_rul_predicted_at.isoformat() if asset.last_rul_predicted_at else None,
            "sparePartStatus": {
                "partId": str(spare_part.id) if spare_part else None,
                "partName": spare_part.name if spare_part else None,
                "availableQuantity": stock_qty,
                "leadTimeDays": lead_time,
                "dynamicCriticalThreshold": crit_threshold,
                "isStockSufficient": bool(stock_qty >= 1.0)
            },
            "history": AssetRulPredictionSerializer(history, many=True).data,
            "activeWorkOrderId": str(latest_pred.work_order_id) if latest_pred and latest_pred.work_order_id else None,
            "activeWorkOrderCode": latest_pred.work_order.code if latest_pred and latest_pred.work_order else None,
            "recommendedAction": rec_message,
            "modelMetadata": model_metadata,
            "sensorDiagnostics": sensor_diagnostics,
        }
        return success_response(data)


# TRA CỨU | API chạy dự đoán tuổi thọ còn lại RUL cho một tài sản.
class AssetRulPredictionRunView(APIView):
    # Tiếp nhận và xử lý dữ liệu gửi lên qua AssetRulPredictionRunView (truy vấn Asset).
    def post(self, request, asset_id):
        if not HasPermission('asset:update')().has_permission(request, self):
            self.permission_denied(request)

        try:
            asset = Asset.objects.get(id=asset_id, is_active=True)
        except Asset.DoesNotExist:
            raise NotFound("Asset not found")

        tenant = getattr(request.user, 'tenant', None)
        if tenant and not getattr(tenant, 'enable_ai_rul', True):
            return error_response(message="Thuật toán Dự đoán Tuổi thọ Còn lại (RUL) đang tạm tắt trong Cài đặt tổ chức.", status_code=400)

        custom_load = request.data.get('loadFactor') or request.data.get('load_factor')
        if custom_load is not None:
            try:
                custom_load = float(custom_load)
            except (ValueError, TypeError):
                custom_load = None

        result = RULPredictiveService.predict_asset_rul(
            asset=asset,
            trigger_source='MANUAL',
            custom_load_factor=custom_load,
            current_user=request.user
        )
        return success_response(result.get('data', {}), message="Dự đoán RUL thành công")


class AssetRulOverridePhantomView(APIView):
    # Tiếp nhận và xử lý dữ liệu gửi lên qua AssetRulOverridePhantomView (truy vấn Asset, AssetRulPrediction).
    def post(self, request, asset_id):
        if not HasPermission('asset:update')().has_permission(request, self):
            self.permission_denied(request)

        try:
            asset = Asset.objects.get(id=asset_id, is_active=True)
        except Asset.DoesNotExist:
            raise NotFound("Asset not found")

        reason = str(request.data.get('reason') or '').strip()
        if not reason:
            raise ValidationError({"reason": "Bắt buộc phải nhập lý do kỹ thuật để xác thực ghi đè Phantom Recovery."})

        # Ghi đè cờ hồi phục ảo
        asset.is_phantom_recovery = False
        asset.save(update_fields=['is_phantom_recovery', 'updated_at'])

        # Cập nhật bản ghi prediction gần nhất nếu có
        latest_pred = AssetRulPrediction.objects.filter(asset=asset, is_phantom_recovery=True).first()
        if latest_pred:
            latest_pred.is_phantom_recovery = False
            latest_pred.action_taken = f"OVERRIDDEN_BY_MANAGER: {reason}"
            latest_pred.save(update_fields=['is_phantom_recovery', 'action_taken'])

        return success_response({
            "assetId": str(asset.id),
            "isPhantomRecovery": False,
            "overrideReason": reason
        }, message="Đã xác thực bỏ qua cảnh báo Phantom Recovery.")


class CriticalAssetsRulListView(APIView):
    # Đọc dữ liệu qua CriticalAssetsRulListView (truy vấn Asset).
    def get(self, request):
        if not HasPermission('asset:read')().has_permission(request, self):
            self.permission_denied(request)

        cur_tenant = getattr(request.user, 'tenant', None)
        qs = Asset.objects.filter(is_active=True)
        if cur_tenant and not getattr(request.user, 'is_superuser', False):
            qs = qs.filter(tenant=cur_tenant)

        # Lọc các thiết bị có nguy cơ cao (HIGH / CRITICAL) hoặc có cảnh báo gia tốc suy thoái đột biến
        critical_assets = qs.filter(
            models.Q(rul_risk_level__in=['HIGH', 'CRITICAL']) |
            models.Q(rapid_degradation_alert=True)
        ).select_related('category', 'location', 'primary_spare_part').order_by('current_rul_days')

        data = AssetSerializer(critical_assets, many=True).data
        return success_response(data)



# TRA CỨU | API cảnh báo cảm biến IoT.
class IoTSensorAlertView(APIView):
    """
    Endpoint tiếp nhận dữ liệu đo đạc và cảnh báo từ thiết bị IoT (ESP32).
    - Hoàn toàn động (Dynamic): Không gán cứng tenant, asset, hay ngưỡng cảnh báo.
    - Gửi thông báo 1 lần duy nhất khi phát hiện thông số vượt ngưỡng.
    - Không gửi thông báo nhắc nhở rác, không tự động gửi thông báo khôi phục khi chưa có kiểm tra hiện trường.
    """
    permission_classes = []

    # Tiếp nhận và xử lý dữ liệu gửi lên qua IoTSensorAlertView (truy vấn Tenant, Asset, MeterReading).
    def post(self, request):
        data = request.data or {}
        asset_code = str(data.get('asset_code', '')).strip()
        tenant_code = str(data.get('tenant_code', '')).strip()

        if not tenant_code:
            return error_response(
                message="Thiếu thông tin 'tenant_code' từ thiết bị IoT.",
                status_code=status.HTTP_400_BAD_REQUEST
            )
        if not asset_code:
            return error_response(
                message="Thiếu thông tin 'asset_code' từ thiết bị IoT.",
                status_code=status.HTTP_400_BAD_REQUEST
            )

        # 1. Định danh Tenant hoàn toàn động (hỗ trợ tenant_code chính xác, UUID, hoặc tên/tiền tố viết tắt)
        from core.models import Tenant
        target_tenant = (
            Tenant.objects.filter(tenant_code__iexact=tenant_code).first() or
            (Tenant.objects.filter(id=tenant_code).first() if len(tenant_code) == 36 else None) or
            Tenant.objects.filter(tenant_code__icontains=tenant_code).first() or
            Tenant.objects.filter(name__icontains=tenant_code).first()
        )

        # 2. Định danh tài sản Asset hoàn toàn động (theo qr_code, serial_number, name)
        asset = None
        if target_tenant:
            asset = Asset.all_objects.filter(tenant=target_tenant).filter(
                models.Q(qr_code__iexact=asset_code) |
                models.Q(serial_number__iexact=asset_code) |
                models.Q(name__iexact=asset_code) |
                models.Q(qr_code__icontains=asset_code) |
                models.Q(name__icontains=asset_code)
            ).first()

        if not asset and not target_tenant:
            # Chỉ tìm kiếm toàn cục khi tenant_code chưa định danh được Tenant cụ thể
            asset = Asset.all_objects.filter(
                models.Q(qr_code__iexact=asset_code) |
                models.Q(serial_number__iexact=asset_code) |
                models.Q(name__iexact=asset_code) |
                models.Q(qr_code__icontains=asset_code) |
                models.Q(name__icontains=asset_code)
            ).first()
            if asset:
                target_tenant = asset.tenant

        if not target_tenant:
            return error_response(
                message=f"Không tìm thấy Tenant tương ứng với mã '{tenant_code}'.",
                status_code=status.HTTP_404_NOT_FOUND
            )

        if not asset:
            return error_response(
                message=f"Không tìm thấy thiết bị '{asset_code}' thuộc hệ thống.",
                status_code=status.HTTP_404_NOT_FOUND
            )

        from core.tenant_context import set_current_tenant
        set_current_tenant(target_tenant.id)

        try:
            temperature = float(data.get('temperature', 0.0))
        except (ValueError, TypeError):
            temperature = 0.0

        try:
            vibration = float(data.get('vibration', 0.0))
        except (ValueError, TypeError):
            vibration = 0.0

        device_id = str(data.get('device_id', '')).strip() or f"IOT-{asset_code}"

        # 3. Ngưỡng cảnh báo động (Được cấu hình từ thiết bị IoT gửi lên)
        try:
            temp_min_warn = float(data.get('temp_min_warn', 15.0))
            temp_max_warn = float(data.get('temp_max_warn', 70.0))
            temp_min_crit = float(data.get('temp_min_crit', 5.0))
            temp_max_crit = float(data.get('temp_max_crit', 85.0))
        except (ValueError, TypeError):
            temp_min_warn, temp_max_warn = 15.0, 70.0
            temp_min_crit, temp_max_crit = 5.0, 85.0

        try:
            vib_min_warn = float(data.get('vib_min_warn', 0.02))
            vib_max_warn = float(data.get('vib_max_warn', 0.85))
            vib_max_crit = float(data.get('vib_max_crit', 1.50))
        except (ValueError, TypeError):
            vib_min_warn, vib_max_warn = 0.02, 0.85
            vib_max_crit = 1.50

        # Kiểm tra ngưỡng thực tế
        is_temp_high = temperature > temp_max_warn
        is_temp_low  = (0.0 < temperature < temp_min_warn)
        is_vib_high  = vibration > vib_max_warn
        is_vib_low   = (0.0 <= vibration < vib_min_warn)

        has_anomaly = is_temp_high or is_temp_low or is_vib_high or is_vib_low

        # Ghi nhật ký đo lường thực tế (MeterReading)
        from django.utils import timezone
        now = timezone.now()

        if temperature > 0:
            MeterReading.objects.create(
                tenant=asset.tenant,
                asset=asset,
                metric_code='TEMPERATURE',
                reading_value=Decimal(str(round(temperature, 2))),
                reading_date=now,
                unit='°C',
                machine_state='RUNNING'
            )

        if vibration >= 0:
            MeterReading.objects.create(
                tenant=asset.tenant,
                asset=asset,
                metric_code='VIBRATION',
                reading_value=Decimal(str(round(vibration, 3))),
                reading_date=now,
                unit='g',
                machine_state='RUNNING'
            )

        loc_name = asset.location.name if asset.location else 'Khu vực phân xưởng'
        tenant_display = f'[{target_tenant.name}] '

        # Nếu thông số an toàn trong ngưỡng: Chỉ ghi nhận dữ liệu, không phát cảnh báo
        if not has_anomaly:
            return success_response({
                'tenantCode': target_tenant.tenant_code,
                'tenantName': target_tenant.name,
                'assetId': str(asset.id),
                'assetName': asset.name,
                'assetCode': getattr(asset, 'code', '') or getattr(asset, 'qr_code', ''),
                'temperature': temperature,
                'vibration': vibration,
                'status': 'NORMAL',
                'message': f'Thông số đo được (Nhiệt độ: {temperature:.1f}°C, Rung: {vibration:.3f}g) đều nằm trong giới hạn MIN-MAX.'
            }, message='Dữ liệu cảm biến được ghi nhận an toàn.')

        # 4. Khi thông số ngoài giới hạn: Gửi cảnh báo 1 lần duy nhất
        is_critical = (
            (temperature >= temp_max_crit) or
            (0.0 < temperature <= temp_min_crit) or
            (vibration >= vib_max_crit)
        )
        severity = 'CRITICAL' if is_critical else 'WARNING'

        anomalies = []
        if is_temp_high:
            anomalies.append(f'Nhiệt độ {temperature:.1f}°C (Vượt ngưỡng MAX: {temp_max_warn:.1f}°C)')
        elif is_temp_low:
            anomalies.append(f'Nhiệt độ {temperature:.1f}°C (Dưới ngưỡng MIN: {temp_min_warn:.1f}°C)')

        if is_vib_high:
            anomalies.append(f'Độ rung {vibration:.3f}g RMS (Vượt ngưỡng MAX: {vib_max_warn:.2f}g)')
        elif is_vib_low:
            anomalies.append(f'Độ rung {vibration:.3f}g RMS (Dưới ngưỡng MIN: {vib_min_warn:.3f}g)')

        anomaly_str = ' & '.join(anomalies)

        if severity == 'CRITICAL':
            title = f'🚨 KHẨN CẤP: Thiết bị {asset.name} - Thông số vượt ngưỡng nguy hiểm!'
            message = (
                f'{tenant_display}Hệ thống cảm biến IoT ghi nhận thông số thực tế tại {asset.name} '
                f'[{loc_name}]: {anomaly_str}. '
                f'Yêu cầu nhân sự có thẩm quyền kiểm tra hiện trường thiết bị và lập Phiếu Bảo Trì (Work Order).'
            )
        else:
            title = f'⚠️ CẢNH BÁO: Thiết bị {asset.name} - Thông số ngoài ngưỡng an toàn'
            message = (
                f'{tenant_display}Hệ thống cảm biến IoT ghi nhận thông số thực tế tại {asset.name} '
                f'[{loc_name}]: {anomaly_str}. '
                f'Vui lòng kiểm tra hiện trường thiết bị và tạo Phiếu Bảo Trì (Work Order) nếu cần thiết.'
            )

        # 5. Tìm người nhận thông báo CÓ QUYỀN TẠO WORK ORDER trong đúng Tenant
        from users.models import User
        recipients = list(User.all_objects.filter(
            tenant_id=asset.tenant_id,
            status='ACTIVE'
        ).filter(
            models.Q(roles__permissions__id__in=['work_order:create', 'work_order:approve', 'maintenance:update']) |
            models.Q(roles__name__icontains='manager') |
            models.Q(roles__name__icontains='supervisor') |
            models.Q(roles__name__icontains='admin') |
            models.Q(is_superuser=True)
        ).distinct())

        if not recipients:
            recipients = list(User.all_objects.filter(
                tenant_id=asset.tenant_id,
                status='ACTIVE'
            )[:5])

        # 6. Bắn thông báo Real-time (Đảm bảo Deduplication 1 lần theo sự cố của tài sản)
        from notifications.services import dispatch_event_notification
        link = f'/portal/work-orders/?create_wo=1&asset_id={asset.id}'

        dispatched_notifs = dispatch_event_notification(
            event_type='SENSOR_ANOMALY_DETECTED',
            tenant=asset.tenant,
            entity_type='Asset',
            entity_id=f'{asset.id}:IOT_{severity}',
            recipients=recipients,
            title=title,
            message=message,
            link=link,
            category='EQUIPMENT',
            severity=severity,
            is_actionable=True,
            sla_minutes=15 if severity == 'CRITICAL' else 120,
            metadata={
                'tenant_code': target_tenant.tenant_code,
                'tenant_name': target_tenant.name,
                'asset_id': str(asset.id),
                'asset_name': asset.name,
                'asset_code': getattr(asset, 'code', '') or getattr(asset, 'qr_code', ''),
                'location': loc_name,
                'temperature': temperature,
                'vibration': vibration,
                'temp_min_warn': temp_min_warn,
                'temp_max_warn': temp_max_warn,
                'vib_min_warn': vib_min_warn,
                'vib_max_warn': vib_max_warn,
                'device_id': device_id,
                'anomalies': anomalies,
                'severity': severity,
                'action': 'CREATE_WORK_ORDER'
            }
        )

        return success_response({
            'tenant': target_tenant.name,
            'tenantCode': target_tenant.tenant_code,
            'assetId': str(asset.id),
            'assetName': asset.name,
            'assetCode': getattr(asset, 'code', '') or getattr(asset, 'qr_code', ''),
            'location': loc_name,
            'temperature': temperature,
            'vibration': vibration,
            'status': severity,
            'anomalies': anomalies,
            'notifiedUsersCount': len(recipients),
            'notifiedUsers': [u.username for u in recipients],
            'dispatchedCount': len(dispatched_notifs)
        }, message='Đã tiếp nhận cảnh báo IoT và phát thông báo tới nhân sự có quyền tạo Work Order.')
