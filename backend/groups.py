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

from flask import Blueprint, jsonify, request

from backend.common import clean_str

groups_bp = Blueprint('groups', __name__)

_deps = {}   # firestore_client, get_current_user, is_editor, list_employees, now_iso, safe_print, notify

GROUPS_COLLECTION = 'groups'
GROUP_LOG_COLLECTION = 'group_log'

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
# Groups page header - Dove: no repeated boilerplate on every card).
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
    """Same inference as the frontend: explicit departments win, titles fill in."""
    explicit = emp.get('departments') if isinstance(emp.get('departments'), list) else []
    if not explicit and emp.get('department'):
        explicit = [emp.get('department')]
    known = [d for d in explicit if isinstance(d, str) and d.strip()]
    text = (emp.get('title') or '') + ' ' + ' '.join(known)
    out = [name for name, rx in DEPT_RULES if rx.search(text)]
    for d in known:
        canon = None
        for name, rx in DEPT_RULES:
            if rx.search(d):
                canon = name
        if not canon and d not in out:
            out.append(d)
    return out or ['Administrative']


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
    Group admins are NOT platform admins - group powers only (Dove)."""
    user = user if user is not None else _user()
    email = (user.get('email') or '').lower()
    if _deps['is_editor'](user):
        return True
    me = next((e for e in _employees() if (e.get('email') or '').lower() == email), None)
    if me and me.get('platform_admin_override') is not None:
        return bool(me.get('platform_admin_override'))
    return is_leader(email)


def is_true_admin(user=None):
    """Editors and explicit platform_admin_override grants ONLY - leaders do
    not qualify. Approval powers (e.g. onboarding decisions) hang on this, so
    a leader can request but never approve their own request (Dove)."""
    user = user if user is not None else _user()
    email = (user.get('email') or '').lower()
    if _deps['is_editor'](user):
        return True
    me = next((e for e in _employees() if (e.get('email') or '').lower() == email), None)
    return bool(me and me.get('platform_admin_override'))


# ---------------------------------------------------------------- platform ----
PLATFORM_SETTINGS = 'platform_settings'


def platform_settings():
    if not _db():
        return {}
    snap = _db().collection(PLATFORM_SETTINGS).document('main').get()
    return (snap.to_dict() or {}) if snap.exists else {}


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
                    'is_platform_admin': is_platform_admin()})


@groups_bp.route('/api/admin/platform', methods=['POST'])
def set_platform_settings():
    """Platform admins: {dept_chats_enabled}. Switching department chats off
    freezes them (no new messages) - history is never deleted (Dove)."""
    if not _db():
        return _no_db()
    if not is_platform_admin():
        return jsonify({'success': False, 'error': 'Platform admin access required'}), 403
    data = request.get_json(silent=True) or {}
    patch = {}
    if 'dept_chats_enabled' in data:
        patch['dept_chats_enabled'] = bool(data['dept_chats_enabled'])
    if 'dept_chats_off' in data and isinstance(data['dept_chats_off'], list):
        patch['dept_chats_off'] = [str(x)[:60] for x in data['dept_chats_off'] if isinstance(x, str) and x.startswith('dept-')][:50]
    if not patch:
        return jsonify({'success': False, 'error': 'Nothing to change'}), 400
    _db().collection(PLATFORM_SETTINGS).document('main').set(patch, merge=True)
    log_action('platform', 'settings_changed', '', str(patch))
    return jsonify({'success': True})


@groups_bp.route('/api/admin/audit', methods=['GET'])
def audit_trail():
    """The investigation page's data (D6-41): every recorded action, newest
    first. Platform admins see everything; group admins only their groups'
    entries (D6-42). Filters: ?q= (text), ?action=, ?group=."""
    if not _db():
        return _no_db()
    email = _email()
    employees = _employees()
    platform = is_platform_admin()
    my_admin = []
    if not platform:
        for snap in _db().collection(GROUPS_COLLECTION).stream():
            g = snap.to_dict() or {}
            if g.get('status') != 'active':
                continue
            g['id'] = snap.id
            if email in (enrich(g, employees, email).get('admins') or []):
                my_admin.append(snap.id)
        if not my_admin:
            return jsonify({'success': False, 'error': 'Admin access required'}), 403
    q = (request.args.get('q') or '').strip().lower()
    action_f = (request.args.get('action') or '').strip().lower()
    group_f = (request.args.get('group') or '').strip().lower()
    actor_f = (request.args.get('actor') or '').strip().lower()
    from_f = (request.args.get('from') or '').strip()      # YYYY-MM-DD
    to_f = (request.args.get('to') or '').strip()
    out = []
    counts = {}
    for snap in _db().collection(GROUP_LOG_COLLECTION).stream():
        d = snap.to_dict() or {}
        gid = d.get('group_id') or ''
        if not platform and gid not in my_admin:
            continue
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
        if q and q not in (' '.join(str(d.get(k) or '') for k in ('by', 'by_name', 'action', 'target', 'note', 'group_id'))).lower():
            continue
        d['id'] = snap.id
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
        return jsonify({'success': False, 'error': 'Platform admin access required'}), 403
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
    if not is_platform_admin():
        return jsonify({'success': False, 'error': 'Platform admin access required'}), 403
    data = request.get_json(silent=True) or {}
    target = (data.get('email') or '').strip().lower()
    role = data.get('role')
    emp = next((e for e in _employees() if (e.get('email') or '').lower() == target), None)
    if not emp:
        return jsonify({'success': False, 'error': 'No one on the roster has that email'}), 404
    if role not in ('platform_admin', 'leader'):
        return jsonify({'success': False, 'error': "role must be 'platform_admin' or 'leader'"}), 400
    field = 'platform_admin_override' if role == 'platform_admin' else 'leader_override'
    value = data.get('on')
    if value is not None:
        value = bool(value)
    emp = dict(emp)
    emp[field] = value
    if not _deps['upsert_employee'](target, emp):
        return jsonify({'success': False, 'error': 'The roster write failed'}), 500
    log_action('platform', 'role_' + role + ('_granted' if value else ('_cleared' if value is None else '_removed')), target)
    notify = _deps.get('notify')
    if notify and value:
        notify(target, 'group', 'You now have ' + ('platform admin' if role == 'platform_admin' else 'leader') + ' powers on The BriteSide.', None)
    return jsonify({'success': True})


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
    g['is_admin'] = viewer in g['admins'] or is_platform_admin()
    g['is_group_admin'] = viewer in g['admins']
    g.pop('removed_admins', None)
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
    return gid in groups_for(email) or is_platform_admin()


def log_action(gid, action, target='', note=''):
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
            'by_role': role, 'target': target, 'note': clean_str(note, 300), 'at': _now(),
        })
    except Exception as e:
        _log(f'[GROUPS] log failed (non-fatal): {e}')


def _no_db():
    return jsonify({'success': False, 'error': 'Groups are temporarily unavailable'}), 503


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
        return jsonify({'success': True, 'groups': out, 'pending': pending,
                        'mine': [g['id'] for g in out if g['is_member']],
                        'is_platform_admin': is_platform_admin()})
    except Exception as e:
        _log(f'[GROUPS] list error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@groups_bp.route('/api/groups/<gid>', methods=['GET'])
def get_group(gid):
    if not _db():
        return _no_db()
    g = _load_group(gid)
    if not g or g.get('status') != 'active':
        return jsonify({'success': False, 'error': 'Group not found'}), 404
    employees = _employees()
    g = enrich(g, employees, _email())
    by_email = {(e.get('email') or '').lower(): e for e in employees}
    g['people'] = [{'email': em, 'name': by_email.get(em, {}).get('name') or em, 'title': by_email.get(em, {}).get('title') or '',
                    'photo_url': by_email.get(em, {}).get('photo_url') or '', 'is_admin': em in g['admins']} for em in g['members']]
    return jsonify({'success': True, 'group': g})


@groups_bp.route('/api/groups/request', methods=['POST'])
def request_group():
    """Anyone asks for a custom group: {name, description, co_admins: [emails]}.
    Kept simple on purpose (D4-38). Platform admins are notified."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Not signed in'}), 401
    data = request.get_json(silent=True) or {}
    name = clean_str(data.get('name'), 60)
    if len(name) < 3:
        return jsonify({'success': False, 'error': 'Give the group a name (3 characters or more)'}), 400
    gid = 'g-' + slug(name)
    if not slug(name):
        return jsonify({'success': False, 'error': 'Use letters or numbers in the name'}), 400
    if _load_group(gid):
        return jsonify({'success': False, 'error': 'A group with that name already exists'}), 409
    roster = set((e.get('email') or '').lower() for e in _employees())
    co = [c.strip().lower() for c in (data.get('co_admins') or []) if isinstance(c, str) and c.strip().lower() in roster][:10]
    members = [m.strip().lower() for m in (data.get('members') or []) if isinstance(m, str) and m.strip().lower() in roster][:200]
    doc = {
        'name': name, 'kind': 'custom', 'department': '', 'description': clean_str(data.get('description'), 400),
        'admins': [email] + [c for c in co if c != email], 'members': [m for m in members if m != email], 'removed_admins': [],
        'requested_by': email, 'requested_by_name': _user().get('name') or email, 'created_at': _now(),
        'status': 'requested',
    }
    try:
        _db().collection(GROUPS_COLLECTION).document(gid).set(doc)
        log_action(gid, 'requested', name)
        notify = _deps.get('notify')
        if notify:
            for ed in _deps.get('admin_emails', lambda: [])():
                notify(ed, 'group', f'{doc["requested_by_name"]} asked for a new group: {name}', None)
        return jsonify({'success': True, 'id': gid, 'status': 'requested'})
    except Exception as e:
        _log(f'[GROUPS] request error: {e}')
        return jsonify({'success': False, 'error': 'Something went wrong on our side. The team has the details.'}), 500


@groups_bp.route('/api/groups/<gid>/decision', methods=['POST'])
def decide_group(gid):
    """Platform admins approve or decline a request: {approve: bool, note}."""
    if not _db():
        return _no_db()
    if not is_platform_admin():
        return jsonify({'success': False, 'error': 'Admin access required'}), 403
    g = _load_group(gid)
    if not g or g.get('status') != 'requested':
        return jsonify({'success': False, 'error': 'No pending request'}), 404
    data = request.get_json(silent=True) or {}
    approve = bool(data.get('approve'))
    _db().collection(GROUPS_COLLECTION).document(gid).update({'status': 'active' if approve else 'declined', 'decided_by': _email(), 'decided_at': _now()})
    log_action(gid, 'approved' if approve else 'declined', g.get('name'), data.get('note'))
    notify = _deps.get('notify')
    if notify and g.get('requested_by'):
        notify(g['requested_by'], 'group', ('Your group "%s" is approved. You are its admin.' % g.get('name')) if approve
               else ('Your group request "%s" was not approved. %s' % (g.get('name'), clean_str(data.get('note'), 200))).strip(), None)
    return jsonify({'success': True, 'status': 'active' if approve else 'declined'})


@groups_bp.route('/api/groups/<gid>/ticket', methods=['POST'])
def group_request_ticket(gid):
    """{message}: opens (or continues) the two-way conversation about a group
    request - platform admins use it to talk before declining, the requestor
    uses it to appeal a decline. It is a real Messages thread, filed in the
    Team desk, and everything stays on record."""
    if not _db():
        return _no_db()
    email = _email()
    g = _load_group(gid)
    if not g or g.get('kind') != 'custom' or g.get('status') not in ('requested', 'declined'):
        return jsonify({'success': False, 'error': 'No open request with that name'}), 404
    if email != (g.get('requested_by') or '') and not is_platform_admin():
        return jsonify({'success': False, 'error': 'Only the requestor and platform admins can join this ticket'}), 403
    message = clean_str((request.get_json(silent=True) or {}).get('message'), 600)
    if len(message) < 3:
        return jsonify({'success': False, 'error': 'Write a short message first'}), 400
    admins = list(_deps.get('admin_emails', lambda: [])())
    tid = 'gticket__' + gid
    chats = _db().collection('chats')
    doc = chats.document(tid)
    existed = doc.get().exists
    doc.set({
        'participants': sorted(set([g.get('requested_by')] + admins)),
        'topic': 'Group request: ' + (g.get('name') or gid),
        'kind': 'ticket', 'group_id': gid,
        'updated_at': _now(), 'last_body': message[:120], 'last_from': email,
    }, merge=True)
    chats.document(tid).collection('messages').add({
        'from': email, 'from_name': _user().get('name') or email,
        'body': message, 'created_at': _now(),
    })
    log_action(gid, 'ticket_message', g.get('name'), message[:120])
    notify = _deps.get('notify')
    sender = _user().get('name') or email
    if notify:
        targets = admins if email == g.get('requested_by') else [g.get('requested_by')]
        for t in targets:
            if t and t != email:
                notify(t, 'message', f'{sender} on the "{g.get("name")}" group request: {message[:80]}', thread=tid)
    return jsonify({'success': True, 'thread': tid, 'existing': existed})


@groups_bp.route('/api/groups/<gid>/membership', methods=['POST'])
def membership(gid):
    """{action: 'join'|'leave'} on a custom group. Department groups are
    derived from the roster: 400. The last admin must hand off first."""
    if not _db():
        return _no_db()
    email = _email()
    g = _load_group(gid)
    if not g or g.get('status') != 'active':
        return jsonify({'success': False, 'error': 'Group not found'}), 404
    if g.get('kind') == 'department':
        return jsonify({'success': False, 'error': 'Department groups follow the roster; ask a platform admin to change someone\'s department'}), 400
    action = (request.get_json(silent=True) or {}).get('action')
    members = [m for m in (g.get('members') or []) if isinstance(m, str)]
    admins = [a for a in (g.get('admins') or []) if isinstance(a, str)]
    if action == 'join':
        if email not in members and email not in admins:
            members.append(email)
    elif action == 'leave':
        if email in admins and len(admins) == 1:
            return jsonify({'success': False, 'error': 'You are the only admin. Hand the group to someone else first.'}), 409
        members = [m for m in members if m != email]
        admins = [a for a in admins if a != email]
    else:
        return jsonify({'success': False, 'error': 'action must be join or leave'}), 400
    _db().collection(GROUPS_COLLECTION).document(gid).update({'members': members, 'admins': admins})
    log_action(gid, action, email)
    return jsonify({'success': True, 'is_member': email in members or email in admins, 'is_admin': email in admins})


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
        return jsonify({'success': False, 'error': 'Group not found'}), 404
    employees = _employees()
    eg = enrich(g, employees, me)
    data = request.get_json(silent=True) or {}
    target = (data.get('email') or '').strip().lower()
    action = data.get('action')
    if not target or action not in ('add', 'remove'):
        return jsonify({'success': False, 'error': 'email and action (add|remove) required'}), 400
    platform = is_platform_admin()
    if not (platform or me in eg['admins']):
        return jsonify({'success': False, 'error': 'Only group admins can do that'}), 403
    if g.get('kind') == 'department':
        if not platform:
            return jsonify({'success': False, 'error': 'Department group admins are set by platform admins'}), 403
        removed = [r for r in (g.get('removed_admins') or []) if isinstance(r, str)]
        if action == 'remove' and target not in removed:
            removed.append(target)
        if action == 'add':
            removed = [r for r in removed if r != target]
        _db().collection(GROUPS_COLLECTION).document(gid).update({'removed_admins': removed})
    else:
        admins = [a for a in (g.get('admins') or []) if isinstance(a, str)]
        if action == 'add' and target not in admins:
            admins.append(target)
        if action == 'remove':
            if len(admins) <= 1 and target in admins:
                return jsonify({'success': False, 'error': 'A group needs at least one admin. Add another first.'}), 409
            admins = [a for a in admins if a != target]
        _db().collection(GROUPS_COLLECTION).document(gid).update({'admins': admins})
    log_action(gid, 'admin_' + action, target)
    notify = _deps.get('notify')
    if notify and action == 'add':
        notify(target, 'group', f'You are now an admin of {g.get("name")}.', None)
    return jsonify({'success': True})


@groups_bp.route('/api/groups/<gid>/remove-member', methods=['POST'])
def remove_member(gid):
    """Custom groups: group admins remove a member. Department groups:
    platform admins only (department admins must ask them, D4-42)."""
    if not _db():
        return _no_db()
    me = _email()
    g = _load_group(gid)
    if not g or g.get('status') != 'active':
        return jsonify({'success': False, 'error': 'Group not found'}), 404
    target = ((request.get_json(silent=True) or {}).get('email') or '').strip().lower()
    if g.get('kind') == 'department':
        return jsonify({'success': False, 'error': 'Department membership follows the roster. Ask a platform admin to change the person\'s department.'}), 400
    eg = enrich(g, _employees(), me)
    if not (is_platform_admin() or me in eg['admins']):
        return jsonify({'success': False, 'error': 'Only group admins can do that'}), 403
    members = [m for m in (g.get('members') or []) if isinstance(m, str) and m != target]
    admins = [a for a in (g.get('admins') or []) if isinstance(a, str) and a != target]
    if not admins:
        return jsonify({'success': False, 'error': 'A group needs at least one admin.'}), 409
    _db().collection(GROUPS_COLLECTION).document(gid).update({'members': members, 'admins': admins})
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
        return jsonify({'success': False, 'error': 'Group not found'}), 404
    if g.get('kind') == 'department':
        return jsonify({'success': False, 'error': 'Department membership follows the roster.'}), 400
    target = ((request.get_json(silent=True) or {}).get('email') or '').strip().lower()
    if not target or target not in {(e.get('email') or '').lower() for e in _employees()}:
        return jsonify({'success': False, 'error': 'Pick the person from the roster.'}), 400
    eg = enrich(g, _employees(), me)
    if not (is_platform_admin() or me in eg['admins']):
        return jsonify({'success': False, 'error': 'Only group admins can do that'}), 403
    members = [m for m in (g.get('members') or []) if isinstance(m, str)]
    if target in members:
        return jsonify({'success': False, 'error': 'Already a member.'}), 409
    members.append(target)
    _db().collection(GROUPS_COLLECTION).document(gid).update({'members': members})
    log_action(gid, 'member_added', target)
    notify = _deps.get('notify')
    if notify:
        notify(target, 'group', f'You were added to {g.get("name")}.', None, link='view:groups')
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
        return jsonify({'success': False, 'error': 'Group not found'}), 404
    if g.get('kind') == 'department':
        return jsonify({'success': False, 'error': 'Department membership follows the roster.'}), 400
    target = ((request.get_json(silent=True) or {}).get('email') or '').strip().lower()
    if not target or target not in {(e.get('email') or '').lower() for e in _employees()}:
        return jsonify({'success': False, 'error': 'Pick the person from the roster.'}), 400
    eg = enrich(g, _employees(), me)
    if me not in eg['members']:
        return jsonify({'success': False, 'error': 'Members only'}), 403
    if target in eg['members']:
        return jsonify({'success': False, 'error': 'Already a member.'}), 409
    my_name = next((e.get('name') for e in _employees() if (e.get('email') or '').lower() == me), me)
    t_name = next((e.get('name') for e in _employees() if (e.get('email') or '').lower() == target), target)
    log_action(gid, 'member_suggested', target, f'asked by {my_name}')
    notify = _deps.get('notify')
    if notify:
        for adm in eg['admins']:
            notify(adm, 'group', f'{my_name} asks to add {t_name} to {g.get("name")}. Add them from Manage if you agree.', None, link='view:groups')
    return jsonify({'success': True})


@groups_bp.route('/api/groups/<gid>/log', methods=['GET'])
def group_log(gid):
    """Moderation and admin history of a group, for its admins and platform admins."""
    if not _db():
        return _no_db()
    g = _load_group(gid)
    if not g:
        return jsonify({'success': False, 'error': 'Group not found'}), 404
    eg = enrich(g, _employees(), _email())
    if not eg['is_admin']:
        return jsonify({'success': False, 'error': 'Admins only'}), 403
    items = []
    for snap in _db().collection(GROUP_LOG_COLLECTION).where('group_id', '==', gid).stream():
        d = snap.to_dict() or {}
        d['id'] = snap.id
        items.append(d)
    items.sort(key=lambda x: x.get('at', ''), reverse=True)
    return jsonify({'success': True, 'log': items[:200]})
