---
title: droid keyring auth fails in xterm but works over SSH — fix
date_modified: 2026-08-21
tags: [droid, keyring, dbus, xterm, ssh, auth, environment]
status: active
related: [server-environment, shell-profile]
---

# droid keyring auth fails in xterm but works over SSH

## Symptom
`droid` works (login session saved) when SSHing into this server, but in the
local xterm (Chrome Remote Desktop session) it reports:
`WARN: Auth credentials secure key unavailable | source:keyring-v2, reason:keyring_unavailable`
then `No authentication credentials available (storage empty, no API key)`
→ droid keeps asking for login in xterm.

## Root cause
droid stores the AES key that decrypts `~/.factory/auth.v2.keyring` in the
libsecret/gnome-keyring Secret Service under item `Factory CLI/auth-encryption-key`
(attrs: service=Factory CLI, account=auth-encryption-key), in the **Default keyring**
collection (unlocked) on the **systemd user bus** `unix:path=/run/user/1000/bus`.

The xterm inherits a **stale** `DBUS_SESSION_BUS_ADDRESS` from the old CRD X session:
`unix:path=/tmp/dbus-LsAzF3Ff56` — that socket no longer exists, so droid cannot
reach the Secret Service → keyring_unavailable. SSH logins get the live systemd
user bus (`/run/user/<uid>/bus`), so the key is found and auth decrypts.

## Fix
Added to `~/.bashrc` (near the headroom env block): if the inherited
`DBUS_SESSION_BUS_ADDRESS` resolves to a socket that doesn't exist, repoint it to
`unix:path=/run/user/$(id -u)/bus`. Only `DBUS_SESSION_BUS_ADDRESS` needs to change;
`XDG_RUNTIME_DIR` can stay on the CRD runtime dir. New xterm windows source
`.bashrc`, so they get the SSH-profile bus automatically.

## Verify
- `droid exec "reply with exactly: ok"` → returns `ok` in xterm.
- `ssh-add -l` may also show a dead SSH_AUTH_SOCK in xterm (same stale-env pattern,
  separate concern; the keyring fix does not depend on it).

## Caveats
- Applies to new interactive shells (source `~/.bashrc` to pick it up in an
  already-open xterm).
- The `login` keyring collection is locked; droid's key lives in the unlocked
  `Default_5fkeyring` collection, so no unlock password is needed.
