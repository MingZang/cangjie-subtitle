# -*- coding: utf-8 -*-
"""仓颉字幕 · 本地模型下载器（ModelScope 国内源，断点续传 + SHA256 校验）

用法:
    python scripts/download_models.py            # 下载清单中的全部模型
    python scripts/download_models.py --only asr-kotoba,mt-7b
    python scripts/download_models.py --verify   # 只校验已下载文件

下载内容全部保存在 <项目根>/models 下；进度写入 models/status.json。
"""
from __future__ import annotations

import argparse
import concurrent.futures as futures
import hashlib
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import requests

ROOT = Path(__file__).resolve().parents[1]
MODELS_DIR = ROOT / "models"
STATUS_FILE = MODELS_DIR / "status.json"
MANIFEST_FILE = MODELS_DIR / "manifest.json"
LOG_FILE = MODELS_DIR / "download.log"

API = "https://www.modelscope.cn/api/v1/models/{repo}/repo/files?Revision=master&Root="
RESOLVE = "https://www.modelscope.cn/models/{repo}/resolve/master/{path}"
UA = "CangjieSubtitle/0.1 (local model downloader)"

# 说明：全部走 ModelScope 国内 CDN。kotoba / whisper 的 CT2 权重为社区镜像，
# 文件大小与 SHA256 由 ModelScope 记录，下载后会再校验一次；许可信息见 manifest。
MODEL_SPECS = [
    {
        "key": "asr-kotoba",
        "group": "asr",
        "label": "Kotoba Whisper v2.0",
        "repo": "philpw99/kotoba-whisper-v2.0-faster",
        "dir": "asr/kotoba-whisper-v2.0-faster",
        "files": ["model.bin", "config.json", "preprocessor_config.json", "tokenizer.json", "vocabulary.json", "configuration.json", "README.md"],
        "license": "MIT（上游 kotoba-tech/kotoba-whisper-v2.0-faster）",
        "license_file": None,
        "role": "日语识别 · 默认候选（CTranslate2 / faster-whisper 格式）",
    },
    {
        "key": "asr-turbo",
        "group": "asr",
        "label": "Whisper Large v3 Turbo",
        "repo": "pengzhendong/faster-whisper-large-v3-turbo",
        "dir": "asr/faster-whisper-large-v3-turbo",
        "files": ["model.bin", "config.json", "preprocessor_config.json", "tokenizer.json", "vocabulary.json", "README.md"],
        "license": "MIT（上游 openai/whisper-large-v3-turbo，CTranslate2 转换）",
        "license_file": None,
        "role": "日语识别 · 速度候选",
    },
    {
        "key": "asr-large-v3",
        "group": "asr",
        "label": "Whisper Large v3",
        "repo": "pengzhendong/faster-whisper-large-v3",
        "dir": "asr/faster-whisper-large-v3",
        "files": ["model.bin", "config.json", "preprocessor_config.json", "tokenizer.json", "vocabulary.json", "README.md"],
        "license": "MIT（上游 openai/whisper-large-v3，CTranslate2 转换）",
        "license_file": None,
        "role": "日语识别 · 质量候选",
    },
    {
        "key": "mt-7b",
        "group": "translation",
        "label": "混元 Hy-MT3-7B（Q4_K_M / Q8_0）",
        "repo": "Tencent-Hunyuan/Hy-MT3-7B-GGUF",
        "dir": "translation/Hy-MT3-7B-GGUF",
        "files": ["Hy-MT3-7B-Q4_K_M.gguf", "Hy-MT3-7B-Q8_0.gguf", "LICENSE.txt", "README_CN.md", "README.md", "configuration.json"],
        "license": "Apache-2.0",
        "license_file": "LICENSE.txt",
        "role": "日中翻译 · 默认（Q4_K_M）与质量档（Q8_0），llama.cpp GGUF",
    },
    {
        "key": "mt-1.8b",
        "group": "translation",
        "label": "混元 Hy-MT3-1.8B（Q8_0）",
        "repo": "Tencent-Hunyuan/Hy-MT3-1.8B-GGUF",
        "dir": "translation/Hy-MT3-1.8B-GGUF",
        "files": ["Hy-MT3-1.8B-Q8_0.gguf", "LICENSE.txt", "README_CN.md", "README.md", "configuration.json"],
        "license": "Apache-2.0",
        "license_file": "LICENSE.txt",
        "role": "日中翻译 · 快速档",
    },
    {
        "key": "review-qwen3-8b",
        "group": "review",
        "label": "Qwen3-8B-Heretic 审校模型（Q4_K_M）",
        "repo": "R4C3R/qwen3-8b-heretic:q4_k_m",
        "dir": "translation/Qwen3-8B-heretic-GGUF",
        "license": "Apache-2.0",
        "role": "独立审校 · 二次校对语义与通顺度（llama.cpp GGUF，约 4.7GB）",
        "local_only": True,
        "files": ["Qwen3-8B-heretic-Q4_K_M.gguf", "LICENSE.txt"],
        "local_files": [
            {"name": "Qwen3-8B-heretic-Q4_K_M.gguf", "size": 5027784288, "sha256": "a0bed9f371e54f81abcd5bfd1b39305faf507ef502c60bf221940b7c233c05c3"},
            {"name": "LICENSE.txt", "size": 12784, "sha256": "293d0cfaa027ee68e15c79b28bda1c824569697c970ad1cd01858bc7695e74fa"},
        ],
    },
]

_lock = threading.Lock()
_status = {"state": "starting", "startedAt": datetime.now(timezone.utc).isoformat(), "updatedAt": None, "totalBytes": 0, "doneBytes": 0, "files": {}, "models": {}}


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def save_status() -> None:
    with _lock:
        _status["updatedAt"] = now_iso()
        done = sum(v.get("done", 0) for v in _status["files"].values())
        total = sum(v.get("size", 0) for v in _status["files"].values())
        _status["doneBytes"] = done
        _status["totalBytes"] = total
        tmp = STATUS_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(_status, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, STATUS_FILE)


def build_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA})
    return s


def fetch_repo_files(session: requests.Session, repo: str) -> dict[str, dict]:
    last = None
    for attempt in range(5):
        try:
            r = session.get(API.format(repo=repo), timeout=30)
            r.raise_for_status()
            files = (r.json().get("Data") or {}).get("Files") or []
            return {f["Name"]: f for f in files}
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"无法读取仓库文件列表 {repo}: {last}")


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1024 * 1024 * 8)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def download_one(spec: dict, name: str, meta: dict, session: requests.Session) -> None:
    """下载单个文件；支持 .part 断点续传与校验。"""
    key = f"{spec['key']}/{name}"
    dest = MODELS_DIR / spec["dir"] / name
    part = dest.with_name(dest.name + ".part")
    size = int(meta.get("Size") or 0)
    expected_sha = meta.get("Sha256") or None
    with _lock:
        _status["files"][key] = {"done": 0, "size": size, "state": "checking", "model": spec["key"], "name": name, "sha256": expected_sha}
    save_status()

    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size == size and size > 0:
        if not expected_sha or sha256_of(dest) == expected_sha:
            with _lock:
                _status["files"][key]["done"] = size
                _status["files"][key]["state"] = "done"
            save_status()
            log(f"✓ 已存在 {spec['dir']}/{name}")
            return
        log(f"! 校验不一致，重新下载 {spec['dir']}/{name}")
        dest.unlink()

    url = RESOLVE.format(repo=spec["repo"], path=quote(name))
    last_error = None
    for attempt in range(1, 9):
        try:
            done = part.stat().st_size if part.exists() else 0
            if done > size and size > 0:
                part.unlink()
                done = 0
            headers = {"Range": f"bytes={done}-"} if done > 0 else {}
            with _status_lock_update(key, {"state": "downloading"}):
                pass
            t0 = time.time()
            last_save = 0.0
            with session.get(url, headers=headers, stream=True, timeout=(20, 120)) as r:
                if r.status_code == 416:
                    # Range 超出（可能已完成）
                    if size and done == size:
                        break
                    part.unlink(missing_ok=True)
                    continue
                if done > 0 and r.status_code != 206:
                    # 服务端不支持续传则重下
                    done = 0
                    part.unlink(missing_ok=True)
                r.raise_for_status()
                mode = "ab" if done > 0 and r.status_code == 206 else "wb"
                with open(part, mode) as f:
                    for chunk in r.iter_content(1024 * 1024 * 4):
                        if not chunk:
                            continue
                        f.write(chunk)
                        done += len(chunk)
                        now = time.time()
                        if now - last_save > 0.4:
                            last_save = now
                            with _lock:
                                _status["files"][key]["done"] = done
                            save_status()
            got = part.stat().st_size if part.exists() else 0
            if size and got != size:
                raise IOError(f"大小不符 got={got} expected={size}")
            if got == 0:
                raise IOError("空文件")
            if expected_sha:
                with _lock:
                    _status["files"][key]["state"] = "verifying"
                    _status["files"][key]["done"] = got
                save_status()
                actual = sha256_of(part)
                if actual != expected_sha:
                    part.unlink(missing_ok=True)
                    raise IOError(f"SHA256 不一致 actual={actual[:12]} expected={expected_sha[:12]}")
            os.replace(part, dest)
            dt = max(time.time() - t0, 0.001)
            with _lock:
                _status["files"][key]["done"] = got
                _status["files"][key]["state"] = "done"
            save_status()
            log(f"✓ {spec['dir']}/{name}  {got/1e9:.2f} GB  ({got/dt/1e6:.1f} MB/s)")
            return
        except Exception as e:  # noqa: BLE001
            last_error = e
            with _lock:
                _status["files"][key]["state"] = "retrying"
                _status["files"][key]["error"] = str(e)[:200]
            save_status()
            log(f"↻ 重试 {attempt}/8 {spec['dir']}/{name}: {str(e)[:120]}")
            time.sleep(min(2 * attempt, 10))
    with _lock:
        _status["files"][key]["state"] = "error"
        _status["files"][key]["error"] = str(last_error)[:200]
    save_status()
    raise RuntimeError(f"下载失败 {spec['dir']}/{name}: {last_error}")


class _status_lock_update:
    def __init__(self, key: str, patch: dict):
        self.key = key
        self.patch = patch

    def __enter__(self):
        with _lock:
            _status["files"][self.key].update(self.patch)

    def __exit__(self, *exc):
        return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="", help="只处理指定 key，逗号分隔")
    parser.add_argument("--verify", action="store_true", help="只校验已下载文件")
    args = parser.parse_args()

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    specs = [s for s in MODEL_SPECS if not only or s["key"] in only]
    session = build_session()
    tasks: list[tuple[dict, str, dict]] = []
    manifest = {"generatedAt": now_iso(), "source": "ModelScope", "models": []}
    for spec in specs:
        if spec.get("local_only"):
            # 审校模型来自 Ollama/HuggingFace 社区打包，不在 ModelScope 清单内；仅校验本地文件并保留记录，不重新下载。
            record = {"key": spec["key"], "group": spec["group"], "label": spec["label"], "repo": spec["repo"], "dir": spec["dir"], "license": spec["license"], "role": spec["role"], "files": []}
            present = True
            for f in spec.get("local_files", []):
                dest = MODELS_DIR / spec["dir"] / f["name"]
                ok = dest.exists() and dest.stat().st_size == int(f["size"])
                if not ok:
                    present = False
                record["files"].append({"name": f["name"], "size": int(f["size"]), "sha256": f["sha256"]})
                with _lock:
                    _status["files"][f'{spec["key"]}/{f["name"]}'] = {"done": int(f["size"]) if ok else 0, "size": int(f["size"]), "state": "done" if ok else "missing", "model": spec["key"], "name": f["name"], "sha256": f["sha256"]}
                if args.verify:
                    tasks.append((spec, f["name"], {"Size": int(f["size"]), "Sha256": f["sha256"]}))
            manifest["models"].append(record)
            if not args.verify:
                with _lock:
                    _status["models"][spec["key"]] = {"label": spec["label"], "state": "done" if present else "missing", "repo": spec["repo"], "license": spec["license"], "dir": spec["dir"], "role": spec["role"]}
            continue
        try:
            files = fetch_repo_files(session, spec["repo"])
        except Exception as e:  # noqa: BLE001
            log(f"读取失败 {spec['repo']}: {e}")
            with _lock:
                _status["models"][spec["key"]]["state"] = "error"
            continue
        record = {"key": spec["key"], "group": spec["group"], "label": spec["label"], "repo": spec["repo"], "dir": spec["dir"], "license": spec["license"], "role": spec["role"], "files": []}
        for name in spec["files"]:
            meta = files.get(name)
            if not meta:
                log(f"! 仓库 {spec['repo']} 中没有 {name}，跳过")
                continue
            record["files"].append({"name": name, "size": int(meta.get("Size") or 0), "sha256": meta.get("Sha256")})
            tasks.append((spec, name, meta))
        manifest["models"].append(record)

    if args.verify:
        # 仅校验：绝不改写 status.json / manifest.json
        errors = []
        for spec, name, meta in tasks:
            dest = MODELS_DIR / spec["dir"] / name
            ok = dest.exists() and dest.stat().st_size == int(meta.get("Size") or 0)
            if ok and meta.get("Sha256"):
                ok = sha256_of(dest) == meta["Sha256"]
            print(("OK  " if ok else "BAD ") + f"{spec['dir']}/{name}")
            if not ok:
                errors.append(name)
        print("校验完成：全部通过" if not errors else f"校验失败 {len(errors)} 项")
        return 1 if errors else 0

    MANIFEST_FILE.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    for spec in specs:
        with _lock:
            _status["models"][spec["key"]] = {"label": spec["label"], "state": "queued", "repo": spec["repo"], "license": spec["license"], "dir": spec["dir"], "role": spec["role"]}
    save_status()

    log(f"开始检查/下载 {len(tasks)} 个文件，共 {sum(int(t[2].get('Size') or 0) for t in tasks)/1e9:.2f} GB")
    errors = []

    # 先并发跑大文件；权重文件之间并发 3 个，小文件随后补齐
    weights = [t for t in tasks if int(t[2].get("Size") or 0) > 10_000_000]
    smalls = [t for t in tasks if int(t[2].get("Size") or 0) <= 10_000_000]
    with futures.ThreadPoolExecutor(max_workers=3) as pool:
        futs = [pool.submit(download_one, spec, name, meta, build_session()) for spec, name, meta in weights]
        for fut in futures.as_completed(futs):
            try:
                fut.result()
            except Exception as e:  # noqa: BLE001
                errors.append(str(e))
                log("ERROR " + str(e))
    with futures.ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(download_one, spec, name, meta, build_session()) for spec, name, meta in smalls]
        for fut in futures.as_completed(futs):
            try:
                fut.result()
            except Exception as e:  # noqa: BLE001
                errors.append(str(e))
                log("ERROR " + str(e))

    for spec in specs:
        if not any(t[0]["key"] == spec["key"] for t in tasks):
            continue
        states = [v["state"] for k, v in _status["files"].items() if v["model"] == spec["key"]]
        with _lock:
            _status["models"][spec["key"]]["state"] = "done" if states and all(s == "done" for s in states) else "error"
    with _lock:
        _status["state"] = "done" if not errors else "error"
        _status["finishedAt"] = now_iso()
        _status["errors"] = errors
    save_status()
    log("全部完成" if not errors else f"完成但有 {len(errors)} 个错误")
    return 0 if not errors else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    sys.exit(main())
