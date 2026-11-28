from sqlalchemy import text
from sqlalchemy.orm import Mapped, mapped_column


class VersionedMixin:
    """Колонка версии агрегата для оптимистичной блокировки."""

    version: Mapped[int] = mapped_column(nullable=False, default=0, server_default=text("0"))
