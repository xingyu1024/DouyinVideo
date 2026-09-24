/**
 * 内嵌浏览器视图（Electron 原生层）的摆位。
 *
 * 这块区域不是 DOM：它是 Electron 的 WebContentsView，永远盖在网页之上，
 * z-index 对它无效。渲染进程只能把矩形报给主进程，由主进程 setBounds。
 *
 * **折叠时为什么是 1×1 而不是隐藏**：隐藏（setVisible(false) 或挪出窗口）
 * 会让 Chromium 认为页面不可见，轻则定时器被节流、重则懒加载不再触发，
 * 表现为"采集卡在第一批数据"。留 1×1 像素在窗口内，页面始终是可见状态，
 * 而视觉上它只占一个像素，等于不存在。
 */

export const PARKED_BOUNDS = { x: 0, y: 0, width: 1, height: 1 };

function setBounds(rect) {
  const api = window.desktopAPI;
  if (!api?.setBrowserBounds) return false;
  try {
    api.setBrowserBounds(rect);
    return true;
  } catch {
    return false;
  }
}

/** 折叠：停到窗口左上角。 */
export function parkBrowserView() {
  return setBounds(PARKED_BOUNDS);
}

/**
 * 展开：把占位元素的矩形报上去。
 * 每边缩 1px，让 Vue 画的描边与圆角露出来，看起来像"嵌"在里面而不是盖住。
 */
export function syncBrowserBounds(el) {
  if (!el) return parkBrowserView();
  const rect = el.getBoundingClientRect();
  if (rect.width < 8 || rect.height < 8) return parkBrowserView();
  return setBounds({
    x: Math.round(rect.left) + 1,
    y: Math.round(rect.top) + 1,
    width: Math.round(rect.width) - 2,
    height: Math.round(rect.height) - 2,
  });
}
