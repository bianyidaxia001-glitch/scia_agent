/**
 * IDR「我的论证」三格 —— 本地存储。
 *
 * ## 为什么要有这一层
 *
 * 现在 IDR 页给学生的是一个**评分报告**：四维雷达 + 综合分 + 一段模型给出的理由。
 * 学生看完只知道"系统觉得这个方向 78 分"，不知道"我为什么认这个方向"。
 *
 * 而真正要拿去跟导师讲的是后者。所以每条 IDR 下面补三个手写格：
 *
 * - **我的理由**：这个方向为什么值得做（系统给的不算，得自己说）
 * - **怎么验证**：我打算用什么实验/数据证明它
 * - **为什么否掉它**：如果最后放弃，是因为什么
 *
 * 第三条是刻意加的：只写"为什么做"，会让人越写越相信自己。
 * 提前写下"什么情况下我会放弃"，是把判断标准先钉住。
 *
 * ## 和系统评分的视觉关系
 *
 * 系统评分是**参考**，这三格是**主张**。所以它们必须视觉分离 ——
 * 混在一起会让人以为这是模型生成的第四段文字。
 */

/** 一条 IDR 的手写论证。三个字段都可以空着，允许只写一半。 */
export interface IdeaArg {
  /** 我的理由：这个方向为什么值得做 */
  why: string;
  /** 怎么验证：用什么实验/数据证明 */
  how: string;
  /** 为什么否掉它：什么情况下我会放弃 */
  reject: string;
}

/** 带版本号的键：结构变了就换 key，老数据自然失效而不是报错。 */
const STORAGE_KEY = "scia_idea_args_v1";

/** 单格字数上限。够写三四句话，又不至于变成小作文。 */
export const MAX_FIELD = 500;

type Store = Record<string, IdeaArg>;

const EMPTY: IdeaArg = { why: "", how: "", reject: "" };

function readStore(): Store {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw === null || raw === "") {
      return {};
    }
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      return {};
    }
    return parsed as Store;
  } catch {
    // 存储被禁用或 JSON 损坏 —— 按空处理，不打断页面
    return {};
  }
}

/** 读某条 IDR 的论证。没有记录时返回三个空串，不是 null。 */
export function loadIdeaArg(ideaId: string): IdeaArg {
  const hit = readStore()[ideaId];
  if (hit === undefined || hit === null) {
    return { ...EMPTY };
  }
  // 逐字段兜底：旧数据可能只有 why 一个字段
  return {
    why: typeof hit.why === "string" ? hit.why : "",
    how: typeof hit.how === "string" ? hit.how : "",
    reject: typeof hit.reject === "string" ? hit.reject : "",
  };
}

/**
 * 存某条 IDR 的论证。
 *
 * 三格全空时把这条记录整个删掉 —— 否则 localStorage 里会攒一堆
 * `{why:"",how:"",reject:""}` 的空壳，读的时候还得判空。
 */
export function saveIdeaArg(ideaId: string, arg: IdeaArg): boolean {
  const store = readStore();
  const trimmed: IdeaArg = {
    why: arg.why.trim().slice(0, MAX_FIELD),
    how: arg.how.trim().slice(0, MAX_FIELD),
    reject: arg.reject.trim().slice(0, MAX_FIELD),
  };

  if (trimmed.why === "" && trimmed.how === "" && trimmed.reject === "") {
    delete store[ideaId];
  } else {
    store[ideaId] = trimmed;
  }

  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(store));
    return true;
  } catch {
    return false;
  }
}

/** 三格里写了几格 —— 给"我的论证 2/3"这种进度提示用。 */
export function filledCount(arg: IdeaArg): number {
  return [arg.why, arg.how, arg.reject].filter((v) => v.trim() !== "").length;
}

/** 追加摘录到「我的理由」的结果。失败时给剩余字数，界面才能说清为什么贴不进去。 */
export type AppendResult = { ok: true; chars: number } | { ok: false; remaining: number };

/**
 * 把一条摘录追加进「我的理由」（P0 缺口的补齐：摘录 → IDR 理由）。
 *
 * ## 为什么只追加到 why
 *
 * 三格里只有「我的理由」是"引经据典"的场合。往里塞「怎么验证」会变成
 * 摘录堆砌而不是自己的设计；「为什么否掉它」更不该被别人的话填满。
 *
 * ## 为什么满了就拒绝，而不是截断
 *
 * 截断会把一句引用切成半个句子，用户看不出来，还以为贴成功了 ——
 * 比直接说「满了」坏得多。所以返回剩余字数，让界面提示「先精简」。
 */
export function appendToWhy(ideaId: string, text: string): AppendResult {
  const block = text.trim();
  if (block === "") {
    return { ok: false, remaining: MAX_FIELD };
  }

  const arg = loadIdeaArg(ideaId);
  const current = arg.why.trim();
  const next = current === "" ? block : `${current}\n\n${block}`;

  if (next.length > MAX_FIELD) {
    return { ok: false, remaining: Math.max(0, MAX_FIELD - current.length - 2) };
  }

  if (!saveIdeaArg(ideaId, { ...arg, why: next })) {
    return { ok: false, remaining: 0 };
  }
  return { ok: true, chars: next.length };
}
