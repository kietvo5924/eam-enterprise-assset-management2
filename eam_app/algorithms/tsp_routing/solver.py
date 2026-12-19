# [Lộ trình TSP] Tìm phương án cho bài toán sắp xếp lộ trình.
"""
Tối ưu lộ trình kỹ thuật viên bằng ATSP phân tầng và TSPTW (11.3).
Các bước xử lý
1. Quy tắc 3. Đi từ v0 qua nhóm khẩn cấp rồi bắt đầu nhóm thường tại điểm khẩn cấp cuối cùng.
2. Quy tắc 4. Xét khung dừng máy [e_j, l_j] và phạt khi đến muộn.
3. Quy tắc 5. Dùng Or-opt chuyển một hoặc hai nút mà không đảo chiều đoạn đường.
4. Quy tắc 11. Khi cần, chuyển sang xếp theo độ ưu tiên và hạn hoàn thành.
"""

from typing import List, Dict, Tuple, Optional, Any, Set
from datetime import time, datetime

from .constants import (
    WALKING_SPEED_METERS_PER_MIN,
    TIME_WINDOW_LATE_PENALTY_RATE,
    TIME_WINDOW_EARLY_WAIT_RATE,
    DEFAULT_TASK_DURATION_MINUTES,
    BIG_M,
)
from .distance_matrix import RoutingNode


# Đổi giờ sang phút để so sánh.
def time_to_minutes(t: Optional[time]) -> Optional[float]:
    """Đổi datetime.time thành số phút tính từ nửa đêm."""
    if t is None:
        return None
    return float(t.hour * 60 + t.minute + (t.second / 60.0))


# Đổi tổng số phút sang giờ hiển thị.
def minutes_to_time_str(mins: float) -> str:
    """Đổi số phút từ nửa đêm thành chuỗi HH:MM."""
    normalized_mins = int(mins) % 1440
    hours = normalized_mins // 60
    minutes = normalized_mins % 60
    return f"{hours:02d}:{minutes:02d}"


# Kiểm tra lộ trình còn đúng thứ tự bắt buộc.
def is_precedence_valid(tour: List[int], precedence_map: Optional[Dict[int, Set[int]]]) -> bool:
    """Kiểm tra mỗi điểm bắt buộc có được ghé trước điểm phụ thuộc vào nó không."""
    if not precedence_map:
        return True
    visited = set()
    for idx in tour:
        visited.add(idx)
        prereqs = precedence_map.get(idx)
        if prereqs:
            for p in prereqs:
                if p in tour and p not in visited:
                    return False
    return True


class TourEvaluation:
    # Khởi tạo TourEvaluation từ total_distance, total_time_minutes, total_waiting_minutes.
    def __init__(
        self,
        total_distance: float = 0.0,
        total_time_minutes: float = 0.0,
        total_waiting_minutes: float = 0.0,
        total_penalty: float = 0.0,
        schedule: Optional[List[Dict[str, Any]]] = None,
    ):
        self.total_distance = total_distance
        self.total_time_minutes = total_time_minutes
        self.total_waiting_minutes = total_waiting_minutes
        self.total_penalty = total_penalty
        self.schedule = schedule or []

    # Tổng hợp chi phí của hành trình.
    @property
    def total_cost(self) -> float:
        """Hàm mục tiêu cộng quãng đường, chi phí chờ và tiền phạt đến trễ."""
        return (
            self.total_distance +
            (self.total_waiting_minutes * TIME_WINDOW_EARLY_WAIT_RATE) +
            self.total_penalty
        )


class TieredATSPSolver:
    """
    Giải bài toán lộ trình bất đối xứng nhiều tầng với khung giờ, thứ tự bắt buộc và tìm kiếm cục bộ Or-opt.
    """

    # Khởi tạo TieredATSPSolver từ walking_speed, default_start_time.
    def __init__(self, walking_speed: float = WALKING_SPEED_METERS_PER_MIN, default_start_time: float = 480.0):
        # Mặc định bắt đầu lúc 08:00, tức 480 phút sau nửa đêm
        self.walking_speed = walking_speed or WALKING_SPEED_METERS_PER_MIN
        self.default_start_time = default_start_time

    # Tính quãng đường và độ trễ của một thứ tự ghé thăm.
    # TRA CỨU | Chấm điểm thứ tự ghé thăm các điểm trên tuyến.
    def evaluate_tour(
        self,
        tour: List[int],
        nodes: List[RoutingNode],
        dist_matrix: List[List[float]],
        start_time_minutes: float,
        return_to_depot: bool = False,
        precedence_map: Optional[Dict[int, Set[int]]] = None,
    ) -> TourEvaluation:
        """
        Đánh giá một dãy chỉ số điểm dừng bằng cách tính quãng đường, giờ đến,
        chi phí chờ hoặc phạt vi phạm khung giờ, phạt sai thứ tự và giờ rời đi.
        """
        if not tour:
            return TourEvaluation()

        total_dist = 0.0
        current_time = start_time_minutes
        total_waiting = 0.0
        total_penalty = 0.0
        schedule = []

        # Kiểm tra ràng buộc thứ tự trước sau
        if precedence_map:
            visited_indices = set()
            for node_idx in tour:
                visited_indices.add(node_idx)
                prereqs = precedence_map.get(node_idx)
                if prereqs:
                    for p in prereqs:
                        if p in tour and p not in visited_indices:
                            # Lỗi thứ tự khi ghé điểm lấy vật tư sau phiếu cần vật tư đó
                            total_penalty += BIG_M

        for idx, node_idx in enumerate(tour):
            node = nodes[node_idx]
            travel_dist = 0.0
            travel_time = 0.0

            if idx > 0:
                prev_idx = tour[idx - 1]
                travel_dist = dist_matrix[prev_idx][node_idx]
                travel_time = travel_dist / self.walking_speed
                total_dist += travel_dist
                current_time += travel_time

            arrival_time = current_time
            wait_time = 0.0
            penalty = 0.0

            # Quy tắc 4. Khung thời gian trong TSPTW
            w_start = time_to_minutes(node.time_window_start)
            w_end = time_to_minutes(node.time_window_end)

            if w_start is not None and arrival_time < w_start:
                wait_time = w_start - arrival_time
                total_waiting += wait_time
                current_time = w_start

            if w_end is not None and arrival_time > w_end:
                mins_late = arrival_time - w_end
                penalty = mins_late * TIME_WINDOW_LATE_PENALTY_RATE
                total_penalty += penalty

            service_start = current_time
            duration = float(getattr(node, 'estimated_duration_minutes', 0.0) or 0.0)
            departure_time = service_start + duration
            current_time = departure_time

            schedule.append({
                'nodeIndex': node_idx,
                'node': node,
                'travelDistance': travel_dist,
                'travelTimeMinutes': travel_time,
                'arrivalTimeMinutes': arrival_time,
                'arrivalTimeStr': minutes_to_time_str(arrival_time),
                'waitingMinutes': wait_time,
                'serviceStartMinutes': service_start,
                'departureTimeMinutes': departure_time,
                'departureTimeStr': minutes_to_time_str(departure_time),
                'penalty': penalty,
            })

        # Quay về điểm tập kết nếu có yêu cầu
        if return_to_depot and len(tour) > 1 and tour[-1] != tour[0]:
            last_idx = tour[-1]
            first_idx = tour[0]
            return_dist = dist_matrix[last_idx][first_idx]
            return_time = return_dist / self.walking_speed
            total_dist += return_dist
            current_time += return_time

            schedule.append({
                'nodeIndex': first_idx,
                'node': nodes[first_idx],
                'travelDistance': return_dist,
                'travelTimeMinutes': return_time,
                'arrivalTimeMinutes': current_time,
                'arrivalTimeStr': minutes_to_time_str(current_time),
                'waitingMinutes': 0.0,
                'serviceStartMinutes': current_time,
                'departureTimeMinutes': current_time,
                'departureTimeStr': minutes_to_time_str(current_time),
                'penalty': 0.0,
            })

        total_time = current_time - start_time_minutes
        return TourEvaluation(
            total_distance=total_dist,
            total_time_minutes=total_time,
            total_waiting_minutes=total_waiting,
            total_penalty=total_penalty,
            schedule=schedule,
        )

    # Dựng lộ trình ban đầu từ điểm gần nhất có thể đến.
    def _nearest_neighbor_construct(
        self,
        start_idx: int,
        candidates: List[int],
        nodes: List[RoutingNode],
        dist_matrix: List[List[float]],
        start_time_minutes: float,
        precedence_map: Optional[Dict[int, Set[int]]] = None,
        initial_visited: Optional[Set[int]] = None,
    ) -> List[int]:
        """
        Tạo tuyến ban đầu bằng cách tham lam chọn điểm gần nhất có xét khung giờ và thứ tự bắt buộc.
        """
        unvisited = list(candidates)
        tour = [start_idx]
        current_node = start_idx
        current_time = start_time_minutes
        all_visited = set(initial_visited or [start_idx])
        all_visited.add(start_idx)

        while unvisited:
            best_cand = None
            best_cost = float('inf')

            for cand in unvisited:
                # Chỉ xét điểm đến khi đã ghé đủ các điểm bắt buộc trước đó
                # Chỉ so quãng đường giữa các điểm đã thỏa điều kiện đi trước, chẳng hạn đã ghé kho lấy dụng cụ.
                if precedence_map:
                    prereqs = precedence_map.get(cand, set())
                    unvisited_prereqs = [p for p in prereqs if p not in all_visited and (p in candidates or p in all_visited)]
                    if unvisited_prereqs:
                        continue

                d = dist_matrix[current_node][cand]
                travel_time = d / self.walking_speed
                cand_arr = current_time + travel_time
                cand_node = nodes[cand]

                w_start = time_to_minutes(cand_node.time_window_start)
                w_end = time_to_minutes(cand_node.time_window_end)

                penalty = 0.0
                if w_end is not None and cand_arr > w_end:
                    penalty = (cand_arr - w_end) * TIME_WINDOW_LATE_PENALTY_RATE
                wait = 0.0
                if w_start is not None and cand_arr < w_start:
                    wait = (w_start - cand_arr) * TIME_WINDOW_EARLY_WAIT_RATE

                cost = d + wait + penalty
                if cost < best_cost:
                    best_cost = cost
                    best_cand = cand

            if best_cand is not None:
                unvisited.remove(best_cand)
                tour.append(best_cand)
                all_visited.add(best_cand)
                # Cập nhật thời gian
                travel_d = dist_matrix[current_node][best_cand]
                current_time += travel_d / self.walking_speed
                node_cand = nodes[best_cand]
                w_start = time_to_minutes(node_cand.time_window_start)
                if w_start and current_time < w_start:
                    current_time = w_start
                current_time += node_cand.estimated_duration_minutes
                current_node = best_cand
            else:
                # Xử lý dự phòng khi phụ thuộc tạo vòng hoặc chưa giải quyết được
                if unvisited:
                    cand = unvisited.pop(0)
                    tour.append(cand)
                    all_visited.add(cand)
                    travel_d = dist_matrix[current_node][cand]
                    current_time += travel_d / self.walking_speed + nodes[cand].estimated_duration_minutes
                    current_node = cand
                else:
                    break

        return tour

    # Thử di chuyển cụm điểm để giảm chi phí mà vẫn giữ quan hệ trước sau.
    def _or_opt_improve(
        self,
        tour: List[int],
        nodes: List[RoutingNode],
        dist_matrix: List[List[float]],
        start_time_minutes: float,
        max_iterations: int = 100,
        precedence_map: Optional[Dict[int, Set[int]]] = None,
    ) -> List[int]:
        """
        Quy tắc 5. Chuyển đoạn bằng Or-opt.
        Di chuyển đoạn gồm một hoặc hai nút, giữ nguyên chiều.
        Giữ đúng hướng hành lang một chiều và thứ tự phụ thuộc trong ATSP.
        """
        if len(tour) <= 3:
            return tour

        best_tour = list(tour)
        best_eval = self.evaluate_tour(best_tour, nodes, dist_matrix, start_time_minutes, return_to_depot=False, precedence_map=precedence_map)
        best_cost = best_eval.total_cost

        improved = True
        iteration = 0

        while improved and iteration < max_iterations:
            improved = False
            iteration += 1

            # Giữ nguyên điểm xuất phát ở chỉ số 0, chỉ di chuyển các điểm phía sau
            n = len(best_tour)

            # Xét đoạn dài một nút hoặc một cặp nút
            for seg_len in (1, 2):
                for i in range(1, n - seg_len + 1):
                    segment = best_tour[i:i + seg_len]
                    remaining = best_tour[:i] + best_tour[i + seg_len:]

                    # Thử chèn đoạn tại từng vị trí j >= 1
                    for j in range(1, len(remaining) + 1):
                        new_tour = remaining[:j] + segment + remaining[j:]
                        # Sau khi dời cụm điểm, kiểm tra lại thứ tự bắt buộc trước khi tính chi phí tuyến mới.
                        if not is_precedence_valid(new_tour, precedence_map):
                            continue

                        new_eval = self.evaluate_tour(new_tour, nodes, dist_matrix, start_time_minutes, return_to_depot=False, precedence_map=precedence_map)
                        new_cost = new_eval.total_cost

                        # Ngưỡng epsilon để công nhận cải thiện
                        # Bỏ qua cải thiện nhỏ hơn sai số so sánh để tránh lặp vì làm tròn số thực.
                        if new_cost < best_cost - 1e-4:
                            best_tour = new_tour
                            best_cost = new_cost
                            improved = True
                            break
                    if improved:
                        break
                if improved:
                    break

        return best_tour

    # Tìm thứ tự trong một nhóm điểm có chi phí đi và về khác nhau.
    def solve_atsp_cluster(
        self,
        start_idx: int,
        candidates: List[int],
        nodes: List[RoutingNode],
        dist_matrix: List[List[float]],
        start_time_minutes: float,
        precedence_map: Optional[Dict[int, Set[int]]] = None,
        initial_visited: Optional[Set[int]] = None,
    ) -> List[int]:
        """
        Tìm tuyến ATSP từ start_idx cho một nhóm điểm có ràng buộc thứ tự.
        Trả danh sách chỉ số theo thứ tự ghé thăm, bắt đầu từ start_idx.
        """
        if not candidates:
            return [start_idx]

        init_tour = self._nearest_neighbor_construct(
            start_idx, candidates, nodes, dist_matrix, start_time_minutes,
            precedence_map=precedence_map, initial_visited=initial_visited
        )
        optimized_tour = self._or_opt_improve(
            init_tour, nodes, dist_matrix, start_time_minutes,
            precedence_map=precedence_map
        )
        return optimized_tour

    # Xếp nhóm ưu tiên trước khi tối ưu đường đi trong nhóm.
    # TRA CỨU | Tối ưu lộ trình TSP theo từng nhóm ưu tiên.
    def solve_tiered_tsp(
        self,
        start_node_idx: int,
        work_order_indices: List[int],
        nodes: List[RoutingNode],
        dist_matrix: List[List[float]],
        start_time_minutes: float = 480.0,
        return_to_depot: bool = False,
        precedence_map: Optional[Dict[int, Set[int]]] = None,
    ) -> TourEvaluation:
        """
        Quy tắc 3. ATSP phân tầng yêu cầu lấy vật tư trước khi giao hoặc thực hiện phiếu.
        Nhóm 1 gồm phiếu URGENT, EMERGENCY và các điểm lấy vật tư cần ghé trước.
        Nhóm 2 gồm phiếu thông thường có mức HIGH, MEDIUM hoặc LOW.
        """
        if not work_order_indices:
            return self.evaluate_tour([start_node_idx], nodes, dist_matrix, start_time_minutes, return_to_depot, precedence_map=precedence_map)

        urgent_indices = []
        normal_indices = []

        for idx in work_order_indices:
            node = nodes[idx]
            if node.priority in ('URGENT', 'EMERGENCY'):
                urgent_indices.append(idx)
            else:
                normal_indices.append(idx)

        # Đưa các điểm lấy vật tư cho việc khẩn cấp lên nhóm 1
        if precedence_map and urgent_indices:
            elevated = set()
            for u_idx in list(urgent_indices):
                for prereq in precedence_map.get(u_idx, set()):
                    if prereq in normal_indices and prereq not in elevated:
                        elevated.add(prereq)
            for p in elevated:
                normal_indices.remove(p)
                urgent_indices.append(p)

        current_start_idx = start_node_idx
        current_time = start_time_minutes
        overall_tour = [start_node_idx]
        visited_all = {start_node_idx}

        # 1. Giải nhóm 1 gồm việc khẩn cấp
        if urgent_indices:
            urgent_tour = self.solve_atsp_cluster(
                current_start_idx, urgent_indices, nodes, dist_matrix, current_time,
                precedence_map=precedence_map, initial_visited=visited_all
            )
            # Bỏ phần tử đầu bằng [1:] vì urgent_tour bắt đầu tại current_start_idx
            overall_tour.extend(urgent_tour[1:])
            visited_all.update(urgent_tour)
            current_start_idx = overall_tour[-1]

            # Tính lại giờ bắt đầu chính xác cho nhóm 2
            interim_eval = self.evaluate_tour(overall_tour, nodes, dist_matrix, start_time_minutes, return_to_depot=False, precedence_map=precedence_map)
            if interim_eval.schedule:
                current_time = interim_eval.schedule[-1]['departureTimeMinutes']

        # 2. Giải nhóm 2 gồm công việc thông thường
        if normal_indices:
            normal_tour = self.solve_atsp_cluster(
                current_start_idx, normal_indices, nodes, dist_matrix, current_time,
                precedence_map=precedence_map, initial_visited=visited_all
            )
            overall_tour.extend(normal_tour[1:])

        # Đánh giá tuyến cuối cùng
        final_evaluation = self.evaluate_tour(
            overall_tour, nodes, dist_matrix, start_time_minutes, return_to_depot=return_to_depot,
            precedence_map=precedence_map
        )
        return final_evaluation

    # Xếp theo quy tắc nghiệp vụ khi không dùng được tọa độ.
    def solve_pure_business_ordering(
        self,
        start_node_idx: int,
        work_order_indices: List[int],
        nodes: List[RoutingNode],
        dist_matrix: List[List[float]],
        start_time_minutes: float = 480.0,
        return_to_depot: bool = False,
        precedence_map: Optional[Dict[int, Set[int]]] = None,
    ) -> TourEvaluation:
        """
        Quy tắc 11. Xếp theo nghiệp vụ khi cần phương án dự phòng, vẫn giữ thứ tự bắt buộc.
        Xếp theo mức ưu tiên URGENT → HIGH → MEDIUM → LOW, sau đó theo due_date.
        Luôn ghé điểm lấy vật tư trước khi xử lý phiếu cần vật tư đó.
        """
        priority_ranks = {
            'EMERGENCY': 0,
            'URGENT': 1,
            'HIGH': 2,
            'MEDIUM': 3,
            'LOW': 4,
        }

        # Tạo khóa xếp thứ tự công việc.
        def sort_key(idx: int):
            node = nodes[idx]
            rank = priority_ranks.get(node.priority, 5)
            due_date = getattr(node.work_order, 'due_date', None)
            due_str = due_date.isoformat() if due_date else "9999-12-31"
            return (rank, due_str)

        sorted_wos = sorted(work_order_indices, key=sort_key)

        # Sắp xếp tô pô để giữ đúng thứ tự phụ thuộc
        if precedence_map:
            adjusted = []
            visited = set()
            for cand in sorted_wos:
                prereqs = precedence_map.get(cand, set())
                for p in prereqs:
                    if p in sorted_wos and p not in visited:
                        adjusted.append(p)
                        visited.add(p)
                if cand not in visited:
                    adjusted.append(cand)
                    visited.add(cand)
            sorted_wos = adjusted

        tour = [start_node_idx] + sorted_wos

        return self.evaluate_tour(tour, nodes, dist_matrix, start_time_minutes, return_to_depot=return_to_depot, precedence_map=precedence_map)

