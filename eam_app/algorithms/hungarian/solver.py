# [Phân công Hungarian] Tìm phương án cho bài toán ghép kỹ thuật viên với vị trí trên phiếu.
"""
Giải bài toán phân công Hungarian (Kuhn-Munkres) bằng SciPy
"""
import numpy as np
from scipy.optimize import linear_sum_assignment
from typing import List, Tuple, Dict, Any
from .constants import BIG_M


# Tìm cách ghép có tổng điểm thấp nhất trên toàn bộ ma trận.
# TRA CỨU | Phân công Hungarian. Giải bài toán ghép cặp chi phí tối thiểu trên ma trận chi phí.
def solve_kuhn_munkres(raw_cost_matrix: List[List[float]],
                       num_real_techs: int,
                       num_real_slots: int) -> Tuple[List[Tuple[int, int]], float, List[List[float]]]:
    """
    Hàm scipy.optimize.linear_sum_assignment tìm cách ghép cặp có tổng chi phí nhỏ nhất.
    Nếu ma trận không vuông, thêm nút giả chi phí 0 theo quy tắc 7.

    Kết quả trả về
      - valid_assignments gồm các cặp (row_idx, col_idx) ứng với người và việc thật
      - total_optimal_cost là tổng chi phí các cặp ghép thực hợp lệ
      - padded_matrix là ma trận vuông K × K đưa vào bộ giải
    """
    n = num_real_techs
    m = num_real_slots

    if n == 0 or m == 0:
        return [], 0.0, []

    k = max(n, m)
    cost_matrix = np.zeros((k, k), dtype=np.float64)

    # Điền chi phí ghép cặp thực tế
    for i in range(n):
        for j in range(m):
            cost_matrix[i, j] = raw_cost_matrix[i][j]

    # Quy tắc 7. Bổ sung hàng hoặc cột giả có chi phí bằng 0
    # Hàng kỹ thuật viên giả (i >= n) hoặc cột vị trí giả (j >= m) giữ giá trị 0.0 ban đầu

    # Giải bài toán phân công bằng Kuhn-Munkres
    # Mỗi hàng và cột chỉ được chọn một lần. SciPy tối thiểu hóa tổng điểm của cả phương án.
    row_ind, col_ind = linear_sum_assignment(cost_matrix)

    valid_pairs = []
    total_cost = 0.0

    for r, c in zip(row_ind, col_ind):
        # Chỉ giữ cặp ghép giữa kỹ thuật viên thật và vị trí công việc thật
        if r < n and c < m:
            cost_val = float(raw_cost_matrix[r][c])
            valid_pairs.append((int(r), int(c)))
            # Cộng vào chi phí tối ưu nếu cặp ghép không bị phạt Big-M
            # Cặp thật đã vào valid_pairs. Điều kiện ở đây chỉ loại điểm phạt khỏi tổng, chưa loại cặp khỏi kết quả.
            if cost_val < (BIG_M / 2.0):
                total_cost += cost_val

    total_cost = round(total_cost, 2)
    return valid_pairs, total_cost, cost_matrix.tolist()
