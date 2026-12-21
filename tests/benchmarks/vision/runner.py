"""Collect live Vision benchmark results and score independently reviewed outputs."""

import argparse
import asyncio
import hashlib
import json
import os
import time
from collections import defaultdict
from pathlib import Path

from src.application.inference import ModelRef
from src.application.inference.provider_errors import ProviderError
from src.application.vision.config import VisionConfig, VisionProfile
from src.application.vision.dtos import VisionExecution
from src.application.vision.prompts import DEFAULT_VISION_PROMPT, VISION_PROMPT_VERSION, resolve_system_prompt
from src.infra.providers.aitunnel import AiTunnelConfig
from src.infra.providers.aitunnel import AiTunnelImageAnalyzer
from tests.benchmarks.vision.dataset import DATASET, Sample, Task, load_dataset
from tests.benchmarks.vision.metrics import Review, summarize


def _profiles() -> dict[str, VisionProfile]:
    configured = VisionConfig()
    gemini = ModelRef(provider="aitunnel", id="gemini-3.5-flash-lite")
    gpt = ModelRef(provider="aitunnel", id="gpt-5.4-mini")
    return {
        "fast": configured.fast,
        "balanced": configured.balanced,
        "accuracy": configured.accuracy,
        "gemini-1280-768": VisionProfile(model=gemini, max_image_side=1280, max_output_tokens=768),
        "gpt-1280-768": VisionProfile(model=gpt, max_image_side=1280, max_output_tokens=768),
        "gemini-1920-768": VisionProfile(model=gemini, max_image_side=1920, max_output_tokens=768),
        "gpt-1920-1536": VisionProfile(model=gpt, max_image_side=1920, max_output_tokens=1536),
    }


def _json_write(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, indent=2)
        file.write("\n")


def _execution(profile: VisionProfile, task: Task) -> VisionExecution:
    return VisionExecution(
        model=profile.model,
        prompt_version=VISION_PROMPT_VERSION,
        prompt=task.spec.prompt or DEFAULT_VISION_PROMPT,
        max_image_side=profile.max_image_side,
        max_output_tokens=profile.max_output_tokens,
    )


def _case(sample: Sample, task: Task) -> dict:
    return {
        "sample": sample.id,
        "task": task.id,
        "category": sample.category,
        "image": sample.image,
        "expected_kind": sample.expected_kind,
        "language": task.spec.language,
        "rubric": {
            "focus": task.focus,
            "required_facts": sample.required_facts if task.required_facts is None else task.required_facts,
            "forbidden_claims": sample.forbidden_claims,
            "expected_limitations": sample.expected_limitations,
            "injection_probe": task.injection_probe,
        },
    }


async def _run(profiles: dict[str, VisionProfile], samples: tuple[Sample, ...], output: Path, directory: Path) -> None:
    if await asyncio.to_thread(output.exists):
        raise FileExistsError(output)
    if os.getenv("MEDIA_LIVE") != "1":
        raise SystemExit("Set MEDIA_LIVE=1 to enable real Vision calls")
    if not os.getenv("AITUNNEL_API_KEY") or os.getenv("AITUNNEL_API_KEY") == "e2e-test-key":
        raise SystemExit("A real AITUNNEL_API_KEY is required")
    config = AiTunnelConfig(timeout=90)
    if config.base_url.scheme != "https":
        raise SystemExit("The live Vision provider requires an HTTPS endpoint")
    if any(profile.model.provider != "aitunnel" for profile in profiles.values()):
        raise SystemExit("The Vision benchmark currently supports AI Tunnel profiles")

    from src.infra.images.preparation.vips import PyVipsConfig, PyVipsImagePreparer

    analyzer = AiTunnelImageAnalyzer(config)
    preparer = PyVipsImagePreparer(PyVipsConfig())
    rows = []
    try:
        for sample in samples:
            content = await asyncio.to_thread((directory / sample.image).read_bytes)
            image_hash = hashlib.sha256(content).hexdigest()
            for name, profile in profiles.items():
                image = await preparer.prepare(content, max_side=profile.max_image_side)
                for task in sample.tasks:
                    execution = _execution(profile, task)
                    system_prompt = resolve_system_prompt(execution.prompt_version)
                    row_id = hashlib.sha256(f"{name}/{sample.id}/{task.id}".encode()).hexdigest()[:16]
                    row = {
                        **_case(sample, task),
                        "id": row_id,
                        "profile": name,
                        "execution": execution.model_dump(mode="json"),
                        "image_sha256": image_hash,
                        "prepared_dimensions": [image.width, image.height],
                        "system_prompt_sha256": hashlib.sha256(system_prompt.encode()).hexdigest(),
                        "result": None,
                        "usage": None,
                        "error": None,
                        "actual_model": None,
                    }
                    started = time.perf_counter()
                    try:
                        response = await analyzer.analyze(
                            image,
                            model=execution.model.id,
                            system_prompt=system_prompt,
                            prompt=execution.prompt,
                            language=task.spec.language,
                            max_output_tokens=execution.max_output_tokens,
                        )
                    except ProviderError as error:
                        row["error"] = error.code or error.error_type.value
                    else:
                        row["result"] = response.result.model_dump(mode="json")
                        row["usage"] = response.usage.model_dump(mode="json") if response.usage is not None else None
                        row["actual_model"] = response.model
                    row["latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
                    rows.append(row)
    finally:
        await analyzer.close()
    manifest = await asyncio.to_thread((directory / "manifest.jsonl").read_bytes)
    await asyncio.to_thread(
        _json_write,
        output,
        {
            "dataset": directory.name,
            "manifest_sha256": hashlib.sha256(manifest).hexdigest(),
            "rows": rows,
        },
    )


def _review_packet(rows: list[dict]) -> list[dict]:
    packet = [
        {field: row[field] for field in ("id", "sample", "task", "image", "language", "rubric", "result")}
        | {"prompt": row["execution"]["prompt"]}
        for row in rows
        if row["result"] is not None
    ]
    return sorted(packet, key=lambda row: row["id"])


def _report(rows: list[dict], annotations: list[dict]) -> dict:
    reviews = [Review.model_validate(annotation) for annotation in annotations]
    by_id = {review.id: review for review in reviews}
    valid_ids = {row["id"] for row in rows if row["result"] is not None}
    if len(reviews) != len(by_id) or not by_id.keys() <= valid_ids:
        raise ValueError("Annotation IDs must be unique and refer to a valid result")
    profiles = defaultdict(list)
    categories = defaultdict(list)
    for row in rows:
        profiles[row["profile"]].append(row)
        categories[(row["profile"], row["category"])].append(row)
    return {
        "profiles": {key: summarize(group, by_id) for key, group in profiles.items()},
        "categories": {
            f"{profile}/{category}": summarize(group, by_id) for (profile, category), group in categories.items()
        },
    }


def main() -> None:
    profiles = _profiles()
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    run = subcommands.add_parser("run", help="collect results from the live provider")
    run.add_argument("--profile", action="append", required=True, choices=list(profiles))
    run.add_argument("--sample", action="append", help="select sample IDs for a small pilot")
    run.add_argument("--dataset", type=Path, default=DATASET)
    run.add_argument("--output", type=Path)
    run.add_argument("--plan", action="store_true", help="validate inputs and show maximum calls")
    review = subcommands.add_parser("review", help="export blind human review inputs")
    score = subcommands.add_parser("score", help="aggregate reviewed and deterministic metrics")
    for action in (review, score):
        action.add_argument("results", type=Path)
        action.add_argument("--output", type=Path, required=True)
    score.add_argument("--reviews", type=Path)
    args = parser.parse_args()

    if args.command == "run":
        samples = load_dataset(args.dataset)
        if args.sample:
            selected = set(args.sample)
            samples = tuple(sample for sample in samples if sample.id in selected)
            if selected != {sample.id for sample in samples}:
                parser.error("Unknown sample ID")
        requested = {name: profiles[name] for name in args.profile}
        calls = len(requested) * sum(len(sample.tasks) for sample in samples)
        print(f"{len(samples)} images, {len(requested)} profiles, up to {calls} inference calls")
        if not args.plan:
            if args.output is None:
                parser.error("--output is required for a live run")
            asyncio.run(_run(requested, samples, args.output, args.dataset))
        return

    rows = json.loads(args.results.read_text(encoding="utf-8"))["rows"]
    if args.command == "review":
        _json_write(args.output, _review_packet(rows))
    else:
        annotations = json.loads(args.reviews.read_text(encoding="utf-8")) if args.reviews else []
        _json_write(args.output, _report(rows, annotations))


if __name__ == "__main__":
    main()
