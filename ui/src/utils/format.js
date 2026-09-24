/** 格式化助手。仪表盘上的数字只有变成人话才有用。 */

/** 字节 → 人类可读。下载工具里出现频率最高，所以保留一位小数。 */
export function fmtBytes(bytes) {
  const value = Number(bytes) || 0;
  if (value < 1024) return `${value} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let size = value / 1024;
  let index = 0;
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024;
    index += 1;
  }
  return `${size < 10 ? size.toFixed(1) : Math.round(size)} ${units[index]}`;
}

/** 速度：字节/秒 → 人类可读。 */
export function fmtSpeed(bytesPerSecond) {
  const value = Number(bytesPerSecond) || 0;
  if (value < 1024) return `${Math.round(value)} B/s`;
  return `${fmtBytes(value)}/s`;
}

/** 秒 → 「1 分 20 秒」。 */
export function fmtDuration(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  if (total < 60) return `${total} 秒`;
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  if (minutes < 60) return rest ? `${minutes} 分 ${rest} 秒` : `${minutes} 分`;
  const hours = Math.floor(minutes / 60);
  return `${hours} 小时 ${minutes % 60} 分`;
}

/** 百分比（0~100），分母为 0 时返回 0。 */
export function fmtPercent(done, total) {
  const t = Number(total) || 0;
  if (t <= 0) return 0;
  return Math.min(100, Math.round(((Number(done) || 0) / t) * 100));
}

/** 大数字加千分位。 */
export function fmtNumber(value) {
  const num = Number(value) || 0;
  return num.toLocaleString("zh-CN");
}

/** 秒级时间戳 → YYYY-MM-DD HH:MM。 */
export function fmtTs(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} `
    + `${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/** 相对时间，用于"最近采集"。 */
export function fmtAgo(value) {
  if (!value) return "从未";
  const date = new Date(String(value).replace(" ", "T"));
  if (Number.isNaN(date.getTime())) return String(value);
  const diff = (Date.now() - date.getTime()) / 1000;
  if (diff < 60) return "刚刚";
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  if (diff < 86400 * 30) return `${Math.floor(diff / 86400)} 天前`;
  return fmtTs(date.getTime());
}

/** 把长链接截断成 `v.douyin.com/iQkmu…` 的样子，保留能认出来的部分。 */
export function shortenUrl(url, head = 22) {
  const text = String(url || "");
  if (text.length <= head + 1) return text;
  return `${text.slice(0, head)}…`;
}
