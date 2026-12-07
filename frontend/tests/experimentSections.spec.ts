import { describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";

import ExperimentSections from "@/components/ExperimentSections.vue";
import type { ExperimentSection } from "@/api/experiments";
import {
  SECTION_TABS,
  SECTIONS_TEMPLATES,
  applyTemplate,
  isSystemType,
  isTabEmpty,
  newSection,
  sectionsForSave,
  sectionsOfTab,
  hasContent,
  hasAnyContent,
} from "@/utils/experimentSections";

/**
 * 结构化区块（B5-20）。
 *
 * ## 这一层要守的是什么
 *
 * 三个「看着正常但坏了」的错法：
 *
 * 1. **空表头/空行被保存时丢掉** —— 模板套出来是空的，一保存就在界面上消失，
 *    用户以为「模板没生效」；点「＋行」加的行也会立刻不见。
 * 2. **表格行与表头不等长** —— 渲染时最后几列错位，数据本身看着没问题。
 * 3. **系统块被存成内容副本** —— `metrics` 已有三个消费方，副本会出现两个真相。
 */

function text(title: string, body = "", tab: "overview" | "process" = "overview"): ExperimentSection {
  return { id: title, tab, title, type: "text", content: { text: body, columns: [], rows: [] } };
}

function table(title: string, columns: string[], rows: string[][] = []): ExperimentSection {
  return { id: title, tab: "process", title, type: "table", content: { text: "", columns, rows } };
}

describe("SECTION_TABS", () => {
  it("四个分页顺序固定：概览 / 过程 / 结果 / 附件", () => {
    expect(SECTION_TABS.map((item) => item.key)).toEqual([
      "overview",
      "process",
      "results",
      "files",
    ]);
  });

  it("每页都有空态提示（不是只写「暂无」）", () => {
    for (const tab of SECTION_TABS) {
      expect(tab.empty.length).toBeGreaterThan(10);
    }
  });
});

describe("isSystemType", () => {
  it("metrics / files 是系统块", () => {
    expect(isSystemType("metrics")).toBe(true);
    expect(isSystemType("files")).toBe(true);
    expect(isSystemType("text")).toBe(false);
    expect(isSystemType("table")).toBe(false);
  });
});

describe("sectionsOfTab / isTabEmpty", () => {
  it("按分页过滤且保持顺序", () => {
    const list = [text("甲"), text("乙", "", "process"), text("丙")];
    expect(sectionsOfTab(list, "overview").map((s) => s.title)).toEqual(["甲", "丙"]);
    expect(sectionsOfTab(list, "files")).toEqual([]);
  });

  it("null / undefined 当空处理", () => {
    expect(sectionsOfTab(null, "overview")).toEqual([]);
    expect(isTabEmpty(undefined, "files")).toBe(true);
  });
});

describe("newSection", () => {
  it("新表带一行空行与两列，用户一眼知道往哪填", () => {
    const block = newSection("process", "table");
    expect(block.content.columns).toEqual(["项目", "值"]);
    expect(block.content.rows).toEqual([["", ""]]);
  });

  it("新块自带 id（v-for key 不能为空）", () => {
    expect(newSection("overview", "text").id).not.toBe("");
  });

  it("文本块正文为空（不预填假内容）", () => {
    expect(newSection("overview", "text").content.text).toBe("");
  });
});

describe("hasContent / hasAnyContent", () => {
  it("文本块看正文，不看标题", () => {
    expect(hasContent(text("目的"))).toBe(false);
    expect(hasContent(text("目的", "写点什么"))).toBe(true);
  });

  it("数据表只要表头就留着 —— 表头是用户设计的结构", () => {
    expect(hasContent(table("参数", ["参数", "设定"]))).toBe(true);
    expect(hasContent(table("空", []))).toBe(false);
  });

  it("系统块永远保留（它代表「这页有指标区」这个结构）", () => {
    const block: ExperimentSection = {
      id: "m",
      tab: "results",
      title: "实测指标",
      type: "metrics",
      content: { text: "", columns: [], rows: [] },
    };
    expect(hasContent(block)).toBe(true);
    // 但它不算「用户写过内容」（换模板的确认不该被它触发）
    expect(hasAnyContent([block])).toBe(false);
  });

  it("只有空表头的模板不算用户内容（再套一次不该弹确认）", () => {
    for (const tpl of SECTIONS_TEMPLATES) {
      expect(hasAnyContent(tpl.build()), tpl.key).toBe(false);
    }
  });
});

describe("sectionsForSave", () => {
  it("短行补齐到表头长度（否则渲染时最后几列错位）", () => {
    const out = sectionsForSave([table("t", ["a", "b", "c"], [["1"]])]);
    expect(out[0].content.rows).toEqual([["1", "", ""]]);
  });

  it("长行裁到表头长度", () => {
    const out = sectionsForSave([table("t", ["a", "b"], [["1", "2", "3"]])]);
    expect(out[0].content.rows).toEqual([["1", "2"]]);
  });

  it("**空行不丢**（点＋行后立刻消失是最糟的反馈）", () => {
    const out = sectionsForSave([table("t", ["a", "b"], [["", ""], ["1", ""]])]);
    expect(out[0].content.rows).toHaveLength(2);
  });

  it("**空文本块不丢**（模板套出来就是空的）", () => {
    const out = sectionsForSave([text("目的")]);
    expect(out).toHaveLength(1);
  });

  it("去掉单元格首尾空白", () => {
    const out = sectionsForSave([table("t", [" a "], [[" 1 "]])]);
    expect(out[0].content.columns).toEqual(["a"]);
    expect(out[0].content.rows).toEqual([["1"]]);
  });

  it("系统块原样穿过", () => {
    const system: ExperimentSection = {
      id: "f",
      tab: "files",
      title: "文件",
      type: "files",
      content: { text: "", columns: [], rows: [] },
    };
    expect(sectionsForSave([system])[0]).toEqual(system);
  });
});

describe("SECTIONS_TEMPLATES", () => {
  it("三套模板，key 唯一", () => {
    expect(SECTIONS_TEMPLATES).toHaveLength(3);
    expect(new Set(SECTIONS_TEMPLATES.map((t) => t.key)).size).toBe(3);
  });

  it("每套都覆盖四个分页（否则某一页空着没人知道该写什么）", () => {
    for (const tpl of SECTIONS_TEMPLATES) {
      const tabs = new Set(tpl.build().map((s) => s.tab));
      expect([...tabs].sort(), tpl.key).toEqual(["files", "overview", "process", "results"]);
    }
  });

  it("每套都含 metrics 与 files 系统块，且各一个", () => {
    for (const tpl of SECTIONS_TEMPLATES) {
      const blocks = tpl.build();
      expect(blocks.filter((s) => s.type === "metrics"), tpl.key).toHaveLength(1);
      expect(blocks.filter((s) => s.type === "files"), tpl.key).toHaveLength(1);
    }
  });

  it("文本块正文全部为空（不预填假内容，否则会真落库）", () => {
    for (const tpl of SECTIONS_TEMPLATES) {
      for (const block of tpl.build()) {
        if (block.type === "text") {
          expect(block.content.text, `${tpl.key}/${block.title}`).toBe("");
        }
      }
    }
  });

  it("数据表都有表头，且至少一行空行（只有表头时不知道往哪写）", () => {
    for (const tpl of SECTIONS_TEMPLATES) {
      for (const block of tpl.build()) {
        if (block.type === "table") {
          expect(block.content.columns.length, `${tpl.key}/${block.title}`).toBeGreaterThan(1);
          expect(block.content.rows.length, `${tpl.key}/${block.title}`).toBeGreaterThan(0);
        }
      }
    }
  });

  it("id 互不相同（同一次套用里不能撞）", () => {
    for (const tpl of SECTIONS_TEMPLATES) {
      const ids = tpl.build().map((s) => s.id);
      expect(new Set(ids).size, tpl.key).toBe(ids.length);
    }
  });

  it("applyTemplate 认 key，未知 key 给空数组", () => {
    expect(applyTemplate("material")).toHaveLength(7);
    expect(applyTemplate("nope")).toEqual([]);
  });
});

describe("ExperimentSections 组件", () => {
  const STUBS = {
    "el-button": { props: ["disabled"], template: '<button :disabled="disabled"><slot /></button>' },
  } as const;

  function mountBlock(sections: ExperimentSection[], tab: "overview" | "process" | "results" | "files" = "overview") {
    return mount(ExperimentSections, {
      props: {
        sections,
        tab,
        metrics: [],
        figures: [],
        attachments: [],
        busy: false,
      },
      global: { stubs: STUBS },
    });
  }

  it("空分页显示该页的「该放什么」，不是一句「暂无」", () => {
    const wrapper = mountBlock([], "overview");
    expect(wrapper.find(".secs__empty").text()).toContain("目的");
  });

  it("文本块输入后 emit save（整份）", async () => {
    const wrapper = mountBlock([text("目的")]);
    const area = wrapper.find(".blk__text");
    await area.setValue("验证致密度");
    await area.trigger("change");
    const saved = wrapper.emitted("save")?.[0]?.[0] as ExperimentSection[];
    expect(saved[0].content.text).toBe("验证致密度");
  });

  it("表格加行后 emit save 且行数 +1", async () => {
    const wrapper = mountBlock([table("参数", ["a", "b"], [["1", "2"]])], "process");
    const addRow = wrapper.findAll(".blk__tools button")[0];
    await addRow.trigger("click");
    const saved = wrapper.emitted("save")?.[0]?.[0] as ExperimentSection[];
    expect(saved[0].content.rows).toHaveLength(2);
  });

  it("表格加列后每行同步长一列（否则渲染错位）", async () => {
    const wrapper = mountBlock([table("参数", ["a"], [["1"]])], "process");
    const addCol = wrapper.findAll(".blk__tools button")[1];
    await addCol.trigger("click");
    const saved = wrapper.emitted("save")?.[0]?.[0] as ExperimentSection[];
    expect(saved[0].content.columns).toHaveLength(2);
    expect(saved[0].content.rows[0]).toHaveLength(2);
  });

  it("系统块没有删除按钮（内容是记录本身，删了会让人以为指标没了）", () => {
    const system: ExperimentSection = {
      id: "m",
      tab: "results",
      title: "实测指标",
      type: "metrics",
      content: { text: "", columns: [], rows: [] },
    };
    const wrapper = mountBlock([system], "results");
    expect(wrapper.find(".blk__del").exists()).toBe(false);
  });

  it("系统块空着时说清去哪填", () => {
    const system: ExperimentSection = {
      id: "m",
      tab: "results",
      title: "实测指标",
      type: "metrics",
      content: { text: "", columns: [], rows: [] },
    };
    const wrapper = mountBlock([system], "results");
    expect(wrapper.find(".blk__hint").text()).toContain("编辑指标");
  });

  it("附件页签没有「加区块」按钮（那里只有文件系统块）", () => {
    const wrapper = mountBlock([], "files");
    expect(wrapper.find(".secs__add").exists()).toBe(false);
  });

  it("**没套模板时附件页也有上传入口**（B5-21 实测缺陷）", () => {
    // 这是本项目最典型的缺陷形态：能力真实、后端 20/20 通过，
    // 但前端因为没有 sections 而整块不渲染 —— 用户以为功能没做。
    const wrapper = mountBlock([], "files");
    expect(wrapper.find(".blk").exists()).toBe(true);
    expect(wrapper.text()).toContain("上传附件");
  });

  it("没套模板时结果页有「实测指标」兜底块", () => {
    const wrapper = mountBlock([], "results");
    expect(wrapper.text()).toContain("实测指标");
    expect(wrapper.text()).toContain("填指标");
  });

  it("兜底块不能改标题、不能删（它不是用户的区块）", () => {
    const wrapper = mountBlock([], "files");
    expect(wrapper.find(".blk__title").attributes("disabled")).toBeDefined();
    expect(wrapper.find(".blk__del").exists()).toBe(false);
  });

  it("已有真实区块时不再兜底（否则同一页会出现两个指标区）", () => {
    const system: ExperimentSection = {
      id: "m1",
      tab: "results",
      title: "我自己的指标区",
      type: "metrics",
      content: { text: "", columns: [], rows: [] },
    };
    const wrapper = mountBlock([system], "results");
    expect(wrapper.findAll(".blk")).toHaveLength(1);
    expect((wrapper.find(".blk__title").element as HTMLInputElement).value).toBe("我自己的指标区");
  });

  it("busy 时输入与删除都禁用", () => {
    const wrapper = mount(ExperimentSections, {
      props: {
        sections: [text("目的")],
        tab: "overview",
        metrics: [],
        figures: [],
        attachments: [],
        busy: true,
      },
      global: { stubs: STUBS },
    });
    expect(wrapper.find(".blk__text").attributes("disabled")).toBeDefined();
    expect(wrapper.find(".blk__del").attributes("disabled")).toBeDefined();
  });
});
