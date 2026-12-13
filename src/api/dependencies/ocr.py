from functools import partial

from src.application.ocr import OcrSpec, prepare_ocr
from src.application.ocr.config import OcrConfig
from src.application.ocr.operations import OCR_OPERATION
from src.application.processing import operations


def setup_ocr_operation() -> None:
    prepare = partial(prepare_ocr, config=OcrConfig())  # type: ignore[call-arg]
    operations.register_operation(OCR_OPERATION, OcrSpec)(prepare)


__all__ = ["OCR_OPERATION", "setup_ocr_operation"]
