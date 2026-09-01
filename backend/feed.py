"""
The BriteSide Feed - internal social feed blueprint.

Posts (quick + rich), reactions, flat comments, the role-filtered team
directory, and the birthday/anniversary auto-seeder. Registered from app.py
via register_feed(app, deps) so this module never imports app.py (no circular
imports; app.py stays the composition root).

Data model (Firestore):
  posts/{auto-id}:
    author_email, author_name        denormalized at post time
    kind: 'quick' | 'rich'           derived server-side (title/media/link => rich)
    title, body                      title only meaningful for rich posts
    media: [url, ...]                public GCS URLs from /api/upload-media
    link_card: {url,title,description,image} | None
    category: team_update | shout_out | fun_media | question | birthday | anniversary
    reactions: {name: [email, ...]}  names from ALLOWED_REACTIONS
    comment_count: int
    queue_ref: {collection, id}|None dual-write pointer into a builder queue
    auto_key: str|None               'birthday-{email}-{yyyy}' idempotency key
    created_at, updated_at           ISO strings (America/Chicago, matches app)
  posts/{id}/comments/{auto-id}:
    author_email, author_name, body, created_at
  feed_meta/seed-YYYY-MM-DD:         one marker per day so the lazy seeder
                                     runs exactly once (create() is atomic)

Dual-write: posts made with a newsletter-relevant chip also land in the
existing builder queue collections with source='feed' + post_id, so the
builder pickers see them with zero builder changes and "share of issue
sourced from the feed" stays measurable forever.
"""

import os

from flask import Blueprint, request, jsonify

try:
    from google.cloud import firestore
    from google.api_core import exceptions as gcloud_exceptions
except ImportError:  # pragma: no cover - firestore is in requirements
    firestore = None
    gcloud_exceptions = None

from backend import devstore

# DEV_AUTH_MODE only: an in-memory Firestore stand-in so the whole social
# layer works locally with zero credentials. Never active in production.
_DEV_MODE = os.environ.get('DEV_AUTH_MODE', '').lower() == 'true'
# In dev, app.py injects one persistent MemDB for the WHOLE app (employees,
# submissions, feed, notifications) so there is exactly one source of truth.

# Sentinel/exception source: the real firestore module when installed,
# otherwise the dev store's compatible stand-ins.
_fx = firestore if firestore is not None else devstore
_ALREADY_EXISTS = tuple(x for x in (
    getattr(gcloud_exceptions, 'AlreadyExists', None), devstore.AlreadyExists) if x)


feed_bp = Blueprint('feed', __name__)

# Filled by register_feed(); handlers read their app.py collaborators here.
_deps = {}

POSTS_COLLECTION = 'posts'
COMMENTS_SUBCOLLECTION = 'comments'
FEED_META_COLLECTION = 'feed_meta'
NOTIFICATIONS_COLLECTION = 'notifications'

# Reaction names are stable keys; the frontend maps them to emoji.
# 'sparkle' and 'wow' were added 2026-08 (feedback: more reaction choices) —
# additions are backward-compatible because reactions are stored per-key.
ALLOWED_REACTIONS = ('heart', 'celebrate', 'clap', 'laugh', 'sparkle', 'wow')

# Categories a person can post with. birthday/anniversary are seeder-only.
# shout_out is Assembly's alone (D7-03): recognitions mirror in via the
# sync; nobody hand-writes one on BriteSide.
POSTABLE_CATEGORIES = ('team_update', 'fun_media', 'question', 'general')
ALL_CATEGORIES = ('team_update', 'shout_out', 'fun_media', 'question', 'general')
AUTO_CATEGORIES = ('birthday', 'anniversary', 'milestone', 'welcome')

SYSTEM_AUTHOR_EMAIL = 'briteside@brite.co'
SYSTEM_AUTHOR_NAME = 'The BriteSide'

TITLE_MAX = 150
BODY_MAX = 60000  # roomy like mainstream platforms (Facebook allows ~63k)
COMMENT_MAX = 1000
MEDIA_MAX = 8
PAGE_MAX = 50

# Media URLs must come from our own upload pipeline (public GCS), so the feed
# can't be used to hotlink arbitrary external content into the app.
ALLOWED_MEDIA_PREFIX = 'https://storage.googleapis.com/'

# Queue collection names mirror app.py's (kept as literals so this module
# doesn't import app.py; a rename there must be mirrored here).
UPDATE_SUBMISSIONS = 'update_submissions'
CULTURE_SUBMISSIONS = 'culture_submissions'

# Queue doc statuses that mean "already pulled into an issue" — those docs
# survive post deletion and stop receiving edits from the post.
USED_STATUSES = ('used', 'approved')


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _db():
    return _deps.get('firestore_client')


def _user():
    return _deps['get_current_user']() or {}


def _email():
    return (_user().get('email') or '').strip().lower()


def _is_editor():
    return _deps['is_editor'](_user())


def _now_iso():
    return _deps['now_iso']()


def _log(text):
    _deps['safe_print'](text)


def _no_db():
    return jsonify({'success': False, 'error': 'Firestore not available'}), 503


def _clean_str(value, max_len):
    if not isinstance(value, str):
        return ''
    return value.strip()[:max_len]


import re as _re
import hashlib
MASCOT_POSES = ('wave', 'cheer', 'clap', 'love', 'laugh', 'wow', 'sad', 'thumbs',
                'think', 'sleep', 'coffee', 'party', 'cool', 'hug')   # single source; app.py imports it
MASCOT_URL_RE = _re.compile(r'^/api/media/mascot/(' + '|'.join(MASCOT_POSES) + r')(\.svg|\.png)?$')


from backend.common import as_bool as _truthy, as_int as _as_int_common
from backend import moderation as _mod


def _clean_media(value):
    """Keep only same-pipeline GCS URLs, capped at MEDIA_MAX."""
    if not isinstance(value, list):
        return []
    out = []
    dev_ok = ('data:image/', '/static/') if _DEV_MODE else ()
    for u in value:
        if not isinstance(u, str) or len(u) > (2_000_000 if u.startswith('data:') else 2000) or '/../' in u or u.endswith('/..'):
            continue
        # The mascot sticker pack is first-party: exact pose URLs only (no
        # traversal, no query tricks).
        if isinstance(u, str) and (u.startswith(ALLOWED_MEDIA_PREFIX) or
                                   MASCOT_URL_RE.match(u) or
                                   any(u.startswith(px) for px in dev_ok)):
            out.append(u.strip())
        if len(out) >= MEDIA_MAX:
            break
    return out


def _clean_link_card(value):
    """Whitelist link card keys; require an http(s) url or drop the card."""
    if not isinstance(value, dict):
        return None
    url = (value.get('url') or '').strip()
    if not (url.startswith('https://') or url.startswith('http://')):
        return None
    image = (value.get('image') or '').strip()
    if image and not (image.startswith('https://') or image.startswith('http://')):
        image = ''
    return {
        'url': url[:2000],
        'title': _clean_str(value.get('title') or '', 300),
        'description': _clean_str(value.get('description') or '', 500),
        'image': image[:2000],
    }


def _post_ref(post_id):
    return _db().collection(POSTS_COLLECTION).document(post_id)


def poll_view(post, viewer):
    """The poll as the viewer may see it: counts always, voter emails only
    when the poll is not anonymous; `my_vote` for the viewer."""
    poll = post.get('poll')
    if not isinstance(poll, dict):
        return post
    votes = poll.get('votes') or {}
    out = {'question': poll.get('question', ''), 'options': [], 'anonymous': bool(poll.get('anonymous')),
           'closed': bool(poll.get('closed')), 'total': 0, 'my_vote': None}
    for i, text in enumerate(poll.get('options') or []):
        who = [v for v in votes.get(str(i), []) if isinstance(v, str)]
        if viewer in who:
            out['my_vote'] = i
        out['total'] += len(who)
        out['options'].append({'text': text, 'count': len(who), 'voters': [] if out['anonymous'] else who})
    post = dict(post)
    post['poll'] = out
    return post


def notify_followers(post, ntype, text, post_id=None):
    """'Also notify me about this post' (D4-22): everyone following the post
    hears what its author hears (comments, Stand and newsletter decisions),
    except the author (already notified) and the actor."""
    try:
        for em in (post or {}).get('followers') or []:
            if em and em != (post or {}).get('author_email'):
                notify(em, ntype, text, post_id)
    except Exception as e:
        _log(f'[FEED] follower notify failed (non-fatal): {e}')


REPORT_REASONS = (
    'Does not lift people up',
    'Shares something private',
    'Not their own words or work',
    'Noise or campaigning for reactions',
    'A photo without consent',
    'Vulgar or explicit',
    'Something else',
)
REPORTS_COLLECTION = 'post_reports'


def _valid_id(value):
    return bool(_re.fullmatch(r'[A-Za-z0-9_-]{1,80}', value or ''))


def _get_post(post_id):
    """Return (ref, dict-with-id) or (ref, None) when the post doesn't exist."""
    ref = _post_ref(post_id)
    snap = ref.get()
    if not snap.exists:
        return ref, None
    data = snap.to_dict() or {}
    data['id'] = snap.id
    return ref, data


def _can_touch(post, allow_editor=True):
    """Author always; editors too unless allow_editor=False."""
    email = _email()
    if email and post.get('author_email') == email:
        return True
    return allow_editor and _is_editor()


# ---------------------------------------------------------------------------
# In-app notifications
# ---------------------------------------------------------------------------
# One doc per event in `notifications`: {user_email, type, actor_name, text,
# post_id, read, created_at}. Queries filter on user_email only (sorted in
# Python) so no composite Firestore index is required. Creation is always
# best-effort: a notification failure must never break the action it rode on.

# Which Settings preference (if any) governs each notification type. Types
# absent here are the non-negotiables (mentions, curation decisions, in_issue,
# disputes, messages) and always deliver in-app.
PREF_FOR_TYPE = {'comment': 'comments', 'reply': 'replies',
                 'queued': 'queued', 'stand': 'stand_queued'}


def _prefs_for(email):
    try:
        emp = _deps.get('get_employee', lambda e: None)(email) or {}
        return emp.get('notification_prefs') or {}
    except Exception:
        return {}


def notify(recipient_email, ntype, text, post_id=None, actor_name=None, thread=None, link=None):
    try:
        recipient = (recipient_email or '').strip().lower()
        actor = actor_name or _user().get('name') or _email()
        # Never notify yourself about your own action, nor the system author.
        if not recipient or recipient == _email() or recipient == SYSTEM_AUTHOR_EMAIL:
            return
        prefs = _prefs_for(recipient)
        pref_key = PREF_FOR_TYPE.get(ntype)
        if pref_key and prefs.get(pref_key) is False:
            return   # the person switched this type off in Settings
        # Delivery channels the person opted into (Slack / email / push) ride
        # on the same event; the app layer knows which are live.
        try:
            deliver = _deps.get('deliver_external')
            if deliver:
                deliver(recipient, prefs, ntype, text)
        except Exception as e:
            _log(f'[FEED] external delivery failed (non-fatal): {e}')
        _db().collection(NOTIFICATIONS_COLLECTION).add({
            'user_email': recipient,
            'type': ntype,
            'actor_name': actor,
            'link': link or '',
            'text': _clean_str(text, 300),
            'post_id': post_id,
            'thread': thread,
            'read': False,
            'created_at': _now_iso(),
        })
    except Exception as e:
        _log(f'[FEED] notify failed (non-fatal): {e}')


def _notify_mentions(body, post_id, where):
    """Scan text for @mentions against the roster and notify each match.

    Full names always match ('@Anna Sotelo'). A bare first name ('@anna')
    matches only when exactly one active person has that first name, so
    duplicate first names never spray wrong notifications."""
    try:
        text = (body or '')
        if '@' not in text:
            return
        low = text.lower()
        employees = [e for e in _deps['list_employees']() if e.get('active') is not False]
        first_counts = {}
        for emp in employees:
            fn = ((emp.get('name') or '').split() or [''])[0].lower()
            if fn:
                first_counts[fn] = first_counts.get(fn, 0) + 1
        actor = _user().get('name') or _email()
        excerpt = text[:90] + ('…' if len(text) > 90 else '')
        for emp in employees:
            name = (emp.get('name') or '').strip()
            email = (emp.get('email') or '').strip().lower()
            if not name or not email:
                continue
            first = name.split()[0].lower()
            hit = bool(_re.search(r'@' + _re.escape(name.lower()) + r'(?![a-z0-9])', low)) or (
                first_counts.get(first, 0) == 1 and bool(_re.search(r'@' + _re.escape(first) + r'(?![a-z0-9])', low)))
            if hit:
                notify(email, 'mention',
                       f'{actor} mentioned you in a {where}: “{excerpt}”', post_id)
    except Exception as e:
        _log(f'[FEED] mention scan failed (non-fatal): {e}')


@feed_bp.route('/api/feed/notifications', methods=['GET'])
def list_notifications():
    """The caller's notifications, newest first (capped), plus unread count."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    try:
        items = []
        for snap in (_db().collection(NOTIFICATIONS_COLLECTION)
                     .where('user_email', '==', email).stream()):
            item = snap.to_dict() or {}
            item['id'] = snap.id
            items.append(item)
        items.sort(key=lambda n: n.get('created_at', ''), reverse=True)
        # Keep the newest 200 per person; older ones are pruned on read.
        for stale in items[200:]:
            try:
                _db().collection(NOTIFICATIONS_COLLECTION).document(stale['id']).delete()
            except Exception:
                pass
        items = items[:200]
        unread = sum(1 for n in items if not n.get('read'))
        # ?limit= up to 200 for the notifications page; the popover takes 20.
        limit = _as_int_common(request.args.get('limit'), default=30)
        limit = max(1, min(200, limit or 30))
        return jsonify({'success': True, 'notifications': items[:limit], 'unread': unread})
    except Exception as e:
        _log(f'[FEED] list_notifications error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/notifications/read', methods=['POST'])
def mark_notifications_read():
    """Mark the caller's notifications read: all of them (no body), or only
    the `ids` given (a clicked row in the popover keeps the others unread)."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    try:
        body = request.get_json(silent=True) or {}
        ids = body.get('ids') if isinstance(body, dict) else None
        ids = [i for i in ids if isinstance(i, str)][:50] if isinstance(ids, list) else None
        batch = _db().batch()
        count = 0
        for snap in (_db().collection(NOTIFICATIONS_COLLECTION)
                     .where('user_email', '==', email)
                     .where('read', '==', False).stream()):
            if ids is not None and snap.id not in ids:
                continue
            batch.update(snap.reference, {'read': True})
            count += 1
            if count >= 400:   # stay under Firestore's 500-op batch limit
                break
        if count:
            batch.commit()
        return jsonify({'success': True, 'marked': count})
    except Exception as e:
        _log(f'[FEED] mark_read error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


# ---------------------------------------------------------------------------
# Dual-write mapping (post -> builder queue doc)
# ---------------------------------------------------------------------------

def _poll_summary(post):
    poll = post.get('poll')
    if not isinstance(poll, dict):
        return ''
    votes = poll.get('votes') or {}
    lines = [f"Poll: {poll.get('question') or ''}".strip()]
    for i, text in enumerate(poll.get('options') or []):
        lines.append(f"- {text}: {len(votes.get(str(i), []))} vote(s)")
    return '\n'.join(lines)


def _map_team_update(post):
    title = post.get('title') or ''
    body = post.get('body') or ''
    summary = (title + '\n\n' + body).strip() if title else body
    return UPDATE_SUBMISSIONS, {
        'summary': summary,
        'files': post.get('media') or [],
        'co_contributors': [],
        'when_featured': '',
        'specific_month': '',
        'notes': 'From the BriteSide feed',
    }


def _map_culture(post, content_types):
    title = post.get('title') or ''
    body = post.get('body') or ''
    content = (title + ' — ' + body).strip(' —') if title else body
    link = (post.get('link_card') or {}).get('url', '')
    if link:
        content = (content + '\n\n' + link).strip()
    return CULTURE_SUBMISSIONS, {
        'content_types': content_types,
        'files': post.get('media') or [],
        'content': content,
        'why_fits': 'From the BriteSide feed',
    }


def _queue_payload(post):
    """Return (collection, mapped fields) for a post's category, or (None, None)
    for feed-only categories (general, question, birthday, anniversary)."""
    category = post.get('category')
    if category == 'team_update':
        return _map_team_update(post)
    if category == 'shout_out':
        return _map_culture(post, ['Shout-out'])
    if category == 'fun_media':
        if post.get('media'):
            types = ['Media with own caption']
        elif post.get('link_card'):
            types = ['Educational/informational link']
        else:
            types = ['Other']
        return _map_culture(post, types)
    if category == 'question':
        # Questions can be entered for the issue too (explicit opt-in): they
        # land in the culture queue as 'Other' so the author's choice is kept.
        return _map_culture(post, ['Other'])
    return None, None


def _dual_write(post_id, post):
    """Create the builder-queue twin of a post. Returns queue_ref or None."""
    collection, fields = _queue_payload(post)
    if not collection:
        return None
    doc = dict(fields)
    doc['submitted_by'] = post.get('author_email', '')
    doc['submitter_name'] = post.get('author_name', '')
    doc['status'] = 'new'
    doc['created_at'] = post.get('created_at') or _now_iso()
    doc['source'] = 'feed'
    doc['post_id'] = post_id
    if isinstance(post.get('poll'), dict):
        # The curator decides whether the poll goes into the issue (D4-29):
        # the summary travels with the entry, off by default until they say so.
        doc['poll_summary'] = _poll_summary(post)
        doc['poll_included'] = False
    _, ref = _db().collection(collection).add(doc)
    return {'collection': collection, 'id': ref.id}


def _queue_doc(queue_ref):
    """Return (ref, dict) for a post's queue twin, or (None, None)."""
    if not queue_ref or not queue_ref.get('collection') or not queue_ref.get('id'):
        return None, None
    ref = _db().collection(queue_ref['collection']).document(queue_ref['id'])
    snap = ref.get()
    return ref, (snap.to_dict() if snap.exists else None)


def _sync_queue_doc(post):
    """Re-map post fields onto its queue twin unless an issue already used it."""
    ref, data = _queue_doc(post.get('queue_ref'))
    if not ref or data is None:
        return
    if (data.get('status') or '') in USED_STATUSES:
        return
    _, fields = _queue_payload(post)
    if fields:
        ref.set(fields, merge=True)


def _drop_queue_doc(post):
    """Delete the queue twin unless an issue already used it."""
    ref, data = _queue_doc(post.get('queue_ref'))
    if not ref or data is None:
        return
    if (data.get('status') or '') in USED_STATUSES:
        return
    ref.delete()


# ---------------------------------------------------------------------------
# Birthday / anniversary seeder
# ---------------------------------------------------------------------------

def _as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _first_name(name):
    return (name or '').strip().split(' ')[0] or 'you'


def reflect_assembly_recognition(rec):
    """Mirror one Assembly recognition on the feed as a shout-out post with
    its BriteCo Bucks and a link back to Assembly. Idempotent per recognition
    id. Returns True when a post was created."""
    key = 'assembly-' + str(rec.get('id') or '')
    if not rec.get('id') or _auto_post_exists(key):
        return False
    author_email = (rec.get('from_email') or '').lower()
    author_name = rec.get('from_name') or SYSTEM_AUTHOR_NAME
    if not author_email and author_name:
        # Assembly's feed carries names, not emails: match the giver to the roster.
        try:
            for emp in _deps['list_employees']():
                if (emp.get('name') or '').strip().lower() == author_name.strip().lower():
                    author_email = (emp.get('email') or '').lower()
                    break
        except Exception:
            pass
    author_email = author_email or SYSTEM_AUTHOR_EMAIL
    to_names = [n for n in (rec.get('to_names') or []) if n]
    who = ', '.join('**' + n + '**' for n in to_names) or 'a teammate'
    bucks = max(0, int(rec.get('bucks') or 0))
    body = ('Shout-out to ' + who + (f' with {bucks} BriteCo Bucks' if bucks else '') + ': '
            + _clean_str(rec.get('message') or '', BODY_MAX))
    url = (rec.get('url') or 'https://app.joinassembly.com/')
    if not (url.startswith('https://app.joinassembly.com') or url.startswith('https://joinassembly.com')):
        url = 'https://app.joinassembly.com/'
    _db().collection(POSTS_COLLECTION).add({
        'author_email': author_email, 'author_name': author_name,
        'kind': 'quick', 'title': '', 'body': body, 'media': [], 'link_card': None,
        'category': 'shout_out', 'reactions': {}, 'comment_count': 0,
        'queue_ref': None, 'auto_key': key,
        'bucks': bucks, 'assembly_url': url,
        'created_at': rec.get('created_at') or _now_iso(), 'updated_at': rec.get('created_at') or _now_iso(),
    })
    return True


def _auto_post_exists(auto_key):
    docs = list(
        _db().collection(POSTS_COLLECTION)
        .where('auto_key', '==', auto_key).limit(1).stream()
    )
    return len(docs) > 0


def create_welcome_post(body, portrait, auto_key, new_hire_email=''):
    """A welcome card (D4-10): like a birthday post, with the portrait as its
    media. Every welcome is queued for the next issue automatically (Dove:
    onboarding posts are always part of the next newsletter - editors polish
    the entry in the builder), and the new person is nudged to share a bit
    about themselves professionally."""
    if _auto_post_exists(auto_key):
        return None
    _stamp = _now_iso()
    post = {
        'author_email': SYSTEM_AUTHOR_EMAIL, 'author_name': SYSTEM_AUTHOR_NAME, 'kind': 'rich', 'title': '',
        'body': body, 'media': [portrait] if portrait else [], 'link_card': None, 'category': 'welcome',
        'reactions': {}, 'comment_count': 0, 'queue_ref': None, 'auto_key': auto_key,
        'created_at': _stamp, 'updated_at': _stamp,
    }
    _, ref = _db().collection(POSTS_COLLECTION).add(post)
    try:
        queue_ref = _dual_write(ref.id, post)
        if queue_ref:
            ref.set({'queue_ref': queue_ref}, merge=True)
    except Exception as e:
        _log(f'[FEED] welcome dual-write failed (non-fatal): {e}')
    if new_hire_email:
        try:
            notify(new_hire_email, 'comment',
                   'Welcome to BriteCo! Your welcome post is on the feed - tap Post and share a few lines '
                   'about yourself professionally so the newsletter entry has your voice in it.',
                   ref.id, actor_name=SYSTEM_AUTHOR_NAME)
        except Exception:
            pass
    return ref.id


def _create_auto_post(category, auto_key, body):
    _stamp = _now_iso()
    _db().collection(POSTS_COLLECTION).add({
        'author_email': SYSTEM_AUTHOR_EMAIL,
        'author_name': SYSTEM_AUTHOR_NAME,
        'kind': 'quick',
        'title': '',
        'body': body,
        'media': [],
        'link_card': None,
        'category': category,
        'reactions': {},
        'comment_count': 0,
        'queue_ref': None,
        'auto_key': auto_key,
        'created_at': _stamp,
        'updated_at': _stamp,
    })


def run_seed():
    """Create today's birthday/anniversary posts. Idempotent via auto_key, so
    the manual endpoint can be re-run safely. Returns counts."""
    today = _deps['now']()
    month, day, year = today.month, today.day, today.year
    created = {'birthday': 0, 'anniversary': 0}

    # Same-day birthdays celebrate together in ONE post (Dove: one card, not
    # separate). The auto_key carries every email so greeted-detection works.
    bday_people = []
    for emp in _deps['list_employees']():
        if emp.get('active') is False or emp.get('hide_birthday'):
            continue
        email = (emp.get('email') or '').strip().lower()
        if not email:
            continue
        if _as_int(emp.get('birthday_month')) == month and _as_int(emp.get('birthday_day')) == day:
            bday_people.append((email, emp.get('name') or email.split('@')[0]))

    if bday_people:
        emails = '+'.join(sorted(e for e, _ in bday_people))
        key = f'birthday-{emails}-{year}'
        if not _auto_post_exists(key):
            names = [n for _, n in bday_people]
            names = ['**' + n + '**' for n in names]
            if len(names) == 1:
                who = names[0] + "'s birthday"
            elif len(names) == 2:
                who = names[0] + ' and ' + names[1] + "'s birthdays"
            else:
                who = ', '.join(names[:-1]) + ', and ' + names[-1] + "'s birthdays"
            _create_auto_post(
                'birthday', key,
                f"It's {who} today! Drop your wishes in the comments.")
            created['birthday'] += len(names)

    for emp in _deps['list_employees']():
        if emp.get('active') is False:
            continue
        email = (emp.get('email') or '').strip().lower()
        if not email:
            continue
        name = emp.get('name') or email.split('@')[0]

        if _as_int(emp.get('anniversary_month')) == month and _as_int(emp.get('anniversary_day')) == day:
            years = year - _as_int(emp.get('anniversary_year')) if _as_int(emp.get('anniversary_year')) else 0
            if years <= 0:
                continue  # started this year (or unknown start year): skip
            key = f'anniversary-{email}-{year}'
            if not _auto_post_exists(key):
                label = '1 year' if years == 1 else f'{years} years'
                _create_auto_post(
                    'anniversary', key,
                    f'**{name}** celebrates {label} at BriteCo today! Congrats, {_first_name(name)}!')
                created['anniversary'] += 1

    # Company milestones (D4-06): one system post per milestone on its day.
    created['milestone'] = 0
    events_mod = _deps.get('events')
    if events_mod:
        for m in events_mod.milestones_today(today):
            key = f"milestone-{m['id']}-{year}"
            if not _auto_post_exists(key):
                yrs = (year - int(m['year'])) if m.get('year') else 0
                body = (f"**{m['title']}**: BriteCo marks {yrs} {'year' if yrs == 1 else 'years'} today." if yrs > 0
                        else f"**{m['title']}**: a BriteCo milestone, today.")
                if m.get('description'):
                    body += ' ' + m['description']
                _create_auto_post('milestone', key, body)
                created['milestone'] += 1

    onboarding_mod = _deps.get('onboarding')
    created['welcome'] = onboarding_mod.publish_due() if onboarding_mod else 0
    _log(f"[FEED] Seed ran: {created['birthday']} birthday, {created['anniversary']} anniversary, {created['milestone']} milestone, {created['welcome']} welcome post(s)")
    return created


def _maybe_seed_today():
    """Lazy daily seed: first feed load of the day wins the marker-create race
    (Firestore create() fails on an existing doc) and runs the seeder. Any
    failure is swallowed — seeding must never break the feed."""
    db = _db()
    if not db:
        return
    try:
        today = _deps['now']().strftime('%Y-%m-%d')
        marker = db.collection(FEED_META_COLLECTION).document(f'seed-{today}')
        try:
            marker.create({'ran_at': _now_iso(), 'trigger': 'lazy'})
        except _ALREADY_EXISTS:
            return  # someone else already seeded today
        run_seed()
    except Exception as e:
        _log(f'[FEED] Lazy seed failed (non-fatal): {e}')


# ---------------------------------------------------------------------------
# Posts
# ---------------------------------------------------------------------------

@feed_bp.route('/api/feed/posts', methods=['GET'])
def list_posts():
    """Feed page, newest first. ?limit=20&before=<created_at iso> paginates.
    Also triggers the once-a-day lazy seeder and annotates each post with
    used_in_issue (its queue twin was pulled into a newsletter)."""
    if not _db():
        return _no_db()
    _maybe_seed_today()

    try:
        limit = min(max(int(request.args.get('limit', 20)), 1), PAGE_MAX)
    except (TypeError, ValueError):
        limit = 20
    before = (request.args.get('before') or '').strip()

    author = (request.args.get('author') or '').strip().lower()
    group = (request.args.get('group') or '').strip().lower()
    event = (request.args.get('event') or '').strip().lower()
    groups_mod = _deps.get('groups')
    events_mod = _deps.get('events')
    if event and events_mod:
        _corner = events_mod.resolve_corner(event)
        if not _corner:
            return jsonify({'success': False, 'error': 'Event not found'}), 404
        if not events_mod._visible_corner(_corner):
            return jsonify({'success': False, 'error': 'This event corner belongs to a group you are not in'}), 403
        esnap = None
    my_groups = set(groups_mod.groups_for(_email())) if groups_mod else set()
    if group and groups_mod and not (group in my_groups or groups_mod.is_platform_admin()):
        return jsonify({'success': False, 'error': 'You are not a member of that group'}), 403
    try:
        query = (_db().collection(POSTS_COLLECTION)
                 .order_by('created_at', direction=_fx.Query.DESCENDING))
        if author:
            # Profile pages: filter by author WITHOUT order_by so live Firestore
            # needs no composite index; sorted in Python below (small volumes).
            query = _db().collection(POSTS_COLLECTION).where('author_email', '==', author)
        elif before:
            query = query.where('created_at', '<', before)
        posts = []
        queue_lookups = []  # (post index, queue doc ref)
        # Group scoping (D4-37, D4-41): a group feed = posts in that group plus
        # general posts tagged for it; the general feed = general posts plus
        # the viewer's own groups' posts (a per-person curation). Profiles
        # show only what the viewer may see.
        _publish_due_posts()
        scan = query.limit(limit * (8 if event else 4) if (group or event or my_groups or not author) else limit).stream()
        for snap in scan:
            post = snap.to_dict() or {}
            post['id'] = snap.id
            if post.get('hidden') and post.get('author_email') != _email() and not _is_editor():
                continue
            if post.get('publish_at'):
                continue   # scheduled: invisible until its moment (D6-30)
            gid = post.get('group_id') or ''
            tags = post.get('tag_groups') or []
            if event:
                if event not in (post.get('event_tags') or []):
                    continue
            if group:
                if not (gid == group or group in tags):
                    continue
            elif gid and gid not in my_groups and not (groups_mod and groups_mod.is_platform_admin() and author):
                continue
            if len(posts) >= limit:
                break
            post = poll_view(post, _email())
            post['used_in_issue'] = False
            post['following'] = _email() in (post.get('followers') or [])
            qr = post.get('queue_ref') or {}
            if qr.get('collection') and qr.get('id'):
                queue_lookups.append(
                    (len(posts), _db().collection(qr['collection']).document(qr['id'])))
            posts.append(post)

        if author:
            posts.sort(key=lambda x: x.get('created_at', ''), reverse=True)
            posts = posts[:limit]

        # One batched read resolves every twin's status for the badge.
        if queue_lookups:
            refs = [ref for _, ref in queue_lookups]
            statuses = {}
            for doc in _db().get_all(refs):
                if doc.exists:
                    statuses[doc.reference.path] = (doc.to_dict() or {}).get('status', '')
            for idx, ref in queue_lookups:
                posts[idx]['used_in_issue'] = statuses.get(ref.path, '') in USED_STATUSES

        return jsonify({
            'success': True,
            'posts': posts,
            'has_more': len(posts) == limit,
            'viewer': {'email': _email(), 'is_editor': _is_editor()},
        })
    except Exception as e:
        _log(f'[FEED] list_posts error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts', methods=['POST'])
def create_post():
    """Create a post; newsletter-relevant categories dual-write a queue twin."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401

    data = request.json or {}
    category = data.get('category') if isinstance(data.get('category'), str) else ''
    category = category.strip()
    if category == 'shout_out':
        return jsonify({'success': False, 'error': 'Shout-outs live on BriteRewards (Assembly). Give the recognition there and it mirrors onto this feed on its own.'}), 400
    if category not in POSTABLE_CATEGORIES:
        return jsonify({'success': False, 'error': 'Invalid category'}), 400

    title = _clean_str(data.get('title') or '', TITLE_MAX)
    body = _clean_str(data.get('body') or '', BODY_MAX)
    media = _clean_media(data.get('media'))
    link_card = _clean_link_card(data.get('link_card'))
    if not body and not media and not link_card:
        return jsonify({'success': False, 'error': 'Write something (or add a photo/link) first'}), 400

    post = {
        'author_email': email,
        'author_name': _user().get('name') or email.split('@')[0],
        'kind': 'rich' if (title or media or link_card) else 'quick',
        'title': title,
        'body': body,
        'media': media,
        'link_card': link_card,
        'category': category,
        'reactions': {},
        'comment_count': 0,
        'queue_ref': None,
        'auto_key': None,
        'created_at': None,
        'updated_at': None,
    }
    post['created_at'] = post['updated_at'] = _now_iso()   # identical: a new post is never "edited"
    # Groups (D4-37/41): a post may live in one group the author belongs to,
    # and a general post may be tagged for departments so it also shows in
    # their group feeds.
    groups_mod = _deps.get('groups')
    gid = (data.get('group_id') or '').strip().lower() if isinstance(data.get('group_id'), str) else ''
    if gid:
        if not groups_mod or not groups_mod.can_post_in(email, gid):
            return jsonify({'success': False, 'error': 'You are not a member of that group'}), 403
        post['group_id'] = gid
    tags = data.get('tag_groups') if isinstance(data.get('tag_groups'), list) else []
    # Show-in tags: any group the author belongs to (departments and clubs),
    # picked in the composer, forced by the non-member-tag flow, or written as
    # @GroupName in the text itself.
    tag_ids = [t.strip().lower() for t in tags if isinstance(t, str) and t.strip()]
    force_tag = (data.get('force_tag_group') or '').strip().lower() if isinstance(data.get('force_tag_group'), str) else ''
    if force_tag:
        tag_ids.append(force_tag)
    if groups_mod and not gid:
        low_text = (title + ' ' + body).lower()
        allowed = set(groups_mod.groups_for(email))
        for tgid in list(allowed):
            tg = groups_mod._load_group(tgid) or {}
            nm = (tg.get('name') or '').lower()
            if nm and ('@' + nm in low_text or '@' + nm.replace(' ', '') in low_text):
                tag_ids.append(tgid)
        tag_ids = [t for t in tag_ids if t in allowed or groups_mod.is_platform_admin()]
    post['tag_groups'] = sorted(set(tag_ids))[:6] if not gid else []
    # Tagged people (no need to name them in the text): chosen from the
    # roster; each is notified. In a members-only group post, tagging someone
    # outside the group is refused - the frontend then offers the
    # post-to-everyone-and-show-in-the-group route instead.
    tagged = [t.strip().lower() for t in (data.get('tagged_people') or []) if isinstance(t, str) and t.strip()][:10]
    roster_emails = set((e.get('email') or '').lower() for e in _deps['list_employees']())
    tagged = [t for t in tagged if t in roster_emails and t != email]
    mentioned_in_text = []
    for e in _deps['list_employees']():
        nm = (e.get('name') or '').strip()
        em = (e.get('email') or '').lower()
        if nm and em != email and ('@' + nm.lower()) in (title + ' ' + body).lower():
            mentioned_in_text.append(em)
    if gid and groups_mod:
        g_doc = groups_mod._load_group(gid)
        if g_doc:
            eg = groups_mod.enrich(g_doc, groups_mod._employees(), email)
            g_members = set((eg.get('members') or []) + (eg.get('admins') or []))
            outsiders = [t for t in set(tagged + mentioned_in_text) if t not in g_members]
            if outsiders:
                names = ', '.join(sorted((next((e.get('name') for e in _deps['list_employees']() if (e.get('email') or '').lower() == o), o) or o) for o in outsiders))
                return jsonify({'success': False, 'code': 'nonmember_tag',
                                'error': f'{names} is not in this group, so a members-only post would be invisible to them.'}), 400
    post['tagged_people'] = tagged
    # Scheduled posts (D6-30): publish_at at least 15 minutes out; the post
    # stays invisible (author-only) until the moment arrives.
    pub = (data.get('publish_at') or '').strip() if isinstance(data.get('publish_at'), str) else ''
    if pub:
        if not _re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?', pub):
            return jsonify({'success': False, 'error': 'publish_at must be YYYY-MM-DDTHH:MM'}), 400
        from datetime import datetime as _dt, timedelta as _td
        try:
            when = _dt.fromisoformat(pub)
            now_local = _dt.fromisoformat(_now_iso()[:16])
            if when < now_local + _td(minutes=15):
                return jsonify({'success': False, 'error': 'Pick a time at least 15 minutes from now. Anything closer, just post it.'}), 400
        except ValueError:
            return jsonify({'success': False, 'error': 'publish_at must be a real date and time'}), 400
        post['publish_at'] = pub
    # Event corners (D4-09): an explicit event_id, or #tags in the text.
    events_mod = _deps.get('events')
    ev_ids = []
    if isinstance(data.get('event_id'), str) and data.get('event_id').strip():
        ev_ids.append(data['event_id'].strip().lower())
    if events_mod:
        ev_ids += events_mod.event_tags_in((title + ' ' + body))
    post['event_tags'] = sorted(set(ev_ids))[:4]
    # (tagged_people notifications go out after the write, below)
    # Polls (D4-29): question + 2..8 options ride the post; votes
    # live in poll.votes {option_index: [emails]}; anonymous polls never
    # return the emails, only counts.
    poll_in = data.get('poll') if isinstance(data.get('poll'), dict) else None
    if poll_in:
        opts = [_clean_str(o, 80) for o in (poll_in.get('options') or []) if isinstance(o, str) and _clean_str(o, 80)]
        q = _clean_str(poll_in.get('question'), 200)
        if len(opts) < 2 or len(opts) > 8:
            return jsonify({'success': False, 'error': 'A poll needs 2 to 8 options'}), 400
        post['poll'] = {'question': q, 'options': opts, 'anonymous': _truthy(poll_in.get('anonymous')),
                        'votes': {str(i): [] for i in range(len(opts))}, 'closed': False}
    bad = _mod.check_text(title + ' ' + body + ' ' + ((poll_in or {}).get('question') or ''))
    if bad:
        post['hidden'] = True
        post['hidden_reason'] = _mod.reason_for(bad)
    try:
        _, ref = _db().collection(POSTS_COLLECTION).add(post)
        if bad:
            # System catch (D4-21): hidden from everyone but the author, on
            # record forever, every editor told. An editor dismissing the
            # report restores the post.
            _db().collection(REPORTS_COLLECTION).add({
                'post_id': ref.id, 'post_author': email, 'reporter': 'system', 'reporter_name': 'BriteSide',
                'reason': post['hidden_reason'], 'detail': f'Caught the word "{bad}"', 'source': 'system',
                'status': 'open', 'created_at': _now_iso(), 'excerpt': body[:140],
            })
            for ed in _deps.get('editor_emails', lambda: [])():
                notify(ed, 'report', f'BriteSide hid a post by {post["author_name"]}: {post["hidden_reason"]}', ref.id)
        # Queues are explicit opt-ins (Dove's D3): posting NEVER auto-enters a
        # queue. The composer's two checkboxes are the only way in at post time
        # (editors can still curate any post from the feed afterward).
        queue_ref = _dual_write(ref.id, post) if _truthy(data.get('newsletter_opt_in')) else None
        if queue_ref:
            ref.set({'queue_ref': queue_ref}, merge=True)
            post['queue_ref'] = queue_ref
        if _truthy(data.get('stand_opt_in')):
            stand = {'queued': True, 'by': email, 'at': _now_iso()}
            ref.set({'stand': stand}, merge=True)
            post['stand'] = stand
        post['id'] = ref.id
        post['used_in_issue'] = False
        post = poll_view(post, email)
        _notify_mentions((title + ' ' + body).strip(), ref.id, 'post')
        for t in post.get('tagged_people') or []:
            notify(t, 'mention', f'{post["author_name"]} tagged you in a post.', ref.id)
        _log(f'[FEED] Post created by {email} ({category})')
        return jsonify({'success': True, 'post': post})
    except Exception as e:
        _log(f'[FEED] create_post error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


def _publish_due_posts():
    """Lazy publisher: any scheduled post whose moment has come goes live on
    the next feed read, stamped with its scheduled time."""
    try:
        now = _now_iso()
        for snap in _db().collection(POSTS_COLLECTION).stream():
            d = snap.to_dict() or {}
            pub = d.get('publish_at')
            if pub and pub <= now[:len(pub)]:
                snap.reference.update({'publish_at': None, 'created_at': pub, 'updated_at': pub})
    except Exception as e:
        _log(f'[FEED] scheduled publish failed (non-fatal): {e}')


@feed_bp.route('/api/feed/posts/scheduled', methods=['GET'])
def my_scheduled_posts():
    """The caller's own scheduled posts, soonest first."""
    if not _db():
        return _no_db()
    email = _email()
    out = []
    for snap in _db().collection(POSTS_COLLECTION).stream():
        d = snap.to_dict() or {}
        if d.get('publish_at') and (d.get('author_email') or '').lower() == email:
            d['id'] = snap.id
            out.append(d)
    out.sort(key=lambda x: x['publish_at'])
    return jsonify({'success': True, 'posts': out})


@feed_bp.route('/api/feed/posts/<post_id>/schedule', methods=['POST'])
def reschedule_post(post_id):
    """Author-only, while still scheduled: {publish_at} moves it (>= 15 min
    out), {now: true} posts it immediately."""
    if not _db():
        return _no_db()
    email = _email()
    ref, post = _get_post(post_id)
    if not post or not post.get('publish_at'):
        return jsonify({'success': False, 'error': 'No scheduled post with that id'}), 404
    if (post.get('author_email') or '').lower() != email:
        return jsonify({'success': False, 'error': 'Only the author can move their scheduled post'}), 403
    data = request.get_json(silent=True) or {}
    if data.get('now'):
        stamp = _now_iso()[:16]
        ref.update({'publish_at': None, 'created_at': stamp, 'updated_at': stamp})
        return jsonify({'success': True, 'posted': True})
    pub = (data.get('publish_at') or '').strip()
    if not _re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?', pub):
        return jsonify({'success': False, 'error': 'publish_at must be YYYY-MM-DDTHH:MM'}), 400
    from datetime import datetime as _dt, timedelta as _td
    try:
        if _dt.fromisoformat(pub) < _dt.fromisoformat(_now_iso()[:16]) + _td(minutes=15):
            return jsonify({'success': False, 'error': 'Pick a time at least 15 minutes from now. Anything closer, just post it.'}), 400
    except ValueError:
        return jsonify({'success': False, 'error': 'publish_at must be a real date and time'}), 400
    ref.update({'publish_at': pub})
    return jsonify({'success': True, 'publish_at': pub})


@feed_bp.route('/api/feed/posts/<post_id>', methods=['GET'])
def get_single_post(post_id):
    """One post, visibility-gated: deep links, shared cards and notifications
    land HERE when the post is not in the loaded feed (D6-32)."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    _, post = _get_post(post_id)
    if not post or post.get('publish_at') or not _post_visible_to(post, email):
        return jsonify({'success': False, 'error': 'That post is members-only or no longer exists'}), 404
    post['id'] = post_id
    return jsonify({'success': True, 'post': poll_view(post, email)})


@feed_bp.route('/api/feed/posts/<post_id>', methods=['PATCH'])  # moderation re-checks the new text
def edit_post(post_id):
    """Author-only edit of title/body/media/link_card; category is fixed.
    The queue twin is re-mapped unless an issue already used it."""
    if not _db():
        return _no_db()
    try:
        ref, post = _get_post(post_id)
        if not post:
            return jsonify({'success': False, 'error': 'Post not found'}), 404
        if not _can_touch(post, allow_editor=False):
            return jsonify({'success': False, 'error': 'Only the author can edit a post'}), 403

        data = request.json or {}
        patch = {}
        if 'title' in data:
            patch['title'] = _clean_str(data.get('title') or '', TITLE_MAX)
        if 'body' in data:
            patch['body'] = _clean_str(data.get('body') or '', BODY_MAX)
        if 'media' in data:
            patch['media'] = _clean_media(data.get('media'))
        if 'link_card' in data:
            patch['link_card'] = _clean_link_card(data.get('link_card'))
        if not patch:
            return jsonify({'success': False, 'error': 'Nothing to update'}), 400

        merged = dict(post)
        merged.update(patch)
        if not (merged.get('body') or merged.get('media') or merged.get('link_card')):
            return jsonify({'success': False, 'error': 'A post needs text, a photo, or a link'}), 400
        patch['kind'] = 'rich' if (merged.get('title') or merged.get('media') or merged.get('link_card')) else 'quick'
        patch['updated_at'] = _now_iso()
        # Moderation re-check (D4-21): an edit that removes the offence
        # restores a system-hidden post; an edit that adds one hides it.
        bad = _mod.check_text((merged.get('title') or '') + ' ' + (merged.get('body') or ''))
        if bad and not post.get('hidden'):
            patch['hidden'] = True
            patch['hidden_reason'] = _mod.reason_for(bad)
            _db().collection(REPORTS_COLLECTION).add({
                'post_id': post_id, 'post_author': post.get('author_email'), 'reporter': 'system', 'reporter_name': 'BriteSide',
                'reason': patch['hidden_reason'], 'detail': f'Caught the word "{bad}" after an edit', 'source': 'system',
                'status': 'open', 'created_at': _now_iso(), 'excerpt': (merged.get('body') or '')[:140],
            })
            for ed in _deps.get('editor_emails', lambda: [])():
                notify(ed, 'report', f'BriteSide hid an edited post by {post.get("author_name")}: {patch["hidden_reason"]}', post_id)
        elif not bad and post.get('hidden') and not post.get('hidden_by'):
            patch['hidden'] = False
            patch['hidden_reason'] = ''

        ref.set(patch, merge=True)
        merged.update(patch)
        _sync_queue_doc(merged)
        merged['id'] = post_id
        return jsonify({'success': True, 'post': merged})
    except Exception as e:
        _log(f'[FEED] edit_post error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts/<post_id>', methods=['DELETE'])  # author, editor, or the group's admin (logged)
def delete_post(post_id):
    """Author or editor. Removes comments and the queue twin (unless used)."""
    if not _db():
        return _no_db()
    try:
        ref, post = _get_post(post_id)
        if not post:
            return jsonify({'success': False, 'error': 'Post not found'}), 404
        groups_mod = _deps.get('groups')
        group_admin = False
        if not _can_touch(post):
            gid = post.get('group_id') or ''
            if gid and groups_mod:
                g = groups_mod._load_group(gid)
                if g and _email() in groups_mod.enrich(g, groups_mod._employees(), _email())['admins']:
                    group_admin = True
            if not group_admin:
                return jsonify({'success': False, 'error': 'Not allowed'}), 403
        if groups_mod and (group_admin or _is_editor()) and post.get('author_email') != _email():
            groups_mod.log_action(post.get('group_id') or 'platform', 'post_deleted', post_id, (post.get('body') or '')[:120])

        _drop_queue_doc(post)
        for comment in ref.collection(COMMENTS_SUBCOLLECTION).stream():
            comment.reference.delete()
        for n in _db().collection(NOTIFICATIONS_COLLECTION).where('post_id', '==', post_id).stream():
            n.reference.delete()
        ref.delete()
        _log(f'[FEED] Post {post_id} deleted by {_email()}')
        return jsonify({'success': True})
    except Exception as e:
        _log(f'[FEED] delete_post error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


def _post_visible_to(post, email):
    """The same visibility the feed enforces, for single-post routes: hidden
    posts belong to their author and the editors; members-only group posts
    to their members and platform admins. Judged for the GIVEN email, never
    the session user - chat shares check each recipient through this, and an
    editor sharing a hidden post must not leak it to non-editors."""
    if not post:
        return False
    viewer = {'email': email}
    if post.get('hidden') and (post.get('author_email') or '').lower() != email and not _deps['is_editor'](viewer):
        return False
    gid = post.get('group_id') or ''
    if gid:
        groups_mod = _deps.get('groups')
        if groups_mod and gid not in set(groups_mod.groups_for(email)) and not groups_mod.is_platform_admin(viewer):
            return False
    return True


@feed_bp.route('/api/feed/posts/<post_id>/bookmark', methods=['POST'])
def bookmark_post(post_id):
    """Editor-only: promote ANY post into a builder queue ("Add to newsletter").

    The automatic dual-write only covers team_update/shout_out/fun_media.
    This closes the curation gap from the platform proposal: questions, the
    system's birthday/anniversary posts, and anything else can now be added
    to an issue with one click. Posts routed by category map as usual;
    everything else lands in the culture queue as 'Other'."""
    if not _db():
        return _no_db()
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Editor access required'}), 403
    try:
        ref, post = _get_post(post_id)
        if not post:
            return jsonify({'success': False, 'error': 'Post not found'}), 404
        if post.get('queue_ref'):
            return jsonify({'success': True, 'post': poll_view(post, _email()), 'already': True})

        collection, fields = _queue_payload(post)
        if not collection:
            collection, fields = _map_culture(post, ['Other'])
        doc = dict(fields)
        doc['submitted_by'] = post.get('author_email', '')
        doc['submitter_name'] = post.get('author_name', '')
        doc['status'] = 'new'
        doc['created_at'] = post.get('created_at') or _now_iso()
        doc['source'] = 'feed'
        doc['post_id'] = post_id
        doc['bookmarked_by'] = _email()
        _, qref = _db().collection(collection).add(doc)
        queue_ref = {'collection': collection, 'id': qref.id}
        ref.set({'queue_ref': queue_ref}, merge=True)
        post['queue_ref'] = queue_ref
        notify(post.get('author_email'), 'queued',
               'Your post was added to the queue for the next BriteSide issue.', post_id)
        _log(f'[FEED] Post {post_id} bookmarked into {collection} by {_email()}')
        return jsonify({'success': True, 'post': poll_view(post, _email())})
    except Exception as e:
        _log(f'[FEED] bookmark error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts/<post_id>/bookmark', methods=['DELETE'])
def unbookmark_post(post_id):
    """Editor-only: remove a post's queue twin (unless an issue already used it)."""
    if not _db():
        return _no_db()
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Editor access required'}), 403
    try:
        ref, post = _get_post(post_id)
        if not post:
            return jsonify({'success': False, 'error': 'Post not found'}), 404
        qref, data = _queue_doc(post.get('queue_ref'))
        if data is not None and (data.get('status') or '') in USED_STATUSES:
            return jsonify({'success': False, 'error': 'Already used in an issue'}), 409
        if qref and data is not None:
            qref.delete()
        ref.set({'queue_ref': None}, merge=True)
        post['queue_ref'] = None
        _log(f'[FEED] Post {post_id} un-bookmarked by {_email()}')
        return jsonify({'success': True, 'post': poll_view(post, _email())})
    except Exception as e:
        _log(f'[FEED] unbookmark error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts/<post_id>/stand', methods=['POST'])
def toggle_stand(post_id):
    """Tag / untag a post for the weekly Stand lineup. The author can queue
    their own post; editors can queue anyone's. Body: {"queued": true|false}."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    try:
        ref, post = _get_post(post_id)
        if not post:
            return jsonify({'success': False, 'error': 'Post not found'}), 404
        if not _can_touch(post):
            return jsonify({'success': False, 'error': 'Only the author or an editor can queue this'}), 403
        data = request.json or {}
        queued = bool(data.get('queued', True))
        stand = {'queued': True, 'by': email, 'at': _now_iso()} if queued else None
        ref.set({'stand': stand}, merge=True)
        post['stand'] = stand
        if queued:
            notify(post.get('author_email'), 'stand',
                   'Your post was queued for the weekly Stand.', post_id)
        else:
            # Removal is lenient but never silent: the author always learns
            # why, from a picked reason plus optional extra context. The post
            # itself stays on the feed untouched.
            reason = _clean_str(data.get('reason') or '', 200)
            extra = _clean_str(data.get('reason_extra') or '', 400)
            if post.get('author_email') != email:
                text = 'Your post was taken out of the Stand lineup.'
                if reason:
                    text += ' Reason: ' + reason
                if extra:
                    text += ' ' + extra
                text += ' It is still on the feed. Use Dispute or discuss on this notification to talk it through with the editors.'
                notify(post.get('author_email'), 'stand_removed', text, post_id)
                notify_followers(post, 'stand_removed', text, post_id)
        _log(f"[FEED] Post {post_id} {'queued for' if queued else 'removed from'} the Stand by {email}")
        return jsonify({'success': True, 'post': poll_view(post, _email())})
    except Exception as e:
        _log(f'[FEED] stand toggle error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts/<post_id>/react', methods=['POST'])
def react_to_post(post_id):
    """Toggle the caller on/off a reaction. ArrayUnion/Remove keeps each
    toggle atomic under concurrent reactions."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    reaction = (request.json or {}).get('reaction')
    reaction = reaction.strip() if isinstance(reaction, str) else ''
    if reaction not in ALLOWED_REACTIONS:
        return jsonify({'success': False, 'error': 'Unknown reaction'}), 400
    try:
        ref, post = _get_post(post_id)
        if post and not _post_visible_to(post, email):
            return jsonify({'success': False, 'error': 'Post not found'}), 404
        if not post:
            return jsonify({'success': False, 'error': 'Post not found'}), 404
        current = (post.get('reactions') or {}).get(reaction, [])
        if email in current:
            ref.update({f'reactions.{reaction}': _fx.ArrayRemove([email])})
        else:
            ref.update({f'reactions.{reaction}': _fx.ArrayUnion([email])})
        _, fresh = _get_post(post_id)
        return jsonify({'success': True, 'reactions': (fresh or {}).get('reactions', {})})
    except Exception as e:
        _log(f'[FEED] react error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


# ---------------------------------------------------------------------------
# Comments
# ---------------------------------------------------------------------------

@feed_bp.route('/api/feed/posts/<post_id>/comments', methods=['GET'])
def list_comments(post_id):
    if not _db():
        return _no_db()
    try:
        _, gpost = _get_post(post_id)
        if gpost and not _post_visible_to(gpost, _email()):
            return jsonify({'success': False, 'error': 'Post not found'}), 404
        ref = _post_ref(post_id)
        out = []
        for snap in (ref.collection(COMMENTS_SUBCOLLECTION)
                     .order_by('created_at').stream()):
            item = snap.to_dict() or {}
            item['id'] = snap.id
            out.append(item)
        return jsonify({'success': True, 'comments': out})
    except Exception as e:
        _log(f'[FEED] list_comments error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts/<post_id>/comments', methods=['POST'])
def add_comment(post_id):
    """Add a comment, optionally as a reply to another comment (parent_id).
    Threading is one level deep: replying to a reply attaches to ITS parent,
    so the tree can never nest beyond comment -> replies."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    data = request.json or {}
    body = _clean_str(data.get('body') or '', COMMENT_MAX)
    if not body:
        return jsonify({'success': False, 'error': 'Write a comment first'}), 400
    if _mod.check_text(body):
        return jsonify({'success': False, 'error': 'That comment breaks the house rules (vulgar or explicit language). Please rephrase.'}), 400
    try:
        ref, post = _get_post(post_id)
        if not post:
            return jsonify({'success': False, 'error': 'Post not found'}), 404

        parent_id = (data.get('parent_id') or '').strip() or None
        if parent_id:
            psnap = ref.collection(COMMENTS_SUBCOLLECTION).document(parent_id).get()
            if not psnap.exists:
                return jsonify({'success': False, 'error': 'Comment to reply to was not found'}), 404
            pdata = psnap.to_dict() or {}
            if pdata.get('parent_id'):
                parent_id = pdata['parent_id']   # flatten to one level

        comment = {
            'author_email': email,
            'author_name': _user().get('name') or email.split('@')[0],
            'body': body,
            'parent_id': parent_id,
            'reactions': {},
            'created_at': _now_iso(),
        }
        _, cref = ref.collection(COMMENTS_SUBCOLLECTION).add(comment)
        ref.update({'comment_count': _fx.Increment(1)})
        comment['id'] = cref.id

        # Notifications (all best-effort): post author, replied-to author, mentions.
        actor = comment['author_name']
        excerpt = body[:90] + ('…' if len(body) > 90 else '')
        notify(post.get('author_email'), 'comment',
               f'{actor} commented on your post: “{excerpt}”', post_id, link=f'comment:{post_id}:{cref.id}')
        notify_followers(post, 'comment', f'{actor} commented on a post you follow: “{excerpt}”', post_id)
        if parent_id:
            psnap = ref.collection(COMMENTS_SUBCOLLECTION).document(parent_id).get()
            pauthor = ((psnap.to_dict() or {}).get('author_email') if psnap.exists else '')
            if pauthor and pauthor != post.get('author_email'):
                notify(pauthor, 'reply', f'{actor} replied to your comment: “{excerpt}”', post_id, link=f'comment:{post_id}:{cref.id}')
        _notify_mentions(body, post_id, 'comment')

        return jsonify({'success': True, 'comment': comment})
    except Exception as e:
        _log(f'[FEED] add_comment error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts/<post_id>/comments/<comment_id>/react', methods=['POST'])
def react_to_comment(post_id, comment_id):
    """Toggle the caller on/off a reaction on a single comment (same allowed
    set and same atomic ArrayUnion/Remove pattern as post reactions)."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    reaction = ((request.json or {}).get('reaction') or '').strip()
    if reaction not in ALLOWED_REACTIONS:
        return jsonify({'success': False, 'error': 'Unknown reaction'}), 400
    try:
        cref = _post_ref(post_id).collection(COMMENTS_SUBCOLLECTION).document(comment_id)
        snap = cref.get()
        if not snap.exists:
            return jsonify({'success': False, 'error': 'Comment not found'}), 404
        current = ((snap.to_dict() or {}).get('reactions') or {}).get(reaction, [])
        if email in current:
            cref.update({f'reactions.{reaction}': _fx.ArrayRemove([email])})
        else:
            cref.update({f'reactions.{reaction}': _fx.ArrayUnion([email])})
        fresh = cref.get().to_dict() or {}
        return jsonify({'success': True, 'reactions': fresh.get('reactions', {})})
    except Exception as e:
        _log(f'[FEED] comment react error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts/<post_id>/comments/<comment_id>', methods=['DELETE'])
def delete_comment(post_id, comment_id):
    if not _db():
        return _no_db()
    try:
        ref, post = _get_post(post_id)
        if not post:
            return jsonify({'success': False, 'error': 'Post not found'}), 404
        cref = ref.collection(COMMENTS_SUBCOLLECTION).document(comment_id)
        snap = cref.get()
        if not snap.exists:
            return jsonify({'success': False, 'error': 'Comment not found'}), 404
        comment = snap.to_dict() or {}
        email = _email()
        if not (email and comment.get('author_email') == email) and not _is_editor():
            return jsonify({'success': False, 'error': 'Not allowed'}), 403
        removed = 1
        cref.delete()
        # Replies to a deleted comment go with it (no orphans, exact count).
        for rep in ref.collection(COMMENTS_SUBCOLLECTION).where('parent_id', '==', comment_id).stream():
            rep.reference.delete()
            removed += 1
        ref.update({'comment_count': _fx.Increment(-removed)})
        return jsonify({'success': True, 'removed': removed})
    except Exception as e:
        _log(f'[FEED] delete_comment error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


# ---------------------------------------------------------------------------
# Manual seed + directory
# ---------------------------------------------------------------------------

@feed_bp.route('/api/feed/seed', methods=['POST'])
def manual_seed():
    """Editor-only manual run of the birthday/anniversary seeder. Idempotent
    (auto_key), so re-running is always safe."""
    if not _db():
        return _no_db()
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Editor access required'}), 403
    try:
        created = run_seed()
        return jsonify({'success': True, 'created': created})
    except Exception as e:
        _log(f'[FEED] manual_seed error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/metrics', methods=['GET'])
def feed_metrics():
    """Editor-only success-measure baselines from the platform proposal:
    distinct posters per month, share of issue items sourced from the feed,
    post volume by category, and the current Stand queue size. Computed live
    by scanning collections — fine at internal scale, no denormalized state."""
    if not _db():
        return _no_db()
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Editor access required'}), 403
    try:
        months = {}          # 'YYYY-MM' -> {'posts': n, 'posters': set()}
        categories = {}
        stand_queued = 0
        for snap in _db().collection(POSTS_COLLECTION).stream():
            p = snap.to_dict() or {}
            month = (p.get('created_at') or '')[:7]
            author = (p.get('author_email') or '').lower()
            cat = p.get('category') or 'other'
            categories[cat] = categories.get(cat, 0) + 1
            if p.get('stand') and (p['stand'] or {}).get('queued'):
                stand_queued += 1
            if not month:
                continue
            m = months.setdefault(month, {'posts': 0, 'posters': set(),
                                          'comments': 0, 'reactions': 0,
                                          'cats': {}, 'authors': {}})
            m['posts'] += 1
            m['comments'] += int(p.get('comment_count') or 0)
            m['reactions'] += sum(len(v or []) for v in (p.get('reactions') or {}).values())
            m['cats'][cat] = m['cats'].get(cat, 0) + 1
            # System birthday/anniversary posts don't count as participation.
            if author and author != SYSTEM_AUTHOR_EMAIL:
                m['posters'].add(author)
                label = p.get('author_name') or author
                a = m['authors'].setdefault(author, {'name': label, 'posts': 0})
                a['posts'] += 1

        used_total = 0
        used_from_feed = 0
        queued_open = 0
        for collection in (UPDATE_SUBMISSIONS, CULTURE_SUBMISSIONS):
            for snap in _db().collection(collection).stream():
                d = snap.to_dict() or {}
                status = d.get('status') or 'new'
                if status in USED_STATUSES:
                    used_total += 1
                    if d.get('source') == 'feed':
                        used_from_feed += 1
                elif status == 'new':
                    queued_open += 1

        month_rows = []
        for k, v in sorted(months.items(), reverse=True):
            top = sorted(v['authors'].items(), key=lambda kv: -kv[1]['posts'])[:5]
            month_rows.append({
                'month': k,
                'posts': v['posts'],
                'distinct_posters': len(v['posters']),
                'comments': v['comments'],
                'reactions': v['reactions'],
                'categories': v['cats'],
                'top_contributors': [
                    {'email': em, 'name': a['name'], 'posts': a['posts']} for em, a in top
                ],
            })
        share = round(100.0 * used_from_feed / used_total, 1) if used_total else None
        return jsonify({
            'success': True,
            'months': month_rows,
            'categories': categories,
            'stand_queued': stand_queued,
            'issue_sourcing': {
                'used_total': used_total,
                'used_from_feed': used_from_feed,
                'share_pct': share,
            },
            'queued_open': queued_open,
        })
    except Exception as e:
        _log(f'[FEED] metrics error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/celebrations', methods=['GET'])
def celebrations():
    """The celebrations rail: upcoming birthdays (2 days ahead), today's, and
    belated ones (past 5 days) the viewer has NOT greeted yet. Greeting is
    detected by any comment the viewer left on the celebration post (Send
    wishes writes a comment, so both paths are caught). Anniversaries show
    upcoming/day-of for everyone; PAST ones only for the person's manager."""
    if not _db():
        return _no_db()
    viewer = _email()
    try:
        import datetime as _dt
        today = _deps['now']().date()
        year = today.year

        posts_by_key = {}
        for snap in _db().collection(POSTS_COLLECTION).where('category', '==', 'birthday').stream():
            d = snap.to_dict() or {}
            if d.get('auto_key') and not d.get('hidden'):
                posts_by_key[d['auto_key']] = snap.id

        # Per-person greeting detection: a viewer comment greets a specific
        # celebrant when it contains their first name. A comment naming none
        # of the celebrants is a general wish and greets all of them.
        emails_by_key = {}
        for key in posts_by_key:
            try:
                emails_by_key[key] = key.split('-', 1)[1].rsplit('-', 1)[0].split('+')
            except Exception:
                emails_by_key[key] = []

        first_names = {}
        for e2 in _deps['list_employees']():
            em = (e2.get('email') or '').lower()
            if em:
                first_names[em] = ((e2.get('name') or '').split() or [''])[0].lower()

        _viewer_comments = {}
        def viewer_comment_texts(post_id):
            if post_id not in _viewer_comments:
                texts = []
                for c in _db().collection(f'{POSTS_COLLECTION}/{post_id}/{COMMENTS_SUBCOLLECTION}').stream():
                    cd = c.to_dict() or {}
                    if cd.get('author_email') == viewer:
                        texts.append((cd.get('body') or '').lower())
                _viewer_comments[post_id] = texts
            return _viewer_comments[post_id]

        def viewer_greeted(post_id, person_email=None):
            if not post_id or not viewer:
                return False
            texts = viewer_comment_texts(post_id)
            if not texts:
                return False
            celebrants = []
            for key, pid in posts_by_key.items():
                if pid == post_id:
                    celebrants = [e for e in emails_by_key.get(key, []) if e in first_names]
                    break
            if not person_email or len(celebrants) <= 1:
                return True
            fname = first_names.get(person_email, '')
            for t in texts:
                named = [e for e in celebrants if first_names.get(e) and first_names[e] in t]
                if not named:
                    return True
                if fname and fname in t:
                    return True
            return False

        upcoming, today_list, belated, annivs = [], [], [], []
        employees = [e for e in _deps['list_employees']() if e.get('active') is not False]
        managers = {}
        for e in employees:
            managers[(e.get('email') or '').lower()] = (e.get('manager_email') or '').lower()

        for emp in employees:
            email = (emp.get('email') or '').strip().lower()
            name = emp.get('name') or email.split('@')[0]
            bm, bd = _as_int(emp.get('birthday_month')), _as_int(emp.get('birthday_day'))
            if bm and bd and email != viewer and not emp.get('hide_birthday'):
                try:
                    bdate = _dt.date(year, bm, bd)
                except ValueError:
                    bdate = None
                if bdate:
                    delta = (bdate - today).days
                    post_id = None
                    for key, pid in posts_by_key.items():
                        if key.endswith(f'-{year}') and email in key[len('birthday-'):-len(f'-{year}')].split('+'):
                            post_id = pid
                            break
                    row = {'name': name, 'email': email, 'photo_url': emp.get('photo_url', ''),
                           'date': bdate.isoformat(), 'post_id': post_id}
                    if 0 < delta <= 2:
                        row['in_days'] = delta
                        upcoming.append(row)
                    elif delta == 0 and not viewer_greeted(post_id, email):
                        today_list.append(row)
                    elif -5 <= delta < 0 and post_id and not viewer_greeted(post_id, email):
                        row['days_ago'] = -delta
                        belated.append(row)

            am, ad = _as_int(emp.get('anniversary_month')), _as_int(emp.get('anniversary_day'))
            ay = _as_int(emp.get('anniversary_year'))
            if am and ad and ay and email != viewer:
                try:
                    adate = _dt.date(year, am, ad)
                except ValueError:
                    adate = None
                if adate:
                    adelta = (adate - today).days
                    years = year - ay
                    if years > 0:
                        is_manager = viewer and managers.get(email) == viewer
                        if 0 <= adelta <= 2 or (is_manager and -5 <= adelta < 0):
                            my_ch = _db().collection(CHEERS_COLLECTION).document(
                                f'{year}-{_read_key(email)}-{_read_key(viewer)}').get().exists if viewer else False
                            ch_n = sum(1 for c in _db().collection(CHEERS_COLLECTION).stream()
                                       if (c.to_dict() or {}).get('celebrant') == email and (c.to_dict() or {}).get('year') == year)
                            annivs.append({'name': name, 'email': email,
                                           'photo_url': emp.get('photo_url', ''),
                                           'date': adate.isoformat(), 'years': years,
                                           'in_days': adelta, 'past': adelta < 0,
                                           'cheered': my_ch, 'cheer_count': ch_n})

        upcoming.sort(key=lambda r: r['date'])
        belated.sort(key=lambda r: r['date'], reverse=True)
        annivs.sort(key=lambda r: r['date'])
        return jsonify({'success': True, 'upcoming': upcoming, 'today': today_list,
                        'belated': belated, 'anniversaries': annivs})
    except Exception as e:
        _log(f'[FEED] celebrations error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


# Reasons an editor can pick when removing a post from the Stand lineup.
STAND_REMOVAL_REASONS = (
    'It fits the newsletter better than the Stand',
    'The lineup for this week is already full',
    'It needs a little more detail before presenting',
    'It duplicates another lineup item',
    'It is not a fit for the Stand format',
)


CHATS_COLLECTION = 'chats'


def _thread_id(a, b):
    return '__'.join(sorted([a, b])).replace('@', '_at_').replace('.', '_')


def _roster_has(email):
    email = (email or '').strip().lower()
    if not email:
        return False
    try:
        return any((e.get('email') or '').strip().lower() == email and e.get('active') is not False
                   for e in _deps['list_employees']())
    except Exception:
        return False


def _read_key(email):
    """Emails as Firestore map keys: dots are path separators, so sanitize."""
    return (email or '').replace('@', '_at_').replace('.', '_')


def _thread_unread(tid, thread, email):
    """How many messages in this thread arrived after the viewer last read it."""
    last_read = ((thread.get('reads') or {}).get(_read_key(email))) or ''
    if thread.get('last_from') == email:
        return 0
    if last_read and (thread.get('updated_at') or '') <= last_read:
        return 0
    n = 0
    for m in _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').stream():
        d = m.to_dict() or {}
        if d.get('deliver_at') and not d.get('delivered'):
            continue   # not yet sent as far as anyone but its sender knows
        if d.get('from') != email and (d.get('created_at') or '') > last_read:
            n += 1
    return n


def _gchat_group(tid):
    """gchat__<gid> -> the live group dict, or None."""
    if not tid.startswith('gchat__'):
        return None
    groups_mod = _deps.get('groups')
    if not groups_mod:
        return None
    return groups_mod._load_group(tid[len('gchat__'):])


def _gchat_members(gid):
    groups_mod = _deps.get('groups')
    g = groups_mod._load_group(gid)
    if not g:
        return []
    eg = groups_mod.enrich(g, groups_mod._employees(), '')
    return sorted(set((eg.get('members') or []) + (eg.get('admins') or [])))


def _gchat_threads_for(email):
    """The group chats this person is in: department chats exist on their own
    (while the platform switch is on); a custom group's chat exists once an
    admin created it. Membership always mirrors the group page - people
    added or removed there are added or removed here by the system."""
    groups_mod = _deps.get('groups')
    if not groups_mod or not _db():
        return []
    out = []
    for gid in groups_mod.groups_for(email):
        tid = 'gchat__' + gid
        doc = _db().collection(CHATS_COLLECTION).document(tid).get()
        is_dept = gid.startswith('dept-')
        dept_on = groups_mod.dept_chats_enabled(gid) if is_dept else True
        if is_dept and not dept_on and not doc.exists:
            continue
        if not is_dept and not doc.exists:
            continue
        d = (doc.to_dict() or {}) if doc.exists else {}
        g = groups_mod._load_group(gid) or {}
        out.append({
            'id': tid, 'kind': 'group', 'group_id': gid,
            'name': (g.get('name') or gid) + ' chat',
            'participants': _gchat_members(gid),
            'topics': d.get('topics') or ['General'],
            'updated_at': d.get('updated_at') or '',
            'last_body': d.get('last_body') or '', 'last_from': d.get('last_from') or '',
            'frozen': bool(is_dept and not dept_on),
            'reads': d.get('reads') or {},
        })
    return out


@feed_bp.route('/api/feed/chats/search', methods=['GET'])
def chat_search():
    """?q= searches INSIDE the messages of every thread the viewer is in
    (Dove: keywords in the box, the page, and per thread). Returns the
    matching threads with a snippet each, newest first, capped at 20."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    q = (request.args.get('q') or '').strip().lower()
    if len(q) < 2:
        return jsonify({'success': True, 'hits': []})
    hits = []
    threads = []
    for snap in _db().collection(CHATS_COLLECTION).stream():
        t = snap.to_dict() or {}
        if email in (t.get('participants') or []):
            t['id'] = snap.id
            threads.append(t)
    for t in _gchat_threads_for(email):
        if not any(x['id'] == t['id'] for x in threads):
            threads.append(t)
    for t in threads:
        best = None
        for m in _db().collection(f"{CHATS_COLLECTION}/{t['id']}/messages").stream():
            d = m.to_dict() or {}
            body = (d.get('body') or '')
            if q in body.lower():
                if best is None or (d.get('created_at') or '') > (best.get('created_at') or ''):
                    best = d
        if best:
            i = best['body'].lower().index(q)
            snip = ('...' if i > 40 else '') + best['body'][max(0, i - 40):i + len(q) + 60]
            hits.append({'thread': t['id'], 'name': t.get('name') or t.get('topic') or '',
                         'participants': t.get('participants') or [], 'kind': t.get('kind') or '',
                         'from_name': best.get('from_name') or '', 'snippet': snip,
                         'at': best.get('created_at') or ''})
    hits.sort(key=lambda h: h['at'], reverse=True)
    return jsonify({'success': True, 'hits': hits[:20]})


@feed_bp.route('/api/feed/chats/gchat', methods=['POST'])
def create_gchat():
    """Group and platform admins: {group_id} opens the group's dedicated chat
    for every member (auto-added; membership stays synced to the group)."""
    if not _db():
        return _no_db()
    email = _email()
    groups_mod = _deps.get('groups')
    data = request.json or {}
    gid = (data.get('group_id') or '').strip().lower()
    g = groups_mod._load_group(gid) if groups_mod else None
    if not g:
        return jsonify({'success': False, 'error': 'Group not found'}), 404
    eg = groups_mod.enrich(g, groups_mod._employees(), email)
    if email not in (eg.get('admins') or []) and not groups_mod.is_platform_admin():
        return jsonify({'success': False, 'error': 'Group admins and platform admins only'}), 403
    tid = 'gchat__' + gid
    ref = _db().collection(CHATS_COLLECTION).document(tid)
    if not ref.get().exists:
        ref.set({'kind': 'group', 'group_id': gid, 'name': (g.get('name') or gid) + ' chat',
                 'participants': _gchat_members(gid), 'topics': ['General'],
                 'created_by': email, 'created_at': _now_iso(), 'updated_at': _now_iso(),
                 'last_body': '', 'last_from': email})
        groups_mod.log_action(gid, 'group_chat_created', tid)
        for m in _gchat_members(gid):
            if m != email:
                notify(m, 'message', f'{_user().get("name") or email} opened the {g.get("name")} group chat.', thread=tid)
    return jsonify({'success': True, 'thread': tid})


@feed_bp.route('/api/feed/chats/react', methods=['POST'])
def chat_react():
    """{thread, message_id, reaction}: toggle one of the six sparks on a chat
    message (participants only; same set as posts, D6-31)."""
    if not _db():
        return _no_db()
    email = _email()
    data = request.json or {}
    tid = (data.get('thread') or '').strip()
    mid = (data.get('message_id') or '').strip()
    rx = (data.get('reaction') or '').strip()
    if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid) or not _re.fullmatch(r'[A-Za-z0-9_-]{1,80}', mid):
        return jsonify({'success': False, 'error': 'Bad id'}), 400
    if rx not in ('heart', 'clap', 'celebrate', 'laugh', 'sparkle', 'wow'):
        return jsonify({'success': False, 'error': 'Unknown reaction'}), 400
    snap = _db().collection(CHATS_COLLECTION).document(tid).get()
    gch = _gchat_group(tid)
    t = snap.to_dict() or {}
    parts = _gchat_members(tid[len('gchat__'):]) if gch else (t.get('participants') or [])
    if email not in parts:
        return jsonify({'success': False, 'error': 'Not your conversation'}), 403
    mref = _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').document(mid)
    msnap = mref.get()
    if not msnap.exists:
        return jsonify({'success': False, 'error': 'Message not found'}), 404
    mdoc = msnap.to_dict() or {}
    rxs = mdoc.get('reactions') or {}
    who = [x for x in (rxs.get(rx) or []) if isinstance(x, str)]
    who = [x for x in who if x != email] if email in who else who + [email]
    rxs[rx] = who
    mref.update({'reactions': rxs})
    return jsonify({'success': True, 'reactions': rxs})


@feed_bp.route('/api/feed/chats/photo', methods=['POST'])
def chat_photo():
    """{thread, url}: set a group conversation's picture (members only; the
    url must come from the media pipeline)."""
    if not _db():
        return _no_db()
    email = _email()
    data = request.json or {}
    tid = (data.get('thread') or '').strip()
    url = (data.get('url') or '').strip()
    if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid):
        return jsonify({'success': False, 'error': 'Bad thread id'}), 400
    if url and not (url.startswith('https://storage.googleapis.com/') or url.startswith('/static/') or url.startswith('data:image/')):
        return jsonify({'success': False, 'error': 'That picture did not come from the uploader'}), 400
    snap = _db().collection(CHATS_COLLECTION).document(tid).get()
    gch = _gchat_group(tid)
    t = snap.to_dict() or {}
    if not (t.get('kind') == 'group' or gch):
        return jsonify({'success': False, 'error': 'Only group conversations have a picture'}), 400
    parts = _gchat_members(tid[len('gchat__'):]) if gch else (t.get('participants') or [])
    if email not in parts:
        return jsonify({'success': False, 'error': 'Not your conversation'}), 403
    _db().collection(CHATS_COLLECTION).document(tid).set({'photo': url, 'kind': 'group'}, merge=True)
    return jsonify({'success': True})


@feed_bp.route('/api/feed/chats/members', methods=['POST'])
def chat_members():
    """Hand-made group conversations: {thread, add: [emails], remove: [emails]}.
    Group-page chats (gchat__*) refuse - their membership follows the group."""
    if not _db():
        return _no_db()
    email = _email()
    data = request.json or {}
    tid = (data.get('thread') or '').strip()
    if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid):
        return jsonify({'success': False, 'error': 'Bad thread id'}), 400
    if tid.startswith('gchat__'):
        return jsonify({'success': False, 'error': 'This chat follows its group page: add or remove people there and the chat updates itself'}), 400
    snap = _db().collection(CHATS_COLLECTION).document(tid).get()
    if not snap.exists:
        return jsonify({'success': False, 'error': 'That conversation no longer exists'}), 404
    t = snap.to_dict() or {}
    if t.get('kind') != 'group':
        return jsonify({'success': False, 'error': 'Only group conversations have a member list'}), 400
    parts = [x for x in (t.get('participants') or []) if isinstance(x, str)]
    if email not in parts and not _is_editor():
        return jsonify({'success': False, 'error': 'Not your conversation'}), 403
    owner = (t.get('owner') or '').lower()
    # Handing the chat over (D7-36): {transfer: email} by the current owner
    # (or an editor); a chat without an owner treats its creator list head
    # as free-for-all until someone takes it.
    transfer = (data.get('transfer') or '').strip().lower()
    if transfer:
        if owner and email != owner and not _is_editor():
            return jsonify({'success': False, 'error': 'Only the chat admin can hand it over'}), 403
        if transfer not in parts:
            return jsonify({'success': False, 'error': 'Pick a current member'}), 400
        _db().collection(CHATS_COLLECTION).document(tid).set({'owner': transfer, 'updated_at': _now_iso()}, merge=True)
        notify(transfer, 'message', f'{_user().get("name") or email} made you the admin of {t.get("name") or "the group chat"}.', None, thread=tid)
        return jsonify({'success': True, 'owner': transfer})
    add = [x.strip().lower() for x in data.get('add', []) if isinstance(x, str) and x.strip()]
    remove = [x.strip().lower() for x in data.get('remove', []) if isinstance(x, str)]
    if remove and owner and email != owner and not _is_editor():
        if remove != [email]:   # leaving is always allowed
            return jsonify({'success': False, 'error': 'Only the chat admin removes members'}), 403
    for a in add:
        if not _roster_has(a):
            return jsonify({'success': False, 'error': f'{a} is not on the directory'}), 400
    parts = sorted(set([x for x in parts if x not in remove] + add))
    if len(parts) < 2:
        return jsonify({'success': False, 'error': 'A conversation needs at least two people'}), 400
    _db().collection(CHATS_COLLECTION).document(tid).set({'participants': parts, 'updated_at': _now_iso()}, merge=True)
    who = _user().get('name') or email
    for a in add:
        notify(a, 'message', f'{who} added you to {t.get("name") or "a group conversation"}.', thread=tid)
    return jsonify({'success': True, 'participants': parts})


def _deliver_due_chat(tid):
    """Surface scheduled chat messages whose moment arrived: stamp the thread
    preview and notify exactly as a live send would have. Runs from the
    thread list and from opening a thread; cheap because only threads flagged
    `sched_pending` are ever swept."""
    tref = _db().collection(CHATS_COLLECTION).document(tid)
    tsnap = tref.get()
    if not tsnap.exists:
        return
    t = tsnap.to_dict() or {}
    if not t.get('sched_pending'):
        return
    now = _now_iso()
    pending_left = False
    parts = [p for p in (t.get('participants') or []) if isinstance(p, str)]
    if tid.startswith('gchat__'):
        parts = _gchat_members(tid[len('gchat__'):])
    for m in _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').stream():
        d = m.to_dict() or {}
        da = d.get('deliver_at')
        if not da or d.get('delivered'):
            continue
        if da > now:
            pending_left = True
            continue
        _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').document(m.id).update({'delivered': True})
        s_email = (d.get('from') or '').lower()
        s_name = d.get('from_name') or s_email
        s_body = d.get('body') or ''
        preview = (s_body or 'a message')[:80] + ('...' if len(s_body) > 80 else '')
        tref.set({'updated_at': da, 'last_body': s_body[:120], 'last_from': s_email}, merge=True)
        recipients = [p for p in parts if p != s_email]
        mentioned = set()
        if s_body and ('@' in s_body):
            low = s_body.lower()
            if _re.search(r'@(all|everyone)\b', low):
                mentioned.update(recipients)
            else:
                for r in recipients:
                    rec_emp = next((e for e in _deps['list_employees']() if (e.get('email') or '').lower() == r), None)
                    first = ((rec_emp or {}).get('name') or r).split(' ')[0].lower()
                    if first and ('@' + first) in low:
                        mentioned.add(r)
        for r in recipients:
            if r in mentioned:
                notify(r, 'mention', s_name + ' mentioned you in a chat: ' + preview, thread=tid)
            else:
                notify(r, 'message', s_name + ' sent you a message: ' + preview, thread=tid)
    if not pending_left:
        tref.set({'sched_pending': False}, merge=True)


@feed_bp.route('/api/feed/chats', methods=['GET'])
def list_chats():
    """My message threads, newest first. Editors additionally see every
    thread (admin visibility is a stated platform rule, shown in the UI)."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    editor = _is_editor()
    out = []
    threads_with_unread = 0
    groups_mod_l = _deps.get('groups')
    for snap in _db().collection(CHATS_COLLECTION).stream():
        t = snap.to_dict() or {}
        if t.get('sched_pending'):
            _deliver_due_chat(snap.id)
            t = (_db().collection(CHATS_COLLECTION).document(snap.id).get().to_dict() or {})
        # A group-page chat doc is only a shell (reads, photo, topics): its
        # identity and membership always come from the group page itself.
        if snap.id.startswith('gchat__') and groups_mod_l:
            gid_l = snap.id[len('gchat__'):]
            g_l = groups_mod_l._load_group(gid_l)
            if not g_l:
                continue
            t['kind'] = 'group'
            t['name'] = t.get('name') or ((g_l.get('name') or gid_l) + ' chat')
            t['participants'] = _gchat_members(gid_l)
            t['group_id'] = gid_l
        parts = t.get('participants') or []
        if email in parts or editor:
            t['id'] = snap.id
            t['mine'] = email in parts
            t['unread'] = _thread_unread(snap.id, t, email) if email in parts else 0
            if t['unread']:
                threads_with_unread += 1
            t.pop('reads', None)
            out.append(t)
    seen_ids = set(t['id'] for t in out)
    for t in _gchat_threads_for(email):
        if t['id'] in seen_ids:
            continue
        t['mine'] = True
        t['unread'] = _thread_unread(t['id'], t, email)
        if t['unread']:
            threads_with_unread += 1
        t.pop('reads', None)
        out.append(t)
    out.sort(key=lambda x: x.get('updated_at', ''), reverse=True)
    return jsonify({'success': True, 'threads': out, 'is_editor': editor,
                    'threads_with_unread': threads_with_unread})


@feed_bp.route('/api/feed/chats/messages', methods=['GET'])
def chat_messages():
    if not _db():
        return _no_db()
    email = _email()
    tid = (request.args.get('thread') or '').strip()
    if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid):
        return jsonify({'success': False, 'error': 'Bad thread id'}), 400
    _deliver_due_chat(tid)
    snap = _db().collection(CHATS_COLLECTION).document(tid).get()
    gch = _gchat_group(tid)
    if not snap.exists and not gch:
        return jsonify({'success': True, 'messages': []})
    t = snap.to_dict() or {}
    if gch:
        t.setdefault('kind', 'group')
        t.setdefault('name', (gch.get('name') or '') + ' chat')
        t['participants'] = _gchat_members(gch.get('id') or tid[len('gchat__'):])
    parts = t.get('participants') or []
    if email not in parts and not _is_editor():
        return jsonify({'success': False, 'error': 'Not your conversation'}), 403
    # Opening the thread reads it: stamp the viewer's read marker.
    if email in parts:
        _db().collection(CHATS_COLLECTION).document(tid).set(
            {'reads': {_read_key(email): _now_iso()}}, merge=True)
    msgs = []
    for m in _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').order_by('created_at').stream():
        d = m.to_dict() or {}
        d['id'] = m.id
        # A scheduled message that has not fired yet exists only for its
        # sender (shown with its "sends later" note).
        if d.get('deliver_at') and not d.get('delivered') and (d.get('from') or '').lower() != email:
            continue
        if isinstance(d.get('poll'), dict):
            d['poll'] = poll_view({'poll': d['poll']}, email)['poll']
        msgs.append(d)
    return jsonify({'success': True, 'messages': msgs, 'participants': parts,
                    'topic': t.get('topic'), 'kind': t.get('kind'), 'name': t.get('name') or '', 'photo': t.get('photo') or '',
                    'topics': t.get('topics') or (['General'] if t.get('kind') == 'group' else []),
                    'owner': (t.get('owner') or '').lower(),
                    'post_id': t.get('post_id')})


@feed_bp.route('/api/feed/chats/send', methods=['POST'])
def chat_send():
    """Send into a 1:1 thread (by 'to') or an existing thread — group threads
    included — by 'thread'. An editor replying to a thread they can see but
    are not in joins its participants (admin visibility, made explicit)."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    data = request.json or {}
    to = data.get('to') if isinstance(data.get('to'), str) else ''
    to = to.strip().lower()
    # Group chats (D4-33): `to` may be a list of teammates; the same set of
    # people always maps to the SAME group (Slack-style), and the caller is
    # told when that happened (`existing: true`). `topic` names a thread
    # inside the group ("General" by default), so one group can hold
    # several conversations.
    to_list = []
    if isinstance(data.get('to'), list):
        to_list = sorted(set(x.strip().lower() for x in data['to'] if isinstance(x, str) and x.strip() and x.strip().lower() != email))
    tid_in = data.get('thread') if isinstance(data.get('thread'), str) else ''
    tid_in = tid_in.strip()
    topic_in = _clean_str(data.get('topic') or '', 60)
    group_name = _clean_str(data.get('name') or '', 60)
    body = _clean_str(data.get('body') or '', 2000)
    # Sharing a post (D5): the message carries the post as a card, built
    # server-side; each send counts on the post's share counter.
    share_pid = (data.get('post_id') or '').strip() if isinstance(data.get('post_id'), str) else ''
    post_card = None
    shared = None
    if share_pid:
        if not _re.fullmatch(r'[A-Za-z0-9_-]{1,80}', share_pid):
            return jsonify({'success': False, 'error': 'Bad post id'}), 400
        _, shared = _get_post(share_pid)
        if not shared:
            return jsonify({'success': False, 'error': 'That post no longer exists'}), 404
        if not _post_visible_to(shared, email):
            return jsonify({'success': False, 'error': 'That post no longer exists'}), 404
        snip = (shared.get('body') or '')[:140]
        post_card = {'id': share_pid, 'title': shared.get('title') or '',
                     'author_name': shared.get('author_name') or shared.get('author_email') or '',
                     'snip': snip + ('...' if len(shared.get('body') or '') > 140 else '')}
    # Chat parity (D7): polls and schedule-send ride chats like they ride
    # posts. A scheduled message stays the sender's secret until the moment
    # arrives - no thread preview, no unread, no notification before then.
    poll_in = data.get('poll') if isinstance(data.get('poll'), dict) else None
    chat_poll = None
    if poll_in:
        p_opts = [_clean_str(o, 80) for o in (poll_in.get('options') or []) if isinstance(o, str) and _clean_str(o, 80)]
        p_q = _clean_str(poll_in.get('question'), 200)
        if len(p_opts) < 2 or len(p_opts) > 8:
            return jsonify({'success': False, 'error': 'A poll needs 2 to 8 options'}), 400
        chat_poll = {'question': p_q, 'options': p_opts, 'anonymous': _truthy(poll_in.get('anonymous')),
                     'votes': {str(i): [] for i in range(len(p_opts))}, 'closed': False}
    deliver_at = (data.get('deliver_at') or '').strip() if isinstance(data.get('deliver_at'), str) else ''
    if deliver_at:
        if not _re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?', deliver_at):
            return jsonify({'success': False, 'error': 'deliver_at must be YYYY-MM-DDTHH:MM'}), 400
        from datetime import datetime as _dt, timedelta as _td
        try:
            when = _dt.fromisoformat(deliver_at)
            now_local = _dt.fromisoformat(_now_iso()[:16])
            if when < now_local + _td(minutes=15):
                return jsonify({'success': False, 'error': 'Pick a time at least 15 minutes from now. Anything closer, just send it.'}), 400
        except ValueError:
            return jsonify({'success': False, 'error': 'deliver_at must be a real date and time'}), 400
    sched = bool(deliver_at)
    if not body and not post_card and not chat_poll and not _clean_media(data.get('media')):
        return jsonify({'success': False, 'error': 'Write a message first'}), 400
    if _mod.check_text(body + ' ' + ((poll_in or {}).get('question') or '')):
        return jsonify({'success': False, 'error': 'That message breaks the house rules (vulgar or explicit language). Please rephrase.'}), 400
    existing = False
    if to_list:
        for p in to_list:
            if not _roster_has(p):
                return jsonify({'success': False, 'error': f'{p} is not on the directory'}), 400
        if len(to_list) == 1:
            to = to_list[0]
        else:
            parts = sorted(set(to_list + [email]))
            tid_in = 'grp__' + '__'.join(_read_key(x) for x in parts)
            if len(tid_in) > 200:
                tid_in = 'grp__' + hashlib.sha1('|'.join(parts).encode()).hexdigest()
            gsnap = _db().collection(CHATS_COLLECTION).document(tid_in).get()
            existing = gsnap.exists
            if not existing:
                _db().collection(CHATS_COLLECTION).document(tid_in).set({
                    'participants': parts, 'kind': 'group', 'name': group_name or '',
                    'topics': ['General'], 'created_by': email, 'owner': email,
                    'created_at': _now_iso(),
                    'updated_at': _now_iso(), 'last_body': '', 'last_from': email,
                })
    preview = (body or 'a post')[:80] + ('...' if len(body) > 80 else '')
    sender = _user().get('name') or email

    if tid_in and not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid_in):
        return jsonify({'success': False, 'error': 'Bad thread id'}), 400
    if to and not _roster_has(to):
        return jsonify({'success': False, 'error': 'Pick a teammate from the directory'}), 400
    if tid_in:
        snap = _db().collection(CHATS_COLLECTION).document(tid_in).get()
        gch = _gchat_group(tid_in)
        if not snap.exists and not gch:
            return jsonify({'success': False, 'error': 'That conversation no longer exists'}), 404
        t = snap.to_dict() or {}
        if gch:
            gid_g = tid_in[len('gchat__'):]
            groups_mod_c = _deps.get('groups')
            if gid_g.startswith('dept-') and not groups_mod_c.dept_chats_enabled(gid_g):
                return jsonify({'success': False, 'error': 'Department group chats are switched off by a platform admin. The history stays readable.'}), 403
            t.setdefault('kind', 'group')
            t.setdefault('name', (gch.get('name') or gid_g) + ' chat')
            t['participants'] = _gchat_members(gid_g)
            if not snap.exists:
                _db().collection(CHATS_COLLECTION).document(tid_in).set({
                    'kind': 'group', 'group_id': gid_g, 'name': t['name'],
                    'participants': t['participants'], 'topics': ['General'],
                    'created_by': email, 'created_at': _now_iso(), 'updated_at': _now_iso(),
                })
        parts = list(t.get('participants') or [])
        if email not in parts:
            if not _is_editor():
                return jsonify({'success': False, 'error': 'Not your conversation'}), 403
            parts = sorted(set(parts + [email]))
        tid = tid_in
        recipients = [p for p in parts if p != email]
        _tmeta = {'participants': parts}
        if not sched:
            # A share with no words still IS a conversation: the preview
            # says so instead of an empty string that hides the thread
            # from every list (QA2-B-4).
            _tmeta.update({'updated_at': _now_iso(), 'last_body': body[:120] or ('Shared a post' if post_card else ''), 'last_from': email})
        _db().collection(CHATS_COLLECTION).document(tid).set(_tmeta, merge=True)
        topic = t.get('topic')
        if t.get('kind') == 'group' and topic_in:
            topics = [x for x in (t.get('topics') or ['General']) if isinstance(x, str)]
            if topic_in not in topics:
                topics.append(topic_in)
                _db().collection(CHATS_COLLECTION).document(tid).set({'topics': topics}, merge=True)
        note = (sender + (' replied in "' + topic + '": ' if topic
                          else (' in ' + (t.get('name') or 'your group') + (' (' + topic_in + ')' if topic_in else '') + ': ' if t.get('kind') == 'group' else ' sent you a message: ')) + preview)
    else:
        if not to or to == email:
            return jsonify({'success': False, 'error': 'Pick a teammate to message'}), 400
        tid = _thread_id(email, to)
        recipients = [to]
        _tmeta = {'participants': sorted([email, to])}
        if not sched:
            _tmeta.update({'updated_at': _now_iso(), 'last_body': body[:120] or ('Shared a post' if post_card else ''), 'last_from': email})
        _db().collection(CHATS_COLLECTION).document(tid).set(_tmeta, merge=True)
        note = sender + (' sent you a post: ' if post_card and not body else ' sent you a message: ') + preview

    # A members-only or hidden post never travels to someone who cannot see
    # it on the feed (the card would leak the content).
    if post_card:
        blocked = [r for r in recipients if not _post_visible_to(shared, r)]
        if blocked:
            names = ', '.join(sorted((next((e.get('name') for e in _deps['list_employees']() if (e.get('email') or '').lower() == b), b) or b) for b in blocked))
            return jsonify({'success': False, 'error': f'{names} cannot see that post (it is members-only), so it cannot be shared with them. Post it to everyone - shown in the group - and share that instead.'}), 400
    msg_doc = {
        'from': email,
        'from_name': sender,
        'body': body,
        'topic': topic_in or '',
        'created_at': _now_iso(),
    }
    # Photos, GIFs and stickers ride chats like they ride posts (D7-36).
    chat_media = _clean_media(data.get('media'))
    if chat_media:
        msg_doc['media'] = chat_media[:4]
    # Replying to a message (D6-31): the reply carries the original's id and
    # a server-built snippet, so tapping the quote can jump back to it.
    reply_to = (data.get('reply_to') or '').strip() if isinstance(data.get('reply_to'), str) else ''
    if reply_to:
        rsnap = _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').document(reply_to).get()
        if rsnap.exists:
            rdoc = rsnap.to_dict() or {}
            msg_doc['reply_to'] = reply_to
            msg_doc['reply_from'] = rdoc.get('from_name') or rdoc.get('from') or ''
            msg_doc['reply_snip'] = (rdoc.get('body') or ('a post' if rdoc.get('post_card') else ''))[:90]
    if post_card:
        msg_doc['post_card'] = post_card
    if chat_poll:
        msg_doc['poll'] = chat_poll
    if sched:
        msg_doc['deliver_at'] = deliver_at
        msg_doc['delivered'] = False
        msg_doc['created_at'] = deliver_at
    _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').add(msg_doc)
    if sched:
        # The thread knows a delivery is pending; the sweeps look only here.
        _db().collection(CHATS_COLLECTION).document(tid).set({'sched_pending': True}, merge=True)
    if post_card:
        # The counter counts conversations reached, not repeat sends: one
        # per (sender, thread), so it cannot be inflated by re-sending.
        try:
            ref, shared2 = _get_post(share_pid)
            keys = [k for k in (shared2.get('share_keys') or []) if isinstance(k, str)]
            my_key = email + '|' + tid
            if my_key not in keys:
                ref.update({'share_count': int(shared2.get('share_count') or 0) + 1,
                            'share_keys': (keys + [my_key])[-500:]})
        except Exception:
            pass
    # Sending is reading: the sender is caught up with their own thread.
    _db().collection(CHATS_COLLECTION).document(tid).set(
        {'reads': {_read_key(email): _now_iso()}}, merge=True)
    # @mentions inside chats: @all / @everyone reaches the whole thread;
    # @firstname (a member's) reaches that member, even with notifications
    # otherwise quiet.
    mentioned = set()
    if body and ('@' in body):
        low = body.lower()
        if _re.search(r'@(all|everyone)\b', low):
            mentioned.update(recipients)
        else:
            for r in recipients:
                rec_emp = next((e for e in _deps['list_employees']() if (e.get('email') or '').lower() == r), None)
                first = ((rec_emp or {}).get('name') or r).split(' ')[0].lower()
                if first and ('@' + first) in low:
                    mentioned.add(r)
    if not sched:
        for r in recipients:
            if r in mentioned:
                notify(r, 'mention', sender + ' mentioned you in a chat: ' + preview, thread=tid)
            else:
                notify(r, 'message', note, thread=tid)
    return jsonify({'success': True, 'thread': tid, 'existing': existing, 'scheduled': sched})


@feed_bp.route('/api/feed/chats/poll', methods=['POST'])
def chat_poll_act():
    """Vote on (or close) a poll inside a chat message. Body {thread, mid,
    option: int} to vote (null retracts), {close: true} / {open: true} by the
    poll's sender or an editor. Participants only."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    data = request.get_json(silent=True) or {}
    tid = (data.get('thread') or '').strip() if isinstance(data.get('thread'), str) else ''
    mid = (data.get('mid') or '').strip() if isinstance(data.get('mid'), str) else ''
    if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid) or not _re.fullmatch(r'[A-Za-z0-9_-]{1,80}', mid):
        return jsonify({'success': False, 'error': 'Bad id'}), 400
    tsnap = _db().collection(CHATS_COLLECTION).document(tid).get()
    gch = _gchat_group(tid)
    t = tsnap.to_dict() or {}
    parts = _gchat_members(tid[len('gchat__'):]) if gch else (t.get('participants') or [])
    if email not in parts and not _is_editor():
        return jsonify({'success': False, 'error': 'Not your conversation'}), 403
    mref = _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').document(mid)
    msnap = mref.get()
    if not msnap.exists:
        return jsonify({'success': False, 'error': 'Message not found'}), 404
    d = msnap.to_dict() or {}
    poll = d.get('poll')
    if not isinstance(poll, dict):
        return jsonify({'success': False, 'error': 'No poll on this message'}), 404
    if 'close' in data or 'open' in data:
        if (d.get('from') or '').lower() != email and not _is_editor():
            return jsonify({'success': False, 'error': 'Only the sender closes their poll'}), 403
        poll['closed'] = _truthy(data.get('close')) and not _truthy(data.get('open'))
        mref.update({'poll': poll})
        return jsonify({'success': True, 'poll': poll_view({'poll': poll}, email)['poll']})
    if poll.get('closed'):
        return jsonify({'success': False, 'error': 'This poll is closed'}), 409
    opt = data.get('option')
    n = len(poll.get('options') or [])
    if opt is not None and not (isinstance(opt, int) and 0 <= opt < n):
        return jsonify({'success': False, 'error': 'Pick one of the options'}), 400
    votes = {k: [v for v in vs if v != email] for k, vs in (poll.get('votes') or {}).items()}
    for i in range(n):
        votes.setdefault(str(i), [])
    if opt is not None:
        votes[str(opt)].append(email)
    poll['votes'] = votes
    mref.update({'poll': poll})
    return jsonify({'success': True, 'poll': poll_view({'poll': poll}, email)['poll']})


CHEERS_COLLECTION = 'anniversary_cheers'


def _anniv_window(emp, today):
    """The celebrant's active anniversary window this year: -5..+2 days.
    Returns (active, years, iso_date) for the roster record."""
    import datetime as _dtmod
    am, ad, ay = _as_int(emp.get('anniversary_month')), _as_int(emp.get('anniversary_day')), _as_int(emp.get('anniversary_year'))
    if not (am and ad and ay):
        return False, 0, None
    try:
        adate = _dtmod.date(today.year, am, ad)
    except ValueError:
        return False, 0, None
    delta = (adate - today).days
    years = today.year - ay
    return (years > 0 and -5 <= delta <= 2), years, adate.isoformat()


@feed_bp.route('/api/feed/cheer', methods=['POST'])
def cheer_anniversary():
    """Cake-day style (D8-05): one click celebrates a teammate's work
    anniversary. Idempotent per (celebrant, sender, year). The celebrant
    gets ONE accumulating notification ('<name> celebrated your work
    anniversary' -> 'N teammates celebrated...') that re-alerts on each new
    cheer; the client rains confetti for the delta."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    data = request.get_json(silent=True) or {}
    target = (data.get('email') or '').strip().lower() if isinstance(data.get('email'), str) else ''
    if not target or target == email:
        return jsonify({'success': False, 'error': 'Pick a teammate to celebrate'}), 400
    emp = next((e for e in _deps['list_employees']() if (e.get('email') or '').lower() == target), None)
    if not emp:
        return jsonify({'success': False, 'error': 'They are not on the directory'}), 404
    today = _deps['now']().date()
    active, years, adate = _anniv_window(emp, today)
    if not active:
        return jsonify({'success': False, 'error': 'Their work anniversary window is not open right now'}), 400
    cid = f'{today.year}-{_read_key(target)}-{_read_key(email)}'
    ref = _db().collection(CHEERS_COLLECTION).document(cid)
    fresh = not ref.get().exists
    ref.set({'celebrant': target, 'from': email,
             'from_name': _user().get('name') or email,
             'year': today.year, 'at': _now_iso()})
    cheers = [c.to_dict() for c in _db().collection(CHEERS_COLLECTION).stream()
              if (c.to_dict() or {}).get('celebrant') == target and (c.to_dict() or {}).get('year') == today.year]
    count = len(cheers)
    if fresh:
        first = sorted(cheers, key=lambda c: c.get('at', ''))[-1]
        text = (f'{first.get("from_name")} celebrated your work anniversary'
                if count == 1 else f'{count} teammates celebrated your work anniversary')
        # ONE accumulating notification per (celebrant, year): re-set the same
        # doc so the count grows and it re-alerts, instead of 20 rows for 20
        # cheers (Dove's ruling).
        _db().collection(NOTIFICATIONS_COLLECTION).document(f'cheer-{today.year}-{_read_key(target)}').set({
            'user_email': target, 'type': 'cheer',
            'actor_name': _user().get('name') or email,
            'link': '', 'text': text, 'post_id': None, 'thread': None,
            'read': False, 'count': count, 'created_at': _now_iso(),
        })
    return jsonify({'success': True, 'cheered': True, 'count': count})


@feed_bp.route('/api/feed/cheers', methods=['GET'])
def list_cheers():
    """Who celebrated a teammate this year (default: me). Returns the window
    state for the button, the rows for the who-dialog, and whether the
    caller already cheered."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    target = (request.args.get('email') or email).strip().lower()
    emp = next((e for e in _deps['list_employees']() if (e.get('email') or '').lower() == target), None)
    if not emp:
        return jsonify({'success': False, 'error': 'They are not on the directory'}), 404
    today = _deps['now']().date()
    active, years, adate = _anniv_window(emp, today)
    rows = sorted([c.to_dict() for c in _db().collection(CHEERS_COLLECTION).stream()
                   if (c.to_dict() or {}).get('celebrant') == target and (c.to_dict() or {}).get('year') == today.year],
                  key=lambda c: c.get('at', ''), reverse=True)
    return jsonify({'success': True, 'active': active, 'years': years, 'date': adate,
                    'count': len(rows), 'mine': any(c.get('from') == email for c in rows),
                    'cheers': [{'name': c.get('from_name'), 'email': c.get('from'), 'at': c.get('at')} for c in rows]})


@feed_bp.route('/api/feed/dispute', methods=['POST'])
def dispute():
    """Author-initiated dispute over a curation decision (Stand removal or
    not-included). Opens a real Messages thread between the author and every
    editor — the full ticket lives in-platform — and notifies the editors."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    data = request.json or {}
    message = _clean_str(data.get('message') or '', 600)
    post_id = (data.get('post_id') or '').strip() if isinstance(data.get('post_id'), str) else ''
    about = 'Stand removal' if data.get('about') == 'stand_removed' else 'newsletter decision'
    if len(message) < 3:
        return jsonify({'success': False, 'error': 'Write a short message first'}), 400
    if not _re.fullmatch(r'[A-Za-z0-9_-]{1,80}', post_id):
        return jsonify({'success': False, 'error': 'Bad post id'}), 400
    _, dpost = _get_post(post_id)
    if not dpost:
        return jsonify({'success': False, 'error': 'Post not found'}), 404
    if (dpost.get('author_email') or '').lower() != email and not _is_editor():
        return jsonify({'success': False, 'error': 'You can only dispute decisions about your own posts'}), 403
    if not _deps.get('rate_ok', lambda *a: True)('dispute:' + email, 5, 3600):
        return jsonify({'success': False, 'error': 'Too many disputes this hour'}), 429
    author = _user().get('name') or email
    editors = list(_deps.get('editor_emails', lambda: [])())

    # One thread per (author, post): reopening the same dispute continues the
    # existing conversation instead of forking a new one.
    safe = email.replace('@', '_at_').replace('.', '_')
    tid = 'dispute__' + safe + '__' + (post_id or _now_iso()[:10])
    doc = _db().collection(CHATS_COLLECTION).document(tid)
    existing = doc.get()
    doc.set({
        'participants': sorted(set([email] + editors)),
        'topic': author.split(' ')[0] + "'s dispute: " + about,
        'kind': 'dispute',
        'post_id': post_id,
        'updated_at': _now_iso(),
        'last_body': message[:120],
        'last_from': email,
    }, merge=True)
    _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').add({
        'from': email,
        'from_name': author,
        'body': message,
        'created_at': _now_iso(),
    })
    verb = ' continues a dispute over a ' if existing.exists else ' disputes a '
    for ed in editors:
        notify(ed, 'dispute', author + verb + about + ': ' + message, post_id,
               actor_name=author, thread=tid)
    return jsonify({'success': True, 'thread': tid})


@feed_bp.route('/api/feed/posts/<post_id>/vote', methods=['POST'])
def vote_poll(post_id):
    """{option: index} casts or moves the caller's single vote; {option: null}
    withdraws it. Anonymous or not applies to every voter alike."""
    if not _db():
        return _no_db()
    if not _valid_id(post_id):
        return jsonify({'success': False, 'error': 'Bad post id'}), 400
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    try:
        ref, post = _get_post(post_id)
        if not post or not isinstance(post.get('poll'), dict):
            return jsonify({'success': False, 'error': 'No poll on this post'}), 404
        poll = post['poll']
        if poll.get('closed'):
            return jsonify({'success': False, 'error': 'This poll is closed'}), 409
        body = request.get_json(silent=True) or {}
        opt = body.get('option')
        n = len(poll.get('options') or [])
        if opt is not None and not (isinstance(opt, int) and 0 <= opt < n):
            return jsonify({'success': False, 'error': 'Pick one of the options'}), 400
        votes = {k: [v for v in vs if v != email] for k, vs in (poll.get('votes') or {}).items()}
        for i in range(n):
            votes.setdefault(str(i), [])
        if opt is not None:
            votes[str(opt)].append(email)
        poll['votes'] = votes
        ref.update({'poll': poll})
        post['poll'] = poll
        return jsonify({'success': True, 'poll': poll_view(post, email)['poll']})
    except Exception as e:
        _log(f'[FEED] vote error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts/<post_id>/poll/close', methods=['POST'])
def close_poll(post_id):
    """Author or editor closes (or reopens with {open: true}) the poll."""
    if not _db():
        return _no_db()
    ref, post = _get_post(post_id)
    if not post or not isinstance(post.get('poll'), dict):
        return jsonify({'success': False, 'error': 'No poll on this post'}), 404
    if not _can_touch(post):
        return jsonify({'success': False, 'error': 'Not allowed'}), 403
    body = request.get_json(silent=True) or {}
    poll = post['poll']
    poll['closed'] = not _truthy(body.get('open'))
    ref.update({'poll': poll})
    return jsonify({'success': True, 'closed': poll['closed']})


@feed_bp.route('/api/feed/posts/<post_id>/follow', methods=['POST'])
def follow_post(post_id):
    """Toggle 'Also notify me about this post' for the caller. Body {on: bool};
    returns {following}. Authors are always notified and cannot follow."""
    if not _db():
        return _no_db()
    if not _valid_id(post_id):
        return jsonify({'success': False, 'error': 'Bad post id'}), 400
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    try:
        ref, post = _get_post(post_id)
        if post and not _post_visible_to(post, email):
            return jsonify({'success': False, 'error': 'Post not found'}), 404
        if not post:
            return jsonify({'success': False, 'error': 'Post not found'}), 404
        body = request.get_json(silent=True) or {}
        on = _truthy(body.get('on', True))
        followers = [f for f in (post.get('followers') or []) if isinstance(f, str)]
        if on and email not in followers and email != post.get('author_email'):
            followers.append(email)
        if not on:
            followers = [f for f in followers if f != email]
        ref.update({'followers': followers})
        return jsonify({'success': True, 'following': email in followers})
    except Exception as e:
        _log(f'[FEED] follow error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts/<post_id>/report', methods=['POST'])
def report_post(post_id):
    """A teammate reports a post against the house rules (D4-21). The post is
    NOT hidden by a user report; every editor is notified and the report is
    kept in `post_reports` for later assessment (never deleted)."""
    if not _db():
        return _no_db()
    if not _valid_id(post_id):
        return jsonify({'success': False, 'error': 'Bad post id'}), 400
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    body = request.get_json(silent=True) or {}
    reason = _clean_str(body.get('reason'), 80)
    if reason not in REPORT_REASONS:
        return jsonify({'success': False, 'error': 'Pick a reason from the list'}), 400
    detail = _clean_str(body.get('detail'), 600)
    try:
        ref, post = _get_post(post_id)
        if not post:
            return jsonify({'success': False, 'error': 'Post not found'}), 404
        doc = {
            'post_id': post_id, 'post_author': post.get('author_email'), 'reporter': email,
            'reporter_name': _user().get('name') or email, 'reason': reason, 'detail': detail,
            'source': 'user', 'status': 'open', 'created_at': _now_iso(), 'excerpt': (post.get('body') or '')[:140],
        }
        _, rref = _db().collection(REPORTS_COLLECTION).add(doc)
        ref.update({'report_count': int(post.get('report_count') or 0) + 1})
        for ed in _deps.get('editor_emails', lambda: [])():
            notify(ed, 'report', f'{doc["reporter_name"]} reported a post: {reason}', post_id)
        return jsonify({'success': True, 'report_id': rref.id})
    except Exception as e:
        _log(f'[FEED] report error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/reports', methods=['GET'])
def list_reports():
    """Editors: every report ever filed (open and resolved), newest first."""
    if not _db():
        return _no_db()
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Editor access required'}), 403
    try:
        items = []
        for snap in _db().collection(REPORTS_COLLECTION).stream():
            d = snap.to_dict() or {}
            d['id'] = snap.id
            items.append(d)
        items.sort(key=lambda r: r.get('created_at', ''), reverse=True)
        return jsonify({'success': True, 'reports': items[:200], 'reasons': list(REPORT_REASONS)})
    except Exception as e:
        _log(f'[FEED] list_reports error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/reports/<rid>/status', methods=['POST'])
def report_status(rid):
    """Editors close a report: {status: 'dismissed'|'actioned', note}. The
    record stays; the status and note are appended for later assessment."""
    if not _db():
        return _no_db()
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Editor access required'}), 403
    if not _valid_id(rid):
        return jsonify({'success': False, 'error': 'Bad report id'}), 400
    body = request.get_json(silent=True) or {}
    status = _clean_str(body.get('status'), 20)
    if status not in ('open', 'dismissed', 'actioned'):
        return jsonify({'success': False, 'error': 'Bad status'}), 400
    try:
        ref = _db().collection(REPORTS_COLLECTION).document(rid)
        if not ref.get().exists:
            return jsonify({'success': False, 'error': 'Report not found'}), 404
        ref.update({'status': status, 'note': _clean_str(body.get('note'), 600), 'resolved_by': _email(), 'resolved_at': _now_iso()})
        rep = ref.get().to_dict() or {}
        if rep.get('post_id'):
            pref, pdoc = _get_post(rep['post_id'])
            if pdoc:
                if status == 'dismissed' and pdoc.get('hidden'):
                    pref.update({'hidden': False, 'hidden_reason': '', 'restored_by': _email(), 'restored_at': _now_iso()})
                    notify(pdoc.get('author_email'), 'report', 'An editor reviewed your hidden post and restored it.', rep['post_id'])
                elif status == 'actioned' and not pdoc.get('hidden'):
                    pref.update({'hidden': True, 'hidden_reason': rep.get('reason') or 'Against the house rules', 'hidden_by': _email()})
                    notify(pdoc.get('author_email'), 'report', 'An editor hid your post: ' + (rep.get('reason') or 'against the house rules') + '. Only you can see it now.', rep['post_id'])
                elif status == 'open' and pdoc.get('hidden') and pdoc.get('hidden_by'):
                    # Re-opening an actioned report returns the post to its
                    # pre-decision state (system catches keep their own flag).
                    pref.update({'hidden': False, 'hidden_reason': '', 'hidden_by': ''})
        groups_mod_a = _deps.get('groups')
        if groups_mod_a:
            # The full note goes on the record - log_action's own 300 cap is
            # the only clip, so the audit page never shows a cut sentence.
            groups_mod_a.log_action('platform', 'report_' + status, rid, _clean_str(body.get('note') or '', 300))
        return jsonify({'success': True, 'status': status})
    except Exception as e:
        _log(f'[FEED] report_status error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/report-reasons', methods=['GET'])
def report_reasons():
    return jsonify({'success': True, 'reasons': list(REPORT_REASONS)})


@feed_bp.route('/api/feed/stand-reasons', methods=['GET'])
def stand_reasons():
    return jsonify({'success': True, 'reasons': list(STAND_REMOVAL_REASONS)})


@feed_bp.route('/api/directory', methods=['GET'])
def directory():
    """Role-filtered roster for the Team directory tab.
    Everyone: active people only; name/email/title/department/photo/contact,
    birthday month+day (unless private) and work anniversary.
    Editors: also private birthdays, `active`, plus INACTIVE people (with the
    active flag) so they can be reactivated from the admin controls.
    /api/employees stays editor-only and untouched."""
    try:
        employees = _deps['list_employees']()
    except Exception as e:
        _log(f'[FEED] directory unavailable: {e}')
        return jsonify({'success': False, 'error': 'Directory is temporarily unavailable'}), 503

    editor = _is_editor()
    out = []
    for emp in employees:
        active = emp.get('active') is not False
        if not active and not editor:
            continue
        row = {
            'name': emp.get('name', ''),
            'email': emp.get('email', ''),
            'title': emp.get('title', ''),
            'department': emp.get('department', ''),
            'photo_url': emp.get('photo_url', ''),
            'cover_url': emp.get('cover_url', ''),
            'employment_type': emp.get('employment_type', ''),
            'manager_email': (emp.get('manager_email') or '').lower(),
            'agency': emp.get('agency', ''),
            'location': emp.get('location', ''),
            'work_phone': emp.get('work_phone', ''),
            'linkedin_url': emp.get('linkedin_url', ''),
            'departments': [d for d in (emp.get('departments') or []) if isinstance(d, str)],
        }
        # Profiles show birthday (month/day, never a year) and the work
        # anniversary to everyone (Dove: "all user info in their own
        # profiles"); a private birthday stays hidden from non-editors.
        if editor or not emp.get('hide_birthday'):
            row['birthday_month'] = _as_int(emp.get('birthday_month'))
            row['birthday_day'] = _as_int(emp.get('birthday_day'))
        row['anniversary_month'] = _as_int(emp.get('anniversary_month'))
        row['anniversary_day'] = _as_int(emp.get('anniversary_day'))
        row['anniversary_year'] = _as_int(emp.get('anniversary_year'))
        if editor:
            row['active'] = active
        out.append(row)
    return jsonify({'success': True, 'employees': out, 'is_editor': editor})


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

def _seed_demo_content():
    """DEV only: fill an empty local store with a lively, realistic feed so
    every feature is visible and testable the moment the app opens. Runs once
    (posts survive restarts via the persistent dev store)."""
    if not _DEV_MODE or not _db():
        return
    try:
        if list(_db().collection(POSTS_COLLECTION).limit(1).stream()):
            return
        import base64

        def svg_img(bg, fg, label):
            svg = (f"<svg xmlns='http://www.w3.org/2000/svg' width='640' height='420'>"
                   f"<rect width='640' height='420' fill='{bg}'/>"
                   f"<circle cx='320' cy='180' r='90' fill='{fg}'/>"
                   f"<text x='320' y='330' text-anchor='middle' font-family='Arial' "
                   f"font-size='30' fill='white'>{label}</text></svg>")
            return 'data:image/svg+xml;base64,' + base64.b64encode(svg.encode()).decode()

        now = _now_iso()
        day = now[:10]

        def make_post(pid, author_email, author_name, category, title, body,
                      media=None, reactions=None, comments=None, stand=None, hours_ago=0):
            ref = _db().collection(POSTS_COLLECTION).document(pid)
            created = f'{day}T{max(6, 18 - hours_ago):02d}:{(pid.__hash__() % 50):02d}:00'
            ref.set({
                'author_email': author_email, 'author_name': author_name,
                'kind': 'rich' if (title or media) else 'quick',
                'title': title, 'body': body, 'media': media or [],
                'link_card': None, 'category': category,
                'reactions': reactions or {}, 'comment_count': len(comments or []),
                'queue_ref': None, 'auto_key': None, 'stand': stand,
                'created_at': created, 'updated_at': created,
            })
            for c in (comments or []):
                _db().collection(f'{POSTS_COLLECTION}/{pid}/{COMMENTS_SUBCOLLECTION}').add({
                    'author_email': c[0], 'author_name': c[1], 'body': c[2],
                    'parent_id': c[3] if len(c) > 3 else None,
                    'reactions': c[4] if len(c) > 4 else {},
                    'created_at': created,
                })

        # Shout-outs carry their BriteCo Bucks and a link back to Assembly
        # (BriteRewards later); the feed REFLECTS them, interactions redirect.
        make_post('demo1', 'hannah.greene-gretzinger@brite.co', 'Hannah Greene-Gretzinger', 'shout_out', '',
                  'Huge shout-out to **Jack Courtad** for turning around the social clips faster than I could even brief them. '
                  'Ask @Jack Courtad how he does it. Absolute machine.',
                  reactions={'heart': ['dove@brite.co', 'anna.sotelo@brite.co'], 'clap': ['ben.mautner@brite.co', 'brenno.cardoso@brite.co', 'alexia.trejo@brite.co'], 'sparkle': ['esme.galvan@brite.co']},
                  comments=[('jack.courtad@brite.co', 'Jack Courtad', 'Stop, I am blushing. Team effort all the way.'),
                            ('dove@brite.co', 'Dove Tugadi', 'Adding this one to the newsletter queue immediately.', None, {'heart': ['hannah.greene-gretzinger@brite.co']})],
                  hours_ago=2)
        _db().collection(POSTS_COLLECTION).document('demo1').set(
            {'bucks': 25, 'assembly_url': 'https://app.joinassembly.com/post/rec-4821',
             'auto_key': 'assembly-rec-4821'}, merge=True)

        make_post('demo2', 'cameron.chapman@brite.co', 'Cameron Chapman', 'question', '',
                  'What is one tool you could not do your job without? Collecting answers for a fun roundup at the Stand.',
                  reactions={'wow': ['dove@brite.co']},
                  comments=[('anna.sotelo@brite.co', 'Anna Sotelo', 'The espresso machine. It counts as a tool.'),
                            ('cameron.chapman@brite.co', 'Cameron Chapman', 'It absolutely counts.', None, {'laugh': ['anna.sotelo@brite.co']})],
                  stand={'queued': True, 'by': 'dove@brite.co', 'at': now}, hours_ago=4)

        make_post('demo3', 'anna.sotelo@brite.co', 'Anna Sotelo', 'fun_media', 'Office plant corner is thriving',
                  'Three months of quiet watering and the corner finally looks like a jungle. Come visit the 4th floor.',
                  media=[svg_img('#008182', '#31D7CA', 'Plant corner'), svg_img('#272D3F', '#FC883A', 'The jungle')],
                  reactions={'heart': ['dove@brite.co', 'cameron.chapman@brite.co', 'ellie.asiuras@brite.co'], 'sparkle': ['jomar.pabua@brite.co']},
                  hours_ago=6)

        long_body = ('Quarterly wrap from the Claims team, and it is a good one. ' * 3 +
                     'We closed the fastest month in BriteCo history while keeping satisfaction scores above target, '
                     'rolled out the new intake flow with zero downtime, and onboarded two wonderful new teammates. ' * 4 +
                     'Read to the end for the part where we celebrate every single person who made it happen, because '
                     'nobody did this alone and everyone deserves the spotlight.')
        make_post('demo4', 'teagyn.lindley@brite.co', 'Teagyn Lindley', 'team_update', 'Claims quarterly wrap',
                  long_body,
                  reactions={'celebrate': ['dove@brite.co', 'paxton.washington@brite.co'], 'clap': ['chane.walraven@brite.co']},
                  hours_ago=8)


        # Notifications for Dove so the bell has something real to say
        for n in [
            ('comment', 'Jack Courtad commented on your post: \u201cStop, I am blushing. Team effort all the way.\u201d', 'demo1'),
            ('mention', 'Hannah Greene-Gretzinger mentioned you in a post', 'demo1'),
            ('in_issue', 'Your post made it into the next BriteSide issue!', 'demo1'),
        ]:
            _db().collection(NOTIFICATIONS_COLLECTION).add({
                'user_email': 'dove@brite.co', 'type': n[0], 'actor_name': 'The BriteSide',
                'text': n[1], 'post_id': n[2], 'read': False, 'created_at': now,
            })
        _log('[FEED] Demo content seeded for local testing (5 posts, comments, notifications)')
    except Exception as e:
        _log(f'[FEED] demo seed failed (non-fatal): {e}')


def register_feed(app, deps):
    """Wire the feed blueprint into the Flask app.

    deps: firestore_client, get_current_user, is_editor, now_iso,
          now (tz-aware datetime callable), safe_print, list_employees.
    """
    _deps.update(deps)
    app.register_blueprint(feed_bp)
    _seed_demo_content()
    deps['safe_print']('[OK] Feed blueprint registered')
