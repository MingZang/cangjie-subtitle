# 本地模型说明

模型权重体积较大（合计约 25.18 GB），**不提交到 Git 仓库**。本目录只保留：

- `manifest.json`：模型文件清单与 SHA-256 / 大小记录
- `status.json`：模型校验状态
- `LICENSES.txt`：第三方模型许可摘要
- `README.md`：获取与校验说明

## 下载好的模型放哪个文件夹？

所有模型都放在仓库根目录下的 `models/` 文件夹里，**必须按下面的目录结构放置**，不要把所有文件直接散放在 `models/` 根目录：

```text
仓颉字幕/
└─ models/
   ├─ asr/
   │  ├─ faster-whisper-large-v3-turbo/   ← 极速档识别模型
   │  │  ├─ model.bin
   │  │  ├─ config.json
   │  │  ├─ tokenizer.json
   │  │  ├─ vocabulary.json
   │  │  ├─ preprocessor_config.json
   │  │  └─ README.md
   │  ├─ faster-whisper-large-v3/         ← 高精度档识别模型
   │  │  └─ （文件结构同上）
   │  └─ kotoba-whisper-v2.0-faster/      ← Kotoba 识别模型
   │     └─ （model.bin + 配置、词表等文件）
   └─ translation/
      ├─ Hy-MT3-7B-GGUF/                   ← 主力翻译模型（7B）
      │  ├─ Hy-MT3-7B-Q4_K_M.gguf          ← 均衡/高精度档使用
      │  ├─ Hy-MT3-7B-Q8_0.gguf            ← 极致质量档使用
      │  ├─ LICENSE.txt
      │  └─ README.md / README_CN.md / configuration.json
      ├─ Hy-MT3-1.8B-GGUF/                 ← 极速省显存档翻译模型
      │  ├─ Hy-MT3-1.8B-Q8_0.gguf
      │  └─ LICENSE.txt / README.md / README_CN.md / configuration.json
      └─ Qwen3-8B-heretic-GGUF/            ← 独立审校模型
         ├─ Qwen3-8B-heretic-Q4_K_M.gguf   ← 文件名必须保持一致
         └─ LICENSE.txt
```

说明：

- **自动下载**：`python scripts/download_models.py` 会自动在 `models/` 下创建对应子目录并放入文件，不需要手动移动；它会下载上面前 5 个模型。
- **手动下载**：下载后请保持压缩包/仓库内的原始文件名，把每个模型的完整文件组放进对应的子文件夹，不要只放主权重而漏掉 `config.json`、`tokenizer.json`、`vocabulary.json` 等配置文件。
- **审校模型**：从 Ollama 获取后，把 blob 重命名为 `Qwen3-8B-heretic-Q4_K_M.gguf`，放进 `models/translation/Qwen3-8B-heretic-GGUF/`。
- **下载后校验**：在项目根目录运行 `python scripts/download_models.py --verify`；全部通过后，软件设置页/工作台「本地模型」会显示 6 个模型「已就绪」。
- 如果你拿到的是完整独立便携版，模型已经放在同样的 `models/` 目录中，直接使用即可，无需再下载。

## 直接下载链接

模型权重遵循各自的上游开源/开放许可，不需要上传到本仓库。下面是可以直接获取的定向来源：

| 模型 | 来源链接 | 下载后目录 |
|---|---|---|
| Whisper Large-v3 Turbo（CT2） | https://www.modelscope.cn/models/pengzhendong/faster-whisper-large-v3-turbo | `asr/faster-whisper-large-v3-turbo/` |
| Whisper Large-v3（CT2） | https://www.modelscope.cn/models/pengzhendong/faster-whisper-large-v3 | `asr/faster-whisper-large-v3/` |
| Kotoba Whisper v2.0 faster | https://www.modelscope.cn/models/philpw99/kotoba-whisper-v2.0-faster | `asr/kotoba-whisper-v2.0-faster/` |
| 混元 Hy-MT3-7B GGUF（Q4_K_M / Q8_0） | https://www.modelscope.cn/models/Tencent-Hunyuan/Hy-MT3-7B-GGUF | `translation/Hy-MT3-7B-GGUF/` |
| 混元 Hy-MT3-1.8B GGUF（Q8_0） | https://www.modelscope.cn/models/Tencent-Hunyuan/Hy-MT3-1.8B-GGUF | `translation/Hy-MT3-1.8B-GGUF/` |
| Qwen3-8B-Heretic Q4_K_M（审校） | https://ollama.com/R4C3R/qwen3-8b-heretic:q4_k_m | `translation/Qwen3-8B-heretic-GGUF/Qwen3-8B-heretic-Q4_K_M.gguf` |

- 自动下载前 5 个模型：在仓库根目录运行 `python scripts/download_models.py`（可加 `--only asr-turbo,mt-7b` 只下所需模型），脚本会自动校验 SHA-256。
- 审校模型：`ollama pull R4C3R/qwen3-8b-heretic:q4_k_m` 获取，取出 SHA-256 前缀为 `a0bed9f371e5` 的约 5.03GB blob，重命名为 `Qwen3-8B-heretic-Q4_K_M.gguf` 放入上表目录；同目录需要保留 Apache-2.0 `LICENSE.txt`。
- 只使用翻译功能时，可只下载 ASR + Hy-MT3；不使用独立审校时可在预设中关闭台词优化/审校（或在代码中配置禁用）。

## 模型组成

| 分组 | 模型 | 体积（约） |
|---|---|---:|
| ASR | Whisper Large-v3 Turbo (`asr/faster-whisper-large-v3-turbo`) | 1.51 GB |
| ASR | Whisper Large-v3 (`asr/faster-whisper-large-v3`) | 2.88 GB |
| ASR | Kotoba Whisper v2.0 faster (`asr/kotoba-whisper-v2.0-faster`) | 1.41 GB |
| 翻译 | 混元 Hy-MT3-1.8B Q8_0 (`translation/Hy-MT3-1.8B-GGUF`) | 1.78 GB |
| 翻译 | 混元 Hy-MT3-7B Q4_K_M / Q8_0 (`translation/Hy-MT3-7B-GGUF`) | 4.79 GB + 8.13 GB |
| 审校 | Qwen3-8B-Heretic Q4_K_M (`translation/Qwen3-8B-heretic-GGUF`) | 4.68 GB |

下载时：

1. 将权重按 `models/asr/...`、`models/translation/...` 的目录结构放入本目录；
2. 不要只下载主权重文件，还需保留同目录下的 `config.json`、`tokenizer.json`、`vocabulary.json`、`README.md`、`LICENSE.txt` 等小文件；
3. 运行 `python scripts/download_models.py`（默认 ModelScope 国内源）可自动下载并校验 SHA-256；详见脚本头部参数说明；
4. 校验通过后界面「本地模型」会显示 6 个模型已就绪。

## 许可

各模型的许可与版权见 `LICENSES.txt` 及每个模型目录内的 `LICENSE.txt` / `README.md`，以及仓库根目录 `THIRD_PARTY_NOTICES.txt` 和 `licenses/`。模型权重遵循其各自上游许可；本仓库不重新分发权重。
