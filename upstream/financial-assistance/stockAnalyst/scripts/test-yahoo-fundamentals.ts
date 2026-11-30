import { YahooFundamentalsProvider } from '../src/datasources/fundamentals/yahooFundamentalsProvider';
import dotenv from 'dotenv';

dotenv.config();

async function main() {
  console.log('Testing Yahoo Fundamentals Provider (Enhanced)...\n');
  
  const symbols = [
    { ticker: 'AAPL', exchange: 'US', active: true, source: 'manual', fetchedAt: new Date().toISOString() },
    { ticker: 'MSFT', exchange: 'US', active: true, source: 'manual', fetchedAt: new Date().toISOString() },
    { ticker: 'GOOGL', exchange: 'US', active: true, source: 'manual', fetchedAt: new Date().toISOString() },
  ];

  const provider = new YahooFundamentalsProvider();

  for (const symbol of symbols) {
    try {
      console.log(`\n=== Fetching fundamentals for ${symbol.ticker} ===`);
      const result = await provider.fetchFundamentals(symbol);
      
      if (result) {
        console.log(`Fields fetched: ${Object.keys(result).length}`);
        console.log('Data:', JSON.stringify(result, null, 2));
        
        // Check for key fields
        const keyFields = ['profitMargin', 'operatingMargin', 'returnOnEquity', 'evToEBITDA', 'priceToBookRatio', 'sector'];
        console.log('\nKey field presence:');
        for (const field of keyFields) {
          const value = (result as any)[field];
          const present = value !== undefined && value !== null;
          console.log(`  ${field.padEnd(20)}: ${present ? '✓' : '✗'} ${present ? `(${value})` : ''}`);
        }
      } else {
        console.error(`No fundamentals returned for ${symbol.ticker}!`);
      }
    } catch (err) {
      console.error(`Error fetching fundamentals for ${symbol.ticker}:`, err);
    }
    
    // Small delay between requests
    await new Promise(r => setTimeout(r, 500));
  }
  
  console.log('\n=== Test Complete ===');
}

main().catch(console.error);
