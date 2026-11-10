/**
 * 示例笔记类型（G08 样板页）。
 *
 * 为什么类型单独一个文件：页面、api 层、测试都要用同一份定义。
 * 写在页面里、api 再抄一遍，改字段时会漏掉一边 —— 类型对了但运行时是 undefined，
 * 这类 bug 最难查。
 *
 * 命名约定：
 * - 实体本身：`DemoSample`
 * - 请求体：`XxxCreatePayload` / `XxxUpdatePayload`
 *   （后端叫 Request，前端叫 Payload，两边都清楚指的是「发出去的body」）
 */

/** 一条示例笔记（后端返回的完整形态）。 */
export interface DemoSample {
  id: string;
  title: string;
  content: string;
  created_at: string;
  updated_at: string;
}

/**
 * 新建笔记的请求体。
 *
 * 注意这里**没有** owner_id：谁能建数据由登录态决定，
 * 前端传了后端也不会用，但类型里不写能防止有人误以为可以指定。
 */
export interface DemoSampleCreatePayload {
  title: string;
  content?: string;
}

/** 修改笔记的请求体。全部可选 —— 只传要改的字段。 */
export interface DemoSampleUpdatePayload {
  title?: string;
  content?: string;
}
