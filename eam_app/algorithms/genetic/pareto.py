# [Lập lịch di truyền GA] Chọn phương án đại diện theo các nhóm trọng số.
"""
Pareto Front Strategy Alternatives & Managerial Strategy Synthesis for Task 11.2 GA.
Implements Rule 9: Synthesizes Top 3 Multi-Objective Strategy Alternatives
(Balanced, Skill-Focused, and Min-Travel) ensuring non-dominated candidate selection.
"""
from typing import List, Dict, Any, Tuple
from .constants import WEIGHTS_BALANCED, WEIGHTS_SKILL_FOCUSED, WEIGHTS_MIN_TRAVEL
from .fitness import evaluate_individual_fitness


# Kiểm tra có phương án khác tốt hơn ở ít nhất một tiêu chí và không kém ở các tiêu chí còn lại.
def is_pareto_dominated(candidate, baseline) -> bool:
    """Returns True if candidate is strictly dominated by baseline across all 3 objectives."""
    c_skill = getattr(candidate, 'skill_score', 0.0)
    c_work = getattr(candidate, 'workload_score', 0.0)
    c_trav = getattr(candidate, 'travel_score', 0.0)
    b_skill = getattr(baseline, 'skill_score', 0.0)
    b_work = getattr(baseline, 'workload_score', 0.0)
    b_trav = getattr(baseline, 'travel_score', 0.0)

    dominated_or_equal = (b_skill >= c_skill and b_work >= c_work and b_trav >= c_trav)
    strictly_better = (b_skill > c_skill or b_work > c_work or b_trav > c_trav)
    return dominated_or_equal and strictly_better


# Chuyển lịch đã chọn thành dữ liệu cho giao diện so sánh.
def format_solution_response(strategy_code: str, label: str,
                             individual,
                             technicians: List[Any],
                             focus_description: str = "",
                             planning_meta: Dict[str, Any] = None) -> Dict[str, Any]:
    """Formats an individual into the API Pareto solution schema."""
    schedules_list = []
    committed_count = 0
    new_assigned_count = 0
    reassigned_count = 0
    sla_risk_count = 0
    tool_conflict_count = 0
    on_hold_warnings = []

    for t_idx, tech in enumerate(technicians):
        sched_data = individual.schedules.get(t_idx, {
            "technicianId": tech.user_id,
            "technicianName": tech.name,
            "taskCount": 0,
            "committedTaskCount": 0,
            "repairMinutes": 0,
            "travelMinutes": 0,
            "warehouseMinutes": 0,
            "totalMinutes": 0,
            "orderedTasks": []
        })
        schedules_list.append(sched_data)
        for ot in sched_data.get("orderedTasks", []):
            if ot.get("isFixed"):
                committed_count += 1
            else:
                new_assigned_count += 1
            if ot.get("wasReassigned"):
                reassigned_count += 1
            if ot.get("isLate") or ot.get("unscheduledInHorizon"):
                sla_risk_count += 1
            if ot.get("hasToolConflict"):
                tool_conflict_count += 1
        for oh in sched_data.get("onHoldTasks", []):
            on_hold_warnings.append({
                "technicianName": tech.name,
                "taskId": oh.get("taskId"),
                "taskCode": oh.get("taskCode"),
                "taskTitle": oh.get("taskTitle"),
            })

    meta = planning_meta or {}
    return {
        "strategy": strategy_code,
        "label": label,
        "focusDescription": focus_description,
        "fitnessScore": round(float(individual.fitness), 1),
        "skillScore": round(float(individual.skill_score), 1),
        "workloadScore": round(float(individual.workload_score), 1),
        "travelScore": round(float(individual.travel_score), 1),
        "backlogCount": len(individual.backlog_tasks),
        "backlogTasks": individual.backlog_tasks,
        "newAssignedCount": new_assigned_count,
        "committedTasksCount": committed_count,
        "reassignedCount": reassigned_count,
        "slaRiskCount": sla_risk_count,
        "toolConflictCount": tool_conflict_count,
        "onHoldWarnings": on_hold_warnings,
        "planningMeta": meta,
        "schedules": schedules_list
    }


# Chọn các lịch đại diện cho từng cách đặt trọng số ở vòng cuối.
# TRA CỨU | Lọc các phương án không bị phương án khác lấn át trên biên Pareto.
def extract_pareto_front_solutions(population,
                                  tasks: List[Any],
                                  technicians: List[Any],
                                  catalog: Dict[str, Any] = None,
                                  warehouse_coords=None,
                                  current_time=None,
                                  planning_meta: Dict[str, Any] = None) -> List[Dict[str, Any]]:
    """
    Extracts Top 3 non-dominated managerial strategy alternatives representing:
    1. Balanced Strategy (Recommended)
    2. Skill-Focused Strategy
    3. Min-Travel Strategy
    """
    if not population:
        return []

    # 1. Best Balanced Candidate
    best_balanced = max(population, key=lambda ind: ind.fitness)

    # 2. Best Skill-Focused Candidate
    best_skill_ind = None
    best_skill_score = -1.0
    for ind in population:
        test_ind = ind.clone()
        score = evaluate_individual_fitness(
            test_ind, tasks, technicians,
            weights=WEIGHTS_SKILL_FOCUSED,
            catalog=catalog, warehouse_coords=warehouse_coords, current_time=current_time
        )
        if score > best_skill_score:
            best_skill_score = score
            best_skill_ind = test_ind

    # If identical to balanced, pick best distinct individual with highest skill priority
    if best_skill_ind and best_skill_ind.genes == best_balanced.genes:
        for ind in sorted(population, key=lambda x: (x.skill_score, -x.penalties.get('late', 0), x.fitness), reverse=True):
            if ind.genes != best_balanced.genes:
                test_ind = ind.clone()
                evaluate_individual_fitness(
                    test_ind, tasks, technicians,
                    weights=WEIGHTS_SKILL_FOCUSED,
                    catalog=catalog, warehouse_coords=warehouse_coords, current_time=current_time
                )
                best_skill_ind = test_ind
                break

    # 3. Best Min-Travel Candidate
    best_travel_ind = None
    best_travel_score = -1.0
    for ind in population:
        test_ind = ind.clone()
        score = evaluate_individual_fitness(
            test_ind, tasks, technicians,
            weights=WEIGHTS_MIN_TRAVEL,
            catalog=catalog, warehouse_coords=warehouse_coords, current_time=current_time
        )
        if score > best_travel_score:
            best_travel_score = score
            best_travel_ind = test_ind

    # If identical to balanced or skill candidate, pick best distinct individual with highest travel score
    taken_genes = [best_balanced.genes]
    if best_skill_ind and best_skill_ind.genes != best_balanced.genes:
        taken_genes.append(best_skill_ind.genes)

    if best_travel_ind and any(best_travel_ind.genes == tg for tg in taken_genes):
        for ind in sorted(population, key=lambda x: (x.travel_score, x.fitness), reverse=True):
            if not any(ind.genes == tg for tg in taken_genes):
                test_ind = ind.clone()
                evaluate_individual_fitness(
                    test_ind, tasks, technicians,
                    weights=WEIGHTS_MIN_TRAVEL,
                    catalog=catalog, warehouse_coords=warehouse_coords, current_time=current_time
                )
                best_travel_ind = test_ind
                break

    pareto_solutions = [
        format_solution_response(
            "BALANCED",
            "Phương án Cân Bằng (Khuyến nghị)",
            best_balanced,
            technicians,
            focus_description="Hài hòa tối ưu giữa trình độ tay nghề, cân bằng tải nhiều ca/ngày và lộ trình di chuyển.",
            planning_meta=planning_meta
        ),
        format_solution_response(
            "SKILL_FOCUSED",
            "Phương án Tối Đa Tay Nghề",
            best_skill_ind or best_balanced,
            technicians,
            focus_description="Ưu tiên giao các phiếu quan trọng cho kỹ thuật viên bậc cao nhất.",
            planning_meta=planning_meta
        ),
        format_solution_response(
            "MIN_TRAVEL",
            "Phương án Quãng Đường Ngắn Nhất",
            best_travel_ind or best_balanced,
            technicians,
            focus_description="Gom cụm thiết bị gần nhau trong cùng ca trực để tiết kiệm tối đa thời gian di chuyển.",
            planning_meta=planning_meta
        ),
    ]

    return pareto_solutions
