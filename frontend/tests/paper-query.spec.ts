/**
 * 跨页传参（B4-25）：实验 → 论文结果章。
 *
 * ## 为什么这组要测
 *
 * 这条链路的三段全是「翻译」，而翻译错了都不报错：
 *
 * 1. 实验记录 → URL query（`paperResultHint`）：指标拼错格式，论文页
 *    看到的是一段读不通的话，用户会整条删掉，等于没带；
 * 2. URL query → 生成提示（`buildSectionInstruction`）：漏掉「不要编造数值」
 *    这句，模型会顺手编几个数；
 * 3. query 的 section → 具体章节（`pickSectionByKind`）：匹配不上时若回落
 *    第一章，用户在以为是结果章的位置写引言。
 */
import { describe, expect, it } from "vitest";

import type { MetricItem } from "@/api/experiments";
import type { PaperSection } from "@/types/research";
import { paperResultHint } from "@/utils/experiment";
import { buildSectionInstruction, pickSectionByKind } from "@/utils/paperQuery";

function metric(name: string, value: number | string, unit: string | null = null): MetricItem {
  return { name, value, unit };
}

/** 造一个只带 `pickSectionByKind` 会读的字段的章节。 */
function section(kind: string, title: string): PaperSection {
  return { id: `id-${kind}`, section_kind: kind, title } as PaperSection;
}

describe("paperResultHint（实验记录 → URL）", () => {
  it("带标题与最多 4 个指标", () => {
    const hint = paperResultHint({
      title: "SLM 致密度实验",
      metrics: [
        metric("致密度", 99.2, "%"),
        metric("孔隙率", 0.8, "%"),
        metric("激光功率", 280, "W"),
        metric("扫描速度", 800, "mm/s"),
        metric("第五个不该出现", 1),
      ],
    });
    expect(hint.from).toBe("SLM 致密度实验");
    expect(hint.metrics).toBe("致密度 99.2 %；孔隙率 0.8 %；激光功率 280 W；扫描速度 800 mm/s");
    expect(hint.metrics).not.toContain("第五个");
  });

  it("**超长标题会截断**（它要进 URL，且界面上已显示过一次）", () => {
    const long = "很长的实验记录标题".repeat(12);
    const hint = paperResultHint({ title: long, metrics: [] });
    expect(hint.from.length).toBeLessThanOrEqual(61); // 60 + 省略号
    expect(hint.from.endsWith("…")).toBe(true);
  });

  it("空标题 → 空串（调用方据此不写 from 键）", () => {
    expect(paperResultHint({ title: "   ", metrics: [] }).from).toBe("");
    expect(paperResultHint({}).from).toBe("");
  });

  it("没有指标 → 空串，不留下多余的分号", () => {
    const hint = paperResultHint({ title: "甲", metrics: [] });
    expect(hint.metrics).toBe("");
    expect(hint.metrics).not.toContain("；");
  });

  it("文本型指标原样保留（用户可能填「未测」）", () => {
    const hint = paperResultHint({ title: "甲", metrics: [metric("备注", "未测")] });
    expect(hint.metrics).toBe("备注 未测");
  });

  it("指标名为空时不拼出「 320 W」这种开头就是空格的串", () => {
    const hint = paperResultHint({ title: "甲", metrics: [metric("", 320, "W")] });
    expect(hint.metrics).toBe("320 W");
  });
});

describe("buildSectionInstruction（URL → 生成提示）", () => {
  it("标题与指标都有：三段齐全", () => {
    const text = buildSectionInstruction("SLM 致密度实验", "致密度 99.2 %");
    expect(text).toContain("取材于实验记录《SLM 致密度实验》");
    expect(text).toContain("已有的对比结果：致密度 99.2 %");
    expect(text).toContain("不要编造未给出的数值");
  });

  it("**只有标题也要给提示**（比什么都不带更聚焦）", () => {
    const text = buildSectionInstruction("甲", "");
    expect(text).toContain("取材于实验记录《甲》");
    expect(text).not.toContain("已有的对比结果");
    expect(text).toContain("不要编造未给出的数值");
  });

  it("两个都空 → 空串（调用方据此不显示提示行）", () => {
    expect(buildSectionInstruction("", "")).toBe("");
    expect(buildSectionInstruction("   ", "  ")).toBe("");
  });

  it("「不要编造」这句必须始终在（它是防止模型编数唯一的话）", () => {
    expect(buildSectionInstruction("甲", "")).toContain("不要编造");
    expect(buildSectionInstruction("", "x 1").valueOf()).toContain("不要编造");
    expect(buildSectionInstruction("甲", "x 1")).toContain("不要编造");
  });
});

describe("pickSectionByKind（query → 章节）", () => {
  const sections = [section("abstract", "摘要"), section("results", "3. 结果"), section("other", "自定义")];

  it("按 section_kind 命中", () => {
    expect(pickSectionByKind(sections, "results")?.title).toBe("3. 结果");
  });

  it("**标题被用户改过也能命中**（这正是不用 title 匹配的原因）", () => {
    const renamed = [section("results", "3. 实验结果与分析")];
    expect(pickSectionByKind(renamed, "results")?.title).toBe("3. 实验结果与分析");
  });

  it("**匹配不上返回 null，不回落第一章**", () => {
    // 回落会让用户以为切到了结果章，实际在写引言
    expect(pickSectionByKind(sections, "discussion")).toBeNull();
  });

  it("kind 为空串 / 空白 → null", () => {
    expect(pickSectionByKind(sections, "")).toBeNull();
    expect(pickSectionByKind(sections, "  ")).toBeNull();
  });

  it("空章节列表 → null（没草稿时不该崩）", () => {
    expect(pickSectionByKind([], "results")).toBeNull();
  });
});
