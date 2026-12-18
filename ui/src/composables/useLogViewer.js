/**
 * 设置页「数据与诊断」的日志查看器：解析日志行、按序号防并发覆盖、自动载入最新一份。
 */

import { ref } from "vue";
import { readLog } from "../stores/data";
import { notify } from "../stores/ui";

const LOG_LINE = /^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\s+(\w+)\s+(.*)$/;

export function parseLogLines(raw) {
  return raw.map((text, index) => {
    const matched = LOG_LINE.exec(text);
    if (matched) {
      return {
        id: index,
        ts: matched[1].slice(11),
        level: matched[2].toLowerCase(),
        text: matched[3],
      };
    }
    return { id: index, ts: "", level: "info", text };
  });
}

export function useLogViewer() {
  const logLines = ref([]);
  const currentLog = ref("");
  let logSeq = 0;

  async function loadLog(name) {
    const seq = ++logSeq;
    const result = await readLog(name, 500);
    if (seq !== logSeq) return;
    if (!result.ok) {
      notify(false, "读不了这个日志", result.error || "");
      return;
    }
    currentLog.value = result.name;
    logLines.value = parseLogLines(result.lines || []);
  }

  async function autoLoadLatestLog(logs, { refresh = false } = {}) {
    const rows = logs?.rows || [];
    if (!rows.length) {
      currentLog.value = "";
      logLines.value = [];
      return;
    }
    if (currentLog.value && rows.some((row) => row.name === currentLog.value)) {
      if (refresh) await loadLog(currentLog.value);
      return;
    }
    const preferred = rows.some((row) => row.name === logs.current)
      ? logs.current
      : rows[0].name;
    await loadLog(preferred);
  }

  return { logLines, currentLog, loadLog, autoLoadLatestLog };
}
