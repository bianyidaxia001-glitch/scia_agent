/**
 * 研究方案「四维评分」的可读化（I3-2，2026-12-20）。
 *
 * ## 为什么要有这一层
 *
 * 后端每条方案都存了 `score_reason`（四维各自的原始依据：重合率、检查项、
 * 命中关键词、违规词），但以前页面上只在详情里 `JSON.stringify` 成一段 1100 字的
 * 原样 JSON —— 用户看不懂，等于「评分不可解释」。
 *
 * 这里把那份 JSON 翻译成四行「人话」：
 * - **扣分**：这一维为什么没拿满分（与哪个片段重合了多少 / 哪条检查没过 / 没命中关键词）
 * - **达标**：通过了什么
 * - **说明**：口径（如「仅筛查明显违规表述，不替代人工合规审查」）
 *
 * ## 为什么抽成纯函数
 *
 * 三个地方要读到同一套解释：卡片折叠态只数「有几处扣分」、卡片展开态列明细、
 * 详情抽屉替换原来的 `<pre>`。三处各写一遍必然漂移（卡片说 2 处、展开只有 1 行）。
 * 而且 `score_reason` 是 `dict[str, Any]`（模型/历史数据可能缺字段、类型不对），
 * 这里对每个字段都做类型守卫，坏数据不抛错、不胡说。
 */

import { IDEA_SCORE_LABELS } from "@/constants/labels";
import type { Idea, IdeaScoreReason } from "@/types/api";
import { pct } from "@/utils/ideaScore";

export type ScoreKey = "novelty" | "feasibility" | "impact" | "compliance";

/** 固定顺序：与详情雷达图、进度条、`ideaScore.ts` 的口径一致。 */
export const SCORE_KEYS: readonly ScoreKey[] = [
  "novelty",
  "feasibility",
  "impact",
  "compliance",
] as const;

/** 一维的可读解释。 */
export interface DimensionReason {
  key: ScoreKey;
  label: string;
  /** 0–1 的分数（`score_reason` 里有就用它，没有回退到 `idea.score_*`）。 */
  score: number;
  /** 权重（来自 `reason.weights`，拿不到为 null）。 */
  weight: number | null;
  /** 扣分原因（这一维没拿满分的原因）。 */
  deductions: string[];
  /** 达标 / 满分项。 */
  passes: string[];
  /** 口径说明。 */
  notes: string[];
}

/** 由 `buildScoreReason` 产出的四维可读视图。 */
export interface ScoreReasonView {
  dimensions: DimensionReason[];
  /** 扣分项总条数（卡片角标「N 处扣分」）。 */
  deductionCount: number;
  /** 加权算式，如「新颖性 90% × 30% + 可行性 100% × 30% + …」；没权重为 null。 */
  formula: string | null;
  /** 模型自评（`reason.llm_self_score`，仅对照，不计入综合分）。 */
  llmSelf: { key: ScoreKey; label: string; value: number }[];
}

type Rec = Record<string, unknown>;

function asRecord(value: unknown): Rec | null {
  if (value === null || typeof value !== "object" || Array.isArray(value)) return null;
  return value as Rec;
}

function toNum(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function toStringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is string => typeof item === "string" && item.trim() !== "");
}

function toText(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

/** `checks` 是 `{ 检查项: true/false }`；不是对象或空对象都当「没有检查项」。 */
function toCheckList(value: unknown): Array<[string, boolean]> | null {
  const rec = asRecord(value);
  if (rec === null) return null;
  const out: Array<[string, boolean]> = [];
  for (const [name, ok] of Object.entries(rec)) {
    if (typeof ok === "boolean") out.push([name, ok]);
  }
  return out.length > 0 ? out : null;
}

function fallbackScore(idea: Idea, key: ScoreKey): number {
  switch (key) {
    case "novelty":
      return idea.score_novelty;
    case "feasibility":
      return idea.score_feasibility;
    case "impact":
      return idea.score_impact;
    case "compliance":
      return idea.score_compliance;
  }
}

/** 权重的显示：0.3 → 30%；0.333 → 33.3%（不会出现 33.300000001%）。 */
export function weightPct(weight: number): string {
  const v = Math.round(weight * 1000) / 10;
  return `${Number.isInteger(v) ? v : v.toFixed(1)}%`;
}

/** 一格四维分数（卡片上的横条用；永远 4 行、固定顺序）。 */
export function dimensionScores(idea: Idea): { key: ScoreKey; label: string; value: number }[] {
  return SCORE_KEYS.map((key) => ({
    key,
    label: IDEA_SCORE_LABELS[key] ?? key,
    value: fallbackScore(idea, key),
  }));
}

/**
 * 把一条方案的 `score_reason` 翻成四维可读解释。
 *
 * `score_reason` 为空（旧数据 / 生成失败）返回 `null` —— 调用方显示「没有评分明细」，
 * 而不是编一份满分或零分的解释。
 */
export function buildScoreReason(idea: Idea): ScoreReasonView | null {
  const reason: IdeaScoreReason | null | undefined = idea.score_reason;
  const root = asRecord(reason);
  if (root === null) return null;

  const weights = asRecord(root.weights) ?? {};
  const dimensions: DimensionReason[] = [];

  for (const key of SCORE_KEYS) {
    const label = IDEA_SCORE_LABELS[key] ?? key;
    const block = asRecord(root[key]);
    const score = block !== null ? (toNum(block.score) ?? fallbackScore(idea, key)) : fallbackScore(idea, key);
    const weight = toNum(weights[key]);
    const deductions: string[] = [];
    const passes: string[] = [];
    const notes: string[] = [];

    if (block === null) {
      // 旧数据没写这一维的明细：只在没满分时说「没记录」，不编造扣分项
      if (score < 1) deductions.push(`${label} ${pct(score)}（没有记录明细）`);
    } else if (key === "novelty") {
      const overlap = toNum(block.max_overlap);
      const similar = toText(block.most_similar_block);
      const note = toText(block.note);
      if (overlap !== null) {
        if (overlap > 0) {
          const who = similar !== "" ? ` ${similar} ` : "";
          deductions.push(`与最相似片段${who}关键词重合 ${pct(overlap)}`);
        } else {
          passes.push(similar !== "" ? `与最相似片段 ${similar} 无关键词重合` : "与库内片段无关键词重合");
        }
      }
      if (note !== "") notes.push(note);
    } else if (key === "feasibility") {
      const checks = toCheckList(block.checks);
      if (checks !== null) {
        for (const [name, ok] of checks) {
          if (ok) passes.push(name);
          else deductions.push(`未通过：${name}`);
        }
      }
    } else if (key === "impact") {
      const matched = toStringList(block.matched_keywords);
      if (score < 1) {
        if (matched.length === 0) {
          deductions.push("未命中领域关键词（影响面 0%）");
        } else {
          deductions.push(
            `只命中 ${matched.length} 个领域关键词：${matched.join("、")} → 影响面 ${pct(score)}`,
          );
        }
      } else if (matched.length > 0) {
        passes.push(`命中领域关键词 ${matched.length} 个：${matched.join("、")}`);
      } else {
        passes.push("影响面满分");
      }
    } else {
      // compliance
      const hits = toStringList(block.hit_terms);
      if (hits.length > 0) deductions.push(`命中违规表述：${hits.join("、")}`);
      else passes.push("未命中违规表述");
      const note = toText(block.note);
      if (note !== "") notes.push(note);
    }

    // 兜底：分数不满但明细里一条扣分都没写（数据不一致 / 字段缺失）——
    // 不能让卡片显示「89% 且没有扣分」，那是骗人。
    if (score < 1 && deductions.length === 0) {
      deductions.push(`${label} ${pct(score)}（明细未记录具体扣分项）`);
    }

    dimensions.push({ key, label, score, weight, deductions, passes, notes });
  }

  const deductionCount = dimensions.reduce((sum, d) => sum + d.deductions.length, 0);

  const allWeighted = dimensions.every((d) => d.weight !== null);
  const formula = allWeighted
    ? dimensions.map((d) => `${d.label} ${pct(d.score)} × ${weightPct(d.weight as number)}`).join(" + ")
    : null;

  const selfRec = asRecord(root.llm_self_score);
  const llmSelf: ScoreReasonView["llmSelf"] = [];
  if (selfRec !== null) {
    for (const key of SCORE_KEYS) {
      const value = toNum(selfRec[key]);
      if (value !== null) {
        llmSelf.push({ key, label: IDEA_SCORE_LABELS[key] ?? key, value });
      }
    }
  }

  return { dimensions, deductionCount, formula, llmSelf };
}

/** 扣分项条数（`view` 为 null 时 0）—— 卡片角标用。 */
export function deductionCount(view: ScoreReasonView | null): number {
  return view === null ? 0 : view.deductionCount;
}
