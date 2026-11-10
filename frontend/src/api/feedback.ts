/** 闭环反馈与迭代学习接口（FR4.1—FR4.4）。 */

import { http } from "@/api/http";
import type {
  Assignment,
  CoverageResult,
  Experiment,
  ExperimentCreatePayload,
  ExperimentEvaluation,
  ExperimentOverview,
  ExperimentPage,
  FeedbackItem,
  FeedbackPage,
  FeedbackStats,
  FeedbackSubmitPayload,
  Intervention,
  IterationCreatePayload,
  IterationLog,
  PreferenceItem,
  PreferenceSummary,
  SampleExportResult,
} from "@/types/api";

// ---------------- 反馈与偏好（FR4.1 / FR4.2） ----------------

export async function apiSubmitFeedback(payload: FeedbackSubmitPayload): Promise<FeedbackItem> {
  const { data } = await http.post<FeedbackItem>("/feedback", {
    target_type: payload.target_type,
    target_id: payload.target_id,
    verdict: payload.verdict,
    reason_tags: payload.reason_tags ?? [],
    comment: payload.comment ?? null,
    context: payload.context ?? {},
  });
  return data;
}

export interface FeedbackQuery {
  target_type?: string;
  target_id?: string;
  verdict?: string;
  component?: string;
  mine?: boolean;
  page?: number;
  page_size?: number;
}

export async function apiListFeedback(params: FeedbackQuery): Promise<FeedbackPage> {
  const { data } = await http.get<FeedbackPage>("/feedback", {
    params: {
      target_type: params.target_type || undefined,
      target_id: params.target_id || undefined,
      verdict: params.verdict || undefined,
      component: params.component || undefined,
      mine: params.mine === true ? true : undefined,
      page: params.page ?? 1,
      page_size: params.page_size ?? 20,
    },
  });
  return data;
}

export async function apiFeedbackStats(params: {
  component?: string;
  target_type?: string;
}): Promise<FeedbackStats> {
  const { data } = await http.get<FeedbackStats>("/feedback/stats", {
    params: {
      component: params.component || undefined,
      target_type: params.target_type || undefined,
    },
  });
  return data;
}

export async function apiFeedbackCoverage(targetType: string): Promise<CoverageResult> {
  const { data } = await http.get<CoverageResult>("/feedback/coverage", {
    params: { target_type: targetType },
  });
  return data;
}

export async function apiListPreferences(params: {
  dimension?: string;
  limit?: number;
}): Promise<PreferenceItem[]> {
  const { data } = await http.get<PreferenceItem[]>("/preferences", {
    params: { dimension: params.dimension || undefined, limit: params.limit ?? 50 },
  });
  return data;
}

export async function apiPreferenceSummary(): Promise<PreferenceSummary> {
  const { data } = await http.get<PreferenceSummary>("/preferences/summary");
  return data;
}

// ---------------- 迭代日志（FR4.3） ----------------

export async function apiCreateIteration(payload: IterationCreatePayload): Promise<IterationLog> {
  const { data } = await http.post<IterationLog>("/iterations", {
    component: payload.component,
    change_summary: payload.change_summary,
    version_from: payload.version_from ?? null,
    version_to: payload.version_to ?? null,
    evidence: payload.evidence ?? {},
  });
  return data;
}

export async function apiListIterations(params: {
  component?: string;
  limit?: number;
}): Promise<IterationLog[]> {
  const { data } = await http.get<IterationLog[]>("/iterations", {
    params: { component: params.component || undefined, limit: params.limit ?? 50 },
  });
  return data;
}

// ---------------- A/B 实验（FR4.3） ----------------

export async function apiCreateExperiment(payload: ExperimentCreatePayload): Promise<Experiment> {
  const { data } = await http.post<Experiment>("/experiments", payload);
  return data;
}

export async function apiListExperiments(params: {
  status?: string;
  limit?: number;
}): Promise<ExperimentPage> {
  const { data } = await http.get<ExperimentPage>("/experiments", {
    params: { status: params.status || undefined, limit: params.limit ?? 50 },
  });
  return data;
}

export async function apiGetExperiment(id: string): Promise<Experiment> {
  const { data } = await http.get<Experiment>(`/experiments/${id}`);
  return data;
}

export async function apiStartExperiment(id: string): Promise<Experiment> {
  const { data } = await http.post<Experiment>(`/experiments/${id}/start`);
  return data;
}

export async function apiAssignExperiment(id: string): Promise<Assignment> {
  const { data } = await http.post<Assignment>(`/experiments/${id}/assign`);
  return data;
}

export async function apiEvaluateExperiment(id: string): Promise<ExperimentEvaluation> {
  const { data } = await http.post<ExperimentEvaluation>(`/experiments/${id}/evaluate`);
  return data;
}

export async function apiAdoptVariant(id: string, variantId: string, reason?: string): Promise<Intervention> {
  const { data } = await http.post<Intervention>(`/experiments/${id}/adopt`, {
    variant_id: variantId,
    reason: reason ?? null,
  });
  return data;
}

export async function apiRollbackExperiment(id: string, reason?: string): Promise<Intervention> {
  const { data } = await http.post<Intervention>(`/experiments/${id}/rollback`, {
    reason: reason ?? null,
  });
  return data;
}

export async function apiExperimentOverview(): Promise<ExperimentOverview> {
  const { data } = await http.get<ExperimentOverview>("/experiments/overview");
  return data;
}

// ---------------- 人工干预（FR4.4） ----------------

export async function apiListInterventions(params: {
  action?: string;
  limit?: number;
}): Promise<Intervention[]> {
  const { data } = await http.get<Intervention[]>("/interventions", {
    params: { action: params.action || undefined, limit: params.limit ?? 100 },
  });
  return data;
}

export async function apiFixTags(payload: {
  target_type: string;
  target_id: string;
  add_tags: string[];
  remove_tags?: string[];
  reason?: string | null;
}): Promise<Intervention> {
  const { data } = await http.post<Intervention>("/interventions/tags", {
    target_type: payload.target_type,
    target_id: payload.target_id,
    add_tags: payload.add_tags,
    remove_tags: payload.remove_tags ?? [],
    reason: payload.reason ?? null,
  });
  return data;
}

export async function apiRebuildIndex(documentId: string, reason?: string): Promise<Intervention> {
  const { data } = await http.post<Intervention>("/interventions/reindex", {
    document_id: documentId,
    reason: reason ?? null,
  });
  return data;
}

export async function apiRecalibrate(reason?: string): Promise<Intervention> {
  const { data } = await http.post<Intervention>("/interventions/recalibrate", {
    reason: reason ?? null,
  });
  return data;
}

export async function apiExportSamples(params: {
  component?: string;
  limit?: number;
}): Promise<SampleExportResult> {
  const { data } = await http.post<SampleExportResult>("/interventions/export-samples", {
    component: params.component || null,
    limit: params.limit ?? 500,
  });
  return data;
}

export async function apiRevertIntervention(id: string, reason?: string): Promise<Intervention> {
  const { data } = await http.post<Intervention>(`/interventions/${id}/revert`, {
    reason: reason ?? null,
  });
  return data;
}
