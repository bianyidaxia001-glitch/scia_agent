/**
 * 财大特色方向的图表示例数据（C5）。
 *
 * 11.15 会议 C5：「面向财大特色方向的图表模板：金融理论与政策分析、
 * 财务分析、营销 / 市场 / 电子商务」。
 *
 * ## 为什么做成「场景预设」而不是再加几种图型
 *
 * 图型解决的是「用什么形状」，场景解决的是「画什么」。同一个柱状图，
 * 财务人员要的是「各产品毛利率」，营销人员要的是「各渠道转化率」——
 * 形状一样，但标题、轴名、单位、数据量级完全不同。
 * 让用户自己在空白表里敲这些，等于让他先想清楚图表学，再想业务。
 *
 * ## 三个场景各自的图型搭配
 *
 * - **金融理论与政策分析**：系数图（基准回归）+ 平行趋势 → 实证论文的标准配置
 * - **财务分析**：折线（趋势）+ 饼图（结构）→ 杜邦分析的常见呈现
 * - **营销 / 市场 / 电子商务**：柱状（渠道对比）+ 折线（转化趋势）
 *
 * 数值都是**量级合理的示意值**，不是真实财报：
 * 毛利率在 20–40% 区间、转化率在 1–10% 区间、ROE 在 8–20% 区间。
 * 填 99.2 那种数值会让人一眼看出是假数据。
 */

export type ScenarioKind = "bar" | "line" | "pie" | "coef" | "event";

export interface ScenarioRow {
  category: string;
  a: number;
  b: number | null;
  c: number | null;
}

export interface ScenarioPreset {
  /** 图型 */
  kind: ScenarioKind;
  title: string;
  subtitle: string;
  xName: string;
  yName: string;
  series: [string, string, string];
  rows: ScenarioRow[];
}

export interface Scenario {
  id: string;
  name: string;
  /** 一句话说明「这份数据讲的是什么」 */
  hint: string;
  presets: ScenarioPreset[];
}

export const SCENARIOS: Scenario[] = [
  {
    id: "finance-policy",
    name: "金融政策分析",
    hint: "基准回归 + 平行趋势，实证论文的标准配置",
    presets: [
      {
        kind: "coef",
        title: "政策对企业违规的影响（基准回归）",
        subtitle: "DID · N = 3,847 · 控制企业与年份固定效应",
        xName: "变量",
        yName: "估计系数",
        series: ["估计值", "95% 置信下界", "95% 置信上界"],
        rows: [
          { category: "票据市场统一 × 处理组", a: -0.081, b: -0.132, c: -0.03 },
          { category: "企业规模", a: 0.214, b: 0.108, c: 0.32 },
          { category: "资产负债率", a: 0.156, b: 0.042, c: 0.27 },
          { category: "独立董事比例", a: -0.043, b: -0.121, c: 0.035 },
          { category: "产权性质（国企=1）", a: -0.098, b: -0.171, c: -0.025 },
        ],
      },
      {
        kind: "event",
        title: "平行趋势检验",
        subtitle: "以政策实施前一年为基期，虚线为零线",
        xName: "相对政策实施期",
        yName: "估计系数",
        series: ["估计值", "95% 置信下界", "95% 置信上界"],
        rows: [
          { category: "t-4", a: 0.012, b: -0.048, c: 0.072 },
          { category: "t-3", a: -0.021, b: -0.079, c: 0.037 },
          { category: "t-2", a: 0.008, b: -0.045, c: 0.061 },
          { category: "t", a: -0.064, b: -0.118, c: -0.01 },
          { category: "t+1", a: -0.089, b: -0.148, c: -0.03 },
          { category: "t+2", a: -0.102, b: -0.165, c: -0.039 },
          { category: "t+3", a: -0.115, b: -0.181, c: -0.049 },
        ],
      },
    ],
  },
  {
    id: "financial-report",
    name: "财务分析",
    hint: "盈利能力趋势 + 收入结构占比",
    presets: [
      {
        kind: "line",
        title: "近五年盈利能力趋势",
        subtitle: "单位：%　数据为示意值",
        xName: "年度",
        yName: "比率 / %",
        series: ["销售毛利率", "销售净利率", "净资产收益率"],
        rows: [
          { category: "2021", a: 28.4, b: 11.2, c: 14.6 },
          { category: "2022", a: 26.9, b: 9.8, c: 13.1 },
          { category: "2023", a: 30.2, b: 12.4, c: 15.8 },
          { category: "2024", a: 32.7, b: 13.9, c: 17.2 },
          { category: "2025", a: 34.1, b: 14.6, c: 18.3 },
        ],
      },
      {
        kind: "pie",
        title: "营业收入构成",
        subtitle: "单位：%　按业务板块拆分",
        xName: "业务板块",
        yName: "占营业收入比重",
        series: ["占比", "", ""],
        rows: [
          { category: "智能装备", a: 38.5, b: null, c: null },
          { category: "工业软件", a: 24.1, b: null, c: null },
          { category: "运维服务", a: 19.7, b: null, c: null },
          { category: "零部件销售", a: 12.4, b: null, c: null },
          { category: "其他", a: 5.3, b: null, c: null },
        ],
      },
    ],
  },
  {
    id: "marketing",
    name: "营销与电商",
    hint: "渠道获客对比 + 转化率趋势",
    presets: [
      {
        kind: "bar",
        title: "各渠道获客成本对比",
        subtitle: "单位：元 / 人　数据为示意值",
        xName: "获客渠道",
        yName: "获客成本 / 元",
        series: ["本期", "上期", "变化"],
        rows: [
          { category: "搜索引擎", a: 86.4, b: 92.1, c: -5.7 },
          { category: "信息流", a: 112.8, b: 104.3, c: 8.5 },
          { category: "内容种草", a: 64.2, b: 71.6, c: -7.4 },
          { category: "私域社群", a: 31.5, b: 33.2, c: -1.7 },
          { category: "线下地推", a: 148.9, b: 142.7, c: 6.2 },
        ],
      },
      {
        kind: "line",
        title: "月度转化率趋势",
        subtitle: "单位：%　访问→下单的转化率",
        xName: "月份",
        yName: "转化率 / %",
        series: ["整体", "移动端", "桌面端"],
        rows: [
          { category: "7 月", a: 3.8, b: 4.2, c: 2.9 },
          { category: "8 月", a: 4.1, b: 4.6, c: 3.1 },
          { category: "9 月", a: 4.6, b: 5.2, c: 3.4 },
          { category: "10 月", a: 5.9, b: 6.7, c: 4.2 },
          { category: "11 月", a: 7.3, b: 8.4, c: 5.1 },
        ],
      },
    ],
  },
];

/** 按 id 取场景。找不到返回第一组 —— 比返回 undefined 少一处空判断。 */
export function findScenario(id: string): Scenario {
  return SCENARIOS.find((item) => item.id === id) ?? SCENARIOS[0];
}
