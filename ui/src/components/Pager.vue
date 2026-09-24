<script setup>
/**
 * 分页条。包一层而不是在各页直接写 n-pagination，是为了把「显示第几页 / 共几页 /
 * 共几条」这个口径固定下来 —— 三张表（主页清单、下载记录、任务历史）都用它，
 * 各写一份迟早出现一处显示总数、一处显示当前页条数。
 *
 * 页数 <= 1 时调用方干脆不渲染（空表不需要分页条）。
 */
import { NPagination } from "naive-ui";

const props = defineProps({
  page: { type: Number, default: 1 },
  pages: { type: Number, default: 1 },
  count: { type: Number, default: 0 },
  size: { type: String, default: "small" },
});
const emit = defineEmits(["change"]);
</script>

<template>
  <div class="pager" data-test="pager">
    <span class="t-aux t-dim">共 {{ count }} 条</span>
    <n-pagination
      :page="props.page" :page-count="props.pages" :size="props.size"
      :page-slot="5" @update:page="(value) => emit('change', value)"
    />
  </div>
</template>

<style scoped>
.pager {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: var(--sp-sm);
}
/* 窄窗：分页条靠左对齐，免得右侧被裁掉 */
@media (max-width: 720px) {
  .pager {
    justify-content: flex-start;
  }
}
</style>
