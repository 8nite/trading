"""relayer_wallet_create: sealed submission (no values in output).

The HMAC vector is self-consistent (stdlib primitives); the live
server is the real verifier at run time. Tests pin the exact signed
bytes, the fail-closed paths, and that stdout never carries secrets.
"""
import base64
import hashlib
import hmac
import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location(
        "relayer_wallet_create",
        REPO / "scripts" / "relayer_wallet_create.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_build_request_exact_bytes():
    mod = _load()
    url, headers, serialized = mod.build_submit_request(
        "0x" + "ab" * 20, "1700000000", "KEY", "c2VjcmV0", "PASS")
    assert url == "https://relayer-v2.polymarket.com/submit"
    body = json.loads(serialized)
    assert body == {"type": "WALLET-CREATE",
                    "from": "0x" + "ab" * 20,
                    "to": "0x00000000000Fb5C9ADea0298D729A0CB3823Cc07",
                    "metadata": "Deploy Deposit Wallet"}
    # separators must be compact — the signature covers these exact bytes
    assert serialized == json.dumps(body, separators=(",", ":"),
                                    ensure_ascii=False)
    expect = base64.urlsafe_b64encode(hmac.new(
        base64.b64decode("c2VjcmV0"),
        ("1700000000POST/submit" + serialized).encode(),
        hashlib.sha256).digest()).decode()
    assert headers["POLY_BUILDER_SIGNATURE"] == expect
    assert headers["POLY_BUILDER_API_KEY"] == "KEY"
    assert headers["POLY_BUILDER_TIMESTAMP"] == "1700000000"
    assert set(headers) == {"Content-Type", "POLY_BUILDER_API_KEY",
                            "POLY_BUILDER_TIMESTAMP",
                            "POLY_BUILDER_PASSPHRASE",
                            "POLY_BUILDER_SIGNATURE"}


def test_b64key_alphabet_agnostic():
    mod = _load()
    # base64url secret (the live form): url-safe chars, no padding
    assert mod._b64key("-_-_abcdefghij-_\n") == \
        base64.urlsafe_b64decode("-_-_abcdefghij-_==")
    # standard form still decodes
    assert mod._b64key("c2VjcmV0LXh5eg==\n") == b"secret-xyz"
    # urlsafe chars WITH standard padding also fine
    assert mod._b64key("-_-_abcdefghij-_==") == \
        base64.urlsafe_b64decode("-_-_abcdefghij-_==")


def test_build_request_rejects_bad_signer():
    mod = _load()
    for bad in ["0x123", "not-an-address", "", "0x" + "zz" * 20]:
        try:
            mod.build_submit_request(bad, "1", "k", "c2Vj", "p")
        except ValueError:
            continue
        raise AssertionError(f"accepted bad signer {bad!r}")


def test_main_fails_closed_without_env(monkeypatch, capsys):
    mod = _load()
    monkeypatch.delenv("POLY_BUILDER_API_KEY", raising=False)
    monkeypatch.delenv("POLY_BUILDER_SECRET", raising=False)
    monkeypatch.delenv("POLY_BUILDER_PASSPHRASE", raising=False)
    assert mod.main(["prog"]) == 2
    assert "ABORT" in capsys.readouterr().out


def test_main_never_echoes_values(monkeypatch, capsys):
    mod = _load()
    monkeypatch.setenv("POLY_BUILDER_API_KEY", "k-abc-123")
    monkeypatch.setenv("POLY_BUILDER_SECRET", "c2VjcmV0LXh5eg==")
    monkeypatch.setenv("POLY_BUILDER_PASSPHRASE", "p-def-456")
    monkeypatch.setenv("HTTP_PROXY", "http://proxy:8888")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy:8888")

    def _boom(*a, **k):
        raise RuntimeError("boom-downstream")
    monkeypatch.setattr(mod, "submit", _boom)
    assert mod.main(["prog"]) == 2
    out = capsys.readouterr().out
    assert "boom-downstream" in out  # the error IS shown...
    for secret in ("k-abc-123", "c2VjcmV0LXh5eg==", "p-def-456"):
        assert secret not in out  # ...but values never are


def test_build_request_tolerates_trailing_newline():
    # Staged credential files end in newline (64 chars + "\n" live).
    # Unsigned-strip broke base64 ("Incorrect padding", 2026-10-26).
    mod = _load()
    url, headers, serialized = mod.build_submit_request(
        "0x" + "ab" * 20, "1700000000", "KEY\n",
        "c2VjcmV0LXh5eg==\n", "PASS\n")
    assert url.endswith("/submit")
    assert headers["POLY_BUILDER_API_KEY"] == "KEY"
    assert headers["POLY_BUILDER_PASSPHRASE"] == "PASS"


def test_main_fails_closed_without_proxy(monkeypatch):
    mod = _load()
    monkeypatch.setenv("POLY_BUILDER_API_KEY", "k")
    monkeypatch.setenv("POLY_BUILDER_SECRET", "c2Vj")
    monkeypatch.setenv("POLY_BUILDER_PASSPHRASE", "p")
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    assert mod.main(["prog"]) == 2
