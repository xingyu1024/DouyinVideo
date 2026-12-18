<script setup>
/**
 * 主播档案详情抽屉：主页清单行尾第五枚圆钮（详情）的落点。
 *
 * 为什么是抽屉而不是常驻列：用户 2026-10-17 拍板「不要次级信息」—— 清单行保持
 * 单行，档案里的目录、时间、改名履历、备注这些"看过一眼就够了"的事实收进抽屉，
 * 要看才拉，不占清单的日常画面。
 *
 * 三件与外壳相关的事，抄 TaskDetailDrawer 的既有形态：
 *  ① 原生 WebContentsView 永远盖在 DOM 上，z-index 对它无效 —— 抽屉打开时
 *     必须 pushOverlay() 把视图挪到 1×1 角落，关掉 popOverlay() 摆回来；
 *  ② 620px 全高右侧抽屉，窄窗（<640px）收到 `calc(100vw - 24px)`，
 *     否则抽屉会宽过窗口、左沿被切掉（min() 的写法同 MediaPreview 的弹窗）；
 *  ③ 卸载时若还开着要补一次 pop，否则遮罩计数只增不减（stores/ui.js）。
 *
 * 数据口径：`GET /api/authors/{id}` 回 `{ record, history }`（内核
 * `handler.py::_author_detail`，前端从没用过它，这次是第一个消费方）。
 * 打开即拉、关闭即清 —— 不缓存跨行数据，切行重新拉；连点两行时旧响应后到
 * 会被请求序号挡掉。
 */
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { NDrawer, NDrawerContent } from "naive-ui";
import AppIcon from "./AppIcon.vue";
import { getAuthorDetail, openInBrowser, popOverlay, pushOverlay } from "../api";
import { avatarChar, isEmojiChar } from "../utils/format";

const props = defineProps({
  show: { type: Boolean, default: false },
  authorId: { type: [Number, String], default: null },
});
const emit = defineEmits(["update:show"]);

const visible = computed({
  get: () => props.show,
  set: (value) => emit("update:show", value),
});

/** 与任务详情抽屉同一档宽度；窄窗收到视口内，别让左沿被窗口切掉。 */
const DRAWER_WIDTH = "min(620px, calc(100vw - 24px))";

const loading = ref(false);
const error = ref("");
const record = ref(null);
const history = ref([]);
/** 请求序号：连点两行（或关了再开另一行）时只认最后发出去的那一次。 */
let loadSeq = 0;

async function load() {
  const id = props.authorId;
  if (id === null || id === undefined || id === "") return;
  const seq = (loadSeq += 1);
  loading.value = true;
  error.value = "";
  record.value = null;
  history.value = [];
  const result = await getAuthorDetail(id);
  // 期间又开了另一行、或抽屉已经关上：这份响应是旧的，丢
  if (seq !== loadSeq) return;
  loading.value = false;
  // 档案不存在时内核回的是 {"record": {}}（_as_row(None) → {}），
  // 空对象也是真值 —— 认 id，不认对象在不在。
  if (result && result.record && result.record.id) {
    record.value = result.record;
    history.value = Array.isArray(result.history) ? result.history : [];
  } else {
    error.value = (result && result.error) || "这条档案不存在，可能已被删除";
  }
}

watch(
  () => props.show,
  (open, prev) => {
    if (open) {
      pushOverlay();
      load();
    } else if (prev) {
      popOverlay();
      // 关掉就不再持有这一位：履历、覆写目录、备注都清走，切行重新拉
      loadSeq += 1;
      loading.value = false;
      error.value = "";
      record.value = null;
      history.value = [];
    }
  },
  { immediate: true }
);

/* 开着的时候换 authorId（父层换行不关抽屉的话）：重新拉，别留着上一位。
   本页的实际路径是"先关再开"，这条是兜底 —— 少它就是一种"看着开了另一位、
   内容还是旧的"的串数据。 */
watch(
  () => props.authorId,
  () => { if (props.show) load(); }
);

// 抽屉还开着就被卸载时补一次 pop，否则遮罩计数只增不减（见 stores/ui.js）
onBeforeUnmount(() => { if (props.show) popOverlay(); });

/** 头部字母章：与清单行同一套头像字符口径（emoji 不套底色）。 */
const avatar = computed(() => avatarChar(record.value?.nickname, "?"));
const avatarPlain = computed(() => !isEmojiChar(avatar.value));

/** 空值统一「—」，别把空串画成一行什么都没有的东西。 */
function dash(value) {
  const text = String(value ?? "").trim();
  return text || "—";
}
</script>

<template>
  <n-drawer v-model:show="visible" :width="DRAWER_WIDTH" placement="right">
    <n-drawer-content closable data-test="author-detail-drawer">
      <template #header>
        <div class="detail-head">
          <span
            class="detail-avatar"
            :class="{ 'avatar-plain': avatarPlain }"
            aria-hidden="true"
          >{{ avatar }}</span>
          <span class="detail-name clip" data-test="detail-name">
            {{ record ? record.nickname || "（无名）" : "主播详情" }}
          </span>
        </div>
      </template>

      <div class="detail-body">
        <p v-if="loading" class="detail-hint" data-test="detail-loading">正在读取档案…</p>
        <p v-else-if="error" class="detail-error" data-test="detail-error">{{ error }}</p>

        <template v-else-if="record">
          <!-- a. 主页链接：点开内嵌浏览器（与清单行链接列同一口径，
               不用 <a href> —— 界面本身是 http 页面，真跳转会把整页带走） -->
          <div v-if="record.homepage_url" class="detail-link-row">
            <span
              class="detail-link mono clip"
              data-test="detail-link"
              :title="record.homepage_url"
              @click="openInBrowser(record.homepage_url)"
            >{{ record.homepage_url }}</span>
            <AppIcon name="link" :size="13" class="detail-link-icon" />
          </div>
          <p v-else class="detail-hint">这条档案没有主页链接</p>

          <!-- b. 磁盘目录：实际落盘的目录名；覆写值非空才注明
               （docs/data-layer.md §5：save_dir 只影响之后的落点，已有文件不搬） -->
          <section class="detail-sec">
            <h3 class="detail-sec-title lbl">磁盘目录</h3>
            <div class="detail-rows">
              <div class="detail-row">
                <span class="detail-key">目录名</span>
                <span class="detail-val mono" data-test="detail-folder">
                  {{ dash(record.folder_name) }}
                </span>
              </div>
            </div>
            <p v-if="record.save_dir" class="detail-note" data-test="detail-save-dir">
              保存位置覆写：{{ record.save_dir }}
            </p>
          </section>

          <!-- c. 时间：上次采集 / 建档 / 更新，三个都可能是空（从没采过） -->
          <section class="detail-sec">
            <h3 class="detail-sec-title lbl">时间</h3>
            <div class="detail-rows" data-test="detail-times">
              <div class="detail-row">
                <span class="detail-key">上次采集</span>
                <span class="detail-val num">{{ dash(record.last_collect_at) }}</span>
              </div>
              <div class="detail-row">
                <span class="detail-key">建档</span>
                <span class="detail-val num">{{ dash(record.created_at) }}</span>
              </div>
              <div class="detail-row">
                <span class="detail-key">更新</span>
                <span class="detail-val num">{{ dash(record.updated_at) }}</span>
              </div>
            </div>
          </section>

          <!-- d. 改名履历：一条一行「旧名 → 新名 · 时间」；改名的同时还动了
               磁盘目录才标注目录同步（renamed 为真）。空履历明说"无改名记录"，
               不留一片空白。 -->
          <section class="detail-sec">
            <h3 class="detail-sec-title lbl">改名履历</h3>
            <p v-if="!history.length" class="detail-hint" data-test="detail-history-empty">
              无改名记录
            </p>
            <ul v-else class="detail-hist" data-test="detail-history">
              <li v-for="item in history" :key="item.id" class="hist-item">
                <div class="hist-line">
                  <span class="hist-names">
                    <b>{{ item.old_name || "（无名）" }}</b>
                    <span class="hist-arrow">→</span>
                    {{ item.new_name || "（无名）" }}
                  </span>
                  <span class="hist-time num">{{ dash(item.changed_at) }}</span>
                </div>
                <p v-if="item.renamed" class="hist-dir">
                  目录同步改名：{{ item.old_folder || "—" }} → {{ item.new_folder || "—" }}
                </p>
              </li>
            </ul>
          </section>

          <!-- e. 备注：非空才显示 -->
          <section v-if="record.remark" class="detail-sec">
            <h3 class="detail-sec-title lbl">备注</h3>
            <p class="detail-remark" data-test="detail-remark">{{ record.remark }}</p>
          </section>
        </template>
      </div>
    </n-drawer-content>
  </n-drawer>
</template>

<style scoped>
/* 抽屉 teleport 到 body，但这里排的每一行都是本组件自己渲染的节点，
   scoped 的属性选择器照样命中（同 TaskDetailPanels 在抽屉里的写法）；
   选不中的是 naive 的抽屉外壳，所以宽度走 :width 内联，不在这里写。 */

.detail-head {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  min-width: 0;
}
.detail-avatar {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: var(--fill-soft);
  box-shadow: inset 0 0 0 1px var(--line);
  display: grid;
  place-items: center;
  font-size: var(--fs-aux);
  font-weight: 600;
  line-height: 1;
  color: var(--text-2);
  flex: none;
  user-select: none;
}
.avatar-plain {
  background: var(--brand-soft);
  color: var(--brand-text);
}
.detail-name {
  flex: 1 1 auto;
  min-width: 0;
  font-size: var(--fs-h3);
  line-height: var(--lh-h3);
  font-weight: var(--fw-medium);
  color: var(--text-1);
}

.detail-body {
  display: flex;
  flex-direction: column;
  gap: var(--sp-lg);
}
.detail-hint {
  margin: 0;
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--text-3);
}
.detail-error {
  margin: 0;
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--err);
}

/* 链接行：一条等宽小字 + 一枚链接图标，hover 亮成辅助青 —— 与清单页链接列
   同一档语义（辅助青在这里只做"可点"的提示，不是运行态）。 */
.detail-link-row {
  display: flex;
  align-items: center;
  gap: var(--sp-xs);
  min-width: 0;
  padding: var(--sp-sm) var(--sp-md);
  border-radius: var(--r-md);
  background: var(--bg-well);
  box-shadow: inset 0 2px 6px var(--well-depth);
}
.detail-link {
  flex: 1 1 auto;
  min-width: 0;
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--text-2);
  cursor: pointer;
  transition: color var(--mo-fast) var(--ease);
}
.detail-link:hover {
  color: var(--alt);
}
.detail-link-icon {
  color: var(--text-3);
  flex: none;
}

.detail-sec {
  display: flex;
  flex-direction: column;
  gap: var(--sp-sm);
}
.detail-sec-title {
  margin: 0;
  font-size: var(--fs-note);
  line-height: var(--lh-note);
  font-weight: var(--fw-medium);
}

/* 事实行：左标签右取值，底部一道发丝线 —— 与记录页详情列 .side-row 同一版式，
   两处都是"一行一个事实"的读法。 */
.detail-rows {
  display: flex;
  flex-direction: column;
}
.detail-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sp-md);
  padding: var(--sp-xs) 0;
  border-bottom: 1px solid var(--line);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
}
.detail-row:last-child {
  border-bottom: none;
}
.detail-key {
  color: var(--text-3);
  flex: none;
}
.detail-val {
  color: var(--text-1);
  text-align: right;
  word-break: break-all;
}
.detail-note {
  margin: 0;
  font-size: var(--fs-note);
  line-height: var(--lh-note);
  color: var(--text-2);
  word-break: break-all;
}

/* 履历：每条一行名字流转 + 时间；动了目录的再加一行小注。 */
.detail-hist {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: var(--sp-sm);
}
.hist-item {
  padding: var(--sp-sm) var(--sp-md);
  border-radius: var(--r-md);
  background: var(--fill-soft);
}
.hist-line {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sp-md);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
}
.hist-names {
  min-width: 0;
  color: var(--text-1);
  /* 昵称可能很长：两行截断，别把履历格撑成一张卡片（clip2 那个类是
     MediaGrid 的 scoped 私有版式，跨组件不生效，这里自己写一份） */
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  overflow: hidden;
  word-break: break-word;
}
.hist-names b {
  font-weight: var(--fw-medium);
}
.hist-arrow {
  margin: 0 var(--sp-xs);
  color: var(--text-3);
}
.hist-time {
  flex: none;
  color: var(--text-2);
}
.hist-dir {
  margin: var(--sp-xs) 0 0;
  font-size: var(--fs-note);
  line-height: var(--lh-note);
  color: var(--text-2);
  word-break: break-all;
}
.detail-remark {
  margin: 0;
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--text-1);
  word-break: break-all;
  white-space: pre-wrap;
}
</style>
