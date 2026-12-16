/**
 * 图谱实体类型的中文标签（三套本体并存）。
 *
 * 2026-12-16 从 `components/domain/DomainGraphTab.vue` 抽出来：
 * 「研究空白」面板（`GapPanel.vue`）也要显示实体类型，两处各写一份必然会漏配一个。
 *
 * **三套**本体：材料（material…property_value）+ 金融（policy…method）
 * + 通用（research_object…factor，B9-9 起）。
 *
 * 金融那套按「制度 → 市场 → 主体 → 结果，机制与理论做解释层」设计，
 * 所以标签用研究范式里的叫法，不用泛泛的「实体类型」。
 *
 * 通用那套刻意用**研究论文的骨架**命名（研究对象/方法/数据/结论/指标/影响因素）——
 * 它对任何学科都成立，所以标签要足够抽象，不能带学科色彩。
 *
 * 漏加映射不会报错，只是界面显示英文 id（如 research_object）——
 * 看起来像「没翻译」，实际上是漏配。
 */
export const ENTITY_TYPE_LABELS: Record<string, string> = {
  material: "材料",
  process: "工艺",
  parameter: "工艺参数",
  parameter_value: "参数取值",
  defect: "缺陷",
  property: "性能",
  property_value: "性能取值",
  policy: "制度/政策",
  market: "市场",
  subject: "主体",
  outcome: "结果变量",
  mechanism: "机制",
  theory: "理论",
  method: "方法",
  // ---- 通用本体（任何学科）
  research_object: "研究对象",
  data: "数据",
  finding: "结论",
  metric: "指标",
  factor: "影响因素",
};

/** 取中文标签；没配的返回原 id（不显示空白）。 */
export function entityTypeLabel(entityType: string): string {
  return ENTITY_TYPE_LABELS[entityType] ?? entityType;
}
