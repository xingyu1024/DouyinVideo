/**
 * 链接识别（`core/url_parser.py` 的界面侧对应实现）。
 *
 * 为什么要在前端再实现一遍：拍下粘贴的瞬间就要给出反馈，等内核返回
 * 会有明显延迟。这里的判断是纯字符匹配、零网络开销；短链的展开再异步
 * 交给 `POST /api/resolve` 补一次，结果不一致时以后端为准。
 */

export const KIND_LABEL = {
  short: "短链（需跳转识别）",
  home: "整页主页",
  like: "喜欢列表",
  collection: "作品合集",
  favorite: "我的收藏",
  video: "单条作品",
  unknown: "未识别",
};

/** 链接类型 → 内核任务模式。 */
export const KIND_MODE = {
  home: "home",
  like: "like",
  collection: "collection",
  favorite: "favorite",
  video: "single",
};

/** 主按钮文案跟着识别结果变，不额外增加控件。 */
export const KIND_ACTION = {
  home: "下载整页",
  like: "下载喜欢",
  collection: "下载合集",
  favorite: "下载收藏",
  video: "开始下载",
  short: "开始下载",
};

const URL_BODY = "A-Za-z0-9\\-._~:/?#\\[\\]@!$&'()*+,;=%";
const SCHEME_RE = new RegExp(`https?://[${URL_BODY}]+`, "g");
const BARE_RE = new RegExp(
  `(?:^|[^A-Za-z0-9.\\-])((?:www\\.)?(?:v\\.)?douyin\\.com/[${URL_BODY}]*)`,
  "g"
);
// Markdown 链接 `[标题](https://...)`：只取括号里的目标地址，整段从普通正文里
// 遮掉。否则 `]`、`(`、`)` 都在 URL 合法字符集里，会把 `](https://...` 吞进来。
const MD_LINK_RE = /\[[^\]]*\]\((https?:\/\/[^)\s]+)\)/g;
const TAIL_PUNCT = ".,;:!?'\"、。，；：！？）)】]}";

export function cleanUrl(raw) {
  let url = String(raw || "").trim();
  while (url && TAIL_PUNCT.includes(url[url.length - 1])) url = url.slice(0, -1);
  if (url && !/^https?:\/\//i.test(url)) url = `https://${url.replace(/^\/+/, "")}`;
  return url;
}

/** 把若干 [start, end) 区间替换成等长空格：遮罩后索引与原文一一对应。 */
function maskSpans(source, spans) {
  if (!spans.length) return source;
  const chars = source.split("");
  for (const [start, end] of spans) {
    for (let i = start; i < end; i += 1) chars[i] = " ";
  }
  return chars.join("");
}

export function extractUrls(text) {
  const source = String(text || "");
  if (!source) return [];

  // 三种形式各扫一遍，但按命中位置统一排序后再去重 —— 先收 scheme 会把后面的
  // 纯链接排到前面的 Markdown 链接之前，与内核 extract_urls 的顺序对不上。
  const mdMatches = [...source.matchAll(MD_LINK_RE)];
  const masked = maskSpans(
    source,
    mdMatches.map((m) => [m.index, m.index + m[0].length])
  );

  const hits = [];
  for (const match of masked.matchAll(SCHEME_RE)) {
    hits.push({ at: match.index, raw: match[0] });
  }
  for (const match of mdMatches) {
    // 标题里不允许出现 `]`，所以 `](` 只会出现在标题与目标地址的交界处
    hits.push({ at: match.index + match[0].indexOf("](") + 2, raw: match[1] });
  }
  const schemeSpans = [...masked.matchAll(SCHEME_RE)]
    .map((m) => [m.index, m.index + m[0].length]);
  const stripped = maskSpans(masked, schemeSpans);
  for (const match of stripped.matchAll(BARE_RE)) {
    if (!match[1]) continue;
    // BARE_RE 的 group 0 多带一个边界字符，位置要按长度差回推
    hits.push({ at: match.index + (match[0].length - match[1].length), raw: match[1] });
  }
  hits.sort((a, b) => a.at - b.at);

  const result = [];
  const seen = new Set();
  for (const hit of hits) {
    const url = cleanUrl(hit.raw);
    if (!url || seen.has(url)) continue;
    seen.add(url);
    result.push(url);
  }
  return result;
}

function hostIs(host, domain) {
  const value = String(host || "").toLowerCase().replace(/\.$/, "");
  return value === domain || value.endsWith(`.${domain}`);
}

export function classify(raw) {
  const url = String(raw || "");
  if (!url) return "unknown";
  let parsed;
  try {
    parsed = new URL(/:\/\//.test(url) ? url : `https://${url}`);
  } catch {
    return "unknown";
  }
  const host = (parsed.hostname || "").toLowerCase();
  const path = parsed.pathname || "/";
  const tab = (parsed.searchParams.get("showTab") || "").toLowerCase();

  if (hostIs(host, "v.douyin.com")) return "short";

  // 老分享域：短链展开后就是这种形式，用户也可能直接粘它。
  // 路径是 /share/user/… 而不是 /user/… ，漏掉就认不出主页。
  if (hostIs(host, "iesdouyin.com")) {
    if (path.startsWith("/share/user/") || path.startsWith("/user/")) {
      if (tab === "like") return "like";
      if (tab.includes("favorite")) return "favorite";
      return "home";
    }
    if (path.startsWith("/share/video/")
      || path.startsWith("/share/slide/")
      || path.startsWith("/share/note/")) return "video";
    if (path.startsWith("/share/mix/") || path.startsWith("/share/collection/")) {
      return "collection";
    }
    if (parsed.searchParams.get("sec_uid")) return "home";
    return "unknown";
  }

  if (!hostIs(host, "douyin.com")) return "unknown";

  if (path.startsWith("/user/self")) return "favorite";
  if (path.startsWith("/user/")) {
    if (tab === "like") return "like";
    if (tab.includes("favorite")) return "favorite";
    return "home";
  }
  if (path.startsWith("/collection/") || path.startsWith("/mix/")) return "collection";
  if (path.startsWith("/video/") || path.startsWith("/note/") || path.startsWith("/slide/")) {
    return "video";
  }
  return "unknown";
}

/**
 * 识别一段粘贴内容。
 * 返回 { ok, url, kind, label, mode, action, editable }。
 * editable=false 表示这类任务不需要链接（收藏），按钮直接可点。
 */
export function recognize(text) {
  const source = String(text || "").trim();
  if (!source) {
    return { ok: false, url: "", kind: "", label: "", mode: "", action: "开始下载", empty: true };
  }
  const urls = extractUrls(source);
  const url = urls[0] || cleanUrl(source);
  const kind = classify(url);
  return {
    ok: kind !== "unknown",
    url,
    kind,
    label: KIND_LABEL[kind] || KIND_LABEL.unknown,
    mode: KIND_MODE[kind] || "",
    action: KIND_ACTION[kind] || "开始下载",
    raw: source,
  };
}
