/**
 * 全局导航配置。
 *
 * ## 这一版的结构（2026-12-16，子项平铺；只有「工具」与「系统管理」还折叠）
 *
 * 侧栏 = 6 项主入口（工作台 / 材料 / 构思 / 验证 / 写作 / 消息）+ 分隔线 +
 * 底部两项（大模型对比 / 系统管理）。四个工作台**可展开**，展开后是它们的子项：
 *
 * | 工作台 | 子项 |
 * |---|---|
 * | 材料 | 4 个页签（列表/阅读/提问/笔记）+「工具」一组 6 个（检索/知识库/领域知识/文献简报/知识图谱/配图理解） |
 * | 构思 | 选题 / 方案 / 讨论 |
 * | 验证 | 实验 / 绘图 |
 * | 写作 | 综述 / 论文 / 投稿 / 成果 |
 *
 * `系统管理` 下 3 个（会员审核 / 导师工作台 / 审计日志）**按角色过滤**：
 * admin 全见，mentor 只见导师工作台，其余角色整组不出现。
 *
 * ## 为什么从「6 项 + 全部页面弹层」改回「可展开的侧栏」
 *
 * 上一版（2026-12-11 ~ 12-14）是 6 项 + 头像菜单里一个「全部页面」弹层，
 * 10 个页面（6 个工具 + 3 个管理 + 大模型对比）收在弹层里。
 * 收的理由是「侧栏 18 项太挤、用户记不住」。
 *
 * 但弹层的问题是**要多跳两步**：先注意到头像菜单里有一项、再点开、再在两组里找。
 * 而「能不能一眼找到入口」正是这个产品的主指标（目标②：0 次「找不到入口」）。
 * 于是 2026-12-14 改成：**侧栏可展开** —— 收起时还是 6 项（不挤），
 * 展开后子项就在手边（不用找）。弹层随之删除。
 *
 * ## 按「对象」而不按「阶段」分组（沿用 12-11 的判断）
 *
 * 用户记得住**对象**（「那篇讲监管距离的文献」），记不住「收集阶段第 4 项」。
 * 所以叫「材料」（我手上有什么）和「写作」（我在产出什么）。
 *
 * ## ⚠️ 别做的一件事
 *
 * **不要把旧路径 301 到工作台视图。** 用户 2026-12-12 拍板保留，
 * 理由与完整论证见 `router/index.ts` 里那段注释（书签优先）。
 * 子项的 `aliases` 就是为了让这些旧地址打开时**这一项照样高亮**。
 *
 * ## ✅ L2 已完成（2026-12-12）：四个工作台是真实页面，不再是重定向
 *
 * `/material` `/ideate` `/verify` `/write` 各自挂 `XxxWorkbench.vue`（壳 + 视图）。
 * `absorbs` 那张映射仍然有用：① 侧栏高亮（旧路径反查）；② 面包屑上游是哪个工作台。
 */

import type { UserRole } from "@/types/api";

/** 工作台的键。`home` / `message` 不吸收页面，只有自己一项。 */
export type NavKey = "home" | "material" | "ideate" | "verify" | "write" | "message";

/**
 * 侧栏里一个可点的子项。
 *
 * `to` 同时是 el-menu 的 `index` 与跳转目标：要么是纯路径（工具页 / 管理页），
 * 要么带 `?view=`（工作台的页签，如 `/material?view=list`）。
 */
export interface NavLeaf {
  to: string;
  label: string;
  /**
   * 历史路径别名：直接打开这些地址时，**这一项照样高亮**。
   *
   * 例：`/library` → 材料的「列表」。旧路径全部保留（书签 / 文档 / 演示脚本），
   * 没有别名的话点开老书签侧栏一片空白，用户以为「离开了系统」。
   */
  aliases?: string[];
}

export interface NavItem {
  key: NavKey;
  /** 工作台地址：`/material` 这样。也是「工作台根」的高亮兜底 */
  path: string;
  label: string;
  /** 图标路径（`viewBox="0 0 24 24"` 的 stroke 图标） */
  icon: string;
  /**
   * 这批旧页面归这个工作台管。
   *
   * 用途：① `workbenchOf()` 高亮反查；② 面包屑往上找「属于哪一块」。
   * 空数组表示不吸收任何页面（工作台 / 消息）。
   */
  absorbs: string[];
  /**
   * 工作台的页签子项。**顺序 = 页签顺序，第一个是默认视图**（无 `?view=` 时高亮它）。
   * `home` / `message` 没有子项（undefined）。
   */
  views?: NavLeaf[];
  /**
   * 挂在这个工作台下面的工具页 —— 没有独立页签、但地址仍然有效的那些。
   * 现在只有材料有（检索 / 知识库 / 领域知识 / 文献简报 / 知识图谱 / 配图理解）。
   */
  tools?: NavLeaf[];
}

/**
 * 六个导航项，顺序即渲染顺序。
 *
 * 顺序的依据：工作台在最上（它是入口，不是流程的一步），
 * 然后按研究对象的时间顺序 —— 先有材料，才有构思；有构思才验证；
 * 验证完才写。消息置底（它是沟通，随时可进，但不推动流程）。
 */
export const NAV_ITEMS: NavItem[] = [
  {
    key: "home",
    path: "/",
    label: "工作台",
    icon: "M4 10.5L12 4l8 6.5M6 9.5V20h12V9.5",
    absorbs: [],
  },
  {
    key: "material",
    path: "/material",
    label: "材料",
    icon: "M4 5h7l2 2h7v12H4zM4 9h16",
    absorbs: [
      "/library",
      "/search",
      "/reader",
      "/notes",
      "/knowledge",
      "/qa",
      "/vision",
      "/domain",
      "/briefs",
      "/graph",
      "/trends",
    ],
    /* 四个页签。label 用页签上的短名（列表/阅读/提问/笔记），
       与顶部页签一字不差 —— 两处名字不同会让人怀疑「是不是两个页面」。 */
    views: [
      { to: "/material?view=list", label: "列表", aliases: ["/library"] },
      { to: "/material?view=read", label: "阅读", aliases: ["/reader"] },
      { to: "/material?view=ask", label: "提问", aliases: ["/qa"] },
      { to: "/material?view=note", label: "笔记", aliases: ["/notes"] },
    ],
    /* 没有页签、但确实有用的 6 个页面（2026-12-14 从「全部页面」弹层搬回来）。
       它们逻辑上都是「处理材料」的工具，所以挂在材料下面。 */
    tools: [
      { to: "/search", label: "文献检索" },
      { to: "/knowledge", label: "知识库" },
      { to: "/domain", label: "领域知识" },
      { to: "/briefs", label: "文献简报" },
      { to: "/graph", label: "知识图谱" },
      /* 趋势雷达（P7，2026-12-16）：近 5 年 × 方向文献数 + 标题热词迁移 */
      { to: "/trends", label: "趋势雷达" },
      { to: "/vision", label: "配图理解" },
    ],
  },
  {
    key: "ideate",
    path: "/ideate",
    label: "构思",
    icon: "M12 3a6 6 0 00-3.5 10.9V17h7v-3.1A6 6 0 0012 3zM9.5 20h5",
    absorbs: ["/topics", "/ideas", "/agents"],
    views: [
      { to: "/ideate?view=topic", label: "选题", aliases: ["/topics"] },
      { to: "/ideate?view=plan", label: "方案", aliases: ["/ideas"] },
      { to: "/ideate?view=discuss", label: "讨论", aliases: ["/agents"] },
      /* 开题报告（P3，2026-12-16）：构思三道的交付物，排最后；无 alias */
      { to: "/ideate?view=proposal", label: "开题" },
    ],
  },
  {
    key: "verify",
    path: "/verify",
    label: "验证",
    icon: "M4 19V5m0 14h16M8 15l3-4 3 2 4-6",
    /* 不含 `/schematic`：它是重定向到 `/figures?tab=schematic` 的兼容路由，
       没有自己的页面。 */
    absorbs: ["/experiments", "/figures"],
    views: [
      { to: "/verify?view=experiment", label: "实验", aliases: ["/experiments"] },
      { to: "/verify?view=figure", label: "绘图", aliases: ["/figures"] },
    ],
  },
  {
    key: "write",
    path: "/write",
    label: "写作",
    icon: "M5 4h9l5 5v11H5zM14 4v5h5M8 13h8M8 17h5",
    absorbs: ["/reviews", "/papers", "/submissions", "/achievements"],
    views: [
      { to: "/write?view=review", label: "综述", aliases: ["/reviews"] },
      { to: "/write?view=paper", label: "论文", aliases: ["/papers"] },
      { to: "/write?view=submit", label: "投稿", aliases: ["/submissions"] },
      { to: "/write?view=output", label: "成果", aliases: ["/achievements"] },
      /* 文献矩阵（P1，2026-12-16）：无 alias —— 只有「写作→矩阵」一个入口，
         没有老路径要兼容。放在最后是因为前四个的先后顺序有测试钉着（综述第一）。 */
      { to: "/write?view=matrix", label: "矩阵" },
      /* 答辩模拟（P2，2026-12-16）：同上，无 alias */
      { to: "/write?view=defense", label: "答辩" },
    ],
  },
  {
    key: "message",
    path: "/feedback",
    label: "消息",
    icon: "M4 5h16v11H9l-5 4z",
    absorbs: [],
  },
];

/* ---------------- 底部两项（不属于四阶段主流程） ---------------- */

/** 底部一项里的叶子（管理页）。`roles` 缺省 = 所有角色可见。 */
export interface FooterLeaf {
  to: string;
  label: string;
  roles?: UserRole[];
}

/** 底部一项：要么是独立可点（`to`），要么是可展开分组（`children`）。 */
export interface FooterItem {
  key: string;
  label: string;
  icon: string;
  to?: string;
  /** 独立项的可见角色；缺省 = 所有角色可见（`大模型对比` 是给开发/管理员用的，见下） */
  roles?: UserRole[];
  children?: FooterLeaf[];
}

/**
 * 侧栏底部（分隔线以下）。
 *
 * 为什么放底部而不是混进上面 6 项：它们**不是科研流程的一步**。
 * **大模型对比是开发/管理员用的**（2026-12-17 改口径：拿它对比模型性能、决定内置哪个模型；
 * 学生看的「用哪个模型」在提问时已经由系统选好，不需要也不该由学生去挑）→ `roles: ["admin"]`；
 * 系统管理下的三个是管理动作。
 * 放上面会打乱「材料 → 构思 → 验证 → 写作」这条主线。
 *
 * 上一版它们写在头像下拉菜单里（「工具与后台」一段），
 * 2026-12-14 随「全部页面」一起搬进侧栏 —— 下拉里**不再重复列**这些入口，
 * 同一个页面只有一个入口，免得出现「两处都有、是不是不一样」的疑惑。
 */
export const FOOTER_NAV: FooterItem[] = [
  {
    key: "llm-compare",
    label: "大模型对比",
    icon: "M8 4H5v16h3M16 4h3v16h-3M11 9l3 3-3 3",
    to: "/llm-compare",
    /* 开发/管理员工具（2026-12-17）：对比各模型性能、决定系统内置哪个模型。
       学生 / 导师看不到这一项；直接开地址 → 路由 meta.roles 拦到 /forbidden。 */
    roles: ["admin"],
  },
  {
    key: "admin",
    label: "系统管理",
    icon: "M4 7h8M16 7h4M4 17h4M12 17h8M14 4v6M8 14v6",
    children: [
      { to: "/admin/users", label: "会员审核", roles: ["admin"] },
      { to: "/admin/mentor", label: "导师工作台", roles: ["admin", "mentor"] },
      { to: "/admin/audit-logs", label: "审计日志", roles: ["admin"] },
    ],
  },
];

/**
 * 当前路径属于哪个工作台。
 *
 * ## 为什么不能只做相等比较
 *
 * `/material` 进到的是工作台壳，但用户也可能直接打开 `/library` / `/topics` 这些
 * 旧地址（书签 / 文档 / 演示脚本）。直接比 `route.path === item.path`，那些页面
 * **一项都匹配不到**。所以要反过来查：这条路径被哪个工作台吸收了。
 *
 * 命中不了的（`/llm-compare`、`/admin/*`）返回 `null`。
 */
export function workbenchOf(path: string): NavKey | null {
  // 先看是不是某个工作台自己的地址
  const exact = NAV_ITEMS.find((item) => item.path === path);
  if (exact !== undefined) return exact.key;

  // 再看它被谁吸收
  const owner = NAV_ITEMS.find((item) => item.absorbs.includes(path));
  return owner?.key ?? null;
}

/** 取某个工作台吸收的页面（历史口径；`verify` / 测试用）。 */
export function pagesOf(key: NavKey): string[] {
  return NAV_ITEMS.find((item) => item.key === key)?.absorbs ?? [];
}

/**
 * 当前路由应该高亮**哪一条侧栏叶子**（`el-menu` 的 `active-index`）。
 *
 * ## 为什么要单独一个函数，而不能直接拿 `route.path`
 *
 * 侧栏的叶子有两类 `index`：
 *   · 纯路径：`/search`、`/admin/users`、`/`
 *   · 带 query 的页签：`/material?view=read`
 *
 * 而用户实际在的 `route.path` 可能是 `/reader`（旧地址，工作台的别名）——
 * 它不对应任何叶子。三种情况都要归到同一项上：
 *
 * | 当前地址 | 应高亮 |
 * |---|---|
 * | `/material`（无 view） | 材料的第一个页签 `/material?view=list` |
 * | `/material?view=read` | `/material?view=read` |
 * | `/reader`（旧地址） | `/material?view=read`（靠 `aliases`） |
 * | `/search` | `/search`（工具独立成项，不再回退到「材料」） |
 *
 * 匹配不到（`/login` 之类）就返回 `path` 本身 —— 没有任何叶子的 index 等于它，
 * 于是侧栏不亮任何一项（这是对的）。
 */
export function activeNavIndex(path: string, view?: string | null): string {
  for (const item of NAV_ITEMS) {
    if (item.path === path) {
      // 工作台根：有页签就落到页签上（无 view → 第一个 = 默认视图，与外壳一致）
      if (item.views !== undefined && item.views.length > 0) {
        const hit =
          view === undefined || view === null
            ? undefined
            : item.views.find((leaf) => leaf.to.endsWith(`view=${view}`));
        return (hit ?? item.views[0]).to;
      }
      return item.path;
    }

    for (const leaf of item.views ?? []) {
      if (leaf.aliases?.includes(path) === true) return leaf.to;
    }
  }

  // 工具页、底部项（大模型对比 / 管理页）自己的 index 就是路径
  return path;
}

/**
 * 「工具」折叠组的 sub-menu index：`material` → `material:tools`。
 *
 * 2026-12-16 侧栏平铺之后，材料组里的 7 个工具页仍是**一条可展开的「工具 ▸」**——
 * 它们低频、又没有自己的页签，全摊开会让侧栏更长（详见 `DefaultLayout.vue` 的注释）。
 */
export function toolsMenuIndex(key: string): string {
  return `${key}:tools`;
}

/**
 * 这条叶子所在的**可折叠子菜单**的 index（`el-menu` 的 sub-menu index）——
 * 用于「进页面时把包含当前页的那一组展开」（`DefaultLayout.vue` 里 watch 着 `menu.open()`）。
 * 不在任何可折叠组里 → null。
 *
 * ## 2026-12-16 平铺之后只剩两组可折叠
 *
 * | 组 | index | 说明 |
 * |---|---|---|
 * | 「工具」（材料组内） | `material:tools` | 7 个工具页 |
 * | 「系统管理」（底部） | `admin` | 按角色过滤的 3 个管理页 |
 *
 * 材料 / 构思 / 验证 / 写作 的 `views` 已**平铺**（直接列在组标题下），不再有
 * 「它属于哪一组、要不要展开」这回事 —— 只有落在上面两组里的叶子才需要展开。
 */
export function subMenuOf(index: string): string | null {
  for (const item of NAV_ITEMS) {
    if ((item.tools ?? []).some((leaf) => leaf.to === index)) return toolsMenuIndex(item.key);
  }
  for (const item of FOOTER_NAV) {
    if (item.children?.some((leaf) => leaf.to === index) === true) return item.key;
  }
  return null;
}

/**
 * 当前角色能看到哪些底部项（按 `roles` 过滤，空的项 / 组整组不出现）。
 *
 * 2026-12-17 起「大模型对比」只给管理员（开发用）：
 * | 角色 | 看到 |
 * |---|---|
 * | 学生 / 访客 | **什么都没有**（底部整块不渲染，分隔线也隐藏） |
 * | 导师 | 系统管理 → 导师工作台 |
 * | 管理员 | 大模型对比 + 系统管理 → 三项全有 |
 */
export function visibleFooter(role: UserRole | undefined): FooterItem[] {
  const who: UserRole = role ?? "guest";
  const out: FooterItem[] = [];
  for (const item of FOOTER_NAV) {
    if (item.children === undefined) {
      // 独立项按自己的 roles 过滤（`llm-compare` 只有 admin 看得到）
      if (item.roles === undefined || item.roles.includes(who)) out.push(item);
      continue;
    }
    const kids = item.children.filter(
      (leaf) => leaf.roles === undefined || leaf.roles.includes(who),
    );
    if (kids.length > 0) out.push({ ...item, children: kids });
  }
  return out;
}
