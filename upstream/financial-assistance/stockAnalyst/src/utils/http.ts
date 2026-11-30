export interface FetchOptions extends RequestInit {
  timeoutMs?: number;
  retries?: number;
  skipOkCheck?: boolean;
  retryDelayMs?: number;
  retryOnStatus?: number[];
  /**
   * Base delay (ms) to use for exponential backoff when encountering 429s.
   * Falls back to retryDelayMs, then 1000ms if not provided.
   */
  rateLimitBaseDelayMs?: number;
}

type RetryError = Error & { status?: number; retryAfterMs?: number };

const parseRetryAfterMs = (header: string | null): number | undefined => {
  if (!header) {
    return undefined;
  }
  const seconds = Number(header);
  if (!Number.isNaN(seconds)) {
    return Math.max(0, seconds * 1000);
  }
  const dateMs = Date.parse(header);
  if (!Number.isNaN(dateMs)) {
    const diff = dateMs - Date.now();
    return diff > 0 ? diff : 0;
  }
  return undefined;
};

export const fetchWithRetry = async (url: string, options: FetchOptions = {}) => {
  const {
    timeoutMs = 10_000,
    retries = 0,
    skipOkCheck = false,
    retryDelayMs = 0,
    retryOnStatus = [],
    rateLimitBaseDelayMs,
    ...init
  } = options;
  const attempt = async (remaining: number): Promise<Response> => {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetch(url, { ...init, signal: controller.signal });
      if (!skipOkCheck && !response.ok) {
        // Only 429 / explicitly configured statuses are retryable. Other
        // 4xx (404/401/403/400) are permanent: retrying them 3x just burns
        // quota and slows the sync loop for zero benefit.
        if (retryOnStatus.includes(response.status) || response.status === 429) {
          const error = new Error(`Request failed with status ${response.status}`) as RetryError;
          error.status = response.status;
          const retryAfter = parseRetryAfterMs(response.headers.get('retry-after'));
          if (retryAfter !== undefined) {
            error.retryAfterMs = retryAfter;
          }
          throw error;
        }
        const fatal = new Error(`Request failed with status ${response.status}`) as RetryError;
        fatal.status = response.status;
        (fatal as unknown as { retryable?: boolean }).retryable = false;
        throw fatal;
      }
      return response;
    } catch (error) {
      if (remaining <= 0) {
        throw error;
      }
      const err = error as RetryError & { retryable?: boolean };
      // Non-retryable client errors fail fast — no point re-requesting.
      if (err.retryable === false) {
        throw error;
      }
      const isRateLimit = err.status === 429;
      // Retryable: 429, configured retryOnStatus, timeouts/aborts, network
      // failures (no status = never got a response). Anything else carrying
      // an explicit 4xx/5xx status that wasn't configured is permanent.
      const hasStatus = typeof err.status === 'number';
      if (hasStatus && !isRateLimit && !retryOnStatus.includes(err.status as number)) {
        throw error;
      }
      const attemptsUsed = retries - remaining;

      const baseDelayForRateLimit = (rateLimitBaseDelayMs ?? retryDelayMs) || 1000;
      const delayMs =
        err.retryAfterMs ??
        (isRateLimit
          ? baseDelayForRateLimit * Math.pow(2, attemptsUsed) // exponential cooldown on 429s
          : retryDelayMs * Math.pow(2, attemptsUsed));

      if (delayMs > 0) {
        await new Promise((resolve) => setTimeout(resolve, delayMs));
      }
      return attempt(remaining - 1);
    } finally {
      clearTimeout(timeout);
    }
  };
  return attempt(retries);
};
