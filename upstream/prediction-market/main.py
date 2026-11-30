from polymarket_fetcher.client import PolymarketClient
from polymarket_fetcher.graph_exporter import export_predictions_to_markdown
from polymarket_fetcher.predictor import predict_market
from polymarket_fetcher.storage import Storage
import logging
import os
import re
import time
import json
import sqlite3
from datetime import datetime, timezone, timedelta

# How many top markets to auto-predict per cycle
PREDICT_TOP_N = 5
# Min hours between re-predictions for the same market
PREDICT_MIN_AGE_HOURS = 6
# Fetch interval when running as a loop
FETCH_INTERVAL_SECONDS = 15 * 60
# Minimum days until market end date to include
MIN_DAYS_TO_END = 30

_TECH_PATTERNS = [re.compile(r, re.I) for r in [
    r"\bai\b", r"\bartificial intelligence\b", r"\bmachine learning\b",
    r"\bopenai\b", r"\banthropic\b", r"\bchatgpt\b", r"\bgpt\b", r"\bgemini\b",
    r"\bdeepseek\b", r"\bllm\b", r"\bgpu\b", r"\bnvidia\b", r"\bchip\b",
    r"\bsemiconductor\b", r"\bapple\b", r"\bgoogle\b", r"\bmicrosoft\b",
    r"\bamazon\b", r"\btesla\b", r"\bspacex\b",
    r"\bipo\b", r"\bmarket cap\b", r"\bstartup\b", r"\bsoftware\b",
    r"\btech\b", r"\btechnology\b",
    r"\bcrypto\b", r"\bbitcoin\b", r"\bethereum\b", r"\bblockchain\b",
    r"\bfdv\b", r"\bsolana\b", r"\bhyperliquid\b", r"\bdefi\b",
    r"\bnft\b", r"\bweb3\b", r"\bstablecoin\b", r"\bcoinbase\b",
]]

_ECONOMY_PATTERNS = [re.compile(r, re.I) for r in [
    r"\bfed\b", r"\bfederal reserve\b", r"\bfomc\b",
    r"\binterest rate\b", r"\brate hike\b", r"\brate cut\b",
    r"\binflation\b", r"\bcpi\b", r"\bgdp\b", r"\brecession\b",
    r"\bunemployment\b", r"\btariff\b", r"\btrade (war|deal)\b",
    r"\bdeficit\b", r"\btreasury\b", r"\bstock market\b",
    r"\beconomy\b", r"\beconomic\b", r"\bfiscal\b", r"\bmonetary policy\b",
    r"\bnasdaq\b", r"\bstock market\b",
]]


def _is_tech_or_economy(question: str) -> bool:
    return any(p.search(question) for p in _TECH_PATTERNS + _ECONOMY_PATTERNS)


def _has_long_enough_end(end_date: str) -> bool:
    if not end_date:
        return False
    try:
        end_dt = datetime.fromisoformat(end_date.replace("Z", "+00:00"))
        return end_dt >= datetime.now(timezone.utc) + timedelta(days=MIN_DAYS_TO_END)
    except Exception:
        return False

# ponytail: same file as the engine in prod (ENGINE_DB_PATH=/app/data/...),
# plain ./polymarket.db locally. Status sits next to the DB so API + fetcher
# agree in every environment.
DB_PATH = os.environ.get("ENGINE_DB_PATH", "polymarket.db")
STATUS_PATH = os.path.join(os.path.dirname(os.path.abspath(DB_PATH)),
                           "system_status.json")
# Cluster image has no `opencode` CLI: CronJob sets PREDICT_ENABLED=0 and
# still delivers markets/history; predictions run where the CLI exists.
PREDICT_ENABLED = os.environ.get("PREDICT_ENABLED", "1") not in (
    "0", "", "false", "False")
logger = logging.getLogger(__name__)


def _purge_out_of_scope(kept_markets):
    """Remove markets from DB that no longer match our filters."""
    kept_ids = {m.id for m in kept_markets}
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    all_ids = {r[0] for r in cur.execute("SELECT id FROM markets").fetchall()}
    remove_ids = all_ids - kept_ids
    if remove_ids:
        placeholders = ",".join("?" * len(remove_ids))
        cur.execute(f"DELETE FROM market_history WHERE market_id IN ({placeholders})", list(remove_ids))
        cur.execute(f"DELETE FROM outcomes WHERE market_id IN ({placeholders})", list(remove_ids))
        cur.execute(f"DELETE FROM predictions WHERE market_id IN ({placeholders})", list(remove_ids))
        cur.execute(f"DELETE FROM markets WHERE id IN ({placeholders})", list(remove_ids))
        conn.commit()
        logger.info(f"Purged {len(remove_ids)} out-of-scope markets from DB.")
    conn.close()


def run_fetch_cycle():
    logger.info("--- Starting fetch cycle ---")
    status = {
        "last_fetch_timestamp": None,
        "last_fetch_status": "RUNNING",
        "total_markets_in_db": 0,
        "circuit_breaker_state": "UNKNOWN",
        "error": None,
    }

    try:
        client = PolymarketClient()
        storage = Storage(db_path=DB_PATH)
        status["circuit_breaker_state"] = client.circuit_breaker.state

        logger.info("Fetching active markets from Gamma API...")
        params = {
            "active": "true", "closed": "false",
            "limit": "100", "order": "liquidity", "ascending": "false",
        }
        all_markets = []
        for offset in range(0, 1000, 100):
            params["offset"] = str(offset)
            page = client.get_gamma_markets(params=params)
            all_markets.extend(page)
            if len(page) < 100:
                break

        markets = [
            m for m in all_markets
            if _is_tech_or_economy(m.question or "")
            and _has_long_enough_end(m.end_date or "")
        ]
        logger.info(
            f"Fetched {len(all_markets)} markets → {len(markets)} match "
            f"tech/economy + >= {MIN_DAYS_TO_END}d end date."
        )

        if markets:
            storage.save_markets(markets)
            _purge_out_of_scope(markets)

            logger.info("Fetching price history...")
            for m in markets:
                if not m.id or not m.outcomes:
                    continue
                tokens = m.clob_token_ids or []
                for idx, outcome in enumerate(m.outcomes):
                    if idx >= len(tokens):
                        continue
                    history = client.get_market_history(tokens[idx])
                    if history:
                        storage.save_market_history(m.id, outcome, history)
                    time.sleep(0.2)

            # Auto-predict top N markets that haven't been predicted recently
            if PREDICT_ENABLED:
                run_prediction_cycle(markets, storage)
            else:
                logger.info("Prediction cycle disabled (PREDICT_ENABLED=0).")
            # Export predictions to markdown for graphify knowledge graph
            export_predictions_to_markdown(DB_PATH)
        else:
            logger.warning("No markets fetched.")

        status["last_fetch_status"] = "OK"

    except Exception as e:
        logger.error(f"Fetch cycle error: {e}", exc_info=True)
        status["last_fetch_status"] = "ERROR"
        status["error"] = str(e)

    finally:
        status["last_fetch_timestamp"] = datetime.now(timezone.utc).isoformat()
        try:
            conn = sqlite3.connect(DB_PATH)
            status["total_markets_in_db"] = conn.execute("SELECT COUNT(*) FROM markets").fetchone()[0]
            conn.close()
        except Exception:
            pass
        with open(STATUS_PATH, "w") as f:
            json.dump(status, f)
        logger.info("--- Fetch cycle complete ---")


def run_prediction_cycle(markets, storage):
    """Predict top N markets that haven't been predicted in the last PREDICT_MIN_AGE_HOURS."""
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=PREDICT_MIN_AGE_HOURS)).isoformat()
    # Get recently predicted market IDs
    try:
        conn = sqlite3.connect(DB_PATH)
        recent_ids = set(
            r[0] for r in conn.execute(
                "SELECT market_id FROM predictions WHERE predicted_at > ?", (cutoff,)
            ).fetchall()
        )
        conn.close()
    except Exception:
        recent_ids = set()

    candidates = [m for m in markets if m.id and m.id not in recent_ids]
    # Sort by liquidity descending, take top N
    candidates.sort(key=lambda m: m.liquidity or 0, reverse=True)
    targets = candidates[:PREDICT_TOP_N]

    if not targets:
        logger.info("All top markets have recent predictions — skipping prediction cycle.")
        return

    logger.info(f"Running predictions for {len(targets)} markets...")
    for market in targets:
        try:
            prediction = predict_market(market)
            storage.save_prediction(prediction)
            logger.info(
                f"  ✓ {market.question[:60]} → YES {prediction['probability_yes']:.0%} "
                f"(conf {prediction['confidence']:.0%})"
            )
        except Exception as e:
            logger.error(f"  ✗ Prediction failed for {market.id}: {e}")


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )
    run_fetch_cycle()


def main_loop():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )
    while True:
        run_fetch_cycle()
        logger.info(f"Sleeping {FETCH_INTERVAL_SECONDS}s until next cycle...")
        time.sleep(FETCH_INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
