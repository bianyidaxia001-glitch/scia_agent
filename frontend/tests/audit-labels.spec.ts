/**
 * 审计动作中文覆盖度（C2 的一部分）。
 *
 * ## 为什么要读后端源码来断言，而不是手写一份期望列表
 *
 * 这张表已经漏过一次：原先只有 28 条，而后端 `AuditAction` 定义了 84 个动作，
 * **管理端「审计日志」页有 56 个动作直接显示英文原文**。没人发现，因为
 * `search.run` 这种英文串看起来"也不算错"。
 *
 * 手写期望列表只能防"改错"，防不住"后端加了新动作、前端忘了补" ——
 * 那正是这次漏掉的原因。所以直接解析 `backend/app/models/audit.py` 的枚举，
 * 后端新增一个动作，这条测试立刻红。
 *
 * ## 为什么在 vitest 里读文件是合理的
 *
 * 前端测试环境是 node（`jsdom` + `node` 类型），本来就允许读文件。
 * 代价是这条测试与后端文件路径耦合 —— 但"漏一个动作"的代价更高，
 * 而且路径变了会以 `ENOENT` 的形式明确报错，不会静默通过。
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { AUDIT_ACTION_LABELS } from "@/constants/labels";

/** 从后端枚举源码里抽出全部动作值。 */
function backendActions(): string[] {
  const path = join(process.cwd(), "..", "backend", "app", "models", "audit.py");
  const source = readFileSync(path, "utf-8");

  // 只取 AuditAction 这个类体，避免把 AuditResult（success/failure/denied）
  // 也当成动作 —— 那三个是"结果"，不需要中文标签。
  const body = /class AuditAction\(str, Enum\):([\s\S]*?)(?=\nclass |\n#|$)/.exec(source)?.[1];
  if (!body) throw new Error("没找到 class AuditAction，检查 backend/app/models/audit.py 的结构");

  return [...body.matchAll(/=\s*"([a-z][a-z0-9_.]*)"/g)].map((match) => match[1]).filter(
    (value): value is string => typeof value === "string",
  );
}

describe("AUDIT_ACTION_LABELS 覆盖度", () => {
  it("后端枚举能被解析出来（解析失败要报错，不能静默通过）", () => {
    const actions = backendActions();
    expect(actions.length).toBeGreaterThan(50);
    expect(actions).toContain("document.create");
  });

  it("每一个后端动作都有中文名 —— 缺一个管理端就显示英文原文", () => {
    const missing = backendActions().filter((action) => !AUDIT_ACTION_LABELS[action]);
    expect(missing).toEqual([]);
  });

  it("中文名不为空串（空串比英文更难排查：界面上是一片空白）", () => {
    const empty = Object.entries(AUDIT_ACTION_LABELS)
      .filter(([, label]) => label.trim() === "")
      .map(([action]) => action);
    expect(empty).toEqual([]);
  });

  it("没有多余的键（后端删了动作、前端还留着 → 说明映射在腐烂）", () => {
    const actions = new Set(backendActions());
    const extra = Object.keys(AUDIT_ACTION_LABELS).filter((key) => !actions.has(key));
    expect(extra).toEqual([]);
  });

  it("没有重复的中文名（同一个说法对应两个动作时，用户分不清）", () => {
    const labels = Object.values(AUDIT_ACTION_LABELS);
    const duplicated = labels.filter((label, index) => labels.indexOf(label) !== index);
    expect(duplicated).toEqual([]);
  });

  it("不把动作的原始英文当中文名（那等于没翻译）", () => {
    const untranslated = Object.entries(AUDIT_ACTION_LABELS)
      .filter(([action, label]) => label === action)
      .map(([action]) => action);
    expect(untranslated).toEqual([]);
  });
});
