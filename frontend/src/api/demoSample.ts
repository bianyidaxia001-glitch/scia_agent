/**
 * 示例笔记接口（G08 样板页）。
 *
 * 这一层的三条约定，新页面的 api 文件都照这个写：
 *
 * 1. **每个函数只做一件事**：拼路径、发请求、取 `data`。业务判断不写在这里。
 * 2. **请求/响应类型从 `@/types` 引**，不要在 api 文件里重复定义 interface，
 *    否则页面和 api 各有一份，改一处漏一处。
 * 3. **构造函数一律以 `api` 开头**，与页面里的 `loadXxx` / `saveXxx` 区分开。
 *    看调用处能立刻知道这是网络请求。
 */

import { http } from "@/api/http";
import type {
  DemoSample,
  DemoSampleCreatePayload,
  DemoSampleUpdatePayload,
} from "@/types/demoSample";

const BASE = "/demo-samples";

/** 我的笔记列表（后端已按创建时间倒序）。 */
export async function apiListDemoSamples(): Promise<DemoSample[]> {
  const { data } = await http.get<DemoSample[]>(BASE);
  return data;
}

/** 新建笔记。 */
export async function apiCreateDemoSample(
  payload: DemoSampleCreatePayload,
): Promise<DemoSample> {
  const { data } = await http.post<DemoSample>(BASE, payload);
  return data;
}

/** 修改笔记。只传要改的字段，没传的后端保持原样。 */
export async function apiUpdateDemoSample(
  id: string,
  payload: DemoSampleUpdatePayload,
): Promise<DemoSample> {
  const { data } = await http.patch<DemoSample>(`${BASE}/${id}`, payload);
  return data;
}

/** 删除笔记。后端返回 204 无 body。 */
export async function apiDeleteDemoSample(id: string): Promise<void> {
  await http.delete(`${BASE}/${id}`);
}
