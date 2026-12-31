# -*- coding: utf-8 -*-
"""仓颉字幕 · 日语语音识别（faster-whisper / CTranslate2，长音频分块可续跑）"""
from __future__ import annotations

import gc
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from .model_profiles import get_asr_profile
from .paths import ASR_MODELS, MODELS_DIR, setup_runtime_dlls

SAMPLE_RATE = 16000
CHUNK_SECONDS = 360.0        # 每块约 6 分钟，方便进度回报与断点续跑
CHUNK_SEARCH_RADIUS = 12.0   # 在目标边界 ±12 秒内寻找最安静的切点


class AsrError(RuntimeError):
    pass


class CancelledError(RuntimeError):
    pass


def load_audio_16k(wav_path: str) -> np.ndarray:
    setup_runtime_dlls()
    from faster_whisper.audio import decode_audio
    audio = decode_audio(wav_path, sampling_rate=SAMPLE_RATE)
    return np.ascontiguousarray(audio, dtype=np.float32)


def _find_quiet_point(audio: np.ndarray, sr: int, target: float, radius: float = CHUNK_SEARCH_RADIUS) -> float:
    total = len(audio)
    lo = max(0, int((target - radius) * sr))
    hi = min(total, int((target + radius) * sr))
    if hi - lo < sr:
        return max(0.0, min(total / sr, target))
    seg = audio[lo:hi]
    hop = int(0.05 * sr)
    win = int(0.18 * sr)
    n = (len(seg) - win) // hop
    if n <= 0:
        return target
    # 用累积平方和一次算出每个窗的能量
    sq = np.square(seg, dtype=np.float64)
    cs = np.concatenate(([0.0], np.cumsum(sq)))
    idx = np.arange(n) * hop
    energy = (cs[idx + win] - cs[idx]) / win
    best = int(np.argmin(energy))
    point = (lo + best * hop + win / 2.0) / sr
    return float(point)


def plan_chunks(audio: np.ndarray, sr: int = SAMPLE_RATE, target: float = CHUNK_SECONDS) -> list[tuple[float, float]]:
    dur = len(audio) / float(sr)
    if dur <= target + 45.0:
        return [(0.0, dur)]
    chunks: list[tuple[float, float]] = []
    start = 0.0
    while dur - start > target + 45.0:
        target_point = start + target
        cut = _find_quiet_point(audio, sr, target_point)
        # 必须让当前块长度在合理范围
        if cut - start < target * 0.6:
            cut = target_point
        if cut - start > target * 1.4:
            cut = target_point
        chunks.append((start, cut))
        start = cut
    chunks.append((start, dur))
    return chunks


def _is_repetition(text: str) -> bool:
    t = re.sub(r"\s+", "", text)
    if len(t) < 16:
        return False
    # 单一字符或短串反复出现
    if len(set(t)) <= max(2, int(len(t) * 0.12)):
        return True
    for n in range(2, 9):
        unit = t[:n]
        if unit * (len(t) // n) == t[:n * (len(t) // n)] and len(t) >= 18:
            return True
    return False


def _transcribe_chunk(model, audio: np.ndarray, cfg: dict, seg_cb: Optional[Callable[[float], None]] = None,
                      cancel_check: Optional[Callable[[], bool]] = None,
                      vad_filter: bool = True, vad_threshold: float = 0.5,
                      greedy: bool = False) -> list[dict]:
    word_ts = bool(cfg.get("word_timestamps", True))
    duration = max(0.05, len(audio) / float(SAMPLE_RATE))
    beam_size = 1 if greedy else int(cfg.get("beam_size", 5) or 5)
    best_of = 1 if greedy else int(cfg.get("best_of", 5) or 5)
    temps = cfg.get("temperature") if isinstance(cfg.get("temperature"), list) else ([0.0] if greedy else [0.0, 0.2, 0.4, 0.6, 0.8, 1.0])
    kwargs = dict(
        language="ja",
        beam_size=beam_size,
        best_of=best_of,
        patience=float(cfg.get("patience", 1.0) or 1.0),
        temperature=[0.0] if greedy else temps,
        condition_on_previous_text=bool(cfg.get("condition_on_previous_text", False)),
        vad_filter=vad_filter,
        vad_parameters=dict(min_silence_duration_ms=int(cfg.get("vad_silence_ms", 350) or 350),
                            speech_pad_ms=int(cfg.get("vad_pad_ms", 200) or 200), threshold=vad_threshold,
                            min_speech_duration_ms=0),
        no_speech_threshold=float(cfg.get("no_speech_threshold", 0.6) or 0.6),
        compression_ratio_threshold=float(cfg.get("compression_ratio_threshold", 2.4) or 2.4),
        log_prob_threshold=float(cfg.get("log_prob_threshold", -1.0) if cfg.get("log_prob_threshold") is not None else -1.0),
        word_timestamps=word_ts,
    )
    if word_ts:
        kwargs["hallucination_silence_threshold"] = 2.0
    segments, info = model.transcribe(audio, **kwargs)
    out: list[dict] = []
    last_emit = 0.0
    for seg in segments:
        if cancel_check and cancel_check():
            raise CancelledError("用户取消")
        text = (seg.text or "").strip()
        if text:
            no_speech = float(getattr(seg, "no_speech_prob", 0.0) or 0.0)
            avg_logprob = float(getattr(seg, "avg_logprob", 0.0) or 0.0)
            compression = float(getattr(seg, "compression_ratio", 1.0) or 1.0)
            bad = False
            if no_speech > 0.85 and avg_logprob < -0.8:
                bad = True
            if avg_logprob < -1.5 and no_speech > 0.5:
                bad = True
            if compression > 3.2 or _is_repetition(text):
                bad = True
            if not bad:
                words = []
                if word_ts and getattr(seg, "words", None):
                    for w in seg.words:
                        wt = (getattr(w, "word", "") or "")
                        if not wt:
                            continue
                        st = float(w.start); en = float(w.end)
                        if en <= st:
                            en = st + 0.03
                        words.append({"word": wt, "start": round(st, 3), "end": round(en, 3),
                                      "probability": round(float(getattr(w, "probability", 1.0) or 0.0), 3)})
                out.append({
                    "start": round(float(seg.start), 3),
                    "end": round(max(float(seg.end), float(seg.start) + 0.05), 3),
                    "text": text,
                    "words": words,
                    "avg_logprob": round(avg_logprob, 3),
                    "no_speech_prob": round(no_speech, 3),
                    "compression_ratio": round(compression, 3),
                })
        now = time.time()
        if seg_cb and (now - last_emit > 0.35 or float(seg.end) >= duration - 0.02):
            last_emit = now
            try:
                seg_cb(min(1.0, max(0.0, float(seg.end) / duration)))
            except Exception:
                pass
    return out


_RECOVERY_HALLUCINATION_TEXTS = {
    "ご視聴ありがとうございました", "ご視聴ありがとうございます", "最後までご視聴ありがとうございました",
    "チャンネル登録よろしくお願いします", "チャンネル登録お願いします", "高評価よろしくお願いします",
    "高評価チャンネル登録よろしくお願いします", "おやすみなさい", "おやすみ", "字幕", "ミュート",
}


def _norm_recovery_text(text: str) -> str:
    return re.sub(r"[\s。、．，！？!?.,…‥〜~・「」『』（）()\[\]【】]+", "", text or "")


def _merge_recovery_segments(primary: list[dict], recovery: list[dict]) -> list[dict]:
    """高召回补识别合并：保留主通道(VAD 0.5)全部结果，只补充低阈值通道(VAD 0.35)中
    不与主通道时间重叠、质量足够且长度合理的新片段（例如主通道漏掉的短促语气词/轻声台词）。
    过长的低阈值段常常是音乐/含糊长段或误分割，重复/常见幻听短语也在这里过滤。"""
    result = list(primary)
    for s in recovery or []:
        try:
            a = float(s.get("start", 0.0)); b = float(s.get("end", 0.0))
        except Exception:
            continue
        dur = b - a
        if dur < 0.12 or dur > 7.0:
            continue
        # 与主通道已有结果重叠（含少量 padding）→ 不重复添加，保留主通道结果
        if any(a < float(p.get("end", 0.0)) - 0.02 and b > float(p.get("start", 0.0)) + 0.02 for p in primary):
            continue
        if any(a < float(p.get("end", 0.0)) + 0.10 and b > float(p.get("start", 0.0)) - 0.10 for p in result):
            continue
        ns = float(s.get("no_speech_prob", 0.0) or 0.0)
        lp = float(s.get("avg_logprob", 0.0) or 0.0)
        cr = float(s.get("compression_ratio", 1.0) or 1.0)
        if ns > 0.80 or lp < -0.95 or cr > 2.6:
            continue
        text = str(s.get("text") or "").strip()
        norm = _norm_recovery_text(text)
        if not norm or norm in _RECOVERY_HALLUCINATION_TEXTS:
            continue
        if _is_repetition(text):
            continue
        # 同一句在 8 秒内已经出现过 → 视为重复幻觉/重复片段
        if any(_norm_recovery_text(str(p.get("text") or "")) == norm and abs(float(p.get("start", 0.0)) - a) < 8.0 for p in result):
            continue
        item = dict(s)
        item["recovered"] = True
        result.append(item)
    result.sort(key=lambda x: (float(x.get("start", 0.0)), float(x.get("end", 0.0))))
    return result


def _split_segments_on_word_gaps(segments: list[dict], min_gap: float = 1.8) -> list[dict]:
    """词级时间出现大空洞时，把跨静音的错误长段按词时间簇拆成独立短段。
    典型：Whisper 把相隔十几秒的两个短句识别成一段（如「別に悪いか」横跨 23 秒），
    直接进入布局会生成超长字幕气泡。拆句仅调整时间/文本边界，不改动音频。"""
    out: list[dict] = []
    for seg in segments or []:
        words = [w for w in (seg.get("words") or []) if str(w.get("word") or "").strip()]
        if len(words) < 2:
            out.append(seg); continue
        try:
            words = sorted(words, key=lambda w: float(w.get("start", 0.0)))
            groups: list[list[dict]] = []
            cur: list[dict] = [words[0]]
            for w in words[1:]:
                prev_end = max(float(x.get("end", 0.0)) for x in cur)
                if float(w.get("start", 0.0)) - prev_end > float(min_gap):
                    groups.append(cur); cur = [w]
                else:
                    cur.append(w)
            groups.append(cur)
        except Exception:
            out.append(seg); continue
        if len(groups) <= 1:
            out.append(seg); continue
        for g in groups:
            ns = float(g[0].get("start", 0.0)); ne = max(float(w.get("end", 0.0)) for w in g)
            txt = "".join(str(w.get("word") or "") for w in g).strip()
            if not txt or ne <= ns + 0.01:
                continue
            c = dict(seg)
            c["start"] = round(ns, 3); c["end"] = round(ne, 3)
            c["text"] = txt; c["words"] = [dict(w) for w in g]
            c["timing_split"] = True
            out.append(c)
    out.sort(key=lambda x: (float(x.get("start", 0.0)), float(x.get("end", 0.0))))
    return out


def _verify_recovered_with_large_v3(segments: list[dict], audio: np.ndarray, total_dur: float,
                                    verifier, cfg: Optional[dict] = None) -> list[dict]:
    """用 large-v3 上下文复听补识别出的 recovered 片段（通常由 turbo/无 VAD 补出，可能同音错字或漏掉句首）。

    对每个 recovered 片段，从原音频截取 前后各 6.5 秒的窗口交给 large-v3（VAD 0.35 + beam5）重新识别，
    选用与目标片段时间最重叠、且不与主通道/已确认结果冲突的高质量新片段替换；不会删除主通道原有结果。
    这样像「うちこれ完成に終わった」（turbo 补识别）会在更宽的上下文里被 large-v3 复听为
    「いや、これ完全に終わった」，避免误译。"""
    cfg = cfg or {"word_timestamps": True}
    targets = [s for s in segments if s.get("recovered") and not s.get("verified")]
    if not targets or verifier is None or audio is None or len(audio) == 0:
        return segments
    pad = 6.5
    for target in targets:
        try:
            rs = float(target.get("start", 0.0)); re = float(target.get("end", rs + 0.1))
        except Exception:
            continue
        t_dur = max(0.1, re - rs)
        # 两个重叠窗口：①围绕目标 ±6.5s；②固定 14s、目标偏后（多保留约 7.3s 前文），
        # 让 large-v3 有足够上下文区分「完成/完全」并拾回句首语气（如「やっべー、うちこれ…」）。
        windows: list[tuple[float, float]] = []
        w1 = (max(0.0, rs - pad), min(float(total_dur), re + pad))
        if w1[1] - w1[0] >= 0.4: windows.append(w1)
        w2s = max(0.0, rs - 7.34); w2e = min(float(total_dur), w2s + 14.0)
        if w2e - w2s >= 0.4 and not (abs(w2s - w1[0]) < 0.2 and abs(w2e - w1[1]) < 0.2):
            windows.append((w2s, w2e))
        fixed = []
        for ws, we in windows:
            a0 = int(round(ws * SAMPLE_RATE)); a1 = int(round(we * SAMPLE_RATE))
            piece = np.ascontiguousarray(audio[a0:a1])
            if len(piece) < SAMPLE_RATE * 0.3:
                continue
            try:
                cands = _transcribe_chunk(verifier, piece, cfg, None, None, vad_filter=True, vad_threshold=0.35)
            except Exception:
                continue
            for c in cands:
                try:
                    cs = float(c.get("start", 0.0)) + ws; ce = float(c.get("end", 0.0)) + ws
                except Exception:
                    continue
                txt = str(c.get("text") or "").strip()
                if not txt or ce <= cs or ce - cs > 8.0:
                    continue
                norm = _norm_recovery_text(txt)
                if not norm or norm in _RECOVERY_HALLUCINATION_TEXTS or _is_repetition(txt):
                    continue
                if float(c.get("avg_logprob", 0.0) or 0.0) < -1.0:
                    continue
                fixed.append((cs, ce, c))
        if not fixed:
            continue
        # 只在候选与目标片段有实际重叠时考虑；重叠优先，同时轻微偏向信息更完整的更长文本。
        # safe_best：时间上不与主通道/已确认结果冲突，可安全采用其时间与文本。
        # donor_best：可能因窗口更大而时间跨到相邻主通道片段上，但文本更完整（包含 safe 文本）；
        #            这种情况下只借用更完整的文本，时间仍采用 safe_best 的安全时间，避免覆盖/重叠邻居。
        primary_others = [s for s in segments if s is not target and not s.get("recovered")]
        verified_others = [s for s in segments if s is not target and s.get("verified")]
        safe_best = None
        donor_best = None
        for cs, ce, c in fixed:
            overlap = max(0.0, min(ce, re) - max(cs, rs))
            if overlap < min(0.25, max(0.1, 0.25 * min(t_dur, ce - cs))):
                continue
            txt_len = len(_norm_recovery_text(str(c.get("text") or "")))
            score = overlap + 0.035 * min(txt_len, 30)
            conflict = any(cs < float(s.get("end", 0.0)) - 0.15 and ce > float(s.get("start", 0.0)) + 0.15 for s in primary_others) or \
                any(cs < float(s.get("end", 0.0)) - 0.15 and ce > float(s.get("start", 0.0)) + 0.15 for s in verified_others)
            if not conflict and (safe_best is None or score > safe_best[0]):
                safe_best = (score, cs, ce, c)
            if donor_best is None or score > donor_best[0]:
                donor_best = (score, cs, ce, c)
        if safe_best is None:
            continue
        _, cs, ce, c = safe_best
        # 复听是在窗口切片上做的：c.words 的时间是相对窗口起点的，必须加上窗口偏移 ws 转成绝对时间，
        # 并裁到候选片段 [cs, ce] 内；否则后续排版会拿到 6 秒等相对时间，整条字幕被压成 0.04 秒。
        use_words = []
        for w in (c.get("words") or []):
            try:
                wts = float(w.get("start", 0.0)) + ws
                wte = float(w.get("end", w.get("start", 0.0))) + ws
            except Exception:
                continue
            if wte <= cs - 0.08 or wts >= ce + 0.08:
                continue
            wts = max(cs, wts); wte = min(ce, max(wts + 0.01, wte))
            if wte <= wts:
                continue
            nw = dict(w)
            nw["start"] = round(wts, 3); nw["end"] = round(wte, 3)
            use_words.append(nw)
        use_text = str(c.get("text") or "").strip()
        use_lp = c.get("avg_logprob", target.get("avg_logprob"))
        use_ns = c.get("no_speech_prob", target.get("no_speech_prob"))
        use_cr = c.get("compression_ratio", target.get("compression_ratio"))
        if donor_best is not None:
            _, d_cs, d_ce, d_c = donor_best
            d_text = str(d_c.get("text") or "").strip()
            d_norm = _norm_recovery_text(d_text); s_norm = _norm_recovery_text(use_text)
            if len(d_norm) > len(s_norm) and s_norm and s_norm in d_norm:
                # 更完整的句首/表达来自宽窗口候选，但它的时间可能不可靠 → 保留 safe 时间、只借文本
                use_text = d_text
                use_words = []  # 时间与完整文本不再逐词对应，交由排版按安全时间均匀映射
                use_lp = d_c.get("avg_logprob", use_lp)
                use_ns = d_c.get("no_speech_prob", use_ns)
                use_cr = d_c.get("compression_ratio", use_cr)
                target["verified_text_expanded"] = True
        target["start"] = round(cs, 3); target["end"] = round(max(cs + 0.05, ce), 3)
        target["text"] = use_text
        target["words"] = use_words
        target["avg_logprob"] = use_lp
        target["no_speech_prob"] = use_ns
        target["compression_ratio"] = use_cr
        target["verified"] = True
        target["verified_by"] = "faster-whisper-large-v3"
    # 复听后的片段若覆盖了其它未复听的 recovered 片段，移除重复项
    verified_all = [s for s in segments if s.get("verified")]
    if verified_all:
        keep = []
        for s in segments:
            if s.get("recovered") and not s.get("verified"):
                if any(float(s.get("start", 0.0)) < float(v.get("end", 0.0)) - 0.08 and
                       float(s.get("end", 0.0)) > float(v.get("start", 0.0)) + 0.08 for v in verified_all):
                    continue
            keep.append(s)
        segments[:] = keep
    segments.sort(key=lambda s: (float(s.get("start", 0.0)), float(s.get("end", 0.0))))
    return segments


def _get_silero_vad_intervals(audio: np.ndarray, sr: int = SAMPLE_RATE) -> list[tuple[float, float]]:
    """faster-whisper 自带 Silero VAD 的全局语音活动区间（秒）；失败返回 []。"""
    try:
        from faster_whisper.vad import get_speech_timestamps, VadOptions
        am = np.asarray(audio, dtype="float32")
        opts = VadOptions(threshold=0.35, neg_threshold=0.25, min_speech_duration_ms=120,
                          max_speech_duration_s=30.0, min_silence_duration_ms=300, speech_pad_ms=80)
        rows = get_speech_timestamps(am, opts, sampling_rate=int(sr)) or []
        out = []
        for r in rows:
            try:
                a = round(float(r["start"]) / float(sr), 3); b = round(float(r["end"]) / float(sr), 3)
            except Exception:
                continue
            if b > a + 0.05:
                out.append((max(0.0, a), b))
        out.sort()
        return out
    except Exception:
        return []


def _segment_words_suspicious(seg: dict) -> bool:
    """主通道原始段是否疑似词级时间错位/塌缩（需要大模型复听）。"""
    if seg.get("recovered") or seg.get("verified_primary") or not seg.get("words"):
        return False
    words = seg.get("words") or []
    text = seg.get("text") or ""
    n = len(re.sub(r"\s+", "", text))
    try:
        s = float(seg.get("start", 0.0)); e = float(seg.get("end", s + 0.1))
    except Exception:
        return False
    prev_end = None; first = None; last = None
    try:
        for w in words:
            ws = float(w.get("start")); we = float(w.get("end"))
            if ws < s - 0.5 or we > e + 0.6:
                return True
            if first is None:
                first = ws
            if prev_end is not None and ws - prev_end > 1.8:
                return True
            if prev_end is not None and ws + 0.03 < prev_end - 1.2:
                return True
            prev_end = max(prev_end, we) if prev_end is not None else we
            last = prev_end
    except Exception:
        return False
    span = max(0.0, (last if last is not None else s) - (first if first is not None else s))
    if n >= 2 and span < max(0.06, min(0.35, n / 35.0)):
        return True
    return False


def _run_window_large_v3(verifier, audio: np.ndarray, ws: float, we: float, total_dur: float) -> list[dict]:
    """在 [ws,we] 窗口用 large-v3 (VAD .35 beam5) 复听，返回绝对时间候选段。"""
    sr = SAMPLE_RATE
    a0 = max(0, int(round(ws * sr))); a1 = min(len(audio), int(round(we * sr)))
    if a1 - a0 < int(sr * 0.25):
        return []
    piece = np.ascontiguousarray(audio[a0:a1])
    try:
        raw = _transcribe_chunk(verifier, piece, {"word_timestamps": True}, None, None, vad_filter=True, vad_threshold=0.35)
    except Exception:
        return []
    out = []
    for c in raw or []:
        try:
            cs = float(c.get("start", 0.0)) + ws; ce = float(c.get("end", 0.0)) + ws
        except Exception:
            continue
        txt = str(c.get("text") or "").strip()
        if not txt or ce <= cs or ce - cs > 9.0:
            continue
        norm = _norm_recovery_text(txt)
        if not norm or norm in _RECOVERY_HALLUCINATION_TEXTS or _is_repetition(txt):
            continue
        if float(c.get("avg_logprob", 0.0) or 0.0) < -1.0:
            continue
        cs = max(0.0, min(float(total_dur), cs)); ce = max(cs + 0.05, min(float(total_dur), ce))
        words = []
        for w in (c.get("words") or []):
            try:
                wts = float(w.get("start", 0.0)) + ws; wte = float(w.get("end", 0.0)) + ws
            except Exception:
                continue
            if wte <= cs - 0.08 or wts >= ce + 0.08:
                continue
            wts = max(cs, wts); wte = min(ce, max(wts + 0.01, wte))
            if wte <= wts:
                continue
            nw = dict(w); nw["start"] = round(wts, 3); nw["end"] = round(wte, 3); words.append(nw)
        out.append({"start": round(cs, 3), "end": round(ce, 3), "text": txt, "words": words,
                    "avg_logprob": c.get("avg_logprob"), "no_speech_prob": c.get("no_speech_prob"),
                    "compression_ratio": c.get("compression_ratio")})
    return out


def _overlap_s(a: float, b: float, c: float, d: float) -> float:
    return max(0.0, min(b, d) - max(a, c))


def _segment_needs_repair(seg: dict, profile: Optional[dict] = None) -> bool:
    """按模型方案判断主段是否需要大模型复听修复。"""
    if not profile:
        return _segment_words_suspicious(seg)
    if seg.get("verified_primary") or seg.get("recovered"):
        return False
    if seg.get("words"):
        return bool(profile.get("repair_suspicious", True)) and _segment_words_suspicious(seg)
    if not profile.get("repair_no_word_segments", False):
        return False
    try:
        dur = float(seg.get("end", 0.0)) - float(seg.get("start", 0.0))
    except Exception:
        return False
    n = len(re.sub(r"\s+", "", str(seg.get("text") or "")))
    if dur > float(profile.get("max_segment_seconds", 8.0)):
        return True
    if dur < float(profile.get("min_segment_seconds", 0.9)):
        return True
    # 实测漏译根因：Kotoba 有些段跨越多个 VAD 语音区间（含慢语速/停顿/歌声），但只识别出几个字，
    # 例如 6.56s 只给出「それはまるで」、5.01s 只给出「不敗の匂いがするな」。
    # 这类段时长远超文本合理语速上限，必须交给 large-v3 按 VAD 区间重听，不能原样进入翻译。
    expected_cap = max(2.0, n / 3.2 + 1.0)
    if dur >= 2.5 and dur > expected_cap * 1.25:
        return True
    return False


def _verify_suspicious_primary_with_large_v3(segments: list[dict], audio: np.ndarray, total_dur: float, verifier,
                                               speech_intervals: Optional[list[tuple[float, float]]] = None,
                                               profile: Optional[dict] = None) -> list[dict]:
    """主通道异常段修复（按 ASR 模型方案独立执行）：
    - 有词级时间的模型：原有方式检测词时间空洞/塌缩；
    - 无词级时间的 Kotoba：对超长段/碎片段，按 Silero VAD 语音区间逐段用 large-v3 重听并替换。
    """
    if verifier is None or not segments:
        return segments
    prof = profile or {}
    targets = [s for s in segments if (_segment_needs_repair(s, prof) if prof else _segment_words_suspicious(s))]
    if not targets:
        return segments
    replacements: dict[int, list[dict]] = {}
    ivs = speech_intervals or []
    for target in targets:
        try:
            ts = float(target.get("start", 0.0)); te = float(target.get("end", ts + 0.1))
        except Exception:
            continue
        others = [x for x in segments if x is not target]
        accepted: list[dict] = []
        if not target.get("words") and prof.get("repair_no_word_segments"):
            # 无词时间模型（Kotoba）：按与异常主段重叠的真实 VAD 语音区间逐段修复
            overlaps = [(a, b) for a, b in ivs if _overlap_s(a, b, ts - 0.15, te + 0.15) > 0.12]
            if not overlaps:
                overlaps = [(max(0.0, ts - 0.1), min(float(total_dur), te + 0.1))] if te - ts <= 30.0 else []
            seen = set()
            for a, b in overlaps[:24]:
                if b - a < 0.35:
                    continue
                ws = max(0.0, a - 1.5); we = min(float(total_dur), b + 0.6)
                for va, vb in ivs:
                    if va > b + 0.1 and va < we:
                        we = max(ws + 0.3, va - 0.12)
                cands = _run_window_large_v3(verifier, audio, ws, we, total_dur)
                for c in cands:
                    mid = 0.5 * (c["start"] + c["end"])
                    if not (a - 0.35 <= mid <= b + 0.35):
                        continue
                    if _overlap_s(c["start"], c["end"], a - 0.1, b + 0.1) < 0.12:
                        continue
                    if any(_overlap_s(c["start"], c["end"], float(o.get("start", 0)), float(o.get("end", 0))) > 0.18 for o in others):
                        continue
                    key = (round(c["start"], 2), round(c["end"], 2))
                    if key in seen:
                        continue
                    seen.add(key)
                    c = dict(c); c["verified"] = True; c["verified_primary"] = True; c["recovered"] = False
                    c["chunk"] = target.get("chunk", 0); c["verified_by"] = "faster-whisper-large-v3"
                    c["primary_repaired"] = True
                    accepted.append(c)
            if accepted:
                replacements[id(target)] = accepted
            elif te - ts > float(prof.get("max_segment_seconds", 8.0)) * 2.0:
                # 超长且只识别出几个字的无词时间段，属于不可信错位段：丢弃，交给后续 VAD 漏句补识别重建
                replacements[id(target)] = []
            else:
                target["verified_primary"] = True
            continue
        # 有词级时间的普通异常段（原逻辑）
        overlaps = [(a, b) for a, b in ivs if _overlap_s(a, b, ts - 0.15, te + 0.15) > 0.12]
        if overlaps:
            vs = min(a for a, _ in overlaps); ve = max(b for _, b in overlaps)
        else:
            vs = max(0.0, ts - 0.25); ve = min(float(total_dur), te + 0.25)
        ws = max(0.0, vs - 2.0); we = min(float(total_dur), ve + 0.55)
        for a, b in ivs:
            if a > ve + 0.1 and a < we:
                we = max(vs + 0.3, a - 0.12)
        cands = _run_window_large_v3(verifier, audio, ws, we, total_dur)
        for c in cands:
            mid = 0.5 * (c["start"] + c["end"])
            if not (vs - 0.35 <= mid <= ve + 0.35):
                continue
            if _overlap_s(c["start"], c["end"], vs - 0.1, ve + 0.1) < 0.12:
                continue
            if any(_overlap_s(c["start"], c["end"], float(o.get("start", 0)), float(o.get("end", 0))) > 0.18 for o in others):
                continue
            c = dict(c); c["verified"] = True; c["verified_primary"] = True; c["recovered"] = False
            c["chunk"] = target.get("chunk", 0); c["verified_by"] = "faster-whisper-large-v3"
            accepted.append(c)
        if accepted:
            replacements[id(target)] = accepted
        else:
            target["verified_primary"] = True
    if replacements:
        rebuilt: list[dict] = []
        for seg in segments:
            if id(seg) in replacements:
                rebuilt.extend(replacements[id(seg)])
            else:
                rebuilt.append(seg)
        segments[:] = rebuilt
    segments.sort(key=lambda s: (float(s.get("start", 0.0)), float(s.get("end", 0.0))))
    return segments


def _uncovered_speech_regions(segments: list[dict], speech_intervals: list[tuple[float, float]], min_gap: float = 0.65) -> list[tuple[float, float]]:
    """返回 VAD 检测到真实语音、但当前所有识别段都没有覆盖的区间（漏句候选）。"""
    if not speech_intervals:
        return []
    spans = sorted((max(0.0, float(s.get("start", 0.0))), float(s.get("end", 0.0))) for s in segments if float(s.get("end", 0.0)) > float(s.get("start", 0.0)))
    out: list[tuple[float, float]] = []
    for a, b in speech_intervals:
        cur = a
        for s, e in spans:
            if e <= cur:
                continue
            if s >= b:
                break
            if s > cur:
                if s - cur >= min_gap:
                    out.append((round(cur, 3), round(s, 3)))
            cur = max(cur, e)
            if cur >= b:
                break
        if b - cur >= min_gap:
            out.append((round(cur, 3), round(b, 3)))
    return sorted(out)


def _recover_missed_speech_with_large_v3(segments: list[dict], audio: np.ndarray, total_dur: float, verifier,
                                           speech_intervals: list[tuple[float, float]]) -> list[dict]:
    """对 VAD 发现有持续语音但 ASR 三通道都没转录到的区间（漏句）用 large-v3 补识别。"""
    if verifier is None or not speech_intervals or not segments:
        return segments
    gaps = _uncovered_speech_regions(segments, speech_intervals)
    # 不再只补前 32 个区间（实测漏识别 161 个 VAD 区间、仅补 32 个会导致大量台词缺失）；全部补识别
    for a, b in gaps:
        if b - a < 0.65:
            continue
        ws = max(0.0, a - 0.25); we = min(float(total_dur), b + 0.35)
        for va, vb in speech_intervals:
            if va > b + 2.0:
                we = min(we, va - 0.12); break
        cands = _run_window_large_v3(verifier, audio, ws, we, total_dur)
        for c in cands:
            mid = 0.5 * (c["start"] + c["end"])
            if not (a - 0.3 <= mid <= b + 0.3):
                continue
            if _overlap_s(c["start"], c["end"], a - 0.12, b + 0.12) < 0.12:
                continue
            if any(_overlap_s(c["start"], c["end"], float(o.get("start", 0)), float(o.get("end", 0))) > 0.18 for o in segments):
                continue
            # 沿用时间上最近的 segment 的 chunk 编号，便于分块缓存回写
            near = min(segments, key=lambda o: abs(0.5 * (float(o.get("start", 0)) + float(o.get("end", 0))) - mid)) if segments else None
            c = dict(c); c["verified"] = True; c["verified_primary"] = True; c["recovered"] = True
            c["missed_recovered"] = True; c["chunk"] = int(near.get("chunk", 0)) if near else 0
            c["verified_by"] = "faster-whisper-large-v3"
            segments.append(c)
    segments.sort(key=lambda s: (float(s.get("start", 0.0)), float(s.get("end", 0.0))))
    return segments


def _run_isolated_large_v3_verify(wav_path: str, work_dir: str | Path, segments: list[dict], profile: dict,
                                  speech_intervals: list[tuple[float, float]], total_dur: float) -> bool:
    """在全新 Python 进程中单独加载 large-v3 做复听。

    避免 CTranslate2/cuDNN 在同一进程卸载主模型后重新加载不同模型时触发
    0xC0000409 原生崩溃；子进程成功写出 result.json 后直接退出，由系统回收 CUDA 上下文。
    子进程失败时返回 False，主识别结果保持不变。
    """
    job_dir = Path(work_dir) / "asr_verify_subprocess"
    if job_dir.exists():
        shutil.rmtree(job_dir, ignore_errors=True)
    job_dir.mkdir(parents=True, exist_ok=True)
    try:
        (job_dir / "segments.json").write_text(json.dumps(segments, ensure_ascii=False), encoding="utf-8")
        (job_dir / "profile.json").write_text(json.dumps(profile or {}, ensure_ascii=False), encoding="utf-8")
        job = {"wav_path": str(wav_path), "segments": "segments.json", "profile": "profile.json",
               "output": "result.json", "total_dur": float(total_dur),
               "speech_intervals": [list(x) for x in (speech_intervals or [])]}
        (job_dir / "job.json").write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
        script = Path(__file__).resolve().with_name("asr_verifier.py")
        env = os.environ.copy()
        env.setdefault("PYTHONUTF8", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run([sys.executable, "-u", str(script), str(job_dir)], cwd=str(Path(__file__).resolve().parents[1]),
                              env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=creationflags)
        out_path = job_dir / "result.json"
        if out_path.exists():
            data = json.loads(out_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("segments"), list):
                segments[:] = data["segments"]
                if proc.returncode != 0:
                    print(f"[asr] 复听子进程退出代码 {proc.returncode}，但结果已完整落盘，已采用复听结果", file=sys.stderr, flush=True)
                return True
        err_tail = (proc.stderr or "").strip()[-1200:]
        print(f"[asr] 大模型复听子进程失败（代码 {proc.returncode}），已保留主识别结果。{err_tail}", file=sys.stderr, flush=True)
        return False
    finally:
        shutil.rmtree(job_dir, ignore_errors=True)


def transcribe_to_checkpoints(wav_path: str, work_dir: str | Path, model_id: str, preset: dict,
                              progress_cb: Optional[Callable[[float, dict], None]] = None,
                              cancel_check: Optional[Callable[[], bool]] = None,
                              parallel_workers: int = 1) -> list[dict]:
    """识别整个音频，每块结果落盘到 work_dir/asr/chunk_XXX.json；已存在的块直接复用。
    progress_cb(fraction_0_1, detail_dict)"""
    # 稳定优先：不要在同一个 CUDA 设备上并行加载多份 Whisper/CTranslate2 模型。
    # 部分 NVIDIA 新架构 + cuDNN9/cuBLAS12 组合下，4 路独立模型会触发 0xC0000409 原生退出。
    parallel_workers = 1
    setup_runtime_dlls()
    if model_id not in ASR_MODELS:
        raise AsrError(f"未知的识别模型：{model_id}")
    model_dir = MODELS_DIR / ASR_MODELS[model_id]["dir"]
    if not (model_dir / "model.bin").exists():
        raise AsrError(f"找不到识别模型文件：{model_dir}")
    work_dir = Path(work_dir)
    asr_dir = work_dir / "asr"
    asr_dir.mkdir(parents=True, exist_ok=True)

    audio = load_audio_16k(wav_path)
    total_dur = len(audio) / float(SAMPLE_RATE)
    if total_dur < 0.2:
        raise AsrError("音频太短，无法识别")
    chunks = plan_chunks(audio)
    n_chunks = len(chunks)
    fast_mode = bool(preset.get("_fastMode"))
    profile = get_asr_profile(model_id)
    if fast_mode:
        # 极速模式：只跑主通道贪心识别，关闭二/三通道、复听、补漏等耗时质量增强；使用独立快速缓存版本
        profile = dict(profile)
        profile.update({"use_recovery": False, "recovery_greedy": False, "use_wild": False, "fallback_if_empty": False,
                        "verify_recovered": False, "repair_suspicious": False, "repair_no_word_segments": False,
                        "recover_missed": False})
        required_cache_version = 3
    else:
        required_cache_version = int(profile.get("cache_version", 4) or 4)
    cfg = {"word_timestamps": bool(ASR_MODELS[model_id]["word_timestamps"])}
    cfg.update(profile.get("decode") or {})
    if fast_mode:
        cfg.update({"beam_size": 1, "best_of": 1, "temperature": [0.0], "condition_on_previous_text": False})

    def report(frac: float, detail: str, **kw):
        if progress_cb:
            d = {"processed": round(frac * total_dur, 1), "duration": round(total_dur, 1), "detail": detail}
            d.update(kw)
            try:
                progress_cb(max(0.0, min(1.0, frac)), d)
            except Exception:
                pass

    # 已有缓存的块先统计
    cached: dict[int, list[dict]] = {}
    for i in range(n_chunks):
        p = asr_dir / f"chunk_{i:03d}.json"
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                # v3：主通道 + VAD 0.35 补识别 + 无 VAD 快速补识别；旧缓存不再复用
                if isinstance(data, dict) and int(data.get("version", 1) or 1) >= required_cache_version and isinstance(data.get("segments"), list):
                    cached[i] = data["segments"]
            except Exception:
                pass

    model = None
    pending = [i for i in range(n_chunks) if i not in cached]
    if pending and parallel_workers <= 1:
        report(0.0, "正在加载识别模型（首次会预热 GPU 内核）")
        try:
            from faster_whisper import WhisperModel
            model = WhisperModel(str(model_dir), device="cuda", compute_type="float16", cpu_threads=4, num_workers=1)
        except Exception as e:  # noqa: BLE001
            raise AsrError(f"无法在 GPU 上加载识别模型：{e}")

    all_segments: list[dict] = []

    def shifted_items(items: list[dict], i: int, start: float) -> list[dict]:
        out: list[dict] = []
        for seg in items:
            seg = dict(seg)
            seg["start"] = round(max(0.0, seg["start"] + start), 3)
            seg["end"] = round(max(seg["start"] + 0.03, min(total_dur + 0.1, seg["end"] + start)), 3)
            words = []
            for w in seg.get("words") or []:
                w = dict(w)
                w["start"] = round(max(0.0, w["start"] + start), 3)
                w["end"] = round(max(w["start"] + 0.01, min(total_dur + 0.2, w["end"] + start)), 3)
                words.append(w)
            seg["words"] = words
            seg["chunk"] = i
            out.append(seg)
        return out

    def transcribe_one(m, i: int, start: float, end: float, seg_cb=None) -> list[dict]:
        a0 = int(round(start * SAMPLE_RATE)); a1 = int(round(end * SAMPLE_RATE))
        piece = np.ascontiguousarray(audio[a0:a1])
        t0 = time.time()
        raw = _transcribe_chunk(m, piece, cfg, seg_cb, cancel_check, vad_filter=True, vad_threshold=0.5)
        primary_segs = shifted_items(raw, i, start)
        extra_segs: list[dict] = []
        wild_segs: list[dict] = []
        fallback_if_empty = bool(profile.get("fallback_if_empty", False))
        if fallback_if_empty and not primary_segs and not profile.get("use_recovery", True) and not profile.get("use_wild", True):
            # Large-v3 快速高精度方案：正常块只跑主通道；如果整块主通道被 VAD 过滤/没有任何结果，
            # 才自动用同一模型做 VAD 0.35 兜底，必要时再无 VAD 贪心兜底，避免轻声片段整块丢失。
            try:
                extra_raw = _transcribe_chunk(m, piece, cfg, None, cancel_check, vad_filter=True, vad_threshold=0.35, greedy=bool(profile.get("recovery_greedy", False)))
                extra_segs = shifted_items(extra_raw, i, start)
            except CancelledError:
                raise
            except Exception:
                extra_segs = []
            merged = _merge_recovery_segments(primary_segs, extra_segs)
            if not merged:
                try:
                    wild_raw = _transcribe_chunk(m, piece, cfg, None, cancel_check, vad_filter=False, greedy=True)
                    wild_segs = shifted_items(wild_raw, i, start)
                except CancelledError:
                    raise
                except Exception:
                    wild_segs = []
            segs = _merge_recovery_segments(merged, wild_segs)
        else:
            if profile.get("use_recovery", True):
                try:
                    extra_raw = _transcribe_chunk(m, piece, cfg, None, cancel_check, vad_filter=True, vad_threshold=0.35, greedy=bool(profile.get("recovery_greedy", False)))
                    extra_segs = shifted_items(extra_raw, i, start)
                except CancelledError:
                    raise
                except Exception:
                    extra_segs = []
            merged = _merge_recovery_segments(primary_segs, extra_segs)
            if profile.get("use_wild", True):
                try:
                    wild_raw = _transcribe_chunk(m, piece, cfg, None, cancel_check, vad_filter=False, greedy=True)
                    wild_segs = shifted_items(wild_raw, i, start)
                except CancelledError:
                    raise
                except Exception:
                    wild_segs = []
            segs = _merge_recovery_segments(merged, wild_segs)
        payload = {"version": required_cache_version, "chunk": i, "start": round(start, 3), "end": round(end, 3),
                   "model": model_id, "model_profile": profile.get("name", model_id), "elapsed": round(time.time() - t0, 2),
                   "primary_count": len(primary_segs), "recovered_count": sum(1 for s in segs if s.get("recovered")),
                   "segments": segs}
        tmp = asr_dir / f"chunk_{i:03d}.json.tmp"
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, asr_dir / f"chunk_{i:03d}.json")
        return segs

    try:
        if pending and parallel_workers > 1:
            # 主识别分块并行：每个线程独立加载一份 WhisperModel（Kotoba 约 1.41GB 权重），
            # 按阶段独立预算选择并发；实际失败(显存不足)会逐档降低并行重试剩余块，直到串行。
            import threading
            from concurrent.futures import ThreadPoolExecutor, as_completed
            workers = max(1, min(4, int(parallel_workers), len(pending)))
            lock = threading.Lock()
            done_count = [len(cached)]
            errors: list[Exception] = []
            report(0.0, f"ASR 分块并行识别×{workers}（独立实例 {workers} 份 Kotoba）")

            def run_pass(indices: list[int], nworkers: int) -> dict[int, list[dict]]:
                results: dict[int, list[dict]] = {}
                buckets = [indices[k::nworkers] for k in range(nworkers)]
                errors.clear()
                def worker(bucket: list[int]):
                    if cancel_check and cancel_check():
                        raise CancelledError("用户取消")
                    from faster_whisper import WhisperModel
                    m = None
                    try:
                        m = WhisperModel(str(model_dir), device="cuda", compute_type="float16", cpu_threads=4, num_workers=1)
                        for i in bucket:
                            if cancel_check and cancel_check():
                                raise CancelledError("用户取消")
                            segs = transcribe_one(m, i, chunks[i][0], chunks[i][1], None)
                            with lock:
                                results[i] = segs
                                cached[i] = segs
                                done_count[0] += 1
                                report(min(1.0, done_count[0] / max(1, n_chunks)),
                                       f"识别完成 {done_count[0]}/{n_chunks} 块（并行×{nworkers}）")
                    except CancelledError:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        with lock:
                            errors.append(exc)
                    finally:
                        if m is not None:
                            try:
                                del m
                            except Exception:
                                pass
                            gc.collect()
                with ThreadPoolExecutor(max_workers=max(1, len(buckets)), thread_name_prefix="asr") as ex:
                    futs = [ex.submit(worker, b) for b in buckets if b]
                    for f in as_completed(futs):
                        f.result()
                return results

            remaining = list(pending)
            active = workers
            while remaining and active >= 1:
                try:
                    results = run_pass(remaining, active)
                except CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    results = {}
                    errors.append(exc)
                failed = [i for i in remaining if i not in results]
                if not failed:
                    remaining = []
                    break
                remaining = failed
                if active > 1:
                    active -= 1
                    report(min(1.0, done_count[0] / max(1, n_chunks)),
                           f"ASR 并行资源不足，自动降为并行×{active} 重试剩余 {len(remaining)} 块")
                else:
                    raise AsrError(f"识别失败：{errors[-1] if errors else '未知错误'}")
            report(1.0, f"ASR 并行识别完成（最终并行×{active}）")
        else:
            # 顺序识别（未开启并行 / 只请求 1 路 / 全部命中缓存）
            for i, (start, end) in enumerate(chunks):
                if cancel_check and cancel_check():
                    raise CancelledError("用户取消")
                base_frac = i / n_chunks
                span = 1.0 / n_chunks
                if i in cached:
                    report((i + 1) / n_chunks, f"复用第 {i + 1}/{n_chunks} 块缓存")
                    continue
                if model is None:
                    from faster_whisper import WhisperModel
                    model = WhisperModel(str(model_dir), device="cuda", compute_type="float16", cpu_threads=4, num_workers=1)
                report(base_frac, f"识别第 {i + 1}/{n_chunks} 块 · {int(start // 60):02d}:{int(start % 60):02d} 起")
                def seg_cb(p: float, _i=i, _base=base_frac, _span=span, _start=start, _end=end, _n=n_chunks):
                    report(_base + _span * max(0.0, min(1.0, p * ((_end - _start) / total_dur) * _n)),
                           f"识别第 {_i + 1}/{_n} 块 · 本块 {int(p * 100)}%")
                segs = transcribe_one(model, i, start, end, seg_cb)
                cached[i] = segs
                report((i + 1) / n_chunks, f"第 {i + 1}/{n_chunks} 块识别完成")

        # 按块序汇总（并行完成顺序无关）
        for i in range(n_chunks):
            segs = cached.get(i) or []
            for s in segs:
                s["chunk"] = i
                all_segments.append(s)

        # 大模型复听阶段（需要时加载 large-v3）：
        #  1) 主通道词时间异常段（如句首首词、其余词跳到十几秒后）在 VAD 语音区间重听并替换；
        #  2) 补识别 recovered 片段上下文复听；
        #  3) VAD 发现持续语音但所有识别通道都漏掉的区间 → 大模型补识别（漏句回收）。
        if fast_mode:
            speech_intervals = []
            need_rec = False; need_primary = False; missed = []
        else:
            speech_intervals = _get_silero_vad_intervals(audio)
            need_rec = any(s.get("recovered") and not s.get("verified") for s in all_segments)
            need_primary = bool(profile.get("repair_suspicious", True)) and any(_segment_needs_repair(s, profile) for s in all_segments)
            missed = _uncovered_speech_regions(all_segments, speech_intervals) if speech_intervals else []
        if need_rec or need_primary or missed:
            verifier_id = "faster-whisper-large-v3"
            n_rec = sum(1 for s in all_segments if s.get("recovered") and not s.get("verified"))
            n_sus = sum(1 for s in all_segments if _segment_needs_repair(s, profile))
            if model_id == verifier_id:
                # 主模型本来就是 large-v3：同进程复用或加载同一个模型，不存在跨模型切换。
                vmodel = None; owns_vmodel = False
                try:
                    from faster_whisper import WhisperModel
                    if model is not None:
                        vmodel = model
                    else:
                        vmodel = WhisperModel(str(MODELS_DIR / ASR_MODELS[verifier_id]["dir"]), device="cuda",
                                              compute_type="float16", cpu_threads=4, num_workers=1)
                        owns_vmodel = True
                    report(max(0.0, (n_chunks - 0.03) / max(1, n_chunks)),
                           f"大模型复听：异常主段 {n_sus} · 补识别 {n_rec} · 漏句区段 {len(missed)}（核对同音字与上下文）")
                    if n_sus:
                        _verify_suspicious_primary_with_large_v3(all_segments, audio, total_dur, vmodel, speech_intervals, profile)
                    if profile.get("verify_recovered", True):
                        _verify_recovered_with_large_v3(all_segments, audio, total_dur, vmodel, {"word_timestamps": True})
                    if profile.get("recover_missed", True) and speech_intervals:
                        _recover_missed_speech_with_large_v3(all_segments, audio, total_dur, vmodel, speech_intervals)
                except CancelledError:
                    raise
                except Exception:
                    pass
                finally:
                    if owns_vmodel and vmodel is not None:
                        try: del vmodel
                        except Exception: pass
                        gc.collect()
            else:
                # 主模型为 turbo/kotoba：先释放主模型，再把 large-v3 复听放到独立进程执行；
                # 原生库上下文不会在同一进程中反复创建/析构，失败也不影响已落盘的主识别结果。
                if model is not None:
                    try: del model
                    except Exception: pass
                    model = None
                    gc.collect()
                report(max(0.0, (n_chunks - 0.03) / max(1, n_chunks)),
                       f"大模型复听（独立进程）：异常主段 {n_sus} · 补识别 {n_rec} · 漏句区段 {len(missed)}（核对同音字与上下文）")
                try:
                    _run_isolated_large_v3_verify(wav_path, work_dir, all_segments, profile, speech_intervals, total_dur)
                except CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    print(f"[asr] 隔离复听不可用，已保留主识别结果：{exc}", file=sys.stderr, flush=True)
            # 把复听后的最终片段回写到各块缓存，便于断点复用
            try:
                by_chunk: dict[int, list[dict]] = {}
                for s in all_segments:
                    by_chunk.setdefault(int(s.get("chunk", -1)), []).append(s)
                for ci, sc in by_chunk.items():
                    if ci < 0 or ci >= n_chunks:
                        continue
                    pf = asr_dir / f"chunk_{ci:03d}.json"
                    if not pf.exists():
                        continue
                    try: data = json.loads(pf.read_text(encoding="utf-8"))
                    except Exception: continue
                    data["segments"] = sc
                    data["verified_count"] = sum(1 for s in sc if s.get("verified"))
                    data["version"] = max(required_cache_version, int(data.get("version", required_cache_version) or required_cache_version))
                    tmp = pf.with_suffix(".json.tmp")
                    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                    os.replace(tmp, pf)
            except Exception:
                pass
        all_segments = _split_segments_on_word_gaps(all_segments)
    finally:
        if model is not None:
            try:
                del model
            except Exception:
                pass
            gc.collect()
    all_segments.sort(key=lambda s: (float(s.get("start", 0)), float(s.get("end", 0))))
    return all_segments
