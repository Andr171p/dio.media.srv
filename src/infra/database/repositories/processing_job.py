from ddf.infra.database.sqlalchemy import SqlAlchemyRepository

from src.domain.processing import ProcessingJob
from src.infra.database.models import ProcessingJobOrm


class SqlAlchemyProcessingJobRepository(SqlAlchemyRepository[ProcessingJob, ProcessingJobOrm]):
    model = ProcessingJobOrm
    data_mapper = ...
