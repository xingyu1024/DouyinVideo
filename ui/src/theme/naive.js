/**
 * tokens → Naive UI themeOverrides。
 *
 * 这里**只做映射，不写死色值**：任何取值都来自 tokens.js。
 * 组件外观一律通过 Naive UI 的 API（themeOverrides / size / type）调整，
 * Tailwind 只负责布局 —— 两边都去改外观就会开始抢优先级（见方案 §13）。
 */

import { font, radius, shadow, themes } from "./tokens";

/** 把某套主题的令牌翻译成 Naive UI 的变量名。 */
export function buildOverrides(mode = "dark") {
  const t = themes[mode] || themes.dark;

  return {
    common: {
      // ---- 主色与功能色 ----
      primaryColor: t.brandBase,
      primaryColorHover: t.brandHover,
      primaryColorPressed: t.brandActive,
      primaryColorSuppl: t.brandHover,
      infoColor: t.info,
      infoColorHover: t.info,
      infoColorPressed: t.info,
      successColor: t.success,
      successColorHover: t.success,
      successColorPressed: t.success,
      warningColor: t.warning,
      warningColorHover: t.warning,
      warningColorPressed: t.warning,
      errorColor: t.error,
      errorColorHover: t.error,
      errorColorPressed: t.error,

      // ---- 底色层级：页面 / 卡片 / 浮层 ----
      bodyColor: t.bgBase,
      cardColor: t.bgSurface,
      modalColor: t.bgElevated,
      popoverColor: t.bgElevated,
      tableColor: t.bgSurface,
      tableHeaderColor: t.bgSurface,
      inputColor: t.inputBg,
      inputColorDisabled: t.bgHover,
      actionColor: t.bgSurface,
      tagColor: t.bgHover,
      codeColor: t.bgHover,
      avatarColor: t.bgHover,
      railColor: t.bgHover,
      progressRailColor: t.bgHover,

      // ---- 文字三级 + 占位 ----
      textColorBase: t.text1,
      textColor1: t.text1,
      textColor2: t.text1,
      textColor3: t.text2,
      textColorDisabled: t.text3,
      placeholderColor: t.text3,
      placeholderColorDisabled: t.text3,
      iconColor: t.text2,
      iconColorHover: t.text1,
      iconColorPressed: t.text1,

      // ---- 描边 ----
      borderColor: t.line,
      dividerColor: t.line,
      hoverColor: t.bgHover,
      pressedColor: t.bgActive,

      // ---- 字体与圆角 ----
      fontFamily: font.family,
      fontFamilyMono: font.mono,
      fontSize: font.size.body,
      fontSizeMini: font.size.note,
      fontSizeTiny: font.size.note,
      fontSizeSmall: font.size.aux,
      fontSizeMedium: font.size.body,
      fontSizeLarge: font.size.h3,
      fontSizeHuge: font.size.h2,
      lineHeight: "1.54",
      fontWeight: font.weight.regular,
      fontWeightStrong: font.weight.semibold,
      borderRadius: radius.md,
      borderRadiusSmall: radius.sm,

      // ---- 控件尺寸：统一收敛成 32 / 28 两档 ----
      heightMini: "24px",
      heightTiny: "26px",
      heightSmall: "28px",
      heightMedium: "32px",
      heightLarge: "38px",
      heightHuge: "44px",
      scrollbarWidth: "10px",
      scrollbarHeight: "10px",
      scrollbarColor: t.scrollbar,
      scrollbarColorHover: t.scrollbarHover,
    },

    Button: {
      fontWeight: font.weight.medium,
      borderRadiusMedium: radius.md,
      borderRadiusSmall: radius.sm,
      borderRadiusLarge: radius.md,
      textColorGhost: t.text2,
      paddingMedium: "0 14px",
      paddingSmall: "0 10px",
      // 次按钮：描边不填充，避免和品牌色实心主按钮抢焦点
      color: t.bgHover,
      colorHover: t.bgActive,
      border: `1px solid ${t.line}`,
      borderHover: `1px solid ${t.lineStrong}`,
      borderFocus: `1px solid ${t.brandBase}`,
      textColor: t.text1,
    },

    Input: {
      borderRadius: radius.md,
      border: `1px solid ${t.line}`,
      borderHover: `1px solid ${t.lineStrong}`,
      borderFocus: `1px solid ${t.brandBase}`,
      // 聚焦环加宽到 3px：深色底上 2px 的品牌浅底几乎读不出来，
      // 而"光标在哪"是键盘操作唯一的线索。
      boxShadowFocus: `0 0 0 3px ${t.brandSoft}, 0 0 12px ${t.brandSoft}`,
      color: t.inputBg,
      placeholderColor: t.text3,
    },

    Card: {
      borderRadius: radius.lg,
      color: t.bgSurface,
      borderColor: t.line,
      paddingMedium: "16px",
      titleFontSizeMedium: font.size.h3,
    },

    DataTable: {
      borderRadius: radius.lg,
      // 表头比表体抬一档底色：原来 th/td 同为 bgSurface，整张表就是一块平板，
      // 只有 1px 线分隔——层级全靠描边撑，是"死板"的另一半来源。
      thColor: t.bgElevated,
      thTextColor: t.text2,
      thFontWeight: font.weight.medium,
      tdColor: t.bgSurface,
      tdColorHover: t.bgHover,
      borderColor: t.line,
      thPaddingSmall: "8px 12px",
      tdPaddingSmall: "8px 12px",
      thPaddingMedium: "10px 12px",
      tdPaddingMedium: "10px 12px",
      fontSizeSmall: font.size.body,
      fontSizeMedium: font.size.body,
    },

    Tag: {
      borderRadius: radius.sm,
      heightSmall: "22px",
      heightMedium: "24px",
    },

    Pagination: {
      itemBorderRadius: radius.sm,
      itemColorActive: t.brandBase,
      itemColorActiveHover: t.brandHover,
      itemTextColorActive: t.onBrand,
      itemTextColor: t.text2,
      itemTextColorHover: t.text1,
    },

    Dialog: {
      borderRadius: radius.lg,
      color: t.bgElevated,
      titleFontSize: font.size.h3,
      fontSize: font.size.body,
      padding: "20px",
      boxShadow: shadow.heavy,
    },

    Drawer: {
      color: t.bgSurface,
      borderRadius: "0",
      titleFontSize: font.size.h3,
    },

    Modal: {
      color: t.bgElevated,
      borderRadius: radius.lg,
      boxShadow: shadow.heavy,
    },

    Popover: {
      color: t.bgElevated,
      borderRadius: radius.md,
      fontSize: font.size.aux,
      padding: "8px 10px",
      boxShadow: shadow.heavy,
    },

    Message: {
      borderRadius: radius.md,
      fontSize: font.size.body,
      padding: "10px 14px",
      boxShadow: shadow.heavy,
    },

    Notification: {
      borderRadius: radius.lg,
      fontSize: font.size.body,
      boxShadow: shadow.heavy,
    },

    Menu: {
      itemHeight: "34px",
      itemBorderRadius: radius.md,
      itemTextColor: t.text2,
      itemTextColorHover: t.text1,
      itemTextColorActive: t.brandText,
      itemTextColorActiveHover: t.brandText,
      itemColorActive: t.brandSoft,
      itemColorActiveHover: t.brandSoft,
      itemIconColor: t.text2,
      itemIconColorActive: t.brandText,
    },

    Tabs: {
      tabFontSizeMedium: font.size.body,
      tabTextColorLine: t.text2,
      tabTextColorActiveLine: t.brandText,
      tabTextColorHoverLine: t.text1,
      barColor: t.brandBase,
    },

    Progress: {
      railColor: t.bgHover,
      fillColor: t.brandBase,
      textColorLineInner: t.text1,
    },

    Switch: {
      railColorActive: t.brandBase,
      railColor: t.bgActive,
    },

    Select: {
      peers: {
        InternalSelection: {
          borderRadius: radius.md,
          border: `1px solid ${t.line}`,
          borderHover: `1px solid ${t.lineStrong}`,
          borderFocus: `1px solid ${t.brandBase}`,
          borderActive: `1px solid ${t.brandBase}`,
          boxShadowFocus: `0 0 0 3px ${t.brandSoft}, 0 0 12px ${t.brandSoft}`,
          boxShadowActive: `0 0 0 3px ${t.brandSoft}, 0 0 12px ${t.brandSoft}`,
        },
        InternalSelectMenu: {
          borderRadius: radius.md,
          color: t.bgElevated,
          optionTextColor: t.text1,
          optionTextColorActive: t.brandText,
          optionColorPending: t.bgHover,
          optionColorActive: t.brandSoft,
        },
      },
    },

    Slider: { fillColor: t.brandBase, fillColorHover: t.brandHover },
    Checkbox: { colorChecked: t.brandBase, borderChecked: `1px solid ${t.brandBase}` },
    Radio: { buttonColorActive: t.brandBase, boxShadowFocus: `0 0 0 2px ${t.brandSoft}` },
    Divider: { color: t.line },
    Empty: { fontSizeMedium: font.size.body, textColor: t.text3 },
    Result: { titleFontSizeMedium: font.size.h3, fontSizeMedium: font.size.body },
    Spin: { color: t.brandBase },
    Alert: { borderRadius: radius.md, fontSize: font.size.body },
    Tooltip: { color: t.bgElevated, borderRadius: radius.sm, fontSize: font.size.aux },
    Skeleton: { color: t.bgHover, colorEnd: t.bgActive, borderRadius: radius.sm },
    Collapse: { titleFontSize: font.size.body, fontSize: font.size.body },
    Form: { labelFontSizeTopMedium: font.size.aux, labelTextColor: t.text2 },
    Descriptions: { thFontSizeMedium: font.size.aux, tdFontSizeMedium: font.size.body },
    Log: { fontSize: font.size.aux, lineHeight: "1.5" },
  };
}
