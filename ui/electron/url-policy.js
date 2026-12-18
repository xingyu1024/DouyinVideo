/**
 * URL 协议白名单（纯函数，不依赖 Electron，可在 CI 的纯 Node 环境直接测试）。
 */

const ALLOWED_SCHEMES = new Set([
  "http:", "https:", "about:", "file:", "chrome:", "devtools:",
]);

function isAllowedUrl(url) {
  try {
    return ALLOWED_SCHEMES.has(new URL(url).protocol);
  } catch {
    return false;
  }
}

module.exports = { ALLOWED_SCHEMES, isAllowedUrl };
