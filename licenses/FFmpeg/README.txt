# FFmpeg / FFprobe 构建来源与修改说明

## 随软件分发的二进制
| 文件 | 版本 | SHA-256 |
|---|---|---|
| rruntime/bin/ffmpeg.exe | FFmpeg 6.1.1-essentials_build-www.gyan.dev (Windows x64, static) | 04E1307997530F9CF2FE35CBA2CA7E8875CA91DA02F89D6C7243DF819C94AD00 |
| rruntime/bin/ffprobe.exe | FFmpeg 6.1.1-essentials_build-www.gyan.dev (Windows x64, static) | 3A7E2DC003DC2CD1472827E4C7C4F056AE1AE0AE7C5BBC580C99B49827351BA4 |

- 上游项目：FFmpeg — https://ffmpeg.org/ （源码：https://github.com/FFmpeg/FFmpeg ，对应版本标签 
6.1.1；官方发布源码：https://ffmpeg.org/releases/ffmpeg-6.1.1.tar.xz ）
- Windows 构建分发：Gyan Doshi / gyan.dev — https://www.gyan.dev/ffmpeg/builds/ （GitHub 构建仓库/发布镜像：https://github.com/GyanD/codexffmpeg ）
- 完整 \ffmpeg -version 输出（含全部启用库与构建配置）见同目录 build-configuration.txt、buildconf.txt。
- 本软件**未修改**这两个二进制文件：未打补丁、未重编、未删除版权信息，只按上游发布文件原样复制并通过命令行调用（ffprobe 读取媒体信息、ffmpeg 提取音频/生成预览）。本软件自身代码不是 FFmpeg 的衍生作品，但该可执行文件本身以 GPLv3 许可分发。

## 许可
- 该构建启用 --enable-gpl --enable-version3（以及 libx264、libx265、libaom、libvpx、libmp3lame、libopus、libvorbis 等众多外部库），整体按 **GNU General Public License version 3 (GPLv3)** 分发。
- 许可正文：licenses/FFmpeg/COPYING.GPLv3.txt 与 licenses/SPDX/GPL-3.0.txt（GNU GPLv3, 2007-06-29）。随附的 LGPL 正文见 COPYING.LGPLv2.1.txt、COPYING.LGPLv3.txt。
- FFmpeg 版权归 FFmpeg developers 及其贡献者所有；外部库版权归各自作者所有。版权声明与项目信息见 https://ffmpeg.org/ 与构建输出中的 copyright 行；完整第三方库列表见 build-configuration.txt。

## 对应源码 / 构建脚本 / 修改说明
- 本包随附：构建配置与完整特征清单（build-configuration.txt、buildconf.txt）、二进制精确 SHA-256、修改说明（本节）、上游源码获取途径（本节）、fetch-corresponding-source.ps1 及 GPLv3 书面源码提供声明（SOURCE-OFFER.txt）。
- 对应 FFmpeg 源码可从上游 
6.1.1 标签 / 官方源码包获取；Gyan.dev 二进制及其构建使用了大量外部库（libx264、libx265、libaom、libvpx 等，完整名单以构建配置为准），各外部库源码来自其各自上游项目。Gyan.dev 的构建环境是本地化的（未随二进制发布完整逐构建脚本；见其 GitHub issue #211 说明）。如需作者提供对应源码/构建材料，请按 SOURCE-OFFER.txt 联系作者。
- 严格合规提示（保留给发布者）：如面向公众或商业分发，建议在发布前实际归档/提供与所分发二进制对应的 FFmpeg 源码、外部依赖源码及构建脚本，或改用能提供完整对应构建材料的 LGPL 构建；仅保留 URL/书面声明并不自动完成所有 GPLv3 义务。
