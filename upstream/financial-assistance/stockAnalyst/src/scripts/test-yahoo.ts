
import { YahooPriceProvider } from '../datasources/prices/yahooPriceProvider';
import { createLogger } from '../logger';

async function main() {
  console.log('Testing Yahoo Price Provider...');
  
  // Mock symbol
  const symbol = {
    ticker: 'IBM',
    exchange: 'US',
    active: true,
    source: 'manual',
    fetchedAt: new Date().toISOString()
  };

  const provider = new YahooPriceProvider();

  try {
    console.log('Fetching prices...');
    // Lookback 30 days
    const candles = await provider.fetchPrices(symbol, 30);
    
    console.log(`Fetched ${candles.length} candles`);
    if (candles.length > 0) {
      console.log('First candle:', candles[0]);
      console.log('Last candle:', candles[candles.length - 1]);
    } else {
      console.error('No candles returned!');
    }
  } catch (err) {
    console.error('Error fetching prices:', err);
  }
}

main();
