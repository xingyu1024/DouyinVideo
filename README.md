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

界面共四页：**主页 / 主页清单 / 下载记录 / 设置**（深色·浅色双主题）。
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

22 个套件（本机全量实测 **1955** 项 / 134.3s，另有 **4** 项按数据不在场跳过：内核 14 套
**1174** 项，要 `node` 的 8 套 **781** 项，其中两个真起 Electron 的占 16 / 210 项）。
CI 跑的是另一条口径：`--skip-electron` 的 **20 套 / 1727** 项 / 98.9s（那两个真起
Electron 的不进 CI；这个数是 runner 自己报的，本机跑同一条命令会多 2 项，差在哪见
`docs/运行与排查.md` §9）。全部离线可跑（下载 / 服务端测试起本地 HTTP，
e2e 真起 Electron）。一条命令跑全部：

```bash
.venv/Scripts/python.exe tools/run_tests.py            # 全跑，按套件汇总，红绿看退出码
.venv/Scripts/python.exe tools/run_tests.py storage    # 只跑文件名含关键词的套件
.venv/Scripts/python.exe tools/run_tests.py --skip-node      # 跳过 8 个要 node 的套件（剩 14）
.venv/Scripts/python.exe tools/run_tests.py --skip-electron  # 只跳过 2 个起 Electron 的（剩 20）
.venv/Scripts/python.exe tools/run_tests.py --jobs 4         # 并行跑（默认串行）
```

**解释器必须是 `.venv/Scripts/python.exe`，不能用裸 `python`**：系统 python 没装
playwright / requests，14 个内核套件会在 import 阶段一起退出。聚合器起跑前会探一次
依赖，缺了就先把"你用的是哪个解释器"打在最前面 —— 否则那 13 行只会显示
「未识别到结果行（按失败处理）」，看着像套件坏了。

`run_tests.py` 只认各套件收尾那行「结果：通过 N，失败 M」——认不出就按失败处理，
不会静默显示成全绿（子进程按 UTF-8 输出，收尾行才解析得到）。那行末尾的「跳过 K」
由 `testkit.skip()` 提供，出现时才显示：**跳过不等于通过**，数据不在场的那几项要
单独看得见，否则"通过 210"里混着 2 项没验，读的人以为全覆盖了。每行还会带上该套件
耗时，收尾汇总给出最慢的三个与总耗时，想知道"从哪儿省时间"不必自己掐表。

推上 GitHub 后，`.github/workflows/tests.yml` 的 Windows job 会一次装齐 Node、uv 与
Python 依赖：普通 push / PR 先跑 `--skip-electron` 的 20 套回归（**CI 基线 = 20 套 /
1727 项**，与上面本机全量是两条口径）；推一个与 `pyproject.toml` 版本一致的 `v<版本>`
tag（例 `v1.0.0`）或手动触发时，测试通过后继续跑 PyInstaller + electron-builder。
出包第一步就生成 `build-info.json`（commit / 分支 / 工作树干净与否 / 构建时间 / 谁打的），
一份随包走、一份放在 `dist/app`；tag 构建完再由一个不装依赖的发布 job 把
`DouyinVideo-Setup-<版本>.exe`、对应 `.blockmap`、`DouyinVideo-<版本>-portable.zip`、
`latest.yml` 与这份 `build-info.json` 传进对应的 GitHub Release；手动触发只出包传
artifact，不动 Release。

发布 job 是**靠 artifact 中转**的（它按 `DouyinVideo-windows-<run_number>` 去
`download-artifact`），所以上传那步不能省，而**存储额度顶穿就等于"没发版"**：`v1.0.13`
那次出包成功、上传报 `Artifact storage quota has been hit.`、`release` 整个跳过。原因是
攒了 11 个 artifact × ~309 MB ≈ 3.3 GB（`gh api` 报的合计 3,565,286,506 字节），而私有库额度是
500 MB。收口是两段：`retention-days: 1` 只当兜底，正常路径由发布 job 在**发布成功之后**
自己 `DELETE` 掉那个中转产物。**撞上额度只能等**——它按 6–12 小时重算，而删除只改清单
不改计费（实测删净 11 个、`total_count` 归 0 后紧接着重跑，不到 6 分钟又死在同一步）。细节见
`docs/运行与排查.md` §10。

签名：`forceCodeSigning` 仍是 false（没证书时改它 = 本机与 CI 出包全红，原因写在
`ui/electron-builder.yml`）。真正的闸在 `packaging/build_release.ps1` 最后一步：
给了签名输入（`WIN_CSC_LINK` / `CSC_LINK`，或 `-RequireSignature` /
`DY_REQUIRE_SIGNATURE=1`）而安装器、外壳 exe、冻结内核三处 Authenticode 不是 Valid
就中止出包；没给就照常出包，但把"未签名"打在日志与警告里。证书挂到仓库 secrets 上
就自动接上，workflow 不用再改。

`test_protocol_guard.py` 与 `test_ui_e2e.py` 要真起 Electron 与图形环境，不进 CI，
按下面「改界面后四步验证」在本机跑。

`test_ui_e2e.py` 有一批用例读**数据根里那份 `config.db`** 的真实数据（行内采集按钮、修改弹窗、
最近下载、记录路径能不能还原），空库时它们跳过而不是失败，库里有主播和下载记录时会多出一批。
**2026-10-09 起这套种子由套件自己种**（`tools/suites/ui_e2e/seed.py`：3 位主播 / 90 条视频记录 /
1 条任务历史，且只在 `DY_DATA_ROOT` 设了、解析出的库真落在里面时动手，否则一个字节不碰库）。
下面这一列数字取 **2026-10-17 那一次沙箱全量**（`DY_DATA_ROOT` 指一个**新建的**空目录，
由套件自种，跑法见 `docs/运行与排查.md` §9；与上面那行是同一份收据。沙箱目录**复用**会让
几项"数据不在场就跳过"变成实跑，数就对不上，别拿旧目录量）：
合计 **22 套 / 1955 项**（另有 4 项跳过），干净检出或空库上会明显少于这个数：

```bash
.venv/Scripts/python.exe tools/test_storage.py         #  81   配置库（干净检出上空库那节计入跳过）+ 非法类型当场拒、拒绝后原值不被污染
.venv/Scripts/python.exe tools/test_url_parser.py      #  40   链接识别（含 Markdown 链接目标）
.venv/Scripts/python.exe tools/test_naming.py          #  52   文件名模板（非法模板要抛错，且拒了就不能把坏值写进去）
.venv/Scripts/python.exe tools/test_downloader.py      #  57   多线程下载（起本地 HTTP 服务，含在途 stats 推本次差值）
.venv/Scripts/python.exe tools/test_service.py         # 163   采集模式编排（假浏览器，含主页批量 / 只加入清单 / 短链入口 / 单条走详情接口 / 断连自救 / 阈值 0 / 合集翻页推进）
.venv/Scripts/python.exe tools/test_record.py          # 102   数据层去重（含只认主媒体）、任务历史与发布时间、类型白名单单源、排序四档与按主播筛选
.venv/Scripts/python.exe tools/test_author.py          #  99   主页档案与改名
.venv/Scripts/python.exe tools/test_server.py          # 368   内核 REST 接口（含静态/媒体/日志/打开目录的路径护栏 + 鉴权与跨源：空 token 拒、常量时间比、?token= 只两条、CORS 只回环回、令牌从 stdin 读的那四条读法 + 边界与资源上限：请求体 413、条数上界、socket 超时、64 个在途名额、拒答那记 503 每次都真送到（不被 RST 吞掉）、放行名单缓存、事件流断开分类、接管端口与导航白名单、对端中途走了只记一句 + 进度节流 + 记录筛选排序 + 收尾排空窗口 + 事件流首条真是历史补发、id 只增）
.venv/Scripts/python.exe tools/test_cli.py             #  11   命令行参数拼装
.venv/Scripts/python.exe tools/test_logging.py         #  37   日志系统与日志清理（含命令行里的 token 打码、卸载之后再写一次看落没落盘）
.venv/Scripts/python.exe tools/test_paths.py           #  15   路径锚点：APP_ROOT / DATA_ROOT 各形态
.venv/Scripts/python.exe tools/test_save_root.py       #  29   保存根锚定：产物进数据根而不是 CWD，落库仍是相对串（对着真实库核对那节计入跳过）
.venv/Scripts/python.exe tools/test_data_root.py       #  44   外壳数据根判定：PORTABLE 标记决定四种走法（要 node）
.venv/Scripts/python.exe tools/test_kernel_launch.py   #  58   内核启动计划：源码态/打包态分叉怎么拼 argv + 接管断连那两层接线 + CDP 开关只许一处 + 外壳那半边（令牌走 stdin、IPC 认来源、单实例、退出等收尾）（要 node）
.venv/Scripts/python.exe tools/test_browser.py         #  86   浏览器适配器：三级回退选哪个 + 冻结态缺接管目标怎么报错 + 初始化失败回滚（按 attach 次数判"重试真走了初始化"）+ 响应缓冲只留 JSON + 接管目标按 URL 逐字认页面 + 惰性建连上锁
.venv/Scripts/python.exe tools/test_packaging.py       #  93   出包契约：builder 配置/脚本顺序/asar 与 resources 的目录名对得上 + 版本单源 + 溯源那条链（生成时机、两处拷贝、`build-info.json` 的名字与内核读的那层）+ 签名闸门的位置与三条入口 + node 一律解 Volta 转发器（要 node）
.venv/Scripts/python.exe tools/test_protocol_guard.py  #  16   外部协议拦截：douyin:// 之类不弹 Microsoft Store（要 Electron）
.venv/Scripts/python.exe tools/test_updater.py         # 285   自动更新：形态分档 + 版本比较 + 有无更新源 + 报错分类 + 下载进度与取消 + 界面接线（要 node）
.venv/Scripts/python.exe tools/test_ui_style.py        #  56   样式守卫：禁色值字面量 / 对比度 / 分层光效落点与常驻动画预算（要 node）
.venv/Scripts/python.exe tools/test_stores.py          #  34   前端 store：任务队列、SSE 重连与源码守卫（槽位身份 / 日志末行 / cookie 指纹时机）（纯读源码，不要 node）
.venv/Scripts/python.exe tools/test_preview.py         #  19   预览类型单源：图集代表行走弹窗，丢失文件不发预览；弹窗高度预算只许写一处、媒体按 `calc()` 封顶（要 node）
.venv/Scripts/python.exe tools/test_ui_e2e.py          # 210   界面端到端（真起 Electron；自带沙箱种子，读真实数据的那批空库时跳过）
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
