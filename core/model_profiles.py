# -*- coding: utf-8 -*-
"""按模型独立的优化方案配置。

不同 ASR / 翻译模型的能力、时间戳可靠性与语言习惯差异很大，不能用同一套
解码参数、复听策略、分句/翻译/台词优化提示词。这里集中定义每个模型自己的
profile，供 core.asr / core.translate / core.pipeline 单独读取并执行。
"""
from __future__ import annotations

# ---------------------------------------------------------------------------
# ASR profiles（语音识别）
# ---------------------------------------------------------------------------
# decode: 传给 _transcribe_chunk 的解码参数（未列出的使用默认值）
# use_recovery: 是否运行 VAD 0.35 二次补识别通道
# use_wild: 是否运行无 VAD 贪心补识别通道
# verify_recovered: 是否用 faster-whisper-large-v3 复听补识别片段
# repair_suspicious: 是否用 large-v3 重听主通道异常段
# repair_no_word_segments: 无词级时间模型（Kotoba）专用：对超长/碎片段按 VAD 区间用 large-v3 重听
# recover_missed: 是否对 VAD 检测到但所有识别段未覆盖的语音做 large-v3 补漏
ASR_PROFILES = {
    "faster-whisper-large-v3-turbo": {
        "name": "Whisper Large v3 Turbo · 均衡方案",
        "cache_version": 4,
        "decode": {
            "beam_size": 5, "best_of": 5, "patience": 1.0,
            "temperature": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
            "condition_on_previous_text": False,
            "no_speech_threshold": 0.6, "compression_ratio_threshold": 2.4,
            "log_prob_threshold": -1.0, "vad_silence_ms": 350, "vad_pad_ms": 200,
        },
        "use_recovery": True, "use_wild": True, "verify_recovered": True,
        "repair_suspicious": True, "repair_no_word_segments": False,
        "recover_missed": True, "verify_with_large_v3": True,
    },
    "faster-whisper-large-v3": {
        "name": "Whisper Large v3 · 质量优先方案",
        "cache_version": 7,
        "decode": {
            "beam_size": 5, "best_of": 5, "patience": 1.0,
            "temperature": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
            "condition_on_previous_text": False,
            "no_speech_threshold": 0.6, "compression_ratio_threshold": 2.4,
            "log_prob_threshold": -1.0, "vad_silence_ms": 350, "vad_pad_ms": 200,
        },
        # 质量优先档必须保留全部补召回通道：主通道(VAD0.5 beam5) + VAD0.35 补识别 + 无 VAD 补识别。
        # 实测任何削减通道/把补识别降为贪心都会漏掉轻声对白（如 6:39–7:27 区间）；
        # 速度优化放在不损失召回的预览代理等环节，避免再次出现区域性空白。
        "use_recovery": True, "recovery_greedy": False, "use_wild": True, "targeted_gap_beam5": False,
        "fallback_if_empty": False, "verify_recovered": True,
        "repair_suspicious": True, "repair_no_word_segments": False,
        "recover_missed": True, "verify_with_large_v3": True,
    },
    "kotoba-whisper-v2.0-faster": {
        "name": "Kotoba Whisper v2.0 · 日语专用修复方案",
        "cache_version": 5,
        # Kotoba 是 CTranslate2 日语模型，不提供可靠的词级时间戳。主识别仅保留主通道，
        # 由 large-v3 + Silero VAD 对超长段/碎片段按语音区间逐段重听修复；避免二次通道
        # 在无词时间场景下叠加更多碎片。使用独立解码参数，避免与 Whisper 多语种模型混用。
        "decode": {
            "beam_size": 5, "best_of": 5, "patience": 1.0,
            "temperature": [0.0, 0.2, 0.4],
            "condition_on_previous_text": False,
            "no_speech_threshold": 0.6, "compression_ratio_threshold": 2.4,
            "log_prob_threshold": -1.0, "vad_silence_ms": 300, "vad_pad_ms": 180,
        },
        "use_recovery": False, "use_wild": False, "verify_recovered": False,
        "repair_suspicious": True, "repair_no_word_segments": True,
        "max_segment_seconds": 8.0, "min_segment_seconds": 0.9,
        "recover_missed": True, "verify_with_large_v3": True,
    },
}


def get_asr_profile(model_id: str) -> dict:
    return ASR_PROFILES.get(model_id) or ASR_PROFILES["faster-whisper-large-v3-turbo"]


# ---------------------------------------------------------------------------
# MT profiles（翻译 + 台词优化）
# ---------------------------------------------------------------------------
# 每个翻译模型独立 prompt 规则、上下文长度、采样参数、是否启用语气/台词优化和输出清理。
# 注意：不再全局强制“行く→去 / 走→去”，防止 Hy-MT3 在长片里把“去”当口癖加到无关句首。
GO_RULE_SAFE = "【自然用词】根据语境翻译 行く／行こう／行って 等，不要机械套用『走→去』，也不要添加原文没有的『去』等字词。"
NO_CONTAM_RULE = "【不增译、不串条】只翻译当前句，不复制前后文内容；不添加原文没有的『去』『啊』或『呀嘛／啦嘛／呀哦／啦哦』等口癖，不重复输出。"
PARTICLE_RULE_SAFE = "【语气词只按原文保留】原文有语气词才保留对应中文，不凭空新增、堆叠或改成固定后缀。"

MT_PROFILES = {
    "Hy-MT3-7B-Q4_K_M": {
        "name": "Hy-MT3 7B Q4_K_M · 均衡方案",
        "cache_version": "v9-model-profile-q4",
        "tone_enabled": True, "polish_enabled": True,
        "context_max": 6, "tone_context_max": 5,
        "tone_batch_cues": 8, "tone_batch_chars": 240,
        "mt_batch_cues": 8, "mt_batch_chars": 240,
        "polish_batch_cues": 1, "polish_prev_max": 6, "polish_next_max": 6,
        "polish_long_prev": 18, "polish_long_next": 10,
        "temperature": 0.5, "top_p": 0.6, "top_k": 20, "repeat_penalty": 1.08,
        "go_rule": GO_RULE_SAFE, "no_contam_rule": NO_CONTAM_RULE, "particle_rule": PARTICLE_RULE_SAFE,
        "strip_injected_qu": True, "strip_fake_particles": True, "dedupe_repeated_clauses": True,
        "drop_walk_to_qu": False,
        "reviewer_model": "R4C3R/qwen3-8b-heretic:q4_k_m", "reviewer_backend": "llama_cpp",
    },
    "Hy-MT3-7B-Q8_0": {
        "name": "Hy-MT3 7B Q8_0 · 质量优先方案",
        "cache_version": "v9-model-profile-q8",
        "tone_enabled": True, "polish_enabled": True,
        "context_max": 8, "tone_context_max": 6,
        "tone_batch_cues": 8, "tone_batch_chars": 240,
        "mt_batch_cues": 8, "mt_batch_chars": 240,
        "polish_batch_cues": 1, "polish_prev_max": 8, "polish_next_max": 6,
        "polish_long_prev": 24, "polish_long_next": 12,
        "temperature": 0.4, "top_p": 0.55, "top_k": 20, "repeat_penalty": 1.08,
        "go_rule": GO_RULE_SAFE, "no_contam_rule": NO_CONTAM_RULE, "particle_rule": PARTICLE_RULE_SAFE,
        "strip_injected_qu": True, "strip_fake_particles": True, "dedupe_repeated_clauses": True,
        "drop_walk_to_qu": False,
        "reviewer_model": "R4C3R/qwen3-8b-heretic:q4_k_m", "reviewer_backend": "llama_cpp",
    },
    "Hy-MT3-1.8B-Q8_0": {
        "name": "Hy-MT3 1.8B Q8_0 · 轻量简洁方案",
        "cache_version": "v9-model-profile-18b",
        # 1.8B 小模型：不先做语气分析（节省时间并减少提示词干扰），用更短上下文、更严格确定性；台词优化只做最小修改。
        "tone_enabled": False, "polish_enabled": True,
        "context_max": 3, "tone_context_max": 2,
        "tone_batch_cues": 4, "tone_batch_chars": 120,
        "mt_batch_cues": 4, "mt_batch_chars": 120,
        "polish_batch_cues": 1, "polish_prev_max": 3, "polish_next_max": 2,
        "polish_long_prev": 6, "polish_long_next": 4,
        "temperature": 0.25, "top_p": 0.5, "top_k": 15, "repeat_penalty": 1.10,
        "go_rule": GO_RULE_SAFE, "no_contam_rule": NO_CONTAM_RULE, "particle_rule": PARTICLE_RULE_SAFE,
        "strip_injected_qu": True, "strip_fake_particles": True, "dedupe_repeated_clauses": True,
        "drop_walk_to_qu": False, "polish_minimal": True, "reviewer_model": "R4C3R/qwen3-8b-heretic:q4_k_m", "reviewer_backend": "llama_cpp",
    },
}


def get_mt_profile(model_id: str) -> dict:
    return MT_PROFILES.get(model_id) or MT_PROFILES["Hy-MT3-7B-Q4_K_M"]
