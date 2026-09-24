/**
 * 把内核抛出的原始错误翻译成「人话 + 就近动作」。
 *
 * 依据标准化方案 §4.3：异常场景要有统一兜底 UI，不能只丢一行红字。
 * 每条规则给出「说明」和一个可以直接点的动作，让用户下一步有得走。
 */

const RULES = [
  {
    match: [/cookie/i, /未登录/, /登录失效/, /登录状态/, /401/],
    text: "登录状态已失效，需要重新扫码",
    action: "login",
    actionLabel: "去登录",
  },
  {
    match: [/验证码/, /人机验证/, /滑块/, /captcha/i],
    text: "需要完成一次人机验证",
    action: "login",
    actionLabel: "打开浏览器",
  },
  {
    match: [/403/, /referer/i, /风控/],
    text: "请求被拒绝了（可能触发了风控）",
    action: "retry",
    actionLabel: "重试一次",
  },
  {
    match: [/404/, /链接失效/, /解析失败/, /没识别出/, /不存在的/],
    text: "这个链接没识别出作品",
    action: "reinput",
    actionLabel: "换一个链接",
  },
  {
    match: [/超时/, /timeout/i, /连接/, /网络/, /ECONN/, /socket/i],
    text: "网络不稳定，连接没能建立",
    action: "retry",
    actionLabel: "重试一次",
  },
  {
    match: [/PermissionError/, /拒绝访问/, /磁盘/, /只读/, /没有权限/],
    text: "保存目录不可写",
    action: "settings",
    actionLabel: "更换保存目录",
  },
  {
    match: [/文件名/, /非法字符/, /路径过长/, /模板/],
    text: "文件名模板或路径有问题",
    action: "naming",
    actionLabel: "改文件名模板",
  },
  {
    match: [/已有任务在运行/],
    text: "已经有一个任务在跑了",
    action: "none",
    actionLabel: "",
  },
];

/** → { text, action, actionLabel, raw }。action=none 表示不需要给按钮。 */
export function diagnose(message) {
  const raw = String(message || "").trim();
  for (const rule of RULES) {
    if (rule.match.some((pattern) => pattern.test(raw))) {
      return { text: rule.text, action: rule.action, actionLabel: rule.actionLabel, raw };
    }
  }
  return {
    text: raw || "任务失败",
    action: "logs",
    actionLabel: "查看日志",
    raw,
  };
}
