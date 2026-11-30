import Database from 'better-sqlite3';
import path from 'node:path';

const dbPath = path.resolve(process.cwd(), 'data', 'stock-analyst.sqlite');
const db = new Database(dbPath);

console.log('=== Fundamentals Data Completeness Check ===\n');

// Check fundamentals field coverage
const fundamentalsFields = [
  'pe', 'beta', 'peg', 'profitMargin', 'operatingMargin', 
  'returnOnEquity', 'evToEBITDA', 'priceToBookRatio', 
  'quarterlyEarningsGrowthYOY', 'marketCap', 'sector'
];

// Get all fundamentals documents
const fundamentalsQuery = `
  SELECT data FROM documents WHERE type = 'fundamentals'
`;
const fundamentalsRows = db.prepare(fundamentalsQuery).all() as { data: string }[];
const fundamentals = fundamentalsRows.map(row => JSON.parse(row.data));

console.log('Fundamentals field coverage:');
console.log(`  Total records: ${fundamentals.length}`);

const stats: Record<string, number> = { total: fundamentals.length };
for (const field of fundamentalsFields) {
  const count = fundamentals.filter(f => f[field] !== undefined && f[field] !== null).length;
  stats[`has_${field}`] = count;
  const pct = fundamentals.length > 0 ? ((count / fundamentals.length) * 100).toFixed(1) : '0';
  console.log(`  ${field.padEnd(25)}: ${count}/${fundamentals.length} (${pct}%)`);
}

// Check by source
console.log('\n=== By Source ===');
// Group by source
interface SourceStats { count: number; has_profitMargin: number; has_evToEBITDA: number; has_roe: number }
const bySource = fundamentals.reduce((acc, f) => {
  const src = f.source || 'unknown';
  if (!acc[src]) acc[src] = { count: 0, has_profitMargin: 0, has_evToEBITDA: 0, has_roe: 0 };
  acc[src].count++;
  if (f.profitMargin !== undefined && f.profitMargin !== null) acc[src].has_profitMargin++;
  if (f.evToEBITDA !== undefined && f.evToEBITDA !== null) acc[src].has_evToEBITDA++;
  if (f.returnOnEquity !== undefined && f.returnOnEquity !== null) acc[src].has_roe++;
  return acc;
}, {} as Record<string, SourceStats>);
for (const [source, data] of Object.entries(bySource)) {
  console.log(`  ${source}: ${data.count} records (profitMargin: ${data.has_profitMargin}, evToEBITDA: ${data.has_evToEBITDA}, ROE: ${data.has_roe})`);
}

// Sample of recent fundamentals
console.log('\n=== Sample Recent Fundamentals (5 from AV source) ===');
const avFundamentals = fundamentals
  .filter(f => f.source === 'alpha-vantage-fundamentals')
  .sort((a, b) => (b.fetchedAt || '').localeCompare(a.fetchedAt || ''))
  .slice(0, 5);
for (const row of avFundamentals) {
  const { symbol, source, pe, peg, beta, profitMargin, operatingMargin, returnOnEquity, evToEBITDA, priceToBookRatio, quarterlyEarningsGrowthYOY } = row;
  console.log(`  ${symbol}:`, JSON.stringify({ symbol, source, pe, peg, beta, profitMargin, operatingMargin, returnOnEquity, evToEBITDA, priceToBookRatio, quarterlyEarningsGrowthYOY }, null, 2));
}

// Check statements coverage
console.log('\n=== Statements Data Coverage ===');
const statementsQuery = `SELECT data FROM documents WHERE type = 'statements'`;
const statementsRows = db.prepare(statementsQuery).all() as { data: string }[];
const statements = statementsRows.map(row => JSON.parse(row.data));
const statsByKind = statements.reduce((acc, s) => {
  const kind = s.kind || 'unknown';
  if (!acc[kind]) acc[kind] = { symbols: new Set(), count: 0 };
  acc[kind].symbols.add(s.symbol);
  acc[kind].count++;
  return acc;
}, {} as Record<string, { symbols: Set<string>, count: number }>);
for (const [kind, data] of Object.entries(statsByKind)) {
  console.log(`  ${kind}: ${data.symbols.size} symbols, ${data.count} records`);
}

// Check analysis scores
console.log('\n=== Analysis Scores Distribution ===');
const analysisQuery = `SELECT data FROM documents WHERE type = 'analysis'`;
const analysisRows = db.prepare(analysisQuery).all() as { data: string }[];
const analyses = analysisRows.map(row => JSON.parse(row.data));
const scoreRanges = { 'negative (<0)': 0, 'low (0-5)': 0, 'medium (5-15)': 0, 'high (15-25)': 0, 'very high (25+)': 0 };
for (const a of analyses) {
  const score = a.score || 0;
  if (score < 0) scoreRanges['negative (<0)']++;
  else if (score < 5) scoreRanges['low (0-5)']++;
  else if (score < 15) scoreRanges['medium (5-15)']++;
  else if (score < 25) scoreRanges['high (15-25)']++;
  else scoreRanges['very high (25+)']++;
}
for (const [range, count] of Object.entries(scoreRanges)) {
  console.log(`  ${range}: ${count} symbols`);
}

// Top 10 scored symbols
console.log('\n=== Top 10 Scored Symbols ===');
const topSymbols = analyses
  .sort((a, b) => (b.score || 0) - (a.score || 0))
  .slice(0, 10);
for (const row of topSymbols) {
  console.log(`  ${row.symbol}: ${row.score} (${row.sector || 'no sector'})`);
}

db.close();
