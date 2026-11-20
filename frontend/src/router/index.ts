/** 路由与访问控制。

守卫规则（与后端 RBAC 对齐，前端仅做体验优化，真正的权限由后端强制）：
- 公开页：登录、注册申请；
- 需登录：其余页面，未登录跳登录页并记录来源地址；
- 需角色：管理员页要求 role=admin，否则进入无权访问页。
*/

import { createRouter, createWebHistory } from "vue-router";

import { getToken } from "@/api/http";
import { useAuthStore } from "@/stores/auth";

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
          meta: { title: "联网文献检索" },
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
          meta: { title: "文献辅助处理" },
        },
        {
          path: "ideas",
          name: "ideas",
          component: () => import("@/views/IdeaView.vue"),
          meta: { title: "科研 IDR" },
        },
        {
          // 图谱紧跟在 IDR 之后：IDR 出创新点、图谱给「材料—工艺—参数—缺陷—性能」的
          // 关系支撑，两者是同一段思考的上下游。
          // 早先图谱只挂在 /domain（老页面、菜单已隐藏），导致侧栏里点不到。
          path: "graph",
          name: "graph",
          component: () => import("@/views/GraphView.vue"),
          meta: { title: "绘图与图谱" },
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
          // 学长原话「把科研绘图整理在一块」，之前两个菜单项，演示时找不到建筑/工程图。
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
          path: "llm-compare",
          name: "llm-compare",
          component: () => import("@/views/LlmCompareView.vue"),
          meta: { title: "大模型对比" },
        },
        {
          path: "agents",
          name: "agents",
          component: () => import("@/views/AgentsView.vue"),
          meta: { title: "多智能体协作" },
        },
        {
          path: "papers",
          name: "papers",
          component: () => import("@/views/PaperView.vue"),
          meta: { title: "论文撰写与修改" },
        },
        {
          path: "submissions",
          name: "submissions",
          component: () => import("@/views/SubmissionView.vue"),
          meta: { title: "投稿状态监测" },
        },
        {
          path: "achievements",
          name: "achievements",
          component: () => import("@/views/AchievementView.vue"),
          meta: { title: "成果展示与 PPT" },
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
});

export default router;
