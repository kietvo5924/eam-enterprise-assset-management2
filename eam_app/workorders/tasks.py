# Tác vụ chạy nền phục vụ phiếu công việc.
from celery import shared_task
import logging

logger = logging.getLogger(__name__)


# Chạy lập lịch nhiều ca trong tác vụ nền.
@shared_task(bind=True, name='workorders.run_ga_optimization_task', queue='optimization')
def run_ga_optimization_task(self, job_id: str, population_size: int = None, planning_config: dict = None):
    """
    Celery background worker task executing Genetic Algorithm scheduling.
    Dispatched on 'optimization' queue.
    """
    logger.info(f"Celery worker received GA task for job {job_id}")
    from algorithms.genetic.service import GASchedulingService
    GASchedulingService.execute_job_sync(job_id, population_size=population_size, planning_config=planning_config)
    return {"jobId": job_id, "status": "COMPLETED"}
