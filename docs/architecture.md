# 架构

> 本文只描述**现状**：分层、契约、线程/进程模型、通信协议。
> 决策的来龙去脉见 [decisions.md](decisions.md)，事故与教训见 [pitfalls.md](pitfalls.md)。
> 数据库字段级说明见 [data-layer.md](data-layer.md) 与自动生成的 [database.md](database.md)。

## 1. 技术栈总览

| 层 | 技术 | 位置 |
|---|---|---|
| 界面外壳 | Electron 38（无边框窗口 + `WebContentsView` 内嵌浏览器） | `ui/electron/` |
| 前端 | Vue 3.5 + Naive UI 2.45 + Tailwind CSS v4（依赖用 yarn 管理） | `ui/src/` |
| 内核 | Python ≥3.11（`.venv` 3.14）+ Playwright + requests（浏览器见下一行） | `app/` `core/` `adapters/` |
| 浏览器 | 界面态接管 Electron 自带的 Chromium；CLI / 诊断工具自建，三级回退 `browsers/` → 系统 Edge/Chrome → Playwright registry | `adapters/browser.py` |
| 存储 | SQLite（WAL 模式）单库 `config/config.db` | `core/storage/` |

浏览器内核选型做过 POC：Qt WebEngine 页面级 CDP 命令无应答、cefpython3 不支持
Python 3.13，只有 Electron 全通。

## 2. 分层与目录

六边形架构，依赖方向单向：

```
UI 层        ui/            Electron 外壳 + Vue 页面（可整体替换）
   ↓ HTTP/SSE
装配层        app/           main.py CLI · server.py 内核入口 · api/ 内核 API · container.py 组合根
   ↓ 调用
核心层        core/          ports · domain · services · downloader · storage   ← 零外部依赖
   ↑ 实现
适配器层      adapters/      Playwright 浏览器 · requests 下载器 · 文件日志 · 终端 UI
```

- `core/` 不 import `playwright` / `requests` / `rich`，也不 import `adapters/`，
  由 `tests/test_downloader.py` 的 `[8] 架构边界` 用例守着（`tests/test_paths.py`
  另有一条更窄的 `core.paths` 检查）。**不是** `test_protocol_guard.py` ——
  那个套件管的是 Electron 侧的外部协议拦截，与分层无关。
- `app/container.py` 是唯一知道全部具体实现的地方（组合根）：`app/api/` 不直接
  import `adapters/`，短链展开与账号个人页取数由 `Runtime` 注入；`adapters/` 也不
  反向 import `app/`。

| 目录 | 内容 |
|---|---|
| `core/domain.py` | 实体：`AuthorInfo` / `MediaItem` / `DownloadJob` / `TaskStats` |
| `core/ports.py` | 端口：`TaskContext` / `DownloadObserver` / `BrowserPort` / `FetcherPort` |
| `core/cancel.py` | `CancellationToken` |
| `core/build_info.py` | 读出包溯源（`build-info.json` 由 `packaging/write_build_info.py` 在出包第一步生成，随 extraResources 落 `resources\`）；读不到就返回空串，`app/container.py` 据此决定日志首屏写不写「构建」那一行 |
| `core/naming.py` | 文件名模板渲染与校验（见 data-layer.md §4） |
| `core/url_parser.py` | 分享文案提取、链接分类、短链展开、`canonical_url` 规范化 |
| `core/downloader.py` | 多线程下载池 `DownloadPool` |
| `core/storage/` | SQLite 存储包：`constants`（表/设置 spec/纯函数）、`connection`（并发连接）、`db`（`ConfigDB` 与迁移）、`settings`、`cookies`、`download_list`、`authors`、`records` |
| `core/services/` | `download_service/`（采集编排包：`service` 门面与入口、`authors`、`collect`、`jobs`、`records`、`task`、`pacing`、`_constants`）、`author_service.py`（档案与改名）、`record_paths.py`（读取侧路径回退解析 `PathResolver`，见 §5） |
| `adapters/` | `browser.py`（Playwright）、`fetcher.py`（requests）、`self_profile.py`（账号个人页：带库里 cookie 裸 GET 一次 SSR，读昵称与头像直链）、`url_resolver.py`（短链展开，唯一在链接识别链路里发 HTTP 的适配器）、`file_log.py`、`terminal_context.py` |
| `app/` | `main.py`（终端/CLI）、`server.py`（进程入口与 `main()`）、`container.py`（组合根）、`api_context.py`、`bootstrap.py` |
| `app/api/` | `app.py`（`ApiApp` 与共享状态）、`handler.py`（HTTP/SSE 路由）、`paths.py`（路径护栏与媒体白名单）、`tasks.py`（排队键与可续判定）、`server.py`（`ThreadingHTTPServer`） |

## 3. 核心契约

### 3.1 TaskContext / DownloadObserver

核心层与外界的唯一通道。三个实现并行挂在一条 Multicast 管道上：
终端（`TerminalUI`）、文件日志（`FileContext`/`FileObserver`）、内核 API（`ApiContext`/`ApiObserver`）。

要点：
- `log / progress / step / state / stats / ask / is_stopped`；`ask` 走 SSE 推给界面，
  界面用 `POST /api/tasks/answer` 回话。
- `progress` 是整批粒度（第几位主播 / 第几条清单），`step` 是当前这一步的粒度
  （这一位的第几个文件）。分两条是因为合成一条时后发的会盖掉先发的，
  界面上就只剩一根会跳的条子。
- 属性名与端口方法同名时**必须加下划线前缀**（实例属性会静默覆盖方法，见踩坑笔记）。

### 3.2 BrowserPort（adapters/browser.py）

Playwright 接管内嵌浏览器：`connect_over_cdp()` 连 Electron 的调试端口，
拦截 XHR 响应体 + `page.evaluate()` 解析 SSR 切片 + 鼠标/键盘驱动滚动采集。

`ensure_ready()` 按 `cdp_endpoint` 分两条路：**非空接管**（界面态，外壳必定传 `--cdp-port`）、
**为空自建**（CLI / 诊断工具）。自建再三级回退挑浏览器：`browsers/` → 系统 Edge/Chrome
→ Playwright registry（`system_browser_channel()`，只查标准安装位、不翻 PATH）。

拦截下来的响应只留**可能是接口数据**的那些（`_on_response`）：content-type 明确不是
JSON 的一律不留。页面上一轮滚动里绝大多数响应是图片/JS/CSS，而 Playwright 的
`Response` 会把 body 缓存在 driver 进程里直到对象被回收 —— 全留下是长会话内存增长的
主因。拿不到 content-type 时照旧留存（宁可多留也不改行为）。

硬约束：
- 连接前必须清代理环境变量。唯一实现在 `core/env.py::clear_proxy_env`（就地清，
  返回被删键名）/ `strip_proxy_env`（环境副本）；`adapters/browser.py`、`tools/netutil.py`
  与 `app/main.py` 都从这里引用，否则 `webSocketDebuggerUrl` 会被本机代理改写到陌生端口。
- 抖音短链是页面内 JS 跳转，导航统一走 `_safe_goto()`（`domcontentloaded` +
  容忍 "interrupted by another navigation" / `ERR_ABORTED`）。
- 接管模式下内核**不读写** Playwright 上下文的 cookie（登录态真身在外壳分区，见 ui.md §5）。
- **接管连接会死，`_ready` 不会**（`is_alive()` / `reconnect()`，D116 / N57）：内嵌浏览器那个
  渲染进程崩了（切窗口回来整页白就是这一种），页面没了、Playwright 与它之间那条管道跟着死，
  而 `_ready` 还真着、`self.browser` 还攥着那个死对象 —— 于是 `ensure_ready()` 原地返回，
  批量任务对着断开的管道把剩下的主播 0.2 秒一位地刷完。探针看的是 `browser.is_connected()`
  （并且整体 `try`：探针本身可能正踩在死管道上），重接是 `_abort_init()` 复位 → `ensure_ready()`
  重连，**给 8 秒窗口**（外壳那侧接了 `render-process-gone` 会自动重载视图，重载要一两秒，
  不等就接多半赶上"页面还没回来"）；收尾只 `playwright.stop()`，绝不能 `close()` ——
  接管模式下那是 Electron 的浏览器，关掉等于把整个内嵌视图抹掉。
  这两个方法在端口上**不是抽象方法**，默认"活着 / 不接"：CLI 与测试桩没有"断"这回事。
  批量任务据此每轮开头先探活 —— 接得回来就说一句「已重接」继续（断连那一位计入 `missed` 后跳过），
  接不回来只报一句、停止整批、**不往这些主播档案上写 `last_error`**（红点是"这一位有问题"的记号）。
- **认接管目标按 URL 语义，不按子串**（`_is_marker_page()`，D122 / N68）：Electron 一开
  `remote-debugging-port`，主窗口与所有窗口的页面都躺在 target 列表里，靠"URL 里含
  `__browser_view`"筛选等于允许任何一个带这段串的页面冒充接管目标（抖音页上的一个链接、
  一个 `?x=__browser_view` 的分享页都算）。现在逐段比：协议只 http/https、主机必须是环回
  （`127.0.0.1` / `localhost` / `::1`）、路径 `rstrip("/")` 后**等于** `/{marker}`；
  marker 仍跟着 `_attach_marker` 走（诊断工具可 `--marker` 自定义）。认错页面的代价不是一句
  报错，而是 `_bootstrap` 在**那个页面**上注 cookie、装拦截器、读 SSR —— 交出去的是带登录态的
  那个上下文（与 D117 那条"`_within` 必须用路径语义"是同一条规矩的两个现场）。
- **惰性建连自己上锁**（`ensure_ready()` 外面一层 `threading.RLock()`，进锁先复查 `_ready`）：
  建连此前只靠"所有会碰 Playwright 的操作都排 `ApiApp.executor` 那颗单 worker"这条**约定**，
  而 CLI 与 `tools/diagnose_frontpage.py` 不走那条队 —— 两个线程同时进来就是两次
  `connect_over_cdp`，后一次把前一次的驱动句柄盖掉，留下一个没人负责停的驱动线程。
  锁必须**可重入**：`_bootstrap` 里还会再走 `_safe_goto`，那条路可能回到本方法。

**撞见人机验证要能被认出来**（`detect_captcha()`，D111 / D113）：认四种硬证据 —— **当前页面地址本身像验证页**（主机名或路径段含 `captcha|verify|challenge`，只看 host+path 不吃查询串，`?verify_token=` 这类参数不算）、大块
验证码 iframe（`src` 含 `captcha|verify|challenge` **且** ≥200×120）、大块
`[id*|class*=captcha]` 节点、正文里"验证"配"拖动 / 滑块 / 图形 / 请完成 / 点击验证"那组词。
**刻意不认裸 `[class*=verify]`**（抖音页面上带 `verify` 的节点太多，实名认证入口与创作者
徽标都会中招），整体包在 `try/except` 里，**认不出就回 `False`** —— 误判会把 180 秒白等
塞进本来能成功的任务，漏判只退回原来那句"连续 N 次未获取到数据"。`core/ports.py` 上
这条是**带默认值的非抽象方法**（默认 `False`），所以既有桩与既有测试不必改就能继续跑。
探测的挂点有两处（D113）：采集循环的**接口空转那一轮**问一次（正常采集每轮都跑一段
`evaluate` 是白加一次页面往返）；以及**页面刚打开就被挡住**的三条解析失败路径 ——
主播建档、主播页取数、单条作品解析各接一个 `_handle_page_captcha()`：认出来就报
`waiting_captcha` 等人解（`CAPTCHA_WAIT` 180s / `CAPTCHA_POLL` 3s），解过重开一次页面再取，
解不出或没认出来才照常报错；真失败时另把"页面实际停在哪个 URL"落进日志
（`_log_page_context()`）—— 探测判据至今没有真机风控样本可量，这句是留给下一次定位的读数。

### 3.3 FetcherPort（adapters/fetcher.py）

流式下载到 `.part` 再 `os.replace` 原子改名；每线程独享 `requests.Session`；
指数退避重试且等待用 `token.wait()`（取消能立刻唤醒）；`fetch_json` 的 4xx 不重试，
立即抛真实状态码；小于 `min_file_size_kb` 视为异常重试。

**请求头三条硬规则**（违反即 CDN 403，详见 operations.md §5）：
必带 Referer；不发 `authority` 伪头；保留整条 `url_list` 按重试轮换 CDN 节点。

**另一处出站请求不在下载链上**：`adapters/self_profile.py::fetch_self_profile` —— 用库里
那份 cookie 裸 GET 一次 `/user/self`，只为读出"当前登录的是谁"（昵称 + 头像直链）。
它复用 `DEFAULT_HEADERS`（同一个 UA 与 Referer），解析仍交给 `AuthorInfo.from_front_page`
（**不另写一份 DOM 选择器**，抖音改版时只有一处要跟），失败一律回 `None` 而不是抛。
注意**本人页的 SSR 根是第三种形状**：顶层只有 `app` 一个键、人在 `app.user.info`，
与别人主页的 `user.user` / `userInfo.user` 都不同 —— 路径表少这一条就表现为"读得到页面、
读不出人"，头像永远是空的（N50）。它拿到 `account_avatar` 后写 meta、随 `/api/health`
下发 —— 那是**界面唯一一处允许画的外网图**，而且渲染端只画不发请求（D110）。
那张直链是**签名的、约 47 小时后会失效**（`x-expires` 实测），所以 `@error` 要能退回字母章
并带 `force: true` 追要一张；`no-referrer` 是**不把本机源递给第三方域名**的隐私默认，
**不是**绕防盗链的开关 —— 头像带不带 Referer / Origin 都回 200，"缺 Referer 才 403"
那条管的是**作品** CDN（N1 / N2，更正见 N51）。

### 3.4 DownloadPool（core/downloader.py）

- 固定并发槽位（0..workers-1 取号归还），进度按槽位固定行数显示；
- `pool.run(jobs)` 按批提交并阻塞（采一批 → 下完 → 再滚动）；
- `pool.stats` 是**进程累计值**——任务历史计数必须取基线差值（见 data-layer.md §3.3）；
  推给界面「本次统计」的那一路用的是同一口径的 `pool.session_stats`（任务开工时
  `mark_baseline()`，换池时 `carry_baseline_from()` 把基线一起搬走）。直接推 `stats`
  的话，收尾之前那一栏显示的是这台机器一共下过多少（N48 同一条：先问这个数是谁记的账）；
- `pool.busy` 报"还有没有在途任务"。**换下载池前必须问它**：旧池被
  `shutdown(wait=False)` 扔掉之后，在途线程仍会 `_record()`，但记的是被丢弃的那份
  stats，任务历史的差值计数就少这一截。`DownloadService._rebuild_pool_if_needed`
  因此在池子非空时把"改线程数"推迟到下一个任务入口生效。

## 4. 进程与线程模型

```
Electron 主进程（ui/electron/main.js）
 ├─ 找 Python 解释器（不回退裸 python.exe）→ 拉起内核子进程 → 令牌经 stdin 交给它、
 │    解析 stdout 的 READY 行拿端口（同一数据根只许一个实例，见 ui.md §1）
 ├─ BrowserWindow（Vue 界面）+ WebContentsView（内嵌浏览器，persist:douyin 分区）
 ├─ CDP：remote-debugging-port 常开（打包态也要，见 D78）；
 │    remote-allow-origins **默认不开**，DY_CDP_ALLOW_ORIGINS=1 时只放行
 │    具体 Origin（默认开发态 vite origin）；Playwright 的握手不带 Origin，本来就不需要它（见 D118/D150）
 └─ Cookie 桥：session cookies changed → POST /api/cookies/import（见 ui.md §5）

Python 内核（app/server.py → app/api/）
 ├─ HTTP 服务：每请求一线程，但在途最多 64 条（`MAX_INFLIGHT` 名额，抢不到
 │    **就地回 503、一条线程都不起**）；每条连接带 20s socket 超时
 ├─ ApiApp.executor：全进程唯一 worker 线程
 │    Playwright 同步 API 绑 greenlet，跨线程碰同一 page 直接抛错，
 │    所以下载任务、浏览器接管、导航全部 submit 到这一个线程排队。
 │    但"全都排队"只是**约定**，CLI 与 tools/diagnose_frontpage.py 不走这条路，
 │    所以 `ensure_ready()` 自己上可重入锁（§3.2）
 └─ SQLite：check_same_thread=False + busy_timeout=10000
      读写一律走 ConfigDB.conn（_GuardedConnection 持锁预取，见 data-layer.md §3.5）
```

名额是在 `ApiServer.process_request`（起线程之前）抢、在 `finish_request` 的 `finally`
还，`super().process_request` 抛异常时也要还 —— 漏一次少一格，漏够 64 次等于自己把自己
关死。抢到之后**仍交回父类起线程**：daemon 标记与 `server_close()` 要 join 的那份名单是
`ThreadingMixIn` 管的，自己起线程会让优雅关闭悄悄等不到人。64 照真实用量放（常驻事件流 1
+ 界面 3 秒轮询 1 + 缩略图那几路 + 预览视频的几个 Range 并发），抢不到时选**快速失败**
而不是排队：排在后面的既是攻击流量也是界面自己的请求，而界面正在等的往往就是这一次轮询
（D122 / N65）。

拒答那一路的**收尾顺序是契约，不是实现细节**（`_reject` / `_drain_for_close`，D130 / N72）：
写出 503 → `shutdown(SHUT_WR)` 只关写方向 → 在 `REJECT_DRAIN_SECONDS`（25ms）内读到
**一个完整请求头**或 EOF → 非阻塞再扫一遍兜住尾巴 → 才 `close()`。少任何一步都会退化成
"对面收不到那句 503"：Windows 上 `close()` 一条接收缓冲里还有未读字节的套接字发的是
**RST**，而 RST 会把对面尚未取走的响应一起丢掉。两个上限各有理由 —— 期限 25ms 是实测地板
（10ms 会把三分之一的**合法**请求读成半截，送达率掉到 68/100；再往上没有送达率好处，只有
顶人的代价：这条代码跑在 accept 循环里，64 条只发半截请求的连接会按期限挨个把它堵住，
25ms→1.3s、250ms→15.8s）；字节上限 64KB 与 `MAX_BODY_BYTES` 同一个理由，防一条脏连接
把内存灌满。读到完整请求头就收手（而不是死等 EOF）是因为正常客户端欠我们的就只有这一截。

## 5. 通信协议（UI ↔ 内核）

鉴权：token 由 Electron 每次启动随机生成，**经 stdin 管道交给内核**（命令行里只有
`--token-stdin` 这个开关，令牌本身不进 argv —— 同机任何进程都能枚举子进程的命令行）；
`/api/*` 要求 `X-Auth-Token`，
**只有 `/api/events` 与 `/api/media` 另外认查询串**（`EventSource` 与
`<img>` / `<video>` 的 src 带不了自定义头，其余接口不再把令牌摊进 URL 与历史）。
比较走 `hmac.compare_digest`（先编码成 bytes：常量时间，且 header 里带非 ASCII
不会 `TypeError` 打成 500）。**空 token 一律拒**，`app/server.py` 那边也不让不带
令牌启动（`--token` 与 `--token-stdin` 两条路都空着就退出码 2）——两道闸各挡一种失误：
进程只听 127.0.0.1，同机任何程序都能连，
而接口背后是能读明文会话 cookie 的配置库（D120）。
**静态资源与 `/__browser_view` 占位页豁免**——浏览器加载它们带不上自定义头。

跨源：`Access-Control-Allow-Origin` **只回显环回 http 来源**
（`127.0.0.1` / `localhost`，按端口放开——vite 端口可由 `VITE_DEV_URL` 改，
写死 5173 会在换端口时把开发界面静默挡死）并带 `Vary: Origin`，以前是无条件的
`*`。打包态界面由内核自己发（同源）本来就不需要它；开发态（界面在 vite）是跨源的
那一方，于是暴露出另一处一直存在的漏洞：SSE 与 `/api/media` 自己发响应头、
**不走 `_send` 这个统一出口**，所以以前压根没带 CORS 头，`EventSource` 被 Chromium
整条拒掉，表现是"日志页永远空白、其它一切正常"（N62）。

令牌也不许落日志：以前它是从 argv 抄出去的 —— 运行信息头那行「命令行」照记
`" ".join(sys.argv)`，而外壳那句「启动内核」也把整串参数打了一遍。现在令牌走 stdin，
两条输出里都没有它，那行命令行于是**不需要**打码也安全；`redact_argv()` 留着兜手工
调试那条路（`python app/server.py --token <现生成的串>`，N63）——日志明文落在数据根里，
而日志页会把它整份回给界面。

渲染进程拿到令牌的唯一通道是 IPC `app:info`，它**按 `event.senderFrame` 认来源**：
只认主窗口自己那一页（生产态那页与内核同源，开发态是 `VITE_DEV_URL` 那台 vite），
其余来源回一串空令牌并往内核日志记一笔（D121）。

外壳还有一条只读通道 `app:metrics`（T12：进程内存读数），过**同一条** `isShellFrame`
校验，回的是各进程的工作集与峰值（主进程 / 界面 / GPU / 辅助），不含令牌、不写任何东西。
它只在设置页「数据与诊断」打开时被界面按 3 秒一次拉取，切走即停 —— 读数走外壳是因为
`app.getAppMetrics()` 只在主进程拿得到，内核看不见渲染进程与 GPU 的账。

读本地文件的三条接口（静态资源、`/api/media`、`/api/logs/<file>`）共用
`app/api/paths.py::_within()` 做包含判断：必须用路径语义，字符串前缀会让
`C:\...\Log_evil` 通过 `C:\...\Log` 的检查（兄弟目录被当成自家文件）。
`/api/logs/<file>` 只读日志目录下的直接 `*.log` 文件（拒绝 `config.db` 等非日志文件），
且 `log_dir` 落库前不允许直接指向数据根/程序根。

**根以内不等于能读**（D117）：`/api/media` 与「直接打开」（`/api/system/open-dir`
的 `select=false`，它会真的启动外部程序）还过一道媒体后缀白名单
（`app.api.previewable` / `PREVIEW_SUFFIXES`，与 MIME 表同源）。数据根里除了作品
还躺着 `config\config.db`（会话 cookie 明文）与 `Log\`，只按根判定时一个 token
就能把库整份下载走。反过来，记录行的 `file_exists` **不**跟这条判 —— 它答的是
"文件在不在"，把存在的非媒体文件标成"已不在磁盘上"是更坏的假消息。
收口的另一半在**写入侧**：`save_dir` / `log_dir` 与每个主播的覆写目录直接决定
读取侧的放行范围，所以落库前过 `core.paths.save_dir_error`（盘根、程序或数据目录
的上级、已有同名文件一律拒；`log_dir` 额外禁止直接指向数据根/程序根）。
`core.storage.settings.ConfigDB.save_download_settings()` 统一调用 `setting_error`，
API、CLI 与 tools 走同一条校验路径。

放行名单是**缓存**的（`ApiApp._save_roots()`，`SAVE_ROOTS_TTL = 5.0`）：`/api/media`
每帧都要过一遍名单，媒体库滚一轮就是几十次，而每次都要读设置项 + 全表扫主播档案。
三点口径别再改回去（D122 / N66）：命中时返回的是**新列表**（`_open_roots()` 会往上
append 日志目录，把缓存本体交出去等于每点一次「打开目录」多放行一个根）；改过保存
位置的三条写入路径（`/api/settings`、`/api/settings/batch`、主播覆写目录）**显式失效**，
这才是确定性的那一路；TTL 只兜"从别的进程改了 `save_dir`"那一种，用 `time.monotonic()`
所以改系统时间不会把它提前失效或永久续命。

**路径读不到先别急着判"文件不在"（D140 / N84）**：改名只把磁盘目录挪到新的
`folder_name`，从不回写 `download_record.file_path`（数据层 §5「只改目录名」），
于是老记录的路径永远停在下载当时的目录名——主播一改名，整批记录就集体指向一个
已经不存在的目录，媒体库显示"文件不在"、点开报「路径不存在」，但文件其实好端端
躺在改名后的目录里。三处读文件的接口共用 `core/services/record_paths.py::PathResolver`
（`ApiApp.path_resolver` / `resolve_path()`）做**回退解析**，候选顺序：原路径 →
档案当前 `folder_name` → `author_nickname_history` 的历史目录名（按 id 倒序、
去重、单档案封顶 8 个），逐个 `is_file()`，**只换目录段不动文件名**（图集的作者名
同样在第 3 段；覆写 `save_dir` 的绝对路径一样成立）：

- `/api/records`：算 `file_exists`，并把解析出的**真实路径回显**到 `row.file_path`——
  界面的 `mediaSrc()` / `openPath()` 都拿这个字段，不回显就会出现「列表显示在、
  封面还是 404、点开仍报路径不存在」；原路径本来就存在时回显值等于原值，老内核行为不变。
- `/api/media` 与「直接打开」：原路径 `is_file()` 失败后各自再兜一次底，防止界面
  从缓存里拿到旧路径、或直接用旧 URL 访问时 404。

护栏仍由调用方以 `allowed` 回调注入（越界用 `_save_roots()` / `_open_roots()` 同一套
根，媒体后缀用 `previewable()`），**core 不反过来依赖 app.api**；`guard` 把三处口径隔开
解析缓存。解析结果缓存（TTL 5 秒、上限 2000 条、只收失效记录）与 `_save_roots` 对齐，
`invalidate_save_roots()` 一并清掉（改名 / 改保存位置后旧落点会变陈），抖音侧昵称
自动变化走服务层、不到这儿，由 TTL 兜底。正常记录一次 `is_file()` 就返回，稳态零开销；
只有失效记录才付「1 次额外 stat」的账（实测每页 60 条全失效约 +15ms，命中缓存后归零）。
历史上已经坏掉的路径由 `tools/repair_record_paths.py` 按**同一份解析结果**批量回写，
让旧版本内核与不经过回退的工具也能读到文件。

**请求边界：凡是对端给的量，先收窄再用**（D122 / N65）

- 请求体 `MAX_BODY_BYTES = 2 MB`（真实最大一路是外壳推 cookie，几十 KB）。超限
  **一个字节都不读**、就地 413，并同时 `close_connection = True` —— 正文留在 socket 里，
  下一条请求会把剩下的字节当请求行解析。`Content-Length` 的脏值（`abc` / `-5` / 小数）
  一律按 0，且必须落在 `do_POST` 的 try 之内：以前 `_body()` 在 try 外面，一个脏值
  就让 `int()` 炸掉整条连接。
- 条数 `_query_int(..., maximum=)`：`limit` 上界 `MAX_ROWS = 2000`、`page_size` 上界
  `MAX_PAGE_SIZE = 200`（界面自己的档位最大 100 条/页）。下界挡脏值、上界挡量 ——
  只钳下界等于把"一次取多少"交给对端决定，而 `limit` 是原样进 SQL 的 `LIMIT` 的。
  `page_size=0` 仍是"不分页"，这个语义不能被上界吃掉。
- 连接 `timeout = SOCKET_TIMEOUT = 20.0`（`StreamRequestHandler.timeout` 默认 `None`
  = 永不超时，"连上来不发请求"于是能无限占着连接与线程），并配 §4 那 64 个在途名额。

**事件流（`/api/events`）的两种断开**：`_stream_events` 按 `SSE_PING_INTERVAL = 15s`
发注释行心跳（排在 20s 超时之前，正常连接永不被掐；有了心跳，"客户端已经走了"才写得成
一次可观测的失败而不是一直挂着）。写出异常分两类处理：**正常离开**（刷新界面、关窗口，
每次重连都会走一遍）不写日志；**写出超时**（剩下的 `OSError`，最常见就是对面不再读）
往事件流发一句「事件流写出超时，已断开」。两种都必须在 `finally` 里 `unsubscribe`，
否则慢客户端会把队列一份份留在广播器上。`_write_raw` 以前"接住又原样 raise"，
那等于在这条链上把两种情况压成一种，现在它不接 —— 分辨由 `_stream_events` 做。
`_send` 与 `_media` 的写出同理：`except OSError`（含超时），对面已经不读了，
再抛只会把一个正常关闭记成一次内核异常。

**剩下的异常在终点分一次**（D124 / N71）：`_send` / `_media` / `_stream_events` 自己分辨过
的那几路之外，线程里冒出来的都由 `ThreadingMixIn.process_request_thread` 兜住，再交给
`socketserver` 的 `handle_error` —— 默认处置是往 stderr 打一整段 traceback。而它最常见的来源
不是故障：对端在请求途中走掉（WinError 10053 本机中止 / 10054 远端强关 / 写进没人读的管道），
栈顶那句只是 stdlib 的 `readline` 读不动一个已经没了的 socket。`ApiServer.handle_error`
因此按 `ConnectionError` 这一家分掉：只往总线发一句 warn 级的「连接在请求中途断开，对端已离开」，
**其余异常照旧交给父类打整段 traceback**。判据用 `isinstance(exc, ConnectionError)` 就够 ——
`OSError` 构造时带 10053 / 10054 会自动落到那两个子类，不必另开一支 `winerror`。这一段之所以
值得单独收口：外壳把 stderr 原样收进统一日志（每行只留前 500 字），脏的是日志页而不是接口，
真故障混在里面反而看不出来。

**交给内嵌浏览器导航的两个入口各有一道闸**（D122 / N68，见 §3.2）：
`/api/browser/attach` 的端口先校验（0=沿用启动时带的，其余必须落在 1–65535 —— 这个数
原样拼进 `connect_over_cdp` 的目标串，非法 endpoint 的失败信息落在 Playwright 那句里，
看不出是自己传错了），校验挡在内核线程之外；`/api/browser/open` 过 `_open_url_ok`
—— 协议只 http/https，主机只放 `OPEN_URL_HOSTS`（`douyin.com` / `iesdouyin.com` 及其
子域）或**内核自己那张占位页的那一个路径**（环回主机 + `VIEW_PAGE_PATH`，离线端到端
测试靠它验收导航，所以放行但只放行这一条）。理由是内嵌浏览器就是**登录态所在的那个
Chromium**：让它 goto 任意站点等于把这份登录态送到对方眼前，`file:` 让它去读本地磁盘，
`javascript:` / `data:` 是现成的自造页面手法。

### GET

| 路径 | 用途 |
|---|---|
| `/api/bootstrap` | 首屏一次拿全（设置/模板/清单/档案/任务状态/system） |
| `/api/health` | 健康与登录态（含 `logged_in`、cookie 数、`account`：昵称与头像直链，读自 `account_nickname` / `account_avatar` 两个 meta） |
| `/api/events` | SSE 事件流（见下） |
| `/api/settings` `/api/name-rule` | 设置项与文件名模板（带 default 供「恢复默认」） |
| `/api/list` | 下载清单 |
| `/api/authors` `/api/authors/<id>` | 档案分页查询（筛选/搜索/排序）/ 单条 |
| `/api/records` `/api/runs` | 下载记录 / 任务历史（服务端分页，`run_id` 过滤，`order=published|downloaded` 走白名单、脏值回落默认档；`limit` / `page_size` 有上界，见 §5「请求边界」）。记录行过 `resolve_path()`：算 `file_exists` 并把改名后的真实路径**回显**到 `row.file_path`（D140） |
| `/api/tasks/current` | 当前任务状态 |
| `/api/logs` `/api/logs/<file>` `/api/system/logs` | 日志文件列表与内容 |
| `/api/system/info` | 目录/库路径/schema 版本/各类计数 |
| `/api/cookies/export` | 外壳反向注入用（浏览器无凭据时才取库里的） |
| `/api/media` | 本地媒体文件读取（作品预览与封面取帧）；支持 Range；带 `ETag` + 短 `max-age`，条件请求回 304（P15：一律 `no-store` 时媒体库每滚一行都把同一个文件重读一遍）。原路径读不到时按档案当前目录名回退一次（D140） |

### POST / DELETE

| 路径 | 用途 |
|---|---|
| `/api/tasks` `/api/tasks/cancel` `/api/tasks/answer` `/api/tasks/resume` | 启停任务 / 回应 ask / 继续一条已停止的任务（断点续传，body `{"run_id": N}`，四道校验后走与 `/api/tasks` 完全相同的提交路径，新 run 的 `resumed_from` 指向旧行） |
| `/api/resolve` | 链接识别（必要时联网展开短链，最长 8 秒） |
| `/api/settings` `/api/settings/batch` | 单项写库 / 整组一次写入（任一项非法则整批拒绝） |
| `/api/name-rule` `/api/name-rule/batch` | 模板单项写库 / 整批一次写入（先过 `core/naming` 校验，任一非法整批拒绝） |
| `/api/list` `/api/list/<id>` `/api/list/move` `/api/list/clear-error` | 清单增删改/排序/清错误 |
| `/api/authors/<id>` `/api/authors/<id>/sync` | 档案修改（昵称走 rename_author）/ 同步 |
| `/api/browser/attach` `/api/browser/open` `/api/browser/init` | 接管（端口先校验）/ 打开地址（走导航白名单，见 §5）/ 初始化视图 |
| `/api/cookies/sync` `/api/cookies/import` | 回报库现状 / 外壳推 cookie 入库 |
| `/api/account/refresh` | 请内核读一次账号个人页（昵称 + 头像直链，落 `account_nickname` / `account_avatar`）。**立刻回话、后台线程去取**；未登录直接回 `ok: false`。界面只在"已登录且没有头像"时问一次，内核侧 300s 退避 + 读到即止（为什么不挂在 `health()` 上见 D110 / N49）；`{"force": true}` 只绕开"读到即止"那道（直链约 47 小时失效、图坏了追要一张），退避与单线程闸门照旧 |
| `/api/records/clear` | 清空下载记录 |
| `/api/system/open-dir`（`select` 参数）`/api/system/backup` `/api/system/note` `/api/system/shutdown` | 打开目录或直接打开文件 / 备份库 / 外壳事件写内核日志 / 关停 |

`open-dir` 是唯一会**启动外部程序**的接口（`select=false` 时用系统默认程序打开文件），
因此与 `/api/media`、静态资源、`/api/logs/<file>` 用同一套 `_within` 护栏：只允许数据根
（以及被设成绝对路径的 `save_dir` / `log_dir`）以内的路径，越界一律拒绝。

`shutdown` 只置 `ApiApp.stop_event` 叫醒主线程，真正的收尾在 `app/server.py` 的 `main()`
`finally` 里跑（`app.shutdown()` → `Runtime.close()` → 日志落盘、断开浏览器、
`ConfigDB.close()` 的 WAL checkpoint）。**不要改回 `os._exit(0)`**：那会把 finally 整个
跳过，退出后手工 `cp` 出来的 `config.db` 就是旧快照（见
`core/storage/db.py::StorageBase.close` 的注释）。
| `DELETE /api/list/<id>` `/api/authors/<id>` `/api/records/<id>` `/api/runs/<id>` `/api/runs` `/api/cookies` | 单条删除 / 清空（约定：一律不动磁盘文件） |

### SSE 事件（GET /api/events）

| kind | 载荷 | 说明 |
|---|---|---|
| `log` | message, level | 任务与内核日志 |
| `state` | state, detail | idle / waiting_login / **waiting_captcha** / collecting / downloading / **stopped** / …（`waiting_captcha` 在两处发：采集循环接口空转那一轮、以及页面刚打开就被验证挡住的三条解析失败路径，D111 / D113；`stopped` 只在**用户停止**后由 `TaskRunner._run` 的 finally 发——取消令牌已取消时取代该场景下的 `idle`，detail「进度已保留，可以继续」，D134）|
| `progress` | completed, total, message | 整批进度（第几位/共几位） |
| `step` | completed, total, message | 当前这一步的进度（第几个文件/共几个） |
| `download` | phase, slot, title, size/delta | 字节级并发槽位（progress 按 `core.ports.PROGRESS_FLUSH_SECONDS` 节流） |
| `task` | phase(begin/end), ok, error, **status**, **resume** | 任务开始/结束（界面弹 toast）。end 事件的两个增量字段（D134，取不到时不带——老消费者行为不变）：`status` 是该 run 的落库状态（`completed` / `cancelled` / `failed`，经 `run_status` 回调读 `service.last_run`，TaskRunner 自己不碰数据库）；`resume` 是 `{"run_id": N}`，**仅 `cancelled` 时带**，界面据此出「继续」入口 |
| `ask` | key, prompt | 需要用户输入 |
| `health` | logged_in 等 | 登录态变化实时广播（Cookie 桥驱动） |

客户端连上即收最近 300 条历史；慢消费者被剔除，不拖住任务。

## 6. 采集模式（core/services/download_service/）

采集服务按职责拆包，包外的 `from core.services import DownloadService` 与
`import core.services.download_service as ds` 保持不变。`service.py` 保留配置读取、
公开同步入口与链接/错误辅助；`authors.py` 管主页批量与建档，`collect.py` 管采集循环，
`jobs.py` 管目录、命名和下载任务，`records.py` 管下载记录与作者统计，`task.py` 管任务
历史与收尾，`pacing.py` 是唯一读取 `time` 的模块（测试只替换这一处即可跳过等待），
`_constants.py` 收共用模式与接口常量。

| 模式 | 输入 | 采集接口 | 保存目录 |
|---|---|---|---|
| `home` 主页作品 | 主页链接（唯一需要链接的作者类） | `/aweme/v1/web/aweme/post/` | `save_dir/主页/作者` |
| `like` 喜欢作品 | 免链接（登录用户自己） | `/aweme/v1/web/aweme/favorite/` | `save_dir/喜欢/作者` |
| `collection` 合集 | 合集链接 | `/web/api/mix/item/list/` | `save_dir/合集/作者/合集名` |
| `favorite` 我的收藏 | 免链接 | `/aweme/v1/web/aweme/listcollection/` | `save_dir/收藏/作者` |
| `batch` 清单批量 | `download_list` 表（命令行手加的地址） | 复用以上 | 各自目录 |
| `authors` 主页批量 | `author` 表（界面「主页清单」里已建档的主播） | 复用 `home` | 各自主页目录 |
| `author` 加入主页清单 | 主播主页链接 | **不采集**：读一次首页 SSR 就收工 | 不写盘 |

另有 `download_single()`：打开作品页接 `/aweme/v1/web/aweme/detail/`（`aweme_detail`）
取那一条，不走滚动采集；早期把作品放在 SSR 里的形态仍保留兜底（见 D82）。
作者也跟着作品走（`AuthorInfo.from_aweme`），因为作品页 SSR 里已没有作者节点；
但作者只用于目录名、头像与下载记录元数据。单条作品**不调用主页建档，也不更新主页统计**，
已有档案时才按 `sec_uid` 复用其目录名与 `save_dir`（见 D85）。

**模式名只有一个来源**：`_constants.py::MODE_LABELS` 是全仓唯一一份中文名表（键覆盖
`task_run.task_type` 全集，含由 app 层分派的 `batch` / `authors` / `author` / `refresh`）。
core 打日志、发 `state` 收尾标题用它；`app/api` 不另抄，直接 `from core.services import
MODE_LABELS` 并经 `/api/bootstrap` 的 `modes` 下发；界面记录页只读那一份（`data.modes`
+ `taskTypeLabel()`）。同目录的 `MODE_DIRS` 是**磁盘目录名**，与显示名刻意分开：它决定
`save_dir/主页|喜欢|收藏|合集` 这层落盘结构，改显示名不该把老目录变成孤儿（D142）。

**主页建档有一道身份闸**（D143）：认人时**地址栏里的 sec_uid 压过页面里的其它用户
节点**。`AuthorInfo.from_front_page(..., expected_sec_uid=…)` 只保留主键与之一致的
候选（昵称一起取自同一个节点）；页面只给了别人的主键就返回 `None`，上层按失败处理。
权威身份取浏览器**跳转后**的地址（`_page_sec_uid()`）而不是用户输入的短链；`/user/self`
那段是占位、按空串处理。`_author_task` 再补一道：地址读得出具体的人而解析结果对不上
就不建档。2026-11-13 的事故就是这条缺失造成的（SSR 兜底里有多个用户节点，页面字段
赢过了地址，见 N87）。

`register_author()`（模式 `author`）是 `_author_task` 在「建档」那一步的截断：
开页面 → 认出昵称与 sec_uid → `AuthorRegistry.sync` 落档案 → 结束，
头像、`_collect_loop`、`_commit_author_stats` 全都不做（最后那个会把
`last_collect_at` 写成"刚采集过"）。它仍然是一个**任务**而不是纯写库：
身份只活在页面里，且必须跟别的任务一起排在 `TaskRunner` 那个串行单槽后面。
但**不留任务历史**：任务历史是「一次采集一行」的流水账，这一趟一个文件都不下，
记下来只有满屏的 0；「什么时候加进清单的」看 `author.created_at`（见决策记录 D44）。

两个入口（主页「开始下载」与「只加入清单」）最终都汇到 `AuthorRegistry.sync()`，
它**只往 `author.homepage_url` 存展开后的长链**：拿到的地址是短链就改用 `sec_uid`
现拼的那一份（`AuthorInfo.canonical_url`，不联网）。库里存短链会让同一个主播在清单里
出现两种长相、`find_record_by_url()` 也反查不到，而展开要靠联网跳一次；老库存的短链
在下次采集时自愈（`_diff_fields()` 见空或短链才替换，已是长链的不动）。见决策记录 D44。

两个批量模式（`batch` / `authors`）各自都必须是**一个**任务：`TaskRunner` 是
串行单槽（同一个 Playwright 页面不能并发）。**能排队的是"一个目标一件事"的单件
任务**（`QUEUEABLE_MODES`：主页 / 喜欢 / 合集 / 收藏 / 我的喜欢 / 单条作品 / 加入
主页清单 / 检测更新）；整批（`batch` / `authors`）忙则拒绝 —— 判据不是"活大不大"，
而是它本来就要独占那唯一一个页面多久。单个 `home` 任务排队时
`TaskRunner` 把正在跑与待跑的单个主播算成同一批，沿标准 `progress` 通道发
`message="主播"`、`completed` / `total`，界面不再另存一份队列计数。去重键由
`app/api/app.queue_key()` 统一生成，一律按任务类型分命名空间，目标身份按"这个模式
认什么"取：主播类（home / author / refresh / like）认 `sec_uid`（拿不到时先查档，
最后退回规范化 URL），作品与合集认那条内容自己的 id（`path_ident`，`/video`、
`/note`、`/slide`、`/collection`、`/mix` 后面那一段，弹窗类地址认 `modal_id` 等
查询参数），收藏 / 我的喜欢读的是自己的账号、固定 `self`。**作品绝不能按主播的
`sec_uid` 认**：同一位主播有无数条作品，那样算同一个键就是把后粘的那条静默判成
重复而吞掉。同一目标已在运行或待跑队列中时返回 `duplicate`，不新增队列。提交前
短链统一展开成长链（`_expand_short_url`，两个整批模式跳过），否则同一个目标按短链、
长链各算一个键，排队跑两遍。需要一次统计整批成功失败时，整批仍交给
`DownloadService` 按顺序循环，单个主播失败只给它自己那行打错误标记，中断信号在两位
主播之间生效。

排空那一步**不能判 `busy`**（D67），但反过来只判一次也不行：`_run` 的 finally 只有
这一次排空机会，而放掉锁到工作线程真的把 future 标记完成之间还有一段窗口，落在窗口
里的 submit 看见 `busy=True` 就把任务塞进 `_pending` 并回一句"已排入队列" —— 负责排空
的人已经走了，界面挂着"排队 1 项"、内核永远不开跑。所以 `_drain` 收尾时先把 `_future`
交出去（它只表示"手上这件我不再等了"），串行仍由单 worker 的 executor 兜着。见 N58。

合集那条接口（`_download_from_api`）的翻页有**两条**停机判据，一条都不够（D122 / N67）：
`has_more` 为假就收工；为真但**游标没真的换值**（缺省、空、或 `str(nxt) == str(cursor)` ——
接口有时给 int 有时给 str，类型不同不等于推进）当场停并报一句 error。以前那句
`cursor = payload.get("cursor") or cursor` 在接口"说还有下一页却不给新游标"时是**原地踏步**：
任务不报错、不结束，一遍遍重下同一批作品直到用户手动停止，而去重还会把它包装成"这些条都下过了"。
另加 `MAX_COLLECTION_PAGES = 1000`（每页 10 条 = 1 万条）兜"来回给两个游标轮着转"那一类，
这道闸排在推进检查之后 —— 它兜的是判据本身失效的情况。

目录全部由 `_directory()` 一处拼出（档案覆写的 `save_dir` 优先于全局值），
相对根由 `core.paths.data_path()` 补成绝对路径——**基准是数据根，不是当前工作目录**，
所以从哪儿启动程序都写进同一处（见决策记录 D34）。

任务生命周期：`_begin_task_run`（拍统计基线、建/同步 author 档案）→ `_collect_loop`
滚动采集 → `_build_jobs` → `pool.run()` 按批下载 → 写 `download_record` →
`_end_task_run`（差值计数、清 `last_error`）。采集连续 6 次无数据即放弃。

## 7. 入口

| 入口 | 命令 | 说明 |
|---|---|---|
| 图形界面 | `cd ui && yarn start` | 外壳自动拉起 `app/server.py`，关窗口一起收 |
| 终端交互 | `python main.py` | 交互菜单（`app/main.py`，根目录 main.py 是薄启动器） |
| 命令行 | `python main.py home --url <链接>` 等 | 子命令：home/like/collection/favorite/batch/set/show/logs/authors |

`core/` 不依赖具体 UI：界面与终端走同一套 `core/` + `adapters/`，
装配差异只在 `build_runtime(extra_contexts=..., extra_observers=...)`。
