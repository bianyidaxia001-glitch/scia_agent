/**
 * 文献列表的「命中来自哪里」判定（B3-10）。
 *
 * ## 为什么需要这个判断
 *
 * 检索扩到正文之后，会出现一种新的、很难解释的现象：**用户搜一个词，
 * 结果里某一行的标题、作者、期刊全都不含这个词**。
 *
 * 他不知道系统是按正文匹配的 —— 只会觉得「搜出来的东西不对」，
 * 接着怀疑整个检索坏了。所以在那一行标一个「正文命中」，
 * 让「为什么它在结果里」有答案。
 *
 * ## 为什么在前端算，而不是让后端逐条返回命中字段
 *
 * 后端的检索范围（六个元数据字段 + 正文）在这份文件里完整复述了一遍，
 * 听起来是重复。但接口返回命中的**字段名**需要给每个 item 加一层结构，
 * 而列表里已经有全部六个字段的原值 —— 直接比对即可，不增加任何网络与序列化成本。
 *
 * 代价是「两边口径要同步」：**后端加字段时，这里的 `METADATA_TEXT` 也要加**，
 * 否则标出的「正文命中」会变多（其实命中的是新字段）。已写进 AGENTS。
 */

/** 判定所需的字段（`DocumentItem` 的子集，便于测试构造）。 */
export interface SearchableDoc {
  title: string;
  authors: string[];
  abstract?: string | null;
  venue?: string | null;
  doi?: string | null;
  keywords?: string[];
}

/**
 * 归一化：小写 + 压掉所有空白。
 *
 * 为什么要压空白：用户从 PDF 里复制的一段话常带换行与多空格，
 * 而标题/摘要里是单空格 —— 不压的话「Melt  pool」搜到了（后端 LIKE 匹配正文原文），
 * 前端却判定「元数据里没有」→ 标成正文命中。虽然只是标签错了，
 * 但这类错误会让人不再信任这个标签。
 */
function normalize(text: string): string {
  return text.toLowerCase().replace(/\s+/g, "");
}

/** 关键词是否出现在**可检索的元数据**里（与后端 `keyword_condition` 同口径）。 */
export function metadataMatches(doc: SearchableDoc, keyword: string): boolean {
  const needle = normalize(keyword);
  if (needle === "") {
    return false;
  }
  const haystack = normalize(
    [
      doc.title,
      (doc.authors ?? []).join(" "),
      doc.abstract ?? "",
      doc.venue ?? "",
      doc.doi ?? "",
      (doc.keywords ?? []).join(" "),
    ].join(" "),
  );
  return haystack.includes(needle);
}

/**
 * 这一行是不是**只靠正文**命中的。
 *
 * 空关键词返回 `false`：没有搜索时每一行都会被判成「正文命中」，
 * 整列挂满标签比没有标签更糟。
 */
export function isBodyOnlyMatch(doc: SearchableDoc, keyword: string): boolean {
  if (keyword.trim() === "") {
    return false;
  }
  return !metadataMatches(doc, keyword);
}


/**
 * 自动补全要用的关键词（B3-11）：不足 2 个字符返回 `null`（= 别查）。
 *
 * ## 为什么是 2 而不是 1
 *
 * 1 个字几乎命中全库，返回什么都对、也都没用。更要紧的是**请求量**：
 * 用户打「激光选区熔化」6 个字，1 字起查就是 6 次往返，
 * 而其中 5 次的结果他根本不会看。
 *
 * ## 为什么 trim 之后再判长度
 *
 * 中文输入法组词时会先输入拼音、再上屏汉字，中间态可能是一个空格或空串 ——
 * 那种时刻不该发请求（后端也会因为 `len < 2` 回空表，但请求已经花掉了）。
 */
export function suggestKeyword(text: string): string | null {
  const trimmed = text.trim();
  return trimmed.length < 2 ? null : trimmed;
}
