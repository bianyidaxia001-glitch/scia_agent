/**
 * 全局研究助理的展示工具（P8，2026-12-16）。
 *
 * 纯函数：结果卡上的中文标签、路由方式的说法、「有没有产出链接」的判断 ——
 * 这些字面值都给单测钉住，别散在模板里。
 */

import type { AssistantAnswer, AssistantOutcome } from "@/api/assistant";

/** 5 种卡的类别 → 中文（标题旁的小标签）。 */
export const OUTCOME_LABELS: Record<string, string> = {
  search: "检索",
  qa: "问答",
  review: "综述",
  failed: "执行失败",
  unsupported: "未执行",
};

/** 卡的类别中文；未知值原样返回（不显示空白）。 */
export function outcomeLabel(kind: string): string {
  return OUTCOME_LABELS[kind] ?? kind;
}

/** 路由方式：用了模型就写「模型路由」，否则「规则路由」（与后端 route_model 同口径）。 */
export function routeSourceLabel(routeModel: string | null): string {
  return routeModel === null || routeModel === "" ? "规则路由" : `模型路由 · ${routeModel}`;
}

/**
 * 这张卡是「真做了事」还是「只指了路」。
 * 模板里按这个决定是否给「再问一句」之类的高亮，不直接比较 kind 字符串。
 */
export function isProduced(outcome: AssistantOutcome): boolean {
  return outcome.kind === "search" || outcome.kind === "qa" || outcome.kind === "review";
}

/** 卡底那行「它做了什么」的小结：搜到几条 / 引了几条 / 生成 / 失败原因。 */
export function outcomeFootnote(answer: AssistantAnswer): string {
  const { outcome, executed, run_status } = answer;
  if (!executed) {
    return "这条路由第一版不执行，只给去向";
  }
  if (run_status !== "succeeded") {
    return "执行没有成功";
  }
  if (outcome.kind === "search") {
    // 用 total（命中总数）而不是 items.length（最多列 8 条）—— 两个数混用会少报
    const shown = outcome.items.length;
    return outcome.total > shown
      ? `命中 ${outcome.total} 条，列出前 ${shown} 条`
      : `命中 ${outcome.total} 条`;
  }
  if (outcome.kind === "qa") {
    return outcome.items.length > 0 ? `带 ${outcome.items.length} 条引用` : "没有引用";
  }
  if (outcome.kind === "review") {
    return "综述已生成，可打开详情继续编辑";
  }
  return "";
}

/**
 * 三个「一键示例」。
 *
 * 措辞刻意对着三条规则关键词写（检索 / 什么是 / 综述）—— 未配置模型时走规则路由也能命中；
 * 有模型时这三句也实测过会被判给 search / qa / review（切不可写成「扫描速度如何影响致密度」：
 * 它会被判给领域 Agent —— 那是材料工艺的参数问题，不是「怎么说」的问答）。
 */
export const ASSISTANT_EXAMPLES: ReadonlyArray<{ label: string; task: string }> = [
  { label: "检索：扫描速度与致密度", task: "检索扫描速度与致密度的关系" },
  { label: "问答：什么是监管距离", task: "什么是监管距离" },
  { label: "综述：数字化转型综述", task: "写一篇数字化转型的综述" },
];
