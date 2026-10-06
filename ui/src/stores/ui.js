/**
 * 提示与确认的桥。
 *
 * 为什么需要这一层：Naive UI 的 `useMessage()` / `useDialog()` 只能在
 * provider 的子树里调用，而这里的 notify / confirmAction 会被**非组件上下文**
 * 触发（SSE 回调、定时器、store 里的 async 函数）。所以由 `NProviderBridge`
 * 在挂载后把实例挂到模块级变量上，别处直接用。
 */

import { computed, reactive, shallowRef } from "vue";

/** Naive UI 实例。挂载后由 NProviderBridge 回填。 */
export const messageApi = shallowRef(null);
export const dialogApi = shallowRef(null);
export const notificationApi = shallowRef(null);
export const loadingBarApi = shallowRef(null);

/**
 * 遮罩层计数。内嵌浏览器是 Electron 的原生层，永远盖在 DOM 之上，
 * z-index 对它无效 —— 所以模态打开期间要把它临时挪到 1×1 的角落去。
 *
 * **计数必须配平**：push 与 pop 是一对，只增不减会把浏览器永久停在 1×1 ——
 * 表现为「去登录」按钮看着能点、点了没反应，只能重启界面。各处都是
 * 「打开时 push、关闭时 pop」，所以每个 push 的组件还要在 onBeforeUnmount 里
 * 补一次 pop：弹窗还开着就被卸载（路由切换、SSE 掉线后 ask 被清）时，
 * 那个 pop 永远不会来。
 */
export const ui = reactive({ overlays: 0 });

export const overlayOpen = computed(() => ui.overlays > 0);

export function pushOverlay() {
  ui.overlays += 1;
}

export function popOverlay() {
  ui.overlays = Math.max(0, ui.overlays - 1);
}

export function bindProviders({ message, dialog, notification, loadingBar }) {
  if (message) messageApi.value = message;
  if (dialog) dialogApi.value = dialog;
  if (notification) notificationApi.value = notification;
  if (loadingBar) loadingBarApi.value = loadingBar;
}

/**
 * 卡片式模态的宽度，三个对话框共用。
 *
 * 只能内联给：弹窗内容被 teleport 到 body，组件里的 scoped 样式选不中它，
 * 写在 `<style>` 里的宽度不生效。用令牌变量而不是像素，改一档就改全站弹窗。
 */
export const dialogStyle = { width: "var(--dialog-w)", maxWidth: "var(--dialog-max-vw)" };

const DURATION = { ok: 3200, fail: 5200 };

/**
 * 统一消息语义（标准化方案 §4.3）：
 * 成功 → success、失败 → error、需二次确认 → dialog.warning、长任务完成 → notification。
 */
export function notify(ok, title, detail = "") {
  const api = messageApi.value;
  const text = detail ? `${title}：${detail}` : title;
  if (!api) {
    // provider 还没就绪（极早期）：至少别把信息吞掉
    if (!ok) console.warn("[notify]", text);
    return;
  }
  (ok ? api.success : api.error)(text, { duration: ok ? DURATION.ok : DURATION.fail });
}

export function notifyInfo(title, detail = "") {
  const api = messageApi.value;
  if (!api) return;
  api.info(detail ? `${title}：${detail}` : title);
}

/** 任务完成这类"值得留痕"的结果用通知，普通反馈仍走 message。 */
export function notifyResult(ok, title, detail = "") {
  const api = messageApi.value;
  if (!api) {
    notify(ok, title, detail);
    return;
  }
  api[ok ? "success" : "error"]({
    title,
    content: detail || "",
    duration: ok ? 4000 : 6500,
    keepAliveOnHover: true,
  });
}

/**
 * 确认框。返回 Promise<boolean>。
 *
 * danger 只影响色调（警告色），不改变主按钮颜色 —— 删除类操作靠文案说清后果，
 * 不靠颜色吓人。
 */
export function confirmAction(
  title,
  detail = "",
  okText = "确定",
  danger = true
) {
  return new Promise((resolve) => {
    const api = dialogApi.value;
    if (!api) {
      resolve(window.confirm(detail ? `${title}\n\n${detail}` : title));
      return;
    }
    let settled = false;
    pushOverlay();
    const done = (value) => {
      popOverlay();
      if (settled) return;
      settled = true;
      resolve(value);
    };
    api[danger ? "warning" : "info"]({
      title,
      content: detail,
      positiveText: okText,
      negativeText: "取消",
      onPositiveClick: () => done(true),
      onNegativeClick: () => done(false),
      onClose: () => done(false),
      onMaskClick: () => done(false),
    });
  });
}
