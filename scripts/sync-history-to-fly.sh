#!/usr/bin/env bash
# Ship a consistent copy of state/history.db to the fly.io volume.
#
# The box is the only writer of that database: cron writes it every five
# minutes, and the four *_override columns, canonical_locked, the merged_into
# tombstones and dismissed_lines exist nowhere else. fly.io serves a **mirror**
# of it, refreshed by this script — which is why WEB_ADMIN_ENABLED=0 there: a
# correction written on fly.io would be destroyed by the next run of this
# script, silently.
#
# Run it from cron on the box, hourly (see docs/web.md for the full line, which
# has to set PATH and HOME — cron has neither, and flyctl needs both).
#
# Five things here are decisions, not incidentals:
#
# * **Every executable is resolved, never assumed.** cron runs with
#   PATH=/usr/bin:/bin and no HOME, so a bare `flyctl` is "command not found",
#   `set -e` aborts before the swap, and the mirror silently freezes at whatever
#   the last successful run left there — for ever, since nothing here reports to
#   scraper/alarm.py. That is the most likely way this whole arrangement fails,
#   so both interpreters are located explicitly and a missing one is a named
#   error rather than a shell diagnostic.
# * **The copy comes from `scraper.history --backup`, not from `cp`.** The
#   database is in WAL mode, so the committed state is spread across
#   history.db and its -wal sidecar; copying the first captures a torn database
#   and does it silently. `--backup` uses SQLite's online-backup API, verifies
#   the result with `PRAGMA integrity_check`, and is safe to run while cron is
#   writing. This is a *fresh* copy into a temp directory, not the nightly
#   backup: an hourly mirror built from a copy made at 04:17 would be up to a
#   day stale, which is the one thing a mirror may not be.
# * **It uploads to a temp name and swaps on the machine.** SFTP writes into
#   the destination path directly, so uploading straight onto history.db would
#   have the site reading a half-transferred file for the length of the
#   transfer.
# * **The transferred size is checked before the swap.** `--backup` verifies the
#   local copy, but that guarantee stops at the network: a short transfer that
#   still exits 0 would install a truncated database and the site would serve
#   its 503 page for the next hour with nothing to say why. Byte length is the
#   proportionate check — SSH already authenticates every packet, so truncation
#   is the failure that gets through, not silent corruption.
# * **The swap removes the -wal and -shm sidecars.** The site's read-only
#   connections create a -shm wal-index; leaving a stale one beside a *new*
#   main file is how SQLite is made to read a database that no longer exists.
#   The site opens a fresh connection per request, so there is no handle to
#   invalidate — a request landing inside the swap window gets the app's own
#   503 page, and the next one is fine.
#
# A failure anywhere leaves the old mirror in place: a stale mirror is a site
# showing yesterday's prices, a truncated one is a site showing nothing.

set -euo pipefail

APP="${FLY_APP:-prix-tcg}"
REMOTE="${FLY_DB_PATH:-/data/history.db}"
PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-$PROJECT/.venv/bin/python}"

# flyctl installs itself under ~/.fly and puts itself on an interactive PATH.
# cron has neither, so look in both places and say which one was missing.
if [ -n "${FLYCTL:-}" ]; then
  :
elif command -v flyctl >/dev/null 2>&1; then
  FLYCTL="$(command -v flyctl)"
elif [ -x "${HOME:-/root}/.fly/bin/flyctl" ]; then
  FLYCTL="${HOME:-/root}/.fly/bin/flyctl"
else
  echo "sync-history-to-fly: flyctl introuvable (PATH=$PATH, HOME=${HOME:-})" >&2
  echo "  installez-le, ou exportez FLYCTL=/chemin/vers/flyctl" >&2
  exit 1
fi

if [ ! -x "$PYTHON" ]; then
  echo "sync-history-to-fly: interpréteur introuvable: $PYTHON" >&2
  exit 1
fi

cd "$PROJECT"

staging="$(mktemp -d)"
trap 'rm -rf "$staging"' EXIT

# --keep-days 1 because this directory is deleted on the way out; the retention
# copies are the nightly backup's job, in <project>/backups.
"$PYTHON" -m scraper.history --backup --backup-dir "$staging" --keep-days 1 >/dev/null

copy="$(find "$staging" -maxdepth 1 -name 'history-*.db' -print -quit)"
if [ -z "$copy" ]; then
  echo "sync-history-to-fly: aucune copie produite par --backup" >&2
  exit 1
fi
taille_locale="$(stat -c%s "$copy")"

echo "$(date -Is) envoi de $taille_locale octets vers $APP:$REMOTE"
"$FLYCTL" ssh sftp put "$copy" "$REMOTE.new" --app "$APP"

# tr, because the remote command's output carries flyctl's own framing.
taille_distante="$(
  "$FLYCTL" ssh console --app "$APP" -C "/bin/sh -c 'wc -c < $REMOTE.new'" \
    | tr -dc '0-9'
)"
if [ "$taille_distante" != "$taille_locale" ]; then
  echo "sync-history-to-fly: transfert incomplet ($taille_distante ≠ $taille_locale)" >&2
  "$FLYCTL" ssh console --app "$APP" -C "/bin/sh -c 'rm -f $REMOTE.new'" || true
  exit 1
fi

# One command, so the site is never left with a new main file beside stale
# sidecars. `mv` inside the volume is a rename, hence atomic.
"$FLYCTL" ssh console --app "$APP" -C \
  "/bin/sh -c 'rm -f $REMOTE-wal $REMOTE-shm && mv $REMOTE.new $REMOTE'"

echo "$(date -Is) miroir à jour"
