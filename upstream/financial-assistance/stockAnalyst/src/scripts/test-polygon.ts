
import { PolygonPriceProvider } from '../datasources/prices/polygonPriceProvider';
import { createLogger } from '../logger';

async function main() {
  console.log('Testing Polygon Price Provider...');
  
  // Mock symbol
  const symbol = {
    ticker: 'IBM',
    exchange: 'US',
    active: true,
    source: 'manual',
    fetchedAt: new Date().toISOString()
  };

  const provider = new PolygonPriceProvider();

  try {
    console.log('Fetching prices...');
    // Lookback 30 days
    const candles = await provider.fetchPrices(symbol, 30);
    
    console.log(`Fetched ${candles.length} candles`);
    if (candles.length > 0) {
      console.log('First candle:', candles[0]);
    } else {
      console.error('No candles returned!');
    }
  } catch (err) {
    console.error('Error fetching prices:', err);
  }
}

main();
