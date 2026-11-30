"""TDD tests for engine/features.py + engine/model.py (architecture §2.2).

Feature contracts captured here (VAL-ENG-006/007 + architecture §2.2):

* all seven named feature vectors per active window — ``tick_velocity``,
  ``contract_set_windows``, ``book_depth_imbalance``, ``tape_flow``,
  ``volatility_short``, ``spot_distance``, ``inventory_imbalance`` —
  computed from EngineState snapshots;
* finite-numeric guarantees (no NaN/Inf; booleans rejected), with the single
  documented exception: null-strike windows may carry ``spot_distance: None``
  plus an INFO tape event (architecture §6 degradation);
* ``book_depth_imbalance`` bounded to [−1, 1];
* ``tick_velocity`` sign/magnitude consistent with the realized spot move
  ($/min regression over the last 60 s);
* ``spot_distance`` = (spot − benchmark)/benchmark: strike when one exists,
  else the window-open print (TWAP-vs-open, same reference settlement pays
  on); None only when neither reference nor spot is usable.

Model contracts captured here (VAL-ENG-008/009 + architecture §2.2):

* Fair P(Up) strictly inside (0, 1) for any feature inputs, never NaN;
* monotone in ``tick_velocity`` (strictly increasing) and in
  ``spot_distance`` with every other feature held fixed;
* time decay pulls P toward the 50% prior as the window progresses;
* volatility shrinks conviction toward the prior without flipping the sign
  of the directional lean;
* outputs carry ``confidence`` and per-feature ``contributions`` that sum
  (with the intercept) to the logit actually used;
* history never freezes across ticks (P moves between observations).
"""

from __future__ import annotations

import math

import pytest


# ---------------------------------------------------------------------------
# fixtures / helpers
# ---------------------------------------------------------------------------

def _fresh_state():
    import importlib

    import engine.state as state_mod

    importlib.reload(state_mod)
    return state_mod.get_state()


def _window(wid="btc-updown-5m-100", asset="BTC", tf="5m",
            start=1_000_000, end=1_000_300, strike=None,
            status="ACTIVE", up="up-token", down="down-token"):
    return {
        "id": wid, "asset": asset, "timeframe": tf,
        "window_start": start, "window_end": end,
        "strike": strike, "status": status,
        "up_token": up, "down_token": down,
        "best_bid_cents": 48, "best_ask_cents": 52,
    }


def _book(token="up-token", bid=0.48, ask=0.52,
          bid_sizes=(100.0,), ask_sizes=(80.0,), ts=1_000_010.0):
    return {
        "token_id": token,
        "best_bid": bid, "best_ask": ask,
        "mid": (bid + ask) / 2 if bid is not None and ask is not None else None,
        "bid_depth": sum(bid_sizes), "ask_depth": sum(ask_sizes),
        "imbalance": ((sum(bid_sizes) - sum(ask_sizes))
                      / (sum(bid_sizes) + sum(ask_sizes))
                      if (sum(bid_sizes) + sum(ask_sizes)) > 0 else 0.0),
        "bids": [{"price": bid - i * 0.01, "size": s}
                 for i, s in enumerate(bid_sizes)],
        "asks": [{"price": ask + i * 0.01, "size": s}
                 for i, s in enumerate(ask_sizes)],
        "ts": ts,
    }


class _FakeSpotFeed:
    """Minimal SpotFeed stand-in exposing history_snapshot()."""

    def __init__(self, history):
        self._history = history

    def history_snapshot(self, asset):
        return list(self._history.get(asset, []))


NOW = 1_000_010.0


def _state_with_window(strike=None, status="ACTIVE"):
    state = _fresh_state()
    state.upsert_window(_window(strike=strike, status=status))
    state.update_book("up-token", _book())
    state.update_book("down-token", _book(token="down-token",
                                          bid=0.48, ask=0.52))
    state.update_spot("BTC", {"price": 65000.0, "ts": NOW})
    return state


# ---------------------------------------------------------------------------
# features: presence / finiteness / bounds (VAL-ENG-006)
# ---------------------------------------------------------------------------

FEATURE_NAMES = (
    "tick_velocity", "contract_set_windows", "book_depth_imbalance",
    "tape_flow", "volatility_short", "spot_distance", "inventory_imbalance",
)


class TestFeaturePresence:
    def test_all_seven_features_present_and_finite(self):
        from engine.features import FeatureEngine, compute_features_for_window

        state = _state_with_window(strike=64_000.0)   # struck → distance finite
        feed = _FakeSpotFeed({
            "BTC": [(NOW - 60 * (5 - i), 64_900.0 + 10 * i)
                    for i in range(6)],
        })
        eng = FeatureEngine(state, spot_feed=feed)
        vec = compute_features_for_window(
            eng.state.windows_snapshot()["btc-updown-5m-100"],
            state, feed, now=NOW)

        assert set(vec.keys()) >= set(FEATURE_NAMES)
        for name in FEATURE_NAMES:
            value = vec[name]
            if name == "contract_set_windows":
                # composite: numeric remaining seconds + concurrency census
                assert isinstance(value, dict), name
                assert isinstance(value["remaining_s"], float)
                assert math.isfinite(value["remaining_s"])
                assert value["concurrent_total"] >= 1
                continue
            assert value is not None, name
            assert not isinstance(value, bool), name
            assert isinstance(value, (int, float)), name
            assert math.isfinite(float(value)), name

    def test_book_depth_imbalance_bounded(self):
        from engine.features import compute_features_for_window

        state = _state_with_window()
        # extreme one-sided book → imbalance ±1 exactly, never beyond
        state.update_book("up-token", _book(bid_sizes=(500.0, 300.0),
                                            ask_sizes=(0.5,)))
        vec = compute_features_for_window(
            state.windows_snapshot()["btc-updown-5m-100"],
            state, _FakeSpotFeed({}), now=NOW)
        assert -1.0 <= vec["book_depth_imbalance"] <= 1.0

    def test_empty_book_gives_zero_not_nan(self):
        from engine.features import compute_features_for_window

        state = _state_with_window()
        empty = _book(bid=None, ask=None, bid_sizes=(), ask_sizes=())
        state.update_book("up-token", empty)
        vec = compute_features_for_window(
            state.windows_snapshot()["btc-updown-5m-100"],
            state, _FakeSpotFeed({}), now=NOW)
        assert vec["book_depth_imbalance"] == 0.0

    def test_null_strike_uses_open_print_as_benchmark(self):
        from engine.features import compute_features_for_window

        state = _state_with_window(strike=None)   # live norm: TWAP-vs-open
        feed = _FakeSpotFeed({"BTC": [(999_990.0, 64_000.0),   # pre-open
                                      (1_000_005.0, 64_500.0),  # open print
                                      (NOW - 5, 65_000.0)]})    # latest
        vec = compute_features_for_window(
            state.windows_snapshot()["btc-updown-5m-100"],
            state, feed, now=NOW)
        # spot 65_000 vs open 64_500 — the same benchmark settlement pays on
        assert vec["spot_distance"] == pytest.approx(
            (65_000.0 - 64_500.0) / 64_500.0, rel=1e-9)

    def test_null_strike_without_ticks_stays_none_with_info_event(self):
        from engine.features import compute_features_for_window

        state = _state_with_window(strike=None)   # live norm: TWAP-vs-open
        vec = compute_features_for_window(
            state.windows_snapshot()["btc-updown-5m-100"],
            state, _FakeSpotFeed({}), now=NOW)
        assert vec["spot_distance"] is None
        infos = [e for e in state.tape.snapshot(kinds=["INFO"])
                 if "spot_distance" in (e.get("text") or "")]
        assert infos, "null-strike degradation must log an INFO tape event"

    def test_struck_window_spot_distance_formula(self):
        from engine.features import compute_features_for_window

        state = _state_with_window(strike=64_000.0)
        vec = compute_features_for_window(
            state.windows_snapshot()["btc-updown-5m-100"],
            state, _FakeSpotFeed({"BTC": [(NOW - 5, 65_000.0)]}), now=NOW)
        expected = (65_000.0 - 64_000.0) / 64_000.0
        assert vec["spot_distance"] == pytest.approx(expected, rel=1e-9)

    def test_non_active_windows_skipped(self):
        from engine.features import FeatureEngine

        state = _fresh_state()
        state.upsert_window(_window(status="SETTLED"))
        state.update_book("up-token", _book())
        eng = FeatureEngine(state, spot_feed=_FakeSpotFeed({}))
        out = eng.compute_once(now=NOW)
        assert out == {}   # settled windows produce no feature vectors

    def test_contract_set_windows_counts_concurrent(self):
        from engine.features import compute_features_for_window

        state = _state_with_window()
        state.upsert_window(_window(wid="eth-updown-15m-200", asset="ETH",
                                    tf="15m", start=1_000_000,
                                    end=1_000_900, up="e-up",
                                    down="e-down", status="ACTIVE"))
        vec = compute_features_for_window(
            state.windows_snapshot()["btc-updown-5m-100"],
            state, _FakeSpotFeed({}), now=NOW)
        csw = vec["contract_set_windows"]
        assert csw["remaining_s"] == pytest.approx(290.0)
        assert csw["concurrent_total"] == 2
        assert {"asset": "BTC", "timeframe": "5m"} in csw["concurrent_by_asset_tf"]
        assert {"asset": "ETH", "timeframe": "15m"} in csw["concurrent_by_asset_tf"]

    def test_inventory_imbalance_from_positions(self):
        from engine.features import compute_features_for_window

        state = _state_with_window()
        state.broker_update(positions={
            "btc-updown-5m-100|UP": {"shares": 30, "avg_price_cents": 50.0},
            "btc-updown-5m-100|DOWN": {"shares": 10, "avg_price_cents": 50.0},
        })
        vec = compute_features_for_window(
            state.windows_snapshot()["btc-updown-5m-100"],
            state, _FakeSpotFeed({}), now=NOW)
        assert vec["inventory_imbalance"] == pytest.approx((30 - 10) / 40.0)

    def test_inventory_imbalance_flat_when_no_position(self):
        from engine.features import compute_features_for_window

        state = _state_with_window()
        vec = compute_features_for_window(
            state.windows_snapshot()["btc-updown-5m-100"],
            state, _FakeSpotFeed({}), now=NOW)
        assert vec["inventory_imbalance"] == 0.0

    def test_tape_flow_proxy_in_unit_interval(self):
        from engine.features import compute_features_for_window

        state = _state_with_window()
        prev = _book(ts=NOW - 1.0)
        cur = _book(bid_sizes=(160.0, 120.0), ts=NOW)   # bids thickened
        vec = compute_features_for_window(
            state.windows_snapshot()["btc-updown-5m-100"], state,
            _FakeSpotFeed({}), now=NOW,
            books={"up-token": cur},
            prev_books={"up-token": prev})
        assert -1.0 <= vec["tape_flow"] <= 1.0
        assert vec["tape_flow"] > 0   # bid-side churn → positive pressure

    def test_compute_once_publishes_into_state_fair_section(self):
        from engine.features import FeatureEngine

        state = _state_with_window()
        eng = FeatureEngine(state, spot_feed=_FakeSpotFeed({}))
        eng.compute_once(now=NOW)
        fair = state.fair_snapshot()
        assert "btc-updown-5m-100" in fair
        block = fair["btc-updown-5m-100"]
        for name in FEATURE_NAMES:
            assert name in block["features"]

    def test_compute_once_shared_windows_matches_live_reads(self):
        # Per-tick shared snapshots must not change feature values.
        from engine.features import FeatureEngine

        live = _state_with_window()
        eng_live = FeatureEngine(live, spot_feed=_FakeSpotFeed({}))
        out_live = eng_live.compute_once(now=NOW)

        shared = _state_with_window()
        eng_shared = FeatureEngine(shared, spot_feed=_FakeSpotFeed({}))
        out_shared = eng_shared.compute_once(
            now=NOW, windows=shared.windows_snapshot())

        assert set(out_shared) == set(out_live) == {"btc-updown-5m-100"}
        for name, value in out_live["btc-updown-5m-100"].items():
            if name == "contract_set_windows":
                assert out_shared["btc-updown-5m-100"][name] == value
            elif value is None:
                assert out_shared["btc-updown-5m-100"][name] is None
            else:
                assert out_shared["btc-updown-5m-100"][name] == \
                    pytest.approx(value)

    def test_run_model_shared_windows_matches_live_reads(self):
        from engine.model import run_model

        live = _state_with_window()
        run_model(live, _FakeSpotFeed({}), now=NOW)
        shared = _state_with_window()
        run_model(shared, _FakeSpotFeed({}), now=NOW,
                  windows=shared.windows_snapshot())
        live_block = live.fair_snapshot()["btc-updown-5m-100"]
        shared_block = shared.fair_snapshot()["btc-updown-5m-100"]
        assert shared_block["p_up"] == pytest.approx(live_block["p_up"])
        assert (shared_block["history"][-1]["p_up"] ==
                pytest.approx(live_block["history"][-1]["p_up"]))

    def test_tick_velocity_sign_matches_realized_move(self):
        from engine.features import compute_features_for_window

        state = _state_with_window()
        # rising $20/min ramp over the last minute
        rising = [(NOW - 55 + i * 11, 64_800.0 + 4.0 * i) for i in range(6)]
        vec = compute_features_for_window(
            state.windows_snapshot()["btc-updown-5m-100"], state,
            _FakeSpotFeed({"BTC": rising}), now=NOW)
        assert vec["tick_velocity"] > 0
        # same timestamps, strictly decreasing prices → negative slope
        falling = [(t, 65_000.0 - 6.0 * i) for i, (t, _) in enumerate(rising)]
        vec2 = compute_features_for_window(
            state.windows_snapshot()["btc-updown-5m-100"], state,
            _FakeSpotFeed({"BTC": falling}), now=NOW)
        assert vec2["tick_velocity"] < 0

    def test_tick_velocity_units_dollars_per_minute(self):
        from engine.features import compute_features_for_window

        state = _state_with_window()
        hist = [(NOW - 60, 64_000.0), (NOW - 30, 64_600.0), (NOW, 65_200.0)]
        vec = compute_features_for_window(
            state.windows_snapshot()["btc-updown-5m-100"], state,
            _FakeSpotFeed({"BTC": hist}), now=NOW)
        assert vec["tick_velocity"] == pytest.approx(1200.0, rel=0.05)

    def test_volatility_short_stdev_of_1s_returns(self):
        from engine.features import compute_features_for_window

        state = _state_with_window()
        # perfectly linear ramp → zero-return dispersion beyond rounding
        flat = [(NOW - 119 + i, 65_000.0 + 0.05 * i) for i in range(120)]
        vec_lin = compute_features_for_window(
            state.windows_snapshot()["btc-updown-5m-100"], state,
            _FakeSpotFeed({"BTC": flat}), now=NOW)
        # jumpy series → clearly larger stdev of returns
        jump = list(flat[:-3])
        jump += [(flat[-3][0], flat[-3][1] + 150.0),
                 (flat[-2][0], flat[-2][1] + 150.0),
                 (flat[-1][0], flat[-1][1] + 150.0)]
        vec_jump = compute_features_for_window(
            state.windows_snapshot()["btc-updown-5m-100"], state,
            _FakeSpotFeed({"BTC": jump}), now=NOW)
        assert vec_lin["volatility_short"] >= 0.0
        assert vec_jump["volatility_short"] > vec_lin["volatility_short"]

    def test_insufficient_history_yields_finite_defaults(self):
        from engine.features import compute_features_for_window

        state = _state_with_window()
        vec = compute_features_for_window(
            state.windows_snapshot()["btc-updown-5m-100"], state,
            _FakeSpotFeed({"BTC": []}), now=NOW)
        assert vec["tick_velocity"] == 0.0
        assert vec["volatility_short"] == 0.0


# ---------------------------------------------------------------------------
# model: bounds / monotonicity / decay / confidence (VAL-ENG-008/009)
# ---------------------------------------------------------------------------

BASE_FEATURES = {
    "tick_velocity": 0.0,
    "book_depth_imbalance": 0.0,
    "tape_flow": 0.0,
    "volatility_short": 0.0,
    "spot_distance": 0.0,
    "inventory_imbalance": 0.0,
    "remaining_fraction": 1.0,
}


def _feats(**over):
    out = dict(BASE_FEATURES)
    out.update(over)
    return out


class TestModelBounds:
    @pytest.mark.parametrize("velocity,dist,vol,flow,inv,rem", [
        (0.0, 0.0, 0.0, 0.0, 0.0, 1.0),
        (5_000.0, 0.05, 0.002, 0.9, 1.0, 0.01),
        (-5_000.0, -0.05, 0.01, -0.9, -1.0, 0.99),
        (1e9, -0.99, 99.0, 1.0, -1.0, 0.5),
    ])
    def test_p_strictly_inside_open_unit_interval(self, velocity, dist, vol,
                                                  flow, inv, rem):
        from engine.model import fair_probability

        p, _ = fair_probability(_feats(tick_velocity=velocity,
                                      spot_distance=dist,
                                      volatility_short=vol,
                                      tape_flow=flow,
                                      inventory_imbalance=inv,
                                      remaining_fraction=rem))
        assert 0.0 < p < 1.0
        assert math.isfinite(p)

    def test_confidence_present_and_bounded(self):
        from engine.model import fair_probability

        _, out = fair_probability(_feats(tick_velocity=250.0))
        conf = out["confidence"]
        assert 0.0 < conf <= 1.0
        assert math.isfinite(conf)


class TestModelMonotonicity:
    def test_p_strictly_increasing_in_tick_velocity(self):
        from engine.model import fair_probability

        velocities = [-3_000.0, -750.0, -50.0, 0.0, 50.0, 750.0, 3_000.0]
        probs = [fair_probability(_feats(tick_velocity=v))[0]
                 for v in velocities]
        for lo, hi in zip(probs, probs[1:]):
            assert hi > lo, (velocities, probs)

    def test_positive_spot_distance_raises_p(self):
        from engine.model import fair_probability

        base, _ = fair_probability(_feats(spot_distance=0.0))
        above, _ = fair_probability(_feats(spot_distance=0.001))
        below, _ = fair_probability(_feats(spot_distance=-0.001))
        assert below < base < above

    def test_monotonic_in_spot_distance_across_range(self):
        from engine.model import fair_probability

        dists = [-0.02, -0.004, 0.0, 0.004, 0.02]
        probs = [fair_probability(_feats(spot_distance=d))[0] for d in dists]
        assert probs == sorted(probs)

    def test_other_features_monotone_as_documented(self):
        from engine.model import fair_probability

        assert (fair_probability(_feats(book_depth_imbalance=0.5))[0]
                > fair_probability(_feats(book_depth_imbalance=-0.5))[0])
        assert (fair_probability(_feats(tape_flow=0.5))[0]
                > fair_probability(_feats(tape_flow=-0.5))[0])

    def test_inventory_imbalance_is_neutral(self):
        # Own inventory must not confirm its own signal (live UP books hit
        # 43% — momentum feedback amplified the wrong side).
        from engine.model import fair_probability

        assert (fair_probability(_feats(inventory_imbalance=0.5))[0]
                == fair_probability(_feats(inventory_imbalance=-0.5))[0])


class TestModelDecayAndVol:
    def test_time_decay_pulls_toward_prior(self):
        from engine.model import fair_probability

        leaned, _ = fair_probability(_feats(tick_velocity=1_500.0,
                                            remaining_fraction=0.95))
        decayed, _ = fair_probability(_feats(tick_velocity=1_500.0,
                                             remaining_fraction=0.05))
        prior = 0.5
        assert abs(decayed - prior) < abs(leaned - prior)

    def test_decay_never_crosses_prior(self):
        from engine.model import fair_probability

        p, _ = fair_probability(_feats(tick_velocity=1_500.0,
                                       remaining_fraction=0.001))
        assert p > 0.5   # still leaning up at the very end, just barely

    def test_volatility_shrinks_conviction(self):
        from engine.model import fair_probability

        calm, calm_out = fair_probability(_feats(tick_velocity=1_500.0,
                                                 volatility_short=0.0002))
        wild, wild_out = fair_probability(_feats(tick_velocity=1_500.0,
                                                 volatility_short=0.02))
        assert abs(wild - 0.5) < abs(calm - 0.5)
        assert wild_out["confidence"] < calm_out["confidence"]

    def test_volatility_does_not_flip_directional_sign(self):
        from engine.model import fair_probability

        for vol in (0.0001, 0.001, 0.01, 0.1, 1.0, 10.0):
            p_up, _ = fair_probability(_feats(tick_velocity=1_500.0,
                                              volatility_short=vol))
            p_down, _ = fair_probability(_feats(tick_velocity=-1_500.0,
                                                volatility_short=vol))
            assert p_up > 0.5 > p_down, vol


class TestModelContributions:
    def test_contributions_present_for_every_feature(self):
        from engine.model import CONTRIBUTING_FEATURES, fair_probability

        _, out = fair_probability(_feats(tick_velocity=120.0))
        contribs = out["contributions"]
        for name in CONTRIBUTING_FEATURES:
            assert name in contribs
            assert isinstance(contribs[name], float)
            assert math.isfinite(contribs[name])

    def test_contributions_reconstruct_logit(self):
        from engine.model import INTERCEPT, fair_probability

        feats = _feats(tick_velocity=350.0, book_depth_imbalance=0.4,
                       tape_flow=-0.2, volatility_short=0.003,
                       spot_distance=0.002, inventory_imbalance=0.25,
                       remaining_fraction=0.6)
        p, out = fair_probability(feats)
        total = INTERCEPT + sum(out["contributions"].values())
        logit = math.log(p / (1.0 - p))
        assert total == pytest.approx(logit, abs=1e-9)

    def test_weights_documented_as_constants(self):
        import engine.model as model

        assert isinstance(model.WEIGHTS, dict)
        assert set(model.WEIGHTS) == set(model.CONTRIBUTING_FEATURES)
        for w in model.WEIGHTS.values():
            assert isinstance(w, float)
        assert isinstance(model.INTERCEPT, float)


# ---------------------------------------------------------------------------
# integration: full tick through EngineState + P movement across observations
# ---------------------------------------------------------------------------

class TestFullTick:
    def test_fair_block_shape_in_state(self):
        from engine.model import run_model

        state = _state_with_window(strike=64_500.0)
        feed = _FakeSpotFeed({
            "BTC": [(NOW - 60 * (5 - i), 64_900.0 + 10 * i)
                    for i in range(6)],
        })
        run_model(state, feed, now=NOW)
        fair = state.fair_snapshot()["btc-updown-5m-100"]
        assert set(FEATURE_NAMES) <= set(fair["features"])
        assert 0.0 < fair["p_up"] < 1.0
        assert 0.0 < fair["confidence"] <= 1.0
        assert isinstance(fair["contributions"], dict)

    def test_history_appends_and_p_moves_between_ticks(self):
        from engine.model import run_model

        state = _state_with_window(strike=64_500.0)
        # Start inside the model's linear range (not saturated) so the
        # rally below stays measurable after the certainty rework.
        state.update_spot("BTC", {"price": 64_560.0, "ts": NOW})
        feed = _FakeSpotFeed({})
        run_model(state, feed, now=NOW, window_id="btc-updown-5m-100")
        first = state.fair_snapshot()["btc-updown-5m-100"]["p_up"]
        # spot rallies between observations → P(Up) must move
        state.update_spot("BTC", {"price": 64_900.0, "ts": NOW + 5})
        run_model(state, feed, now=NOW + 5, window_id="btc-updown-5m-100")
        second = state.fair_snapshot()["btc-updown-5m-100"]["p_up"]
        assert abs(second - first) > 0.0005
        hist = state.fair_snapshot()["btc-updown-5m-100"]["history"]
        assert len(hist) == 2 and hist[-1]["ts"] > hist[0]["ts"]

    def test_model_runs_without_spot_feed_gracefully(self):
        from engine.model import run_model

        state = _state_with_window()
        run_model(state, None, now=NOW)
        fair = state.fair_snapshot()["btc-updown-5m-100"]
        assert 0.0 < fair["p_up"] < 1.0

    def test_run_model_covers_all_active_windows(self):
        from engine.model import run_model

        state = _state_with_window(strike=64_500.0)
        state.upsert_window(_window(wid="eth-updown-15m-200", asset="ETH",
                                    tf="15m", start=1_000_000,
                                    end=1_000_900, up="e-up",
                                    down="e-down"))
        state.update_book("e-up", _book(token="e-up"))
        state.update_book("e-down", _book(token="e-down"))
        state.update_spot("ETH", {"price": 3200.0, "ts": NOW})
        run_model(state, _FakeSpotFeed({}), now=NOW)
        fair = state.fair_snapshot()
        assert {"btc-updown-5m-100", "eth-updown-15m-200"} <= set(fair)


class TestSpotDistanceCertainty:
    def test_persistent_lead_strengthens_into_expiry(self):
        from engine.model import fair_probability

        early, _ = fair_probability(_feats(spot_distance=0.0015,
                                           remaining_fraction=0.9))
        late, late_out = fair_probability(_feats(spot_distance=0.0015,
                                                 remaining_fraction=0.1))
        assert late > early > 0.5
        assert late_out["confidence"] >= 0.05
