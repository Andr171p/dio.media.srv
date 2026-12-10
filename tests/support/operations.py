"""Test helpers for the processing operation registry."""

from src.application.processing import operations as processing_operations


def clear_operations() -> None:
    processing_operations._operations.clear()


__all__ = ["clear_operations"]
