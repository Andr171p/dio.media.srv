from src.application.frame_extraction.dtos import ExtractFramesSpec
from src.application.frame_extraction.operations import FRAME_EXTRACTION_OPERATION, prepare_extract_frames
from src.application.processing import operations


def setup_frame_extraction_operation() -> None:
    operations.register_operation(FRAME_EXTRACTION_OPERATION, ExtractFramesSpec)(prepare_extract_frames)


__all__ = ["FRAME_EXTRACTION_OPERATION", "setup_frame_extraction_operation"]
