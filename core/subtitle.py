# -*- coding: utf-8 -*-
"""仓颉字幕 · 字幕切句、排版、样式与 ASS / SRT 导出"""
from __future__ import annotations

import os
import re
import math
from pathlib import Path
from typing import Iterable, Optional

SENT_END = "。！？!?…"
CLAUSE_PUNCT = "、，,；;：:"
STRONG_SPLIT = "，。！？；：、,.!?;:"
CLOSERS = "，。！？；：、）》」』】〕〉”’…,.!?;:)"
OPENERS = "（《「『【〔〈“‘("
TRAILING_STRIP = " \t\u3000"


class SubtitleError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# 文本度量与规范化
# ---------------------------------------------------------------------------
def visual_width(text: str) -> float:
    """以全角字宽为 1 的显示宽度估算（用于折行）。"""
    w = 0.0
    for ch in text:
        if ch in "\r\n":
            continue
        if ch == " " or ch == "\u3000":
            w += 0.35
        elif ord(ch) < 128:
            w += 0.58
        else:
            w += 1.0
    return w


def char_count(text: str) -> int:
    """阅读速度统计：去掉空白后的字符数（含标点）。"""
    return len(re.sub(r"\s+", "", text or ""))


def normalize_zh(text: str) -> str:
    t = (text or "").replace("\r", "\n").strip()
    t = re.sub(r"<<<\s*\d+\s*>>>", "", t)
    t = re.sub(r"\s+", " ", t)
    # 去掉中日文字符之间多余的空格
    cjk = r"\u3000-\u30ff\u3400-\u9fff\uff00-\uffef"
    t = re.sub(rf"(?<=[{cjk}])\s+(?=[{cjk}])", "", t)
    t = re.sub(r"\s+([，。！？；：、）》」』】〉”’])", r"\1", t)
    t = re.sub(r"([（《「『【〈“‘])\s+", r"\1", t)
    t = re.sub(r"\s{2,}", " ", t)
    return t.strip()


def normalize_ja(text: str) -> str:
    t = (text or "").strip()
    t = re.sub(r"[ \t]+", " ", t)
    return t


# ---------------------------------------------------------------------------
# 日语 ASR 结果 → 初稿日语字幕条（带时间）
# ---------------------------------------------------------------------------
def _words_to_tokens(segments: list[dict], word_ts: bool) -> list[dict]:
    tokens: list[dict] = []
    for si, seg in enumerate(segments):
        seg_start = float(seg.get("start", 0.0))
        seg_end = float(seg.get("end", seg_start + 0.1))
        if seg_end <= seg_start:
            seg_end = seg_start + 0.1
        words = seg.get("words") if word_ts else None
        seg_tokens: list[dict] = []
        if words:
            for w in words:
                txt = w.get("word", w.get("text", "")) or ""
                if txt == "":
                    continue
                st = float(w.get("start", seg_start))
                en = float(w.get("end", st + 0.04))
                en = max(en, st + 0.01)
                seg_tokens.append({"text": txt, "start": st, "end": en, "prob": float(w.get("probability", 1.0)), "seg": si})
        if not seg_tokens:
            # 没有词级时间（如 Kotoba）：按字符占比近似分配，再在排版阶段按标点/静音拆分
            txt = (seg.get("text") or "").strip()
            if not txt:
                continue
            chars = list(txt)
            total = max(1, len(chars))
            for i, ch in enumerate(chars):
                st = seg_start + (seg_end - seg_start) * i / total
                en = seg_start + (seg_end - seg_start) * (i + 1) / total
                seg_tokens.append({"text": ch, "start": st, "end": en, "prob": 1.0, "seg": si})
        # 保证段内时间单调递增
        prev_end = seg_start
        for k, t in enumerate(seg_tokens):
            t["start"] = max(prev_end, min(seg_end, t["start"]))
            t["end"] = max(t["start"] + 0.005, min(seg_end + 0.4, t["end"]))
            prev_end = t["start"]
            if k == len(seg_tokens) - 1:
                t["seg_end"] = True
        tokens.extend(seg_tokens)
    return tokens


def _join_tokens(tokens: list[dict]) -> str:
    return normalize_ja("".join(t["text"] for t in tokens))


def _jp_len(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))


def build_draft_cues(raw_segments: list[dict], preset: dict, word_ts: bool = True) -> list[dict]:
    """把 Whisper 的原始分段/词级时间戳整理成适合翻译的日语字幕条（不重叠、粒度适中）。"""
    tokens = _words_to_tokens(raw_segments, word_ts)
    if not tokens:
        return []
    max_chars = int(preset.get("maxChars") or 16)
    max_lines = int(preset.get("maxLines") or 2)
    min_dur = float(preset.get("minDuration") or 0.8)
    # 日语初稿保持「整句」粒度：翻译整句才能保留语气与语法，中文的换行/拆条在排版阶段完成
    draft_limit = max(34, min(64, int(round(max_chars * max_lines * 1.35))))  # 默认 43 字
    draft_max_dur = 11.0

    # 1) 先按句末标点 / 长停顿 / 段落切成整句
    groups: list[list[dict]] = []
    cur: list[dict] = []
    cur_len = 0
    for i, tok in enumerate(tokens):
        cur.append(tok)
        cur_len += _jp_len(tok["text"])
        nxt = tokens[i + 1] if i + 1 < len(tokens) else None
        gap = (nxt["start"] - tok["end"]) if nxt else 1e9
        txt = tok["text"].strip()
        end_sentence = bool(txt) and txt[-1] in SENT_END
        para = gap >= 1.05 or (tok.get("seg_end") and gap >= 0.45)
        mega = cur_len >= draft_limit * 1.8 or (tok["end"] - cur[0]["start"]) >= draft_max_dur * 1.6
        if end_sentence or para or mega or nxt is None:
            groups.append(cur)
            cur = []
            cur_len = 0
    if cur:
        groups.append(cur)

    # 2) 超长/超时的句子：优先在逗号处断开；没有标点则在停顿处断开；再退化为词边界
    pieces: list[dict] = []
    queue = list(groups)
    guard = 0
    while queue and guard < 800:
        guard += 1
        g = queue.pop(0)
        text = _join_tokens(g)
        n = _jp_len(text)
        dur = float(g[-1]["end"]) - float(g[0]["start"])
        if not text:
            continue
        if n <= draft_limit and dur <= draft_max_dur:
            pieces.append({"start": float(g[0]["start"]), "end": float(g[-1]["end"]), "ja": text, "flags": []})
            continue
        if len(g) < 2:
            pieces.append({"start": float(g[0]["start"]), "end": float(g[-1]["end"]), "ja": text, "flags": []})
            continue
        prefix: list[int] = []
        acc = 0
        for tok in g:
            acc += _jp_len(tok["text"])
            prefix.append(acc)
        total = prefix[-1]
        split_at = None
        best_cost = 1e9
        # 2.1 标点处（不切在句首）
        for k in range(1, len(g)):
            last = g[k - 1]["text"].strip()
            last_ch = last[-1] if last else ""
            if last_ch not in CLAUSE_PUNCT and last_ch not in SENT_END:
                continue
            wl = prefix[k - 1]; wr = total - wl
            if wl < 4 or wr < 4:
                continue
            cost = abs(wl - wr)
            if cost < best_cost:
                best_cost = cost; split_at = k
        # 2.2 停顿处
        if split_at is None:
            for k in range(1, len(g)):
                gap = float(g[k]["start"]) - float(g[k - 1]["end"])
                if gap < 0.16:
                    continue
                wl = prefix[k - 1]; wr = total - wl
                if wl < 4 or wr < 4:
                    continue
                cost = abs(wl - wr) - min(2.0, gap * 2.0)
                if cost < best_cost:
                    best_cost = cost; split_at = k
        # 2.3 词边界（尽量靠近中间）
        if split_at is None:
            for k in range(1, len(g)):
                wl = prefix[k - 1]; wr = total - wl
                if wl < 4 or wr < 4:
                    continue
                cost = abs(wl - wr)
                if cost < best_cost:
                    best_cost = cost; split_at = k
        if split_at is None or split_at <= 0 or split_at >= len(g):
            pieces.append({"start": float(g[0]["start"]), "end": float(g[-1]["end"]), "ja": text, "flags": []})
            continue
        queue.insert(0, g[split_at:])
        queue.insert(0, g[:split_at])

    # 3) 合并极短的碎片（如语气词单独成条）
    merged: list[dict] = []
    for p in pieces:
        if merged:
            prev = merged[-1]
            gap = p["start"] - prev["end"]
            combined_len = _jp_len(prev["ja"]) + _jp_len(p["ja"])
            combined_dur = p["end"] - prev["start"]
            prev_dur = prev["end"] - prev["start"]
            p_dur = p["end"] - p["start"]
            if (prev_dur < 0.5 or _jp_len(prev["ja"]) <= 2) and gap < 0.35 and combined_len <= draft_limit * 1.05 and combined_dur <= draft_max_dur:
                prev["ja"] = normalize_ja(prev["ja"] + p["ja"])
                prev["end"] = p["end"]
                continue
            if (p_dur < 0.5 or _jp_len(p["ja"]) <= 3) and gap < 1.15 and combined_len <= draft_limit * 1.05 and combined_dur <= draft_max_dur + 1.5:
                prev["ja"] = normalize_ja(prev["ja"] + p["ja"])
                prev["end"] = p["end"]
                continue
        merged.append(p)

    # 4) 基础时间修正：最短 0.25s，向下一条对齐不重叠；不足最短显示时长时先延长一点点供后续排版使用
    min_dur = float(preset.get("minDuration") or 0.8)
    for i, c in enumerate(merged):
        next_start = merged[i + 1]["start"] if i + 1 < len(merged) else None
        if next_start is not None and c["end"] > next_start - 0.03:
            c["end"] = max(c["start"] + 0.05, next_start - 0.03)
        target = min(c["start"] + min(min_dur, 0.9), (next_start - 0.03) if next_start is not None else c["start"] + 1.2)
        if c["end"] < target:
            c["end"] = target
        c["start"] = round(c["start"], 3)
        c["end"] = round(max(c["end"], c["start"] + 0.05), 3)
    # 去掉完全重复的相邻幻觉（Whisper 偶发循环）
    cleaned: list[dict] = []
    for c in merged:
        if cleaned and cleaned[-1]["ja"] == c["ja"] and (c["start"] - cleaned[-1]["end"]) < 0.8:
            cleaned[-1]["end"] = c["end"]
            continue
        cleaned.append(c)
    return cleaned


# ---------------------------------------------------------------------------
# 整句翻译单元：保留 Whisper 原始整句，供模型整句翻译；中文拆条交给排版阶段
# ---------------------------------------------------------------------------
def _estimate_speech_cap(ja: str) -> float:
    """说话时长上限（很宽松）：用于防止 Whisper 段末尾长静音/音乐/场景声导致字幕停留几十秒。
    按日文实字数量估算：3.2 字/秒（很慢语速）+ 1 秒余量，至少 2 秒。"""
    n = sum(1 for ch in re.sub(r"\s+", "", ja or "")
            if ch not in "、。！？!?,.…~〜ー「」『』（）()・")
    return max(2.0, n / 3.2 + 1.0)


# 只并回前句的句尾助词（不是独立语气词；独立语气词如 あ/ああ/え/ええ/うん/はあ/ねえ/おい/ほら 等一律单独翻译）
_TAIL_PARTICLES = {
    "ね", "よ", "な", "か", "の", "わ", "ぞ", "ぜ", "さ", "かな", "かなあ", "よね", "のね",
    "じゃん", "でしょ", "でしょう", "だよ", "だね", "わよ", "もん", "かしら", "っけ",
}


def _is_tail_particle(ja: str) -> bool:
    core = re.sub(r"[\s。、．，！？!?.,…‥〜~ーっッ」』）)\]】]+", "", normalize_ja(ja or ""))
    return bool(core) and core in _TAIL_PARTICLES


def _uniform_char_tokens(start: float, end: float, ja: str) -> list[dict]:
    """按日语原文非空白字符均匀生成词级时间（用于词时间戳异常/缺失时的可靠兜底）。"""
    chars = [ch for ch in (ja or "") if not ch.isspace()]
    if not chars:
        return []
    start = float(start); end = max(start + 0.05, float(end))
    n = max(1, len(chars)); dur = end - start
    return [{"text": ch, "start": round(start + dur * i / n, 3), "end": round(start + dur * (i + 1) / n, 3)}
            for i, ch in enumerate(chars)]


def _tokens_reliable_for_bounds(tokens: list[dict], start: float, end: float, ja: str = "") -> bool:
    """判断 ASR 词级时间是否可信：必须在单元范围内、无明显内部大空洞/重叠/倒序，且词时间跨度符合文本长度。
    Whisper 有时会把下一句的词时间挂在本句后面（如首词在本句、其余词在十几秒后），或词时间塌缩成几十毫秒，
    或复听片段词时间是窗口相对时间；这类数据不能直接用于拆条，否则尾部会被压成 0.04 秒。"""
    if not tokens:
        return False
    last_end = float(start) - 1.0
    first_start = None
    try:
        for t in tokens:
            ts = float(t.get("start")); te = float(t.get("end"))
            if not (ts == ts and te == te):  # NaN
                return False
            if ts < float(start) - 0.35 or te > float(end) + 0.40:
                return False
            if first_start is None:
                first_start = ts
            if ts - last_end > 1.8:      # 单句内部出现 >1.8s 的大空洞：极可能是跨句错位词时间
                return False
            if ts + 0.03 < last_end - 1.2:  # 严重倒序/重叠
                return False
            last_end = max(last_end, te)
    except Exception:
        return False
    if first_start is None:
        return False
    # 词时间只覆盖句首一小段、尾部大段空白（或反之），也视为不可靠
    if first_start - float(start) > 1.2 or float(end) - last_end > 2.2:
        return False
    # 全部词时间挤在极短区间内（例如复听相对时间被当成绝对时间后全部夹到句首）：不符合正常语速，判为不可靠
    span = max(0.0, last_end - first_start)
    n = len(re.sub(r"\s+", "", ja or ""))
    if n >= 2 and span < max(0.06, min(0.35, n / 35.0)):
        return False
    return True


def _normalize_unit_tokens(u: dict) -> dict:
    """在单元最终起止时间内校验/规范化 tokens：可信则夹紧边缘并保持单调；不可信则重建均匀字符时间。"""
    start = float(u.get("start", 0.0)); end = max(start + 0.05, float(u.get("end", start + 0.1)))
    tokens = u.get("tokens") or []
    if not _tokens_reliable_for_bounds(tokens, start, end, u.get("ja") or ""):
        u["tokens"] = _uniform_char_tokens(start, end, u.get("ja") or "")
        u["_tokens_uniform"] = True
        return u
    # 保持“这是重建的均匀时间”的标记（重复调用 normalize 不能把它误当成真实 ASR 词时间）
    u["_tokens_uniform"] = bool(u.get("_tokens_uniform"))
    last = start
    fixed: list[dict] = []
    for t in tokens:
        try:
            ts = float(t.get("start")); te = float(t.get("end"))
        except Exception:
            continue
        ts = max(start, min(end - 0.01, max(last, ts)))
        te = max(ts + 0.01, min(end, max(ts + 0.01, te)))
        nt = dict(t); nt["start"] = round(ts, 3); nt["end"] = round(te, 3)
        fixed.append(nt); last = te
    u["tokens"] = fixed if fixed else _uniform_char_tokens(start, end, u.get("ja") or "")
    return u


def get_vad_speech_intervals(audio_samples, sr: int = 16000, threshold: float = 0.35) -> list[tuple[float, float]]:
    """用 faster-whisper 自带的 Silero VAD 获得全局语音活动区间（秒），作为时间轴主依据。
    失败/无语音时返回 []；调用方应回退到词级时间/能量精修。"""
    try:
        import numpy as np
        from faster_whisper.vad import get_speech_timestamps, VadOptions
        audio = np.asarray(audio_samples)
        if audio.size == 0:
            return []
        if audio.dtype.kind in "iu":
            audio = audio.astype("float32") / 32768.0
        else:
            audio = audio.astype("float32")
        opts = VadOptions(threshold=threshold, neg_threshold=max(0.01, threshold - 0.10),
                          min_speech_duration_ms=120, max_speech_duration_s=30.0,
                          min_silence_duration_ms=300, speech_pad_ms=80)
        rows = get_speech_timestamps(audio, opts, sampling_rate=int(sr))
        intervals: list[tuple[float, float]] = []
        for r in rows or []:
            try:
                a = round(float(r["start"]) / float(sr), 3); b = round(float(r["end"]) / float(sr), 3)
            except Exception:
                continue
            if b > a + 0.05:
                intervals.append((max(0.0, a), b))
        intervals.sort()
        return intervals
    except Exception:
        return []


def _vad_overlap_seconds(a: float, b: float, speech_intervals: Optional[list[tuple[float, float]]]) -> float:
    """[a,b] 与 VAD 语音区间的重叠秒数（用于防止把真实语音裁掉）。"""
    if not speech_intervals or b <= a:
        return 0.0
    total = 0.0
    for x, y in speech_intervals:
        if y <= a:
            continue
        if x >= b:
            break
        total += max(0.0, min(b, float(y)) - max(a, float(x)))
    return total


def _snap_range_to_vad(start: float, end: float, speech_intervals: list[tuple[float, float]],
                       max_gap_snap: float = 3.0) -> tuple[float, float]:
    """以 VAD 语音活动区间为主修正一个识别段的起止：
    - 边界落在语音内部：只在距语音区域边缘 <=0.35s 时贴齐边缘（连续语音被多个 ASR 段切分时不会把每段都扩成整块）；
    - 边界落在静音区：若同一识别段范围内已有语音，或静音距离 <=max_gap_snap，则贴到最近的真实语音边界；
    - 返回 (start,end) 保证单调且长度>0.15s。无语音区间重叠时返回原值。"""
    if not speech_intervals:
        return start, end
    ns = float(start); ne = float(end)
    for a, b in speech_intervals:
        if a - 0.02 <= ns <= b + 0.02:
            if ns - a <= 0.35:
                ns = max(0.0, a)
            break
        if ns < a:
            # 起止粗范围里出现了真实语音：若起点在静音区，则优先以 VAD 语音起点为准（即使静音很长，
            # 对应 Whisper 把下一段语音的词时间错误挂在句首的场景）
            if a < ne - 0.15:
                ns = a
            break
    for a, b in reversed(speech_intervals):
        if a - 0.02 <= ne <= b + 0.02:
            if b - ne <= 0.35:
                ne = b
            break
        if ne > b:
            if b > ns + 0.15:
                ne = b
            break
    if ne < ns + 0.15:
        ne = ns + 0.15
    return round(max(0.0, ns), 3), round(ne, 3)


def _merge_kotoba_fragments(raw_segments: list[dict]) -> list[dict]:
    """Kotoba 专用：去重同起点碎片 + 合并被切碎的相邻短片段为完整句子单元（保留真实语音起止）。"""
    segs=[]
    for s in sorted(raw_segments, key=lambda x:(float(x.get('start',0)),float(x.get('end',0)))):
        txt=str(s.get('text') or '').strip()
        if not txt: continue
        c=dict(s); c['text']=txt; c['words']=list(s.get('words') or [])
        segs.append(c)
    # 去重：同起点，一个文本是另一个的前缀/子串，或很短且明显不完整，保留较完整的一条
    ded=[]
    for c in segs:
        if ded:
            p=ded[-1]; ps=float(p['start']); cs=float(c['start']); pd=float(p['end'])-ps; cd=float(c['end'])-cs
            if abs(cs-ps)<=0.12:
                pt=p['text']; ct=c['text']
                if ct in pt or pt in ct:
                    if len(ct)>len(pt) or (len(ct)==len(pt) and cd>pd): ded[-1]=c
                    continue
                if pd<=0.55 and len(pt)<=max(4,int(len(ct)*0.6)):
                    ded[-1]=c; continue
                if cd<=0.55 and len(ct)<=max(4,int(len(pt)*0.6)):
                    continue
                # 同一瞬间的超短重复识别（如 1650.40/1650.42/1650.44 三条“今日もカフェ…”幽灵段）：
                # 两条都极短且文本相似，只保留一条，避免排版成 0.03 秒重复字幕。
                if pd <= 0.6 and cd <= 0.6:
                    try:
                        from difflib import SequenceMatcher
                        if SequenceMatcher(None, pt, ct).ratio() >= 0.5:
                            if (cd > pd + 1e-3) or (abs(cd - pd) <= 1e-3 and len(ct) > len(pt)):
                                ded[-1] = c
                            continue
                    except Exception:
                        pass
        ded.append(c)
    # 合并相邻碎片：没有句末标点、句尾助词/短句未说完，或下句以接续词开头，且停顿很短
    merged=[]
    cont=re.compile(r'^(という|って|のは|のが|のを|ことで|こと|けど|けれど|から|ので|のに|なら|たら|ば|て|で|に|と|も|が|を|は)')
    for c in ded:
        if merged:
            p=merged[-1]; gap=float(c['start'])-float(p['end']); total=float(c['end'])-float(p['start'])
            pt=p['text']; ct=c['text']
            p_short=len(pt)<=8; p_incomplete=p_short or bool(re.search(r'[てでがをにはとものば]$',pt)) or pt.endswith(('だけ','こと','もの','感じ','ところ','ところが','けど','けれど','ので','のに','から','ながら'))
            cont_start=bool(cont.match(ct))
            sentence_end=bool(re.search(r'[。！？!?…」』）)]$',pt))
            max_gap=1.6 if p_incomplete and not sentence_end else 0.45
            if -0.2<=gap<=max_gap and total<=9.0 and len(pt)+len(ct)<=60 and (not sentence_end or cont_start) and (p_incomplete or cont_start):
                p['text']=pt+ct; p['end']=max(float(p['end']),float(c['end'])); p['words']=list(p.get('words') or [])+list(c.get('words') or [])
                continue
        merged.append(c)
    return merged


def build_translation_units(raw_segments: list[dict], word_ts: bool = True,
                            speech_intervals: Optional[list[tuple[float, float]]] = None,
                            merge_fragments: bool = False) -> list[dict]:
    """一个翻译单元 = 一段自然日语句子（Whisper segment，极短碎片并入相邻句）。
    时间范围优先按词级时间戳的首词开始/末词结束来定，并裁掉段末尾的长静音/背景音乐；
    再用宽松的说话时长估算做兜底上限，确保字幕显示时长匹配实际说话长度，而不是整段长度。"""
    if merge_fragments and raw_segments:
        raw_segments = _merge_kotoba_fragments(raw_segments)

    units: list[dict] = []
    for seg in raw_segments:
        text = normalize_ja(seg.get("text") or "")
        if not text:
            continue
        seg_start = float(seg.get("start", 0.0))
        seg_end = float(seg.get("end", seg_start + 0.1))
        if seg_end <= seg_start + 0.02:
            seg_end = seg_start + 0.15
        # 时间轴第一依据：Silero VAD 的全局语音活动区间。ASR 的词时间仅用于句内分配/辅助。
        vad_aligned = False
        if speech_intervals:
            try:
                _orig_start, _orig_end = seg_start, seg_end
                seg_start, seg_end = _snap_range_to_vad(seg_start, seg_end, speech_intervals)
                vad_aligned = (abs(seg_start - _orig_start) > 0.01 or abs(seg_end - _orig_end) > 0.01)
            except Exception:
                pass
        vad_preserve = bool(speech_intervals and _vad_overlap_seconds(seg_start, seg_end, speech_intervals) > 0.08)
        words = seg.get("words") if word_ts else None
        tokens: list[dict] = []
        if words:
            for w in words:
                wt = w.get("word", w.get("text", "")) or ""
                if not wt.strip():
                    continue
                st = float(w.get("start", seg_start)); en = float(w.get("end", st + 0.04))
                st = max(seg_start, st)
                en = min(max(seg_end, st + 0.15) + 0.35, max(en, st + 0.01))
                # 单个词的时间戳也可能被 Whisper 拉长（词后长停顿）——按词字数做非常宽松的上限
                nchar = len(re.sub(r"\s+", "", wt))
                word_cap = max(1.1, nchar * 0.9 + 0.6)
                if en - st > word_cap:
                    en = st + word_cap
                tokens.append({"text": wt, "start": st, "end": en})
        # 先校验原始词时间是否可用：跨句大空洞、全部塌缩在几十毫秒内（如窗口相对时间被当成绝对时间）都不可信；
        # 不可信时改用 ASR 段起止时间定位整句，后面再重建均匀字符时间，绝不拿坏 token 去推导过短的单元时长。
        if tokens and not _tokens_reliable_for_bounds(tokens, seg_start, seg_end + 0.35, text):
            # 已用 VAD 语音区间校准段边界时，直接以 VAD 范围为准并重建均匀字符时间（词时间仅辅助，不能覆盖 VAD 主轴）。
            # 没有 VAD 时保留旧的“稠密词时间簇”兜底，避免把字幕排在句首静音区。
            clusters: list[list[dict]] = []
            cur_cl: list[dict] = []
            for tk in tokens:
                if cur_cl and float(tk["start"]) - float(cur_cl[-1]["end"]) > 1.8:
                    clusters.append(cur_cl); cur_cl = []
                cur_cl.append(tk)
            if cur_cl: clusters.append(cur_cl)
            total_chars = sum(max(0, len(re.sub(r"\s+", "", str(t.get("text") or "")))) for t in tokens) or len(tokens)
            best_cl = max(clusters, key=lambda cl: sum(max(1, len(str(t.get("text") or "").strip())) for t in cl)) if clusters else []
            best_chars = sum(max(1, len(str(t.get("text") or "").strip())) for t in best_cl)
            if (not vad_aligned) and len(best_cl) >= 2 and best_chars >= 0.6 * total_chars and float(best_cl[0]["start"]) > seg_start + 1.0:
                c_start = max(seg_start, float(best_cl[0]["start"]) - 0.05)
                c_end = max(c_start + 0.15, min(seg_end + 0.35, float(best_cl[-1]["end"]) + 0.15))
                cap = _estimate_speech_cap(text)
                if c_end - c_start > cap:
                    c_end = c_start + cap
                c_start = round(c_start, 3); c_end = round(max(c_start + 0.15, c_end), 3)
                unit = {"start": c_start, "end": c_end, "ja": text, "flags": [], "tokens": _uniform_char_tokens(c_start, c_end, text)}
                unit["_tokens_uniform"] = True
                units.append(unit)
                continue
            tokens = []
        if tokens:
            # 说话时间 = 首词开始 → 末词结束，加极少量前后余量；不再使用可能包含长静音的 segment 末尾
            speech_start = max(seg_start, min(t["start"] for t in tokens) - 0.05)
            speech_end = max(t["end"] for t in tokens) + 0.15
            start = speech_start
            end = max(start + 0.15, min(seg_end + 0.35, speech_end))
        else:
            # 无词级时间：只能使用段起止；下面再用说话时长上限兜底
            start = seg_start
            end = seg_end
        # 仅当没有 VAD 语音证据（或该段完全不与任何 VAD 语音重叠）时，才用字数估算兜底裁剪；
        # 真实语音（含 Kotoba 多段停顿/慢语速/歌声）绝不能被字数上限截断——这是此前字幕提前消失的根因。
        if not vad_preserve:
            cap = _estimate_speech_cap(text)
            if end - start > cap:
                end = start + cap
        if end <= start + 0.02:
            end = start + 0.15
        rebuilt_tokens = False
        if not tokens:
            # 无词级时间：按字平均分布在（裁剪后的）句子范围内
            tokens = _uniform_char_tokens(start, end, text)
            rebuilt_tokens = True
        unit = {"start": start, "end": end, "ja": text, "flags": [], "tokens": tokens, "_vad_preserve": vad_preserve}
        if rebuilt_tokens:
            unit["_tokens_uniform"] = True   # 保留“按真实/VAD 区间重建”的标记，之后不要额外加拖尾
        # 校验词时间是否可信；若首/尾词被裁掉、内部跨句大空洞或时间尺度不对，则重建为均匀字符时间，
        # 不能再把大批超范围 token 简单夹到 end 上（否则拆条时后半句会被压成 0.04 秒）。
        _normalize_unit_tokens(unit)
        units.append(unit)

    # 只把真正的句尾助词（ね/よ/な…）并回前一句；短促的语气词/应答（啊、诶、嗯、喂、看…）
    # 以及短句一律保留为独立翻译单元，让翻译模型逐条翻译，避免语气词被吞掉或只变成标点。
    merged: list[dict] = []
    for u in units:
        if merged:
            prev = merged[-1]
            gap = u["start"] - prev["end"]
            tiny = _is_tail_particle(u["ja"])
            combined_dur = u["end"] - prev["start"]
            if tiny and gap < 0.9 and combined_dur <= 16.0 and _jp_len(prev["ja"]) + _jp_len(u["ja"]) <= 95:
                prev["ja"] = normalize_ja(prev["ja"] + u["ja"])
                prev["end"] = max(prev["end"], u["end"])
                prev["tokens"].extend(u["tokens"])
                continue
        merged.append(u)
    # 合并碎片后再次以「首词开始 → 末词结束 + 0.15s」和宽松说话时长上限校正
    for u in merged:
        tail = max((t["end"] for t in u.get("tokens") or []), default=u["end"])
        if u.get("_vad_preserve"):
            # VAD 已确认这段范围包含真实语音：保留 VAD 对齐后的完整范围，不能按字数估算再截一刀
            u["end"] = max(float(u["start"]) + 0.15, float(u.get("end", tail)))
        else:
            cap = _estimate_speech_cap(u["ja"])
            if u.get("_tokens_uniform"):
                u["end"] = max(u["start"] + 0.15, min(u["start"] + cap, tail))
            else:
                u["end"] = max(u["start"] + 0.15, min(u["start"] + cap, tail + 0.15))
        _normalize_unit_tokens(u)
    return merged


def refine_units_with_audio(units: list[dict], audio_samples, sr: int = 16000,
                            start_margin: float = 5.5, end_margin: float = 9.0,
                            speech_intervals: Optional[list[tuple[float, float]]] = None) -> list[dict]:
    """用音频能量包络微调整句翻译单元的起止时间（在翻译/拆条前调用）。

    背景：Whisper 的词级时间戳在日语上可能把句首/句尾的静音也算进第一个/最后一个词（实测有整句
    提前 2–4 秒出现或拖尾数秒的情况）。本函数对每个单元取内部较响部分(90 分位)作为语音参考电平，
    只在「持续约 0.2 秒低于参考电平 5.5/6.5 dB」的明显静音处向内收拢入点/出点，不改变连续语音
    内部边界，也不会把单元拉长或越过相邻单元；随后把 tokens 时间夹到新的单元范围内，保证后续
    按词级时间拆条仍然单调。音频不可用/异常时原样返回，不影响主流程。"""
    if not units:
        return units
    try:
        import numpy as np
    except Exception:
        return units
    try:
        audio = np.asarray(audio_samples)
        if audio.size == 0 or sr <= 0:
            return units
        if audio.dtype.kind in "iu":
            audio = audio.astype("float32") / 32768.0
        else:
            audio = audio.astype("float32")
        frame = int(sr * 0.02)
        nf = len(audio) // frame
        if nf < 15:
            return units
        rms = np.sqrt((audio[:nf * frame].reshape(nf, frame) ** 2).mean(axis=1) + 1e-12)
        db = 20.0 * np.log10(rms + 1e-9)
        # 240ms 平滑包络，避免把单个爆破/呼吸音误判为语音起点
        smooth = np.convolve(db, np.ones(12) / 12.0, mode="same")
    except Exception:
        return units

    step = 0.02
    for u in units:
        try:
            s = float(u.get("start", 0.0)); e = float(u.get("end", s + 0.1))
        except Exception:
            continue
        if e - s < 0.25:
            continue
        i0 = max(0, int(round(s / step))); i1 = min(nf, int(round(e / step)))
        if i1 - i0 < 10:
            continue
        seg = db[i0:i1]
        level = float(np.percentile(seg, 90))
        thr_s = level - float(start_margin)
        thr_e = level - float(end_margin)
        onset = None
        for i in range(i0, i1):
            if smooth[i] >= thr_s and int(np.count_nonzero(db[i:i + 10] >= thr_s - 2.0)) >= 6:
                onset = i
                break
        offset = None
        for i in range(i1 - 1, i0 - 1, -1):
            if smooth[i] >= thr_e and int(np.count_nonzero(db[max(i0, i - 9):i + 1] >= thr_e - 2.0)) >= 6:
                offset = i + 1
                break
        ns, ne = s, e
        # 原始词时间可信且未重建时，音轨微调不能把入点/出点裁进首词/末词（软起音如「もう」可能比参考电平低 5.5dB 以上，
        # 之前会把整句往内裁到 306.36s，丢掉 305.41–305.89s 的「もう」，并导致首条字幕只剩 0.04 秒）。
        # 重建的均匀时间不代表实际发音区间，不用于限制音轨裁剪；裁剪后会按新边界重新均匀生成。
        trusted_tokens = (not u.get("_tokens_uniform")) and _tokens_reliable_for_bounds(u.get("tokens") or [], s, e, u.get("ja") or "")
        first_start = first_end = last_start = last_end = None
        if trusted_tokens:
            try:
                first_start = float(u["tokens"][0]["start"]); first_end = float(u["tokens"][0]["end"])
                last_start = float(u["tokens"][-1]["start"]); last_end = float(u["tokens"][-1]["end"])
            except Exception:
                trusted_tokens = False
        if onset is not None and onset * step - s > 0.25:
            cand = max(s, min(e - 0.5, onset * step - 0.06))
            if trusted_tokens and first_start is not None:
                max_trim = first_start + min(0.15, max(0.04, (first_end - first_start) * 0.30))
                cand = min(cand, max(s, max_trim))
            if cand > s + 0.2:
                # 只允许裁掉 VAD 确认的静音；裁掉部分含真实语音则保留原入点
                if not (speech_intervals and _vad_overlap_seconds(s, cand, speech_intervals) > 0.06):
                    ns = round(cand, 3)
        if offset is not None and e - offset * step > 0.25:
            cand = min(e, max(ns + 0.5, offset * step + 0.10))
            if trusted_tokens and last_end is not None:
                min_trim = last_end - min(0.15, max(0.04, (last_end - last_start) * 0.30))
                cand = max(cand, min(e, min_trim))
            if e - cand > 0.2:
                # 只允许裁掉 VAD 确认的静音；裁掉部分含真实语音则保留原出点（修复话没说完字幕先消失）
                if not (speech_intervals and _vad_overlap_seconds(cand, e, speech_intervals) > 0.06):
                    ne = round(cand, 3)
        if ns == s and ne == e:
            continue
        u["start"] = ns; u["end"] = ne
        # 用新边界重新校验/重建 tokens；绝不能把超范围的尾部词时间全部夹到同一点（会生成 0.04 秒碎片）。
        _normalize_unit_tokens(u)
    return units


# ---------------------------------------------------------------------------
# 中文排版：折行、拆条、阅读时长
# ---------------------------------------------------------------------------
_JIEBA = None


def _fallback_units(text: str) -> list[str]:
    units: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch.isascii() and (ch.isalnum()):
            j = i
            while j < len(text) and text[j].isascii() and (text[j].isalnum() or text[j] in "'-_./:%+#"):
                j += 1
            units.append(text[i:j])
            i = j
        else:
            units.append(ch)
            i += 1
    return units


def _text_units(text: str) -> list[str]:
    """中文按词切分（jieba），保证换行不拆开词语；jieba 不可用时退化为按字/英文单词切分。"""
    global _JIEBA
    try:
        if _JIEBA is None:
            import logging
            import jieba
            jieba.setLogLevel(logging.ERROR)
            _JIEBA = jieba
        tokens = list(_JIEBA.lcut(text))
        if tokens and "".join(tokens) == text:
            return tokens
    except Exception:
        pass
    return _fallback_units(text)


def _can_break(left: str, right: str) -> bool:
    if not left or not right:
        return False
    if right[0] in CLOSERS:
        return False
    if left[-1] in OPENERS:
        return False
    # 不把常见语气/结构助词甩到下一句开头（如「生命终结 / 的地方」）
    if right[0] in "的了地得着过吗呢吧啊呀哦嘛么":
        return False
    return True


def wrap_text(text: str, max_chars: int, max_lines: int) -> Optional[list[str]]:
    """把一段文字在宽度上限内排成 1~max_lines 行；排不下返回 None（由调用者拆条）。"""
    t = text.replace("\n", "").strip()
    if not t:
        return [""]
    if visual_width(t) <= max_chars + 1e-6:
        return [t]
    if max_lines < 2:
        return None
    units = _text_units(t)
    # 前缀宽度，便于快速计算任意切分点
    widths = [visual_width(u) for u in units]
    prefix = [0.0]
    for w in widths:
        prefix.append(prefix[-1] + w)
    total = prefix[-1]
    best = None
    best_cost = 1e9
    left_str = ""
    for i in range(1, len(units)):
        left_str = left_str + units[i - 1]
        right_str = t[len(left_str):]
        if not _can_break(left_str, right_str):
            continue
        wl = prefix[i]
        wr = total - wl
        if wl > max_chars + 1e-6 or wr > max_chars + 1e-6:
            continue
        cost = abs(wl - wr)
        if left_str[-1] in STRONG_SPLIT:
            cost -= 5.5
        elif left_str[-1] == " ":
            cost -= 0.8
        if char_count(left_str) <= 1 or char_count(right_str) <= 1:
            cost += 1.0
        if cost < best_cost:
            best_cost = cost
            best = (left_str.strip(), right_str.strip())
    if best:
        return [best[0], best[1]]
    return None


def hard_wrap(text: str, max_chars: int) -> list[str]:
    """极端情况（超长英文单词）的硬切分。"""
    lines: list[str] = []
    cur = ""
    for ch in text:
        if cur and visual_width(cur + ch) > max_chars:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def split_text_once(text: str) -> Optional[tuple[str, str]]:
    """把一段放不下/语速过快的译文拆成尽量均衡的两半，优先在标点处断开。"""
    t = text.strip()
    if len(t) < 4:
        return None
    units = _text_units(t)
    if len(units) < 2:
        return None
    prefix = [0.0]
    for u in units:
        prefix.append(prefix[-1] + visual_width(u))
    total = prefix[-1]
    best = None
    best_cost = 1e9
    left_str = ""
    for i in range(1, len(units)):
        left_str = left_str + units[i - 1]
        right_str = t[len(left_str):]
        if len(left_str.strip()) < 2 or len(right_str.strip()) < 2:
            continue
        if not _can_break(left_str, right_str):
            continue
        wl = prefix[i]
        wr = total - wl
        cost = abs(wl - wr)
        ch_l = left_str.strip()[-1]
        if ch_l in "，。！？；：、,.!?;:":
            cost -= 2.2
        elif ch_l == " ":
            cost -= 0.8
        if cost < best_cost:
            best_cost = cost
            best = (left_str.strip(), right_str.strip())
    return best


def auto_line_visual_width(frame_width, frame_height, font_size, outline_width=3.0,
                            margin_ratio: float = 0.055, safety_ratio: float = 0.012):
    """按视频画面宽度与字号计算每行可用的显示宽度（以全角字宽=1 为单位）。
    与 ASS 导出使用同一坐标系：字号以 1080p 为基准，按视频高度等比缩放；
    左右各留 5.5% 画面边距，再扣除描边和约 1.2% 的安全余量，保证文字不超出画面。"""
    try:
        width = float(frame_width or 0); height = float(frame_height or 0)
        font = float(font_size or 44); outline = max(0.0, float(outline_width if outline_width is not None else 3.0))
    except Exception:
        return None
    if width <= 0 or height <= 0:
        return None
    scale = max(0.1, height / 1080.0)
    font_px = max(1.0, font * scale)
    outline_px = outline * scale
    usable_px = width * (1.0 - 2.0 * margin_ratio - safety_ratio) - 2.0 * outline_px
    if usable_px <= 0:
        return None
    return max(4, int(math.floor(usable_px / font_px)))


def split_text_for_layout(text: str, max_chars: int, max_lines: int) -> Optional[tuple[str, str]]:
    """排版拆条：优先在标点/空格处断开，并保证每条能排进 max_lines × max_chars。
    优先选择“一次就能两边都放下”的标点断点；若整句太长导致没有这种断点，
    仍优先在标点处断开（较长的一边由调用方继续递归拆），避免按字数硬切造成
    「生命终结 / 的地方」这种半截词组。"""
    t = text.strip()
    if len(t) < 4:
        return None
    limit = max_chars * max_lines
    units = _text_units(t)
    prefix = [0.0]
    for u in units:
        prefix.append(prefix[-1] + visual_width(u))
    total = prefix[-1]
    # 第一优先：标点/空格断开后两边都能直接放下，选最均衡的
    best = None
    best_cost = 1e9
    left_str = ""
    for i in range(1, len(units)):
        left_str = left_str + units[i - 1]
        right_str = t[len(left_str):]
        if not left_str.strip() or not right_str.strip():
            continue
        ch = left_str.rstrip()[-1]
        if ch not in STRONG_SPLIT and ch != " ":
            continue
        if not _can_break(left_str.rstrip(), right_str.lstrip()):
            continue
        if len(left_str.strip()) < 2 or len(right_str.strip()) < 2:
            continue
        wl, wr = visual_width(left_str), visual_width(right_str)
        if wl > limit + 1e-6 or wr > limit + 1e-6:
            continue
        cost = abs(wl - wr) + (0.8 if ch == " " else 0.0)
        if cost < best_cost:
            best_cost = cost
            best = (left_str.strip(), right_str.strip())
    if best:
        return best
    # 第二优先：在标点/空格处断开，左边不超过单条上限即可；右边太长由递归继续在标点处拆
    best = None
    best_cost = 1e9
    left_str = ""
    for i in range(1, len(units)):
        left_str = left_str + units[i - 1]
        right_str = t[len(left_str):]
        left_trim, right_trim = left_str.rstrip(), right_str.lstrip()
        if not left_trim or not right_trim:
            continue
        ch = left_trim[-1]
        if ch not in STRONG_SPLIT and ch != " ":
            continue
        if not _can_break(left_trim, right_trim):
            continue
        if len(left_trim) < 2 or len(right_trim) < 2:
            continue
        wl, wr = visual_width(left_trim), visual_width(right_trim)
        if wl > limit + 1e-6:
            continue
        cost = abs(wl - wr) + (0.8 if ch == " " else 0.0)
        if cost < best_cost:
            best_cost = cost
            best = (left_trim, right_trim)
    if best:
        return best
    # 最后退路：没有可用标点，找两边都能放下的最均衡词边界切点
    best = None
    best_cost = 1e9
    left_str = ""
    for i in range(1, len(units)):
        left_str = left_str + units[i - 1]
        right_str = t[len(left_str):]
        if not left_str.strip() or not right_str.strip():
            continue
        if not _can_break(left_str, right_str):
            continue
        if len(left_str.strip()) < 2 or len(right_str.strip()) < 2:
            continue
        wl, wr = prefix[i], total - prefix[i]
        if wl > limit + 1e-6 or wr > limit + 1e-6:
            continue
        cost = abs(wl - wr)
        if cost < best_cost:
            best_cost = cost
            best = (left_str.strip(), right_str.strip())
    return best


def _split_ja_ratio(ja: str, ratio: float) -> tuple[str, str]:
    ja = (ja or "").strip()
    if not ja:
        return "", ""
    n = max(1, min(len(ja) - 1, int(round(len(ja) * max(0.05, min(0.95, ratio))))))
    return ja[:n].strip(), ja[n:].strip()


def _text_piece_layout(text: str, start: float, end: float, ja: str, flags: Iterable[str], max_chars: int, max_lines: int):
    """把一条译文递归拆到可以放进 max_lines 行 × max_chars 字，返回若干小条。"""
    out: list[dict] = []
    queue: list[tuple[str, float, float, str, set]] = [(text, float(start), float(end), ja or "", set(flags))]
    guard = 0
    while queue and guard < 60:
        guard += 1
        t, s, e, j, fl = queue.pop(0)
        t = t.strip()
        if not t:
            continue
        lines = wrap_text(t, max_chars, max_lines)
        if lines is not None:
            out.append({"text": "\n".join(lines), "start": s, "end": e, "ja": j, "flags": set(fl)})
            continue
        parts = split_text_for_layout(t, max_chars, max_lines) or split_text_once(t)
        if not parts:
            # 无法正常拆（比如单个超长英文单词）：硬切
            hard = hard_wrap(t, max_chars)
            if len(hard) <= max_lines:
                out.append({"text": "\n".join(hard), "start": s, "end": e, "ja": j, "flags": set(fl) | {"overflow"}})
                continue
            mid_i = (len(hard) + 1) // 2
            parts = ("".join(hard[:mid_i]), "".join(hard[mid_i:]))
        a, b = parts
        if not a or not b:
            out.append({"text": t, "start": s, "end": e, "ja": j, "flags": set(fl) | {"overflow"}})
            continue
        wa, wb = visual_width(a), visual_width(b)
        total = max(0.001, wa + wb)
        mid = s + (e - s) * (wa / total)
        mid = max(s + 0.05, min(e - 0.05, mid))
        ja_a, ja_b = _split_ja_ratio(j, wa / total)
        # 先处理前半，再处理后半，保证顺序
        queue.insert(0, (b, mid, e, ja_b, set(fl)))
        queue.insert(0, (a, s, mid, ja_a, set(fl)))
    return out


def _make_time_mapper(start: float, end: float, tokens: Optional[list[dict]]):
    """把句内进度 0..1 映射为时间：依据日语词级时间戳，按每个词的 0..1 字符占比区间
    分别映射到该词的 [start,end]；分句的「入点」取下一词的 start、「出点」取上一词的 end，
    因此词与词之间的停顿会自然留白，不会把后一句字幕提前插进停顿里。
    无词级时间时退化为线性映射。"""
    pieces: list[tuple[float, float, float, float]] = []
    total_len = 0
    if tokens:
        lens = []
        for t in tokens:
            n = len(re.sub(r"\s+", "", t.get("text", "")))
            lens.append(n)
            total_len += n
        if total_len > 0:
            cum = 0
            last_time = start
            tail_limit = end + 0.25
            for t, n in zip(tokens, lens):
                if n <= 0:
                    continue
                f0 = cum / total_len
                cum += n
                f1 = min(1.0, cum / total_len)
                try:
                    ts = float(t.get("start", start)); te = float(t.get("end", end))
                except Exception:
                    ts, te = start, end
                ts = max(last_time, min(end, ts))
                te = min(tail_limit, max(ts, te))
                pieces.append((f0, f1, ts, te))
                last_time = te
    if not pieces:
        def linear(p: float, mode: str = 'start') -> float:
            p = max(0.0, min(1.0, p))
            return start + (end - start) * p
        return linear

    def mapper(p: float, mode: str = 'start') -> float:
        p = max(0.0, min(1.0, p))
        if mode == 'end':
            # 出点：p 落在某词区间内取该词内部插值；p 恰为词边界时归属前一个词（取其结束时间）
            chosen = pieces[0]
            for piece in pieces:
                if p > piece[0] + 1e-9:
                    chosen = piece
            f0, f1, t0, t1 = chosen
            if p <= f0:
                return t0
            if f1 <= f0:
                return t1
            r = max(0.0, min(1.0, (p - f0) / (f1 - f0)))
            return t0 + (t1 - t0) * r
        # 入点：p 恰为词边界时归属后一个词（取其后一词的开始时间），使停顿不被字幕覆盖
        chosen = None
        for piece in pieces:
            if p < piece[1] - 1e-9:
                chosen = piece
                break
        if chosen is None:
            return pieces[-1][3]
        f0, f1, t0, t1 = chosen
        if p <= f0:
            return t0
        r = max(0.0, min(1.0, (p - f0) / max(1e-9, f1 - f0)))
        return t0 + (t1 - t0) * r

    return mapper


def _split_clauses_by_comma(text: str) -> list[str]:
    """按逗号拆成独立字幕分句：每个分句保留句尾逗号；数字里的千位逗号（1,000）不拆。"""
    t = str(text or '').strip()
    if not t:
        return []
    parts: list[str] = []
    cur = ''
    for i, ch in enumerate(t):
        cur += ch
        if ch in '，、':
            parts.append(cur); cur = ''
        elif ch == ',':
            # 1,000 这类数字千位分隔不拆
            if 0 < i < len(t) - 1 and t[i - 1].isdigit() and t[i + 1].isdigit():
                continue
            parts.append(cur); cur = ''
    if cur.strip():
        parts.append(cur)
    return [x.strip() for x in parts if x.strip()]


def _layout_unit_pieces(text: str, unit_start: float, unit_end: float, ja: str, flags: Iterable[str],
                        max_chars: int, max_lines: int, tokens: Optional[list[dict]] = None) -> list[dict]:
    """把一句译文拆成若干可显示的字幕条；时间点通过日语词级时间映射到句内比例位置。"""
    time_map = _make_time_mapper(unit_start, unit_end, tokens)
    out: list[dict] = []
    queue: list[tuple[str, float, float, str, set]] = [(text, 0.0, 1.0, ja or "", set(flags))]
    guard = 0
    while queue and guard < 240:
        guard += 1
        t, f0, f1, j, fl = queue.pop(0)
        t = t.strip()
        if not t:
            continue
        # 只要译文里有逗号，每个逗号分句都单独成为下一条字幕，不再拼成一长串同屏显示。
        comma_parts = _split_clauses_by_comma(t)
        if len(comma_parts) > 1:
            widths = [max(0.001, visual_width(x)) for x in comma_parts]
            total_w = sum(widths)
            ja_rest = j or ''
            ja_parts: list[str] = []
            for idx in range(len(comma_parts)):
                if idx == len(comma_parts) - 1:
                    ja_parts.append(ja_rest.strip())
                else:
                    remain_w = sum(widths[idx:])
                    ratio = widths[idx] / max(0.001, remain_w)
                    a, ja_rest = _split_ja_ratio(ja_rest, ratio)
                    ja_parts.append(a)
            pieces: list[tuple[str, float, float, str, set]] = []
            acc = 0.0
            start_f = f0
            for idx, part in enumerate(comma_parts):
                acc += widths[idx] / total_w
                end_f = f1 if idx == len(comma_parts) - 1 else f0 + (f1 - f0) * acc
                pieces.append((part, start_f, end_f, ja_parts[idx], set(fl)))
                start_f = end_f
            for item in reversed(pieces):
                queue.insert(0, item)
            continue
        lines = wrap_text(t, max_chars, max_lines)
        if lines is not None:
            out.append({"text": "\n".join(lines), "start": time_map(f0, 'start'), "end": time_map(f1, 'end'), "ja": j, "flags": set(fl)})
            continue
        parts = split_text_for_layout(t, max_chars, max_lines) or split_text_once(t)
        if not parts:
            hard = hard_wrap(t, max_chars)
            if len(hard) <= max_lines:
                out.append({"text": "\n".join(hard), "start": time_map(f0, 'start'), "end": time_map(f1, 'end'), "ja": j, "flags": set(fl) | {"overflow"}})
                continue
            mid_i = (len(hard) + 1) // 2
            parts = ("".join(hard[:mid_i]), "".join(hard[mid_i:]))
        a, b = parts
        if not a or not b:
            out.append({"text": t, "start": time_map(f0, 'start'), "end": time_map(f1, 'end'), "ja": j, "flags": set(fl) | {"overflow"}})
            continue
        wa, wb = max(0.001, visual_width(a)), max(0.001, visual_width(b))
        ratio = wa / (wa + wb)
        fmid = f0 + (f1 - f0) * ratio
        ja_a, ja_b = _split_ja_ratio(j, ratio)
        queue.insert(0, (b, fmid, f1, ja_b, set(fl)))
        queue.insert(0, (a, f0, fmid, ja_a, set(fl)))
    if not out:
        out.append({"text": text, "start": unit_start, "end": unit_end, "ja": ja or "", "flags": set(flags)})
    return out


def refine_cues_with_audio(cues: list[dict], audio_samples, sr: int = 16000,
                           start_margin: float = 5.5, end_margin: float = 9.0,
                           max_cps: float = 9.0, min_dur: float = 0.8,
                           speech_intervals: Optional[list[tuple[float, float]]] = None) -> list[dict]:
    """对拆条后的字幕再次做音频能量边界微调：只向内收拢入点/出点，去掉该条自身前后的静音，
    不改变连续语音内部的切分点，不延长显示时间，也不会造成新的重叠。更新 cps/chars/flags。"""
    if not cues:
        return cues
    try:
        import numpy as np
    except Exception:
        return cues
    try:
        audio = np.asarray(audio_samples)
        if audio.size == 0 or sr <= 0:
            return cues
        if audio.dtype.kind in "iu":
            audio = audio.astype("float32") / 32768.0
        else:
            audio = audio.astype("float32")
        frame = int(sr * 0.02)
        nf = len(audio) // frame
        if nf < 15:
            return cues
        rms = np.sqrt((audio[:nf * frame].reshape(nf, frame) ** 2).mean(axis=1) + 1e-12)
        db = 20.0 * np.log10(rms + 1e-9)
        smooth = np.convolve(db, np.ones(12) / 12.0, mode="same")
    except Exception:
        return cues
    step = 0.02
    for c in cues:
        try:
            s = float(c.get("start", 0.0)); e = float(c.get("end", s + 0.1))
        except Exception:
            continue
        if e - s < 0.25:
            continue
        i0 = max(0, int(round(s / step))); i1 = min(nf, int(round(e / step)))
        if i1 - i0 < 10:
            continue
        seg = db[i0:i1]
        level = float(np.percentile(seg, 90))
        thr_s = level - float(start_margin); thr_e = level - float(end_margin)
        onset = None
        for i in range(i0, i1):
            if smooth[i] >= thr_s and int(np.count_nonzero(db[i:i + 10] >= thr_s - 2.0)) >= 6:
                onset = i; break
        offset = None
        for i in range(i1 - 1, i0 - 1, -1):
            if smooth[i] >= thr_e and int(np.count_nonzero(db[max(i0, i - 9):i + 1] >= thr_e - 2.0)) >= 6:
                offset = i + 1; break
        ns, ne = s, e
        # 出点可向内收尾静音；入点绝不再按能量阈值裁剪——软起音/气声/轻声语气词（如「もう」「ねえ」）
        # 的能量可能低于句内平均 5.5dB 以上，二次裁剪会把字幕开始裁晚于实际说话。入点由可信词时间/整句精修保证。
        if offset is not None and e - offset * step > 0.25:
            cand = min(e, max(ns + 0.5, offset * step + 0.10))
            if e - cand > 0.2:
                if not (speech_intervals and _vad_overlap_seconds(cand, e, speech_intervals) > 0.06):
                    ne = round(cand, 3)
        if ns == s and ne == e:
            continue
        c["start"] = ns; c["end"] = ne
        text = str(c.get("text") or "").replace("\n", "")
        chars = max(1, char_count(text))
        dur = max(0.001, ne - ns)
        cps = chars / dur
        c["chars"] = chars; c["cps"] = round(cps, 2)
        flags = set(c.get("flags") or [])
        if cps > max_cps + 0.05: flags.add("fast")
        else: flags.discard("fast")
        if dur + 1e-4 < min_dur: flags.add("short")
        else: flags.discard("short")
        c["flags"] = sorted(flags)
    return cues


def audit_cues(cues: list[dict], speech_intervals: Optional[list[tuple[float, float]]] = None,
               duplicate_gap: float = 3.0, missed_min_dur: float = 0.7) -> dict:
    """识别/排版后的自动质量审计：
    1) 字幕落在静音区：与 VAD 语音区间的重叠很少/没有 → 标记 check；
    2) 漏句：VAD 检测到持续语音，却没有任何字幕覆盖 → 记录时间区间；
    3) 重复幻觉：相邻字幕文本完全相同且间隔很短 → 标记 check。
    只做检测与标记（不会擅自删改台词）；结果写入 project.qualityAudit 和 work/quality_audit.json。"""
    speech = sorted([(float(a), float(b)) for a, b in (speech_intervals or []) if float(b) > float(a) + 0.05])
    out = {"vadAvailable": bool(speech), "silenced": [], "duplicates": [], "missedSpeech": [], "counts": {}}

    def overlap_len(a: float, b: float) -> float:
        total = 0.0
        for x, y in speech:
            total += max(0.0, min(b, y) - max(a, x))
        return total

    cv = []
    for c in cues:
        s = float(c.get("start", 0.0)); e = float(c.get("end", s + 0.1)); dur = max(0.01, e - s)
        ov = overlap_len(s, e) if speech else dur
        c["_speech_overlap"] = round(ov, 3)
        if speech and (ov < 0.08 or (dur >= 0.5 and ov / dur < 0.12)):
            out["silenced"].append({"id": c.get("id"), "start": round(s, 3), "end": round(e, 3),
                                     "text": c.get("text", ""), "overlap": round(ov, 3)})
            c["flags"] = sorted(set(c.get("flags") or []) | {"check"})
        n = re.sub(r"[\s，。！？、,.!?~～…\"“”'‘’]+", "", str(c.get("text") or ""))
        if n:
            cv.append((c, s, e, n))
    # 相邻重复（重复幻觉/复读）
    flagged_prev = set()
    for i in range(1, len(cv)):
        c_prev, ps, pe, pn = cv[i - 1]; c_cur, cs, ce, cn = cv[i]
        if cn == pn and (cs - pe) <= duplicate_gap and len(cn) >= 2:
            item = {"ids": [c_prev.get("id"), c_cur.get("id")], "start": round(cs, 3), "text": c_cur.get("text", "")}
            out["duplicates"].append(item)
            c_cur["flags"] = sorted(set(c_cur.get("flags") or []) | {"check"})
            if c_prev.get("id") not in flagged_prev:
                c_prev["flags"] = sorted(set(c_prev.get("flags") or []) | {"check"}); flagged_prev.add(c_prev.get("id"))
    # 漏句：语音区间减去所有字幕覆盖
    if speech:
        cue_spans = sorted((float(c.get("start", 0.0)), float(c.get("end", 0.0))) for c in cues if float(c.get("end", 0.0)) > float(c.get("start", 0.0)))
        for a, b in speech:
            cur = a
            pieces: list[tuple[float, float]] = []
            for s, e in cue_spans:
                if e <= cur: continue
                if s >= b: break
                if s > cur: pieces.append((cur, min(s, b)))
                cur = max(cur, e)
                if cur >= b: break
            if cur < b: pieces.append((cur, b))
            for ps, pe in pieces:
                if pe - ps >= missed_min_dur:
                    out["missedSpeech"].append({"start": round(ps, 3), "end": round(pe, 3), "duration": round(pe - ps, 3)})
    # 移除内部临时字段，审计只输出可序列化摘要（每条静音/重复/漏句）
    for c in cues:
        c.pop("_speech_overlap", None)
    out["counts"] = {"silenced": len(out["silenced"]), "duplicates": len(out["duplicates"]), "missedSpeech": len(out["missedSpeech"])}
    return out


def apply_lead_offset(cues: list[dict], lead_seconds) -> float:
    """字幕整体提前量（秒）：所有字幕的入点与出点同时提前 N 秒，显示时长不变。
    为保持字幕相对顺序且不产生负时间/重叠，实际统一提前量不超过全片最早入点；返回实际提前秒数。"""
    try:
        lead = max(0.0, min(5.0, float(lead_seconds or 0.0)))
    except Exception:
        lead = 0.0
    if lead <= 0 or not cues:
        return 0.0
    try:
        min_start = min(max(0.0, float(c.get("start", 0.0))) for c in cues)
    except Exception:
        return 0.0
    delta = min(lead, min_start)
    if delta <= 1e-6:
        return 0.0
    for c in cues:
        try:
            s = float(c.get("start", 0.0)); e = float(c.get("end", s + 0.1))
        except Exception:
            continue
        ns = round(max(0.0, s - delta), 3)
        ne = round(max(ns + 0.03, e - delta), 3)
        c["start"] = ns; c["end"] = ne
    # 整条平移不改变时长/cps/flags；只更新四舍五入后的边界
    return round(delta, 3)


def layout_cues(cues: list[dict], preset: dict, total_duration: float = 0.0,
                frame_width=None, frame_height=None, font_size=None, outline_width=None) -> list[dict]:
    """输入整句翻译单元（start/end/ja/text[/tokens]），输出拆条、分行、带阅读时长标注的字幕条。
    每行可容纳字数/宽度按视频画面与字号自动适配；放不下的部分自动拆到下一条字幕。"""
    auto_chars = auto_line_visual_width(
        frame_width, frame_height,
        font_size if font_size is not None else preset.get("fontSize"),
        outline_width if outline_width is not None else preset.get("outlineWidth", 3.0),
    )
    max_chars = int(auto_chars) if auto_chars else int(preset.get("maxChars") or 16)
    max_lines = 1 if int(preset.get("maxLines") or 2) == 1 else 2
    max_cps = float(preset.get("maxCps") or 9)
    # 观众舒适阅读：短字幕至少约 1 秒（预设值更大时遵从预设），并限制最高阅读速度，
    # 避免预设里的极低 minDuration 生成 0.4s/0.6s 一闪而过、来不及看的字幕泡。
    READABLE_MIN_DURATION = 1.0
    READABLE_CPS_CAP = 10.0
    min_dur = max(float(preset.get("minDuration") or 0.8), READABLE_MIN_DURATION)
    read_cps = min(max_cps, READABLE_CPS_CAP) if max_cps > 0 else READABLE_CPS_CAP

    laid: list[dict] = []
    ordered = sorted(cues, key=lambda x: (float(x.get("start", 0)), float(x.get("end", 0))))
    # 自动排版一律使用底部单轨：不再按人声重叠把后一条放到画面上方。
    # 相邻字幕之间至少保留 CUE_GAP_SECONDS 秒间隔，冲突时优先收短前一条；前一条不足最短显示时长时顺延后一条。
    CUE_GAP_SECONDS = 0.2
    for c in ordered:
        unit_track = 0
        text = normalize_zh(c.get("text") or "")
        if not text:
            continue
        start = float(c.get("start", 0.0))
        end = float(c.get("end", start + 0.1))
        if end <= start + 0.02:
            end = start + 0.25
        parts = _layout_unit_pieces(text, start, end, c.get("ja", ""), c.get("flags") or [], max_chars, max_lines,
                                    c.get("tokens"))
        # 可用时长不足以拆成多条时合并相邻碎片，绝不产生 0.03s 之类超短字幕
        max_parts = max(1, int(max(0.0, end - start) / max(0.05, min_dur) + 1e-6))
        if len(parts) > max_parts:
            gsize = max(1, int(math.ceil(len(parts) / float(max_parts))))
            capped = []
            for gi in range(0, len(parts), gsize):
                grp = parts[gi:gi + gsize]
                capped.append({"text": "".join(str(x.get("text") or "").replace("\n", "") for x in grp), "start": grp[0]["start"], "end": grp[-1]["end"], "ja": grp[0].get("ja", ""), "flags": set().union(*[set(x.get("flags") or []) for x in grp])})
            parts = capped
        for p in parts:
            p["flags"].update(f for f in (c.get("flags") or []) if f in ("asr_error", "untranslated", "check"))
            p["tone"] = c.get("tone") or ""  # 内部语气元数据，不进入字幕正文/导出
            p["track"] = unit_track
            laid.append(p)

    laid.sort(key=lambda x: (x["start"], x["end"]))
    # 对齐到毫秒，消除折叠/切分造成的细微重叠
    for i, c in enumerate(laid):
        c["start"] = round(max(0.0, c["start"]), 3)
        c["end"] = round(max(c["start"] + 0.03, c["end"]), 3)
    # 全部字幕只走底部单轨。先处理连得很紧、单独显示会一闪而过的超短相邻字幕：
    # 在不超出单行容量的前提下合并文本，让观众一次读完（镜头/时间相同的碎片不会挤成多个小泡）。
    seq = sorted(laid, key=lambda x: (x["start"], x["end"]))
    merged: list[dict] = []
    for cur in seq:
        if merged:
            prev = merged[-1]
            plain_prev = str(prev.get("text") or "").replace("\n", "")
            desired_prev = max(min_dur, (char_count(plain_prev) / read_cps) if read_cps > 0 else 0.0)
            if (float(prev["end"]) - float(prev["start"])) < desired_prev - 1e-4:
                gap_prev = float(cur["start"]) - float(prev["end"])
                comb_text = str(prev.get("text") or "").rstrip() + str(cur.get("text") or "").lstrip()
                if gap_prev <= 0.75 and char_count(comb_text.replace("\n", "")) <= max_chars and (float(cur["end"]) - float(prev["start"])) <= 5.5:
                    prev["text"] = comb_text
                    prev["ja"] = str(prev.get("ja") or "") + str(cur.get("ja") or "")
                    prev["end"] = max(float(prev["end"]), float(cur["end"]))
                    prev["flags"] = sorted(set(prev.get("flags") or []) | set(cur.get("flags") or []))
                    continue
        merged.append(cur)
    seq = merged
    laid = seq
    for i in range(len(seq) - 1):
        cur, nxt = seq[i], seq[i + 1]
        if cur["end"] > nxt["start"] - CUE_GAP_SECONDS:
            latest_allowed = round(nxt["start"] - CUE_GAP_SECONDS, 3)
            earliest_keep = round(cur["start"] + min_dur, 3)
            if latest_allowed >= earliest_keep:
                # 前一条还有足够显示时间：收短到下一句开始前的安全间隔
                cur["end"] = latest_allowed
            else:
                # 两句几乎同时开始、前一条无法保留最短显示时长：先保证前一条可读，再把后一条顺延到间隔之后
                cur["end"] = earliest_keep
                nxt["start"] = round(cur["end"] + CUE_GAP_SECONDS, 3)
                nxt["end"] = round(max(float(nxt.get("end", nxt["start"] + 0.03)), nxt["start"] + 0.03), 3)
    # 延长显示时间：满足最短显示时长与阅读速度上限，但不得侵入下一句（始终保留 CUE_GAP_SECONDS 间隔）
    for i, c in enumerate(seq):
        nxt = seq[i + 1] if i + 1 < len(seq) else None
        limit = (nxt["start"] - CUE_GAP_SECONDS) if nxt else (float(total_duration) + 1.5 if total_duration > 0 else c["start"] + 10.0)
        plain = c["text"].replace("\n", "")
        chars = char_count(plain)
        desired_dur = max(min_dur, (chars / read_cps) if read_cps > 0 else 0.0)
        target_end = c["start"] + desired_dur
        if target_end > c["end"]:
            if target_end <= limit + 1e-6:
                c["end"] = round(max(c["end"], target_end), 3)
            else:
                # 先延长到下一条允许的边界；若仍不足可读时长，利用下一条与更后一条之间的空隙
                # 小幅顺延下一条（单次最多 0.8 秒，绝不侵占其后字幕），避免 0.4 秒一闪而过。
                c["end"] = round(max(c["end"], limit), 3)
                deficit = target_end - c["end"]
                if nxt is not None and deficit > 1e-4:
                    nxtnext = seq[i + 2] if i + 2 < len(seq) else None
                    slack = max(0.0, (nxtnext["start"] - CUE_GAP_SECONDS - nxt["end"])) if nxtnext is not None else 5.0
                    shift = min(deficit, slack, 0.8)
                    if shift > 1e-4:
                        nxt["start"] = round(float(nxt["start"]) + shift, 3)
                        nxt["end"] = round(max(float(nxt["end"]) + shift, nxt["start"] + 0.03), 3)
                        c["end"] = round(c["end"] + shift, 3)
        dur = max(0.001, c["end"] - c["start"])
        cps = chars / dur
        c["cps"] = round(cps, 2)
        c["chars"] = chars
        flags = set(c.get("flags") or [])
        if cps > max_cps + 0.05:
            flags.add("fast")
        else:
            flags.discard("fast")
        if dur + 1e-4 < min_dur:
            flags.add("short")
        else:
            flags.discard("short")
        c["flags"] = sorted(flags)

    laid.sort(key=lambda x: (x["start"], x["end"]))
    result: list[dict] = []
    for i, c in enumerate(laid):
        result.append({
            "id": f"c{i + 1:04d}",
            "start": round(c["start"], 3),
            "end": round(c["end"], 3),
            "ja": c.get("ja", ""),
            "text": c["text"],
            "tone": c.get("tone") or "",   # 逐句语气分析（仅内部参考；绝不作为字幕正文显示/导出）
            "style": {},          # 每条字幕的样式覆盖（继承轨道默认样式）
            "track": 1 if int(c.get("track") or 0) == 1 else 0,
            "flags": c.get("flags") or [],
            "cps": c.get("cps", 0),
        })
    return result


# ---------------------------------------------------------------------------
# 样式与导出
# ---------------------------------------------------------------------------
ASS_FONTS = {
    "Noto Sans SC": "Noto Sans SC",
    "Noto Serif SC": "Noto Serif SC",
    "Microsoft YaHei": "Microsoft YaHei",
}
DEFAULT_STYLE = {
    "font": "Noto Sans SC",
    "fontSize": 44,
    "textColor": "#FFFFFF",
    "outlineColor": "#1E2A26",
    "outlineWidth": 3.0,
    "bold": False,
    "italic": False,
    "underline": False,
    "opacity": 1.0,
    "align": "center",
    "valign": "bottom",
    # 自由位置（0~1，相对于视频宽高的锚点）；None 表示使用对齐方式自动定位
    "posX": None,
    "posY": None,
    # 淡入 / 淡出：两个独立功能，各自有开关和时长（秒）；仅 ASS 导出写入 \fad 标签
    "fadeIn": False,
    "fadeInDuration": 0.30,
    "fadeOut": False,
    "fadeOutDuration": 0.30,
}


def sanitize_font_name(name: str) -> str:
    """允许内置开源字体与用户安装的自定义字体家族名；去掉 ASS 控制字符。"""
    s = str(name or "").strip()
    s = re.sub(r'[,{}\\\r\n\t]+', " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:80] or "Noto Sans SC"


def make_default_style(preset: dict) -> dict:
    st = dict(DEFAULT_STYLE)
    st["font"] = sanitize_font_name(preset.get("font") or "Noto Sans SC")
    for key in ("fontSize",):
        try:
            st[key] = int(round(float(preset.get(key, st[key]))))
        except Exception:
            pass
    for key in ("textColor", "outlineColor"):
        val = str(preset.get(key, st[key]) or "")
        if re.match(r"^#[0-9a-fA-F]{6}$", val):
            st[key] = val.upper()
    return st


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    s = (hex_color or "#FFFFFF").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6 or not re.match(r"^[0-9a-fA-F]{6}$", s):
        s = "FFFFFF"
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def ass_color(hex_color: str, opacity: float = 1.0) -> str:
    """ASS 颜色 &HAABBGGRR（AA=透明度，00 不透明）。"""
    r, g, b = _hex_to_rgb(hex_color)
    try:
        op = max(0.0, min(1.0, float(opacity)))
    except Exception:
        op = 1.0
    alpha = int(round((1.0 - op) * 255))
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


def ass_rgb(hex_color: str) -> str:
    """内联标签用 RGB：&HBBGGRR&"""
    r, g, b = _hex_to_rgb(hex_color)
    return f"&H{b:02X}{g:02X}{r:02X}&"


def ass_time(seconds: float) -> str:
    cs_total = int(round(max(0.0, float(seconds)) * 100))
    h = cs_total // 360000
    m = (cs_total % 360000) // 6000
    s = (cs_total % 6000) // 100
    cs = cs_total % 100
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def srt_time(seconds: float) -> str:
    ms_total = int(round(max(0.0, float(seconds)) * 1000))
    h = ms_total // 3600000
    m = (ms_total % 3600000) // 60000
    s = (ms_total % 60000) // 1000
    ms = ms_total % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def effective_style(default_style: dict, overrides: Optional[dict]) -> dict:
    st = dict(DEFAULT_STYLE)
    st.update(default_style or {})
    if overrides:
        for k, v in overrides.items():
            if k in DEFAULT_STYLE and v is not None:
                st[k] = v
    return st


def track_default_style(project: dict, track: int = 0) -> dict:
    """轨道默认样式：下层(0)继承 defaultStyle；上层(1)默认顶部对齐(valign=top)，并可由 project.trackStyles 独立覆盖。
    轨道样式相互独立，统一修改某一行不会影响另一行的字号/颜色/位置等。"""
    base = dict(project.get("defaultStyle") or {})
    ts = project.get("trackStyles")
    ov = {}
    if isinstance(ts, dict):
        raw = ts.get(str(int(track))) if int(track) in (0, 1) else None
        if int(track) in (0, 1) and isinstance(ts.get(int(track)), dict):
            raw = ts.get(int(track))
        if isinstance(raw, dict):
            ov = raw
    if int(track) == 1:
        base["valign"] = "top"  # 上层默认画面上方；若 trackStyles['1'] 中显式保存了 valign 则会被 ov 覆盖
    return effective_style(base, ov)


def _align_code(style: dict) -> int:
    hmap = {"left": 1, "center": 2, "right": 3}
    h = hmap.get(str(style.get("align", "center")), 2)
    if str(style.get("valign", "bottom")) == "top":
        return h + 6
    return h


def _clamp_style(st: dict) -> dict:
    out = dict(st)
    try:
        out["fontSize"] = max(12, min(160, int(round(float(out.get("fontSize", 44))))))
    except Exception:
        out["fontSize"] = 44
    try:
        out["outlineWidth"] = max(0.0, min(16.0, float(out.get("outlineWidth", 3.0))))
    except Exception:
        out["outlineWidth"] = 3.0
    try:
        out["opacity"] = max(0.0, min(1.0, float(out.get("opacity", 1.0))))
    except Exception:
        out["opacity"] = 1.0
    for k in ("bold", "italic", "underline", "fadeIn", "fadeOut"):
        out[k] = bool(out.get(k))
    for k in ("fadeInDuration", "fadeOutDuration"):
        try:
            out[k] = max(0.0, min(5.0, float(out.get(k, 0.30))))
        except Exception:
            out[k] = 0.30
    if out.get("align") not in ("left", "center", "right"):
        out["align"] = "center"
    if out.get("valign") not in ("bottom", "top"):
        out["valign"] = "bottom"
    px, py = out.get("posX"), out.get("posY")
    if px is None or py is None:
        out["posX"] = None
        out["posY"] = None
    else:
        try:
            out["posX"] = max(0.0, min(1.0, float(px)))
            out["posY"] = max(0.0, min(1.0, float(py)))
        except Exception:
            out["posX"] = None
            out["posY"] = None
    return out


def ass_escape(text: str) -> str:
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    t = t.replace("\\", "＼").replace("{", "｛").replace("}", "｝")
    t = t.replace("\n", "\\N")
    return t


def build_ass(project: dict) -> str:
    width = int(project.get("width") or 1920)
    height = int(project.get("height") or 1080)
    if width <= 0 or height <= 0:
        width, height = 1920, 1080
    scale = height / 1080.0
    default_style = _clamp_style(track_default_style(project, 0))
    margin_lr = max(10, int(round(width * 0.055)))
    margin_v = max(10, int(round(height * 0.055)))
    title = str(project.get("videoName") or project.get("title") or "Cangjie Subtitle").replace("\n", " ")
    lines: list[str] = []
    lines.append("[Script Info]")
    lines.append(f"Title: {title}")
    lines.append("ScriptType: v4.00+")
    lines.append("WrapStyle: 2")
    lines.append("ScaledBorderAndShadow: yes")
    lines.append("Collisions: Normal")
    lines.append(f"PlayResX: {width}")
    lines.append(f"PlayResY: {height}")
    lines.append("YCbCr Matrix: None")
    lines.append("")
    lines.append("[V4+ Styles]")
    lines.append("Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding")
    st = default_style
    font_name = sanitize_font_name(ASS_FONTS.get(st["font"], st["font"]) or "Noto Sans SC")
    primary = ass_color(st["textColor"], st.get("opacity", 1.0))
    outline = ass_color(st["outlineColor"], 1.0)
    bold = -1 if st.get("bold") else 0
    italic = -1 if st.get("italic") else 0
    underline = -1 if st.get("underline") else 0
    lines.append(
        f"Style: Default,{font_name},{round(st['fontSize'] * scale)}, {primary}, &H000000FF, {outline}, &H80000000, "
        f"{bold},{italic},{underline},0,100,100,0,0,1,{st['outlineWidth'] * scale:.2f},0,{_align_code(st)},{margin_lr},{margin_lr},{margin_v},1"
    )
    lines.append("")
    lines.append("[Events]")
    lines.append("Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text")
    for cue in project.get("cues") or []:
        try:
            start = float(cue.get("start", 0)); end = float(cue.get("end", 0))
        except Exception:
            continue
        if end <= start:
            continue
        text = str(cue.get("text") or "").strip()
        if not text:
            continue
        cue_track = 1 if int(cue.get("track") or 0) == 1 else 0
        cs = _clamp_style(effective_style(track_default_style(project, cue_track), cue.get("style") or {}))
        _font_choice = cs["font"]
        # 预设可选择独立的「导出字幕字体」：只影响 ASS 导出，不影响编辑器预览字体；空=跟随字幕字体
        _export_font = str(project.get("exportFont") or "").strip()
        if _export_font not in ("", "Microsoft YaHei", "SimHei", "SimSun", "Noto Sans SC", "Arial"):
            _export_font = ""   # 非法/未知导出字体名忽略，回退到该字幕自己的字体
        if _export_font:
            _font_choice = _export_font
        cs_font = sanitize_font_name(ASS_FONTS.get(_font_choice, _font_choice) or font_name)
        an = _align_code(cs)
        pos_tag = ""
        has_custom_pos = cs.get("posX") is not None and cs.get("posY") is not None
        if has_custom_pos:
            pos_tag = "\\pos(%d,%d)" % (int(round(cs["posX"] * width)), int(round(cs["posY"] * height)))
        # 上层轨道默认绘制在画面上方（通过轨道默认样式的 valign=top + \an 顶部对齐实现，并保留边距）；
        # 若用户为上层单独设置底部对齐或自由位置，则按用户样式显示。
        # 淡入 / 淡出独立开关与时长：ASS \fad(淡入ms,淡出ms)；总时长不超过本条字幕时长
        dur_ms = max(0, int(round((end - start) * 1000)))
        fade_in_ms = int(round(float(cs.get("fadeInDuration", 0.30)) * 1000)) if cs.get("fadeIn") else 0
        fade_out_ms = int(round(float(cs.get("fadeOutDuration", 0.30)) * 1000)) if cs.get("fadeOut") else 0
        fade_in_ms = max(0, min(dur_ms, fade_in_ms))
        fade_out_ms = max(0, min(dur_ms, fade_out_ms))
        if fade_in_ms + fade_out_ms > dur_ms and fade_in_ms + fade_out_ms > 0:
            k = dur_ms / float(fade_in_ms + fade_out_ms)
            fade_in_ms = int(fade_in_ms * k)
            fade_out_ms = int(fade_out_ms * k)
        fad_tag = f"\\fad({fade_in_ms},{fade_out_ms})" if (fade_in_ms or fade_out_ms) else ""
        tags = "{\\an%d%s%s\\fn%s\\fs%d\\b%d\\i%d\\u%d\\1c%s\\1a&H%02X&\\3c%s\\bord%.2f}" % (
            an, pos_tag, fad_tag, cs_font, round(cs["fontSize"] * scale),
            -1 if cs["bold"] else 0, -1 if cs["italic"] else 0, -1 if cs["underline"] else 0,
            ass_rgb(cs["textColor"]),
            int(round((1.0 - cs["opacity"]) * 255)),
            ass_rgb(cs["outlineColor"]),
            cs["outlineWidth"] * scale,
        )
        lines.append(f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Default,,0,0,0,,{tags}{ass_escape(text)}")
    lines.append("")
    return "\n".join(lines)


def build_srt(project: dict) -> str:
    blocks: list[str] = []
    idx = 1
    for cue in project.get("cues") or []:
        try:
            start = float(cue.get("start", 0)); end = float(cue.get("end", 0))
        except Exception:
            continue
        text = str(cue.get("text") or "").strip()
        if not text or end <= start:
            continue
        blocks.append(f"{idx}\n{srt_time(start)} --> {srt_time(end)}\n{text}\n")
        idx += 1
    return "\n".join(blocks)


def safe_stem(name: str) -> str:
    stem = Path(name).stem
    stem = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", stem).strip(" .")
    return stem[:120] or "subtitle"


def _write_unique_text(out_dir: Path, base: str, ext: str, content: str, encoding: str) -> Path:
    """写入导出字幕；若同名文件已存在，自动追加 (1)、(2)…序号，绝不覆盖已有文件。"""
    index = 0
    while True:
        name = f"{base}.{ext}" if index == 0 else f"{base} ({index}).{ext}"
        dest = out_dir / name
        try:
            with open(dest, "x", encoding=encoding, newline="\n") as fh:
                fh.write(content)
            return dest
        except FileExistsError:
            index += 1
            if index > 99999:
                raise SubtitleError(f"重名文件过多，无法导出：{base}.{ext}")


def export_project(project: dict, output_dir: str | Path, formats: Iterable[str]) -> list[str]:
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    base = safe_stem(project.get("videoName") or project.get("title") or project.get("id") or "subtitle")
    paths: list[str] = []
    for fmt in formats:
        fmt = str(fmt).lower()
        if fmt == "ass":
            dest = _write_unique_text(out_dir, base, "ass", build_ass(project), "utf-8")
            paths.append(str(dest))
        elif fmt == "srt":
            dest = _write_unique_text(out_dir, base, "srt", build_srt(project), "utf-8-sig")
            paths.append(str(dest))
        else:
            raise SubtitleError(f"不支持的导出格式：{fmt}")
    return paths
