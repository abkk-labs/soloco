# 停掉看板自启动服务并删除计划任务 SoloCoBoard（Windows 版，B23，未在 Windows 上实测）。可重复运行。
# 用法：powershell -NoProfile -ExecutionPolicy Bypass -File board\自启动\卸载.ps1
# 日志 %LOCALAPPDATA%\SoloCo\soloco-board.log 保留。
# 本文件按 UTF-8 带 BOM 保存：Windows PowerShell 5.1 读不带 BOM 的文件会按本地代码页解析，中文会乱。
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'
$TaskName = 'SoloCoBoard'
$oldOutEnc = $null
try { $oldOutEnc = [Console]::OutputEncoding; [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { }

$task = Get-ScheduledTask -TaskName $TaskName -TaskPath '\' -ErrorAction SilentlyContinue
if ($task) {
  if ($task.State -eq 'Running') {
    Stop-ScheduledTask -TaskName $TaskName -TaskPath '\'
    Write-Output "已停止服务：\${TaskName}"
  } else {
    Write-Output "服务没在运行：\${TaskName}"
  }
  Unregister-ScheduledTask -TaskName $TaskName -TaskPath '\' -Confirm:$false
  Write-Output "已删除计划任务：\${TaskName}"
} else {
  Write-Output "服务没在运行：\${TaskName}"
  Write-Output "没有计划任务：\${TaskName}"
}
if ($null -ne $oldOutEnc) { try { [Console]::OutputEncoding = $oldOutEnc } catch { } }
