// Bảng SQLite và truy vấn dữ liệu ngoại tuyến.
import 'dart:io';
import 'dart:convert';

import 'package:drift/drift.dart';
import 'package:drift/native.dart';
import 'package:path_provider/path_provider.dart';
import 'package:path/path.dart' as p;
import 'package:sqlite3_flutter_libs/sqlite3_flutter_libs.dart';

part 'app_database.g.dart';

class ChecklistConverter extends TypeConverter<List<dynamic>, String> {
  // Chuyển đổi danh sách kiểm tra khi lưu cục bộ.
  const ChecklistConverter();
  // Đọc các bước từ dữ liệu lưu trong máy.
  @override
  List<dynamic> fromSql(String fromDb) {
    try {
      return json.decode(fromDb) as List<dynamic>;
    } catch (e) {
      print('ChecklistConverter Error: $e');
      return [];
    }
  }

  // Đóng gói các bước để ghi vào SQLite.
  @override
  String toSql(List<dynamic> value) {
    try {
      return json.encode(value);
    } catch (e) {
      return '[]';
    }
  }
}

@DataClassName('AssetEntity')
class Assets extends Table {
  // Mã định danh bản ghi.
  TextColumn get id => text()();
  // Tên hiển thị.
  TextColumn get name => text()();
  // Mã dùng để tra cứu khi quét.
  TextColumn get qrCode => text().nullable()();
  // Tên vị trí lắp đặt.
  TextColumn get locationName => text().nullable()();
  // Mã doanh nghiệp sở hữu dữ liệu.
  TextColumn get tenantId => text()();
  // Trạng thái còn được sử dụng.
  BoolColumn get isActive => boolean().withDefault(const Constant(true))();
  // Mốc cập nhật gần nhất.
  DateTimeColumn get lastUpdated =>
      dateTime().withDefault(currentDateAndTime)();
  // Dữ liệu gốc trước khi tách trường.
  TextColumn get rawJson => text().nullable()();

  // Các cột xác định duy nhất bản ghi.
  @override
  Set<Column> get primaryKey => {id};
}

@DataClassName('WorkOrderEntity')
class WorkOrders extends Table {
  // Mã định danh bản ghi.
  TextColumn get id => text()();
  // Tiêu đề phiếu.
  TextColumn get title => text()();
  // Nội dung công việc.
  TextColumn get description => text()();
  // Trạng thái hiện tại.
  TextColumn get status => text()();
  // Mức ưu tiên của phiếu.
  TextColumn get priority => text().nullable()();
  // Mã tài sản liên quan.
  TextColumn get assetId => text().nullable()();
  // Tên máy trên phiếu.
  TextColumn get assetName => text().nullable()();
  // Vị trí tài sản.
  TextColumn get assetLocation => text().nullable()();
  // Hạn hoàn thành.
  DateTimeColumn get deadline => dateTime().nullable()();
  // Mốc cập nhật phiếu.
  DateTimeColumn get updatedAt => dateTime().nullable()();
  // Tài khoản được giao việc.
  TextColumn get assigneeUsername => text().nullable()();
  // Ghi chú kết quả xử lý.
  TextColumn get resolutionNotes => text().nullable()();
  // Các bước cần kiểm tra.
  TextColumn get checklists => text()
      .map(const ChecklistConverter())
      .withDefault(const Constant('[]'))();
  // Danh sách minh chứng.
  TextColumn get attachments => text()
      .map(const ChecklistConverter())
      .withDefault(const Constant('[]'))();
  // Mã doanh nghiệp sở hữu dữ liệu.
  TextColumn get tenantId => text()();
  // Mã nghiệp vụ.
  TextColumn get code => text().nullable()();
  // Loại can thiệp bảo trì.
  TextColumn get maintenanceAction => text().nullable()();
  // Hoành độ trên mặt bằng.
  RealColumn get coordsX => real().nullable()();
  // Tung độ trên mặt bằng.
  RealColumn get coordsY => real().nullable()();
  // Tầng đặt máy.
  IntColumn get floorLevel => integer().nullable()();
  // Mã khu vực.
  TextColumn get zoneId => text().nullable()();

  // Các cột xác định duy nhất bản ghi.
  @override
  Set<Column> get primaryKey => {id};
}

@DataClassName('SyncQueueEntity')
class SyncQueues extends Table {
  // Mã định danh bản ghi.
  IntColumn get id => integer().autoIncrement()();
  // Loại thao tác chờ đồng bộ.
  TextColumn get actionType =>
      text()(); // e.g., 'UPDATE_WORK_ORDER', 'UPLOAD_PHOTO'
  // Dữ liệu cần gửi lại.
  TextColumn get payload => text()(); // JSON string
  // Trạng thái hiện tại.
  TextColumn get status => text().withDefault(
    const Constant('PENDING'),
  )(); // PENDING, IN_PROGRESS, FAILED, CONFLICT
  // Thời điểm tạo bản ghi.
  DateTimeColumn get createdAt => dateTime().withDefault(currentDateAndTime)();
  // Số lần đã thử gửi lại.
  IntColumn get retryCount => integer().withDefault(const Constant(0))();
  // Mã doanh nghiệp sở hữu dữ liệu.
  TextColumn get tenantId => text()(); // Tenant isolation
  // Mã giữ nguyên qua các lần thử để nhận biết yêu cầu trùng.
  TextColumn get idempotencyKey => text().nullable()(); // Anti-duplicate
}

// Truy cập dữ liệu tài sản
@DriftAccessor(tables: [Assets])
class AssetDao extends DatabaseAccessor<AppDatabase> with _$AssetDaoMixin {
  // Khởi tạo lớp truy cập dữ liệu tài sản.
  AssetDao(AppDatabase db) : super(db);

  // Đọc danh sách máy đã lưu.
  Future<List<AssetEntity>> getAllAssets(String tenantId) =>
      (select(assets)..where((t) => t.tenantId.equals(tenantId))).get();

  // Theo dõi thay đổi danh sách máy trong SQLite.
  Stream<List<AssetEntity>> watchAllAssets(String tenantId) =>
      (select(assets)..where((t) => t.tenantId.equals(tenantId))).watch();

  // Tìm máy theo mã định danh.
  Future<AssetEntity?> getAssetById(String id, [String? tenantId]) =>
      (select(assets)..where((t) {
            final cond = t.id.equals(id);
            if (tenantId != null && tenantId.isNotEmpty) {
              return cond & t.tenantId.equals(tenantId);
            }
            return cond;
          }))
          .getSingleOrNull();

  // Tra máy theo mã vừa quét.
  // TRA CỨU | Tra cứu tài sản bằng mã QR.
  Future<AssetEntity?> getAssetByQrCode(String qrCode, String tenantId) =>
      (select(assets)..where(
            (t) =>
                t.qrCode.equals(qrCode) &
                t.tenantId.equals(tenantId) &
                t.isActive.equals(true),
          ))
          .getSingleOrNull();

  // Thêm máy mới hoặc cập nhật bản đã có.
  Future<void> insertOrUpdateAsset(AssetEntity asset) =>
      into(assets).insertOnConflictUpdate(asset);

  // Ghi danh sách máy theo lô.
  Future<void> insertAllAssets(List<AssetEntity> assetList) async {
    await batch((batch) {
      batch.insertAllOnConflictUpdate(assets, assetList);
    });
  }

  // Dọn các máy không còn trong nguồn đồng bộ.
  Future<int> deleteOrphanedAssets([String? tenantId]) async {
    final cutoff = DateTime.now().subtract(const Duration(days: 30));
    final referencedAssetIds = db.selectOnly(db.workOrders)
      ..addColumns([db.workOrders.assetId])
      ..where(db.workOrders.assetId.isNotNull());

    final query = delete(assets)
      ..where((a) {
        final cond =
            a.id.isNotInQuery(referencedAssetIds) &
            a.lastUpdated.isSmallerThanValue(cutoff);
        if (tenantId != null && tenantId.isNotEmpty) {
          return cond & a.tenantId.equals(tenantId);
        }
        return cond;
      });

    return await query.go();
  }
}

// Truy cập dữ liệu phiếu công việc
@DriftAccessor(tables: [WorkOrders])
class WorkOrderDao extends DatabaseAccessor<AppDatabase>
    with _$WorkOrderDaoMixin {
  // Khởi tạo lớp truy cập phiếu.
  WorkOrderDao(AppDatabase db) : super(db);

  // Theo dõi phiếu được giao khi dữ liệu cục bộ đổi.
  Stream<List<WorkOrderEntity>> watchMyWorkOrders(
    String username,
    String tenantId,
  ) {
    return (select(workOrders)..where(
          (t) =>
              t.assigneeUsername.equals(username) & t.tenantId.equals(tenantId),
        ))
        .watch();
  }

  // Đọc các phiếu của người dùng.
  Future<List<WorkOrderEntity>> getMyWorkOrders(
    String username,
    String tenantId,
  ) {
    return (select(workOrders)..where(
          (t) =>
              t.assigneeUsername.equals(username) & t.tenantId.equals(tenantId),
        ))
        .get();
  }

  // Tìm phiếu đã lưu theo mã.
  Future<WorkOrderEntity?> getWorkOrderById(String id, [String? tenantId]) =>
      (select(workOrders)..where((t) {
            final cond = t.id.equals(id);
            if (tenantId != null && tenantId.isNotEmpty) {
              return cond & t.tenantId.equals(tenantId);
            }
            return cond;
          }))
          .getSingleOrNull();

  // Thêm hoặc cập nhật một phiếu.
  Future<void> insertOrUpdateWorkOrder(WorkOrderEntity wo) =>
      into(workOrders).insertOnConflictUpdate(wo);

  // Ghi nhiều phiếu cùng lượt.
  Future<void> insertAllWorkOrders(List<WorkOrderEntity> woList) async {
    await batch((batch) {
      batch.insertAllOnConflictUpdate(workOrders, woList);
    });
  }

  // Dọn các phiếu không còn trong tập đồng bộ.
  Future<int> deleteStaleWorkOrders(
    List<String> validIds,
    String myUsername,
    String tenantId,
  ) {
    if (validIds.isEmpty) {
      return (delete(workOrders)..where(
            (t) =>
                t.assigneeUsername.equals(myUsername) &
                t.tenantId.equals(tenantId),
          ))
          .go();
    }
    return (delete(workOrders)..where(
          (t) =>
              t.id.isNotIn(validIds) &
              t.assigneeUsername.equals(myUsername) &
              t.tenantId.equals(tenantId),
        ))
        .go();
  }

  // Dọn phiếu đã hoàn tất từ lâu.
  Future<int> deleteOldCompletedWorkOrders([String? tenantId]) async {
    final cutoff = DateTime.now().subtract(const Duration(days: 7));
    final query = delete(workOrders)
      ..where((wo) {
        final cond =
            wo.status.equals('COMPLETED') &
            wo.updatedAt.isSmallerThanValue(cutoff);
        if (tenantId != null && tenantId.isNotEmpty) {
          return cond & wo.tenantId.equals(tenantId);
        }
        return cond;
      });

    return await query.go();
  }
}

// Truy cập hàng đợi đồng bộ
@DriftAccessor(tables: [SyncQueues])
class SyncQueueDao extends DatabaseAccessor<AppDatabase>
    with _$SyncQueueDaoMixin {
  // Khởi tạo truy cập hàng đợi đồng bộ.
  SyncQueueDao(AppDatabase db) : super(db);

  // Theo dõi các thao tác chưa gửi.
  Stream<List<SyncQueueEntity>> watchPendingSyncs([String? tenantId]) {
    return (select(syncQueues)..where((t) {
          final statusCond =
              t.status.equals('PENDING') |
              t.status.equals('FAILED') |
              t.status.equals('IN_PROGRESS') |
              t.status.equals('CONFLICT');
          if (tenantId != null && tenantId.isNotEmpty) {
            return statusCond & t.tenantId.equals(tenantId);
          }
          return statusCond;
        }))
        .watch();
  }

  // Lấy tác vụ đang chờ gửi.
  Future<List<SyncQueueEntity>> getPendingSyncs([String? tenantId]) {
    return (select(syncQueues)
          ..where((t) {
            final cond =
                (t.status.equals('PENDING') | t.status.equals('IN_PROGRESS')) &
                t.retryCount.isSmallerThanValue(3);
            if (tenantId != null && tenantId.isNotEmpty) {
              return cond & t.tenantId.equals(tenantId);
            }
            return cond;
          })
          ..orderBy([(t) => OrderingTerm(expression: t.createdAt)]))
        .get();
  }

  // Đưa tác vụ lỗi vào diện gửi lại.
  // TRA CỨU | Đồng bộ ngoại tuyến. Thử lại các thao tác bị lỗi.
  Future<int> retryFailedTasks([String? tenantId]) {
    return (update(syncQueues)..where((t) {
          final cond = t.status.equals('FAILED');
          if (tenantId != null && tenantId.isNotEmpty) {
            return cond & t.tenantId.equals(tenantId);
          }
          return cond;
        }))
        .write(
          const SyncQueuesCompanion(
            status: Value('PENDING'),
            retryCount: Value(0),
          ),
        );
  }

  // Ghi thao tác mới vào hàng đợi.
  Future<int> addSyncTask(SyncQueuesCompanion entry) {
    return into(syncQueues).insert(entry);
  }

  // Cập nhật thông tin tác vụ.
  Future<bool> updateSyncTask(SyncQueueEntity entry) {
    return update(syncQueues).replace(entry);
  }

  // Bỏ tác vụ khỏi hàng đợi.
  Future<int> deleteSyncTask(int id) {
    return (delete(syncQueues)..where((t) => t.id.equals(id))).go();
  }
}

@DriftDatabase(
  tables: [Assets, WorkOrders, SyncQueues],
  daos: [AssetDao, WorkOrderDao, SyncQueueDao],
)
class AppDatabase extends _$AppDatabase {
  static final AppDatabase instance = AppDatabase._internal();

  // Khởi tạo đối tượng dùng nội bộ.
  AppDatabase._internal() : super(_openConnection());
  // Tạo phiên bản riêng cho kiểm thử.
  AppDatabase.forTesting(super.e);

  // Phiên bản cấu trúc dữ liệu cục bộ.
  @override
  int get schemaVersion => 6; // Incremented to 6 for code, maintenanceAction, coords, floor, zone

  // Các bước nâng cấp cơ sở dữ liệu trên máy.
  @override
  MigrationStrategy get migration {
    return MigrationStrategy(
      onCreate: (Migrator m) async {
        await m.createAll();
      },
      onUpgrade: (Migrator m, int from, int to) async {
        if (from < 5) {
          // Thêm khóa chống gửi trùng idempotencyKey vào SyncQueues
          await m.addColumn(syncQueues, syncQueues.idempotencyKey);
        }
        if (from < 6) {
          await m.addColumn(workOrders, workOrders.code);
          await m.addColumn(workOrders, workOrders.maintenanceAction);
          await m.addColumn(workOrders, workOrders.coordsX);
          await m.addColumn(workOrders, workOrders.coordsY);
          await m.addColumn(workOrders, workOrders.floorLevel);
          await m.addColumn(workOrders, workOrders.zoneId);
        }
      },
    );
  }
}

// Mở kết nối cơ sở dữ liệu cục bộ.
LazyDatabase _openConnection() {
  return LazyDatabase(() async {
    final dbFolder = await getApplicationDocumentsDirectory();
    final file = File(p.join(dbFolder.path, 'eam_db.sqlite'));

    applyWorkaroundToOpenSqlite3OnOldAndroidVersions();

    return NativeDatabase.createInBackground(file);
  });
}
