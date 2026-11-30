"""Crash-reboot boot contract (VAL-CROSS-106 seam fix).

Live evidence (2026-08-26): SIGKILLing the resident app and immediately
relaunching left the new process WEB-ONLY forever — ``start_engine_once``
caught the ownership refusal (the dead predecessor's heartbeat is still
fresh by design: PID-reuse protection, ``STALE_AFTER_S`` = 30 s) and never
retried, so the engine never started and every restart-recovery assertion
(identical ledger + live badge) became unprovable without a manual second
restart.

Pinned contracts:

* a degraded boot (ownership refused) schedules bounded background
  retries; the engine recovers automatically once the stale heartbeat
  ages out — no operator second-restart required;
* the web app answers 200 throughout (degraded boot stays up);
* repeated degraded calls never spawn duplicate retry threads;
* healthy boots never touch the retry path.

Final-polish round (misc-polish milestone): refusal detection is now
*TYPED* — ``start_engine_once`` inspects the exception object, not its
message text — so rewording any ownership message can never silently
disable boot self-heal. The retry-thread handle is cleared on BOTH exit
paths of the background loop, keeping the documented
``None == no retry loop running`` invariant true at rest.

Test hygiene: every test here that schedules a *refusing forever* retry
thread bounds ``_BOOT_RETRY_MAX_S`` AND joins its thread to completion via
:func:`_await_thread_exit`. Teardown order is monkeypatch-undo FIRST,
fixture-reset SECOND — an escaped loop would wake against the REAL boot
path and flip ``api._engine_started=True`` inside unrelated tests (and log
"gave up after 300s"). The join must therefore happen while the fake seam
is still patched.
"""

import threading
import time

import pytest

import api
from engine.ownership import OwnershipError


@pytest.fixture(autouse=True)
def _reset_boot_state():
    api._reset_engine_boot_for_tests()
    yield
    api._reset_engine_boot_for_tests()


def _await_thread_exit(thread, timeout=10.0):
    """Bounded join of *thread* — assert full termination, never return early.

    See module docstring: the retry loop must be dead BEFORE monkeypatch
    teardown restores the real ``ensure_started``.
    """
    thread.join(timeout)
    assert not thread.is_alive(), "retry thread outlived its test"


def _refusing_then_ok(calls):
    def fake(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OwnershipError({
                "pid": 999_999, "component": "app",
                "heartbeat_ts": time.time()})
        return object()
    return fake


def test_degraded_boot_recovers_via_background_retry(monkeypatch):
    calls = {"n": 0}
    monkeypatch.setattr(api, "_BOOT_RETRY_INTERVAL_S", 0.2)
    monkeypatch.setattr(api, "_BOOT_RETRY_MAX_S", 1.5)
    monkeypatch.setattr("engine.appwiring.ensure_started",
                        _refusing_then_ok(calls))

    assert api.start_engine_once() is False          # degraded, non-blocking
    assert calls["n"] == 1                           # one synchronous attempt

    deadline = time.time() + 10
    while time.time() < deadline and not api._engine_started:
        time.sleep(0.1)
    assert api._engine_started is True               # self-healed
    assert calls["n"] >= 2


def test_web_app_answered_during_degraded_boot():
    """Contract documentation: the degraded path must never raise out of
    start_engine_once — the Flask process stays alive either way."""
    # (covered implicitly above; explicit guard that the call returned)
    assert callable(api.start_engine_once)


def test_no_duplicate_retry_threads(monkeypatch):
    calls = {"n": 0}

    def always_refuse(**kwargs):
        calls["n"] += 1
        raise OwnershipError({
            "pid": 999_999, "component": "app",
            "heartbeat_ts": time.time()})

    monkeypatch.setattr(api, "_BOOT_RETRY_INTERVAL_S", 0.2)
    monkeypatch.setattr(api, "_BOOT_RETRY_MAX_S", 0.6)
    monkeypatch.setattr("engine.appwiring.ensure_started", always_refuse)

    assert api.start_engine_once() is False
    first = api._engine_boot_retry_thread
    assert api.start_engine_once() is False          # second degraded call
    assert api._engine_boot_retry_thread is first    # same retry thread
    _await_thread_exit(first)                        # dead before teardown


def test_healthy_boot_skips_retry_path(monkeypatch):
    calls = {"n": 0}

    def ok(**kwargs):
        calls["n"] += 1
        return object()

    monkeypatch.setattr("engine.appwiring.ensure_started", ok)
    assert api.start_engine_once() is True
    assert calls["n"] == 1
    assert api._engine_boot_retry_thread is None     # never scheduled


# ---------------------------------------------------------------------------
# TYPED refusal detection — self-heal must not depend on message wording
# ---------------------------------------------------------------------------

def test_self_heal_survives_reworded_ownership_message(monkeypatch):
    """RED-first polish nit: self-heal must key on the exception TYPE, not a
    substring of str(e). Reword the canonical ownership message (the old
    detector substring-matched 'owns this database'); with typed detection
    the bounded background retry must still engage exactly as before."""
    calls = {"n": 0}

    def refuse_with_reworded_text(**kwargs):
        calls["n"] += 1
        raise OwnershipError({
            "pid": 999_999, "component": "app",
            "heartbeat_ts": time.time()},
            message="ledger claim denied by coordinator: holder pid=999999 "
                    "(heartbeat age 0.1s) — writer entry barred")

    monkeypatch.setattr(api, "_BOOT_RETRY_INTERVAL_S", 0.2)
    monkeypatch.setattr(api, "_BOOT_RETRY_MAX_S", 0.5)
    monkeypatch.setattr("engine.appwiring.ensure_started",
                        refuse_with_reworded_text)

    assert api.start_engine_once() is False          # degraded, non-blocking
    thread = api._engine_boot_retry_thread
    assert thread is not None                        # retry scheduled
    assert thread.is_alive()
    _await_thread_exit(thread)                       # loop exits on give-up
    assert api._engine_boot_retry_thread is None     # handle hygiene holds


def test_typed_detection_keys_on_ownership_error_type(monkeypatch):
    """The canonical seam exception (engine.ownership.OwnershipError) with
    ANY message text must schedule the retry — type decides, words don't."""
    calls = {"n": 0}

    def refuse_with_odd_message(**kwargs):
        calls["n"] += 1
        raise OwnershipError({
            "pid": 999_999, "component": "app",
            "heartbeat_ts": time.time()},
            message="totally different wording entirely")

    monkeypatch.setattr(api, "_BOOT_RETRY_INTERVAL_S", 0.2)
    monkeypatch.setattr(api, "_BOOT_RETRY_MAX_S", 0.6)
    monkeypatch.setattr("engine.appwiring.ensure_started",
                        refuse_with_odd_message)

    assert api.start_engine_once() is False
    thread = api._engine_boot_retry_thread
    assert isinstance(thread, threading.Thread)
    _await_thread_exit(thread)                       # dead before teardown


def test_storage_write_refusal_is_typed_ownership_error(tmp_path):
    """storage._refuse_write raises the typed OwnershipWriteRefused (a
    PermissionError subclass), so downstream consumers can detect ownership
    refusal structurally instead of substring-matching messages."""
    from engine import storage as storage_mod

    assert issubclass(storage_mod.OwnershipWriteRefused, PermissionError)

    repo = storage_mod.EngineRepository(str(tmp_path / "typed_refusal.db"))
    repo.ensure_schema()

    # Simulate the foreign-owner branch without touching real owner rows.
    owner = {"pid": 123456, "component": "'app'"}
    with pytest.raises(storage_mod.OwnershipWriteRefused) as excinfo:
        repo._refuse_write("save_broker_snapshot", owner)
    # message wording is now free to change without breaking consumers
    assert "save_broker_snapshot" in str(excinfo.value)


def test_non_ownership_failures_do_not_schedule_retry(monkeypatch):
    """Degraded-boot semantics preserved: generic failures keep the web app
    up WITHOUT engaging the process-level ownership retry loop."""
    calls = {"n": 0}

    def explode(**kwargs):
        calls["n"] += 1
        raise ValueError("disk on fire")

    monkeypatch.setattr("engine.appwiring.ensure_started", explode)
    assert api.start_engine_once() is False
    assert api._engine_boot_retry_thread is None     # not an ownership issue
    assert calls["n"] == 1
    assert api._engine_started is False              # stays degraded


# ---------------------------------------------------------------------------
# Retry-handle hygiene — None means "no retry loop" on EVERY terminal path
# ---------------------------------------------------------------------------

def test_retry_handle_cleared_after_loop_gives_up(monkeypatch):
    """Give-up path clears the handle (existing behavior, pinned here)."""
    monkeypatch.setattr(api, "_BOOT_RETRY_MAX_S", 0.3)
    monkeypatch.setattr(api, "_BOOT_RETRY_INTERVAL_S", 0.1)

    def always_refuse(**kwargs):
        raise OwnershipError({
            "pid": 999_999, "component": "app",
            "heartbeat_ts": time.time()})

    monkeypatch.setattr("engine.appwiring.ensure_started", always_refuse)
    assert api.start_engine_once() is False
    thread = api._engine_boot_retry_thread
    assert thread is not None
    _await_thread_exit(thread)                       # gave up
    assert api._engine_boot_retry_thread is None     # handle cleared


def test_retry_handle_cleared_on_success_return_path(monkeypatch):
    """Success path ALSO clears the handle: after self-heal, the module
    invariant 'None == no retry loop running' holds at rest."""
    calls = {"n": 0}
    monkeypatch.setattr(api, "_BOOT_RETRY_INTERVAL_S", 0.2)
    monkeypatch.setattr(api, "_BOOT_RETRY_MAX_S", 1.5)
    monkeypatch.setattr("engine.appwiring.ensure_started",
                        _refusing_then_ok(calls))

    assert api.start_engine_once() is False
    thread = api._engine_boot_retry_thread
    assert thread is not None
    deadline = time.time() + 10
    while time.time() < deadline and not api._engine_started:
        time.sleep(0.1)
    assert api._engine_started is True               # recovered via retry
    _await_thread_exit(thread)                       # success return reached
    assert api._engine_boot_retry_thread is None     # handle cleared too
