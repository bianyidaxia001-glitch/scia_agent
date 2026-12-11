/**
 * 拖拽归类（C4）的纯逻辑。
 *
 * ## 为什么这些判断值得单测
 *
 * 三种错法都不会报错，只有拖一下才发现：
 *
 * 1. **拖的是没勾选的行 → 把之前勾的 5 篇一起挪走**。一次误操作改 6 篇，
 *    而且 toast 说「已移 6 篇」时用户才意识到。
 * 2. **拖回原处也提交** → 弹「已移到材料」而什么都没变，`updated_at` 被刷，
 *    排序乱掉（按「最近更新」排的视图会把那条顶上来）。
 * 3. **落到「全部」** → 那是个筛选项，不是方向。静默不做事会让用户反复试。
 */

import { describe, expect, it } from "vitest";

import {
  DRAG_MIME,
  isDraggingSelection,
  judgeDrop,
  moveCount,
  moveIds,
  parsePayload,
  payloadForRow,
  serializePayload,
  type DragPayload,
  type DropTarget,
} from "@/utils/libraryDrag";
import type { DocumentItem } from "@/types/api";

function payload(over: Partial<DragPayload> = {}): DragPayload {
  return { ids: ["d1"], sourceId: "d1", label: "1 篇", ...over };
}

function target(projectId: string, name = "材料"): DropTarget {
  return { projectId, name };
}

/** 造一行文献（只填拖拽用得到的字段）。 */
function row(id: string): DocumentItem {
  return { id, title: `文献 ${id}` } as DocumentItem;
}

describe("isDraggingSelection / moveCount / moveIds", () => {
  it("单篇（未勾选）：只搬这一行", () => {
    const p = payload();
    expect(isDraggingSelection(p)).toBe(false);
    expect(moveCount(p)).toBe(1);
    expect(moveIds(p)).toEqual(["d1"]);
  });

  it("被拖的行在选中集里 → 搬整个选中集", () => {
    const p = payload({ ids: ["d1", "d2", "d3"], sourceId: "d2", label: "3 篇" });
    expect(isDraggingSelection(p)).toBe(true);
    expect(moveCount(p)).toBe(3);
    expect(moveIds(p)).toEqual(["d1", "d2", "d3"]);
  });

  it("【关键】勾了 5 篇后去拖没勾的第 8 行 → 只搬第 8 行", () => {
    /* 这条守的是最坏的一次误操作：拖一行改 6 篇。
       注意 `ids` 里**不含** `sourceId` —— 载荷构造时就该保证这一点
       （见 `payloadForRow`），所以这里直接断言判据本身。 */
    const p = payload({ ids: ["a", "b", "c", "d", "e"], sourceId: "z", label: "5 篇" });
    expect(isDraggingSelection(p)).toBe(false);
    expect(moveIds(p)).toEqual(["z"]);
    expect(moveCount(p)).toBe(1);
  });

  it("只有一篇但 sourceId 在 ids 里，不算多选", () => {
    const p = payload({ ids: ["d1"], sourceId: "d1" });
    // 长度 1 → 不是「多篇」；这样判定统一走单篇分支（能判「已在里面」）
    expect(isDraggingSelection(p)).toBe(false);
    expect(moveCount(p)).toBe(1);
  });
});

describe("judgeDrop", () => {
  it("拖到别的方向 → move", () => {
    expect(judgeDrop(payload(), target("p-material"), "p-finance")).toEqual({
      kind: "move",
      projectId: "p-material",
    });
  });

  it("从未分类拖到某方向 → move", () => {
    expect(judgeDrop(payload(), target("p-material"), null)).toEqual({
      kind: "move",
      projectId: "p-material",
    });
  });

  it("拖到「未分类」（空串）→ move 且目标为 null", () => {
    expect(judgeDrop(payload(), target("", "未分类"), "p-material")).toEqual({
      kind: "move",
      projectId: null,
    });
  });

  it("【关键】拖回原处 → noop，不提交", () => {
    /* 提交了会弹「已移到材料」而什么都没变，还把 `updated_at` 刷了 ——
       按「最近更新」排的视图会把这条莫名其妙顶到最前。 */
    const verdict = judgeDrop(payload(), target("p-material"), "p-material");
    expect(verdict.kind).toBe("noop");
    if (verdict.kind === "noop") {
      expect(verdict.reason).toContain("已经在");
      expect(verdict.reason).toContain("材料");
    }
  });

  it("已经在未分类里，再拖到未分类 → noop", () => {
    expect(judgeDrop(payload(), target("", "未分类"), null).kind).toBe("noop");
  });

  it("【关键】拖到「全部」→ noop 且说明理由", () => {
    const verdict = judgeDrop(payload(), target("__all__", "全部"), "p-material");
    expect(verdict.kind).toBe("noop");
    if (verdict.kind === "noop") {
      expect(verdict.reason).toContain("全部");
      expect(verdict.reason).toContain("筛选项");
    }
  });

  it("多篇拖到某方向 → 一律 move（不做「都在了」的判空）", () => {
    /* 前端只知道被拖那一行的归属，选中集里其余的可能在别的页。
       猜「都在了」然后不动，会让那几篇永远归不过去，而用户看到的是「没反应」。
       后端是幂等的，多提交最坏是 skipped > 0。 */
    const p = payload({ ids: ["a", "b"], sourceId: "a", label: "2 篇" });
    expect(judgeDrop(p, target("p-material"), "p-material").kind).toBe("move");
  });
});

describe("serializePayload / parsePayload", () => {
  it("往返一致", () => {
    const p = payload({ ids: ["a", "b"], sourceId: "a", label: "2 篇" });
    expect(parsePayload(serializePayload(p))).toEqual(p);
  });

  it("空串 → null（没带数据）", () => {
    expect(parsePayload("")).toBeNull();
  });

  it("坏 JSON → null（不抛）", () => {
    // 从浏览器外部拖进来的东西会落在这个分支
    expect(parsePayload("{不是 json")).toBeNull();
  });

  it("结构不对 → null", () => {
    expect(parsePayload(JSON.stringify({ ids: "d1" }))).toBeNull();
    expect(parsePayload(JSON.stringify({ sourceId: 3 }))).toBeNull();
  });

  it("ids 里有非字符串 → 过滤掉而不是整体失败", () => {
    const raw = JSON.stringify({ ids: ["a", 3, "b"], sourceId: "a", label: "2 篇" });
    expect(parsePayload(raw)).toEqual({ ids: ["a", "b"], sourceId: "a", label: "2 篇" });
  });

  it("缺 label 时给「1 篇」而不是 undefined", () => {
    const raw = JSON.stringify({ ids: ["a"], sourceId: "a" });
    expect(parsePayload(raw)?.label).toBe("1 篇");
  });
});

describe("payloadForRow", () => {
  it("未勾选的行 → 只搬它自己", () => {
    const p = payloadForRow(row("d9"), ["d1", "d2"]);
    expect(p).toEqual({ ids: ["d9"], sourceId: "d9", label: "1 篇" });
  });

  it("已勾选的行 → 搬整个选中集，且 label 是篇数", () => {
    const p = payloadForRow(row("d1"), ["d1", "d2", "d3"]);
    expect(p.ids).toEqual(["d1", "d2", "d3"]);
    expect(p.sourceId).toBe("d1");
    expect(p.label).toBe("3 篇");
  });

  it("没有任何勾选 → 单篇", () => {
    const p = payloadForRow(row("d1"), []);
    expect(p.ids).toEqual(["d1"]);
    expect(p.label).toBe("1 篇");
  });
});

describe("DRAG_MIME", () => {
  it("是自定义 MIME，不是 text/plain", () => {
    /* 用 `text/plain` 会让外部编辑器（Word / 记事本）在拖拽时收到一串 id，
       也让我们接住外部拖进来的纯文本 —— 两个方向都不该串。 */
    expect(DRAG_MIME).not.toBe("text/plain");
    expect(DRAG_MIME).toContain("scia");
  });
});
