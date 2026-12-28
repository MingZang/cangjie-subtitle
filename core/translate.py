# -*- coding: utf-8 -*-
"""仓颉字幕 · 日语 → 简体中文翻译（llama.cpp + Hy-MT3 GGUF，分批 + 前文语境 + 断点缓存）"""
from __future__ import annotations

import gc
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Callable, Optional

from .paths import MODELS_DIR, MT_MODELS, setup_runtime_dlls
from .subtitle import normalize_zh, normalize_ja
from .model_profiles import get_mt_profile, GO_RULE_SAFE, NO_CONTAM_RULE, PARTICLE_RULE_SAFE

STYLE_PROMPTS = {
    "natural": "口语化、自然流畅，像真人说话，符合中文字幕阅读习惯",
    "faithful": "忠实原文，尽量保留日语句子的信息与语气",
    "concise": "简洁精炼，适当压缩口语冗余，适合快语速字幕，但不遗漏关键信息",
}


class TranslateError(RuntimeError):
    pass


# 常见短语气词 / 应答的兜底中文映射：模型偶尔会漏翻或原样吐假名时，保证「啊」「诶」「嗯」等短语气也有中文译文。
_INTERJECTION_ZH = {
    "あ": "啊", "ああ": "啊啊", "あっ": "啊", "あん": "嗯", "あはは": "啊哈哈",
    "え": "诶", "ええ": "诶诶", "えっ": "诶", "えん": "嗯", "お": "哦", "おお": "哦",
    "うん": "嗯", "うんうん": "嗯嗯", "う": "嗯", "うっ": "唔", "うわ": "哇",
    "ん": "嗯", "んっ": "嗯", "は": "哈", "はあ": "哈啊", "はっ": "哈", "ふ": "呼",
    "ふーん": "哦～", "へえ": "诶", "へー": "诶——", "ほ": "哦", "ほら": "看", "ほらほら": "看啊看啊",
    "ねえ": "喂", "ねー": "喂", "おい": "喂", "おいおい": "喂喂", "こら": "喂", "おいこら": "喂喂",
    "もう": "真是的", "ちょっと": "等等", "ちょっと待って": "等等", "やだ": "讨厌", "いや": "不", "いやいや": "不不",
    "だめ": "不行", "いいよ": "好啊", "いいね": "不错呢", "いいぜ": "好啊", "すごい": "好厉害", "やば": "糟了", "やばい": "糟了",
    "ごめん": "抱歉", "ごめんなさい": "对不起", "ありがとう": "谢谢", "ありがとうございます": "非常感谢",
    "おはよう": "早上好", "おやすみ": "晚安", "ただいま": "我回来了", "おかえり": "你回来了",
    "いただきます": "我开动了", "ごちそうさま": "我吃好了", "まあ": "嘛", "まぁ": "嘛", "まじ": "真的", "マジ": "真的",
    "まじで": "真的假的", "マジで": "真的假的", "うそ": "不会吧", "嘘": "不会吧", "なるほど": "原来如此", "そう": "是啊",
    "そうだね": "是啊", "そうかな": "是吗", "ほんと": "真的", "ほんとう": "真的", "キャー": "呀——", "きゃー": "呀——",
    "はは": "哈哈", "ふふ": "呵呵", "む": "唔", "むっ": "唔", "よし": "好", "よーし": "好——", "いくよ": "上了哦",
    "いくぞ": "上吧", "がんばれ": "加油", "だいじょうぶ": "没事吧", "大丈夫": "没事", "おかしい": "奇怪", "こわい": "好可怕",
}


def _is_kana_only(s: str) -> bool:
    return bool(re.search(r"[\u3040-\u30ff]", s or "")) and not bool(re.search(r"[\u4e00-\u9fff]", s or ""))


def fallback_interjection(ja: str) -> str:
    """短语气词兜底翻译；查不到时返回空串（不编造普通句子的译文）。"""
    raw = normalize_ja(ja or "").strip()
    core = re.sub(r"[\s。、．，！？!?.,…‥~〜ーっッ「」『』（）()]+", "", raw)
    zh = _INTERJECTION_ZH.get(core) or _INTERJECTION_ZH.get(raw) or ""
    if not zh:
        return ""
    if re.search(r"[?？]", raw) and not re.search(r"[?？]", zh):
        zh += "？"
    elif re.search(r"[!！]", raw) and not re.search(r"[!！]", zh):
        zh += "！"
    return normalize_zh(zh)


def make_translation_blocks(cues: list[dict], max_cues: int = 8, max_chars: int = 240) -> list[list[int]]:
    """把相邻字幕条分组翻译（保证每条都有对应译文，同时给模型足够上下文）。返回 cue 下标列表。"""
    blocks: list[list[int]] = []
    cur: list[int] = []
    cur_chars = 0
    for i, c in enumerate(cues):
        ja = c.get("ja") or ""
        n = len(re.sub(r"\s+", "", ja))
        gap = (float(c.get("start", 0)) - float(cues[i - 1].get("end", 0))) if i > 0 else 0.0
        if cur and (len(cur) >= max_cues or cur_chars + n > max_chars or gap > 1.6):
            blocks.append(cur)
            cur = []
            cur_chars = 0
        cur.append(i)
        cur_chars += n
    if cur:
        blocks.append(cur)
    return blocks


def build_batch_prompt(lines: list[str], context_pairs: list[tuple[str, str]], style_id: str, context_lines: int,
                       tones: Optional[list[str]] = None, profile: Optional[dict] = None) -> str:
    """批量翻译提示。逐句语气分析已移除，不再注入废弃的语气参考说明；只保留会影响译文质量的约束。"""
    style_text = STYLE_PROMPTS.get(style_id, STYLE_PROMPTS["natural"])
    prof = profile or {}
    go_rule = prof.get('go_rule', GO_RULE_SAFE); no_contam = prof.get('no_contam_rule', NO_CONTAM_RULE); particle_rule = prof.get('particle_rule', PARTICLE_RULE_SAFE)
    parts: list[str] = []
    if context_lines > 0 and context_pairs:
        ctx = "\n".join(f"日语：{ja}\n中文：{zh}" for ja, zh in context_pairs[-context_lines:])
        parts.append("【前文参考】\n" + ctx)
    parts.append(
        "【翻译任务】\n"
        f"把下面带编号的日语字幕逐条译成简体中文。风格：{style_text}。\n"
        "要求：忠实完整，不遗漏、不添加、不解释；自然口语，适合字幕阅读。简短语气词和应答也必须译成中文"
        "（あ→啊、ああ→啊啊、あっ→啊、え→诶、え?→诶？、うん→嗯、はあ→哈啊、おい→喂、ねえ→喂、ほら→看、もう→真是的、ちょっと→等等），不能省略、不能只留标点或原样保留假名。\n"
        f"{go_rule}\n{no_contam}\n{particle_rule}\n"
        "输出格式：行数、编号、顺序必须与输入一致；每行以对应的 <<<编号>>> 开头，只写译文；不要输出原文、解释或多余内容，译文不能带任何语气/情绪标注。"
    )
    body_lines = [f"<<<{i + 1}>>>{text}" for i, text in enumerate(lines)]
    parts.append("【待翻译字幕】\n" + "\n".join(body_lines) + "\n\n【译文】")
    return "\n\n".join(parts)


def build_single_prompt(ja: str, context_pairs: list[tuple[str, str]], style_id: str, context_lines: int,
                        tone: str = "", profile: Optional[dict] = None) -> str:
    """批量输出缺行时的单句补翻提示（同样不再带废弃的语气分析）。"""
    style_text = STYLE_PROMPTS.get(style_id, STYLE_PROMPTS["natural"])
    prof = profile or {}
    go_rule = prof.get('go_rule', GO_RULE_SAFE); no_contam = prof.get('no_contam_rule', NO_CONTAM_RULE); particle_rule = prof.get('particle_rule', PARTICLE_RULE_SAFE)
    parts: list[str] = []
    if context_lines > 0 and context_pairs:
        ctx = "\n".join(f"日语：{ja0}\n中文：{zh0}" for ja0, zh0 in context_pairs[-min(context_lines, 3):])
        parts.append("【前文参考】\n" + ctx)
    parts.append(
        f"把下面的日语字幕译成简体中文。风格：{style_text}。只输出译文，不要解释，不要输出原文。\n"
        "要求：忠实完整、自然口语。简短语气词/应答必须译成中文（あ→啊、え→诶、うん→嗯、はあ→哈啊、おい→喂、ねえ→喂、ほら→看、もう→真是的），不能省略、只输出标点或保留假名。\n"
        f"{particle_rule}\n{go_rule}\n{no_contam}\n"
        f"只输出字幕正文，不要带语气/情绪标注。\n\n{ja}"
    )
    return "\n\n".join(parts)


def build_tone_prompt(lines: list[str], prev_tones: list[tuple[str, str]], context_lines: int) -> str:
    """逐句语气分析提示（发生在翻译之前）：判断每句话的情绪、强度、说话方式、意图。
    语气只作为后续翻译/优化的内部参考，不允许写进字幕正文。"""
    parts: list[str] = []
    if context_lines > 0 and prev_tones:
        ctx = "\n".join(f"日语：{ja}\n语气：{tone}" for ja, tone in prev_tones[-context_lines:])
        parts.append("【前文参考（日语与已经分析好的语气，用于保持语气连贯）】\n" + ctx)
    parts.append(
        "【逐句语气分析任务】\n"
        "你是日语口语语气分析员。请对下面每条日语字幕**先判断语气**，只输出语气分析，不要翻译整句台词：\n"
        "- **情绪**：最贴切的情绪词，可多个（如 平静、开心、兴奋、惊讶、慌张、害怕、愤怒、委屈、无奈、认真、温柔、害羞、撒娇、挑逗、暧昧、情欲、痛苦、厌恶、自嘲、吐槽、调侃、犹豫、期待、失落、安心等）；\n"
        "- **强度**：弱 / 中 / 强；\n"
        "- **方式**：说话方式与声音表现（如 口语随意、礼貌敬语、急促、拖长音、低声、耳语、笑、喘息、停顿、结巴、命令、疑问、感叹、自言自语、吐槽、边哭边说等）；\n"
        "- **意图**：说话人想表达什么、对谁说的，用简短中文短语（如“向对方抱怨”“自嘲自己彻底完蛋了”“撒娇请求对方留下”“逞强掩饰害羞”“惊讶确认”）。\n"
        "- **语气词**：列出本句出现的日语语气词/感叹词/终助词原文（如 あ、ああ、え、え?、うん、はあ、おい、ねえ、ほら、もう、まぁ、ちょっと、いや、ね、よ、な、の、か、わ、ぞ、ぜ、さ、かな、よね、じゃん、笑い声/喘息等；重复出现的也按原样列出；没有就写“无”）。这些语气词是必须被中文保留的语气信息，绝不能忽略或省略。\n"
        "要求：结合前后文与说话人关系判断，不剧透后文；简短语气词、笑声、喘息、停顿也要判断情绪；不要把整句翻译成中文，也不要输出字幕正文；若实在中性，用 情绪=中性、强度=中、方式=平淡陈述、意图=陈述事实、语气词=无。\n"
        "严格约束：必须保留每行开头的 <<<编号>>> 标记，条数、编号、顺序完全一致；每条只输出一行，格式固定为："
        "`情绪=...；强度=...；方式=...；意图=...；语气词=...`，不要输出解释、编号说明或额外内容。"
    )
    body = "\n".join(f"<<<{i + 1}>>>{text}" for i, text in enumerate(lines))
    parts.append("【待分析字幕】\n" + body + "\n\n【语气分析结果】")
    return "\n\n".join(parts)


def make_polish_blocks(cues: list[dict], max_cues: int = 6, max_chars: int = 260) -> list[list[int]]:
    """把相邻字幕分组做语境文本优化（与翻译分块类似，按时间/字符数切组）。"""
    blocks: list[list[int]] = []
    cur: list[int] = []
    cur_chars = 0
    for i, c in enumerate(cues):
        ja = c.get("ja") or ""; zh = c.get("text") or ""
        n = len(re.sub(r"\s+", "", ja)) + len(re.sub(r"\s+", "", zh))
        gap = (float(c.get("start", 0)) - float(cues[i - 1].get("end", 0))) if i > 0 else 0.0
        if cur and (len(cur) >= max_cues or cur_chars + n > max_chars or gap > 1.6):
            blocks.append(cur); cur = []; cur_chars = 0
        cur.append(i); cur_chars += n
    if cur:
        blocks.append(cur)
    return blocks


def build_polish_prompt(items: list[tuple[str, str, str]], context_pairs: list[tuple[str, str, str]],
                        style_id: str, context_lines: int,
                        next_pairs: Optional[list[tuple[str, str, str]]] = None,
                        expanded_context: bool = False, profile: Optional[dict] = None) -> str:
    """台词优化提示：逐条优化当前中文译文，输出优化后的整句；上下文只用于理解，不得串条。"""
    style_text = STYLE_PROMPTS.get(style_id, STYLE_PROMPTS["natural"])
    prof = profile or {}
    go_rule = prof.get("go_rule", GO_RULE_SAFE); no_contam = prof.get("no_contam_rule", NO_CONTAM_RULE); particle_rule = prof.get("particle_rule", PARTICLE_RULE_SAFE)
    minimal = bool(prof.get("polish_minimal"))

    def fmt_ctx(pair) -> str:
        ja = pair[0] if len(pair) > 0 else ""
        zh = pair[1] if len(pair) > 1 else ""
        return f"日语：{ja}\n中文：{zh}"

    parts: list[str] = []
    if context_lines > 0 and context_pairs:
        ctx = "\n".join(fmt_ctx(p) for p in context_pairs[-context_lines:])
        parts.append("【前文参考（已优化，保持一致）】\n" + ctx)
    if next_pairs:
        ctx_next = "\n".join(fmt_ctx(p) for p in next_pairs[:max(1, len(next_pairs))])
        parts.append("【后文参考（仅理解语境，不要翻译或输出）】\n" + ctx_next)
    if expanded_context:
        parts.append("（已提供更长前后文，请重新判断当前句含义。）")
    parts.append(
        "【台词优化】\n"
        "你是中文字幕台词编辑。结合前后文，只优化当前这一条中文译文；已经准确自然就原样输出。\n"
        "1) 自然口语、顺口易懂：去书面腔、翻译腔和生硬直译；可补必要的主语/宾语/指代，让观众看懂，不留半截话。\n"
        "2) 忠实原意：结合语境辨义，不增删事实、不编造剧情、不改变态度和情绪强弱；保持称呼、人名、专有名词一致，不剧透后文。\n"
        "3) 字幕简洁、优先短句，但不要为简短删掉关键信息。\n"
        "4) 严禁合并/串条：每次只输出当前这一条，不能带入前后句内容，不能改写成多条，不能删除本条。\n"
        f"5) {'只做最小必要修改；当前译文准确通顺就原样输出，不要新增原文没有的语气词或口癖。' if minimal else '只做最小必要修改，不要为改而改；原文没有的语气词或口癖不要新增。'}\n"
        f"{go_rule}\n{no_contam}\n{particle_rule}\n"
        "6) 反复读上下文仍无法确定含义时不要猜测：只输出 `<<<编号>>>[NEED_CONTEXT]`，系统会提供更长上下文重试；仍不确定则保留原译文。\n"
        f"口语风格参考：{style_text}。\n"
        "严格格式：保留每行开头的 <<<编号>>>，条数、编号和顺序一致；每条只输出一行优化后的中文译文，不要原文、解释或语气标注。"
    )
    body_parts = []
    for i, item in enumerate(items):
        ja = item[0] if len(item) > 0 else ""
        zh = item[1] if len(item) > 1 else ""
        body_parts.append(f"<<<{i + 1}>>>日语：{ja}\n当前译文：{zh}")
    parts.append("【待优化字幕】\n" + "\n".join(body_parts) + "\n\n【优化结果】")
    return "\n\n".join(parts)


def parse_batch_output(text: str, count: int) -> dict[int, str]:
    """解析 <<<编号>>> 标记输出；返回 {编号: 译文}（可能缺少部分编号，由调用者补翻）。"""
    result: dict[int, str] = {}
    if not text:
        return result
    parts = re.split(r"<<<\s*(\d+)\s*>>>", text)
    for i in range(1, len(parts) - 1, 2):
        try:
            idx = int(parts[i])
        except Exception:
            continue
        val = parts[i + 1]
        if val is None:
            continue
        val = normalize_zh(val)
        if 1 <= idx <= count and idx not in result and val:
            result[idx] = val
    return result


def _clean_single(text: str) -> str:
    t = normalize_zh(text or "")
    t = re.sub(r"^\s*(译文|翻译|中文)\s*[:：]\s*", "", t)
    t = t.strip().strip('"“”')
    return normalize_zh(t)


# 中文语气词/感叹词（用于校验优化前后是否被删除；按长度从长到短匹配，统计非重叠次数）
_ZH_INTERJECTIONS = [
    "真是的", "哎呀", "哎哟", "天哪", "好吧", "行吧", "对吧", "是吧", "不是吧", "不会吧", "我的天",
    "啊", "呀", "呢", "吧", "嘛", "哦", "喔", "噢", "嗯", "呃", "额", "诶", "欸", "哎", "唉", "喂",
    "哈", "嘿", "哼", "呵", "哇", "呜", "唔", "哟", "啦", "咯", "喽", "咧", "呗", "呐", "咦", "诶", "呸",
    "嗯哼", "哎呀呀", "哈哈哈", "呵呵", "嘿嘿", "哇塞", "好家伙", "得了", "够了", "算了", "糟了",
]
_ZH_INTERJECTIONS = sorted(set(_ZH_INTERJECTIONS), key=len, reverse=True)

# 日语开头常见语气词/感叹词（按长度倒序做前缀匹配；仅用于翻译结果缺失时的兜底保留）
_JP_LEADING_INTERJECTIONS = sorted([
    "ああ", "あっ", "あ", "ええ", "えっ", "え", "うんうん", "うん", "はあ", "はぁ", "はっ", "は",
    "おいおい", "おい", "ねえ", "ねー", "ほらほら", "ほら", "もう", "まあ", "まぁ", "ちょっと", "いやいや", "いや",
    "やだ", "やだー", "だめ", "ごめんなさい", "ごめん", "ありがとう", "おはよう", "おやすみ", "ただいま",
    "おかえり", "いただきます", "ごちそうさま", "おお", "うわ", "へえ", "へー", "ふーん", "こら", "あはは", "はは", "ふふ",
    "なに", "なんだ", "えっと", "あの", "その", "うーん", "うんと", "まじ", "マジ", "おっと", "よし", "よーし",
    "いくぞ", "いくよ", "がんばれ", "だいじょうぶ", "大丈夫", "こわい", "おかしい", "お願い", "おねがい",
], key=len, reverse=True)
_JP_TAIL_PARTICLE_ZH = {
    "ね": "呢", "よ": "哦", "な": "啊", "か": "吗", "の": "呢", "わ": "哦", "ぞ": "哦", "ぜ": "吧", "さ": "嘛",
    "かな": "吧", "かなあ": "吧", "よね": "吧", "のね": "呢", "じゃん": "嘛", "でしょ": "吧", "でしょう": "吧",
    "もん": "嘛", "かしら": "吧", "っけ": "来着",
}


def _count_zh_interjections(text: str) -> dict[str, int]:
    """统计中文文本里各语气词/感叹词出现次数（非重叠，长词优先）。"""
    t = text or ""
    counts: dict[str, int] = {}
    i = 0
    while i < len(t):
        hit = None
        for tok in _ZH_INTERJECTIONS:
            if t.startswith(tok, i):
                hit = tok; break
        if hit:
            counts[hit] = counts.get(hit, 0) + 1
            i += len(hit)
        else:
            i += 1
    return counts


def _lost_interjections(original: str, candidate: str) -> list[str]:
    """返回 candidate 相比 original 丢失的语气词列表（任何原本存在的语气词都不允许被删掉）。"""
    before = _count_zh_interjections(original)
    after = _count_zh_interjections(candidate)
    return [tok for tok, n in before.items() if after.get(tok, 0) < n]


def _has_zh_interjection(text: str) -> bool:
    return bool(_count_zh_interjections(text))


def _ensure_jp_interjections(ja: str, zh: str) -> str:
    """翻译结果完全漏掉语气词时的兜底保留：
    若日语开头有独立语气词（あ、え?、うん、はあ…）而中文一个语气词都没有，则补上对应中文语气词；
    若句尾有终助词（ね/よ/な/か…）而中文没有任何语气词，则补上对应中文句尾语气词。
    只在“完全没有”时兜底，不干扰正常翻译。"""
    text = (zh or "").strip()
    if not text or _has_zh_interjection(text):
        return text
    rest = (ja or "").strip()
    leading: list[str] = []
    guard = 0
    while rest and guard < 4:
        guard += 1
        hit = None
        for tok in _JP_LEADING_INTERJECTIONS:
            if rest.startswith(tok) and (len(rest) == len(tok) or rest[len(tok)] in "、。，！？!?…‥~〜 　,."):
                hit = tok; break
        if not hit:
            break
        fb = fallback_interjection(hit)
        if fb:
            fb = re.sub(r"[\s。、！？!?.,…]+$", "", fb)
            if fb:
                leading.append(fb)
        rest = rest[len(hit):].lstrip("、。，！？!?…‥~〜 　,.")
    if leading:
        return "".join(f"{x}，" for x in leading) + text
    m = re.search(r"(かなあ|かな|よね|のね|じゃん|でしょ|でしょう|もん|かしら|っけ|ね|よ|な|か|の|わ|ぞ|ぜ|さ)[。！？!?…‥~〜\s]*$", ja or "")
    if m and m.group(1) in _JP_TAIL_PARTICLE_ZH:
        return text + _JP_TAIL_PARTICLE_ZH[m.group(1)]
    return text


_JP_TONE_PARTICLE_WHITELIST = set(_JP_LEADING_INTERJECTIONS) | set(_JP_TAIL_PARTICLE_ZH.keys()) | {
    "ね", "よ", "な", "か", "の", "わ", "ぞ", "ぜ", "さ", "は", "も", "かな", "よね", "じゃん", "でしょ",
    "でしょう", "もん", "かしら", "っけ", "あはは", "あははは", "はは", "ははは", "ふふ", "ふふふ", "笑", "笑い",
    "笑い声", "笑い声", "笑声", "喘息", "吐息", "停顿", "沉默", "泣き声", "呜咽", "感叹", "感叹词", "语气词",
} | set(_ZH_INTERJECTIONS)


def _sanitize_tone_particles(tone: str, ja: str = "") -> str:
    """规整语气分析里的『语气词=...』字段：只保留真正需要保留的日语语气词/感叹词/终助词
    （以及笑声/喘息/停顿等描述），过滤模型误列进去的普通词/代词/动词（如 やっべー、うち、これ、終わった）
    以及原句里并不存在的语气词（如幻觉出的 ね）。
    否则翻译提示会误要求保留这些实词/假名，导致日语原文被夹进中文字幕。"""
    t = str(tone or "").strip()
    if not t:
        return t
    m = re.search(r"语气词\s*[=：:]\s*([^；;]*)", t)
    if not m:
        return t
    raw = m.group(1)
    ja_clean = re.sub(r"[\s。、！？!?…‥~〜「」『』（）()\[\]【】]+", "", ja or "")
    keep: list[str] = []
    descriptive = {"笑", "笑い", "笑い声", "笑声", "喘息", "吐息", "停顿", "沉默", "泣き声", "呜咽", "感叹", "感叹词", "语气词"}
    for item in re.split(r"[、,，/／\s]+", raw):
        core = re.sub(r"[。！？!?…‥~〜「」『』（）()\[\]【】]+", "", item).strip()
        if not core or core in ("无", "無", "none", "无语气词", "没有"):
            continue
        if core in descriptive or core in _ZH_INTERJECTIONS:
            ok = True
        else:
            ok = core in _JP_TONE_PARTICLE_WHITELIST
            if not ok:
                # 重复/拖长的笑声、喘息、惊讶等声音（如 あははは、はぁはぁ、うんうん、ええっ）允许保留
                if re.fullmatch(r"(?:あは|はは|ふふ|うふ|ああ+|ええ+|うん+|はあ+|はぁ+|へー+|ふーん|ねえ+|ねー+|おい+|ほら+|あっ+|えっ+|うわ+|おお+|ん+|っ)+", core):
                    ok = True
            # 语气词必须真实存在于当前日语句子中（避免模型凭空塞入 ね/よ 等导致中文夹带假名）
            if ok and ja_clean and core not in ja_clean:
                ok = False
        if ok and core not in keep:
            keep.append(core)
    return (t[:m.start(1)] + ("、".join(keep) if keep else "无") + t[m.end(1):]).strip()


def _kana_phrase_to_zh(t: str) -> str:
    """常见假名语气词/笑声/拟声词的确定性中文对应（用于清理中文里的重复假名或纯假名行）。"""
    reps = [
        ("んふふふ", "嘿嘿嘿"), ("んふふ", "嘿嘿"), ("ふふふ", "呵呵呵"), ("ふふ", "呵呵"),
        ("にゃ", "喵"), ("ニャ", "喵"), ("ぺろぺろ", "舔来舔去"), ("ペロペロ", "舔来舔去"),
        ("ちょっと", "等等"), ("ちょっと待って", "等等我"), ("ちょ", "等"), ("チョ", "等"),
        ("ほら", "看吧"), ("ほらほら", "看吧看吧"), ("ねえ", "喂"), ("ねー", "喂"), ("ねぇ", "喂"),
        ("じゃん", "嘛"), ("でしょ", "对吧"), ("よね", "对吧"), ("いや", "不是"), ("うふん", "嗯哼"),
        ("うんうん", "嗯嗯"), ("うん", "嗯"), ("もう", "真是的"), ("やだ", "不要"), ("だめ", "不行"),
        ("ごめん", "对不起"), ("ありがとう", "谢谢"), ("はぁ", "哈啊"), ("はあ", "哈啊"),
        ("ああ", "啊啊"), ("あっ", "啊"), ("ええ", "诶诶"), ("えっ", "诶"), ("えー", "诶"),
        ("おい", "喂"), ("まあ", "嘛"), ("まぁ", "嘛"), ("よし", "好"), ("よーし", "好嘞"),
        ("あはは", "哈哈哈"), ("はは", "哈哈"), ("へえ", "哦"), ("へー", "哦"), ("おお", "哦"),
        ("うわ", "哇"), ("うーん", "嗯"), ("うんと", "嗯"), ("こら", "喂"), ("まじ", "真的假的"),
        ("まじ", "真的假的"), ("マジ", "真的假的"), ("うそ", "骗人"), ("なるほど", "原来如此"),
    ]
    out = t
    for a, b in reps:
        if a in out:
            out = out.replace(a, b)
    return out


def _strip_leaked_jp(text: str) -> str:
    """清理译文里未翻译干净的日语假名残留 / 重复假名 / 语气标注：
    - 删除任何位置上模型抄回的语气分析标签（情绪/语气/语气词/强度/方式/意图等）；
    - 中文正文中夹带的常见假名声词先替换为中文（ほら→看吧、んふふ→嘿嘿、ちょっと→等等、ニャ→喵…），
      再清除剩余的平假名助词/敬称后缀（如 さん/ね/よ/じゃん…）与多余标点；引号内用于解释/名称的日语保留；
    - 纯假名行用对应中文笑声/语气词/拟声词兜底翻译。
    不删除假名专有名词（片假名姓名/店名等保留或由模型音译）。"""
    raw = normalize_zh(text or "").strip()
    if not raw:
        return raw
    # 1) 先去掉语气分析标签（可能是 [语气词=うん；]、[语气词=无]、【情绪=…】等任意位置形式）
    raw = _strip_tone_annotations(raw)
    has_zh = bool(re.search(r"[\u4e00-\u9fff]", raw))
    has_kana = bool(re.search(r"[\u3040-\u30ff]", raw))
    if not has_kana:
        return raw
    # 2) 纯假名（可带标点）行：直接按常见中文对应翻译；无法识别则保留原文
    if not has_zh:
        q = _kana_phrase_to_zh(raw)
        q = re.sub(r"[\s。、！？!?,.…‥~〜”’\"'「」『』]+$", "", q).strip()
        if q and not re.search(r"[\u3040-\u30ff]", q):
            return q
        return raw
    # 3) 中文+假名混合：保护引号内被解释/称呼的日语（如 “ペロペロ”是什么意思）
    protected: list[str] = []
    def _protect(m):
        protected.append(m.group(0)); return f"\u0001{len(protected)-1}\u0001"
    t = re.sub(r"“[^”]{1,30}”|「[^」]{1,30}」|『[^』]{1,30}』", _protect, raw)
    # 常见假名声词/语气词先替换成中文，避免整段被删掉导致句子缺词
    t = _kana_phrase_to_zh(t)
    # 4) 清除剩余平假名（助词、敬称后缀、假名语尾等）与紧邻多余标点
    t = re.sub(r"[ぁ-ん]+", "", t)
    # 单独的片假名长音/中点残留清理（不动片假名专名）
    t = re.sub(r"(?<=[\u4e00-\u9fff])[ー・]+(?=[，,。！？!?\s]|$)", "", t)
    # 5) 清理标点与空白
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"([，,、])\s*([，,、])+", r"\1", t)
    t = re.sub(r"[，,、]\s*([。！？!?])", r"\1", t)
    t = re.sub(r"^[，,、。；;\s]+", "", t)
    t = re.sub(r"\s+([。！？!?，,])", r"\1", t)
    for i, q in enumerate(protected):
        t = t.replace(f"\u0001{i}\u0001", q)
    return t.strip()


# 中文用词强制规则：「走」→「去」（仅保留明确表示步行/固定词语的若干搭配）
_GO_KEEP_WORDS = sorted([
    "走路", "行走", "走道", "走廊", "走开", "走掉", "走散", "走失", "走丢", "走私", "走漏", "走样",
    "走神", "走心", "走运", "走访", "走亲戚", "走读", "走卒", "走狗", "走马观花", "走投无路",
    "走钢丝", "走弯路", "走捷径", "走形式", "走流程", "走红", "走俏", "走低", "走高", "走势", "走时",
    "走漏风声", "走一步看一步", "走为上策", "走调", "走板", "走味", "走色",
], key=len, reverse=True)


def _normalize_go_to_qu(text: str) -> str:
    """字幕用词规则：表示前往/去做某事的「走」统一改成「去」（如 我走了→我去了、走吧→去吧、一起走→一起去）；
    明确表示步行/固定表达（走路、走开、走散、走神等）保留。"""
    t = text or ""
    if "走" not in t:
        return t
    out: list[str] = []
    i = 0
    while i < len(t):
        hit = None
        for w in _GO_KEEP_WORDS:
            if t.startswith(w, i):
                hit = w
                break
        if hit:
            out.append(hit); i += len(hit)
        elif t[i] == "走":
            out.append("去"); i += 1
        else:
            out.append(t[i]); i += 1
    return "".join(out)


def clean_model_output(ja: str, text: str, profile: Optional[dict] = None) -> str:
    """按翻译模型 profile 清理译文：只剥离模型幻觉出的『去，』前缀、虚构句尾口癖和完全重复子句。"""
    prof = profile or {}
    s = str(text or "").strip()
    if not s:
        return s
    s = _strip_tone_annotations(s)
    s = _strip_leaked_jp(s)
    if prof.get("strip_injected_qu", True):
        ja_has_go = bool(re.search(r"行[くこうっけこ]|いく|いこう|いって|来", ja or ""))
        if not ja_has_go:
            # 清理模型幻觉注入的“去，”前缀/句中口癖（原文没有行く相关语义时）
            s = re.sub(r"(^|[，,。！？!?]\s*)去[，,、]\s*", r"\1", s)
    if prof.get("strip_fake_particles", True):
        ja_core = re.sub(r"[\s。！？!?、，,～…〜~]+$", "", str(ja or ""))
        ja_has_particle = bool(re.search(r"[ねよなわぞぜ]$", ja_core))
        if not ja_has_particle:
            s = re.sub(r"(?:呀|啦|吗|啊)嘛(?=[，,。！？!?～…\s]|$)", "", s)
            s = re.sub(r"(?:呀|啦)哦(?=[，,。！？!?～…\s]|$)", "", s)
    if prof.get("dedupe_repeated_clauses", True):
        parts = re.split(r"([，,。！？!?])", s)
        clauses = [parts[i].strip() for i in range(0, len(parts), 2) if parts[i].strip()]
        if len(clauses) >= 2 and len(set(clauses)) == 1:
            end_punct = ""
            for i in range(len(parts) - 1, -1, -1):
                if parts[i] in "，,。！？!?":
                    end_punct = parts[i]; break
            s = clauses[0] + end_punct
    s = re.sub(r"[，,]{2,}", "，", s)
    s = re.sub(r"[。]{2,}", "。", s)
    return s.strip()


def _strip_tone_annotations(text: str) -> str:
    """防止模型把语气分析写进字幕：删除任意位置的【情绪=…】【语气词=うん；】[语气词=无] 等标签。
    只删除带语气/情绪/强度/方式/意图/语气词/Emotion/Tone 等关键字的方括号标签，不动正常台词括号内容。"""
    t = normalize_zh(text or "")
    label = r"(?:情绪|语气|语气词|语气参考|当前语气|强度|方式|意图|emotion|tone|particles?|interjections?)"
    tag_re = re.compile(r"[\[【（(]\s*" + label + r"\s*[=：:][^\]】）)]*[\]】）)]", re.I)
    prev = None
    while prev != t:
        prev = t
        t = tag_re.sub("", t)
        t = re.sub(r"^\s*" + label + r"\s*[=：:][^；;，,。！？!?]*[；;]\s*", "", t, flags=re.I)
        t = re.sub(r"^\s*" + label + r"\s*[=：:]\s*", "", t, flags=re.I)
    # 未闭合的半截标签（模型截断）
    t = re.sub(r"[\[【（(]\s*" + label + r"\s*[=：:][^\]】）)]*$", "", t, flags=re.I)
    t = re.sub(r"\s+", " ", t)
    # 只清理标签移除后最前面的空白/分隔标点；保留台词本身的句尾逗号、句号等标点
    return t.lstrip(" \t\r\n,，、;；").strip()


class HyTranslator:
    def __init__(self, model_id: str, verbose: bool = False):
        setup_runtime_dlls()
        if model_id not in MT_MODELS:
            raise TranslateError(f"未知的翻译模型：{model_id}")
        path = MODELS_DIR / MT_MODELS[model_id]["file"]
        if not path.exists():
            raise TranslateError(f"找不到翻译模型文件：{path}")
        self.model_id = model_id
        self.profile = get_mt_profile(model_id)
        self.path = path
        self.llm = None
        self.verbose = verbose

    def _ensure_model(self) -> None:
        """真正需要翻译时才加载模型；全部命中缓存时不占用显存/时间（重新排版用）。"""
        if self.llm is not None:
            return
        try:
            from llama_cpp import Llama
            try:
                self.llm = Llama(model_path=str(self.path), n_gpu_layers=-1, n_ctx=4096, n_batch=512,
                                 verbose=self.verbose, seed=20261224)
            except Exception as e_gpu:  # noqa: BLE001
                # GPU 不可用时回退 CPU（会明显更慢，但保证可用）
                try:
                    self.llm = Llama(model_path=str(self.path), n_gpu_layers=0, n_ctx=2048, n_batch=256, verbose=False)
                except Exception as e_cpu:  # noqa: BLE001
                    raise TranslateError(f"无法加载翻译模型：{e_gpu} / {e_cpu}")
        except TranslateError:
            raise
        except Exception as e:  # noqa: BLE001
            raise TranslateError(f"无法加载翻译模型：{e}")

    def _chat(self, prompt: str, max_tokens: int = 768) -> str:
        self._ensure_model()
        prof = self.profile
        out = self.llm.create_chat_completion(
            messages=[{"role": "user", "content": prompt}],
            temperature=float(prof.get("temperature", 0.7)), top_p=float(prof.get("top_p", 0.6)),
            top_k=int(prof.get("top_k", 20)), repeat_penalty=float(prof.get("repeat_penalty", 1.05)),
            max_tokens=int(max_tokens),
        )
        try:
            return (out["choices"][0]["message"]["content"] or "").strip()
        except Exception:
            return ""

    def analyze_tones(self, cues: list[dict], preset: dict, work_dir: str | Path,
                      progress_cb: Optional[Callable[[float, int, int], None]] = None) -> None:
        """翻译前的逐句语气分析：先判断每句话的情绪/强度/说话方式/意图，写入 cues[i]['tone']。
        语气仅作为内部参考传给翻译与台词优化，绝不写进字幕正文。缓存到 work_dir/tones。"""
        if not self.profile.get("tone_enabled", True):
            # 小模型方案：跳过逐句语气分析，直接采用自然语气；避免小模型语气标签污染译文
            for c in cues:
                c["tone"] = ""
            return
        context_lines = max(0, min(int(self.profile.get("tone_context_max", 6)), int(preset.get("contextLines") if preset.get("contextLines") is not None else 6)))
        max_cues = int(preset.get("_toneBatchCues") or self.profile.get("tone_batch_cues", 8))
        max_chars = int(preset.get("_toneBatchChars") or self.profile.get("tone_batch_chars", 240))
        blocks = make_translation_blocks(cues, max_cues=max_cues, max_chars=max_chars)
        cache_dir = Path(work_dir) / "tones"
        cache_dir.mkdir(parents=True, exist_ok=True)
        prev_tones: list[tuple[str, str]] = []
        total = len(blocks)
        for bi, idxs in enumerate(blocks):
            lines = [cues[i].get("ja") or "" for i in idxs]
            block_key = hashlib.sha1(json.dumps(["v6-tone-" + self.profile["cache_version"], lines, context_lines,
                                                 [list(p) for p in prev_tones[-context_lines:] if context_lines > 0]],
                                                ensure_ascii=False).encode("utf-8")).hexdigest()
            cache_file = cache_dir / f"block_{bi:04d}.json"
            tone_list: Optional[list[str]] = None
            if cache_file.exists():
                try:
                    data = json.loads(cache_file.read_text(encoding="utf-8"))
                    if data.get("key") == block_key and isinstance(data.get("tones"), list) and len(data["tones"]) == len(idxs) and all(isinstance(x, str) for x in data["tones"]):
                        tone_list = data["tones"]
                except Exception:
                    tone_list = None
            if tone_list is None:
                prompt = build_tone_prompt(lines, prev_tones, context_lines)
                total_chars = sum(len(x) for x in lines)
                max_tokens = max(160, min(1280, 120 + int(total_chars * 2.2)))
                parsed: dict[int, str] = {}
                for _attempt in range(2):
                    raw = self._chat(prompt, max_tokens=max_tokens)
                    parsed = parse_batch_output(raw, len(lines))
                    if len(parsed) == len(lines):
                        break
                tone_list = []
                for i, idx in enumerate(idxs):
                    val = normalize_zh(parsed.get(i + 1, "") or "")
                    if not val or len(val) > 180 or (_is_kana_only(val) and len(re.sub(r"\s+", "", val)) > 8):
                        val = "情绪=中性；强度=中；方式=口语陈述；意图=按原文表达；语气词=无"
                    val = _sanitize_tone_particles(val, lines[i])
                    # 语音分析绝不写入字幕正文：只保存在 cue.tone 元数据中
                    tone_list.append(val)
                tmp = cache_file.with_suffix(".json.tmp")
                tmp.write_text(json.dumps({"key": block_key, "tones": tone_list}, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, cache_file)
            for i, idx in enumerate(idxs):
                tone = str(tone_list[i] or "").strip() or "情绪=中性；强度=中；方式=口语陈述；意图=按原文表达；语气词=无"
                cues[idx]["tone"] = tone
                prev_tones.append((lines[i], tone))
            if progress_cb:
                try:
                    progress_cb((bi + 1) / max(1, total), bi + 1, total)
                except Exception:
                    pass

    def translate_blocks(self, cues: list[dict], preset: dict, work_dir: str | Path,
                         progress_cb: Optional[Callable[[float, int, int], None]] = None) -> None:
        """就地为 cues 写入 text（中文译文）；每块缓存到 work_dir/mt/block_XXX.json 便于断点续跑。"""
        style_id = preset.get("translateStyle") or "natural"
        context_lines = max(0, min(int(self.profile.get("context_max", 6)), int(preset.get("contextLines") if preset.get("contextLines") is not None else 6)))
        max_cues = int(preset.get("_mtBatchCues") or self.profile.get("mt_batch_cues", 8))
        max_chars = int(preset.get("_mtBatchChars") or self.profile.get("mt_batch_chars", 240))
        blocks = make_translation_blocks(cues, max_cues=max_cues, max_chars=max_chars)
        cache_dir = Path(work_dir) / "mt"
        cache_dir.mkdir(parents=True, exist_ok=True)
        context_pairs: list[tuple[str, str]] = []
        total = len(blocks)
        for bi, idxs in enumerate(blocks):
            lines = [cues[i].get("ja") or "" for i in idxs]
            tones = [str(cues[i].get("tone") or "") for i in idxs]
            block_key = hashlib.sha1(json.dumps(["v9-" + self.profile["cache_version"], lines, tones, style_id, context_lines,
                                                 [list(p) for p in context_pairs[-context_lines:] if context_lines > 0]],
                                                ensure_ascii=False).encode("utf-8")).hexdigest()
            cache_file = cache_dir / f"block_{bi:04d}.json"
            zh_list: Optional[list[str]] = None
            if cache_file.exists():
                try:
                    data = json.loads(cache_file.read_text(encoding="utf-8"))
                    if data.get("key") == block_key and isinstance(data.get("translations"), list) and len(data["translations"]) == len(idxs) and all(data["translations"]):
                        zh_list = [clean_model_output(lines[i], _strip_leaked_jp(_ensure_jp_interjections(lines[i], _strip_tone_annotations(x))), self.profile) for i, x in enumerate(data["translations"])]
                except Exception:
                    zh_list = None
            if zh_list is None:
                prompt = build_batch_prompt(lines, context_pairs, style_id, context_lines, tones, profile=self.profile)
                total_chars = sum(len(x) for x in lines)
                max_tokens = max(160, min(1536, 120 + int(total_chars * 2.2)))
                raw = ""
                parsed: dict[int, str] = {}
                for attempt in range(2):
                    raw = self._chat(prompt, max_tokens=max_tokens)
                    parsed = parse_batch_output(raw, len(lines))
                    if len(parsed) == len(lines):
                        break
                    # 第二次尝试：强调格式；仍不完整则进入逐句补翻
                zh_list = [_strip_tone_annotations(parsed.get(i + 1, "")) for i in range(len(lines))]
                for i, idx in enumerate(idxs):
                    if not zh_list[i]:
                        single_prompt = build_single_prompt(lines[i], context_pairs, style_id, context_lines, tones[i], profile=self.profile)
                        val = ""
                        for _ in range(2):
                            val = _strip_tone_annotations(_clean_single(self._chat(single_prompt, max_tokens=256)))
                            if val and "<<<" not in val:
                                break
                        if not val:
                            fb = fallback_interjection(lines[i])
                            if fb:
                                val = fb
                            else:
                                val = normalize_zh(lines[i])
                                cues[idx]["flags"] = sorted(set(cues[idx].get("flags") or []) | {"untranslated"})
                        zh_list[i] = val
                    # 简易质量标记：译文过长或与原文相同
                    if len(zh_list[i]) > len(lines[i]) * 4 + 60:
                        cues[idx]["flags"] = sorted(set(cues[idx].get("flags") or []) | {"check"})
                # 模型若把语气词原样输出为假名/空/只输出标点（标点会被 normalize_zh 清成空），用兜底映射补成中文语气
                for i, idx in enumerate(idxs):
                    val = _strip_tone_annotations((zh_list[i] or "").strip())
                    zh_list[i] = val
                    ja_line = lines[i]
                    if (not val) or val == ja_line.strip() or (len(re.sub(r"\s+", "", val)) <= 6 and _is_kana_only(val)):
                        fb = fallback_interjection(ja_line)
                        if fb:
                            val = fb
                            fl = set(cues[idx].get("flags") or [])
                            fl.discard("untranslated")
                            cues[idx]["flags"] = sorted(fl)
                    # 翻译结果完全不含语气词而日语开头/句尾有语气词时，兜底保留对应中文语气词
                    val = clean_model_output(ja_line, _strip_leaked_jp(_ensure_jp_interjections(ja_line, _strip_tone_annotations(val))), self.profile)
                    zh_list[i] = val
                tmp = cache_file.with_suffix(".json.tmp")
                tmp.write_text(json.dumps({"key": block_key, "translations": zh_list}, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, cache_file)
            # 回填译文 & 更新前文语境
            for i, idx in enumerate(idxs):
                zh = zh_list[i]
                cues[idx]["text"] = zh
                context_pairs.append((lines[i], zh))
            if progress_cb:
                try:
                    progress_cb((bi + 1) / max(1, total), bi + 1, total)
                except Exception:
                    pass

    def warmup(self) -> None:
        """预热当前翻译模型：加载权重并做一次极小推理，让后续首条真实请求不等模型加载。"""
        self._ensure_model()
        try:
            self._chat("。", max_tokens=1)
        except Exception:
            pass

    def optimize_units(self, cues: list[dict], preset: dict, work_dir: str | Path,
                       progress_cb: Optional[Callable[[float, int, int], None]] = None,
                       workers: int = 1) -> None:
        """台词优化（逐句独立优化）。workers>1 时多线程并发（每线程独立模型实例）；
        并发模式下前后文使用优化前的初始快照，避免线程间读写竞争；失败/显存不足时回退主实例串行。"""
        if not self.profile.get("polish_enabled", True):
            return
        import threading
        try:
            from concurrent.futures import ThreadPoolExecutor, as_completed
        except Exception:
            ThreadPoolExecutor = None
        style_id = preset.get("translateStyle") or "natural"
        context_lines = max(0, min(int(self.profile.get("polish_prev_max", 6)), int(preset.get("contextLines") if preset.get("contextLines") is not None else 6)))
        base_prev = context_lines
        base_next = max(2, min(int(self.profile.get("polish_next_max", 6)), context_lines)) if context_lines > 0 else 0
        long_prev = max(int(self.profile.get("polish_long_prev", 18)), context_lines * 2)
        long_next = max(int(self.profile.get("polish_long_next", 10)), context_lines * 2)
        cache_dir = Path(work_dir) / "polish"
        cache_dir.mkdir(parents=True, exist_ok=True)
        total = len(cues)
        try:
            workers = max(1, min(4, int(workers or 1)))
        except Exception:
            workers = 1

        def _needs_context(val: str) -> bool:
            if not val or not val.strip():
                return True
            return bool(re.search(
                r"NEED[_ ]?CONTEXT|需要(?:更多|更长|较多|更多)?(?:的)?(?:前后文|上下文|前文|后文|语境)|"
                r"上下文不足|无法确定(?:该句|这句|含义|意思|内容)|无法理解(?:该句|这句|含义|意思)", val, re.I))

        def optimize_one(w: "HyTranslator", i: int, ctx_all: list[tuple[str, str, str]], use_snapshot_next: bool) -> str:
            cue = cues[i]
            ja = str(cue.get("ja") or "")
            original = str(cue.get("text") or "")
            tone = str(cue.get("tone") or "")
            items = [(ja, original, tone)]

            def prev_at(n: int) -> list[tuple[str, str, str]]:
                return ctx_all[max(0, i - n):i] if n > 0 else []

            def next_at(n: int) -> list[tuple[str, str, str]]:
                if n <= 0:
                    return []
                out: list[tuple[str, str, str]] = []
                for j in range(i + 1, min(len(cues), i + 1 + n)):
                    if use_snapshot_next:
                        out.append(ctx_all[j])
                    else:
                        out.append((cues[j].get("ja") or "", cues[j].get("text") or "", str(cues[j].get("tone") or "")))
                return out

            base_prev_pairs = prev_at(base_prev)
            base_next_pairs = next_at(base_next)
            cue_key = hashlib.sha1(json.dumps(
                ["v9-" + self.profile["cache_version"] + "-polish", [list(x) for x in items], style_id, context_lines,
                 [list(p) for p in base_prev_pairs], [list(p) for p in base_next_pairs]],
                ensure_ascii=False).encode("utf-8")).hexdigest()
            cache_file = cache_dir / f"cue_{i:04d}.json"
            val: Optional[str] = None
            if cache_file.exists():
                try:
                    data = json.loads(cache_file.read_text(encoding="utf-8"))
                    if data.get("key") == cue_key and isinstance(data.get("translation"), str):
                        val = data["translation"]
                except Exception:
                    val = None
            if val is None:
                def attempt(prev_n: int, next_n: int, expanded: bool) -> str:
                    prev_pairs = prev_at(prev_n)
                    next_pairs = next_at(next_n)
                    prompt = build_polish_prompt(items, prev_pairs, style_id, prev_n, next_pairs,
                                                 expanded_context=expanded, profile=self.profile)
                    total_chars = sum(len(it[0]) + len(it[1]) + len(it[2]) for it in items) + \
                        sum(len(it[0]) + len(it[1]) + len(it[2]) for it in prev_pairs) + \
                        sum(len(it[0]) + len(it[1]) + len(it[2]) for it in next_pairs)
                    max_tokens = max(200, min(1024, 160 + int(total_chars * 1.5)))
                    parsed: dict[int, str] = {}
                    raw = ""
                    for _attempt in range(2):
                        raw = w._chat(prompt, max_tokens=max_tokens)
                        parsed = parse_batch_output(raw, 1)
                        if len(parsed) == 1 and parsed.get(1):
                            break
                    v = parsed.get(1, "") if parsed else ""
                    if not v:
                        r = raw.strip()
                        if r and "<<<" not in r and ">>>" not in r and "\n" not in r:
                            v = _clean_single(r)
                    return _strip_tone_annotations(_clean_single(v)) if v else ""

                v = attempt(base_prev, base_next, False)
                expanded_used = False
                if _needs_context(v):
                    v2 = attempt(long_prev, long_next, True)
                    if v2 and not _needs_context(v2):
                        v = v2
                        expanded_used = True
                val = v
                tmp = cache_file.with_suffix(".json.tmp")
                tmp.write_text(json.dumps({"key": cue_key, "translation": val, "expandedUsed": expanded_used},
                                          ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, cache_file)

            val = clean_model_output(ja, _strip_leaked_jp(_strip_tone_annotations(normalize_zh(val or ""))), self.profile)
            ja_core = re.sub(r"\s+", "", ja)
            orig_core = re.sub(r"\s+", "", original)
            if ja_core and orig_core and (len(ja_core) <= 2 or len(orig_core) <= 2):
                val = original
            else:
                if (not val) or _needs_context(val) or val == ja.strip() or (_is_kana_only(val) and len(re.sub(r"\s+", "", val)) <= 12):
                    fb = fallback_interjection(ja)
                    val = fb or original
                elif len(re.sub(r"\s+", "", val)) > len(orig_core) * 2.0 + 24 or len(val) > 180:
                    val = original
                elif len(re.sub(r"\s+", "", val)) < max(1, len(orig_core) * 0.35):
                    val = original
                elif "<<<" in val or ">>>" in val or "\n" in val.strip():
                    val = original
                elif _lost_interjections(original, val):
                    val = original
            return val

        if workers > 1 and total > 1 and ThreadPoolExecutor is not None:
            snapshot = [(str(c.get("ja") or ""), str(c.get("text") or ""), str(c.get("tone") or "")) for c in cues]
            lock = threading.Lock()
            done = [0]

            def bump_progress():
                with lock:
                    done[0] = min(total, done[0] + 1)
                    if progress_cb:
                        try:
                            progress_cb(done[0] / max(1, total), done[0], total)
                        except Exception:
                            pass

            def run_parallel(indices: list[int], nworkers: int) -> list[int]:
                pool: list[HyTranslator] = [self]
                for _ in range(nworkers - 1):
                    pool.append(HyTranslator(self.model_id))
                failed: list[int] = []

                def run_chunk(slot: int, chunk: list[int]):
                    w = pool[slot]
                    for i in chunk:
                        try:
                            cues[i]["text"] = optimize_one(w, i, snapshot, True)
                            bump_progress()
                        except Exception:
                            failed.append(i)
                try:
                    with ThreadPoolExecutor(max_workers=nworkers, thread_name_prefix="optimize") as ex:
                        futs = [ex.submit(run_chunk, slot, [indices[pos] for pos in range(slot, len(indices), nworkers)])
                                for slot in range(nworkers)]
                        for f in as_completed(futs):
                            try:
                                f.result()
                            except Exception:
                                pass
                finally:
                    for w in pool[1:]:
                        try:
                            w.close()
                        except Exception:
                            pass
                return failed

            remaining = list(range(total))
            active = workers
            # 实际并行运行失败（常见为显存不足/模型加载失败）时，关闭额外实例并检测当前可用资源，
            # 从失败并行数减一继续尝试；直到找到能实际跑完的最高并行数，最后 1 路串行。
            while remaining and active > 1:
                try:
                    failed = run_parallel(remaining, active)
                except Exception:
                    failed = list(remaining)
                if len(failed) >= len(remaining):
                    remaining = failed
                    active = max(1, active - 1)
                    continue
                # 只重试失败分片；其余已成功结果保留缓存/译文
                remaining = failed
                if remaining:
                    active = max(1, active - 1)
            for i in remaining:
                try:
                    cues[i]["text"] = optimize_one(self, i, snapshot, True)
                    bump_progress()
                except Exception:
                    pass
            self.last_parallel_info = {"requested": workers, "fallback_workers": active}
            return

        context_pairs: list[tuple[str, str, str]] = []
        for i, cue in enumerate(cues):
            val = optimize_one(self, i, context_pairs, False)
            cue["text"] = val
            context_pairs.append((str(cue.get("ja") or ""), val, str(cue.get("tone") or "")))
            if progress_cb:
                try:
                    progress_cb((i + 1) / max(1, total), i + 1, total)
                except Exception:
                    pass

    def review_units(self, cues: list[dict], preset: dict, work_dir: str | Path,
                     progress_cb: Optional[Callable[[float, int, int], None]] = None) -> dict:
        """独立小模型审校（本地 Hy-MT3-1.8B）：只检查语义忠实与中文通顺，KEEP 或 REVISE；规则校验失败则保留原译。"""
        cache_dir = Path(work_dir) / "review"
        cache_dir.mkdir(parents=True, exist_ok=True)
        stats = {"keep": 0, "revised": 0, "rejected": 0}
        total = len(cues)
        for i, cue in enumerate(cues):
            ja = str(cue.get("ja") or "")
            original = str(cue.get("text") or "")
            if not original.strip():
                continue
            prev_pairs = [str(cues[j].get("ja") or "") + " -> " + str(cues[j].get("text") or "") for j in range(max(0, i - 2), i)]
            next_pairs = [str(cues[j].get("ja") or "") + " -> " + str(cues[j].get("text") or "") for j in range(i + 1, min(len(cues), i + 3))]
            cache_key = hashlib.sha1(json.dumps(["v1-review", ja, original, prev_pairs, next_pairs], ensure_ascii=False).encode("utf-8")).hexdigest()
            cf = cache_dir / f"cue_{i:04d}.json"
            val = None; verdict = None
            if cf.exists():
                try:
                    d = json.loads(cf.read_text(encoding="utf-8"))
                    if d.get("key") == cache_key: val = d.get("translation"); verdict = d.get("verdict")
                except Exception: pass
            if val is None:
                prompt = ("你是日语→中文字幕审校员，只检查当前这一条，不要翻译或合并其他句子。\n"
                          "检查当前中文译文是否：1) 忠实原文，无漏译、误译或增译；2) 中文口语通顺易懂；3) 没有凭空添加原文没有的口癖或多余语气词。\n"
                          "准确通顺就只输出：KEEP；确有问题才输出一行：REVISE: 修订后的完整中文译文。\n"
                          "不要解释，不要输出多项，不要添加原文没有的语气词，不要改动没有问题的人名/数字。\n"
                          + (("【前文仅参考】\n" + "\n".join(prev_pairs) + "\n") if prev_pairs else "")
                          + "日语原文：" + ja + "\n当前中文译文：" + original + "\n审校结果：")
                raw = self._chat(prompt, max_tokens=180).strip()
                if raw.upper().startswith("KEEP"):
                    verdict = "KEEP"; val = original; stats["keep"] += 1
                elif raw.upper().startswith("REVISE"):
                    cand = raw.split(":", 1)[1].strip() if ":" in raw else raw.split("：", 1)[1].strip() if "：" in raw else ""
                    cand = clean_model_output(ja, _strip_tone_annotations(_strip_leaked_jp(cand)), self.profile)
                    ok = bool(cand) and cand != original and "<<<" not in cand and ">>>" not in cand and "\n" not in cand and not _is_kana_only(cand) and len(cand) <= len(original) * 2 + 24 and len(cand) >= max(1, int(len(original) * 0.45))
                    if ok:
                        verdict = "REVISE"; val = cand; stats["revised"] += 1
                    else:
                        verdict = "REJECTED"; val = original; stats["rejected"] += 1
                else:
                    verdict = "KEEP"; val = original; stats["keep"] += 1
                tmp = cf.with_suffix(".json.tmp")
                tmp.write_text(json.dumps({"key": cache_key, "verdict": verdict, "translation": val}, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, cf)
            else:
                stats["keep" if verdict == "KEEP" else "revised" if verdict == "REVISE" else "rejected"] = stats.get("keep" if verdict == "KEEP" else "revised" if verdict == "REVISE" else "rejected", 0) + 1
            cue["reviewVerdict"] = verdict
            if verdict == "REVISE" and val and val != original:
                cue["textBeforeReview"] = original
                cue["text"] = val
            if progress_cb:
                try: progress_cb((i + 1) / max(1, total), i + 1, total)
                except Exception: pass
        return stats

    def close(self) -> None:
        if self.llm is not None:
            try:
                self.llm.close()
            except Exception:
                pass
            self.llm = None
        gc.collect()


class OllamaReviewer:
    """本地 Ollama 独立审校模型（默认 qwen3:8b，Apache-2.0）。
    只通过本机 HTTP API 调用；不下载、不捆绑权重；无法连接/Ollama 未安装时自动跳过。"""
    def __init__(self, model_id: str = "R4C3R/qwen3-8b-heretic:q4_k_m", endpoint: str | None = None):
        self.model_id = model_id
        self.endpoint = (endpoint or os.environ.get("CJ_OLLAMA_URL") or "http://127.0.0.1:11434").rstrip("/")
        self.profile = get_mt_profile("Hy-MT3-1.8B-Q8_0")  # 仅用于输出清理配置（干净规则与主模型无关）

    def is_available(self) -> bool:
        try:
            import requests
            r = requests.get(self.endpoint + "/api/tags", timeout=3)
            if r.status_code != 200:
                return False
            names = [str(m.get("name", "")) for m in (r.json().get("models") or [])]
            return any(n == self.model_id or n.startswith(self.model_id + ":") for n in names)
        except Exception:
            return False

    def _ask(self, prompt: str) -> str:
        import requests
        payload = {"model": self.model_id, "prompt": prompt + "\n/no_think", "stream": False, "think": False,
                   "options": {"num_predict": 160, "temperature": 0.1, "top_p": 0.8}}
        r = requests.post(self.endpoint + "/api/generate", json=payload, timeout=120)
        r.raise_for_status()
        out = str(r.json().get("response") or "").strip()
        out = re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()
        return out

    def review_units(self, cues: list[dict], preset: dict, work_dir: str | Path,
                     progress_cb: Optional[Callable[[float, int, int], None]] = None,
                     workers: int = 1) -> dict:
        """独立审校；workers>1 时并发处理相互独立的字幕审校请求（线程安全）。"""
        import threading
        try:
            from concurrent.futures import ThreadPoolExecutor, as_completed
        except Exception:
            ThreadPoolExecutor = None
        cache_dir = Path(work_dir) / "review_qwen3_8b"
        cache_dir.mkdir(parents=True, exist_ok=True)
        stats = {"keep": 0, "revised": 0, "rejected": 0}
        total = len(cues)
        try:
            workers = max(1, min(4, int(workers or 1)))
        except Exception:
            workers = 1
        snapshot = [(str(c.get("ja") or ""), str(c.get("text") or "")) for c in cues]

        def review_one(i: int):
            ja, original = snapshot[i]
            if not original.strip():
                return None
            prev = [f"{snapshot[j][0]} -> {snapshot[j][1]}" for j in range(max(0, i - 1), i)]
            cache_key = hashlib.sha1(json.dumps(["v3-qwen3-8b-heretic-review-conservative", ja, original, prev], ensure_ascii=False).encode("utf-8")).hexdigest()
            cf = cache_dir / f"cue_{i:04d}.json"
            verdict = None; val = None
            if cf.exists():
                try:
                    d = json.loads(cf.read_text(encoding="utf-8"))
                    if d.get("key") == cache_key:
                        verdict = d.get("verdict"); val = d.get("translation")
                except Exception:
                    pass
            if val is None:
                prompt = ("你是日语→中文字幕的独立审校员。只审校下面这一条字幕，不翻译其他句子，不合并字幕。\n"
                          "只有当前中文译文存在【明确的语义错误、误译、漏译关键信息、明显语病、或者原文没有的多余口癖/重复】时，才修改。\n"
                          "如果只是同义词替换、语气词微调、当前译文可以接受，或者日语原文本身是不完整/可疑识别碎片，必须输出 KEEP，禁止脑补缺失内容。\n"
                          "不要添加原文没有的信息或语气词，不要改动正确的人名、数字，不要复制前文，不要输出解释或思考过程。\n"
                          "只输出一行：KEEP 或 REVISE: 修订后的完整中文译文。\n"
                          + ("前文参考（仅用于判断，不要输出）：\n" + "\n".join(prev) + "\n" if prev else "")
                          + "日语原文：" + ja + "\n当前中文译文：" + original + "\n审校结果：")
                raw = self._ask(prompt)   # 后端失败(含显存不足)向上抛出，由并发调度降档重试，不能伪装成 KEEP
                up = raw.upper()
                if up.startswith("REVISE"):
                    cand = raw.split(":", 1)[1].strip() if ":" in raw else raw.split("：", 1)[1].strip() if "：" in raw else ""
                    cand = clean_model_output(ja, _strip_tone_annotations(_strip_leaked_jp(cand)), self.profile)
                    ok = bool(cand) and cand != original and "<<<" not in cand and ">>>" not in cand and "\n" not in cand and not _is_kana_only(cand) and len(cand) <= len(original) * 2 + 24 and len(cand) >= max(1, int(len(original) * 0.45))
                    if ok:
                        verdict = "REVISE"; val = cand
                    else:
                        verdict = "REJECTED"; val = original
                else:
                    verdict = "KEEP"; val = original
                tmp = cf.with_suffix(f".{threading.get_ident()}.tmp")
                tmp.write_text(json.dumps({"key": cache_key, "verdict": verdict, "translation": val}, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, cf)
            return i, verdict, val

        def apply_result(i: int, verdict: str, val: str):
            original = str(cues[i].get("text") or "")
            if verdict == "REVISE":
                stats["revised"] += 1
            elif verdict == "REJECTED":
                stats["rejected"] += 1
            else:
                stats["keep"] += 1
            cues[i]["reviewVerdict"] = verdict
            if verdict == "REVISE" and val and val != original:
                cues[i]["textBeforeReview"] = original
                cues[i]["text"] = val

        done = 0
        progress_lock = threading.Lock()

        def bump_progress():
            nonlocal done
            with progress_lock:
                done = min(total, done + 1)
                if progress_cb:
                    try:
                        progress_cb(done / max(1, total), done, total)
                    except Exception:
                        pass

        def run_parallel(indices: list[int], nworkers: int) -> list[int]:
            failed: list[int] = []
            if nworkers <= 1:
                for i in indices:
                    try:
                        res = review_one(i)
                        if res is not None:
                            apply_result(*res)
                        bump_progress()
                    except Exception:
                        failed.append(i)
                return failed
            def task(i: int):
                try:
                    return i, review_one(i), None
                except Exception as exc:  # noqa: BLE001
                    return i, None, exc
            with ThreadPoolExecutor(max_workers=nworkers, thread_name_prefix="review") as ex:
                futs = [ex.submit(task, i) for i in indices]
                for f in as_completed(futs):
                    try:
                        i, res, err = f.result()
                    except Exception:
                        continue
                    if err is not None:
                        failed.append(i)
                    else:
                        if res is not None:
                            apply_result(*res)
                        bump_progress()
            return failed

        remaining = list(range(total))
        active = workers
        if workers > 1 and total > 1 and ThreadPoolExecutor is not None:
            while remaining and active > 1:
                try:
                    failed = run_parallel(remaining, active)
                except Exception:
                    failed = list(remaining)
                if len(failed) >= len(remaining):
                    remaining = failed
                    active = max(1, active - 1)
                else:
                    remaining = failed
                    if remaining:
                        active = max(1, active - 1)
                if remaining:
                    # 释放失败线程留下的本地模型实例，再以更低并行数重试或串行完成；Ollama 后端无本地实例
                    try:
                        if hasattr(self, "close"):
                            self.close()
                    except Exception:
                        pass
        if remaining:
            run_parallel(remaining, 1)
        self.last_review_parallel = {"requested": workers, "fallback_workers": active}
        return stats


class LocalGGUFReviewer(OllamaReviewer):
    """进程内直接加载软件目录的 Qwen3-8B-Heretic GGUF，不依赖 Ollama/HTTP。
    支持 preheat(n)：提前加载 n 份实例（准备开始审校前预热）；并发审校时各线程从池中取用，用完归还；
    close() 释放全部实例显存。"""
    def __init__(self, model_id: str = "Qwen3-8B-heretic-Q4_K_M"):
        local_file = MODELS_DIR / "translation" / "Qwen3-8B-heretic-GGUF" / f"{model_id}.gguf"
        if not local_file.exists():
            # 兼容传入 Ollama 风格标识（如 R4C3R/qwen3-8b-heretic:q4_k_m）
            local_file = MODELS_DIR / "translation" / "Qwen3-8B-heretic-GGUF" / "Qwen3-8B-heretic-Q4_K_M.gguf"
            model_id = "Qwen3-8B-heretic-Q4_K_M"
        super().__init__(model_id=model_id)
        self.model_path = local_file
        import threading
        self._idle: list = []
        self._instances: list = []
        self._inst_lock = threading.Lock()
        self.llm = None

    def is_available(self) -> bool:
        return self.model_path.exists() and self.model_path.stat().st_size > 1_000_000_000

    def _load_one(self):
        from llama_cpp import Llama
        return Llama(model_path=str(self.model_path), n_gpu_layers=-1, n_ctx=2048, n_batch=256,
                     verbose=False, seed=20261224)

    def preheat(self, workers: int = 1, progress_cb=None) -> int:
        """预先加载最多 workers 份实例。返回当前池中实例数；加载失败向上抛出由调用方降档。"""
        workers = max(1, min(4, int(workers or 1)))
        with self._inst_lock:
            have = len(self._instances)
        for k in range(have, workers):
            if progress_cb:
                try:
                    progress_cb(k, workers)
                except Exception:
                    pass
            llm = self._load_one()
            with self._inst_lock:
                self._instances.append(llm)
                self._idle.append(llm)
                if self.llm is None:
                    self.llm = llm
        return len(self._instances)

    def _get_llm(self):
        with self._inst_lock:
            if self._idle:
                return self._idle.pop()
        llm = self._load_one()
        with self._inst_lock:
            self._instances.append(llm)
            if self.llm is None:
                self.llm = llm
        return llm

    def _ask(self, prompt: str) -> str:
        llm = self._get_llm()
        try:
            out = llm.create_chat_completion(
                messages=[{"role": "user", "content": prompt + "\n/no_think"}],
                temperature=0.1, top_p=0.8, top_k=20, repeat_penalty=1.05, max_tokens=160)
            try:
                text = str(out["choices"][0]["message"]["content"] or "")
            except Exception:
                text = ""
            return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        finally:
            # 正常归还；即使单条推理失败也归还，由 review_units 调用 close() 统一清理并降档重试
            with self._inst_lock:
                self._idle.append(llm)

    def review_units(self, cues, preset, work_dir, progress_cb=None, workers: int = 1):
        return super().review_units(cues, preset, work_dir, progress_cb, workers=workers)

    def close(self) -> None:
        with self._inst_lock:
            insts = list(self._instances)
            self._instances = []
            self._idle = []
        for llm in insts:
            try:
                llm.close()
            except Exception:
                pass
        self.llm = None
        import gc
        gc.collect()
