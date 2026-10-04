<script setup>
/**
 * 把一位主播加进主页清单，但**不采集作品**。
 *
 * 只有「采集」的世界里，加一个人就意味着开一次下载；这里给的是另一半：
 * 先把人攒进清单，作品留着以后统一采。内核为此走的是同一条任务通道
 * （mode=author），因为它也要开一次页面才能认出昵称与 sec_uid。
 *
 * 识别只做本地字符匹配（与首屏同一套 `recognize`）：认得出是主播主页就允许提交，
 * 短链也放行——它展开成什么由内核那一步的页面说了算，界面上不重复联网跳一次。
 */
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { NButton, NInput, NModal } from "naive-ui";
import AppIcon from "./AppIcon.vue";
import { diagnose, notify, popOverlay, pushOverlay, recognize, startTask, task } from "../api";

/** 卡片宽度内联给：teleport 到 body 后 scoped 样式选不中（见 AuthorEditDialog）。 */
const cardStyle = { width: "var(--dialog-w)", maxWidth: "var(--dialog-max-vw)" };

const props = defineProps({
  show: { type: Boolean, default: false },
});
const emit = defineEmits(["update:show"]);

const visible = computed({
  get: () => props.show,
  set: (value) => emit("update:show", value),
});

const link = ref("");
const busy = ref(false);
const failure = ref("");

const info = computed(() => recognize(link.value));
/** 主页与短链可提交：其它类型（作品 / 合集 / 收藏）压根不是"一位主播"。 */
const submittable = computed(
  () => info.value.ok && ["home", "short"].includes(info.value.kind)
);
/* 不再因为"有任务在跑"禁用：这一趟不下任何文件，忙的时候内核会把它排进
   待跑队列（见 app/api_context.TaskRunner），等当前任务收尾自动开跑。
   真正开页面认身份仍然只能串行，所以排队而不是并发。 */
const canStart = computed(() => submittable.value && !busy.value && !failure.value);

watch(
  () => props.show,
  (open) => {
    if (open) {
      link.value = "";
      busy.value = false;
      failure.value = "";
      pushOverlay();
    } else {
      popOverlay();
    }
  }
);

// 弹窗还开着就被卸载时补一次 pop，否则遮罩计数只增不减（见 stores/ui.js）
onBeforeUnmount(() => { if (props.show) popOverlay(); });

async function add() {
  if (!canStart.value) return;
  busy.value = true;
  const result = await startTask("author", info.value.url);
  busy.value = false;
  if (!result.ok) {
    // 失败留在弹窗里说，别关掉让用户以为没点上
    failure.value = diagnose(result.error).text;
    return;
  }
  visible.value = false;
  // 排队那条通知由 startTask 统一发（它还负责把任务条上的角标点亮），
  // 这里只报"当场就开跑"的情况，免得同一件事弹两遍
  if (!result.queued) {
    notify(true, "正在加入主页清单", "认出主播就完事，不会下载任何作品");
  }
}
</script>

<template>
  <n-modal
    v-model:show="visible" preset="card" :style="cardStyle" :bordered="false"
    :mask-closable="false" data-test="author-add-modal"
  >
    <template #header>
      <div class="flex items-center gap-2">
        <AppIcon name="list" :size="16" />
        <span>加入主页清单</span>
      </div>
    </template>

    <div class="fields">
      <label class="field">
        <span class="field-label">主播主页链接</span>
        <n-input
          v-model:value="link" placeholder="粘贴主页链接，也可以直接粘整段分享文案"
          :spellcheck="false" data-test="author-add-url"
        >
          <template #prefix><AppIcon name="link" :size="15" /></template>
        </n-input>
        <span v-if="task.running" class="field-hint" data-test="author-add-queued">
          当前有任务在跑，这一位会排进队列，等它结束再自动加入
        </span>
        <span v-else-if="failure" class="field-warn">{{ failure }}</span>
        <span v-else-if="link && !info.ok" class="field-warn">
          没识别出抖音链接，检查一下粘贴的内容
        </span>
        <span v-else-if="link && info.ok && !submittable" class="field-warn">
          这条是「{{ info.label }}」，要加入清单请用主播主页链接
        </span>
        <span v-else class="field-hint">
          只开一次页面认出这位主播就建档，作品数会显示出来，但一条都不下载
        </span>
      </label>
    </div>

    <template #footer>
      <div class="flex items-center justify-between gap-2">
        <span v-if="submittable" class="t-note t-dim">已识别：{{ info.label }}</span>
        <span v-else />
        <div class="flex gap-2">
          <n-button data-test="author-add-cancel" @click="visible = false">取消</n-button>
          <n-button
            type="primary" :loading="busy" :disabled="!canStart"
            data-test="author-add-ok" @click="add"
          >
            加入清单
          </n-button>
        </div>
      </div>
    </template>
  </n-modal>
</template>

<style scoped>
.fields {
  display: flex;
  flex-direction: column;
  gap: var(--sp-lg);
}
.field {
  display: flex;
  flex-direction: column;
  gap: var(--sp-xs);
}
.field-label {
  color: var(--text-2);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
}
.field-hint {
  color: var(--text-3);
  font-size: var(--fs-note);
  line-height: var(--lh-note);
}
.field-warn {
  color: var(--err);
  font-size: var(--fs-note);
  line-height: var(--lh-note);
}
</style>
