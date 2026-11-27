/**
 * 文献去重扫描的前端纯逻辑（B3）。
 *
 * 重心在三个"写错了不会报错"的地方：
 * ① 合并时别把主记录也当来源（后端会删来源 → 点一次整组消失）；
 * ② localStorage 里可能是任何东西（手改、旧版本、隐私模式）；
 * ③ 忽略之后计数要减（不然按钮像没生效）。
 */
import { describe, expect, it } from "vitest";

import type { DuplicateGroup } from "@/types/api";
import {
  canMerge,
  evidenceLabel,
  evidenceTone,
  hasDoiConflict,
  IGNORED_STORAGE_KEY,
  readIgnored,
  scanSummary,
  sourceIdsOf,
  thresholdHint,
  visibleGroups,
  writeIgnored,
} from "@/utils/dedup";

function group(ids: string[]): DuplicateGroup {
  return {
    key: ids[0] ?? "k",
    keep_id: ids[0] ?? "",
    evidence: [{ code: "same_title", detail: "标题一致" }],
    documents: ids.map((id, index) => ({
      id,
      title: `标题 ${id}`,
      year: 2024,
      venue: null,
      doi: null,
      has_file: index === 0,
      file_size: null,
      created_at: null,
      owner_display_name: null,
      recommended: index === 0,
    })),
  };
}

/** 假 storage：只需要 getItem / setItem 两个方法，不用 jsdom。 */
function fakeStorage(initial: Record<string, string> = {}) {
  const store = new Map(Object.entries(initial));
  return {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => void store.set(key, value),
    dump: () => Object.fromEntries(store),
  };
}

describe("sourceIdsOf 合并来源", () => {
  it("组内除保留项以外的全部 id", () => {
    expect(sourceIdsOf(group(["a", "b", "c"]), "a")).toEqual(["b", "c"]);
  });

  it("保留项绝不出现在来源里（否则后端会把整组删光）", () => {
    const ids = sourceIdsOf(group(["a", "b", "c"]), "b");
    expect(ids).not.toContain("b");
    expect(ids).toEqual(["a", "c"]);
  });

  it("只有一条时来源为空 —— 此时不该给合并按钮", () => {
    const single = group(["a"]);
    expect(sourceIdsOf(single, "a")).toEqual([]);
    expect(canMerge(single, "a")).toBe(false);
  });

  it("两条以上才有得合", () => {
    expect(canMerge(group(["a", "b"]), "a")).toBe(true);
  });

  it("重复 id 只保留一次（后端 sources 里出现同一条两次会报错）", () => {
    const dup = group(["a", "b", "b"]);
    expect(sourceIdsOf(dup, "a")).toEqual(["b"]);
  });
});

describe("证据标签", () => {
  it("四个已知判据都有中文名", () => {
    expect(evidenceLabel("file_hash")).toBe("文件相同");
    expect(evidenceLabel("same_title")).toBe("标题一致");
    expect(evidenceLabel("title_overlap")).toBe("标题扩展");
    expect(evidenceLabel("doi_mismatch")).toBe("DOI 不同");
  });

  it("未知判据原样返回，不显示空白（后端加新判据时界面还能看）", () => {
    expect(evidenceLabel("some_new_code")).toBe("some_new_code");
  });

  it("只有文件相同算强证据；DOI 冲突属于提醒，不是证据", () => {
    expect(evidenceTone("file_hash")).toBe("strong");
    expect(evidenceTone("doi_mismatch")).toBe("warn");
    expect(evidenceTone("title_overlap")).toBe("plain");
  });

  it("DOI 冲突能被单独识别（界面据此提醒「可能是预印本与正刊」）", () => {
    expect(hasDoiConflict([{ code: "doi_mismatch", detail: "x" }])).toBe(true);
    expect(hasDoiConflict([{ code: "file_hash", detail: "x" }])).toBe(false);
  });
});

describe("忽略列表", () => {
  it("正常读写往返", () => {
    const storage = fakeStorage();
    writeIgnored(storage, new Set(["g1", "g2"]));
    expect(readIgnored(storage)).toEqual(new Set(["g1", "g2"]));
  });

  it("空 storage 返回空集合", () => {
    expect(readIgnored(fakeStorage())).toEqual(new Set());
  });

  it("storage 为 null（SSR / 隐私模式）不抛错", () => {
    expect(readIgnored(null)).toEqual(new Set());
    expect(() => writeIgnored(null, new Set(["x"]))).not.toThrow();
  });

  it("内容被手改成非 JSON 时返回空集合，不让整页崩", () => {
    const storage = fakeStorage({ [IGNORED_STORAGE_KEY]: "{坏掉的" });
    expect(readIgnored(storage)).toEqual(new Set());
  });

  it("内容是 JSON 但不是数组时也返回空集合", () => {
    const storage = fakeStorage({ [IGNORED_STORAGE_KEY]: '{"a":1}' });
    expect(readIgnored(storage)).toEqual(new Set());
  });

  it("数组里混入非字符串时只保留字符串（旧版本可能存过对象）", () => {
    const storage = fakeStorage({ [IGNORED_STORAGE_KEY]: '["g1",{"k":"g2"},3,null]' });
    expect(readIgnored(storage)).toEqual(new Set(["g1"]));
  });

  it("写入失败（配额满）不抛错", () => {
    const storage = {
      getItem: () => null,
      setItem: () => {
        throw new Error("QuotaExceededError");
      },
    };
    expect(() => writeIgnored(storage, new Set(["x"]))).not.toThrow();
  });
});

describe("visibleGroups 过滤", () => {
  it("忽略过的组不再出现", () => {
    const groups = [group(["a", "b"]), { ...group(["c", "d"]), key: "c" }];
    const shown = visibleGroups(groups, new Set(["a"]));
    expect(shown.map((g) => g.key)).toEqual(["c"]);
  });

  it("忽略列表为空时原样返回", () => {
    const groups = [group(["a", "b"])];
    expect(visibleGroups(groups, new Set())).toHaveLength(1);
  });
});

describe("scanSummary 顶部结论", () => {
  const base = { scanned: 197, truncated: false, threshold: 0.95 };

  it("有重复时给组数", () => {
    expect(scanSummary({ ...base, groups: [group(["a", "b"])] })).toBe(
      "已扫描 197 篇文献，发现 1 组疑似重复",
    );
  });

  it("没有重复时说清扫了多少 —— 「没报」必须有口径才有意义", () => {
    expect(scanSummary({ ...base, groups: [] })).toBe("已扫描 197 篇文献，没有发现疑似重复");
  });

  it("被截断时不能只写总库规模（那会被读成「全库没有重复」）", () => {
    const text = scanSummary({ ...base, groups: [], truncated: true });
    expect(text).toContain("仅扫描前 197 篇");
    expect(text).toContain("超出单次上限");
  });
});

describe("thresholdHint 阈值说明", () => {
  it("三档都有话说（给裸数字太抽象）", () => {
    expect(thresholdHint(1)).toContain("完全包含");
    expect(thresholdHint(0.95)).toContain("严格");
    expect(thresholdHint(0.8)).toContain("宽松");
  });
});
