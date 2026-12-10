# 把 SoloCo 的员工链接到 AI 工具的技能目录（Windows 版，和 link-skills.sh 对齐；B23，未在 Windows 上实测）。
# 员工仓库是正本，技能目录里只放目录联接（junction），改正本即生效。
# 目录联接不需要管理员，也不需要打开开发者模式；兼容 Windows 自带的 Windows PowerShell 5.1。
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\link-skills.ps1                          链接全部 12 位员工到 Claude Code（%USERPROFILE%\.claude\skills）
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\link-skills.ps1 <技能目录>                链接到其他工具的技能目录
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\link-skills.ps1 -Only lead,qa            只链接列出的员工
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\link-skills.ps1 -Only lead,qa <技能目录>  两者组合
#
# -ExecutionPolicy Bypass 只对这一次运行生效，不改系统的执行策略。-Only 也可以写成 --only、--only=lead,qa。
# -Only 写岗位短名，逗号分隔（区分大小写，和 .sh 一致）。两个板块共 12 位：
#   开发板块 lead、pm、designer、architect、engineer、qa、ops（lead 两个板块共用）；运营板块 user、content、campaign、data、review。
# 写错岗位名时报错并列出可用名字，以退出码 1 结束，一个都不链接；参数写法不对时退出码 2。
# 目标已存在且不是链接（联接或符号链接）时跳过并提示，不覆盖。
# 本文件按 UTF-8 带 BOM 保存：Windows PowerShell 5.1 读不带 BOM 的文件会按本地代码页解析，中文会乱。
# 不用 param()：手工解析 $args，才能和 .sh 一样认 --only、--only=、-h，并在参数不对时以 2 退出。
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

$oldOutEnc = $null
try { $oldOutEnc = [Console]::OutputEncoding; [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { }

function Quit([int]$code) {
  if ($null -ne $oldOutEnc) { try { [Console]::OutputEncoding = $oldOutEnc } catch { } }
  exit $code
}
function Err([string]$msg) { [Console]::Error.WriteLine($msg) }

# 打印头部注释里从“用法：”开始、到第一个空注释行为止的那段。
function Get-Usage {
  $on = $false
  $out = @()
  foreach ($line in (Get-Content -LiteralPath $PSCommandPath -Encoding UTF8)) {
    if (-not $on -and $line -match '^# 用法：') { $on = $true }
    if ($on -and $line -eq '#') { break }
    if ($on) { $out += ($line -replace '^# ?', '') }
  }
  return $out
}

# -Only 的值像目录（带 / 或 \ 或 :，或以 ~ . 开头）时，多半是漏写了岗位名。
function Test-OnlyValue([string]$v) {
  if ($v -match '[/\\:]' -or $v.StartsWith('~') -or $v.StartsWith('.')) {
    Err '错误：-Only 后面要先写岗位名，再写技能目录，例如 -Only lead,qa $HOME\.codex\skills'
    Err "现在 -Only 后面跟的是“${v}”，看起来是目录，是不是漏写了岗位名？"
    Quit 2
  }
}

$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).ProviderPath

# 在 PowerShell 里直接运行时，lead,qa 会变成数组传进来，这里拼回逗号分隔的字符串。
$argList = @()
foreach ($a in $args) { $argList += ((@($a) | ForEach-Object { [string]$_ }) -join ',') }

$only = $null
$target = ''
$i = 0
while ($i -lt $argList.Count) {
  $a = $argList[$i]
  $low = $a.ToLowerInvariant()
  if ($low -eq '-only' -or $low -eq '--only') {
    if ($i + 1 -ge $argList.Count -or $argList[$i + 1] -eq '') {
      Err '错误：-Only 后面要写岗位名，例如 -Only lead,qa'
      Quit 2
    }
    Test-OnlyValue $argList[$i + 1]
    $only = $argList[$i + 1]
    $i += 2
    continue
  }
  if ($low.StartsWith('--only=') -or $low.StartsWith('-only:') -or $low.StartsWith('-only=')) {
    $only = $a.Substring($a.IndexOfAny([char[]]@('=', ':')) + 1)
    if ($only -eq '') {
      Err '错误：-Only 后面要写岗位名，例如 -Only lead,qa'
      Quit 2
    }
    Test-OnlyValue $only
    $i += 1
    continue
  }
  if ($low -eq '-h' -or $low -eq '--help' -or $low -eq '-help' -or $low -eq '-?' -or $low -eq '/?') {
    Get-Usage | ForEach-Object { Write-Output $_ }
    Quit 0
  }
  if ($a.StartsWith('-')) {
    Err "错误：不认识的参数 ${a}"
    Get-Usage | ForEach-Object { Err $_ }
    Quit 2
  }
  if ($target -ne '') {
    Err "错误：只能指定一个技能目录，多出来的是 ${a}"
    Quit 2
  }
  $target = $a
  $i += 1
}

if ($target -eq '') { $target = Join-Path $HOME '.claude\skills' }
# ~ 开头的目录换成用户目录（从 cmd 或别的程序调用时，没人替我们展开 ~）。
if ($target -eq '~' -or $target.StartsWith('~\') -or $target.StartsWith('~/')) { $target = $HOME + $target.Substring(1) }
# 相对路径按当前目录解析成绝对路径（目录不存在也可以）。
$target = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($target)

# 可用岗位：仓库里每个 soloco-* 目录去掉前缀。
$available = @(Get-ChildItem -LiteralPath $repo -Directory -Filter 'soloco-*' | Sort-Object Name | ForEach-Object { $_.Name.Substring(7) })

# 要链接的岗位：不带 -Only 时是全部；带了就先全部校验，有错就整体退出。
$selected = @()
if ($null -eq $only) {
  $selected = $available
} else {
  $bad = @()
  foreach ($r in $only.Split(',')) {
    $role = $r -replace '\s', ''
    if ($role -eq '') { continue }
    if ($available -ccontains $role) {
      if (-not ($selected -ccontains $role)) { $selected += $role }
    } else {
      $bad += $role
    }
  }
  if ($bad.Count -gt 0) {
    Err ('错误：没有这些岗位：' + ($bad -join '、'))
    Err ('可用岗位：' + ($available -join '、'))
    Err '没有链接任何员工。'
    Quit 1
  }
  if ($selected.Count -eq 0) {
    Err '错误：-Only 里没有岗位名，例如 -Only lead,qa'
    Quit 2
  }
}

New-Item -ItemType Directory -Force -Path $target | Out-Null

foreach ($role in $selected) {
  $name = "soloco-$role"
  $src = Join-Path $repo $name
  $link = Join-Path $target $name
  # GetAttributes 不跟随链接，目标已不存在的“断链”也读得到。
  $attr = $null
  try {
    $attr = [System.IO.File]::GetAttributes($link)
  } catch {
    $attr = $null  # 读不到就当不存在；真有东西挡着，下面 New-Item 会报错退出，不会删任何东西
  }
  if ($null -ne $attr) {
    $linkType = $null
    if ($attr -band [System.IO.FileAttributes]::ReparsePoint) {
      try { $linkType = (Get-Item -LiteralPath $link -Force).LinkType } catch { $linkType = $null }
    }
    # 只有确认是联接或符号链接才替换；云盘占位文件等其他重解析点、普通文件夹一律跳过。
    if ($linkType -ne 'Junction' -and $linkType -ne 'SymbolicLink') {
      Write-Output "跳过 ${name}：${link} 已存在且不是链接，请手动处理"
      continue
    }
    # 只删链接本身：Directory.Delete 不带递归，删联接不会碰到它指向的内容。
    if ($attr -band [System.IO.FileAttributes]::Directory) {
      [System.IO.Directory]::Delete($link)
    } else {
      [System.IO.File]::Delete($link)
    }
  }
  New-Item -ItemType Junction -Path $link -Target $src | Out-Null
  Write-Output "已链接 ${name} -> ${src}"
}
Quit 0
