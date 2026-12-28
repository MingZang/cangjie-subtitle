# 仓颉字幕 · 公开发布白名单打包脚本
# 只复制运行必需文件，不会包含用户数据、测试素材、内部规则/所有者维护文件、开发日志等。
# 用法（在项目根目录）: powershell -ExecutionPolicy Bypass -File .\scripts\make-release.ps1
param(
  [string]$Destination = '',
  [switch]$ForceNew
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if (-not $Destination) {
  $Destination = Join-Path (Split-Path -Parent $root) '仓颉字幕-发布版'
}
$Destination = [IO.Path]::GetFullPath($Destination)
if ($Destination -eq $root -or $Destination.StartsWith($root + [IO.Path]::DirectorySeparatorChar)) {
  throw "发布目标不能位于源软件目录内部：$Destination"
}
if (Test-Path -LiteralPath $Destination) {
  if (-not $ForceNew) { throw "目标已存在：$Destination`n为避免误删，请先手动确认并删除，或使用 -ForceNew（仅删除该发布目标）。" }
  Remove-Item -LiteralPath $Destination -Recurse -Force
}
New-Item -ItemType Directory -Path $Destination | Out-Null
# 自定义字体目录随软件文件夹独立运行；发布版中保持为空，不复制开发者本机导入的字体
New-Item -ItemType Directory -Force -Path (Join-Path $Destination '用户字体') | Out-Null
$dirs = @('app','core','models','runtime','法律文档','licenses')
$files = @('仓颉字幕.exe','LICENSE','使用说明.txt','THIRD_PARTY_NOTICES.txt','创建桌面快捷方式.cmd','create-desktop-shortcut.ps1')
foreach ($d in $dirs) {
  $src = Join-Path $root $d
  if (-not (Test-Path -LiteralPath $src)) { throw "缺少必需目录：$d" }
  $x = @('/E','/NFL','/NDL','/NJH','/NJS','/NP','/XD','__pycache__','.pytest_cache','.mypy_cache','.git','.cursor','.github','.data','output')
  & robocopy $src (Join-Path $Destination $d) @x | Out-Null
  if ($LASTEXITCODE -ge 8) { throw "复制目录失败：$d（robocopy exit=$LASTEXITCODE）" }
}
foreach ($f in $files) {
  $src = Join-Path $root $f
  if (Test-Path -LiteralPath $src) { Copy-Item -LiteralPath $src -Destination (Join-Path $Destination $f) -Force; continue }
  throw "缺少必需文件：$f"
}
# 清理模型/依赖中的开发日志，避免冗余信息进入发布包
Get-ChildItem -LiteralPath $Destination -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '^(download|verify)\.log$' } | Remove-Item -Force -ErrorAction SilentlyContinue
# 发布包顶层禁止项自检
$forbidden = @('.data','output','samples','docs','scripts','AGENTS.md','CLAUDE.md','GEMINI.md','.cursor','.windsurfrules','.github','README.md','安装程序')
$bad = @($forbidden | Where-Object { Test-Path -LiteralPath (Join-Path $Destination $_) })
if ($bad.Count -gt 0) { throw ('发布包仍含禁止项：' + ($bad -join ', ')) }
Write-Host ('发布版已生成：' + $Destination)
Write-Host '已包含：仓颉字幕.exe / app / core / models / runtime / 法律文档 / licenses / LICENSE / 使用说明.txt / THIRD_PARTY_NOTICES.txt / 创建桌面快捷方式.cmd / create-desktop-shortcut.ps1 / 空目录「用户字体」'
Write-Host '未包含：.data、output、samples、docs、内部规则、OWNER-LOCK、维护脚本、开发日志'
Write-Host '注意：公开发布前请先补齐 THIRD_PARTY_NOTICES.md 及 FFmpeg/模型/字体/CUDA 等第三方许可文本（详见 docs/发布前法律与合规风险检查报告.md）。'
