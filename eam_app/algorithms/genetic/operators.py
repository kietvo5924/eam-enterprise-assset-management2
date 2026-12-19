# [Lập lịch di truyền GA] Khởi tạo, chọn lọc và biến đổi các phương án lịch.
"""
Adaptive Genetic Operators: Tournament Selection, Uniform Crossover,
Adaptive Cataclysmic Mutation, Heuristic Seeding, and Multi-Floorplan Repair Operator.
Implements Rule 5 (Adaptive Mutation) and Rule 6 (Heuristic Seeding).
"""
import random
from typing import List, Any, Dict, Optional, Tuple
from .chromosome import GAIndividual
from .constants import (
    DEFAULT_CROSSOVER_RATE, DEFAULT_MUTATION_RATE,
    CATACLYSMIC_MUTATION_RATE, TOURNAMENT_SIZE, HEURISTIC_SEEDING_RATIO
)
from algorithms.hungarian.cost_matrix import is_certification_satisfied, is_skill_satisfied


# Kiểm tra kỹ thuật viên có đủ điều kiện nhận việc.
def _is_tech_qualified_for_task(task, tech, catalog=None) -> bool:
    """Checks hard eligibility: available shift capacity, cert, skill, min level, floorplan."""
    if getattr(tech, 'has_explicit_schedule_context', False) and (getattr(tech, 'total_horizon_minutes', 0) or 0) <= 0:
        return False

    if task.required_certification and not is_certification_satisfied(
        task.required_certification, tech.certifications, tech_user=getattr(tech, 'user', None), catalog=catalog
    ):
        return False

    if task.required_skill and not is_skill_satisfied(
        task.required_skill, tech.skills, catalog=catalog
    ):
        return False

    req_level = getattr(task, 'min_skill_level', None) or 1
    if getattr(tech, 'skill_level', 1) < req_level:
        return False

    if not tech.is_roving and tech.floorplan_id and task.floorplan_id:
        if tech.floorplan_id != task.floorplan_id:
            return False

    return True


# Sửa những vị trí phân công không hợp lệ sau khi thay đổi lịch.
# TRA CỨU | Sửa phương án vi phạm ràng buộc sau khi thay đổi nhiễm sắc thể.
def repair_individual_constraints(individual: GAIndividual,
                                  tasks: List[Any],
                                  technicians: List[Any],
                                  catalog: Dict[str, Any] = None) -> GAIndividual:
    """
    Repair Operator: Enforces safety certifications, required skills, min skill level,
    floorplan compatibility, active shift availability, and dependency validity.
    """
    n_techs = len(technicians)
    for j, task in enumerate(tasks):
        assigned_tech_idx = individual.genes[j]
        if assigned_tech_idx >= n_techs:
            continue

        tech = technicians[assigned_tech_idx]
        if not _is_tech_qualified_for_task(task, tech, catalog=catalog):
            qualified_indices = [
                t_idx for t_idx, cand_tech in enumerate(technicians)
                if _is_tech_qualified_for_task(task, cand_tech, catalog=catalog)
            ]
            individual.genes[j] = random.choice(qualified_indices) if qualified_indices else n_techs

    # Ensure if prerequisite WO A in this batch is pushed to Backlog, dependent WO B also goes to Backlog
    id_to_idx = {t.id: idx for idx, t in enumerate(tasks)}
    changed = True
    while changed:
        changed = False
        for j, task in enumerate(tasks):
            if individual.genes[j] >= n_techs:
                continue
            dep_id = getattr(task, 'depends_on_wo_id', None)
            if dep_id and dep_id in id_to_idx:
                if individual.genes[id_to_idx[dep_id]] >= n_techs:
                    individual.genes[j] = n_techs
                    changed = True

    return individual


# Tạo lịch ban đầu bằng cách chọn phương án phù hợp ở từng bước.
def generate_greedy_seed(tasks: List[Any], technicians: List[Any], catalog=None) -> GAIndividual:
    """
    Rule 6: Generates a high-quality heuristic seed using Greedy Multi-Shift Workload Balancing.
    Prioritizes prerequisite tasks, earliest deadlines, urgent priorities, and existing committed loads.
    """
    n_techs = len(technicians)
    m_tasks = len(tasks)
    genes = [n_techs] * m_tasks

    # Track already-committed minutes + newly assigned minutes per technician
    tech_minutes = {
        i: int(getattr(technicians[i], 'committed_minutes', 0) or getattr(technicians[i], 'in_progress_remaining_minutes', 0) or 0)
        for i in range(n_techs)
    }

    task_ids_in_batch = {t.id for t in tasks}

    # Xác định thứ tự ưu tiên khi xét việc.
    def _task_sort_key(idx: int):
        tsk = tasks[idx]
        has_intra_dep = 1 if (getattr(tsk, 'depends_on_wo_id', None) in task_ids_in_batch) else 0
        due_ts = tsk.due_date.timestamp() if getattr(tsk, 'due_date', None) else float('inf')
        return (has_intra_dep, -tsk.priority_weight, due_ts, -tsk.estimated_duration_minutes)

    sorted_task_indices = sorted(range(m_tasks), key=_task_sort_key)

    for j in sorted_task_indices:
        task = tasks[j]
        best_tech_idx = None
        min_load_ratio = float('inf')

        for t_idx, tech in enumerate(technicians):
            if not _is_tech_qualified_for_task(task, tech, catalog=catalog):
                continue

            wins = getattr(tech, 'shift_windows', None)
            cap = getattr(tech, 'total_horizon_minutes', 0) or tech.max_shift_minutes
            if wins and not any(w.max_minutes >= task.estimated_duration_minutes for w in wins):
                continue

            future_load = tech_minutes[t_idx] + task.estimated_duration_minutes
            if future_load <= cap:
                load_ratio = future_load / float(max(1, cap))
                if load_ratio < min_load_ratio:
                    min_load_ratio = load_ratio
                    best_tech_idx = t_idx

        if best_tech_idx is not None:
            genes[j] = best_tech_idx
            tech_minutes[best_tech_idx] += task.estimated_duration_minutes
        else:
            genes[j] = n_techs

    ind = GAIndividual(genes)
    return repair_individual_constraints(ind, tasks, technicians, catalog=catalog)


# Tạo tập lịch ban đầu gồm cả lịch dựng theo quy tắc và lịch ngẫu nhiên.
# TRA CỨU | Thuật toán di truyền GA. Khởi tạo quần thể lịch làm việc.
def initialize_population(pop_size: int,
                          tasks: List[Any],
                          technicians: List[Any],
                          catalog: Dict[str, Any] = None) -> List[GAIndividual]:
    """
    Initializes population: 20% Heuristic Seeds + 80% Random with Constraint Repair.
    """
    n_techs = len(technicians)
    m_tasks = len(tasks)
    population = []

    # Number of heuristic seeds (20%)
    num_seeds = max(1, int(pop_size * HEURISTIC_SEEDING_RATIO))

    # 1. Generate Heuristic Seeds
    base_seed = generate_greedy_seed(tasks, technicians, catalog=catalog)
    population.append(base_seed)

    for _ in range(num_seeds - 1):
        # Slightly perturbed variants of the greedy seed for gene diversity
        seed_copy = base_seed.clone()
        num_mutations = max(1, int(m_tasks * 0.10))
        for _ in range(num_mutations):
            rand_j = random.randint(0, m_tasks - 1)
            seed_copy.genes[rand_j] = random.randint(0, n_techs)
        repaired_seed = repair_individual_constraints(seed_copy, tasks, technicians, catalog=catalog)
        population.append(repaired_seed)

    # 2. Generate Remaining Individuals (80% Random with Repair)
    while len(population) < pop_size:
        genes = [random.randint(0, n_techs) for _ in range(m_tasks)]
        ind = GAIndividual(genes)
        repaired = repair_individual_constraints(ind, tasks, technicians, catalog=catalog)
        population.append(repaired)

    return population


# Chọn lịch tốt trong một nhóm ứng viên để tạo thế hệ sau.
# TRA CỨU | Chọn lọc bằng đấu giải để chọn cá thể cha mẹ.
def tournament_select(population: List[GAIndividual], k: int = TOURNAMENT_SIZE) -> GAIndividual:
    """Tournament Selection: Samples k candidates and returns the one with highest fitness."""
    candidates = random.sample(population, min(k, len(population)))
    return max(candidates, key=lambda ind: ind.fitness)


# Kết hợp lựa chọn từ hai lịch cha mẹ theo từng vị trí.
# TRA CỨU | Lai ghép đồng đều để tạo lịch con từ hai lịch cha mẹ.
def uniform_crossover(parent1: GAIndividual, parent2: GAIndividual,
                      crossover_rate: float = DEFAULT_CROSSOVER_RATE) -> Tuple[GAIndividual, GAIndividual]:
    """Uniform Crossover with probability Pc."""
    if random.random() > crossover_rate:
        return parent1.clone(), parent2.clone()

    child1_genes = []
    child2_genes = []
    for g1, g2 in zip(parent1.genes, parent2.genes):
        if random.random() < 0.5:
            child1_genes.append(g1)
            child2_genes.append(g2)
        else:
            child1_genes.append(g2)
            child2_genes.append(g1)

    return GAIndividual(child1_genes), GAIndividual(child2_genes)


# Thử thay đổi một số vị trí để tìm lịch khác.
# TRA CỨU | Đột biến nhiễm sắc thể để thử phương án phân công khác.
def mutate(individual: GAIndividual,
           mutation_rate: float,
           num_techs: int,
           tasks: List[Any],
           technicians: List[Any],
           catalog: Dict[str, Any] = None) -> GAIndividual:
    """
    Mutates individual genes with rate Pm.
    Includes Repair Operator afterwards to guarantee certification and floorplan safety.
    """
    for j in range(len(individual.genes)):
        if random.random() < mutation_rate:
            individual.genes[j] = random.randint(0, num_techs)

    return repair_individual_constraints(individual, tasks, technicians, catalog=catalog)
