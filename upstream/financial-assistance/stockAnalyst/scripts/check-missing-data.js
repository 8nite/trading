#!/usr/bin/env node

const DatabaseConstructor = require('better-sqlite3');
const path = require('path');

const dbPath = path.resolve('/home/herbert/.openclaw/workspace/stockAnalyst/data/stock-analyst.sqlite');
const db = new DatabaseConstructor(dbPath);

console.log('=== DATABASE ANALYSIS: Missing Data Report ===\n');

// Get all fundamentals records
const fundStmt = db.prepare('SELECT data FROM documents WHERE type = ?');
const fundRows = fundStmt.all('fundamentals');
const fundamentals = fundRows.map(row => JSON.parse(row.data));

console.log(`Total symbols with ANY fundamentals data: ${fundamentals.length}`);

// Count by field
const hasPE = fundamentals.filter(f => f.pe !== undefined).length;
const hasBeta = fundamentals.filter(f => f.beta !== undefined).length;
const hasPEG = fundamentals.filter(f => f.peg !== undefined).length;
const hasEPS = fundamentals.filter(f => f.epsGrowth !== undefined).length;

console.log(`\nFundamentals Coverage:`);
console.log(`  PE:        ${hasPE} symbols (${(hasPE/fundamentals.length*100).toFixed(1)}%)`);
console.log(`  Beta:      ${hasBeta} symbols (${(hasBeta/fundamentals.length*100).toFixed(1)}%)`);
console.log(`  PEG:       ${hasPEG} symbols (${(hasPEG/fundamentals.length*100).toFixed(1)}%)`);
console.log(`  EPS Growth:${hasEPS} symbols (${(hasEPS/fundamentals.length*100).toFixed(1)}%)`);

// Get symbols and statements
const symbolStmt = db.prepare('SELECT data FROM documents WHERE type = ?');
const symbolRows = symbolStmt.all('symbols');
const symbols = symbolRows.map(row => JSON.parse(row.data));

const stmtRows = db.prepare('SELECT data FROM documents WHERE type = ?').all('statements');
const statements = stmtRows.map(row => JSON.parse(row.data));

console.log(`\nTotal loaded symbols: ${symbols.length}`);
console.log(`Total statement records: ${statements.length}`);

// Get unique symbols with statements
const stmtSymbols = new Set(statements.map(s => s.symbol));
console.log(`Symbols with ANY statement data: ${stmtSymbols.size}`);

// Find symbols completely missing fundamentals
const fundSymbols = new Set(fundamentals.map(f => f.symbol));
const missingFundComplete = symbols.filter(s => !fundSymbols.has(s.ticker)).length;

console.log(`\nSymbols with NO fundamentals at all: ${missingFundComplete} (${(missingFundComplete/symbols.length*100).toFixed(1)}%)`);
console.log(`Symbols with at least PE: ${symbols.filter(s => fundSymbols.has(s.ticker)).length}`);

// Show some symbols missing data
const symbolsMissingAll = symbols.filter(s => !fundSymbols.has(s.ticker)).slice(0, 20);
if (symbolsMissingAll.length > 0) {
  console.log(`\nSample symbols missing ALL fundamentals:`);
  symbolsMissingAll.forEach(s => console.log(`  - ${s.ticker}`));
}

// Show symbols with PE but missing Beta
const withPENoB = fundamentals.filter(f => f.pe !== undefined && f.beta === undefined).slice(0, 10);
if (withPENoB.length > 0) {
  console.log(`\nSample symbols with PE but NO Beta:`);
  withPENoB.forEach(f => console.log(`  - ${f.symbol}`));
}

db.close();
console.log('\nAnalysis complete!');
