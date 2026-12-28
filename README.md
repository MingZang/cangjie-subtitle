# 仓颉字幕 · Cangjie Subtitle

> 本地、离线、日式视频字幕桌面工具（Windows）  
> 导入日语视频 → 本地语音识别 → 中文翻译与台词优化 → 可视化字幕编辑 → 导出 ASS / SRT

<p align="center">
  <a href="docs/media/cangjie-brand-film-1080p.mp4">
    <img src="docs/media/brand-film-cover.png" width="640" alt="仓颉字幕品牌片">
  </a>
</p>

<p align="center"><a href="docs/media/cangjie-brand-film-1080p.mp4">▶ 观看仓颉字幕品牌片（81.8 秒 · 1080p）</a></p>

---

## 项目亮点

- **本地离线、视频不上传**：识别、翻译、审校与导出均在本机完成；无需注册账号。
- **四档内置预设**：极速省显存、均衡推荐、高精度、极致质量；全部可编辑、另存为自定义预设或恢复出厂参数。
- **生成的每个环节都可控**：日语 ASR（Whisper Large-v3 / Turbo / Kotoba）、本地翻译（混元 Hy-MT3 1.8B / 7B、Q4 / Q8）、独立审校模型（Qwen3-8B-Heretic）。
- **生成前资源预检**：实时读取显存与内存，按安全并行模型自动降档；单路仍不足时拦截并说明缺口。
- **可视化字幕编辑器**：时间轴气泡拖动、预览字幕自由拖动、统一 / 单独修改样式、字体 / 颜色 / 描边 / 位置 / 淡入淡出、撤销重做、逐句校对。
- **异常与可读性保护**：翻译异常字幕柔和暗红提示；字幕最短可读时长约 1 秒、过密小气泡自动合并、利用空隙适度顺延。
- **已有字幕可继续编辑**：ASS / SSA / SRT 直接导入；无视频也能独立编辑排版，拖入视频即可关联预览。
- **完整导出**：ASS（保留样式）与 SRT；同名文件不覆盖，自动追加 `(1)`、`(2)` 序号。
- **本地项目与缓存**：项目自动保存、历史项目可恢复；关闭软件自动清理临时缓存，不清除项目、字体与导出文件。

## 品牌片

[<img src="docs/media/brand-film-cover.png" width="640" alt="仓颉字幕品牌片封面">](docs/media/cangjie-brand-film-1080p.mp4)

1920×1080 · 24fps · 81.8s · 产品叙事与品牌氛围片  
<a href="docs/media/cangjie-brand-film-1080p.mp4">▶ 观看品牌片</a>

> 品牌片使用自绘示意界面与原创矢量场景，旁白为 AI 配音；真实软件功能以源码与使用说明为准。

## 界面预览

| 工作台 | 预设档位 |
|:---:|:---:|
| ![工作台](docs/screens/01_workbench.png) | ![预设](docs/screens/02_presets.png) |
| **字幕编辑器** | **无视频 · 仅字幕编辑** |
| ![编辑器](docs/screens/04_editor.png) | ![仅字幕编辑](docs/screens/05_editor_subtitle_only.png) |

> 截图中的视频名称与示例短片为演示素材；更多界面见 `docs/screens/` 与 `docs/`。

---

## 技术架构

```
仓颉字幕.exe (C# 启动器)
   └─ Electron 45 应用 (app/)
        ├─ 渲染层：原生 HTML / CSS / JS（无框架、无外部网络资源）
        │    ├─ 工作台：视频队列 / 预设 / 资源显示
        │    ├─ 字幕编辑器：时间轴 / 预览 / 统一与单独修改 / 导出
        │    └─ 预设 / 设置
        └─ Python 3.13 内核 (core/worker.py)
             ├─ faster-whisper 1.2.1 + CTranslate2 4.6.3 + CUDA 12 运行库
             ├─ llama-cpp-python 0.4.7 + CUDA 13 运行库
             ├─ AV / FFmpeg：音频抽取、代理预览、视频解码
             ├─ onnxruntime：VAD
             └─ jieba：字幕换行分词
```

核心流程：

1. **资源预检**：`app/preflight.js` 与 `core/resources.py` 使用同一套显存 / 内存安全模型；后台自动选择安全并行数。
2. **语音识别**：分块识别 + 断点缓存；Large-v3 保留贪心补召、复听核验、词时间空洞拆分，避免跨大段静音的长条字幕。
3. **翻译与优化**：Hy-MT3 分层模型；可开关 AI 台词优化与审校，异常结果进入暗红提示。
4. **排版与可读性**：`core/subtitle.py` 负责自适应折行、时间比例拆分、最短可读时长、过短相邻字幕合并与安全顺延。
5. **编辑器**：项目 JSON 保存到 `.data/projects/`；预览代理按需生成；导出 ASS / SRT 自动处理重名。

## 目录结构

```
app/                 Electron 应用（main.js / preload.js / preflight.js / renderer/）
core/                Python 识别、翻译、排版、导出与资源内核
docs/                技术说明、使用门槛、截图与演示媒体
licenses/            第三方许可与版权声明
法律文档/            用户协议、隐私政策、免责声明
scripts/             模型下载脚本与发布打包工具
models/              模型清单、状态与许可（权重不随仓库分发）
runtime/             运行时说明（二进制由本机构建或便携包提供）
使用说明.txt          面向最终用户的详细使用说明
```

## 快速开始（直接使用）

本仓库是**源码仓库**；体积较大的模型权重、Python / CUDA / Electron 二进制与完整便携包未提交到 GitHub。

- 如你获取到作者发布的 **独立便携版**：解压后双击 `仓颉字幕.exe` 即可运行，无需安装 Python、CUDA Toolkit、FFmpeg 或联网下载模型。
- 独立便携版内置完整 Python 3.13、Electron、FFmpeg、CUDA 运行库和 6 个本地模型；压缩包约 26GB，解压约 29GB，不放入 Git 仓库。

运行环境：Windows 10/11 x64；GPU 加速建议 NVIDIA 显卡（支持 CUDA 12 的较新驱动），显存与内存门槛详见 [docs/电脑使用门槛.md](docs/电脑使用门槛.md)。

## 从源码运行（开发）

需要：Node.js（用于 Electron 开发）· Python 3.13 · NVIDIA 驱动。首次安装依赖与模型：

```powershell
# 1) 前端依赖（Electron）
cd app
npm install

# 2) 安装 Python 依赖（开发环境可使用 runtime/venv）
#    安装 faster-whisper、ctranslate2、llama-cpp-python、av、onnxruntime、jieba、numpy 等

# 3) 下载模型权重到 models/（ModelScope 国内源）
python scripts/download_models.py

# 4) 启动开发版
npm start
```

打包发布：

```powershell
# 在项目根目录生成不含用户数据的白名单发布目录
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/make-release.ps1
```

> 独立便携版还需要将完整 Python 运行时放入 `runtime/python`（主进程会优先使用它），并保留 `runtime/bin`、`runtime/cuda12`、`runtime/cuda13` 与 `models`。模型与第三方运行时许可见 `licenses/`、`models/LICENSES.txt`、`THIRD_PARTY_NOTICES.txt`。

## 模型与体积说明

| 组件 | 体积（约） | 是否提交到仓库 |
|---|---:|---|
| 语音识别 3 个模型（Kotoba / Large-v3 Turbo / Large-v3） | 5.8 GB | 否 |
| 翻译 3 个模型（Hy-MT3 1.8B / 7B Q4 / Q8） | 14.6 GB | 否 |
| 审校模型（Qwen3-8B-Heretic Q4_K_M） | 4.7 GB | 否 |
| 独立运行时（Python + CUDA + FFmpeg + Electron） | ~3.8 GB | 否 |
| 完整便携包 ZIP | 26.05 GB | 否 |

GitHub 单文件限制 100MB、Release 单附件限制 2GB，因此 4.7–8.1GB 的单体模型权重与 26GB 便携包无法直接通过普通 Git 仓库分发。  
本仓库已保留模型清单、许可、下载脚本与快速开始文档；模型权重建议从原发布渠道或 ModelScope 获取，运行时由本地构建或便携包提供。

- 模型清单与状态：[models/manifest.json](models/manifest.json)、[models/LICENSES.txt](models/LICENSES.txt)
- 下载脚本：[scripts/download_models.py](scripts/download_models.py)
- 说明：[models/README.md](models/README.md)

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

## 模型直接下载链接

模型权重属于各自的开源/开放许可项目，**不需要由本仓库重复上传**；按需从下面的来源下载即可。全部下载到 `models/` 并按目录放置后，软件即可离线运行。

| 用途 | 推荐模型 | 下载来源（定向链接） | 放置目录 |
|---|---|---|---|
| 日语 ASR · 速度档 | Whisper Large-v3 Turbo（CTranslate2） | [ModelScope · pengzhendong/faster-whisper-large-v3-turbo](https://www.modelscope.cn/models/pengzhendong/faster-whisper-large-v3-turbo) | `models/asr/faster-whisper-large-v3-turbo/` |
| 日语 ASR · 质量档 | Whisper Large-v3（CTranslate2） | [ModelScope · pengzhendong/faster-whisper-large-v3](https://www.modelscope.cn/models/pengzhendong/faster-whisper-large-v3) | `models/asr/faster-whisper-large-v3/` |
| 日语 ASR · 轻量档 | Kotoba Whisper v2.0 faster | [ModelScope · philpw99/kotoba-whisper-v2.0-faster](https://www.modelscope.cn/models/philpw99/kotoba-whisper-v2.0-faster) | `models/asr/kotoba-whisper-v2.0-faster/` |
| 日中翻译 · 主力 | 混元 Hy-MT3-7B GGUF（Q4_K_M / Q8_0） | [ModelScope · Tencent-Hunyuan/Hy-MT3-7B-GGUF](https://www.modelscope.cn/models/Tencent-Hunyuan/Hy-MT3-7B-GGUF) | `models/translation/Hy-MT3-7B-GGUF/` |
| 日中翻译 · 快速档 | 混元 Hy-MT3-1.8B GGUF（Q8_0） | [ModelScope · Tencent-Hunyuan/Hy-MT3-1.8B-GGUF](https://www.modelscope.cn/models/Tencent-Hunyuan/Hy-MT3-1.8B-GGUF) | `models/translation/Hy-MT3-1.8B-GGUF/` |
| 独立审校 | Qwen3-8B-Heretic（Q4_K_M，约 5GB） | [Ollama · R4C3R/qwen3-8b-heretic:q4_k_m](https://ollama.com/R4C3R/qwen3-8b-heretic:q4_k_m) | `models/translation/Qwen3-8B-heretic-GGUF/Qwen3-8B-heretic-Q4_K_M.gguf` |

**自动下载（推荐）**：前 5 个模型已写入自动下载器，使用 ModelScope 国内 CDN、支持断点续传与 SHA-256 校验：

```powershell
python scripts/download_models.py
```

**审校模型手动下载**：该模型来自 Ollama 社区打包，不在自动下载器中：

```powershell
ollama pull R4C3R/qwen3-8b-heretic:q4_k_m
```

然后从 Ollama 模型存储中取出对应 blob（SHA-256 前缀 `a0bed9f371e5`，约 5.03GB），重命名为 `Qwen3-8B-heretic-Q4_K_M.gguf`，放入 `models/translation/Qwen3-8B-heretic-GGUF/` 即可。每个模型的体积、SHA-256 与目录见 [models/README.md](models/README.md) 和 [models/manifest.json](models/manifest.json)。

## 许可与合规

- 本项目采用 **MIT + No Capture License (MITNC-1.1)**，**Source-Available，不是 OSI 开源许可**；请先阅读 [LICENSE](LICENSE) 与 [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt)。
- 模型、字体、FFmpeg、CUDA 等第三方组件遵循各自许可：见 `licenses/`、`models/` 与 `app/renderer/assets/fonts/licenses/`。
- 本仓库与软件包含作者署名与加密的品牌展示资源（`app/protected/branding.enc`）。这些资源仅用于正常展示软件作者身份与支持入口，请勿尝试替换、绕过、解密或伪造，也不要提交任何密钥、解密内容或真实用户素材。
- 仓库不包含用户数据、模型权重、第三方运行时二进制、内部授权记录或所有者凭据。

## 作者与支持

- 仓颉字幕 · 本地离线日语视频字幕工具
- 交流群：715651389
- 邮箱：1540880673@qq.com

> 软件为本地 AI 辅助工具，识别、翻译与排版结果可能存在错误或偏差，发布前请人工校对并确保素材使用合法合规。
