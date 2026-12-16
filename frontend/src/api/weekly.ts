/**
 * 组会一页纸（P6，2026-12-16）。
 *
 * 后端：`GET /api/v1/me/activity/weekly?days=7|30`（`activity.py` 里）。
 * 纯查询：读 / 记 / 生成 / 实验 + 一段可直接复制的 `text`。
 */

import { http } from "@/api/http";

export interface WeeklyReading {
  documents: number;
  notes: number;
  annotations: number;
}

export interface WeeklyGenerated {
  reviews: number;
  topic_plans: number;
  ideas: number;
  paper_drafts: number;
  doc_matrices: number;
  defense_sets: number;
  proposal_reports: number;
}

export interface WeeklyExperiments {
  touched: number;
  by_status: Record<string, number>;
}

export interface WeeklySheet {
  days: number;
  since: string;
  until: string;
  reading: WeeklyReading;
  documents_added: number;
  generated: WeeklyGenerated;
  experiments: WeeklyExperiments;
  /** 窗口内什么都没有 */
  empty: boolean;
  /** 可直接复制的纯文本 */
  text: string;
  /** 口径说明（「读」按笔记/标注算） */
  note: string;
}

export async function apiWeeklySheet(days: number): Promise<WeeklySheet> {
  const { data } = await http.get<WeeklySheet>("/me/activity/weekly", { params: { days } });
  return data;
}
