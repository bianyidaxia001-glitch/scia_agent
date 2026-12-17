/**
 * 面板里的「页面」组（B2-13，2026-12-04）。
 *
 * ## 为什么从路由表生成，不手写一份页面清单
 *
 * 手写清单必然漂移：新增页面忘了加、改名忘了同步。
 * 本仓库已经有 `MENU_LABELS`、`pageIntro`（刚被 B2-3 删掉）、路由 meta 三份
 * 页面名称来源 —— 再加第四份只会更难对齐。
 *
 * 直接从 `router.getRoutes()` 读 `meta.title`，与侧栏、面包屑天然一致。
 *
 * ## 过滤规则（三条，都有原因）
 *
 * 1. **跳过 `meta.public`**：登录 / 注册页不属于「面板里跳过去」的目标。
 * 2. **跳过 `meta.hidden`**：如 `/forbidden`，它是错误落点不是功能页。
 * 3. **跳过带 `:` 的动态路由**：`/reviews/:id` 这种没有参数进不去，
 *    列出来点了会 404。内容类跳转由「内容」组负责。
 *
 * 另外跳过重定向路由（`redirect` 有值）：`/schematic` → `/figures?tab=schematic`，
 * 列出来会与 `/figures` 重复。
 */

import type { RouteRecordRaw, Router } from "vue-router";

import type { UserRole } from "@/types/api";

export interface PageItem {
  path: string;
  /** 面板显示的名字 */
  title: string;
  /** 搜索用的额外词（路径去掉斜杠，让用户能拼音/英文路径搜到） */
  keywords: string[];
}

/**
 * 从路由表里抽出可跳转的页面清单（保持路由定义顺序）。
 *
 * `role` 给出时，**跳过 `meta.roles` 不含它的页面**（2026-12-17）：
 * 大模型对比（`/llm-compare`，仅管理员）与 `/admin/*` 这些页学生 / 导师进不去 ——
 * 留在命令面板里就是「搜得到、点了跳 /forbidden」。不给 `role` 时不过滤（老调用方 / 单测）。
 */
export function buildPageItems(router: Router, role?: UserRole): PageItem[] {
  const items: PageItem[] = [];
  const seen = new Set<string>();

  for (const record of router.getRoutes()) {
    const meta = (record.meta ?? {}) as {
      title?: unknown;
      public?: unknown;
      hidden?: unknown;
      roles?: unknown;
    };
    const path = record.path;

    // 跳过规则见模块 docstring
    if (meta.public === true || meta.hidden === true) {
      continue;
    }
    if (path.includes(":")) {
      continue;
    }
    // 重定向路由不该在面板里出现（它不是「一页」）
    const redirect = (record as RouteRecordRaw).redirect;
    if (redirect !== undefined) {
      continue;
    }
    if (typeof meta.title !== "string" || !meta.title.trim()) {
      continue;
    }
    // `meta.roles` 是「只有这些角色能进」：当前角色不在里面 → 不列（见函数头注释）。
    // 不给 role（undefined）时不过滤 —— 老调用方与单测的约定，真实调用方（命令面板）一定传。
    if (Array.isArray(meta.roles) && role !== undefined && !meta.roles.includes(role)) {
      continue;
    }
    if (seen.has(path)) {
      continue;
    }
    seen.add(path);

    items.push({
      path,
      title: meta.title,
      // 路径段也进搜索词：用户可能记得 URL（`/library`）而不记得中文名
      keywords: path.split("/").filter(Boolean),
    });
  }

  return items;
}

/** 按查询词过滤页面。空查询返回全部。 */
export function matchPages(items: PageItem[], query: string): PageItem[] {
  const needle = query.trim().toLowerCase();
  if (!needle) {
    return items;
  }
  return items.filter((item) => {
    const haystack = [item.title, ...item.keywords].join(" ").toLowerCase();
    return haystack.includes(needle);
  });
}
