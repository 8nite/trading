#!/usr/bin/env python3
"""Rotate MongoDB admin password without exposing secrets to logs/LLM.

Reads old creds ONLY from env (injected via vault_exec.py):
  MONGO_USER    - admin username (vault_exec --k8s-secret .../USERNAME --env-var MONGO_USER)
  MONGO_OLD_PW  - current password (vault_exec --k8s-secret .../PASSWORD --env-var MONGO_OLD_PW)

Flow (crash-safe, fail-closed):
  0. pre-flights: Mongo ping with old creds, kubectl access, secret exists
  1. generate new 32-char alphanumeric in-process
  2. pre-persist new pw to 0600 recovery file BEFORE touching DB
  3. updateUser in Mongo (auth with old creds) -- validated syntax, not changeUserPassword
  4. verify new creds with fresh client
  5. patch k8s Secret via --patch-file (merge data only, preserves type/labels,
     avoids duplicating password into last-applied-configuration annotation)
  6. shred recovery + temp files on success; keep recovery file on failure (print PATH only)

Prints only status, never values. Errors print type only (pymongo messages
could echo host info; patch output is metadata only).

Usage (agent-safe, names/refs only):
  vault_exec.py --k8s-secret mongodb/mongodb-new-admin-credentials/MONGO_INITDB_ROOT_USERNAME --env-var MONGO_USER -- \
    vault_exec.py --k8s-secret mongodb/mongodb-new-admin-credentials/MONGO_INITDB_ROOT_PASSWORD --env-var MONGO_OLD_PW -- \
      python3 scripts/rotate_mongo_admin.py --namespace mongodb --secret-name mongodb-new-admin-credentials

ponytail: stdlib + pymongo + kubectl only; no new deps.
"""
import argparse
import base64
import json
import os
import secrets
import string
import subprocess
import sys
import tempfile


def fail(msg: str, code: int = 1) -> int:
    print(f"rotation_ok=False err={msg}", file=sys.stderr)
    return code


def shred(path: str) -> None:
    try:
        if path and os.path.exists(path):
            try:
                size = os.path.getsize(path)
                with open(path, "r+b") as f:
                    f.write(os.urandom(min(size, 1 << 20)))
                    f.flush()
                    os.fsync(f.fileno())
            except Exception:
                pass
            os.unlink(path)
    except OSError:
        pass


def run(cmd: list, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60, **kw)


def main() -> int:
    ap = argparse.ArgumentParser(description="Rotate MongoDB admin password (secure, no value logging).")
    ap.add_argument("--namespace", default="mongodb")
    ap.add_argument("--secret-name", default="mongodb-new-admin-credentials")
    ap.add_argument("--username-key", default="MONGO_INITDB_ROOT_USERNAME")
    ap.add_argument("--password-key", default="MONGO_INITDB_ROOT_PASSWORD")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=27017)
    ap.add_argument("--verify-only", action="store_true")
    args = ap.parse_args()

    user = os.environ.get("MONGO_USER", "")
    old_pw = os.environ.get("MONGO_OLD_PW", "")
    if not user or not old_pw:
        return fail("missing_env (need MONGO_USER + MONGO_OLD_PW via vault_exec)")

    try:
        from pymongo import MongoClient
    except ImportError:
        return fail("pymongo_missing")

    # Pre-flight 0a: Mongo reachable + old creds work (no changes yet).
    c0 = None
    try:
        c0 = MongoClient(host=args.host, port=args.port, username=user,
                         password=old_pw, authSource="admin",
                         serverSelectionTimeoutMS=5000, directConnection=True)
        c0.admin.command("ping")
    except Exception as e:
        return fail(f"preflight_mongo_unreachable type={type(e).__name__}")
    finally:
        try:
            if c0 is not None:
                c0.close()
        except Exception:
            pass

    if args.verify_only:
        print("rotation_ok=True mode=verify auth_ok=True")
        return 0

    # Pre-flight 0b: kubectl can see the secret (metadata only, no values in output).
    chk = run(["kubectl", "get", "secret", args.secret_name, "-n", args.namespace, "-o", "name"])
    if chk.returncode != 0:
        return fail("preflight_k8s_secret_missing")

    # 1. Generate new password in-process (alphanumeric: no quoting/URL issues).
    alphabet = string.ascii_letters + string.digits
    new_pw = "".join(secrets.choice(alphabet) for _ in range(32))

    # 2. Pre-persist recovery copy BEFORE touching DB (crash-safe).
    #    0600, path printed only on failure, shredded on success.
    rec_fd, rec_path = tempfile.mkstemp(prefix="mongo-newpw-recovery-")
    try:
        os.chmod(rec_path, 0o600)
        with os.fdopen(rec_fd, "w") as f:
            f.write(new_pw)
    except Exception:
        shred(rec_path)
        new_pw = ""
        return fail("recovery_stage_failed")

    # 3. Update password in Mongo (auth with OLD creds).
    #    NOTE: changeUserPassword is a mongosh helper, NOT a server command
    #    (OperationFailure code 59). Correct server op is updateUser.
    try:
        c = MongoClient(host=args.host, port=args.port, username=user,
                        password=old_pw, authSource="admin",
                        serverSelectionTimeoutMS=8000, directConnection=True)
        try:
            c.admin.command("updateUser", user, pwd=new_pw)
        finally:
            try:
                c.close()
            except Exception:
                pass
    except Exception as e:
        shred(rec_path)
        new_pw = ""
        # DB untouched (auth or command failed before any write) -> k8s still correct.
        return fail(f"db_change_failed k8s_untouched=True type={type(e).__name__}")

    # 4. Verify NEW creds with a fresh client before touching k8s.
    try:
        c2 = MongoClient(host=args.host, port=args.port, username=user,
                         password=new_pw, authSource="admin",
                         serverSelectionTimeoutMS=8000, directConnection=True)
        try:
            c2.admin.command("ping")
        finally:
            try:
                c2.close()
            except Exception:
                pass
    except Exception as e:
        # DB has NEW pw, k8s still OLD. Recovery file kept (path only, never value).
        new_pw = ""
        return fail(f"new_creds_verify_failed recovery_path={rec_path} "
                    f"type={type(e).__name__} (db=NEW k8s=OLD)")

    # 5. Patch k8s Secret data only (merge). Patch JSON lives in a 0600 file,
    #    passed via --patch-file (never argv, never stdout). Base64 computed in-process.
    patch_path = None
    try:
        patch = {"data": {
            args.username_key: base64.b64encode(user.encode()).decode(),
            args.password_key: base64.b64encode(new_pw.encode()).decode(),
        }}
        pfd, patch_path = tempfile.mkstemp(prefix="mongo-patch-")
        os.chmod(patch_path, 0o600)
        with os.fdopen(pfd, "w") as f:
            json.dump(patch, f)
        patch = {}
        pr = run(["kubectl", "patch", "secret", args.secret_name, "-n", args.namespace,
                  "--type", "merge", "--patch-file", patch_path])
        if pr.returncode != 0:
            raise RuntimeError("patch_failed")
        # patch output is metadata only, e.g. "secret/NAME patched" (no values).
        out = (pr.stdout.strip() or "patched")
        # Best-effort: drop last-applied-configuration annotation. It embeds a
        # base64 copy of the secret data (leak surface); patch does not need it.
        # Failure here is non-fatal (rotation already succeeded).
        try:
            run(["kubectl", "annotate", "secret", args.secret_name, "-n", args.namespace,
                 "kubectl.kubernetes.io/last-applied-configuration-"])
        except Exception:
            pass
        # Success: shred recovery + patch files, clear memory.
        shred(patch_path)
        shred(rec_path)
        new_pw = ""
        old_pw = ""
        print(f"rotation_ok=True k8s_updated=True detail={out}")
        return 0
    except Exception as e:
        new_pw = ""
        print(f"rotation_ok=False err=db_updated_k8s_failed recovery_path={rec_path} "
              f"type={type(e).__name__} (db=NEW k8s=OLD; "
              f"retry: vault_exec --ingest {rec_path} --to-k8s "
              f"{args.namespace}/{args.secret_name}/{args.password_key} --rotate --shred)",
              file=sys.stderr)
        return 1
    finally:
        if patch_path:
            try:
                if os.path.exists(patch_path):
                    shred(patch_path)
            except OSError:
                pass
        # NOTE: rec_path intentionally NOT shredded on failure paths above
        # (only shredded on success). Caller retries via --ingest --shred.


if __name__ == "__main__":
    sys.exit(main())
