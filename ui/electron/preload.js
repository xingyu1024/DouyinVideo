/**
 * 预加载脚本：渲染进程与主进程之间唯一的桥。
 *
 * 只暴露「桌面能力」，不暴露任何 node API——界面若被注入了恶意脚本，
 * 它能拿到的也只有这几个无害的方法。
 */

const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("desktopAPI", {
  /** API 地址与令牌。界面所有 HTTP 请求都基于它。 */
  info: () => ipcRenderer.invoke("app:info"),
  /** 界面偏好（主题 / 密度 / 动效）：存在数据根的 ui-prefs.json，跨重启保留。 */
  getUiPrefs: () => ipcRenderer.sendSync("ui-prefs:get") || {},
  setUiPrefs: (prefs) => ipcRenderer.send("ui-prefs:set", prefs),
  /**
   * 进程内存读数（主进程 / 界面 / GPU / 辅助进程的工作集与峰值）。
   * 只读、按需调用：设置页「数据与诊断」开着时 3 秒拉一次，关掉就停。
   */
  metrics: () => ipcRenderer.invoke("app:metrics"),
  /** 当前安装形态、版本与更新状态。 */
  updateInfo: () => ipcRenderer.invoke("app:update-info"),
  /** 手动检查更新；安装版查到新版后由界面弹框，用户点了才下载。 */
  checkUpdate: () => ipcRenderer.invoke("app:update-check"),
  /** 开始下载更新（仅安装版）。 */
  downloadUpdate: () => ipcRenderer.invoke("app:update-download"),
  /** 中止下载，状态退回"发现新版"。 */
  cancelUpdate: () => ipcRenderer.invoke("app:update-cancel"),
  /** 装已下好的更新：先收干净内核再退出安装。 */
  installUpdate: () => ipcRenderer.invoke("app:update-install"),
  /**
   * 订阅主进程推来的更新状态（检查中 / 发现新版 / 下载进度 / 就绪 / 失败）。
   * 返回退订函数 —— 组件卸载时必须调，否则热更新会叠出好几份监听。
   */
  onUpdateEvent: (handler) => {
    const listener = (_event, snapshot) => handler(snapshot);
    ipcRenderer.on("update:event", listener);
    return () => ipcRenderer.removeListener("update:event", listener);
  },
  /** 把内嵌浏览器视图摆到指定矩形（坐标相对窗口左上角，CSS 像素）。 */
  setBrowserBounds: (bounds) => ipcRenderer.invoke("browser:set-bounds", bounds),
  /** 显示 / 隐藏内嵌浏览器视图。 */
  setBrowserVisible: (visible) => ipcRenderer.invoke("browser:set-visible", visible),
  /** 清空内嵌浏览器的持久化登录态（设置页「清空 Cookie」用）。 */
  clearBrowserCookies: () => ipcRenderer.invoke("browser:clear-cookies"),
  /** 挑选目录（设置页的保存路径用）。 */
  pickDirectory: () => ipcRenderer.invoke("dialog:directory"),
  /** 同步窗口底色。无边框窗口在缩放/最大化时会露出底色，换主题后要跟着改，否则闪色。 */
  setBackgroundColor: (color) => ipcRenderer.invoke("window:background", color),
  /** 窗口按钮。窗口是无边框自绘的，最小化/最大化/关闭只能走这里。 */
  windowControl: {
    minimize: () => ipcRenderer.invoke("window:minimize"),
    toggleMaximize: () => ipcRenderer.invoke("window:toggle-maximize"),
    close: () => ipcRenderer.invoke("window:close"),
  },
});
