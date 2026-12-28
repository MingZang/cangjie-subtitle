# -*- coding: utf-8 -*-
"""仓颉字幕 · 路径与运行时环境"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(os.environ.get("CJ_ROOT") or Path(__file__).resolve().parents[1]).resolve()
DATA_DIR = Path(os.environ.get("CJ_DATA") or (ROOT / ".data")).resolve()
MODELS_DIR = ROOT / "models"
OUTPUT_DIR = Path(os.environ.get("CJ_OUTPUT") or (ROOT / "output")).resolve()
RUNTIME_DIR = ROOT / "runtime"
BIN_DIR = RUNTIME_DIR / "bin"
FFMPEG = BIN_DIR / "ffmpeg.exe"
FFPROBE = BIN_DIR / "ffprobe.exe"
PROJECTS_DIR = DATA_DIR / "projects"
WORK_DIR = DATA_DIR / "work"
LOGS_DIR = DATA_DIR / "logs"
PREVIEWS_DIR = DATA_DIR / "previews"

ASR_MODELS = {
    "faster-whisper-large-v3-turbo": {
        "dir": "asr/faster-whisper-large-v3-turbo",
        "label": "Whisper Large v3 Turbo",
        "word_timestamps": True,
    },
    "faster-whisper-large-v3": {
        "dir": "asr/faster-whisper-large-v3",
        "label": "Whisper Large v3",
        "word_timestamps": True,
    },
    "kotoba-whisper-v2.0-faster": {
        "dir": "asr/kotoba-whisper-v2.0-faster",
        "label": "Kotoba Whisper v2.0",
        "word_timestamps": False,
    },
}

MT_MODELS = {
    "Hy-MT3-7B-Q4_K_M": {
        "file": "translation/Hy-MT3-7B-GGUF/Hy-MT3-7B-Q4_K_M.gguf",
        "label": "混元 Hy-MT3 7B · Q4_K_M",
    },
    "Hy-MT3-7B-Q8_0": {
        "file": "translation/Hy-MT3-7B-GGUF/Hy-MT3-7B-Q8_0.gguf",
        "label": "混元 Hy-MT3 7B · Q8_0",
    },
    "Hy-MT3-1.8B-Q8_0": {
        "file": "translation/Hy-MT3-1.8B-GGUF/Hy-MT3-1.8B-Q8_0.gguf",
        "label": "混元 Hy-MT3 1.8B · Q8_0",
    },
}


def ensure_dirs() -> None:
    for d in (DATA_DIR, PROJECTS_DIR, WORK_DIR, LOGS_DIR, PREVIEWS_DIR, OUTPUT_DIR):
        d.mkdir(parents=True, exist_ok=True)


def setup_runtime_dlls() -> None:
    """将项目内的 CUDA / ffmpeg 目录加入 DLL 搜索路径（ctranslate2 用 CUDA 12 库，llama.cpp 用 CUDA 13 库）。"""
    if os.name != "nt":
        return
    dirs = [BIN_DIR, RUNTIME_DIR / "cuda12", RUNTIME_DIR / "cuda13"]
    extra = os.pathsep.join(str(d) for d in dirs if d.exists())
    if extra:
        os.environ["PATH"] = extra + os.pathsep + os.environ.get("PATH", "")
    for d in dirs:
        if d.exists():
            try:
                os.add_dll_directory(str(d))
            except Exception:
                pass
    # 让 huggingface_hub 永远不使用网络（模型全部本地）
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")


def work_dir(project_id: str) -> Path:
    p = WORK_DIR / project_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def project_file(project_id: str) -> Path:
    return PROJECTS_DIR / f"{project_id}.json"
