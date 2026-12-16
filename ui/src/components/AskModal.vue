<script setup>
/**
 * 内核提问弹窗（例如等待超时后重新索取链接）。
 *
 * 从 AppShell 拆出来按需加载：它带来的 Naive Modal / Input / focus-trap 一整套
 * 只在真的出现 `ask` 事件时才需要，不该压在首屏入口 chunk 里。
 * 遮罩计数（pushOverlay/popOverlay）跟着弹窗的挂载/显隐走，保证原生浏览器视图
 * 在弹窗出现时让位、关闭后摆回来。
 */
import { nextTick, onBeforeUnmount, ref, watch } from "vue";
import { NButton, NInput, NModal } from "naive-ui";
import AppIcon from "./AppIcon.vue";
import { answerAsk, dialogStyle, popOverlay, pushOverlay, task } from "../api";

const value = ref("");
const inputRef = ref(null);

watch(
  () => task.ask,
  (ask, prev) => {
    if (ask) {
      value.value = "";
      // task.ask 是整体替换的：连续两次提问（前一个还开着）不能重复 push
      if (!prev) pushOverlay();
      nextTick(() => inputRef.value?.focus());
    } else if (prev) {
      popOverlay();
    }
  },
  { immediate: true }
);

onBeforeUnmount(() => {
  if (task.ask) popOverlay();
});

function submit() {
  answerAsk(value.value);
}
</script>

<template>
  <n-modal
    :show="Boolean(task.ask)" preset="card" :style="dialogStyle" :bordered="false"
    :mask-closable="false" :closable="false" data-test="ask-modal"
  >
    <template #header>
      <div class="flex items-center gap-2">
        <AppIcon name="terminal" :size="16" />
        <span>需要输入</span>
      </div>
    </template>
    <!-- 间距交给全局的 .fields：弹窗内容 teleport 到 body，scoped 里写不上。 -->
    <div class="fields">
      <p class="m-0 t-body t-mute">{{ task.ask?.prompt }}</p>
      <n-input
        ref="inputRef"
        v-model:value="value" placeholder="输入后回车提交，留空表示跳过"
        data-test="ask-input" @keyup.enter="submit"
      />
      <div class="flex justify-end gap-2">
        <n-button size="small" data-test="ask-skip" @click="answerAsk('')">跳过</n-button>
        <n-button size="small" type="primary" data-test="ask-submit" @click="submit">
          提交
        </n-button>
      </div>
    </div>
  </n-modal>
</template>
