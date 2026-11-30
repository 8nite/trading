"""GasOracle — live Polygon execution-cost feed for paper fills.

Paper fills execute at real book prices, but a real Polymarket order also
pays on-chain gas (limit-order placement ≈140k gas on Polygon). Without it
the paper ledger undercounts every fill by a few cents — invisible per trade,
material over 30k fills.

No keys, no wallet, still paper: the oracle only READS two public endpoints:

* the official Polygon gas station (``standard.maxFee``, gwei) with
  ``eth_gasPrice`` public RPCs as fallback → wei per gas unit;
* Coinbase spot ``POL-USD`` (fallback ``MATIC-USD``, then CoinGecko)
  → POL in USD.

(Binance + keyless RPCs are dead from cluster egress — 451 geo-block and
401/403 auth walls, verified 2026-09-22 — so they are not in the list.)

``usd_per_order = gas_price_wei × POL_USD × GAS_PER_ORDER / 1e18``

Refreshes every ``ENGINE_GAS_POLL_S`` (default 60 s) on a daemon thread and
mirrors into ``EngineState.gas``. When every source fails it holds the last
good value, and with no good value yet it serves the conservative
``ENGINE_GAS_FALLBACK_USD`` flagged ``stale=True`` — paper fills then
overpay slightly rather than silently paying nothing.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

#: Official Polygon gas station (keyless, standard.maxFee in gwei).
GAS_STATION_URL = "https://gasstation.polygon.technology/v2"

#: Public keyless Polygon RPCs for the eth_gasPrice fallback, tried in order.
DEFAULT_RPC_URLS = (
    "https://polygon-bor-rpc.publicnode.com",
    "https://polygon-rpc.com",
)

#: Keyless POL/USD price legs, tried in order.
PRICE_URLS = (
    "https://api.coinbase.com/v2/prices/POL-USD/spot",
    "https://api.coinbase.com/v2/prices/MATIC-USD/spot",
    "https://api.coingecko.com/api/v3/simple/price"
    "?ids=matic-network&vs_currencies=usd",
)


def _parse_pol_usd(payload: Any) -> Optional[float]:
    """Extract a USD price from a Coinbase-spot or CoinGecko payload."""
    try:
        if isinstance(payload, dict) and isinstance(
                payload.get("data"), dict):
            return float(payload["data"]["amount"])      # Coinbase
        if isinstance(payload, dict) and isinstance(
                payload.get("matic-network"), dict):
            return float(payload["matic-network"]["usd"])  # CoinGecko
    except (TypeError, ValueError, KeyError):
        pass
    return None


def _parse_station_gwei(payload: Any) -> Optional[float]:
    """Extract standard.maxFee (gwei) from a gas-station v2 payload."""
    try:
        return float(payload["standard"]["maxFee"])
    except (TypeError, ValueError, KeyError):
        return None

#: HTTP timeout per leg (two legs per refresh; never stall the engine).
HTTP_TIMEOUT_S = 8.0


def usd_per_order(gas_price_wei: float, pol_usd: float,
                  gas_per_order: int) -> float:
    """One on-chain order placement in USD. Pure, unit-testable."""
    return float(gas_price_wei) * float(pol_usd) * int(gas_per_order) / 1e18


class GasOracle:
    """Poll live Polygon gas → mirror USD-per-order into EngineState."""

    def __init__(self, state=None, interval_s: float = 60.0,
                 gas_per_order: int = 140_000,
                 fallback_usd: float = 0.10,
                 rpc_urls: Optional[List[str]] = None,
                 session=None) -> None:
        from engine.config import config
        from engine.state import get_state

        self.state = state if state is not None else get_state()
        try:
            self.interval_s = max(10.0, float(interval_s))
        except (TypeError, ValueError):
            self.interval_s = 60.0
        try:
            self.gas_per_order = max(21000, int(gas_per_order))
        except (TypeError, ValueError):
            self.gas_per_order = int(config.ENGINE_GAS_PER_ORDER)
        try:
            self.fallback_usd = max(0.0, float(fallback_usd))
        except (TypeError, ValueError):
            self.fallback_usd = float(config.ENGINE_GAS_FALLBACK_USD)
        self.rpc_urls = list(rpc_urls or config.ENGINE_GAS_RPC_URLS.split(","))
        self._session = session  # injectable transport (tests); else requests
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # -- transport ------------------------------------------------------

    def _get(self, url: str, **kw):
        if self._session is not None:
            return self._session.get(url, **kw)
        import requests
        return requests.get(url, timeout=HTTP_TIMEOUT_S, **kw)

    def _post(self, url: str, payload: Dict[str, Any]):
        if self._session is not None:
            return self._session.post(url, payload)
        import requests
        return requests.post(url, json=payload, timeout=HTTP_TIMEOUT_S)

    # -- one refresh -----------------------------------------------------

    def refresh_once(self) -> Dict[str, Any]:
        """Fetch gasPrice + POL/USD, mirror into state, return the snapshot."""
        gas_wei: Optional[float] = None
        try:
            station = self._get(GAS_STATION_URL,
                                headers={"User-Agent": "polymarket-engine/1.0"})
            gwei = _parse_station_gwei(station.json())
            if gwei and gwei > 0:
                gas_wei = gwei * 1e9
        except Exception:  # noqa: BLE001 — fall through to RPCs
            pass
        if gas_wei is None:
            for rpc in self.rpc_urls:
                rpc = (rpc or "").strip()
                if not rpc:
                    continue
                try:
                    resp = self._post(
                        rpc, {"jsonrpc": "2.0", "id": 1,
                              "method": "eth_gasPrice", "params": []})
                    gas_wei = float(int(resp.json()["result"], 16))
                    break
                except Exception:  # noqa: BLE001 — try next RPC
                    continue
        pol_usd: Optional[float] = None
        for url in PRICE_URLS:
            try:
                resp = self._get(
                    url, headers={"User-Agent": "polymarket-engine/1.0"})
                pol_usd = _parse_pol_usd(resp.json())
                if pol_usd and pol_usd > 0:
                    break
                pol_usd = None
            except Exception:  # noqa: BLE001 — try next ticker
                pol_usd = None
        now = time.time()
        if gas_wei is not None and pol_usd:
            snap = {
                "usd_per_order": round(
                    usd_per_order(gas_wei, pol_usd, self.gas_per_order), 6),
                "gas_price_wei": gas_wei,
                "pol_usd": pol_usd,
                "gas_per_order": self.gas_per_order,
                "stale": False,
                "ts": now,
            }
        else:
            prev = {}
            try:
                prev = self.state.gas_snapshot() or {}
            except Exception:  # noqa: BLE001 — degraded fallback
                pass
            snap = {
                "usd_per_order": round(float(
                    prev.get("usd_per_order") or self.fallback_usd), 6),
                "gas_price_wei": prev.get("gas_price_wei"),
                "pol_usd": prev.get("pol_usd"),
                "gas_per_order": self.gas_per_order,
                "stale": True,
                "ts": now,
            }
        try:
            self.state.gas_update(**snap)
        except Exception:  # noqa: BLE001 — mirror must not break polling
            logger.exception("gas mirror failed")
        return snap

    # -- lifecycle ---------------------------------------------------------

    @property
    def alive(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run,
                                        name="engine-gas-oracle",
                                        daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.refresh_once()
            except Exception:  # noqa: BLE001 — oracle never dies
                logger.exception("gas refresh failed")
            self._stop_event.wait(self.interval_s)
