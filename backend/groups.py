"""Groups (D4-37 to D4-42, D4-05, D4-07): department groups first, custom
groups by request.

- Department groups are DERIVED: membership = everyone whose inferred
  departments include the department (same rules as the frontend's
  DEPT_RULES, mirrored in `DEPT_RULES` below). Nobody joins or leaves them.
- Leaders (anyone with direct reports, or a leadership title) are platform
  admins (D4-05) and automatic admins of their department group unless a
  platform admin removed them (D4-07).
- Custom groups: anyone requests one (name, purpose, optional co-admins); a
  platform admin approves; the requester becomes admin; admins add/remove
  admins, hand off, members join/leave; the last admin must hand off before
  leaving (D4-38, D4-42).
- Every admin action is logged in `group_log` (D4-40) and visible to the
  group's admins and to platform admins.

Documents (collection `groups`, id = slug):
  {id, name, kind: 'department'|'custom', department, description,
   admins: [email], removed_admins: [email] (department groups only),
   members: [email] (custom only), requested_by, created_at, status:
   'active'|'requested'|'declined'}
"""
import re
import threading
import time
from datetime import datetime, timedelta

import pytz
from flask import Blueprint, jsonify, request

from backend.common import clean_str, close_sentence, media_url_ok, plain_preview, quote_snip, STORAGE_DOWN   # D78-363, D78-1937
from backend.common import COVER_CHANGED_REFUSAL, COVER_FOCUS_REFUSAL, clean_cover_focus   # RC-A4 (requirements of 2026-10-16, 2.4): a group's cover has a position, as a profile's has

try:
    from google.cloud import firestore as _fs
except ImportError:
    _fs = None
from backend import devstore as _devstore
from backend.moderation import house_rules_refusal   # D78-2107
_fx = _fs if _fs is not None else _devstore   # sentinels: ArrayUnion/ArrayRemove (D30-R2)

groups_bp = Blueprint('groups', __name__)

_deps = {}   # firestore_client, get_current_user, is_editor, list_employees, now_iso, safe_print, notify

GROUPS_COLLECTION = 'groups'
GROUP_LOG_COLLECTION = 'group_log'
# D78-1108: one limit for a group name everywhere (the request and the
# rename), and the description's, both refused out loud instead of cut.
# GR-1 (requirements of 2026-10-16, 6.2: a reasonable limit): a
# description is at most 200 characters, a
# few lines of the Groups list on a computer and a few full-width lines on
# a phone, so a long one still reads as a row. The request form and the
# settings dialog hold the same 200 as the person types.
GROUP_NAME_MAX = 60
GROUP_DESC_MAX = 200
# D78-1106: a club has no department, so it wears one of the club colour
# slots (index.html CLUB_SLOTS, the same count) instead of the slate that
# means 'unknown department'. The slot is chosen when a request is approved.
CLUB_COLOR_SLOTS = 3


def club_hash(gid):
    """The same arithmetic as index.html _clubHash, so a club with no stored
    slot lands on the same colour on both sides."""
    h = 0
    for ch in str(gid or ''):
        h = (h * 31 + ord(ch)) % 2147483647
    return h


def _pick_club_slot(gid):
    """The least-worn club slot among the active clubs, starting from the
    club's own hashed slot, so the first clubs never share a colour and a
    club keeps the colour it showed while its request waited when it can."""
    counts = [0] * CLUB_COLOR_SLOTS
    try:
        for snap in _db().collection(GROUPS_COLLECTION).stream():
            d = snap.to_dict() or {}
            if snap.id == gid or d.get('kind') != 'custom' or d.get('status') != 'active':
                continue
            s = d.get('color_slot')
            counts[s if isinstance(s, int) and 0 <= s < CLUB_COLOR_SLOTS else club_hash(snap.id) % CLUB_COLOR_SLOTS] += 1
    except Exception as e:
        _log(f'[GROUPS] club slot count failed (non-fatal): {e}')
    start = club_hash(gid) % CLUB_COLOR_SLOTS
    order = [(start + i) % CLUB_COLOR_SLOTS for i in range(CLUB_COLOR_SLOTS)]
    return min(order, key=lambda s: counts[s])

# Mirror of the frontend DEPT_RULES (index.html): keep both lists identical.
DEPT_RULES = [
    ('Executive', re.compile(r'\bchief\b|\bceo\b|\bcoo\b|\bcfo\b|\bcto\b|\bcmo\b|president|founder|^vp\b|vice president|head of', re.I)),
    ('Administrative', re.compile(r'executive assistant|administrative|admin assistant|office manager|coordinator|receptionist', re.I)),
    ('G&A', re.compile(r'finance|accountant|accounting|\bhr\b|people ops|legal|payroll|compliance|operations|\bops\b', re.I)),
    ('Marketing', re.compile(r'market|social|content|brand|\bseo\b|growth|creative|copywriter', re.I)),
    ('Underwriting', re.compile(r'underwrit', re.I)),
    ('Sales', re.compile(r'\bsales\b|account executive|business development|\bbdr\b|\bsdr\b|partnership', re.I)),
    ('Agent', re.compile(r'\bagent\b|agency', re.I)),
    ('Customer Success', re.compile(r'customer|success|support|service', re.I)),
    ('Claims', re.compile(r'\bclaims?\b', re.I)),
    ('Product & Engineering', re.compile(r'engineer|developer|product|\bdata\b|\bqa\b|technolog|software|designer', re.I)),
]
# One line of its own per department (the umbrella rules live once, on the
# Groups page header - required: no repeated boilerplate on every card).
DEPT_DESCRIPTIONS = {
    'Executive': 'Where the leadership team talks across the whole company.',
    'Administrative': 'The people who keep the office and the calendars running.',
    'G&A': 'Finance, people ops, legal and operations. The backbone.',
    'Marketing': 'Campaigns, content, brand and everything that tells our story.',
    'Underwriting': 'The risk minds behind every policy we write.',
    'Sales': 'Pipeline, partnerships and the deals that grow BriteCo.',
    'Agent': 'Our agents and agency partners out in the field.',
    'Customer Success': 'The first voice our customers hear, and the last word in service.',
    'Claims': 'Where promises are kept: claims handled with care and speed.',
    'Product & Engineering': 'The builders: product, engineering, data and design.',
}
LEADER_TITLE = re.compile(r'\bchief\b|\bceo\b|\bcoo\b|\bcfo\b|\bcto\b|\bcmo\b|president|founder|^vp\b|vice president|head of|director|\bmanager\b|\blead\b', re.I)


def _db():
    return _deps.get('firestore_client')


def _user():
    return _deps['get_current_user']() or {}


def _email():
    return (_user().get('email') or '').strip().lower()


def _log(text):
    _deps['safe_print'](text)


def _now():
    return _deps['now_iso']()


def _employees():
    return [e for e in _deps['list_employees']() if e.get('active') is not False]


def infer_departments(emp):
    """Same inference as the frontend (keep the two mirrors identical):
    explicit departments win EXCLUSIVELY - canonicalized through DEPT_RULES,
    unknown names kept as themselves - and the title only fills a void.
    (D23: the old union let 'Claims Coordinator' land people in
    Administrative beside their real department, and every raw HR label
    spawned a fragment department group and chat.)"""
    explicit = emp.get('departments') if isinstance(emp.get('departments'), list) else []
    if not explicit and emp.get('department'):
        explicit = [emp.get('department')]
    known = [d for d in explicit if isinstance(d, str) and d.strip()]
    if known:
        out = []
        for d in known:
            canon = None
            for name, rx in DEPT_RULES:
                if rx.search(d):
                    canon = name
            name2 = canon or d
            if name2 not in out:
                out.append(name2)
        return out
    text = emp.get('title') or ''
    out = [name for name, rx in DEPT_RULES if rx.search(text)]
    # D78-1400: no department on file and none in the title means none.
    # The old ['Administrative'] guess put such a person in that
    # department's group and chat while the directory said otherwise.
    return out


def is_leader(email, employees=None):
    """Direct reports or a leadership title (not rank-and-file titles that
    merely contain the word executive, e.g. Executive Assistant). A platform
    admin can override either way (leader_override on the roster record)."""
    email = (email or '').lower()
    if not email:
        return False
    employees = employees if employees is not None else _employees()
    me = next((e for e in employees if (e.get('email') or '').lower() == email), None)
    if not me:
        return False
    if me.get('leader_override') is not None:
        return bool(me.get('leader_override'))
    if any((e.get('manager_email') or '').lower() == email for e in employees):
        return True
    title = me.get('title') or ''
    if re.search(r'assistant|coordinator|associate|intern', title, re.I):
        return False
    return bool(LEADER_TITLE.search(title))


def is_platform_admin(user=None):
    """Editors and leaders, plus explicit grants (platform_admin_override).
    Group admins are NOT platform admins - group powers only (required)."""
    user = user if user is not None else _user()
    email = (user.get('email') or '').lower()
    if _deps['is_editor'](user):
        return True
    me = next((e for e in _employees() if (e.get('email') or '').lower() == email), None)
    if me and me.get('platform_admin_override') is not None:
        return bool(me.get('platform_admin_override'))
    return is_leader(email)


def platform_admin_emails(extra_editors=()):
    """D78-767: every address is_platform_admin says yes to, so the people
    TOLD about a group request (and seated in its ticket) are exactly the
    people who can approve it. Editors off the roster come in through
    `extra_editors`; a granted override is included and a revoked leader is
    not, because both answers come from is_platform_admin itself."""
    out = set(e.lower() for e in extra_editors if e)
    for e in _employees():
        em = (e.get('email') or '').lower()
        if em and em not in out and is_platform_admin({'email': em}):
            out.add(em)
    return sorted(out)


def is_true_admin(user=None):
    """Editors and explicit platform_admin_override grants ONLY - leaders do
    not qualify. Approval powers (e.g. onboarding decisions) hang on this, so
    a leader can request but never approve their own request (required)."""
    user = user if user is not None else _user()
    email = (user.get('email') or '').lower()
    if _deps['is_editor'](user):
        return True
    me = next((e for e in _employees() if (e.get('email') or '').lower() == email), None)
    return bool(me and me.get('platform_admin_override'))


# ---------------------------------------------------------------- platform ----
PLATFORM_SETTINGS = 'platform_settings'
# D79-02: the settings document is read through a per-worker cache that lives
# ten seconds (the maintenance gate asks on every API request, the chat
# freeze on every chat write; each used to cost a store read). This worker's
# own write refreshes it at once; another worker follows within ten seconds.
_PS_CACHE = {'at': 0.0, 'val': None}
_PS_TTL = 10.0
_PS_LOCK = threading.Lock()
_CHICAGO = pytz.timezone('America/Chicago')
MAINTENANCE_NOTE_MAX = 140


def platform_settings():
    if not _db():
        return {}
    now = time.monotonic()
    with _PS_LOCK:
        if _PS_CACHE['val'] is not None and now - _PS_CACHE['at'] < _PS_TTL:
            return dict(_PS_CACHE['val'])
    snap = _db().collection(PLATFORM_SETTINGS).document('main').get()
    val = (snap.to_dict() or {}) if snap.exists else {}
    with _PS_LOCK:
        _PS_CACHE['val'] = val
        _PS_CACHE['at'] = time.monotonic()
    return dict(val)


def invalidate_platform_settings_cache():
    """After this worker writes the document (or restores the store)."""
    with _PS_LOCK:
        _PS_CACHE['val'] = None
        _PS_CACHE['at'] = 0.0


def _clock_words(iso):
    """An ISO moment as the Chicago clock reads it, '5:42 PM'."""
    try:
        d = datetime.fromisoformat(iso)
        if d.tzinfo is None:
            d = _CHICAGO.localize(d)
        d = d.astimezone(_CHICAGO)
        return str(int(d.strftime('%I'))) + d.strftime(':%M %p')
    except Exception:
        return ''


def _until_iso(raw):
    """The moment maintenance is promised back by, as an ISO stamp with its
    offset: a typed Chicago time ('18:30', the form's HH:MM; the next such
    moment, today or tomorrow), or an ISO stamp (a naive one read as Chicago,
    which must still be ahead). Empty means no promise. Raises ValueError
    with the sentence the admin is told."""
    raw = (raw or '').strip() if isinstance(raw, str) else ''
    if not raw:
        return None
    now = datetime.now(_CHICAGO)
    m = re.match(r'^(\d{1,2}):(\d{2})$', raw)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if h > 23 or mi > 59:
            raise ValueError('That time did not read. Try 6:30 PM.')
        when = _CHICAGO.localize(datetime(now.year, now.month, now.day, h, mi))
        if when <= now:
            when = _CHICAGO.normalize(when + timedelta(days=1))
        return when.isoformat()
    try:
        d = datetime.fromisoformat(raw)
    except ValueError:
        raise ValueError('That time did not read. Try 6:30 PM.')
    if d.tzinfo is None:
        d = _CHICAGO.localize(d)
    if d <= now:
        raise ValueError('That time has already passed.')
    return d.astimezone(_CHICAGO).isoformat()


def maintenance_state():
    """D79-02: {on, until, note, since, by} from platform_settings/main.
    `until` is null once its moment has passed (never a promise that lapsed;
    the words then read "shortly"), `since` is when it was turned on."""
    m = platform_settings().get('maintenance')
    m = m if isinstance(m, dict) else {}
    until = m.get('until') or None
    if until:
        try:
            d = datetime.fromisoformat(until)
            if d.tzinfo is None:
                d = _CHICAGO.localize(d)
            if d <= datetime.now(_CHICAGO):
                until = None
        except Exception:
            until = None
    on = bool(m.get('on'))
    return {'on': on, 'until': until if on else None, 'note': clean_str(m.get('note'), MAINTENANCE_NOTE_MAX) if on else '',
            'since': (m.get('at') or None) if on else None, 'by': m.get('by') or ''}


def dept_chats_enabled(dept_gid=None):
    """Global switch, refinable per department (D7-20): a department group id
    (dept-<slug>) in dept_chats_off is frozen even while the global is on."""
    st = platform_settings()
    if not st.get('dept_chats_enabled', True):
        return False
    if dept_gid and dept_gid in (st.get('dept_chats_off') or []):
        return False
    return True


@groups_bp.route('/api/admin/platform', methods=['GET'])
def get_platform_settings():
    st = platform_settings()
    return jsonify({'success': True, 'dept_chats_enabled': st.get('dept_chats_enabled', True),
                    'dept_chats_off': st.get('dept_chats_off') or [],
                    'is_platform_admin': is_platform_admin(),
                    # D78-010: the Administration desk offers role editing only
                    # to the seats that can actually appoint (see set_role) -
                    # a title-leader reads the lists, never dead controls.
                    'is_true_admin': is_true_admin(),
                    # D79-02: the Maintenance section reads where things stand.
                    'maintenance': maintenance_state()})


@groups_bp.route('/api/admin/platform', methods=['POST'])
def set_platform_settings():
    """Editors and appointed platform admins: {dept_chats_enabled,
    dept_chats_off, maintenance}. Switching department chats off freezes them
    (no new messages) - history is never deleted (required).

    D78-2008: freezing a department's chat is a key into a group's chat,
    which B1.12 #36 gives to the MODERATION hat (is_true_admin) alone. A
    title-leader (organizing hat) could switch every department chat off.

    D79-02: `maintenance` is {on, until, note}: `until` a typed Chicago time
    (HH:MM, the next such moment) or an ISO stamp, or empty for no promise;
    `note` at most 140 characters, shown to everyone as typed. Turning it on
    stores {on, until, note, by, at} (at is kept when it was already on, so
    "on since" stays true); turning it off clears the promise and the note.
    Every switch writes the audit trail (maintenance_on, maintenance_off)."""
    if not _db():
        return _no_db()
    if not is_true_admin():
        # D79-02: the one refusal covers every setting on the route (the department chats and maintenance mode).
        return jsonify({'success': False, 'error': 'Only editors and appointed platform admins can change these settings.'}), 403
    data = request.get_json(silent=True) or {}
    patch = {}
    if 'dept_chats_enabled' in data:
        patch['dept_chats_enabled'] = bool(data['dept_chats_enabled'])
    if 'dept_chats_off' in data and isinstance(data['dept_chats_off'], list):
        patch['dept_chats_off'] = [str(x)[:60] for x in data['dept_chats_off'] if isinstance(x, str) and x.startswith('dept-')][:50]
    audit = None
    if 'maintenance' in data:
        m = data['maintenance']
        if not isinstance(m, dict):
            return jsonify({'success': False, 'error': 'Send maintenance as an object with on, until and note.'}), 400
        cur = platform_settings().get('maintenance')
        cur = cur if isinstance(cur, dict) else {}
        if m.get('on'):
            note_raw = m.get('note') if isinstance(m.get('note'), str) else ''
            if len(clean_str(note_raw, 100000)) > MAINTENANCE_NOTE_MAX:
                return jsonify({'success': False, 'error': 'Keep the note to %d characters.' % MAINTENANCE_NOTE_MAX}), 400
            try:
                until = _until_iso(m.get('until') if isinstance(m.get('until'), str) else '')
            except ValueError as e:
                return jsonify({'success': False, 'error': str(e)}), 400
            note = clean_str(note_raw, MAINTENANCE_NOTE_MAX)
            patch['maintenance'] = {'on': True, 'until': until, 'note': note, 'by': _email(),
                                    'at': cur.get('at') if cur.get('on') and cur.get('at') else _now()}
            audit = ('maintenance_on', ((('Back by %s. ' % _clock_words(until)) if until else '') + note).strip())
        else:
            if not cur.get('on'):
                return jsonify({'success': False, 'error': 'Maintenance mode is already off.'}), 409
            patch['maintenance'] = {'on': False, 'until': None, 'note': '', 'by': _email(), 'at': _now()}
            since = _clock_words(cur.get('at') or '')
            audit = ('maintenance_off', ('It had been on since %s.' % since) if since else '')
    if not patch:
        return jsonify({'success': False, 'error': 'Nothing has changed.'}), 400
    _db().collection(PLATFORM_SETTINGS).document('main').set(patch, merge=True)
    invalidate_platform_settings_cache()   # D79-02: this worker reads its own write at once
    if audit:
        log_action('platform', audit[0], '', audit[1])
    other = {k: v for k, v in patch.items() if k != 'maintenance'}
    if other:
        log_action('platform', 'settings_changed', '', str(other))
    return jsonify({'success': True, 'maintenance': maintenance_state()})


@groups_bp.route('/api/admin/audit', methods=['GET'])
def audit_trail():
    """The investigation page's data (D6-41): every recorded action, newest
    first. Platform admins see everything; group admins only their groups'
    entries (D6-42). D78-010: the trail carries a group's own history rows,
    the same rows /api/groups/<gid>/log guards, so a title-leader keeps the
    platform trail but not the private rows of clubs they are not in.
    Filters: ?q= (text), ?action=, ?group=."""
    if not _db():
        return _no_db()
    email = _email()
    employees = _employees()
    platform = is_platform_admin()
    moderate = is_true_admin()
    my_admin = []
    if not moderate:
        for snap in _db().collection(GROUPS_COLLECTION).stream():
            g = snap.to_dict() or {}
            if g.get('status') != 'active':
                continue
            g['id'] = snap.id
            if email in (enrich(g, employees, email).get('admins') or []):
                my_admin.append(snap.id)
        if not platform and not my_admin:
            return jsonify({'success': False, 'error': 'Only a platform admin can do that.'}), 403
    # D78-010: a leader keeps the platform-wide trail (role changes, events,
    # settings) and the groups they belong to or run; the history of a club
    # they are not in is members-only sight, the same wall as its own log.
    visible_groups = None
    if platform and not moderate:
        visible_groups = set(my_admin) | set(groups_for(email))
    q = (request.args.get('q') or '').strip().lower()
    action_f = (request.args.get('action') or '').strip().lower()
    group_f = (request.args.get('group') or '').strip().lower()
    actor_f = (request.args.get('actor') or '').strip().lower()
    from_f = (request.args.get('from') or '').strip()      # YYYY-MM-DD
    to_f = (request.args.get('to') or '').strip()
    out = []
    counts = {}
    group_names = {}
    for snap in _db().collection(GROUPS_COLLECTION).stream():
        g_n = (snap.to_dict() or {}).get('name')
        if g_n:
            group_names[snap.id] = g_n      # requested groups included: they have names too
    for snap in _db().collection(GROUP_LOG_COLLECTION).stream():
        d = snap.to_dict() or {}
        gid = d.get('group_id') or ''
        if not platform and gid not in my_admin:
            continue
        if visible_groups is not None and gid and gid != 'platform' and gid not in visible_groups:
            continue   # D78-010: a club's history is members-only, trail or no trail
        if group_f and gid != group_f:
            continue
        if action_f and action_f not in (d.get('action') or '').lower():
            continue
        if actor_f and (d.get('by') or '').lower() != actor_f:
            continue
        day = str(d.get('at') or '')[:10]
        if from_f and day and day < from_f:
            continue
        if to_f and day and day > to_f:
            continue
        if q and q not in (' '.join(str(d.get(k) or '') for k in ('by', 'by_name', 'action', 'target', 'target_id', 'note', 'group_id'))).lower():
            continue
        d['id'] = snap.id
        # D78-130: the row carries its group's NAME, so a
        # requested group (never in the page's active list) reads as the club
        # people asked for instead of a raw slug.
        if gid and gid != 'platform':
            d['group_name'] = group_names.get(gid, '')
        counts[d.get('action') or ''] = counts.get(d.get('action') or '', 0) + 1
        out.append(d)
    out.sort(key=lambda x: x.get('at', ''), reverse=True)
    return jsonify({'success': True, 'entries': out[:400], 'scope': 'platform' if platform else 'groups',
                    'total': len(out), 'counts': counts,
                    'groups': my_admin if not platform else []})


@groups_bp.route('/api/admin/roles', methods=['GET'])
def list_roles():
    """Platform admins: who currently counts as a leader / platform admin,
    with any explicit overrides, for the Administration card in Settings."""
    if not is_platform_admin():
        return jsonify({'success': False, 'error': 'Only a platform admin can do that.'}), 403
    employees = _employees()
    out = []
    for e in employees:
        em = (e.get('email') or '').lower()
        leader = is_leader(em, employees)
        admin = is_platform_admin({'email': em}) if not _deps['is_editor']({'email': em}) else True
        if leader or admin or e.get('leader_override') is not None or e.get('platform_admin_override') is not None:
            out.append({'email': em, 'name': e.get('name') or em, 'title': e.get('title') or '',
                        'is_leader': leader, 'is_platform_admin': admin,
                        'leader_override': e.get('leader_override'),
                        'platform_admin_override': e.get('platform_admin_override')})
    return jsonify({'success': True, 'people': out})


@groups_bp.route('/api/admin/roles', methods=['POST'])
def set_role():
    """Platform admins: {email, role: 'platform_admin'|'leader', on: bool|null}.
    null clears the override (back to the computed rule). Logged, notified."""
    if not _db():
        return _no_db()
    # D78-010: appointing is a TRUE-admin power (editors and explicit
    # grants). On is_platform_admin any title-leader could grant HIMSELF
    # platform_admin_override and walk through every wall this batch built.
    if not is_true_admin():
        return jsonify({'success': False, 'error': 'Only a platform admin can do that.'}), 403
    data = request.get_json(silent=True) or {}
    target = clean_str(data.get('email'), 200).lower()   # D78-152
    role = data.get('role')
    emp = next((e for e in _employees() if (e.get('email') or '').lower() == target), None)
    if not emp:
        return jsonify({'success': False, 'error': 'No one on the roster has that email.'}), 404
    if role not in ('platform_admin', 'leader'):
        # D78-381: a seat is named the way the screen names it.
        return jsonify({'success': False, 'error': 'Pick either platform admin or leader.'}), 400
    field = 'platform_admin_override' if role == 'platform_admin' else 'leader_override'
    value = data.get('on')
    if value is not None and not isinstance(value, bool):
        # D78-1940: on is true, false or null. Any other value used to count
        # as a grant (a list read as yes) and told the person so.
        return jsonify({'success': False, 'error': 'Pick on or off.'}), 400
    emp = dict(emp)
    emp[field] = value
    if not _deps['upsert_employee'](target, emp):
        return jsonify({'success': False, 'error': STORAGE_DOWN}), 500
    log_action('platform', 'role_' + role + ('_granted' if value else ('_cleared' if value is None else '_removed')), target)
    notify = _deps.get('notify')
    # D78-397: losing a power is news too. Only a grant was ever told, while
    # the Administration desk's own words claimed everyone had been notified.
    # A clear (value None, back to the computed roster rule) changes nothing
    # the person holds today, so it stays quiet; the answer reports which of
    # the three happened so the desk can word its message by what really did.
    words = 'platform admin' if role == 'platform_admin' else 'leader'
    notified = False
    if notify and value is True:
        notify(target, 'group', 'You now have ' + words + ' powers on BriteSide.', None)
        notified = True
    elif notify and value is False:
        notify(target, 'group', 'Your ' + words + ' powers on BriteSide were removed.', None)
        notified = True
    return jsonify({'success': True, 'notified': notified})


def slug(name):
    return re.sub(r'[^a-z0-9]+', '-', (name or '').lower()).strip('-')[:60]


def department_group_id(dept):
    return 'dept-' + slug(dept)


def _dept_members(dept, employees):
    return [(e.get('email') or '').lower() for e in employees if dept in infer_departments(e)]


def _dept_admins(dept, employees, removed):
    members = _dept_members(dept, employees)
    return [em for em in members if is_leader(em, employees) and em not in (removed or [])]


def _load_group(gid):
    if not _db():
        return None
    snap = _db().collection(GROUPS_COLLECTION).document(gid).get()
    if not snap.exists:
        return None
    d = snap.to_dict() or {}
    d['id'] = snap.id
    return d


def _ensure_department_groups(employees):
    """Department groups exist for every department that has members."""
    depts = {}
    for e in employees:
        for d in infer_departments(e):
            depts[d] = True
    existing = {s.id: (s.to_dict() or {}) for s in _db().collection(GROUPS_COLLECTION).stream()}
    for d in depts:
        gid = department_group_id(d)
        if gid not in existing:
            _db().collection(GROUPS_COLLECTION).document(gid).set({
                'name': d, 'kind': 'department', 'department': d,
                'description': DEPT_DESCRIPTIONS.get(d, f'The {d} team.'),
                'admins': [], 'removed_admins': [], 'members': [], 'status': 'active',
                'created_at': _now(), 'requested_by': '',
            })
            existing[gid] = {'kind': 'department', 'department': d}
        else:
            old = (existing[gid].get('description') or '') if isinstance(existing[gid], dict) else ''
            if old.startswith('Everyone in '):
                _db().collection(GROUPS_COLLECTION).document(gid).update({'description': DEPT_DESCRIPTIONS.get(d, f'The {d} team.')})
    return existing


def enrich(g, employees, viewer):
    """Resolve derived membership/admins and the viewer's relation."""
    g = dict(g)
    if g.get('kind') == 'department':
        g['members'] = _dept_members(g.get('department') or g.get('name'), employees)
        g['admins'] = _dept_admins(g.get('department') or g.get('name'), employees, g.get('removed_admins'))
    else:
        g['members'] = sorted(set([m for m in (g.get('members') or []) if isinstance(m, str)] + [a for a in (g.get('admins') or [])]))
        g['admins'] = [a for a in (g.get('admins') or []) if isinstance(a, str)]
    g['member_count'] = len(g['members'])
    g['is_member'] = viewer in g['members']
    g['is_group_admin'] = viewer in g['admins']
    # D78-010: the platform-admin hat, which every title-leader wears, is
    # never a group power. is_admin - the flag that opens Manage and the
    # group log - belongs to the group's own admins and to true admins
    # (editors plus explicit grants), never to a leader passing by.
    _ta = is_true_admin()
    g['is_admin'] = g['is_group_admin'] or _ta
    # D78-012: sight is its own flag, so no door on the page keys on the
    # leader-passing is_platform_admin while the server's wall does not.
    g['can_view'] = g['is_member'] or g['is_group_admin'] or _ta
    if g.get('kind') != 'department':
        # D78-014: every club declares its door. A club made before the
        # field existed is closed by default: people ask, admins approve.
        g['join_policy'] = g.get('join_policy') if g.get('join_policy') in ('open', 'request') else 'request'
        # D78-1935: a member is never also pending (a stale ask left from
        # before a closed club opened is read as settled).
        g['pending_request'] = viewer in [a for a in (g.get('join_requests') or []) if isinstance(a, str)] and not g['is_member']
        # D78-1106: every club answers with its colour slot; a club approved
        # before slots existed takes its hashed one.
        if not (isinstance(g.get('color_slot'), int) and 0 <= g['color_slot'] < CLUB_COLOR_SLOTS) and g.get('id'):
            g['color_slot'] = club_hash(g['id']) % CLUB_COLOR_SLOTS
    g.pop('removed_admins', None)
    g.pop('join_requests', None)   # who asked is for the club's admins, not the whole list
    return g


def _roster_for_viewer(g):
    """D78-1046: a club's roster is for the people who can stand inside it.
    Its members, its own admins and true admins read who is in it; anyone
    else reads its name, its description, its door and its size, the way a
    private group elsewhere shows its size and never its member list.
    Department groups follow the org chart, which the directory already
    shows to everyone, so theirs stays readable. Applied to what the list
    and the group page ANSWER, never inside enrich(), whose admins and
    members every permission check on the server leans on."""
    g['admin_count'] = len(g.get('admins') or [])
    if g.get('kind') != 'department' and not g.get('can_view'):
        g.pop('members', None)
        g.pop('admins', None)
        g.pop('people', None)
    return g


def groups_for(email):
    """Group ids the person belongs to (used by the feed for per-user curation)."""
    if not _db():
        return []
    employees = _employees()
    me = next((e for e in employees if (e.get('email') or '').lower() == email), None)
    out = []
    if me:
        out += [department_group_id(d) for d in infer_departments(me)]
    for snap in _db().collection(GROUPS_COLLECTION).where('kind', '==', 'custom').stream():
        d = snap.to_dict() or {}
        if d.get('status') == 'active' and (email in (d.get('members') or []) or email in (d.get('admins') or [])):
            out.append(snap.id)
    return out


def can_post_in(email, gid):
    """D42-38 (required): only members speak in a group. No admin or
    leader bypass on authorship -
    moderation sight is a different power from a member's voice."""
    return gid in groups_for(email)


def log_action(gid, action, target='', note='', target_id='', extra=None):
    """One row on the audit trail. D78-130: `target` is
    what a person reads (a ticket's number and subject, a post's title, a
    group's name); `target_id` keeps the machine-readable id beside it, so
    naming the row never costs the trail its searchability. D79-46: `extra`
    carries the machine facts a row's words name (the admin a ticket was
    given to, `to`; who held it, `from`), so the desk metrics count from the
    trail without reading names back out of sentences."""
    try:
        role = 'member'
        if is_platform_admin():
            role = 'platform admin'
        else:
            g = _load_group(gid)
            if g and _email() in (enrich(g, _employees(), _email()).get('admins') or []):
                role = 'group admin'
        _db().collection(GROUP_LOG_COLLECTION).add({
            'group_id': gid, 'action': action, 'by': _email(), 'by_name': _user().get('name') or _email(),
            'by_role': role, 'target': target, 'target_id': target_id, 'note': clean_str(note, 300), 'at': _now(),
            **{k: v for k, v in (extra or {}).items() if isinstance(k, str) and k not in (
                'group_id', 'action', 'by', 'by_name', 'by_role', 'target', 'target_id', 'note', 'at')},
        })
    except Exception as e:
        _log(f'[GROUPS] log failed (non-fatal): {e}')


def _live_people(emails, *kinds):
    """D79-04: a personal live stamp (backend/live.py, reached through _deps
    so this module never imports it); never fails the write it follows."""
    lv = _deps.get('live')
    if lv:
        try:
            lv.people(emails, *kinds)
        except Exception as e:
            _log(f'[GROUPS] live stamp skipped (non-fatal): {e!r}')


def _no_db():
    # D78-1945: every refusal in this file is a whole sentence ending in a
    # full stop, because the page shows it as it comes (uiAlert(d.error)).
    return jsonify({'success': False, 'error': 'Groups are not available right now. Try again in a moment.'}), 503


@groups_bp.route('/api/groups', methods=['GET'])
def list_groups():
    """Every active group (members, admins, counts) plus pending requests for
    platform admins. `mine` lists the viewer's group ids."""
    if not _db():
        return _no_db()
    viewer = _email()
    try:
        employees = _employees()
        _ensure_department_groups(employees)
        out, pending = [], []
        for snap in _db().collection(GROUPS_COLLECTION).stream():
            d = snap.to_dict() or {}
            d['id'] = snap.id
            if d.get('status') == 'requested':
                if is_platform_admin() or d.get('requested_by') == viewer:
                    pending.append(d)
                continue
            if d.get('status') == 'declined' and d.get('requested_by') == viewer:
                pending.append(d)
                continue
            if d.get('status') != 'active':
                continue
            out.append(enrich(d, employees, viewer))
        out.sort(key=lambda g: (g.get('kind') != 'department', (g.get('name') or '').lower()))
        out = [_roster_for_viewer(g) for g in out]   # D78-1046
        return jsonify({'success': True, 'groups': out, 'pending': pending,
                        'mine': [g['id'] for g in out if g['is_member']],
                        'is_platform_admin': is_platform_admin(),
                        # D78-012: moderation sight is its own flag, so the
                        # page never treats a title-leader as an overseer.
                        'can_moderate': is_true_admin()})
    except Exception as e:
        _log(f'[GROUPS] list error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@groups_bp.route('/api/groups/<gid>', methods=['GET'])
def get_group(gid):
    if not _db():
        return _no_db()
    raw = _load_group(gid)
    if not raw or raw.get('status') != 'active':
        return jsonify({'success': False, 'error': 'That group is not here any more.'}), 404
    employees = _employees()
    g = enrich(raw, employees, _email())
    g['can_moderate'] = is_true_admin()   # D78-012: the page's doors read this, never the leader hat
    by_email = {(e.get('email') or '').lower(): e for e in employees}
    g['people'] = [{'email': em, 'name': by_email.get(em, {}).get('name') or em, 'title': by_email.get(em, {}).get('title') or '',
                    'photo_url': by_email.get(em, {}).get('photo_url') or '', 'is_admin': em in g['admins']} for em in g['members']]
    # D78-1341: admins lead the roster (D31-06), sorted once here so the
    # banner's eight faces, the members dialog and Manage all agree; each
    # half then reads by name.
    g['people'].sort(key=lambda p: (not p['is_admin'], (p['name'] or p['email']).lower()))
    if g['is_admin']:
        if g.get('kind') == 'department':
            # D78-011: Manage shows the removed leaders with a Re-add door
            # instead of a free-typed picker that could never seat anyone.
            g['removed_leaders'] = [{'email': em, 'name': by_email.get(em, {}).get('name') or em}
                                    for em in (raw.get('removed_admins') or []) if isinstance(em, str) and em in by_email]
        else:
            # D78-014: the club's open asks to join, for its admins alone.
            # D78-1935: an ask from someone already inside is not an ask.
            g['asks'] = [{'email': em, 'name': by_email.get(em, {}).get('name') or em}
                         for em in (raw.get('join_requests') or []) if isinstance(em, str) and em in by_email and em not in g['members']]
    return jsonify({'success': True, 'group': _roster_for_viewer(g)})   # D78-1046


@groups_bp.route('/api/groups/request', methods=['POST'])
def request_group():
    """Anyone asks for a custom group: {name, description, co_admins: [emails]}.
    Kept simple on purpose (D4-38). Platform admins are notified."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in first.'}), 401
    data = request.get_json(silent=True) or {}
    # D78-1108: a name or description past its limit is refused with the
    # limit named, never stored shortened behind a 200.
    if len(clean_str(data.get('name'), 100000)) > GROUP_NAME_MAX:
        return jsonify({'success': False, 'error': f'Group names are {GROUP_NAME_MAX} characters or fewer.'}), 400
    if len(clean_str(data.get('description'), 100000)) > GROUP_DESC_MAX:
        return jsonify({'success': False, 'error': f'Keep the description to {GROUP_DESC_MAX} characters.'}), 400
    name = clean_str(data.get('name'), GROUP_NAME_MAX)
    if len(name) < 3:
        return jsonify({'success': False, 'error': 'Give the group a name of 3 characters or more.'}), 400
    _rules = house_rules_refusal([('name', name), ('description', data.get('description'))])   # D78-2107
    if _rules:
        return jsonify({'success': False, 'error': _rules}), 400
    nslug = slug(name)
    if not nslug:
        return jsonify({'success': False, 'error': 'Use letters or numbers in the name.'}), 400
    # D78-016: uniqueness follows NAMES and STATUS, never a bare document id.
    # A declined name is free again, a pending one says so, and a renamed
    # group's new name is protected even though its id still spells the old.
    for snap in _db().collection(GROUPS_COLLECTION).stream():
        d0 = snap.to_dict() or {}
        if d0.get('status') not in ('active', 'requested') or slug(d0.get('name')) != nslug:
            continue
        if d0.get('status') == 'requested':
            return jsonify({'success': False, 'error': 'That name is already waiting for a decision.'}), 409
        return jsonify({'success': False, 'error': 'A group with that name already exists.'}), 409
    # A declined row may still sit on the plain slug. The record stays where
    # it is (a status changes, nothing is deleted) and the new request takes
    # the next free id.
    gid = 'g-' + nslug
    _n = 2
    while _load_group(gid):
        gid = 'g-' + nslug + '-' + str(_n)
        _n += 1
    roster = set((e.get('email') or '').lower() for e in _employees())
    # D78-1936: a list field that arrives as a number or a word is read as
    # an empty list (the D78-152 rule), never iterated into a 500.
    co_raw = data.get('co_admins') if isinstance(data.get('co_admins'), list) else []
    members_raw = data.get('members') if isinstance(data.get('members'), list) else []
    co = [c.strip().lower() for c in co_raw if isinstance(c, str) and c.strip().lower() in roster][:10]
    members = [m.strip().lower() for m in members_raw if isinstance(m, str) and m.strip().lower() in roster][:200]
    doc = {
        'name': name, 'kind': 'custom', 'department': '', 'description': clean_str(data.get('description'), GROUP_DESC_MAX),
        'admins': [email] + [c for c in co if c != email], 'members': [m for m in members if m != email], 'removed_admins': [],
        'requested_by': email, 'requested_by_name': _user().get('name') or email, 'created_at': _now(),
        'status': 'requested',
        # D78-014: the club's door, declared when it is asked for. 'request'
        # means people ask and an admin approves; 'open' means one click.
        'join_policy': data.get('join_policy') if data.get('join_policy') in ('open', 'request') else 'request',
        'join_requests': [],
    }
    try:
        _db().collection(GROUPS_COLLECTION).document(gid).set(doc)
        log_action(gid, 'requested', name)
        # TS-ADM (D78-2956): the request IS a ticket from this moment, in the
        # admins' Team desk and the requester's My requests; the decision,
        # the talk and the appeal all happen on it.
        from backend import desk as _desk
        admins = list(_deps.get('admin_emails', lambda: [])())
        tid = _desk.open_group_ticket(gid, doc, admins)
        notify = _deps.get('notify')
        if notify:
            for ed in admins:
                # D78-017: the group link is what a later rename sweeps on, so
                # this line speaks the new name too (the footprints law, D38).
                # TS-ADM: the note opens the request's ticket.
                notify(ed, 'group', f'{doc["requested_by_name"]} asked for a new group: {name}', None,
                       thread=tid or None, link=('desk:' + tid) if tid else None, group_id=gid)
        return jsonify({'success': True, 'id': gid, 'status': 'requested', 'ticket': tid})
    except Exception as e:
        _log(f'[GROUPS] request error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@groups_bp.route('/api/groups/<gid>/decision', methods=['POST'])
def decide_group(gid):
    """Platform admins approve or decline a request: {approve: bool, note}."""
    if not _db():
        return _no_db()
    if not is_platform_admin():
        return jsonify({'success': False, 'error': 'Only a platform admin can do that.'}), 403
    g = _load_group(gid)
    if not g or g.get('status') != 'requested':
        return jsonify({'success': False, 'error': 'That request is no longer waiting for a decision.'}), 404
    if (g.get('requested_by') or '').lower() == _email() and not is_true_admin():
        # D78-1941: the person who asked is not the person who decides. A
        # title-leader may decide other people's requests (B3 point 36) but
        # never their own, the separation is_true_admin records for welcomes.
        return jsonify({'success': False, 'error': 'Someone else on the admin team decides your own request.'}), 403
    data = request.get_json(silent=True) or {}
    approve = data.get('approve')
    if not isinstance(approve, bool):
        # D78-1940: only a real yes or no decides.
        return jsonify({'success': False, 'error': 'That did not save. Try again.'}), 400
    decided = {'status': 'active' if approve else 'declined', 'decided_by': _email(), 'decided_at': _now()}
    if approve and not isinstance(g.get('color_slot'), int):
        decided['color_slot'] = _pick_club_slot(gid)   # D78-1106: the club's own colour, fixed from here on
    _db().collection(GROUPS_COLLECTION).document(gid).update(decided)
    log_action(gid, 'approved' if approve else 'declined', g.get('name'), data.get('note'))
    # D35-05 (required): the decision is an ACTION ROW inside the request's
    # ticket thread, and the ticket remembers who acted last. TS-ADM
    # (D78-2956): every request has its ticket, so one asked before tickets
    # opened with it grows its ticket first and the decision is never lost.
    try:
        from backend import desk as _desk
        _desk.open_group_ticket(gid, g)
        tref = _db().collection('chats').document('gticket__' + gid)
        if tref.get().exists:
            actor = _user().get('name') or _email()
            note_txt = close_sentence(clean_str(data.get('note'), 120))   # D78-1937: the reason ends its sentence
            # D78-2145 (the D79-43 row model): the row is the verb phrase and
            # the reason rides as its note, and the ticket's last-action
            # stamps name this row (its note and id), never a stale note or
            # row left by an earlier act such as a question to a leader.
            act = 'approved the group' if approve else 'declined the request'
            row = {'action': True, 'from': _email(), 'from_name': actor,
                   'body': act, 'created_at': _now()}
            if note_txt:
                row['note'] = note_txt
            _, mref = tref.collection('messages').add(row)
            tref.set({'last_action': act, 'last_action_by': actor,
                      'last_action_at': _now(), 'updated_at': _now(),
                      'last_action_note': note_txt, 'last_action_mid': mref.id}, merge=True)
    except Exception as e:
        _log(f'[GROUPS] decision action row failed (non-fatal): {e}')
    notify = _deps.get('notify')
    if notify and g.get('requested_by'):
        # D78-017: linked to the group, so a later rename rewrites this line.
        notify(g['requested_by'], 'group', ('Your group "%s" is approved. You are its admin.' % g.get('name')) if approve
               else ('Your group request "%s" was not approved.' % g.get('name')
                     # D78-1937: the reason is its own closed sentence, in the
                     # 'Reason:' voice feed.py's notices already use (D78-945).
                     + ((' Reason: ' + close_sentence(clean_str(data.get('note'), 200))) if clean_str(data.get('note'), 200) else '')), None, group_id=gid)
    if notify and approve:
        # D78-1044: approval seats everyone the request named, so everyone it
        # seats hears it, in the same words the Manage doors already use for
        # the same act. A declined request seats nobody and tells nobody else.
        # A person named both ways hears the admin line once; notify() skips
        # the approver and anyone who switched group news off.
        told = {(g.get('requested_by') or '').lower()}
        try:
            for e in [a for a in (g.get('admins') or []) if isinstance(a, str)]:
                if e.lower() not in told:
                    told.add(e.lower())
                    notify(e, 'group', f'You are now an admin of {g.get("name")}.', None, link='view:groups', group_id=gid)
            for e in [m for m in (g.get('members') or []) if isinstance(m, str)]:
                if e.lower() not in told:
                    told.add(e.lower())
                    notify(e, 'group', f'You were added to {g.get("name")}.', None, link='view:groups', group_id=gid)
        except Exception as e:
            _log(f'[GROUPS] approval seat notices failed (non-fatal): {e}')
    return jsonify({'success': True, 'status': 'active' if approve else 'declined'})


@groups_bp.route('/api/groups/<gid>/ticket', methods=['POST'])
def group_request_ticket(gid):
    """{message}: continues the two-way conversation about a group request
    on its ticket - platform admins use it to talk before declining, the
    requestor uses it to appeal a decline. TS-ADM (D78-2956, D78-2957): the
    ticket opens with the request itself; it lives in the Team desk and in
    My requests, never in Messages, and everything stays on record."""
    if not _db():
        return _no_db()
    email = _email()
    g = _load_group(gid)
    if not g or g.get('kind') != 'custom' or g.get('status') not in ('requested', 'declined'):
        return jsonify({'success': False, 'error': 'That request is not open any more.'}), 404
    if email != (g.get('requested_by') or '') and not is_platform_admin():
        return jsonify({'success': False, 'error': 'Only the requester and platform admins can join this ticket.'}), 403
    message = clean_str((request.get_json(silent=True) or {}).get('message'), 600)
    if len(message) < 3:
        return jsonify({'success': False, 'error': 'Write a short message first.'}), 400
    _rules = house_rules_refusal([('message', message)])   # D78-2107: a ticket message is a chat message
    if _rules:
        return jsonify({'success': False, 'error': _rules}), 400
    admins = list(_deps.get('admin_emails', lambda: [])())
    from backend import desk as _desk
    _desk.open_group_ticket(gid, g, admins)   # TS-ADM: a request from before tickets opened with it starts with its own words
    tid = 'gticket__' + gid
    chats = _db().collection('chats')
    doc = chats.document(tid)
    _prev = doc.get()
    existed = _prev.exists
    was_closed = ((_prev.to_dict() or {}).get('status') or 'open') == 'closed'
    # TS-ADM: the seats are the union of who sits on the ticket already (a
    # person seated to decide among them) and the requester and admins; a
    # merge set of a list replaces it whole, so nobody is dropped here.
    _seated = [p for p in ((_prev.to_dict() or {}).get('participants') or []) if isinstance(p, str)]
    tdoc = {
        'participants': sorted(set([p for p in [g.get('requested_by')] + admins + _seated if p])),
        'topic': 'Group request: ' + (g.get('name') or gid),
        'kind': 'ticket', 'group_id': gid,
        'updated_at': _now(), 'last_body': plain_preview(message)[:120], 'last_from': email,
        'created_by': g.get('requested_by') or email,
        'created_by_name': g.get('requested_by_name') or '',
    }
    if not existed:
        tdoc['created_at'] = _now()
    doc.set(tdoc, merge=True)
    if not existed:
        try:
            chats.document(tid).collection('messages').add({
                'action': True, 'from': g.get('requested_by') or email,
                'from_name': g.get('requested_by_name') or (_user().get('name') or email),
                'body': 'opened the ticket', 'created_at': _now(),
            })
        except Exception as e:
            _log(f'[GROUPS] opened-row failed (non-fatal): {e}')
    if was_closed:
        # D78-148: a closed ticket takes no silent user writes - the door
        # reopens it on the record, so the desk sees a live conversation
        # and the person can carry it on.
        actor_w = _user().get('name') or email
        # D78-1910: the reopening answers a standing ask to reopen, as the
        # desk's own reopen does (feed.ticket_status, reopen_ticket_if_closed).
        doc.set({'status': 'open', 'status_by': email, 'status_by_name': actor_w,
                 'status_at': _now(), 'reopen_requested_by': '',
                 'reopen_requested_by_name': '', 'reopen_requested_at': ''}, merge=True)
        try:
            chats.document(tid).collection('messages').add({
                'action': True, 'from': email, 'from_name': actor_w,
                'body': 'reopened the ticket with a new message', 'created_at': _now(),
            })
        except Exception as e:
            _log(f'[GROUPS] reopen row failed (non-fatal): {e}')
    chats.document(tid).collection('messages').add({
        'from': email, 'from_name': _user().get('name') or email,
        'body': message, 'created_at': _now(),
    })
    log_action(gid, 'ticket_message', g.get('name'), message[:120])
    notify = _deps.get('notify')
    sender = _user().get('name') or email
    if notify:
        targets = admins if email == g.get('requested_by') else [g.get('requested_by')]
        line = f'{sender} on the "{g.get("name")}" group request: {quote_snip(message, 80)}'
        for t in targets:
            if t and t != email:
                # D78-017: the thread already ends in __<gid>; the explicit
                # group id keeps the rename sweep's key unambiguous.
                # TS-ADM (D78-2957): never a 'message' note, which files under
                # Messages: everyone hears it as group news that opens the
                # ticket (the Team desk for an editor, My requests for the
                # requester and a platform admin who is not one).
                notify(t, 'group', line, None, thread=tid, link='desk:' + tid, group_id=gid)
    return jsonify({'success': True, 'thread': tid, 'existing': existed})


@groups_bp.route('/api/groups/<gid>/membership', methods=['POST'])
def membership(gid):
    """{action: 'join'|'leave'|'cancel-request'} on a custom group. Department
    groups are derived from the roster: 400. D78-014: a club whose join_policy
    is 'request' (the default) turns a join into an ask its admins answer;
    only an 'open' club joins in one click. The last admin hands off first."""
    if not _db():
        return _no_db()
    email = _email()
    g = _load_group(gid)
    if not g or g.get('status') != 'active':
        return jsonify({'success': False, 'error': 'That group is not here any more.'}), 404
    if g.get('kind') == 'department':
        return jsonify({'success': False, 'error': 'Department groups follow the roster. Ask a platform admin to change someone\'s department.'}), 400
    action = (request.get_json(silent=True) or {}).get('action')
    members = [m for m in (g.get('members') or []) if isinstance(m, str)]
    admins = [a for a in (g.get('admins') or []) if isinstance(a, str)]
    asks = [a for a in (g.get('join_requests') or []) if isinstance(a, str)]
    notify = _deps.get('notify')
    # Atomic membership writes (D30-R2): two people joining at once both land.
    if action == 'join':
        if email in members or email in admins:
            # D78-1042: joining a group you are already in changes nothing, so
            # it is refused in words (never a success, never a log row); the
            # state rides along so a stale page can repaint itself.
            return jsonify({'success': False, 'error': 'You are already in this group.', 'is_member': True, 'is_admin': email in admins, 'status': 'member'}), 409
        policy = g.get('join_policy') if g.get('join_policy') in ('open', 'request') else 'request'
        if g.get('join_policy') not in ('open', 'request'):
            # D78-014: a club from before the door existed is closed. The
            # synthesized default is written down BEFORE the atomic ask
            # below leans on it, so the club's door is never a guess.
            _db().collection(GROUPS_COLLECTION).document(gid).update({'join_policy': policy})
        if policy == 'request':
            if email not in asks:
                _db().collection(GROUPS_COLLECTION).document(gid).update({'join_requests': _fx.ArrayUnion([email])})
                log_action(gid, 'join_requested', email)
                if notify:
                    my_name = _user().get('name') or email
                    for adm in admins:
                        notify(adm, 'group', f'{my_name} asks to join {g.get("name")}. Approve or decline it under Manage on the group page.', None, link='groupmanage:' + gid, group_id=gid)   # D78-1045: lands in Manage
            return jsonify({'success': True, 'is_member': False, 'is_admin': False, 'status': 'requested'})
        # D78-1935: joining settles any ask left from when the club was
        # closed, the way add_member does, so Manage never lists a member
        # as still asking and their own page never says pending.
        _db().collection(GROUPS_COLLECTION).document(gid).update(
            {'members': _fx.ArrayUnion([email]), 'join_requests': _fx.ArrayRemove([email])})
        log_action(gid, 'join', email)
        return jsonify({'success': True, 'is_member': True, 'is_admin': False, 'status': 'member'})
    elif action == 'cancel-request':
        if email not in asks:
            return jsonify({'success': False, 'error': 'You have no open ask to join this group.'}), 400
        _db().collection(GROUPS_COLLECTION).document(gid).update({'join_requests': _fx.ArrayRemove([email])})
        log_action(gid, 'join_request_withdrawn', email)
        return jsonify({'success': True, 'is_member': False, 'is_admin': False, 'status': 'none'})
    elif action == 'leave':
        if email not in members and email not in admins:
            # D78-1042: leaving a group you are not in is refused, and the
            # group log only ever records a person who really left.
            return jsonify({'success': False, 'error': 'You are not in this group.', 'is_member': False, 'is_admin': False, 'status': 'requested' if email in asks else 'none'}), 409
        if email in admins and len(admins) == 1:
            return jsonify({'success': False, 'error': 'You are the only admin. Hand the group to someone else first.'}), 409
        _db().collection(GROUPS_COLLECTION).document(gid).update(
            {'members': _fx.ArrayRemove([email]), 'admins': _fx.ArrayRemove([email]),
             'join_requests': _fx.ArrayRemove([email])})
        log_action(gid, 'leave', email)
        return jsonify({'success': True, 'is_member': False, 'is_admin': False, 'status': 'none'})
    # D78-125: the product never says a field
    # name at a person. Only our own buttons reach this line, so the reader
    # gets the human sentence and the detail goes to the log.
    _log(f'[GROUPS] membership action not understood: {action!r} on {gid}')
    return jsonify({'success': False, 'error': 'That did not save. Try again.'}), 400


@groups_bp.route('/api/groups/<gid>/join-request', methods=['POST'])
def decide_join_request(gid):
    """D78-014: {email, approve: bool} - a club's admin answers an ask to
    join. Approving writes the membership, declining clears the ask, and the
    person who asked is told either way. Both outcomes land on the group log."""
    if not _db():
        return _no_db()
    me = _email()
    g = _load_group(gid)
    if not g or g.get('status') != 'active':
        return jsonify({'success': False, 'error': 'That group is not here any more.'}), 404
    if g.get('kind') == 'department':
        return jsonify({'success': False, 'error': 'Department membership follows the roster.'}), 400
    eg = enrich(g, _employees(), me)
    if not (me in eg['admins'] or is_true_admin()):   # D78-010: never the bare leader hat
        return jsonify({'success': False, 'error': 'Only a group admin can do that.'}), 403
    data = request.get_json(silent=True) or {}
    target = clean_str(data.get('email'), 200).lower()   # D78-152
    if target not in [a for a in (g.get('join_requests') or []) if isinstance(a, str)]:
        return jsonify({'success': False, 'error': 'They have no open ask to join this group.'}), 404
    if target in eg['members']:
        # D78-1935: an ask from someone already inside is stale. Approving it
        # used to answer success, log a second admission and welcome a
        # member; now it is refused before anything is written.
        return jsonify({'success': False, 'error': 'They are already in this group.'}), 409
    approve = data.get('approve')
    if not isinstance(approve, bool):
        # D78-1940: only a real yes or no decides; a list or a word never
        # reads as a yes.
        return jsonify({'success': False, 'error': 'That did not save. Try again.'}), 400
    if approve:
        _db().collection(GROUPS_COLLECTION).document(gid).update(
            {'members': _fx.ArrayUnion([target]), 'join_requests': _fx.ArrayRemove([target])})
        log_action(gid, 'join_approved', target)
    else:
        _db().collection(GROUPS_COLLECTION).document(gid).update({'join_requests': _fx.ArrayRemove([target])})
        log_action(gid, 'join_declined', target)
    notify = _deps.get('notify')
    if notify:
        if approve:
            notify(target, 'group', f'You are in {g.get("name")} now. Welcome.', None, link='view:groups', group_id=gid)
        else:
            notify(target, 'group', f'Your ask to join {g.get("name")} was not taken up by its admins.', None, group_id=gid)
    return jsonify({'success': True, 'approved': approve})


@groups_bp.route('/api/groups/<gid>/admins', methods=['POST'])
def change_admins(gid):
    """{email, action: 'add'|'remove'}. Group admins and platform admins.
    Department groups: removing is platform-admin only (D4-07, D4-42) and is
    remembered in removed_admins; adding re-enables."""
    if not _db():
        return _no_db()
    me = _email()
    g = _load_group(gid)
    if not g or g.get('status') != 'active':
        return jsonify({'success': False, 'error': 'That group is not here any more.'}), 404
    employees = _employees()
    eg = enrich(g, employees, me)
    data = request.get_json(silent=True) or {}
    target = clean_str(data.get('email'), 200).lower()   # D78-152
    action = data.get('action')
    if not target or action not in ('add', 'remove'):
        # D78-125: people-language on the page,
        # the wire detail in the log.
        _log(f'[GROUPS] member change not understood: {action!r} for {target!r} on {gid}')
        return jsonify({'success': False, 'error': 'That did not save. Try again.'}), 400
    # D78-010: the title-leader hat opens nothing here. A group's own admins
    # act on their own group; true admins (editors and explicit grants)
    # moderate any of them.
    moderate = is_true_admin()
    if not (moderate or me in eg['admins']):
        return jsonify({'success': False, 'error': 'Only a group admin can do that.'}), 403
    roster = {(e.get('email') or '').lower() for e in employees}
    if g.get('kind') == 'department':
        if not moderate:
            return jsonify({'success': False, 'error': 'Department group admins are set by platform admins.'}), 403
        removed = [r for r in (g.get('removed_admins') or []) if isinstance(r, str)]
        if action == 'remove':
            if target not in eg['admins']:
                # D78-013: a no-op that answers success is a bug, and the
                # phantom row it left on the group log is worse.
                return jsonify({'success': False, 'error': 'They are not an admin of this group.'}), 400
            _db().collection(GROUPS_COLLECTION).document(gid).update({'removed_admins': _fx.ArrayUnion([target])})
        if action == 'add':
            # D78-011 / D78-013: a department's admins are DERIVED (its
            # leaders on the roster, minus removed_admins), so 'add' can only
            # re-enable a leader who was removed. Anything else is refused in
            # plain words rather than answered with a success that changes
            # nothing, notifies the person and logs an appointment.
            dept = g.get('department') or g.get('name')
            restores = (target in removed and is_leader(target, employees)
                        and target in _dept_members(dept, employees))
            if not restores:
                if target in eg['admins']:
                    return jsonify({'success': False, 'error': 'They are already an admin of this group.'}), 409
                if target not in roster:
                    return jsonify({'success': False, 'error': 'Pick the person from the roster.'}), 400
                t_name = next((e.get('name') for e in employees if (e.get('email') or '').lower() == target), target)
                return jsonify({'success': False, 'error': f'Department admins are its leaders. {t_name} is not one. Change their title from the Administration desk, or add them to a custom group instead.'}), 400
            _db().collection(GROUPS_COLLECTION).document(gid).update({'removed_admins': _fx.ArrayRemove([target])})
    else:
        admins = [a for a in (g.get('admins') or []) if isinstance(a, str)]
        if action == 'add':
            if target in admins:
                # D78-011: no success, and no notification, for a change
                # that does not happen.
                return jsonify({'success': False, 'error': 'They are already an admin of this group.'}), 409
            if target not in roster:
                # Same roster wall as add_member (D30-R3): a typo never
                # becomes a counted admin.
                return jsonify({'success': False, 'error': 'Pick the person from the roster.'}), 400
            if target not in {(m or '').lower() for m in (g.get('members') or []) if isinstance(m, str)}:
                # D46 QA catch: an admin is always a member FIRST. A
                # non-member admin breaks every downstream assumption
                # (they cannot even post there, D42) and opens a takeover
                # chain: seat an outsider, the outsider removes you.
                return jsonify({'success': False, 'error': 'They need to be a member first. Add them to the group, then hand them admin.'}), 400
            _db().collection(GROUPS_COLLECTION).document(gid).update({'admins': _fx.ArrayUnion([target])})
        if action == 'remove':
            if target not in admins:
                return jsonify({'success': False, 'error': 'They are not an admin of this group.'}), 400   # D78-013: never a silent no-op
            if len(admins) <= 1:
                return jsonify({'success': False, 'error': 'A group needs at least one admin. Add another first.'}), 409
            # D78-1932: taking the admin power away is a power change, never
            # an ejection ("They stay a member." on the confirm). A requester
            # and the co-admins a request named sit in `admins` alone, and
            # membership is read as members plus admins (enrich), so removing
            # them from `admins` alone threw them out of the club. The same
            # write seats them in `members`.
            _db().collection(GROUPS_COLLECTION).document(gid).update(
                {'admins': _fx.ArrayRemove([target]), 'members': _fx.ArrayUnion([target])})
    log_action(gid, 'admin_' + action, target)
    notify = _deps.get('notify')
    if notify and action == 'add':
        notify(target, 'group', f'You are now an admin of {g.get("name")}.', None, link='view:groups', group_id=gid)   # D78-1045: the same door as every seat notice
    return jsonify({'success': True})


def _media_url_ok(u):
    # D78-385: one home for the rule (backend/common.media_url_ok), so the
    # group door, the event door and the reminder door can never drift.
    return media_url_ok(u)


def _cover_place(rec):
    """RC-A4: where a group's or an event's cover sits, 50 (centred) until its owner places it."""
    v = rec.get('cover_focus')
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 100 else 50


# SEC-3 (O154): the refusal names only who may: the group's own admins (a
# true admin, an editor, is never refused here). It used to say "or platform
# admins", and every title-leader is a platform admin who is refused (rule 36).
GROUP_SETTINGS_REFUSAL = "Only this group's admins can change its settings."


@groups_bp.route('/api/groups/<gid>/settings', methods=['POST'])
def group_settings(gid):
    """D38 (required): group identity - {name?, description?, photo_url?,
    cover_url?, cover_focus?}. The group's own admins and true admins (rule
    36; never the title-leader hat, D78-010 and the D42 requirement, upheld
    for SEC-3 (O154): code and sentence now agree); renaming is for CUSTOM
    groups only (departments are named by the org). The standing rule: a
    rename updates every footprint in the same breath - the group chat's
    name, the request ticket's topic, and the notifications that spoke the
    old name. RC-A4 (2.4): cover_focus_for names the picture a cover_focus was
    set on; when it is no longer the cover the request answers 409."""
    if not _db():
        return _no_db()
    me = _email()
    g = _load_group(gid)
    if not g or g.get('status') != 'active':
        return jsonify({'success': False, 'error': 'That group is not here any more.'}), 404
    eg = enrich(g, _employees(), me)
    # D78-010: this group's own admins, or a true admin moderating - never
    # the title-leader hat, which is not a power over somebody else's club.
    if not (is_true_admin() or me in eg['admins']):
        return jsonify({'success': False, 'error': GROUP_SETTINGS_REFUSAL}), 403
    data = request.get_json(silent=True) or {}
    # D78-2107: a new name or description meets the house rules first.
    _rules = house_rules_refusal([('name', data.get('name')), ('description', data.get('description'))])
    if _rules:
        return jsonify({'success': False, 'error': _rules}), 400
    patch = {}
    old_name = g.get('name') or ''
    new_name = ''
    if isinstance(data.get('name'), str) and data.get('name').strip():
        if g.get('kind') == 'department':
            return jsonify({'success': False, 'error': 'Department groups are named by the org chart.'}), 400
        new_name = clean_str(data.get('name'), 100000)
        # D78-1108: the rename shares the request's limit (it used to allow
        # 80, and cut silently past that). A club whose stored name is
        # already longer can still save that same name untouched.
        if new_name != old_name and len(new_name) > GROUP_NAME_MAX:
            return jsonify({'success': False, 'error': f'Group names are {GROUP_NAME_MAX} characters or fewer.'}), 400
        if new_name and new_name != old_name:
            # D78-016: the document id is frozen at creation, so uniqueness
            # follows the NAME - no other active or pending group may wear it.
            ns = slug(new_name)
            for snap in _db().collection(GROUPS_COLLECTION).stream():
                if snap.id == gid:
                    continue
                other = snap.to_dict() or {}
                if other.get('status') in ('active', 'requested') and slug(other.get('name')) == ns:
                    return jsonify({'success': False, 'error': 'Another group already goes by that name.'}), 409
            patch['name'] = new_name
    if 'description' in data and isinstance(data.get('description'), str):
        if len(clean_str(data.get('description'), 100000)) > GROUP_DESC_MAX:   # D78-1108
            return jsonify({'success': False, 'error': f'Keep the description to {GROUP_DESC_MAX} characters.'}), 400
        # D78-1042: a field that already reads this way is not a change, so
        # it neither writes nor leaves a row on the group log.
        if clean_str(data.get('description'), GROUP_DESC_MAX) != (g.get('description') or ''):
            patch['description'] = clean_str(data.get('description'), GROUP_DESC_MAX)
    if data.get('join_policy') in ('open', 'request') and g.get('kind') != 'department':
        # D78-014: the club's door is editable under Manage.
        if data['join_policy'] != (g.get('join_policy') if g.get('join_policy') in ('open', 'request') else 'request'):
            patch['join_policy'] = data['join_policy']
    for key in ('photo_url', 'cover_url'):
        if key in data:
            u = data.get(key)
            if u in ('', None):
                if g.get(key):   # D78-1042: clearing art that is not there changes nothing
                    patch[key] = None
            elif _media_url_ok(u):
                if u.strip() != (g.get(key) or ''):   # D78-1042
                    patch[key] = u.strip()
            else:
                return jsonify({'success': False, 'error': 'That image did not come through an upload here. Upload it again.'}), 400
    # RC-A4 (requirements of 2026-10-16, 2.4): the cover is a band a photograph fits, so its
    # owner places the picture in it, as a person places their profile cover (0 its top, 100 its foot). A different
    # cover starts centred (the last picture's place is not its own); a request naming both keeps the place it names.
    if 'cover_url' in patch:
        patch['cover_focus'] = 50
    if 'cover_focus' in data:
        focus = clean_cover_focus(data.get('cover_focus'))
        if focus is None:
            return jsonify({'success': False, 'error': COVER_FOCUS_REFUSAL}), 400
        named = data.get('cover_focus_for')
        if 'cover_url' not in patch and isinstance(named, str) and named.strip() != (g.get('cover_url') or ''):
            return jsonify({'success': False, 'error': COVER_CHANGED_REFUSAL}), 409
        if not patch.get('cover_url', g.get('cover_url')):
            return jsonify({'success': False, 'error': 'This group has no cover photo to place.'}), 400
        if 'cover_url' in patch or focus != _cover_place(g):
            patch['cover_focus'] = focus
    if not patch:
        return jsonify({'success': False, 'error': 'Nothing has changed.'}), 400
    # D84 FC-1 (the D84-B1 security review, F11): a new photo or cover waits for its setter's answer to Photos of you
    from backend import faces as _faces_mod
    _fw = _faces_mod.wall(me, [patch[k] for k in ('photo_url', 'cover_url') if patch.get(k)])
    if _fw:
        return _fw
    _db().collection(GROUPS_COLLECTION).document(gid).update(patch)
    if patch.get('name'):
        # Rename propagation (Required 2026-09-05): every
        # footprint of the old name updates NOW.
        chats = _db().collection('chats')
        for tid in ('gchat__' + gid, 'gticket__' + gid):
            snap = chats.document(tid).get()
            if snap.exists:
                t = snap.to_dict() or {}
                tp = {}
                if t.get('name') and old_name and old_name in t['name']:
                    tp['name'] = t['name'].replace(old_name, new_name)
                elif tid.startswith('gchat__'):
                    tp['name'] = new_name
                if t.get('topic') and old_name and old_name in t['topic']:
                    tp['topic'] = t['topic'].replace(old_name, new_name)
                if tp:
                    chats.document(tid).set(tp, merge=True)
        if old_name:
            for nsnap in _db().collection('notifications').stream():
                n = nsnap.to_dict() or {}
                linked = n.get('group_id') == gid or (n.get('thread') or '').endswith('__' + gid)
                if linked and old_name in (n.get('text') or ''):
                    nsnap.reference.update({'text': n['text'].replace(old_name, new_name)})
                    _live_people([n.get('user_email') or ''], 'notif')   # D79-04, D78-2421: the reworded row moves its owner's bell (RW2-10)
        log_action(gid, 'group_renamed', new_name, f'was "{old_name}"')
    if 'photo_url' in patch or 'cover_url' in patch or 'cover_focus' in patch:
        # D78-1109: the row's actor is already `by`; writing the actor again
        # as the target made History read 'changed the picture <their own
        # address>'. The target is left empty and the note says what changed.
        log_action(gid, 'group_art_changed', '', ' and '.join((['photo'] if 'photo_url' in patch else []) + (['cover'] if 'cover_url' in patch else (['cover position'] if 'cover_focus' in patch else []))))
    if 'description' in patch and not patch.get('name'):
        log_action(gid, 'group_described', '', patch['description'][:120])
    if 'join_policy' in patch:
        # D78-014: the door change is on the record like every other admin act.
        log_action(gid, 'join_policy_changed', patch['join_policy'])
    return jsonify({'success': True, 'group': dict(_load_group(gid) or {}, id=gid)})


@groups_bp.route('/api/groups/<gid>/remove-member', methods=['POST'])
def remove_member(gid):
    """Custom groups: group admins remove a member. Department groups:
    platform admins only (department admins must ask them, D4-42)."""
    if not _db():
        return _no_db()
    me = _email()
    g = _load_group(gid)
    if not g or g.get('status') != 'active':
        return jsonify({'success': False, 'error': 'That group is not here any more.'}), 404
    target = clean_str((request.get_json(silent=True) or {}).get('email'), 200).lower()   # D78-152
    if g.get('kind') == 'department':
        return jsonify({'success': False, 'error': 'Department membership follows the roster. Ask a platform admin to change the person\'s department.'}), 400
    eg = enrich(g, _employees(), me)
    # D78-010: this group's own admins, or a true admin - never the leader hat.
    if not (is_true_admin() or me in eg['admins']):
        return jsonify({'success': False, 'error': 'Only a group admin can do that.'}), 403
    if target not in eg['members']:
        return jsonify({'success': False, 'error': 'They are not a member of this group.'}), 400   # D78-013 class: no silent no-op
    admins_after = [a for a in (g.get('admins') or []) if isinstance(a, str) and a != target]
    if not admins_after:
        return jsonify({'success': False, 'error': 'A group needs at least one admin.'}), 409
    _db().collection(GROUPS_COLLECTION).document(gid).update(
        {'members': _fx.ArrayRemove([target]), 'admins': _fx.ArrayRemove([target])})
    # D78-2104: the group's chat follows this roster by itself. Its shell
    # document's stored `participants` is a snapshot nobody reads for
    # membership; feed._gchat_members is the one reader, so nothing is
    # written there.
    log_action(gid, 'member_removed', target)
    return jsonify({'success': True})


@groups_bp.route('/api/groups/<gid>/add-member', methods=['POST'])
def add_member(gid):
    """Custom groups: group admins (or platform admins) add a member
    directly from Manage (D7-18). Department membership follows the roster."""
    if not _db():
        return _no_db()
    me = _email()
    g = _load_group(gid)
    if not g or g.get('status') != 'active':
        return jsonify({'success': False, 'error': 'That group is not here any more.'}), 404
    if g.get('kind') == 'department':
        return jsonify({'success': False, 'error': 'Department membership follows the roster.'}), 400
    target = clean_str((request.get_json(silent=True) or {}).get('email'), 200).lower()   # D78-1936: a list or a number is refused, never a 500
    if not target or target not in {(e.get('email') or '').lower() for e in _employees()}:
        return jsonify({'success': False, 'error': 'Pick the person from the roster.'}), 400
    eg = enrich(g, _employees(), me)
    # D78-010: this group's own admins, or a true admin - never the leader hat.
    if not (is_true_admin() or me in eg['admins']):
        return jsonify({'success': False, 'error': 'Only a group admin can do that.'}), 403
    if target == me and me not in eg['admins']:
        # D78-010: a moderation hat never turns itself into a membership.
        # Nobody writes THEMSELVES into a club through the admin door.
        return jsonify({'success': False, 'error': 'You cannot add yourself to a group. Ask its admins to let you in.'}), 403
    # D78-1934: membership is members plus admins (enrich), as suggest_member
    # and remove_member already read it. The raw `members` list let an admin
    # seated only in `admins` pass as a stranger: a 200, a 'member_added' row
    # and a "You were added" notice for someone already running the club.
    if target in eg['members']:
        return jsonify({'success': False, 'error': 'Already a member.'}), 409
    _db().collection(GROUPS_COLLECTION).document(gid).update(
        {'members': _fx.ArrayUnion([target]), 'join_requests': _fx.ArrayRemove([target])})   # D78-014: adding settles any open ask
    log_action(gid, 'member_added', target)
    notify = _deps.get('notify')
    if notify:
        notify(target, 'group', f'You were added to {g.get("name")}.', None, link='view:groups', group_id=gid)
    return jsonify({'success': True})


@groups_bp.route('/api/groups/<gid>/suggest-member', methods=['POST'])
def suggest_member(gid):
    """Custom groups: any MEMBER asks the admins to add someone (D7-18).
    Admins are notified and the ask is on the group log."""
    if not _db():
        return _no_db()
    me = _email()
    g = _load_group(gid)
    if not g or g.get('status') != 'active':
        return jsonify({'success': False, 'error': 'That group is not here any more.'}), 404
    if g.get('kind') == 'department':
        return jsonify({'success': False, 'error': 'Department membership follows the roster.'}), 400
    target = clean_str((request.get_json(silent=True) or {}).get('email'), 200).lower()   # D78-1936
    if not target or target not in {(e.get('email') or '').lower() for e in _employees()}:
        return jsonify({'success': False, 'error': 'Pick the person from the roster.'}), 400
    eg = enrich(g, _employees(), me)
    if me not in eg['members']:
        return jsonify({'success': False, 'error': 'Only members of this group can suggest someone.'}), 403
    if target in eg['members']:
        return jsonify({'success': False, 'error': 'Already a member.'}), 409
    my_name = next((e.get('name') for e in _employees() if (e.get('email') or '').lower() == me), me)
    t_name = next((e.get('name') for e in _employees() if (e.get('email') or '').lower() == target), target)
    log_action(gid, 'member_suggested', target, f'asked by {my_name}')
    notify = _deps.get('notify')
    if notify:
        for adm in eg['admins']:
            notify(adm, 'group', f'{my_name} asks to add {t_name} to {g.get("name")}. Add them from Manage if you agree.', None, link='groupmanage:' + gid, group_id=gid)   # D78-1045: lands in Manage
    return jsonify({'success': True})


@groups_bp.route('/api/groups/<gid>/log', methods=['GET'])
def group_log(gid):
    """Moderation and admin history of a group. D78-010: its own admins and
    true admins (editors, explicit grants) - a title-leader who is not in the
    group reads nothing here, because is_admin no longer carries that hat."""
    if not _db():
        return _no_db()
    g = _load_group(gid)
    if not g:
        return jsonify({'success': False, 'error': 'That group is not here any more.'}), 404
    eg = enrich(g, _employees(), _email())
    if not eg['is_admin']:
        return jsonify({'success': False, 'error': 'Only this group\'s admins can read its history.'}), 403
    items = []
    for snap in _db().collection(GROUP_LOG_COLLECTION).where('group_id', '==', gid).stream():
        d = snap.to_dict() or {}
        d['id'] = snap.id
        items.append(d)
    items.sort(key=lambda x: x.get('at', ''), reverse=True)
    return jsonify({'success': True, 'log': items[:200]})
