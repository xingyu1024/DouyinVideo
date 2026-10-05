/**
 * 设计令牌 —— **全项目唯一的色值/字号/间距来源**。
 *
 * 依据 `docs/界面.md` §3（现行取值与流向）；
 * 原始规范见已归档的 `docs/history/前端UI标准化落地方案.md` 第 2 章。
 * 三条铁律：
 *   1. 业务代码里**不允许**出现色值字面量，一律引用 Tailwind 语义类（bg-surface）
 *      或 CSS 变量（var(--brand)）。`tools/test_ui_style.py` 会拦住违规。
 *   2. 主色全局唯一（brand.base）；功能色只表达语义，不做装饰。
 *   3. 辅助青（brand.alt）的使用面积必须有上限：只给进度、成功点缀、次强调。
 *
 * 流向（改这里一处，三边同时生效）：
 *   tokens.js ─┬─→ apply.js 注入 :root CSS 变量 ──→ Tailwind @theme inline
 *              └─→ naive.js themeOverrides ──────→ Naive UI 全部组件
 */

/** 品牌主色与它的梯度。hover / active 由 base 派生，不做第二套色。 */
export const brand = {
  base: "#FE2C55",
  hover: "#FF4A6B",
  active: "#D81E44",
  alt: "#25F4EE",
  altHover: "#5FF7F2",
};

/**
 * 深色下品牌色本身就够亮，直接当文字用；浅色下 #FE2C55 对白底只有 3.7:1，
 * 小字（导航项、筛选标签）会发飘，所以浅色主题另给一个压暗的文字用色。
 * 实心按钮仍用 brandBase —— 那上面是白字，对比度由底色决定。
 */
const brandText = { dark: brand.base, light: brand.active };

/**
 * 功能色：语义固定，禁止改用途（标准化方案 §2.1.1）。
 * 深色用高亮一组；浅色必须压暗，否则当文字用时对白底不可读
 * （尤其 warn 的黄色，用原值等于看不见）。
 */
export const semantic = {
  dark: { success: "#32D74B", warning: "#FFD60A", error: "#FF453A", info: "#0A84FF" },
  light: { success: "#16752C", warning: "#8A6100", error: "#C7362C", info: "#0A66C2" },
};

/**
 * 系统窗口控件色。不是设计语言的一部分，是 Windows 的用户习惯
 * （关闭键悬停变红），所以两套主题共用同一组值。
 * 放到令牌里只是为了守住"业务代码不出现色值字面量"这条线。
 */
export const chrome = {
  closeHover: "#E81123",
  closeHoverText: "#FFFFFF",
};

/**
 * 科技感光效（Inspira/Aceternity 那一族效果的落地色）。
 *
 * 只服务三处：全局背景网格、"正在干活"的元素外圈流光（BorderBeam）、
 * 光标掠过卡片时的那一点追光（CardSpotlight）。不做满屏霓虹 ——
 * 光效一旦铺满就等于没有重点。
 *
 * 深色是主战场；浅色只留网格、光晕压到几乎看不见：白底上发光只会显得脏，
 * 而且浅色主题的承诺本来就只有"对比度达标"（决策记录 D96）。
 */
export const glow = {
  dark: {
    glowBrand: "rgba(254, 44, 85, 0.16)",
    glowAlt: "rgba(37, 244, 238, 0.10)",
    // 背景网格线：比 line 再弱两档，只够让眼睛知道"这里有坐标系"
    gridLine: "rgba(255, 255, 255, 0.035)",
    beamFrom: "#FE2C55",
    beamTo: "#25F4EE",
  },
  light: {
    glowBrand: "rgba(254, 44, 85, 0.05)",
    glowAlt: "rgba(0, 124, 121, 0.04)",
    gridLine: "rgba(0, 0, 0, 0.045)",
    beamFrom: "#D81E44",
    beamTo: "#007C79",
  },
};

/**
 * 不随主题变的固定色。和 chrome 同理 —— 它们表达的不是"主题色"，
 * 而是物理/习惯语义，浅色主题下反着来反而错：
 *   scrim  浮层遮罩：语义是"后面被压住了"，浅色下改成浅灰就失去层级
 *   media  媒体底衬：视频/图片留白处的底色，纯黑是播放器惯例
 */
export const fixed = {
  scrim: "rgba(0, 0, 0, 0.45)",
  media: "#000000",
};

/** 深色（默认主题）。 */
export const dark = {
  name: "dark",
  bgBase: "#101014",
  bgSurface: "#17171A",
  bgElevated: "#1F1F24",
  bgHover: "rgba(255, 255, 255, 0.06)",
  bgActive: "rgba(255, 255, 255, 0.10)",
  // 中性弱填充：头像占位、进度条轨道这类"没有交互、只是垫一层"的底
  fillSoft: "rgba(255, 255, 255, 0.07)",
  text1: "#F2F2F7",
  text2: "#A1A1A6",
  text3: "#6E6E73",
  line: "rgba(255, 255, 255, 0.09)",
  lineStrong: "rgba(255, 255, 255, 0.16)",
  scrollbar: "rgba(255, 255, 255, 0.18)",
  scrollbarHover: "rgba(255, 255, 255, 0.28)",
  // 输入类控件的填充色：比卡片再抬一档，让"可输入"一眼可辨
  inputBg: "rgba(255, 255, 255, 0.04)",
  // 品牌色实心按钮上的文字
  onBrand: "#FFFFFF",
  brandBase: brand.base,
  brandHover: brand.hover,
  brandActive: brand.active,
  brandText: brandText.dark,
  brandAlt: brand.alt,
  brandSoft: "rgba(254, 44, 85, 0.14)",
  brandAltSoft: "rgba(37, 244, 238, 0.12)",
  ...semantic.dark,
  ...chrome,
  ...fixed,
  ...glow.dark,
  successSoft: "rgba(50, 215, 75, 0.12)",
  warningSoft: "rgba(255, 214, 10, 0.12)",
  errorSoft: "rgba(255, 69, 58, 0.12)",
  infoSoft: "rgba(10, 132, 255, 0.12)",
};

/** 浅色。品牌色与功能色都取"当文字也读得清"的那一档。 */
export const light = {
  name: "light",
  bgBase: "#F4F4F6",
  bgSurface: "#FFFFFF",
  bgElevated: "#FFFFFF",
  bgHover: "rgba(0, 0, 0, 0.04)",
  bgActive: "rgba(0, 0, 0, 0.07)",
  fillSoft: "rgba(0, 0, 0, 0.06)",
  text1: "#1C1C1E",
  text2: "#5A5A5F",
  text3: "#8E8E93",
  line: "rgba(0, 0, 0, 0.09)",
  lineStrong: "rgba(0, 0, 0, 0.18)",
  scrollbar: "rgba(0, 0, 0, 0.22)",
  scrollbarHover: "rgba(0, 0, 0, 0.32)",
  inputBg: "#FFFFFF",
  onBrand: "#FFFFFF",
  brandBase: brand.base,
  brandHover: brand.hover,
  brandActive: brand.active,
  brandText: brandText.light,
  // 辅助青在白底上必须压到深青，原色 #25F4EE 几乎看不见
  brandAlt: "#007C79",
  brandSoft: "rgba(254, 44, 85, 0.10)",
  brandAltSoft: "rgba(0, 124, 121, 0.12)",
  ...semantic.light,
  ...chrome,
  ...fixed,
  ...glow.light,
  successSoft: "rgba(27, 138, 50, 0.14)",
  warningSoft: "rgba(138, 97, 0, 0.14)",
  errorSoft: "rgba(199, 54, 44, 0.12)",
  infoSoft: "rgba(10, 102, 194, 0.12)",
};

export const themes = { dark, light };

/** 字体：6 级字号 + 3 档字重（标准化方案 §2.2.2 / §2.2.3）。 */
export const font = {
  family: '"Microsoft YaHei", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
  mono: '"Cascadia Mono", Consolas, "Courier New", ui-monospace, monospace',
  size: { h1: "24px", h2: "18px", h3: "15px", body: "13px", aux: "12px", note: "11px" },
  line: { h1: "32px", h2: "26px", h3: "22px", body: "20px", aux: "18px", note: "16px" },
  weight: { regular: "400", medium: "500", semibold: "600" },
};

/** 间距：8px 基准增量，只用这五档（标准化方案 §2.3.2）。 */
export const space = { xs: "4px", sm: "8px", md: "12px", lg: "16px", xl: "24px" };

/** 圆角四级（§2.3.3）：标签 6 / 按钮输入卡片 8 / 浮层 12。 */
export const radius = { none: "0px", sm: "6px", md: "8px", lg: "12px" };

/** 阴影三级（§2.3.3）：页面元素一律无阴影，轻阴影给悬浮，重阴影只给浮层。 */
export const shadow = {
  none: "none",
  light: "0 1px 2px rgba(0, 0, 0, 0.24)",
  heavy: "0 8px 24px rgba(0, 0, 0, 0.36)",
  // 右侧停靠面板专用：阴影必须往左落。直接用 heavy 的话方向朝下，
  // 而面板是通高的，阴影会掉到视口外面，等于没有分隔感。
  side: "-8px 0 24px rgba(0, 0, 0, 0.35)",
};

/** 动效（§4.2）：只用于状态变更与层级切换。 */
export const motion = {
  fast: "120ms",
  normal: "200ms",
  slow: "240ms",
  ease: "cubic-bezier(.4, 0, .2, 1)",
};

/** 布局尺寸：与 electron/main.js 里的窗口底色、标题栏拖拽区联动。 */
export const layout = {
  titlebar: 44,
  taskbar: 40,
  // 批量任务时任务条要上下两条（整批一位 + 当前一步），单条的 40px 放不下。
  // 这个值只有 TaskBar 和 AppShell 的 dockTop 用，两者必须同步。
  taskbarTall: 48,
  // 宽窗的完整侧栏 / 窄窗的纯图标栏。窄窗只收宽度，侧栏位置不变。
  nav: 186,
  navNarrow: 52,
  // 对话框宽度。Naive 的卡片式模态不会被 scoped 样式选中（内容被 teleport 到 body），
  // 只能走内联 style，所以这个值必须从令牌来，不能散在组件里。
  dialog: 520,
  dialogMaxVw: 92,
};
