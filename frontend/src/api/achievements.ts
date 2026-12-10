/** 成果展示与 PPT 接口（菜单 #11）。 */

import { http } from "@/api/http";
import { saveBlob, stampedFilename } from "@/utils/download";
import type { JobAccepted } from "@/types/api";
import type {
  Achievement,
  AchievementBoard,
  AchievementCreatePayload,
  AchievementKind,
  AchievementUpdatePayload,
  PptExportAvailability,
  PptExportPayload,
  PptOptions,
} from "@/types/research";

const BASE = "/achievements";

/** 成果看板（按类型分组，空类型在 empty_kinds 里）。 */
export async function apiGetAchievementBoard(
  params: { project_id?: string; uncategorized?: boolean } = {},
): Promise<AchievementBoard> {
  const { data } = await http.get<AchievementBoard>(`${BASE}/board`, {
    params: {
      project_id: params.project_id || undefined,
      uncategorized: params.uncategorized ? true : undefined,
    },
  });
  return data;
}

/** 成果列表。 */
export async function apiListAchievements(params: {
  kind?: AchievementKind;
  include_in_ppt?: boolean;
} = {}): Promise<Achievement[]> {
  const { data } = await http.get<Achievement[]>(BASE, { params });
  return data;
}

/** 提名一条成果。 */
export async function apiCreateAchievement(
  payload: AchievementCreatePayload,
): Promise<Achievement> {
  const { data } = await http.post<Achievement>(BASE, payload);
  return data;
}

/** 修改成果。 */
export async function apiUpdateAchievement(
  id: string,
  payload: AchievementUpdatePayload,
): Promise<Achievement> {
  const { data } = await http.patch<Achievement>(`${BASE}/${id}`, payload);
  return data;
}

/** 删除成果。 */
export async function apiDeleteAchievement(id: string): Promise<void> {
  await http.delete(`${BASE}/${id}`);
}

/** 按给定顺序重排（拖拽后提交）。 */
export async function apiReorderAchievements(
  orderedIds: string[],
): Promise<{ updated: number }> {
  const { data } = await http.post<{ updated: number }>(
    `${BASE}/reorder`,
    orderedIds,
  );
  return data;
}

/**
 * 导出前自检。
 *
 * 页面应在显示「导出 PPT」按钮前先问这个：`available=false` 说明后端没装 python-pptx，
 * 此时应禁用按钮并显示 `how_to_fix`，而不是让用户点了才看到报错。
 */
export async function apiGetPptAvailability(
  onlyIncludeInPpt = true,
): Promise<PptExportAvailability> {
  const { data } = await http.get<PptExportAvailability>(
    `${BASE}/ppt/availability`,
    { params: { only_include_in_ppt: onlyIncludeInPpt } },
  );
  return data;
}

/**
 * 导出组会 PPT 并触发下载。
 *
 * 后端在没有可导出成果时返回 400（不产空文件），错误会被 http 拦截器统一抛出，
 * 调用方用 try/catch 提示即可。
 */
export async function apiExportPpt(payload: PptExportPayload): Promise<void> {
  const response = await http.post(`${BASE}/ppt/export`, payload, {
    responseType: "blob",
    timeout: 120000,
  });
  // 文件名优先从 Content-Disposition 里取（后端用 RFC 5987 编码中文）
  const disposition = String(response.headers["content-disposition"] ?? "");
  const match = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  let filename: string;
  if (match) {
    filename = decodeURIComponent(match[1]);
  } else {
    filename = stampedFilename(payload.title || "科研进展汇报", "pptx");
  }
  saveBlob(new Blob([response.data]), filename);
}

/**
 * PPT 主题与学术模板清单。
 *
 * 页面在**打开弹窗时**拉一次即可（不是每次渲染）：值不会变，
 * 而这是给下拉用的静态清单，重复请求没有意义。
 */
export async function apiGetPptOptions(): Promise<PptOptions> {
  const { data } = await http.get<PptOptions>(`${BASE}/ppt/options`);
  return data;
}

/* ---------------- 按大纲制作 PPT（D6） ---------------- */

export interface PptOutlinePayload {
  /** 封面标题 */
  title: string;
  /** 副标题，可空 */
  subtitle?: string | null;
  /** 汇报人，可空 */
  author?: string | null;
  /**
   * 大纲正文。节标题支持「一、」「1.」「# 」三种写法，
   * 条目用 `-` 或 `•` 开头；不写序号时后端按「短句当标题、长句当条目」判断。
   *
   * **可以为空**：选了模板时按模板生成骨架。
   */
  outline: string;
  /** 配色主题 id。不传 = 后端默认（学术蓝） */
  theme?: string;
  /** 学术模板 id（`group-meeting` / `proposal` / `defense`）。空 = 自由大纲 */
  template?: string;
  /**
   * 要嵌进 PPT 的图库 id（**不是存储键**，见 `LibraryFigure.id`）。
   *
   * 按顺序分配给大纲里的「图1」「图2」条目：后端在第 N 个「图X」条目处
   * 放第 N 张图。图多过条目时多出来的会跳过并在提示里说。
   */
  figures?: string[];
}

/**
 * 按手写大纲从零生成 .pptx。
 *
 * 与 `apiExportPpt` 的区别：那个取成果看板里的条目，这个只吃大纲 ——
 * 内容还没进看板时用它（开题、答辩、课程报告）。
 *
 * ## 为什么返回提示字符串数组
 *
 * 后端把「有 2 张图没找到对应条目」「对照模板还缺这些节」放在
 * `X-Ppt-Hints` 响应头里（响应体是二进制，塞不进去）。这些提示
 * **只有用户能看到才有意义** —— 少挂一张图而不说，用户会以为导出坏了。
 * 所以这里解出来交给调用方显示，不是吞掉。
 */
export async function apiBuildPptFromOutline(
  payload: PptOutlinePayload,
): Promise<string[]> {
  const response = await http.post(`${BASE}/ppt/outline`, payload, {
    responseType: "blob",
    timeout: 120000,
  });
  // 后端用 RFC 5987 编码中文文件名，这里解回来
  const disposition = String(response.headers["content-disposition"] ?? "");
  const match = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  const filename = match
    ? decodeURIComponent(match[1])
    : stampedFilename(payload.title || "科研进展汇报", "pptx");
  saveBlob(new Blob([response.data]), filename);
  return parsePptHints(response.headers);
}

/**
 * 解 `X-Ppt-Hints`：`|` 分隔、URL 编码。
 *
 * 抽成独立函数是为了能被单测直接覆盖 —— 这段逻辑一旦写错，
 * 表现是「提示乱码」或「提示消失」，两种都不会报错。
 */
export function parsePptHints(headers: Record<string, unknown>): string[] {
  const raw = headers["x-ppt-hints"];
  if (typeof raw !== "string" || !raw.trim()) return [];
  return raw
    .split("|")
    .map((part) => {
      try {
        return decodeURIComponent(part.trim());
      } catch {
        // 编码坏了就原样给出：宁可显示一串怪字符，也不要静默丢掉提示
        return part.trim();
      }
    })
    .filter(Boolean);
}

/* ---------------- 组会讲解稿（AC-01 / B5-25） ---------------- */

/**
 * 用户手动勾选的起稿材料（A5）。
 *
 * ## 为什么是"勾选"而不是"自动挑已读"
 *
 * 系统里没有「文献已读」这个概念（`documents` 无 `read_at`，
 * 笔记/标注表在演示库都是 0 行）。做"自动挑本周已读"上线第一天必定挑不出，
 * 生成一段空话 —— 而空话比没有更糟。
 *
 * 组会稿的关键不是"帮我找材料"，是"我要讲什么"，那个判断只有当事人有。
 */
export interface ScriptMaterialPick {
  /** 要讲的实验记录 id，按传入顺序讲。 */
  experiment_record_ids: string[];
  /** 要讲的文献 id，排在实验记录之后。 */
  document_ids: string[];
}

export interface ScriptPayload {
  /**
   * 从勾选的材料起稿。**不传则走旧路径**（从成果看板取），
   * 这样老行为一字不变。
   */
  material?: ScriptMaterialPick;
  /** 本次汇报要重点讲什么；留空则按成果清单顺序讲。 */
  focus?: string;
  /** 只讲标记了「进 PPT」的成果。**给了 `material` 时这个字段不生效**。 */
  only_include_in_ppt?: boolean;
  /** 归到哪个课题。不传 = 未分类。 */
  project_id?: string | null;
}

/** 版本列表里的一行。**不含正文** —— 点开才取全文。 */
export interface ScriptSummary {
  id: string;
  title: string;
  focus: string;
  only_include_in_ppt: boolean;
  char_count: number;
  /** 按 220 字/分钟估算的口播时长。 */
  estimated_minutes: number;
  covered_count: number;
  model: string | null;
  project_id: string | null;
  created_at: string;
}

/** 一版讲解稿的完整内容。 */
export interface ScriptResult extends ScriptSummary {
  script: string;
  /** 稿子依次讲了哪几块，用于核对有没有漏讲。 */
  highlights: string[];
  opening: string;
  model: string;
  /** 硬性免责标注，页面必须展示。 */
  disclaimer: string;
}

/**
 * 生成组会讲解稿（同步）。
 *
 * **超时 470 秒 = 后端最坏 360 秒 × 1.3**（B2-21，2026-12-04）。
 * 原来是 120 秒 —— 而后端最坏 360 秒，等于**必然假失败**：
 * 后端还在跑，前端先报网络异常，用户重试一次就重复烧一遍 token。
 *
 * **真实使用路径已改走 `apiStartScriptAsync`**（B2-7）：进度在浮窗、
 * 关掉页面不丢。这个同步函数留给脚本 / 非浏览器调用方，
 * 470 秒是给它们兜底用的，不是给界面用的。
 */
export async function apiGenerateScript(payload: ScriptPayload): Promise<ScriptResult> {
  const { data } = await http.post<ScriptResult>(`${BASE}/script`, payload, {
    timeout: 470_000,
  });
  return data;
}

/**
 * 异步发起生成（202）。进度在右下角任务浮窗里，关掉页面也不丢。
 *
 * `async` 只是开关，接口立刻返回；10 秒足够。
 */
export async function apiStartScriptAsync(
  payload: ScriptPayload,
): Promise<JobAccepted> {
  const { data } = await http.post<JobAccepted>(
    `${BASE}/script`,
    {
      focus: payload.focus ?? "",
      only_include_in_ppt: payload.only_include_in_ppt ?? false,
      project_id: payload.project_id || null,
      // 只有真的选了材料才带上这个键 —— 空对象/undefined 都要省掉，
      // 否则后端会把「没选」当成「选了 0 条」而报 422。
      ...(payload.material && payload.material.experiment_record_ids.length +
        payload.material.document_ids.length > 0
        ? { material: payload.material }
        : {}),
    },
    { params: { async: true }, timeout: 10_000 },
  );
  return data;
}

/** 历史版本（按时间倒序，不含正文）。 */
export async function apiListScripts(
  params: { project_id?: string; uncategorized?: boolean } = {},
): Promise<{ items: ScriptSummary[]; total: number }> {
  const { data } = await http.get<{ items: ScriptSummary[]; total: number }>(
    `${BASE}/scripts`,
    {
      params: {
        project_id: params.project_id || undefined,
        uncategorized: params.uncategorized ? true : undefined,
      },
    },
  );
  return data;
}

/** 某一版全文。 */
export async function apiGetScript(id: string): Promise<ScriptResult> {
  const { data } = await http.get<ScriptResult>(`${BASE}/scripts/${id}`);
  return data;
}

/** 删除某一版。删了不能恢复。 */
export async function apiDeleteScript(id: string): Promise<void> {
  await http.delete(`${BASE}/scripts/${id}`);
}
