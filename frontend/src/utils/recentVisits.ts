/**
 * 最近访问（B2-15，2026-12-04）。
 *
 * ## 为什么只存 id + 标题
 *
 * 计划表明确要求：「存 id + 标题，不存整个对象（会随版本失效）」。
 * 存整个对象的问题很具体：`GlobalSearchHit` 加删字段、`Review` 改状态枚举、
 * 某天 `subtitle` 换成 `summary` —— 老 localStorage 里的对象就缺字段，
 * 渲染时 `undefined` 冒出来，而这类错**只在升级过的浏览器里出现**，
 * 新用户永远复现不了。
 *
 * 只存三样：`kind` / `id` / `title`（加 `route` 用来跳转）。
 * 其中 `route` 是字符串、`kind` 是枚举值，都稳定。
 *
 * ## 为什么上限 8
 *
 * 面板空输入时把它当「最近去过哪」。超过 8 条就要滚动，而滚动意味着
 * 用户要找 —— 那就失去了「最近」的意义。8 条在 640px 高的面板里正好不滚。
 *
 * ## 为什么内容要记、页面也要记
 *
 * 用户说「我最近看过那篇讲孔隙率的综述」——他记得的是**内容**。
 * 也有「我最近总在文献库和实验页之间跳」——记得的是**页面**。
 * 两者混在一条列表里按时间排，才符合「最近做了什么」的真实记忆方式。
 *
 * 混排的代价是可能出现「同一页 3 次」：页面访问用 `path` 做去重键，
 * 只保留最近一次，所以不会重复。
 */

const KEY = "scia_recent_visits";

/** 上限。理由见模块 docstring。 */
export const MAX_RECENT = 8;

export interface RecentVisit {
  /** `page` 是整页；其余是内容类型（review / paper / document …） */
  kind: "page" | string;
  /** 去重键：页面用 path，内容用记录 id */
  id: string;
  title: string;
  /** 点击后跳转的路由（字符串，组件外也能存） */
  route: string;
  /** 毫秒时间戳。用来排序与显示「3 分钟前」 */
  at: number;
}

function read(): RecentVisit[] {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) {
      return [];
    }
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) {
      return [];
    }
    // 逐项校验：localStorage 是外部输入，坏一条不能拖垮整个列表
    return parsed.filter((item): item is RecentVisit => {
      if (typeof item !== "object" || item === null) {
        return false;
      }
      const row = item as Record<string, unknown>;
      return (
        typeof row.kind === "string" &&
        typeof row.id === "string" &&
        typeof row.title === "string" &&
        typeof row.route === "string" &&
        typeof row.at === "number"
      );
    });
  } catch {
    // 手改坏 / 旧格式 → 空列表。不要因为一段脏数据让面板打不开
    return [];
  }
}

function write(items: RecentVisit[]): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(items.slice(0, MAX_RECENT)));
  } catch {
    // 隐私模式 / 配额满：不持久化也能用，只是这一会话结束后丢失
  }
}

/** 读最近访问（已排序、已截断）。 */
export function listRecent(): RecentVisit[] {
  return read().sort((a, b) => b.at - a.at).slice(0, MAX_RECENT);
}

/**
 * 记一次访问。
 *
 * 去重规则：**同 kind 同 id 视为同一条**，新的顶掉旧的（更新标题与时间）。
 * 标题会变（综述改名、论文改标题），重记时用新标题覆盖 ——
 * 否则「最近」里显示的是旧名字，点进去发现名字不对。
 */
export function pushRecent(visit: Omit<RecentVisit, "at">): void {
  const items = read().filter(
    (item) => !(item.kind === visit.kind && item.id === visit.id),
  );
  items.unshift({ ...visit, at: Date.now() });
  write(items);
}

/** 清空（面板里给「清空最近访问」用）。 */
export function clearRecent(): void {
  try {
    localStorage.removeItem(KEY);
  } catch {
    // 同上，忽略
  }
}

/**
 * 「3 分钟前」这种人话。
 *
 * 为什么不显示绝对时间：用户记不住「19:42」，但能立刻理解「3 分钟前」。
 * 超过一天的退回日期 —— 「1 天前」「2 天前」比「2026-12-03」更难判断具体哪天。
 */
export function formatAgo(at: number, now = Date.now()): string {
  const seconds = Math.max(0, Math.floor((now - at) / 1000));
  if (seconds < 60) {
    return "刚刚";
  }
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) {
    return `${minutes} 分钟前`;
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 24) {
    return `${hours} 小时前`;
  }
  const days = Math.floor(hours / 24);
  if (days <= 30) {
    return `${days} 天前`;
  }
  const date = new Date(at);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(
    date.getDate(),
  ).padStart(2, "0")}`;
}

/**
 * 记一次「打开了某页」。由 layout 的路由守卫调用。
 *
 * 为什么放在这里而不是组件里：`<script setup>` 不允许 ES 模块导出
 * （构建直接报 `cannot contain ES module exports`），而这个函数要给
 * DefaultLayout 用。放到工具模块里两边都能 import。
 */
export function recordPageVisit(path: string, title: string): void {
  pushRecent({ kind: "page", id: path, title, route: path });
}
