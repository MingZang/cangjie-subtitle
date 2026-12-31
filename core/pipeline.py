# -*- coding: utf-8 -*-
"""仓颉字幕 · 自动流水线：抽音轨 → 日语 ASR → 中文翻译 → 字幕排版 → 预览/导出"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from . import asr, media, resources, subtitle, translate
from .paths import ASR_MODELS, MODELS_DIR, OUTPUT_DIR, WORK_DIR, ensure_dirs, project_file, setup_runtime_dlls, work_dir

# 只有影响识别/翻译结果的参数才触发缓存失效；排版参数（行数、字数、语速等）改变时
# 复用 ASR/MT 缓存，仅重新排版与导出，无需重新跑模型。
GENERATION_KEYS = [
    "asrModel", "mtModel", "translateStyle", "contextLines", "optimizeText",
]


class PipelineError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _video_signature(video_path: str) -> dict:
    try:
        st = os.stat(video_path)
        return {"size": st.st_size, "mtime": int(st.st_mtime)}
    except Exception:
        return {"size": 0, "mtime": 0}


def _make_signature(video_path: str, preset: dict) -> str:
    payload = {
        "video": _video_signature(video_path),
        "gen": {k: preset.get(k) for k in GENERATION_KEYS},
        "v": 6,
    }
    return hashlib.sha1(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _save_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def sanitize_export_font(value) -> str:
    """导出字幕字体（预设可选）：空=跟随字幕字体；只允许常见/内置字体名，防止任意控制字符。"""
    allowed = {"", "Microsoft YaHei", "SimHei", "SimSun", "Noto Sans SC", "Arial"}
    v = str(value or "").strip()
    return v if v in allowed else ""


def run_pipeline(job: dict, emit: Optional[Callable[[dict], None]] = None) -> dict:
    """执行一次生成任务。job 由 Electron 主进程写入临时 JSON 后传给 worker。
    emit 接收进度事件字典（stage / progress 0-100 / detail 等）。"""
    setup_runtime_dlls()
    ensure_dirs()
    t_start = time.time()

    project_id = str(job.get("projectId") or "").strip()
    if not re.match(r"^[A-Za-z0-9_-]{1,80}$", project_id):
        raise PipelineError("无效的项目 ID")
    video_path = str(job.get("videoPath") or "")
    if not os.path.isfile(video_path):
        raise PipelineError(f"找不到视频文件：{video_path}")
    preset = dict(job.get("preset") or {})
    preset.setdefault("asrModel", "kotoba-whisper-v2.0-faster")
    preset.setdefault("mtModel", "Hy-MT3-7B-Q4_K_M")
    preset.setdefault("translateStyle", "natural")
    preset.setdefault("contextLines", 6)
    preset.setdefault("optimizeText", True)
    preset.setdefault("maxChars", 16)
    preset.setdefault("maxLines", 1)
    preset.setdefault("maxCps", 14)
    preset.setdefault("minDuration", 0.4)
    preset.setdefault("leadSeconds", 0)
    preset.setdefault("exportFont", "")
    # 工作台「字幕行数」切换：单行时每条字幕只占一行，长文本拆成按时间先后展示的多条单行字幕
    line_mode_job = str(job.get("lineMode") or "").lower()
    if line_mode_job == "single":
        preset["maxLines"] = 1
    elif line_mode_job == "double":
        preset["maxLines"] = 2
    line_mode = "single" if int(preset.get("maxLines") or 2) == 1 else "double"
    mode = "manual" if job.get("mode") == "manual" else "auto"
    make_preview = bool(job.get("makePreview")) or mode == "manual"
    output_format = str(job.get("outputFormat") or "ass").lower()
    if output_format not in ("ass", "srt"):
        output_format = "ass"
    output_dir = Path(job.get("outputDir") or OUTPUT_DIR)
    video_name = str(job.get("videoName") or os.path.basename(video_path))
    task_id = job.get("taskId")
    preset_name = job.get("presetName") or preset.get("name") or "默认预设"
    fast_mode = bool(job.get("fastMode"))
    if fast_mode:
        # 快速模式：完全忽略用户预设，使用内置最快配置；只保留输出格式/项目路径等非预设设置
        preset = {
            "id": "fast", "name": "快速模式", "locked": True, "note": "内置极速方案",
            "asrModel": "faster-whisper-large-v3-turbo",
            "mtModel": "Hy-MT3-1.8B-Q8_0",
            "translateStyle": "natural", "contextLines": 2,
            "optimizeText": False, "parallelEnabled": True, "parallelWorkers": 4,
            "maxChars": 16, "maxLines": 1, "maxCps": 14, "minDuration": 0.4, "leadSeconds": 0,
            "font": "Noto Sans SC", "exportFont": "", "fontSize": 44,
            "textColor": "#FFFFFF", "outlineColor": "#1E2A26",
            "_fastMode": True,
        }
        preset_name = "快速模式"
        line_mode = "single"
        make_preview = False

    workdir = work_dir(project_id)
    signature = _make_signature(video_path, preset)
    meta_file = workdir / "meta.json"
    old_sig = None
    if meta_file.exists():
        try:
            old_sig = json.loads(meta_file.read_text(encoding="utf-8")).get("signature")
            old_meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            old_sig = None
            old_meta = {}
    if old_sig and old_sig != signature:
        # 兼容旧版签名（v3 把排版参数也计入签名）：若视频与识别/翻译参数没变，只是排版参数
        # 或单双行模式改变，则保留 ASR / MT 缓存，仅重新排版。
        only_layout_changed = False
        try:
            old_preset = old_meta.get("preset") or {}
            old_layout_keys = ["asrModel", "mtModel", "translateStyle", "contextLines", "maxChars", "maxLines", "maxCps", "minDuration"]
            legacy_payload = {"video": _video_signature(video_path),
                              "gen": {k: old_preset.get(k) for k in old_layout_keys}, "v": 3}
            legacy_sig = hashlib.sha1(json.dumps(legacy_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
            only_layout_changed = (legacy_sig == old_sig)
        except Exception:
            only_layout_changed = False
        if not only_layout_changed:
            # 生成参数或视频变了：丢弃识别/翻译缓存，保留音频与预览代理
            for sub in ("asr", "tones", "mt", "polish"):
                p = workdir / sub
                if p.exists():
                    shutil.rmtree(p, ignore_errors=True)
    _save_json_atomic(meta_file, {"signature": signature, "projectId": project_id, "videoPath": video_path,
                                  "preset": preset, "startedAt": _now(), "mode": mode})

    # 进度映射
    if make_preview:
        ranges = {"probe": (0.0, 0.005), "audio": (0.005, 0.03), "asr": (0.03, 0.57),
                  "translate": (0.57, 0.75), "optimize": (0.75, 0.83), "layout": (0.83, 0.86), "preview": (0.86, 0.94), "export": (0.94, 1.0)}
    else:
        ranges = {"probe": (0.0, 0.005), "audio": (0.005, 0.03), "asr": (0.03, 0.62),
                  "translate": (0.62, 0.82), "optimize": (0.82, 0.90), "layout": (0.90, 0.94), "export": (0.94, 1.0)}

    def emit_progress(stage_key: str, frac: float, detail: str = "", **extra):
        if not emit:
            return
        a, b = ranges.get(stage_key, (0.0, 1.0))
        frac = max(0.0, min(1.0, float(frac)))
        ev = {
            "type": "progress", "projectId": project_id, "taskId": task_id, "stage": stage_key,
            "progress": round((a + (b - a) * frac) * 100.0, 2),
            "detail": detail,
            "elapsed": round(time.time() - t_start, 1),
        }
        ev.update(extra)
        try:
            emit(ev)
        except Exception:
            pass

    stage_times: dict[str, float] = {}

    # 1) 探测
    emit_progress("probe", 0.3, "读取视频信息")
    t0 = time.time()
    info = media.probe_media(video_path)
    if not info.get("hasAudio"):
        raise PipelineError("这个视频没有音轨，无法识别与翻译")
    total_duration = float(info.get("duration") or 0.0)
    stage_times["probe"] = round(time.time() - t0, 2)
    emit_progress("probe", 1.0, f"{info.get('width')}×{info.get('height')} · {total_duration:.0f} 秒")

    # 2) 音轨
    t0 = time.time()
    emit_progress("audio", 0.02, "提取音轨（16kHz 单声道）")
    wav_path = str(workdir / "audio.wav")

    def audio_progress(p: float):
        emit_progress("audio", p, "提取音轨")

    media.extract_audio(video_path, wav_path, info, audio_progress)
    try:
        wav_dur = media.wav_duration(wav_path)
        if wav_dur > 0:
            total_duration = max(total_duration, wav_dur)
    except Exception:
        pass
    stage_times["audio"] = round(time.time() - t0, 2)
    emit_progress("audio", 1.0, "音轨已就绪")

    # 3) 识别
    t0 = time.time()
    asr_model_id = preset.get("asrModel")
    if asr_model_id not in ASR_MODELS:
        asr_model_id = "kotoba-whisper-v2.0-faster"
    emit_progress("asr", 0.0, "准备识别模型")
    # 并行数量是“每阶段允许的最大路数”：ASR 可 3 路，后续显存需求大的阶段各自再按当时可用显存降档。
    parallel_checks = {}
    parallel_requested = 1
    if preset.get("parallelEnabled", False):
        try:
            parallel_requested = max(1, min(4, int(preset.get("parallelWorkers") or 2)))
        except Exception:
            parallel_requested = 2
    parallel_on = parallel_requested > 1
    parallel_workers = parallel_requested
    # 识别阶段固定单实例串行：多份 Whisper/CTranslate2 在部分 NVIDIA 新架构 + cuDNN9/cuBLAS12
    # 组合上可能触发 0xC0000409 原生崩溃；翻译/审校等其他阶段仍可按预设并行。
    asr_workers = 1
    if parallel_on:
        parallel_checks["asr"] = {"workers": 1, "requested": parallel_requested, "reason": "ASR 稳定模式：单实例串行识别，避免多 CUDA 上下文原生崩溃"}
        emit_progress("asr", 0.0, "ASR 稳定模式：以串行×1 识别分块（避免多模型并发原生崩溃）")

    def asr_progress(frac: float, detail: dict):
        emit_progress("asr", frac, detail.get("detail") or "日语语音识别")

    raw_segments = asr.transcribe_to_checkpoints(wav_path, workdir, asr_model_id, preset, asr_progress, parallel_workers=asr_workers)
    if not raw_segments:
        raise PipelineError("未识别到日语语音，请确认视频里有人声对白")
    word_ts = bool(ASR_MODELS[asr_model_id]["word_timestamps"])
    # 时间轴第一依据：独立 Silero VAD 的全局语音活动区间（Whisper 词时间只辅助句内分配）。
    audio_for_align = None
    speech_intervals: list[tuple[float, float]] = []
    try:
        audio_for_align = asr.load_audio_16k(wav_path)
        speech_intervals = subtitle.get_vad_speech_intervals(audio_for_align)
    except Exception:
        audio_for_align = None; speech_intervals = []
    units = subtitle.build_translation_units(raw_segments, word_ts=word_ts, speech_intervals=speech_intervals, merge_fragments=(asr_model_id == "kotoba-whisper-v2.0-faster"))
    if not units:
        raise PipelineError("没有生成有效的日语字幕条")
    # 用实际音频能量包络精修句尾静音（不裁入点），并保持 tokens 单调、在单元范围内。
    try:
        if audio_for_align is not None:
            subtitle.refine_units_with_audio(units, audio_for_align, speech_intervals=speech_intervals)
    except Exception:
        pass
    try:
        (workdir / "raw_segments.json").write_text(json.dumps(raw_segments, ensure_ascii=False), encoding="utf-8")
        (workdir / "draft_cues.json").write_text(json.dumps(
            [{"start": u["start"], "end": u["end"], "ja": u["ja"]} for u in units], ensure_ascii=False, indent=1
        ), encoding="utf-8")
    except Exception:
        pass
    stage_times["asr"] = round(time.time() - t0, 2)
    emit_progress("asr", 1.0, f"识别完成 · {len(units)} 句")

    # 4) 翻译
    t0 = time.time()
    mt_model_id = preset.get("mtModel")
    emit_progress("translate", 0.0, "准备翻译模型")
    cues = [{"start": c["start"], "end": c["end"], "ja": c["ja"], "text": "", "flags": list(c.get("flags") or []),
             "tone": "", "tokens": c.get("tokens") or []} for c in units]
    translator = translate.HyTranslator(mt_model_id)
    try:
        emit_progress("translate", 0.0, "ASR 模型已释放显存 · 预热下一个翻译模型…")
        translator.warmup()
        emit_progress("translate", 0.0, "翻译模型预热完成")
    except Exception:
        pass

    def mt_progress(frac: float, bi: int, total: int):
        emit_progress("translate", frac, f"翻译第 {bi}/{total} 组字幕")

    optimize_on = bool(preset.get("optimizeText", True))
    try:
        # 4a) 逐句语气分析已移除（耗时大且仅作参考）；直接翻译
        t_mt = time.time()
        translator.translate_blocks(cues, preset, workdir, mt_progress)
        stage_times["translate"] = round(time.time() - t_mt, 2)
        emit_progress("translate", 1.0, "翻译完成")
        # 4c) 台词优化（可选独立开关 optimizeText）：同样参考当前语气；此阶段独立按当前可用显存选路数
        opt_workers = 1
        if optimize_on:
            t_opt = time.time()
            if parallel_on:
                opt_workers, opt_check = resources.choose_parallel_workers(
                    "optimize", translator.path, parallel_workers,
                    base_loaded=1 if translator.llm is not None else 0)
                parallel_checks["optimize"] = opt_check
                if opt_workers < parallel_workers:
                    emit_progress("optimize", 0.0, f"并行检查：{opt_check.get('reason', '资源不足')}；台词优化采用当前可执行的最高并行×{opt_workers}" if opt_workers > 1 else f"并行检查：{opt_check.get('reason', '资源不足')}；台词优化自动回退串行")
            par_note = f" · 并行×{opt_workers}" if opt_workers > 1 else ""
            emit_progress("optimize", 0.0, f"AI 优化口语与表述{par_note}")
            def polish_progress(frac: float, bi: int, total: int):
                emit_progress("optimize", frac, f"台词优化第 {bi}/{total} 组{par_note}")
            translator.optimize_units(cues, preset, workdir, polish_progress, workers=opt_workers)
            runtime_note = ""
            try:
                opt_info = getattr(translator, "last_parallel_info", None)
                if opt_workers > 1 and opt_info:
                    fb = int(opt_info.get("fallback_workers") or opt_workers)
                    parallel_checks.setdefault("optimize", {}).update({"runtime_requested": opt_workers, "runtime_final_workers": fb})
                    if fb < opt_workers:
                        runtime_note = f" · 实际显存不足，自动降为并行×{fb} 完成" if fb > 1 else " · 实际显存不足，已自动回退串行完成"
            except Exception:
                runtime_note = ""
            stage_times["optimize"] = round(time.time() - t_opt, 2)
            emit_progress("optimize", 1.0, f"台词优化完成{par_note}{runtime_note}")
    finally:
        translator.close()

    # 4d) 独立二次审校（本地 Ollama qwen3:8b，可选；模型不可用时自动跳过）
    reviewer_stats = None
    reviewer = None
    if optimize_on:
        try:
            mt_prof = translate.get_mt_profile(mt_model_id)
            review_model = mt_prof.get("reviewer_model")
            if review_model:
                if mt_prof.get("reviewer_backend") == "llama_cpp":
                    # 本地 GGUF 文件名是 Qwen3-8B-heretic-Q4_K_M.gguf；review_model 是 Ollama 标识，不能直接当文件名。
                    reviewer = translate.LocalGGUFReviewer()
                else:
                    reviewer = translate.OllamaReviewer(review_model)
                if reviewer.is_available():
                    t_rev = time.time()
                    rev_workers = 1
                    if parallel_on:
                        if mt_prof.get("reviewer_backend") == "llama_cpp":
                            rev_workers, rev_check = resources.choose_parallel_workers(
                                "review", getattr(reviewer, "model_path", ""), parallel_workers, base_loaded=0)
                            parallel_checks["review"] = rev_check
                            if rev_workers < parallel_workers:
                                emit_progress("review", 0.0, f"并行检查：{rev_check.get('reason', '资源不足')}；独立审校采用当前可执行的最高并行×{rev_workers}" if rev_workers > 1 else f"并行检查：{rev_check.get('reason', '资源不足')}；独立审校自动回退串行")
                        else:
                            rev_workers = parallel_workers
                    # 翻译模型已经 close 释放显存；在开始审校前预热下一个模型池（失败自动减路重试）
                    review_ready = True
                    if mt_prof.get("reviewer_backend") == "llama_cpp" and hasattr(reviewer, "preheat"):
                        while rev_workers >= 1:
                            try:
                                emit_progress("review", 0.0, f"已释放翻译模型显存 · 预热独立审校模型×{rev_workers}…")
                                reviewer.preheat(rev_workers, lambda k, total: emit_progress("review", 0.0, f"预热独立审校模型 {k + 1}/{total}…"))
                                break
                            except Exception as exc:
                                try:
                                    reviewer.close()
                                except Exception:
                                    pass
                                if rev_workers > 1:
                                    rev_workers -= 1
                                    parallel_checks.setdefault("review", {}).update({"runtime_preheat_fallback": rev_workers})
                                    emit_progress("review", 0.0, f"审校模型预热显存不足，自动降为并行×{rev_workers} 重新预热…")
                                    continue
                                review_ready = False
                                emit_progress("review", 0.0, f"审校模型预热失败：{exc}")
                                break
                    if not review_ready:
                        parallel_checks.setdefault("review", {}).update({"skipped": True, "reason": "当前显存不足以加载本地审校模型，保留翻译/优化结果"})
                        emit_progress("optimize", 1.0, "独立审校跳过：当前显存不足以加载本地审校模型，已保留翻译/优化结果")
                    else:
                        par_note = f" · 并行×{rev_workers}" if rev_workers > 1 else ""
                        emit_progress("review", 0.0, f"本地独立审校模型检查语义与中文通顺度…{par_note}")
                        def review_progress(frac: float, bi: int, total: int):
                            emit_progress("review", frac, f"独立审校第 {bi}/{total} 条（Qwen3-8B-Heretic{par_note}）")
                        reviewer_stats = reviewer.review_units(cues, preset, workdir, review_progress, workers=rev_workers)
                        review_runtime_note = ""
                        try:
                            rinfo = getattr(reviewer, "last_review_parallel", None)
                            if rev_workers > 1 and rinfo:
                                fb = int(rinfo.get("fallback_workers") or rev_workers)
                                parallel_checks.setdefault("review", {}).update({"runtime_requested": rev_workers, "runtime_final_workers": fb})
                                if fb < rev_workers:
                                    review_runtime_note = f" · 实际显存不足，自动降为并行×{fb} 完成" if fb > 1 else " · 实际显存不足，已自动回退串行完成"
                        except Exception:
                            review_runtime_note = ""
                        stage_times["review"] = round(time.time() - t_rev, 2)
                        emit_progress("review", 1.0, f"独立审校完成：修正 {reviewer_stats.get('revised', 0)} 条{review_runtime_note}")
                        try:
                            _save_json_atomic(workdir / "review_summary.json", reviewer_stats)
                        except Exception:
                            pass
                        try:
                            reviewer.close()
                        except Exception:
                            pass
                else:
                    emit_progress("optimize", 1.0, "独立审校跳过：本地 Qwen3-8B-Heretic 模型不可用")
        except Exception as exc:
            emit_progress("optimize", 1.0, f"独立审校跳过：{exc}")
        finally:
            if reviewer is not None:
                try:
                    reviewer.close()
                except Exception:
                    pass
    if reviewer_stats:
        pass

    # 防止空译文/未翻译台词被排版静默丢弃：回退原文或语气词，并标记
    try:
        for c in cues:
            if not str(c.get("text") or "").strip():
                fb = translate.fallback_interjection(str(c.get("ja") or "")) or str(c.get("ja") or "")
                if fb:
                    c["text"] = fb
                    c["flags"] = sorted(set(c.get("flags") or []) | {"untranslated"})
    except Exception:
        pass

    try:
        _save_json_atomic(workdir / "parallel_checks.json", parallel_checks)
    except Exception:
        pass

    # 5) 排版
    t0 = time.time()
    emit_progress("layout", 0.2, "整理分行与阅读节奏")
    frame_width = int(info.get("width") or 0); frame_height = int(info.get("height") or 0)
    font_size = int(preset.get("fontSize") or 44)
    outline_width = float(preset.get("outlineWidth") if preset.get("outlineWidth") is not None else 3.0)
    layout_max_chars = subtitle.auto_line_visual_width(frame_width, frame_height, font_size, outline_width) or int(preset.get("maxChars") or 16)
    final_cues = subtitle.layout_cues(cues, preset, total_duration=total_duration,
                                      frame_width=frame_width, frame_height=frame_height,
                                      font_size=font_size, outline_width=outline_width)
    if not final_cues:
        raise PipelineError("翻译后没有可用的字幕内容")
    # 拆条后再用同一音频能量包络收拢每条字幕的出点（只裁句尾静音；绝不裁入点——软起音如「もう」305.41s
    # 会被二次能量裁剪误推到 306.36s，造成字幕晚出现/首条过短）。不新增重叠。
    try:
        if audio_for_align is not None:
            subtitle.refine_cues_with_audio(final_cues, audio_for_align,
                                            max_cps=float(preset.get("maxCps") or 14),
                                            min_dur=float(preset.get("minDuration") or 0.4),
                                            speech_intervals=speech_intervals)
    except Exception:
        pass
    # 质量审计（在提前量偏移之前做，避免统一提前被误判成静音字幕）：静音字幕 / 漏句 / 重复幻觉
    try:
        quality_audit = subtitle.audit_cues(final_cues, speech_intervals)
        _save_json_atomic(workdir / "quality_audit.json", quality_audit)
        emit_progress("layout", 0.85, f"质量审计：静音字幕 {quality_audit['counts']['silenced']} · 漏句区段 {quality_audit['counts']['missedSpeech']} · 重复 {quality_audit['counts']['duplicates']}")
    except Exception:
        quality_audit = {"vadAvailable": False, "silenced": [], "duplicates": [], "missedSpeech": [], "counts": {"silenced": 0, "duplicates": 0, "missedSpeech": 0}}
    # 字幕整体提前量（预设参数，默认 0 秒）：所有字幕入点/出点同步提前，保持显示时长与相对顺序
    lead_requested = max(0.0, min(5.0, float(preset.get("leadSeconds") or 0.0)))
    lead_applied = subtitle.apply_lead_offset(final_cues, lead_requested)
    default_style = subtitle.make_default_style(preset)
    flags_counts: dict[str, int] = {}
    for c in final_cues:
        for f in c.get("flags") or []:
            flags_counts[f] = flags_counts.get(f, 0) + 1
    project = {
        "schema": 1,
        "id": project_id,
        "title": os.path.splitext(video_name)[0],
        "videoPath": video_path,
        "videoName": video_name,
        "width": int(info.get("width") or 1920),
        "height": int(info.get("height") or 1080),
        "fps": info.get("fps") or 0,
        "duration": round(total_duration, 3),
        "sourceLang": "ja",
        "targetLang": "zh",
        "createdAt": _now(),
        "updatedAt": _now(),
        "presetId": preset.get("id") or "default",
        "presetName": preset_name,
        "models": {"asr": asr_model_id, "mt": mt_model_id},
        "defaultStyle": default_style,
        "trackStyles": {},   # 轨道独立样式（由编辑器按需写入；上层默认顶部）
        "exportFont": sanitize_export_font(preset.get("exportFont")),   # 导出 ASS 使用的字体（空=跟随字幕字体；可选对方电脑常见字体）
        "leadSeconds": lead_requested,   # 预设的字幕提前量（秒）
        "leadApplied": lead_applied,     # 实际统一提前的秒数（受最早入点限制）
        "qualityAudit": quality_audit,   # 静音字幕 / 漏句 / 重复幻觉的自动检测结果（只标记不删改）
        "reviewer": {"model": (translate.get_mt_profile(mt_model_id).get("reviewer_model") or ""), "stats": reviewer_stats},
        "presetSnapshot": {
            "maxChars": int(layout_max_chars), "maxLines": int(preset.get("maxLines") or 1),
            "maxCps": float(preset.get("maxCps") or 14), "minDuration": float(preset.get("minDuration") or 0.4),
        },
        "lineMode": line_mode,
        "cues": final_cues,
        "flags": flags_counts,
        "preview": {"path": None},
        "exports": [],
    }
    _save_json_atomic(project_file(project_id), project)
    stage_times["layout"] = round(time.time() - t0, 2)
    emit_progress("layout", 1.0, f"共 {len(final_cues)} 条字幕")

    # 6) 预览代理（手动模式 / 明确要求时）
    preview_path: Optional[str] = None
    if make_preview:
        t0 = time.time()
        emit_progress("preview", 0.0, "生成编辑器预览视频（不修改原视频）")
        preview_file = workdir / "preview.mp4"

        def preview_progress(p: float):
            emit_progress("preview", p, "生成编辑器预览视频")

        try:
            preview_info = info if isinstance(info, dict) and info.get("width") and info.get("height") else media.probe_media(video_path)
            preview_path = media.make_preview(video_path, str(preview_file), preview_info, preview_progress)
        except Exception as e:  # noqa: BLE001
            raise PipelineError(f"生成预览视频失败：{e}")
        project["preview"] = {"path": preview_path, "ready": True}
        project["updatedAt"] = _now()
        _save_json_atomic(project_file(project_id), project)
        stage_times["preview"] = round(time.time() - t0, 2)
        emit_progress("preview", 1.0, "预览视频已就绪")

    # 7) 导出（自动模式）：默认写到视频所在文件夹（视频旁边）；该目录不可写时回退到软件的 output/
    outputs: list[str] = []
    output_fallback = False
    if mode == "auto":
        t0 = time.time()
        emit_progress("export", 0.3, f"导出 {output_format.upper()} 字幕文件（视频所在文件夹）")
        try:
            outputs = subtitle.export_project(project, output_dir, [output_format])
        except OSError as e:
            if Path(output_dir).resolve() == OUTPUT_DIR.resolve():
                raise
            emit_progress("export", 0.55, "视频所在文件夹不可写，改存到备用输出目录")
            outputs = subtitle.export_project(project, OUTPUT_DIR, [output_format])
            output_fallback = True
        project["exports"] = [{"format": output_format, "path": p, "at": _now()} for p in outputs]
        project["updatedAt"] = _now()
        _save_json_atomic(project_file(project_id), project)
        stage_times["export"] = round(time.time() - t0, 2)
        emit_progress("export", 1.0, "导出完成")

    elapsed = round(time.time() - t_start, 2)
    result = {
        "ok": True,
        "projectId": project_id,
        "taskId": task_id,
        "mode": mode,
        "cueCount": len(final_cues),
        "outputs": outputs,
        "outputFallback": output_fallback,
        "previewPath": preview_path or project.get("preview", {}).get("path"),
        "duration": total_duration,
        "elapsed": elapsed,
        "stageTimes": stage_times,
        "projectFile": str(project_file(project_id)),
    }
    # 完整结果快照：即使第三方原生库在 Python 退出/返回析构阶段崩溃，主进程也能凭此确认产物已完成并恢复成功状态。
    _save_json_atomic(workdir / "last_result.json", {**result, "finishedAt": _now(), "jobId": job.get("jobId")})
    return result


def relayout_project(project_id: str, line_mode: str = "single", emit: Optional[Callable[[dict], None]] = None,
                      max_chars: Optional[int] = None) -> dict:
    """只重新排版已有项目（单行/双行切换）。复用 ASR 分块缓存与翻译分块缓存，
    不重新调用识别/翻译模型（除非某些缓存缺失）；保留原项目的默认样式与预览。"""
    pf = project_file(project_id)
    if not pf.exists():
        raise PipelineError(f"找不到字幕项目文件：{pf}")
    old = json.loads(pf.read_text(encoding="utf-8"))
    meta_path = work_dir(project_id) / "meta.json"
    preset: dict = {}
    if meta_path.exists():
        try:
            preset = dict(json.loads(meta_path.read_text(encoding="utf-8")).get("preset") or {})
        except Exception:
            preset = {}
    if not preset:
        st = old.get("defaultStyle") or {}
        preset = {"font": st.get("font"), "fontSize": st.get("fontSize"), "textColor": st.get("textColor"),
                  "outlineColor": st.get("outlineColor"), "maxChars": 16, "maxLines": 1, "maxCps": 14, "minDuration": 0.4}
    preset["asrModel"] = (old.get("models") or {}).get("asr") or preset.get("asrModel") or "faster-whisper-large-v3-turbo"
    preset["mtModel"] = (old.get("models") or {}).get("mt") or preset.get("mtModel") or "Hy-MT3-7B-Q4_K_M"
    if max_chars:
        preset["maxChars"] = max(8, min(30, int(max_chars)))
    # 保留用户在编辑器中对当前项目调整过的字幕提前量（重新排版后仍生效）
    try:
        preset["leadSeconds"] = max(0.0, min(5.0, float(old.get("leadSeconds", preset.get("leadSeconds", 0)) or 0)))
    except Exception:
        preset["leadSeconds"] = 0
    job = {
        "projectId": project_id, "taskId": None,
        "videoPath": old.get("videoPath"), "videoName": old.get("videoName") or old.get("title") or "video.mp4",
        "mode": "manual", "makePreview": False, "outputFormat": "ass",
        "presetName": old.get("presetName") or "默认预设", "preset": preset,
        "lineMode": "single" if str(line_mode).lower() == "single" else "double",
    }
    result = run_pipeline(job, emit)
    # 保留用户调整过的默认样式（字号/颜色/位置等）；重新排版会重建所有字幕条
    new = json.loads(pf.read_text(encoding="utf-8"))
    if old.get("defaultStyle"):
        new["defaultStyle"] = old["defaultStyle"]
    if isinstance(old.get("trackStyles"), dict):
        new["trackStyles"] = old["trackStyles"]
    if old.get("exportFont"):
        new["exportFont"] = old["exportFont"]
    # 保留旧项目手动设定的提前量及实际提前量（重新排版已使用同一请求量计算）
    if "leadSeconds" in old:
        new["leadSeconds"] = old.get("leadSeconds")
        new["leadApplied"] = new.get("leadApplied", old.get("leadApplied", 0))
    if old.get("preview") and old["preview"].get("path"):
        new["preview"] = old["preview"]
    elif (work_dir(project_id) / "preview.mp4").exists():
        new["preview"] = {"path": str(work_dir(project_id) / "preview.mp4"), "ready": True}
    new["updatedAt"] = _now()
    _save_json_atomic(pf, new)
    result["lineMode"] = new.get("lineMode")
    result["cueCount"] = len(new.get("cues") or [])
    return result
