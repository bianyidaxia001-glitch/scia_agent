/** 成果展示与 PPT 接口（菜单 #11）。 */

import { http } from "@/api/http";
import { saveBlob, stampedFilename } from "@/utils/download";
import type {
  Achievement,
  AchievementBoard,
  AchievementCreatePayload,
  AchievementKind,
  AchievementUpdatePayload,
  PptExportAvailability,
  PptExportPayload,
} from "@/types/research";

const BASE = "/achievements";

/** 成果看板（按类型分组，空类型在 empty_kinds 里）。 */
export async function apiGetAchievementBoard(): Promise<AchievementBoard> {
  const { data } = await http.get<AchievementBoard>(`${BASE}/board`);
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
   */
  outline: string;
}

/**
 * 按手写大纲从零生成 .pptx。
 *
 * 与 `apiExportPpt` 的区别：那个取成果看板里的条目，这个只吃大纲 ——
 * 内容还没进看板时用它（开题、答辩、课程报告）。
 */
export async function apiBuildPptFromOutline(payload: PptOutlinePayload): Promise<void> {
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
}

/* ---------------- 组会讲解稿（AC-01） ---------------- */

export interface ScriptPayload {
  /** 本次汇报要重点讲什么；留空则按成果清单顺序讲。 */
  focus?: string;
  /** 只讲标记了「进 PPT」的成果。 */
  only_include_in_ppt?: boolean;
}

export interface ScriptResult {
  script: string;
  /** 稿子依次讲了哪几块，用于核对有没有漏讲。 */
  highlights: string[];
  opening: string;
  char_count: number;
  /** 按 220 字/分钟估算的口播时长。 */
  estimated_minutes: number;
  covered_count: number;
  model: string;
  /** 硬性免责标注，页面必须展示。 */
  disclaimer: string;
}

/**
 * 生成组会讲解稿。
 *
 * 超时给 120 秒：和选题生成同理，这是一次完整的大模型调用，
 * 全局 15 秒会必然超时（后端其实成功了，前端却报网络异常）。
 */
export async function apiGenerateScript(payload: ScriptPayload): Promise<ScriptResult> {
  const { data } = await http.post<ScriptResult>(`${BASE}/script`, payload, {
    timeout: 120_000,
  });
  return data;
}
