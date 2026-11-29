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

> **Lưu ý chế độ không tương tác (`--force`)**: Lệnh mặc định yêu cầu nhập xác nhận `RESTORE_ENTIRE_DATABASE` qua bàn phím. Nếu chạy tự động với `--force`, bắt buộc phải truyền kèm `--confirm-destructive RESTORE_ENTIRE_DATABASE`.

### Xử lý đồng bộ Cache & Celery Queue (Redis)

Hệ thống hiện tại sử dụng **Redis (`eam_redis`) + Celery** thay cho kiến trúc Kafka/Zookeeper cũ. Khi restore cơ sở dữ liệu về một thời điểm trong quá khứ, cache trong Redis hoặc các task đang chờ trong Celery queue có thể không còn khớp với trạng thái mới của PostgreSQL.
- **Xử lý**: Khởi động lại container Redis hoặc xóa cache trước khi chạy lại dịch vụ sau khi restore:

```bash
docker-compose restart redis
```
