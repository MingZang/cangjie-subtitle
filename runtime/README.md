# runtime 说明（独立便携版）

独立包已内置本地运行库，不依赖本机安装的 Python 或 `D:\Python313`：

- `python/`：完整 Python 3.13.11（标准库、DLL、全部依赖包）；主进程优先使用。
- `bin/`：ffmpeg / ffprobe 6.1.1。
- `cuda12/`：CTranslate2 使用的 cuBLAS 12 / cuDNN 9。
- `cuda13/`：llama.cpp 使用的 CUDA 13 运行库。

旧开发环境的 `runtime/venv` 不进入独立包；上述二进制均不提交到 Git 仓库。请保持整个「仓颉字幕」文件夹完整，不要只移动单个 exe。
