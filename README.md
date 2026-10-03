# DouyinVideo

抖音作品下载器 —— **Python 内核 + Electron/Vue 桌面外壳**，另有终端交互与命令行两种入口。
所有设置与下载记录都保存在一个 SQLite 库里，无外部服务依赖。

## 能做什么

五类采集任务，GUI 与 CLI 共用同一内核：

| 功能 | 输入 | 落盘目录 |
|---|---|---|
| 主页作品 | 用户主页链接 | `video/主页/作者` |
| 喜欢作品 | 用户主页链接（自动跳喜欢页） | `video/喜欢/作者` |
| 作品合集 | 合集链接 | `video/合集/作者/合集名` |
| 我的收藏 | 无（登录后自动） | `video/收藏/作者` |
| 批量下载 | 库里的下载清单 | 各自目录 |

链接支持直接粘贴整段分享文案，程序会自动提取网址。**首次运行需扫码登录**，cookie 存进库。

> GUI 主页只保留「粘贴链接即识别」一个入口；「我的喜欢 / 我的收藏」的免链接按钮已撤下
> （见 [docs/决策记录.md](docs/决策记录.md) D29），但 `like` / `favorite` 两个 CLI 命令仍然可用。

## 快速开始

### 图形界面（Electron + Vue3）

```bash
cd ui
yarn install      # 仅第一次；Electron 二进制下载慢时先设
                  # ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/
yarn start        # 自动 vite build 后打开窗口，外壳自己拉起内核（不用先单开服务）
```

界面共四页：**主页 / 主页清单 / 下载记录 / 设置**（深色·浅色双主题）。
只改前端时：`yarn build` 后重新 `yarn start`。热更新开发：两个终端 `yarn dev:vite` + `yarn start:dev`。

### 命令行

```bash
python main.py                                   # 交互菜单（界面起不来时的回归基准）
python main.py home --url "https://v.douyin.com/xxxxx/"
python main.py like  --url "长按复制此条消息… https://v.douyin.com/xxxxx/"
python main.py collection --url "https://www.douyin.com/collection/xxx"
python main.py favorite                          # 我的收藏，无需链接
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

> 当前从源码运行，**未配置安装包工具链**（没有 electron-builder 之类），交付即拉仓库 + `yarn start`。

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
23 项设置分 5 组、6 项文件名模板、9 张表——这些细节只在 docs 里维护一份，别在 README 抄：

- 设置项、计数与去重口径、改名流程 → [docs/数据层.md](docs/数据层.md)
- 库结构现照（**自动生成**，改库后跑 `python tools/export_db_doc.py`）→ [docs/数据库.md](docs/数据库.md)
- 备份配置库用 `db.backup_to()`，**不要 `cp`**——WAL 模式下直接复制拿到的是旧快照

## 文档

完整文档入口在 **[docs/README.md](docs/README.md)**：架构 / 数据层 / 数据库 / 界面 /
运行与排查 / 决策记录 / 踩坑笔记。想知道项目现在是怎么回事，看那一页；本页只是门面。

## 测试

21 个套件、共 **1000+ 项**（本机全量实测 1080；少数套件随本地库里的数据增减），
全部离线可跑（下载 / 服务端测试起本地 HTTP，e2e 真起 Electron）。
一条命令跑全部：

```bash
python tools/run_tests.py            # 全跑，按套件汇总，红绿看退出码
python tools/run_tests.py storage    # 只跑文件名含关键词的套件
python tools/run_tests.py --skip-node  # 跳过依赖 node/Electron 的套件
```

`run_tests.py` 只认各套件收尾那行「结果：通过 N，失败 M」——认不出就按失败处理，
不会静默显示成全绿（子进程按 UTF-8 输出，收尾行才解析得到）。

推上 GitHub 后，`.github/workflows/tests.yml` 会在每次 push / PR 用 `--skip-node`
跑一遍内核侧套件。**这条命令在干净检出上必须能跑绿**：不依赖 `config/config.db`
（它被 gitignore，CI 上没有）与 `ui/node_modules`。依赖 Electron 的 e2e 与
`test_protocol_guard.py` 不进 CI，按下面「改界面后四步验证」在本机跑。

`test_ui_e2e.py` 有一批用例读 `config/config.db` 里的真实数据（行内采集按钮、修改弹窗、最近下载、
记录路径能不能还原），空库时它们跳过而不是失败，库里有主播和下载记录时会多出一批
（本机开发库实测 87 项，干净检出远少于这个数）：

```bash
python tools/test_storage.py         #  83   配置库（含旧配置迁移；干净检出上空库那节跳过）
python tools/test_url_parser.py      #  35   链接识别
python tools/test_naming.py          #  52   文件名模板
python tools/test_downloader.py      #  43   多线程下载（起本地 HTTP 服务）
python tools/test_service.py         #  78   采集模式编排（假浏览器，含主页批量 / 只加入清单 / 短链入口）
python tools/test_record.py          #  61   数据层去重、任务历史与发布时间、类型白名单单源
python tools/test_author.py          #  95   主页档案与改名
python tools/test_server.py          # 177   内核 REST 接口（含静态/媒体/日志/打开目录的路径护栏）
python tools/test_cli.py             #  11   命令行参数拼装
python tools/test_logging.py         #  29   日志系统
python tools/test_paths.py           #  17   路径锚点：APP_ROOT / DATA_ROOT 各形态
python tools/test_save_root.py       #  28   保存根锚定：产物进数据根而不是 CWD，落库仍是相对串（有记录时 30）
python tools/test_data_root.py       #  37   外壳数据根判定：PORTABLE 标记决定四种走法（要 node）
python tools/test_kernel_launch.py   #  32   内核启动计划：源码态/打包态分叉怎么拼 argv（要 node）
python tools/test_browser.py         #  40   浏览器适配器：三级回退选哪个 + 冻结态缺接管目标怎么报错 + 初始化失败回滚
python tools/test_packaging.py       #  45   出包契约：builder 配置/脚本顺序/asar 与 resources 的目录名对得上 + 版本单源（要 node）
python tools/test_protocol_guard.py  #  15   外部协议拦截：douyin:// 之类不弹 Microsoft Store（要 Electron）
python tools/test_updater.py         #  80   自动更新：形态分档 + 版本比较 + 有无更新源（要 node）
python tools/test_ui_style.py        #  19   样式守卫：禁色值字面量 / 对比度
python tools/test_preview.py         #  16   预览类型单源：图集代表行走弹窗，视图里不许再抄白名单/标签表（要 node）
python tools/test_ui_e2e.py          #  87   界面端到端（真起 Electron；读真实数据的那批空库时跳过）
```

**架构边界**（`core/` 不许依赖 `adapters/`、`app/` 与外部库）由 `test_downloader.py` 的
`[8] 架构边界` 守着，不是 `test_protocol_guard.py`——后者管的是外部协议拦截。

e2e 的【3】内嵌浏览器要 `config/config.db` 里还留着登录态：掉登录时内核会等扫码 60 秒再超时，
那节连着后面的界面探针一起红。本机开发库掉登录时用 `python tools/test_ui_e2e.py --skip-browser`。

改界面后按固定四步验证：

```bash
cd ui && yarn build
python tools/ui_probe.py          # 逐页截图到 docs/images/ui-*.png，顺带报控制台错误
python tools/test_ui_style.py
python tools/test_ui_e2e.py
```

## 下载失败排查

抖音 CDN 靠 Referer 防盗链，缺了就是 `HTTP 403`。改过请求头或抖音改风控后，先跑诊断工具——
它复用真实采集路径取直链，再对多组请求头与并发模型做对照：

```bash
python tools/diagnose_download.py --url "https://v.douyin.com/xxxxx/"
```

结论记录在 [docs/运行与排查.md](docs/运行与排查.md) §5（事故全程见
[docs/notes/踩坑笔记.md](docs/notes/踩坑笔记.md) N1）。**改下载器前先读那一节。**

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
