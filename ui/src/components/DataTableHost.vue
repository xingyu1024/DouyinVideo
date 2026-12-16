<script setup>
/**
 * NDataTable 的异步壳：把 Naive 的 DataTable（打包后约 145KB）从记录页首屏
 * 拆出去，默认停在「任务历史」流水时不下载它，切到「作品记录 · 表格」才加载。
 * 属性与插槽原样透传给 n-data-table（含 #empty 空态插槽）。
 */
import { nextTick, onMounted } from "vue";
import { NDataTable } from "naive-ui";

defineOptions({ inheritAttrs: false });
const emit = defineEmits(["ready"]);

// 异步壳解析完成、表格真正挂进 DOM 之后通知宿主重量一次表体上限
// （宿主是 flex 铺满的，表格后到不一定改卡片外框尺寸，ResizeObserver 可能不响）。
onMounted(() => nextTick(() => emit("ready")));
</script>

<template>
  <n-data-table v-bind="$attrs">
    <template v-for="(_, name) in $slots" #[name]="slotProps">
      <slot :name="name" v-bind="slotProps || {}" />
    </template>
  </n-data-table>
</template>
