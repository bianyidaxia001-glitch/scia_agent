/**
 * 章节版本的逐字对比（B4-8）。
 *
 * ## 为什么不是直接 `diffChars(旧, 新)`
 *
 * 逐字对比一整章（3000 字）会碎成上百个片段，界面上是一段红一段绿的花布，
 * 读者只能看出「这里改过」，看不出「改成了什么」。
 *
 * 所以分两步：
 * 1. **先按句子切**，对句子列表做 `diffArrays` —— 一眼能看出「第 3 句被删了、
 *    第 5 句是新加的」；
 * 2. **只对「一句换一句」的地方再做逐字** —— 那是真正需要看清改了哪个词的地方。
 *
 * 这一步也是「改了一句话里的一个数」与「整段重写」在视觉上能区分开的唯一办法：
 * 前者得到一段句内红绿，后者得到整段删除 + 整段新增。
 *
 * ## 为什么自己切句而不是用 `diffSentences`
 *
 * jsdiff 的 `diffSentences` 按 `[.!?]` 切，**不认中文句号、问号、感叹号**。
 * 一整段中文会被当成一句，退化成逐字 —— 正好是要避免的那种碎。
 *
 * 切分规则见 `splitSentences`，它保留标点与换行（换行是段落的语义边界，
 * 丢掉之后再拼回去会丢失分段）。
 */
import { diffArrays, diffChars } from "diff";

/** 一段 diff 的结果。`kind` 决定渲染成什么底色。 */
export interface DiffPart {
  kind: "same" | "added" | "removed";
  text: string;
  /**
   * 这一段是否来自「句内细化」。
   *
   * 句级新增/删除会整句显示；句内细化显示的是同一句里改动的几个字。
   * 分开标记是因为它们的**阅读方式不同**：整句新增要读全句，句内改动只要看高亮处。
   */
  inline?: boolean;
}

/**
 * 按中英文标点与换行切句，**保留分隔符**。
 *
 * ## 为什么保留分隔符
 *
 * 丢掉标点再拼回去，diff 结果就与原文本对不上了 —— 而这个组件的一侧是
 * 「用户手里正在改的文本」，对比结果必须能逐字还原成原文，否则他看到的高亮
 * 位置会偏移。
 *
 * ## 为什么把换行单独算一句
 *
 * 换行是段落边界。与相邻句子合并成一句会让「同段内改了一个词」和
 * 「拆成了两段」在 diff 里长得一样。
 *
 * ## 为什么英文句号要额外判断
 *
 * 中文的「。」永远只作句末，可以无条件断。而英文的「.」在论文里到处是
 * **非句末**用法：小数（`0.85`）、缩写（`et al.`、`e.g.`）、编号（`Fig. 3`）、
 * DOI（`10.1016/j.jmat.2024.01.002`）。无条件断句会把这些全切碎 ——
 * 一段英文摘要能变成两百个片段。
 *
 * 所以英文句号只在**后面跟空白或已在结尾**时才算句末。这条规则漏判一句
 * 的代价是「两句合成一句」，比误切十个数点轻得多。
 */
export function splitSentences(text: string): string[] {
  if (text === "") return [];
  const chars = [...text];
  const parts: string[] = [];
  let buffer = "";

  for (let index = 0; index < chars.length; index += 1) {
    const char = chars[index];

    if (char === "\n") {
      if (buffer !== "") {
        parts.push(buffer);
        buffer = "";
      }
      parts.push("\n");
      continue;
    }

    buffer += char;

    // 中文标点 / 分号 / 英文问叹号：无条件断句
    if ("。！？；!?;".includes(char)) {
      parts.push(buffer);
      buffer = "";
      continue;
    }

    // 英文句号：只在后面是空白或结尾时断（见上方注释）
    if (char === ".") {
      const nextChar = chars[index + 1];
      const atBoundary =
        nextChar === undefined || nextChar === " " || nextChar === "\n" || nextChar === "\t";
      if (atBoundary && !_isAbbreviation(buffer)) {
        parts.push(buffer);
        buffer = "";
      }
    }
  }

  if (buffer !== "") parts.push(buffer);
  return parts;
}

/**
 * 句号前面的那个「词」是不是缩写。
 *
 * ## 为什么要白名单而不是靠「后面是不是空格」判断
 *
 * `et al. 2024`、`Fig. 3`、`No. 5` 后面都是空格，但都不是句末。
 * 只靠边界条件会把它们全切断。
 *
 * ## 为什么单字母也算缩写
 *
 * 人名首字母（`J. Smith`）与 `e.g.` / `i.e.` 的最后一个字母都是单字母。
 * 代价是「一句话真的以单字母结尾」会被漏判成没断句 —— 中文论文里几乎不存在，
 * 而误切 `e.g.` 是每篇都有的。
 */
const ABBREVIATIONS = new Set([
  "al", "etc", "vs", "fig", "figs", "eq", "eqs", "ref", "refs", "no", "nos",
  "dr", "mr", "mrs", "ms", "prof", "st", "approx", "ca", "cf", "resp",
  "vol", "vols", "pp", "ch", "sec", "tab", "suppl", "min", "max", "avg",
]);

function _isAbbreviation(buffer: string): boolean {
  // 取末尾连续 ASCII 字母（`e.g.` 走到这里时 buffer 结尾是 "e.g."，去掉点后取到 "g"）
  const match = /([A-Za-z]+)\.$/.exec(buffer);
  if (match === null) return false;
  const word = match[1].toLowerCase();
  return word.length === 1 || ABBREVIATIONS.has(word);
}

/**
 * 对比两版文本，返回可渲染的片段序列。
 *
 * ## 返回值里 `same` 段可能很长
 *
 * 不裁剪「相同」的部分：读者需要上下文（「这句话在第三段的开头」）。
 * 界面上如果需要折叠，由组件用 CSS 做行数限制，而不是在这里截断 ——
 * 截断会让 diff 失去定位能力。
 */
export function diffText(before: string, after: string): DiffPart[] {
  const oldText = before ?? "";
  const newText = after ?? "";
  if (oldText === newText) {
    return oldText === "" ? [] : [{ kind: "same", text: oldText }];
  }
  if (oldText === "") return [{ kind: "added", text: newText }];
  if (newText === "") return [{ kind: "removed", text: oldText }];

  const chunks = diffArrays(splitSentences(oldText), splitSentences(newText));

  /* 句子级 diff → 输出序列。
   *
   * `diffArrays` 的输出形如：[相同句…]、{removed: [旧句…]}、{added: [新句…]}、[相同句…]。
   * 当「删一段 + 增一段」相邻出现时，说明这里是**改写**而不是纯增删 ——
   * 那种情况把两侧配对做逐字对比，比一整块红一整块绿有用得多。 */
  const parts: DiffPart[] = [];
  for (let index = 0; index < chunks.length; index += 1) {
    const chunk = chunks[index];
    const next = chunks[index + 1];

    if (!chunk.added && !chunk.removed) {
      parts.push({ kind: "same", text: chunk.value.join("") });
      continue;
    }

    // 改写：一段删除紧跟一段新增，且句数相同 → 逐句做字级对比
    if (
      chunk.removed &&
      next !== undefined &&
      next.added &&
      chunk.value.length === next.value.length
    ) {
      for (let i = 0; i < chunk.value.length; i += 1) {
        for (const piece of diffChars(chunk.value[i], next.value[i])) {
          if (!piece.added && !piece.removed && piece.value === "") continue;
          parts.push({
            kind: piece.added ? "added" : piece.removed ? "removed" : "same",
            text: piece.value,
            inline: true,
          });
        }
      }
      index += 1; // next 已被消费
      continue;
    }

    parts.push({
      kind: chunk.added ? "added" : "removed",
      text: chunk.value.join(""),
    });
  }
  return mergeAdjacent(parts);
}

/**
 * 合并相邻同类型片段。
 *
 * ## 为什么必须合并
 *
 * 逐字对比会产生「红 1 字、绿 2 字、红 1 字」这种碎片。相邻同类型不合并时，
 * 每个碎片都是一个独立的 `<span>`，一是 DOM 节点暴涨，二是**底色之间会出现
 * 极细的白缝**（inline 元素之间的空白符），看起来像文本裂了。
 */
function mergeAdjacent(parts: DiffPart[]): DiffPart[] {
  const out: DiffPart[] = [];
  for (const part of parts) {
    if (part.text === "") continue;
    const last = out[out.length - 1];
    if (last !== undefined && last.kind === part.kind && Boolean(last.inline) === Boolean(part.inline)) {
      last.text += part.text;
    } else {
      out.push({ ...part });
    }
  }
  return out;
}

/** 统计两侧字数变化，供标题上那句「1200 → 900 字（−300）」。 */
export function diffSummary(before: string, after: string): {
  beforeChars: number;
  afterChars: number;
  delta: number;
} {
  const beforeChars = (before ?? "").length;
  const afterChars = (after ?? "").length;
  return { beforeChars, afterChars, delta: afterChars - beforeChars };
}
