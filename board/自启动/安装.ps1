# 把看板服务（board/serve.py）设为登录后自动启动（Windows 版，B23，未在 Windows 上实测）：
# 当前用户的“任务计划程序”任务 SoloCoBoard，只用当前用户权限，不需要管理员。
# 任务用 pythonw.exe 运行 board/自启动/win_task.py，不弹命令行窗口；服务退出后 30 秒自动重启。
# 可重复运行：已装过会先停掉并删掉旧任务再装。
#
# 用法（在仓库根目录运行；-ExecutionPolicy Bypass 只对这一次运行生效，不改系统设置）：
#   powershell -NoProfile -ExecutionPolicy Bypass -File board\自启动\安装.ps1
#   ... -File board\自启动\安装.ps1 -Port 9000             指定端口（默认 8787，须是 1024–65535 的整数，不能以 0 开头）
#   ... -File board\自启动\安装.ps1 -Python C:\绝对路径\python.exe   指定 Python（默认依次试 py -3、python、python3）
#   ... -File board\自启动\安装.ps1 -DryRun                演练：只打印要注册的任务，不改系统、不动已装的任务
# 也认环境变量 SOLOCO_PORT、PYTHON、DRY_RUN=1（和 macOS 版 安装.sh 一致；参数优先）。不读通用的 PORT。
# 日志：%LOCALAPPDATA%\SoloCo\soloco-board.log（不轮转）。
# 本文件按 UTF-8 带 BOM 保存：Windows PowerShell 5.1 读不带 BOM 的文件会按本地代码页解析，中文会乱。
param(
  [string]$Port = '',
  [string]$Python = '',
  [switch]$DryRun
)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

$TaskName = 'SoloCoBoard'
$oldOutEnc = $null
try { $oldOutEnc = [Console]::OutputEncoding; [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { }

function Fail([string]$msg) {
  [Console]::Error.WriteLine($msg)
  if ($null -ne $oldOutEnc) { try { [Console]::OutputEncoding = $oldOutEnc } catch { } }
  exit 1
}

if ($Port -eq '') { $Port = [string]$env:SOLOCO_PORT }
if ($Port -eq '') { $Port = '8787' }
if ($Python -eq '') { $Python = [string]$env:PYTHON }
$Dry = $DryRun.IsPresent -or ($env:DRY_RUN -eq '1')

# 端口校验放在动任何东西之前：不合法就退出，已装的任务原样保留。
# 只收纯数字且不以 0 开头，避免 08 这类写法和实际端口对不上。
if (-not ($Port -cmatch '^[1-9][0-9]{0,4}\z') -or [int]$Port -lt 1024 -or [int]$Port -gt 65535) {
  Fail "端口必须是 1024–65535 的整数：${Port}"
}

$BoardDir = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).ProviderPath
$Serve = Join-Path $BoardDir 'serve.py'
$Launcher = Join-Path $PSScriptRoot 'win_task.py'
if (-not (Test-Path -LiteralPath $Serve -PathType Leaf)) { Fail "找不到 ${Serve}" }
if (-not (Test-Path -LiteralPath $Launcher -PathType Leaf)) { Fail "找不到 ${Launcher}" }

# 找 Python：问它自己的 sys.executable，顺带确认版本 ≥ 3.8（Windows 上 3.8 起 realpath 才解析链接，看板的路径检查依赖它）。
# 应用商店的“python”占位程序（没装 Python 时会打开商店）运行失败，这里会被跳过。
# 传给 python 的代码里不能有双引号：Windows PowerShell 5.1 给外部程序传参时不转义参数里的双引号。
function Get-PyExe([string]$cmd, [string[]]$pre) {
  $ErrorActionPreference = 'Continue'  # 5.1 在 Stop 下会把外部程序的 stderr 当成异常
  try {
    $out = & $cmd @pre -c 'import sys; sys.version_info >= (3, 8) or sys.exit(3); print(sys.executable)' 2>$null
    if ($LASTEXITCODE -eq 0 -and $out) {
      $exe = ([string]($out | Select-Object -Last 1)).Trim()
      if ($exe -and (Test-Path -LiteralPath $exe -PathType Leaf)) { return $exe }
    }
  } catch { }
  return $null
}

$PyExe = $null
if ($Python -ne '') {
  if (-not [System.IO.Path]::IsPathRooted($Python) -or -not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    Fail "-Python 必须是存在的 python.exe 绝对路径：$Python"
  }
  $PyExe = Get-PyExe $Python @()
  if (-not $PyExe) { Fail "这个 Python 用不了或版本低于 3.8：$Python" }
} else {
  $candidates = @(
    @{ Cmd = 'py'; Pre = @('-3') },
    @{ Cmd = 'python'; Pre = @() },
    @{ Cmd = 'python3'; Pre = @() }
  )
  foreach ($c in $candidates) {
    if (Get-Command $c.Cmd -CommandType Application -ErrorAction SilentlyContinue) {
      $PyExe = Get-PyExe $c.Cmd $c.Pre
      if ($PyExe) { break }
    }
  }
  if (-not $PyExe) { Fail '找不到 Python 3.8 或更新版本，用 -Python C:\绝对路径\python.exe 指定' }
}
$PyDir = Split-Path -Parent $PyExe
$Pythonw = Join-Path $PyDir 'pythonw.exe'
if (-not (Test-Path -LiteralPath $Pythonw -PathType Leaf)) {
  Fail "找不到 pythonw.exe（应和 python.exe 在同一个文件夹）：$Pythonw"
}

$LogDir = Join-Path $env:LOCALAPPDATA 'SoloCo'
$Log = Join-Path $LogDir 'soloco-board.log'
$User = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name

# 任务 XML 由 win_task.py 生成（只含 ASCII，PowerShell 按什么编码读都不会乱）。
$xmlLines = & $PyExe $Launcher xml --python $Pythonw --port $Port --log $Log --user $User
if ($LASTEXITCODE -ne 0 -or -not $xmlLines) { Fail '生成任务 XML 失败' }
$Xml = ($xmlLines -join "`r`n")

if ($Dry) {
  Write-Output "演练：不改系统，下面是要注册的计划任务"
  Write-Output "任务名：\${TaskName}（当前用户 ${User} 登录时启动，不需要管理员）"
  Write-Output "命令：`"$Pythonw`" `"$Launcher`" run --port $Port --log `"$Log`""
  Write-Output "日志：$Log"
  Write-Output $Xml
  if ($null -ne $oldOutEnc) { try { [Console]::OutputEncoding = $oldOutEnc } catch { } }
  exit 0
}

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
# 先删掉旧的（没装过就跳过）。任务名固定，所以换端口重装时旧端口的服务也会被停掉，不会留两个。
$old = Get-ScheduledTask -TaskName $TaskName -TaskPath '\' -ErrorAction SilentlyContinue
if ($old) {
  Stop-ScheduledTask -TaskName $TaskName -TaskPath '\' -ErrorAction SilentlyContinue
  Unregister-ScheduledTask -TaskName $TaskName -TaskPath '\' -Confirm:$false
}
try {
  Register-ScheduledTask -TaskName $TaskName -TaskPath '\' -Xml $Xml | Out-Null
} catch {
  Fail "注册计划任务失败：$($_.Exception.Message)"
}
Start-ScheduledTask -TaskName $TaskName -TaskPath '\'

Write-Output "已安装：计划任务 \${TaskName}（当前用户登录时启动）"
Write-Output "Python：$Pythonw"
Write-Output "服务：${Serve}（端口 ${Port}，只监听 127.0.0.1）"
Write-Output "日志：$Log"
Write-Output "访问：http://127.0.0.1:$Port/"
Write-Output "端口被占用时（日志里出现“端口 $Port 用不了”），加 -Port 其他端口 重新运行本脚本"
if ($null -ne $oldOutEnc) { try { [Console]::OutputEncoding = $oldOutEnc } catch { } }
