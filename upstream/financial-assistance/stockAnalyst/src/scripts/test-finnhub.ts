
import { appConfig } from '../config';
import { fetchWithRetry } from '../utils/http';

async function main() {
  console.log('Testing Finnhub Price Fetch...');
  const symbol = 'IBM';
  const apiKey = appConfig.finnhubApiKey;
  
  if (!apiKey) {
    console.error('No FINNHUB_API_KEY found');
    return;
  }

  // Finnhub candle endpoint
  // resolution=D (Daily), M (Monthly)
  const now = Math.floor(Date.now() / 1000);
  const from = now - 30 * 24 * 60 * 60; // 30 days ago
  const url = `https://finnhub.io/api/v1/stock/candle?symbol=${symbol}&resolution=D&from=${from}&to=${now}&token=${apiKey}`;

  console.log(`Fetching: ${url.replace(apiKey, 'HIDDEN')}`);

  try {
    const res = await fetchWithRetry(url, { retries: 0, timeoutMs: 10000 });
    const json = await res.json();
    console.log('Response:', JSON.stringify(json).substring(0, 200) + '...');
    
    if (json.s === 'ok' && json.c && json.c.length > 0) {
      console.log(`Success! Fetched ${json.c.length} candles.`);
    } else {
      console.log('Failed or no data.');
    }
  } catch (err) {
    console.error('Error:', err);
  }
}

main();
