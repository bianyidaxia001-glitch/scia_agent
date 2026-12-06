/**
 * 当前课题（B2-11，2026-12-04）。
 *
 * ## 它解决什么
 *
 * 「研究方向」此前只是文献库页内的一条切换条。用户在文献库选了「增材制造」，
 * 切到综述页 —— 又是全部 9 篇，看不出哪篇属于这个课题。
 * 这一层把「当前课题」提升成**全局状态**，顶栏一处切换，5 个模块一起跟着变。
 *
 * ## 为什么不塞进 axios 全局拦截器
 *
 * 计划表的备注是「不要把 project 塞进 axios 全局拦截器而不给退出机制
 * （登录切换会串）」。具体风险：拦截器是模块级单例，登录 A 账号时选了课题 X，
 * 退出登录后 B 账号进来，拦截器还在往请求里塞 X —— 而 X 不属于 B，
 * 后端要么 404 要么静默返回空列表。**这类串号不报错，只让数据看起来少了一半。**
 *
 * 所以：**每个 api 调用显式传**（见 `withProject`），不做隐式注入。
 * 代价是每个 list 调用要加一行；收益是「谁用了课题过滤」在代码里看得见，
 * 而且登出时只需 `reset()` 一个 store，不存在拦截器残留。
 *
 * ## 持久化
 *
 * 存 `localStorage`（`scia_current_project`），刷新保持。存的是 **id + 名字快照**：
 * - 只存 id：刷新后要等 `load()` 回来才知道名字，顶栏会闪一下「…」
 * - 存整个对象：项目改名后显示旧名（计划表 B2-15 踩过的同类问题）
 *
 * 所以存 `{ id, name }`：id 用来查数据，name 用来**首屏立刻能显示**，
 * `load()` 回来后以服务端为准覆盖。
 *
 * ## 三种状态
 *
 * | `current` | 含义 | 传给后端的参数 |
 * |---|---|---|
 * | `null` 且 `mode==='all'` | 全部课题 | 不传 |
 * | `{id,name}` | 某课题 | `project_id=<id>` |
 * | `null` 且 `mode==='uncategorized'` | 只看未分类 | `uncategorized=true` |
 *
 * **三态必须显式建模**：如果只用 `current === null` 表示「全部」，
 * 就没法表达「只看未分类」（B2-12 的入口）。
 */

import { defineStore } from "pinia";

import { apiListProjects } from "@/api/library";
import type { ResearchProject } from "@/types/api";

const STORAGE_KEY = "scia_current_project";

/** 顶栏选中的是「全部 / 未分类 / 某课题」。 */
export type ProjectMode = "all" | "uncategorized" | "project";

interface StoredProject {
  id: string;
  name: string;
}

interface ProjectState {
  /** 可选课题（只含未归档的；归档的要在管理入口里看） */
  projects: ResearchProject[];
  /** 当前选中的课题快照。mode==='project' 时非空 */
  current: StoredProject | null;
  mode: ProjectMode;
  loading: boolean;
  /** 未分类条目数（顶栏显示「未分类 12」） */
  uncategorizedCount: number;
}

function readStored(): { mode: ProjectMode; current: StoredProject | null } {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) {
      return { mode: "all", current: null };
    }
    const parsed = JSON.parse(raw) as { mode?: string; id?: string; name?: string };
    const mode: ProjectMode =
      parsed.mode === "uncategorized"
        ? "uncategorized"
        : parsed.mode === "project" && parsed.id
          ? "project"
          : "all";
    const current =
      mode === "project" && parsed.id
        ? { id: parsed.id, name: parsed.name || "当前课题" }
        : null;
    return { mode, current };
  } catch {
    // localStorage 被手改坏 / 旧版本格式 → 退回「全部」，不要因为一段脏数据白屏
    return { mode: "all", current: null };
  }
}

function writeStored(mode: ProjectMode, current: StoredProject | null): void {
  try {
    if (mode === "all") {
      localStorage.removeItem(STORAGE_KEY);
    } else {
      localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({ mode, id: current?.id, name: current?.name }),
      );
    }
  } catch {
    // 隐私模式 / 配额满：不持久化也能用，只是刷新后回到「全部」
  }
}

export const useProjectStore = defineStore("project", {
  state: (): ProjectState => {
    const stored = readStored();
    return {
      projects: [],
      current: stored.current,
      mode: stored.mode,
      loading: false,
      uncategorizedCount: 0,
    };
  },

  getters: {
    /** 传给后端的查询参数。三者互斥，见模块 docstring 的三态表。 */
    queryParams: (state): { project_id?: string; uncategorized?: boolean } => {
      if (state.mode === "project" && state.current) {
        return { project_id: state.current.id };
      }
      if (state.mode === "uncategorized") {
        return { uncategorized: true };
      }
      return {};
    },

    /** 顶栏显示的文字。 */
    label: (state): string => {
      if (state.mode === "uncategorized") {
        return "未分类";
      }
      if (state.mode === "project" && state.current) {
        return state.current.name;
      }
      return "全部课题";
    },

    /** 是否有课题可选（一个都没有时顶栏显示「新建课题」引导） */
    hasProjects: (state): boolean => state.projects.length > 0,
  },

  actions: {
    /**
     * 拉课题列表。`silent=true` 用于轮询/后台刷新，不显示 loading。
     *
     * **当前课题被删或归档后要自动退回「全部」**：否则用户切到某课题、
     * 别人把课题删了，他会看到 5 个模块全是空的，且不知道原因。
     */
    async load(silent = false): Promise<void> {
      if (!silent) {
        this.loading = true;
      }
      try {
        const data = await apiListProjects();
        this.projects = data.items;
        this.uncategorizedCount = data.uncategorized;

        if (this.mode === "project" && this.current) {
          const still = data.items.find((item) => item.id === this.current?.id);
          if (!still) {
            this.selectAll();
          } else if (still.name !== this.current.name) {
            // 名字被改过：更新快照，顶栏文案跟着变
            this.current = { id: still.id, name: still.name };
            writeStored(this.mode, this.current);
          }
        }
      } finally {
        this.loading = false;
      }
    },

    selectAll(): void {
      this.mode = "all";
      this.current = null;
      writeStored("all", null);
    },

    selectUncategorized(): void {
      this.mode = "uncategorized";
      this.current = null;
      writeStored("uncategorized", null);
    },

    selectProject(project: { id: string; name: string }): void {
      this.mode = "project";
      this.current = { id: project.id, name: project.name };
      writeStored("project", this.current);
    },

    /**
     * 登出时清空。
     *
     * **必须调**：不调的话下一个人登录会继承上一个人的课题选择，
     * 而那可能是别人的课题 id —— 表现为「一进来 5 个列表全是空的」。
     */
    reset(): void {
      this.projects = [];
      this.current = null;
      this.mode = "all";
      this.uncategorizedCount = 0;
      this.loading = false;
      try {
        localStorage.removeItem(STORAGE_KEY);
      } catch {
        // 同上，忽略
      }
    },
  },
});
