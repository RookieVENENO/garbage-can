$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$guiExe = Join-Path $root 'app\GarbageCanGUI.exe'
$cliExe = Join-Path $root 'app\GarbageCan.exe'

Write-Host '=================================================='
Write-Host '  Garbage Can - 新电脑 / 重装系统一键启动与恢复'
Write-Host '=================================================='
Write-Host "数据根目录: $root"
Write-Host ''

if (Test-Path $guiExe) {
    Write-Host '[1/2] 检测到独立无黑框应用 app\GarbageCanGUI.exe' -ForegroundColor Green
    Write-Host '[2/2] 正在启动 Garbage Can 桌面窗口...'
    Write-Host '提示：打开后请在「工作站接入」页勾选需要接入的工作站与桌面快捷方式，一键恢复。'
    Start-Process -FilePath $guiExe
} elseif (Test-Path $cliExe) {
    Write-Host '[1/2] 检测到独立应用 app\GarbageCan.exe' -ForegroundColor Green
    Start-Process -FilePath $cliExe
} else {
    Write-Host '[提示] 未找到 app\GarbageCanGUI.exe，请先完成打包构建。' -ForegroundColor Yellow
    Read-Host '按回车键退出'
    exit 1
}