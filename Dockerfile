# The price website (web/), and only it.
#
# The scraper fleet is NOT in this image and must not be: it stays on the box.
# Moving it here would move its IP reputation to a datacentre address, and this
# project has been IP-blocked twice already for less — philibert behind Akamai,
# and all 22 Shopify stores for days (docs/parallelism-and-throttling.md). The
# fleet keeps writing state/history.db on the box; this image serves a *mirror*
# of that file from a fly.io volume. See docs/web.md → "Deploying the site".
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

# The volume the mirrored database lives on. Declared so a container run without
# one still has a writable directory there — a read-only SQLite connection still
# maps the -shm wal-index, so the *directory* has to be writable even though the
# file is only ever read (web/db.py).
RUN mkdir -p /data

EXPOSE 8321

# `python -m web` and not a bare uvicorn line: the module owns the host/port
# defaults and the single-worker decision, and a second copy of them in a
# Dockerfile is a second place they can disagree.
CMD ["python", "-m", "web", "--host", "0.0.0.0", "--port", "8321"]
