/**
 * 统一出口。视图只从 `../api` 引入，不关心状态被拆成了几个 store。
 */

export { conn, get, post, del, request } from "./stores/http";
export {
  messageApi,
  dialogApi,
  notificationApi,
  loadingBarApi,
  ui,
  overlayOpen,
  pushOverlay,
  popOverlay,
  bindProviders,
  notify,
  notifyInfo,
  notifyResult,
  confirmAction,
} from "./stores/ui";
export {
  data,
  AUTHOR_STATUS,
  AUTHOR_SORTS,
  RECORD_SORTS,
  RECENT_LIMIT,
  refreshAuthors,
  refreshRecords,
  refreshRecordFilters,
  refreshRecent,
  refreshRuns,
  refreshSettings,
  refreshNameRule,
  refreshLogs,
  refreshList,
  readLog,
  setSetting,
  setSettings,
  setNameRule,
  setNameRules,
  updateAuthor,
  removeAuthor,
  clearRecords,
  deleteRecord,
  deleteRun,
  clearRuns,
  clearCookies,
  openPath,
  backupDb,
} from "./stores/data";
export {
  task,
  browser,
  activeSlots,
  tasksRunning,
  batchRow,
  taskbarHidden,
  taskbarTall,
  progressOnly,
  needsLogin,
  loggedIn,
  startTask,
  cancelTask,
  answerAsk,
  clearLogs,
  resolveUrl,
  openBrowser,
  closeBrowser,
  attachBrowser,
  openInBrowser,
  refreshSystemInfo,
} from "./stores/task";
export {
  session,
  connect,
  initTheme,
  setTheme,
  refreshHealth,
  readStoredTheme,
  hasDesktop,
} from "./stores/session";
export { diagnose } from "./utils/errors";
export { checkUpdate, copyText, inDesktop, pickDirectory, updateInfo } from "./utils/desktop";
export * as fmt from "./utils/format";
export {
  recognize,
  classify,
  cleanUrl,
  extractUrls,
  KIND_LABEL,
  KIND_MODE,
  KIND_ACTION,
} from "./utils/recognize";
