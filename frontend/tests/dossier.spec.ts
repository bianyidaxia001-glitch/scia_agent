/**
 * 阅读材料包导出的前端纯逻辑（C3）。
 *
 * 重心是三条"点按钮之前必须判断完"的检查：
 * ① 一篇没选；② 选了但会导出空壳清单（最容易踩）；③ 三项内容全关掉只剩书目。
 *
 * 另外钉住"摘要默认关"这个决定的说明文案 —— 默认值是人最容易质疑的地方，
 * 理由必须写在用户能看到的位置，否则会被当成"漏了摘要"的 bug。
 */
import { describe, expect, it } from "vitest";

import {
  checkExport,
  DEFAULT_DOSSIER_TITLE,
  defaultForm,
  factsFrom,
  formatHint,
  MAX_DOSSIER_DOCUMENTS,
  OPTION_HINTS,
  toPayload,
  type DossierForm,
  type ExportFacts,
} from "@/utils/dossier";

/** 造一组"已知"的事实。默认：知道有摘录、知道没标注。 */
function facts(overrides: Partial<ExportFacts> = {}): ExportFacts {
  return {
    selectedCount: 3,
    abstractsAvailable: 0,
    notesKnown: 2,
    defectsKnown: 0,
    ...overrides,
  };
}

function form(overrides: Partial<DossierForm> = {}): DossierForm {
  return { ...defaultForm(), ...overrides };
}

describe("defaultForm 默认值", () => {
  it("默认 Word：交付场景下 docx 才是「能交出去」的东西", () => {
    expect(defaultForm().format).toBe("docx");
  });

  it("摘要默认关（一篇 500~1500 字，200 篇 30 万字）", () => {
    expect(defaultForm().includeAbstracts).toBe(false);
  });

  it("摘录与标注默认开：这两样才是「我读过」的证据", () => {
    const d = defaultForm();
    expect(d.includeNotes).toBe(true);
    expect(d.includeDefects).toBe(true);
  });
});

describe("checkExport 预检", () => {
  it("一篇没选：不能导", () => {
    const check = checkExport(facts({ selectedCount: 0, notesKnown: 0 }), form());
    expect(check.ok).toBe(false);
    expect(check.reason).toContain("勾选");
  });

  it("超过 200 篇：不能导，且说清上限与当前数量", () => {
    const check = checkExport(facts({ selectedCount: MAX_DOSSIER_DOCUMENTS + 1 }), form());
    expect(check.ok).toBe(false);
    expect(check.reason).toContain(String(MAX_DOSSIER_DOCUMENTS));
    expect(check.reason).toContain(String(MAX_DOSSIER_DOCUMENTS + 1));
  });

  it("刚好 200 篇可以导（边界不差一）", () => {
    expect(checkExport(facts({ selectedCount: MAX_DOSSIER_DOCUMENTS }), form()).ok).toBe(true);
  });

  it("三项内容全关掉：不能导（只剩书目，那不是「材料包」）", () => {
    const check = checkExport(
      facts(),
      form({ includeNotes: false, includeDefects: false, includeAbstracts: false }),
    );
    expect(check.ok).toBe(false);
    expect(check.reason).toContain("至少选一项");
  });

  it("选了文献但没有摘录也没有标注：能导但必须警告", () => {
    const check = checkExport(facts({ selectedCount: 5, notesKnown: 0, defectsKnown: 0 }), form());
    expect(check.ok).toBe(true);
    expect(check.warning).toContain("只有书目");
  });

  it("勾了摘要且确有摘要：算有内容，不警告", () => {
    const check = checkExport(
      facts({ selectedCount: 5, notesKnown: 0, defectsKnown: 0, abstractsAvailable: 5 }),
      form({ includeAbstracts: true }),
    );
    expect(check.ok).toBe(true);
    expect(check.warning).toBe("");
  });

  it("勾了摘要但一篇都没有：仍要警告（勾了不等于有）", () => {
    const check = checkExport(
      facts({ selectedCount: 5, notesKnown: 0, defectsKnown: 0, abstractsAvailable: 0 }),
      form({ includeAbstracts: true }),
    );
    expect(check.ok).toBe(true);
    expect(check.warning).toContain("只有书目");
  });

  it("把摘录关掉后，有摘录也不算内容（警告要跟着开关走）", () => {
    const check = checkExport(facts({ selectedCount: 5, notesKnown: 10, defectsKnown: 0 }), form({ includeNotes: false }));
    expect(check.warning).toContain("只有书目");
  });

  it("关掉标注后，标注也不顶用", () => {
    const check = checkExport(facts({ selectedCount: 5, notesKnown: 0, defectsKnown: 10 }), form({ includeDefects: false }));
    expect(check.warning).toContain("只有书目");
  });

  it("只有标注没有摘录：有内容，不警告", () => {
    expect(checkExport(facts({ selectedCount: 2, notesKnown: 0, defectsKnown: 3 }), form()).warning).toBe("");
  });

  it("所有检查都过时 reason 与 warning 都是空串（调用方据此不显示提示条）", () => {
    const check = checkExport(facts({ selectedCount: 3, notesKnown: 2, defectsKnown: 1 }), form());
    expect(check).toEqual({ ok: true, reason: "", warning: "" });
  });
});

describe("已知 vs 不知道（本文件的核心）", () => {
  it("摘录数不知道时不警告 —— 说谎的预警会训练用户忽略提示", () => {
    const check = checkExport(
      { selectedCount: 3, abstractsAvailable: 0, notesKnown: null, defectsKnown: null },
      form(),
    );
    expect(check.ok).toBe(true);
    expect(check.warning).toBe("");
  });

  it("明确知道是 0 时才警告", () => {
    const check = checkExport(
      { selectedCount: 3, abstractsAvailable: 0, notesKnown: 0, defectsKnown: 0 },
      form(),
    );
    expect(check.warning).toContain("只有书目");
  });

  it("标注知道是 0、摘录不知道：不警告（还有可能是摘录有内容）", () => {
    const check = checkExport(
      { selectedCount: 3, abstractsAvailable: 0, notesKnown: null, defectsKnown: 0 },
      form(),
    );
    expect(check.warning).toBe("");
  });

  it("摘录不知道但用户关掉了摘录：此时只剩标注，而标注明确是 0 → 该警告", () => {
    const check = checkExport(
      { selectedCount: 3, abstractsAvailable: 0, notesKnown: null, defectsKnown: 0 },
      form({ includeNotes: false }),
    );
    expect(check.warning).toContain("只有书目");
  });

  it("factsFrom 把不知道的项标成 null 而不是 0", () => {
    const result = factsFrom([{ abstract: "有摘要" }, { abstract: null }, { abstract: "  " }]);
    expect(result.selectedCount).toBe(3);
    expect(result.abstractsAvailable).toBe(1);
    expect(result.notesKnown).toBeNull();
    expect(result.defectsKnown).toBeNull();
  });

  it("factsFrom 对空列表不崩", () => {
    expect(factsFrom([])).toEqual({
      selectedCount: 0,
      abstractsAvailable: 0,
      notesKnown: null,
      defectsKnown: null,
    });
  });
});

describe("toPayload 表单转请求体", () => {
  it("字段名与后端对齐（蛇形）", () => {
    const payload = toPayload(["a"], form());
    expect(payload.include_abstracts).toBe(false);
    expect(payload.include_notes).toBe(true);
    expect(payload.document_ids).toEqual(["a"]);
  });

  it("document_ids 顺序原样保留 —— 用户勾选顺序就是他心里的顺序", () => {
    const payload = toPayload(["c", "a", "b"], form());
    expect(payload.document_ids).toEqual(["c", "a", "b"]);
  });

  it("标题为空时用默认值，不留空字符串（后端拿它当文件名）", () => {
    expect(toPayload(["a"], form({ title: "   " })).title).toBe(DEFAULT_DOSSIER_TITLE);
  });

  it("标题首尾空白被去掉", () => {
    expect(toPayload(["a"], form({ title: "  我的材料  " })).title).toBe("我的材料");
  });
});

describe("说明文案", () => {
  it("格式说明讲「给谁看」而不只是格式名", () => {
    expect(formatHint("docx")).toContain("交给老师");
    expect(formatHint("markdown")).toContain("笔记软件");
  });

  it("摘要选项的说明写出了为什么默认关", () => {
    expect(OPTION_HINTS.abstracts).toContain("500");
    expect(OPTION_HINTS.abstracts).toContain("大");
  });

  it("摘录选项明确说「别人的不会导出」—— 这是隐私边界，要写在界面上", () => {
    expect(OPTION_HINTS.notes).toContain("别人");
  });

  it("标注选项提到否定与来源（不然用户不知道导出件里为什么写「未见裂纹」）", () => {
    expect(OPTION_HINTS.defects).toContain("否定");
    expect(OPTION_HINTS.defects).toContain("来源");
  });
});
