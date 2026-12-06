/**
 * 当前课题 store（B2-11）。
 *
 * ## 为什么必须钉这几条
 *
 * 课题是**全局过滤条件**，它错了的表现全是「数据看起来少了一半」——
 * 不报错、不白屏，只是列表空了。用户会以为数据丢了。
 *
 * 四个具体风险：
 *
 * 1. **登出串号**：A 选了课题 X，B 登录后继承 X。X 不属于 B → 5 个列表全空。
 * 2. **持久化读坏**：localStorage 里是旧格式 / 被手改 → 首屏直接崩。
 * 3. **课题被删后不退回**：用户还停在已删的课题上，列表永远空且无法自救。
 * 4. **三态退化成两态**：「未分类」被当成「全部」，或反之 —— 老数据「看起来丢了」。
 *
 * 这些都不是类型错，`type-check` 全过，只能靠用例钉。
 */

import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

const listProjects = vi.fn();

vi.mock("@/api/library", () => ({
  apiListProjects: (...args: unknown[]) => listProjects(...args),
}));

import { useProjectStore } from "@/stores/project";

/** 造一个课题返回值。 */
function project(id: string, name: string, documentCount = 0) {
  return {
    id,
    name,
    subject: "material" as const,
    description: null,
    color: "#2563eb",
    is_archived: false,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    document_count: documentCount,
    can_edit: true,
  };
}

beforeEach(() => {
  setActivePinia(createPinia());
  localStorage.clear();
  listProjects.mockReset();
});

describe("三态 → 查询参数", () => {
  it("默认是「全部」，不产生任何过滤参数", () => {
    const store = useProjectStore();
    expect(store.mode).toBe("all");
    expect(store.queryParams).toEqual({});
    expect(store.label).toBe("全部课题");
  });

  it("选某课题 → project_id", () => {
    const store = useProjectStore();
    store.selectProject({ id: "p-1", name: "增材制造" });
    expect(store.queryParams).toEqual({ project_id: "p-1" });
    expect(store.label).toBe("增材制造");
  });

  it("选未分类 → uncategorized（不是「全部」）", () => {
    const store = useProjectStore();
    store.selectUncategorized();
    expect(store.queryParams).toEqual({ uncategorized: true });
    expect(store.label).toBe("未分类");
  });

  it("从课题切回全部要清掉 project_id", () => {
    const store = useProjectStore();
    store.selectProject({ id: "p-1", name: "增材制造" });
    store.selectAll();
    expect(store.queryParams).toEqual({});
    expect(store.current).toBeNull();
  });
});

describe("持久化", () => {
  it("选完课题写 localStorage，新建 store 能读回来", () => {
    const first = useProjectStore();
    first.selectProject({ id: "p-1", name: "增材制造" });
    expect(localStorage.getItem("scia_current_project")).toContain("p-1");

    // 模拟刷新：新 pinia 实例
    setActivePinia(createPinia());
    const second = useProjectStore();
    expect(second.mode).toBe("project");
    expect(second.current).toEqual({ id: "p-1", name: "增材制造" });
  });

  it("「全部」不写 localStorage（避免残留旧课题）", () => {
    const store = useProjectStore();
    store.selectProject({ id: "p-1", name: "增材制造" });
    store.selectAll();
    expect(localStorage.getItem("scia_current_project")).toBeNull();
  });

  it("localStorage 内容损坏时退回「全部」，不抛异常", () => {
    localStorage.setItem("scia_current_project", "{ this is not json");
    const store = useProjectStore();
    expect(store.mode).toBe("all");
    expect(store.current).toBeNull();
  });

  it("旧格式 / 缺字段时退回「全部」", () => {
    // mode=project 但没有 id：无法构造合法状态
    localStorage.setItem("scia_current_project", JSON.stringify({ mode: "project" }));
    const store = useProjectStore();
    expect(store.mode).toBe("all");
    expect(store.current).toBeNull();
  });

  it("未分类模式也能持久化", () => {
    const store = useProjectStore();
    store.selectUncategorized();
    setActivePinia(createPinia());
    expect(useProjectStore().mode).toBe("uncategorized");
  });
});

describe("load()：同步服务端与处理课题消失", () => {
  it("拉到列表后填充 projects 与 uncategorizedCount", async () => {
    listProjects.mockResolvedValue({
      items: [project("p-1", "增材制造", 91), project("p-2", "金融", 107)],
      uncategorized: 0,
    });
    const store = useProjectStore();
    await store.load();

    expect(store.projects).toHaveLength(2);
    expect(store.uncategorizedCount).toBe(0);
    expect(store.hasProjects).toBe(true);
  });

  it("当前课题被删 → 自动退回「全部」，不留空列表", async () => {
    const store = useProjectStore();
    store.selectProject({ id: "p-deleted", name: "已被删的课题" });

    listProjects.mockResolvedValue({
      items: [project("p-1", "增材制造", 91)],
      uncategorized: 3,
    });
    await store.load();

    expect(store.mode).toBe("all");
    expect(store.current).toBeNull();
    expect(store.queryParams).toEqual({});
  });

  it("当前课题改名 → 快照跟着更新（顶栏文案不留在旧名）", async () => {
    const store = useProjectStore();
    store.selectProject({ id: "p-1", name: "旧名字" });

    listProjects.mockResolvedValue({
      items: [project("p-1", "新名字", 91)],
      uncategorized: 0,
    });
    await store.load();

    expect(store.label).toBe("新名字");
    expect(store.current?.name).toBe("新名字");
  });

  it("silent=true 不切 loading（顶栏不该整条变灰）", async () => {
    listProjects.mockResolvedValue({ items: [], uncategorized: 0 });
    const store = useProjectStore();
    const pending = store.load(true);
    expect(store.loading).toBe(false);
    await pending;
  });
});

describe("reset()：登出必须清干净", () => {
  it("清掉 mode / current / localStorage", () => {
    const store = useProjectStore();
    store.selectProject({ id: "p-1", name: "增材制造" });
    store.uncategorizedCount = 9;

    store.reset();

    expect(store.mode).toBe("all");
    expect(store.current).toBeNull();
    expect(store.projects).toEqual([]);
    expect(store.uncategorizedCount).toBe(0);
    expect(localStorage.getItem("scia_current_project")).toBeNull();
  });

  it("reset 后新 store 也是「全部」（防串号的最终保证）", () => {
    useProjectStore().selectProject({ id: "p-belong-to-A", name: "A 的课题" });
    useProjectStore().reset();

    setActivePinia(createPinia());
    const fresh = useProjectStore();
    expect(fresh.mode).toBe("all");
    expect(fresh.queryParams).toEqual({});
  });
});
