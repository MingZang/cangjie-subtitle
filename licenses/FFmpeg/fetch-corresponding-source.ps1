# 仓颉字幕 · FFmpeg 对应源码下载参考脚本（Windows PowerShell 5.1+）
# 用途：帮助获取 FFmpeg 6.1.1 官方源码与许可文本；外部依赖库源码请依据 build-configuration.txt 从其各自上游获取。
param([string]$OutDir = (Join-Path $PSScriptRoot 'source'))
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$items = @(
  @{ url = 'https://ffmpeg.org/releases/ffmpeg-6.1.1.tar.xz'; name = 'ffmpeg-6.1.1.tar.xz' },
  @{ url = 'https://raw.githubusercontent.com/FFmpeg/FFmpeg/n6.1.1/COPYING.GPLv3'; name = 'COPYING.GPLv3' }
)
foreach ($it in $items) {
  $dst = Join-Path $OutDir $it.name
  if (Test-Path -LiteralPath $dst) { Write-Host ('已存在：' + $dst); continue }
  Write-Host ('下载：' + $it.url)
  try { Invoke-WebRequest -Uri $it.url -OutFile $dst -UseBasicParsing -TimeoutSec 600; Write-Host ('完成：' + $dst) }
  catch { Write-Warning ('下载失败，请稍后重试或手动从上游获取：' + $it.url + ' — ' + $_.Exception.Message) }
}
Write-Host '依赖库完整源码/构建脚本清单请见 licenses\FFmpeg\build-configuration.txt 与 README.md；如需作者提供，请见 SOURCE-OFFER.txt。'