# runtime 说明（当前原型运行时，非最终打包产物）

- `bin/ffmpeg.exe`, `bin/ffprobe.exe`：ffmpeg 6.1.1-essentials_build (gyan.dev)
- `cuda12/`：CTranslate2 使用的 cuBLAS 12 / cuDNN 9 运行库
- `cuda13/`：llama.cpp（llama-cpp-python 0.4.7+cu130）使用的 CUDA 13 运行库
- `venv/`：Python 3.13.11 独立虚拟环境（faster-whisper 1.2.1、ctranslate2 4.6.3、llama-cpp-python 0.4.7+cu130、av、onnxruntime、jieba 等）

**注意**：`venv/pyvenv.cfg` 当前指向本机基础解释器 `D:\Python313`；正式分发前需要将运行时封装为不依赖本机路径的独立程序/嵌入式 Python，并整理各运行库许可声明。详见 `docs/技术说明.md` 第 8、9 节。

> 独立便携版：`runtime/python/` 随包内嵌完整 Python 与依赖（由原始运行时迁移而来），不再依赖任何本机 Python 路径；`runtime/venv/` 为开发目录的旧虚拟环境，不进入独立便携包。
