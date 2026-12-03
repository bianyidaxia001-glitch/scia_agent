/**
 * 依赖就绪状态文案（2026-12-03）
 *
 * 这两条 bug 都是「陌生人 clone 后首页第一句就错」，而且没有任何测试守着。
 * 现在把判断抽成纯函数，用真实后端返回值当输入。
 */
import { describe, expect, it } from "vitest";
import { describeReadiness, toServiceRows } from "../src/utils/readiness";

/** 后端 `/readyz` 的真实返回形状（2026-12-03 实测） */
const FULL = {
  database: true,
  redis: true,
  redis_enabled: false,
  storage: true,
  llm_key: true,
};

describe("toServiceRows", () => {
  it("不把 redis_enabled 当成独立一行", () => {
    const rows = toServiceRows(FULL);
    expect(rows.map((r) => r.name)).not.toContain("redis_enabled");
    // 五个 key 去掉 redis_enabled → 四行，与真实依赖数一致
    expect(rows).toHaveLength(4);
  });

  it("未启用 Redis 时 redis 行标 idle 而不是 error", () => {
    const redis = toServiceRows(FULL).find((r) => r.name === "redis");
    expect(redis?.state).toBe("idle");
  });

  it("启用且连得上时 redis 行标 ok", () => {
    const redis = toServiceRows({ ...FULL, redis_enabled: true }).find(
      (r) => r.name === "redis"
    );
    expect(redis?.state).toBe("ok");
  });

  it("启用但连不上时 redis 行标 error（这才是故障）", () => {
    const redis = toServiceRows({
      ...FULL,
      redis_enabled: true,
      redis: false,
    }).find((r) => r.name === "redis");
    expect(redis?.state).toBe("error");
  });

  it("数据库挂掉标 error", () => {
    const db = toServiceRows({ ...FULL, database: false }).find((r) => r.name === "database");
    expect(db?.state).toBe("error");
    expect(db?.label).toBe("数据库");
  });

  it("五个已知 key 都有中文名，不出现英文", () => {
    const rows = toServiceRows({ ...FULL, llm_key: false, storage: false });
    for (const r of rows) {
      expect(r.label).not.toBe(r.name); // label 不该等于原始 key
      expect(r.label).toMatch(/[\u4e00-\u9fa5]/); // 必须含中文
    }
  });

  it("未知 key 原样显示，不回落成固定词", () => {
    const rows = toServiceRows({ ...FULL, vector_store: false });
    const unknown = rows.find((r) => r.name === "vector_store");
    expect(unknown?.label).toBe("vector_store");
  });

  it("空输入不抛", () => {
    expect(toServiceRows(null)).toEqual([]);
    expect(toServiceRows(undefined)).toEqual([]);
    expect(toServiceRows({})).toEqual([]);
  });
});

describe("describeReadiness", () => {
  it("全绿时说运行正常", () => {
    expect(
      describeReadiness({ database: true, redis: true, redis_enabled: true, storage: true, llm_key: true })
    ).toBe("所有依赖服务运行正常，可以开始今天的检索与写作");
  });

  it("只缺 llm_key 时说「未启用」，不提故障", () => {
    const s = describeReadiness({ ...FULL, llm_key: false });
    expect(s).toContain("模型 Key 未启用");
    expect(s).not.toContain("暂不可用");
    expect(s).toContain("不受影响");
  });

  it("未启用 Redis 时说「未启用」而不是「暂不可用」", () => {
    const s = describeReadiness(FULL);
    expect(s).toBe("定时任务队列 未启用，问答、综述、检索等功能不受影响");
    expect(s).not.toContain("暂不可用");
  });

  it("回归：不会出现「其他服务、其他服务」这种撞词", () => {
    // 这行断言对应 2026-12-03 现场看到的原文
    const s = describeReadiness(FULL);
    expect(s).not.toContain("其他服务");
    // 也不该出现重复词（同一句里两个相同的中文片段）
    expect(s).not.toMatch(/([^、，]{2,})、\1/);
  });

  it("不认识 key 时用英文原名而非「其他服务」", () => {
    const s = describeReadiness({ ...FULL, vector_store: false });
    expect(s).toContain("vector_store");
    expect(s).not.toContain("其他服务");
  });

  it("两个可选同时缺，一句话列全，不重复", () => {
    const s = describeReadiness({ ...FULL, llm_key: false });
    expect(s.match(/模型 Key/g)).toHaveLength(1);
  });

  it("数据库真挂时优先说故障，不说未启用", () => {
    const s = describeReadiness({ ...FULL, database: false, llm_key: false });
    expect(s).toContain("数据库");
    expect(s).toContain("暂不可用");
    expect(s).not.toContain("未启用");
  });

  it("数据库与存储同时挂，都列出来", () => {
    const s = describeReadiness({ ...FULL, database: false, storage: false });
    expect(s).toContain("数据库");
    expect(s).toContain("文件存储");
  });

  it("全空（接口没返回 checks）时按正常处理", () => {
    expect(describeReadiness({})).toContain("运行正常");
    expect(describeReadiness(null)).toContain("运行正常");
  });
});
