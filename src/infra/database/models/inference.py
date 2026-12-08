from ddf.infra.database.sqlalchemy import Base, EntityMixin


class InferenceCallOrm(Base, EntityMixin):
    __tablename__ = "inference_calls"
