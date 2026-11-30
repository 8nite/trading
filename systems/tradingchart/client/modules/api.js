export function getApiBase() {
  if (window.location.port === '5173') {
    return `${window.location.protocol}//${window.location.hostname}:3000`;
  }
  return '';
}

export const API_TIMEOUTS = {
  default: 10000,
  pineExecute: 65000,
};

export function apiUrl(path) {
  return `${getApiBase()}${path}`;
}

export function apiFetch(path, options) {
  return fetchWithRetry(apiUrl(path), options);
}

async function fetchWithRetry(url, options, attempts = 3) {
  let lastError;

  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    try {
      return await fetchWithTimeout(url, options, options?.timeoutMs ?? API_TIMEOUTS.default);
    } catch (error) {
      lastError = error;
      if (attempt === attempts) break;
      await delay(150 * attempt);
    }
  }

  throw lastError;
}

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function fetchWithTimeout(url, options, timeoutMs) {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const { timeoutMs: _timeoutMs, ...fetchOptions } = options || {};
    const mergedOptions = {
      ...fetchOptions,
      signal: controller.signal,
    };
    return await fetch(url, mergedOptions);
  } catch (error) {
    if (error?.name === 'AbortError') {
      throw new Error(`Request timed out after ${timeoutMs}ms`);
    }
    throw error;
  } finally {
    clearTimeout(timeoutId);
  }
}
