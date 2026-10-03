<script setup>
/**
 * 修改主页清单里的一个主播。
 *
 * 字段只有三个 —— 主播名称、链接地址、保存位置（用户明确"其他的都不要"）。
 * 版式照参考图：标签在上、框在下，右下角两个按钮。
 *
 * ⚠ 改「主播名称」会联动磁盘目录名（只改目录、不改已下载的文件名），
 * 这是既有约定，所以按钮文案用"保存并改名"而不是含糊的"确定"。
 */
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { NButton, NInput, NModal, useMessage } from "naive-ui";
import AppIcon from "./AppIcon.vue";
import { popOverlay, pushOverlay, updateAuthor } from "../api";
import { pickDirectory } from "../utils/desktop";

/**
 * 宽度只能内联给：卡片式模态的内容被 teleport 到 body，
 * 组件里的 scoped 样式（`[data-v-xxx]`）选不中它，写了也不生效。
 * 这里用令牌变量而不是写死像素，保持"改令牌就改全局"。
 */
const cardStyle = {
  width: "var(--dialog-w)",
  maxWidth: "var(--dialog-max-vw)",
};

const props = defineProps({
  show: { type: Boolean, default: false },
  record: { type: Object, default: null },
});
const emit = defineEmits(["update:show", "saved"]);

const message = useMessage();
const nickname = ref("");
const homepage = ref("");
const saveDir = ref("");
const saving = ref(false);

const visible = computed({
  get: () => props.show,
  set: (value) => emit("update:show", value),
});

const changed = computed(() => {
  const row = props.record || {};
  return nickname.value.trim() !== (row.nickname || "")
    || homepage.value.trim() !== (row.homepage_url || "")
    || saveDir.value.trim() !== (row.save_dir || "");
});

watch(
  () => props.show,
  (open) => {
    if (open) {
      const row = props.record || {};
      nickname.value = row.nickname || "";
      homepage.value = row.homepage_url || "";
      saveDir.value = row.save_dir || "";
      pushOverlay();
    } else {
      popOverlay();
    }
  }
);

// 弹窗还开着就被卸载时补一次 pop，否则遮罩计数只增不减（见 stores/ui.js）
onBeforeUnmount(() => { if (props.show) popOverlay(); });

async function pick() {
  const picked = await pickDirectory();
  if (picked) saveDir.value = picked;
}

async function save() {
  if (!props.record) return;
  if (!nickname.value.trim()) {
    message.error("主播名称不能为空");
    return;
  }
  saving.value = true;
  try {
    const result = await updateAuthor(props.record.id, {
      nickname: nickname.value.trim(),
      homepage_url: homepage.value.trim(),
      save_dir: saveDir.value.trim(),
    });
    if (!result.ok) {
      message.error(result.error || "保存失败");
      return;
    }
    if (result.moved) message.success("已同步重命名磁盘目录");
    else message.success("已保存");
    visible.value = false;
    emit("saved", result);
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <n-modal
    v-model:show="visible" preset="card" :style="cardStyle" :bordered="false"
    :mask-closable="false"
    data-test="author-edit-modal"
  >
    <template #header>
      <div class="flex items-center gap-2">
        <AppIcon name="edit" :size="16" />
        <span>修改主播</span>
      </div>
    </template>

    <div class="fields">
      <label class="field">
        <span class="field-label">主播名称</span>
        <n-input v-model:value="nickname" placeholder="抖音上的昵称" data-test="edit-nickname" />
        <span class="field-hint">改名会同步重命名磁盘目录，已下载的文件名不受影响</span>
      </label>

      <label class="field">
        <span class="field-label">链接地址</span>
        <n-input
          v-model:value="homepage" placeholder="https://www.douyin.com/user/…"
          :spellcheck="false" data-test="edit-homepage"
        />
      </label>

      <label class="field">
        <span class="field-label">保存位置</span>
        <div class="flex gap-2">
          <n-input
            v-model:value="saveDir" class="flex-1"
            placeholder="留空表示按「保存根目录 / 模式目录 / 主播名」推导"
            :spellcheck="false" data-test="edit-savedir"
          />
          <n-button @click="pick">
            <template #icon><AppIcon name="openFolder" :size="15" /></template>
            选择
          </n-button>
        </div>
        <span class="field-hint">只影响之后下载的文件放哪，已有的文件不会被搬动</span>
      </label>
    </div>

    <template #footer>
      <div class="flex justify-end gap-2">
        <n-button data-test="edit-cancel" @click="visible = false">取消</n-button>
        <n-button
          type="primary" :loading="saving" :disabled="!changed"
          data-test="edit-save" @click="save"
        >
          保存
        </n-button>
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
</style>
