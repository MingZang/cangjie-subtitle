# -*- coding: utf-8 -*-
"""独立进程的大模型复听器。

faster-whisper/CTranslate2 在 Windows + 较新 NVIDIA 架构上，于同一进程内卸载主模型
再加载 large-v3 时可能触发 cuDNN/CUDA 原生 fail-fast（0xC0000409）。本进程只加载一份
large-v3 做复听，完成后直接写出结果并用 os._exit 退出，由操作系统回收 CUDA 上下文。
"""
from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path


def main() -> int:
    if len(sys.argv) < 2:
        print("missing job directory", file=sys.stderr)
        return 2
    job_dir = Path(sys.argv[1])
    job = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from core.paths import setup_runtime_dlls, MODELS_DIR, ASR_MODELS
    setup_runtime_dlls()
    from core import asr
    from faster_whisper import WhisperModel

    segments = json.loads((job_dir / job["segments"]).read_text(encoding="utf-8"))
    profile = json.loads((job_dir / job["profile"]).read_text(encoding="utf-8"))
    total_dur = float(job.get("total_dur") or 0)
    speech_intervals = [tuple(x) for x in (job.get("speech_intervals") or [])]
    verifier_id = "faster-whisper-large-v3"
    print("[asr-verifier] loading large-v3 in isolated process", flush=True)
    audio = asr.load_audio_16k(str(job["wav_path"]))
    vmodel = WhisperModel(str(MODELS_DIR / ASR_MODELS[verifier_id]["dir"]), device="cuda",
                          compute_type="float16", cpu_threads=4, num_workers=1)
    n_rec = sum(1 for s in segments if s.get("recovered") and not s.get("verified"))
    n_sus = sum(1 for s in segments if asr._segment_needs_repair(s, profile))
    print(f"[asr-verifier] suspicious={n_sus} recovered={n_rec} speech_regions={len(speech_intervals)}", flush=True)
    if n_sus:
        asr._verify_suspicious_primary_with_large_v3(segments, audio, total_dur, vmodel, speech_intervals, profile)
    if profile.get("verify_recovered", True):
        asr._verify_recovered_with_large_v3(segments, audio, total_dur, vmodel, {"word_timestamps": True})
    if profile.get("recover_missed", True) and speech_intervals:
        asr._recover_missed_speech_with_large_v3(segments, audio, total_dur, vmodel, speech_intervals)
    out = job_dir / job.get("output", "result.json")
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps({"segments": segments}, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, out)
    print("[asr-verifier] done", flush=True)
    return 0


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    except Exception:
        traceback.print_exc()
        code = 1
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(code)
