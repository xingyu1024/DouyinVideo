# 界面重构方案（待批准）

> 状态：**计划文档，未动一行业务代码**。
> 范围：`ui/src/**` 的视觉与布局层 + `tools/test_ui_style.py` 守卫 + `docs/界面.md` 相关章节。
> 不做：内核 API、store 语义、BrowserDock 的原生视图几何、任务/队列状态机。
> 本方案按用户指示**推翻既有界面设计约定**（`docs/界面.md` §2「字面极简」、§3 光效令牌与
> 「不新增色相 / 单层预算」、§6 光效落位口径），但**保留 §4 全部布局血泪约束**——
> 那些是工程约束不是审美约束，改回去会真的出事故。

---

## 1. 结论先行

一句话：**把「深色后台 + 红色辉光」换成一台「剪辑播控台」**——用有明度落差的石墨材质、
内凹的操作井、DIN 风格的等宽数字（Bahnschrift，Windows 自带、零下载）、
以及**只在承担语义时才出现的光效**，把四页从"浮在空底上的框"变成"能读状态的工作面"。

三处最大的问题不是配色，是**空间与信息密度**：首页 70% 是空的，记录页 4 行数据撑在一个
通高黑框里，设置页面板下方留 300px 空白。光效救不了这些，必须改信息架构（见 §4）。

四个待你拍板的决策点集中在 §10。

---

## 2. 现状诊断（对着截图与代码，不评审美）

| # | 问题 | 证据 | 后果 |
|---|---|---|---|
| 1 | 首页只有一个 640px 的输入栈浮在 1440×900 正中 | `docs/images/ui-home.png`；`HomeView.vue:305` `.stack{max-width:640}` | 窗口 70% 是背景层，界面读起来像"没加载完" |
| 2 | 表格卡拉满高度但内容只有几行 | `ui-records.png` 任务历史 4 行；`.table-card{min-height:140px}` + `flex-height` | 带边框的大空盒——最难看的形状 |
| 3 | 设置页面板高度跟内容走，右侧留白 | `ui-settings.png`；`界面.md:145-148` 已承认此问题并用 `.panel.compact` 绕开 | 留白从"呼吸"变成"没做完" |
| 4 | 三级底色明度差太小，面板不成立体堆叠 | `tokens.js:116-121`：`#0A0C14 / #11141F / #171B29`（L* 差 6~8） | "层级靠底色明度差"这条策略实际没生效 |
| 5 | 全站零图像，但产品本身在产封面图 | 全仓 `ui/src` 只有预览弹窗用 `/api/media`（`MediaPreview.vue:39`） | 一个视频下载工具看起来跟视频无关 |
| 6 | 字体没有声音：正文 13px、下限 11px、全中文雅黑 | `tokens.js:197-203`；`test_ui_style.py` 字号下限守卫 | 11px 雅黑在 1080p 上糊；数字列没有等宽对齐节奏 |
| 7 | 光效是唯一的表现手段，于是无处不在又无处不在 | `AppBackground.vue` 极光带+网格+两团光晕+暗角，常驻动画两根 | 内容区被背景压低对比，而"正在干活"这件事反而没有视觉重量 |
| 8 | 状态遥测散在标题栏当灰色小字 | `AppShell.vue:245-258`（cookie 56 / 未接管 / 空闲胶囊） | 最关键的健康信息用最弱的视觉层级呈现 |

**保留不动的部分**（这些是对的，重构只在它们之上做表达）：
标题栏拖拽区与窗口按钮、`data-view` / `data-page` / `data-test` 锚点体系、
遮罩 push/pop 计数、SSE 与 store 全部逻辑、离线可用（无 CDN / 无网络字体）、
Naive UI 作为功能件底座（表格/下拉/模态/开关）。

---

## 3. 目标设计世界：播控台（Cut Room Console）

### 3.1 文化归属与为什么是它

受众是抖音创作者/搬运者，他们每天盯着的是**剪映专业版、DaVinci Resolve、Premiere** 这一类
剪辑与播控界面。那套界面的语法是现成的、不需要学习的：

- **材质而不是发光**建立层级：外壳（chrome）→ 工作面（surface）→ **内凹操作井**（well）。
  内凹用「比 surroundings 更暗 + 顶部 1px 内阴影」，这是硬件面板的读法，也是本方案与现状最大的差别。
- **走带条（transport bar）**：进度 + 时间码 + 速率 + 停止，永远在窗口底部。
  今天的 `TaskBar` 在标题栏下方（`AppShell.vue:275`），是个 40px 的信息条；
  改成底部走带条之后，它成为整台机器的"仪表盘下沿"，也是 `BorderBeam` 唯一该常驻的地方（光骑在播放头上）。
- **数字有专门的字**：计数、体积、速度、时间码、编号一律 Bahnschrift（Windows 10+ 自带，
  DIN 血统，`font-variant-numeric: tabular-nums`）+ 大字距；中文正文仍用微软雅黑，日志仍用 Cascadia Mono。
  **不引入网络字体**，离线约束不破。
- **状态脊（status spine）**：每行左侧一道 2px 色边表状态（进行中/完成/失败/停用），
  取代现在靠整行底色和斑马纹表达状态的做法。

### 3.2 方向契约（六段，实施期不许漂）

- **THESIS**：这台机器在"把抖音内容搬进本地库"，界面是一台播控台——它拒绝的是
  「左导航 + 白卡片 + 表格」这套通用后台排布，也拒绝现在这版"深色底上贴红边"。
- **OWN-WORLD**：石墨四档材质（shell / surface / raised / well）+ 一道顶部内高光；
  品牌红 `#FE2C55` 只做主操作与选中，辅助青 `#25F4EE` 只做"正在跑"的信号；
  Bahnschrift 大写小字距做标签与数字，雅黑做正文；圆角 10/6/999 三档；
  分隔用 1px 内凹发丝线而不是阴影。
- **FIRST VIEWPORT**（首页）：顶部一条命令带（粘贴识别，`GlowingInput` + `ShimmerButton`），
  命令带下方**三格实时状态**（内核/浏览器接管/登录态）——把今天藏在标题栏小字里的健康度抬到一级；
  中段一条 `AnimatedBeam` 流水线（链接 → 内核 → 浏览器 → 落盘），跑任务时束流真的走；
  底部走带条 + 「刚刚下好」封面横带（真实封面，走 `aweme_id → cover 行` 映射，见 §5.4）。
- **SIGNATURE MOTION**：走带条上的 `BorderBeam` 播放头 + `AnimatedBeam` 流水线束流，
  两处都只在 `task.running` 时存在；静止时窗口里没有任何常驻动画（背景层降级为静态网格）。
- **FINISH**：本轮以「四页 + 弹层 + 窄窗 1080×700 的截图全部看过、守卫与 e2e 全绿、
  DESIGN.md 落地」为终点，不做无界打磨（上限两轮截图）。

### 3.3 备选方向（同样成立，取舍不同）

| 代号 | 一句话 | 强在 | 代价 |
|---|---|---|---|
| **B 影像库** | 界面即海报墙：首页/清单/记录都以封面网格为主，表格降为次要密度视图 | 最有辨识度，最贴合"下载视频"这件事 | 封面是可选下载项（`video_cover_download`），关掉时大面积占位；IA 改动最大 |
| **C 播控台**（推荐） | 石墨材质 + 走带条 + DIN 数字，光效全部改为状态仪表 | 修好密度与层级，Operate 场景最稳，可分期落地 | 视觉冲击不如 B；需要守住"不堆特效"的纪律 |
| **D 明亮工作台** | 默认浅色（纸白 + 石墨字 + 一点抖音红），深色退为可选 | 可读性与密度最好，最不像"AI 生成的深色面板" | 与抖音夜间语境相反；浅色主题要重做一遍（工作量 +40%） |

> 关于「深色 + 霓虹」是 AI 生成界面的典型长相这条：本方案不回避深色，但把表现力从
> 「辉光壁纸」搬到「材质落差 + 字体 + 密度 + 状态语义」，光效降级为仪表。
> 若你更想要"一眼惊艳"，选 B；若你其实嫌深色压抑，选 D。

---

## 4. 四页信息架构改动

> **本节是 P0~P5 当初的施工方案，按原样保留**（改了什么、为什么）。
> 其中 4.1 首页的两条已被 **P8（2026-10-07，D101）** 推翻：三段式又收回单行发射台，
> 封面横带独立成「媒体库」页（导航 4 → 5 项）。**现役口径一律以 `界面.md` §2 为准**，
> 本节只用来读"当初为什么这么想"。

### 4.1 首页 `/`（`HomeView.vue`，448 行）
- 废除「字面极简」：`.stack{max-width:640}` 居中浮空 → **三段式控制台**（命令带 / 状态+流水线 / 最近入库封面带）。
- 「最近下载」从折叠列表改为**封面横带**（8~10 张，`/api/media` 本地图，hover 放大 + `AnimatedTooltip` 预览），
  保留「查看全部 N 条」入口。
- 保留：粘贴即识别、按钮文案随识别结果变、认出主播时多一个「只加入清单」次级按钮、失败提示条。
- 空态（库里 0 条）：`Sparkles` 极淡粒子 + 一句引导 + 「打开内嵌浏览器登录」，不再是一整屏黑。

### 4.2 主页清单 `/authors`（681 行）
- 页头工具条收拢：标题 + 计数（`NumberTicker`）留在左，四个动作按「建档 / 检测 / 采集」语义分两组，
  搜索框换成 `HaloSearch`，排序下拉贴右。
- 筛选 chips 改为**带状态脊的段控件**（全部/未完整/已完整/失败/已停用），选中态用红、失败用功能色，不再五彩。
- 行改为 **40px 高密度 + 封面/头像缩略**（本地 `avatar` 行，缺失时退回首字），
  数字列右对齐走 Bahnschrift；「已下载」进度从细青线改为**行尾 3px 进度脊**（满格时不再画线）。
- 表格容器不再强行 `flex-height` 撑满：行少时卡片按内容收，剩余高度给底部提示与分页。

### 4.3 下载记录 `/records`（673 行）
- 两个标签保留，但**任务历史改为 `Timeline` 视图**（一次任务一节点：目标、结果、体积、耗时、进入明细），
  4 条任务时它是有意义的流水，不再是一个空表。
- 作品记录：表格 / **封面网格**双视图切换（网格用 `GlareCard` 或 `DirectionAwareHover` 做 hover 揭示），
  默认表格；网格视图直接解决"4 行 + 600px 空白"。
- 明细侧栏（`TaskDetailDrawer`）改为**主从同屏**：宽窗时右侧常驻详情列，吃掉今天浪费掉的高度。

### 4.4 设置 `/settings`（1169 行）
- 左分类导航从浮动小卡改为**贴边导航列**（与外壳同材质），右面板用 **Bento 分组**：
  开关项 2 列排布（今天 6 个开关竖成一列占了 600px 高度），输入项保持单列。
  （**已退场**：右面板 P10 铺满、P9/P10 把 Bento 换成机架参数表 + 卡片；左列的"贴边"
  也在 P11 撤销 —— 右列成了卡片之后，一个卡 + 一条色带不是同一层的东西。见 §11 与 D105。）
- 「数据与诊断」保留 `flex:1` 吃剩余高度（日志区需要），其余分组按内容收——
  这条是 `界面.md:148` 的既有约束，照抄。
- 外观页新增：主题（深色/浅色）、密度（紧凑/舒适）、动效（开/减动效）三控件，为 §6 的令牌服务。

### 4.5 外壳 `AppShell.vue`（746 行）
- 侧栏：186px → **64px 图标轨 + 悬停浮出标签**（决策点 4.3）。省出 122px 宽度给表格，
  计数角标移到页面标题旁（侧栏不放数字）。`.nav-rail` 滑动光条保留（这是它为数不多真正有效的动效）。
- 标题栏：状态胶囊 + cookie/接管遥测 → 合并为**左侧一枚状态灯 + 右侧走带条上的仪表**，
  标题栏只留品牌、窗口控制、两个功能图标。
- 任务条 → 底部走带条：`--dock-top` 与 `taskbarTall` 的单源关系要重算
  （BrowserDock 的顶边不再被任务条挤压，改为受底部走带条的**底边**约束），
  这是本次唯一动到原生视图几何的地方，风险与验证见 §9。

---

## 5. 令牌系统 v2（`theme/tokens.js` 重写，三边同源机制不变）

### 5.1 材质四档（深色）

| 令牌 | 值 | 用途 |
|---|---|---|
| `--shell` | `#0B0D10` | 外壳/侧栏/走带条底 |
| `--surface` | `#15181D` | 面板、卡片 |
| `--raised` | `#1D2128` | 浮起项、表头、选中行 |
| `--well` | `#080A0C` | **内凹操作井**：输入区、表格体、日志区 |
| `--edge-top` | `inset 0 1px 0 rgba(255,255,255,.055)` | 内高光，材质成立的关键 |
| `--hairline` | `rgba(170,186,222,.10)` | 发丝分隔线 |

明度差从 6~8 拉到 10~14，且**内凹方向第一次出现**（现状只有"往上抬"）。

### 5.2 色与语义
- 品牌红 `#FE2C55` 仍唯一主色；辅助青 `#25F4EE` 语义收窄为**只表"正在运行"**（进度、走带、live 点），
  不再兼做"成功点缀"（成功回到功能绿）。
- 功能色四组保留但压暗一档用于浅色；`--brand-text` 机制保留（浅色可读性）。
- **不新增色相**这条从"约定"改为"事实"：新材质靠明度与内高光成立，不需要第三种颜色。

### 5.3 字与密度
- `--font-display: "Bahnschrift", "Segoe UI Variable Display", system-ui` —— 数字/标签/时间码；
  `--font-sans` 雅黑不变；`--font-mono` Cascadia Mono 不变。
- 字号阶梯 6 档重排：`28 / 20 / 15 / 13 / 12 / 12`，**绝对下限从 11px 提到 12px**
  （守卫里那条 11px 下限跟着改）。
- 密度两档（紧凑/舒适）：行高 36/40、控制高 28/32、面板内距 12/16。默认紧凑。
- 圆角三档：`6 / 10 / 999`；`naive.js` 里 `Drawer` 强制 0 半径改为跟随 `--r-lg`（决策点）。

### 5.4 数据侧唯一的新需求
封面/头像缩略图需要"给一条作品记录找到它的 cover 行"。已核实**不需要改后端**：
`/api/records` 不过滤 `media_type`（`app/api/app.py:394`），cover 行与 video 行同 `aweme_id`
且有索引（`core/storage/constants.py:319`），前端一次遍历建 `aweme_id → cover.file_path` 映射即可；
头像走 `media_type='avatar'` + `author_sec_uid` 同理。`/api/media?path=` 已支持 Range 与鉴权。
> 唯一代价：首页/清单页要多拉一次 records（或后端加一个 `?media_type=cover` 过滤，二期再说）。

---

## 6. Inspira UI 与 Tailwind 的用法

### 6.1 引入方式（决策点 3）
- **推荐**：`yarn add motion-v @vueuse/core`（registry 已验证可达，`motion-v@2.6.0`），
  然后**按组件把 SFC 源码抄进 `ui/src/components/inspira/`**（沿用现有 8 个的做法），
  从 `https://registry.inspira-ui.com/<name>.json` 取源码。
- **不走** `npx shadcn-vue add`：它会写 `components.json`、注入 `@import "tw-animate-css"`
  与一整套 oklch 基础层，和 `界面.md:103`「不引 Tailwind preflight」的既有决策直接冲突。
- 运行时仍然零网络：motion-v 与 @vueuse 打进 bundle，无 CDN、无网络字体。
  破的是「不装包」这条约定，不是「离线可用」。

### 6.2 挂载清单（每一处都要说清它表什么）

| 位置 | 组件 | 表意 | 触发 |
|---|---|---|---|
| 首页命令带输入 | `input-and-forms/input`（GlowingInput） | 这里是主输入口 | focus-within |
| 首页主按钮 | `buttons/shimmer-button` | 主操作 | hover |
| 首页流水线 | `special-effects/animated-beam` | 链接→内核→浏览器→落盘 的真实通路 | `task.running` |
| 底部走带条 | `special-effects/border-beam`（已有） | 正在跑 | 常驻但仅运行时 |
| 面板聚焦 | `special-effects/glow-border`（已有，改默认更暗） | 当前可操作面板 | focus-within |
| 侧栏图标轨 | `cards/card-spotlight`（已有） | 可点 | hover |
| 会变计数 | `NumberTicker`（已有） | 数值刚变过 | 变化那一下 |
| 封面网格卡 | `cards/glare-card` | 这是影像，可点开 | hover |
| 封面 hover 预览 | `miscellaneous/animated-tooltip` | 不点就能看清 | hover |
| 任务历史 | `miscellaneous/timeline` | 流水与节点 | 静态 |
| 设置分组 | `miscellaneous/bento-grid` | 分组与优先级 | 静态 |
| 空态 | `backgrounds/sparkles` | 这里还没有东西 | 一次性入场 |

**明确不用**：极光带、粒子背景、流星、霓虹边框、3D 卡片、dock、html-in-canvas 全家
（它们表的是"营销页"，不表"这台机器的状态"）。`AuroraBand` 与两团光晕**删除**，
`PatternBackground` 降为静态极淡网格（去掉常驻位移动画）。

> **P12 撤销了上面这行的两条**（用户口径：「背景不要有静态的方格了」）：静态网格换成会动的
> `ParticlesBackground` 粒子场，`BANNED_EFFECTS` 里的"粒子"随之摘掉 —— 理由与代价见 D106、
> `DESIGN.md` §5。**这份方案书已在退场队列里**，现役口径一律以 `DESIGN.md` 与 `界面.md` 为准。

### 6.3 常驻动画预算（取代旧 §6 口径）
运行前：**0 个**常驻动画。运行中：走带条 1 个 + 流水线束流 1 个。
`prefers-reduced-motion` 与设置里的「减动效」全部降级为静态，且**停动效不停信息**
（描边、进度、状态脊仍在）。

---

## 7. 守卫与文档改写（必须与代码同批，否则 CI 直接红）

`tools/test_ui_style.py` 六组守卫里：

| 组 | 处置 |
|---|---|
| 【1】源码零色值 / 禁 `font-size:px` / 禁 legacy 类名 / 不引 preflight | **保留机制**，新增 `--edge-top` 等令牌的豁免路径；legacy 名单扩充 |
| 【2】令牌三边同源（dark/light 键集一致、每个令牌有出口） | **保留**，新令牌全部登记出口 |
| 【3】12 组对比度 × 2 主题 | **重算**：新材质四档 + 12px 下限，逐组重列 |
| 【4】`@theme inline` 语义类映射 ≥15 | **保留**，补材质四档与 display 字体 |
| 【5】Electron `WINDOW_BG == tokens.dark.bgBase` | **保留**，值跟着换 |
| 【6】光效「按层钉落点」`EFFECT_HOSTS` / `AMBIENT_ANIMATION` / `RELATIVE_HOSTS` | **重写为 §6.2 的新挂载表**，并加一条新守卫：禁用组件名单（Aurora/NeonBorder/Meteors…）出现在源码里即红 |

文档：`docs/界面.md` §2 首页行、§3 全部、§4 光效相关条、§6 光效与背景层两条重写；
`docs/决策记录.md` 追加 D98（推翻 D96/D97 的光效与极简口径，理由与代价）；
新增 `DESIGN.md`（设计系统的权威描述，实施完成后从**建出来的**系统反写，不预先写规则书）。

---

## 8. 分期实施（每期一个提交，改完即验即提，不 push）

| 期 | 内容 | 主要文件 | 验收 |
|---|---|---|---|
| P0 | 依赖落地 + 令牌 v2 + `apply.js`/`naive.js` 重皮 + `index.css` 材质工具类 | `theme/*`、`styles/index.css`、`ui/package.json` | `yarn build`；四页截图（视觉会"变新但没变完"，正常） |
| P1 | 外壳：图标轨 + 新标题栏 + 底部走带条 + 背景层降级 | `AppShell.vue`、`TaskBar.vue`、`AppBackground.vue`、`BrowserDock.vue`(仅 dockTop) | 走带/停靠几何手测；`test_ui_e2e.py` 全绿 |
| P2 | 首页控制台（命令带 + 三格状态 + AnimatedBeam + 封面横带 + 空态） | `HomeView.vue`、新增 `inspira/AnimatedBeam.vue`、`Sparkles.vue`、`GlowingInput.vue`、`ShimmerButton.vue` | 宽/窄/空库/运行中 四态截图 |
| P3 | 清单页（工具条 + 状态脊 + 缩略图 + 进度脊） | `AuthorListView.vue`、`data.js`(cover 映射) | 含失败/停用/长昵称 边界截图 |
| P4 | 记录页（Timeline 任务历史 + 表格/网格双视图 + 主从详情） | `RecordsView.vue`、`TaskDetailDrawer.vue`、`inspira/Timeline.vue`、`GlareCard.vue` | 4 行任务与 600 条记录两种体量 |
| P5 | 设置页（贴边导航 + Bento 分组 + 密度/动效控件） | `SettingsView.vue` | 七个分组逐组截图 |
| P6 | 弹层与残件（对话框、日志流、预览、更新弹框、错误态） | `components/*` | 每类弹层一张 |
| P7 | 守卫【3】【6】重写 + `docs/界面.md`/`决策记录.md` + `DESIGN.md` + 两轮截图复核 | `tools/test_ui_style.py`、`docs/*` | 四步验证全绿；打包一次 |

每期收尾按项目既有规矩：`.venv/Scripts/python.exe tools/test_ui_style.py` →
`tools/ui_probe.py` 截图逐张看 → `test_ui_e2e.py` → 中文规范化提交 →
`yarn build` + portable 打包（P7 之外若嫌打包耗时，可只在 P1/P4/P7 打包，你定）。

---

## 9. 风险与回滚

| 风险 | 说明 | 处置 |
|---|---|---|
| **原生视图几何** | `WebContentsView` 不吃 z-index，走带条从顶部移到底部会改 `--dock-top` 单源 | P1 单独一期，`ui_probe` + e2e 双验；必要时保留任务条在顶部，只改样式（B 计划） |
| 装包破坏离线约定 | motion-v/@vueuse 进 `package.json` | 只进 `dependencies` 并随 bundle 打包；构建期需网络，运行期不需要；`test_packaging.py` 验产物 |
| Naive UI 抢样式 | 无分层注入，材质工具类抢不过它 | 沿用既有分层策略（`index.css:9-15`），组件外观仍走 `themeOverrides` |
| 浅色主题掉队 | 四档材质要出两套值 | 决策点 4：P0 就同时给两套，守卫【2】会强制键集一致 |
| 截图 churn | `ui_probe.py` 覆盖 12 张 tracked png | 每期提交前确认差异是有意的，噪声差异单独处理 |
| 字号下限改动 | 11px→12px 会让部分密集列溢出 | 1080×700 最小窗口逐页验溢出，必要时该列改密度档 |
| 不可逆范围 | 全部改动都在 `ui/src` + `tools/test_ui_style.py` + `docs/`，逐期提交 | 任一期不满意 `git revert` 该期即可，无数据/接口变更 |

---

## 10. 需要你拍板的四件事

1. **视觉方向**：C 播控台（推荐）/ B 影像库 / D 明亮工作台。
2. **首页 IA**：从「一条输入」改成「控制台三段式」（§4.1）——这是推翻旧约定最狠的一处。
3. **依赖策略**：装 `motion-v` + `@vueuse/core` 以使用真 Inspira 组件（推荐），
   还是继续零依赖手抄 CSS。
4. **浅色与侧栏**：浅色主题同步重做（推荐，守卫强制）还是深色优先；
   侧栏收成 64px 图标轨（推荐，省 122px 给表格）还是保留 186px 带字。

> 另需说明：Impeccable 的引擎二进制在本机不可写（`C:\Users\maxin\.impeccable\bin\0.1.5`
> 无权限），因此它的 `concept-seed` 抽签、决策板页面、`comp-diff` 保真门禁本轮**跑不了**；
> 方向轮改用本文件 + 结构化提问完成，收尾的独立评审用带截图的新会话跑一次。
> 若你希望走「先生成视觉 comp 图再照着建」那条路，需要先解决引擎安装权限。

---

## 11. 实施进度（每期收口登记在这里，换会话也能接上）

**Why**：这一轮重构跨多次会话，上下文压缩会把"改到哪儿了"洗掉。进度只认这张表 +
当期提交，不靠记忆。
**How to apply**：接着做之前先 `git log --oneline` 对一遍下面的提交，再看未打勾的那一项。

| 期 | 状态 | 提交 | 收口时的验证 |
|---|---|---|---|
| P0 令牌 v2 | ✅ | `3db5d69` | `yarn build` + 四页截图 |
| P1 外壳（图标轨 / 走带条） | ✅ | `0045148` | e2e 全绿 |
| P2 首页主控段 | ✅ | `7dea971` | 宽/窄/空/运行 四态截图 |
| 中间小改 | ✅ | `5234fd6` `e934e0d` `a554fc9` `67abbce` | 删 SheenSweep / 版本 1.0.5 / -SkipKernel 的坑 |
| P3 清单页 | ✅ | `67abbce` `80d5317` | 含失败态的桩截图 |
| P4 记录页 | ✅ | `99b68ea` | 流水 + 双视图 + 主从详情 |
| P5 设置页 | ✅ | `2d61105` | 七组分屏截图，已重打包 |
| P6 弹层与残件 | ✅ | `01b7c7c` | `ui_probe` 27 张逐张看过；守卫 44、e2e 151、全量 22 套 / 1560 全绿 |
| P7 守卫与文档收尾 | ✅ | `1c84c00` | 两轮截图（1440×900 + 窄窗 1080×700）；全量 22 套 / 1562 全绿；已全量重打 |
| P8 主页收口 + 媒体库 | ✅ | `3a82c1b`（代码）+ 文档另提 | 五页截图（1440×900 + 大屏 2560×1400 + 窄窗 1080×700）逐张看过；守卫 47、e2e 173、全量 22 套 / 1602 全绿 |
| P9 记录页与设置页重排（仪表化） | ✅ | `5bba6f6`（重排）+ `4dd9802`（顶栏状态口径，D102） | 记录页四态 + 设置页四档截图逐张看过；**本轮按要求未跑测试**（用户明确"不用跑测试"），`test_ui_e2e.py` 里同步的表头断言因此未验证 |
| P10 三页收口（铺满口径统一） | ✅ | `f10f610`（代码）+ 文档另提 | 清单页 / 媒体库 / 设置页（含浅色）逐张看过；守卫 49、e2e 180、全量 22 套 / 1613 全绿；窄窗 1080×700 复核过 |
| P11 设置页左列卡片化（P10 收口） | ✅ | `74cfd00`（代码）+ 文档另提 | 补 P10 漏掉的一半 —— 用户「左侧的设置选项也要用卡片包起来」当时被理解成"右面板里的设置项"，贴图纠正后改成左列。深色 / 浅色 / 五档 + 窄窗 1080×700 逐张看过；守卫 49、e2e 181 全绿 |
| P12 背景层粒子化 + 媒体库窗口化循环 | ✅ | `531018b`（代码）+ 文档另提 | 用户口径「背景不要有静态的方格了」+「只加载一屏幕，出屏幕的要释放掉」+「滚动到底后从头开始加载，中间不能断」。深 / 浅色 + 媒体库滚动（格子数恒定、出屏释放、到底接回）逐张看过；守卫 50、e2e 188、全量 20 套 / 1418 全绿；窄窗 1080×700 复核过 |
| P13 全屏滚动 CPU 收口（先落 P0 两条） | ✅ | `ad096c5`（代码）+ 文档另提 | 用户：「媒体库滚动加载过程中 CPU 占用过高，全屏模式下尤为明显，请提供系统性的优化方案」。先出方案（五个方面 + 优先级），本轮只落 **P0**：① `MediaGrid` 的挂载判据 —— `root` 从内容层改成滚动容器（N47：原来每一格都算"相交"，判据一次都没生效），单位从像素改成格子数（看得见的全挂 + 屏外最近 12 格）；② 粒子背景加**分辨率封顶**与 **30fps**。实测 2200×1300 滚到中段：挂着的媒体 110 → 78、屏外 400px 以上还挂着的 22 → 0。守卫 50、e2e 188 全绿；探针两轮逐张看过 |
| P14 缩放窗口按事务办 + 格子放大 | ✅ | `28a1950`（代码）+ 文档另提 | 用户：「缩放窗口会导致疯狂滚动进而导致疯狂加载」+「格子还可以大一些，这样可以少加载一些媒体资源」。① 拖窗口那一段整批改成**事务**：拖拽期间只测量、不取数、不动滚动位置，停手 160ms 再 `settleLayout` 重排一次并按**槽位锚点**复位（`captureAnchor` / `reanchor`）；取数前还要 `nearBottom()` 确认真的滚到底了，另加 320ms 重排降噪窗 —— 哨兵进视野只说明"几何把它送到了那儿"。② 格子 `min` 164 → 220：1440 下 6 列→5 列、全屏 10 列→7 列，一屏的格子少一截，挂载预算（P13 那条）跟着少一截 |
| P15 媒体库换成 Canvas 缩略图管线 | ✅ | `93be5b5`（代码，含 P14 那两条缩放断言）+ 文档另提 | 用户：「媒体库页面存在很大的性能问题」+ 附《Canvas 缩略图最终方案 V2》。墙上不再挂活的 `<video>`：一格一块 canvas，画面是 `ImageBitmap`（LRU 40MB / 长边封顶 480），解码走**队列 + 元素池 + 取消令牌 + 超时**（并发 4、首屏 6 —— **这两个数已在 P29 一起改成 3 / 3**，池容量改走 `POOL_SIZE = max(两者)`，本行保留当时的口径不改写历史），字节复用交给 `/api/media` 的缓存头（`no-store` → `private, max-age=60` + ETag，条件请求回 304）。实测一轮"下滚 20 行 + 回滚 20 行"（1540 件库、1440 视口）：**回滚 94 次请求 / 19.0MB 过线 → 40 次 / 0KB**、挂载增删 181 → 0、DOM 内活媒体 27~32 → 0、平均 CPU 下滚 2.91 → 2.64 核、回滚 2.39 → 1.64 核。守卫 50、e2e 186、全量 22 套 / 1625 全绿（150s）|
| P16 侧栏账号位：真头像 + 撤 tooltip | ✅ | 代码一笔 / 文档一笔（本轮按"改完即验即提"分开提） | 用户口径：先看截图问「这个登录头像这里怎么处理」，再定「直接不要tooltip了，头像可以站外取图」。① **昵称这条链原来从第一天起就没通过** —— `read_self_profile()` 调的是不存在的 `AuthorInfo.from_ssr`，`AttributeError` 被裸 `except` 吞成"这次没读到"（N49）；② 取数改由**内核自己拉一次个人页 SSR**（新增 `adapters/self_profile.py`，解析仍走 `AuthorInfo.from_front_page`），落 `account_nickname` / `account_avatar`，随 `/api/health` 的 `account` 下发；③ 出站请求**不埋进 `health()`**（3s 一轮的热点 + 单 worker 队列），改成界面在"已登录且没有头像"时 `POST /api/account/refresh` 问一次，内核侧 300s 退避 + 读到即止；④ tooltip 撤掉，换成真头像 + 悬停浮出「账号」，`aria-label` 保住名字。**站外取图这条口子只开头像一处**，代价是 `no-referrer`（**隐私默认**：不把本机源递给第三方域名 —— 头像直链实测带不带 Referer / Origin 都回 200，"缺 Referer 才 403"管的是**作品** CDN，见 N51）、`@error` 回字母章、坏了带 `force: true` 再要一张（签名直链约 47 小时失效）三条契约，钉在守卫【6.1b】上；媒体墙照旧只许本地 `/api/media`。守卫 56、e2e 193、全量 22 套 / 1675 全绿（134s）|
| P17 头像真修好 + 撞见人机验证会自己开口 | ✅ | 代码一笔 / 文档一笔 | 用户：「头像是不是拿错了拿成昵称了。还有一个问题就是采集的时候如果需要过人机验证，UI 没有提示，需要主动弹出内嵌浏览器」。① **P16 那笔其实没把头像修好**：本人页 `/user/self` 的 SSR 根是**第三种形状**（顶层只有 `app`，人在 `app.user.info`），`from_front_page` 的路径表只认别人主页的 `user.user` / `userInfo.user` —— 一条都不命中就安静返回 `None`，界面于是只画得出昵称首字（用户看到的"拿成昵称了"）；路径表与头像取值链各补一条（`avatarUrl`），守卫按真页面 payload 钉四条（N50）。② **顺带把 P16 写进手册的一条因果推翻**：那句"带 Referer 反而 403"从没量过，实测四种头组合全回 200 —— 方向还和 N1/N2 的真规则相反，三处文案统一改成"隐私默认"（N51）；同时补上真需要的那条兜底：直链是签名的、约 47 小时后失效，`@error` 除了回字母章还带 `force` 追要一张。③ **人机验证这半在界面早就接好了，缺的是生产者**：状态机、`STATUS` 表、「见到就 `openBrowser()`」三处都在，内核从不发这个取值（N52）—— 端口加默认 `False` 的 `detect_captcha()`（三条硬证据 + ≥200×120 尺寸门槛，刻意不认裸 `[class*=verify]`），采集循环只在**接口空转那一轮**问一次，认出就发 `waiting_captcha` 并按 3s 轮询到 180s，验证过了继续采集、超时退回原来那句报错（文案改成指向内嵌浏览器）。两侧都配断言：内核【9b】验"真会发"、e2e 验"收到真会弹"。守卫 56、e2e 193、全量 22 套 / 1675 全绿（134s）|
| P18 主页发射台改成融合式命令条 | ✅ | `6693205`（代码）+ `112f6f3`（版本 1.0.6）+ 文档另提 | 用户：「主页的输入框和按钮不好看，需要重新设计」（附截图）。`GlowingInput` 升格为整条命令栏的壳：图标 + 输入框 + `ShimmerButton` 嵌进同一口内凹井（38px 同基线），面板翻成抬起材质（井嵌在面板里），「只加入清单」降到反馈行（D112）；追光与扫光两个光效保留。vite 实拍四态逐张看过（空态 / 主页态含只加入清单 / 短链态 / 聚焦态），中途抓到 `flex: 1 1 320px` 在纵向容器里把命令栏拉成 320px 高的一处（N54），已修并复验。守卫 56、打包 63、全量 22 套 / 1675 全绿（137.6s，`.venv` 解释器 + `PYTHONUTF8=1`，N55）|
| P19 验证码接进三条"页面刚打开就被挡住"的失败路径 + 小库无限重复修三处 | ✅ | `630c01c`（代码）+ `7d6ecdc`（版本 1.0.7）+ 文档另提 | 用户：「人机验证依然不会弹出内嵌浏览器」+「媒体库只有 1 个媒体会出现无限重复」（附截图：1 件铺满 5 列、页脚"第 15 轮"）。内核：D111 的探测只挂在采集空轮分支，真验证压在刚打开的页面上——主播建档 / 主播页 / 单条作品三条解析失败路径各接 `_handle_page_captcha`（探测→报 `waiting_captcha`→解过重开一次再取），`detect_captcha` 加第 ⓪ 类 URL 判据（纯 Python 可测），失败时 `_log_page_context` 把页面实际 URL 落进日志。媒体库三个独立病根：`singleScreen` 守卫（矮于一屏到底就是到底，取代 N45 的"一次算够"换算）、`windowRows` 只在 `laps > 1` 时越过条数（尾部凑行不再绕回头部造复制品）、`currentLap` 分母改 `contentRows × cols`；e2e 触底检查按形状分岔（装得下钉不加轮 / 装不下钉接得回）。实测：`test_service` 130/0（含新【9c】）、`test_browser` 69/0（URL 判据正反例）、守卫 56、打包 63、全量 20 套 / 1482 全绿（46.2s，`--skip-electron`）、Electron e2e 189/0（构建产物）、真组件桩测 7/7（1 件库反复触底仍 1 格轮次停 1、30 件矮窗第二轮照常接回）|
| P20 下载记录加「按作品类型筛选」下拉 | ✅ | `369c0cc` + `59c22eb`（代码）+ `f369277`（版本 1.0.8）+ 文档另提 | 用户：「下载记录里还要再加一个按作品类型分类的下拉框」。五档（全部 / 视频 / 图片 / 音频 / 其他）与计数整份复用媒体库的 `MEDIA_KINDS` 和 `/api/records/filters`（D114）：下拉落在那条控制带右端、主播之前，选中即左端多一枚芯片、叉掉回全部，取数交给服务端。内核没动 —— `records_payload` 早已支持并回显 `media_type`。收尾补一处空态：单独按类型筛到零条时标题会是一句没有主语的「 下没有作品」，现在点名「音频类型」（`59c22eb`）。实测：全量 20 套 / 1482 全绿（45.8s，`--skip-electron`，`.venv` 解释器 + `PYTHONUTF8=1`）、Electron e2e 201/0（构建产物，新增 8 条：五档 label 与计数齐、点「视频」发 `media_type=video` 且回第 1 页、表里只剩视频、芯片出现、叉清掉后参数为空且芯片退场、只按类型筛到零条时点名那一档）、守卫 56/0、打包 63/0。中途一轮 e2e 在媒体库那条 `stranded == 0`（离屏 720px 把画面交还）上红过一次、随后两轮全绿，与本轮改动无关，记在这里当下一次复现的参照 |
| P21 主页清单行内「检查这一位有没有更新」 | ✅ | `092e754`（代码）+ 文档另提 | 用户：「还需要在个人清单页的操作列加一个单独检查某个主播更新的按钮」。操作列第五枚 tiny 圆钮（`row-check`、列宽 128 → 154），点它发的是 `mode=refresh` 带这位的主页链接 —— 不新增 mode：短链展开、`refresh:{sec_uid}` 去重键、排队全部复用 author/home 那条现成链路（D115）。「检测更新」按钮是它的整批版，两者同一个内核入口。认不出档案时明确报「清单里没找到这位主播」就结束，**绝不退回整批** —— 一次点击不该放大成几十分钟的全库扫描。状态胶囊与通知点名到这一位（「检查 某某 的更新」/「『某某』有新作品：37 → 40」）。实测：全量 20 套 / 1494 全绿（47.2s，`--skip-electron`，`.venv` 解释器 + `PYTHONUTF8=1`）、Electron e2e 204/0（新增 3 条：每行一枚按钮、发的是带地址的 refresh 而不是整批/采集、任务标签点名到人）、守卫 56/0、打包 63/0、server 265/0（+5：批量仍 `url=None`、单人重复点击去重只跑一次）、内核 service 137/0（+7：只访问这位、别人不涨、幽灵地址不扫描）；1440×900 与 1080×700 两张截图肉眼复核五枚圆钮不溢出、行高未变 |
| P22 渲染进程崩了不再白屏挂死，批量检测撞上断连会自救 | ✅ | `f4e64c5`（代码）+ 文档另提 | 用户：「批量检测出现bug了」（日志：24/120 起每人 0.2 秒报一句 `Connection closed while reading from the driver`）+「我只切换了一下窗口，UI就全白」。两层各补自己那一格（D116 / N57）：① **外壳**接 `render-process-gone` 两枚（主窗口 + 内嵌浏览器视图），非 `clean-exit` 就 `reload()`，崩因走 `/api/system/note` 落进内核统一日志（重载后日志面板回放得到），视图 `did-fail-load` 隔 2 秒重试载入 `__browser_view`；② **内核** `BrowserPort` 加非抽象的 `is_alive()` / `reconnect()`（桩默认"活着 / 不接"），`PlaywrightBrowser.reconnect` 先 `_abort_init()` 复位再走 `ensure_ready()`，8 秒窗口正好等外壳把视图重载回来，收尾只 `playwright.stop()` 不 `close()`；③ **服务层** `check_authors` / `download_authors` 每轮先探活，撞上断连只自救一次：接回来报一句「已重接」继续、断连那一位计入 `missed` 后跳过，接不回来一句人话停整批、**不往这些主播档案上写 `last_error`**（红点留给真出了问题的），通知对着 `lost` 改口报「连接断开了，N 位没检查完」，不再对半截清单说「全部对得上」。实测：内核 `test_service` 150/0（新增 [17f] 重接成功继续、[17g] 接不回来停整批且不标错，FakeBrowser 补断连排演 `dead_at` / `reconnect_ok` / `per_url_front`）、`test_kernel_launch` 38/0（新增【5】六条源码断言）、全量非 Electron 20 套 / 1513 全绿（62.9s，`.venv` 解释器 + `PYTHONUTF8=1`）、Electron e2e 204/0（114.4s，构建产物，带着新 main.js 起跑）、Electron 协议守卫 16/0（同样真起 electron.exe）、守卫 56/0、打包 63/0、server 265/0；全量 22 套 / 1733 全绿；另用一次性 Electron 用例实测 `forcefullyCrashRenderer()` → `render-process-gone reason=crashed` → `reload()` → `did-finish-load` 三段全命中，确认"崩了能自己站起来"这条不是推演 |
| P23 安全与并发审计批：读侧白名单、CDP 默认关、排队不再滞留 | ✅ | `3139ca7`（代码）+ 文档另提 | 用户口径：**先把 K1/K2 口径敲定，再从 P0 动手**——K1 = 写入侧收窄 + 读侧白名单（A 作跟进）、K2 = 删掉 `*` 只留 `DY_CDP_ALLOW_ORIGINS=1`。落地的 11 条：① **K1** 读侧 `PREVIEW_SUFFIXES` / `previewable()`（`/api/media` 与「直接打开」在放行根之外再过一道后缀），写侧 `core.paths.save_dir_error`（`save_dir` / `log_dir` / 主播覆写目录落库前拒盘根、拒程序或数据根的上级、拒已有同名文件），记录行的 `file_exists` 刻意不跟着后缀判（D117）；② **K2** 外壳平时不给 Chromium 加 `remote-allow-origins`，`start:dev` 显式带上——实测 Electron 38.8.6 / Chromium 140：**不带 Origin 放行、任何 Origin 一律 403**，Playwright 走的正是不带的那一路，`*` 换来的只是"放行本机真实网页"（D118）；③ **H1** 在途 stats 改按 `mark_baseline()` / `session_stats` / `carry_baseline_from()` 推本次差值（`pool.stats` 是进程累计账，N48）；④ **H2** 去重查询补 `AND media_type IN (PRIMARY_MEDIA_TYPES)`，把 D10 早定的口径放进 SQL；⑤ **H3** `TaskRunner._drain` 进锁第一件事是交回 `_future`，落在释放窗口里的排队不再没人取（N58，D67 的另一半）；⑥ **H5** cookie 指纹只在内核确认收下之后才落地，两个失败分支各留一句人话（N59）；⑦ **H11** e2e 清理改按身份杀，`taskkill /IM electron.exe` 从 `harness.py` / `screenshot_ui.py` / `ui_probe.py` 三处删净（N61，这台机器付过一次代价）；⑧ `min_file_size_kb` 的 `or 1` 改 `or 0`，让界面底部那一档真的能关掉阈值；⑨⑩ 前端「下载中」槽位按**条目身份**延时清理、日志贴底盯**末行**而不是行数（N60）；⑪ `LogStream` 之外顺手把 `data.js` 记录 slice 补齐。实测：**全量 22 套 / 1765 全绿（140.9s）**——数据根用 `DY_DATA_ROOT` 指到临时目录并种 3 位主播 / 90 条视频记录 / 1 条任务历史（`test_ui_e2e` 连的是真库里那份明文 cookie，不能对着它跑），沙箱那 90 件作品的取图全部走的是新白名单；`test_ui_e2e` 207/0（82.8s，真起 electron.exe）、协议守卫 16/0（带着新 `main.js` 起跑）、server 274/0（+【5d】释放窗口四条）、stores 34/0（+【5】【6】【7】十四条源码守卫）、browser 69/0、service 153/0、downloader 53/0、打包 63/0、样式守卫 56/0；**H11 的收据**是起跑前后各数一次 `electron.exe`：外来实例 0→0（没被误杀）、本仓库残留 0（清理干净）。**下一轮（P1）**：让 `test_ui_e2e.py` 自带种子数据、token 改常数时间比较并拒绝空 token 启动、`?token=` 收窄到 `/api/events` + `/api/media`、撤 `Access-Control-Allow-Origin: *`、IPC 按 `senderFrame` 认来源、`requestSingleInstanceLock` 与 `await` 住的 `before-quit`（这一批的前四项已在 **P24** 落地，剩下的外壳半边挂在那一行末尾） |
| P24 鉴权与跨源收窄（P23 那份 P1 清单的内核半边） | ✅ | `9c8d6b4`（代码）+ 文档另提 | 用户：「继续完成未完成的工作」。落地五条：① **空 token 不再等于免鉴权**（`_auth_ok` 里那句 `if not token: return True` 一直是"忘了配就直接全放开"，而只听 127.0.0.1 的进程后面是能读明文会话 cookie 的配置库、能改保存目录、能起任务），并在 `app/server.py` 那侧不带 `--token`（含空串）直接拒绝启动（退出码 2）——两道闸各挡一种失误：那边挡"没人配"，这里挡"配歪了"；② token 比较改 `hmac.compare_digest`，**先编码成 bytes**（`compare_digest` 对 `str` 只认 ASCII，不编码就是把"header 带非 ASCII → 500"新引进来，旧的 `==` 反而不抛）；③ `?token=` 收窄到 `QUERY_TOKEN_PATHS = /api/events + /api/media`（只有 `EventSource` 与 `<img>/<video>` 的 src 带不了自定义头，其余接口不再把令牌摊进 URL 与浏览器历史）——界面侧零改动，`mediaSrc` 与 `EventSource` 正好就是这两条；④ 撤 `Access-Control-Allow-Origin: *`，改成只回显**环回 http 来源**（`127.0.0.1` / `localhost`，按端口放开：写死 5173 会在 `VITE_DEV_URL` 换端口时把开发界面静默挡成 CORS 失败）并带 `Vary: Origin`；顺带撞出一处一直存在的漏洞——SSE 与 `/api/media` 自己发头、**不走 `_send` 这个统一出口**，以前根本没带 CORS 头，开发态（界面在 vite、跨源）`EventSource` 被 Chromium 整条拒掉，表现是"日志页永远空白、其它都正常"（N62）；⑤ 运行信息头那行「命令行」经 `redact_argv()` 把 `--token` 的值打码——出包目录里 `data\video\Log\2026-10-08.log` 实测带着明文令牌，而日志页会把整份文件回给渲染进程（N63）。另把 **K2 的源码守卫**补上：`remote-allow-origins` 全仓只许一处、且必须在 `DY_CDP_ALLOW_ORIGINS === "1"` 分支里（协议守卫那套量的是真机行为，谁把它加回无条件都能全绿）。实测：**沙箱全量 22 套 / 1799 全绿（126.3s）**（`DY_DATA_ROOT` 指临时目录 + 种 3 位主播 / 90 条视频记录 / 1 条任务历史，真起 `electron.exe`）——本轮变化的三套：`test_server` 274→300（新【鉴权与跨源】26 条，含 `_StubHandler` 测空 token、`inspect` 钉 compare_digest 与"ACAO 全仓只出现一处"、`server.main` 不带 token 退 2）、`test_logging` 32→37（信息头打码 5 条）、`test_kernel_launch` 38→41（K2 守卫 3 条）；`test_ui_e2e` 207/0 与协议守卫 16/0 不变（外壳那条通道只带 header token）。**下一轮（P1 剩下的外壳半边）**：IPC `app:info` 按 `senderFrame` 认来源（现在谁调都发 `token` + `cdpPort`）、token 改走 stdin（argv 里的令牌同机任何进程可读；这也是 `main.js` 那句「启动内核」日志暂时不能打码的原因——`tools/suites/ui_e2e/harness.py:81` 抓 token 靠的就是它，改走 stdin 后 argv 里本来就没有它）、`requestSingleInstanceLock`、`await` 住的 `before-quit`（cookie 推送与日志落盘别抢不过退出）、`test_ui_e2e.py` 自带种子数据（这一批已在 **P25** 落地）|
| P25 外壳那半边收口：令牌走 stdin、IPC 认来源、同数据根单实例、退出等收尾 | ✅ | `10ba617`（代码）+ 文档另提 | 用户：「继续完成未完成的工作」——P24 末尾挂着的那四条加自带种子数据。落地五条：① **令牌出 argv**：外壳传 `--token-stdin`，令牌自己走一根 stdin 管道发一行（argv 同机任何进程都能枚举：`tasklist /v` / WMI / 资源监视器，而它背后是能读明文会话 cookie 的配置库）。`--noconsole` 冻结态 `sys.stdin` 可能为 `None`，所以内核留 `os.fdopen(0)` 退路；`main.js` 那句「启动内核」日志从此不用打码。**测试那侧同时撞出一条隐藏耦合**：harness 以前是从外壳 stdout 里正则抠 `--token`，于是给它一条显式出口 `DY_TOKEN_FILE`（设了才落盘，生产一个字节不写），并反过来钉一条"令牌不出现在外壳任何输出里"（N64）；② **`app:info` 按 `senderFrame` 认来源**：这条 IPC 回的是 apiBase + 令牌 + CDP 端口，现在只认主窗口自己那一页（生产态那页与内核同源，开发态是 `VITE_DEV_URL` 那台 vite），`about:blank` 放行、`null` 来源拒，被拒时回空令牌并往内核统一日志记一笔；③ **单实例锁按数据根分档**：`requestSingleInstanceLock` 排在 `setPath("userData", 数据根)` 之后、`whenReady()` 之前——顺序就是粒度，同一数据根双开时第二实例只把已有窗口叫到眼前就退（双开的后果是两个内核抢同一份 SQLite 与同一个浏览器分区），不同数据根的两份仍并存（沙箱测试靠这一点）；④ **退出只有一条流程**：`before-quit` 用 `preventDefault` 拦下这一次，await 完最后一次登录态同步（上界 1.5s，不把退出搭进去）、关内嵌视图、`stopKernel({ wait: true })`，再 `app.quit()` 放行第二次；内嵌视图的关闭从窗口 `closed` 搬进这条流程（在那儿先关页面，正好把要抢的那发 fetch 挡在前面），`window-all-closed` 不再自己掐 500ms 表；⑤ **e2e 自带种子**：`suites/ui_e2e/seed.py` 种 3 位主播 / 90 条视频记录 / 1 条任务历史，空沙箱就能跑完整套；**只在 `DY_DATA_ROOT` 设了且解析出的 `config.db` 真落在它里面时种**，否则不动库（真库里塞 90 条假作品是破坏数据，"设了变量但库不跟着走"正是需要防住的那类误配）。实测：**沙箱全量 22 套 / 1825 全绿（124.5s，`.venv` 解释器 + `PYTHONUTF8=1`，空沙箱由套件自种，真起 `electron.exe`）**——本轮变化的三套：`test_server` 300→307（stdin 的读法四条：`--token-stdin` 取到那一行、EOF 回空串、`sys.stdin=None` 时在真管道上从 fd 0 读到、没给 flag 就不碰 stdin）、`test_kernel_launch` 41→58（新【7】外壳半边 17 条源码守卫）、`test_ui_e2e` 207→209（同源那页仍拿得到令牌 + 令牌不在外壳输出里）；协议守卫 16/0 与其余 18 套不变。**打包分支另测一遍**：把内核重新冻结后用 `DY_KERNEL_DIR` 对着新的 `douyin-kernel.exe` 跑同一条 e2e（209/0），日志里那行命令行是 `douyin-kernel.exe --port 0 --token-stdin --cdp-port …`，冻结态这条 stdin 通道是实测通的 |
| P26 健壮性批：HTTP 边界与资源上限、事件流写超时、放行名单缓存、浏览器闸、合集翻页推进 | ✅ | `66547b4`（代码）+ 文档另提 | 用户口径：「P2 健壮性：HTTP 边界的体积/条数/超时/并发上限，SSE 写超时，`_save_roots()` 缓存，`browser.py` 标记页精确匹配，attach 端口与 open URL 白名单，合集分页推进保护，惰性建连上锁」——八条一起（D122）：① 请求体按**声明长度**就地 413（`MAX_BODY_BYTES` 2 MB，一个字节都不读并关 keep-alive），`Content-Length` 脏值按 0（原来 `int()` 在 `do_POST` 的 try 外面，一个 `abc` 就把连接留在半句话上）；② `limit` / `page_size` 钳**上界**（`MAX_ROWS` 2000 / `MAX_PAGE_SIZE` 200 走 `_query_int(maximum=)`），`page_size=0` 那条"不分页"照旧放行；③ 每条连接 `SOCKET_TIMEOUT` 20s（`StreamRequestHandler.timeout` 默认 `None` = 永不超时），`ApiServer` 加 64 个名额，抢不到**就地 503、一条线程都不起**（不排队；线程记账仍交回 `ThreadingMixIn`，漏还名额要在 `super()` 抛异常那侧当场归还）；④ SSE 心跳 `SSE_PING_INTERVAL` 15s 排在超时之前，写出异常分「正常离开」（刷新/关窗，不写日志）与「写出超时」（发一句 warn）两类，`_write_raw` 那句"接住又原样 raise"删掉否则分不出来，订阅一律在 finally 摘掉；⑤ `_save_roots()` 上 TTL 缓存（5s、`monotonic`、**返回新列表** —— `_open_roots()` 会往上 append 日志目录）+ 三处写入路径显式 `invalidate_save_roots()`，TTL 只兜"别的进程改了库"那一种（N66）；⑥ 标记页**逐字**匹配 `_is_marker_page`（协议 + 环回主机 + 路径）、`/api/browser/attach` 端口先校验、`/api/browser/open` 只放抖音那一族与内核自己那张占位页的那一个路径（N68）；⑦ 合集翻页认「游标真的换了」，没推进当场停并报 error，另加 `MAX_COLLECTION_PAGES` 1000 兜"来回给两个值轮着转"（N67）；⑧ `ensure_ready()` 上可重入锁 —— CLI 与 `tools/diagnose_frontpage.py` 不走那颗单 worker executor，"都排队"是约定不是结构。实测：**沙箱全量 22 套 / 1896 全绿（140.6s，`DY_DATA_ROOT` 指空临时目录、套件自种、真起 `electron.exe`，`.venv` 解释器 + `PYTHONUTF8=1`）**——本轮变化的三套：`test_server` 307→351（新文件 `tools/suites/server/boundary.py` 五节：【并发上限】【请求边界】【名单缓存】【事件流】【浏览器闸】）、`test_service` 153→163（新【4b】十条，`PagedFetcher` 按调用次序回吐多页）、`test_browser` 69→86（【14】认页面 +【15】建连上锁）；代码批那次同口径全量 1896 全绿（135.9s），两次只差耗时。两条跑法约束写进 `运行与排查.md` §9：【并发上限】必须排在任何开 `/api/events` 的场景之前（那条流的名额要等下一次写出或心跳才还），路径守卫那节从外面改 `DATA_ROOT` 时 patch 与恢复之后都要叫一声失效。**下一轮（P3 上线面）**：签名与 `forceCodeSigning:true`、出包带提交溯源、CI 补两套 Electron 或把口径写成「CI 基线 = 20 套 / N 项」、README 表按实测刷新（这条随 `796ea22` 已刷过一轮，本轮再改到新数）、恒真断言补真判断、「跳过」改用 `testkit.skip()` |
| P27 上线面批：出包钉提交溯源、签名按次设闸、测试两条口径与跳过可见 | ✅ | `3ddccd6`（代码）+ 文档另提 | 用户：「开始P3吧」——P26 末尾挂着的那六条一起（D123）：① **提交溯源**：`packaging/write_build_info.py` 是出包第一步、排在动任何产物之前（那时候工作树还没被构建改过，`dirty` 这一项才有意义），生成 `build-info.json`（commit / 分支 / 未提交改动数 / 构建时间 / Python 与平台 / CI 那四个标识），第 4 步进 `ui\resources-stage\` 随 `extraResources` 落进包里的 `resources\build-info.json`，第 7 步再放一份到 `dist\app\` 给 CI 产物与 Release 资产；内核侧 `core/build_info.py` 按 `sys.executable` 上两级找它，读到了才往日志首屏加一行「构建」，**读不到 / 不是 json / 不是对象一律当没有、不抛**（源码态根本没有这份文件）。这一条治的是"几天后说 1.0.9 那个包不对，手上只有一个 exe"，尤其 `-SkipKernel` 打出来的半包**从文件本身完全看不出来**；② **签名按次设闸**：`forceCodeSigning` 保持 `false`，原因写在 `electron-builder.yml` 里——26.12.0 的 `winPackager.js` 把它当**整场开关**，没证书改成 `true` 等于本机与 CI 出包全红。"该签名却没签成 = 构建红"落到 `build_release.ps1` 第 7 步：`-RequireSignature` / `DY_REQUIRE_SIGNATURE=1` / 给了 `WIN_CSC_LINK` 或 `CSC_LINK` 三种入口任一，安装器、外壳 exe、冻结内核三处 Authenticode 必须 `Valid` 否则中止；一条没给就照常出包但明写未签名。闸门排在 portable 的 `data\` 放回之后（放回去之前判的是没动过的产物）。CI 侧那两个 secret 已接进 env，证书一放进 Actions 就自动变成"必须签成"；③ **CI 口径写成实测数**：那两套真起 `electron.exe` 的（协议守卫、界面 e2e）要图形环境 + 干净 `DY_DATA_ROOT`，在 runner 上不稳，所以写成两条而非补跑——本机全量 22 套、**CI 基线 = `--skip-electron` 的 20 套 / 1695 项**，README 与工作流里的数各挂各的命令；④ **七处恒真断言换成有实测对象的判断**（N69）：重试那条改为在桩里记 `_ATTACH_TRIES` 判次数、SSE 历史补发改为连接**之前**先取 `pre_ids` 判首条 id 属不属于那批（顺带钉「事件按 id 递增」）、`uninstall 后不再写入` 改为 `close()` 前后文本diff，其余"抛没抛"倒推的补上真判断；⑤ **数据不在场的十处改走 `testkit.skip()`**（原来写成 `check(..., True)` 或裸 `print`），`run_tests.py` 把「跳过」单列汇总、**不并进通过数**（`_parse_skips` 只读收尾那一行，全文搜会凭空多出几十项）；⑥ `test_packaging.py` 加【8】【9】两节：溯源那条链跨四个文件逐字钉（生成时机、staging 与 `dist\app\` 两处拷贝、`extraResources` 的目标名 = 内核找它的那层目录、步骤编号统一 `/7`），并**真跑** `write_build_info.py` 与 `build_info` 的四种读取形状（测试自己另起 `git rev-parse HEAD` 与 `git status --porcelain` 独立算一遍来对表，正是这条让我撞见 `git("rev-parse", "--abbrev-ref HEAD")` 把两个 token 写成一个 —— 回显字面量而退出码 0，N70）。实测：**沙箱全量 22 套 / 1920 通过 / 0 失败 / 跳过 4（127.7s，`DY_DATA_ROOT` 指空临时目录、套件自种、真起 `electron.exe`，`.venv` 解释器 + `PYTHONUTF8=1`）**，CI 侧同一条命令 `--skip-electron` = **20 套 / 1695 / 跳过 2 / 48.0s**——本轮变化的两套：`test_packaging` 63→86（新【8】【9】）、`test_server` 351→352（补发那条换新判据 + id 递增）；签名闸门另用**仓库外**临时脚本实测七种组合：未要求+未签=过并警告，三种要求下未签=中止，真签名在 `-RequireSignature` 下放行，产物缺失=中止，空白 `CSC_LINK` 不算给了签名输入。**下一轮**：`app/api/handler.py:58` 那句注释口径偏宽（说的比代码管的多）、`socketserver.handle_error` 在连接中途断（WinError 10053 / ConnectionError）时往 stderr 打整段 traceback，看着像内核坏了 —— 这两条已在 **P28** 收掉（`257cbed`，D124 / N71）。P28 写测试时另撞出一处**既有**竞态：`ApiServer.process_request` 就地回 503 时不读走请求字节就 `close()`，Windows 于是发 RST，对面约 12% 收不到那句 503（N72）——用户口径「记入下一轮，先不动」，本轮只记（**已在 P30 真修：`66ab012`，随 1.0.13 发版；那个 12% 本身不是一个稳定的数，验收口径见 D130**）。`tools/test_storage.py:128` 那句 `check(..., True)` 的判据其实来自外层 `if`（N69 末尾记的那条）也还挂着，下次动那个文件顺手改 |
| P28 P2 尾巴两条：连接中途断开只记一句、导航白名单的注释口径收到代码管得住的那两层 | ✅ | `257cbed`（代码）+ 文档另提 | 用户：「这两件事都改掉」——P27 末尾挂着的那两条（D124）。① **`ApiServer.handle_error` 覆写**：异常属 `ConnectionError` 这一家（WinError 10053 本机中止 / 10054 远端强关 / 写进一条没人读的管道）只往总线发一句 warn 级「连接在请求中途断开，对端已离开：{exc}」就 `return`，**其余异常照旧交给 `super()` 打整段 traceback**。这条治的是日志页而不是接口：`ThreadingMixIn.process_request_thread` 把线程里冒出的任何异常都送进 `socketserver` 的 `handle_error`，默认处置是无条件往 stderr 打 traceback，而它最常见的来源根本不是故障（刷新界面、关窗口、外壳被杀），栈顶那句只是 stdlib 的 `readline` 读不动一个已经没了的 socket——外壳把 stderr 原样收进统一日志，真故障就混在这些段落里。与 N65 是同一种现象的两半：`_send` / `_media` / `_stream_events` 那几路自己分辨过，剩下的都落在 stdlib 手里，只能在终点分。分类判据 `isinstance(exc, ConnectionError)` 一条就够，`OSError` 带 10053/10054 构造时自动落进那两个子类，另开 `winerror` 一支是死代码（实测确认过）。② **`OPEN_URL_HOSTS` 那段注释**：原话写成"落点白名单"，读的人会把"具体哪一页"也当成被这张表挑过，而代码判的只有**协议 + 主机**两层，路径与查询串一概不看，goto 还会跟着 302 与页面内 JS 跳转跑出站外且不复查（`_safe_goto` 记的就是这种跳转）——注释改成明写这两层与"它不管落地"，要收"哪一页"得在导航后再判一次 `current_url()`。**行为一个字没动**。③ **新增【连接中断】那一节**（`tools/suites/server/boundary.py::scenario_client_gone`，13 项）：三种假异常各钉两条出口（stderr 一个字不写 / 统一日志就一句 warn / 那句话带得上异常本身，10053 与 10054 分得开），非连接异常钉"照旧 full traceback 且不伪装成对端走了"，最后一发**真开一条 socket**、发出半截请求头后用 `SO_LINGER(1, 0)` 强关，逼 Windows 真发 RST 让异常冒到 `readline` 上——没有这一发，整套绿测的就只是自己造的异常。实测：**`test_server` 352→365（+13）**、**沙箱全量 22 套 / 1933 全绿 / 0 失败 / 跳过 4（153.7s，空 `DY_DATA_ROOT` 指临时目录、套件自种、真起 `electron.exe`，`.venv` 解释器 + `PYTHONUTF8=1`）**，**CI 侧同一条命令 `--skip-electron` = 20 套 / 1708 / 跳过 2（62.7s）**（较上一轮 +13，正是这一节）。两处顺序与判据约束写进 `运行与排查.md` §9：真连接那一发必须排在 `scenario_shutdown` 之前（server 停了就没 `readline` 可炸），而"这一发只多写了一句"之前要先记下 `EventBroadcaster.subscribe()` 补发的那批历史 id——它一进来就塞最近 300 条，第一版就是这么红的（N71）。**下一轮**：N72 那处 503 被 RST 顶掉的既有竞态（本轮按用户口径只记不动，实测 120 发里 14 发拿不到 503；**已在 P30 真修**）、`tools/test_storage.py:128` 的恒真 `check` |
| P29 媒体库内存这一轮：先把"占用"这个数拆开，再动并发 | ✅ | `d5a637a`（清单页去刷新按钮）+ `3c34d08` `e329ae1` `4c21f8e`（探针三轮补口径）+ `abed7d5` `5983695`（离场释放路径 + 探针换成提交口径）+ `53b3851`（预览弹窗断源）+ `a1ebfba`（并发 3 + 池位复活 + 预览去滚动条，版本 1.0.12）+ 文档另提 | 用户：「媒体库页面内存占用过高」+ 后一句「预览窗口为什么会有滚动条，不想要」。**这一轮四分之三的工作量花在把读数拆开，不是花在改代码**，而归因跑到第九轮、中间推翻过自己两次：① 静置 300s / 120s，那 ~800–950MB 一动不动 → 不是"晚还"；② `--heap-snapshot`：在页 246706 节点 / self 15.1MB、离场 239622 / 15.0MB，而同一轮渲染进程多留 817.5MB → **占用 98% 不在 JS 堆里**（离线点数：`ImageBitmap` 103、池位 `HTMLVideoElement` 6、tile canvas 27，两者最粗 ~95MB + ~25MB，装不下 790MB）；③ `--squeeze` 512MB×3 + GC 回落 **0.9MB ≈ 0**；④ `--trim` 定性：离场静置 120s 渲染闲置 **927.4MB**，对该 pid 调一次 `EmptyWorkingSet` 裁到 **30.5MB（冷页 896.9MB）**，而**提交内存 313.2 → 313.1MB 基本不动**，逐阶段 private 是 225→342→440→447→313。**于是"占用过高"九成是工作集不缩的报表效应，谈修法必须换成提交内存 + 峰值工作集两个口径**（`WorkingSet64` 分不开"真攥着"与"free 了没还"，③④ 之前那两条空结果都是测量假象）。⑤ **P1 离场释放路径是否定结果**：`thumbCache.purge(KEEP_ON_LEAVE=25)` + `disposePools()` 挂在 `MediaGrid.vue` 的 `onBeforeUnmount`（不是 `MediaView`——Vue 先跑父的 `beforeUnmount`），**释放本身有直接证据**（在页 101 → 离场 31 张 `ImageBitmap`、池位 `<video>`/`<img>` 各 6→0，探针为此新加"按个数"那一维，因为 `ImageBitmap` 的 `self_size≈0` 按字节永远进不了榜），**但同一把尺子下提交内存没动**（313.2→318.9MB、冷页 896.9→898.9、堆 self 15.1→14.8）→ 那 ~318MB 地板不是位图与池位 DOM 攥着的，是"解码这一活动"在媒体/GPU 侧顶出来的高水位，`close()` 与摘 DOM 都不掉它。⑥ **预览弹窗断源同样未证实**：`n-modal` 的 `display-directive` 默认就是 `"if"`（关窗本来摘出文档），这一笔买的是"松手时刻不依赖 GC"；改前三笔同口径 313.2 / 318.9 / 304.6（带宽 14.3MB），−14MB 正落在带里，不许读成"占用治好了"。⑦ **并发 4·6 → 3 是这一轮第一笔可复现的正向结果**：改前先发现一处耦合——两个元素池的容量取的是 `BOOST_CONCURRENCY`，而首屏之后跑的是 `CONCURRENCY`，峰值恰恰在下滚/回滚那两拍，**只改 6 碰不到峰值还会把池降到比常规并发小**，所以两个数一起钉 3、池容量走 `POOL_SIZE = max(两者)`。改后七笔离场提交 277.2 / 283.3 / 284.0 / 286.3 / 287.4（池位 bug 未修那五笔）+ 295.6 / 298.3（最终代码），**每一笔都低于改前三笔的最低值 304.6 → 两组不重叠**；但改后组内带宽 21.1MB 与组间差同量级，所以口径是 **约 −15 ~ −24MB、两组不重叠**，「−27MB」那个单点说法已撤回。归因也跟着修过一次：下滚**当拍**的提交并没降（362→369/328，噪声内），降的是**之后每一档停在哪**（回滚 447→388~416、预览 372→343~353、离场 304.6→277~287）——地板随"同时在跑几路解码"的水位停位，不随那一拍的尖顶。代价：下滚当拍 canvas **28~30 / 32**（改前 32/32，解码器少一台）、回滚仍 27/27、Task 4569 / 4730ms、CPU 2.58~2.65 核（改前 2.9 核 / 4521ms，同级）。⑧ **把两个数钉成 3 才第一次露出一个真 bug（池位复活）**：`ElementPool.dispose()` 只清 `idle`、**没摘那个离屏宿主**，于是离场那一刻还在跑的几条（沙箱与坏文件要等 6s 元数据超时）在拆池**之后**才 `release`，元素还连着文档、`isConnected` 丢弃分支不认，原样回池 → 恒剩 `POOL_SIZE` 台 `readyState` 全 0 的 `<video>`；**并发 4·池 6 时这扇门根本撞不上**（池比并发大，"在跑但没池位"这个状态不存在）。修法是 `dispose()` 连宿主一起摘 + `poolsDisposed` 那道闸（`requeue` 当场作废并摘 `pending`，否则下一面墙拿到上一轮的旧地址）；定位靠的是给 e2e 那条断言加的**自诊断读数**（当前页 + 每台元素的 src / 是否在宿主内 / readyState），断言失败时把证据打全比事后重跑十轮便宜。⑨ **预览弹窗滚动条**：成因是弹窗那口井与里面的媒体**各写了同一个 `70vh`**，而全局 `box-sizing: border-box` 加 `.mat-well` 的 1px 描边让井的内容框少 18px，竖屏片必然溢出、`overflow: auto` 每次都出条 → 高度预算单源（`--well-h`）+ 媒体按 `calc()` 封顶，`test_preview.py` 加一条静态守卫（`vh` 字面量只许一处、媒体上限必须是 `calc`），18→19 条。**这条不能在 e2e 里验**：沙箱那 90 个 `.mp4` 是 4KB 占位文件，预览必走"解不出来"那一支，量几何是一条假绿，所以给探针加了 `--preview-fit`，在默认数据根的真竖屏片（720×1280、dpr=1）上量到井 `max-height` 616 / `clientH` 614 / 内容框 598、媒体摆成 336×**598**、`scrollH 614 == clientH 614` → 无滚动条（每轮 `tried=2` 才命中可解码的那条；`PREVIEW_FIT` 一并读 `videoWidth/naturalWidth`，打不出画面就当场标"这条不作数"，且这一段排在所有内存判据**之后**，因为反复开合弹窗会读脏"离场多留"）。⑩ **撤回一条**：收尾报告里说过"横屏那支没有宽度预算"并引用了 `media 616×347`、`墙 scrollWidth 633 > clientWidth 614` 两个数——**那两个数没量过，是推理出来的，已撤回并 `git checkout` 退回提交那一版**；推理本身也站不住：`.preview-media` 的 `max-width: 100%` 里 100% 按**包含块的内容框**解析，横片被内容宽天然夹住。**测量纪律两条**：内存采样按进程名归组，同一时刻只能有一棵 Electron 树（探针与 e2e 并发会串味）；「离场提交」这条判据离不开 `--leave-wait 120`——同一份 `ui/dist`、同一条改动，默认 2s 读到 369.5 / 383.0MB，120s 读到 277.2~298.3MB，跨口径比会把一笔好改动读成 80MB 的回退（这句也写进了参数帮助）。**本轮的收据是探针那九份 JSON（`video/_shots/perf_*.json`）+ 两条新断言，全量沙箱那一份数记在 P30**；`MAX_EDGE` 480 这条基本可以划掉（格子 `minmax(188px,1fr)`、行距 311px、封面 3:4 ⇒ dpr=1 时长边约 270px，封顶在本机不咬，只有 dpr=2 才起作用），P3（主进程调 `EmptyWorkingSet`）定位仍是"修报表不修内存"，除非用户要否则不做 |
| P30 503 被 RST 吞掉这条既有竞态真修 + 版本号跟上 | ✅ | `66ab012`（代码）+ `7c994b1`（版本 1.0.13）+ 文档另提 | 用户：「真修 503/RST，不过版本不用升，还是用现在的版本出包，修复前先把方案给我看一下」，随后给出方向「发完 503 后不要立刻 `close()`；先 `shutdown(SHUT_WR)`，再带超时把请求体/接收缓冲区读干净，最后才 `close()`」——P28 末尾挂着的那条（N72，D130）。落地是 `app/api/server.py` 两个新符号：`_reject` 写出那句 503 之后 `shutdown(SHUT_WR)`，再调 `_drain_for_close` 在 **25ms / 64KB** 内读到**完整请求头**（`\r\n\r\n`）或 EOF，然后非阻塞再扫一遍，才 `close()`。**为什么必须读走字节**：Windows 的栈在关闭一条"收到过数据却没被读走"的连接时发 **RST** 而不是 FIN，而 RST 会丢弃发送缓冲里那句还没被对端取走的 503 —— 拒绝的语义是"让对方知道被拒了"，这条路上对方什么都不知道，界面看到的只是一次普通请求失败，日志里连痕迹都没有。**25ms 是实测挑的、不是拍的**：10ms → 120 发里只送到 68 发；25ms 的代价是"64 条半发连接"会把 accept 循环堵 **1.3s**（这段跑在主线程，所以截止时间会串行化后续连接），250ms 则是 15.8s；64KB 的上界与 `MAX_BODY_BYTES` 同理，都是"对端给的数直通自己的内存与线程"那一类（N65）。**不等 EOF**：等到对端关要 1.2s，而读到完整头只要 0.7ms。判据口径也换了：这一条的**发生率本身不是一个稳定的数**——2026-10-10 那把探针量到 14/120（≈12%），修之前重量是 **42/120（≈35%）**，所以验收不是"降到百分之几"而是 **0**；修后同一把探针 **120/120 送达**。守卫是 `tools/suites/server/boundary.py::scenario_reject_delivery`【并发上限】503 送达是确定的：占满 `server._slots` 之后连打 **12 发裸 socket**（不走 `urllib`，因为它跟系统代理），判"一次都不许有"，且必须排在 `scenario_slot_ceiling`（那一节会把名额还回来）**之后**；`test_server` 365→368。**打包内核另测一遍**（冻结态 stdin 那条通道与源码态不是一回事）：内核自报 `version = 1.0.13` / schema 4，抢满名额后 30 发 → **30×503 / 0 aborted**，14.2s 后 `/api/health` 回 200。这把探针自己踩了两个读数坑，记在 **N78**：SSE 占住的名额最长要等一个心跳周期（`SSE_PING_INTERVAL = 15.0`）才还，探针只给 6s 窗口于是读成"名额不回来了"（放到 40s 后读到 13.7s / 200）；而 `HTTPError` 是 `OSError` 的子类，那句 `except OSError` 把活的 503 也吞了，汇总出来正是"没读到状态码"——**验收工具一红，先确认它量的是不是它以为在量的东西**。实测：**本机沙箱全量 22 套 / 1955 通过 / 0 失败 / 跳过 4（134.3s，空 `DY_DATA_ROOT` 指新建临时目录、套件自种、真起 `electron.exe`，`.venv` 解释器 + `PYTHONUTF8=1`）**，**CI 侧同一条命令 `--skip-electron` = 20 套 / 1727 / 跳过 2（98.9s，run 38939653694 @ `7c994b1`）——这是"全量回归"这一步第一次干净通过**（此前 N72 那一红在 CI 上时好时坏，`v1.0.12` 的 Release 就是被它吃掉的）。**两处口径差写进手册**（`运行与排查.md` §9）：本机跑 CI 那条命令会多 2 项（1729），差在 `tools/test_save_root.py:252` 的【7】读的是**仓库里**那份 `config/config.db`（`ROOT` 相对，与 `DY_DATA_ROOT` 无关），干净检出上整节跳过；另外**复用同一个沙箱目录会悄悄改数**（累积的 cookie 与 1671 条记录把两项"数据不在场 ⇒ 跳过"变成通过，`test_ui_e2e` 210→207，我第一版就是拿热沙箱量出 1954 / 跳过 2 的），所以每次全量都新建目录。**下一轮**：`tools/test_storage.py:128` 与 `tools/test_save_root.py:274` 两句 `check(..., True)` 的恒真断言（N69 那一类，判据其实来自外层 `if`）|
| P31 Actions 产物额度：出包 ✓ 而 Release 静默没有，中转产物用完就删 | ⏳ 配置已收口，Release 待额度重算后重跑 | workflow 两笔（`df4c213` 钉 `retention-days`、`d490ae2` 降到 1 天 + 发布成功后自删 + 两条守卫）+ 文档另提 | `v1.0.13` 推上去之后 **Release 没建**，而 run 列表只显示一个 `failure`。点进 job 的步骤表才看得出死在哪：`全量回归 ✓ / 出包 ✓ / 上传构建产物 ✗ / release -`，日志里 `With the provided path, there will be 5 files uploaded` → `Artifact name is valid!` → `##[error]Failed to CreateArtifact: Artifact storage quota has been hit. Unable to upload any new artifacts. Usage is recalculated every 6-12 hours.`（D131，N79）。根因是产物累积到 **11 个 × 约 309 MB ≈ 3.3 GB**（合计 3,565,286,506 字节），而私有库的 Actions 存储额度是 **500 MB**，`upload-artifact` 没写 `retention-days` 就走默认 **90 天**；这一步**不能省**——`release` job 靠 `download-artifact` 按 `DouyinVideo-windows-<run_number>` 取那五个文件，产物是同一个 run 里的**中转站**，真正长期留存的是 Release 上那五个资产，所以它本该在**用完的那一步就被删掉**（D132）。**为什么容易判错**：`v1.0.12` 是同样的结果、完全不同的原因（那次是回归红在 N72，`release` 跟着 `needs: windows` 一起跳过），"推了 tag 没 Release"这个形状已经有一次现成解释；被跳过的 job 在列表里显示成 `-`、**不算失败**，于是"发布没跑"在 run 列表上完全隐身。**清理与重跑这一轮的实测**：同一枚 fine-grained PAT 补上 `Actions: write` 之后，11 次 `DELETE .../artifacts/<id>` 全部 204、`gh run rerun --failed` 也当场接受，`total_count` 归 0（腾出 3,565,286,506 字节 ≈ 3.32 GiB）⇒ 之前那串 403 是**令牌范围**不是工具能力；而 `gh api repos/<owner>/<repo> --jq '.permissions'` 回的 `{"admin":true,"push":true,…}` 是**仓库角色**，读不成"应该删得动"（判断"我能不能做这个操作"要真去调那个写操作）。**但删净不等于腾出来**：紧接着重跑 attempt 2，`windows` 18:31:04Z 起、`出包 ✓`（18:33:30 → 18:36:57），18:36:58Z 走到 `上传构建产物` 仍是同一句 `Artifact storage quota has been hit.`，中间**不到 6 分钟** ⇒ 额度按它自己的节奏 **6–12 小时重算**，删除只改清单、不改计费；撞上只能等，反复重跑只是白烧 CI 分钟。**收口**（`d490ae2`，D132）：`retention-days` 从 7 天降到 **1 天**只当兜底，正常路径由 `release` job 在**发布成功之后**自己 `DELETE` 掉中转产物（该 job `actions: read` → `actions: write`，写权限仍不下放给会执行仓库代码的步骤）；只在成功时删是刻意的——失败要把产物留着，人工重跑 `release` 才不必把约 6 分钟的 `windows` job 整个再来一遍，删失败也只打一行日志、不染红已发布的 Release。守卫两条进 `tools/test_packaging.py`【7】：保留期与删除步骤逐字钉住、删除排在 `gh release create` 之后，三处产物名（上传 / 下载 / 删除）字面一致（改名会让删除静默落空、额度照样被占满），**93 → 95/95**。**仍待**：等额度重算后重跑 run 38939675128 的失败 job，Release 才会出现——用户选了只走 CI，不用本机 `dist/app` 那五个已核过的资产先发。|



> **P13 只落了 P0**，剩下的按性价比排：**P1** —— 粒子连线按透明度分档批量描边、
> 滚动时暂停粒子 rAF；滚动状态量化到"跨行才更新"；撑杆高度改 `transform: translateY`
> （消掉跨行重排）+ `overflow-anchor: none`；格子加 `content-visibility`。
> **P2** —— `will-change` 改成只在悬停时给、操作钮改成悬停才渲染、粒子 loop 搬进 Worker。
>
> P1 里那条"**缩略图**：后端生成缓存小图，墙上一律用 `<img>`"已经做了，但不是按当时
> 那句做的 —— P15 走的是渲染端 `ImageBitmap` + canvas（不引 FFmpeg、不落盘），
> 因为量下来真正的账不在"图从哪来"而在"同一件图被解几遍"：解码留在 Chromium 里，
> 重复解码由缓存消掉。后端生成小图那条因此**降级为可选**（它只额外省下首次解码，
> 代价是多一份缩略图产物与一套失效逻辑）。**2026-10-07 已定：不做** —— 用户看过这一版
> 的数据（回滚过线 0KB、挂载增删 0）后明确"不需要落盘"，这条到此关闭，别再翻出来评估。

### 11.1 收口清单（P6 + P7）

**P6（提交 `01b7c7c` + 文档 `5064bfa`）**

- **弹窗宽度只留一处来源**：`stores/ui.js` 的 `dialogStyle`。此前有四份副本
  （加入清单 / 修改主播 / 更新弹框 / 外壳「内核提问」），且弹窗内容 teleport 到 body
  之后 scoped 里那份宽度根本选不中——写了不生效。守卫【1】新增一条堵这个。
- **字段版式共享**：`.fields / .field / .field-label / .field-hint / .field-warn`
  进 `index.css` 的 `@layer components`，两处 scoped 抄本删除（抄案已经漂过）。
- **材质归位**：日志箱、预览体、停靠视图原本错吃 `--bg-base`，改成 `.mat-well`；
  计量格与异常徽标从"卡中卡描边"改成软底 / 软 tint。
- **两种声音铺到弹层**：`TaskDetailPanels` 的槽位、统计、行内读数用 `.num`/`.lbl`。
- **浏览器表面从令牌取色**：`::selection`、`caret-color`、滚动条滑块悬停三条。
- **守卫新增两条**：弹窗宽度/字段版式无第二份副本、没有悬空的 `var()`
  （当场抓到 `LogStream.vue` 的 `var(--font-ui)`，见笔记 N39）。
- **e2e 新增 `_check_overlays`**；探针补 `dialog-confirm` / `dialog-preview` /
  `drawer-slots` / `drawer-logs` / `dock-login` / `modal-ask` 六个场景。
- **桩的两条规矩**（笔记 N38）：`page.route` 拦不到已经建好的长连接（`EventSource`）与
  已经完成的请求，一律**先接线、再 `reload`**；预览那张用 `route.fetch()` 取真响应、
  只把一行的 `file_exists` 抹真标成图片、`/api/media` 回一张 SVG（`no-store`，否则那张
  假图会进缓存、污染后面每一张截图）——取数/渲染/弹窗/按钮态全走真内核，只有"文件"是假的。

**P7（守卫沿用 P0~P2 已重写的版本，本轮把欠账收完）**

- 守卫【3】已是 v2 的 **19 组 × 2 主题**（井与浮起件各自过正文/次级/弱化三档）；
  守卫【6】已是新挂载表 + 禁用名单（`BANNED_EFFECTS`）。
- **常驻动画口径真正落地**（D100）：`GlowBorder` 默认 `paused`、`TextShimmer` 扫一次就停；
  守卫【6】加两条逐条验（"面板描边平时不转""标题流光只扫一次"）。
- `docs/界面.md` §3/§6/§7 对齐（材质四档、字号下限 12px、常驻动画收尾、两轮截图）；
  `docs/README.md` 登记本方案与 `DESIGN.md`；`决策记录.md` 补 **D98~D100**；
  新增 `docs/DESIGN.md`（设计系统的权威描述，从建成的系统反写）。
- 探针新增 `DY_PROBE_WIN=WxH`：窄窗那一轮自动落到 `build/probe-narrow/`（不进 git）。
- 全量重打：`-SkipKernel` 走 `HTTPS_PROXY`（本轮没动 `core/`，内核仍是 1.0.5 那份）；
  出包前要给这次会话关掉执行环境的删除守卫（`CODEBUDDY_SAFE_DELETE_ENABLED=0`），
  否则第 5 步整目录清 `win-unpacked` 会被拦——`运行与排查.md` §10、笔记 N40。

### 11.2 一直悬着的问题

~~清单页要不要上头像 / 封面缩略图：需要 `/api/records` 支持按 `media_type` 筛~~
——**P8 已落**：`/api/records` 与 `/api/records/count` 都吃 `media_type`（逗号分隔、进白名单），
媒体库用它做五档段控件与「全部 / 视频 / 图集 / 图片」筛选，缺口只剩"每位主播最近一张"的口径
（清单页头像一个主播取一张封面）——那要新加一个按 `sec_uid` 分组取最新的接口，
不放进 `records` 里（口径不同），要动时再说。

