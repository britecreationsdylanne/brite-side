"""ACH-A4 (D82-01; the board's ruling on round a4, BUILD-SPEC.md parts 4 and 5): the 25 achievements, counted on the server.

Required 2026-10-12: 25 achievements in all for now, each class with its tiers, the existing ones included. The five
D79-39 ladders are retired into the 25 (Years together, Speaking up, In print, On the
stand and Well deserved carry their counts on).

The catalogue. static/badges/ladders.json (written by local-only/tools/badge_art.py, the 25's one home) names each
achievement, its family, its deed and the thresholds of its five steps (Settled in's five are its five first steps). The art is one SVG per step,
static/badges/<key>-<n>.svg; GET /api/media/achievements/art serves any set of them in one compressed answer.

The counts. Every number is one the platform already keeps: a person's live posts and the photos in them, the comments and
replies they wrote and the reactions they gave (read from the posts and their comment lists), the Friday Stand and the
newsletter's used submissions, gatherings said Going to that took place, the events they organised for a club they run,
photos in gatherings' albums, clubs and the group log's joins, anniversary cheers, the suggestion box, the roster's join date,
photo and cover, and the one fact the browser reports, the tour finished. Nothing rewards hours or streaks; a step reached is
never taken away.

The reads (the D21-09 cost law). The store-wide part every count needs is read into ONE per-worker snapshot, shared by every
person this worker evaluates: posts in full, a post's comments only when its comment count moved since the last snapshot, and
the small collections whole. A snapshot is rebuilt only when a live stamp it depends on moved (backend/live.py's global
counters, read through the pulse's own 3 second cache) and at least SNAP_MIN_GAP seconds after the last build (SNAP_FRESH_GAP
for a read the person's own write asked for), and at least every SNAP_MAX_AGE seconds for what the clock moves (an event
ending, an anniversary). A rebuild reads again only the posts of the last RECENT_DAYS days (where nearly every reaction and
comment lands) and the comment lists whose count moved; at most every SNAP_FULL seconds, when one is asked for, every post
and every comment list is read again whole, so an act on an older post is counted a few minutes late, never lost. Evaluating a person from it costs no read at all; their own record is one read and, only when a
step moved, one write.

The earn moment's server state. Each person's record (collection `achievements`, id = the live engine's person key) holds the
step reached per achievement and every step earned with its `seen_at`: null until the person has seen the moment, so a closed
tab never loses it. A person's first evaluation is their baseline and is written seen (D50: no one meets a wall of moments
for what they did before the 25 existed), and so is everything their own first visit adds to a record written before it (the
tour their browser remembers among it): only what they do from then on is a moment. A colleague's view of their profile writes
nothing: it reads their record and counts them from the snapshot, each step the higher of the two. Several steps of one
achievement earned before the first was seen fold into one moment at the highest step. Seen on one device, every open device hears of it through the person's own `ach` stamp.

Routes (the /api/me and /api/media surfaces, so every signed-in person reaches them):
  GET  /api/media/achievements           the catalogue: {version, rev, steps, families, achievements}
  GET  /api/media/achievements/art       ?s=<stem>,<stem>&v=<rev>: {rev, art: {stem: svg}} (a matching v caches for a year)
  GET  /api/me/achievements              your own: every achievement's step, count and next threshold, the unseen moments
  GET  /api/me/achievements?person=EMAIL a colleague's: only the steps they hold, never a count, never Bright idea (a read:
                                         nothing written, nothing stamped)
  GET  /api/me/achievements?tour=1       the same, with the tour this device finished recorded first (Settled in's third first
                                         step; the browser keeps that ledger itself), so a first evaluation's baseline holds it
  POST /api/me/achievements/seen         {ids: [...]} or {all: true}: the moments seen (a person's own mark: LIVE_PRIVATE)
"""
import json
import os
import re
import threading
import time
from datetime import datetime, timedelta

import pytz
from flask import Blueprint, jsonify, request

achievements_bp = Blueprint('achievements', __name__)
_deps = {}

COLLECTION = 'achievements'
CHICAGO = pytz.timezone('America/Chicago')
SYSTEM_AUTHOR = 'briteside@brite.co'
USED = ('used', 'approved')            # feed.py USED_STATUSES: a submission that reached an issue
CELEBRATION = ('birthday', 'anniversary', 'milestone', 'welcome')
VIDEO_EXTS = ('.mp4', '.mov', '.webm', '.m4v')
SNAP_MIN_GAP = 15.0
SNAP_FRESH_GAP = 5.0   # a read the person's own write asked for (fresh=1) may rebuild sooner
SNAP_MAX_AGE = 600.0
SNAP_FULL = 300.0
RECENT_DAYS = 21   # the window a rebuild between full reads takes again
EVAL_GAP = 20.0
STAMP_FAMILIES = ('posts', 'celebrations', 'stand', 'groups', 'events', 'directory', 'suggestions', 'queue', 'issues')
STEM_RE = re.compile(r'^[a-z]+(?:-[a-z]+)*-[1-5]$')
ACROSS_KEY = 'across-teams'
OWN_ONLY = ('bright-idea',)
STORAGE_DOWN = 'BriteSide cannot reach its storage right now. Try again in a moment.'


def _log(text):
    (_deps.get('safe_print') or print)(text)


def _db():
    return _deps.get('firestore_client')


def _now():
    return datetime.now(CHICAGO)


def _now_iso():
    return (_deps.get('now_iso') or (lambda: _now().isoformat()))()


def _me():
    user = (_deps.get('get_current_user') or (lambda: None))() or {}
    return (user.get('email') or '').strip().lower()


def _err(status, text):
    return jsonify({'success': False, 'error': text}), status


# ---------------------------------------------------------------- the catalogue and the art

_CAT = {'mtime': None, 'data': None}
_ART = {}


def _badge_dir():
    return _deps.get('badge_dir') or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'static', 'badges')


def catalogue():
    """The manifest, read once and again only when ladders.json changes on disk; None when it is missing or not the
    25's shape (the routes then answer 503)."""
    path = os.path.join(_badge_dir(), 'ladders.json')
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return None
    if _CAT['data'] is None or _CAT['mtime'] != mtime:
        try:
            with open(path, encoding='utf-8') as fh:
                data = json.load(fh)
            if int(data.get('version') or 0) != 2:
                raise ValueError('not the version 2 manifest')
            items = data['achievements']
            for a in items:
                ats = [int(s['at']) for s in a['steps']]
                if not ats or ats != sorted(set(ats)) or any(not STEM_RE.match(s['art']) for s in a['steps']):
                    raise ValueError('%r has unusable steps' % a.get('key'))
            data['by'] = {a['key']: a for a in items}
            data['stems'] = frozenset(s['art'] for a in items for s in a['steps'])
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            _log(f'[ACH] static/badges/ladders.json could not be read: {e!r}')
            return None
        _CAT.update(mtime=mtime, data=data)
        _ART.clear()
    return _CAT['data']


def _art(stem):
    """One object's SVG text, read once per worker (only a stem the manifest names is ever read, so no path is built from
    what a request sends)."""
    if stem not in _ART:
        try:
            with open(os.path.join(_badge_dir(), stem + '.svg'), encoding='utf-8') as fh:
                _ART[stem] = fh.read().strip()
        except OSError:
            return None
    return _ART[stem]


@achievements_bp.route('/api/media/achievements', methods=['GET'])
def achievements_catalogue():
    cat = catalogue()
    if not cat:
        return _err(503, 'The achievements could not be read. Try again in a moment.')
    resp = jsonify({'success': True, 'version': 2, 'rev': cat['rev'], 'steps': cat['steps'], 'families': cat['families'],
                    'achievements': cat['achievements']})
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


@achievements_bp.route('/api/media/achievements/art', methods=['GET'])
def achievements_art():
    """Any set of the objects in one answer (?s=<key>-<n>,...): the JSON body travels compressed (app.py's gzip pass), about
    a sixteenth of the SVG text, and a request naming the manifest's rev (?v=) is cached by the browser for a year."""
    cat = catalogue()
    if not cat:
        return _err(503, 'The achievements could not be read. Try again in a moment.')
    want = [s.strip().lower() for s in (request.args.get('s') or '').split(',') if s.strip()][:130]
    unknown = [s for s in want if s not in cat['stems']]
    if unknown or not want:
        return _err(404, 'There is no such achievement art.')
    art = {}
    for s in want:
        text = _art(s)
        if text is None:
            return _err(404, 'That achievement has no art yet.')
        art[s] = text
    resp = jsonify({'success': True, 'rev': cat['rev'], 'art': art})
    resp.headers['Cache-Control'] = 'private, max-age=31536000, immutable' if request.args.get('v') == cat['rev'] else 'no-cache'
    return resp


# ---------------------------------------------------------------- the snapshot (one per worker, shared by every evaluation)

_SNAP = {'data': None, 'stamps': None, 'at': 0.0, 'full_at': 0.0, 'comments': {}}
_SNAP_LOCK = threading.Lock()


def _stamps():
    live = _deps.get('live')
    try:
        g = live._globals() if live else None
    except Exception:
        g = None
    return tuple(g.get(f, 0) for f in STAMP_FAMILIES) if g else None


def _live_post(p):
    return not p.get('publish_at') and not p.get('hidden')


def _photos(media):
    sticker = _deps.get('is_sticker_url') or (lambda u: '/api/media/mascot/' in (u or '').lower())
    n = 0
    for m in media or []:
        u = (m.get('url') if isinstance(m, dict) else m) or ''
        low = u.lower().split('?')[0]
        if not u or sticker(u) or low.endswith('.gif') or low.endswith(VIDEO_EXTS) or 'tenor.com' in low or 'giphy.com' in low:
            continue
        n += 1
    return n


def _slim(snap):
    """One post as the counts read it."""
    d = snap.to_dict() or {}
    return {
        'id': snap.id, 'author': (d.get('author_email') or '').lower(), 'cat': d.get('category') or '',
        'at': d.get('created_at') or '', 'live': _live_post(d), 'photos': _photos(d.get('media')),
        'reactions': {k: [str(e).lower() for e in (v or [])] for k, v in (d.get('reactions') or {}).items() if isinstance(v, list)},
        'n': d.get('comment_count'), 'group': d.get('group_id') or '', 'tags': list(d.get('tag_groups') or []),
        'events': list(d.get('event_tags') or []), 'stand': d.get('stand') or {}, 'queue': d.get('queue_ref') or {},
        'auto': d.get('auto_key') or '', 'celebrant': (d.get('celebrant_email') or '').lower(),
        'welcome': ((d.get('welcome') or {}).get('email') or '').lower() if isinstance(d.get('welcome'), dict) else '',
    }


def _build(prev):
    db = _db()
    now = time.monotonic()
    full = prev['data'] is None or now - prev['full_at'] >= SNAP_FULL
    if full:
        posts = dict((snap.id, _slim(snap)) for snap in db.collection('posts').stream())
    else:
        # between full reads only the recent window is read again (where nearly every reaction and comment lands); an older
        # post keeps what the last full read saw until the next one (a step it would add is late, never lost)
        posts = dict(prev['data']['posts'])
        cutoff = (datetime.now(CHICAGO) - timedelta(days=RECENT_DAYS)).isoformat()
        for snap in db.collection('posts').where('created_at', '>', cutoff).stream():
            posts[snap.id] = _slim(snap)
    comments = {}
    for pid, p in posts.items():
        n = p['n']
        cached = prev['comments'].get(pid)
        if n is not None and int(n or 0) <= 0:
            comments[pid] = (n, [])
            continue
        if cached is not None and not full and cached[0] == n and n is not None:
            comments[pid] = cached
            continue
        rows = []
        for c in db.collection('posts').document(pid).collection('comments').stream():
            cd = c.to_dict() or {}
            if cd.get('hidden') or cd.get('deleted'):
                continue
            rows.append({'id': c.id, 'author': (cd.get('author_email') or '').lower(), 'parent': cd.get('parent_id') or '',
                         'at': cd.get('created_at') or ''})
        comments[pid] = (n, rows)

    def stream(name, *where):
        q = db.collection(name)
        for w in where:
            q = q.where(*w)
        try:
            return [(s.id, s.to_dict() or {}) for s in q.stream()]
        except Exception as e:   # a small collection's fault never takes the 25 down; its counts read as nothing
            _log(f'[ACH] {name} read skipped (non-fatal): {e!r}')
            return []

    events = {i: d for i, d in stream('events')}
    rsvps = [(d.get('event_id'), (d.get('email') or '').lower()) for _i, d in stream('event_rsvps', ('status', '==', 'going'))]
    photos = [((d.get('uploader_email') or '').lower(), d.get('event_id')) for _i, d in stream('event_photos')
              if (d.get('status') or 'live') == 'live']
    clubs = {i: d for i, d in stream('groups', ('kind', '==', 'custom')) if (d.get('status') or 'active') == 'active'}
    joins = [(d.get('group_id'), (d.get('target') or d.get('by') or '').lower(), d.get('at') or '')
             for _i, d in stream('group_log', ('action', '==', 'join'))]
    cheers = [((d.get('from') or '').lower(), (d.get('celebrant') or '').lower(), d.get('year'), d.get('at') or '')
              for _i, d in stream('anniversary_cheers')]
    welcome_of = {}
    for _i, d in stream('onboarding'):
        if d.get('post_id') and d.get('email'):
            welcome_of[d['post_id']] = d['email'].lower()
    ideas = {}
    for _i, d in stream('suggestions'):
        e = (d.get('author_email') or '').lower()
        if e:
            ideas[e] = ideas.get(e, 0) + 1
    used = []
    for coll in ('update_submissions', 'culture_submissions'):
        for i, d in stream(coll):
            if (d.get('status') or '') in USED:
                used.append((coll + '/' + i, (d.get('submitted_by') or '').lower(), d.get('post_id') or ''))
    try:
        roster = {(e.get('email') or '').lower(): e for e in ((_deps.get('list_employees') or (lambda: []))() or []) if e.get('email')}
    except Exception as e:
        _log(f'[ACH] roster read skipped (non-fatal): {e!r}')
        roster = {}
    depts = sorted(set((e.get('department') or '').strip() for e in roster.values() if e.get('active', True) is not False and (e.get('department') or '').strip()))
    # each author's very first live post (First cheer), and each member's first post in each club (Come on in)
    first_post, first_in = {}, {}
    for p in sorted(posts.values(), key=lambda q: q['at']):
        if not p['live'] or not p['author'] or p['author'] == SYSTEM_AUTHOR:
            continue
        first_post.setdefault(p['author'], p['id'])
        if p['group']:
            first_in.setdefault((p['group'], p['author']), p['id'])
    return {'posts': posts, 'comments': comments, 'events': events, 'rsvps': rsvps, 'photos': photos, 'clubs': clubs,
            'joins': joins, 'cheers': cheers, 'welcome_of': welcome_of, 'ideas': ideas, 'used': used, 'roster': roster,
            'depts': depts, 'first_post': first_post, 'first_in': first_in, 'built': _now_iso(), 'full': full}


def snapshot(min_gap=SNAP_MIN_GAP):
    """The shared snapshot, rebuilt only when it must be (see the module's note on reads)."""
    with _SNAP_LOCK:
        now = time.monotonic()
        snap = _SNAP['data']
        st = _stamps()
        if snap is not None:
            age = now - _SNAP['at']
            if age < min_gap or (st is not None and st == _SNAP['stamps'] and age < SNAP_MAX_AGE):
                return snap
        snap = _build(dict(_SNAP))
        _SNAP['data'] = snap
        _SNAP['stamps'] = st
        _SNAP['at'] = now
        _SNAP['comments'] = snap['comments']
        if snap['full']:
            _SNAP['full_at'] = now
        return snap


def _forget_snapshot():
    """The dev restore puts back a store the snapshot never saw; the next evaluation reads it again."""
    with _SNAP_LOCK:
        _SNAP.update(data=None, stamps=None, at=0.0, full_at=0.0, comments={})
    _EVAL.clear()


# ---------------------------------------------------------------- counting one person

def _week(iso):
    try:
        d = datetime.fromisoformat(str(iso).replace('Z', '+00:00'))
        if d.tzinfo is None:
            d = CHICAGO.localize(d)
        y, w, _ = d.astimezone(CHICAGO).isocalendar()
        return '%d-%02d' % (y, w)
    except (ValueError, TypeError):
        return None


def _ended(ev):
    mod = _deps.get('events')
    if mod is not None and hasattr(mod, '_ended'):
        try:
            return bool(mod._ended(ev))
        except Exception:
            pass
    iso = ev.get('end') or ev.get('start') or ''
    return bool(iso) and str(iso)[:16] <= _now().strftime('%Y-%m-%dT%H:%M')


def _completed_years(emp, today):
    try:
        y, m, d = int(emp.get('anniversary_year') or 0), int(emp.get('anniversary_month') or 0), int(emp.get('anniversary_day') or 0)
    except (TypeError, ValueError):
        return 0
    if not y or not m or not d:
        return 0
    return max(0, today.year - y - (1 if (today.month, today.day) < (m, d) else 0))


def _birthday_of(auto, email):
    """True when a birthday post's key names this person among its celebrants ('birthday-a+b-2026')."""
    m = re.match(r'^birthday-(.+)-(\d{4})$', auto or '')
    return bool(m) and email in m.group(1).split('+')


def count(email, snap, facts=None):
    """{key: count} for one person, from the snapshot and their record's facts alone (no reads)."""
    E = (email or '').lower()
    posts, comments, roster = snap['posts'], snap['comments'], snap['roster']
    dept = lambda a: ((roster.get(a) or {}).get('department') or '').strip()
    mine = [p for p in posts.values() if p['author'] == E and p['live']]
    mine_ids = set(p['id'] for p in mine)
    clubs = snap['clubs']
    my_clubs = set(g for g, d in clubs.items() if E in [str(x).lower() for x in (d.get('members') or []) + (d.get('admins') or [])])
    c = dict.fromkeys(('speaking-up', 'picture-this', 'good-question', 'in-print', 'on-the-stand', 'joining-in', 'back-and-forth',
                       'good-answer', 'wide-circle', 'across-teams', 'bright-sparks', 'well-deserved', 'best-wishes', 'warm-welcome',
                       'first-cheer', 'showing-up', 'gather-round', 'memory-keeper', 'found-your-people', 'come-on-in', 'settled-in',
                       'every-room', 'week-by-week', 'bright-idea', 'years-together'), 0)
    weeks = set()
    for p in mine:
        if p['cat'] != 'shout_out':
            c['speaking-up'] += 1   # every kind of post; a BriteRewards mirror counts in Well deserved alone
        c['picture-this'] += p['photos']
        c['good-question'] += p['cat'] == 'question'
        st = p['stand'] if isinstance(p['stand'], dict) else {}
        c['on-the-stand'] += bool(st.get('queued') or st.get('presented_week'))
        c['well-deserved'] += p['cat'] == 'shout_out'
        weeks.add(_week(p['at']))
    used = set()
    for sid, by, pid in snap['used']:
        if by == E or pid in mine_ids:
            used.add(sid)
    for p in mine:
        q = p['queue'] if isinstance(p['queue'], dict) else {}
        if q.get('collection') and q.get('id') and any(sid == q['collection'] + '/' + q['id'] for sid, _b, _p in snap['used']):
            used.add(q['collection'] + '/' + q['id'])
    c['in-print'] = len(used)
    # comments and replies: what this person wrote, and who wrote to them
    out_to, in_from, answered, circle, welcomes, wishes, cheered, club_welcomed = set(), set(), set(), set(), set(), set(), set(), set()
    hello = False
    for pid, (_n, rows) in comments.items():
        post = posts.get(pid)
        if not post or not post['live']:
            continue
        byid = dict((r['id'], r) for r in rows)
        for r in rows:
            parent = byid.get(r['parent']) if r['parent'] else None
            if r['author'] == E:
                target = parent['author'] if parent else post['author']
                if post['author'] != E or (parent and parent['author'] != E):
                    c['joining-in'] += 1
                    weeks.add(_week(r['at']))
                if target and target not in (E, SYSTEM_AUTHOR):
                    out_to.add(target)
                if post['author'] not in (E, SYSTEM_AUTHOR):
                    if post['cat'] == 'question':
                        answered.add(pid)
                    if post['cat'] not in CELEBRATION:
                        circle.add(post['author'])
                    if snap['first_post'].get(post['author']) == pid:
                        cheered.add(post['author'])
                if post['cat'] == 'welcome':
                    hire = post['welcome'] or snap['welcome_of'].get(pid, '')
                    if hire == E:
                        hello = True
                    elif post['author'] != E:
                        welcomes.add(pid)
                elif post['cat'] == 'birthday' and not _birthday_of(post['auto'], E):
                    wishes.add('b:' + pid)
                elif post['cat'] in ('anniversary', 'milestone') and post['celebrant'] != E:
                    m = re.match(r'^anniversary-(.+)-(\d{4})$', post['auto'])
                    wishes.add('a:%s:%s' % (m.group(1), m.group(2)) if m else 'p:' + pid)
                g = post['group']
                if g in my_clubs and post['author'] not in (E, SYSTEM_AUTHOR) and snap['first_in'].get((g, post['author'])) == pid:
                    joined = [at for (jg, who, at) in snap['joins'] if jg == g and who == post['author']]
                    if joined and _within(joined[-1], r['at'], 14):
                        club_welcomed.add((g, post['author']))
            elif r['author'] and r['author'] != SYSTEM_AUTHOR:
                if (parent and parent['author'] == E) or (not parent and post['author'] == E):
                    in_from.add(r['author'])
    # reactions given on colleagues' live posts, one per post
    for p in posts.values():
        if not p['live'] or p['author'] in (E, SYSTEM_AUTHOR, ''):
            continue
        if any(E in v for v in p['reactions'].values()):
            c['bright-sparks'] += 1
            if p['cat'] not in CELEBRATION:
                circle.add(p['author'])
            if snap['first_post'].get(p['author']) == p['id']:
                cheered.add(p['author'])
    for frm, celebrant, year, at in snap['cheers']:
        if frm == E and celebrant and celebrant != E:
            wishes.add('a:%s:%s' % (celebrant, year))
            weeks.add(_week(at))
    c['back-and-forth'] = len(out_to & in_from)
    c['good-answer'] = len(answered)
    circle.discard(E)
    c['wide-circle'] = len(circle)
    c['across-teams'] = len(set(dept(a) for a in circle) - {''})
    c['best-wishes'] = len(wishes)
    c['warm-welcome'] = len(welcomes)
    c['first-cheer'] = len(cheered)
    c['come-on-in'] = len(club_welcomed)
    # being there
    ev = snap['events']
    went = set(eid for eid, who in snap['rsvps'] if who == E and eid in ev and (ev[eid].get('status') or 'active') == 'active'
               and not ev[eid].get('milestone') and _ended(ev[eid]))
    c['showing-up'] = len(went)
    c['gather-round'] = sum(1 for eid, d in ev.items() if (d.get('created_by') or '').lower() == E and d.get('group_id') in clubs
                            and E in [str(x).lower() for x in (clubs[d['group_id']].get('admins') or [])]
                            and (d.get('status') or 'active') == 'active' and _ended(d))
    c['memory-keeper'] = sum(1 for who, _e in snap['photos'] if who == E)
    c['found-your-people'] = len(my_clubs)
    # making it home
    emp = roster.get(E) or {}
    rec = facts or {}
    first_steps = [bool(emp.get('photo_cached') and emp.get('photo_url')), bool(emp.get('cover_url')), bool(rec.get('tour_at')), hello,
                   any(p['tags'] or (p['group'] in clubs) for p in mine)]
    c['settled-in'] = sum(first_steps)
    rooms = [any(not p['group'] for p in mine), c['joining-in'] > 0, c['good-answer'] > 0, any(p['group'] in clubs for p in mine),
             any(p['events'] for p in mine) or c['memory-keeper'] > 0, c['showing-up'] > 0, c['on-the-stand'] > 0, c['in-print'] > 0]
    c['every-room'] = sum(rooms)
    weeks.discard(None)
    c['week-by-week'] = len(weeks)
    c['bright-idea'] = snap['ideas'].get(E, 0)
    c['years-together'] = _completed_years(emp, _now().date())
    return c


def _within(start_iso, end_iso, days):
    try:
        a = datetime.fromisoformat(str(start_iso).replace('Z', '+00:00'))
        b = datetime.fromisoformat(str(end_iso).replace('Z', '+00:00'))
        if a.tzinfo is None:
            a = CHICAGO.localize(a)
        if b.tzinfo is None:
            b = CHICAGO.localize(b)
        return timedelta(0) <= b - a <= timedelta(days=days)
    except (ValueError, TypeError):
        return False


def thresholds(item, snap):
    ats = [int(s['at']) for s in item['steps']]
    if item['key'] == ACROSS_KEY and ats:
        ats[-1] = max(ats[-1], len(snap['depts']))   # "then every department": the roster's whole count
    return ats


def step_of(n, ats):
    return sum(1 for a in ats if n >= a)


# ---------------------------------------------------------------- the person's record

_EVAL = {}


def _key(email):
    live = _deps.get('live')
    if live is not None and hasattr(live, 'person_key'):
        return live.person_key(email)
    return (email or '').replace('@', '_at_').replace('.', '_')


def _ref(email):
    return _db().collection(COLLECTION).document(_key(email))


def _read(email):
    snap = _ref(email).get()
    return (snap.to_dict() or {}) if snap.exists else None


def _when(iso):
    """An earned moment's time for ordering (its offset honoured across a change of daylight time); unreadable first."""
    try:
        d = datetime.fromisoformat(str(iso).replace('Z', '+00:00'))
        return (d if d.tzinfo else CHICAGO.localize(d)).timestamp()
    except (ValueError, TypeError):
        return 0.0


def _merged(rec, now_rec):
    """rec as this request means to write it, merged with the record as it stands now (another device or worker may have
    written since rec was read): every earned moment of either kept once by its id, seen when either saw it, one waiting
    moment per achievement (its highest step), every step the higher of the two, the facts and first marks of both."""
    now_rec = now_rec or {}
    steps = dict(now_rec.get('steps') or {})
    for k, n in (rec.get('steps') or {}).items():
        if int(n or 0) > int(steps.get(k) or 0):
            steps[k] = int(n)
    merged, order = {}, []
    for e in list(now_rec.get('earned') or []) + list(rec.get('earned') or []):
        i = e.get('id')
        if i in merged:
            if not merged[i].get('seen_at') and e.get('seen_at'):
                merged[i]['seen_at'] = e['seen_at']
            continue
        merged[i] = dict(e)
        order.append(i)
    best = {}
    for i in order:
        e = merged[i]
        if e.get('seen_at'):
            continue
        b = best.get(e.get('kind'))
        if b is None or int(e.get('step') or 0) > int(merged[b].get('step') or 0):
            best[e.get('kind')] = i
    earned = [merged[i] for i in order if merged[i].get('seen_at') or best.get(merged[i].get('kind')) == i]
    earned.sort(key=lambda e: _when(e.get('at')))
    out = dict(rec, steps=steps, earned=earned[-160:], facts=dict(now_rec.get('facts') or {}, **(rec.get('facts') or {})))
    for key in ('baseline_at', 'self_at'):
        if now_rec.get(key) and (not out.get(key) or str(now_rec[key]) < str(out[key])):
            out[key] = now_rec[key]
    return out


def _write(email, rec):
    """The record written over whatever another device or worker wrote since it was read (re-read just before, merged)."""
    rec = _merged(rec, _read(email))
    _ref(email).set(rec)
    return rec


def evaluate(email, force=False, tour=False, own=False):
    """(record, counts, snap) for one person: their counts from the snapshot, every step that moved written to their record
    (a new step earned unseen, a first evaluation as the silent baseline). At most once every EVAL_GAP seconds per person on
    one snapshot; the record is read every time (it is one read, and another device may have marked a moment seen)."""
    cat = catalogue()
    if not cat:
        raise RuntimeError('no catalogue')
    snap = snapshot(SNAP_FRESH_GAP if force else SNAP_MIN_GAP)
    rec = _read(email)
    memo = _EVAL.get(email)
    now = time.monotonic()
    tour_new = tour and not ((rec or {}).get('facts') or {}).get('tour_at')
    first_own = own and rec is not None and not rec.get('self_at')
    if rec is not None and not force and not tour_new and not first_own and memo and memo[1] is snap and now - memo[0] < EVAL_GAP:
        return rec, memo[2], snap
    if tour_new:
        rec = dict(rec or {}, facts=dict((rec or {}).get('facts') or {}, tour_at=_now_iso()))
    counts = count(email, snap, (rec or {}).get('facts'))
    first = rec is None or not rec.get('baseline_at') or first_own
    rec = rec or {'email': email, 'steps': {}, 'earned': [], 'facts': {}}
    steps = dict(rec.get('steps') or {})
    earned = list(rec.get('earned') or [])
    stamp = _now_iso()
    moved = first or tour_new
    if own and not rec.get('self_at'):
        rec['self_at'] = stamp
    for item in cat['achievements']:
        k = item['key']
        n = step_of(counts.get(k, 0), thresholds(item, snap))
        old = int(steps.get(k) or 0)
        if n <= old:
            continue   # a step reached is never taken away
        steps[k] = n
        moved = True
        if first:
            earned.append({'id': '%s-%d' % (k, n), 'kind': k, 'step': n, 'from': 0, 'at': stamp, 'seen_at': stamp, 'baseline': True})
            continue
        waiting = [e for e in earned if e.get('kind') == k and not e.get('seen_at')]
        if waiting:
            # several steps of one achievement before the first was seen fold into one moment at the highest step
            w = waiting[-1]
            w.update(id='%s-%d' % (k, n), step=n, at=stamp)
        else:
            earned.append({'id': '%s-%d' % (k, n), 'kind': k, 'step': n, 'from': old, 'at': stamp, 'seen_at': None})
    if moved:
        rec.update(email=email, steps=steps, earned=earned[-160:], evaluated_at=stamp)
        if first and not rec.get('baseline_at'):
            rec['baseline_at'] = stamp
        # another device or worker may have written since this record was read (a moment seen, a step earned): kept
        rec = _write(email, rec)
        if not first:
            _bump(email)
    _EVAL[email] = (now, snap, counts)
    return rec, counts, snap


def _bump(email):
    live = _deps.get('live')
    if live is not None:
        try:
            live.people([email], 'ach')
        except Exception as e:
            _log(f'[ACH] stamp skipped (non-fatal): {e!r}')


def _own_answer(email, rec, counts, snap):
    cat = catalogue()
    items = []
    for item in cat['achievements']:
        k = item['key']
        ats = thresholds(item, snap)
        n = int((rec.get('steps') or {}).get(k) or 0)
        nxt = ats[n] if n < len(ats) else None
        # the day each step was earned (a first evaluation's quiet baseline has no day of its own: it was reached before)
        when = dict((str(e.get('step')), e.get('at')) for e in rec.get('earned') or [] if e.get('kind') == k and not e.get('baseline'))
        items.append({'key': k, 'step': n, 'count': int(counts.get(k, 0)), 'next_at': nxt, 'at': ats, 'earned_at': when})
    unseen = sorted([{'id': e['id'], 'kind': e['kind'], 'step': e['step'], 'from': e.get('from', 0), 'at': e.get('at')}
                     for e in rec.get('earned') or [] if not e.get('seen_at')], key=lambda e: e['at'] or '')
    return {'success': True, 'rev': cat['rev'], 'person': email, 'own': True, 'items': items, 'unseen': unseen,
            'facts': {'tour': bool((rec.get('facts') or {}).get('tour_at'))}, 'departments': len(snap['depts'])}


@achievements_bp.route('/api/me/achievements', methods=['GET'])
def my_achievements():
    me = _me()
    if not me:
        return _err(401, 'Sign in to continue.')
    if not _db():
        return _err(503, STORAGE_DOWN)
    if not catalogue():
        return _err(503, 'The achievements could not be read. Try again in a moment.')
    person = (request.args.get('person') or '').strip().lower()
    try:
        if person and person != me:
            snap = snapshot()
            roster = (snap['roster'] or {})
            if person in roster:
                # A colleague's read is a read: their record (one read) and their counts from the shared snapshot (no read),
                # each step the higher of the two, and nothing written or stamped. Their own next evaluation records any step
                # reached since, unseen, so the moment is theirs and is never spent by someone else looking.
                rec = _read(person) or {}
                steps = dict(rec.get('steps') or {})
                counts = count(person, snap, rec.get('facts'))
                for item in catalogue()['achievements']:
                    k = item['key']
                    steps[k] = max(int(steps.get(k) or 0), step_of(counts.get(k, 0), thresholds(item, snap)))
                rec = dict(rec, steps=steps)
            else:
                # someone the roster no longer lists keeps the steps they reached; no one ever on the team has none to show
                rec = _read(person) if re.match(r'^[^@/\s]{1,64}@[^@/\s]{1,190}$', person) else None
                if rec is None:
                    return _err(404, 'There is no one by that address on the team.')
            held = [{'key': k, 'step': int(n)} for k, n in sorted((rec.get('steps') or {}).items())
                    if int(n or 0) > 0 and k not in OWN_ONLY]
            return jsonify({'success': True, 'rev': catalogue()['rev'], 'person': person, 'own': False, 'items': held})
        rec, counts, snap = evaluate(me, force=request.args.get('fresh') == '1', tour=request.args.get('tour') == '1', own=True)
        return jsonify(_own_answer(me, rec, counts, snap))
    except Exception as e:
        _log(f'[ACH] evaluation error: {e!r}')
        return _err(503, STORAGE_DOWN)


@achievements_bp.route('/api/me/achievements/seen', methods=['POST'])
def achievements_seen():
    """The moment seen: See it in your cabinet, the Close cross or Escape. Every open device of this person hears of it through
    their own `ach` stamp. A swipe never comes here (it folds the moment; it never marks it seen)."""
    me = _me()
    if not me:
        return _err(401, 'Sign in to continue.')
    if not _db():
        return _err(503, STORAGE_DOWN)
    data = request.get_json(silent=True) or {}
    ids = data.get('ids')
    every = data.get('all') is True
    if not every and (not isinstance(ids, list) or not ids or len(ids) > 200 or any(not isinstance(i, str) or not STEM_RE.match(i) for i in ids)):
        return _err(400, 'Name the moments that were seen.')
    try:
        rec = _read(me)
        if rec is None:
            return _err(404, 'There is nothing waiting to be seen.')
        stamp = _now_iso()
        hit = 0
        for e in rec.get('earned') or []:
            if not e.get('seen_at') and (every or e.get('id') in ids):
                e['seen_at'] = stamp
                hit += 1
        if hit:
            _write(me, rec)
            _bump(me)
        _EVAL.pop(me, None)
        rec, counts, snap = evaluate(me, own=True)
        return jsonify(_own_answer(me, rec, counts, snap))
    except Exception as e:
        _log(f'[ACH] seen error: {e!r}')
        return _err(503, STORAGE_DOWN)
