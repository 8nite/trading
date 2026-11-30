/**
 * Resolves the redirect base origin for login responses.
 *
 * Local/dev requests (localhost, 127.0.0.1, ::1) must stay on their request
 * origin so dev logins never bounce to the production host. Deployed
 * production requests retain the configured DASHBOARD_URL origin unchanged.
 */
export function resolveRedirectBase(
  reqUrl: string,
  hostHeader: string | null,
  dashboardUrl: string | undefined
): string {
  const configured =
    dashboardUrl && dashboardUrl.trim() !== ""
      ? dashboardUrl
      : "https://trading-dashboard.nexvision.cc";
  try {
    const requestUrl = new URL(reqUrl);
    const host = hostHeader ?? requestUrl.host;
    const isLocal = /^(localhost|127\.0\.0\.1|\[::1\]|::1)(:\d+)?$/i.test(host);
    if (isLocal) {
      return `${requestUrl.protocol}//${host}`;
    }
    return configured;
  } catch {
    return configured;
  }
}
