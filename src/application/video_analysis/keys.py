"""Формирование канонических S3 keys."""

from uuid import UUID


def preparation_manifest_key(job_id: UUID) -> str:
    return f"processing/{job_id}/preparation/manifest.json"


def preparation_generation_prefix(job_id: UUID, generation_id: UUID) -> str:
    return f"processing/{job_id}/preparation/{generation_id}/"


def prepared_frame_key(job_id: UUID, generation_id: UUID, index: int) -> str:
    prefix = preparation_generation_prefix(job_id, generation_id)
    return f"{prefix}frames/{index:08d}.png"


def prepared_audio_key(job_id: UUID, generation_id: UUID) -> str:
    prefix = preparation_generation_prefix(job_id, generation_id)
    return f"{prefix}audio.wav"


def timeline_result_key(job_id: UUID) -> str:
    return f"processing/{job_id}/result/timeline.jsonl"


def transcript_result_key(job_id: UUID) -> str:
    return f"processing/{job_id}/result/transcript.json"
