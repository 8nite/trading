import { MongoClient } from 'mongodb';
import dotenv from 'dotenv';

dotenv.config();

const uri = process.env.MONGODB_URI;
const dbName = process.env.MONGODB_DB || 'tradingchart';

let client;
let db;
let connectionAttempt = 0;
const MAX_RETRIES = 5;

export async function connectDB() {
  if (db) return db;

  for (let attempt = 1; attempt <= MAX_RETRIES; attempt++) {
    try {
      console.log(`MongoDB connection attempt ${attempt}/${MAX_RETRIES}...`);
      client = new MongoClient(uri, {
        serverSelectionTimeoutMS: 10000,
        connectTimeoutMS: 10000,
        socketTimeoutMS: 30000,
      });
      await client.connect();
      db = client.db(dbName);
      console.log(`Connected to MongoDB database: ${dbName}`);

      // Ensure indexes (ignore errors if they already exist)
      try {
        await db.collection('ohlc_data').createIndex(
          { instrument: 1, timestamp: 1 },
          { unique: true }
        );
        await db.collection('instruments').createIndex(
          { symbol: 1 },
          { unique: true }
        );
      } catch (e) {
        console.warn('Index creation warning:', e.message);
      }

      return db;
    } catch (err) {
      console.error(`Connection attempt ${attempt} failed:`, err.message);
      if (client) {
        try { await client.close(); } catch (e) {}
        client = null;
      }
      if (attempt < MAX_RETRIES) {
        const delay = Math.min(attempt * 2000, 10000);
        console.log(`Retrying in ${delay / 1000}s...`);
        await new Promise(r => setTimeout(r, delay));
      }
    }
  }

  throw new Error(`Failed to connect to MongoDB after ${MAX_RETRIES} attempts`);
}

export function getDB() {
  if (!db) throw new Error('Database not connected. Call connectDB() first.');
  return db;
}

export async function closeDB() {
  if (client) {
    await client.close();
    client = null;
    db = null;
  }
}
