/**
 * 研究空白候选的展示工具（P5，2026-12-16）+ 实体类型中文标签。
 *
 * 钉住：统计文案在「截断了 / 没截断 / 0 条」三种情况下的说法；
 * 空态区分「没图谱」与「筛不出来」；实体类型标签不因漏配显示空白。
 */

import { describe, expect, it } from "vitest";

import { ENTITY_TYPE_LABELS, entityTypeLabel } from "@/constants/entityTypes";
import { emptyHint, gapsStatLine, pairLabel } from "@/utils/gaps";

describe("gapsStatLine", () => {
  const base = {
    entity_total: 1011,
    relation_total: 427,
    min_common: 2,
    total_candidates: 27,
    candidates: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
  };

  it("截断时说「下面是前 N 组」", () => {
    expect(gapsStatLine(base)).toBe(
      "图谱 1011 个实体 / 427 条关系 · 满足「共同邻居 ≥ 2」的候选 27 组，下面是前 10 组",
    );
  });

  it("没截断（候选数 == 列出的）不说「前 N 组」", () => {
    const line = gapsStatLine({ ...base, total_candidates: 10 });
    expect(line).toBe("图谱 1011 个实体 / 427 条关系 · 满足「共同邻居 ≥ 2」的候选 10 组");
    expect(line).not.toContain("前 10 组");
  });

  it("0 条候选也能写出（不说「前 0 组」）", () => {
    const line = gapsStatLine({ ...base, total_candidates: 0, candidates: [] });
    expect(line).toContain("候选 0 组");
    expect(line).not.toContain("下面是前");
  });
});

describe("emptyHint", () => {
  it("没建过图谱（0 条关系）与筛不出来是两句话", () => {
    expect(emptyHint(0)).toContain("还没有关系");
    expect(emptyHint(427)).toContain("调到 1 个");
    expect(emptyHint(0)).not.toBe(emptyHint(427));
  });
});

describe("pairLabel", () => {
  it("A × B", () => {
    expect(pairLabel({ name: "数字化转型" }, { name: "融资约束" })).toBe("数字化转型 × 融资约束");
  });
});

describe("entityTypeLabel", () => {
  it("三套本体都有中文名", () => {
    expect(entityTypeLabel("material")).toBe("材料");
    expect(entityTypeLabel("factor")).toBe("影响因素");
    expect(entityTypeLabel("mechanism")).toBe("机制");
  });

  it("没配的类型原样返回（不显示空白）", () => {
    expect(entityTypeLabel("some_new_type")).toBe("some_new_type");
    expect(entityTypeLabel("")).toBe("");
  });

  it("三套本体的关键值都在表里（漏配会显示英文 id）", () => {
    for (const key of ["material", "process", "parameter", "defect", "policy", "method", "metric", "data"]) {
      expect(ENTITY_TYPE_LABELS[key], `缺 ${key}`).toBeTruthy();
    }
  });
});
