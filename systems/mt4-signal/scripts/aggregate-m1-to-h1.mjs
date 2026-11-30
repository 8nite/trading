#!/usr/bin/env node
/**
 * Aggregate M1 CSV → H1 CSV for higher-timeframe backtesting.
 * Usage: node aggregate-m1-to-h1.mjs <input-m1.csv> <output-h1.csv>
 */
import { createReadStream } from 'fs';
import { createInterface } from 'readline';
import { writeFileSync } from 'fs';

const [inputPath, outputPath] = process.argv.slice(2);
if (!inputPath || !outputPath) {
  console.error('Usage: node aggregate-m1-to-h1.mjs <input-m1.csv> <output-h1.csv>');
  process.exit(1);
}

async function aggregate() {
  const rl = createInterface({ input: createReadStream(inputPath), crlfDelay: Infinity });

  let headerSkipped = false;
  const lines = [];

  for await (const line of rl) {
    const l = line.trim();
    if (!l) continue;
    if (!headerSkipped) { headerSkipped = true; continue; }
    lines.push(l);
  }

  // Group by hour
  const hourly = new Map();

  for (const l of lines) {
    const [date, time, open, high, low, close, vol] = l.split(',');
    const [hh] = time.split(':');
    const hourKey = date + ' ' + hh + ':00:00';

    if (!hourly.has(hourKey)) {
      hourly.set(hourKey, {
        date,
        time: hh + ':00:00',
        open: +open,
        high: +high,
        low: +low,
        close: +close,
        volume: +vol || 0,
      });
    } else {
      const h = hourly.get(hourKey);
      h.high = Math.max(h.high, +high);
      h.low = Math.min(h.low, +low);
      h.close = +close;
      h.volume += (+vol || 0);
    }
  }

  // Sort by hour key and write
  const sorted = [...hourly.entries()].sort((a, b) => a[0].localeCompare(b[0]));

  const out = ['Date,Time,Open,High,Low,Close,Tick volume'];
  for (const [, h] of sorted) {
    out.push(`${h.date},${h.time},${h.open},${h.high},${h.low},${h.close},${h.volume}`);
  }

  writeFileSync(outputPath, out.join('\n') + '\n');
  console.log(`Aggregated ${lines.length} M1 bars → ${sorted.length} H1 bars`);
  console.log(`Written to ${outputPath}`);
}

aggregate().catch(err => {
  console.error(err);
  process.exit(1);
});
