/**
 * 动效偏好：把「系统的 prefers-reduced-motion」和「设置里的减动效」合成一个答案。
 *
 * 为什么单独一个模块，而不是并进 stores/session：熄火有两路子。CSS 那一路靠
 * `html[data-motion="reduced"]` 上的全局规则（styles/index.css）；JS 那一路——
 * 镀膜倾斜、撒星、数字滚动——必须在组件 setup 里问同一个问题。session 挂着
 * http / data / task 的依赖链，让一个装饰组件去 import 它，等于把整个状态层
 * 拖进组件树最叶子。这里只有一枚 ref，谁都能拿，且不会成环。
 */

import { computed, ref } from "vue";

const MOTION_KEY = "dy.ui.motion";

/** 系统开关是实时变的（用户在 Windows 设置里就能改），所以它也进响应式。 */
const query =
  typeof window !== "undefined" && typeof window.matchMedia === "function"
    ? window.matchMedia("(prefers-reduced-motion: reduce)")
    : null;
const systemReduced = ref(query ? query.matches : false);
if (query && query.addEventListener) {
  query.addEventListener("change", (event) => { systemReduced.value = event.matches; });
}

function readStored() {
  try {
    if (window.desktopAPI && typeof window.desktopAPI.getUiPrefs === "function") {
      const prefs = window.desktopAPI.getUiPrefs();
      if (prefs && (prefs.motion === "reduce" || prefs.motion === "full")) return prefs.motion;
    }
  } catch {
    /* 桥没就绪时退回 localStorage */
  }
  try {
    return localStorage.getItem(MOTION_KEY) === "reduce" ? "reduce" : "full";
  } catch {
    return "full";
  }
}

/** "full" 照常动，"reduce" 主动减。注意这与系统那条是「或」的关系：任一为真即减。 */
export const motionPref = ref(readStored());

export const reducedMotion = computed(
  () => motionPref.value === "reduce" || systemReduced.value
);

/** 把偏好落到根元素上，CSS 那一路的规则只认这个属性。 */
export function applyMotion() {
  document.documentElement.dataset.motion = reducedMotion.value ? "reduced" : "full";
  return reducedMotion.value;
}

export function setMotion(value) {
  motionPref.value = value === "reduce" ? "reduce" : "full";
  try {
    if (window.desktopAPI && typeof window.desktopAPI.setUiPrefs === "function") {
      window.desktopAPI.setUiPrefs({ motion: motionPref.value });
    }
  } catch {
    /* 写文件失败只影响「下次记住」，不影响本次 */
  }
  try {
    localStorage.setItem(MOTION_KEY, motionPref.value);
  } catch {
    /* 隐私模式写不进去，只影响「下次记住」，不影响本次 */
  }
  return applyMotion();
}

export function initMotion() {
  return applyMotion();
}
