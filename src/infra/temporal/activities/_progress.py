import logging
from uuid import UUID

from ddf.application.utils import get_or_raise_not_found

from src.application.processing.progress import ThrottledProgressReporter, report_job_progress
from src.application.video_analysis.operations import VIDEO_ANALYSIS_OPERATION
from src.domain.processing import ProcessingJob
from src.infra.database.repositories import SqlAlchemyProcessingJobRepository
from src.infra.temporal.dependencies.session import SessionFactory

logger = logging.getLogger(__name__)


async def safe_report_job_progress(
    job_id: UUID,
    *,
    reporter: ThrottledProgressReporter,
    session_factory: SessionFactory,
    phase: str,
    force: bool = False,
    completed: int | None = None,
    total: int | None = None,
) -> None:
    """Loads the job and publishes progress. Never raises into the activity."""

    # noinspection PyBroadException
    try:
        async with session_factory() as session:
            job = await get_or_raise_not_found(
                SqlAlchemyProcessingJobRepository(session).read,
                job_id,
                ProcessingJob,
            )
        await report_job_progress(
            reporter,
            job,
            phase=phase,
            force=force,
            completed=completed,
            total=total,
        )
    except Exception:
        logger.debug("Best-effort progress skipped for job %s", job_id, exc_info=True)


async def safe_report_capability_progress(
    job_id: UUID,
    *,
    reporter: ThrottledProgressReporter,
    session_factory: SessionFactory,
    force: bool = False,
    completed: int | None = None,
    total: int | None = None,
) -> None:
    # noinspection PyBroadException
    try:
        async with session_factory() as session:
            job = await get_or_raise_not_found(
                SqlAlchemyProcessingJobRepository(session).read,
                job_id,
                ProcessingJob,
            )
        phase = "analyzing_frames" if job.operation == VIDEO_ANALYSIS_OPERATION else "recognizing"
        await report_job_progress(
            reporter,
            job,
            phase=phase,
            force=force,
            completed=completed,
            total=total,
        )
    except Exception:
        logger.debug("Best-effort progress skipped for job %s", job_id, exc_info=True)


__all__ = ["safe_report_capability_progress", "safe_report_job_progress"]
