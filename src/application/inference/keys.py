from uuid import UUID


def build_inference_result_key(job_id: UUID, call_id: UUID) -> str:
    """Детерминированный ключ результата inference."""
    return f"processing/{job_id}/inference/{call_id}/response.json"
