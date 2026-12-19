# Tra cứu mã nguồn EAM khi bảo vệ

Trong VS Code, nhấn **Ctrl + Shift + F** và tắt chế độ biểu thức chính quy (`.*`). Nhập `TRA CỨU |` kèm một khoảng trắng rồi gõ phần đầu ghi chú, chẳng hạn `TRA CỨU | Phân công Hungarian`. Để tìm cả những từ ở giữa ghi chú, chỉ nhập cụm cần tìm, ví dụ `ma trận chi phí`.

Giới hạn ô **Files to include** bằng `eam_app/**/*.py` cho máy chủ, `eam_app/templates/**/*.html` cho web, `mobile_app/lib/**/*.dart` cho điện thoại hoặc `**/*test*.py` cho kiểm thử Python. Khi đã mở tệp, nhấn **Ctrl + F** để tìm đúng tên hàm hoặc lớp.

## Câu hỏi thường gặp

| Câu hỏi | Điểm bắt đầu | Tìm tiếp |
| --- | --- | --- |
| Dữ liệu các doanh nghiệp được tách ở đâu? | `core/middleware/tenant.py` | `TenantManager` trong `core/models.py` |
| Quyền truy cập được kiểm tra ở đâu? | `permission_required` trên web | `HasPermission` cho API |
| Nhập, xuất và hoàn kho ở đâu? | `portal_inventory` và `RECEIPT` | `WorkOrderListView` và `ISSUE`, sau đó `WorkOrderDetailView` và `RETURN` |
| Làm sao tránh hai yêu cầu cùng trừ kho? | `select_for_update` trong `workorders/views.py` | Xem phạm vi giao dịch `transaction.atomic` quanh thao tác cập nhật |
| Khi nào tự sinh phiếu bảo trì? | `evaluate_triggers` | `maintenance/tasks.py` |
| Ghép người với việc thế nào? | `evaluate_pair_cost` | `solve_kuhn_munkres` rồi `WorkOrderAutoAssignApplyView` |
| GA chấm điểm và chọn lịch thế nào? | `evaluate_individual_fitness` | `MaintenanceGAScheduler` và `extract_pareto_front_solutions` |
| Tối ưu đường đi có xét việc gấp không? | `solve_tiered_tsp` | `evaluate_tour` |
| Từ số đo đến cảnh báo và tuổi thọ còn lại đi qua đâu? | `process_readings` | `predict_asset_rul` và `forward_one_pass` |
| Khi mất mạng, ứng dụng gửi lại thao tác ở đâu? | `triggerSync` | `_processTask` trong `sync_engine.dart` |
| Kiểm tra đúng người, đúng máy thế nào? | `verify_face_cosine_similarity` | `verify_ble_proximity` và `verify_start_work_order_gate` |
| Chatbot lấy thông tin từ đâu? | `process_rag_query` | `retrieve_relevant_chunks` và `check_live_inventory` |
| Cách tính MTBF và MTTR nằm ở đâu? | `calculate_reliability` | `analytics/services.py` |

## Danh mục theo tệp

Mở liên kết rồi tìm tên ở cột giữa. Các đường dẫn tương đối bên dưới tính từ thư mục gốc dự án.


### eam_app/algorithms

| Tệp | Tên trong mã | Nội dung |
| --- | --- | --- |
| [engine.py](eam_app/algorithms/anomaly_detection/engine.py) | `process_readings` | Phát hiện bất thường cảm biến. Điểm vào để lần theo cách xử lý từng kênh đo. |
| [iso_standards.py](eam_app/algorithms/anomaly_detection/iso_standards.py) | `evaluate_iso_10816` | Đánh giá độ rung theo ngưỡng ISO 10816. |
| [isolation_forest_detector.py](eam_app/algorithms/anomaly_detection/isolation_forest_detector.py) | `MultivariateIsolationForestDetector` | Isolation Forest phát hiện bất thường khi kết hợp nhiều chỉ số cảm biến. |
| [physical_bounds.py](eam_app/algorithms/anomaly_detection/physical_bounds.py) | `validate_physical_bounds` | Kiểm tra giới hạn vật lý để nhận diện số đo vô lý. |
| [theil_sen_drift.py](eam_app/algorithms/anomaly_detection/theil_sen_drift.py) | `compute_theil_sen_drift` | Phát hiện xu hướng trôi bằng độ dốc Theil–Sen. |
| [z_score_detector.py](eam_app/algorithms/anomaly_detection/z_score_detector.py) | `detect_z_score_anomaly` | Phát hiện bất thường bằng Z-score. So sánh số đo với mức dao động thông thường. |
| [cosine_similarity.py](eam_app/algorithms/biometric/cosine_similarity.py) | `verify_face_cosine_similarity` | Nhận diện khuôn mặt. So sánh độ tương đồng cosin với ngưỡng xác minh. |
| [enrollment.py](eam_app/algorithms/biometric/enrollment.py) | `extract_face_embedding_from_image` | Trích xuất vectơ đặc trưng khuôn mặt từ ảnh. |
| [enrollment.py](eam_app/algorithms/biometric/enrollment.py) | `enroll_user_face` | Đăng ký khuôn mặt làm mẫu đối chiếu khi chấm công. |
| [gatekeeper.py](eam_app/algorithms/biometric/gatekeeper.py) | `verify_start_work_order_gate` | Kiểm tra điều kiện chấm công trước khi bắt đầu phiếu. |
| [gatekeeper.py](eam_app/algorithms/biometric/gatekeeper.py) | `verify_complete_work_order_gate` | Xác minh hiện diện khi hoàn thành phiếu công việc. |
| [proximity_engine.py](eam_app/algorithms/biometric/proximity_engine.py) | `calculate_ble_log_distance` | Ước lượng khoảng cách Bluetooth BLE từ cường độ tín hiệu RSSI. |
| [proximity_engine.py](eam_app/algorithms/biometric/proximity_engine.py) | `verify_ble_proximity` | Xác minh kỹ thuật viên ở gần máy bằng tín hiệu BLE. |
| [hybrid_engine.py](eam_app/algorithms/cost_forecasting/hybrid_engine.py) | `calculate_deterministic_pm_budget` | Tính phần ngân sách đã biết từ kế hoạch bảo trì định kỳ. |
| [hybrid_engine.py](eam_app/algorithms/cost_forecasting/hybrid_engine.py) | `execute_forecast` | Dự báo chi phí bảo trì. Ghép ngân sách định kỳ với phần chi phí dự đoán. |
| [lemon_detector.py](eam_app/algorithms/cost_forecasting/lemon_detector.py) | `audit_lemon_assets` | Phát hiện tài sản có chi phí bảo trì cao để cân nhắc thay thế. |
| [qrf_model.py](eam_app/algorithms/cost_forecasting/qrf_model.py) | `predict_quantiles` | Dự báo chi phí theo phân vị bằng rừng hồi quy QRF. |
| [service.py](eam_app/algorithms/cost_forecasting/service.py) | `freeze_work_order_cost` | Chốt chi phí phiếu công việc làm dữ liệu lịch sử. |
| [engine.py](eam_app/algorithms/decision_tree_hsm/engine.py) | `DecisionTreeChecklistEngine` | Cây quyết định chọn quy trình bảo trì và các bước kiểm tra. |
| [engine.py](eam_app/algorithms/decision_tree_hsm/engine.py) | `rollback_work_order` | Quay lại bước trước trong máy trạng thái phân cấp HSM. |
| [fitness.py](eam_app/algorithms/genetic/fitness.py) | `evaluate_individual_fitness` | Thuật toán di truyền GA. Hàm thích nghi chấm điểm một phương án phân công. |
| [operators.py](eam_app/algorithms/genetic/operators.py) | `repair_individual_constraints` | Sửa phương án vi phạm ràng buộc sau khi thay đổi nhiễm sắc thể. |
| [operators.py](eam_app/algorithms/genetic/operators.py) | `initialize_population` | Thuật toán di truyền GA. Khởi tạo quần thể lịch làm việc. |
| [operators.py](eam_app/algorithms/genetic/operators.py) | `tournament_select` | Chọn lọc bằng đấu giải để chọn cá thể cha mẹ. |
| [operators.py](eam_app/algorithms/genetic/operators.py) | `uniform_crossover` | Lai ghép đồng đều để tạo lịch con từ hai lịch cha mẹ. |
| [operators.py](eam_app/algorithms/genetic/operators.py) | `mutate` | Đột biến nhiễm sắc thể để thử phương án phân công khác. |
| [pareto.py](eam_app/algorithms/genetic/pareto.py) | `extract_pareto_front_solutions` | Lọc các phương án không bị phương án khác lấn át trên biên Pareto. |
| [solver.py](eam_app/algorithms/genetic/solver.py) | `MaintenanceGAScheduler` | Thuật toán di truyền GA. Vòng lặp tiến hóa qua các thế hệ nằm trong run. |
| [sub_decoding.py](eam_app/algorithms/genetic/sub_decoding.py) | `simulate_technician_timeline` | Mô phỏng lịch kỹ thuật viên qua các ca để tính thời gian thực hiện và di chuyển. |
| [cost_matrix.py](eam_app/algorithms/hungarian/cost_matrix.py) | `evaluate_pair_cost` | Phân công Hungarian. Tính chi phí ghép một kỹ thuật viên với một công việc. |
| [guardrails.py](eam_app/algorithms/hungarian/guardrails.py) | `decompose_crew_slots` | Tách phiếu cần nhiều người thành các vị trí để ghép từng kỹ thuật viên. |
| [guardrails.py](eam_app/algorithms/hungarian/guardrails.py) | `detect_shared_tool_conflicts` | Tìm xung đột khi nhiều công việc cùng cần một dụng cụ. |
| [service.py](eam_app/algorithms/hungarian/service.py) | `HungarianAssignmentService` | Phân công Hungarian. Xem trước bằng preview và ghi phương án được duyệt bằng apply. |
| [solver.py](eam_app/algorithms/hungarian/solver.py) | `solve_kuhn_munkres` | Phân công Hungarian. Giải bài toán ghép cặp chi phí tối thiểu trên ma trận chi phí. |
| [dataset_pipeline.py](eam_app/algorithms/predictive_rul/dataset_pipeline.py) | `construct_sliding_window` | Ghép các số đo liên tiếp thành cửa sổ trượt đầu vào cho LSTM. |
| [guardrails.py](eam_app/algorithms/predictive_rul/guardrails.py) | `calculate_mc_dropout_uncertainty` | Ước lượng độ bất định của dự đoán bằng Monte Carlo Dropout. |
| [guardrails.py](eam_app/algorithms/predictive_rul/guardrails.py) | `check_phantom_recovery` | Kiểm tra phục hồi giả khi tuổi thọ dự đoán tăng bất thường. |
| [model.py](eam_app/algorithms/predictive_rul/model.py) | `forward_one_pass` | LSTM dự đoán tuổi thọ còn lại RUL. Tính một lượt lan truyền tiến. |
| [service.py](eam_app/algorithms/predictive_rul/service.py) | `predict_asset_rul` | Dự đoán tuổi thọ còn lại RUL. Điều phối dữ liệu đầu vào, dự đoán và kiểm tra kết quả. |
| [contradiction_guard.py](eam_app/algorithms/rag_chatbot/contradiction_guard.py) | `check_negation_contradiction` | Phát hiện mâu thuẫn khi câu trả lời đảo nghĩa lời cấm trong tài liệu. |
| [inventory_interlock.py](eam_app/algorithms/rag_chatbot/inventory_interlock.py) | `check_live_inventory` | Đối chiếu phụ tùng trong câu trả lời với tồn kho hiện tại. |
| [pipeline.py](eam_app/algorithms/rag_chatbot/pipeline.py) | `process_rag_query` | Chatbot RAG. Điểm vào xử lý câu hỏi và tổng hợp câu trả lời. |
| [query_expansion.py](eam_app/algorithms/rag_chatbot/query_expansion.py) | `expand_slang_query` | Mở rộng câu hỏi bằng thuật ngữ kỹ thuật tương ứng tiếng lóng tại xưởng. |
| [safety_classifier.py](eam_app/algorithms/rag_chatbot/safety_classifier.py) | `classify_safety_context` | Chatbot RAG. Phân loại nguy hiểm để ưu tiên hướng dẫn an toàn. |
| [vector_engine.py](eam_app/algorithms/rag_chatbot/vector_engine.py) | `retrieve_relevant_chunks` | Chatbot RAG. Truy xuất đoạn tài liệu theo độ tương đồng vectơ. |
| [distance_matrix.py](eam_app/algorithms/tsp_routing/distance_matrix.py) | `build_distance_matrix` | Tối ưu lộ trình TSP. Tạo ma trận khoảng cách giữa các điểm dừng. |
| [service.py](eam_app/algorithms/tsp_routing/service.py) | `re_route_mid_shift` | Tính lại lộ trình khi công việc thay đổi giữa ca. |
| [service.py](eam_app/algorithms/tsp_routing/service.py) | `scan_to_relocate` | Quét mã để cập nhật vị trí xuất phát cho tuyến đường. |
| [solver.py](eam_app/algorithms/tsp_routing/solver.py) | `evaluate_tour` | Chấm điểm thứ tự ghé thăm các điểm trên tuyến. |
| [solver.py](eam_app/algorithms/tsp_routing/solver.py) | `solve_tiered_tsp` | Tối ưu lộ trình TSP theo từng nhóm ưu tiên. |
| [views.py](eam_app/algorithms/tsp_routing/views.py) | `OptimizeRouteView` | API tối ưu lộ trình TSP. |
| [views.py](eam_app/algorithms/tsp_routing/views.py) | `ReRouteMidShiftView` | API tính lại lộ trình giữa ca. |
| [views.py](eam_app/algorithms/tsp_routing/views.py) | `ScanToRelocateView` | API định vị lại bằng mã quét. |

### eam_app/analytics

| Tệp | Tên trong mã | Nội dung |
| --- | --- | --- |
| [export_engine.py](eam_app/analytics/export_engine.py) | `generate_presigned_url` | Tạo liên kết tải tệp có thời hạn từ MinIO. |
| [report_services.py](eam_app/analytics/report_services.py) | `get_asset_valuation_data` | Báo cáo định giá tài sản. |
| [report_services.py](eam_app/analytics/report_services.py) | `get_cost_summary_data` | Báo cáo tổng hợp chi phí bảo trì. |
| [services.py](eam_app/analytics/services.py) | `calculate_health` | Tính chỉ số sức khỏe tài sản trên bảng tổng quan. |
| [services.py](eam_app/analytics/services.py) | `calculate_reliability` | Độ tin cậy thiết bị. Tính thời gian trung bình giữa hai lần hỏng MTBF và thời gian sửa chữa trung bình MTTR. |
| [services.py](eam_app/analytics/services.py) | `calculate_compliance` | Tính tỷ lệ tuân thủ kế hoạch bảo trì định kỳ PM. |
| [services.py](eam_app/analytics/services.py) | `get_30_day_trends` | Tổng hợp dữ liệu biểu đồ xu hướng 30 ngày. |
| [tasks.py](eam_app/analytics/tasks.py) | `generate_export_report` | Xuất báo cáo bằng tác vụ nền và cập nhật tiến độ. |
| [views.py](eam_app/analytics/views.py) | `DashboardSummaryView` | API tổng hợp chỉ số KPI trên bảng điều khiển. |
| [views.py](eam_app/analytics/views.py) | `DashboardTrendsView` | API dữ liệu biểu đồ xu hướng. |
| [views.py](eam_app/analytics/views.py) | `ReportExportView` | API yêu cầu xuất báo cáo. Tìm generate_export_report để theo dõi tác vụ nền. |
| [views.py](eam_app/analytics/views.py) | `ReportExportJobDownloadView` | API tải tệp báo cáo đã xuất. |

### eam_app/assets

| Tệp | Tên trong mã | Nội dung |
| --- | --- | --- |
| [views.py](eam_app/assets/views.py) | `LocationFloorplanDetailView` | API sơ đồ mặt bằng theo vị trí. |
| [views.py](eam_app/assets/views.py) | `SparePartListView` | API danh mục phụ tùng và vật tư. |
| [views.py](eam_app/assets/views.py) | `AssetListView` | API danh sách tài sản và tạo tài sản. |
| [views.py](eam_app/assets/views.py) | `AssetDetailView` | API xử lý một tài sản theo mã định danh. |
| [views.py](eam_app/assets/views.py) | `MeterReadingListView` | API số đo cảm biến của tài sản. |
| [views.py](eam_app/assets/views.py) | `ConditionMonitoringAlertFeedbackView` | API phản hồi cảnh báo bất thường cảm biến. |
| [views.py](eam_app/assets/views.py) | `AssetTreeView` | API cây phân cấp tài sản và vị trí. |
| [views.py](eam_app/assets/views.py) | `AssetQRCodeView` | API tạo mã QR tài sản. |
| [views.py](eam_app/assets/views.py) | `AssetImportView` | API nhập danh sách tài sản từ tệp. |
| [views.py](eam_app/assets/views.py) | `AssetExportView` | API xuất danh sách tài sản. |
| [views.py](eam_app/assets/views.py) | `AssetRulPredictionRunView` | API chạy dự đoán tuổi thọ còn lại RUL cho một tài sản. |
| [views.py](eam_app/assets/views.py) | `IoTSensorAlertView` | API cảnh báo cảm biến IoT. |

### eam_app/assistant

| Tệp | Tên trong mã | Nội dung |
| --- | --- | --- |
| [views.py](eam_app/assistant/views.py) | `AssistantChatView` | API trò chuyện với trợ lý kỹ thuật. Tìm process_rag_query để xem thuật toán. |
| [views.py](eam_app/assistant/views.py) | `AssistantCreateWorkOrderDraftView` | API tạo phiếu công việc nháp từ cuộc trò chuyện với trợ lý. |
| [views.py](eam_app/assistant/views.py) | `AssistantOfflinePackView` | API tải gói tri thức ngoại tuyến cho điện thoại. |
| [views.py](eam_app/assistant/views.py) | `AssistantAdminUploadDocumentView` | API tải tài liệu kỹ thuật vào kho tri thức RAG. |
| [views.py](eam_app/assistant/views.py) | `AssistantAdminReindexView` | API lập lại chỉ mục kho tri thức. |

### eam_app/core

| Tệp | Tên trong mã | Nội dung |
| --- | --- | --- |
| [models.py](eam_app/core/models.py) | `TenantManager` | Lọc dữ liệu theo doanh nghiệp hiện tại để cách ly dữ liệu nhiều khách hàng. |
| [models.py](eam_app/core/models.py) | `AuditLog` | Nhật ký thao tác. Cấu trúc bản ghi dùng để truy vết thay đổi. |
| [audit.py](eam_app/core/views/audit.py) | `AuditLogListView` | API tra cứu nhật ký thao tác. |
| [files.py](eam_app/core/views/files.py) | `FileUploadView` | API tải tệp lên máy chủ. |

### eam_app/maintenance

| Tệp | Tên trong mã | Nội dung |
| --- | --- | --- |
| [tasks.py](eam_app/maintenance/tasks.py) | `evaluate_triggers` | Bảo trì định kỳ. Kiểm tra điều kiện đến hạn để sinh phiếu công việc. |
| [views.py](eam_app/maintenance/views.py) | `PmPlanAssignmentView` | API phân công kế hoạch bảo trì định kỳ. |

### eam_app/notifications

| Tệp | Tên trong mã | Nội dung |
| --- | --- | --- |
| [services.py](eam_app/notifications/services.py) | `check_and_apply_deduplication` | Kiểm tra trùng lặp trước khi gửi thông báo. |
| [services.py](eam_app/notifications/services.py) | `send_notification` | Gửi thông báo đến người nhận theo cấu hình. |
| [tasks.py](eam_app/notifications/tasks.py) | `async_dispatch_notification_channels` | Phân phối thông báo qua các kênh bằng tác vụ nền. |
| [tasks.py](eam_app/notifications/tasks.py) | `periodic_escalation_scan` | Quét định kỳ để chuyển cảnh báo quá hạn SLA lên cấp quản lý. |
| [views.py](eam_app/notifications/views.py) | `NotificationListView` | API danh sách thông báo. |
| [views.py](eam_app/notifications/views.py) | `NotificationUnreadCountView` | API đếm thông báo chưa đọc. |
| [views.py](eam_app/notifications/views.py) | `DevicePushTokenView` | API đăng ký thiết bị nhận thông báo đẩy. |

### eam_app/portal

| Tệp | Tên trong mã | Nội dung |
| --- | --- | --- |
| [views.py](eam_app/portal/views.py) | `portal_login` | Đăng nhập trên web. Theo dõi cách xử lý biểu mẫu và phiên làm việc. |
| [views.py](eam_app/portal/views.py) | `portal_dashboard` | Bảng tổng quan trên web. Tìm DashboardSummaryView để xem API chỉ số. |
| [views.py](eam_app/portal/views.py) | `portal_forgot_password` | Quên mật khẩu trên web. Bước yêu cầu mã xác nhận. |
| [views.py](eam_app/portal/views.py) | `portal_reset_password` | Đặt lại mật khẩu trên web sau khi nhận mã. |
| [views.py](eam_app/portal/views.py) | `portal_users` | Quản lý tài khoản người dùng trên web. |
| [views.py](eam_app/portal/views.py) | `portal_roles` | Quản lý vai trò và phân quyền trên web. |
| [views.py](eam_app/portal/views.py) | `portal_asset_registry` | Sổ tài sản trên web. Đối chiếu với asset_registry.html để theo dõi thao tác trên từng máy. |
| [views.py](eam_app/portal/views.py) | `portal_work_orders` | Trang phiếu công việc. Đối chiếu với work_orders.html để tìm các nút trên giao diện. |
| [views.py](eam_app/portal/views.py) | `portal_inventory` | Kho vật tư trên web. Tìm RECEIPT để xem nhập kho, WorkOrderListView để xem xuất kho theo phiếu. |
| [views.py](eam_app/portal/views.py) | `portal_pm_plans` | Trang kế hoạch bảo trì định kỳ. Tìm evaluate_triggers để xem điều kiện sinh phiếu. |
| [views.py](eam_app/portal/views.py) | `portal_audit_logs` | Tra cứu nhật ký thao tác trên web. |
| [views.py](eam_app/portal/views.py) | `_compute_batch_schedule_plan` | Xếp lịch trực hàng loạt. Tính phương án dùng cho cả xem trước và lưu lịch. |
| [views.py](eam_app/portal/views.py) | `portal_schedules_batch_save_api` | Lưu lịch trực hàng loạt sau khi xem trước. |
| [views.py](eam_app/portal/views.py) | `portal_tool_reservations_api` | Đặt và hoàn trả dụng cụ cho công việc. |
| [views.py](eam_app/portal/views.py) | `portal_rag_knowledge` | Quản trị kho tri thức cho chatbot RAG trên web. |

### eam_app/templates

| Tệp | Tên trong mã | Nội dung |
| --- | --- | --- |
| [asset_registry.html](eam_app/templates/asset_registry.html) | `submitAsset` | Gửi biểu mẫu thêm hoặc cập nhật tài sản. |
| [asset_registry.html](eam_app/templates/asset_registry.html) | `handlePrintQR` | In mã QR tài sản. |
| [asset_registry.html](eam_app/templates/asset_registry.html) | `runRulPrediction` | Yêu cầu dự đoán tuổi thọ còn lại RUL cho máy đang chọn. |
| [asset_registry.html](eam_app/templates/asset_registry.html) | `submitConditionMonitoringReading` | Gửi số đo cảm biến để kiểm tra bất thường. |
| [dashboard.html](eam_app/templates/dashboard.html) | `renderTrendChart` | Vẽ biểu đồ xu hướng trên bảng tổng quan. |
| [work_orders.html](eam_app/templates/work_orders.html) | `saveWo` | Gửi dữ liệu tạo hoặc sửa phiếu công việc. |
| [work_orders.html](eam_app/templates/work_orders.html) | `submitAssign` | Phân công kỹ thuật viên thủ công. |
| [work_orders.html](eam_app/templates/work_orders.html) | `confirmCompleteWo` | Xác nhận hoàn thành phiếu công việc trên web. |

### eam_app/users

| Tệp | Tên trong mã | Nội dung |
| --- | --- | --- |
| [authentication.py](eam_app/users/authentication.py) | `CustomTokenObtainPairSerializer` | Đăng nhập API. Kiểm tra tài khoản và tạo thông tin trả về cho ứng dụng. |
| [decorators.py](eam_app/users/decorators.py) | `permission_required` | Phân quyền trang web. Kiểm tra quyền trước khi chạy hàm xử lý. |
| [permissions.py](eam_app/users/permissions.py) | `HasPermission` | Phân quyền API theo vai trò của người dùng. |
| [views.py](eam_app/users/views.py) | `ForgotPasswordView` | API quên mật khẩu. Tìm OTP để xem cách tạo mã xác nhận. |
| [views.py](eam_app/users/views.py) | `ResetPasswordView` | API đặt lại mật khẩu sau bước xác nhận. |
| [views.py](eam_app/users/views.py) | `UserMeProfileView` | API hồ sơ cá nhân của tài khoản đăng nhập. |
| [views.py](eam_app/users/views.py) | `UserMeScheduleView` | API lịch trực của tài khoản đăng nhập. |

### eam_app/workorders

| Tệp | Tên trong mã | Nội dung |
| --- | --- | --- |
| [attendance_views.py](eam_app/workorders/attendance_views.py) | `AttendanceCheckInView` | API chấm công tại hiện trường. |
| [services.py](eam_app/workorders/services.py) | `complete_work_order` | Hoàn thành phiếu công việc. Điểm kiểm tra nghiệm thu và cập nhật trạng thái liên quan. |
| [signals.py](eam_app/workorders/signals.py) | `on_work_order_completed` | Xử lý sự kiện sau khi hoàn thành phiếu công việc. |
| [tasks.py](eam_app/workorders/tasks.py) | `run_ga_optimization_task` | Lập lịch di truyền GA. Tác vụ Celery chạy bộ giải ở nền. |
| [views.py](eam_app/workorders/views.py) | `WorkOrderListView` | API danh sách và tạo phiếu công việc. Tìm select_for_update để xem cách khóa dòng tồn kho. |
| [views.py](eam_app/workorders/views.py) | `WorkOrderDetailView` | API chi tiết phiếu công việc. Tìm RETURN để xem phần hoàn kho khi thay đổi vật tư. |
| [views.py](eam_app/workorders/views.py) | `WorkOrderAssignView` | API phân công kỹ thuật viên cho phiếu công việc. |
| [views.py](eam_app/workorders/views.py) | `WorkOrderStatusView` | API đổi trạng thái phiếu công việc. |
| [views.py](eam_app/workorders/views.py) | `WorkOrderReportIncidentView` | API báo cáo sự cố tại hiện trường. |
| [views.py](eam_app/workorders/views.py) | `WorkOrderRequestReassignmentView` | API yêu cầu đổi kỹ thuật viên. |
| [views.py](eam_app/workorders/views.py) | `WorkOrderChecklistView` | API cập nhật danh sách kiểm tra trên phiếu. |
| [views.py](eam_app/workorders/views.py) | `WorkOrderAttachmentView` | API đính kèm minh chứng cho phiếu công việc. |
| [views.py](eam_app/workorders/views.py) | `MaintenanceCalendarView` | API lịch bảo trì. Ghép phiếu công việc và kế hoạch định kỳ. |
| [views.py](eam_app/workorders/views.py) | `WorkOrderAutoAssignPreviewView` | Phân công Hungarian. Xem trước ma trận chi phí và các cặp đề xuất. |
| [views.py](eam_app/workorders/views.py) | `WorkOrderAutoAssignApplyView` | Phân công Hungarian. Ghi phương án đã duyệt và xử lý xung đột. |
| [views.py](eam_app/workorders/views.py) | `WorkOrderGAAutoAssignInitiateView` | Lập lịch di truyền GA. Khởi chạy tác vụ tối ưu. |
| [views.py](eam_app/workorders/views.py) | `WorkOrderGAAutoAssignProgressView` | Lập lịch di truyền GA. Tra cứu tiến độ và đường hội tụ. |
| [views.py](eam_app/workorders/views.py) | `WorkOrderGAAutoAssignApplyView` | Lập lịch di truyền GA. Lưu phương án Pareto được chọn. |
| [views.py](eam_app/workorders/views.py) | `WorkOrderAlgorithmReadinessView` | Kiểm tra điều kiện phân công tự động trước khi chạy Hungarian hoặc GA. |
| [views.py](eam_app/workorders/views.py) | `WorkOrderHsmRollbackView` | API lùi bước đại tu trong máy trạng thái HSM. |
| [views.py](eam_app/workorders/views.py) | `WorkOrderHsmHoldView` | API tạm dừng quy trình đại tu HSM. |

### mobile_app/lib

| Tệp | Tên trong mã | Nội dung |
| --- | --- | --- |
| [app_database.dart](mobile_app/lib/core/database/app_database.dart) | `getAssetByQrCode` | Tra cứu tài sản bằng mã QR. |
| [app_database.dart](mobile_app/lib/core/database/app_database.dart) | `retryFailedTasks` | Đồng bộ ngoại tuyến. Thử lại các thao tác bị lỗi. |
| [auth_service.dart](mobile_app/lib/features/auth/services/auth_service.dart) | `login` | Đăng nhập trên điện thoại. |
| [sync_engine.dart](mobile_app/lib/features/sync/services/sync_engine.dart) | `triggerSync` | Đồng bộ ngoại tuyến. Bắt đầu gửi thao tác đang chờ. |
| [sync_engine.dart](mobile_app/lib/features/sync/services/sync_engine.dart) | `retryFailedTasks` | Đồng bộ ngoại tuyến. Thử lại các thao tác bị lỗi. |
| [sync_engine.dart](mobile_app/lib/features/sync/services/sync_engine.dart) | `_processTask` | Đồng bộ ngoại tuyến. Phân loại thao tác để gọi hàm gửi tương ứng. |
| [sync_engine.dart](mobile_app/lib/features/sync/services/sync_engine.dart) | `_syncPhoto` | Đồng bộ ngoại tuyến. Gửi ảnh minh chứng đã lưu. |
| [field_attendance_screen.dart](mobile_app/lib/features/work_orders/screens/field_attendance_screen.dart) | `_startLiveFaceScan` | Nhận diện khuôn mặt từ camera khi chấm công. |
| [ble_beacon_service.dart](mobile_app/lib/features/work_orders/services/ble_beacon_service.dart) | `scanForBeacon` | Quét Bluetooth BLE để tìm thiết bị phát tín hiệu ở máy. |
| [work_order_service.dart](mobile_app/lib/features/work_orders/services/work_order_service.dart) | `getAssetByQrCode` | Tra cứu tài sản bằng mã QR. |
| [work_order_service.dart](mobile_app/lib/features/work_orders/services/work_order_service.dart) | `createWorkOrder` | Tạo phiếu công việc trên điện thoại. |
| [work_order_service.dart](mobile_app/lib/features/work_orders/services/work_order_service.dart) | `updateChecklist` | Cập nhật một bước kiểm tra của phiếu công việc. |
| [work_order_service.dart](mobile_app/lib/features/work_orders/services/work_order_service.dart) | `uploadAttachment` | Tải tệp minh chứng lên phiếu công việc. |
| [work_order_service.dart](mobile_app/lib/features/work_orders/services/work_order_service.dart) | `checkIn` | Chấm công tại hiện trường trên điện thoại. |
| [work_order_service.dart](mobile_app/lib/features/work_orders/services/work_order_service.dart) | `verifyPresence` | Xác minh hiện diện của kỹ thuật viên. |
