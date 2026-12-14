/**
 * 科研示意图模板库（C3 工程原理图 / C4 建筑图）。
 *
 * ## 为什么是「模板 + 填文字」而不是「自由画板」
 *
 * 需求方要的是「正儿八经、像论文里那种」的示意图。ECharts 是数据可视化库，
 * 画不了管路和剖面；要做自由矢量画板（fabric.js 那一类）工作量是模板方案的
 * 十倍以上，而交付期只剩两天。
 *
 * 模板方案的实际取舍：
 * - 用户改不了图形结构，只能填文字 —— 但 90% 的使用场景就是「换个名字」；
 * - 每个模板都是手写的 SVG，视觉上就是正经示意图，不是拼凑的方框；
 * - 导出 SVG 与 PNG 都能保真，插进 Word/PPT 不糊。
 *
 * ## 槽位（slot）的约定
 *
 * 模板里用 `{{key}}` 占位，渲染时替换成用户输入并自动折行。
 * 每个槽位声明 `width`（可用宽度 px）与 `size`（字号），折行时用它算每行字数。
 * **不要把 width 写成估算值** —— 写宽了文字会溢出框，写窄了会碎成一堆短行。
 *
 * 颜色统一走两个占位：`#ACCENT#`（强调色，随主题）与 `#INK#`（正文字色）。
 * 不写死在模板里，是为了让同一套模板能出冷色/暖色两种风格。
 */

export interface SchematicSlot {
  /** 模板里的占位名，与 `{{key}}` 对应 */
  key: string;
  /** 右栏显示的字段名 */
  label: string;
  /** 默认值 */
  value: string;
  /** 可用宽度（px），用于折行 */
  width: number;
  /** 字号（px） */
  size: number;
  /** 最多显示几行，超出的截断 */
  maxLines?: number;
}

export interface SchematicTemplate {
  id: string;
  name: string;
  /** 分组：决定左栏怎么排 */
  group: string;
  hint: string;
  width: number;
  height: number;
  slots: SchematicSlot[];
  /** SVG 源码（不含外层 <svg>，由视图统一包裹） */
  body: string;
}

/** 所有模板统一 960×540（16:9），与 PPT 页面比例一致，嵌进去不用缩放。 */
export const CANVAS_W = 960;
export const CANVAS_H = 540;

const BODY_FONT = "Microsoft YaHei, PingFang SC, sans-serif";

/** 一个带描边的圆角块。文字用 {{...}} 占位。 */
function box(
  x: number,
  y: number,
  w: number,
  h: number,
  fill: string,
  radius = 10,
): string {
  return `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${radius}" fill="${fill}" stroke="#cbd5e1" stroke-width="1.5"/>`;
}

/** 带箭头的直线（横向）。 */
function arrowH(x1: number, x2: number, y: number): string {
  return `<line x1="${x1}" y1="${y}" x2="${x2 - 9}" y2="${y}" stroke="#94a3b8" stroke-width="2"/>
<path d="M${x2 - 10} ${y - 5} L${x2} ${y} L${x2 - 10} ${y + 5} Z" fill="#94a3b8"/>`;
}

/** 带箭头的直线（纵向）。 */
function arrowV(y1: number, y2: number, x: number): string {
  return `<line x1="${x}" y1="${y1}" x2="${x}" y2="${y2 - 9}" stroke="#94a3b8" stroke-width="2"/>
<path d="M${x - 5} ${y2 - 10} L${x} ${y2} L${x + 5} ${y2 - 10} Z" fill="#94a3b8"/>`;
}

/* ---------------------------------------------------------------- 工艺流程 */

const flowH: SchematicTemplate = {
  id: "flow-h",
  name: "工艺流程（四步）",
  group: "工艺流程",
  hint: "原料 → 处理 → 检测 → 成品，横向单链",
  width: CANVAS_W,
  height: CANVAS_H,
  slots: [
    { key: "title", label: "总标题", value: "激光粉末床熔融工艺流程", width: 700, size: 26 },
    { key: "s1", label: "步骤 1", value: "粉末准备", width: 150, size: 19 },
    { key: "d1", label: "步骤 1 说明", value: "粒径 15–53 μm\n球形度 > 0.9", width: 150, size: 13, maxLines: 2 },
    { key: "s2", label: "步骤 2", value: "铺粉与熔化", width: 150, size: 19 },
    { key: "d2", label: "步骤 2 说明", value: "层厚 30 μm\n激光功率 200 W", width: 150, size: 13, maxLines: 2 },
    { key: "s3", label: "步骤 3", value: "去应力退火", width: 150, size: 19 },
    { key: "d3", label: "步骤 3 说明", value: "550 ℃ / 2 h\n随炉冷却", width: 150, size: 13, maxLines: 2 },
    { key: "s4", label: "步骤 4", value: "性能检测", width: 150, size: 19 },
    { key: "d4", label: "步骤 4 说明", value: "致密度 / 硬度\n拉伸性能", width: 150, size: 13, maxLines: 2 },
  ],
  body: `
    <text x="480" y="70" text-anchor="middle" font-size="26" font-weight="600" fill="#INK#">{{title}}</text>
    ${box(60, 170, 180, 120, "#f8fafc")}
    ${box(290, 170, 180, 120, "#ACCENT#")}
    ${box(520, 170, 180, 120, "#f8fafc")}
    ${box(750, 170, 180, 120, "#f8fafc")}
    ${arrowH(240, 290, 230)}
    ${arrowH(470, 520, 230)}
    ${arrowH(700, 750, 230)}
    <text x="150" y="212" text-anchor="middle" font-size="19" font-weight="600" fill="#INK#">{{s1}}</text>
    <text x="150" y="248" text-anchor="middle" font-size="13" fill="#64748b">{{d1}}</text>
    <text x="380" y="212" text-anchor="middle" font-size="19" font-weight="600" fill="#INK#">{{s2}}</text>
    <text x="380" y="248" text-anchor="middle" font-size="13" fill="#475569">{{d2}}</text>
    <text x="610" y="212" text-anchor="middle" font-size="19" font-weight="600" fill="#INK#">{{s3}}</text>
    <text x="610" y="248" text-anchor="middle" font-size="13" fill="#64748b">{{d3}}</text>
    <text x="840" y="212" text-anchor="middle" font-size="19" font-weight="600" fill="#INK#">{{s4}}</text>
    <text x="840" y="248" text-anchor="middle" font-size="13" fill="#64748b">{{d4}}</text>
    <text x="60" y="340" font-size="13" fill="#94a3b8">注：虚线框内为关键工艺窗口，调整参数时优先保证该步稳定。</text>
    <rect x="285" y="165" width="190" height="130" rx="10" fill="none" stroke="#ACCENT#" stroke-width="2" stroke-dasharray="6 4"/>
  `,
};

const flowV: SchematicTemplate = {
  id: "flow-v",
  name: "纵向流程（五步）",
  group: "工艺流程",
  hint: "自上而下五步，适合步骤多、文字长",
  width: CANVAS_W,
  height: CANVAS_H,
  slots: [
    { key: "title", label: "总标题", value: "文献处理流水线", width: 700, size: 24 },
    { key: "s1", label: "步骤 1", value: "入库与查重", width: 320, size: 17 },
    { key: "s2", label: "步骤 2", value: "元数据抽取", width: 320, size: 17 },
    { key: "s3", label: "步骤 3", value: "正文分块与向量化", width: 320, size: 17 },
    { key: "s4", label: "步骤 4", value: "指标与参数抽取", width: 320, size: 17 },
    { key: "s5", label: "步骤 5", value: "入图谱与检索", width: 320, size: 17 },
    { key: "note", label: "右侧说明", value: "每步失败可单独重试，不影响已完成的部分", width: 220, size: 13, maxLines: 3 },
  ],
  body: `
    <text x="480" y="58" text-anchor="middle" font-size="24" font-weight="600" fill="#INK#">{{title}}</text>
    ${[0, 1, 2, 3, 4].map((i) => box(240, 90 + i * 82, 360, 58, i === 2 ? "#ACCENT#" : "#f8fafc")).join("\n    ")}
    ${[0, 1, 2, 3].map((i) => arrowV(148 + i * 82, 172 + i * 82, 420)).join("\n    ")}
    <text x="420" y="126" text-anchor="middle" font-size="17" font-weight="600" fill="#INK#">{{s1}}</text>
    <text x="420" y="208" text-anchor="middle" font-size="17" font-weight="600" fill="#INK#">{{s2}}</text>
    <text x="420" y="290" text-anchor="middle" font-size="17" font-weight="600" fill="#INK#">{{s3}}</text>
    <text x="420" y="372" text-anchor="middle" font-size="17" font-weight="600" fill="#INK#">{{s4}}</text>
    <text x="420" y="454" text-anchor="middle" font-size="17" font-weight="600" fill="#INK#">{{s5}}</text>
    <rect x="650" y="240" width="260" height="100" rx="8" fill="#fffbeb" stroke="#fcd34d" stroke-width="1.5"/>
    <text x="672" y="272" font-size="13" fill="#92400e">{{note}}</text>
    <line x1="600" y1="290" x2="650" y2="290" stroke="#fbbf24" stroke-width="1.5" stroke-dasharray="4 3"/>
  `,
};

/* ------------------------------------------------------------ 系统与结构 */

const archLayers: SchematicTemplate = {
  id: "arch-layers",
  name: "分层架构（三层）",
  group: "系统与结构",
  hint: "表现层 / 服务层 / 数据层，各层三个模块",
  width: CANVAS_W,
  height: CANVAS_H,
  slots: [
    { key: "title", label: "总标题", value: "系统总体架构", width: 700, size: 25 },
    { key: "l1", label: "第一层名", value: "表现层", width: 96, size: 17 },
    { key: "m11", label: "模块 1-1", value: "Web 前端", width: 150, size: 15 },
    { key: "m12", label: "模块 1-2", value: "移动端", width: 150, size: 15 },
    { key: "m13", label: "模块 1-3", value: "开放接口", width: 150, size: 15 },
    { key: "l2", label: "第二层名", value: "服务层", width: 96, size: 17 },
    { key: "m21", label: "模块 2-1", value: "检索服务", width: 150, size: 15 },
    { key: "m22", label: "模块 2-2", value: "抽取服务", width: 150, size: 15 },
    { key: "m23", label: "模块 2-3", value: "图谱服务", width: 150, size: 15 },
    { key: "l3", label: "第三层名", value: "数据层", width: 96, size: 17 },
    { key: "m31", label: "模块 3-1", value: "关系数据库", width: 150, size: 15 },
    { key: "m32", label: "模块 3-2", value: "向量库", width: 150, size: 15 },
    { key: "m33", label: "模块 3-3", value: "对象存储", width: 150, size: 15 },
  ],
  body: `
    <text x="480" y="60" text-anchor="middle" font-size="25" font-weight="600" fill="#INK#">{{title}}</text>
    ${[0, 1, 2].map((i) => box(60, 110 + i * 140, 840, 110, i === 1 ? "#f1f5f9" : "#f8fafc", 12)).join("\n    ")}
    ${[0, 1, 2].map((i) => box(80, 140 + i * 140, 110, 50, i === 1 ? "#ACCENT#" : "#e2e8f0", 8)).join("\n    ")}
    <text x="135" y="172" text-anchor="middle" font-size="17" font-weight="600" fill="#INK#">{{l1}}</text>
    <text x="135" y="312" text-anchor="middle" font-size="17" font-weight="600" fill="#INK#">{{l2}}</text>
    <text x="135" y="452" text-anchor="middle" font-size="17" font-weight="600" fill="#INK#">{{l3}}</text>
    ${[0, 1, 2].map((i) => [0, 1, 2].map((j) => box(230 + j * 215, 140 + i * 140, 190, 50, "#ffffff", 8)).join("\n    ")).join("\n    ")}
    <text x="325" y="172" text-anchor="middle" font-size="15" fill="#334155">{{m11}}</text>
    <text x="540" y="172" text-anchor="middle" font-size="15" fill="#334155">{{m12}}</text>
    <text x="755" y="172" text-anchor="middle" font-size="15" fill="#334155">{{m13}}</text>
    <text x="325" y="312" text-anchor="middle" font-size="15" fill="#334155">{{m21}}</text>
    <text x="540" y="312" text-anchor="middle" font-size="15" fill="#334155">{{m22}}</text>
    <text x="755" y="312" text-anchor="middle" font-size="15" fill="#334155">{{m23}}</text>
    <text x="325" y="452" text-anchor="middle" font-size="15" fill="#334155">{{m31}}</text>
    <text x="540" y="452" text-anchor="middle" font-size="15" fill="#334155">{{m32}}</text>
    <text x="755" y="452" text-anchor="middle" font-size="15" fill="#334155">{{m33}}</text>
  `,
};

const moduleTree: SchematicTemplate = {
  id: "module-tree",
  name: "模块关系树",
  group: "系统与结构",
  hint: "一个根节点 + 三个子节点，各带说明",
  width: CANVAS_W,
  height: CANVAS_H,
  slots: [
    { key: "root", label: "根节点", value: "科研辅助平台", width: 200, size: 18 },
    { key: "c1", label: "分支 1", value: "文献能力", width: 170, size: 16 },
    { key: "c1d", label: "分支 1 说明", value: "检索 / 翻译 / 总结", width: 170, size: 12, maxLines: 2 },
    { key: "c2", label: "分支 2", value: "分析能力", width: 170, size: 16 },
    { key: "c2d", label: "分支 2 说明", value: "抽取 / 图谱 / 对比", width: 170, size: 12, maxLines: 2 },
    { key: "c3", label: "分支 3", value: "产出能力", width: 170, size: 16 },
    { key: "c3d", label: "分支 3 说明", value: "写作 / 绘图 / 汇报", width: 170, size: 12, maxLines: 2 },
  ],
  body: `
    ${box(370, 60, 220, 62, "#ACCENT#", 10)}
    <text x="480" y="98" text-anchor="middle" font-size="18" font-weight="600" fill="#INK#">{{root}}</text>
    <line x1="480" y1="122" x2="480" y2="170" stroke="#94a3b8" stroke-width="2"/>
    <line x1="180" y1="170" x2="780" y2="170" stroke="#94a3b8" stroke-width="2"/>
    ${[0, 1, 2].map((i) => `<line x1="${180 + i * 300}" y1="170" x2="${180 + i * 300}" y2="205" stroke="#94a3b8" stroke-width="2"/>
    <path d="M${175 + i * 300} 195 L${180 + i * 300} 205 L${185 + i * 300} 195 Z" fill="#94a3b8"/>`).join("\n    ")}
    ${[0, 1, 2].map((i) => box(75 + i * 300, 210, 210, 96, "#f8fafc", 10)).join("\n    ")}
    <text x="180" y="248" text-anchor="middle" font-size="16" font-weight="600" fill="#INK#">{{c1}}</text>
    <text x="180" y="276" text-anchor="middle" font-size="12" fill="#64748b">{{c1d}}</text>
    <text x="480" y="248" text-anchor="middle" font-size="16" font-weight="600" fill="#INK#">{{c2}}</text>
    <text x="480" y="276" text-anchor="middle" font-size="12" fill="#64748b">{{c2d}}</text>
    <text x="780" y="248" text-anchor="middle" font-size="16" font-weight="600" fill="#INK#">{{c3}}</text>
    <text x="780" y="276" text-anchor="middle" font-size="12" fill="#64748b">{{c3d}}</text>
    <rect x="60" y="380" width="840" height="100" rx="8" fill="#f8fafc" stroke="#e2e8f0" stroke-width="1"/>
    <text x="480" y="420" text-anchor="middle" font-size="14" fill="#475569">三大能力共用同一套文献库与用户权限体系</text>
    <text x="480" y="448" text-anchor="middle" font-size="13" fill="#94a3b8">（如需修改说明文字，请到右侧字段中编辑对应项）</text>
  `,
};

/* ------------------------------------------------------------ 建筑与空间 */

const floorPlan: SchematicTemplate = {
  id: "floor-plan",
  name: "平面布置示意",
  group: "建筑与空间",
  hint: "一个房间划分四个功能区，带尺寸标注",
  width: CANVAS_W,
  height: CANVAS_H,
  slots: [
    { key: "title", label: "总标题", value: "实验室平面布置示意", width: 700, size: 24 },
    { key: "r1", label: "区域 1", value: "设备区", width: 190, size: 17 },
    { key: "r1d", label: "区域 1 尺寸", value: "6.0 × 4.5 m", width: 190, size: 13 },
    { key: "r2", label: "区域 2", value: "操作区", width: 190, size: 17 },
    { key: "r2d", label: "区域 2 尺寸", value: "6.0 × 3.0 m", width: 190, size: 13 },
    { key: "r3", label: "区域 3", value: "样品存放", width: 190, size: 17 },
    { key: "r3d", label: "区域 3 尺寸", value: "4.5 × 3.0 m", width: 190, size: 13 },
    { key: "r4", label: "区域 4", value: "数据处理", width: 190, size: 17 },
    { key: "r4d", label: "区域 4 尺寸", value: "4.5 × 4.5 m", width: 190, size: 13 },
    { key: "dim", label: "总尺寸标注", value: "总尺寸 10.5 × 7.5 m", width: 700, size: 14 },
  ],
  body: `
    <text x="480" y="58" text-anchor="middle" font-size="24" font-weight="600" fill="#INK#">{{title}}</text>
    <rect x="90" y="90" width="780" height="360" fill="#ffffff" stroke="#334155" stroke-width="3"/>
    <line x1="90" y1="270" x2="870" y2="270" stroke="#334155" stroke-width="2.5"/>
    <line x1="510" y1="90" x2="510" y2="450" stroke="#334155" stroke-width="2.5"/>
    <rect x="94" y="94" width="412" height="172" fill="#ACCENT#" opacity="0.18"/>
    ${box(100, 100, 400, 160, "none")}
    <text x="300" y="176" text-anchor="middle" font-size="17" font-weight="600" fill="#INK#">{{r1}}</text>
    <text x="300" y="204" text-anchor="middle" font-size="13" fill="#475569">{{r1d}}</text>
    ${box(100, 278, 400, 166, "none")}
    <text x="300" y="356" text-anchor="middle" font-size="17" font-weight="600" fill="#INK#">{{r2}}</text>
    <text x="300" y="384" text-anchor="middle" font-size="13" fill="#475569">{{r2d}}</text>
    ${box(520, 100, 340, 160, "none")}
    <text x="690" y="176" text-anchor="middle" font-size="17" font-weight="600" fill="#INK#">{{r3}}</text>
    <text x="690" y="204" text-anchor="middle" font-size="13" fill="#475569">{{r3d}}</text>
    ${box(520, 278, 340, 340 - 172, "none")}
    <text x="690" y="356" text-anchor="middle" font-size="17" font-weight="600" fill="#INK#">{{r4}}</text>
    <text x="690" y="384" text-anchor="middle" font-size="13" fill="#475569">{{r4d}}</text>
    <line x1="90" y1="470" x2="870" y2="470" stroke="#64748b" stroke-width="1"/>
    <line x1="90" y1="464" x2="90" y2="476" stroke="#64748b" stroke-width="1"/>
    <line x1="870" y1="464" x2="870" y2="476" stroke="#64748b" stroke-width="1"/>
    <text x="480" y="500" text-anchor="middle" font-size="14" fill="#475569">{{dim}}</text>
    <line x1="900" y1="90" x2="900" y2="450" stroke="#64748b" stroke-width="1"/>
    <line x1="894" y1="90" x2="906" y2="90" stroke="#64748b" stroke-width="1"/>
    <line x1="894" y1="450" x2="906" y2="450" stroke="#64748b" stroke-width="1"/>
    <text x="890" y="276" text-anchor="end" font-size="12" fill="#94a3b8">进深</text>
  `,
};

const sectionView: SchematicTemplate = {
  id: "section",
  name: "剖面分层示意",
  group: "建筑与空间",
  hint: "四层堆叠，左侧标注层名与厚度",
  width: CANVAS_W,
  height: CANVAS_H,
  slots: [
    { key: "title", label: "总标题", value: "屋面构造剖面示意", width: 700, size: 24 },
    { key: "l1", label: "第 1 层", value: "细石混凝土保护层", width: 240, size: 15 },
    { key: "t1", label: "第 1 层厚度", value: "40 mm", width: 80, size: 13 },
    { key: "l2", label: "第 2 层", value: "SBS 改性沥青防水层", width: 240, size: 15 },
    { key: "t2", label: "第 2 层厚度", value: "4 mm", width: 80, size: 13 },
    { key: "l3", label: "第 3 层", value: "挤塑聚苯板保温层", width: 240, size: 15 },
    { key: "t3", label: "第 3 层厚度", value: "60 mm", width: 80, size: 13 },
    { key: "l4", label: "第 4 层", value: "钢筋混凝土结构层", width: 240, size: 15 },
    { key: "t4", label: "第 4 层厚度", value: "120 mm", width: 80, size: 13 },
  ],
  body: `
    <text x="480" y="58" text-anchor="middle" font-size="24" font-weight="600" fill="#INK#">{{title}}</text>
    <rect x="200" y="100" width="560" height="58" fill="#e2e8f0" stroke="#334155" stroke-width="1.5"/>
    <rect x="200" y="158" width="560" height="42" fill="#1f2937" opacity="0.75" stroke="#334155" stroke-width="1.5"/>
    <rect x="200" y="200" width="560" height="86" fill="#ACCENT#" opacity="0.35" stroke="#334155" stroke-width="1.5"/>
    <rect x="200" y="286" width="560" height="130" fill="#cbd5e1" stroke="#334155" stroke-width="1.5"/>
    ${[0, 1, 2, 3, 4, 5].map((i) => `<circle cx="${240 + i * 95}" cy="${320 + (i % 2) * 34}" r="9" fill="#94a3b8" stroke="#64748b" stroke-width="1"/>`).join("\n    ")}
    <line x1="130" y1="100" x2="130" y2="416" stroke="#64748b" stroke-width="1"/>
    <line x1="124" y1="100" x2="136" y2="100" stroke="#64748b" stroke-width="1"/>
    <line x1="124" y1="416" x2="136" y2="416" stroke="#64748b" stroke-width="1"/>
    <line x1="180" y1="129" x2="200" y2="129" stroke="#94a3b8" stroke-width="1" stroke-dasharray="3 2"/>
    <text x="300" y="134" font-size="15" fill="#1f2937">{{l1}}</text>
    <text x="800" y="134" font-size="13" fill="#475569">{{t1}}</text>
    <line x1="180" y1="179" x2="200" y2="179" stroke="#94a3b8" stroke-width="1" stroke-dasharray="3 2"/>
    <text x="300" y="184" font-size="15" fill="#ffffff">{{l2}}</text>
    <text x="800" y="184" font-size="13" fill="#475569">{{t2}}</text>
    <line x1="180" y1="243" x2="200" y2="243" stroke="#94a3b8" stroke-width="1" stroke-dasharray="3 2"/>
    <text x="300" y="248" font-size="15" fill="#1f2937">{{l3}}</text>
    <text x="800" y="248" font-size="13" fill="#475569">{{t3}}</text>
    <line x1="180" y1="351" x2="200" y2="351" stroke="#94a3b8" stroke-width="1" stroke-dasharray="3 2"/>
    <text x="300" y="356" font-size="15" fill="#1f2937">{{l4}}</text>
    <text x="800" y="356" font-size="13" fill="#475569">{{t4}}</text>
    <text x="196" y="452" text-anchor="end" font-size="13" fill="#64748b">构造层次</text>
    <text x="800" y="452" text-anchor="middle" font-size="13" fill="#64748b">厚度</text>
  `,
};

/* ------------------------------------------------------------------ 通用 */

const causeChain: SchematicTemplate = {
  id: "cause-chain",
  name: "因果链（三段）",
  group: "通用",
  hint: "自变量 → 中介机制 → 因变量，下方带调节变量",
  width: CANVAS_W,
  height: CANVAS_H,
  slots: [
    { key: "title", label: "总标题", value: "作用机制示意", width: 760, size: 24 },
    { key: "x", label: "自变量", value: "票据市场统一", width: 200, size: 17 },
    { key: "m", label: "中介变量", value: "融资约束", width: 200, size: 17 },
    { key: "y", label: "因变量", value: "企业信息披露质量", width: 200, size: 17 },
    { key: "p1", label: "路径 1 标注", value: "H1 (+) ", width: 180, size: 13 },
    { key: "p2", label: "路径 2 标注", value: "H2 (−)", width: 180, size: 13 },
    { key: "w", label: "调节变量", value: "产权性质", width: 200, size: 15 },
    { key: "wp", label: "调节标注", value: "H3 调节", width: 120, size: 12 },
  ],
  body: `
    <text x="480" y="62" text-anchor="middle" font-size="24" font-weight="600" fill="#INK#">{{title}}</text>
    ${box(70, 200, 230, 90, "#f8fafc", 10)}
    ${box(365, 200, 230, 90, "#ACCENT#", 10)}
    ${box(660, 200, 230, 90, "#f8fafc", 10)}
    <text x="185" y="252" text-anchor="middle" font-size="17" font-weight="600" fill="#INK#">{{x}}</text>
    <text x="480" y="252" text-anchor="middle" font-size="17" font-weight="600" fill="#INK#">{{m}}</text>
    <text x="775" y="252" text-anchor="middle" font-size="17" font-weight="600" fill="#INK#">{{y}}</text>
    ${arrowH(300, 365, 245)}
    ${arrowH(595, 660, 245)}
    <text x="332" y="232" text-anchor="middle" font-size="13" fill="#475569">{{p1}}</text>
    <text x="627" y="232" text-anchor="middle" font-size="13" fill="#475569">{{p2}}</text>
    ${box(365, 380, 230, 66, "#fffbeb", 10)}
    <text x="480" y="420" text-anchor="middle" font-size="15" font-weight="600" fill="#92400e">{{w}}</text>
    <line x1="480" y1="380" x2="480" y2="300" stroke="#fbbf24" stroke-width="2" stroke-dasharray="6 4"/>
    <path d="M475 310 L480 300 L485 310 Z" fill="#fbbf24"/>
    <text x="500" y="352" font-size="12" fill="#b45309">{{wp}}</text>
    <text x="480" y="490" text-anchor="middle" font-size="13" fill="#94a3b8">实线为直接路径，虚线为调节作用</text>
  `,
};

const compareTwo: SchematicTemplate = {
  id: "compare",
  name: "左右方案对比",
  group: "通用",
  hint: "两个方案并列，各三条要点 + 结论条",
  width: CANVAS_W,
  height: CANVAS_H,
  slots: [
    { key: "title", label: "总标题", value: "两种工艺路线对比", width: 760, size: 24 },
    { key: "a", label: "方案 A 名", value: "激光粉末床熔融", width: 320, size: 19 },
    { key: "a1", label: "A 要点 1", value: "成形精度高，最小壁厚 0.4 mm", width: 320, size: 13 },
    { key: "a2", label: "A 要点 2", value: "适合复杂内流道结构", width: 320, size: 13 },
    { key: "a3", label: "A 要点 3", value: "单件成本较高，效率偏低", width: 320, size: 13 },
    { key: "b", label: "方案 B 名", value: "传统铸造 + 机加", width: 320, size: 19 },
    { key: "b1", label: "B 要点 1", value: "批量成本低，效率高", width: 320, size: 13 },
    { key: "b2", label: "B 要点 2", value: "内流道与薄壁受限", width: 320, size: 13 },
    { key: "b3", label: "B 要点 3", value: "表面质量依赖后续加工", width: 320, size: 13 },
    { key: "conc", label: "结论条", value: "结论：小批量复杂结构选 A，大批量简单件选 B", width: 800, size: 15 },
  ],
  body: `
    <text x="480" y="62" text-anchor="middle" font-size="24" font-weight="600" fill="#INK#">{{title}}</text>
    ${box(70, 100, 390, 300, "#f8fafc", 12)}
    ${box(500, 100, 390, 300, "#f8fafc", 12)}
    <rect x="70" y="100" width="390" height="54" rx="12" fill="#ACCENT#"/>
    <rect x="70" y="140" width="390" height="14" fill="#ACCENT#"/>
    <text x="265" y="136" text-anchor="middle" font-size="19" font-weight="600" fill="#INK#">{{a}}</text>
    <rect x="500" y="100" width="390" height="54" rx="12" fill="#e2e8f0"/>
    <rect x="500" y="140" width="390" height="14" fill="#e2e8f0"/>
    <text x="695" y="136" text-anchor="middle" font-size="19" font-weight="600" fill="#1f2937">{{b}}</text>
    ${[0, 1, 2].map((i) => `<circle cx="100" cy="${196 + i * 62}" r="4" fill="#64748b"/><circle cx="530" cy="${196 + i * 62}" r="4" fill="#64748b"/>`).join("\n    ")}
    <text x="118" y="${200 + 0 * 62}" font-size="13" fill="#334155">{{a1}}</text>
    <text x="118" y="${200 + 1 * 62}" font-size="13" fill="#334155">{{a2}}</text>
    <text x="118" y="${200 + 2 * 62}" font-size="13" fill="#334155">{{a3}}</text>
    <text x="548" y="${200 + 0 * 62}" font-size="13" fill="#334155">{{b1}}</text>
    <text x="548" y="${200 + 1 * 62}" font-size="13" fill="#334155">{{b2}}</text>
    <text x="548" y="${200 + 2 * 62}" font-size="13" fill="#334155">{{b3}}</text>
    <rect x="70" y="430" width="820" height="60" rx="10" fill="#f1f5f9" stroke="#cbd5e1" stroke-width="1.5"/>
    <text x="480" y="466" text-anchor="middle" font-size="15" font-weight="600" fill="#334155">{{conc}}</text>
  `,
};

const timeline: SchematicTemplate = {
  id: "timeline",
  name: "时间轴（四节点）",
  group: "通用",
  hint: "横向时间轴，节点上下交错标注",
  width: CANVAS_W,
  height: CANVAS_H,
  slots: [
    { key: "title", label: "总标题", value: "研究进度安排", width: 760, size: 24 },
    { key: "t1", label: "节点 1 时间", value: "第 1–2 周", width: 150, size: 15 },
    { key: "e1", label: "节点 1 事件", value: "完成文献调研", width: 170, size: 13, maxLines: 2 },
    { key: "t2", label: "节点 2 时间", value: "第 3–5 周", width: 150, size: 15 },
    { key: "e2", label: "节点 2 事件", value: "工艺参数预实验", width: 170, size: 13, maxLines: 2 },
    { key: "t3", label: "节点 3 时间", value: "第 6–9 周", width: 150, size: 15 },
    { key: "e3", label: "节点 3 事件", value: "正式实验与表征", width: 170, size: 13, maxLines: 2 },
    { key: "t4", label: "节点 4 时间", value: "第 10–12 周", width: 150, size: 15 },
    { key: "e4", label: "节点 4 事件", value: "数据分析与成文", width: 170, size: 13, maxLines: 2 },
  ],
  body: `
    <text x="480" y="62" text-anchor="middle" font-size="24" font-weight="600" fill="#INK#">{{title}}</text>
    <line x1="90" y1="270" x2="870" y2="270" stroke="#cbd5e1" stroke-width="3"/>
    ${[0, 1, 2, 3].map((i) => `<circle cx="${160 + i * 213}" cy="270" r="11" fill="${i === 1 ? "#ACCENT#" : "#ffffff"}" stroke="#475569" stroke-width="2.5"/>`).join("\n    ")}
    ${[0, 1, 2, 3].map((i) => (i % 2 === 0
    ? `<line x1="${160 + i * 213}" y1="259" x2="${160 + i * 213}" y2="190" stroke="#94a3b8" stroke-width="1.5"/>`
    : `<line x1="${160 + i * 213}" y1="281" x2="${160 + i * 213}" y2="350" stroke="#94a3b8" stroke-width="1.5"/>`)).join("\n    ")}
    <text x="160" y="176" text-anchor="middle" font-size="15" font-weight="600" fill="#1f2937">{{t1}}</text>
    <text x="160" y="150" text-anchor="middle" font-size="13" fill="#475569">{{e1}}</text>
    <text x="373" y="378" text-anchor="middle" font-size="15" font-weight="600" fill="#1f2937">{{t2}}</text>
    <text x="373" y="404" text-anchor="middle" font-size="13" fill="#475569">{{e2}}</text>
    <text x="586" y="176" text-anchor="middle" font-size="15" font-weight="600" fill="#1f2937">{{t3}}</text>
    <text x="586" y="150" text-anchor="middle" font-size="13" fill="#475569">{{e3}}</text>
    <text x="799" y="378" text-anchor="middle" font-size="15" font-weight="600" fill="#1f2937">{{t4}}</text>
    <text x="799" y="404" text-anchor="middle" font-size="13" fill="#475569">{{e4}}</text>
  `,
};

export const SCHEMATIC_TEMPLATES: SchematicTemplate[] = [
  flowH,
  flowV,
  archLayers,
  moduleTree,
  floorPlan,
  sectionView,
  causeChain,
  compareTwo,
  timeline,
];

/** 左栏分组顺序。固定而不是按出现顺序 —— 免得以后加模板打乱分组位置。 */
export const SCHEMATIC_GROUPS = ["工艺流程", "系统与结构", "建筑与空间", "通用"];

export { BODY_FONT };
