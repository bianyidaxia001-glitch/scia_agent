/** 路由与访问控制。

守卫规则（与后端 RBAC 对齐，前端仅做体验优化，真正的权限由后端强制）：
- 公开页：登录、注册申请；
- 需登录：其余页面，未登录跳登录页并记录来源地址；
- 需角色：管理员页要求 role=admin，否则进入无权访问页。
*/

import { createRouter, createWebHistory } from "vue-router";

import { getToken } from "@/api/http";
import { useAuthStore } from "@/stores/auth";
import { rememberVisit } from "@/utils/lastVisit";

declare module "vue-router" {
  interface RouteMeta {
    public?: boolean;
    title?: string;
    roles?: string[];
  }
}

const router = createRouter({
  // 与 vite 的 base 对齐：本地为 "/"，反代到子路径（如 /scia/）时路由前缀跟着变，
  // 否则刷新 /scia/library 会被当成站点根下的 /library。
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    {
      path: "/login",
      name: "login",
      component: () => import("@/views/LoginView.vue"),
      meta: { public: true, title: "登录" },
    },
    {
      path: "/register",
      name: "register",
      component: () => import("@/views/RegisterView.vue"),
      meta: { public: true, title: "注册申请" },
    },
    {
      path: "/",
      component: () => import("@/layouts/DefaultLayout.vue"),
      children: [
        {
          path: "",
          name: "home",
          component: () => import("@/views/HomeView.vue"),
          // 注意：meta.title 是顶栏面包屑显示的文案，
          // **必须与 DefaultLayout 的 MENU_LABELS 保持一致** ——
          // 两处写不一样会出现「侧栏叫绘图与图谱、顶栏叫科研绘图与图谱」。
          // 2026-11-16 统一文案时一并改过这 4 处。
          meta: { title: "工作台" },
        },
        /* ---- 四个工作台（上手成本改造 L2，2026-12-11）----
         *
         * ## L1 时这里还是 redirect，现在换成真工作台
         *
         * L1 之所以先做 redirect：侧栏的 6 项需要一个语义正确的 index，
         * 而工作台页面当 时还没建。redirect 让那一批可以独立上线 ——
         * 侧栏立刻变 6 项、功能一个不少、零业务代码改动。
         *
         * ## 材料工作台已落地，其余三个仍是 redirect
         *
         * `/material` → `MaterialWorkbench.vue`（壳 + 四视图，复用现有页面组件）。
         * 构思 / 验证 / 写作先用 redirect 顶着，等各自的工作台建好再换 ——
         * 半成品白屏比"进到旧页面"更糟。
         *
         * ## ⚠️ 旧路径**必须全部保留**，且 meta 不能丢
         *
         * 工作台是新的入口，但 `/library` `/reader` `/qa` `/notes` 这些地址
         * 仍要能直达（书签、文档里的链接、演示脚本都指向它们）。
         *
         * 更要紧的是 `meta.roles`：守卫靠它判权限。旧路由的 meta 一个都不能改 ——
         * 改错的表现是"某个角色突然能进别人的页面"，而那种错**不会报错**，
         * 只会静默放行。所以工作台的加入方式是**新增一条**，不是替换旧的一条。
         *
         * ## 不做 301 到工作台视图（已定，2026-12-11）
         *
         * 旧路径进到的是**页面自己**（带它自己的 h1，如「文献库」），
         * 工作台里进到的是**同一页嵌在外壳里**（h1 是「材料」）。
         * 也就是说同一个页面有两种长相 —— 这是**刻意保留的，不是 bug**。
         *
         * 为什么保留：
         * ① 书签、文档里的链接、演示脚本都指向这些地址，301 会让它们"跳走"；
         * ② 旧路径是"直接看这个页面"，工作台是"从流程进这一块" ——
         *    两种入口的语境本来就不同，页头不同反而是对的；
         * ③ 这个项目的演示全在本地，链接失效的代价比"页头不一致"高得多。
         *
         * **所以不要把 redirect 加回来。** 如果将来真要做，前提是先确认
         * 没有任何外部引用指向这 13 个地址 —— 而那需要一份链接清单，
         * 现在没有。
         */
        {
          path: "material",
          name: "material",
          component: () => import("@/views/MaterialWorkbench.vue"),
          meta: { title: "材料" },
        },
        {
          path: "ideate",
          name: "ideate",
          component: () => import("@/views/IdeateWorkbench.vue"),
          meta: { title: "构思" },
        },
        {
          path: "verify",
          name: "verify",
          component: () => import("@/views/VerifyWorkbench.vue"),
          meta: { title: "验证" },
        },
        {
          path: "write",
          name: "write",
          component: () => import("@/views/WriteWorkbench.vue"),
          meta: { title: "写作" },
        },

        // ---- 11 项业务菜单（顺序与 DefaultLayout.vue 的 MENU_ORDER 一致）----
        {
          path: "topics",
          name: "topics",
          component: () => import("@/views/TopicView.vue"),
          meta: { title: "科研选题" },
        },
        {
          path: "search",
          name: "search",
          component: () => import("@/views/SearchView.vue"),
          meta: { title: "文献检索" },
        },
        {
          path: "library",
          name: "library",
          component: () => import("@/views/LibraryView.vue"),
          meta: { title: "文献库" },
        },
        {
          // 2026-11-20 新增：检索 + 命中依据 + 图谱关联 放在一页，
          // 之前这三件事散在 /qa /reviews /domain，看不出是同一个底座。
          path: "knowledge",
          name: "knowledge",
          component: () => import("@/views/KnowledgeView.vue"),
          meta: { title: "知识库" },
        },
        {
          path: "reader",
          name: "reader",
          component: () => import("@/views/ReaderView.vue"),
          meta: { title: "文献精读" },
        },
        {
          // F1：笔记原来只能在「我的痕迹」抽屉里看（那是某篇文献的上下文）。
          // 过两个月回来找时手上只有一条链接，需要一页能独立打开的。
          path: "notes",
          name: "notes",
          component: () => import("@/views/NotesView.vue"),
          meta: { title: "文献笔记" },
        },
        {
          path: "notes/:id",
          name: "note-detail",
          component: () => import("@/views/NoteDetailView.vue"),
          // 不进侧栏（`/notes` 才是入口）。菜单结构测试比对的是
          // MENU_STAGES / EXTRA_MENU_ORDER 三个数组，子路由不参与。
          meta: { title: "笔记详情" },
        },
        {
          path: "ideas",
          name: "ideas",
          component: () => import("@/views/IdeaView.vue"),
          meta: { title: "研究方案" },
        },
        {
          // 图谱紧跟在研究方案之后：方案出创新点、图谱给「材料—工艺—参数—缺陷—性能」的
          // 关系支撑，两者是同一段思考的上下游。
          // 早先图谱只挂在 /domain（老页面、菜单已隐藏），导致侧栏里点不到。
          path: "graph",
          name: "graph",
          component: () => import("@/views/GraphView.vue"),
          meta: { title: "知识图谱" },
        },
        {
          // 趋势雷达（P7，2026-12-16）：近 5 年 × 6 个方向文献数 + 标题热词迁移。
          // 挂在材料工具里（同知识图谱）——它回答「我这批文献在往哪走」。
          path: "trends",
          name: "trends",
          component: () => import("@/views/TrendsView.vue"),
          meta: { title: "趋势雷达" },
        },
        {
          path: "experiments",
          name: "experiments",
          component: () => import("@/views/ExperimentView.vue"),
          meta: { title: "实验对比" },
        },
        {
          // AC-04 手动改科研绘图：实验出完数据后在这儿调图，再回传到实验记录。
          // 2026-11-17 与「科研示意图」合并为一页两个页签（FiguresHub）——
          // 需求方原话「把科研绘图整理在一块」，之前两个菜单项，演示时找不到建筑/工程图。
          path: "figures",
          name: "figures",
          component: () => import("@/views/FiguresHub.vue"),
          meta: { title: "科研绘图" },
        },
        {
          path: "qa",
          name: "qa",
          component: () => import("@/views/QaView.vue"),
          meta: { title: "知识库问答" },
        },
        {
          // 老链接兼容：/schematic 直接落到合并后的示意图页签，不让书签/演示脚本失效
          path: "schematic",
          redirect: { path: "/figures", query: { tab: "schematic" } },
        },
        {
          path: "vision",
          name: "vision",
          component: () => import("@/views/VisionView.vue"),
          meta: { title: "配图理解" },
        },
        {
          // 大模型对比（2026-12-17 改为仅管理员）：开发用 —— 对比各模型性能、决定系统内置哪个模型。
          // 学生 / 导师看不到入口；直接开地址会被守卫拦到 /forbidden（与 /admin/* 同一套 meta.roles）。
          path: "llm-compare",
          name: "llm-compare",
          component: () => import("@/views/LlmCompareView.vue"),
          meta: { title: "大模型对比", roles: ["admin"] },
        },
        {
          // 研究助理（P8，2026-12-16）：一句话 → 路由到已有 Agent → 它做了什么 + 产出链接。
          // 顶栏「助理」按钮与 Ctrl+K 页面组都能到；无独立导航项（不挤侧栏）。
          path: "assistant",
          name: "assistant",
          component: () => import("@/views/AssistantView.vue"),
          meta: { title: "研究助理" },
        },
        {
          path: "agents",
          name: "agents",
          component: () => import("@/views/AgentsView.vue"),
          meta: { title: "多智能体" },
        },
        {
          path: "papers",
          name: "papers",
          component: () => import("@/views/PaperView.vue"),
          meta: { title: "论文撰写" },
        },
        {
          path: "submissions",
          name: "submissions",
          component: () => import("@/views/SubmissionView.vue"),
          meta: { title: "投稿监测" },
        },
        {
          path: "achievements",
          name: "achievements",
          component: () => import("@/views/AchievementView.vue"),
          meta: { title: "成果展示" },
        },
        // ---- G08 样板页已删除（2026-11-17）----
        // 它是给组员看的参照物，两个月没人从任何入口进过，实测正文只有 84 字符。
        // 后端 /demo-samples 端点仍在（删 model 要动迁移，风险大于收益），前端已无调用方。
        // ---- 老页面：不进菜单，但路由保留，直接敲 URL 仍可进入 ----
        // 简报的职能已并入选题目录，综述入口后续并入成果页（见 03 清单 0.2）
        {
          path: "briefs",
          name: "briefs",
          component: () => import("@/views/BriefView.vue"),
          meta: { title: "文献简报" },
        },
        {
          path: "reviews",
          name: "reviews",
          component: () => import("@/views/ReviewView.vue"),
          meta: { title: "RAG 检索与综述" },
        },
        {
          path: "feedback",
          name: "feedback",
          component: () => import("@/views/FeedbackView.vue"),
          meta: { title: "反馈与迭代" },
        },
        {
          path: "domain",
          name: "domain",
          component: () => import("@/views/DomainView.vue"),
          meta: { title: "领域知识" },
        },
        {
          path: "admin/users",
          name: "admin-users",
          component: () => import("@/views/admin/UserReviewView.vue"),
          meta: { title: "会员审核", roles: ["admin"] },
        },
        {
          // 导师也能进：mentor 看名下学生，admin 看全部会员（后端按角色返回范围）
          path: "admin/mentor",
          name: "admin-mentor",
          component: () => import("@/views/admin/MentorView.vue"),
          meta: { title: "导师工作台", roles: ["admin", "mentor"] },
        },
        {
          path: "admin/audit-logs",
          name: "admin-audit-logs",
          component: () => import("@/views/admin/AuditLogView.vue"),
          meta: { title: "审计日志", roles: ["admin"] },
        },
        {
          path: "forbidden",
          name: "forbidden",
          component: () => import("@/views/ForbiddenView.vue"),
          meta: { title: "无权访问" },
        },
      ],
    },
    { path: "/:pathMatch(.*)*", redirect: "/" },
  ],
});

router.beforeEach(async (to) => {
  const auth = useAuthStore();

  if (to.meta.public === true) {
    return true;
  }

  if (getToken() === null) {
    return { name: "login", query: { redirect: to.fullPath } };
  }

  if (auth.user === null) {
    try {
      await auth.fetchMe();
    } catch {
      auth.logout();
      return { name: "login", query: { redirect: to.fullPath } };
    }
  }

  const requiredRoles = to.meta.roles;
  if (requiredRoles !== undefined && auth.user !== null) {
    if (!requiredRoles.includes(auth.user.role)) {
      return { name: "forbidden" };
    }
  }

  return true;
});

router.afterEach((to) => {
  const title = to.meta.title;
  document.title = title === undefined ? "科研辅助 Agent 系统" : `${title} · 科研辅助 Agent 系统`;

  /* 「继续上次」的记录点（B6-2，2026-12-08）。
   *
   * ## 为什么放在全局而不是各页面自己记
   *
   * 26 个页面各写一遍，必然有页面漏 —— 而漏掉的表现是「从那个页面离开后，
   * 继续上次还停在上上个页面」，用户只会觉得这功能不准。
   * 路由钩子是**唯一**每个页面都必经的地方。
   *
   * ## `detail` 为什么留空
   *
   * 路由层只知道「到了哪个页面」，不知道「看到第几节」。
   * 需要更细粒度的页面（综述的章节、论文的草稿）调
   * `rememberVisit({ ..., detail })` 自己覆盖一次，
   * 时机在它拿到数据之后 —— 那时路由已经写了一条页面级的，
   * 随后被更精确的一条盖掉，符合预期。
   *
   * 首页 / 登录 / 后台管理由 `rememberVisit` 内部挡掉，这里不判。 */
  const label = typeof title === "string" ? title : "";
  if (label !== "") {
    rememberVisit({ path: to.path, label, detail: "" });
  }
});

export default router;
