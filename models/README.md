# 模型下载与放置

模型权重共约 **25GB**，不随 Git 仓库或独立包附带。本目录保留 `manifest.json`、`LICENSES.txt`、`README.md`。

## 放置位置

将模型放到独立版根目录的 `models/` 下，保持目录和文件名，不要全部堆在 `models/` 根目录：

```text
models/
├─ asr/
│  ├─ faster-whisper-large-v3-turbo/   # model.bin、config.json、preprocessor_config.json、tokenizer.json、vocabulary.json、README.md
│  ├─ faster-whisper-large-v3/         # 同上
│  └─ kotoba-whisper-v2.0-faster/      # 同上
└─ translation/
   ├─ Hy-MT3-7B-GGUF/                  # Hy-MT3-7B-Q4_K_M.gguf、Hy-MT3-7B-Q8_0.gguf、LICENSE.txt、README.md、README_CN.md、configuration.json
   ├─ Hy-MT3-1.8B-GGUF/                # Hy-MT3-1.8B-Q8_0.gguf、LICENSE.txt、README.md、README_CN.md、configuration.json
   └─ Qwen3-8B-heretic-GGUF/           # Qwen3-8B-heretic-Q4_K_M.gguf、LICENSE.txt（可选审校）
```

## 下载

| 模型 | 来源 | 放置目录 |
|---|---|---|
| Whisper Large-v3 Turbo | [ModelScope](https://www.modelscope.cn/models/pengzhendong/faster-whisper-large-v3-turbo) | `asr/faster-whisper-large-v3-turbo/` |
| Whisper Large-v3 | [ModelScope](https://www.modelscope.cn/models/pengzhendong/faster-whisper-large-v3) | `asr/faster-whisper-large-v3/` |
| Kotoba Whisper v2.0 | [ModelScope](https://www.modelscope.cn/models/philpw99/kotoba-whisper-v2.0-faster) | `asr/kotoba-whisper-v2.0-faster/` |
| Hy-MT3-7B GGUF | [ModelScope](https://www.modelscope.cn/models/Tencent-Hunyuan/Hy-MT3-7B-GGUF) | `translation/Hy-MT3-7B-GGUF/` |
| Hy-MT3-1.8B GGUF | [ModelScope](https://www.modelscope.cn/models/Tencent-Hunyuan/Hy-MT3-1.8B-GGUF) | `translation/Hy-MT3-1.8B-GGUF/` |
| Qwen3-8B-Heretic Q4_K_M（可选） | [Ollama](https://ollama.com/R4C3R/qwen3-8b-heretic:q4_k_m) | `translation/Qwen3-8B-heretic-GGUF/Qwen3-8B-heretic-Q4_K_M.gguf` |

- 独立版：双击包内 `下载模型.cmd` 自动下载前 5 个模型（断点续传 + SHA-256 校验）。
- 源码环境：`python scripts/download_models.py`（可加 `--only asr-turbo,mt-7b`）；校验用 `--verify`。
- Qwen 审校模型可选：`ollama pull R4C3R/qwen3-8b-heretic:q4_k_m`，取 sha256 前缀 `a0bed9f371e5` 的 blob，重命名为 `Qwen3-8B-heretic-Q4_K_M.gguf` 放入上表目录。
- 所有下载文件放好后，界面模型状态应显示已就绪；Qwen 缺失时独立审校自动跳过，不影响识别与翻译。
