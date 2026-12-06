/**
 * 文献去重扫描的前端纯逻辑（B3）。
 *
 * ## 为什么这些要放到纯函数里
 *
 * 三个地方都有"看起来显然、写错却不会报错"的判断：
 *
 * 1. **哪些 id 是"被合并的来源"** —— 算错就是把主记录删掉；
 * 2. **忽略列表的存取** —— localStorage 里的值可能被手改成任何东西，
 *    读回来不校验就会让整页崩在 JSON.parse 上；
 * 3. **"还剩几组"的计数** —— 忽略过的组要减掉，不然用户忽略了三次
 *    还是看到同一个数字，会以为按钮没生效。
 *
 * 它们在组件里都能写，但只在组件里写就没法测 —— 而这三处恰好都是
 * "错了会静默"的类型。
 */

import { DUPLICATE_REASON_LABELS } from "@/constants/labels";
import type { DuplicateEvidence, DuplicateGroup, DuplicateInfo } from "@/types/api";

/**
 * 判定依据的中文名。
 *
 * 为什么不直接用后端的 `detail`：`detail` 是一整句（含数值，如
 * 「标题包含度 0.98：…」），适合当正文；而标签需要短。
 * 两张表分工 —— 标签说"是什么线索"，正文说"具体是多少"。
 */
const EVIDENCE_LABEL: Record<string, string> = {
  file_hash: "文件相同",
  same_title: "标题一致",
  title_overlap: "标题扩展",
  doi_mismatch: "DOI 不同",
};

/** 未知 code 原样返回（后端加了新判据时，界面不至于显示空白）。 */
export function evidenceLabel(code: string): string {
  return EVIDENCE_LABEL[code] ?? code;
}

/**
 * 证据的严重程度：决定标签颜色。
 *
 * `doi_mismatch` 单独归为「提醒」而不是「证据」：它不证明两条是同一篇，
 * 反而提示"可能是预印本与正刊"。把它染成和 `file_hash` 一样的强调色，
 * 会让用户误以为系统更确定。
 */
export function evidenceTone(code: string): "strong" | "warn" | "plain" {
  if (code === "file_hash") return "strong";
  if (code === "doi_mismatch") return "warn";
  return "plain";
}

/**
 * 合并时要给后端的 `sourceIds`：组内除保留项以外的全部 id。
 *
 * **这条函数的唯一职责是别把主记录也当成来源**。后端会把 source 删掉，
 * 所以如果 `keepId` 也在列表里，用户点一次合并就把整组删光了。
 * 因此这里做两件事：排除 keepId、去重（同一组里不可能有重复 id，
 * 但去重成本为零，而重复 id 会让后端的 `sources` 出现同一条两次）。
 */
export function sourceIdsOf(group: DuplicateGroup, keepId: string): string[] {
  const seen = new Set<string>();
  const result: string[] = [];
  for (const doc of group.documents) {
    if (doc.id === keepId || seen.has(doc.id)) continue;
    seen.add(doc.id);
    result.push(doc.id);
  }
  return result;
}

/** 一组是否"只有一条"（数据异常时会出现，此时不能合）。 */
export function canMerge(group: DuplicateGroup, keepId: string): boolean {
  return sourceIdsOf(group, keepId).length > 0;
}

/* ---------------- 忽略列表 ---------------- */

/**
 * localStorage 的键。
 *
 * ## 为什么是 localStorage 而不是后端表
 *
 * "这组不是重复"是一个**个人判断**：同一个库里，A 觉得不是重复的两篇，
 * B 可能就想合并。存到后端就变成全局约定，还会引出"谁有权标记"的问题。
 * 而扫描本身是只读的、随时可重跑 —— 丢了这个列表最坏的结果是
 * 重新看一遍误报，代价可以接受。
 *
 * ## 代价（写清楚，别当成没这回事）
 *
 * 换浏览器、清缓存、换账号（同一浏览器）都会丢。所以界面上不能把它说成
 * "已永久排除"，只能说「本机不再提示」。
 */
export const IGNORED_STORAGE_KEY = "scia_dedup_ignored";

/**
 * 读忽略列表。任何异常都返回空集合 —— 这个函数在页面加载时调用，
 * 抛错会让整页白屏，而它只是一个"少提示几次"的便利功能。
 *
 * 校验到每一项必须是字符串：localStorage 里的内容可能是任何东西
 * （用户手改、旧版本写的对象数组、甚至 "null"）。
 */
export function readIgnored(storage: Pick<Storage, "getItem"> | null): Set<string> {
  if (storage === null) return new Set();
  try {
    const raw = storage.getItem(IGNORED_STORAGE_KEY);
    if (!raw) return new Set();
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return new Set();
    return new Set(parsed.filter((item): item is string => typeof item === "string"));
  } catch {
    return new Set();
  }
}

/** 写忽略列表。写入失败（隐私模式 / 配额满）静默忽略：不影响本次会话的忽略效果。 */
export function writeIgnored(storage: Pick<Storage, "setItem"> | null, keys: Set<string>): void {
  if (storage === null) return;
  try {
    storage.setItem(IGNORED_STORAGE_KEY, JSON.stringify([...keys]));
  } catch {
    // 忽略：本机存不下时，本次运行仍然靠内存里的 Set 生效
  }
}

/** 过滤掉已忽略的组。 */
export function visibleGroups(groups: DuplicateGroup[], ignored: Set<string>): DuplicateGroup[] {
  return groups.filter((group) => !ignored.has(group.key));
}

/**
 * 顶部那句话：扫了多少、发现几组、要不要提醒"只扫了一部分"。
 *
 * `truncated` 时**不能说"没有发现重复"** —— 那是一个结论，而实际只看了
 * 一部分。句子里必须带上"前 N 篇"。
 */
export function scanSummary(result: {
  groups: DuplicateGroup[];
  scanned: number;
  truncated: boolean;
  threshold: number;
}): string {
  const total = result.groups.length;
  // 截断时说「仅扫描前 N 篇」而不是「已扫描 N 篇」：后者听起来像全库扫完了。
  const scope = result.truncated
    ? `仅扫描前 ${result.scanned} 篇文献（超出单次上限）`
    : `已扫描 ${result.scanned} 篇文献`;
  if (total === 0) {
    return `${scope}，没有发现疑似重复`;
  }
  return `${scope}，发现 ${total} 组疑似重复`;
}

/** 阈值的中文说明：给一个数字太抽象，说清它"严不严"。 */
export function thresholdHint(threshold: number): string {
  if (threshold >= 1) return "只认「一个标题完全包含另一个」";
  if (threshold >= 0.9) return "严格：只报标题几乎完全重合的";
  return "宽松：会报出更多「像但不一定」的组合";
}

/** 证据里是否包含 DOI 冲突 —— 决定要不要额外提醒"可能是预印本与正刊"。 */
export function hasDoiConflict(evidence: DuplicateEvidence[]): boolean {
  return evidence.some((item) => item.code === "doi_mismatch");
}


/**
 * 一条重复/疑似重复提示的完整文案（B3-9）。
 *
 * ## 为什么硬同与软同要分开写
 *
 * 这两种在界面上必须读起来不一样，因为**用户要做的事不同**：
 *
 * - 硬同（`file_hash` / `doi` / `title_year`）：后端已经跳过了，用户什么都不用做，
 *   看到的是「已自动跳过」；
 * - 软同（`title_overlap`）：后端**照常入库了**，用户可能要合并，也可能什么都不做。
 *
 * 文案如果都只写「疑似重复」，用户对软同会以为「没导进来」再导一遍，
 * 于是真的多出一条 —— 这正是这段代码要防的。
 */
export function describeDuplicateItem(item: DuplicateInfo): string {
  const label = DUPLICATE_REASON_LABELS[item.reason] ?? item.reason;
  if (item.score === null || item.score === undefined) {
    return label;
  }
  // 四舍五入到整数百分比：0.985 → 99%。给 98.5% 会让用户以为这是个精确测量值
  return `${label}，相似度 ${Math.round(item.score * 100)}%`;
}
