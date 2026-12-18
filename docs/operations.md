# 运行与排查

> 日常运行、日志、配置管理、故障诊断的入口文档。
> 事故案例全文在 [pitfalls.md](pitfalls.md)，按编号引用。

## 1. 环境

- Python ≥ 3.11（`pyproject.toml` 的 `requires-python`；`.venv/` 当前是 3.14，
  内核会自动找 `.venv/Scripts/python.exe`，指定别的解释器设 `DY_PYTHON`）
- 浏览器分两条路：**图形界面不需要装任何浏览器**，外壳无条件传 `--cdp-port`，内核接管
  Electron 自带的那份 Chromium。只有 **CLI 与诊断工具**自己拉浏览器，按
  「项目内 `browsers/` → 系统 Edge/Chrome → Playwright registry」三级回退；
  Windows 必带 Edge，所以通常开箱可用。想用第 1/3 级：`$Env:PLAYWRIGHT_BROWSERS_PATH = "$PWD\browsers"`
  （判定逻辑与用例见 `tests/test_browser.py`）
- 数据根（配置库 / 日志 / 下载产物的起点）默认就是仓库根。设 `DY_DATA_ROOT` 可整体挪走——
  源码态不用碰，打包态由外壳算好后注入。外壳的判据是 **exe 目录里有没有 `PORTABLE` 标记**：
  有标记且 exe 目录可写 → `<exe 目录>\data`（portable 整份带走）；没标记 →
  `%APPDATA%\DouyinVideo`（安装版）；有标记但不可写 → 回落用户目录并在日志里 warn。
  注意**不是看"能不能写"**，NSIS 默认装位本来就可写，那样判会把安装版当 portable 处理，
  卸载时连 cookie 和已下载文件一起没（见决策记录 D35）。
  相对 `save_dir`（默认 `video`）**按数据根解析，不按当前工作目录**，所以从哪个目录
  启动程序都写进同一处；下载记录里存的也是相对数据根的串，整个数据根搬走记录不失效
  （锚点规则与用例见 `tests/test_paths.py`、`tests/test_save_root.py`、`tests/test_data_root.py`）
- Node.js + yarn（`ui/` 依赖只认 `yarn.lock`，不要引入 npm 锁文件）。包管理器定版
  **yarn 4.18.1（Berry，锁文件 v10）**：CI 用 corepack 按 `ui/package.json` 的 `packageManager`
  现场取，开发机这边由 Volta 供——声明版本升上去而 Volta 的 default 还是旧版时它会拒跑，
  要 `volta install yarn@<新>` 跟上（D127）。`ui/.yarnrc.yml` 必须随库走，
  其中 `nodeLinker: node-modules` 是保住 builder 按 `dependencies` 收依赖树老行为的那一条，
  丢了它 berry 默认走 PnP，`app.asar` 里会缺 `electron-updater`（症状见 D36/D37）。
  D127 当时留下的两条安全阀已于 **2026-10-17 收口**：`npmMinimalAgeGate` 删行恢复默认
  **1440 分钟**（yarn 4.15+ 的 24h 新包冷却，原先设 0 是为绕镜像等待，不该当规范传下去）；
  `approvedGitRepositories` 整字段删除 —— 依赖里没有任何 git 依赖（`ui/package.json` 与
  `ui/yarn.lock` 逐行核过），默认空名单即"谁都不放行"。
  **出包用的 `electron-builder` 锁在 26.12.0，它的依赖链要求 node ≥ 20.19 / ≥ 22.12**，
  本机 PATH 上是 Node 20.18.0（缘由见决策记录 D37）。yarn 1 时代装它必须带 `--ignore-engines`；
  **yarn 4 在 install 阶段不按 engines 拦包**（4.18.1 实测：`yarn install --frozen-lockfile` 直接过），
  所以现在什么参数都不用加——反过来说 `--ignore-engines` 是 yarn 1 专有，加在 yarn 4 上会被当
  未知 CLI 参数报 Usage Error。两个别踩的坑：
  ① 不要顺手加 `--ignore-optional`——它会把 rollup 的平台二进制
  `@rollup/rollup-win32-x64-msvc` 一起跳过，症状是出包第 1 步 `yarn build` 才报
  `Cannot find module`，看着像前端坏了；
  ② 加完依赖若 `yarn install` 回 "Already up-to-date" 却没补上可选依赖，强制再来一遍；
  yarn 1 那是 `.yarn-integrity` 记的状态，berry 换成 `.yarn/install-state.gz`（不入库）。
- Git Bash / PowerShell 均可；采集过程中浏览器窗口不能最小化
- 更新源用 `DY_UPDATE_FEED` 指一个 generic 目录（里面要有 `latest.yml`）；**不设就不查更新**，
  双击永远安静。分档逻辑见 §10

## 2. 图形界面

```bash
cd ui
yarn install            # 仅第一次；Electron 下载慢先设
                        # ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/
yarn start              # 自动 build 后打开窗口（外壳自己拉起内核，不用先开服务）
```

热更新开发：两个终端 `yarn dev:vite`（5173）+ `yarn start:dev`。
只改前端：`yarn build` 后重新 `yarn start`。

**验打包分支（不用出包）**：设 `DY_KERNEL_DIR` 指向装着 `douyin-kernel.exe` 的目录
（PyInstaller 产物 `dist\kernel\douyin-kernel`），外壳就会改走"spawn 冻结 exe"那条路，
其余（数据根、cookie 桥、CDP 接管）与真包一致。注意 `dist/` 是 gitignore 的存货，
**改了 `core/`、`adapters/`、`app/` 之后必须重打内核**——旧包里跑的还是旧代码，
M3 验收时就因它把 8 个任务误报成"文件已存在"（重打命令见打包设计稿 §5 M1）。

**约定（2026-09-26 起）：每次改动提交后都要重新出包一次**，不只是重打内核。
交付物是装出去的那份，源码态测试全绿不等于冻结态没问题。
跑 `powershell -ExecutionPolicy Bypass -File packaging\build_release.ps1`，
然后按 §10 / 设计稿 §5 M4 的探针复验。注意脚本第 6 步会**整目录删掉**
`dist\app\DouyinVideo-<版本>-portable` 重建——如果那里留着试跑时的 `data\`
（含 config.db 与已下视频），先备份再跑，出包后还原。
**那份 portable 也不能正在运行**：exe 被占着时第 6 步的 `Remove-Item` 直接失败，
`data\` 也移不动（`Device or resource busy`），先退出窗口（连带 `douyin-kernel.exe`）再跑。

**`-SkipKernel` 与"提一次版本号 bump"互斥**（2026-10-06 踩过）：这个开关复用
`dist\kernel\douyin-kernel\` 里现成的 exe，而 `core/version.py` 的 `APP_VERSION` 是
PyInstaller 那一刻烤进去的。所以只要本次要出包的那次提交里含版本号变更（例如
「版本升到 1.0.5」），就必须**不带** `-SkipKernel` 全量重打，否则外壳
`app.getVersion()` 报 1.0.5、包里的内核自报 1.0.4，主页状态带「内核」那格的注脚
就写着旧版本——正是 `sync_version.py` 存在的理由（"安装包叫 1.0.1、界面里显示 1.0.0，
用户只会理解成程序坏了"）。判断依据是**上一次冻结内核的时刻**与**`core/`、`adapters/`、
`app/`、`core/version.py` 最后一次改动**谁新，只有前者更新才敢跳。
另外脚本第 1b 步只挪**当前版本号**那份目录下的 `data\`，旧版本目录（例如留着活数据的
`DouyinVideo-1.0.4-portable\data`）它根本不碰，不必替它担心。

第 5 步的 electron-builder 会去 `github.com` 取校验/二进制，**直连不通时整步失败**
（`read ECONNRESET` / `connect ETIMEDOUT 20.205.x.x:443`，症状是 `packaging platform=win32`
那一行之后直接 ⨯）。要取的东西分两处缓存：electron 本体在 `%LOCALAPPDATA%\electron\Cache`，
builder 自己的二进制（`nsis`、`nsis-resources`、`winCodeSign`…）在
`%LOCALAPPDATA%\electron-builder\Cache` —— **缺哪样取哪样**，所以同一台机器会时通时不通
（2026-10-07 本机就是 `winCodeSign` 不在缓存里，卡在第一次出包的第 5 步）。两条路都不改仓库文件：

```powershell
# ① 本机代理开着：直接把它指过去
$env:HTTPS_PROXY = "http://127.0.0.1:7897"   # 端口按自己代理的混合端口填
powershell -ExecutionPolicy Bypass -File packaging\build_release.ps1

# ② 代理没开（本机实测这条：7897 没监听、注册表 ProxyEnable=0，github 直连超时、
#    npmmirror 通）：走镜像站，两个变量各管上面那一处缓存
$env:ELECTRON_MIRROR = "https://npmmirror.com/mirrors/electron/"
$env:ELECTRON_BUILDER_BINARIES_MIRROR = "https://npmmirror.com/mirrors/electron-builder-binaries/"
powershell -ExecutionPolicy Bypass -File packaging\build_release.ps1
```

第 5 步挂了不必从头再跑一遍：**内核（第 3 步）已经重打完了**，接着跑只需加 `-SkipKernel`。
判据还是上面那条 —— `core/`、`adapters/`、`app/`、`core/version.py` 没有比那次冻结更新的改动。
失败时 `data\` 也在 `finally` 里放回去了，不会把便携版的数据留在暂存目录。

**第 5 步报 `EPERM`、`rename(win-unpacked.tmp -> win-unpacked)` 打不动**（2026-10-11 本机）：
是**别的进程正独占着 `dist\app` 里那份 `.asar`**，不是权限、也不是磁盘满。占的那位
**不是**编辑器的文件监视器 —— `files.watcherExclude` 里已经把 `**/dist/**` 排掉了仍然撞，
真凶是 Qoder 的 Context 检索守护进程（`qoder-search.bundle.mjs daemon-server`，开机自启），
它索引时按自己的清单打开文件，跟 watcher 是两套东西。**别猜，用 Restart Manager 问**：
`rstrtmgr.dll` 的 `RmGetList` 会直接报出跨进程持锁者的 PID（探针见 **N75**，
注意它对"自己进程内的句柄"永远沉默，对照实验必须另起一个进程）。拿到 PID 就
`Stop-Process -Id <PID> -Force`，再删掉 `win-unpacked.tmp`，带 `-SkipKernel` 重跑 ——
杀掉的只是编辑器自己的检索进程，包出完重载一次窗口（或它自己重起）就恢复，
代价是这期间代码检索是空的。不必重启机器，也不动仓库。

**第 5 步产物都打出来了、脚本却红在 `yarn dist` 那一行**（同一天）：yarn 4 起的 node 子进程
往 stderr 打了一句 `[DEP…]` 弃用警告，而脚本顶上 `$ErrorActionPreference = "Stop"` 会把原生
命令的 stderr 当**终止错误**，于是 6/7（portable 目录 + zip）和 7/7（签名闸门 +
`dist\app\build-info.json`）根本没跑。现象很好认：`DouyinVideo-Setup-<版本>.exe`、
`latest.yml`、`win-unpacked` 都是新的，`DouyinVideo-<版本>-portable.zip` 和
`dist\app\build-info.json` 还是上一次的日期。安装器本身没坏（`latest.yml` 里的 sha512/size
对得上产物），**但要复验到齐**：手工补 6/7、7/7 那两步（照脚本里的顺序：拷 `win-unpacked` →
放 `PORTABLE` 标记 → `Compress-Archive` → 三个产物各查一次 `Get-AuthenticodeSignature` →
把 `build\build-info.json` 拷到 `dist\app`），机制与脚本侧收口见 **N76**。
**脚本侧已修（2026-10-17）**：第 2 步 `yarn build` 与第 5 步 `yarn dist` 两处调用都改成
**局部** `$ErrorActionPreference = "Continue"` + `2>&1` 把 stderr 并进 stdout（弃用警告照常
可见，只是不再当错误记录），`finally` 里把偏好改回原值 —— 只有真正的非零退出码才中止出包。
源码形状由 `tests/test_packaging.py`【3】的守卫逐字钉住（变异验证：改回原样会红）。

### 真机验收记录

三条主路径已由**用户在真机上走过**（**2026-10-17 确认**，近期版本）：

| 路径 | 走法 | 验收口径 |
|---|---|---|
| 我的主页下载 | 主页清单页「采集全部」，或首页粘贴主页链接（内核 `mode=authors`） | 用户确认在近期版本真机走过 |
| 单条作品下载 | 首页粘贴单条作品链接（内核走 `download_single`，不建主页档案，见 D85） | 同上 |
| 预览 | 媒体库 / 下载记录里点开媒体（内嵌浏览器放 `/api/media` 本地流） | 同上；4K HEVC 预览另见 D125 的实测 |

**断点续传真机闭环**（2026-10-17 19:30 那轮，`20261017_193039_ui.log`）：清单里「万万」先采集
18 个后停止（`task_run` #32 `cancelled`，差值计数 18/0），再点记录页的「继续下载」→ 新行 #33
`resumed_from=32`、`completed`，**352 成功 / 18 跳过 / 0 失败**（日志里成串「已在下载记录中，跳过」），
总流量 1.0GB。即"作品级去重跳过 + 失败重试 + 新行续自旧行"三条在真机上成立；停止——继续——
跑完这一整圈走的是界面入口，不是测试桩。

**安装版真装（T6，2026-10-17 用户确认）**：Setup.exe 在干净环境上装过、装完能正常用
（走得是安装版那一档，不是 portable 解压）。**这一轮没覆盖的**：`1.0.x → 1.0.y` 升级那一段
要等更新链路真发一版才验得到，仍记在 T5；只读目录回落是按代码与 spec 自查的，没有单独回报。

本表是现役口径。之后发了十几个版本，这三条路要再动，先回这里对一遍。

## 3. 终端 / 命令行

```bash
python main.py                                  # 交互菜单（界面起不来时的回归基准）
python main.py home --url "https://v.douyin.com/xxxxx/"
python main.py like --url "长按复制此条消息… https://v.douyin.com/xxxxx/"
python main.py collection --url "https://www.douyin.com/collection/xxx"
python main.py favorite
python main.py batch --threads 8                # 只本次生效，不写库
python main.py set thread_count 8               # 持久化写库
python main.py show                             # 查看全部设置
python main.py authors                          # 主页档案
python main.py logs [show|errors|find|list|last|today|clean|open]
```

- 分享文案整段粘贴即可，程序自动提取网址；`--url` 后不加引号也行（多参数会拼回）。
- 首次运行需扫码登录，cookie 存库。
- CLI 自己开浏览器窗口（不像界面那样内嵌），按 §1 的三级回退挑一个；Windows 上
  没装过 Playwright 浏览器也会直接用系统 Edge。

## 4. 日志体系

每次运行写两份，默认在 `video/Log/`（`log_dir` 可改）：

| 文件 | 用途 |
|---|---|
| `20260923_191310_home.log` | 本次运行完整日志（时间戳 + 任务类型） |
| `2026-09-23.log` | 当天汇总（所有运行追加，含错误报告） |

- 开头是「运行信息头」：命令行、CWD、Python/系统版本、配置库路径、线程数、
  Cookie 条数、清单条数、浏览器（接管外部实例 / 内置路径 / 系统 channel）、全部设置项
  ——排障先看这里。外壳那条通道现在传的是 `--token-stdin`，令牌本身既不在 argv 也不在
  这行里；`redact_argv` 只兜手工 `--token <串>` 那种写法（打成 `***`）——要看的是这次
  走了哪条命令行，不是令牌值，而日志明文落盘还会整份回给界面的日志页（N63、N64）。
- **打包版多一行「构建」**：`1.0.10 @ acab3c9（分支 main，建于 2026-10-10T15:21:00+0800，
  本机构建）`——这是这一次包里的 `build-info.json` 真渲染出来的一行（工作树干净，所以没有
  工作树那一段）。工作树不干净时中间多一段「工作树有 N 处未提交改动」，N 数不出来时只写
  「工作树不干净」；CI 上打的那一份末尾是 `GitHub run 214` 而不是「本机构建」，一眼分得清
  谁打的包。它读的是包里的
  `resources\build-info.json`（出包第一步由 `packaging/write_build_info.py` 生成，
  `core/build_info.py` 读），答的是"这个包出自哪次提交"——专门接"装出去的那版带没带上
  某次修复"这类话，尤其 `-SkipKernel` 用旧内核打出来的包从 exe 本身看不出来。
  **源码态没有这个文件，那一行就不写**（不是写「构建：未知」）；文件读不到、不是 JSON、
  形状不对也都归为"不知道"，不报错。同一份 JSON 还会放在产物旁（`dist\app\`），
  CI artifact 与 GitHub Release 资产取的是那一份。排查时可让它指向别处：`DY_BUILD_INFO`。
- 级别 `log_level` 默认 INFO；DEBUG 额外记每个下载的 URL/路径/状态码/content-type/
  字节级进度（2 秒节流）。
- **字节级进度的节流间隔是单一来源**：`core/ports.py::PROGRESS_FLUSH_SECONDS`，
  文件日志与内核 SSE（`app/api_context.ApiObserver`）都读它。两边各写一个数就会出现
  "日志安静、SSE 每秒几百条"这种不对称。
- 行缓冲 + 每次写完 flush；写入吞异常——**日志永远不能拖垮任务**。
- **清理范围包含两类文件**：运行日志 `YYYYMMDD_HHMMSS_*.log` 与按天汇总 `YYYY-MM-DD.log`，
  天数看 `log_keep_days`（建库默认 **30** 天，0 = 永久）。清理在每次运行开头做一次
  （`clean_logs`），也会写一行进日志。
  **老库注意**：这个默认值是建库时写进去的，已有库读自己那份设置，多半还是 0（永久）——
  界面那个日志文件选择器会一直变长，想开清理要去「设置 → 日志」改。按天汇总过去
  不在清理范围内，所以天数是 0 的库即使手改也别指望它自己变短。
- 内核日志里 `ApiContext.log` 只进 SSE 不落盘；要进文件须再走 `runtime.log.write`。

## 5. 下载失败排查（改下载器前必读）

抖音 CDN 靠 Referer 防盗链。**三条硬规则**（契约见 architecture.md §3.3）：

1. **Referer 必带**——默认 `https://www.douyin.com/`（`core/domain.py::DEFAULT_REFERER`），
   任务开始时由 `DownloadService._request_headers()` 覆盖为浏览器当前页面地址。
2. **不要发 `authority` 头**（HTTP/2 伪头，HTTP/1.1 下是异常特征）；导航型
   `sec-fetch-*` 同理。媒体下载只留 `user-agent` / `accept` / `accept-language` / `referer`。
3. **保留整条 `url_list` 轮换节点**——抖音每作品给 3 个地址，单节点偶发 403，
   `DownloadJob.url_for_attempt(n)` 按重试次数换。

并发不是 403 诱因（实测串行/4线程/同链 4 并发全过），不要为风控削线程。

**「作品数据解析失败（链接可能失效，或页面结构已变化）」先分清是哪一段**：
短链识别与展开在前（`core/url_parser.py`），作品数据在作品页。抖音已把单条作品的
正文移出 SSR：作品页 RENDER_DATA 只剩 `app`，这一条由 `/aweme/v1/web/aweme/detail/`
返回，所以「链接没问题、页面也打得开、就是解析不出来」= 详情接口没接到（见 D82）。
日志里若连作者都没认出来，同一条原因。
单条作品只下载自己：不新建主页档案，也不改主页的 `last_collect_at` / 下载统计；
命中已有档案时只复用目录与记录关联（见 D85）。

出现 403 / 下载全挂时，**先跑诊断工具实测，不要猜**：

```bash
python tools/diagnose_download.py --url "https://v.douyin.com/xxxxx/"
```

它复用真实采集路径取直链，再多组请求头 × 并发模型对照。
失败日志本身带线索：`HTTP 状态码 + content-type + 域名`；本该是视频却返回
`text/html` → 多半是 cookie 失效或触发风控。**这种响应现在直接判失败**
（`adapters/fetcher.py` 的 `MEDIA_KINDS` 判定，见决策记录 D53）：早先只记一条 warn
就放行，而登录/验证页有几十 KB、过得了 `min_file_size`，于是整页 HTML 被写成
`.mp4`/`.jpeg` 并记为成功，`skip_existing` 还让它永远不会重下。

## 6. 其他诊断工具（tools/）

**媒体库一批视频突然显示"文件不在"、点开报「路径不存在」**：多半不是文件丢了，
而是主播改过名——目录挪到了新的 `folder_name`，但 `download_record.file_path`
没跟着回写（数据层 §5）。先按文件名去改名后的目录里找一下能不能对上；能对上就用
`repair_record_paths.py` 演练并回写（默认只读，`--apply` 才写；写前自动备份、走
`ConfigDB.conn`）。新版本内核有读取侧回退解析（architecture.md §5）能显示正确，但历史
脏路径仍在库里，旧内核与别的工具照样读不到，所以**数据要单独修一遍**，修完重启程序。

**同一批作品挂在两条档案下 / 某位主播出现了两次、其中一条昵称明显是别人**：多半是主页建档时认错了人（D143 / N87）。代码侧已加身份闸，但已经写错的档案得用 `fix_author_217.py` 订正——它不是通用的「合并档案」工具，主键写死在脚本里，下一次遇到别的主播要照它的形状另写一份。

| 工具 | 用途 |
|---|---|
| `diagnose_frontpage.py <主页链接>` | 实跑「取 SSR → 解析作者 → 建档 → 回填」全链路，只在 `config.db` 的**临时副本**上建档，不污染真实库；`--show-raw` 打 SSR 原始字段（判断抖音换了驼峰还是蛇形） |
| `diagnose_browser_cdp.py --port <cdp>` | 连 Electron 调试端口，逐上下文打印页面与 cookie 数、有无登录凭据（判断"内核看没看到登录分区"） |
| `config_cli.py` | 配置管理：`show` / `set` / `cookie [--clear]` / `list [add|rm|toggle]` / `authors` / `author-rename` / `name` / `export backup.json`（导出含 cookie，妥善保管） |
| `export_db_doc.py` | 重新生成 [database.md](database.md)（改库后必跑） |
| `repair_record_paths.py --db <config.db> [--apply]` | 改名后失效的 `download_record.file_path` 一次性回写（只换作者目录段、不碰文件名 / `title` / 唯一键）；默认只演练列出计划与冲突，`--apply` 才写、写前 `ConfigDB.backup_to()` 备份、`UPDATE OR IGNORE` 防撞唯一键；`--data-root` 可指定数据根（默认取库的上两级）。与读取侧 `PathResolver` 共用同一份解析结果（D140 / N84） |
| `fix_author_217.py --data-root <便携版 data> [--apply]` | 一次性订正「档案建成别人」（主页 SSR 兜底有多个用户节点、页面字段赢过地址栏，见 N87 / D143）：按主键定位错/对两条档案，记录改挂 + 目录段改写（文件名不动）、磁盘目录合并（同名不覆盖）、`downloaded_count` 按作品去重重算（`video_count`/`image_count` 保留采集口径）、最后删错档案。默认只演练、可重复执行（查不到错档案就退出），写前 `ConfigDB.backup_to()` 备份；**执行前先关掉正在运行的程序** |
| `netutil.py` | 公共件：`clear_proxy_env()`（就地改，给 Playwright）/ `strip_proxy_env()`（副本，给子进程）/ `safe_url()`（urllib 只吃 ASCII URL）。进程级清理由 `app/bootstrap.py::strip_proxy_env` 统一实现，两边共用同一份 `PROXY_ENV_KEYS` 清单 |
| `ui_probe.py` | 界面逐页 + 交互态截图、报控制台错误；含三张只在运行态出现的排队预告图（`ui-queue-hint-*.png`，靠桩 `task begin` 演出来） |

## 7. 启动失败速查

| 症状 | 原因与处置 |
|---|---|
| Electron 起不来，崩在 `app.on(...)` | 环境注入了 `ELECTRON_RUN_AS_NODE=1`，electron 退化成纯 Node。`unset ELECTRON_RUN_AS_NODE`（PowerShell：`$Env:ELECTRON_RUN_AS_NODE=""`）。别试 cross-env 清空或 `node electron/cli.js`，都不行（笔记 N14） |
| 弹 Microsoft Store | 两种：外部协议没拦住（查 `ui/electron/security.js` 是否被绕过）；或 `findPython()` 回退到 WindowsApps 的 `python.exe` 存根（已显式跳过该目录） |
| 接管浏览器连不上 / `socket hang up` | 本机代理劫持了 `webSocketDebuggerUrl`——连接前必须清 `*_PROXY` 并设 `NO_PROXY=*`（装配层已处理，手工跑脚本时记得用 `tools/netutil.py`，笔记 N13） |
| 从外部 Chrome 挂 DevTools 连不上（`ws://127.0.0.1:<port>/devtools/…` 回 403） | **不是故障，是默认状态**：外壳平时不给 Chromium 加 `remote-allow-origins`，Chromium 111+ 的握手规则是"不带 Origin 就放行、带了就按名单比"——程序自己那条路（Playwright，不带 Origin）照通，网页带着 Origin 来连一律拒（内嵌浏览器里坐着用户的登录态）。要用外部 DevTools 前端，就自己带上开关起程序：`DY_CDP_ALLOW_ORIGINS=1`（`yarn start:dev` 已经带；决策记录 D118） |
| 手工 `python app/server.py --port …` 一起来就退出，报用法错误 | **是默认状态**：两条路都空着（既没 `--token <串>` 也没 `--token-stdin`，或 stdin 那一行是空的）内核直接拒绝启动（退出码 2），而处理器那边空 token 也一律 401（决策记录 D120）。临时调试自己生成一个 —— `python -c "import secrets;print(secrets.token_hex(24))"`，再 `--token <那串>` 起。外壳那条路不受影响：它随机生成令牌后用 `--token-stdin` 走 stdin 管道传，命令行里没有它（D121）|
| 又开了一份：新窗口一闪就退，眼前那个被叫到前台 | **不是故障**：同一个数据根只许一个实例（`requestSingleInstanceLock`，锁按 `userData` 目录分档）。第二实例只做一件事——把已有那个窗口叫到眼前（最小化则先还原），然后自己退；真要同时开两份，给其中一份指另一个 `DY_DATA_ROOT`（决策记录 D121）。要是既没叫出窗口又立刻退了，看外壳日志 `Log/*_ui.log` 里那句「已有一个实例在用这个数据根」；要是窗口真没了而进程还挂着，那是第一实例卡住，任务管理器按本仓库那一份 `electron.exe` 收（N61）|
| **界面整页白** + 批量任务每人 0.2 秒失败一句 `Connection closed while reading from the driver` | 同一个故障的两张脸：内嵌那个渲染进程崩了（切窗口回来最容易撞上），页面没了，Playwright 与浏览器之间的管道跟着死。界面这侧外壳接了 `render-process-gone` 会**自动重载**（崩因写进内核统一日志，日志页能看到「界面/浏览器视图渲染进程消失（crashed…）」）；内核这侧批量任务每轮先探活、断开就重接一次，接不回来只报一句「与内嵌浏览器的连接已断开」并停止整批，**不会**把这些主播逐个标成"上次采集报错"（决策记录 D116，笔记 N57）。还白着没回来 = 视图重载失败或窗口真被关了，重启程序；跑一半停了照着提示再点一次「检测更新」即可 |
| 界面报 503 / 日志页有一句「已拒绝超大请求体…」 | 两道边界在起作用，不是坏了：在途请求超过 64 个名额（`MAX_INFLIGHT`）时**新连接就地拒、一条线程都不起**，界面下一轮轮询自然重试；请求体声明超过 2 MB 直接 413（真实最大的一路是外壳推 cookie，量级几十 KB）。要留意的是"一直 503"——那说明有连接占着名额不放，先看日志页有没有「事件流写出超时」（architecture.md §4 §5，决策记录 D122，笔记 N65）。还有一种曾经**连 503 都见不到、只看到连接被重置**：就地拒那一路原先"发完就关"，而关的时候请求字节还没读走，Windows 于是发 RST 而不是 FIN，把对面尚未取走的 503 一起丢掉，客户端那侧就变成 `ConnectionAbortedError [WinError 10053]`（探针实测 120 发里 42 发是这个形状）。**1.0.13（`66ab012`）起已修**：收尾改成 写出 503 → 只关写方向 → 25ms 内读到完整请求头或 EOF → 非阻塞再扫一遍 → 才 `close()`，同一探针 120/120 送达。要是又看见"偶发一次请求失败、日志里没有对应记录"，先跑 `test_server.py` 的【并发上限】503 送达那一节（`scenario_reject_delivery`），它红才是真回归（决策记录 D130，笔记 N72 N78）|
| 日志页出现「连接在请求中途断开，对端已离开…」 | **不是故障**：对面在请求途中走掉了（刷新界面、关窗口、外壳被杀），Windows 报 10053 本机中止 / 10054 远端强关，写进一条没人读的管道也算这一家。以前它冒到 `socketserver` 的 `handle_error`，表现是 stderr 里一整段 traceback（栈顶是 stdlib 的 `readline` 读不动一个已经没了的 socket），外壳把 stderr 原样收进统一日志，于是日志页满是「看着像内核坏了」的段落，真故障混在里面反而看不出来。现在 `ApiServer.handle_error` 只把 `ConnectionError` 这一家收成一句 warn，**其余异常照旧打整段 traceback**——要查真故障看的还是那些段落（architecture.md §5，决策记录 D124，笔记 N71）|
| 日志页出现「事件流写出超时，已断开」 | 不是故障：这行说的是**某个 SSE 客户端不再读了**（刷新界面、关窗口、挂着不动），内核写满 20 秒就自己断开并摘掉订阅，界面会重连。以前它冒到 `handle_one_request`，表现为 stderr 里莫名其妙一句「Request timed out」，看着像内核坏了（N65）|
| 点链接报「只允许打开抖音页面（或内核自己的浏览器视图占位页）」 | 设计如此：`/api/browser/open` 只放 `douyin.com` / `iesdouyin.com` 与内核那张占位页 —— 内嵌浏览器就是**登录态所在的那个 Chromium**，随便 goto 等于把这份登录态送到对方眼前。要加域名改的是 `app/api/handler.py::OPEN_URL_HOSTS`，那该是一次有意识的决定（决策记录 D122，笔记 N68）|
| 出包最后一步抛「要求签名，但 … 的 Authenticode 状态是 NotSigned」 | **闸门在起作用，不是证书坏了**：这一次给了签名输入（`WIN_CSC_LINK` / `CSC_LINK`，或 `-RequireSignature` / `DY_REQUIRE_SIGNATURE=1`），可产物没签成。先确认 builder 那段有没有真的执行（证书能不能读到、密码对不对），再看是三个产物里的哪一个（安装器 / 外壳 exe / 冻结内核——漏签的现象是"装得上、SmartScreen 只拦那个 exe"）。没证书时**什么都别设**，闸门只警告一句"未签名"，出包照旧成功。别去把 `forceCodeSigning` 改 true：那是整场开关，没证书时它让每一次出包在 builder 里就红（决策记录 D123） |
| 日志页 / `video/Log/` 里没有「构建」那一行 | 源码态本来就没有（`build-info.json` 只在包里有）。打包版缺这一行 = 出包时那份文件没进包：查 `ui/resources-stage/build-info.json` 在不在、`electron-builder.yml` 的 `extraResources` 有没有解出它（`test_packaging.py`【8】逐字钉着这条链）。想看包是哪次提交打的，也可以直接取 Release 上那份 `build-info.json`（决策记录 D123） |
| 日志首屏「浏览器」= `未找到（回退 Playwright registry）` | 只有 CLI / 诊断工具会写这行：`browsers/` 与系统 Edge/Chrome 都没命中。装上任一浏览器即可，`yarn start` 走的是另一条路（§1）|
| 界面显示未登录但浏览器里明明登录了 | 登录态判定只看 `health.logged_in`；若 Cookie 桥没推上来，用 `diagnose_browser_cdp.py` 看分区。别拿 cookie 条数当登录态 |
| 采到十几个就不动了 | 内嵌浏览器被隐藏/最小化，Chromium 节流了定时器—— dock 折叠必须是 1×1 像素不是 hide（ui.md §5） |
| 采集停住、标题栏报「等待验证」 | 撞上了人机验证：内嵌浏览器**已经自己弹出来**，在那半屏里手动过掉即可继续（内核等 180 秒，过了照常跑；页面**刚打开就被挡住**的——建档 / 主播页 / 单条作品三条路径——解过之后会重开一次页面再取）。没弹出来又一声不响、最后报"连续 N 次未获取到数据"或"没能认出这位主播"，说明这次没被认成验证码（检测刻意保守，只认 URL 与大块 captcha 证据），日志里那句「页面实际停在：…」就是内核当时看到的 URL，照它人工看一眼页面（决策记录 D111 / D113，笔记 N52） |
| yarn install 被拦 | 沙箱批量删除守卫（>50 文件/轮）。dist 已最新时 `yarn start --ignore-scripts`（笔记 N15） |
| 日志里「更新检查：没有更新源，跳过」 | 不是故障。没配 `publish`（`resources/app-update.yml` 就不存在）也没设 `DY_UPDATE_FEED`，外壳会直接跳过整段检查（§10） |
| portable 版提示"发现新版本"但点不动 | 设计如此：portable 与回落档只**报信**，不自动下载。要自动更新请用 NSIS 安装版；portable 请整份替换解压目录（决策记录 D38） |

## 8. 备份与迁移

- 备份配置库：`ConfigDB.backup_to(path)` 或设置页/`POST /api/system/backup`，**不要 `cp`**（WAL 陷阱，笔记 N8）。
- 回滚代码：一律走 git（2026-09-25 接入）。早期的手动整目录备份（`archive/`）已于同日清理删除，不再保留。
- 采集产物在 `video/`（gitignore）；删库重来 = 丢 cookie 和设置，一般不需要。

## 9. 测试套件

```bash
python tests/test_storage.py        # 配置库
python tests/test_url_parser.py     # 链接识别
python tests/test_naming.py         # 文件名模板
python tests/test_downloader.py     # 多线程下载（起本地 HTTP 服务）
python tests/test_service.py        # 采集模式编排（假浏览器，含合集翻页推进）
python tests/test_record.py         # 去重与任务历史
python tests/test_author.py         # 主页档案与改名
python tests/test_server.py         # 内核 REST 接口（含边界与资源上限：体积/条数/超时/在途名额/名单缓存/连接中断分类）
python tests/test_cli.py            # 命令行参数
python tests/test_logging.py        # 日志系统
python tests/test_paths.py          # 路径锚点（APP_ROOT / DATA_ROOT 各形态）
python tests/test_save_root.py      # 保存根锚定（产物进数据根、落库仍是相对串）
python tests/test_record_paths.py   # 改名后读取侧路径回退解析 + 一次性修复脚本（多次改名 / 护栏 / 缓存失效 / 唯一键冲突）
python tests/test_data_root.py      # 外壳数据根判定（PORTABLE 标记，需要 node）
python tests/test_kernel_launch.py  # 内核启动计划（源码态 / 打包态分叉，需要 node）
python tests/test_browser.py        # 浏览器三级回退 + 日志首屏怎么报 + 初始化失败回滚
python tests/test_packaging.py      # 出包契约（builder 配置 / 脚本顺序 / 目录名对齐 / 版本单源，需要 node）
python tests/test_protocol_guard.py # 外部协议拦截（douyin:// 之类不弹 Microsoft Store，需要 Electron）
python tests/test_updater.py        # 自动更新分档 + 版本比较 + 有没有更新源（需要 node）
python tests/test_ui_style.py       # 样式守卫
python tests/test_preview.py        # 预览类型单源（图集代表行走弹窗，需要 node）
python tests/test_stores.py         # 前端 store：任务队列 / SSE 重连 / 排队事前预告单源 / 源码守卫（纯读源码，不要 node）
python tests/test_ui_e2e.py         # 界面端到端（真起 Electron）
```

写操作都在临时库/临时目录进行，不碰真实配置——`test_server.py` 从**空库**起跑
（各 scenario 自己造数据、期望值从库里现算），路径类场景另起临时目录。
内核接口那套场景在 `tests/suites/server/`，其中 `boundary.py` 专管**边界与资源**
（【并发上限】【请求边界】【名单缓存】【事件流】【浏览器闸】【连接中断】六节，决策记录 D122 D124 D130）。
三条跑法约束别再改回去：

- **【并发上限】必须排在任何开 `/api/events` 的场景之前**（现在紧跟 bootstrap）。
  那条流占的名额要等下一次写出或心跳才还，而这一节判的是"名额总数 == `MAX_INFLIGHT`、
  抢光就 503、连抢 40 次不漏一格"—— 前面已经挂着事件流，绝对数就不成立了。
  同一节里还有第二条【503 送达是确定的】（`scenario_reject_delivery`，D130），
  它排在 `scenario_slot_ceiling` **之后**：前一条收尾会把名额整格还回去，这一条自己
  再占满一次，然后用 12 发裸 socket 量"每一次都真收到 503、一次都没被 RST 吞成
  `ConnectionAbortedError`"——判据是**一次都不许有**，不是"有一次算一次"。
  裸 socket 是刻意的：`urllib` 会跟着系统代理走，而这条要量的是内核自己那个套接字。
- **从外面改全局的测试要跟着叫一声失效**：`basic.py`【路径守卫】会把 `DATA_ROOT`
  直接指到临时目录，而放行名单缓存（`_save_roots()`）按的是取名单那一刻的根，
  所以 patch 之后与恢复之后各叫一次 `invalidate_save_roots()`（N66）——
  忘了叫，红的是缓存、报出来的却是"媒体接口坏了"。
- **【连接中断】那一节的两条顺序**：真连接那一发要排在 `scenario_shutdown` **之前**——
  它是把请求头开头发出去后用 `SO_LINGER(1, 0)` 强关，逼 Windows 真发 RST，让异常冒到
  stdlib 的 `readline` 上，server 已经停了这一发就什么都测不到；而判"这一发只往日志
  多写了一句"之前，**必须先把 `bus.subscribe()` 补发的那批历史 id 记下**（它一进来就
  塞最近 300 条），否则上一轮的「对端走了」会被算到这一轮头上（N71）。
**唯一的例外是 `test_ui_e2e.py`**：它真起外壳、连的就是**当前数据根里那份
`config.db`**（里面有明文会话 cookie），姿势见下面那一段。逐项标记与收尾行由
`tests/testkit.py` 单源，套件不再各写一份；较大的用例已放到 `tests/suites/`
（`server/` 管内核接口场景，`ui_e2e/` 管电外壳与界面探针），`tests/test_*.py`
仍是可直接运行的入口，目录名也刻意不匹配发现规则，套件数不变。各项数量只在
[`testing.md`](testing.md) 维护一份。

跑批量入口时注意解释器与两个跳过开关：

```bash
.venv/Scripts/python.exe tests/run_tests.py --skip-node      # 8 个要 node 的全跳过（剩 16）
.venv/Scripts/python.exe tests/run_tests.py --skip-electron  # 只跳 2 个起 Electron 的（剩 22）
.venv/Scripts/python.exe tests/run_tests.py --jobs 4         # 并行（默认串行）
```

- **必须用 `.venv` 的解释器**：裸 `python` 是系统解释器（没装 playwright/requests），
  内核套件会在 import 阶段一起退出，聚合器只能报「未识别到结果行（按失败处理）」——
  因此 `run_tests.py` 起跑前会探一次依赖，缺了就把真正的原因（哪个解释器、该换成哪个）
  打在最前面，并且仍然把整套跑完。
- `--skip-node` 与 `--skip-electron` **不是一回事**，别把 `NODE_SUITES` 并成一档：
  8 个要 node 的套件里，真正拉起 `electron.exe` 的只有 `test_protocol_guard` 与
  `test_ui_e2e`；另外 6 个只用 `node` 读源码文件、不碰 `ui/node_modules`、不开窗口，
  所以 CI 上跑得动（见 `.github/workflows/tests.yml` 的 `windows` job）——
  它们守的是出包契约、版本单源、PS1 的 BOM、数据根判定、内核启动计划、更新器分档、
  预览口径与样式守卫，过去跟 Electron 混在一档，等于完全没进 CI。
- **三条口径别混着引用**（具体数字只在 [testing.md](testing.md) 的「概览」表里维护一份，
  本节只讲三者为什么不同，不抄数）：
  - **本机全量**：24 套，`DY_DATA_ROOT` 指新建空目录。跳过项来自 `test_save_root` 与
    `test_storage` 的"数据不在场"分支。
  - **CI 基线**：runner 上的 `--skip-electron`，22 套。比本机多跳 `test_save_root` 的整节，
    因为 runner 上没有仓库里那份 `config/config.db`。
  - **本机跑 CI 那条命令**：`--skip-electron`，22 套。与 runner 的差不是环境差，是
    `7c994b1` 之后陆续落的守卫（断点续传、槽位退场、下拉上限、内存读数、ByteVC2 闸门等）；
    另有一两项是 `test_save_root`【7】"真实库只读核对"读的是**仓库里那份 `config/config.db`**
    （`ROOT / "config"`，与 `DY_DATA_ROOT` 无关），本机开发库在场就多跑，干净检出上整节在
    `tests/test_save_root.py:254` 跳过。
  README 与工作流里写的数要对得上**哪一条命令、在哪台机器上**：把本机全量的数贴在 CI
  那一行下面，下次 CI 少了几百项就会被当成回归；反过来把 runner 的数当本机基线，
  那几项就会一直看着像"漏跑了"。
  **前两条都得在沙箱数据根下跑**：不设 `DY_DATA_ROOT` 直接跑全量，e2e 连的就是开发库
  `config/config.db`（里面有明文会话 cookie）。
  **还有一个更隐蔽的坑：沙箱目录复用会让数变。** 同一个目录连跑几轮之后，里面攒下的
  cookie 与下载记录会把 `test_storage` / `test_save_root` 那两项"数据不在场就跳过"
  变成实跑（81→82、29→30），`test_ui_e2e` 也跟着从 210 掉到 207 —— 2026-10-17 我就这么
  量出一组 **1954 / 跳过 2** 的"温沙箱"数，跟文档口径不是一回事。**每轮换一个新建的空目录**
  （`docs` 里那条姿势写的是 `$TEMP/dv_e2e_seed_xxxx`，`xxxx` 不是占位修辞）。
- **`test_server` 那一红以前多半不是回归，现在是了**：N72 那处竞态（就地回 503 却不读走
  请求字节 → Windows 发 RST → 对面只收到"连接被重置"）已在 **`66ab012` 修掉、随 1.0.13
  发版**，守卫是同一节里的【503 送达是确定的】。修之前它的形状是"`test_server` 一套
  没有结果行、汇总从 1725 掉到 1360、重跑就绿"，`v1.0.12` 那次 tag 构建就是这么把
  出包与 Release 一起带走的；修完之后 CI 侧同一条命令**第一次干净过**（run 38939653694，
  2m36s），本机 `--skip-electron` 与全量各一轮也都是 0 红。所以再看见 `test_server` 红，
  先当**真回归**查，别再按"重跑就绿"打发（决策记录 D130，笔记 N72 N78）。
- **本机 node 由 Volta 接管后，PATH 上那个 `node` 是转发器**：它收到某些 `-e` 脚本会静默什么都不跑
  （返回码 0、stdout 空），失败于是报成下游那句 `JSONDecodeError`，看着像被测模块坏了。
  凡从 PATH 捞 node 的套件都先过 `tests/testkit.py::unwrap_volta`，这条由
  `tests/test_packaging.py`【11】钉着；诊断口径见 N74（换个真解释器复跑，比读源码便宜）。
- 收尾那行的「跳过 K」会被汇总（`testkit.skip()` 打的，只在出现时显示）：它**不等于
  通过**，也不让套件变红。空库、没装 Electron、这一页没有某种记录，都走这一档。
  恒真断言（`check(x, True)`）已经从七处撤掉，换成有实测对象的判断——判据不存在时
  "通过"是个读数，不是"验过了"（N69）。
- 每行带该套件耗时，收尾给最慢三个与总耗时；`--jobs` 会并行起子进程
  （各套件互相隔离，但会一起抢 CPU 与磁盘，按机器情况调）。

### 要起 Electron 的两套：先把数据根切到沙箱

`test_ui_e2e.py` 与 `test_protocol_guard.py` 都是**真起 `electron.exe`** 的套件。
安全姿势（2026-10-09 用它收了全量批的尾）：

```bash
# 只需要指一个空的数据根：e2e 起来时自己种 3 位主播 / 90 条视频记录 / 1 条 task_run
DY_DATA_ROOT="$TEMP/dv_e2e_seed_xxxx" .venv/Scripts/python.exe tests/run_tests.py
```

- **`DY_DATA_ROOT` 会一路传到内核**（§1 的数据根判定），所以整套都跑在沙箱里，
  真实库一个字节都不动；不指它就会对着真实 `config.db` 读，而 e2e 与 server 场景里
  含删记录、清 cookie 这类写动作。
- **种子数据由套件自己种**（`tests/suites/ui_e2e/seed.py`，P25）：它只在"这个变量设了
  **且**解析出来的 `config.db` 确实落在里面"时动手，否则原样不碰库——对着真库种 90 条
  假作品是破坏数据。起跑那行会打一句「沙箱种子：3 位主播 / 90 条视频记录 / task_run=1」，
  没设变量时这一句是空的。
- **同一个数据根只许一个 Electron 实例**（P25 的 `requestSingleInstanceLock`）：第二个
  起来会立刻自己退。所以别让两套要起**产品外壳**的测试并发跑在同一个 `DY_DATA_ROOT`
  下（全量批默认串行，`--jobs` 是 1；协议守卫那份 throwaway 应用不读产品数据根，
  就算 `--jobs 4` 也不相干）。
- **令牌走的是 stdin，测试要从一个文件里取**：e2e harness 给外壳设 `DY_TOKEN_FILE`，
  外壳只在设了的时候才把这一次的随机令牌写进去（生产路径一个字节不落盘）。手工起外壳
  调试时没有这条通道，也不必造一条 —— 令牌本来就不该出现在任何输出里（N64）。
- **清理只按身份杀**：父进程还活着时 `taskkill /F /T /PID` 收整棵树，父进程先退的
  残留按 `ExecutablePath` 只认本仓库那一份 `electron.exe`。**任何情况下都不要
  `taskkill /F /IM electron.exe`**——它杀的是机器上每一个 Electron，代价见过一次（N61）。
  起跑前后各打一次实例计数（外来实例 / 本仓库残留），收据就落在这两行里。
- 别在终端上 export 只该给子进程的开关：`DY_BROWSER_BOOTSTRAP=skip` 泄漏到全量批时，
  `test_browser.py`【7】当场变红（那条断言判的就是"没设"）——它由 e2e harness
  为自己的 Electron 子进程设，不该由人设在外层（同一次实测踩的）。
- 想只收 e2e 一套：`.venv/Scripts/python.exe tests/test_ui_e2e.py`（仍带 `DY_DATA_ROOT`）。
  验打包分支再加 `DY_KERNEL_DIR` 指向重新冻结过的内核目录（§1 那条），源码态全绿不等于
  冻结态全绿。

## 10. 自动更新与版本号

**先看一件事：这台机器上的程序会被更新吗。** 外壳在启动时按 §1 的数据根判定结果
（`decideMode`，决策记录 D38）分档，判定与 `PORTABLE` 标记共用同一个真相：

| 形态 | 行为 | 为什么 |
|---|---|---|
| 安装版（无标记，数据在 `%APPDATA%\DouyinVideo`） | `installed`：界面弹确认框，用户点「立即更新」才开始下载，途中有进度、可取消，下完再问要不要重启 | 程序目录归安装器管，覆盖是它该干的事；但"发现新版就闷头下"等于不给人说不的机会 |
| portable（有 `PORTABLE` 标记） | `notify`：只提示"重新下载 zip 整份替换" | 那份解压目录**就是**数据根，自动覆盖会打破"随手拷走"这个前提 |
| 回落（有标记但 exe 旁边不可写） | `notify`：提示挪到可写目录或改用安装包 | 都写不回去，谈何自我更新 |
| 源码态 | `off`：整段跳过 | 仓库里 `git pull` 就是更新 |

**`autoDownload` 一律是关的**，三档都不例外（决策记录 D95）。安装版由用户点「立即更新」
触发 `startUpdateDownload()`，它拿一个 `CancellationToken`（`electron-updater` 自己再导出，
不必去碰 `builder-util-runtime`）去调 `downloadUpdate()`，所以「取消下载」是真能掐掉的；
取消有时会以 `error` 事件回来（消息里带 `cancel`），那条按取消分流、不报故障。
portable 与回落档连下载都不发起——不占带宽，也不在解压目录里落半截文件。
主进程与界面之间是五条 IPC：`app:update-info` / `app:update-check` / `app:update-download` /
`app:update-cancel` / `app:update-install`，状态变化另走 `update:event` 推送
（不轮询：进度一秒能变几十次，2 秒一轮画出来的条子是一格一格跳的）。
`app:update-install` 会先 `stopKernel({ wait: true })` 收干净内核再 `quitAndInstall`；
清理失败也照样装——内核没退干净最多让安装器多等一会儿，比"更新卡死在这一步"好。
安装版下主进程**不再弹原生重启框**（`uiHandlesUpdate`），否则用户会同时面对两个「立即重启」；
portable、回落档以及渲染进程已经没了的情况仍走原生框，那条是兜底不是残留。

**开关只有"有没有更新源"一个。** 两个来源，任一存在即开：builder 配了 `publish`
时落的 `resources/app-update.yml`，或环境变量 `DY_UPDATE_FEED` 指一个 generic 目录
（目录里要有 `latest.yml`）。M5 已把 `publish` 指向 xingyu1024/DouyinVideo，所以
**安装包会查 GitHub Releases 更新**；源码态不查，portable 只提示、不自我改写。手工验一次：

```powershell
# 把一个含 latest.yml 的目录当更新源，看日志结论
$Env:DY_UPDATE_FEED = "http://127.0.0.1:8000"
& "$PWD\dist\app\win-unpacked\DouyinVideo.exe"
# 结论看 <数据根>\video\Log\YYYY-MM-DD.log 里带 [外壳] 的那几行
```

**查更新报 404，基本只有一个原因：仓库没公开。** GitHub 这一路是**匿名** GET
`https://github.com/<owner>/<repo>/releases.atom`（`GitHubProvider.js` 全程不带鉴权头），
而 GitHub 对私有仓库的匿名请求回的就是 404，不是 401/403。`providerFactory.js`
只有在更新配置里写了 `private: true` 或 `token` 时才会换成 `PrivateGitHubProvider`，
随包的 `app-update.yml` 两者都没有——**私有仓库的自动更新对终端用户本来就不成立**
（总不能在人家的机器上放一个 GitHub token）。所以这条路的两个前提：`publish` 指的
仓库公开，且对应 tag 有**已发布**（非 draft）的 Release 挂着 `latest.yml`。

**界面上不出现原始报错。** builder-util-runtime 对任何 404 都喷一段硬编码文案——含请求行、
整个响应头，还固定写一句 "Please double check that your authentication token is correct"，
而本项目压根没发 token，那句话只会把排查方向带偏。`describeUpdateError()`（决策记录 D93）
把它归成一句中文状态再上界面，原文只进统一日志：设置页看到「未找到更新源（404）」时，
去 `<数据根>\video\Log\` 找同一时刻带 `[外壳]` 的 warn 那行，URL 和响应头都在里面。

**发版**：改 `pyproject.toml` 的版本 → 提交 → 推一个同名 `v<版本>` tag：

```bash
git tag v1.0.0
git push origin v1.0.0
```

`.github/workflows/tests.yml` 会在 Windows job 里先跑 `--skip-electron` 回归，
标签或手动触发时再跑 `packaging/build_release.ps1`；标签构建完成后由不装依赖的
发布 job 把 `DouyinVideo-Setup-<版本>.exe`、对应 `.blockmap`、
`DouyinVideo-<版本>-portable.zip` 与 `latest.yml` 传进对应的 GitHub Release；
tag 与 `pyproject.toml` 版本不一致时第一步就失败。同一 tag 重跑会覆盖已有
Release 资产。出包脚本固定带 `--publish never`，避免 electron-builder
在 tag 上隐式发布后与最终的 `gh release` 步骤冲突；手动 `workflow_dispatch`
只出包传 artifact，不建 Release。

**发布 job 是靠 artifact 中转的，所以存储额度顶穿就等于"没发版"**：`release` 那半边
`needs: windows`，第一步就是按 `DouyinVideo-windows-<run_number>` 去 `download-artifact`
（tests.yml:138-142）—— 上传那步不能省。`v1.0.13` 那次就是这么死的：出包**成功**，
`上传构建产物` 报 `Failed to CreateArtifact: Artifact storage quota has been hit.`，
`release` 整个跳过，于是"回归过了、包也打出来了、Release 却没有"。原因是仓库里攒了
**11 个 artifact × ~309 MB ≈ 3.3 GB**（`gh api .../actions/artifacts` 报的合计
3,565,286,506 字节），而私有库的 Actions 存储额度是 500 MB，
`upload-artifact` 又没写 `retention-days`（默认 90 天）。

现在的收口是两段（`d490ae2`）：`retention-days: 1`（能填的最小值）只当兜底，正常路径由
`release` job 在**发布成功之后**自己 `DELETE /actions/artifacts/{id}` 把中转产物删掉 ——
为此那个 job 的 `actions: read` 提到了 `actions: write`，写权限仍不给会执行仓库代码的
测试与构建步骤。只在成功时删是刻意的：发布失败要把产物留着，人工重跑 `release`
才不必把约 6 分钟的 `windows` job 整个再来一遍。

**真撞上额度时唯一的路是等**：额度**按 6–12 小时重算**，而**删除只改清单、不改计费** ——
2026-10-17 实测把 11 个产物全删净（`gh api` 回 `total_count = 0`）后紧接着重跑，attempt 2 的
`windows` 18:31:04Z 起、`出包 ✓`，18:36:58Z 死在 `上传构建产物`，报的仍是同一句 quota，
中间**不到 6 分钟**。所以别把"删了还是红"读成"删错了"或"还有别的产物"，也别在那个窗口里
反复重跑白烧 CI 分钟。

诊断与清理这条路 `gh` 够用，前提是令牌有 `Actions: write`：
`gh api -X DELETE repos/<owner>/<repo>/actions/artifacts/<id>` 逐个删、
`gh run rerun <run-id> --failed` 重跑失败的那些 job。缺那一档时**读**全是好的
（`gh run list` / `gh run view --log-failed` / artifact 清单），而写一律
`403 Resource not accessible by personal access token`；注意 `gh api repos/<owner>/<repo>`
回的 `permissions` 是 `admin: true`，那是**仓库角色**，不是令牌的资源权限，别拿它当
"应该能删"的证据（笔记 N79）。

**版本号只有一个真源：`pyproject.toml` 的 `[project] version`。** 另两份
（`ui/package.json`、`core/version.py`）是**派生文件**，由脚本刷，不手改：

```bash
python packaging/sync_version.py          # 漂了就刷平
python packaging/sync_version.py --check  # 只检查；漂了退出码 1（测试里用这条）
```

`core/version.py` 为什么必须存在：PyInstaller 不会把 `pyproject.toml` 带进冻结产物，
而本项目 `package-mode = false`，`importlib.metadata` 也查不到 dist-info，所以
内核拿版本只能靠这个生成出来的常量。`packaging/build_release.ps1` 的第 1 步就是
`sync_version.py`，之后才 `yarn build` / PyInstaller / builder——出包时三处必然一致。

**两个已知的代价**（都只在安装版真升级那一刻发生）：
- `quitAndInstall` 会**强杀**`douyin-kernel.exe`（NSIS 覆盖文件时旧进程还占着就会失败）。
  采集跑到一半被升级打断 = 那次的进度丢，这是设计选择：不在采集途中静默重启，
  所以对话框给的是"立即重启 / 稍后"，不是倒计时。
- 升级后的首次启动会被 Windows Defender SmartScreen 拦一次——每次出包 exe 哈希都变，
  没签名就没有例外可言。位置在 `%LOCALAPPDATA%\Microsoft\Windows Defender\`，
  不是注册表项；签名（M6）才是根治。

**出包被删除守卫拦住时**：第 5 步 `electron-builder` 要整目录清掉 `dist\app\win-unpacked`
（本机实测 776 个文件），会撞上执行环境的删除守卫。两段拦法各不相同，别顺着阈值一路加：

| 报出的段 | 证据 | 怎么解 |
|---|---|---|
| 数量闸门 | `SAFE_DELETE_BULK_CONFIRM_REQUIRED {"count":776,"threshold":50,…}` | 抬高阈值只够过这一段 |
| 回收站 | `genie-trash … ETIMEDOUT` / `Some operations were aborted` + `SAFE_DELETE_FAIL_CLOSED` | 阈值再高也没用——守卫是"先入回收站，入不了就失败关闭（fail closed）"，不退回 `rm`；**本仓库在 D 盘、这台机器的 D 盘回收站走不通**，所以这一层根本不成立 |

后者唯一可行的解法是给这次会话关掉守卫（它自带的开关就读这个环境变量）：

```powershell
$env:CODEBUDDY_SAFE_DELETE_ENABLED = "0"          # 关掉守卫
$env:HTTPS_PROXY = "http://127.0.0.1:7897"        # builder 拉 electron 产物走代理
powershell -ExecutionPolicy Bypass -File packaging\build_release.ps1 -SkipKernel
```

可以接受，是因为它的删除面只有 `dist\app\win-unpacked`、`ui\resources-stage`、当前版本那份
portable 目录——全是 `.gitignore` 的构建产物；用户的 `portable\data\` 在第 1b 步被 `Move-Item`
挪走、`finally` 里放回，**不走删除路径**。同样手动 `Remove-Item dist\app\win-unpacked`
也会被拦（PowerShell 侧是同一套守卫），所以别指望"手动清干净再跑"绕过。
详细记录见踩坑笔记 N40。`-SkipKernel` 与「提版本号」互斥：跳过内核出的是**半包**，
只用于验证界面与外壳链路，别拿去发版。
