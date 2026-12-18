/**
 * IPC 来源与外壳 origin 校验（纯函数，便于用 Node 直接做表驱动测试）。
 */

function isShellUrl(url, { devMode = false, devUrl = "", apiBase = "" } = {}) {
  if (!url || url === "about:blank") return true;
  let origin = "";
  try {
    origin = new URL(url).origin;
  } catch {
    return false;
  }
  if (!origin || origin === "null") return false;
  return [devMode ? devUrl : "", apiBase]
    .filter(Boolean)
    .some((base) => {
      try {
        return new URL(base).origin === origin;
      } catch {
        return false;
      }
    });
}

function isShellFrame(event, win, options = {}) {
  if (!event || !win || event.sender !== win.webContents) return false;
  const frame = event.senderFrame;
  const url = (frame && frame.url) || "";
  if (!url || url === "about:blank") return true;
  return isShellUrl(url, options);
}

module.exports = { isShellUrl, isShellFrame };
