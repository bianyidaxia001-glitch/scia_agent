import { describe, expect, it } from "vitest";

import { resolveDocumentScope } from "@/constants/labels";

/**
 * 「可见范围」列必须能回答两个问题，缺一不可：
 *   1. 这条现在谁能看见（仅自己 / 团队可见 / 公开）
 *   2. 这条是不是我传的（别人共享给我的，我只能读）
 *
 * 单看 `document.visibility` 只答得出第 1 个。组员 B 打开文献库，
 * 84 篇组员 A 共享的文献全写「团队可见」——看不出「这不是我的」。
 * 所以他人 team 单独派生成「组内共管」，其余一律保持原语义：
 * 自己传的 team 仍写「团队可见」，否则「我共享出去哪些」就丢了。
 */

const ME = "11111111111111111111111111111111";
const OTHER = "22222222222222222222222222222222";

function doc(owner_id: string, visibility: "private" | "team" | "public") {
  return { owner_id, visibility };
}

describe("文献可见范围派生", () => {
  it("自己上传的私有文献：仅自己", () => {
    expect(resolveDocumentScope(doc(ME, "private"), ME)).toEqual({
      label: "仅自己",
      tagType: "info",
    });
  });

  it("自己上传的团队文献仍写「团队可见」，不改写成「我上传」", () => {
    // 这条是关键取舍：若改成「我上传」，用户就看不出自己把哪些共享出去了
    expect(resolveDocumentScope(doc(ME, "team"), ME)).toEqual({
      label: "团队可见",
      tagType: "primary",
    });
  });

  it("他人共享的团队文献：组内共管", () => {
    expect(resolveDocumentScope(doc(OTHER, "team"), ME)).toEqual({
      label: "组内共管",
      tagType: "primary",
    });
  });

  it("公开文献不论谁传的都写「公开」", () => {
    expect(resolveDocumentScope(doc(ME, "public"), ME).label).toBe("公开");
    expect(resolveDocumentScope(doc(OTHER, "public"), ME).label).toBe("公开");
  });

  it("当前用户未知时不猜归属，退回原始可见范围", () => {
    // auth.user 还没拉到（刷新首帧）时不能把所有 team 文献误标成「组内共管」
    expect(resolveDocumentScope(doc(OTHER, "team"), null).label).toBe("团队可见");
    expect(resolveDocumentScope(doc(OTHER, "team"), undefined).label).toBe("团队可见");
  });

  it("他人私有文献（后端不下发）不写「仅自己」——那是对别人的文献说假话", () => {
    expect(resolveDocumentScope(doc(OTHER, "private"), ME)).toEqual({
      label: "仅作者可见",
      tagType: "info",
    });
  });

  it("「组内共管」「仅自己」各自只可能出现在唯一组合上", () => {
    const cases = [
      doc(ME, "private"),
      doc(ME, "team"),
      doc(ME, "public"),
      doc(OTHER, "private"),
      doc(OTHER, "team"),
      doc(OTHER, "public"),
    ];
    const labelOf = (d: ReturnType<typeof doc>) => resolveDocumentScope(d, ME).label;

    // 验收第一条：「仅自己」只出现在自己上传的行
    expect(cases.filter((d) => labelOf(d) === "仅自己")).toEqual([doc(ME, "private")]);
    expect(cases.filter((d) => labelOf(d) === "组内共管")).toEqual([doc(OTHER, "team")]);
  });
});
