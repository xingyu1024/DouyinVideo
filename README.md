# DouyinVideo

抖音作品下载工具。终端交互 + 命令行双入口，配置全部保存在 SQLite。

## 运行

```bash
# 交互菜单
python main.py

# 命令行
python main.py home --url "https://v.douyin.com/xxxxx/"
python main.py like  --url "长按复制此条消息… https://v.douyin.com/xxxxx/"
python main.py collection --url "https://www.douyin.com/collection/xxx"
python main.py favorite
python main.py batch --threads 8

# 配置
python main.py show                 # 查看全部设置
python main.py set thread_count 8   # 设置并发线程数
```

也可以直接 `python app/main.py ...`（根目录 main.py 只是薄启动器）。

链接支持直接粘贴整段分享文案，程序会自动提取网址。**命令行里不加引号也可以**——
shell 会把文案按空格拆成多个参数，程序会把 `--url` 之后的内容拼回一整段再识别：

```bash
python main.py home --url 长按复制此条消息，打开抖音搜索，查看TA的更多作品。 https://v.douyin.com/xxxxx/
```

## 图形界面

界面是 **Electron 外壳 + Vue3 前端 + Python 内核**：外壳启动时会自己拉起
`app/server.py`（REST + SSE，随机端口 + token 鉴权），关窗口时一起收掉，
不需要先单独开服务。

依赖用 **yarn** 管理（仓库里只保留 `yarn.lock`，不再有 `package-lock.json`）：

```bash
cd ui
yarn install         # 仅第一次；Electron 二进制下载慢时先设
                     # ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/
yarn start           # 自动 build 后打开窗口
```

改了前端源码后：

```bash
cd ui && yarn build        # 只重新打包，秒级
yarn start                 # 再开窗口
```

内核会自动找 `.venv/Scripts/python.exe`；想指定别的解释器就设 `DY_PYTHON`。
前端热更新（不打包、走 vite 5173）用两个终端：`yarn dev:vite` + `yarn start:dev`。

**启动不了先看这里**：某些以 Electron 为外壳的 IDE / 终端会注入 `ELECTRON_RUN_AS_NODE=1`，
electron 会退化成纯 Node 执行，界面起不来。程序会直接告诉你这个原因；清掉即可：

```powershell
$Env:ELECTRON_RUN_AS_NODE = ""   # PowerShell
```

```bash
unset ELECTRON_RUN_AS_NODE        # bash / Git Bash
```

界面共四页：

| 页面 | 用途 |
|---|---|
| 主页 | 粘贴链接即识别类型（作品 / 主页 / 合集 / 短链），或直接点「我的喜欢」「我的收藏」 |
| 主页清单 | 编号 / 昵称 / 链接 / 作品数 / 已下载数 / 操作，带筛选与分页；链接左键在内嵌浏览器打开、右键复制 |
| 下载记录 | 任务历史与作品明细，可从某次任务跳到该次的明细 |
| 设置 | 全部设置项、文件名模板、外观（深色 / 浅色）、日志与诊断 |

内嵌浏览器**不常驻**：只在点主页链接或登录验证需要时展开，折叠时缩成 1×1 像素
（不能用 `hide()`——隐藏会被 Chromium 当不可见而节流定时器，抖音滚动加载会卡住）。

## 五个功能

| 序号 | 功能 | 输入 | 保存目录 |
|---|---|---|---|
| 1 | 主页作品 | 用户主页链接 | `video/主页/作者` |
| 2 | 喜欢作品 | 用户主页链接（自动跳喜欢页） | `video/喜欢/作者` |
| 3 | 作品合集 | 合集链接 | `video/合集/作者/合集名` |
| 4 | 我的收藏 | 无（登录后自动） | `video/收藏/作者` |
| 5 | 批量下载 | 数据库里的清单 | 各自目录 |

采集过程中浏览器窗口不能最小化；首次运行需要扫码登录，cookie 会存进数据库。

## 配置

所有设置保存在 `config/config.db`（已加入 .gitignore，含明文 cookie），
不再有 `config.ini` / `config/config.json`。两种改法：

- 交互菜单第 6 项，输入 `键=值`，例如 `thread_count=8`
- 命令行：`python main.py set <键> <值>` 或 `python tools/config_cli.py ...`

主要设置项：

| 分组 | 设置项 |
|---|---|
| 下载内容 | `user_avatar_download` `video_cover_download` `video_music_download` `video_desc_download` `image_music_download` `image_desc_download` |
| 采集策略 | `quick_download` `frontpage_only` `force_best_quality` `skip_existing` `scroll_wait` |
| 并发与网络 | `thread_count`(1~32) `request_timeout` `retry_count` `chunk_size_kb` `min_file_size_kb` |
| 路径与浏览器 | `save_dir` `init_url` `headless` |
| 日志 | `log_level`(DEBUG/INFO/WARN/ERROR) `log_dir` `log_keep_days`(0=不清理) |

下载清单也在数据库里：

```bash
python tools/config_cli.py list-add home https://v.douyin.com/xxxxx/ --remark 作者名
python tools/config_cli.py list
python tools/config_cli.py export backup.json
```

## 日志

每次运行都会写两份日志，都在 `video/Log/`（可用 `log_dir` 改目录）：

| 文件 | 用途 |
|---|---|
| `20260923_191310_home.log` | **本次运行**的完整日志，文件名带时间戳与任务类型 |
| `2026-09-23.log` | 当天汇总（所有运行追加在一起，含错误报告） |

日志开头是「运行信息头」：命令行、工作目录、Python/系统版本、配置库路径、
线程数、Cookie 条数、清单条数、浏览器路径、**全部设置项**——排查问题时最先要看的就是这些。

级别用 `log_level` 控制，默认 INFO。改成 DEBUG 会额外记录每个下载的 URL、
保存路径、响应状态码与 content-type、字节级进度（每 2 秒一条）。

```bash
python main.py logs              # 最近一次运行的末尾 200 行
python main.py logs show 500     # 末尾 500 行
python main.py logs errors       # 只看 WARN / ERROR
python main.py logs find 403     # 在所有日志里搜关键词
python main.py logs list         # 列出所有日志文件
python main.py logs last         # 只打印最近一次运行的日志路径
python main.py logs today        # 今天的汇总日志
python main.py logs clean 7      # 删除 7 天前的运行日志
python main.py logs open         # 用默认编辑器打开
```

失败时的诊断信息：下载失败会记 `HTTP 状态码 + 响应类型 + 域名`；
如果本该是视频却返回 `text/html`，会额外警告「多半是 cookie 失效或触发风控」。

## 目录结构

```
app/          入口与依赖装配（main.py / container.py / server.py 内核 API）
core/         核心层，不依赖任何具体 UI / 浏览器 / 网络库
  domain.py     领域实体
  ports.py      端口（抽象接口）
  services/     用例编排
  downloader.py 多线程下载池
  storage.py    SQLite 配置库
adapters/     适配器：终端界面 / Playwright 浏览器 / requests 下载 / 文件日志
ui/           Electron 外壳 + Vue3 界面（Naive UI + Tailwind v4）
  electron/     外壳：拉起内核、原生浏览器视图、窗口控制
  src/theme/    设计令牌（唯一色值来源）与 Naive UI 主题覆盖
  src/stores/   按领域拆的状态（session / task / data / ui）
  src/views/    四个页面
legacy/       旧实现 demo.py，仅作对照，不再作为入口
tools/        命令行工具与测试
docs/         文档：架构 / 数据层 / 界面 / 运行与排查 / 决策记录 / notes 踩坑笔记
  history/      已归档的旧方案与旧进度流水（事实以现役文档为准）
```

详见 `docs/架构.md`；界面约定在 `docs/界面.md`，全部文档的入口是 `docs/README.md`。

## 测试

```bash
python tools/test_storage.py      # 配置库（77 项）
python tools/test_url_parser.py   # 链接识别（35 项）
python tools/test_naming.py       # 文件名模板（52 项）
python tools/test_downloader.py   # 多线程下载（38 项，起本地 HTTP 服务）
python tools/test_service.py      # 五个功能的编排（38 项，假浏览器）
python tools/test_record.py       # 数据层去重与任务历史（40 项）
python tools/test_author.py       # 主页档案与改名（92 项）
python tools/test_server.py       # 内核 REST 接口（159 项）
python tools/test_cli.py          # 命令行参数拼装（11 项）
python tools/test_logging.py      # 日志系统（29 项）
python tools/test_protocol_guard.py  # 架构边界：core 不许依赖 adapters（13 项）
python tools/test_ui_style.py     # 界面样式守卫：禁色值字面量 / 对比度（19 项）
python tools/test_ui_e2e.py       # 界面端到端：真起 Electron（77 项）
```

共 680 项。

改界面后按这个顺序走：

```bash
cd ui && yarn build
python tools/ui_probe.py          # 逐页截图到 docs/images/ui-*.png，顺带报控制台错误
python tools/test_ui_style.py
python tools/test_ui_e2e.py
```

## 下载失败排查

抖音 CDN 靠 Referer 防盗链，缺了就是 `HTTP 403`。改过请求头或抖音改风控后，
先跑诊断工具——它复用真实采集路径取直链，再对多组请求头与并发模型做对照：

```bash
python tools/diagnose_download.py --url "https://v.douyin.com/xxxxx/"
```

结论记录在 `docs/运行与排查.md` §5（事故全程见 `docs/notes/踩坑笔记.md` N1）。
**改下载器前先读那一节。**

## 环境

```powershell
$Env:PLAYWRIGHT_BROWSERS_PATH = "$PWD\browsers"
```
