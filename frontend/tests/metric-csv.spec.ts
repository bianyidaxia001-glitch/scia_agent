/**
 * 指标 CSV 解析（B5-24）。
 *
 * ## 这个文件守什么
 *
 * 「导入了但导入错了」比「导入失败」危险得多：用户看到指标列表填满了，
 * 直接点保存，错误的数值就进了库、进了对比、进了论文。
 * 所以这里的用例大多在测**该跳过什么**，而不是「正常情况能不能读」。
 *
 * 三类真实输入：手打 CSV、Excel 复制（Tab）、带表头的抄录。
 */
import { describe, expect, it } from "vitest";

import { parseMetricCsv } from "@/utils/metricCsv";

describe("parseMetricCsv", () => {
  it("读无表头的三列 CSV", () => {
    const { metrics, headerDetected } = parseMetricCsv(
      "致密度,99.2,%\n抗拉强度,1180,MPa"
    );
    expect(headerDetected).toBe(false);
    expect(metrics).toEqual([
      { name: "致密度", value: "99.2", unit: "%" },
      { name: "抗拉强度", value: "1180", unit: "MPa" },
    ]);
  });

  it("读到表头时跳过它，不把「指标名」当指标", () => {
    const { metrics, headerDetected } = parseMetricCsv(
      "指标名,数值,单位\n致密度,99.2,%"
    );
    expect(headerDetected).toBe(true);
    expect(metrics).toHaveLength(1);
    expect(metrics[0].name).toBe("致密度");
  });

  it("Excel 粘贴的 Tab 分隔也能读", () => {
    const { metrics } = parseMetricCsv("致密度\t99.2\t%\n抗拉强度\t1180\tMPa");
    expect(metrics).toHaveLength(2);
    expect(metrics[1]).toEqual({ name: "抗拉强度", value: "1180", unit: "MPa" });
  });

  it("分号分隔（部分欧洲区 Excel）也能读", () => {
    const { metrics } = parseMetricCsv("致密度;99.2;%");
    expect(metrics).toEqual([{ name: "致密度", value: "99.2", unit: "%" }]);
  });

  it("没写单位时 unit 为 null", () => {
    const { metrics } = parseMetricCsv("样本量,20");
    expect(metrics[0].unit).toBeNull();
  });

  it("跳过数值不是数字的行，并给出计数", () => {
    // 「未测」这类值不能参与对比（metrics_key 只收数字），
    // 悄悄收进来会让用户以为它在对比里
    const { metrics, skipped } = parseMetricCsv(
      "致密度,99.2,%\n残余应力,未测,MPa\n抗拉强度,1180,MPa"
    );
    expect(metrics.map((m) => m.name)).toEqual(["致密度", "抗拉强度"]);
    expect(skipped).toBe(1);
  });

  it("跳过少于两列的行", () => {
    const { metrics, skipped } = parseMetricCsv("致密度\n抗拉强度,1180,MPa");
    expect(metrics).toHaveLength(1);
    expect(skipped).toBe(1);
  });

  it("跳过名称为空的行", () => {
    const { metrics, skipped } = parseMetricCsv(",99.2,%");
    expect(metrics).toHaveLength(0);
    expect(skipped).toBe(1);
  });

  it("空输入返回空结果，不抛异常", () => {
    expect(parseMetricCsv("")).toEqual({
      metrics: [],
      skipped: 0,
      headerDetected: false,
    });
    expect(parseMetricCsv("   \n  \n").metrics).toEqual([]);
  });

  it("忽略空行（Excel 复制常在末尾带换行）", () => {
    const { metrics } = parseMetricCsv("致密度,99.2,%\n\n\n抗拉强度,1180,MPa\n\n");
    expect(metrics).toHaveLength(2);
  });

  it("数值带千分位或百分号也能认出是数字", () => {
    // 「1,180」在 CSV 里会被切成两列，所以这里用引号包住
    const { metrics } = parseMetricCsv('抗拉强度,"1,180",MPa\n致密度,99.2%,%');
    expect(metrics).toHaveLength(2);
    expect(metrics[0].value).toBe("1,180");
    expect(metrics[1].value).toBe("99.2%");
  });

  it("引号包裹的字段里可以有分隔符", () => {
    const { metrics } = parseMetricCsv('"抗拉强度, 室温",420,MPa');
    expect(metrics[0].name).toBe("抗拉强度, 室温");
    expect(metrics[0].value).toBe("420");
  });

  it("值原样保留字符串，不转 number", () => {
    // 「12.5±0.3」这类误差表示法必须原样留着 —— 转 number 会只剩 12.5
    const { metrics } = parseMetricCsv("致密度,99.2±0.3,%");
    expect(metrics[0].value).toBe("99.2±0.3");
  });

  it("列顺序不会被打乱：名称/数值/单位各归各位", () => {
    const { metrics } = parseMetricCsv("弹性模量,110,GPa");
    expect(metrics[0]).toEqual({ name: "弹性模量", value: "110", unit: "GPa" });
  });
});
