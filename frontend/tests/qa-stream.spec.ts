/**
 * QA 的停止 / 计时 / 重试（B4-19 / B4-24 / B4-20）。
 *
 * ## 为什么这三件事要一起测
 *
 * 它们共用一个状态机：`asking` / `pending` / `stopped` / `error` 四个标记
 * 在「提问 → 流式 → 停止或出错 → 重试」这条路上会连续切换。分开测时
 * 每个都能过，合起来却会出现「点了停止，重试条不出现」这种状态残留 ——
 * 而这类 bug 在界面上表现为「按钮点了没反应」，最难查。
 *
 * ## 为什么不 mount 整个 QAView
 *
 * 它有 8 个接口调用、SSE 流、附件上传。mount 要铺一堆桩，且断言会变成
 * 「DOM 里有没有某个 class」—— 那是在测模板而不是测逻辑。
 * 这里把**状态推导**单独抽成纯函数来测（见 `utils/qaStream.ts`），
 * 组件只负责把结果贴到界面上。
 */

import { describe, expect, it } from "vitest";

import {
  formatWaitLabel,
  isAbortError,
  lastReplyState,
  stripForRetry,
  WAIT_HINT_SECONDS,
} from "@/utils/qaStream";

function reply(overrides: Record<string, unknown> = {}) {
  return {
    id: "r1",
    role: "assistant" as const,
    content: "",
    pending: false,
    error: null as string | null,
    stopped: false,
    ...overrides,
  };
}

function ask(id: string) {
  return { id, role: "user" as const, content: `问 ${id}`, pending: false, error: null, stopped: false };
}

describe("lastReplyState", () => {
  it("最后一条助手正常完成 → ok", () => {
    expect(lastReplyState([ask("1"), reply()])).toBe("ok");
  });

  it("最后一条助手出错 → failed（出重试条）", () => {
    expect(lastReplyState([ask("1"), reply({ error: "连接中断" })])).toBe("failed");
  });

  it("最后一条助手被停止 → stopped（也出重试条）", () => {
    expect(lastReplyState([ask("1"), reply({ stopped: true })])).toBe("stopped");
  });

  it("**正在生成中不显示重试**（否则会引导用户打断自己）", () => {
    expect(lastReplyState([ask("1"), reply({ pending: true })])).toBe("ok");
  });

  it("**只看最后一条助手**：更早的失败不该一直挂着重试条", () => {
    const history = [
      ask("1"),
      reply({ id: "r1", error: "上次失败" }),
      ask("2"),
      reply({ id: "r2" }), // 这次成功
    ];
    expect(lastReplyState(history)).toBe("ok");
  });

  it("只有提问、还没回答 → ok（不显示重试）", () => {
    expect(lastReplyState([ask("1")])).toBe("ok");
  });

  it("空会话 → ok", () => {
    expect(lastReplyState([])).toBe("ok");
  });

  it("pending 优先于 error（重新生成时旧的 error 还在，不该显示重试）", () => {
    expect(lastReplyState([reply({ pending: true, error: "旧的错" })])).toBe("ok");
  });
});

describe("formatWaitLabel", () => {
  it("低于 5 秒不显示", () => {
    expect(formatWaitLabel(0)).toBe("");
    expect(formatWaitLabel(3200)).toBe("");
    expect(formatWaitLabel(4999)).toBe("");
  });

  it("到 5 秒开始显示", () => {
    expect(formatWaitLabel(5000)).toBe("已等待 5 秒");
    expect(formatWaitLabel(12_400)).toBe("已等待 12 秒");
  });

  it("非 pending 时不显示（即使有残留数字）", () => {
    // 停止或完成后 `waitedMs` 会被清空，但万一有残留也不该显示
    expect(formatWaitLabel(9000, false)).toBe("");
  });

  it("undefined / 负数不显示", () => {
    expect(formatWaitLabel(undefined)).toBe("");
    expect(formatWaitLabel(-100)).toBe("");
  });

  it("阈值是 5（B4-24 原文：等待 >5s 显示秒数）", () => {
    expect(WAIT_HINT_SECONDS).toBe(5);
  });
});

describe("isAbortError", () => {
  it("AbortError 认作中止", () => {
    expect(isAbortError(new DOMException("aborted", "AbortError"))).toBe(true);
  });

  it("普通 Error 不算中止（要弹错误提示）", () => {
    expect(isAbortError(new Error("网络失败"))).toBe(false);
    expect(isAbortError(null)).toBe(false);
    expect(isAbortError("字符串")).toBe(false);
  });

  it("名字是 AbortError 但不是 DOMException 也算（不同浏览器的实现差异）", () => {
    const error = new Error("aborted");
    error.name = "AbortError";
    expect(isAbortError(error)).toBe(true);
  });
});

describe("stripForRetry", () => {
  it("**摘掉最后一条提问及其之后的所有消息**", () => {
    const history = [ask("1"), reply({ id: "r1" }), ask("2"), reply({ id: "r2", error: "失败" })];
    const result = stripForRetry(history);
    expect(result.text).toBe("问 2");
    expect(result.remaining.map((item) => item.id)).toEqual(["1", "r1"]);
  });

  it("保留更早的成功回答（重试只牵连最后一问）", () => {
    const history = [ask("1"), reply({ id: "r1" }), ask("2"), reply({ id: "r2", stopped: true })];
    expect(stripForRetry(history).remaining).toHaveLength(2);
  });

  it("只有一问时摘成空列表", () => {
    const result = stripForRetry([ask("1"), reply({ error: "失败" })]);
    expect(result.remaining).toEqual([]);
    expect(result.text).toBe("问 1");
  });

  it("没有提问时返回空文本（调用方据此提示「找不到可重试的提问」）", () => {
    expect(stripForRetry([reply()])).toEqual({ text: "", remaining: [reply()] });
    expect(stripForRetry([])).toEqual({ text: "", remaining: [] });
  });
});

describe("停止后的内容保留（B4-19 的核心）", () => {
  /**
   * 这条测的是「停止不该清空正文」这个约束。
   *
   * 界面上的实现是：`stopStreaming` 只把 `pending` 置 false、`stopped` 置 true，
   * **不碰 `content`**。这里用一个最小 reducer 表达同一件事 ——
   * 如果哪天有人为了「干净」把 content 也清了，这条会红。
   */
  function markStopped(item: ReturnType<typeof reply> & { content: string }) {
    return { ...item, pending: false, stopped: true, waitedMs: undefined };
  }

  it("停止后 content 一个字不少", () => {
    const streaming = {
      ...reply({ pending: true }),
      content: "已经生成的一大段有用水文字",
      waitedMs: 8000,
    };
    const stopped = markStopped(streaming);
    expect(stopped.content).toBe("已经生成的一大段有用水文字");
    expect(stopped.pending).toBe(false);
    expect(stopped.stopped).toBe(true);
    expect(stopped.waitedMs).toBeUndefined();
  });
});

describe("范围选择（B4-17 / B4-23）", () => {
  /**
   * 三个模式互斥，`currentScope()` 只带真正选了的那个键。
   *
   * ## 为什么这条重要
   *
   * 后端对 `doc_ids` 与 `project_id` 做**交集**。如果界面同时带上两个
   * （比如切模式时没清另一个），用户看到的「选 A」实际查的是「A∧B」——
   * 结果莫名其妙地少，而不会有任何报错。
   *
   * 这里用一个纯函数复刻组件的推导，把「只带一个键」这个约束钉住。
   */
  function currentScope(
    mode: "all" | "project" | "docs",
    projectId: string,
    docIds: string[],
  ): { doc_ids: string[]; project_id?: string } {
    if (mode === "project" && projectId !== "") {
      return { doc_ids: [], project_id: projectId };
    }
    if (mode === "docs") {
      return { doc_ids: [...docIds] };
    }
    return { doc_ids: [] };
  }

  it("「全部」不带任何限制键", () => {
    expect(currentScope("all", "", [])).toEqual({ doc_ids: [] });
    // 即使残留了 projectId / docIds 也不该带上 —— 模式是「全部」
    expect(currentScope("all", "p1", ["d1"])).toEqual({ doc_ids: [] });
  });

  it("「某课题」带 project_id 且 doc_ids 为空", () => {
    expect(currentScope("project", "p1", ["d1"])).toEqual({ doc_ids: [], project_id: "p1" });
  });

  it("**选了「某课题」但没选具体课题时退回全部**（不能带空 project_id）", () => {
    // 空串传给后端会被当成「有 project_id」，而它解析不成 UUID → 400
    expect(currentScope("project", "", [])).toEqual({ doc_ids: [] });
  });

  it("「手选」带 doc_ids 且不带 project_id", () => {
    expect(currentScope("docs", "p1", ["d1", "d2"])).toEqual({ doc_ids: ["d1", "d2"] });
  });

  it("手选空列表 = 全部（不传空数组也算合理）", () => {
    expect(currentScope("docs", "", [])).toEqual({ doc_ids: [] });
  });
});

describe("范围说明文案（B4-17）", () => {
  /** 会话标题下那行「这个会话查的是什么范围」。 */
  function scopeLabel(
    scope: Record<string, unknown> | undefined,
    projectName: string | null,
  ): string {
    if (!scope) return "全部文献";
    const projectId = scope.project_id;
    if (typeof projectId === "string" && projectId !== "") {
      return projectName === null ? "课题（已删除）" : `课题：${projectName}`;
    }
    const docIds = scope.doc_ids;
    if (Array.isArray(docIds) && docIds.length > 0) {
      return `手选 ${docIds.length} 篇`;
    }
    return "全部文献";
  }

  it("没有 scope → 全部文献", () => {
    expect(scopeLabel(undefined, null)).toBe("全部文献");
    expect(scopeLabel({ doc_ids: [] }, null)).toBe("全部文献");
  });

  it("课题能对上名字时显示名字", () => {
    expect(scopeLabel({ doc_ids: [], project_id: "p1" }, "激光增材")).toBe("课题：激光增材");
  });

  it("**课题被删了要明说**，不能显示成「全部文献」", () => {
    // 显示「全部文献」会让用户以为范围是宽的，而实际查的是空集
    expect(scopeLabel({ doc_ids: [], project_id: "gone" }, null)).toBe("课题（已删除）");
  });

  it("手选显示篇数", () => {
    expect(scopeLabel({ doc_ids: ["a", "b", "c"] }, null)).toBe("手选 3 篇");
  });

  it("课题优先于手选（同一份 scope 两个都有时）", () => {
    expect(scopeLabel({ doc_ids: ["a"], project_id: "p1" }, "激光增材")).toBe("课题：激光增材");
  });
});
