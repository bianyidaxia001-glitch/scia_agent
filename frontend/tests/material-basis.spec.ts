/**
 * 「内容取自哪」的文案表（A6）。
 *
 * ## 为什么这些断言值得写
 *
 * 这张表是**用户读到的唯一一句"它读了什么"**，而它出错时不会报错：
 * 少一个 key → 某页 `<MaterialBasis kind>` 渲染成 `undefined…`；
 * 句子拼漏 → 界面上是一句断掉的中文；
 * 混进禁词 → 卖点又变回"替你写"，而这正是问卷否掉的说法
 * （「帮你写论文初稿」25.0%，17 项倒数第三）。
 *
 * 纯字符串逻辑，抽出来比挂在组件上锤更直接。
 */
import { describe, expect, it } from "vitest";

import {
  BANNED_COPY,
  MATERIAL_BASIS,
  materialBasisText,
  type MaterialBasisKey,
} from "@/constants/materialBasis";

const KEYS = Object.keys(MATERIAL_BASIS) as MaterialBasisKey[];

describe("MATERIAL_BASIS", () => {
  it("每个 key 都有取数来源和边界两段，且不是场面话", () => {
    expect(KEYS.length).toBeGreaterThanOrEqual(5);
    for (const key of KEYS) {
      const def = MATERIAL_BASIS[key];
      // basis 太短多半是「你的数据」这种谁都能写的空话
      expect(def.basis.length, `${key}.basis 太短`).toBeGreaterThanOrEqual(8);
      expect(def.bound.length, `${key}.bound 太短`).toBeGreaterThanOrEqual(8);
      expect(def.basis).not.toMatch(/^你的?(数据|材料|内容)$/);
      // 分段句号会拼出「取自X。；Y」这种
      expect(def.basis).not.toMatch(/[。；;]$/);
      expect(def.bound).not.toMatch(/[。；;]$/);
    }
  });

  it("拼出来的整句通顺且只有一个句号收尾", () => {
    for (const key of KEYS) {
      const text = materialBasisText(key);
      expect(text.startsWith("内容取自"), `${key} 开头`).toBe(true);
      expect(text.endsWith("。"), `${key} 结尾`).toBe(true);
      // 只允许末尾一个句号：中间出现句号说明两段被拼成了三句
      expect(text.slice(0, -1).includes("。"), `${key} 中间多出句号`).toBe(false);
      // 分号必须恰好一处（basis 与 bound 的接缝）
      expect(text.split("；").length, `${key} 分号数`).toBe(2);
    }
  });

  it("禁词表非空，且表内文案一个都没踩", () => {
    expect(BANNED_COPY.length).toBeGreaterThan(0);
    for (const key of KEYS) {
      const text = materialBasisText(key);
      for (const word of BANNED_COPY) {
        expect(text.includes(word), `${key} 出现禁词「${word}」`).toBe(false);
      }
    }
  });

  it("禁词表里不能有「生成」「自动」这类中性词本身", () => {
    // 「生成这一章」「参考文献自动生成」都是诚实描述。
    // 禁词一旦退化成单个中性词，脚本就会开始报假红 ——
    // 这个项目已经因为「判据过宽」吃过巡检谎报 13 条的亏。
    for (const word of BANNED_COPY) {
      expect(["生成", "自动", "论文", "写作"], `禁词太宽：${word}`).not.toContain(word);
      expect(word.length, `禁词太短：${word}`).toBeGreaterThanOrEqual(4);
    }
  });

  it("每一条都明确把判断权交回用户", () => {
    // 「由你」「你判断」这类短语是这一整套文案的目的：
    // 问卷里他们要的是被帮着想清楚，不是被代写。
    for (const key of KEYS) {
      expect(MATERIAL_BASIS[key].bound, `${key} 没有把判断权交回去`).toMatch(
        /由你|你判断|你定/,
      );
    }
  });
});
