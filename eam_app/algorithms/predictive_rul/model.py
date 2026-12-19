# [Tuổi thọ còn lại RUL] Mô hình ước tính tuổi thọ từ chuỗi dữ liệu vận hành.
"""
Kiến trúc mạng LSTM và hai cách suy luận bằng PyTorch hoặc NumPy thuần.
Hỗ trợ Monte Carlo Dropout (M=20) để định lượng độ bất định (Rule 6).
"""

import math
import numpy as np
from typing import List, Dict, Any, Tuple, Optional
from .constants import (
    FEATURE_DIM, LSTM_HIDDEN_DIM_1, LSTM_HIDDEN_DIM_2,
    MC_DROPOUT_RATE, MC_DROPOUT_PASSES, RUL_MAX_CLIP_DAYS,
    MODEL_VERSION, IS_MODEL_TRAINED, MODEL_TRAINING_STATUS
)

# Thử nghiệm import PyTorch nếu có sẵn
try:
    import torch
    import torch.nn as nn
    HAS_TORCH = True
except ImportError:
    torch = None
    nn = None
    HAS_TORCH = False


if HAS_TORCH:
    class PyTorchLSTMRULPredictor(nn.Module):
        """
        Kiến trúc mạng nơ-ron hồi quy 2 lớp LSTM thuần CPU:
        - Lớp 1 dùng nn.LSTM(4, 64, batch_first=True)
        - Lớp 2 dùng nn.Dropout(0.20)
        - Lớp 3 dùng nn.LSTM(64, 32, batch_first=True)
        - Lớp 4 dùng nn.Dropout(0.20)
        - Lớp 5 dùng nn.Linear(32, 1)
        - Hàm kích hoạt nn.ReLU()
        """
        # Khởi tạo PyTorchLSTMRULPredictor từ input_dim, hidden_1, hidden_2.
        def __init__(self, input_dim=FEATURE_DIM, hidden_1=LSTM_HIDDEN_DIM_1, hidden_2=LSTM_HIDDEN_DIM_2, dropout=MC_DROPOUT_RATE):
            super().__init__()
            self.lstm1 = nn.LSTM(input_size=input_dim, hidden_size=hidden_1, batch_first=True)
            self.dropout1 = nn.Dropout(p=dropout)
            self.lstm2 = nn.LSTM(input_size=hidden_1, hidden_size=hidden_2, batch_first=True)
            self.dropout2 = nn.Dropout(p=dropout)
            self.fc = nn.Linear(in_features=hidden_2, out_features=1)
            self.relu = nn.ReLU()

        # Truyền dữ liệu qua các lớp của mạng.
        def forward(self, x):
            # Đầu vào x có kích thước (batch_size, 30, 4)
            out, _ = self.lstm1(x)
            out = self.dropout1(out)
            out, _ = self.lstm2(out)
            # Chỉ lấy hidden state tại time step cuối cùng (t = 30)
            last_step = out[:, -1, :]
            out = self.dropout2(last_step)
            out = self.fc(out)
            return self.relu(out)


class NumpyLSTMRULPredictor:
    """
    Động cơ suy diễn thuần NumPy (Pure NumPy Inference Engine) ở trạng thái NGUYÊN MẪU CHƯA HUẤN LUYỆN.
    Trọng số được khởi tạo xác định (Xavier/He seed=42, b_fc=45.0) kết hợp công thức hiệu chỉnh heuristic,
    chưa được huấn luyện trên tập dữ liệu hỏng hóc thực tế có nhãn tại nhà máy.
    """
    is_trained_on_real_data = IS_MODEL_TRAINED
    training_status = MODEL_TRAINING_STATUS
    model_version = MODEL_VERSION

    # Đọc thông tin phiên bản và cấu hình mô hình.
    @classmethod
    def get_model_metadata(cls) -> Dict[str, Any]:
        return {
            "modelName": "NumpyLSTMRULPredictor",
            "modelVersion": cls.model_version,
            "isTrainedOnRealData": cls.is_trained_on_real_data,
            "trainingStatus": cls.training_status,
            "isPrototype": not cls.is_trained_on_real_data,
            "calibrationNote": (
                "Nguyên mẫu thử nghiệm dùng NumpyLSTMRULPredictor với trọng số khởi tạo "
                "và công thức hiệu chỉnh theo độ rung/chênh lệch nhiệt; chưa được huấn luyện "
                "trên dữ liệu hỏng hóc thực tế có nhãn và chưa công bố chỉ số MAE/RMSE."
            ),
        }

    # Khởi tạo NumpyLSTMRULPredictor từ seed.
    def __init__(self, seed: int = 42):
        self.input_dim = FEATURE_DIM
        self.hidden_1 = LSTM_HIDDEN_DIM_1
        self.hidden_2 = LSTM_HIDDEN_DIM_2
        self.dropout_rate = MC_DROPOUT_RATE
        self.weights = self._init_calibrated_weights(seed)

    # Ánh xạ giá trị về khoảng từ 0 đến 1.
    @staticmethod
    def _sigmoid(x):
        return 1.0 / (1.0 + np.exp(-np.clip(x, -15.0, 15.0)))

    # Khởi tạo trọng số đã hiệu chỉnh.
    def _init_calibrated_weights(self, seed: int) -> Dict[str, np.ndarray]:
        rng = np.random.RandomState(seed)
        # Khởi tạo trọng số Xavier / Glorot
        scale1 = 1.0 / math.sqrt(self.input_dim + self.hidden_1)
        scale2 = 1.0 / math.sqrt(self.hidden_1 + self.hidden_2)

        # Trọng số tầng LSTM 1 (4 cổng: i, f, c, o)
        W_gate1 = rng.uniform(-scale1, scale1, (4 * self.hidden_1, self.input_dim))
        U_gate1 = rng.uniform(-scale1, scale1, (4 * self.hidden_1, self.hidden_1))
        b_gate1 = np.zeros(4 * self.hidden_1)
        b_gate1[self.hidden_1:2 * self.hidden_1] = 1.0  # Độ lệch của cổng quên bằng 1.0

        # Trọng số tầng LSTM 2
        W_gate2 = rng.uniform(-scale2, scale2, (4 * self.hidden_2, self.hidden_1))
        U_gate2 = rng.uniform(-scale2, scale2, (4 * self.hidden_2, self.hidden_2))
        b_gate2 = np.zeros(4 * self.hidden_2)
        b_gate2[self.hidden_2:2 * self.hidden_2] = 1.0

        # Trọng số FC đầu ra
        W_fc = rng.uniform(-0.1, 0.1, (1, self.hidden_2))
        b_fc = np.array([45.0])  # Baseline RUL khởi điểm trung bình công nghiệp

        return {
            'W_gate1': W_gate1, 'U_gate1': U_gate1, 'b_gate1': b_gate1,
            'W_gate2': W_gate2, 'U_gate2': U_gate2, 'b_gate2': b_gate2,
            'W_fc': W_fc, 'b_fc': b_fc
        }

    # Tạm bỏ một số đầu ra và bù tỷ lệ cho phần còn lại.
    def _apply_inverted_dropout(self, x: np.ndarray, p: float, training: bool) -> np.ndarray:
        if not training or p <= 0.0:
            return x
        keep_prob = 1.0 - p
        mask = (np.random.rand(*x.shape) < keep_prob).astype(np.float32)
        return (x * mask) / keep_prob

    # Tính một lượt dự báo.
    # TRA CỨU | LSTM dự đoán tuổi thọ còn lại RUL. Tính một lượt lan truyền tiến.
    def forward_one_pass(self, sequence_30x4: np.ndarray, apply_dropout: bool = True) -> float:
        """
        Thực hiện một lượt lan truyền xuôi (Forward pass).
        sequence_30x4: ma trận numpy shape (30, 4) đã chuẩn hóa Min-Max về [0, 1].
        """
        W1 = self.weights['W_gate1']
        U1 = self.weights['U_gate1']
        b1 = self.weights['b_gate1']
        H1 = self.hidden_1

        seq_len = sequence_30x4.shape[0]
        h1 = np.zeros(H1, dtype=np.float32)
        c1 = np.zeros(H1, dtype=np.float32)
        lstm1_out = np.zeros((seq_len, H1), dtype=np.float32)

        # Forward LSTM Layer 1 qua 30 bước thời gian
        for t in range(seq_len):
            x_t = sequence_30x4[t]
            gates = np.dot(W1, x_t) + np.dot(U1, h1) + b1
            i_t = self._sigmoid(gates[0:H1])
            f_t = self._sigmoid(gates[H1:2*H1])
            c_cand = np.tanh(gates[2*H1:3*H1])
            o_t = self._sigmoid(gates[3*H1:4*H1])

            c1 = f_t * c1 + i_t * c_cand
            h1 = o_t * np.tanh(c1)
            lstm1_out[t] = h1

        # Lớp 2. Lần áp dụng Dropout đầu tiên
        lstm1_out = self._apply_inverted_dropout(lstm1_out, self.dropout_rate, training=apply_dropout)

        # Lan truyền tiến qua lớp LSTM thứ hai
        W2 = self.weights['W_gate2']
        U2 = self.weights['U_gate2']
        b2 = self.weights['b_gate2']
        H2 = self.hidden_2

        h2 = np.zeros(H2, dtype=np.float32)
        c2 = np.zeros(H2, dtype=np.float32)

        for t in range(seq_len):
            x_t = lstm1_out[t]
            gates = np.dot(W2, x_t) + np.dot(U2, h2) + b2
            i_t = self._sigmoid(gates[0:H2])
            f_t = self._sigmoid(gates[H2:2*H2])
            c_cand = np.tanh(gates[2*H2:3*H2])
            o_t = self._sigmoid(gates[3*H2:4*H2])

            c2 = f_t * c2 + i_t * c_cand
            h2 = o_t * np.tanh(c2)

        # Layer 4: Dropout 2 trên hidden state cuối cùng
        last_hidden = self._apply_inverted_dropout(h2, self.dropout_rate, training=apply_dropout)

        # Lớp 5. Kết nối đầy đủ rồi áp dụng ReLU
        raw_pred = float(np.squeeze(np.dot(self.weights['W_fc'], last_hidden) + self.weights['b_fc']))

        # Cơ chế physics-informed degradation adjustment:
        # Nếu rung và nhiệt vi sai tăng cao nhưng tải trọng bình thường -> RUL suy giảm nhanh
        recent_vib = float(np.mean(sequence_30x4[-5:, 0]))
        recent_temp = float(np.mean(sequence_30x4[-5:, 1]))
        recent_load = float(np.mean(sequence_30x4[-5:, 3]))

        degradation_intensity = (recent_vib * 0.6 + recent_temp * 0.4) / max(0.5, recent_load)
        calibrated_rul = raw_pred * (1.0 - 0.7 * min(1.0, degradation_intensity))

        # ReLU bảo đảm RUL >= 0
        return max(0.0, min(RUL_MAX_CLIP_DAYS, calibrated_rul))


# Dùng chung một thể hiện mô hình
_GLOBAL_MODEL = None

# Lấy mô hình dự báo thời gian sử dụng còn lại.
def get_rul_model() -> NumpyLSTMRULPredictor:
    """Trả về instance mô hình duy nhất đã được khởi tạo an toàn."""
    global _GLOBAL_MODEL
    if _GLOBAL_MODEL is None:
        _GLOBAL_MODEL = NumpyLSTMRULPredictor()
    return _GLOBAL_MODEL
