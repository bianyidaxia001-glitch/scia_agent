/**
 * 全局导航配置（上手成本改造 L1-1，2026-12-11）。
 *
 * ## 这一版做了什么
 *
 * 侧栏从 15 项主路径 + 4 项折叠扩展，收敛为 **6 项**：
 * 工作台 / 材料 / 构思 / 验证 / 写作 / 消息。
 *
 * ## 为什么按「对象」而不按「阶段」分组
 *
 * 上一版是 4 个科研阶段（收集 / 构思 / 验证 / 成稿）+ 扩展工具。
 * 那个分法回答了「我在研究流程的第几步」，但没回答「我在处理什么东西」——
 * 而用户真正记得住的是**对象**：「那篇讲监管距离的文献」「增材制造那个题」。
 * 阶段是抽象的，对象是具体的。所以把「收集」改叫「材料」（我手上有什么），
 * 把「成稿」改叫「写作」（我在产出什么）。
 *
 * ## 四个工作台各自的归属（决定高亮，也决定「全部页面」怎么分组）
 *
 * | 工作台 | 吸收的旧页面 |
 * |---|---|
 * | 材料 | 文献库 / 检索 / 精读 / 笔记 / 知识库 / 问答 / 配图理解 / 领域知识 / 简报 / 图谱 |
 * | 构思 | 选题 / 方案 / 多智能体 |
 * | 验证 | 实验 / 科研绘图 / 示意图 |
 * | 写作 | 综述 / 论文 / 投稿 / 成果 |
 *
 * ## ✅ L2 已完成（2026-12-12）：四个工作台是真实页面，不再是重定向
 *
 * `/material` `/ideate` `/verify` `/write` 各自挂 `XxxWorkbench.vue`（壳 + 视图）。
 * 上面那张「吸收哪些页面」的表**仍然有用**，用途变了：
 *
 * ① **侧栏高亮**：进了 `/library` 这种旧路径，要靠 `workbenchOf()` 反查出
 *    它属于「材料」，否则侧栏一个都不亮。旧路径**全部保留、不重定向**
 *    （书签 / 文档链接 / 演示脚本），所以这条映射不能删。
 * ② **「全部页面」分组**：决定哪些旧页面还该出现在弹层里。
 *    已经有工作台视图的那 13 个不再列出，只列工具 6 + 后台 4。
 *
 * ## ⚠️ 别做的一件事
 *
 * **不要把旧路径 301 到工作台视图。** 用户 2026-12-12 拍板保留，
 * 理由与完整论证见 `router/index.ts` 里那段注释（书签优先）。
 *
 * 上面那张表里「材料吸收 10 页」是**逻辑归类**，不是「10 个视图」——
 * 实际只做了 4 个视图（列表/阅读/提问/笔记）。检索是列表的入口动作、
 * 知识库并进列表、简报与配图理解是列表里的动作。
 */

/** 工作台的键。`home` / `message` 不吸收页面，只有自己一项。 */
export type NavKey = "home" | "material" | "ideate" | "verify" | "write" | "message";

export interface NavItem {
  key: NavKey;
  /** 侧栏渲染用的地址。工作台是 `/`，其余是 `/material` 这样的语义地址 */
  path: string;
  label: string;
  /** 图标路径（`viewBox="0 0 24 24"` 的 stroke 图标） */
  icon: string;
  /**
   * 这批旧页面归这个工作台管。
   *
   * 用途有二：① 判断侧栏该亮哪一项；② 「全部页面」弹层按它分组。
   * 空数组表示不吸收任何页面（工作台 / 消息）。
   */
  absorbs: string[];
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
    ],
  },
  {
    key: "ideate",
    path: "/ideate",
    label: "构思",
    icon: "M12 3a6 6 0 00-3.5 10.9V17h7v-3.1A6 6 0 0012 3zM9.5 20h5",
    absorbs: ["/topics", "/ideas", "/agents"],
  },
  {
    key: "verify",
    path: "/verify",
    label: "验证",
    icon: "M4 19V5m0 14h16M8 15l3-4 3 2 4-6",
    /* 不含 `/schematic`：它是重定向到 `/figures?tab=schematic` 的兼容路由，
       没有自己的页面。把它列为「吸收的页面」会让「全部页面」弹层多出一个
       点开还是图表页的条目 —— 而它的存在只是为了老书签不失效。 */
    absorbs: ["/experiments", "/figures"],
  },
  {
    key: "write",
    path: "/write",
    label: "写作",
    icon: "M5 4h9l5 5v11H5zM14 4v5h5M8 13h8M8 17h5",
    absorbs: ["/reviews", "/papers", "/submissions", "/achievements"],
  },
  {
    key: "message",
    path: "/feedback",
    label: "消息",
    icon: "M4 5h16v11H9l-5 4z",
    absorbs: [],
  },
];

/**
 * 当前路径属于哪个工作台。
 *
 * ## 为什么不能只做相等比较
 *
 * 过渡态下 `/material` 会重定向到 `/library`，此时 `route.path` 是 `/library`。
 * 直接比 `route.path === item.path` 会导致侧栏**一项都不亮**。
 * 所以要反过来查：这条路径被哪个工作台吸收了。
 *
 * 命中不了的（`/llm-compare`、`/admin/*` 这类不走工作台的页面）返回 `null`，
 * 侧栏保持无高亮 —— 这是对的，它们本来就不在那 6 项里。
 */
export function workbenchOf(path: string): NavKey | null {
  // 先看是不是某个工作台自己的地址
  const exact = NAV_ITEMS.find((item) => item.path === path);
  if (exact !== undefined) return exact.key;

  // 再看它被谁吸收
  const owner = NAV_ITEMS.find((item) => item.absorbs.includes(path));
  return owner?.key ?? null;
}

/**
 * 工作台页签里到不了的页面（L2 后，2026-12-11）。
 *
 * ## 为什么需要这一份
 *
 * L2 把 13 个旧页面收进了四个工作台的页签（材料 4 / 构思 3 / 验证 2 / 写作 4）。
 * 那 13 个再列进「全部页面」就是**重复入口** —— 用户已经能从页签点到，
 * 弹层里再出现一次只会让人觉得"这两处是不是不一样的页面"。
 *
 * 剩下的这 7 个**没有**对应视图：它们是工具（检索、问答之外的知识库、
 * 领域知识、简报、图谱、配图理解、大模型对比），日常从工作台里的入口按钮
 * 或用户菜单进入。但地址仍然有效，所以弹层要兜住 —— 用户记住的是
 * "有个叫简报的页面"，他得能找到。
 *
 * ## 为什么不干脆删掉这些页面
 *
 * 它们每一个都真实有用（简报能生成、领域知识能建图、图谱能看关系）。
 * "没有独立视图"指的是**不在四点主流程上**，不是"没价值"。
 * 删掉等于把功能砍了，而 L2 的边界是"合并入口"，不是"删功能"。
 */
export const TOOL_PAGES: string[] = [
  "/search",
  "/knowledge",
  "/domain",
  "/briefs",
  "/graph",
  "/vision",
];

/** 取某个工作台吸收的页面（用于「全部页面」分组）。 */
export function pagesOf(key: NavKey): string[] {
  return NAV_ITEMS.find((item) => item.key === key)?.absorbs ?? [];
}
