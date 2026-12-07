/**
 * 结构化区块的纯函数与模板（B5-20）。
 *
 * ## 为什么模板放在前端
 *
 * 模板是「预设的板书」：目的写在哪、参数记成表还是文、结果放哪几列。
 * 它不参与校验，也不被后端消费 —— 后端只做归一化（`normalize_sections`），
 * 你给什么就存什么形状。放在前端的好处是**改模板不用发版后端**，
 * 也不会为了「列一套模板」多一个接口。
 *
 * 代价：新建记录走 API（不经 UI）时没有默认区块，`sections` 为空。
 * 这是可接受的 —— 空区块不影响任何消费者，UI 会提示「套用模板」。
 *
 * ## 系统块为什么在模板里固定出现
 *
 * `metrics` / `files` 不存内容，只是「在这里渲染记录自身的指标/图表」。
 * 四个分页里如果没有它们，用户会以为「结果」页只能写文字，
 * 于是把数值抄进正文 —— 那就回到了备注混着写的老问题。
 */

import type {
  ExperimentSection,
  SectionContent,
  SectionTab,
  SectionType,
} from "@/api/experiments";

/** 分页元信息。`hint` 是该页「该放什么」的一句话，空页时显示。 */
export const SECTION_TABS: { key: SectionTab; label: string; hint: string; empty: string }[] = [
  {
    key: "overview",
    label: "概览",
    hint: "这条实验要想验证什么",
    empty: "写下目的与假设。跑完再回来看，能判断「当初想的」和「实际得到的」差在哪。",
  },
  {
    key: "process",
    label: "过程",
    hint: "实际怎么做的",
    empty: "记操作与参数：改了哪一档、第几遍出现异常。这部分以后复现实验要靠它。",
  },
  {
    key: "results",
    label: "结果",
    hint: "测出来什么",
    empty: "数值指标与结果表。填进「实测指标」后，可以直接和文献同指标对比。",
  },
  {
    key: "files",
    label: "附件",
    hint: "原始数据与图",
    empty: "把原始数据、显微照片、设备截图放这里，之后写论文能直接取。",
  },
];

export const SECTION_TYPE_LABEL: Record<SectionType, string> = {
  text: "文本",
  table: "数据表",
  metrics: "实测指标",
  files: "图表与文件",
};

/** 系统块：内容来自记录本身，每页最多一个，不能手删内容。 */
export function isSystemType(type: SectionType): boolean {
  return type === "metrics" || type === "files";
}

/**
 * 区块 id。
 *
 * 由前端生成而不是留给后端：`v-for` 的 key 与「删哪一块」都靠它。
 * 空 id 时 key 只能退化成「类型-标题」，改标题会重新建 DOM、输入框失焦 ——
 * 用户改标题改到一半光标跳走，会以为是自己点错了。
 *
 * 后端把 id 当不透明匹配键（截断到 32 字符），不要求是 UUID。
 */
let seq = 0;
export function uid(): string {
  seq += 1;
  return `s${Date.now().toString(36)}${seq.toString(36)}`;
}

export function emptyContent(): SectionContent {
  return { text: "", columns: [], rows: [] };
}

/** 生成一个新区块（还没落库，id 留空由后端补）。 */
export function newSection(tab: SectionTab, type: SectionType): ExperimentSection {
  const title = type === "table" ? "数据表" : type === "text" ? "文本" : SECTION_TYPE_LABEL[type];
  return {
    id: uid(),
    tab,
    title,
    type,
    content:
      type === "table"
        ? { text: "", columns: ["项目", "值"], rows: [["", ""]] }
        : emptyContent(),
  };
}

export function sectionsOfTab(
  sections: ExperimentSection[] | null | undefined,
  tab: SectionTab,
): ExperimentSection[] {
  return (sections ?? []).filter((item) => item.tab === tab);
}

/** 某页是否是空的（没有任何区块）。 */
export function isTabEmpty(
  sections: ExperimentSection[] | null | undefined,
  tab: SectionTab,
): boolean {
  return sectionsOfTab(sections, tab).length === 0;
}

/**
 * 保存时是否保留这一块。
 *
 * 两类判据不同，理由不一样：
 *
 * - **文本块**：正文为空就丢。空文本框没有任何信息，留着只是一堆「文本」标题。
 * - **数据表**：只要有表头就留。表头本身是结构（「参数 / 设定 / 实际」是用户的
 *   设计），而且模板套出来的表一开始就是空的 —— 一保存就消失会让人以为
 *   「模板没生效」或者「我是不是点错了」。
 * - **系统块**：永远留 —— 它们代表「结果页有指标区」这个结构本身。
 */
export function hasContent(section: ExperimentSection): boolean {
  if (isSystemType(section.type)) return true;
  if (section.type === "text") return section.content.text.trim() !== "";
  return section.content.columns.some((col) => col.trim() !== "");
}

/**
 * 用户是否**真的写过东西**（用于「换模板会覆盖」的确认）。
 *
 * 与 `hasContent` 分开：模板自带空表头，那不算用户内容；
 * 用它判确认会让「刚套完模板就再套一次」也弹窗，而那时根本没有东西会丢。
 */
export function hasUserContent(section: ExperimentSection): boolean {
  if (isSystemType(section.type)) return false;
  if (section.type === "text") return section.content.text.trim() !== "";
  return section.content.rows.some((row) => row.some((cell) => cell.trim() !== ""));
}

/**
 * 保存前整理：对齐表格、裁掉首尾空白。
 *
 * ## 不丢「空块」「空行」（2026-12-07 实测改口）
 *
 * 早先这里会把「正文为空的文本块」「整行都空的数据表行」过滤掉。
 * 实际跑下来是坏的：模板套出来的文本块正文本来就是空的 ——
 * 一保存就在概览页消失，用户以为「模板没生效」；
 * 点「＋行」加的空白行也会立刻被删掉，看起来像按钮坏了。
 *
 * 正确的分工是：**结构归用户**（加了几块、加了几行就是几块几行），
 * 「哪些行是空数据」由导出环节判断（那时才知道要跳过什么）。
 * 所以这里只做清洗，不删任何东西。
 */
export function sectionsForSave(sections: ExperimentSection[]): ExperimentSection[] {
  return sections.map((section) => {
    if (section.type !== "table") return section;
    const columns = section.content.columns.map((col) => col.trim());
    const rows = section.content.rows.map((row) => {
      const cells = row.slice(0, columns.length).map((cell) => cell.trim());
      // 与表头对齐：短行补空串，否则渲染时最后几列错位
      while (cells.length < columns.length) cells.push("");
      return cells;
    });
    return { ...section, content: { ...section.content, columns, rows } };
  });
}

// ---------------- 模板 ----------------

export interface SectionsTemplate {
  key: string;
  label: string;
  hint: string;
  /** 该模板覆盖哪几个分页 */
  build: () => ExperimentSection[];
}

/**
 * 模板里的文本块**正文留空**。
 *
 * 早先版本在 body 里写「要验证的假设或要解决的问题。一句话说清。」——
 * 那是**假内容**：它会真的落库，用户不删就变成记录里的一句废话，
 * 删又要逐块删。指引放在分页的 `empty` 提示与 placeholder 上就够了。
 */
function text(tab: SectionTab, title: string, body = ""): ExperimentSection {
  return { id: uid(), tab, title, type: "text", content: { ...emptyContent(), text: body } };
}

/**
 * 表头是模板的价值所在；**留一行空行**。
 *
 * 只给表头时表格渲染成一条横线，用户不知道能往哪写 —— 空行是「这里可以填」
 * 的唯一提示。空行不算用户内容（`hasUserContent` 判的是有没有字），
 * 所以它不会让「再套一次模板」弹确认。
 */
function table(
  tab: SectionTab,
  title: string,
  columns: string[],
  rows: string[][] = [columns.map(() => "")],
): ExperimentSection {
  return { id: uid(), tab, title, type: "table", content: { text: "", columns, rows } };
}

function block(tab: SectionTab, type: SectionType, title: string): ExperimentSection {
  return { id: uid(), tab, title, type, content: emptyContent() };
}

/**
 * 三套模板。
 *
 * ## 为什么只有三套
 *
 * 模板多了就要选，选的时候还得先读一遍差别 —— 那是把「该写什么」的问题
 * 又推回给用户。三套覆盖「通用 / 材料工艺 / 实证分析」，
 * 更细的差别靠区块自己加（加一块的表头可以随便改）。
 */
export const SECTIONS_TEMPLATES: SectionsTemplate[] = [
  {
    key: "general",
    label: "通用实验",
    hint: "目的 / 操作 / 结果 / 原始数据",
    build: () => [
      text("overview", "实验目的"),
      text("overview", "预期结果"),
      text("process", "操作记录"),
      table("process", "参数记录", ["参数", "设定值", "实际值", "备注"]),
      block("results", "metrics", "实测指标"),
      table("results", "结果数据", ["条件", "测点 1", "测点 2", "均值"]),
      block("files", "files", "图表与原始文件"),
    ],
  },
  {
    key: "material",
    label: "材料 / 工艺",
    hint: "材料设备 / 工艺窗口 / 性能指标",
    build: () => [
      text("overview", "材料与设备"),
      text("overview", "目标性能"),
      table("process", "工艺参数", ["参数", "设定", "实测", "单位"]),
      text("process", "现象与异常"),
      block("results", "metrics", "性能指标"),
      table("results", "试件结果", ["试件编号", "致密度", "抗拉强度", "延伸率"]),
      block("files", "files", "显微照片与原始数据"),
    ],
  },
  {
    key: "econometric",
    label: "实证 / 计量",
    hint: "假设 / 样本变量 / 回归结果",
    build: () => [
      text("overview", "研究假设"),
      table("process", "样本与变量", ["变量", "定义", "数据来源", "样本期"]),
      text("process", "数据处理"),
      block("results", "metrics", "关键系数"),
      table("results", "回归结果", ["变量", "系数", "标准误", "显著性"]),
      block("files", "files", "数据与代码"),
    ],
  },
];

export function templateByKey(key: string): SectionsTemplate | undefined {
  return SECTIONS_TEMPLATES.find((item) => item.key === key);
}

/**
 * 套用模板。
 *
 * ## 为什么保留用户的系统块之外的内容？—— 不保留
 *
 * 套模板是「重排板书」，半途换模板的人意图是「我一开始选错了」。
 * 保留旧区块会让两套结构叠在一起（两份「实验目的」），而用户看不出哪份是新的。
 * 因此调用方必须在**有内容时先确认**（`hasAnyContent`），确认后整份替换。
 */
export function applyTemplate(key: string): ExperimentSection[] {
  const template = templateByKey(key);
  return template ? template.build() : [];
}

/** 是否已有任何用户写过内容（用于「换模板会覆盖」的确认）。 */
export function hasAnyContent(sections: ExperimentSection[] | null | undefined): boolean {
  return (sections ?? []).some((section) => hasUserContent(section));
}
