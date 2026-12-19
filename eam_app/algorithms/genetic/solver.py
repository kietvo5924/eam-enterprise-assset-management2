# [Lập lịch di truyền GA] Tìm phương án cho bài toán lập lịch nhiều ca.
"""
Vòng lặp tiến hóa và bộ giải lập lịch bằng thuật toán di truyền GA (11.2).
Khi tiến hóa đình trệ, điều chỉnh đột biến theo quy tắc 5. Bảo toàn cá thể ưu tú (TC-GA-01)
và báo tiến độ theo từng thế hệ.
"""
import numpy as np
from typing import List, Dict, Any, Callable, Optional
from django.utils import timezone
from .constants import (
    DEFAULT_POPULATION_SIZE, DEFAULT_MAX_GENERATIONS,
    DEFAULT_MUTATION_RATE, CATACLYSMIC_MUTATION_RATE,
    DEFAULT_CROSSOVER_RATE, STAGNATION_THRESHOLD,
    CATACLYSMIC_BURST_GENERATIONS, ELITISM_RATIO, WEIGHTS_BALANCED
)
from .chromosome import GATask, GATechnician, GAIndividual
from .operators import initialize_population, tournament_select, uniform_crossover, mutate
from .fitness import evaluate_individual_fitness
from .pareto import extract_pareto_front_solutions


# TRA CỨU | Thuật toán di truyền GA. Vòng lặp tiến hóa qua các thế hệ nằm trong run.
class MaintenanceGAScheduler:
    """
    Lập lịch bảo trì đa mục tiêu bằng thuật toán di truyền.
    """
    # Khởi tạo MaintenanceGAScheduler từ work_orders, technicians, config.
    def __init__(self,
                 work_orders: List[Any],
                 technicians: List[Any],
                 config: Dict[str, Any] = None,
                 catalog: Dict[str, Any] = None,
                 warehouse_coords=None,
                 current_time=None,
                 today_schedules: Optional[Dict[Any, Any]] = None,
                 in_progress_wos: Optional[Dict[Any, Any]] = None,
                 progress_callback: Optional[Callable[[int, int, float, List[Dict]], None]] = None,
                 schedules_by_tech: Optional[Dict[Any, List[Any]]] = None,
                 committed_wos_by_tech: Optional[Dict[Any, List[Any]]] = None,
                 on_hold_wos_by_tech: Optional[Dict[Any, List[Any]]] = None,
                 planning_start_date=None,
                 planning_horizon_days: int = 7,
                 allow_reassign_assigned: bool = False):
        cfg = config or {}
        self.random_seed = cfg.get('randomSeed') or cfg.get('seed') or cfg.get('random_seed')
        if self.random_seed is not None:
            import random
            np.random.seed(int(self.random_seed))
            random.seed(int(self.random_seed))

        self.pop_size = int(cfg.get('populationSize', DEFAULT_POPULATION_SIZE))
        self.max_gen = int(cfg.get('maxGenerations', DEFAULT_MAX_GENERATIONS))
        self.catalog = catalog
        self.warehouse_coords = warehouse_coords
        self.current_time = current_time or timezone.now()
        self.progress_callback = progress_callback
        self.today_schedules = today_schedules or {}
        self.in_progress_wos = in_progress_wos or {}
        self.schedules_by_tech = schedules_by_tech or {}
        self.committed_wos_by_tech = committed_wos_by_tech or {}
        self.on_hold_wos_by_tech = on_hold_wos_by_tech or {}
        self.planning_start_date = planning_start_date
        self.planning_horizon_days = int(planning_horizon_days or 7)
        self.allow_reassign_assigned = bool(allow_reassign_assigned)

        # Chuyển sang cấu trúc dữ liệu gọn để đánh giá nhiều lần
        self.tasks = [
            GATask(
                wo,
                catalog=catalog,
                allow_reassign=(
                    self.allow_reassign_assigned if getattr(wo, 'status', 'CREATED') == 'ASSIGNED'
                    else (getattr(wo, 'status', 'CREATED') in ('CREATED', 'PENDING'))
                )
            )
            if not isinstance(wo, GATask) else wo
            for wo in work_orders
        ]
        self.techs = [
            GATechnician(
                t,
                current_time=self.current_time,
                catalog=catalog,
                today_schedule=self.today_schedules.get(getattr(t, 'user_id', None)),
                active_wo=self.in_progress_wos.get(str(getattr(t, 'user_id', ''))),
                schedules=self.schedules_by_tech.get(getattr(t, 'user_id', None)) if schedules_by_tech is not None else None,
                committed_wos=self.committed_wos_by_tech.get(str(getattr(t, 'user_id', ''))),
                on_hold_wos=self.on_hold_wos_by_tech.get(str(getattr(t, 'user_id', ''))),
                planning_start_date=self.planning_start_date,
                planning_horizon_days=self.planning_horizon_days
            )
            if hasattr(t, 'skills') else t
            for t in technicians
        ]

        self.mutation_rate = DEFAULT_MUTATION_RATE
        self.stagnation_count = 0
        self.cataclysmic_burst_remaining = 0
        self.best_fitness = 0.0
        self.convergence_history = []
        self.population: List[GAIndividual] = []

    # Lặp qua các thế hệ và theo dõi mức cải thiện điểm.
    def run(self) -> Dict[str, Any]:
        """Chạy quá trình tiến hóa qua các thế hệ."""
        if not self.tasks or not self.techs:
            return {
                "bestFitness": 0.0,
                "currentGeneration": 0,
                "maxGenerations": self.max_gen,
                "convergenceHistory": [],
                "paretoSolutions": []
            }

        # 1. Khởi tạo quần thể gồm 20% cá thể theo kinh nghiệm và 80% ngẫu nhiên có kiểm soát
        self.population = initialize_population(
            pop_size=self.pop_size,
            tasks=self.tasks,
            technicians=self.techs,
            catalog=self.catalog
        )

        n_techs = len(self.techs)
        elitism_k = max(1, int(self.pop_size * ELITISM_RATIO))

        # 2. Vòng lặp tiến hóa
        for gen in range(1, self.max_gen + 1):
            # Tính độ thích nghi của từng cá thể
            fitness_values = []
            for ind in self.population:
                f_val = evaluate_individual_fitness(
                    ind,
                    tasks=self.tasks,
                    technicians=self.techs,
                    weights=WEIGHTS_BALANCED,
                    catalog=self.catalog,
                    warehouse_coords=self.warehouse_coords,
                    current_time=self.current_time
                )
                fitness_values.append(f_val)

            current_gen_best = max(fitness_values)
            current_gen_avg = round(float(np.mean(fitness_values)), 1)

            # Quy tắc 5. Phát hiện đình trệ để tăng mức đột biến
            # Chỉ coi là tiến bộ khi điểm vượt mốc tham chiếu theo hệ số 1,001 để tránh nhiễu nhỏ.
            if current_gen_best <= (self.best_fitness * 1.001):
                self.stagnation_count += 1
            else:
                self.stagnation_count = 0
                self.best_fitness = current_gen_best

            # Khi điểm gần như đứng yên liên tiếp, tăng xác suất đột biến trong một số vòng để thử lịch khác.
            if self.stagnation_count >= STAGNATION_THRESHOLD:
                # Kích hoạt đợt đột biến mạnh
                self.cataclysmic_burst_remaining = CATACLYSMIC_BURST_GENERATIONS
                self.stagnation_count = 0  # Đặt lại bộ đếm

            if self.cataclysmic_burst_remaining > 0:
                self.mutation_rate = CATACLYSMIC_MUTATION_RATE
                self.cataclysmic_burst_remaining -= 1
            else:
                self.mutation_rate = DEFAULT_MUTATION_RATE

            # Xếp cá thể theo độ thích nghi giảm dần
            self.population.sort(key=lambda ind: ind.fitness, reverse=True)

            # Ghi mốc hội tụ ở thế hệ đầu, cuối và mỗi 10 thế hệ
            if gen == 1 or gen % 10 == 0 or gen == self.max_gen:
                self.convergence_history.append({
                    "generation": gen,
                    "bestFitness": round(current_gen_best, 1),
                    "avgFitness": current_gen_avg
                })
                if self.progress_callback:
                    try:
                        self.progress_callback(gen, self.max_gen, current_gen_best, self.convergence_history)
                    except Exception:
                        pass

            if gen == self.max_gen:
                break

            # -------------------------------------------------------------
            # 3. Tạo thế hệ mới bằng bảo toàn cá thể ưu tú, lai ghép và đột biến
            # -------------------------------------------------------------
            new_generation = []

            # TC-GA-01. Sao chép nguyên trạng 5% cá thể tốt nhất
            for top_i in range(elitism_k):
                new_generation.append(self.population[top_i].clone())

            # Tạo các cá thể còn thiếu cho đủ kích thước quần thể
            while len(new_generation) < self.pop_size:
                p1 = tournament_select(self.population)
                p2 = tournament_select(self.population)

                c1, c2 = uniform_crossover(p1, p2, crossover_rate=DEFAULT_CROSSOVER_RATE)

                c1_mutated = mutate(
                    c1,
                    mutation_rate=self.mutation_rate,
                    num_techs=n_techs,
                    tasks=self.tasks,
                    technicians=self.techs,
                    catalog=self.catalog
                )
                new_generation.append(c1_mutated)

                if len(new_generation) < self.pop_size:
                    c2_mutated = mutate(
                        c2,
                        mutation_rate=self.mutation_rate,
                        num_techs=n_techs,
                        tasks=self.tasks,
                        technicians=self.techs,
                        catalog=self.catalog
                    )
                    new_generation.append(c2_mutated)

            self.population = new_generation

        # -------------------------------------------------------------
        # 4. Chọn ba phương án trên biên Pareto (quy tắc 9)
        # -------------------------------------------------------------
        start_d_str = self.planning_start_date.strftime("%Y-%m-%d") if self.planning_start_date else timezone.localtime(self.current_time).date().strftime("%Y-%m-%d")
        from datetime import timedelta
        base_d = self.planning_start_date or timezone.localtime(self.current_time).date()
        end_d_str = (base_d + timedelta(days=max(1, self.planning_horizon_days) - 1)).strftime("%Y-%m-%d")
        planning_meta = {
            "startDate": start_d_str,
            "endDate": end_d_str,
            "horizonDays": self.planning_horizon_days,
            "allowReassignAssigned": self.allow_reassign_assigned,
            "totalOptimizableTasks": len(self.tasks),
            "totalTechnicians": len(self.techs),
        }

        pareto_solutions = extract_pareto_front_solutions(
            self.population,
            tasks=self.tasks,
            technicians=self.techs,
            catalog=self.catalog,
            warehouse_coords=self.warehouse_coords,
            current_time=self.current_time,
            planning_meta=planning_meta
        )

        return {
            "bestFitness": round(self.best_fitness, 1),
            "currentGeneration": self.max_gen,
            "maxGenerations": self.max_gen,
            "convergenceHistory": self.convergence_history,
            "paretoSolutions": pareto_solutions
        }
