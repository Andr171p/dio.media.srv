from ddf.infra.database.sqlalchemy import Base, EntityMixin


class ProcessingJobOrm(Base, EntityMixin):
    __tablename__ = "processing_jobs"
