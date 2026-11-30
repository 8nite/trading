const Database = require('better-sqlite3');
const db = new Database('/home/herbert/.openclaw/workspace/stockAnalyst/data/stock-analyst.sqlite', { readonly: true });

const sector = process.argv[2] ? process.argv[2].toLowerCase() : '';

// Query analysis records
const stmt = db.prepare("SELECT data FROM documents WHERE type = 'analysis'");
const rows = stmt.all();

let results = [];
for (const row of rows) {
    const data = JSON.parse(row.data);
    // Parse notes to retrieve fundamentals
    const notes = data.notes ? JSON.parse(data.notes) : {};
    const fundamentals = notes.fundamentals;

    // Filter critically missing fundamental data
    if (!fundamentals || 
        typeof fundamentals.pe !== 'number' || 
        typeof fundamentals.beta !== 'number' || 
        typeof fundamentals.peg !== 'number') {
        continue;
    }

    // Filter by sector if provided
    if (sector && (!data.sector || !data.sector.toLowerCase().includes(sector))) {
        continue;
    }

    results.push({
        symbol: data.symbol,
        score: data.score,
        sector: data.sector,
        pe: fundamentals.pe,
        beta: fundamentals.beta,
        peg: fundamentals.peg
    });
}

// Sort by score descending
results.sort((a, b) => b.score - a.score);

console.log("Top High-Scoring Stocks with Complete Fundamentals:");
console.table(results.slice(0, 10));
db.close();
