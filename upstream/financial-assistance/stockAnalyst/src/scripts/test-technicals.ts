/**
 * Test script for technical analysis service.
 * Usage: npx tsx src/scripts/test-technicals.ts AAPL
 */

import { technicalAnalysisService } from '../services/technicalAnalysisService.js';
import { createLogger } from '../logger/index.js';

const logger = createLogger({ service: 'test-technicals' });

const testSymbol = process.argv[2] || 'AAPL';

const run = async () => {
  console.log(`\nAnalyzing ${testSymbol}...\n`);
  
  const result = await technicalAnalysisService.analyze(testSymbol);

  if (!result) {
    console.log('No result - insufficient data');
    return;
  }

  console.log('=== Technical Analysis Results ===');
  console.log(`Symbol: ${result.symbol}`);
  console.log(`Data Points: ${result.dataPoints}`);
  console.log(`Analyzed At: ${result.analyzedAt}`);
  console.log(`Overall Signal: ${result.overallSignal.toUpperCase()}`);
  
  console.log('\n--- Patterns Detected ---');
  if (result.patterns.length === 0) {
    console.log('None');
  } else {
    for (const p of result.patterns) {
      console.log(`  ${p.pattern}: ${p.signal}`);
    }
  }

  console.log('\n--- Indicators ---');
  for (const i of result.indicators) {
    console.log(`  ${i.name}: ${i.value} (${i.signal})`);
  }
  console.log('');
};

run().catch((err) => {
  logger.error({ err }, 'Test failed');
  process.exit(1);
});
