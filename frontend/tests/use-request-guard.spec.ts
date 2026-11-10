import { describe, expect, it } from "vitest";

import { useRequestGuard } from "@/composables/useRequestGuard";

/**
 * 请求序号守卫的边界。
 *
 * 这段逻辑的价值全在「乱序」两个字上：只有出现两个并发请求、且旧的那个后返回时，
 * 守卫才会起作用。手工点页面几乎复现不出来，只能靠用例把顺序固定住。
 */
describe("useRequestGuard", () => {
  it("首次请求的令牌立即有效", () => {
    const guard = useRequestGuard();
    const token = guard.next();
    expect(guard.isCurrent(token)).toBe(true);
  });

  it("发出新请求后，旧令牌失效", () => {
    const guard = useRequestGuard();
    const first = guard.next();
    const second = guard.next();

    // 关键断言：旧请求后到时必须被丢弃，否则会把新数据覆盖成旧的
    expect(guard.isCurrent(first)).toBe(false);
    expect(guard.isCurrent(second)).toBe(true);
  });

  it("只有最后一次发起的请求被采纳", () => {
    const guard = useRequestGuard();
    const tokens = [guard.next(), guard.next(), guard.next()];

    expect(tokens.filter((token) => guard.isCurrent(token))).toHaveLength(1);
    expect(guard.isCurrent(tokens[tokens.length - 1])).toBe(true);
  });

  it("多次判断同一令牌结果稳定，不会自增", () => {
    const guard = useRequestGuard();
    const token = guard.next();

    // isCurrent 是纯判断：连查三次不能把序号推进，否则第二次就会误判为过期
    expect(guard.isCurrent(token)).toBe(true);
    expect(guard.isCurrent(token)).toBe(true);
    expect(guard.isCurrent(token)).toBe(true);
  });

  it("序号只读暴露，外部无法篡改", () => {
    const guard = useRequestGuard();
    guard.next();
    guard.next();

    expect(guard.sequence.value).toBe(2);
  });
});
