#!/usr/bin/env bash
# Rebuild the fly.io site around a fresh copy of state/history.db.
#
# The box is the only writer of that database: cron writes it every five
# minutes, and the four *_override columns, canonical_locked, the merged_into
# tombstones and dismissed_lines exist nowhere else. fly.io serves a **mirror**
# of it — which is why WEB_ADMIN_ENABLED=0 there: a correction written on fly.io
# would be destroyed by the next run of this script, silently.
#
# The mirror is baked into the image rather than pushed onto a volume, so
# "refresh the data" and "ship the code" are the same operation: this script.
# Run it from cron on the box, daily (see docs/web.md for the full line, which
# has to set PATH and HOME — cron has neither, and flyctl needs both).
#
# Five things here are decisions, not incidentals:
#
# * **The lock is taken here, not in the cron line.** The staged mirror sits at
#   a fixed path because the Dockerfile has to name it, so two runs share one
#   file and the first to finish deletes it from under the other — whose build
#   context is still uploading, and which then fails at `COPY
#   deploy/history.db`. Cron alone cannot prevent that: the docs invite a
#   hand-run, and a hand-run takes no lock. Note the cron line must therefore
#   *not* wrap this in its own `flock` on the same file — flock(2) treats two
#   descriptions of one file independently even inside a single process, so the
#   inherited lock would deny this one and every nightly run would exit here.
#
# * **Every executable is resolved, never assumed.** cron runs with
#   PATH=/usr/bin:/bin and no HOME, so a bare `flyctl` is "command not found",
#   `set -e` aborts before the deploy, and the mirror silently freezes at
#   whatever the last successful run left there — for ever, since nothing here
#   reports to scraper/alarm.py. That is the most likely way this whole
#   arrangement fails, so both interpreters are located explicitly and a missing
#   one is a named error rather than a shell diagnostic.
# * **The copy comes from `scraper.history --backup`, not from `cp`.** The
#   database is in WAL mode, so the committed state is spread across
#   history.db and its -wal sidecar; copying the first captures a torn database
#   and does it silently. `--backup` uses SQLite's online-backup API, verifies
#   the result with `PRAGMA integrity_check`, and is safe to run while cron is
#   writing. This is a *fresh* copy, not the nightly backup: at 04:00 the
#   nightly one (04:17) is from the previous day, so reusing it would put the
#   mirror a full extra day behind for no saving.
# * **The staged copy is removed on the way out**, success or failure. It exists
#   only for the length of the build context upload. Leaving it would mean a
#   later hand-run `flyctl deploy` silently shipped a stale database, where
#   instead the build fails at `COPY deploy/history.db` and says so. The
#   removal is `rm -f` on the file and a plain `rmdir`, so it can only ever
#   take away what this run put there.
# * **--remote-only, explicitly.** There is no Docker daemon on the box, so
#   fly.io's remote builder is the only way this can build; naming it means the
#   failure when that changes is a flag error rather than a confusing local
#   build attempt.
#
# A failure anywhere leaves the previous release serving: fly.io only routes to
# a new machine once its health check passes, so a broken build or an image that
# will not start is a site showing yesterday's prices, never a site showing
# nothing.

set -euo pipefail

APP="${FLY_APP:-prix-tcg}"
PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-$PROJECT/.venv/bin/python}"
STAGED="$PROJECT/deploy/history.db"
LOCK="$PROJECT/state/.flydeploy.lock"

# flyctl installs itself under ~/.fly and puts itself on an interactive PATH.
# cron has neither, so look in both places and say which one was missing.
if [ -n "${FLYCTL:-}" ]; then
  :
elif command -v flyctl >/dev/null 2>&1; then
  FLYCTL="$(command -v flyctl)"
elif [ -x "${HOME:-/root}/.fly/bin/flyctl" ]; then
  FLYCTL="${HOME:-/root}/.fly/bin/flyctl"
else
  echo "deploy-to-fly: flyctl introuvable (PATH=$PATH, HOME=${HOME:-})" >&2
  echo "  installez-le, ou exportez FLYCTL=/chemin/vers/flyctl" >&2
  exit 1
fi

if [ ! -x "$PYTHON" ]; then
  echo "deploy-to-fly: interpréteur introuvable: $PYTHON" >&2
  exit 1
fi

cd "$PROJECT"

if [ ! -d "$PROJECT/state" ]; then
  echo "deploy-to-fly: $PROJECT/state introuvable — lancez-le depuis la box" >&2
  exit 1
fi

exec 9>"$LOCK"
if ! flock -n 9; then
  echo "deploy-to-fly: un déploiement est déjà en cours ($LOCK)" >&2
  exit 1
fi

staging="$(mktemp -d)"
# Only what this run created: rm -f the file, then rmdir, which refuses a
# directory holding anything else.
trap 'rm -rf "$staging"; rm -f "$STAGED"; rmdir "$PROJECT/deploy" 2>/dev/null || true' EXIT

# --keep-days 1 because this directory is deleted on the way out; the retention
# copies are the nightly backup's job, in <project>/backups.
"$PYTHON" -m scraper.history --backup --backup-dir "$staging" --keep-days 1 >/dev/null

copy="$(find "$staging" -maxdepth 1 -name 'history-*.db' -print -quit)"
if [ -z "$copy" ]; then
  echo "deploy-to-fly: aucune copie produite par --backup" >&2
  exit 1
fi

mkdir -p "$PROJECT/deploy"
cp "$copy" "$STAGED"

echo "$(date -Is) déploiement de $(stat -c%s "$STAGED") octets de base vers $APP"
"$FLYCTL" deploy --app "$APP" --remote-only

echo "$(date -Is) miroir à jour"
