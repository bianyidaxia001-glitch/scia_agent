/**
 * 多智能体预置链路（C13）。
 *
 * 后端 `orchestrator.run_task(chain=[...])` 的链式协作早就实现了 —— 但界面上要跑
 * 「检索→综述」得让用户手填这样的 JSON：
 *
 *     {"group_id": "…", "doc_ids": ["…"]}
 *
 * 答辩现场没人会手敲 UUID。所以这里做的是**免参数预置**：用户只用点一个链路、
 * 在任务框里写研究主题，参数由链路自己算出来。
 *
 * 关键点：`doc_ids` **不在这里填**。检索那一步跑完之后，后端编排层会把命中的
 * 文献 id 桥接给综述那一步（见 `orchestrator._bridge_params`）。前端不猜、不传，
 * 传了反而会把服务端桥接的结果覆盖掉（用户参数优先级更高）。
 */

export interface ChainPreset {
  key: string;
  label: string;
  /** 一句话说明这条链在干什么，直接显示在界面上。 */
  summary: string;
  /** Agent 顺序，必须与后端 `registry.AGENTS` 的 key 一致。 */
  chain: string[];
  /** 示例任务，点一下就填进输入框。 */
  sample: string;
  /**
   * 需要用户额外提供哪些参数。
   *
   * 现在只有 `group_id` 一种（在线检索要指定关键词组），而且它是**可选**的：
   * 不填就走库内检索，同样能跑通「检索→写作」，只是取材来自已经入库的文献。
   * 这样演示时不必依赖某条特定关键词组是否存在。
   */
  needsGroupId: boolean;
  /** 界面上的注意点。诚实标注限制，不让人以为链路能凭空造素材。 */
  caveat: string;
}

export const CHAIN_PRESETS: ChainPreset[] = [
  {
    key: "search_to_review",
    label: "检索 → 写综述",
    summary: "先按主题在文献库里检索片段，再把这批文献交给综述 Agent 生成带引用的文章。",
    chain: ["search", "review"],
    sample: "激光粉末床熔融工艺参数对致密度与孔隙缺陷的影响",
    needsGroupId: false,
    caveat:
      "库内检索取材限已入库文献；生成的综述每条引用都能点回原文片段，可溯源率会显示在结果里。",
  },
  {
    key: "search_to_qa",
    label: "检索 → 问答",
    summary: "先检索出相关文献，再只在这些文献范围内回答问题，避免答到别的话题上。",
    chain: ["search", "qa"],
    sample: "扫描速度对孔隙率的影响有哪些实验证据",
    needsGroupId: false,
    caveat: "问答严格限定在检索命中的文献片段内，命中不到就会明说「没有找到依据」，不编答案。",
  },
  {
    key: "search_review_qa",
    label: "检索 → 综述 → 问答",
    summary: "三步链：检索定位文献，综述成文，再基于同一批文献回答一个具体问题。",
    chain: ["search", "review", "qa"],
    sample: "激光增材制造中的残余应力控制",
    needsGroupId: false,
    caveat: "三步共用同一批检索结果，中途某一步失败会中断，轨迹里能看到卡在哪一步。",
  },
  {
    key: "search_idea_experiment",
    label: "检索 → 创新点 → 实验方案",
    summary: "先按主题检索出文献，在这批文献里生成带评分的创新点，最后按创新点的目标性能从图谱推荐参数组合。",
    chain: ["search", "idea", "experiment"],
    sample: "激光粉末床熔融工艺参数对致密度与孔隙缺陷的影响",
    needsGroupId: false,
    caveat:
      "实验方案取的是图谱里已有的工艺参数证据，不是凭空设计；目标性能认不出时会停下来让你指定。第一步必须是检索——用「文献库」起步传不下文献，创新点会跑偏。",
  },
  {
    key: "online_search_to_review",
    label: "在线检索 → 写综述",
    summary: "用指定关键词组跑多源在线检索，再基于命中生成综述。",
    chain: ["search", "review"],
    sample: "激光增材制造缺陷在线检测",
    needsGroupId: true,
    caveat:
      "在线检索的命中是「候选文献池」，尚未入库；这类命中没有 document_id，综述步骤会退化成用你填的参数取材，不会假装读过了那些候选。",
  },
];

export function findPreset(key: string): ChainPreset | null {
  return CHAIN_PRESETS.find((item) => item.key === key) ?? null;
}

/** 选中预置链路后，表单应该变成什么样。 */
export interface PresetApply {
  mode: "chain";
  chainAgents: string[];
  task: string;
  /** 参数文本框的初始内容。需要 group_id 时留一个可编辑的空壳，否则留空。 */
  paramText: string;
}

/**
 * 把预置链路套到表单上。
 *
 * `paramText` 里有 `group_id` 时给的是**带占位符的模板**而不是空串：
 * 直接给 `{"group_id": ""}` 比让用户自己想 JSON 结构友好得多，而且后端对空串
 * 的 `group_id` 走的是 `if group_id:` 判断，空串等于没传，正好退化成库内检索。
 */
export function applyPreset(preset: ChainPreset): PresetApply {
  return {
    mode: "chain",
    chainAgents: [...preset.chain],
    task: preset.sample,
    paramText: preset.needsGroupId ? '{"group_id": ""}' : "",
  };
}

/** 参数文本框的解析结果。 */
export interface ParamParse {
  params: Record<string, unknown>;
  error: string | null;
}

/**
 * 解析参数 JSON。
 *
 * 三件必须拦住的事：
 * 1. 不是 JSON —— 直接报错，不要静默当成空参数（用户以为传了，其实没传）；
 * 2. 不是对象（比如写了 `[1,2]`）—— 后端要的是 dict，数组会炸在奇怪的地方；
 * 3. 空串 / 纯空白 —— 视为空参数，这是常态，不算错误。
 */
export function parseParams(text: string): ParamParse {
  const raw = text.trim();
  if (!raw) {
    return { params: {}, error: null };
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return { params: {}, error: "参数不是合法的 JSON" };
  }
  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
    return { params: {}, error: "参数必须是一个 JSON 对象（形如 {\"key\": \"value\"}）" };
  }
  return { params: parsed as Record<string, unknown>, error: null };
}

/**
 * 从参数里取 group_id，空串视为未提供。
 *
 * 后端 `run_search` 用的是 `if group_id:` —— 空串为假，会走库内检索。
 * 前端这里保持同一口径，避免「界面上看着填了、行为却没按填的走」。
 */
export function readGroupId(params: Record<string, unknown>): string | null {
  const value = params.group_id;
  if (typeof value !== "string") {
    return null;
  }
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}
