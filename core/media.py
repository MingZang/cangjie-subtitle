# -*- coding: utf-8 -*-
"""仓颉字幕 · 媒体探测、音轨提取与预览代理生成"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
import wave
from pathlib import Path
from typing import Callable, Optional

from .paths import FFMPEG, FFPROBE

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class MediaError(RuntimeError):
    pass


def _decode(b: bytes) -> str:
    return b.decode("utf-8", errors="replace")


def _parse_fps(value: str) -> float:
    try:
        if not value:
            return 0.0
        if "/" in value:
            a, b = value.split("/", 1)
            b = float(b)
            return round(float(a) / b, 3) if b else 0.0
        return round(float(value), 3)
    except Exception:
        return 0.0


def probe_media(path: str | Path) -> dict:
    """用 ffprobe 读取时长、分辨率、视频/音频编码、音轨并选择日语音轨（若无则首条音轨）。"""
    path = str(path)
    if not os.path.exists(path):
        raise MediaError(f"找不到视频文件：{path}")
    cmd = [str(FFPROBE), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path]
    p = subprocess.run(cmd, capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=60)
    if p.returncode != 0:
        raise MediaError("无法解析视频（ffprobe）：" + _decode(p.stderr).strip()[-300:])
    try:
        data = json.loads(_decode(p.stdout) or "{}")
    except Exception as e:
        raise MediaError(f"ffprobe 输出解析失败：{e}")
    streams = data.get("streams") or []
    fmt = data.get("format") or {}

    video_streams = [s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")]
    if not video_streams:
        video_streams = [s for s in streams if s.get("codec_type") == "video"]
    v = video_streams[0] if video_streams else None
    width = int(v.get("width") or 0) if v else 0
    height = int(v.get("height") or 0) if v else 0
    rotation = 0
    if v:
        for sd in v.get("side_data_list") or []:
            if "rotation" in sd:
                try:
                    rotation = int(float(sd["rotation"]))
                except Exception:
                    pass
        if not rotation:
            try:
                rotation = int(float((v.get("tags") or {}).get("rotate", 0)))
            except Exception:
                rotation = 0
    if abs(rotation) % 180 == 90:
        width, height = height, width

    duration = 0.0
    for cand in (fmt.get("duration"), v.get("duration") if v else None):
        try:
            duration = float(cand)
            if duration > 0:
                break
        except Exception:
            continue

    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    audio_info = []
    chosen = 0
    for i, s in enumerate(audio_streams):
        tags = s.get("tags") or {}
        lang = str(tags.get("language") or "").lower()
        audio_info.append({
            "index": i,
            "codec": s.get("codec_name"),
            "channels": int(s.get("channels") or 0),
            "language": lang,
            "title": str(tags.get("title") or ""),
        })
        if chosen == 0 and lang in ("jpn", "ja", "jp", "japanese"):
            chosen = i
    has_audio = len(audio_streams) > 0
    chosen_audio = audio_info[chosen] if has_audio else None
    return {
        "path": path,
        "name": os.path.basename(path),
        "duration": round(duration, 3),
        "width": width,
        "height": height,
        "fps": _parse_fps(v.get("avg_frame_rate") or v.get("r_frame_rate") or "") if v else 0.0,
        "videoCodec": (v.get("codec_name") if v else "") or "",
        "videoCodecLong": (v.get("codec_long_name") if v else "") or "",
        "pixFmt": (v.get("pix_fmt") if v else "") or "",
        "audioCodec": chosen_audio["codec"] if chosen_audio else "",
        "hasAudio": has_audio,
        "audioStreamIndex": chosen if has_audio else -1,
        "audioStreams": audio_info,
        "format": fmt.get("format_name") or "",
        "size": int(fmt.get("size") or (os.path.getsize(path) if os.path.exists(path) else 0)),
    }


def _parse_hms(text: str) -> Optional[float]:
    m = re.match(r"^(-?\d+):(\d+):(\d+(?:\.\d+)?)$", text.strip())
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def run_ffmpeg_progress(cmd: list[str], duration: float, progress_cb: Optional[Callable[[float], None]] = None,
                        cancel_check: Optional[Callable[[], bool]] = None, timeout: Optional[float] = None) -> None:
    """运行 ffmpeg，解析 -progress pipe:1 的 out_time 输出并回报进度。"""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW)
    start = time.time()
    assert proc.stdout is not None
    try:
        for raw in iter(proc.stdout.readline, b""):
            line = _decode(raw).strip()
            if line.startswith("out_time="):
                t = _parse_hms(line.split("=", 1)[1])
                if t is not None and progress_cb and duration > 0:
                    try:
                        progress_cb(max(0.0, min(1.0, t / duration)))
                    except Exception:
                        pass
            if cancel_check and cancel_check():
                proc.kill()
                break
            if timeout and time.time() - start > timeout:
                proc.kill()
                raise MediaError("ffmpeg 处理超时")
        stderr = _decode(proc.stderr.read() if proc.stderr else b"")
        code = proc.wait()
    finally:
        for s in (proc.stdout, proc.stderr):
            try:
                if s:
                    s.close()
            except Exception:
                pass
    if code != 0:
        raise MediaError("ffmpeg 处理失败：" + stderr.strip()[-400:])


def extract_audio(video_path: str, wav_path: str, info: Optional[dict] = None,
                  progress_cb: Optional[Callable[[float], None]] = None,
                  cancel_check: Optional[Callable[[], bool]] = None) -> str:
    """抽取 16k 单声道 PCM，用作 Whisper 输入；有效 wav 已存在时复用。"""
    wav_path = str(wav_path)
    if os.path.exists(wav_path) and os.path.getsize(wav_path) > 1024:
        try:
            with wave.open(wav_path, "rb") as w:
                if w.getframerate() == 16000 and w.getnchannels() == 1 and w.getnframes() > 1600:
                    return wav_path
        except Exception:
            pass
    if info is None:
        info = probe_media(video_path)
    if not info.get("hasAudio"):
        raise MediaError("这个视频没有音轨，无法识别语音")
    os.makedirs(os.path.dirname(wav_path), exist_ok=True)
    tmp = wav_path + ".part.wav"
    idx = int(info.get("audioStreamIndex", 0))
    cmd = [
        str(FFMPEG), "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
        "-i", video_path,
        "-vn", "-sn", "-dn",
        "-map", f"0:a:{idx}?",
        "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
        "-progress", "pipe:1", "-nostats", "-f", "wav", tmp,
    ]
    try:
        run_ffmpeg_progress(cmd, float(info.get("duration") or 0), progress_cb, cancel_check)
        if not os.path.exists(tmp) or os.path.getsize(tmp) < 1000:
            raise MediaError("音轨提取结果为空")
        os.replace(tmp, wav_path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
    return wav_path


def wav_duration(wav_path: str) -> float:
    with wave.open(wav_path, "rb") as w:
        return w.getnframes() / float(w.getframerate() or 16000)


def make_preview(video_path: str, out_path: str, info: Optional[dict] = None,
                 progress_cb: Optional[Callable[[float], None]] = None,
                 cancel_check: Optional[Callable[[bool], bool]] = None,
                 force: bool = False) -> str:
    """生成浏览器可播放的轻量预览代理（H.264/AAC，≤1280×720，30fps，2 秒关键帧）。
    优先 NVENC，失败自动回退 libx264；预览只用于编辑器播放，不修改原视频。"""
    out_path = str(out_path)
    if not force and os.path.exists(out_path) and os.path.getsize(out_path) > 4096:
        return out_path
    if info is None:
        info = probe_media(video_path)
    if not info.get("width") or not info.get("height"):
        raise MediaError("找不到视频画面轨道，无法生成预览")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    duration = float(info.get("duration") or 0)
    tmp = out_path + ".part.mp4"
    vf = "scale=w='min(1280,iw)':h='min(720,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,fps=30,format=yuv420p"
    common_head = [str(FFMPEG), "-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-i", video_path, "-map", "0:v:0"]
    if info.get("hasAudio"):
        common_head += ["-map", f"0:a:{int(info.get('audioStreamIndex', 0))}?"]
    audio_args = ["-c:a", "aac", "-b:a", "128k", "-ac", "2", "-ar", "48000"]
    tail = ["-vf", vf, "-g", "60", "-keyint_min", "60", "-sc_threshold", "0", "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats", tmp]
    nvenc = ["-c:v", "h264_nvenc", "-preset", "p1", "-rc", "vbr", "-cq", "29", "-b:v", "0", "-maxrate", "5M", "-bufsize", "10M"]
    x264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-threads", "0"]
    last_err: Optional[Exception] = None
    for attempt, vargs in enumerate((nvenc, x264)):
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
            run_ffmpeg_progress(common_head + vargs + audio_args + tail, duration, progress_cb, cancel_check, timeout=6 * 3600)
            if not os.path.exists(tmp) or os.path.getsize(tmp) < 2000:
                raise MediaError("预览代理为空")
            os.replace(tmp, out_path)
            return out_path
        except Exception as e:  # noqa: BLE001
            last_err = e
            if attempt == 0:
                continue
            break
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
    except Exception:
        pass
    raise MediaError(f"生成预览视频失败：{last_err}")


def make_preview_fast(video_path: str, out_path: str, info: Optional[dict] = None) -> str:
    return make_preview(video_path, out_path, info)
