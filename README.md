# SoloCo

一个人借助 AI 完成项目全过程的工作流：7 位 AI 员工，每位员工是一份手册（Agent Skills 格式的 `SKILL.md`），模型只是来上岗的人。员工之间靠文件交接，不靠对话记忆，所以换模型、换工具、重开对话都能接着干。

完整设计见蓝图文档：[个人全栈 AI 工作流蓝图](https://claude.ai/artifact/AtqojLH7ddb3eACLRvWS8u)。

## 员工

| 员工 | 技能名 | 负责 |
| --- | --- | --- |
| 总负责人 | `soloco-lead` | 定档位、派活、验收、找你、维护档案、更新状态卡 |
| 产品经理 | `soloco-pm` | 需求文档、线框图、设计任务书 |
| 设计师 | `soloco-designer` | 高保真原型、设计交付包、视觉验收 |
| 架构师 | `soloco-architect` | 技术方案、接口约定、任务拆分、安全设计 |
| 工程师 | `soloco-engineer` | 前后端开发、联调、自测 |
| 测试 | `soloco-qa` | 按验收标准测试、测试报告（独立上下文） |
| 运维 | `soloco-ops` | IA 平台部署、上线检查、交付说明 |

每位员工的文件夹：

```text
soloco-pm/
├── SKILL.md          开头的简介平时加载；干活时才读正文
└── 参考/              模板和踩坑清单，用到时才读
```

## 接入 AI 工具

```bash
scripts/link-skills.sh
```

默认链接到 Claude Code 的 `~/.claude/skills/`。其他工具传入它的技能目录，例如 `scripts/link-skills.sh ~/.codex/skills`。新开的对话才会读到新链接的员工。

手动调用：在对话里输入 `/soloco-pm` 这样的技能名。不手动调用时，AI 会根据员工简介自己判断。

## 进度看板

看板读取配置里列出的项目目录下的全部 `状态.md`，按环节和状态排成一页。只读，不修改状态卡，也不保存数据。只用 Python 标准库。

两种用法：

```bash
python3 board/build.py --open   # 生成静态页面 board/看板.html 并打开；重新运行即刷新
python3 board/serve.py --open   # 本地小服务 http://127.0.0.1:8787/，页面开着时自动刷新
```

小服务只监听本机，可用 `--port` 换端口。想开机就有看板（macOS）：

```bash
bash board/自启动/安装.sh   # 卸载用 board/自启动/卸载.sh
```

### 接入自己的项目

仓库里的 `board/config.json` 是公开示例，只列了 `board/示例/`。接入真实项目时，在 `board/` 下新建 `config.local.json`（已在 `.gitignore` 里，不会进仓库），看板有它就不读 `config.json`：

```json
{
  "stale_days": 3,
  "projects": [
    { "name": "官网", "path": "~/projects/官网/docs/reports" }
  ]
}
```

`path` 写项目里放任务文件夹的目录，可以用 `~` 开头的路径或绝对路径；相对路径按配置文件所在目录解析。真实路径只写进 `config.local.json`，不要写进 `config.json`。

状态卡格式见 `soloco-lead/参考/状态卡模板.md`。

## 测试

```bash
python3 -B -m unittest discover -s board/测试
```

只写临时目录，不改仓库文件。截图对比、自启的常用命令和已知问题见 [`CLAUDE.md`](CLAUDE.md)。

## 规矩

- 员工仓库是正本，各工具的技能目录里只放链接。
- 手册写“规矩 + 原因”，不写事情经过。
- 员工手册按岗位写，不写具体工具名；当前用哪个工具，记在 `soloco-lead/SKILL.md` 的员工名单里。
- 项目经验先记在项目档案里，在两三个项目里都出现过，再升级进员工手册。
