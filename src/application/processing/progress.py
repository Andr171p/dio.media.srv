import logging
import time
from uuid import UUID

from ddf.application.events import EventPublisher

from src.domain.processing import ProcessingJob, ProcessingJobProgressed

logger = logging.getLogger(__name__)


def progressed_event(
    job: ProcessingJob,
    *,
    phase: str,
    completed: int | None = None,
    total: int | None = None,
) -> ProcessingJobProgressed:
    return ProcessingJobProgressed(
        job_id=job.id,
        asset_id=job.asset_id,
        namespace=job.scope.namespace,
        operation=job.operation,
        phase=phase,
        completed=completed,
        total=total,
    )


class ThrottledProgressReporter:
    """Best-effort отправка прогресса из activities: не пишет в БД и никогда не роняет activity."""

    def __init__(self, publisher: EventPublisher, *, min_interval_s: float = 1.5) -> None:
        self._publisher = publisher
        self._min_interval_s = min_interval_s
        self._last_sent: dict[UUID, float] = {}

    async def report(self, event: ProcessingJobProgressed, *, force: bool = False) -> None:
        now = time.monotonic()
        last_sent = self._last_sent.get(event.job_id)

        if not force and last_sent is not None and (now - last_sent) < self._min_interval_s:
            return

        self._last_sent[event.job_id] = now

        # noinspection PyBroadException
        try:
            await self._publisher([event])
        except Exception:
            logger.debug("Best-effort progress publish skipped for job %s", event.job_id, exc_info=True)


async def report_job_progress(
    reporter: ThrottledProgressReporter,
    job: ProcessingJob,
    *,
    phase: str,
    force: bool = False,
    completed: int | None = None,
    total: int | None = None,
) -> None:
    await reporter.report(
        progressed_event(job, phase=phase, completed=completed, total=total),
        force=force,
    )


__all__ = ["ThrottledProgressReporter", "progressed_event", "report_job_progress"]
