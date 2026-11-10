import { describe, expect, it } from "vitest";

import { filterSelectable, summarizeSourceGate } from "@/utils/sources";
import type { SourceInfo } from "@/types/api";

/**
 * 检索源授权门控（C11）。
 *
 * fixture 照抄 `backend/app/services/sources/registry.py` 的真实文案 ——
 * 前端测试不跑服务端，但要是后端改了 notes 的措辞，这里同步一下就能立刻发现
 * 「灰显项没有原因」这种退化。
 */

const CAPS = {
  keywords: false,
  booleans: false,
  authors: false,
  venues: false,
  year_range: false,
};

function src(
  name: string,
  label: string,
  enabled: boolean,
  requires_auth: boolean,
  notes: string,
): SourceInfo {
  return { name, label, enabled, requires_auth, notes, capabilities: CAPS };
}

/** 顺序与 `registry.all_metas()` 一致：4 个可用在前、5 个需授权在后。 */
const FIXTURE: SourceInfo[] = [
  src("crossref", "Crossref", true, false, "官方开放接口，无需授权"),
  src("semantic_scholar", "Semantic Scholar", true, false, "官方开放接口，无需授权"),
  src("arxiv", "arXiv", true, false, "官方开放接口，无需授权"),
  src("pubmed", "PubMed", true, false, "官方开放接口，无需授权"),
  src(
    "web_of_science",
    "Web of Science",
    false,
    true,
    "需机构订阅与 Clarivate API 授权；未获授权前不提供采集",
  ),
  src("scopus", "Scopus", false, true, "需 Elsevier API Key 授权；未获授权前不提供采集"),
  src("cnki", "CNKI 知网", false, true, "需机构订阅与官方授权接口；未获授权前不提供采集"),
  src("wanfang", "万方", false, true, "需机构订阅与官方授权接口；未获授权前不提供采集"),
  src(
    "wechat",
    "微信公众号",
    false,
    true,
    "仅支持用户转发、授权 RSS 或官方接口；不提供任何绕过平台协议的方式（FR1.3）",
  ),
];

describe("summarizeSourceGate", () => {
  it("可用的 4 个源全部可勾选，顺序不变", () => {
    const { available } = summarizeSourceGate(FIXTURE);
    expect(available.map((item) => item.name)).toEqual([
      "crossref",
      "semantic_scholar",
      "arxiv",
      "pubmed",
    ]);
    expect(available.every((item) => item.enabled)).toBe(true);
  });

  it("未授权的 5 个源全部灰显且都写明了原因", () => {
    const { locked, allLockedHaveReason } = summarizeSourceGate(FIXTURE);
    expect(locked).toHaveLength(5);
    expect(allLockedHaveReason).toBe(true);
    for (const item of locked) {
      expect(item.notes.trim().length).toBeGreaterThan(0);
      // 每条原因都应说明「授权」这件事，否则用户不知道找谁开
      expect(item.notes).toContain("授权");
    }
  });

  it("no-notes 的锁定项会让 allLockedHaveReason 变 false", () => {
    const broken = [src("cnki", "CNKI 知网", false, true, "   ")];
    expect(summarizeSourceGate(broken).allLockedHaveReason).toBe(false);
  });

  it("空列表不抛错", () => {
    const summary = summarizeSourceGate([]);
    expect(summary.available).toEqual([]);
    expect(summary.locked).toEqual([]);
    // 空集的 every 为 true —— 语义上「没有锁定项」确实没有缺原因的问题
    expect(summary.allLockedHaveReason).toBe(true);
  });
});

describe("filterSelectable", () => {
  it("提交时过滤掉未启用源，保留原顺序", () => {
    expect(filterSelectable(["crossref", "cnki", "pubmed"], FIXTURE)).toEqual([
      "crossref",
      "pubmed",
    ]);
  });

  it("全部选到未授权源时返回空数组", () => {
    expect(filterSelectable(["cnki", "wanfang"], FIXTURE)).toEqual([]);
  });

  it("未知源名（后端已下线）也被滤掉", () => {
    expect(filterSelectable(["crossref", "no_such_source"], FIXTURE)).toEqual(["crossref"]);
  });
});
