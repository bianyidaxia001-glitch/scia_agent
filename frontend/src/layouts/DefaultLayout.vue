<script setup lang="ts">
import { ElMessage } from "element-plus";
import { storeToRefs } from "pinia";
import { computed } from "vue";
import { useRoute, useRouter } from "vue-router";

import { ROLE_LABELS } from "@/constants/labels";
import { useAuthStore } from "@/stores/auth";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const { user } = storeToRefs(auth);

const activeMenu = computed<string>(() => route.path);

/* 面包屑：基于 route.matched 自动生成，根路径显示「工作台」，末级不可点击 */
interface Crumb {
  title: string;
  path: string;
  last: boolean;
}

const breadcrumbs = computed<Crumb[]>(() => {
  const matched = route.matched.filter(
    (item) => typeof item.meta.title === "string" && item.meta.title !== "",
  );
  if (matched.length === 0) {
    return [{ title: "工作台", path: "/", last: true }];
  }
  return matched.map((item, index) => ({
    title: item.meta.title as string,
    path: item.path === "" ? "/" : item.path,
    last: index === matched.length - 1,
  }));
});

/* 头像：取姓名首字，无姓名时退回角色首字 */
const avatarText = computed<string>(() => {
  const name = auth.user?.full_name?.trim() ?? "";
  return name === "" ? "U" : name.slice(0, 1);
});

function handleLogout(): void {
  auth.logout();
  ElMessage.success("已退出登录");
  void router.push({ name: "login" });
}

/* 统一线性图标：20px 视窗、1.5px 描边、round 端点，风格与全站一致。
   顺序即菜单顺序（按学长给的 11 项）。老页面 4 项（/briefs /reviews /feedback /domain）
   从菜单里移除但路由保留，直接敲 URL 仍可进入，见 router/index.ts 注释。 */
const MENU_ICONS: Record<string, string> = {
  "/": "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  // #1 科研选题：灯泡
  "/topics":
    "M9 18h6M10 21h4M12 3a6 6 0 0 1 4 10.5c-.7.6-1 1.5-1 2.5h-6c0-1-.3-1.9-1-2.5A6 6 0 0 1 12 3z",
  // #2 联网文献检索：放大镜 + 地球纬线暗示「联网」
  "/search": "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.35-4.35M3 11h16M11 3c2.5 2.5 2.5 13.5 0 16M11 3C8.5 5.5 8.5 16.5 11 19",
  // #3 文献库与 PDF：书 + PDF 角标
  "/library":
    "M4 4.5A2.5 2.5 0 0 1 6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5zM4 17.5h16M8 7h8M8 10.5h5",
  // #4 文献辅助处理：翻开的书 + 文本行
  "/reader":
    "M12 6.5C10.5 5 8.5 4 6 4H3v14h3c2.5 0 4.5 1 6 2.5M12 6.5C13.5 5 15.5 4 18 4h3v14h-3c-2.5 0-4.5 1-6 2.5M12 6.5v14",
  // #5 科研 IDR：点子 + 星芒
  "/ideas":
    "M12 3l1.8 4.9L19 9.7l-5.2 1.8L12 16.4l-1.8-4.9L5 9.7l5.2-1.8zM18 16l.9 2.1L21 19l-2.1.9L18 22l-.9-2.1L15 19l2.1-.9z",
  // #6 实验对比辅助：两组试管 / 对比柱
  "/experiments":
    "M4 20V10M4 10l2-2M4 10l-2-2M12 20V4M12 4l2 2M12 4l-2 2M20 20V14M20 14l2-2M20 14l-2-2M2 20h20",
  // #7 RAG 知识库问答：对话气泡
  "/qa":
    "M21 12a8 8 0 0 1-8 8H4l2.3-2.9A8 8 0 1 1 21 12zM9 10a3 3 0 0 1 5.5-1.6M12 14h.01",
  // #8 多智能体协作：中心节点 + 四方连接
  "/agents":
    "M12 2v3M12 19v3M2 12h3M19 12h3M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2",
  // #9 论文撰写与修改：纸 + 笔
  "/papers":
    "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5M9 13h6M9 17h4M17 20l3-3-1.5-1.5-3 3z",
  // #10 投稿状态监测：发送 + 状态点
  "/submissions":
    "M21 3L3 10.5l7 3M21 3l-6 18-4.5-7.5M21 3L10 13.5",
  // #11 成果展示与 PPT：奖牌 + 投影幕
  "/achievements":
    "M4 4h16v10H4zM12 14v4M8 21h8M9 4l3 4 3-4M10 8h4",
  "/briefs":
    "M5 3h14a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1zM8 8h8M8 12h8M8 16h5",
  "/reviews":
    "M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9zM19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9z",
  "/feedback":
    "M21 12a9 9 0 1 1-4.4-7.7L21 3l-1 4.4A8.96 8.96 0 0 1 21 12zM8 12h.01M12 12h.01M16 12h.01",
  "/domain":
    "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM2 12h20M12 2c3 3.5 3 16.5 0 20M12 2c-3 3.5-3 16.5 0 20",
  "/admin/users":
    "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75",
  "/admin/audit-logs":
    "M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zM14 2v6h6M9 13h6M9 17h4",
  "/admin/mentor":
    "M12 3L2 8l10 5 10-5-10-5zM6 10.5V16c0 1.5 2.7 3 6 3s6-1.5 6-3v-5.5M22 8v6",
};

const MENU_LABELS: Record<string, string> = {
  "/": "工作台",
  "/topics": "科研选题",
  "/search": "联网文献检索",
  "/library": "文献库与 PDF",
  "/reader": "文献辅助处理",
  "/ideas": "科研 IDR",
  "/experiments": "实验对比辅助",
  "/qa": "RAG 知识库问答",
  "/agents": "多智能体协作",
  "/papers": "论文撰写与修改",
  "/submissions": "投稿状态监测",
  "/achievements": "成果展示与 PPT",
  // 老页面：保留图标与名称，仅从菜单渲染序列里排除（见 MENU_HIDDEN）
  "/briefs": "文献简报",
  "/reviews": "RAG 检索与综述",
  "/feedback": "反馈与迭代",
  "/domain": "领域知识",
  "/admin/users": "会员审核",
  "/admin/audit-logs": "审计日志",
  "/admin/mentor": "导师工作台",
};

/* 菜单渲染顺序：11 项 + 工作台。
   老页面不在数组里 → 不进菜单；但 router 里路由仍在 → 直接敲 URL 可进。
   为什么用数组而非从 MENU_ICONS 过滤：对象 key 顺序在 JS 里虽然稳定，
   但依赖它排版式是有隐患的（有人调整 icon 定义顺序，菜单顺序就跟着乱）。 */
const MENU_ORDER: string[] = [
  "/",
  "/topics",
  "/search",
  "/library",
  "/reader",
  "/ideas",
  "/experiments",
  "/qa",
  "/agents",
  "/papers",
  "/submissions",
  "/achievements",
];

/* 管理端菜单：与业务菜单分开渲染。
   可见性按路径的角色映射判断——「导师工作台」导师也要能看到（mentor + admin），
   审核与审计仍只有 admin。前端隐藏只是减少误点，后端有 RBAC 强制校验。 */
const ADMIN_MENU_ORDER: string[] = ["/admin/users", "/admin/mentor", "/admin/audit-logs"];

const ADMIN_MENU_ROLES: Record<string, string[]> = {
  "/admin/users": ["admin"],
  "/admin/mentor": ["admin", "mentor"],
  "/admin/audit-logs": ["admin"],
};

function canSeeAdminMenu(path: string): boolean {
  const roles = ADMIN_MENU_ROLES[path];
  return Boolean(roles && auth.user && roles.includes(auth.user.role));
}

</script>

<template>
  <el-container class="layout">
    <!-- 键盘用户跳过侧栏直接到正文：不做这个，Tab 要走完全部导航项才能进入内容 -->
    <a href="#main-content" class="skip-to-content">跳到主内容</a>
    <el-aside width="216px" class="layout__aside">
      <div class="layout__logo">
        <!-- 品牌 Logo：几何线性四角星 + 星芒（源自 public/logo-mark.svg，内联以便跟随主色变量） -->
        <svg class="layout__logo-icon" viewBox="0 0 32 32" aria-hidden="true">
          <path
            d="M13.5 3.4l2.9 7.2 7.2 2.9-7.2 2.9-2.9 7.2-2.9-7.2L3.4 13.5l7.2-2.9z"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            stroke-linejoin="round"
            stroke-linecap="round"
          />
          <path
            d="M25.2 20.2l1.5 3.6 3.6 1.5-3.6 1.5-1.5 3.6-1.5-3.6-3.6-1.5 3.6-1.5z"
            fill="currentColor"
            stroke="none"
          />
        </svg>
        <span>科研辅助 Agent</span>
      </div>
      <el-menu :default-active="activeMenu" router class="layout__menu">
        <el-menu-item v-for="path in MENU_ORDER" :key="path" :index="path">
          <svg class="layout__menu-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path :d="MENU_ICONS[path]" />
          </svg>
          <span>{{ MENU_LABELS[path] }}</span>
        </el-menu-item>
        <!-- 管理端项单独放：不在 11 项业务菜单里，按路径的角色映射显隐 -->
        <el-menu-item
          v-for="path in ADMIN_MENU_ORDER"
          v-show="canSeeAdminMenu(path)"
          :key="path"
          :index="path"
        >
          <svg class="layout__menu-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path :d="MENU_ICONS[path]" />
          </svg>
          <span>{{ MENU_LABELS[path] }}</span>
        </el-menu-item>
      </el-menu>
    </el-aside>

    <el-container>
      <el-header class="layout__header">
        <nav class="layout__crumbs" aria-label="面包屑">
          <template v-for="(crumb, index) in breadcrumbs" :key="crumb.path + index">
            <span v-if="index > 0" class="layout__crumb-sep">/</span>
            <span v-if="crumb.last" class="layout__crumb layout__crumb--current">
              {{ crumb.title }}
            </span>
            <router-link v-else :to="crumb.path" class="layout__crumb">
              {{ crumb.title }}
            </router-link>
          </template>
        </nav>
        <div class="layout__user">
          <span class="layout__avatar" aria-hidden="true">{{ avatarText }}</span>
          <span v-if="user" class="layout__user-name">
            {{ user.full_name }}（{{ ROLE_LABELS[user.role] }}）
          </span>
          <el-button link class="layout__logout" @click="handleLogout">退出登录</el-button>
        </div>
      </el-header>
      <el-main id="main-content" class="layout__main" tabindex="-1">
        <router-view v-slot="{ Component }">
          <Transition name="page-fade" mode="out-in">
            <component :is="Component" />
          </Transition>
        </router-view>
      </el-main>
    </el-container>
  </el-container>
</template>

<style scoped>
.layout {
  height: 100vh;
}

/* ---- 侧边导航：纯白底 + 右侧 1px 分割线（与顶栏同层，整体更干净） ---- */
.layout__aside {
  background: #ffffff;
  border-right: 1px solid var(--scia-border, var(--scia-border));
  color: var(--scia-text-body, var(--scia-text-body));
  display: flex;
  flex-direction: column;
  overflow-y: auto;
}

/* ---- Logo 区：线性图标 + 16px/600，上下内边距 24px ---- */
.layout__logo {
  padding: 24px 16px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  font-size: 16px;
  font-weight: 600;
  letter-spacing: 0.5px;
  color: var(--scia-text-title, var(--scia-text-title));
}

.layout__logo-icon {
  width: 22px;
  height: 22px;
  color: var(--scia-primary, var(--scia-primary));
  flex-shrink: 0;
}

/* ---- 菜单：项高 40px、圆角 8、左右 12px、间距 4px ---- */
.layout__menu {
  border-right: none;
  background: transparent;
  padding: 0 12px 16px;
  --el-menu-bg-color: transparent;
  --el-menu-text-color: var(--scia-text-body);
  --el-menu-hover-bg-color: #f2f3f5;
  --el-menu-active-color: var(--scia-primary);
  --el-menu-item-height: 40px;
}

.layout__menu :deep(.el-menu-item) {
  margin: 4px 0;
  border-radius: 8px;
  padding: 0 12px;
  font-size: 14px;
  transition: background-color 200ms cubic-bezier(0.4, 0, 0.2, 1),
    color 200ms cubic-bezier(0.4, 0, 0.2, 1);
}

.layout__menu :deep(.el-menu-item .layout__menu-icon) {
  width: 20px;
  height: 20px;
  margin-right: 10px;
  flex-shrink: 0;
}

/* 悬停：浅灰背景 */
.layout__menu :deep(.el-menu-item:hover) {
  background: #f2f3f5;
  color: var(--scia-text-title);
}

/* 选中：浅靛蓝背景 + 深靛蓝文字，500 字重，禁止实心亮蓝 */
.layout__menu :deep(.el-menu-item.is-active) {
  background: #e8f3ff;
  color: var(--scia-primary);
  font-weight: 500;
}

/* ---- 顶部导航栏：64px 白底 + 1px 分割线 + 滚动磨砂 ---- */
.layout__header {
  height: 64px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 24px;
  background: rgba(255, 255, 255, 0.8);
  backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--scia-border, var(--scia-border));
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.02);
  position: sticky;
  top: 0;
  z-index: 10;
}

/* ---- 面包屑：非末级 muted 可点，末级标题色 600 ---- */
.layout__crumbs {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  min-width: 0;
}

.layout__crumb {
  color: var(--scia-text-muted, var(--scia-text-muted));
  text-decoration: none;
  transition: color 200ms cubic-bezier(0.4, 0, 0.2, 1);
  white-space: nowrap;
}

.layout__crumb:hover {
  color: var(--scia-primary, var(--scia-primary));
}

.layout__crumb--current {
  font-size: 15px;
  font-weight: 600;
  color: var(--scia-text-title, var(--scia-text-title));
}

.layout__crumb-sep {
  color: var(--scia-text-disabled, #c9cdd4);
  font-size: 13px;
}

/* ---- 用户头像：圆形、浅主色底 + 主色文字 ---- */
.layout__avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border-radius: 50%;
  background: var(--scia-selected-bg, #e8f3ff);
  color: var(--scia-primary, var(--scia-primary));
  font-size: 14px;
  font-weight: 600;
  flex-shrink: 0;
  user-select: none;
}

.layout__user {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 13px;
  color: var(--scia-text-muted, var(--scia-text-muted));
}

/* 退出登录：文字按钮，深靛蓝无边框 */
.layout__logout {
  color: var(--scia-primary, var(--scia-primary));
  font-weight: 500;
}

.layout__main {
  background: var(--scia-bg, #f7f8fa);
  padding: 24px;
}

/* ---- 响应式：窄屏 ---- */
@media (max-width: 768px) {
  .layout__aside {
    width: 180px !important;
  }

  .layout__logo {
    padding: 20px 12px;
    font-size: 14px;
  }

  .layout__menu :deep(.el-menu-item) {
    padding: 0 8px;
    font-size: 13px;
  }

  .layout__user-name {
    display: none;
  }

  .layout__crumb--current {
    font-size: 14px;
  }

  .layout__main {
    padding: 16px;
  }
}
</style>
