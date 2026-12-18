/**
 * 设置页「数据与诊断」的进程内存读数（T12）。
 *
 * 只在诊断页可见时按 3 秒轮询；只读、拿不到就显示「—」，不弹错。
 */

import { computed, ref } from "vue";
import * as fmt from "../utils/format";
import { appMetrics, inDesktop } from "../utils/desktop";

export const MEMORY_POLL_MS = 3000;
const MEMORY_TYPE_LABEL = { Browser: "主进程", Tab: "界面", GPU: "GPU" };
const MEMORY_ORDER = ["主进程", "界面", "GPU", "其它"];

export function useMemoryMetrics() {
  const memory = ref(null);
  const memoryAt = ref("");
  let memoryTimer = null;

  const MEMORY_ROWS = computed(() => {
    const groups = new Map();
    for (const item of memory.value?.processes || []) {
      const label = MEMORY_TYPE_LABEL[item.type] || "其它";
      const current = groups.get(label) || { label, workingSet: 0, peak: 0 };
      current.workingSet += item.workingSet || 0;
      current.peak += item.peak || 0;
      groups.set(label, current);
    }
    return MEMORY_ORDER.filter((label) => groups.has(label)).map((label) => {
      const row = groups.get(label);
      return {
        label,
        value: fmt.fmtBytes(row.workingSet),
        detail: row.peak ? `峰值 ${fmt.fmtBytes(row.peak)}` : "",
      };
    });
  });

  const MEMORY_TOTAL = computed(() =>
    memory.value?.ok ? fmt.fmtBytes(memory.value.total || 0) : "—");

  async function pullMemory() {
    const result = await appMetrics();
    memory.value = result;
    if (!result?.at) return;
    const at = new Date(result.at);
    memoryAt.value = Number.isNaN(at.getTime())
      ? ""
      : at.toLocaleTimeString("zh-CN", { hour12: false });
  }

  function stopMemory() {
    if (memoryTimer) {
      clearInterval(memoryTimer);
      memoryTimer = null;
    }
  }

  function startMemory() {
    stopMemory();
    if (!inDesktop) return;
    pullMemory();
    memoryTimer = setInterval(pullMemory, MEMORY_POLL_MS);
  }

  return { MEMORY_ROWS, MEMORY_TOTAL, memoryAt, startMemory, stopMemory };
}
