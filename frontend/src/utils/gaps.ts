/**
 * 研究空白候选的展示工具（P5，2026-12-16）。
 *
 * 纯函数：一行统计文案、实体对写法、空态说明 —— 给单测钉住。
 */

export interface GapStatsLike {
  entity_total: number;
  relation_total: number;
  min_common: number;
  total_candidates: number;
  candidates: ReadonlyArray<unknown>;
}

/** 一行统计：「图谱 N 个实体 / M 条关系 · 满足「共同邻居 ≥ k」的候选 X 组，下面是前 Y 组」。 */
export function gapsStatLine(data: GapStatsLike): string {
  const head = `图谱 ${data.entity_total} 个实体 / ${data.relation_total} 条关系`;
  const mid = `满足「共同邻居 ≥ ${data.min_common}」的候选 ${data.total_candidates} 组`;
  const shown = data.candidates.length;
  if (data.total_candidates > shown && shown > 0) {
    return `${head} · ${mid}，下面是前 ${shown} 组`;
  }
  return `${head} · ${mid}`;
}

/** 实体对写法：「A × B」。 */
export function pairLabel(left: { name: string }, right: { name: string }): string {
  return `${left.name} × ${right.name}`;
}

/**
 * 空态说明：关系表是 0 条（没建过图谱）与「有图但筛不出来」是两回事，说法不同。
 * 不写「暂无数据」—— 那说了等于没说。
 */
export function emptyHint(relationTotal: number): string {
  if (relationTotal === 0) {
    return "图谱里还没有关系 —— 先在「领域知识」页由管理员重建一次图谱";
  }
  return "把「共同邻居 ≥」调到 1 个试试（更多，但噪音也更多）";
}
