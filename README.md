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
runtime/             运行时说明（独立版内置 Python/FFmpeg/CUDA；二进制不提交）
使用说明.txt          面向最终用户的详细使用说明
```

## 独立无模型版（推荐直接使用）

独立便携包约 **2.36GB**，解压后双击 `仓颉字幕.exe` 即可；不需要安装 Python、CUDA Toolkit 或 FFmpeg。

- **已内置**：Python 3.13.11、Electron、FFmpeg、CUDA 12/13 与全部 Python 依赖。
- **修复**：旧发布版依赖开发机 `D:\Python313`，换电脑会出现“识别内核异常退出（代码 3221226505）”且日志为空；新独立版不再依赖本机路径。
- **不含模型**：模型权重（约 25GB）需按下方说明下载并放入 `models/`；包内可双击 `下载模型.cmd` 自动下载前 5 个模型。
- 本仓库只保存源码与文档；独立包、模型与第三方二进制不提交到 Git。

运行环境：Windows 10/11 x64；GPU 加速建议 NVIDIA 显卡。详见 [更新记录](CHANGELOG.md) 与 [docs/电脑使用门槛.md](docs/电脑使用门槛.md)。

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

> 独立便携版将完整 Python 放入 `runtime/python`（主进程优先使用，不依赖 `runtime/venv` 或本机 Python），并保留 `runtime/bin`、`runtime/cuda12`、`runtime/cuda13`。模型与第三方运行时许可见 `licenses/`、`models/LICENSES.txt`、`THIRD_PARTY_NOTICES.txt`。

## 体积说明

| 组件 | 约体积 | 是否进入 Git |
|---|---:|---|
| 独立无模型包 ZIP | 2.36GB | 否 |
| 运行库（Python、Electron、FFmpeg、CUDA）解压后 | 3.75GB | 否 |
| 模型权重（6 个） | 25GB | 否 |

GitHub 仓库只保留代码、文档、模型清单与下载脚本。

## 模型下载与放置

模型不随包附带。请保持文件名和目录结构，不要直接堆在 `models/` 根目录：

| 模型 | 下载来源 | 放置目录（位于 `models/` 下） |
|---|---|---|
| Whisper Large-v3 Turbo | [ModelScope](https://www.modelscope.cn/models/pengzhendong/faster-whisper-large-v3-turbo) | `asr/faster-whisper-large-v3-turbo/` |
| Whisper Large-v3 | [ModelScope](https://www.modelscope.cn/models/pengzhendong/faster-whisper-large-v3) | `asr/faster-whisper-large-v3/` |
| Kotoba Whisper v2.0 | [ModelScope](https://www.modelscope.cn/models/philpw99/kotoba-whisper-v2.0-faster) | `asr/kotoba-whisper-v2.0-faster/` |
| Hy-MT3-7B GGUF（Q4_K_M / Q8_0） | [ModelScope](https://www.modelscope.cn/models/Tencent-Hunyuan/Hy-MT3-7B-GGUF) | `translation/Hy-MT3-7B-GGUF/` |
| Hy-MT3-1.8B GGUF（Q8_0） | [ModelScope](https://www.modelscope.cn/models/Tencent-Hunyuan/Hy-MT3-1.8B-GGUF) | `translation/Hy-MT3-1.8B-GGUF/` |
| Qwen3-8B-Heretic Q4_K_M（可选审校） | [Ollama](https://ollama.com/R4C3R/qwen3-8b-heretic:q4_k_m) | `translation/Qwen3-8B-heretic-GGUF/Qwen3-8B-heretic-Q4_K_M.gguf` |

- **独立版自动下载**：双击包内 `下载模型.cmd`（下载前 5 个，支持断点续传与 SHA-256 校验）。
- **源码环境下载**：`python scripts/download_models.py`；只校验：`python scripts/download_models.py --verify`。
- **可选审校模型**：`ollama pull R4C3R/qwen3-8b-heretic:q4_k_m`，取 sha256 前缀 `a0bed9f371e5` 的 blob，重命名为 `Qwen3-8B-heretic-Q4_K_M.gguf` 放入上表目录；不下也不影响识别/翻译。
- 完整目录树、文件清单与许可见 [models/README.md](models/README.md)、[models/manifest.json](models/manifest.json)。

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
