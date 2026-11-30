"""Futu OpenD client wrapper.

Two contexts:
- OpenQuoteContext: market data, option chains, history
- OpenSecTradeContext: order placement, account info, positions

Both contexts are lazily created and shared across the process.
Connection is auto-retried; callers get a clean failure if OpenD is down.
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Any

import pandas as pd
from futu import (
    RET_ERROR,
    RET_OK,
    OpenQuoteContext,
    OpenSecTradeContext,
    OrderType,
    SecurityFirm,
    TrdEnv,
    TrdSide,
)

from .logging_setup import get_logger

log = get_logger(__name__)


class FutuError(RuntimeError):
    pass


class FutuClient:
    """Thin wrapper around futu-api quote + trade contexts.

    Defaults to HK securities (FUTU_SECURITY) and SIMULATE (paper) environment.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 11111,
        trade_password: str = "",
        trd_env: str = "SIMULATE",
        security_firm: int = SecurityFirm.FUTUSECURITIES,
        max_retries: int = 3,
    ):
        self.host = host
        self.port = port
        self.trade_password = trade_password
        self.trd_env = TrdEnv.SIMULATE if trd_env.upper() == "SIMULATE" else TrdEnv.REAL
        self.security_firm = security_firm
        self.max_retries = max_retries

        self._quote_ctx: OpenQuoteContext | None = None
        self._trade_ctx: OpenSecTradeContext | None = None
        self._acc_id: int | None = None

    # ── Context lifecycle ──────────────────────────────────────────────
    def connect(self) -> None:
        """Open both contexts. Idempotent."""
        if self._quote_ctx is None:
            self._quote_ctx = OpenQuoteContext(self.host, self.port)
            log.info("quote_ctx_opened", host=self.host, port=self.port)
        if self._trade_ctx is None:
            self._trade_ctx = OpenSecTradeContext(
                host=self.host,
                port=self.port,
                security_firm=self.security_firm,
            )
            log.info("trade_ctx_opened", host=self.host, port=self.port)

    def close(self) -> None:
        for name in ("_quote_ctx", "_trade_ctx"):
            ctx = getattr(self, name)
            if ctx is not None:
                try:
                    ctx.close()
                except Exception as e:
                    log.warning("close_failed", ctx=name, err=str(e))
                setattr(self, name, None)

    def __enter__(self) -> "FutuClient":
        self.connect()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ── Health check ───────────────────────────────────────────────────
    def ping(self) -> bool:
        """Return True if OpenD is reachable and quote ctx is alive."""
        try:
            self.connect()
            assert self._quote_ctx is not None
            # get_global_state returns a dict of all market states — no code param needed
            ret, _ = self._quote_ctx.get_global_state()
            return ret == RET_OK
        except Exception as e:
            log.warning("ping_failed", err=str(e))
            return False

    # ── Market data: HSI ──────────────────────────────────────────────
    def hsi_snapshot(self) -> pd.DataFrame:
        """Real-time snapshot for the HSI underlying."""
        self.connect()
        assert self._quote_ctx is not None
        code = "HK.800000"
        ret, data = self._quote_ctx.get_market_snapshot([code])
        if ret != RET_OK:
            raise FutuError(f"snapshot failed: {data}")
        return data

    def hsi_history(
        self, days: int = 365, ktype: str = "K_DAY"
    ) -> pd.DataFrame:
        """Daily K-line for HSI. Returns OHLCV + turnover.

        Always passes explicit start/end (today and today-N) to
        request_history_kline. Without start/end, Futu OpenD returns a chunk
        starting from an internal cursor (often ~1 year stale), not the most
        recent N bars — silently returning old data that the merge-upsert then
        dedupes away, leaving the parquet frozen at the cursor date.
        """
        from datetime import date, timedelta
        from futu import KLType
        self.connect()
        assert self._quote_ctx is not None
        ktype_map = {
            "K_1M": KLType.K_1M, "K_5M": KLType.K_5M, "K_15M": KLType.K_15M,
            "K_30M": KLType.K_30M, "K_60M": KLType.K_60M,
            "K_DAY": KLType.K_DAY, "K_WEEK": KLType.K_WEEK, "K_MON": KLType.K_MON,
        }
        today = date.today()
        start = (today - timedelta(days=days)).strftime("%Y-%m-%d")
        end = today.strftime("%Y-%m-%d")
        # max_count is in BARS, not days. Intraday klines need ~80 bars/day
        # (HK session = 330min); passing max_count=days for a K_5M request
        # silently returned a 3-bar chunk. Daily/weekly/monthly stay as-is.
        intraday = ktype not in ("K_DAY", "K_WEEK", "K_MON")
        max_bars = days * 80 if intraday else days
        ret, data, _ = self._quote_ctx.request_history_kline(
            "HK.800000",
            ktype=ktype_map[ktype],
            start=start,
            end=end,
            max_count=max_bars,
        )
        if ret != RET_OK:
            raise FutuError(f"history kline failed: {data}")
        return data

    # ── Market data: Options chain ────────────────────────────────────
    def hsi_option_expiries(self) -> list[str]:
        """List of option expiry dates (yyyy-MM-dd) for HSI."""
        from futu import IndexOptionType
        self.connect()
        assert self._quote_ctx is not None
        ret, data = self._quote_ctx.get_option_expiration_date(
            "HK.800000", index_option_type=IndexOptionType.NORMAL
        )
        if ret != RET_OK:
            raise FutuError(f"option expiry list failed: {data}")
        return data["strike_time"].astype(str).tolist()

    def hsi_option_chain(
        self, start: str, end: str, data_filter: Any | None = None
    ) -> pd.DataFrame:
        """Option chain for HSI between start/end expiry dates (max 30d span).

        Pass a futu.OptionDataFilter() to filter by delta/iv/etc.
        """
        from futu import IndexOptionType
        self.connect()
        assert self._quote_ctx is not None
        ret, data = self._quote_ctx.get_option_chain(
            "HK.800000",
            start=start,
            end=end,
            index_option_type=IndexOptionType.NORMAL,
            data_filter=data_filter,
        )
        if ret != RET_OK:
            raise FutuError(f"option chain failed: {data}")
        return data

    def hsi_option_chain_with_greeks(
        self, start: str, end: str, batch: int = 50
    ) -> pd.DataFrame:
        """Option chain enriched with live greeks (delta, gamma, iv) and quotes
        (bid, ask) by merging get_option_chain() with get_market_snapshot().

        futu's get_option_chain() returns only static chain metadata; greeks and
        bid/ask come from get_market_snapshot(). Snapshot is fetched in batches
        of `batch` codes (futu's API limit).
        """
        from futu import IndexOptionType
        self.connect()
        assert self._quote_ctx is not None
        ret, chain = self._quote_ctx.get_option_chain(
            "HK.800000",
            start=start,
            end=end,
            index_option_type=IndexOptionType.NORMAL,
        )
        if ret != RET_OK:
            raise FutuError(f"option chain failed: {chain}")
        if chain.empty:
            return chain
        codes = chain["code"].tolist()
        snaps: list[pd.DataFrame] = []
        for i in range(0, len(codes), batch):
            ret, snap = self._quote_ctx.get_market_snapshot(codes[i : i + batch])
            if ret != RET_OK or snap is None or snap.empty:
                continue
            snaps.append(snap)
        if not snaps:
            return chain
        snap = pd.concat(snaps, ignore_index=True)
        # Pull greeks and quote fields; rename to merge-friendly names
        cols = {
            "code": "code",
            "last_price": "last_price",
            "bid_price": "bid_price",
            "ask_price": "ask_price",
            "bid_vol": "bid_vol",
            "ask_vol": "ask_vol",
            "volume": "opt_volume",
            "option_delta": "delta",
            "option_gamma": "gamma",
            "option_vega": "vega",
            "option_theta": "theta",
            "option_rho": "rho",
            "option_implied_volatility": "implied_vol",
            "option_open_interest": "open_interest",
        }
        keep = [c for c in cols if c in snap.columns]
        snap = snap[keep].rename(columns=cols)
        merged = chain.merge(snap, on="code", how="left")
        return merged

    # ── Account & positions ───────────────────────────────────────────
    def unlock(self) -> None:
        """Unlock the trade context. Required for REAL env; no-op for SIMULATE.

        From Futu docs: "When using live trading accounts, you need to unlock
        trade before calling Place Order interface, but when using paper
        trading accounts, you do not need to unlock trade."
        """
        if self.trd_env == TrdEnv.SIMULATE:
            log.info("trade_unlock_skipped", env="SIMULATE", reason="paper account")
            return
        self.connect()
        assert self._trade_ctx is not None
        if not self.trade_password:
            raise FutuError("FUTU_TRADE_PWD is empty in .env (required for REAL env)")
        ret, data = self._trade_ctx.unlock_trade(
            self.trade_password, is_unlock=True
        )
        if ret != RET_OK:
            raise FutuError(f"unlock failed: {data}")
        log.info("trade_unlocked", env=str(self.trd_env))

    def _ensure_acc_id(self) -> int:
        if self._acc_id is not None:
            return self._acc_id
        self.connect()
        assert self._trade_ctx is not None
        ret, data = self._trade_ctx.get_acc_list()
        if ret != RET_OK or data.empty:
            raise FutuError(f"acc list failed: {data}")
        env_rows = data[data["trd_env"] == self.trd_env]
        if env_rows.empty:
            raise FutuError(f"no account for env={self.trd_env}")
        # For HK paper trading, prefer the OPTION sim account (supports HSI index
        # options); fall back to STOCK/MARGIN if no OPTION sim account exists.
        if (
            self.trd_env == TrdEnv.SIMULATE
            and "sim_acc_type" in env_rows.columns
        ):
            opt_rows = env_rows[env_rows["sim_acc_type"] == "OPTION"]
            if not opt_rows.empty:
                row = opt_rows.iloc[0]
                self._acc_id = int(row["acc_id"])
                log.info(
                    "acc_selected",
                    acc_id=self._acc_id,
                    env=str(self.trd_env),
                    sim_acc_type="OPTION",
                )
                return self._acc_id
        row = env_rows.iloc[0]
        self._acc_id = int(row["acc_id"])
        log.info("acc_selected", acc_id=self._acc_id, env=str(self.trd_env))
        return self._acc_id

    def account_info(self) -> dict[str, Any]:
        """Returns {acc_id, cash, total_assets, currency, ...}."""
        self.connect()
        assert self._trade_ctx is not None
        acc_id = self._ensure_acc_id()
        ret, data = self._trade_ctx.accinfo_query(trd_env=self.trd_env, acc_id=acc_id)
        if ret != RET_OK or data.empty:
            raise FutuError(f"accinfo_query failed: {data}")
        row = data.iloc[0].to_dict()
        return row

    def positions(self) -> pd.DataFrame:
        self.connect()
        assert self._trade_ctx is not None
        acc_id = self._ensure_acc_id()
        ret, data = self._trade_ctx.position_list_query(
            trd_env=self.trd_env, acc_id=acc_id
        )
        if ret != RET_OK:
            raise FutuError(f"position list failed: {data}")
        return data if not data.empty else pd.DataFrame()

    # ── Order placement ───────────────────────────────────────────────
    def place_market_order(
        self, code: str, side: str, qty: int
    ) -> dict[str, Any]:
        """Place a market order. side = 'BUY' | 'SELL'."""
        self.unlock()
        assert self._trade_ctx is not None
        acc_id = self._ensure_acc_id()
        trd_side = TrdSide.BUY if side.upper() == "BUY" else TrdSide.SELL
        ret, data = self._trade_ctx.place_order(
            price=0.0,
            qty=qty,
            code=code,
            trd_side=trd_side,
            order_type=OrderType.MARKET,
            trd_env=self.trd_env,
            acc_id=acc_id,
        )
        if ret != RET_OK:
            raise FutuError(f"place_order failed: {data}")
        order_id = str(data["order_id"].iloc[0]) if "order_id" in data.columns else str(data)
        log.info("order_placed", code=code, side=side, qty=qty, order_id=order_id)
        return {"order_id": order_id, "code": code, "side": side, "qty": qty}

    def place_limit_order(
        self, code: str, side: str, qty: int, price: float
    ) -> dict[str, Any]:
        """Place a limit order. side = 'BUY' | 'SELL'."""
        self.unlock()
        assert self._trade_ctx is not None
        acc_id = self._ensure_acc_id()
        trd_side = TrdSide.BUY if side.upper() == "BUY" else TrdSide.SELL
        ret, data = self._trade_ctx.place_order(
            price=float(price),
            qty=qty,
            code=code,
            trd_side=trd_side,
            order_type=OrderType.NORMAL,
            trd_env=self.trd_env,
            acc_id=acc_id,
        )
        if ret != RET_OK:
            raise FutuError(f"place_order failed: {data}")
        order_id = str(data["order_id"].iloc[0]) if "order_id" in data.columns else str(data)
        log.info("order_placed", code=code, side=side, qty=qty, price=price, order_id=order_id)
        return {"order_id": order_id, "code": code, "side": side, "qty": qty, "price": price}

    def cancel_order(self, order_id: str, side: str = "SELL") -> dict[str, Any]:
        """Cancel an order. Defaults to SELL (close orders) — the re-price ladder
        (Phase 2) cancels a stale pending close before re-placing it more
        aggressively. Uses modify_order(op=CANCEL) scoped to one order_id (the
        blanket cancel_all_order is too broad — it would also kill open entry
        orders)."""
        from futu import ModifyOrderOp

        self.unlock()
        assert self._trade_ctx is not None
        acc_id = self._ensure_acc_id()
        ret, data = self._trade_ctx.modify_order(
            modify_order_op=ModifyOrderOp.CANCEL,
            order_id=str(order_id),
            qty=0,
            price=0.0,
            trd_env=self.trd_env,
            acc_id=acc_id,
        )
        if ret != RET_OK:
            raise FutuError(f"cancel_order failed: {data}")
        log.info("order_cancelled", order_id=str(order_id), side=side)
        return {"order_id": str(order_id), "side": side}

