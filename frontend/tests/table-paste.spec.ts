/**
 * 表格文本解析（B5-7 粘贴 Excel / B5-8 导入 CSV）。
 *
 * 这块的风险全在「静默错位」：解析错了不报错，数据只是跑到隔壁列 /
 * 少一列 / 多一行表头。用户画出来的图看着正常，数字全错。
 */

import { describe, expect, it } from "vitest";

import {
  decodeText,
  detectSeparator,
  parseNumber,
  parseTable,
} from "@/utils/tablePaste";

describe("parseNumber", () => {
  it("普通数字", () => {
    expect(parseNumber("12")).toBe(12);
    expect(parseNumber(" -3.5 ")).toBe(-3.5);
    expect(parseNumber("1e3")).toBe(1000);
  });

  it("空串与占位符给 null", () => {
    expect(parseNumber("")).toBeNull();
    expect(parseNumber("   ")).toBeNull();
    expect(parseNumber("—")).toBeNull();
    expect(parseNumber("N/A")).toBeNull();
  });

  it("千分位与全角逗号", () => {
    expect(parseNumber("1,234")).toBe(1234);
    expect(parseNumber("1，234")).toBe(1234);
  });

  it("百分号去掉但不除以 100（用户填 12.5% 就是 12.5）", () => {
    // 除以 100 会让 12.5% 变成 0.125，与用户在表里看到的数字不一致。
    // 学术图里轴标签写 % 即可，数值保持原样更好核对。
    expect(parseNumber("12.5%")).toBe(12.5);
    expect(parseNumber("12.5％")).toBe(12.5);
  });

  it("会计负数（括号）", () => {
    expect(parseNumber("(3)")).toBe(-3);
    expect(parseNumber("（3）")).toBe(-3);
  });
});

describe("detectSeparator", () => {
  it("Excel 复制是制表符", () => {
    expect(detectSeparator("甲\t1\t2\n乙\t3\t4")).toBe("\t");
  });

  it("CSV 是逗号", () => {
    expect(detectSeparator("甲,1,2\n乙,3,4")).toBe(",");
  });

  it("分号（部分欧洲区域设置）", () => {
    expect(detectSeparator("甲;1;2\n乙;3;4")).toBe(";");
  });

  it("都没有时默认制表符（宁可整行落一格，也不要按逗号把中文切成两半）", () => {
    expect(detectSeparator("甲 1 2\n乙 3 4")).toBe("\t");
  });
});

describe("parseTable：Excel 粘贴（B5-7）", () => {
  it("带表头的 3×2 表格", () => {
    const table = parseTable("类别\t甲\t乙\nA\t1\t2\nB\t3\t4");
    expect(table.headerRows).toBe(1);
    expect(table.categories).toEqual(["A", "B"]);
    expect(table.columns.map((column) => column.name)).toEqual(["甲", "乙"]);
    expect(table.columns[0].values).toEqual([1, 3]);
    expect(table.columns[1].values).toEqual([2, 4]);
  });

  it("不带表头（第一行就是数字）", () => {
    const table = parseTable("A\t1\t2\nB\t3\t4");
    expect(table.headerRows).toBe(0);
    expect(table.columns.map((column) => column.name)).toEqual(["系列 1", "系列 2"]);
    expect(table.categories).toEqual(["A", "B"]);
  });

  it("**引号里的制表符不是分隔符**", () => {
    const table = parseTable('类别\t甲\n"A\tB"\t1');
    expect(table.categories).toEqual(["A\tB"]);
    expect(table.columns[0].values).toEqual([1]);
  });

  it("**引号里的换行不切行**", () => {
    const table = parseTable('类别\t甲\n"第一行\n第二行"\t1\nC\t2');
    expect(table.categories).toEqual(["第一行\n第二行", "C"]);
    expect(table.columns[0].values).toEqual([1, 2]);
  });

  it("连续两个引号是一个引号", () => {
    const table = parseTable('类别\t甲\n"他说""好"""\t1');
    expect(table.categories).toEqual(['他说"好"']);
  });

  it("末尾空行被丢掉并计数", () => {
    const table = parseTable("类别\t甲\nA\t1\n\n\n");
    expect(table.categories).toEqual(["A"]);
    expect(table.skippedRows).toBeGreaterThan(0);
  });

  it("某行少一格时最后一列不整体消失", () => {
    const table = parseTable("类别\t甲\t乙\nA\t1\nB\t3\t4");
    expect(table.columns).toHaveLength(2);
    // 缺的那格是 null 而不是 0 —— 「没填」和「填了 0」在图上完全不同
    expect(table.columns[1].values).toEqual([null, 4]);
  });

  it("空文本给空表而不是抛错", () => {
    expect(parseTable("").categories).toEqual([]);
    expect(parseTable("\n\n").columns).toEqual([]);
  });

  it("只有一列（没有数值列）时 columns 为空，categories 保留", () => {
    const table = parseTable("省份\n广东\n江苏");
    expect(table.headerRows).toBe(1);
    expect(table.categories).toEqual(["广东", "江苏"]);
    expect(table.columns).toEqual([]);
  });
});

describe("parseTable：CSV 导入（B5-8）", () => {
  it("只允许逗号时不会按制表符切", () => {
    const table = parseTable("类别,甲\nA\tB,1", { separators: [","] });
    // 第一列里那个制表符是内容，不该被当分隔符
    expect(table.categories).toEqual(["A\tB"]);
    expect(table.columns[0].values).toEqual([1]);
  });

  it("带引号的逗号", () => {
    const table = parseTable('类别,甲\n"甲,乙",1', { separators: [","] });
    expect(table.categories).toEqual(["甲,乙"]);
  });

  it("CRLF 换行", () => {
    const table = parseTable("类别,甲\r\nA,1\r\nB,2", { separators: [","] });
    expect(table.categories).toEqual(["A", "B"]);
    expect(table.columns[0].values).toEqual([1, 2]);
  });

  it("表头里有数字时不当表头（避免吃掉真实数据）", () => {
    const table = parseTable("2020,1\n2021,2", { separators: [","] });
    expect(table.headerRows).toBe(0);
    expect(table.categories).toEqual(["2020", "2021"]);
  });
});

describe("decodeText：编码嗅探（B5-8）", () => {
  it("UTF-8 BOM 被去掉", () => {
    const buffer = new Uint8Array([0xef, 0xbb, 0xbf, 0x41, 0x2c, 0x31]).buffer;
    expect(decodeText(buffer)).toBe("A,1");
  });

  it("纯 UTF-8 正常解", () => {
    const buffer = new TextEncoder().encode("类别,甲\n广东,1").buffer;
    expect(decodeText(buffer)).toContain("广东");
  });

  it("**GBK 字节要能正确解出中文**（中文 Windows 的 Excel 另存为 CSV）", () => {
    // 「广东」的 GBK 编码是 B9 E3 B6 AB
    const buffer = new Uint8Array([0xb9, 0xe3, 0xb6, 0xab, 0x2c, 0x31]).buffer;
    expect(decodeText(buffer)).toBe("广东,1");
  });

  it("UTF-16LE BOM", () => {
    const buffer = new Uint8Array([0xff, 0xfe, 0x41, 0x00, 0x2c, 0x00, 0x31, 0x00]).buffer;
    expect(decodeText(buffer)).toBe("A,1");
  });

  it("空文件不抛错", () => {
    expect(decodeText(new ArrayBuffer(0))).toBe("");
  });
});
