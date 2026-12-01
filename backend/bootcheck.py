"""The boot's refusals, one rule for the two places a live server starts (D78-2989's rule; REL-LOCK moved it here).

app.py runs problems() with its own settings as it is imported, so every way of starting the app refuses a setup that
would quietly fail open or fail everyone: `python app.py`, the debug reloader's serving child and every gunicorn
worker. gunicorn.conf.py runs env_problems() in gunicorn's master, in its on_starting hook, BEFORE the master opens the
port: Cloud Run's startup check is a connection to the port, so a revision that would refuse never passes it, never
becomes ready and never takes the traffic, and the old revision keeps serving. Without that hook the master listened
first and only its workers refused, after the port had accepted connections for seconds (the dry rehearsal of
2026-11-21, finding 26).

This module imports only os and urllib.parse: gunicorn's master loads nothing of the app, so a refusal there costs a
second and no cloud client, store or thread is ever made in it.

read(env) reads the settings exactly as app.py reads them (FLASK_SECRET_KEY with its template placeholder, the one
that holds '...', counted as blank; DEV_AUTH_MODE only when 'true' in any case; JOB_SECRET; PUBLIC_BASE_URL stripped;
K_SERVICE or CLOUD_RUN_JOB, which Cloud Run itself sets on a service and on a job): app.py's own values stay the ones
its refusal judges, and the master's mirror of them is held to them case by case by the REL-LOCK proof.
"""
import os
from urllib.parse import urlsplit

EXIT_CONFIG_REFUSED = 78   # EX_CONFIG: the debug reloader restarts only on 3, and no supervising loop retries 78
FLASK_KEY_MIN = 32         # characters; secrets.token_hex(16) is the shortest value that passes
FATAL = '[FATAL] BriteSide refuses to start: '


def public_base(raw):
    """(scheme, netloc) of a plain http(s) origin, or None (SEC-3, security.md D5: PUBLIC_BASE_URL)."""
    if not raw:
        return None
    parts = urlsplit(raw.rstrip('/'))
    if (parts.scheme not in ('http', 'https') or not parts.hostname or parts.path or parts.query
            or parts.fragment or parts.username or parts.password):
        return None
    try:
        parts.port
    except ValueError:
        return None
    return parts.scheme, parts.netloc.lower()


def problems(dev_auth_mode, on_cloud_run, flask_key, job_secret, public_base_raw, public_base):
    """The reasons this server must not start, each a sentence with its fix; [] when it may."""
    out = []
    if dev_auth_mode and on_cloud_run:
        out.append('DEV_AUTH_MODE is true on Cloud Run. It only ever belongs on a local machine; '
                   'set DEV_AUTH_MODE=false on the service.')
    if not dev_auth_mode and not (flask_key or '').strip():
        out.append('FLASK_SECRET_KEY is blank. Set it to a long random value '
                   '(python3 -c "import secrets; print(secrets.token_hex(32))").')
    elif on_cloud_run and len((flask_key or '').strip()) < FLASK_KEY_MIN:
        out.append('FLASK_SECRET_KEY is shorter than %d characters, so it could be guessed. Set it to a long '
                   'random value (python3 -c "import secrets; print(secrets.token_hex(32))").' % FLASK_KEY_MIN)
    if on_cloud_run and not (job_secret or '').strip():
        out.append('JOB_SECRET is blank, so every scheduled job would be refused. Set it on the service '
                   'and give Cloud Scheduler the same value.')
    if public_base_raw and not public_base:
        out.append('PUBLIC_BASE_URL is not a plain address like https://briteside.brite.co (a scheme and a '
                   'host, no path). Fix it or leave it blank.')
    return out


def read(env=None):
    """The settings problems() judges, read from env (os.environ by default) the way app.py reads them."""
    env = os.environ if env is None else env
    key = env.get('FLASK_SECRET_KEY')
    if key and '...' in key:
        key = None   # the template's placeholder, never a real secret
    raw = (env.get('PUBLIC_BASE_URL') or '').strip()
    return {
        'dev_auth_mode': (env.get('DEV_AUTH_MODE') or '').lower() == 'true',
        'on_cloud_run': bool(env.get('K_SERVICE') or env.get('CLOUD_RUN_JOB')),
        'flask_key': key,
        'job_secret': env.get('JOB_SECRET') or '',
        'public_base_raw': raw,
        'public_base': public_base(raw),
    }


def env_problems(env=None):
    """problems() for a server about to start with env (gunicorn.conf.py's on_starting)."""
    return problems(**read(env))
