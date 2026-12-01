"""
BriteSide - Internal Monthly Newsletter Generator
Flask backend API for generating BriteCo's internal employee newsletter
"""

import mimetypes
import os
import sys
import gzip          # D78-364: the app shell travels compressed
import hashlib       # D78-364: the shell's ETag
import json
import html as html_mod
import secrets
import hmac          # STATIC-WALL: a person's own calendar link
import base64        # STATIC-WALL: the link's key in URL-safe letters
import posixpath     # STATIC-WALL: a public file's address is judged in its normal form
import math          # SIGNOUT-RACE: a sign-out moment is written to the millisecond, rounded up
import time
import traceback
import requests as http_requests
from requests.adapters import HTTPAdapter as _HTTPAdapter
import uuid
import re
from datetime import datetime

import pytz

# Chicago timezone for timestamps
CHICAGO_TZ = pytz.timezone('America/Chicago')

# Load environment variables FIRST (D78-2091): the modules imported below may
# read their settings when they load. backend/feed.py reads DEV_AUTH_MODE at
# import, and it used to load before the .env was read, so a receiver who set
# DEV_AUTH_MODE=true in .env only (START-HERE step 4) ran a dev server whose
# feed dropped every dev photo from a post.
from dotenv import load_dotenv
load_dotenv()

# REL-DEV (the zip's dry rehearsal of 2026-11-21, finding 20: on the receiver's
# setup anyone on the same Wi-Fi could sign in as an editor with no password and
# write to its store): phone testing over the Wi-Fi is the person's own choice,
# DEV_LAN=true beside DEV_AUTH_MODE=true. The Run BriteSide launcher sets it;
# START-HERE's .env leaves it blank, so a receiver's server answers its own
# computer alone. The process the person starts decides it once and hands the
# answer to every process it starts (the dev supervisor's server, the debug
# reloader's serving child), so all of them listen alike whatever a later edit
# of the .env says. A process started by an app.py from before DEV_LAN finds no
# answer in its environment. Under this folder's own launcher it keeps the
# Wi-Fi reach that server had until it is started again: Dove's launcher
# window, open across this change, keeps the phones through every reload, and
# so does a restart its loop makes (the launcher of before exported no DEV_LAN,
# and no other computer holds it, since local-only/ never ships). Under any
# other program (a receiver's server of an older zip, its files replaced while
# it runs) it answers its own computer alone.
_DEV_LAN_KEPT = False   # this process keeps the Wi-Fi reach of a server from before DEV_LAN


def _older_launcher_window():
    """REL-DEV: True when this process runs under this folder's own Run BriteSide
    launcher (its bash is the parent of the first process, and two or three
    above a supervised server and the debug reloader's child): asked only when
    DEV_LAN is not set, which the launcher of today always sets, so that bash is
    the launcher of before, still running across the change. Its whole command
    is read, never a part of it, so a shell whose command only mentions the
    launcher is not it. A machine where it cannot be read answers no (the safe
    side: this computer alone)."""
    if (os.environ.get('DEV_AUTH_MODE') or '').lower() != 'true':
        return False
    import subprocess
    mine = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'local-only', 'tools', 'Run BriteSide (local test).command')
    pid = os.getppid()
    try:
        for _up in range(4):
            out = subprocess.run(['ps', '-o', 'ppid=,command=', '-p', str(pid)], capture_output=True,
                                 text=True, timeout=5).stdout.strip()
            pid, command = out.split(None, 1)
            if command.startswith('/bin/bash /') and os.path.realpath(command[len('/bin/bash '):]) == os.path.realpath(mine):
                return True
            if int(pid) <= 1:
                return False
    except Exception:
        return False
    return False


if __name__ == '__main__':
    _handed = os.environ.get('DEV_LAN')
    _a_child = bool(os.environ.get('WERKZEUG_RUN_MAIN') or os.environ.get('BRITESIDE_SUPERVISED'))
    if _handed is None and _older_launcher_window():
        os.environ['DEV_LAN'] = 'true'
        _DEV_LAN_KEPT = True
    elif _handed is None or not _a_child:
        os.environ['DEV_LAN'] = 'true' if (_handed or '').strip().lower() == 'true' else 'false'

# ============================================================================
# ONE SERVER, AND A DEV SERVER THAT COMES BACK (runs before anything is built)
# ============================================================================
# D78-2091: the one-server guard runs HERE, before any cloud client, the local
# store or the roster seed below exists. It used to sit at the bottom of this
# file, so a refused second instance first built every client, loaded the SAME
# store file (whose damaged-file handling moves files aside) and could seed
# it, and only then said no. One server, ever: a second instance next to a
# forgotten first one splits requests between two builds and two in-memory
# stores (the 2026-08-31 ghost where fixes randomly "never landed").
# ONLY the initial process may probe: with the debug reloader (werkzeug 3.x)
# the RELOADER PARENT binds the socket and the serving child re-runs this
# module; probing there finds the parent's own socket and the child kills
# itself in a restart loop (the 2026-08-31 "not opening" outage, D19).
BOOT_PORT = int(os.environ.get('PORT') or 5002)
# D78-2083: the refusal's own exit code, one of the two exits a supervising
# loop (the supervisor below, the Run BriteSide launcher) never retries; the
# other is the configuration refusal's EXIT_CONFIG_REFUSED below (78, REL-BOOT).
EXIT_ALREADY_RUNNING = 75
if __name__ == '__main__' and not os.environ.get('WERKZEUG_RUN_MAIN'):
    import socket as _socket
    _probe = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
    try:
        _port_busy = _probe.connect_ex(('127.0.0.1', BOOT_PORT)) == 0
    finally:
        _probe.close()
    if _port_busy:
        _how = ('press Ctrl-C in the window it runs in, close that window, or ask Claude to stop it' if os.name == 'nt'
                else f'lsof -ti tcp:{BOOT_PORT} | xargs kill')
        print(f"[APP] Port {BOOT_PORT} already serves a BriteSide instance. "
              f"Refusing to start a second one: stop the old server first "
              f"({_how}). If the Run BriteSide "
              f"launcher window is open, close that window instead, because it "
              f"starts again any server that stops.", flush=True)
        raise SystemExit(EXIT_ALREADY_RUNNING)
    # D78-2083: under the debug reloader a syntax error saved mid-edit (or a
    # killed serving child) used to end the server for good, and saving the
    # fix brought nothing back. The first process now supervises: it runs
    # the server as a child and starts it again once the fix is saved.
    if os.environ.get('FLASK_DEBUG', 'false').lower() == 'true' and not os.environ.get('BRITESIDE_SUPERVISED'):
        from backend.supervisor import supervise
        raise SystemExit(supervise(os.path.abspath(__file__), sys.argv[1:], EXIT_ALREADY_RUNNING))

from urllib.parse import quote, urlsplit
from flask import send_file, Flask, request, jsonify, send_from_directory, redirect, session, url_for, Response
from flask.json.provider import DefaultJSONProvider   # MEDIA-WALL: _MediaJSON
from backend.common import (as_int, as_bool, clean_str, close_sentence, json_body, plain_preview, quote_snip,
                            STORAGE_DOWN, BAD_ID,   # D78-363: one people-language sentence per family
                            suggestion_title,   # D78-1512
                            as_bool_strict,   # D78-1855
                            own_storage_url,   # D78-1862
                            own_buckets, media_out, media_in, MEDIA_FILE_FOLDERS,   # MEDIA-WALL: stored files open signed in only
                            static_art_url,   # D78-2009
                            COVER_FOCUS_REFUSAL, clean_cover_focus,   # RC-A4: one home for a cover's position (profile, group, event)
                            emails_lower)   # EMAIL-LOWER2: an address in typed words, shown in small letters
from backend.feed import MASCOT_POSES, ALLOWED_REACTIONS   # one pose list for routes and the media whitelist; the reaction keys (D78-2689)
from backend.feed import STICKER_SETS, STICKER_KEYS   # ART-HD (D78-2762): the sticker picker's catalogue and allowlist
from backend.holidays import canonical_country   # D79-18: a Country value is stored by its name
from backend import newsletter as _newsletter   # D79-10: the one issue template, three looks
from backend import breakpage as _breakpage   # D79-03, D79-51, D79-52: the server's own break pages and the link preview
from backend import faces as _faces   # D84 FD-1 (spec 7.1): face DETECTION at the upload door, rectangles only, never recognition
from backend import ratelimit as _ratelimit   # SEC-2: the write limiter every worker shares
from flask import g as _req_g   # SEC-2: the request's daily-bytes token, given back by _write_limit_refund
from flask import after_this_request   # SIGNOUT-RACE: a sign-in replaces a sign-out moment it cannot believe
from flask.sessions import SecureCookieSessionInterface   # SIGNOUT-RACE: _SignInSessions
from itsdangerous import BadSignature, Signer   # SIGNOUT-RACE: what Flask signs its session with
from authlib.integrations.flask_client import OAuth
from werkzeug.middleware.proxy_fix import ProxyFix
# D78-119: routes that read a multipart body inside a try must re-raise
# werkzeug's own HTTP errors (RequestEntityTooLarge above all) so the
# matching error handler answers, instead of a blanket 500.
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge   # D78-2077

# SendGrid for email
try:
    import sendgrid
    from sendgrid.helpers.mail import Mail
    _SENDGRID_LIB = True
except ImportError:
    _SENDGRID_LIB = False
    print("[WARNING] SendGrid not installed. Email functionality disabled.")

# The .env file is loaded at the top of this file (D78-2091).

# "Available" means the library AND a real key - decided after .env loads,
# and a placeholder-shaped key ('...') is not a credential, so a receiver's
# verbatim template keeps the honest 503s instead of live 500s (D30-R1).
_sg_key = os.environ.get('SENDGRID_API_KEY') or ''
SENDGRID_AVAILABLE = bool(_SENDGRID_LIB and _sg_key and '...' not in _sg_key)
if _SENDGRID_LIB and not SENDGRID_AVAILABLE:
    print("[WARNING] SendGrid key not configured. Email functionality disabled.")

# Add backend to path for imports
sys.path.append(os.path.join(os.path.dirname(__file__), 'backend'))

# Import Claude client
from backend.integrations.claude_client import ClaudeClient

# Import BigQuery employee sync
from backend.integrations import user_sync

# Import config
from config.briteside_config import (
    EMPLOYEES as CONFIG_EMPLOYEES,
    MONTH_NAMES,
    BRITESIDE_SYSTEM_PROMPT,
    AI_PROMPTS,
    EMAIL_TEMPLATE_CONFIG,
    SENDGRID_CONFIG,
    GCS_CONFIG,
)

# Employees live in Firestore (see EMPLOYEE DATA LAYER section below).
# CONFIG_EMPLOYEES is only used as a first-run seed fallback.


# ============================================================================
# APP INITIALIZATION
# ============================================================================

app = Flask(__name__, static_folder=None)
# The kinds of the files the app serves are its own, never the computer's: Windows takes them from its registry, where
# another program may have called .js plain text, and a browser refuses a script of that kind (X-Content-Type-Options).
for _ext, _kind in (('.js', 'text/javascript'), ('.css', 'text/css'), ('.html', 'text/html'), ('.json', 'application/json'),
                    ('.svg', 'image/svg+xml'), ('.png', 'image/png'), ('.jpg', 'image/jpeg'), ('.jpeg', 'image/jpeg'),
                    ('.gif', 'image/gif'), ('.webp', 'image/webp'), ('.ico', 'image/x-icon'), ('.mp4', 'video/mp4'),
                    ('.woff', 'font/woff'), ('.woff2', 'font/woff2'), ('.webmanifest', 'application/manifest+json')):
    mimetypes.add_type(_kind, _ext)
# CORS is intentionally NOT enabled app-wide: the SPA is served from the same
# origin as the API, and wide-open CORS combined with cookie auth invites
# cross-origin calls. Add specific trusted origins here only if a separate
# front-end is ever introduced.


class _MediaJSON(DefaultJSONProvider):
    """MEDIA-WALL: every JSON answer carries a stored file's address as the
    app's own, which opens for a signed-in seat only (media_file), and every
    JSON body is read back to the bucket's address the records keep
    (backend/common.py media_out and media_in). One place, so every surface
    that draws a photo, a video or a face follows without a change of its own."""

    def response(self, *args, **kwargs):
        resp = super().response(*args, **kwargs)
        body = resp.get_data()
        if b'https://storage.googleapis.com/' in body:
            resp.set_data(media_out(body.decode('utf-8')).encode('utf-8'))
        return resp

    def loads(self, s, **kwargs):
        return super().loads(media_in(s), **kwargs)


app.json = _MediaJSON(app)

# SEC-3 (security.md D5): the one public address of a live server. When
# PUBLIC_BASE_URL is set (https://host, no path), every address BriteSide
# writes into a link (the Google sign-in's return address, the calendar feed,
# a link preview's picture, the event photo links) and every same-site check
# reads that host and scheme, never a request's Host or X-Forwarded-Host
# header, which a client writes (a cache in front of the service would keep
# a poisoned answer). Unset (every local run): the request's own address, as
# before. A value that is not a plain http(s) origin refuses the boot.
PUBLIC_BASE_URL_RAW = (os.environ.get('PUBLIC_BASE_URL') or '').strip()
# REL-LOCK: what a plain address is, and every boot refusal below, live in backend/bootcheck.py (os and
# urllib.parse only), so gunicorn's master judges a setup by the same rule before it opens the port.
from backend import bootcheck as _bootcheck
_public_base = _bootcheck.public_base   # (scheme, netloc) of a plain http(s) origin, or None
PUBLIC_BASE = _public_base(PUBLIC_BASE_URL_RAW)


class _PinnedPublicBase:
    """Sits inside ProxyFix (it runs after it), so the pinned host and scheme
    win over every forwarded header."""
    def __init__(self, wsgi, scheme, netloc):
        self.wsgi, self.scheme, self.netloc = wsgi, scheme, netloc

    def __call__(self, environ, start_response):
        environ['HTTP_HOST'] = self.netloc
        environ['wsgi.url_scheme'] = self.scheme
        return self.wsgi(environ, start_response)


# Fix for running behind Cloud Run's proxy
# x_for=0: remote_addr stays the real peer, so a client cannot forge
# X-Forwarded-For to pass the private-network guard on dev impersonation.
if PUBLIC_BASE:
    app.wsgi_app = _PinnedPublicBase(app.wsgi_app, *PUBLIC_BASE)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=0, x_proto=1, x_host=1)

# Session configuration for OAuth
flask_key = os.environ.get('FLASK_SECRET_KEY')
if flask_key and '...' in flask_key:
    flask_key = None   # template placeholder, never a real secret
if flask_key:
    app.secret_key = flask_key
    print("[OK] Flask secret key loaded from environment")
elif os.environ.get('DEV_AUTH_MODE', '').lower() == 'true':
    # Dev: a stable per-machine secret so the reloader does not log everyone out.
    _dev_key_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'local-only', '.dev-secret')
    try:
        # D78-2080: START-HERE made local-only/ part of an optional step; without
        # it every reload minted a new key and signed everyone out.
        os.makedirs(os.path.dirname(_dev_key_path), exist_ok=True)
        if not os.path.exists(_dev_key_path):
            with open(_dev_key_path, 'w') as _f:
                _f.write(secrets.token_hex(32))
        app.secret_key = open(_dev_key_path).read().strip()
    except Exception:
        app.secret_key = secrets.token_hex(32)
else:
    app.secret_key = secrets.token_hex(32)
    print("[WARNING] Flask secret key auto-generated - sessions will not persist across restarts. Set FLASK_SECRET_KEY env var.")

# Secure cookies in production; local dev serves plain HTTP to phones on the
# LAN, where a Secure cookie would never be stored (and the role switcher
# would silently do nothing).
app.config['SESSION_COOKIE_SECURE'] = os.environ.get('DEV_AUTH_MODE', '').lower() != 'true'
# D78-114: the body ceiling sits ABOVE the largest per-type cap (50 MB video)
# plus multipart overhead, so the video cap the product promises is reachable
# instead of being cut off at 25 MB by a 500. Per-type caps still refuse
# anything over their own limit, so a memory flood is still walled out.
app.config['MAX_CONTENT_LENGTH'] = 52 * 1024 * 1024   # 52 MB: the 50 MB video cap plus multipart overhead
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['PERMANENT_SESSION_LIFETIME'] = 86400 * 7  # 7 days
app.config['SESSION_REFRESH_EACH_REQUEST'] = False    # SIGNOUT-RACE: _carry_session alone renews those 7 days

# OAuth configuration
oauth = OAuth(app)
google = oauth.register(
    name='google',
    client_id=os.environ.get('GOOGLE_CLIENT_ID'),
    client_secret=os.environ.get('GOOGLE_CLIENT_SECRET'),
    server_metadata_url='https://accounts.google.com/.well-known/openid-configuration',
    client_kwargs={'scope': 'openid email profile'}
)

ALLOWED_DOMAIN = 'brite.co'
# SEC-2 (security.md entry 2 and C2): a sign-in is a BriteCo Workspace
# account only when Google's signed ID token says so itself: hd (the
# account's Workspace domain) is one of these and email_verified is true. An
# address that merely ends in @brite.co (a personal Google account made with
# a work address) has no hd. GOOGLE_HOSTED_DOMAIN, comma-separated, names the
# Workspace's domain when it is not brite.co itself (default brite.co); the
# first one also goes to Google as the login hint (hd=), which narrows the
# account chooser to it.
GOOGLE_HOSTED_DOMAINS = tuple(d.strip().lower() for d in (os.environ.get('GOOGLE_HOSTED_DOMAIN') or '').split(',')
                              if d.strip()) or (ALLOWED_DOMAIN,)

# ---------------------------------------------------------------------------
# Access control
# ---------------------------------------------------------------------------
# Two roles:
#   - contributor: any signed-in @brite.co user. Can submit spotlight/update/
#     culture/correction entries and manage their own submissions.
#   - editor: the newsletter team. Can build/send the newsletter, manage the
#     roster, run AI generation, and curate submissions.
# EDITOR_EMAILS is a comma-separated allow-list (env). It falls back to a small
# default so the tool is usable on first deploy; set the env var in prod.
_DEFAULT_EDITORS = 'dylanne.crugnale@brite.co,dove@brite.co'
# `or _DEFAULT_EDITORS` so a set-but-EMPTY env var (Cloud Build passes
# EDITOR_EMAILS="" when the _EDITOR_EMAILS substitution is unset) still falls
# back to the default list instead of leaving nobody as an editor.
EDITOR_EMAILS = {
    e.strip().lower()
    for e in (os.environ.get('EDITOR_EMAILS') or _DEFAULT_EDITORS).split(',')
    if e.strip()
}
# SEC1-M12: the answer when the roster is asked to turn off an EDITOR_EMAILS
# address (D78-361: it names who decided, as the editors list's lock does).
ENV_ACCESS_LOCKED = "This person's access was set by BriteCo IT and cannot be changed here."

# Machine-to-machine secret for Cloud Scheduler job endpoints (/api/jobs/*).
JOB_SECRET = os.environ.get('JOB_SECRET', '')

# Dev auth bypass is OPT-IN only (DEV_AUTH_MODE=true). It must never turn on
# just because GOOGLE_CLIENT_ID is missing - that previously served the whole
# app to anyone as a fake "Local Developer" if a prod substitution was dropped.
DEV_AUTH_MODE = os.environ.get('DEV_AUTH_MODE', '').lower() == 'true'
# REL-DEV: phone testing on the Wi-Fi (the top of this file). Off, a dev server
# answers its own computer alone: `python app.py` listens on 127.0.0.1, the
# secure address is never opened (no certificate authority is made at boot) and
# every dev door, and any seat taken through one, is this computer's alone. On
# (DEV_LAN=true beside DEV_AUTH_MODE=true), the server listens on the Wi-Fi as
# the launcher always had it and the doors answer the private network too.
DEV_LAN = DEV_AUTH_MODE and (os.environ.get('DEV_LAN') or '').strip().lower() == 'true'

# D78-2989 (SEC-1, security.md entries 3, 4 and G1, G4): the boot refuses a
# setup that would quietly fail open or fail everyone. Cloud Run sets K_SERVICE
# on every service (CLOUD_RUN_JOB on a job); nothing on a laptop does.
#   - DEV_AUTH_MODE on Cloud Run: anyone on the internet could be anyone.
#   - A blank FLASK_SECRET_KEY outside dev mode: each worker would mint its own
#     random key and sign people out at random.
#   - A blank JOB_SECRET on Cloud Run: every scheduled job would be refused.
#   - A FLASK_SECRET_KEY shorter than 32 characters on Cloud Run: a word like
#     'changeme' can be guessed, and whoever guesses it can sign a cookie as
#     anyone (local runs keep any key, so no laptop or harness is refused).
# Under gunicorn the RuntimeError makes the worker exit with its boot-error code,
# so the master halts instead of respawning; `python app.py` (and the debug
# reloader's serving child) exits with 78 (EX_CONFIG), which neither the
# reloader (it restarts only on 3) nor the dev supervisor loops on.
EXIT_CONFIG_REFUSED = 78
ON_CLOUD_RUN = bool(os.environ.get('K_SERVICE') or os.environ.get('CLOUD_RUN_JOB'))
# REL-LOCK: the refusals (and FLASK_KEY_MIN, 32 characters) are backend/bootcheck.py's problems(); this
# module judges its own settings with it, and gunicorn.conf.py runs the same rule in gunicorn's master before
# the port opens, so a revision that would refuse here never accepts a connection on Cloud Run.


def _boot_problems():
    return _bootcheck.problems(dev_auth_mode=DEV_AUTH_MODE, on_cloud_run=ON_CLOUD_RUN, flask_key=flask_key,
                               job_secret=JOB_SECRET, public_base_raw=PUBLIC_BASE_URL_RAW, public_base=PUBLIC_BASE)


_BOOT_PROBLEMS = _boot_problems()
if ON_CLOUD_RUN and not PUBLIC_BASE_URL_RAW and not _BOOT_PROBLEMS:
    # SEC-3 (D5): a live server should name its one public address.
    print('[WARN] PUBLIC_BASE_URL is not set: sign-in and calendar links follow the address each request '
          'names. Set it to the service\'s public https address.', flush=True)
if _BOOT_PROBLEMS:
    for _p in _BOOT_PROBLEMS:
        print('[FATAL] BriteSide refuses to start: ' + _p, flush=True)
    if __name__ == '__main__':
        raise SystemExit(EXIT_CONFIG_REFUSED)
    raise RuntimeError('BriteSide refuses to start: ' + ' '.join(_BOOT_PROBLEMS))

# D78-2991 (SEC-1, security.md entry 9): a sign-in lasts at most this many
# days, however busy the cookie stays (the 7-day idle clock is renewed for as
# long as the cookie is used, so without this a kept cookie never
# ended). SESSION_MAX_DAYS changes it; 1 to 365, default 60 (Required
# 2026-11-28; 30 before).
try:
    SESSION_MAX_DAYS = max(1, min(365, int(os.environ.get('SESSION_MAX_DAYS') or 60)))
except ValueError:
    SESSION_MAX_DAYS = 60
SESSION_MAX_SECONDS = SESSION_MAX_DAYS * 86400
_STAMP_SKEW = 300.0   # seconds a sign-in stamp may lead this instance's clock

# SIGNOUT-RACE (found by SEC1-RED, 2026-11-28; Required 2026-11-27: nobody not
# signed in with a BriteCo account has any access): Flask
# sends a permanent session's cookie again on every reply, so a reply still on
# its way when a person signed out handed their session back to the browser,
# and whoever signed in there next was that person. Two walls:
#   - A sign-out leaves this browser its own moment (SIGNED_OUT_COOKIE,
#     _leave_moment), and a session begun at or before it is refused in this
#     browser, whatever brought it back (_session_refusal).
#   - No reply carries a session but a sign-in, a sign-out and, once the
#     cookie is SESSION_RENEW_SECONDS old, the answer that renews the 7-day
#     idle clock (_carry_session); the first wall refuses that one if it is late.
SIGNED_OUT_COOKIE = 'bs_signed_out'   # epoch seconds, three decimals, signed (_left_signer)
SESSION_RENEW_SECONDS = 600
# A sign-out moment this far ahead of this instance's clock is still believed
# (another instance's clock may lead); half the stamp's own allowance, so the
# stamp of the sign-in that follows, which is raised past the moment, is inside
# _STAMP_SKEW on an instance whose clock is behind this one's too.
_LEFT_SKEW = _STAMP_SKEW / 2


class _SignInSessions(SecureCookieSessionInterface):
    """SIGNOUT-RACE: Flask's own signed cookie, read with two differences. It
    knows when it was signed (session.signed_at, what _carry_session counts
    from). And one that another instance signed a moment ahead of this one's
    clock (_STAMP_SKEW) is the session it holds: Flask reads a signature from
    its future as no session at all, so a person whose next request met an
    instance a second behind was signed out until its clock caught up. Older
    than PERMANENT_SESSION_LIFETIME, or not signed by this server, it is no
    session, exactly as Flask has it."""

    def open_session(self, app, request):
        signer = self.get_signing_serializer(app)
        if signer is None:
            return None
        value = request.cookies.get(self.get_cookie_name(app))
        if not value:
            return self.session_class()
        try:
            data, signed = signer.loads(value, return_timestamp=True)
        except BadSignature:
            return self.session_class()
        signed = int(signed.timestamp())
        age = int(time.time()) - signed
        opened = self.session_class(data if -_STAMP_SKEW <= age <= app.permanent_session_lifetime.total_seconds() else None)
        opened.signed_at = signed
        return opened


app.session_interface = _SignInSessions()


def _session_began():
    """The moment this session's sign-in began (epoch seconds), or None for a
    session from before the stamp existed."""
    raw = session.get('signed_in_at')
    return None if isinstance(raw, bool) or not isinstance(raw, (int, float)) else float(raw)


def _left_signer():
    """SIGNOUT-RACE: a sign-out moment is this server's own word, signed like
    the session beside it. The start of the sign-in that follows is raised past
    it (_mark_signed_in), and nobody may move a start ahead of the clock: a
    session begun ahead of it would outlive a Sign out everywhere or a turn-off
    made in between."""
    return Signer(app.secret_key, salt='briteside-signed-out', key_derivation='hmac', digest_method=hashlib.sha256)


def _browser_left(now):
    """SIGNOUT-RACE: the moment this browser last signed out (epoch seconds),
    or 0.0 when it holds none to believe: none at all, anything this server
    did not sign, or one further ahead than any instance's clock can be, so
    nothing in that cookie ever keeps a browser out of BriteSide."""
    said = []
    for value in request.cookies.getlist(SIGNED_OUT_COOKIE):
        try:
            said.append(float(_left_signer().unsign(value)))
        except (BadSignature, ValueError):
            continue
    return max([at for at in said if at <= now + _LEFT_SKEW], default=0.0)


def _set_left(resp, at):
    """Write this browser's sign-out moment. Kept as long as a sign-in can
    last: past that, a session from before it is over by its own age."""
    resp.set_cookie(SIGNED_OUT_COOKIE, _left_signer().sign('%.3f' % at).decode('ascii'), max_age=SESSION_MAX_SECONDS, httponly=True,
                    secure=app.config['SESSION_COOKIE_SECURE'], samesite=app.config['SESSION_COOKIE_SAMESITE'])
    return resp


def _leave_moment(resp, at=0.0):
    """SIGNOUT-RACE: a sign-out's own answer leaves this browser its moment:
    the latest of this clock, `at` (a Sign out everywhere's moment), the one
    the browser already holds and the start of the session that ends here,
    which an instance with a faster clock may have stamped (the second after
    its cookie was signed, when it has no start or this instance cannot read
    it). So whatever session a late reply hands back began at or before it.
    Asked before the session is cleared."""
    now = time.time()
    began = _session_began() or getattr(session, 'signed_at', 0) + 1
    at = max(now, at, _browser_left(now), began if began < 10 ** 10 else 0.0)
    return _set_left(resp, math.ceil(at * 1000) / 1000)   # never before the session it ends


def _mark_signed_in(back=0.0):
    """D78-2991: the moment this browser signed in, the hard limit's start.
    Every door that sets an identity calls it (Google's callback, the dev
    sign-in and the dev switcher).

    SIGNOUT-RACE: always later than the moment this browser last signed out,
    so someone who signs out and in again at once, the second time on an
    instance whose clock is behind, is in at the first try. A moment that
    cannot be believed (a clock that was wrong, a cookie nobody here signed)
    is replaced by the one just before this sign-in, so it never signs them
    out later. back: a session from before the stamp existed is stamped that
    many seconds ago (_carry_session)."""
    now = time.time()
    left = _browser_left(now)
    at = max(round(now - back, 3), round(left + 0.001, 3) if left else 0.0)
    session['signed_in_at'] = at
    if not left and SIGNED_OUT_COOKIE in request.cookies:
        after_this_request(lambda resp: _set_left(resp, at - 0.001))


def _carry_session():
    """SIGNOUT-RACE: the one reply besides a sign-in and a sign-out that carries
    a session back: a signed-in person's GET of the API, of a page of the app
    or of /health, asked once they are admitted (never a picture or a file,
    /api/media/ among them, which a shared cache may keep). It renews the 7-day
    idle clock when the cookie was signed SESSION_RENEW_SECONDS ago or more:
    an open page asks such a read every 15 seconds for as long as it is open
    (GET /api/live/pulse, and /health while the link is down or BriteSide is
    paused), reloaded or not, so nobody who uses BriteSide is signed out
    sooner than when every reply renewed it. It never moves the sign-in's own
    start, so SESSION_MAX_DAYS still ends it.

    A session from before the stamp existed is stamped here, five minutes ago
    (_STAMP_SKEW): a Sign out everywhere or a sign-out that this instance has
    not read yet, or that a slower clock wrote, is still later than it."""
    if request.method != 'GET' or _file_path(request.path) or request.path.startswith('/api/media/'):
        return
    if not (session.get('user') or (DEV_AUTH_MODE and session.get('dev_user'))):
        return   # a dev server's stand-in seat holds no session
    if _session_began() is None:
        _mark_signed_in(back=_STAMP_SKEW)
    elif session.permanent and int(time.time()) - getattr(session, 'signed_at', 0) >= SESSION_RENEW_SECONDS:
        session.modified = True


def _session_refusal(user):
    """D78-2990 to D78-2992 (SEC-1): why a session's identity may no longer act,
    or '' when it may. Read from the roster cache list_employees() already keeps
    (one read per 30 seconds per instance, never one per request), and only a
    record that SAYS no refuses: a person off the roster (Dove, Dylanne, a new
    hire) and a store that cannot be read sign nobody out (security.md C1).

    SEC1-A1: a person REMOVED from the roster is known by the tombstone the
    removal writes (read with the roster, so still no read per request): a
    session older than the removal is over, and a person turned off before
    the removal stays turned off, so removing, renaming or re-adding someone
    never brings an old cookie back. Someone never on the roster has no
    tombstone and still passes."""
    now = time.time()
    began = _session_began()
    legacy = began is None
    if not legacy and began > now + _STAMP_SKEW:
        # A start in the future never ends (only the signing key could make
        # one): it is no sign-in at all.
        return 'expired'
    # A session from before the stamp existed is older than any sign-out
    # stamp (so a raw replay of it never slips past one), and is stamped once
    # it is admitted (_carry_session), so its days start when this ships.
    started = 0.0 if legacy else began
    # SIGNOUT-RACE: this browser signed out since this session began. Judged
    # first, so a session a late reply handed back says nothing about its
    # person (turned off, removed) to whoever is at the browser now.
    left = _browser_left(now)
    if left and started <= left:
        return 'signed-out'
    if not legacy and now - started > SESSION_MAX_SECONDS:
        return 'expired'
    email = (user.get('email') or '').strip().lower() if isinstance(user, dict) else ''
    emp = _roster_by_email().get(email) if email else None
    # The env-list editors are never locked out, the rule 9 lock (a roster
    # sync that cannot see Dove or Dylanne never locks them out).
    locked = email in EDITOR_EMAILS
    tomb = None if (not email or locked) else _tomb_by_email().get(email)
    # D78-2990: a person the roster marks inactive is signed out at once; so is
    # one turned off and then removed (the tombstone keeps the flag).
    if not locked and ((emp and emp.get('active') is False) or (not emp and tomb and tomb.get('inactive') is True)):
        return 'inactive'
    # D78-2992: "signed out everywhere": a session older than the person's
    # stamp is over on every device (deactivation and reactivation set it).
    # SEC1-M12: never for an env-list editor: no roster action (a re-add after
    # a removal, onboarding) signs Dove or Dylanne out, as none locks them out.
    cut = None if locked else _stamp_of(emp)
    if cut is not None and started < cut:
        return 'signed-out-everywhere'
    # SEC1-A1: and older than their removal, whatever record came back since
    # (an editor's re-add, onboarding, a self-made profile record).
    cut = _stamp_of(tomb, 'at')
    if cut is not None and started < cut:
        return 'removed'
    # SEC-3: "Sign out everywhere" (Settings, or an editor on the roster
    # card) ends every session that began before it, the env-list editors'
    # included: it is the person's own ask, or an editor's for someone the
    # editors list does not lock (POST /api/employees/sign-out-everywhere
    # refuses those).
    cut = _cut_by_email().get(email) if email else None
    if cut is not None and started < cut:
        return 'signed-out-everywhere'
    return ''


def _access_off(email):
    """D78-2990 / SEC1-A1: the sign-in doors' one test (Google's callback, the
    dev sign-in and the dev switcher): the roster has this person turned off,
    or they were turned off and then removed. An env-list editor never is."""
    email = (email or '').strip().lower()
    if not email or email in EDITOR_EMAILS:
        return False
    emp = _roster_by_email().get(email)
    if emp:
        return emp.get('active') is False
    return (_tomb_by_email().get(email) or {}).get('inactive') is True


def session_refusal_kind():
    """SEC-3: the break kind a refused session reads in, or '' for none: a
    person the roster has turned off reads 'access-off', the same words the
    sign-in door gives them (backend/breakpage.py); every other refusal (the
    30 days, Sign out everywhere, a removal) is a plain signed-out session."""
    why = request.environ.get('briteside.session_refusal') if request else ''
    return 'access-off' if why == 'inactive' else ''


def _lower_identity(user):
    """EMAIL-LOWER: the identity a request carries names its address in small
    letters, the roster's own form, so a session signed with capitals (an
    address Google gave as Azim.Usmanov@brite.co, or a session from before
    the callback lowered it) is the same person in every compare and the page
    never shows the capitals. The session's own dict is left as it was; a
    copy answers when the address changes."""
    em = user.get('email') if isinstance(user, dict) else None
    if isinstance(em, str) and em != em.strip().lower():
        return dict(user, email=em.strip().lower())
    return user


def get_current_user():
    """Get current authenticated user from session (dict with email/name/...).

    In DEV_AUTH_MODE (opt-in only) a stand-in editor user is returned so the app
    is usable locally without OAuth. This never fires in production.

    D78-2990 to D78-2992: a session identity past the hard limit, marked
    inactive by the roster or older than the person's sign-out stamp answers
    None, exactly like no session (the API's 401 and the app's signed-out
    card), and in dev mode never falls through to the stand-in identity.
    """
    # REL-DEV: a dev server has a seat only for a device its doors answer: this
    # computer, and the private network while phone testing is on (DEV_LAN).
    # Whatever a cookie holds, a seat it kept from a phone-testing run or one
    # signed with a key somebody guessed (START-HERE lets a local copy use any
    # FLASK_SECRET_KEY), it is nobody anywhere else.
    if DEV_AUTH_MODE and not _dev_switch_allowed():
        return None
    user = session.get('user')
    if not user and DEV_AUTH_MODE:
        user = session.get('dev_user')
    if user:
        why = _session_refusal(user)
        if why and request:
            # SEC-3: the 401 and the page say which refusal it was, so a
            # turned-off person reads "Your BriteSide access is turned off."
            # (session_refusal_kind) and nobody else's words change.
            request.environ['briteside.session_refusal'] = why
        return None if why else _lower_identity(user)
    if DEV_AUTH_MODE:
        # Dev role switcher: test the app as anyone (editor, contributor, or a
        # custom address) via /api/dev/switch-user. Session-scoped, dev only.
        # The stand-in editor identity is handed out ONLY to this machine.
        # Another device on the Wi-Fi gets no identity until it picks one on
        # the dev sign-in page - never a silent editor login.
        ra = (request.remote_addr or '') if request else ''
        if not (ra.startswith('127.') or ra == '::1'):
            return None
        # DEV_AUTH_NAME / DEV_AUTH_EMAIL let local work (e.g. seeding feed
        # content) carry a real identity. Dev-mode only - never active in
        # production. REL-DEV: with DEV_AUTH_NAME blank (START-HERE's .env) the
        # stand-in is the person its address names, by the roster's own name,
        # so nothing written from this seat is ever signed with a placeholder.
        email = (os.environ.get('DEV_AUTH_EMAIL') or 'dylanne.crugnale@brite.co').strip().lower()
        return {'email': email,
                'name': (os.environ.get('DEV_AUTH_NAME') or '').strip() or _dev_person_name(email),
                'picture': ''}
    return None


def _dev_person_name(email):
    """REL-DEV: the name a dev seat carries when none was given: the roster's
    own for its address (read from the cached roster, so a request costs no
    store read), else the one the dev sign-in makes from the address
    ('dylanne.crugnale@brite.co' is 'Dylanne Crugnale')."""
    row = _roster_by_email().get(email) or {}
    return (row.get('name') or '').strip() or email.split('@')[0].replace('.', ' ').title()


# Editors granted from the app UI live in Firestore (app_config/extra_editors)
# on top of the env allow-list, so Dylanne/Dove can promote someone (e.g.
# Allison) without a Cloud Build substitution change. Env-list editors are
# "locked": they can never be demoted from the UI. The extra list is cached
# in-process briefly so is_editor() doesn't cost a Firestore read per request.
_EXTRA_EDITORS_DOC = ('app_config', 'extra_editors')
_EXTRA_EDITORS_TTL = 60  # seconds
_extra_editors_cache = {'emails': set(), 'fetched_at': 0.0}


def _extra_editors(force=False):
    """Return the Firestore-managed editor set. On any error, fall back to the
    last cached value (and ultimately to the env allow-list alone)."""
    now = time.time()
    if not force and (now - _extra_editors_cache['fetched_at']) < _EXTRA_EDITORS_TTL:
        return _extra_editors_cache['emails']
    if not firestore_client:
        return _extra_editors_cache['emails']
    try:
        snap = firestore_client.collection(_EXTRA_EDITORS_DOC[0]).document(_EXTRA_EDITORS_DOC[1]).get()
        emails = {
            (e or '').strip().lower()
            for e in ((snap.to_dict() or {}).get('emails') or [])
            if (e or '').strip()
        } if snap.exists else set()
        _extra_editors_cache['emails'] = emails
        _extra_editors_cache['fetched_at'] = now
    except Exception as e:
        print(f"[WARNING] extra editors read failed (using cache): {e}")
    return _extra_editors_cache['emails']


def _set_extra_editor(email, grant):
    """Add/remove an email on the Firestore editor list. Returns the new set."""
    email = (email or '').strip().lower()
    current = set(_extra_editors(force=True))
    if grant:
        current.add(email)
    else:
        current.discard(email)
    firestore_client.collection(_EXTRA_EDITORS_DOC[0]).document(_EXTRA_EDITORS_DOC[1]).set(
        {'emails': sorted(current)})
    _extra_editors_cache['emails'] = current
    _extra_editors_cache['fetched_at'] = time.time()
    return current


def is_editor(user):
    """True when the user is on the newsletter-team allow-list (env) or has
    been granted editor access from the app (Firestore)."""
    if not user:
        return False
    email = (user.get('email') or '').strip().lower()
    return email in EDITOR_EMAILS or email in _extra_editors()


# ============================================================================
# INITIALIZE CLAUDE CLIENT
# ============================================================================

claude_client = None

try:
    claude_client = ClaudeClient()
    print("[OK] Claude initialized")
except Exception as e:
    print(f"[WARNING] Claude not available: {e}")


# ============================================================================
# INITIALIZE GOOGLE CLOUD STORAGE
# ============================================================================

GCS_DRAFTS_BUCKET = GCS_CONFIG['drafts_bucket']
# The bucket uploads, picked GIFs, featured pictures and roster faces land in.
# Private like every bucket of BriteSide's (MEDIA-WALL, below): a signed-in
# seat reads its files through media_file, never from Cloud Storage itself.
# Defaults to the drafts bucket; only its media/ and user-photos/ folders are
# ever served, so drafts, published issues, saved games and the employee
# roster (config/employees.json) beside them are not.
# `or GCS_DRAFTS_BUCKET` so a set-but-EMPTY env var (Cloud Build passes
# GCS_MEDIA_BUCKET="" when _GCS_MEDIA_BUCKET is unset) falls back to the drafts
# bucket instead of becoming an empty bucket name - which broke media uploads
# and skipped photo caching during the sync.
GCS_MEDIA_BUCKET = os.environ.get('GCS_MEDIA_BUCKET') or GCS_DRAFTS_BUCKET
gcs_client = None

# D78-2079: a dev server (DEV_AUTH_MODE=true) hands /dev/login?as=<anyone> to
# every device on the private network, so it must never reach REAL Google
# Cloud by accident. The clients below used to be built whenever the library
# found credentials on the machine (gcloud's application-default login, a
# GOOGLE_APPLICATION_CREDENTIALS file), and only a FAILED client fell back to
# the local store: on a machine signed in to Google the auth-bypassed server
# read and wrote the live Firestore and buckets, and the demo store was
# silently ignored. In dev mode a real client is now built only when
# BRITESIDE_DEV_USE_CLOUD names it: 'storage', 'firestore', or 'all' (a comma
# list works). Production (DEV_AUTH_MODE unset) is unchanged.
_DEV_CLOUD = {t.strip().lower() for t in (os.environ.get('BRITESIDE_DEV_USE_CLOUD') or '').split(',') if t.strip()}
if _DEV_CLOUD & {'all', 'true', 'yes', '1'}:
    _DEV_CLOUD |= {'storage', 'firestore'}


def _cloud_allowed(service):
    """True when this server may build the real Google client for service."""
    return not DEV_AUTH_MODE or service in _DEV_CLOUD


# MEDIA-WALL (Required 2026-11-27 and 2026-11-28): nothing
# BriteSide stores opens for anyone not signed in with a BriteCo account, so
# the app never makes a bucket public (the boot used to grant allUsers read on
# the media bucket, SEC-2). It reads every file with its own service account
# and hands it to a signed-in seat at /api/media/file/<bucket>/<name>
# (media_file); a sent newsletter's pictures open at /email-art/photo/, each
# address signed at the send (email_photo). While a bucket of BriteSide's still
# lets anyone open its files, the boot says so: taking that access away is the
# one go-live step START-HERE gives.
try:
    if not _cloud_allowed('storage'):
        raise RuntimeError('off in dev mode (set BRITESIDE_DEV_USE_CLOUD=storage to use a real bucket)')
    from google.cloud import storage as gcs_storage
    gcs_client = gcs_storage.Client()
    print("[OK] GCS initialized")
    for _bucket_name in dict.fromkeys((GCS_MEDIA_BUCKET, GCS_DRAFTS_BUCKET)):
        try:
            _open_to = sorted({'%s holds %s' % (m, b.get('role') or 'a role')
                               for b in gcs_client.bucket(_bucket_name).get_iam_policy(requested_policy_version=3).bindings
                               for m in (b.get('members') or ()) if m in ('allUsers', 'allAuthenticatedUsers')})
        except Exception as iam_err:
            print(f"[WARNING] Could not read who may open the files in bucket '{_bucket_name}': {iam_err}")
            continue
        if _open_to:
            print(f"[WARNING] Anyone can still open the files in bucket '{_bucket_name}' by their address "
                  f"({'; '.join(_open_to)}). Remove that public access as START-HERE says; "
                  "BriteSide shows its files to signed-in people only.")
except Exception as e:
    print(f"[WARNING] GCS not available: {e}")


# ============================================================================
# EMPLOYEE DATA LAYER (Firestore-backed)
# ============================================================================
# Single source of truth. Each employee is one doc in the `employees`
# collection, keyed by lowercased email. No in-memory cache - every read
# hits Firestore so multi-instance Cloud Run stays consistent.

EMPLOYEES_COLLECTION = 'employees'
EMPLOYEES_GCS_KEY = 'config/employees.json'  # kept only for initial seed

firestore_client = None
try:
    if not _cloud_allowed('firestore'):
        # D78-2079: dev mode runs on the local store below unless asked otherwise
        raise RuntimeError('off in dev mode (set BRITESIDE_DEV_USE_CLOUD=firestore to use the real database)')
    from google.cloud import firestore
    firestore_client = firestore.Client()
    print("[OK] Firestore initialized")
except Exception as e:
    print(f"[WARNING] Firestore not available: {e}")

# DEV_AUTH_MODE only: back the employee/submission layer with the same kind of
# in-memory store the feed uses, so profile editing, submissions, and the
# roster are fully testable locally. Never active in production.
if not firestore_client and DEV_AUTH_MODE:
    from backend.devstore import MemDB
    firestore_client = MemDB(persist_path=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), 'local-only', '.devdata-app.json'))
    print("[DEV] Persistent local data store active (employees, submissions, editors)")

# REL-DEV (the zip's dry rehearsal, finding 10: on a receiver's copy, and on
# Dove's own, photo uploads, saved drafts, Build it for me and the archive
# answered "BriteSide cannot reach its storage right now", while START-HERE says
# everything works): a dev server on the local store with no real storage client
# keeps its files beside the store, in <store file>.storage/<bucket>/<object>
# (backend/devstore.LocalStorage). It is Cloud Storage's client to every route
# that reads or writes a file: a record keeps the bucket's address exactly as a
# live server's does, every answer names the file as the app's own address
# (media_out), and media_file reads it for a signed-in seat only, so a photo, a
# draft, Build it for me and an archived issue work on a copy with no
# credentials and nothing in the app draws or refuses them differently. A dev
# server asked for the real bucket (BRITESIDE_DEV_USE_CLOUD=storage) never falls
# back to it: a bucket that cannot be reached stays visible as its 503.
# BRITESIDE_DEV_STORAGE=off is a dev server with no file storage (the QA
# harness's storage-free sandbox, where every storage door owes its 503). A
# live server never builds one: DEV_AUTH_MODE is off there.
if (gcs_client is None and DEV_AUTH_MODE and not _cloud_allowed('storage') and hasattr(firestore_client, 'snapshot')
        and getattr(firestore_client, '_persist_path', None)
        and (os.environ.get('BRITESIDE_DEV_STORAGE') or '').strip().lower() != 'off'):
    from backend.devstore import LocalStorage
    gcs_client = LocalStorage(firestore_client._persist_path + '.storage')
    print(f"[DEV] Local file storage -> {gcs_client.root} (photos, drafts, the newsletter archive)", flush=True)


def _storage_is_local():
    """REL-DEV: whether this server keeps its files on this computer (the
    client says so itself: backend/devstore.LocalStorage.local)."""
    return bool(getattr(gcs_client, 'local', False))


def _cloud_storage():
    """REL-DEV: the storage client, unless the files are kept on this computer.
    The two helpers that keep a picture's address of their own (the featured
    pictures' folder beside the local store, the roster sync's Google photo
    address) are handed this one, so both work on a dev server as they always
    did."""
    return None if _storage_is_local() else gcs_client


def _emp_key(email):
    return (email or '').strip().lower()


# EMAIL-LOWER (Required 2026-11-15): an address has one form everywhere, its small letters. A roster row can hold one with
# capitals (the built-in roster carried six, Azim.Usmanov@brite.co among them, and a store seeded from it keeps them
# as stored), so the fix is at the source, never per screen: every roster read hands a row's addresses out in small
# letters (list_employees, get_employee) and every roster write stores them so (upsert_employee, the first-boot
# seed). Nothing stored is rewritten: a capital already in a store is never shown, and the row's next write keeps
# the small letters.
_EMP_ADDRESS_FIELDS = ('email', 'manager_email')


def _emp_row(rec):
    """EMAIL-LOWER: a roster row with its addresses (its own and its manager's) in small letters, changed in place and
    returned. Only a row the caller owns is handed in: a store read is a fresh copy (MemDB and Firestore alike), and a
    write's data is the record the caller is storing, so its answer says what was stored."""
    if isinstance(rec, dict):
        for f in _EMP_ADDRESS_FIELDS:
            v = rec.get(f)
            if isinstance(v, str) and v != v.strip().lower():
                rec[f] = v.strip().lower()
    return rec


_ROSTER_CACHE = {'rows': None, 'at': 0.0, 'failed_at': 0.0, 'tombs': None, 'cuts': None}
_ROSTER_TTL = 30.0
TOMBSTONES_COLLECTION = 'sync_tombstones'
# SEC-3 (security.md S3): "Sign out everywhere", asked by the person in
# Settings or by an editor on the roster card. One small document per person
# who ever used it, {email, at (epoch seconds), by}, read with the roster
# (list_employees), so the session check costs no read per request. It is
# its own collection because it holds for EVERYONE, Dove and Dylanne and
# people off the roster included: the roster's signed_out_at stays the
# roster's own stamp (deactivation, removal), which never touches the
# env-list editors (SEC1-M12).
SESSION_CUTS_COLLECTION = 'session_cuts'


def invalidate_roster_cache():
    """Every roster WRITE calls this, so reads are never stale after an edit
    (write-through invalidation; the TTL only bounds cross-instance drift)."""
    _ROSTER_CACHE['rows'] = None
    _ROSTER_CACHE['at'] = 0.0
    _ROSTER_CACHE['failed_at'] = 0.0
    _ROSTER_CACHE['tombs'] = None
    _ROSTER_CACHE['cuts'] = None


def list_employees(strict=False):
    """Return all employees sorted by name (case-insensitive).

    Cached in-process for 30s (D21-09): the roster backs group membership,
    visibility and celebration checks on nearly every request, and
    re-streaming the whole employees collection each time was pure Firestore
    load on the live app - invisible locally where MemDB reads are instant.
    Every write path calls invalidate_roster_cache(), so an admin's edit is
    visible to the next request on this instance immediately.

    On a Firestore error: the roster this instance last read keeps serving
    for another 30 seconds when there is one; with none, raise
    DataUnavailable when strict=True (so read endpoints can return 503 rather
    than an empty roster that reads as "no employees"), otherwise return []
    so internal callers degrade gracefully.

    D78-2990 (SEC-1): the session check reads the roster on every request, so
    a failed read is never retried on the next request: an outage costs one
    read per 30 seconds per instance, never one per request.

    SEC1-A1: the same read takes the removal tombstones (sync_tombstones, one
    small document per person ever removed or renamed away), so the session
    check knows a removed person from someone never on the roster at no
    extra read per request. Both lists come from one moment: a refresh that
    cannot read either keeps the last pair, exactly as above.

    EMAIL-LOWER: every row comes out with its addresses in small letters
    (_emp_row), read once per refresh, so every reader of the roster (the
    directory, the pickers, the builder, the session check, every module's
    list_employees) holds one form of each address."""
    if not firestore_client:
        return [_emp_row(dict(e)) for e in CONFIG_EMPLOYEES]
    now = time.time()
    if _ROSTER_CACHE['rows'] is not None and (now - _ROSTER_CACHE['at']) < _ROSTER_TTL:
        return list(_ROSTER_CACHE['rows'])
    if (now - _ROSTER_CACHE['failed_at']) < _ROSTER_TTL:
        if strict:
            raise DataUnavailable("Employee directory is temporarily unavailable")
        return []
    try:
        docs = firestore_client.collection(EMPLOYEES_COLLECTION).stream()
        employees = [_emp_row(doc.to_dict()) for doc in docs if doc.exists]   # EMAIL-LOWER: small letters
        employees.sort(key=lambda e: (e.get('name') or '').lower())
        tombs = {}
        for doc in firestore_client.collection(TOMBSTONES_COLLECTION).stream():
            t = (doc.to_dict() or {}) if doc.exists else {}
            key = ((t.get('email') or doc.id) or '').strip().lower()
            if key:
                tombs[key] = t
        # SEC-3: the "Sign out everywhere" moments, read in the same breath.
        cuts = {}
        for doc in firestore_client.collection(SESSION_CUTS_COLLECTION).stream():
            c = (doc.to_dict() or {}) if doc.exists else {}
            key = ((c.get('email') or doc.id) or '').strip().lower()
            v = c.get('at')
            if key and isinstance(v, (int, float)) and not isinstance(v, bool):
                cuts[key] = float(v)
        _ROSTER_CACHE['rows'] = list(employees)
        _ROSTER_CACHE['tombs'] = tombs
        _ROSTER_CACHE['cuts'] = cuts
        _ROSTER_CACHE['at'] = time.time()
        _ROSTER_CACHE['failed_at'] = 0.0
        return employees
    except Exception as e:
        print(f"[WARNING] Firestore list failed: {e}")
        if _ROSTER_CACHE['rows'] is not None:
            _ROSTER_CACHE['at'] = time.time()
            return list(_ROSTER_CACHE['rows'])
        _ROSTER_CACHE['failed_at'] = time.time()
        if strict:
            raise DataUnavailable("Employee directory is temporarily unavailable") from e
        return []


def _roster_by_email():
    """D78-2990: the cached roster keyed by email, rebuilt only when
    list_employees() refreshed its rows (at most once per 30 seconds per
    instance, or after a roster write). A store that could not be read leaves
    the last rows in place, or none: then nobody is refused."""
    list_employees()
    rows = _ROSTER_CACHE['rows']
    if rows is None:
        return {}
    idx = _ROSTER_CACHE.get('by_email')
    if idx is None or idx[0] is not rows:
        idx = (rows, {(r.get('email') or '').strip().lower(): r for r in rows if isinstance(r, dict)})
        _ROSTER_CACHE['by_email'] = idx
    return idx[1]


def _tomb_by_email():
    """SEC1-A1: the removal tombstones read with the roster (list_employees),
    keyed by lower-cased email: {email, at, signed_out_at, inactive}. Empty
    when the store was never read, so nobody is refused for want of a read.
    A fresh cache is read in place (no copy of the roster per request)."""
    if _ROSTER_CACHE['rows'] is None or (time.time() - _ROSTER_CACHE['at']) >= _ROSTER_TTL:
        list_employees()
    return _ROSTER_CACHE.get('tombs') or {}


def _cut_by_email():
    """SEC-3: the "Sign out everywhere" moments read with the roster, keyed
    by lower-cased email, as epoch seconds. Empty when the store was never
    read, so nobody is refused for want of a read."""
    if _ROSTER_CACHE['rows'] is None or (time.time() - _ROSTER_CACHE['at']) >= _ROSTER_TTL:
        list_employees()
    return _ROSTER_CACHE.get('cuts') or {}


def sign_out_everywhere(email, by, began=None):
    """SEC-3 (security.md S3): every session of this address that began before
    now is over, on every device, at its next request (this instance at once;
    another within the roster's 30 seconds). Written with .set (one document
    per person, the latest moment wins), so it means the same on MemDB and
    Firestore. Returns the moment, or None when the store cannot be written.

    SIGNOUT-RACE: began is the start of the session that asks, when it is the
    person's own: the moment is later than it even when an instance with a
    faster clock stamped it, or it was raised past a sign-out, so the session
    that asks always ends too."""
    key = _emp_key(email)
    if not key or not firestore_client:
        return None
    at = round(time.time(), 3)
    if began is not None and at <= began <= at + _LEFT_SKEW:
        at = round(began + 0.001, 3)
    try:
        firestore_client.collection(SESSION_CUTS_COLLECTION).document(key).set(
            {'email': key, 'at': at, 'by': _emp_key(by)})
    except Exception as e:
        print(f"[WARNING] Firestore session cut failed: {e}")
        return None
    invalidate_roster_cache()
    return at


def _stamp_of(rec, iso_key=None):
    """A record's sign-out moment as epoch seconds, or None. A tombstone
    written before SEC1-A1 carries only its ISO 'at', read as the moment of
    the removal."""
    if not isinstance(rec, dict):
        return None
    v = rec.get('signed_out_at')
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    if iso_key and isinstance(rec.get(iso_key), str):
        try:
            return datetime.fromisoformat(rec[iso_key]).timestamp()
        except ValueError:
            return None
    return None


def _tombstone(email):
    """The removal tombstone of one address, read from the store itself
    (the roster writes that re-add a person read it; the cache serves the
    per-request check). {} when there is none or the store cannot answer."""
    if not firestore_client:
        return {}
    try:
        doc = firestore_client.collection(TOMBSTONES_COLLECTION).document(_emp_key(email)).get()
        return (doc.to_dict() or {}) if doc.exists else {}
    except Exception as e:
        print(f"[WARNING] Firestore tombstone read failed: {e}")
        return {}


def get_employee(email):
    if not firestore_client:
        return None
    try:
        doc = firestore_client.collection(EMPLOYEES_COLLECTION).document(_emp_key(email)).get()
        return _emp_row(doc.to_dict()) if doc.exists else None   # EMAIL-LOWER: small letters
    except Exception as e:
        print(f"[WARNING] Firestore get failed: {e}")
        return None


def upsert_employee(email, data):
    if not firestore_client:
        return False
    try:
        # EMAIL-LOWER: the record is stored with its addresses in small letters
        # (in the caller's own dict, so its answer says what was stored).
        firestore_client.collection(EMPLOYEES_COLLECTION).document(_emp_key(email)).set(_emp_row(data))
        invalidate_roster_cache()
        return True
    except Exception as e:
        print(f"[WARNING] Firestore upsert failed: {e}")
        return False


def delete_employee(email):
    if not firestore_client:
        return False
    try:
        # A removal is final against the sync too: the tombstone stops the
        # BigQuery sync from ever pulling this person back (D6-47).
        # SEC1-A1: it also ends every session from before the removal
        # (signed_out_at) and keeps a turned-off person turned off (inactive),
        # read by the session check with the roster. Written BEFORE the record
        # goes, so no request ever finds the person gone with no tombstone.
        ref = firestore_client.collection(EMPLOYEES_COLLECTION).document(_emp_key(email))
        snap = ref.get()
        prior = (snap.to_dict() or {}) if snap.exists else {}
        firestore_client.collection(TOMBSTONES_COLLECTION).document(_emp_key(email)).set(
            {'email': _emp_key(email), 'at': _now_iso(), 'signed_out_at': round(time.time(), 3),
             'inactive': prior.get('active') is False})
        ref.delete()
        invalidate_roster_cache()
        return True
    except Exception as e:
        print(f"[WARNING] Firestore delete failed: {e}")
        return False


def _seed_from_gcs_or_config():
    """Return the list of employees to seed Firestore with on first run."""
    if gcs_client:
        try:
            bucket = gcs_client.bucket(GCS_DRAFTS_BUCKET)
            blob = bucket.blob(EMPLOYEES_GCS_KEY)
            if blob.exists():
                raw = json.loads(blob.download_as_text())
                if isinstance(raw, dict) and 'employees' in raw:
                    return raw['employees']
                if isinstance(raw, list):
                    return raw
        except Exception as e:
            print(f"[WARNING] Could not read GCS seed: {e}")
    return list(CONFIG_EMPLOYEES)


def seed_employees_if_empty():
    """If the Firestore collection is empty, populate it from GCS (preferred)
    or from the config defaults. Runs once on startup.

    D78-2089: this is the one write a first boot makes on an empty store (the
    clean-for-live store included): the built-in roster, so someone can sign
    in, never content. START-HERE and the living docs say so; the Google
    roster sync keeps the people current from then on."""
    if not firestore_client:
        return
    try:
        existing = list(firestore_client.collection(EMPLOYEES_COLLECTION).limit(1).stream())
        if existing:
            return
    except Exception as e:
        print(f"[WARNING] Could not check Firestore seed state: {e}")
        return

    seed = _seed_from_gcs_or_config()
    print(f"[SEED] Populating Firestore with {len(seed)} employees...")
    batch = firestore_client.batch()
    written = 0
    for emp in seed:
        key = _emp_key(emp.get('email', ''))
        if not key:
            continue
        ref = firestore_client.collection(EMPLOYEES_COLLECTION).document(key)
        batch.set(ref, _emp_row(dict(emp)))   # EMAIL-LOWER: seeded in small letters
        written += 1
    if written:
        batch.commit()
        invalidate_roster_cache()
    print(f"[SEED] Seeded {written} employees into Firestore")


seed_employees_if_empty()


# ============================================================================
# HELPERS
# ============================================================================

def esc(text):
    """HTML-escape user-generated text to prevent broken rendering.
    html.escape escapes &, <, >, " and ' - safe for both element text and
    double/single-quoted attribute values."""
    if not text:
        return text or ''
    return html_mod.escape(str(text))


# D78-771: the email's twin of index.html linkifyEscaped. A web link in a
# feed post is clickable on the feed, so it stays clickable when the post is
# curated into the newsletter. It runs on text esc() has ALREADY escaped
# (escape first, then link, never the reverse, so a body holding markup can
# never inject a tag), and the anchor is styled inline because mail clients
# drop <style> rules.
_EMAIL_LINK_STYLE = 'color: #018181; text-decoration: underline;'
_EMAIL_MD_LINK_RE = re.compile(r'\[([^\[\]]{1,120})\]\((https?://[^\s<>()"\']{1,500})\)')
_EMAIL_BARE_URL_RE = re.compile(r'(^|\s)(https?://[^\s<>"\']{4,500})')
_EMAIL_URL_TRAIL_RE = re.compile(r'(?:[.,!?;:]|&(?:quot|amp|#39|#x27|lt|gt);?)+$')


def email_linkify(escaped):
    """Wrap [label](https://url) and bare http(s) URLs in escaped text in
    inline-styled anchors. Trailing sentence punctuation (and a trailing
    entity fragment left by escaping) stays outside the link."""
    if not escaped:
        return escaped or ''

    def _md(m):
        url = _EMAIL_URL_TRAIL_RE.sub('', m.group(2))
        return (f'<a href="{url}" target="_blank" rel="noopener noreferrer" '
                f'style="{_EMAIL_LINK_STYLE} font-weight: 600;">{m.group(1)}</a>')

    def _bare(m):
        url = m.group(2)
        clean = _EMAIL_URL_TRAIL_RE.sub('', url)
        return (f'{m.group(1)}<a href="{clean}" target="_blank" rel="noopener noreferrer" '
                f'style="{_EMAIL_LINK_STYLE}">{clean}</a>{url[len(clean):]}')

    out = _EMAIL_MD_LINK_RE.sub(_md, escaped)
    return _EMAIL_BARE_URL_RE.sub(_bare, out)


_ALLOWED_INLINE_TAGS = ('strong', 'b', 'em', 'i', 'u')
# D78-866: the exact attribute-free spellings sanitize_basic_html keeps as markup.
_BASIC_TAG_RE = re.compile('(<br>|<br/>|<br />|</?(?:' + '|'.join(_ALLOWED_INLINE_TAGS) + ')>)')


def sanitize_basic_html(text):
    """Escape all HTML, then restore a small allow-list of *attribute-free*
    formatting tags (<br>, <strong>, <b>, <em>, <i>, <u>). Lets AI/code-built
    content (e.g. the game's numbered "<strong>1.</strong> ... <br>" list) render
    with intended formatting while still neutralizing scripts, event handlers and
    attribute-based injection - anything carrying an attribute stays escaped.

    D78-866: the builder now escapes the words it splices between its own
    tags (a trivia question, an option, a fill-in sentence), exactly as the
    step-7 preview does. So only a RAW allow-listed tag is markup; every run
    of text between them is decoded once and escaped once. An escaped
    '&lt;b&gt;' typed into a question stays the literal text the preview
    showed instead of turning bold in the inbox, and an '&amp;' reads as '&'
    rather than doubling. Older payloads that carried raw text read the same
    as before, because decoding plain text changes nothing."""
    parts = _BASIC_TAG_RE.split(str(text or ''))
    out = []
    for i, part in enumerate(parts):
        if i % 2:
            out.append('<br>' if part.startswith('<br') else part)
        elif part:
            out.append(html_mod.escape(html_mod.unescape(part)))
    return ''.join(out)


_SAFE_URL_SCHEMES = ('http://', 'https://', 'mailto:')


def _clean_phone(value):
    """Work phone: digits, spaces, +, (), -, . only; 32 chars max."""
    import re as _re
    return _re.sub(r'[^0-9+() .\-]', '', str(value or ''))[:32].strip()


_ROSTER_EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


# D78-1861: the ONE sentence that refuses a roster address, word for word the
# browser's own (index.html saveDirAdd), so the add form, a rename and an
# editor grant all say the same thing wherever the refusal is met.
ROSTER_EMAIL_REFUSAL = f'Use their @{ALLOWED_DOMAIN} address, for example first.last@{ALLOWED_DOMAIN}.'

# D78-1849 / D78-1850: a pasted link or picture that cannot be kept is REFUSED
# in these words, never quietly stored as empty behind a success.
LINKEDIN_REFUSAL = 'That is not a LinkedIn address. Paste the link from linkedin.com, or leave the box empty.'
PROFILE_IMAGE_REFUSAL = 'Only a photo uploaded to BriteSide can be used here.'


def _refused_input(raw, cleaned):
    """D78-1849 / D78-1850: True when something was sent (a non-empty value)
    and the cleaner kept nothing of it. An empty value is a deliberate clear
    and is never refused."""
    return cleaned == '' and raw is not None and str(raw).strip() != ''


def _valid_roster_email(email):
    """D78-369: one shape test for every route that writes a roster address.

    Only a real @brite.co address can ever sign in (the OAuth gate), so a
    roster row keyed on anything else can never be opened by the person it
    names. 'foo@', 'jane.typo@brite' and a rename to 'nonsense' all used to
    land in the roster and show up as a card nobody could claim. The BigQuery
    sync writes records directly and is not bound by this."""
    e = (email or '').strip().lower()
    return bool(_ROSTER_EMAIL_RE.match(e)) and e.endswith('@' + ALLOWED_DOMAIN)


def _clean_linkedin(value):
    """LinkedIn profile link: only a real linkedin.com HOST is kept (https
    forced, no port, no sign-in half before the host).

    D78-367: the old check split the string on '/' and read everything after
    the scheme as the host, so a link with no path at all carried its query
    or fragment into that reading and 'https://evil.example?x=.linkedin.com'
    ended the test with '.linkedin.com' and was kept. The directory card, the
    profile tile, the org tree and the hover card all open this one value, so
    the parse is done properly here, once."""
    from urllib.parse import urlsplit as _urlsplit
    v = str(value or '').strip()[:200]
    if not v:
        return ''
    if not v.lower().startswith(('http://', 'https://')):
        v = 'https://' + v
    v = v.replace('http://', 'https://', 1)
    try:
        parts = _urlsplit(v)
        host = (parts.hostname or '').lower()
        if parts.username or parts.password or parts.port:
            return ''
    except ValueError:
        return ''
    return v if host == 'linkedin.com' or host.endswith('.linkedin.com') else ''


def safe_url(url):
    """Attribute-safe URL for src/href interpolation.

    Returns the escaped URL when it uses an allowed scheme (http/https/mailto)
    or is root-relative ('/static/...'), otherwise ''. Blocks javascript:,
    data:, and any value trying to break out of the attribute with a quote.

    D78-368: '//host/x' and '/\\host/x' begin with a slash but are NOT
    root-relative - every browser resolves both to another origin - so a
    second slash or backslash in that position is refused here.

    D78-1866: a value that is not text (a list, a number, an object sent
    where a URL belongs) is no URL at all and answers '', the same as an
    empty one. It used to raise on .strip() and turn the whole newsletter
    render into a 500."""
    u = url.strip() if isinstance(url, str) else ''
    if not u:
        return ''
    low = u.lower()
    if low.startswith(_SAFE_URL_SCHEMES) or (u.startswith('/') and u[1:2] not in ('/', '\\')):
        return esc(u)
    return ''


def _photo_pos_y(value):
    """D78-1869 / D78-1873: an update photo's vertical focus, as the digits
    of a number from 0 to 100, for the email's object-position. The builder
    stores whole numbers; anything else (text that is not a number, a list,
    true/false, infinity) is the centre, and a number past either end is
    held to that end. Nothing a request carries reaches the style attribute
    except these digits."""
    if isinstance(value, bool):
        return '50'
    try:
        f = float(value)
    except (TypeError, ValueError):
        return '50'
    if f != f or f in (float('inf'), float('-inf')):
        return '50'
    f = min(100.0, max(0.0, f))
    return ('%.2f' % f).rstrip('0').rstrip('.')


def _clean_cover_focus(value):
    """A cover's position on a person's own profile: the one rule lives in
    backend/common.py since RC-A4, because a group and an event ask it too."""
    return clean_cover_focus(value)


def _clean_profile_image(value):
    """A photo or cover a person chooses for themselves on their own profile.

    D78-368: only media that came out of BriteSide's own pipeline is stored,
    the same rule the feed already applies to post media. A profile photo is
    read by the directory card, the profile header, the org tree, the hover
    card and the celebrations rail, so an outside URL stored here would send
    every teammate's browser to a third-party host dozens of times a page.
    Accepted: an upload in our media bucket (what /api/upload-media returns)
    and a first-party path under /static/ or /api/media/. The Google roster
    sync writes its own thumbnail straight to the record and never comes
    through here, so its avatars are untouched.

    D78-1862: "our media bucket" means BriteSide's own buckets
    (backend/common.own_storage_url), not any bucket on the storage host.
    D78-2009: a /static/ path counts only when it is a picture file
    (backend/common.static_art_url)."""
    u = value.strip() if isinstance(value, str) else ''
    if not u:
        return ''
    if (own_storage_url(u)
            or static_art_url(u) or u.startswith('/api/media/')):
        return safe_url(u)
    return ''


# SEC-2 (security.md B4): one limiter for every worker (backend/ratelimit.py).
# The memory layer is this worker's, under a lock; the shared layer is a
# Firestore counter per key and window, so a limit holds across both workers
# and every instance and survives a restart. The store is read at call time.
_LIMITER = _ratelimit.Limiter(lambda: firestore_client, log=lambda m: safe_print(m))
# The dev door's hold on the family limits of _write_limit_gate (POST
# /api/dev/limits): off lifts them, scale multiplies them. Never changed on a
# live server (the door is 404 there); the per-action limits of _rate_ok are
# never lifted, so the smoke still meets the hourly ones.
_FAMILY_DEV = {'off': False, 'scale': 1.0}


def _rate_ok(key, limit, window_s, shared=True):
    """The write limiter for abuse-prone actions (suggestions, disputes,
    feedback, Assembly gives, event photo opens: one key per person). Before
    SEC-2 it was a memory table per worker, so a limit of 6 was really 6 per
    worker per instance and reset at every restart. shared=False keeps a key
    on this worker alone: a key every visitor shares (the signed-out email
    art) would make one hot Firestore document."""
    return _LIMITER.allow(key, limit, window_s, shared=shared)


_as_bool = as_bool


def _as_bday_int(value):
    """Coerce a birthday month/day to a plain int, mapping null / '' / bad input
    to 0 (= unknown). Guards the birthdays endpoint against a TypeError when a
    None or string value would otherwise be compared to an int while sorting."""
    if value is None or value == '':
        return 0
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 0
    # Out-of-range month/day values are 'unknown', never stored as-is
    # (an audit entered 13/40 and it was accepted).
    return n if 0 <= n <= 31 else 0


_MONTH_LENGTHS = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]


def _impossible_day_error(month, day, what):
    """D78-763: a month and day are checked as a DATE, not as two ranges.
    Returns the sentence that refuses February 31 (what = 'birthday' or
    'anniversary'), or '' when the pair is fine. February allows 29, so a
    leap-day birthday stays legal; 0 on either side means "not set" and is
    never refused here. Checked only on WRITE: a legacy record holding an
    impossible date still reads back."""
    m = as_int(month, default=0)
    d = as_int(day, default=0)
    if not (1 <= m <= 12) or d <= 0:
        return ''
    most = _MONTH_LENGTHS[m - 1]
    if d <= most:
        return ''
    name = MONTH_NAMES.get(m, '')
    return (f"{name} has {most} days at most, so {name} {d} is not a date. "
            f"Check the {what} day and save again.")


class DataUnavailable(Exception):
    """Raised when a backing datastore read genuinely failed (as opposed to
    returning no rows), so callers can answer 503 instead of masking an outage
    as an empty result."""


def _validate_gcs_key(filename, allowed_prefixes):
    """Return filename when it sits under one of allowed_prefixes with no path
    traversal, else None. Stops a client from reading/deleting/publishing an
    arbitrary object (e.g. config/employees.json) via the draft endpoints."""
    if not filename or not isinstance(filename, str):
        return None
    if '..' in filename or filename.startswith('/'):
        return None
    if not any(filename.startswith(p) for p in allowed_prefixes):
        return None
    return filename


def _strip_code_fences(text):
    """Remove a leading ```json / ``` fence and a trailing ``` from model output
    so the JSON inside can be parsed."""
    t = (text or '').strip()
    if t.startswith('```'):
        t = t.split('\n', 1)[1] if '\n' in t else ''
        if t.rstrip().endswith('```'):
            t = t.rstrip()[:-3]
    return t.strip()


def safe_print(text):
    """Safe print for Unicode characters"""
    try:
        print(text)
    except UnicodeEncodeError:
        print(text.encode('ascii', 'replace').decode('ascii'))


def is_local_dev():
    """Dev auth bypass - OPT-IN only via DEV_AUTH_MODE=true. Never enabled just
    because OAuth env vars happen to be missing (that would fail open in prod)."""
    return DEV_AUTH_MODE


# Paths reachable without a signed-in session. '/' answers a signed-out caller
# only with the sign-in redirect, the access-off page or the preview page
# (_serve_app). D79-49: the /dev/ doors are the phone setup (the certificate,
# its iOS profile, the setup page and, STATIC-WALL, the picker's own install
# card), none of which can wait on a sign-in; each 404s off a dev server.
# STATIC-WALL (Required 2026-11-27: nothing opens for anyone not signed in with
# a BriteCo account): /sw.js and /offline are the
# app's own and left this set; the browser fetches the worker with the session.
_PUBLIC_EXACT = {'/', '/health', '/auth/login', '/auth/callback', '/auth/logout', '/dev/login', '/dev/phone',
                 '/dev/ca', '/dev/ca.mobileconfig', '/dev/phone-setup', '/dev/manifest.webmanifest'}

# STATIC-WALL: the places under /static/ where a file a request with no BriteCo
# session gets may sit; the files themselves are named one by one in
# _PUBLIC_STATIC_NAMES below. Each is what a sign-in or break page draws with,
# or what a person's own client fetches with no session; none names or shows a
# person, and nothing that does may ever be put in these places:
#   fonts/   the typeface of the sign-in, break and phone-setup pages, and of
#            the newsletter in mail clients;
#   icons/   the app's mark at install sizes (the home screen, the installer,
#            the dev picker's touch icon) and the share card every link
#            unfurler fetches (og:image);
#   email/ and briteco-logo-white.png   the newsletter's brand art, loaded by
#            mail clients and Gmail's image proxy;
#   brand/favicon-*.png   the tab's mark, which a browser or the OS may fetch
#            outside the page's own requests;
#   and the poses of the break pages a signed-out person can meet.
# Direct children only. Every other file (the install pictures, the demo
# photographs, the art, the badges, the code, the manifest) answers a signed-
# out fetch 401 with no body and a signed-out navigation the sign-in, like
# every other page of the app.
_PUBLIC_STATIC_DIRS = ('/static/fonts/', '/static/icons/', '/static/email/')
_PUBLIC_STATIC_FILES = frozenset(('/static/briteco-logo-white.png', '/static/brand/favicon-16.png',
                                  '/static/brand/favicon-32.png', '/static/brand/favicon-48.png'))
# The break pages a person with no session can be shown (the sign-in doors'
# own, a page or file that is not there, a fault): their poses are public.
SIGNED_OUT_BREAK_KINDS = ('signin-failed', 'wrong-account', 'not-workspace', 'access-off', 'page-missing', 'server')
# STATIC-WALL (the security review of 2026-11-28, finding 4): the public files
# by name, every one of them; the places above only narrow it. A file put into
# a public folder later answers a request with no session 401, like every
# other file, until security has seen it and it is named here, and the smoke
# suite's live-mode walk fails while a file of a public place is missing from
# this list or a name on it is no file (B1.12 rule 54 names the same 32).
_PUBLIC_STATIC_NAMES = frozenset((
    '/static/fonts/Gilroy-Regular.otf', '/static/fonts/Gilroy-Semibold.otf',
    '/static/icons/apple-touch-icon.png', '/static/icons/icon-192.png', '/static/icons/icon-512.png',
    '/static/icons/icon-maskable-512.png', '/static/icons/share-card.png',
    '/static/email/confetti-birthdays.gif', '/static/email/confetti-birthdays.png', '/static/email/house-3d-440.png',
    '/static/email/house-3d-448.png', '/static/email/house-3d-dark-440.png', '/static/email/icon-anniversaries.gif',
    '/static/email/icon-anniversaries.png', '/static/email/icon-game.gif', '/static/email/icon-game.png',
    '/static/email/icon-punchline.gif', '/static/email/icon-punchline.png', '/static/email/wordmark-dark.png',
    '/static/email/wordmark-ink-navy.png', '/static/email/wordmark-ink-white.png', '/static/email/wordmark-light.png',
    '/static/briteco-logo-white.png', '/static/brand/favicon-16.png', '/static/brand/favicon-32.png',
    '/static/brand/favicon-48.png',
    '/static/mascot/cool.png', '/static/mascot/sad.png', '/static/mascot/think.png',
    '/static/mascot/cut/cool.webp', '/static/mascot/cut/sad.webp', '/static/mascot/cut/think.webp',
))


def _signed_out_pose_files():
    """STATIC-WALL: every address _breakpage._pose_art can name for the poses
    of SIGNED_OUT_BREAK_KINDS: the master in each art format and its 512px
    cut (ART-HD). Read when asked, so a pose dropped in needs no restart."""
    poses = {(_breakpage.KINDS.get(k) or {}).get('pose') for k in SIGNED_OUT_BREAK_KINDS} - {None, ''}
    out = set()
    for pose in poses:
        out.add('/static/mascot/cut/%s.webp' % pose)
        for ext, _mime in _MASCOT_ART_EXTS:
            out.add('/static/mascot/%s.%s' % (pose, ext))
    return out


def _public_static_place(path):
    """STATIC-WALL: whether a /static/ address sits where a public file may: a
    direct child of a public folder, one of the public files, or a pose the
    signed-out break pages can name. An address its normal form would change
    (a '..', a '.', a doubled slash) or that holds a backslash never does:
    send_from_directory serves 'fonts/../screenshots/x.png' from inside the
    folder, so the judgement is made on the address exactly as written."""
    if not path.startswith('/static/') or '\\' in path or posixpath.normpath(path) != path:
        return False
    if path in _PUBLIC_STATIC_FILES:
        return True
    for d in _PUBLIC_STATIC_DIRS:
        if path.startswith(d) and len(path) > len(d) and '/' not in path[len(d):]:
            return True
    return path.startswith('/static/mascot/') and path in _signed_out_pose_files()


def _public_static(path):
    """STATIC-WALL: whether a /static/ address is one a request with no
    session may fetch: a name _PUBLIC_STATIC_NAMES pins (finding 4 of the
    security review: never a whole folder) that also sits in a public place."""
    return path in _PUBLIC_STATIC_NAMES and _public_static_place(path)


# STATIC-WALL: the file doors. Signed out, a fetch of one that is not public
# answers 401 with no body; a person's navigation to one is sent to sign in.
_FILE_EXACT = ('/sw.js',)
_FILE_PREFIXES = ('/static/', '/templates/')
SIGNED_OUT_FILE_CACHE = 'no-store'


def _file_path(path):
    return path in _FILE_EXACT or path.startswith(_FILE_PREFIXES)


def _signed_out_file():
    """STATIC-WALL: a file of the app refused to a request with no session: a
    bare 401, never cached, the way a missing file is a bare 404 (D79-52)."""
    resp = Response(status=401)
    resp.headers['Cache-Control'] = SIGNED_OUT_FILE_CACHE
    return resp


# STATIC-WALL: a person's own calendar link (B1.7b). The shared
# CALENDAR_FEED_KEY no longer opens the feed: /api/calendar/feed-url hands a
# signed-in person /api/calendar.ics?u=<their address>&key=<their key>, the
# key an HMAC-SHA256 under the server's secret of CALENDAR_FEED_KEY, the
# address and the person's latest sign-out moment. So a link names one
# person, opens only while that person is on the roster and active (or an
# env-list editor), ends with every act that ends their sessions (Sign out
# everywhere, a removal, a turn-off or a turn-back-on: the security review of
# 2026-11-28, finding 1), and dies for everyone when either secret changes.
CALENDAR_FEED_SCHEME = 'briteside-calendar-feed-1'
CALENDAR_FEED_ADDRESS_MAX = 254


def calendar_feed_epoch(email):
    """STATIC-WALL (finding 1): the latest moment that ended this person's
    sessions, as epoch seconds, or 0.0 when none did: the stamps
    _session_refusal reads, by its rules. Their Sign out everywhere
    (session_cuts) counts for everyone; the roster's own stamp (a turn-off or
    a turn-back-on) and a removal's tombstone count for all but an env-list
    editor, whose sessions no roster action ends (SEC1-M12), so none ends
    their link either. Read from the roster cache, never one read a request."""
    email = (email or '').strip().lower() if isinstance(email, str) else ''
    if not email:
        return 0.0
    stamps = [_cut_by_email().get(email)]
    if email not in EDITOR_EMAILS:
        stamps.append(_stamp_of(_roster_by_email().get(email)))
        stamps.append(_stamp_of(_tomb_by_email().get(email), 'at'))
    stamps = [float(v) for v in stamps if v is not None]
    return max(stamps) if stamps else 0.0


def calendar_feed_token(email):
    """STATIC-WALL: the key of this address's own calendar link, or '' when
    subscriptions are off (CALENDAR_FEED_KEY unset) or there is no address.
    It folds in calendar_feed_epoch, so each new sign-out moment is a new key."""
    feed_key = os.environ.get('CALENDAR_FEED_KEY') or ''
    email = (email or '').strip().lower() if isinstance(email, str) else ''
    if not feed_key or not email or len(email) > CALENDAR_FEED_ADDRESS_MAX:
        return ''
    secret = app.secret_key if isinstance(app.secret_key, bytes) else str(app.secret_key or '').encode('utf-8')
    msg = ('%s\n%s\n%s\n%.3f' % (CALENDAR_FEED_SCHEME, feed_key, email, calendar_feed_epoch(email))).encode('utf-8')
    return base64.urlsafe_b64encode(hmac.new(secret, msg, hashlib.sha256).digest()).decode('ascii').rstrip('=')


def calendar_feed_url(email):
    """STATIC-WALL: the person's own subscription address, or '' when off."""
    token = calendar_feed_token(email)
    if not token:
        return ''
    return '%s/api/calendar.ics?u=%s&key=%s' % (request.host_url.rstrip('/'), quote((email or '').strip().lower(), safe='@'), token)


def _calendar_feed_admits():
    """STATIC-WALL: a calendar app's fetch of a person's own link, admitted
    with no session only when (the security review of 2026-11-28, finding 1)
    its address is a BriteCo address (ALLOWED_DOMAIN, the sign-in's own test);
    it is an env-list editor or holds an active roster record, so a person
    turned off, removed or never on the roster is refused, and so is everyone
    while the roster cannot be read (a bearer link fails closed; a calendar
    app just asks again later); and its key is that address's key for the
    person's latest sign-out moment (calendar_feed_token). Anything else
    meets the session gate."""
    addr = (request.args.get('u') or '').strip().lower()
    key = request.args.get('key') or ''
    if not addr or not key or len(addr) > CALENDAR_FEED_ADDRESS_MAX or not addr.endswith('@' + ALLOWED_DOMAIN):
        return False
    if addr not in EDITOR_EMAILS:
        emp = _roster_by_email().get(addr)
        if not emp or emp.get('active') is False:
            return False
    want = calendar_feed_token(addr)
    return bool(want) and secrets.compare_digest(key.encode('utf-8'), want.encode('utf-8'))


def _api_error(code, message):
    return jsonify({'success': False, 'error': message}), code


def _preview_path(path):
    """D79-51: the addresses a pasted link can name: the app's page and any
    address nobody is signed in to. Never a file, the API, /health, the
    worker or a sign-in door, each of which an unfurler must get as itself
    (its picture most of all; STATIC-WALL: a file that is not public, a 401)."""
    if path in ('/', '/entry'):
        return True
    return not (path in _PUBLIC_EXACT or _file_path(path) or path.startswith(('/api/', '/email-art/')))


def _wants_page():
    """D79-52: a navigation, which gets the designed break page: the browser
    says so (Sec-Fetch-Mode: navigate) or its Accept prefers text/html. A
    missing picture, script or data read is anything else, and keeps a plain
    answer with no body, so a broken <img> costs nothing."""
    if (request.headers.get('Sec-Fetch-Mode') or '').lower() == 'navigate':
        return True
    accept = (request.headers.get('Accept') or '').lower()
    if 'text/html' not in accept:
        return False
    for part in accept.split(','):
        bits = part.strip().split(';')
        if bits[0].strip() in ('text/html', 'application/xhtml+xml'):
            return not any(b.strip() in ('q=0', 'q=0.0') for b in bits[1:])
        if bits[0].strip() in ('application/json', 'image/*', 'text/css', 'application/javascript', 'text/javascript'):
            return False   # a data or asset read that happens to list html lower down
    return True


@app.errorhandler(400)
def _h400(e):
    if request.path.startswith('/api/'):
        return _api_error(400, 'Bad request')
    # D79-52: a page a browser could not even ask for properly is told so in
    # the family's words (the server kind: nothing the person did wrong).
    return _breakpage.render('server', 400) if _wants_page() else e


@app.errorhandler(404)
def _h404(e):
    if request.path.startswith('/api/'):
        return _api_error(404, 'Not found')
    # D79-52: an address the server does not know answers with the designed
    # break page when a person navigated to it; a missing file asked for by a
    # page (an <img>, a script) gets a 404 with no body at all.
    return _breakpage.render('page-missing', 404) if _wants_page() else Response(status=404)


@app.errorhandler(405)
def _h405(e):
    if request.path.startswith('/api/'):
        return _api_error(405, 'Method not allowed')
    return _breakpage.render('page-missing', 405) if _wants_page() else e   # D79-52


@app.errorhandler(413)
def _h413(e):
    # D78-114: one number everywhere - the body ceiling, this sentence and the
    # video cap the composer promises all say 50 MB.
    if not request.path.startswith('/api/'):
        return e
    # D78-2995: a JSON body cut off at its own cap says so, not the upload's 50 MB
    if (request.max_content_length or 0) < app.config['MAX_CONTENT_LENGTH']:
        return _api_error(413, JSON_TOO_LARGE)
    return _api_error(413, 'That request is too large (50 MB max)')


@app.errorhandler(415)
def _h415(e):
    return _api_error(415, 'Send JSON (Content-Type: application/json)') if request.path.startswith('/api/') else e


@app.errorhandler(Exception)
def _h500(e):
    # API callers get a JSON envelope, never a traceback page (the Werkzeug
    # debugger page leaks source and paths to anyone on the network).
    if isinstance(e, HTTPException):
        return e
    safe_print(f"[API] Unhandled error on {request.path}: {e!r}")
    if request.path.startswith('/api/'):
        return _api_error(500, 'Something went wrong on our side. The team has the details.')
    # D79-52: a page that broke answers with the family's server page (Try
    # again, then Open BriteSide); a file read keeps the one plain line.
    return _breakpage.render('server', 500) if _wants_page() else ('Something went wrong.', 500)


_WRITE_METHODS = ('POST', 'PUT', 'PATCH', 'DELETE')
# D78-2993: the doors another site may legitimately post to: the scheduler's
# jobs (their secret) and Drive's change notices (their channel token, the
# exact path in _origin_gate). SEC1-A2: the local dev doors are NOT open. On
# Dove's own dev server any page opened there runs from that machine, so a
# cross-site snapshot now and restore later would roll its store back
# silently; their real callers (the app's own pages, same-origin, on the
# LAN https door too, and every tool, which sends no browser header) pass
# the gate as they are.
_ORIGIN_OPEN = ('/api/jobs/',)
ORIGIN_REFUSED = 'That change did not come from BriteSide, so it was not made.'


def _netloc(value):
    """host[:port], lower case, the scheme's default port dropped."""
    v = (value or '').strip().lower()
    for d in (':443', ':80'):
        if v.endswith(d):
            return v[:-len(d)]
    return v


def _dev_own_host(host):
    """REL-HOST: whether a Host names this computer: localhost or a loopback
    address, and while phone testing is on (DEV_LAN) a private address or a
    .local name too."""
    import ipaddress
    host = host.strip().lower()
    name = host[1:].partition(']')[0] if host.startswith('[') else host.partition(':')[0]
    if name == 'localhost' or (DEV_LAN and name.endswith('.local')):
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False
    return ip.is_loopback or (DEV_LAN and ip.is_private)


@app.before_request
def _dev_host_gate():
    """REL-HOST (REL-DEV's security review, 2026-11-28): a dev server hands this
    computer a seat with no sign-in, so it answers only to this computer's own
    names. A page on another site that points its own name at 127.0.0.1 (DNS
    rebinding) is BriteSide's own origin to the browser, and behind a tunnel or
    a proxy on this computer every caller is 127.0.0.1: both name another host.
    The first gate of all, before any file, page or write. It reads the Host the
    caller sent (ProxyFix keeps it; request.host is X-Forwarded-Host when one is
    sent, which the page itself can write) and X-Forwarded-Host as well. A live
    server never runs it."""
    if not DEV_AUTH_MODE:
        return
    sent = (request.environ.get('werkzeug.proxy_fix.orig') or request.environ).get('HTTP_HOST')
    for value in (sent, request.headers.get('X-Forwarded-Host')):
        if value and not all(_dev_own_host(part) for part in value.split(',')):
            return Response('This local copy of BriteSide answers at http://localhost only.', status=403,
                            mimetype='text/plain', headers={'Cache-Control': 'no-store'})


@app.before_request
def _origin_gate():
    """D78-2993 (SEC-1, security.md D1 and C5): a write to the API is refused
    when the browser says it came from another site. Sec-Fetch-Site is the
    browser's own word (a page cannot set it); same-site is refused too,
    because a sibling site on the same domain counts as same-site. A browser
    too old to send it is held to its Origin, which must name this host.
    A caller with neither (a script, the smoke suite, a server) is no
    browser, so no other site can be riding a person's cookie. Headers only,
    so it costs nothing and runs before anything reads the body.
    SEC1-A2: the /api/dev/ doors are under it like every other write (a
    cross-site snapshot or restore of the dev store is refused 403); only
    /api/jobs/ and the exact /api/drive/notify are exempt."""
    if request.method not in _WRITE_METHODS or not request.path.startswith('/api/'):
        return
    if request.path.startswith(_ORIGIN_OPEN) or request.path == '/api/drive/notify':
        return
    site = (request.headers.get('Sec-Fetch-Site') or '').strip().lower()
    if site in ('cross-site', 'same-site'):
        return _api_error(403, ORIGIN_REFUSED)
    if site in ('same-origin', 'none'):
        return
    origin = request.headers.get('Origin')
    if origin is None:
        return
    if origin.strip().lower() == 'null' or _netloc(urlsplit(origin).netloc) != _netloc(request.host):
        return _api_error(403, ORIGIN_REFUSED)


@app.before_request
def _auth_gate():
    """Global authentication + authorization gate for every request.

    - Public: '/' (which answers a signed-out caller only with the sign-in,
      the access-off page or the preview page), /health, the OAuth routes, and
      STATIC-WALL's public files alone (_public_static: the 32 names of
      _PUBLIC_STATIC_NAMES, what the sign-in and break pages draw with, the
      installer's and the link preview's pictures, the newsletter's brand
      art). /email-art/* is public (D79-10): the
      newsletter's moving art is fetched by mail clients and Gmail's image
      proxy, which carry no session. Nothing public names or shows a person.
    - Signed out, every other file (/static/*, /sw.js, /templates/*) answers
      a fetch 401 with no body and a person's navigation the sign-in.
    - /api/calendar.ics with a person's own link (STATIC-WALL,
      _calendar_feed_admits): the calendar app that person subscribed, while
      they are on the roster and active (or an env-list editor) and until the
      next act that ends their sessions.
    - '/api/jobs/*': machine endpoints that authenticate via the X-Job-Secret
      header inside the handler - allowed past the session gate here.
    - Contributor endpoints (/api/submit*, /api/me*): any signed-in @brite.co user.
    - Everything else under /api/: newsletter-team (editor) only.
    - Any other page (e.g. /templates/*): requires a signed-in session.

    Dev mode (DEV_AUTH_MODE=true) bypasses OAuth only: get_current_user()
    supplies the stand-in (or switched) identity and every role check below
    runs exactly as in production, so the local role switcher truly enforces
    contributor vs editor rights (audit finding: the old full bypass let the
    Contributor test identity edit the roster).
    """
    path = request.path
    # D79-51: a link unfurler (Slack, Messenger, iMessage, X, LinkedIn,
    # Discord, Telegram, WhatsApp, Teams, Google Chat, BriteSide's own link
    # cards) is never a person: on the app's page, or an address nobody is
    # signed in to, it gets the public preview page, which carries the title,
    # picture and description and nothing a signed-out reader could not see,
    # whatever session rides along (a local server hands every loopback
    # request the stand-in identity). Files, /health, the worker and the
    # sign-in doors answer it as themselves, so its picture fetch gets the picture.
    if _preview_path(path) and _breakpage.is_preview_agent(request):
        return _breakpage.preview()
    # STATIC-WALL: of /static/, only the public files (_public_static); D79-10: the newsletter's moving art
    if path in _PUBLIC_EXACT or _public_static(path) or path.startswith('/email-art/'):
        return
    if path.startswith('/api/jobs/'):
        return  # authenticated by X-Job-Secret in the handler
    if is_local_dev() and path in ('/api/dev/switch-user', '/api/dev/snapshot', '/api/dev/restore', '/api/dev/sanity'):
        return  # dev-only endpoints (each 404s in prod and off this machine, the private LAN only with DEV_LAN, REL-DEV; restore off this machine, D78-952)
    if path.startswith('/api/dev/') and not is_local_dev():
        # D78-2998 (SEC-1, security.md G2): on a live server the dev doors do
        # not exist for anyone, signed in or not (a 401 used to admit them).
        return _api_error(404, 'Not found')
    # D79-13: Google Drive's change notifications carry no session; the
    # route checks the channel token it was given (X-Goog-Channel-Token).
    if path == '/api/drive/notify':
        return
    # D36-09: the ICS feed may be fetched by calendar servers (Google
    # subscribing). STATIC-WALL: only with a person's own link (a BriteCo
    # address on the roster and active, or an env-list editor, with that
    # address's key for their latest sign-out moment); the shared
    # CALENDAR_FEED_KEY alone opens nothing. Anything else stays signed-in.
    if path == '/api/calendar.ics' and _calendar_feed_admits():
        return

    user = get_current_user()
    if not user:
        off = session_refusal_kind()
        if path.startswith('/api/'):
            # SEC-3: a turned-off person's 401 carries the reason and the
            # access-off page's own title, so the app says that instead of
            # "You are signed out" (index.html api(), BRK 'access-off').
            if off:
                return jsonify({'success': False, 'error': _breakpage.KINDS[off]['t'], 'reason': off}), 401
            return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
        # STATIC-WALL: a file of the app (every /static/ file not public, the
        # worker, a template) is no page: fetched with no session it is a bare
        # 401, whoever asks (an <img>, a script, a link unfurler, curl); a
        # person who navigates to one is sent to sign in below like any page.
        if _file_path(path) and not _wants_page():
            return _signed_out_file()
        if off and not _breakpage.is_preview_fetch(request):
            return _breakpage.render(off, 403)
        # D79-51: any other signed-out fetch that is not a person's navigation
        # (an unfurler the list does not name) gets the preview page too; a
        # person's browser is redirected to sign in exactly as before.
        if _breakpage.is_preview_fetch(request):
            return _breakpage.preview()
        return redirect('/dev/login' if DEV_AUTH_MODE else '/auth/login')
    _carry_session()   # SIGNOUT-RACE: the 7-day idle clock

    if path.startswith('/api/'):
        # Contributor-accessible surface: any signed-in @brite.co user.
        # (upload-media is shared so contributors can attach files to
        # submissions and feed posts; og-preview powers feed link cards and is
        # SSRF-guarded by _safe_fetch; /api/feed/* and /api/directory do their
        # own editor checks internally where needed.)
        if (path == '/api/me' or path.startswith('/api/me/')
                # D84-B1-PRIVACY: a person answers the ask about a photo of them, and a poster leaves a held photo
                # out; each route checks that the record is the caller's own (backend/faces.py)
                or path.startswith('/api/face-asks/') or path.startswith('/api/face-holds/')
                or path.startswith('/api/submit') or path == '/api/upload-media'
                or path.startswith('/api/feed/') or path == '/api/directory'
                or path == '/api/suggestions'
                or path == '/api/featured'
                or path == '/api/integrations'
                or path == '/api/integrations/clickup/task'
                or path == '/api/integrations/assembly/give'
                or path == '/api/integrations/drive/files'
                # D79-13: event photo folders. Every route walls itself like
                # the event's corner; the /api/drive/ desk routes check the
                # platform-admin or true-admin hat themselves, so a granted
                # admin who is not an editor is not locked out.
                or path.startswith('/api/photo-uploads/') or path.startswith('/api/event-photos/')
                or path.startswith('/api/drive/')
                or path == '/api/groups' or path.startswith('/api/groups/')
                or path == '/api/events' or path.startswith('/api/events/')
                or path == '/api/reminders' or path.startswith('/api/reminders/')
                or path == '/api/calendar' or path == '/api/calendar.ics'
                or path == '/api/calendar/feed-url'
                or path == '/api/holidays' or path == '/api/holidays/countries'   # D79-18
                or path == '/api/milestones' or path.startswith('/api/milestones/')
                or path == '/api/onboarding' or path.startswith('/api/onboarding/')
                # D79-44: the desk's routes check admin rights themselves,
                # because the leader a question is asked of answers it here
                or path.startswith('/api/desk/')
                or path.startswith('/api/media/')
                # platform administration: these check platform-admin (editor
                # OR leader) themselves - the blanket editor gate must not
                # lock leaders out (D5)
                or path == '/api/admin/platform' or path == '/api/admin/roles'
                or path == '/api/admin/media/dedupe'
                # the audit trail scopes itself: platform admins see all,
                # group admins their groups, everyone else 403 (QA-D-01)
                or path == '/api/admin/audit'
                # R2-05 (Dylanne, 2026-09-01): the newsletter archive is for
                # everyone - a published issue is by definition all-staff
                # content, and render-email is a pure function of its input
                # (no writes, no data of its own). delete-published stays
                # editor-only.
                or path == '/api/list-published' or path == '/api/load-published'
                or path == '/api/render-email'
                # D79-04: the live engine's one question per beat; it filters
                # what it answers by the caller's own role
                or path == '/api/live/pulse'):
            return
        # Editor-only for everything else (roster, AI, render, send, drafts, ...).
        if not is_editor(user):
            return jsonify({'success': False, 'error': 'Only editors can do this.'}), 403


# D78-2995 (SEC-1, security.md entry 7): the JSON body caps. A JSON write is
# read only after _auth_gate has admitted its caller (this gate is registered
# after it), so a signed-out flood never gets a byte parsed. Each cap holds
# the body's declared length AND the stream: a body with no length (chunked,
# which gunicorn passes on) is read to one byte past its cap and refused 413
# when it gets there, never cut off and handed on as a shorter body.
# Uploads are multipart and keep MAX_CONTENT_LENGTH.
JSON_BODY_MAX = 1024 * 1024                # 1 MB: every JSON write a person makes
JSON_BODY_MAX_NEWSLETTER = 8 * 1024 * 1024 # an issue's whole HTML, drafted, rendered or sent
JSON_BODY_MAX_MACHINE = 64 * 1024          # the scheduler's jobs and Drive's notices: their bodies are empty
_NEWSLETTER_JSON = {'/api/save-draft', '/api/publish-draft', '/api/render-email',
                    '/api/send-newsletter', '/api/send-to-slack'}
JSON_TOO_LARGE = 'That is too much to send at once. Shorten it and try again.'


def _json_cap(path):
    if path.startswith('/api/dev/'):
        return None   # the local store's own restore carries the whole store
    # SEC-1: the two doors _auth_gate passes unsigned (their secret or channel
    # token is checked in the handler) read at most 64 KB before that check.
    if path.startswith('/api/jobs/') or path.rstrip('/') == '/api/drive/notify':
        return JSON_BODY_MAX_MACHINE
    return JSON_BODY_MAX_NEWSLETTER if path in _NEWSLETTER_JSON else JSON_BODY_MAX


@app.before_request
def _json_shape_gate():
    """API JSON bodies must be objects. Arrays / scalars used to reach
    handlers and explode as 500s."""
    # D78-1901: DELETE carries a body too (the newsletter queue's removal
    # reason), so the gate screens it with the other body-bearing methods.
    if request.path.startswith('/api/') and request.method in _WRITE_METHODS and request.is_json:
        cap = _json_cap(request.path)
        if cap is not None:
            if (request.content_length or 0) > cap:
                return _api_error(413, JSON_TOO_LARGE)
            if request.content_length is None:
                # D78-2995: a body with no declared length is read to one byte
                # past its cap, at most, and refused when it gets there.
                request.max_content_length = cap + 1
                try:
                    over = len(request.get_data(cache=True)) > cap
                except RequestEntityTooLarge:
                    over = True
                if over:
                    return _api_error(413, JSON_TOO_LARGE)
            else:
                request.max_content_length = cap
        body = request.get_json(silent=True)
        if body is not None and not isinstance(body, dict):
            return _api_error(400, 'Request body must be a JSON object')


# D79-02: maintenance mode. While it is on (the Administration desk's
# Maintenance section, platform_settings/main.maintenance), BriteSide is for
# true admins only: everyone else's API reads and writes answer this envelope,
# which the app reads as the maintenance state (the strip, the break, the
# saved copy). What stays open: /api/me (the app learns who is signed in),
# /api/live/pulse (the beat that notices the mode ending) and /api/dev/* (the
# local test doors); every page, /static/*, /sw.js, /health and /offline are
# not under /api/, so maintenance never closes them and the app still loads
# and says so (each still needs the session _auth_gate asks for, STATIC-WALL).
_MAINTENANCE_LINE = 'BriteSide is getting an update.'
# SEC-3: Sign out everywhere is a security act (a lost phone), so maintenance
# never stands between a person and it.
_MAINTENANCE_OPEN = ('/api/me', '/api/live/pulse', '/api/me/sign-out-everywhere')


def _maintenance_refusal(m):
    resp = jsonify({'success': False, 'error': _MAINTENANCE_LINE,
                    'maintenance': {'until': m.get('until'), 'note': m.get('note') or ''}})
    resp.status_code = 503
    retry = 300
    if m.get('until'):
        try:
            left = (datetime.fromisoformat(m['until']) - datetime.now(CHICAGO_TZ)).total_seconds()
            retry = max(1, int(left)) if left > 0 else 300
        except Exception:
            retry = 300
    resp.headers['Retry-After'] = str(retry)
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.before_request
def _maintenance_gate():
    """D79-02: runs after _auth_gate (a signed-out caller is told to sign in
    first). The settings read behind maintenance_state() is cached for ten
    seconds per worker, so the gate costs no store read on most requests."""
    path = request.path
    # MEDIA-WALL: a stored photo, video or face keeps opening for a signed-in seat while BriteSide is paused (a page the
    # device saved still draws its pictures, as it did when they came straight from the bucket)
    if not path.startswith('/api/') or path in _MAINTENANCE_OPEN or path.startswith('/api/dev/') or path.startswith('/api/media/file/'):
        return
    m = groups_mod.maintenance_state()
    if not m.get('on'):
        return
    user = get_current_user()
    if user and groups_mod.is_true_admin(user):
        return
    return _maintenance_refusal(m)


@app.before_request
def _write_limit_gate():
    """SEC-2 (security.md B4 and B5, B1.12 rule 24): a person's writes are
    counted by family (backend/ratelimit.py FAMILIES): posts and comments 30
    a minute (with the nudges, reminders, reports and questions that notify
    someone); chat messages 60 a minute; uploads 20 a minute and 200 MB a
    Chicago day of the media bucket; reactions 120 a minute; link previews 30
    a minute; any other change 300 a minute. Reads are not counted here (the
    edge's job); the dev doors, the jobs, Drive's notices and the relayed
    pieces of an event photo are not counted at all. Registered after
    _auth_gate and _maintenance_gate, so a signed-out caller was already
    answered 401 and nothing is counted for him. A refusal is the house
    envelope with the family's sentence (the app shows it like any other
    error) and a Retry-After; one log line a person, family and window names
    them and their address (client_addr, the right hop of X-Forwarded-For,
    never the dev checks). A file body that does not declare its length is
    refused 411 before anything is read (the daily bytes count by it)."""
    if _ratelimit.length_required(request.method, request.path) and request.content_length is None:
        return jsonify({'success': False, 'error': UPLOAD_LENGTH_REFUSAL, 'limited': 'upload-bytes'}), 411
    fams = _ratelimit.families_of(request.method, request.path)
    if not fams or _FAMILY_DEV['off']:
        return
    email = ((get_current_user() or {}).get('email') or '').strip().lower()
    if not email:
        return
    for fam in fams:
        limit, window, shared, sentence = _ratelimit.FAMILIES[fam]
        limit = max(1, int(round(limit * _FAMILY_DEV['scale'])))
        cost = max(1, int(request.content_length or 0)) if fam == 'upload-bytes' else 1
        key = '%s:%s' % (fam, email)
        verdict = _LIMITER.check(key, limit, window, cost=cost, shared=shared)
        if not verdict.ok:
            if _LIMITER.first_refusal(key, window):
                safe_print(f"[LIMIT] {fam} refused for {email} from {_ratelimit.client_addr(request)} on {request.method} {request.path}"
                           " (further refusals in this window are not logged)")
            resp = jsonify({'success': False, 'error': sentence, 'limited': fam})
            resp.status_code = 429
            resp.headers['Retry-After'] = str(verdict.retry_after)
            return resp
        if fam == 'upload-bytes':
            _req_g.limit_refund = verdict.token


# SEC-2: a file body sent with no declared length (Transfer-Encoding: chunked).
UPLOAD_LENGTH_REFUSAL = 'This upload did not say how large it is, so it was not sent. Try again.'


@app.after_request
def _write_limit_refund(resp):
    """SEC-2: the daily bytes count only what BriteSide keeps. An upload the
    server then refused (too large, not a picture, storage down, any answer
    that is not a 2xx) gives its bytes back, in both layers."""
    token = _req_g.pop('limit_refund', None)
    if token and not (200 <= resp.status_code < 300):
        _LIMITER.refund(token)
    return resp


# Bodies below this size are not worth a compression pass (D78-364).
_GZIP_MIN_BYTES = 1024
_GZIP_TYPES = ('text/html', 'text/css', 'text/plain', 'text/calendar',
               'application/json', 'application/javascript', 'image/svg+xml')


@app.after_request
def _gzip_response(resp):
    """D78-364: compress text answers when the browser asked for it. The app
    shell alone is 1.86 MB of markup and script that squeezes to roughly an
    eighth of that, which on a phone away from the office is the difference
    between an app and a wait. Files served by send_file/send_from_directory
    stream straight through (direct_passthrough) and are left alone, and a
    304 has no body to compress. Never fails a response: a compression error
    returns the response exactly as it was."""
    try:
        if resp.direct_passthrough or resp.status_code in (204, 304) or resp.headers.get('Content-Encoding'):
            return resp
        if 'gzip' not in (request.headers.get('Accept-Encoding') or '').lower():
            return resp
        if (resp.headers.get('Content-Type') or '').split(';')[0].strip().lower() not in _GZIP_TYPES:
            return resp
        body = resp.get_data()
        if len(body) < _GZIP_MIN_BYTES:
            return resp
        resp.set_data(gzip.compress(body, 6))
        resp.headers['Content-Encoding'] = 'gzip'
        resp.headers['Content-Length'] = str(len(resp.get_data()))
        resp.vary.add('Accept-Encoding')
    except Exception as exc:
        safe_print(f"[APP] gzip skipped on {request.path}: {exc!r}")
    return resp


@app.after_request
def _live_after(resp):
    """D79-04: move the live stamps this request earned (backend/live.py):
    the families a successful write's path names, plus every stamp the
    handler asked for (a notification, a chat write, a read marker, a
    draft), in one batch of small writes after the data itself is written.
    Best effort: a stamp never fails the answer or holds it past its 2
    second deadline, and the response goes back exactly as it was."""
    try:
        live_mod.finish(request.method, request.path, resp.status_code)
    except Exception as exc:
        safe_print(f"[LIVE] stamps skipped on {request.path}: {exc!r}")
    return resp


# D78-2994 (SEC-1, security.md D3): the browser's own walls, on every answer
# (pages, the API, files, /health and every break page). A route that set one
# of these itself keeps its own. Camera, microphone and location are never
# used (a photo is picked through the file chooser, which these do not
# govern), so no page and no frame may ask for them. HSTS goes only on a
# secure request of a live server: the local server serves plain http to
# phones on the Wi-Fi, and HSTS would lock that address out.
SECURITY_HEADERS = (
    ('X-Content-Type-Options', 'nosniff'),
    ('X-Frame-Options', 'SAMEORIGIN'),   # the app's own preview frames are same-origin
    ('Referrer-Policy', 'strict-origin-when-cross-origin'),
    ('Permissions-Policy', 'camera=(), microphone=(), geolocation=(), payment=(), usb=()'),
    ('Cross-Origin-Opener-Policy', 'same-origin-allow-popups'),
)
HSTS_VALUE = 'max-age=31536000'

# SEC-2 (security.md E3): the Content-Security-Policy in two steps. ENFORCED
# now, the directives no page of BriteSide needs to break: no plugin
# object, no <base> pointing elsewhere, no form posting off the site, and no
# other site framing it (the newsletter preview and the issue view are the
# app's own same-origin frames). REPORT-ONLY, the full policy the app is
# measured against before it is enforced: scripts from the app and the
# BritePulse SDK only (inline handlers and universal search's new Function
# still allowed: the 748 inline onclick move to delegated events first),
# data sent only to the app, BritePulse and Drive's upload sessions (event
# photos sent straight to Drive), pictures and video from any
# https address (link cards, Tenor, YouTube stills, the bucket, Google's
# photos). No report address: a public route is one more flood target, so
# the violations are read in the browser's console (qa.py, uicheck).
BRITEPULSE_ORIGIN = 'https://britepulse-api-29820647719.us-central1.run.app'   # index.html's <script src> of sdk.js
CSP_ENFORCED = "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'self'"


def _csp_report_only():
    # Event photos sent straight to Google Drive PUT to the upload session
    # Drive opened for them (backend/drive.py UPLOAD_API).
    connect = "'self' " + BRITEPULSE_ORIGIN + ' https://www.googleapis.com'
    lan_port = _lan_https_port()
    if lan_port:
        # The More page's trust probe asks the dev server's secure door on its
        # own port (D79-49); a live server has no such door.
        connect += ' https://*:%d' % int(lan_port)
    return ("default-src 'self'; "
            "script-src 'self' 'unsafe-inline' 'unsafe-eval' " + BRITEPULSE_ORIGIN + "; "
            "style-src 'self' 'unsafe-inline' " + BRITEPULSE_ORIGIN + "; "
            "img-src 'self' data: blob: https:; media-src 'self' blob: https:; font-src 'self' data:; "
            "connect-src " + connect + "; frame-src 'self' " + BRITEPULSE_ORIGIN + "; "
            "worker-src 'self'; manifest-src 'self'; " + CSP_ENFORCED)


# SEC-2 (security.md D4): an API answer carries people's data, so no browser
# store, shared proxy or future CDN keeps it: private, no-store, unless the
# route set its own rule (the media and badge files, the achievements'
# pictures, the maintenance envelope). The page's own no-cache stays. The
# app's saved copy is written by its own code into Cache Storage, never by
# the browser's HTTP cache, so it is untouched.
API_CACHE_CONTROL = 'private, no-store'


@app.after_request
def _security_headers(resp):
    try:
        for name, value in SECURITY_HEADERS:
            if name not in resp.headers:
                resp.headers[name] = value
        if not DEV_AUTH_MODE and request.is_secure and 'Strict-Transport-Security' not in resp.headers:
            resp.headers['Strict-Transport-Security'] = HSTS_VALUE
        if 'Content-Security-Policy' not in resp.headers:
            resp.headers['Content-Security-Policy'] = CSP_ENFORCED
        if 'Content-Security-Policy-Report-Only' not in resp.headers:
            resp.headers['Content-Security-Policy-Report-Only'] = _csp_report_only()
        if request.path.startswith('/api/') and 'Cache-Control' not in resp.headers:
            resp.headers['Cache-Control'] = API_CACHE_CONTROL
    except Exception as exc:
        safe_print(f"[APP] security headers skipped on {request.path}: {exc!r}")
    return resp


def require_job_secret():
    """Validate the X-Job-Secret header for Cloud Scheduler job endpoints.
    Returns None when authorized, or a (response, status) tuple to abort with.
    Fails closed: a missing/blank JOB_SECRET rejects every request."""
    provided = request.headers.get('X-Job-Secret', '')
    if not JOB_SECRET or not secrets.compare_digest(provided, JOB_SECRET):
        return jsonify({'success': False, 'error': 'The job secret is missing or wrong.'}), 401
    return None


def find_employee(name):
    """Look up an employee by name (case-insensitive partial match)"""
    # D78-1863: a name that is not text finds nobody, and a record with a
    # missing or null name is skipped, never an AttributeError.
    if not isinstance(name, str) or not name.strip():
        return None
    name_lower = name.lower().strip()
    employees = list_employees()
    for emp in employees:
        if (emp.get('name') or '').lower() == name_lower:
            return emp
    for emp in employees:
        if name_lower in (emp.get('name') or '').lower():
            return emp
    return None


# ============================================================================
# OAUTH AUTHENTICATION ROUTES
# ============================================================================

def _dev_loopback_only():
    """D78-952: this machine and nothing else. The store-replacing restore
    needs no phone on the Wi-Fi, so it does not get the LAN reach below."""
    ra = request.remote_addr or ''
    return ra.startswith('127.') or ra == '::1'


def _dev_switch_allowed():
    """This machine, and the private LAN only while phone testing is on
    (DEV_LAN=true, REL-DEV); never anything routable. ProxyFix trusts no
    forwarded hop, so this is the real peer. Without DEV_LAN the server listens
    on this computer alone, so nothing on the Wi-Fi reaches a door at all; the
    doors (and get_current_user, for a seat a door gave) refuse it as well, so
    no other way of starting a dev server opens a seat to the Wi-Fi."""
    ra = request.remote_addr or ''
    return _dev_loopback_only() or (DEV_LAN and (
        ra.startswith('10.') or ra.startswith('192.168.') or any(ra.startswith('172.%d.' % n) for n in range(16, 32))))


@app.route('/api/dev/switch-user', methods=['POST'])
def dev_switch_user():
    """DEV_AUTH_MODE only: impersonate any identity for local testing so the
    app can be experienced as an editor, a contributor, or anyone specific.
    Does not exist in production (404s because the gate rejects and the mode
    is off)."""
    if not DEV_AUTH_MODE:
        return jsonify({'success': False, 'error': 'This is only available on a development server.'}), 404
    # Dev impersonation only from this machine, or the private LAN while phone
    # testing is on (DEV_LAN, REL-DEV), never from anything routable.
    if not _dev_switch_allowed():
        return jsonify({'success': False, 'error': 'This is only available on a development server.'}), 404
    data = json_body()
    email = clean_str(data.get('email'), 200).lower()   # D78-152
    if not email:
        session.pop('dev_user', None)
        return jsonify({'success': True, 'reset': True})
    # SEC-1: the switcher refuses a turned-off person as the dev sign-in does,
    # instead of a success whose session then answers 401 everywhere.
    if _access_off(email):
        return jsonify({'success': False, 'error': _breakpage.KINDS['access-off']['t']}), 403
    name = clean_str(data.get('name'), 200).replace('<', '').replace('>', '')[:80]   # D78-152
    if not name:
        emp = get_employee(email) or {}
        name = emp.get('name') or email.split('@')[0].replace('.', ' ').title()
    # Permanent so a phone's installed app stays signed in across launches.
    session.permanent = True
    session['dev_user'] = {'email': email, 'name': name, 'picture': ''}
    _mark_signed_in()   # D78-2991: the switch is a sign-in, so the hard limit starts here
    return jsonify({'success': True, 'email': email, 'name': name,
                    'is_editor': is_editor({'email': email})})


_DEV_SNAPSHOT = {}


@app.route('/api/dev/snapshot', methods=['POST'])
def dev_snapshot():
    """DEV only; this machine, or the private LAN while phone testing is on
    (DEV_LAN, REL-DEV), D78-952: remember the whole local store so a test
    run can put it back exactly (see /api/dev/restore). 404 unless the
    local JSON store is active."""
    if not DEV_AUTH_MODE or not _dev_switch_allowed() or not hasattr(firestore_client, 'snapshot'):
        return jsonify({'success': False, 'error': 'This is only available on a development server.'}), 404
    _DEV_SNAPSHOT['data'] = firestore_client.snapshot()
    return jsonify({'success': True, 'collections': len(_DEV_SNAPSHOT['data'])})


@app.route('/api/dev/limits', methods=['POST'])
def dev_limits():
    """SEC-2: DEV only; this machine only (127.* or ::1, like the restore).
    The write limiter's family limits (_write_limit_gate) for a harness that
    is not a person: {"off": true} lifts them for this server process (the
    smoke suite sends hundreds of writes a minute as one seat), {"off": false,
    "scale": 0.1} puts them back at a tenth so its own limiter block meets one
    in a few writes, and {"off": false, "scale": 1} is the real limits again.
    The per-action limits (suggestions, disputes and the rest) are never
    lifted. The counts are forgotten each time, as at a restore. A restart is
    always the real limits; a live server answers 404 (_auth_gate, SEC-1)."""
    if not DEV_AUTH_MODE or not _dev_loopback_only():
        return jsonify({'success': False, 'error': 'This is only available on a development server.'}), 404
    data = json_body()
    off = data.get('off', False)
    scale = data.get('scale', 1)
    if not isinstance(off, bool) or isinstance(scale, bool) or not isinstance(scale, (int, float)) or not (0.01 <= scale <= 100):
        return jsonify({'success': False, 'error': 'Send off as true or false and scale from 0.01 to 100.'}), 400
    _FAMILY_DEV['off'] = off
    _FAMILY_DEV['scale'] = float(scale)
    _LIMITER.reset()
    return jsonify({'success': True, 'off': off, 'scale': float(scale)})


@app.route('/api/dev/featured-poller', methods=['POST'])
def dev_featured_poller():
    """REL-SMOKE: DEV only; this machine only (127.* or ::1, like the restore).
    The featured poller (backend/featured_sync.py) held still for a harness
    that proves the store byte for byte: a server whose FEATURED_FEEDS is
    blank (START-HERE's own .env, so every receiver's copy) follows the
    built-in sources and rewrites the store's featured_sync state as it goes.
    {"pause": true, "for": S} (S from 1 to 3600 seconds, 300 unless given;
    the smoke suite renews it every minute while it runs) starts no pass from
    then on and answers once a pass already going has ended and saved, so
    nothing of the poller writes the store until {"pause": false}, which
    wakes it at once, or the hold runs out; 503 when a pass was still going
    after five minutes (the hold stands). Answers {success, paused, for, on}:
    on is whether this server follows any source (false on every sandbox,
    FEATURED_FEEDS=off, where there is no poller to hold). A restart is a
    poller that runs; a live server answers 404 (_auth_gate, SEC-1)."""
    if not DEV_AUTH_MODE or not _dev_loopback_only():
        return jsonify({'success': False, 'error': 'This is only available on a development server.'}), 404
    data = json_body()
    hold = data.get('pause')
    secs = data.get('for', 300)
    if not isinstance(hold, bool) or isinstance(secs, bool) or not isinstance(secs, (int, float)) or not (1 <= secs <= _robot.PAUSE_MAX):
        return jsonify({'success': False, 'error': 'Send pause as true or false and for from 1 to 3600 seconds.'}), 400
    on = bool(_robot.sources())
    if not hold:
        _robot.resume()
        return jsonify({'success': True, 'paused': False, 'on': on})
    settled, _waited = _robot.pause(secs)
    if not settled:
        return jsonify({'success': False, 'paused': True, 'on': on,
                        'error': 'The featured poller is still in a pass. Try again in a moment.'}), 503
    return jsonify({'success': True, 'paused': on, 'for': float(secs), 'on': on})


@app.route('/api/dev/restore', methods=['POST'])
def dev_restore():
    """DEV only; this machine ONLY (127.* or ::1, D78-952): put the local
    store back to the last snapshot (or to the JSON body's `data` if given).
    The other dev routes also answer the private LAN while phone testing is
    on (DEV_LAN, REL-DEV); this one replaces the whole store, and no phone
    ever restores one.

    D42 hardening (paid for with a clobbered store): a store is a dict of
    collections, each a dict of document dicts - anything else (a stray
    API response pasted as data, a count, a flag) is REFUSED, never
    written. And before any replace, the current store is dumped to a
    timestamped local-only/.devdata-app.pre-restore-*.json (newest five
    kept), so even a valid-but-wrong restore is always recoverable.

    D78-2018: a tool putting the store back at the end of its own run (the
    smoke suite, uicheck, screenshots.sh, presentation.py, mock_everything)
    sends 'backup': 'tool', and its backup goes to a rotation of its own,
    .devdata-app.tool-restore-*.json (newest five kept). One burst of gate
    runs used to evict all five of the backups kept for a person's own
    restores, each replaced by a copy of a tool's end-of-run state."""
    if not DEV_AUTH_MODE or not _dev_loopback_only() or not hasattr(firestore_client, 'restore'):
        return jsonify({'success': False, 'error': 'This is only available on a development server.'}), 404
    # D78-2084: a body that is not a JSON object, or a `data` that is not a
    # non-empty store, is REFUSED. Both used to fall through to the shared
    # snapshot and answer success, so `{"data": [1, 2]}` or a text body rolled
    # the store back and erased the caller's own later writes, and
    # `{"data": {}}` emptied the whole store. Only an absent `data` means
    # "the last snapshot".
    body = request.get_json(silent=True)
    if body is None and request.content_length:
        return jsonify({'success': False, 'error': 'Send the store as one JSON object.'}), 400
    body = body if body is not None else {}
    if not isinstance(body, dict):
        return jsonify({'success': False, 'error': 'Send the store as one JSON object.'}), 400
    rotation = body.get('backup')
    if rotation not in (None, 'tool'):
        # D78-2018: a tool's restore rotates its own backups ('tool'); DEV-ONLY words
        # for whoever drives the dev store.
        return jsonify({'success': False, 'error': "Leave backup out, or set it to 'tool'."}), 400
    if 'data' in body:
        data = body['data']
        if not isinstance(data, dict) or not data:
            return jsonify({'success': False, 'error': 'The store must be an object of collections.'}), 400
    else:
        data = _DEV_SNAPSHOT.get('data')
    if data is None:
        return jsonify({'success': False, 'error': 'There is no snapshot to restore.'}), 400
    bad = [k for k, v in data.items()
           if not isinstance(v, dict) or any(not isinstance(doc, dict) for doc in v.values())]
    if bad:
        return jsonify({'success': False,
                        # DEV-ONLY introspection copy (/api/dev/*, which 404s
                        # in production): this sentence speaks to whoever is
                        # driving the dev store, never to a person using
                        # BriteSide, so D78-363's people-language rule for
                        # product copy does not reach it.
                        'error': 'That file is not a BriteSide store. These entries are not collections of documents: %s.' % ', '.join(sorted(bad)[:5])}), 400   # D78-2094
    try:
        import glob as _glob
        _dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'local-only')
        if os.path.isdir(_dir) and hasattr(firestore_client, 'snapshot'):
            _kind = 'tool-restore' if rotation == 'tool' else 'pre-restore'   # D78-2018: the tools rotate their own backups
            # D78-2085: stamped to the microsecond and created exclusively ('x'),
            # so two restores in one second each keep their own backup. The
            # stamp used to stop at the second and 'w' overwrote the earlier
            # file, so a smoke run's restores left far fewer than five states.
            while True:
                _stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
                _path = os.path.join(_dir, '.devdata-app.%s-%s.json' % (_kind, _stamp))
                try:
                    with open(_path, 'x', encoding='utf-8') as f:
                        json.dump(firestore_client.snapshot(), f)
                    break
                except FileExistsError:
                    continue
            olds = sorted(_glob.glob(os.path.join(_dir, '.devdata-app.%s-*.json' % _kind)))
            for stale in olds[:-5]:
                os.remove(stale)
    except Exception as exc:
        safe_print(f'[DEV] pre-restore backup failed ({exc!r}); restoring anyway')
    firestore_client.restore(data)
    # D78-2018: a restore rewrites the roster too, so the roster cache goes
    # with it, as it does after every roster write. The directory, the rail's
    # celebrations and every roster read served the replaced people for up to
    # thirty seconds (the gallery's seeded celebrant missed its scene).
    invalidate_roster_cache()
    # D79-02: the platform settings (maintenance mode among them) are cached
    # for ten seconds per worker; a restored store must be read afresh.
    groups_mod.invalidate_platform_settings_cache()
    # ACH-A4: the achievements' shared snapshot read the store this restore replaced.
    achievements_mod._forget_snapshot()
    # D78-1427: the hourly write limits counted writes this restore just took
    # back, so they are forgotten with them. Without this a second smoke run
    # inside the hour met its own first run's suggestions and feedback.
    _LIMITER.reset()
    # D78-2644 (CAT-2): the feed view's index and the remembered sorts were read from the store this restore
    # replaced, so both are read afresh (the live stamps a restore brings back may equal the ones they were built at).
    _feed_mod.fv_reset()
    return jsonify({'success': True, 'collections': len(data)})


_DEV_SANITY = {'data': None}


@app.route('/api/dev/sanity', methods=['GET', 'POST'])
def dev_sanity():
    """DEV only; this machine, or the private LAN while phone testing is on
    (DEV_LAN, REL-DEV), D78-952: the frontend's self-check drop box (D7-07).
    The app, booted with ?sanity=1, renders its key views and POSTs
    {profile, feed, directory} booleans here; tools/screenshots.sh reads
    them back and fails loudly on a false."""
    if not DEV_AUTH_MODE or not _dev_switch_allowed():
        return jsonify({'success': False, 'error': 'This is only available on a development server.'}), 404
    if request.method == 'POST':
        _DEV_SANITY['data'] = request.get_json(silent=True) or {}
        return jsonify({'success': True})
    return jsonify({'success': True, 'results': _DEV_SANITY['data']})


@app.route('/dev/phone')
def dev_phone_frame():
    """DEV only; this machine, or the private LAN while phone testing is on (DEV_LAN, REL-DEV): a same-origin wrapper holding the app in a
    true phone-sized iframe, for a quick phone-sized look from a desktop
    browser, which never shrinks below about 500 px. (screenshots.sh took its
    phone shots through it until D78-2023 moved them to device emulation,
    where each capture can be gated.) ?as=<email>&path=<path>&w=390&h=844"""
    if not DEV_AUTH_MODE or not _dev_switch_allowed():
        return jsonify({'success': False, 'error': 'This is only available on a development server.'}), 404
    as_email = (request.args.get('as') or '').strip().lower()
    path = request.args.get('path') or '/'
    if not path.startswith('/') or path.startswith('//'):
        path = '/'
    w = max(320, min(600, as_int(request.args.get('w'), default=390)))
    h = max(480, min(1400, as_int(request.args.get('h'), default=844)))
    # The framed app knows it plays a phone: touch=1 flags a mobile DEVICE
    # (D11-01 flat posts key off the device, not the width). It must land
    # in the query string, BEFORE any #hash.
    base_path, _, frag = path.partition('#')
    path = base_path + ('&' if '?' in base_path else '?') + 'touch=1' + (('#' + frag) if frag else '')
    src = '/dev/login?as=%s&next=%s' % (quote(as_email), quote(path, safe='')) if as_email else path
    # D78-1857: the path is the visitor's own text; escaped, a quote in it
    # can never close the attribute and open markup of its own.
    src = esc(src)
    return ('<!DOCTYPE html><html><head><meta charset="utf-8"><title>phone frame</title></head>'
            '<body style="margin:0;background:#fff"><iframe id="f" src="%s" style="border:0;display:block;width:%dpx;height:%dpx"></iframe>'
            '<script>setInterval(function(){try{document.getElementById("f").contentWindow.scrollTo(0,0);}catch(e){}},250);</script></body></html>' % (src, w, h))


# ============================================================================
# D79-49: THE SECURE LOCAL ADDRESS (phone setup, dev only)
# ============================================================================
# A phone installs BriteSide as a real app only from a secure address, so the
# dev server also answers on https://<this computer>:5443 (backend/lan_tls.py),
# with a certificate from a private CA this computer makes for itself. These
# three doors hand a phone that CA, the public half only: DEV_AUTH_MODE only,
# this machine, or the private LAN while phone testing is on (DEV_LAN, REL-DEV;
# the real peer: ProxyFix trusts no forwarded hop), and everywhere else the
# address does not exist (the designed 404 page for a person, a bare 404 for
# anything else). They are in _PUBLIC_EXACT, because a phone opens them before
# it has picked an identity. Without DEV_LAN the secure address is never opened.

def _dev_lan_only():
    if not DEV_AUTH_MODE or not _dev_switch_allowed():
        from werkzeug.exceptions import NotFound
        raise NotFound()


def _lan_https_port():
    """D79-49: the secure listener's port when this process serves one (a dev
    server started by app.py), else None. Never imports the module: production
    and every server without the listener answer None at no cost."""
    if not DEV_AUTH_MODE:
        return None
    mod = sys.modules.get('backend.lan_tls')
    return mod.state.get('port') if mod is not None else None


# D78-2624 (RX-FB): a reaction keeps its drawn art until painted art is in
# static/reactions/. A file named <key>.webp or <key>.png there (webp first) is
# listed in the boot payload as window.RX_ART, and index.html reads every
# reaction icon through rxIcon, so the art replaces the drawn one everywhere at
# once. The folder is read per page load (a few dozen stats, no state kept), so a
# dropped file shows on the next reload with no restart under either FLASK_DEBUG
# setting, in the reloader parent and the serving child alike, and the file's
# mtime rides its address so a replaced file is never read from a stale cache.
# A missing folder, an empty file and an unreadable one all mean "the drawn one".
# D78-2688 (RX-3): the painted twelve live there, each at 256 px (<key>.webp)
# and 128 px (<key>-128.webp, for the small places). A key with both is listed as
# {"src": <256>, "sm": <128>}; a key with only the large file keeps the older
# plain address, so a single dropped picture still works.
_REACTION_ART_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'reactions')
_REACTION_ART_KEYS = ALLOWED_REACTIONS   # backend/feed.py, the twelve (D78-2689)


def _reaction_art_file(name):
    try:
        st = os.stat(os.path.join(_REACTION_ART_DIR, name))
    except OSError:
        return ''
    return '/static/reactions/%s?v=%d' % (name, int(st.st_mtime)) if st.st_size else ''


def _reaction_art():
    out = {}
    for key in _REACTION_ART_KEYS:
        big = _reaction_art_file(key + '.webp') or _reaction_art_file(key + '.png')
        if not big:
            continue
        small = _reaction_art_file(key + '-128.webp')
        out[key] = {'src': big, 'sm': small} if small else big
    return out


def _lan_download(data, mimetype, filename):
    resp = Response(data, mimetype=mimetype)
    resp.headers['Content-Disposition'] = 'attachment; filename="%s"' % filename
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    return resp


@app.route('/dev/ca')
def dev_lan_ca():
    """D79-49: this computer's BriteSide CA certificate, as DER, for a phone to
    install as a CA certificate (Android: Settings, CA certificate). The
    certificate only; its key never leaves .lan-ca/."""
    _dev_lan_only()
    from backend import lan_tls
    return _lan_download(lan_tls.ca_der(), 'application/x-x509-ca-cert', lan_tls.CA_FILENAME)


@app.route('/dev/ca.mobileconfig')
def dev_lan_profile():
    """D79-49: the same certificate as an iPhone configuration profile."""
    _dev_lan_only()
    from backend import lan_tls
    return _lan_download(lan_tls.mobileconfig(), 'application/x-apple-aspen-config', lan_tls.PROFILE_FILENAME)


@app.route('/dev/phone-setup')
def dev_phone_setup():
    """D79-49: the phone setup page (live-resilient 4.7.2): the steps for the
    phone it is opened on first, the other kind folded below, and a live check
    of whether this phone trusts the secure address yet."""
    _dev_lan_only()
    from backend import lan_tls
    host = request.host or ''
    host = host[:host.rindex(']') + 1] if host.startswith('[') else host.split(':')[0]
    return lan_tls.setup_page(host, _lan_https_port(), request.headers.get('User-Agent') or '')


# STATIC-WALL: the dev picker's install card. static/manifest.webmanifest is
# for signed-in people (index.html reads it with the session), but a phone
# that taps Add to Home Screen on the picker has no session yet; this door
# gives it the manifest's install keys alone (never the pictures of the app
# or its description), so the installed app still opens BriteSide's home.
_MANIFEST_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'manifest.webmanifest')
DEV_MANIFEST_KEYS = ('id', 'name', 'short_name', 'lang', 'dir', 'start_url', 'scope', 'display',
                     'background_color', 'theme_color', 'icons')


@app.route('/dev/manifest.webmanifest')
def dev_install_manifest():
    """STATIC-WALL: DEV only, this machine, or the private LAN while phone
    testing is on (DEV_LAN, REL-DEV): the install keys of
    static/manifest.webmanifest, read per request, for the dev picker."""
    _dev_lan_only()
    try:
        with open(_MANIFEST_FILE, encoding='utf-8') as fh:
            full = json.load(fh)
    except (OSError, ValueError) as exc:
        safe_print(f"[DEV] the install card could not be read: {exc!r}")
        from werkzeug.exceptions import NotFound
        raise NotFound()
    card = {k: full[k] for k in DEV_MANIFEST_KEYS if k in full}
    resp = Response(json.dumps(card, indent=2), mimetype='application/manifest+json')
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


def _dev_switch_own_navigation():
    """SEC-1: /dev/login?as= changes who this browser is, so it is honoured
    only when the person opened the address themselves (typed, a bookmark, a
    tool) or the app sent them. Sec-Fetch-Site is the browser's own word:
    'none' or 'same-origin' passes. SEC1-M13: a browser too old to send it
    (Safari before 16.4) is held to its Referer instead: one naming another
    host is a link on another site, refused; none at all (typed, a bookmark,
    a tool, a no-referrer page) passes as before."""
    site = (request.headers.get('Sec-Fetch-Site') or '').strip().lower()
    if site:
        return site in ('none', 'same-origin')
    ref = (request.headers.get('Referer') or '').strip()
    if not ref:
        return True
    try:
        return _netloc(urlsplit(ref).netloc) == _netloc(request.host)
    except ValueError:
        return False


@app.route('/dev/login')
def dev_login_page():
    """DEV_AUTH_MODE only: a device on the Wi-Fi (phone testing, DEV_LAN) has no
    identity until it picks one here. Never a silent editor login."""
    if not DEV_AUTH_MODE:
        # D78-2998 (SEC-1, security.md G2): on a live server every /dev door
        # answers 404, this one included (it used to send people on to the
        # Google sign-in, which nothing on a live server ever links here for).
        from werkzeug.exceptions import NotFound
        raise NotFound()
    # STATIC-WALL (the security review of 2026-11-28, finding 3): the picker
    # lists every active name and address, so like the other dev doors it
    # answers only this machine, and the private LAN while phone testing is on
    # (DEV_LAN, REL-DEV); a routable peer (a public IPv6 address, a 100.64/10
    # peer, a forwarded port) gets the 404.
    _dev_lan_only()
    # /dev/login?as=<email> signs in as that person directly (phone bookmarks,
    # the manual's screenshot script); same peers as switch-user.
    as_email = (request.args.get('as') or '').strip().lower()
    # SEC-1: ?as= changes who this browser is (_dev_switch_own_navigation). A
    # link on another site can no longer switch Dove's local seat (Lax cookies
    # ride a top-level navigation); it just shows the picker.
    if as_email and not _dev_switch_own_navigation():
        as_email = ''
    if as_email and _dev_switch_allowed():
        emp = get_employee(as_email) or {}
        # D78-2990: the dev sign-in refuses a turned-off person exactly as
        # Google's callback does, with the same page (SEC1-A1: a person turned
        # off and then removed too).
        if _access_off(as_email):
            return _breakpage.render('access-off', 403)
        name = emp.get('name') or as_email.split('@')[0].replace('.', ' ').title()
        session.permanent = True
        session['dev_user'] = {'email': as_email, 'name': name, 'picture': ''}
        _mark_signed_in()   # D78-2991
        nxt = request.args.get('next') or '/'
        if not nxt.startswith('/') or nxt.startswith('//'):
            nxt = '/'
        return redirect(nxt)
    people = sorted([e for e in list_employees() if e.get('active') is not False],
                    key=lambda e: (e.get('name') or '').lower())
    # D78-1858: roster names and emails are escaped, so a name holding
    # markup reads as its literal text in the list.
    options = ''.join('<option value="%s">%s%s</option>' % (
        esc((e.get('email') or '').lower()), esc(e.get('name') or e.get('email') or ''),
        ' (editor)' if is_editor({'email': (e.get('email') or '').lower()}) else '') for e in people)
    # The installable-app tags ride on this page too: iOS captures them from
    # whatever page is showing when the person taps Add to Home Screen, and a
    # signed-out phone is showing THIS page, not index.html. STATIC-WALL: the
    # app's manifest is for signed-in people, so this page links the dev
    # install card, which a phone with no seat may read.
    return ('<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">'
            '<title>BriteSide dev sign-in</title>'
            + _breakpage.preview_tags() +   # D79-51: the page a signed-out visitor gets here carries the link preview too
            '<link rel="manifest" href="/dev/manifest.webmanifest">'
            '<meta name="mobile-web-app-capable" content="yes">'
            '<meta name="apple-mobile-web-app-capable" content="yes">'
            '<meta name="apple-mobile-web-app-title" content="BriteSide">'
            '<meta name="apple-mobile-web-app-status-bar-style" content="default">'
            '<meta name="theme-color" content="#F7FAFC">'
            '<link rel="apple-touch-icon" href="/static/icons/apple-touch-icon.png">'
            '<link rel="icon" type="image/png" href="' + _breakpage.FAVICON_PNG_DATA_URI + '">'   # D78-2833: the sign-in carries the house too
            '<style>body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;background:#F4F7FB;margin:0;display:flex;min-height:100vh;align-items:center;justify-content:center}'
            '.col{display:flex;flex-direction:column;align-items:center;width:100%;padding:28px 0;box-sizing:border-box}.mark{display:inline-flex;align-items:center;text-decoration:none;white-space:nowrap;border-radius:8px;margin:0 0 28px}.mark .bs-word{display:block;flex:none}.mark .brite{fill:#282D3E}.mark .side{fill:#008182}'
            '.c{box-sizing:border-box;background:#fff;border-radius:18px;padding:28px;max-width:436px;width:90%;box-shadow:0 12px 40px rgba(39,45,63,.15)}h1{font-size:20px;color:#272D3F;margin:0 0 6px}p{color:#5b6470;font-size:13.5px;margin:0 0 16px}'
            'select,button{width:100%;font-size:15px;padding:11px 12px;border-radius:10px;border:1.5px solid #E1E7EF;margin-bottom:10px}button{background:#018181;color:#fff;border:none;font-weight:600;cursor:pointer}' + _breakpage.WORDS_STYLE + '</style></head>'
            '<body><div class="col">' + _breakpage.MARK_HTML + '<div class="c"><h1>Local testing sign-in</h1><p class="bs-words">This is the development server. Pick who you want to test as.</p>'
            '<select id="who">' + options + '</select><button onclick="go()">Continue</button></div></div>'
            '<script>function go(){var e=document.getElementById("who").value;fetch("/api/dev/switch-user",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({email:e})}).then(function(){location.href="/";});}</script>' + _breakpage.words_script() + '</body></html>')


@app.route('/auth/login')
def auth_login():
    """Redirect to Google OAuth.

    D78-2990 (SEC-1, SEC1-R3): ?switch=1 asks Google for its account chooser
    (prompt=select_account). Without it, a browser with one Google session and
    consent already given passes straight through Google and lands on the
    same refusal again, so 'Use a different account' (the access-off and
    wrong-account pages) could never reach a different account."""
    if get_current_user():
        return redirect('/')
    redirect_uri = url_for('auth_callback', _external=True)
    if request.args.get('switch') == '1':
        return google.authorize_redirect(redirect_uri, prompt='select_account', hd=GOOGLE_HOSTED_DOMAINS[0])
    return google.authorize_redirect(redirect_uri, hd=GOOGLE_HOSTED_DOMAINS[0])


def _signin_problem_page(status):
    """D78-384: one page for a sign-in that could not finish, in the product's
    own voice. The reason is never shown, because the only reasons are ours
    to fix. D79-03: it is the break family's signin-failed page (Try signing
    in again), drawn by backend/breakpage.py like every other server page."""
    return _breakpage.render('signin-failed', status)


@app.route('/auth/callback')
def auth_callback():
    """Handle OAuth callback from Google"""
    try:
        token = google.authorize_access_token()
        user_info = token.get('userinfo')

        if not user_info:
            print('[AUTH ERROR] the identity provider returned no user info')
            return _signin_problem_page(400)

        # EMAIL-LOWER: an address is one person in any case, so the session,
        # the domain test and every page this door writes read its small
        # letters (Google can give a Workspace address with capitals).
        email = (user_info.get('email') or '').strip().lower()

        if not email.endswith(f'@{ALLOWED_DOMAIN}'):
            # D78-944: the refused address comes from outside, so it reaches
            # the page capped (breakpage escapes it) like every other
            # interpolation (B1.12 #19 covers pages, not only the newsletter).
            # D79-03: the break family's wrong-account page (BriteSide is for
            # BriteCo accounts; Use a different account), 403.
            return _breakpage.render('wrong-account', 403, address=str(email)[:120])

        # SEC-2: Google's own word, not the text of the address: the account
        # belongs to BriteCo's Workspace (hd) and Google has verified the
        # address. Anything else meets the not-workspace page (SEC2-R2: the
        # wrong-account page would tell them to use the address they used).
        hd = str(user_info.get('hd') or '').strip().lower()
        if user_info.get('email_verified') not in (True, 'true') or hd not in GOOGLE_HOSTED_DOMAINS:
            print(f"[AUTH] sign-in refused: hd={hd[:60]!r} email_verified={user_info.get('email_verified')!r}")
            return _breakpage.render('not-workspace', 403, address=str(email)[:120])

        # D78-2990: a person the roster has turned off cannot sign in again
        # (an env-list editor never is, the rule 9 lock), nor one turned off
        # and then removed (SEC1-A1, the tombstone keeps the flag); someone
        # never on the roster still can (security.md C1).
        if _access_off(email):
            return _breakpage.render('access-off', 403)

        session.permanent = True
        session['user'] = {
            'email': email,
            'name': user_info.get('name', ''),
            'picture': user_info.get('picture', '')
        }
        _mark_signed_in()   # D78-2991: the hard limit counts from this sign-in

        return redirect('/')

    except Exception as e:
        # The exception can carry a client id, a redirect URI or part of a
        # token; it stays in the log the operators read (D78-384).
        print(f"[AUTH ERROR] OAuth callback failed: {e}")
        traceback.print_exc()
        return _signin_problem_page(500)


@app.route('/auth/logout')
def auth_logout():
    """Clear session (real and dev identities) and redirect to login.
    D78-2990 (SEC1-R3): ?switch=1 carries through to Google's account chooser
    (/auth/login?switch=1); the dev sign-in page is a chooser already."""
    if DEV_AUTH_MODE:
        resp = redirect('/dev/login')
    else:
        resp = redirect('/auth/login?switch=1' if request.args.get('switch') == '1' else '/auth/login')
    # SIGNOUT-RACE: this browser signed out now, so a reply still on its way
    # that hands the session back changes nothing. A browser that came with no
    # session and no such moment has nothing to end, and is given no cookie.
    if request.cookies.get(app.config['SESSION_COOKIE_NAME']) or SIGNED_OUT_COOKIE in request.cookies:
        _leave_moment(resp)
        session.modified = True   # a session cookie this server cannot read goes too
    session.pop('user', None)
    session.pop('dev_user', None)
    session.pop('signed_in_at', None)   # D78-2991
    # SEC-2 (security.md S2): the browser drops what it cached for BriteSide
    # even when no page of the app runs (a stale tab, a break page's "Use a
    # different account"). "cache" only: "storage" would also unregister the
    # service worker the installed app opens through and wipe the device's
    # own settings (theme, text size); the saved copy of a person's reads
    # leaves through the service worker at this same navigation (sw.js).
    resp.headers['Clear-Site-Data'] = '"cache"'
    resp.headers['Cache-Control'] = 'no-store'
    return resp


SIGN_OUT_EVERYWHERE_FAILED = ('BriteSide could not sign you out everywhere just now, so nothing changed. '
                              'Try again in a moment.')


@app.route('/api/me/sign-out-everywhere', methods=['POST'])
def me_sign_out_everywhere():
    """SEC-3 (security.md S3, a lost phone): the signed-in person ends every
    session of theirs on every device, this one included. The moment is
    written (session_cuts), and this browser's session ends with the rest;
    the page goes on to /auth/logout, which leads to sign-in. 503 and
    nothing changed when the store cannot be written."""
    user = get_current_user()
    email = _emp_key((user or {}).get('email'))
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    at = sign_out_everywhere(email, email, _session_began())
    if at is None:
        return jsonify({'success': False, 'error': SIGN_OUT_EVERYWHERE_FAILED}), 503
    # This browser's session is over by the same moment (its sign-in began
    # before it), so it is refused like every other one, never cleared here:
    # an emptied session would read as no session, and a dev server hands
    # this machine its stand-in identity then. The page goes on to
    # /auth/logout, which clears it and leads to sign-in. SIGNOUT-RACE: the
    # moment stays in this browser too, so the sign-in that follows is later
    # than it on every instance.
    safe_print(f"[AUTH] {email} signed out everywhere")
    return _leave_moment(jsonify({'success': True, 'signed_out': True}), at)


# ============================================================================
# ROUTES - STATIC FILES & HEALTH
# ============================================================================

def _serve_app(entry_mode=False):
    """Serve the SPA. '/' is the feed home for everyone; '/entry' is a
    retired route kept for old links. Auth is enforced by _auth_gate."""
    user = get_current_user()
    if not user:
        # D79-51: a signed-out fetch that is not a person's navigation (a link
        # unfurler) gets the preview page; a person is sent to sign in.
        if _breakpage.is_preview_fetch(request):
            return _breakpage.preview()
        # SEC-3: a person the roster has turned off reads so at once, never a
        # trip through Google to the same words (its button signs them out).
        off = session_refusal_kind()
        if off:
            return _breakpage.render(off, 403)
        return redirect('/dev/login' if DEV_AUTH_MODE else '/auth/login')
    _carry_session()   # SIGNOUT-RACE: the 7-day idle clock ('/' never meets the gate)

    # D78-364: the shell is read from disk only when its fingerprint changes.
    # A busy instance was re-reading 1.86 MB per request for a file that had
    # not moved; _app_build() is a single stat and is already the exact
    # fingerprint the refresh pill watches.
    build = _app_build()
    html = getattr(_serve_app, 'cached', None)
    if html is None or getattr(_serve_app, 'cached_build', None) != build:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'index.html'), 'r', encoding='utf-8') as f:
                html = f.read()
            _serve_app.cached = html
            _serve_app.cached_build = build
        except OSError as exc:
            # Disk hiccup (sleep/permissions): serve the last good copy rather
            # than a blank error page.
            html = getattr(_serve_app, 'cached', None)
            if html is None:
                return 'index.html not found', 404
            safe_print(f"[APP] index.html read failed ({exc!r}); served cached copy")

    # D78-055: the Admin gate decides synchronously on the first paint, so
    # the platform-admin flag has to ride the boot payload. The async
    # /api/admin/platform probe arrives too late and a leader's #admin
    # reload bounced to the feed with the hash rewritten.
    # D78-1912: the true-admin flag rides with it, so a welcome ticket's
    # Edit and Unsend follow the same office rule the server applies.
    try:
        import backend.groups as _g_boot
        _is_platform_admin_boot = bool(_g_boot.is_platform_admin(user))
        _is_true_admin_boot = bool(_g_boot.is_true_admin(user))
    except Exception:
        _is_platform_admin_boot = False
        _is_true_admin_boot = False
    auth_user = {
        'email': user.get('email', ''),
        'name': user.get('name', ''),
        'picture': user.get('picture', ''),
        'is_editor': is_editor(user),
        'is_platform_admin': _is_platform_admin_boot,
        'is_true_admin': _is_true_admin_boot,
    }
    user_script = (
        '<script>\n'
        '    window.AUTH_USER = ' + json.dumps(auth_user).replace('</', '<\\/') + ';\n'
        # D79-02: the page carries its own build, so a page that opened from the
        # service worker's saved copy knows a newer BriteSide is being served the
        # moment /health answers (the link strip's update note).
        '    window.APP_BUILD = ' + json.dumps(build).replace('</', '<\\/') + ';\n'
        # D78-861: step 10 refuses an outside address at Add, from the same list the send route filters by.
        '    window.NEWSLETTER_DOMAINS = ' + json.dumps(_newsletter_domains()).replace('</', '<\\/') + ';\n'
        # D78-1087: the suggestion box's topics ride the boot payload, so its dropdown is filled even when the box's list cannot load.
        '    window.SUGGESTION_TOPICS = ' + json.dumps(list(SUGGESTION_TOPICS)).replace('</', '<\\/') + ';\n'
        # D78-2624 (RX-FB): the painted reaction art that is on disk, by key (empty until the files land).
        '    window.RX_ART = ' + json.dumps(_reaction_art()).replace('</', '<\\/') + ';\n'
        '    window.DEV_MODE = ' + ('true' if DEV_AUTH_MODE else 'false') + ';\n'
        # D79-49: the secure local address, only while this dev server serves one, so
        # the Install door can offer it (never in production, never without it).
        + (('    window.LAN_HTTPS = ' + json.dumps({'port': _lan_https_port()}) + ';\n') if _lan_https_port() else '') +
        '    window.SUBMIT_ENTRY_MODE = ' + ('true' if entry_mode else 'false') + ';\n'
        '    </script>\n</head>'
    )
    html = html.replace('</head>', user_script, 1)
    resp = Response(html, mimetype='text/html')
    # The SPA shell must never be heuristically cached (D30-R5): without
    # this, a browser can keep serving a stale index.html for hours after
    # a change lands - every load revalidates.
    resp.headers['Cache-Control'] = 'no-cache'
    # D78-364: 'no-cache' means REVALIDATE, and a revalidation only saves
    # anything if there is something to revalidate against. The tag covers
    # the shell's fingerprint AND the identity injected into it, so nobody
    # is ever handed a 304 for somebody else's shell, and an unchanged shell
    # costs a few hundred bytes instead of 1.86 MB on every open, every
    # wake-up reload and every installed-app launch.
    resp.set_etag(build + '-' + hashlib.sha1(user_script.encode('utf-8')).hexdigest()[:8])
    resp.headers['Vary'] = 'Cookie, Accept-Encoding'
    return resp.make_conditional(request)


@app.route('/')
def serve_index():
    """Main page: the feed home for every signed-in person (editors reach
    the newsletter builder from inside the app)."""
    return _serve_app(entry_mode=False)


@app.route('/entry')
def serve_entry():
    """The employee submission form."""
    return _serve_app(entry_mode=True)


def _app_build():
    """A short fingerprint of the served shell (D46-19): the frontend
    watches it and offers one-tap refresh the moment the file changes
    under an open tab - a landed fix is never invisible again."""
    try:
        st = os.stat(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'index.html'))
        return f'{int(st.st_mtime)}-{st.st_size}'
    except Exception:
        return 'unknown'


@app.route('/health')
def health_check():
    """Whether BriteSide answers, told by seat (SEC-3, security.md D6).

    Signed out: {status} alone, so a stranger learns nothing of the build,
    the services or the store (sbx.py, lifecycle.py, the launcher and the
    break pages read only the status code). Signed in: the build the app
    watches for a newer shell (D46-19) and the maintenance state the app's
    link reads (D79-02). A true admin: every detail besides (the smoke suite
    reads them as one). The answer differs by seat, so it is never cached."""
    out = {"status": "healthy"}
    try:
        me = get_current_user()
    except Exception as exc:
        # The seat is read against the roster; a roster read that fails
        # never turns the health answer into a 500 (the launcher, sbx.py
        # and the break pages read the status code): {status} alone.
        safe_print(f"[HEALTH] seat not read (non-fatal): {exc}")
        me = None
    if me:
        _carry_session()   # SIGNOUT-RACE: all an open page asks while BriteSide is paused
        out["app_build"] = _app_build()
        # D79-02: whether BriteSide is in maintenance mode, and until when
        # (an ISO time, or null for "shortly"). /health stays open while it
        # is on, so the app can learn the state.
        out["maintenance"] = {k: v for k, v in groups_mod.maintenance_state().items() if k in ('on', 'until')}
        if groups_mod.is_true_admin(me):
            out.update({
                "app": "BriteSide",
                "timestamp": datetime.now(CHICAGO_TZ).isoformat(),
                "claude_available": claude_client is not None,
                "sendgrid_available": SENDGRID_AVAILABLE,
                # D78-117: which reader types uploads on this host. False means the
                # built-in signature table is doing it, which is still bytes-first.
                "magic_available": MAGIC_AVAILABLE,
                # D78-2079: which store this server writes: 'local' (the dev JSON
                # file), 'firestore' (the real database) or 'none'.
                "data_store": ('local' if hasattr(firestore_client, 'snapshot') else
                               'firestore' if firestore_client else 'none'),
                # D78-2010: whether this server has file storage (Cloud Storage, the
                # QA sandbox's stand-in, or a dev server's files beside its store,
                # REL-DEV). The smoke suite reads it to know which answer each
                # storage-backed door owes.
                "storage_available": gcs_client is not None,
                # REL-DEV: which one: 'cloud' (Cloud Storage or the QA sandbox's
                # stand-in), 'local' (the dev server's own files) or 'none'.
                "file_storage": ('local' if _storage_is_local() else 'cloud' if gcs_client else 'none'),
                # REL-HOST: the folder those files are in when they are kept on
                # this computer, null anywhere else (a live server included).
                # The smoke suite puts a folder back only when it is this one.
                "file_storage_root": (gcs_client.root if _storage_is_local() else None),
            })
    resp = jsonify(out)
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['Vary'] = 'Cookie'
    return resp


@app.route('/offline')
def offline_page():
    """D79-02 / D79-03: the offline break page (no identity on it). It keeps
    asking /health itself and goes home the moment the server answers.
    STATIC-WALL: for signed-in people, like every page of the app; static/sw.js
    answers a failed navigation with the saved page, else the browser's own."""
    return _breakpage.render('offline', 200)


# ============================================================================
# ROUTES - EMPLOYEE DATA
# ============================================================================

@app.route('/api/employees')
def get_employees():
    """Return all employees for dropdowns (name, email, department, title)"""
    try:
        employees = [
            {
                "name": emp.get("name", ""),
                "email": emp.get("email", ""),
                "department": emp.get("department", ""),
                "title": emp.get("title", ""),
                "birthday_month": _as_bday_int(emp.get("birthday_month")),
                "birthday_day": _as_bday_int(emp.get("birthday_day")),
                "active": emp.get("active", True),
                "photo_url": emp.get("photo_url", ""),
            }
            for emp in list_employees(strict=True)
        ]
        return jsonify({"success": True, "employees": employees})

    except DataUnavailable as e:
        safe_print(f"[API] Employee directory unavailable: {e}")
        return jsonify({"success": False, "error": str(e)}), 503
    except Exception as e:
        safe_print(f"[API] Error fetching employees: {e}")
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@app.route('/api/employees/birthdays')
def get_birthdays():
    """Return employees with birthday in the given month, sorted by day"""
    try:
        month = request.args.get('month', type=int)
        if not month or month < 1 or month > 12:
            # D78-362: ranges say "to", and a person is asked for a month,
            # never for a "parameter".
            return jsonify({"success": False, "error": "Pick a month from 1 to 12."}), 400

        all_employees = list_employees(strict=True)
        birthday_employees = [
            {
                "name": emp.get("name", ""),
                "email": emp.get("email", ""),
                "department": emp.get("department", ""),
                "title": emp.get("title", ""),
                "birthday_day": _as_bday_int(emp.get("birthday_day")),
                "birthday_month": _as_bday_int(emp.get("birthday_month")),
                "image_url": emp.get("photo_url", ""),
            }
            for emp in all_employees
            if _as_bday_int(emp.get("birthday_month")) == month and emp.get("active", True)
            and not emp.get("hide_birthday")
        ]

        # Sort by day of month (values coerced to int above, so no None/str crash)
        birthday_employees.sort(key=lambda x: x["birthday_day"])

        # Active people with NO birthday on file. Previously these were silently
        # skipped, so a month could look complete while the roster had gaps -
        # the builder surfaces this list so someone can go fill them in.
        missing_birthdays = sorted(
            emp.get("name") or emp.get("email", "")
            for emp in all_employees
            if emp.get("active", True) and not _as_bday_int(emp.get("birthday_month"))
        )

        month_name = MONTH_NAMES.get(month, str(month))
        safe_print(f"[API] Found {len(birthday_employees)} birthdays in {month_name} "
                   f"({len(missing_birthdays)} people with no birthday on file)")

        return jsonify({
            "success": True,
            "month": month,
            "month_name": month_name,
            "birthdays": birthday_employees,
            "missing_birthdays": missing_birthdays,
        })

    except DataUnavailable as e:
        safe_print(f"[API] Employee directory unavailable: {e}")
        return jsonify({"success": False, "error": str(e)}), 503
    except Exception as e:
        safe_print(f"[API] Error fetching birthdays: {e}")
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@app.route('/api/employees/anniversaries')
def get_anniversaries():
    """Return active employees with a work anniversary in the given month.

    `years` = the issue's year − anniversary_year (0 when we have no start
    year, e.g. a first-run seed record). Someone in their first year shows as
    0 and the UI can treat that as a plain anniversary rather than an "N
    years" milestone.

    D78-371: the caller may name the year the issue belongs to. A January
    issue prepared in December belongs to next year (the builder's issueYear),
    and counting against the wall clock made every milestone in it one year
    short: a teammate's tenth anniversary went out saying nine. Without a
    year, today's year is used, so every other caller is unchanged."""
    try:
        month = request.args.get('month', type=int)
        if not month or month < 1 or month > 12:
            # D78-362: ranges say "to", and a person is asked for a month,
            # never for a "parameter".
            return jsonify({"success": False, "error": "Pick a month from 1 to 12."}), 400

        # D78-1854: a missing or empty year is today's year; a year that was
        # sent and cannot be read, or falls outside 1900 to 2100, is refused
        # (the way /api/get-previous-game refuses one since D78-951) instead
        # of quietly counting every milestone against this year.
        raw_year = request.args.get('year')
        if raw_year is None or raw_year.strip() == '':
            current_year = datetime.now(CHICAGO_TZ).year
        else:
            current_year = as_int(raw_year.strip(), lo=1900, hi=2100, default=-1)
            if current_year < 0:
                return jsonify({"success": False, "error": "Pick a year from 1900 to 2100."}), 400
        anniversary_employees = []
        for emp in list_employees(strict=True):
            if _as_bday_int(emp.get("anniversary_month")) != month or not emp.get("active", True):
                continue
            yr = as_int(emp.get("anniversary_year"), lo=1900, hi=2100)
            anniversary_employees.append({
                "name": emp.get("name", ""),
                "email": emp.get("email", ""),
                "department": emp.get("department", ""),
                "title": emp.get("title", ""),
                "anniversary_day": _as_bday_int(emp.get("anniversary_day")),
                "anniversary_month": _as_bday_int(emp.get("anniversary_month")),
                "anniversary_year": yr,
                "years": (current_year - yr) if yr else 0,
                "image_url": emp.get("photo_url", ""),
            })

        anniversary_employees.sort(key=lambda x: x["anniversary_day"])
        month_name = MONTH_NAMES.get(month, str(month))
        safe_print(f"[API] Found {len(anniversary_employees)} anniversaries in {month_name}")
        return jsonify({
            "success": True,
            "month": month,
            "month_name": month_name,
            "year": current_year,   # D78-371: which calendar the counts were made against
            "anniversaries": anniversary_employees,
        })

    except DataUnavailable as e:
        safe_print(f"[API] Employee directory unavailable: {e}")
        return jsonify({"success": False, "error": str(e)}), 503
    except Exception as e:
        safe_print(f"[API] Error fetching anniversaries: {e}")
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


def _audit(action, target='', target_id='', note=''):
    """SEC-3 (security.md K1): an editor's act on the roster, on editor access
    or on what BriteSide sends out is one row on the audit trail (group_log,
    under 'platform'), never only a passing print. Never fails the act."""
    try:
        groups_mod.log_action('platform', action, target, note, target_id=target_id)
    except Exception as e:
        safe_print(f"[AUDIT] {action} not recorded (non-fatal): {e}")


@app.route('/api/employees/add', methods=['POST'])
def add_employee():
    """Add a new employee to the list"""
    try:
        data = json_body()
        # D78-152: a field of the wrong type reads as absent and meets
        # this route's own refusal below, never a 500.
        name = clean_str(data.get('name'), 200)
        email = clean_str(data.get('email'), 200)

        if not name:
            return jsonify({"success": False, "error": 'Give the teammate a name.'}), 400
        if not email:
            return jsonify({"success": False, "error": "Type the teammate's work email."}), 400

        email = email.lower()
        # D78-369: the add route used to keep any string with an '@' in it.
        if not _valid_roster_email(email):
            return jsonify({"success": False, "error": ROSTER_EMAIL_REFUSAL}), 400   # D78-1861
        if get_employee(email):
            return jsonify({"success": False, "error": f"{email} is already on the roster."}), 409   # D78-2094

        # D78-369: a typed 13 or 40 is refused here, exactly as the update
        # route refuses it. _as_bday_int would have mapped it to 0 and stored
        # the person with no birthday at all, behind a success.
        bdays = {}
        for fld, hi in (('birthday_month', 12), ('birthday_day', 31)):
            raw = data.get(fld)
            val = 0 if raw is None or raw == '' else as_int(raw, lo=0, hi=hi, default=-1)
            if val < 0:
                return jsonify({"success": False, "error": f"The {fld.replace('_', ' ')} is 1 to {hi}."}), 400
            bdays[fld] = val
        # D78-942: the add route holds the pair to the same DATE rule as the
        # update routes (D78-763), so a new card can never be born on
        # February 31 and then silently never celebrate.
        bad_date = _impossible_day_error(bdays['birthday_month'], bdays['birthday_day'], 'birthday')
        if bad_date:
            return jsonify({"success": False, "error": bad_date}), 400

        new_employee = {
            "name": name,
            "email": email,
            "birthday_month": bdays['birthday_month'],
            "birthday_day": bdays['birthday_day'],
            "department": clean_str(data.get('department'), 200),
            "title": clean_str(data.get('title'), 200),
            "agency": clean_str(data.get('agency'), 120),
            "location": clean_str(data.get('location'), 120),
        }
        # SEC1-A1: adding back someone who was removed starts them clean: every
        # session from before (their removal's tombstone stays) is over.
        if _tombstone(email):
            new_employee['signed_out_at'] = round(time.time(), 3)

        if not upsert_employee(email, new_employee):
            return jsonify({"success": False, "error": STORAGE_DOWN}), 500

        total = len(list_employees())
        safe_print(f"[API] Added employee: {name} ({email})")
        _audit('roster_added', name, email)
        return jsonify({"success": True, "employee": new_employee, "total": total})

    except Exception as e:
        safe_print(f"[API] Error adding employee: {e}")
        traceback.print_exc()   # D78-370: "the team has the details" is only true if they are logged
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


def _manager_cycle_blocker(person_email, manager_email):
    """D78-350: a manager who already reports to this person (directly or
    further up the line) would close the reporting line into a loop, and the
    org chart cannot draw a loop. Returns the name of the person the proposed
    manager reports through, or None when the pick is fine."""
    person = (person_email or '').strip().lower()
    manager = (manager_email or '').strip().lower()
    if not person or not manager:
        return None
    if manager == person:
        return 'themselves'
    rows = list_employees()
    by_email = {(e.get('email') or '').strip().lower(): e for e in rows}
    seen = set()
    walk = manager
    while walk and walk not in seen:
        seen.add(walk)
        rec = by_email.get(walk) or {}
        boss = (rec.get('manager_email') or '').strip().lower()
        if boss == person:
            return (rec.get('name') or walk)
        walk = boss
    return None


@app.route('/api/employees/remove', methods=['DELETE'])
def remove_employee():
    """Remove an employee from the list"""
    try:
        data = json_body()
        email = clean_str(data.get('email'), 200).lower()   # D78-152

        if not email:
            return jsonify({"success": False, "error": "Type the teammate's work email."}), 400

        if not get_employee(email):
            return jsonify({"success": False, "error": f"{email} is not on the roster."}), 404   # D78-2094

        gone = get_employee(email) or {}
        if not delete_employee(email):
            return jsonify({"success": False, "error": STORAGE_DOWN}), 500

        safe_print(f"[API] Removed employee: {email}")
        _audit('roster_removed', gone.get('name') or email, email)
        return jsonify({"success": True, "total": len(list_employees())})

    except Exception as e:
        safe_print(f"[API] Error removing employee: {e}")
        traceback.print_exc()   # D78-370: "the team has the details" is only true if they are logged
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@app.route('/api/employees/update', methods=['PUT'])
def update_employee():
    """Update an employee's details"""
    try:
        data = json_body()
        email = clean_str(data.get('email'), 200).lower()   # D78-152

        if not email:
            return jsonify({"success": False, "error": "Type the teammate's work email."}), 400

        emp = get_employee(email)
        if not emp:
            return jsonify({"success": False, "error": f"{email} is not on the roster."}), 404   # D78-2094

        new_email = clean_str(data.get('new_email'), 200).lower() or None   # D78-152

        if new_email and new_email != email:
            # D78-369: a rename went through unchecked, so 'nonsense' became
            # the key of a real person's record.
            if not _valid_roster_email(new_email):
                return jsonify({"success": False, "error": ROSTER_EMAIL_REFUSAL}), 400   # D78-1861
            if get_employee(new_email):
                return jsonify({"success": False, "error": f"{new_email} already belongs to someone on the roster."}), 409   # D78-2094

        if 'name' in data:
            # D78-369: add refuses a blank name; so does update, in the same
            # words. A nameless card read as a lone initial in the directory.
            new_name = clean_str(data.get('name'), 200)
            if not new_name:
                return jsonify({"success": False, "error": 'Give the teammate a name.'}), 400
            emp['name'] = new_name
        if 'department' in data:
            emp['department'] = clean_str(data.get('department'), 200)
        if 'title' in data:
            emp['title'] = clean_str(data.get('title'), 200)
        if 'employment_type' in data:
            emp['employment_type'] = clean_str(data.get('employment_type'), 60).lower()
        if 'manager_email' in data:
            proposed_manager = clean_str(data.get('manager_email'), 200).lower()
            # D78-1856: a manager is a person on the roster (empty still clears
            # it). A value the record already holds passes unchanged, so a card
            # whose manager has since left the roster can still be saved.
            if (proposed_manager and proposed_manager != (emp.get('manager_email') or '').strip().lower()
                    and not get_employee(proposed_manager)):
                return jsonify({"success": False, "error": "Pick the manager from the roster."}), 400
            # D78-350: a manager who reports back to this person would close
            # the reporting line into a loop, and the org chart went blank for
            # everyone when one was saved. The pick is refused in words that
            # name the link to clear first.
            blocker = _manager_cycle_blocker(email, proposed_manager)
            if blocker:
                person_name = emp.get('name') or email
                if blocker == 'themselves':
                    msg = 'A person cannot be their own manager.'
                else:
                    msg = (f"{blocker} already reports to {person_name}, so this would loop the "
                           f"reporting line. Clear {blocker}'s manager first, then set this one.")
                return jsonify({"success": False, "error": msg}), 400
            emp['manager_email'] = proposed_manager
        for fld, hi in (('birthday_month', 12), ('birthday_day', 31), ('anniversary_month', 12), ('anniversary_day', 31)):
            if fld in data:
                val = as_int(data.get(fld), lo=0, hi=hi, default=-1)
                if val < 0:
                    # D78-362: a whole sentence, and the range says "to".
                    return jsonify({"success": False, "error": f"The {fld.replace('_', ' ')} is 1 to {hi}."}), 400
                emp[fld] = val
        # D78-763: the month and day are a DATE together. Checked whenever
        # either half is written, against the pair the record will hold.
        for what in ('birthday', 'anniversary'):
            if f'{what}_month' in data or f'{what}_day' in data:
                bad_date = _impossible_day_error(emp.get(f'{what}_month'), emp.get(f'{what}_day'), what)
                if bad_date:
                    return jsonify({"success": False, "error": bad_date}), 400
        if 'anniversary_year' in data:
            # D78-120: a mistyped year (1800, 20233, 195) used to fall to the
            # default 0 behind a success, which drops the person out of the
            # celebrations rail and reads every tenure as 0 years. Refuse it
            # the way the month and day above are refused. An empty box or 0
            # still clears the year on purpose.
            raw_year = data.get('anniversary_year')
            if raw_year is None or raw_year == '' or str(raw_year).strip() in ('0', ''):
                emp['anniversary_year'] = 0
            else:
                year_val = as_int(raw_year, lo=1900, hi=2100, default=-1)
                if year_val < 0:
                    return jsonify({"success": False, "error": "The anniversary year is 1900 to 2100."}), 400   # D78-362
                emp['anniversary_year'] = year_val
        if 'agency' in data:
            emp['agency'] = clean_str(data.get('agency'), 120)
        if 'location' in data:
            emp['location'] = clean_str(data.get('location'), 120)
        if 'country' in data:
            # D42-05: the country a person LIVES in feeds the national
            # holidays; empty means United States. D79-18: a value that
            # resolves is stored by its name ("usa" is saved as "United
            # States"); anything else is stored exactly as typed.
            emp['country'] = canonical_country(clean_str(data.get('country'), 60))
        if 'work_phone' in data:
            emp['work_phone'] = _clean_phone(data.get('work_phone'))
        if 'linkedin_url' in data:
            linkedin = _clean_linkedin(data.get('linkedin_url'))
            if _refused_input(data.get('linkedin_url'), linkedin):
                # D78-1849: refused, never stored as empty behind "Saved".
                return jsonify({"success": False, "error": LINKEDIN_REFUSAL}), 400
            emp['linkedin_url'] = linkedin
        if 'photo_url' in data:
            # D78-368: the same same-pipeline rule the self-serve profile and
            # a group's own photo obey. A roster photo is read by 67 browsers
            # on every directory page, so it never points at an outside host.
            photo = _clean_profile_image(data.get('photo_url'))
            if _refused_input(data.get('photo_url'), photo):
                # D78-1850: an outside address is refused and the stored photo
                # and its photo_cached flag stay exactly as they were.
                return jsonify({"success": False, "error": PROFILE_IMAGE_REFUSAL}), 400
            # D84 FC-1 (the D84-B1 security review, F11): a new photo waits for its
            # setter's answer to Photos of you, as every photo door does
            if photo and photo != (emp.get('photo_url') or ''):
                _fw = _faces.wall((get_current_user() or {}).get('email', ''), [photo])
                if _fw:
                    return _fw
            emp['photo_url'] = photo
            # A manually chosen photo wins: photo_cached=True stops the BigQuery
            # sync from overwriting it with the Google thumbnail.
            emp['photo_cached'] = True

        if new_email and new_email != email:
            # Write the NEW record first, then remove the old key. A failure
            # partway through leaves the employee under the old email rather than
            # deleting them outright (the previous delete-then-set order could
            # permanently lose the record on a transient write error).
            emp['email'] = new_email
            if not upsert_employee(new_email, emp):
                return jsonify({"success": False, "error": STORAGE_DOWN}), 500
            if not delete_employee(email):
                return jsonify({
                    "success": True,
                    "employee": emp,
                    "warning": f"Saved as {new_email}, but the old record {email} could not be removed",
                })
        else:
            if not upsert_employee(email, emp):
                return jsonify({"success": False, "error": STORAGE_DOWN}), 500

        safe_print(f"[API] Updated employee: {emp.get('name', '')} ({emp.get('email', '')})")
        _audit('roster_updated', emp.get('name') or emp.get('email') or email, emp.get('email') or email,
               '' if (emp.get('email') or email) == email else f'Address changed from {email}.')
        return jsonify({"success": True, "employee": emp})

    except Exception as e:
        safe_print(f"[API] Error updating employee: {e}")
        traceback.print_exc()   # D78-370: "the team has the details" is only true if they are logged
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@app.route('/api/employees/set-active', methods=['POST'])
def set_employee_active():
    """Deactivate / reactivate an employee. A deactivated person STAYS in the
    roster (so the sync won't re-create them), is excluded from the newsletter
    audience and birthdays, and is NEVER auto-reactivated by the BigQuery sync."""
    try:
        data = json_body()
        email = clean_str(data.get('email'), 200).lower()   # D78-152
        # D78-1855: the string 'false' used to reactivate (bool() of any
        # non-empty string is True). Missing still means active.
        active = as_bool_strict(data.get('active'), default=True)
        if active is None:
            return jsonify({"success": False, "error": "Choose whether this person is active: yes or no."}), 400
        if not email:
            return jsonify({"success": False, "error": "Type the teammate's work email."}), 400
        if email in EDITOR_EMAILS and not active:
            # SEC1-M12: an env-list editor's access is set on the server (rule
            # 9's lock): turning them off here would only stamp signed_out_at
            # and end their sessions, so another editor could sign Dove out at
            # will. Refused, in the words of the editors list's own lock.
            # Turning one back ON stays open: it is the only repair when the
            # roster sync marked them inactive.
            return jsonify({"success": False, "error": ENV_ACCESS_LOCKED}), 403
        emp = get_employee(email)
        if not emp:
            return jsonify({"success": False, "error": 'That person is not on the roster.'}), 404
        # D78-2992: turning someone off, or back on, signs out every session
        # they had: a kept cookie never outlives a deactivation, and one from
        # before it never comes back with the reactivation (the roster sync
        # deactivates without this stamp; the inactive check covers that).
        if (emp.get('active') is not False) != active:
            emp['signed_out_at'] = round(time.time(), 3)
        emp['active'] = active
        if not upsert_employee(email, emp):
            return jsonify({"success": False, "error": STORAGE_DOWN}), 500
        safe_print(f"[API] Set {email} active={active}")
        _audit('roster_reactivated' if active else 'roster_deactivated', emp.get('name') or email, email)
        return jsonify({"success": True, "email": email, "active": active})
    except Exception as e:
        safe_print(f"[API] Error setting active: {e}")
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@app.route('/api/employees/sign-out-everywhere', methods=['POST'])
def employee_sign_out_everywhere():
    """SEC-3 (security.md S3): an editor, from a person's roster card, ends
    every session that person has on every device (a lost phone they called
    about, a laptop left signed in). They stay on the roster and active, and
    sign in again with Google. An env-list editor is refused in the editors
    list's own words (rule 9's lock, as Deactivate is, SEC1-M12), unless the
    editor is signing themselves out. Recorded on the audit trail."""
    data = json_body()
    email = clean_str(data.get('email'), 200).lower()
    if not email:
        return jsonify({"success": False, "error": "Type the teammate's work email."}), 400
    me = _emp_key((get_current_user() or {}).get('email'))
    if email in EDITOR_EMAILS and email != me:
        return jsonify({"success": False, "error": ENV_ACCESS_LOCKED}), 403
    emp = get_employee(email)
    if not emp:
        return jsonify({"success": False, "error": 'That person is not on the roster.'}), 404
    at = sign_out_everywhere(email, me, _session_began() if email == me else None)
    if at is None:
        return jsonify({"success": False, "error": STORAGE_DOWN}), 503
    name = emp.get('name') or email
    try:
        groups_mod.log_action('platform', 'signed_out_everywhere', name, '', target_id=email)
    except Exception as e:
        safe_print(f"[API] sign-out-everywhere log failed (non-fatal): {e}")
    safe_print(f"[API] {me} signed {email} out everywhere")
    resp = jsonify({"success": True, "email": email, "self": email == me})
    return _leave_moment(resp, at) if email == me else resp   # SIGNOUT-RACE: the editor's own card ends this browser's session too


@app.route('/api/editors', methods=['GET'])
def list_editors():
    """All current editors: env allow-list entries are locked (not demotable
    from the UI), Firestore-granted ones can be toggled. Editor-only via gate."""
    extras = _extra_editors(force=True)
    editors = ([{'email': e, 'locked': True} for e in sorted(EDITOR_EMAILS)] +
               [{'email': e, 'locked': False} for e in sorted(extras - EDITOR_EMAILS)])
    return jsonify({'success': True, 'editors': editors})


@app.route('/api/editors', methods=['POST'])
def set_editor():
    """Grant or revoke editor access for a @brite.co address (Firestore list).
    Env allow-list editors can never be demoted here."""
    if not firestore_client:
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    data = json_body()
    email = clean_str(data.get('email'), 200).lower()   # D78-152
    # D78-1855: the string 'false' used to GRANT editor access, and a missing
    # field quietly revoked it. Only a real yes or no is acted on.
    grant = as_bool_strict(data.get('editor'))
    if grant is None:
        return jsonify({'success': False, 'error': 'Choose whether this person is an editor: yes or no.'}), 400
    if not _valid_roster_email(email):   # D78-369: one shape test, one voice
        return jsonify({'success': False, 'error': ROSTER_EMAIL_REFUSAL}), 400   # D78-1861
    if not grant and email in EDITOR_EMAILS:
        # D78-361: name who decided, not the variable that carries the decision.
        return jsonify({'success': False, 'error': 'This editor was set by BriteCo IT and cannot be changed here.'}), 400
    try:
        _set_extra_editor(email, grant)
        safe_print(f"[API] Editor {'granted to' if grant else 'revoked from'} {email} by {_current_email()}")
        _audit('editor_granted' if grant else 'editor_revoked', (get_employee(email) or {}).get('name') or email, email)
        return jsonify({'success': True, 'email': email, 'editor': grant or email in EDITOR_EMAILS})
    except Exception as e:
        safe_print(f"[API] Error setting editor: {e}")
        traceback.print_exc()   # D78-370: "the team has the details" is only true if they are logged
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


# ============================================================================
# ROUTES - AI GENERATION
# ============================================================================

@app.route('/api/generate-joke', methods=['POST'])
def generate_joke():
    """Generate 3 joke/pun options for the newsletter opener"""
    try:
        if not claude_client:
            return jsonify({"success": False, "error": 'AI writing is not available on this server.'}), 503

        data = json_body()
        month = data.get('month', datetime.now(CHICAGO_TZ).strftime('%B'))
        theme = data.get('theme', 'jewelry and insurance')

        safe_print(f"[API] Generating jokes for {month}, theme: {theme}")

        prompt = AI_PROMPTS['generate_joke'].format(month=month, theme=theme)

        response = claude_client.generate_content(
            prompt=prompt,
            system_prompt=BRITESIDE_SYSTEM_PROMPT,
            max_tokens=400,
            temperature=0.85,
        )

        jokes_text = response.get('content', '').strip()

        safe_print(f"[API] Jokes generated ({response.get('tokens', 0)} tokens, {response.get('latency_ms', 0)}ms)")

        return jsonify({
            "success": True,
            "jokes": jokes_text,
            "model": response.get('model', ''),
            "tokens": response.get('tokens', 0),
            "cost_estimate": response.get('cost_estimate', ''),
            "latency_ms": response.get('latency_ms', 0),
        })

    except Exception as e:
        safe_print(f"[API] Error generating jokes: {e}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@app.route('/api/generate-spotlight', methods=['POST'])
def generate_spotlight():
    """Generate an employee spotlight blurb"""
    try:
        if not claude_client:
            return jsonify({"success": False, "error": 'AI writing is not available on this server.'}), 503

        data = json_body()
        # D78-1863: a name that is not text reads as absent and meets the
        # refusal below; fun facts that are not text read as none given.
        name = clean_str(data.get('name'), 200)
        fun_facts = clean_str(data.get('fun_facts'), 2000)

        if not name:
            return jsonify({"success": False, "error": 'Give the teammate a name.'}), 400

        # Look up employee in the EMPLOYEES list
        employee = find_employee(name)
        if not employee:
            return jsonify({"success": False, "error": f"{name} is not on the roster."}), 404   # D78-2094

        # D78-1863: a seed or legacy record may carry no title or department;
        # each reads as empty instead of a KeyError behind a 500.
        emp_name = employee.get('name') or name
        emp_title = employee.get('title') or ''
        emp_dept = employee.get('department') or ''
        safe_print(f"[API] Generating spotlight for {emp_name} ({emp_dept})")

        prompt = AI_PROMPTS['generate_spotlight'].format(
            name=emp_name,
            title=emp_title,
            department=emp_dept,
            fun_facts=fun_facts if fun_facts else 'No fun facts provided',
        )

        response = claude_client.generate_content(
            prompt=prompt,
            system_prompt=BRITESIDE_SYSTEM_PROMPT,
            max_tokens=300,
            temperature=0.7,
        )

        spotlight_text = response.get('content', '').strip()

        safe_print(f"[API] Spotlight generated ({response.get('tokens', 0)} tokens, {response.get('latency_ms', 0)}ms)")

        return jsonify({
            "success": True,
            "spotlight": spotlight_text,
            "employee": {
                "name": emp_name,
                "title": emp_title,
                "department": emp_dept,
            },
            "model": response.get('model', ''),
            "tokens": response.get('tokens', 0),
            "cost_estimate": response.get('cost_estimate', ''),
            "latency_ms": response.get('latency_ms', 0),
        })

    except Exception as e:
        safe_print(f"[API] Error generating spotlight: {e}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


# Phrases that mean the model chatted at the user instead of rewriting. Any of
# these in the output (which should be pure newsletter text) marks it invalid,
# so assistant chatter can never reach a rendered - let alone sent - issue.
_REWRITE_CHATTER_MARKERS = (
    "happy to help", "i'd be happy", "i would be happy", "looks like",
    "appears to be", "placeholder", "garbled", "could you please",
    "please provide", "i notice", "i'm sorry", "i am sorry", "as an ai",
)


def _looks_like_chatter(text):
    low = (text or '').lower()
    return any(marker in low for marker in _REWRITE_CHATTER_MARKERS)


@app.route('/api/rewrite-content', methods=['POST'])
def rewrite_content():
    """General-purpose content rewrite endpoint.

    The model must answer in a strict JSON envelope ({"ok": ..., "rewritten":
    ...}). Anything else - a refusal, a clarifying question, unparseable
    output, or text that smells like assistant chatter - falls back to the
    ORIGINAL input with fallback=true, so broken rewrites can never land in a
    newsletter field (previously "I'd be happy to help rewrite that text..."
    could reach a sent issue)."""
    try:
        if not claude_client:
            return jsonify({"success": False, "error": 'AI writing is not available on this server.'}), 503

        data = json_body()
        content = data.get('content', '')
        tone = data.get('tone', 'fun and punny')

        if not content:
            return jsonify({"success": False, "error": 'Add the words to rewrite first.'}), 400

        safe_print(f"[API] Rewriting content ({len(content)} chars, tone: {tone})")

        prompt = (
            f"Rewrite the following text in a {tone} tone, keeping the same meaning and key information.\n\n"
            f"Original text:\n{content}\n\n"
            f"Requirements:\n"
            f"- Maintain the core message and facts\n"
            f"- Apply the requested tone consistently\n"
            f"- Keep it concise - aim for 2-3 sentences max, no filler\n\n"
            f"Answer with ONLY a JSON object, no markdown fences, in one of these two shapes:\n"
            f'{{"ok": true, "rewritten": "<the rewritten text>"}}\n'
            f'{{"ok": false}}\n\n'
            f"Return ok=false when the original text is placeholder text, gibberish, or too "
            f"short/garbled to rewrite meaningfully. Never ask questions, never explain, never "
            f"add any text outside the JSON object."
        )

        response = claude_client.generate_content(
            prompt=prompt,
            system_prompt=BRITESIDE_SYSTEM_PROMPT,
            max_tokens=500,
            temperature=0.7,
        )

        raw = response.get('content', '').strip()

        # Parse the envelope; every failure mode falls back to the original.
        rewritten = None
        try:
            parsed = json.loads(_strip_code_fences(raw))
            if isinstance(parsed, dict) and parsed.get('ok') is True:
                candidate = (parsed.get('rewritten') or '').strip()
                if candidate and not _looks_like_chatter(candidate):
                    rewritten = candidate
        except (ValueError, TypeError):
            # Model ignored the protocol. Accept the raw text only if it can't
            # be mistaken for chatter and isn't itself a JSON-ish fragment.
            if raw and not raw.startswith('{') and not _looks_like_chatter(raw):
                rewritten = raw

        fallback = rewritten is None
        if fallback:
            rewritten = content
            safe_print("[API] Rewrite fell back to original (unusable input or model chatter)")
        else:
            safe_print(f"[API] Content rewritten ({response.get('tokens', 0)} tokens, {response.get('latency_ms', 0)}ms)")

        return jsonify({
            "success": True,
            "rewritten": rewritten,
            "fallback": fallback,
            "original_length": len(content),
            "rewritten_length": len(rewritten),
            "model": response.get('model', ''),
            "tokens": response.get('tokens', 0),
            "cost_estimate": response.get('cost_estimate', ''),
            "latency_ms": response.get('latency_ms', 0),
        })

    except Exception as e:
        safe_print(f"[API] Error rewriting content: {e}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


# ============================================================================
# ROUTES - MEDIA UPLOAD
# ============================================================================

ALLOWED_IMAGE_TYPES = {'image/jpeg', 'image/png', 'image/gif', 'image/webp'}
ALLOWED_VIDEO_TYPES = {'video/mp4', 'video/quicktime', 'video/webm'}
# D79-13: what an event's photo folder takes. Phones shoot HEIC, and Drive
# keeps originals untouched, so the folder set adds HEIC and HEIF; the post
# pipeline's own types above stay exactly as they were.
EVENT_PHOTO_TYPES = ALLOWED_IMAGE_TYPES | {'image/heic', 'image/heif'} | ALLOWED_VIDEO_TYPES
# D78-1851: one extension per accepted type; upload_media names a stored file
# from this table and never from the sender's filename.
_EXT_FOR_MIME = {'image/jpeg': '.jpg', 'image/png': '.png', 'image/gif': '.gif', 'image/webp': '.webp',
                 'video/mp4': '.mp4', 'video/quicktime': '.mov', 'video/webm': '.webm'}
MAX_IMAGE_SIZE = 10 * 1024 * 1024   # 10MB
MAX_VIDEO_SIZE = 50 * 1024 * 1024   # 50MB
MAX_GIF_SIZE = 3 * 1024 * 1024      # 3MB hard cap for GIFs (no resize)

# Pillow + python-magic for the media section pipeline
# D78-2996 (SEC-1, security.md B9): a picture can be small on the wire and
# huge once unpacked (an image bomb). The upload reads the picture's own
# header first and refuses one above its cap before anything decodes it:
# 50 million pixels for every kind but a JPEG, 64 million for a JPEG, which
# is decoded at a reduced scale (Pillow's draft, in _optimize_image), so a
# 50 MP phone photo (8160x6144) or a 61 MP camera original still goes up
# and never unpacks whole. Pillow's own limit is set to the JPEG cap, and its
# warning there is made an error, so every other open in this process (event
# photo thumbnails in backend/drive.py, picture sizes in backend/feed.py)
# stops at 64 million too; Pillow's hard error at twice its limit stands
# whatever any library does with warnings.
MAX_IMAGE_PIXELS = 50_000_000
MAX_JPEG_PIXELS = 64_000_000
IMAGE_UNREADABLE = 'We could not read that photo. Send it again as a JPEG or PNG.'


def _too_many_pixels_sentence(cap):
    # SEC1-E1: 'Send a smaller copy.' (no 'of it'): at 320 the longer ending left
    # a lone 'it.' on a third line of the phone's Not uploaded sheet.
    # SEC1-E2: a no-break space (U+00A0) holds the number to its unit, so no
    # width ends a line on a bare '50' (the date formatter's rule for a time
    # and its zone).
    return 'That photo is too large to open here (more than %d megapixels). Send a smaller copy.' % (cap // 1_000_000)


try:
    from PIL import Image, ImageOps
    import io as _io
    import warnings as _warnings
    Image.MAX_IMAGE_PIXELS = MAX_JPEG_PIXELS
    _warnings.simplefilter('error', Image.DecompressionBombWarning)
    PIL_AVAILABLE = True
except Exception as _pil_err:
    PIL_AVAILABLE = False
    print(f"[WARNING] Pillow not available: {_pil_err}")

try:
    import magic as _magic
    MAGIC_AVAILABLE = True
except Exception as _magic_err:
    MAGIC_AVAILABLE = False
    # D78-117: say what the platform falls back to, so nobody reads this as
    # "uploads are unchecked". The built-in signature table below still
    # decides every upload's type from its bytes.
    print(f"[WARNING] python-magic not available: {_magic_err}. "
          "Uploads are typed by the built-in signature table instead.")


def _sniff_mime(file_bytes):
    """D78-117: the built-in signature table, so the magic-bytes rule holds on
    a host with no libmagic instead of degrading to "trust the uploader".
    Covers exactly the types the platform stores; anything else returns ''."""
    head = file_bytes[:32]
    if head.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if head.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if head.startswith(b'GIF87a') or head.startswith(b'GIF89a'):
        return 'image/gif'
    if head.startswith(b'RIFF') and head[8:12] == b'WEBP':
        return 'image/webp'
    if head.startswith(b'\x1aE\xdf\xa3'):
        return 'video/webm'
    if head[4:8] == b'ftyp':
        brand = head[8:12]
        # D79-13 / D78-2211: an ISO-media file is a HEIC or HEIF photo when its
        # brand says so. They used to read as MP4 video, so an iPhone photo
        # attached to a post was stored as a broken .mp4. A mif1/msf1 file
        # that also lists an AVIF brand is AVIF, which the platform does not take.
        box = file_bytes[8:min(len(file_bytes), max(16, int.from_bytes(file_bytes[0:4], 'big')))]
        brands = [box[i:i + 4] for i in range(0, len(box) - 3, 4)]
        if brand in (b'heic', b'heix', b'hevc', b'hevx', b'heim', b'heis', b'hevm', b'hevs'):
            return 'image/heic'
        if brand in (b'mif1', b'msf1'):
            if b'avif' in brands or b'avis' in brands:
                return ''
            return 'image/heic' if any(b in brands for b in (b'heic', b'heix', b'hevc', b'hevx')) else 'image/heif'
        if brand in (b'avif', b'avis'):
            return ''
        return 'video/quicktime' if brand in (b'qt  ', b'QT  ') else 'video/mp4'
    return ''


def _detect_mime(file_bytes):
    """The uploaded file's real type, read from its bytes. libmagic when the
    host has it, the built-in signature table otherwise. Returns '' when
    neither can name the type - the caller refuses the upload rather than
    believing the client's declared content type (D78-117)."""
    sniffed = _sniff_mime(file_bytes)
    if MAGIC_AVAILABLE:
        found = ''
        try:
            found = _magic.from_buffer(file_bytes[:2048], mime=True) or ''
        except Exception:
            found = ''
        # libmagic stays the preferred reader; the table stands in only when
        # libmagic cannot name a type the platform actually stores (some MP4
        # brands come back as application/octet-stream). Both read bytes, so
        # neither layer ever believes the client's declared type.
        if found in ALLOWED_IMAGE_TYPES or found in ALLOWED_VIDEO_TYPES:
            return found
        return sniffed or found
    return sniffed


# D78-760: the stored extension for an animated image kept as sent.
_ANIMATED_EXT = {'image/gif': '.gif', 'image/webp': '.webp', 'image/png': '.png'}


def _is_animated_image(file_bytes, detected_mime):
    """True when the bytes hold more than one frame (a GIF, an animated WebP,
    an APNG). Such a file is stored as sent, under the GIF size cap."""
    if detected_mime == 'image/gif':
        return True
    if not PIL_AVAILABLE:
        return False
    try:
        return bool(getattr(Image.open(_io.BytesIO(file_bytes)), 'is_animated', False))
    except Exception:
        return False


def _optimize_image(file_bytes, detected_mime):
    """Resize static images to max 1200x800, strip EXIF, re-encode.
    GIFs and every other animated image (an animated WebP included) are
    passed through untouched, to preserve the animation.
    Returns (processed_bytes, output_mime, ext).
    """
    if not PIL_AVAILABLE:
        return file_bytes, detected_mime, None

    if detected_mime == 'image/gif':
        return file_bytes, 'image/gif', '.gif'

    try:
        img = Image.open(_io.BytesIO(file_bytes))
        # D78-760: the animation rule is about animation, not the GIF
        # container. An animated WebP used to fall through to the JPEG
        # re-encode below, which keeps frame one and throws the rest away.
        if getattr(img, 'is_animated', False):
            return file_bytes, detected_mime, _ANIMATED_EXT.get(detected_mime)
        # D78-2996: a JPEG is decoded at the smallest scale (1/2, 1/4 or 1/8)
        # that still holds twice the 1200x800 box, so a 50 MP photo unpacks
        # to about 12 MP, never 50.
        if img.format == 'JPEG':
            img.draft('RGB', (2400, 1600))
        img.load()
        # D78-113: a phone stores a portrait shot as landscape pixels plus an
        # EXIF Orientation tag, and the re-encode below drops that tag. Bake
        # the rotation into the pixels FIRST, so the alpha probe and the
        # 1200x800 cap both read the upright picture and nothing is stored
        # lying on its side.
        try:
            img = ImageOps.exif_transpose(img) or img
        except Exception as e:
            safe_print(f"[MEDIA] EXIF orientation not applied: {e}")
        has_alpha = img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info)

        # Resize if larger than 1200x800 (preserve aspect)
        max_w, max_h = 1200, 800
        if img.width > max_w or img.height > max_h:
            img.thumbnail((max_w, max_h), Image.LANCZOS)

        out = _io.BytesIO()
        if has_alpha:
            img.save(out, format='PNG', optimize=True)
            return out.getvalue(), 'image/png', '.png'
        else:
            if img.mode != 'RGB':
                img = img.convert('RGB')
            img.save(out, format='JPEG', quality=85, optimize=True, progressive=True)
            return out.getvalue(), 'image/jpeg', '.jpg'
    except Exception as e:
        # D78-2996 (security.md F1): the original is never stored in its
        # place, because it still carries what the re-encode strips (where a
        # photo was taken, the device). The upload is refused instead.
        safe_print(f"[MEDIA] Pillow optimize failed, upload refused: {e!r}")
        raise ImageRefused(_too_many_pixels_sentence(MAX_JPEG_PIXELS if detected_mime == 'image/jpeg' else MAX_IMAGE_PIXELS)
                           if _is_bomb(e) else IMAGE_UNREADABLE)


class ImageRefused(Exception):
    """D78-2996: a picture the upload must refuse, with the sentence to show."""


def _is_bomb(exc):
    return PIL_AVAILABLE and isinstance(exc, (Image.DecompressionBombError, Image.DecompressionBombWarning))


def _pixel_refusal(file_bytes):
    """D78-2996: the refusal sentence when the picture's own header says it
    holds more pixels than its kind's cap (MAX_JPEG_PIXELS for a JPEG, which
    is decoded at a reduced scale; MAX_IMAGE_PIXELS for every other kind),
    else ''. Reads the header only; nothing is decoded. A GIF's own size is
    its blocks' (backend/faces.py gif_canvas, D84-B1's named verify of
    d84b2): Pillow grows a GIF's canvas whenever a later frame passes its
    header, so the header alone undercounts it; a GIF over MAX_GIF_SIZE is
    refused by its size right after and is never walked here."""
    if not PIL_AVAILABLE:
        return ''
    try:
        img = Image.open(_io.BytesIO(file_bytes))
        cap = MAX_JPEG_PIXELS if img.format == 'JPEG' else MAX_IMAGE_PIXELS
        w, h = img.size
        if img.format == 'GIF' and len(file_bytes) <= MAX_GIF_SIZE:
            grown = _faces.gif_canvas(file_bytes)
            if grown:
                w, h = max(w, grown[0]), max(h, grown[1])
        return _too_many_pixels_sentence(cap) if w * h > cap else ''
    except Exception as e:
        # Pillow's own wall (above MAX_JPEG_PIXELS) names the larger cap only
        # for a JPEG; any other kind was over its own, smaller cap already.
        if not _is_bomb(e):
            return ''
        return _too_many_pixels_sentence(MAX_JPEG_PIXELS if file_bytes[:3] == b'\xff\xd8\xff' else MAX_IMAGE_PIXELS)


@app.route('/api/admin/media/dedupe', methods=['POST'])
def media_dedupe():
    """Retroactive duplicate sweep (Required: post-fix too, not only at upload):
    hash every stored media file, keep the first copy of identical bytes,
    rewrite every reference (posts, reminders, profile photos and covers) to
    the kept URL, delete the extras, and fill media_index so the upload-time
    check knows about history. Editors and appointed platform admins only.

    D78-2008: the MODERATION hat (is_true_admin, B1.12 #36). The sweep
    rewrites and deletes media inside every group's posts, which is the
    moderation hat's key; a title-leader's organizing hat used to open it."""
    user = get_current_user()
    if not user:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    import backend.groups as _g
    if not (is_editor(user) or _g.is_true_admin(user)):
        return jsonify({'success': False, 'error': 'Only editors and appointed platform admins can run the media sweep.'}), 403
    # D78-1855: read for what it says ('false' is a real run, a word that is
    # neither yes nor no is refused); missing still means the real run.
    dry = as_bool_strict((request.get_json(silent=True) or {}).get('dry_run'), default=False)
    if dry is None:
        return jsonify({'success': False, 'error': 'Choose a preview scan or the real sweep, then try again.'}), 400
    if not gcs_client:
        # D78-1853: the outcome in people-language, never the vendor or the
        # word "credential" (D44-43); the technical reason is the log's.
        safe_print('[MEDIA] Dedupe sweep waiting: no Cloud Storage client on this server')
        return jsonify({'success': True, 'status': 'waiting',
                        'message': "The sweep runs once BriteSide's file storage is connected. Duplicate detection at upload time is already on."})
    import hashlib as _hl
    bucket = gcs_client.bucket(GCS_MEDIA_BUCKET)
    by_hash, url_map, removed, scanned = {}, {}, 0, 0
    for blob in bucket.list_blobs(prefix='media/'):
        scanned += 1
        _blob_bytes = blob.download_as_bytes()
        digest = _hl.sha256(_blob_bytes).hexdigest()
        url = f"https://storage.googleapis.com/{GCS_MEDIA_BUCKET}/{blob.name}"
        if digest in by_hash:
            url_map[url] = by_hash[digest]
        else:
            by_hash[digest] = url
            if firestore_client:
                # D81-01 (spec 1.9.1): the sweep fills a picture's size and
                # ground too, so history is known to the collage as well.
                _is_pic = blob.name.lower().rsplit('.', 1)[-1] in ('jpg', 'jpeg', 'png', 'gif', 'webp')
                firestore_client.collection('media_index').document(digest).set(
                    dict({'url': url, 'filename': blob.name.rsplit('/', 1)[-1], 'size': blob.size or 0,
                          'first_by': '', 'at': _now_iso()}, **(_upload_meta(_blob_bytes, True) if _is_pic else {})), merge=True)
    if dry:
        return jsonify({'success': True, 'status': 'preview', 'scanned': scanned,
                        'duplicates_found': len(url_map),
                        'duplicates': sorted(url_map.keys())[:50],
                        'message': f'{scanned} files scanned, {len(url_map)} exact duplicate files found. Nothing was changed; confirm to merge them (byte-for-byte identical files only).'})
    if url_map and firestore_client:
        from backend.feed import media_key as _mk, _dedupe_media, rekey_media_maps as _rekey_maps
        for snap in firestore_client.collection('posts').stream():
            d = snap.to_dict() or {}
            media = d.get('media') or []
            new = [url_map.get(u, u) for u in media]
            if new != media:
                # D67-01: a photo's reactions, comments and counts are keyed
                # by its URL - move them to the canonical URL's key, merging
                # when two copies collapse into one photo.
                rekey = {_mk(o): _mk(n) for o, n in zip(media, new) if o != n}
                mr = dict(d.get('media_reactions') or {})
                mc = dict(d.get('media_comment_counts') or {})
                for ok, nk in rekey.items():
                    if ok in mr:
                        tgt = mr.setdefault(nk, {})
                        for rname, who in (mr.pop(ok) or {}).items():
                            tgt[rname] = sorted(set((tgt.get(rname) or []) + (who or [])))
                    if ok in mc:
                        mc[nk] = int(mc.get(nk) or 0) + int(mc.pop(ok) or 0)
                new, caps = _dedupe_media(new, d.get('media_captions') or [])
                # FP22-R4 (D81-01): the post's sizes, grounds and focus points
                # are keyed by URL too. They move with the photo, in the same
                # write (update() replaces each map whole, so no key of the
                # merged file is left behind and the author's focus is kept).
                snap.reference.update(dict({'media': new, 'media_captions': caps,
                                            'media_reactions': mr, 'media_comment_counts': mc},
                                           **_rekey_maps(d, url_map, new)))
                if rekey:
                    for cs in snap.reference.collection('comments').stream():
                        ck = (cs.to_dict() or {}).get('media_key')
                        if ck in rekey:
                            cs.reference.update({'media_key': rekey[ck]})
        for snap in firestore_client.collection('reminders').stream():
            d = snap.to_dict() or {}
            if d.get('image') in url_map:
                snap.reference.update({'image': url_map[d['image']]})
        for snap in firestore_client.collection(EMPLOYEES_COLLECTION).stream():
            d = snap.to_dict() or {}
            patch = {}
            for f in ('photo_url', 'cover_url', 'cover_focus_for'):   # D81-01 (OT-20): the picture a cover position was set on follows its file
                if d.get(f) in url_map:
                    patch[f] = url_map[d[f]]
            if patch:
                snap.reference.set(patch, merge=True)
        for dup_url in url_map:
            try:
                bucket.blob(dup_url.split(f'{GCS_MEDIA_BUCKET}/', 1)[1]).delete()
                removed += 1
            except Exception as e:
                safe_print(f'[MEDIA] dedupe delete failed: {e}')
    return jsonify({'success': True, 'status': 'done', 'scanned': scanned,
                    'duplicates_removed': removed,
                    'message': f'{scanned} files scanned, {removed} duplicate files removed and every reference repointed.'})


def _upload_meta(stored_bytes, is_image):
    """D81-01 (spec 1.9.1, FP-22, absorbing LM-7): what the collage needs to
    know about a file the moment it is stored: {'w', 'h', 'dom'}. A picture
    is read from the bytes that were STORED (after the EXIF turn and the
    resize, so the pair is the one a browser will measure); a video cannot
    be decoded here, so its pair is the browser's own videoWidth and
    videoHeight, sent beside the file as the form fields w and h and kept
    only when both are whole numbers from 1 to 20000 and the shape is one a
    browser is believed for (1:4 to 4:1, backend/feed.browser_pair_ok, the
    heal's own rule, FP22-R2). {} when unknown: the renderer then gives a
    video a 16:9 slot."""
    from backend.feed import image_meta, browser_pair_ok
    if is_image:
        meta = image_meta(stored_bytes)
        if not meta:
            return {}
        out = {'w': meta[0], 'h': meta[1]}
        if meta[2]:
            out['dom'] = meta[2]
        return out
    try:
        w, h = int(request.form.get('w') or ''), int(request.form.get('h') or '')
    except (TypeError, ValueError):
        return {}
    return {'w': w, 'h': h} if browser_pair_ok([w, h]) else {}


def _media_bytes(url):
    """FP22-R2 (D81-01): the stored bytes of one of BriteSide's own media
    files, read by its public URL, or None (no storage on this server, not
    one of our buckets, the file is gone). backend/feed measures a picture
    from before sizes were kept through this, so a post's stored size is the
    server's own reading and never a viewer's word."""
    if not gcs_client or not own_storage_url(url):
        return None
    try:
        bucket_name, _sep, blob_name = url[len('https://storage.googleapis.com/'):].partition('/')
        if not bucket_name or not blob_name or '..' in blob_name.split('/'):
            return None
        return gcs_client.bucket(bucket_name).blob(blob_name).download_as_bytes()
    except Exception as e:
        safe_print(f"[MEDIA] stored file could not be read (non-fatal): {e}")
        return None


def _local_file_gone(url):
    """REL-DEV: True when url names a file this server keeps locally that is
    not there any more; False on every server whose files are in a bucket, and
    for any other address."""
    if not _storage_is_local() or not own_storage_url(url):
        return False
    try:
        bucket_name, _sep, name = url[len('https://storage.googleapis.com/'):].partition('/')
        return gcs_client.bucket(bucket_name).get_blob(name) is None
    except Exception as e:
        safe_print(f"[MEDIA] stored file could not be looked up (non-fatal): {e}")
        return False


# MEDIA-WALL: a stored file as the app hands it out. Its type comes from its
# name, which the upload door writes from the type its bytes were read as
# (D78-1851), so only a picture or a video is ever served, never a page. One
# answer carries at most STORED_FILE_PART bytes of a range, so a video plays
# and seeks on every phone with no whole file passing through memory (Cloud
# Run caps one answer at 32 MB); a file larger than that asked for whole is
# sent in parts of that size.
_MIME_FOR_EXT = dict({ext: mime for mime, ext in _EXT_FOR_MIME.items()}, **{'.jpeg': 'image/jpeg'})
STORED_FILE_PART = 4 * 1024 * 1024
STORED_FILE_MISSING = 'That file is not on BriteSide.'
_STORED_FILE_CSP = "default-src 'none'; style-src 'unsafe-inline'; sandbox"   # opened on its own, it runs nothing


def _stored_part(blob, start, stop, size):
    data = blob.download_as_bytes(start=start, end=stop - 1)
    if len(data) == size and stop - start != size:
        data = data[start:stop]   # a store that ignores the range answers the whole file
    return data


def _stored_file(bucket, name, public=False):
    """MEDIA-WALL: one file of media/ or user-photos/ in BriteSide's own
    buckets, with its type, its ETag (a 304 when the browser holds it) and a
    byte range when one is asked for (206). `public` is a sent newsletter's
    picture (email_photo), which a mail client's cache may keep; every other
    answer is the signed-in seat's own (private). A name outside those two
    folders, of another type or with a path trick in it is 404, like a file
    that is not there."""
    name = name or ''
    mime = _MIME_FOR_EXT.get(os.path.splitext(name)[1].lower())
    if (bucket not in own_buckets() or not mime or not name.startswith(MEDIA_FILE_FOLDERS) or len(name) > 1024
            or '\\' in name or any(p in ('', '.', '..') for p in name.split('/'))):
        return _api_error(404, STORED_FILE_MISSING)
    if not gcs_client:
        return _api_error(503, STORAGE_DOWN)
    try:
        blob = gcs_client.bucket(bucket).get_blob(name)
    except Exception as e:
        safe_print(f"[MEDIA] {bucket}/{name} could not be read: {e!r}")
        return _api_error(503, STORAGE_DOWN)
    size = int(getattr(blob, 'size', None) or 0) if blob is not None else 0
    if not size:
        return _api_error(404, STORED_FILE_MISSING)
    tag = str(getattr(blob, 'etag', None) or hashlib.sha1(('%s/%s:%d' % (bucket, name, size)).encode('utf-8')).hexdigest())
    head = {'Cache-Control': ('public' if public else 'private') +
                             (', max-age=31536000, immutable' if name.startswith('media/') else ', max-age=86400'),
            'Accept-Ranges': 'bytes', 'Content-Disposition': 'inline', 'Content-Security-Policy': _STORED_FILE_CSP}
    if not public:
        # REL-HOST: only BriteSide's own pages draw a signed-in seat's file. A dev
        # server asks this computer for no cookie, so without it a page on another
        # site could show a photo whose full name it knew (never read it).
        head['Cross-Origin-Resource-Policy'] = 'same-origin'
    if request.if_none_match.contains_weak(tag):
        resp = Response(status=304, headers=head)
        resp.set_etag(tag)
        return resp
    start, stop, status = 0, size, 200
    rng, cond = request.range, request.if_range
    if (rng is not None and rng.units == 'bytes' and len(rng.ranges) == 1
            and not cond.date and (cond.etag is None or cond.etag == tag)):
        span = rng.range_for_length(size)
        if span is None:
            return Response(status=416, headers={'Content-Range': 'bytes */%d' % size, 'Accept-Ranges': 'bytes'})
        start, stop, status = span[0], min(span[1], span[0] + STORED_FILE_PART), 206
    try:
        if request.method == 'HEAD':
            body = b''
        elif stop - start <= STORED_FILE_PART:
            body = _stored_part(blob, start, stop, size)
        else:
            body = (_stored_part(blob, at, min(stop, at + STORED_FILE_PART), size) for at in range(start, stop, STORED_FILE_PART))
    except Exception as e:
        safe_print(f"[MEDIA] {bucket}/{name} could not be read: {e!r}")
        return _api_error(503, STORAGE_DOWN)
    resp = Response(body, status=status, mimetype=mime, headers=head, direct_passthrough=not isinstance(body, bytes))
    resp.set_etag(tag)
    if status == 206:
        resp.headers['Content-Range'] = 'bytes %d-%d/%d' % (start, stop - 1, size)
    if isinstance(body, bytes):
        resp.headers['Content-Length'] = str(stop - start)   # a HEAD answer names the length a GET carries
    return resp


@app.route('/api/media/file/<bucket>/<path:name>')
def media_file(bucket, name):
    """MEDIA-WALL: a stored photo, video or roster face, opened only by a
    signed-in BriteCo seat (_auth_gate answers anyone else 401, and so does
    this route). Every API answer names a stored file by this address
    (_MediaJSON); the bucket itself is private."""
    if not get_current_user():
        return _api_error(401, 'Sign in to continue.')
    return _stored_file(bucket, name)


def _faces_of(raw):
    """D84 FD-1: (rectangles, why) of an upload's bytes as the upload door
    would store them (a still photo through the same resize pass, a video and
    a moving picture as sent), as backend/faces.py scan() answers: (None, why)
    when detection is off, no scan turn was free, or the bytes are not read.
    The D84-B1 security review: a picture its own header refuses at the door
    (_pixel_refusal) is never read here either, so the duplicate answer and
    the backfill hold the door's pixel wall too."""
    try:
        mime = _detect_mime(raw)
        if mime in ALLOWED_VIDEO_TYPES:
            return _faces.scan(raw, mime)
        if mime not in ALLOWED_IMAGE_TYPES:
            return None, 'unreadable'
        if _pixel_refusal(raw):
            return None, 'too large'
        animated = _is_animated_image(raw, mime)
        stored = raw
        if mime != 'image/gif' and not animated:
            stored, mime = _optimize_image(raw, mime)[:2]
        return _faces.scan(stored, mime, animated=animated or mime == 'image/gif')
    except Exception as e:   # ImageRefused (D78-2996) included: a file the door refuses is never read for faces
        safe_print(f"[FACES] scan skipped (non-fatal): {e}")
        return None, 'unreadable'


@app.route('/api/upload-media', methods=['POST'])
def upload_media():
    """Upload an image, gif, or video to GCS and return its public URL.
    Images are auto-resized and re-encoded via Pillow; GIFs and every other
    animated image are capped at 3MB and passed through untouched; videos
    are stored as-is. D81-01: the answer (the duplicate answer too) carries
    the stored file's w, h and dom, and media_index keeps them."""
    # D78-2077: a body over the ceiling is TOO LARGE on every server. The
    # storage check used to answer first, so a server without Cloud Storage
    # (every receiver, Dove's own) said 503 to a 53 MB upload and the 413
    # envelope that names the real limit never reached anyone there.
    if (request.content_length or 0) > app.config['MAX_CONTENT_LENGTH']:
        raise RequestEntityTooLarge()
    # D84 FC-1 (spec 12.1, security C1): nothing with a photo or a video is
    # published before the person has answered Photos of you. This is the door
    # every photo and video of a post, a comment, a chat or a desk note goes
    # through; an event's album has its own (backend/eventphotos.py), walled
    # the same way (the D84-B1 security review, F11). A store that cannot say
    # answers 503, never "no answer" (F8).
    _fw = _faces.wall((get_current_user() or {}).get('email', ''))
    if _fw:
        return _fw
    if not gcs_client:
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    try:
        # D78-2111: every refusal here is a sentence a person can act on
        # (it reaches them through _uploadMedia), never a fragment or a type.
        if 'file' not in request.files:
            return jsonify({'success': False, 'error': 'Pick a file to upload.'}), 400

        file = request.files['file']
        if not file.filename:
            return jsonify({'success': False, 'error': 'That file has no name. Pick it again.'}), 400

        file_data = file.read()
        if not file_data:
            return jsonify({'success': False, 'error': 'That file is empty. Pick another one.'}), 400
        # Duplicate detection (D4-02b): the same bytes uploaded again reuse the
        # stored file instead of costing storage twice. Index: media_index/{sha256}.
        import hashlib as _hl
        digest = _hl.sha256(file_data).hexdigest()
        if firestore_client:
            try:
                seen = firestore_client.collection('media_index').document(digest).get()
                prior = (seen.to_dict() or {}) if seen.exists else {}
                # REL-DEV: on a server that keeps its files itself, a file that is gone (the folder beside the store
                # deleted, or the store carried to another computer without it) is stored again, never linked to
                if prior.get('url') and not _local_file_gone(prior['url']):
                    safe_print(f"[MEDIA] Duplicate upload reused {prior['url']}")
                    # D81-01 (spec 1.9.1): the reused file answers with its
                    # size too. A record from before sizes were kept is
                    # healed here, from the same bytes put through the same
                    # pass that stored them the first time.
                    meta = {k: prior[k] for k in ('w', 'h', 'dom') if prior.get(k)}
                    # D84 FD-1 (spec 7.1): same bytes, same rectangles and the
                    # same count, whoever uploads them; a record from before
                    # the face finder is scanned here once and kept with its
                    # count (the D84-B1 security review, F3). A GIF picked from
                    # the GIF search is never read (F10), nor is a file a bound
                    # stopped before (faces_unread).
                    _dup_faces, _dup_count = prior.get('faces'), prior.get('face_count')
                    if isinstance(_dup_faces, list):
                        if not isinstance(_dup_count, int) or isinstance(_dup_count, bool):
                            _dup_count = _faces.face_count(_dup_faces) if len(_dup_faces) <= _faces.MAX_BOXES_FILE else None
                            if _dup_count is not None:
                                seen.reference.set({'face_count': _dup_count}, merge=True)
                    elif prior.get('picked') or _faces.is_picked_gif(prior.get('url')) or prior.get('faces_unread'):
                        _dup_faces, _dup_count = None, None
                    else:
                        _dup_faces, _dup_why = _faces_of(file_data)
                        _dup_fields = _faces.index_fields(_dup_faces, _dup_why, _now_iso())
                        if _dup_fields:
                            seen.reference.set(_dup_fields, merge=True)
                        _dup_count = _dup_fields.get('face_count')
                    if not (meta.get('w') and meta.get('h')):
                        _dup_mime = _detect_mime(file_data)
                        _dup_image = _dup_mime in ALLOWED_IMAGE_TYPES
                        _dup_bytes = file_data
                        if _dup_image and _dup_mime != 'image/gif':
                            _dup_bytes = _optimize_image(file_data, _dup_mime)[0]
                        meta = _upload_meta(_dup_bytes, _dup_image)
                        if meta:
                            seen.reference.set(meta, merge=True)
                    return jsonify(dict({'success': True, 'url': prior['url'], 'filename': prior.get('filename', ''),
                                         'duplicate': True, 'size': prior.get('size', len(file_data)),
                                         'faces': _dup_faces if isinstance(_dup_faces, list) else None,
                                         'face_count': _dup_count}, **meta))
            except Exception as e:
                safe_print(f"[MEDIA] dedup lookup failed (non-fatal): {e}")

        # The file's own bytes decide its type, never the client's declared
        # content type. D78-117: when neither libmagic nor the built-in
        # signature table can name the bytes, the upload is refused - the old
        # fallback to file.content_type let an HTML file be stored as a PNG.
        detected = _detect_mime(file_data)
        if not detected:
            return jsonify({'success': False, 'error': 'We could not read that file\'s type. Send a JPEG, PNG, GIF, WEBP, MP4, MOV or WEBM.'}), 400
        is_image = detected in ALLOWED_IMAGE_TYPES
        is_video = detected in ALLOWED_VIDEO_TYPES
        is_gif = detected == 'image/gif'

        if not is_image and not is_video:
            # D78-2111: the detected type stays in the log; the person reads
            # what BriteSide takes.
            safe_print(f"[MEDIA] upload refused, type {detected}")
            return jsonify({'success': False, 'error': 'That file type cannot go on BriteSide. Send a JPEG, PNG, GIF, WEBP, MP4, MOV or WEBM.'}), 400

        # D78-760: an animated WebP (or APNG) keeps its frames, so it is held
        # to the same no-resize budget a GIF is. Without the cap, keeping its
        # bytes would open a resize-free path for a large file.
        # D78-2996: an image bomb is refused before any pass below opens it
        # (a GIF and a moving picture included, which are stored as sent).
        _pixels_no = _pixel_refusal(file_data) if is_image else ''
        if _pixels_no:
            return jsonify({'success': False, 'error': _pixels_no}), 400
        is_animated = is_image and _is_animated_image(file_data, detected)

        # Size gates
        if is_gif and len(file_data) > MAX_GIF_SIZE:
            return jsonify({'success': False, 'error': f'That GIF is too large. The limit is {MAX_GIF_SIZE // (1024*1024)}MB.'}), 400   # D78-2111
        if is_animated and not is_gif and len(file_data) > MAX_GIF_SIZE:
            return jsonify({'success': False, 'error': f'That moving image is too large. The limit is {MAX_GIF_SIZE // (1024*1024)}MB.'}), 400
        max_size = MAX_IMAGE_SIZE if is_image else MAX_VIDEO_SIZE
        if len(file_data) > max_size:
            limit_mb = max_size // (1024 * 1024)
            return jsonify({'success': False, 'error': f'That {"photo" if is_image else "video"} is too large. The limit is {limit_mb}MB.'}), 400   # D78-2111

        # Pillow optimize for static images (not gifs, not videos)
        final_data = file_data
        final_mime = detected
        final_ext = None
        if is_image and not is_gif:
            try:
                final_data, final_mime, final_ext = _optimize_image(file_data, detected)
            except ImageRefused as refused:   # D78-2996
                return jsonify({'success': False, 'error': str(refused)}), 400

        if not final_ext:
            # D78-1851: the stored name comes from the type the BYTES were
            # detected as, never from the sender's filename, so a name such
            # as 'clip.mp4" onerror="x' or 'clip.html' can never reach the
            # storage path or the public URL.
            final_ext = _EXT_FOR_MIME.get(final_mime, '.jpg' if is_image else '.mp4')

        month_prefix = datetime.now(CHICAGO_TZ).strftime('%Y-%m')
        unique_name = f"{uuid.uuid4().hex}{final_ext}"
        blob_path = f"media/{month_prefix}/{unique_name}"

        bucket = gcs_client.bucket(GCS_MEDIA_BUCKET)
        blob = bucket.blob(blob_path)
        blob.upload_from_string(final_data, content_type=final_mime)

        public_url = f"https://storage.googleapis.com/{GCS_MEDIA_BUCKET}/{blob_path}"
        safe_print(f"[MEDIA] Uploaded {blob_path} ({len(final_data)} bytes, was {len(file_data)})")
        meta = _upload_meta(final_data, is_image)   # D81-01 (spec 1.9.1): w, h and dom of the stored file
        # D84 FD-1 (spec 7.1): where the faces sit in the STORED file, as
        # rectangles only (backend/faces.py), with their count worked out once
        # (the D84-B1 security review, F3); none when detection is off on this
        # server or no scan turn was free, so a later upload of the same bytes
        # or the backfill scans them then; faces_unread with its reason when a
        # bound stopped the scan (F1, F2), so nothing reads that file again.
        found_faces, _faces_why = _faces.scan(final_data, final_mime, animated=is_animated)
        face_meta = _faces.index_fields(found_faces, _faces_why, _now_iso())
        if firestore_client:
            try:
                firestore_client.collection('media_index').document(digest).set(
                    dict({'url': public_url, 'filename': unique_name, 'size': len(final_data), 'first_by': (get_current_user() or {}).get('email', ''), 'at': _now_iso()}, **meta, **face_meta))
            except Exception as e:
                safe_print(f"[MEDIA] dedup index failed (non-fatal): {e}")

        return jsonify(dict({
            'success': True,
            'url': public_url,
            'filename': unique_name,
            'type': 'gif' if is_gif else ('image' if is_image else 'video'),
            'size': len(final_data),
            'original_size': len(file_data),
            'mime': final_mime,
            'faces': found_faces,   # D84 FD-1: the uploader's own file's rectangles; never on a post
            'face_count': face_meta.get('face_count'),   # D84 FD-1 (spec 7.2): what the post writer's faces chip says, None when not read
        }, **meta))

    except HTTPException:
        # D78-119: werkzeug raises RequestEntityTooLarge while it parses the
        # multipart body, which happens inside this try. Re-raising lets the
        # 413 handler answer "That request is too large" instead of the
        # generic 500 that told people the platform had broken.
        raise
    except Exception as e:
        safe_print(f"[MEDIA UPLOAD ERROR] {str(e)}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


# ---------------------------------------------------------------------------
# Helpers for OG / YouTube preview (SSRF-safe URL fetching)
# ---------------------------------------------------------------------------

import ipaddress as _ipaddress
import socket as _socket
from urllib.parse import urlparse as _urlparse, parse_qs as _parse_qs, urljoin as _urljoin

try:
    from bs4 import BeautifulSoup as _BeautifulSoup
    BS4_AVAILABLE = True
except Exception as _bs4_err:
    BS4_AVAILABLE = False
    print(f"[WARNING] beautifulsoup4 not available: {_bs4_err}")

MEDIA_FETCH_TIMEOUT = 5
MEDIA_FETCH_MAX_BYTES = 2 * 1024 * 1024
from backend import featured_sync as _robot   # FEED-LIVE (featlive3b): the one fetcher that names itself a robot


def _public_addresses(hostname):
    """Every address hostname resolves to, in the resolver's order, or []
    when it does not resolve or any one of them is not publicly routable."""
    if not hostname:
        return []
    try:
        infos = _socket.getaddrinfo(hostname, None)
    except (_socket.gaierror, UnicodeError):
        return []
    out = []
    for info in infos:
        ip = info[4][0]
        try:
            addr = _ipaddress.ip_address(ip)
        except ValueError:
            return []
        # FEED-LIVE (briteside-security, 2026-11-14): only a globally routable address passes. 100.64.0.0/10,
        # the shared address space of carrier-grade NAT, is neither private nor global, so the list alone let
        # a redirect hop reach it before the final check; the list stays beside it, since ipaddress calls
        # multicast (224.0.0.0/4, ff00::/8) and NAT64 (64:ff9b::/96, reserved here) global. 6to4
        # (2002::/16) carries an IPv4 address inside it, a private one too, and this Python calls it global.
        if not addr.is_global or addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved or addr.is_multicast or addr.is_unspecified \
                or (addr.version == 6 and addr.sixtofour is not None):
            return []
        # NET-V6 (ipv6wall1; briteside-security's review of featsources1, 2026-11-21): ipaddress's own tables are
        # not the same on every Python, so these ranges decide on every release. Python 3.9 (the local venv's) calls
        # site-local fec0::/10, the documentation block 3fff::/20 and most of 192.0.0.0/24 global, and later
        # releases call parts of 2001::/23 global and judge an IPv4-mapped address by the IPv4 inside it. An IPv6
        # address passes only inside 2000::/3, the one block IANA gives to global unicast (so never a mapped,
        # compatible or NAT64 form, unique-local, link-local, site-local, multicast or reserved), and never in a
        # special block there: 2001::/23 (Teredo among it), 6to4, and 2001:db8::/32 and 3fff::/20 (documentation).
        # 192.0.0.0/24, the IETF's protocol assignments, never passes.
        if addr.version == 4:
            walled = addr in _ipaddress.ip_network('192.0.0.0/24')
        else:
            walled = addr not in _ipaddress.ip_network('2000::/3') or any(
                addr in _ipaddress.ip_network(n) for n in ('2001::/23', '2002::/16', '2001:db8::/32', '3fff::/20'))
        if walled:
            return []
        if ip not in out:
            out.append(ip)
    return out


def _is_public_host(hostname):
    """Resolve hostname and confirm every returned IP is publicly routable."""
    return bool(_public_addresses(hostname))


def _connected_peer_is_public(resp):
    """Post-connect SSRF check (D30-R2): before the body is read, confirm
    the socket actually connected to a public address - closing the
    resolve-then-re-resolve window a DNS-rebinding host could slip
    through. Only meaningful while the connection is still held (body
    unread); returns False when the peer cannot be read. NET-V6 (ipv6wall1):
    the peer is judged by the wall itself, _public_addresses on the peer's
    address (a literal address answers as itself, so nothing is looked up),
    so the two never disagree. is_global alone let multicast, site-local
    fec0::/10, 3fff::/20, most of 192.0.0.0/24, the reserved blocks and the
    6to4, NAT64 and IPv4-compatible forms of an IPv4 address, a private one
    too, through."""
    try:
        sock = resp.raw.connection.sock       # plain http
        if hasattr(sock, 'socket'):
            sock = sock.socket                # TLS wrapper
        peer = sock.getpeername()[0]
        return bool(_public_addresses(peer))
    except Exception:
        return False


class _PinnedNameAdapter(_HTTPAdapter):
    """SEC-3 (security.md F2): the connection goes to the address that was
    checked, while TLS still names the host (SNI) and checks the
    certificate against that name, never against the address."""
    def __init__(self, hostname):
        self._name = hostname
        super().__init__(max_retries=0)

    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
        pool_kwargs['server_hostname'] = self._name
        pool_kwargs['assert_hostname'] = self._name
        super().init_poolmanager(connections, maxsize, block=block, **pool_kwargs)


def _safe_fetch(url):
    """A link preview's read, through BriteSide's one robot (FEED-LIVE featlive3b; Required 2026-11-15: the app's
    operations never affect the BriteCo site's own visit statistics): backend/featured_sync.py fetch() with its
    'preview' purpose names the robot (BriteSideBot/1.0), obeys the
    site's robots.txt, never asks a BriteCo host on any hop (a lookalike spelling and a wrapper included), checks
    every hop's address and the connected peer with _public_addresses and _connected_peer_is_public (the address
    checked is the address connected to, SEC-3 F2, TLS keeping the name), follows at most 3 redirects, reads the
    page's head at most (MEDIA_FETCH_MAX_BYTES) and keeps one wall-clock deadline for the whole read
    (featured_sync.PREVIEW_DEADLINE, robots.txt inside it). (status, the bytes read, content type), or
    featured_sync.FetchError."""
    status, body, hdrs, _final = _robot.fetch(
        url, purpose='preview', cap=MEDIA_FETCH_MAX_BYTES, stop=b'</head>', partial=True,
        headers={'Accept': 'text/html,application/xhtml+xml;q=0.9,*/*;q=0.1'},
        deadline=time.monotonic() + _robot.PREVIEW_DEADLINE)
    return status, body, (hdrs or {}).get('content-type', '')


def _extract_og(html_text, base_url):
    """Extract Open Graph and basic metadata tags from an HTML page."""
    result = {'title': '', 'description': '', 'image': '', 'site_name': '', 'url': base_url}
    if not BS4_AVAILABLE:
        return result
    try:
        soup = _BeautifulSoup(html_text, 'lxml')
    except Exception:
        soup = _BeautifulSoup(html_text, 'html.parser')

    def meta(prop_or_name):
        tag = soup.find('meta', attrs={'property': prop_or_name}) or soup.find('meta', attrs={'name': prop_or_name})
        return (tag.get('content') or '').strip() if tag else ''

    result['title'] = meta('og:title') or (soup.title.string.strip() if soup.title and soup.title.string else '')
    result['description'] = meta('og:description') or meta('description') or meta('twitter:description')
    result['image'] = meta('og:image') or meta('twitter:image')
    result['site_name'] = meta('og:site_name')
    og_url = meta('og:url')
    if og_url:
        result['url'] = og_url
    return result


TENOR_API_KEY = os.environ.get('TENOR_API_KEY', '')
if '...' in TENOR_API_KEY:
    TENOR_API_KEY = ''   # template placeholder, never a key (D30-R2)


def _tenor_search(q, sticker=False):
    """One Tenor search for GIFs and stickers (stickers add searchfilter)."""
    if not TENOR_API_KEY:
        # D44-43 (the iOS recording): users saw an env-var name in red. The
        # sentence speaks to people now; the plumbing stays in the docs.
        what = 'Stickers light up' if sticker else 'GIF search lights up'
        return jsonify({'success': False,
                        'error': what + ' as soon as the office connects the GIF service. Everything else works today.'}), 503
    q = (q or '').strip()[:80]
    if not q:
        return jsonify({'success': False, 'error': 'Type something to search for.'}), 400
    params = {'key': TENOR_API_KEY, 'q': q, 'limit': 24, 'media_filter': 'gif,tinygif', 'contentfilter': 'medium'}
    if sticker:
        params['searchfilter'] = 'sticker'
    try:
        resp = http_requests.get('https://tenor.googleapis.com/v2/search', params=params, timeout=8)
        results = (resp.json() or {}).get('results', [])
        gifs = []
        for r in results:
            media = r.get('media_formats') or {}
            full = (media.get('gif') or {}).get('url')
            tiny = (media.get('tinygif') or {}).get('url') or full
            if full:
                gifs.append({'url': full, 'preview': tiny})
        return jsonify({'success': True, 'gifs': gifs})
    except Exception as e:
        safe_print(f"[MEDIA] Tenor search failed: {e}")
        return jsonify({'success': False, 'error': 'The search did not work. Try again.'}), 502


@app.route('/api/media/gif-search')
def gif_search():
    return _tenor_search(request.args.get('q'))


@app.route('/api/media/sticker-search')
def sticker_search():
    return _tenor_search(request.args.get('q'), sticker=True)


from backend.mascot import mascot_svg as _mascot_svg   # Brite the gem v4 (backend/mascot.py)


@app.route('/api/media/mascot')
def mascot_list():
    """The sticker pack's sets, The Guardians' poses first. Real art dropped
    into static/mascot/ (see its README) wins over the drawn placeholder, pose
    by pose. ART-HD (D78-2762): 'sets' is the sticker picker's catalogue
    (backend.feed.STICKER_SETS) with only what can be shown: a pose once its art
    is in, any other sticker once its cut is on disk; 'tenor' says whether the
    outside sticker search is connected, so the picker never offers a search
    that cannot answer. ART-HD2 (D78-2812): each set is {key, name, stickers,
    icon}, its icon the key of the one whole sticker its tab shows (any key of
    the catalogue whose art is on disk, else the set's first shown sticker);
    no set carries a crop."""
    art = {p: bool(_mascot_art_file(p)) for p in MASCOT_POSES}
    sets = []
    for skey, name, icon, items in STICKER_SETS:
        shown = [{'key': k, 'label': label, 'words': words} for k, label, words in items
                 if (art[k] if k in art else bool(_sticker_cut(k, '')))]
        if shown:
            ok = art[icon] if icon in art else bool(_sticker_cut(icon, ''))
            sets.append({'key': skey, 'name': name, 'stickers': shown, 'icon': icon if ok else shown[0]['key']})   # ART-HD2 (D78-2812): the tab's whole sticker
    return jsonify({'success': True, 'poses': list(MASCOT_POSES),
                    'urls': ['/api/media/mascot/' + p for p in MASCOT_POSES],
                    'art': art, 'sets': sets, 'tenor': bool(TENOR_API_KEY)})


_MASCOT_ART_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'mascot')
_MASCOT_ART_EXTS = (('webp', 'image/webp'), ('gif', 'image/gif'), ('png', 'image/png'), ('svg', 'image/svg+xml'))
# ART-HD (D78-2762): the cuts the picker and every sticker message are served from, written by the
# cut (static/mascot/README.md): <key>.webp at 512px, <key>-256.webp and <key>-128.webp, and
# manifest.json, which keeps each pose's master sha256. A pose's cut is served only while
# static/mascot/<pose>.png is still the master it was cut from, so a pose dropped in later wins at
# once (sent whole until it is cut again), and an animated drop-in (.webp or .gif) always wins.
_STICKER_CUT_DIR = os.path.join(_MASCOT_ART_DIR, 'cut')
_STICKER_SIZES = {'256': '-256', '128': '-128'}   # anything else asks for the 512px default
_sticker_manifest = None   # (mtime_ns, {key: master sha256})
_master_sha = {}   # path -> (mtime_ns, size, sha256)


def _sticker_masters():
    """{pose: the sha256 of the master its cut was made from}, read again only when manifest.json
    changes; {} when it is missing or unreadable (every pose is then sent whole)."""
    global _sticker_manifest
    path = os.path.join(_STICKER_CUT_DIR, 'manifest.json')
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return {}
    state = _sticker_manifest
    if state is None or state[0] != mtime:
        try:
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
            masters = {k: str(v.get('master_sha256') or '') for k, v in (data.get('stickers') or {}).items()
                       if k in MASCOT_POSES and isinstance(v, dict)}
        except (OSError, ValueError, AttributeError) as e:
            safe_print(f"[MASCOT] static/mascot/cut/manifest.json could not be read: {e!r}")
            masters = {}
        state = _sticker_manifest = (mtime, masters)
    return state[1]


def _file_sha(path):
    """A master's sha256, computed once per (mtime, size)."""
    try:
        st = os.stat(path)
    except OSError:
        return ''
    hit = _master_sha.get(path)
    if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2]
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    _master_sha[path] = (st.st_mtime_ns, st.st_size, h.hexdigest())
    return _master_sha[path][2]


def _sticker_cut(key, size, master=None):
    """The cut file for an allowlisted sticker key at a size ('256', '128', else 512), or None.
    With a pose's master path, the cut counts only while that master is the one it was cut from."""
    if key not in STICKER_KEYS:
        return None
    path = os.path.join(_STICKER_CUT_DIR, key + _STICKER_SIZES.get(size or '', '') + '.webp')
    if not os.path.isfile(path):
        return None
    if master is not None:
        want = _sticker_masters().get(key)
        if not want or _file_sha(master) != want:
            return None
    return path


def _mascot_art_file(pose):
    """The dropped-in art for a pose (animated formats first), or None."""
    if pose not in MASCOT_POSES:
        return None
    for ext, mime in _MASCOT_ART_EXTS:
        path = os.path.join(_MASCOT_ART_DIR, pose + '.' + ext)
        if os.path.isfile(path):
            return path, mime
    return None


def _mascot_break_art(pose):
    """D79-03's break pages show the same pose art the app does; ART-HD: its 512px cut while the master
    is the one it was cut from (a break page draws it at 144px, 288 pixels on a 2x screen, D78-2764),
    else the art file itself."""
    art = _mascot_art_file(pose)
    if art and art[1] in ('image/png', 'image/svg+xml'):
        cut = _sticker_cut(pose, '', master=art[0])
        if cut:
            return cut, 'image/webp'
    return art


_breakpage._deps['mascot_art'] = _mascot_break_art   # D79-03: the server's break pages show the same pose art the app does


@app.route('/api/media/mascot/<pose>')
@app.route('/api/media/mascot/<pose>.svg')
@app.route('/api/media/mascot/<pose>.png')
def mascot_sticker(pose):
    """Best available sticker for the pose: the art file if present, else the
    drawn SVG placeholder. Same URL either way, so posts never break when the
    art lands. ART-HD (D78-2762): any key of the catalogue (backend.feed.
    STICKER_KEYS) is served from its cut, ?s=256 or ?s=128 for the picker's
    small sizes and 512px otherwise; a pose prefers an animated drop-in, then
    its cut while the master is unchanged, then the master itself."""
    pose = (pose or '').strip().lower()
    size = (request.args.get('s') or '').strip()
    art = _mascot_art_file(pose)
    if art and art[1] in ('image/png', 'image/svg+xml'):
        cut = _sticker_cut(pose, size, master=art[0])
        if cut:
            art = (cut, 'image/webp')
    elif not art and pose not in MASCOT_POSES:
        cut = _sticker_cut(pose, size)
        art = (cut, 'image/webp') if cut else None
    if art:
        resp = send_file(art[0], mimetype=art[1], max_age=3600)
        resp.headers['Cache-Control'] = 'public, max-age=3600'
        return resp
    svg = _mascot_svg(pose)
    if not svg:
        return jsonify({'success': False, 'error': 'That sticker does not exist.'}), 404
    resp = Response(svg, mimetype='image/svg+xml')
    resp.headers['Cache-Control'] = 'public, max-age=3600'
    return resp


# ACH-A4 (D82-01): the five D79-39 ladders and their medals are retired into the 25 achievements;
# backend/achievements.py serves the catalogue and the art in bundles (/api/media/achievements, .../art).
# One object also has its own address, an image like any other (a link, a notification, the email).
_BADGE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'badges')


@app.route('/api/media/badge/<stem>')
@app.route('/api/media/badge/<stem>.svg')
def badge_art(stem):
    """ACH-A4: one achievement at one step as its SVG (static/badges/<key>-<n>.svg, written by
    local-only/tools/badge_art.py). Only a stem the manifest names is ever served, so no file path is
    built from what a request sends; a day in the browser's cache."""
    cat = achievements_mod.catalogue()
    if not cat:
        return _api_error(503, 'The achievements could not be read. Try again in a moment.')
    stem = (stem or '').strip().lower()
    if stem not in cat['stems'] or not os.path.isfile(os.path.join(_BADGE_DIR, stem + '.svg')):
        return _api_error(404, 'There is no such achievement art.')
    resp = send_file(os.path.join(_BADGE_DIR, stem + '.svg'), mimetype='image/svg+xml', max_age=86400)
    resp.headers['Cache-Control'] = 'public, max-age=86400'
    return resp


@app.route('/api/media/faces', methods=['GET'])
def media_faces():
    """D84 FD-1 (spec 7.2): how many faces the finder saw in each file the
    post writer holds, for its faces chip on a draft or a scheduled post opened
    again (a fresh upload's own answer carries its count). ?u=<url>, up to
    eight (a post's photos and videos); counts only, never a rectangle or a
    name: the number kept on the file's media_index row when its rectangles
    were written (face_count), never worked out again here (the D84-B1
    security review, F3). A file BriteSide never stored, never read for faces,
    or a picked GIF answers null."""
    if not get_current_user():
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    out = {}
    for u in request.args.getlist('u')[:8]:
        u = clean_str(u, 2000)
        if not u or u in out:
            continue
        out[u] = None
        stored = media_in(u)   # MEDIA-WALL: the page names a file by the app's address; its row keeps the bucket's
        if not firestore_client or not own_storage_url(stored) or _faces.is_picked_gif(stored):
            continue
        try:
            for snap in firestore_client.collection('media_index').where('url', '==', stored).limit(1).stream():
                n = (snap.to_dict() or {}).get('face_count')
                out[u] = n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else None
        except Exception as e:
            safe_print(f"[FACES] count lookup failed (non-fatal): {e}")
    return jsonify({'success': True, 'faces': out})


@app.route('/api/media/faces-backfill', methods=['POST'])
def media_faces_backfill():
    """D84 FD-1 (spec 7.1, 25.7): the face finder reaches the files uploaded
    before it existed. Every media_index row without faces is read from
    storage and scanned once, its rectangles and their count kept on the row
    (backend/faces.py backfill). The D84-B1 security review (F9): {limit}
    files a call (default and most 200); no file is started after 45 s (the pass
    answers more: true, and the next call goes on from there); one pass at a
    time in a process (a second call answers 409). Editors and appointed
    platform admins only (the moderation hat, as the media sweep)."""
    user = get_current_user()
    if not user:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    import backend.groups as _g
    if not (is_editor(user) or _g.is_true_admin(user)):
        return jsonify({'success': False, 'error': 'Only editors and appointed platform admins can scan old photos for faces.'}), 403
    try:
        limit = max(1, min(_faces.BACKFILL_MAX, int((request.get_json(silent=True) or {}).get('limit') or _faces.BACKFILL_MAX)))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Give the number of files to scan as a whole number.'}), 400
    if not firestore_client:
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    if not _faces.available():
        return jsonify({'success': False, 'error': 'The face finder is not installed on this server yet.'}), 503
    if not _faces.backfill_begin():
        return jsonify({'success': False, 'error': _faces.BACKFILL_BUSY_MSG}), 409
    try:
        res = _faces.backfill(firestore_client.collection('media_index').stream(), _media_bytes, _faces_of, _now_iso, limit=limit)
    except Exception as e:
        safe_print(f"[FACES] the backfill stopped (non-fatal): {e}")
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    finally:
        _faces.backfill_end()
    gifs = res['gifs_unread']
    return jsonify(dict(res, success=True,
                        message=(f'{gifs} GIF{"" if gifs == 1 else "s"} of unknown origin left unscanned (a picked GIF is never read for faces).' if gifs else '')))


_TENOR_MEDIA_HOSTS = ('media.tenor.com', 'c.tenor.com')
GIF_IMPORT_MAX_BYTES = 8 * 1024 * 1024   # SEC-3: the imported GIF's cap, read in pieces


@app.route('/api/media/gif-import', methods=['POST'])
def gif_import():
    """Copy a chosen Tenor GIF into our own media bucket so feed posts keep
    their same-pipeline-only media rule. Tenor hosts only; size-capped."""
    url = clean_str(json_body().get('url'), 2000)   # D78-152
    host = _urlparse(url).hostname or ''
    if not url.startswith('https://') or host not in _TENOR_MEDIA_HOSTS:
        return jsonify({'success': False, 'error': 'Only GIFs from Tenor can be added here.'}), 400
    # D78-2077: the request is judged before the storage check (a 400 on every server).
    if not gcs_client:
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    try:
        # SEC-3 (security.md B11): the GIF is read in pieces and given up past
        # its cap (a declared size over it is refused unread), never read
        # whole into memory first; a redirect is followed only to Tenor's own
        # media hosts over https (at most 3), never to wherever it points.
        fetch_url, resp = url, None
        for _hop in range(4):
            # SEC-3 (review of B11): the bytes counted are the bytes sent, never
            # a compressed piece that grows past the cap as it is read.
            resp = http_requests.get(fetch_url, timeout=10, stream=True, allow_redirects=False,
                                     headers={'Accept-Encoding': 'identity'})
            if not (resp.is_redirect or resp.is_permanent_redirect):
                break
            nxt = _urljoin(fetch_url, resp.headers.get('Location', ''))
            resp.close()
            resp = None
            if _hop == 3 or not nxt.startswith('https://') or (_urlparse(nxt).hostname or '') not in _TENOR_MEDIA_HOSTS:
                break
            fetch_url = nxt
        if resp is None or resp.status_code != 200:
            if resp is not None:
                resp.close()
            return jsonify({'success': False, 'error': 'That GIF could not be fetched. Try another one.'}), 502
        if (resp.headers.get('Content-Encoding') or 'identity').strip().lower() != 'identity':
            resp.close()
            return jsonify({'success': False, 'error': 'That GIF could not be fetched. Try another one.'}), 502
        too_big = False
        try:
            too_big = int(resp.headers.get('Content-Length') or 0) > GIF_IMPORT_MAX_BYTES
        except ValueError:
            pass
        buf = bytearray()
        if not too_big:
            for chunk in resp.iter_content(chunk_size=65536):
                buf.extend(chunk)
                if len(buf) > GIF_IMPORT_MAX_BYTES:
                    too_big = True
                    break
        resp.close()
        data = bytes(buf)
        if too_big:
            return jsonify({'success': False, 'error': 'That GIF is too large. Pick a smaller one.'}), 400
        if not data:
            return jsonify({'success': False, 'error': 'That GIF could not be fetched. Try another one.'}), 502
        month_prefix = datetime.now(CHICAGO_TZ).strftime('%Y-%m')
        # D84 FD-1 (spec 7.1): a picked GIF is not an upload and is never scanned for faces. Its file name says so
        # (faces.PICKED_GIF_PREFIX), and its media_index row is written here with picked: true, which the media
        # sweep's merge keeps and the faces backfill skips.
        _name = f"{_faces.PICKED_GIF_PREFIX}{uuid.uuid4().hex}.gif"
        blob_path = f"media/{month_prefix}/{_name}"
        bucket = gcs_client.bucket(GCS_MEDIA_BUCKET)
        blob = bucket.blob(blob_path)
        blob.upload_from_string(data, content_type='image/gif')
        public_url = f"https://storage.googleapis.com/{GCS_MEDIA_BUCKET}/{blob_path}"
        if firestore_client:
            try:
                _gref = firestore_client.collection('media_index').document(hashlib.sha256(data).hexdigest())
                if not _gref.get().exists:   # a person's own upload of the same bytes keeps its row
                    _gref.set({'url': public_url, 'filename': _name, 'size': len(data), 'picked': True,
                               'first_by': (get_current_user() or {}).get('email', ''), 'at': _now_iso()})
            except Exception as e:
                safe_print(f"[MEDIA] GIF index failed (non-fatal): {e}")
        return jsonify({'success': True, 'url': public_url})
    except http_requests.RequestException as e:
        # D78-947: Tenor not answering is the same 502 the bad-status branch
        # above gives, not a 500 that blames our side.
        safe_print(f"[MEDIA] GIF import: Tenor did not answer: {e}")
        return jsonify({'success': False, 'error': 'That GIF could not be fetched. Try another one.'}), 502
    except Exception as e:
        safe_print(f"[MEDIA] GIF import failed: {e}")
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


# SEC-2 (security.md F3; the design director's ruling of 2026-11-07): a
# preview made is kept by its exact address for ten minutes on this worker,
# so the same link asked for again, by anyone, never fetches the stranger's
# page twice. A refusal is never kept (the page may answer next time). The
# preview of a public page is the same for everyone, so nobody's data is in it.
import threading as _og_threading
_OG_CACHE = {}          # url -> (made at, og)
_OG_CACHE_TTL = 600
_OG_CACHE_MAX = 512
_OG_CACHE_LOCK = _og_threading.Lock()


def _og_cached(url):
    with _OG_CACHE_LOCK:
        hit = _OG_CACHE.get(url)
        if hit and time.time() - hit[0] < _OG_CACHE_TTL:
            return hit[1]
        _OG_CACHE.pop(url, None)
        return None


def _og_keep(url, og):
    with _OG_CACHE_LOCK:
        _OG_CACHE.pop(url, None)
        while len(_OG_CACHE) >= _OG_CACHE_MAX:
            _OG_CACHE.pop(next(iter(_OG_CACHE)))
        _OG_CACHE[url] = (time.time(), og)


_OG_OWN = 'That link is on brite.co, so BriteSide does not open it.'
# NL-ACCOUNTS: one of BriteCo's own accounts, by its name: the link preview's own words below (written out there, where
# the smoke suite reads every refusal's sentence), held to one sentence by nlaccounts1-NL-ACCOUNTS.py
_OG_OWN_ACCOUNT = 'That link is on %s, so BriteSide does not open it.'
# TOOLS-EXEMPT: a page of one of BriteCo's own tools (featured_sync.OWN_TOOLS, BriteShadow) is linked, never read, so the
# link preview takes its address with nothing read from it and these words, naming the tool, say what to write
_OG_TOOL = "That link is on %s, BriteCo's own tool, so BriteSide links to it without opening it. Write its title and description below."


def own_link_refusal(url, home=''):
    """NL-ACCOUNTS (Required 2026-11-15: the app's operations never affect or skew BriteCo's own statistics, its social
    media accounts' included, and no other address is covered): the link preview's
    own sentence for an address that opens a page on brite.co or on one of BriteCo's own social media accounts, read
    by backend/featured_sync.py's one list (own_link and own_account: a lookalike spelling and any wrapper read as the
    browser reads them), else ''. Nothing is asked of any host. home is BriteSide's own host (_own_home): BriteSide's
    own pages are BriteSide, never refused, though its live address may sit under brite.co (PUBLIC_BASE_URL).
    TOOLS-EXEMPT (Required 2026-11-16): an address on one of
    BriteCo's own tools under brite.co (featured_sync.tool_link, BriteShadow) is never refused either: the newsletter's
    boxes, its issue and its drafts take it like an outside address, and nothing here asks it for anything."""
    u = url.strip() if isinstance(url, str) else ''
    if not u:
        return ''
    try:
        if not _robot.own_link(u):
            return ''
        if home and _robot.host_of(_robot.direct(u)) == home:
            return ''
        if _robot.tool_link(u):
            return ''   # TOOLS-EXEMPT: one of BriteCo's own tools may be linked
        account = _robot.own_account(u)
    except Exception as e:   # the list's readers never raise; an address they cannot read is never one of ours
        safe_print(f"[OWN LINK] unread: {e!r}")
        return ''
    return (_OG_OWN_ACCOUNT % account) if account else _OG_OWN


def _own_home():
    """BriteSide's own host as an address names it: the request's (PUBLIC_BASE_URL pins it on a live server)."""
    try:
        return _robot.host_of('//' + (request.host or ''))
    except Exception:
        return ''


@app.route('/api/media/link-check')
def media_link_check():
    """NL-ACCOUNTS: one address an editor typed into the newsletter builder (a picture's Link URL, a social post's
    Original post URL, a special section's Image URL), judged without opening it: 200 when BriteSide may link it (an
    outside address, BriteSide's own, and, TOOLS-EXEMPT, one of BriteCo's own tools such as BriteShadow), 400 with the
    link preview's own sentence when it opens brite.co or one of BriteCo's own social media accounts
    (own_link_refusal). An address typed without its https:// is judged as one."""
    url = (request.args.get('url') or '').strip()
    if not url:
        return jsonify({'success': False, 'error': 'Paste the link first.'}), 400
    if not re.match(r'^[a-z][a-z0-9+.-]*:', url, re.I):
        url = 'https://' + url.lstrip('/')
    words = own_link_refusal(url, _own_home())
    if words:
        return jsonify({'success': False, 'error': words}), 400
    return jsonify({'success': True})


@app.route('/api/media/og-preview')
def media_og_preview():
    """Fetch a URL and return its Open Graph / meta preview data (kept by
    address for ten minutes, _og_cached). FEED-LIVE (featlive3b): a BriteCo
    address (a lookalike spelling or a wrapper that carries one included) is
    refused before anything is looked up, and every other read goes through
    the robot (_safe_fetch). featlive3c: so is one of BriteCo's own social
    media accounts, in words that name it. TOOLS-EXEMPT (Required 2026-11-16:
    tools may be linked): a page of one
    of BriteCo's own tools (featured_sync.tool_link, BriteShadow) is taken
    without being opened: nothing is asked of it, the answer holds the page
    and the tool's name with unread true, and said (_OG_TOOL) asks the
    editor to write the card's title and description."""
    url = (request.args.get('url') or '').strip()
    if not url:
        return jsonify({'success': False, 'error': 'Paste the link first.'}), 400
    if _robot.own_link(url):
        tool = _robot.tool_link(url)
        if tool:
            # TOOLS-EXEMPT: no robot reads a tool, so the card is the page's address (a wrapper peeled, every parameter as
            # typed) and the tool's name, and its words are the editor's
            page = _robot.direct(url)
            if not _robot.clean_url(page):
                return jsonify({'success': False, 'error': 'That link cannot be previewed. Paste a public web address that starts with https://.'}), 400
            return jsonify({'success': True, 'unread': True, 'said': _OG_TOOL % tool,
                            'og': {'title': '', 'description': '', 'image': '', 'site_name': tool, 'url': page}})
        account = _robot.own_account(url)
        if account:
            # featlive3c (Required 2026-11-15): one of BriteCo's own social
            # media accounts is refused the same way, by its name (featured_sync.OWN_ACCOUNTS)
            return jsonify({'success': False, 'error': 'That link is on %s, so BriteSide does not open it.' % account}), 400
        return jsonify({'success': False, 'error': _OG_OWN}), 400
    kept = _og_cached(url)
    if kept is not None:
        return jsonify({'success': True, 'og': kept})
    try:
        status, body, ctype = _safe_fetch(url)
        # D78-1852: every refusal here is a crafted sentence the editor reads
        # under the link box; the technical reason goes to the server log.
        if status >= 400:
            safe_print(f"[MEDIA OG] source answered {status}")
            return jsonify({'success': False, 'error': 'That page answered with an error, so there is nothing to preview.'}), 502
        if 'text/html' not in (ctype or '').lower():
            safe_print(f"[MEDIA OG] not an HTML page: {ctype!r}")
            return jsonify({'success': False, 'error': 'That address is not a web page, so there is nothing to preview.'}), 400
        data = _extract_og(body.decode('utf-8', errors='replace'), url)
        # NL-ACCOUNTS: the page may name brite.co or one of BriteCo's own accounts as its address (a repost's canonical
        # link) or its picture; the preview links the page that was read and shows no picture there
        if own_link_refusal(data.get('url')):
            data['url'] = url
        if own_link_refusal(data.get('image')):
            data['image'] = ''
        _og_keep(url, data)
        return jsonify({'success': True, 'og': data})
    except _robot.FetchError as fe:
        safe_print(f"[MEDIA OG] the robot did not read it: {fe.kind} {fe.detail}")   # D78-1852: the reason stays in the log
        if fe.kind == 'own':      # a redirect onto brite.co or one of its accounts: refused at that hop, nothing asked there
            if fe.account:
                return jsonify({'success': False, 'error': 'That link is on %s, so BriteSide does not open it.' % fe.account}), 400
            return jsonify({'success': False, 'error': _OG_OWN}), 400
        if fe.kind == 'short':
            return jsonify({'success': False, 'error': "Paste the page's own address, not a short link."}), 400
        if fe.kind == 'robots':
            return jsonify({'success': False, 'error': 'That site asks robots not to read this page, so there is nothing to preview.'}), 400
        if fe.kind == 'busy':
            return jsonify({'success': False, 'error': 'That site asked BriteSide to wait a moment. Try again in a minute.'}), 502
        if fe.kind in ('unreachable', 'timeout', 'refused'):
            return jsonify({'success': False, 'error': 'That page did not answer. Check the address and try again.'}), 502
        return jsonify({'success': False, 'error': 'That link cannot be previewed. Paste a public web address that starts with https://.'}), 400
    except ValueError as ve:
        safe_print(f"[MEDIA OG] refused: {ve}")   # D78-1852: the reason stays in the log
        return jsonify({'success': False, 'error': 'That link cannot be previewed. Paste a public web address that starts with https://.'}), 400
    except http_requests.RequestException as e:
        # D78-947: an unreachable, slow or redirect-looping page is the
        # ADDRESS's problem, not ours: a 502 in words that point at the link,
        # never the 500 "Preview failed" that blamed the server.
        safe_print(f"[MEDIA OG] source did not answer: {e}")
        return jsonify({'success': False, 'error': 'That page did not answer. Check the address and try again.'}), 502
    except Exception as e:
        safe_print(f"[MEDIA OG ERROR] {e}")
        return jsonify({'success': False, 'error': 'The preview could not be made this time. Try again in a moment.'}), 500   # D78-1852


def _extract_youtube_id(url):
    """Pull the 11-char YouTube video ID out of any of the common URL shapes."""
    if not url:
        return None
    try:
        parsed = _urlparse(url)
    except Exception:
        return None
    host = (parsed.hostname or '').lower()
    if host in ('youtu.be',):
        return parsed.path.lstrip('/').split('/')[0] or None
    if 'youtube.com' in host:
        qs = _parse_qs(parsed.query)
        if 'v' in qs and qs['v']:
            return qs['v'][0]
        # /embed/<id>, /shorts/<id>, /live/<id>
        parts = [p for p in parsed.path.split('/') if p]
        if len(parts) >= 2 and parts[0] in ('embed', 'shorts', 'live', 'v'):
            return parts[1]
    return None


def _resolve_youtube_thumbnail(video_id):
    """Return the best available YouTube thumbnail URL. Falls back when maxres is missing."""
    for variant in ('maxresdefault', 'hqdefault', 'mqdefault', '0'):
        candidate = f"https://i.ytimg.com/vi/{video_id}/{variant}.jpg"
        try:
            head = http_requests.head(candidate, timeout=MEDIA_FETCH_TIMEOUT, allow_redirects=True)
            if head.status_code == 200:
                return candidate
        except Exception:
            continue
    return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"


@app.route('/api/media/youtube')
def media_youtube():
    """Resolve a YouTube URL to a thumbnail + title via oEmbed. NL-ACCOUNTS: an address on BriteCo's own YouTube
    channel, on another of BriteCo's own accounts or on brite.co (own_link_refusal) is refused in the link preview's
    own sentence before anything is asked; a video whose oEmbed answer names BriteCo's own channel as its author is
    refused there, before its pictures are asked for, and nothing of it is kept or linked."""
    url = (request.args.get('url') or '').strip()
    if not url:
        return jsonify({'success': False, 'error': 'Paste the link first.'}), 400
    words = own_link_refusal(url)
    if words:
        return jsonify({'success': False, 'error': words}), 400
    video_id = _extract_youtube_id(url)
    if not video_id or not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
        return jsonify({'success': False, 'error': 'That is not a YouTube address. Paste the link from youtube.com or youtu.be.'}), 400   # D78-1852
    try:
        title, author = '', ''
        try:
            oembed = http_requests.get(
                'https://www.youtube.com/oembed',
                params={'url': f'https://www.youtube.com/watch?v={video_id}', 'format': 'json'},
                timeout=MEDIA_FETCH_TIMEOUT,
            )
            if oembed.status_code == 200:
                said = oembed.json()
                title = said.get('title', '')
                author = said.get('author_url') or ''
        except Exception:
            pass
        words = own_link_refusal(author)
        if words:
            safe_print(f"[MEDIA YT] {video_id} is a video of BriteCo's own channel: refused")
            return jsonify({'success': False, 'error': words}), 400
        thumbnail = _resolve_youtube_thumbnail(video_id)
        return jsonify({
            'success': True,
            'video_id': video_id,
            'title': title,
            'thumbnail': thumbnail,
            'url': f'https://www.youtube.com/watch?v={video_id}',
        })
    except Exception as e:
        safe_print(f"[MEDIA YT ERROR] {e}")
        return jsonify({'success': False, 'error': 'The preview could not be made this time. Try again in a moment.'}), 500   # D78-1852


# ============================================================================
# ROUTES - GAME / PUZZLE
# ============================================================================

@app.route('/api/generate-game', methods=['POST'])
def generate_game():
    """Generate a monthly game/puzzle using AI"""
    try:
        if not claude_client:
            return jsonify({"success": False, "error": 'AI writing is not available on this server.'}), 503

        data = json_body()
        game_type = data.get('type', 'word_scramble')
        context = data.get('context', '')
        month = data.get('month', datetime.now(CHICAGO_TZ).strftime('%B'))

        safe_print(f"[API] Generating {game_type} game for {month}")

        prompt = AI_PROMPTS.get('generate_game', '').format(
            game_type=game_type,
            context=context,
            month=month,
        )

        response = claude_client.generate_content(
            prompt=prompt,
            system_prompt=BRITESIDE_SYSTEM_PROMPT,
            max_tokens=800,
            temperature=0.8,
        )

        game_text = response.get('content', '').strip()

        # The model is asked for raw JSON but sometimes wraps it in ```json fences
        # or truncates at the token cap. Strip fences and validate here so the
        # frontend gets clean JSON (or a clear parse_ok=false) instead of silently
        # saving a blank game.
        cleaned = _strip_code_fences(game_text)
        parsed = None
        parse_ok = False
        try:
            parsed = json.loads(cleaned)
            parse_ok = True
        except (ValueError, TypeError):
            pass

        safe_print(f"[API] Game generated ({response.get('tokens', 0)} tokens, parse_ok={parse_ok})")

        return jsonify({
            "success": True,
            "game_content": cleaned,
            "game": parsed,
            "parse_ok": parse_ok,
            "model": response.get('model', ''),
            "tokens": response.get('tokens', 0),
            "cost_estimate": response.get('cost_estimate', ''),
        })

    except Exception as e:
        safe_print(f"[API] Error generating game: {e}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


def _store_game_answer(month, year, answer, game_type):
    """Write games/<month>-<year>.json, the file /api/get-previous-game reads
    when the NEXT issue's builder reaches its game step. `month` is a
    lowercase month name and `year` an int, both already judged by the
    caller. D78-1859: /api/save-game-answer and the publish of a sent issue
    both write through here, so the file has one shape."""
    blob_name = f"games/{month}-{year}.json"
    game_data = {
        'month': month,
        'year': year,
        'type': game_type,
        'answer': answer,
        'savedAt': datetime.now(CHICAGO_TZ).isoformat(),
    }
    bucket = gcs_client.bucket(GCS_DRAFTS_BUCKET)
    bucket.blob(blob_name).upload_from_string(json.dumps(game_data), content_type='application/json')
    safe_print(f"[GAME] Saved answer for {month} {year}")
    return blob_name


def _issue_game_answer(issue, payload):
    """D78-1859: the game a SENT issue carried, as (month, year, answer, type),
    or None when the issue had no game or its month and year cannot name a
    file. The payload is what went out; the draft's own game block is the
    fallback for a publish that carries no payload."""
    game = None
    if isinstance(payload, dict):
        game = payload.get('game') if isinstance(payload.get('game'), dict) else None
    else:
        g = issue.get('game')
        if isinstance(g, dict) and g.get('enabled'):
            game = g
    answer = (game or {}).get('answer')
    if isinstance(answer, str):
        answer = answer.strip()
    if not answer:
        return None
    month = str(issue.get('month') or (payload or {}).get('month') or '').strip().lower()
    if month not in {n.lower() for n in MONTH_NAMES.values()}:
        return None
    raw_year = issue.get('year') if issue.get('year') not in (None, '') else (payload or {}).get('year')
    year = -1 if isinstance(raw_year, bool) else as_int(raw_year, lo=2000, hi=2100, default=-1)
    if year < 0:
        return None
    draft_game = issue.get('game') if isinstance(issue.get('game'), dict) else {}
    game_type = clean_str(draft_game.get('type') or (game or {}).get('type'), 60)
    return month, year, answer, game_type


@app.route('/api/save-game-answer', methods=['POST'])
def save_game_answer():
    """Save game answer to GCS for next month's reveal"""
    try:
        data = json_body()
        # D78-152: the saved file is NAMED from the month and year, so those
        # arrive as words and a number or as nothing, never as a list. The
        # answer itself is stored as given, whatever shape a game needs.
        month = clean_str(data.get('month'), 40).lower()
        # D78-943: the file is named from these two, so the month must be one
        # of the twelve names and a sent year a real issue year (a missing
        # year is this year), or nothing is written.
        if month not in {n.lower() for n in MONTH_NAMES.values()}:
            return jsonify({'success': False, 'error': 'Pick a month.'}), 400
        raw_year = data.get('year')
        if raw_year is None or raw_year == '':
            year = datetime.now(CHICAGO_TZ).year
        else:
            year = -1 if isinstance(raw_year, bool) else as_int(raw_year, lo=2000, hi=2100, default=-1)
            if year < 0:
                return jsonify({'success': False, 'error': 'Pick an issue year from 2000 to 2100.'}), 400
        answer = data.get('answer', '')
        game_type = clean_str(data.get('type'), 60)
        # D78-2077: the month and year are judged before the storage check,
        # so a bad request is a 400 on every server.
        if not gcs_client:
            return jsonify({'success': False, 'error': STORAGE_DOWN}), 503

        blob_name = _store_game_answer(month, year, answer, game_type)   # D78-1859: one writer
        return jsonify({'success': True, 'file': blob_name})

    except Exception as e:
        safe_print(f"[GAME SAVE ERROR] {str(e)}")
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@app.route('/api/get-previous-game', methods=['GET'])
def get_previous_game():
    """Load previous month's game answer from GCS"""
    # D78-700: the request is judged BEFORE the storage check, so the same
    # call answers the same way on every server - a missing or impossible
    # month is a 400 whether or not a storage client happens to exist.
    # D78-951: a missing, unreadable (?month=abc), zero or thirteenth month
    # and a year outside 1970 to 2100 all get the sentence the calendar
    # already speaks for the same mistake. 'abc' used to be told "Month
    # parameter required" although a month was sent, and a junk year fell
    # silently to this year.
    month_num = as_int(request.args.get('month'), lo=1, hi=12, default=0)
    raw_year = request.args.get('year')
    year = (datetime.now(CHICAGO_TZ).year if raw_year is None or raw_year == ''
            else as_int(raw_year, lo=1970, hi=2100, default=0))
    if not month_num or not year:
        return jsonify({'success': False, 'error': 'Pick a month from 1 to 12 and a year from 1970 to 2100.'}), 400
    if not gcs_client:
        return jsonify({'success': True, 'game': None})
    try:
        # Calculate previous month
        if month_num == 1:
            prev_month_num = 12
            prev_year = year - 1
        else:
            prev_month_num = month_num - 1
            prev_year = year

        prev_month_name = MONTH_NAMES.get(prev_month_num, '').lower()
        blob_name = f"games/{prev_month_name}-{prev_year}.json"

        bucket = gcs_client.bucket(GCS_DRAFTS_BUCKET)
        blob = bucket.blob(blob_name)

        if not blob.exists():
            return jsonify({'success': True, 'game': None})

        game_data = json.loads(blob.download_as_text())
        return jsonify({'success': True, 'game': game_data})

    except Exception as e:
        safe_print(f"[GAME LOAD ERROR] {str(e)}")
        return jsonify({'success': True, 'game': None})


# ============================================================================
# ROUTES - EMAIL ART (D79-10)
# ============================================================================
# The newsletter's moving art: the brand set committed under static/email/
# (drawn by backend/email_art.py) and the band colour computed for an issue.
# Public, like the brand set's own files under /static/email/ (STATIC-WALL's
# public list), because mail clients and Gmail's image proxy fetch them
# without a session (see _auth_gate).

try:
    from backend import email_art as _email_art
except Exception as _email_art_err:   # Pillow missing: the route answers 503, the app still boots
    _email_art = None
    safe_print(f"[EMAIL ART] disabled: {_email_art_err!r}")

import tempfile as _tempfile
import threading as _threading

_EMAIL_ART_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'email')
_EMAIL_ART_CACHE_MAX = 64                       # files kept in the render cache
_EMAIL_ART_CACHE_CONTROL = 'public, max-age=31536000, immutable'
_EMAIL_ART_MIME = {'.gif': 'image/gif', '.png': 'image/png'}
_EMAIL_ART_LOCK = _threading.Lock()             # one render at a time per process
# New renders a caller with no session may start, per instance: a sent
# issue names only a few pictures and each is cached after its first fetch,
# so this budget binds only someone inventing colour pairs to burn CPU.
_EMAIL_ART_ANON_RENDERS, _EMAIL_ART_ANON_WINDOW = 30, 600


def _email_art_cache_dir():
    """The render cache: our own folder under the system temp dir (outside
    the tree, so nothing to ignore in git or Docker). None when it cannot be
    made or is not ours, so a file someone else planted is never served."""
    d = os.path.join(_tempfile.gettempdir(), 'briteside-email-art')
    try:
        os.makedirs(d, mode=0o700, exist_ok=True)
        if hasattr(os, 'getuid') and os.stat(d).st_uid != os.getuid():
            return None
        return d
    except OSError:
        return None


def _email_art_mtime(path):
    try:
        return os.stat(path).st_mtime
    except OSError:
        return 0


def _email_art_trim(d):
    """At most 64 files: the least recently served go first."""
    try:
        paths = [os.path.join(d, n) for n in os.listdir(d) if not n.startswith('.')]
    except OSError:
        return
    if len(paths) <= _EMAIL_ART_CACHE_MAX:
        return
    paths.sort(key=_email_art_mtime)
    for p in paths[:len(paths) - _EMAIL_ART_CACHE_MAX]:
        try:
            os.remove(p)
        except OSError:
            pass


def _email_art_read(d, key):
    """Bytes of a cached picture (marking it served), or None."""
    if not d:
        return None
    path = os.path.join(d, key)
    try:
        with open(path, 'rb') as fh:
            data = fh.read()
        os.utime(path, None)
        return data or None
    except OSError:
        return None


def _email_art_write(d, key, data):
    """Write atomically (a temp name, then a rename), so a reader in another
    worker never sees half a file."""
    if not d:
        return
    tmp = os.path.join(d, '.%s.%d.%d.tmp' % (key, os.getpid(), _threading.get_ident()))
    try:
        with open(tmp, 'wb') as fh:
            fh.write(data)
        os.replace(tmp, os.path.join(d, key))
    except OSError as exc:
        safe_print(f"[EMAIL ART] could not cache {key}: {exc!r}")
        try:
            os.remove(tmp)
        except OSError:
            pass


def _email_art_bytes_response(data, mime):
    resp = Response(data, mimetype=mime)
    resp.headers['Cache-Control'] = _EMAIL_ART_CACHE_CONTROL
    resp.set_etag(hashlib.sha1(data).hexdigest()[:20])
    return resp.make_conditional(request)


@app.route('/email-art/<path:name>')
def email_art(name):
    """D79-10: the newsletter's art, public and cached for a year.

    - The brand set (confetti-birthdays, icon-anniversaries/-game/-punchline,
      each .gif with its first-frame .png) is served from static/email/; a
      file missing from a deploy is rendered on first request (about a second)
      and cached in <temp>/briteside-email-art/ (at most 64 files, the least
      recently served removed first).
    - band-<hex6>.png is the 1x1 band colour that keeps the masthead navy in
      the Gmail apps' dark mode.
    - D78-2832: a retired hero name, in an issue already sent, answers with
      the house for its band (a square PNG), never a broken picture.
    Any other name is 404. The ?v= fingerprint asset_url adds is ignored here."""
    if _email_art is None:
        return jsonify({'success': False, 'error': 'Pictures cannot be drawn on this server right now.'}), 503
    name = name or ''
    retired = _email_art.retired_hero_band(name)
    if retired:
        resp = send_file(os.path.join(_EMAIL_ART_DIR, _newsletter.house_file(retired)), mimetype='image/png', max_age=31536000)
        resp.headers['Cache-Control'] = _EMAIL_ART_CACHE_CONTROL
        return resp
    if not _email_art.is_valid(name):
        return jsonify({'success': False, 'error': 'That picture does not exist.'}), 404
    mime = _EMAIL_ART_MIME[name[-4:]]
    if name in _email_art.STATIC_NAMES:
        path = os.path.join(_EMAIL_ART_DIR, name)
        if os.path.isfile(path):
            resp = send_file(path, mimetype=mime, max_age=31536000)
            resp.headers['Cache-Control'] = _EMAIL_ART_CACHE_CONTROL
            return resp
        # a brand file missing from this deploy is drawn like a computed one
    if name.startswith('band-'):
        return _email_art_bytes_response(_email_art.render(name)[name], mime)
    cache = _email_art_cache_dir()
    key = _email_art.VERSION + '-' + name
    data = _email_art_read(cache, key)
    if data:
        return _email_art_bytes_response(data, mime)
    if get_current_user() is None and not _rate_ok('email-art-render', _EMAIL_ART_ANON_RENDERS, _EMAIL_ART_ANON_WINDOW, shared=False):
        resp = jsonify({'success': False, 'error': 'Too many new pictures were asked for at once. Try again in a few minutes.'})
        resp.headers['Retry-After'] = '120'
        return resp, 429
    if not _EMAIL_ART_LOCK.acquire(timeout=30):
        return jsonify({'success': False, 'error': 'The picture is still being drawn. Try again in a moment.'}), 503
    try:
        data = _email_art_read(cache, key)       # another request may have drawn it while we waited
        if not data:
            drawn = _email_art.render(name)      # the GIF and its still come from one render
            for fname, blob in drawn.items():
                _email_art_write(cache, _email_art.VERSION + '-' + fname, blob)
            if cache:
                _email_art_trim(cache)
            data = drawn[name]
    except Exception as exc:
        safe_print(f"[EMAIL ART] {name} could not be drawn: {exc!r}")
        return jsonify({'success': False, 'error': 'The picture could not be drawn right now.'}), 503
    finally:
        _EMAIL_ART_LOCK.release()
    return _email_art_bytes_response(data, mime)


# MEDIA-WALL (Required 2026-11-28): a sent issue's pictures show
# in every inbox as they always did. At the send, each address of a stored
# file in the mail becomes /email-art/photo/<signature>/<bucket>/<name>
# (_email_photos), public like the rest of /email-art/ for mail clients and
# Gmail's image proxy, which carry no session. The signature is the server's
# own (from FLASK_SECRET_KEY), so an address opens the one picture an issue
# was sent with and nothing else in the bucket.
import hmac as _hmac
from urllib.parse import unquote as _unquote


def _email_photo_sig(bucket, name):
    key = hashlib.sha256(b'briteside email photo\x00' + str(app.secret_key or '').encode('utf-8')).digest()
    return _hmac.new(key, ('%s/%s' % (bucket, name)).encode('utf-8'), hashlib.sha256).hexdigest()[:32]


def _email_photos(html, base):
    """MEDIA-WALL: the mail's every address of a stored file (a post's photo,
    a roster face), the bucket's or the app's own on this host (an address an
    editor copied from BriteSide into a picture field), as its public, signed
    /email-art/photo/ address."""
    buckets = own_buckets()
    if not buckets or not isinstance(html, str) or not ('https://storage.googleapis.com/' in html or base + '/api/media/file/' in html):
        return html
    rx = re.compile(r'(?:https://storage\.googleapis\.com/|%s/api/media/file/)(%s)/((?:%s)[A-Za-z0-9._~@+%%/-]+)' % (
        re.escape(base), '|'.join(re.escape(b) for b in buckets), '|'.join(re.escape(f) for f in MEDIA_FILE_FOLDERS)))
    return rx.sub(lambda m: '%s/email-art/photo/%s/%s/%s' % (
        base, _email_photo_sig(m.group(1), _unquote(m.group(2))), m.group(1), m.group(2)), html)


@app.route('/email-art/photo/<sig>/<bucket>/<path:name>')
def email_photo(sig, bucket, name):
    """MEDIA-WALL: a picture a sent newsletter carries, for any mail client,
    signed in or not. Only an address the send signed opens, and only a file
    of media/ or user-photos/ (_stored_file); anything else is 404."""
    if not _hmac.compare_digest(str(sig or ''), _email_photo_sig(bucket, name)):
        return jsonify({'success': False, 'error': 'That picture does not exist.'}), 404
    return _stored_file(bucket, name, public=True)


# ============================================================================
# ROUTES - EMAIL RENDERING & SENDING
# ============================================================================

def _strip_hidden_section_rows(html):
    """Remove every <tr style="display: none;"> block, matching its own
    closing </tr> by depth (rows nest tables with their own rows).

    D78-770: every hidden row, not only the movable data-sec sections. The
    Company Update cards 2 to 5, the joke teaser and the punchline rows are
    gated by their own display tokens without data-sec, so they used to
    ship inside the sent HTML (a mail client that ignores display:none
    showed empty cards and "The Punchline..." over nothing). The strip runs
    after substitution, so a row meant to show carries table-row and is
    never touched."""
    out = []
    pos = 0
    pattern = re.compile(r'<tr\b[^>]*style="display:\s*none;?"[^>]*>', re.I)
    tag = re.compile(r'<(/?)tr\b[^>]*>', re.I)
    while True:
        m = pattern.search(html, pos)
        if not m:
            out.append(html[pos:])
            break
        out.append(html[pos:m.start()])
        depth = 1
        i = m.end()
        while depth and i < len(html):
            t = tag.search(html, i)
            if not t:
                i = len(html)
                break
            depth += -1 if t.group(1) else 1
            i = t.end()
        pos = i
    return ''.join(out)


@app.route('/api/render-email', methods=['POST'])
def render_email():
    """Render one newsletter issue (D79-10).

    The request is validated here (every D78 input guard: a null or wrongly
    typed field is an absent one, a month number is 1 to 12 or a 400), and
    backend/newsletter.py builds the issue from the ONE template in the look
    the picker names (its stored values, briteside-email.html,
    briteside-email-teal.html and briteside-email-playful.html, are look
    keys, never files). The answer keeps its shape, {success, html, meta},
    and meta gains `bytes`, the rendered size the builder warns on."""
    try:
        data = json_body()
        data = dict(data) if isinstance(data, dict) else {}
        # D78-370: a null month or year is the current one.
        data['month'] = data.get('month') or datetime.now(CHICAGO_TZ).strftime('%B')
        data['year'] = data.get('year') or datetime.now(CHICAGO_TZ).year
        # D78-370 / D78-762 / D78-1866: an object or list field that arrives
        # as null or as another type (a string, a number, a list) behaves as
        # an absent one, never a 500.
        for k in ('birthday_headings', 'spotlight', 'special_section', 'game', 'media', 'template_colors'):
            if not isinstance(data.get(k), dict):
                data[k] = {}
        for k in ('birthdays', 'spotlights', 'updates', 'shoutouts', 'welcome_hires', 'anniversaries', 'special_sections'):
            if not isinstance(data.get(k), list):
                data[k] = []

        # D78-762: a month number is read as a number or refused. A bare
        # int() on 'abc' raised ValueError and answered a 500; a string '9'
        # never matched the number 9, so the grouping split one month in two.
        def _issue_month_num(value):
            """0 when absent, 1 to 12 when a month, None when it is neither."""
            if value is None or value == '' or as_int(value, default=-1) == 0:
                return 0
            n = as_int(value, lo=1, hi=12, default=-1)
            return None if n < 0 else n

        if _issue_month_num(data.get('month_num')) is None:
            return jsonify({"success": False, "error": "The issue's month number is 1 to 12."}), 400
        data['month_num'] = _issue_month_num(data.get('month_num'))
        for bday in data['birthdays']:
            if isinstance(bday, dict) and _issue_month_num(bday.get('month_num')) is None:
                return jsonify({"success": False, "error": "A birthday's month number is 1 to 12."}), 400

        # The look: the default comes from the config, the one source of
        # truth (D30-R1); a value off the list is the default (B1.12 #20).
        _default_template = EMAIL_TEMPLATE_CONFIG['template_file'].split('/')[-1]
        template_key = data.get('template') if isinstance(data.get('template'), str) else ''
        if template_key not in _newsletter.TEMPLATE_LOOKS:
            template_key = _default_template
        template_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates', _default_template)
        if not os.path.isfile(template_path):
            # D78-2094: the path stays in the log, never in a person's answer.
            safe_print(f"[API] render-email: no template at {template_path}")
            return jsonify({"success": False, "error": "That email template is not on BriteSide."}), 404

        safe_print(f"[API] Rendering the {_newsletter.TEMPLATE_LOOKS.get(template_key, 'classic')} look for {data['month']} {data['year']}")
        # Pictures, fonts and doors point at the host that rendered the
        # issue, so the preview, a test send and the real send agree.
        base_url = request.host_url.rstrip('/')
        # NL-ACCOUNTS: the issue never links to or loads an address on brite.co or one of BriteCo's own accounts
        # (own_link_refusal; BriteSide's own pages excepted)
        home = _own_home()
        html, meta = _newsletter.build_issue(
            data, base_url, template_path, template_key, list_employees(),
            {'linkify': email_linkify, 'safe_url': safe_url, 'basic_html': sanitize_basic_html, 'pos_y': _photo_pos_y,
             'own': lambda u: own_link_refusal(u, home)})
        # Belt and braces: no hidden row ever ships (D78-770).
        html = _strip_hidden_section_rows(html)
        # EMAIL-LOWER2: every address the issue's words show is in small letters (the words it took from posts
        # included), its links' addresses untouched; the builder's own fields keep what was typed.
        html = emails_lower(html, html=True)
        meta['bytes'] = len(html.encode('utf-8'))
        safe_print(f"[API] Email template rendered ({meta['bytes']} bytes)")
        return jsonify({"success": True, "html": html, "meta": meta})

    except Exception as e:
        safe_print(f"[API] Error rendering email: {e}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


def _recent_iso(iso, days):
    """True when the stored ISO stamp falls within the last `days` days.
    D78-948: the stamp is parsed WHOLE, so the offset _now_iso() wrote is
    kept, and a stamp with no offset is read as Chicago time through
    localize(). Never replace(tzinfo=<pytz zone>): pytz then attaches the
    zone's Local Mean Time (-05:51), 51 minutes off the real clock."""
    if not iso:
        return False
    try:
        from datetime import datetime as _dt2, timedelta as _td
        s = str(iso).strip()
        if s.endswith('Z'):
            s = s[:-1] + '+00:00'
        try:
            d = _dt2.fromisoformat(s)
        except ValueError:
            # Python before 3.11 refuses a fraction that is not 3 or 6
            # digits; drop the fraction, keep the offset.
            m = re.match(r'(\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d)(?:\.\d+)?([+-]\d\d:\d\d)?$', s)
            if not m:
                return False
            d = _dt2.fromisoformat(m.group(1) + (m.group(2) or ''))
        if d.tzinfo is None:
            d = CHICAGO_TZ.localize(d)
        return (_dt2.now(CHICAGO_TZ) - d) <= _td(days=days)
    except Exception:
        return False


def _issue_key(month, year):
    return (str(month or '').strip().lower() + '-' + str(year or '').strip())[:40]


def _issue_carried(in_issue):
    """D79-24 (RW4-L2-01): the entries the sent issue really carries, as the
    builder's send names them ([{type, id}], read from each pulled item's src
    when the preview was built), as a set of (collection, id); None when the
    send named none (an older builder), which keeps the old rule."""
    if not isinstance(in_issue, list):
        return None
    carried = set()
    for it in in_issue[:200]:
        if isinstance(it, dict):
            coll = _queue_collection(clean_str(it.get('type'), 40))
            sid = clean_str(it.get('id'), 200)
            if coll and sid:
                carried.add((coll, sid))
    return carried


def _notify_issue_release(issue_key='', in_issue=None):
    """The issue just went out: tell every author whose feed-sourced entry is
    in THIS issue, exactly once per entry (release_notified guards re-sends).
    Entries are matched by the issue key stamped when they were picked, so an
    abandoned draft's picks never get a false 'you're in it'.
    D79-24 (RW4-L2-01), the server's backstop: a pick made by a builder that
    records where each item came from (issue_tracked) counts only when the
    send names it among the items the issue carries; one the issue went out
    without (taken out by any road that never asked) returns to the inbox
    (status new, its stamp cleared) and its author is told nothing false.
    Picks made before that record existed keep the old rule."""
    if not firestore_client:
        return
    carried = _issue_carried(in_issue)
    try:
        for coll in _QUEUE_COLLECTIONS.values():
            for snap in firestore_client.collection(coll).stream():
                d = snap.to_dict() or {}
                if (carried is not None and d.get('issue_tracked')
                        and d.get('status') in ('used', 'approved')
                        and issue_key and (d.get('issue_key') or '') == issue_key
                        and not d.get('release_notified')
                        and (coll, snap.id) not in carried):
                    firestore_client.collection(coll).document(snap.id).set(
                        {'status': 'new', 'issue_key': '', 'issue_tracked': False,
                         'status_updated_at': _now_iso()}, merge=True)
                    safe_print(f"[SEND] {coll}/{snap.id} was picked for {issue_key} but not sent in it; back in the inbox")
                    continue
                if (d.get('status') in ('used', 'approved')
                        and d.get('source') == 'feed'
                        and d.get('submitted_by')
                        and not d.get('release_notified')
                        and ((d.get('issue_key') or '') == issue_key
                             # picks made before issue stamping existed: count
                             # them if they were marked within the last 60 days
                             or (not d.get('issue_key') and _recent_iso(d.get('status_updated_at'), 60)))):
                    feed_notify(d['submitted_by'], 'in_issue',
                                'The new BriteSide issue just went out, and '
                                'your post is in it. Nice work!',
                                d.get('post_id'))
                    firestore_client.collection(coll).document(snap.id).set(
                        {'release_notified': True, 'released_at': _now_iso()},
                        merge=True)
    except Exception as e:
        safe_print(f"[SEND] release notify error (non-fatal): {e}")


def _newsletter_domains():
    """D78-861: the company domains an issue may be sent to. One reader for
    the send route and the builder's boot payload, so the Add box on step 10
    and the server's filter can never disagree."""
    return [d.strip().lower() for d in (os.environ.get('NEWSLETTER_DOMAINS') or 'brite.co').split(',') if d.strip()]


# D78-1880: the one sentence an editor reads when this server cannot send
# email, whichever check finds it (no library, no key, a placeholder key).
# The variable's name stays in the spec and the log (D44-43).
EMAIL_SEND_OFF = ('Email sending is not connected yet. BriteCo IT switches it on, '
                  'and your issue is still here.')


def _issue_pass(html_text, home):
    """The one pass an issue's HTML takes on every way out of BriteSide: to the mailboxes (send-newsletter, the real
    send and the test to oneself, NL-SENDPASS), into the archive (publish-draft, which keeps the issue as it went out)
    and to a reader (load-published, READROOM). Every address its words show in small letters (emails_lower,
    EMAIL-LOWER2), then newsletter.shown_issue judged by own_link_refusal(u, home) (backend/featured_sync.py's one
    list; Required 2026-11-15: BriteSide never opens, stores or links to brite.co or BriteCo's own social media
    accounts; Required 2026-11-16: BriteCo's own tools may be linked): a link there keeps its words and loses
    its link, a picture there is left out, and BriteSide's own links, an outside link and one to BriteCo's own tools
    (BriteShadow) stay links, whatever HTML the builder holds (a preview rendered before nlaccounts1 in a tab left
    open, an address typed with a slip that still opens brite.co, or HTML posted by hand). An issue the builder renders
    today holds none of them, so it comes back byte for byte as it was given. A send signs the photos' addresses for
    the mail after it (_email_photos, MEDIA-WALL). Returns (html, n), n the links and pictures left out."""
    lowered = emails_lower(html_text, html=True)
    return _newsletter.shown_issue(lowered, lambda u: own_link_refusal(u, home))


@app.route('/api/send-newsletter', methods=['POST'])
def send_newsletter():
    """Send rendered newsletter HTML via SendGrid. NL-SENDPASS: the HTML that goes out, and its plain part, are the
    held HTML read through _issue_pass, so no send carries a link to brite.co or one of BriteCo's own accounts."""
    try:
        data = json_body()
        recipients = data.get('recipients', [])
        # D78-1874: the subject and the HTML are text or nothing, so a list
        # sent here is refused with the sentence below instead of reaching
        # SendGrid or the release check after a send.
        subject = data.get('subject') if isinstance(data.get('subject'), str) else ''
        html_content = data.get('html') if isinstance(data.get('html'), str) else ''

        if not recipients:
            # D78-381: the editor reads this beside the Send button.
            return jsonify({"success": False, "error": "Pick who the issue goes to."}), 400
        # The newsletter goes to the company, never out of it: company
        # addresses only, de-duplicated, bounded - an editor account can't
        # be turned into an open relay.
        if not isinstance(recipients, list):
            # D78-381: no Python type names in an answer a person can read.
            return jsonify({"success": False, "error": "Pick who the issue goes to."}), 400
        allowed_domains = _newsletter_domains()
        cleaned = []
        # D78-861: the addresses left out for being outside the company ride
        # back on every answer from here on, so the editor is told rather
        # than the server log alone.
        dropped = []
        for r in recipients:
            if not isinstance(r, str):
                continue
            r = r.strip().lower()
            if '@' in r and r.split('@', 1)[1] in allowed_domains:
                if r not in cleaned:
                    cleaned.append(r)
            elif r and r not in dropped:
                dropped.append(r)
        rejected = len(recipients) - len(cleaned)
        if not cleaned:
            # D78-381: name the rule, not the empty result.
            return jsonify({"success": False, "error": "The issue only goes to " + " or ".join("@" + d for d in allowed_domains) + " addresses. None of the ones picked are.", "dropped": dropped}), 400
        if len(cleaned) > 500:
            return jsonify({"success": False, "error": "The issue goes to 500 people at most in one send."}), 400   # D78-1874
        recipients = cleaned
        if rejected:
            safe_print(f"[API] Send: {rejected} non-company/duplicate recipient(s) dropped")

        if not subject.strip():
            return jsonify({"success": False, "error": "Write the subject line first."}), 400   # D78-1874

        # NL-SENDPASS: the HTML that goes out is the held HTML after the one pass (_issue_pass), read here before
        # anything else reads it, on every server; HTML that leaves nothing once BriteCo's links and pictures are out
        # has no content either.
        html_content, left_out = _issue_pass(html_content, _own_home())

        if not html_content.strip():
            return jsonify({"success": False, "error": "The email has no content yet. Generate the preview first."}), 400   # D78-1874

        safe_print(f"[API] Sending newsletter to {len(recipients)} recipient(s): {subject}")

        if not SENDGRID_AVAILABLE:
            safe_print("[API] send-newsletter refused: SendGrid library or SENDGRID_API_KEY missing")
            return jsonify({"success": False, "error": EMAIL_SEND_OFF, "dropped": dropped}), 503   # D78-1874 / D78-1880

        sendgrid_api_key = os.environ.get('SENDGRID_API_KEY')
        if sendgrid_api_key and '...' in sendgrid_api_key:
            sendgrid_api_key = None   # the .env.example placeholder is not a credential (D30-R1)
        from_email = os.environ.get('SENDGRID_FROM_EMAIL') or SENDGRID_CONFIG['from_email']
        from_name = os.environ.get('SENDGRID_FROM_NAME') or SENDGRID_CONFIG['from_name']

        if not sendgrid_api_key:
            # D78-1880: SENDGRID_AVAILABLE already refuses a missing or
            # placeholder key at boot, so this only runs if the key left the
            # environment afterwards. It answers the same honest 503, never a
            # 500 naming the key.
            safe_print("[API] send-newsletter refused: SENDGRID_API_KEY missing at send time")
            return jsonify({"success": False, "error": EMAIL_SEND_OFF, "dropped": dropped}), 503

        sg = sendgrid.SendGridAPIClient(api_key=sendgrid_api_key)
        if left_out:
            safe_print(f"[API] Send: {left_out} link(s) or picture(s) on brite.co or one of BriteCo's own accounts "
                       f"left out of the issue")
        html_content = _email_photos(html_content, request.host_url.rstrip('/'))   # MEDIA-WALL: its pictures open in any inbox
        # D79-10: one plain part for every recipient, read from the HTML that goes out (EMAIL-LOWER2 and NL-SENDPASS:
        # every address in small letters, no link to brite.co or one of BriteCo's own accounts)
        plain_text = _newsletter.issue_plaintext(html_content)

        sent_count = 0
        errors = []

        for recipient in recipients:
            try:
                message = Mail(
                    from_email=(from_email, from_name),
                    to_emails=recipient,
                    subject=subject,
                    html_content=html_content,
                    # D79-10: the issue as plain text too, read from the sent
                    # HTML in its sent order, for text-only clients and spam filters.
                    plain_text_content=plain_text
                )
                response = sg.send(message)
                if response.status_code in [200, 201, 202]:
                    sent_count += 1
                    safe_print(f"[API] Sent to {recipient}")
                else:
                    # D78-1872: the editor reads one sentence per address;
                    # SendGrid's status stays in the log.
                    # D78-1703: the editor reads this list in the builder's
                    # dialog, so each line is a sentence about the address;
                    # the status code and the library's own words stay in
                    # the server log.
                    errors.append(f"{recipient} was not delivered.")
                    safe_print(f"[API] Failed for {recipient}: status {response.status_code}")
            except Exception as email_error:
                # D78-1872: the exception's own words (an 'HTTP Error 401:
                # Unauthorized') used to reach the editor's alert.
                errors.append(f"{recipient} was not delivered.")
                safe_print(f"[API] Email error for {recipient}: {email_error}")

        safe_print(f"[API] Newsletter sent: {sent_count}/{len(recipients)} successful")
        if sent_count > 0:
            _audit('newsletter_sent', subject[:200], _issue_key(data.get('month'), data.get('year')) if data.get('month') else '',
                   f"Went to {sent_count} of {len(recipients)} {'person' if len(recipients) == 1 else 'people'}.")

        # A real release (the builder's send flow always carries the month;
        # test sends carry a [TEST] subject and no month) triggers the
        # authors' "your post is in the issue" notifications.
        if sent_count > 0 and data.get('month') and not subject.startswith('[TEST]'):
            # D79-24: in_issue names the queue entries the sent issue carries
            _notify_issue_release(_issue_key(data.get('month'), data.get('year')), data.get('in_issue'))

        return jsonify({
            "success": sent_count > 0,
            # D78-2113: the answer is a sentence about people, not a count of recipient(s).
            "message": f"The newsletter went to {sent_count} of {len(recipients)} {'person' if len(recipients) == 1 else 'people'}.",
            "sent_count": sent_count,
            "total_recipients": len(recipients),
            "errors": errors if errors else None,
            "dropped": dropped,
        })

    except Exception as e:
        safe_print(f"[API] Error sending newsletter: {e}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


# ============================================================================
# SLACK INTEGRATION
# ============================================================================

@app.route('/api/send-to-slack', methods=['POST'])
def send_to_slack():
    """Post a message to Slack via incoming webhook"""
    try:
        webhook_url = os.environ.get('SLACK_WEBHOOK_URL', '')
        if '...' in webhook_url:
            webhook_url = ''   # template placeholder, not a webhook
        if not webhook_url:
            # D78-766: people-language, as the integrations panel speaks it
            # (D78-360). The variable's name stays in the spec and the log.
            safe_print("[API] send-to-slack refused: SLACK_WEBHOOK_URL is not set")
            return jsonify({"success": False, "error": "Slack announcements are not connected yet. BriteCo IT switches them on, and your message is still here."}), 503

        data = json_body()
        message = clean_str(data.get('message'), 4000)   # D78-152
        if not message:
            return jsonify({"success": False, "error": "Write the message first."}), 400   # D78-1874

        # D78-1879: no emoji in anything BriteSide publishes as its own copy,
        # and the editor's words post exactly as typed. Slack reads &, < and >
        # as markup, so '<new>' vanished and '<!channel>' pinged everyone;
        # they are escaped the way Slack's API asks.
        payload = {
            "blocks": [
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": "*BriteSide is here!*\n\n" + integrations.slack_escape(message)
                    }
                }
            ]
        }

        resp = http_requests.post(webhook_url, json=payload, timeout=10)
        if resp.status_code == 200:
            safe_print(f"[API] Slack message sent successfully")
            _audit('slack_sent', 'The company channel', '', message[:120])
            return jsonify({"success": True})
        else:
            safe_print(f"[API] Slack webhook returned {resp.status_code}: {resp.text}")
            # D78-1874: a sentence a person can act on; the status code stays in the log.
            return jsonify({"success": False, "error": "Slack did not take the post. BriteCo IT has the details, and your message is still here."}), 502

    except Exception as e:
        safe_print(f"[API] Error sending to Slack: {e}")
        traceback.print_exc()
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


# ============================================================================
# EMPLOYEE SYNC (BigQuery user_master -> Firestore)
# ============================================================================

# D78-361: what a person reads when the roster sync has not been connected on
# this server. The credential talk that used to sit here belongs in the log.
ROSTER_SYNC_OFF = ('The roster sync is not connected yet. BriteCo IT switches it on, '
                   'and nothing here is lost in the meantime.')


def _slack_alert(message):
    """Best-effort Slack alert for the sync circuit breaker. Never raises."""
    webhook_url = os.environ.get('SLACK_WEBHOOK_URL')
    if not webhook_url or '...' in webhook_url:
        return
    try:
        http_requests.post(
            webhook_url,
            # D78-1879: no emoji, and the words escaped for Slack's markup.
            json={'text': '*BriteSide employee sync:* ' + integrations.slack_escape(str(message))},
            timeout=10,
        )
    except Exception as exc:
        safe_print(f"[SYNC] Slack alert failed: {exc}")


LEADER_NOTE_MAX = 5


def _active_leaders(emps):
    """{email: why} for every active person the leader rule (rule 36's
    organizing hat, groups.is_leader) holds for, in the roster given."""
    out = {}
    for e in emps:
        em = (e.get('email') or '').strip().lower()
        if not em or e.get('active') is False or not groups_mod.is_leader(em, emps):
            continue
        n = sum(1 for x in emps if (x.get('manager_email') or '').strip().lower() == em)
        if e.get('leader_override') is not None:
            why = 'set by hand on the roster'
        elif n:
            why = '%d %s report%s to them' % (n, 'person' if n == 1 else 'people', 's' if n == 1 else '')
        else:
            why = 'their title is %s' % (e.get('title') or '').strip()
        out[em] = why
    return out


def _tell_leader_changes(before, emps):
    """SEC-3 (security.md H3): the roster sync can make someone a leader, and
    so a platform admin, with no one deciding it (a new title, a new direct
    report). Every change of that answer, gained or lost, is one row on the
    audit trail by the roster sync and one note to every true admin (editors
    and explicit platform-admin grants), so it is never silent. A person the
    sync turned off is not reported: their access is gone already."""
    after = _active_leaders(emps)
    active = {(e.get('email') or '').strip().lower(): e for e in emps if e.get('active') is not False}
    gained = [em for em in after if em not in before]
    lost = [em for em in before if em not in after and em in active]
    if not gained and not lost:
        return {'gained': [], 'lost': []}
    admins = sorted({em for em in list(active) + list(EDITOR_EMAILS) if groups_mod.is_true_admin({'email': em})})
    # More than LEADER_NOTE_MAX changes in one run (a reorganisation) is one
    # note to each true admin, never one per person; the trail keeps each.
    many = len(gained) + len(lost) > LEADER_NOTE_MAX
    if many:
        roll = (f'The roster sync changed who is a leader for {len(gained) + len(lost)} people '
                f'({len(gained)} now, {len(lost)} no longer). Audit and investigation lists each one.')
        for a in admins:
            feed_notify(a, 'leader', roll, actor_name='The roster sync', actor_email=_feed_mod.SYSTEM_AUTHOR_EMAIL)
    for em, on in [(x, True) for x in gained] + [(x, False) for x in lost]:
        name = (active.get(em) or {}).get('name') or em
        why = after.get(em) if on else before.get(em)
        text = (f'The roster made {name} a leader ({why}). Leaders have platform admin powers in BriteSide.' if on else
                f'{name} is no longer a leader on the roster (before: {why}).')
        try:
            firestore_client.collection(groups_mod.GROUP_LOG_COLLECTION).add({
                'group_id': 'platform', 'action': 'leader_gained' if on else 'leader_lost',
                'by': 'roster-sync', 'by_name': 'The roster sync', 'by_role': '',
                'target': name, 'target_id': em, 'note': text[:300], 'at': groups_mod._now(),
            })
        except Exception as exc:
            safe_print(f"[SYNC] leader change not recorded (non-fatal): {exc}")
        for a in ([] if many else admins):
            if a != em:
                feed_notify(a, 'leader', text, link='person:' + em, actor_name='The roster sync',
                            actor_email=_feed_mod.SYSTEM_AUTHOR_EMAIL)
        safe_print(f"[SYNC] leader {'gained' if on else 'lost'}: {em}")
    return {'gained': gained, 'lost': lost}


def _run_user_sync(triggered_by):
    """Run the BigQuery->Firestore employee sync and return a JSON response."""
    if not firestore_client:
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    try:
        _pre = list_employees()
        # SEC-3 (H3): a first import (nobody active yet) makes no "news" of
        # every leader it brings in; from then on every change is told.
        leaders_before = _active_leaders(_pre) if any(e.get('active') is not False for e in _pre) else None
    except Exception as exc:
        leaders_before = None
        safe_print(f"[SYNC] leader answers not read before the sync (non-fatal): {exc}")

    def _after_sync():
        """However user_sync.run ended (finished, the safety stop, any
        failure), what it already wrote is on the roster: drop the cache and
        tell every leader change (SEC-3 review 2, S3-2a: the safety stop
        raises AFTER the first pass saved new titles and new people, and the
        next run's "before" would already hold them, so a leader made there
        is told now or never). A failure here never blocks the answer."""
        try:
            invalidate_roster_cache()
            if leaders_before is not None:
                return _tell_leader_changes(leaders_before, list_employees())
        except Exception as exc:
            safe_print(f"[SYNC] leader changes not told (non-fatal): {exc}")
        return None

    try:
        summary = user_sync.run(
            firestore_client,
            # Roster photos are cached into the media bucket's user-photos/
            # folder, read by signed-in seats through media_file (MEDIA-WALL);
            # REL-DEV: in Cloud Storage only, as the sync always did.
            gcs_client=_cloud_storage(),
            media_bucket=GCS_MEDIA_BUCKET,
            collection=EMPLOYEES_COLLECTION,
            triggered_by=triggered_by,
            alert_fn=_slack_alert,
            now_iso=datetime.now(CHICAGO_TZ).isoformat(),
        )
        leaders = _after_sync()
        if leaders is not None:
            summary = dict(summary or {}, leaders=leaders)
        return jsonify({'success': True, 'status': 'success', 'summary': summary})
    except user_sync.SyncSafetyTripped as exc:
        # Circuit breaker fired: creates/updates/backfills were committed, no
        # deactivations applied. 409 so the scheduler surfaces "needs attention".
        # The committed titles can have made a leader: told before the answer.
        _after_sync()
        return jsonify({'success': False, 'status': 'action_required', 'error': str(exc)}), 409
    except ImportError as exc:
        # BigQuery client libraries are a server dependency, not a code path:
        # report unavailability, not a crash.
        _after_sync()
        safe_print(f"[SYNC] Roster sync libraries missing: {exc}")
        return jsonify({'success': False, 'status': 'unavailable', 'error': ROSTER_SYNC_OFF}), 503
    except Exception as exc:
        # Missing Google credentials are an ENVIRONMENT state, not a failure:
        # any credential-shaped error reports honest unavailability (D30-R1 -
        # a fresh receiver machine must never see a 500 from this route).
        _after_sync()   # a failure part-way can still have written titles
        if 'credential' in type(exc).__name__.lower() or 'credentials were not found' in str(exc).lower():
            # D78-361: the person reads the outcome; the credential talk stays
            # in the server log, where the person who can act on it reads it.
            safe_print(f"[SYNC] Roster sync credential missing: {exc}")
            return jsonify({'success': False, 'status': 'unavailable', 'error': ROSTER_SYNC_OFF}), 503
        safe_print(f"[SYNC] Employee sync failed: {exc}")
        traceback.print_exc()
        return jsonify({'success': False, 'status': 'failed',
                        'error': 'The roster sync did not finish. BriteCo IT has the details, and nothing on the roster was lost.'}), 500


@app.route('/api/jobs/sync-users', methods=['POST'])
def jobs_sync_users():
    """Cloud Scheduler entrypoint - authenticated by the X-Job-Secret header
    (NOT a user session; allowed past the before_request gate)."""
    auth_error = require_job_secret()
    if auth_error:
        return auth_error
    return _run_user_sync('scheduler')


@app.route('/api/jobs/drive-sync', methods=['POST'])
def jobs_drive_sync():
    """D79-13: Cloud Scheduler, every minute, X-Job-Secret. Follows Drive's
    change feed even when nobody has a gallery open, expires week-old upload
    sessions, retries photo folders that could not be made, and renews the
    push channel before its week ends."""
    auth_error = require_job_secret()
    if auth_error:
        return auth_error
    if not drive_mod.connected():
        return jsonify({'success': False, 'error': 'Google Drive is not connected yet.'}), 503
    return jsonify(dict(drive_mod.run_job(), success=True))


@app.route('/api/sync-users', methods=['POST'])
def admin_sync_users():
    """Manual sync trigger for the newsletter team (editor-only via the gate)."""
    user = get_current_user() or {}
    return _run_user_sync(f"admin:{user.get('email', 'unknown')}")


# ============================================================================
# SUBMISSIONS (contributor entries -> curated Firestore databases)
# ============================================================================
# Any signed-in @brite.co user submits; the newsletter team (editors) selects
# from the curated lists when building an issue. Spotlight is one canonical
# profile per person (keyed by email, updatable); updates/culture/corrections
# are queues; nominations point at a colleague.

SPOTLIGHT_COLLECTION = 'spotlight_submissions'
UPDATE_SUBMISSIONS = 'update_submissions'
CULTURE_SUBMISSIONS = 'culture_submissions'
CORRECTION_SUBMISSIONS = 'correction_submissions'
NOMINATIONS_COLLECTION = 'nominations'

# D78-1865: `fun_fact` is the key the Employee Spotlight form sends. The
# whitelist used to keep only `work_with_others` (a key no form sends), so
# every fun fact a person typed was thrown away before it was stored.
# `work_with_others` stays for profiles saved before the form changed.
SPOTLIGHT_FIELDS = ['name', 'employee_type', 'job_title', 'birth_date', 'hire_date',
                    'residence', 'residence_location', 'describe_work',
                    'fun_fact', 'work_with_others', 'photo_url', 'qa']
UPDATE_FIELDS = ['summary', 'files', 'co_contributors', 'when_featured', 'specific_month', 'notes']
CULTURE_FIELDS = ['content_types', 'files', 'content', 'why_fits']
CORRECTION_FIELDS = ['prev_category_topic', 'prev_submitted_date', 'changes', 'files',
                     'handling', 'handling_other']
# D78-1877: `reason` is what both of the route's callers send beside the
# nominee, and it was thrown away the same way the fun fact was.
NOMINATION_FIELDS = ['nominee', 'has_own_entry', 'reason']

# D78-1864: the SHAPE of every whitelisted submission field. A form sends
# words as text and files as a list of addresses; the server used to store
# whatever type arrived, so one update whose summary was a list turned Build
# it for me into a 500 for every editor until the entry was archived. Each
# kind below is what the field is read as: ('text', cap) is a string cut to
# its cap, anything else reading as empty; ('list', cap, most) keeps the
# string items only; ('flag',) is true or false; ('qa',) is the spotlight's
# question and answer pairs.
_SUBMISSION_SHAPES = {
    'summary': ('text', 10000), 'content': ('text', 10000), 'changes': ('text', 10000),
    'describe_work': ('text', 5000), 'fun_fact': ('text', 2000), 'work_with_others': ('text', 2000),
    'notes': ('text', 2000), 'why_fits': ('text', 2000), 'reason': ('text', 2000),
    'handling_other': ('text', 500), 'residence_location': ('text', 200),
    'prev_category_topic': ('text', 300), 'name': ('text', 200), 'job_title': ('text', 200),
    'nominee': ('text', 200), 'employee_type': ('text', 60), 'residence': ('text', 60),
    'when_featured': ('text', 40), 'specific_month': ('text', 40), 'prev_submitted_date': ('text', 40),
    'handling': ('text', 40), 'birth_date': ('text', 40), 'hire_date': ('text', 40),
    'photo_url': ('text', 2000),
    'files': ('list', 2000, 50), 'co_contributors': ('list', 200, 50), 'content_types': ('list', 60, 20),
    'has_own_entry': ('flag',), 'qa': ('qa',),
}

_QUEUE_COLLECTIONS = {
    'updates': UPDATE_SUBMISSIONS,
    'culture': CULTURE_SUBMISSIONS,
    'corrections': CORRECTION_SUBMISSIONS,
    'nominations': NOMINATIONS_COLLECTION,
}


def _queue_collection(sub_type):
    """Resolve a queue collection from the URL segment, accepting the singular
    forms the frontend actually sends ('update', 'correction') alongside the
    plural keys above. Before this, /api/submissions/update 404'd and the
    builder's updates/corrections panels silently showed empty."""
    key = (sub_type or '').strip().lower()
    if key not in _QUEUE_COLLECTIONS and not key.endswith('s'):
        key += 's'
    return _QUEUE_COLLECTIONS.get(key)


def _now_iso():
    return datetime.now(CHICAGO_TZ).isoformat()


def _pick(data, keys):
    """Whitelist only the expected keys from a submission payload.

    D78-1864: each kept key is read through its shape in
    _SUBMISSION_SHAPES, so a field always stores the type the builder and
    Build it for me read (text as a string, files as a list of strings).
    Only the keys that arrived are returned, so a merge write still leaves
    an absent field alone."""
    data = data or {}
    out = {}
    for k in keys:
        if k not in data:
            continue
        v = data.get(k)
        shape = _SUBMISSION_SHAPES.get(k, ('text', 2000))
        if shape[0] == 'text':
            out[k] = clean_str(v, shape[1])
        elif shape[0] == 'list':
            items = v if isinstance(v, list) else []
            out[k] = [x.strip()[:shape[1]] for x in items if isinstance(x, str) and x.strip()][:shape[2]]
        elif shape[0] == 'flag':
            out[k] = as_bool(v)
        else:   # 'qa': question and answer pairs, both as text
            pairs = v if isinstance(v, list) else []
            out[k] = [{'q': clean_str(x.get('q'), 500), 'a': clean_str(x.get('a'), 2000)}
                      for x in pairs if isinstance(x, dict)][:10]
    return out


def _current_email():
    return ((get_current_user() or {}).get('email') or '').strip().lower()


# ============================================================================
# FEED (BriteSide social feed - see backend/feed.py)
# ============================================================================
# The feed lives in its own blueprint so app.py stays the composition root and
# the feed is a teachable, self-contained module. It never imports app.py;
# everything it needs is handed over here.

from backend.feed import register_feed, reflect_assembly_recognition, notify as feed_notify
from backend import connectors as integrations

register_feed(app, {
    'firestore_client': firestore_client,
    'get_current_user': get_current_user,
    'is_editor': is_editor,
    'now_iso': _now_iso,
    'now': lambda: datetime.now(CHICAGO_TZ),
    'safe_print': safe_print,
    'list_employees': list_employees,
    'get_employee': get_employee,
    'editor_emails': lambda: sorted(EDITOR_EMAILS | _extra_editors()),
    'deliver_external': lambda recipient, prefs, ntype, text: integrations.deliver_notification(
        recipient, prefs, ntype, text),
    'rate_ok': _rate_ok,
    'media_bytes': _media_bytes,   # FP22-R2 (D81-01): a stored picture read by its URL, so the server measures history itself
})

# Groups (backend/groups.py): department groups derived from the roster,
# custom groups by request; leaders are platform admins (D4-05).
from backend import groups as groups_mod
groups_mod._deps.update({
    'firestore_client': firestore_client,
    'get_current_user': get_current_user,
    'is_editor': is_editor,
    'list_employees': list_employees,
    'now_iso': _now_iso,
    'safe_print': safe_print,
    'notify': feed_notify,
    'upsert_employee': upsert_employee,
    # D78-767: the audience follows the authority. This used to be editors
    # plus title leaders, which left out a granted platform admin and kept
    # notifying a leader whose admin powers had been revoked.
    'admin_emails': lambda: groups_mod.platform_admin_emails(EDITOR_EMAILS | _extra_editors()),
})
app.register_blueprint(groups_mod.groups_bp)
import backend.feed as _feed_mod
_feed_mod._deps['groups'] = groups_mod
safe_print('[OK] Groups blueprint registered')

# Events, reminders, milestones (backend/events.py)
from backend import events as events_mod
events_mod._deps.update({
    'firestore_client': firestore_client, 'get_current_user': get_current_user, 'now_iso': _now_iso,
    'safe_print': safe_print, 'groups': groups_mod, 'notify': feed_notify, 'list_employees': list_employees,
    'calendar_event_sync': integrations.calendar_event_sync,
    # D79-37 / D78-2155: an edit and a cancel keep the Google invite in step.
    'calendar_event_update': integrations.calendar_event_update,
    'calendar_event_cancel': integrations.calendar_event_cancel,
    # STATIC-WALL: a signed-in person's own subscription address ('' while subscriptions are off)
    'calendar_feed_url': calendar_feed_url,
})
app.register_blueprint(events_mod.events_bp)
_feed_mod._deps['events'] = events_mod
safe_print('[OK] Events blueprint registered')

# D79-13: event photo folders on Google Drive (backend/drive.py is the Drive
# client and the two-way sync, backend/eventphotos.py the routes). Nothing
# here calls Google at import: a deployment without BRITESIDE_DRIVE_ID never
# does, and one with it calls only when a person or the job asks.
from backend import drive as drive_mod
from backend import eventphotos as eventphotos_mod
drive_mod._deps.update({
    'firestore_client': firestore_client, 'now_iso': _now_iso, 'safe_print': safe_print, 'notify': feed_notify,
    'detect_mime': _detect_mime, 'photo_types': EVENT_PHOTO_TYPES,
    'cloud_allowed': _cloud_allowed,   # D78-2079: in dev mode the runtime's Google identity needs BRITESIDE_DEV_USE_CLOUD=drive
})
eventphotos_mod._deps.update({
    'get_current_user': get_current_user, 'events': events_mod, 'groups': groups_mod, 'rate_ok': _rate_ok,
    'notify': feed_notify, 'photo_types': EVENT_PHOTO_TYPES,
})
app.register_blueprint(eventphotos_mod.eventphotos_bp)
events_mod._deps['drive'] = drive_mod
_feed_mod._deps['drive'] = drive_mod
safe_print('[OK] Event photo folders registered')

# Featured content (backend/featured.py, D45-17): the BriteCo-posts /
# BriteShadow / BriteAcademy inserts that ride the feed.
from backend import featured as featured_mod
featured_mod._deps.update({
    'firestore_client': firestore_client,
    'get_current_user': get_current_user,
    'is_editor': is_editor,
    # FEED-LIVE (D78-3116): the sources' poller (backend/featured_sync.py) fetches through the
    # one SSRF wall above, answers the scheduler's job secret, and signs WebSub with the app's key.
    'safe_print': safe_print,
    'public_addresses': _public_addresses,
    'pinned_adapter': _PinnedNameAdapter,
    'peer_is_public': _connected_peer_is_public,
    'require_job_secret': require_job_secret,
    'secret_key': app.secret_key,
    'public_base': PUBLIC_BASE,
    # FEED-LIVE: a featured picture is copied once into the media bucket by the upload's own pass
    # (its bytes read for their type, a picture bomb refused, re-encoded without its metadata).
    # REL-DEV: Cloud Storage only; a dev server on its local store keeps them in that store's own
    # picture folder (featured_sync.picture_dir), where the address it stores has always been.
    'gcs_client': _cloud_storage(),
    'media_bucket': GCS_MEDIA_BUCKET,
    'detect_mime': _detect_mime,
    'optimize_image': _optimize_image,
    'pixel_refusal': _pixel_refusal,
    'is_animated': _is_animated_image,
})
app.register_blueprint(featured_mod.featured_bp)
safe_print('[OK] Featured blueprint registered')

# Photos of you (backend/faces.py, D84 spec 12 and 22): the face choice every
# person makes once, read by /api/me and the photo-publishing walls.
_faces._deps.update({'firestore_client': firestore_client, 'get_current_user': get_current_user, 'now_iso': _now_iso})
app.register_blueprint(_faces.faces_bp)

# Onboarding posts (backend/onboarding.py): prepared in advance, approved,
# published on the start date by the seeder.
from backend import onboarding as onboarding_mod


def _add_employee_from_onboarding(d):
    doc = {'name': d.get('name', ''), 'email': d.get('email', ''), 'birthday_month': 0, 'birthday_day': 0,
           'department': d.get('department', ''), 'title': d.get('title', ''), 'agency': '', 'location': '',
           'photo_url': d.get('photo_url', ''), 'active': True, 'source': 'onboarding',
           'anniversary_month': d.get('anniversary_month'), 'anniversary_day': d.get('anniversary_day'), 'anniversary_year': d.get('anniversary_year')}
    # D78-2992 (SEC-1): onboarding's write replaces
    # the whole record, so it keeps the person's sign-out stamp, and bringing
    # a turned-off person back (a rehire) stamps it now, the way set-active
    # does: a cookie kept from before never comes back with the new record.
    prior = get_employee(doc['email']) or {}
    # SEC1-A1: so does bringing back someone who was removed (their tombstone).
    if prior.get('active') is False or (not prior and _tombstone(doc['email'])):
        doc['signed_out_at'] = round(time.time(), 3)
    elif isinstance(prior.get('signed_out_at'), (int, float)) and not isinstance(prior.get('signed_out_at'), bool):
        doc['signed_out_at'] = prior['signed_out_at']
    return upsert_employee(doc['email'], doc)


onboarding_mod._deps.update({
    'firestore_client': firestore_client, 'get_current_user': get_current_user, 'now_iso': _now_iso,
    'safe_print': safe_print, 'groups': groups_mod, 'notify': feed_notify, 'get_employee': get_employee,
    'add_employee': _add_employee_from_onboarding, 'admin_emails': groups_mod._deps['admin_emails'],
    'create_welcome_post': _feed_mod.create_welcome_post,
    'rewrite_welcome_post': _feed_mod.rewrite_welcome_post,
    'ticket_action': _feed_mod.ticket_action,
    'chats_collection': _feed_mod.CHATS_COLLECTION,
})
app.register_blueprint(onboarding_mod.onboarding_bp)
_feed_mod._deps['onboarding'] = onboarding_mod
safe_print('[OK] Onboarding blueprint registered')

# D79-42 / D79-44 / D79-46: the Team desk's ticket state engine
# (backend/desk.py): questions to a leader, archive and reminders, and the
# ticket helpers the feed's ownership and status routes share. It never
# imports app.py; the feed reaches it through _deps['desk'].
from backend import desk as desk_mod
desk_mod._deps.update({
    'firestore_client': firestore_client, 'get_current_user': get_current_user,
    'now_iso': _now_iso, 'now': lambda: datetime.now(CHICAGO_TZ),
    'safe_print': safe_print, 'notify': feed_notify, 'ticket_action': _feed_mod.ticket_action,
    'is_editor': is_editor, 'list_employees': list_employees,
    'editor_emails': lambda: sorted(EDITOR_EMAILS | _extra_editors()),
    'groups': groups_mod, 'feed': _feed_mod,
})
app.register_blueprint(desk_mod.desk_bp)
_feed_mod._deps['desk'] = desk_mod
safe_print('[OK] Desk blueprint registered')

# D79-04: the live engine (backend/live.py). Writes move small stamp
# documents; every open view asks GET /api/live/pulse once a beat whether its
# stamp moved, instead of re-reading its whole list on a timer (D21-09).
from backend import live as live_mod
live_mod._deps.update({
    'firestore_client': firestore_client, 'get_current_user': get_current_user,
    'is_editor': is_editor, 'is_platform_admin': groups_mod.is_platform_admin,
    'read_key': _feed_mod._read_key, 'app_build': _app_build,
    'platform_settings': groups_mod.platform_settings, 'safe_print': safe_print,
    'now_iso': _now_iso, 'deliver_due_chat': _feed_mod._deliver_due_chat,   # D78-2381
    'due_work': _feed_mod.live_due_work,   # D78-2382
})
app.register_blueprint(live_mod.live_bp)
_feed_mod._deps['live'] = live_mod
featured_mod._deps['live'] = live_mod   # FEED-LIVE: a new featured item moves t.featured on every open feed
groups_mod._deps['live'] = live_mod   # D79-04: a notification row a rename rewrites moves its owner's bell (RW2-10)
# D79-04: every audit row moves the `audit` stamp, wherever it is written.
# groups.py, feed.py, events.py, desk.py and onboarding.py all write the trail
# through this one function, and groups.py's own calls read the rebound name
# from its module too, so no writer can be missed.
_live_log_action_inner = groups_mod.log_action


def _live_log_action(*a, **kw):
    _live_log_action_inner(*a, **kw)
    live_mod.mark('audit')


groups_mod.log_action = _live_log_action
safe_print('[OK] Live engine registered')

# ACH-A4 (D82-01): the 25 achievements (backend/achievements.py): the catalogue and the art, every
# person's steps counted from one shared snapshot of the store, and the earn moment's server state
# (each step earned with its seen_at). It never imports app.py; what it needs comes through _deps.
from backend import achievements as achievements_mod
achievements_mod._deps.update({
    'firestore_client': firestore_client, 'get_current_user': get_current_user, 'now_iso': _now_iso,
    'safe_print': safe_print, 'list_employees': list_employees, 'live': live_mod, 'events': events_mod,
    'is_sticker_url': _feed_mod._is_sticker_url,
    'badge_dir': _BADGE_DIR,
})
app.register_blueprint(achievements_mod.achievements_bp)
safe_print('[OK] Achievements registered')


# ============================================================================
# STORE-CLEAN (storeclean1): what was typed while testing leaves Dove's store, once
# ============================================================================
# Required 2026-11-27: the messages sent while testing and the Photos of you answers given while testing are removed.
# They leave the local store once, on the server's next start, through this app's own data layer:
# the first request a serving process answers runs the step (never at import, so the debug reloader's watching
# parent and the dev supervisor, which serve nothing, never do). A record goes only while it still reads exactly as
# it was typed (its collection, its id, and its words, sender and time: STORE_CLEAN_RECORDS); one that changed since,
# or that something else still points at (a reply, a quote, a note that opens it, a report), is kept and named, and a
# store that holds none of them is left alone, so the demo stores and a receiver's own store change nothing. The
# store's file is copied beside it first (<store>.pre-storeclean1-<stamp>.json, featured_sync's _backup), and nothing
# goes when the copy fails. What the records leave behind follows in the same save: a conversation they spoke last in
# takes its newest remaining message as its preview, its time and its thread's stamp (desk.py's _settle_direct rule),
# and a direct one left with nothing is removed; a post keeps the count, the commenters and the activity of the
# comments it still holds; every open list, bell and feed moves on the live beat. Esmeralda Galvan's roster title
# reads "Senior Underwriter, Team Lead" (UICHECK's DASH finding: STORE_CLEAN_TITLE). The record app_config/store_steps
# stops a second run, and the server's log names what went. Firestore holds none of these records, so a server on it
# runs nothing.
STORE_CLEAN_STEP = 'storeclean1'
STORE_STEPS = ('app_config', 'store_steps')   # the one-time steps' records: one field per step
# (collection, document id, the fields that must still read exactly so): the seven messages and the comment typed
# while testing on 2026-11-14 and 2026-11-16, the eight notifications they sent, and the three Photos of you answers
# given while testing. Kept literal: local-only/qa/sbx.py reads its face_choice rows from this source, so a QA copy's
# seats stay answered.
STORE_CLEAN_RECORDS = (
    ('chats/cameron_chapman_at_brite_co__dove_at_brite_co/messages', 'mem718',
     {'from': 'cameron.chapman@brite.co', 'body': 'testinh msg popup on android', 'created_at': '2026-11-16T06:33:46.636964-06:00'}),
    ('chats/cameron_chapman_at_brite_co__dove_at_brite_co/messages', 'mem720',
     {'from': 'cameron.chapman@brite.co', 'body': 'test fail, again', 'created_at': '2026-11-16T06:34:19.610923-06:00'}),
    ('chats/cameron_chapman_at_brite_co__dove_at_brite_co/messages', 'mem722',
     {'from': 'cameron.chapman@brite.co', 'body': 'test 3 hidden bubble', 'created_at': '2026-11-16T06:34:48.072231-06:00'}),
    ('chats/dove_at_brite_co__dustin_lemick_at_brite_co/messages', 'mem724',
     {'from': 'dustin.lemick@brite.co', 'body': 'test 4', 'created_at': '2026-11-16T06:35:29.822092-06:00'}),
    ('chats/dove_at_brite_co__dustin_lemick_at_brite_co/messages', 'mem726',
     {'from': 'dove@brite.co', 'body': 'unsent a message', 'unsent': True, 'created_at': '2026-11-16T06:35:40.883736-06:00'}),
    ('chats/dove_at_brite_co__dustin_lemick_at_brite_co/messages', 'mem728',
     {'from': 'dove@brite.co', 'body': 'Nice', 'created_at': '2026-11-16T06:35:48.258888-06:00'}),
    ('chats/grp__christine_belling_at_brite_co__dove_at_brite_co__stephanie_block_at_brite_co/messages', 'mem712',
     {'from': 'dove@brite.co', 'body': 'try', 'topic': 'Cover story', 'created_at': '2026-11-14T17:29:38.903181-06:00'}),
    ('posts/mem709/comments', 'mem711',
     {'author_email': 'dove@brite.co', 'body': 'bd', 'parent_id': None, 'media_key': None,
      'created_at': '2026-11-14T01:42:23.159794-06:00'}),
    ('notifications', 'mem713', {'user_email': 'christine.belling@brite.co', 'actor_email': 'dove@brite.co',
                                 'text': 'Dove Tugadi in October Issue Crew (Cover story): try',
                                 'created_at': '2026-11-14T17:29:38.934595-06:00'}),
    ('notifications', 'mem714', {'user_email': 'stephanie.block@brite.co', 'actor_email': 'dove@brite.co',
                                 'text': 'Dove Tugadi in October Issue Crew (Cover story): try',
                                 'created_at': '2026-11-14T17:29:38.941858-06:00'}),
    ('notifications', 'mem719', {'user_email': 'dove@brite.co', 'actor_email': 'cameron.chapman@brite.co',
                                 'text': 'Cameron Chapman sent you a message: testinh msg popup on android',
                                 'created_at': '2026-11-16T06:33:46.673909-06:00'}),
    ('notifications', 'mem721', {'user_email': 'dove@brite.co', 'actor_email': 'cameron.chapman@brite.co',
                                 'text': 'Cameron Chapman sent you a message: test fail, again',
                                 'created_at': '2026-11-16T06:34:19.655540-06:00'}),
    ('notifications', 'mem723', {'user_email': 'dove@brite.co', 'actor_email': 'cameron.chapman@brite.co',
                                 'text': 'Cameron Chapman sent you a message: test 3 hidden bubble',
                                 'created_at': '2026-11-16T06:34:48.109096-06:00'}),
    ('notifications', 'mem725', {'user_email': 'dove@brite.co', 'actor_email': 'dustin.lemick@brite.co',
                                 'text': 'Dustin Lemick sent you a message: test 4',
                                 'created_at': '2026-11-16T06:35:29.861570-06:00'}),
    ('notifications', 'mem727', {'user_email': 'dustin.lemick@brite.co', 'actor_email': 'dove@brite.co',
                                 'text': 'Dove Tugadi sent you a message: Reply',
                                 'created_at': '2026-11-16T06:35:40.925027-06:00'}),
    ('notifications', 'mem729', {'user_email': 'dustin.lemick@brite.co', 'actor_email': 'dove@brite.co',
                                 'text': 'Dove Tugadi sent you a message: Nice',
                                 'created_at': '2026-11-16T06:35:48.297469-06:00'}),
    ('face_choice', 'dove@brite.co', {'choice': 'ask', 'at': '2026-11-16T01:59:43.287219-06:00', 'where': 'first_visit'}),
    ('face_choice', 'cameron.chapman@brite.co', {'choice': 'no', 'at': '2026-11-16T01:59:55.762523-06:00', 'where': 'first_visit'}),
    ('face_choice', 'dustin.lemick@brite.co', {'choice': 'yes', 'at': '2026-11-16T06:35:19.748274-06:00', 'where': 'first_visit'}),
)
STORE_CLEAN_TITLE = ('esme.galvan@brite.co', 'Senior Underwriter - Team Lead', 'Senior Underwriter, Team Lead')
_STORE_CLEAN = {'done': False}
import threading as _sc_threading   # STORE-CLEAN: one run per serving process
_STORE_CLEAN_LOCK = _sc_threading.Lock()


def _sc_at(m):
    return str((m or {}).get('created_at') or '')


def _sc_words(m):
    """The list preview a message writes when it is a conversation's latest word (the send's own rule)."""
    return (plain_preview(m.get('body') or '')[:120]
            or _feed_mod._wordless_label(m.get('post_card'), m.get('poll'), m.get('media')))


def _sc_pointed(path, did, coll, gone):
    """True when a record the step keeps still points at this one: a reply that quotes a message or answers a
    comment, a note that opens it, a report on it. Removing it would leave that record leading to a hole."""
    notes = coll(_feed_mod.NOTIFICATIONS_COLLECTION)
    seg = path.split('/')
    if len(seg) == 3 and seg[0] == _feed_mod.CHATS_COLLECTION and seg[2] == 'messages':
        link = 'chatmsg:%s:%s' % (seg[1], did)
        return (any(m.get('reply_to') == did and (path, mid) not in gone for mid, m in coll(path).items())
                or any(n.get('link') == link and (_feed_mod.NOTIFICATIONS_COLLECTION, nid) not in gone
                       for nid, n in notes.items()))
    if len(seg) == 3 and seg[0] == _feed_mod.POSTS_COLLECTION and seg[2] == _feed_mod.COMMENTS_SUBCOLLECTION:
        return (any(c.get('parent_id') == did and (path, cid) not in gone for cid, c in coll(path).items())
                or any(n.get('post_id') == seg[1] and str(n.get('link') or '').endswith(':' + did)
                       and (_feed_mod.NOTIFICATIONS_COLLECTION, nid) not in gone for nid, n in notes.items())
                or any(r.get('post_id') == seg[1] and r.get('comment_id') == did
                       for r in coll(_feed_mod.REPORTS_COLLECTION).values()))
    return False


def _sc_settle(tid, t, rows, out):
    """A conversation the step takes messages `out` from, `rows` ({id: message}) what stays: ('remove', None) for a
    direct one left with nothing, else ('set', patch). A field follows only when a removed message wrote it (its time
    on updated_at or on its thread's stamp, its words and sender on the preview), so nothing else of it moves."""
    group = _feed_mod._heal_kind(tid, dict(t)).get('kind') == 'group' or tid.startswith('gchat__')
    if not group and not _feed_mod._is_ticket_thread(tid) and not [m for m in rows.values() if not m.get('unsent')]:
        return 'remove', None
    live = [m for m in rows.values() if not (m.get('deliver_at') and not m.get('delivered'))]
    said = [m for m in live if not m.get('action') and not m.get('unsent')]
    times = {_sc_at(m) for m in out}
    patch = {}
    if str(t.get('updated_at') or '') in times and live:
        patch['updated_at'] = _sc_at(max(live, key=_sc_at))
    wrote = any((t.get('last_from') or '').lower() == (m.get('from') or '').lower()
                and (t.get('last_body') or '') in ({_sc_words(m)} | ({'Unsent a message'} if m.get('unsent') else set()))
                for m in out)
    if wrote:
        last = max(said, key=_sc_at) if said else None
        patch['last_body'] = _sc_words(last) if last else ''
        patch['last_from'] = (last.get('from') or '').lower() if last else (t.get('last_from') or '')
    if group and isinstance(t.get('topic_at'), dict):
        def topic(m):
            return _feed_mod._canon_topic(t, m.get('topic')) or ((m.get('topic') or '').strip() or 'General')
        stamps = {}
        for m in out:
            key = _feed_mod._topic_key(topic(m))
            same = [r for r in live if topic(r) == topic(m)]
            if str(t['topic_at'].get(key) or '') in times and same:
                stamps[key] = _sc_at(max(same, key=_sc_at))
        if stamps:
            patch['topic_at'] = stamps
    return 'set', patch


def _sc_post_patch(post, rows, out, ids):
    """The update a post takes when the step removes its comments `out` (ids `ids`) and `rows` stay: its count (a
    removed comment was on the post itself, never on one of its photos), its map of hidden comments, its commenters
    and its Recent activity as the comments it still holds make them."""
    fx = _feed_mod._fx
    patch = {'comment_count': fx.Increment(-len(out))}
    hidden = post.get('hidden_comments') if isinstance(post.get('hidden_comments'), dict) else {}
    for cid in ids:
        if cid in hidden:
            patch['hidden_comments.' + cid] = fx.DELETE_FIELD
    still = {(c.get('author_email') or '').lower() for c in rows.values()}
    have = {str(x).lower() for x in (post.get('commenters') or [])}
    drop = sorted(e for e in {(c.get('author_email') or '').lower() for c in out} if e in have and e not in still)
    if drop:
        patch['commenters'] = fx.ArrayRemove(drop)
    if post.get('activity_kind') == 'comment' and str(post.get('activity_at') or '') in {_sc_at(c) for c in out}:
        if rows:
            patch['activity_at'] = _sc_at(max(rows.values(), key=_sc_at))
        else:
            patch['activity_at'] = fx.DELETE_FIELD
            patch['activity_kind'] = fx.DELETE_FIELD
    return patch


def store_clean_once():
    """STORE-CLEAN: the one-time step above, on this server's local store. Its record, or None when it changed
    nothing (a store on Firestore, a store that ran it already, a store that holds none of it, a copy that failed)."""
    db = firestore_client
    if not db or not getattr(db, '_persist_path', None):
        return None
    cache = {}

    def coll(path):
        # one read of each collection, by stream: a store that never held the path gains no empty collection
        if path not in cache:
            cache[path] = {s.id: (s.to_dict() or {}) for s in db.collection(path).stream()}
        return cache[path]
    if (coll(STORE_STEPS[0]).get(STORE_STEPS[1]) or {}).get(STORE_CLEAN_STEP):
        return None
    gone, kept, missing = [], [], []
    for path, did, want in STORE_CLEAN_RECORDS:
        cur = coll(path).get(did)
        if cur is None:
            missing.append('%s/%s' % (path, did))
        elif all(cur.get(k) == v for k, v in want.items()):
            gone.append((path, did, cur))
        else:
            kept.append('%s/%s (changed since)' % (path, did))
    while True:   # a record something kept still points at stays, and so does whatever points at it in turn
        ids = {(p, i) for p, i, _ in gone}
        stay = [g for g in gone if _sc_pointed(g[0], g[1], coll, ids)]
        if not stay:
            break
        for g in stay:
            gone.remove(g)
            kept.append('%s/%s (something still points at it)' % (g[0], g[1]))
    email, was, now = STORE_CLEAN_TITLE
    title = (coll(EMPLOYEES_COLLECTION).get(email) or {}).get('title') == was
    if not gone and not title:
        return None
    ok, where = _robot._backup(db, STORE_CLEAN_STEP)   # the store as it stands, beside it, before anything goes
    if not ok:
        print('[STORE] one-time clean-up %s waits for the next start: the store could not be copied first (%s); '
              'nothing was removed' % (STORE_CLEAN_STEP, where), flush=True)
        return None
    chats, posts_c = _feed_mod.CHATS_COLLECTION, _feed_mod.POSTS_COLLECTION
    b = db.batch()
    for path, did, _ in gone:
        b.delete(db.collection(path).document(did))
    notes_to = sorted({(d.get('user_email') or '').lower() for p, _i, d in gone if p == _feed_mod.NOTIFICATIONS_COLLECTION})
    chat_people, dropped, settled, posts = set(), [], [], []
    for tid in sorted({p.split('/')[1] for p, _i, _d in gone if p.startswith(chats + '/')}):
        t = coll(chats).get(tid)
        if t is None:
            continue
        path = '%s/%s/messages' % (chats, tid)
        out_ids = {i for p, i, _d in gone if p == path}
        rows = {i: m for i, m in coll(path).items() if i not in out_ids}
        act, patch = _sc_settle(tid, t, rows, [d for p, _i, d in gone if p == path])
        chat_people.update(x for x in (t.get('participants') or []) if isinstance(x, str))
        if act == 'remove':
            b.delete(db.collection(chats).document(tid))
            dropped.append(tid)
        elif patch:
            b.set(db.collection(chats).document(tid), patch, merge=True)
            settled.append(tid)
    for pid in sorted({p.split('/')[1] for p, _i, _d in gone if p.startswith(posts_c + '/')}):
        post = coll(posts_c).get(pid)
        if post is None:
            continue
        path = '%s/%s/%s' % (posts_c, pid, _feed_mod.COMMENTS_SUBCOLLECTION)
        out_ids = [i for p, i, _d in gone if p == path]
        rows = {i: c for i, c in coll(path).items() if i not in out_ids}
        b.update(db.collection(posts_c).document(pid),
                 _sc_post_patch(post, rows, [d for p, _i, d in gone if p == path], out_ids))
        posts.append(pid)
    if title:
        b.set(db.collection(EMPLOYEES_COLLECTION).document(email), {'title': now}, merge=True)
    rec = {'at': _now_iso(), 'removed': ['%s/%s' % (p, i) for p, i, _d in gone] + ['%s/%s' % (chats, t) for t in dropped],
           'settled': ['%s/%s' % (chats, t) for t in settled] + ['%s/%s' % (posts_c, p) for p in posts],
           'title': ('%s/%s' % (EMPLOYEES_COLLECTION, email)) if title else '', 'kept': kept, 'missing': missing,
           'backup': os.path.basename(where) if where else ''}
    b.set(db.collection(STORE_STEPS[0]).document(STORE_STEPS[1]), {STORE_CLEAN_STEP: rec}, merge=True)
    b.commit()   # the local store takes it all in one save: the file holds the store before the step or after it

    def kind(p):
        return {'chats': 'messages', 'posts': 'comments', 'notifications': 'notifications',
                'face_choice': 'Photos of you answers of'}.get(p.split('/')[0], p)
    named = {}
    for p, i, _d in gone:
        named.setdefault(kind(p), []).append(i)
    said = []
    if gone:   # the store: what went, and what of its list stayed (a store that held none of it names only its title)
        said.append('%d records typed while testing removed (%s)'
                    % (len(gone), '; '.join('%s %s' % (k, ', '.join(v)) for k, v in named.items())))
    if dropped:
        said.append('%d conversation%s left with nothing removed (%s)'
                    % (len(dropped), '' if len(dropped) == 1 else 's', ', '.join(dropped)))
    if settled or posts:
        said.append('%d preview%s and %d post%s put right' % (len(settled), '' if len(settled) == 1 else 's', len(posts),
                                                              '' if len(posts) == 1 else 's'))
    if title:
        said.append('%s now reads "%s"' % (email, now))
    if gone:
        said.append('kept %d that no longer read as typed%s' % (len(kept), (' (%s)' % ', '.join(kept)) if kept else ''))
        said.append('%d already gone' % len(missing))
    print('[STORE] one-time clean-up %s: %s; the store before it: %s' % (STORE_CLEAN_STEP, '; '.join(said), where or 'no file'),
          flush=True)
    try:   # what this process holds from before the step is read again, and every open view moves on the live beat
        if title:
            invalidate_roster_cache()
        if posts:
            _feed_mod.fv_reset()
        achievements_mod._forget_snapshot()
        live_mod.people(notes_to, 'notif')
        live_mod.people(sorted(chat_people), 'chats')
        live_mod.mark(*((['chats_all'] if dropped or settled else []) + (['posts'] if posts else [])
                        + (['directory'] if title else [])))
    except Exception as e:
        print('[STORE] one-time clean-up %s: the views will catch up on their next change (non-fatal): %r'
              % (STORE_CLEAN_STEP, e), flush=True)
    return rec


@app.before_request
def _store_clean_gate():
    """STORE-CLEAN: the one-time step runs on the first request a serving process answers, never at import (CLAUDE.md's
    runtime radius: the debug reloader's watching parent, the dev supervisor and gunicorn's master serve nothing, so
    they never run it). A flag check after the first time; it never fails the request it rides on."""
    if _STORE_CLEAN['done']:
        return
    with _STORE_CLEAN_LOCK:
        if _STORE_CLEAN['done']:
            return
        try:
            store_clean_once()
        except Exception as e:
            print('[STORE] one-time clean-up %s stopped early (non-fatal; nothing is saved until it finishes, and it '
                  'runs again at the next start): %r' % (STORE_CLEAN_STEP, e), flush=True)
        finally:
            _STORE_CLEAN['done'] = True


def _add_submission(collection, doc):
    """Create a queue submission with an auto-id. Returns the new id or None."""
    if not firestore_client:
        return None
    _, ref = firestore_client.collection(collection).add(doc)
    return ref.id


def _list_collection(collection):
    """Return all docs in a collection, newest first, with their id attached."""
    if not firestore_client:
        return []
    out = []
    for d in firestore_client.collection(collection).stream():
        item = d.to_dict() or {}
        item['id'] = d.id
        out.append(item)
    out.sort(key=lambda x: x.get('created_at', ''), reverse=True)
    return out


# ---- Contributor submission endpoints (any signed-in @brite.co user) --------

@app.route('/api/me', methods=['GET'])
def me_profile():
    """The signed-in user's own roster record, for prefilling the spotlight form
    (name/title/birthday/anniversary/photo come from our records / BigQuery)."""
    user = get_current_user() or {}
    email = (user.get('email') or '').strip().lower()
    # D84 FC-1 (spec 12.1): whether the person still has Photos of you to
    # answer; a store that cannot say answers 503, never "not answered" (the
    # stage) or "answered" (the D84-B1 security review, F8).
    try:
        _fc_needed = _faces.choice_needed(email)
    except _faces.ChoiceUnavailable:
        return _faces.unavailable_answer()
    emp = get_employee(email) or {}
    _true_admin_me = False
    try:
        from backend import groups as _groups_mod_me
        _true_admin_me = _groups_mod_me.is_true_admin(user)
    except Exception:
        _true_admin_me = False
    return jsonify({
        'success': True,
        'email': email,
        'is_true_admin': _true_admin_me,   # D44-40: the UI locks admin-set facts for everyone else
        'name': user.get('name') or emp.get('name', ''),
        'title': emp.get('title', ''),
        'department': emp.get('department', ''),
        'birthday_month': _as_bday_int(emp.get('birthday_month')),
        'birthday_day': _as_bday_int(emp.get('birthday_day')),
        'anniversary_month': _as_bday_int(emp.get('anniversary_month')),
        'anniversary_day': _as_bday_int(emp.get('anniversary_day')),
        'photo_url': emp.get('photo_url', ''),
        'notification_prefs': emp.get('notification_prefs', {}),
        'location': emp.get('location', ''),
        'country': emp.get('country', ''),
        'agency': emp.get('agency', ''),
        'work_phone': emp.get('work_phone', ''),
        'linkedin_url': emp.get('linkedin_url', ''),
        # D84 FC-1 (spec 12.1): true until the person has answered Photos of
        # you; the app draws the first-visit stage before anything else.
        'face_choice_needed': _fc_needed,
    })


# SEC-2: the self-profile save of a person an admin removed from the directory.
PROFILE_REMOVED_REFUSAL = ('An administrator removed you from the directory, so your profile cannot be saved. '
                           'Ask them to add you back.')


@app.route('/api/me/profile', methods=['POST'])
def update_my_profile():
    """Self-service profile editing: any signed-in user updates their OWN
    roster record - photo, title, department, birthday. Keeps the directory
    current and fixes birthday gaps at the source without an editor chasing.
    Never touches `active`, email, or anniversary (those stay editor/sync
    territory), and a self-set photo is marked photo_cached so the BigQuery
    sync won't overwrite it."""
    user = get_current_user() or {}
    email = (user.get('email') or '').strip().lower()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    if not firestore_client:
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    try:
        emp = get_employee(email)
        if not emp:
            # SEC-2 (SEC-1's open item): someone an admin REMOVED (their
            # removal tombstone, sync_tombstones) never puts themselves back
            # in the directory by saving their profile; only an admin's Add a
            # person does (which also ends every older session). Nothing is
            # written.
            if _tombstone(email):
                return jsonify({'success': False, 'error': PROFILE_REMOVED_REFUSAL}), 403
            # Not in the roster yet (e.g. brand-new hire before the sync ran):
            # create a minimal self-record.
            emp = {'name': user.get('name') or email.split('@')[0], 'email': email, 'active': True}

        data = json_body()
        # D44-40 (required): admin-set facts - title, department, agency, work
        # location - accept only a TRUE admin's hand (editors and explicit
        # overrides; the leader fallback does not count). Everyone still
        # owns their personal fields: photo, cover, how they work, phone,
        # LinkedIn, birthday, country.
        _is_true_admin_self = False
        try:
            from backend import groups as _groups_mod
            _is_true_admin_self = _groups_mod.is_true_admin(user)
        except Exception:
            _is_true_admin_self = False
        # D78-351: the drop is no longer silent. The keys that were refused
        # travel back so every caller can say which facts the office keeps,
        # instead of toasting "Profile updated" over a write that did not
        # happen.
        _ignored_locked = []
        if not _is_true_admin_self:
            for _locked in ('title', 'department', 'agency', 'location'):
                if _locked in data:
                    _ignored_locked.append(_locked)
                data.pop(_locked, None)
        if 'title' in data:
            emp['title'] = (data.get('title') if isinstance(data.get('title'), str) else '').strip()[:120]
        if 'department' in data:
            emp['department'] = (data.get('department') if isinstance(data.get('department'), str) else '').strip()[:120]
        if 'employment_type' in data:
            et = clean_str(data.get('employment_type'), 60).lower()   # D78-152
            if et in ('', 'remote', 'hybrid', 'on-site', 'contract'):
                emp['employment_type'] = et
        # D78-118: read the RAW number and refuse it, the way the roster
        # editor does. _as_bday_int maps anything outside 0-31 to 0, so a
        # typed 99 used to arrive already looking like "unknown" and wiped the
        # person's birthday behind a success. 0 still means "not set".
        if 'birthday_month' in data:
            raw = data.get('birthday_month')
            bm = 0 if raw is None or raw == '' else as_int(raw, lo=0, hi=12, default=-1)
            if bm < 0:
                return jsonify({'success': False, 'error': 'The birthday month is 1 to 12.'}), 400   # D78-362
            emp['birthday_month'] = bm
        if 'birthday_day' in data:
            raw = data.get('birthday_day')
            bd = 0 if raw is None or raw == '' else as_int(raw, lo=0, hi=31, default=-1)
            if bd < 0:
                return jsonify({'success': False, 'error': 'The birthday day is 1 to 31.'}), 400   # D78-362
            emp['birthday_day'] = bd
        if 'photo_url' in data:
            # D78-368: same-pipeline media only on the self-serve route.
            photo = _clean_profile_image(data.get('photo_url'))
            if _refused_input(data.get('photo_url'), photo):
                # D78-1850: refused; the stored photo and photo_cached stay.
                return jsonify({'success': False, 'error': PROFILE_IMAGE_REFUSAL}), 400
            # D84 FC-1 (the D84-B1 security review, F11): a new photo waits for Photos of you
            if photo and photo != (emp.get('photo_url') or ''):
                _fw = _faces.wall(email, [photo])
                if _fw:
                    return _fw
            emp['photo_url'] = photo
            emp['photo_cached'] = True  # self-chosen photo beats the sync's thumbnail
        if 'cover_url' in data:
            cover = _clean_profile_image(data.get('cover_url'))
            if _refused_input(data.get('cover_url'), cover):
                return jsonify({'success': False, 'error': PROFILE_IMAGE_REFUSAL}), 400   # D78-1850
            # D84 FC-1 (the D84-B1 security review, F11): a new cover waits for Photos of you
            if cover and cover != (emp.get('cover_url') or ''):
                _fw = _faces.wall(email, [cover])
                if _fw:
                    return _fw
            # D81-01 (OT-20): a different cover photo starts centred; the last
            # photo's position is not its own.
            if cover != (emp.get('cover_url') or ''):
                emp['cover_focus'] = 50
            emp['cover_url'] = cover
        if 'cover_focus' in data:
            # D81-01 (OT-20, spec 1.8.3): Reposition stores where the cover's
            # picture sits, 0 (its top) to 100 (its foot); read after cover_url,
            # so a request that sets both keeps the position it names.
            focus = _clean_cover_focus(data.get('cover_focus'))
            if focus is None:
                return jsonify({'success': False, 'error': COVER_FOCUS_REFUSAL}), 400
            emp['cover_focus'] = focus
        if 'cover_focus' in data or 'cover_url' in data:
            # D81-01 (OT-20): a position belongs to the picture it was set on.
            # cover_focus_for names that picture: the one the page says it
            # placed (the page may have drawn an older roster), else the one
            # this request leaves on the cover. The directory answers the
            # position only while the cover still shows that picture, so a
            # cover changed from another device starts centred. The name is
            # only ever compared, never shown or fetched.
            _named = data.get('cover_focus_for') if 'cover_focus' in data else None
            emp['cover_focus_for'] = (clean_str(_named, 600) if isinstance(_named, str)
                                      else (emp.get('cover_url') or ''))
        if 'location' in data:
            emp['location'] = clean_str(data.get('location'), 120)   # D78-152
        if 'country' in data:
            # D42-05: feeds the national holidays (D78-152). D79-18: stored
            # by its name when it resolves ("usa" becomes "United States").
            emp['country'] = canonical_country(clean_str(data.get('country'), 60))
        if 'work_phone' in data:
            emp['work_phone'] = _clean_phone(data.get('work_phone'))
        if 'linkedin_url' in data:
            linkedin = _clean_linkedin(data.get('linkedin_url'))
            if _refused_input(data.get('linkedin_url'), linkedin):
                return jsonify({'success': False, 'error': LINKEDIN_REFUSAL}), 400   # D78-1849
            emp['linkedin_url'] = linkedin
        if 'agency' in data:
            emp['agency'] = clean_str(data.get('agency'), 120)   # D78-152
        if 'notification_prefs' in data and isinstance(data.get('notification_prefs'), dict):
            allowed = {'comments', 'replies', 'stand_queued', 'queued',
                       'channel_slack', 'channel_email', 'channel_push'}
            merged = dict(emp.get('notification_prefs') or {})
            merged.update({k: _as_bool(v) for k, v in data['notification_prefs'].items() if k in allowed})
            emp['notification_prefs'] = merged
        # D78-763: February 31 is refused, whichever half was just typed.
        if 'birthday_month' in data or 'birthday_day' in data:
            bad_date = _impossible_day_error(emp.get('birthday_month'), emp.get('birthday_day'), 'birthday')
            if bad_date:
                return jsonify({'success': False, 'error': bad_date}), 400
        # hide_birthday is retired (D6-21: birthdays always celebrate); the
        # write path is gone so no client can quietly re-enable it. The read
        # guards downstream stay as harmless belt-and-braces for old records.
        if not upsert_employee(email, emp):
            return jsonify({'success': False, 'error': STORAGE_DOWN}), 500
        safe_print(f"[API] Self-profile update by {email}")
        # D78-761: the retired flag never travels back to a client that has no
        # way to set it. Legacy records keep it in storage (the read guards
        # above still honour it); only the reply leaves it out.
        profile = {k: v for k, v in emp.items() if k != 'hide_birthday'}
        return jsonify({'success': True, 'profile': profile, 'ignored': _ignored_locked})   # D78-351
    except Exception as e:
        safe_print(f"[API] Self-profile update error: {e}")
        traceback.print_exc()   # D78-370
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@app.route('/api/submit/spotlight', methods=['POST'])
def submit_spotlight():
    """Create/update the submitter's OWN spotlight profile (keyed by their email
    from the session, so nobody can submit as someone else)."""
    if not firestore_client:
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    email = _current_email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    user = get_current_user() or {}
    doc = _pick(json_body(), SPOTLIGHT_FIELDS)
    # D78-763: the spotlight form fills a missing roster birthday, so it is
    # held to the same date rule as the profile before anything is saved.
    bad_date = _impossible_day_error(json_body().get('birthday_month'), json_body().get('birthday_day'), 'birthday')
    if bad_date:
        return jsonify({'success': False, 'error': bad_date}), 400
    # D84 FC-1 (the D84-B1 security review, F11): a spotlight that carries a photo waits for Photos of you
    _sp_photo = doc.get('photo_url')
    _fw = _faces.wall(email, _sp_photo if isinstance(_sp_photo, list) else [_sp_photo])
    if _fw:
        return _fw
    doc['email'] = email
    doc.setdefault('name', user.get('name') or email.split('@')[0])
    doc['submitted_by'] = email
    doc['status'] = 'submitted'
    try:
        ref = firestore_client.collection(SPOTLIGHT_COLLECTION).document(email)
        snap = ref.get()
        doc['created_at'] = (snap.to_dict() or {}).get('created_at', _now_iso()) if snap.exists else _now_iso()
        doc['updated_at'] = _now_iso()
        ref.set(doc, merge=True)
        # If they gave a birthday and we don't have one on file, fill it in the
        # roster (OUR Firestore DB - never BigQuery). Non-destructive: an existing
        # birthday is never overwritten, and the sync won't clobber it either.
        bmonth = _as_bday_int(json_body().get('birthday_month'))
        bday = _as_bday_int(json_body().get('birthday_day'))
        if bmonth and bday:
            rec = get_employee(email)
            if rec and not _as_bday_int(rec.get('birthday_month')):
                rec['birthday_month'] = bmonth
                rec['birthday_day'] = bday
                upsert_employee(email, rec)
                safe_print(f"[SUBMIT] Filled missing birthday for {email} from spotlight entry")
        safe_print(f"[SUBMIT] Spotlight profile saved for {email}")
        return jsonify({'success': True, 'id': email})
    except Exception as e:
        safe_print(f"[SUBMIT] Spotlight error: {e}")
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


def _submit_queue(collection, fields, required=()):
    email = _current_email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    if not firestore_client:
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    doc = _pick(json_body(), fields)
    # D78-064: a submission whose starred field is blank never reaches the
    # editors' inbox. The form checks it in place; the API refuses it too, so
    # an empty card cannot be filed around the form. D78-1864: _pick reads
    # each field through its shape first, so a starred field sent as a list,
    # a number or an object reads as blank and is refused with the same
    # sentence instead of being stored.
    for req_field, req_msg in required:
        value = doc.get(req_field)
        if value is None or (isinstance(value, str) and not value.strip()) or \
                (isinstance(value, (list, dict, tuple)) and not value):
            return jsonify({'success': False, 'error': req_msg}), 400
    # D84 FC-1 (the D84-B1 security review, F11): a company update's, a culture story's or a correction's files can be
    # carried into the newsletter as its photos, so a submission that carries a file waits for Photos of you, as every
    # photo door does
    _sub_files = doc.get('files') if isinstance(doc.get('files'), list) else []
    _fw = _faces.wall(email, [f for f in _sub_files if isinstance(f, str)])
    if _fw:
        return _fw
    # D78-1877: a nomination names a teammate who is on the active roster.
    if collection == NOMINATIONS_COLLECTION:
        doc['nominee'] = doc['nominee'].lower()
        nominee = get_employee(doc['nominee'])
        if not nominee or nominee.get('active') is False:
            return jsonify({'success': False, 'error': 'Pick a teammate from the directory to nominate.'}), 400
    doc['submitted_by'] = email
    doc['submitter_name'] = (get_current_user() or {}).get('name', '')
    doc['status'] = 'new'
    doc['created_at'] = _now_iso()
    try:
        new_id = _add_submission(collection, doc)
        return jsonify({'success': True, 'id': new_id})
    except Exception as e:
        safe_print(f"[SUBMIT] {collection} error: {e}")
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@app.route('/api/submit/update', methods=['POST'])
def submit_update():
    return _submit_queue(UPDATE_SUBMISSIONS, UPDATE_FIELDS,
                         required=(('summary', 'Please write the update summary before you send it.'),))   # D78-064


@app.route('/api/submit/culture', methods=['POST'])
def submit_culture():
    return _submit_queue(CULTURE_SUBMISSIONS, CULTURE_FIELDS,
                         required=(('content', 'Please write the content you want to share.'),))   # D78-064


@app.route('/api/submit/correction', methods=['POST'])
def submit_correction():
    return _submit_queue(CORRECTION_SUBMISSIONS, CORRECTION_FIELDS,
                         required=(('changes', 'Please describe what you are changing or adding.'),))   # D78-064


@app.route('/api/submit/nomination', methods=['POST'])
def submit_nomination():
    # D78-1877: the route had no starred field, so an empty nomination was
    # filed into the editors' queue by API. It now names its nominee.
    return _submit_queue(NOMINATIONS_COLLECTION, NOMINATION_FIELDS,
                         required=(('nominee', 'Name the teammate you are nominating.'),))


@app.route('/api/me/submissions', methods=['GET'])
def my_submissions():
    """List the current user's own submissions so they can review/update them."""
    email = _current_email()
    if not firestore_client:
        return jsonify({'success': True, 'submissions': {}})
    try:
        snap = firestore_client.collection(SPOTLIGHT_COLLECTION).document(email).get()
        result = {'spotlight': (snap.to_dict() if snap.exists else None)}
        for key, coll in _QUEUE_COLLECTIONS.items():
            items = []
            for d in firestore_client.collection(coll).where('submitted_by', '==', email).stream():
                it = d.to_dict() or {}
                it['id'] = d.id
                items.append(it)
            items.sort(key=lambda x: x.get('created_at', ''), reverse=True)
            result[key] = items
        return jsonify({'success': True, 'submissions': result})
    except Exception as e:
        safe_print(f"[SUBMIT] my_submissions error: {e}")
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


# ---- Editor curation endpoints (editor-only via the gate) -------------------

@app.route('/api/submissions/spotlight', methods=['GET'])
def list_spotlight_submissions():
    """All spotlight profiles for the builder's 'select a spotlight' picker."""
    return jsonify({'success': True, 'submissions': _list_collection(SPOTLIGHT_COLLECTION)})


@app.route('/api/submissions/spotlight/<path:email>', methods=['GET'])
def get_spotlight_submission(email):
    if not firestore_client:
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    snap = firestore_client.collection(SPOTLIGHT_COLLECTION).document(email.strip().lower()).get()
    if not snap.exists:
        return jsonify({'success': False, 'error': 'That spotlight entry no longer exists.'}), 404   # D78-1874
    data = snap.to_dict() or {}
    data['id'] = email.strip().lower()
    return jsonify({'success': True, 'submission': data})


@app.route('/api/submissions/<sub_type>', methods=['GET'])
def list_queue_submissions(sub_type):
    """List a curated queue (updates / culture / corrections / nominations)."""
    collection = _queue_collection(sub_type)
    if not collection:
        return jsonify({'success': False, 'error': 'That queue does not exist.'}), 404
    return jsonify({'success': True, 'submissions': _list_collection(collection)})


@app.route('/api/submissions/<sub_type>/<sub_id>/status', methods=['POST'])
def set_submission_status(sub_type, sub_id):
    """Mark a queued submission used/archived so it drops out of the picker."""
    collection = _queue_collection(sub_type)
    if not collection:
        return jsonify({'success': False, 'error': 'That queue does not exist.'}), 404
    if not firestore_client:
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    # D78-1868: status, reason and issue are read as text. A list sent as
    # the status used to raise on .strip() outside the try and answer a 500.
    body = json_body()
    status = clean_str(body.get('status'), 40)
    reason = clean_str(body.get('reason'), 300)
    extra = clean_str(body.get('reason_extra'), 400)   # D79-24: the editor's note, read by the author as the queue route reads it
    if status not in ('new', 'used', 'approved', 'archived', 'deferred'):
        return jsonify({'success': False, 'error': 'That status does not exist.'}), 400   # D78-1874
    try:
        doc_ref = firestore_client.collection(collection).document(sub_id)
        prev_snap = doc_ref.get()
        if not prev_snap.exists:
            # D46 QA catch: set(merge) on a made-up id fabricated a ghost
            # queue row; an unknown submission is a 404, not a create.
            return jsonify({'success': False, 'error': 'That submission no longer exists.'}), 404   # D78-1874
        prev = prev_snap.to_dict() or {}
        # D79-24: not in this issue and held for later both ask why; the
        # server refuses either without a reason, so no road can go silent.
        if status in ('archived', 'deferred') and not reason:
            return jsonify({'success': False, 'error': 'Choose a reason first.'}), 400
        patch = {'status': status, 'status_updated_at': _now_iso()}
        # D79-24: an entry that leaves an issue it was pulled into (archived,
        # or put back in the inbox as new) loses the issue's stamp, so
        # _notify_issue_release can never tell its author "your post is in
        # it" when the issue goes out.
        if status in ('archived', 'new') and prev.get('issue_key'):
            patch['issue_key'] = ''
        if status in ('archived', 'new', 'deferred') and prev.get('issue_tracked'):
            patch['issue_tracked'] = False   # D79-24: it left the issue, so the send's list no longer speaks for it
        # D78-255: the reason an editor gives when holding an entry is kept on
        # the entry, so the builder's inbox can say why it is waiting instead
        # of redrawing it as if nothing had happened. It leaves with the hold.
        if status == 'deferred':
            patch['hold_reason'] = reason   # D78-1868
        elif prev.get('hold_reason'):
            patch['hold_reason'] = ''
        # The issue this pick belongs to, so release notifications go only to
        # the entries of the issue that actually went out.
        issue_key = clean_str(body.get('issue'), 40).lower()   # D78-1868
        if status in ('used', 'approved') and issue_key:
            patch['issue_key'] = issue_key
            # D79-24 (RW4-L2-01): the builder that sends tracked:true records
            # this pick's src in its draft, so at the send its in_issue list
            # speaks for this entry (_notify_issue_release).
            patch['issue_tracked'] = bool(body.get('tracked'))
        # The curator's choice to carry the post's poll into the issue (D4-29).
        if 'poll_included' in body:
            patch['poll_included'] = bool(body.get('poll_included'))
        doc_ref.set(patch, merge=True)

        # Deferred: held for a following issue - the author hears it, the
        # entry stays in the queue (it reads as open in the builder).
        if (status == 'deferred' and prev.get('source') == 'feed'
                and prev.get('status') != 'deferred' and prev.get('submitted_by')):
            text = 'Your post is being held for a following issue of the newsletter.'
            if reason:
                text += ' Reason: ' + close_sentence(reason)   # D78-945
            if extra:
                text += ' ' + close_sentence(extra)   # D79-24
            feed_notify(prev['submitted_by'], 'not_included', text, prev.get('post_id'))

        # Picked-for-the-issue is a soft heads-up; the real "you're in it"
        # notification fires when the issue actually goes out (see
        # _notify_issue_release), per the timing D2-19 requires.
        if (status in ('used', 'approved')
                and prev.get('source') == 'feed'
                and prev.get('status') not in ('used', 'approved')
                and prev.get('submitted_by')):
            feed_notify(prev['submitted_by'], 'queued',
                        'An editor picked your post for the next issue draft. '
                        'You will hear again the moment the issue goes out.',
                        prev.get('post_id'))
        # Not-included is never silent either: archiving a feed-sourced item
        # tells the author, with the editor's reason when one is given.
        if (status == 'archived'
                and prev.get('source') == 'feed'
                and prev.get('status') != 'archived'
                and prev.get('submitted_by')):
            text = 'Your post was not included in this issue of the newsletter.'
            if reason:
                # D78-945: the editor's reason closes its own sentence, so it
                # never runs straight into "It stays on the feed".
                text += ' Reason: ' + close_sentence(reason)
            if extra:
                text += ' ' + close_sentence(extra)   # D79-24
            text += ' It stays on the feed, and it can still be picked for a future issue.'
            feed_notify(prev['submitted_by'], 'not_included', text, prev.get('post_id'))
        # D79-24: every decision that takes an entry out of an issue writes an
        # audit row, which is where an editor's reasons for their own post go.
        if status in ('archived', 'deferred') and prev.get('status') != status:
            try:
                label = clean_str(prev.get('title') or prev.get('summary') or prev.get('content') or sub_id, 80)
                groups_mod.log_action('platform', 'issue_declined' if status == 'archived' else 'issue_held', label,
                                      note=close_sentence(reason) + (' ' + close_sentence(extra) if extra else ''), target_id=sub_id)
            except Exception as e:
                safe_print(f"[SUBMIT] audit row failed: {e}")
        return jsonify({'success': True})
    except Exception as e:
        safe_print(f"[SUBMIT] set status error: {e}")
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@app.route('/api/submissions/queue-seen', methods=['GET', 'POST'])
def queue_seen():
    """D35-02 (required): the Admin door's badge counts what is NEW since the
    editor last visited the builder, not the whole standing queue. GET
    returns the caller's last-seen stamp; POST (fired on entering the
    builder) moves it to now. Per-editor, on their employee record, so it
    survives refreshes and devices."""
    user = get_current_user()
    email = _current_email()
    if not is_editor(user):
        return jsonify({'success': False, 'error': 'Only editors can do this.'}), 403
    if not firestore_client:
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    if request.method == 'POST':
        firestore_client.collection(EMPLOYEES_COLLECTION).document(_emp_key(email)).set(
            {'queue_seen_at': _now_iso()}, merge=True)
        return jsonify({'success': True, 'seen_at': _now_iso()})
    emp = get_employee(email) or {}
    return jsonify({'success': True, 'seen_at': emp.get('queue_seen_at') or ''})


@app.route('/api/submissions/new-count', methods=['GET'])
def queue_new_count():
    """D78-1882: the Admin door's badge number in one bounded read. The badge
    used to fetch the update, culture and correction queues in full (every
    entry ever filed, every status) to count the few that arrived since the
    editor last opened the builder. This asks each queue only for entries
    created after the editor's stamp, so the cost follows what is new, not
    the size of the archive. An entry counts while it is still open (new or
    held), the same rule the builder's inbox uses."""
    user = get_current_user()
    email = _current_email()
    if not is_editor(user):
        return jsonify({'success': False, 'error': 'Only editors can do this.'}), 403
    if not firestore_client:
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    seen = (get_employee(email) or {}).get('queue_seen_at') or ''
    seen = seen if isinstance(seen, str) else ''
    fresh = 0
    for coll in (UPDATE_SUBMISSIONS, CULTURE_SUBMISSIONS, CORRECTION_SUBMISSIONS):
        for snap in firestore_client.collection(coll).where('created_at', '>', seen).stream():
            if ((snap.to_dict() or {}).get('status') or 'new') not in ('used', 'archived', 'approved'):
                fresh += 1
    return jsonify({'success': True, 'fresh': fresh, 'seen_at': seen})


# ============================================================================
# INTEGRATIONS (pre-wired connectors; each activates when its key exists)
# ============================================================================

# 'connection' is the people-language name of the service BriteCo connects
# (D78-360). The 'env' list is the server's own plumbing and never leaves
# this process: it decides whether an integration is live, and nothing more.
INTEGRATIONS = [
    {'key': 'google_calendar', 'name': 'Google Calendar', 'connection': 'Google Workspace',
     'what': 'A dedicated BriteSide calendar for birthdays and work anniversaries, including third-party staff that Rippling misses.',
     'env': ['GOOGLE_SERVICE_ACCOUNT_JSON']},
    # D79-13: on when BriteSide's shared drive is named and the admin's
    # connection check has passed (the runtime's own Google identity is
    # enough, so no key file is required).
    {'key': 'google_drive', 'name': 'Google Drive', 'connection': 'Google Workspace',
     'what': 'Every event gets its own photo folder that anyone can add to, and Drive files can be attached to posts.',
     'env': ['BRITESIDE_DRIVE_ID'], 'ready': lambda: drive_mod.check_passed(),
     'checked': lambda: drive_mod._state().get('checked_at') or ''},
    # D78-766: Slack is two credentials doing two jobs, so it is two rows.
    # The bot token delivers people's notifications as direct messages; the
    # incoming webhook posts the new issue to the channel. One row keyed on
    # the token alone read "On" while the announcement failed, and "Not
    # connected yet" while it worked.
    {'key': 'slack', 'name': 'Slack notifications', 'connection': 'Slack',
     'what': "People's BriteSide notifications, delivered as Slack direct messages.",
     'env': ['SLACK_BOT_TOKEN']},
    {'key': 'slack_announcements', 'name': 'Slack announcements', 'connection': 'Slack channel',
     'what': 'New-issue posts to the announcements channel.',
     'env': ['SLACK_WEBHOOK_URL']},
    {'key': 'assembly', 'name': 'Assembly (BriteRewards)', 'connection': 'Assembly',
     'what': 'Shout-outs reflect on the feed with their BriteCo Bucks; interacting redirects to Assembly. Moves in-house when BriteRewards ships.',
     'env': ['ASSEMBLY_API_KEY']},
    {'key': 'clickup', 'name': 'ClickUp', 'connection': 'ClickUp',
     'what': 'Attach ClickUp tasks to posts for project context.',
     'env': ['CLICKUP_API_KEY']},
    {'key': 'tenor', 'name': 'GIFs and stickers (Tenor)', 'connection': 'Tenor',
     'what': 'Unlimited, always-fresh GIF and sticker search in the composer.',
     'env': ['TENOR_API_KEY']},
]


@app.route('/api/integrations', methods=['GET'])
def integrations_status():
    """The integrations panel: everything pre-built and waiting. An
    integration turns on the moment its credential lands in the environment,
    so Dylanne only adds a key, never wires code. Visible to every signed-in
    user (transparency, and the request path lives here); editors also see
    which service is still waiting to be connected, named the way a person
    names it (D78-360: the server's env-var names never reach the browser).
    Email is not listed (work Gmail is a given) but its delivery channel is
    reported for the Settings toggles."""
    user = get_current_user()
    if not user:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    editor = is_editor(user)
    out = []
    for item in INTEGRATIONS:
        # A '...'-shaped template placeholder never reads as configured (D30-R2).
        ready = all((os.environ.get(v) or '') and '...' not in (os.environ.get(v) or '') for v in item['env'])
        if ready and item.get('ready'):
            ready = bool(item['ready']())   # D79-13: a key alone is not a working connection
        row = {'key': item['key'], 'name': item['name'], 'what': item['what'],
               'active': ready}
        if editor and ready and item.get('checked'):
            row['checked_at'] = item['checked']()   # D79-13: "Checked with Drive <age> ago."
        if editor and not ready:
            # D78-360: the service's own name, not the variable that holds
            # its key. The plumbing stays in .env.example and the spec.
            row['waiting_on'] = item['connection']
        out.append(row)
    channels = integrations.channels_live()
    return jsonify({'success': True, 'integrations': out, 'channels': channels,
                    'is_editor': editor})


@app.route('/api/integrations/assembly/sync', methods=['POST'])
def integrations_assembly_sync():
    """Editor: pull recent Assembly recognitions and reflect each one on the
    feed as a shout-out carrying its BriteCo Bucks and Assembly link."""
    if not is_editor(get_current_user()):
        return jsonify({'success': False, 'error': 'Only editors can do this.'}), 403
    res = integrations.assembly_fetch_recognitions()
    if not res.get('ok'):
        return jsonify({'success': False, 'error': res.get('error')}), 503
    created = 0
    for rec in res['recognitions']:
        try:
            if reflect_assembly_recognition(rec):
                created += 1
        except Exception as e:
            safe_print(f"[INTEG] assembly reflect failed: {e}")
    return jsonify({'success': True, 'fetched': len(res['recognitions']), 'created': created})


@app.route('/api/integrations/assembly/give', methods=['POST'])
def integrations_assembly_give():
    """Signed-in user: give a teammate BriteCo Bucks through Assembly from
    inside BriteSide (the Reward button). Assembly enforces balances."""
    user = get_current_user()
    if not user:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    # The shared Assembly key is an ADMIN key: only editors spend through it,
    # only to active roster members, capped and rate-limited.
    if not is_editor(user):
        return jsonify({'success': False, 'error': 'Only editors send Bucks from here. Use Assembly directly.'}), 403   # D78-1874
    data = json_body()
    to = clean_str(data.get('email'), 200).lower()   # D78-152
    # D78-1868: the note is read as text before anything else happens. A
    # list used to be joined to a string after the hourly limit had already
    # counted the try, then answer a 500.
    message = clean_str(data.get('message'), 500)
    if not to or to == (user.get('email') or '').lower():
        return jsonify({'success': False, 'error': 'Pick a teammate to reward.'}), 400   # D78-1874
    target = get_employee(to)
    if not target or target.get('active') is False:
        return jsonify({'success': False, 'error': 'That person is not on the active roster.'}), 400   # D78-1874
    try:
        pts = int(data.get('points'))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Type the amount of BriteCo Bucks as a number.'}), 400   # D78-362
    if not (1 <= pts <= 500):
        return jsonify({'success': False, 'error': 'BriteCo Bucks must be 1 to 500 per reward.'}), 400   # D78-362
    if not _rate_ok('assembly_give:' + (user.get('email') or ''), 10, 3600):
        return jsonify({'success': False, 'error': 'You have sent ten rewards this hour. Try again later.'}), 429   # D78-1874
    res = integrations.assembly_give_points(to, pts,
                                            message + ' (via BriteSide from ' + (user.get('name') or user.get('email') or '') + ')')
    if not res.get('ok'):
        return jsonify({'success': False, 'error': res.get('error')}), 503
    return jsonify({'success': True, 'email': res.get('email')})


@app.route('/api/integrations/calendar/sync', methods=['POST'])
def integrations_calendar_sync():
    """Editor: push every birthday and work anniversary to the BriteSide
    Google Calendar as yearly all-day events (third-party staff included, since
    the roster is the source, not Rippling)."""
    if not is_editor(get_current_user()):
        return jsonify({'success': False, 'error': 'Only editors can do this.'}), 403
    res = integrations.calendar_sync(list_employees(), datetime.now(CHICAGO_TZ).year)
    if not res.get('ok'):
        return jsonify({'success': False, 'error': res.get('error')}), 503
    return jsonify({'success': True, 'created': res['created'], 'updated': res['updated']})


@app.route('/api/integrations/clickup/task', methods=['GET'])
def integrations_clickup_task():
    """Any signed-in user: preview a ClickUp task for attaching to a post."""
    res = integrations.clickup_task(request.args.get('id') or '')
    if not res.get('ok'):
        return jsonify({'success': False, 'error': res.get('error')}), 503
    return jsonify({'success': True, 'task': res['task']})


@app.route('/api/integrations/drive/files', methods=['GET'])
def integrations_drive_files():
    """Any signed-in user: search Drive for a file to attach."""
    res = integrations.drive_search((request.args.get('q') or '').strip()[:80])
    if not res.get('ok'):
        return jsonify({'success': False, 'error': res.get('error')}), 503
    return jsonify({'success': True, 'files': res['files']})


# Topic -> owners: the team that should act on a suggestion, beyond the
# editors who always see it. Configured per topic with SUGGESTION_ROUTES as
# JSON in the environment, e.g. {"Office and events": ["ops@brite.co"]}.
# ============================================================================
# SUGGESTION BOX (anonymous to peers, visible to admins)
# ============================================================================

def _suggestion_route_owners(topic):
    try:
        routes = json.loads(os.environ.get('SUGGESTION_ROUTES') or '{}')
        owners = routes.get(topic) or []
        return [str(o).strip().lower() for o in owners if str(o).strip()]
    except Exception:
        return []


SUGGESTIONS_COLLECTION = 'suggestions' 
SUGGESTION_TOPICS = ('Office and events', 'Food and celebrations', 'Workplace fixes',
                     'BriteSide integration request', 'Something else')


@app.route('/api/suggestions', methods=['POST'])
def add_suggestion():
    """The anonymous box: ideas and office suggestions, anonymous to peers but
    recorded with the author for admins (required). Separate from the
    app-feedback widget, which is for bugs and app requests."""
    email = _current_email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    if not firestore_client:
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    data = json_body()
    topic = data.get('topic') if isinstance(data.get('topic'), str) else ''
    topic = topic.strip()
    body = data.get('body') if isinstance(data.get('body'), str) else ''
    body = body.strip()[:2000]
    if topic not in SUGGESTION_TOPICS:
        return jsonify({'success': False, 'error': 'Pick a topic.'}), 400   # D78-1874
    if len(body) < 5:
        return jsonify({'success': False, 'error': 'Write a little more detail first.'}), 400   # D78-1874
    # D78-1427: every idea notifies every editor, so the box keeps the same
    # hourly limit as the app-feedback widget (feedback: 6 an hour). Counted
    # only once the idea is valid, so a refused draft never spends a turn.
    if not _rate_ok('suggestion:' + email, 6, 3600):
        return jsonify({'success': False, 'error': 'Plenty of ideas for one hour, thank you. Try again a bit later.'}), 429
    _, _sref = firestore_client.collection(SUGGESTIONS_COLLECTION).add({
        'topic': topic,
        'body': body,
        'author_email': email,   # admins see this; peers never do
        'status': 'new',
        'created_at': _now_iso(),
    })
    # Every editor hears about a new suggestion right away (authors stay
    # anonymous to peers, but the box only works if admins actually see it).
    try:
        # D78-1871: the idea is quoted through quote_snip, like every other
        # notification (D73-14): whole words, closed with the ellipsis
        # character, inside quotation marks. It used to be cut mid-word and
        # closed with three dots.
        # D78-1886: the quote ends on a whole word with one ellipsis
        # character, like every notification quote (quote_snip, D73-14).
        excerpt = quote_snip(body, 80)
        editors = set(EDITOR_EMAILS | _extra_editors())
        recipients = editors | set(_suggestion_route_owners(topic))
        for ed in sorted(recipients):
            if ed != email:
                # D78-1428: an editor's note names the idea itself, so opening
                # it lands ON the suggestion in the desk (the sugg__ thread
                # grammar the desk already reads). A route owner who is not an
                # editor cannot open the desk's suggestions, so their note
                # keeps landing on the box as before.
                feed_notify(ed, 'suggestion',
                            'New suggestion in the box (' + topic + '): "' + excerpt + '"',
                            thread=('sugg__' + _sref.id) if ed in editors else None)
    except Exception as exc:
        safe_print(f"[SUGGEST] editor notify failed: {exc}")
    return jsonify({'success': True})


@app.route('/api/suggestions', methods=['GET'])
def list_suggestions():
    """Editors read the box (with authors); non-editors see only their own."""
    email = _current_email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    if not firestore_client:
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    editor = is_editor(get_current_user())
    out = []
    for snap in firestore_client.collection(SUGGESTIONS_COLLECTION).stream():
        d = snap.to_dict() or {}
        d['id'] = snap.id
        d['status'] = d.get('status') or 'new'
        d['mine'] = d.get('author_email') == email
        if not editor:
            # D29-08 (required): submitted ideas are NOT open to the floor.
            # A non-admin sees only their own ideas and their statuses;
            # admins read the whole box, authors included.
            if not d['mine']:
                continue
            d.pop('author_email', None)
        out.append(d)
    out.sort(key=lambda x: x.get('created_at', ''), reverse=True)
    if editor:
        # D79-46 (TS-B2): the automatic archive for the ideas that never got
        # a discussion thread, on the office's own read of the box: a done or
        # declined idea quiet for 30 days grows its empty shell thread and
        # archives itself (ideas with a thread are judged by the chats read).
        if desk_mod.auto_archive_suggestions(out):
            live_mod.mark('desk', 'chats_all')
    return jsonify({'success': True, 'suggestions': out, 'topics': list(SUGGESTION_TOPICS),
                    'is_editor': editor})


SUGGESTION_STATUSES = ('new', 'noted', 'in_progress', 'done', 'declined')


@app.route('/api/suggestions/<sid>/status', methods=['POST'])
def set_suggestion_status(sid):
    """Editor: move an idea along (new / noted / in progress / done /
    declined). Authors see the status on their own entries."""
    if not is_editor(get_current_user()):
        return jsonify({'success': False, 'error': 'Only editors can do this.'}), 403
    if not firestore_client:
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    status = clean_str(json_body().get('status'), 40)   # D78-1868: a list here used to answer a 500
    if status not in SUGGESTION_STATUSES:
        return jsonify({'success': False, 'error': 'That status does not exist.'}), 400   # D78-1874
    ref = firestore_client.collection(SUGGESTIONS_COLLECTION).document(sid)
    snap = ref.get()
    if not snap.exists:
        return jsonify({'success': False, 'error': 'That suggestion no longer exists.'}), 404   # D78-1874
    d = snap.to_dict() or {}
    _hist = [h for h in (d.get('history') or []) if isinstance(h, dict)][-29:]
    _hist.append({'status': status, 'by': _current_email(),
                  'by_name': (get_current_user() or {}).get('name') or _current_email(),
                  'at': _now_iso()})
    # D79-43 / D79-46 (TS-B2): Done and Not this time DECIDE the idea's
    # ticket: closed_at is stamped on the idea (the metrics' time to close)
    # and, with who held it ("Last handled by"), on its thread when one
    # exists; moving the idea back to work clears the last handler and
    # brings an archived ticket back to the inbox first (new activity).
    _decided = status in ('done', 'declined')
    _spatch = {'status': status, 'status_updated_at': _now_iso(),
               'status_by': _current_email(),
               'status_by_name': (get_current_user() or {}).get('name') or _current_email(),
               'history': _hist}
    if _decided:
        _spatch['closed_at'] = _now_iso()
    ref.set(_spatch, merge=True)
    try:
        _tid_s = d.get('thread')
        _tref_s = firestore_client.collection('chats').document(_tid_s) if _tid_s else None
        _tsnap_s = _tref_s.get() if _tref_s is not None else None
        if _tsnap_s is not None and _tsnap_s.exists:
            _tdoc_s = _tsnap_s.to_dict() or {}
            if _decided:
                _tref_s.set({'closed_at': _spatch['closed_at'],
                             'last_handler': (_tdoc_s.get('handler') or '').lower(),
                             'last_handler_name': _tdoc_s.get('handler_name') or ''}, merge=True)
            else:
                desk_mod.unarchive(_tid_s, _tdoc_s)
                _tref_s.set({'last_handler': '', 'last_handler_name': ''}, merge=True)
        desk_mod.touch()
    except Exception as exc:
        safe_print(f"[SUGGEST] status desk stamps failed: {exc}")
    try:
        if d.get('author_email'):
            label = {'noted': 'was noted by the team', 'in_progress': 'is being worked on',
                     'done': 'is done', 'declined': 'will not move forward this time'}.get(status)
            if label:
                feed_notify(d['author_email'], 'suggestion', 'Your suggestion "' + quote_snip(d.get('body'), 60) + '" ' + label + '.')
    except Exception as exc:
        safe_print(f"[SUGGEST] status notify failed: {exc}")
    # D35-05 (required): when the idea has a discussion thread, the status change
    # is an ACTION ROW inside it - the record rides the conversation.
    try:
        tid = d.get('thread')
        if tid:
            tref = firestore_client.collection('chats').document(tid)
            if tref.get().exists:
                actor = (get_current_user() or {}).get('name') or _current_email()
                slabel = {'new': 'New', 'noted': 'Noted', 'in_progress': 'In progress',
                          'done': 'Done', 'declined': 'Not this time'}.get(status, status)
                # D78-2146: the row goes through the feed's one action-row
                # engine, so the ticket's last-action stamps (its note and
                # row id, D79-43) name this row and never an earlier one.
                _feed_mod.ticket_action(tid, _current_email(), actor, 'set the status to ' + slabel)
    except Exception as exc:
        safe_print(f"[SUGGEST] status action row failed: {exc}")
    return jsonify({'success': True, 'status': status})


@app.route('/api/suggestions/<sid>/thread', methods=['POST'])
def open_suggestion_thread(sid):
    """Editor: open a discussion thread on a suggestion with chosen people
    (D10-16). The thread is a normal group conversation (so members can be
    added later through the chat's own member list); the opening message
    quotes the idea without naming its author."""
    user = get_current_user()
    email = _current_email()
    if not is_editor(user):
        return jsonify({'success': False, 'error': 'Only editors can do this.'}), 403
    if not firestore_client:
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
    snap = firestore_client.collection(SUGGESTIONS_COLLECTION).document(sid).get()
    if not snap.exists:
        return jsonify({'success': False, 'error': 'That suggestion no longer exists.'}), 404
    sug = snap.to_dict() or {}
    data = json_body()
    members = data.get('members') if isinstance(data.get('members'), list) else []
    members = sorted({str(m).strip().lower() for m in members if str(m).strip()} | {email})
    roster = {(e.get('email') or '').lower() for e in list_employees()}
    bad = [m for m in members if m not in roster]
    if bad:
        return jsonify({'success': False, 'error': bad[0] + ' is not on the directory.'}), 400   # D78-2094
    if len(members) < 2:
        return jsonify({'success': False, 'error': 'Pick at least one person to discuss with.'}), 400
    tid = 'sugg__' + sid
    ref = firestore_client.collection('chats').document(tid)
    created = not ref.get().exists
    if created:
        opener = ('The suggestion box brought in this idea (' + (sug.get('topic') or 'Something else')
                  + '): "' + (sug.get('body') or '') + '". What should we do with it?')
        ref.set({'kind': 'group', 'name': suggestion_title(sug.get('topic')),   # D78-1512
                 'participants': members, 'topics': ['General'],
                 'created_by': email, 'owner': email, 'created_at': _now_iso(),
                 'updated_at': _now_iso(), 'last_body': plain_preview(opener)[:80], 'last_from': email})
        # D37 (required): opening the discussion is an ACTION, on the record.
        firestore_client.collection('chats/' + tid + '/messages').add({
            'action': True, 'from': email,
            'from_name': (user or {}).get('name') or email,
            'body': 'opened a discussion on the idea', 'created_at': _now_iso(),
        })
        firestore_client.collection('chats/' + tid + '/messages').add({
            'from': email,
            'from_name': (user or {}).get('name') or email,
            'body': opener,
            'topic': '',
            'created_at': _now_iso(),
        })
        firestore_client.collection(SUGGESTIONS_COLLECTION).document(sid).set({'thread': tid}, merge=True)
        for m in members:
            if m != email:
                desk_mod.desk_note(m, 'desk', _suggestion_discussion_note((user or {}).get('name') or email, sug, m), tid)
        _feed_mod._live_thread(tid)   # TS-MYREQ: the desks it lives on follow at once (the idea's author's My requests too)
    else:
        # Reopening: fold any newly picked people into the conversation.
        t = ref.get().to_dict() or {}
        current = [x for x in (t.get('participants') or []) if isinstance(x, str)]
        added = [m for m in members if m not in current and m != email]
        parts = sorted(set(current + members))
        ref.set({'participants': parts}, merge=True)
        # D78-953: a person added on a later pass is told exactly like one
        # added on the first: an "added <names>" action row in the
        # conversation (the chat's own membership grammar, D78-131) and a
        # desk note (TS-MYREQ). A reopen that adds nobody stays silent.
        if added:
            actor = (user or {}).get('name') or email
            # _member_row also bumps the thread's updated_at, so it rises in
            # the Messages list the way the chat's own member change does.
            _feed_mod._member_row(tid, email, actor, 'added ' + _feed_mod._names_list(added))
            for m in added:
                desk_mod.desk_note(m, 'desk', _suggestion_discussion_note(actor, sug, m, added=True), tid)
            _feed_mod._live_thread(tid)
    return jsonify({'success': True, 'thread': tid, 'created': created})


def _suggestion_discussion_note(actor, sug, recipient, added=False):
    """TS-MYREQ (D78-3047): what a person brought into an idea's discussion
    is told. It is a desk note (the bell, opening the ticket on their side of
    the desk), because a ticket's conversation never lives in Messages
    (TS-ADM) and the bell never shows a Messages note (D6-22). The idea's
    author hears that it is their idea and where the discussion lives, their
    My requests; anyone else reads the idea as nobody's, since the box is
    anonymous to teammates (D29-08)."""
    if recipient == (sug.get('author_email') or '').strip().lower():
        return (actor + (' added you to the discussion on your suggestion "' if added
                         else ' opened a discussion with you on your suggestion "')
                + quote_snip(sug.get('body'), 60) + '". Follow it in My requests.')
    return actor + (' added you to a discussion on a suggestion.' if added
                    else ' opened a discussion on a suggestion with you.')


# ============================================================================
# DRAFT SAVE / LOAD ROUTES
# ============================================================================

# NL-ACCOUNTS (Required 2026-11-15: BriteSide never opens, stores or links to brite.co or BriteCo's own social media
# accounts): the address fields of a newsletter draft and of the payload a send keeps, by their names (the media
# add-on's link, its post's address and its pictures, a special section's picture and the rest). An address there
# that opens brite.co or one of BriteCo's own accounts is never stored; the words are never touched.
_NEWSLETTER_ADDRESS_KEYS = frozenset(('url', 'link_url', 'source_url', 'image', 'image_url', 'imageUrl', 'video_url',
                                      'photo_url', 'thumbnail'))


def _newsletter_drop_own(obj, home, depth=0):
    """Blank, in place, every address field (_NEWSLETTER_ADDRESS_KEYS) of a draft or a payload that own_link_refusal
    refuses; the number blanked. The builder refuses these where they are typed (GET /api/media/link-check), so this
    holds what reached a save before its judgment came back, and what an older page still holds."""
    n = 0
    if depth > 12:
        return n
    if isinstance(obj, dict):
        for k in list(obj.keys()):
            v = obj[k]
            if isinstance(v, str):
                if k in _NEWSLETTER_ADDRESS_KEYS and own_link_refusal(v, home):
                    obj[k] = ''
                    n += 1
            elif isinstance(v, (dict, list)):
                n += _newsletter_drop_own(v, home, depth + 1)
    elif isinstance(obj, list):
        for x in obj:
            n += _newsletter_drop_own(x, home, depth + 1)
    return n


@app.route('/api/save-draft', methods=['POST'])
def save_draft():
    """Save newsletter draft to GCS"""
    try:
        data = json_body()
        # The write side obeys the same key rules the read side enforces
        # (D30-R2): only [a-z0-9-] segments ever reach the object key, so a
        # saved draft can always be loaded, published, and deleted again.
        _keysafe = lambda v: re.sub(r'[^a-z0-9-]', '', str(v).lower())[:40] or 'unknown'
        # D78-1876: the key is composed only from a real month and a real
        # issue year, judged the way Build it for me judges them (D78-943).
        # A junk month or a null year used to name objects such as
        # 'drafts/-99999--99999-dove.json' and 'drafts/october-none-dove.json',
        # which then sat on the builder's Resume list.
        raw_month = clean_str(data.get('month'), 40).lower()
        if raw_month not in {m.lower() for m in MONTH_NAMES.values()}:
            return jsonify({'success': False, 'error': 'Pick a month.'}), 400
        month = raw_month
        raw_year = data.get('year')
        if raw_year is None or raw_year == '':
            year_num = datetime.now(CHICAGO_TZ).year
        else:
            year_num = -1 if isinstance(raw_year, bool) else as_int(raw_year, lo=2000, hi=2100, default=-1)
            if year_num < 0:
                return jsonify({'success': False, 'error': 'Pick an issue year from 2000 to 2100.'}), 400
        year = str(year_num)
        # D78-2077: the month and year are judged before the storage check,
        # so a bad request is a 400 on every server.
        if not gcs_client:
            return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
        # D78-1870: the slot and the last-editor stamp name the SIGNED-IN
        # editor, as publish (D78-111) and Build it for me already do. The
        # browser's savedBy used to pick both, so a save could land in a
        # teammate's slot under their name. Any savedBy in the body is dropped.
        editor_email = _current_email() or 'unknown'
        data.pop('savedBy', None)
        saved_by = _keysafe(editor_email.split('@')[0].replace('.', '-'))
        blob_name = f"drafts/{month}-{year}-{saved_by}.json"
        # D78-056: editing a teammate's issue continues in THAT file. The
        # client sends the filename it currently has open; a key that
        # validates AND names an existing draft is written in place (the
        # lastSavedBy stamp below still names the real editor), so opening
        # someone else's draft never forks a second object nor overwrites
        # the editor's own issue for that month. A key that fails validation
        # or names no existing blob falls back to the derived name, so a
        # forged key can never create an arbitrary object.
        requested_file = _validate_gcs_key(data.get('file'), ('drafts/',))
        data.pop('file', None)

        # Persist the FULL editor state rather than a hand-maintained whitelist,
        # so every field (extra birthday months, custom headings, additional
        # special sections, ...) round-trips on resume instead of being silently
        # dropped. Media is stored as GCS URLs, so payloads stay small.
        draft = dict(data)
        draft['month'] = month
        draft['year'] = year
        draft['savedBy'] = editor_email   # D78-1870
        draft['lastSavedBy'] = editor_email   # D78-1870: always the real editor
        draft['lastSavedAt'] = datetime.now(CHICAGO_TZ).isoformat()
        dropped = _newsletter_drop_own(draft, _own_home())   # NL-ACCOUNTS: never stored
        if dropped:
            safe_print(f"[DRAFT] {dropped} address(es) on brite.co or one of BriteCo's own accounts left out of the draft")

        bucket = gcs_client.bucket(GCS_DRAFTS_BUCKET)
        if requested_file and requested_file != blob_name and bucket.blob(requested_file).exists():
            blob_name = requested_file   # D78-056: keep writing the draft that is open
        blob = bucket.blob(blob_name)
        blob.upload_from_string(json.dumps(draft), content_type='application/json')
        safe_print(f"[DRAFT] Saved {blob_name}")
        return jsonify({'success': True, 'file': blob_name})

    except Exception as e:
        safe_print(f"[DRAFT SAVE ERROR] {str(e)}")
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@app.route('/api/list-drafts', methods=['GET'])
def list_drafts():
    """List all saved drafts from GCS"""
    if not gcs_client:
        return jsonify({'success': True, 'drafts': []})
    try:
        bucket = gcs_client.bucket(GCS_DRAFTS_BUCKET)
        blobs = bucket.list_blobs(prefix='drafts/')
        drafts = []
        for blob in blobs:
            if not blob.name.endswith('.json'):
                continue
            try:
                data = json.loads(blob.download_as_text())
            except Exception as blob_err:
                # One corrupt/partial object must not blank the whole list.
                safe_print(f"[DRAFT LIST] Skipping unreadable {blob.name}: {blob_err}")
                continue
            drafts.append({
                'month': data.get('month'),
                'year': data.get('year'),
                'currentStep': data.get('currentStep'),
                'lastSavedBy': data.get('lastSavedBy'),
                'lastSavedAt': data.get('lastSavedAt'),
                'filename': blob.name,
            })
        drafts.sort(key=lambda d: d.get('lastSavedAt', ''), reverse=True)
        return jsonify({'success': True, 'drafts': drafts})
    except Exception as e:
        safe_print(f"[DRAFT LIST ERROR] {str(e)}")
        return jsonify({'success': True, 'drafts': []})


@app.route('/api/load-draft', methods=['GET'])
def load_draft():
    """Load a specific draft from GCS"""
    try:
        filename = _validate_gcs_key(request.args.get('file'), ('drafts/',))
        if not filename:
            return jsonify({'success': False, 'error': BAD_ID}), 400
        # D78-2077: the key is judged before the storage check (a 400 on every server).
        if not gcs_client:
            return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
        bucket = gcs_client.bucket(GCS_DRAFTS_BUCKET)
        blob = bucket.blob(filename)
        if not blob.exists():
            return jsonify({'success': False, 'error': 'That draft no longer exists.'}), 404   # D78-1874
        data = json.loads(blob.download_as_text())
        return jsonify({'success': True, 'draft': data})
    except Exception as e:
        safe_print(f"[DRAFT LOAD ERROR] {str(e)}")
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@app.route('/api/delete-draft', methods=['DELETE'])
def delete_draft():
    """Delete a draft from GCS"""
    try:
        filename = _validate_gcs_key(json_body().get('file'), ('drafts/',))
        if not filename:
            return jsonify({'success': False, 'error': BAD_ID}), 400
        # D78-2077: the key is judged before the storage check (a 400 on every server).
        if not gcs_client:
            return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
        bucket = gcs_client.bucket(GCS_DRAFTS_BUCKET)
        blob = bucket.blob(filename)
        # D78-1875: a draft that is not there is a 404, never a success, and
        # the log only records a delete that happened.
        if not blob.exists():
            return jsonify({'success': False, 'error': 'That draft no longer exists.'}), 404
        blob.delete()
        safe_print(f"[DRAFT] Deleted {filename}")
        return jsonify({'success': True})
    except Exception as e:
        safe_print(f"[DRAFT DELETE ERROR] {str(e)}")
        return jsonify({'success': False, 'error': 'The delete did not go through. Try again in a moment.'}), 500   # D78-1874


@app.route('/api/publish-draft', methods=['POST'])
def publish_draft():
    """Store the SENT issue in published/ and retire its draft.

    D78-094 / D78-099: publishing keeps the issue as it went out - the exact
    rendered HTML that reached the mailboxes, the content payload behind it,
    and the section arrangement it shipped with - beside the draft's own
    fields. The archive reads that back, so it can never show a differently
    shaped or differently ordered issue from the one people received.
    NL-SENDPASS: that HTML is the one send-newsletter sent, the held HTML
    read through the send's own pass (_issue_pass), its photos at the stored
    addresses the send signs for the mail (MEDIA-WALL).
    """
    try:
        body = json_body()
        filename = _validate_gcs_key(body.get('file'), ('drafts/',))
        if not filename:
            return jsonify({'success': False, 'error': BAD_ID}), 400
        # D78-2077: the key is judged before the storage check (a 400 on every server).
        if not gcs_client:
            return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
        bucket = gcs_client.bucket(GCS_DRAFTS_BUCKET)
        source_blob = bucket.blob(filename)
        if not source_blob.exists():
            return jsonify({'success': False, 'error': 'That draft no longer exists.'}), 404   # D78-1874
        # filename is guaranteed to start with 'drafts/' here, so the published
        # object is always a different key - no risk of writing an object over
        # itself and then deleting it (which previously destroyed non-drafts
        # files).
        # D78-112: the draft key stays one slot per month, year and editor
        # (autosave depends on overwriting it), but the ARCHIVE is append-only:
        # a send stamp goes on the published name, so a correction or a second
        # edition of the same month never writes over the issue that already
        # went out.
        # D78-111: the moment of the send is stamped on the object itself, so
        # the archive prints when the issue was SENT instead of the last
        # autosave, and names who sent it.
        sent_at = datetime.now(CHICAGO_TZ)
        stem = filename[len('drafts/'):]
        if stem.endswith('.json'):
            stem = stem[:-len('.json')]
        published_name = f"published/{stem}-{sent_at.strftime('%Y%m%d%H%M%S')}.json"
        try:
            issue = json.loads(source_blob.download_as_text())
        except Exception as read_err:
            safe_print(f"[DRAFT PUBLISH] Unreadable draft {filename}: {read_err}")
            return jsonify({'success': False, 'error': 'That draft could not be read.'}), 400   # D78-1874
        if not isinstance(issue, dict):
            return jsonify({'success': False, 'error': 'That draft could not be read.'}), 400   # D78-1874
        # D78-094 / D78-099: the issue keeps what it was SENT as, beside the
        # draft fields that built it.
        rendered_html = body.get('rendered_html')
        if isinstance(rendered_html, str) and rendered_html.strip():
            issue['rendered_html'] = rendered_html
        payload = body.get('payload')
        if isinstance(payload, dict):
            issue['payload'] = payload
            if payload.get('template'):
                issue['template'] = payload.get('template')
            if isinstance(payload.get('template_colors'), dict):
                issue['template_colors'] = payload.get('template_colors')
        section_order = body.get('section_order')
        if isinstance(section_order, list):
            issue['section_order'] = [s for s in section_order if isinstance(s, str)]
        home = _own_home()
        dropped = _newsletter_drop_own(issue, home)   # NL-ACCOUNTS: the draft's fields and the payload alike
        if dropped:
            safe_print(f"[DRAFT PUBLISH] {dropped} address(es) on brite.co or one of BriteCo's own accounts left out")
        # NL-SENDPASS: the archive keeps the issue as it went out, so its HTML is the held HTML after the send's own pass
        # (_issue_pass), never a link to brite.co or one of BriteCo's own accounts the send left out; an issue rendered
        # today is stored byte for byte as it came (its photos at their stored addresses, never the mail's signed ones).
        if isinstance(issue.get('rendered_html'), str):
            issue['rendered_html'], kept_out = _issue_pass(issue['rendered_html'], home)
            if kept_out:
                safe_print(f"[DRAFT PUBLISH] {kept_out} link(s) or picture(s) on brite.co or one of BriteCo's own "
                           f"accounts left out of the stored issue, as its send left them out")
        issue['publishedAt'] = sent_at.isoformat()
        issue['publishedBy'] = (get_current_user() or {}).get('email') or issue.get('lastSavedBy') or 'unknown'
        # D79-10 (the newsletter spec 4.9): what the issue held, said once at
        # the send ("Three birthdays, ... and a brain teaser."), counted from
        # the payload it went out with; the archive's cover reads it.
        try:
            issue['inside'] = _newsletter.archive_inside(issue)
        except Exception as inside_err:
            safe_print(f"[DRAFT PUBLISH] {published_name}: the cover sentence could not be counted: {inside_err!r}")
        bucket.blob(published_name).upload_from_string(json.dumps(issue), content_type='application/json')
        source_blob.delete()
        safe_print(f"[DRAFT] Published {filename} -> {published_name}")
        # D78-1859: nothing in the product ever wrote the game answer, so the
        # next issue's "Previous month's answer" was always retyped by hand.
        # The sent issue's answer is kept now, for next month's lookup. The
        # issue is already published, so a failed game write is reported
        # beside the success rather than undoing it.
        game_saved = None
        found = _issue_game_answer(issue, payload)
        if found:
            try:
                _store_game_answer(*found)
                game_saved = True
            except Exception as game_err:
                safe_print(f"[GAME SAVE ERROR] after publish: {game_err}")
                game_saved = False
        return jsonify({'success': True, 'file': published_name, 'game_saved': game_saved})
    except Exception as e:
        safe_print(f"[DRAFT PUBLISH ERROR] {str(e)}")
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@app.route('/api/list-published', methods=['GET'])
def list_published():
    """List all published newsletters from GCS"""
    if not gcs_client:
        return jsonify({'success': True, 'newsletters': []})
    try:
        bucket = gcs_client.bucket(GCS_DRAFTS_BUCKET)
        blobs = list(bucket.list_blobs(prefix='published/'))
        newsletters = []
        for blob in blobs:
            if not blob.name.endswith('.json'):
                continue
            try:
                data = json.loads(blob.download_as_text())
            except Exception as blob_err:
                safe_print(f"[PUBLISHED LIST] Skipping unreadable {blob.name}: {blob_err}")
                continue
            if not isinstance(data, dict):
                continue
            entry = {
                'filename': blob.name,
                'month': data.get('month'),
                'year': data.get('year'),
                'lastSavedBy': data.get('lastSavedBy'),
                'lastSavedAt': data.get('lastSavedAt'),
                # D78-111: when the issue went out and who sent it. Issues
                # archived before the stamp existed fall back to their last
                # save, which is exactly what they have always shown.
                'publishedAt': data.get('publishedAt') or data.get('lastSavedAt'),
                'publishedBy': data.get('publishedBy') or data.get('lastSavedBy'),
            }
            # D79-10 (the newsletter spec 4.9): the cover. template is the
            # picker's stored value and look the look it names; header is the
            # band the issue went out with (an editor's Header, guarded as the
            # issue guarded it), band_ink, side and subtitle the colours that read
            # on it; art the house for that band (an address on this
            # host, D78-2832); inside what the issue held, stored at the send or,
            # for an older issue, counted from what it keeps. A stored issue
            # whose cover cannot be read keeps its row and the plain cover.
            try:
                entry.update(_newsletter.archive_cover(data))
            except Exception as cover_err:
                safe_print(f"[PUBLISHED LIST] {blob.name}: no cover: {cover_err!r}")
            newsletters.append(entry)
        newsletters.sort(key=lambda d: d.get('publishedAt') or '', reverse=True)
        return jsonify({'success': True, 'newsletters': newsletters})
    except Exception as e:
        safe_print(f"[PUBLISHED LIST ERROR] {str(e)}")
        return jsonify({'success': True, 'newsletters': []})


@app.route('/api/load-published', methods=['GET'])
def load_published():
    """Load a specific published newsletter from GCS, as BriteSide shows it (READROOM): the reading room's viewer and
    the builder's look at a sent issue read it here, so an issue sent before nlaccounts1 neither links to nor loads an
    address on brite.co or one of BriteCo's own social media accounts, while the stored file stays exactly as sent.
    Answers {success, draft, left_out}: left_out counts what is not shown as stored (0 for an issue sent today)."""
    try:
        filename = _validate_gcs_key(request.args.get('file'), ('published/',))
        if not filename:
            return jsonify({'success': False, 'error': BAD_ID}), 400
        # D78-2077: the key is judged before the storage check (a 400 on every server).
        if not gcs_client:
            return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
        bucket = gcs_client.bucket(GCS_DRAFTS_BUCKET)
        blob = bucket.blob(filename)
        if not blob.exists():
            return jsonify({'success': False, 'error': 'That issue is no longer in the archive.'}), 404   # D78-1874
        data = json.loads(blob.download_as_text())
        left_out = 0
        if isinstance(data, dict):
            # READROOM (Required 2026-11-15: BriteSide never opens, stores or links to
            # brite.co or BriteCo's own social media accounts): an issue sent before nlaccounts1 is shown with no link
            # to such an address and no picture from one, judged by own_link_refusal (backend/featured_sync.py's one
            # list; BriteSide's own host and whatever the list lets BriteSide link, BriteCo's own tools, stay). No
            # field of it hands such an address to the page (_newsletter_drop_own, the very pass publish-draft runs
            # before it stores an issue), and its HTML shows none (newsletter.shown_issue: such a link's words stay as
            # plain words and the masthead's BriteCo mark a picture, while a button or an arrowed line that only led
            # there goes). The stored file is never rewritten.
            home = _own_home()
            dropped = _newsletter_drop_own(data, home)
            shown = 0
            if isinstance(data.get('rendered_html'), str):
                # EMAIL-LOWER2: the reading room and the builder's look at a sent issue show its HTML with every
                # address in small letters, an issue sent before the rule included. NL-SENDPASS: the very pass a send
                # and the archive's copy take (_issue_pass), so an issue sent since reads with nothing left out.
                data['rendered_html'], shown = _issue_pass(data['rendered_html'], home)
            if dropped or shown:
                safe_print(f"[PUBLISHED LOAD] {filename}: {shown} link(s) or picture(s) and {dropped} address(es) on "
                           f"brite.co or one of BriteCo's own accounts left out of what is shown")
            left_out = shown + dropped
        # left_out: how much of the issue as stored is not shown (the builder's read-only band says so, never
        # "exactly as it was sent", when it is not 0)
        return jsonify({'success': True, 'draft': data, 'left_out': left_out})
    except Exception as e:
        safe_print(f"[PUBLISHED LOAD ERROR] {str(e)}")
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@app.route('/api/delete-published', methods=['DELETE'])
def delete_published():
    """Delete a published newsletter from GCS"""
    try:
        filename = _validate_gcs_key(json_body().get('file'), ('published/',))
        if not filename:
            return jsonify({'success': False, 'error': BAD_ID}), 400
        # D78-2077: the key is judged before the storage check (a 400 on every server).
        if not gcs_client:
            return jsonify({'success': False, 'error': STORAGE_DOWN}), 503
        bucket = gcs_client.bucket(GCS_DRAFTS_BUCKET)
        blob = bucket.blob(filename)
        # D78-1875: the archive's sibling of the draft rule above.
        if not blob.exists():
            return jsonify({'success': False, 'error': 'That issue is no longer in the archive.'}), 404
        blob.delete()
        safe_print(f"[PUBLISHED] Deleted {filename}")
        return jsonify({'success': True})
    except Exception as e:
        safe_print(f"[PUBLISHED DELETE ERROR] {str(e)}")
        return jsonify({'success': False, 'error': 'The delete did not go through. Try again in a moment.'}), 500   # D78-1874



# ---------------------------------------------------------------------------
# One-shot AI newsletter build
# ---------------------------------------------------------------------------

_AUTO_IMG_RE = re.compile(r'\.(jpe?g|png|gif|webp)(\?|$)', re.IGNORECASE)

_AUTO_FALLBACK_JOKES = [
    "Why did the diamond go to school?|To get a little more brilliant.",
    "What did the ring say to the finger?|I've got you covered.",
    "Why don't gems ever get lost?|They always know their setting.",
]


def _auto_split_update(summary):
    """Turn a queue summary into (title, body). Feed twins arrive as
    'title\\n\\nbody'; plain entries become body under a generic title.

    D78-1864: a summary stored before the queue checked shapes may be a
    list or a number; it reads as no summary (the entry is skipped), so one
    old row can never take Build it for me down for every editor."""
    text = summary.strip() if isinstance(summary, str) else ''
    if not text:
        return '', ''   # D78-1864: nothing to say is no card, never an empty "Company Update"
    if '\n\n' in text:
        first, rest = text.split('\n\n', 1)
        first = first.strip()
        if first and len(first) <= 120 and '\n' not in first:
            return first, rest.strip()
    return 'Company Update', text


@app.route('/api/auto-build', methods=['POST'])
def auto_build_newsletter():
    """Compose a complete draft for a month in one shot: birthdays and
    anniversaries from the roster, up to 5 company updates pulled from the
    submission queue (feed posts included, photos carried over), the latest
    spotlight profile, and a Claude-written joke. The result is saved as the
    caller's draft for that month (same file the builder auto-saves to) and
    returned so the frontend can resume it straight into the preview step.
    Queue statuses are NOT touched - nothing is marked used until the editor
    actually keeps it."""
    data = json_body()
    month_name = clean_str(data.get('month'), 40)   # D78-152
    month_num = as_int(data.get('month_num'), lo=1, hi=12, default=0)
    # D78-943: the draft's storage key is composed from the month and year,
    # so both are judged BEFORE any key exists. The month word must be one
    # of the twelve names and agree with the month number, and a year that
    # was sent must be a real issue year; a missing year is this year.
    # 'drafts/august--99999-dove.json' used to be written from raw text.
    if not month_name or not (1 <= month_num <= 12) or month_name.lower() != MONTH_NAMES[month_num].lower():
        return jsonify({'success': False, 'error': 'Pick a month.'}), 400
    month_name = MONTH_NAMES[month_num]
    raw_year = data.get('year')
    if raw_year is None or raw_year == '':
        year = datetime.now(CHICAGO_TZ).year
    else:
        year = -1 if isinstance(raw_year, bool) else as_int(raw_year, lo=2000, hi=2100, default=-1)
        if year < 0:
            return jsonify({'success': False, 'error': 'Pick an issue year from 2000 to 2100.'}), 400
    # D78-2077: the request is judged BEFORE the storage check, so a bad
    # month or year is a 400 on every server; only a valid build that needs
    # storage meets the 503.
    if not gcs_client:
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 503

    try:
        # D78-371: the same clamped issue year the anniversaries endpoint
        # uses, so the builder's two paths can never disagree about a
        # milestone (and a junk year is a default, not a 500).
        current_year = as_int(year, lo=1900, hi=2100, default=datetime.now(CHICAGO_TZ).year)
        employees = list_employees()

        # Birthdays / anniversaries - same shapes the step-3 endpoints return.
        birthdays = sorted([
            {
                'name': emp.get('name', ''),
                'email': emp.get('email', ''),
                'department': emp.get('department', ''),
                'title': emp.get('title', ''),
                'birthday_day': _as_bday_int(emp.get('birthday_day')),
                'birthday_month': _as_bday_int(emp.get('birthday_month')),
                'image_url': emp.get('photo_url', ''),
            }
            for emp in employees
            if _as_bday_int(emp.get('birthday_month')) == month_num and emp.get('active', True)
            and not emp.get('hide_birthday')
        ], key=lambda x: x['birthday_day'])

        anniversaries = []
        for emp in employees:
            if _as_bday_int(emp.get('anniversary_month')) != month_num or not emp.get('active', True):
                continue
            yr = as_int(emp.get('anniversary_year'), lo=1900, hi=2100)
            anniversaries.append({
                'name': emp.get('name', ''),
                'email': emp.get('email', ''),
                'department': emp.get('department', ''),
                'title': emp.get('title', ''),
                'anniversary_day': _as_bday_int(emp.get('anniversary_day')),
                'anniversary_month': _as_bday_int(emp.get('anniversary_month')),
                'anniversary_year': yr,
                'years': (current_year - yr) if yr else 0,
                'image_url': emp.get('photo_url', ''),
            })
        anniversaries.sort(key=lambda x: x['anniversary_day'])

        # Company updates: newest unused queue entries (feed twins included),
        # up to the 5 slots the builder now has. Photos carry over (images only).
        updates = []
        for sub in _list_collection(UPDATE_SUBMISSIONS):
            if (sub.get('status') or 'new') != 'new':
                continue
            title, body = _auto_split_update(sub.get('summary'))
            if not body and not title:
                continue
            photos = [f for f in (sub.get('files') or [])
                      if isinstance(f, str) and _AUTO_IMG_RE.search(f)][:3]
            updates.append({
                'title': title,
                'body': body,
                'photos': photos,
                'photo_positions': [50] * len(photos),
                'from': sub.get('submitter_name') or sub.get('submitted_by') or '',
                # D79-10: an update that came from a feed post keeps the post,
                # so the issue can link back to it.
                'post_id': sub.get('post_id') if isinstance(sub.get('post_id'), str) else '',
            })
            if len(updates) >= 5:
                break

        # Shout-outs: unused culture-queue entries tagged Shout-out (feed posts
        # made with the Shout-out chip land here via dual-write).
        shoutouts = []
        for sub in _list_collection(CULTURE_SUBMISSIONS):
            if (sub.get('status') or 'new') != 'new':
                continue
            types = sub.get('content_types')
            if not isinstance(types, list) or 'Shout-out' not in types:
                continue   # D78-1864: a stored text or number is no tag list
            text = sub.get('content')
            text = text.strip() if isinstance(text, str) else ''   # D78-1864: an old list-typed row is skipped, never a 500
            if text:
                shoutouts.append({'text': text, 'from': sub.get('submitter_name') or sub.get('submitted_by') or '',
                                  'post_id': sub.get('post_id') if isinstance(sub.get('post_id'), str) else ''})   # D79-10
            if len(shoutouts) >= 8:
                break

        # Spotlight: the most recently updated submitted profile, if any.
        spotlights = []
        try:
            if firestore_client:
                subs = []
                for d in firestore_client.collection(SPOTLIGHT_COLLECTION).stream():
                    s = d.to_dict() or {}
                    if s.get('status') in ('submitted', None, ''):
                        subs.append(s)
                subs.sort(key=lambda s: s.get('updated_at', ''), reverse=True)
                if subs:
                    s = subs[0]
                    qa = [q for q in (s.get('qa') or []) if isinstance(q, dict)][:3]
                    while len(qa) < 3:
                        qa.append({'q': '', 'a': ''})
                    emp_match = get_employee((s.get('email') or '').strip().lower()) or {}
                    spotlights = [{
                        'employee': {
                            'name': s.get('name') or emp_match.get('name', ''),
                            'title': s.get('job_title') or emp_match.get('title', ''),
                            'department': emp_match.get('department', ''),
                            'email': s.get('email', ''),
                        },
                        'display_title': s.get('job_title') or emp_match.get('title', ''),
                        'blurb': clean_str(s.get('describe_work'), 5000),   # D78-1864: text or nothing
                        # D78-1865: the form's own fun fact first; the old key
                        # for profiles saved before it was kept.
                        'fun_facts': clean_str(s.get('fun_fact'), 2000) or clean_str(s.get('work_with_others'), 2000),
                        'image_url': s.get('photo_url') or emp_match.get('photo_url', ''),
                        'video_url': '',
                        'qa': qa,
                    }]
        except Exception as spot_err:
            safe_print(f"[AUTO-BUILD] Spotlight pick failed (continuing without): {spot_err}")
        if not spotlights:
            spotlights = [{'employee': None, 'fun_facts': '', 'blurb': '', 'image_url': '',
                           'video_url': '', 'display_title': '',
                           'qa': [{'q': '', 'a': ''}, {'q': '', 'a': ''}, {'q': '', 'a': ''}]}]

        # Joke: one Claude pun in setup|punchline form, canned fallback offline.
        joke = _AUTO_FALLBACK_JOKES[month_num % len(_AUTO_FALLBACK_JOKES)]
        joke_is_ai = False
        if claude_client:
            try:
                resp = claude_client.generate_content(
                    prompt=(f"Write one short, wholesome, workplace-safe pun for a company "
                            f"newsletter opener for the month of {month_name}. Theme: jewelry "
                            f"and insurance. Return EXACTLY this format with no other text: "
                            f"setup|punchline"),
                    system_prompt=BRITESIDE_SYSTEM_PROMPT,
                    max_tokens=120,
                    temperature=0.9,
                )
                text = (resp.get('content') or '').strip().strip('"')
                if '|' in text and 10 < len(text) < 300 and '\n' not in text:
                    joke = text
                    joke_is_ai = True
            except Exception as joke_err:
                safe_print(f"[AUTO-BUILD] Joke generation failed (using fallback): {joke_err}")

        user = get_current_user() or {}
        saved_by = user.get('email', 'unknown')
        prefix = saved_by.split('@')[0].replace('.', '-')
        blob_name = f"drafts/{month_name.lower()}-{current_year}-{prefix}.json"

        draft = {
            'month': month_name.lower(),
            'year': current_year,
            'currentStep': 9,  # land on the preview
            'joke': joke,
            'jokeOptions': [joke],
            'selectedJokeIndex': 0,
            'birthdays': birthdays,
            'secondary_month_num': 0,
            'extra_month_nums': [],
            'birthday_primary_heading': '',
            'birthday_secondary_heading': '',
            'spotlight': spotlights[0],
            'spotlights': spotlights,
            'updates': updates,
            'updatesEnabled': bool(updates),
            'shoutouts': shoutouts,
            'shoutoutsEnabled': True,
            'welcomeHires': [],
            'welcomeEnabled': False,
            'anniversaries': anniversaries,
            'anniversariesEnabled': bool(anniversaries),
            'game': {'enabled': False, 'type': '', 'data': None,
                     'imageUrl': '', 'answer': '', 'previousAnswer': ''},
            'specialSection': {'enabled': False, 'title': '', 'body': '',
                               'image_url': '', 'placement': 'after-updates'},
            'specialSections': [],
            'media': {},
            # D78-136: a Build-it-for-me draft carries the
            # issue's look the same way a hand-built one does, so resuming it
            # never blanks the template picker or the colour studio.
            'template': EMAIL_TEMPLATE_CONFIG['template_file'].split('/')[-1],
            'template_colors': {'header': '#272d3f', 'accent': '#018181', 'highlight': '#31d7ca'},
            'subject': f"BriteSide, {month_name} {current_year}",
            'savedBy': saved_by,
            'lastSavedBy': saved_by,
            'lastSavedAt': datetime.now(CHICAGO_TZ).isoformat(),
            'autoBuilt': True,
        }

        bucket = gcs_client.bucket(GCS_DRAFTS_BUCKET)
        bucket.blob(blob_name).upload_from_string(
            json.dumps(draft), content_type='application/json')
        safe_print(f"[AUTO-BUILD] {blob_name}: {len(birthdays)} bdays, "
                   f"{len(anniversaries)} annivs, {len(updates)} updates, "
                   f"{len(shoutouts)} shoutouts, "
                   f"spotlight={bool(spotlights[0].get('employee'))}, ai_joke={joke_is_ai}")
        return jsonify({
            'success': True,
            'file': blob_name,
            'summary': {
                'birthdays': len(birthdays),
                'anniversaries': len(anniversaries),
                'updates': len(updates),
                'shoutouts': len(shoutouts),
                'spotlight': bool(spotlights[0].get('employee')),
                'ai_joke': joke_is_ai,
            },
        })
    except Exception as e:
        safe_print(f"[AUTO-BUILD ERROR] {e}")
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


# ============================================================================
# STATIC FILE SERVING
# ============================================================================

@app.route('/sw.js')
def service_worker():
    """D44-01: the service worker must live at the ROOT scope (a worker
    served under /static/ could only control /static/), and its existence
    is what turns Android's add-to-home-screen into a real standalone
    install instead of a Chrome shortcut. STATIC-WALL: for signed-in people
    (the browser sends the session with a worker script); private, so no
    shared cache keeps it."""
    resp = send_from_directory('static', 'sw.js', mimetype='application/javascript')
    resp.cache_control.private = True
    return resp


@app.route('/static/<path:filename>')
def serve_static(filename):
    """Serve static files. STATIC-WALL: _auth_gate has admitted the caller; a
    file that is not public (_public_static) is marked private, so a shared
    cache never hands a signed-in person's file to someone else."""
    resp = send_from_directory('static', filename)
    if not _public_static(request.path):
        resp.cache_control.private = True
    return resp


@app.route('/templates/<path:filename>')
def serve_template(filename):
    """Serve template files (signed in; private, like every file of the app, STATIC-WALL)."""
    resp = send_from_directory('templates', filename)
    resp.cache_control.private = True
    return resp


# ============================================================================
# MAIN
# ============================================================================

if __name__ == '__main__':
    port = BOOT_PORT
    debug = os.environ.get('FLASK_DEBUG', 'false').lower() == 'true'

    print(f"\n{'='*60}")
    print(f"  BriteSide - Internal Newsletter Generator")
    print(f"  Running on http://localhost:{port}")
    print(f"{'='*60}")
    print(f"  Claude:   {'Available' if claude_client else 'Not available'}")
    print(f"  SendGrid: {'Available' if SENDGRID_AVAILABLE else 'Not available'}")
    print(f"  GCS:      {'Available' if _cloud_storage() else 'Not available'}")
    if _storage_is_local():
        print(f"  Files:    kept on this computer, in {gcs_client.root}")   # REL-DEV
    print(f"  OAuth:    {'Configured' if not is_local_dev() else 'Skipped (local dev)'}")
    if DEV_AUTH_MODE:
        # REL-DEV: whether a phone on the Wi-Fi can reach this server at all
        print('  Phones:   ' + ('Off: this computer alone answers (DEV_LAN=true turns phone testing on)' if not DEV_LAN else
                                'On until the server is started again: it was open to the Wi-Fi when BriteSide was updated'
                                if _DEV_LAN_KEPT else
                                'On (DEV_LAN=true): any device on this Wi-Fi can open the dev sign-in'))
    print(f"{'='*60}\n")

    # debug keeps hot reload + tracebacks, but the interactive code console
    # (evalex) stays OFF: with phone testing on the server listens on the LAN
    # and an open Werkzeug console there would be remote code execution.
    # The one-server guard runs at the top of this file, before any client or
    # store is built (D78-2091).
    # D79-49: the secure local address. arm() makes Flask.run's own call open
    # https on LAN_HTTPS_PORT (5443) beside this port, on the very host this
    # server binds, in the serving process only (with the debug reloader, the
    # child, so every reload brings it back), and prints the phone addresses
    # once. A second instance never gets here: the guard at the top of this
    # file refused it before anything was built. Dev only; never in production.
    # REL-DEV: only with phone testing on (DEV_LAN), so a server for this
    # computer alone opens no second port and makes no CA at boot (the three
    # /dev doors still answer this computer, and the certificate door makes
    # one when it is asked).
    if DEV_LAN:
        try:
            from backend import lan_tls
            lan_tls.arm()
        except Exception as exc:
            print(f"  [LAN] The secure address is not available on this computer ({type(exc).__name__}: {exc}).", flush=True)
    # REL-DEV: this computer alone (127.0.0.1) unless phone testing is on; then
    # the Wi-Fi as well (0.0.0.0), as the Run BriteSide launcher has always had
    # it. With the debug reloader the parent binds the port; its serving child
    # takes the socket over and opens the secure door.
    app.run(host='0.0.0.0' if DEV_LAN else '127.0.0.1', port=port, debug=debug, use_evalex=False)
