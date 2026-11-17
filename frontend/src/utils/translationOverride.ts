/**
 * 手改译文（对标小绿鲸的「不满意就改」）。
 *
 * ## 为什么要单独一层存储
 *
 * 机器译文是**临时**的：`SegmentTranslate` 每次进入页面都会把 `translations`
 * 清空重拉（换文献、刷新页面都算）。而人改的那一版是有价值的 ——
 * 术语、语气、句式都是他定的，丢了就是重做。
 *
 * 所以这里只存**覆盖值**：`译文 = 覆盖 ?? 机器译文`。
 * 机器译文没了就把覆盖值顶上来，这也是「刷新之后我的修改还在」的实现方式。
 *
 * ## 为什么 key 是 documentId + 段号
 *
 * 段号只在同一篇文献内有意义（不同文献的 index 都从 0 开始）。
 * 分两层存，删一篇文献的覆盖不影响别的文献。
 */

export const OVERRIDE_KEY = "scia_translation_overrides_v1";

/** 单段上限。与小绿鲸那种「整段重写」的用法对齐，不是逐字改。 */
export const MAX_OVERRIDE = 4000;

type Store = Record<string, Record<string, string>>;

function readStore(): Store {
  try {
    const raw = window.localStorage.getItem(OVERRIDE_KEY);
    if (raw === null || raw === "") return {};
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return {};
    return parsed as Store;
  } catch {
    // 存储被禁 / JSON 坏了：当成没改过，不能因此让翻译页打不开
    return {};
  }
}

function writeStore(store: Store): boolean {
  try {
    window.localStorage.setItem(OVERRIDE_KEY, JSON.stringify(store));
    return true;
  } catch {
    return false;
  }
}

/** 某篇文献的全部覆盖，键转回数字段号。坏条目直接丢掉。 */
export function loadOverrides(documentId: string): Record<number, string> {
  if (documentId === "") return {};
  const bucket = readStore()[documentId];
  if (typeof bucket !== "object" || bucket === null) return {};

  const out: Record<number, string> = {};
  for (const [key, value] of Object.entries(bucket)) {
    const index = Number(key);
    if (!Number.isInteger(index) || index < 0) continue;
    if (typeof value !== "string" || value.trim() === "") continue;
    out[index] = value;
  }
  return out;
}

/**
 * 写入一段覆盖。**空白内容等于删除** ——
 * 把译文清空还留着一条空记录，会导致这一段既不算已译也不算未译。
 */
export function setOverride(documentId: string, index: number, text: string): boolean {
  if (documentId === "") return false;
  const store = readStore();
  const bucket = { ...(store[documentId] ?? {}) };
  const trimmed = text.trim().slice(0, MAX_OVERRIDE);

  if (trimmed === "") {
    delete bucket[String(index)];
  } else {
    bucket[String(index)] = trimmed;
  }

  if (Object.keys(bucket).length === 0) {
    delete store[documentId];
  } else {
    store[documentId] = bucket;
  }
  return writeStore(store);
}

export function clearOverride(documentId: string, index: number): boolean {
  return setOverride(documentId, index, "");
}

export function clearDocument(documentId: string): boolean {
  const store = readStore();
  delete store[documentId];
  return writeStore(store);
}

/** 某篇文献改过几段 —— 工具条上给一句「已手改 N 段」。 */
export function countOverrides(documentId: string): number {
  return Object.keys(loadOverrides(documentId)).length;
}

/**
 * 该段最终显示什么：人改的优先，其次机器译文。
 *
 * 两个都空时返回 `undefined`（而不是空串）——调用处要靠它区分
 * 「没翻」和「模型返回了空」，这两件事在界面上是两种提示。
 */
export function effectiveText(
  overrides: Record<number, string>,
  index: number,
  machine: string | undefined,
): string | undefined {
  const mine = overrides[index];
  if (typeof mine === "string" && mine.trim() !== "") return mine;
  return machine;
}
