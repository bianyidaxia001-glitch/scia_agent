/**
 * Markdown 去标记（B4-18 收尾）。
 *
 * 判据核心只有一条：**输出里不能再出现 `#` / `**` / `[文字](url)` 这类语法符号**，
 * 但内容一个字都不能丢。这两条互相拉扯的地方（比如 `_` 既是下划线又是斜体标记）
 * 全在下面的用例里钉住。
 */
import { describe, expect, it } from "vitest";

import { stripMarkdown } from "@/utils/markdownPlain";

describe("stripMarkdown：标题与结构", () => {
  it("标题井号去掉，文字留着", () => {
    expect(stripMarkdown("## 扫描速度对致密度的影响")).toBe("扫描速度对致密度的影响");
    expect(stripMarkdown("### 1. 作用机制")).toBe("1. 作用机制");
  });

  it("引用符号去掉", () => {
    expect(stripMarkdown("> 引用自片段 #3")).toBe("引用自片段 #3");
  });

  it("无序列表符号去掉，多行接成一句", () => {
    expect(stripMarkdown("- 甲\n- 乙\n- 丙")).toBe("甲 乙 丙");
  });

  it("有序列表符号去掉", () => {
    expect(stripMarkdown("1. 第一步\n2. 第二步")).toBe("第一步 第二步");
  });

  it("分隔线与表格分隔行整行丢掉", () => {
    expect(stripMarkdown("上文\n---\n下文")).toBe("上文 下文");
    expect(stripMarkdown("| a | b |\n|---|---|\n| 1 | 2 |")).toBe("a · b 1 · 2");
  });

  it("空行不产生多余空格", () => {
    expect(stripMarkdown("第一段\n\n第二段")).toBe("第一段 第二段");
  });
});

describe("stripMarkdown：行内标记", () => {
  it("加粗与斜体去掉", () => {
    expect(stripMarkdown("**作用机制**与*间接*影响")).toBe("作用机制与间接影响");
  });

  it("粗斜三重星号也清得干净", () => {
    expect(stripMarkdown("***很重要***")).toBe("很重要");
  });

  it("下划线强调去掉，但 snake_case 不动", () => {
    // `_x_` 是强调；`scan_speed` 里的下划线是标识符的一部分
    expect(stripMarkdown("_斜体_ 与 scan_speed")).toBe("斜体 与 scan_speed");
  });

  it("行内代码的反引号去掉、内容留着", () => {
    expect(stripMarkdown("参数 `layer_thickness` 为 30μm")).toBe(
      "参数 layer_thickness 为 30μm",
    );
  });

  it("删除线去掉标记，**内容留着**（不丢字）", () => {
    // 渲染时带删除线的「旧的」+「新的」；去掉标记后两段都还在。
    // 去掉内容等于「替他删了一段话」，预览不该做这个决定
    expect(stripMarkdown("~~旧的~~新的")).toBe("旧的新的");
  });
});

describe("stripMarkdown：链接与图片", () => {
  it("链接只留文字", () => {
    expect(stripMarkdown("见[原文](https://x.example/a)")).toBe("见原文");
  });

  it("图片只留 alt", () => {
    expect(stripMarkdown("![熔池形貌](https://x.example/a.png)")).toBe("熔池形貌");
  });

  it("链接先于列表符号处理（`[1] 文献` 不能被当成链接或列表）", () => {
    // `[1] 张三` 没有 `(url)`，不是链接；但它也不能被当成 Markdown 列表
    expect(stripMarkdown("[1] 张三. 论文. 2020.")).toBe("[1] 张三. 论文. 2020.");
  });
});

describe("stripMarkdown：截断", () => {
  it("给 limit 时截断并加省略号", () => {
    expect(stripMarkdown("一".repeat(200), 20)).toBe(`${"一".repeat(20)}…`);
  });

  it("短于 limit 不加省略号", () => {
    expect(stripMarkdown("短", 20)).toBe("短");
  });

  it("limit 默认 0 = 不截断", () => {
    expect(stripMarkdown("一".repeat(500)).length).toBe(500);
  });
});

describe("stripMarkdown：边界", () => {
  it("空串与纯空白返回空串", () => {
    expect(stripMarkdown("")).toBe("");
    expect(stripMarkdown("   \n\n  ")).toBe("");
  });

  it("纯文本原样返回（不误伤普通字符）", () => {
    const text = "回归系数 p < 0.05，差异显著（n = 30）。";
    expect(stripMarkdown(text)).toBe(text);
  });

  it("中文标点与数学符号不被当标记", () => {
    expect(stripMarkdown("温度 T > 1500 K，应变率 * 10⁻³")).toBe(
      "温度 T > 1500 K，应变率 * 10⁻³",
    );
  });

  it("真实的演示数据：整段回答去标记后没有语法符号残留", () => {
    const answer = [
      "## 扫描速度对致密度的影响（基于所给片段）",
      "",
      "### 1. 作用机制",
      "扫描速度通过**体能量密度**间接决定致密度：",
      "- 速度升高 → 能量密度下降",
      "- 速度过高 → **未熔合孔隙**",
      "",
      "> 引用自片段 #3（[原文](https://x.example)）",
      "| 参数 | 取值 |",
      "|---|---|",
      "| 功率 | 200 W |",
    ].join("\n");
    const plain = stripMarkdown(answer);
    // 只断言「没有**行首**的标题井号」—— `片段 #3` 里的 `#` 是正文内容，
    // 断言整串不含 `#` 会把它一起判错（第一版就这么写的）
    expect(plain).not.toMatch(/(^|\s)#{1,6}\s/);
    expect(plain).not.toContain("**");
    expect(plain).not.toContain("](");
    expect(plain).not.toContain("|---");
    expect(plain).toContain("体能量密度");
    expect(plain).toContain("未熔合孔隙");
    expect(plain).toContain("功率 · 200 W");
  });
});
