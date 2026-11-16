import { describe, expect, it } from "vitest";

import {
  CANVAS_H,
  CANVAS_W,
  SCHEMATIC_GROUPS,
  SCHEMATIC_TEMPLATES,
} from "@/constants/schematics";
import { buildSvg, defaultValues, escapeXml, wrapText } from "@/utils/schematic";

/**
 * 科研示意图（C3 工程原理图 / C4 建筑图）。
 *
 * 这里钉的是**模板自身的完整性**，不是某个模板长什么样。
 * 因为最容易出的错是「以后加模板时槽位和占位符对不上」：
 * 少配一个槽位 → 图上留一个 `{{x}}` 或者一段空白；
 * 多配一个槽位 → 右栏多一个改了没反应的输入框。
 * 这两种错在缩略预览里都几乎看不出来，只有导出放大了才发现。
 */

describe("escapeXml", () => {
  it("转义五个 XML 特殊字符", () => {
    expect(escapeXml("a & b < c > d \" e ' f")).toBe(
      "a &amp; b &lt; c &gt; d &quot; e &apos; f",
    );
  });

  it("& 必须最先转义，否则会把自己的产物再转一次", () => {
    // 先替换 < 再替换 & 的话，`<` 变成的 `&lt;` 会被二次转义成 `&amp;lt;`
    expect(escapeXml("<")).toBe("&lt;");
  });

  it("中文与数字原样保留", () => {
    expect(escapeXml("激光功率 200 W")).toBe("激光功率 200 W");
  });
});

describe("wrapText", () => {
  it("按宽度切行，每行不超宽", () => {
    // 一个汉字 14px 宽，100px 放得下 7 个字
    const lines = wrapText("一二三四五六七八九十一二三四五", 100, 14);
    expect(lines.length).toBeGreaterThan(1);
    for (const line of lines) {
      // 中文字宽 1×size，所以字符数就是宽度倍数
      expect([...line].length * 14).toBeLessThanOrEqual(100 + 14);
    }
  });

  it("ASCII 按 0.55 字宽算，同样宽度能放更多字符", () => {
    const cjk = wrapText("一".repeat(30), 100, 14);
    const ascii = wrapText("a".repeat(30), 100, 14);
    // 英文应该比中文少切几行（每行装的字符更多）
    expect(ascii.length).toBeLessThan(cjk.length);
  });

  it("显式换行符强制断行", () => {
    expect(wrapText("第一行\n第二行", 500, 14)).toEqual(["第一行", "第二行"]);
  });

  it("超过 maxLines 时截断并补省略号", () => {
    const lines = wrapText("一".repeat(50), 28, 14, 2);
    expect(lines).toHaveLength(2);
    expect(lines[1].endsWith("…")).toBe(true);
  });

  it("空字符串返回空数组，交给调用方兜底", () => {
    expect(wrapText("", 100, 14)).toEqual([]);
  });
});

describe("模板完整性", () => {
  it("每个模板的槽位都在 body 里有对应占位符", () => {
    for (const template of SCHEMATIC_TEMPLATES) {
      for (const slot of template.slots) {
        expect(
          template.body.includes(`{{${slot.key}}}`),
          `模板「${template.name}」的槽位 ${slot.key} 在 body 里没有 {{${slot.key}}} 占位符`,
        ).toBe(true);
      }
    }
  });

  it("body 里没有多余的占位符（防止槽位漏声明）", () => {
    for (const template of SCHEMATIC_TEMPLATES) {
      const declared = new Set(template.slots.map((slot) => slot.key));
      const found = [...template.body.matchAll(/\{\{([a-zA-Z0-9_]+)\}\}/g)].map(
        (match) => match[1],
      );
      for (const key of found) {
        expect(
          declared.has(key),
          `模板「${template.name}」的 body 用了 {{${key}}} 但没在 slots 里声明`,
        ).toBe(true);
      }
    }
  });

  it("每个模板都能渲染出完整 SVG，且不留占位符", () => {
    for (const template of SCHEMATIC_TEMPLATES) {
      const svg = buildSvg({
        template,
        values: defaultValues(template),
        accent: "#2563eb",
      });
      expect(svg.startsWith("<svg")).toBe(true);
      expect(svg.endsWith("</svg>")).toBe(true);
      expect(svg).not.toContain("{{");
      expect(svg).not.toContain("#ACCENT#");
      expect(svg).not.toContain("#INK#");
      // 白底矩形必须在，否则导出 PNG 是透明的
      expect(svg).toContain('fill="#ffffff"');
    }
  });

  it("分组名都在 SCHEMATIC_GROUPS 里，且每组至少一个模板", () => {
    for (const template of SCHEMATIC_TEMPLATES) {
      expect(
        SCHEMATIC_GROUPS.includes(template.group),
        `模板「${template.name}」的分组「${template.group}」不在 SCHEMATIC_GROUPS 里`,
      ).toBe(true);
    }
    for (const group of SCHEMATIC_GROUPS) {
      const count = SCHEMATIC_TEMPLATES.filter((item) => item.group === group).length;
      expect(count, `分组「${group}」没有任何模板`).toBeGreaterThan(0);
    }
  });

  it("模板 id 唯一（重复会让左栏点了没反应）", () => {
    const ids = SCHEMATIC_TEMPLATES.map((item) => item.id);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it("画布尺寸与常量一致", () => {
    for (const template of SCHEMATIC_TEMPLATES) {
      expect(template.width).toBe(CANVAS_W);
      expect(template.height).toBe(CANVAS_H);
    }
  });
});

describe("buildSvg", () => {
  const template = SCHEMATIC_TEMPLATES[0];

  it("scale 影响宽高但不影响 viewBox", () => {
    const at1 = buildSvg({ template, values: defaultValues(template), accent: "#2563eb" });
    const at2 = buildSvg({
      template,
      values: defaultValues(template),
      accent: "#2563eb",
      scale: 2,
    });
    expect(at1).toContain(`width="${CANVAS_W}" height="${CANVAS_H}"`);
    expect(at2).toContain(`width="${CANVAS_W * 2}" height="${CANVAS_H * 2}"`);
    expect(at1).toContain(`viewBox="0 0 ${CANVAS_W} ${CANVAS_H}"`);
    expect(at2).toContain(`viewBox="0 0 ${CANVAS_W} ${CANVAS_H}"`);
  });

  it("用户输入里的 & 被转义，不会破坏 XML", () => {
    const values = { ...defaultValues(template), title: "A & B <script>" };
    const svg = buildSvg({ template, values, accent: "#2563eb" });
    expect(svg).toContain("&amp;");
    expect(svg).not.toContain("<script>");
  });

  it("强调色被替换进模板，不残留占位符", () => {
    const svg = buildSvg({
      template,
      values: defaultValues(template),
      accent: "#ea580c",
    });
    expect(svg).toContain("#ea580c");
    expect(svg).not.toContain("#ACCENT#");
  });

  it("槽位改成空串时不留空白占位（兜底成空格）", () => {
    const values = defaultValues(template);
    for (const key of Object.keys(values)) values[key] = "";
    const svg = buildSvg({ template, values, accent: "#2563eb" });
    expect(svg).not.toContain("{{");
    expect(svg).not.toContain("undefined");
    expect(svg).not.toContain("null");
  });
});
