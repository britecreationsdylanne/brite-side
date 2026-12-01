"""gunicorn's settings file for the live server (REL-LOCK). The Dockerfile's CMD and the Procfile name it
(gunicorn -c gunicorn.conf.py app:app ...); every other setting stays on that command line.

It holds one hook. on_starting runs in gunicorn's master before the master opens the port, and judges the setup by
app.py's own boot rule (backend/bootcheck.py, D78-2989: DEV_AUTH_MODE on Cloud Run, a blank or short
FLASK_SECRET_KEY, a blank JOB_SECRET on Cloud Run, a PUBLIC_BASE_URL that is not a plain address). A setup app.py
would refuse prints the same "[FATAL] BriteSide refuses to start: ..." lines and the master exits 78 (EX_CONFIG)
without ever listening. Cloud Run's startup check is a connection to the port, so such a revision never passes it,
never becomes ready and never takes the traffic; the old revision keeps serving. Before this hook the master
listened first and only its workers refused, after the port had accepted connections for seconds, so a refused
revision could pass the check and take the traffic before it died (the dry rehearsal of 2026-11-21, finding 26).

The .env app.py would read is read first, found the way app.py's load_dotenv() finds it (beside app.py, else the
nearest folder above) and never overriding what is already set, so a gunicorn run on a laptop judges the settings
its workers will run with; the image carries no .env (.dockerignore). Nothing of the app is imported here:
bootcheck needs only os and urllib.parse.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))


def _dotenv_path():
    d = _HERE
    while True:
        p = os.path.join(d, '.env')
        if os.path.isfile(p):
            return p
        up = os.path.dirname(d)
        if up == d:
            return None
        d = up


def on_starting(server):
    if _HERE not in sys.path:
        sys.path.insert(0, _HERE)
    path = _dotenv_path()
    if path:
        try:
            from dotenv import load_dotenv
        except ImportError:   # app.py needs python-dotenv too, so its own import fails the boot in any case
            pass
        else:
            load_dotenv(path)
    from backend import bootcheck
    problems = bootcheck.env_problems(os.environ)
    if problems:
        for p in problems:
            print(bootcheck.FATAL + p, flush=True)
        sys.exit(bootcheck.EXIT_CONFIG_REFUSED)
