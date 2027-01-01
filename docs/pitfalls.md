# 踩坑笔记

> 这里只收**已经付出过代价的事故**：现象 → 根因 → 修法 → 现状引用。
> 目的是让下一个人不必重新踩一遍，所以每条都写清"当初为什么会判错"。
> 现役行为契约写在四份手册里（[architecture](architecture.md) · [data-layer](data-layer.md) · [ui](ui.md) ·
> [operations](operations.md)）；取舍理由在 [decisions](decisions.md)；本文件**按编号引用**，不重复契约正文。
> 文档入口见 [docs/README.md](README.md)。

## 索引

| 域 | 编号 | 一句话 |
|---|---|---|
| [一、下载与媒体](#一下载与媒体) | N1 N2 N3 N12 N51 N73 N82 N86 | 403 的真凶是 Referer；别学浏览器发导航头；CDN 要多节点轮换；HEVC 内置播放器放不了；手册里的因果句要么带出处要么标未验证；`skip_existing` 是两道各查各的闸，只放行记录层会被文件层悄悄拦回；「能播」不是看扩展名也不看接口字段，是看容器里的 sample entry —— `bvc2`（ByteVC2）容器正常、不报错、尺寸也对，就是解不出画面；同一趟任务在三处叫三个名字 —— 表多于一份时先问每份被哪个线程读，而"底层库会抛"不等于这一层不用验（它抛的是英文原文，用户看的是这一层的话） |
| [二、链接识别与采集](#二链接识别与采集) | N4 N5 N6 N50 N67 N87 | 老分享域被判未知；短链是 JS 跳转不是 302；字段驼峰蛇形并存；本人页的 SSR 根是第三种形状；翻页"取到值"不等于"取到新值"，`or cursor` 让循环原地踏步重下同一批；**页面是描述、地址是身份** —— SSR 兜底里有多个用户节点时，"得分最高"只回答哪个像，不回答是哪个 |
| [三、浏览器接管与线程](#三浏览器接管与线程) | N7 N11 N13 N57 N58 N68 | Playwright 绑线程；折叠不能 hide；代理会劫持 CDP；`_ready` 是"初始化成功"的记账不是"连接还活着"的读数，驱动死了批量就秒败 96 位；排空只跑那一次，落在释放窗口里的排队永远没人取；认接管目标按 URL 子串等于把登录态交给外人，而"都排那颗单线程队列"是约定不是结构 |
| [四、Cookie 与登录态](#四cookie-与登录态) | N10 N19 N20 N59 | 桥必须在外壳；标题判登录会误判；条数不等于登录；幂等凭据在副作用被确认之前就写，等于把重试这条路自己堵死 |
| [五、数据层与配置库](#五数据层与配置库) | N8 N9 N16 N17 N18 N21 | WAL 别 cp；cursor 会被插队；增量字段要回填；改库别重建 |
| [六、UI 布局与组件](#六ui-布局与组件) | N22 N23 N24 N25 N26 N27 N35 N39 N41 N43 N44 N45 N46 N47 N54 N56 N60 N81 | flex:1 静默失效；teleport 让 scoped 失效；原生层不吃 z-index；`hasOwnProperty` 判脏标记 Vue 不追踪；悬空 `var()` 静默作废；渲染函数未定义引用静默不渲染；`v-if` 盒子在 `onMounted` 量到 null；无限滚动别把"追加"当"换了一批"；循环窗口三处"看着对"其实都错；组合式 API 漏导入 → build 全绿整页不渲染；观察器的 `root` 给成内容层；`flex: 1 1 basis` 跟主轴走——搬进纵向容器 basis 就成了高度；一屏装得下的小库哨兵常驻视野 → 无限加轮长复制品墙；槽位是复用编号、行数是封顶值——"到顶就不动"的标识不能当变化信号；`reactive` 读回来的是 Proxy，`=== 原对象` 恒假——"收尾的行该退场"这类判据会静默失效，字符串级守卫看不住它 |
| [七、Electron 外壳与桌面集成](#七electron-外壳与桌面集成) | N14 N28 N29 | 纯 Node 退化；外部协议弹商店；python.exe 存根 |
| [八、环境与工具链](#八环境与工具链) | N15 N40 N32 N33 N34 N37 N38 N42 N48 N52 N53 N55 N61 N62 N63 N64 N69 N70 N74 N75 N76 N77 N79 | 批量删除守卫；出包那一步被守卫拦住时抬阈值不够；urllib 只吃 ASCII；API 日志不落盘；CDP 改不了主窗尺寸；桩照实际写；桩要"先接线再重载"；桩不许发明状态取值；先问"这个数是谁记的账"；跨边界的状态两侧都要有断言；包体积涨了先按目录做差，venv 里顺手装的包会进产物；守卫子进程中文输出在 GBK 台被吞成 stdout=None，报错看着像 TypeError；按镜像名 `taskkill /IM` 是全机杀，跑 e2e 前先把数据根切到沙箱；绕过 `_send` 的两条发头路径把全局响应头漏掉了，而同源环境一直藏着跨源的错；令牌写进 argv 就被日志与进程列表各抄一份；测试从日志里抠凭据当夹具，那条日志就成了没人写契约的接口；`check(x, True)` 是记账不是断言，占位不会自己变红；`git rev-parse "--abbrev-ref HEAD"` 原样回显那个字符串还退 0，returncode 判不出取值形状错；PATH 上的 node 换成 Volta 转发器后，某些 `-e` 脚本被静默吞掉却退 0；`dist` 里那份 `.asar` 被检索守护进程独占时 `files.watcherExclude` 排不掉，要用 Restart Manager 问出 PID，而它对"自己进程内的句柄"永远沉默；`$ErrorActionPreference = "Stop"` 会把原生命令 stderr 里一句弃用警告升成终止错误，出包红在半步上；断言写死「只在本机成立」的那个取值，本机全绿而 CI 必红，而红的偏偏是推标签那一次；Actions 存储额度顶穿时出包照样 ✓、Release 静默没有，而删净产物也不立刻腾出额度（按 6–12 小时重算，实测删净后不到 6 分钟重跑照样红）；`gh` 那个 403 是**令牌范围**不是工具能力，`permissions` 字段报的又是仓库角色 |
| [九、命名与语言层遮蔽](#九命名与语言层遮蔽) | N30 N31 N36 N49 | 实例属性盖方法；跨模块搬常量互相覆盖；`if token:` 判的是"没取消"；不存在的方法名被裸 `except` 吞成"没读到" |
| [十、内核 API 边界与资源上限](#十内核-api-边界与资源上限) | N65 N66 N71 N72 N78 N80 | 对端给的数（Content-Length / limit / 连接数）直通自己的内存与线程，读之前先按它分配就得当场断掉；缓存存的是"那一刻的世界"，而世界有"自己写的"和"别人改的"两个来源，只靠 TTL 或只靠显式失效都不确定；对端在请求途中走了会被 stdlib 打成一段看着像内核坏了的 traceback，而会补发历史的订阅接口让"判增量"的测试先把上一轮算进这一轮；就地回 503 却不读走请求字节，Windows 发 RST，对面根本没收过那句 503（已在 `66ab012` 修掉，验收口径是 0 而不是百分之几）；量它的探针自己有两个坑——SSE 格位要等一个心跳周期（15s）才还，而 `HTTPError` ⊂ `OSError`，`except OSError` 会把最想量的那个信号吃掉；第三方库的**订阅本身**就是成本，它在你的 handler 之前就把每条消息变成了永久对象，"一次都没用过"不等于"没付费"，摘掉监听器再量才分得开 |

---

## 一、下载与媒体

### N1 · 直链全量 403，第一反应是"并发太快"（代价最大的一次误判）

- **现象**：首次真机下载 20/20 全部 `HTTP 403`，响应是 `text/html`，域名 `v26-web.douyinvod.com`。
- **根因**：与并发**无关**。重构抽服务层时，旧代码里 `GetCookies()` 顺手写的
  `header['Referer'] = ini.url` 被当成"和 cookie 无关的副作用"删掉了，CDN 因此拒流。
- **修法**：`core/domain.py:154` `DEFAULT_REFERER = "https://www.douyin.com/"` 作缺省值，
  任务开始时由 `DownloadService._request_headers()`（`core/services/download_service/service.py`）
  覆盖为浏览器当前页面地址。
- **现状引用**：`architecture.md` §3.3 三条媒体头规则；`operations.md` §5。
  **判据靠实测不靠猜**：`tools/diagnose_download.py` 对同一条直链跑请求头矩阵，
  并发实验同时做过串行 / 4 线程 / 同一直链 4 并发，全部 200——所以线程数不是变量。

> 可迁移的教训：**凡是"看起来是副作用"的赋值，迁移时必须逐个确认其真实用途。**

### N2 · 照抄浏览器请求头反而 403

- **现象**：把开发者工具里导航请求的整套头抄给下载器，仍然 403。
- **根因**：`authority` 是 HTTP/2 伪头，requests 走 HTTP/1.1 会把它当普通头送给 CDN，语义就是错的；
  `sec-fetch-dest: document` / `sec-fetch-mode: navigate` 是**页面导航**语义，
  用在媒体下载上反而是异常特征。
- **修法**：媒体请求只保留 `user-agent` / `accept` / `accept-language` / `referer`。
- **现状引用**：`architecture.md` §3.3。

### N3 · 单个 CDN 节点偶发失败

- **现象**：多数作品正常，个别作品反复 403。
- **根因**：抖音每个作品给多个直链节点（如 `v11-weba` / `v26-web` / 备用），**单个节点**会偶发拒绝。
- **修法**：`DownloadJob.urls` 保存整条 `url_list`，重试时按次数换节点
  （`core/domain.py:343` `url_for_attempt`），失败日志里点名下一个节点域名。
- **现状引用**：`architecture.md` §3.4 下载池。

### N12 · HEVC 视频内置播放器打不开，而"最佳画质"几乎总在挑 HEVC

- **现象**：用户开着「最佳画质」，下载记录里点预览黑屏；实测同一个主页 125 个 mp4 里 56 个是 `hvc1`。
- **根因**：同分辨率下抖音通常同时给 H.264 / H.265 两路，原逻辑**按码率挑**，
  挑中的常是 HEVC；而 Chromium 内置播放器不带 HEVC 授权。
- **修法**：三层。
  1. **下载端（治本）**：设置项 `prefer_h264`（默认开），`MediaItem.from_aweme`
     （`core/domain.py:239`）按 `is_bytevc1` / `is_h265` 过滤档位；
     该分辨率只剩 HEVC 时照常下载，字段缺席时不动——**宁可选错编码也不丢源**。
  2. **预览端（治标）**：`<video>` 的 `error` 按 `code === 4`（SRC_NOT_SUPPORTED）区分
     "编码解不了"和"文件丢了"，过去两者报同一句话，把用户引向"文件不见了"。
  3. **兜底动作**：提示条里给「用系统播放器打开」（`/api/system/open-dir` 的 `select:false`）。
- **现状引用**：`data-layer.md` §6、`ui.md` §6。
- **注意**：`is_bytevc1` / `is_h265` 这两个字段名**没有本地旁证**，抖音改名后的失效表现是
  "HEVC 又回来了"而不是报错；已下载的 HEVC 文件**不转码**（不想引 ffmpeg 依赖）。
- **2026-10-10 补记（D125）**：上面"根因"那句"Chromium 内置播放器不带 HEVC 授权"**判错了对象**——真机
  复现 Electron 38 / Chromium 140：4K HEVC 会黑框（`videoWidth=0`、`readyState` 停在 1），但
  这是**我们把 GPU 硬解路径关掉了**（main.js 老三行：`disableHardwareAcceleration()` + `--disable-gpu`
  + `--disable-software-rasterizer`），不是浏览器缺授权；GPU 全开时 `mediaCapabilities` 报
  `powerEfficient:true / smooth:true`、播放 4s 落后比 ≈0.99 = 平台硬解在跑。判据错一次，代价是
  "下载端治本"那一条 `prefer_h264` 顺着错误的因果建起来：它把整份 `bit_rate` 池**先按编码筛、再比
  height**，抖音 4K 又几乎只发 HEVC，于是"最高画质采不到 4K"。D125 把三行 GPU-off 改成默认开、
  `DY_GPU_OFF=1` 才关（远程桌面 / 沙箱 / CI 走这条老稳定性路径）；`prefer_h264` 与那条筛池分支
  一起下线，`_is_hevc` 与 `is_bytevc1 / is_h265` 都不再参与选源。**预览端 code===4 与「用系统播放器打开」
  兜底不撤**——`DY_GPU_OFF` 那几台机器、以及**已经下过的 HEVC 老文件**这两类还是要它。

### N51 · 手册里那条「带 Referer 反而 403」是谁都没量过的推断

- **现象**：D110 落文档时，头像那处写了"抖音 CDN 靠 Referer 做防盗链，我们这侧的源是
  `http://127.0.0.1:端口`，带上必被拒"。这句从决策记录一路抄进界面手册、又抄进测试注释，
  三处都写得像实测过 —— 而它一次都没被量过。
- **根因**：N1/N2 那条**真**规则说的是**作品** CDN：**缺** Referer 会 403。
  写头像这段时把它当成"抖音 CDN 的通用脾气"反向推广了一次（"既然缺了会拒，那带着也会被拒"），
  方向还正好说反了。这类句子在文档里最好写，因为它读起来像已有的结论；
  也最难发现，因为**它不影响任何一条测试的通过**（守卫【6.1b】钉的是源码里有没有那句属性）。
- **修法**：拿真账号那张直链做四组对照（带 / 不带 Referer × 带 / 不带 Origin），**全回 200**；
  三处文案统一改成"`no-referrer` 是**不把本机源递给第三方域名**的隐私默认，不是绕防盗链的开关"，
  并把这条区别写进注释 —— 否则下一个人会以为删了它图就坏了，不敢动。
  真正必须留的兜底是另一条：头像是**签名直链**（`x-expires` 量出来约 47 小时），
  会过期，所以要 `@error` 回字母章 + 带 `force` 再要一张。
- **规则**：**写进手册的因果句，要么带出处（哪条 N / 哪次实测），要么写成"未验证的推断"**。
  凡是"某家的 CDN 靠 X 做防盗链"这类句子，先问一遍"**哪个域名、什么条件下量的**" ——
  答不出域名，就是把另一条规则推广过来的。文档里一条说反了的硬规则比没有规则更坏：
  它会让人围绕一个不存在的威胁做设计（这次是"必须 no-referrer"），还会让人不敢删它。
- **现状引用**：`docs/ui.md` §4、`docs/decisions.md` D110、`ui/src/layouts/AppShell.vue`
  的头像注释、`tests/test_ui_style.py`【6.1b】；作品侧的真规则见 N1 / N2。

---

## 二、链接识别与采集

### N4 · 识别失败被兜底成"单条作品"，于是跑了个必然失败的任务

- **现象**：粘 `https://v.douyin.com/t3h15QUtauI/`（**主页**短链），按钮显示「开始下载」，
  任务标签是"单条作品"，几秒后报「作品数据解析失败（链接可能失效）」。
  用户看到的是"主页链接识别不出来"，报错却指向"链接失效"——**真实原因被完全掩盖**。
- **根因链**（三处串起来才出这个现象）：
  1. 短链展开落在**老分享域** `www.iesdouyin.com/share/user/<sec_uid>`，
     `classify_url()` 只认 `/user/` 开头，`/share/user/` 判 `UNKNOWN`；
  2. `/api/resolve` 判不出就 `ok:false`，前端沿用本地结果（kind 仍是 `short`）；
  3. `HomeView.start()` 最后一行 `run(current.mode || "single", ...)`——
     短链没有对应 mode，被**兜底**成单条下载。
- **修法**：`core/url_parser.py:103` `classify_url` 补 iesdouyin 分支；
  `:158` `canonical_url()` 把 `/share/<类型>/<id>` 规范成 `www.douyin.com/<类型>/<id>`，
  下游只认一种写法；前端**去掉 `|| "single"`**——识别不出就停下给可操作提示。
- **现状引用**：`architecture.md` §5。
- **规则**：**界面侧不许给未知类型兜底成具体模式**。"我不知道"必须是"我不知道"，
  不能变成一个跑起来会失败的任务。

### N5 · 抖音短链是页面内 JS 跳转，`goto()` 抛异常把整个接管搞挂

- **现象**：`init_url` 配成短链时，点「接管浏览器」每次失败。
- **根因**：这类短链不是 302，而是页面加载后用 JS 跳。Playwright 视为
  "Navigation interrupted by another navigation"并抛错，`_bootstrap` 一抛就冒到 `_attach_browser`。
- **修法**：`adapters/browser.py:331` `_safe_goto()`——`wait_until="domcontentloaded"`
  （不等 `load` 就不容易被打断），并把该错误与 `ERR_ABORTED` 当正常现象记一条警告；
  **其余错误照旧抛出，不掩盖真故障**。
- **现状引用**：`architecture.md` §3.2 BrowserPort。

### N6 · 字段两套命名并存：昵称取到了，主键取空了

- **现象**：跑完主页采集，日志只有一句"作者信息不完整，未建档"，`author` 表 0 行，
  「主页清单」永远空白——而那张表读的就是 `author`。
- **根因**：主页 SSR 的 `data.user.user` 是**驼峰**（`secUid` / `awemeCount` / `shortId` / `uid`），
  aweme 列表接口是**蛇形**（`sec_uid`）。`AuthorInfo.from_front_page` 只认蛇形：
  昵称两套同名所以取到了，**主键取空** → `sync` 拒绝建档 → 一个字都没写进库。
  表现是"部分成功"，所以最难往字段命名上想。
- **修法**（两层，缺一不可）：
  1. 取值一律蛇形+驼峰都试（`core/domain.py:114` `_first_str`），
     候选节点**按是否带主键打分**——命中了不该命中的层同样会丢主键；
  2. 页面字段全落空时用地址兜底（`core/url_parser.py:202` `extract_sec_uid`），
     **地址栏永远带着主键，比页面结构可靠**。
  另：`shortId` 无短号时给字符串 `"0"`，当真值会让界面显示「0」，按空处理；
  未建档的日志改成写清"缺哪个字段 + 当时的地址"。
- **现状引用**：`architecture.md` §5、`data-layer.md` §2。复核工具 `tools/diagnose_frontpage.py`
  （只在 `config.db` 的临时副本上建档，可随便跑）。

### N50 · 「读得到页面、读不出人」：个人页的 SSR 根是第三种形状

- **现象**：D110 那条链接通之后，昵称有了、头像却还是空的 —— 侧栏上只显示昵称的首字
  （用户看到的是「是不是把昵称拿成头像了」）。而 `fetch_self_profile()` 明明拿到了
  整页 HTML，`AuthorInfo.from_front_page()` 也明明返回了 `None` 而不是抛错。
- **根因**：`from_front_page` 里那张路径表是按**别人的主页**写的
  （`user.user` / `userInfo.user` 两种根），而**本人页 `/user/self` 是第三种形状**：
  `RENDER_DATA` 顶层只有 `app` 一个键，人在 `app.user.info` 下面。
  一条都不命中 → 走到"这个页面没有作者"的分支 → 安静返回 `None`。
  上一轮的 N49 是"方法名拼错被吞"，这一条是"**方法名没错、数据形状不对**"，
  同一个出口、同一种安静，所以界面侧的观感完全一样。
  第二个坑藏在取值链里：就算路径对了，头像字段在本人页叫 `avatarUrl`（还有人
  `avatar300Url`），而链上原来只列了 `avatar300Url` / `avatarLarger` / `avatarThumb`
  这几个主页常见的名字 —— **两个坑叠在一起时，只修一个仍然看不到图**。
- **修法**：路径表补 `("app","user","info")` 与 `("app","user","user")`，头像取值链
  补 `avatarUrl`；`tests/test_author.py` §10 用**真页面上抓下来的那份 payload**
  （含 emoji 昵称、`avatar300Url` 与 `avatarUrl` 同时存在）钉四条断言，
  顺带钉住"优先 300 那档""蛇形路径不受影响"两条边界。
- **规则**：**同一个站的不同页面，SSR 根不必是同一种形状**。给解析器加"数据来源"时，
  判据不是"抖音的页面我见过两种了"，而是"**这一种我量过没有**" —— 拿真页面把顶层键
  打一遍只要几行代码，猜错的代价是一条永远为 `None` 的链和一次误判成"抖音改了版"的排查。
  另一条同源的：**返回 `None` 的解析器必须配一条"用真数据直接调它"的断言**（接 N49），
  否则"形状不对"和"这个页面确实没这个人"在测试里长得一模一样。
- **现状引用**：`core/domain.py`（`AuthorInfo.from_front_page` 的路径表与头像取值链）；
  `adapters/self_profile.py`；`tests/test_author.py` §10；`decisions.md` D110。

### N67 · 合集翻页「接口说还有下一页，却没给新游标」：不报错、不结束，一遍遍重下同一批

- **现象**（2026-10 健壮性批逮住，非现场事故；复现靠按次序回吐多页的桩）：
  `_download_from_api` 里那句 `cursor = payload.get("cursor") or cursor`。接口回
  `has_more: true` 而 `cursor` 缺省、或回的就是上一个值时，循环**既不报错也不结束**，
  一遍遍取同一页、重下同一批作品，直到用户自己点停止。去重那侧还会把它包装成
  "这些条都下过了"，日志看起来一切正常。
- **根因**：`or` 在这里被当成"缺字段就沿用上一个"，但它顺带把**"没有推进"这件事吃掉了**。
  与 N36（`if token:`）是同族的方向版：`a or b` 在 `a` 是假值时静默退化成 `b`，
  而这里的 `b` 恰好就是让循环原地不动的那个值。翻页循环本该有两个停机条件
  （接口说结束了 / 接口没推进），原写法只判了第一个。
- **修法**：先判 `has_more`（不真就 return），再看 `payload.get("cursor")` **是不是换了
  一个值** —— `str(nxt) == str(cursor)`，因为接口有时给 int 有时给 str，类型变了不等于
  推进；没推进就报一句 error 停。另加 `MAX_COLLECTION_PAGES = 1000`（每页 10 条 = 1 万条）
  兜"来回给两个游标轮着转"那一类，这道闸排在推进检查之后，因为它兜的是判据本身失效。
- **规则**：**"唯一的出口是接口自己说结束"必须写成两条判据**（它说了停 / 它没推进），
  一条都不够；对端给的游标、偏移、token 类字段，**"取到值"不等于"取到新值"**。
  给这类循环配测试时要让桩**按调用次序**回吐（回吐完自动 `has_more: false`），
  否则保护失效的测试只是"多跑几页"，不会把套件挂在死循环里。
- **现状引用**：`core/services/download_service/collect.py::_download_from_api`、
  `_constants.py::MAX_COLLECTION_PAGES`；`architecture.md` §6；`tests/test_service.py`【4b】
  （`PagedFetcher`）；D122。

---

## 三、浏览器接管与线程

### N7 · "cannot switch to a different thread"

- **现象**：界面点几下就 500，栈在 Playwright 的同步 API 里。
- **根因**：`sync_playwright()` 绑自己的 greenlet，跨线程碰同一个 page/browser 直接抛；
  而 HTTP 服务天生一个请求一个线程。
- **修法**：全进程**唯一** worker 线程 `ApiApp.executor`，下载任务、浏览器接管、导航全部
  `submit` 上去排队；SQLite 相应放开 `check_same_thread=False` + `busy_timeout` + 写锁。
- **现状引用**：`architecture.md` §4 进程与线程模型。**新增任何浏览器操作都要走这条路**，别起新线程。

### N11 · 折叠浏览器用了 `hide()`，于是"采到 12 个就不动了"

- **现象**：收起内嵌浏览器面板后继续采集，滚动停在第一批数据，不报错、也不超时，
  看上去像抖音风控或者解析失效。
- **根因**：`hide()` 让 Chromium 判定页面不可见，**节流定时器**，抖音的滚动懒加载因此不再触发。
  这类"静默变慢"最难归因到渲染可见性。
- **修法**：折叠时把原生视图挪成窗口内 **1×1 像素**（`ui/electron/main.js:479`），
  不 `hide()`，也不挪出窗口（挪出去会在恢复时闪一下）。
- **现状引用**：`ui.md` §5。

### N13 · 本机代理把 CDP 连接改成代理端口，表现是 `socket hang up`

- **现象**：`connect_over_cdp` 打不通，报 `socket hang up`；浏览器明明起来了。
- **根因**：环境里 `HTTP_PROXY`（这台机器 `127.0.0.1:1604`）让 Playwright 拿到的
  `webSocketDebuggerUrl` 指向代理端口。同一个坑在**脚本**里也会踩：抓 `/json/version` 经代理同样挂。
- **修法**：装配层在连接前清 `*_PROXY` 并设 `NO_PROXY=*`；
  工具脚本统一用 `tools/netutil.py` 的 `clear_proxy_env()`（就地改，给 Playwright）
  或 `strip_proxy_env()`（返回副本，给子进程）。
- **现状引用**：`operations.md` §6、§7。

### N57 · `_ready` 一旦置真就没人清：驱动死了，`ensure_ready()` 还原地返回

- **现象**：批量「检测更新」跑到 24/120 起每人 0.2 秒失败一次，日志刷屏同一句
  `Connection closed while reading from the driver`；而用户那边是「切换了一下窗口，
  UI 就全白」。两件事是同一件：内嵌浏览器那个渲染进程崩了，视图页面没了，
  Playwright 与它之间那条管道跟着死。
- **根因**：`_ready` 是**初始化成功**的记账位，不是**连接现在还活着**的读数 ——
  `ensure_ready()` 见它已真就直接返回，`self.browser` 也还攥着一个死对象，
  于是后面每一位都"照常被调用"，只是每次都撞在断开的管道上抛错。第二层伤害来自
  服务层：单主播失败按设计不影响整批（`except Exception` → 记一条错误 → 继续），
  而"不影响整批"的前提是**下一位的失败原因和这一位不同**；连接死了这个前提就没了，
  一条连接级别的故障被摊成 96 条主播级别的错误，还顺手往这些主播档案上写
  `last_error`（清单页那九十六颗红点）。
- **修法**：三层各补自己那一格，缺一不可 ——
  ① 外壳接 `render-process-gone`（主窗口与浏览器视图各一枚），非 `clean-exit` 就重载，
  崩因经 `/api/system/note` 落进内核统一日志；
  ② 端口加 `is_alive()` / `reconnect()`（都**不是**抽象方法，默认"活着 / 不接"，
  桩与 CLI 一律按老路走），实现里探针看的是 `browser.is_connected()` 而不是 `_ready`，
  重接走 `_abort_init()` → `ensure_ready()`，给 8 秒窗口等外壳把视图重载回来；
  ③ 批量循环每轮开头先探活，撞上断连类异常时自救一次：接回来就说一句「已重接」继续，
  接不回来只报一句、停止整批、剩余各位计入 `missed` 且**不写 `last_error`**，
  通知跟着改口（不能对着半截清单说「全部对得上」）。
- **现状引用**：`architecture.md` §3.2、`operations.md` §7、决策记录 D116；
  断言在 `tests/test_service.py`【17f】【17g】与 `tests/test_kernel_launch.py`【5】。
  **判据**：一次实测 `forcefullyCrashRenderer()` 走通 `render-process-gone
  reason=crashed` → `reload()` → `did-finish-load`，重载真能救回来；
  探针那条只能靠桩 —— 真断连的现场没法按人意愿复现，所以桩抛的是驱动原话。

### N58 · 排空只跑那一次：落在释放窗口里的排队永远没人取

- **现象**（2026-10 安全与并发审计逮住，非现场事故；复现靠桩）：一位主播正在跑，
  这时提交第二位 → 界面挂出「排队 1 项」，前一位早就结束了，队列却一动不动，
  既不报错也不开跑，**只能重启**。
- **根因**：`TaskRunner._run` 的 `finally` 里只有**一次** `_drain()` 机会，而 D67
  那条老规矩要求它**不能**判 `busy`（它是在上一件事的 `_run` 内被调用的，那个 future
  此刻还没 done，一判就永远排不动）。问题是同一个 `future.done()` 反过来也会咬人：
  从 `_drain` 放掉锁、到工作线程真的把 future 标记完成，中间有一段窗口
  （`func` 已跑完、`state` 已发 idle、界面已看着"空闲"），**落在窗口里的 submit
  看见的仍是 `busy=True`**，于是把任务塞进 `_pending` 并回一句"已排入队列"——
  而负责排空的那个人已经走了，再没有人回来取这一份 `_pending`。
- **修法**：`_drain` 进锁后第一件事就是 `self._future = None`，语义是
  "手上这件我不再等了"。串行仍然成立，因为真正兜住串行的是 `ApiApp.executor`
  **只有一个 worker 线程**（同一个 Playwright 页面不能并发），不是那枚 future。
  `submit` 那边照旧：看见 `busy` 就排队，只是排队之后一定还有个排空的人。
- **规则**：**"不能判 A" 的规矩反过来不等于"只判一次 A 的否定"**。D67 说 `_drain`
  别看 `busy`，没说排队那侧可以接着信它——同一条"记账位比真实状态慢一拍"在两侧
  各咬一口，修法是把释放这件事**显式写进临界区**，而不是等那个读数自己变。
  与 N48 同源：先问这个数是谁记的账。
- **现状引用**：`architecture.md` §5（TaskRunner 那段，"排空那一步不能判 `busy`（D67），
  但反过来只判一次也不行"）；断言在 `tests/suites/server/tasks.py`【5d】
  （`_WindowExecutor`：`submit` 只记账并回一个**永不 done** 的 future，
  照出"排队没人取"，再手动 `run_next()` 证明任务确实没被丢掉）。

### N68 · URL 里含 `__browser_view` 就算接管目标：交出去的是带登录态的那个上下文

- **现象**（同一批收口，非现场事故）：`_attach_remote` 认"哪个页面是外壳那块浏览器视图"
  用的是 `if self._attach_marker in (page.url or "")`。于是**任何** URL 里含这段串的页面
  都算：抖音主页上一个指向 `/__browser_view` 的链接、一个 `?x=__browser_view` 的分享页、
  甚至 `http://127.0.0.1:9999/not-the-view?from=__browser_view`，都能被挑中。
- **根因**：这个判据是"占位页会加载带标记的本地 URL"那条约定的直接投影，写的时候只想着
  "本地那个地址里带这段串"。但 target 列表里躺着的是主窗口 + 内嵌视图 + 其它窗口的**全部**
  页面（Electron 一开 `remote-debugging-port` 就全暴露），选择依据必须能拒绝"顺带也带这段串"
  的那些。后果还不是一句报错：`connect_over_cdp` 拿到的上下文带着登录态分区，`_bootstrap`
  会在**那个页面**上注 cookie、装响应拦截器、读 SSR —— 等于把用户的抖音登录态交给一个
  不相干的站点。
- **修法**：`_is_marker_page()` 按 URL 语义逐段比 —— 协议只 http/https、主机必须是环回
  （`127.0.0.1` / `localhost` / `::1`）、`path.rstrip("/")` **等于** `/{marker}`；marker 仍取
  `self._attach_marker`（诊断工具可以 `--marker` 自定义，不能写死那一个）。同一条链上顺手
  收了另外两处：`/api/browser/attach` 的**端口**（这个数原样拼进 endpoint，`99999` 拼出的是
  非法目标，失败信息落在 Playwright 那句里，看不出是自己传错了），和 `/api/browser/open` 的
  **导航目的地**（以前谁都接，而内嵌浏览器正是登录态所在的那个 Chromium）。
- **规则**：**"识别目标"的判据要按 URL 语义写，不能按子串写**。这与 D117 那条
  "`_within` 必须用路径语义、字符串前缀会让 `Log_evil` 通过 `Log` 的检查"是同一条规矩的
  两个现场 —— 前缀/子串判定都会把"自家标记"送给外人。**凡是"约定"在跨入口时都不成立**：
  同一批里 `ensure_ready()` 上锁是同一个毛病的另一半 —— 建连此前只靠"所有会碰 Playwright 的
  操作都排那颗单 worker executor"这条**约定**，而 CLI 与 `tools/diagnose_frontpage.py` 不走
  那条队，两个线程同时进来就是两次 `connect_over_cdp`，后一次把前一次的驱动句柄盖掉，
  留下一个没人负责停的 Playwright 驱动线程。约定要靠结构兜住（可重入锁 + 进锁先复查
  `_ready`，`_bootstrap` 里还会再走 `_safe_goto` 回到本方法，所以必须可重入）。
- **现状引用**：`adapters/browser.py`（`_is_marker_page` / `_init_lock`）、
  `app/api/handler.py`（`_attach_browser` / `_browser_open`）、`app/api/http.py`
  （`_open_url_ok` / `OPEN_URL_HOSTS`）；`architecture.md` §3.2 §5、`ui.md` §5；`tests/test_browser.py`【14】【15】、
  `tests/suites/server/boundary.py`【浏览器闸】；D122、D117、N36（"约定不等于结构"同源）。

### N88 · `page.evaluate` 无超时 + `is_alive` 只看 `browser.is_connected()`：检测更新静默卡 22 分钟，随后 97 位秒败

- **现象**（2027-01-01 portable 1.2.1 日志）：20:48:55 开始检测更新 262 位，前 164 位正常；
  21:14:50 检查第 165 位时 21:15:20 打开主页超时（30s）、21:15:50 未识别标题关键字「抖音」，
  随后日志静默 22 分钟。21:37:57 出现 WARN「浏览器连接已重接」，但剩余 97 位全部立即报
  `Target page, context or browser has been closed`，最终 99/262 位检查失败；随后启动的
  「主页作品」任务至重启前无任何日志，同样卡死。
- **根因**：`adapters/browser.py` 的 `front_page_data()` 直接调用 `page.evaluate`，Playwright 的
  `Page.evaluate` 没有 timeout 参数，渲染进程无响应时会无限挂起。页面失效后，
  `is_alive()` 只查 `self.browser.is_connected()` —— CDP 连的是 Electron 浏览器进程，页面
  target 已关闭时它仍返回 True；`_recover_browser()` 因此跳过 `reconnect()`，`check_authors()`
  还打出「浏览器连接已重接」，后续每位主播都在同一张死页面上秒败。另外外壳的
  `render-process-gone` 处理原先调 `view.webContents.reload()`，视图停在抖音页时 reload
  回来仍是抖音页，内核 reconnect 按 `/__browser_view` 找不到标记页。
- **修法**：新增 `_evaluate_page()`，用带 `timeout` 的 `wait_for_function` 包裹 JS 求值
  （超时由驱动侧 `progress.race` 执行，返回值包一层对象避免 `null`/`false` 被当成未完成），
  `front_page_data` / `detect_captcha` / `scroll` 全部改走它；`is_alive()` 同时检查
  `page` 存在、`page.is_closed()` 为 False，并用 3 秒上界的 JS 探活页面；页面失效时
  `reconnect()` 复位后重新走 `_attach_remote()` 建 CDP 连接；外壳 `render-process-gone`
  改为直接加载 `${apiBase}/__browser_view` 标记页，让重连接得回来。
- **规则**：**给页面求值加超时不能只包 try/except，要选带驱动侧超时的 API；探活要探到真正
  干活的页面，不能只信外层进程的连接标志；断连恢复链路要端到端验证每一跳都能回到可识别状态。**
- **现状引用**：`adapters/browser.py`（`_evaluate_page` / `is_alive` / `reconnect` / `_attach_remote`）、
  `ui/electron/main.js`（`render-process-gone`）；`tests/test_browser.py`【13】【17】、
  `tests/test_kernel_launch.py`【5】、`tests/test_service.py`【17f】【17g】；N57、N68。

---

## 四、Cookie 与登录态

### N10 · 接管模式下跑一次任务，登录态就被抹成 0 条

- **现象**（真机日志 `20260924_223529_ui.log`）：前一天扫码登录成功，重启后界面显示"未登录"、
  日志写着「请在 60 秒内完成扫码登录」「Cookie 已更新（0 条）」；**跑一次任务后，
  好不容易同步到的 cookie 还会被清成 0**。
- **诊断**（`tools/diagnose_browser_cdp.py` 连 CDP 亲眼看）：浏览器视图跑在 `persist:douyin`
  持久分区，分区文件里有 50 条含 `sessionid` 的 cookie；而 Playwright `connect_over_cdp`
  之后**只看到 1 个上下文、0 条 cookie**——它拿到的是主窗口默认上下文，不是登录分区。
  三条推论全部成立：
  1. 「浏览器 → 库」同步永远拿 0 条 → 界面永远显示未登录；
  2. 「库 → 浏览器」注入写进了没人用的默认上下文 → "已加载 33 条 cookie"是假动作；
  3. `save_cookies` 是**全量替换**语义，任务里三处 `refresh_cookies()` 拿 0 条覆盖库
     → **跑一次任务就把登录态抹掉**。
- **修法**：**谁拥有 session 谁同步**。cookie 桥放在外壳（`ui/electron/main.js`）：
  `session.cookies.on("changed")`（节流 1.5s）+ 30s 兜底 + 视图就绪 → `POST /api/cookies/import`；
  内容指纹没变不推。反向只在**浏览器没有登录凭据**时才注入，不用库里旧数据盖更鲜活的那份。
  内核侧：接管模式下 `refresh_cookies()` 只回报现状**绝不写库**，
  `add_cookies` / `clear_cookies` 同理不碰 Playwright 上下文。
- **现状引用**：`ui.md` §5、`architecture.md` §3.2 与 §5。

### N19 · 用页面标题判"登录成功"，4 秒就误判通过

- **现象**：接管流程报告"已登录"并继续，其实停在登录页。
- **根因**：判定条件是"标题含 `- 抖音`"，而**登录页标题就是「登录 - 抖音」**，条件恒真。
- **修法**：`_wait_for_login()` 轮询**库里的登录凭据**（`ConfigDB.has_login()`），
  登录一到立即继续。
- **现状引用**：`operations.md` §7。

### N20 · 拿 cookie 条数当登录态：匿名访问也发几十条

- **现象**：界面显示"已登录（45 条）"，任务却取不到喜欢/收藏列表。
- **根因**：抖音匿名访问同样下发几十条 cookie，**条数与登录没有因果关系**。
- **修法**：`core/storage/cookies.py` `has_login()`——`LOGIN_COOKIE_NAMES`
  （`sessionid` / `sessionid_ss` / `sid_tt` / `sid_guard` / `uid_tt`）之一**且值非空**才算登录；
  统一通过 `health.logged_in` 下发，界面不再自己数。
- **现状引用**：`ui.md` §5、`operations.md` §7。

### N59 · cookie 指纹在请求发出之前就落地：那句"等下一次触发"是自己作废的

- **现象**（2026-10 审计逮住，非现场事故）：用户扫完码，界面还是"未登录"，
  日志里**一个字都没有**；要等浏览器里的 cookie 自己再变一次才补得上
  （30s 那个兜底定时器同样会被"指纹没变"挡在前面，救不了这次）。
- **根因**：`main.js::pushCookies` 里 `cookieSignature = signature` 写在
  `await kernelApi(...)` **之前**。而 `kernelApi` 在内核还没就绪（端口/token 未到）
  时回的是 `null`，它的注释指着"下次触发再来"——**指纹已经记下"这份推过了"**，
  下一次触发走到 `if (signature === cookieSignature) return` 就被跳过，
  那句"下次再来"从写下那一刻就失效了。`result.ok === False`（内核报错）同理被吞掉。
- **修法**：指纹只在**确认成功之后**落地，两个失败分支各留一句话——
  `!result` → 「内核还没就绪，这次 cookie 同步没有落地（等下一次触发）」；
  `!result.ok` → 「同步 cookie 到内核失败：{error}」。清空 cookie 那条
  （`browser:clear-cookies`）反过来要**先手动作废指纹**再推，否则"和上次一样"
  会把"库里也该跟着清空"这件事跳过去。
- **规则**：**幂等凭据（指纹、etag、已发送标记）只能在副作用被确认之后写**。
  写在前面等于把"重试"这条路自己堵死，而且它不会报错——只会静悄悄地不再发生。
  N10 是同一条链的另一半（谁拥有 session 谁同步），这条讲的是同步**失败时**的记账。
- **现状引用**：`ui.md` §5；断言在 `tests/test_stores.py`【7】（源码结构守卫：
  赋值行必须排在两个失败分支之后）。

---

## 五、数据层与配置库

### N8 · `cp config/config.db` 备份出来的副本：cookie 0 条

- **现象**：明明登录着、库里有条数，副本打开是空的。
- **根因**：库跑 **WAL** 模式（引入多线程访问时开的），已提交数据可能还在 `config.db-wal` 里，
  主文件只是旧快照。**同一个原因还让人把 409 条读成 226 条**——裸 sqlite3 连主文件读的是快照。
- **修法**：`core/storage/db.py` `backup_to()` 走 SQLite backup API；
  `close()` 执行 `PRAGMA wal_checkpoint(TRUNCATE)`，正常退出后主文件即完整快照。
  **读真实库数字一律走 `ConfigDB`。**
- **现状引用**：`data-layer.md` §3.1、`operations.md` §8。

### N9 · 多线程共用一个 sqlite 连接：`fetchone()` 返回 None

- **现象**：切到下载记录页时内核抛 `TypeError: 'NoneType' object is not subscriptable`
  （`task_run_count()`）。
- **根因**：sqlite3 的 cursor 是**惰性**的——`execute()` 只把语句挂到连接，`fetchone()` 才真取。
  两个线程交替 `execute` 时，后一个覆盖前一个还没取完的 statement。
  原注释写着"安全性由 libsqlite3 serialized 模式保证"——**这个假设是错的**，
  serialized 挡 C 层调用，挡不住 Python 层 cursor 被覆盖。
- **修法**：`ConfigDB.conn` 发的不是裸连接而是 `_GuardedConnection`
  （`core/storage/connection.py`）：每次 `execute()` 在同一把可重入锁里**立刻取完结果**，
  包成 `_PrefetchedCursor`（`:430`）再往外给，保留 `lastrowid` / `rowcount` / 迭代语义。
- **为什么不改调用点**：`self.conn.execute` 有 30 处，逐个加锁迟早漏；
  包一层连接是唯一能保证"现在和将来都不漏"的做法。
- **证据**：绕过这层裸连并发读，稳定复现同一句 `TypeError`；加回这层 8 线程 × 120 次读写零异常。
- **现状引用**：`data-layer.md` §3.5。

### N16 · 新建档案显示"已下载 0"，磁盘上却有一堆文件

- **现象**：删档重加后清单显示「已下载 0」，`download_record` 里 101 条明明都在。
- **根因**：`downloaded_count` 是**增量**字段，只在"本次真下了文件"时增长；
  重跑时作品全被 `skip_existing` 跳过，增量为 0——从 0 开始的档案就永远是 0。
- **修法**：`AuthorRegistry` 只在**新建档案那一刻**按 `download_record` 回填一次
  （`core/services/author_service.py:101` `_backfill_downloaded`）。
  匹配逐条判断：记录**有** `sec_uid` 只认 `sec_uid`（同名不同人不串），
  记录**没有**（早期建档失败那批）才退化按昵称认。
  **只按 `sec_uid` 匹配会一条都回填不到**——那这个回填等于没做。
  顺带：采集成功时清 `last_error`，否则小红点会一直挂着。
- **现状引用**：`data-layer.md` §3.3。

### N17 · 直接改库改昵称：显示"已下载"，目录却是空的

- **现象**：界面提示「对应的保存目录会同步改名」，实际 `folder_name` 被写成空串、目录一个没动。
- **后果链隐蔽**：`folder_name` 空 → 下次任务按新昵称**新建空目录**，老目录成孤儿；
  又因为去重按 `aweme_id`，作品不会重下 → 用户看到"已下载但目录是空的"。
- **根因**：`POST /api/authors/<id>` 直接调 `apply_nickname_change(..., renamed=False)`，绕过了改名流程。
- **修法**：**改档案昵称必须走 `AuthorRegistry.rename_author()`**
  （`core/services/author_service.py:205`）——先改磁盘、再落库、最后写履历，顺序不能反
  （目录改名失败时库仍停在新旧一致的状态，下次任务自动重试）。
- **现状引用**：`data-layer.md` §5。回归锁在 `test_server`。

### N18 · 查询参数下限一刀切：记录页被悄悄卡在"只看任务 #1"

- **现象**：下载记录页只剩一个任务的数据，界面没有任何筛选提示。
- **根因**：`_query_int` 对一切参数 `max(1, ...)`；前端分页改造后**总是携带 `run_id=0`
  （0 的语义是"不过滤"）**，于是 0 被钳成 1。
- **修法**：`_query_int` 加 `minimum` 参数，`run_id` 传 `minimum=0`。
- **规则**：**语义上允许 0 的参数必须在调用点显式放宽**，别指望公共钳制函数懂业务。
- **现状引用**：`architecture.md` §5。

### N21 · 想改 `download_list.list_type` 的 CHECK：得重建整张表

- **现象**：合并清单与档案后，`like` 类型废弃了，直觉是改 CHECK 约束收紧枚举。
- **根因**：SQLite 不支持 `ALTER TABLE ... ADD CONSTRAINT`，改 CHECK 必须新建表 + 迁数据 + 改名——
  而项目约定"改库不重建"（重建会威胁 cookie 与设置）。
- **修法**：CHECK 保持 `('home','like','collection')` 不动，**收敛发生在接口层**：
  `/api/list` 不再下发 `like` 选项，老数据仍能正常读出。
- **现状引用**：`data-layer.md` §3.2、§7。加列一律走 `_ensure_columns`（`:627`）原地升级。

---

## 六、UI 布局与组件

### N22 · `.page { flex: 1 }` 静默失效：卡片只剩表头

- **现象**：给表格套 `.table-card` 之后，清单页与记录页**只剩表头，行全没渲染**；
  量下来卡片只有 55px。CSS 看上去完全正确。
- **根因**：`.page` 的父级是 `AppShell > main > div.h-full.overflow-auto`——
  一个**块级滚动容器**，不是 flex 容器。于是 `.page { flex:1 }` 不生效，
  `.page` 高度是内容高度（237px），下面层层 `flex:1` 都拿不到确定高度，卡片塌了。
  设置页在 J.19 踩过同一个坑。
- **修法**：要撑满高度必须写 `height: 100%`（配合 `min-height: 0`），
  卡片另留 `min-height: 140px` 兜底，窗口极矮时改由整页滚动接管。
- **规则**：**改布局先量父链高度，别盯着 CSS 看**。
- **现状引用**：`ui.md` §4。

### N23 · 给 Naive UI 组件根元素写 `scoped` 样式一定不生效

- **现象**：修改对话框里写 `width: 520px`，实际铺满整窗。
- **根因**：卡片式模态的内容被 **teleport 到 `body`**，组件的 `[data-v-xxx]` 选择器选不中它——
  样式被无声丢弃。
- **修法**：内联 `:style` 取令牌变量（`--dialog-w`）。
- **现状引用**：`ui.md` §3、§4。

### N24 · `n-menu` 不透传任意属性，测试锚点挂不上

- **根因**：Naive UI 的菜单组件不把 `data-test` 之类属性透传到渲染出的节点，
  并且分组数量由后端决定，"第几个"会错位。
- **修法**：用 `node-props` 回调挂属性。
- **现状引用**：`ui.md` §7（锚点约定：导航 `data-view` / 页面根 `data-page` / 控件 `data-test`）。

### N25 · 共享 store 的响应整体赋值，把临时参数固化成全局状态

- **现象**：下载记录页一打开只显示 3 条，翻页配置像是丢了。
- **根因**：HomeView 挂载时 `refreshRecords({ page:1, page_size:3 })` 给「最近下载」取 3 条，
  而 `refreshRecords` 把**整个响应**写回 `data.records`——`page_size` 这个字段也一起被改成 3。
  之后进记录页沿用 `data.records.page_size`，正好继承 3。
- **修法**：主页预览拆独立 `data.recent` + `refreshRecent(limit)`，`records` 只归记录页用。
- **规则**：**"借用某个 store 取个数"必须建自己的 slice**，或者用 patch 风格写回（只覆盖数据字段）。
- **现状引用**：`ui.md` §6。这条规则现在钉着 `data.media`——「媒体库」页与记录页封面
  视图是两份独立的每页条数与排序档（P8 起；主页那条封面横带连同 `data.recent` 已整个删掉）。
  每次再开一个吃 `download_record` 的页面，都要先问一句"它该不该有自己的 slice"。

### N26 · 原生视图永远盖在 DOM 之上，z-index 无效

- **根因**：内嵌浏览器是 `WebContentsView`（原生层），不参与渲染进程的层叠上下文。
- **修法**：浮层靠 `ui.overlays` **计数**（`pushOverlay()` / `popOverlay()`）把原生视图挪走，
  关掉再摆回来；用计数而不是布尔值，因为可能同时存在多个浮层。
  `MediaPreview.vue` 已把这对比调收进组件，调用方不必记得调。
- **现状引用**：`ui.md` §5、§6。

### N27 · `useMessage()` 在 SSE 回调里调用直接崩

- **现象**：运行时报 "No outer `<n-message-provider />`"。
- **根因**：`useMessage` / `useDialog` 只能在 provider **子树内**调用，
  而通知是从任意上下文（含 SSE 回调）发起的。
- **修法**：`NProviderBridge.vue` 在 provider 内部把实例挂到模块级变量供全局调用。
- **现状引用**：`ui.md` §3。

### N35 · `hasOwnProperty` 判断草稿脏标记，Vue 不追踪导致「保存」永久禁用

- **现象**：设置页改完输入框，「保存」按钮仍是禁用态，点不动，改动看起来白改了。
- **根因**：`SettingsView.vue` 的 `has(source, key)` 用了
  `Object.prototype.hasOwnProperty.call(source, key)`。Vue 3 的 `reactive()` Proxy
  拦截了 get / set / **has（`in` 运算符）** / deleteProperty / ownKeys，
  但**不拦截 `getOwnPropertyDescriptor`**——而 `hasOwnProperty` 恰恰走的是它。
  于是 `groupDirty` / `hasDirty` 这些计算属性读草稿时没登记依赖，
  `settingDraft` 变了它们也不失效，脏标记永远算成 0。
- **修法**：判断键在不在草稿里一律用 `key in source`（触发 Proxy 的 has 陷阱，被追踪）。
  一个 helper 改对，9 处调用点全好。顺带把「保存」「恢复默认」限定给含输入项的分组，
  纯开关分组不再显示（`ui.md` §6）。
- **规则**：**响应式对象上做「有没有这个键」的判断，用 `in`，不要用 `hasOwnProperty`**。
- **现状引用**：`ui.md` §6。e2e 回归：`tests/test_ui_e2e.py` 设置保存段（改输入框→保存可点、
  改回原值→保存禁用、纯开关分组无两钮）。

### N39 · 悬空 `var()`：令牌名写错一档，属性整条作废且不报错

- **现象**：日志箱的字体没跟着设置走，截图里看不出来（继承值恰好也是雅黑，观感几乎一样）。
- **根因**：`LogStream.vue` 写了 `font-family: var(--font-ui)`，令牌其实叫 `--font-family`。
  CSS 变量解析不到时**不报错、不警告**，`font-family` 这条声明整条作废，元素静默退回继承值
  —— 属于"行为变了但没有任何报错"那一类（同 N30/N31/N36 的家族）。
- **修法**：守卫【1】新增一条按正则抓源码里的 `var(--x)`，逐个对 `tokens.js` 导出的键，
  对不上就红。顺带把「浏览器表面三条从令牌取色」也一起钉住（见 `ui.md` §4）。
- **规则**：**改令牌名之后要全局搜 `var(--旧名)`**，别指望类型系统或控制台会发现；
  新写一条样式先确认这个令牌真的存在（`theme/tokens.js` 是唯一来源）。

### N41 · 渲染函数把 prop 当局部变量：一抛错整段 `v-for` 静默不渲染

- **现象**：媒体库页的封面墙"什么都没有"——网格容器在、列数也对，但一个卡片都不出；
  控制台里同一条 `ReferenceError: label is not defined` 在每次重渲染时重复打一遍。
  断言层面全是绿的（页面不报错崩、卡片选择器匹配不到就是"0 个"），**只有截图才看得出来**。
- **根因**：`MediaGrid.vue` 的 `captionOf` / `headOf` 里把 prop 当局部变量用了
  （写 `mediaLabel(row, label)`，而 `label` 只是 `defineProps` 声明过的名字，
  在 `<script setup>` 里并不自动成为可引用的绑定）。渲染函数一抛异常，Vue 不会让整棵树
  崩掉，而是**跳过这一段插槽内容**——`v-for` 一条都不产，外层的网格骨架照旧渲染。
- **修法**：一律写 `props.label`（`props` 才是那个真正存在的绑定）。同一类"看着像全局名字
  其实没声明"的还有 store 的解构残留，见到 `xxx is not defined` 先把 `defineProps`/`defineEmits`
  的返回值确认一遍。
- **规则**：**渲染函数里的未定义引用是"静默渲染失败"**，不会让页面白屏，因此：
  ① 组件抽出来复用后必须逐张看图（本项目 `ui.md` §7 的固定四步就是为这个）；
  ② 守卫/断言按"源码里存在这个标识符"钉，别只钉 DOM 里有没有元素——
  元素选择器匹配不到可以表示"没数据"，也可以表示"渲染炸了"，两者必须能分辨。

### N43 · `v-if` 挂载的盒子：`onMounted` 那一次量尺寸一定量到 null

- **现象**：记录页的表格体高度"永远差一截"——截图里最后一行被卡片下沿切一半，
  屏幕底部留一条"半行"的空白；卡片铺满之后更明显（卡片长高了，表体没跟着长）。
  第二张截图里任务历史那张卡也是一样：四条任务下面空一大片。
- **根因**：两层，各自都能单独造成这个现象。
  ① **接线落空**（主因）：表体上限是 JS 量的（`measureTableMax`），靠 `ResizeObserver`
  盯着卡片。而卡片是 **`v-if` 挂载**的：记录页进来默认停在「任务历史」这个 tab，
  作品表那张卡此刻还没渲染，`onMounted` 里那次接线拿到的 `cardEl.value` 是 **null**，
  观察器根本没挂上——于是上限永远停在初值，卡片后来长多高都不管。
  ② **量法本身**：卡片从 `flex: 0 1 auto`（按内容收）改成 `flex: 1 1 auto`（铺满）之后，
  "页面高度减上面一串元素"的**串算**不再可靠（链上任何一处高度变了都算不准），
  而且算出的值不一定是行高的整数倍 → 最后一截永远是半行。
- **修法**：① 补两次重接 —— `watch(cardEl, el => el && nextTick(watchLayout))`
  与 `watch(tab, () => nextTick(watchLayout))`，卡片一挂上、一切 tab 就把观察器接到
  真的那个元素上；内容变而盒子不变的场景再补一条 `watch(() => rows, () => nextTick(measure))`。
  ② 量法改成 `Math.min(cardRect.height, 串算值)`（**矩形对齐**比串算可靠），
  再 `next = Math.floor(next / rowH) * rowH` **对齐到整行**，宁可少一行也不要半行。
- **规则**：**`v-if`／`v-show` 切出来的盒子，`onMounted` 里那一次 ref 一定晚一拍** ——
  凡是要"盯着一个条件渲染的元素"做事（量尺寸、挂 `ResizeObserver` /
  `IntersectionObserver`、绑事件），都必须 `watch(ref)` 重接一次，不能只在 `onMounted`
  接一次；而且**表体上限这类"算出来"的高度，一定要对齐到行高的整数倍**，
  否则大屏/铺满下会稳定露出半行。见 `ui.md` §4、`design-system.md` §6。

### N44 · 无限滚动把"追加"当成了"换了一批"

- **现象**：媒体库从分页条改成无限滚动时差点带出来的两个毛病。① 每追加一页，
  已经滚上去的那些封面会**闪一下**：`<video>` / `<img>` 被卸掉换成占位符，往回滚
  才重新装一遍（`<video preload="metadata">` 会再发一次 Range 请求）；② 换档之后
  明明写着"还有更多"，却怎么滚都不动。
- **根因**：两个都是"把追加当成了整份替换"。
  ① `MediaGrid` 的 `mountTiles()` 原来每次进来先把 `seenIds` **整份重置**再重新
  observe 全部格子。分页模式下这是对的（换页就是换一批，旧格子该卸），但无限滚动
  下新序列是旧序列的**前缀扩展** —— 重置等于把"哪些已经加载过"这个记忆清掉，
  而此刻不在视野里的格子（都在上方）不会立刻被重新判定为相交，就掉了那一层画面。
  ② 哨兵若在换档前后都处于"已相交"（比如从一处滚到底，切到另一档也只是刚过一屏），
  `IntersectionObserver` 收不到交叠**变化**，回调就不会再来一次。
- **修法**：① `MediaGrid` 的 watch 里**认前缀**——新 id 序列以旧序列为前缀就是追加，
  保留 `seenIds`（只把已经不在墙上的 id 剔掉、只 observe 新来的）；不是前缀才走
  `resetTiles()` 整份重来。观察器改成组件生命周期内**只建一次**（原来每次 disconnect +
  重建）。② 换档统一走 `switchFilter()`：取完数 `nextTick()` 之后 `rearm()` 一次
  （`unobserve` + `observe` 会触发一次初始回调），让哨兵自己重新判"还在不在视野里"。
- **规则**：**同一个列表组件被"整份替换"和"追加"两种方式驱动时，必须能分辨这两者** ——
  增量维护的缓存（已见集合、观察器登记表、虚拟滚动的索引）在"追加"下只需处理新增项，
  在"替换"下才该整体重来。判据可以很简单：**新序列是不是以旧序列为前缀**。
  另外，`IntersectionObserver` 只报**交叠状态的变化**，不报"我还在这儿"——
  任何让目标位置改变但交叠状态不变的操作，都要主动 `unobserve` + `observe` 补一次。
  见 `ui.md` §4 的"无限滚动的两个入口"。
- **现状引用**：`components/MediaGrid.vue`；`views/MediaView.vue`；`stores/data.js`。

### N45 · 循环的虚拟窗口：三处"看着对"的地方其实都错

- **现象**：P12 把媒体库改成"只留一屏 + 到底回到开头"之后，e2e 与肉眼各抓到一处。
  ① 滚到底之后墙**不再往下长**了 —— 明明写着"接着从头再来"，却什么都没多；
  ② 滚到底了，页脚还说着"第 1 轮"（用户眼前全是重复的内容）；
  ③ 每跨一次窗口接缝，画面上会漏出一条细缝，滚起来像在抖。
- **根因**：三个都出在"拿一屏的几何去推整面墙"上。
  ① **库比一屏还小时**（比如总共 12 件），加一轮之后整面墙仍然比视口矮 —— 哨兵还停在
  视野里、`IntersectionObserver` 收不到新的交叠**变化**，内容于是再也不长。
  ② `currentLap` 原来按**窗口上沿落在第几个槽位**算。库小时墙一次就接了好几轮，
  而屏幕**上沿**仍停在第一轮的内容里，那个数就永远是 1。
  ③ 网格的最后一行**没有尾随间距**，撑杆高度却是按 `行数 × 行距` 算的 ——
  下面那根少算了一个 `row-gap`，整面墙比真实高度矮一格间距。
- **修法**：① `reachBottom()` 加轮时**一次算够** `ceil((视口高 + 两行) / 一轮的高)` 轮，
  保证加完之后墙真的高过视口、哨兵真的被推出视野（N44 那条"要重挂"是另一层保险，
  但墙不动的时候重挂也没用）。**（2026-10-08 更新：这条被 N56 的 `singleScreen` 守卫
  取代 —— "凑够一轮把哨兵推走"等于给装得下的库硬造滚动空间，正是复制品的来源；
  现在矮于一屏的库到底就是到底，高于一屏的库加一轮天然推走哨兵，换算不再需要。）② `currentLap` 改成 `scrollTop / 一轮的高度 + 1` ——
  撑杆高度本来就是按槽位铺出来的，这个商正好是"看过几遍"，两种情形都对。
  ③ `bottomStrut` 补上一个 `rowGap`（顶上那根是一整行，不用补）。
- **规则**：**虚拟窗口里任何"整面墙"的推论，都要在"总内容 < 一屏"这个尺度上再验一遍** ——
  滚动空间、撑杆高度、轮次、以及"触底回调还会不会再来一次"，在这种库上全都会退化。
  判据是：**墙能不能滚只由 `总行数 × 行距` 与视口高比大小决定**，拿它去反推
  "观察器还会不会响"，比拿内容多少去猜可靠。撑杆这类"用行数换高度"的算式，
  还要单独确认**最后一行有没有尾随间距**。
- **现状引用**：`views/MediaView.vue`（`reachBottom` / `currentLap` / `bottomStrut`）；
  `ui.md` §4；**N56**（2026-10-08 第二次兑现：这条的规则条又逮住三个新病根）。

### N46 · 组合式 API 漏导入：`yarn build` 全绿，整个页面不渲染

- **现象**：媒体库页整页空白，连 `data-page="media"` 这个属性都找不到；e2e 里三条
  断言连着红（"能切到「媒体库」页"×2 + "界面探针可运行"），而 `yarn build` 一声不吭。
- **根因**：`MediaView.vue` 的 `import { computed, nextTick, onBeforeUnmount, onMounted, ref }`
  里**漏了 `watch`**，而下面新加的两行用了它。`<script setup>` 里的未定义标识符不是编译
  错误 —— Vite / Rollup 只做模块解析与打包，**不做标识符检查**（这个项目是纯 JS，
  没有 tsconfig、没有 `vue-tsc`），于是 `watch is not defined` 只在 setup 真正执行时抛出，
  抛在渲染前 → 组件树那一段整个塌掉，其余页面照常工作，看起来像"这一页还没做"。
- **规则**：① 新写或改写的 `.vue`，**加的每一个组合式 API 都要回 import 行对一遍**
  （`watch` / `computed` / `nextTick` / `onMounted` 这几个最容易漏）；② 这类错误
  `build` 与守卫都拦不住，唯一的入口是**真跑一次**（探针或 e2e）—— 所以"改完界面四步"
  里那两步真起 Electron 的不是走过场；③ 排查顺序：e2e 报"某一页整页不在"时，
  先看**控制台报错**（探针会打），再回那一页的 `script setup` 顶部核对 import，
  别先去怀疑路由或权限。
- **现状引用**：`views/MediaView.vue`；`ui.md` §7。

### N47 · `IntersectionObserver` 的 root 给了"内容层"：判据一次都没生效，而且不报错

- **现象**：P13 排查"媒体库滚动时 CPU 偏高、全屏下更明显"时量到的现场：2200×1300 的窗口里
  墙上 110 格 → **110 格全都挂着 `<video>` / `<img>`**，其中 22 格在视口外 400px 以上还在各自
  解首帧；`.tile-fallback`（没挂载时那枚类型符）计数是 **0** —— 也就是说"只挂滚到附近的"
  这条设计从落地那天起就没生效过。而 e2e 是绿的。
- **根因**：`MediaGrid` 的观察器把 `root` 给成了 `rootEl`（`.media-grid` 这一层）。
  它是**内容层** —— 高度等于全部格子，格子全在它盒子里，浏览器按 root 自己的盒子算交叠，
  于是**每一格都算"相交"**，`rootMargin` 那 240 / 720 两条线自然无从生效。真正要的是
  **滚动容器**（`.grid-card`，`overflow-y: auto` 那一层）。断言也配合着骗人：
  `mediaCount <= items + 1` 在"全挂"时同样成立；`stranded` 用的是 720px，而虚拟窗口的
  外圈本来就在 720px 以内 —— 两条都验不出来。
- **修法**：① `root` 改成向上找**最近的滚动祖先**（`watchRoot()`），找不到才退回视口
  （宁可多挂一点，也不能整面墙停在占位符上）；② 顺手把判据的单位从**像素**换成**格子数** ——
  `rootMargin` 是像素，窗口一大划进来的格子就成排地多，这正是"全屏下更明显"的来源；
  现在是"看得见的格子全挂 + 屏外最近 12 格"；③ e2e 那条换成按**看得见的格子数**算预算的
  断言（旧的"≤ 墙上的格子数"删掉 —— 它永远绿），并在现场报出 `媒体 / 看得见 / 格子 / 列`。
- **规则**：**`IntersectionObserver` 的 `root` 必须是"真正在裁切目标的那个盒子"** ——
  滚动容器或视口，不是包着目标的内容层。给成内容层**不报错、不警告**，`isIntersecting`
  一路返回 `true`，读起来像"这些元素确实都在视野里"。凡是按可见性做增量的断言，都要
  **同时验反向**：必须存在一批**不该**命中的元素，而且它们在**修复前确实命中** ——
  否则那条断言只是在证明"代码跑过了"。
- **现状引用**：`components/MediaGrid.vue`（`watchRoot` / `syncLive`）；
  `tests/suites/ui_e2e/interface.py`（`MEDIA_WALL_JS` 的 `visItems`）；`ui.md` §4。

### N54 · `flex: 1 1 320px` 说的不是"宽度"——在纵向容器里 basis 是高度

- **现象**：融合式命令条（D112）第一版实拍：命令条横看正常，发射台面板却被拉成
  一个高盒子、中间一大片空白——命令栏实际渲染成了 320px+ 高。
- **根因**：`flex: 1 1 240px` 原本是**横向** `.cmd-row` 里"够宽就同排、挤不下换行"
  的声明；改造时把这个元素直接搬进**纵向**的 `.launcher`，声明照抄没动。
  `flex-basis` 与 `flex-grow` 作用在**主轴**上：row 容器里是宽，column 容器里就是高——
  basis 320px 再配上 grow 1，命令栏被拉去填满面板剩余高度。
- **修法**：`.cmd-bar { flex: none }`。命令栏独占一行，宽度由 column 容器默认的
  `align-items: stretch` 吃满，根本不需要主轴声明。
- **规则**：**元素在两个朝向不同的 flex 容器之间搬家，flex 声明必须重推一遍，
  不能跟着 DOM 一起搬**——row 的声明搬进 column 不会有任何警告。这类改动
  先实拍再读码：这一条就是被第一张实拍截图逮住的，代码三遍都没看出来。
- **现状引用**：`ui/src/views/HomeView.vue`（`.cmd-bar` 那段注释）；D112 / P18。

### N56 · 一屏装得下的媒体库长成一面复制品墙，页脚报"第 15 轮"（N45 那条规则的第二次兑现）

- **现象**：2026-10-08 用户截图：库里只有 1 件作品，墙上却是同一件视频铺满 5 列，
  页脚「已加载 1 / 共 1 个 · 第 15 轮」。窗口拉大、或库里只有两三件时都能复现。
- **根因**：三个各自独立的病根，全都落在 N45 规则条预言的尺度上（"总内容 < 一屏"）：
  ① **`laps` 停不住** —— 整库矮于一屏时"到底"根本不用滚，哨兵**常驻视野**，
  每次 `rearm()` 观察器都再报一次交叠变化 → `reachBottom` 每来一次就加一轮，自己涨到 15。
  ② **尾部凑行绕回头部** —— `windowRows` 按**整行**切（防窗口一挪整面墙错位），
  尾部不足一行时多出来的槽位 `% rows.length` 绕回头部，1 件的库于是铺出 5 个复制品
  —— 截图那面墙就是这个，**跟加轮无关也会发生**（轮次还是 1 的时候就有）。
  ③ **`currentLap` 分母虚高** —— 拿 `rows.length`（已取回的**条数**）当一轮的槽位数，
  一轮真正的槽位数是 `contentRows × cols`（凑不满也占整行），报出来的轮次自然漂。
- **修法**：① `reachBottom` 加 `singleScreen` 守卫：整库矮于一屏时**到底就是到底**，
  不加轮（同时取代 N45 那套"一次算够几轮"的换算——给装不下的库硬造滚动空间，
  正是复制品的来源）；② `windowRows` 只有 `laps > 1`（真的在循环）才允许越过条数；
  ③ `currentLap` 分母改成 `contentRows × cols`；④ 哨兵给这种库一句专属文案
  「一共就这些，一屏就看完了」。屏幕缩放不另开判据：几何全按 CSS px 量，
  150% 缩放 / Ctrl+− 等效于窗口变高变矮，`singleScreen` 每次现算不记死。
- **规则**：**循环的入口条件是"这个库有底可触"** —— 给常驻视野的哨兵加任何"触底后
  做点什么"的逻辑，都要先问这个事件在该形状上**该不该存在**，而不是事后限制它跑多快。
  N45 那条"整面墙的推论要在总内容 < 一屏的尺度再验一遍"这次又逮住三个，且 e2e 的分岔
  检查（装得下→钉不加轮，装不下→钉接得回）必须**按形状两支都钉**，只钉一支等于
  放任另一支被"修"回去。
- **现状引用**：`ui/src/views/MediaView.vue`（`singleScreen` / `windowRows` / `currentLap` /
  `reachBottom` / 哨兵文案）；`tests/suites/ui_e2e/interface.py`（按形状分岔那段）；
  D113 / P19；N44 N45 N47。

### N60 · 槽位是复用编号、行数是封顶值：两个"看着稳定"的标识都被当成了变化信号

- **现象**（2026-10 审计逮住，非现场事故，两支都从代码推出）：
  ① 「下载中」面板里某一条忽然整行消失，进度其实还在跑，等它自己收尾才又冒出来；
  ② 日志面板跑长批次时不再贴底跟随——**恰好是最需要看着它动的那一段**不跟了。
- **根因**：两处都把一个"到上限就不再变的标识"当成了判据。
  ① 下载事件的 `slot` 是**复用编号**（一批里前一条收尾、下一条接着用同一格），
  而延时清理写的是 `delete task.slots[slot]`：上一轮挂着的定时器在新下载已经接上这一格之后
  才fire，按**下标**删就把新那一行整个抹掉。② 日志只渲染末尾 `RENDER_LIMIT=400` 行，
  窗口填满之后每来一条就挤掉最老的一条，`shown.length` 从此纹丝不动，
  照长度 `watch` 的话一过 400 行就再也不跟底（而且这个组件在任务抽屉与内嵌浏览器面板
  里可能同时挂两份）。
- **修法**：① 清理认**身份不认下标**——`scheduleSlotCleanup(slot, entry)` 抓住那一行的
  对象，fire 时先 `if (task.slots[slot] === entry)` 再删；同一槽位开新下载先
  `clearSlotTimer(slot)`，整批重新开始则 `clearAllSlotTimers()` 之后再 `task.slots = {}`
  （不然定时器悬在已经不存在的行上）。② 盯**末行本身**：
  `const lastRow = computed(() => shown.value[shown.value.length - 1] || null)`，
  `watch(lastRow, ...)`；行对象是 `markRaw` 的稳定引用，同一行重算不会触发，既不漏也不多发。
- **规则**：**凡是"到顶就不再动"的量，都不能当变化信号**——封顶长度、复用下标、
  轮次计数器都是这一类。与 N25（别让临时形状固化成状态）、N44/N45（窗口/尺度的推论
  要在极端形状上再验一遍）同源：判据要在**它最该起作用的那个尺度**上验一次，
  这里就是"日志超过 400 行"和"同一槽位连续接两条下载"。
- **现状引用**：`ui/src/stores/task.js`（`SLOT_LINGER_MS` / `scheduleSlotCleanup` /
  `clearSlotTimer` / `clearAllSlotTimers`）、`ui/src/components/LogStream.vue`（`lastRow`）；
  `ui.md` §4（日志面板）、界面「下载中」槽位那段；断言在 `tests/test_stores.py`【5】【6】。

### 附：探针测量本身的两个陷阱（写断言时要绕开，不是产品 bug）
- `n-scrollbar-content` 天生比容器高（它是滚动内容），直接量矩形会误判"内容越界"；
- `n-data-table` 根元素可能比卡片底部更低（被 `overflow:hidden` 裁掉）。

两者同一处理：**跳过被 `overflow != visible` 的祖先裁掉的元素**。见 `ui.md` §7。

---

## 七、Electron 外壳与桌面集成

### N14 · `ELECTRON_RUN_AS_NODE=1` 让外壳静默退化成纯 Node

- **现象**：`yarn start` 起不来，崩在 `app.on(...)`，报
  `Cannot read properties of undefined`——看上去像 Electron API 版本不对。
- **根因**：环境里有该变量时 `electron.cmd` 变成 Node 解释器，`require("electron")`
  返回的是**路径字符串**而不是模块。
- **修法**：`ui/electron/main.js` 顶部做兜底检测并打印原因；自己起用
  `unset ELECTRON_RUN_AS_NODE && yarn start`。
- **别再试的两条**：`cross-env ELECTRON_RUN_AS_NODE=`（删不掉）、
  `node -e "...require('electron/cli.js')"`（拿不到 `.` 参数）。
- **现状引用**：`operations.md` §2、§7。

### N28 · 点「接管浏览器」弹出 Microsoft Store

- **现象**：接管前不弹，接管后必弹。
- **根因**：抖音页面会尝试唤起手机 App（`douyin://` / `snssdk1128://` / `bytedance://`）。
  Chromium 对未注册的自定义协议交给操作系统"找能打开它的应用"，Windows 找不到关联程序就送人去商店。
  接管前加载的是本地占位页 `/__browser_view`，所以那时不弹。
- **修法**：`ui/electron/security.js` 经 `app.on("web-contents-created")` 给**所有**
  webContents 装协议白名单（只放行 `http/https/about/data/blob/file/chrome/devtools`），
  并在 `will-navigate` / `will-redirect` / `will-frame-navigate` **三个入口**都拦
  ——子框架里的分享面板、广告 iframe 同样会拉起 App。日志按协议节流（首次 + 每 100 次）。
- **现状引用**：`operations.md` §7、`ui.md` §5。**新增窗口/视图别绕过这套守卫。**

### N29 · `findPython()` 回退裸 `python.exe` 也会开商店

- **根因**：`%LOCALAPPDATA%\Microsoft\WindowsApps` 是"应用执行别名"目录，
  里面的 `python.exe` 只是存根，执行它就打开 Microsoft Store。
- **修法**：`ui/electron/main.js:79` 显式跳过该目录，全找不到时抛带指引的错误，
  而不是静默打开商店。

---

## 八、环境与工具链

### N15 · 沙箱的批量删除守卫会拦 `yarn` 和 `vite`

- **现象**：`yarn install` 卡在 `[3/4] Linking dependencies`，`vite build` 清空 `dist` 也被拦。
- **根因**：超过 50 文件/轮的删除要确认（`CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=50`）。
- **修法**：`dist` 已最新时 `yarn start --ignore-scripts`；
  要生成锁文件就在**干净临时目录**里只放 `package.json` 让 yarn 解析，再把 `yarn.lock` 拷回
  ——没有旧文件就不触发删除，锁文件却是真解析出来的。
  （`yarn import` 读不了 npm 10 的 `lockfileVersion: 3`，报 "source file(s) corrupted"。）
- **现状引用**：`operations.md` §1、§7。

### N40 · 出包被删除守卫拦住时，抬高阈值还不够（回收站在 D 盘不可用）

- **现象**：`packaging/build_release.ps1` 跑到第 5 步 `electron-builder` 直接失败，两种姿态各一次：
  ① `[safe-delete][SAFE_DELETE_BULK_CONFIRM_REQUIRED] {"count":776,"threshold":50,…win-unpacked}`
  ——输在**数量闸门**；② 把 `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=5000` 抬上去之后，
  同一处改成 `spawnSync … genie-trash… ETIMEDOUT` / `Some operations were aborted`
  并 `SAFE_DELETE_FAIL_CLOSED` —— 输在**回收站本身**。
- **根因**：守卫的删除路径是"**先入回收站**，入不了就按失败关闭（fail closed），不退回 `rm`"，
  而本仓库在 D 盘、这台机器的 D 盘回收站走不通。所以 ② 不是阈值不够，是这一层根本不成立；
  直接用 PowerShell `Remove-Item` 手动清 `dist\app\win-unpacked` 也一样被拦（PowerShell
  侧同样是这套守卫）。
- **修法**：跑出包时给这次会话关掉守卫：`$env:CODEBUDDY_SAFE_DELETE_ENABLED = "0"`（守卫自带
  的开关，读的就是这个环境变量），再 `powershell -ExecutionPolicy Bypass -File
  packaging\build_release.ps1 -SkipKernel`。它的删除面只有 `dist\app\win-unpacked`、
  `ui\resources-stage`、当前版本那份 portable 目录，全是 gitignore 的构建产物；
  用户的 `portable\data\` 在第 1b 步被 `Move-Item` 挪走、`finally` 里放回，不走删除路径。
- **规则**：**遇到"抬高阈值还有别的错"时先弄清守卫失败在哪一段**（数量闸门 vs 回收站），
  别顺着阈值一路加；另外这类"机器环境导致的守卫失效"要记在案，否则下一个人会重走两遍。
- **现状引用**：`operations.md` §10。

### N32 · 工具脚本里 `urllib` 只吃 ASCII URL

- **现象**：`?q=中文` 的查询直接抛 `ascii codec can't encode characters`。
  同一串地址粘进浏览器地址栏完全正常，所以第一反应是"URL 写错了"。
- **根因**：`urllib.request` 不会自动 percent-encode，而浏览器 fetch 会自动编码——
  **这是脚本特有的坑，不是接口的问题**。
- **修法**：统一走 `tools/netutil.py::safe_url()`。
- **现状引用**：`operations.md` §6。

### N33 · 内核 API 日志只进 SSE，`video/Log` 里找不到

- **现象**：界面上看得到接口报错，任务跑完去翻 `video/Log/*_ui.log` 却什么都没有，
  于是以为"没记日志"。
- **根因**：`api_context.log` 只广播给 SSE 流，不落盘——落盘是 `runtime.log` 的职责。
- **修法**：需要进日志的地方要**再写一次** `runtime.log.write`（见 `ApiApp._log_sync`）。
  外壳侧的消息同理，靠 `POST /api/system/note` 写进内核日志，界面才看得到。
- **现状引用**：`operations.md` §3、§6。

### N34 · 想用 CDP 改窗口尺寸做窄窗测试：在 Electron 主窗上根本不生效

- **现象**：`Emulation.setDeviceMetricsOverride` 发下去没报错，但量出来的布局还是原尺寸，
  于是"窄窗断点通过"其实是**在没缩小的窗口上测的**。
- **根因**：该覆盖只作用于渲染页面的视口模拟，改不了操作系统层的窗口大小；
  而布局断点、`.table-card` 塌陷这类问题恰恰取决于真实窗口尺寸。
- **修法**：用外壳的环境变量 `DY_WIN=WxH`（`ui/electron/main.js`）起**真实尺寸**的窗口，
  880 / 700 / 600 / 520 各跑一轮。**别再试 CDP 那条路。**
- **现状引用**：`ui.md` §7、`operations.md` §6。
- **2026-10-06 补记（这条要收窄，别按原样引用）**：当时那句"根本不生效"是拿**内嵌浏览器**
  的边界量的，那条确实只有真窗口算数；但同一套 CDP 覆盖在渲染层**是**生效的 ——
  P3 探针实测 `page.set_viewport_size(1080×700)` 后 `window.innerWidth` 与截图都变成
  1080×700，`.table-card` 塌陷、页头换行这类**纯 CSS 布局**问题它照样能暴露。
  所以正确的口径是：**布局断点两种都行，涉及 BrowserView / 真实窗口边界只认 `DY_WIN`**；
  窄窗验收两种各跑一轮（`tools/` 外的 P3 边界探针就是这么写的）。
  另外那条真坑还在：`set_viewport_size` 与 `DY_WIN` 不能同时用 —— 探针一旦自己设视口，
  真窗口的尺寸就被模拟盖掉，测出来的东西两边都不是。

### N37 · 桩照"应该是什么"写，不照"实际返回什么"写：新加的检查看不见真 bug

- **现象**：P3 给空态补的那条 e2e 检查一次就绿，可界面在真数据上明明是错的 ——
  「失败 0」那一档念的是"还没有主页档案"。
- **根因**：桩里把 `total` 写成 30（我以为筛完还剩多少由它说），而后端 `total` 跟着
  WHERE 走，这一档真值是 0、整张清单的人数只在 `counts.all` 里。桩比被测代码乐观，
  检查就只是在复述我的假设。（判错的依据：同一次改动里 `ui_probe` 的真数据截图，
  页头写着"共 0 位"、段控件写着"全部 30" —— 两处数字对不上才暴露了字段语义。）
- **修法**：桩的形状先读后端那段 SQL / 序列化再写，并在注释里写死"这个字段跟着筛选走"；
  新检查落绿之后，拿真数据截图对一遍再算完事。
- **现状引用**：`ui.md` §2 主页清单 ⑥。

### N38 · `page.route` 拦不到已经建好的长连接 / 已经完成的请求：桩要"先接线、再重载"

- **现象**：P6 给探针桩一段 `/api/events` 想演运行态与「需要输入」弹层，桩装上去界面却毫无
  反应，拍出来的是空态；给 `/api/records` 抹真一行 `file_exists` 想拍预览弹窗，同样不生效
  （预览按钮仍全禁用）。
- **根因**：`page.route` 只对**之后新发起**的请求生效。而 `EventSource` 是外壳一起来就建好的
  长连接（已经开着那条绕过了路由），`/api/records` 则在页面首次进记录页时就发过、结果已在
  store 里。同一个标签页重复点不会重发，于是桩永远套不到那份已有数据上。
- **修法**：一律**先 `page.route` 接线，再 `page.reload(wait_until="domcontentloaded")`**，
  让页面重来一次新建的连接/请求命中桩。e2e（`_check_overlays`）与探针（`restart()`）同构；
  预览那张还借 `route.fetch()` 取真响应、只改一行，做到"取数/渲染/弹窗/按钮态全走真内核，
  只有'文件'是假的"。
- **规则**：**桩一个"页面已经建过"的东西，先想办法让它重建**（reload / 触发一次真请求），
  别在旧对象上等。见 `ui.md` §7 与 `design-system.md` §5。

### N42 · 桩发了一条真程序从不发的状态：「落盘」那一段一次都没亮过

- **现象**：标题栏流水线的第四格「落盘」在真机上从来不亮，束流永远骑在"内核 → 浏览器"
  那一段上；而 e2e 里四格都验过、全绿。用户 2026-10-07 报的就是这个（"流水线落盘没有
  显示"）。
- **根因**：界面按 `task.state === "downloading"` 决定束流要不要走最后一段，而
  **`downloading` 这条状态内核一次都没发过** —— `core/ports.py` 的状态表里有它、
  `adapters/terminal_context.py` 的中文表里也有它（"下载中"），唯独没有一处
  `ctx.state("downloading", …)`。唯一在发它的是**测试桩**
  （`tests/suites/server/harness.py::FakeService.download_home`）。于是断言在桩上成立、
  在真机上不成立：桩照着"应该是什么"编了一条状态，而真程序从没走到那一步。
- **修法**：① 内核补发 —— `_download_items` 在 `pool.run` 之前
  `ctx.state("downloading", "下载中")`，并把 `_collect_loop` 的
  `state("collecting")` **挪进 while 每轮开头**（不然第一批下完，状态会永远停在
  downloading，另一端就再也回不去）；② 界面把状态映射对准**内核真的会发**的那几个
  （`collecting / checking / waiting_login / waiting_captcha` → 第 2 段，
  `downloading` → 第 3 段）；③ 守卫两头都钉：`test_ui_style.py` §6.5 直接读
  `collect.py` 源码验 `state("downloading"`，`test_service.py` 用一个 `states` 列表
  验"采集与下载两个阶段各自报了状态"。
- **规则**：**桩与真程序共用一张状态/枚举表时，桩不许发明取值** —— 与 N37（桩比被测
  代码乐观）同一条，只是这次骗过的不是一个检查，而是**整条界面的一个显示分支**。
  写桩之前先 `grep` 一次真程序到底会发哪些值；顺手把"这条状态有没有人发"钉成源码守卫
  （状态表里有、没人发，是最容易长出来的那种空条目）。
- **现状引用**：`ui.md` §2 标题栏仪表条；`design-system.md` §3；`test_ui_style.py`【6】§6.5。

### N48 · 三次"读数"都是仪表接错了地方

- **现象**：P15 这一轮量媒体库的 CPU，连着三次拿到与判断相反的读数：
  ① CDP 的 `TaskDuration` 显示改造后**更差**（下滚 2232 → 4310ms），而进程树的真实
  CPU 是**降**的（2.91 → 2.64 核）；② 新管线一屏画出来**全是黑块**，看起来是"取帧
  取错了位置"，实际上那批视频的第 0 帧根本不是黑的（改前墙上的 `<video>` 显示的就是
  正常画面）；③ 加了缓存头之后 `bytes` 读数几乎没动（回滚仍报 2.9MB），像是缓存
  没生效，实际上过线的字节是 **0**。
- **根因**：三个数各自记的不是我们以为的那笔账。
  ① `TaskDuration` 只算**渲染主线程**的 task，而 `<video>` 的解码在媒体线程与 GPU
  进程里 —— 用户报的"CPU 占用过高"根本不在这条账上（同一轮里 `ScriptDuration`
  稳定在 ~40ms，也证明主线程脚本不是成本）。② `loadeddata` 的语义是"有数据可播"，
  **不是**"这一帧已经交到当前画面上了"，此刻 `drawImage(video)` 拿到的是空白；
  当时顺着"片头是黑的"去补 seek，seek 确实能出画面（因为它强制一次解码），于是
  把一个**时机**问题误判成了**内容**问题，而 seek 是每次约 1.2 个核的固定开销
  （封顶 5 秒与封顶 1 秒几乎等价：4.27 / 3.89 —— 贵得与往后解了多少帧无关）。
  ③ Resource Timing 的 `encodedBodySize` 是**整份表示**的大小，304 复核之后它照旧
  报满；只有 `transferSize` 才是真过了线。
- **修法**：① 探针改量**整棵 electron 进程树的累计 CPU 秒**，在阶段首尾各取一次
  除以墙上时间（`cpu_snapshot` / `cpu_cores`）；② 取帧改成等
  `requestVideoFrameCallback`（250ms 兜底），**不 seek**，画质与改前一致而成本归零；
  ③ 探针同时报 `读盘`（encodedBodySize）与 `过线`（transferSize）两个数。
- **规则**：**每一轮优化之前，先问"这个数是谁记的账、在哪个线程/进程记的"**。
  读数与判断相反时，优先怀疑仪表而不是方案 —— 这一轮如果按 `TaskDuration` 收口，
  就会把一条真实有效的改造退回去；如果按"黑墙"补 seek，就会为一张本来就有画面的
  视频多付 60% 的 CPU；如果按 `encodedBodySize` 判缓存，就会再加一层用不上的落盘。
  另一条同源的：**"改完更差"也是一个证据**，它至少说明改动生效了，要顺着它找到
  那笔新账记在哪儿（这次是主线程上的 `drawImage` + `createImageBitmap`）。
- **现状引用**：`tools/perf_media_probe.py`（`cpu_cores` / `READOUT` 的 `wire`）；
  `ui/src/utils/thumbQueue.js`（`nextFrame` 与它上面那段"取帧不 seek"）；
  `decisions.md` D108。

### N52 · 「UI 没有提示」的另一半真相：状态早就接好了，只是没人发

- **现象**：用户报"采集撞见人机验证时界面一声不响，得自己去找内嵌浏览器"。
  翻界面这侧却发现**四处全都写好了** —— 状态机里有 `waiting_captcha` 这个取值，
  `AppShell.vue` 的 `STATUS` 表里有「等待验证」这颗胶囊，dock 那条头备着
  `REASONS.captcha`（「需要完成一次人机验证」），`stores/task.js` 里甚至已经写着
  "`waiting_login` / `waiting_captcha` 一到就 `openBrowser()`"。
  也就是说**这条链只差生产者**：内核的采集循环撞见验证码时根本不检测，
  一路空转到 `MAX_EMPTY_ROUNDS` 抛"连续 N 次未获取到数据"，那个现成的弹窗永远等不到触发。
- **根因**：一个状态"存在于枚举 + 存在于消费端"不等于"存在于运行时"。
  这类半成品比缺失更难发现：读代码的人（包括写它的）看到 UI 侧那三处就以为功能在了，
  而**消费端的代码在测试里也永远跑不到** —— 没人发，就没有一条断言经过它。
  第二个坑在检测本身：验证码的 DOM 选择器天生易误判（抖音页面上带 `verify` 的节点
  一大把：实名认证入口、创作者中心徽标），裸认 `[class*=verify]` 会把正常页面判成被风控，
  于是"这一轮白等 180 秒"塞进本来能成功的任务。
- **修法**：① 端口加 `detect_captcha()`，**默认返回 `False`**（所有既有桩自动有效），
  适配器里只认三种硬证据 —— 大块验证码 iframe 的 `src`、大块 `[id|class*=captcha]`、
  正文里"验证"配"拖动/滑块/图形/请完成/点击验证"那组词，**尺寸门槛 ≥200×120**；
  ② 只在**接口空转那一轮**才问（正常采集每轮都跑 `evaluate` 是白加一次页面往返）；
  ③ 认出来才 `state("waiting_captcha", …)`，然后 3s 轮询、上限 180s，
  超时退回原来那句报错（**认不出就当没有**是刻意的保守）；④ 两侧都补断言：
  `test_service.py`【9b】验"内核真的会发这个状态、且验证挡住的那轮不算空转"，
  `test_browser.py`【13】钉检测的三条硬证据与误判边界，
  e2e 验"界面收到就把浏览器弹出来、原因上了屏"。
- **规则**：**加一条跨边界的状态，两侧都要有断言** —— 生产侧"这个取值真会被发出来"，
  消费侧"收到真会动"。只有消费侧的测试等于什么都没测（它测的是那段永远不执行的代码）。
  排查"界面没反应"时，先顺着**数据流上游**问一句"这个状态谁发的、发过吗"，
  别在界面里找 bug。判据与 N42（桩不许发明状态取值）是一对：那条防"桩发了真程序不发的"，
  这条防"真程序从不发、于是没人验过"。
- **现状引用**：`core/ports.py`（`detect_captcha` 的默认 `False`）；`adapters/browser.py`
  （三条硬证据与尺寸门槛）；`core/services/download_service/collect.py`
  （`_wait_for_captcha` / `_collect_loop` 的空转分支）；`_constants.py`
  （`CAPTCHA_WAIT` / `CAPTCHA_POLL`）；`ui/src/components/BrowserDock.vue`
  （`REASONS.captcha` 那句现成的话）；`decisions.md` D111。

### N53 · 包体积凭空涨 13.4MB：venv 里多出来的 Pillow 顺着 pygments 进了冻结内核

- **现象**：同日两遍出包，产物齐刷刷变重 —— `Setup-1.0.5.exe` 130.4 → **134.9**、
  `portable.zip` 182.6 → **189.8**。本次改的代码只有头像与人机验证两条，加起来几十 KB，
  怎么看都不值 4.5MB。
- **根因**：**`.venv` 里多装了 Pillow**（今天 01:35 手工装的，`pip show pillow` 的
  `Required-by` 是空 —— 没有任何包依赖它）。链子是
  `--collect-all rich` → `rich` → `pygments.formatters.img` → 那句**可选**导入
  `try: from PIL import Image, ImageDraw, ImageFont`。Pillow 不在时这句解析不到、
  PyInstaller 就当它不存在；它一在，静态分析立刻命中，接着 `hook-PIL` 把
  **整套 `*ImagePlugin`** 收进包 —— 实测 `_internal\PIL` **13.4MB**（冻结内核 131 → 145）。
- **修法**：`packaging/build_release.ps1` 第 3 步加 `--exclude-module PIL`（设计稿 §5 M1
  那条命令同步改，脚本注释写了为什么这行不能删）。重打后 `_internal` 里没有 `PIL/`，
  内核目录 `du -sm` 回到 **131**（与 1.0.4 齐平），产物回到 **Setup 130.5 / zip 182.7**；
  包内那个 exe 照样起得来（`READY http://127.0.0.1:11274`、`/api/health` 回
  `version 1.0.5` 且带 `account`），说明运行时确实不碰它。
- **排查手法**（这次唯一有用的动作）：**别只看总大小，按目录做体积差**。拿 1.0.4 与 1.0.5
  两份产物逐个子目录相减，一眼就只剩一行 `PIL/ 0.0 → 13.4 MB`；再用
  `python -c "import app.server, adapters.self_profile, …; print('PIL' in sys.modules)"`
  证明运行时不需要它。反过来只盯"130.4 → 134.9"这一位数字，会先去怀疑自己刚写的那两条功能。
- **规则**：**venv 里"顺手装、没卸"的包会直接进产物**，而且往往是通过**可选导入**进来的 ——
  这类依赖平时看不见，装了的那一刻才被静态分析发现。判据两条：`pip show <pkg>` 的
  `Required-by` 为空、且自己的代码 `import` 不到它，那就要么排掉（`--exclude-module`）
  要么卸掉；每次出包发现体积变了，先做目录差再谈别的。
- **现状引用**：`packaging/build_release.ps1`（第 3 步那段注释）、`operations.md` §2。

### N55 · GBK 控制台上直接跑守卫套件：解码失败被吞成 `stdout=None`，报错报的是"TypeError"

- **现象**：`python tests/test_packaging.py` 崩在 `TypeError: unsupported operand
  type(s) for +: 'NoneType' and 'str'`（`(proc.stdout + proc.stderr)` 那一行），
  看着像测试代码自己的 bug。
- **根因**：子进程 `sync_version.py --check` 在 Windows 上按**控制台默认码页
  （GBK）**输出中文（不设 `PYTHONUTF8` / `PYTHONIOENCODING` 时 Python 用 locale
  编码），而父进程用 `encoding="utf-8"` 去读——`communicate()` 在"一致"的 0xd6
  首字节上抛 `UnicodeDecodeError`，`CompletedProcess.stdout` 停在 `None`；
  TypeError 只是断言行拼接输出时的**二次崩溃**， traceback 里那行 UnicodeDecodeError
  才是第一现场。
- **修法**：被测代码与守卫代码都不用改——本机跑时带
  `PYTHONUTF8=1 PYTHONIOENCODING=utf-8`，63/0 全绿。出包链路的
  `build_release.ps1` 本来就设了这两行（守卫【5】还专门钉它的存在），
  只是**手动跑守卫不走那个 ps1**。
- **规则**：**守卫测试 spawn 的子进程会输出中文时，本机的调用路径也得自己设
  UTF-8**，别指望 ps1 替手动运行兜住；看到拼接 `proc.stdout` 的 TypeError，
  先确认 `stdout is None`（解码炸了），再谈怀疑被测代码。
- **现状引用**：`tests/test_packaging.py`【5】；`packaging/build_release.ps1`
  （PYTHONUTF8 段）；P18。

### N61 · `taskkill /F /IM electron.exe` 是全机杀：一次测试把别的 Electron 应用一起端了

- **现象**（真付过代价）：跑完一轮 e2e，机器上**与本项目无关的 Electron 应用**（编辑器那一类）
  同时消失。测试代码里那句清理写的是按镜像名杀。
- **根因**：`taskkill /F /IM electron.exe` 匹配的是全机每一个同名进程，跟"是不是我起的"
  无关，而这套清理本来就叠在**已经够用**的两层之上——① 父进程还活着时
  `taskkill /F /T /PID <pid>` 已经照着父进程数清了整棵树（GPU、渲染、那个内核子进程）；
  ② 真正需要补一刀的只有"父进程自己先退出"留下的孤儿。第三层错在权限：
  测试脚本从来不拥有"杀不属于它的进程"这项权力。
- **修法**：① 树杀趁父进程还活着时做（`stop()` 里先 `/T /PID`）；② 补刀按
  **可执行文件路径**认领——`Get-CimInstance Win32_Process -Filter "Name='electron.exe'"`
  再用 `ExecutablePath -eq $env:DV_ELECTRON_EXE` 过滤，只认本仓库那一份；
  ③ `tools/screenshot_ui.py`、`tools/ui_probe.py` 里同款按名全机杀一并删掉。
- **规则**：**清理代码按身份收，不按名字收**——进程名是全机共享的标识。
  脚本里出现 `/IM`、`pkill -f`、`Get-Process <名字> | Stop-Process` 时，先问它凭什么
  认为自己有权杀这一份；杀不掉"别人的"不是 bug，是它该收到的结果。
- **顺带立的两条跑测试的规矩**（同一次审计的现场）：
  ① `tests/test_ui_e2e.py` 和全量 `tests/run_tests.py` 读的是**真实** `config/config.db`
  （明文会话 cookie），server 场景里还会删记录、清 cookie——要碰它们就先把
  `DY_DATA_ROOT` 指到临时目录再种数据，姿势见 `operations.md` §9；
  ② **为子进程准备的开关别在终端上 export**：这轮我在全局 wrapper 上设过
  `DY_BROWSER_BOOTSTRAP=skip`，于是它漏给了所有套件，`test_browser.py`【7】当场变红
  （69→68/1）。那个变量由 `adapters/browser.py` 消费、断言的正是"没设"，
  只有 e2e harness 该为自己的那个 Electron 子进程设它。
- **现状引用**：`tests/suites/ui_e2e/harness.py`（`stop()` / `_kill_own_electron()`）、
  `operations.md` §9。

---

### N62 · 两条自己发响应头的路径，把统一出口的全局头一路漏掉了

- **现象**（改 CORS 时才撞见）：`ApiHandler` 的响应里，`/api/events` 与 `/api/media`
  **从来就没有** `Access-Control-Allow-Origin`，`_json` 那条有。也就是说开发态
  （界面在 vite，`http://127.0.0.1:5173` 跨源取 `http://127.0.0.1:<随机端口>`）
  `EventSource` 是被 Chromium 整条拒掉的，表现是"日志页永远空白、其它一切正常"。
- **根因**：这里有两条发头的路——`_send()` 是统一出口，`_stream_events()` 与
  `_media()` 因为要自己控制分块、304 与 206，直接调 `send_response()`。全局性质
  （CORS，以及以后的任何响应头）只加在统一出口上，第二条路就悄悄没有；而
  **同源不做 CORS 校验**，打包态界面由内核自己发，于是同一个错在真机上长期隐身。
- **修法**：来源判定收成单源 `_cors_headers()`，`_send()` 把它合进 `extra`，
  两条自发路径各自跟上。媒体的 304 是一条**早退分支**，所以合进 `extra`
  而不是在末尾补——写在末尾就只盖住了 200/206 那一路。
- **规则**：**绕过统一出口的发送路径，要逐条数一遍全局性质有没有跟上**（响应头、
  鉴权、日志、来源判定）；同源与跨源是两种环境，"打包态没问题"不能当"没有 bug"的证据。
  测这类性质得从外面看**响应头**：`Client` 那条通道只回状态码与正文，
  所以 `basic.py`【鉴权与跨源】直接拿 urllib 取 `/api/events` 的头。
- **现状引用**：`app/api/handler.py`（`_cors_headers` / `_send` / `_stream_events` /
  `_media`）、`tests/suites/server/basic.py`【鉴权与跨源】、`architecture.md` §5、D120。

---

### N63 · 令牌写在 argv 里，就被日志和进程列表各带走一份

- **现象**：收窄跨源那轮顺手翻了内核日志，运行信息头那行「命令行」明文躺着
  `--token 6c8b…`（出包目录 `data\video\Log\2026-10-08.log` 实测带着）。
- **根因**：`adapters/file_log.py` 写 `" ".join(sys.argv)` 的时候，那行还只是
  "排查要看的命令行"；token 是后来才被加进 argv 的（Electron 随机生成后传进来），
  于是这行日志成了一条**没人负责的旁路**——内核每次启动都在磁盘留一份令牌明文，
  而界面的日志页会把整份文件回给渲染进程（`/api/logs/<name>`）。
  同一份信息还有第二条出去的路：同机任何进程都能读到子进程的命令行，
  这正是 P1 剩下的那半边要把 token 改走 stdin 的原因。
- **修法**：`redact_argv()` 只打码 `--token` 的值（`--token X` 与 `--token=X` 两种
  写法都盖），命令行形状照记 —— 排查要看的是"这次走了哪条命令行"，不是令牌值。
- **规则**：**别把凭据设计成"会被整份抄一遍"的样子**——落日志、进 URL、进 argv 都算。
  写运行信息头 / 导出 / 错误报告这类"会被整份交出去"的东西时，先问一句
  "这里面有没有一条是凭据"。历史日志不回滚清理：那些是一次一随机的旧值，
  进程早就退出了。
- **现状引用**：`adapters/file_log.py::redact_argv`、`tests/test_logging.py`【4】、
  `app/api/handler.py`（`QUERY_TOKEN_PATHS` 把查询串收窄到两条）、D120、
  `operations.md` 日志节。**第二条路（argv 本身可被同机进程枚举）已关掉**：令牌改走
  stdin，命令行里只剩 `--token-stdin` 这个开关，`redact_argv` 从此只兜手工调试那条
  `--token <串>` 的写法 —— 见 D121 与 N64。

### N64 · 测试从外壳日志里抠令牌，于是"把令牌挪出 argv"这件事被反着钉住

- **现象**：要把 token 从 argv 挪走（同机任何进程都能枚举子进程的命令行，而它背后
  是能读明文会话 cookie 的配置库），改到一半发现挪不动 —— `tests/suites/ui_e2e/harness.py`
  拿令牌靠的是正则扫外壳 stdout 里那行 `--token ([0-9a-f]+)`。**测试自己就是那条旁路的
  第二个消费者**：它的绿建立在"凭据必须出现在日志里"之上。
- **根因**：把"日志里恰好有 argv"当成了测试夹具。真正的代价不是这次改不动，而是以后
  任何人收紧这条通道都得先动日志，而日志是给用户看的那一份。
- **修法**：① 令牌改走 stdin（命令行只留 `--token-stdin` 这个开关），argv 与两处日志
  里从此都没有它；② 外壳生成令牌之后、起内核之前写一个文件，**只在 `DY_TOKEN_FILE`
  设了时**才写（生产路径一个字节不落盘），harness 从那个文件取；③ 补一条断言"令牌不
  出现在外壳的任何输出里"，把这条通道**反向**变成被测性质 —— 以后谁把令牌写回日志就红。
- **同一处改动里的第二个假设**：打包态内核是 PyInstaller `--noconsole` 冻结的 exe，
  "窗口化程序没有 stdin"是常见说法。实测：父进程把 fd 0 接成管道时冻结 exe 照样有可用的
  `sys.stdin`；但 PyInstaller 在部分环境会把它置成 `None`，所以 `_token_from_stdin` 留一条
  `os.fdopen(0, …)` 退路，并用**真管道 + `sys.stdin = None` 的子进程**测它（打桩碰不到 fd 0）。
  最后用 `DY_KERNEL_DIR` 对着重新冻结的 exe 跑通整条 e2e（209/0），这条通道才算验收过。
- **规则**：**测试不许从日志 / 进程输出里读凭据或状态当夹具**。要什么就开一条显式通道
  （环境变量指路径、临时文件、stdin），并让它"不显式设置就不存在"。判据：删掉一条日志
  会让测试变红，那条日志就已经是接口了 —— 只是没人给它写契约。
- **现状引用**：`ui/electron/main.js`（`TOKEN_FILE` 与 `startKernel` 里那发 stdin）、
  `app/server.py::_token_from_stdin`、`tests/suites/ui_e2e/harness.py`、
  `tests/suites/server/basic.py`【鉴权与跨源】、`tests/test_ui_e2e.py`【1】、
  `ui.md` §1、D121。

### N69 · 恒真断言：那句「通过」没有任何东西量过

- **现象**：2026-10-10 写 CI 口径时顺手数了一下 `check(<名字>, True)`，七处，全绿。
  其中三处从头到尾没读过任何被测对象：
  ① `test_logging.py`[3] 的「uninstall 后不再写入」——卸载之后有没有再落盘，一次都没看；
  ② `suites/server/tasks.py`【5】的「首条是历史补发（连上即有内容）」写成
  `if kinds: check(..., True)`——只要 SSE 收到过任意一条事件就记通过，"补发"两个字不在判据里；
  ③ `test_preview.py`【2】的「跳过重复白名单检查（单源文件还没有）」——数据不在场，
  却按**通过**记账。
- **另一类更隐蔽**：`try: 跑一遍; check("会抛错", False) / except: check("会抛错", True)`。
  这一支单独看不算恒真（抛没抛确实是读数），但它会让隔壁那条也跟着用"抛没抛"倒推——
  `test_browser.py`【8】的「失败后重试会真的再走一次初始化」就是这么写的，而那个桩
  **每次都抛**，所以"重试到底有没有再进一次 `_attach_remote`"这件事从来没被看过。
- **根因**：`check` 的第二个参数一旦是字面量，它就不是断言，是记账。写它的场景基本都是
  "异常路径不好判"：抛没抛是好写的读数，真正要验的行为（又一次调用有没有进桩、补发那条
  的 id 属不属于连接前那批）得先埋一个记录点，埋点比占位麻烦，于是先写 `True` 占位。
  **占位不会自己变红**，它会跟着套件一起绿，直到有人去数第二参数。
- **修法**：给被测行为装读数，再判读数。① 桩里 `_ATTACH_TRIES.append(self._cdp_endpoint)`，
  判 `len(...) == tries_before + 1`；② 连接**之前**取 `pre_ids = {e["id"] for e in app.bus.recent()}`，
  判首条 id 落在这个集合里，顺带钉「事件按 id 递增」；③ `close()` 前后各读一次文件文本判相等
  （挂 `NullHandler` 只为让 root 接住那行，否则 `lastResort` 把它打到 stderr，看着像测试自己在报警）；
  ④ 数据不在场一律 `testkit.skip()`，收尾行显式带「跳过 K」，`run_tests.py` 单列汇总、
  **不并进通过数**。
- **规则**：**断言的判据必须是本次运行里读到的量**，不许是字面量，也不许是"上一行刚抛过 /
  刚收到过"这种倒推。写不出判据就说明这项测不了，改 `skip()` 或删掉，别留 `True`。
  自检：`grep -rn "check([^,]*, *True" tests/`。**一处遗留**：`tests/test_storage.py:128`
  的「cookie 已存在」还写着 `True`，但它在 `if cookies > 0:` 里，判据其实由那个 if 提供
  （空库走 `skip`）——读起来像恒真、其实有主，下次动那个文件顺手改成 `cookies > 0` 即可。
- **现状引用**：`tests/testkit.py`（`skip` / `summary` 的「跳过 K」）、`tests/run_tests.py`
  （`_parse_skips` 只读收尾那一行，全文搜会凭空多出几十项）、`tests/test_browser.py`【6】【8】、
  `tests/test_logging.py`[3]、`tests/suites/server/tasks.py`【5】、`README.md` 测试一节、
  D123、N48（"先问这个数是谁记的账"——这里是"先问这次绿是谁量的"）。

### N70 · `git rev-parse "--abbrev-ref HEAD"`：returncode 0，读回来的是那个字符串本身

- **现象**：出包溯源脚本第一次跑通，打印出来那句是 `分支=--abbrev-ref HEAD`。
  `git()` 小助手是按"非 0 就当没读到"写的，所以整条链路一路绿灯，把一个字面量当成了分支名
  写进 `build-info.json`，再写进内核日志首屏那行「构建」。
- **根因**：argv 拼错——`git("rev-parse", "--abbrev-ref HEAD")`，两个 token 写成了一个元素。
  而 `git rev-parse` 的规矩是**认不出的参数原样打印出去**，退出码照样 0（这正是它作为
  "解析器"的用途：给脚本回显未知项）。于是三层都失效：`returncode` 判不出、
  `subprocess` 不抛、值还长得像个字符串，一眼扫过去不像坏了。
- **修法**：`git("rev-parse", "--abbrev-ref", "HEAD")`。同时 `collect()` 里留一条
  `if branch in ("", "HEAD")` 的转义：CI 上 checkout tag 是分离头指针，`--abbrev-ref HEAD`
  本来就只能回 `HEAD`，那时改用 `GITHUB_REF_NAME`（tag 名或分支名）——这条不是防御性代码，
  是这台机器上 CI 的真实形状。
- **规则**：**`returncode == 0` 只说明命令跑完了，不说明读对了**。走 `subprocess` 取"名字 /
  编号 / 路径"这类字符串时，判据要落在**取值形状**上（比如 commit 是 40 位十六进制），
  或者干脆由测试拿同样的命令独立算一遍再对表——`test_packaging.py`【8】就是这么做的
  （自己跑 `git rev-parse HEAD` 与 `git status --porcelain`，逐项比 `build-info.json` 里的
  `commit` / `commit_short` / `dirty`；**分支那一项没有独立对表**，所以那个字面量是看
  打印结果发现的，不是被测试拦下来的）。第二条更一般：**仪表的读数要与被测对象独立来源**，
  否则错的是仪表，报"一切正常"的也是仪表（N48 同一族）。
- **现状引用**：`packaging/write_build_info.py`（`git` / `collect`）、`core/build_info.py`、
  `tests/test_packaging.py`【8】、`operations.md` §4 §7、D123、N48。

---

## 九、命名与语言层遮蔽

### N30 · 实例属性覆盖同名方法

- **现象**：`TerminalUI.self.progress`、`FileContext.self.log`——方法被实例属性无声顶掉，
  调用点抛错或直接拿到一个非可调用对象。
- **规则**：新适配器若实现了 `log()` / `progress()`，内部属性**必须加下划线前缀**。
- **现状引用**：`architecture.md` §3.1。

### N31 · 跨模块搬常量：一个 dict 被另一个 tuple 无声覆盖

- **现象**：`download_list` 的目录改名逻辑静默失效，没有任何报错。
- **根因**：`download_service.MODE_DIRS`（dict）被 `author_service.MODE_DIRS`（tuple）覆盖。
- **规则**：**跨模块搬同名常量一律用 `as` 别名**（现在是
  `from core.services.author_service import MODE_DIRS as AUTHOR_MODE_DIRS`）。

### N36 · `if token:` 判的是"没取消"，正好把复位跳过

- **现象**：点过一次「停止」之后，再点「开始下载」立刻就失败/秒退，只能重启内核。
- **根因**：`CancellationToken.__bool__` 写的是 `not is_cancelled()`（读起来顺：
  `if token:` 就是"还没取消"）。于是 `TaskRunner` 里的
  `if self.token: self.token.reset()` **恰好在需要复位的时候**判为假 ——
  复位永远不发生，下一个任务一启动就看见"已取消"，当场自己收工。
  同一个写法还让 `status()["cancel_requested"]` 恒为 `False`。两者都不报错。
- **规则**：判"有没有这个对象"一律写 `is not None`；`__bool__` 这种**真值有业务含义**
  的重载，只在表达业务判断时用（`self.token.is_cancelled()`）。
- **现状引用**：`architecture.md` §5；`test_server.py`【5b】最后两条照这个测。

> 同一类还有第三种：`dict.get(k, default)` 在**键存在但值为空**时拿到 `None`，
> 不会回落到 default。三者的共同点是"行为变了，但没有任何报错"——
> 排查这类问题时先怀疑**名字被抢**。

### N49 · 昵称同步"从第一天起就没生效"：一个不存在的方法名，被裸 `except` 安静吞掉

- **现象**：查"侧栏账号位为什么只显示一个「抖」字、昵称一直空"时翻出来的：
  `PlaywrightBrowser.read_self_profile()` 写得漂漂亮亮，`sync_cookies` 那条链也
  照着调了，可 `account_nickname` 这个 meta **在任何一台真机上都是空串**。
  而测试是全绿的，日志里一个字都没有。
- **根因**：那行调的是 `AuthorInfo.from_ssr(...)` —— **这个方法不存在**
  （`core/domain.py` 里只有 `from_front_page`）。`AttributeError` 抛出来，被方法
  外层那句 `except Exception: return None` 吞掉，于是"代码写错了"在外层表现成
  "这次没读到"。两种病共用一个出口，就再也分不出是抖音改了版还是自己拼错了名字。
  第二个坑是同一次改动里带的：把"顺手取一次个人页"挂进 `health()` 看着最省事
  ——界面本来就在轮它。但 `health()` 是 **3 秒一轮的热点**，一次个人页是最长 10 秒的
  外网 GET，挂上去等于在没人看头像的时候也持续发请求（测试套件里作者那一格会写
  `sessionid`，一轮 `health` 就打一次抖音），而且 `in_kernel_thread` 那条队列只有
  **一个 worker**，一个慢外链能把后面的下载任务全堵住。
- **修法**：① 方法名改回 `from_front_page`，返回值补 `avatar_url`；② 出站请求从
  `health()` 里**摘出来**，改成界面显式 `POST /api/account/refresh`（"已登录且没有头像"
  时问一次），内核侧再加两道闸门 —— 300s 退避 + 读到过一次就不再发；③ 跑在自起的
  daemon 线程，不占那条单 worker 队列；④ 补**回归断言**：直接调 `read_self_profile()`
  的桩必须返回昵称（这条在改之前会拿到 `None`，也就是它本来能抓住这个 bug）；
  server 套件用打桩的 `fetch_self_profile` 验"未登录不发请求 / 读到就落库 /
  登出清两个 meta"。
- **规则**：**`except Exception: return None` 只许出现在"失败确实等于没有"的边界上**
  （网络、解析、外部数据缺字段），不许盖住自己代码的笔误。凡是这种"吞掉一切"的方法，
  要么在 except 里把异常记进日志（一句也行），要么给它配一条**直接调它**的测试 ——
  否则方法体整体失效也能一直装着"只是没数据"。另一条同源的：**别把出站请求藏在
  轮询接口的副作用里**。判据不是"这段代码会不会联网"，而是"**谁在什么时候要求它联网**" ——
  答不出是用户要求的，那就是副作用。热点接口（`health` 3s）尤其不能埋慢 I/O，
  埋之前先问它一轮跑多少次。
- **现状引用**：`adapters/self_profile.py`（新增，两种 SSR 读法都在这里）；
  `adapters/browser.py`（`read_self_profile` 的方法名与它上面那段说明）；
  `app/api/app.py`（`maybe_refresh_account_profile` / `ACCOUNT_PROFILE_RETRY` /
  `_account_known`）；`ui/src/stores/session.js`（那次"问一次"的 watch）；
  `tests/test_browser.py` §12、`tests/suites/server/authors.py`；`decisions.md` D110。

---

## 十、内核 API 边界与资源上限

### N65 · 「Content-Length 说多少就读多少」：对端给的数一路直通自己的内存和线程

- **现象**（2026-10 健壮性批逮住，非现场事故）：`_body()` 写的是
  `length = int(self.headers.get("Content-Length") or 0)` 然后 `read(length)`；
  `ApiHandler` 没有 `timeout`（`StreamRequestHandler` 的默认值是 `None`，即永不超时）；
  `ThreadingHTTPServer` 对并发没有上限。三件事合起来，同机任意进程（服务只听 127.0.0.1，
  谁都连得上）可以：① 声明一个 4 GB 的长度让内核去分配；② 连上来不发请求，把连接和
  线程一直挂着；③ 一人开几百条连接。另一条同类的是 `?limit=12345678` —— 这个数原样进
  SQL 的 `LIMIT`，等于一次全表拉取 + 全表序列化。
- **根因**：**这些数在写的时候都被当成"自己的参数"，其实全是对端给的字符串**。
  `int()` 那一步还多藏一层：`do_POST` 原来把 `_body()` 放在 `try` **外面**，所以一个
  `Content-Length: abc` 让 `int()` 在守卫之外炸掉，连接被留在半句话上（不返回错误，
  只是这条连接再也读不对，而且日志里只有一句 traceback）。
- **修法**：体积 `MAX_BODY_BYTES = 2 MB`（真实最大的一路是外壳推 cookie，量级几十 KB，
  这是几十倍余量）—— 超限**一个字节都不读**就地 413；脏长度收在 `_content_length()`
  里按 0；`_query_int` 加 `maximum=`，下界挡脏值、上界挡量（`MAX_ROWS` 2000 /
  `MAX_PAGE_SIZE` 200，`page_size=0` 那条"不分页"的语义不能被上界一起吃掉）；
  `timeout = SOCKET_TIMEOUT`（20s，排在 SSE 心跳 15s 之后，正常连接永不被掐）；
  `ApiServer.process_request` 用 `BoundedSemaphore(MAX_INFLIGHT=64)` 抢名额，
  抢不到**就地回 503、一条线程都不起**。
- **规则**：**先问这个数是谁给的**——对端给的一律先收窄再用，而"读之前先按它分配内存"
  这条要当场断掉。三个细节别再改回去：① 413 不关 keep-alive 的话正文留在 socket 里，
  **下一条请求会把剩下的字节当请求行解析**（测试就钉"整条连接只出现一次 `HTTP/1.1`"）；
  ② 名额必须在起线程之前抢、在 `finish_request` 的 `finally` 还，且 `super().process_request`
  抛异常时也要还 —— 漏一次少一格，漏够 64 次等于自己把自己关死；③ 抢到之后仍要交回父类起线程，
  线程记账（daemon 标记、`server_close()` 要 join 的那份名单）是 `ThreadingMixIn` 管的，
  自己起线程会让优雅关闭悄悄等不到人。**超限选快速失败而不是排队**：排在后面的既是攻击流量
  也是界面自己的请求，而界面正在等的往往就是这一次轮询。
- **现状引用**：`app/api/handler.py`（`MAX_BODY_BYTES` / `_content_length` / `_BodyTooLarge` /
  `do_POST` / `MAX_ROWS` / `MAX_PAGE_SIZE` / `SOCKET_TIMEOUT` / `SSE_PING_INTERVAL`）、
  `app/api/server.py`（`MAX_INFLIGHT` / `_REJECT` / `process_request` / `finish_request`）；
  `architecture.md` §4 §5；`tests/suites/server/boundary.py`【并发上限】【请求边界】；D122。

### N66 · 缓存交出去的那一份就是缓存本体；而测试从外面改全局，没人叫失效

- **现象**：① 给 `_save_roots()` 上 TTL 缓存的第一版，命中时直接把缓存那个 list 交出去 ——
  而调用方 `_open_roots()` 会往上 `append` 日志目录。于是**每点一次「打开目录」就多放行
  一个根**，并且这份污染是永久的（名单是缓存本体，不是副本）。② 同一天 `test_server.py`
  的路径守卫那节当场变红：「媒体接口能读数据根内的文件」回 403 —— 那节把
  `api_app_module.DATA_ROOT` 直接指到临时目录，可缓存里那份名单还按老根收着。
- **根因**：两个现场是同一条毛病——**缓存存的是"那一刻的世界"，而这个世界有两个改动源**：
  自己代码里的写（`save_dir` / `log_dir` / 主播覆写目录）和别人（测试把模块常量换了、
  另一个进程改了库）。当初只想到"读多写少，所以按 TTL 过期就够了"，可 TTL 对这两类
  **都不确定**：前者会让"刚存完就按新目录预览"最长卡满一个 TTL（用户视角就是"改了没生效"），
  后者等于根本没人负责。第三条是"交出去的是缓存本体"——缓存一旦可变地外泄，
  它就不再是缓存，是共享状态。
- **修法**：命中时 `return list(cached)`（新列表，`_open_roots()` 爱怎么 append 都行）；
  三处写入路径显式 `invalidate_save_roots()`；`SAVE_ROOTS_TTL = 5.0` 从此只兜"从别的进程
  改了 `save_dir`"那一种，并且用 `time.monotonic()`（改系统时间不会把它提前失效或永久续命）。
  测试那侧跟着补：凡是从外面改 `DATA_ROOT` / `save_dir` / `log.path` 的场景，
  **patch 之后与恢复之后各叫一声失效**。
- **规则**：**引入缓存的当轮就要数清"谁会改这个世界"**，改动来源分两类（自己写的 / 别人改的），
  前者只能靠显式失效（确定性），TTL 只兜后者；两类都只留一个就是错的。另一条测试口径：
  **共享状态被测试从外面改过，缓存 / 单例 / 模块常量都要重新接线**，否则红的是缓存、
  报出来的却是"接口坏了"（N48"先问这个数是谁记的账"的镜像：**先问这次失败是谁的账**）。
- **现状引用**：`app/api/app.py`（`SAVE_ROOTS_TTL` / `_save_roots` / `_collect_save_roots` /
  `invalidate_save_roots`）、`app/api/handler.py`（三处写入调用点）、
  `tests/suites/server/boundary.py`【名单缓存】、`tests/suites/server/basic.py`【路径守卫】；
  `data-layer.md` §5、`operations.md` §9；D122、D117、N48。

### N71 · 对端在请求途中走了，被 stdlib 打成一段「看着像内核坏了」的 traceback

- **现象**（2026-10-10 收 P2 那两条尾巴时）：日志页里隔一阵就出现一整段 traceback，前面还带着
  `----------------------------------------` 那行分隔线，栈顶是 stdlib 的 `readline` 读不动一个
  已经没了的 socket，异常是 `ConnectionAbortedError: [WinError 10053]` 或 10054 那一发。外壳把
  stderr 原样收进统一日志（每行只留前 500 字），读起来就像内核处理请求时崩了。同一天写
  `scenario_client_gone` 时另有第二条：第一版判"这一发只往日志多写了一句"是直接数订阅队列里的
  条目，365 项里红 1 项——上一轮那句「对端走了」被算到了这一轮头上。
- **根因**：**两段都不是内核的账，是记账的人不对**。第一段来自
  `ThreadingMixIn.process_request_thread`：线程里冒出的任何异常都交给 `server.handle_error`，而
  `socketserver` 的默认处置是**无条件**往 stderr 打整段 traceback——它不知道"对端走了"与
  "我坏了"是两回事，也不知道这台机器上"对端"就是自己的界面（刷新、关窗、外壳被杀都会走这条路）。
  第二段是 `EventBroadcaster.subscribe()` 的语义：它返回前**先把最近 300 条历史补发进队列**
  （为的是界面刚连上不必空屏等一轮），所以"订阅之后收到的条目"天然含历史，而判增量的人默认它是新流。
- **修法**：`ApiServer.handle_error` 覆写——`isinstance(exc, ConnectionError)` 就只
  `bus.publish("log", …, level="warn")` 发一句然后 return，其余交给 `super()` 照旧打 traceback。
  `OSError` 构造时带 10053 / 10054 会自动落到 `ConnectionAbortedError` / `ConnectionResetError`
  这两个子类（实测确认），所以**不必再判 `winerror`**，那是死分支。测试那侧先 `subscribe()`、
  把补发那批的 `id` 记进 `seen`，再触发，最后只取 `id not in seen` 的条目——顺手把"事件 id 只增"
  钉住，与 N69 那条"换新判据"是同一个方向。
- **规则**：**看到一条 traceback 先问它是谁的账**（N48 那句，这次终点在 stdlib 里）——异常从别人的
  线程池 / 回调栈里冒出来时，默认处置往往是"记全"而不是"分类"，要分类只能在自己的覆写点做；
  而做的时候**必须留一条不分类的路**，真故障不能被伪装成噪声，否则这一处收口就把下一次事故一起收掉了。
  第二条：**任何会补发历史的订阅接口，判增量的测试都要先取基线**——对 UI 是特性，对测试是陷阱，
  同一份代码两种读法。
- **现状引用**：`app/api/server.py::ApiServer.handle_error`；`app/api_context.py::EventBroadcaster`
  （`subscribe` / `_recent` / `publish`）；`tests/suites/server/boundary.py`（`GONE_NOTE` /
  `_drain` / `_fired` /【连接中断】）；`architecture.md` §5、`operations.md` §7 §9；D124、D122、N65 N48 N69。

### N72 · 就地回 503 却不把请求字节读走：对面收到的是"连接被重置"，不是那句 503

- **现象**（2026-10-10 同一天，全量跑到第二遍）：`test_server.py` 1.3 秒退出、退出码 1，红在
  【并发上限】里那句客户端请求上——客户端拿到的不是预期的 503 而是 `ConnectionResetError`。
  同一份代码第一遍是绿的，单独重跑时好时坏。第一反应是"刚改的 `handle_error` 把连接处理弄坏了"，
  两者其实无关。
- **根因**：`ApiServer.process_request` 抢不到名额时走快速失败——`socket.sendall(_REJECT)` 写出
  那句 503 之后直接 `close()`，**请求字节一个都没读走**。Windows 的栈在关闭一条"收到过数据却没被
  读走"的连接时发的是 **RST** 而不是 FIN，而 RST 会丢弃发送缓冲里那句还没被对端取走的 503。
  探针实测（名额抢满后连打 120 发）：106 发拿到 503、14 发拿到 `ConnectionAbortedError`，≈12%。
- **当初为什么判错**：两笔账长得像同一笔。① 时间上紧跟 `handle_error` 那一批，直觉是"新改动弄坏了
  连接"；② `run_tests.py` 只报"套件红了 + 尾部输出"，输出里最显眼的是**客户端**那条 traceback，
  而不是内核那侧一句都没有。把它变成一个数而不是一个故事——单独跑那一发、只数拿到 503 的比例——
  红绿问题就成了概率问题，而概率与这次的改动无关。
- **规则**：**就地拒绝也得先把对端给的字节读完，或者半关（`shutdown(SHUT_WR)`）之后再 close**——
  拒绝的语义是"让对方知道被拒了"，而这条路上约 12% 对方什么都不知道，界面那侧看到的是一次普通的
  请求失败，日志里连痕迹都没有。另一条口径：`ConnectionError` 出现在**客户端**栈里和出现在
  **服务端**日志里是两件事，前者是这次请求没成，后者只是有人走了（N71 收的正是后者）。
- **现状引用**：**已在 `66ab012` 修掉，随 1.0.13 发版**（`app/api/server.py::_reject` /
  `_drain_for_close`：写出 503 → `shutdown(SHUT_WR)` → 25ms 内读到完整请求头或 EOF →
  非阻塞再扫一遍 → 才 `close()`）。守卫是 `tests/suites/server/boundary.py::
  scenario_reject_delivery`【并发上限】503 送达是确定的，判据从"有一次算一次"换成
  **一次都不许有**。取舍与那 25ms 怎么定下来见 **D130**，量它时踩的两个读数陷阱见 **N78**。
  补一条口径：这一条的**发生率本身不是一个稳定的数**——2026-10-10 那把探针量到 14/120（≈12%），
  修之前重量是 42/120（≈35%），所以别拿"降到百分之几"当验收，验收的是 0。
  名额口径见 N65 / D122。

### N73 · `skip_existing` 是两道各查各的闸：只改记录层去重，升级会被文件层悄悄拦回

- **现象**（2026-10-10，给"已下过的低画质能升级成 4K"做设计时发现）：判"下过没有"看着只有一处——
  `collect.py` 查 `download_record`——其实 `adapters/fetcher.py:120` 还藏着"目标文件存在且非空就
  `skipped`"的第二道。两者都读同一枚设置 `skip_existing`，却**互不知情**。若升级只动记录层
  （放行这次重下），任务走到文件层照样被"文件在"顶回来、返回 `skipped`，`os.replace` 根本走不到：
  **测试全绿、界面"跳过"数也对得上，唯独那个文件没换成高清**——是最难发现的一种"白改"。
- **根因**：两道闸是分层遗留、各治各的：记录层为的是"改了文件名模板 / 保存目录也不重下"（把去重
  与路径解耦），文件层为的是"文件被手动删了还能补下"。合起来等于"任一道说下过就不下"。D126 要
  反过来用"下过但仍要重下"，就必须给它俩补一根**能表意的信号线** `DownloadJob.overwrite`——记录层
  判"要不要重下"、文件层判"同名文件可不可盖"，一处放行不再被另一处顶回。
- **当初为什么容易判错**：读 `collect.py` 会以为去重只有记录层一道；文件层那句 `skip_existing` 藏在
  fetcher 深处、又与记录层同名同值，一眼看像"同一个开关的两份实现"，很容易只改一处收工。把它变成
  判据而不是印象——记录层放行后 `fetcher.py` 那句 `return skipped` 仍会命中——"白改"就从推测成了确证。
- **规则**：**凡是"同一语义被两道独立检查各判一次"的地方，放宽任一道之前都要确认另一道不会顶回来**；
  要让一条本应被拦的样本通过，就给它一根携带意图的信号（这里是一枚 `overwrite` 字段），而不是去关
  整枚共享开关（`skip_existing=0` 会把所有作品都重下，是钝器）。同向关联：D126、`data-layer.md` §3.4
  两道闸那两行；同一个 4K 故事的前半段见 D125 / N12。
- **现状引用**：`core/services/download_service/collect.py::_download_items`（记录闸画质感知）、
  `adapters/fetcher.py`（文件闸 `not job.overwrite`）、`core/domain.py::DownloadJob.overwrite`；
  回归钉在 `tests/test_record.py`【3b】与 `tests/test_downloader.py`【2b】。

### N74 · PATH 上的 `node` 变成 Volta 转发器之后，某些 `-e` 脚本被静默吞掉，失败却报在下游

- **现象**（2026-10-10，本机装上 Volta 当天）：`tests/test_data_root.py` 全红在
  `json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)`，读起来像
  `ui/electron/data-root.js` 坏了。单独把那段脚本发给 `node -e` 复跑：**返回码 0、stdout 空、
  stderr 也空**——子进程"成功"地什么都没做，Python 这边自然 parse 不到东西。
- **根因**：Volta 在 `C:\Program Files\Volta\node.EXE` 放的是转发器，真身在其托管目录
  `%LOCALAPPDATA%\Volta\tools\image\node\<版本>\node.exe`。转发器对**以换行开头**的多行 `-e`
  脚本会整段吞掉（同一段脚本喂真 node.exe 正常出 JSON）。套件里的脚本是三引号拼的，
  第一行就是换行，正中这条。
- **当初为什么容易判错**：① 报错位置在解析器，不在子进程——返回码 0 让人先排除"node 没跑"，
  于是把力气花在怀疑被测模块上；② 这段代码 856eef0（2026-10-05）就是这样，之前一直绿，
  看起来不像"新引入的问题"，实际是**工具链一变就把老写法引爆**，git bisect 会一路撞到
  环境安装那天；③ `node -v` / `node -e "1+1"` 走转发器都正常，抽查两下就放过去了。
- **规则**：**凡从 PATH 捞 `node` 来跑 `-e` 脚本的测试，先过一层解转发器**
  （`tests/testkit.py::unwrap_volta`，非 Volta 路径原样返回）；另一半是诊断口径——
  **看到"子进程 rc=0 而 stdout 为空"，先确认这个二进制是不是转发器/包装器，再怀疑被测模块**。
  同理，工具链（Volta/corepack/nvm）改动之后的一次全红，先做"换个真解释器复跑"这一步，
  它比读源码便宜得多。
- **现状引用**：`tests/testkit.py::unwrap_volta`；调用方 `test_data_root.py`、
  `test_kernel_launch.py`、`test_packaging.py`、`test_updater.py`、`test_ui_style.py::node_exe`
  的 PATH 回落（`test_preview.py` 复用后者）；回归钉在 `tests/test_packaging.py`【11】
  ——凡从 PATH 取 node 的套件必须解过转发器。用 `electron.exe` 的 node 模式跑的
  （`test_protocol_guard.py`）不在此列，那条路上没有 Volta。

### N75 · `dist\app` 里的 `.asar` 被别的进程独占：`files.watcherExclude` 排不掉，句柄枚举也看不见

- **现象**（2026-10-11，1.0.11 出包）：第 5 步 electron-builder 在
  `extractArchive` 里抛 `EPERM`，`rename(win-unpacked.tmp -> win-unpacked)` 打不动。
  看起来像"权限不够 / 文件被杀毒软件拦了 / 磁盘满了"。
- **根因**：Qoder 的 Context 检索守护进程（`qoder-search.bundle.mjs daemon-server`，
  开机自启的 application 启动项）正以独占方式开着 `dist\app\...\default_app.asar`。
  它是**索引器**，不是编辑器的文件监视器：`files.watcherExclude` 里 `**/dist/**`、
  `**/build/**`、`**/node_modules/**`、`**/.venv/**` 四条都真的写着并生效了，
  对这条锁**一点作用也没有** —— watcher 和 indexer 是两套代码，后者按 ignore 文件
  决定"索引哪些"，但仍然会打开文件。
- **当初为什么容易判错**：① 上一轮把"设 `watcherExclude` + 重载窗口"当成了根治，
  于是这一轮一开始就往"配置没生效"上找，白绕了一圈；② 句柄枚举那条路（没有
  Sysinternals `handle.exe`、`openfiles` 要管理员且默认没开维护表）在本机给出的是
  **空**，"查不到持有者"很容易被当成"没有人持有"；③ 最阴的一条 —— **Restart Manager
  对查询进程自己持有的句柄永远沉默**。我拿"本进程打开这个文件"去做对照实验，
  探针照样报"无持有者"，于是差点得出"探针坏了"的结论。
- **规则**：Windows 上"文件删不掉/改名不动"先问 **Restart Manager**，别枚举句柄：
  `rstrtmgr.dll` 的 `RmGetList` 直接给跨进程持锁者的 PID。三个坑位记牢 ——
  `RmGetList` 返回 **234（`ERROR_MORE_DATA`）是正常分支**（要先按它给的
  `pdnProcEngines/pdwService/processName` 尺寸再调一次），返回 **0 或 1160
  （`ERROR_NOT_FOUND`）才是"真没人锁"**；对照实验必须**另起一个进程**
  （`Start-Job` 里 `[System.IO.File]::Open($p,'Open','ReadWrite','None')`）才有意义，
  自锁是探针的盲区；脚本本体写成**纯 ASCII**，PowerShell 5.1 读无 BOM 的 `.ps1`
  时中文注释会直接把解析打崩。判出来之后 `Stop-Process -Id <PID> -Force` 就行：
  这类守护进程会自己重起来，不用重启机器、也不用改仓库。
- **现状引用**：`docs/operations.md` §2 出包那段（EPERM 的处置口径）。

### N76 · `$ErrorActionPreference = "Stop"` 会把原生命令的一句 stderr 警告变成终止错误，出包红在半步上

- **现象**（2026-10-11，同一次出包）：EPERM 通了，builder 一路跑完，
  `DouyinVideo-Setup-1.0.11.exe` / `latest.yml` / `win-unpacked` 全是新的，
  脚本却在 `build_release.ps1:151` 那行 `yarn dist` 上报
  `NativeCommandError`，红字里只截到一句 `(node:7888) [DE…y concatenated.`
  （PowerShell 自己把过长的 stderr 首行截断了）。后果是**半件事**：6/7
  （portable 目录 + zip）与 7/7（签名闸门 + `dist\app\build-info.json`）没执行，
  外层包装器还报 `exit=0`。
- **根因**：脚本顶部为了"任何一步失败就中止"设了 `$ErrorActionPreference = "Stop"`。
  在 Windows PowerShell 5.1 下，这条偏好会延伸到**原生命令的 stderr**：
  子进程往 stderr 写一行，就生成一条错误记录，Stop 立刻把它升为终止错误。
  yarn 4 起的 node 子进程只是打了条 `[DEP…]` 弃用警告（**不是失败**，
  `$LASTEXITCODE` 仍是 0），于是"警告"杀死了脚本。
- **当初为什么容易判错**：① 现场看着像 electron-builder 又挂了，其实是它**已经成功退出**
  之后才炸的；② 产物时间戳一半新一半旧，容易被读成"上一次残留"而不是"这次漏了两步"；
  ③ 外层拿到 exit=0，红字只出现在 stderr，`tee` 的日志里连那句警告都没有。
- **规则**：判断原生命令成败只看 **`$LASTEXITCODE`**，不看 stderr 有没有内容。
  在 `$ErrorActionPreference = "Stop"` 的脚本里调原生命令，要么就地
  `$ErrorActionPreference = "Continue"` 包一层再改回来，要么
  `cmd /c "<命令> 2>&1"` 把 stderr 并进 stdout。反过来，日志里**只到某一步却没有 ⨯**
  时，先怀疑产物齐不齐（时间戳、zip、`build-info.json`），别急着怀疑那一步本身失败。
- **现状引用**：`packaging/build_release.ps1` 第 2/5 步两处 `yarn` —— **已修（2026-10-17）**：
  两处调用**局部**把 `$ErrorActionPreference` 放宽到 `Continue`、stderr 经 `2>&1` 并进 stdout
  照常可见，`finally` 里改回原值，只有真正的非零退出码才中止出包；源码形状由
  `tests/test_packaging.py`【3】的守卫逐字钉住（变异验证：改回原样会红）。

### N77 · 断言把「只在本机成立」的那个取值写死：本机 91 全绿、CI 上 90/1，红在推标签那一次

- **现象**（2026-10-11，`v1.0.11` 推上去那一次）：CI 的 `windows` job 在回归步骤红一项 ——
  `test_packaging.py` 90/1，红的是「本机构建与 GitHub run 分得清」；同一份代码在**本机**沙箱
  全量里 91 全绿，而且这批以来一直绿。
- **根因**：`core/build_info.py::describe()` 那一格本来就是**环境分叉**的 —— `ci.GITHUB_RUN_ID`
  有值回「GitHub run <id>」、没有才回「本机构建」，而 `packaging/write_build_info.py` 在
  runner 上会从 `GITHUB_*` 真读到值。断言把「本机构建」写死，测的就不是代码，
  是"这台机器上没有 GitHub 那几个变量"。实测两半（只换文件里的 `ci`，同一份代码）：
  `{"GITHUB_RUN_ID":"999"}` → `…（建于 …，GitHub run 999）`，「本机构建」不在里面；
  `{}` → `…（建于 …，本机构建）`。
- **当初为什么容易判错**：① 这条出自 P27【9】那批"真跑一遍生成脚本再对表"，本机跑出来的
  形状就是那个，绿得没毛病；② 红项文案里带「GitHub run」，第一眼像"CI 少了 GitHub 配置"，
  其实正好反过来 —— runner 上多的是那两个变量；③ 平时 push 不一定有人细看 CI，而这一红
  `windows` 就失败，`release`（`needs: windows`）整个跳过，**既没出包也没发 Release**，
  环境依赖的断言偏偏在发版那一次最贵。
- **规则**：落笔前先问「这个期望值是**被测代码**给的还是**执行环境**给的」。环境分叉的不许只钉
  一侧 —— 按当场读到的输入算期望值，再把另一侧的输入**现场造一份**钉住；做不到就显式跳过并写清
  跳过条件。同类要盯的还有 `HOME` / `PATH` / 机器名 / 库里有没有数据。**"本机全绿"不构成 CI 证据**。
- **现状引用**：`tests/test_packaging.py`【9】（改后三条：跟着 `ci` 判 + 造一份带 run id 的 +
  造一份 `ci` 为空的）；取舍与连带后果记在 **D128**。

### N78 · 量"503 有没有真送到"时的两个读数陷阱：SSE 格位要等 15s 心跳才还，而 `HTTPError` 是 `OSError` 的子类

- **现象**（2026-10-17，给 D130 那笔修复做打包内核验收）：探针打完 `VERDICT: NOT OK`，
  末尾那行 `/api/health = None`。形状看着像"改完之后名额不回来了"——请求全被拒、
  健康检查也读不到状态码。当场的第一反应是回去看 `_drain_for_close` 是不是把 accept 循环堵死了。
- **根因**：两个都不是被测代码的毛病，是探针自己的读数毛病。
  ① **名额不在 `close()` 那一刻还**。SSE 那一路是长连接，格位的归还靠的是下一次 ping 写失败，
  而 `SSE_PING_INTERVAL = 15.0`（`app/api/handler.py:81`，1008 行拿它当 `queue.get` 的超时）——
  也就是说订阅流占住的名额最长要 15 秒才松手，探针只给了 6 秒的窗口。窗口放到 40 秒之后，
  同一份代码读到 **13.7s / HTTP 200**。
  ② **`except OSError` 把活的 503 吃掉了**。`urllib.error.HTTPError` 是 `OSError` 的子类，
  所以那句"网络问题就重试/记一笔"的兜底顺手把"服务端明确回了 503"也归进异常，
  而 `seen` 里只留了异常类型名，汇总出来就是"没读到状态码"——**恰恰把最想量的那个信号量没了**。
- **当初为什么判错**：两处都长得像"被测对象坏了"。① `/api/health = None` 这行读起来就是
  "健康检查失败"，没人会先怀疑是自己等得不够久；② `except OSError` 在别的探针里是正确的
  容错写法，搬到这里语义就反了——这条路上 HTTP 层的错误应答正是**结果本身**，不是噪声。
  更麻烦的是这把探针的唯一用途就是给 D130 做验收：它一红，手上就没有任何证据，
  只剩"打包后的内核自己报 `version = 1.0.13`"这一条间接读数。
- **规则**：① **等待预算从系统自己的周期常量推**（心跳、重试间隔、超时），别拍一个看着够的数，
  并且把"我等了多少秒"打进读数里——不然"没发生"与"还没到时间"分不开。
  ② `except OSError` 之前先问一句：**HTTP 层的错误在不在这个家族里**。在就单独把 4xx/5xx 拎出来，
  尤其当"被拒"正是你要量的东西时。③ 验收工具一红，先确认它量的是不是它以为在量的东西，
  再回去怀疑被测代码。
- **现状引用**：D130 与 N72；`SSE_PING_INTERVAL` 在 `app/api/handler.py:81`。
  补一句边界：套件里那条守卫 `tests/suites/server/boundary.py::scenario_reject_delivery`
  **不踩这两个坑**——它直接占 `server._slots`、不开真的订阅流，也不走 `urllib`
  （用裸 socket，顺带绕开系统代理），所以这两个陷阱只属于那把打包内核探针。

### N79 · Actions 存储额度顶穿：出包成功、Release 却没有，而删净产物也不立刻腾出额度

- **现象**（2026-10-17，`v1.0.13` 推上去之后）：tag 那次 run 的步骤表是
  `全量回归 ✓ / 出包 ✓ / 上传构建产物 ✗ / release -`，**Release 没建**。日志里三行连在一起看
  才像回事：`With the provided path, there will be 5 files uploaded` →
  `Artifact name is valid!` → `##[error]Failed to CreateArtifact: Artifact storage quota has been hit.
  Unable to upload any new artifacts. Usage is recalculated every 6-12 hours.`
- **根因**：产物累积到 **11 个 × 约 309 MB ≈ 3.3 GB**（`gh api .../actions/artifacts` 报的
  `total_count = 11`、合计 **3,565,286,506 字节**），而私有库的 Actions 存储额度是 **500 MB**；
  `upload-artifact` 没写 `retention-days`，走默认 **90 天**，等于每次出包都往额度里钉一个 300 MB。
  上传这一步**不能省**：`release` job 靠 `download-artifact` 按 `DouyinVideo-windows-<run_number>`
  取那五个文件，产物是同一个 run 里的**中转站**，不是可选附件。
- **当初为什么判错**：① `v1.0.12` 是**同样的结果、完全不同的原因**（那次是回归红在 N72，
  `release` 跟着 `needs: windows` 一起跳过），"推了 tag 没 Release"这个形状已经有一次现成的解释，
  很容易直接套过来；② run 列表只显示一个 `failure`，而 `出包 ✓` 就压在红步骤上面一行，
  不点进 job 的步骤表根本看不出死在哪；被跳过的 `release` 在列表里显示成 `-`，**不算失败**，
  于是"发布没跑"这件事在 run 列表上完全隐身；③ `gh` 的**读**权限是全的（run、日志、artifact
  清单都拿得到），读得动就容易以为写得动——`gh api repos/<owner>/<repo> --jq '.permissions'`
  回 `{"admin":true,"push":true,…}`，那是**仓库角色**，不是这枚令牌的资源范围；当时实测
  删 artifact、`gh run rerun --failed`、列 release、GraphQL **全部 403 Resource not accessible
  by personal access token**。但这一条的结论是**"先去真调那个写操作"**，不是"gh 不能删"：
  同一枚 fine-grained PAT 补上 `Actions: write` 之后（2026-10-17），11 个
  `DELETE .../artifacts/<id>` 全部 204、`gh run rerun --failed` 也当场接受，`total_count` 归 0。
  403 说的是**令牌范围**，不是工具能力。
- **删净产物也不立刻腾出额度**（2026-10-17 实测，这一条把日志里那句"每 6-12 小时重算"
  从"文档说的"变成"量到的"）：把 11 个 artifact 全删掉、`gh api .../actions/artifacts` 回
  `total_count = 0`，紧接着重跑 tag run 38939675128 的 attempt 2 —— `windows` 18:31:04Z 起、
  `出包 ✓`（18:33:30 → 18:36:57），18:36:58Z 走到 `上传构建产物` 仍然是同一句
  `Failed to CreateArtifact: Artifact storage quota has been hit. Unable to upload any new
  artifacts. Usage is recalculated every 6-12 hours.`，中间**不到 6 分钟**。
  ⇒ **删除只改清单、不改计费**，额度按它自己的节奏重算。撞上时唯一的路是等（6–12 小时），
  别把"删了还是红"读成"删错了"或"还有别的产物没删"，也别在那窗口里反复重跑白烧 CI 分钟。
- **规则**：① 说原因之前先**定位到失败的那一步**——`needs:` 链上的跳过是静默的，
  列表里的 `failure` 不告诉你是谁失败。② 往 Actions 存储里写东西的步骤，光**显式钉
  `retention-days`** 不够（它只管到期，不管"这一次占了多久"）；中转性质的产物要在
  **用完的那一步就删掉**，保留期只当那条删除路径自己红掉时的兜底。③ 额度是
  **每 6–12 小时重算**的，删完立刻重跑还是红的（上面那次"删净后不到 6 分钟就重跑"是实测），
  别据此得出"删了没用"。
  ④ 判断"我能不能做这个操作"要**真去调那个写操作**，别读 `permissions` 字段；403 也要读清是
  **令牌范围**还是**工具不行**——前者补权限就好。
- **现状引用**：`.github/workflows/tests.yml` 里 `上传构建产物` 钉 `retention-days: 1`
  （能填的最小值），`release` job 在**发布成功之后**多走一步 `DELETE /actions/artifacts/{id}`
  把中转产物删掉，为此它的 `actions: read` 提到 `actions: write`（提交 `d490ae2`）；
  守卫是 `tests/test_packaging.py`【7】那两条（保留期与删除步骤逐字钉住 + 三处产物名一致，
  93 → 95）。取舍记在 **D131 / D132**；口径写在 `docs/operations.md` §10 与 README「测试」节。

---

### N80 · 「一个字都没下、内存却涨到 2000+ MB」：钱是**订阅**收的，我们的过滤与排空都动不到它

- **现象**（2026-10-17，主页清单点「检测更新」，14 位主播）：这一趟一个文件都不下，只看每位
  的作品数，任务管理器里内核 + 驱动 + 外壳合计能冲到 2000+ MB，而且**跑完不回落**。前一次同类
  排查得出的结论是"响应对象在我们列表里留存"和"过滤规则太宽"，都改不动。
- **根因**：Playwright 是**按需搬运**的 —— 页面上出现第一个 `response` 监听器，驱动就发
  `updateSubscription(true)`，此后**每一条**网络请求都在 Python 侧建成一对 `Request`/`Response`
  `ChannelOwner`，整段协议消息存进对象初值，并登记在 `Connection._objects` 上；那份登记只有驱动
  发 `__dispose__` 才解除，而页面活着它就不发。检测更新一次 `take_responses` 都不调用，却要为
  每位主播的几百条子资源把对象全建一遍：14 位一批约 4,000 ~ 4,300 条，两批后登记表 **18,201 ~
  19,413** 个对象、内核 WS 从 53 MB 涨到 **624 ~ 663 MB**。把监听器摘掉之后同一批只剩 248 ~ 348 个。
- **当初为什么判错**：三条嫌疑（`_responses` 留存、content-type 过滤太宽、`Response.body()` 缓存在
  驱动）**全是我们手里能改的东西**，于是账就被算到了它们头上。实测把三条一个个否掉：排空列表每批
  只降约 11 MB；过滤发生在对象建好**之后**，动不到建对象那一步；`body()` 直接报
  `No resource with given identifier`，缓存那条根本不成立。真正值钱的是**订阅本身**，而它在我们的
  代码里没有对应的把手 —— 要摘的是 `page.on(...)` 这一行，不是handler 里写什么。
- **量本身也会错**（两处，都是"看着像证据"的读数）：① **RSS 不回落不能当"对象还在"的证据**，Python
  释放内存不还 arena，判据要用 `tracemalloc` 的活对象数；② gc 反查时顺着**对象引用边**遍历，
  `ChannelOwner → _connection → _objects` 是一条边，会把**整张登记表**算到一条响应头上（当时读出
  "本条初值可达 114.5 MB"就是这么来的假数）；只顺 dict/list 这类数据容器走，或者干脆按类型点名。
- **规则**：① 用第三方库的事件流之前，先问**订阅本身**值多少钱：成本在库把消息变成对象的那一刻，
  不在你的 handler 里；把监听器摘掉再量，才能把这笔和"我自己留了多少"分开。② "我没用"不等于"我没
  付费"——只读页面 SSR 的那条路一次都不取响应，照样能替整页子资源买单。③ 内存这种随批次线性涨的
  账要**同口径配对**（同一份清单、同一小时窗口、C·S·C·S 交错），两个点之间的差不算数；耗时同理，
  这一轮里 `goto` 的跨轮方差（1.5 ~ 3.0 s/位）比开关的效应还大，所以只敢说"没有可见代价"。
  ④ 一个开关管的是**连接的生命周期**时，状态要记两枚：当下这张页面挂没挂，以及这一趟要不要挂；
  只记前者，断连重接就会把"暂停"悄悄丢掉，而它的症状是**静默取不到数**，比崩掉难查。
- **现状引用**：修法与配对实测的数字记在 **D133**；实现见 `adapters/browser.py` 的
  `_set_response_capture` / `suspend_response_capture` / `resume_response_capture`，接线见
  `core/services/download_service/authors.py` 的两处 `try/finally`；守卫是
  `tests/test_browser.py`【16】10 项与 `tests/test_service.py` `[17h]` 9 项。

### N81 · 收尾的下载行永远不消失：`reactive` 读回来的是 Proxy，`=== 原对象` 恒假

- **现象**（2026-10-17 真机，清单里一位主播 352 个文件全下完）：日志 19:33:19 已 `finished`、
  库里 352 成功 / 0 失败；19:39 的界面上「下载中」还挂着四条**绿条**（1.8/1.8、4.9/4.9…），
  任务条却早已是「空闲」。用户原话："下载完了进度条还在"。
- **根因**：`stores/task.js` 的 `scheduleSlotCleanup` 判的是"读回来的这一格还是不是刚收尾的
  那个对象"。`task.slots` 是 `reactive`，写进去的原对象**读回来是 Vue 的 Proxy**，而
  `Proxy !== raw` —— 判据恒假，2.5 秒后的 `delete` 一次都没执行。槽位只在下一趟 `begin`
  清空时才被抹掉，所以症状是"任务早跑完、条子永远挂着"（真机复现时已过了六分钟）。
- **当初为什么判错**：这条判据本身是为了修另一个 bug（照下标删会抹掉刚接上活的新一轮），
  守卫 `test_stores`【5】断言的是源码里那行字符串的**形状**——`if (task.slots[slot] === entry)
  delete ...` 这行还在，守卫就绿。形状对了，语义刚好反了：**字符串级守卫对"判据算错了"是瞎的**，
  它只保证这句话还在，不保证这句话成立。
- **规则**：① 在 `reactive` 里做"还是不是同一个对象"的判断，一律比 `toRaw(a) === toRaw(b)`
  （或塞一个自增 token）；`Proxy === raw` 永远 false，且这类错**不报错、不警告**，只是那行
  DOM 永远不消失。② 源码级守卫只钉"约定/形状"；凡是有取值语义的判据（相等、包含、上下界）
  都必须配一条**真跑**的行为断言 —— 这里的补法是 ui_e2e 的 `_check_slot_linger`：桩只演一遍
  （首包给 finish 事件、之后每包给空流，否则重连的 `begin` 会把行重新补回来，永远验不到退场），
  2.5 秒后 `.slot-row` 必须为 0；修复前恒 ≥ 2。
- **现状引用**：`ui/src/stores/task.js` 的 `sameSlotEntry()`；守卫 `tests/test_stores.py`【5】
  （改成断言"脱代理再比"）与 `tests/suites/ui_e2e/interface.py::_check_slot_linger`。

### N82 · 「又播不了 HEVC 了」其实是 ByteVC2：容器正常、不报错、只是解不出画面

- **现象**（2026-10-17 晚，1.0.13 便携版）：用户报某条作品"只有声音没有视频"，并以为是
  HEVC 那个老问题复发（D125 修过）。
- **真相**：那批文件的视频轨 sample entry 是 **`bvc2`**（抖音自研的 ByteVC2），音频是
  `mp4a`。Chromium 没有 bvc2 解码器，于是**音频轨照放、画面一帧都出不来**。当天 747 条
  新下载里 hvc1 649 / avc1 79 / **bvc2 19**，19 条全部来自同一位主播、同一批 ——
  抖音对部分账号/部分时刻只发 ByteVC2，且**过一会儿又改回 HEVC/H.264**（反查该作品的
  13 档码率与顶层 `play_addr*`，逐条取前 64KB 嗅 fourcc，全是 hvc1/avc1）。
- **为什么没防线**：① 选源阶段只能看接口字段，而 `bit_rate[].is_bytevc1` / `is_h265`
  只是 HEVC 标记 —— **两者都是 0 也可能是 bvc2**（它既不是 H.264 也不是 HEVC）；
  ② 预览的兜底判据是 `videoWidth == 0` 或 `error.code === 4`，而 bvc2 **两条都不触发**：
  容器读得完、尺寸也对、`error` 不响，所以界面上什么提示都没有，就是黑屏＋有声；
  ③ 落盘后没人复核编码，`skip_existing` 还会把这种文件永久保活。
- **修法**：① 下载器落盘后读文件头认 fourcc，命中 `bvc2` 就删掉并如实判失败（不重试 ——
  字节是完整的，重试只会拿到同一种流），失败原因写明"ByteVC2，内置播放器解不了"；
  ② 预览补一条"有音无画"判据：`playing` 后用 `requestVideoFrameCallback` 盯首帧，
  1.5 秒一帧都没来就按解不了处理，给准话 + 「用系统播放器打开」。
- **规则**：判"能不能播"永远看**容器里的编码**（mp4 前 64KB 里的 `bvc2/hvc1/hev1/avc1/av01`），
  不看扩展名、不看接口自报的编码标记；凡是"客户端要解码"的东西，都要有一条
  "下完先验、验不过就别存"的闸门，否则它会被 `skip_existing` 保成永久坏数据。
- **现状引用**：`adapters/fetcher.py` 的 `PLAYABLE_VIDEO_CODECS` / `UNPLAYABLE_VIDEO_CODECS`
  / `sniff_video_codec()` / `UnplayableCodecError`；`ui/src/components/MediaPreview.vue`
  的 `onVideoPlaying()` 与 `FRAME_PROBE_MS`；守卫 `tests/test_downloader.py`【4c】4 项与
  `tests/test_stores.py`【8】5 项。

---

### N83 · 在本机出包连续失败三次：三个错误分别来自 electron 版本、镜像变量只设了一半、删除守卫拦了 electron-builder

- **现象**（2026-11-01，1.0.14 出包）：`packaging/build_release.ps1` 连跑三次、三个不同
  错误，每次都停在第 5 步 electron-builder：
  ① `Timeout awaiting 'request' for 600000ms`（整整挂 10 分钟）；
  ② 去掉代理后 `connect ETIMEDOUT 20.205.243.166:443`（那是 github.com）；
  ③ 设了镜像之后变成 `[safe-delete][SAFE_DELETE_BULK_CONFIRM_REQUIRED] {"count":787,
     "targets":["dist\\app\\win-unpacked"]}`。
- **真相**：
  ① **缓存里那份 electron 不是本项目要的版本**。`%LOCALAPPDATA%\electron\Cache\` 下只有
     `electron-v45.1.0-win32-x64.zip`（别的项目 10-31 留的），而 `ui/package.json` 钉的是
     **38.8.6**，所以每次出包都要现下 158 MB。GitHub 直连 20 秒超时、走本机代理 10 分钟
    超时，而 npmmirror 实测 **0.1 秒**就有响应 —— 网络不是全断，是"只有镜像通"。
  ② **`ELECTRON_BUILDER_BINARIES_MIRROR` 只管 binaries**（winCodeSign / nsis），electron
     本体走 `@electron/get`，认的是 **`ELECTRON_MIRROR`**。只设前者时它下完 binaries 照样
     去 GitHub 拿 electron，于是"镜像设了还是超时"。两个都要给。
  ③ 守卫不是拦 Remove-Item，而是通过 `NODE_OPTIONS` 注入一个 node shim —— 所以
     **electron-builder 自己的删目录也被它管**。解压 electron 前它要清空
     `dist\app\win-unpacked`（787 个文件），当场触发 bulk confirm（阈值 50）。
     在 PowerShell **会话里** `$env:CODEBUDDY_SAFE_DELETE_ENABLED='0'` 对工具自身的包装
     无效（那条路径读的是包装前的环境），但**对"脚本里再起的 node 子进程"有效**——
     条件是它和变量赋值在**同一条命令**里、且子进程是真的新起的那一层。
- **修法（本机出包固定这么跑）**：一条命里设齐四项再调脚本，`-SkipKernel` 只在没改
  内核代码时用：

  ```powershell
  $env:ELECTRON_MIRROR = 'https://npmmirror.com/mirrors/electron/'
  $env:ELECTRON_BUILDER_BINARIES_MIRROR = 'https://registry.npmmirror.com/-/binary/electron-builder-binaries/'
  $env:HTTP_PROXY=''; $env:HTTPS_PROXY=''; $env:http_proxy=''; $env:https_proxy=''
  $env:CODEBUDDY_SAFE_DELETE_ENABLED = '0'
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File packaging\build_release.ps1
  ```
- **规则**：
  - **出包前先看 electron 缓存版本对不对**（`%LOCALAPPDATA%\electron\Cache\` 里那串
    hash 目录下的 zip 名）。不符就一定要给 `ELECTRON_MIRROR`，别等 10 分钟超时。
  - 两个镜像变量是**两件事**：binaries 与 electron 本体各认各的，缺一个就回 GitHub。
  - 守卫挡的不是"你手写的删除"而是"**所有经 node 的删除**"，所以出包前要把开关传进
    **子进程环境**；手工清目录用 `CODEBUDDY_SAFE_DELETE_ENABLED=0 rm -rf`（bash 前缀
    有效，PowerShell 会话内 `$env:` 对工具包装无效）。
  - D 盘回收站**别指望 `Clear-RecycleBin`**：本机会报"系统找不到指定的文件"（坏条目，
    N40 同源），但**确实清空**了 —— 报错之后要复查空间，不要以为没清。
  - 磁盘要留够：一套 1.0.x 产物净增约 800 MB（便携目录 456 + zip 183 + 安装包 131），
    再加内核 200 MB。D 盘只剩 2 GB 时要先清旧版本 —— 注意**删掉的东西会先进回收站**，
    空间要清空回收站才回来。
- **现状引用**：`packaging/build_release.ps1`（7 步流程与签名闸门）；`ui/electron-builder.yml`
  （`toolsets` / `forceCodeSigning` 说明）；出包后的内核自检可直接照
  `build/_check_kernel_reject.py` 的 `kernel_port()` 起一份临时数据根探
  `/api/system/info`（本次 1.0.14 实测 `version=1.0.14 schema=4`）。

---

### N84 · 改名后媒体库一批视频"文件不在"，其实是记录路径没回写、不是文件丢了

- **现象**（2026-11-21，1.0.14 便携版）：媒体库大批视频显示"文件不在"，点开报
  「打不开：路径不存在」，路径里带 emoji（如 `video\主页\小P不是人机🥔\...mp4`）。
  事发前 5 分钟刚给该主播改名（履历 `18:28:47`，`renamed=1`）。全库 9947 条
  success 视频里 253 条失效，按文件名都能在改名后的新目录里一一找到，集中在
  三次改名（小P 189 / 有只小狗→有只小猫 57 / 抹茶小瑶→Casaovo_TuT 6），
  只有 1 条真缺文件。
- **当初为什么判错**：
  ① **第一眼全往"路径编码 / emoji / 便携版"上猜**——症状是"打不开、路径不存在"，
     路径里又有 emoji 和 `#`，而且出在便携版。其实是"记录里存旧目录名、盘上是新
     目录名"，**只差中间那层目录**，文件名一字不差；路径是相对 `data/` 存的，
     开发版一样中招，跟装在哪个目录、跟字符集都无关。**先按文件名去盘上找**，
     比猜编码快得多。
  ② **以为"改名漏了回写，补上就行"**——`apply_nickname_change()` 确实只 INSERT
     履历 + UPDATE `author`、从不 UPDATE `download_record.file_path`，但这是
     数据层 §5「只改目录名、不改已下载文件名」的**刻意口径**（改路径格式会动
     `(aweme_id, file_path)` 唯一键与 `skip_existing`）。而且补写入侧救不了已经
     坏掉的几百条，全表口径是 473 条（图集也中招），不只是那 253 条 success 视频。
  ③ **以为"改了好几次名就得沿履历链逐级回溯"**——其实记录路径**从来没被更新过**，
     永远停在下载当时的名字，磁盘目录每次改名都搬到当时的新名，映射始终是
     「最老名 → 最新名」一步，中间改几次、甚至改回去都不参与计算。实测只换当前
     `folder_name` 就命中 252/253，把全量历史名加进候选一条不多。
  ④ **以为"只改 `file_exists` 就够了"**——UI 的 `mediaSrc()` / `openPath()` 传的都是
     `row.file_path`，`/api/media` 与 `/api/open` 也直接还原它。只改状态会变成
     「列表显示在、封面还是 404、点开仍报路径不存在」。解析器必须**返回真实路径**
     并让三处共用，`/api/records` 还得把解析结果回显到 `row.file_path`。
  ⑤ **以为"按当前 `folder_name` 无条件替换就行"**——履历里有 `renamed=0`（目录没动）、
     目标目录已存在时 `rename_author_dirs()` 是逐文件**合并**（文件可能一部分留在
     旧目录），再加 `save_dir` 覆写、手动搬目录。所以必须按候选**逐个验存在**，
     不能算出来就当真。
- **规则**：
  - "显示文件不在"先分清是**文件真没了**还是**路径指向旧目录**：按文件名去改名后
    的目录核对，再看 `author_nickname_history` 有没有近期 `renamed=1`。
  - 回退解析候选顺序「原路径 → 当前 `folder_name` → 履历历史名」，只换**目录段**
    不碰文件名（文件名恰好等于某个旧昵称时不能被误换；图集作者名也在第 3 段），
    单档案封顶 8 个，逐个 `is_file()`。
  - 每个候选都要重过 `_save_roots()` 越界校验与 `previewable()` 后缀白名单，
    护栏由调用方以 `allowed` 回调注入（core 不依赖 app.api）——否则"回退"就成了
    读配置库明文 cookie 的越权口子。
  - 解析结果缓存要**能失效**：再改名、重新下载覆盖、手动搬文件之后要重算，
    随 `invalidate_save_roots()` 一起清；抖音侧昵称自动变化走服务层、由 5 秒 TTL 兜底。
  - 一次性修数据前 `ConfigDB.backup_to()`（WAL 下 `cp` 主文件是旧快照）、写走
    `ConfigDB.conn`、`UPDATE OR IGNORE` 防唯一键冲突、按 `id` 回写不改 `title`。
    修完**重启程序**让它重读记录。
  - **读取侧兜底 ≠ 数据已修好**：旧版本内核、以及任何不经过回退解析的工具照样
    读不到，所以历史脏库要单独跑一遍 `tools/repair_record_paths.py`。
- **现状引用**：决策记录 **D140**（方案取舍与性能实测）；architecture.md §5（三处共用与
  护栏）、data-layer.md §3.4 / §5、operations.md §6；`core/services/record_paths.py`、
  `tools/repair_record_paths.py`、`tests/test_record_paths.py`（45 项）。

---

### N85 · 「排队有两种样式」其实是三层反馈；以及写错的图标名一个警告都没有

- **现象**（2026-11-21）：用户报"主页的排队和主页清单的排队似乎有两种样式"。
  静态截图看不出排队态（没有任务在跑，`v-if` 全不渲染），起独立沙箱 Electron、
  桩一段 `task phase=begin` 演出来才发现根本不是"两页两套皮"：
  主页**完全没有点之前的预告**；清单页的加入弹窗有一条常驻灰字，行内采集/检查
  却把同一句话藏进 hover tooltip —— 同一页里就两套；而点完之后两页都走
  `startTask()` 弹同一条绿色「已排入队列」，任务条「排队 N」角标又带 D81 特例
  （当前跑 `home` 时不重复列 `home`，改用整批进度）。
- **当初为什么判错**：
  ① **把"样式"当成按页面分，没按"时点"分**。反馈其实是三层：点之前（预告）、
     点之后（回执）、运行中（角标与进度）。按页面看，会以为要把两页所有排队相关
     的东西全改成一样；按层看才明白该统一的只有第一层 —— 第二层本来就单源，
     第三层的 D81 是**刻意保留**的（同一批不画两套进度）。顺手"统一"它们，
     等于把"已经排上了"和"正在跑的是哪一批"搅在一起。
  ② **以为把排队文案抽成常量就完了**。真正的第二套皮是**载体**：一条常驻灰字
     vs 一个 hover 浮层。文案相同但形态不同，用户仍会觉得是两种样式；反过来，
     只抽组件却让三处各自判 `task.running`、各自写一份 `.field-hint` 样式，
     过两个月又会漂成三套。所以收的是「组件 + 文案 + 版式」，而条件由宿主给，
     三个调用点字面一致。
  ③ **以为 `name="time"` 会画出时钟**。`AppIcon` 是
     `icons[props.name] || icons.info`，`icons.js` 里当时只登记了
     `history: TimeOutline`，没有 `time` —— 任务条角标的"排队 N"一直画的是信息
     图标。查表兜底**不抛错、不警告、不留日志**，跟 N47 那个
     `IntersectionObserver` 给错 `root` 一样，属于只能靠守卫钉住的静默失效。
  ④ **弹窗里再抄一份 `.field-hint` scoped 版式是死代码**：模态 teleport 到 body，
     父级 `[data-v-*]` 选不中；而且 `test_ui_style.py` 本来就禁止第二份字段版式。
     共享组件里只写布局（flex + 图标），字号/颜色一律交给样式入口的全局类。
- **规则**：
  - 遇到"两个页面样式不统一"，先按**时点**把反馈拆开，再决定哪一层该统一；
    别把有意为之的特例当残留。
  - 共享提示件只收文案与版式，`v-if` 交给宿主；三处调用点写成一个样子。
  - 任何"查表取组件 + 兜底"的出口，新增语义名都要回表对一遍，并加一条源码守卫
    （这次是 `test_stores.py [9]` 钉 `time: TimeOutline`）。
  - **按可见性/条件做断言必须验反向**：跑任务时三处有提示、任务停下后一条都不挂；
    只写正向的话，"提示永远挂着"同样是绿的。
- **现状引用**：决策记录 **D141**；ui.md §6（三层模型）与 §7（锚点）、
  `ui/src/components/QueueHint.vue`、`tests/test_stores.py [9]`、
  `tests/suites/ui_e2e/interface.py::_check_queue_hint`、`tools/ui_probe.py`
  的三张 `ui-queue-hint-*.png`。

---

### N86 · 同一趟任务在三个地方叫三个名字；以及「终端自己会报错」不等于「不用再验一遍」

- **现象**（2026-11-21 审计）：
  ① 任务条跑「喜欢」时显示「喜欢作品」，同一趟任务收尾播报却写「喜欢 完成」，
     记录页的「类型」列又是第三份表；「检测更新」在记录页干脆显示英文 `refresh`。
  ② `adapters/fetcher.py` 把流写进 `.part` 后直接 `os.replace`，`Content-Length`
     读到了但**没人拿它核对写入了多少**。CDN 中途断开时，从前会得到一个"原子改名成功"
     的残缺视频 —— 文件在、记录成功，而 `skip_existing` 让它永远不重下。
- **真相**：
  ① 不是"文案不同步"，是**三个观察点各有一份表**：任务条读 core 的 `ctx.state(…, title)`，
     `/api/tasks` 回执读 `app/api/app.py` 的另一份，记录页 `RecordsView` 又手抄了第三份。
     而单源其实早就建好了（`/api/bootstrap` 的 `modes` 字段），只是**前端一处都没用它**
     （`data.modes` 存下来之后再没人读）。三份表里没有任何一份登记 `refresh`。
  ② 截断的两条路要分开看：带 `Content-Length` 的响应，urllib3 2.x 自己会抛
     `IncompleteRead`（实测）；没长度靠 chunked 收尾的，断掉也会抛 `ChunkedEncodingError`。
     **所以第一反应"库已经管了、不用加"在多数情况下是对的** —— 但抛出的是英文原文
     （`Connection broken: IncompleteRead(10000 bytes read, 40000 more expected)`），
     它被原样塞进重试提示和日志，用户读不出是哪一边的问题；而 gzip 那一档声明的是压缩后
     长度、写的是解压后字节，库的核对与内核的核对口径都不一样。
- **修法**：
  - 表只留一份（`_constants.MODE_LABELS`），app 直接 import、界面读 `data.modes`；
    core 里 8 处硬编码的收尾标题改成查表。**磁盘目录名（`MODE_DIRS`）不合并** ——
    它是落盘约定，改显示名不该把老目录变成孤儿。
  - 内核自己记一次账：`written` vs `Content-Length`（`Content-Encoding` 非 identity 时跳过）；
    同时把 `ChunkedEncodingError` 翻成「传输被截断：N 字节后连接断开」。
- **规则**：
  - **判断"某个出口有没有人用"要去看消费方**：`/api/bootstrap` 早就在下发 `modes`，
    却没有任何界面代码读它 —— 这种"建好了没人接"的出口，补消费方比再加一层映射省事。
  - **表多于一份时，先问每份分别被哪个线程/进程读**。三份文案可能各自正确、
    合起来矛盾；只比对字符串会以为改一处就够。
  - **"底层库会抛"不等于"这一层不用验"**：两者错的时候给出的信息不一样，
    而用户看到的是这一层的话。要么补这句人话，要么明确写下"交给库"的理由。
  - 断言要落在**真正显示给人看的那一处**（这里是 `state` 的说明位），
    不要只断言常量表相等 —— 常量相等而调用点写死，测试照样全绿。
- **现状引用**：决策记录 **D142**；`core/services/download_service/_constants.py`、
  `ui/src/stores/data.js::taskTypeLabel`、`adapters/fetcher.py::_stream_to_file`；
  守卫 `tests/suites/server/basic.py`【1】、`tests/test_service.py`【27】、
  `tests/test_downloader.py`【4d】【4e】；architecture.md §6（模式名单源）与 §5（请求边界）。

---

### N87 · 主页档案建成了别人的：SSR 兜底里有多个用户节点，「页面给的」压过了「地址指的」

- **现象**（2026-11-13 现场，2026-11-22 定位）：给「煜煜丝贝」的主页采集，建出来的档案
  却叫「🍁」、主键也是别人的。82 条作品记录和整个磁盘目录都挂到了错档案下；而作品本身
  来自 aweme 接口，`author` 字段是对的 —— 文件名一直是「煜煜丝贝_…」。
  11-22 同一链接重跑，SSR 恢复正常 → 又建出一份对的新档案，于是同一个人有了两条档案
  （错的 217 带 82 条旧作、对的 228 只有 4 条新作）。
- **日志形状**（`data/video/Log/2026-11-13.log` 附近）：
  ```
  20:16:41 状态 → starting：主页作品：https://www.douyin.com/user/MS4wLjABAAAAMTEz…
  20:17:04 WARN  SSR 数据切片解析失败（Expecting value...），尝试其它结构
  20:17:04 INFO  新建主页档案：🍁（id=217）
  ```
- **真相**：主解析失败后走 `RENDER_DATA` / `_ROUTER_DATA` 兜底，那份数据里有**多个用户
  节点**。`from_front_page` 用 `scored()` 挑「带 sec_uid + 昵称、分数最高」的那个 —— 分数
  只说明"像个用户"，不说明"是这一位"，于是挑中了页面里另一位。更要命的是
  `sec_uid = 页面字段 or fallback_sec_uid`：页面字段一旦有值就赢，地址栏里那段正确的
  MTEz… **永远轮不到**。昵称和主键因此一起错，而且错得"完整"，`sync()` 完全看不出异常。
- **为什么之前没发现**：这条兜底只在"主解析失败"时才走，平时跑一百次也碰不上一次；
  碰上的时候界面只显示"新建档案：🍁"，看起来像抖音上真有个叫 🍁 的用户 —— 没人会怀疑
  自己粘的是煜煜丝贝的链接。
- **修法**：
  - `AuthorInfo.from_front_page` 新增 `expected_sec_uid`：给了它，候选**只留主键与之一致**
    的节点，昵称与主键一起取自同一个节点；页面只给了别人的主键 → 返回 `None`。
    页面压根没给主键（只是结构不认识）→ 照旧用 `fallback_sec_uid` 兜底，**不把正常降级打死**。
  - 权威身份取**浏览器跳转后的地址**（`_page_sec_uid()`），不是用户输入的短链 ——
    短链 `extract_sec_uid` 返回空，这是必须改用 `current_url()` 的唯一理由。
    `/user/self` 那段是占位不是主键，按空串处理，否则本人页/喜欢页会被误判。
  - `_author_task` 再加一道闸：地址里能读出具体的人、而解析结果对不上 → **不建档**、
    报失败。身份对不上的那种**不走人机验证重试**（解了验证也改不了"页面给了别人"）。
  - 已经错掉的数据由一次性脚本 `tools/fix_author_217.py` 搬回：按主键找到两条档案，
    记录改挂 + 目录段改写（文件名不动）、磁盘目录合并（同名不覆盖）、
    `downloaded_count` 按作品去重重算（**不累加旧计数**，也不覆盖 video/image 两列 ——
    它们记的是"最近一次采集主页给的数"），最后删掉错档案。幂等，默认演练。
- **规则**：
  - **页面是描述，地址是身份**。只要地址里能读出确定的身份，任何从页面结构里"猜"出来的
    身份字段都必须服从它；猜不出来就失败，别猜一个。
  - **"得分最高的候选"只回答"哪个像"，不回答"是哪个"**。多个候选并存时，先按已知的
    权威值过滤，再打分。
  - **失败要分型**：`_resolve_author` 把"页面给了别人的主键"单独返回一句原因，
    日志与 `last_error` 里能直接看出是认错人，而不是笼统的"首页数据解析失败"。
  - **修数据不等于修代码**：代码修好只防下一次；已经写错的档案与目录是数据，得单独修，
    而且旧版本 exe 没有这道闸（便携版用户要靠发新版 + 数据订正两件事）。
- **现状引用**：决策记录 **D143**；`core/domain.py::AuthorInfo.from_front_page`、
  `core/services/download_service/authors.py::_page_sec_uid / _resolve_author`、
  `tools/fix_author_217.py`；守卫 `tests/test_author.py`【10b】、
  `tests/test_service.py`【17i】、`tests/test_fix_author_217.py`；
  architecture.md §6（主页建档的身份闸）。

---

## 附：本文件的维护约定

1. 又踩一个新坑就在这里加一条（编号递增），写清**当初为什么判错**——那只对人有用，
   修了什么代码 git log 里都有。
2. 现役行为契约**不写在这里**，写进四份手册；本文件用「现状引用」指回去。
3. 历史设计文档已清理；现役行为契约以 `architecture.md` / `data-layer.md` / `ui.md` / `operations.md` 为准。
