# 更新记录

## 2026-12-31 · 独立无模型版

- **修复**：旧发布版 Python 环境依赖开发机 `D:\Python313`，在其他电脑会出现“识别内核异常退出（代码 3221226505）”且日志为空。
- **独立化**：独立包将完整 Python 3.13.11、全部依赖、Electron、FFmpeg、CUDA 12/13 一起打包；主进程优先使用 `runtime/python/python.exe`，不再需要 `runtime/venv`。
- **无模型包**：独立包约 2.36GB，仅包含程序、运行库、模型清单与说明；约 25GB 模型权重改为按链接下载。
- **模型说明**：新增《模型下载与放置说明.txt》与 `下载模型.cmd`；自动下载前 5 个模型，Qwen3-8B-Heretic 审校模型可选手动放置。
- **验证**：内置 Python 与 ctranslate2、faster-whisper、llama.cpp、numpy、av、onnxruntime、jieba 导入通过；独立版主窗口启动正常；压缩包 CRC 校验通过。
- **文档**：更新 README、models/README.md、runtime/README.md 与使用说明。
- **法律文档**：用户协议、隐私政策、免责声明改为软件内弹窗阅读，不再依赖系统 `.txt` 文件关联。
- **文件夹按钮**：统一校验目录存在与可访问；定位字幕改为打开所在文件夹，失效路径自动回退，失败仅显示中文提示，不再弹 Windows 系统错误。
