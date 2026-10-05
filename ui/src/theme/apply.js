/**
 * 令牌落地：把 tokens.js 注入成 :root 上的 CSS 变量，并同步 Electron 窗口底色。
 *
 * 为什么走 CSS 变量而不是把值编译进样式表：主题要能运行时切换，
 * 而 Tailwind 的 @theme inline 只是把这些变量映射成语义类名（bg-surface），
 * 换一套变量值就等于换了一整套皮肤，不需要重新构建。
 */

import { font, layout, light, motion, radius, shadow, space, themes } from "./tokens";

/** 把令牌摊平成 CSS 变量表。键名就是变量名（含 -- 前缀）。 */
export function themeVars(mode = "dark") {
  const t = themes[mode] || light;
  const vars = {
    "--brand": t.brandBase,
    "--brand-hover": t.brandHover,
    "--brand-active": t.brandActive,
    "--brand-text": t.brandText,
    "--brand-soft": t.brandSoft,
    "--alt": t.brandAlt,
    "--alt-soft": t.brandAltSoft,
    "--bg-base": t.bgBase,
    "--bg-surface": t.bgSurface,
    "--bg-elevated": t.bgElevated,
    "--bg-hover": t.bgHover,
    "--bg-active": t.bgActive,
    "--fill-soft": t.fillSoft,
    "--scrim": t.scrim,
    "--media-bg": t.media,
    "--text-1": t.text1,
    "--text-2": t.text2,
    "--text-3": t.text3,
    "--line": t.line,
    "--line-strong": t.lineStrong,
    "--scrollbar": t.scrollbar,
    "--scrollbar-hover": t.scrollbarHover,
    "--input-bg": t.inputBg,
    "--on-brand": t.onBrand,
    "--close-hover": t.closeHover,
    "--close-hover-text": t.closeHoverText,
    "--ok": t.success,
    "--warn": t.warning,
    "--err": t.error,
    "--info": t.info,
    "--ok-soft": t.successSoft,
    "--warn-soft": t.warningSoft,
    "--err-soft": t.errorSoft,
    "--info-soft": t.infoSoft,

    // 科技感光效：背景网格、追光、流光都只认这几个变量
    "--glow-brand": t.glowBrand,
    "--glow-alt": t.glowAlt,
    "--grid-line": t.gridLine,
    "--beam-from": t.beamFrom,
    "--beam-to": t.beamTo,
    "--aurora-a": t.auroraA,
    "--aurora-b": t.auroraB,
    "--sheen": t.sheen,
    "--vignette": t.vignette,

    "--font-family": font.family,
    "--font-mono": font.mono,
    "--fw-regular": font.weight.regular,
    "--fw-medium": font.weight.medium,
    "--fw-semibold": font.weight.semibold,

    "--sp-xs": space.xs,
    "--sp-sm": space.sm,
    "--sp-md": space.md,
    "--sp-lg": space.lg,
    "--sp-xl": space.xl,

    "--r-none": radius.none,
    "--r-sm": radius.sm,
    "--r-md": radius.md,
    "--r-lg": radius.lg,

    "--sh-light": shadow.light,
    "--sh-heavy": shadow.heavy,
    "--sh-side": shadow.side,

    "--mo-fast": motion.fast,
    "--mo-normal": motion.normal,
    "--mo-slow": motion.slow,
    "--ease": motion.ease,

    "--titlebar-h": `${layout.titlebar}px`,
    "--taskbar-h": `${layout.taskbar}px`,
    "--taskbar-h-tall": `${layout.taskbarTall}px`,
    "--nav-w": `${layout.nav}px`,
    "--nav-narrow": `${layout.navNarrow}px`,
    "--dialog-w": `${layout.dialog}px`,
    "--dialog-max-vw": `${layout.dialogMaxVw}vw`,
  };
  for (const [key, value] of Object.entries(font.size)) vars[`--fs-${key}`] = value;
  for (const [key, value] of Object.entries(font.line)) vars[`--lh-${key}`] = value;
  return { mode: t.name, vars };
}

/**
 * 应用主题。
 *
 * 除了写变量，还要把 Electron 窗口底色一起换掉 —— 无边框窗口在缩放、
 * 最大化、还原的瞬间会露出窗口底色，不同步就会闪一下另一种颜色。
 */
export function applyTokens(mode = "dark") {
  const { mode: name, vars } = themeVars(mode);
  const root = document.documentElement;
  for (const [key, value] of Object.entries(vars)) {
    root.style.setProperty(key, value);
  }
  root.dataset.theme = name;
  root.style.colorScheme = name;
  try {
    window.desktopAPI?.setBackgroundColor?.(vars["--bg-base"]);
  } catch {
    /* 浏览器里单独调界面时没有这层桥，忽略 */
  }
  return name;
}
