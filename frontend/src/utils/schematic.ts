/**
 * 科研示意图的渲染核心（C3 / C4）。
 *
 * 从 `SchematicView.vue` 抽出来的原因只有一条：**折行逻辑必须能单独测**。
 * 折行是按字符宽度估算的，写错的后果是文字溢出框或碎成一堆短行，
 * 而这个错误在 960×540 的缩略预览里几乎看不出来 —— 只有导出 PNG
 * 放大了才会发现。所以它必须进单测，不能埋在组件里靠肉眼验。
 */

import {
  BODY_FONT,
  CANVAS_H,
  CANVAS_W,
  type SchematicTemplate,
} from "@/constants/schematics";

/** XML 转义。槽位是用户输入，SVG 是 XML，不转义会让整张图解析失败。 */
export function escapeXml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;");
}

/**
 * 按可用宽度折行。
 *
 * 中文按 1 个字宽、ASCII 按 0.55 字宽估算。比「按字符数均分」准得多：
 * `LPBF` 五个字符只有一个汉字宽，按字符数分会把英文行砍掉一半。
 *
 * 显式的 `\n` 视为强制换行（用户在 textarea 里按了回车就该换）。
 */
export function wrapText(
  text: string,
  width: number,
  size: number,
  maxLines = 99,
): string[] {
  const lines: string[] = [];
  for (const para of text.split("\n")) {
    let current = "";
    let used = 0;
    for (const ch of para) {
      const cw = /[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]/.test(ch) ? 1 : 0.55;
      const add = cw * size;
      if (used + add > width && current) {
        lines.push(current);
        current = ch;
        used = add;
      } else {
        current += ch;
        used += add;
      }
    }
    if (current) lines.push(current);
  }
  const kept = lines.slice(0, maxLines);
  // 截断时补省略号，别让用户以为文字丢了
  if (lines.length > maxLines && kept.length > 0) {
    const last = kept[kept.length - 1];
    kept[kept.length - 1] = `${last.slice(0, -1)}…`;
  }
  return kept;
}

/** 把若干行文字包成垂直居中的 tspan。 */
function tspans(attrs: string, lines: string[], lineHeight: number): string {
  const x = /x="([-\d.]+)"/.exec(attrs)?.[1] ?? "0";
  const first = -((lines.length - 1) * lineHeight) / 2;
  const body = lines
    .map(
      (line, index) =>
        `<tspan x="${x}" dy="${index === 0 ? first : lineHeight}">${escapeXml(line)}</tspan>`,
    )
    .join("");
  return `<text${attrs}>${body}</text>`;
}

export interface BuildSvgOptions {
  /** 模板 */
  template: SchematicTemplate;
  /** 各槽位的当前值 */
  values: Record<string, string>;
  /** 强调色 */
  accent: string;
  /** 缩放倍数，导出 PNG 用 2 */
  scale?: number;
}

/**
 * 生成完整 SVG 字符串。
 *
 * 预览与导出共用同一份 —— 各写一份必然出现「预览对、导出不对」。
 */
export function buildSvg({ template, values, accent, scale = 1 }: BuildSvgOptions): string {
  let body = template.body;

  for (const slot of template.slots) {
    const raw = (values[slot.key] ?? slot.value).trim();
    const lines = wrapText(raw || " ", slot.width, slot.size, slot.maxLines ?? 99);
    const pattern = new RegExp(`<text([^>]*)>\\{\\{${slot.key}\\}\\}</text>`, "g");
    body = body.replace(pattern, (_all, attrs: string) =>
      tspans(attrs, lines, Math.round(slot.size * 1.35)),
    );
  }

  // 兜底：模板里若有漏配的占位符，替成空而不是把 {{x}} 留在图上
  body = body.replace(/\{\{[a-zA-Z0-9_]+\}\}/g, "");
  body = body.replace(/#ACCENT#/g, accent).replace(/#INK#/g, "#1f2937");

  const w = Math.round(CANVAS_W * scale);
  const h = Math.round(CANVAS_H * scale);
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" ` +
    `viewBox="0 0 ${CANVAS_W} ${CANVAS_H}" font-family="${BODY_FONT}">` +
    `<rect width="${CANVAS_W}" height="${CANVAS_H}" fill="#ffffff"/>${body}</svg>`
  );
}

/** 取模板的默认值表。切模板时用它铺初值。 */
export function defaultValues(template: SchematicTemplate): Record<string, string> {
  const draft: Record<string, string> = {};
  for (const slot of template.slots) draft[slot.key] = slot.value;
  return draft;
}
