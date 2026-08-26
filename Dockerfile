# The price website (web/), and only it.
#
# The scraper fleet is NOT in this image and must not be: it stays on the box.
# Moving it here would move its IP reputation to a datacentre address, and this
# project has been IP-blocked twice already for less — philibert behind Akamai,
# and all 22 Shopify stores for days (docs/parallelism-and-throttling.md). The
# fleet keeps writing state/history.db on the box; this image *contains* a
# mirror of that file. See docs/web.md → "Deploying the site".
#
# The scraper *package* is still copied, because the site imports it —
# `scraper.history` for `effective`/`resolve_canonical`, `scraper.classify` and
# `scraper.products` for the two registries. Copying the source rather than
# pip-installing it is the same arrangement as on the box: there is no package
# to install, `config.py` sits at the repo root, and `python -m web` is run from
# it.

FROM python:3.11-slim

# Unbuffered so a crash loop's traceback reaches `fly logs` instead of dying in
# a pipe buffer; no .pyc because the filesystem is thrown away every deploy.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Requirements first, so a change to the site's code does not re-resolve the
# dependency tree. curl_cffi is in there for the fleet's sake and is dead weight
# here, but a second requirements file is a second thing to keep in step with
# the first, and the image is not on a diet.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Only what the site actually reads. Not `COPY . .`: `state/` (the real database
# and every secret-adjacent runtime file), `.env`, `logs/`, `fixtures/` and the
# test suite have no business in a public image. `.dockerignore` says the same
# thing from the other side; this list is the one that is easy to audit.
COPY config.py ./
COPY scraper/ ./scraper/
COPY web/ ./web/
COPY data/ ./data/

# The mirror itself — a ~7 MB read-only copy of state/history.db, staged here by
# `scripts/deploy-to-fly.sh` (which makes it with SQLite's online-backup API, so
# it is never the torn copy a `cp` of a WAL database produces).
#
# It is baked in rather than mounted from a volume because it is small, never
# written, and replaced wholesale: that makes the machine stateless, which is
# what lets it suspend to zero between readers (fly.toml). Refreshing the data
# is therefore a deploy, and the deploy script is the only supported way to run
# one — this COPY *fails the build* when nothing has been staged, which is the
# intended answer to a bare `flyctl deploy`. A site serving an empty database
# would only say so as a page of 503s.
#
# Nothing is ever written beside it, and that is a property of the copy rather
# than of this directory: `scraper.history.backup` puts the copy into
# journal_mode=DELETE (history.py), and web/db.py opens it `mode=ro`, so there
# is no -wal and no -shm wal-index here — unlike the live database on the box,
# where a read-only connection still maps one and the directory must therefore
# be writable. Worth knowing before hardening this image: a read-only rootfs or
# a non-root USER would not break the mirror.
COPY deploy/history.db ./mirror/history.db

EXPOSE 8321

# `python -m web` and not a bare uvicorn line: the module owns the host/port
# defaults and the single-worker decision, and a second copy of them in a
# Dockerfile is a second place they can disagree.
CMD ["python", "-m", "web", "--host", "0.0.0.0", "--port", "8321"]
