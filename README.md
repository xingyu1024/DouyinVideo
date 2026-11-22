# DouyinVideo

抖音作品下载器 —— **Python 内核 + Electron/Vue 桌面外壳**，另有终端交互与命令行两种入口。
所有设置与下载记录都保存在一个 SQLite 库里，无外部服务依赖。

## 能做什么

三类采集任务，GUI 与 CLI 共用同一内核：

| 功能 | 输入 | 落盘目录 |
|---|---|---|
| 主页作品 | 用户主页链接 | `video/主页/作者` |
| 作品合集 | 合集链接 | `video/合集/作者/合集名` |
| 批量下载 | 库里的下载清单 | 各自目录 |

链接支持直接粘贴整段分享文案，程序会自动提取网址。**首次运行需扫码登录**，cookie 存进库。

## 快速开始

### 图形界面（Electron + Vue3）

```bash
cd ui
yarn install      # 仅第一次；Electron 二进制下载慢时先设
                  # ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/
yarn start        # 自动 vite build 后打开窗口，外壳自己拉起内核（不用先单开服务）
```

界面共五页：**主页 / 媒体库 / 主页清单 / 下载记录 / 设置**（深色·浅色双主题）。
只改前端时：`yarn build` 后重新 `yarn start`。热更新开发：两个终端 `yarn dev:vite` + `yarn start:dev`。

### 命令行

```bash
python main.py                                   # 交互菜单（界面起不来时的回归基准）
python main.py home --url "https://v.douyin.com/xxxxx/"
python main.py collection --url "https://www.douyin.com/collection/xxx"
python main.py batch --threads 8                 # 按清单批量，仅本次生效不写库
python main.py show                              # 查看全部设置
python main.py set thread_count 8                # 持久化改设置
```

`--url` 后可以不加引号——shell 会把分享文案按空格拆开，程序再拼回一整段识别。
根目录 `main.py` 只是薄启动器，等价于 `python app/main.py ...`。

## 环境要求

- **Python ≥ 3.11**（仓库 `.venv` 是 3.14），依赖 `playwright` + `rich`，用 uv 管理（`pyproject.toml` / `uv.lock`）
- **Node.js + yarn**：`ui/` 依赖只认 `yarn.lock`，不要引入 npm 锁文件
- **浏览器**：`yarn start` 用 Electron 自带的那份，什么都不用装；**只有 CLI 与诊断工具**要自己开
  浏览器，按「项目内 `browsers/` → 系统 Edge/Chrome → Playwright registry」三级回退找
  （Windows 必带 Edge，所以通常直接可用；想用第 1、3 级才需 `$Env:PLAYWRIGHT_BROWSERS_PATH = "$PWD\browsers"`）
- Git Bash / PowerShell 均可；**采集过程中浏览器窗口不能最小化**

> 源码态照 `yarn start` 跑。发版走 tag：CI 用 PyInstaller + electron-builder 出 Windows
> 安装包与 portable zip，产物发到 GitHub Release（流程见 [docs/CI与发布.md](docs/CI与发布.md)）。

**界面起不来先看这条**：某些以 Electron 为外壳的 IDE / 终端会注入 `ELECTRON_RUN_AS_NODE=1`，
会让外壳静默退化成纯 Node、窗口打不开。清掉即可：

```powershell
$Env:ELECTRON_RUN_AS_NODE = ""     # PowerShell
```
```bash
unset ELECTRON_RUN_AS_NODE          # Git Bash
```

## 配置与数据

全部设置与记录在 `config/config.db`（SQLite，WAL 模式，schema v4，**已 gitignore，含明文 cookie**）。
22 项设置分 5 组、6 项文件名模板、9 张表——这些细节只在 docs 里维护一份，别在 README 抄：

- 设置项、计数与去重口径、改名流程 → [docs/数据层.md](docs/数据层.md)
- 库结构现照（**自动生成**，改库后跑 `python tools/export_db_doc.py`）→ [docs/数据库.md](docs/数据库.md)
- 备份配置库用 `db.backup_to()`，**不要 `cp`**——WAL 模式下直接复制拿到的是旧快照

## 测试

23 个套件。完整清单、运行方式与 e2e 注意事项见 [docs/测试指南.md](docs/测试指南.md)——
**套件数与测试项数只在那一份维护**，README 不抄数字。

```bash
.venv/Scripts/python.exe tools/run_tests.py                    # 全跑（23 套，含真起 Electron 的两套）
.venv/Scripts/python.exe tools/run_tests.py --skip-electron    # CI 那条命令（21 套，排除那两套）
```

**解释器要选对**：本机 PATH 上的 `python` 是系统解释器，没装 playwright / requests，
内核套件会在 import 阶段一起退出 —— 所以本机用 `.venv/Scripts/python.exe`；CI 与干净检出
用 `uv run python`（uv 按 `pyproject.toml` 建好 `.venv` 再跑，不是裸 `python` 那条路）。
细节见测试指南的「运行」一节。

改界面后四步验证：

```bash
cd ui && yarn build
python tools/ui_probe.py
python tools/test_ui_style.py
python tools/test_ui_e2e.py
```

## CI 与发布

GitHub Actions 自动跑测试、出包、发 Release。签名闸门、artifact 中转与存储额度等细节见 [docs/CI与发布.md](docs/CI与发布.md)。

## 下载失败排查

抖音 CDN 靠 Referer 防盗链，缺了就是 `HTTP 403`。改过请求头或抖音改风控后，先跑诊断工具——
它复用真实采集路径取直链，再对多组请求头与并发模型做对照：

```bash
python tools/diagnose_download.py --url "https://v.douyin.com/xxxxx/"
```

结论记录在 [docs/运行与排查.md](docs/运行与排查.md) §5（事故全程见
[docs/notes/踩坑笔记.md](docs/notes/踩坑笔记.md) N1）。**改下载器前先读那一节。**

## 文档

完整文档入口在 **[docs/README.md](docs/README.md)**：架构 / 数据层 / 数据库 / 界面 /
设计系统 / 运行与排查 / 测试指南 / CI 与发布 / 决策记录 / 踩坑笔记。
想知道项目现在是怎么回事，看那一页；本页只是门面。

## 目录结构

```
app/        入口与依赖装配（main.py / container.py / server.py 内核 REST+SSE API）
core/       核心层：domain / ports / services / downloader / storage，不依赖任何具体 IO 库
adapters/   适配器：终端界面 / Playwright 浏览器 / requests 下载 / 文件日志
ui/         Electron 外壳 + Vue3 界面（Naive UI + Tailwind v4）
tools/      命令行工具与测试
docs/       文档（入口 docs/README.md）；history/ 是已归档的旧方案
config/     SQLite 配置库（gitignore，含明文 cookie）
video/      下载产物与日志（gitignore）
```
