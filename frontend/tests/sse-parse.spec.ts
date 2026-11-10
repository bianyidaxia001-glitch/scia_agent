import { describe, expect, it } from "vitest";

import { drainSseBuffer } from "@/api/qa";

/**
 * SSE 分片解析的边界用例。
 *
 * 这段逻辑此前内联在 fetch 循环里，只能靠"真的发一次问答、盯着屏幕看"来验证；
 * 而它在真实网络下最常出的问题恰恰是低频的：某个 JSON 正好被分片切断、
 * 某个 chunk 以半个事件结尾。这些只有在测试里才构造得出来。
 */

/** 构造一条 server 端事件（与后端 _iter_sse_events 的输出格式一致）。 */
function frame(payload: Record<string, unknown>): string {
  return `data: ${JSON.stringify(payload)}\n\n`;
}

describe("drainSseBuffer", () => {
  it("解析单个完整事件", () => {
    const { events, rest } = drainSseBuffer(frame({ type: "delta", text: "你好" }));
    expect(events).toHaveLength(1);
    expect(events[0]).toEqual({ type: "delta", text: "你好" });
    expect(rest).toBe("");
  });

  it("一次解析多个连续事件", () => {
    const buffer =
      frame({ type: "delta", text: "A" }) +
      frame({ type: "delta", text: "B" }) +
      frame({ type: "done" });
    const { events, rest } = drainSseBuffer(buffer);

    expect(events.map((e) => e.type)).toEqual(["delta", "delta", "done"]);
    expect(rest).toBe("");
  });

  it("半个事件保留在残余里，不产生任何事件", () => {
    const full = frame({ type: "delta", text: "A" });
    const partial = full.slice(0, 10);

    const { events, rest } = drainSseBuffer(partial);

    expect(events).toHaveLength(0);
    expect(rest).toBe(partial);
  });

  it("JSON 被切成两半时，先不解析，拼起来后能正常解析", () => {
    const whole = frame({ type: "delta", text: "熔池体积减小" });
    const cut = whole.indexOf("体积") + 1; // 切在中文中间

    const first = drainSseBuffer(whole.slice(0, cut));
    expect(first.events).toHaveLength(0);

    const second = drainSseBuffer(first.rest + whole.slice(cut));
    expect(second.events).toHaveLength(1);
    expect(second.events[0].text).toBe("熔池体积减小");
  });

  it("多个事件 + 尾部半个事件：完整的先给，残的留着", () => {
    const buffer =
      frame({ type: "delta", text: "A" }) +
      frame({ type: "delta", text: "B" }) +
      'data: {"type":"delta","text":"C"';

    const { events, rest } = drainSseBuffer(buffer);

    expect(events).toHaveLength(2);
    expect(rest.startsWith("data:")).toBe(true);
  });

  it("遇到非 JSON 的 data 行时跳过，不中断后续解析", () => {
    const buffer = "data: not-json\n\n" + frame({ type: "delta", text: "ok" });

    const { events } = drainSseBuffer(buffer);

    expect(events).toHaveLength(1);
    expect(events[0].text).toBe("ok");
  });

  it("没有 data: 前缀的块被忽略（心跳、注释行）", () => {
    const buffer = ": keep-alive\n\n" + frame({ type: "delta", text: "x" });

    const { events } = drainSseBuffer(buffer);

    expect(events).toHaveLength(1);
  });

  it("多行块只取第一条 data 行", () => {
    const buffer = 'event: message\ndata: {"type":"delta","text":"multi"}\n\n';

    const { events } = drainSseBuffer(buffer);

    expect(events).toHaveLength(1);
    expect(events[0].text).toBe("multi");
  });

  it("空缓冲区返回空结果", () => {
    const { events, rest } = drainSseBuffer("");
    expect(events).toHaveLength(0);
    expect(rest).toBe("");
  });

  it("error 事件被原样解析出来（P0 兜底依赖它）", () => {
    const { events } = drainSseBuffer(
      frame({ type: "error", message: "模型调用失败：超时" }),
    );
    expect(events[0].type).toBe("error");
    expect(events[0].message).toContain("超时");
  });
});
