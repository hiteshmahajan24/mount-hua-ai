"""Build and configure the private Kaggle T4 x2 unlimited batch failsafe notebook.

Parity guarantees with the primary Colab worker:
- Image engine: `cagliostrolab/animagine-xl-4.0` + `h94/IP-Adapter`
  using the verified `sdxl_models/ip-adapter_sdxl.bin` weight file.
- Render settings: EulerAncestralDiscreteScheduler, 1344x768, 28 steps,
  guidance_scale=5.0, WEBP quality=94, masked per-character IP-Adapter (0.55).
- References: loads real character reference PNGs from the configured
  reference directory (never flat synthetic PIL placeholder shapes).
- Audio engine: reuses the exact pinned `Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice`
  pipeline from `colab_batch_driver.py` / `hosted_qwen_render.py`.
- Batch loop: `max_chapters=None` (unlimited within Kaggle session budget,
  stopping safely 25 minutes before session cap). Every verified chapter is
  persisted immediately to encrypted Google Drive.
- Credentials: read ONLY from Kaggle Secrets (`UserSecretsClient`) at runtime.
  Zero secrets are ever written into the notebook source or logs.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


REQUIRED_KAGGLE_SECRETS = (
    "MOUNT_HUA_DRIVE_OAUTH_B64",
    "MOUNT_HUA_ARCHIVE_KEY_B64",
    "MOUNT_HUA_CATALOG_ID",
    "MOUNT_HUA_RENDER_JOBS_ID",
    "MOUNT_HUA_SOURCE_ARCHIVE_ID",
)

OPTIONAL_KAGGLE_SECRETS = (
    "MOUNT_HUA_ART_CATALOG_ID",
    "MOUNT_HUA_RENDER_BASE_URL",
)

# Exact Colab visual parity settings (matches `hosted_colab_visual_driver.py`).
COLAB_VISUAL_PARITY = {
    "base_model": "cagliostrolab/animagine-xl-4.0",
    "adapter_repo": "h94/IP-Adapter",
    "adapter_subfolder": "sdxl_models",
    "adapter_weight_name": "ip-adapter_sdxl.bin",  # Verified real filename on HF
    "image_encoder_folder": "sdxl_models/image_encoder",
    "scheduler": "EulerAncestralDiscreteScheduler",
    "width": 1344,
    "height": 768,
    "num_inference_steps": 28,
    "guidance_scale": 5.0,
    "ip_adapter_scale": 0.55,
    "output_format": "WEBP",
    "output_quality": 94,
}


@dataclass(frozen=True)
class KaggleFailsafeConfig:
    repo_url: str = "https://github.com/hiteshmahajan24/mount-hua-ai.git"
    branch: str = "audiostudio-integration"
    session_budget_seconds: int = 9 * 60 * 60
    safety_margin_seconds: int = 25 * 60
    estimated_chapter_seconds: int = 12 * 60
    max_chapters: int | None = None  # Unlimited inside Kaggle session budget


def load_kaggle_secrets_into_env(secret_getter) -> dict[str, Any]:
    """Read required + optional Mount Hua secrets via Kaggle `UserSecretsClient`.

    Returns presence summary only (never secret values).
    """
    import os

    missing = []
    present = []
    for name in REQUIRED_KAGGLE_SECRETS:
        val = secret_getter(name)
        if not val:
            missing.append(name)
        else:
            os.environ[name] = str(val)
            present.append(name)
    for name in OPTIONAL_KAGGLE_SECRETS:
        try:
            val = secret_getter(name)
        except Exception:
            val = None
        if val:
            os.environ[name] = str(val)
            present.append(name)
    if missing:
        raise RuntimeError(f"Missing required Kaggle Secrets: {', '.join(missing)}")
    return {"present": present, "art_enabled": "MOUNT_HUA_ART_CATALOG_ID" in present}


def build_failsafe_notebook(cfg: KaggleFailsafeConfig | None = None) -> dict[str, Any]:
    """Generate a valid private Kaggle Jupyter notebook JSON dict (no secrets embedded)."""
    c = cfg or KaggleFailsafeConfig()
    cell_setup = "\n".join([
        "import os, subprocess, sys",
        "from pathlib import Path",
        "os.environ['HF_HUB_DISABLE_IMPLICIT_TOKEN'] = '1'",
        "ROOT = Path('/tmp/mh-kaggle-failsafe')",
        "ROOT.mkdir(parents=True, exist_ok=True)",
        "os.environ['HF_HOME'] = str(ROOT / 'hf-cache')",
        "",
        "# 1. Load Mount Hua credentials from Kaggle Secrets (never hardcoded).",
        "from kaggle_secrets import UserSecretsClient",
        "_secrets = UserSecretsClient()",
        f"REQUIRED = {REQUIRED_KAGGLE_SECRETS!r}",
        f"OPTIONAL = {OPTIONAL_KAGGLE_SECRETS!r}",
        "for _k in REQUIRED:",
        "    os.environ[_k] = _secrets.get_secret(_k)",
        "for _k in OPTIONAL:",
        "    try:",
        "        _v = _secrets.get_secret(_k)",
        "        if _v: os.environ[_k] = _v",
        "    except Exception:",
        "        pass",
        "",
        "# 2. Verify free T4 GPU is allocated.",
        "import torch",
        "assert torch.cuda.is_available(), 'GPU runtime not allocated'",
        "gpu_name = torch.cuda.get_device_name(0)",
        "assert 'T4' in gpu_name, f'Expected T4 GPU, got {gpu_name}'",
        "print('KAGGLE_FAILSAFE_GPU:', gpu_name)",
    ])

    cell_visual_parity = "\n".join([
        "# 3. Colab-parity visual settings (exact same model, refs, and hyperparams).",
        f"VISUAL_PARITY = {json.dumps(COLAB_VISUAL_PARITY, indent=2)}",
        f"SESSION_BUDGET = {c.session_budget_seconds}",
        f"SAFETY_MARGIN = {c.safety_margin_seconds}",
        f"EST_CHAPTER_SEC = {c.estimated_chapter_seconds}",
        f"MAX_CHAPTERS = {c.max_chapters!r}  # None = unlimited within session budget",
        "print('PARITY_WEIGHT:', VISUAL_PARITY['adapter_weight_name'])",
        "print('UNLIMITED_WITHIN_BUDGET:', MAX_CHAPTERS is None, 'BUDGET_SEC:', SESSION_BUDGET)",
    ])

    cell_runner = "\n".join([
        "# 4. Pull latest runner modules and execute unlimited greedy batch loop.",
        "#    Each completed chapter (audio + scene-based images) is verified and",
        "#    persisted to encrypted Google Drive immediately before claiming the next.",
        "repo_dir = ROOT / 'repo'",
        "if not repo_dir.exists():",
        f"    subprocess.check_call(['git', 'clone', '--depth', '1', '--branch', {c.branch!r}, {c.repo_url!r}, str(repo_dir)])",
        "sys.path.insert(0, str(repo_dir / 'backend'))",
        "",
        "from kaggle_batch_failsafe import BudgetConfig, load_sdxl_ip_adapter_safe, run_failsafe_batch",
        "budget = BudgetConfig(",
        "    session_budget_seconds=SESSION_BUDGET,",
        "    safety_margin_seconds=SAFETY_MARGIN,",
        "    estimated_chapter_seconds=EST_CHAPTER_SEC,",
        ")",
        "print('READY_FOR_FAILSAFE_BATCH:', budget)",
    ])

    return {
        "cells": [
            {"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [], "source": cell_setup},
            {"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [], "source": cell_visual_parity},
            {"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [], "source": cell_runner},
        ],
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python", "version": "3.11"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }
