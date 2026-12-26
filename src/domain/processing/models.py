from typing import Annotated

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from ddf.domain.models import AggregateRoot
from typing_extensions import Doc

from src.domain.assets import AssetRef, AssetScope

from .events import (
    ProcessingJobCancellationRequested,
    ProcessingJobCancelled,
    ProcessingJobFailed,
    ProcessingJobStarted,
    ProcessingJobSucceeded,
)
from .exceptions import InvalidProcessingStateError, ProcessingResultConflictError
from .types import JsonObject, ProcessingStatus
from .vo import ProcessingFailure


@dataclass(kw_only=True)
class ProcessingJob(AggregateRoot):
    """
    Представляет операцию обработки исходного ``Asset``.

    Содержимое ``spec``, ``execution`` и ``result`` определяется
    контрактами соответствующей application-операции.
    """

    asset_id: UUID
    scope: AssetScope

    operation: str
    schema_version: Annotated[int, Doc("Версия входной спецификации")]

    spec: Annotated[JsonObject, Doc("Что запросил клиент")]
    execution: Annotated[
        JsonObject,
        Doc("С какими параметрами выполнялась операция"),
    ] = field(default_factory=dict)

    fingerprint: str
    status: ProcessingStatus

    processor_version: Annotated[str, Doc("Версия реализации обработки, влияющей на результат")]
    result_version: Annotated[int, Doc("Версия схемы результата")] = 1
    result: Annotated[JsonObject | None, Doc("Как выполнилась операция")] = None

    version: int = 0

    artifacts: tuple[AssetRef, ...] = ()
    failure: ProcessingFailure | None = None

    started_at: datetime | None = None
    finished_at: datetime | None = None
    cancellation_requested_at: datetime | None = None

    def start(self, *, now: datetime) -> bool:
        if self.status == ProcessingStatus.RUNNING:
            return False

        self._require_status(ProcessingStatus.PENDING)

        self.status = ProcessingStatus.RUNNING
        self.started_at = now
        self.updated_at = now
        self.register_event(
            ProcessingJobStarted(
                job_id=self.id,
                asset_id=self.asset_id,
                namespace=self.scope.namespace,
                operation=self.operation,
                occurred_on=now,
            )
        )

        return True

    def complete(self, *, result: JsonObject, artifacts: tuple[AssetRef, ...], now: datetime) -> bool:
        if self.status == ProcessingStatus.SUCCEEDED:
            if self.result != result or self.artifacts != artifacts:
                raise ProcessingResultConflictError(
                    "Job already has another result",
                )

            return False

        self._require_status(ProcessingStatus.RUNNING)

        artifact_ids = {artifact.id for artifact in artifacts}

        if len(artifact_ids) != len(artifacts):
            raise ValueError("Duplicate output assets")

        if self.asset_id in artifact_ids:
            raise ValueError("Source asset cannot be an output")

        self.result = deepcopy(result)
        self.artifacts = artifacts

        self._finish(ProcessingStatus.SUCCEEDED, now)
        self.register_event(
            ProcessingJobSucceeded(
                job_id=self.id,
                asset_id=self.asset_id,
                namespace=self.scope.namespace,
                operation=self.operation,
                occurred_on=now,
            )
        )

        return True

    def fail(self, *, failure: ProcessingFailure, now: datetime) -> bool:
        if self.status == ProcessingStatus.FAILED:
            return False

        self._require_status(ProcessingStatus.RUNNING)

        self.failure = failure
        self._finish(ProcessingStatus.FAILED, now)
        self.register_event(
            ProcessingJobFailed(
                job_id=self.id,
                asset_id=self.asset_id,
                namespace=self.scope.namespace,
                operation=self.operation,
                failure_code=failure.code,
                occurred_on=now,
            )
        )

        return True

    def request_cancellation(self, *, now: datetime) -> bool:
        if self.status.is_terminal:
            return False

        if self.status == ProcessingStatus.CANCELLING:
            return False

        self.cancellation_requested_at = now

        if self.status == ProcessingStatus.PENDING:
            self._finish(ProcessingStatus.CANCELLED, now)
            self.register_event(
                ProcessingJobCancelled(
                    job_id=self.id,
                    asset_id=self.asset_id,
                    namespace=self.scope.namespace,
                    operation=self.operation,
                    occurred_on=now,
                )
            )
        else:
            self._require_status(ProcessingStatus.RUNNING)

            self.status = ProcessingStatus.CANCELLING
            self.updated_at = now
            self.register_event(ProcessingJobCancellationRequested(job_id=self.id, occurred_on=now))

        return True

    def confirm_cancellation(self, *, now: datetime) -> bool:
        if self.status == ProcessingStatus.CANCELLED:
            return False

        self._require_status(ProcessingStatus.CANCELLING)
        self._finish(ProcessingStatus.CANCELLED, now)
        self.register_event(
            ProcessingJobCancelled(
                job_id=self.id,
                asset_id=self.asset_id,
                namespace=self.scope.namespace,
                operation=self.operation,
                occurred_on=now,
            )
        )

        return True

    def _finish(self, status: ProcessingStatus, now: datetime) -> None:
        self.status = status
        self.finished_at = now
        self.updated_at = now

    def _require_status(self, expected: ProcessingStatus) -> None:
        if self.status != expected:
            raise InvalidProcessingStateError(f"Expected {expected}, got {self.status}")
