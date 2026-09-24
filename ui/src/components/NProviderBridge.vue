<script setup>
/**
 * 把 Naive UI 的 message / dialog / notification 实例挂到全局。
 *
 * 必须在 provider 的子树里调用 useXxx()，所以这一层是必需的中转：
 * store 里的 notify() / confirmAction() 会被 SSE 回调这类非组件上下文调用，
 * 它们拿不到 useMessage()，只能读这里挂上去的实例。
 */
import { useDialog, useLoadingBar, useMessage, useNotification } from "naive-ui";
import { bindProviders } from "../stores/ui";

bindProviders({
  message: useMessage(),
  dialog: useDialog(),
  notification: useNotification(),
  loadingBar: useLoadingBar(),
});
</script>

<template>
  <slot />
</template>
