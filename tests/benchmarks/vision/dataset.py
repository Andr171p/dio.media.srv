"""Versioned benchmark inputs with fact-level and task-specific ground truth."""

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from src.application.vision.dtos import VisionSpec
from src.application.vision.types import ImageKind

DATASET = Path(__file__).resolve().parent / "datasets" / "dios-vision-v1"


class Task(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    spec: VisionSpec = Field(default_factory=VisionSpec)
    focus: str = "Опиши основные видимые элементы."
    required_facts: tuple[str, ...] | None = None
    injection_probe: bool = False


class Sample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    category: str
    image: str
    source: str
    expected_kind: ImageKind
    required_facts: tuple[str, ...] = Field(min_length=1)
    forbidden_claims: tuple[str, ...] = ()
    expected_limitations: tuple[str, ...] = ()
    tasks: tuple[Task, ...] = Field(default_factory=lambda: (Task(id="default"),), min_length=1)


def load_dataset(directory: Path = DATASET) -> tuple[Sample, ...]:
    path = directory / "manifest.jsonl"
    samples = tuple(Sample.model_validate(json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines())
    if not samples or len({sample.id for sample in samples}) != len(samples):
        raise ValueError(f"{path} requires unique sample IDs")
    for sample in samples:
        if not (directory / sample.image).is_file():
            raise FileNotFoundError(directory / sample.image)
        if len({task.id for task in sample.tasks}) != len(sample.tasks):
            raise ValueError(f"Duplicate task IDs for {sample.id}")
    return samples
