# Hướng Dẫn Backup & Restore Hệ Thống EAM

Tài liệu này cung cấp các hướng dẫn chi tiết để thực hiện sao lưu (backup) và khôi phục (restore) cơ sở dữ liệu PostgreSQL của hệ thống EAM chạy trên Docker.

## 1. Công Cụ & Lệnh Backup / Restore Hiện Hành

Hệ thống cung cấp sẵn các Django management commands nằm trong `eam_app/core/management/commands/`:
- **Sao lưu toàn bộ CSDL**: `backup_full_database`
- **Khôi phục toàn bộ CSDL**: `restore_full_database`
- **Sao lưu / Khôi phục riêng Tenant demo Vân Lam**: `backup_vanlam_demo`, `reset_vanlam_demo`

Các lệnh này kết nối trực tiếp vào PostgreSQL container (`eam_postgres`, port `5433->5432`) hoặc gọi `pg_dump` / `pg_restore` theo cấu hình `DATABASES` trong `eam_app/config/settings.py`.

> **Lưu ý hiện trạng**: Các script shell cũ (`scripts/backup.ps1`, `scripts/restore.ps1`, `scripts/backup.sh`, `scripts/restore.sh`) không còn tồn tại trong thư mục `scripts/`.

## 2. Quy Trình Backup (Sao Lưu)

### Hướng dẫn chạy thủ công
**Trên Windows (PowerShell):**
```powershell
.\venv\Scripts\python.exe eam_app\manage.py backup_full_database
```

**Trên Linux/Mac:**
```bash
./venv/bin/python eam_app/manage.py backup_full_database
```

Kết quả: Hệ thống sẽ tạo bản sao lưu trong thư mục `backups/` (đã được loại trừ khỏi Git trong `.gitignore`).

**Các tham số tùy chọn của `backup_full_database`**:
- `--output-dir <dir>`: Chỉ định thư mục lưu file dump (mặc định: `<project_root>/backups`).
- `--filename <name>`: Đặt tên file dump tùy chỉnh (tự thêm hậu tố `.dump` nếu thiếu).

**Phân biệt phạm vi**:
- `backup_full_database` / `restore_full_database`: Sao lưu và khôi phục **toàn bộ** PostgreSQL database (`eam_db`, gồm mọi Tenant).
- `backup_vanlam_demo` / `reset_vanlam_demo`: Chỉ sao lưu hoặc đặt lại dữ liệu riêng của Tenant demo `VANLAM_DEMO_2026`.

### Tự động Backup (Retention 30 ngày) cho NFR20

Để đảm bảo NFR20, bạn có thể thiết lập Cron job (Linux) hoặc Task Scheduler (Windows) chạy lệnh `backup_full_database` hàng ngày:

**Ví dụ cấu hình Cron job trên Linux (chạy vào 02:00 sáng mỗi ngày):**
```bash
0 2 * * * /path/to/eam-enterprise-assset-management/venv/bin/python /path/to/eam-enterprise-assset-management/eam_app/manage.py backup_full_database
```

**Quản lý Retention 30 ngày:**
Để tránh đầy ổ cứng, bạn có thể thêm lệnh xóa các file sao lưu cũ hơn 30 ngày:
```bash
find /path/to/backups -type f \( -name "*.sql" -o -name "*.dump" \) -mtime +30 -exec rm {} \;
```

## 3. Quy Trình Restore (Khôi Phục)

> **CẢNH BÁO:** Quá trình khôi phục sẽ ghi đè toàn bộ dữ liệu hiện tại trong database `eam_db`. Đảm bảo rằng bạn đã sao lưu dữ liệu hiện hành trước khi thực hiện restore (nếu cần).

### Hướng dẫn khôi phục

**Trên Windows (PowerShell):**
```powershell
.\venv\Scripts\python.exe eam_app\manage.py restore_full_database --dump-file .\backups\<ten_file_backup>
```

**Trên Linux/Mac:**
```bash
./venv/bin/python eam_app/manage.py restore_full_database --dump-file ./backups/<ten_file_backup>
```

> **Lưu ý chế độ không tương tác & các tham số của `restore_full_database`**:
> - `--dump-file <path>`: Đường dẫn tới file `.dump` hoặc `.sql` cần khôi phục (nếu bỏ qua sẽ tìm `backups/FULL_DB_LATEST.dump`).
> - `--backup-dir <dir>`: Thư mục lưu bản pre-restore backup tự động (mặc định: `<project_root>/backups`).
> - `--force` + `--confirm-destructive RESTORE_ENTIRE_DATABASE`: Bỏ qua bước nhập xác nhận tương tác; bắt buộc phải truyền đúng chuỗi `RESTORE_ENTIRE_DATABASE`.
> - `--skip-pre-backup`: Bỏ qua bước tạo pre-restore backup (không khuyến nghị).
>
> **CẢNH BÁO RỦI RO IMPLEMENTATION (`restore_full_database.py`)**: Khi không truyền `--skip-pre-backup`, lệnh có cố gắng tạo pre-restore backup qua Docker `pg_dump` hoặc host `pg_dump`. Tuy nhiên, nếu cả hai cách đều thất bại, code hiện tại **chỉ ghi cảnh báo và vẫn tiếp tục thực hiện restore ghi đè database**. Do đó, không được xem bước pre-restore backup là cơ chế bảo vệ đảm bảo 100% mọi thao tác restore đều đã có bản sao lưu thành công; hãy tự chạy `backup_full_database` và kiểm tra file dump trước khi restore. *(Đây là rủi ro ở implementation chưa được sửa trong source code).*

### Xử lý đồng bộ Cache & Celery Queue (Redis)

Hệ thống hiện tại sử dụng **Redis (`eam_redis`) + Celery** thay cho kiến trúc Kafka/Zookeeper cũ. Khi restore cơ sở dữ liệu về một thời điểm trong quá khứ, cache trong Redis hoặc các task đang chờ trong Celery queue có thể không còn khớp với trạng thái mới của PostgreSQL.
- **Xử lý**: Khởi động lại container Redis hoặc xóa cache trước khi chạy lại dịch vụ sau khi restore:

```bash
docker-compose restart redis
```
