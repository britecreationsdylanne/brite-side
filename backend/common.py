"""Shared helpers for app.py and the backend modules - one definition each
for the coercions every module needs (the module-level env-read constants
and duplicate time/error helpers that once lived here were dead weight and
left with the D30-R2 sweep; env vars are read where they are used, after
load_dotenv)."""
import re

from flask import request

# D78-363: two sentences every guard in app.py and the backend modules
# answers with, so a person never meets the name of a storage technology or
# a parser. The technology's own name is printed to the server log beside
# each guard, where the person who can act on it reads it.
# D78-2094: the same law for every refusal the routes answer. Each 'error'
# a person can read is a complete sentence that ends with its full stop and
# names what to do or what is true ("Sign in to continue.", "Only editors
# can do this.", "That comment no longer exists."), never a fragment such as
# "Not signed in" or a label such as "Unknown reaction". The storage guards
# that used to say "Not available right now" answer STORAGE_DOWN. The smoke
# suite scans app.py and backend/ for the fragment shape on every run.
STORAGE_DOWN = ('BriteSide cannot reach its storage right now. '
                'Nothing you wrote is lost; try again in a moment.')
BAD_ID = 'That link no longer points at anything on BriteSide.'

# D78-1512: a suggestion's discussion is titled the way a person would title
# it, never the machine's "Suggestion: <topic>" colon template. One table for
# the box's five topics; anything else still reads as a sentence.
_SUGGESTION_TITLES = {
    'office and events': 'An idea about office and events',
    'food and celebrations': 'An idea about food and celebrations',
    'workplace fixes': 'An idea about workplace fixes',
    'briteside integration request': 'A request for a BriteSide integration',
    'something else': 'An idea from the suggestion box',
}
_LEGACY_SUGG_PREFIX = 'Suggestion: '


def suggestion_title(topic):
    """The title a suggestion's discussion thread carries (D78-1512)."""
    t = str(topic or '').strip()
    if not t or t.lower() == 'idea' or t.lower() == 'an idea':
        return _SUGGESTION_TITLES['something else']
    return _SUGGESTION_TITLES.get(t.lower()) or ('An idea about ' + (t[0].lower() + t[1:] if t[1:2].islower() else t))


def thread_display_name(tid, name):
    """A suggestion thread made before D78-1512 still carries the old
    machine name in the store. Ticket threads cannot be renamed, so a sugg__
    name in that exact shape is always the machine's, and it is read out in
    the new wording; every other name passes through untouched."""
    if (str(tid or '').startswith('sugg__') and isinstance(name, str)
            and name.startswith(_LEGACY_SUGG_PREFIX)):
        return suggestion_title(name[len(_LEGACY_SUGG_PREFIX):])
    return name


def dm_thread_id(a, b):
    """The id of the direct conversation between two people: both addresses,
    sorted, joined by a double underscore, with '@' and '.' made safe. The one
    definition (backend/feed.py's `_thread_id` and backend/desk.py call it),
    so is_handmade_group below can tell a direct message by its id (D79-26)."""
    return '__'.join(sorted([a, b])).replace('@', '_at_').replace('.', '_')


# D79-26: conversations the SYSTEM names. A group page's chat (gchat__, a
# department's dept- id inside it) is named by its group, and a desk ticket
# by its subject; neither is ever a hand-made group chat.
_SYSTEM_CHAT_PREFIXES = ('gchat__', 'dept-')


def is_handmade_group(tid, t, is_ticket):
    """D79-26: is this conversation a group chat people made by hand (by
    sending to several teammates at once, the share sheet's new group
    included)? True for every `grp__` id and every stored `kind: 'group'`
    doc outside the system's own conversations, and, to heal a doc written
    before `kind` existed or rebuilt by hand without it, for a doc with no
    `kind`, three or more people and an id that is not the direct-message
    id of two of them (an editor who joined a direct message makes it three
    people, and it stays a direct message). A group page's chat and a desk
    ticket never are; `is_ticket` is backend/feed.py's `_is_ticket_thread`,
    passed in so the ticket kinds keep their one home. Read-side only:
    nothing is written here (the D52 law)."""
    tid = str(tid or '')
    t = t if isinstance(t, dict) else {}
    if tid.startswith(_SYSTEM_CHAT_PREFIXES) or is_ticket(tid):
        return False
    if tid.startswith('grp__') or t.get('kind') == 'group':
        return True
    if t.get('kind'):
        return False
    parts = sorted(set((p or '').strip().lower() for p in (t.get('participants') or [])
                       if isinstance(p, str) and p.strip()))
    if len(parts) < 3:
        return False
    for i, a in enumerate(parts):
        for b in parts[i + 1:]:
            if dm_thread_id(a, b) == tid:
                return False
    return True


def _roster_names(roster):
    """{email: display name} from the directory's rows (employee dicts) or
    from a ready {email: name} map."""
    if isinstance(roster, dict):
        return dict(((k or '').strip().lower(), v or '') for k, v in roster.items())
    out = {}
    for e in roster or []:
        if isinstance(e, dict) and e.get('email'):
            out[(e.get('email') or '').strip().lower()] = e.get('name') or ''
    return out


def person_display_name(email, names):
    """D79-26: somebody's name for a conversation's title: the directory's
    name, else the address's local part read as words ("christian.buckingham"
    is "Christian Buckingham"), the rule index.html's `_chatPersonName`
    speaks, so the app and its notifications agree before and after the
    roster is known."""
    em = (email or '').strip().lower()
    name = (names.get(em) or '').strip()
    if name:
        return name
    words = [w for w in re.split(r'[._-]+', em.split('@')[0]) if w]
    return ' '.join(w[:1].upper() + w[1:] for w in words) or em


def chat_title_for(t, viewer, roster):
    """D79-26: the ONE name of a conversation, as `viewer` reads it (the
    Messages spec 4.4; index.html's `chatTitle` speaks the same rule, so a
    notification and the screen agree). A stored name wins. Otherwise the
    conversation is called by its OTHER people, in the order they are
    listed (the viewer left out; an editor looking in from outside sees
    everyone): one other person by their full name ("Esmeralda Galvan"), two
    by first names ("Christian and Esmeralda"), three "Christian, Esmeralda
    and Ana", four or more "Christian, Esmeralda and 3 others". Two people
    who share a first name each gain their last initial ("Ana R. and Ana
    S."). `roster` is the directory's rows or an {email: name} map. It only
    SPEAKS (notification texts): stored data is never renamed. '' when the
    conversation has nobody else in it (the caller chooses its own words)."""
    t = t if isinstance(t, dict) else {}
    stored = str(t.get('name') or '').strip()
    if stored:
        return stored
    names = _roster_names(roster)
    me = (viewer or '').strip().lower()
    others = []
    for p in (t.get('participants') or []):
        em = (p or '').strip().lower() if isinstance(p, str) else ''
        if em and em != me and em not in others:
            others.append(em)
    if not others:
        return ''
    full = [person_display_name(em, names) for em in others]
    if len(full) == 1:
        return full[0]
    firsts = [n.split(' ')[0] for n in full]
    labels = []
    for i, first in enumerate(firsts):
        clash = any(j != i and g.lower() == first.lower() for j, g in enumerate(firsts))
        bits = full[i].split(' ')
        labels.append(first + ' ' + bits[-1][:1].upper() + '.' if clash and len(bits) > 1 else first)
    if len(labels) == 2:
        return labels[0] + ' and ' + labels[1]
    if len(labels) == 3:
        return labels[0] + ', ' + labels[1] + ' and ' + labels[2]
    return labels[0] + ', ' + labels[1] + ' and ' + str(len(labels) - 2) + ' others'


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


_BOOL_WORDS = {'true': True, 'yes': True, 'on': True, '1': True,
               'false': False, 'no': False, 'off': False, '0': False}


def as_bool_strict(value, default=None):
    """D78-1855: a yes-or-no field read for what it says, or None.

    bool() of any non-empty string is True, so the string 'false' used to
    grant editor access and reactivate a person. This reads a real boolean,
    the numbers 1 and 0, and the words as_bool knows with their opposites
    ('false', 'no', 'off', '0'); a missing value is `default`; anything
    else is None, which the caller refuses with a 400 instead of guessing."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return value == 1
    if isinstance(value, str):
        return _BOOL_WORDS.get(value.strip().lower())
    return None


def clean_str(value, max_len):
    if not isinstance(value, str):
        return ''
    return value.strip()[:max_len]


def close_sentence(text):
    """D78-945: a free-text reason joined into a notice ends as a sentence.
    A period is added only when the words do not already end in . ! or ?,
    so "Too long" reads "Too long." and "Why not?" never becomes "Why not?."
    Empty stays empty."""
    s = (text or '').strip()
    if s and s[-1] not in '.!?':
        s += '.'
    return s


def chicago_gap_error(value):
    """D78-886: the sentence refusing a Chicago wall time that never happens.
    On the Sunday the clocks spring forward, 2:00 AM becomes 3:00 AM, so a
    stamp such as '2026-03-08T02:30' names no moment at all: stored as
    written, the page read it as 1:30 AM while the calendar invite read it
    as 3:30 AM. Returns '' for every real time, a day with no time, and
    anything that does not read (the caller's own shape check speaks for
    that). The fall-back hour is ambiguous rather than missing and is kept:
    it reads as its first occurrence everywhere."""
    v = str(value or '')
    if 'T' not in v:
        return ''
    try:
        from datetime import datetime
        import pytz
        naive = datetime.fromisoformat(v[:19])
    except Exception:
        return ''
    try:
        pytz.timezone('America/Chicago').localize(naive, is_dst=None)
    except pytz.exceptions.NonExistentTimeError:
        hour = naive.hour % 12 or 12
        return ('%d:%02d %s does not exist on %s %d, because the clocks jump from 2:00 to 3:00 AM that night. '
                'Pick another time.' % (hour, naive.minute, 'AM' if naive.hour < 12 else 'PM',
                                        naive.strftime('%B'), naive.day))
    except Exception:
        return ''
    return ''


def own_storage_prefixes():
    """D78-1862: the address prefixes of BriteSide's OWN Cloud Storage
    buckets: the media bucket uploads land in (GCS_MEDIA_BUCKET, which
    falls back to the drafts bucket when it is unset or empty, as app.py
    does) and the drafts bucket itself, where every upload made before a
    dedicated media bucket existed still lives. Read at call time, after
    load_dotenv, like every other env var in this module."""
    import os
    try:
        from config.briteside_config import GCS_CONFIG
        drafts = (GCS_CONFIG or {}).get('drafts_bucket') or ''
    except Exception:
        drafts = ''
    media = os.environ.get('GCS_MEDIA_BUCKET') or drafts
    return tuple('https://storage.googleapis.com/%s/' % b for b in dict.fromkeys((media, drafts)) if b)


def own_storage_url(u):
    """D78-1862: True only for an object in one of BriteSide's own buckets.
    The old test stopped at the host, so an image on ANY public bucket on
    the internet counted as "came out of our upload" and was painted for
    every teammate."""
    prefixes = own_storage_prefixes()
    return isinstance(u, str) and bool(prefixes) and u.startswith(prefixes)


# MEDIA-WALL (Required 2026-11-28: no access to the app or its contents without a sign-in with a BriteCo email): no
# bucket of BriteSide's is public, so a page never reads a stored file from Cloud Storage. A
# record keeps the bucket's address of each photo, video and roster face; every answer of the API carries it as the
# app's own, MEDIA_FILE_PATH + '<bucket>/<name>', which only a signed-in seat opens (app.py media_file), and what a
# request sends is read back to the bucket's address, so nothing stored changes. Only the two folders people's files
# live in are ever named so: media/ (uploads, picked GIFs, featured pictures) and user-photos/ (roster faces).
MEDIA_FILE_PATH = '/api/media/file/'
MEDIA_FILE_FOLDERS = ('media/', 'user-photos/')
_STORAGE_HOST = 'https://storage.googleapis.com/'
_MEDIA_RX = {}


def own_buckets():
    """The names of BriteSide's own buckets, the ones own_storage_prefixes() names."""
    return tuple(p[len(_STORAGE_HOST):-1] for p in own_storage_prefixes())


def _media_rx():
    buckets = own_buckets()
    if buckets not in _MEDIA_RX:
        names = '|'.join(re.escape(b) for b in buckets)
        folders = '|'.join(re.escape(f) for f in MEDIA_FILE_FOLDERS)
        _MEDIA_RX[buckets] = (
            re.compile(r'%s(%s)/(?=%s)' % (re.escape(_STORAGE_HOST), names, folders)),
            # never inside another address: not just after a host or a path (https://host/api/... stays as it is)
            re.compile(r'(?<![\w./])%s(%s)/(?=%s)' % (re.escape(MEDIA_FILE_PATH), names, folders)))
    return _MEDIA_RX[buckets] if buckets else None


def media_out(text):
    """MEDIA-WALL: text (an API answer) with every bucket address of a stored file written as the app's own."""
    if not isinstance(text, str) or _STORAGE_HOST not in text:
        return text
    rx = _media_rx()
    return rx[0].sub(MEDIA_FILE_PATH + r'\1/', text) if rx else text


def media_in(text):
    """MEDIA-WALL: what a request sends (its JSON text, or one value) with the app's address of a stored file read
    back to the bucket's, the one every record keeps. Bytes are read as UTF-8; anything else is given back as it came."""
    if isinstance(text, bytes):
        if MEDIA_FILE_PATH.encode() not in text:
            return text
        try:
            text = text.decode('utf-8')
        except UnicodeDecodeError:
            return text
    if not isinstance(text, str) or MEDIA_FILE_PATH not in text:
        return text
    rx = _media_rx()
    return rx[1].sub(_STORAGE_HOST + r'\1/', text) if rx else text


_STATIC_ART_RE = re.compile(r'/static/[A-Za-z0-9_./-]+\.(?:png|jpe?g|gif|webp|svg)', re.I)


def static_art_url(u):
    """D78-2009: the app's own static ART - a picture file under /static/,
    never any file that happens to live there. '/static/mascot/README.md'
    used to be stored as an event photo (and painted as a broken image)
    because every door asked only whether the path began with /static/.
    No traversal, no query string or fragment, and an image extension."""
    return (isinstance(u, str) and len(u) <= 2000 and '..' not in u
            and bool(_STATIC_ART_RE.fullmatch(u)))


def media_url_ok(u):
    """D78-385: the ONE rule for a picture the product will store - it came
    through the upload pipeline (Cloud Storage, a data URI, or the app's own
    static art), never a pasted outside link. Every door that accepts an
    image asks this same question; the rule used to be re-typed at each of
    them, and the reminder door's copy quietly dropped the picture instead
    of refusing it. D78-1862: Cloud Storage means OUR buckets only.
    D78-2009: static art means a picture file (static_art_url)."""
    return isinstance(u, str) and len(u) <= 2000 and '/../' not in u and (
        own_storage_url(u) or u.startswith('data:image/') or static_art_url(u))


COVER_FOCUS_REFUSAL = 'The cover position is a whole number from 0 to 100.'
# RC-A4 (2.4): a group or an event has several admins. Reposition names the picture it placed (cover_focus_for), and a
# position meant for a cover another admin has since changed or removed is refused with 409, never given to the new one.
COVER_CHANGED_REFUSAL = 'Someone changed this cover while you were repositioning it.'


def clean_cover_focus(value):
    """D81-01 (OT-20, spec 1.8.3): where a cover's picture sits top to bottom, a
    whole number of percent from 0 (its top) to 100 (its foot), the value
    Reposition stores and the cover paints as its object-position. One home
    since RC-A4 (requirements of 2026-10-16, 2.4): the profile, a group and an event ask it.
    A number or a string of one to three ASCII digits is accepted (a fraction is
    rounded); anything else, or a value outside 0 to 100, answers None and the
    route refuses it. The digits are matched by name, never by str.isdigit():
    that is true for characters int() refuses (a superscript two) and for other
    scripts' digits, and the first answered 500 from inside the route."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if not re.fullmatch(r'[0-9]{1,3}', value):
            return None
        value = int(value)
    if isinstance(value, float):
        if value != value or value in (float('inf'), float('-inf')):
            return None
        value = int(round(value))
    if not isinstance(value, int) or value < 0 or value > 100:
        return None
    return value


def annual_date(year, month, day):
    """The occurrence of an annual date (a birthday, a work anniversary, a
    company milestone) in `year`, or None when the month and day are not a
    date at all. D78-124: 29 February
    falls on 28 February in a common year, so a teammate born on the leap
    day is celebrated every year instead of once in four."""
    import datetime as _dt
    try:
        month, day = int(month), int(day)
    except (TypeError, ValueError):
        return None
    try:
        return _dt.date(int(year), month, day)
    except (TypeError, ValueError):
        if (month, day) == (2, 29):
            try:
                return _dt.date(int(year), 2, 28)
            except (TypeError, ValueError):
                return None
        return None


def nearest_annual(today, month, day):
    """The occurrence of an annual date closest to `today`, weighed across
    last year, this year and next year. D78 QA
    (time-data-new-Celebrationsneverc): the celebration windows count DAYS,
    so on 31 December a 1 January birthday is one day away, not 364 days
    behind, and a 31 December birthday read on 2 January is two days past."""
    best = None
    for y in (int(today.year) - 1, int(today.year), int(today.year) + 1):
        cand = annual_date(y, month, day)
        if cand and (best is None or abs((cand - today).days) < abs((best - today).days)):
            best = cand
    return best


# D78-068: [i] joined the closed token set. Italics travel as a token now,
# so they render beside any punctuation instead of posting as underscores.
_FMT_TOKEN_RE = re.compile(r'\[/?(?:u|i|bx[1-5]|ink[1-5]|mk[1-5]|s[1-3])\]')


def plain_preview(text):
    """D73-12: a body as plain words for every preview - the shared-post
    card in a chat, a chat's list preview (last_body), notification
    excerpts, search snippets. Tags out, the writing tools' [u] / [i] /
    [inkN] / [mkN] / [bxN] / [sN] tokens out, the **bold** and _italic_ markers out
    (the same grammar index.html linkifyEscaped renders, so an underscore
    inside a name or an email survives), whitespace collapsed.
    index.html plainPreview() is its twin for previews already stored.
    EMAIL-LOWER2: a preview is stored as typed; an address in it is put in
    small letters by whoever shows it (plainPreview on the page,
    emails_lower where the server sends it)."""
    t = re.sub(r'<[^>]+>', ' ', text or '')
    t = _FMT_TOKEN_RE.sub('', t)
    # D78-067: the run bound is the body's own cap (60000, the composer's
    # maxlength), so a fully bold post previews as words, not as markers.
    t = re.sub(r'\*\*([^*\n]{1,60000})\*\*', r'\1', t)
    # D78-068: the legacy _italic_ pass, its boundaries widened to match
    # index.html (quotes, colons, semicolons and brackets count as edges).
    t = re.sub(r'(^|[\s*>(\["\']|&quot;|&#39;)_([^_\n]{1,60000})_(?=[\s*<.,!?):;"\'\]]|&quot;|&#39;|$)', r'\1\2', t)
    return re.sub(r'\s+', ' ', t).strip()


def quote_snip(text, limit):
    """D73-14: the words a notification (or a message's DM preview) quotes -
    plain words through plain_preview, cut at the last word boundary within
    `limit` and closed with an ellipsis whenever anything was cut, so a
    quote never ends mid-word ("...Maybe ke" is done) or on a dangling
    space. Text within the limit comes back whole, with no ellipsis."""
    t = plain_preview(text)
    if len(t) <= limit:
        return t
    head = t[:limit + 1]
    sp = head.rfind(' ')
    cut = head[:sp] if sp >= limit // 2 else t[:limit]
    return cut.rstrip(' ,;:.') + '\u2026'


# EMAIL-LOWER2 (Required 2026-11-15): an email address a person typed reads in small letters wherever the server
# writes their words for someone to read
# (a notification mirrored by email or Slack, the newsletter issue and its plain text, the reading room), the one
# form every address has in BriteSide (EMAIL-LOWER). Only the address's own letters change: never a word around it,
# never a link's address (a web address is read letter for letter by the site it names) and never anything stored,
# so the stored words keep their case and each reader lowers what it shows (plain_preview and quote_snip write
# previews as typed). The reading is uicheck's EMAIL CASE pattern, matched here as whole runs of an address's
# characters with the domain optional, so a long run costs one pass: the bare pattern restarts inside every run and
# took seconds on a 60,000-character word. An address a preview cut short (before the ellipsis that marks the cut)
# reads in small letters too. index.html emailsLower is its twin.
_EMAIL_RUN_RE = re.compile(r'[A-Za-z0-9._%+\-]+(?:@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+)?')
_EMAIL_CUT_RE = re.compile(r'(?:\.\.\.|\u2026)$')
_EMAIL_LOCAL = frozenset('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._%+-')
_EMAIL_DOMAIN_RE = re.compile(r'[A-Za-z0-9.\-]*')
_HTML_PARTS_RE = re.compile(r'(<[^>]*>)')
_RAW_TEXT_TAG_RE = re.compile(r'<\s*(/?)\s*(?:style|script)\b', re.I)


def _email_run_lower(m):
    t = m.group(0)
    return t.lower() if '@' in t else t


def _emails_lower_words(t):
    """Every address in `t` in small letters, and an address a preview cut short
    (it stops at the ellipsis that marks the cut, as a shared post's excerpt
    does wherever its 140th character falls) too, read from the end in one pass."""
    t = _EMAIL_RUN_RE.sub(_email_run_lower, t)
    cut = _EMAIL_CUT_RE.search(t)
    if not cut:
        return t
    end = cut.start()
    at = t.rfind('@', 0, end)
    if at < 1 or not _EMAIL_DOMAIN_RE.fullmatch(t, at + 1, end):
        return t
    a = at
    while a > 0 and t[a - 1] in _EMAIL_LOCAL:
        a -= 1
    return t[:a] + t[a:end].lower() + t[end:] if a < at else t


def emails_lower(text, html=False):
    """EMAIL-LOWER2: `text` with every email address in small letters, nothing
    else changed. With html=True `text` is markup: only the words between tags
    change, never an attribute (a link keeps its address) and never a style or
    script block. Anything but a string comes back as it was."""
    if not isinstance(text, str) or '@' not in text:
        return text
    if not html:
        return _emails_lower_words(text)
    parts, raw = _HTML_PARTS_RE.split(text), False
    for i, part in enumerate(parts):
        if i % 2:   # a tag: a style or script block's words are never read as words
            m = _RAW_TEXT_TAG_RE.match(part)
            if m:
                raw = not m.group(1)
        elif not raw and '@' in part:
            parts[i] = _emails_lower_words(part)
    return ''.join(parts)


def json_body():
    """The request's JSON object, or {} - never None, never a non-object."""
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}
