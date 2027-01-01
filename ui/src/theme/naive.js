/**
 * tokens → Naive UI themeOverrides。
 *
 * 这里**只做映射，不写死色值**：任何取值都来自 tokens.js。
 * 组件外观一律通过 Naive UI 的 API（themeOverrides / size / type）调整，
 * Tailwind 负责布局与自绘件 —— 两边都去改同一个控件的长相就会开始抢优先级。
 *
 * v2 的材质映射：**表格体与输入件落进内凹井**（tdColor / inputColor 取 bgWell 一档），
 * 表头与浮层取 bgElevated，面板取 bgSurface。这样 Naive 的组件和自绘外壳
 * 用的是同一套四档材质，不会出现"卡片是新皮、表格里是旧皮"。
 */

import { density, font, radius, shadow, themes } from "./tokens";

/** 把某套主题的令牌翻译成 Naive UI 的变量名。 */
export function buildOverrides(mode = "dark", dens = "compact") {
  const t = themes[mode] || themes.dark;
  const d = density[dens] || density.compact;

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

      // ---- 材质四档 → Naive 的底色槽 ----
      bodyColor: t.bgBase,
      cardColor: t.bgSurface,
      modalColor: t.bgElevated,
      popoverColor: t.bgElevated,
      // 表格体是井，表头是浮起件：这两档一旦相同，整张表就塌回一块平板
      tableColor: t.bgWell,
      tableHeaderColor: t.bgElevated,
      inputColor: t.inputBg,
      inputColorDisabled: t.fillSoft,
      actionColor: t.bgSurface,
      tagColor: t.fillSoft,
      codeColor: t.bgWell,
      avatarColor: t.fillSoft,
      railColor: t.fillSoft,
      progressRailColor: t.fillSoft,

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

      // ---- 描边与交互底 ----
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

      // ---- 控件尺寸：跟着密度档走 ----
      heightMini: "24px",
      heightTiny: "26px",
      heightSmall: d.control,
      heightMedium: d.control,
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
      paddingMedium: `0 ${d.pad}`,
      paddingSmall: `0 ${d.gap}`,
      // 次按钮：描边不填充，避免和品牌色实心主按钮抢焦点
      color: t.bgElevated,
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
      // 聚焦环加宽到 3px：石墨底上 2px 的品牌浅底几乎读不出来，
      // 而"光标在哪"是键盘操作唯一的线索。
      boxShadowFocus: `0 0 0 3px ${t.brandSoft}, 0 0 12px ${t.glowBrand}`,
      color: t.inputBg,
      placeholderColor: t.text3,
    },

    Card: {
      borderRadius: radius.lg,
      color: t.bgSurface,
      borderColor: t.line,
      paddingMedium: d.pad,
      titleFontSizeMedium: font.size.h3,
    },

    DataTable: {
      borderRadius: radius.lg,
      // 表头抬一档、表体压进井里：层级由材质给，不再只靠 1px 线撑
      thColor: t.bgElevated,
      thTextColor: t.text3,
      thFontWeight: font.weight.medium,
      tdColor: t.bgWell,
      tdColorHover: t.bgHover,
      borderColor: t.line,
      thPaddingSmall: `${d.gap} ${d.pad}`,
      tdPaddingSmall: `${d.gap} ${d.pad}`,
      thPaddingMedium: `${d.pad} ${d.pad}`,
      tdPaddingMedium: `${d.pad} ${d.pad}`,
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
      // 通高停靠件贴着窗口边，圆角会露出后面那层底色 —— 保持 0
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
      padding: `${d.gap} 10px`,
      boxShadow: shadow.heavy,
    },

    Message: {
      borderRadius: radius.md,
      fontSize: font.size.body,
      padding: `10px ${d.pad}`,
      boxShadow: shadow.heavy,
    },

    Notification: {
      borderRadius: radius.lg,
      fontSize: font.size.body,
      boxShadow: shadow.heavy,
    },

    Menu: {
      itemHeight: d.row,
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
      tabTextColorActiveLine: t.text1,
      tabTextColorHoverLine: t.text1,
      barColor: t.brandAlt,
    },

    Progress: {
      railColor: t.fillSoft,
      fillColor: t.brandBase,
      textColorLineInner: t.text1,
    },

    /* 中号开关放大到原型口径的 42×24（Naive 默认 40×22）：设置页每一行右侧
       只有这一枚控件，小号 32×18 在整行宽度里显得像粒芝麻。 */
    Switch: {
      railColorActive: t.brandAlt,
      railColor: t.track,
      buttonColor: t.onBrand,
      railWidthMedium: "42px",
      railHeightMedium: "24px",
      buttonWidthMedium: "18px",
      buttonHeightMedium: "18px",
      buttonWidthPressedMedium: "22px",
      railBorderRadiusMedium: "999px",
      buttonBorderRadiusMedium: "999px",
    },

    Select: {
      peers: {
        InternalSelection: {
          borderRadius: radius.md,
          border: `1px solid ${t.line}`,
          borderHover: `1px solid ${t.lineStrong}`,
          borderFocus: `1px solid ${t.brandBase}`,
          borderActive: `1px solid ${t.brandBase}`,
          boxShadowFocus: `0 0 0 3px ${t.brandSoft}, 0 0 12px ${t.glowBrand}`,
          boxShadowActive: `0 0 0 3px ${t.brandSoft}, 0 0 12px ${t.glowBrand}`,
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
    // 浅色主题的 Naive 默认 Tooltip 文字是 baseColor（白），盖到浅底上等于没字；
    // 底色与文字都显式走令牌，深浅两套主题都能读。
    Tooltip: {
      color: t.bgElevated,
      textColor: t.text1,
      borderRadius: radius.sm,
      fontSize: font.size.aux,
    },
    Skeleton: { color: t.fillSoft, colorEnd: t.bgActive, borderRadius: radius.sm },
    Collapse: { titleFontSize: font.size.body, fontSize: font.size.body },
    Form: { labelFontSizeTopMedium: font.size.aux, labelTextColor: t.text2 },
    Descriptions: { thFontSizeMedium: font.size.aux, tdFontSizeMedium: font.size.body },
    Log: { fontSize: font.size.aux, lineHeight: "1.6" },
  };
}
