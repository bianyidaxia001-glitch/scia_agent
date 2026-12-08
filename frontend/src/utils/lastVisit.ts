/**
 * 「继续上次」的本地记录（B6-2，2026-12-08）。
 *
 * ## 记什么
 *
 * 一条 `{ path, label, detail, at }`：
 *   · `path`   跳转目标；
 *   · `label`  给人看的页面名（「综述」「论文」）；
 *   · `detail` 更细的位置（「第 3 节」「孔隙缺陷在线监测方法」），可空；
 *   · `at`     访问时刻（ISO 字符串）。
 *
 * ## 为什么记本地而不走后端
 *
 * 「我看到第 3 节」是**界面状态**，不是数据。放后端要新增表和接口，
 * 而且天然是「每个浏览器各自一份」—— 换台电脑本来就不该接着上次那节的
 * 滚动位置。后端只需要提供「最近有哪些记录」（`rawRecords` 已有）。
 *
 * ## 为什么不记滚动位置
 *
 * 滚动位置看起来更精确，但恢复它需要页面内容先渲染完，而首页跳过去的
 * 那一刻内容还在加载 —— 恢复失败会停在顶部，用户以为记录坏了。
 * 记「第几节」这类**语义位置**，目标页自己能定位，且内容改版后依然有效。
 *
 * ## 隐私
 *
 * `detail` 里可能有论文标题。只存本地、不上报；退出登录时清掉
 * （见 `clearLastVisit`，登录页会调）。
 */

/** localStorage 的键。带 `scia_` 前缀与项目其它键一致。 */
const KEY = "scia_last_visit";

/**
 * 多久之前的记录还算「上次」。
 *
 * 7 天：与 `utils/progress.ts` 的 `ACTIVITY_IDLE_DAYS` 同一口径 ——
 * 超过一周没来，说「继续上次」已经没有意义（他自己也忘了看到哪），
 * 那时该给的是引导而不是续接。
 */
export const LAST_VISIT_MAX_AGE_DAYS = 7;

/** 一条访问记录。 */
export interface LastVisit {
  path: string;
  label: string;
  /** 更细的位置，如「第 3 节」。空串表示只到页面级 */
  detail: string;
  /** ISO 时间字符串 */
  at: string;
}

/**
 * 记录一次访问。
 *
 * ## 什么时候不该记
 *
 * - 首页自己（`/`）：记了会变成「继续上次：工作台」，
 *   而用户已经在工作台了 —— 点了没反应。
 * - 登录/注册：那不是工作内容。
 * - 后台管理页（`/admin/*`）：运维动作，不是「上次的工作」。
 *
 * 这三类由调用方传 `label` 时决定（不传就不记），但更省事的是
 * 在这里统一挡掉 —— 调用方只有一处（路由守卫），它不知道这些语义。
 */
export function rememberVisit(visit: Omit<LastVisit, "at">): void {
  const path = visit.path.trim();
  const label = visit.label.trim();
  if (path === "" || label === "") return;
  if (isIgnoredPath(path)) return;

  const payload: LastVisit = {
    path,
    label,
    detail: (visit.detail ?? "").trim(),
    at: new Date().toISOString(),
  };

  try {
    window.localStorage.setItem(KEY, JSON.stringify(payload));
  } catch {
    // 隐私模式 / 配额满：记不上就算了，「继续上次」是锦上添花，
    // 不能因为它写失败影响正常导航
  }
}

/** 这些路径不记（见 `rememberVisit` 的说明）。 */
function isIgnoredPath(path: string): boolean {
  if (path === "/") return true;
  if (path.startsWith("/login") || path.startsWith("/register")) return true;
  if (path.startsWith("/admin")) return true;
  return false;
}

/**
 * 读最近一次访问。
 *
 * ## 坏数据一律返回 null
 *
 * 这个值是「锦上添花」的入口，不能因为本地存了一条脏记录就
 * 让首页渲染报错。与 `customAgents.listCustomAgents` 同一策略。
 *
 * ## 为什么在这里判过期
 *
 * 让每个调用方自己算「几天前」迟早会有一处忘。集中在读取时判，
 * 过期的直接当没有 —— 调用方只需要判 `null`。
 */
export function readLastVisit(now: number = Date.now()): LastVisit | null {
  let raw: string | null = null;
  try {
    raw = window.localStorage.getItem(KEY);
  } catch {
    return null;
  }
  if (raw === null || raw === "") return null;

  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof parsed !== "object" || parsed === null) return null;

  const candidate = parsed as Record<string, unknown>;
  const path = typeof candidate.path === "string" ? candidate.path : "";
  const label = typeof candidate.label === "string" ? candidate.label : "";
  const detail = typeof candidate.detail === "string" ? candidate.detail : "";
  const at = typeof candidate.at === "string" ? candidate.at : "";
  if (path === "" || label === "" || at === "") return null;

  const timestamp = Date.parse(at);
  if (Number.isNaN(timestamp)) return null;

  const ageMs = now - timestamp;
  // 未来的时间（改了系统时钟）也当作过期：那种记录不可信
  if (ageMs < 0 || ageMs > LAST_VISIT_MAX_AGE_DAYS * 24 * 60 * 60 * 1000) return null;

  return { path, label, detail, at };
}

/** 退出登录 / 换账号时清掉，避免把上一个人的位置显示给下一个人。 */
export function clearLastVisit(): void {
  try {
    window.localStorage.removeItem(KEY);
  } catch {
    /* 同上：清不掉不影响主流程 */
  }
}

/**
 * 一句话展示「继续上次：综述 · 第 3 节」。
 *
 * `detail` 为空时只显示页面名 —— 不要写成「综述 · 」带一个悬空的点。
 */
export function describeVisit(visit: LastVisit): string {
  const detail = visit.detail.trim();
  return detail === "" ? visit.label : `${visit.label} · ${detail}`;
}
