# -*- coding: utf-8 -*-
"""仓颉字幕 · 推理工作进程（由 Electron 主进程按任务拉起；stdout 只输出 JSON 事件行）

用法：
    python -u core/worker.py --job <job.json>
    python -u core/worker.py --export <projectId> --format ass,srt [--output-dir <dir>]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path

# ---- 协议输出通道：复制原始 stdout，再把 fd1 重定向到 stderr，避免第三方库日志污染 JSON 流 ----
_PROTO_LOCK = threading.Lock()
try:
    _proto_fd = os.dup(1)
    _proto = os.fdopen(_proto_fd, "w", encoding="utf-8", buffering=1, newline="\n")
    os.dup2(2, 1)
except Exception:
    _proto = sys.stdout
try:
    sys.stdout = sys.stderr
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def write_msg(obj: dict) -> None:
    line = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    with _PROTO_LOCK:
        try:
            _proto.write(line + "\n")
            _proto.flush()
        except Exception:
            pass


def emit(ev: dict) -> None:
    write_msg({"type": "event", "event": ev})


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--job", help="任务 JSON 文件路径")
    parser.add_argument("--export", help="只导出已有 projectId")
    parser.add_argument("--format", default="ass")
    parser.add_argument("--output-dir", default="")
    parser.add_argument("--preview", help="为已有视频生成编辑器预览代理")
    parser.add_argument("--out", default="")
    parser.add_argument("--project-id", default="")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--relayout", default="", help="只重新排版已有项目（single/double）")
    parser.add_argument("--line-mode", default="single")
    args = parser.parse_args()

    # 内核模块在设置好 DLL 搜索路径后再导入
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.paths import setup_runtime_dlls, project_file, OUTPUT_DIR, ensure_dirs
    setup_runtime_dlls()
    ensure_dirs()

    if args.export:
        try:
            from core import subtitle
            pf = project_file(args.export)
            if not pf.exists():
                raise FileNotFoundError(f"找不到字幕项目文件：{pf}")
            project = json.loads(pf.read_text(encoding="utf-8"))
            formats = [f.strip().lower() for f in str(args.format or "ass").split(",") if f.strip()]
            out_dir = Path(args.output_dir) if args.output_dir else OUTPUT_DIR
            fallback = False
            try:
                paths = subtitle.export_project(project, out_dir, formats)
            except OSError:
                if out_dir.resolve() == OUTPUT_DIR.resolve():
                    raise
                paths = subtitle.export_project(project, OUTPUT_DIR, formats)
                fallback = True
            write_msg({"type": "result", "ok": True, "outputs": paths, "projectId": args.export, "fallback": fallback})
            return 0
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            write_msg({"type": "result", "ok": False, "error": str(e)})
            return 1

    if args.relayout:
        try:
            from core import pipeline
            result = pipeline.relayout_project(args.relayout, args.line_mode or "single", emit)
            result.pop("ok", None)
            write_msg(dict({"type": "result", "ok": True}, **result))
            return 0
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            write_msg({"type": "result", "ok": False, "error": str(e)})
            return 1

    if args.preview:
        try:
            from core import media
            if not args.out:
                raise ValueError("missing --out")
            pid = args.project_id or ""
            def pcb(p: float):
                write_msg({"type": "event", "event": {"type": "preview-progress", "projectId": pid,
                                                       "progress": round(max(0.0, min(1.0, p)) * 100.0, 2),
                                                       "detail": "生成编辑器预览视频"}})
            path = media.make_preview(args.preview, args.out, progress_cb=pcb, force=args.force)
            write_msg({"type": "result", "ok": True, "previewPath": path})
            return 0
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            write_msg({"type": "result", "ok": False, "error": str(e)})
            return 1

    job_path = args.job
    if not job_path:
        write_msg({"type": "result", "ok": False, "error": "missing --job"})
        return 2
    try:
        job = json.loads(Path(job_path).read_text(encoding="utf-8-sig"))
    except Exception as e:  # noqa: BLE001
        write_msg({"type": "result", "ok": False, "error": f"无法读取任务文件：{e}"})
        return 2

    try:
        from core import pipeline
        result = pipeline.run_pipeline(job, emit)
        result.pop("ok", None)
        write_msg(dict({"type": "result", "ok": True}, **result))
        # 所有产物/结果/预览已写完并刷新。第三方 C++/CUDA/llama.cpp 库在 Python 退出析构时偶发原生崩溃，
        # 会让主进程把已成功保存的任务判成“生成失败”；这里直接以成功码退出，由操作系统回收显存/资源。
        try:
            _proto.flush()
        except Exception:
            pass
        try:
            sys.stderr.flush()
        except Exception:
            pass
        os._exit(0)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        friendly = str(e)
        if "cublas64_12.dll" in friendly or "cublas" in friendly.lower():
            friendly = "GPU 加速库加载失败（CUDA/cuBLAS），请确认 runtime 目录完整"
        elif "Library cudnn" in friendly or "cudnn" in friendly.lower():
            friendly = "GPU 加速库加载失败（cuDNN），请确认 runtime 目录完整"
        elif "out of memory" in friendly.lower() or "cuda error" in friendly.lower() and "memory" in friendly.lower():
            friendly = "显存不足：请关闭其他占用显卡的程序，或改选更小的模型"
        write_msg({"type": "result", "ok": False, "error": friendly, "detail": traceback.format_exc()[-3000:]})
        return 1


if __name__ == "__main__":
    sys.exit(main())
