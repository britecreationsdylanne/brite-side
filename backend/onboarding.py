"""New-hire onboarding posts (D4-10).

A leader or admin prepares a welcome in advance: name, work email, title,
department, start date, a custom greeting and a REQUIRED portrait. A platform
admin reviews it; approving it (a) adds the person to the roster if they are
not there yet (this is the trigger to set them up), and (b) schedules the
welcome. On the start date (or immediately if it has passed) the daily seeder
publishes a special `welcome` post, like a birthday card, carrying the
portrait and the greeting.

Collection `onboarding/{auto}`: {name, email, title, department, start_date,
greeting, portrait, requested_by, requested_by_name, created_at, status
('pending'|'approved'|'declined'|'posted'), decided_by, decided_at, note,
post_id}
"""
import re

from flask import Blueprint, jsonify, request

from backend.common import clean_str

onboarding_bp = Blueprint('onboarding', __name__)
_deps = {}   # firestore_client, get_current_user, now_iso, safe_print, groups, notify, get_employee, add_employee, admin_emails

ONBOARDING = 'onboarding'


def _db():
    return _deps.get('firestore_client')


def _user():
    return _deps['get_current_user']() or {}


def _email():
    return (_user().get('email') or '').strip().lower()


def _admin():
    g = _deps.get('groups')
    return bool(g and g.is_platform_admin())


def _true_admin():
    """Deciders: editors + explicit overrides, never mere leaders - a leader
    submits a request and a real admin approves it (Dove's separation)."""
    g = _deps.get('groups')
    return bool(g and g.is_true_admin())


def _no_db():
    return jsonify({'success': False, 'error': 'Onboarding is temporarily unavailable'}), 503


def _portrait_ok(url):
    return bool(url) and (url.startswith('https://storage.googleapis.com/') or url.startswith('/static/') or url.startswith('data:image/'))


@onboarding_bp.route('/api/onboarding', methods=['GET'])
def list_onboarding():
    """Platform admins see everything; others see the ones they requested."""
    if not _db():
        return _no_db()
    me = _email()
    out = []
    for snap in _db().collection(ONBOARDING).stream():
        d = snap.to_dict() or {}
        d['id'] = snap.id
        if _true_admin() or d.get('requested_by') == me:
            out.append(d)
    out.sort(key=lambda x: x.get('start_date', ''))
    return jsonify({'success': True, 'items': out, 'is_admin': _true_admin()})


@onboarding_bp.route('/api/onboarding', methods=['POST'])
def request_onboarding():
    """Leaders and admins: {name, email, title, department, start_date (YYYY-MM-DD), greeting, portrait}."""
    if not _db():
        return _no_db()
    if not _admin():
        return jsonify({'success': False, 'error': 'Leaders and admins prepare onboarding posts'}), 403
    data = request.get_json(silent=True) or {}
    name = clean_str(data.get('name'), 80)
    email = clean_str(data.get('email'), 120).lower()
    start = clean_str(data.get('start_date'), 10)
    start_time = clean_str(data.get('start_time'), 5)
    if start_time and not re.fullmatch(r'\d{2}:\d{2}', start_time):
        return jsonify({'success': False, 'error': 'Posts at must be HH:MM (24h, Chicago time)'}), 400
    portrait = clean_str(data.get('portrait'), 2000)
    if len(name) < 2:
        return jsonify({'success': False, 'error': 'Give the new teammate a name'}), 400
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[a-z]+', email):
        return jsonify({'success': False, 'error': 'A work email is required'}), 400
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', start):
        return jsonify({'success': False, 'error': 'start_date must be YYYY-MM-DD'}), 400
    if not _portrait_ok(portrait):
        return jsonify({'success': False, 'error': 'A portrait photo is required for the welcome post'}), 400
    doc = {
        'name': name, 'email': email, 'title': clean_str(data.get('title'), 120), 'department': clean_str(data.get('department'), 60),
        'start_date': start, 'start_time': start_time, 'greeting': clean_str(data.get('greeting'), 1200), 'portrait': portrait,
        'requested_by': _email(), 'requested_by_name': _user().get('name') or _email(),
        'created_at': _deps['now_iso'](), 'status': 'pending', 'post_id': None,
    }
    _, ref = _db().collection(ONBOARDING).add(doc)
    doc['id'] = ref.id
    notify = _deps.get('notify')
    if notify:
        g = _deps.get('groups')
        for ed in _deps.get('admin_emails', lambda: [])():
            # Only the people who can actually decide are asked to (a leader
            # in this list could not act on the notification).
            if g and not g.is_true_admin({'email': ed}):
                continue
            notify(ed, 'group', f'{doc["requested_by_name"]} prepared a welcome post for {name} (starts {start}). It needs approval.', None)
    return jsonify({'success': True, 'item': doc})


@onboarding_bp.route('/api/onboarding/<oid>/decision', methods=['POST'])
def decide(oid):
    """Platform admins: {approve: bool, note}. Approval adds the person to the
    roster (if absent) and schedules the welcome post."""
    if not _db():
        return _no_db()
    if not _true_admin():
        return jsonify({'success': False, 'error': 'Admin access required'}), 403
    ref = _db().collection(ONBOARDING).document(oid)
    snap = ref.get()
    if not snap.exists:
        return jsonify({'success': False, 'error': 'Not found'}), 404
    d = snap.to_dict() or {}
    if d.get('status') != 'pending':
        return jsonify({'success': False, 'error': 'Already decided'}), 409
    data = request.get_json(silent=True) or {}
    approve = bool(data.get('approve'))
    patch = {'status': 'approved' if approve else 'declined', 'decided_by': _email(), 'decided_at': _deps['now_iso'](), 'note': clean_str(data.get('note'), 300)}
    added = False
    if approve:
        get_emp, add_emp = _deps.get('get_employee'), _deps.get('add_employee')
        if get_emp and add_emp and not get_emp(d['email']):
            add_emp({'name': d['name'], 'email': d['email'], 'title': d.get('title', ''), 'department': d.get('department', ''),
                     'photo_url': d.get('portrait') if not d.get('portrait', '').startswith('data:') else '',
                     'anniversary_month': int(d['start_date'][5:7]), 'anniversary_day': int(d['start_date'][8:10]), 'anniversary_year': int(d['start_date'][:4])})
            added = True
    ref.update(patch)
    g_aud = _deps.get('groups')
    if g_aud:
        g_aud.log_action('platform', 'welcome_' + patch['status'], d.get('name') or oid)
    notify = _deps.get('notify')
    if notify and d.get('requested_by'):
        notify(d['requested_by'], 'group', (f'The welcome post for {d["name"]} is approved and goes out on {d["start_date"]}.' if approve else f'The welcome post for {d["name"]} was not approved. {patch["note"]}').strip(), None)
    if approve:
        publish_due()
    return jsonify({'success': True, 'status': patch['status'], 'added_to_roster': added})


def publish_due():
    """Called by the seeder: publish every approved welcome whose start date
    has arrived. Returns how many were posted."""
    if not _db():
        return 0
    now = _deps['now_iso']()
    today, now_hm = now[:10], now[11:16]
    n = 0
    for snap in _db().collection(ONBOARDING).where('status', '==', 'approved').stream():
        d = snap.to_dict() or {}
        if (d.get('start_date') or '9999') > today:
            continue
        # A specific posting time (Dove): on the day itself, wait for it.
        if d.get('start_date') == today and (d.get('start_time') or '') > now_hm:
            continue
        create = _deps.get('create_welcome_post')
        if not create:
            break
        body = f"Please welcome **{d['name']}**" + (f", our new {d['title']}" if d.get('title') else '') + (f" in {d['department']}" if d.get('department') else '') + '.'
        if d.get('greeting'):
            body += ' ' + d['greeting']
        pid = create(body, d.get('portrait') or '', f"welcome-{snap.id}", d.get('email') or '')
        snap.reference.update({'status': 'posted', 'post_id': pid, 'posted_at': _deps['now_iso']()})
        n += 1
    return n
