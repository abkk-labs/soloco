# SoloCo 项目档案

本文件记录 soloco 仓库的现行事实和规矩，给来上岗的 AI 员工和维护者看。每条后面的括号写的是出处文件，事实以出处为准；出处改了，这里跟着改。

## 仓库

- GitHub 公开仓库 `abkk-labs/soloco`，主分支 `main`。
- 全程中文：文档、注释、提交说明、和 kk 的对话都用中文。

## 提交身份

- 规矩：本仓库只用**仓库级**设置的 GitHub noreply 匿名邮箱提交（形如 `<数字ID>+<用户名>@users.noreply.github.com`，在 GitHub 设置 → Emails 里查）。新克隆后第一件事：

  ```bash
  git config user.email "<noreply 邮箱>"
  ```

  再用 `git config user.email` 确认输出的是 noreply 邮箱，然后才提交。
- 原因：仓库公开，提交里的邮箱任何人都能看到。全局邮箱可能是公司或个人真实邮箱，不能用于本仓库。

## 目录结构

| 路径 | 内容 |
| --- | --- |
| `soloco-*/` | 12 位员工，分两个板块（B33–B35）：开发板块 lead、pm、designer、architect、engineer、qa、ops（lead 两个板块共用）；运营板块 user（用户运营）、content（内容运营）、campaign（活动运营）、data（数据运营）、review（审核）。每位一个 `SKILL.md`（手册）和 `参考/`（模板、规范、踩坑清单） |
| `scripts/link-skills.sh`、`scripts/link-skills.ps1` | 把员工（目前 12 位，脚本按仓库里的 `soloco-*/` 目录自动发现）链接到 AI 工具的技能目录（`.ps1` 是 Windows 版，未实测） |
| `.claude-plugin/` | Claude Code 插件清单（B30）：`marketplace.json` 和 `plugin.json`，本仓库既是插件目录也是插件本身（`source: "./"`），`skills` 列出全部 12 个 `./soloco-*`（`test_plugin.py` 核对它和磁盘目录、岗位名单一一对应，加岗位要三处一起改）；名字都是 `soloco`，作者只写组织名；从 0.2.0 起写 `version`（B36），用户只认这个字符串更新。装上后技能名带前缀 `soloco:soloco-<岗位>`；插件装的员工在缓存里，升级整份替换，所以本机专用的踩坑清单统一放 `~/.soloco/本地踩坑清单/<技能名>.md`（B60）；和链接方式同时装会出现两份。`claude plugin validate .` 应通过（允许“没写 version”“CLAUDE.md 不作为上下文”两类警告） |
| `安装说明.md` | 写给 AI 照着执行的安装步骤（README“最快上手”那句话指向它）；命令和参数以 `scripts/link-skills.sh`、`scripts/link-skills.ps1`、`board/build.py`、`board/serve.py`、`board/自启动/` 下的安装和卸载脚本（`.sh`、`.ps1`）为准，这些脚本的参数改了要同步改它；“Windows 分支”是 Windows 的完整步骤；开头“先选装法”分 Claude Code 插件和链接两条路（B30）；最后的“手动安装”“进度看板”“只用看板，不装员工”三节写给自己动手的人（B25 从 README 下沉过来，README 对应小节只留一句和链接） |
| `board/` | 进度看板：`build.py`、`serve.py`、`自启动/`、`测试/`、`示例/` |
| `assets/` | README 首屏用的字标（`soloco-wordmark-light.svg` 浅色主题、`soloco-wordmark-dark.svg` 深色主题）和看板截图 `board-screenshot.png`（示例数据）；来源是 B24 官网设计。看板界面改了要重截：把 `board/build.py` 和 `board/示例/` 复制到临时目录，写一个只列示例目录的 `config.json`，运行 `python3 -B build.py --config config.json --now "2026-12-08 10:00"`，再用无头 Chrome 打开临时目录里生成的 `看板.html`，加 `--force-device-scale-factor=2 --window-size=1200,790 --screenshot=…` 截图（2400×1580，截“按环节”视图，浅色，不开详情；B50 起） |

`scripts/link-skills.sh`（出处：脚本头部注释）：

```bash
scripts/link-skills.sh                                 # 默认把全部员工链接到 ~/.claude/skills/
scripts/link-skills.sh ~/.codex/skills                 # 链接到别的工具的技能目录
scripts/link-skills.sh --only lead,qa                  # 只链接列出的员工（岗位短名，逗号分隔）
scripts/link-skills.sh --only lead,qa ~/.codex/skills  # 两者组合
```

对每个选中的 `soloco-*/` 建符号链接；目标已存在且不是链接时跳过并提示，不覆盖。`--only` 里有写错的岗位名时报错、列出可用名字、退出码 1，一个都不链接。

Windows 版 `scripts/link-skills.ps1`（出处：脚本头部注释；B23，Windows 未实测）：参数、提示文字、退出码（错名 1、参数不对 2）、跳过规则和 `.sh` 一致，`-Only` 也认 `--only`、`--only=`；默认目标 `$HOME\.claude\skills`；建的是目录联接（junction），不需要管理员和开发者模式；替换旧链接只删联接本身（`[IO.Directory]::Delete`），不用 `Remove-Item`。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/link-skills.ps1 -Only lead,qa $HOME\.codex\skills
```

- 规矩：`.ps1` 文件一律 UTF-8 带 BOM，只用 Windows PowerShell 5.1 有的语法（`test_windows.py` 有静态检查）。原因：5.1 读不带 BOM 的文件按本地代码页解析，中文会乱；Windows 自带的是 5.1，不是 7。

## 发版和反馈（B36）

- **发版必须改版本号。** `.claude-plugin/plugin.json` 的 `version` 和根目录 `更新记录.md` 最上面一节同时改（`test_plugin.py` 会查两者一致）。原因：插件写了 `version` 后只认它，不改版本号，推了提交用户也收不到更新。`更新记录.md` 写给不懂技术的人看，每版两三条“你会感觉到的变化”，来自反馈的标上 issue 号。
- 第三方插件目录默认不自动更新；项目负责人上岗检查时只读 GitHub 上公开的 `plugin.json` 和 `更新记录.md` 比对版本，有新版本先问用户（`soloco-lead/参考/上岗检查报告.md`）。
- 用户反馈走 `soloco-lead/参考/反馈模板.md`：先去敏感信息给用户看，用户同意后给预填链接（`.github/ISSUE_TEMPLATE/踩坑反馈.md`，整条链接 ≤ 3500 字符，超了只预填标题），用户自己点提交；没有 GitHub 账号就把文字交给推荐他的人。AI 不替用户提交。
- issue 模板头里写的标签（`踩坑反馈`、`卡住了`、`规矩讨论` 等）要在 GitHub 仓库里先建好，否则打不上。

## 进度看板

### build.py：生成静态页面（出处：`board/build.py` 的 `parse_args` 和文件头注释）

```bash
python3 board/build.py          # 生成 board/看板.html
python3 board/build.py --open   # 生成后用浏览器打开
```

测试专用参数：

- `--config <路径>`：指定配置文件。配置里的相对路径按配置文件所在目录解析。
- `--now "YYYY-MM-DD HH:MM"`：固定“现在”，让“卡住”判断可重复。

输出固定写到 `board/看板.html`（`OUTPUT_PATH`）。要用别的配置生成页面时（比如重截 README 截图），把 `build.py` 复制到临时目录再跑，免得覆盖本机看板读的文件。`--open` 按平台打开（`open_in_browser`）：macOS 用 `open`，Windows 用 `os.startfile`（没有 .html 文件关联等出错时提示手动打开），其他系统用 `xdg-open`，没有就用 `webbrowser`。

跨平台细节（出处：`build.py` 的 `is_junction`、`file_href`、`utf8_stdio`，B23）：配置和状态卡按 `utf-8-sig` 读，带 BOM 也行；Windows 上不进目录联接（和 macOS 上不跟随目录符号链接一致）；静态页卡片链接在 Windows 上是 `file:///C:/…`；Windows 上输出改成 UTF-8，免得打印中文报错。

### serve.py：本地小服务（出处：`board/serve.py` 文件头注释、`HOST`、`DEFAULT_PORT`、`POLL_MS`）

```bash
python3 board/serve.py                 # http://127.0.0.1:8787/
python3 board/serve.py --port 9000     # 换端口
python3 board/serve.py --open          # 启动后打开浏览器
python3 board/serve.py --config <路径>  # 同 build.py
```

- 默认端口 8787，只监听 `127.0.0.1`。Ctrl+C 退出。
- 接口：
  - `GET /`：看板页面。每次请求都重读配置和全部状态卡，改配置不用重启。
  - `GET /?card=<编码后的状态卡路径>`：看板页面，加载后自动打开这张卡的详情面板。服务模式下卡片和“格式有误”行的链接都指向这里：普通点击在当前页开面板，地址栏不变；Cmd / Ctrl / Shift / Alt / 中键点击在新标签页打开看板并直接弹出面板。关面板时用 `history.replaceState` 去掉参数，刷新不会再弹出。原文页 `/card` 已在 B17 去掉，请求返回 404。
  - `GET /fingerprint`：状态卡指纹（纯文本）。页面在前台时每 30 秒问一次，变了才取 `/data` 局部更新，不整页重载（B50）。
  - `GET /data`：看板数据（JSON，和静态页嵌入的是同一份模型，不含卡片正文）。只读，Host 检查同其他接口（B50）。
  - `GET /detail?path=…`：点卡片打开的详情面板要的数据（JSON：字段、卡住原因、格式错误、正文、同目录文件的名字和修改时间，不含文件内容）。只放行配置里项目目录下、文件名为 `状态.md` 的文件，路径先规范化再判断，其余一律 404。
- 安全：Host 头不是 `127.0.0.1:<端口>` 或 `localhost:<端口>` 的请求一律 403（防 DNS 重绑定）。原因：服务能读本机项目目录，不能让别的网页借浏览器读到。
- Windows 上 `/detail` 先做纯字符串检查（`windows_raw_ok`）再碰文件系统：只放行盘符绝对路径，以及字面上在配置的 UNC 项目目录里的 UNC 路径；`\\?\`、`\\.\`、`\??\`、无盘符的 `\foo`、其他 UNC 一律 404。原因：对 UNC 路径做 `realpath` 会去连那台主机，可能把 Windows 登录凭据的哈希发出去。

### 深浅主题（出处：`board/build.py` 的 `THEME_LIGHT`、`THEME_DARK`、`THEME_CSS`，B26）

默认浅色，不看系统设置（B27）；手动切换（宽屏在左栏底部，窄屏在顶部，B50），选择存在浏览器 `localStorage` 的 `soloco-board-theme`（只存 `light` / `dark`）。主题由 `<head>` 里的脚本在画页面前定好，服务模式每 30 秒自动重载不闪。页面颜色一律写 `var(--名字)`，新加颜色两套都要给值（`test_every_var_defined`、`test_no_hardcoded_colors_left` 会查）。

### 页面布局（出处：`board/build.py` 的 `board_model`、`parse_timeline`、`detail_data` 和页面脚本，B50）

Python 只算数据（卡住、等你决定、格式有误的判断都在 Python），转成 JSON 嵌进页面，页面脚本用 `textContent` 画出来（不用 `innerHTML`）；静态页和服务模式同一套脚本，页面要开 JavaScript。

- **≥ 1200 两栏加浮层详情**：左栏 248（视图：总览 / 按环节 / 已完成；项目竖排，带等你决定、卡住、未完成数，可展开看进行中的任务；底部格式有误入口和深浅切换），中间（总览是四个数字加等你决定、卡住两张清单；按环节和选中项目时是按岗位分列的卡片墙，列宽 184（含空列，卡片底行放不下时更新时间换到第二行，不截断），空列写“没有任务”，两个板块都有卡时分组，按当前范围算），点卡片打开的详情是浮在中间内容上的卡片（距右、上、下 10px，圆角 16，宽 1200–1359 为 360、其余 400），不加遮罩，中间不变窄，打开时把选中卡滚到浮层左边（卡片墙末尾补一段和浮层等宽的空白；关闭时平滑滚回打开前的横向位置再去掉空白，打开期间用户真的滚过墙就留在用户位置、不超过最右处，程序自己的滚动不算；B54、B56）。900–1199 左栏收成首字、详情浮层加遮罩；< 900 单栏、详情全屏，项目横排一行、‹ › 翻页、按钮限宽 160、截断名字悬停或键盘聚焦出提示（B48、B49）。
- **选择项目**（B63）：左栏“项目 N”行尾的“选择”和列表末尾的“已隐藏 N 个”进“选择项目”视图（显示在中间，进来先关详情），每个项目一个开关，“全部显示”一键恢复；隐藏的项目不计入总览、左栏计数、按环节、已完成、格式有误（认不出项目的格式有误一直显示）；隐藏的项目里有等你决定时，只在“已隐藏 N 个”入口加小圆点和提示，卡住不提示；选择按项目名存在浏览器 `localStorage` 的 `soloco-board-hidden`（读不了或内容坏了当成都不隐藏），静态页和服务模式各记各的，新项目默认显示，只是页面脚本的事，Python 数据模型和接口不变。
- **已完成**：左栏“已完成”是全局视图；选中项目时标题下“已完成 N”可点，列出这个项目的已完成任务（范围：最近 10 条 / 7 天 / 今天）。
- **接力时间线**：详情里按 `soloco-lead/参考/状态卡模板.md` 的“进展记录”写法解析，交接（`- MM-DD HH:MM 岗位A → 岗位B：内容`）显示成弱化单行，发言（`- MM-DD HH:MM 岗位：内容`）显示成小卡片；旧写法和认不出的行照常显示，不报错。最新在上、按天分组，认不出时间的行统一在最底“未注明时间”；不带年份的日期按今年拼完整日期，晚于明天才退一年。
- **局部刷新**：按 `data-k` 原地更新，卡片换列是同一个节点滑过去（280ms），新记录淡入，滚动、展开、选中、已完成范围保留；系统开了减少动态效果时没有动画。
- 鼠标点击不出焦点环，只有键盘（`:focus-visible`）才出；Esc 关详情页面不跳。
- 静态页把每张卡的正文和本机完整路径嵌进 `看板.html`（这个文件不进仓库）。

### 配置分工（出处：`board/build.py` 的 `CONFIG_PATH`、`CONFIG_LOCAL_PATH` 和文件头注释，`.gitignore`）

- 先读 `board/config.local.json`（本机真实项目，不进仓库）；没有它才读 `board/config.json`（仓库里的公开示例，只列 `board/示例/`）。
- 规矩：真实项目路径只写进 `config.local.json`，`config.json` 永远只放示例。原因：真实路径带本机用户名和项目名，进了公开仓库就收不回来。
- 格式：`{"stale_days": 3, "projects": [{"name": "…", "path": "…"}]}`。`path` 支持 `~`，相对路径按配置文件所在目录解析（出处：`build.py` 的 `resolve`）。

### 卡住规则（出处：`board/build.py` 的 `stuck_reasons`）

等你决定（`wait_info`、`has_ask`，B59）：未完成的卡，状态是“等你决定”或“等你决定”字段有实际内容（空、“无”“暂无”“没有”“N/A”“-”这类不算）都算，总览、左栏、卡片、详情用同一份结果；状态是“等你决定”但没写内容时显示固定提示；又等你决定又卡住的只算等你决定，标“也卡住”。

未完成的任务，满足任一条就算卡住：

- 返工次数 ≥ 2；
- **超过** `stale_days` 天没更新（默认 3）。天数按整天向下取整，正好 3 天不算，满 4 个整天才算。

岗位按板块定义在 `build.py` 的 `SECTOR_ROLES` 一处（`STAGES`、`ROLE_INITIAL` 由它派生，服务模式面板的头像首字也由它注入）：项目负责人共用，开发 6 位、运营 5 位，共 12 个，“当前环节”写其中之一（旧名“总负责人”兼容）。卡片墙只显示有卡的板块；两个板块都有卡时分“开发”“运营”两组，两组最前面各有一列项目负责人，但每张负责人卡只挂一处：按进展记录里最近的非负责人岗位（交接优先看交给谁）定板块，没有就看同项目其他卡是否只属一个板块，再不行归开发；某组没有负责人卡时这列为空列；详情“板块”显示推断结果（`lead_sector`，B53；B34 起分组，B50 起按当前选的范围算）。

状态卡字段和取值见 `soloco-lead/参考/状态卡模板.md`，写错的卡会列进“格式有误”；两种常见偏差照常读、不报错（`front_matter_span`，B62）：字段区缺开头那行 `---`（要有收尾 `---`，字段行连续）、`更新时间` 只写日期（按当天 00:00 算）；当前环节写错或没写时，报错后面附改法（只写岗位名，等拍板写“等你决定”，卡住原因写进展记录，B58）。状态为“已完成”的卡不检查“当前环节”（非空即可，B29）。

## 开机自启（出处：`board/自启动/安装.sh`、`卸载.sh`）

用当前用户的 LaunchAgent `com.soloco.board`（不是 LaunchDaemon，不用 sudo）在登录时启动 `serve.py --port <端口>`（默认 8787），崩溃后自动拉起（节流 30 秒）。

```bash
bash board/自启动/安装.sh                              # 安装（可重复运行，会先卸掉旧的）
PYTHON=/绝对路径/python3 bash board/自启动/安装.sh       # 指定解释器（默认 PATH 里的 python3）
SOLOCO_PORT=9000 bash board/自启动/安装.sh             # 指定端口（1024–65535 的整数，默认 8787；不合法时报错退出，已装的服务不动；不读通用的 PORT）
DRY_RUN=1 SOLOCO_PORT=9000 bash board/自启动/安装.sh   # 演练：只把要生成的 plist 打印出来，不写文件、不动已装的服务（只认 DRY_RUN=1）
bash board/自启动/卸载.sh                              # 卸载（可重复运行，日志保留）
```

常用命令：

```bash
launchctl print gui/$(id -u)/com.soloco.board | grep -E 'state|pid|runs|last exit'   # 查状态
launchctl kickstart -k gui/$(id -u)/com.soloco.board                                 # 重启
tail -f ~/Library/Logs/soloco-board.log                                              # 看日志
```

- 端口被占用时，日志里会每 30 秒出现“端口 8787 用不了：… Address already in use”，用 `SOLOCO_PORT=…` 重装换端口。标签固定为 `com.soloco.board`，换端口重装会先卸掉旧的，不会留两个服务。
- plist 由安装脚本在本机生成到 `~/Library/LaunchAgents/com.soloco.board.plist`，仓库里不放。原因：plist 里必须写本机绝对路径。
- 日志 `~/Library/Logs/soloco-board.log`，**不轮转**。

### Windows 版（出处：`board/自启动/安装.ps1`、`卸载.ps1`、`win_task.py`；B23，Windows 未实测）

当前用户的“任务计划程序”任务 `SoloCoBoard`（根目录 `\`，登录触发，`InteractiveToken` + `LeastPrivilege`，不需要管理员）。动作是 `pythonw.exe board\自启动\win_task.py run --port <端口> --log <日志>`：不弹窗口，在本进程里跑 `serve.main`，退出后记一行、30 秒后重起（对齐 `KeepAlive` + `ThrottleInterval 30`）；任务另设失败重启（每 1 分钟，最多 999 次）和不限运行时长（默认 72 小时会被杀）。任务 XML 由 `win_task.py xml` 生成，只含 ASCII。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File board/自启动/安装.ps1                 # 安装（可重复运行，先停掉并删掉旧任务）
powershell -NoProfile -ExecutionPolicy Bypass -File board/自启动/安装.ps1 -Port 9000      # 端口规则同 SOLOCO_PORT；也认环境变量 SOLOCO_PORT
powershell -NoProfile -ExecutionPolicy Bypass -File board/自启动/安装.ps1 -Python C:\…\python.exe   # 指定 Python（默认依次试 py -3、python、python3，要 3.8+）
powershell -NoProfile -ExecutionPolicy Bypass -File board/自启动/安装.ps1 -DryRun         # 演练：只打印任务，不改系统（也认 DRY_RUN=1）
powershell -NoProfile -ExecutionPolicy Bypass -File board/自启动/卸载.ps1                 # 卸载（可重复运行，日志保留）
```

日志 `%LOCALAPPDATA%\SoloCo\soloco-board.log`，**不轮转**。

## 测试（出处：`board/测试/`）

```bash
python3 -B -m unittest discover -s board/测试
```

- 269 个测试（`test_build.py` 144 个、`test_hidden.py` 21 个——选择项目视图和隐藏后的数字，页面脚本交给 node 跑、`test_serve.py` 48 个、`test_install.py` 9 个、`test_windows.py` 38 个、`test_plugin.py` 9 个——检查两份插件清单能解析、链接脚本头部和安装说明里写的岗位数等于磁盘上的员工数、`skills` 和磁盘上有 `SKILL.md` 的员工目录、岗位名单一一对应，`plugin.json` 有 `version` 且等于 `更新记录.md` 最上面的版本号；`test_windows.py` 用 `ntpath` 和 mock 模拟 Windows 的路径判断、打开浏览器、任务 XML 和后台循环，并静态检查 `.ps1`，不能代替 Windows 实测；页面脚本的测试用 `board/测试/假页面.py`（最小假 DOM）交给 node 跑，本机没有 node 时跳过；`test_install.py` 用临时 HOME 和假 launchctl，不碰本机服务，没有 plutil 时跳过），状态卡都写在临时目录，不写 `board/看板.html`。`-B` 是为了不在仓库里留 `__pycache__`。
- 测试数据由 `board/测试/生成测试数据.py` 生成到 `board/测试/数据/{normal,empty,done,crowded,mixed,layered,many}/`（`mixed` 同时有开发和运营卡，B34；`layered` 带新写法进展记录、`many` 有 20 个以上项目，B50），不要手改，改了生成脚本就重新生成。

## 不进仓库的文件（出处：`.gitignore` 注释）

| 文件 | 原因 |
| --- | --- |
| `board/看板.html` | 脚本生成的页面 |
| `board/config.local.json` | 本机真实看板配置，含本机项目路径；仓库里只放示例 `config.json` |
| `__pycache__/`、`*.pyc` | Python 缓存 |
| `soloco-*/参考/本地踩坑清单.md` | 各员工本机专用踩坑清单的旧位置（链接方式），有就读；B60 起统一记到 `~/.soloco/本地踩坑清单/<技能名>.md`，在仓库和插件目录之外，升级不丢 |
| `.DS_Store` | macOS 系统文件 |
| `docs/reports/` | 开发过程记录（状态卡、任务包、开发说明、测试报告），只留在维护者本机；公开仓库只放产品本身 |
| `board/` 下 B01–B04 的 `任务包-B0*.md`、`开发说明-B0*.md`、`设计任务书.md`、`设计确认.md` | 同上，过程文档只留在本机 |
| `board/设计稿/` | 看板设计稿，含上传给设计工具的旧看板、截图和导出压缩包，可能带真实数据和本机路径 |
| `board/测试/截图对比/` | 对照设计稿的截图对比脚本、基线数字和截图（约 15MB），依赖设计稿 |

## 公开仓库规矩

- **不写本机绝对路径、真实业务数据、公司内部产品代号、公司邮箱、密钥。** 原因：仓库公开，推上去就会被缓存和抓取，删提交也收不回来。路径用 `<仓库>`、`~` 这类写法代替。
- **提交前用 `git grep` 自查**，至少查本机绝对路径（用户主目录、临时目录开头的路径）、公司邮箱域名和已知的内部代号。完整词表不进仓库，向 kk 要。原因：人眼看不全，扫一遍几秒钟。
- **示例和测试只用中性虚构名**：Meadow / Birch / Summit / Driftwood / Marble。原因：真实代号会暴露公司产品线；这几个是普通英文词，不和知名产品或公司重名，首字母又能保留测试里“首字相同改用前两个字”的用例。
- **推送前先问 kk。** 原因：推送到公开仓库是对外发布，撤不回来。

## 已知遗留

- 读卡时文件刚好被删，文案是系统英文原文“读取失败：No such file or directory”，没有中文化。（出处：`board/build.py` 的 `read_card_safe`）
- 自启日志 `~/Library/Logs/soloco-board.log` 不轮转；端口被长期占用时每 30 秒写两行，会一直增长。
- “真正重新登录后自动启动”没有实测，只验证过 `launchctl bootstrap` 加载时 `RunAtLoad` 生效。
- Windows 版（`link-skills.ps1`、`自启动/*.ps1`、`win_task.py`、看板的 Windows 分支）没有在 Windows 上实测，本机没有 Windows 和 PowerShell。实测要点写在 `board/测试/test_windows.py` 文件头。
- 本机 Homebrew Python 的 `pyexpat` 和系统 `libexpat` 不匹配，导入 `plistlib` 等 XML 模块会报 `Symbol not found`，所以安装脚本手写 plist XML。修法：`brew reinstall python@3.15` 或升级。（出处：`board/自启动/安装.sh`）
