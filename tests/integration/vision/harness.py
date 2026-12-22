"""Real storage transactions and public application commands for Vision tests."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID, uuid4

from ddf.infra.outbox.sqlalchemy import SqlAlchemyOutboxStore
from ddf.infra.s3 import S3Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.images.dtos import PreparedImage
from src.application.inference import InferenceCall, InferenceResultRef
from src.application.inference.scopes import InferenceScope
from src.application.vision.commands import VISION_INFERENCE_STEP, analyze_image
from src.application.vision.config import VisionConfig
from src.application.vision.dtos import VisionSpec
from src.application.vision.operations import prepare_vision
from src.application.vision.publication import PublicationTransaction
from src.domain.assets import BlobRef
from src.domain.processing import ProcessingJob, ProcessingStatus
from src.infra.database.repositories import (
    SqlAlchemyAssetRepository,
    SqlAlchemyInferenceCallRepository,
    SqlAlchemyProcessingJobRepository,
)
from src.infra.outbox import OUTBOX_CHANNEL
from src.infra.providers.aitunnel import AiTunnelImageAnalyzer
from src.infra.providers.aitunnel.vision.consts import SUPPORTED_MODELS
from src.infra.temporal.dependencies.inference import log_inference_usage, make_inference_scope
from tests.support.clients.simulator import SimulatorAdmin
from tests.support.factories.assets import build_file_meta, build_ready_asset
from tests.support.factories.processing import make_processing_job
from tests.support.vision import build_vision_png

CUSTOM_PROMPT = "Опиши состояние панели «Очередь✓»."


class FixturePreparer:
    async def prepare(self, content: bytes, /, *, max_side: int) -> PreparedImage:
        # This fixture is smaller than every supported Vision profile.
        assert max_side >= 96
        return PreparedImage(content=content, mime_type="image/png", width=96, height=64)


@dataclass(frozen=True)
class VisionHarness:
    database: async_sessionmaker[AsyncSession]
    storage: S3Client
    analyzer: AiTunnelImageAnalyzer
    admin: SimulatorAdmin
    config: VisionConfig

    async def create_job(self) -> tuple[ProcessingJob, BlobRef]:
        data = build_vision_png()
        key = f"vision-sources/{uuid4()}.png"
        await self.storage.upload(data, key, "image/png")
        object_meta = await self.storage.get_metadata(key)
        blob = BlobRef(storage_id="primary", key=key, version_id=object_meta.version_id)
        asset = build_ready_asset(
            meta=build_file_meta(filename="source.png", content_type="image/png", size_bytes=len(data)),
            blob=blob,
        )
        spec = VisionSpec(prompt=CUSTOM_PROMPT)
        execution = prepare_vision(asset, spec, config=self.config, supported_models={"aitunnel": SUPPORTED_MODELS})
        job = make_processing_job(
            asset=asset,
            operation="vision",
            status=ProcessingStatus.RUNNING,
            fingerprint=str(uuid4()),
            spec=spec.model_dump(mode="json"),
            execution=execution,
        )
        async with self.database() as session:
            await SqlAlchemyAssetRepository(session).create(asset)
            await SqlAlchemyProcessingJobRepository(session).create(job)
            await session.commit()
        return job, blob

    async def analyze(
        self,
        job: ProcessingJob,
        blob: BlobRef,
        *,
        scope: InferenceScope | None = None,
    ) -> InferenceResultRef:
        return await analyze_image(
            job,
            source_key=blob.key,
            source_version_id=blob.version_id,
            analyzer=self.analyzer,
            preparer=FixturePreparer(),
            storage=self.storage,
            max_source_bytes=1024**2,
            scope=scope or make_inference_scope(self.database, publish_usage=log_inference_usage),
        )

    async def read_call(self, job_id: UUID) -> InferenceCall:
        async with self.database() as session:
            call = await SqlAlchemyInferenceCallRepository(session).find(
                job_id=job_id,
                step=VISION_INFERENCE_STEP,
                attempt=1,
            )
        assert call is not None
        return call

    @asynccontextmanager
    async def publication(self) -> AsyncIterator[PublicationTransaction]:
        async with self.database() as session:
            yield PublicationTransaction(
                asset_repository=SqlAlchemyAssetRepository(session),
                job_repository=SqlAlchemyProcessingJobRepository(session),
                outbox=SqlAlchemyOutboxStore(session, notify_channel=OUTBOX_CHANNEL),
                uow=session,
            )
