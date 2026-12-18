/**
 * 记录页的布局测量、封面虚拟窗口与无限滚动。
 *
 * 任务历史在 `.tl-card` 里滚，作品记录在表格体或封面网格 `.grid-card` 里滚；
 * 三者都挂在本页 `.page` 的捕获阶段滚动监听上，并在 rAF 中合并处理。
 */

import { computed, nextTick, ref } from "vue";
import { data, loadMoreRecords, loadMoreRuns, refreshRecords } from "../stores/data";

const GRID_OVERSCAN = 2;
const MORE_MARGIN = 160;
const RETRY_COOLDOWN_MS = 1200;

export function useRecordsScroll({
  pageEl, headEl, opsEl, cardEl, gridCardEl, footEl, tab, view,
}) {
  const tableMax = ref(320);
  let resizeWatch = null;

  function measureTableMax() {
    const page = pageEl.value;
    const card = cardEl.value;
    if (!page || !card) return;
    const pageRect = page.getBoundingClientRect();
    const cardRect = card.getBoundingClientRect();
    if (!pageRect.height || !cardRect.height) return;
    const pageStyle = getComputedStyle(page);
    const paneStyle = getComputedStyle(card.parentElement || page);
    const gap = parseFloat(paneStyle.rowGap) || 0;
    const footH = footEl.value ? footEl.value.getBoundingClientRect().height : 0;
    const cardOuter = Math.min(
      cardRect.height,
      pageRect.height - (parseFloat(pageStyle.paddingBottom) || 0) - gap - footH -
        (cardRect.top - pageRect.top)
    );
    const cardStyle = getComputedStyle(card);
    const inner =
      cardOuter -
      (parseFloat(cardStyle.paddingTop) || 0) -
      (parseFloat(cardStyle.paddingBottom) || 0) -
      (parseFloat(cardStyle.borderTopWidth) || 0) -
      (parseFloat(cardStyle.borderBottomWidth) || 0);
    const head = card.querySelector("thead");
    const headerH = head ? head.getBoundingClientRect().height : 0;
    let next = Math.max(160, Math.floor(inner - headerH));
    const rowEl = card.querySelector("tbody tr");
    const rowH = rowEl ? rowEl.getBoundingClientRect().height : 0;
    if (rowH > 1) next = Math.round(Math.floor(next / rowH) * rowH);
    if (Math.abs(next - tableMax.value) > 2) tableMax.value = next;
  }

  function watchLayout() {
    if (resizeWatch) resizeWatch.disconnect();
    resizeWatch = new ResizeObserver(() => {
      measureTableMax();
      measureGridWindow();
    });
    for (const el of [pageEl, headEl, opsEl, cardEl, gridCardEl, footEl]) {
      if (el.value) resizeWatch.observe(el.value);
    }
    nextTick(() => {
      measureTableMax();
      measureGridWindow();
    });
  }

  function stopLayoutWatch() {
    if (resizeWatch) resizeWatch.disconnect();
    resizeWatch = null;
  }

  /* ---------------------------------------------------------- 封面虚拟窗口 */
  const gridScrollTop = ref(0);
  const gridViewH = ref(0);
  const gridCols = ref(1);
  const gridRowStride = ref(0);
  const gridRowGap = ref(0);
  let lastGridRow = -1;

  const gridTotalRows = computed(() =>
    Math.ceil(data.records.rows.length / Math.max(1, gridCols.value))
  );
  const gridStartRow = computed(() => {
    if (!gridRowStride.value) return 0;
    const raw = Math.max(0, Math.floor(gridScrollTop.value / gridRowStride.value) - GRID_OVERSCAN);
    return Math.min(raw, Math.max(0, gridTotalRows.value - 1));
  });
  const gridEndRow = computed(() => {
    if (!gridRowStride.value) return gridTotalRows.value;
    const span = Math.ceil(gridViewH.value / gridRowStride.value) + GRID_OVERSCAN * 2 + 1;
    return Math.min(gridTotalRows.value, gridStartRow.value + span);
  });
  const gridWindowRows = computed(() => {
    const list = data.records.rows;
    if (!list.length || !gridRowStride.value) return list;
    const cols = Math.max(1, gridCols.value);
    return list.slice(gridStartRow.value * cols, gridEndRow.value * cols);
  });
  const gridTopStrut = computed(() => gridStartRow.value * gridRowStride.value);
  const gridBottomStrut = computed(() =>
    Math.max(0, (gridTotalRows.value - gridEndRow.value) * gridRowStride.value + gridRowGap.value)
  );

  function measureGridWindow() {
    const card = gridCardEl.value;
    if (!card || !card.clientHeight) return;
    gridViewH.value = card.clientHeight;
    const grid = card.querySelector(".media-grid");
    if (!grid) return;
    const template = getComputedStyle(grid).gridTemplateColumns;
    const n = template.split(" ").filter(Boolean).length;
    if (n > 0 && n !== gridCols.value) gridCols.value = n;
    const tile = grid.querySelector("[data-tile]");
    if (tile) {
      const gap = parseFloat(getComputedStyle(grid).rowGap) || 0;
      gridRowGap.value = gap;
      const stride = tile.getBoundingClientRect().height + gap;
      if (Math.abs(stride - gridRowStride.value) > 0.5) gridRowStride.value = stride;
    }
    if (gridRowStride.value > 0) {
      const row = Math.floor(card.scrollTop / gridRowStride.value);
      lastGridRow = row;
      const snapped = row * gridRowStride.value;
      if (snapped !== gridScrollTop.value) gridScrollTop.value = snapped;
    }
  }

  function syncGridScroll() {
    const card = gridCardEl.value;
    if (!card) return;
    const stride = gridRowStride.value;
    if (stride > 0) {
      const row = Math.floor(card.scrollTop / stride);
      if (row !== lastGridRow) {
        lastGridRow = row;
        gridScrollTop.value = row * stride;
      }
    } else if (gridScrollTop.value !== card.scrollTop) {
      gridScrollTop.value = card.scrollTop;
    }
  }

  function resetGridWindowTop() {
    gridScrollTop.value = 0;
    lastGridRow = 0;
  }

  /* ---------------------------------------------------------- 无限滚动 */
  const loadingRuns = ref(false);
  const loadingRecords = ref(false);
  let loadRetryAfter = 0;

  function nearBottom(el) {
    return Boolean(el) && el.scrollHeight - el.scrollTop - el.clientHeight <= MORE_MARGIN;
  }

  function runsBox() {
    return pageEl.value ? pageEl.value.querySelector(".tl-card") : null;
  }

  function tableBox() {
    const root = pageEl.value;
    if (!root) return null;
    const table = root.querySelector('[data-test="records-table"]');
    if (!table) return null;
    return table.querySelector(".v-vl") || table.querySelector(".n-scrollbar-container");
  }

  function recordsBox() {
    if (!pageEl.value) return null;
    if (view.value === "table") return tableBox();
    return pageEl.value.querySelector(".grid-card");
  }

  async function refreshRecordsView(patch = {}) {
    const box = recordsBox();
    if (box) box.scrollTop = 0;
    resetGridWindowTop();
    return refreshRecords(patch);
  }

  async function fillRuns() {
    if (loadingRuns.value || tab.value !== "runs") return;
    if (performance.now() < loadRetryAfter) return;
    if (!nearBottom(runsBox())) return;
    loadingRuns.value = true;
    try {
      while (data.runs.page < data.runs.pages) {
        const el = runsBox();
        if (!el || !nearBottom(el)) break;
        const before = data.runs.page;
        await loadMoreRuns();
        await nextTick();
        if (data.runs.page <= before) {
          loadRetryAfter = performance.now() + RETRY_COOLDOWN_MS;
          break;
        }
      }
    } finally {
      loadingRuns.value = false;
    }
  }

  async function waitForGridItems() {
    for (let i = 0; i < 30; i += 1) {
      const card = pageEl.value ? pageEl.value.querySelector(".grid-card") : null;
      if (!card) return false;
      if (!data.records.rows.length || card.querySelector('[data-test="grid-item"]')) {
        return true;
      }
      await new Promise((resolve) => requestAnimationFrame(resolve));
    }
    return false;
  }

  async function fillRecords() {
    if (loadingRecords.value || tab.value !== "records") return;
    if (performance.now() < loadRetryAfter) return;
    loadingRecords.value = true;
    try {
      if (view.value === "grid") {
        if (!(await waitForGridItems())) return;
        if (!gridRowStride.value) measureGridWindow();
        if (tab.value !== "records" || view.value !== "grid") return;
      }
      if (!nearBottom(recordsBox())) return;
      while (data.records.page < data.records.pages) {
        const el = recordsBox();
        if (!el || !nearBottom(el)) break;
        const before = data.records.page;
        await loadMoreRecords();
        await nextTick();
        if (data.records.page <= before) {
          loadRetryAfter = performance.now() + RETRY_COOLDOWN_MS;
          break;
        }
      }
    } finally {
      loadingRecords.value = false;
    }
  }

  let scrollRaf = 0;
  let scrollTarget = "";

  function onPageScroll(event) {
    const el = event.target;
    if (!(el instanceof HTMLElement)) return;
    if (el.classList.contains("grid-card")) scrollTarget = "grid";
    else if (el.classList.contains("tl-card")) scrollTarget = "runs";
    else if (el.closest('[data-test="records-table"]')
             && (el.classList.contains("v-vl") || el.classList.contains("n-scrollbar-container"))) {
      scrollTarget = "table";
    } else return;
    if (scrollRaf) return;
    scrollRaf = requestAnimationFrame(() => {
      scrollRaf = 0;
      const kind = scrollTarget;
      scrollTarget = "";
      if (kind === "grid") {
        syncGridScroll();
        fillRecords();
      } else if (kind === "runs") {
        fillRuns();
      } else if (kind === "table") {
        fillRecords();
      }
    });
  }

  function resetListScroll() {
    const root = pageEl.value;
    if (!root) return;
    const boxes = [root.querySelector(".tl-card"), root.querySelector(".grid-card"), tableBox()];
    for (const el of boxes) if (el) el.scrollTop = 0;
    resetGridWindowTop();
  }

  function onTableReady() {
    nextTick(() => {
      measureTableMax();
      fillRecords();
    });
  }

  return {
    tableMax, measureTableMax, watchLayout, stopLayoutWatch,
    gridScrollTop, gridViewH, gridCols, gridRowStride, gridRowGap,
    gridTotalRows, gridStartRow, gridEndRow, gridWindowRows,
    gridTopStrut, gridBottomStrut, measureGridWindow, syncGridScroll, resetGridWindowTop,
    loadingRuns, loadingRecords, refreshRecordsView, fillRuns, fillRecords,
    onPageScroll, resetListScroll, onTableReady,
  };
}
