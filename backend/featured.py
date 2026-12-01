"""Featured content (D45-17, required): the BriteCo-posts / BriteShadow /
BriteAcademy inserts that ride the feed between posts.

Two pools make the answer. The store collection `featured_content` holds
the items an editor curates by hand - BriteCo's official digital footprint
across the web plus the coming products' teasers - and is never changed by
anything else, but for the one-time removal of featlive3d, which deletes a
piece whose link is on brite.co or on one of BriteCo's own social media
accounts. Every feature OF BriteCo and its people elsewhere on the web
arrives by itself (FEED-LIVE, D78-3116 to D78-3119; backend/featured_sync.py):
the news, the trade press and podcasts, judged by rules, in `featured_web`,
whose newest WINDOW items GET /api/featured reads from one document. No AI
and no tokens anywhere.

Never brite.co (Required 2026-11-15): no item, insert or card
ever links to brite.co or any BriteCo-owned host, by a lookalike spelling of
its name or through a link that wraps one (Google AMP, Google Translate's
proxy, a redirector), nor (featlive3c, Required 2026-11-15) to one of
BriteCo's own social media accounts (its
YouTube channel, Pinterest board, Facebook Page, Instagram, LinkedIn page,
TikTok and X account: featured_sync.OWN_ACCOUNTS). GET /api/featured hands
out none, POST /api/featured refuses one in words that name it, and BriteSide
stores none (featlive3d): a hand item that linked there before the door
refused it is deleted once, with the synced rows of BriteCo's own, by
featured_sync.remove_own (the store copied beside itself first). BriteCo's own
tools under brite.co (featured_sync.OWN_TOOLS, BriteShadow) may be linked
elsewhere (TOOLS-EXEMPT, Required 2026-11-16), but a
tool is never a feature: the door refuses its link or picture in words that
name it, and the pool hands none out. A short link
(where it goes cannot be told) is refused and never shown. Every stored link
loses its tracking and affiliate parameters. A picture is BriteSide's own
copy, never the source's address.
"""
import re as _re
import uuid
import xml.etree.ElementTree as _ET
import xml.parsers.expat as _expat
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from flask import Blueprint, jsonify, request, send_file
from werkzeug.exceptions import RequestEntityTooLarge


# SEC-3 (security.md F5): a feed is read to at most FEED_MAX_BYTES, and a
# document that declares an entity or points outside itself is refused
# before it is parsed, the protection defusedxml gives (its EntityDeclHandler,
# UnparsedEntityDeclHandler and ExternalEntityRefHandler refusals), built on
# the standard library's expat because the hash-locked requirements carry no
# defusedxml. A "billion laughs" or an external-entity document never
# reaches ElementTree.
FEED_MAX_BYTES = 2 * 1024 * 1024


class FeedRefused(ValueError):
    pass


def _feed_xml(raw, cap=None):
    """The parsed root of a feed (at most `cap` bytes, FEED_MAX_BYTES unless
    a larger cap is named), or FeedRefused."""
    cap = cap or FEED_MAX_BYTES
    if len(raw) > cap:
        raise FeedRefused('the feed is larger than %d bytes' % cap)

    def refuse(*_a):
        raise FeedRefused('the feed declares an entity or an outside reference')

    scan = _expat.ParserCreate()
    scan.EntityDeclHandler = refuse
    scan.UnparsedEntityDeclHandler = refuse
    scan.ExternalEntityRefHandler = refuse
    try:
        scan.Parse(raw, True)
    except _expat.ExpatError as e:
        raise FeedRefused('the feed is not well-formed XML: %s' % e)
    return _ET.fromstring(raw)

featured_bp = Blueprint('featured', __name__)

from backend import featured_sync as _sync   # noqa: E402  (after _feed_xml: the sync parses with it)
_deps = _sync._deps   # one dict: app.py's wiring reaches both modules

APPS = ('briteco', 'briteshadow', 'briteacademy')
KINDS = ('article', 'podcast', 'magazine', 'report', 'social', 'video', 'teaser')
OWN_LINK = ('That link is on brite.co. Paste the page where BriteCo was featured, '
            "never a page of BriteCo's own site.")
OWN_PICTURE = ("That picture is on brite.co. Give a picture from the feature's own page, "
               "never one from BriteCo's own site.")
SHORT_LINK = "Paste the page's own address, not a short link."


def _db():
    return _deps.get('firestore_client')


def _email():
    return ((_deps['get_current_user']() or {}).get('email') or '').lower()


def _is_editor():
    return _deps['is_editor'](_deps['get_current_user']())


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _clean(v, n):
    return str(v or '').strip()[:n]


def _norm_date(v):
    """D78-394: one shape for `published_at`, whichever door it came through
    - the day as YYYY-MM-DD. A feed hands us its own form ('Wed, 02 Sep 2026
    10:00:00 GMT'), an Atom feed a full timestamp, an editor a typed date.
    Anything that does not read comes back empty, so a card simply shows no
    date instead of printing 'Wed, 02 Se' and jumping the rail (a letter
    sorts above every digit)."""
    s = str(v or '').strip()
    if not s:
        return ''
    try:
        return datetime.fromisoformat(s.replace('Z', '+00:00')).date().isoformat()
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(s).date().isoformat()
    except (TypeError, ValueError, IndexError):
        return ''


def _sort_key(item):
    """Newest first (D53-04). D78-394: the order follows the DAY, not the
    look of a stored string, so a row stored before the dates were
    normalised (a feed's own 'Wed, 02 Sep ...') sits where its day belongs.
    An undated item sinks below every dated one, the same order the feed's
    rail uses, and undated ones keep the order they were added in."""
    day = _norm_date(item.get('published_at'))
    return (1, day) if day else (0, str(item.get('added_at') or ''))


@featured_bp.route('/api/featured', methods=['GET'])
def list_featured():
    """Every signed-in teammate reads the featured pool, newest first."""
    # D78-1945: every refusal in this file is a whole sentence ending in a
    # full stop, because the page shows it as it comes.
    if not _db():
        return jsonify({'success': False, 'error': 'Featured apps are not available right now. Try again in a moment.'}), 503
    if not _email():
        return jsonify({'success': False, 'error': 'Sign in first.'}), 401
    items = []
    hand = set()
    pics = {}
    for snap in _db().collection('featured_content').stream():
        d = snap.to_dict() or {}
        d['id'] = snap.id
        if d.get('url'):
            # FEED-LIVE: no card ever opens brite.co (Required 2026-11-15) or one of BriteCo's own accounts
            # (featlive3c, Required 2026-11-15; featlive3d: such a piece is deleted once by featured_sync.remove_own, and
            # until then it is never handed out), nor a short link that may lead there; the link a card opens carries
            # no tracking or affiliate parameter, and its picture is BriteSide's own copy or none
            if _sync.own_link(d['url']) or _sync.short_link(d['url']):
                continue
            # a Google redirect opens its page itself; an address that cannot be cleaned is handed out as typed
            d['url'] = _sync.clean_url(_sync.direct(d['url'])) or d['url']
        if d.get('image'):
            d['image'] = _sync.hand_picture(d['image'], pics)
        items.append(d)
        k = _sync.key_of(d.get('url'))
        if k:
            hand.add(k)
    # FEED-LIVE: the synced half, newest first, in one read; a page an editor
    # also entered by hand shows once, exactly as it was entered.
    for d in _sync.window_items():
        if d.get('key') not in hand:
            items.append({k: v for k, v in d.items() if k not in ('rank', 'key', 'story')})
    items.sort(key=_sort_key, reverse=True)   # D78-394: the day, not the look of the string
    return jsonify({'success': True, 'items': items})


@featured_bp.route('/api/featured', methods=['POST'])
def add_featured():
    """Editor curation door: add one featured item by hand."""
    if not _db():
        return jsonify({'success': False, 'error': 'Featured apps are not available right now. Try again in a moment.'}), 503
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Only an editor can do that.'}), 403
    data = request.get_json(silent=True) or {}
    app = _clean(data.get('app'), 20).lower()
    if app not in APPS:
        return jsonify({'success': False, 'error': 'Pick the app it features: BriteCo, BriteShadow or BriteAcademy.'}), 400
    title = _clean(data.get('title'), 200)
    if len(title) < 4:
        return jsonify({'success': False, 'error': 'Give the feature its title.'}), 400
    kind = _clean(data.get('kind'), 20).lower() or 'article'
    if kind not in KINDS:
        return jsonify({'success': False, 'error': 'Pick what kind of feature this is.'}), 400
    url = _clean(data.get('url'), 500)
    if url and not _re.match(r'^https?://', url):
        return jsonify({'success': False, 'error': 'Links start with http:// or https://.'}), 400
    # FEED-LIVE (Required 2026-11-15): a feature is BriteCo featured elsewhere, never a page
    # of BriteCo's own site, and the link stored carries no tracking or affiliate parameter.
    if url and _sync.own_link(url):
        account = _sync.own_account(url)
        if account:
            # featlive3c (Required 2026-11-15): BriteCo's own social media accounts get the brite.co rule, and the
            # words name the account (its name from featured_sync.OWN_ACCOUNTS, "BriteCo's Instagram")
            return jsonify({'success': False, 'error': "That link is on %s. Paste the page where BriteCo was featured, "
                                                       "never one of BriteCo's own accounts." % account}), 400
        tool = _sync.tool_link(url)
        if tool:
            # TOOLS-EXEMPT: a tool of BriteCo's own (featured_sync.OWN_TOOLS) may be linked elsewhere, but a tool is never
            # a feature and nothing reads one, so the words name it (written out here, where the smoke suite reads them)
            return jsonify({'success': False, 'error': "That link is on %s. Paste the page where BriteCo was featured, "
                                                       "never one of BriteCo's own tools." % tool}), 400
        return jsonify({'success': False, 'error': OWN_LINK}), 400
    if url and _sync.short_link(url):
        # briteside-security (2026-11-15): a short link hides the page it opens, and that page could be brite.co
        return jsonify({'success': False, 'error': SHORT_LINK}), 400
    if url:
        url = _sync.clean_url(_sync.direct(url))   # a Google redirect is stored as the page it opens
        if not url:
            return jsonify({'success': False, 'error': 'That link cannot open as it is. Paste the page\'s own address.'}), 400
    image = _clean(data.get('image'), 300)
    if image and _sync.own_url(image):
        account = _sync.own_account(image)
        if account:
            return jsonify({'success': False, 'error': "That picture is on %s. Give a picture from the feature's own "
                                                       "page, never one from BriteCo's own accounts." % account}), 400
        tool = _sync.tool_link(image)
        if tool:
            # TOOLS-EXEMPT: a tool's picture is never read, so never copied or shown
            return jsonify({'success': False, 'error': "That picture is on %s. Give a picture from the feature's own "
                                                       "page, never one from BriteCo's own tools." % tool}), 400
        return jsonify({'success': False, 'error': OWN_PICTURE}), 400
    if image:
        image = _sync.clean_url(image)
    # D78-395: the publish date is a date, not free text. Junk used to be
    # stored and printed straight onto the card, and it jumped the rail.
    raw_when = _clean(data.get('published_at'), 64)
    published_at = _norm_date(raw_when)
    if raw_when and not published_at:
        return jsonify({'success': False, 'error': 'Give the publish date as a date, like 2026-09-02.'}), 400
    # D78-395: one name typed instead of a list used to be walked letter by
    # letter into ['B', 'o', 'b'] - a lone string counts as one name.
    who = data.get('people')
    who = [who] if isinstance(who, str) else (who if isinstance(who, list) else [])
    doc = {
        'app': app,
        'title': title,
        'blurb': _clean(data.get('blurb'), 400),
        'url': url,
        'source': _clean(data.get('source'), 120),
        'kind': kind,
        # the address the picture is copied from, once, into BriteSide's own storage; GET hands out the copy
        'image': image,
        'published_at': published_at,
        # D53-04 (Required: a person featured, mentioned or shown in a piece
        # is credited on it): plain
        # display credit. Names only, never emails, never a notification,
        # never a profile entry - the card simply says who is in it.
        'people': [_clean(p, 80) for p in who if isinstance(p, str) and _clean(p, 80)][:6],
        'added_at': _now_iso(),
        'added_by': _email(),
    }
    fid = 'ft' + uuid.uuid4().hex[:10]
    _db().collection('featured_content').document(fid).set(doc)
    if image:
        _sync.wake()   # the poller copies its picture on its next pass
    return jsonify({'success': True, 'id': fid})


@featured_bp.route('/api/featured/<fid>', methods=['DELETE'])
def delete_featured(fid):
    """Editor door: hide one item from the feed. A synced item is hidden, never deleted, so its link stays
    known and it never comes back; a hand item is removed."""
    if not _db():
        return jsonify({'success': False, 'error': 'Featured apps are not available right now. Try again in a moment.'}), 503
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Only an editor can do that.'}), 403
    if fid.startswith('fw'):
        if not _sync.hide(fid):
            return jsonify({'success': False, 'error': 'That feature is already gone.'}), 404
        return jsonify({'success': True})
    ref = _db().collection('featured_content').document(fid)
    if not ref.get().exists:
        return jsonify({'success': False, 'error': 'That feature is already gone.'}), 404
    ref.delete()
    return jsonify({'success': True})   # the live engine moves t.featured after this write (backend/live.py)


@featured_bp.route('/api/featured/pull', methods=['POST'])
def pull_feeds():
    """Editor door, Check now: every source is asked at once by the poller.
    Nothing is fetched inside this request (FEED-LIVE); the shelf moves on
    the live beat the moment the poller has anything new."""
    if not _db():
        return jsonify({'success': False, 'error': 'Featured apps are not available right now. Try again in a moment.'}), 503
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Only an editor can do that.'}), 403
    if not _sync.sources():
        # D78-361: the operator sentence goes to the log; the editor reading
        # the screen is told what is true of the product, not of the server.
        print('[FEATURED] No sources: FEATURED_FEEDS is off on this server.')
        return jsonify({'success': False, 'error': 'No sources are connected yet.'}), 400
    _sync.ensure_started()
    _sync.check_now()
    return jsonify({'success': True, 'checking': True})


@featured_bp.route('/api/featured/sources', methods=['GET'])
def featured_sources():
    """FEED-LIVE (D78-3118): how each family of sources last answered, the alarm, and what is not connected.
    Editors only; a member's page never asks and is refused if it does."""
    if not _db():
        return jsonify({'success': False, 'error': 'Featured apps are not available right now. Try again in a moment.'}), 503
    if not _is_editor():
        return jsonify({'success': False, 'error': 'Only an editor can see the featured sources.'}), 403
    return jsonify(dict(_sync.health(), success=True))


@featured_bp.route('/api/media/featured/<name>', methods=['GET'])
def featured_picture(name):
    """A featured item's picture, BriteSide's own copy on a server without Cloud Storage (the local store's
    picture folder); signed in, like every /api/media/ read. Named by its own bytes, so it never changes."""
    if not _email():
        return jsonify({'success': False, 'error': 'Sign in first.'}), 401
    path = _sync.picture_path(name) if _db() else ''
    if not path:
        return jsonify({'success': False, 'error': 'That picture is not here.'}), 404
    mime = {'jpg': 'image/jpeg', 'png': 'image/png', 'webp': 'image/webp'}[name.rsplit('.', 1)[1]]
    resp = send_file(path, mimetype=mime, max_age=31536000)
    resp.headers['Cache-Control'] = 'private, max-age=31536000, immutable'
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    return resp


@featured_bp.route('/api/jobs/featured-sync', methods=['POST'])
def featured_job():
    """Cloud Scheduler, every minute, X-Job-Secret (FEED-LIVE): one pass of
    the poller under its lease, for an instance whose CPU sleeps between
    requests. Another instance holding the lease answers skipped: lease."""
    auth_error = _deps['require_job_secret']()
    if auth_error:
        return auth_error
    if not _db():
        return jsonify({'success': False, 'error': 'Featured apps are not available right now. Try again in a moment.'}), 503
    _sync.ensure_started()
    return jsonify(dict(_sync.run_job(), success=True))


def _push_body():
    """The raw body of a hub's push, refused past PUSH_MAX_BYTES before its signature is read: a declared
    length is judged unread, and a body that declares none (chunked) is read to one byte past the cap at most
    (briteside-security, 2026-11-14; the house's D78-2995 shape), never to the app's 52 MB upload ceiling."""
    if (request.content_length or 0) > _sync.PUSH_MAX_BYTES:
        return None
    request.max_content_length = _sync.PUSH_MAX_BYTES + 1
    try:
        raw = request.get_data(cache=True)
    except RequestEntityTooLarge:
        return None
    return raw if len(raw) <= _sync.PUSH_MAX_BYTES else None


@featured_bp.route('/api/jobs/featured-websub/<sid>', methods=['GET', 'POST'])
def featured_websub(sid):
    """A WebSub hub's two calls (FEED-LIVE): GET verifies a subscription
    BriteSide asked for (the challenge echoed, nothing else ever is); POST
    delivers new entries, read only when signed with the subscription's
    secret (X-Hub-Signature), judged by the rules and live at once. No session:
    the hub's challenge and signature are checked here."""
    if request.method == 'GET':
        challenge = _sync.websub_verify(sid, request.args)
        if challenge is None:
            return jsonify({'success': False, 'error': 'That subscription was not asked for.'}), 404
        return challenge, 200, {'Content-Type': 'text/plain; charset=utf-8'}
    raw = _push_body()
    if raw is None:
        return jsonify({'success': False, 'error': 'That push is too large.'}), 413
    code, body = _sync.websub_deliver(sid, raw, request.headers.get('X-Hub-Signature') or '')
    return jsonify(body), code


@featured_bp.before_app_request
def _featured_poller():
    """FEED-LIVE: a serving process starts its waiting poller on its first
    request, never at import (CLAUDE.md's runtime radius: the debug
    reloader's watching parent and gunicorn's master serve nothing, so they
    never poll). A flag check after the first time."""
    _sync.ensure_started()
