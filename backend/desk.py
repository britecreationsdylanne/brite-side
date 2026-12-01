"""
BriteSide Team desk: the ticket state engine (D79-42, D79-43, D79-44, D79-46).

A desk ticket is one of two things: a conversation where a person addresses
the office (a thread whose id starts dispute__, feedback__, sugg__, gticket__,
welcome__ or nl__, the newsletter conversation of TS-NL) or a report on a
post (`post_reports/<rid>`, keyed here as report__<rid>). This module owns everything about a ticket's STATE that is
not a message: who it waits on (a question to a leader), whether it sits in
the inbox or the archive, and the reminders that bring it back. Ownership
(take, give, unassign) and status stay on their feed.py routes and call the
helpers below, so every rule lives in one place.

Registered from app.py (the composition root): this module never imports
app.py; app.py fills `_deps` with the store client, the session, the clock,
the notifier, the roster, the editor test, the groups module (audit trail)
and the feed module (action rows, ticket numbers and labels, thread ids).

Data model (Firestore):
  the ticket's own document (chats/<tid>, or post_reports/<rid> for a report):
    handler, handler_name, handler_at, handler_by       who handles it now
    last_handler, last_handler_name                     who held it when it closed
    last_action, last_action_by, last_action_at         the short verb phrase
    last_action_note, last_action_mid                   the quoted words; the row's id
    closed_at                                           when it last closed or was decided
    archived_at, archived_by, archived_by_name          '' while in the inbox;
                                                        archived_by 'system' for the automatic archive
    history (reports only)                              the action rows a report cannot keep in a thread
  desk_asks/<auto>:
    ticket, ticket_kind, ticket_number, ticket_subject, ticket_label,
    to, to_name, by, by_name, question (240), context (400),
    mode 'approve' | 'words', status 'pending' | 'answered' | 'withdrawn',
    answer 'approve' | 'decline' | 'words', answer_note (400), answered_at,
    created_at, reminded_at, reminded_by, reminded_by_name, remind_count,
    withdrawn_at, withdrawn_by, withdrawn_by_name,
    dm, dm_mid (before TS-ADM the card sat in a direct thread; both are ''
    once move_ask_cards has carried it into its ticket, moved_at stamped),
    ask_mid (the ticket's "asked ... to decide" row, which carries the card
    as {ask: {id}}: TS-ADM, D78-2957), answer_mid, prev_last,
    seated_by_ask (the question seated the person asked on the ticket, so
    withdrawing it takes the seat back; unseated_at once it did),
    orphaned_at (a card left in its direct thread: its ticket was gone)
  desk_reminders/<auto>:
    ticket, for, for_name, by, by_name, due_at (ISO, '' once fired or
    cancelled, so the pending ones are exactly where('due_at', '>', '')),
    due_label, note (200), created_at, fired_at, cancelled_at, cancelled_by
"""
import re as _re
import secrets
import threading
import time as _time
from datetime import datetime, timedelta

import pytz
from flask import Blueprint, request, jsonify

from backend.common import (clean_str, close_sentence, plain_preview, json_body, suggestion_title, quote_snip,
                            STORAGE_DOWN as _STORAGE_DOWN, BAD_ID as _BAD_ID)

desk_bp = Blueprint('desk', __name__)

# Filled by app.py: firestore_client, get_current_user, now_iso, now,
# safe_print, notify, ticket_action, is_editor, list_employees,
# editor_emails, groups (the audit trail), feed (ticket numbers and labels,
# thread ids, the roster test, moderation, the status engine).
_deps = {}

ASKS_COLLECTION = 'desk_asks'
REMINDERS_COLLECTION = 'desk_reminders'
REPORTS_COLLECTION = 'post_reports'
SUGGESTIONS_COLLECTION = 'suggestions'
ONBOARDING_COLLECTION = 'onboarding'
CHATS_COLLECTION = 'chats'
META_COLLECTION = 'feed_meta'   # the lazy jobs' claim markers live beside the seeder's

SYSTEM_EMAIL = 'briteside@brite.co'
SYSTEM_NAME = 'BriteSide'

# TS-NL (D78-2965): nl__ is the newsletter conversation's ticket (see below).
THREAD_PREFIXES = ('dispute__', 'feedback__', 'sugg__', 'gticket__', 'welcome__', 'nl__')
KIND_BY_PREFIX = (('dispute__', 'dispute'), ('feedback__', 'feedback'), ('sugg__', 'suggestion'),
                  ('gticket__', 'gticket'), ('welcome__', 'welcome'), ('report__', 'report'),
                  ('nl__', 'newsletter'))

QUESTION_MAX = 240
CONTEXT_MAX = 400
ANSWER_MAX = 400
REMINDER_NOTE_MAX = 200
UNDO_WINDOW_S = 12          # the 10-second Undo toast plus the trip to the server
ASK_REMIND_EVERY_H = 12     # a leader is reminded about one question at most twice a day
REMINDER_MAX_DAYS = 365
FIRE_EVERY_S = 30           # the notifications beat fires due reminders at most this often per process
CLAIM_STALE_S = 120         # a claim older than this was left by a process that died mid-fire

_CHI = pytz.timezone('America/Chicago')

# D79-46: a counter every desk write moves, so a cache of desk numbers (the
# metrics route) can tell at once that what it holds is stale.
VERSION = {'n': 0}

# D79-46: when this process last looked for due reminders (the lazy firing).
_FIRE_AT = {'t': 0.0}
_FIRE_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _db():
    return _deps.get('firestore_client')


def _user():
    return _deps['get_current_user']() or {}


def _email():
    return (_user().get('email') or '').strip().lower()


def _name():
    return _user().get('name') or _email()


def _is_editor(email=None):
    if email is None:
        return bool(_deps['is_editor'](_user()))
    return bool(email) and bool(_deps['is_editor']({'email': email}))


def _now():
    return _deps['now']()


def _now_iso():
    return _deps['now_iso']()


def _log(text):
    _deps['safe_print'](text)


def _feed():
    return _deps['feed']


def _s(value, n):
    """Text or nothing: a number or a list in a text field reads as empty."""
    return clean_str(value, n) if isinstance(value, str) else ''


def _no_db():
    return jsonify({'success': False, 'error': _STORAGE_DOWN}), 503


def _refuse(code, text, **extra):
    body = {'success': False, 'error': text}
    body.update(extra)
    return jsonify(body), code


def _bump():
    VERSION['n'] += 1


def _person_name(email):
    emp = next((e for e in _deps['list_employees']() if (e.get('email') or '').strip().lower() == (email or '').lower()), None)
    return (emp or {}).get('name') or email


def _first(name):
    return (name or '').split()[0] if (name or '').split() else (name or '')


def _on_roster(email):
    return _feed()._roster_has(email)


def _audit(action, target, note='', target_id='', extra=None):
    groups_mod = _deps.get('groups')
    if groups_mod:
        groups_mod.log_action('platform', action, target, note, target_id=target_id, extra=extra)


def _parse_iso(value):
    """A stored ISO stamp as an aware Chicago datetime, or None."""
    s = value.strip() if isinstance(value, str) else ''
    if not s:
        return None
    if s.endswith('Z'):
        s = s[:-1] + '+00:00'
    m = _re.match(r'^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?)(?:\.\d+)?([+-]\d{2}:\d{2})?$', s)
    if not m:
        return None
    try:
        dt = datetime.fromisoformat(m.group(1) + (m.group(2) or ''))
    except ValueError:
        return None
    if dt.tzinfo is None:
        try:
            dt = _CHI.localize(dt, is_dst=None)
        except pytz.exceptions.NonExistentTimeError:
            return 'gap'
        except pytz.exceptions.AmbiguousTimeError:
            dt = _CHI.localize(dt, is_dst=True)
    return dt.astimezone(_CHI)


def _clock(dt):
    return '%d:%02d %s' % (dt.hour % 12 or 12, dt.minute, 'AM' if dt.hour < 12 else 'PM')


def when_words(dt, now=None):
    """D79-46: the words a reminder time is read in (Chicago): "today at 4:00
    PM", "tomorrow at 9:00 AM", "Friday at 9:00 AM" within the coming week,
    then "Friday, October 2 at 9:00 AM" (with the year when it is not this
    year's)."""
    now = (now or _now()).astimezone(_CHI)
    dt = dt.astimezone(_CHI)
    days = (dt.date() - now.date()).days
    if days == 0:
        day = 'today'
    elif days == 1:
        day = 'tomorrow'
    elif 1 < days < 7:
        day = dt.strftime('%A')
    else:
        day = '%s, %s %d' % (dt.strftime('%A'), dt.strftime('%B'), dt.day)
        if dt.year != now.year:
            day += ', %d' % dt.year
    return '%s at %s' % (day, _clock(dt))


def ago_words(dt, now=None):
    """How long ago, in the desk's words: "just now", "5 minutes ago", "2
    hours ago", "yesterday", "3 days ago"."""
    now = (now or _now()).astimezone(_CHI)
    secs = max(0, int((now - dt.astimezone(_CHI)).total_seconds()))
    if secs < 60:
        return 'just now'
    if secs < 3600:
        n = secs // 60
        return '%d minute%s ago' % (n, '' if n == 1 else 's')
    if secs < 86400:
        n = secs // 3600
        return '%d hour%s ago' % (n, '' if n == 1 else 's')
    n = secs // 86400
    return 'yesterday' if n == 1 else '%d days ago' % n


# ---------------------------------------------------------------------------
# Tickets: key, kind, document, state (D79-42, D79-43, D79-46)
# ---------------------------------------------------------------------------

def ticket_key(raw):
    """D79-42: the one key every desk route takes. A thread ticket is keyed
    by its thread id; a report by report__<rid>. The desk's own row ids
    (sg:<id>, rp:<id>) are accepted and translated. Returns '' for anything
    that is not a desk ticket."""
    k = raw.strip() if isinstance(raw, str) else ''
    if k.startswith('sg:'):
        k = 'sugg__' + k[3:]
    elif k.startswith('rp:'):
        k = 'report__' + k[3:]
    if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', k):
        return ''
    if k.startswith('report__'):
        return k if _re.fullmatch(r'[A-Za-z0-9_-]{1,80}', k[len('report__'):]) else ''
    for p in THREAD_PREFIXES:
        if k.startswith(p) and len(k) > len(p):
            return k
    return ''


def ticket_kind(key):
    for prefix, kind in KIND_BY_PREFIX:
        if (key or '').startswith(prefix):
            return kind
    return ''


def is_report(key):
    return (key or '').startswith('report__')


def ticket_ref(key):
    """D79-42: the ONE document a ticket's state lives on: the thread doc
    for a thread ticket, the report's own doc for a report."""
    if is_report(key):
        return _db().collection(REPORTS_COLLECTION).document(key[len('report__'):])
    return _db().collection(CHATS_COLLECTION).document(key)


def load_ticket(key):
    """(ref, doc) where doc is None when the ticket has no document yet."""
    ref = ticket_ref(key)
    snap = ref.get()
    return ref, ((snap.to_dict() or {}) if snap.exists else None)


def ensure_ticket_doc(key, email, also=''):
    """(ref, doc) for a ticket, or (None, None) when there is no such ticket.
    D45-13 (moved here from the assign route, D79-42): a suggestion nobody
    has discussed yet has no thread, so acting on it grows a minimal
    ownership shell (the Discuss with... door folds people into this same
    conversation later) and the suggestion points at it. D79-46 (TS-B2):
    BriteSide itself (SYSTEM_EMAIL, the automatic archive) grows the shell
    with nobody in it, since nobody has discussed the idea."""
    ref, doc = load_ticket(key)
    if doc is not None:
        return ref, doc
    if key.startswith('sugg__'):
        sid = key[len('sugg__'):]
        sref = _db().collection(SUGGESTIONS_COLLECTION).document(sid)
        s_snap = sref.get()
        if not s_snap.exists:
            return None, None
        sd = s_snap.to_dict() or {}
        parts = sorted(set(p for p in (email, also) if p and p != SYSTEM_EMAIL))
        who = '' if email == SYSTEM_EMAIL else email
        now = _now_iso()
        ref.set({'kind': 'group', 'name': suggestion_title(sd.get('topic')),   # D78-1512
                 'participants': parts, 'topics': ['General'],
                 'created_by': who, 'owner': who, 'created_at': now,
                 'updated_at': now, 'last_body': '', 'last_from': who})
        sref.set({'thread': key}, merge=True)
        return ref, (ref.get().to_dict() or {})
    return None, None


# ---------------------------------------------------------------------------
# TS-ADM (D78-2956, D78-2957; Required 2026-11-06): every item that waits on an
# admin's decision is a ticket, and every conversation about a ticket lives
# in that ticket, never in Messages.
# ---------------------------------------------------------------------------
GROUPS_COLLECTION = 'groups'
# MH-TKBAND (plan-1111 MSG-TOPBAND; the voice's sentence of 2026-11-11, fb-1110/msg-topband/spec.md): a group
# request's row is one sentence with its object, "{requester} asked for a new group called {group name}". The body
# holds it whole, with no note, no quote marks and no final stop, as every action row; with no name to show it is
# "asked for a new group". It used to store the bare words and the name as the row's note, which the conversation
# drew in quote marks on a line of its own, the sentence split from its object.
REQUEST_ROW = 'asked for a new group'


def request_row_body(name):
    """The group request's row as it is stored (the requester's name leads it on screen)."""
    name = str(name or '').strip().strip('"').strip()
    return REQUEST_ROW + (' called ' + name if name else '')


def heal_request_row(tid, d):
    """MH-TKBAND: a group request's row stored before the sentence (the bare words and the name as its note) reads
    as the sentence, healed on every read with no migration (D52: the read side holds the shape). Changes `d` in
    place and returns it; any other row is left as it is."""
    if (str(tid or '').startswith('gticket__') and isinstance(d, dict) and d.get('action')
            and str(d.get('body') or '').strip() == REQUEST_ROW and str(d.get('note') or '').strip()):
        d['body'] = request_row_body(str(d.get('note')))
        d.pop('note', None)
    return d


def open_group_ticket(gid, g, admins=None):
    """D78-2956: a group request IS a ticket from the moment it is asked for,
    as a welcome is (onboarding._open_ticket): the requester and every
    platform admin who can decide are its participants, it opens with the
    "opened the ticket" row and the request's own words, and the decision,
    the questions and the appeal all happen on it. Returns the ticket id, or
    '' for anything that is not a custom group's request. Idempotent: a
    ticket that exists is left as it is."""
    if not gid or not isinstance(g, dict) or g.get('kind') != 'custom':
        return ''
    tid = 'gticket__' + gid
    ref = _db().collection(CHATS_COLLECTION).document(tid)
    if ref.get().exists:
        return tid
    who = (g.get('requested_by') or '').strip().lower()
    who_name = g.get('requested_by_name') or (_person_name(who) if who else '')
    if admins is None:
        groups = _deps.get('groups')
        admins = groups._deps.get('admin_emails', lambda: [])() if groups else []
    at = str(g.get('created_at') or '') or _now_iso()   # a request healed later keeps its own day
    name = g.get('name') or gid
    words = (g.get('description') or '').strip()
    # The ticket is CREATED, never set: two first reads at the same moment
    # (two instances healing, or a heal beside the request itself) cannot
    # both write its opening rows; the one that loses finds it made.
    try:
        ref.create({'participants': sorted(set([p for p in [who] + [(a or '').lower() for a in admins] if p])),
                    'topic': 'Group request: ' + name, 'kind': 'ticket', 'group_id': gid,
                    'created_at': at, 'updated_at': at, 'created_by': who, 'created_by_name': who_name,
                    'last_body': (plain_preview(words) or 'Asked for a new group.')[:120], 'last_from': who})
    except Exception as e:
        if ref.get().exists:
            return tid
        _log(f'[DESK] group ticket {tid} did not open (non-fatal, retried on the next heal): {e}')
        return ''
    msgs = _db().collection(f'{CHATS_COLLECTION}/{tid}/messages')
    msgs.add({'action': True, 'from': who, 'from_name': who_name, 'body': 'opened the ticket', 'created_at': at})
    msgs.add({'action': True, 'from': who, 'from_name': who_name, 'body': request_row_body(g.get('name')),
              'created_at': at})   # MH-TKBAND: one sentence with its object, no note
    if words:
        msgs.add({'from': who, 'from_name': who_name, 'body': words, 'created_at': at})
    _bump()
    try:
        _feed()._live_mark('desk', 'chats_all')
        _feed()._live_people([p for p in [who] + list(admins) if p], 'chats', 'desk_mine')
    except Exception as e:
        _log(f'[DESK] group ticket live stamp skipped (non-fatal): {e!r}')
    return tid


_HEALED = {'done': False}


def heal_group_tickets(force=False):
    """D78-2956, the data layer's parity: a request asked for before every
    request opened its ticket gets its ticket on the first read of the desk's
    sources in each process (feed.list_chats calls this), dated the day it
    was asked. Once per process, as move_ask_cards is: request_group opens
    every new request's ticket itself, so only the requests stored before it
    need this, and the poll never pays a groups query. Bounded to the
    requests still waiting (one query, one read per request)."""
    if _HEALED['done'] and not force:
        return 0
    _HEALED['done'] = True
    n = 0
    try:
        for snap in _db().collection(GROUPS_COLLECTION).where('status', '==', 'requested').stream():
            g = snap.to_dict() or {}
            if g.get('kind') != 'custom':
                continue
            if _db().collection(CHATS_COLLECTION).document('gticket__' + snap.id).get().exists:
                continue
            if open_group_ticket(snap.id, g):
                n += 1
    except Exception as e:
        _log(f'[DESK] group ticket heal failed (non-fatal): {e}')
    return n


def group_status(gid):
    """The request's own state ('requested', 'active', 'declined', or '' when
    the group is gone), for a gticket row and for is_open."""
    try:
        snap = _db().collection(GROUPS_COLLECTION).document(gid).get()
        return ((snap.to_dict() or {}).get('status') or '') if snap.exists else ''
    except Exception:
        return ''


def seat_on_ticket(key, email):
    """D78-2957: the person asked to decide reads and answers the question in
    the ticket's own conversation, so they are seated on a thread ticket (as
    Discuss with someone seats people on an idea). A report has no
    conversation; its question is read through the question itself. True
    only when this call seated them (the ask records it as seated_by_ask, so
    withdrawing the question takes the seat back, unseat_after_ask). The
    history before the seat reads as read: what is new to them is the
    question itself, never the whole ticket counted as unread."""
    email = (email or '').strip().lower()
    if not email or is_report(key):
        return False
    try:
        ref = _db().collection(CHATS_COLLECTION).document(key)
        doc = ref.get().to_dict() or {}
        parts = [p for p in (doc.get('participants') or []) if isinstance(p, str)]
        if email in parts:
            return False
        seat = {'participants': sorted(set(parts + [email]))}
        upd = str(doc.get('updated_at') or '')
        if upd:
            seat['reads'] = {_feed()._read_key(email): upd}
        ref.set(seat, merge=True)
        return True
    except Exception as e:
        _log(f'[DESK] seat on ticket failed (non-fatal): {e}')
        return False


def unseat_after_ask(ask, aid, actor_email, actor_name):
    """TS-ADM-R2: a seat the question gave ends with the question. When a
    pending question is withdrawn, the person asked leaves the ticket's
    participants (so it leaves their My requests, and its conversation
    refuses them) unless they sat on it before the question, or another of
    their questions on this ticket is pending or answered (an answer is a
    part in the decision, so its seat stays). The ticket records it as its
    own row. True when they were taken off."""
    to = ((ask or {}).get('to') or '').strip().lower()
    key = (ask or {}).get('ticket') or ''
    if not to or not key or not (ask or {}).get('seated_by_ask') or is_report(key):
        return False
    try:
        for snap in _db().collection(ASKS_COLLECTION).where('ticket', '==', key).stream():
            if snap.id == aid:
                continue
            o = snap.to_dict() or {}
            if (o.get('to') or '').lower() == to and o.get('status') in ('pending', 'answered'):
                return False
        ref = _db().collection(CHATS_COLLECTION).document(key)
        doc = ref.get().to_dict() or {}
        parts = [p for p in (doc.get('participants') or []) if isinstance(p, str)]
        if to not in parts:
            return False
        ref.set({'participants': sorted(p for p in set(parts) if p != to)}, merge=True)
        record_action(key, actor_email, actor_name, 'took %s off the ticket' % (ask.get('to_name') or _person_name(to)))
        _db().collection(ASKS_COLLECTION).document(aid).set({'seated_by_ask': False, 'unseated_at': _now_iso()}, merge=True)
        _feed()._live_people([to], 'chats', 'desk_mine')
        return True
    except Exception as e:
        _log(f'[DESK] unseat after a withdrawn question failed (non-fatal): {e}')
        return False


def _attach_card(key, mid, aid):
    """The ticket's "asked ... to decide" row carries the question's card."""
    if not mid:
        return
    if is_report(key):
        ref = ticket_ref(key)
        doc = ref.get().to_dict() or {}
        hist = [dict(h, ask={'id': aid}) if isinstance(h, dict) and h.get('id') == mid else h
                for h in (doc.get('history') or [])]
        ref.set({'history': hist}, merge=True)
    else:
        _db().collection(f'{CHATS_COLLECTION}/{key}/messages').document(mid).set({'ask': {'id': aid}}, merge=True)


_MOVED = {'done': False}
_MOVE_LOCK = threading.Lock()


def move_ask_cards(force=False):
    """D78-2957, the data layer's parity: before TS-ADM a question's card was
    a message in the direct thread between the asking admin and the person
    asked, so a ticket's conversation sat in Messages. On the first read of
    the chats in each process, every card still in a direct thread moves
    into its ticket: the ticket's "asked ... to decide" row carries it, the
    person asked is seated on the ticket, the message leaves the direct
    thread (whose preview falls back to its newest remaining message, and a
    thread that held nothing else is removed), and the question records the
    move (dm '' and moved_at). Idempotent; never a one-off script."""
    if _MOVED['done'] and not force:
        return 0
    if not _MOVE_LOCK.acquire(blocking=False):
        return 0
    n = 0
    try:
        for snap in _db().collection(ASKS_COLLECTION).stream():
            a = snap.to_dict() or {}
            dm, dmid, key = a.get('dm') or '', a.get('dm_mid') or '', ticket_key(a.get('ticket') or '')
            if not dm or not key or a.get('orphaned_at'):
                continue
            try:
                if load_ticket(key)[1] is None:
                    # The ticket is gone, so the card has no other home: it
                    # stays where it is, and the question says so once.
                    _db().collection(ASKS_COLLECTION).document(snap.id).set({'orphaned_at': _now_iso()}, merge=True)
                    _log(f'[DESK] question {snap.id} kept in its direct thread: its ticket {key} no longer exists')
                    continue
                if a.get('ask_mid'):
                    _attach_card(key, a.get('ask_mid'), snap.id)
                seated = a.get('status') in ('pending', 'answered') and seat_on_ticket(key, a.get('to'))
                if dmid:
                    _db().collection(f'{CHATS_COLLECTION}/{dm}/messages').document(dmid).delete()
                _settle_direct(dm)
                _db().collection(ASKS_COLLECTION).document(snap.id).set(
                    {'dm': '', 'dm_mid': '', 'moved_at': _now_iso(), 'seated_by_ask': bool(seated)}, merge=True)
                n += 1
            except Exception as e:
                _log(f'[DESK] a question card did not move (non-fatal, retried next process): {e}')
        _MOVED['done'] = True
        if n:
            _bump()
            _log(f'[DESK] moved {n} question card(s) from direct threads into their tickets')
    finally:
        _MOVE_LOCK.release()
    return n


def _settle_direct(dm):
    """A direct thread a card left: its preview is its newest remaining
    message, and a thread that held nothing but the card is removed."""
    ref = _db().collection(CHATS_COLLECTION).document(dm)
    if not ref.get().exists:
        return
    rest = []
    for m in _db().collection(f'{CHATS_COLLECTION}/{dm}/messages').stream():
        d = m.to_dict() or {}
        if d.get('unsent'):
            continue
        rest.append(d)
    if not rest:
        ref.delete()
        return
    rest.sort(key=lambda d: str(d.get('created_at') or ''))
    last = rest[-1]
    ref.set({'last_body': plain_preview(last.get('body') or '')[:120] or 'Sent a message.',
             'last_from': last.get('from') or '', 'updated_at': str(last.get('created_at') or '')}, merge=True)


# ---------------------------------------------------------------------------
# TS-NL (D78-2963 to D78-2965; Required 2026-11-07): the builder's queue
# holds only what the newsletter is built from, and a submission that needs a
# discussion with an admin or editor is on the Team desk. A newsletter
# conversation between a member and the office is a desk ticket
# (kind 'newsletter'), never a Messages thread and never a note on the
# builder's queue. Its number says where it began (the design seat's ruling,
# .claude/qa-salvage/desk-2/numbering.md): NF the member asked from the feed
# or a group feed, NA an admin or editor asked from the feed, NB an admin or
# editor asked from the builder. The three series share ONE counter that
# starts at 100 (NF-100, NA-101, NB-102), moved once when the ticket opens
# and kept for life. The thread id is nl__<f|a|b><number>__<source id> (the
# post for F and A, the queue entry for B); feed._ticket_number and
# index.html _ticketNumber read the number from that segment.
# Data on the thread doc: nl True, nl_origin 'feed' | 'admin' | 'builder',
# ticket_number, nl_member and nl_member_name (the member the office talks
# with), nl_post (the post id or ''), nl_entry ('<queue>:<id>' or ''),
# nl_group and nl_group_name (a group feed's post), post_id (the desk's
# door to the post). desk_nl_numbers/<n> holds each number's claim and
# feed_meta/desk_nl_counter the last number given. desk_nl_sources/<key>
# holds each source's claim ('p:<post id>', 'e:<queue>:<entry id>') and the
# ticket it opened ({tid, at}), so two people pressing at once on one post
# or entry meet in one ticket (TS-NL-R2).
# A ticket an admin or editor opens (NA, NB) is theirs from its first row:
# its handler is the one who asked (TS-NL-R4), so the member reads who holds
# it and the member's answer reaches that editor.
# ---------------------------------------------------------------------------
NL_PREFIX = 'nl__'
NL_LETTER = {'feed': 'f', 'admin': 'a', 'builder': 'b'}
NL_FIRST = 100
NL_NUMBERS_COLLECTION = 'desk_nl_numbers'
NL_COUNTER_DOC = 'desk_nl_counter'
NL_SOURCES_COLLECTION = 'desk_nl_sources'
NL_SOURCE_WAIT = 20            # tries of 100 ms while another press opens the same source's ticket
NL_SOURCE_STALE_S = 30         # a claim this old that never named its ticket is let go
NL_MESSAGE_MAX = 1200
NL_SUBJECT_MAX = 80
# The builder's queues by the type its inbox names them: the four the
# editors read in the builder (app.py SPOTLIGHT_COLLECTION and
# _QUEUE_COLLECTIONS). A spotlight entry is one per member, its id the
# member's email (the builder's spotlight step pulls it in); the others are
# queues with store ids. Nominations have no place in the builder, so no
# door either.
NL_QUEUES = {'spotlight': 'spotlight_submissions', 'update': 'update_submissions',
             'culture': 'culture_submissions', 'correction': 'correction_submissions'}
_NL_QUEUE_OF = {v: k for k, v in NL_QUEUES.items()}
# Each queue's words, in the order an entry's subject is read from them.
_NL_ENTRY_WORDS = {'update': ('title', 'summary'), 'culture': ('title', 'content'),
                   'correction': ('prev_category_topic', 'changes')}
_NL_ID = _re.compile(r'[A-Za-z0-9_-]{1,80}')
_NL_EMAIL = _re.compile(r'[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,120}')


def nl_entry_key(queue, eid):
    """'<queue>:<id>' for a builder entry, '' for anything that is not one
    (a spotlight entry's id is its member's email, lower-cased)."""
    if queue == 'spotlight':
        return ('spotlight:' + eid.strip().lower()) if isinstance(eid, str) and _NL_EMAIL.fullmatch(eid.strip()) else ''
    return (queue + ':' + eid) if queue in NL_QUEUES and isinstance(eid, str) and _NL_ID.fullmatch(eid) else ''


def _nl_slug(eid):
    """A source id as the thread id's last segment: a spotlight entry's
    email reads as letters, digits, _ and - (the number before it keeps the
    id unique)."""
    return _re.sub(r'[^A-Za-z0-9_-]+', '_', eid or '')[:80] or 'entry'


def _nl_source_keys(src):
    """The claim keys of a source, in one order for everyone: its entry
    and its post, whichever it has."""
    return sorted(k for k in (('e:' + src['entry']) if src.get('entry') else '',
                              ('p:' + src['post_id']) if src.get('post_id') else '') if k)


def _nl_claim_number():
    """The next newsletter ticket number, claimed once: each number is a
    document CREATED in desk_nl_numbers, which a second claim of the same
    number cannot create, so two doors pressed in the same instant (or two
    instances) never share digits. The counter only says where to start
    looking. Returns 0 when the store refused the claim."""
    db = _db()
    cref = db.collection(META_COLLECTION).document(NL_COUNTER_DOC)
    try:
        last = int((cref.get().to_dict() or {}).get('n') or 0)
    except (TypeError, ValueError):
        last = 0
    cand = max(last + 1, NL_FIRST)
    for _ in range(200):
        nref = db.collection(NL_NUMBERS_COLLECTION).document(str(cand))
        try:
            nref.create({'at': _now_iso(), 'by': _email()})
        except Exception as e:
            if nref.get().exists:
                cand += 1
                continue
            _log(f'[DESK] newsletter ticket number {cand} not claimed: {e}')
            return 0
        cref.set({'n': cand}, merge=True)
        return cand
    return 0


def nl_find(post_id='', entry=''):
    """(tid, doc) of the newsletter ticket about a post or a builder entry,
    or ('', None). One ticket per source for life: the post's ticket is its
    entry's ticket too, so a conversation begun on the feed is the one the
    builder opens, and the other way round. The sources' claims are read
    first (a ticket opened a moment ago), then the tickets themselves."""
    srcs = _db().collection(NL_SOURCES_COLLECTION)
    for key in [k for k in (('e:' + entry) if entry else '', ('p:' + post_id) if post_id else '') if k]:
        try:
            tid = ((srcs.document(key).get().to_dict() or {}).get('tid') or '')
        except Exception:
            tid = ''
        if tid:
            snap = _db().collection(CHATS_COLLECTION).document(tid).get()
            if snap.exists:
                return tid, (snap.to_dict() or {})
    for field, val in (('nl_post', post_id), ('nl_entry', entry)):
        if not val:
            continue
        for snap in _db().collection(CHATS_COLLECTION).where(field, '==', val).stream():
            if snap.id.startswith(NL_PREFIX):
                return snap.id, (snap.to_dict() or {})
    return '', None


def _nl_subject(*texts):
    for t in texts:
        words = plain_preview(t if isinstance(t, str) else '')
        if words:
            return quote_snip(words, NL_SUBJECT_MAX)
    return ''


def nl_origin_words(doc):
    """Where a newsletter ticket began, in words (never the letters): From
    the feed, From the <group> feed, From the builder."""
    doc = doc or {}
    if doc.get('nl_origin') == 'builder':
        return 'From the builder'
    g = (doc.get('nl_group_name') or '').strip()
    return ('From the ' + g + ' feed') if g else 'From the feed'


def _nl_source(body, email, editor):
    """What a newsletter door names: a post on the feed ({post_id}) or an
    entry in the builder's queue ({queue, entry}). Returns (src, refusal)
    where src carries origin, member, member_name, subject, post_id, entry,
    group and group_name."""
    feed = _feed()
    post_id = _s(body.get('post_id'), 80)
    queue = _s(body.get('queue'), 20).lower().rstrip('s')
    eid = _s(body.get('entry'), 80)
    if post_id:
        if not _NL_ID.fullmatch(post_id):
            return None, _refuse(400, _BAD_ID)
        _, post = feed._get_post(post_id)
        if not post or post.get('publish_at') or not feed._post_visible_to(post, email):
            return None, _refuse(404, 'That post is members-only or no longer exists.')
        author = (post.get('author_email') or '').strip().lower()
        if author == email:
            origin = 'feed'
        elif editor:
            origin = 'admin'
        else:
            return None, _refuse(403, 'Only the post\'s author or an editor can open a newsletter ticket about it.')
        if not author or author == SYSTEM_EMAIL or not _on_roster(author):
            return None, _refuse(409, 'This post has no teammate behind it to talk with.')
        gid = (post.get('group_id') or '').strip()
        gname = ''
        if gid and _deps.get('groups'):
            try:
                gname = ((_deps['groups']._load_group(gid) or {}).get('name') or '').strip()
            except Exception:
                gname = ''
        qref = post.get('queue_ref') if isinstance(post.get('queue_ref'), dict) else {}
        entry = nl_entry_key(_NL_QUEUE_OF.get(qref.get('collection') or '', ''), qref.get('id') or '')
        subject = (post.get('title') or '').strip()[:NL_SUBJECT_MAX] or _nl_subject(post.get('body')) or (
            'A photo post' if post.get('media') else 'A post')
        return {'origin': origin, 'member': author, 'member_name': post.get('author_name') or _person_name(author),
                'subject': subject, 'post_id': post_id, 'entry': entry, 'group': gid if gname else '',
                'group_name': gname, 'source': post_id}, None
    if queue or eid:
        if not editor:
            return None, _refuse(403, 'Only admins and editors open tickets from the builder.')
        entry = nl_entry_key(queue, eid)
        if not entry:
            return None, _refuse(400, _BAD_ID)
        doc_id = entry.split(':', 1)[1]
        snap = _db().collection(NL_QUEUES[queue]).document(doc_id).get()
        if not snap.exists:
            return None, _refuse(404, 'That entry is no longer in the queue.')
        sd = snap.to_dict() or {}
        member = (sd.get('submitted_by') or sd.get('email') or (doc_id if queue == 'spotlight' else '')).strip().lower()
        if not member or not _on_roster(member):
            return None, _refuse(409, 'This entry has no teammate behind it to talk with.')
        if member == email:
            return None, _refuse(409, 'This entry is your own, so there is nobody to ask. Ask the other editors in the Team desk instead.')
        post_id = (sd.get('post_id') or '').strip() if sd.get('source') == 'feed' else ''
        if queue == 'spotlight':
            # TS-NL-R3: a spotlight entry is the member's own profile for the issue; its subject names them.
            member_name = (sd.get('name') or '').strip() or _person_name(member)
            subject = quote_snip('Spotlight entry: ' + member_name, NL_SUBJECT_MAX)
        else:
            member_name = sd.get('submitter_name') or _person_name(member)
            subject = _nl_subject(*[sd.get(k) for k in _NL_ENTRY_WORDS[queue]]) or 'A newsletter entry'
        return {'origin': 'builder', 'member': member, 'member_name': member_name, 'subject': subject,
                'post_id': post_id if _NL_ID.fullmatch(post_id or '-') and post_id else '', 'entry': entry,
                'group': '', 'group_name': '', 'source': _nl_slug(doc_id)}, None
    return None, _refuse(400, 'Name the post or the entry this ticket is about.')


def _nl_verb(src):
    """The opening row's short verb phrase (D79-43: the quoted words ride as
    its note; the header's From the ... and the kind already say it is for
    the newsletter, so the phrase stays short, TS-NL-R5)."""
    if src['origin'] == 'feed':
        return 'asked the editors about this post'
    first = _first(src['member_name']) or src['member']
    return 'asked ' + first + (' about this post' if src['origin'] == 'admin' else ' about this entry')


def _nl_claim_source(src):
    """TS-NL-R2: claim a source before its ticket is numbered, so two people
    pressing at once on one post or entry cannot open two tickets. Each of
    the source's keys is a document CREATED in desk_nl_sources (a second
    create of the same key fails). Returns the keys held, or None when
    another press holds one of them (whatever this press created is let go).
    A claim older than NL_SOURCE_STALE_S that never named its ticket (a
    press that died between the claim and the ticket), or one whose ticket
    no longer exists, is let go first."""
    srcs = _db().collection(NL_SOURCES_COLLECTION)
    held = []
    for key in _nl_source_keys(src):
        ref = srcs.document(key)
        for attempt in (0, 1):
            try:
                ref.create({'tid': '', 'at': _now_iso(), 'by': _email()})
                held.append(key)
                break
            except Exception:
                d = {}
                try:
                    d = ref.get().to_dict() or {}
                except Exception:
                    pass
                at = _parse_iso(d.get('at') or '')
                stale = (not d.get('tid') and isinstance(at, datetime)
                         and (_now() - at).total_seconds() > NL_SOURCE_STALE_S)
                if d.get('tid') and not stale:
                    try:   # a claim whose ticket no longer exists holds nothing
                        stale = not _db().collection(CHATS_COLLECTION).document(d['tid']).get().exists
                    except Exception:
                        stale = False
                if attempt == 0 and stale:
                    try:
                        ref.delete()
                    except Exception:
                        pass
                    continue
                _nl_release(held)
                return None
    return held


def _nl_release(held):
    for key in held or ():
        try:
            _db().collection(NL_SOURCES_COLLECTION).document(key).delete()
        except Exception as e:
            _log(f'[DESK] newsletter source claim {key} not let go: {e}')


def _nl_stamp_sources(src, tid):
    """Every key of a source names its ticket (a key another door claimed
    for this ticket keeps the name it has)."""
    srcs = _db().collection(NL_SOURCES_COLLECTION)
    for key in _nl_source_keys(src):
        try:
            ref = srcs.document(key)
            d = ref.get().to_dict() or {}
            if not d.get('tid'):
                ref.set({'tid': tid, 'at': d.get('at') or _now_iso()}, merge=True)
        except Exception as e:
            _log(f'[DESK] newsletter source {key} not stamped: {e}')


def _nl_wait_for(src):
    """The ticket another press is opening on the same source, read every
    100 ms for up to two seconds; ('', None) when it never appears."""
    for _ in range(NL_SOURCE_WAIT):
        _time.sleep(0.1)
        tid, doc = nl_find(src['post_id'], src['entry'])
        if tid:
            return tid, doc
    return '', None


def _nl_live(parts):
    try:
        _feed()._live_mark('desk', 'chats_all')
        _feed()._live_people([p for p in parts if p], 'chats', 'desk_mine')
    except Exception as e:
        _log(f'[DESK] newsletter ticket live stamp skipped (non-fatal): {e!r}')


def nl_view(tid, doc):
    doc = doc or {}
    return {'ticket': tid, 'number': _feed()._ticket_number(tid), 'origin': doc.get('nl_origin') or '',
            'origin_words': nl_origin_words(doc), 'status': doc.get('status') or 'open',
            'subject': doc.get('topic') or '', 'member': doc.get('nl_member') or '',
            'member_name': doc.get('nl_member_name') or '', 'post_id': doc.get('nl_post') or '',
            'entry': doc.get('nl_entry') or '', 'archived': bool(doc.get('archived_at'))}


def nl_reply_recipients(doc, writer, recipients):
    """TS-NL: who hears a message written in a newsletter ticket. The member
    hears the office; the office hears the member through the ticket's
    handler, or every editor on it while nobody holds it; an editor's words
    reach the member alone (the other editors read the desk's unread)."""
    doc = doc or {}
    member = (doc.get('nl_member') or '').strip().lower()
    if writer != member:
        return set([member]) & set(recipients)
    handler = (doc.get('handler') or '').strip().lower()
    if handler and handler in recipients:
        return {handler}
    return set(r for r in recipients if _is_editor(r))


@desk_bp.route('/api/desk/newsletter', methods=['GET'])
def nl_get_route():
    """TS-NL (D78-2963, D78-2964): the newsletter ticket about a post
    (?post=<id>: its author, a participant or an editor; anyone else reads
    none) or a builder entry (?queue=<type>&entry=<id>: editors), or, with
    neither, the newsletter tickets the reader can open: every one for an
    editor (the builder's queue wears each entry's number and opens its
    ticket), a member's own for a member (a post's menu names its ticket)."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return _refuse(401, 'Sign in to continue.')
    editor = _is_editor()
    post_id = _s(request.args.get('post'), 80)
    queue = _s(request.args.get('queue'), 20).lower().rstrip('s')
    eid = _s(request.args.get('entry'), 80)
    if post_id or queue or eid:
        if post_id and not _NL_ID.fullmatch(post_id):
            return _refuse(400, _BAD_ID)
        entry = nl_entry_key(queue, eid) if (queue or eid) else ''
        if (queue or eid) and not entry:
            return _refuse(400, _BAD_ID)
        if entry and not editor:
            return _refuse(403, 'Only admins and editors open tickets from the builder.')
        tid, doc = nl_find(post_id, entry)
        if tid and not (editor or email in (doc.get('participants') or [])):
            tid, doc = '', None
        return jsonify({'success': True, 'ticket': nl_view(tid, doc) if tid else None})
    q = _db().collection(CHATS_COLLECTION)
    q = q.where('nl', '==', True) if editor else q.where('nl_member', '==', email)
    out = [nl_view(s.id, s.to_dict() or {}) for s in q.stream() if s.id.startswith(NL_PREFIX)]
    out.sort(key=lambda v: v['number'])
    return jsonify({'success': True, 'tickets': out})


@desk_bp.route('/api/desk/newsletter', methods=['POST'])
def nl_open_route():
    """TS-NL (D78-2963 to D78-2965): open, or carry on, the newsletter ticket
    about a post or a builder entry. {post_id, message}: the post's author
    asks the editors (NF) or an admin or editor asks the author (NA), from
    the feed or a group feed. {queue, entry, message}: an admin or editor
    asks the entry's submitter from the builder (NB; queue spotlight takes
    the member's email as its entry). The member and every editor sit on it;
    it opens with the "opened the ticket" row, the row saying what was asked,
    and the words themselves; a ticket an admin or editor opens is theirs from
    the start (TS-NL-R4). A source that already has its ticket carries on in
    it (a closed one reopens on the record, D78-148), and two presses at once
    on one source meet in one ticket (TS-NL-R2), so one post or entry has one
    ticket and one number for life. The words pass the house rules first,
    like every other door into a ticket (TS-NL-R1)."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return _refuse(401, 'Sign in to continue.')
    body = json_body()
    editor = _is_editor()
    message = _s(body.get('message'), NL_MESSAGE_MAX).strip()
    if len(message) < 3:
        return _refuse(400, 'Write a little more for the ticket first.')
    feed = _feed()
    if feed._mod.check_text(message):
        return _refuse(400, 'That message breaks the house rules (vulgar or explicit language). Please rephrase.',
                       field='message')
    src, bad = _nl_source(body, email, editor)
    if bad:
        return bad
    actor = _name()
    tid, doc = nl_find(src['post_id'], src['entry'])
    if tid:
        return _nl_carry_on(tid, doc, src, email, actor, editor, message)
    # A new ticket: a member opens at most ten an hour (an editor working
    # through the queue is never held back, and carrying on is never counted).
    rate_ok = feed._deps.get('rate_ok', lambda *a: True)
    if not editor and not rate_ok('nlticket:' + email, 10, 3600):
        return _refuse(429, 'That is plenty of tickets for one hour. Try again a bit later.')
    held = _nl_claim_source(src)
    if held is None:
        # Someone pressed on the same post or entry a moment earlier: these words join their ticket.
        tid, doc = _nl_wait_for(src)
        if tid:
            return _nl_carry_on(tid, doc, src, email, actor, editor, message)
        return _refuse(409, 'This ticket is opening right now. Try again in a moment.')
    n = _nl_claim_number()
    if not n:
        _nl_release(held)
        return _refuse(503, _STORAGE_DOWN)
    tid = f"{NL_PREFIX}{NL_LETTER[src['origin']]}{n}__{src['source']}"
    num = feed._ticket_number(tid)
    now = _now_iso()
    editors = sorted(set((e or '').strip().lower() for e in _deps['editor_emails']() if e))
    parts = sorted(set([src['member'], email] + editors))
    office_opened = src['origin'] != 'feed'
    doc = {'participants': parts, 'topic': src['subject'], 'kind': 'newsletter', 'nl': True,
           'nl_origin': src['origin'], 'ticket_number': num,
           'nl_member': src['member'], 'nl_member_name': src['member_name'],
           'nl_post': src['post_id'], 'nl_entry': src['entry'], 'post_id': src['post_id'],
           'nl_group': src['group'], 'nl_group_name': src['group_name'],
           'created_at': now, 'updated_at': now, 'created_by': email, 'created_by_name': actor,
           'last_body': plain_preview(message)[:120], 'last_from': email}
    if office_opened:
        # TS-NL-R4: the admin or editor who asks holds the ticket: the member reads who has it, it sits in their
        # Mine, and the member's answer reaches them (nl_reply_recipients).
        doc.update({'handler': email, 'handler_name': actor, 'handler_at': now, 'handler_by': email})
    ref = _db().collection(CHATS_COLLECTION).document(tid)
    try:
        ref.create(doc)
    except Exception as e:
        _log(f'[DESK] newsletter ticket {tid} did not open: {e}')
        _nl_release(held)
        return _refuse(503, _STORAGE_DOWN)
    _nl_stamp_sources(src, tid)
    msgs = _db().collection(f'{CHATS_COLLECTION}/{tid}/messages')
    msgs.add({'action': True, 'from': email, 'from_name': actor, 'body': 'opened the ticket', 'created_at': now})
    # The rows that say who holds it and what was asked are part of the opening: on the record and in the
    # header's Last action line, never news of their own (opener, as a group's "started" row), so a new
    # ticket reads two unread like every other kind (its opening row and its words).
    if office_opened:
        feed._ticket_action(tid, email, actor, 'took the ticket', opener=True)
    feed._ticket_action(tid, email, actor, _nl_verb(src), note=src['subject'], opener=True)
    msgs.add({'from': email, 'from_name': actor, 'body': message, 'created_at': _now_iso()})
    snip = quote_snip(message, 80)
    if src['origin'] == 'feed':
        for r in editors:
            if r != email:
                desk_note(r, 'desk', f'{actor} asked the editors about the newsletter in ticket {num}: “{snip}”',
                          tid, actor_name=actor, actor_email=email)
    else:
        desk_note(src['member'], 'desk',
                  f'{actor} opened ticket {num} with you about the newsletter: “{snip}”',
                  tid, actor_name=actor, actor_email=email)
    label = f'{num} "{src["subject"]}"'
    _audit('ticket_opened', label, nl_origin_words({'nl_origin': src['origin'], 'nl_group_name': src['group_name']}),
           target_id=tid)
    if office_opened:
        _audit('ticket_taken', label, f'{actor} handles it', target_id=tid, extra={'to': email, 'from': ''})
    _bump()
    _nl_live(parts)
    return jsonify({'success': True, 'thread': tid, 'number': num, 'existing': False, 'reopened': False})


def _nl_carry_on(tid, doc, src, email, actor, editor, message):
    """A source's ticket already exists: the words carry on in it. Only its
    member and the office write; a member's closed ticket takes no words (they
    ask to reopen it on the ticket, D37) and an editor's words reopen it. The
    words reach whoever a message in the ticket reaches (nl_reply_recipients:
    the member hears the office; the office hears the member through the
    ticket's handler, else every editor on it)."""
    feed = _feed()
    ref = _db().collection(CHATS_COLLECTION).document(tid)
    member = (doc.get('nl_member') or '').lower()
    if email != member and not editor:
        return _refuse(403, 'Only the people on this ticket can write in it.')
    if (doc.get('status') or 'open') == 'closed' and not editor:
        return _refuse(409, 'This ticket is closed. Ask to reopen it from the ticket.', thread=tid,
                       number=feed._ticket_number(tid))
    parts = sorted(set([p for p in (doc.get('participants') or []) if isinstance(p, str)] + [email]))
    patch = {'participants': parts, 'updated_at': _now_iso(),
             'last_body': plain_preview(message)[:120], 'last_from': email}
    if src['entry'] and not doc.get('nl_entry'):
        patch['nl_entry'] = src['entry']
    if src['post_id'] and not doc.get('nl_post'):
        patch['nl_post'] = src['post_id']
        patch['post_id'] = src['post_id']
    ref.set(patch, merge=True)
    _nl_stamp_sources(src, tid)
    reopened = feed.reopen_ticket_if_closed(tid, doc, email, actor, 'a new message')
    _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').add(
        {'from': email, 'from_name': actor, 'body': message, 'created_at': _now_iso()})
    num = feed._ticket_number(tid)
    snip = quote_snip(message, 80)
    doc = dict(doc, participants=parts)
    for r in sorted(nl_reply_recipients(doc, email, parts) - {email}):
        desk_note(r, 'desk', f'{actor} wrote in ticket {num}: “{snip}”', tid, actor_name=actor, actor_email=email)
    _bump()
    _nl_live(parts)
    return jsonify({'success': True, 'thread': tid, 'number': num, 'existing': True, 'reopened': bool(reopened)})


def _suggestion(key):
    try:
        snap = _db().collection(SUGGESTIONS_COLLECTION).document(key[len('sugg__'):]).get()
        return (snap.to_dict() or {}) if snap.exists else None
    except Exception:
        return None


def _welcome(key):
    try:
        snap = _db().collection(ONBOARDING_COLLECTION).document(key[len('welcome__'):]).get()
        return (snap.to_dict() or {}) if snap.exists else None
    except Exception:
        return None


def is_open(key, doc, sugg=None, onb=None):
    """D79-46: whether a ticket is still open work: the desk's _tkIsOpen,
    moved to the server so archive rules and metrics read the same answer.
    A report is open until decided; a suggestion until done or declined; a
    welcome until decided (and while its thread is open); every other ticket
    while its thread is open. `sugg` and `onb` may be handed in by a caller
    that already read them."""
    kind = ticket_kind(key)
    doc = doc or {}
    if kind == 'report':
        return (doc.get('status') or 'open') == 'open'
    closed = (doc.get('status') or 'open') == 'closed'
    if kind == 'suggestion':
        sd = sugg if sugg is not None else _suggestion(key)
        return bool(sd) and (sd.get('status') or 'new') not in ('done', 'declined', 'closed')
    if kind == 'welcome':
        od = onb if onb is not None else _welcome(key)
        # The desk reads a welcome with no record behind it as decided.
        return not closed and bool(od) and (od.get('status') or 'pending') == 'pending'
    if kind == 'gticket':
        # TS-ADM (D78-2956): a group request is work until it is decided, as
        # a welcome is; a request whose group is gone reads its thread.
        gs = group_status(key[len('gticket__'):])
        return not closed and (gs == 'requested' or not gs)
    return not closed


def ticket_parts(key, doc=None):
    """(number, subject, label): D78-130's one way of naming a ticket. A
    report is named by its number and the reason it was filed under."""
    feed = _feed()
    num = feed._ticket_number(key)
    if is_report(key):
        subject = clean_str((doc or {}).get('reason') or 'Report', 120)
        return num, subject, '%s "%s"' % (num, subject)
    label = feed._ticket_label(key, doc or {})
    subject = label[len(num) + 2:-1] if label.startswith(num + ' "') and label.endswith('"') else ''
    return num, subject, label


def ticket_label(key, doc=None):
    return ticket_parts(key, doc)[2]


def requester(key, doc):
    """The person who raised a thread ticket (reports have none here, D79-42:
    the requester notes are for thread tickets only), by the one rule
    (backend/feed.py _ticket_party, TS-MYREQ D78-3047): a suggestion's
    requester is the person who wrote the idea (D78-279), a newsletter
    ticket's is its member (TS-NL), any other's is its opener."""
    if is_report(key):
        return ''
    return _feed()._ticket_party(key, doc or {})


def desk_note(recipient, ntype, text, key, actor_name=None, actor_email=None, link=None):
    """D79-42: a desk notification. A thread ticket's note carries the
    thread (the bell opens the ticket on the desk); a report's carries none,
    because a report is not a conversation; both carry the link desk:<key>
    so the bell and the notifications page can route every desk note the
    same way."""
    _deps['notify'](recipient, ntype, text, thread=(None if is_report(key) else key),
                    link=link or ('desk:' + key), actor_name=actor_name, actor_email=actor_email)


def record_action(key, actor_email, actor_name, text, note=''):
    """D79-43: one action row on a ticket, returning the row's id. A thread
    ticket writes the row into its conversation (feed's ticket_action); a
    report keeps its rows in a `history` array on its own document, with the
    same last-action stamps, so the header's "Last action" line reads the
    same on every kind."""
    _bump()
    if not is_report(key):
        return _deps['ticket_action'](key, actor_email, actor_name, text, note)
    try:
        now = _now_iso()
        entry = {'id': 'h' + secrets.token_hex(6), 'action': True, 'from': actor_email,
                 'from_name': actor_name, 'body': text, 'note': note or '', 'created_at': now}
        ref = ticket_ref(key)
        doc = (ref.get().to_dict() or {})
        hist = [h for h in (doc.get('history') or []) if isinstance(h, dict)][-199:] + [entry]
        ref.set({'history': hist, 'last_action': text[:120], 'last_action_by': actor_name,
                 'last_action_at': now, 'last_action_note': note or '', 'last_action_mid': entry['id'],
                 'updated_at': now}, merge=True)
        return entry['id']
    except Exception as e:
        _log(f'[DESK] report action row failed (non-fatal): {e}')
        return ''


def _remove_action(key, mid):
    """Take one action row back (an answer undone)."""
    if not mid:
        return
    try:
        if is_report(key):
            ref = ticket_ref(key)
            doc = ref.get().to_dict() or {}
            hist = [h for h in (doc.get('history') or []) if isinstance(h, dict) and h.get('id') != mid]
            ref.set({'history': hist}, merge=True)
        else:
            _db().collection(f'{CHATS_COLLECTION}/{key}/messages').document(mid).delete()
    except Exception as e:
        _log(f'[DESK] action row removal failed (non-fatal): {e}')


LAST_FIELDS = ('last_action', 'last_action_by', 'last_action_at', 'last_action_note', 'last_action_mid')


def unarchive(key, doc=None, why='new activity'):
    """D79-46: new activity brings an archived ticket back to the inbox by
    itself (the Front grammar). Called BEFORE the act's own row is written,
    so the ticket's last action stays the person's act. Returns True when
    the ticket came back."""
    try:
        ref = ticket_ref(key)
        if doc is None:
            snap = ref.get()
            doc = (snap.to_dict() or {}) if snap.exists else {}
        if not doc.get('archived_at'):
            return False
        ref.set({'archived_at': '', 'archived_by': '', 'archived_by_name': ''}, merge=True)
        record_action(key, SYSTEM_EMAIL, SYSTEM_NAME, 'moved the ticket back to the inbox because of ' + why)
        return True
    except Exception as e:
        _log(f'[DESK] unarchive failed (non-fatal): {e}')
        return False


def set_archived(key, archived, actor_email, actor_name, system=False):
    """D79-46: archive a ticket or move it back to the inbox. The automatic
    archive passes system=True ("after 30 quiet days")."""
    ref = ticket_ref(key)
    if archived:
        ref.set({'archived_at': _now_iso(), 'archived_by': 'system' if system else actor_email,
                 'archived_by_name': SYSTEM_NAME if system else actor_name}, merge=True)
        if system:
            record_action(key, SYSTEM_EMAIL, SYSTEM_NAME, 'archived the ticket after 30 quiet days')
        else:
            record_action(key, actor_email, actor_name, 'archived the ticket')
    else:
        ref.set({'archived_at': '', 'archived_by': '', 'archived_by_name': ''}, merge=True)
        record_action(key, actor_email, actor_name, 'moved the ticket back to the inbox')


def _need_editor():
    if not _db():
        return _no_db()
    if not _email():
        return _refuse(401, 'Sign in to use the desk.')
    if not _is_editor():
        return _refuse(403, 'Only admins can do that on the desk.')
    return None


def _bad_ticket():
    return _refuse(400, 'That is not a desk ticket.')


# ---------------------------------------------------------------------------
# Archive (D79-46)
# ---------------------------------------------------------------------------

@desk_bp.route('/api/desk/archive', methods=['POST'])
def archive_route():
    """{ticket, archived: true|false, close?: true}. Archive keeps the inbox to
    live work without losing anything: an archived ticket keeps every row,
    stays in search, metrics and My requests, and comes back on new
    activity. An open thread ticket is closed and archived in one act when
    `close` is true; an open suggestion, report or welcome is decided first."""
    guard = _need_editor()
    if guard:
        return guard
    data = json_body()
    key = ticket_key(data.get('ticket'))
    if not key:
        return _bad_ticket()
    archived = data.get('archived')
    if not isinstance(archived, bool):
        return _refuse(400, 'Say whether to archive the ticket or move it back to the inbox.')
    email, actor = _email(), _name()
    ref, doc = load_ticket(key)
    if doc is None and not (key.startswith('sugg__') and _suggestion(key) is not None):
        return _refuse(404, 'That ticket no longer exists.')
    doc = doc or {}
    if not archived:
        if not doc.get('archived_at'):
            return jsonify({'success': True, 'archived': False, 'unchanged': True})
        set_archived(key, False, email, actor)
        _audit('ticket_unarchived', ticket_label(key, doc), target_id=key)
        return jsonify({'success': True, 'archived': False})
    if doc.get('archived_at'):
        return jsonify({'success': True, 'archived': True, 'unchanged': True, 'archived_at': doc.get('archived_at')})
    closed_now = False
    if is_open(key, doc):
        kind = ticket_kind(key)
        if kind in ('suggestion', 'report', 'welcome'):
            return _refuse(409, 'Decide this ticket before you archive it.')
        if data.get('close') is not True:
            return _refuse(409, 'This ticket is still open. Close it and archive it together, or close it first.')
        _feed().set_ticket_status(key, doc, 'closed', email, actor)
        closed_now = True
    # A suggestion decided before anyone discussed it has no thread yet; its
    # archive stamp needs the ownership shell to live on.
    ref, doc = ensure_ticket_doc(key, email)
    if doc is None:
        return _refuse(404, 'That ticket no longer exists.')
    set_archived(key, True, email, actor)
    _audit('ticket_archived', ticket_label(key, doc), 'Closed and archived.' if closed_now else '', target_id=key)
    return jsonify({'success': True, 'archived': True, 'closed': closed_now,
                    'archived_at': (ref.get().to_dict() or {}).get('archived_at', '')})


# ---------------------------------------------------------------------------
# Asking someone to decide (D79-44, TS-06)
# ---------------------------------------------------------------------------

def ask_view(ask, viewer):
    """D79-44: the question as the card shows it to `viewer`, resolved from
    desk_asks on every read so the card never disagrees with the ticket."""
    a = dict(ask or {})
    viewer = (viewer or '').lower()
    pending = a.get('status') == 'pending'
    out = {k: a.get(k, '') for k in (
        'id', 'ticket', 'ticket_kind', 'ticket_number', 'ticket_subject', 'ticket_label',
        'to', 'to_name', 'by', 'by_name', 'question', 'context', 'mode', 'status',
        'answer', 'answer_note', 'answered_at', 'created_at', 'reminded_at', 'reminded_by_name',
        'withdrawn_at', 'withdrawn_by_name')}
    out['remind_count'] = int(a.get('remind_count') or 0)
    out['is_mine_to_answer'] = pending and viewer == (a.get('to') or '').lower()
    out['can_manage'] = pending and _is_editor(viewer) and viewer != (a.get('to') or '').lower()
    out['can_undo'] = False
    if a.get('status') == 'answered' and viewer == (a.get('to') or '').lower():
        at = _parse_iso(a.get('answered_at'))
        out['can_undo'] = bool(at) and at != 'gap' and (_now() - at).total_seconds() <= UNDO_WINDOW_S
    return out


def sync_ask_pending(key):
    """D78-2668 (TS-F2): the ticket itself says whether a question to decide
    is pending on it (`ask_pending`, a boolean on the one ticket document), so
    the requester's side (My requests), which never reads desk_asks, can say
    "Waiting on a decision" without naming anyone. Recounted from the ticket's
    own questions (a bounded read) after every change of a question's state."""
    try:
        pending = False
        for snap in _db().collection(ASKS_COLLECTION).where('ticket', '==', key).stream():
            if (snap.to_dict() or {}).get('status') == 'pending':
                pending = True
                break
        ticket_ref(key).set({'ask_pending': pending}, merge=True)
    except Exception as e:
        _log(f'[DESK] the pending-question flag did not save (non-fatal): {e}')


def _card_moved(ask):
    """RW2-10 (D79-04): a question's card changed state, so the personal
    `chats` stamp of both people in the conversation that holds it moves,
    the way a message in it would move them; the route's path moves only
    the office's shared families (desk, chats_all)."""
    _feed()._live_people([(ask or {}).get('to') or '', (ask or {}).get('by') or ''], 'chats')


def ask_for_message(aid, viewer):
    """D79-44 (TS-B2): the card a message's {ask: {id}} stands for, as
    `viewer` sees it, read from desk_asks on every read of the conversation
    (the way a post card is resolved), so the card can never disagree with
    the ticket. None when the record is gone. TS-ADM-R1: only the person
    asked and an editor read the card (ask_get_route's own wall), so on
    a ticket's row it never reaches the requester or anyone else seated
    there: False for them, and the conversation drops the card and keeps
    the row's line and its note."""
    try:
        _, ask = _load_ask(aid)
    except Exception as e:
        _log(f'[DESK] ask read failed (non-fatal): {e}')
        return None
    if not ask:
        return None
    viewer = (viewer or '').strip().lower()
    if viewer != (ask.get('to') or '').lower() and not _is_editor(viewer):
        return False
    return ask_view(ask, viewer)


def _load_ask(aid):
    if not _re.fullmatch(r'[A-Za-z0-9_-]{1,80}', aid or ''):
        return None, None
    ref = _db().collection(ASKS_COLLECTION).document(aid)
    snap = ref.get()
    if not snap.exists:
        return ref, None
    d = snap.to_dict() or {}
    d['id'] = aid
    return ref, d


def create_ask(key, to, question, context, mode, email, actor):
    """D79-44 / TS-06: ask a leader (anyone on the roster but yourself) to
    decide on a ticket. The ask is its own record (desk_asks), an action row
    on the ticket carrying the question as its note and the card ({ask:
    {id}}, resolved on read; TS-ADM moved it out of the direct thread into
    the ticket, D78-2957), a seat for the person asked on a thread ticket,
    and a desk_ask notification that opens the ticket. Returns (json body, status). The old nudge
    route calls this with mode 'words'."""
    key = ticket_key(key)
    if not key:
        return {'success': False, 'error': 'That is not a desk ticket.'}, 400
    to = (to or '').strip().lower() if isinstance(to, str) else ''
    if not to or not _on_roster(to):
        return {'success': False, 'error': 'Choose who decides.'}, 400
    if to == email:
        return {'success': False, 'error': 'Choose someone other than yourself.'}, 400
    question = (question or '').strip() if isinstance(question, str) else ''
    context = (context or '').strip() if isinstance(context, str) else ''
    if not question:
        return {'success': False, 'error': 'Write your question.'}, 400
    if len(question) > QUESTION_MAX:
        return {'success': False, 'error': 'A question can be %d characters. Shorten it and send it again.' % QUESTION_MAX}, 400
    if len(context) > CONTEXT_MAX:
        return {'success': False, 'error': 'What they should know can be %d characters. Shorten it and send it again.' % CONTEXT_MAX}, 400
    mode = mode if mode in ('approve', 'words') else ('approve' if mode in (None, '') else '')
    if not mode:
        return {'success': False, 'error': 'Choose how they answer.'}, 400
    mod = _feed()._mod
    if mod.check_text(question + ' ' + context):
        return {'success': False, 'error': 'That message breaks the house rules (vulgar or explicit language). Please rephrase.'}, 400
    ref, doc = ensure_ticket_doc(key, email)
    if doc is None:
        return {'success': False, 'error': 'That ticket no longer exists.'}, 404
    to_name = _person_name(to)
    for snap in _db().collection(ASKS_COLLECTION).where('ticket', '==', key).stream():
        od = snap.to_dict() or {}
        if od.get('status') == 'pending' and (od.get('to') or '').lower() == to:
            return {'success': False, 'code': 'ask_pending',
                    'error': '%s already has this question.' % _first(to_name)}, 409
    num, subject, label = ticket_parts(key, doc)
    now = _now_iso()
    ask = {'ticket': key, 'ticket_kind': ticket_kind(key), 'ticket_number': num, 'ticket_subject': subject,
           'ticket_label': label, 'to': to, 'to_name': to_name, 'by': email, 'by_name': actor,
           'question': question, 'context': context, 'mode': mode, 'status': 'pending',
           'answer': '', 'answer_note': '', 'answered_at': '', 'created_at': now,
           'reminded_at': '', 'reminded_by': '', 'reminded_by_name': '', 'remind_count': 0,
           'withdrawn_at': '', 'withdrawn_by': '', 'withdrawn_by_name': '',
           'dm': '', 'dm_mid': '', 'ask_mid': '', 'answer_mid': '', 'prev_last': {}}
    _, aref = _db().collection(ASKS_COLLECTION).add(ask)
    aid = aref.id
    # TS-ADM (D78-2957): the card lives in the TICKET's own conversation,
    # never in Messages: the ticket's "asked ... to decide" row carries it
    # as {ask: {id}}, resolved on every read, and the person asked is seated
    # on a thread ticket so they read and answer it there (My requests, For
    # you to decide). A report's row is a line of its history.
    seated = seat_on_ticket(key, to)
    mid = record_action(key, email, actor, 'asked %s to decide' % to_name, question)
    _attach_card(key, mid, aid)
    aref.set({'ask_mid': mid or '', 'seated_by_ask': bool(seated)}, merge=True)
    sync_ask_pending(key)   # D78-2668
    _deps['notify'](to, 'desk_ask', '%s needs your decision on %s.' % (actor, label),
                    thread=(None if is_report(key) else key), link='ask:' + aid)
    _audit('ticket_ask', label, '%s asked to decide' % to_name, target_id=key, extra={'to': to})
    # RW2-10 (D79-04): the card is a row of a ticket the person asked now
    # sits on, so their own `chats` and `desk_mine` stamps move (and the
    # asker's, for their other devices); the route's path moves only the
    # office's shared families.
    _feed()._live_people([to, email], 'chats', 'desk_mine')
    return {'success': True, 'ask': ask_view(dict(ask, id=aid), email), 'thread': '' if is_report(key) else key}, 200


@desk_bp.route('/api/desk/asks', methods=['POST'])
def ask_create_route():
    """{ticket, to, question, context?, mode: 'approve'|'words'}."""
    guard = _need_editor()
    if guard:
        return guard
    data = json_body()
    body, code = create_ask(data.get('ticket'), data.get('to'), data.get('question'),
                            data.get('context'), data.get('mode'), _email(), _name())
    return jsonify(body), code


@desk_bp.route('/api/desk/asks', methods=['GET'])
def ask_list_route():
    """Editors: the questions, ?status=pending (default) | answered |
    withdrawn | all, optionally ?ticket=<key>. The desk list merges the
    pending ones by ticket key (the Awaiting decision view, the Waiting-on
    property). TS-ADM (D78-2957): ?mine=1, for anyone signed in, lists the
    questions asked of the reader (pending and answered, newest first), so
    My requests holds every ticket waiting on their decision, a report's
    included, whose card is read through the question itself."""
    if request.args.get('mine') == '1':
        if not _db():
            return _no_db()
        me = _email()
        if not me:
            return _refuse(401, 'Sign in to read your questions.')
        mine = []
        for snap in _db().collection(ASKS_COLLECTION).where('to', '==', me).stream():
            d = snap.to_dict() or {}
            if d.get('status') not in ('pending', 'answered'):
                continue
            d['id'] = snap.id
            mine.append(ask_view(d, me))
        mine.sort(key=lambda a: a.get('created_at', ''), reverse=True)
        return jsonify({'success': True, 'asks': mine[:200]})
    guard = _need_editor()
    if guard:
        return guard
    status = _s(request.args.get('status'), 20) or 'pending'
    if status not in ('pending', 'answered', 'withdrawn', 'all'):
        return _refuse(400, 'Ask for pending, answered, withdrawn or all questions.')
    raw_key = request.args.get('ticket')
    key = ticket_key(raw_key) if raw_key else ''
    if raw_key and not key:
        return _bad_ticket()
    if status == 'all' and not key:
        return _refuse(400, 'Name the ticket whose questions you want.')
    col = _db().collection(ASKS_COLLECTION)
    q = col.where('ticket', '==', key) if key else col.where('status', '==', status)
    out = []
    for snap in q.stream():
        d = snap.to_dict() or {}
        if status != 'all' and d.get('status') != status:
            continue
        d['id'] = snap.id
        out.append(ask_view(d, _email()))
    out.sort(key=lambda a: a.get('created_at', ''), reverse=True)
    return jsonify({'success': True, 'asks': out[:500]})


@desk_bp.route('/api/desk/asks/<aid>', methods=['GET'])
def ask_get_route(aid):
    """The question for the person asked, or for an admin."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return _refuse(401, 'Sign in to read this question.')
    _, ask = _load_ask(aid)
    if not ask:
        return _refuse(404, 'That question no longer exists.')
    if email != (ask.get('to') or '').lower() and not _is_editor():
        return _refuse(403, 'That question was asked of someone else.')
    return jsonify({'success': True, 'ask': ask_view(ask, email)})


def _answer_words(choice):
    return {'approve': 'approved', 'decline': 'declined', 'words': 'answered'}[choice]


@desk_bp.route('/api/desk/asks/<aid>/answer', methods=['POST'])
def ask_answer_route(aid):
    """{choice: 'approve'|'decline'|'words', note?}: only the person asked
    answers, only while the question is pending. The answer is written into
    the ticket as an action row (TS-ADM: the leader answers on the ticket's
    own card, from My requests when they are not an editor), the
    ticket comes back to the inbox if it was archived, and the asker and the
    ticket's handler are told."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return _refuse(401, 'Sign in to answer this question.')
    aref, ask = _load_ask(aid)
    if not ask:
        return _refuse(404, 'That question no longer exists.')
    if email != (ask.get('to') or '').lower():
        return _refuse(403, 'Only %s can answer this question.' % (ask.get('to_name') or 'the person asked'))
    if ask.get('status') == 'answered':
        return _refuse(409, 'You already answered this question.')
    if ask.get('status') == 'withdrawn':
        return _refuse(409, 'This question was withdrawn, so it needs no answer.')
    data = json_body()
    choice = _s(data.get('choice'), 20)
    if choice not in ('approve', 'decline', 'words'):
        return _refuse(400, 'Choose approve, decline, or answer in your own words.')
    if ask.get('mode') == 'words' and choice != 'words':
        return _refuse(400, 'This question asks for an answer in your own words.')
    note = data.get('note').strip() if isinstance(data.get('note'), str) else ''
    if len(note) > ANSWER_MAX:
        return _refuse(400, 'An answer can be %d characters. Shorten it and send it again.' % ANSWER_MAX)
    if choice == 'words' and len(note) < 2:
        return _refuse(400, 'Write your answer.')
    if note and _feed()._mod.check_text(note):
        return _refuse(400, 'That message breaks the house rules (vulgar or explicit language). Please rephrase.')
    key = ask.get('ticket') or ''
    tref, doc = load_ticket(key)
    if doc is None:
        return _refuse(404, 'The ticket behind this question no longer exists.')
    actor = _name()
    now = _now_iso()
    if unarchive(key, doc):
        doc = tref.get().to_dict() or {}
    # What the ticket's last action read before this answer, so an Undo
    # puts it back exactly.
    prev_last = {f: doc.get(f, '') for f in LAST_FIELDS}
    words = _answer_words(choice)
    mid = record_action(key, email, actor, '%s the question' % words, note)
    aref.set({'status': 'answered', 'answer': choice, 'answer_note': note, 'answered_at': now,
              'answer_mid': mid or '', 'prev_last': prev_last}, merge=True)
    sync_ask_pending(key)   # D78-2668
    label = ask.get('ticket_label') or ticket_label(key, doc)
    asker = (ask.get('by') or '').lower()
    desk_note(asker, 'desk_answer', '%s %s your question on %s.' % (actor, words, label), key)
    handler = (doc.get('handler') or '').lower()
    if handler and handler != asker:
        desk_note(handler, 'desk_answer', '%s %s the question %s asked on %s.'
                  % (actor, words, ask.get('by_name') or _person_name(asker), label), key)
    _audit('ticket_answered', label, '%s the question' % words.capitalize(), target_id=key)
    _card_moved(ask)   # RW2-10 (D79-04): the asker's open conversation shows the answer
    ask.update({'status': 'answered', 'answer': choice, 'answer_note': note, 'answered_at': now})
    return jsonify({'success': True, 'ask': ask_view(ask, email)})


@desk_bp.route('/api/desk/asks/<aid>/undo', methods=['POST'])
def ask_undo_route(aid):
    """D42's send-undo grammar: within the Undo toast's ten seconds the
    person who answered takes the answer back. The question is pending
    again, and the ticket's row, the notes and the audit row are taken back
    with it, so nothing says a decision was made."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return _refuse(401, 'Sign in to change your answer.')
    aref, ask = _load_ask(aid)
    if not ask:
        return _refuse(404, 'That question no longer exists.')
    if email != (ask.get('to') or '').lower():
        return _refuse(403, 'Only %s can take this answer back.' % (ask.get('to_name') or 'the person asked'))
    if ask.get('status') != 'answered':
        return _refuse(409, 'There is no answer to take back.')
    at = _parse_iso(ask.get('answered_at'))
    if not at or at == 'gap' or (_now() - at).total_seconds() > UNDO_WINDOW_S:
        return _refuse(409, 'It is too late to take this answer back.')
    key = ask.get('ticket') or ''
    _remove_action(key, ask.get('answer_mid'))
    prev = ask.get('prev_last') or {}
    try:
        if prev:
            ticket_ref(key).set({f: prev.get(f, '') for f in LAST_FIELDS}, merge=True)
    except Exception as e:
        _log(f'[DESK] last action restore failed (non-fatal): {e}')
    answered_at = ask.get('answered_at') or ''
    try:
        for n in _db().collection('notifications').where('link', '==', 'desk:' + key).stream():
            nd = n.to_dict() or {}
            if (nd.get('type') == 'desk_answer' and (nd.get('actor_email') or '').lower() == email
                    and (nd.get('created_at') or '') >= answered_at):
                n.reference.delete()
                _feed()._live_note_gone(nd)   # RW2-10 (D79-04): the note's owner sees it leave their bell
    except Exception as e:
        _log(f'[DESK] answer notes removal failed (non-fatal): {e}')
    groups_mod = _deps.get('groups')
    if groups_mod:
        try:
            for ls in _db().collection(groups_mod.GROUP_LOG_COLLECTION).where('target_id', '==', key).stream():
                ld = ls.to_dict() or {}
                if (ld.get('action') == 'ticket_answered' and (ld.get('by') or '').lower() == email
                        and (ld.get('at') or '') >= answered_at):
                    ls.reference.delete()
        except Exception as e:
            _log(f'[DESK] answer audit removal failed (non-fatal): {e}')
    aref.set({'status': 'pending', 'answer': '', 'answer_note': '', 'answered_at': '',
              'answer_mid': '', 'prev_last': {}}, merge=True)
    sync_ask_pending(key)   # D78-2668
    _bump()
    _card_moved(ask)   # RW2-10 (D79-04): the card reads pending again on both seats
    ask.update({'status': 'pending', 'answer': '', 'answer_note': '', 'answered_at': ''})
    return jsonify({'success': True, 'ask': ask_view(ask, email)})


@desk_bp.route('/api/desk/asks/<aid>/remind', methods=['POST'])
def ask_remind_route(aid):
    """The asker or any admin reminds the leader, at most once every twelve
    hours."""
    guard = _need_editor()
    if guard:
        return guard
    aref, ask = _load_ask(aid)
    if not ask:
        return _refuse(404, 'That question no longer exists.')
    if ask.get('status') != 'pending':
        return _refuse(409, 'This question was already answered.' if ask.get('status') == 'answered'
                       else 'This question was withdrawn.')
    email, actor = _email(), _name()
    last = _parse_iso(ask.get('reminded_at'))
    if last and last != 'gap' and (_now() - last) < timedelta(hours=ASK_REMIND_EVERY_H):
        who = 'You' if (ask.get('reminded_by') or '').lower() == email else (ask.get('reminded_by_name') or 'An admin')
        return _refuse(409, '%s reminded %s %s.' % (who, _first(ask.get('to_name')), ago_words(last)))
    key = ask.get('ticket') or ''
    label = ask.get('ticket_label') or ticket_label(key)
    aref.set({'reminded_at': _now_iso(), 'reminded_by': email, 'reminded_by_name': actor,
              'remind_count': int(ask.get('remind_count') or 0) + 1}, merge=True)
    record_action(key, email, actor, 'reminded %s about the question' % ask.get('to_name'), ask.get('question') or '')
    _deps['notify'](ask.get('to'), 'desk_ask',
                    '%s is still waiting on your decision on %s.' % (actor, label),
                    thread=(None if is_report(key) else key), link='ask:' + aid)
    _audit('ticket_ask_reminded', label, '%s reminded' % (ask.get('to_name') or ''), target_id=key)
    _card_moved(ask)   # RW2-10 (D79-04): the card's Remind cools down on every seat
    return jsonify({'success': True})


@desk_bp.route('/api/desk/asks/<aid>/withdraw', methods=['POST'])
def ask_withdraw_route(aid):
    """The asker or any admin withdraws a pending question; the card says so."""
    guard = _need_editor()
    if guard:
        return guard
    aref, ask = _load_ask(aid)
    if not ask:
        return _refuse(404, 'That question no longer exists.')
    if ask.get('status') == 'withdrawn':
        return jsonify({'success': True, 'unchanged': True})
    if ask.get('status') != 'pending':
        return _refuse(409, 'This question was already answered.')
    email, actor = _email(), _name()
    key = ask.get('ticket') or ''
    aref.set({'status': 'withdrawn', 'withdrawn_at': _now_iso(), 'withdrawn_by': email,
              'withdrawn_by_name': actor}, merge=True)
    sync_ask_pending(key)   # D78-2668
    record_action(key, email, actor, 'withdrew the question to %s' % ask.get('to_name'), ask.get('question') or '')
    unseat_after_ask(ask, aid, email, actor)   # TS-ADM-R2: the seat the question gave ends with it
    _audit('ticket_ask_withdrawn', ask.get('ticket_label') or ticket_label(key),
           'Question to %s withdrawn' % (ask.get('to_name') or ''), target_id=key)
    _card_moved(ask)   # RW2-10 (D79-04): the leader's card reads Withdrawn without a reload
    return jsonify({'success': True})


# ---------------------------------------------------------------------------
# Reminders (D79-46)
# ---------------------------------------------------------------------------

def _reminder_row(snap_id, r):
    d = dict(r)
    d['id'] = snap_id
    due = _parse_iso(d.get('due_at'))
    if due and due != 'gap':
        d['due_label'] = when_words(due)
    return d


@desk_bp.route('/api/desk/reminders', methods=['GET'])
def reminders_list_route():
    """Editors: ?pending=1 (default) lists every reminder still to go off,
    each with `mine` (set by me or for me) and its time in words;
    ?pending=0&ticket=<key> lists one ticket's reminders, fired and
    cancelled included. Due reminders fire before the list is read, so the
    list is never behind the clock."""
    guard = _need_editor()
    if guard:
        return guard
    fire_due_reminders(force=True)
    pending = (request.args.get('pending') or '1') != '0'
    raw_key = request.args.get('ticket')
    key = ticket_key(raw_key) if raw_key else ''
    if raw_key and not key:
        return _bad_ticket()
    if not pending and not key:
        return _refuse(400, 'Name the ticket whose reminders you want.')
    col = _db().collection(REMINDERS_COLLECTION)
    q = col.where('due_at', '>', '') if pending else col.where('ticket', '==', key)
    me = _email()
    out = []
    for snap in q.stream():
        r = snap.to_dict() or {}
        if key and r.get('ticket') != key:
            continue
        row = _reminder_row(snap.id, r)
        row['mine'] = me in ((r.get('for') or '').lower(), (r.get('by') or '').lower())
        out.append(row)
    out.sort(key=lambda r: r.get('due_at') or r.get('created_at') or '')
    return jsonify({'success': True, 'reminders': out[:500]})


@desk_bp.route('/api/desk/reminders', methods=['POST'])
def reminders_set_route():
    """{ticket, due_at, for?, note?}: a reminder on a ticket in any state,
    archived included, for yourself or another admin. A second reminder for
    the same person on the same ticket replaces the first (the Change door)."""
    guard = _need_editor()
    if guard:
        return guard
    data = json_body()
    key = ticket_key(data.get('ticket'))
    if not key:
        return _bad_ticket()
    email, actor = _email(), _name()
    who = (_s(data.get('for'), 200) or email).lower()
    if not _is_editor(who):
        return _refuse(400, 'Reminders are for admins. Pick an admin.')
    due = _parse_iso(data.get('due_at'))
    if due == 'gap':
        return _refuse(400, 'That time does not exist that night, because the clocks jump from 2:00 to 3:00 AM. Pick another time.')
    if not due:
        return _refuse(400, 'Pick a day and a time for the reminder.')
    now = _now()
    if due <= now:
        return _refuse(400, 'Pick a time in the future.')
    if due > now + timedelta(days=REMINDER_MAX_DAYS):
        return _refuse(400, 'Pick a time within the next year.')
    note = data.get('note').strip() if isinstance(data.get('note'), str) else ''
    if len(note) > REMINDER_NOTE_MAX:
        return _refuse(400, 'A reminder note can be %d characters. Shorten it and try again.' % REMINDER_NOTE_MAX)
    if note and _feed()._mod.check_text(note):
        return _refuse(400, 'That note breaks the house rules (vulgar or explicit language). Please rephrase.')
    ref, doc = ensure_ticket_doc(key, email)
    if doc is None:
        return _refuse(404, 'That ticket no longer exists.')
    due = due.replace(microsecond=0)
    words = when_words(due, now)
    col = _db().collection(REMINDERS_COLLECTION)
    replaced = []
    for snap in col.where('ticket', '==', key).stream():
        r = snap.to_dict() or {}
        if r.get('due_at') and (r.get('for') or '').lower() == who:
            col.document(snap.id).set({'due_at': '', 'cancelled_at': _now_iso(), 'cancelled_by': email,
                                       'replaced': True}, merge=True)
            replaced.append(snap.id)
    for_name = _person_name(who)
    rem = {'ticket': key, 'for': who, 'for_name': for_name, 'by': email, 'by_name': actor,
           'due_at': due.isoformat(), 'due_label': words, 'note': note, 'created_at': _now_iso(),
           'fired_at': '', 'cancelled_at': '', 'cancelled_by': ''}
    _, rref = col.add(rem)
    whom = '' if who == email else ' for %s' % for_name
    if replaced:
        record_action(key, email, actor, 'changed the reminder%s to %s' % (whom, words), note)
    else:
        record_action(key, email, actor, 'set a reminder%s for %s' % (whom, words), note)
    label = ticket_label(key, doc)
    if who != email:
        desk_note(who, 'desk', '%s set you a reminder on %s for %s.' % (actor, label, words), key)
    _audit('ticket_reminder_set', label, 'For %s, %s' % (for_name, words), target_id=key, extra={'for': who})
    return jsonify({'success': True, 'reminder': _reminder_row(rref.id, rem), 'replaced': bool(replaced)})


@desk_bp.route('/api/desk/reminders/<rid>', methods=['DELETE'])
def reminders_cancel_route(rid):
    """The setter, the person it is for, or any admin cancels a reminder
    that has not gone off."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return _refuse(401, 'Sign in to change a reminder.')
    if not _re.fullmatch(r'[A-Za-z0-9_-]{1,80}', rid or ''):
        return _refuse(400, _BAD_ID)
    ref = _db().collection(REMINDERS_COLLECTION).document(rid)
    snap = ref.get()
    if not snap.exists:
        return _refuse(404, 'That reminder no longer exists.')
    r = snap.to_dict() or {}
    if email not in ((r.get('by') or '').lower(), (r.get('for') or '').lower()) and not _is_editor():
        return _refuse(403, 'Only admins can change reminders on the desk.')
    if not r.get('due_at'):
        return _refuse(409, 'That reminder already went off.' if r.get('fired_at') else 'That reminder was already cancelled.')
    due = _parse_iso(r.get('due_at'))
    words = when_words(due) if due and due != 'gap' else (r.get('due_label') or '')
    ref.set({'due_at': '', 'cancelled_at': _now_iso(), 'cancelled_by': email}, merge=True)
    key = r.get('ticket') or ''
    who = (r.get('for') or '').lower()
    whom = '' if who == email else ' for %s' % (r.get('for_name') or who)
    record_action(key, email, _name(), 'cancelled the reminder%s for %s' % (whom, words))
    _audit('ticket_reminder_cancelled', ticket_label(key), 'For %s, %s' % (r.get('for_name') or who, words), target_id=key)
    return jsonify({'success': True})


def _claim(rid):
    """At most once, across requests and processes: whoever creates the
    claim marker fires the reminder. A marker left by a process that died
    mid-fire is cleared after CLAIM_STALE_S so the next round can fire it."""
    mref = _db().collection(META_COLLECTION).document('desk-remind-' + rid)
    try:
        mref.create({'at': _now_iso()})
        return mref
    except Exception as e:
        try:
            msnap = mref.get()
            if not msnap.exists:
                # Not a claim held elsewhere: the store refused the write.
                _log(f'[DESK] reminder {rid} could not be claimed (non-fatal, retried next round): {e}')
                return None
            at = _parse_iso((msnap.to_dict() or {}).get('at'))
            if at and at != 'gap' and (_now() - at).total_seconds() > CLAIM_STALE_S:
                mref.delete()
        except Exception:
            pass
        return None


def _fire_one(rid):
    mref = _claim(rid)
    if not mref:
        return False
    try:
        rref = _db().collection(REMINDERS_COLLECTION).document(rid)
        snap = rref.get()
        r = (snap.to_dict() or {}) if snap.exists else {}
        due = _parse_iso(r.get('due_at'))
        # Re-read under the claim: a poll that listed this reminder before
        # another one fired it finds it spent here and does nothing.
        if not due or due == 'gap' or due > _now():
            return False
        key = r.get('ticket') or ''
        now = _now_iso()
        rref.set({'due_at': '', 'fired_at': now}, merge=True)
        _, doc = load_ticket(key) if ticket_key(key) else (None, None)
        if doc is None:
            return True   # the ticket is gone: the reminder is spent, with nothing to point at
        unarchive(key, doc)
        who = (r.get('for') or '').lower()
        note = r.get('note') or ''
        record_action(key, SYSTEM_EMAIL, SYSTEM_NAME,
                      'reminded %s about this ticket' % (r.get('for_name') or _person_name(who)), note)
        text = 'Reminder: %s.' % ticket_label(key, doc) + ((' ' + close_sentence(note)) if note else '')
        desk_note(who, 'desk_reminder', text, key, actor_name=SYSTEM_NAME, actor_email=SYSTEM_EMAIL)
        return True
    finally:
        try:
            mref.delete()
        except Exception:
            pass


def fire_due_reminders(force=False):
    """D79-46: reminders go off lazily, on the notifications beat everyone
    polls every 15 seconds, at most once every FIRE_EVERY_S per process
    (force=True for the reminders list itself). Each due reminder notifies
    its person, brings an archived ticket back to the inbox, writes the
    BriteSide row that lifts the ticket to the top of Latest activity, and
    is spent. Returns how many fired; never raises."""
    if not _db():
        return 0
    with _FIRE_LOCK:
        now_s = _time.time()
        if not force and now_s - _FIRE_AT['t'] < FIRE_EVERY_S:
            return 0
        _FIRE_AT['t'] = now_s
    fired = 0
    try:
        now = _now()
        due_ids = []
        for snap in _db().collection(REMINDERS_COLLECTION).where('due_at', '>', '').stream():
            due = _parse_iso((snap.to_dict() or {}).get('due_at'))
            if due and due != 'gap' and due <= now:
                due_ids.append(snap.id)
        for rid in due_ids:
            try:
                if _fire_one(rid):
                    fired += 1
            except Exception as e:
                _log(f'[DESK] reminder {rid} did not fire (non-fatal): {e}')
    except Exception as e:
        _log(f'[DESK] reminder sweep failed (non-fatal): {e}')
    return fired


# ---------------------------------------------------------------------------
# The automatic archive (D79-46, TS-B2)
# ---------------------------------------------------------------------------

AUTO_ARCHIVE_DAYS = 30      # a decided ticket this quiet archives itself on the office's list read
AUTO_RECHECK_S = 3600       # a quiet ticket that proved still open is looked at again after this long
_AUTO_SEEN = {}             # key -> time.time() of the last look (per process)

# What a list answer learns back from the store once a ticket archived itself.
ARCHIVE_PATCH_FIELDS = ('archived_at', 'archived_by', 'archived_by_name', 'updated_at') + LAST_FIELDS

# The stamps a ticket's last activity is read from (its own document, and
# the suggestion or welcome record beside it).
ACTIVITY_FIELDS = ('updated_at', 'last_action_at', 'closed_at', 'status_at', 'status_updated_at',
                   'resolved_at', 'decided_at', 'created_at')


def touch():
    """D79-46 (TS-B2): a desk write outside this module (a reply, a row, a
    decision in feed.py or app.py) moves the desk's numbers, so the metrics
    cache is dropped on the next read."""
    _bump()


def _activity_at(doc, extra=()):
    """The ticket's last activity as an aware datetime: the newest of its
    stamps (and of the records handed in beside it), or None."""
    best = None
    for src in (doc,) + tuple(extra):
        for k in ACTIVITY_FIELDS:
            dt = _parse_iso((src or {}).get(k))
            if dt and dt != 'gap' and (best is None or dt > best):
                best = dt
    return best


def auto_archive(rows):
    """D79-46 (TS-B2): the automatic archive, run on the office's own list
    reads and bounded to the rows those reads already hold: `rows` is
    [(key, doc)] (thread tickets from GET /api/feed/chats, reports from
    GET /api/feed/reports). A ticket that is not open work (a closed thread
    ticket, a decided report, a done or declined suggestion, a decided
    welcome), is not archived, and whose last activity is more than
    AUTO_ARCHIVE_DAYS old archives itself: archived_by 'system' and the
    BriteSide row `archived the ticket after 30 quiet days`. The doc handed
    in is updated in place, so the answer already shows it archived. A
    quiet ticket that turns out to be still open is looked at again after
    AUTO_RECHECK_S, so a stale "noted" suggestion costs no read per beat.
    Returns the keys archived. Never raises."""
    archived = []
    try:
        now = _now()
        now_s = _time.time()
        cutoff = now - timedelta(days=AUTO_ARCHIVE_DAYS)
        for raw_key, doc in rows:
            key = ticket_key(raw_key)
            if not key or not isinstance(doc, dict) or doc.get('archived_at'):
                continue
            at = _activity_at(doc)
            if at is None or at >= cutoff:
                continue
            if now_s - _AUTO_SEEN.get(key, 0) < AUTO_RECHECK_S:
                continue
            _AUTO_SEEN[key] = now_s
            kind = ticket_kind(key)
            sugg = onb = None
            if kind == 'suggestion':
                sugg = _suggestion(key)
                if sugg is None:
                    continue   # a shell without its idea is not a ticket
            elif kind == 'welcome':
                onb = _welcome(key)
            if is_open(key, doc, sugg=sugg, onb=onb):
                continue
            at = _activity_at(doc, [x for x in (sugg, onb) if x])
            if at is None or at >= cutoff:
                continue
            was_at = doc.get('updated_at') or ''
            set_archived(key, True, SYSTEM_EMAIL, SYSTEM_NAME, system=True)
            if was_at:
                # D78-2427 (TS-B2): archiving a quiet ticket is not activity:
                # the row engine's updated_at bump is taken back, so the
                # ticket keeps its place in Latest activity instead of
                # rising to the top as "just now" the moment the office looks.
                ticket_ref(key).set({'updated_at': was_at}, merge=True)
            fresh = ticket_ref(key).get().to_dict() or {}
            doc.update({k: fresh.get(k, '') for k in ARCHIVE_PATCH_FIELDS})
            if 'history' in fresh:
                doc['history'] = fresh['history']   # a report's row lives in its history
            archived.append(key)
            _AUTO_SEEN.pop(key, None)
    except Exception as e:
        _log(f'[DESK] automatic archive failed (non-fatal): {e}')
    return archived


def auto_archive_suggestions(suggs):
    """D79-46 (TS-B2): the same rule for the suggestion-box entries that
    have no discussion thread yet (GET /api/suggestions, editors): a done or
    declined idea quiet for AUTO_ARCHIVE_DAYS grows its shell thread with
    nobody in it (ensure_ticket_doc as BriteSide) and archives itself; the
    entry handed in learns its `thread`, so the desk pairs the two at once.
    An entry with a thread is judged by the chats read. Returns the keys
    archived. Never raises."""
    archived = []
    try:
        now = _now()
        now_s = _time.time()
        cutoff = now - timedelta(days=AUTO_ARCHIVE_DAYS)
        for sd in suggs:
            if not isinstance(sd, dict) or sd.get('thread') or not sd.get('id'):
                continue
            if (sd.get('status') or 'new') not in ('done', 'declined', 'closed'):
                continue
            at = _activity_at(sd)
            if at is None or at >= cutoff:
                continue
            key = 'sugg__' + str(sd['id'])
            if now_s - _AUTO_SEEN.get(key, 0) < AUTO_RECHECK_S:
                continue
            _AUTO_SEEN[key] = now_s
            ref, doc = ensure_ticket_doc(key, SYSTEM_EMAIL)
            if doc is None or doc.get('archived_at'):
                continue
            set_archived(key, True, SYSTEM_EMAIL, SYSTEM_NAME, system=True)
            # D78-2427 (TS-B2): the shell sorts by the idea's own last activity,
            # never by the moment the office happened to look.
            ref.set({'updated_at': at.isoformat()}, merge=True)
            sd['thread'] = key
            archived.append(key)
            _AUTO_SEEN.pop(key, None)
    except Exception as e:
        _log(f'[DESK] automatic archive of suggestions failed (non-fatal): {e}')
    return archived


# ---------------------------------------------------------------------------
# Metrics (D79-46, TS-B2): GET /api/desk/metrics
# ---------------------------------------------------------------------------

METRICS_CACHE_S = 60
METRICS_PERIODS = ('30', '90', 'year')
_METRICS = {}      # period -> {'v': VERSION when computed, 'at': time, 'payload': dict}
_METRICS_LOCK = threading.Lock()

# The audit trail actions the Admins table counts as "closed or decided",
# each by the admin who wrote the row: a thread ticket closed, a report
# decided (three ways), a welcome decided, a group request decided (the
# group's own `approved` / `declined` rows). A suggestion's decisions are
# read from its own history (D37-04), which is its trail.
DECISION_ACTIONS = ('ticket_closed', 'report_dismissed', 'report_actioned', 'report_post_deleted', 'report_comment_deleted',   # CM-1 (D78-2743)
                    'welcome_approved', 'welcome_declined', 'approved', 'declined')


def _median(values):
    vals = sorted(v for v in values if isinstance(v, (int, float)))
    if not vals:
        return None
    n = len(vals)
    mid = n // 2
    return vals[mid] if n % 2 else (vals[mid - 1] + vals[mid]) / 2.0


def _since(period, now):
    """The period's first moment: midnight on January 1 for `year`, else
    `period` days back."""
    if period == 'year':
        return now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    return (now - timedelta(days=int(period))).replace(microsecond=0)


def _seconds_between(start, end):
    a, b = _parse_iso(start), _parse_iso(end)
    if not a or not b or a == 'gap' or b == 'gap':
        return None
    return max(0, int((b - a).total_seconds()))


def _backfill_first_reply(key, doc):
    """D79-46 (TS-B2): a ticket from before the stamp learns its first office
    reply once, from its own messages (the first delivered message by an
    office voice, feed._office_voice_of), or is marked `first_reply_checked`
    so its messages are never read again; a later reply is stamped by the
    send itself. Never raises."""
    try:
        feed = _feed()
        first = None
        for m in _db().collection('%s/%s/messages' % (CHATS_COLLECTION, key)).order_by('created_at').stream():
            d = m.to_dict() or {}
            if d.get('action') or (d.get('deliver_at') and not d.get('delivered')):
                continue
            who = (d.get('from') or '').lower()
            if who and feed._office_voice_of(key, doc, who):
                first = (d.get('created_at') or '', who)
                break
        patch = {'first_reply_checked': True}
        if first and first[0]:
            patch.update({'first_reply_at': first[0], 'first_reply_by': first[1]})
        ticket_ref(key).set(patch, merge=True)
        doc.update(patch)
    except Exception as e:
        _log(f'[DESK] first reply backfill failed (non-fatal): {e}')


def _ticket_facts(key, kind, doc, sugg, onb):
    """One ticket as the metrics count it: when it opened, when it last
    closed or was decided (the kind's own stamp when `closed_at` was never
    written), whether it is open now (is_open), its handler, who raised it,
    and its first office reply."""
    feed = _feed()
    created = doc.get('created_at') or ''
    closed = doc.get('closed_at') or ''
    requester = ''
    if kind == 'suggestion':
        sd = sugg or {}
        created = sd.get('created_at') or created
        if not closed and (sd.get('status') or 'new') in ('done', 'declined', 'closed'):
            closed = sd.get('closed_at') or sd.get('status_updated_at') or ''
        requester = feed._ticket_party(key, doc, sugg=sd)   # TS-MYREQ: the one rule, the idea's author
    elif kind == 'welcome':
        if not closed and (onb or {}).get('decided_at'):
            closed = onb.get('decided_at') or ''
        requester = feed._ticket_opener(key, doc)
    elif kind == 'report':
        if not closed and (doc.get('status') or 'open') != 'open':
            closed = doc.get('resolved_at') or ''
        if (doc.get('source') or 'user') == 'user':
            requester = (doc.get('reporter') or '').strip().lower()
    else:
        if not closed and (doc.get('status') or 'open') == 'closed':
            closed = doc.get('status_at') or ''
        requester = feed._ticket_party(key, doc)   # TS-NL: a newsletter ticket's member
    first = doc.get('first_reply_at') or ''
    return {'key': key, 'kind': kind, 'created': created, 'closed': closed,
            'open': bool(is_open(key, doc, sugg=sugg, onb=onb)),
            'handler': (doc.get('handler') or '').strip().lower(),
            'requester': requester,
            'first_by': (doc.get('first_reply_by') or '').strip().lower(),
            'first_s': _seconds_between(created, first) if first else None,
            'close_s': _seconds_between(created, closed) if closed else None,
            'archived': bool(doc.get('archived_at'))}


def _compute_metrics(period):
    """The whole desk counted once: every thread ticket (chats), every
    suggestion entry (its thread's state when it has one) and every report,
    with the audit trail's rows since the period began."""
    now = _now()
    since = _since(period, now)
    editors = sorted(set((e or '').strip().lower() for e in _deps['editor_emails']() if e))
    roster = {(e.get('email') or '').strip().lower(): e for e in _deps['list_employees']()}

    def name_of(em):
        return (roster.get(em) or {}).get('name') or em

    def in_period(stamp):
        dt = _parse_iso(stamp)
        return bool(dt) and dt != 'gap' and dt >= since

    suggs = {s.id: (s.to_dict() or {}) for s in _db().collection(SUGGESTIONS_COLLECTION).stream()}
    onbs = {s.id: (s.to_dict() or {}) for s in _db().collection(ONBOARDING_COLLECTION).stream()}
    tickets = []
    seen_sugg = set()
    for snap in _db().collection(CHATS_COLLECTION).stream():
        tid = snap.id
        kind = ticket_kind(tid) if ticket_key(tid) else ''
        if not kind or kind == 'report':
            continue
        doc = snap.to_dict() or {}
        sugg = onb = None
        if kind == 'suggestion':
            sugg = suggs.get(tid[len('sugg__'):])
            if sugg is None:
                continue   # a shell whose idea is gone is not a ticket
            seen_sugg.add(tid[len('sugg__'):])
        elif kind == 'welcome':
            onb = onbs.get(tid[len('welcome__'):])
        if not doc.get('first_reply_at') and not doc.get('first_reply_checked'):
            _backfill_first_reply(tid, doc)
        tickets.append(_ticket_facts(tid, kind, doc, sugg, onb))
    for sid, sd in suggs.items():
        if sid not in seen_sugg:
            tickets.append(_ticket_facts('sugg__' + sid, 'suggestion', {}, sd, None))
    for snap in _db().collection(REPORTS_COLLECTION).stream():
        tickets.append(_ticket_facts('report__' + snap.id, 'report', snap.to_dict() or {}, None, None))

    opened = [t for t in tickets if in_period(t['created'])]
    closed = [t for t in tickets if t['closed'] and in_period(t['closed'])]
    open_now = [t for t in tickets if t['open']]
    summary = {
        'opened': len(opened), 'closed': len(closed), 'open_now': len(open_now),
        'unassigned_now': sum(1 for t in open_now if not t['handler']),
        'median_first_reply_s': _median([t['first_s'] for t in opened if t['first_s'] is not None]),
        'median_time_to_close_s': _median([t['close_s'] for t in closed if t['close_s'] is not None]),
    }

    # The Admins table: what each admin holds now, and what the audit trail
    # says they did since the period began (one bounded range read).
    per = {e: {'email': e, 'name': name_of(e), 'handling_now': 0, 'took': 0, 'handed_on': 0,
               'received': 0, 'closed': 0, 'replies': 0, 'asks': 0, '_first': []} for e in editors}
    for t in open_now:
        if t['handler'] in per:
            per[t['handler']]['handling_now'] += 1
    groups_mod = _deps.get('groups')
    if groups_mod:
        for snap in _db().collection(groups_mod.GROUP_LOG_COLLECTION).where('at', '>=', since.isoformat()).stream():
            d = snap.to_dict() or {}
            if not in_period(d.get('at')):
                continue
            by = (d.get('by') or '').strip().lower()
            act = d.get('action') or ''
            if act == 'ticket_taken' and by in per:
                per[by]['took'] += 1
            elif act == 'ticket_assigned':
                if by in per:
                    per[by]['handed_on'] += 1
                to = (d.get('to') or '').strip().lower()
                if to in per:
                    per[to]['received'] += 1
            elif act in DECISION_ACTIONS and by in per:
                per[by]['closed'] += 1
            elif act == 'ticket_reply' and by in per:
                per[by]['replies'] += 1
            elif act == 'ticket_ask' and by in per:
                per[by]['asks'] += 1
    for sd in suggs.values():
        for h in (sd.get('history') or []):
            if (isinstance(h, dict) and h.get('status') in ('done', 'declined') and in_period(h.get('at'))
                    and (h.get('by') or '').strip().lower() in per):
                per[(h.get('by') or '').strip().lower()]['closed'] += 1
    for t in opened:
        if t['first_s'] is not None and t['first_by'] in per:
            per[t['first_by']]['_first'].append(t['first_s'])
    admins = []
    for a in sorted(per.values(), key=lambda a: (-a['handling_now'], a['name'].lower())):
        a['median_first_reply_s'] = _median(a.pop('_first'))
        admins.append(a)

    # Who raises tickets: by the person who opened them.
    people = {}
    for t in tickets:
        em = t['requester']
        if not em:
            continue
        p = people.setdefault(em, {'email': em, 'name': name_of(em), 'opened': 0, 'open_now': 0,
                                   'last_opened': '', '_kinds': {}})
        if in_period(t['created']):
            p['opened'] += 1
            p['_kinds'][t['kind']] = p['_kinds'].get(t['kind'], 0) + 1
        if t['open']:
            p['open_now'] += 1
        if (t['created'] or '') > p['last_opened']:
            p['last_opened'] = t['created'] or ''
    rows = []
    for p in sorted(people.values(), key=lambda p: (-p['opened'], -p['open_now'], p['name'].lower())):
        if not p['opened'] and not p['open_now']:
            continue
        kinds = p.pop('_kinds')
        p['most_often'] = max(kinds.items(), key=lambda kv: (kv[1], kv[0]))[0] if kinds else ''
        rows.append(p)

    # By kind: the tickets opened or closed in the period, each once, open
    # now against closed or decided.
    by_kind = {}
    for t in tickets:
        if not (in_period(t['created']) or (t['closed'] and in_period(t['closed']))):
            continue
        k = by_kind.setdefault(t['kind'], {'kind': t['kind'], 'open': 0, 'closed': 0, 'total': 0})
        k['open' if t['open'] else 'closed'] += 1
        k['total'] += 1
    order = ('dispute', 'suggestion', 'feedback', 'gticket', 'welcome', 'report', 'newsletter')   # TS-NL
    kinds = sorted(by_kind.values(), key=lambda k: order.index(k['kind']) if k['kind'] in order else 99)

    return {'success': True, 'period': period, 'since': since.isoformat(), 'as_of': _now_iso(),
            'summary': summary, 'admins': admins, 'people': rows, 'kinds': kinds,
            'tickets_total': len(tickets), 'empty': not opened and not closed, 'cached': False}


@desk_bp.route('/api/desk/metrics', methods=['GET'])
def metrics_route():
    """D79-46 (TS-B2): the Team desk's numbers for the Metrics page (the
    spec's 4.10). ?period=30 (default) | 90 | year. Opened by created_at in
    the period; closed or decided by closed_at (or the kind's own decision
    stamp) in the period; open now by is_open; first reply = first_reply_at
    minus created_at; time to close = closed_at minus created_at; the
    Admins table's took, handed on, received, closed or decided, replies and
    questions asked come from the audit trail. Cached METRICS_CACHE_S
    seconds per period in this process and dropped by any desk write
    (VERSION). Durations are seconds, None when there are none yet."""
    guard = _need_editor()
    if guard:
        return guard
    period = _s(request.args.get('period'), 8) or '30'
    if period not in METRICS_PERIODS:
        return _refuse(400, 'Ask for the last 30 days, 90 days or this year.')
    with _METRICS_LOCK:
        c = _METRICS.get(period)
        if c and c['v'] == VERSION['n'] and _time.time() - c['at'] < METRICS_CACHE_S:
            return jsonify(dict(c['payload'], cached=True))
    version = VERSION['n']   # a write during the count makes it stale at once
    try:
        payload = _compute_metrics(period)
    except Exception as e:
        _log(f'[DESK] metrics failed: {e}')
        return _refuse(500, 'Something went wrong on our side. The team has the details.')
    with _METRICS_LOCK:
        _METRICS[period] = {'v': version, 'at': _time.time(), 'payload': payload}
    return jsonify(payload)
