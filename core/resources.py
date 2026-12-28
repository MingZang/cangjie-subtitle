# -*- coding: utf-8 -*-
"""运行资源预算：并行前同时检查 GPU 显存与系统可用内存（含安全余量），预计不足时自动降档。"""
from __future__ import annotations

import ctypes
import math
import subprocess
from pathlib import Path
from typing import Optional


def query_gpu_memory() -> Optional[dict]:
    """返回第一块 NVIDIA GPU 的显存信息（GiB）；无法查询返回 None。"""
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        cp = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=4, creationflags=flags,
        )
        if cp.returncode != 0:
            return None
        for line in (cp.stdout or "").splitlines():
            parts = [x.strip() for x in line.split(",")]
            if len(parts) >= 4:
                try:
                    total, used, free = float(parts[1]), float(parts[2]), float(parts[3])
                except Exception:
                    continue
                return {"name": parts[0], "total_gb": total / 1024.0, "used_gb": used / 1024.0, "free_gb": free / 1024.0}
    except Exception:
        return None
    return None


def query_available_ram_gb() -> Optional[float]:
    try:
        import psutil  # type: ignore
        return float(psutil.virtual_memory().available) / (1024.0 ** 3)
    except Exception:
        pass
    try:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        st = MEMORYSTATUSEX(); st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return float(st.ullAvailPhys) / (1024.0 ** 3)
    except Exception:
        pass
    return None


def _safety_vram(base_gb: float) -> float:
    """显存安全余量：为 CUDA 上下文、缓存碎片和显存波动预留空间。"""
    return max(0.75, max(0.0, float(base_gb)) * 0.12)


def _safety_ram(base_gb: float) -> float:
    """内存安全余量：为 Python/系统/临时缓冲预留空间。"""
    return max(0.60, max(0.0, float(base_gb)) * 0.18)


def _stage_ram_base(stage: str, workers: int, model_gb: float) -> float:
    """按阶段估算进程常驻基础内存 + 每个并行实例的额外内存（GiB）。"""
    if stage == "asr":
        return 1.4 + 0.55 * workers + model_gb * 0.25
    if stage == "optimize":
        return 1.4 + 1.1 * workers + model_gb * 0.20
    if stage == "review":
        return 1.4 + 0.9 * workers + model_gb * 0.20
    return 1.4 + 0.9 * workers + model_gb * 0.20


def choose_parallel_workers(stage: str, model_path: str | Path, requested: int, base_loaded: int = 0,
                            gpu_free_gb: Optional[float] = None, ram_available_gb: Optional[float] = None) -> tuple[int, dict]:
    """根据当前可用显存/内存选择可安全并行的 worker 数（逐级降档直到 1=串行）。
    stage: optimize（Hy-MT3-7B 等，额外实例不含已加载主实例）或 review（Qwen3-8B n_ctx=2048，全部实例新建）。
    估算包含权重 + KV/计算缓冲 + 安全余量，且同时约束显存与内存；无法检测 GPU 或内存时保守回退串行。
    该阈值与 app/preflight.js 保持一致，避免预检已通过但运行阶段仍按过度乐观的并行数启动。"""
    try:
        requested = max(1, min(4, int(requested or 1)))
    except Exception:
        requested = 1
    gpu = query_gpu_memory() if gpu_free_gb is None else {"name": "provided", "free_gb": float(gpu_free_gb)}
    ram = query_available_ram_gb() if ram_available_gb is None else float(ram_available_gb)
    try:
        mp = Path(model_path)
        if mp.is_dir():
            model_bytes = sum(f.stat().st_size for f in mp.rglob("*") if f.is_file())
        else:
            model_bytes = mp.stat().st_size
        model_gb = model_bytes / (1024.0 ** 3)
    except Exception:
        model_gb = 0.0
    if stage == "asr":
        # Kotoba/Turbo/Large v3 faster-whisper CTranslate2：权重 + CUDA 上下文/激活/工作区约 1.0GB
        per_vram = model_gb + 1.0
        per_ram = 0.55
    elif stage == "optimize":
        # 7B Q4_K_M, n_ctx=4096：实测单实例约 6.3GiB（权重4.79 + KV/计算缓冲）
        per_vram = model_gb + 1.55
        per_ram = 1.1
    elif stage == "review":
        # 8B Q4_K_M, n_ctx=2048：约 5.8GiB/实例
        per_vram = model_gb + 1.10
        per_ram = 0.9
    else:
        per_vram = model_gb + 1.2
        per_ram = 0.9
    ram_ok = ram is not None and float(ram) > 0
    report = {"stage": stage, "requested": requested, "allowed": 1, "reason": "", "gpu": gpu,
              "ram_available_gb": round(float(ram), 2) if ram_ok else None,
              "ram_policy": "按当前可用内存预留峰值与安全余量",
              "model_gb": round(model_gb, 2), "per_vram_gb_est": round(per_vram, 2),
              "per_ram_gb_est": round(per_ram, 2), "base_loaded": int(base_loaded),
              "need_vram_gb": 0.0, "need_ram_gb": 0.0}
    if requested <= 1:
        report["reason"] = "未开启并行"
        return 1, report
    if not gpu or gpu.get("free_gb") is None:
        report["reason"] = "无法检测 GPU 显存，保守使用串行"
        return 1, report
    if not ram_ok:
        report["reason"] = "无法检测可用内存，保守使用串行"
        return 1, report
    free_gpu = max(0.0, float(gpu["free_gb"]))
    free_ram = max(0.0, float(ram))
    first_reason = ""
    base_loaded = max(0, int(base_loaded))
    for w in range(requested, 0, -1):
        total_workers = max(1, w)
        new_instances = max(0, w - base_loaded)
        # 目标总占用（含主实例）与安全余量；运行期 optimize 查询的是主实例加载后的空闲显存，
        # 因此只要求“新增实例 + 安全余量”不超过剩余空间；其数学投影与预检的 total+safety <= freeBefore 对齐。
        total_vram_base = total_workers * per_vram
        safety_v = _safety_vram(total_vram_base)
        # base_loaded=0：当前可用显存尚未加载任何实例，需要检查“全部实例 + 安全余量”；
        # base_loaded>0（如 optimize）：当前可用显存已扣除主实例，只检查“新增实例 + 安全余量”。
        need_gpu = (new_instances * per_vram + safety_v) if base_loaded > 0 else (total_vram_base + safety_v)
        base_ram = _stage_ram_base(stage, total_workers, model_gb)
        safety_r = _safety_ram(base_ram)
        # base_loaded=0 时尚无模型实例常驻，检查完整基础内存 + 并行实例 + 安全余量；
        # base_loaded>0 时主实例基础内存已驻留，运行时只额外检查新增实例和安全余量。
        need_ram = (per_ram * new_instances + safety_r) if base_loaded > 0 else (base_ram + safety_r)
        report.update({"candidate_workers": w, "new_instances": new_instances,
                       "need_vram_gb": round(need_gpu, 2), "need_ram_gb": round(need_ram, 2),
                       "total_vram_base_gb": round(total_vram_base, 2),
                       "safety_vram_gb": round(safety_v, 2), "ram_base_gb": round(base_ram, 2),
                       "safety_ram_gb": round(safety_r, 2)})
        fits_gpu = need_gpu <= free_gpu + 1e-9
        fits_ram = need_ram <= free_ram + 1e-9
        if fits_gpu and fits_ram:
            report["allowed"] = w
            if w == requested:
                report["reason"] = "资源充足"
            else:
                report["reason"] = (first_reason + f"；已自动降到当前配置可执行的最高并行×{w}") if first_reason else f"资源不足，已自动降到当前配置可执行的最高并行×{w}"
            return w, report
        if w == requested:
            parts = []
            if not fits_gpu:
                parts.append(f"显存不足：目标并行×{requested} 预计需要约 {need_gpu:.1f}GB（含安全余量），当前可用 {free_gpu:.1f}GB")
            if not fits_ram:
                parts.append(f"内存不足：目标并行×{requested} 预计需要约 {need_ram:.1f}GB（含安全余量），当前可用 {free_ram:.1f}GB")
            first_reason = "；".join(parts)
            report["reason"] = first_reason
    report["allowed"] = 1
    report["reason"] = (first_reason + "；已自动回退串行×1") if first_reason else "资源不足，已自动回退串行×1"
    return 1, report
