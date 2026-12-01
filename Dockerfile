FROM python:3.11-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    libmagic1 \
    && rm -rf /var/lib/apt/lists/*
# D79-53: install the LOCK (exact versions, every file hash-checked). One Python
# on one kind of computer always gets the same versions from it; this image takes
# the set for Linux and Python 3.11, 29 of whose 64 pins are not the ones the
# Python 3.9 set on Dove's Mac holds (LOCK-SEC: the server gates ran the 3.11 set
# on a Mac on 2026-11-29; no gate has run it on Linux yet). requirements.txt
# stays the human list the lock is compiled from.
COPY requirements.txt requirements.lock ./
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
COPY . .
ENV PORT=8080
ENV PYTHONUNBUFFERED=1
# D84-IMAGE: two malloc arenas a process (glibc's default is eight a CPU), as the
# face finder's video child already runs (backend/faces.py _CHILD_ENV). Measured
# in this image on 2026-11-28 (Linux, two gthread workers of 8 threads at 2 GiB,
# the face finder's bounded worst case for 180 s): without it 3 workers were
# killed for memory and 38 of 322 uploads were cut off; with it none and none,
# each worker's peak 1,028 MiB instead of 1,183 MiB.
ENV MALLOC_ARENA_MAX=2
EXPOSE 8080
# gthread workers (2 workers x 8 threads = 16 concurrent) so a long, I/O-bound
# Claude or SendGrid call doesn't block every other request the way 2 sync
# workers did. Timeout is aligned with the Claude client's 90s request timeout.
# REL-LOCK: -c gunicorn.conf.py runs app.py's boot refusals in gunicorn's master
# before it opens the port, so a revision that refuses (a blank JOB_SECRET, a
# short FLASK_SECRET_KEY) never passes Cloud Run's startup check and never takes
# the traffic; the old revision keeps serving.
CMD exec gunicorn -c gunicorn.conf.py app:app --bind 0.0.0.0:$PORT --worker-class gthread --workers 2 --threads 8 --timeout 120
