"""Time-budgeted Kaggle T4 x2 batch failsafe runner for Mount Hua.

Policy:
- Colab stays the PRIMARY worker for both audio and scene-based images.
- Kaggle is a FAILSAFE batch consumer: once Kaggle allocates a GPU session,
  it drains as many eligible pending chapters (audio + scene-based images)
  as fit safely inside the session time budget, committing each verified
  chapter immediately to Drive so nothing is lost on session timeout.
- Uses the shared durable ledger to prevent duplicating chapters already
  running/complete on Colab or already verified in Drive.
- Fixes the Run 388489347 IP-Adapter error (`ip-adapter_sdxl.safetensors`
  missing under snapshot root) by resolving/downloading the exact weight
  file inside `subfolder='sdxl_models'` via `huggingface_hub`.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Callable, Iterable


DEFAULT_SESSION_BUDGET_SECONDS = 9 * 60 * 60       # 9h max soft budget (Kaggle T4 cap ~9-12h)
DEFAULT_SAFETY_MARGIN_SECONDS = 25 * 60            # Stop claiming new chapters 25m before cap
DEFAULT_ESTIMATED_CHAPTER_SECONDS = 12 * 60        # Conservative per-chapter estimate (audio + images)


@dataclass(frozen=True)
class BudgetConfig:
    session_budget_seconds: float = DEFAULT_SESSION_BUDGET_SECONDS
    safety_margin_seconds: float = DEFAULT_SAFETY_MARGIN_SECONDS
    estimated_chapter_seconds: float = DEFAULT_ESTIMATED_CHAPTER_SECONDS

    def remaining(self, elapsed_seconds: float) -> float:
        return self.session_budget_seconds - elapsed_seconds

    def can_start_next(self, elapsed_seconds: float) -> bool:
        return self.remaining(elapsed_seconds) >= (
            self.safety_margin_seconds + self.estimated_chapter_seconds
        )


def resolve_ip_adapter_weights(repo_id: str, subfolder: str = "sdxl_models", weight_name: str = "ip-adapter_sdxl.safetensors", cache_dir: str | None = None) -> tuple[str, str]:
    """Ensure the exact IP-Adapter weight exists locally before `load_ip_adapter`.

    Fixes Kaggle Run 388489347:
    `OSError: Error no file named ip-adapter_sdxl.safetensors found in directory .../snapshots/...`
    by explicitly downloading `<subfolder>/<weight_name>` into `cache_dir` and returning
    `(local_dir, weight_name)`.
    """
    from huggingface_hub import hf_hub_download

    filename = f"{subfolder.strip('/')}/{weight_name}" if subfolder else weight_name
    downloaded = hf_hub_download(
        repo_id=repo_id,
        filename=filename,
        cache_dir=cache_dir,
        local_files_only=False,
    )
    folder = os.path.dirname(downloaded)
    return folder, os.path.basename(downloaded)


def load_sdxl_ip_adapter_safe(pipe, repo_id: str = "h94/IP-Adapter", subfolder: str = "sdxl_models", weight_name: str = "ip-adapter_sdxl.safetensors", image_encoder_folder: str = "sdxl_models/image_encoder", cache_dir: str | None = None):
    """Safely download and load SDXL IP-Adapter weights without snapshot-path OSError."""
    folder, resolved_weight = resolve_ip_adapter_weights(
        repo_id=repo_id,
        subfolder=subfolder,
        weight_name=weight_name,
        cache_dir=cache_dir,
    )
    # Pass the resolved directory containing the exact safetensors file so diffusers finds it directly.
    kwargs = {
        "subfolder": "",
        "weight_name": resolved_weight,
    }
    if image_encoder_folder:
        from huggingface_hub import snapshot_download
        encoder_dir = snapshot_download(
            repo_id=repo_id,
            allow_patterns=[f"{image_encoder_folder.strip('/')}/*"],
            cache_dir=cache_dir,
        )
        kwargs["image_encoder_folder"] = os.path.join(encoder_dir, image_encoder_folder.strip("/"))
    return pipe.load_ip_adapter(folder, **kwargs)


def run_failsafe_batch(
    *,
    claim_next_audio: Callable[[], dict | None],
    process_audio_and_archive: Callable[[dict], dict],
    claim_next_art: Callable[[], dict | None],
    process_art_and_archive: Callable[[dict], dict],
    clock: Callable[[], float] = time.monotonic,
    budget: BudgetConfig | None = None,
    max_chapters: int | None = None,
    on_event: Callable[[str, dict], None] | None = None,
) -> dict:
    """Drain as many queued chapters (audio + scene-based art) as fit in the Kaggle session budget.

    Each completed audio or art unit is expected to be verified and persisted to Drive
    inside `process_audio_and_archive` / `process_art_and_archive` before the next item
    is claimed. Returns a structured summary report.
    """
    cfg = budget or BudgetConfig()
    started = clock()
    completed_audio: list[int] = []
    completed_art: list[int] = []
    failed: list[dict] = []
    stop_reason = "queue_empty"

    def emit(event: str, payload: dict):
        if on_event is not None:
            on_event(event, payload)

    processed_units = 0
    while True:
        elapsed = max(0.0, clock() - started)
        if not cfg.can_start_next(elapsed):
            stop_reason = "budget_safety_margin"
            emit("stop", {"reason": stop_reason, "elapsed": elapsed, "remaining": cfg.remaining(elapsed)})
            break
        if max_chapters is not None and processed_units >= max_chapters:
            stop_reason = "max_chapters_reached"
            emit("stop", {"reason": stop_reason, "processed_units": processed_units})
            break

        # Priority 1: Drain queued audio (which also unlocks scene-based art for that chapter).
        audio_job = claim_next_audio()
        if audio_job is not None:
            ch = int(audio_job["chapter"])
            emit("audio_start", {"chapter": ch, "elapsed": elapsed})
            try:
                result = process_audio_and_archive(audio_job)
                completed_audio.append(ch)
                processed_units += 1
                emit("audio_done", {"chapter": ch, "result": result})
            except Exception as exc:
                failed.append({"kind": "audio", "chapter": ch, "error": type(exc).__name__})
                emit("audio_failed", {"chapter": ch, "error": type(exc).__name__})
                # Continue to other eligible jobs instead of wasting the allocated GPU session.
            continue

        # Priority 2: Drain queued scene-based artwork for already-verified audio editions.
        art_job = claim_next_art()
        if art_job is not None:
            ch = int(art_job["chapter"])
            emit("art_start", {"chapter": ch, "elapsed": elapsed})
            try:
                result = process_art_and_archive(art_job)
                completed_art.append(ch)
                processed_units += 1
                emit("art_done", {"chapter": ch, "result": result})
            except Exception as exc:
                failed.append({"kind": "art", "chapter": ch, "error": type(exc).__name__})
                emit("art_failed", {"chapter": ch, "error": type(exc).__name__})
            continue

        # Neither audio nor art jobs remain eligible right now.
        stop_reason = "queue_empty"
        emit("stop", {"reason": stop_reason, "elapsed": max(0.0, clock() - started)})
        break

    return {
        "stop_reason": stop_reason,
        "elapsed_seconds": max(0.0, clock() - started),
        "completed_audio": completed_audio,
        "completed_art": completed_art,
        "failed": failed,
    }
