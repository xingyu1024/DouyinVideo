/**
 * 设计令牌 v2 —— **全项目唯一的色值/字号/间距来源**，材质语言是「播控台」。
 *
 * 依据 `docs/design-system.md`（2026-10-06 用户批准推翻旧口径，见决策记录 D98）。
 * 旧版（深空蓝黑 + 明度差 6~8 + 全靠描边撑层级）的问题在截图里很清楚：三级底色
 * 眼睛读成同一张平面，面板不成立体堆叠，于是只能靠光效找存在感（`docs/images/ui-*.png`）。
 *
 * v2 的三条主张：
 *   1. **层级靠材质落差，不靠发光**。四档明度差拉到 10~14，并且第一次出现
 *      **内凹**（`bgWell` 比周围更暗 + 顶部内阴影）——硬件面板的读法。
 *      一道 `edgeTop`（顶部 1px 内高光）是这档材质成立的开关，少了它四档就只是四个灰。
 *   2. **数字有自己的字**。计数/体积/速度/时间码/编号走 `font.display`
 *      （Bahnschrift，Windows 10+ 自带 → 仍然零网络、离线可用），中文正文仍走雅黑。
 *   3. **光效降级为仪表**。红只做主操作与选中，青只做「正在运行」；
 *      没有内容可表的光晕、极光带在 P1 一并删掉。
 *
 * 三条铁律不变（`tests/test_ui_style.py` 守卫，非人眼约定）：
 *   1. 业务代码里**不允许**出现色值字面量，一律 Tailwind 语义类或 `var(--x)`；
 *   2. 主色全局唯一（`brand.base`），功能色只表语义不做装饰；
 *   3. 深色与浅色的**键集合必须完全一致**——浅色不是换皮，是同一套材质在白纸上的另一份取值。
 *
 * 流向（改这里一处，三边同时生效）：
 *   tokens.js ─┬─→ apply.js 注入 :root CSS 变量 ──→ index.css @theme inline（bg-surface…）
 *              └─→ naive.js themeOverrides ──────→ Naive UI 全部组件
 */

/** 品牌主色与它的梯度。hover / active 由 base 派生，不做第二套色。 */
export const brand = {
  base: "#FE2C55",
  hover: "#FF4A6B",
  active: "#E4153F",
  /** 辅助青在 v2 里语义收窄：**只表「正在运行」**（走带条、进度脊、live 指示）。
   *  成功回到功能绿，不再由青色兼做点缀。 */
  alt: "#25F4EE",
  altHover: "#5FF7F2",
};

/**
 * 品牌色当文字用时另给一档，两套主题往两头走：
 *   浅色压暗到 brand.active —— #FE2C55 对白底只有 3.7:1，小字会发飘；
 *   深色抬亮到 brand.hover —— 浮起件 bgElevated 比页面底色亮一档，
 *     #FE2C55 落在上面只剩 4.39:1，选中菜单项那种小字会糊。
 * 实心按钮仍用 brand.base（那上是白字，不受这两档影响）。
 */
const brandText = { dark: brand.hover, light: brand.active };

/**
 * 功能色：语义固定，禁止改用途。深色取高亮一档（要能在石墨底上读出来），
 * 浅色必须压暗（否则当文字用等于看不见，尤其 warn 的黄）。
 */
export const semantic = {
  dark: { success: "#3DDC97", warning: "#FFB547", error: "#FF6B6B", info: "#5AA7FF" },
  light: { success: "#16752C", warning: "#8A6100", error: "#C7362C", info: "#0A66C2" },
};

/**
 * 系统窗口控件色。不是设计语言，是 Windows 的用户习惯（关闭键悬停变红），
 * 两套主题共用。放进令牌只为了守住「业务代码不出现色值字面量」。
 */
export const chrome = {
  closeHover: "#E81123",
  closeHoverText: "#FFFFFF",
};

/**
 * 不随主题变的固定色：
 *   scrim 浮层遮罩——语义是「后面被压住了」，浅色下改成浅灰就失去层级
 *   media 媒体底衬——播放器惯例是纯黑
 */
export const fixed = {
  scrim: "rgba(0, 0, 0, 0.55)",
  media: "#000000",
};

/**
 * 光效令牌（Inspira 那一族效果的落地色）。
 *
 * v2 的口径是**只在承担语义时才出现**：
 *   `glowBrand` 主操作与选中态的辉光、`glowAlt` 运行中、
 *   `beamFrom/beamTo` 走带条上那道骑在播放头的光、`particle` 背景层的粒子与连线、
 *   `sheen` 斜扫高光、`vignette` 四周收暗。
 * 仍然不新增色相——两端用的就是品牌红与辅助青。
 *
 * 背景层在 P1 从"四层"降到"两层"，P12 又把第一层从**静态网格**换成**粒子场**：
 * 网格给的是坐标系（"空的地方还没填"），粒子场给的是"这台机器还在转"。
 * 换的是"这一层要不要有生命"这一个问题，其余（极光带、两团光晕、光晕的
 * `auroraA/auroraB`）仍然不在。
 */
export const glow = {
  dark: {
    glowBrand: "rgba(255, 45, 85, 0.34)",
    glowAlt: "rgba(37, 244, 238, 0.16)",
    ambientA: "rgba(255, 45, 85, 0.12)",
    ambientB: "rgba(37, 244, 238, 0.055)",
    // 背景粒子与连线：冷调，跟石墨底同色相，比纯白线更不刺眼。
    // 比原来那条网格线重（0.045 → 0.16）：网格是 1px 的线、铺满整屏，
    // 粒子是零点几像素的点、还稀，同一个透明度下后者根本看不见。
    particle: "rgba(170, 186, 222, 0.14)",
    beamFrom: "#FF2D55",
    beamTo: "#25F4EE",
    sheen: "rgba(255, 255, 255, 0.40)",
    vignette: "rgba(0, 0, 0, 0.46)",
  },
  light: {
    glowBrand: "rgba(228, 23, 63, 0.12)",
    glowAlt: "rgba(0, 124, 121, 0.07)",
    ambientA: "rgba(228, 23, 63, 0.075)",
    ambientB: "rgba(11, 152, 161, 0.055)",
    particle: "rgba(20, 26, 48, 0.11)",
    beamFrom: "#E4153F",
    beamTo: "#007C79",
    // 白底上的「扫光」必须翻成一道暗影，白光等于没画
    sheen: "rgba(20, 26, 48, 0.10)",
    vignette: "rgba(20, 26, 48, 0.08)",
  },
};

/**
 * 材质四档 —— v2 的核心。
 *
 * 深色是主战场：外壳（窗口与侧栏）→ 面板 → 浮起件 → **内凹操作井**。
 * 明度差刻意拉开（旧版 6~8 读成一张平面）：
 *   base #0B0D10 → surface #15181D → elevated #1D2128，井 #080A0C 比外壳还要暗。
 * `edgeTop` 是浮起件顶部那道 1px 内高光，`wellDepth` 是井口的内阴影——
 * 这两个值才是"材质"和"四个灰"的区别所在。
 */
const materials = {
  dark: {
    bgBase: "#080B15",
    bgSurface: "#111628",
    bgElevated: "#171D33",
    bgWell: "#0B0F1D",
    edgeTop: "rgba(255, 255, 255, 0.07)",
    wellDepth: "rgba(0, 0, 0, 0.55)",
    bgHover: "rgba(255, 255, 255, 0.035)",
    bgActive: "rgba(255, 255, 255, 0.07)",
    // 中性弱填充：头像占位、进度轨道这类"没有交互、只是垫一层"的底
    fillSoft: "rgba(255, 255, 255, 0.08)",
    text1: "#F4F6FC",
    text2: "#B3BBD2",
    text3: "#7C85A0",
    line: "rgba(255, 255, 255, 0.072)",
    lineStrong: "rgba(255, 255, 255, 0.135)",
    scrollbar: "rgba(255, 255, 255, 0.16)",
    scrollbarHover: "rgba(255, 255, 255, 0.30)",
    // 输入类控件落进井里：底色比面板暗一档，"可输入"一眼可辨
    inputBg: "#0B0F1D",
    onBrand: "#FFFFFF",
    panelShadow: "0 22px 60px rgba(0, 0, 0, 0.42)",
    cardShadow: "0 10px 28px rgba(0, 0, 0, 0.26)",
    // 玻璃与顶栏/图标轨：半透明底 + 模糊，让背景的星图透一点上来
    glass: "linear-gradient(180deg, rgba(255, 255, 255, 0.05), rgba(255, 255, 255, 0.022))",
    surfaceGlass: "rgba(17, 22, 40, 0.78)",
    topbar: "rgba(8, 11, 21, 0.72)",
    rail: "rgba(9, 12, 23, 0.62)",
    cardOutline: "rgba(255, 255, 255, 0.08)",
    track: "rgba(255, 255, 255, 0.08)",
    tintA: "rgba(255, 45, 85, 0.16)",
    tintB: "rgba(37, 244, 238, 0.08)",
    tintC: "rgba(124, 92, 255, 0.12)",
    star: "rgba(255, 255, 255, 0.72)",
    starLine: "rgba(255, 255, 255, 0.09)",
  },
  /**
   * 浅色不是把深色取反。白底上「抬升」只能靠投影，「内凹」只能靠更冷的灰，
   * 所以四档仍在，只是各自的手法换了：
   *   surface 纯白 / elevated 极冷灰（表头、选中行）/ well 比 surface 暗两档。
   */
  light: {
    bgBase: "#F1F3FA",
    bgSurface: "#FFFFFF",
    bgElevated: "#FAFBFE",
    bgWell: "#F2F4FA",
    edgeTop: "rgba(255, 255, 255, 0.92)",
    wellDepth: "rgba(20, 30, 64, 0.07)",
    bgHover: "rgba(17, 21, 40, 0.035)",
    bgActive: "rgba(17, 21, 40, 0.065)",
    fillSoft: "rgba(17, 21, 40, 0.06)",
    text1: "#111528",
    text2: "#4D5674",
    text3: "#6B7590",
    line: "#E3E7F1",
    lineStrong: "#CFD6E6",
    scrollbar: "rgba(20, 30, 60, 0.22)",
    scrollbarHover: "rgba(20, 30, 60, 0.34)",
    inputBg: "#FFFFFF",
    onBrand: "#FFFFFF",
    panelShadow: "0 18px 48px rgba(20, 30, 64, 0.085)",
    cardShadow: "0 8px 24px rgba(20, 30, 64, 0.055)",
    glass: "linear-gradient(180deg, rgba(255, 255, 255, 0.92), rgba(255, 255, 255, 0.72))",
    surfaceGlass: "rgba(255, 255, 255, 0.86)",
    topbar: "rgba(255, 255, 255, 0.78)",
    rail: "rgba(255, 255, 255, 0.74)",
    cardOutline: "#E2E7F1",
    track: "#E4E8F2",
    tintA: "rgba(228, 23, 63, 0.08)",
    tintB: "rgba(11, 152, 161, 0.08)",
    tintC: "rgba(100, 85, 217, 0.07)",
    star: "rgba(70, 82, 120, 0.52)",
    starLine: "rgba(70, 82, 120, 0.11)",
  },
};

/** 品牌色派生的浅底（选中项、进度底、聚焦环）。两套主题各给一档。 */
const brandSoft = {
  dark: {
    brandSoft: "rgba(254, 44, 85, 0.14)",
    brandAltSoft: "rgba(37, 244, 238, 0.11)",
    successSoft: "rgba(61, 220, 151, 0.12)",
    warningSoft: "rgba(255, 181, 71, 0.13)",
    errorSoft: "rgba(255, 107, 107, 0.13)",
    infoSoft: "rgba(90, 167, 255, 0.12)",
  },
  light: {
    brandSoft: "rgba(254, 44, 85, 0.10)",
    brandAltSoft: "rgba(0, 124, 121, 0.12)",
    successSoft: "rgba(22, 117, 44, 0.12)",
    warningSoft: "rgba(138, 97, 0, 0.14)",
    errorSoft: "rgba(199, 54, 44, 0.12)",
    infoSoft: "rgba(10, 102, 194, 0.12)",
  },
};

function theme(name, mode) {
  return {
    name,
    ...materials[mode],
    brandBase: brand.base,
    brandHover: brand.hover,
    brandActive: brand.active,
    brandText: brandText[mode],
    // 辅助青在白底上必须压到深青，原色 #25F4EE 几乎看不见
    brandAlt: mode === "dark" ? brand.alt : "#007C79",
    ...semantic[mode],
    ...chrome,
    ...fixed,
    ...glow[mode],
    ...brandSoft[mode],
  };
}

export const dark = theme("dark", "dark");
export const light = theme("light", "light");

export const themes = { dark, light };

/**
 * 字体。
 *
 * `display` 是这一版的门面：Bahnschrift 是 Windows 10+ 自带的 DIN 血统可变字体，
 * 等宽数字 + 大写小字距，读起来是仪表而不是网页。它只覆盖拉丁与数字，
 * 中文自然落到 family 的雅黑——**不引网络字体**，离线约束（`docs/ui.md` §1）不破。
 *
 * 字号六档，**绝对下限从 11px 提到 12px**：11px 的雅黑在 1080p 上会糊成一团，
 * 而旧版为了塞表格宁可压到 11，是"看着小气"的一半来源。表格密度改由
 * `density` 的行高与内距控制，不再靠压字号。
 */
export const font = {
  display:
    'Bahnschrift, "DIN Alternate", "Segoe UI Variable Display", "Segoe UI", system-ui, sans-serif',
  family: '"Microsoft YaHei UI", "Microsoft YaHei", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
  mono: '"Cascadia Mono", Consolas, "Courier New", ui-monospace, monospace',
  size: { h1: "30px", h2: "22px", h3: "16px", body: "14px", aux: "13px", note: "12px" },
  line: { h1: "38px", h2: "30px", h3: "24px", body: "20px", aux: "18px", note: "18px" },
  weight: { regular: "400", medium: "500", semibold: "600" },
  /** display 字的两档字距：标签要松开，数字要紧。 */
  track: { label: "0.08em", numeral: "0.01em" },
};

/** 间距：8px 基准增量，五档不变，另给一档页级外距。 */
export const space = { xs: "4px", sm: "8px", md: "12px", lg: "16px", xl: "24px", "2xl": "32px" };

/**
 * 密度两档（设置页「外观」可选，默认紧凑）。
 * 行高 / 控制高 / 面板内距 / 列间距四件事一起动，
 * 只动一个会得到"字大了但行没高"的怪相。
 */
export const density = {
  compact: { row: "36px", control: "28px", pad: "12px", gap: "8px" },
  comfortable: { row: "44px", control: "32px", pad: "16px", gap: "12px" },
};

/** 圆角：标签 6 / 控件 10 / 面板 14 / 胶囊 999。面板更圆，工具更现代。 */
export const radius = { none: "0px", sm: "7px", md: "10px", lg: "16px", pill: "999px" };

/**
 * 阴影：深色用投影做浮层，层级仍主要靠材质四档。
 * `side` 是右侧停靠面板专用——阴影必须往左落，通高面板用 heavy 会掉到视口外。
 */
export const shadow = {
  none: "none",
  light: "0 1px 2px rgba(0, 0, 0, 0.32)",
  heavy: "0 12px 32px rgba(0, 0, 0, 0.50)",
  side: "-8px 0 24px rgba(0, 0, 0, 0.40)",
};

/** 动效：状态变更与层级切换用。常驻动画的预算见 `docs/design-system.md` §5。 */
export const motion = {
  fast: "120ms",
  normal: "200ms",
  slow: "240ms",
  ease: "cubic-bezier(.4, 0, .2, 1)",
};

/**
 * 布局尺寸：与 electron/main.js 的窗口底色、标题栏拖拽区联动。
 *
 * `nav` 是 64px 图标轨——标签只在悬停时浮出来，计数不在侧栏（归页面标题）。
 * 想退回带字的 186px 只改这一个数，`.nav` 的其余尺寸都是相对它算的。
 *
 * `transport` 是底部走带条，不是顶部任务条：它压着窗口下沿，所以 BrowserDock
 * 让开的是**底边**（--dock-bottom），顶边恒等于标题栏。
 */
export const layout = {
  titlebar: 44,
  transport: 44,
  // 批量任务时走带条上下两根（整批一位 + 当前一步），单根放不下
  transportTall: 56,
  nav: 64,
  dialog: 520,
  dialogMaxVw: 92,
};
