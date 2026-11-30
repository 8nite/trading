import requests
import logging
import json
from typing import List, Optional
from .models import Market
from .resilience import retry_with_backoff, RateLimiter, CircuitBreaker

class PolymarketAPIError(Exception):
    def __init__(self, status_code, message):
        self.status_code = status_code
        self.message = message
        super().__init__(f"API Error {status_code}: {message}")

class PolymarketClient:
    def __init__(self, requests_per_second=5):
        self.gamma_api_url = "https://gamma-api.polymarket.com"
        self.clob_api_url = "https://clob.polymarket.com"
        self.rate_limiter = RateLimiter(requests_per_second)
        self.circuit_breaker = CircuitBreaker()

    @retry_with_backoff()
    def _request(self, method, url, params=None):
        self.rate_limiter.wait()
        @self.circuit_breaker
        def do_request():
            response = requests.request(method, url, params=params)
            if 400 <= response.status_code < 500:
                # This is a client error, and should not be retried.
                # The resilience wrapper will catch this and not retry.
                raise PolymarketAPIError(response.status_code, response.text)
            # This will raise an HTTPError for 5xx codes, which the resilience
            # wrapper will catch and handle for retries.
            response.raise_for_status()
            return response.json()
        return do_request()

    def get_gamma_markets(self, params: Optional[dict] = None) -> List[Market]:
        url = f"{self.gamma_api_url}/markets"
        response_data = self._request("GET", url, params=params)
        if not isinstance(response_data, list):
            logging.warning(f"Gamma API did not return a list. Response: {response_data}")
            return []
        markets = []
        for item in response_data:
            if not isinstance(item, dict): continue
            try: volume = float(item.get('volume', '0.0'))
            except (ValueError, TypeError): volume = 0.0
            try: liquidity = float(item.get('liquidity', '0.0'))
            except (ValueError, TypeError): liquidity = 0.0
            outcomes_str = item.get('outcomes', '[]')
            try: outcomes = json.loads(outcomes_str)
            except (json.JSONDecodeError, TypeError): outcomes = []
            prices_raw = item.get('outcomePrices', '[]')
            try:
                prices_parsed = json.loads(prices_raw) if isinstance(prices_raw, str) else prices_raw
                outcome_prices = [float(p) for p in (prices_parsed or [])]
            except (json.JSONDecodeError, TypeError, ValueError):
                outcome_prices = []
            tokens_raw = item.get('clobTokenIds', '[]')
            try:
                tokens_parsed = json.loads(tokens_raw) if isinstance(tokens_raw, str) else tokens_raw
                clob_token_ids = [str(t) for t in (tokens_parsed or [])]
            except (json.JSONDecodeError, TypeError, ValueError):
                clob_token_ids = []
            markets.append(Market(
                id=item.get('id'),
                question=item.get('question'),
                slug=item.get('slug'),
                category='N/A',
                active=item.get('active'),
                volume=volume,
                outcomes=outcomes,
                liquidity=liquidity,
                start_date='',
                end_date=item.get('endDate', ''),
                outcome_prices=outcome_prices,
                clob_token_ids=clob_token_ids,
            ))
        return markets

    # CLOB prices-history caps the window (~14d verified 2026-09); wider
    # ranges 400. Daily+ charts accumulate across fetch cycles in sqlite.
    HISTORY_DAYS = 14
    HISTORY_FIDELITY_MIN = 60

    def get_market_history(self, token_id: str) -> List[dict]:
        """Price history for one CLOB token → [{'ts', 'price'}] (storage shape).

        Gamma has no /markets/{id}/history endpoint (404s on everything) —
        history lives on the CLOB API keyed by clobTokenIds, not market id.
        """
        import time
        end_ts = int(time.time())
        start_ts = end_ts - self.HISTORY_DAYS * 24 * 3600
        url = f"{self.clob_api_url}/prices-history"
        params = {"market": token_id, "startTs": start_ts,
                  "endTs": end_ts, "fidelity": self.HISTORY_FIDELITY_MIN}
        try:
            data = self._request("GET", url, params=params)
        except PolymarketAPIError as e:
            logging.warning(f"No CLOB history for token {token_id}: {e}")
            return []
        except Exception as e:
            logging.error(f"Unexpected error fetching CLOB history for {token_id}: {e}")
            return []
        points = data.get("history", []) if isinstance(data, dict) else []
        return [{"ts": p["t"], "price": p["p"]} for p in points
                if isinstance(p, dict) and "t" in p and "p" in p]
