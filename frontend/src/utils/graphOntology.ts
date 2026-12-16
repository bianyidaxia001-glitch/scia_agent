/**
 * 默认选哪个本体（N1-1，2026-12-16）。
 *
 * ## 为什么从「写死主语料本体」改成「按数据挑」
 *
 * 上一版规则是「优先 `corporate_finance`，其次第一个非兜底本体」——
 * 写它的时候语料是金融，规则没错。但库里 1011 个实体 / 427 条关系重抽之后：
 *
 * | 本体 | 它认的类型在库里有多少实体 |
 * |---|---:|
 * | additive | 16 |
 * | corporate_finance | 149（且全是 `method` 一种类型） |
 * | generic | 1011 |
 *
 * 于是打开 `/graph` 默认选 `corporate_finance` → 子图 80 节点 / 12 条边 /
 * 60 个孤立点，画布上只剩 1–2 个点、0 个标签。页头读数却写着「实体 1011」。
 *
 * 规则换成：**节点数最多的本体优先**（按 `/domain/graph/stats` 的
 * `entities_by_type` 算，不额外请求子图）；并列时偏好 `PREFERRED_DEFAULT`，
 * 再其次非兜底本体。取不到 stats 时退回旧规则。
 *
 * 这样换语料不用再改代码 —— 数据分布决定默认值。
 */

export interface OntologyLike {
  id: string;
  isFallback?: boolean;
  types: ReadonlyArray<{ id: string }>;
}

/** 并列时的偏好（不是硬性默认）。 */
export const PREFERRED_DEFAULT_ONTOLOGY = "corporate_finance";

/** 某个本体「认识」的实体数：它声明的类型在 stats.entities_by_type 里的和。 */
export function ontologyEntityCount(
  option: OntologyLike,
  entitiesByType: Record<string, number> | null | undefined,
): number {
  if (entitiesByType === null || entitiesByType === undefined) return 0;
  let total = 0;
  for (const type of option.types) total += entitiesByType[type.id] ?? 0;
  return total;
}

/** 旧规则：优先 PREFERRED，其次第一个非兜底，再其次第一个。stats 拿不到时用它。 */
function legacyPick(options: ReadonlyArray<OntologyLike>): string {
  if (options.some((o) => o.id === PREFERRED_DEFAULT_ONTOLOGY)) return PREFERRED_DEFAULT_ONTOLOGY;
  const real = options.find((o) => o.isFallback !== true);
  return real?.id ?? options[0]?.id ?? "";
}

/**
 * 按数据挑默认本体。
 *
 * @param options `/domain/ontology` 的 ontologies[]
 * @param entitiesByType `/domain/graph/stats` 的 entities_by_type（可为 null）
 */
export function pickDefaultOntology(
  options: ReadonlyArray<OntologyLike>,
  entitiesByType: Record<string, number> | null | undefined,
): string {
  if (options.length === 0) return "";

  const counts = options.map((option) => ontologyEntityCount(option, entitiesByType));
  const max = Math.max(...counts);
  // 没有 stats、或所有本体都是 0 个实体 → 数据说明不了问题，退回旧规则
  if (!Number.isFinite(max) || max <= 0) return legacyPick(options);

  const tied = options.filter((_, index) => counts[index] === max);
  if (tied.some((o) => o.id === PREFERRED_DEFAULT_ONTOLOGY)) return PREFERRED_DEFAULT_ONTOLOGY;
  const real = tied.find((o) => o.isFallback !== true);
  return (real ?? tied[0]).id;
}
