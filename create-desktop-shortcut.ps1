# 仓颉字幕 · 自动创建桌面快捷方式脚本
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$exe = Join-Path $root '仓颉字幕.exe'
if (-not (Test-Path -LiteralPath $exe)) {
  Write-Host ('找不到启动器：' + $exe)
  exit 1
}
try {
  $desktop = [Environment]::GetFolderPath('Desktop')
  $lnk = Join-Path $desktop '仓颉字幕.lnk'
  try { if (Test-Path -LiteralPath $lnk) { Remove-Item -LiteralPath $lnk -Force -ErrorAction SilentlyContinue } } catch { }
  $ws = New-Object -ComObject WScript.Shell
  $sc = $ws.CreateShortcut($lnk)
  $sc.TargetPath = $exe
  $sc.WorkingDirectory = $root
  $sc.Description = '仓颉字幕'
  $sc.Save()
  if (-not (Test-Path -LiteralPath $lnk)) { throw '快捷方式文件没有生成' }
  Write-Host ('已创建桌面快捷方式：' + $lnk)
  Write-Host '提示：软件是未签名程序，首次启动若出现 Windows SmartScreen 提示，请点击“更多信息 → 仍要运行”。'
  exit 0
} catch {
  Write-Host ('创建桌面快捷方式失败：' + $_.Exception.Message)
  Write-Host '您可以手动右键软件文件夹里的「仓颉字幕.exe」→ 发送到 → 桌面快捷方式。'
  exit 1
}
