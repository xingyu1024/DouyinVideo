<script setup>
/**
 * 应用根：只负责主题与 provider 的接线，界面全在 AppShell 里。
 *
 * 深色是默认（长时间盯屏 + 与下载工具的使用场景相符），浅色在设置里可切。
 * 主题值来自 tokens.js，通过 themeOverrides 交给 Naive UI，
 * 同时由 theme/apply.js 写进 :root 供 Tailwind 与自绘部分使用 —— 三边同源。
 * 密度（紧凑 / 舒适）走同一条路：applyTokens 管自绘，themeOverrides 管组件，
 * 两边必须喂同一个值，否则会出现"表格松了、卡片还紧"的半截密度。
 */
import { computed, onMounted } from "vue";
import {
  NConfigProvider,
  NDialogProvider,
  NLoadingBarProvider,
  NMessageProvider,
  NNotificationProvider,
  darkTheme,
  dateZhCN,
  lightTheme,
  zhCN,
} from "naive-ui";
import AppShell from "./layouts/AppShell.vue";
import NProviderBridge from "./components/NProviderBridge.vue";
import { buildOverrides } from "./theme/naive";
import { connect, initUpdateChannel, session } from "./api";

const theme = computed(() => (session.theme === "light" ? lightTheme : darkTheme));
const overrides = computed(() => buildOverrides(session.theme, session.density));

onMounted(() => {
  connect();
  // 更新状态订阅挂在根上：侧栏那颗灯和更新弹框都要它，
  // 放在 AppShell 里的话路由切换虽然不卸载、但语义上这是"应用级"的接线。
  initUpdateChannel();
});
</script>

<template>
  <n-config-provider
    class="app-provider"
    :theme="theme"
    :theme-overrides="overrides"
    :locale="zhCN"
    :date-locale="dateZhCN"
    :inline-theme-disabled="false"
  >
    <n-loading-bar-provider>
      <n-dialog-provider>
        <n-notification-provider>
          <n-message-provider>
            <NProviderBridge>
              <AppShell />
            </NProviderBridge>
          </n-message-provider>
        </n-notification-provider>
      </n-dialog-provider>
    </n-loading-bar-provider>
  </n-config-provider>
</template>

<style>
/* 高度链要一路接上，否则 AppShell 撑不开、内部滚动区会失效 */
.app-provider {
  height: 100%;
}
</style>
