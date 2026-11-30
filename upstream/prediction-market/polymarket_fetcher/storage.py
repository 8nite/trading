import json
import sqlite3
import logging
from typing import List, Dict
from .models import Market

class Storage:
    """
    Handles storage of Polymarket data in an SQLite database.
    """
    def __init__(self, db_path="polymarket.db"):
        self.db_path = db_path
        self.conn = None
        try:
            self.conn = sqlite3.connect(self.db_path)
            self._create_tables()
        except sqlite3.Error as e:
            logging.error(f"Database error: {e}")
            raise

    def _create_tables(self):
        """
        Creates the necessary database tables if they don't exist.
        """
        cursor = self.conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS markets (
                id TEXT PRIMARY KEY,
                question TEXT NOT NULL,
                slug TEXT,
                category TEXT,
                active BOOLEAN,
                liquidity REAL,
                start_date TEXT,
                end_date TEXT
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS outcomes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                market_id TEXT NOT NULL,
                name TEXT NOT NULL,
                price REAL,
                FOREIGN KEY (market_id) REFERENCES markets (id)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS market_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                market_id TEXT NOT NULL,
                timestamp INTEGER NOT NULL,
                price REAL NOT NULL,
                outcome_name TEXT NOT NULL,
                FOREIGN KEY (market_id) REFERENCES markets (id),
                UNIQUE(market_id, timestamp, outcome_name)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS predictions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                market_id TEXT NOT NULL,
                question TEXT NOT NULL,
                probability_yes REAL NOT NULL,
                probability_no REAL NOT NULL,
                confidence REAL NOT NULL,
                bull_argument TEXT,
                bear_argument TEXT,
                reasoning TEXT,
                key_factors TEXT,
                model TEXT,
                predicted_at TEXT NOT NULL,
                market_price_yes REAL,
                edge REAL,
                recommended_side TEXT,
                kelly_fraction REAL,
                UNIQUE(market_id, predicted_at)
            )
        """)
        # Migrate older predictions tables that lack the odds-analysis columns.
        existing_cols = {row[1] for row in cursor.execute("PRAGMA table_info(predictions)").fetchall()}
        for col, ddl in (
            ("market_price_yes", "ALTER TABLE predictions ADD COLUMN market_price_yes REAL"),
            ("edge", "ALTER TABLE predictions ADD COLUMN edge REAL"),
            ("recommended_side", "ALTER TABLE predictions ADD COLUMN recommended_side TEXT"),
            ("kelly_fraction", "ALTER TABLE predictions ADD COLUMN kelly_fraction REAL"),
        ):
            if col not in existing_cols:
                cursor.execute(ddl)
        self.conn.commit()

    def save_markets(self, markets: List[Market]):
        if not self.conn: return
        cursor = self.conn.cursor()
        markets_to_insert = []
        outcomes_to_insert = []
        for market in markets:
            if not market.id: continue
            markets_to_insert.append((market.id, market.question, market.slug, market.category, market.active, market.liquidity, market.start_date or "", market.end_date or ""))
            cursor.execute("DELETE FROM outcomes WHERE market_id = ?", (market.id,))
            prices = market.outcome_prices or []
            for idx, outcome_name in enumerate(market.outcomes):
                if isinstance(outcome_name, str):
                    price = prices[idx] if idx < len(prices) else None
                    outcomes_to_insert.append((market.id, outcome_name, price))
        try:
            cursor.executemany("INSERT OR REPLACE INTO markets (id, question, slug, category, active, liquidity, start_date, end_date) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", markets_to_insert)
            cursor.executemany("INSERT INTO outcomes (market_id, name, price) VALUES (?, ?, ?)", outcomes_to_insert)
            self.conn.commit()
            logging.info(f"Successfully saved {len(markets_to_insert)} markets and {len(outcomes_to_insert)} outcomes.")
        except sqlite3.Error as e:
            logging.error(f"Failed to save market data: {e}")
            self.conn.rollback()

    def save_market_history(self, market_id: str, outcome_name: str, history_data: List[Dict]):
        if not self.conn: return
        cursor = self.conn.cursor()
        history_to_insert = []
        for point in history_data:
            ts = point.get('ts')
            price = point.get('price')
            if ts is not None and price is not None:
                history_to_insert.append((market_id, ts, price, outcome_name))
        try:
            cursor.executemany("INSERT OR IGNORE INTO market_history (market_id, timestamp, price, outcome_name) VALUES (?, ?, ?, ?)", history_to_insert)
            self.conn.commit()
        except sqlite3.Error as e:
            logging.error(f"Failed to save market history for {market_id}: {e}")
            self.conn.rollback()

    def get_markets_from_db(self) -> List[dict]:
        if not self.conn: return []
        cursor = self.conn.cursor()
        cursor.execute("SELECT id, question, slug, category, active, liquidity FROM markets ORDER BY liquidity DESC")
        markets = cursor.fetchall()
        results = []
        for market_row in markets:
            market_id, question, slug, category, active, liquidity = market_row
            market_dict = {'id': market_id, 'question': question, 'slug': slug, 'category': category, 'active': bool(active), 'liquidity': liquidity, 'outcomes': []}
            cursor.execute("SELECT name, price FROM outcomes WHERE market_id = ?", (market_id,))
            outcomes = cursor.fetchall()
            for outcome_row in outcomes:
                market_dict['outcomes'].append({'name': outcome_row[0], 'price': outcome_row[1]})
            results.append(market_dict)
        return results

    def get_market_history_from_db(self, market_id: str) -> Dict[str, List[Dict]]:
        if not self.conn: return {}
        cursor = self.conn.cursor()
        cursor.execute("SELECT outcome_name, timestamp, price FROM market_history WHERE market_id = ? ORDER BY timestamp ASC", (market_id,))
        rows = cursor.fetchall()
        history_by_outcome = {}
        for row in rows:
            outcome_name, timestamp, price = row
            if outcome_name not in history_by_outcome:
                history_by_outcome[outcome_name] = []
            history_by_outcome[outcome_name].append({'x': timestamp * 1000, 'y': price}) # Multiply by 1000 for JS timestamps
        return history_by_outcome

    def save_prediction(self, prediction: dict):
        if not self.conn:
            return
        cursor = self.conn.cursor()
        try:
            cursor.execute(
                """INSERT OR IGNORE INTO predictions
                   (market_id, question, probability_yes, probability_no, confidence,
                    bull_argument, bear_argument, reasoning, key_factors, model, predicted_at,
                    market_price_yes, edge, recommended_side, kelly_fraction)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    prediction["market_id"],
                    prediction["question"],
                    prediction["probability_yes"],
                    prediction["probability_no"],
                    prediction["confidence"],
                    prediction.get("bull_argument", ""),
                    prediction.get("bear_argument", ""),
                    prediction.get("reasoning", ""),
                    json.dumps(prediction.get("key_factors", [])),
                    prediction.get("model", ""),
                    prediction["predicted_at"],
                    prediction.get("market_price_yes"),
                    prediction.get("edge"),
                    prediction.get("recommended_side"),
                    prediction.get("kelly_fraction"),
                ),
            )
            self.conn.commit()
        except sqlite3.Error as e:
            logging.error(f"Failed to save prediction: {e}")
            self.conn.rollback()

    def get_latest_predictions(self, limit: int = 20) -> list:
        if not self.conn:
            return []
        cursor = self.conn.cursor()
        cursor.execute(
            """SELECT p.market_id, p.question, p.probability_yes, p.probability_no,
                      p.confidence, p.reasoning, p.key_factors, p.model, p.predicted_at,
                      p.market_price_yes, p.edge, p.recommended_side, p.kelly_fraction
               FROM predictions p
               INNER JOIN (
                   SELECT market_id, MAX(predicted_at) AS max_ts
                   FROM predictions GROUP BY market_id
               ) latest ON p.market_id = latest.market_id AND p.predicted_at = latest.max_ts
               ORDER BY p.predicted_at DESC
               LIMIT ?""",
            (limit,),
        )
        rows = cursor.fetchall()
        results = []
        for r in rows:
            results.append({
                "market_id": r[0],
                "question": r[1],
                "probability_yes": r[2],
                "probability_no": r[3],
                "confidence": r[4],
                "reasoning": r[5],
                "key_factors": json.loads(r[6]) if r[6] else [],
                "model": r[7],
                "predicted_at": r[8],
                "market_price_yes": r[9],
                "edge": r[10],
                "recommended_side": r[11],
                "kelly_fraction": r[12],
            })
        return results

    def get_predictions_for_market(self, market_id: str) -> list:
        if not self.conn:
            return []
        cursor = self.conn.cursor()
        cursor.execute(
            """SELECT probability_yes, probability_no, confidence, bull_argument,
                      bear_argument, reasoning, key_factors, model, predicted_at,
                      market_price_yes, edge, recommended_side, kelly_fraction
               FROM predictions WHERE market_id = ? ORDER BY predicted_at DESC""",
            (market_id,),
        )
        rows = cursor.fetchall()
        return [
            {
                "probability_yes": r[0],
                "probability_no": r[1],
                "confidence": r[2],
                "bull_argument": r[3],
                "bear_argument": r[4],
                "reasoning": r[5],
                "key_factors": json.loads(r[6]) if r[6] else [],
                "model": r[7],
                "predicted_at": r[8],
                "market_price_yes": r[9],
                "edge": r[10],
                "recommended_side": r[11],
                "kelly_fraction": r[12],
            }
            for r in rows
        ]

    def __del__(self):
        if self.conn: self.conn.close()
