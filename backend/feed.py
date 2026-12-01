"""
BriteSide Feed - internal social feed blueprint.

Posts (quick + rich), reactions, one-level threaded comments (replies
flatten to their top-level parent), the role-filtered team directory, and
the daily seeder (birthdays, company milestones, welcome posts; a work
anniversary is written by hand through POST /api/feed/anniversary-post,
D57-03, D78-1004). Registered from app.py
via register_feed(app, deps) so this module never imports app.py (no circular
imports; app.py stays the composition root).

Data model (Firestore):
  posts/{auto-id}:
    author_email, author_name        denormalized at post time
    kind: 'quick' | 'rich'           derived server-side (title/media/link => rich)
    title, body                      title only meaningful for rich posts
    media: [url, ...]                public GCS URLs from /api/upload-media
    media_dims: {url: [w, h]}        each media item's size, from its upload record (D81-01)
    media_dom: {url: '#rrggbb'}      each photo's dominant colour: its tile's ground while it develops in
    media_focus: {url: [x, y]}       optional focal point, percent of the photo (spec 1.9.4)
    link_card: {url,title,description,image} | None
    category: team_update | fun_media | question | general (people post these)
              | shout_out (mirrored from Assembly) | birthday | anniversary
              | milestone | welcome (written by the system; D78-1889)
    reactions: {name: [email, ...]}  names from ALLOWED_REACTIONS
    comment_count: int
    queue_ref: {collection, id}|None dual-write pointer into a builder queue
    publish_at: str|None             set while a post is scheduled (D6-30); what
                                     it holds back until then rides on it:
                                     notify_on_publish, report_on_publish and
                                     newsletter_opt_in (D78-007, D78-1884, D78-1887)
    auto_key: str|None               idempotency key, e.g. 'birthday-{email(+email...)}-{yyyy}' (all of a day's celebrants share one post)
    celebrant_email, celebrant_name, years
                                     a work anniversary post only: whom it
                                     celebrates and for how many years, as on
                                     the day it was written (D57-03, D79-20)
    created_at, updated_at          ISO strings (America/Chicago, matches app)
  posts/{id}/comments/{auto-id}:
    author_email, author_name, body, created_at,
    parent_id (top-level comment id when the doc is a reply),
    media ([url, ...], stickers/GIFs/photos), reactions ({name: [email]})
  feed_meta/seed-YYYY-MM-DD:         one marker per day so the lazy seeder
                                     runs exactly once (create() is atomic)

Dual-write: a post enters a builder queue only by choice, never by its
category (D78-1889): its author ticks the newsletter box when posting (a
scheduled post enters when it publishes), or an admin, the author or the
author's manager adds it afterwards. The twin lands in the existing builder
queue collections with source='feed' + post_id, so the builder pickers see
it with zero builder changes and "share of issue sourced from the feed"
stays measurable forever.
"""

import os
import posixpath   # ART-HD2 (D78-2811): _is_sticker_url
import time as _time_mod   # D78-702: the orphan sweep's per-person clock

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
DRAFTS_COLLECTION = 'post_drafts'   # D38: saved drafts, one doc per draft, owner-only
COMMENTS_SUBCOLLECTION = 'comments'
FEED_META_COLLECTION = 'feed_meta'
NOTIFICATIONS_COLLECTION = 'notifications'

# Reaction names are stable keys; the frontend draws them from the painted art
# in static/reactions/ (the zero-emoji ruling, D78-1004, holds: they are
# pictures, never emoji characters).
# 'sparkle' and 'wow' were added 2026-08 (feedback: more reaction choices) -
# additions are backward-compatible because reactions are stored per-key.
# D78-2689 (RX-3; Required 2026-10-14: the reactions say more than one feeling,
# so that people can react as they normally would): twelve, one per meaning, in
# the picker's order. The six older keys keep their stored names (heart is Love,
# clap is Applaud, sparkle is Star), so nothing stored is migrated; like, care,
# sad, angry, fire and idea are new. A stored key outside this list is never
# rewritten or dropped by any route: a person who holds one simply replaces it
# with the next reaction they give (one reaction per person, D60-01).
ALLOWED_REACTIONS = ('like', 'heart', 'care', 'laugh', 'wow', 'sad', 'angry',
                     'celebrate', 'clap', 'sparkle', 'fire', 'idea')

# Categories a person can post with. birthday/anniversary are seeder-only.
# shout_out is Assembly's alone (D7-03): recognitions mirror in via the
# sync; nobody hand-writes one on BriteSide.
POSTABLE_CATEGORIES = ('team_update', 'fun_media', 'question', 'general')
ALL_CATEGORIES = ('team_update', 'shout_out', 'fun_media', 'question', 'general')
AUTO_CATEGORIES = ('birthday', 'anniversary', 'milestone', 'welcome')

SYSTEM_AUTHOR_EMAIL = 'briteside@brite.co'
SYSTEM_AUTHOR_NAME = 'BriteSide'

TITLE_MAX = 150
BODY_MAX = 60000  # roomy like mainstream platforms (Facebook allows ~63k)
COMMENT_MAX = 1000
MEDIA_MAX = 8
PAGE_MAX = 50
# D78-002: how many windowed rounds one feed page may walk while refilling
# past posts the viewer may not see. The budget keeps the hottest route
# bounded; hitting it simply reports that more of the feed is waiting.
SCAN_ROUNDS_MAX = 10

# Media URLs must come from our own upload pipeline (public GCS), so the feed
# can't be used to hotlink arbitrary external content into the app.
# D78-1862: "our own" means BriteSide's buckets (backend/common.own_storage_url),
# not any bucket on the storage host; the test is made per URL in _clean_media.

# Queue collection names mirror app.py's (kept as literals so this module
# doesn't import app.py; a rename there must be mirrored here).
UPDATE_SUBMISSIONS = 'update_submissions'
CULTURE_SUBMISSIONS = 'culture_submissions'

# Queue doc statuses that mean "already pulled into an issue"; those docs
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
    return jsonify({'success': False, 'error': _STORAGE_DOWN}), 503


def _clean_str(value, max_len):
    if not isinstance(value, str):
        return ''
    return value.strip()[:max_len]


def _one_line(value, max_len):
    """A NAME is one line. D78-256: the chat and thread name fields accept a
    single line, so any newline or run of spaces a paste carries collapses to
    one space before the name is stored or matched."""
    if not isinstance(value, str):
        return ''
    return ' '.join(value.split())[:max_len]

def _body_too_long(data):
    """D78-348: a body past the limit used to be sliced down to size in
    silence, so the ending simply vanished. The write is refused instead, in
    words the writer can act on, and everything they typed is still where they
    typed it."""
    body = data.get('body')
    return isinstance(body, str) and len(body.strip()) > BODY_MAX


def _too_much_media(data):
    """D78-346: more photos or videos than a post can hold used to be trimmed
    to the first eight without a word. The write is refused instead."""
    media = data.get('media')
    return isinstance(media, list) and len(media) > MEDIA_MAX


BODY_TOO_LONG_MSG = f'A post can hold {BODY_MAX:,} characters. Trim it and send it again.'
MEDIA_TOO_MANY_MSG = f'A post holds {MEDIA_MAX} photos or videos. Take some out and send it again.'
# COMPOSER-CAP with D84-B1's rule (D84 FD-2, Required 2026-11-07): a caption has no
# length of its own; every caption of a post together is bounded, so the stored post stays under the store's 1 MiB document.
CAPTIONS_MAX = 250000
CAPTIONS_TOO_LONG_MSG = f'The captions of one post can hold {CAPTIONS_MAX:,} characters together. Trim one and send it again.'
# Characters are not bytes: 250,000 four-byte characters beside a 60,000-character body would pass the count and overflow the
# document (a 500 in place of the sentence), so the captions' UTF-8 bytes are bounded too.
CAPTIONS_BYTES_MAX = 600000
CAPTIONS_TOO_BIG_MSG = 'The captions of this post are too long to keep together. Trim one and send it again.'


def _captions_too_long(data):
    """D84 FD-2: the sentence a write whose captions together pass the bound is refused with ('' when they fit). Refused in
    words, never trimmed (D78-348): every word stays where its writer typed it."""
    caps = data.get('media_captions')
    if not isinstance(caps, list):
        return ''
    caps = [c.strip() for c in caps if isinstance(c, str)]
    if sum(len(c) for c in caps) > CAPTIONS_MAX:
        return CAPTIONS_TOO_LONG_MSG
    if sum(len(c.encode('utf-8', 'surrogatepass')) for c in caps) > CAPTIONS_BYTES_MAX:
        return CAPTIONS_TOO_BIG_MSG
    return ''


import re as _re
import hashlib
MASCOT_POSES = ('wave', 'cheer', 'clap', 'love', 'laugh', 'wow', 'sad', 'thumbs',
                'think', 'sleep', 'coffee', 'party', 'cool', 'hug')   # single source; app.py imports it
# ART-HD (D78-2762): the HD sticker pack (2026-10-21) is the sticker picker's catalogue, in the
# order the picker shows it: The Guardians' app poses first (wave the set's cover), then the pack's 13
# categories in the pack's own order, four stickers each. The trophy IS the clap pose (required: Codex
# cannot draw clapping hands), so it is offered once, under Celebrations, as clap. Each entry is
# (key, label, search words); the label is the sticker's name for a screen reader and its tip. A set is
# (key, the name people read, the sticker its tab shows, its stickers).
# ART-HD2 (D78-2812, D78-2813; Required 2026-10-24): a set's tab is one whole sticker, never a crop: the
# set's most telling sticker at 44px, judged on white and on the dark surface (the design,
# .claude/qa-salvage/art-hd2/spec.md 3.3). The first set is The Guardians (never Brite; its key
# 'guardians' is never stored in a post, a comment or a chat), and its tab is the two of them together
# from their sticker together: peace, both in their base look, close, holding their one light. A tab may
# show any sticker of the catalogue (peace stays in Comfort). Every key is a file stem under
# static/mascot/cut/, and these names are the whole allowlist: no path is ever built from what a request
# sends.
STICKER_SETS = (
    ('guardians', 'The Guardians', 'peace', (
        ('wave', 'Hello', 'hi hey wave greeting welcome'), ('cheer', 'Cheer', 'yay yes win victory'),
        ('love', 'Love', 'heart hearts adore'), ('laugh', 'Laugh', 'haha lol funny'),
        ('wow', 'Wow', 'amazed surprise omg'), ('sad', 'Sad', 'tear sorry down'),
        ('thumbs', 'Thumbs up', 'like ok good yes'), ('think', 'Thinking', 'hmm wonder idea'),
        ('sleep', 'Sleepy', 'tired nap rest night'), ('coffee', 'Coffee', 'morning break tea'),
        ('party', 'Party', 'celebrate confetti balloons'), ('cool', 'Cool', 'chill relaxed'),
        ('hug', 'Hug', 'welcome arms open')),
    ),
    ('office', 'Office', 'typing', (
        ('typing', 'Typing away', 'work keyboard busy'), ('juggling', 'Juggling it all', 'busy multitask'),
        ('paperwork', 'Buried in paperwork', 'swamped help papers'), ('meeting-idea', 'Idea in the meeting', 'meeting hand raised')),
    ),
    ('week', 'Week', 'deadline', (
        ('monday', 'Monday', 'tired coffee start'), ('deadline', 'Deadline', 'hurry clock late rush'),
        ('finished', 'Finished', 'done checklist exhausted'), ('friday', 'Friday', 'weekend high five')),
    ),
    ('celebrations', 'Celebrations', 'birthday', (
        ('birthday', 'Birthday cake', 'birthday cake candle'), ('clap', 'Trophy', 'winner congrats applause clap'),
        ('lift', 'Lifted up', 'celebrate fireworks'), ('party-popper', 'Party popper', 'confetti celebrate')),
    ),
    ('comfort', 'Comfort', 'umbrella', (
        ('umbrella', 'Under one umbrella', 'rain support together'), ('blanket', 'Cozy blanket', 'warm rest sick'),
        ('reassurance', 'It is okay', 'reassure support there there'), ('peace', 'At peace', 'calm together')),
    ),
    ('focus', 'Focus', 'headphones', (
        ('headphones', 'In the zone', 'music headphones focus'), ('reading', 'Reading', 'book learn'),
        ('planning', 'Planning', 'plan map strategy'), ('inspect', 'Taking a closer look', 'magnifier search look')),
    ),
    ('mischief', 'Mischief', 'cookie', (
        ('peek-orb', 'Peekaboo', 'peek hide sly'), ('cookie', 'Cookie thief', 'snack sneak'),
        ('hidden-orb', 'Who, me?', 'innocent hide whistle'), ('shh', 'Shh', 'secret quiet')),
    ),
    ('positions', 'Positions', 'upside-down', (
        ('upside-down', 'Upside down', 'flip silly'), ('chin-rest', 'Chin in hands', 'listening dreamy'),
        ('glass-peek', 'Peeking', 'peek glass'), ('starfish', 'Starfish float', 'relax float')),
    ),
    ('looks', 'Looks', 'winter-knit', (
        ('winter-knit', 'Winter knit', 'cold scarf beanie'), ('party-hat', 'Party hat', 'party celebrate'),
        ('graduation', 'Graduation', 'graduate diploma learn'), ('cozy-hood', 'Cozy hood', 'warm cozy')),
    ),
    ('reactions', 'Reactions', 'heart-eyes', (
        ('heart-eyes', 'Heart eyes', 'love adore'), ('facepalm', 'Facepalm', 'oops doh'),
        ('shrug', 'Shrug', 'dunno whatever'), ('you', 'You', 'you got this point')),
    ),
    ('seasons', 'Seasons', 'summer', (
        ('winter', 'Winter', 'snow snowflake cold'), ('halloween', 'Halloween', 'pumpkin spooky'),
        ('holiday-gift', 'Holiday gift', 'present holidays'), ('summer', 'Summer', 'sun hat lemonade')),
    ),
    ('signals', 'Signals', 'announcement', (
        ('okay', 'Okay', 'ok fine wink'), ('done', 'Done', 'check complete task'),
        ('idea', 'Idea', 'bulb lightbulb'), ('announcement', 'Announcement', 'megaphone news')),
    ),
    ('pairs', 'Pairs', 'heart-hands', (
        ('piggyback', 'Piggyback', 'together fun'), ('phone', 'Did you see this?', 'phone look'),
        ('bow', 'Take a bow', 'thanks thank you bow'), ('heart-hands', 'Heart hands', 'love team thanks')),
    ),
    ('world', 'World', 'giant-coffee', (
        ('comet', 'Comet ride', 'fast zoom on my way'), ('veil-sail', 'Sailing on the wind', 'wind breeze'),
        ('reach', 'Reaching out', 'hand reach help'), ('giant-coffee', 'Giant coffee', 'coffee cup')),
    ),
)
STICKER_KEYS = tuple(k for _s, _n, _i, items in STICKER_SETS for k, _l, _w in items)   # 65: the 14 poses and 51 more
assert set(MASCOT_POSES) <= set(STICKER_KEYS) and len(set(STICKER_KEYS)) == len(STICKER_KEYS)
assert all(i in STICKER_KEYS for _s, _n, i, _it in STICKER_SETS)   # a tab shows one whole sticker of the catalogue (ART-HD2)
# ART-HD: a sticker's stored address is exact: one allowlisted key, an optional legacy .svg or .png,
# nothing after it (the picker's ?s= size is for display only and is never stored).
MASCOT_URL_RE = _re.compile(r'^/api/media/mascot/(' + '|'.join(_re.escape(k) for k in STICKER_KEYS) + r')(\.svg|\.png)?$')


from backend.common import (as_bool as _truthy, as_int as _as_int_common, annual_date, nearest_annual,
                            plain_preview, quote_snip, close_sentence, chicago_gap_error,
                            STORAGE_DOWN as _STORAGE_DOWN, BAD_ID as _BAD_ID,   # D78-363
                            suggestion_title, thread_display_name,   # D78-1512
                            own_storage_url,   # D78-1862
                            static_art_url,   # D78-2009
                            json_body,   # D78-1901
                            dm_thread_id, is_handmade_group, chat_title_for)   # D79-26
from backend import moderation as _mod


def _face_wall(email, media, own=None):
    """D84 FC-1 (spec 12.1, security C1): the 409 a route that publishes a
    photo or a video gives before its author has answered Photos of you (the
    503 when the store cannot say), or None. A sticker is the app's own art
    and a GIF picked from the GIF search is not a photo anyone took (spec
    7.1): both pass, and so do words alone. The D84-B1 security review (F4): the
    test is backend/faces.py counts_as_photo, so one of our bucket addresses is
    a photo unless it is a picked GIF by the whole rule (no query, no
    fragment), and a sticker passes only when it is not a bucket address."""
    from backend import faces as _faces_mod
    return _faces_mod.wall(email, list(media or []), own)


def _sent_media(data):
    """The D84-B1 security review (F4): the media addresses a call sent, as sent, beside what the cleaners keep, so the
    photo wall reads what was asked for: a post's writes drop an address that looks like a sticker, and a stored
    photo's address dressed as one went up as a post of words while the wall looked only at what was kept."""
    m = data.get('media') if isinstance(data, dict) else None
    return [u for u in m[:200] if isinstance(u, str)] if isinstance(m, list) else []


def _clean_media(value, stickers=True):
    """Keep only same-pipeline GCS URLs, capped at MEDIA_MAX. A post's writes
    pass stickers=False (ART-HD2, D78-2811): a post takes no sticker, so a
    sticker address in a post's media is dropped as silently as a sized one;
    a comment, a chat and a reopen request keep the pack."""
    if not isinstance(value, list):
        return []
    out = []
    for u in value:
        if not isinstance(u, str) or len(u) > (2_000_000 if u.startswith('data:') else 2000) or '/../' in u or u.endswith('/..'):
            continue
        if not stickers and _is_sticker_url(u):
            continue   # ART-HD2 (D78-2811): the pack's route and, on a dev server, its static masters alike
        # The mascot sticker pack is first-party: exact pose URLs only (no
        # traversal, no query tricks).
        # D78-2009: the dev allowance is a data: picture or a static picture
        # FILE (static_art_url), never any path under /static/.
        if isinstance(u, str) and (own_storage_url(u) or   # D78-1862: our buckets only
                                   MASCOT_URL_RE.match(u) or
                                   (_DEV_MODE and (u.startswith('data:image/') or static_art_url(u)))):
            out.append(u.strip())
        if len(out) >= MEDIA_MAX:
            break
    return out


def _post_media_in(data):
    """ART-HD2 (D78-2811; Required 2026-10-24: a post takes no sticker): the media
    and captions a post write sent,
    with every sticker address and the caption at its place taken out together,
    so each photo after a dropped sticker keeps its own caption when
    _clean_captions aligns the rest. Anything that is not a list is passed on
    for the cleaners to refuse as ever."""
    media, caps = data.get('media'), data.get('media_captions')
    if not isinstance(media, list):
        return media, caps
    keep = [i for i, u in enumerate(media) if not (isinstance(u, str) and _is_sticker_url(u))]
    if len(keep) == len(media):
        return media, caps
    return [media[i] for i in keep], ([caps[i] if i < len(caps) else '' for i in keep] if isinstance(caps, list) else caps)


def _post_media_shown(post):
    """ART-HD2 (D78-2811): what a post shows of its stored media: its photos,
    videos and GIFs. A sticker an older post still stores is never drawn, so it
    never counts as media either: not in the newsletter queue, the audit trail's
    name for the post, the search's photo filter or its thumbnail."""
    return [u for u in ((post or {}).get('media') or []) if isinstance(u, str) and not _is_sticker_url(u)]


def _clean_caption(c):
    """One caption as written (D84 FD-2): its line breaks kept, control characters and the spaces at each line's end dropped,
    three or more breaks folded to two."""
    c = _re.sub(r'[\x00-\x08\x0b-\x1f\x7f]', '', c.replace('\r\n', '\n').replace('\r', '\n'))
    c = '\n'.join(ln.rstrip() for ln in c.split('\n'))
    return _re.sub(r'\n{3,}', '\n\n', c).strip()


def _clean_captions(value, n):
    """D38 (required): one caption per photo/video, index-aligned with the
    cleaned media list; trimmed and padded so lists never drift. D84 FD-2: no
    length of its own (_captions_too_long bounds a post's together)."""
    out = []
    if isinstance(value, list):
        for c in value[:n]:
            out.append(_clean_caption(c) if isinstance(c, str) else '')
    while len(out) < n:
        out.append('')
    return out


def media_key(url):
    """D67-01: a photo's stable key inside its post - FNV-1a 32 over the
    URL's UTF-8 bytes, 'm' + 8 hex. index.html's mediaKey() computes the
    same, so per-photo reactions and comments follow the PHOTO through a
    caption edit or a reorder, never an index that can shift."""
    h = 0x811c9dc5
    for b in (url or '').encode('utf-8'):
        h ^= b
        h = (h * 0x01000193) & 0xffffffff
    return 'm%08x' % h


def _dedupe_media(media, caps):
    """D67-01: one URL is one photo - a repeat would share its key (and its
    reactions and comments) with the first. Keeps the first occurrence and
    its caption, so the lists stay index-aligned."""
    seen, m2, c2 = set(), [], []
    for i, u in enumerate(media or []):
        if u in seen:
            continue
        seen.add(u)
        m2.append(u)
        c2.append((caps or [])[i] if i < len(caps or []) else '')
    return m2, c2


# D81-01 (spec 1.9.1, FP-22, absorbing D79's LM-7): a photo's size is known the
# moment it is uploaded, so the collage can choose its layout from each
# photo's own shape and every box is reserved before a byte arrives.
#   media_index/{sha256}  gains  w, h, dom   (upload_media writes them)
#   post.media_dims  {url: [w, h]}           (LM-7's dict shape, filled HERE)
#   post.media_dom   {url: '#rrggbb'}        (the tile's ground while it develops in)
#   post.media_focus {url: [x, y]}           (percent, optional: the author's focal point)
# The server's own decode is the truth, and it reads a stored picture itself
# when media_index holds no size for it (every upload from before this). What a
# browser measured is believed only for a file the server cannot read (a video,
# a file that is gone), and only as a shape between 1:4 and 4:1 (FP22-R2: a
# viewer's word used to be stored as sent, so one request of [20000, 1] took
# another person's photo off their post for everybody).
MEDIA_DIM_MAX = 20000
MEDIA_RATIO_MAX = 4.0   # a browser's pair is believed from 1:4 to 4:1, never past it
MEDIA_URL_MAPS = ('media_dims', 'media_dom', 'media_focus')   # the post's maps keyed by a media URL: every path that renames a URL moves all three (rekey_media_maps)
_PICTURE_EXT_RE = _re.compile(r'\.(?:jpe?g|png|gif|webp)$', _re.I)
MEDIA_DIMS_BAD_MSG = 'Those photo sizes could not be read. Refresh the page and try again.'
MEDIA_FOCUS_BAD_MSG = 'That focus point could not be read. Set it again and save.'
_SVG_SIZE_RE = _re.compile(r'<svg\b[^>]*>', _re.I | _re.S)
_static_meta_cache = {}


def image_meta(data):
    """(w, h, dom) of a picture's bytes as a browser paints them: the EXIF
    turn applied, the first frame of an animation, and the dominant colour
    from a one-pixel draw (transparent pixels over white). None when the
    bytes are not a picture Pillow reads. One implementation: upload_media,
    the heal route and media_dims_backfill.py all call this."""
    try:
        from PIL import Image, ImageOps
        import io
        img = Image.open(io.BytesIO(data))
        if getattr(img, 'is_animated', False):
            img.seek(0)
        else:
            img.load()
            try:
                img = ImageOps.exif_transpose(img) or img
            except Exception:
                pass
        w, h = int(img.size[0]), int(img.size[1])
        if not (1 <= w <= MEDIA_DIM_MAX and 1 <= h <= MEDIA_DIM_MAX):
            return None
        rgba = img.convert('RGBA')
        flat = Image.new('RGBA', rgba.size, (255, 255, 255, 255))
        flat.alpha_composite(rgba)
        r, g, b = flat.convert('RGB').resize((1, 1), Image.BOX).getpixel((0, 0))
        return w, h, '#%02x%02x%02x' % (r, g, b)
    except Exception:
        return None


def _svg_size(data):
    """An SVG's own size: its width and height, else its viewBox."""
    try:
        m = _SVG_SIZE_RE.search(data[:4096].decode('utf-8', 'ignore'))
        if not m:
            return None
        tag = m.group(0)
        num = lambda name: _re.search(r'(?<![-\w])' + name + r'\s*=\s*["\']\s*([0-9.]+)(?:px)?\s*["\']', tag)   # never stroke-width
        w, h = num('width'), num('height')
        if w and h:
            pair = (float(w.group(1)), float(h.group(1)))
        else:
            vb = _re.search(r'\bviewBox\s*=\s*["\']\s*[-0-9.]+[\s,]+[-0-9.]+[\s,]+([0-9.]+)[\s,]+([0-9.]+)', tag)
            if not vb:
                return None
            pair = (float(vb.group(1)), float(vb.group(2)))
        w, h = int(round(pair[0])), int(round(pair[1]))
        return (w, h, '') if (1 <= w <= MEDIA_DIM_MAX and 1 <= h <= MEDIA_DIM_MAX) else None
    except Exception:
        return None


def static_media_meta(url, root=None):
    """(w, h, dom) of the app's own static art (the demo photographs a dev
    store carries), measured from the file and remembered by its mtime."""
    if not static_art_url(url):
        return None
    path =os.path.join(root or os.path.dirname(os.path.dirname(os.path.abspath(__file__))), *url.lstrip('/').split('/'))
    try:
        stamp = os.path.getmtime(path)
    except OSError:
        return None
    hit = _static_meta_cache.get(path)
    if hit and hit[0] == stamp:
        return hit[1]
    try:
        with open(path, 'rb') as f:
            data = f.read()
    except OSError:
        return None
    meta = _svg_size(data) if path.lower().endswith('.svg') else image_meta(data)
    _static_meta_cache[path] = (stamp, meta)
    return meta


def _dim_pair(v):
    """[w, h] as two whole numbers from 1 to MEDIA_DIM_MAX, else None."""
    if (isinstance(v, (list, tuple)) and len(v) == 2
            and all(isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= MEDIA_DIM_MAX for n in v)):
        return [v[0], v[1]]
    return None


def browser_pair_ok(pair):
    """FP22-R2: a size only a browser measured (a video's, a file the server
    cannot read) is believed when its shape lies between 1:4 and 4:1. No
    camera or screen makes a video outside that, and a pair outside it
    collapses the frame (20000 by 1 drew a photo 0px tall)."""
    pair = _dim_pair(pair)
    return bool(pair) and 1.0 / MEDIA_RATIO_MAX <= pair[0] / float(pair[1]) <= MEDIA_RATIO_MAX


def _dims_hint_in(value):
    """The client's `media_dims` hint, {url: [w, h]}. Missing is no hint; a
    hint that is not that shape raises ValueError, so the write is refused
    rather than stored half read (LM-7's rule)."""
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > 20:
        raise ValueError(MEDIA_DIMS_BAD_MSG)
    out = {}
    for u, v in value.items():
        pair = _dim_pair(v)
        if not isinstance(u, str) or pair is None:
            raise ValueError(MEDIA_DIMS_BAD_MSG)
        out[u] = pair
    return out


def _focus_in(value, media):
    """The author's focal points, {url: [x, y]} in percent of the photo
    (spec 1.9.4). Only the post's own media are kept; a point outside 0 to
    100 raises ValueError."""
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > 20:
        raise ValueError(MEDIA_FOCUS_BAD_MSG)
    out = {}
    for u, v in value.items():
        ok = (isinstance(u, str) and isinstance(v, (list, tuple)) and len(v) == 2
              and all(isinstance(n, (int, float)) and not isinstance(n, bool) and 0 <= n <= 100 for n in v))
        if not ok:
            raise ValueError(MEDIA_FOCUS_BAD_MSG)
        if u in (media or []):
            out[u] = [round(float(v[0]), 1), round(float(v[1]), 1)]
    return out


def _indexed_media(url):
    """media_index's row for an uploaded file and what it knows:
    (row, (w, h, dom)), (row, None) for a row from before sizes were kept,
    (None, None) for a file the index never saw (or a server with no store)."""
    try:
        for snap in _db().collection('media_index').where('url', '==', url).limit(1).stream():
            d = snap.to_dict() or {}
            pair = _dim_pair([d.get('w'), d.get('h')])
            if not pair:
                return snap, None
            dom = d.get('dom') if isinstance(d.get('dom'), str) and _re.fullmatch(r'#[0-9a-f]{6}', d.get('dom')) else ''
            return snap, (pair[0], pair[1], dom)
    except Exception as e:
        _log(f'[FEED] media_index lookup failed (non-fatal): {e}')
    return None, None


def _stored_media_meta(url, row=None):
    """FP22-R2: an uploaded PICTURE media_index holds no size for (every
    upload from before sizes were kept) is read from storage once, measured
    by image_meta, and its row is filled, so no later reader repeats it and
    no browser's word is needed for it. None for a video (never downloaded
    to learn that Pillow cannot read it), a file that is gone, or a server
    with no storage: the only cases a browser's pair is believed for."""
    read = _deps.get('media_bytes')
    if not read or not _PICTURE_EXT_RE.search(url):
        return None
    try:
        data = read(url)
    except Exception as e:
        _log(f'[FEED] stored media could not be read (non-fatal): {e}')
        return None
    meta = image_meta(data) if data else None
    if meta and row is not None:
        try:
            fill = {'w': meta[0], 'h': meta[1]}
            if meta[2]:
                fill['dom'] = meta[2]
            row.reference.set(fill, merge=True)
        except Exception as e:
            _log(f'[FEED] media_index size could not be kept (non-fatal): {e}')
    return meta


def _known_media_meta(url):
    """The server's own measurement of one media URL, with where it came
    from: ('index', meta) for an upload media_index measured, ('blob', meta)
    for an upload read from storage just now, ('static', meta) for the app's
    own art, (None, None) when only a browser can measure it."""
    if own_storage_url(url):
        row, meta = _indexed_media(url)
        if meta:
            return 'index', meta
        meta = _stored_media_meta(url, row)
        return ('blob', meta) if meta else (None, None)
    if _DEV_MODE and static_art_url(url):
        meta = static_media_meta(url)
        return ('static', meta) if meta else (None, None)
    return None, None


def _media_dims_for(media, old=None, hint=None):
    """media_dims and media_dom for a post's media list. The server's own
    measurement comes first, so an edit also puts right a pair a browser
    once supplied; a URL the server cannot read keeps the pair the post
    already holds; the client's hint fills only what is left, and only as a
    shape a browser is believed for (browser_pair_ok)."""
    old_dims = (old or {}).get('media_dims') if isinstance((old or {}).get('media_dims'), dict) else {}
    old_dom = (old or {}).get('media_dom') if isinstance((old or {}).get('media_dom'), dict) else {}
    dims, dom = {}, {}
    for u in media or []:
        _src, meta = _known_media_meta(u)
        if meta:
            dims[u] = [meta[0], meta[1]]
            if meta[2] or old_dom.get(u):
                dom[u] = meta[2] or old_dom[u]
            continue
        kept = _dim_pair(old_dims.get(u))
        if kept:
            dims[u] = kept
            if old_dom.get(u):
                dom[u] = old_dom[u]
        elif len(u) <= MEDIA_DIM_KEY_MAX and browser_pair_ok((hint or {}).get(u)):
            dims[u] = hint[u]
    return dims, dom


def rekey_media_maps(post, url_map, new_media):
    """FP22-R4: the post's three URL-keyed maps after its media were renamed
    (the duplicate sweep merges file A into file B): {field: map} for each map
    the post holds, keyed by the URLs it shows now. Where two copies in one
    post collapse into one photo, the first one's entry is kept, as its
    caption is (_dedupe_media). A key of a photo the post no longer shows is
    dropped. The caller writes the answer with update(), which replaces each
    map whole (a merge would keep the old keys)."""
    out = {}
    for field in MEDIA_URL_MAPS:
        old = post.get(field)
        if not isinstance(old, dict):
            continue
        moved = {}
        for u in post.get('media') or []:
            if not isinstance(u, str):
                continue
            nu = url_map.get(u, u)
            if u in old and nu in new_media and nu not in moved:
                moved[nu] = old[u]
        out[field] = moved
    return out


MEDIA_DIM_KEY_MAX = 1000   # a map key is a URL; an inline data: picture (dev only) is never one


def _media_unmeasured(post):
    """The media of a post that still have no stored size."""
    have = post.get('media_dims') if isinstance(post.get('media_dims'), dict) else {}
    return [u for u in (post.get('media') or [])
            if isinstance(u, str) and len(u) <= MEDIA_DIM_KEY_MAX and not _dim_pair(have.get(u))]


def _retire_media_keys(ref, post_id, post, new_media):
    """D67-01: a photo that leaves a post takes its reactions, its comments
    (each with its audit row, D33-07), its counts and every bell entry
    about them along. Each retired key is deleted on its own
    (DELETE_FIELD), so a reaction landing on a photo that STAYS is never
    overwritten by a stale copy of the whole map."""
    keep = set(media_key(u) for u in (new_media or []))
    gone = set(media_key(u) for u in ((post or {}).get('media') or [])) - keep
    if not gone:
        return set()
    dele = {}
    for k in gone:
        if k in ((post or {}).get('media_reactions') or {}):
            dele[f'media_reactions.{k}'] = _fx.DELETE_FIELD
        if k in ((post or {}).get('media_comment_counts') or {}):
            dele[f'media_comment_counts.{k}'] = _fx.DELETE_FIELD
    if dele:
        ref.update(dele)
    gone_ids = []
    groups_mod = _deps.get('groups')
    for cs in ref.collection(COMMENTS_SUBCOLLECTION).stream():
        cd = cs.to_dict() or {}
        if cd.get('media_key') in gone:
            gone_ids.append(cs.id)
            cs.reference.delete()
            if groups_mod:
                groups_mod.log_action((post or {}).get('group_id') or 'platform', 'comment_deleted', _post_label(post),
                                      ('(photo removed) ' + (cd.get('body') or ''))[:120], target_id=post_id)
    tails = set(':' + c for c in gone_ids)
    mlinks = set(f'media:{post_id}:{k}' for k in gone)
    for n in _db().collection(NOTIFICATIONS_COLLECTION).where('post_id', '==', post_id).stream():
        lk = (n.to_dict() or {}).get('link') or ''
        if lk in mlinks or any(lk.endswith(t) for t in tails):
            n.reference.delete()
            _live_note_gone(n)   # D79-04
    return gone


def _fold_kept_photo(ref, post_id, post, new_media):
    """D78-2845: a post edited down to one photo keeps that photo's comments and reactions. A lone photo
    shows its post's own thread and reactions (D74-04), so what people wrote and gave on it while it stood
    beside others would be hidden from the one-photo viewer and the card alike: each comment keyed to it
    (replies too) joins the post's thread (media_key cleared, counted in comment_count, its hidden mark
    re-keyed), and each person's reaction on it joins the post's reactions unless that person already reacted
    to the post (one reaction per person, D44-30: the post's own stands). The photo's own maps leave. Returns
    the fields to merge into the post the author gets back."""
    media = [u for u in (new_media or []) if isinstance(u, str)]
    if len(media) != 1:
        return {}
    k = media_key(media[0])
    post = post or {}
    upd, out = {}, {}
    folded = 0
    hc = dict(post.get('hidden_comments')) if isinstance(post.get('hidden_comments'), dict) else {}
    hc_moved = False
    for cs in ref.collection(COMMENTS_SUBCOLLECTION).stream():
        cd = cs.to_dict() or {}
        if cd.get('media_key') != k:
            continue
        cs.reference.update({'media_key': None})
        folded += 1
        if cs.id in hc:
            hc[cs.id] = dict(hc[cs.id] if isinstance(hc[cs.id], dict) else {}, m='')
            upd[f'hidden_comments.{cs.id}'] = hc[cs.id]
            hc_moved = True
    mrx = ((post.get('media_reactions') or {}).get(k)) or {}
    rx = {r: list(v) for r, v in (post.get('reactions') or {}).items() if isinstance(v, list)}
    have = set(e for v in rx.values() for e in v)
    joined = {}
    for r in ALLOWED_REACTIONS:   # the picker's order, so a person on two keys of the photo (never written) keeps the first
        for e in (mrx.get(r) if isinstance(mrx.get(r), list) else []):
            if e and e not in have:
                rx.setdefault(r, []).append(e)
                joined.setdefault(r, []).append(e)
                have.add(e)
    for r, who in joined.items():
        upd[f'reactions.{r}'] = _fx.ArrayUnion(who)
    if k in (post.get('media_reactions') or {}):
        upd[f'media_reactions.{k}'] = _fx.DELETE_FIELD
    if k in (post.get('media_comment_counts') or {}):
        upd[f'media_comment_counts.{k}'] = _fx.DELETE_FIELD
    if folded:
        upd['comment_count'] = _fx.Increment(folded)
        upd['thread_rev'] = _fx.Increment(1)   # D78-2895: an open thread reads its new comments at once
    if not upd:
        return {}
    ref.update(upd)
    if folded:
        out['comment_count'] = int(post.get('comment_count') or 0) + folded
        out['thread_rev'] = int(post.get('thread_rev') or 0) + 1
    if joined:
        out['reactions'] = rx
    if hc_moved:
        out['hidden_comments'] = hc
    for field in ('media_reactions', 'media_comment_counts'):
        m = post.get(field)
        if isinstance(m, dict) and k in m:
            out[field] = {kk: vv for kk, vv in m.items() if kk != k}
    return out


# ---------------------------------------------------------------------------
# D84-B1-PRIVACY: a photo held for someone in it (the board's rulings R1 to R7 of d84b1f6; backend/faces.py keeps the
# rule, hold_plan, the record, face_holds, and the person's routes). The hold is WRITTEN, never filtered at read: a
# door that would publish a held photo writes its hold records first, then the post without the file, its caption,
# its three maps (MEDIA_URL_MAPS) and the held-for person's tag, so no payload builder, copy or twin (the newsletter's,
# the Stand's, a chat card's, search's, the gallery's) can carry it. A post left with nothing to show is written
# face_wait: true, its author's alone at the three walls (_post_visible_to, list_posts' _walled_off, _fv_walls), and
# goes live as new at the Allow that brings a photo back (R4), its choices and its notices kept on it meanwhile as a
# scheduled post keeps them. A scheduled post asks at scheduling and strips in the very update that publishes (R3). A
# live photo an edit holds leaves its post losing nothing: its reactions and comment counts ride its hold record
# (kept) and come back with it, and its comments stay keyed to it (list_comments shows them to the poster alone while
# it is held), never _retire_media_keys, which deletes them.
# ---------------------------------------------------------------------------
HOLD_NUM_WORDS = ('zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten')
HOLD_EMPTIED_MSG = ('That would leave nothing on your post, because its {kinds} are held for someone you tagged. '
                    'Keep some words in it, or delete the post.')


def _hold_kinds(n_photo, n_video, article=True):
    """Kinds by name, never a video called a photo: 'a photo', 'a video', 'three photos', 'one photo and one video'."""
    w = lambda n: HOLD_NUM_WORDS[n] if 0 <= n < len(HOLD_NUM_WORDS) else str(n)
    if article and n_photo + n_video == 1:
        return 'a video' if n_video else 'a photo'
    parts = []
    if n_photo:
        parts.append('%s %s' % (w(n_photo), 'photo' if n_photo == 1 else 'photos'))
    if n_video:
        parts.append('%s %s' % (w(n_video), 'video' if n_video == 1 else 'videos'))
    return ' and '.join(parts)


def _hold_ask_text(poster, choice, n_photo, n_video, welcome=False):
    """The person's one notice for a post (one per album, never a row per photo): N1 for an Ask, N2 for a No, N3 for a
    welcome portrait (its author is BriteSide, so it names nobody)."""
    if welcome:
        return ('Your welcome post shows your initials in place of your photo, as you chose.' if choice == 'no'
                else 'Your welcome post can show your photo once you say yes.')
    what = _hold_kinds(n_photo, n_video)
    if choice == 'no':
        return '%s %s tagged you in %s held, as you chose.' % (what[:1].upper() + what[1:], poster,
                                                               'is' if n_photo + n_video == 1 else 'are')
    return '%s wants to post %s with you.' % (poster, what)


def _hold_rows(pid):
    from backend import faces as _fm
    return _fm.holds_by('pid', pid) if pid else []


def _hold_kinds_word(rows, urls=None):
    """W3's kinds: 'photos', 'videos' or 'photos and videos' of the files a hold of rows keeps off the post."""
    from backend import faces as _fm
    kinds = set(d.get('kind') or 'photo' for _h, d in rows
                if d.get('state') in _fm.HOLD_GUARD and (urls is None or d.get('url') in urls))
    return 'photos and videos' if len(kinds) > 1 else ('videos' if kinds == {'video'} else 'photos')


def _hold_poster_name(d):
    a = ((d or {}).get('author') or '').lower()
    return SYSTEM_AUTHOR_NAME if not a or a == SYSTEM_AUTHOR_EMAIL else _person_name(a)


def _hold_snapshot(post, url):
    """What a held file takes with it, to come back as it was: its place, its caption and its three maps."""
    media = list(post.get('media') or [])
    caps = list(post.get('media_captions') or [])
    i = media.index(url) if url in media else len(media)
    out = {'i': i, 'caption': caps[i] if i < len(caps) else ''}
    for field, short in (('media_dims', 'dims'), ('media_dom', 'dom'), ('media_focus', 'focus')):
        m = post.get(field)
        out[short] = m.get(url) if isinstance(m, dict) else None
    return out


def _hold_write(pid, post, plan, live_before, made_by):
    """The hold records of a plan (faces.hold_plan), written before the post they hold a photo of; a file already held
    or allowed for that person on this post makes no second record. Returns [(hid, record)] of the new ones."""
    from backend import faces as _fm
    have = {}
    for h, d in _hold_rows(pid):
        if d.get('state') in _fm.HOLD_GUARD + ('allowed',):
            have[(d.get('url'), d.get('person'))] = h
    tagged = set(t.lower() for t in (post.get('tagged_people') or []) if isinstance(t, str))
    now, out = _now_iso(), []
    for it in plan:
        if (it['url'], it['person']) in have:
            continue
        st = 'held' if it['choice'] == 'no' else 'asked'
        rec = _hold_snapshot(post, it['url'])
        rec.update({'pid': pid, 'author': (post.get('author_email') or '').lower(), 'url': it['url'],
                    'mkey': media_key(it['url']), 'kind': _fm.kind_of(it['url']), 'person': it['person'],
                    'choice': it['choice'], 'why': it.get('why') or 'tag',
                    'tag_back': it['person'] if it['person'] in tagged else '',
                    'state': st, 'closed': '', 'made_by': (made_by or '').lower(), 'at': now,
                    'live_before': (it['url'] in live_before) if isinstance(live_before, (set, frozenset, list, tuple)) else bool(live_before),
                    'kept': {}, 'history': [{'act': st, 'by': (made_by or '').lower(), 'at': now}]})
        ref = _db().collection(_fm.HOLDS).document()
        ref.set(rec)
        have[(it['url'], it['person'])] = ref.id
        out.append((ref.id, rec))
    return out


def _hold_close(rows, why):
    """Every open hold of rows closes as 'cancelled' (why: 'unscheduled' or 'deleted'): it guards nothing after."""
    now = _now_iso()
    from backend import faces as _fm
    for h, d in rows:
        if d.get('state') in _fm.HOLD_OPEN:
            try:
                _db().collection(_fm.HOLDS).document(h).update({'state': 'cancelled', 'closed': why, 'history': list(d.get('history') or []) + [{'act': 'cancelled', 'by': why, 'at': now}]})
            except Exception as e:
                _log(f'[FEED] a hold could not be closed (non-fatal): {e}')


def _hold_off(post, urls):
    """The post's fields without the files in urls: media, the captions at their places and the three maps."""
    media = list(post.get('media') or [])
    caps = list(post.get('media_captions') or [])
    keep = [i for i, u in enumerate(media) if u not in urls]
    out = {'media': [media[i] for i in keep], 'media_captions': [caps[i] if i < len(caps) else '' for i in keep]}
    for field in MEDIA_URL_MAPS:
        m = post.get(field)
        if isinstance(m, dict) and any(u in m for u in urls):
            out[field] = {u: v for u, v in m.items() if u not in urls}
    return out


def _hold_tags(tags, rows, back=False):
    """The post's tags as its holds leave them (R6: no "with" line tells readers who a photo waits for): a person with
    a hold on the post that guards and none allowed is off it; with back, a person whose tag waited with a hold they
    have since allowed is on it again."""
    from backend import faces as _fm
    guard, allowed, again = set(), set(), []
    for _h, d in rows:
        p = (d.get('person') or '').lower()
        if d.get('state') in _fm.HOLD_GUARD:
            guard.add(p)
        elif d.get('state') == 'allowed':
            allowed.add(p)
            if d.get('tag_back') and d['tag_back'] not in again:
                again.append(d['tag_back'])
    out = [t for t in (tags or []) if not (t in guard and t not in allowed)]
    if back:
        out += [p for p in again if p not in out]
    return out[:10]


def _hold_shows(post):
    """Whether a post has anything to show (its words, a photo, a link card or a poll)."""
    return bool((post.get('title') or '').strip() or (post.get('body') or '').strip() or post.get('media')
                or post.get('link_card') or post.get('poll'))


def _hold_strip(post, rows):
    """The patch that takes every file a hold of rows guards off the post, with the held-for people's tags, and
    face_wait when nothing is left to show (an empty map is written as {}, which _hold_store turns into a delete)."""
    from backend import faces as _fm
    gone = set(d.get('url') for _h, d in rows if d.get('state') in _fm.HOLD_GUARD)
    patch = _hold_off(post, gone) if gone & set(post.get('media') or []) else {}
    tags = _hold_tags(post.get('tagged_people') or [], rows)
    if tags != list(post.get('tagged_people') or []):
        patch['tagged_people'] = tags
    if not _hold_shows(dict(post, **patch)):
        patch['face_wait'] = True
    return patch


def _hold_store(patch):
    """A strip patch as a stored update: a map left empty leaves the post (an edit writes no empty map, FP22-R5)."""
    return {k: (_fx.DELETE_FIELD if (k in MEDIA_URL_MAPS and not v) else v) for k, v in patch.items()}


def _hold_tell(pid, post, persons=None):
    """The person's one notice about a post's held photos (face_ask, one per album, in place of "tagged you"), its
    earlier one about the same post taken back first, so it counts every photo still open for them."""
    from backend import faces as _fm
    author = (post.get('author_email') or '').lower()
    welcome = post.get('category') == 'welcome'
    poster = SYSTEM_AUTHOR_NAME if welcome else (post.get('author_name') or _person_name(author))
    by = {}
    for _h, d in _hold_rows(pid):
        if d.get('state') in _fm.HOLD_OPEN:
            by.setdefault((d.get('person') or '').lower(), []).append(d)
    for p, recs in by.items():
        if persons is not None and p not in persons:
            continue
        recs.sort(key=lambda r: r.get('at') or '')
        n_v = sum(1 for r in recs if r.get('kind') == 'video')
        text = _hold_ask_text(poster, recs[-1].get('choice'), len(recs) - n_v, n_v, welcome)
        try:
            for n in _db().collection(NOTIFICATIONS_COLLECTION).where('post_id', '==', pid).stream():
                nd = n.to_dict() or {}
                if nd.get('type') == 'face_ask' and (nd.get('user_email') or '').lower() == p:
                    n.reference.delete()
                    _live_note_gone(n)
        except Exception as e:
            _log(f'[FEED] an earlier ask notice could not be taken back (non-fatal): {e}')
        notify(p, 'face_ask', text, pid, actor_name=poster, actor_email=SYSTEM_AUTHOR_EMAIL if welcome else author,
               link='faceask:' + pid)


def _hold_tell_poster(pid, post, text):
    """N4 and N5: the poster told of an answer, an earlier unread row of the same words about the post taken back, so
    an album answered photo by photo stands as one row."""
    author = (post.get('author_email') or '').lower()
    if not author or author == SYSTEM_AUTHOR_EMAIL:
        return
    try:
        for n in _db().collection(NOTIFICATIONS_COLLECTION).where('post_id', '==', pid).stream():
            nd = n.to_dict() or {}
            if nd.get('type') == 'face_answer' and (nd.get('user_email') or '').lower() == author and not nd.get('read') \
                    and nd.get('text') == text:
                n.reference.delete()
                _live_note_gone(n)
    except Exception:
        pass
    notify(author, 'face_answer', text, pid, actor_name=SYSTEM_AUTHOR_NAME, actor_email=SYSTEM_AUTHOR_EMAIL)


def _hold_report(rows):
    """The poster's answer at a door (fcAfterPost): held [{i, url, kind, why, names}] for a No, waits [{i, url, kind,
    names}] for an Ask; names only for a hold the poster's own tag made (R6)."""
    held, waits = {}, {}
    for _h, d in rows:
        tgt = held if d.get('choice') == 'no' else waits
        e = tgt.setdefault(d.get('url'), {'i': int(d.get('i') or 0), 'url': d.get('url'), 'kind': d.get('kind') or 'photo',
                                          'why': d.get('why') or 'tag', 'names': []})
        if d.get('why') in ('tag', 'named'):
            nm = _person_name(d.get('person'))
            if nm not in e['names']:
                e['names'].append(nm)
    key = lambda e: e['i']
    return sorted(held.values(), key=key), sorted(waits.values(), key=key)


def _face_held_view(rows):
    """face_held of one post: one entry per photo still off it (held, waiting or answered no), with its people."""
    items = {}
    for h, d in sorted(rows, key=lambda r: (int(r[1].get('i') or 0), r[1].get('at') or '')):
        st = d.get('state')
        if st not in ('held', 'asked', 'declined'):
            continue
        e = items.setdefault(d.get('url'), {'hid': h, 'url': d.get('url'), 'mkey': d.get('mkey') or media_key(d.get('url')),
                                            'kind': d.get('kind') or 'photo', 'i': int(d.get('i') or 0),
                                            'caption': d.get('caption') or '', 'people': []})
        e['people'].append({'name': _person_name(d.get('person')) if d.get('why') in ('tag', 'named') else '',
                            'choice': d.get('choice'), 'state': st})
    return sorted(items.values(), key=lambda e: e['i'])


def _face_held_attach(posts, email):
    """R6: the author's own posts carry face_held (the band's tiles and words), on every surface but the Stand, whose
    deck is shown to a room; nobody else's ever does. One read of the author's own holds serves a whole page."""
    me = (email or '').strip().lower()
    for p in posts:
        if isinstance(p, dict):
            p.pop('face_held', None)
    try:
        from flask import has_request_context
        if has_request_context() and request.path.startswith('/api/feed/stand'):
            return posts
    except Exception:
        pass
    mine = [p for p in posts if isinstance(p, dict) and p.get('id') and (p.get('author_email') or '').lower() == me]
    if not me or not mine:
        return posts
    from backend import faces as _fm
    try:
        rows = _fm.holds_by('author', me)
    except _fm.ChoiceUnavailable:
        return posts
    by = {}
    for h, d in rows:
        by.setdefault(d.get('pid'), []).append((h, d))
    for p in mine:
        v = _face_held_view(by.get(p['id']) or [])
        if v:
            p['face_held'] = v
    return posts


def _hold_ask_view(hid, d):
    """One open ask as its person reads it (GET /api/me/face-asks): the photo, the poster and the post's words."""
    if not d.get('pid'):
        return None
    _ref, post = _get_post(d['pid'])
    if not post:
        return None
    author = (post.get('author_email') or '').lower()
    welcome = post.get('category') == 'welcome' or author == SYSTEM_AUTHOR_EMAIL
    return {'id': hid, 'pid': d.get('pid'), 'url': d.get('url'), 'kind': d.get('kind') or 'photo', 'choice': d.get('choice'),
            'poster': SYSTEM_AUTHOR_NAME if welcome else (post.get('author_name') or _person_name(author)),
            'poster_email': '' if welcome else author, 'welcome': welcome,
            'words': quote_snip(plain_preview(post.get('body') or post.get('title') or ''), 300),
            'publish_at': post.get('publish_at') or '', 'dims': d.get('dims') or None}


def _hold_live(ref, post, urls, rows):
    """T3: live photos a later edit (or a change of answer) holds leave their post losing nothing: each photo's
    reactions and comment counts ride its first open hold record (kept) and leave the post's maps, and its comments
    stay keyed to it. Returns the fields of the post the caller drops from its own copy."""
    from backend import faces as _fm
    dele = {}
    for u in urls:
        k = media_key(u)
        kept = {}
        for field in ('media_reactions', 'media_comment_counts'):
            m = post.get(field)
            if isinstance(m, dict) and k in m:
                kept[field] = m[k]
                dele[f'{field}.{k}'] = _fx.DELETE_FIELD
        if kept:
            first = next((h for h, d in rows if d.get('url') == u and d.get('state') in _fm.HOLD_OPEN), None)
            if first:
                _db().collection(_fm.HOLDS).document(first).update({'kept': kept})
    if dele:
        ref.update(dele)
    return dele


def _hold_at_publish(pid, post):
    """R3: the strip in the very update that publishes a scheduled post: the rule read again as every answer and Allow
    stands now (a Yes changed to No before the moment holds its photos), new holds written first. Returns the patch for
    that update and the people newly held for (to tell). Raises faces.ChoiceUnavailable when the store cannot say."""
    from backend import faces as _fm
    plan = _fm.hold_plan(post.get('media') or [], post.get('tagged_people') or [], post.get('author_email'))
    new = _hold_write(pid, post, plan, False, post.get('author_email')) if plan else []
    rows = _hold_rows(pid) if (plan or new) else _hold_rows(pid)
    patch = _hold_strip(post, rows) if rows else {}
    return patch, set((d.get('person') or '') for _h, d in new)


def _hold_unschedule(pid, post):
    """R3: a cancelled schedule closes its open asks as 'cancelled' and its draft keeps every photo they held, with its
    caption at its place; a photo a person said no to, or the poster left out, stays out of the draft."""
    from backend import faces as _fm
    rows = _hold_rows(pid)
    _hold_close(rows, 'unscheduled')
    out_for_good = set(d.get('url') for _h, d in rows if d.get('state') in ('declined', 'withdrawn'))
    media = list(post.get('media') or [])
    caps = list(post.get('media_captions') or [])
    for _h, d in sorted(rows, key=lambda r: int(r[1].get('i') or 0)):
        u = d.get('url')
        if d.get('state') in _fm.HOLD_OPEN and u not in media and u not in out_for_good:
            at = min(int(d.get('i') or 0), len(media))
            media.insert(at, u)
            caps.insert(at, d.get('caption') or '')
    keep = [i for i, u in enumerate(media) if u not in out_for_good]
    return [media[i] for i in keep], [caps[i] if i < len(caps) else '' for i in keep]


def _hold_release(pid, url=None):
    """Once every person a photo is held for allowed it, it returns to its post at min(i, len) with its caption, its
    maps, its reactions and its comment counts, and the tags that waited with it; the twin and every open feed follow.
    A face_wait post that has something to show goes live as new (R4: nobody has seen it, so this is its first
    moment), telling its mentions and tags then. A scheduled post keeps its photos until its moment, which reads the
    answer. Returns what the person's answer did: 'returned' (the file came back), 'live' (the post went live),
    'scheduled' or ''."""
    from backend import faces as _fm
    if not pid:
        return ''
    ref, post = _get_post(pid)
    if not post:
        return ''
    rows = _hold_rows(pid)
    by_url = {}
    for h, d in rows:
        by_url.setdefault(d.get('url'), []).append(d)
    free = [u for u, rs in by_url.items()
            if any(d.get('state') == 'allowed' for d in rs) and not any(d.get('state') in _fm.HOLD_GUARD for d in rs)]
    if post.get('publish_at'):
        return 'scheduled' if url in free else ''
    media = list(post.get('media') or [])
    back = sorted((u for u in free if u not in media), key=lambda u: min(int(d.get('i') or 0) for d in by_url[u]))
    tags = _hold_tags(post.get('tagged_people') or [], rows, back=True)
    if not back and tags == list(post.get('tagged_people') or []):
        return ''
    caps = list(post.get('media_captions') or [])
    maps = dict((f, dict(post.get(f) or {})) for f in MEDIA_URL_MAPS)
    upd = {}
    for u in back:
        d0 = sorted((d for d in by_url[u] if d.get('state') == 'allowed'), key=lambda d: d.get('at') or '')[0]
        at = min(int(d0.get('i') or 0), len(media))
        media.insert(at, u)
        caps.insert(at, d0.get('caption') or '')
        for field, short in (('media_dims', 'dims'), ('media_dom', 'dom'), ('media_focus', 'focus')):
            if d0.get(short) is not None:
                maps[field][u] = d0[short]
        kept = next((d.get('kept') for d in by_url[u] if d.get('kept')), None) or {}
        for field in ('media_reactions', 'media_comment_counts'):
            if kept.get(field):
                upd[f'{field}.{media_key(u)}'] = kept[field]
    patch = {'media': media, 'media_captions': caps, 'tagged_people': tags,
             'kind': 'rich' if (post.get('title') or media or post.get('link_card')) else 'quick'}
    for field, m in maps.items():
        if m:
            patch[field] = m
    went_live = bool(post.get('face_wait') and _hold_shows(dict(post, **patch)))
    stamp = _now_iso()
    if went_live:
        patch.update({'face_wait': False, 'created_at': stamp, 'updated_at': stamp})
    ref.set(patch, merge=True)
    if upd:
        ref.update(upd)
    new = dict(post, **patch)
    new['id'] = pid
    if post.get('category') == 'welcome' and back:
        _hold_welcome_face(post, back[0])
    if went_live:
        # the held-for people answered the ask, so the publish tells the others only (one notice per person per post)
        held_for = set((d.get('person') or '').lower() for d in (r for rs in by_url.values() for r in rs))
        _publish_side_effects(ref, pid, dict(new, tagged_people=[t for t in tags if t not in held_for]), stamp)
        _live_mark('posts', 'queue', 'stand')
    else:
        try:
            _sync_queue_doc(new)   # the twin carries the file now, as the post does
        except Exception as e:
            _log(f'[FEED] twin re-map after a release failed (non-fatal): {e}')
        _live_mark('posts')
    _fv_wrote(pid)
    return 'live' if went_live else ('returned' if url in back else '')


def _hold_welcome_face(post, portrait):
    """T7: a new hire who allowed their welcome portrait gets it as their roster photo too, when they have none yet
    (onboarding's approval sets it only for a Yes, _portrait_may_show)."""
    em = ((post.get('welcome') or {}).get('email') or '').strip().lower()
    groups_mod = _deps.get('groups')
    up = groups_mod._deps.get('upsert_employee') if groups_mod is not None else None
    get = _deps.get('get_employee')
    if not em or not up or not get:
        return
    try:
        row = get(em) or {}
        if row and not row.get('photo_url') and not portrait.startswith('data:'):
            up(em, dict(row, photo_url=portrait))
    except Exception as e:
        _log(f'[FEED] the welcome portrait did not reach the roster photo (non-fatal): {e}')


def _hold_answered(hid, d):
    """After an Allow or a No (faces.py's routes): the release, then the poster told (N4, N5), with no warning."""
    pid = d.get('pid') or ''
    _ref, post = _get_post(pid) if pid else (None, None)
    if not post:
        return {}
    who = _person_name(d.get('person'))
    what = 'video' if d.get('kind') == 'video' else 'photo'
    if d.get('state') == 'declined':
        _hold_tell_poster(pid, post, f'{who} said no to your {what}, so it stays off your post.')
        _live_people([(post.get('author_email') or '').lower()], 'notif')
        _live_mark('posts')
        return {}
    done = _hold_release(pid, d.get('url'))
    if done:
        yes = [r for _h, r in _hold_rows(pid) if r.get('url') == d.get('url') and r.get('state') == 'allowed']
        names = _names_list(sorted(set((r.get('person') or '') for r in yes), key=lambda e: _person_name(e).lower()))
        tail = {'live': 'so your post is live now.', 'returned': 'so it is on your post now.',
                'scheduled': 'so it goes out with your post.'}[done]
        _hold_tell_poster(pid, post, f'{names} said yes to your {what}, {tail}')
    return {'welcome': post.get('category') == 'welcome'}


def _hold_withdraw(hid, d, email):
    """The poster's Leave this photo out (faces.py's route): every record of that file on that post is withdrawn (the
    file stays guarded, wall), and a scheduled post lets go of it now. A post it would leave with nothing to show is
    refused (409)."""
    from backend import faces as _fm
    pid, url = d.get('pid') or '', d.get('url') or ''
    ref, post = _get_post(pid) if pid else (None, None)
    rows = _hold_rows(pid)
    mine = [(h, r) for h, r in rows if r.get('url') == url and r.get('state') in _fm.HOLD_OPEN + ('declined',)]
    if not post or not mine:
        return jsonify({'success': True, 'changed': False})
    after = dict(post, **_hold_off(post, {url})) if url in (post.get('media') or []) else dict(post)
    if post.get('face_wait') or not _hold_shows(after):
        return jsonify({'success': False, 'error': HOLD_EMPTIED_MSG.replace('{kinds}', _hold_kinds_word(rows))}), 409
    now = _now_iso()
    for h, r in mine:
        _db().collection(_fm.HOLDS).document(h).update({'state': 'withdrawn', 'closed': 'left_out',
                                                        'history': list(r.get('history') or []) + [{'act': 'withdrawn', 'by': email, 'at': now}]})
    if url in (post.get('media') or []):
        ref.update(_hold_store(_hold_off(post, {url})))
    try:
        for n in _db().collection(NOTIFICATIONS_COLLECTION).where('post_id', '==', pid).stream():
            nd = n.to_dict() or {}
            if nd.get('type') == 'face_ask':
                n.reference.delete()
                _live_note_gone(n)
        _hold_tell(pid, post)   # what is still open for anyone is asked again in one notice
    except Exception as e:
        _log(f'[FEED] ask notices after a leave-out failed (non-fatal): {e}')
    _fv_wrote(pid)
    _live_mark('posts')
    _ref2, fresh = _get_post(pid)
    fresh = dict(fresh or {}, id=pid)
    return jsonify({'success': True, 'changed': True,
                    'post': _viewer_post_flags([_queue_annotate(poll_view(fresh, email))], email)[0]})


def _corner_tag(eid):
    """The #tag of an event (or milestone) corner, lowercased, '' if none."""
    events_mod = _deps.get('events')
    try:
        c = events_mod.resolve_corner(eid) if (events_mod and eid) else None
    except Exception:
        c = None
    return ((c or {}).get('tag') or '').lstrip('#').lower()


def _in_corner(post, cid, ctag):
    """D73-11: a post belongs to a corner when its stored event_tags name
    the corner OR its own text carries the corner's #tag (or its id as a
    tag). event_tags resolve only at write time, so a post written before
    its event existed - the demo replay's offsite photo drop, or any team
    that tags before an admin sets the event up - used to be missing from
    the very corner it names."""
    cid = str(cid or '').lower()
    if cid in [str(t).lower() for t in (post.get('event_tags') or [])]:
        return True
    text = (post.get('title') or '') + ' ' + _re.sub(r'<[^>]+>', ' ', post.get('body') or '')
    for tg in set([ctag, cid]):
        if tg and _re.search(r'(?:^|[^A-Za-z0-9])#' + _re.escape(tg) + r'(?![A-Za-z0-9-])', text, _re.I):
            return True
    return False


def _clean_link_card(value):
    """Whitelist link card keys; require an http(s) url or drop the card.
    D78-1883: the url and the image are read as text or not at all, so a
    number in either reads as no card (or no picture), never a crash on the
    post, draft and edit routes that share this."""
    if not isinstance(value, dict):
        return None
    url = _clean_str(value.get('url'), 2000)
    if not (url.startswith('https://') or url.startswith('http://')):
        return None
    image = _clean_str(value.get('image'), 2000)
    if image and not (image.startswith('https://') or image.startswith('http://')):
        image = ''
    return {
        'url': url[:2000],
        'title': _clean_str(value.get('title') or '', 300),
        'description': _clean_str(value.get('description') or '', 500),
        'image': image[:2000],
    }


# D78-702: when each person's bell last had its orphan rows swept (per process).
ORPHAN_SWEEP_EVERY_S = 600
_ORPHAN_SWEEP_AT = {}


def _post_ref(post_id):
    return _db().collection(POSTS_COLLECTION).document(post_id)


def poll_view(post, viewer):
    """The poll as the viewer may see it: counts always, voter emails only
    when the poll is not anonymous; `my_vote` for the viewer."""
    if isinstance(post, dict) and post.get('hidden_comments'):
        post = _viewer_hidden_counts([dict(post)], viewer)[0]   # CM-1 (D78-2742): every door that answers with a post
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
            # D78-001: a follower who can no longer see the post never
            # receives a line quoting it.
            if em and em != (post or {}).get('author_email') and _post_visible_to(post, (em or '').lower()):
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


def _reason_to_author(reason):
    """CM1-E2: a house rule is written for the person reporting; told to the
    writer it is their own work, so it says "your". Everyone else keeps the
    rule's own words (index.html _reasonToAuthor is the same for the page)."""
    return _re.sub(r'^Not their own', 'Not your own', reason or '')


def _valid_id(value):
    return bool(_re.fullmatch(r'[A-Za-z0-9_-]{1,80}', value or ''))


def _react_intent():
    """D78-1001: the state a reaction request ASKS for. {on: true} holds the
    spark, {on: false} lets it go, and a repeat of either changes nothing,
    so a double-fired tap or a retried request can never cancel itself.
    Without `on` (an older client) the route toggles, as it always did.
    Shared by the post, photo, comment and chat reaction routes."""
    data = request.get_json(silent=True)
    v = data.get('on') if isinstance(data, dict) else None
    return v if isinstance(v, bool) else None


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
# post_id, read, created_at}. Queries filter on user_email (sorted in Python),
# except the bell's bounded window (D78-1891), which orders by created_at and
# so wants one composite index, notifications (user_email ASC, created_at
# DESC); without it that read falls back to the whole set. Creation is always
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


def _canon_event(ev):
    """A corner filter accepts an id OR a #tag (D46-15): the hashtag door
    hands the TAG while stored event_tags entries are IDS - resolve to the
    canonical id so every entrance sees the same corner."""
    ev = (ev or '').strip().lower().lstrip('#')
    if not ev:
        return ev
    events_mod = _deps.get('events')
    if events_mod:
        try:
            c = events_mod.resolve_corner(ev)
        except Exception:
            c = None
        if c and c.get('id'):
            return str(c['id']).lower()
    return ev


def notify(recipient_email, ntype, text, post_id=None, actor_name=None, thread=None, link=None, group_id=None, actor_email=None):
    try:
        recipient = (recipient_email or '').strip().lower()
        # D78-007: a deferred send (a scheduled post that publishes while
        # somebody else happens to be reading the feed) names its TRUE
        # actor. Every live action keeps the session user as the default.
        actor_em = (actor_email or _email() or '').strip().lower()
        actor = actor_name or _user().get('name') or _email()
        # Never notify yourself about your own action, nor the system author.
        if not recipient or recipient == actor_em or recipient == SYSTEM_AUTHOR_EMAIL:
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
            'actor_email': actor_em,   # D42-01: retractable actions can find their note

            'link': link or '',
            'text': _clean_str(text, 300),
            'post_id': post_id,
            'thread': thread,
            'group_id': group_id or '',
            'read': False,
            'seen': False,
            'created_at': _now_iso(),
        })
        _live_people([recipient], 'notif')   # D79-04: the bell moves on the next beat
    except Exception as e:
        _log(f'[FEED] notify failed (non-fatal): {e}')


# D79-04: the live engine's stamps (backend/live.py, reached through _deps so
# this module never imports it). Inside a request they are collected and
# written once after the handler; a stamp never fails the write it follows.
def _live_people(emails, *kinds):
    lv = _deps.get('live')
    if lv:
        try:
            lv.people(emails, *kinds)
        except Exception as e:
            _log(f'[FEED] live stamp skipped (non-fatal): {e!r}')


def _live_mark(*families):
    lv = _deps.get('live')
    if lv:
        try:
            lv.mark(*families)
        except Exception as e:
            _log(f'[FEED] live stamp skipped (non-fatal): {e!r}')


def _live_note_gone(note):
    """D79-04: a notification taken back or reworded moves its owner's bell
    too, so the row leaves every open bell on the next beat. `note` is the
    stored document (a snapshot or its dict)."""
    d = note.to_dict() if hasattr(note, 'to_dict') else note
    _live_people([((d or {}).get('user_email') or '')], 'notif')


def _live_thread(tid, t=None, also=()):
    """D79-04: a chat write moves the `chats` stamp of everyone in the
    conversation (a group page's chat: the group's members), the writer's
    own included for their other devices, plus `also` (people a write just
    removed). A desk ticket also moves its opener's `desk_mine`."""
    try:
        if not tid:
            return
        if t is None:
            snap = _db().collection(CHATS_COLLECTION).document(tid).get()
            t = (snap.to_dict() or {}) if snap.exists else {}
        parts = [x for x in (t.get('participants') or []) if isinstance(x, str)]
        if tid.startswith('gchat__'):
            parts = _gchat_members(tid[len('gchat__'):])
        _live_people(list(parts) + list(also) + [_email()], 'chats')
        if _is_ticket_thread(tid):
            opener = _ticket_party(tid, t)   # TS-NL: a newsletter ticket's member, whoever opened it
            if opener:
                _live_people([opener], 'desk_mine')
    except Exception as e:
        _log(f'[FEED] live stamp skipped (non-fatal): {e!r}')


def _live_sched(tid, when):
    """D78-2381: list a scheduled message on the stamp document of everyone
    in its conversation, so the first pulse of any of them after `when`
    delivers it (the live page no longer reads the thread list on a timer,
    which is where scheduled messages used to be delivered)."""
    lv = _deps.get('live')
    if not lv:
        return
    try:
        snap = _db().collection(CHATS_COLLECTION).document(tid).get()
        t = (snap.to_dict() or {}) if snap.exists else {}
        parts = [x for x in (t.get('participants') or []) if isinstance(x, str)]
        if tid.startswith('gchat__'):
            parts = _gchat_members(tid[len('gchat__'):])
        lv.schedule(list(parts) + [_email()], when, tid)
    except Exception as e:
        _log(f'[FEED] scheduled delivery note skipped (non-fatal): {e!r}')


_LIVE_DUE_AT = [0.0]
LIVE_DUE_EVERY_S = 30


def live_due_work():
    """D78-2382: the work that falls due with the clock rides the pulse. The
    day's seed (birthdays, anniversaries), scheduled posts, welcome posts
    and desk reminders used to go off only inside a read of the feed or of
    the bell, which every page made on a 15 second timer; the live page now
    reads those lists only when a stamp moved, so nothing would make them
    fall due. GET /api/live/pulse calls this on every beat; it runs at most
    once every LIVE_DUE_EVERY_S seconds per process, each part keeps its
    own claim and throttle, and whatever it publishes moves the stamps
    itself. Never raises."""
    now_s = _time_mod.time()
    if now_s - _LIVE_DUE_AT[0] < LIVE_DUE_EVERY_S or not _db():
        return
    _LIVE_DUE_AT[0] = now_s
    try:
        _maybe_seed_today()
        _publish_due_posts()
        _publish_due_welcomes()
        desk_mod = _deps.get('desk')
        if desk_mod and desk_mod.fire_due_reminders():
            _live_mark('desk', 'chats_all')
    except Exception as e:
        _log(f'[FEED] due work on the pulse skipped (non-fatal): {e!r}')


@feed_bp.after_request
def _live_chat_writes(resp):
    """D79-04: every successful chat write, in one place: a POST under
    /api/feed/chats/ (send, edit, unsend, react, poll, photo, members, rename,
    topic, the group chat door, ticket status, assign, nudge, reopen request,
    and any chat route added later) and the two desk doors that open a ticket
    (/api/feed/dispute, /api/feed/feedback). The conversation is the one the
    answer names, else the one the request named; its participants are read
    after the write, so a member just added is told too, and a member just
    removed is named by the request's own `remove` list."""
    try:
        path = request.path or ''
        if (request.method != 'POST' or not (200 <= resp.status_code < 300)
                or not (path.startswith('/api/feed/chats/') or path in ('/api/feed/dispute', '/api/feed/feedback'))):
            return resp
        body = request.get_json(silent=True) or {}
        answer = {}
        if not resp.headers.get('Content-Encoding') and not resp.direct_passthrough:
            answer = resp.get_json(silent=True) or {}
        tid = answer.get('thread') if isinstance(answer.get('thread'), str) else ''
        if not tid and isinstance(body.get('thread'), str):
            tid = body.get('thread')
        tid = (tid or '').strip()
        if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid):
            return resp
        gone = body.get('remove') if isinstance(body.get('remove'), list) else []
        _live_thread(tid, None, [x.strip().lower() for x in gone if isinstance(x, str)])
    except Exception as e:
        _log(f'[FEED] live stamp skipped (non-fatal): {e!r}')
    return resp


# MH-MENTION (D78-3061, D78-3062): where a mention can start. An @ that follows
# a letter, a digit or one of _ . / + - belongs to an address or a link
# (dove@brite.co, a profile's path), never to a mention. The page's mention
# door (index.html mentionFind) reads the same characters.
_MENTION_AT = _re.compile(r'(?<![\w./+\-])@')
_MENTION_ALL = _re.compile(r'(?<![\w./+\-])@(all|everyone)\b', _re.IGNORECASE)


def _mentioned_emails(text, pool=None):
    """The roster emails @mentioned in a piece of text.

    MH-MENTION (D78-3061, D78-3062): ONE reading of a mention, the page's
    mention door (index.html mentionFind) reading it the same way, so the
    door a reader presses and the note in the bell never disagree. A mention
    starts at an @ that does not follow a letter, a digit or one of
    _ . / + - (_MENTION_AT). There the LONGEST full name on the active
    roster that the words start with wins ('@Anna Sotelo'), in any case,
    with its letters in any language and its apostrophes, hyphens and
    lowercase particles as written, when the name ends where a word ends
    (the next character is not a letter or a digit); a full name two people
    share names both. Else a bare first name ('@anna') counts, only when
    exactly one active person has that first name, so duplicate first names
    never spray wrong notifications. Each @ names one name, so '@Chris
    Belling' never also tells a Chris Bell. D78-001: this is the ONE matcher,
    shared by the composers' outsider refusals and by the notifier, so a
    refusal and a delivery can never disagree about what counts as a
    mention.

    `pool` (MSG-MENTION; an '@Stephanie' in October Issue Crew, where
    the roster holds two Stephanies and the crew one): a conversation's
    people, the sender among them (_chat_mentioned). The full names are
    still the whole roster's, read first, so '@Ben Mautner' stays Ben
    Mautner wherever he is; a bare first name is then read among the pool's
    people only, and counts when exactly one of them wears it."""
    out = set()
    text = (text or '')
    if '@' not in text:
        return out
    employees = [e for e in _deps['list_employees']() if e.get('active') is not False]
    if pool is not None:
        pool = {str(p).strip().lower() for p in pool if p}
    full, firsts = {}, {}
    for emp in employees:
        name = (emp.get('name') or '').strip()
        email = (emp.get('email') or '').strip().lower()
        if not name:
            continue
        first = name.split()[0]
        if pool is None or email in pool:
            firsts.setdefault(first.lower(), []).append((len(first), email))
        if email:
            full.setdefault(name.lower(), [len(name), set()])[1].add(email)
    lone = {fl: [w[0][0], {w[0][1]}] for fl, w in firsts.items() if len(w) == 1 and w[0][1]}
    tables = [sorted(full.items(), key=lambda kv: -kv[1][0]), sorted(lone.items(), key=lambda kv: -kv[1][0])]
    for m in _MENTION_AT.finditer(text):
        at = m.end()
        for table in tables:
            hit = next((ems for low, (n, ems) in table
                        if text[at:at + n].lower() == low and not text[at + n:at + n + 1].isalnum()), None)
            if hit:
                out |= hit
                break
    return out


def _chat_mentioned(text, rcpts, sender=None):
    """MH-MENTION (D78-3061): who a message names in its conversation, the ONE
    rule for a send, a scheduled delivery and an edit, and the page's chatBody
    draws its doors by it: @all or @everyone (whole words, at an @ where a
    mention can start) reach every recipient; otherwise the people
    _mentioned_emails reads, kept to the conversation's own (D78-967: a full
    name on the roster, so '@Ben Mautner' never alerts Ben Glispie). A bare
    first name is read among the conversation's own people, the recipients
    and the sender (MSG-MENTION: '@Stephanie' in a crew holding one of the
    roster's two Stephanies is her); the sender is never told."""
    if not text or '@' not in text:
        return set()
    if _MENTION_ALL.search(text):
        return set(rcpts)
    people = {str(r).strip().lower() for r in rcpts if r}
    hits = _mentioned_emails(text, people | ({str(sender).strip().lower()} if sender else set()))
    return {r for r in rcpts if r and str(r).strip().lower() in hits}


def _notify_mentions(body, post_id, where, comment_id=None, post=None, actor_name=None, actor_email=None, told=None):
    """Scan text for @mentions (_mentioned_emails) and notify each match.

    told (CM-1, D78-2739): people this same comment already told in the bell,
    who hear it once (Reply puts the @name of the person answered in the box).

    D78-001/D78-006: when the post document is handed in, every recipient
    is gated through _post_visible_to first, so a members-only or hidden
    post's own words never reach somebody who could not open the post.
    actor_name/actor_email name the author on a deferred send (a scheduled
    post publishing during another person's feed read, D78-007); a live
    action keeps the session user."""
    try:
        actor = actor_name or _user().get('name') or _email()
        # D78-1886: the quote ends on a whole word, like every notification
        # quote (quote_snip, D73-14), never cut mid-word at 90 characters.
        excerpt = quote_snip(body or '', 90)   # D78-1871: whole words, like every notification quote (D73-14)
        for email in sorted(_mentioned_emails(body)):
            if post is not None and not _post_visible_to(post, email):
                continue   # the mention was written; the post does not exist for them
            if told and email in told:
                continue
            # A comment mention lands on the exact comment, like the
            # comment/reply notifications themselves (D30-R4).
            notify(email, 'mention',
                   f'{actor} mentioned you in a {where}: “{excerpt}”', post_id,
                   actor_name=actor_name, actor_email=actor_email,
                   link=(f'comment:{post_id}:{comment_id}' if comment_id else None))
    except Exception as e:
        _log(f'[FEED] mention scan failed (non-fatal): {e}')


# D78-1891: the bell's beat reads a bounded window, never the person's whole
# notification set. NOTIF_KEEP rows are kept per person; the badge's own
# count reads at most NOTIF_UNSEEN_CAP + 1 unseen rows.
NOTIF_KEEP = 200
NOTIF_UNSEEN_CAP = 99
_NOTIF_INDEX_WARNED = {'v': False}


def _notif_rows(snaps):
    out = []
    for snap in snaps:
        item = snap.to_dict() or {}
        item['id'] = snap.id
        out.append(item)
    out.sort(key=lambda n: n.get('created_at', ''), reverse=True)
    return out


def _newest_notifications(email, n):
    """D78-1891: the person's newest `n` notifications, newest first, and
    whether the read was bounded. The bounded query (user_email equal,
    created_at descending, limit) needs one composite Firestore index,
    notifications (user_email ascending, created_at descending); until it
    exists Firestore refuses the query, and the whole set is read the old
    way instead, with one log line naming the index, so the bell never
    breaks while the index is being built."""
    col = _db().collection(NOTIFICATIONS_COLLECTION)
    try:
        return _notif_rows(list(col.where('user_email', '==', email)
                                .order_by('created_at', direction=_fx.Query.DESCENDING)
                                .limit(n).stream())), True
    except Exception as e:
        if not _NOTIF_INDEX_WARNED['v']:
            _NOTIF_INDEX_WARNED['v'] = True
            _log(f'[FEED] notifications read the whole set: create the composite index '
                 f'notifications (user_email ASC, created_at DESC) to bound it ({e!r:.300})')
        return _notif_rows(col.where('user_email', '==', email).stream()), False


@feed_bp.route('/api/feed/notifications', methods=['GET'])
def list_notifications():
    """The caller's notifications, newest first (capped), plus unread count.

    D78-1891: this route is read on a 15-second beat by every signed-in
    person, so it reads a window: the `limit` newest rows (30 by default,
    200 for an open list), and the unseen rows for the badge through their
    own equality query (no composite index), capped. The newest 200 are kept
    per person; the older ones are pruned when a full list read finds them."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    # D79-46: desk reminders go off lazily on this beat (at most once every
    # 30 seconds per process; the desk module never raises), before the read,
    # so a reminder that fires now is in this very answer.
    _desk_n = _deps.get('desk')
    if _desk_n and _desk_n.fire_due_reminders():
        _live_mark('desk', 'chats_all')   # D78-2382: a fired reminder lifts its ticket on every desk
    try:
        # ?limit= up to 200 for the notifications page and, since D78-306, for
        # the bell's popover too: its Unread tab filters the whole stream and
        # only then keeps the newest 20 rows.
        limit = _as_int_common(request.args.get('limit'), default=30)
        limit = max(1, min(NOTIF_KEEP, limit or 30))
        # A full list read asks for one row past the keep line, so it knows
        # when there is anything to prune.
        _asked = NOTIF_KEEP + 1 if limit >= NOTIF_KEEP else limit
        items, bounded = _newest_notifications(email, _asked)
        # Only a small window that came back full can have unseen rows below it.
        _more_below = bounded and _asked < NOTIF_KEEP and len(items) >= _asked
        if bounded and len(items) > NOTIF_KEEP:
            items = _notif_rows(_db().collection(NOTIFICATIONS_COLLECTION)
                                .where('user_email', '==', email).stream())
        # Keep the newest 200 per person; older ones are pruned on read.
        for stale in items[NOTIF_KEEP:]:
            try:
                _db().collection(NOTIFICATIONS_COLLECTION).document(stale['id']).delete()
            except Exception:
                pass
        items = items[:NOTIF_KEEP]
        # D78-702: a bell row about a post that no longer exists is pruned
        # on read, so no path that removed a post without its notifications
        # (an older deletion, a store edited by hand) can leave a door to a
        # hole in anybody's bell. One batched read covers every post named.
        # The bell is read on a 15-second beat and on every move between
        # pages, and that read would cost one document read per post named
        # each time; a real deletion already takes its notifications with it
        # (D33-07), so the sweep only runs once per person per ten minutes.
        pids = sorted(set(n['post_id'] for n in items if isinstance(n.get('post_id'), str) and n.get('post_id')))
        orphans = []
        _now_s = _time_mod.time()
        # D78-1891: the beat's small window and a full list keep their own
        # clocks, so a beat that swept its 30 rows never lets an open list's
        # older rows skip their sweep.
        _sweep_key = email + ('|list' if limit >= NOTIF_KEEP else '')
        if pids and _now_s - _ORPHAN_SWEEP_AT.get(_sweep_key, 0) >= ORPHAN_SWEEP_EVERY_S:
            _ORPHAN_SWEEP_AT[_sweep_key] = _now_s
            try:
                alive = set(s.id for s in _db().get_all([_post_ref(p) for p in pids]) if s.exists)
                orphans = [n for n in items if isinstance(n.get('post_id'), str) and n.get('post_id') and n['post_id'] not in alive]
                for n in orphans:
                    try:
                        _db().collection(NOTIFICATIONS_COLLECTION).document(n['id']).delete()
                    except Exception:
                        pass
                if orphans:
                    gone = set(n['id'] for n in orphans)
                    items = [n for n in items if n['id'] not in gone]
            except Exception as e:
                _log(f'[FEED] orphan notification sweep failed (non-fatal): {e}')
        # D78-1891: `unread` counts the rows this read returns (the frontend
        # draws the bold rows from the rows themselves).
        unread = sum(1 for n in items[:limit] if not n.get('read'))
        # D33-02 (required, the Facebook anatomy): the BADGE counts what the
        # person has never laid eyes on (`seen`); `read` (opened) drives
        # the bold rows. Legacy docs without the field count as seen when
        # already read.
        unseen_ids = set(n['id'] for n in items if not n.get('seen', n.get('read', False)))
        if _more_below:
            # D78-1891: the unseen rows outside the window are found by their
            # own equality query (user_email and seen, no composite index),
            # capped: the badge caps at 9+ and names at most 100 new.
            try:
                for s_ in (_db().collection(NOTIFICATIONS_COLLECTION).where('user_email', '==', email)
                           .where('seen', '==', False).limit(NOTIF_UNSEEN_CAP + 1).stream()):
                    unseen_ids.add(s_.id)
            except Exception as e:
                _log(f'[FEED] unseen count read failed (non-fatal): {e}')
            unseen_ids -= set(n['id'] for n in orphans)   # swept above: gone
        unseen = min(len(unseen_ids), NOTIF_UNSEEN_CAP + 1)
        return jsonify({'success': True, 'notifications': items[:limit], 'unread': unread, 'unseen': unseen})
    except Exception as e:
        _log(f'[FEED] list_notifications error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


_LEGACY_SEEN_SWEPT = set()   # D78-2103: people whose pre-`seen` rows this process has healed


def _rows_to_mark(email, ids, seen_only, post_id):
    """D78-2103: the notifications one mark-as-read call can change, read
    by what the call names instead of streaming every row the person has on
    every click (up to the 200 kept, D78-1891):
    - `ids`: those rows, fetched by id in one batched read, the caller's own only;
    - `post_id`: that post's rows (two equality filters, no composite index);
    - `seen`: the unseen rows. A row written before the `seen` field
      existed (D33-02) is invisible to that filter, so the first such call
      per person per process also reads the unread rows once and the loop
      writes `seen` onto them, after which every row carries the field;
    - nothing: the unread rows.
    The loop in mark_notifications_read decides each row exactly as before."""
    col = _db().collection(NOTIFICATIONS_COLLECTION)
    if ids is not None:
        want = [i for i in dict.fromkeys(ids) if _valid_id(i)]
        if not want:
            return []
        return [snap for snap in _db().get_all([col.document(i) for i in want])
                if snap.exists and ((snap.to_dict() or {}).get('user_email') or '') == email]
    if post_id is not None:
        return list(col.where('user_email', '==', email).where('post_id', '==', post_id).stream())
    if seen_only:
        out = {snap.id: snap for snap in col.where('user_email', '==', email).where('seen', '==', False).stream()}
        if email not in _LEGACY_SEEN_SWEPT:
            _LEGACY_SEEN_SWEPT.add(email)
            for snap in col.where('user_email', '==', email).where('read', '==', False).stream():
                if 'seen' not in (snap.to_dict() or {}):
                    out.setdefault(snap.id, snap)
        return list(out.values())
    return list(col.where('user_email', '==', email).where('read', '==', False).stream())


@feed_bp.route('/api/feed/notifications/read', methods=['POST'])
def mark_notifications_read():
    """Mark the caller's notifications (D33-02, the Facebook anatomy):
    - no body: everything READ (opened) - the Clear all button;
    - `ids`: only those rows read (a clicked row keeps the others bold);
    - `seen: true`: everything SEEN (the badge clears the moment the list
      is in front of the person; rows stay bold until opened);
    - `post_id`: every notification about that post read - the person saw
      the element itself somewhere else, so the emphasis clears."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    try:
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            body = {}
        ids = body.get('ids')
        ids = [i for i in ids if isinstance(i, str)][:50] if isinstance(ids, list) else None
        seen_only = body.get('seen') is True
        post_id = body.get('post_id') if isinstance(body.get('post_id'), str) else None
        batch = _db().batch()
        count = 0
        for snap in _rows_to_mark(email, ids, seen_only, post_id):   # D78-2103
            n = snap.to_dict() or {}
            if seen_only:
                if n.get('seen'):
                    continue
                batch.update(snap.reference, {'seen': True})
            else:
                if post_id is not None:
                    if n.get('post_id') != post_id or n.get('read'):
                        continue
                elif ids is not None:
                    if snap.id not in ids:
                        continue
                elif n.get('read'):
                    continue
                batch.update(snap.reference, {'read': True, 'seen': True})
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
        'files': _post_media_shown(post),   # ART-HD2 (D78-2811)
        'co_contributors': [],
        'when_featured': '',
        'specific_month': '',
        'notes': 'From the BriteSide feed',
    }


def _map_culture(post, content_types):
    title = post.get('title') or ''
    body = post.get('body') or ''
    content = (title + ' · ' + body).strip(' ·') if title else body
    link = (post.get('link_card') or {}).get('url', '')
    if link:
        content = (content + '\n\n' + link).strip()
    return CULTURE_SUBMISSIONS, {
        'content_types': content_types,
        'files': _post_media_shown(post),   # ART-HD2 (D78-2811)
        'content': content,
        'why_fits': 'From the BriteSide feed',
    }


def _queue_payload(post):
    """Return (collection, mapped fields) for a post's category, or (None, None)
    for the categories no queue takes by category (birthday, anniversary and
    the other system posts). General and question map to the culture queue as
    'Other' (D37-21; D78-1004)."""
    category = post.get('category')
    if category == 'team_update':
        return _map_team_update(post)
    if category == 'shout_out':
        return _map_culture(post, ['Shout-out'])
    if category == 'fun_media':
        if _post_media_shown(post):   # ART-HD2 (D78-2811)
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
    if category == 'general':
        # D37-21 (required): General posts opt in like any other - the culture queue
        # keeps them as 'Other'. (Supersedes the D10-02 feed-only rule.)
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


def _annotate_queue_status(posts):
    """D78-110: stamp every post with its queue twin's STATUS - 'new',
    'deferred', 'used', 'approved', 'archived', or '' when it has no twin -
    so the curation strip reads the editor's decision instead of the mere
    existence of a pointer. One batched read serves a whole page. A post
    whose twin cannot be read keeps the old reading ('new'), never a wrong
    'not queued'."""
    lookups = []
    for post in posts:
        qr = post.get('queue_ref') or {}
        if qr.get('collection') and qr.get('id'):
            post['queue_status'] = 'new'
            lookups.append((post, _db().collection(qr['collection']).document(qr['id'])))
        else:
            post['queue_status'] = ''
            post['used_in_issue'] = False
    if lookups:
        try:
            statuses = {}
            for doc in _db().get_all([ref for _, ref in lookups]):
                if doc.exists:
                    statuses[doc.reference.path] = (doc.to_dict() or {}).get('status', '') or 'new'
            for post, ref in lookups:
                post['queue_status'] = statuses.get(ref.path, '')
                post['used_in_issue'] = post['queue_status'] in USED_STATUSES
        except Exception as e:
            _log(f'[FEED] queue status read failed (non-fatal): {e}')
            for post, _ref in lookups:
                post.setdefault('used_in_issue', False)
    return posts


def _queue_annotate(post):
    """The single-post form of _annotate_queue_status (D78-110)."""
    _annotate_queue_status([post])
    return post


def _sync_queue_doc(post):
    """Re-map post fields onto its queue twin unless an issue already used it.
    KI-1 (D78-2758): the twin keeps the collection it was filed in when its
    post is relabelled (set_post_category), so it is mapped by that collection,
    never by the kind the post wears now: mapped by the kind, an edit would
    leave the old text where the curators read it and write the other kind's
    fields into the wrong queue."""
    ref, data = _queue_doc(post.get('queue_ref'))
    if not ref or data is None:
        return
    if (data.get('status') or '') in USED_STATUSES:
        return
    twin = post['queue_ref'].get('collection')
    kind_collection, fields = _queue_payload(post)
    if kind_collection and kind_collection != twin:
        if twin == UPDATE_SUBMISSIONS:
            _, fields = _map_team_update(post)
        elif twin == CULTURE_SUBMISSIONS:
            _, fields = _map_culture(post, data.get('content_types') or ['Other'])
        else:
            return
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
# Daily seeder: birthdays, company milestones, welcome posts (D78-1004)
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


def _auto_post_id(auto_key):
    """The id of the one auto post carrying this key, or None."""
    for snap in _db().collection(POSTS_COLLECTION).where('auto_key', '==', auto_key).limit(1).stream():
        return snap.id
    return None


def _auto_post_exists(auto_key):
    return _auto_post_id(auto_key) is not None


def create_welcome_post(body, portrait, auto_key, new_hire_email='', who=None):
    """A welcome card (D4-10): like a birthday post, with the portrait as its
    media. Every welcome is queued for the next issue automatically (Required:
    onboarding posts are always part of the next newsletter - editors polish
    the entry in the builder), and the new person is nudged to add a few lines
    on their work.

    D78-127: a second call for a welcome that is
    already on the feed returns the EXISTING post's id, never None, so the
    ticket keeps its link to the post it published."""
    _already = _auto_post_id(auto_key)
    if _already:
        return _already
    _stamp = _now_iso()
    post = {
        'author_email': SYSTEM_AUTHOR_EMAIL, 'author_name': SYSTEM_AUTHOR_NAME, 'kind': 'rich', 'title': '',
        'body': body, 'media': [portrait] if portrait else [], 'link_card': None, 'category': 'welcome',
        # D58-01 (required): the welcome post is a SHOWCASE, so its renderer is
        # given the person's real fields instead of parsing them back out of
        # a sentence - and the portrait may be absent, in which case the
        # stage shows their department placeholder until one is uploaded.
        'welcome': dict(who or {}),
        'reactions': {}, 'comment_count': 0, 'queue_ref': None, 'auto_key': auto_key,
        'created_at': _stamp, 'updated_at': _stamp,
    }
    # D84-B1-PRIVACY (T7): the portrait is a photo of the new hire, so it passes the hold rule with them as if tagged.
    # Held, it never reaches the post or its twin: the card draws their initials (D58-01's placeholder) until their
    # own Allow brings the portrait back (_hold_release, which re-maps the twin). A store that cannot say publishes
    # nothing now; the next run tries again.
    _hplan = []
    if portrait and new_hire_email:
        from backend import faces as _faces_mod
        try:
            _hplan = _faces_mod.hold_plan([portrait], [new_hire_email], SYSTEM_AUTHOR_EMAIL)
        except _faces_mod.ChoiceUnavailable:
            return None
    if _hplan:
        ref = _db().collection(POSTS_COLLECTION).document()
        _hrows = _hold_write(ref.id, post, _hplan, False, SYSTEM_AUTHOR_EMAIL)
        post.update({'media': [], 'kind': 'rich'})
        ref.set(post)
        _hold_tell(ref.id, post)
    else:
        _, ref = _db().collection(POSTS_COLLECTION).add(post)
    try:
        queue_ref = _dual_write(ref.id, post)
        if queue_ref:
            ref.set({'queue_ref': queue_ref}, merge=True)
    except Exception as e:
        _log(f'[FEED] welcome dual-write failed (non-fatal): {e}')
    _fv_wrote(ref.id)   # w1b: the feed view's index takes the new welcome at once, as it takes a person's post (D78-2644)
    if new_hire_email:
        try:
            notify(new_hire_email, 'comment',
                   'Welcome to BriteCo! Your welcome post is on the feed. Tap Post and share a few lines '
                   'about yourself professionally so the newsletter entry has your voice in it.',
                   ref.id, actor_name=SYSTEM_AUTHOR_NAME)
        except Exception:
            pass
    return ref.id


# D54-04 (required): ONE recognition platform is named at a time. Today that is
# Assembly; the day BriteRewards replaces the subscription, this constant and
# REWARDS_PLATFORM in index.html change together and nothing else does.
REWARDS_PLATFORM_NAME = 'Assembly'


def _viewer_true_admin():
    """D57-03 audit fix: 'platform admins' may start an anniversary post. The
    wall was the newsletter editor list alone, which left out the explicit
    platform-admin overrides. It is the TRUE admin set now (editors plus
    overrides) - deliberately not the leader fallback, because a title alone
    must never grant a voice over someone outside their own reports (the D42
    overreach law); a leader who IS the celebrant's manager already qualifies
    as their manager."""
    g = _deps.get('groups')
    try:
        return bool(g and g.is_true_admin()) or _is_editor()
    except Exception:
        return _is_editor()


def anniversary_post_id(email, year):
    """The one anniversary post for this person and year, if somebody with
    the standing to write it already did (D57-03). Keeps the rail honest:
    the Write door disappears the moment a post exists, so nobody can make
    a second one and no redundancy reaches the feed."""
    key = f'anniversary-{(email or "").strip().lower()}-{year}'
    for snap in _db().collection(POSTS_COLLECTION).where('auto_key', '==', key).stream():
        d = snap.to_dict() or {}
        if not d.get('hidden'):
            return snap.id
    return None


def _create_auto_post(category, auto_key, body):
    _stamp = _now_iso()
    _, ref = _db().collection(POSTS_COLLECTION).add({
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
    _fv_wrote(ref.id)   # w1b: the feed view's index takes the seeded card at once (D78-2644)


def run_seed():
    """Create today's birthday, company milestone and welcome posts.
    Idempotent via auto_key, so the manual endpoint can be re-run safely.
    Returns counts; `anniversary` stays in them at 0, because a work
    anniversary is never auto-posted (D57-03, D78-1004).

    D78-1890: each kind of card is written on its own, so one bad record
    (a milestone stored with an unreadable year) or one failed write never
    costs the other cards of the day. Every kind is tried; then, if any
    failed, the run raises, so the lazy caller lets the day's marker go and
    the next feed read tries again (the manual endpoint reports it)."""
    today = _deps['now']()
    month, day, year = today.month, today.day, today.year
    created = {'birthday': 0, 'anniversary': 0, 'milestone': 0, 'welcome': 0}
    failed = []

    def _falls_today(m, d):
        """D78-124: a 29 February birthday
        is greeted on 28 February in a common year, so nobody waits four
        years for their card."""
        occ = annual_date(year, m, d)
        return bool(occ and occ.month == month and occ.day == day)

    # Same-day birthdays celebrate together in ONE post (Required: one card, not
    # separate). The auto_key carries every email so greeted-detection works.
    try:
        bday_people = []
        for emp in _deps['list_employees']():
            if emp.get('active') is False or emp.get('hide_birthday'):
                continue
            email = (emp.get('email') or '').strip().lower()
            if not email:
                continue
            if _falls_today(_as_int(emp.get('birthday_month')), _as_int(emp.get('birthday_day'))):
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
                # D78-1446: the stored words carry no "today". The card keeps its
                # own date and its Birthday chip, so the sentence reads true on
                # the day and every day it is scrolled past afterwards.
                _create_auto_post(
                    'birthday', key,
                    f"It's {who}! Drop your wishes in the comments.")
                created['birthday'] += len(names)
    except Exception as e:
        failed.append(f'birthday: {e!r}')

    # D57-03 (required): a work anniversary is NOT auto-posted. It lives on the
    # celebrations rail, where anyone celebrates with one click, and only the
    # celebrant's own manager or a platform admin may START a post about it,
    # in their own words, through POST /api/feed/anniversary-post. (D78-1004:
    # the empty roster loop that stood here wrote nothing and is gone.)

    # Company milestones (D4-06): one system post per milestone on its day.
    events_mod = _deps.get('events')
    try:
        milestones = events_mod.milestones_today(today) if events_mod else []
    except Exception as e:
        milestones = []
        failed.append(f'milestones: {e!r}')
    for m in milestones:
        try:
            title = str(m.get('title') or '').strip()
            if not title:
                continue   # D78-1890: a milestone with no name has no card to write
            key = f"milestone-{m['id']}-{year}"
            if not _auto_post_exists(key):
                # D78-1890: the founding year is read as a number or not at
                # all; a year stored as words used to raise here and end the
                # whole day's run.
                since = _as_int(m.get('year'))
                yrs = (year - since) if since else 0
                # D78-1446: no "today" frozen into the stored words (the card
                # carries its own date).
                body = (f"**{title}**: BriteCo marks {yrs} {'year' if yrs == 1 else 'years'}." if yrs > 0
                        else f"**{title}**: a BriteCo milestone.")
                if isinstance(m.get('description'), str) and m['description'].strip():
                    body += ' ' + m['description'].strip()
                _create_auto_post('milestone', key, body)
                created['milestone'] += 1
        except Exception as e:
            failed.append(f"milestone {m.get('id')}: {e!r}")

    onboarding_mod = _deps.get('onboarding')
    try:
        created['welcome'] = onboarding_mod.publish_due() if onboarding_mod else 0
    except Exception as e:
        failed.append(f'welcome: {e!r}')
    _log(f"[FEED] Seed ran: {created['birthday']} birthday, {created['anniversary']} anniversary, {created['milestone']} milestone, {created['welcome']} welcome post(s)")
    if failed:
        raise RuntimeError('the seeder could not finish: ' + '; '.join(failed))
    return created


# D78-1446: the celebration cards written before the stored words lost their
# "today" are healed where they are already read - on the feed page that
# shows them and on the celebrations rail - so a card from last week no
# longer claims the birthday or the milestone is happening now. Only the
# exact sentences the seeder used to write are touched, a system post has no
# author who could have edited them, and a healed card never matches again,
# so the write happens once per card.
_FROZEN_TODAY = (
    ('birthday', _re.compile(r"^(It's .+)( today)(! Drop your wishes in the comments\.)$", _re.S)),
    ('milestone', _re.compile(r"^(\*\*.+?\*\*: BriteCo marks \d+ years?)( today)(\..*)$", _re.S)),
    ('milestone', _re.compile(r"^(\*\*.+?\*\*: a BriteCo milestone)(, today)(\..*)$", _re.S)),
)


def _heal_frozen_today(ref, d):
    """Rewrite one celebration card's legacy "today" sentence (D78-1446),
    in the store and in the dict the caller is about to use."""
    try:
        if d.get('category') not in ('birthday', 'milestone') or not d.get('auto_key') \
                or (d.get('author_email') or '') != SYSTEM_AUTHOR_EMAIL:
            return
        body = d.get('body') or ''
        for cat, rx in _FROZEN_TODAY:
            mt = rx.match(body) if d.get('category') == cat else None
            if mt:
                d['body'] = mt.group(1) + mt.group(3)
                ref.update({'body': d['body']})
                return
    except Exception as e:
        _log(f'[FEED] celebration wording heal failed (non-fatal): {e}')


# D78-1890: a claimed run that never finished (its process was stopped
# mid-way) is let go after this long, so the day's cards are retried. The
# feed is the hottest route, so a claimed marker is read back at most once
# per SEED_CHECK_EVERY_S per process, never on every read.
SEED_STALE_S = 15 * 60
SEED_CHECK_EVERY_S = 5 * 60
_SEED_CHECKED_AT = {}


def _maybe_seed_today():
    """Lazy daily seed: first feed load of the day wins the marker-create race
    (Firestore create() fails on an existing doc) and runs the seeder. Any
    failure is swallowed; seeding must never break the feed.

    D78-1890: the marker says how the run went. It is created 'running', set
    'done' when the seeder returns, and deleted when the seeder fails, so the
    next feed read tries again instead of finding the day already claimed and
    losing a birthday to one passing error. A 'running' marker older than
    SEED_STALE_S belongs to a run that died, and is let go the same way. A
    marker from before this rule has no status and counts as done."""
    db = _db()
    if not db:
        return
    try:
        today = _deps['now']().strftime('%Y-%m-%d')
        marker = db.collection(FEED_META_COLLECTION).document(f'seed-{today}')
        try:
            marker.create({'ran_at': _now_iso(), 'trigger': 'lazy', 'status': 'running'})
        except _ALREADY_EXISTS:
            _now_s = _time_mod.time()
            if _now_s - _SEED_CHECKED_AT.get(today, 0) < SEED_CHECK_EVERY_S:
                return  # someone else already seeded today (checked a moment ago)
            _SEED_CHECKED_AT.clear()
            _SEED_CHECKED_AT[today] = _now_s
            try:
                m = marker.get().to_dict() or {}
                if m.get('status') == 'running':
                    from datetime import datetime as _dt
                    began = _dt.fromisoformat(str(m.get('ran_at') or '')[:19])
                    now_l = _dt.fromisoformat(_now_iso()[:19])
                    if (now_l - began).total_seconds() > SEED_STALE_S:
                        marker.delete()   # the next read claims the day afresh
            except Exception as e:
                _log(f'[FEED] seed marker check failed (non-fatal): {e}')
            return  # someone else already seeded today (or is seeding now)
        try:
            run_seed()
        except Exception:
            marker.delete()   # D78-1890: let the next read try again
            raise
        marker.update({'status': 'done', 'done_at': _now_iso()})
        _live_mark('posts', 'celebrations')   # D79-04: the day's seeded posts are news to everyone
    except Exception as e:
        _log(f'[FEED] Lazy seed failed (non-fatal, retried on the next read): {e}')


# ---------------------------------------------------------------------------
# The feed view: sort and filter on the server (D78-2644, CAT-2)
# ---------------------------------------------------------------------------
# Required 2026-10-14: sorting options that make sense (newest posts, recent
# activity, with media and others), the most advanced setup for sorting and
# filtering both. Every list of posts (the feed, a
# group, an event or milestone corner, a profile's column) is sorted and
# filtered HERE, over every post the viewer may see, never over the page a
# browser happens to hold: twenty loaded posts filtered for Polls would show two
# and an end that is not the end (the starvation D78-002 fixed for walls).
#
# The plain view (Newest, nothing filtered) keeps list_posts' windowed scan,
# untouched. Any other view reads the feed index: one row per post holding
# the facts the sorts and facets read and the few fields the walls read
# (_fv_row, _fv_walls), never the post's words, media or poll. One stream of
# the posts collection builds it; a write to a post on this process puts that
# post's row right with one get_all, and another process's write (seen in the
# live stamps) rebuilds it at most once every FV_REBUILD_MIN_S (the index
# block below says how). The page itself is then read fresh with get_all (at
# most PAGE_MAX documents, refilled when a post is gone) and passes the same
# walls again, so a card never shows a stale count or a post that was hidden
# a moment ago.
FV_SORTS = ('new', 'activity', 'trending', 'top', 'discussed', 'old')
FV_PERIODS = {'week': 7, 'month': 30, 'year': 365, 'all': 0}   # Top and Most discussed
FV_KINDS = ('general', 'team_update', 'shout_out', 'fun_media', 'question', 'celebrations')
FV_HAS = ('photo', 'video', 'link', 'file', 'poll')
FV_ABOUT = ('mentions', 'mine', 'following', 'reacted', 'commented')
FV_CONV = ('comments', 'none', 'unanswered')
FV_CUR = ('stand', 'news', 'queued')
FV_DATES = ('today', '7d', '30d', 'year')
FV_PEOPLE_MAX = 30           # people listed in the Posted by facet's counts
FV_LIST_MAX = 40             # values one multi-value facet may name
FV_INDEX_BACKSTOP_S = 120    # the index is rebuilt at least this often
FV_HEAL_PER_BUILD = 24       # older posts given their activity facts per build, the most recently active first
FV_HEAL_BUDGET_S = 0.5       # and the time a build may spend on them
FV_AUTO_MIN = 5              # posts an automatic period must hold (D78-2643): an order needs a few to mean something
FV_VIDEO_EXT = ('.mp4', '.mov', '.webm', '.m4v')
FV_PREFS_COLLECTION = 'feed_prefs'
FV_VIEWS_MAX = 12            # saved views per person
FV_VIEW_NAME_MAX = 40
FV_QUERY_MAX = 1200
_FV_DRIVE = _re.compile(r'^https?://(?:drive|docs)\.google\.com/', _re.I)
_FV_URL = _re.compile(r'(?:^|\s)https?://', _re.I)


def _fv_tz():
    import pytz
    return pytz.timezone('America/Chicago')


def _fv_epoch(iso):
    """An ISO time (any offset, or none: read as Chicago) as epoch seconds; 0
    for nothing. Stored times carry mixed offsets (-05:00 and +00:00), so the
    view never compares them as strings."""
    from datetime import datetime as _dt
    s = str(iso or '').strip()
    if not s:
        return 0.0
    if s.endswith('Z'):
        s = s[:-1] + '+00:00'
    try:
        d = _dt.fromisoformat(s)
    except ValueError:
        try:
            d = _dt.fromisoformat(s[:19])
        except ValueError:
            return 0.0
    if d.tzinfo is None:
        d = _fv_tz().localize(d)
    return d.timestamp()


def _fv_day_start(date_str):
    """Chicago midnight of YYYY-MM-DD as epoch seconds, or None."""
    from datetime import datetime as _dt
    try:
        d = _dt.strptime(str(date_str or '')[:10], '%Y-%m-%d')
    except ValueError:
        return None
    return _fv_tz().localize(d).timestamp()


def _fv_list(raw, allowed=None, lower=True):
    out = []
    for part in str(raw or '').split(','):
        v = part.strip()
        if lower:
            v = v.lower()
        if not v or len(v) > 160 or (allowed is not None and v not in allowed) or v in out:
            continue
        out.append(v)
        if len(out) >= FV_LIST_MAX:
            break
    return out


def _fv_has_set(post):
    out = set()
    for u in post.get('media') or []:
        if not isinstance(u, str):
            continue
        low = u.split('?')[0].lower()
        if low.endswith(FV_VIDEO_EXT):
            out.add('video')
        elif '/api/media/mascot/' in low or '/static/mascot/' in low:
            continue   # a sticker is not a photo
        else:
            out.add('photo')
    card = post.get('link_card') or {}
    url = card.get('url') if isinstance(card, dict) else ''
    if url and _FV_DRIVE.match(url):
        out.add('file')
    elif url:
        out.add('link')
    if 'link' not in out and _FV_URL.search(_re.sub(r'<[^>]+>', ' ', post.get('body') or '')):
        out.add('link')
    if isinstance(post.get('poll'), dict) and (post['poll'].get('options') or post['poll'].get('question')):
        out.add('poll')
    return out


def _fv_kind(post):
    cat = post.get('category') or 'general'
    if cat in AUTO_CATEGORIES:
        return 'celebrations'
    # D78-2887: a word only the store holds (an old import's "notice") is read as General, the kind the card
    # names it, so the General view holds every post its pill calls General and no view is keyed by a raw word
    return cat if cat in ALL_CATEGORIES else 'general'


# A #tag and what follows it up to the next space or #: the only text the walls read (_in_corner).
_FV_HASH = _re.compile(r'(?:^|[^A-Za-z0-9])(#[^\s#]{1,120})')
import sys as _fv_sys
_FV_IN = _fv_sys.intern   # an author, a kind, a group: one string held once however many posts name it


def _fv_walls(post):
    """What the walls read of a post (list_posts' _walled_off and _in_corner), read as a post is
    (walls.get('group_id')), and nothing else: never its words, media, poll or reactions. Only the fields
    that are set are kept (most posts keep their author alone). A corner's #tag is the only text the
    walls read, so `body` keeps the #tags alone, each with what follows it to the next space (which
    _in_corner's own match reads)."""
    out = {'author_email': _FV_IN(str(post.get('author_email') or ''))}
    if post.get('hidden'):
        out['hidden'] = True
    if post.get('face_wait'):
        out['face_wait'] = True   # D84-B1-PRIVACY: list_posts' _walled_off reads it
    if post.get('publish_at'):
        out['publish_at'] = post['publish_at']
    if post.get('group_id'):
        out['group_id'] = _FV_IN(str(post['group_id']))
    tg = tuple(t for t in (post.get('tag_groups') or []) if t)
    if tg:
        out['tag_groups'] = tg
    et = tuple(t for t in (post.get('event_tags') or []) if t)
    if et:
        out['event_tags'] = et
    text = (post.get('title') or '') + ' ' + _re.sub(r'<[^>]+>', ' ', post.get('body') or '')
    if '#' in text:
        tags = ' '.join(m.group(1) for m in _FV_HASH.finditer(text))
        if tags:
            out['body'] = tags
    return out


def _fv_set(values):
    """A post's small set of addresses or ids (its followers, commenters, groups) as a sorted tuple:
    a tuple of a few names weighs a fraction of a set's 216 bytes, and `in` reads it the same."""
    return tuple(sorted(set(_FV_IN(str(v).lower()) for v in (values or []) if isinstance(v, str) and v)))


def _fv_row(post, depts=None):
    """One post's facts for the view: the numbers the sorts read, the small sets the facets read (tuples),
    and `p`, the fields its walls read (_fv_walls). Never the post itself: a page is read fresh
    (_fv_answer). About 1.2 KB a post in memory, whatever the length of its words (measured on 3,022
    posts, D78-2644)."""
    rx_by = set()
    for members in (post.get('reactions') or {}).values():
        if isinstance(members, list):
            rx_by.update(str(m).lower() for m in members if isinstance(m, str))
    text = (post.get('title') or '') + ' ' + _re.sub(r'<[^>]+>', ' ', post.get('body') or '')
    try:
        mentions = set(_mentioned_emails(text)) if '@' in text else set()
    except Exception:
        mentions = set()
    for t in post.get('tagged_people') or []:
        em = t.get('email') if isinstance(t, dict) else t
        if isinstance(em, str) and em:
            mentions.add(em.strip().lower())
    created = _fv_epoch(post.get('created_at'))
    act = max(created, _fv_epoch(post.get('activity_at')))
    author = (post.get('author_email') or '').lower()
    cc = int(post.get('comment_count') or 0) if isinstance(post.get('comment_count'), (int, float)) else 0
    mcc = post.get('media_comment_counts') if isinstance(post.get('media_comment_counts'), dict) else {}
    qr = post.get('queue_ref') if isinstance(post.get('queue_ref'), dict) else {}
    has = _fv_has_set(post)
    return {
        'id': post.get('id') or '', 'p': _fv_walls(post),
        'c': created, 'a': act,
        'ak': _FV_IN(str(post.get('activity_kind') or '')) if act > created else '',
        'kind': _FV_IN(str(_fv_kind(post))), 'has': tuple(h for h in FV_HAS if h in has),
        'by': _FV_IN(author), 'dept': (depts or {}).get(author, ''),
        'rx': len(rx_by), 'rx_by': _fv_set(rx_by),
        'cc': cc,
        'mentions': _fv_set(mentions),
        'followers': _fv_set(post.get('followers')),
        'commenters': _fv_set(post.get('commenters')),
        'groups': _fv_set([post.get('group_id') or ''] + [t for t in (post.get('tag_groups') or []) if isinstance(t, str)]),
        'corners': _fv_set([t for t in (post.get('event_tags') or []) if isinstance(t, str)]),
        'stand': bool((post.get('stand') or {}).get('queued')) if isinstance(post.get('stand'), dict) else False,
        'qr': (qr['collection'], qr['id']) if qr.get('collection') and qr.get('id') else None,
        'qs': '',
        # a post from before Recent activity, with comments, whose activity facts are not read yet (D78-2645)
        'heal': bool(not post.get('activity_v') and not post.get('publish_at')
                     and (cc > 0 or any(isinstance(n, (int, float)) and n > 0 for n in mcc.values()))),
    }


def _fv_heal_activity(ref, post):
    """D78-2645: a post written before Recent activity existed learns its
    activity facts once: when its newest comment was written and who has
    commented. activity_v marks it done, so the comments are read one time.
    Reactions carry no times, so an older reaction cannot be dated."""
    newest, who = '', set()
    try:
        for c in ref.collection(COMMENTS_SUBCOLLECTION).stream():
            cd = c.to_dict() or {}
            who.add((cd.get('author_email') or '').lower())
            if _fv_epoch(cd.get('created_at')) > _fv_epoch(newest):
                newest = cd.get('created_at') or newest
    except Exception as e:
        _log(f'[FEED] activity heal read failed (non-fatal): {e}')
        return post
    who.discard('')
    patch = {'commenters': sorted(who), 'activity_v': 1}
    at_now = post.get('activity_at') or ''
    if newest and _fv_epoch(newest) > max(_fv_epoch(at_now), _fv_epoch(post.get('created_at'))):
        patch['activity_at'] = newest
        patch['activity_kind'] = 'comment'
    try:
        ref.update(patch)
    except Exception as e:
        _log(f'[FEED] activity heal write failed (non-fatal): {e}')
    post.update(patch)
    return post


def _thread_moved(ref):
    """D78-2895: a change inside a post's comments that leaves its counts where they were (a reaction on a
    comment given or taken back, a comment's words edited, a comment hidden or shown again) moves the post's
    thread_rev, so every open copy of the thread (the card's list, the one-post page, the photo viewer) reads
    it again on the next beat of the posts stamp, which the same write already moves. A comment written or
    deleted moves the counts, which the beat already compares. The write it rides on has landed already, so a
    stamp that fails is logged and never turns that write into an error."""
    try:
        ref.update({'thread_rev': _fx.Increment(1)})
    except Exception as e:
        _log(f'[FEED] thread_rev not moved: {e}')


def _fv_activity(kind, who=''):
    """D78-2645: what a comment or a reply, or a reaction given (never one taken back), adds to the update
    its route already makes: the post moves up Recent activity at no write of its own."""
    patch = {'activity_at': _now_iso(), 'activity_kind': kind}
    if kind == 'comment' and who:
        patch['commenters'] = _fx.ArrayUnion([who.lower()])
    return patch


# D78-2644: the feed index. One stream of the posts collection builds it (_fv_build); after that it is kept
# right at the cost of the writes themselves. A write to a post on this process reads that post again (one
# get_all) and replaces its row (_fv_patch, run by _fv_after_write), and every page a view shows refreshes
# the rows it read (_fv_refresh). Another process's write shows in the live stamps (posts, stand, queue);
# the stamps this process's own patched writes move are counted (_FV_EXPECT), so only a write it did not
# put right reads as news, and news rebuilds the index at most once every FV_REBUILD_MIN_S on this process.
# Until then the rows held answer: the page is read fresh and passes the walls again, so nothing shown is
# stale or walled off. FV_INDEX_BACKSTOP_S rebuilds it whatever the stamps say (15 seconds where no stamps
# run). A write that touches no post (a chat, the bell's read mark, a draft, feedback, a remembered sort, a
# saved view) never touches the index.
import threading as _fv_threading
FV_REBUILD_MIN_S = 30
FV_STAMPS = ('posts', 'stand', 'queue')
_FV_LOCK = _fv_threading.Lock()         # the rows, their version and the counts below
_FV_BUILD_LOCK = _fv_threading.Lock()   # one build at a time; the rows held answer meanwhile
_FV_EXPECT = {k: 0 for k in FV_STAMPS}  # stamp moves this process's own patched writes account for
_FV_INDEX = {'rows': None, 'ver': None, 'at': 0.0, 'depts': {}, 'building': False, 'touched': set(), 'gen': 0}
_FV_POST_PATH = _re.compile(r'^/api/feed/posts/([^/]+)')


def _fv_version():
    """The live stamps the index follows, {posts, stand, queue}, or None where no stamps run."""
    lv = _deps.get('live')
    if not lv:
        return None
    try:
        g = lv._globals()
        return {k: int(g.get(k, 0) or 0) for k in FV_STAMPS}
    except Exception:
        return None


def _fv_news(held, ver):
    """(news, settled): news when the stamps moved past what this process's own patched writes account
    for (another process wrote, or a write here was not put right); settled when they moved by exactly
    that. Called under _FV_LOCK."""
    moved = {k: ver[k] - held[k] for k in FV_STAMPS}
    news = any(moved[k] > _FV_EXPECT[k] or moved[k] < 0 for k in FV_STAMPS)
    return news, all(moved[k] == _FV_EXPECT[k] for k in FV_STAMPS)


def _fv_depts():
    depts = {}
    try:
        for e in _deps['list_employees']():   # the roster, cached in-process for 30 seconds (D21-09)
            em = (e.get('email') or '').strip().lower()
            if em:
                depts[em] = (e.get('department') or '').strip()
    except Exception:
        pass
    return depts


def _fv_queue_states(rows):
    """Each row's newsletter state, read from its queue twin: one get_all for them all."""
    want = [(r, _db().collection(r['qr'][0]).document(r['qr'][1])) for r in rows if r.get('qr')]
    if not want:
        return
    for r, _ in want:
        r['qs'] = 'new'
    try:
        st = {}
        for doc in _db().get_all([ref for _, ref in want]):
            if doc.exists:
                st[doc.reference.path] = (doc.to_dict() or {}).get('status', '') or 'new'
        for r, ref in want:
            r['qs'] = st.get(ref.path, '')
    except Exception as e:
        _log(f'[FEED] view index queue read failed (non-fatal): {e}')


def _fv_build():
    """One stream of the posts collection: every post's row, the newsletter states (one get_all), and the
    activity facts of at most FV_HEAL_PER_BUILD older posts with comments, the most recently active first,
    within FV_HEAL_BUDGET_S (a first build on a large store never holds a read up for long; later builds
    heal the rest)."""
    t0 = _time_mod.monotonic()
    ver = _fv_version()
    with _FV_LOCK:
        gen = _FV_INDEX['gen']
        for k in FV_STAMPS:
            _FV_EXPECT[k] = 0
        _FV_INDEX['building'] = True
        _FV_INDEX['touched'] = set()
    try:
        depts = _fv_depts()
        rows, heal = {}, []
        for snap in _db().collection(POSTS_COLLECTION).stream():
            post = snap.to_dict() or {}
            post['id'] = snap.id
            row = _fv_row(post, depts)
            rows[snap.id] = row
            if row['heal']:
                heal.append(snap.id)
        healed = 0
        if heal:
            heal.sort(key=lambda pid: rows[pid]['a'], reverse=True)
            t1 = _time_mod.monotonic()
            try:
                for snap in _db().get_all([_post_ref(pid) for pid in heal[:FV_HEAL_PER_BUILD]]):
                    if not snap.exists or _time_mod.monotonic() - t1 > FV_HEAL_BUDGET_S:
                        continue
                    post = snap.to_dict() or {}
                    post['id'] = snap.id
                    rows[snap.id] = _fv_row(_fv_heal_activity(snap.reference, post), depts)
                    healed += 1
            except Exception as e:
                _log(f'[FEED] activity heal skipped (non-fatal): {e}')
        _fv_queue_states(list(rows.values()))
    except Exception:
        with _FV_LOCK:
            _FV_INDEX['building'] = False
        raise
    with _FV_LOCK:
        touched = _FV_INDEX['touched']
        _FV_INDEX['building'] = False
        _FV_INDEX['touched'] = set()
        if _FV_INDEX['gen'] != gen:
            return   # a dev restore replaced the store this build read
        _FV_INDEX.update({'rows': rows, 'ver': ver, 'at': _time_mod.monotonic(), 'depts': depts})
    _log(f'[FEED] view index built: {len(rows)} posts, {healed} healed, {int((_time_mod.monotonic() - t0) * 1000)} ms')
    if touched:
        _fv_patch(touched)   # written while the stream ran: read again, so the new rows hold them


def _fv_index():
    """Every post's view facts (a list of rows). Built when there is none, after FV_INDEX_BACKSTOP_S, or
    when the stamps carry news and the last build is FV_REBUILD_MIN_S old; otherwise the rows held answer."""
    ix = _FV_INDEX
    ver = _fv_version()
    now = _time_mod.monotonic()
    with _FV_LOCK:
        held = ix['rows']
        if held is not None:
            age = now - ix['at']
            if ver is None:
                due = age >= 15
            elif ix['ver'] is None:
                due = True   # built where no stamps ran
            else:
                news, settled = _fv_news(ix['ver'], ver)
                if settled:
                    ix['ver'] = ver
                    for k in FV_STAMPS:
                        _FV_EXPECT[k] = 0
                due = age >= FV_INDEX_BACKSTOP_S or (news and age >= FV_REBUILD_MIN_S)
            if not due:
                return list(held.values())
    if not _FV_BUILD_LOCK.acquire(blocking=held is None):
        with _FV_LOCK:   # another request is building: the rows held answer
            return list(ix['rows'].values()) if ix['rows'] is not None else []
    try:
        with _FV_LOCK:
            if held is None and ix['rows'] is not None:
                return list(ix['rows'].values())   # the build this read waited on
        try:
            _fv_build()
            if ix['rows'] is None:
                _fv_build()   # a dev restore replaced the store while the first build read it
        except Exception as e:
            if held is None:
                raise
            _log(f'[FEED] view index rebuild failed, the rows held answer (non-fatal): {e}')
    finally:
        _FV_BUILD_LOCK.release()
    with _FV_LOCK:
        rows = ix['rows'] if ix['rows'] is not None else held
        return list(rows.values()) if rows is not None else []


def _fv_patch(ids):
    """D78-2644: posts this process just wrote are read again (one get_all) and their rows replaced; a post
    that is gone leaves. True when every row was put right (or no index is held yet)."""
    ids = sorted(set(i for i in ids if isinstance(i, str) and i and len(i) <= 200))
    if not ids:
        return True
    ix = _FV_INDEX
    with _FV_LOCK:
        if ix['rows'] is None:
            return True   # nothing held: the first build reads them
        if ix['building']:
            ix['touched'].update(ids)
        depts = ix['depts']
    try:
        snaps = list(_db().get_all([_post_ref(i) for i in ids]))
    except Exception as e:
        _log(f'[FEED] view index patch read failed (non-fatal, a build reads it): {e}')
        return False
    got, gone = {}, set(ids)
    for s in snaps:
        if not s.exists:
            continue
        post = s.to_dict() or {}
        post['id'] = s.id
        author = (post.get('author_email') or '').lower()
        if author and author not in depts:
            depts = dict(depts, **_fv_depts())   # a new author: the roster names their department
        got[s.id] = _fv_row(post, depts)
        gone.discard(s.id)
    _fv_queue_states(list(got.values()))
    with _FV_LOCK:
        if ix['rows'] is None:
            return True
        ix['depts'] = depts
        for pid in gone:
            ix['rows'].pop(pid, None)
        ix['rows'].update(got)
    return True


def _fv_refresh(docs, gone):
    """The rows of a page just read fresh take its facts (a write on another process shows here before the
    next build); a post that is gone leaves. A row whose newsletter twin changed waits for the build."""
    ix = _FV_INDEX
    with _FV_LOCK:
        if ix['rows'] is None or (not docs and not gone):
            return
        depts = ix['depts']
    new = {d['id']: _fv_row(d, depts) for d in docs}
    with _FV_LOCK:
        rows = ix['rows']
        if rows is None:
            return
        for pid, r in new.items():
            old = rows.get(pid)
            if old is None or old.get('qr') != r.get('qr'):
                continue
            r['qs'] = old['qs']
            rows[pid] = r
        for pid in gone:
            rows.pop(pid, None)


def _fv_touch(post_id=None):
    """A route names a post it wrote that its path does not name (a new post, the Stand's lineup, a
    report's post), or, called with none, that it wrote no post at all (a cheer)."""
    from flask import g, has_request_context
    if not has_request_context():
        return
    t = getattr(g, '_fv_touched', None)
    if t is None:
        t = g._fv_touched = set()
    if isinstance(post_id, str) and post_id:
        t.add(post_id)


def _fv_wrote(post_id):
    """w1b (2026-11-10): a post made where _fv_after_write never runs, a welcome published by the
    onboarding route (another blueprint) or a card the lazy seeder makes inside a feed read (a GET, or no
    request at all). Inside a feed write (the manual seed) the post is named for that hook, which also
    counts the stamps; anywhere else its row is put right here, so an editor whose remembered sort is
    answered from the index sees the welcome they just approved at once and not 30 to 120 s later (the
    stamp it moves then reads as news, and the next build after FV_REBUILD_MIN_S costs nothing wrong)."""
    try:
        from flask import has_request_context
        if has_request_context() and request.blueprint == feed_bp.name \
                and request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            _fv_touch(post_id)
        else:
            _fv_patch([post_id])
    except Exception as e:
        _log(f'[FEED] view index patch after an automatic post failed (non-fatal, a build reads it): {e}')


@feed_bp.after_request
def _fv_after_write(resp):
    """D78-2644: a successful write to a post on this process puts its row right at once (_fv_patch) and
    counts the stamps the request moves as this process's own. A write that names no post leaves the index
    alone (the stamps say whatever it changed)."""
    try:
        from flask import g
        if request.method not in ('POST', 'PUT', 'PATCH', 'DELETE') or not (200 <= resp.status_code < 300):
            return resp
        named = getattr(g, '_fv_touched', None)
        m = _FV_POST_PATH.match(request.path or '')
        if named is None and not m:
            return resp
        ids = set(named or ())
        if m:
            ids.add(m.group(1))
        if _fv_patch(ids):
            lv = _deps.get('live')
            fams = lv.will_bump(request.method, request.path, resp.status_code) if lv and hasattr(lv, 'will_bump') else set()
            with _FV_LOCK:
                if _FV_INDEX['rows'] is not None:
                    for k in FV_STAMPS:
                        if k in fams:
                            _FV_EXPECT[k] += 1
    except Exception as e:
        _log(f'[FEED] view index after-write skipped (non-fatal): {e!r}')
    return resp


def _fv_prefs_ref(email):
    return _db().collection(FV_PREFS_COLLECTION).document(_read_key(email))


# D78-2648: a person's view prefs, held in this process for FV_PREFS_TTL_S, so a feed read that names no sort
# (the first load, every 15-second beat of a plain feed) costs no read of its own; this process's own writes
# replace the copy at once, and another process's show within the minute.
FV_PREFS_TTL_S = 60
_FV_PREFS_MEMO = {}


def _fv_prefs(email, fresh=False):
    now = _time_mod.monotonic()
    hit = _FV_PREFS_MEMO.get(email)
    if hit and not fresh and now - hit[0] < FV_PREFS_TTL_S:
        return dict(hit[1])
    try:
        snap = _fv_prefs_ref(email).get()
        d = (snap.to_dict() or {}) if snap.exists else {}
    except Exception:
        return dict(hit[1]) if hit else {}
    if len(_FV_PREFS_MEMO) > 2000:
        _FV_PREFS_MEMO.clear()
    _FV_PREFS_MEMO[email] = (now, d)
    return dict(d)


def fv_reset():
    """D78-2644: forget the feed index and the remembered sorts this process holds (a dev restore
    replaced the store they were read from); a build running now is not kept."""
    with _FV_LOCK:
        _FV_INDEX.update({'rows': None, 'ver': None, 'at': 0.0, 'depts': {}, 'touched': set(), 'gen': _FV_INDEX['gen'] + 1})
        for k in FV_STAMPS:
            _FV_EXPECT[k] = 0
    _FV_PREFS_MEMO.clear()


def _fv_prefs_put(email, patch):
    _fv_prefs_ref(email).set(dict(patch, updated_at=_now_iso()), merge=True)
    d = _fv_prefs(email, fresh=True)
    _FV_PREFS_MEMO[email] = (_time_mod.monotonic(), d)
    return d


def _fv_parse(args, email, saved=None):
    """The view a request names, normalized. Values BriteSide does not know
    are dropped (a link from before a rename still opens), and the answer
    echoes the view that was applied, so the address can be put right."""
    v = {}
    sort = (args.get('sort') or '').strip().lower()
    period = (args.get('period') or '').strip().lower()
    if sort not in FV_SORTS:
        prefs = saved if saved is not None else (_fv_prefs(email) if email else {})
        sort = prefs.get('sort') if prefs.get('sort') in FV_SORTS else 'new'
        if period not in FV_PERIODS:
            period = prefs.get('period') or ''
    v['sort'] = sort
    # Top and Most discussed read a period; none named is the automatic one (_fv_auto_period).
    dated = sort in ('top', 'discussed')
    v['period'] = (period if period in FV_PERIODS else '') if dated else ''
    v['period_auto'] = dated and not v['period']
    kind = (args.get('kind') or '').strip().lower()
    cur = _fv_list(args.get('cur'), FV_CUR)
    if kind == 'stand':   # the retired Stand lineup chip's address (D78-2652): a curation state, not a kind
        kind = ''
        if 'stand' not in cur:
            cur.append('stand')
    v['kind'] = kind if kind in FV_KINDS else ''
    v['has'] = _fv_list(args.get('has'), FV_HAS)
    v['by'] = [b for b in _fv_list(args.get('by')) if b == 'me' or '@' in b]
    v['dept'] = _fv_list(args.get('dept'), lower=False)
    date = (args.get('date') or '').strip().lower()
    v['date'], v['lo'], v['hi'] = '', None, None
    if date in FV_DATES:
        v['date'] = date
    elif '..' in date:
        a, b = date.split('..', 1)
        lo, hi = _fv_day_start(a) if a else None, _fv_day_start(b) if b else None
        if hi is not None:
            hi += 86400   # the end day is included (a 23 or 25 hour day moves this by an hour at most)
        if lo is not None or hi is not None:
            if lo is not None and hi is not None and lo >= hi:
                lo, hi = None, None
            else:
                v['date'] = (a[:10] if lo is not None else '') + '..' + (b[:10] if hi is not None else '')
                v['lo'], v['hi'] = lo, hi
    v['about'] = _fv_list(args.get('about'), FV_ABOUT)
    seen = _fv_epoch(args.get('seen')) if (args.get('new') or '') in ('1', 'true') else 0.0
    v['new'] = seen > 0
    v['seen'] = seen
    conv = (args.get('conv') or '').strip().lower()
    v['conv'] = conv if conv in FV_CONV else ''
    v['in'] = [x for x in _fv_list(args.get('in')) if x[:2] in ('g:', 'e:')]
    v['cur'] = cur
    return v


def _fv_custom(v):
    """True when the view is anything but the plain one (Newest, nothing set)."""
    return bool(v['sort'] != 'new' or v['kind'] or v['has'] or v['by'] or v['dept'] or v['date']
                or v['about'] or v['new'] or v['conv'] or v['in'] or v['cur'])


def _fv_echo(v):
    """The applied view in the address's own words."""
    out = {'sort': v['sort']}
    if v['period']:
        out['period'] = v['period']
    if v.get('period_auto'):
        out['auto'] = 1   # the period was chosen for the view (_fv_auto_period); an address names none
    for k in ('kind', 'date', 'conv'):
        if v[k]:
            out[k] = v[k]
    for k in ('has', 'by', 'dept', 'about', 'in', 'cur'):
        if v[k]:
            out[k] = list(v[k])
    if v['new']:
        out['new'] = 1
    return out


def _fv_date_window(key, now):
    """(lo, hi) epoch seconds of a Date posted preset, Chicago time."""
    from datetime import datetime as _dt
    tz = _fv_tz()
    local = _dt.fromtimestamp(now, tz)
    if key == 'today':
        start = tz.localize(_dt(local.year, local.month, local.day))
        return start.timestamp(), None
    if key == 'year':
        return tz.localize(_dt(local.year, 1, 1)).timestamp(), None
    days = 7 if key == '7d' else 30
    return now - days * 86400, None


def _fv_tests(v, email, editor, now, ctx):
    """One predicate per facet that is set: {facet: row -> bool}."""
    t = {}
    if v['kind']:
        t['kind'] = lambda r: r['kind'] == v['kind']
    if v['has']:
        want = set(v['has'])
        t['has'] = lambda r: any(h in want for h in r['has'])
    if v['by']:
        people = set(email if b == 'me' else b for b in v['by'])
        t['by'] = lambda r: r['by'] in people
    if v['dept']:
        dd = set(v['dept'])
        t['dept'] = lambda r: r['dept'] in dd
    if v['date']:
        if v['date'] in FV_DATES:
            lo, hi = _fv_date_window(v['date'], now)
        else:
            lo, hi = v['lo'], v['hi']
        t['date'] = lambda r: (lo is None or r['c'] >= lo) and (hi is None or r['c'] < hi)
    if v['about']:
        ab = set(v['about'])
        t['about'] = lambda r: bool(_fv_about(r, email) & ab)
    if v['new']:
        t['new'] = lambda r: r['c'] > v['seen']
    if v['conv']:
        t['conv'] = lambda r: v['conv'] in _fv_conv(r)
    if v['in']:
        t['in'] = lambda r: bool(_fv_in(r, v['in'], ctx))
    cc = set(c for c in v['cur'] if c != 'queued' or editor)   # the newsletter queue is the editors' to see
    if cc:
        t['cur'] = lambda r: bool(_fv_cur(r, editor) & cc)
    return t


def _fv_about(r, email):
    out = set()
    if not email:
        return out
    if r['by'] == email:
        out.add('mine')
    if email in r['mentions']:
        out.add('mentions')
    if email in r['followers']:
        out.add('following')
    if email in r['rx_by']:
        out.add('reacted')
    if email in r['commenters']:
        out.add('commented')
    return out


def _fv_conv(r):
    if r['cc'] > 0:
        return {'comments'}
    return {'none', 'unanswered'} if r['kind'] == 'question' else {'none'}


def _fv_cur(r, editor):
    out = set()
    if r['stand']:
        out.add('stand')
    if r['qs'] in USED_STATUSES:
        out.add('news')
    elif editor and r['qs'] in ('new', 'deferred'):
        out.add('queued')
    return out


def _fv_in(r, wanted, ctx):
    out = set()
    for w in wanted:
        if w.startswith('g:') and w[2:] in r['groups']:
            out.add(w)
        elif w.startswith('e:') and _fv_corner(ctx, w[2:]) is not None and _in_corner(r['p'], w[2:], _fv_ctag(ctx, w[2:])):
            out.add(w)
    return out


def _fv_window(v, now):
    """The sort's own window: Top and Most discussed read their period; the
    rest read every post. Trending has no hard window: its score falls with
    age (hours + 2 to the power 1.5), so a quiet week still shows what was
    talked about last, never an empty page."""
    if v['sort'] in ('top', 'discussed') and FV_PERIODS.get(v['period']):
        return now - FV_PERIODS[v['period']] * 86400
    return None


def _fv_key(r, sort, anchor):
    """The sort key, highest first (Oldest first is read lowest first). Every
    key ends in the post's time and id, so a page boundary is never a tie."""
    if sort == 'activity':
        return (r['a'], r['c'], r['id'])
    if sort == 'top':
        return (float(r['rx']), r['c'], r['id'])
    if sort == 'discussed':
        return (float(r['cc']), r['c'], r['id'])
    if sort == 'trending':
        hours = max(0.0, (anchor - r['c']) / 3600.0)
        return (round((r['rx'] + 2 * r['cc']) / ((hours + 2) ** 1.5), 9), r['c'], r['id'])
    return (r['c'], r['id'])


def _fv_cursor_out(key, anchor):
    import base64
    import json as _json
    raw = _json.dumps({'k': list(key), 't': anchor}, separators=(',', ':')).encode()
    return 'v1.' + base64.urlsafe_b64encode(raw).decode().rstrip('=')


def _fv_cursor_in(token):
    """(key, anchor) from a cursor, None for none, or raise ValueError."""
    import base64
    import json as _json
    token = (token or '').strip()
    if not token:
        return None
    if not token.startswith('v1.'):
        raise ValueError('cursor')
    body = token[3:]
    raw = base64.urlsafe_b64decode(body + '=' * (-len(body) % 4))
    d = _json.loads(raw.decode())
    key = d.get('k')
    if not isinstance(key, list) or not key or not isinstance(key[-1], str):
        raise ValueError('cursor')
    return tuple(key), float(d.get('t') or 0)


def _fv_corner(ctx, cid):
    """A corner the read names, resolved once per read (ctx is the read's own memo): the corner, or
    None for one that does not resolve or that this viewer may not see (a members-only group's
    event), so neither its posts nor its name reach the answer through a crafted address."""
    if cid not in ctx:
        events_mod = _deps.get('events')
        c = None
        try:
            c = events_mod.resolve_corner(cid) if events_mod else None
            if c and hasattr(events_mod, '_visible_corner') and not events_mod._visible_corner(c):
                c = None
        except Exception:
            c = None
        ctx[cid] = c
    return ctx[cid]


def _fv_ctag(ctx, cid):
    return ((_fv_corner(ctx, cid) or {}).get('tag') or '').lstrip('#').lower()


def _fv_auto_period(rows, anchor):
    """D78-2643: Top or Most discussed with no period named reads the narrowest period that holds
    FV_AUTO_MIN posts of the view: this week on a busy feed, this month or this year on a quiet one, all
    time when even a year holds fewer. The order never opens on an empty page or a ranking of one post."""
    for p in ('week', 'month', 'year'):
        lo = anchor - FV_PERIODS[p] * 86400
        if sum(1 for r in rows if r['c'] >= lo) >= FV_AUTO_MIN:
            return p
    return 'all'


def _fv_select(rows, v, email, editor, now, anchor, ctx):
    """(the rows the view shows, in order; the predicates; the window floor). An automatic period is
    chosen here, over the posts every filter lets through."""
    tests = _fv_tests(v, email, editor, now, ctx)
    passing = [r for r in rows if all(f(r) for f in tests.values())]
    if v.get('period_auto'):
        v['period'] = _fv_auto_period(passing, anchor)
    floor = _fv_window(v, anchor)
    shown = [r for r in passing if floor is None or r['c'] >= floor]
    shown.sort(key=lambda r: _fv_key(r, v['sort'], anchor), reverse=(v['sort'] != 'old'))
    return shown, tests, floor


def _fv_facets(rows, v, email, editor, anchor, tests, floor, ctx, scope):
    """Counts beside every value, each facet counted with every OTHER facet
    applied (the faceted-search rule: a count says what choosing it would
    show). `scope` hides the facets the page itself fixes."""
    base = [r for r in rows if floor is None or r['c'] >= floor]

    def without(name):
        others = [f for k, f in tests.items() if k != name]
        return [r for r in base if all(f(r) for f in others)]

    out = {}
    pool = without('kind')
    kinds = {'all': len(pool)}
    for k in FV_KINDS:
        kinds[k] = 0
    for r in pool:
        if r['kind'] in kinds:
            kinds[r['kind']] += 1
    out['kind'] = kinds
    pool = without('has')
    out['has'] = {h: sum(1 for r in pool if h in r['has']) for h in FV_HAS}
    if scope != 'profile':
        pool = without('by')
        counts = {}
        for r in pool:
            counts[r['by']] = counts.get(r['by'], 0) + 1
        names = {}
        try:
            for e in _deps['list_employees']():
                em = (e.get('email') or '').strip().lower()
                if em:
                    names[em] = e.get('name') or em
        except Exception:
            pass
        chosen = set(email if b == 'me' else b for b in v['by'])
        ranked = sorted([em for em in counts if em and em != email], key=lambda em: (-counts[em], names.get(em, em).lower()))
        keep = ranked[:FV_PEOPLE_MAX] + [em for em in chosen if em and em != email and em not in ranked[:FV_PEOPLE_MAX]]
        people = [{'v': 'me', 'n': counts.get(email, 0), 'email': email}]
        for em in keep:
            people.append({'v': em, 'n': counts.get(em, 0), 'label': SYSTEM_AUTHOR_NAME if em == SYSTEM_AUTHOR_EMAIL else names.get(em, em)})
        out['by'] = people
        pool = without('dept')
        dc = {}
        for r in pool:
            if r['dept']:
                dc[r['dept']] = dc.get(r['dept'], 0) + 1
        all_depts = set(dc) | set(v['dept'])
        try:
            for e in _deps['list_employees']():
                if (e.get('department') or '').strip() and e.get('active') is not False:
                    all_depts.add(e['department'].strip())
        except Exception:
            pass
        out['dept'] = [{'v': d, 'n': dc.get(d, 0)} for d in sorted(all_depts, key=lambda d: (-dc.get(d, 0), d.lower()))]
    pool = without('date')
    dates = {}
    for key in FV_DATES:
        lo, hi = _fv_date_window(key, anchor)
        dates[key] = sum(1 for r in pool if r['c'] >= lo)
    out['date'] = dates
    pool = without('about')
    ab = {a: 0 for a in FV_ABOUT}
    for r in pool:
        for a in _fv_about(r, email):
            ab[a] += 1
    if scope == 'profile':
        ab.pop('mine', None)
    out['about'] = ab
    pool = without('new')
    out['new'] = sum(1 for r in pool if v['seen'] and r['c'] > v['seen'])
    pool = without('conv')
    cv = {c: 0 for c in FV_CONV}
    for r in pool:
        for c in _fv_conv(r):
            cv[c] += 1
    out['conv'] = cv
    if scope == 'feed':
        pool = without('in')
        groups_mod = _deps.get('groups')
        gcount, ccount = {}, {}
        # Every group and corner of a post this viewer may see is listed (only those: a name never reaches
        # the answer through a crafted address); the count follows the other filters.
        for r in base:
            for gid in r['groups']:
                gcount.setdefault(gid, 0)
        for r in pool:
            for gid in r['groups']:
                gcount[gid] = gcount.get(gid, 0) + 1
        corners = set()
        for r in base:
            corners.update(r['corners'])
        corners = set(cid for cid in corners if _fv_corner(ctx, cid) is not None)
        for cid in corners:
            ccount[cid] = sum(1 for r in pool if _in_corner(r['p'], cid, _fv_ctag(ctx, cid)))
        vals = []
        for gid in sorted(gcount):
            g = groups_mod._load_group(gid) if groups_mod else None
            if g:
                vals.append({'v': 'g:' + gid, 'n': gcount.get(gid, 0), 'label': g.get('name') or gid, 'type': 'group'})
        for cid in sorted(corners):
            c = _fv_corner(ctx, cid)
            if c:
                vals.append({'v': 'e:' + cid, 'n': ccount.get(cid, 0), 'label': c.get('name') or c.get('title') or cid,
                             'type': 'milestone' if c.get('milestone') else 'event'})
        vals.sort(key=lambda x: (-x['n'], x['label'].lower()))
        out['in'] = vals
    pool = without('cur')
    cu = {'stand': 0, 'news': 0}
    if editor:
        cu['queued'] = 0
    for r in pool:
        for c in _fv_cur(r, editor):
            if c in cu:
                cu[c] += 1
    out['cur'] = cu
    return out


def _fv_answer(rows, v, args, email, editor, limit, scope, admit):
    """The view's page, its cursor and its totals, from rows the walls
    already let through. The page is read fresh (get_all, at most PAGE_MAX
    documents a round) and `admit` takes each post: it passes the walls
    again and joins the caller's page (True) or is refused (False). A post
    that is gone or refused now leaves the count and the page refills from
    the rows after it. (answer, None), or (None, (error, status))."""
    stale = {'success': False, 'error': 'That page of the feed is out of date. Reload the feed to see it again.'}
    now = _time_mod.time()
    try:
        cur = _fv_cursor_in(args.get('before'))
    except (ValueError, TypeError, UnicodeDecodeError):
        return None, (stale, 400)
    anchor = cur[1] if cur and cur[1] else now
    ctx = {}   # the corners this read resolves, once each
    shown, tests, floor = _fv_select(rows, v, email, editor, now, anchor, ctx)
    out = {'total': len(shown), 'view': _fv_echo(v)}
    if (args.get('facets') or '') == '1':
        out['facets'] = _fv_facets(rows, v, email, editor, anchor, tests, floor, ctx, scope)
    if (args.get('count') or '') == '1':
        out['posts'] = []
        out['has_more'] = False
        out['next_before'] = None
        return out, None
    if cur:
        key = cur[0]
        want = 2 if v['sort'] in ('new', 'old') else 3
        if len(key) != want or not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in key[:-1]):
            return None, (stale, 400)
        key = tuple(float(x) for x in key[:-1]) + (key[-1],)
        desc = v['sort'] != 'old'
        shown = [r for r in shown if (_fv_key(r, v['sort'], anchor) < key) == desc and _fv_key(r, v['sort'], anchor) != key]
    used, taken, gone, refused, docs = 0, 0, [], 0, []
    while taken < limit and used < len(shown):
        chunk = shown[used:used + limit - taken]
        used += len(chunk)
        try:
            snaps = {}
            for snap in _db().get_all([_post_ref(r['id']) for r in chunk]):
                snaps[snap.id] = snap
        except Exception as e:
            _log(f'[FEED] view page read failed: {e}')
            return None, ({'success': False, 'error': 'The feed could not be read just now. Try again in a moment.'}, 503)
        for r in chunk:
            snap = snaps.get(r['id'])
            if snap is None or not snap.exists:
                gone.append(r['id'])   # deleted since the index was built: it leaves the index too
                continue
            d = snap.to_dict() or {}
            d['id'] = snap.id
            docs.append(dict(d))
            if admit(d):   # the caller's walls run again on the fresh post, then it joins the page
                taken += 1
            else:
                refused += 1
    out['total'] = max(0, out['total'] - len(gone) - refused)
    out['has_more'] = used < len(shown)
    last = shown[used - 1] if used else None
    out['next_before'] = _fv_cursor_out(_fv_key(last, v['sort'], anchor), anchor) if last else (args.get('before') or None)
    _fv_refresh(docs, gone)
    return out, None


def _fv_query(echo):
    """A view's address words ('sort=top&period=month&has=photo,poll'): the
    one form the address, a saved view and the API share."""
    from urllib.parse import quote
    parts = []
    for k in ('sort', 'period', 'kind', 'has', 'by', 'dept', 'date', 'about', 'new', 'conv', 'in', 'cur'):
        if k not in echo or (k == 'sort' and echo[k] == 'new'):
            continue
        val = echo[k]
        val = ','.join(quote(str(x), safe='@.') for x in val) if isinstance(val, list) else quote(str(val), safe='@.')
        parts.append(k + '=' + val)
    return '&'.join(parts)


def _fv_views_out(d):
    out = []
    for vw in (d.get('views') or []):
        if isinstance(vw, dict) and vw.get('id') and vw.get('name'):
            out.append({'id': vw['id'], 'name': vw['name'], 'q': vw.get('q') or ''})
    return out


@feed_bp.route('/api/feed/view-prefs', methods=['GET', 'POST'])
def feed_view_prefs():
    """D78-2648: the sort a person last chose, remembered on every feed and
    every device (a feed read with no sort named uses it), and their saved
    views. GET reads both; POST {sort, period} remembers a sort (a period
    left out, or '', is the automatic one, D78-2643)."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    if request.method == 'GET':
        d = _fv_prefs(email)
        return jsonify({'success': True,
                        'sort': d.get('sort') if d.get('sort') in FV_SORTS else 'new',
                        'period': d.get('period') if d.get('period') in FV_PERIODS else '',   # none: the automatic one
                        'views': _fv_views_out(d)})
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    sort = data.get('sort') if isinstance(data.get('sort'), str) else ''
    period = data.get('period') if isinstance(data.get('period'), str) else ''
    if sort not in FV_SORTS:
        return jsonify({'success': False, 'error': 'Pick one of the sorts BriteSide offers.'}), 400
    if period and period not in FV_PERIODS:
        return jsonify({'success': False, 'error': 'Pick one of the periods BriteSide offers.'}), 400
    if sort not in ('top', 'discussed'):
        period = ''   # only Top and Most discussed read a period; none named is the automatic one
    try:
        _fv_prefs_put(email, {'sort': sort, 'period': period})
    except Exception as e:
        _log(f'[FEED] view prefs write failed: {e}')
        return jsonify({'success': False, 'error': 'Your sort could not be saved. Try again.'}), 500
    return jsonify({'success': True, 'sort': sort, 'period': period})


@feed_bp.route('/api/feed/views', methods=['POST'])
def feed_view_save():
    """D78-2649: save the view on screen under a name ({name, q}, q in the
    address's words). At most FV_VIEWS_MAX per person; a name is used once."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    name = _one_line(data.get('name'), FV_VIEW_NAME_MAX)
    q = data.get('q') if isinstance(data.get('q'), str) else ''
    if not name:
        return jsonify({'success': False, 'error': 'Give the view a name first.'}), 400
    if len(q) > FV_QUERY_MAX:
        return jsonify({'success': False, 'error': 'That view holds more than a view can keep. Take a filter or two off and save it again.'}), 400
    from urllib.parse import parse_qs
    args = {k: v[0] for k, v in parse_qs(q, keep_blank_values=False).items() if v}
    if 'sort' not in args:
        args['sort'] = 'new'
    fv = _fv_parse(args, email, saved={})
    since_visit = (args.get('new') or '') in ('1', 'true')   # the device's own mark rides each read, never the saved view
    if not (_fv_custom(fv) or since_visit):
        return jsonify({'success': False, 'error': 'Choose a sort or a filter first, then save the view.'}), 400
    echo = _fv_echo(fv)
    if since_visit:
        echo['new'] = 1
    try:
        views = _fv_views_out(_fv_prefs(email, fresh=True))
        if any(vw['name'].casefold() == name.casefold() for vw in views):
            return jsonify({'success': False, 'error': f'You already have a view named {name}. Pick another name.'}), 409
        if len(views) >= FV_VIEWS_MAX:
            return jsonify({'success': False, 'error': f'You have {FV_VIEWS_MAX} saved views, the most there can be. Delete one to save this.'}), 409
        import secrets as _secrets
        vw = {'id': _secrets.token_hex(6), 'name': name, 'q': _fv_query(echo)}
        views.append(vw)
        _fv_prefs_put(email, {'views': views})
        return jsonify({'success': True, 'view': vw, 'views': views})
    except Exception as e:
        _log(f'[FEED] saved view write failed: {e}')
        return jsonify({'success': False, 'error': 'The view could not be saved. Try again.'}), 500


@feed_bp.route('/api/feed/views/<vid>', methods=['PATCH', 'DELETE'])
def feed_view_edit(vid):
    """D78-2649: rename (PATCH {name}) or delete one of your own saved views."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    try:
        views = _fv_views_out(_fv_prefs(email, fresh=True))
        hit = next((vw for vw in views if vw['id'] == vid), None)
        if not hit:
            return jsonify({'success': False, 'error': 'That saved view is no longer there.'}), 404
        if request.method == 'DELETE':
            views = [vw for vw in views if vw['id'] != vid]
        else:
            data = request.get_json(silent=True)
            data = data if isinstance(data, dict) else {}
            name = _one_line(data.get('name'), FV_VIEW_NAME_MAX)
            if not name:
                return jsonify({'success': False, 'error': 'Give the view a name first.'}), 400
            if any(vw['name'].casefold() == name.casefold() and vw['id'] != vid for vw in views):
                return jsonify({'success': False, 'error': f'You already have a view named {name}. Pick another name.'}), 409
            hit['name'] = name
        _fv_prefs_put(email, {'views': views})
        return jsonify({'success': True, 'views': views})
    except Exception as e:
        _log(f'[FEED] saved view edit failed: {e}')
        return jsonify({'success': False, 'error': 'The view could not be changed. Try again.'}), 500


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
            # D78-2118 / D78-2094: the same whole sentence the events routes answer (D78-1929).
            return jsonify({'success': False, 'error': 'That event was not found.'}), 404
        if not events_mod._visible_corner(_corner):
            return jsonify({'success': False, 'error': 'This event corner belongs to a group you are not in.'}), 403
        # D46-15 (Required: the hashtag door shows the corner's posts): posts
        # store event_tags as IDS, but a #tag entrance hands the TAG -
        # filter by the corner's canonical id so every door sees the
        # same posts.
        event = str(_corner.get('id') or event).lower()
    _ctag = _corner_tag(event) if event else ''
    my_groups = set(groups_mod.groups_for(_email())) if groups_mod else set()
    if group and groups_mod and not (group in my_groups or groups_mod.is_true_admin()):
        return jsonify({'success': False, 'error': 'You are not a member of that group.'}), 403
    # D78-2644 (CAT-2): the view this read names (sort, period, filters; with no
    # sort named, the person's remembered one). The plain view keeps the
    # windowed scan below; anything else is answered from the feed index.
    # A page fixes some facets itself: only the feed offers Groups and
    # corners, and a profile is one person (no Posted by, no Department).
    fv = _fv_parse(request.args, _email())
    fv_scope = 'profile' if author else ('place' if (group or event) else 'feed')
    if fv_scope != 'feed':
        fv['in'] = []
    if fv_scope == 'profile':
        fv['by'], fv['dept'] = [], []
    fv_on = _fv_custom(fv) or request.args.get('facets') == '1' or request.args.get('count') == '1'
    fv_out = None
    try:
        posts = []
        # Group scoping (D4-37, D4-41): a group feed = posts in that group plus
        # general posts tagged for it; the general feed = general posts plus
        # the viewer's own groups' posts (a per-person curation). Profiles
        # show only what the viewer may see.
        _publish_due_posts()
        _publish_due_welcomes()   # D78-2101

        def _walled_off(post):
            """Everything this viewer may not see on this page."""
            if post.get('face_wait') and (post.get('author_email') or '').lower() != _email():
                return True   # D84-B1-PRIVACY (R6): waits whole for a held photo, its author's alone
            if post.get('hidden') and post.get('author_email') != _email() and not _is_editor():
                return True
            if post.get('publish_at'):
                return True   # scheduled: invisible until its moment (D6-30)
            gid = post.get('group_id') or ''
            tags = post.get('tag_groups') or []
            if event and not _in_corner(post, event, _ctag):
                return True
            if group:
                if not (gid == group or group in tags):
                    return True
            elif gid and gid not in my_groups and not (groups_mod and groups_mod.is_true_admin() and author):
                return True
            return False

        def _admit(post):
            if post.get('category') in ('birthday', 'milestone') and post.get('id'):
                _heal_frozen_today(_post_ref(post['id']), post)   # D78-1446
            post = poll_view(post, _email())
            post['used_in_issue'] = False
            post['following'] = _email() in (post.get('followers') or [])
            posts.append(post)

        def _fv_admit(post):
            # D78-2644: a page from the index is read fresh and passes the walls again.
            if _walled_off(post):
                return False
            _admit(post)
            return True

        scanned = 0
        next_before = before
        collection_end = False
        author_counts = None
        if author:
            # Profile pages: filter by author WITHOUT order_by so live Firestore
            # needs no composite index; sorted in Python (small volumes).
            # D78-005: the whole author set is read, so an unordered window can
            # never truncate a profile arbitrarily, and `before` pages it.
            author_all = []
            # D78-1888: every post the author has published, before any wall.
            # The totals the ladders and badges climb on are the person's,
            # so they read the same from every seat; only the column (and
            # its `general` count) follows what this viewer may see.
            # D79-39 (feed-1-06): one truth per person. What counts is every
            # post that is live for its readers: never a scheduled one, never
            # one the house rules or an editor hid (the author and the
            # editors still see it dimmed in the column, but a moderated
            # post earns nothing and its tally is the same on every seat),
            # and always a group post, walled or not, because a count is a
            # number and never the content (D78-311).
            author_written = []
            mine = []
            for snap in _db().collection(POSTS_COLLECTION).where('author_email', '==', author).stream():
                post = snap.to_dict() or {}
                post['id'] = snap.id
                scanned += 1
                if not post.get('publish_at') and not post.get('hidden'):   # D79-39 (feed-1-06)
                    author_written.append(post)
                if _walled_off(post):
                    continue
                author_all.append(post)
                if before and not ((post.get('created_at') or '') < before):
                    continue
                mine.append(post)
            if fv_on:
                # D78-2644: a profile's column under a view: the author's posts
                # from the index (its activity facts and newsletter states
                # included), the column's own rule (col=general: no group posts,
                # D63-01) applied before the count, so the count is the column's.
                only_general = request.args.get('col') == 'general'
                fv_rows = [r for r in _fv_index() if r['by'] == author and not _walled_off(r['p'])
                           and not (only_general and r['p'].get('group_id'))]
                fv_out, fv_err = _fv_answer(fv_rows, fv, request.args, _email(), _is_editor(), limit, fv_scope, _fv_admit)
                if fv_err:
                    return jsonify(fv_err[0]), fv_err[1]
                collection_end = not fv_out['has_more']
                next_before = fv_out['next_before']
            else:
                # D78-156: the whole author set is gathered and ordered BEFORE the
                # page is cut, so a prolific author's newest posts are the ones a
                # profile shows.
                mine.sort(key=lambda x: x.get('created_at', ''), reverse=True)
                collection_end = len(mine) <= limit
                for post in mine[:limit]:
                    _admit(post)
                if posts:
                    next_before = posts[-1].get('created_at') or next_before
            # D78-307: a profile states the AUTHOR's totals, counted over
            # their whole set, never over the page that happens to be loaded.
            # (D78-2644: a later page of a view carries its cursor in `before`,
            # so the totals ride the first page alone, as before.)
            # Counting the loaded array made every busy profile claim exactly
            # 50 posts and put the 150- and 300-post badges out of reach.
            # D78-311: `general` is what the profile COLUMN shows (D63-01
            # keeps a group's conversation on the group's own page), so the
            # stat over the column and the column itself agree.
            if not before:
                try:
                    a_lookups = []
                    for a_post in author_written:   # D78-1888
                        a_qr = a_post.get('queue_ref') or {}
                        if a_qr.get('collection') and a_qr.get('id'):
                            a_lookups.append(_db().collection(a_qr['collection']).document(a_qr['id']))
                    used_n = 0
                    if a_lookups:
                        a_status = {}
                        for a_doc in _db().get_all(a_lookups):
                            if a_doc.exists:
                                a_status[a_doc.reference.path] = (a_doc.to_dict() or {}).get('status', '')
                        used_n = sum(1 for r in a_lookups if a_status.get(r.path, '') in USED_STATUSES)
                    author_counts = {
                        'posts': len(author_written),   # D78-1888: the same on every seat
                        'general': sum(1 for x in author_all if not x.get('group_id')),
                        'used_in_issue': used_n,
                        'stand_queued': sum(1 for x in author_written if (x.get('stand') or {}).get('queued')),
                        # D79-47: presenting takes a post out of the queue, so
                        # the Stand presenter ladder climbs on every post that
                        # is queued now or was ever presented.
                        'stand_total': sum(1 for x in author_written if (x.get('stand') or {}).get('queued')
                                           or (x.get('stand') or {}).get('presented_week')),
                        'shout_outs': sum(1 for x in author_written if x.get('category') == 'shout_out'),
                    }
                except Exception as e:   # the column is worth more than its tally
                    _log(f'[FEED] author totals read failed (non-fatal): {e}')
                    author_counts = None
        elif fv_on:
            # D78-2644: any view but the plain one reads the feed index (every
            # post, walls applied here), sorts and filters it whole and cuts
            # the page at the cursor; `scanned` is the collection's size, so the
            # empty state still tells a walled feed from a brand new one.
            fv_all = _fv_index()
            scanned = len(fv_all)
            fv_rows = [r for r in fv_all if not _walled_off(r['p'])]
            fv_out, fv_err = _fv_answer(fv_rows, fv, request.args, _email(), _is_editor(), limit, fv_scope, _fv_admit)
            if fv_err:
                return jsonify(fv_err[0]), fv_err[1]
            collection_end = not fv_out['has_more']
            next_before = fv_out['next_before']
        else:
            # D78-002/D78-005: a page starved by posts this viewer may not see
            # (a busy members-only group they are not in, a corner buried
            # under general traffic) must never read as the end of the feed.
            # The windowed scan REFILLS - each round resumes below the last
            # SCANNED document, not the last shown one - until the page is
            # full or the collection truly ends, and it is bounded so one
            # pathological feed cannot run away with the hottest route.
            batch = limit * (8 if event else 4)
            for _round in range(SCAN_ROUNDS_MAX):
                q = (_db().collection(POSTS_COLLECTION)
                     .order_by('created_at', direction=_fx.Query.DESCENDING))
                if next_before:
                    q = q.where('created_at', '<', next_before)
                docs = list(q.limit(batch).stream())
                page_full = False
                for snap in docs:
                    post = snap.to_dict() or {}
                    post['id'] = snap.id
                    scanned += 1
                    next_before = post.get('created_at') or next_before
                    if _walled_off(post):
                        continue
                    _admit(post)
                    if len(posts) >= limit:
                        page_full = True
                        break
                if page_full:
                    break
                if len(docs) < batch:
                    collection_end = True
                    break

        # One batched read resolves every twin's status, for the badge and
        # for the curation strip's own label (D78-110).
        _annotate_queue_status(posts)
        _viewer_post_flags(posts, _email())   # D78-1896 / D78-1907

        # D78-1009: no day total rides this answer any more. The brief chip
        # speaks only in NEW posts since D44-03, so the old today count was
        # a range scan with a visibility walk that nothing ever showed.
        # D78-2644: `view` is the view that was applied (sort and filters in
        # the address's own words) on every answer; `total` counts what the
        # view shows and `facets` (asked with facets=1) the counts beside each
        # choice, both only when a view other than the plain one was read.
        fv_extra = {'view': _fv_echo(fv)}
        if fv_out is not None:
            fv_extra['total'] = fv_out['total']
            if 'facets' in fv_out:
                fv_extra['facets'] = fv_out['facets']
        return jsonify(dict(fv_extra, **{
            'success': True,
            'posts': posts,
            # D78-002: has_more means the walk did not reach the end of the
            # collection. It is never a guess from how full the page looks.
            'has_more': not collection_end,
            # D78-005: the cursor for the next page resumes below the last
            # SCANNED document, so skipped posts cannot dead-end the paging.
            'next_before': next_before or None,
            # D78-005: true only when nothing at all sits in the collection,
            # so the empty state never calls a walled feed brand new.
            'empty': scanned == 0 and collection_end and not before,
            # D78-307/D78-311: the author's real totals, sent with the first
            # page of a profile (`posts`, `general`, `used_in_issue`,
            # `stand_queued`, `stand_total` (D79-47), `shout_outs`); null on
            # any other query.
            # D79-39 (feed-1-06): all but `general` count the author's live
            # posts (no scheduled, no hidden ones, groups included) and read
            # the same from every seat; `general` is this viewer's column.
            'author_counts': author_counts,
            'viewer': {'email': _email(), 'is_editor': _is_editor()},
        }))
    except Exception as e:
        _log(f'[FEED] list_posts error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts', methods=['POST'])
def create_post():
    """Create a post; a newsletter opt-in dual-writes a queue twin (D78-1889)."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401

    data = request.json or {}
    category = data.get('category') if isinstance(data.get('category'), str) else ''
    category = category.strip()
    if category == 'shout_out':
        return jsonify({'success': False, 'error': f'Shout-outs are given on {REWARDS_PLATFORM_NAME}. Give the recognition there and it appears on this feed on its own.'}), 400
    if category not in POSTABLE_CATEGORIES:
        return jsonify({'success': False, 'error': 'Pick a category for the post.'}), 400

    # D78-348 / D78-346: what does not fit is refused, never quietly trimmed.
    if _body_too_long(data):
        return jsonify({'success': False, 'error': BODY_TOO_LONG_MSG}), 400
    if _captions_too_long(data):   # D84 FD-2 (COMPOSER-CAP)
        return jsonify({'success': False, 'error': _captions_too_long(data), 'field': 'media_captions'}), 400
    if _too_much_media(data):
        return jsonify({'success': False, 'error': MEDIA_TOO_MANY_MSG}), 400

    title = _clean_str(data.get('title') or '', TITLE_MAX)
    body = _clean_str(data.get('body') or '', BODY_MAX)
    _m_in, _c_in = _post_media_in(data)   # ART-HD2 (D78-2811): a post takes no sticker
    media = _clean_media(_m_in, stickers=False)
    media, _caps0 = _dedupe_media(media, _clean_captions(_c_in, len(media)))
    link_card = _clean_link_card(data.get('link_card'))
    if not body and not media and not link_card:
        return jsonify({'success': False, 'error': 'Write something (or add a photo/link) first.'}), 400
    # D84 FC-1 (security C1): a post that carries a photo or a video waits
    # for its author's answer to Photos of you, a crafted call included.
    _fw = _face_wall(email, media + _sent_media(data))
    if _fw:
        return _fw
    # D81-01 (spec 1.9.1, 1.9.4): the sizes are the server's own; the client's
    # are a hint, and a hint or a focus point that is not the stated shape is
    # refused, never stored half read.
    try:
        _dims_hint = _dims_hint_in(data.get('media_dims'))
        _focus0 = _focus_in(data.get('media_focus'), media)
    except ValueError as _shape_err:
        return jsonify({'success': False, 'error': str(_shape_err)}), 400

    post = {
        'author_email': email,
        'author_name': _user().get('name') or email.split('@')[0],
        'kind': 'rich' if (title or media or link_card) else 'quick',
        'title': title,
        'body': body,
        'media': media,
        'media_captions': _caps0,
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
    if media:
        # D81-01 (spec 1.9.1): each photo's size and ground, from the upload's
        # own record, so the collage is chosen and its boxes reserved before
        # the first byte of a picture arrives. A map with nothing in it is
        # not written (a post nothing could measure carries no empty maps).
        _dims0, _dom0 = _media_dims_for(media, hint=_dims_hint)
        if _dims0:
            post['media_dims'] = _dims0
        if _dom0:
            post['media_dom'] = _dom0
        if _focus0:
            post['media_focus'] = _focus0
    # Groups (D4-37/41): a post may live in one group the author belongs to,
    # and a general post may be tagged for departments so it also shows in
    # their group feeds.
    groups_mod = _deps.get('groups')
    gid = (data.get('group_id') or '').strip().lower() if isinstance(data.get('group_id'), str) else ''
    if gid:
        if not groups_mod or not groups_mod.can_post_in(email, gid):
            return jsonify({'success': False, 'error': 'You are not a member of that group.'}), 403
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
        # D42-38 (required): tagging INTO a group is speaking in it - members
        # only, no leader/admin bypass.
        tag_ids = [t for t in tag_ids if t in allowed]
    post['tag_groups'] = sorted(set(tag_ids))[:6] if not gid else []
    # Tagged people (no need to name them in the text): chosen from the
    # roster; each is notified. In a members-only group post, tagging someone
    # outside the group is refused - the frontend then offers the
    # post-to-everyone-and-show-in-the-group route instead.
    # D78-963: `tagged_people` that is not a list reads as nobody tagged,
    # the same guard `tag_groups` wears above, never a 500.
    _tagged_in = data.get('tagged_people') if isinstance(data.get('tagged_people'), list) else []
    tagged = [t.strip().lower() for t in _tagged_in if isinstance(t, str) and t.strip()][:10]
    roster_emails = set((e.get('email') or '').lower() for e in _deps['list_employees']())
    tagged = [t for t in tagged if t in roster_emails and t != email]
    # D78-001: the refusal matches exactly what the notifier matches - a full
    # name OR a unique bare first name - so '@cameron' can never slip past a
    # guard that only ever knew '@Cameron Chapman'.
    mentioned_in_text = [m for m in _mentioned_emails(title + ' ' + body) if m != email]
    if gid and groups_mod:
        g_doc = groups_mod._load_group(gid)
        if g_doc:
            # D78-1905: an outsider is somebody who could not open this post
            # (_post_visible_to, the notifiers' own test): an editor outside
            # the group reads it, so naming or tagging them is not refused.
            outsiders = [t for t in set(tagged + mentioned_in_text) if not _post_visible_to({'group_id': gid}, t)]
            if outsiders:
                # D78-1003: "A", "A and B", "A, B and C", and the verb agrees.
                names = _names_list(sorted(outsiders, key=lambda o: _person_name(o).lower()))
                return jsonify({'success': False, 'code': 'nonmember_tag',
                                'error': f'{names} {"is" if len(outsiders) == 1 else "are"} not in this group, so a members-only post would be invisible to them.'}), 400
    post['tagged_people'] = tagged
    # Scheduled posts (D6-30): publish_at at least 15 minutes out; the post
    # stays invisible (author-only) until the moment arrives.
    pub = (data.get('publish_at') or '').strip() if isinstance(data.get('publish_at'), str) else ''
    if pub:
        if not _re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?', pub):
            return jsonify({'success': False, 'error': 'Pick a date and a time for this post.'}), 400
        if chicago_gap_error(pub):
            return jsonify({'success': False, 'error': chicago_gap_error(pub)}), 400   # D78-886
        from datetime import datetime as _dt, timedelta as _td
        try:
            when = _dt.fromisoformat(pub)
            now_local = _dt.fromisoformat(_now_iso()[:16])
            if when < now_local + _td(minutes=15):
                return jsonify({'success': False, 'error': 'Pick a time at least 15 minutes from now. Anything closer, just post it.'}), 400
        except ValueError:
            return jsonify({'success': False, 'error': 'That date and time did not read. Pick them again.'}), 400
        post['publish_at'] = pub
        # D78-007: the mention and tag notifications wait for the moment the
        # post exists for everybody else; _notify_on_publish sends them once.
        post['notify_on_publish'] = True
    # Event corners (D4-09): an explicit event_id, or #tags in the text.
    events_mod = _deps.get('events')
    ev_ids = []
    if isinstance(data.get('event_id'), str) and data.get('event_id').strip():
        _corner_ev = None
        if events_mod:
            try:
                _corner_ev = events_mod.resolve_corner(data['event_id'].strip())
            except Exception:
                _corner_ev = None
        # D46-15: store the corner's CANONICAL id - a composer inside a
        # tag-entered corner used to write the raw tag into event_tags,
        # a post only the tag door could find.
        ev_ids.append(str((_corner_ev or {}).get('id') or data['event_id'].strip()).lower())
        # D44-26 (required): the SERVER
        # appends the corner's visible #tag when the poster did not type it
        # - the client used to do this from a global that could still be
        # empty (a race on a fresh corner), so the law lives here now.
        # Never touches a tag the poster wrote (D10-14).
        if events_mod:
            _evtag = ((_corner_ev or {}).get('tag') or '')
            if _evtag and _evtag.lower() not in body.lower():
                body = (body + '\n\n' + _evtag) if body else _evtag
                post['body'] = body
    if events_mod:
        ev_ids += events_mod.event_tags_in((title + ' ' + body))
    post['event_tags'] = sorted(set(ev_ids))[:4]
    # (tagged_people notifications go out after the write, below)
    # Polls (D4-29): question + 2..8 options ride the post; votes
    # live in poll.votes {option_index: [emails]}; anonymous polls never
    # return the emails, only counts.
    poll_in = data.get('poll') if isinstance(data.get('poll'), dict) else None
    if poll_in:
        # D78-1883: the options are a list or nothing. A number used to crash
        # the request, and a string was split into one-letter options.
        _opts_in = poll_in.get('options') if isinstance(poll_in.get('options'), list) else []
        opts = [_clean_str(o, 80) for o in _opts_in if isinstance(o, str) and _clean_str(o, 80)]
        q = _clean_str(poll_in.get('question'), 200)
        if len(opts) < 2 or len(opts) > 20:
            return jsonify({'success': False, 'error': 'A poll needs 2 to 20 options.'}), 400   # D44-28 (Required: more than 8 are allowed)
        post['poll'] = {'question': q, 'options': opts, 'anonymous': _truthy(poll_in.get('anonymous')),
                        'votes': {str(i): [] for i in range(len(opts))}, 'closed': False}
    # D84-B1-PRIVACY (the board's R1 to R3 of d84b1f6; Required 2026-10-21): a photo or a video held for
    # someone tagged in it (faces.hold_plan) never reaches the post. Its hold record is written first (in the try
    # below), then the post without the file, its caption, its maps and the person's tag; a post left with nothing to
    # show waits whole (face_wait), its author's alone, its choices and notices kept on it as a scheduled post keeps
    # them. A scheduled post asks now and strips at its moment (_hold_at_publish). A store that cannot say answers 503
    # and writes nothing.
    from backend import faces as _faces_mod
    try:
        _hplan = _faces_mod.hold_plan(media, post['tagged_people'], email)
    except _faces_mod.ChoiceUnavailable:
        return _faces_mod.unavailable_answer()
    _post_whole = dict(post)
    if _hplan and not post.get('publish_at'):
        _hp = _hold_strip(post, [(None, {'url': it['url'], 'person': it['person'],
                                         'state': 'held' if it['choice'] == 'no' else 'asked'}) for it in _hplan])
        for _k, _v in _hp.items():
            if _k in MEDIA_URL_MAPS and not _v:
                post.pop(_k, None)
            else:
                post[_k] = _v
        post['kind'] = 'rich' if (title or post.get('media') or link_card) else 'quick'
        if post.get('face_wait'):
            post['notify_on_publish'] = True   # R4: its mentions and tags are told when it goes live
    # D78-1883: the poll's question as it was cleaned above (text), never the
    # raw field, which could be a number.
    # D78-1911: the house rules read every word the post shows, its poll's
    # options included, not only the title, the body and the question.
    _poll_words = ' '.join([(post.get('poll') or {}).get('question') or ''] + list((post.get('poll') or {}).get('options') or []))
    bad = _mod.check_text(title + ' ' + body + ' ' + _poll_words)
    if bad:
        post['hidden'] = True
        post['hidden_reason'] = _mod.reason_for(bad)
        if post.get('publish_at') or post.get('face_wait'):
            # D78-1884: a scheduled post exists for nobody yet, so its catch
            # is filed when it publishes (_publish_side_effects), the moment
            # the report's Open post door has a post to open.
            post['report_on_publish'] = f'Caught the word "{bad}"'
    # D78-1887: a scheduled post that opted into the newsletter keeps the
    # choice on itself; its queue twin is written when it publishes.
    # D78-2102: so does a post the house rules just hid. Its twin used to be
    # written at once, and an editor could pull a hidden post into an issue
    # from the builder, which does not show it is hidden. The twin is
    # written when an editor restores the post, or when an edit clears the
    # offence (_release_held_newsletter).
    # D84-B1-PRIVACY: so does a post that waits whole for a held photo (face_wait); _hold_release writes it then.
    if (post.get('publish_at') or post.get('hidden') or post.get('face_wait')) and _truthy(data.get('newsletter_opt_in')):
        post['newsletter_opt_in'] = True
    # D78-2645: a post written now keeps its activity facts from its first comment on, so the feed
    # view never reads its comments to learn them (_fv_heal_activity is for posts from before).
    post['activity_v'] = 1
    _hrows = []
    try:
        if _hplan:
            # D84-B1-PRIVACY (R1): the id first, the hold records next, the post last; a failure between them leaves
            # its holds closed, never a held file on a post
            ref = _db().collection(POSTS_COLLECTION).document()
            try:
                _hrows = _hold_write(ref.id, _post_whole, _hplan, False, email)
                ref.set(post)
            except Exception:
                try:
                    _hold_close(_hold_rows(ref.id), 'failed')   # every record written for this id, a part-written plan's included
                except Exception as _hce:
                    _log(f'[FEED] holds of a post that was not written stay open (non-fatal): {_hce}')
                raise
        else:
            _, ref = _db().collection(POSTS_COLLECTION).add(post)
        _fv_touch(ref.id)   # D78-2644: the feed view's index takes the new post at once
        if bad and not post.get('publish_at') and not post.get('face_wait'):
            # System catch (D4-21): hidden from everyone but the author, on
            # record forever, every editor told. An editor dismissing the
            # report restores the post.
            _file_system_catch(ref.id, post, f'Caught the word "{bad}"',
                               f'BriteSide hid a post by {post["author_name"]}: {close_sentence(post["hidden_reason"])}')
        # Queues are explicit opt-ins (required, D3): posting NEVER auto-enters a
        # queue. The composer's two checkboxes are the only way in at post time
        # (editors can still curate any post from the feed afterward).
        # D78-1887: nothing about a scheduled post reaches the editors' queue
        # before the post exists for everybody (the D78-007 rule its mentions
        # already follow); _publish_side_effects writes the twin then.
        queue_ref = _dual_write(ref.id, post) if (_truthy(data.get('newsletter_opt_in'))
                                                  and not post.get('publish_at')
                                                  and not post.get('hidden')
                                                  and not post.get('face_wait')) else None   # D78-2102, D84-B1-PRIVACY
        if queue_ref:
            ref.set({'queue_ref': queue_ref}, merge=True)
            post['queue_ref'] = queue_ref
        if _truthy(data.get('stand_opt_in')):
            stand = {'queued': True, 'by': email, 'at': _now_iso()}
            ref.set({'stand': stand}, merge=True)
            post['stand'] = stand
        post['id'] = ref.id
        post['used_in_issue'] = False
        post = _queue_annotate(poll_view(post, email))
        # D78-006/D78-007: nothing speaks while the post is invisible. A
        # scheduled post announces itself when it publishes
        # (_notify_on_publish); a post the house rules just hid announces
        # nothing at all. Inside _notify_mentions the visibility gate walls
        # a members-only post per recipient.
        if not post.get('publish_at') and not post.get('hidden') and not post.get('face_wait'):
            _notify_mentions((title + ' ' + body).strip(), ref.id, 'post', post=post)
            # D78-1885: one notification per person per post. Somebody both
            # @mentioned and tagged was just told by the mention, which
            # carries the words, so the tag line is not sent on top of it.
            # D84-B1-PRIVACY: a person a photo is held for is off the tags
            # while it is held, and is asked instead (face_ask, below).
            for t in post.get('tagged_people') or []:
                if t not in mentioned_in_text and _post_visible_to(post, t):
                    notify(t, 'mention', f'{post["author_name"]} tagged you in a post.', ref.id)
        _held, _waits = [], []
        if _hrows:
            # R3: the asks go out now, a scheduled post's included (the ask shows the photo, never the post)
            _hold_tell(ref.id, post)
            _held, _waits = _hold_report(_hrows)
            _face_held_attach([post], email)
        _log(f'[FEED] Post created by {email} ({category})')
        return jsonify({'success': True, 'post': post, 'held': _held, 'waits': _waits})
    except Exception as e:
        _log(f'[FEED] create_post error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


def _notify_on_publish(ref, post_id, d):
    """D78-007: a scheduled post holds its mention and tag notifications
    until it publishes. They go out here, exactly once (the flag is cleared
    before anything is sent, so two overlapping feed reads cannot double
    up), and in the AUTHOR'S name, never in the name of whoever's feed read
    happened to trip the lazy publisher."""
    try:
        if not d.get('notify_on_publish'):
            return
        ref.update({'notify_on_publish': False})
        if d.get('hidden'):
            return   # a post the house rules hid publishes silently (D78-006)
        live = dict(d)
        live['publish_at'] = None
        author = (d.get('author_email') or '').lower()
        author_name = d.get('author_name') or author
        _notify_mentions(((d.get('title') or '') + ' ' + (d.get('body') or '')).strip(),
                         post_id, 'post', post=live, actor_name=author_name, actor_email=author)
        # D78-1885: the create path's rule, one notification per person per
        # post; the mention above already told anybody who is also tagged.
        _mentioned = _mentioned_emails((d.get('title') or '') + ' ' + (d.get('body') or ''))
        for t in d.get('tagged_people') or []:
            if t not in _mentioned and _post_visible_to(live, t):
                notify(t, 'mention', f'{author_name} tagged you in a post.', post_id,
                       actor_name=author_name, actor_email=author)
    except Exception as e:
        _log(f'[FEED] publish-time notifications failed (non-fatal): {e}')


def _file_system_catch(post_id, post, detail, notice, actor_name=None, actor_email=None):
    """The house rules' own report on a post they hid (D4-21): on record
    forever, every editor told. An editor dismissing the report restores the
    post. actor_name/actor_email name the author on a deferred filing (a
    scheduled post publishing during somebody else's feed read, D78-1884),
    so the editor reading the feed at that moment is told too."""
    _db().collection(REPORTS_COLLECTION).add({
        'post_id': post_id, 'post_author': (post.get('author_email') or '').lower(), 'reporter': 'system',
        'reporter_name': 'BriteSide', 'reason': post.get('hidden_reason') or '', 'detail': detail, 'source': 'system',
        'status': 'open', 'created_at': _now_iso(), 'excerpt': quote_snip(post.get('body'), 140),   # D78-965, D78-2093: whole words
    })
    for ed in _deps.get('editor_emails', lambda: [])():
        notify(ed, 'report', notice, post_id, actor_name=actor_name, actor_email=actor_email)   # D78-945


def _release_held_newsletter(ref, post_id, post):
    """D78-2102: a post that opted into the newsletter while the house rules
    held it hidden gets its queue twin the moment it is visible again (an
    editor dismissing the report, or the author's edit clearing the word),
    exactly once, because the held flag is cleared first. A post still
    waiting for its moment keeps holding: its publish writes the twin.
    Returns the new queue_ref, or None."""
    try:
        if post.get('newsletter_opt_in') and not post.get('queue_ref') and not post.get('publish_at'):
            ref.update({'newsletter_opt_in': False})
            post['newsletter_opt_in'] = False
            queue_ref = _dual_write(post_id, dict(post, hidden=False))
            if queue_ref:
                ref.set({'queue_ref': queue_ref}, merge=True)
                post['queue_ref'] = queue_ref
            return queue_ref
    except Exception as e:
        _log(f'[FEED] held newsletter entry failed (non-fatal): {e}')
    return None


def _publish_side_effects(ref, post_id, d, stamp):
    """Everything a scheduled post held back happens the moment it publishes,
    on both roads there (the moment arriving, _publish_due_posts, and the
    author's Post now), each exactly once because its flag is cleared first:
    - D78-1884: the house rules' report on a post they hid is filed now, so
      its Open post door lands on a post that exists;
    - D78-1887: a newsletter opt-in writes the queue twin now, stamped with
      the publish moment, and a Stand opt-in is restamped to that moment so
      the post joins the Stand of the week it went live in;
    - D78-007: the held mentions and tags go out (_notify_on_publish);
    - ART-HD2 (D78-2811): a post takes no sticker, so one a post scheduled
      before then still holds stays behind, its captions kept in step."""
    author = (d.get('author_email') or '').lower()
    author_name = d.get('author_name') or author
    try:
        _m_pub, _c_pub = _post_media_in({'media': d.get('media') or [], 'media_captions': d.get('media_captions') or []})
        if len(_m_pub) != len(d.get('media') or []):
            ref.update({'media': _m_pub, 'media_captions': _c_pub})
            d = dict(d, media=_m_pub, media_captions=_c_pub)
    except Exception as e:
        _log(f'[FEED] publish-time sticker drop failed (non-fatal): {e}')
    try:
        if d.get('report_on_publish'):
            ref.update({'report_on_publish': ''})
            if d.get('hidden') and not d.get('hidden_by'):
                _file_system_catch(post_id, d, d['report_on_publish'],
                                   f'BriteSide hid a post by {author_name}: {close_sentence(d.get("hidden_reason") or "")}',
                                   actor_name=author_name, actor_email=author)
    except Exception as e:
        _log(f'[FEED] publish-time report failed (non-fatal): {e}')
    try:
        # D78-2102: a post the house rules hid keeps holding its choice when
        # it publishes; the restore writes the twin (_release_held_newsletter).
        if d.get('newsletter_opt_in') and not d.get('queue_ref') and not d.get('hidden'):
            ref.update({'newsletter_opt_in': False})
            live = dict(d)
            live.update({'publish_at': None, 'created_at': stamp, 'updated_at': stamp})
            queue_ref = _dual_write(post_id, live)
            if queue_ref:
                ref.set({'queue_ref': queue_ref}, merge=True)
        if isinstance(d.get('stand'), dict) and d['stand'].get('queued'):
            ref.set({'stand': dict(d['stand'], at=stamp)}, merge=True)
    except Exception as e:
        _log(f'[FEED] publish-time queue entry failed (non-fatal): {e}')
    _notify_on_publish(ref, post_id, d)


def _purge_post_notifications(post_id):
    """D78-007: every bell row pointing at a post leaves with the post, so
    nothing in anybody's notifications can open a 404."""
    try:
        for n in _db().collection(NOTIFICATIONS_COLLECTION).where('post_id', '==', post_id).stream():
            n.reference.delete()
            _live_note_gone(n)   # D79-04
    except Exception as e:
        _log(f'[FEED] notification purge failed (non-fatal): {e}')


REPORT_POST_DELETED = 'post_deleted'


def _close_reports_for_deleted_post(post_id):
    """D78-964: a deleted post takes its pending decisions with it. Every
    report on it is marked `post_gone` (so the desk never offers a door
    into a hole), and the ones still open close as `post_deleted`, stamped
    with who deleted the post and when. The records themselves STAY, for
    the audit trail (D33-07)."""
    try:
        who = _user().get('name') or _email() or 'someone'
        for rsnap in _db().collection(REPORTS_COLLECTION).where('post_id', '==', post_id).stream():
            rd = rsnap.to_dict() or {}
            patch = {'post_gone': True}
            if (rd.get('status') or 'open') == 'open':
                patch.update({'status': REPORT_POST_DELETED, 'resolved_by': _email(), 'resolved_at': _now_iso(),
                              'note': f'Closed when {who} deleted the post.'})
            _db().collection(REPORTS_COLLECTION).document(rsnap.id).update(patch)
    except Exception as e:
        _log(f'[FEED] report close on delete failed (non-fatal): {e}')


REPORT_COMMENT_DELETED = 'comment_deleted'


def _close_reports_for_deleted_comments(post_id, comment_ids):
    """CM-1 (D78-2743): D78-964's rule for a deleted comment. Every report on
    a comment that left (with the replies that went with it) is marked
    `comment_gone`, so the desk never offers a door into a hole, and the
    ones still open close as `comment_deleted`, stamped with who deleted it
    and when. The records themselves stay, for the audit trail."""
    gone = set(comment_ids or [])
    if not gone:
        return
    try:
        who = _user().get('name') or _email() or 'someone'
        for rsnap in _db().collection(REPORTS_COLLECTION).where('post_id', '==', post_id).stream():
            rd = rsnap.to_dict() or {}
            if rd.get('comment_id') not in gone:
                continue
            patch = {'comment_gone': True}
            if (rd.get('status') or 'open') == 'open':
                patch.update({'status': REPORT_COMMENT_DELETED, 'resolved_by': _email(), 'resolved_at': _now_iso(),
                              'closed_at': _now_iso(), 'note': f'Closed when {who} deleted the comment.'})
            _db().collection(REPORTS_COLLECTION).document(rsnap.id).update(patch)
            _live_mark('reports', 'desk')
    except Exception as e:
        _log(f'[FEED] report close on comment delete failed (non-fatal): {e}')


# D78-2101: a welcome with a posting time ("Posts at 2:00 PM") goes out at
# that time on its first day. publish_due used to run only from the daily
# seeder, which runs on the day's FIRST feed read, so a welcome timed later
# in the day waited until the next morning. The feed read now asks for due
# welcomes too, at most once per WELCOME_CHECK_EVERY_S per process (the query
# reads only the approved welcomes, a handful), beside the scheduled posts.
WELCOME_CHECK_EVERY_S = 60
_WELCOME_CHECKED_AT = [0.0]


def _publish_due_welcomes():
    onboarding_mod = _deps.get('onboarding')
    if not onboarding_mod:
        return
    now_s = _time_mod.time()
    if now_s - _WELCOME_CHECKED_AT[0] < WELCOME_CHECK_EVERY_S:
        return
    _WELCOME_CHECKED_AT[0] = now_s
    try:
        if onboarding_mod.publish_due():
            _live_mark('posts', 'directory')   # D79-04: a welcome post went live
    except Exception as e:
        _log(f'[FEED] welcome publish failed (non-fatal, retried on a later read): {e}')


def _publish_due_posts():
    """Lazy publisher: any scheduled post whose moment has come goes live on
    the next feed read, stamped with its scheduled time."""
    try:
        now = _now_iso()
        # Only pending docs carry a non-empty publish_at (it becomes None on
        # publish), so this range filter reads just the scheduled handful -
        # never the whole collection on the hottest route (D30-R2; same law
        # as chats' sched_pending). Works identically on MemDB and live
        # Firestore (string-typed range filters skip missing/null fields).
        for snap in _db().collection(POSTS_COLLECTION).where('publish_at', '>', '').stream():
            d = snap.to_dict() or {}
            pub = d.get('publish_at')
            if pub and pub <= now[:len(pub)]:
                # D84-B1-PRIVACY (R3): the hold rule read as every answer stands now, in the update that publishes; a
                # store that cannot say leaves the post scheduled for a later read (fail closed)
                try:
                    _hpatch, _hnew = _hold_at_publish(snap.id, d)
                except Exception as _he:
                    _log(f'[FEED] a scheduled post waits for the hold rule (non-fatal, retried): {_he}')
                    continue
                _upd = {'publish_at': None, 'created_at': pub, 'updated_at': pub}
                _upd.update(_hold_store(_hpatch))
                snap.reference.update(_upd)
                d = dict(d, **_hpatch)
                d.update({'publish_at': None, 'created_at': pub, 'updated_at': pub})
                if _hnew:
                    _hold_tell(snap.id, d, _hnew)
                if not d.get('face_wait'):   # R4: a post that waits whole goes live at the Allow that brings a photo back
                    _publish_side_effects(snap.reference, snap.id, d, pub)   # D78-1884/D78-1887
                _live_mark('posts', 'queue', 'stand')   # D79-04: a scheduled post went live
                _fv_patch([snap.id])   # D78-2644: a view read that follows shows it at once
    except Exception as e:
        _log(f'[FEED] scheduled publish failed (non-fatal): {e}')


@feed_bp.route('/api/feed/posts/scheduled', methods=['GET'])
def my_scheduled_posts():
    """The caller's own scheduled posts, soonest first."""
    if not _db():
        return _no_db()
    email = _email()
    out = []
    # Same pending-only range filter as _publish_due_posts (D30-R3): only
    # scheduled docs carry a non-empty publish_at.
    for snap in _db().collection(POSTS_COLLECTION).where('publish_at', '>', '').stream():
        d = snap.to_dict() or {}
        if d.get('publish_at') and (d.get('author_email') or '').lower() == email:
            d['id'] = snap.id
            out.append(d)
    out.sort(key=lambda x: x['publish_at'])
    _face_held_attach(out, email)   # D84-B1-PRIVACY: the row's chip ("1 photo held", "1 photo waiting")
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
        return jsonify({'success': False, 'error': 'That scheduled post no longer exists.'}), 404
    if (post.get('author_email') or '').lower() != email:
        return jsonify({'success': False, 'error': 'Only the author can move this scheduled post.'}), 403
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        data = {}
    # D78-1892: the two flags read through as_bool like every other flag in
    # this file, so {"now": "no"} or {"cancel": "false"} is not a yes. A
    # value that is not a yes falls through to the time, and without a time
    # the request is refused.
    if _truthy(data.get('now')):
        stamp = _now_iso()[:16]
        # D84-B1-PRIVACY (R3): the hold rule in the very update that publishes, as at the moment arriving
        from backend import faces as _faces_mod
        try:
            _hpatch, _hnew = _hold_at_publish(post_id, post)
        except _faces_mod.ChoiceUnavailable:
            return _faces_mod.unavailable_answer()
        _upd = {'publish_at': None, 'created_at': stamp, 'updated_at': stamp}
        _upd.update(_hold_store(_hpatch))
        ref.update(_upd)
        post = dict(post, **_hpatch)
        post.update({'publish_at': None, 'created_at': stamp, 'updated_at': stamp})
        if _hnew:
            _hold_tell(post_id, post, _hnew)
        # D78-007: Post now behaves exactly like the moment arriving, so the
        # mentions and tags it was holding go out here, with the report and
        # the queue entry it was holding (D78-1884/D78-1887).
        if not post.get('face_wait'):
            _publish_side_effects(ref, post_id, post, stamp)
        _held_n = len(set(h.get('url') for h in (_face_held_view(_hold_rows(post_id)) or [])))
        return jsonify({'success': True, 'posted': not post.get('face_wait'), 'face_wait': bool(post.get('face_wait')),
                        'held_n': _held_n})
    if _truthy(data.get('cancel')):
        # D38 (required): a cancelled scheduled post becomes a SAVED DRAFT at the
        # top of the list - it is the most recent entry the moment it is
        # cancelled, however long ago it was scheduled. The post itself (and
        # its queue twin) leaves; nothing publishes.
        # ART-HD2 (D78-2811): a post takes no sticker, so one a post scheduled before then still holds stays behind.
        _m_cx, _c_cx = _post_media_in({'media': post.get('media') or [], 'media_captions': post.get('media_captions') or []})
        # D84-B1-PRIVACY (R3): the open asks close as 'cancelled', and the draft keeps every photo they held, with its
        # caption at its place; one a person said no to, or the poster left out, stays out
        _m_cx, _c_cx = _hold_unschedule(post_id, dict(post, media=_m_cx, media_captions=_c_cx))
        draft = {
            'author_email': email,
            'title': post.get('title') or '',
            'body': post.get('body') or '',
            'media': _m_cx,
            'media_captions': _c_cx,
            'category': post.get('category') or 'general',
            # D78-008 (the D44-14 rule): the draft keeps the place it was
            # written for, its group or its event corner, along with the link
            # card and the tags the author attached. Cancelling can never
            # strand a members-only post in the general composer.
            # D78-153: a cancelled schedule gives the draft back the place it
            # was written for, so the group or corner is not lost with the time.
            'group': post.get('group_id') or '',
            'event': (post.get('event_tags') or [''])[0] or '',
            'link_card': post.get('link_card') or None,
            'tag_groups': post.get('tag_groups') or [],
            'tagged_people': post.get('tagged_people') or [],
            # D78-782: the poll and the queue choices come back with it. The
            # time does not: cancelling is the author taking that time away,
            # so the draft waits for a new one (or for Post).
            'poll': _draft_poll(post.get('poll')),
            'publish_at': '',
            # D78-1887: a scheduled post keeps its newsletter choice on itself.
            'newsletter_opt_in': bool(post.get('queue_ref') or post.get('newsletter_opt_in')),
            'stand_opt_in': bool((post.get('stand') or {}).get('queued')),
            'from_scheduled': True,
            'saved_at': _now_iso(),
        }
        _, dref = _db().collection(DRAFTS_COLLECTION).add(draft)
        _live_people([draft.get('author_email') or ''], 'drafts')   # D79-04
        _drop_queue_doc(post)
        # D78-007: the post leaves, so every notification pointing at it
        # leaves too - the same purge delete_post runs.
        _purge_post_notifications(post_id)
        _close_reports_for_deleted_post(post_id)   # D78-964: and its reports close
        ref.delete()
        return jsonify({'success': True, 'draft': dref.id})
    pub = _clean_str(data.get('publish_at'), 40)   # D78-152
    if not _re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?', pub):
        return jsonify({'success': False, 'error': 'Pick a date and a time for this post.'}), 400
    if chicago_gap_error(pub):
        return jsonify({'success': False, 'error': chicago_gap_error(pub)}), 400   # D78-886
    from datetime import datetime as _dt, timedelta as _td
    try:
        if _dt.fromisoformat(pub) < _dt.fromisoformat(_now_iso()[:16]) + _td(minutes=15):
            return jsonify({'success': False, 'error': 'Pick a time at least 15 minutes from now. Anything closer, just post it.'}), 400
    except ValueError:
        return jsonify({'success': False, 'error': 'That date and time did not read. Pick them again.'}), 400
    ref.update({'publish_at': pub})
    return jsonify({'success': True, 'publish_at': pub})


def _draft_poll(raw):
    """D78-782: the poll a draft carries - the question and the options as far
    as they were typed (at most 20), without votes. None when nothing was
    typed into the builder."""
    if not isinstance(raw, dict):
        return None
    opts = [_clean_str(o, 80) for o in raw.get('options') if _clean_str(o, 80)][:20] \
        if isinstance(raw.get('options'), list) else []
    q = _clean_str(raw.get('question'), 200)
    if not opts and not q:
        return None
    return {'question': q, 'options': opts, 'anonymous': _truthy(raw.get('anonymous'))}


@feed_bp.route('/api/feed/drafts', methods=['GET', 'POST'])
def post_drafts():
    """D38 (required): saved drafts are their own pages - listed newest-first
    by saved_at (an updated or scheduled-cancelled draft returns to the
    top). POST upserts {id?, title, body, media, media_captions, category,
    group, event, link_card, tag_groups, tagged_people, poll, publish_at,
    newsletter_opt_in, stand_opt_in}; owner-only either way."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    if request.method == 'GET':
        out = []
        # D78-1893: the store is asked for the caller's own drafts (one
        # equality filter, no composite index), never every person's drafts
        # filtered here, which on Firestore read the whole company's drafts
        # each time anybody opened the composer. Drafts are always written
        # with the lowercased session email, so the filter meets them all.
        for snap in _db().collection(DRAFTS_COLLECTION).where('author_email', '==', email).stream():
            d = snap.to_dict() or {}
            if (d.get('author_email') or '').lower() == email:
                d['id'] = snap.id
                out.append(d)
        out.sort(key=lambda x: x.get('saved_at') or '', reverse=True)
        return jsonify({'success': True, 'drafts': out})
    data = request.get_json(silent=True) or {}
    # D78-348 / D78-346: a draft holds what a post holds, and a draft that
    # does not fit is refused rather than saved with its ending gone.
    if _body_too_long(data):
        return jsonify({'success': False, 'error': BODY_TOO_LONG_MSG}), 400
    if _captions_too_long(data):   # D84 FD-2 (COMPOSER-CAP)
        return jsonify({'success': False, 'error': _captions_too_long(data), 'field': 'media_captions'}), 400
    if _too_much_media(data):
        return jsonify({'success': False, 'error': MEDIA_TOO_MANY_MSG}), 400
    title = _clean_str(data.get('title') or '', TITLE_MAX)
    body = _clean_str(data.get('body') or '', BODY_MAX)
    _m_in, _c_in = _post_media_in(data)   # ART-HD2 (D78-2811): a draft or a scheduled post takes no sticker either
    media = _clean_media(_m_in, stickers=False)
    caps = _clean_captions(_c_in, len(media))
    category = data.get('category') if isinstance(data.get('category'), str) else 'general'
    if category not in POSTABLE_CATEGORIES:
        category = 'general'
    # D78-008: the link card and the tags the author attached survive a save
    # too, so a draft resumes as the post it was going to be.
    link_card = _clean_link_card(data.get('link_card'))
    tag_groups = sorted(set(t.strip().lower() for t in data.get('tag_groups')
                            if isinstance(t, str) and t.strip()))[:6] if isinstance(data.get('tag_groups'), list) else []
    tagged_people = [t.strip().lower() for t in data.get('tagged_people')
                     if isinstance(t, str) and t.strip()][:10] if isinstance(data.get('tagged_people'), list) else []
    # D78-782: a draft is the whole post that was being written - the poll
    # (as far as it got), the posting time picked for it, and the two queue
    # opt-ins. A half-built poll is kept as typed; the post route still
    # holds a poll to 2 to 20 options when it is sent.
    poll = _draft_poll(data.get('poll'))
    publish_at = _clean_str(data.get('publish_at'), 40)
    if publish_at and not _re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?', publish_at):
        return jsonify({'success': False, 'error': 'Pick a date and a time for this post.'}), 400
    if not title and not body and not media and not link_card and not poll:
        return jsonify({'success': False, 'error': 'Write something first. An empty draft saves nothing.'}), 400
    # D44-14 (required): a draft belongs to the place it was written for -
    # the general feed, one group, or one event corner - and is offered
    # back only there.
    group = _clean_str(data.get('group') or '', 80)
    event = _clean_str(data.get('event') or '', 80)
    doc = {'author_email': email, 'title': title, 'body': body, 'media': media,
           'media_captions': caps, 'category': category, 'saved_at': _now_iso(),
           'group': group, 'event': event, 'link_card': link_card,
           'tag_groups': tag_groups, 'tagged_people': tagged_people,
           'poll': poll, 'publish_at': publish_at,
           'newsletter_opt_in': _truthy(data.get('newsletter_opt_in')),
           'stand_opt_in': _truthy(data.get('stand_opt_in'))}
    did = (data.get('id') or '').strip() if isinstance(data.get('id'), str) else ''
    if did:
        if not _re.fullmatch(r'[A-Za-z0-9_-]{1,80}', did):
            return jsonify({'success': False, 'error': _BAD_ID}), 400
        dref = _db().collection(DRAFTS_COLLECTION).document(did)
        snap = dref.get()
        if not snap.exists or ((snap.to_dict() or {}).get('author_email') or '').lower() != email:
            return jsonify({'success': False, 'error': 'That draft no longer exists.'}), 404
        doc['from_scheduled'] = (snap.to_dict() or {}).get('from_scheduled', False)
        dref.set(doc)
        _live_people([email], 'drafts')   # D79-04
        return jsonify({'success': True, 'id': did})
    _, dref = _db().collection(DRAFTS_COLLECTION).add(doc)
    _live_people([email], 'drafts')   # D79-04
    return jsonify({'success': True, 'id': dref.id})


@feed_bp.route('/api/feed/drafts/<did>', methods=['DELETE'])
def delete_post_draft(did):
    """Owner-only; a sent draft deletes itself through this too."""
    if not _db():
        return _no_db()
    email = _email()
    if not _re.fullmatch(r'[A-Za-z0-9_-]{1,80}', did or ''):
        return jsonify({'success': False, 'error': _BAD_ID}), 400
    dref = _db().collection(DRAFTS_COLLECTION).document(did)
    snap = dref.get()
    if not snap.exists or ((snap.to_dict() or {}).get('author_email') or '').lower() != email:
        return jsonify({'success': False, 'error': 'That draft no longer exists.'}), 404
    dref.delete()
    _live_people([email], 'drafts')   # D79-04
    return jsonify({'success': True})


@feed_bp.route('/api/feed/posts/<post_id>', methods=['GET'])
def get_single_post(post_id):
    """One post, visibility-gated: deep links, shared cards and notifications
    land HERE when the post is not in the loaded feed (D6-32)."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    ref, post = _get_post(post_id)
    if not post or post.get('publish_at') or not _post_visible_to(post, email):
        return jsonify({'success': False, 'error': 'That post is members-only or no longer exists.'}), 404
    post['id'] = post_id
    # D78-1894: the single post's door reads a celebration card the way the
    # feed and the rail do, with its legacy "today" healed (D78-1446).
    _heal_frozen_today(ref, post)
    # D78-110: the single-post page renders the same card, so it carries the
    # same curation state as the feed.
    return jsonify({'success': True, 'post': _viewer_post_flags([_queue_annotate(poll_view(post, email))], email)[0]})   # D78-1896 / D78-1907


def _heal_plan(media, missing, pairs, known=None):
    """What a heal writes: (media_dims to add, media_dom to add) for the
    media still missing a size. Where the server has its own reading
    (media_index, the stored file read just now, the app's own art), that
    reading is what is stored and the browser's pair for it is not consulted.
    Where it has none (a video, a file it cannot read), the browser's pair is
    stored only as a shape a browser is believed for (browser_pair_ok), else
    ValueError and nothing is written to the post (FP22-R2). `known` is
    _known_media_meta (a test passes its own)."""
    known = known or _known_media_meta
    add_dims, add_dom = {}, {}
    for u, pair in zip(media, pairs):
        if u not in missing:
            continue
        _src, meta = known(u)
        if meta:
            add_dims[u] = [meta[0], meta[1]]
            if meta[2]:
                add_dom[u] = meta[2]
        elif browser_pair_ok(pair):
            add_dims[u] = list(pair)
        else:
            raise ValueError(MEDIA_DIMS_BAD_MSG)
    return add_dims, add_dom


@feed_bp.route('/api/feed/posts/<post_id>/media-dims', methods=['POST'])  # any signed-in viewer of the post, once
def heal_media_dims(post_id):
    """D81-01 (spec 1.9.1): a post from before sizes were kept is healed ONCE,
    by the first browser that paints it. Body {dims: [[w, h], ...]}, one pair
    per media item in the post's own order. Open to anybody who can open the
    post (the author-only PATCH would answer 403 to every other viewer, and
    the post would re-lay itself out on every load). Accepted only while a
    size is missing; the list is as long as the media list; every value is a
    whole number from 1 to 20000. FP22-R2: what is stored is the SERVER'S
    reading wherever it has one (media_index; a stored picture the index
    holds no size for is read from storage here, once, and its row filled);
    the browser's pair is believed only for a file the server cannot read (a
    video, a file that is gone), and only as a shape between 1:4 and 4:1,
    else 400 and nothing is written. Only missing sizes are written: a stored
    pair is never replaced, and the post is not marked as edited."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    ref, post = _get_post(post_id)
    if not post or post.get('publish_at') or not _post_visible_to(post, email):
        return jsonify({'success': False, 'error': 'That post is members-only or no longer exists.'}), 404
    media = post.get('media') or []
    have = dict(post.get('media_dims')) if isinstance(post.get('media_dims'), dict) else {}
    dom = dict(post.get('media_dom')) if isinstance(post.get('media_dom'), dict) else {}
    missing = _media_unmeasured(post)
    if not missing:
        # Somebody healed it first (or it never needed healing): nothing is
        # written, and the caller gets the stored sizes to draw from.
        return jsonify({'success': True, 'already': True, 'media_dims': have, 'media_dom': dom})
    data = request.get_json(silent=True)
    dims_in = data.get('dims') if isinstance(data, dict) else None
    if not isinstance(dims_in, list) or len(dims_in) != len(media):
        return jsonify({'success': False, 'error': MEDIA_DIMS_BAD_MSG}), 400
    pairs = [_dim_pair(v) for v in dims_in]
    if any(p is None for p in pairs):
        return jsonify({'success': False, 'error': MEDIA_DIMS_BAD_MSG}), 400
    try:
        add_dims, add_dom = _heal_plan(media, missing, pairs)
    except ValueError:
        return jsonify({'success': False, 'error': MEDIA_DIMS_BAD_MSG}), 400
    patch = {'media_dims': add_dims}
    if add_dom:
        patch['media_dom'] = add_dom
    ref.set(patch, merge=True)   # a merge: only the missing keys are added
    have.update(add_dims)
    dom.update(add_dom)
    return jsonify({'success': True, 'media_dims': have, 'media_dom': dom})


@feed_bp.route('/api/feed/posts/<post_id>', methods=['PATCH'])  # moderation re-checks the new text
def edit_post(post_id):
    """Author-only edit of title/body/media/media_captions/link_card and,
    since D78-1440, tagged_people (D78-1889); the category has its own route
    (set_post_category, D78-2758). The queue twin is re-mapped unless an issue
    already used it."""
    if not _db():
        return _no_db()
    try:
        ref, post = _get_post(post_id)
        # SEC-3 (review): someone who may not see the post is answered as if it
        # did not exist, never "only the author", which confirms that it does.
        if not post or not _post_visible_to(post, _email()):
            return jsonify({'success': False, 'error': 'That post is members-only or no longer exists.'}), 404
        if not _can_touch(post, allow_editor=False):
            return jsonify({'success': False, 'error': 'Only the author can edit this post.'}), 403

        data = request.json or {}
        # D78-348 / D78-346: an edit is held to the same limits a new post is,
        # and an overlong one is refused instead of being cut to fit.
        if _body_too_long(data):
            return jsonify({'success': False, 'error': BODY_TOO_LONG_MSG}), 400
        if _captions_too_long(data):   # D84 FD-2 (COMPOSER-CAP)
            return jsonify({'success': False, 'error': _captions_too_long(data), 'field': 'media_captions'}), 400
        if _too_much_media(data):
            return jsonify({'success': False, 'error': MEDIA_TOO_MANY_MSG}), 400
        patch = {}
        if 'title' in data:
            patch['title'] = _clean_str(data.get('title') or '', TITLE_MAX)
        if 'body' in data:
            patch['body'] = _clean_str(data.get('body') or '', BODY_MAX)
        _m_in, _c_in = _post_media_in(data) if 'media' in data else (None, data.get('media_captions'))   # ART-HD2 (D78-2811)
        if 'media' in data:
            patch['media'] = _clean_media(_m_in, stickers=False)
            # D84 FC-1 (security C1): an edit that adds a photo or a video waits for the answer too
            _fw = _face_wall(_email(), [u for u in patch['media'] + _sent_media(data) if u not in (post.get('media') or [])],
                             own=post_id if post.get('publish_at') else None)   # D84-B1-PRIVACY: a live post never takes its held photo back by an edit
            if _fw:
                return _fw
        if 'link_card' in data:
            patch['link_card'] = _clean_link_card(data.get('link_card'))
        if 'media_captions' in data:
            _m = patch['media'] if 'media' in patch else (post.get('media') or [])
            patch['media_captions'] = _clean_captions(_c_in, len(_m))
        elif 'media' in patch:
            # D67-01: new media without new captions keep each photo's OWN
            # caption (matched by URL, as reactions and comments are), never
            # whatever sat at that index before.
            _old = dict(zip(post.get('media') or [], post.get('media_captions') or []))
            patch['media_captions'] = [_old.get(u, '') for u in patch['media']]
        if 'media' in patch:
            patch['media'], patch['media_captions'] = _dedupe_media(patch['media'], patch.get('media_captions') or [])
        # D81-01 (spec 1.9.1, 1.9.4): the sizes follow the media. Every photo
        # the edit keeps or adds is read from the server's own record again
        # (FP22-R2: so the author's edit also puts right a pair a browser
        # once supplied); one the server cannot read keeps the pair it had,
        # and one that leaves takes its size, ground and focus point along.
        try:
            _dims_hint = _dims_hint_in(data.get('media_dims'))
            _now_media = patch['media'] if 'media' in patch else (post.get('media') or [])
            _focus_new = _focus_in(data.get('media_focus'), _now_media) if 'media_focus' in data else None
        except ValueError as _shape_err:
            return jsonify({'success': False, 'error': str(_shape_err)}), 400
        _media_maps = None
        if 'media' in patch:
            patch['media_dims'], patch['media_dom'] = _media_dims_for(patch['media'], old=post, hint=_dims_hint)
            _old_focus = post.get('media_focus') if isinstance(post.get('media_focus'), dict) else {}
            patch['media_focus'] = {u: v for u, v in _old_focus.items() if u in patch['media']}
        if _focus_new is not None:
            patch['media_focus'] = _focus_new
        if 'media' in patch or _focus_new is not None:
            _media_maps = {k: patch[k] for k in MEDIA_URL_MAPS if k in patch}
        # D78-1440: an edit may tag people, held to the composer's own rules
        # (strings only, on the roster, never yourself, ten at most).
        me = (_email() or '').lower()
        if 'tagged_people' in data:
            _tag_in = data.get('tagged_people') if isinstance(data.get('tagged_people'), list) else []
            _tags = [t.strip().lower() for t in _tag_in if isinstance(t, str) and t.strip()][:10]
            _roster = set((e.get('email') or '').lower() for e in _deps['list_employees']())
            patch['tagged_people'] = list(dict.fromkeys(t for t in _tags if t in _roster and t != me))
        if not patch:
            return jsonify({'success': False, 'error': 'Nothing has changed.'}), 400

        merged = dict(post)
        merged.update(patch)
        if not (merged.get('body') or merged.get('media') or merged.get('link_card')):
            return jsonify({'success': False, 'error': 'A post needs text, a photo, or a link.'}), 400
        # D78-1440: editing somebody INTO a post tells them, exactly once.
        # Only the people the edit adds are named: the ones the old words
        # already mentioned (or the old tags already named) were told when
        # the post first spoke, so a typo fix never alerts anybody twice. A
        # post that was hidden or still scheduled has told nobody yet, so
        # every current name counts as new.
        _silent_before = bool(post.get('hidden') or post.get('publish_at') or post.get('face_wait'))
        _old_mentions = set() if _silent_before else _mentioned_emails((post.get('title') or '') + ' ' + (post.get('body') or ''))
        _old_tags = set() if _silent_before else set(t.lower() for t in (post.get('tagged_people') or []) if isinstance(t, str))
        new_mentions = sorted(m for m in _mentioned_emails((merged.get('title') or '') + ' ' + (merged.get('body') or ''))
                              if m not in _old_mentions and m != me)
        new_tags = [t for t in (merged.get('tagged_people') or []) if t not in _old_tags]
        # The composer's members-only wall, for the names this edit adds: a
        # members-only post cannot be made to point at somebody outside it.
        _gid = post.get('group_id') or ''
        _groups_mod = _deps.get('groups')
        if _gid and _groups_mod and (new_mentions or new_tags):
            _g_doc = _groups_mod._load_group(_gid)
            if _g_doc:
                # D78-1905: the people who could not open the post.
                _outsiders = [t for t in set(new_mentions + new_tags) if not _post_visible_to({'group_id': _gid}, t)]
                if _outsiders:
                    _names = _names_list(sorted(_outsiders, key=lambda o: _person_name(o).lower()))
                    return jsonify({'success': False, 'code': 'nonmember_tag',
                                    'error': f'{_names} {"is" if len(_outsiders) == 1 else "are"} not in this group, so a members-only post would be invisible to them.'}), 400
        # D84-B1-PRIVACY (T3, R3): the merged post meets the hold rule. A file it holds that the edit adds never
        # reaches the post; a live photo it newly holds leaves at once losing nothing (_hold_live, never
        # _retire_media_keys); a scheduled post asks now and strips at its moment; an edit that would leave a live
        # post nothing to show is refused, and one that gives a post waiting whole something to show puts it live as new.
        from backend import faces as _faces_mod
        try:
            _hplan = _faces_mod.hold_plan(merged.get('media') or [], merged.get('tagged_people') or [], post.get('author_email'))
            _hrows0 = _hold_rows(post_id)
        except _faces_mod.ChoiceUnavailable:
            return _faces_mod.unavailable_answer()
        _intended = list(merged.get('media') or [])
        _merged_whole = dict(merged)
        _hstrip, _went_live = {}, False
        if not post.get('publish_at') and (_hplan or _hrows0):
            _hstrip = _hold_strip(merged, _hrows0 + [(None, {'url': it['url'], 'person': it['person'],
                                                             'state': 'held' if it['choice'] == 'no' else 'asked'}) for it in _hplan])
            if _hstrip.get('face_wait') and not post.get('face_wait'):
                _gone = set(it['url'] for it in _hplan) | set(d.get('url') for _h, d in _hrows0)
                return jsonify({'success': False, 'error': HOLD_EMPTIED_MSG.replace('{kinds}', _hold_kinds_word(
                    _hrows0 + [(None, {'url': it['url'], 'kind': _faces_mod.kind_of(it['url']), 'state': 'held'}) for it in _hplan], _gone))}), 409
            _hstrip.pop('face_wait', None)
            patch.update(_hstrip)
            merged.update(_hstrip)
            if post.get('face_wait') and _hold_shows(merged):
                _went_live = True
                patch['face_wait'] = False
                patch['created_at'] = _now_iso()
                merged.update({'face_wait': False, 'created_at': patch['created_at']})
            new_tags = [t for t in new_tags if t in (merged.get('tagged_people') or [])]
            if any(k in _hstrip for k in MEDIA_URL_MAPS) or 'media' in _hstrip:
                for _k in MEDIA_URL_MAPS:
                    if _k in merged and _k not in patch:
                        patch[_k] = {u: v for u, v in (merged.get(_k) or {}).items() if u in (merged.get('media') or [])}
                _media_maps = {k: patch[k] for k in MEDIA_URL_MAPS if k in patch}
        _held_live = [u for u in _intended if u in (post.get('media') or []) and u not in (merged.get('media') or [])
                      and not post.get('publish_at')]
        patch['kind'] = 'rich' if (merged.get('title') or merged.get('media') or merged.get('link_card')) else 'quick'
        patch['updated_at'] = _now_iso()
        # Moderation re-check (D4-21): an edit that removes the offence
        # restores a system-hidden post; an edit that adds one hides it.
        # D78-1911: the poll's words are read too, so an edit of the body can
        # never restore a post whose poll still breaks the house rules.
        _mpoll = merged.get('poll') if isinstance(merged.get('poll'), dict) else {}
        _mpoll_words = ' '.join(x for x in [_mpoll.get('question')] + list(_mpoll.get('options') or []) if isinstance(x, str))
        bad = _mod.check_text((merged.get('title') or '') + ' ' + (merged.get('body') or '') + ' ' + _mpoll_words)
        if bad and not post.get('hidden'):
            patch['hidden'] = True
            patch['hidden_reason'] = _mod.reason_for(bad)
            if post.get('publish_at'):
                # D78-1884: a scheduled post's catch waits for its moment,
                # like the create path's (_publish_side_effects files it).
                patch['report_on_publish'] = f'Caught the word "{bad}" after an edit'
            else:
                _file_system_catch(post_id, dict(merged, hidden_reason=patch['hidden_reason']),
                                   f'Caught the word "{bad}" after an edit',
                                   f'BriteSide hid an edited post by {post.get("author_name")}: {close_sentence(patch["hidden_reason"])}')
        elif not bad and post.get('hidden') and not post.get('hidden_by'):
            patch['hidden'] = False
            patch['hidden_reason'] = ''
            if post.get('report_on_publish'):
                patch['report_on_publish'] = ''   # D78-1884: nothing left to file

        _hnew = _hold_write(post_id, _merged_whole, _hplan, set(post.get('media') or []) if not post.get('publish_at') else False, me) if _hplan else []
        ref.set(patch, merge=True)
        if _held_live:
            for _k in _hold_live(ref, post, _held_live, _hold_rows(post_id)):
                _f, _mk = _k.split('.', 1)
                if isinstance(merged.get(_f), dict):
                    merged[_f] = {k: v for k, v in merged[_f].items() if k != _mk}
        if _media_maps:
            # A merge keeps the keys of a map it is handed (a removed photo's
            # pair would stay), so the three maps are replaced whole. One with
            # nothing left in it leaves the post (FP22-R5): an edit writes no
            # empty map, as a create writes none.
            ref.update({k: (v if v else _fx.DELETE_FIELD) for k, v in _media_maps.items()})
        merged.update(patch)
        for _k, _v in (_media_maps or {}).items():
            if not _v:
                merged.pop(_k, None)
        if patch.get('hidden') is False:
            _release_held_newsletter(ref, post_id, merged)   # D78-2102: visible again, so the held choice lands
        if 'media' in patch:
            gone = _retire_media_keys(ref, post_id, post, _intended)   # D84-B1-PRIVACY: a held photo is not gone
            for field in ('media_reactions', 'media_comment_counts'):
                if merged.get(field):
                    merged[field] = {k: v for k, v in merged[field].items() if k not in gone}
            # D78-2845: only a post that stood with several photos has a photo's own thread to fold; one that had one
            # (or none) is read no further, so an ordinary edit of a one-photo post never walks its comments
            if len([u for u in (post.get('media') or []) if isinstance(u, str)]) > 1:
                merged.update(_fold_kept_photo(ref, post_id, merged, _intended))
        _sync_queue_doc(merged)
        merged['id'] = post_id
        if _went_live:
            _publish_side_effects(ref, post_id, merged, merged['created_at'])   # R4: its mentions and tags are told now
            _live_mark('posts', 'queue', 'stand')
        if _hnew:
            _hold_tell(post_id, merged)
        # D78-1440: the same gate the create path wears. A post the house
        # rules hid, or one still waiting for its moment, says nothing now
        # (a scheduled post speaks when it publishes, with the words it has
        # then); each recipient passes the post's own walls.
        if not merged.get('hidden') and not merged.get('publish_at') and not merged.get('face_wait') and not _went_live:
            _actor = post.get('author_name') or _user().get('name') or me
            if new_mentions:
                # D78-1886: the quote ends on a whole word (quote_snip, D73-14).
                _excerpt = quote_snip(((merged.get('title') or '') + ' ' + (merged.get('body') or '')).strip(), 90)   # D78-1871
                for m in new_mentions:
                    # D78-1885: somebody the old tags already named was told
                    # about this post, so being written into its words now
                    # does not tell them a second time.
                    if m not in _old_tags and _post_visible_to(merged, m):
                        notify(m, 'mention', f'{_actor} mentioned you in a post: “{_excerpt}”', post_id)
            for t in new_tags:
                # D78-1885: nor does a tag tell somebody the words mention,
                # before this edit or in it: one notification per person per post.
                if t not in new_mentions and t not in _old_mentions and _post_visible_to(merged, t):
                    notify(t, 'mention', f'{_actor} tagged you in a post.', post_id)
        # D78-1896 / D78-1907: the card the author gets back is redrawn from
        # this answer, so it carries the same viewer flags the feed sent.
        _held, _waits = _hold_report(_hnew) if _hnew else ([], [])
        return jsonify({'success': True, 'post': _viewer_post_flags([_queue_annotate(merged)], me)[0], 'held': _held, 'waits': _waits})
    except Exception as e:
        _log(f'[FEED] edit_post error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


POST_LABEL_REFUSED_MSG = "Only the author or an editor can change this post's label."
POST_LABEL_FIXED_MSG = "This post's label is set for it."
POST_LABEL_PICK_MSG = 'Pick a label for the post.'


@feed_bp.route('/api/feed/posts/<post_id>/category', methods=['POST'])  # KI-1 (D78-2758): the author or an editor relabels a person's post
def set_post_category(post_id):
    """KI-1 (D78-2758): Change the label, the dots menu's row. The author or an
    editor moves a person's post to another of the four kinds a person posts
    (POSTABLE_CATEGORIES). A celebration and an Assembly shout-out keep the
    label they were made with; a word only the store holds is the General it
    is drawn as and moves from there (D78-2887). It writes the category and nothing else: never
    updated_at or created_at, so no "edited" mark appears and an editor's
    relabel is never shown as the author's edit; never the newsletter queue (a
    post already queued keeps its queue_ref and its entry where the curators
    put it, and a later edit reaches that entry in its own collection,
    _sync_queue_doc). An editor's change
    of someone else's post leaves one audit row (D33-07) carrying the two
    kinds as machine facts; the author's own change leaves none. Every open
    feed redraws the card on its next beat (backend/live.py's row)."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    try:
        ref, post = _get_post(post_id)
        # the single-post routes' wall: a post this person cannot see is a post that does not exist for them
        if not post or post.get('publish_at') or not _post_visible_to(post, email):
            return jsonify({'success': False, 'error': 'That post is members-only or no longer exists.'}), 404
        if not _can_touch(post):
            return jsonify({'success': False, 'error': POST_LABEL_REFUSED_MSG}), 403
        old = post.get('category') or ''
        # D78-2887 (POSTS-2): a word only the store holds (an old import's "notice", or none) is drawn as General
        # everywhere, so it is relabelled from there; a celebration and an Assembly shout-out keep the label they
        # were made with
        if old in AUTO_CATEGORIES or (old in ALL_CATEGORIES and old not in POSTABLE_CATEGORIES):
            return jsonify({'success': False, 'error': POST_LABEL_FIXED_MSG}), 400
        shown = old if old in ALL_CATEGORIES else 'general'
        data = request.get_json(silent=True) or {}
        new = data.get('category') if isinstance(data, dict) else None
        if not isinstance(new, str) or new not in POSTABLE_CATEGORIES:
            return jsonify({'success': False, 'error': POST_LABEL_PICK_MSG}), 400
        if new == shown:
            if new != old:
                ref.update({'category': new})   # the stored word becomes the General it was drawn as; nothing on screen moves, so no audit row
            return jsonify({'success': True, 'category': new})   # the same label: nothing visible to change
        ref.update({'category': new})
        if (post.get('author_email') or '').lower() != email:
            groups_mod = _deps.get('groups')
            if groups_mod:
                groups_mod.log_action(post.get('group_id') or 'platform', 'post_label_changed', _post_label(post), '',
                                      target_id=post_id, extra={'kind_from': shown, 'kind_to': new})
        _log(f'[FEED] Post {post_id} relabelled {old} -> {new} by {email}')
        return jsonify({'success': True, 'category': new})
    except Exception as e:
        _log(f'[FEED] set_post_category error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts/<post_id>', methods=['DELETE'])  # author, editor, or the group's admin (logged)
def delete_post(post_id):
    """Author or editor. Removes comments and the queue twin (unless used)."""
    if not _db():
        return _no_db()
    try:
        ref, post = _get_post(post_id)
        if not post or not _post_visible_to(post, _email()):   # SEC-3 (review): as edit_post
            return jsonify({'success': False, 'error': 'That post is members-only or no longer exists.'}), 404
        groups_mod = _deps.get('groups')
        group_admin = False
        if not _can_touch(post):
            gid = post.get('group_id') or ''
            if gid and groups_mod:
                g = groups_mod._load_group(gid)
                if g and _email() in groups_mod.enrich(g, groups_mod._employees(), _email())['admins']:
                    group_admin = True
            if not group_admin:
                return jsonify({'success': False, 'error': "Only the author, an editor or the group's admins can delete this post."}), 403
        # D33-07 (the deletion requirement): EVERY deletion leaves an audit
        # row - self-deletes included. Users see clean removal everywhere;
        # the admin-only audit trail keeps who/when/what with a snippet,
        # so investigations survive the deletion.
        if groups_mod:
            groups_mod.log_action(post.get('group_id') or 'platform', 'post_deleted', _post_label(post),
                                  (post.get('body') or '')[:120], target_id=post_id)

        _drop_queue_doc(post)
        for comment in ref.collection(COMMENTS_SUBCOLLECTION).stream():
            comment.reference.delete()
        _purge_post_notifications(post_id)
        _close_reports_for_deleted_post(post_id)   # D78-964
        try:
            _hold_close(_hold_rows(post_id), 'deleted')   # D84-B1-PRIVACY: nothing is left to answer
        except Exception as _he:
            _log(f'[FEED] holds of a deleted post were not closed (non-fatal): {_he}')
        ref.delete()
        _log(f'[FEED] Post {post_id} deleted by {_email()}')
        return jsonify({'success': True})
    except Exception as e:
        _log(f'[FEED] delete_post error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


def _post_visible_to(post, email):
    """The same visibility the feed enforces, for single-post routes: hidden
    posts belong to their author and the editors; members-only group posts
    to their members and true admins (is_true_admin: editors and explicit
    platform-admin grants, never a title-leader). Judged for the GIVEN email, never
    the session user - chat shares check each recipient through this, and an
    editor sharing a hidden post must not leak it to non-editors."""
    if not post:
        return False
    viewer = {'email': email}
    # D84-B1-PRIVACY (R6): a post that waits whole for a held photo exists for its author alone, never an editor's,
    # an admin's or a group admin's (the editors' sight of hidden posts is for reports, not for consent)
    if post.get('face_wait') and (post.get('author_email') or '').lower() != (email or '').lower():
        return False
    if post.get('hidden') and (post.get('author_email') or '').lower() != email and not _deps['is_editor'](viewer):
        return False
    gid = post.get('group_id') or ''
    if gid:
        # D42-10 (required): membership or TRUE admin only.
        # is_platform_admin includes every title-leader, and a leader who
        # is not a member has no business reading a private club's posts -
        # moderation sight belongs to editors and explicit grants.
        groups_mod = _deps.get('groups')
        if groups_mod and gid not in set(groups_mod.groups_for(email)) and not groups_mod.is_true_admin(viewer):
            return False
    return True


POST_VOICE_MSG = 'Only members of this group comment, react and vote on its posts. You can read along.'


def _post_voice_refusal(post, email):
    """D78-1896: sight and voice are two powers (D42's standing ruling). An
    editor, or a granted platform admin, READS a members-only group's posts
    to moderate them, but only the group's members SPEAK there - the rule
    create_post (can_post_in) and the group's own chat (GROUP_VOICE_MSG)
    already held. The comment, reply, comment-edit, reaction (post, photo,
    comment) and poll-vote doors all ask it here, after their visibility
    wall. Returns the refusal to send, or None when the caller may speak."""
    gid = (post or {}).get('group_id') or ''
    groups_mod = _deps.get('groups')
    if gid and groups_mod and not groups_mod.can_post_in(email, gid):
        return jsonify({'success': False, 'error': POST_VOICE_MSG}), 403
    return None


def _viewer_post_flags(posts, email):
    """D78-1896 / D78-1907: what the viewer may DO on each post, so every
    surface renderPost draws (the feed, a profile, a group feed, search, the
    one-post page, the photo viewer and the Stand) offers only the doors the
    server keeps open. `can_speak` is False on a members-only group post the
    viewer only oversees; `group_admin` is True where the viewer is an admin
    of the post's group, who moderates its posts and their comments."""
    groups_mod = _deps.get('groups')
    _face_held_attach(posts, email)   # D84-B1-PRIVACY (R6): the author's own held photos, never anyone else's
    if not groups_mod or not email:
        return _viewer_hidden_counts(posts, email)   # CM-1 (D78-2742)
    mine = None
    admin_of = {}
    for p in posts:
        gid = (p or {}).get('group_id') or ''
        if not gid:
            continue
        if mine is None:
            mine = set(groups_mod.groups_for(email))
        p['can_speak'] = gid in mine
        if gid not in admin_of:
            g = groups_mod._load_group(gid)
            admin_of[gid] = bool(g) and email in (groups_mod.enrich(g, groups_mod._employees(), email).get('admins') or [])
        p['group_admin'] = admin_of[gid]
    return _viewer_hidden_counts(posts, email)   # CM-1 (D78-2742): read after group_admin is known


def _is_authors_manager(post):
    """D36-06 (required): the AUTHOR'S manager holds curation power over the
    author's posts - queueing for the newsletter or the Stand - alongside
    the admins. Nobody else touches someone else's post."""
    email = _email()
    author = (post.get('author_email') or '').lower()
    if not email or not author or email == author:
        return False
    emp = next((e for e in _deps['list_employees']() if (e.get('email') or '').lower() == author), None)
    return bool(emp and (emp.get('manager_email') or '').lower() == email)


@feed_bp.route('/api/feed/posts/<post_id>/bookmark', methods=['POST'])
def bookmark_post(post_id):
    """Admins - or the author's manager (D36-06) - promote ANY post into a
    builder queue ("Add to newsletter").

    A post only enters a queue by category when its author opts in; team
    updates, shout-outs, fun media, general posts and questions all map (the
    last two to the culture queue as 'Other', D37-21; D78-1004). This closes
    the curation gap from the platform proposal: the system's birthday,
    anniversary, milestone and welcome posts, and anything else, can be added
    to an issue with one click. Posts routed by category map as usual;
    everything else lands in the culture queue as 'Other'."""
    if not _db():
        return _no_db()
    try:
        ref, post = _get_post(post_id)
        if not post:
            return jsonify({'success': False, 'error': 'That post is members-only or no longer exists.'}), 404
        # D38 (required): the AUTHOR may enter their own post too - the post-time
        # checkbox and the strip are the same right, before or after posting.
        if not (_is_editor() or _is_authors_manager(post)
                or (post.get('author_email') or '').lower() == (_email() or '').lower()):
            return jsonify({'success': False, 'error': "Only the author, admins or the author's manager can add this to the newsletter."}), 403
        existing_ref, existing = _queue_doc(post.get('queue_ref'))
        if existing_ref and existing is not None:
            if (existing.get('status') or '') == 'archived':
                # D78-110: the editor's "Not this issue" leaves the twin
                # behind as the archive record. Adding the post back reopens
                # THAT entry instead of filing a second one, so the inbox
                # never shows the same post twice.
                existing_ref.set({'status': 'new', 'status_updated_at': _now_iso(),
                                  'bookmarked_by': _email()}, merge=True)
                notify(post.get('author_email'), 'queued',
                       'Your post was added back to the queue for the next BriteSide issue.', post_id)
                _log(f'[FEED] Post {post_id} re-entered its archived queue entry by {_email()}')
                return jsonify({'success': True, 'post': _queue_annotate(poll_view(post, _email()))})
            return jsonify({'success': True, 'post': _queue_annotate(poll_view(post, _email())), 'already': True})
        if post.get('queue_ref'):
            # A pointer with no twin behind it: the entry was deleted, so this
            # post is free to be queued again.
            post['queue_ref'] = None
            ref.set({'queue_ref': None}, merge=True)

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
        return jsonify({'success': True, 'post': _queue_annotate(poll_view(post, _email()))})
    except Exception as e:
        _log(f'[FEED] bookmark error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts/<post_id>/bookmark', methods=['DELETE'])
def unbookmark_post(post_id):
    """Admins or the author's manager (D36-06): remove a post's queue twin
    (unless an issue already used it)."""
    if not _db():
        return _no_db()
    try:
        ref, post = _get_post(post_id)
        if not post:
            return jsonify({'success': False, 'error': 'That post is members-only or no longer exists.'}), 404
        if not (_is_editor() or _is_authors_manager(post)
                or (post.get('author_email') or '').lower() == (_email() or '').lower()):
            return jsonify({'success': False, 'error': "Only the author, admins or the author's manager can change this."}), 403
        qref, data = _queue_doc(post.get('queue_ref'))
        if data is not None and (data.get('status') or '') in USED_STATUSES:
            return jsonify({'success': False, 'error': 'This post was already used in an issue, so it stays in the queue.'}), 409
        # D42-18 (required): the newsletter is never silent either - removal
        # from the queue tells the author why, exactly like the Stand.
        # D78-1901: json_body() answers {} for a body that is not an object
        # (a list, a string), which crashed .get() into a 500.
        # D79-24 (with D43-12): every removal asks, the author's own included,
        # and the server refuses one without a reason, so no road can go
        # silent again; every removal writes an audit row, which is where an
        # author's own reasons go.
        body = json_body()
        reason = _clean_str(body.get('reason') or '', 200)
        extra = _clean_str(body.get('reason_extra') or '', 400)
        if not reason:
            return jsonify({'success': False, 'error': 'Choose a reason first.'}), 400
        if qref and data is not None:
            qref.delete()
        ref.set({'queue_ref': None}, merge=True)
        post['queue_ref'] = None
        try:
            _gm = _deps.get('groups')
            if _gm:
                _gm.log_action('platform', 'newsletter_removed', _post_label(post),
                               close_sentence(reason) + (' ' + close_sentence(extra) if extra else ''), target_id=post_id)
        except Exception as e:
            _log(f'[FEED] newsletter_removed audit row failed: {e!r}')
        if (post.get('author_email') or '').lower() != (_email() or '').lower():
            text = 'Your post was taken out of the newsletter queue.'
            if reason:
                text += ' Reason: ' + close_sentence(reason)   # D78-945: "Why?" never reads "Why?."
            if extra:
                text += ' ' + close_sentence(extra)
            text += ' It is still on the feed. Use Dispute or discuss on this notification to talk it through with the editors.'
            notify(post.get('author_email'), 'not_included', text, post_id)
            notify_followers(post, 'not_included', text, post_id)
        _log(f'[FEED] Post {post_id} un-bookmarked by {_email()}')
        return jsonify({'success': True, 'post': _queue_annotate(poll_view(post, _email()))})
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
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    # D78-1901: the body is read BEFORE the try, as react_to_post and
    # add_comment read theirs. A missing or non-JSON body raises Flask's own
    # 415/400 refusal (the app's JSON envelope); read inside the try, the
    # except below turned that refusal into a 500.
    data = request.json or {}
    try:
        ref, post = _get_post(post_id)
        if not post:
            return jsonify({'success': False, 'error': 'That post is members-only or no longer exists.'}), 404
        if not (_can_touch(post) or _is_authors_manager(post)):
            return jsonify({'success': False, 'error': "Only the author, an admin or the author's manager can queue this."}), 403
        queued = bool(data.get('queued', True))
        old = post.get('stand') if isinstance(post.get('stand'), dict) else {}
        # D79-47: a post keeps the record of the Stand that presented it
        # (presented_week, presented_at, presented_by) through every toggle,
        # so a presented post can be queued again and still says when it was
        # shown. The lineup order lives on a queued post only.
        kept = {k: old[k] for k in ('presented_week', 'presented_at', 'presented_by') if old.get(k)}
        if bool(old.get('queued')) == queued:
            # D78-2150: asking for the state the post is already in changes
            # nothing. A second queue used to re-stamp `at`, which moved a
            # carried entry into this week's lineup, dropped its place and
            # told the author a second time; a second removal told the author
            # their post was taken out of a lineup it was not in.
            return jsonify({'success': True, 'already': True,
                            'post': _queue_annotate(poll_view(post, _email()))})
        # D79-24: a removal without a reason is refused (the author's own
        # too, D43-12), read before anything changes.
        reason = _clean_str(data.get('reason') or '', 200)
        extra = _clean_str(data.get('reason_extra') or '', 400)
        if not queued and not reason:
            return jsonify({'success': False, 'error': 'Choose a reason first.'}), 400
        if queued:
            stand = dict(kept, queued=True, by=email, at=_stand_clock().isoformat())
        else:
            stand = dict(kept, queued=False) if kept else None
        # update() replaces the whole map, so no stale order or queue stamp
        # survives the change (a merge would keep them).
        ref.update({'stand': stand})
        post['stand'] = stand
        if queued:
            notify(post.get('author_email'), 'stand',
                   'Your post was queued for the weekly Stand.', post_id)
        else:
            # Removal is never silent: the author always learns why, from the
            # picked reason plus optional extra context (read above). The post
            # itself stays on the feed untouched. D79-24: the audit row is
            # where an author's own reasons go.
            try:
                _gm = _deps.get('groups')
                if _gm:
                    _gm.log_action('platform', 'stand_removed', _post_label(post),
                                   close_sentence(reason) + (' ' + close_sentence(extra) if extra else ''), target_id=post_id)
            except Exception as e:
                _log(f'[FEED] stand_removed audit row failed: {e!r}')
            if post.get('author_email') != email:
                text = 'Your post was taken out of the Stand lineup.'
                if reason:
                    text += ' Reason: ' + close_sentence(reason)   # D78-945
                if extra:
                    text += ' ' + close_sentence(extra)
                text += ' It is still on the feed. Use Dispute or discuss on this notification to talk it through with the editors.'
                notify(post.get('author_email'), 'stand_removed', text, post_id)
                notify_followers(post, 'stand_removed', text, post_id)
        _log(f"[FEED] Post {post_id} {'queued for' if queued else 'removed from'} the Stand by {email}")
        return jsonify({'success': True, 'post': _queue_annotate(poll_view(post, _email()))})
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
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    reaction = (request.json or {}).get('reaction')
    reaction = reaction.strip() if isinstance(reaction, str) else ''
    if reaction not in ALLOWED_REACTIONS:
        return jsonify({'success': False, 'error': 'Pick one of the reactions BriteSide offers.'}), 400
    try:
        ref, post = _get_post(post_id)
        if post and (post.get('publish_at') or not _post_visible_to(post, email)):
            # Scheduled or walled: it does not exist for this caller (D30-R3).
            return jsonify({'success': False, 'error': 'That post is members-only or no longer exists.'}), 404
        if not post:
            return jsonify({'success': False, 'error': 'That post is members-only or no longer exists.'}), 404
        _mute = _post_voice_refusal(post, email)   # D78-1896: sight is not a voice
        if _mute:
            return _mute
        current = (post.get('reactions') or {}).get(reaction, [])
        author = (post.get('author_email') or '').lower()
        on = _react_intent()   # D78-1001
        if on is False and email not in current:
            pass   # D78-1001: already off, so taking it back again changes nothing
        elif email in current and on is not True:
            ref.update({f'reactions.{reaction}': _fx.ArrayRemove([email])})
            # D42-01 (required): taking a reaction back takes the author's
            # notification with it - once the person has NO reaction left
            # on the post, their note vanishes from the bell entirely,
            # exactly as the big apps handle rapid add/remove flip-flops.
            # D60-01: a person holds at most ONE reaction, so taking that
            # one back leaves none - and the snapshot above can be stale
            # about the keys a replacement already cleared. (D78-1004: so
            # there is no "still holds another" test here.)
            if author and author != email:
                for n in _db().collection(NOTIFICATIONS_COLLECTION).where('post_id', '==', post_id).stream():
                    nd = n.to_dict() or {}
                    if (nd.get('type') == 'reaction' and nd.get('user_email') == author
                            and not nd.get('link')   # the post's own note; a photo's or a comment's carries a link
                            and (nd.get('actor_email') or '').lower() == email):
                        _db().collection(NOTIFICATIONS_COLLECTION).document(n.id).delete()
                        _live_note_gone(nd)   # D79-04
        else:
            # D60-01 (Required 2026-09-10: one reaction per person,
            # everywhere). Posts join comments: picking another spark REPLACES
            # the one you had, so the per-button summary can never disagree
            # with what a person actually holds.
            for _r2, _members in (post.get('reactions') or {}).items():
                if _r2 != reaction and isinstance(_members, list) and email in _members:
                    ref.update({f'reactions.{_r2}': _fx.ArrayRemove([email])})
            # D78-2645: a reaction given moves the post up Recent activity, in the same write
            ref.update(dict({f'reactions.{reaction}': _fx.ArrayUnion([email])}, **_fv_activity('reaction')))
            # D29-01: a reaction NOTIFIES its target, in the bell's lasting
            # list. D42-01: ONE note per person per post - a second spark
            # (or an add-remove-add flurry) never piles duplicates.
            if author and author != email:
                already = any(
                    (n.to_dict() or {}).get('type') == 'reaction'
                    and (n.to_dict() or {}).get('user_email') == author
                    and not (n.to_dict() or {}).get('link')
                    and ((n.to_dict() or {}).get('actor_email') or '').lower() == email
                    for n in _db().collection(NOTIFICATIONS_COLLECTION).where('post_id', '==', post_id).stream())
                # D78-001: the note quotes the post and opens it, so the
                # author hears it only while the post is still theirs to open.
                if not already and _post_visible_to(post, author):
                    actor = _user().get('name') or email
                    excerpt = quote_snip(post.get('title') or post.get('body'), 60)
                    notify(author, 'reaction', f'{actor} reacted to your post' + (f': “{excerpt}”' if excerpt else ''), post_id)
        _, fresh = _get_post(post_id)
        return jsonify({'success': True, 'reactions': (fresh or {}).get('reactions', {})})
    except Exception as e:
        _log(f'[FEED] react error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts/<post_id>/media/<mkey>/react', methods=['POST'])
def react_to_media(post_id, mkey):
    """D67-01 (Required: comment, react and reply on one photo): a
    reaction on ONE photo of a post, kept at media_reactions[mkey][reaction].
    One reaction per person per photo (D60); the post's author hears it
    once per person per photo, and taking it back takes the note along."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    reaction = (request.json or {}).get('reaction')
    reaction = reaction.strip() if isinstance(reaction, str) else ''
    if reaction not in ALLOWED_REACTIONS:
        return jsonify({'success': False, 'error': 'Pick one of the reactions BriteSide offers.'}), 400
    try:
        ref, post = _get_post(post_id)
        if not post or post.get('publish_at') or not _post_visible_to(post, email):
            return jsonify({'success': False, 'error': 'That post is members-only or no longer exists.'}), 404
        _mute = _post_voice_refusal(post, email)   # D78-1896
        if _mute:
            return _mute
        if mkey not in [media_key(u) for u in (post.get('media') or [])]:
            return jsonify({'success': False, 'error': 'That photo is no longer on its post.'}), 404
        held = (post.get('media_reactions') or {}).get(mkey) or {}
        author = (post.get('author_email') or '').lower()
        mlink = f'media:{post_id}:{mkey}'
        notes = lambda: [n for n in _db().collection(NOTIFICATIONS_COLLECTION).where('post_id', '==', post_id).stream()
                         if (n.to_dict() or {}).get('type') == 'reaction'
                         and (n.to_dict() or {}).get('user_email') == author
                         and (n.to_dict() or {}).get('link') == mlink
                         and ((n.to_dict() or {}).get('actor_email') or '').lower() == email]
        on = _react_intent()   # D78-1001
        if on is False and email not in (held.get(reaction) or []):
            pass   # D78-1001: already off, so taking it back again changes nothing
        elif email in (held.get(reaction) or []) and on is not True:
            ref.update({f'media_reactions.{mkey}.{reaction}': _fx.ArrayRemove([email])})
            if author and author != email:
                for n in notes():
                    _db().collection(NOTIFICATIONS_COLLECTION).document(n.id).delete()
                    _live_note_gone(n)   # D79-04
        else:
            for _r2, _members in held.items():
                if _r2 != reaction and isinstance(_members, list) and email in _members:
                    ref.update({f'media_reactions.{mkey}.{_r2}': _fx.ArrayRemove([email])})
            # D78-2645: a reaction on one of its photos is the post's activity too, in the same write
            ref.update(dict({f'media_reactions.{mkey}.{reaction}': _fx.ArrayUnion([email])}, **_fv_activity('reaction')))
            if author and author != email and not notes():
                actor = _user().get('name') or email
                notify(author, 'reaction', f'{actor} reacted to a photo in your post', post_id, link=mlink)
        _, fresh = _get_post(post_id)
        return jsonify({'success': True, 'reactions': ((fresh or {}).get('media_reactions') or {}).get(mkey, {})})
    except Exception as e:
        _log(f'[FEED] media react error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


# ---------------------------------------------------------------------------
# Comments
# ---------------------------------------------------------------------------

def _comment_moderator_role(post, email):
    """CM-1 (D78-2742): who moderates someone else's comment under this post,
    the very set that has always deleted one (D78-1907): an editor ('editor'),
    or an admin of the members-only group the post lives in ('group_admin');
    '' for everyone else. Hiding, unhiding and deleting ask this one test."""
    if not email:
        return ''
    if _is_editor():
        return 'editor'
    gid = (post or {}).get('group_id') or ''
    groups_mod = _deps.get('groups')
    if gid and groups_mod:
        g = groups_mod._load_group(gid)
        if g and email in (groups_mod.enrich(g, groups_mod._employees(), email).get('admins') or []):
            return 'group_admin'
    return ''


# CM-1 (D78-2742): what a reader is told about a hidden comment that still
# carries replies. The words, the author and the reactions never leave the
# server; the placeholder only says who hid it, by role.
_HIDDEN_STUB_KEYS = ('id', 'parent_id', 'media_key', 'created_at')


def _comments_for_viewer(items, post, email):
    """CM-1 (D78-2742, spec 5.5): a hidden comment is read in full by its
    author, by editors and by the post's group admins. Everyone else gets a
    bare placeholder {id, hidden, stub, hidden_by_role} in its place when it
    still holds replies they can see (the replies stay on the thread under
    it), and nothing at all when it holds none. Only its author and the
    moderators read the note left for the author; the author is never told
    which person hid it, only the role."""
    if not any(c.get('hidden') for c in items):
        return items
    role = _comment_moderator_role(post, email)

    def _sees(c):
        return not c.get('hidden') or bool(role) or (c.get('author_email') or '').lower() == email

    parents = set(c.get('parent_id') for c in items if c.get('parent_id') and _sees(c))
    out = []
    for c in items:
        if not c.get('hidden'):
            out.append(c)
        elif role:
            out.append(c)
        elif (c.get('author_email') or '').lower() == email:
            out.append({k: v for k, v in c.items() if k not in ('hidden_by', 'hidden_by_name')})
        elif c['id'] in parents:
            stub = {k: c.get(k) for k in _HIDDEN_STUB_KEYS}
            stub.update({'hidden': True, 'stub': True, 'hidden_by_role': c.get('hidden_by_role') or 'editor',
                         'body': '', 'media': [], 'reactions': {}})
            out.append(stub)
    return out


def _viewer_hidden_counts(posts, email):
    """CM-1 (D78-2742): a hidden comment is not counted for a reader who
    cannot see it. The post keeps a small map of its hidden comments
    (hidden_comments: {comment id: {a: author, m: media key}}); the count a
    reader is sent leaves out every one that is not theirs, on the post's
    own thread or on its photo. Editors and the post's group admins read
    the stored counts. The map itself never leaves the server."""
    ed = None
    for p in posts:
        hc = (p or {}).get('hidden_comments')
        if not isinstance(hc, dict) or not hc:
            if isinstance(p, dict):
                p.pop('hidden_comments', None)
            continue
        if ed is None:
            ed = bool(email) and _is_editor()
        p.pop('hidden_comments', None)
        if ed:
            continue
        ga = p.get('group_admin')
        if ga is None and p.get('group_id'):
            ga = _comment_moderator_role(p, email) == 'group_admin'   # a post read before its flags were set
        if ga:
            continue
        less, less_m = 0, {}
        for _cid, h in hc.items():
            h = h if isinstance(h, dict) else {}
            if (h.get('a') or '').lower() == email:
                continue
            if h.get('m'):
                less_m[h['m']] = less_m.get(h['m'], 0) + 1
            else:
                less += 1
        if less:
            p['comment_count'] = max(0, int(p.get('comment_count') or 0) - less)
        if less_m and isinstance(p.get('media_comment_counts'), dict):
            mcc = dict(p['media_comment_counts'])
            for mk, n in less_m.items():
                if mk in mcc:
                    mcc[mk] = max(0, int(mcc[mk] or 0) - n)
            p['media_comment_counts'] = mcc
    return posts


@feed_bp.route('/api/feed/posts/<post_id>/comments', methods=['GET'])
def list_comments(post_id):
    if not _db():
        return _no_db()
    try:
        _, gpost = _get_post(post_id)
        if not gpost or gpost.get('publish_at') or not _post_visible_to(gpost, _email()):
            # Same 404 as every other post door - missing, scheduled, or
            # walled (D30-R5).
            return jsonify({'success': False, 'error': 'That post is members-only or no longer exists.'}), 404
        ref = _post_ref(post_id)
        items = []
        # D84-B1-PRIVACY (R6): a photo an edit held keeps its comments, keyed to it, and only its poster reads them
        # while it is off the post (a held photo's thread is no part of the post anybody else sees)
        _shown_keys = set(media_key(u) for u in (gpost.get('media') or []))
        _poster = (gpost.get('author_email') or '').lower() == (_email() or '').lower()
        for snap in (ref.collection(COMMENTS_SUBCOLLECTION)
                     .order_by('created_at').stream()):
            item = snap.to_dict() or {}
            if item.get('media_key') and item['media_key'] not in _shown_keys and not _poster:
                continue
            item['id'] = snap.id
            items.append(item)
        return jsonify({'success': True, 'comments': _comments_for_viewer(items, gpost, _email())})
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
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    data = request.json or {}
    body = _clean_str(data.get('body') or '', COMMENT_MAX)
    cmedia = _clean_media(data.get('media'))[:4]
    if not body and not cmedia:
        return jsonify({'success': False, 'error': 'Write a comment first.'}), 400
    _fw = _face_wall(email, cmedia + _sent_media(data))   # D84 FC-1 (security C1): a photo waits for Photos of you
    if _fw:
        return _fw
    if _mod.check_text(body):
        return jsonify({'success': False, 'error': 'That comment breaks the house rules (vulgar or explicit language). Please rephrase.'}), 400
    try:
        ref, post = _get_post(post_id)
        if not post or post.get('publish_at') or not _post_visible_to(post, email):
            # Writing is gated exactly like reading (D30-R2): a post you
            # cannot see is a post you cannot comment on.
            return jsonify({'success': False, 'error': 'That post is members-only or no longer exists.'}), 404
        # D78-1896: and a post you only oversee is one you cannot speak on.
        _mute = _post_voice_refusal(post, email)
        if _mute:
            return _mute

        # D78-001: speaking a non-member's name under a members-only post is
        # refused exactly as the composer refuses it. The alternative was a
        # silent notification quoting a post that person can never open.
        gid_c = post.get('group_id') or ''
        groups_mod_c = _deps.get('groups')
        if gid_c and groups_mod_c and '@' in body:
            g_doc_c = groups_mod_c._load_group(gid_c)
            if g_doc_c:
                # D78-1905: an outsider is somebody who cannot OPEN the post,
                # the one test the mention notifier below uses. An editor
                # outside the group reads it, so naming them is not refused
                # with a sentence saying they cannot see it.
                outsiders_c = sorted(m for m in _mentioned_emails(body) if m != email and not _post_visible_to(post, m))
                if outsiders_c:
                    names_c = _names_list(sorted(outsiders_c, key=lambda o: _person_name(o).lower()))   # D78-1003
                    return jsonify({'success': False, 'code': 'nonmember_tag',
                                    'error': f'{names_c} {"is" if len(outsiders_c) == 1 else "are"} not in this group, so they cannot see this members-only post. Take the mention out, or message them directly.'}), 400

        parent_id = _clean_str(data.get('parent_id'), 80) or None   # D78-152
        if parent_id:
            psnap = ref.collection(COMMENTS_SUBCOLLECTION).document(parent_id).get()
            if not psnap.exists:
                return jsonify({'success': False, 'error': 'The comment you replied to is no longer there.'}), 404
            pdata = psnap.to_dict() or {}
            if pdata.get('hidden'):
                # CM-1 (D78-2742): a hidden comment takes no answer of its own (it shows no Reply door).
                # A reader cannot know it is there, so they are told what any missing comment tells them.
                if not (_comment_moderator_role(post, email) or (pdata.get('author_email') or '').lower() == email):
                    return jsonify({'success': False, 'error': 'The comment you replied to is no longer there.'}), 404
                return jsonify({'success': False, 'error': 'That comment is hidden, so it takes no replies.'}), 400
            if pdata.get('parent_id'):
                parent_id = pdata['parent_id']   # flatten to one level (a reply under a hidden comment stays on its thread)
        # D67-01: a comment on ONE photo carries that photo's media_key; a
        # reply lives where its parent lives, whatever the client sent.
        _mk_in = data.get('media_key')
        if _mk_in is not None and not isinstance(_mk_in, str):
            return jsonify({'success': False, 'error': 'That photo is no longer on its post.'}), 404
        mkey = (_mk_in or '').strip() or None
        if parent_id:
            mkey = pdata.get('media_key') or None
        if mkey and mkey not in [media_key(u) for u in (post.get('media') or [])]:
            return jsonify({'success': False, 'error': 'That photo is no longer on its post.'}), 404

        comment = {
            'author_email': email,
            'author_name': _user().get('name') or email.split('@')[0],
            'body': body,
            'media': cmedia,   # D29-03: stickers/photos ride comments too
            'parent_id': parent_id,
            'media_key': mkey,
            'reactions': {},
            'created_at': _now_iso(),
        }
        _, cref = ref.collection(COMMENTS_SUBCOLLECTION).add(comment)
        # A photo's comments are its own: they count on the photo, never in
        # the post's comment_count (the post's thread does not show them).
        # D78-2645: a comment or a reply (on the post or on one of its photos)
        # is activity, and its writer joins the post's commenters, in the same
        # write as its count.
        _act = _fv_activity('comment', email)
        if mkey:
            ref.update(dict({f'media_comment_counts.{mkey}': _fx.Increment(1)}, **_act))
            # The photo may have left the post while this comment was being
            # written (its retirement streamed the comments first): take the
            # comment and the count back instead of leaving an orphan, and the
            # activity it stamped with them.
            _, _now = _get_post(post_id)
            if mkey not in [media_key(u) for u in ((_now or {}).get('media') or [])]:
                cref.delete()
                _undo = {f'media_comment_counts.{mkey}': _fx.DELETE_FIELD,
                         'activity_at': post.get('activity_at') or _fx.DELETE_FIELD,
                         'activity_kind': post.get('activity_kind') or _fx.DELETE_FIELD}
                if email.lower() not in [str(x).lower() for x in (post.get('commenters') or [])]:
                    _undo['commenters'] = _fx.ArrayRemove([email.lower()])
                ref.update(_undo)
                return jsonify({'success': False, 'error': 'That photo is no longer on its post.'}), 404
        else:
            ref.update(dict({'comment_count': _fx.Increment(1)}, **_act))
        # A post from before Recent activity first learns its facts from every
        # comment it holds, this one included (once: activity_v marks it).
        if not post.get('activity_v'):
            _fv_heal_activity(ref, post)
        comment['id'] = cref.id

        # Notifications (all best-effort): post author, replied-to author, mentions.
        actor = comment['author_name']
        _pbt = quote_snip(body, 90)   # D78-1871: the comment is quoted on whole words
        tail = (': “' + _pbt + '”') if _pbt else ' with a sticker'   # D78-1886: whole words
        onwhat = 'a photo in your post' if mkey else 'your post'
        # CM-1 (D78-2739): Reply writes the @name of the person answered in the box, so whoever hears this
        # comment as its post's author or as the person answered hears no mention of it on top: one bell.
        told = set()

        def _told(who, ntype):
            pref_key = PREF_FOR_TYPE.get(ntype)
            if not (pref_key and _prefs_for((who or '').lower()).get(pref_key) is False):
                told.add((who or '').lower())   # a person who switched this kind off still hears the mention

        # D78-001: every note that quotes the comment passes its recipient
        # through the post's own walls first (somebody who has since left
        # the group must not be sent the words from inside it).
        if _post_visible_to(post, (post.get('author_email') or '').lower()):
            notify(post.get('author_email'), 'comment',
                   f'{actor} commented on {onwhat}{tail}', post_id, link=f'comment:{post_id}:{cref.id}')
            _told(post.get('author_email'), 'comment')
        notify_followers(post, 'comment', f'{actor} commented on {"a photo in " if mkey else ""}a post you follow{tail}', post_id)
        if parent_id:
            psnap = ref.collection(COMMENTS_SUBCOLLECTION).document(parent_id).get()
            pauthor = ((psnap.to_dict() or {}).get('author_email') if psnap.exists else '')
            if pauthor and pauthor != post.get('author_email') and _post_visible_to(post, pauthor.lower()):
                notify(pauthor, 'reply', f'{actor} replied to your comment{tail}', post_id, link=f'comment:{post_id}:{cref.id}')
                _told(pauthor, 'reply')
        # D78-001: a comment inherits its post's walls, so the post gates
        # each mentioned recipient.
        _notify_mentions(body, post_id, 'comment', comment_id=cref.id, post=post, told=told)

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
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    # D78-963: a reaction that is not a string meets the same 400 as an
    # unknown one, exactly as the post's own react route answers it.
    reaction = _clean_str((request.json or {}).get('reaction'), 40)
    if reaction not in ALLOWED_REACTIONS:
        return jsonify({'success': False, 'error': 'Pick one of the reactions BriteSide offers.'}), 400
    try:
        _, gpost = _get_post(post_id)
        if not gpost or gpost.get('publish_at') or not _post_visible_to(gpost, email):
            # A comment on a post you cannot see is a comment you cannot
            # touch (D30-R3) - same 404 as every other door.
            return jsonify({'success': False, 'error': 'That comment no longer exists.'}), 404
        _mute = _post_voice_refusal(gpost, email)   # D78-1896
        if _mute:
            return _mute
        cref = _post_ref(post_id).collection(COMMENTS_SUBCOLLECTION).document(comment_id)
        snap = cref.get()
        if not snap.exists:
            return jsonify({'success': False, 'error': 'That comment no longer exists.'}), 404
        cdoc = snap.to_dict() or {}
        if cdoc.get('hidden'):
            # CM-1 (D78-2742): a hidden comment shows no React door; a reader is told it is gone.
            if not (_comment_moderator_role(gpost, email) or (cdoc.get('author_email') or '').lower() == email):
                return jsonify({'success': False, 'error': 'That comment no longer exists.'}), 404
            return jsonify({'success': False, 'error': 'That comment is hidden, so it takes no reactions.'}), 400
        current = (cdoc.get('reactions') or {}).get(reaction, [])
        cauthor = (cdoc.get('author_email') or '').lower()
        clink = f'comment:{post_id}:{comment_id}'
        on = _react_intent()   # D78-1001
        if on is False and email not in current:
            pass   # D78-1001: already off, so taking it back again changes nothing
        elif email in current and on is not True:
            cref.update({f'reactions.{reaction}': _fx.ArrayRemove([email])})
            _thread_moved(_post_ref(post_id))   # D78-2895: every open copy of the thread hears it
            # D42-01: no reaction left on this comment = the note goes too.
            still = any(email in members for r2, members in (cdoc.get('reactions') or {}).items()
                        if r2 != reaction and isinstance(members, list))
            if cauthor and cauthor != email and not still:
                for n in _db().collection(NOTIFICATIONS_COLLECTION).where('post_id', '==', post_id).stream():
                    nd = n.to_dict() or {}
                    if (nd.get('type') == 'reaction' and nd.get('user_email') == cauthor
                            and nd.get('link') == clink
                            and (nd.get('actor_email') or '').lower() == email):
                        _db().collection(NOTIFICATIONS_COLLECTION).document(n.id).delete()
                        _live_note_gone(nd)   # D79-04
        else:
            # D44-30 (required): ONE reaction per person
            # on a comment - picking another replaces the old one.
            for _r2, _members in (cdoc.get('reactions') or {}).items():
                if _r2 != reaction and isinstance(_members, list) and email in _members:
                    cref.update({f'reactions.{_r2}': _fx.ArrayRemove([email])})
            cref.update({f'reactions.{reaction}': _fx.ArrayUnion([email])})
            _thread_moved(_post_ref(post_id))   # D78-2895: every open copy of the thread hears it
            # D29-01: comment reactions notify too - replies deep in a
            # thread included; the target hears it in the lasting bell.
            # D42-01: one note per person per comment, however many flips.
            if cauthor and cauthor != email:
                already = any(
                    (n.to_dict() or {}).get('type') == 'reaction'
                    and (n.to_dict() or {}).get('user_email') == cauthor
                    and (n.to_dict() or {}).get('link') == clink
                    and ((n.to_dict() or {}).get('actor_email') or '').lower() == email
                    for n in _db().collection(NOTIFICATIONS_COLLECTION).where('post_id', '==', post_id).stream())
                # D78-001: the note opens the post the comment lives under,
                # so it goes only to somebody who can still open it.
                if not already and _post_visible_to(gpost, cauthor):
                    actor = _user().get('name') or email
                    excerpt = quote_snip(cdoc.get('body'), 60)
                    notify(cauthor, 'reaction',
                           f'{actor} reacted to your comment' + (f': “{excerpt}”' if excerpt else ''),
                           post_id, link=clink)
        fresh = cref.get().to_dict() or {}
        return jsonify({'success': True, 'reactions': fresh.get('reactions', {})})
    except Exception as e:
        _log(f'[FEED] comment react error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts/<post_id>/comments/<comment_id>', methods=['PATCH'])
def edit_comment(post_id, comment_id):
    """Author-only comment edit (D30-R4; the house rule "edit or delete your
    own anytime" now tells the truth). Body {body[, media]}; re-moderated; stamps
    edited + updated_at. MSG-2 (D84-02): an edit may change what the comment
    carries too (its photos, videos, GIF or sticker, the add route's own
    _clean_media and cap of four); without a media key the media stays as posted."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    data = request.json or {}
    body = _clean_str(data.get('body') or '', COMMENT_MAX)
    new_media = _clean_media(data.get('media'))[:4] if isinstance(data.get('media'), list) else None
    if not body and not new_media:
        return jsonify({'success': False, 'error': 'Write a comment first.'}), 400
    if _mod.check_text(body):
        return jsonify({'success': False, 'error': 'That comment breaks the house rules (vulgar or explicit language). Please rephrase.'}), 400
    try:
        ref, post = _get_post(post_id)
        if not post or post.get('publish_at') or not _post_visible_to(post, email):
            return jsonify({'success': False, 'error': 'That post is members-only or no longer exists.'}), 404
        _mute = _post_voice_refusal(post, email)   # D78-1896: rewording is speaking too
        if _mute:
            return _mute
        cref = ref.collection(COMMENTS_SUBCOLLECTION).document(comment_id)
        snap = cref.get()
        if not snap.exists:
            return jsonify({'success': False, 'error': 'That comment no longer exists.'}), 404
        comment = snap.to_dict() or {}
        if comment.get('author_email') != email:
            return jsonify({'success': False, 'error': 'Only its author can edit this comment.'}), 403
        if new_media is not None:   # D84 FC-1 (security C1): an edit that adds a photo or a video waits for Photos of you too
            _fw = _face_wall(email, [u for u in new_media + _sent_media(data) if u not in (comment.get('media') or [])])
            if _fw:
                return _fw
        # D78-1440: the names this edit ADDS to the comment. The ones the old
        # words already mentioned were told when the comment was posted.
        new_mentions = sorted(m for m in _mentioned_emails(body)
                              if m not in _mentioned_emails(comment.get('body') or '') and m != email)
        # The comment composer's members-only wall (D78-001), for those names.
        gid_e = post.get('group_id') or ''
        groups_mod_e = _deps.get('groups')
        if gid_e and groups_mod_e and new_mentions:
            g_doc_e = groups_mod_e._load_group(gid_e)
            if g_doc_e:
                # D78-1905: outsiders are the people who cannot open the post.
                outsiders_e = [m for m in new_mentions if not _post_visible_to(post, m)]
                if outsiders_e:
                    names_e = _names_list(sorted(outsiders_e, key=lambda o: _person_name(o).lower()))
                    return jsonify({'success': False, 'code': 'nonmember_tag',
                                    'error': f'{names_e} {"is" if len(outsiders_e) == 1 else "are"} not in this group, so they cannot see this members-only post. Take the mention out, or message them directly.'}), 400
        _ts = _now_iso()
        _upd = {'body': body, 'edited': True, 'updated_at': _ts}
        if new_media is not None:
            _upd['media'] = new_media   # MSG-2 (D84-02): what the edit carries replaces what the comment carried
        cref.update(_upd)
        _thread_moved(ref)   # D78-2895: an open thread shows the new words without waiting for its count to move
        comment.update(dict(_upd, id=comment_id))
        if comment.get('hidden'):
            # CM-1 (D78-2742, the critic's CM1-E2): its author may still reword a hidden comment. It stays
            # hidden, and whoever hid it is told and lands on it, where Unhide waits in its dots. The
            # names a hidden comment adds hear nothing: they could not open it.
            new_mentions = []
            _hider = (comment.get('hidden_by') or '').lower()
            if _hider and _hider != email and _post_visible_to(post, _hider):
                notify(_hider, 'report', f'{comment.get("author_name") or _user().get("name") or email} edited the comment you hid.',
                       post_id, link=f'comment:{post_id}:{comment_id}')
            comment = {k: v for k, v in comment.items() if k not in ('hidden_by', 'hidden_by_name')}
        if new_mentions:
            _actor = comment.get('author_name') or _user().get('name') or email
            # D78-1886: whole words
            _excerpt = quote_snip(body, 90)   # D78-1871
            for m in new_mentions:
                if _post_visible_to(post, m):
                    notify(m, 'mention', f'{_actor} mentioned you in a comment: “{_excerpt}”', post_id,
                           link=f'comment:{post_id}:{comment_id}')
        return jsonify({'success': True, 'comment': comment})
    except Exception as e:
        _log(f'[FEED] edit_comment error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts/<post_id>/comments/<comment_id>', methods=['DELETE'])
def delete_comment(post_id, comment_id):
    if not _db():
        return _no_db()
    try:
        ref, post = _get_post(post_id)
        if not post:
            return jsonify({'success': False, 'error': 'That post is members-only or no longer exists.'}), 404
        cref = ref.collection(COMMENTS_SUBCOLLECTION).document(comment_id)
        snap = cref.get()
        if not snap.exists:
            return jsonify({'success': False, 'error': 'That comment no longer exists.'}), 404
        comment = snap.to_dict() or {}
        email = _email()
        if not (email and comment.get('author_email') == email) and not _is_editor():
            # D78-1907: a group's admins moderate the comments under their
            # group's posts exactly as they moderate the posts (delete_post's
            # own group_admin test), the way a Facebook or Slack group admin
            # does. The audit row below records who removed what.
            gid_d = post.get('group_id') or ''
            groups_mod_d = _deps.get('groups')
            g_d = groups_mod_d._load_group(gid_d) if (gid_d and groups_mod_d and email) else None
            if not (g_d and email in (groups_mod_d.enrich(g_d, groups_mod_d._employees(), email).get('admins') or [])):
                return jsonify({'success': False, 'error': "Only the author, an editor or the group's admins can delete this comment."}), 403
        removed = 1
        removed_ids = [comment_id]
        cref.delete()
        # Replies to a deleted comment go with it (no orphans, exact count).
        for rep in ref.collection(COMMENTS_SUBCOLLECTION).where('parent_id', '==', comment_id).stream():
            rep.reference.delete()
            removed_ids.append(rep.id)
            removed += 1
        _mk = comment.get('media_key')
        if _mk:
            if _mk in [media_key(u) for u in (post.get('media') or [])]:
                ref.update({f'media_comment_counts.{_mk}': _fx.Increment(-removed)})
        else:
            ref.update({'comment_count': _fx.Increment(-removed)})
        # CM-1 (D78-2742): a hidden comment that leaves takes its place in the post's map of hidden ones
        # (the counts a reader is sent leave it out), and its open reports close with it (D78-964's rule
        # for a deleted post, for a comment).
        _hc = post.get('hidden_comments') if isinstance(post.get('hidden_comments'), dict) else {}
        for _gone in removed_ids:
            if _gone in _hc:
                ref.update({f'hidden_comments.{_gone}': _fx.DELETE_FIELD})
        _close_reports_for_deleted_comments(post_id, removed_ids)
        # D33-07 (the deletion requirement): every bell entry pointing at
        # the deleted comment thread goes with it - a notification must
        # never lead to a hole. Comment-family notifications carry
        # link 'comment:<post>:<comment>' (D30-R4), so the match is exact.
        tails = set(':' + cid for cid in removed_ids)
        for n in _db().collection(NOTIFICATIONS_COLLECTION).where('post_id', '==', post_id).stream():
            lk = (n.to_dict() or {}).get('link') or ''
            if any(lk.endswith(t) for t in tails):
                n.reference.delete()
                _live_note_gone(n)   # D79-04
        # And the audit keeps the record (self-deletes included), with a
        # snippet for investigations.
        groups_mod = _deps.get('groups')
        if groups_mod:
            groups_mod.log_action(post.get('group_id') or 'platform', 'comment_deleted', _post_label(post),
                                  (comment.get('body') or '')[:120], target_id=post_id)
        return jsonify({'success': True, 'removed': removed, 'media_key': _mk})
    except Exception as e:
        _log(f'[FEED] delete_comment error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


# CM-1 (D78-2742): the words a hidden comment's author is told, by who hid it.
_HIDER_WORD = {'editor': 'An editor', 'group_admin': 'A group admin'}
COMMENT_HIDE_REASON_MAX = 200


def _comment_for_moderation(post_id, comment_id):
    """CM-1: the shared walls of the hide, unhide and report doors. Answers
    (post, post_ref, comment_ref, comment, None) or (.., refusal)."""
    email = _email()
    if not email:
        return None, None, None, None, (jsonify({'success': False, 'error': 'Sign in to continue.'}), 401)
    if not _valid_id(post_id) or not _valid_id(comment_id):
        return None, None, None, None, (jsonify({'success': False, 'error': _BAD_ID}), 400)
    ref, post = _get_post(post_id)
    if not post or post.get('publish_at') or not _post_visible_to(post, email):
        return None, None, None, None, (jsonify({'success': False, 'error': 'That post is members-only or no longer exists.'}), 404)
    cref = ref.collection(COMMENTS_SUBCOLLECTION).document(comment_id)
    snap = cref.get()
    if not snap.exists:
        return post, ref, None, None, (jsonify({'success': False, 'error': 'That comment no longer exists.'}), 404)
    return post, ref, cref, (snap.to_dict() or {}), None


def _comment_hide_write(post_id, post, ref, cref, comment, comment_id, reason, note, role, report_id=''):
    """CM-1 (D78-2742): one hide, whichever door asked (the comment's own
    menu, or an editor's action on a report of it). The comment keeps every
    word; it is marked hidden with why, by whom and in which role, the
    post's map of hidden comments takes it (so the counts a reader is sent
    leave it out), the notes that would lead a reader into a comment they
    can no longer see leave the bells (D33-07's no-hole rule; its author's
    own stay), and its author is told, by role, and lands on it."""
    email = _email()
    author = (comment.get('author_email') or '').lower()
    cref.update({'hidden': True, 'hidden_reason': reason, 'hidden_note': note, 'hidden_by': email,
                 'hidden_by_name': _user().get('name') or email, 'hidden_by_role': role,
                 'hidden_at': _now_iso(), 'hidden_by_report': report_id or ''})
    ref.update({f'hidden_comments.{comment_id}': {'a': author, 'm': comment.get('media_key') or ''}, 'thread_rev': _fx.Increment(1)})   # D78-2895
    try:
        tail = ':' + comment_id
        for n in _db().collection(NOTIFICATIONS_COLLECTION).where('post_id', '==', post_id).stream():
            nd = n.to_dict() or {}
            if (nd.get('link') or '').endswith(tail) and (nd.get('user_email') or '').lower() != author:
                n.reference.delete()
                _live_note_gone(nd)
    except Exception as e:
        _log(f'[FEED] hidden comment note sweep failed (non-fatal): {e}')
    if author and _post_visible_to(post, author):
        notify(author, 'report', f'{_HIDER_WORD.get(role, "An editor")} hid your comment: {close_sentence(_reason_to_author(reason))}',
               post_id, link=f'comment:{post_id}:{comment_id}')
    groups_mod = _deps.get('groups')
    if groups_mod:
        groups_mod.log_action(post.get('group_id') or 'platform', 'comment_hidden', _post_label(post),
                              _clean_str(reason + (': ' + note if note else ''), 300), target_id=post_id)


def _comment_unhide_write(post_id, post, ref, cref, comment, comment_id, note=''):
    """CM-1 (D78-2742): the comment shows for everyone again, its author is
    told, and the record keeps who restored it."""
    email = _email()
    cref.update({'hidden': False, 'hidden_reason': '', 'hidden_note': '', 'hidden_by': '', 'hidden_by_name': '',
                 'hidden_by_role': '', 'hidden_at': '', 'hidden_by_report': '',
                 'restored_by': email, 'restored_at': _now_iso()})
    ref.update({f'hidden_comments.{comment_id}': _fx.DELETE_FIELD, 'thread_rev': _fx.Increment(1)})   # D78-2895
    author = (comment.get('author_email') or '').lower()
    if author and _post_visible_to(post, author):
        notify(author, 'report', 'Your comment is visible again.', post_id, link=f'comment:{post_id}:{comment_id}')
    groups_mod = _deps.get('groups')
    if groups_mod:
        groups_mod.log_action(post.get('group_id') or 'platform', 'comment_unhidden', _post_label(post),
                              _clean_str(note or (comment.get('body') or '')[:120], 300), target_id=post_id)


@feed_bp.route('/api/feed/posts/<post_id>/comments/<comment_id>/hide', methods=['POST'])
def hide_comment(post_id, comment_id):
    """CM-1 (D78-2742, spec 5.4 and 5.5): an editor, or an admin of the
    post's group, hides someone else's comment with a reason (the reason
    dialog's, D79-24) and an optional note its author reads. A reader stops
    seeing it (a placeholder stays when it carries replies); its author and
    the moderators see it dimmed with why. Open reports on it close with
    the decision. {reason, note}."""
    if not _db():
        return _no_db()
    body = request.get_json(silent=True) or {}
    reason = _clean_str(body.get('reason'), COMMENT_HIDE_REASON_MAX)
    note = _clean_str(body.get('note'), 600)
    try:
        post, ref, cref, comment, refusal = _comment_for_moderation(post_id, comment_id)
        if refusal:
            return refusal
        email = _email()
        role = _comment_moderator_role(post, email)
        if not role:
            return jsonify({'success': False, 'error': "Only an editor or this group's admins can hide a comment."}), 403
        if (comment.get('author_email') or '').lower() == email:
            return jsonify({'success': False, 'error': 'This is your own comment. Delete it instead.'}), 400
        if not reason:
            return jsonify({'success': False, 'error': 'Pick a reason for hiding it.'}), 400
        if comment.get('hidden'):
            return jsonify({'success': True, 'already': True, 'hidden_by_role': comment.get('hidden_by_role') or 'editor'})
        _comment_hide_write(post_id, post, ref, cref, comment, comment_id, reason, note, role)
        # The decision covers the comment, so the reports still open on it close with it (D78-003's rule).
        for osnap in _db().collection(REPORTS_COLLECTION).where('post_id', '==', post_id).stream():
            od = osnap.to_dict() or {}
            if od.get('comment_id') == comment_id and (od.get('status') or 'open') == 'open':
                _db().collection(REPORTS_COLLECTION).document(osnap.id).update({
                    'status': 'actioned', 'resolved_by': email, 'resolved_at': _now_iso(), 'closed_at': _now_iso(),
                    'note': f'Closed when {_user().get("name") or email} hid the comment.',
                    'last_handler': (od.get('handler') or '').lower(), 'last_handler_name': od.get('handler_name') or ''})
                _live_mark('reports', 'desk')
        return jsonify({'success': True, 'hidden_by_role': role})
    except Exception as e:
        _log(f'[FEED] hide_comment error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts/<post_id>/comments/<comment_id>/unhide', methods=['POST'])
def unhide_comment(post_id, comment_id):
    """CM-1 (D78-2742): an editor, or an admin of the post's group, shows a
    hidden comment to everyone again; its author is told. {note} optional."""
    if not _db():
        return _no_db()
    body = request.get_json(silent=True) or {}
    note = _clean_str(body.get('note'), 600)
    try:
        post, ref, cref, comment, refusal = _comment_for_moderation(post_id, comment_id)
        if refusal:
            return refusal
        if not _comment_moderator_role(post, _email()):
            return jsonify({'success': False, 'error': "Only an editor or this group's admins can restore a hidden comment."}), 403
        if not comment.get('hidden'):
            return jsonify({'success': True, 'already': True})
        _comment_unhide_write(post_id, post, ref, cref, comment, comment_id, note)
        return jsonify({'success': True})
    except Exception as e:
        _log(f'[FEED] unhide_comment error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/posts/<post_id>/comments/<comment_id>/report', methods=['POST'])
def report_comment(post_id, comment_id):
    """CM-1 (D78-2743, spec 5.4 and 5.5): a teammate reports someone else's
    comment against the house rules, with report_post's reasons. Like a post
    report it never hides anything by itself (the standing reports ruling);
    it is kept with the post's reports, carrying comment_id and the words as
    they were reported, every editor is told, and the Team desk shows it as
    a comment with a door to it. One open report per person per comment
    (D78-1000's rule): a repeat adds its words to the first. {reason, detail}."""
    if not _db():
        return _no_db()
    body = request.get_json(silent=True) or {}
    reason = _clean_str(body.get('reason'), 80)
    detail = _clean_str(body.get('detail'), 600)
    try:
        post, ref, cref, comment, refusal = _comment_for_moderation(post_id, comment_id)
        if refusal:
            return refusal
        email = _email()
        mine = (comment.get('author_email') or '').lower() == email
        if comment.get('hidden') and not (mine or _comment_moderator_role(post, email)):
            return jsonify({'success': False, 'error': 'That comment no longer exists.'}), 404   # never confirm a hidden one
        if mine:
            return jsonify({'success': False, 'error': 'This is your own comment, so there is nothing to report. You can edit or delete it.'}), 400
        if reason not in REPORT_REASONS:
            return jsonify({'success': False, 'error': 'Pick a reason from the list.'}), 400
        for osnap in _db().collection(REPORTS_COLLECTION).where('post_id', '==', post_id).stream():
            od = osnap.to_dict() or {}
            if (od.get('comment_id') == comment_id and (od.get('source') or 'user') == 'user'
                    and (od.get('reporter') or '').lower() == email and (od.get('status') or 'open') == 'open'):
                patch = {'reason': reason, 'updated_at': _now_iso()}
                old_detail = od.get('detail') or ''
                if detail and detail not in old_detail:
                    patch['detail'] = ((old_detail + '\n\n') if old_detail else '') + detail
                _db().collection(REPORTS_COLLECTION).document(osnap.id).update(patch)
                return jsonify({'success': True, 'already': True, 'report_id': osnap.id})
        cbody = comment.get('body') or ''
        doc = {
            'post_id': post_id, 'post_author': post.get('author_email'), 'comment_id': comment_id,
            'comment_author': (comment.get('author_email') or '').lower(),
            'comment_author_name': comment.get('author_name') or '',
            'comment_media_key': comment.get('media_key') or '',
            'reporter': email, 'reporter_name': _user().get('name') or email, 'reason': reason, 'detail': detail,
            'source': 'user', 'status': 'open', 'created_at': _now_iso(),
            # The words as they were reported (D78-965's plain excerpt), so an edit made after cannot hide what was reported.
            'excerpt': quote_snip(cbody, 140) if cbody else ('A sticker or a photo' if comment.get('media') else ''),
        }
        _, rref = _db().collection(REPORTS_COLLECTION).add(doc)
        for ed in _deps.get('editor_emails', lambda: [])():
            notify(ed, 'report', f'{doc["reporter_name"]} reported a comment: {close_sentence(reason)}', post_id,
                   link='desk:report__' + rref.id)
        return jsonify({'success': True, 'report_id': rref.id})
    except Exception as e:
        _log(f'[FEED] report_comment error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


# ---------------------------------------------------------------------------
# Manual seed + directory
# ---------------------------------------------------------------------------

@feed_bp.route('/api/feed/seed', methods=['POST'])
def manual_seed():
    """Editor-only manual run of the daily seeder (birthdays, milestones,
    welcome posts; D78-1004). Idempotent
    (auto_key), so re-running is always safe."""
    if not _db():
        return _no_db()
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Only editors can do this.'}), 403
    try:
        created = run_seed()
        return jsonify({'success': True, 'created': created})
    except Exception as e:
        _log(f'[FEED] manual_seed error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


# D78-2106: the metrics scan reads every post and both newsletter queues,
# so it runs at most once per METRICS_FRESH_S per process, whoever asks and
# however often the page is opened; every editor sees the same figures, and
# the answer carries `as_of`, the moment they were counted, which the page
# prints under them.
METRICS_FRESH_S = 5 * 60
_METRICS_CACHE = {'at': 0.0, 'payload': None}


@feed_bp.route('/api/feed/metrics', methods=['GET'])
def feed_metrics():
    """Editor-only success-measure baselines from the platform proposal:
    distinct posters per month, share of issue items sourced from the feed,
    post volume by category, and the current Stand queue size. Computed by
    scanning collections, no denormalized state; at most once every five
    minutes per process (D78-2106), stamped with `as_of`."""
    if not _db():
        return _no_db()
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Only editors can do this.'}), 403
    _cached = _METRICS_CACHE.get('payload')
    if _cached and _time_mod.time() - _METRICS_CACHE['at'] < METRICS_FRESH_S:
        return jsonify(_cached)
    try:
        months = {}          # 'YYYY-MM' -> {'posts': n, 'posters': set()}
        categories = {}
        stand_queued = 0
        for snap in _db().collection(POSTS_COLLECTION).stream():
            p = snap.to_dict() or {}
            month = (p.get('created_at') or '')[:7]
            author = (p.get('author_email') or '').lower()
            cat = p.get('category') or 'general'
            if cat not in ALL_CATEGORIES and cat not in AUTO_CATEGORIES:
                cat = 'general'   # D78-2887: a word only the store holds counts as General, as its card reads
            categories[cat] = categories.get(cat, 0) + 1
            if p.get('stand') and (p['stand'] or {}).get('queued'):
                stand_queued += 1
            if not month:
                continue
            m = months.setdefault(month, {'posts': 0, 'posters': set(),
                                          'comments': 0, 'reactions': 0,
                                          'cats': {}, 'authors': {}})
            m['posts'] += 1
            m['comments'] += int(p.get('comment_count') or 0) + sum(int(v or 0) for v in (p.get('media_comment_counts') or {}).values())
            m['reactions'] += sum(len(v or []) for v in (p.get('reactions') or {}).values())
            m['reactions'] += sum(len(v or []) for rx in (p.get('media_reactions') or {}).values() for v in (rx or {}).values())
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
        payload = {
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
            'as_of': _now_iso(),   # D78-2106
        }
        _METRICS_CACHE.update({'at': _time_mod.time(), 'payload': payload})
        return jsonify(payload)
    except Exception as e:
        _log(f'[FEED] metrics error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/celebrations', methods=['GET'])
def celebrations():
    """The celebrations rail: upcoming birthdays (2 days ahead), today's, and
    belated ones (past 5 days), each only while the viewer has NOT greeted it
    yet (a coming one is greeted early when its card is already up,
    requirements of 2026-10-16, 2.5). Greeting is
    detected by any comment the viewer left on the celebration post (Send
    wishes writes a comment, so both paths are caught). Anniversaries show
    upcoming/day-of for everyone; PAST ones only for the people who may
    start the post: the person's manager or a platform admin (D78-1442)."""
    if not _db():
        return _no_db()
    viewer = _email()
    try:
        today = _deps['now']().date()

        posts_by_key = {}
        for snap in _db().collection(POSTS_COLLECTION).where('category', 'in', ['birthday', 'milestone']).stream():
            d = snap.to_dict() or {}
            _heal_frozen_today(snap.reference, d)   # D78-1446
            if d.get('category') == 'birthday' and d.get('auto_key') and not d.get('hidden'):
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
        # D78-1442: the viewer's standing is one question per request, not
        # one per teammate on the roster.
        viewer_admin = bool(viewer) and _viewer_true_admin()
        # D78-1445: the cheers are read ONCE per request, bounded to the
        # years a nearest occurrence can fall in, and only when some row
        # needs them: {(celebrant, year): set(senders)}. The rail used to
        # stream the whole collection again for every anniversary on it.
        _cheers = {}
        def cheers_for(celebrant, year):
            if 'loaded' not in _cheers:
                _cheers['loaded'] = {}
                for c in (_db().collection(CHEERS_COLLECTION)
                          .where('year', 'in', [today.year - 1, today.year, today.year + 1]).stream()):
                    cd = c.to_dict() or {}
                    _cheers['loaded'].setdefault((cd.get('celebrant'), cd.get('year')), set()).add((cd.get('from') or '').lower())
            return _cheers['loaded'].get((celebrant, year), set())

        for emp in employees:
            email = (emp.get('email') or '').strip().lower()
            name = emp.get('name') or email.split('@')[0]
            bm, bd = _as_int(emp.get('birthday_month')), _as_int(emp.get('birthday_day'))
            if bm and bd and email != viewer and not emp.get('hide_birthday'):
                # D78-122: the NEAREST
                # occurrence, so the two-day look-ahead and the five-day
                # belated window read across 31 December the way they read
                # across any other pair of days.
                bdate = nearest_annual(today, bm, bd)
                if bdate:
                    delta = (bdate - today).days
                    b_year = bdate.year
                    post_id = None
                    for key, pid in posts_by_key.items():
                        if key.endswith(f'-{b_year}') and email in key[len('birthday-'):-len(f'-{b_year}')].split('+'):
                            post_id = pid
                            break
                    row = {'name': name, 'email': email, 'photo_url': emp.get('photo_url', ''),
                           'date': bdate.isoformat(), 'post_id': post_id}
                    # Requirements of 2026-10-16, 2.5: a coming birthday whose card is already
                    # up and that the viewer has greeted leaves the rail like
                    # today's, so a lit Send wishes always waits on them.
                    if 0 < delta <= 2:
                        if not viewer_greeted(post_id, email):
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
                # D78-122 / D78-123: the same nearest
                # occurrence rule, and the years counted from THAT
                # occurrence's own year, so a January anniversary read in
                # December names the right number - and the cheer is keyed
                # by the same year, so a cheer sent in December is not
                # counted as a different year's.
                adate = nearest_annual(today, am, ad)
                if adate:
                    adelta = (adate - today).days
                    a_year = adate.year
                    years = a_year - ay
                    if years > 0:
                        is_manager = bool(viewer) and managers.get(email) == viewer
                        # D78-1442: the past days of the window reach the
                        # same people the write route admits (the manager
                        # or a platform admin), so nobody with the standing
                        # to start the post is left without the door.
                        if 0 <= adelta <= 2 or ((is_manager or viewer_admin) and -5 <= adelta < 0):
                            _senders = cheers_for(email, a_year)
                            my_ch = bool(viewer) and viewer in _senders
                            ch_n = len(_senders)
                            # D57-03 (required): the celebrant's own manager or
                            # a platform admin may START the post, in their
                            # own words - and only while none exists.
                            existing = anniversary_post_id(email, a_year)
                            annivs.append({'name': name, 'email': email,
                                           'photo_url': emp.get('photo_url', ''),
                                           'date': adate.isoformat(), 'years': years,
                                           'in_days': adelta, 'past': adelta < 0,
                                           'cheered': my_ch, 'cheer_count': ch_n,
                                           'post_id': existing,
                                           'can_post': bool(not existing and adelta <= 0 and (is_manager or viewer_admin))})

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
    return dm_thread_id(a, b)   # D79-26: one definition, in backend/common.py


def _roster_has(email):
    email = (email or '').strip().lower()
    if not email:
        return False
    try:
        return any((e.get('email') or '').strip().lower() == email and e.get('active') is not False
                   for e in _deps['list_employees']())
    except Exception:
        return False


def _roster_name(email):
    """Somebody's display name from the directory; their address when the
    roster has no name for them, so a sentence never goes blank."""
    email = (email or '').strip().lower()
    if not email:
        return ''
    try:
        for e in _deps['list_employees']():
            if (e.get('email') or '').strip().lower() == email:
                return e.get('name') or email
    except Exception:
        pass
    return email


def _read_key(email):
    """Emails as Firestore map keys: dots are path separators, so sanitize."""
    return (email or '').replace('@', '_at_').replace('.', '_')


# D79-25 and D79-30 support: how far a person has read, THREAD BY THREAD. A
# group conversation holds several threads, and opening one of them is not
# reading the others. `reads_topic: {readkey: {thread key: iso}}` marks each
# thread a person opened; `reads: {readkey: iso}` stays the whole-conversation
# mark (a direct message, a desk ticket, a conversation opened without naming
# a thread, and every read made before D79), and a thread's mark is never
# older than it, so old documents heal with no migration. `topic_at: {thread
# key: iso}` is when each thread last received a message, so a count reads
# messages only when some thread holds something newer than its mark.
_UNREAD_CAP = 10      # the badge says "9+" past nine: counting to ten is enough (D21-09)
_UNREAD_SCAN = 40     # the most messages one count ever reads (the D21-09 bound)


def _topic_key(topic):
    """D79-25: the key a thread is filed under in `reads_topic` and
    `topic_at`. A thread's name is words people typed, and a stored field
    path takes letters, digits and underscores only (D78-386), so the key is
    a digest of the name, never the name."""
    return 't' + hashlib.sha1(((topic or '').strip() or 'General').encode('utf-8')).hexdigest()[:16]


def _topic_names(thread):
    """{lower-case name: stored name} for a group conversation's threads,
    General always among them (the D52 read-side guarantee)."""
    return dict((x.lower(), x) for x in _with_general((thread or {}).get('topics'), 'group'))


def _canon_topic(thread, topic):
    """D79-25: the stored spelling of the thread `topic` names ('' and any
    case of 'general' are General, D78-969), or None when the conversation
    has no thread of that name."""
    return _topic_names(thread).get(((topic or '').strip() or 'General').lower())


def _read_marks(thread, email):
    """D79-25: {thread name: when this person last read it}. A direct
    message has one mark, filed under General. A group conversation gives
    every thread the later of its own mark and the conversation's."""
    rk = _read_key(email)
    conv = ((thread.get('reads') or {}).get(rk)) or ''
    if thread.get('kind') != 'group':
        return {'General': conv}
    own = ((thread.get('reads_topic') or {}).get(rk)) or {}
    own = own if isinstance(own, dict) else {}
    return dict((tp, max(own.get(_topic_key(tp)) or '', conv))
                for tp in _with_general(thread.get('topics'), 'group'))


def _count_unread(newest_first, thread, email, marks, open_topics):
    """D79-25: {thread name: messages others sent after this person's mark on
    that thread}, from messages streamed NEWEST FIRST. The same messages are
    read once and grouped by thread: a thread closes once the stream passes
    its mark or its count reaches the cap, and the stream stops when every
    thread is closed. A message waiting to be sent, the "started this group
    conversation" row (D78-1008) and a message taken back (D78-1421) are
    never news, nor is anything the person sent themselves."""
    is_group = thread.get('kind') == 'group'
    names = _topic_names(thread) if is_group else {}
    open_ = set(open_topics)
    counts = {}
    for d in newest_first:
        if not open_:
            break
        at = d.get('created_at') or ''
        for tp in [x for x in open_ if at <= marks.get(x, '')]:
            open_.discard(tp)   # newest first: everything after this is already read
        if is_group:
            raw = (d.get('topic') or '').strip() or 'General'
            tp = names.get(raw.lower(), raw)
        else:
            tp = 'General'
        if tp not in open_:
            continue
        if d.get('deliver_at') and not d.get('delivered'):
            continue   # not yet sent as far as anyone but its sender knows
        if d.get('opener') or d.get('unsent'):
            continue
        if (d.get('from') or '') == email:
            continue
        if (d.get('from') or '') == SYSTEM_AUTHOR_EMAIL:
            # D78-2426 (TS-B2): BriteSide's own rows (a ticket archived after
            # 30 quiet days, moved back to the inbox, a reminder going off)
            # are never news to read: the bell carries what matters, and an
            # old closed ticket must not light up as unread when it archives.
            continue
        counts[tp] = counts.get(tp, 0) + 1
        if counts[tp] >= _UNREAD_CAP:
            open_.discard(tp)
    return counts


def _topic_at_patch(thread, topic, when):
    """D79-25: the `topic_at` entry a new message in `topic` writes. The
    first time a conversation gains the map, every thread it already has is
    filed at the conversation's last activity, so a message sent before the
    map existed is never taken for read. Updates `thread` in place, so a
    second message in the same request does not re-file the first."""
    patch = {}
    cur = thread.get('topic_at') if isinstance(thread.get('topic_at'), dict) else None
    if not cur:
        was = thread.get('updated_at') or ''
        if was:
            for tp in _with_general(thread.get('topics'), 'group'):
                patch[_topic_key(tp)] = was
    patch[_topic_key(topic)] = when
    thread['topic_at'] = dict(cur or {}, **patch)
    return patch


def _activity_meta(tid, thread, at, topic='General'):
    """D79-25: what a row landing in `topic` at `at` writes on the
    conversation's document: `updated_at`, and for a group conversation
    the thread's last-message stamp, so the per-thread count sees it. One
    writer for the centred action rows (membership, the admin hand-over)
    and the message paths, so no row can land unseen. `thread` may be None;
    it is read then."""
    if thread is None:
        thread = _db().collection(CHATS_COLLECTION).document(tid).get().to_dict() or {}
    meta = {'updated_at': at}
    _heal_kind(tid, thread)
    if thread.get('kind') == 'group' or tid.startswith('gchat__'):
        meta['topic_at'] = _topic_at_patch(thread, topic, at)
    return meta


def _unread_by_topic(tid, thread, email):
    """D79-25: {thread name: n} of what this person has not read here, capped
    at ten a thread. BOUNDED (D21-09): nothing is read when no thread holds a
    message newer than its mark, and never more than _UNREAD_SCAN messages
    otherwise, in one query newer than the oldest open mark."""
    marks = _read_marks(thread, email)
    upd = thread.get('updated_at') or ''
    if thread.get('kind') != 'group':
        if thread.get('last_from') == email:
            return {}
        if marks['General'] and upd <= marks['General']:
            return {}
        open_ = {'General'}
    else:
        tat = thread.get('topic_at') if isinstance(thread.get('topic_at'), dict) else {}
        last_msg = max([v for v in tat.values() if isinstance(v, str)] or [''])

        def _active(tp):
            if not tat:
                return upd   # a conversation from before the map: judged by its last activity
            at = tat.get(_topic_key(tp)) or ''
            if tp == 'General' and upd > last_msg:
                at = max(at, upd)   # a bump the map did not see (an older writer) lands in General
            return at
        open_ = set(tp for tp, mk in marks.items() if _active(tp) > mk)
    if not open_:
        return {}
    floor = min(marks[tp] for tp in open_)
    q = _db().collection(f'{CHATS_COLLECTION}/{tid}/messages')
    if floor:
        q = q.where('created_at', '>', floor)
    scan = q.order_by('created_at', direction=_fx.Query.DESCENDING).limit(_UNREAD_SCAN).stream()
    return _count_unread(((m.to_dict() or {}) for m in scan), thread, email, marks, open_)


def _thread_unread(tid, thread, email):
    """How many messages in this conversation arrived after the viewer last
    read them: the sum of its threads' counts (D79-25), so the list's number
    always equals what the threads show. BOUNDED (D21-09): see
    _unread_by_topic."""
    return sum(_unread_by_topic(tid, thread, email).values())


def _is_handmade(tid, t):
    """D79-26: a group chat people made by hand (backend/common.py
    is_handmade_group, with this module's ticket test)."""
    return is_handmade_group(tid, t, _is_ticket_thread)


def _heal_kind(tid, t):
    """D79-26 read-side heal (the D52 law): a hand-made group chat stored
    without `kind` (written before the field existed, or rebuilt by hand) is
    read as the group it is, everywhere: the lists, the pane, rename,
    members, leaving, the picture and threads. Nothing is written here; `t`
    changes in place and is returned. The write doors persist the kind the
    first time they touch such a document."""
    if isinstance(t, dict) and t.get('kind') != 'group' and _is_handmade(tid, t):
        t['kind'] = 'group'
    return t


def _gchat_group(tid):
    """gchat__<gid> -> the live group dict, or None."""
    if not tid.startswith('gchat__'):
        return None
    groups_mod = _deps.get('groups')
    if not groups_mod:
        return None
    return groups_mod._load_group(tid[len('gchat__'):])


# D78-2104: THE membership of a group page's chat (gchat__<gid>) is the
# group's live roster, read here. The `participants` array stored on the
# chat's shell document is only a snapshot from when the chat was opened or
# a thread was added: removing a member (groups.remove_member), a person
# leaving, or a department move never rewrites it. Every reader that decides
# who is in, who is told or who may search reads this function (chat_react,
# chat_photo, chat_topic, chat_messages, chat_send, the list, the search,
# the scheduled-message sweep), never the stored array.
def _gchat_members(gid):
    groups_mod = _deps.get('groups')
    g = groups_mod._load_group(gid)
    if not g:
        return []
    eg = groups_mod.enrich(g, groups_mod._employees(), '')
    return sorted(set((eg.get('members') or []) + (eg.get('admins') or [])))


def _hidden_sched(d, email):
    """D78-147: a scheduled message that has not fired exists for its sender
    alone. ONE test, called by every reader of a thread's messages - the
    pane, the search, a deleted thread's preview fallback - so the secret
    cannot leak through a door a later writer forgot to guard. Pass an empty
    email where the text is about to be shown to everyone (a thread preview):
    nobody is its sender there, so an undelivered message is always hidden."""
    return (bool(d.get('deliver_at')) and not d.get('delivered')
            and (d.get('from') or '').lower() != (email or '').lower())


def _dept_frozen(tid):
    """D78-149: a department chat a platform admin switched off is FROZEN -
    no new message, thread, reaction, edit or poll vote - and its history
    stays readable. One test for every write door, so freezing cannot be
    half-enforced."""
    if not tid.startswith('gchat__dept-'):
        return False
    groups_mod = _deps.get('groups')
    if not groups_mod:
        return False
    return not groups_mod.dept_chats_enabled(tid[len('gchat__'):])


DEPT_FROZEN_MSG = 'Department group chats are switched off by a platform admin. The history stays readable.'
GROUP_VOICE_MSG = 'Only members of this group write here. You can read along.'


def _is_group_thread(tid):
    """D78-150: a group's OWN conversation, the chat behind a group page.
    An editor reads and moderates every thread on the platform, but the
    voice in a group chat belongs to its members - exactly the rule the
    group feed already holds (D42-38's class). Hand-made group chats, 1:1
    threads and desk tickets keep the editor-joins behaviour."""
    return tid.startswith('gchat__') and not _is_ticket_thread(tid)


def _chat_admin(t, parts):
    """D78-145: the LIVING admin of a hand-made group chat. An owner (or
    creator) who has left the conversation cannot manage it from outside, so
    the chat reads as having no admin and its remaining members manage it
    between them - the same free-for-all a chat that never named one has."""
    admin = (t.get('owner') or t.get('created_by') or '').lower()
    return admin if admin in [(p or '').lower() for p in (parts or [])] else ''


def _heal_chat_admin(tid, t, parts):
    """D78-1906: the chat KEEPS an admin (D78-145's promise). A hand-made
    group chat whose admin left before the succession rule existed used to
    read as admin-less for good, a free-for-all nobody chose. The first time
    it is opened or managed it now elects its next admin exactly as a live
    leave does: the earliest remaining member (the sorted head, so two
    readers at once elect the same person), stored as `owner`, with the
    "is now the admin" row in the room and a note to the new admin. Updates
    `t` in place and returns the living admin ('' when nobody is left, or
    for a chat that never named one)."""
    living = _chat_admin(t, parts)
    stored = (t.get('owner') or t.get('created_by') or '').lower()
    if (living or not stored or t.get('kind') != 'group' or tid.startswith('gchat__')
            or _is_ticket_thread(tid)):
        return living
    members = sorted(set((p or '').lower() for p in (parts or []) if isinstance(p, str) and p))
    if not members:
        return ''
    new_owner = members[0]
    try:
        _heal_at = _now_iso()
        # D79-25: the row is activity in General, filed so every member's
        # per-thread count and the list's total see the same news.
        _db().collection(CHATS_COLLECTION).document(tid).set(
            dict(_activity_meta(tid, t, _heal_at), owner=new_owner), merge=True)
        new_name = _roster_name(new_owner)
        _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').add({
            'action': True, 'from': new_owner, 'from_name': new_name,
            'body': 'is now the admin', 'created_at': _heal_at,
        })
        notify(new_owner, 'message',
               f'{_roster_name(stored)} left {t.get("name") or "the group conversation"}. You are now its admin.', thread=tid)
    except Exception as e:
        _log(f'[FEED] chat admin heal failed (non-fatal): {e}')
        return ''
    t['owner'] = new_owner
    return new_owner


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
        d = (doc.to_dict() or {}) if doc.exists else {}
        if not is_dept and not _gchat_opened(tid, d, doc.exists):
            continue   # D78-972: a custom group's chat exists once an admin opened it
        g = groups_mod._load_group(gid) or {}
        out.append({
            'id': tid, 'kind': 'group', 'group_id': gid,
            'name': (g.get('name') or gid) + ' chat',
            'participants': _gchat_members(gid),
            'topics': _with_general(d.get('topics'), 'group'),
            'updated_at': d.get('updated_at') or '',
            'last_body': d.get('last_body') or '', 'last_from': d.get('last_from') or '',
            'frozen': bool(is_dept and not dept_on),
            'reads': d.get('reads') or {},
            # D79-25: the per-thread marks and each thread's last message,
            # so the list counts a group page's chat thread by thread too.
            'reads_topic': d.get('reads_topic') or {},
            'topic_at': d.get('topic_at') or {},
        })
    return out


@feed_bp.route('/api/feed/chats/search', methods=['GET'])
def chat_search():
    """?q= searches INSIDE the messages of every thread the viewer is in
    (Required: keywords in the box, the page, and per thread). Returns the
    matching threads with a snippet each, newest first, capped at 20."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    q = (request.args.get('q') or '').strip().lower()
    if len(q) < 2:
        return jsonify({'success': True, 'hits': []})
    hits = []
    threads = []
    for snap in _db().collection(CHATS_COLLECTION).stream():
        # D78-1895: a group page's chat (a department's or a club's) is
        # searched only through _gchat_threads_for below, which reads the
        # group's LIVE roster. The participants array stored on its shell doc
        # is a snapshot from when the chat was opened or last written, so a
        # person removed from the group (or moved to another department) could
        # still search every word of a chat the thread itself refuses them.
        if snap.id.startswith('gchat__'):
            continue
        # TS-ADM (D78-2957): this is Messages' search, and a ticket's
        # conversation never lists in Messages; the desk searches its own.
        if _is_ticket_thread(snap.id):
            continue
        t = _heal_kind(snap.id, snap.to_dict() or {})   # D79-26: a hit names a healed group as a group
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
            # D78-004: search agrees with the thread it searches. A scheduled
            # message that has not fired exists for its sender alone (the
            # exact rule chat_messages applies), and a system action row is
            # the record of an action, not a message anybody wrote.
            if d.get('action'):
                continue
            if _hidden_sched(d, email):
                continue
            body = (d.get('body') or '')
            if q in body.lower():
                if best is None or (d.get('created_at') or '') > (best.get('created_at') or ''):
                    best = d
        if best:
            # D78-132: the excerpt is cut from the PLAIN words,
            # and the window is centred on the hit IN that plain text, so a
            # formatted message never shows its markers in a search result.
            _plain = plain_preview(best.get('body') or '')
            i = _plain.lower().find(q)
            if i < 0:
                i = 0
            snip = ('...' if i > 40 else '') + _plain[max(0, i - 40):i + len(q) + 60]
            hits.append({'thread': t['id'], 'name': thread_display_name(t['id'], t.get('name')) or t.get('topic') or '',   # D78-1512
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
    gid = _clean_str(data.get('group_id'), 120).lower()   # D78-152
    g = groups_mod._load_group(gid) if groups_mod else None
    if not g:
        return jsonify({'success': False, 'error': 'That group is not here any more.'}), 404
    eg = groups_mod.enrich(g, groups_mod._employees(), email)
    # D78-012: opening a chat INTO a group is a group power - its own admins,
    # or a true admin moderating. On the old platform-admin hat a title-leader
    # could conjure a chat inside a department he is not in and notify all of
    # its members.
    if email not in (eg.get('admins') or []) and not groups_mod.is_true_admin():
        # D78-1904: the sentence names the seats the wall above admits. It
        # used to say "platform admins", a hat every title-leader wears, and
        # told that to the very leaders it refuses.
        return jsonify({'success': False, 'error': "Only this group's admins or an editor can open its chat."}), 403
    tid = 'gchat__' + gid
    ref = _db().collection(CHATS_COLLECTION).document(tid)
    _gsnap = ref.get()
    if not _gsnap.exists or not _gchat_opened(tid, _gsnap.to_dict() or {}, _gsnap.exists):
        # D78-972: a shell an older read left behind (read stamps, a
        # picture) is not an opened chat, so opening writes over it (merge,
        # keeping those stamps) and the audit row and notifications run.
        ref.set({'kind': 'group', 'group_id': gid, 'name': (g.get('name') or gid) + ' chat',
                 'participants': _gchat_members(gid), 'topics': ['General'],
                 'created_by': email, 'created_at': _now_iso(), 'updated_at': _now_iso(),
                 'last_body': '', 'last_from': email}, merge=True)
        groups_mod.log_action(gid, 'group_chat_created', tid)
        for m in _gchat_members(gid):
            if m != email:
                notify(m, 'message', f'{_user().get("name") or email} opened the {g.get("name")} group chat.', thread=tid)
    return jsonify({'success': True, 'thread': tid})


@feed_bp.route('/api/feed/chats/react', methods=['POST'])
def chat_react():
    """{thread, message_id, reaction}: toggle one of the twelve reactions on a
    chat message (participants only; same set as posts, D6-31, D78-2689)."""
    if not _db():
        return _no_db()
    email = _email()
    data = request.json or {}
    # D78-152: a field of the wrong type reads as absent and meets the
    # route's own refusal, never a 500.
    tid = _clean_str(data.get('thread'), 200)
    mid = _clean_str(data.get('message_id'), 80)
    rx = _clean_str(data.get('reaction'), 40)
    if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid) or not _re.fullmatch(r'[A-Za-z0-9_-]{1,80}', mid):
        return jsonify({'success': False, 'error': _BAD_ID}), 400
    if rx not in ALLOWED_REACTIONS:   # D78-2689 (RX-3): the one list, the twelve, as posts and comments
        return jsonify({'success': False, 'error': 'Pick one of the reactions BriteSide offers.'}), 400
    if _dept_frozen(tid):
        return jsonify({'success': False, 'error': DEPT_FROZEN_MSG}), 403   # D78-149
    snap = _db().collection(CHATS_COLLECTION).document(tid).get()
    gch = _gchat_group(tid)
    t = snap.to_dict() or {}
    parts = _gchat_members(tid[len('gchat__'):]) if gch else (t.get('participants') or [])
    if email not in parts:
        return jsonify({'success': False, 'error': 'You are not in this conversation.'}), 403
    mref = _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').document(mid)
    msnap = mref.get()
    if not msnap.exists:
        return jsonify({'success': False, 'error': 'That message no longer exists.'}), 404
    mdoc = msnap.to_dict() or {}
    rxs = mdoc.get('reactions') or {}
    who = [x for x in (rxs.get(rx) or []) if isinstance(x, str)]
    # D78-1001: the caller's intent when it is given; a repeat of it is a
    # no-op (ArrayUnion and ArrayRemove are idempotent), never a flip.
    on = _react_intent()
    adding = (email not in who) if on is None else on
    # Atomic per-key toggle, same law as post/comment reactions (D30-R2):
    # concurrent reactors never overwrite each other's lists.
    if adding:
        # D60-01 (required): one reaction per person, everywhere reactions are a
        # thing - a chat bubble included. A new spark replaces the old.
        for _r2, _members in list(rxs.items()):
            if _r2 != rx and isinstance(_members, list) and email in _members:
                mref.update({f'reactions.{_r2}': _fx.ArrayRemove([email])})
                rxs[_r2] = [x for x in _members if x != email]
        mref.update({f'reactions.{rx}': _fx.ArrayUnion([email])})
    else:
        mref.update({f'reactions.{rx}': _fx.ArrayRemove([email])})
    who = [x for x in who if x != email] if not adding else (who if email in who else who + [email])
    rxs[rx] = who
    # D29-01: a chat reaction rides its OWN channel - unlike a message
    # (which only lifts the Messages badge), a reaction lands in the
    # target's lasting bell list, more permanent than Messenger's flash.
    # D42-01: one note per person per message; taking every reaction back
    # takes the note back too (rapid flip-flops leave exactly the truth).
    target = (mdoc.get('from') or '').lower()
    if target and target != email:
        _mlink = f'chatmsg:{tid}:{mid}'
        def _rx_notes():
            for n in _db().collection(NOTIFICATIONS_COLLECTION).where('thread', '==', tid).stream():
                nd = n.to_dict() or {}
                if (nd.get('type') == 'reaction' and nd.get('user_email') == target
                        and (nd.get('actor_email') or '').lower() == email
                        and nd.get('link') == _mlink):
                    yield n
        if adding:
            if not any(True for _ in _rx_notes()):
                actor = _user().get('name') or email
                excerpt = quote_snip(mdoc.get('body'), 60)
                notify(target, 'reaction',
                       f'{actor} reacted to your message' + (f': “{excerpt}”' if excerpt else ''),
                       thread=tid, link=_mlink)
        else:
            still = any(email in (v or []) for k2, v in rxs.items() if k2 != rx) or email in who
            if not still:
                for n in list(_rx_notes()):
                    _db().collection(NOTIFICATIONS_COLLECTION).document(n.id).delete()
                    _live_note_gone(n)   # D79-04
    return jsonify({'success': True, 'reactions': rxs})


@feed_bp.route('/api/feed/chats/photo', methods=['POST'])
def chat_photo():
    """{thread, url}: set a group conversation's picture (members only; the
    url must come from the media pipeline)."""
    if not _db():
        return _no_db()
    email = _email()
    data = request.json or {}
    tid = _clean_str(data.get('thread'), 200)          # D78-152
    # D78-1903: the picture is refused, never cut. A data URL (a dev-only
    # stand-in, the rule _clean_media holds) was sliced to 2000 characters and
    # stored as a broken image every member's header then showed. Each kind
    # of address keeps _clean_media's own cap, and anything longer is turned
    # away in words.
    url = _clean_str(data.get('url'), 2_000_001)       # D78-152
    if len(url) > (2_000_000 if url.startswith('data:') else 2000):
        return jsonify({'success': False, 'error': 'That picture is too large. Upload it again from your device.'}), 400
    if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid):
        return jsonify({'success': False, 'error': _BAD_ID}), 400
    if url and not (own_storage_url(url) or static_art_url(url)   # D78-1862; D78-2009: a picture file, never any /static/ path
                    or (_DEV_MODE and url.startswith('data:image/'))):   # D78-1903: data: only in dev
        # D78-2092: the words the groups and events doors use; 'the uploader' was
        # the pipeline's name, and the sentence had no full stop.
        return jsonify({'success': False, 'error': 'That picture did not come through an upload here. Upload it again.'}), 400
    if _dept_frozen(tid):
        return jsonify({'success': False, 'error': DEPT_FROZEN_MSG}), 403   # D78-149
    snap = _db().collection(CHATS_COLLECTION).document(tid).get()
    gch = _gchat_group(tid)
    t = _heal_kind(tid, snap.to_dict() or {})   # D79-26: a healed hand-made group takes a picture too
    if not (t.get('kind') == 'group' or gch):
        return jsonify({'success': False, 'error': 'Only group conversations have a picture.'}), 400
    if gch and not _gchat_opened(tid, t, snap.exists):
        return jsonify({'success': False, 'error': GCHAT_NOT_OPENED_MSG}), 404   # D78-972
    parts = _gchat_members(tid[len('gchat__'):]) if gch else (t.get('participants') or [])
    if email not in parts:
        return jsonify({'success': False, 'error': 'You are not in this conversation.'}), 403
    if url and url != (t.get('photo') or ''):   # D84 FC-1 (the D84-B1 security review, F11): a new picture waits for Photos of you
        _fw = _face_wall(email, [url])
        if _fw:
            return _fw
    _db().collection(CHATS_COLLECTION).document(tid).set({'photo': url, 'kind': 'group'}, merge=True)
    return jsonify({'success': True})


def _wordless_label(post_card, poll, media):
    """What a message with no words IS, in one phrase (D30-R5). One grammar,
    used by the thread previews and by the quote a reply carries, so the two
    can never disagree (D78 QA, chats-500f37)."""
    if post_card:
        return 'Shared a post'
    # D43-09: a poll sent with no words is a conversation too - the list
    # preview names it instead of going blank (a question-less poll still
    # says what it is).
    if poll:
        _q = ((poll or {}).get('question') or '').strip()
        return ('Started a poll: ' + _q)[:120] if _q else 'Started a poll'
    media = [str(u) for u in (media or [])]
    for u in media:
        if '/api/media/mascot/' in u:
            return 'Sent a sticker'
    if any(_re.search(r'\.(mp4|webm|mov)(\?|$)', u, _re.I) for u in media):
        return 'Sent a video'
    if any(u.lower().endswith('.gif') or 'tenor' in u.lower() for u in media):
        return 'Sent a GIF'
    return 'Sent a photo' if media else ''


def _chat_note_phrase(body, post_card, poll, media, direct):
    """D78-966: what a chat notification says the sender did, after their
    name. Words are quoted (the D73-14 grammar); a wordless send names what
    it IS in the same grammar the thread previews use, so a sticker is never
    announced as "a post". `direct` is the 1:1 form ("sent you a sticker",
    "shared a post with you: <title>"); the group form follows the
    "<sender> in <chat>: " prefix ("sent a sticker")."""
    words = quote_snip(body or '', 80)
    if words:
        return ('sent you a message: ' if direct else '') + words
    if isinstance(post_card, dict) and post_card:
        about = quote_snip(post_card.get('title') or post_card.get('snip') or '', 80)
        head = 'shared a post with you' if direct else 'shared a post'
        return head + (': ' + about if about else '')
    label = _wordless_label(None, poll if isinstance(poll, dict) else None, media)
    if not label:
        return 'sent you a message' if direct else 'sent a message'
    phrase = label[0].lower() + label[1:]
    if direct and phrase.startswith('sent a '):
        phrase = 'sent you a ' + phrase[len('sent a '):]
    return phrase


def _gchat_opened(tid, thread, exists):
    """D78-972: has this group-page chat been OPENED? A department's chat is
    platform-enabled, so it always counts. A custom group's chat is opened
    only by create_gchat (the admin door, its audit row and the members'
    notifications); a stored doc that carries nothing but a read stamp or a
    picture (a shell an older read left behind) is not a chat. A chat that
    has ever carried a message has `updated_at`, so older chats stay opened."""
    if not tid.startswith('gchat__') or tid[len('gchat__'):].startswith('dept-'):
        return True
    t = thread or {}
    return bool(exists and (t.get('created_at') or t.get('updated_at')))


GCHAT_NOT_OPENED_MSG = 'This group has no chat yet. A group admin can open one from the group page.'


def _person_name(email):
    """A teammate's display name for an action row, or their address."""
    emp = next((e for e in _deps['list_employees']() if (e.get('email') or '').lower() == (email or '').lower()), None)
    return (emp or {}).get('name') or email


def _names_list(emails):
    names = [_person_name(e) for e in emails]
    if len(names) <= 1:
        return names[0] if names else ''
    if len(names) == 2:
        return names[0] + ' and ' + names[1]
    return ', '.join(names[:-1]) + ' and ' + names[-1]


def _member_row(tid, actor_email, actor_name, text):
    """D78-131: membership changes are recorded in the
    conversation the way a rename is - a centred system row every surface
    already renders - and the thread's preview follows them."""
    try:
        at = _now_iso()
        _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').add({
            'action': True, 'from': actor_email, 'from_name': actor_name,
            'body': text, 'created_at': at,
        })
        # D79-25: the row is news in General, so a group conversation files
        # General's last message with it and the per-thread count sees it.
        _db().collection(CHATS_COLLECTION).document(tid).set(_activity_meta(tid, None, at), merge=True)
    except Exception as e:
        _log(f'[FEED] membership action row failed (non-fatal): {e}')


@feed_bp.route('/api/feed/chats/members', methods=['POST'])
def chat_members():
    """Hand-made group conversations: {thread, add: [emails], remove: [emails]}.
    Group-page chats (gchat__*) refuse - their membership follows the group."""
    if not _db():
        return _no_db()
    email = _email()
    data = request.json or {}
    tid = _clean_str(data.get('thread'), 200)          # D78-152
    if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid):
        return jsonify({'success': False, 'error': _BAD_ID}), 400
    if tid.startswith('gchat__'):
        return jsonify({'success': False, 'error': 'This chat follows its group page. Add or remove people there, and the chat updates itself.'}), 400
    snap = _db().collection(CHATS_COLLECTION).document(tid).get()
    if not snap.exists:
        return jsonify({'success': False, 'error': 'That conversation no longer exists.'}), 404
    t = _heal_kind(tid, snap.to_dict() or {})   # D79-26: members and leaving reach a healed group too
    if t.get('kind') != 'group':
        return jsonify({'success': False, 'error': 'Only group conversations have a member list.'}), 400
    parts = [x for x in (t.get('participants') or []) if isinstance(x, str)]
    if email not in parts and not _is_editor():
        return jsonify({'success': False, 'error': 'You are not in this conversation.'}), 403
    # D78-145: an owner who has left the conversation is no longer its admin,
    # so a chat orphaned before the succession rule existed heals itself the
    # moment anybody manages it (D78-1906: by electing its next admin).
    owner = _heal_chat_admin(tid, t, parts)
    # Handing the chat over (D7-36): {transfer: email} by the current owner
    # (or an editor); a chat without an owner treats its creator list head
    # as free-for-all until someone takes it.
    transfer = _clean_str(data.get('transfer'), 200).lower()   # D78-152
    if transfer:
        if owner and email != owner and not _is_editor():
            return jsonify({'success': False, 'error': 'Only the chat admin can hand it over.'}), 403
        if transfer not in parts:
            return jsonify({'success': False, 'error': 'Pick a current member.'}), 400
        if transfer == owner:
            # D78-1897 (D52's law: a no-op is never a success): handing the
            # chat to the person who already holds it changes nothing, so it
            # writes no row, sends no note and says so.
            return jsonify({'success': False, 'error': f'{_person_name(transfer)} is already the admin.'}), 400
        _db().collection(CHATS_COLLECTION).document(tid).set({'owner': transfer, 'updated_at': _now_iso(),
                                                              'kind': 'group'}, merge=True)   # D79-26: a healed group keeps its kind
        # D78-131: a membership change leaves a footprint in the
        # conversation, exactly as a rename does, so everyone reads what
        # happened where it happened.
        _actor_name = _user().get('name') or email
        _member_row(tid, email, _actor_name, f'made {_person_name(transfer)} the admin')
        notify(transfer, 'message', f'{_actor_name} made you the admin of {t.get("name") or "the group chat"}.', None, thread=tid)
        return jsonify({'success': True, 'owner': transfer})
    # D78-152: `add` / `remove` that are not lists read as empty lists; the
    # walls below then answer in the route's own words.
    _add_in = data.get('add') if isinstance(data.get('add'), list) else []
    _rem_in = data.get('remove') if isinstance(data.get('remove'), list) else []
    add = [x.strip().lower() for x in _add_in if isinstance(x, str) and x.strip()]
    remove = [x.strip().lower() for x in _rem_in if isinstance(x, str)]
    if remove and owner and email != owner and not _is_editor():
        if remove != [email]:   # leaving is always allowed
            return jsonify({'success': False, 'error': 'Only the chat admin can remove members.'}), 403
    if not add and not remove:
        # D78-152 class (no silent no-op success): a members call that names
        # nobody changed nothing, and says so instead of answering "done".
        return jsonify({'success': False, 'error': 'Pick who to add or remove.'}), 400
    for a in add:
        if not _roster_has(a):
            return jsonify({'success': False, 'error': f'{a} is not on the directory.'}), 400   # D78-2094
    # D78-1897 (D52's law: a no-op is never a success): only a real change is
    # made, recorded and announced. Adding somebody already in, or removing
    # somebody never in, used to answer success, write "added ..." or
    # "removed ..." into the room and tell a person who was never there that
    # they had been removed.
    _already = sorted(set(a for a in add if a in parts))
    _absent = sorted(set(r for r in remove if r not in parts))
    add = sorted(set(a for a in add if a not in parts))
    remove = sorted(set(r for r in remove if r in parts))
    if not add and not remove:
        if _absent == [email]:
            return jsonify({'success': False, 'error': 'You are not in this conversation.'}), 400
        _who = _already or _absent
        _verb = 'is' if len(_who) == 1 else 'are'
        return jsonify({'success': False, 'error': f'{_names_list(_who)} {_verb} '
                        + ('already in this conversation.' if _already else 'not in this conversation.')}), 400
    parts = sorted(set([x for x in parts if x not in remove] + add))
    # D78-1902: leaving is always yours (MANUAL 2.9), the way Messenger and
    # WhatsApp keep a group for whoever remains. The two-person floor holds
    # for adding and removing OTHER people; your own leave is never refused.
    if len(parts) < 2 and remove != [email]:
        return jsonify({'success': False, 'error': 'A conversation needs at least two people.'}), 400
    # Atomic membership writes (D30-R4): concurrent adders both land.
    if remove:
        _db().collection(CHATS_COLLECTION).document(tid).update({'participants': _fx.ArrayRemove(remove)})
    if add:
        _db().collection(CHATS_COLLECTION).document(tid).update({'participants': _fx.ArrayUnion(add)})
    # D79-26: a hand-made group healed on read is written as one the moment
    # its people change, so a leave that brings it down to two people can
    # never turn it into a direct message.
    _db().collection(CHATS_COLLECTION).document(tid).set({'updated_at': _now_iso(), 'kind': 'group'}, merge=True)
    who = _user().get('name') or email
    # D78-131: every membership change leaves an action row in
    # the conversation and tells the person it happened to. A removal used
    # to be silent - the chat simply vanished from their list.
    # D78-1441: when the admin's own leave hands the chat on, the succession
    # row below says both things in one line, so the leave is not written
    # twice ("left the conversation" and "left the conversation; ...").
    stored_owner = (t.get('owner') or '').lower()
    # D78-1902: the last person leaving hands the chat to nobody.
    succession = bool(stored_owner and stored_owner in remove and stored_owner not in parts and parts)
    if remove:
        if remove == [email]:
            if not (succession and stored_owner == email):
                _member_row(tid, email, who, 'left the conversation')
        else:
            _member_row(tid, email, who, 'removed ' + _names_list(remove))
    if add:
        _member_row(tid, email, who, 'added ' + _names_list(add))
    # D78-145: the conversation never loses its admin. When the departing set
    # takes the owner with it, the chat hands itself to the earliest
    # remaining member - the sorted head, so two people leaving at the same
    # moment can never elect two different admins - and the room reads it
    # inside the conversation.
    new_owner = ''
    if succession:
        new_owner = sorted(parts)[0]
        # D79-25: the hand-over row is activity in General, filed so the
        # per-thread count and the list's total see the same news.
        _succ_at = _now_iso()
        _db().collection(CHATS_COLLECTION).document(tid).set(
            dict(_activity_meta(tid, None, _succ_at), owner=new_owner), merge=True)
        new_name = _roster_name(new_owner)
        gname = t.get('name') or 'the group conversation'
        if stored_owner == email:
            # The admin left on their own: one row carries the leave and the
            # hand-over together.
            _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').add({
                'action': True, 'from': stored_owner, 'from_name': _roster_name(stored_owner),
                'body': f'left the conversation; {new_name} is now the admin',
                'created_at': _succ_at,
            })
            notify(new_owner, 'message',
                   f'{_roster_name(stored_owner)} left {gname}. You are now its admin.', thread=tid)
        else:
            # D78-1441: an editor removed the admin. The room already read
            # "removed ..." above, so the hand-over row says only what is
            # true: the new admin, never that the old one left.
            _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').add({
                'action': True, 'from': new_owner, 'from_name': new_name,
                'body': 'is now the admin',
                'created_at': _succ_at,
            })
            notify(new_owner, 'message',
                   f'{who} removed {_roster_name(stored_owner)} from {gname}. You are now its admin.', thread=tid)
    for a in add:
        notify(a, 'message', f'{who} added you to {t.get("name") or "a group conversation"}.', thread=tid)
    for r in remove:
        if r != email:
            notify(r, 'message', f'{who} removed you from {t.get("name") or "a group conversation"}.', thread=None)
    out = {'success': True, 'participants': parts}
    if new_owner:
        out['owner'] = new_owner
    return jsonify(out)


def _renamed_note(text, old, new):
    """D78-968: a chat rename rewrites the NAME SLOT of a notification and
    nothing else - the quoted words a teammate wrote are never edited. The
    slots are the exact sentence shapes the chat notes use: "<sender> in
    <name> (<thread>): ..." and "<sender> in <name>: ..." (the name sits
    before the first ': ', and the quote after it), plus the membership
    sentences that END on the name. Returns the new text, or None when no
    slot carries the old name."""
    if not text or not old or old == new:
        return None
    for lead in (' in ' + old + ' (', ' in ' + old + ': '):
        i = text.find(lead)
        if i >= 0 and ': ' not in text[:i]:
            return text[:i] + ' in ' + new + lead[len(' in ' + old):] + text[i + len(lead):]
    # D78-2206: a naming note ('<who> named your group chat "<name>"') keeps
    # its words. They are the name that person chose, the record of an act,
    # not the chat's current name; rewriting them credited the earlier namer
    # with a name they never picked.
    for head, tail in (('added you to ', '.'), ('removed you from ', '.'), ('the admin of ', '.'),
                       (' left ', '. You are now its admin.'),
                       (' from ', '. You are now its admin.')):   # D78-1441: an editor removed the admin
        if text.endswith(head + old + tail):
            return text[:len(text) - len(old + tail)] + new + tail
    return None


NAME_HOUSE_RULES_MSG = 'That name breaks the house rules (vulgar or explicit language). Please rephrase.'   # D78-1911

# D79-26: the rename door's refusals, in the words the app shows as a toast.
CHAT_NAMED_BY_GROUP_MSG = 'This chat is named by its group page.'
CHAT_NAMED_BY_SUBJECT_MSG = 'A desk ticket is named by its subject.'
CHAT_RENAME_MEMBERS_MSG = 'Only people in this chat can rename it.'


def _roster_rows():
    """The directory's rows for chat_title_for; an empty roster when the
    directory cannot be read, so a title falls back to addresses read as
    words and never stops a write."""
    try:
        return _deps['list_employees']() or []
    except Exception as e:
        _log(f'[FEED] roster read for a chat title failed (non-fatal): {e}')
        return []


@feed_bp.route('/api/feed/chats/rename', methods=['POST'])
def chat_rename():
    """D79-26 (required; supersedes the D42-20 build's owner-only wall, which
    was never required): a hand-made group chat's NAME is set in the chat
    itself - {thread, name} - by ANY of its members and by editors (the
    moderation seat). It is the Messenger and WhatsApp rule, and the rule
    the group picture already follows (chat_photo); the chat's admin keeps
    what an admin is for, its membership. An EMPTY name removes the name,
    and the chat is called by its people again (chat_title_for). A group
    page's chat, a department's and a desk ticket are named by their group
    or subject and refuse this door. The act lands as an inline event row,
    every member is told, and the thread's notification footprints follow
    (D38's law)."""
    if not _db():
        return _no_db()
    email = _email()
    data = request.get_json(silent=True) or {}
    tid = (data.get('thread') or '').strip() if isinstance(data.get('thread'), str) else ''
    if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid):
        return jsonify({'success': False, 'error': _BAD_ID}), 400
    if tid.startswith('gchat__') or tid.startswith('dept-'):
        return jsonify({'success': False, 'error': CHAT_NAMED_BY_GROUP_MSG}), 400
    if _is_ticket_thread(tid):
        return jsonify({'success': False, 'error': CHAT_NAMED_BY_SUBJECT_MSG}), 400
    if 'name' not in data:
        # D51's payload law: a call that says nothing about the name must
        # never be read as "remove it".
        return jsonify({'success': False, 'error': 'Name the chat, or send an empty name to remove its name.'}), 400
    name = _one_line(data.get('name') or '', 60)   # D78-256; '' removes the name (D79-26)
    if name and _mod.check_text(name):   # D78-1911: a name is words everyone in the chat reads
        return jsonify({'success': False, 'error': NAME_HOUSE_RULES_MSG}), 400
    tref = _db().collection(CHATS_COLLECTION).document(tid)
    tsnap = tref.get()
    if not tsnap.exists:
        return jsonify({'success': False, 'error': 'That conversation no longer exists.'}), 404
    t = _heal_kind(tid, tsnap.to_dict() or {})   # D79-26: a hand-made chat stored without its kind
    if t.get('kind') != 'group':
        return jsonify({'success': False, 'error': 'A direct message is named by the person in it, so it cannot be renamed.'}), 400
    parts = [p for p in (t.get('participants') or []) if isinstance(p, str)]
    onlooker = email not in parts
    if onlooker and not _is_editor():
        return jsonify({'success': False, 'error': CHAT_RENAME_MEMBERS_MSG}), 403
    old = t.get('name') or ''
    if old == name:
        return jsonify({'success': True, 'name': name, 'unchanged': True})
    # The heal is written with the name, so the chat stays a group for good.
    tref.set({'name': name, 'kind': 'group'}, merge=True)
    actor = _user().get('name') or email
    row = f'named the conversation "{name}"' if name else "removed the conversation's name"
    if onlooker:
        # D78-2207: an editor outside a hand-made chat who names it moderates
        # it in plain sight, exactly as renaming one of its threads does
        # (D78-1899): the row says so, and the audit trail keeps it.
        row += ' as an editor'
    _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').add({
        'action': True, 'from': email, 'from_name': actor,
        'body': row, 'created_at': _now_iso(),
    })
    # Footprints follow the present (D38): notifications tied to this
    # thread speak the NEW name. D79-26: an unnamed chat's notes carry the
    # title each recipient reads (their own people's names, or "your group"
    # in a note written before D79), so those slots learn a new name too,
    # and a removed name gives way to the recipient's title again.
    roster = _roster_rows()
    unnamed = dict(t, name='')
    try:
        for n in _db().collection(NOTIFICATIONS_COLLECTION).where('thread', '==', tid).stream():
            nd = n.to_dict() or {}
            text = nd.get('text') or ''
            title = chat_title_for(unnamed, (nd.get('user_email') or '').strip().lower(), roster) or 'your group'
            fresh = None
            for was in ([old] if old else [title, 'your group']):
                fresh = _renamed_note(text, was, name or title)
                if fresh is not None:
                    break
            if fresh is None and nd.get('type') == 'message' and nd.get('actor_name'):
                # A group note written before somebody joined or left names
                # the people of that day, which the title above no longer
                # spells; its name slot is still exact by the sentence's own
                # grammar, "<actor> in <name> (<thread>): " or "<actor> in
                # <name>: ", so it follows the present too (D38).
                lead = nd['actor_name'] + ' in '
                if text.startswith(lead):
                    rest = text[len(lead):]
                    cuts = [k for k in (rest.find(' ('), rest.find(': ')) if k > 0]
                    if cuts:
                        fresh = lead + (name or title) + rest[min(cuts):]
            if fresh is not None and fresh != text:
                _db().collection(NOTIFICATIONS_COLLECTION).document(n.id).update({'text': fresh})
                _live_note_gone(nd)   # D79-04: the reworded row repaints
    except Exception as e:
        _log(f'[FEED] rename footprint sweep failed (non-fatal): {e}')
    for p in parts:
        if p != email:
            notify(p, 'group', (f'{actor} named your group chat "{name}"' if name
                                else f"{actor} removed your group chat's name"), thread=tid)
    if onlooker:
        _groups_rn = _deps.get('groups')   # D78-2207
        if _groups_rn:
            _groups_rn.log_action('platform', 'dm_moderated', _onlooker_target(t, parts),
                                  (f'Named the conversation "{name}" as an editor who is not in it.' if name
                                   else "Removed the conversation's name as an editor who is not in it."),
                                  target_id=tid)
    return jsonify({'success': True, 'name': name})


@feed_bp.route('/api/feed/chats/topic', methods=['POST'])
def chat_topic():
    """Threads inside a group conversation, the Messenger way (D26): {thread,
    name} CREATES the thread on the spot - it exists and is selectable before
    any message is sent. {thread, name, delete: true} deletes a non-General
    thread AND its messages; allowed for the chat's admin/creator (hand-made
    chats), the group's admins (group-page chats), and editors."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    data = request.json or {}
    tid = _clean_str(data.get('thread'), 200)          # D78-152
    if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid):
        return jsonify({'success': False, 'error': _BAD_ID}), 400
    name = _one_line(data.get('name'), 60)             # D78-152, D78-256
    if not name:
        return jsonify({'success': False, 'error': 'Name the thread.'}), 400
    rename_in = _one_line(data.get('rename_to'), 60)
    # D78-1911: a thread's name (a new one, or the one it is renamed to) is
    # read against the house rules; a delete only names what is already there.
    if not data.get('delete') and _mod.check_text(rename_in or name):
        return jsonify({'success': False, 'error': NAME_HOUSE_RULES_MSG}), 400
    if _dept_frozen(tid):
        return jsonify({'success': False, 'error': DEPT_FROZEN_MSG}), 403   # D78-149
    snap = _db().collection(CHATS_COLLECTION).document(tid).get()
    t = _heal_kind(tid, snap.to_dict() or {})   # D79-26: a healed hand-made group has threads too
    groups_mod = _deps.get('groups')
    # Group-page chats (gchat__*) live as SHELL docs hydrated from the group
    # at read time (list_chats/chat_messages do the same) - judge kind and
    # membership from the live group, never the stored shell.
    gch = _gchat_group(tid)
    if not snap.exists and not gch:
        return jsonify({'success': False, 'error': 'That conversation no longer exists.'}), 404
    if gch and not _gchat_opened(tid, t, snap.exists):
        # D78-972: a thread cannot be started in a chat nobody opened.
        return jsonify({'success': False, 'error': GCHAT_NOT_OPENED_MSG}), 404
    if gch:
        t.setdefault('kind', 'group')
        parts = _gchat_members(gch.get('id') or tid[len('gchat__'):])
    else:
        parts = [x for x in (t.get('participants') or []) if isinstance(x, str)]
    if t.get('kind') != 'group':
        return jsonify({'success': False, 'error': 'Only group conversations have threads.'}), 400
    if email not in parts and not _is_editor():
        return jsonify({'success': False, 'error': 'You are not in this conversation.'}), 403
    topics = [x for x in (t.get('topics') or ['General']) if isinstance(x, str)]
    if 'General' not in topics:
        topics.insert(0, 'General')
    if data.get('delete'):
        if name == 'General':
            return jsonify({'success': False, 'error': 'General is the home thread, so it stays.'}), 400
        allowed = _is_editor()
        if not allowed and tid.startswith('gchat__'):
            gid_g = tid[len('gchat__'):]
            g = groups_mod._load_group(gid_g) if groups_mod else None
            eg = groups_mod.enrich(g, groups_mod._employees(), email) if g else {}
            # D78-010 class: a group chat's threads answer to the group's own
            # admins and to true admins, never to the bare title-leader hat.
            allowed = email in (eg.get('admins') or []) or (groups_mod.is_true_admin() if groups_mod else False)
        elif not allowed:
            _adm = _chat_admin(t, parts)   # D78-145: an admin who left is no admin
            allowed = (not _adm) or email == _adm
        if not allowed:
            return jsonify({'success': False, 'error': 'Only the chat admin can delete a thread.'}), 403
        if name not in topics:
            return jsonify({'success': False, 'error': 'That thread is already gone.'}), 404
        topics = [x for x in topics if x != name]
        _db().collection(CHATS_COLLECTION).document(tid).update({'topics': _fx.ArrayRemove([name])})   # atomic (D30-R4)
        # The thread's messages go with it, the Messenger way; the preview
        # then falls back to the newest message that remains.
        last = None
        for m in _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').stream():
            d = m.to_dict() or {}
            if (d.get('topic') or 'General') == name:
                _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').document(m.id).delete()
            elif _hidden_sched(d, ''):
                continue   # D78-147: a pending scheduled message is nobody's preview
            elif d.get('action') or d.get('unsent'):
                # D78-1900: a system row ("added Anna", "is now the admin") is
                # the record of an action and a taken-back message is gone;
                # neither is anybody's preview, exactly as chat_send never
                # previews a row.
                continue
            elif last is None or (d.get('created_at') or '') > (last.get('created_at') or ''):
                last = d
        # D78-1900: the fallback preview speaks the grammar every other
        # preview writer uses (chat_send, _deliver_due_chat): the plain words,
        # else what a wordless message IS ("Sent a sticker"), never '' (an
        # empty preview hides a thread from the lists, D30-R5).
        _lb = plain_preview((last or {}).get('body', ''))[:120]
        if last and not _lb:
            _lb = _wordless_label(last.get('post_card'), last.get('poll'), last.get('media'))
        _db().collection(CHATS_COLLECTION).document(tid).set({
            'last_body': _lb,
            'last_from': (last or {}).get('from', ''),
        }, merge=True)
        if tid.startswith('gchat__') and groups_mod:
            groups_mod.log_action(tid[len('gchat__'):], 'chat_thread_deleted', name)
        elif email not in parts and not _is_ticket_thread(tid):
            # D78-1899: an editor outside a hand-made chat moderates it in
            # plain sight.
            _onlooker_moderated(tid, t, parts, email, f'deleted the "{name}" thread as an editor',
                                f'Deleted the "{name}" thread as an editor who is not in the conversation.')
        return jsonify({'success': True, 'topics': topics})
    rename_to = _one_line(data.get('rename_to'), 60)   # D78-152, D78-256
    if rename_to:
        # D44-18 (required):
        # {thread, name, rename_to} renames a non-General thread in place -
        # same hands as delete (chat admin/creator, group admins, editors).
        if name == 'General':
            return jsonify({'success': False, 'error': 'General is the home thread, so it keeps its name.'}), 400
        allowed_r = _is_editor()
        if not allowed_r and tid.startswith('gchat__'):
            gid_r = tid[len('gchat__'):]
            g_r = groups_mod._load_group(gid_r) if groups_mod else None
            eg_r = groups_mod.enrich(g_r, groups_mod._employees(), email) if g_r else {}
            allowed_r = email in (eg_r.get('admins') or []) or (groups_mod.is_true_admin() if groups_mod else False)   # D78-010 class
        elif not allowed_r:
            _adm_r = _chat_admin(t, parts)   # D78-145: an admin who left is no admin
            allowed_r = (not _adm_r) or email == _adm_r
        if not allowed_r:
            return jsonify({'success': False, 'error': 'Only the chat admin can rename a thread.'}), 403
        if name not in topics:
            return jsonify({'success': False, 'error': 'No thread goes by that name.'}), 404
        if any(x.lower() == rename_to.lower() for x in topics if x != name):
            return jsonify({'success': False, 'error': 'A thread already goes by that name.'}), 400
        topics = [rename_to if x == name else x for x in topics]
        _rn_meta = {'topics': topics}
        # D79-25: the thread keeps its read marks and its last-message stamp
        # under its new name, so a rename never turns read messages unread.
        _okey, _nkey = _topic_key(name), _topic_key(rename_to)
        _rt = dict((rk, {_nkey: m[_okey]}) for rk, m in (t.get('reads_topic') or {}).items()
                   if isinstance(m, dict) and m.get(_okey))
        if _rt:
            _rn_meta['reads_topic'] = _rt
        if isinstance(t.get('topic_at'), dict) and t['topic_at'].get(_okey):
            _rn_meta['topic_at'] = {_nkey: t['topic_at'][_okey]}
        _db().collection(CHATS_COLLECTION).document(tid).set(_rn_meta, merge=True)
        for m in _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').stream():
            if ((m.to_dict() or {}).get('topic') or 'General') == name:
                _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').document(m.id).update({'topic': rename_to})
        if tid.startswith('gchat__') and groups_mod:
            groups_mod.log_action(tid[len('gchat__'):], 'chat_thread_renamed', name + ' -> ' + rename_to)
        elif email not in parts and not _is_ticket_thread(tid):
            _onlooker_moderated(tid, t, parts, email, f'renamed the "{name}" thread "{rename_to}" as an editor',
                                f'Renamed the "{name}" thread to "{rename_to}" as an editor who is not in the conversation.')   # D78-1899
        return jsonify({'success': True, 'topics': topics, 'topic': rename_to})
    if any(x.lower() == name.lower() for x in topics):
        # D52-04: a duplicate name (any case) used to answer 200 with the
        # list unchanged, and the client then set the open thread to the
        # name it never created - dropping you into a phantom, empty
        # thread with no chip lit. Refuse it in the same words the rename
        # path already uses.
        return jsonify({'success': False,
                        'error': ('General is the home thread, so it is always here.'
                                  if name.lower() == 'general'
                                  else 'A thread already goes by that name.')}), 400
    # D78-150: STARTING a thread is a voice, not moderation - in a group's
    # own chat it belongs to the group's members. Deleting and renaming
    # threads above stay open to editors, which is moderation.
    if email not in parts and _is_group_thread(tid):
        return jsonify({'success': False, 'error': GROUP_VOICE_MSG}), 403
    # D78-1899: in a hand-made group chat an editor who starts a thread has
    # written into it, so they join it the way a message joins them
    # (D78-1005): never in silence.
    _thread_joins = list(parts) if (email not in parts and not _is_ticket_thread(tid)) else None
    if True:
        topics.append(name)
        _ref = _db().collection(CHATS_COLLECTION).document(tid)
        if snap.exists:
            # D52-01 (Required: creating a thread in a department chat
            # never removes General): a group-page chat's doc is a SHELL written
            # by merely reading it (a `reads` stamp and nothing else), so
            # it usually carries NO `topics` field - the ['General'] above
            # is synthesized in memory only. ArrayUnion([name]) on that doc
            # therefore created `topics: [name]` and General was gone for
            # good. Persist General alongside the new thread whenever the
            # STORED array does not already carry it; still one atomic op.
            _stored = [x for x in (t.get('topics') or []) if isinstance(x, str)]
            _add = [name] if 'General' in _stored else ['General', name]
            _ref.update({'topics': _fx.ArrayUnion(_add)})   # atomic (D30-R4)
        else:
            # A doc-less department shell (advertised, not yet written):
            # hydrate it with the new topic - update() on a missing doc
            # raises NotFound and 500ed here until D30-R5.
            gch_t = _gchat_group(tid)
            _ref.set({'kind': 'group',
                      'group_id': tid[len('gchat__'):] if tid.startswith('gchat__') else '',
                      'name': t.get('name') or ((gch_t or {}).get('name') or tid) + ' chat',
                      'participants': t.get('participants') or (_gchat_members(tid[len('gchat__'):]) if tid.startswith('gchat__') else []),
                      'topics': topics, 'created_by': email,
                      'created_at': _now_iso(), 'updated_at': _now_iso()}, merge=True)
        if tid.startswith('gchat__') and groups_mod:
            groups_mod.log_action(tid[len('gchat__'):], 'chat_thread_created', name)
        if _thread_joins is not None:
            _ref.update({'participants': _fx.ArrayUnion([email])})   # atomic (D30-R4)
            _onlooker_join(tid, t, _thread_joins, email, _user().get('name') or email,
                           f'Started the "{name}" thread in the conversation as an editor, so joined it.')
    return jsonify({'success': True, 'topics': topics})


def _cover_focus_of(emp, shown=''):
    """D81-01 (OT-20, spec 1.8.3): the stored cover position for the picture
    the cover shows now. 50 (centred) when none is stored, when the stored value
    is not a whole number from 0 to 100, or when it was set on a different
    picture (cover_focus_for names the one it was set on): a position belongs
    to the photo it placed, so another photo starts centred."""
    v = emp.get('cover_focus')
    if not (isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 100):
        return 50
    return v if (emp.get('cover_focus_for') or '') == (shown or '') else 50


def _is_sticker_url(url):
    """D54-02 (Required: stickers are not photos): the mascot pack is art the
    app ships, not something anyone photographed, so it never belongs in a
    gallery, a photo count or the photos preview. Sticker sends are exactly
    the first-party mascot routes. The path is normalised first, so a dot or a
    doubled slash (/static/./mascot/, /static//mascot/, which a dev server
    serves as the same file) is no way round a post's refusal (ART-HD2,
    D78-2811)."""
    u = posixpath.normpath((url or '').lower())
    return '/api/media/mascot/' in u or u.startswith('/static/mascot/')


def _with_general(topics, kind):
    """Every group conversation keeps General as its home thread, first and
    undeletable (required, D52-02). Storage can lack it - a shell doc
    written by a read carries
    no topics at all - so the guarantee lives here, on every read, rather
    than depending on what happens to be on disk."""
    out = [x for x in (topics or []) if isinstance(x, str)]
    if kind != 'group':
        return out
    # General LEADS: it is the home thread, and the strip renders in array
    # order. An atomic add on a doc that had lost General appends it at the
    # end, so presence alone is not enough - hoist it. (Smoke caught this
    # in the fix's own first draft.)
    rest = [x for x in out if x != 'General']
    return ['General'] + rest


def _deliver_due_chat(tid):
    """Surface scheduled chat messages whose moment arrived: stamp the thread
    preview and notify exactly as a live send would have. Runs from the
    thread list and from opening a thread; cheap because only threads flagged
    `sched_pending` are ever swept."""
    tref = _db().collection(CHATS_COLLECTION).document(tid)
    tsnap = tref.get()
    if not tsnap.exists:
        return
    t = _heal_kind(tid, tsnap.to_dict() or {})   # D79-26: a healed hand-made group delivers as a group
    if not t.get('sched_pending'):
        return
    now = _now_iso()
    pending_left = False
    parts = [p for p in (t.get('participants') or []) if isinstance(p, str)]
    if tid.startswith('gchat__'):
        parts = _gchat_members(tid[len('gchat__'):])
    # D78-146: a delivered group message speaks the sentence chat_send would
    # have spoken, naming the conversation and the thread it landed in.
    is_group = t.get('kind') == 'group' or tid.startswith('gchat__')
    tname = t.get('name') or ''
    if tid.startswith('gchat__') and not tname:
        _gg = _gchat_group(tid)
        tname = ((_gg or {}).get('name') or tid[len('gchat__'):]) + ' chat'
    _roster = _roster_rows() if (is_group and not tname) else []   # D79-26: read once, for the titles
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
        if _is_ticket_thread(tid):
            _ticket_reply_hooks(tid, t, s_email, s_name, da)   # D79-46 (TS-B2): a delivered office reply counts like a live one
        _sp = plain_preview(s_body)
        preview = quote_snip(_sp, 80) or 'a message'
        # D78-966: a wordless scheduled message previews like a live one
        # (D30-R5), never as an empty string that hides the thread.
        _dmeta = {'updated_at': da,
                  'last_body': _sp[:120] or _wordless_label(d.get('post_card'), d.get('poll'), d.get('media')),
                  'last_from': s_email}
        if is_group:
            # D79-25: the thread it lands in files its newest message.
            _dmeta['topic_at'] = _topic_at_patch(t, _canon_topic(t, d.get('topic')) or (d.get('topic') or 'General'), da)
        tref.set(_dmeta, merge=True)
        recipients = [p for p in parts if p != s_email]
        # D78-967 / MH-MENTION: the one chat rule (_chat_mentioned), the live send's.
        mentioned = _chat_mentioned(s_body, recipients, s_email)
        _mtopic = (d.get('topic') or '').strip()

        # D78-966: a wordless delivery names what it is, like a live send.
        def note_for(r):
            # D79-26: an unnamed hand-made group is called by the people each
            # recipient shares it with, never "your group".
            if not is_group:
                return s_name + ' ' + _chat_note_phrase(s_body, d.get('post_card'), d.get('poll'), d.get('media'), True)
            return (s_name + ' in ' + (tname or chat_title_for({'participants': parts}, r, _roster) or 'your group')
                    + ((' (' + _mtopic + ')') if _mtopic else '') + ': '
                    + _chat_note_phrase(s_body, d.get('post_card'), d.get('poll'), d.get('media'), False))
        for r in recipients:
            # D78-146: the note is credited to the person who WROTE it, not to
            # whoever happened to be polling when its moment arrived - and the
            # sender's own poll no longer swallows the recipient's alert.
            if r in mentioned:
                notify(r, 'mention', s_name + ' mentioned you in a chat: ' + preview,
                       thread=tid, actor_name=s_name, actor_email=s_email)
            else:
                notify(r, 'message', note_for(r), thread=tid, actor_name=s_name, actor_email=s_email)
        _live_people(list(parts) + [s_email], 'chats')   # D79-04: delivered as a live send would be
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
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    editor = _is_editor()
    out = []
    threads_with_unread = 0
    groups_mod_l = _deps.get('groups')
    _quiet = []   # D79-46 (TS-B2): the ticket rows this read saw, judged for the automatic archive below
    _ideas = None   # TS-MYREQ (D78-3047): the box, streamed once by an editor's read at its first idea ticket
    _desk_p = _deps.get('desk')
    if _desk_p:
        # TS-ADM (D78-2956, D78-2957), the data layer's parity on read: a group
        # request still waiting without its ticket grows it, and a question's
        # card still sitting in a direct thread moves into its ticket.
        _desk_p.heal_group_tickets()
        _desk_p.move_ask_cards()
    for snap in _db().collection(CHATS_COLLECTION).stream():
        t = snap.to_dict() or {}
        if t.get('sched_pending'):
            # D78-146: a scheduled message is delivered by the poll of somebody
            # IN the conversation. The sweep notifies as it delivers, so a
            # stranger's poll (an editor's, on a thread they only oversee) must
            # never be the hand that fires it.
            _sweep_parts = [p for p in (t.get('participants') or []) if isinstance(p, str)]
            if snap.id.startswith('gchat__') and groups_mod_l:
                _sweep_parts = _gchat_members(snap.id[len('gchat__'):])
            if email in _sweep_parts:
                _deliver_due_chat(snap.id)
                t = (_db().collection(CHATS_COLLECTION).document(snap.id).get().to_dict() or {})
        # A group-page chat doc is only a shell (reads, photo, topics): its
        # identity and membership always come from the group page itself.
        if snap.id.startswith('gchat__') and groups_mod_l:
            gid_l = snap.id[len('gchat__'):]
            g_l = groups_mod_l._load_group(gid_l)
            if not g_l:
                continue
            if not _gchat_opened(snap.id, t, True):
                continue   # D78-972: a shell is not a chat, in any list
            t['kind'] = 'group'
            t['name'] = t.get('name') or ((g_l.get('name') or gid_l) + ' chat')
            t['participants'] = _gchat_members(gid_l)
            t['group_id'] = gid_l
            # D78-149: a frozen department chat says so in every list, not
            # only in the advertised rows _gchat_threads_for builds.
            t['frozen'] = _dept_frozen(snap.id)
        else:
            _heal_kind(snap.id, t)   # D79-26: a hand-made group stored without its kind lists as a group
        if t.get('name'):
            t['name'] = thread_display_name(snap.id, t['name'])   # D78-1512
        parts = t.get('participants') or []
        if email in parts or editor:
            t['id'] = snap.id
            t['mine'] = email in parts
            t['is_ticket'] = _is_ticket_thread(snap.id)
            # D35-05: every desk ticket knows its OPENER. Docs from before
            # the stamp derive it - dispute__/feedback__ carry the opener's
            # key in the id, a gticket's opener is the group's requestor.
            if not t.get('created_by') and _is_ticket_thread(snap.id):
                if snap.id.startswith(('dispute__', 'feedback__')):
                    key = snap.id.split('__')[1] if '__' in snap.id else ''
                    t['created_by'] = key.replace('_at_', '@').replace('_', '.')
                elif snap.id.startswith('gticket__') and groups_mod_l:
                    g_t = groups_mod_l._load_group(snap.id[len('gticket__'):])
                    if g_t:
                        t['created_by'] = (g_t.get('requested_by') or '')
                        t['created_by_name'] = g_t.get('requested_by_name') or ''
            if snap.id.startswith('gticket__') and groups_mod_l:
                # TS-ADM (D78-2956): the request's own state rides its ticket
                # row ('requested', 'active', 'declined'; '' once the group is
                # gone), so the desk words it and knows whether it waits.
                g_s = groups_mod_l._load_group(snap.id[len('gticket__'):]) or {}
                t['group_status'] = g_s.get('status') or ''
                t['group_name'] = g_s.get('name') or ''
            t['unread'] = _thread_unread(snap.id, t, email) if email in parts else 0
            # D37 (required): a desk ticket's unread belongs to the
            # DESK, never to the Messages badge.
            if t['unread'] and not t['is_ticket']:
                threads_with_unread += 1
            t.pop('reads', None)
            t.pop('reads_topic', None)   # D79-25: other people's read marks are theirs
            if t['is_ticket']:
                # D79-43 / D79-46 (TS-B2): every ticket row carries the desk's
                # state fields, '' when nothing was ever written, so no reader
                # has to test for a missing key.
                for _k in TICKET_STATE_FIELDS:
                    t.setdefault(_k, '')
                # TS-MYREQ (D78-3047): whose request the ticket is, by the one
                # rule (_ticket_party) My requests and the desk's doors read:
                # the opener, a newsletter ticket's member, an idea's author
                # (read from the idea, never the admin who pressed Discuss
                # with...). An idea's author is the office's and the author's
                # to know (D29-08), so a teammate brought into its discussion
                # reads it blank. An editor's read holds every idea ticket, so
                # it streams the box once instead of reading each idea (a
                # shell grows for every quiet decided idea); anyone else's
                # holds only the discussions they are in, read one by one.
                if editor and snap.id.startswith('sugg__'):
                    if _ideas is None:
                        try:
                            _ideas = {_s.id: (_s.to_dict() or {}) for _s in _db().collection('suggestions').stream()}
                        except Exception:
                            _ideas = False   # the box could not be streamed: each idea is read on its own
                    _req = (_ticket_party(snap.id, t, sugg=_ideas.get(snap.id[len('sugg__'):], {}))
                            if isinstance(_ideas, dict) else _ticket_party(snap.id, t))
                else:
                    _req = _ticket_party(snap.id, t)
                t['requester'] = _req if (editor or _req == email or not snap.id.startswith('sugg__')) else ''
                if editor:
                    _quiet.append((snap.id, t))
            out.append(t)
    if editor and _quiet:
        # D79-46 (TS-B2): the automatic archive runs on the office's own list
        # read, bounded to the tickets this read already holds: a closed
        # thread ticket, a done or declined suggestion or a decided welcome
        # whose last activity is more than AUTO_ARCHIVE_DAYS old archives
        # itself (its row says so, from BriteSide). A requester's read never
        # archives anything.
        _desk_l = _deps.get('desk')
        if _desk_l and _desk_l.auto_archive(_quiet):
            _live_mark('desk', 'chats_all')
    seen_ids = set(t['id'] for t in out)
    for t in _gchat_threads_for(email):
        if t['id'] in seen_ids:
            continue
        t['mine'] = True
        t['unread'] = _thread_unread(t['id'], t, email)
        if t['unread']:
            threads_with_unread += 1
        t.pop('reads', None)
        t.pop('reads_topic', None)   # D79-25
        out.append(t)
    out.sort(key=lambda x: x.get('updated_at', ''), reverse=True)
    return jsonify({'success': True, 'threads': out, 'is_editor': editor,
                    'threads_with_unread': threads_with_unread})


def _onlooker_target(t, parts):
    """D78-1005: how the audit trail names a private conversation: a named
    group chat by its name, anything else by the people in it."""
    who = _names_list(sorted([p for p in parts if isinstance(p, str)], key=lambda p: _person_name(p).lower()))
    name = (t or {}).get('name') or ''
    return f'{name} ({who})' if name and who else (name or who or 'a conversation')


def _onlooker_join(tid, t, people, email, sender, why):
    """D78-1005 / D78-1899: an editor who WRITES into a private conversation
    they were not in (a message, a new thread) joins it in plain sight: the
    centred "joined the conversation as an editor" row, a note to each of
    its people, and a `dm_joined` row on the audit trail saying `why`. One
    helper, so no write door can join in silence. The caller adds the
    editor to `participants`."""
    _member_row(tid, email, sender, 'joined the conversation as an editor')
    for _p in people:
        if isinstance(_p, str) and _p != email:
            notify(_p, 'message', f'{sender} joined your conversation as an editor.', thread=tid)
    _groups_j = _deps.get('groups')
    if _groups_j:
        _groups_j.log_action('platform', 'dm_joined', _onlooker_target(t, people), why, target_id=tid)


def _onlooker_moderated(tid, t, parts, email, row, why):
    """D78-1899: an editor who is not in a hand-made conversation and
    renames or deletes one of its threads moderates it (no join), but never
    in silence either: a centred row tells the room and a `dm_moderated` row
    lands on the audit trail."""
    _member_row(tid, email, _user().get('name') or email, row)
    _groups_m = _deps.get('groups')
    if _groups_m:
        _groups_m.log_action('platform', 'dm_moderated', _onlooker_target(t, parts), why, target_id=tid)


def _audit_onlooker_read(tid, t, parts):
    """D78-1005: editors may open any Messages thread (a stated platform
    rule), but never in silence. When an editor who is NOT in a private
    conversation (a 1:1 or a hand-made group chat; desk tickets and a group
    page's own chat are excluded) reads it, one `dm_read` row lands on the
    platform audit trail: one per reader per conversation per Chicago day,
    so an open pane that polls does not flood the trail."""
    groups_mod = _deps.get('groups')
    if not groups_mod:
        return
    email = _email()
    day = _now_iso()[:10]
    try:
        for lsnap in _db().collection(groups_mod.GROUP_LOG_COLLECTION).where('target_id', '==', tid).stream():
            ld = lsnap.to_dict() or {}
            if (ld.get('action') == 'dm_read' and (ld.get('by') or '').lower() == email
                    and str(ld.get('at') or '')[:10] == day):
                return
        groups_mod.log_action('platform', 'dm_read', _onlooker_target(t, parts),
                              'Opened by an editor who is not in the conversation.', target_id=tid)
    except Exception as e:
        _log(f'[FEED] onlooker read audit failed (non-fatal): {e}')


@feed_bp.route('/api/feed/chats/messages', methods=['GET'])
def chat_messages():
    if not _db():
        return _no_db()
    email = _email()
    tid = (request.args.get('thread') or '').strip()
    if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid):
        return jsonify({'success': False, 'error': _BAD_ID}), 400
    if _deps.get('desk'):
        _deps['desk'].move_ask_cards()   # TS-ADM (D78-2957): a card never reads in a direct thread, even opened first
    snap = _db().collection(CHATS_COLLECTION).document(tid).get()
    gch = _gchat_group(tid)
    if not snap.exists and not gch:
        return jsonify({'success': True, 'messages': [], 'created': False})
    t = _heal_kind(tid, snap.to_dict() or {})   # D79-26: a hand-made group stored without its kind
    # D78-972: whether this conversation has been opened. The group page's
    # chat door asks this, never "did the read answer", which a synthesized
    # group shell always did.
    created = _gchat_opened(tid, t, snap.exists) if gch else snap.exists
    if gch:
        t.setdefault('kind', 'group')
        t.setdefault('name', (gch.get('name') or '') + ' chat')
        t['participants'] = _gchat_members(gch.get('id') or tid[len('gchat__'):])
    parts = t.get('participants') or []
    if email not in parts and not _is_editor():
        return jsonify({'success': False, 'error': 'You are not in this conversation.'}), 403
    if email not in parts and snap.exists and not gch and not _is_ticket_thread(tid):
        _audit_onlooker_read(tid, t, parts)   # D78-1005
    # D78-146: the delivery sweep runs for a PARTICIPANT opening the thread,
    # never for an outsider reading it - the sweep notifies, and a delivery
    # an onlooker triggers credits the wrong person.
    if email in parts:
        _deliver_due_chat(tid)
        t = ((_db().collection(CHATS_COLLECTION).document(tid).get().to_dict() or {}) if snap.exists else t) or t
        _heal_kind(tid, t)   # D79-26
        if gch:
            t.setdefault('kind', 'group')
            t.setdefault('name', (gch.get('name') or '') + ' chat')
            t['participants'] = parts
    # Opening the thread reads it: stamp the viewer's read marker.
    # D78-972: only on a conversation that is stored. A merge-set on a
    # missing doc CREATES it, and a read must never conjure a chat.
    # D79-25: `?topic=` names the thread on screen. In a group conversation
    # only THAT thread is read (reads_topic); a thread this conversation does
    # not have stamps nothing. Without `topic` (a direct message, a desk
    # ticket, an older client) the whole conversation is read, as before.
    topic_q = (request.args.get('topic') or '').strip()
    if email in parts and snap.exists:
        # D78-1906: a participant opening an orphaned hand-made chat elects
        # its next admin before the messages are read, so the room shows the
        # "is now the admin" row at once (an onlooker's read never writes).
        if not gch:
            _heal_chat_admin(tid, t, parts)
        _read_at = _now_iso()
        _rk = _read_key(email)
        _was_read = str((t.get('reads') or {}).get(_rk) or '')   # D79-04
        _last_at = str(t.get('updated_at') or '')
        if topic_q and t.get('kind') == 'group':
            _read_tp = _canon_topic(t, topic_q)
            if _read_tp:
                _was_read = max(_was_read, str(((t.get('reads_topic') or {}).get(_rk) or {}).get(_topic_key(_read_tp)) or ''))
                _last_at = str((t.get('topic_at') or {}).get(_topic_key(_read_tp)) or _last_at)
                _db().collection(CHATS_COLLECTION).document(tid).set(
                    {'reads_topic': {_rk: {_topic_key(_read_tp): _read_at}}}, merge=True)
                t.setdefault('reads_topic', {}).setdefault(_rk, {})[_topic_key(_read_tp)] = _read_at
            else:
                _last_at = ''   # a thread this conversation does not have reads nothing
        else:
            _db().collection(CHATS_COLLECTION).document(tid).set(
                {'reads': {_rk: _read_at}}, merge=True)
            t.setdefault('reads', {})[_rk] = _read_at
        if _last_at and _was_read < _last_at:
            _live_people([email], 'chats')   # D79-04: it was unread, so the badge moves
    msgs = []
    _card_seen = {}
    _ask_seen = {}   # D79-44 (TS-B2): one desk_asks read per distinct question per request
    # MH-TKBAND (plan-1111 MSG-TOPBAND): a group request's row stored as the bare words and the name as its note
    # reads as the one sentence (desk.heal_request_row), on the Team desk and wherever this answer is drawn.
    _heal_row = _deps['desk'].heal_request_row if (tid.startswith('gticket__') and _deps.get('desk')) else None
    for m in _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').order_by('created_at').stream():
        d = m.to_dict() or {}
        d['id'] = m.id
        if _heal_row:
            _heal_row(tid, d)
        # A scheduled message that has not fired yet exists only for its
        # sender (shown with its "sends later" note).
        if _hidden_sched(d, email):
            continue
        if isinstance(d.get('poll'), dict):
            d['poll'] = poll_view({'poll': d['poll']}, email)['poll']
        # D42-10 (required): a shared-post card must not outlive the post's
        # availability to this viewer. Deleted posts, and cards sent
        # before a wall existed (or whose walls changed), degrade to a
        # neutral "no longer available" tile - title and snippet gone.
        # One lookup per distinct post id per request (memo below).
        if isinstance(d.get('post_card'), dict):
            cpid = d['post_card'].get('id') or ''
            if cpid not in _card_seen:
                _, cpost = _get_post(cpid) if cpid else (None, None)
                _card_seen[cpid] = bool(cpost) and not cpost.get('publish_at') and _post_visible_to(cpost, email)
            if not _card_seen[cpid]:
                d['post_card'] = {'id': cpid, 'gone': True}
        # D79-44 (TS-B2): a message carrying a question to decide stores only
        # {ask: {id}}; the card is resolved from its desk_asks record on every
        # read, for THIS viewer (desk.ask_view: their own buttons and Undo),
        # the way a post card is, so the card can never disagree with the
        # ticket. A record that is gone arrives as {id, gone: true} and the
        # message's own words still read.
        if isinstance(d.get('ask'), dict) and d['ask'].get('id'):
            _aid = str(d['ask'].get('id'))
            if _aid not in _ask_seen:
                _desk_m = _deps.get('desk')
                _ask_seen[_aid] = _desk_m.ask_for_message(_aid, email) if _desk_m else None
            if _ask_seen[_aid] is False:
                # TS-ADM-R1: the card is the person asked's and the office's
                # (desk.ask_for_message's wall); anyone else seated on the
                # ticket reads the row's line and its note, never the card
                # (its context is the office's words).
                d.pop('ask', None)
            else:
                d['ask'] = _ask_seen[_aid] or {'id': _aid, 'gone': True}
        msgs.append(d)
    # D26: who may delete a non-General thread - the chat's admin/creator
    # (hand-made chats), the group's admins (group-page chats), editors.
    # D78-145: an admin who left the conversation is no longer its admin. Only
    # a hand-made chat names one; a group-page chat answers to its group's
    # admins, decided in the branch below.
    _tp_admin = '' if gch else _chat_admin(t, parts)
    can_topics = _is_editor() or (t.get('kind') == 'group' and not gch and email in parts
                                  and (not _tp_admin or email == _tp_admin))
    if not can_topics and tid.startswith('gchat__'):
        groups_mod_m = _deps.get('groups')
        g_m = groups_mod_m._load_group(tid[len('gchat__'):]) if groups_mod_m else None
        eg_m = groups_mod_m.enrich(g_m, groups_mod_m._employees(), email) if g_m else {}
        can_topics = email in (eg_m.get('admins') or []) or (groups_mod_m.is_true_admin() if groups_mod_m else False)   # D78-010 class
    # D79-26 (supersedes D42-20's owner-only wall): who may rename this
    # conversation right here - a hand-made group chat, by ANY of its members
    # and by editors, exactly the walls chat_rename holds. Only members and
    # editors reach this answer at all.
    can_rename = bool(not gch and _is_handmade(tid, t) and (email in parts or _is_editor()))
    # D78-149 / D78-150: ONE answer to "may I write here", which every chat
    # surface reads - the Messages pane, the floating window and the phone
    # sheet. A frozen department chat and a group chat the viewer is not in
    # are readable, never writable, and they say which it is.
    frozen = _dept_frozen(tid)
    notice = ''
    if frozen:
        notice = DEPT_FROZEN_MSG
    elif email not in parts and _is_group_thread(tid):
        notice = GROUP_VOICE_MSG
    can_write = not notice
    # D78-1898: ONE answer to "may I manage this chat's threads", the same on
    # this flag and on chat_topic. A frozen chat takes nothing, so its doors
    # close. A group chat the viewer only oversees keeps moderation: an
    # editor renames and deletes its threads (chat_topic allows it, D78-150),
    # and only starting a thread, a voice, hides behind can_write.
    if frozen:
        can_topics = False
        can_rename = False
    return jsonify({'success': True, 'messages': msgs, 'participants': parts,
                    'created': bool(created),
                    'topic': t.get('topic'), 'kind': t.get('kind'), 'name': thread_display_name(tid, t.get('name')) or '', 'photo': t.get('photo') or '',   # D78-1512
                    'topics': _with_general(t.get('topics'), t.get('kind')),
                    'owner': _tp_admin,
                    'frozen': bool(frozen),
                    'can_write': bool(can_write),
                    'write_notice': notice,
                    'can_manage_topics': bool(can_topics),
                    'can_rename': bool(can_rename),
                    # D79-25: what this person has not read, thread by thread
                    # (the thread they just opened is read). Counted from the
                    # messages this answer already streamed, so it costs no
                    # extra read; the list's `unread` is the same sum.
                    'topic_unread': (_count_unread(reversed(msgs), t, email, _read_marks(t, email),
                                                   _read_marks(t, email).keys())
                                     if (email in parts and snap.exists) else {}),
                    'post_id': t.get('post_id')})


# D78-1916: the app shows these routes' refusals as toasts (showToast(d.error)
# on the Messages page, the floating window, the desk and the share sheet), so
# from here to the end of the file every refusal ends its sentence.
@feed_bp.route('/api/feed/chats/send', methods=['POST'])
def chat_send():
    """Send into a 1:1 thread (by 'to') or an existing thread; group threads
    included - by 'thread'. An editor replying to a thread they can see but
    are not in joins its participants (admin visibility, made explicit)."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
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
    # D78-1917: the message a reply quotes is named by an id, held to the
    # rule every message id meets (chat_edit, chat_unsend, the poll door),
    # and refused before anything is written. On the real store an id with a
    # slash in it is a malformed document path and ended the send in a 500.
    _reply_in = (data.get('reply_to') or '').strip() if isinstance(data.get('reply_to'), str) else ''
    if _reply_in and not _re.fullmatch(r'[A-Za-z0-9_-]{1,80}', _reply_in):
        return jsonify({'success': False, 'error': _BAD_ID}), 400
    # Sharing a post (D5): the message carries the post as a card, built
    # server-side; each send counts on the post's share counter.
    share_pid = (data.get('post_id') or '').strip() if isinstance(data.get('post_id'), str) else ''
    post_card = None
    shared = None
    if share_pid:
        if not _re.fullmatch(r'[A-Za-z0-9_-]{1,80}', share_pid):
            return jsonify({'success': False, 'error': _BAD_ID}), 400
        _, shared = _get_post(share_pid)
        if not shared or shared.get('publish_at') or shared.get('face_wait') or not _post_visible_to(shared, email):   # D84-B1-PRIVACY
            # Missing, still scheduled, or walled: to the sharer it does not
            # exist (a scheduled post leaks to nobody, its author included -
            # share it once it is live; D30-R3).
            return jsonify({'success': False, 'error': 'That post no longer exists.'}), 404
        _psn = plain_preview(shared.get('body'))
        snip = _psn[:140]
        post_card = {'id': share_pid, 'title': shared.get('title') or '',
                     'author_name': shared.get('author_name') or shared.get('author_email') or '',
                     'snip': snip + ('...' if len(_psn) > 140 else '')}
    # Chat parity (D7): polls and schedule-send ride chats like they ride
    # posts. A scheduled message stays the sender's secret until the moment
    # arrives - no thread preview, no unread, no notification before then.
    poll_in = data.get('poll') if isinstance(data.get('poll'), dict) else None
    chat_poll = None
    if poll_in:
        # D78-1883: the post route's own guard, for a chat poll.
        _p_opts_in = poll_in.get('options') if isinstance(poll_in.get('options'), list) else []
        p_opts = [_clean_str(o, 80) for o in _p_opts_in if isinstance(o, str) and _clean_str(o, 80)]
        p_q = _clean_str(poll_in.get('question'), 200)
        if len(p_opts) < 2 or len(p_opts) > 20:
            return jsonify({'success': False, 'error': 'A poll needs 2 to 20 options.'}), 400   # D44-28
        chat_poll = {'question': p_q, 'options': p_opts, 'anonymous': _truthy(poll_in.get('anonymous')),
                     'votes': {str(i): [] for i in range(len(p_opts))}, 'closed': False}
    deliver_at = (data.get('deliver_at') or '').strip() if isinstance(data.get('deliver_at'), str) else ''
    if deliver_at:
        if not _re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?', deliver_at):
            return jsonify({'success': False, 'error': 'Pick a date and a time for this message.'}), 400
        if chicago_gap_error(deliver_at):
            return jsonify({'success': False, 'error': chicago_gap_error(deliver_at)}), 400   # D78-886
        from datetime import datetime as _dt, timedelta as _td
        try:
            when = _dt.fromisoformat(deliver_at)
            now_local = _dt.fromisoformat(_now_iso()[:16])
            if when < now_local + _td(minutes=15):
                return jsonify({'success': False, 'error': 'Pick a time at least 15 minutes from now. Anything closer, just send it.'}), 400
        except ValueError:
            return jsonify({'success': False, 'error': 'That date and time did not read. Pick them again.'}), 400
    sched = bool(deliver_at)
    if not body and not post_card and not chat_poll and not _clean_media(data.get('media')):
        return jsonify({'success': False, 'error': 'Write a message first.'}), 400
    _fw = _face_wall(email, _clean_media(data.get('media')) + _sent_media(data))   # D84 FC-1 (security C1): a photo waits for Photos of you
    if _fw:
        return _fw
    # D78-1911: every word the send writes is read - the poll's options and
    # a new group chat's name as well as the message (a new thread's name is
    # read below, where the send learns the thread is new).
    # D78-1883: the cleaned question (chat_poll), never the raw field.
    _sent_words = [body, (chat_poll or {}).get('question') or ''] + list((chat_poll or {}).get('options') or []) + [group_name]
    if _mod.check_text(' '.join(_sent_words)):
        return jsonify({'success': False, 'error': 'That message breaks the house rules (vulgar or explicit language). Please rephrase.'}), 400
    existing = False
    _new_group_doc, _new_group_id = None, None   # deferred until every wall passes (D30-R3)
    _onlooker_joins = None   # D78-1005: the people an editor joins, once the send is allowed
    _grp_topic = None       # D79-25: the thread a group message lands in (its sender has read it)
    _group_note = None      # D79-26: a group message's note, built per recipient
    if to_list:
        for p in to_list:
            if not _roster_has(p):
                return jsonify({'success': False, 'error': f'{p} is not on the directory.'}), 400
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
                # Written later, only after every wall passes (D30-R3): a
                # refused send must not leave an empty conversation behind.
                _new_group_id = tid_in
                _new_group_doc = {
                    'participants': parts, 'kind': 'group', 'name': group_name or '',
                    'topics': ['General'], 'created_by': email, 'owner': email,
                    'created_at': _now_iso(),
                    'updated_at': _now_iso(), 'last_body': '', 'last_from': email,
                }
    # D78-966: the quote a mention note carries (a mention always has words).
    preview = quote_snip(body, 80)
    sender = _user().get('name') or email
    # The list preview for a wordless send (D30-R5): a sticker/GIF/photo-only
    # message must never write last_body '' - empty previews hide 1:1
    # threads from every list.
    _media_peek = _clean_media(data.get('media'))
    def _wordless_preview():
        return _wordless_label(post_card, chat_poll, _media_peek)

    def _note_phrase(direct):
        return _chat_note_phrase(body, post_card, chat_poll, _media_peek, direct)   # D78-966

    if tid_in and not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid_in):
        return jsonify({'success': False, 'error': _BAD_ID}), 400
    # D79-25: one moment for the message and for its thread's last-message
    # stamp, so no count can ever take the message for older than its
    # thread; taken after a new group's birth stamp, so its opener row stays
    # first.
    _sent_at = _now_iso()
    if to and not _roster_has(to):
        return jsonify({'success': False, 'error': 'Pick a teammate from the directory.'}), 400
    if tid_in:
        snap = _db().collection(CHATS_COLLECTION).document(tid_in).get()
        gch = _gchat_group(tid_in)
        if not snap.exists and not gch and tid_in != _new_group_id:
            return jsonify({'success': False, 'error': 'That conversation no longer exists.'}), 404
        t = snap.to_dict() or (dict(_new_group_doc) if tid_in == _new_group_id and _new_group_doc else {})
        _heal_kind(tid_in, t)   # D79-26: a hand-made group stored without its kind sends as a group
        if gch:
            gid_g = tid_in[len('gchat__'):]
            if _dept_frozen(tid_in):   # D78-149: one test for all five write doors
                return jsonify({'success': False, 'error': DEPT_FROZEN_MSG}), 403
            t.setdefault('kind', 'group')
            t.setdefault('name', (gch.get('name') or gid_g) + ' chat')
            t['participants'] = _gchat_members(gid_g)
            if not _gchat_opened(tid_in, snap.to_dict() or {}, snap.exists):
                # D78-972: a stored shell (a read stamp, a picture) is not an
                # opened chat either, so it can never be born by a send.
                return jsonify({'success': False, 'error': GCHAT_NOT_OPENED_MSG}), 404
            if not snap.exists:
                if gid_g.startswith('dept-'):
                    # Department chats are platform-enabled and ADVERTISED in
                    # every member's list, so the first send hydrates the
                    # shell - written only after every wall passes (D30-R5,
                    # healing the R4 regression that refused doc-less depts).
                    _new_group_id = tid_in
                    _new_group_doc = {
                        'kind': 'group', 'group_id': gid_g, 'name': t['name'],
                        'participants': t['participants'], 'topics': ['General'],
                        'created_by': email, 'created_at': _now_iso(), 'updated_at': _now_iso(),
                    }
                else:
                    # Custom groups: opening the chat is create_gchat's job
                    # alone (admin door, audit entry, notifications; D30-R4).
                    return jsonify({'success': False, 'error': 'This group has no chat yet. A group admin can open one from the group page.'}), 404
        parts = list(t.get('participants') or [])
        if email not in parts:
            # D78-150: an editor joins a 1:1 or a desk ticket they oversee,
            # because that IS the desk. A group's own chat is not the desk:
            # its voice belongs to its members, exactly as its feed does.
            if _is_group_thread(tid_in):
                return jsonify({'success': False, 'error': GROUP_VOICE_MSG}), 403
            if not _is_editor():
                return jsonify({'success': False, 'error': 'You are not in this conversation.'}), 403
            # D78-1005: joining a private conversation is never silent. The
            # row, the note to its people and the audit entry are written
            # below, once every wall has passed.
            if not _is_ticket_thread(tid_in):
                _onlooker_joins = list(parts)
            parts = sorted(set(parts + [email]))
        # D37 (required): a CLOSED desk ticket takes no user replies - the
        # opener requests reopening instead (admins may still write).
        if _is_ticket_thread(tid_in) and (t.get('status') or 'open') == 'closed' and not _is_editor():
            return jsonify({'success': False, 'error': 'This ticket is closed. Use Request reopening to make your case.'}), 409
        tid = tid_in
        recipients = [p for p in parts if p != email]
        _tmeta = {'participants': parts}
        if not sched:
            # A share with no words still IS a conversation: the preview
            # says so instead of an empty string that hides the thread
            # from every list (QA2-B-4). D79-25: the message's own moment.
            _tmeta.update({'updated_at': _sent_at, 'last_body': plain_preview(body)[:120] or _wordless_preview(), 'last_from': email})
        topic = t.get('topic')
        if t.get('kind') == 'group' and topic_in:
            topics = [x for x in (t.get('topics') or ['General']) if isinstance(x, str)]
            # D78-969: a thread name is matched in any case, the rule
            # chat_topic already holds (D52-04), and the message and its
            # notification carry the thread's stored name. 'general' is the
            # home thread; only a name no thread wears adds a thread.
            _canon = next((x for x in ['General'] + topics if x.lower() == topic_in.lower()), None)
            if _canon:
                topic_in = _canon
            else:
                if _mod.check_text(topic_in):   # D78-1911: nothing is written before this point
                    return jsonify({'success': False, 'error': NAME_HOUSE_RULES_MSG}), 400
                _tmeta['topics'] = topics + [topic_in]
        if t.get('kind') == 'group':
            _grp_topic = topic_in or 'General'
            if not sched:
                # D79-25: the thread it lands in files its newest message.
                _tmeta['topic_at'] = _topic_at_patch(t, _grp_topic, _sent_at)
            if not gch:
                _tmeta['kind'] = 'group'   # D79-26: a healed hand-made group is written as one
        if topic:
            note = sender + ' replied in "' + topic + '": ' + _note_phrase(False)
        elif t.get('kind') == 'group':
            # D79-26: an unnamed hand-made group is called by the people each
            # recipient shares it with ("Dove in Christian and Esmeralda"),
            # never "your group"; a stored name wins.
            _gn_parts, _gn_roster = list(parts), (_roster_rows() if not t.get('name') else [])

            def _group_note(r):
                return (sender + ' in ' + (t.get('name') or chat_title_for({'participants': _gn_parts}, r, _gn_roster) or 'your group')
                        + (' (' + topic_in + ')' if topic_in else '') + ': ' + _note_phrase(False))
            note = ''
        else:
            note = sender + ' ' + _note_phrase(True)
    else:
        if not to or to == email:
            return jsonify({'success': False, 'error': 'Pick a teammate to message.'}), 400
        tid = _thread_id(email, to)
        recipients = [to]
        _tmeta = {'participants': sorted([email, to])}
        if not sched:
            _tmeta.update({'updated_at': _sent_at, 'last_body': plain_preview(body)[:120] or _wordless_preview(), 'last_from': email})   # D79-25
        note = sender + ' ' + _note_phrase(True)   # D78-966

    # A members-only or hidden post never travels to someone who cannot see
    # it on the feed (the card would leak the content).
    if post_card:
        blocked = [r for r in recipients if not _post_visible_to(shared, r)]
        if blocked:
            names = _names_list(sorted(blocked, key=lambda b: _person_name(b).lower()))   # D78-1003
            return jsonify({'success': False, 'error': f'{names} cannot see that post (it is members-only), so it cannot be shared with them. Post it to everyone (shown in the group) and share that instead.'}), 400
    # D79-46 (TS-B2): a message in a ticket is new activity, so an archived
    # ticket comes back to the inbox FIRST, with its BriteSide row landing
    # above the message (the message's moment is taken again after the row),
    # the way every other act brings a ticket back. Every wall has passed by
    # here, so a refused send never moves a ticket.
    _desk_c = _deps.get('desk')
    if _desk_c and tid_in and _is_ticket_thread(tid) and _desk_c.unarchive(tid, t):
        _sent_at = _now_iso()
        if not sched:
            _tmeta['updated_at'] = _sent_at
            if _grp_topic:
                _tmeta['topic_at'] = _topic_at_patch(t, _grp_topic, _sent_at)
    # The thread summary (and a brand-new group doc) lands only after every
    # wall has passed (D30-R2/R3): a refused send never creates, bumps, or
    # re-previews a conversation.
    if _new_group_doc is not None and tid == _new_group_id:
        _db().collection(CHATS_COLLECTION).document(tid).set(_new_group_doc)
        if tid.startswith('grp__'):
            # D78-1008: a hand-made group conversation opens with the row
            # saying who started it and with whom, stamped at the chat's own
            # birth so it sits above the first message. It is the same
            # centred system row a rename or a membership change writes, and
            # `opener` keeps it out of the unread count (the first message
            # is what is new). Department shells are not started by anyone.
            _others = sorted([x for x in _new_group_doc.get('participants') or [] if x != email],
                             key=lambda x: _person_name(x).lower())
            _gname = _new_group_doc.get('name') or ''
            _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').add({
                'action': True, 'opener': True, 'from': email, 'from_name': sender,
                'body': (f'started the group conversation "{_gname}" with ' if _gname
                         else 'started this group conversation with ') + _names_list(_others),
                'created_at': _new_group_doc.get('created_at') or _now_iso(),
            })
    _db().collection(CHATS_COLLECTION).document(tid).set(_tmeta, merge=True)
    if _onlooker_joins is not None:
        # D78-1005: an editor who writes into a conversation they were not in
        # joins it in plain sight: a centred row in the conversation, a note
        # to each of its people, and an entry on the audit trail.
        _onlooker_join(tid, t, _onlooker_joins, email, sender,
                       'Wrote in the conversation as an editor, so joined it.')
    msg_doc = {
        'from': email,
        'from_name': sender,
        'body': body,
        'topic': topic_in or '',
        'created_at': _sent_at,   # D79-25: the moment its thread files
    }
    # Photos, GIFs and stickers ride chats (D7-36); a post takes no sticker (ART-HD2).
    chat_media = _media_peek
    if chat_media:
        msg_doc['media'] = chat_media[:4]
        # D81-01 (spec 1.9.1, LM-7's "the same for chat attachments"): the
        # message carries each attachment's size, read from its upload record.
        _cm_dims, _cm_dom = _media_dims_for(chat_media[:4])
        if _cm_dims:
            msg_doc['media_dims'] = _cm_dims
        if _cm_dom:
            msg_doc['media_dom'] = _cm_dom
    # Replying to a message (D6-31): the reply carries the original's id and
    # a server-built snippet, so tapping the quote can jump back to it.
    reply_to = (data.get('reply_to') or '').strip() if isinstance(data.get('reply_to'), str) else ''
    if reply_to:
        rsnap = _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').document(reply_to).get()
        rdoc = (rsnap.to_dict() or {}) if rsnap.exists else {}
        msg_doc['reply_to'] = reply_to
        if (not rsnap.exists or rdoc.get('unsent') or rdoc.get('action')
                or _hidden_sched(rdoc, "")):
            # D78-2109: the quoted message is gone (unsent, or a scheduled one
            # taken back before it went), is an action record, or is a
            # scheduled message only its sender may see. The reply still
            # sends, the WhatsApp way, and its quote says the original is
            # gone: an unsent message's record used to be quoted as the words
            # "unsent a message", and a missing one was dropped in silence,
            # so the reply read as a message about nothing. A hidden
            # scheduled message's words never reach anyone through a quote.
            msg_doc['reply_from'] = (rdoc.get('from_name') or '') if rdoc.get('unsent') else ''
            msg_doc['reply_snip'] = ''
            msg_doc['reply_unsent'] = True
        else:
            msg_doc['reply_from'] = rdoc.get('from_name') or rdoc.get('from') or ''
            # D78-132: the quote carries PLAIN words - the
            # writing tools' markers never leak into a quote - and a wordless
            # message is named in the same grammar the previews use.
            # D78-2109: the words end on a whole word (quote_snip, D73-14),
            # never sliced mid-word at 90.
            _rsnip = quote_snip(rdoc.get('body') or '', 90)
            if not _rsnip:
                _rsnip = _wordless_label(rdoc.get('post_card'), rdoc.get('poll'), rdoc.get('media'))
            msg_doc['reply_snip'] = _rsnip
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
        _live_sched(tid, deliver_at)   # D78-2381: the first pulse after its moment delivers it
    elif tid_in and _is_ticket_thread(tid):
        _ticket_reply_hooks(tid, t, email, sender, _sent_at)   # D79-46 (TS-B2): first reply, the Replies count
    if post_card:
        # The counter counts conversations reached, not repeat sends: one
        # per (sender, thread), so it cannot be inflated by re-sending.
        try:
            ref, shared2 = _get_post(share_pid)
            keys = [k for k in (shared2.get('share_keys') or []) if isinstance(k, str)]
            my_key = email + '|' + tid
            if my_key not in keys:
                # Atomic sentinels: concurrent sharers never clobber each
                # other (one key per sender+thread, so growth is bounded).
                ref.update({'share_count': _fx.Increment(1),
                            'share_keys': _fx.ArrayUnion([my_key])})
        except Exception:
            pass
    # Sending is reading: the sender is caught up with their own thread.
    # D79-25: in a group conversation that is the thread they wrote in, not
    # the other threads.
    if _grp_topic:
        _db().collection(CHATS_COLLECTION).document(tid).set(
            {'reads_topic': {_read_key(email): {_topic_key(_grp_topic): _now_iso()}}}, merge=True)
    else:
        _db().collection(CHATS_COLLECTION).document(tid).set(
            {'reads': {_read_key(email): _now_iso()}}, merge=True)
    # @mentions inside chats: @all / @everyone reaches the whole thread;
    # @Full Name (or a first name nobody else wears) reaches that member,
    # even with notifications otherwise quiet (D78-967; MH-MENTION: the one
    # chat rule, _chat_mentioned, the page's doors drawn by it too).
    mentioned = _chat_mentioned(body, recipients, email)
    _nl_to = None
    if not sched and tid.startswith('nl__') and _deps.get('desk'):
        # TS-NL (D78-2963): the talk of a newsletter ticket is a desk note that opens the ticket, never a
        # Messages note: the member hears the office, and the office (its handler, else every editor on it)
        # hears the member.
        _nl_to = _deps['desk'].nl_reply_recipients(t, email, recipients)
    if not sched:
        for r in recipients:
            if r in mentioned:
                notify(r, 'mention', sender + ' mentioned you in a chat: ' + preview, thread=tid)
            elif _nl_to is not None:
                if r in _nl_to:
                    notify(r, 'desk', sender + ' wrote in ticket ' + _ticket_number(tid) + ': \u201c' + quote_snip(body or preview, 80) + '\u201d',
                           thread=tid, link='desk:' + tid, actor_name=sender, actor_email=email)
            else:
                notify(r, 'message', _group_note(r) if _group_note else note, thread=tid)   # D79-26
    return jsonify({'success': True, 'thread': tid, 'existing': existing, 'scheduled': sched})


def _is_ticket_thread(tid):
    """Desk tickets: conversations where a person addresses the office."""
    return any(tid.startswith(p) for p in ('dispute__', 'feedback__', 'sugg__', 'gticket__', 'welcome__', 'nl__'))   # TS-NL: nl__


# D79-43 / D79-46 (TS-B2): the desk ticket state fields every list answer
# carries on a ticket ('' until written), the one home for the key set
# (backend/desk.py's module docstring names their meaning).
TICKET_STATE_FIELDS = ('handler', 'handler_name', 'last_handler', 'last_handler_name',
                       'last_action_note', 'last_action_mid', 'closed_at',
                       'first_reply_at', 'first_reply_by',
                       'archived_at', 'archived_by', 'archived_by_name',
                       'ask_pending')   # D78-2668 (TS-F2): a question to decide waits on the ticket


def _ticket_opener(tid, t):
    """The person who opened a ticket: its created_by stamp, or for a doc
    from before the stamp, the key a dispute or feedback id carries, or the
    group request's requester (the list_chats derivation, D35-05)."""
    opener = (t.get('created_by') or '').strip().lower()
    if opener:
        return opener
    if tid.startswith(('dispute__', 'feedback__')) and '__' in tid:
        return tid.split('__')[1].replace('_at_', '@').replace('_', '.')
    groups_mod = _deps.get('groups')
    if tid.startswith('gticket__') and groups_mod:
        g = groups_mod._load_group(tid[len('gticket__'):]) or {}
        return (g.get('requested_by') or '').strip().lower()
    return ''


def _ticket_party(tid, t, sugg=None):
    """TS-NL (D78-2964): the person addressing the office on a ticket, whose
    request it is. It is the opener on every kind but two. A newsletter
    ticket an admin or editor opened (NA from the feed, NB from the builder)
    addresses the member it was opened with (`nl_member`), so that member
    keeps their words as sent, hears the ticket's news and finds it in My
    requests. TS-MYREQ (D78-3047): an idea's ticket (sugg__) is the request
    of the person who wrote the idea (D78-279), read from the suggestion
    itself (`sugg`, when the caller already holds it), never from the
    thread's created_by, which names the admin who pressed Discuss with...
    or grew the idea's ownership shell. It holds on every read, so a
    discussion already in a store comes right without a migration; an idea
    that is gone is nobody's request."""
    if tid.startswith('nl__'):
        return ((t or {}).get('nl_member') or '').strip().lower()
    if tid.startswith('sugg__'):
        if sugg is None:
            try:
                snap = _db().collection('suggestions').document(tid[len('sugg__'):]).get()
                sugg = (snap.to_dict() or {}) if snap.exists else {}
            except Exception:
                sugg = {}
        return ((sugg or {}).get('author_email') or '').strip().lower()
    return _ticket_opener(tid, t)


def _office_voice(tid, t):
    """D78-1912: in a desk ticket only the office edits or unsends its own
    words; the person addressing the office keeps theirs as sent (D35-04).
    The office is the hat that ANSWERS that kind of ticket: the platform
    admins who approve a group request (D78-767), the true admins who decide
    a welcome (D58-02), the desk's editors on every other ticket. The leader
    hat alone is never a voice (the D42 law), and the ticket's opener is the
    person addressing the office whatever hat they wear, except in a
    suggestion discussion, which the office opens among itself."""
    return _office_voice_of(tid, t, _email())


def _office_voice_of(tid, t, email):
    """D79-46 (TS-B2): _office_voice for a named person, so a message's own
    sender can be judged after the fact (the first office reply of a ticket,
    whether it was sent live or delivered from a schedule)."""
    groups_mod = _deps.get('groups')
    who = {'email': (email or '').strip().lower()}
    if tid.startswith('gticket__'):
        hat = bool(groups_mod and groups_mod.is_platform_admin(who))
    elif tid.startswith('welcome__'):
        hat = bool(groups_mod and groups_mod.is_true_admin(who))
    else:
        hat = bool(_deps['is_editor'](who))
    if not hat:
        return False
    return tid.startswith('sugg__') or who['email'] != _ticket_party(tid, t)   # TS-NL: the member, on a newsletter ticket


def _ticket_reply_hooks(tid, t, email, name, at):
    """D79-46 (TS-B2): what an office reply inside a ticket leaves behind for
    the desk's numbers: the ticket's FIRST office reply is stamped once
    (`first_reply_at`, `first_reply_by`; the median first reply in
    GET /api/desk/metrics), and every office reply is a `ticket_reply` row on
    the audit trail (the Replies column). A requester's message stamps
    nothing. Never raises."""
    try:
        if not _is_ticket_thread(tid) or not _office_voice_of(tid, t, email):
            return
        if not t.get('first_reply_at'):
            _db().collection(CHATS_COLLECTION).document(tid).set(
                {'first_reply_at': at, 'first_reply_by': email, 'first_reply_checked': True}, merge=True)
            t['first_reply_at'], t['first_reply_by'] = at, email
        groups_mod_r = _deps.get('groups')
        if groups_mod_r:
            groups_mod_r.log_action('platform', 'ticket_reply', _ticket_label(tid, t), '', target_id=tid)
        _desk_h = _deps.get('desk')
        if _desk_h:
            _desk_h.touch()   # the desk's numbers moved
    except Exception as e:
        _log(f'[FEED] ticket reply hooks failed (non-fatal): {e}')


def _post_label(post):
    """D78-130: a post named on the audit trail the way a
    person would name it - its title, else a short quote of its words, else
    what kind of post it was. The id rides along in the row's target_id."""
    p = post or {}
    title = (p.get('title') or '').strip()
    if title:
        return title[:100]
    words = plain_preview(p.get('body') or '')
    if words:
        return '"' + words[:80] + '"'
    if _post_media_shown(p):   # ART-HD2 (D78-2811)
        return 'a photo post'
    return 'a post'


def _ticket_number(tid):
    """The ticket number the desk shows (D-84, S-121, T-42891): the kind
    letter from the id's prefix, then the id's own digits, or a short stable
    hash when it has none. The exact rule index.html _ticketNumber uses, so
    a number in a notification is the number on the screen."""
    # D78-1913: a welcome ticket is W, as the desk has shown it since D78-277.
    # TS-13 (D79-42): a report is R, the number the desk prints on its row,
    # now that a report is a ticket the desk's notes can name (report__<rid>).
    kind = ('D' if tid.startswith('dispute__') else 'S' if tid.startswith('sugg__')
            else 'G' if tid.startswith('gticket__') else 'W' if tid.startswith('welcome__')
            else 'R' if tid.startswith('report__') else 'T')
    # TS-NL (D78-2965): a newsletter ticket's number is its own series, read
    # from the id's own segment (nl__<f|a|b><number>__<source>), never from a
    # source id's stray digits: NF the member asked from the feed, NA an admin
    # asked from the feed, NB an admin asked from the builder.
    m_nl = _re.match(r'nl__([fab])(\d+)__', tid)
    if m_nl:
        return 'N' + m_nl.group(1).upper() + '-' + m_nl.group(2)
    m = _re.search(r'(\d{2,})', tid)
    digits = m.group(1) if m else ''
    if not digits:
        h = 0
        for ch in tid:
            h = ((h * 31) + ord(ch)) % 100000
        digits = str(h)
    return f'{kind}-{digits}'


def _ticket_label(tid, t=None):
    """D78-130: the ONE way a ticket is named outside its
    own pane - its number and its subject, never a raw store id and never the
    bare words "a desk ticket". A suggestion thread carries `name`, and an
    older one carries neither, so the suggestion's own topic is read."""
    t = t or {}
    subject = (t.get('topic') or thread_display_name(tid, t.get('name')) or '').strip()   # D78-1512
    if not subject and tid.startswith('sugg__'):
        try:
            sd = _db().collection('suggestions').document(tid[len('sugg__'):]).get()
            if sd.exists:
                subject = suggestion_title((sd.to_dict() or {}).get('topic'))   # D78-1512
        except Exception:
            subject = ''
    if not subject and tid.startswith('gticket__'):
        groups_mod_lbl = _deps.get('groups')
        try:
            g_lbl = groups_mod_lbl._load_group(tid[len('gticket__'):]) if groups_mod_lbl else None
            subject = 'Group request: ' + (g_lbl.get('name') or '') if g_lbl else ''
        except Exception:
            subject = ''
    num = _ticket_number(tid)
    return f'{num} "{subject}"' if subject else num


def _ticket_action(tid, actor_email, actor_name, text, note='', opener=False):
    """D35-05 (required): admin actions live INSIDE the ticket's conversation,
    recorded as action rows - never as chat bubbles - and the thread
    remembers who acted last (which may differ from who last spoke).
    D79-43: the row's text is the SHORT verb phrase only ("asked Dustin
    Lemick to decide"); the words it quotes (a question, a reason) ride as
    its `note`, so the header's "Last action" line reads in full at any
    width. The thread keeps the note and the row's id beside the phrase
    (the line jumps to the row), and the row's id is returned. TS-NL: a row
    written as part of a ticket's opening (opener=True: who holds a ticket an
    editor opened, what was asked) is on the record and in the Last action
    line but never news of its own (_count_unread skips `opener` rows)."""
    try:
        row = {'action': True, 'from': actor_email, 'from_name': actor_name,
               'body': text, 'created_at': _now_iso()}
        if note:
            row['note'] = note
        if opener:
            row['opener'] = True
        _, mref = _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').add(row)
        _db().collection(CHATS_COLLECTION).document(tid).set({
            'last_action': text[:120], 'last_action_by': actor_name,
            'last_action_at': _now_iso(), 'updated_at': _now_iso(),
            'last_action_note': note or '', 'last_action_mid': mref.id,
        }, merge=True)
        _desk_a = _deps.get('desk')
        if _desk_a:
            _desk_a.touch()   # D79-46 (TS-B2): every row moves the desk's numbers
        return mref.id
    except Exception as e:
        _log(f'[FEED] ticket action row failed (non-fatal): {e}')
        return ''


def rewrite_welcome_post(post_id, body, portrait, who=None):
    """D58-02 (required): an edit after publishing rewrites the SAME post, so the
    feed never disagrees with the ticket. Returns True when a post changed."""
    if not _db() or not post_id:
        return False
    try:
        ref = _db().collection(POSTS_COLLECTION).document(post_id)
        _snap = ref.get()
        if not _snap.exists:
            return False
        _retire_media_keys(ref, post_id, _snap.to_dict() or {}, [portrait] if portrait else [])
        # D84-B1-PRIVACY (T7): a rewritten portrait passes the hold rule as the first one did; one already held for
        # this welcome stays off it until its person allows it
        _media = [portrait] if portrait else []
        _hire = ((who or {}).get('email') or ((_snap.to_dict() or {}).get('welcome') or {}).get('email') or '').strip().lower()
        if portrait and _hire:
            from backend import faces as _faces_mod
            _plan = _faces_mod.hold_plan(_media, [_hire], SYSTEM_AUTHOR_EMAIL)
            if _plan:
                _hold_write(post_id, dict(_snap.to_dict() or {}, media=_media, author_email=SYSTEM_AUTHOR_EMAIL), _plan, False, SYSTEM_AUTHOR_EMAIL)
            if _plan or any(d.get('url') == portrait and d.get('state') in _faces_mod.HOLD_GUARD for _h, d in _hold_rows(post_id)):
                _media = []
                if _plan:
                    _hold_tell(post_id, dict(_snap.to_dict() or {}, author_email=SYSTEM_AUTHOR_EMAIL))
        ref.set({'body': body, 'media': _media,
                 'welcome': dict(who or {}), 'updated_at': _now_iso()}, merge=True)
        return True
    except Exception as e:
        _log(f'[FEED] welcome rewrite failed (non-fatal): {e}')
        return False


def reopen_ticket_if_closed(tid, thread, actor_email, actor_name, what):
    """D78-148 (the D37 rule, on EVERY door): a closed ticket takes no user
    writes. The Feedback and Dispute forms land in the person's existing
    ticket, so when that ticket was closed the door reopens it - explicitly,
    on the record - instead of writing into a conversation the person can no
    longer answer in. Returns True when it reopened one."""
    if (thread.get('status') or 'open') != 'closed':
        return False
    # D78-1910: reopening answers any standing ask to reopen (D78-129), the
    # way ticket_status clears it, so an open ticket never shows "Reopening
    # asked by" and the opener can ask again after the next close.
    # D79-46: a reopen is new activity, so an archived ticket comes back to
    # the inbox first (its row lands before the reopen's own); D79-43: an
    # open ticket has no "last handled by" any more.
    _desk_r = _deps.get('desk')
    if _desk_r:
        _desk_r.unarchive(tid, thread)
    _db().collection(CHATS_COLLECTION).document(tid).set(
        {'status': 'open', 'status_by': actor_email, 'status_by_name': actor_name,
         'status_at': _now_iso(), 'reopen_requested_by': '',
         'reopen_requested_by_name': '', 'reopen_requested_at': '',
         'last_handler': '', 'last_handler_name': ''}, merge=True)
    _ticket_action(tid, actor_email, actor_name, 'reopened the ticket with ' + what)
    return True


def ticket_action(tid, actor_email, actor_name, text, note=''):
    """Public name for _ticket_action so sibling modules (onboarding, the
    desk) write action rows into their own tickets through the same engine.
    Returns the row's id (D79-43)."""
    return _ticket_action(tid, actor_email, actor_name, text, note)


@feed_bp.route('/api/feed/chats/edit', methods=['POST'])
def chat_edit():
    """D35-04 (required): anyone may edit their OWN chat message, and the thread
    keeps the history for everyone to see right there; every edit also lands
    on the admins' audit trail. The exception is desk tickets - when a person
    is addressing the office, their words stay as sent; only the admin
    conversing may edit (their own messages)."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    data = request.get_json(silent=True) or {}
    tid = (data.get('thread') or '').strip() if isinstance(data.get('thread'), str) else ''
    mid = (data.get('mid') or '').strip() if isinstance(data.get('mid'), str) else ''
    body = _clean_str(data.get('body') or '', 2000)
    if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid) or not _re.fullmatch(r'[A-Za-z0-9_-]{1,80}', mid):
        return jsonify({'success': False, 'error': _BAD_ID}), 400
    if _dept_frozen(tid):
        return jsonify({'success': False, 'error': DEPT_FROZEN_MSG}), 403   # D78-149
    tsnap = _db().collection(CHATS_COLLECTION).document(tid).get()
    gch = _gchat_group(tid)
    if not tsnap.exists and not gch:
        return jsonify({'success': False, 'error': 'That conversation no longer exists.'}), 404
    t = tsnap.to_dict() or {}
    parts = _gchat_members(tid[len('gchat__'):]) if gch else (t.get('participants') or [])
    if email not in parts and not _is_editor():
        return jsonify({'success': False, 'error': 'You are not in this conversation.'}), 403
    groups_mod_e = _deps.get('groups')
    if _is_ticket_thread(tid) and not _office_voice(tid, t):   # D78-1912
        return jsonify({'success': False, 'error': 'Messages to the office stay as sent. Send a follow-up instead.'}), 403
    mref = _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').document(mid)
    msnap = mref.get()
    if not msnap.exists:
        return jsonify({'success': False, 'error': 'That message no longer exists.'}), 404
    m = msnap.to_dict() or {}
    if (m.get('from') or '').lower() != email:
        return jsonify({'success': False, 'error': 'You can only edit your own messages.'}), 403
    if m.get('action'):
        return jsonify({'success': False, 'error': 'Action records cannot be edited.'}), 400
    if isinstance(m.get('ask'), dict):
        # RW2-02 (D79-44): the message that carries a question to decide is
        # the ticket's record of the ask; a wall that lives only in the page
        # is not a wall, so the server refuses the edit in the page's words.
        return jsonify({'success': False, 'error': 'A question to decide is withdrawn from its ticket, not edited.'}), 400
    if not body and not (m.get('media') or m.get('post_card') or m.get('poll')):
        return jsonify({'success': False, 'error': 'Write the new message first.'}), 400
    if _mod.check_text(body):
        return jsonify({'success': False, 'error': 'That message breaks the house rules (vulgar or explicit language). Please rephrase.'}), 400
    old = m.get('body') or ''
    if body == old:
        return jsonify({'success': True, 'unchanged': True})
    # D78-1440: an edit that names somebody new in the conversation tells
    # them, as the send does (the post and comment edits follow the same
    # rule). Only the names the edit adds; a message still waiting for its
    # scheduled moment says nothing now and speaks, with its new words, when
    # it is delivered. MH-MENTION: the one chat rule, _chat_mentioned.
    _rcpts = [p for p in parts if isinstance(p, str) and p.lower() != email]
    edit_mentions = [] if (m.get('deliver_at') and not m.get('delivered')) else sorted(
        _chat_mentioned(body, _rcpts, email) - _chat_mentioned(old, _rcpts, email))
    history = [h for h in (m.get('edit_history') or []) if isinstance(h, dict)][-19:]
    history.append({'body': old, 'at': _now_iso()})
    mref.set({'body': body, 'edited_at': _now_iso(), 'edit_history': history}, merge=True)
    # When the edited message is the thread's latest word, the list preview
    # follows it (best-effort: matched against the stored preview).
    if (t.get('last_from') or '') == email and (t.get('last_body') or '') in (old[:120], plain_preview(old)[:120]):
        _db().collection(CHATS_COLLECTION).document(tid).set({'last_body': plain_preview(body)[:120]}, merge=True)
    if groups_mod_e:
        groups_mod_e.log_action('platform', 'chat_message_edited', tid,
                                f'"{old[:120]}" -> "{body[:120]}"')
    if edit_mentions:
        _sender = m.get('from_name') or _user().get('name') or email
        _preview = quote_snip(body, 80) or 'a message'   # the send's own quote
        for r in edit_mentions:
            notify(r, 'mention', _sender + ' mentioned you in a chat: ' + _preview, thread=tid)
    return jsonify({'success': True})


@feed_bp.route('/api/feed/chats/unsend', methods=['POST'])
def chat_unsend():
    """D78-1421: unsend your OWN message, the Messenger action beside Reply,
    Copy and Edit. The walls are the edit route's walls exactly (a frozen
    department chat, a conversation you are not in, a desk ticket where the
    person addressing the office keeps their words as sent, somebody else's
    message, an action row). A delivered message becomes a centred action row
    that keeps its id and its place ("unsent a message"), so a reply quoting
    it still resolves; its words, media, poll, card, reactions and edit
    history leave the conversation, the quotes that carried them are cleared,
    the notes that quoted it are taken back, and the audit trail keeps the
    record. A scheduled message nobody has received yet is simply removed."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    data = request.get_json(silent=True) or {}
    tid = (data.get('thread') or '').strip() if isinstance(data.get('thread'), str) else ''
    mid = (data.get('mid') or '').strip() if isinstance(data.get('mid'), str) else ''
    if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid) or not _re.fullmatch(r'[A-Za-z0-9_-]{1,80}', mid):
        return jsonify({'success': False, 'error': _BAD_ID}), 400
    if _dept_frozen(tid):
        return jsonify({'success': False, 'error': DEPT_FROZEN_MSG}), 403
    tsnap = _db().collection(CHATS_COLLECTION).document(tid).get()
    gch = _gchat_group(tid)
    if not tsnap.exists and not gch:
        return jsonify({'success': False, 'error': 'That conversation no longer exists.'}), 404
    t = tsnap.to_dict() or {}
    parts = _gchat_members(tid[len('gchat__'):]) if gch else (t.get('participants') or [])
    if email not in parts and not _is_editor():
        return jsonify({'success': False, 'error': 'You are not in this conversation.'}), 403
    groups_mod_u = _deps.get('groups')
    if _is_ticket_thread(tid) and not _office_voice(tid, t):   # D78-1912
        return jsonify({'success': False, 'error': 'Messages to the office stay as sent. Send a follow-up instead.'}), 403
    mcoll = _db().collection(f'{CHATS_COLLECTION}/{tid}/messages')
    mref = mcoll.document(mid)
    msnap = mref.get()
    if not msnap.exists:
        return jsonify({'success': False, 'error': 'That message no longer exists.'}), 404
    m = msnap.to_dict() or {}
    if (m.get('from') or '').lower() != email:
        return jsonify({'success': False, 'error': 'You can only unsend your own messages.'}), 403
    if m.get('action'):
        return jsonify({'success': False, 'error': 'Action records cannot be unsent.'}), 400
    if isinstance(m.get('ask'), dict):
        # RW2-02 (D79-44): a question's card is taken back by withdrawing the
        # question on its ticket, never by unsending the message under it.
        return jsonify({'success': False, 'error': 'A question to decide is withdrawn from its ticket, not unsent.'}), 400
    old = m.get('body') or ''
    old_words = plain_preview(old) or _wordless_label(m.get('post_card'), m.get('poll'), m.get('media'))
    sender = m.get('from_name') or _user().get('name') or email
    removed = bool(m.get('deliver_at') and not m.get('delivered'))
    if removed:
        # Never delivered, so nobody else ever saw it: it simply goes.
        mref.delete()
    else:
        mref.set({'action': True, 'unsent': True, 'from': email, 'from_name': sender,
                  'body': 'unsent a message', 'topic': m.get('topic') or '',
                  'created_at': m.get('created_at') or _now_iso(), 'unsent_at': _now_iso()})
        # A reply that quoted it no longer carries its words.
        try:
            for r in mcoll.where('reply_to', '==', mid).stream():
                mcoll.document(r.id).set({'reply_snip': '', 'reply_unsent': True}, merge=True)
        except Exception as e:
            _log(f'[FEED] unsend quote sweep failed (non-fatal): {e}')
        # The notes that quoted it are taken back: a reaction note names the
        # message itself; a message or mention note is the sender's own line
        # about exactly these words, written within a minute of the send.
        try:
            from datetime import datetime as _dtu
            _mlink = f'chatmsg:{tid}:{mid}'
            _lines = set()
            for _direct in (True, False):
                _lines.add(_chat_note_phrase(old, m.get('post_card'), m.get('poll'), m.get('media'), _direct))
            if old:
                _lines.add('mentioned you in a chat: ' + quote_snip(old, 80))
            try:
                _sent = _dtu.fromisoformat(m.get('created_at') or '')
            except (TypeError, ValueError):
                _sent = None
            for n in _db().collection(NOTIFICATIONS_COLLECTION).where('thread', '==', tid).stream():
                nd = n.to_dict() or {}
                hit = nd.get('link') == _mlink
                if (not hit and _sent is not None and nd.get('type') in ('message', 'mention')
                        and (nd.get('actor_email') or '').lower() == email
                        and any(ln and (nd.get('text') or '').endswith(ln) for ln in _lines)):
                    try:
                        hit = abs((_dtu.fromisoformat(nd.get('created_at') or '') - _sent).total_seconds()) <= 60
                    except (TypeError, ValueError):
                        hit = False
                if hit:
                    _db().collection(NOTIFICATIONS_COLLECTION).document(n.id).delete()
                    _live_note_gone(nd)   # D79-04
        except Exception as e:
            _log(f'[FEED] unsend note sweep failed (non-fatal): {e}')
    # When it was the conversation's latest word, the list preview follows.
    if tsnap.exists and (t.get('last_from') or '') == email and (t.get('last_body') or '') in (
            old[:120], plain_preview(old)[:120], old_words[:120]):
        _db().collection(CHATS_COLLECTION).document(tid).set({'last_body': 'Unsent a message'}, merge=True)
    if groups_mod_u:
        groups_mod_u.log_action('platform', 'chat_message_unsent', tid,
                                f'"{old_words[:120]}"' + (' (scheduled, never delivered)' if removed else ''))
    return jsonify({'success': True, 'removed': removed})


@feed_bp.route('/api/feed/chats/ticket-status', methods=['POST'])
def ticket_status():
    """D35-05 (required): editors close or reopen a desk ticket from inside the
    thread. The act is an action row in the conversation and on the audit
    trail, and the opener is told."""
    if not _db():
        return _no_db()
    email = _email()
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Only editors can do this.'}), 403
    data = request.get_json(silent=True) or {}
    tid = (data.get('thread') or '').strip() if isinstance(data.get('thread'), str) else ''
    status = _clean_str(data.get('status'), 40)   # D78-152
    if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid) or not _is_ticket_thread(tid):
        return jsonify({'success': False, 'error': 'That conversation is not a desk ticket.'}), 400
    if status not in ('open', 'closed'):
        return jsonify({'success': False, 'error': 'A ticket is either open or closed.'}), 400
    tref = _db().collection(CHATS_COLLECTION).document(tid)
    tsnap = tref.get()
    if not tsnap.exists:
        return jsonify({'success': False, 'error': 'That ticket no longer exists.'}), 404
    t = tsnap.to_dict() or {}
    if (t.get('status') or 'open') == status:
        return jsonify({'success': True, 'status': status, 'unchanged': True})
    set_ticket_status(tid, t, status, email, _user().get('name') or email)
    return jsonify({'success': True, 'status': status})


def set_ticket_status(tid, t, status, email, actor):
    """Close or reopen a thread ticket: the one status engine the
    ticket-status route and the desk's "Close and archive" share (D79-46).
    D79-43: closing remembers who held the ticket (`last_handler`, the
    header's "Last handled by") and when it closed (`closed_at`); reopening
    clears the former and brings an archived ticket back to the inbox first."""
    # D78-129: an admin acting on the ticket answers any
    # standing reopening ask, so the next close can be asked about again.
    patch = {'status': status, 'status_by': email, 'status_by_name': actor,
             'status_at': _now_iso(), 'reopen_requested_by': '',
             'reopen_requested_by_name': '', 'reopen_requested_at': ''}
    if status == 'closed':
        patch.update({'closed_at': _now_iso(), 'last_handler': (t.get('handler') or '').lower(),
                      'last_handler_name': t.get('handler_name') or ''})
    else:
        patch.update({'last_handler': '', 'last_handler_name': ''})
        _desk_s = _deps.get('desk')
        if _desk_s:
            _desk_s.unarchive(tid, t)
    _db().collection(CHATS_COLLECTION).document(tid).set(patch, merge=True)
    _ticket_action(tid, email, actor, 'closed the ticket' if status == 'closed' else 'reopened the ticket')
    # D78-130: the trail names the ticket and keeps its id
    # in its own field, so the record stays searchable both ways.
    label = _ticket_label(tid, t)
    groups_mod_t = _deps.get('groups')
    if groups_mod_t:
        groups_mod_t.log_action('platform', 'ticket_' + status, label, '', target_id=tid)
    opener = _ticket_party(tid, t)   # TS-NL: a newsletter ticket tells its member, whoever opened it
    if opener and opener != email:
        # D78-2147: the note ends its sentence, like every other notice.
        notify(opener, 'dispute', actor + (' closed' if status == 'closed' else ' reopened')
               + ' your ticket ' + label + '.', thread=tid)


@feed_bp.route('/api/feed/chats/assign', methods=['POST'])
def ticket_assign():
    """D42-34 / D79-42 (required): tickets have OWNERS. An admin TAKES a ticket
    ({thread}), GIVES it to another admin ({thread, to}) or leaves it with
    nobody ({thread, unassign: true}). `thread` is any desk ticket key,
    report__<rid> included (a report's owner lives on the report). Everyone
    the act touches is told (the D79-42 table: the new handler, the one who
    held it, and the person who raised a thread ticket), the act is an
    action row on the ticket, and the audit trail keeps it as
    ticket_taken, ticket_assigned or ticket_unassigned. Any assignment is
    new activity, so an archived ticket comes back to the inbox."""
    if not _db():
        return _no_db()
    email = _email()
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Only editors can do this.'}), 403
    desk = _deps['desk']
    data = request.get_json(silent=True) or {}
    tid = desk.ticket_key(data.get('thread'))
    to = (data.get('to') or '').strip().lower() if isinstance(data.get('to'), str) else ''
    if not tid:
        return jsonify({'success': False, 'error': 'That conversation is not a desk ticket.'}), 400
    unassign = data.get('unassign') is True
    new_handler = '' if unassign else (to or email)
    if new_handler and not _deps['is_editor']({'email': new_handler}):
        return jsonify({'success': False, 'error': 'Tickets are handled by admins. Pick an admin.'}), 400
    # D45-13 (Required: any ticket can be passed to or taken from another
    # admin): a suggestion with no discussion
    # thread yet is still ownable - the desk grows its ownership shell.
    tref, t = desk.ensure_ticket_doc(tid, email, also=new_handler)
    if t is None:
        return jsonify({'success': False, 'error': 'That ticket no longer exists.'}), 404
    prev = (t.get('handler') or '').lower()
    if prev == new_handler:
        return jsonify({'success': True, 'handler': new_handler, 'handler_name': t.get('handler_name') or '',
                        'unchanged': True})
    actor = _user().get('name') or email
    new_name = _person_name(new_handler) if new_handler else ''
    prev_name = ''
    if prev:
        prev_name = _person_name(prev)
        if prev_name == prev:
            prev_name = t.get('handler_name') or prev   # a handler who left the roster keeps their name
    desk.unarchive(tid, t)
    tref.set({'handler': new_handler, 'handler_name': new_name,
              'handler_at': _now_iso() if new_handler else '', 'handler_by': email}, merge=True)
    # D78-130: every ticket is named the way the desk
    # names it, in notifications and on the audit trail alike.
    label = desk.ticket_label(tid, t)
    groups_mod_a = _deps.get('groups')

    def _audit(action, note, extra):
        if groups_mod_a:
            groups_mod_a.log_action('platform', action, label, note, target_id=tid, extra=extra)

    if not new_handler:
        desk.record_action(tid, email, actor,
                           'left the ticket unassigned' if prev == email else f'took {prev_name} off the ticket')
        if prev != email:
            desk.desk_note(prev, 'desk', f'{actor} took you off the ticket {label}.', tid)
        _audit('ticket_unassigned', 'Nobody handles it now.', {'from': prev})
    elif new_handler == email:
        desk.record_action(tid, email, actor, 'took the ticket' + (f' from {prev_name}' if prev else ''))
        if prev:
            desk.desk_note(prev, 'desk', f'{actor} took over the ticket {label}.', tid)
        _audit('ticket_taken', f'{new_name} handles it', {'to': new_handler, 'from': prev})
    else:
        if prev and prev != email:
            desk.record_action(tid, email, actor, f'moved the ticket from {prev_name} to {new_name}')
            desk.desk_note(prev, 'desk', f'{actor} moved the ticket {label} from you to {new_name}.', tid)
        else:
            desk.record_action(tid, email, actor, f'gave the ticket to {new_name}')
        desk.desk_note(new_handler, 'desk', f'{actor} gave you the ticket {label}.', tid)
        _audit('ticket_assigned', f'{new_name} handles it', {'to': new_handler, 'from': prev})
    # D79-42: the person who raised a thread ticket hears who has it (never
    # for a report: its reporter is not a party to how it is handled). An
    # admin who raised it and held it already heard in the handler's words.
    if new_handler:
        req = desk.requester(tid, t)
        if req and req not in (email, new_handler, prev):
            if not prev:
                desk.desk_note(req, 'desk', f'{new_name} is handling your ticket {label}.', tid)
            else:
                desk.desk_note(req, 'desk', f'Your ticket {label} is now with {new_name}.', tid)
    # D44-32 (Required: a ticket an action was taken on does not stay
    # new, where that applies): taking or assigning a
    # suggestion still marked new moves it to In progress on its own,
    # with the action row saying so.
    if new_handler and tid.startswith('sugg__'):
        sid = tid[len('sugg__'):]
        sref = _db().collection('suggestions').document(sid)
        ssnap = sref.get()
        if ssnap.exists:
            sdoc = ssnap.to_dict() or {}
            if (sdoc.get('status') or 'new') == 'new':
                hist = list(sdoc.get('history') or [])
                hist.append({'status': 'in_progress', 'by': email, 'by_name': actor, 'at': _now_iso(), 'auto': True})
                sref.set({'status': 'in_progress', 'history': hist}, merge=True)
                # D78-1002: the row reads "<name> <did what>", like every
                # other row on this route, and names which way it was taken.
                _ticket_action(tid, email, actor,
                               'moved the status to In progress by taking it on' if new_handler == email
                               else f'moved the status to In progress by giving it to {new_name}')
    return jsonify({'success': True, 'handler': new_handler, 'handler_name': new_name,
                    'unassigned': not new_handler})


@feed_bp.route('/api/feed/chats/nudge', methods=['POST'])
def ticket_nudge():
    """D42-34, kept for older callers: {thread, to, note?} asks a leader to
    decide. D79-44 / TS-06: it is now the desk's question in its "in their
    own words" form (the note is the question), so the answer comes back
    into the ticket as a row and the ticket shows who it is waiting on."""
    if not _db():
        return _no_db()
    email = _email()
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Only editors can do this.'}), 403
    data = request.get_json(silent=True) or {}
    note = _clean_str(data.get('note') or '', 240)
    body, code = _deps['desk'].create_ask(data.get('thread'), data.get('to'),
                                          note or 'What is your decision on this ticket?', '', 'words',
                                          email, _user().get('name') or email)
    return jsonify(body), code


@feed_bp.route('/api/feed/chats/reopen-request', methods=['POST'])
def ticket_reopen_request():
    """D37 (required): the OPENER of a closed desk ticket asks for it back -
    a required reason, attachments welcome - continuing the SAME ticket
    (same number, same thread). The ask lands as an action row plus the
    reasoned message; admins are notified; the ticket stays closed until
    an admin reopens it."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    data = request.get_json(silent=True) or {}
    tid = (data.get('thread') or '').strip() if isinstance(data.get('thread'), str) else ''
    body = _clean_str(data.get('body') or '', 1200)
    media = _clean_media(data.get('media'))
    _fw = _face_wall(email, media + _sent_media(data))   # D84 FC-1 (security C1): a photo waits for Photos of you
    if _fw:
        return _fw
    if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid) or not _is_ticket_thread(tid):
        return jsonify({'success': False, 'error': 'That conversation is not a desk ticket.'}), 400
    if len(body) < 3:
        return jsonify({'success': False, 'error': 'Say why the ticket should reopen.'}), 400
    tsnap = _db().collection(CHATS_COLLECTION).document(tid).get()
    if not tsnap.exists:
        return jsonify({'success': False, 'error': 'That ticket no longer exists.'}), 404
    t = tsnap.to_dict() or {}
    if (t.get('status') or 'open') != 'closed':
        return jsonify({'success': False, 'error': 'This ticket is already open.'}), 400
    opener = (t.get('created_by') or '').lower()
    if email != opener and email not in (t.get('participants') or []):
        return jsonify({'success': False, 'error': 'Only people on this ticket can ask to reopen it.'}), 403
    # D78-129: one ask at a time. While an ask is with the
    # admins, pressing again is refused instead of filing another action row
    # and another notification to every editor. The stamp is cleared the
    # moment an admin acts on the ticket (reopening it, or closing it afresh).
    if t.get('reopen_requested_at'):
        return jsonify({'success': False, 'code': 'reopen_pending',
                        'error': 'Your reopening request is already with the admins.'}), 409
    if _mod.check_text(body):
        return jsonify({'success': False, 'error': 'That message breaks the house rules (vulgar or explicit language). Please rephrase.'}), 400
    sender = _user().get('name') or email
    # D79-46: a reopening request is new activity; an archived ticket comes
    # back to the inbox before the request's own row.
    _desk_q = _deps.get('desk')
    if _desk_q:
        _desk_q.unarchive(tid, t)
    _ticket_action(tid, email, sender, 'requested the ticket be reopened')
    msg = {'from': email, 'from_name': sender, 'body': body, 'created_at': _now_iso()}
    if media:
        msg['media'] = media[:4]
        _rq_dims, _rq_dom = _media_dims_for(media[:4])   # D81-01 (spec 1.9.1): sizes ride chat attachments too
        if _rq_dims:
            msg['media_dims'] = _rq_dims
        if _rq_dom:
            msg['media_dom'] = _rq_dom
    _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').add(msg)
    _db().collection(CHATS_COLLECTION).document(tid).set(
        {'updated_at': _now_iso(), 'last_body': plain_preview(body)[:120], 'last_from': email,
         'reopen_requested_by': email, 'reopen_requested_by_name': sender,
         'reopen_requested_at': _now_iso(),
         'reads': {_read_key(email): _now_iso()}}, merge=True)
    # D78-130: named, not a raw thread id.
    label = _ticket_label(tid, t)
    groups_mod_r = _deps.get('groups')
    if groups_mod_r:
        groups_mod_r.log_action('platform', 'ticket_reopen_requested', label, body[:120], target_id=tid)
    for ed in _deps.get('editor_emails', lambda: [])():
        if ed != email:
            notify(ed, 'dispute', sender + ' asks to reopen the closed ticket ' + label + ': ' + quote_snip(body, 80), thread=tid)
    return jsonify({'success': True})


@feed_bp.route('/api/feed/chats/poll', methods=['POST'])
def chat_poll_act():
    """Vote on (or close) a poll inside a chat message. Body {thread, mid,
    option: int} to vote (null retracts), {close: true} / {open: true} by the
    poll's sender or an editor. Participants only."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    data = request.get_json(silent=True) or {}
    tid = (data.get('thread') or '').strip() if isinstance(data.get('thread'), str) else ''
    mid = (data.get('mid') or '').strip() if isinstance(data.get('mid'), str) else ''
    if not _re.fullmatch(r'[A-Za-z0-9_+-]{1,200}', tid) or not _re.fullmatch(r'[A-Za-z0-9_-]{1,80}', mid):
        return jsonify({'success': False, 'error': _BAD_ID}), 400
    if _dept_frozen(tid):
        return jsonify({'success': False, 'error': DEPT_FROZEN_MSG}), 403   # D78-149
    tsnap = _db().collection(CHATS_COLLECTION).document(tid).get()
    gch = _gchat_group(tid)
    t = tsnap.to_dict() or {}
    parts = _gchat_members(tid[len('gchat__'):]) if gch else (t.get('participants') or [])
    if email not in parts:
        # D78-150: a ballot is a voice. In a group's own chat it belongs to
        # the group's members; elsewhere the editor bypass stands.
        if _is_group_thread(tid):
            return jsonify({'success': False, 'error': GROUP_VOICE_MSG}), 403
        if not _is_editor():
            return jsonify({'success': False, 'error': 'You are not in this conversation.'}), 403
    mref = _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').document(mid)
    msnap = mref.get()
    if not msnap.exists:
        return jsonify({'success': False, 'error': 'Message not found.'}), 404
    d = msnap.to_dict() or {}
    poll = d.get('poll')
    if not isinstance(poll, dict):
        return jsonify({'success': False, 'error': 'No poll on this message.'}), 404
    if 'close' in data or 'open' in data:
        if (d.get('from') or '').lower() != email and not _is_editor():
            return jsonify({'success': False, 'error': 'Only the sender closes their poll.'}), 403
        poll['closed'] = _truthy(data.get('close')) and not _truthy(data.get('open'))
        mref.update({'poll.closed': poll['closed']})   # flag only - never a stale whole-poll copy (D30-R2)
        return jsonify({'success': True, 'poll': poll_view({'poll': poll}, email)['poll']})
    if poll.get('closed'):
        return jsonify({'success': False, 'error': 'This poll is closed.'}), 409
    opt = data.get('option')
    n = len(poll.get('options') or [])
    # D78-151: a ballot is an option INDEX. Python's bool is a subclass of
    # int, so `true` used to sail through this guard and write a junk
    # 'poll.votes.True' key while the vote itself was silently lost.
    if opt is not None and (isinstance(opt, bool) or not isinstance(opt, int) or not 0 <= opt < n):
        return jsonify({'success': False, 'error': 'Pick one of the options.'}), 400
    # Same atomic per-option pattern as post polls.
    patch = {f'poll.votes.{i}': _fx.ArrayRemove([email]) for i in range(n) if i != opt}
    if opt is not None:
        patch[f'poll.votes.{opt}'] = _fx.ArrayUnion([email])
    mref.update(patch)
    poll = (mref.get().to_dict() or {}).get('poll') or poll
    return jsonify({'success': True, 'poll': poll_view({'poll': poll}, email)['poll']})


CHEERS_COLLECTION = 'anniversary_cheers'


def _anniv_window(emp, today):
    """The celebrant's active anniversary window: their day and the five
    days after it, around the NEAREST occurrence. Returns (active, years,
    iso_date, year) for the roster record. D78-122: the window and the year
    both come from that occurrence. ANNIV-DAY (Required 2026-11-29): nothing
    is celebrated before its
    day, so the two days ahead are dates on the card, never a window."""
    am, ad, ay = _as_int(emp.get('anniversary_month')), _as_int(emp.get('anniversary_day')), _as_int(emp.get('anniversary_year'))
    if not (am and ad and ay):
        return False, 0, None, today.year
    adate = nearest_annual(today, am, ad)
    if not adate:
        return False, 0, None, today.year
    delta = (adate - today).days
    years = adate.year - ay
    return (years > 0 and -5 <= delta <= 0), years, adate.isoformat(), adate.year


def _anniv_closed_words(iso_date, today):
    """ANNIV-DAY: why a work anniversary cannot be celebrated now: a day
    still ahead within the week is named, any other is simply not open."""
    try:
        d = type(today).fromisoformat(str(iso_date))
        if 0 < (d - today).days <= 7:
            return f'Their work anniversary is on {d.strftime("%B")} {d.day}. You can celebrate it that day.'
    except (TypeError, ValueError):
        pass
    return 'Their work anniversary window is not open right now.'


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
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    data = request.get_json(silent=True) or {}
    target = (data.get('email') or '').strip().lower() if isinstance(data.get('email'), str) else ''
    if not target or target == email:
        return jsonify({'success': False, 'error': 'Pick a teammate to celebrate.'}), 400
    emp = next((e for e in _deps['list_employees']() if (e.get('email') or '').lower() == target), None)
    if not emp:
        return jsonify({'success': False, 'error': 'They are not on the directory.'}), 404
    today = _deps['now']().date()
    active, years, adate, a_year = _anniv_window(emp, today)
    if not active:
        return jsonify({'success': False, 'error': _anniv_closed_words(adate, today)}), 400
    cid = f'{a_year}-{_read_key(target)}-{_read_key(email)}'
    ref = _db().collection(CHEERS_COLLECTION).document(cid)
    fresh = not ref.get().exists
    _fv_touch()   # D78-2644: a cheer writes no post (the posts stamp it moves is this process's own)
    ref.set({'celebrant': target, 'from': email,
             'from_name': _user().get('name') or email,
             'year': a_year, 'at': _now_iso()})
    # D78-1445: the celebrant's own cheers only, never the whole collection.
    cheers = [cd for cd in (c.to_dict() or {} for c in _db().collection(CHEERS_COLLECTION).where('celebrant', '==', target).stream())
              if cd.get('year') == a_year]
    count = len(cheers)
    if fresh:
        first = sorted(cheers, key=lambda c: c.get('at', ''))[-1]
        text = (f'{first.get("from_name")} celebrated your work anniversary'
                if count == 1 else f'{count} teammates celebrated your work anniversary')
        # ONE accumulating notification per (celebrant, year): re-set the same
        # doc so the count grows and it re-alerts, instead of 20 rows for 20
        # cheers (required).
        _db().collection(NOTIFICATIONS_COLLECTION).document(f'cheer-{a_year}-{_read_key(target)}').set({
            'user_email': target, 'type': 'cheer',
            'actor_name': _user().get('name') or email,
            'link': '', 'text': text, 'post_id': None, 'thread': None,
            'read': False, 'seen': False, 'count': count, 'created_at': _now_iso(),
        })
        _live_people([target], 'notif')   # D79-04
    return jsonify({'success': True, 'cheered': True, 'count': count})


@feed_bp.route('/api/feed/anniversary-post', methods=['POST'])
def anniversary_post():
    """D57-03 (Required 2026-09-10): work anniversaries are never auto-posted.
    The celebrant's OWN manager or a platform admin may START one, and they
    must write it themselves - the client offers a default sentence, the
    words that arrive here are whatever they chose to send. One post per
    person per year, so the feed never carries the same anniversary twice."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    data = request.get_json(silent=True) or {}
    target = (data.get('email') or '').strip().lower() if isinstance(data.get('email'), str) else ''
    # D78-1909: this door is a post door like the composer, so it keeps the
    # composer's two laws: a body past the limit is refused in words (never
    # stored whole, never trimmed in silence), and the house rules read the
    # words before anything reaches the feed. The manager wrote them, so the
    # post is refused with the sentence to act on, not published hidden,
    # and `field: 'body'` tells the client to hand the words back to edit.
    if _body_too_long(data):
        return jsonify({'success': False, 'error': BODY_TOO_LONG_MSG, 'field': 'body'}), 400
    body = _clean_str(data.get('body') or '', BODY_MAX)
    if not target:
        return jsonify({'success': False, 'error': 'Pick a teammate to celebrate.'}), 400
    if not body:
        return jsonify({'success': False, 'error': 'Write a few words first.', 'field': 'body'}), 400
    if _mod.check_text(body):
        return jsonify({'success': False, 'error': 'That post breaks the house rules (vulgar or explicit language). Please rephrase.', 'field': 'body'}), 400
    emp = next((e for e in _deps['list_employees']() if (e.get('email') or '').lower() == target), None)
    if not emp:
        return jsonify({'success': False, 'error': 'They are not on the directory.'}), 404
    today = _deps['now']().date()
    active, years, _adate, a_year = _anniv_window(emp, today)
    if not active:
        return jsonify({'success': False, 'error': _anniv_closed_words(_adate, today)}), 400
    is_manager = (emp.get('manager_email') or '').strip().lower() == email
    if not (is_manager or _viewer_true_admin()):
        # D78-1904: the same vocabulary drift as create_gchat's refusal. The
        # wall is the true-admin set, so a leader is not told a hat he wears
        # would have let him in.
        return jsonify({'success': False, 'error': 'Only their manager or an editor can start this post.'}), 403
    year = a_year
    if anniversary_post_id(target, year):
        return jsonify({'success': False, 'error': 'Their anniversary post is already on the feed.'}), 400
    _stamp = _now_iso()
    ref = _db().collection(POSTS_COLLECTION).add({
        'author_email': email,
        'author_name': _user().get('name') or email,
        'kind': 'quick',
        'title': '',
        'body': body,
        'media': [],
        'link_card': None,
        'category': 'anniversary',
        'reactions': {},
        'comment_count': 0,
        'queue_ref': None,
        'auto_key': f'anniversary-{target}-{year}',
        'celebrant_email': target,
        # D79-20: the banner names the celebrant and their years as they were
        # on the day, so it reads right after a rename or on their next
        # anniversary (older posts fall back to the roster in the client).
        'celebrant_name': (emp.get('name') or '').strip() or target,
        'years': years,
        'created_at': _stamp,
        'updated_at': _stamp,
    })
    pid = ref[1].id if isinstance(ref, tuple) else getattr(ref, 'id', None)
    _fv_touch(pid)   # D78-2644: the feed view's index takes the new post at once
    _db().collection(NOTIFICATIONS_COLLECTION).document(f'annivpost-{year}-{_read_key(target)}').set({
        'user_email': target, 'type': 'anniversary_post',
        'actor_name': _user().get('name') or email,
        'link': '', 'text': f'{_user().get("name") or email} wrote about your work anniversary',
        'post_id': pid, 'thread': None,
        'read': False, 'seen': False, 'created_at': _now_iso(),
    })
    _live_people([target], 'notif')   # D79-04
    return jsonify({'success': True, 'post_id': pid, 'years': years})


@feed_bp.route('/api/feed/feedback', methods=['POST'])
def app_feedback():
    """D29-06: feedback about BriteSide is the platform's OWN form, not a
    third-party popup. {kind: bug|feature|feedback, message, steps?} opens
    (or continues) the caller's feedback thread with every editor - a real
    desk ticket (T- number) the sender follows in My requests. Editors are
    notified; the conversation continues in the thread like any other."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    data = request.json or {}
    kind = (_clean_str(data.get('kind'), 40) or 'feedback').lower()   # D78-152
    if kind not in ('bug', 'feature', 'feedback', 'profile'):   # 'profile' = D44-40's ask-for-a-correction door
        kind = 'feedback'
    message = _clean_str(data.get('message') or '', 1200)
    steps = _clean_str(data.get('steps') or '', 800)
    if len(message) < 3:
        return jsonify({'success': False, 'error': 'Write a little more detail first.'}), 400   # D78-1874: the suggestion box's sibling ends its sentence too
    if not _deps.get('rate_ok', lambda *a: True)('feedback:' + email, 6, 3600):
        return jsonify({'success': False, 'error': 'Plenty of feedback for one hour, thank you. Try again a bit later.'}), 429
    author = _user().get('name') or email
    editors = list(_deps.get('editor_emails', lambda: [])())
    tid = 'feedback__' + _read_key(email)
    doc = _db().collection(CHATS_COLLECTION).document(tid)
    existing = doc.get()
    fdoc = {
        'participants': sorted(set([email] + editors)),
        'topic': author.split(' ')[0] + "'s app feedback",
        'kind': 'feedback',
        'updated_at': _now_iso(),
        'last_body': plain_preview(message)[:120],
        'last_from': email,
        'created_by': email,
        'created_by_name': author,
    }
    if not existing.exists:
        fdoc['created_at'] = _now_iso()
    doc.set(fdoc, merge=True)
    if not existing.exists:
        _ticket_action(tid, email, author, 'opened the ticket')
    # D78-148: a fresh report into a ticket the desk had closed reopens it,
    # so the person can carry their own report on.
    reopened = reopen_ticket_if_closed(tid, existing.to_dict() or {}, email, author, 'a new report')
    # D35 (required): the KIND is ticket meta, never a tag baked
    # into the message container - it lands as an action row, and the
    # message itself stays the person's own words.
    verb = {'bug': 'filed a bug report', 'feature': 'sent a feature wish', 'feedback': 'sent feedback',
            'profile': 'asked the admins for a profile correction'}[kind]   # D45-08 catch: the D44-40 door 500ed - kind was allowed but had no verb
    _ticket_action(tid, email, author, verb)
    body = message + (f'\nSteps: {steps}' if steps else '')
    _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').add({
        'from': email, 'from_name': author, 'body': body,
        'topic': 'General', 'reactions': {}, 'created_at': _now_iso(),
    })
    for ed_email in editors:
        if ed_email != email:
            notify(ed_email, 'feedback',
                   (f'{author} reopened their ticket with new feedback: “{quote_snip(message, 80)}”'
                    if reopened else f'{author} sent app feedback: “{quote_snip(message, 80)}”'),
                   thread=tid)
    return jsonify({'success': True, 'thread': tid, 'existing': existing.exists, 'reopened': reopened})


@feed_bp.route('/api/feed/cheers', methods=['GET'])
def list_cheers():
    """Who celebrated a teammate this year (default: me). Returns the window
    state for the button, the rows for the who-dialog, and whether the
    caller already cheered."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    target = (request.args.get('email') or email).strip().lower()
    emp = next((e for e in _deps['list_employees']() if (e.get('email') or '').lower() == target), None)
    if not emp:
        return jsonify({'success': False, 'error': 'They are not on the directory.'}), 404
    today = _deps['now']().date()
    active, years, adate, a_year = _anniv_window(emp, today)
    rows = sorted([cd for cd in (c.to_dict() or {} for c in _db().collection(CHEERS_COLLECTION).where('celebrant', '==', target).stream())   # D78-1445
                   if cd.get('year') == a_year],
                  key=lambda c: c.get('at', ''), reverse=True)
    return jsonify({'success': True, 'active': active, 'years': years, 'date': adate,
                    'count': len(rows), 'mine': any(c.get('from') == email for c in rows),
                    'cheers': [{'name': c.get('from_name'), 'email': c.get('from'), 'at': c.get('at')} for c in rows]})


@feed_bp.route('/api/feed/dispute', methods=['POST'])
def dispute():
    """Author-initiated dispute over a curation decision (Stand removal or
    not-included). Opens a real Messages thread between the author and every
    editor - the full ticket lives in-platform - and notifies the editors."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    data = request.json or {}
    message = _clean_str(data.get('message') or '', 600)
    post_id = (data.get('post_id') or '').strip() if isinstance(data.get('post_id'), str) else ''
    about = 'Stand removal' if data.get('about') == 'stand_removed' else 'newsletter decision'
    if len(message) < 3:
        return jsonify({'success': False, 'error': 'Write a short message first.'}), 400
    if not _re.fullmatch(r'[A-Za-z0-9_-]{1,80}', post_id):
        return jsonify({'success': False, 'error': _BAD_ID}), 400
    _, dpost = _get_post(post_id)
    if not dpost:
        return jsonify({'success': False, 'error': 'Post not found.'}), 404
    if (dpost.get('author_email') or '').lower() != email and not _is_editor():
        return jsonify({'success': False, 'error': 'You can only dispute decisions about your own posts.'}), 403
    if not _deps.get('rate_ok', lambda *a: True)('dispute:' + email, 5, 3600):
        return jsonify({'success': False, 'error': 'Too many disputes this hour.'}), 429
    author = _user().get('name') or email
    editors = list(_deps.get('editor_emails', lambda: [])())

    # One thread per (author, post): reopening the same dispute continues the
    # existing conversation instead of forking a new one.
    safe = email.replace('@', '_at_').replace('.', '_')
    tid = 'dispute__' + safe + '__' + (post_id or _now_iso()[:10])
    doc = _db().collection(CHATS_COLLECTION).document(tid)
    existing = doc.get()
    ddoc = {
        'participants': sorted(set([email] + editors)),
        'topic': author.split(' ')[0] + "'s dispute: " + about,
        'kind': 'dispute',
        'post_id': post_id,
        'updated_at': _now_iso(),
        'last_body': plain_preview(message)[:120],
        'last_from': email,
        'created_by': email,
        'created_by_name': author,
    }
    if not existing.exists:
        ddoc['created_at'] = _now_iso()
    doc.set(ddoc, merge=True)
    if not existing.exists:
        _ticket_action(tid, email, author, 'opened the ticket')
    # D78-148: a new case made into a ticket the desk had closed reopens it.
    reopened = reopen_ticket_if_closed(tid, existing.to_dict() or {}, email, author, 'a new message')
    _db().collection(f'{CHATS_COLLECTION}/{tid}/messages').add({
        'from': email,
        'from_name': author,
        'body': message,
        'created_at': _now_iso(),
    })
    verb = (' reopens a dispute over a ' if reopened
            else (' continues a dispute over a ' if existing.exists else ' disputes a '))
    # D78-1914: the note QUOTES the message the way the feedback note does,
    # cut at a word with an ellipsis, never the whole case clipped mid-word.
    for ed in editors:
        notify(ed, 'dispute', author + verb + about + ': “' + quote_snip(message, 80) + '”', post_id,
               actor_name=author, thread=tid)
    return jsonify({'success': True, 'thread': tid, 'reopened': reopened})


@feed_bp.route('/api/feed/posts/<post_id>/vote', methods=['POST'])
def vote_poll(post_id):
    """{option: index} casts or moves the caller's single vote; {option: null}
    withdraws it. Anonymous or not applies to every voter alike."""
    if not _db():
        return _no_db()
    if not _valid_id(post_id):
        return jsonify({'success': False, 'error': _BAD_ID}), 400
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    try:
        ref, post = _get_post(post_id)
        if not post or post.get('publish_at') or not _post_visible_to(post, email):
            return jsonify({'success': False, 'error': 'Post not found.'}), 404
        _mute = _post_voice_refusal(post, email)   # D78-1896: a vote is a voice, as in the group's chat
        if _mute:
            return _mute
        if not isinstance(post.get('poll'), dict):
            return jsonify({'success': False, 'error': 'No poll on this post.'}), 404
        poll = post['poll']
        if poll.get('closed'):
            return jsonify({'success': False, 'error': 'This poll is closed.'}), 409
        body = request.get_json(silent=True) or {}
        opt = body.get('option')
        n = len(poll.get('options') or [])
        # D78-151: an index, never a boolean - bool subclasses int, so `true`
        # passed this guard and wrote a 'poll.votes.True' key nobody counts.
        if opt is not None and (isinstance(opt, bool) or not isinstance(opt, int) or not 0 <= opt < n):
            return jsonify({'success': False, 'error': 'Pick one of the options.'}), 400
        # Atomic per-option arrays (same law as reactions): remove me from
        # every other option, union me into the chosen one - concurrent
        # voters never overwrite each other's ballots.
        patch = {f'poll.votes.{i}': _fx.ArrayRemove([email]) for i in range(n) if i != opt}
        if opt is not None:
            patch[f'poll.votes.{opt}'] = _fx.ArrayUnion([email])
        ref.update(patch)
        post = ref.get().to_dict() or post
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
        return jsonify({'success': False, 'error': 'No poll on this post.'}), 404
    if not _can_touch(post):
        return jsonify({'success': False, 'error': 'Not allowed.'}), 403
    body = request.get_json(silent=True) or {}
    closed = not _truthy(body.get('open'))
    # Dotted write touches ONLY the flag - a vote landing mid-request is
    # never clobbered by a stale whole-poll copy (D30-R2).
    ref.update({'poll.closed': closed})
    return jsonify({'success': True, 'closed': closed})


@feed_bp.route('/api/feed/posts/<post_id>/follow', methods=['POST'])
def follow_post(post_id):
    """Toggle 'Also notify me about this post' for the caller. Body {on: bool};
    returns {following}. Authors are always notified and cannot follow."""
    if not _db():
        return _no_db()
    if not _valid_id(post_id):
        return jsonify({'success': False, 'error': _BAD_ID}), 400
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    try:
        ref, post = _get_post(post_id)
        if post and (post.get('publish_at') or not _post_visible_to(post, email)):
            # Scheduled or walled: it does not exist for this caller (D30-R3).
            return jsonify({'success': False, 'error': 'Post not found.'}), 404
        if not post:
            return jsonify({'success': False, 'error': 'Post not found.'}), 404
        body = request.get_json(silent=True) or {}
        on = _truthy(body.get('on', True))
        followers = [f for f in (post.get('followers') or []) if isinstance(f, str)]
        # Atomic toggle (D30-R2): concurrent followers never clobber the list.
        if on and email != post.get('author_email'):
            ref.update({'followers': _fx.ArrayUnion([email])})
            following = True
        else:
            ref.update({'followers': _fx.ArrayRemove([email])})
            following = False
        return jsonify({'success': True, 'following': following})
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
        return jsonify({'success': False, 'error': _BAD_ID}), 400
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    body = request.get_json(silent=True) or {}
    reason = _clean_str(body.get('reason'), 80)
    if reason not in REPORT_REASONS:
        return jsonify({'success': False, 'error': 'Pick a reason from the list.'}), 400
    detail = _clean_str(body.get('detail'), 600)
    try:
        ref, post = _get_post(post_id)
        if not post or post.get('publish_at') or not _post_visible_to(post, email):
            # No confirming a hidden or members-only post's existence via
            # the report door (D30-R2).
            return jsonify({'success': False, 'error': 'Post not found.'}), 404
        # D78-1000: one OPEN report per person per post. A repeat send is
        # not a new ticket and never pages the editors again; it updates the
        # report the editors already have (the reason picked now, and any new
        # words added below the old ones) and says so. The check sits AFTER
        # the wall above, so a repeat still cannot confirm a hidden post
        # (D30-R2). A report already decided may be filed again, and the
        # system's own catch (source 'system') is never matched to a person.
        for osnap in _db().collection(REPORTS_COLLECTION).where('post_id', '==', post_id).stream():
            od = osnap.to_dict() or {}
            if od.get('comment_id'):
                continue   # CM-1 (D78-2743): a report on one of its comments is another report
            if ((od.get('source') or 'user') == 'user' and (od.get('reporter') or '').lower() == email
                    and (od.get('status') or 'open') == 'open'):
                patch = {'reason': reason, 'updated_at': _now_iso()}
                old_detail = od.get('detail') or ''
                if detail and detail not in old_detail:
                    patch['detail'] = ((old_detail + '\n\n') if old_detail else '') + detail
                _db().collection(REPORTS_COLLECTION).document(osnap.id).update(patch)
                return jsonify({'success': True, 'already': True, 'report_id': osnap.id})
        doc = {
            'post_id': post_id, 'post_author': post.get('author_email'), 'reporter': email,
            'reporter_name': _user().get('name') or email, 'reason': reason, 'detail': detail,
            'source': 'user', 'status': 'open', 'created_at': _now_iso(),
            # D78-965: the excerpt is plain words (the D73-12 preview law), so
            # the reports desk and the audit trail never show writing markers.
            # D78-2093: cut on a whole word and closed with an ellipsis
            # (quote_snip, D73-14), never sliced mid-word at 140.
            'excerpt': quote_snip(post.get('body'), 140),
        }
        _, rref = _db().collection(REPORTS_COLLECTION).add(doc)
        ref.update({'report_count': _fx.Increment(1)})   # atomic: concurrent reporters never drop a count
        for ed in _deps.get('editor_emails', lambda: [])():
            notify(ed, 'report', f'{doc["reporter_name"]} reported a post: {close_sentence(reason)}', post_id)   # D78-945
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
        return jsonify({'success': False, 'error': 'Only editors can do this.'}), 403
    try:
        items = []
        for snap in _db().collection(REPORTS_COLLECTION).stream():
            d = snap.to_dict() or {}
            d['id'] = snap.id
            items.append(d)
        items.sort(key=lambda r: r.get('created_at', ''), reverse=True)
        items = items[:200]
        # D79-43 / D79-46 (TS-B2): a report is a ticket, so its row carries
        # the same state fields ('' until written), and a decided report
        # whose last activity is more than AUTO_ARCHIVE_DAYS old archives
        # itself on this (editor-only) read, bounded to the rows read.
        for r in items:
            for _k in TICKET_STATE_FIELDS:
                r.setdefault(_k, '')
        _desk_r = _deps.get('desk')
        if _desk_r and _desk_r.auto_archive([('report__' + r['id'], r) for r in items]):
            _live_mark('desk', 'reports')
        # D78-964: a report whose post was deleted before reports closed with
        # their post says so too, from one batched read, so the desk offers
        # no Open post door on any of them.
        try:
            pids = sorted(set(r['post_id'] for r in items
                              if isinstance(r.get('post_id'), str) and r.get('post_id') and not r.get('post_gone')))
            if pids:
                alive = set(s.id for s in _db().get_all([_post_ref(p) for p in pids]) if s.exists)
                for r in items:
                    if isinstance(r.get('post_id'), str) and r.get('post_id') and r['post_id'] not in alive:
                        r['post_gone'] = True
        except Exception as e:
            _log(f'[FEED] report post check failed (non-fatal): {e}')
        return jsonify({'success': True, 'reports': items, 'reasons': list(REPORT_REASONS)})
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
        return jsonify({'success': False, 'error': 'Only editors can do this.'}), 403
    if not _valid_id(rid):
        return jsonify({'success': False, 'error': _BAD_ID}), 400
    body = request.get_json(silent=True) or {}
    status = _clean_str(body.get('status'), 20)
    if status not in ('open', 'dismissed', 'actioned'):
        return jsonify({'success': False, 'error': 'Pick open, dismissed or actioned for the report.'}), 400
    try:
        ref = _db().collection(REPORTS_COLLECTION).document(rid)
        _rsnap = ref.get()
        if not _rsnap.exists:
            return jsonify({'success': False, 'error': 'Report not found.'}), 404
        if ((_rsnap.to_dict() or {}).get('status') or '') == REPORT_POST_DELETED:
            # D78-964: closed with its post. There is nothing left to decide,
            # so no decision (a reopening included) can be written onto it.
            return jsonify({'success': False, 'error': 'The post was deleted, so this report closed with it.'}), 400
        if ((_rsnap.to_dict() or {}).get('status') or '') == REPORT_COMMENT_DELETED:
            # CM-1 (D78-2743): D78-964's rule for a report on a comment that was deleted.
            return jsonify({'success': False, 'error': 'The comment was deleted, so this report closed with it.'}), 400
        _rpid = (_rsnap.to_dict() or {}).get('post_id')
        _rcid = (_rsnap.to_dict() or {}).get('comment_id') or ''   # CM-1 (D78-2743): a report on one comment
        if _rcid and isinstance(_rpid, str) and _rpid and _get_post(_rpid)[1] and not _post_ref(_rpid).collection(COMMENTS_SUBCOLLECTION).document(_rcid).get().exists:
            if status == 'open':
                return jsonify({'success': False, 'error': 'The comment was deleted, so this report cannot be reopened.'}), 400
            status = REPORT_COMMENT_DELETED
            ref.update({'comment_gone': True})
        if isinstance(_rpid, str) and _rpid and not _get_post(_rpid)[1]:
            # D78-964: a report whose post was deleted before reports closed
            # with their post. Reopening it would ask about nothing; any
            # other decision closes it the way a deletion closes it today.
            if status == 'open':
                return jsonify({'success': False, 'error': 'The post was deleted, so this report cannot be reopened.'}), 400
            status = REPORT_POST_DELETED
            ref.update({'post_gone': True})
        was_actioned = ((_rsnap.to_dict() or {}).get('status') or '') == 'actioned'
        # D78-1908: a decision taken on THIS report is its own, so it no
        # longer rides another report's decision (resolved_with is cleared).
        # Only a status that came with a sibling's action carries the link.
        _was = _rsnap.to_dict() or {}
        _desk_d = _deps.get('desk')
        if status == 'open':
            # D78-003: reopening clears the decision stamp, so the queue shows
            # an open report and never a decided one wearing a stale resolver.
            # D79-43 / D79-46 (TS-B2): a reopen is new activity (an archived
            # report comes back to the inbox first) and the report has no
            # "last handled by" while it is open again.
            if _desk_d:
                _desk_d.unarchive('report__' + rid, _was)
            ref.update({'status': status, 'note': _clean_str(body.get('note'), 600), 'resolved_by': '', 'resolved_at': '', 'resolved_with': '',
                        'last_handler': '', 'last_handler_name': ''})
        else:
            # D79-43 (TS-B2): a decision closes the report: it stamps closed_at
            # and remembers who held it (the header's "Last handled by").
            ref.update({'status': status, 'note': _clean_str(body.get('note'), 600), 'resolved_by': _email(), 'resolved_at': _now_iso(), 'resolved_with': '',
                        'closed_at': _now_iso(), 'last_handler': (_was.get('handler') or '').lower(),
                        'last_handler_name': _was.get('handler_name') or ''})
        rep = ref.get().to_dict() or {}
        returned = 0
        if was_actioned and status != 'actioned' and rep.get('post_id'):
            # D78-1908: the reports this action closed with it
            # ("Closed with the actioned report on this post.") were never
            # decided on their own. When the action is taken back they return
            # to the queue as they were, so none is left closed with a
            # decision that no longer stands, and none is counted below as a
            # standing decision of its own.
            for osnap in _db().collection(REPORTS_COLLECTION).where('post_id', '==', rep['post_id']).stream():
                od = osnap.to_dict() or {}
                if (od.get('comment_id') or '') != (rep.get('comment_id') or ''):
                    continue   # CM-1 (D78-2743): a post's reports and each comment's are separate sets
                if osnap.id != rid and od.get('resolved_with') == rid and od.get('status') == 'actioned':
                    if _desk_d:
                        _desk_d.unarchive('report__' + osnap.id, od)   # D79-46 (TS-B2): back in the queue is new activity
                    _db().collection(REPORTS_COLLECTION).document(osnap.id).update({
                        'status': 'open', 'resolved_by': '', 'resolved_at': '', 'resolved_with': '', 'note': '',
                        'last_handler': '', 'last_handler_name': ''})   # D79-43 (TS-B2)
                    returned += 1
        kept_hidden = False
        # D78-284: the desk says what actually happened to the post, so the
        # outcome sentence is never a guess about a branch it cannot see.
        restored = False
        hid = False
        if rep.get('post_id') and not rep.get('comment_id'):
            pref, pdoc = _get_post(rep['post_id'])
            _fv_touch(rep['post_id'] if isinstance(rep['post_id'], str) else None)   # D78-2644: a decision may hide or restore it

            def _standing_hold():
                """D78-003: another report on the same post that still holds it
                down - an actioned sibling, or the system catch while it is
                still open. A post's visibility follows the WHOLE report set,
                never the single record being decided right now."""
                for osnap in _db().collection(REPORTS_COLLECTION).where('post_id', '==', rep['post_id']).stream():
                    if osnap.id == rid:
                        continue
                    od = osnap.to_dict() or {}
                    if od.get('comment_id'):
                        continue   # CM-1 (D78-2743): a comment's report never holds its post down
                    if od.get('status') == 'actioned' and od.get('resolved_with') != rid:
                        # D78-1908: a report closed WITH this one follows it
                        # and is never a decision of its own.
                        return osnap.id
                    if od.get('source') == 'system' and (od.get('status') or 'open') == 'open':
                        return osnap.id
                return None

            if pdoc:
                if status == 'dismissed' and pdoc.get('hidden'):
                    if _standing_hold():
                        # D78-003: this report closes, but the hide belongs to
                        # another standing decision. Restoring here would
                        # silently overturn an editor who already ruled.
                        kept_hidden = True
                    else:
                        pref.update({'hidden': False, 'hidden_reason': '', 'restored_by': _email(), 'restored_at': _now_iso()})
                        restored = True
                        notify(pdoc.get('author_email'), 'report', 'An editor reviewed your hidden post and restored it.', rep['post_id'])
                elif status == 'actioned':
                    if not pdoc.get('hidden'):
                        pref.update({'hidden': True, 'hidden_reason': rep.get('reason') or 'Against the house rules', 'hidden_by': _email()})
                        hid = True
                        notify(pdoc.get('author_email'), 'report', 'An editor hid your post: ' + close_sentence(_reason_to_author(rep.get('reason')) or 'against the house rules') + ' Only you can see it now.', rep['post_id'])   # D78-945
                    # D78-003: the decision covers the post, so the still-open
                    # reports on it close with it and the queue stops asking
                    # about something already decided.
                    for osnap in _db().collection(REPORTS_COLLECTION).where('post_id', '==', rep['post_id']).stream():
                        od = osnap.to_dict() or {}
                        if osnap.id != rid and not od.get('comment_id') and (od.get('status') or 'open') == 'open':   # CM-1: the post's own reports
                            _db().collection(REPORTS_COLLECTION).document(osnap.id).update({
                                'status': 'actioned', 'resolved_by': _email(), 'resolved_at': _now_iso(),
                                'resolved_with': rid, 'note': 'Closed with the actioned report on this post.',
                                # D79-43 (TS-B2): closed with its sibling, so it closes now and keeps its handler
                                'closed_at': _now_iso(), 'last_handler': (od.get('handler') or '').lower(),
                                'last_handler_name': od.get('handler_name') or ''})
                elif status == 'open' and pdoc.get('hidden') and pdoc.get('hidden_by'):
                    # Re-opening an actioned report returns the post to its
                    # pre-decision state (system catches keep their own flag),
                    # unless another standing decision still holds it (D78-003).
                    if _standing_hold():
                        kept_hidden = True
                    else:
                        pref.update({'hidden': False, 'hidden_reason': '', 'hidden_by': ''})
                        restored = True
                if restored:
                    _release_held_newsletter(pref, rep['post_id'], pdoc)   # D78-2102
        elif rep.get('post_id') and rep.get('comment_id') and status != REPORT_COMMENT_DELETED:
            # CM-1 (D78-2743, spec 15): a report on a comment is decided on the comment. Taking action hides
            # it (the hide of the comment's own menu, in the editor's name, with the report's reason) and the
            # still-open reports on it close with it; dismissing or reopening a report whose action hid it
            # shows it again, unless another standing decision on the same comment still holds it (D78-003).
            pref, pdoc = _get_post(rep['post_id'])
            ccid = rep['comment_id']
            ccref = pref.collection(COMMENTS_SUBCOLLECTION).document(ccid)
            _csnap = ccref.get()
            cdoc = (_csnap.to_dict() or {}) if _csnap.exists else None

            def _comment_hold():
                for osnap in _db().collection(REPORTS_COLLECTION).where('post_id', '==', rep['post_id']).stream():
                    od = osnap.to_dict() or {}
                    if osnap.id != rid and od.get('comment_id') == ccid and od.get('status') == 'actioned' and od.get('resolved_with') != rid:
                        return osnap.id
                return None

            if pdoc and cdoc is not None:
                if status == 'actioned':
                    if not cdoc.get('hidden'):
                        _comment_hide_write(rep['post_id'], pdoc, pref, ccref, cdoc, ccid,
                                            rep.get('reason') or 'Against the house rules', '', 'editor', report_id=rid)
                        hid = True
                    for osnap in _db().collection(REPORTS_COLLECTION).where('post_id', '==', rep['post_id']).stream():
                        od = osnap.to_dict() or {}
                        if osnap.id != rid and od.get('comment_id') == ccid and (od.get('status') or 'open') == 'open':
                            _db().collection(REPORTS_COLLECTION).document(osnap.id).update({
                                'status': 'actioned', 'resolved_by': _email(), 'resolved_at': _now_iso(),
                                'resolved_with': rid, 'note': 'Closed with the actioned report on this comment.',
                                'closed_at': _now_iso(), 'last_handler': (od.get('handler') or '').lower(),
                                'last_handler_name': od.get('handler_name') or ''})
                elif status in ('dismissed', 'open') and cdoc.get('hidden') and cdoc.get('hidden_by_report'):
                    if _comment_hold():
                        kept_hidden = True
                    else:
                        _comment_unhide_write(rep['post_id'], pdoc, pref, ccref, cdoc, ccid, _clean_str(body.get('note') or '', 300))
                        restored = True
        groups_mod_a = _deps.get('groups')
        if groups_mod_a:
            # The full note goes on the record - log_action's own 300 cap is
            # the only clip, so the audit page never shows a cut sentence.
            # The trail names the report like a person would (reason plus
            # the post's excerpt), never a raw store id (D30-R4).
            _target = (rep.get('reason') or 'report')
            if rep.get('excerpt'):
                # D78-965: a report stored before the plain excerpt reads clean too.
                # D78-2093: the quote ends on a whole word with an ellipsis
                # (quote_snip), sized so the 120-character target never cuts it.
                _target += ': "' + quote_snip(rep['excerpt'], max(20, min(60, 116 - len(_target)))) + '"'
            groups_mod_a.log_action('platform', 'report_' + status, _clean_str(_target, 120), _clean_str(body.get('note') or '', 300))
        if _desk_d:
            # D79-43 (TS-B2): the decision is the report's own action row (its
            # history, the D37 record), in the editor's name, saying what
            # actually happened to the post (D78-284), with the editor's note
            # as the row's note; it is also the report's last action.
            _what = 'comment' if rep.get('comment_id') else 'post'   # CM-1 (D78-2743)
            _row = ('reopened the report' + (' and restored the comment' if restored and _what == 'comment' else '') if status == 'open'
                    else 'closed the report, because its post was deleted' if status == REPORT_POST_DELETED
                    else 'closed the report, because its comment was deleted' if status == REPORT_COMMENT_DELETED
                    else 'dismissed the report' + (' and restored the ' + _what if restored else '') if status == 'dismissed'
                    else 'took action on the report' + (' and hid the ' + _what if hid else ''))
            _desk_d.record_action('report__' + rid, _email(), _user().get('name') or _email(), _row,
                                  _clean_str(body.get('note') or '', 300))
        # D78-003: the desk says so when a decision elsewhere keeps the post down.
        return jsonify({'success': True, 'status': status, 'kept_hidden': kept_hidden,
                        'restored': restored, 'hid': hid, 'returned': returned})   # D78-1908: reports back in the queue
    except Exception as e:
        _log(f'[FEED] report_status error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


def _fuzzy_hit(text, tokens):
    """True when every query token appears in text - exactly, or as a
    one-typo token (one char wrong, missing, extra, or two swapped) for
    tokens of 4+ letters. The universal search's forgiveness (D26)."""
    if not tokens:
        return False
    low = text.casefold()
    words = _re.findall(r'[a-z0-9]+', low)
    for tok in tokens:
        if tok in low:
            continue
        if len(tok) < 4:
            return False
        hit = False
        for w in words:
            if abs(len(w) - len(tok)) > 1:
                continue
            # one edit (or one adjacent swap) at most, checked cheaply
            if len(w) == len(tok):
                diff = [i for i in range(len(w)) if w[i] != tok[i]]
                if len(diff) <= 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                                      and w[diff[0]] == tok[diff[1]] and w[diff[1]] == tok[diff[0]]):
                    hit = True
                    break
            else:
                a, b = (w, tok) if len(w) > len(tok) else (tok, w)
                for i in range(len(a)):
                    if a[:i] + a[i + 1:] == b:
                        hit = True
                        break
                if hit:
                    break
        if not hit:
            return False
    return True


@feed_bp.route('/api/feed/search-posts', methods=['GET'])
def search_posts():
    """The universal search's post lane (D26): ?q= over the newest 500
    visible posts - title, body, author - through _post_visible_to, so a
    members-only group's posts surface only for its members. Forgiving of
    slight mistypes (_fuzzy_hit). Returns at most 12, newest first."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    q = (request.args.get('q') or '').strip()
    if len(q) < 2:
        return jsonify({'success': True, 'posts': []})
    # D42-11: &media=1 keeps only posts carrying photos or videos.
    # D42-13: &group= / &event= scope the POST lane to one page's posts
    # (the other search lanes - people, settings - stay universal).
    media_only = (request.args.get('media') or '') in ('1', 'true')
    want_group = (request.args.get('group') or '').strip().lower()
    want_event = _canon_event(request.args.get('event'))
    _wtag = _corner_tag(want_event) if want_event else ''   # D73-11
    tokens = _re.findall(r'[a-z0-9]+', q.casefold())
    hits = []
    try:
        scan = (_db().collection(POSTS_COLLECTION)
                .order_by('created_at', direction=_fx.Query.DESCENDING)
                .limit(500).stream())
        for snap in scan:
            post = snap.to_dict() or {}
            if post.get('publish_at') or not _post_visible_to(post, email):
                continue
            if media_only and not _post_media_shown(post):
                continue   # ART-HD2 (D78-2811): a sticker an older post stores is no photo
            if want_group and (post.get('group_id') or '').lower() != want_group \
                    and want_group not in [str(t).lower() for t in (post.get('tag_groups') or [])]:
                continue
            if want_event and not _in_corner(post, want_event, _wtag):
                continue
            hay = ' '.join([post.get('title') or '', _re.sub(r'<[^>]+>', ' ', post.get('body') or ''),
                            post.get('author_name') or '', post.get('author_email') or ''])
            if not _fuzzy_hit(hay, tokens):
                continue
            _heal_frozen_today(snap.reference, post)   # D78-1894: the snippet reads the healed words (D78-1446)
            body_txt = plain_preview(post.get('body'))   # D73-12: the one preview grammar (underscores in names and emails survive)
            hits.append({
                'id': snap.id,
                'title': (post.get('title') or '')[:90],
                'snippet': body_txt[:120],
                'author_name': post.get('author_name') or '',
                'author_email': (post.get('author_email') or '').lower(),
                'category': post.get('category') or 'general',
                'created_at': post.get('created_at') or '',
                'group_id': post.get('group_id') or '',
                'thumb': next(iter(_post_media_shown(post)), ''),   # ART-HD2 (D78-2811)
            })
            if len(hits) >= 12:
                break
        return jsonify({'success': True, 'posts': hits})
    except Exception as e:
        print(f'[FEED] search failed: {e!r}', flush=True)
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


def _group_name_of(gid):
    """A group's display name for album labels; the id itself as a fallback."""
    g = _deps.get('groups')
    if not g or not gid:
        return gid or ''
    try:
        doc = g._load_group(gid) or {}
        return doc.get('name') or gid
    except Exception:
        return gid


def _folder_photos(want_event, want_events, series_corners, want_group, want_person):
    """D79-13: the live photos people added to event folders on Drive, in the
    /api/feed/photos item shape (eventphotos.feed_item), for the same filter
    the post photos answer: one corner (?event=), several (?events=), a
    recurring gathering (?series=), a group's own events (?group=), one
    uploader (?person=) or the whole feed. Each photo is walled by its
    event's corner (events._visible_corner, the D42 rule), so a members-only
    group's event photos never reach anyone outside it, and a photo whose
    occurrence folder sits in Drive's trash stays hidden. Nothing is read
    while BriteSide is not connected to Drive, so the local server answers
    exactly as before."""
    dm = _deps.get('drive')
    events_mod = _deps.get('events')
    if not dm or not events_mod or not dm.connected():
        return []
    from backend.eventphotos import feed_item
    corners, hidden = {}, {}

    def corner(eid):
        if eid not in corners:
            try:
                ev = events_mod.resolve_corner(eid) if eid else None
            except Exception:
                ev = None
            corners[eid] = ev if (ev and not ev.get('milestone') and events_mod._visible_corner(ev)) else None
        return corners[eid]

    rows = []
    try:
        if want_event or want_events is not None or series_corners is not None or want_group:
            if series_corners is not None:
                evs = list(series_corners)
            elif want_group:
                evs = [e for e in events_mod.group_events(want_group)
                       if not e.get('milestone') and events_mod._visible_corner(e)]
            else:
                ids = [want_event] if want_event else [w[0] for w in want_events]
                evs = [corner(i) for i in ids]
            for ev in evs:
                if ev:
                    corners[ev['id']] = ev
                    rows.extend(dm.rows_for_event(ev['id']))
        else:
            q = _db().collection(dm.PHOTOS)
            if want_person:
                q = q.where('uploader_email', '==', want_person)
            else:
                q = q.order_by('created_at', direction=_fx.Query.DESCENDING).limit(400)
            for snap in q.stream():
                d = snap.to_dict() or {}
                d['id'] = snap.id
                eid = d.get('event_id') or ''
                if d.get('status') != 'live' or not corner(eid):
                    continue
                if eid not in hidden:
                    hidden[eid] = dm._hidden_folders(eid)
                if d.get('folder_id') in hidden[eid]:
                    continue
                rows.append(d)
    except Exception as e:
        print(f'[FEED] reading the event folder photos failed: {e!r}', flush=True)
        return []
    out = []
    for r in rows:
        it = feed_item(r, corners.get(r.get('event_id') or '') or {})
        if want_person:
            it['group_name'] = ''
        out.append(it)
    return out


@feed_bp.route('/api/feed/photos', methods=['GET'])
def feed_photos():
    """The photo gallery (R2-06, Dylanne 2026-09-01): every image from posts
    the viewer is allowed to see - the general feed plus their own groups -
    newest first. Visibility runs through _post_visible_to, the same gate
    the feed and single-post routes use, so a members-only group's photos
    never leak. Videos are excluded (images only)."""
    if not _db():
        return _no_db()
    email = _email()
    video_exts = ('.mp4', '.mov', '.webm', '.m4v')
    # D21-01: ?event=<event id> narrows to one event corner's photos,
    # ?group=<id> to one group's - the per-event gallery and any future
    # group wall. Posts store event_tags as EVENT IDS (the hashtag in a
    # body resolves to the event's id), so the filter speaks ids; a leading
    # '#' is tolerated and stripped.
    want_event = _canon_event(request.args.get('event'))
    _wtag = _corner_tag(want_event) if want_event else ''   # D73-11
    # D78-1748: ?events=<id>,<id>,... gathers several corners at once - a
    # recurring gathering's combined gallery. Each id is admitted the way
    # its own corner admits a post (_in_corner: stored event_tags OR the
    # post's own #tag), so the combined gallery holds exactly the photos
    # its corners hold. The gallery used to filter on event_tags in the
    # browser and missed every photo that reached a corner by its #tag.
    # An empty or unreadable list gathers nothing, never everything.
    want_events = None
    if request.args.get('events') is not None:
        want_events = []
        for raw in (request.args.get('events') or '').split(',')[:60]:
            cid = _canon_event(raw)
            if cid and cid not in [w[0] for w in want_events]:
                want_events.append((cid, _corner_tag(cid)))
    # D79-13: ?series=<key> gathers a recurring gathering's photos on the
    # server: every occurrence (events.series_events, the same rule that
    # names its Drive series folder) the viewer may see, each admitted the
    # way its own corner admits a post. The browser used to fetch photos by
    # a list of occurrence ids it worked out itself. An unknown or empty
    # key gathers nothing, never everything.
    series_corners = None
    if request.args.get('series') is not None:
        series_corners = []
        events_mod = _deps.get('events')
        raw_series = (request.args.get('series') or '').strip()[:120]
        if raw_series and events_mod and hasattr(events_mod, 'series_events'):
            series_corners = [ev for ev in events_mod.series_events(raw_series)
                              if not ev.get('milestone') and events_mod._visible_corner(ev)]
    series_tags = [(ev['id'].lower(), (ev.get('tag') or '').lstrip('#').lower(), (ev.get('status') or 'active') == 'active')
                   for ev in (series_corners or [])]
    ev_names = {}

    def _photo_event(post, matched):
        """D79-13: the corner a post's photo is shown under, and its name
        when the viewer may see that corner."""
        eid = matched or next((str(t) for t in (post.get('event_tags') or []) if t), '')
        if eid and eid not in ev_names:
            ev_names[eid] = ''
            events_mod2 = _deps.get('events')
            try:
                c = events_mod2.resolve_corner(eid) if events_mod2 else None
                if c and events_mod2._visible_corner(c):
                    ev_names[eid] = c.get('name') or ''
            except Exception:
                pass
        return eid, ev_names.get(eid, '')

    def _series_match(post):
        """D79-13: the occurrence a post belongs to inside ?series=: its
        stored tag first, then its #tag in the text, a live occurrence
        before a cancelled one that shares the tag (D78-392)."""
        stored = [str(t).lower() for t in (post.get('event_tags') or [])]
        for cid, _tg, _live in series_tags:
            if cid in stored:
                return cid
        for live_first in (True, False):
            for cid, tg, live in series_tags:
                if live == live_first and _in_corner(post, cid, tg):
                    return cid
        return ''

    want_group = (request.args.get('group') or '').strip().lower()
    # D63-01 (required): ?person=<email> compiles ONE person's photos for their
    # profile gallery - everything they posted anywhere the VIEWER may see,
    # plus the posts they were tagged in, plus their own profile and cover
    # pictures. Nothing is copied: this collects the URLs already stored on
    # those documents, so a person's gallery costs no extra storage. The
    # group wall is the feed's own `_post_visible_to`, so someone outside a
    # members-only group sees no trace of its photos - not a blurred one.
    want_person = (request.args.get('person') or '').strip().lower()
    photos = []
    try:
        scan = (_db().collection(POSTS_COLLECTION)
                .order_by('created_at', direction=_fx.Query.DESCENDING)
                .limit(400).stream())
        for snap in scan:
            post = snap.to_dict() or {}
            if post.get('publish_at') or not _post_visible_to(post, email):
                continue
            if want_event and not _in_corner(post, want_event, _wtag):
                continue
            matched = want_event or ''
            if want_events is not None:
                matched = next((w for w, t in want_events if _in_corner(post, w, t)), '')
                if not matched:
                    continue   # D78-1748
            if series_corners is not None:
                matched = _series_match(post)
                if not matched:
                    continue   # D79-13
            if want_group and (post.get('group_id') or '').lower() != want_group \
                    and want_group not in [str(t).lower() for t in (post.get('tag_groups') or [])]:
                continue   # D42-11: a post TAGGED into the group belongs in its gallery too
            if want_person:
                author = (post.get('author_email') or '').lower()
                tagged = [str(t).lower() for t in (post.get('tagged_people') or [])]
                if author != want_person and want_person not in tagged:
                    continue
            _ev_pair = None
            for url in (post.get('media') or []):
                if not isinstance(url, str) or url.lower().endswith(video_exts):
                    continue
                if _is_sticker_url(url):
                    continue   # D54-02 (Required: stickers are not photos)
                if _ev_pair is None:
                    _ev_pair = _photo_event(post, matched)   # D79-13
                photos.append({
                    'url': url,
                    'post_id': snap.id,
                    'author_email': (post.get('author_email') or '').lower(),
                    'author_name': post.get('author_name') or '',
                    'created_at': post.get('created_at') or '',
                    'event_tags': post.get('event_tags') or [],
                    'group_id': post.get('group_id') or '',
                    'kind': 'post' if (post.get('author_email') or '').lower() == want_person else 'tagged',
                    # D64-03: albums are named by their group, so a members-only
                    # group becomes its own album - and only its members ever
                    # receive the entry at all (the wall above).
                    'group_name': _group_name_of(post.get('group_id')) if (want_person and post.get('group_id')) else '',
                    # D79-13: every item says where it came from, so a gallery
                    # mixes post photos and event folder photos in one grid.
                    'source': 'post', 'photo_id': '', 'media_kind': 'photo', 'thumb_url': url, 'view_url': url,
                    'event_id': _ev_pair[0], 'event_name': _ev_pair[1], 'locked': bool(post.get('group_id')),
                })
        if want_person:
            emp = next((e for e in _deps['list_employees']()
                        if (e.get('email') or '').lower() == want_person), None)
            for field, kind in (('photo_url', 'profile'), ('cover_url', 'cover')):
                u = (emp or {}).get(field) or ''
                if isinstance(u, str) and u and not u.lower().endswith(video_exts) and not _is_sticker_url(u):
                    photos.append({'url': u, 'post_id': None,
                                   'author_email': want_person,
                                   'author_name': (emp or {}).get('name') or '',
                                   'created_at': '', 'event_tags': [], 'group_id': '',
                                   'kind': kind,
                                   # D79-13: the shared item fields
                                   'source': 'profile', 'photo_id': '', 'media_kind': 'photo', 'thumb_url': u,
                                   'view_url': u, 'event_id': '', 'event_name': '', 'locked': False})
            # One entry per image: the same photo used as a profile picture
            # AND posted to the feed is ONE thing this person has.
            seen, unique = set(), []
            for ph in photos:
                if ph['url'] in seen:
                    continue
                seen.add(ph['url'])
                unique.append(ph)
            photos = unique
        # D79-13: the photos people added to the event folders join the post
        # photos, newest first, one entry per image (a folder photo comes
        # through BriteSide's own media route, so it never repeats a post's).
        folder = _folder_photos(want_event, want_events, series_corners, want_group, want_person)
        if folder:
            dm = _deps.get('drive')
            seen, merged = set(), []
            for ph in photos + folder:
                if ph['url'] in seen:
                    continue
                seen.add(ph['url'])
                merged.append(ph)
            photos = sorted(merged, key=lambda ph: dm._epoch(ph.get('created_at')), reverse=True)
        out = {'success': True, 'photos': photos}
        if series_corners is not None:
            # D79-13: the gathering's occurrences that hold photos, newest
            # first, with their true counts, for a gallery grouped by occurrence.
            counts = {}
            for ph in photos:
                k = (ph.get('event_id') or '').lower()
                counts[k] = counts.get(k, 0) + 1
            out['occurrences'] = [{'id': ev['id'], 'name': ev.get('name') or '', 'start': ev.get('start') or '',
                                   'status': ev.get('status') or 'active', 'count': counts[ev['id'].lower()]}
                                  for ev in series_corners if counts.get(ev['id'].lower())]
        return jsonify(out)
    except Exception as e:
        print(f'[FEED] photos failed: {e!r}', flush=True)
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/report-reasons', methods=['GET'])
def report_reasons():
    return jsonify({'success': True, 'reasons': list(REPORT_REASONS)})


@feed_bp.route('/api/feed/stand-reasons', methods=['GET'])
def stand_reasons():
    return jsonify({'success': True, 'reasons': list(STAND_REMOVAL_REASONS)})


NEWSLETTER_REMOVAL_REASONS = (
    'It fits the Stand better than the newsletter',
    'This issue is already full',
    'It needs a little more polish before print',
    'It duplicates something already in the issue',
    'It is not a fit for the newsletter format',
)


# D79-24: the builder inbox's two decisions have lists of their own.
ISSUE_DECLINE_REASONS = (
    'This issue is already full',
    'Something like it is already in this issue',
    'It needs more detail than the post gives',
    'It reads better on the feed than in print',
    'It is not a fit for the newsletter format',
)
ISSUE_HOLD_REASONS = (
    'It fits a later issue better',
    'This issue is already full',
    'It is waiting on news still to come',
    'It pairs with something planned for a later month',
)


@feed_bp.route('/api/feed/newsletter-reasons', methods=['GET'])
def newsletter_reasons():
    """D42-18 (required): removal from the newsletter queue asks why, exactly
    like the Stand - its own option set plus write-your-own. D79-24:
    `?for=queue` (the default; the post strip's road), `?for=decline` (the
    inbox's Not this issue and a pulled item leaving the issue) and
    `?for=hold` (Hold for later) each answer their own list."""
    which = (request.args.get('for') or 'queue').strip().lower()
    lists = {'queue': NEWSLETTER_REMOVAL_REASONS, 'decline': ISSUE_DECLINE_REASONS, 'hold': ISSUE_HOLD_REASONS}
    return jsonify({'success': True, 'for': which if which in lists else 'queue', 'reasons': list(lists.get(which, NEWSLETTER_REMOVAL_REASONS))})


# D79-47: the Stand keeps a record. Presenting a post takes it out of the queue
# and writes it into its Friday's record (stand_weeks/<YYYY-MM-DD>), so the
# lineup drains as the Stand is shown (TS-18: a post queued on Sep 9 still
# read "carried" on Sep 23, because presenting recorded nothing) and Past
# Stands can say what each Friday showed.
STAND_WEEKS_COLLECTION = 'stand_weeks'
STAND_PAST_WEEKS = 26           # D79-47: how many Fridays Past Stands reaches back
STAND_LIVE_LEAD_MINUTES = 30    # D79-47: recording opens at 9:30, half an hour before the 10:00 start
STAND_ORDER_MAX = 200           # D79-47: the most entries one arrangement may name
_STAND_WEEK_RE = _re.compile(r'\d{4}-\d{2}-\d{2}')


def _stand_clock():
    """D79-47: the Stand's clock, an aware Chicago datetime. Everything the
    Stand decides by time (which Friday a post belongs to, whether the Stand
    is live, the stamp a queued or presented post carries) reads this one
    clock.

    DEV_AUTH_MODE only, and only for a request from this machine: an
    `X-Dev-Now` header holding a Chicago wall time ('2026-09-25T10:05')
    stands in for the real time, so the smoke suite and the proofs can meet
    the live window on any day of the week. Production never reads it
    (DEV_AUTH_MODE is off there), and a phone on the office Wi-Fi cannot set
    it either (loopback only, the restore route's reach, D78-952)."""
    now = _deps['now']()
    if not _DEV_MODE:
        return now
    from flask import has_request_context
    if not has_request_context():
        return now
    pin = (request.headers.get('X-Dev-Now') or '').strip()
    ra = request.remote_addr or ''
    if not pin or not (ra.startswith('127.') or ra == '::1'):
        return now
    from datetime import datetime as _dt
    try:
        wall = _dt.fromisoformat(pin[:19])
    except ValueError:
        _log(f'[FEED] X-Dev-Now ignored, not a wall time: {pin[:40]!r}')
        return now
    localize = getattr(now.tzinfo, 'localize', None)   # pytz zones localize; a plain tzinfo is attached
    return localize(wall) if localize else wall.replace(tzinfo=now.tzinfo)


def _stand_week(clock):
    """D79-47 (D36-08's roll, unchanged): the Stand this moment belongs to.
    The week rolls at Friday 10:30 Chicago, so from then on a queued post
    joins NEXT Friday's lineup. The Stand is live, and presenting is
    recorded, from 9:30 until the 10:30 roll. Times are naive Chicago wall
    times, the form every stored stamp is compared in (its first 19
    characters)."""
    from datetime import timedelta as _td
    now = clock.replace(tzinfo=None)
    fri = (now + _td(days=(4 - now.weekday()) % 7)).replace(hour=10, minute=30, second=0, microsecond=0)
    if now >= fri:
        fri = fri + _td(days=7)
    presents = fri.replace(minute=0)
    live_from = presents - _td(minutes=STAND_LIVE_LEAD_MINUTES)
    return {'week': fri.date().isoformat(), 'presents_at': presents.isoformat(),
            'rolls_at': fri.isoformat(), 'live_from': live_from.isoformat(),
            'window_start': (fri - _td(days=7)).isoformat(),
            'live': live_from <= now < fri}


def _stand_day_words(week):
    """'2026-09-25' -> 'Friday, September 25' (the audit trail's words)."""
    from datetime import date as _date
    try:
        d = _date.fromisoformat(week)
    except ValueError:
        return week
    return '%s, %s %d' % (d.strftime('%A'), d.strftime('%B'), d.day)


def _stand_run_key(p, wk):
    """D79-47: the run of show. An order an admin set for THIS week leads
    (a stale order from an earlier week is ignored); then this week's
    entries by queue time; then the carried ones by queue time."""
    s = p.get('stand') if isinstance(p.get('stand'), dict) else {}
    order = s.get('order')
    at = (s.get('at') or p.get('created_at') or '')[:19]
    if s.get('order_week') == wk['week'] and isinstance(order, (int, float)) and not isinstance(order, bool):
        return (0, order, at)
    return (1, 0 if at > wk['window_start'] else 1, at)


def _stand_queue(viewer, heal=False):
    """The queued posts `viewer` may see, scheduled ones excluded, as
    (ref, post) pairs. D78-1915: the query asks for the queue itself, so a
    page open reads the queued posts and never the whole feed."""
    out = []
    for snap in _db().collection(POSTS_COLLECTION).where('stand.queued', '==', True).stream():
        p = snap.to_dict() or {}
        if not (isinstance(p.get('stand'), dict) and p['stand'].get('queued')):
            continue
        if p.get('publish_at') or p.get('face_wait') or not _post_visible_to(p, viewer):   # D84-B1-PRIVACY: never a held post, its author's own included
            continue
        p['id'] = snap.id
        if heal:
            _heal_frozen_today(snap.reference, p)   # D78-1894: the Stand deck reads the healed card too (D78-1446)
        out.append((snap.reference, p))
    return out


def _stand_posts(ids, viewer):
    """D79-47: posts by id that still exist and `viewer` may see, as
    {id: (ref, post)}, in one batched read."""
    ids = list(dict.fromkeys(i for i in ids if isinstance(i, str) and _valid_id(i)))
    found = {}
    if not ids:
        return found
    for snap in _db().get_all([_post_ref(i) for i in ids]):
        if not snap.exists:
            continue
        p = snap.to_dict() or {}
        if p.get('publish_at') or p.get('face_wait') or not _post_visible_to(p, viewer):   # D84-B1-PRIVACY
            continue
        p['id'] = snap.id
        found[snap.id] = (snap.reference, p)
    return found


def _stand_record(week):
    snap = _db().collection(STAND_WEEKS_COLLECTION).document(week).get()
    return (snap.to_dict() or {}) if snap.exists else None


def _stand_record_view(rec, count):
    rec = rec or {}
    return {'week': rec.get('week') or '', 'count': count,
            'presented_by': rec.get('presented_by') or '', 'presented_by_name': rec.get('presented_by_name') or '',
            'first_shown_at': rec.get('first_shown_at') or '',
            'closed_by': rec.get('closed_by') or '', 'closed_by_name': rec.get('closed_by_name') or '',
            'closed_at': rec.get('closed_at') or ''}


def _stand_shown(rec, viewer, skip=()):
    """D79-47: a week's presented entries in the order they were shown,
    each carrying `presented_at` from the record (the post's own stamp
    names only its latest Stand)."""
    entries = [i for i in (rec or {}).get('entries') or [] if i not in skip]
    shown = (rec or {}).get('shown') or {}
    found = _stand_posts(entries, viewer)
    out = []
    for i in dict.fromkeys(entries):
        if i in found:
            v = poll_view(found[i][1], viewer)
            v['presented_at'] = shown.get(i) or ''
            out.append(v)
    return out


def _stand_past(viewer, wk):
    """D79-47: the last STAND_PAST_WEEKS Fridays before this one that have a
    record, newest first: {week, count, faces, first_shown_at}. One bounded
    query and one batched read; the counts and faces obey the viewer's walls
    like the lineup does, and a Friday with nothing left to show is left
    out."""
    from datetime import date as _date, timedelta as _td
    cutoff = (_date.fromisoformat(wk['week']) - _td(days=7 * STAND_PAST_WEEKS)).isoformat()
    recs = []
    for snap in _db().collection(STAND_WEEKS_COLLECTION).where('week', '>=', cutoff).stream():
        r = snap.to_dict() or {}
        if isinstance(r.get('week'), str) and r['week'] < wk['week']:
            recs.append(r)
    recs.sort(key=lambda r: r['week'], reverse=True)
    recs = recs[:STAND_PAST_WEEKS]
    found = _stand_posts([i for r in recs for i in (r.get('entries') or [])], viewer)
    out = []
    for r in recs:
        seen = [found[i][1] for i in dict.fromkeys(r.get('entries') or []) if i in found]
        if not seen:
            continue
        faces = list(dict.fromkeys((p.get('author_email') or '').lower() for p in seen if p.get('author_email')))
        out.append({'week': r['week'], 'count': len(seen), 'faces': faces,
                    'first_shown_at': r.get('first_shown_at') or ''})
    return out


def _stand_mark(items, wk, clock):
    """D79-47 / TS-18: record (ref, post) pairs as presented at this week's
    Stand. The week's record is written first (a failure after it leaves a
    post still queued, which the next attempt finishes), then each post
    leaves the queue with presented_week, presented_at and presented_by."""
    email, name = _email(), _user().get('name') or _email()
    stamp = clock.isoformat()
    wref = _db().collection(STAND_WEEKS_COLLECTION).document(wk['week'])
    rec = _stand_record(wk['week']) or {}
    shown = rec.get('shown') or {}
    new_ids = list(dict.fromkeys(p['id'] for _, p in items if p['id'] not in shown))
    patch = {'week': wk['week'], 'updated_at': stamp}
    if new_ids:
        patch['shown'] = {i: stamp for i in new_ids}
    if not rec.get('first_shown_at'):
        patch.update({'first_shown_at': stamp, 'presented_by': email, 'presented_by_name': name})
    wref.set(patch, merge=True)
    if new_ids:
        wref.update({'entries': _fx.ArrayUnion(new_ids)})
    for ref, p in items:
        s = p.get('stand') if isinstance(p.get('stand'), dict) else {}
        s = dict(s, queued=False, presented_week=wk['week'], presented_at=stamp, presented_by=email)
        ref.update({'stand': s})
        p['stand'] = s
    return stamp


def _stand_audit(action, target, note='', target_id=''):
    groups_mod = _deps.get('groups')
    if groups_mod:
        groups_mod.log_action('platform', action, target, note, target_id=target_id)


@feed_bp.route('/api/feed/stand-roundup', methods=['GET'])
def stand_roundup():
    """D36-08 (required): every Friday at 10:00 the week's Stand entries stand
    ready to present over Zoom - photos, links, Drive attachments, videos
    and polls rendering exactly as they do on the feed. The window rolls at
    Friday 10:30: entries queued after that moment belong to the NEXT
    Friday's Stand. Signed-in teammates all read it; queued posts still
    obey their own visibility walls per viewer.

    D79-47: the answer is the run of show. `posts` (this week's) and
    `carried` (older, still queued) are each in run order, `presented`
    holds what this Friday's Stand has already shown, `lineup` is every id
    in the one numbered order (shown first, then the queue), `record` is
    this Friday's record, `past` the earlier Fridays, and `live` and
    `can_record` say whether presenting is being recorded right now.
    `?week=YYYY-MM-DD` reads a past Friday from its record instead
    (read only: `presented` holds its entries, the queue lists are empty)."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    try:
        clock = _stand_clock()
        wk = _stand_week(clock)
        base = {'success': True, 'now': clock.isoformat(), 'live_from': wk['live_from'],
                'rolls_at': wk['rolls_at'], 'past': _stand_past(email, wk)}
        want = (request.args.get('week') or '').strip()
        if want:
            from datetime import date as _date
            try:
                day = _date.fromisoformat(want) if _STAND_WEEK_RE.fullmatch(want) else None
            except ValueError:
                day = None
            if not day or day.weekday() != 4:
                return jsonify({'success': False, 'error': 'That is not a Stand date. Stands are on Fridays.'}), 400
            rec = _stand_record(want)
            if not rec:
                return jsonify({'success': False, 'error': 'No Stand was recorded for that Friday.'}), 404
            shown = _stand_shown(rec, email)
            _annotate_queue_status(shown)
            _viewer_post_flags(shown, email)   # D78-1896 / D78-1907
            base.update({'week': want, 'read_only': True,
                         'presents_at': want + 'T10:00:00', 'window_start': '',
                         'live': False, 'can_record': False,
                         'posts': [], 'carried': [], 'presented': shown,
                         'lineup': [x['id'] for x in shown],
                         'record': _stand_record_view(rec, len(shown))})
            return jsonify(base)
        queue = [p for _, p in _stand_queue(email, heal=True)]
        queue.sort(key=lambda p: _stand_run_key(p, wk))
        posts, carried = [], []
        for p in queue:
            at = ((p.get('stand') or {}).get('at') or p.get('created_at') or '')[:19]
            v = poll_view(p, email)
            v['presented_at'] = ''
            (posts if at > wk['window_start'] else carried).append(v)
        rec = _stand_record(wk['week'])
        # A post queued again after this Friday showed it sits in the queue
        # lists only, so no entry is listed twice.
        presented = _stand_shown(rec, email, skip={p['id'] for p in queue})
        # D78-110: the Stand deck renders the same cards, so its posts carry the
        # same curation state.
        _annotate_queue_status(posts)
        _annotate_queue_status(carried)
        _annotate_queue_status(presented)
        _viewer_post_flags(posts + carried + presented, email)   # D78-1896 / D78-1907
        base.update({'week': wk['week'], 'read_only': False,
                     'presents_at': wk['presents_at'], 'window_start': wk['window_start'],
                     'live': wk['live'], 'can_record': bool(wk['live'] and _is_editor()),
                     'posts': posts, 'carried': carried, 'presented': presented,
                     'lineup': [x['id'] for x in presented] + [p['id'] for p in queue],
                     'record': _stand_record_view(rec, len(presented)) if rec else None})
        return jsonify(base)
    except Exception as e:
        _log(f'[FEED] stand roundup error: {e!r}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/stand/presented', methods=['POST'])
def stand_presented():
    """D79-47 / TS-18: the deck records an entry once it has been on screen
    for four seconds. Admins only, and only while the Stand is live (9:30
    to the 10:30 roll on its Friday), so rehearsing the deck on a Tuesday
    records nothing. Body {post_id}. The post leaves the queue and joins
    this Friday's record; recording it twice changes nothing."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401   # D78-2094
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Only admins record what the Stand presented.'}), 403
    post_id = json_body().get('post_id')
    if not isinstance(post_id, str) or not _valid_id(post_id):
        return jsonify({'success': False, 'error': 'Choose a post from the lineup.'}), 400
    try:
        clock = _stand_clock()
        wk = _stand_week(clock)
        if not wk['live']:
            return jsonify({'success': False, 'error': 'The Stand is not live right now.'}), 409
        ref, post = _get_post(post_id)
        if not post or post.get('publish_at') or not _post_visible_to(post, email):
            return jsonify({'success': False, 'error': 'That post is no longer on BriteSide.'}), 404
        s = post.get('stand') if isinstance(post.get('stand'), dict) else {}
        if not s.get('queued'):
            if s.get('presented_week') == wk['week']:
                return jsonify({'success': True, 'already': True, 'week': wk['week'],
                                'presented_at': s.get('presented_at') or '',
                                'post': _queue_annotate(poll_view(post, email))})
            return jsonify({'success': False, 'error': "That post is not in this week's lineup."}), 409
        stamp = _stand_mark([(ref, post)], wk, clock)
        _fv_touch(post_id)   # D78-2644: the post left the lineup (the feed view's Curation filter)
        _stand_audit('stand_presented', _post_label(post), 'The Stand for ' + _stand_day_words(wk['week']),
                     target_id=post_id)
        _log(f'[FEED] Post {post_id} presented at the Stand of {wk["week"]} by {email}')
        return jsonify({'success': True, 'week': wk['week'], 'presented_at': stamp,
                        'post': _queue_annotate(poll_view(post, email))})
    except Exception as e:
        _log(f'[FEED] stand presented error: {e!r}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/stand/close-week', methods=['POST'])
def stand_close_week():
    """D79-47: "Mark the Stand as presented", for a Stand shown some other
    way (a shared feed, a Zoom without the deck). Admins only, while the
    Stand is live. Everything still queued in the lineup, carried entries
    included, joins this Friday's record in run order."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401   # D78-2094
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Only admins record what the Stand presented.'}), 403
    try:
        clock = _stand_clock()
        wk = _stand_week(clock)
        if not wk['live']:
            return jsonify({'success': False, 'error': 'The Stand is not live right now.'}), 409
        items = _stand_queue(email)
        if not items:
            return jsonify({'success': False, 'error': "Nothing is left in this week's lineup to mark."}), 409
        items.sort(key=lambda rp: _stand_run_key(rp[1], wk))
        stamp = _stand_mark(items, wk, clock)
        for _, _sp in items:
            _fv_touch(_sp.get('id'))   # D78-2644: each left the lineup
        _db().collection(STAND_WEEKS_COLLECTION).document(wk['week']).set(
            {'closed_by': email, 'closed_by_name': _user().get('name') or email, 'closed_at': stamp}, merge=True)
        n = len(items)
        _stand_audit('stand_closed', 'The Stand for ' + _stand_day_words(wk['week']),
                     '%d %s marked as presented' % (n, 'post' if n == 1 else 'posts'), target_id=wk['week'])
        _log(f'[FEED] The Stand of {wk["week"]} marked as presented by {email} ({n} posts)')
        return jsonify({'success': True, 'week': wk['week'], 'marked': n, 'closed_at': stamp,
                        'lineup': [p['id'] for _, p in items]})
    except Exception as e:
        _log(f'[FEED] stand close-week error: {e!r}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@feed_bp.route('/api/feed/stand/order', methods=['POST'])
def stand_order():
    """D79-47: an admin arranges the run of show. Body {ids: [post ids]} in
    the order wanted; the named entries take places 1, 2, 3 and so on, and
    every queued entry not named follows them in its current order, so the
    whole lineup is numbered for this Friday (`stand.order`,
    `stand.order_week`). An id that is not in the lineup any more refuses
    the whole arrangement, so nobody reorders a lineup they are not looking
    at."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401   # D78-2094
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Only admins arrange the Stand lineup.'}), 403
    ids = json_body().get('ids')
    if (not isinstance(ids, list) or not ids or len(ids) > STAND_ORDER_MAX
            or not all(isinstance(i, str) and _valid_id(i) for i in ids)):
        return jsonify({'success': False, 'error': 'Send the lineup as a list of its posts.'}), 400
    try:
        wk = _stand_week(_stand_clock())
        items = _stand_queue(email)
        items.sort(key=lambda rp: _stand_run_key(rp[1], wk))
        by_id = {p['id']: (ref, p) for ref, p in items}
        ids = list(dict.fromkeys(ids))
        if any(i not in by_id for i in ids):
            return jsonify({'success': False, 'error': 'The lineup changed while you were arranging it. Reload it and try again.'}), 409
        final = ids + [p['id'] for _, p in items if p['id'] not in ids]
        for n, pid in enumerate(final, 1):
            ref, p = by_id[pid]
            s = p.get('stand') or {}
            if s.get('order') != n or s.get('order_week') != wk['week']:
                ref.update({'stand.order': n, 'stand.order_week': wk['week']})
                _fv_touch(pid)   # D78-2644
        _stand_audit('stand_reordered', 'The Stand for ' + _stand_day_words(wk['week']), '', target_id=wk['week'])
        return jsonify({'success': True, 'week': wk['week'], 'lineup': final})
    except Exception as e:
        _log(f'[FEED] stand order error: {e!r}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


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
        return jsonify({'success': False, 'error': 'Directory is temporarily unavailable.'}), 503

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
            # D81-01 (OT-20, spec 1.8.3): where the cover's picture sits (0 to
            # 100), answered only while the cover still shows the picture the
            # position was set on.
            'cover_focus': _cover_focus_of(emp, emp.get('cover_url') or ''),
            'employment_type': emp.get('employment_type', ''),
            'manager_email': (emp.get('manager_email') or '').lower(),
            'agency': emp.get('agency', ''),
            'location': emp.get('location', ''),
            'country': emp.get('country', ''),
            'work_phone': emp.get('work_phone', ''),
            'linkedin_url': emp.get('linkedin_url', ''),
            'departments': [d for d in (emp.get('departments') or []) if isinstance(d, str)],
        }
        # Profiles show birthday (month/day, never a year) and the work
        # anniversary to everyone (Required: a profile holds all of its
        # person's info); a private birthday stays hidden from non-editors.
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

# The legacy first-boot demo seeder (_seed_demo_content) is RETIRED
# (D47-01): it fired on ANY empty posts collection in dev mode and
# injected placeholder-art posts - which silently polluted the
# clean-for-live store the moment a receiver rehearsed a clean launch.
# Realistic demo life ships as the mock store (extras/demo-data,
# built by local-only/tools/mock_everything.py); a truly empty store
# is a legitimate state and stays empty. The old seeder is
# recoverable from git history if ever wanted.


def register_feed(app, deps):
    """Wire the feed blueprint into the Flask app.

    deps: firestore_client, get_current_user, is_editor, now_iso,
          now (tz-aware datetime callable), safe_print, list_employees;
          media_bytes (optional, D81-01: url -> the stored file's bytes or
          None, so a picture from before sizes were kept is measured here).
    """
    _deps.update(deps)
    app.register_blueprint(feed_bp)
    deps['safe_print']('[OK] Feed blueprint registered')
