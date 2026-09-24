<script setup>
/** 图标出口。名称取 icons.js 里的语义名，颜色一律跟随 currentColor。 */
import { computed } from "vue";
import { NIcon } from "naive-ui";
import { icons } from "../icons";

const props = defineProps({
  name: { type: String, required: true },
  size: { type: [Number, String], default: 16 },
  color: { type: String, default: "" },
});

const component = computed(() => icons[props.name] || icons.info);
</script>

<template>
  <n-icon :component="component" :size="size" :color="color || undefined" />
</template>
