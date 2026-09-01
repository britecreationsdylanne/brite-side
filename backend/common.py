"""Shared helpers for app.py and the backend modules — one definition each for
the things that used to exist two or three times (int/bool coercion, time
stamps, error envelopes, auth guards, settings reads)."""
import os
from datetime import datetime
from functools import wraps

import pytz
from flask import jsonify, request

CHICAGO_TZ = pytz.timezone('America/Chicago')

# Field caps used across employee/profile/post writers
SHORT_TEXT = 120
LINE_TEXT = 300
LONG_TEXT = 2000
HTTP_TIMEOUT = 10


def now_iso():
    return datetime.now(CHICAGO_TZ).isoformat()


def as_int(value, lo=None, hi=None, default=0):
    """Coerce to int; None / '' / junk -> default. With lo/hi, out-of-range
    values -> default (birthday month/day use 0-31; years are unclamped)."""
    if value is None or value == '':
        return default
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    if lo is not None and n < lo:
        return default
    if hi is not None and n > hi:
        return default
    return n


def as_bool(value):
    """True only for real truth: booleans, 1, 'true'/'yes'/'on'."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value == 1
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def clean_str(value, max_len):
    if not isinstance(value, str):
        return ''
    return value.strip()[:max_len]


def api_error(status, message):
    return jsonify({'success': False, 'error': message}), status


def json_body():
    """The request's JSON object, or {} — never None, never a non-object."""
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def env(name, default=''):
    return (os.environ.get(name) or default).strip()


DEV_AUTH_MODE = env('DEV_AUTH_MODE').lower() == 'true'
SENDGRID_API_KEY = env('SENDGRID_API_KEY')
SLACK_WEBHOOK_URL = env('SLACK_WEBHOOK_URL')
SLACK_BOT_TOKEN = env('SLACK_BOT_TOKEN')
TENOR_API_KEY = env('TENOR_API_KEY')
FROM_EMAIL = env('SENDGRID_FROM_EMAIL') or 'newsletter@brite.co'
FROM_NAME = env('SENDGRID_FROM_NAME') or 'The BriteSide'


def require_user(get_current_user):
    """Decorator factory: 401 unless a signed-in user exists."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if not get_current_user():
                return api_error(401, 'Authentication required')
            return fn(*a, **kw)
        return wrapper
    return deco


def require_editor(get_current_user, is_editor):
    """Decorator factory: 403 unless the signed-in user is an editor."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            user = get_current_user()
            if not user:
                return api_error(401, 'Authentication required')
            if not is_editor(user):
                return api_error(403, 'Editor access required')
            return fn(*a, **kw)
        return wrapper
    return deco
