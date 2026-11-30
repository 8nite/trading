import { readFileSync } from 'fs';
import { MongoClient } from 'mongodb';
import { Interpreter } from '../../server/pine/interpreter.js';
import dotenv from 'dotenv';
dotenv.config();

const code = readFileSync(new URL('./debug-test.pine', import.meta.url), 'utf-8');

const client = new MongoClient(process.env.MONGODB_URI);
await client.connect();
const db = client.db(process.env.MONGODB_DB || 'tradingchart');
let bars = await db.collection('ohlc_data')
  .find({ instrument: 'XAUUSD' }).sort({ timestamp: 1 })
  .project({ _id: 0, instrument: 0 }).limit(30).toArray();
await client.close();

const interp = new Interpreter();
const result = interp.execute(code, bars, { inputs: {} });

console.log('\nLogs:');
result.logs.forEach(l => console.log(`  [${l.level}] ${l.message}`));
