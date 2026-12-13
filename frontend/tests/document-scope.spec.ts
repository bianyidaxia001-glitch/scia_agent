import { describe, expect, it } from "vitest";

import { resolveDocumentScope } from "@/constants/labels";

/**
 * 「可见范围」列必须能回答两个问题，缺一不可：
 *   1. 这条现在谁能看见（仅自己 / 全体成员可见 / 公开）
 *   2. 这条是不是我传的（别人共享给我的，我只能读）
 *
 * 单看 `document.visibility` 只答得出第 1 个。组员 B 打开文献库，
 * 84 篇组员 A 共享的文献全写同一个标签 —— 看不出「这不是我的」。
 * 所以他人 team 单独派生成「他人共享」，其余一律保持原语义：
 * 自己传的 team 仍写「本校成员可见」，否则「我共享出去哪些」就丢了。
 *
 * ## 2026-12-10（A4）改词：`team` 从「团队可见」→「本校成员可见」
 *
 * 后端的判定是 `visibility == "team" and role == "member"` —— **全体 member**。
 * 系统里没有"团队 / 课题组"实体（`users` 无 group 字段，无 `teams` 表）。
 * 写「团队可见」时用户读成"我们组"，实际是"所有注册用户"。
 *
 * 这组用例原本钉的是旧文案。**改词必须同时改断言**，否则测试会红 ——
 * 但比"测试红"更该担心的是：如果当初没测试钉着，这次改词会静默生效，
 * 而"团队"这个错误承诺就永远留在界面上了。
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

  it("自己上传的团队文献写「本校成员可见」，不改写成「我上传」", () => {
    // 这条是关键取舍：若改成「我上传」，用户就看不出自己把哪些共享出去了。
    // 而标签本身必须说准谁能看 —— 见文件头的 A4 说明。
    expect(resolveDocumentScope(doc(ME, "team"), ME)).toEqual({
      label: "本校成员可见",
      tagType: "primary",
    });
  });

  it("他人共享的团队文献：他人共享", () => {
    // 原为「组内共管」。既然没有"组"，就不能再说"组内"。
    expect(resolveDocumentScope(doc(OTHER, "team"), ME)).toEqual({
      label: "他人共享",
      tagType: "primary",
    });
  });

  it("公开文献不论谁传的都写「公开」", () => {
    expect(resolveDocumentScope(doc(ME, "public"), ME).label).toBe("本校公开");
    expect(resolveDocumentScope(doc(OTHER, "public"), ME).label).toBe("本校公开");
  });

  it("当前用户未知时不猜归属，退回原始可见范围", () => {
    // auth.user 还没拉到（刷新首帧）时不能把所有 team 文献误标成「组内共管」
    expect(resolveDocumentScope(doc(OTHER, "team"), null).label).toBe("本校成员可见");
    expect(resolveDocumentScope(doc(OTHER, "team"), undefined).label).toBe("本校成员可见");
  });

  it("他人私有文献（后端不下发）不写「仅自己」——那是对别人的文献说假话", () => {
    expect(resolveDocumentScope(doc(OTHER, "private"), ME)).toEqual({
      label: "仅作者可见",
      tagType: "info",
    });
  });

  it("「他人共享」「仅自己」各自只可能出现在唯一组合上", () => {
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
    expect(cases.filter((d) => labelOf(d) === "他人共享")).toEqual([doc(OTHER, "team")]);
  });

  it("标签里不许出现「团队」「组内」——系统没有课题组这个概念", () => {
    // A4 的核心事实：`is_visible` 判的是 `role == "member"`，不是"同组"。
    // 一旦有人把词改回去（或新写一处），这条会红 —— 它守的不是文案风格，
    // 是**对隐私范围的描述必须与实现一致**。
    const all = [
      doc(ME, "private"),
      doc(ME, "team"),
      doc(ME, "public"),
      doc(OTHER, "private"),
      doc(OTHER, "team"),
      doc(OTHER, "public"),
    ].map((d) => resolveDocumentScope(d, ME).label);

    for (const label of all) {
      expect(label).not.toContain("团队");
      expect(label).not.toContain("组内");
    }
  });
});
