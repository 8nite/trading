import { describe, expect, it } from "vitest";
import { resolveRedirectBase } from "../lib/login-redirect";

const PROD = "https://trading-dashboard.nexvision.cc";

describe("resolveRedirectBase", () => {
  it("localhost request with DASHBOARD_URL set stays on request origin", () => {
    const base = resolveRedirectBase(
      "http://localhost:3010/api/login",
      "localhost:3010",
      PROD
    );
    expect(base).toBe("http://localhost:3010");
  });

  it("127.0.0.1 request stays on request origin", () => {
    const base = resolveRedirectBase(
      "http://127.0.0.1:3010/api/login",
      "127.0.0.1:3010",
      PROD
    );
    expect(base).toBe("http://127.0.0.1:3010");
  });

  it("prod-host request retains configured DASHBOARD_URL", () => {
    const base = resolveRedirectBase(
      "https://trading-dashboard.nexvision.cc/api/login",
      "trading-dashboard.nexvision.cc",
      PROD
    );
    expect(base).toBe(PROD);
  });

  it("localhost request without DASHBOARD_URL stays on request origin", () => {
    const base = resolveRedirectBase(
      "http://localhost:3010/api/login",
      "localhost:3010",
      undefined
    );
    expect(base).toBe("http://localhost:3010");
  });

  it("non-localhost request without DASHBOARD_URL falls back to default prod", () => {
    const base = resolveRedirectBase(
      "https://trading-dashboard.nexvision.cc/api/login",
      "trading-dashboard.nexvision.cc",
      undefined
    );
    expect(base).toBe(PROD);
  });

  it("missing host header falls back to request URL host (localhost)", () => {
    const base = resolveRedirectBase(
      "http://localhost:3010/api/login",
      null,
      PROD
    );
    expect(base).toBe("http://localhost:3010");
  });

  it("malformed request URL falls back to configured prod", () => {
    const base = resolveRedirectBase("not-a-url", null, PROD);
    expect(base).toBe(PROD);
  });
});
