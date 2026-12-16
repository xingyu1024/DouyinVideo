<script setup>
/**
 * 任务详情抽屉：620px 全高版本，从全局任务条或标题栏打开。
 *
 * 正文在 TaskDetailPanels 里 —— 内嵌浏览器面板下方那条也用同一份，
 * 免得两处各写一遍、改一处忘一处。
 *
 * 这里只负责"抽屉"这件事本身：原生 WebContentsView 永远盖在 DOM 上，
 * z-index 对它无效，所以抽屉打开时必须把视图挪到 1×1 角落，关掉再摆回来。
 */
import { computed, onBeforeUnmount, watch } from "vue";
import { NDrawer, NDrawerContent } from "naive-ui";
import AppIcon from "./AppIcon.vue";
import TaskDetailPanels from "./TaskDetailPanels.vue";
import { popOverlay, pushOverlay } from "../api";

const props = defineProps({ show: { type: Boolean, default: false } });
const emit = defineEmits(["update:show"]);

const visible = computed({
  get: () => props.show,
  set: (value) => emit("update:show", value),
});

watch(
  () => props.show,
  (open, prev) => {
    if (open) pushOverlay();
    else if (prev) popOverlay();
  },
  { immediate: true }
);

// 抽屉还开着就被卸载时补一次 pop，否则遮罩计数只增不减（见 stores/ui.js）
onBeforeUnmount(() => { if (props.show) popOverlay(); });
</script>

<template>
  <n-drawer v-model:show="visible" :width="620" placement="right">
    <n-drawer-content closable data-test="detail-drawer">
      <template #header>
        <div class="flex items-center gap-2">
          <AppIcon name="terminal" :size="16" />
          <span>任务详情</span>
        </div>
      </template>

      <TaskDetailPanels />
    </n-drawer-content>
  </n-drawer>
</template>
