from uuid import UUID

from .dtos import FrameImageFormat


def extraction_manifest_key(job_id: UUID) -> str:
    return f"processing/{job_id}/extraction/manifest.json"


def frame_artifact_type(requested_ms: int) -> str:
    return f"frame:{requested_ms}"


def frame_filename(requested_ms: int, image_format: FrameImageFormat) -> str:
    extension = "jpg" if image_format == "jpeg" else "png"
    return f"frame-{requested_ms}.{extension}"


def frame_content_type(image_format: FrameImageFormat) -> str:
    return "image/jpeg" if image_format == "jpeg" else "image/png"


def frame_result_key(job_id: UUID, filename: str) -> str:
    return f"processing/{job_id}/result/{filename}"
