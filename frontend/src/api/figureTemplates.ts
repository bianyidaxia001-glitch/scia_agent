/**
 * 图样式模板接口（D2）。
 *
 * ## 命名转换为什么在这一层
 *
 * 后端存 snake_case（`title_size`），前端 `FigureStyle` 是 camelCase（`titleSize`）。
 * 转换放这里而不是组件里，是因为「组件不关心传输格式」——
 * 一旦某个组件开始读 `style.title_size`，这个字段名就散进了视图层，
 * 后端改名时要 grep 全仓。
 */

import { http } from "@/api/http";
import type { FigureStyle, LegendPos, Ratio } from "@/types/figure";

/** 后端返回的样式（snake_case）。只在 api 层内部使用。 */
interface ApiStyle {
  title_size: number;
  axis_font_size: number;
  palette_index: number;
  legend_pos: string;
  show_label: boolean;
  show_grid_x: boolean;
  show_grid_y: boolean;
  bar_width: number;
  line_width: number;
  smooth: boolean;
  area: boolean;
  ratio: string;
}

/** 后端返回的一条模板。 */
export interface ApiFigureTemplate {
  id: string;
  name: string;
  style: ApiStyle;
  created_at: string;
  updated_at: string;
}

/** 前端用的一条模板（样式已转成 camelCase）。 */
export interface FigureTemplate {
  id: string;
  name: string;
  style: FigureStyle;
  updatedAt: string;
}

const BASE = "/figure-templates";

const LEGEND_POS: readonly LegendPos[] = ["top", "bottom", "right", "none"];
const RATIOS: readonly Ratio[] = ["16:9", "4:3", "1:1", "3:4"];

/**
 * snake_case → camelCase。
 *
 * ## 为什么不直接信任后端的枚举值

后端 schema 已经用 `Literal` 卡过一遍，理论上不会出现别的值。但如果哪天
后端加了第五种图例位置（如 `"inside"`）而前端还没跟上，直接赋给 `LegendPos`
会让 **TypeScript 之外的一切都正常** —— 运行时 ECharts 收到一个它不认识的值，
静默按默认处理。所以这里做一次收口：不认识就退回默认值。

代价是「后端加了新选项，前端要同步改」——这正确，前端本来就要为它加渲染。
 */
function toFigureStyle(raw: ApiStyle): FigureStyle {
  return {
    titleSize: raw.title_size,
    axisFontSize: raw.axis_font_size,
    paletteIndex: raw.palette_index,
    legendPos: LEGEND_POS.includes(raw.legend_pos as LegendPos)
      ? (raw.legend_pos as LegendPos)
      : "top",
    showLabel: raw.show_label,
    showGridX: raw.show_grid_x,
    showGridY: raw.show_grid_y,
    barWidth: raw.bar_width,
    lineWidth: raw.line_width,
    smooth: raw.smooth,
    area: raw.area,
    ratio: RATIOS.includes(raw.ratio as Ratio) ? (raw.ratio as Ratio) : "16:9",
  };
}

/** camelCase → snake_case（存的时候用）。 */
function toApiStyle(style: FigureStyle): ApiStyle {
  return {
    title_size: style.titleSize,
    axis_font_size: style.axisFontSize,
    palette_index: style.paletteIndex,
    legend_pos: style.legendPos,
    show_label: style.showLabel,
    show_grid_x: style.showGridX,
    show_grid_y: style.showGridY,
    bar_width: style.barWidth,
    line_width: style.lineWidth,
    smooth: style.smooth,
    area: style.area,
    ratio: style.ratio,
  };
}

function toTemplate(raw: ApiFigureTemplate): FigureTemplate {
  return {
    id: raw.id,
    name: raw.name,
    style: toFigureStyle(raw.style),
    updatedAt: raw.updated_at,
  };
}

/** 我的全部模板（最近更新倒序）。 */
export async function apiListFigureTemplates(): Promise<FigureTemplate[]> {
  const { data } = await http.get<ApiFigureTemplate[]>(BASE);
  return data.map(toTemplate);
}

/**
 * 保存一套（重名则覆盖）。
 *
 * 后端重名时返回 201（覆盖也是一次成功写入），所以这里不区分「新建」与「覆盖」。
 */
export async function apiSaveFigureTemplate(
  name: string,
  style: FigureStyle,
): Promise<FigureTemplate> {
  const { data } = await http.post<ApiFigureTemplate>(BASE, {
    name,
    style: toApiStyle(style),
  });
  return toTemplate(data);
}

/** 改名 / 改样式。两项都可选。 */
export async function apiUpdateFigureTemplate(
  id: string,
  payload: { name?: string; style?: FigureStyle },
): Promise<FigureTemplate> {
  const body: Record<string, unknown> = {};
  if (payload.name !== undefined) body.name = payload.name;
  if (payload.style !== undefined) body.style = toApiStyle(payload.style);
  const { data } = await http.patch<ApiFigureTemplate>(`${BASE}/${id}`, body);
  return toTemplate(data);
}

/** 删一套。 */
export async function apiDeleteFigureTemplate(id: string): Promise<void> {
  await http.delete(`${BASE}/${id}`);
}
