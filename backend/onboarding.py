"""New-hire onboarding posts (D4-10).

A leader or admin prepares a welcome in advance: name, work email, title,
department, start date, a custom greeting and an OPTIONAL portrait (D58-03:
without one the welcome wears their department placeholder). A platform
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
from datetime import date

from flask import Blueprint, jsonify, request

from backend import moderation as _mod
from backend.common import clean_str, close_sentence, media_url_ok, plain_preview   # D78-1937, D78-1942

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
    """The PREPARING hat (title-leaders included): a leader drafts the welcome
    for their own new hire. Deciding stays on _true_admin below - reviewed and
    deliberately kept apart in the D78-010 sweep of the leader-hat class."""
    g = _deps.get('groups')
    return bool(g and g.is_platform_admin())


def _true_admin():
    """Deciders: editors + explicit overrides, never mere leaders - a leader
    submits a request and a real admin approves it (the required separation)."""
    g = _deps.get('groups')
    return bool(g and g.is_true_admin())


def _no_db():
    return jsonify({'success': False, 'error': 'Welcome posts are not available right now. Try again in a moment.'}), 503   # D78-1945


# D78-1909: a welcome becomes a feed post (rewrite_welcome_post writes its
# words straight onto the feed), so the house rules read its words where they
# are written, as every other post door does.
HOUSE_RULES_MSG = 'That welcome breaks the house rules (vulgar or explicit language). Please rephrase.'


def _breaks_house_rules(d):
    return bool(_mod.check_text(' '.join(str(d.get(k) or '') for k in ('name', 'title', 'department', 'greeting'))))


def _day_words(iso):
    """D78-276: a stored YYYY-MM-DD said the way a person says it, 'Thu, Oct 1',
    and 'Fri, Jan 1, 2027' once the year stops being this one. Notifications and
    ticket entries carry days, never the stored string. An unparseable value is
    returned untouched rather than swallowed."""
    try:
        d = date(int(iso[0:4]), int(iso[5:7]), int(iso[8:10]))
    except Exception:
        return iso
    try:
        this_year = int((_deps['now_iso']() or '')[:4])
    except Exception:
        this_year = date.today().year
    return f'{d.strftime("%a")}, {d.strftime("%b")} {d.day}' + (f', {d.year}' if d.year != this_year else '')


def _portrait_ok(url):
    # D78-1862: a portrait in BriteSide's own buckets, never any public bucket.
    # D78-1942: the one pipeline rule (backend/common.media_url_ok, D78-385),
    # with its length cap and its '/../' wall. This door kept its own copy of
    # the three prefixes after every other door moved to the shared helper.
    return media_url_ok(url)


def _real_day(value):
    """D78-1939: True only for a YYYY-MM-DD that names a day on the calendar.
    The shape check alone let '2026-02-31' and '2026-99-99' through, which were
    then printed, scheduled on (posted at once) and written to the roster as
    an anniversary on the 31st of February."""
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value or ''):
        return False
    try:
        date(int(value[0:4]), int(value[5:7]), int(value[8:10]))
    except ValueError:
        return False
    return True


def _ticket_id(oid):
    return 'welcome__' + oid


def _admins_who_decide():
    """Only people who can actually approve belong in the ticket."""
    g = _deps.get('groups')
    out = []
    for ed in _deps.get('admin_emails', lambda: [])():
        if g and not g.is_true_admin({'email': ed}):
            continue
        out.append(ed)
    return out


def _act(oid, text, actor_email=None, actor_name=None):
    """D58-02 (Required: a welcome has its own ticket, and an edit after
    approval updates that same ticket). Every step in a welcome's life
    writes an action row
    into that one ticket, so the record and the conversation are one place."""
    fn = _deps.get('ticket_action')
    if not fn:
        return
    try:
        fn(_ticket_id(oid), actor_email or _email(), actor_name or (_user().get('name') or _email()), text)
    except Exception as e:
        _deps.get('safe_print', lambda *a: None)(f'[ONBOARDING] action row failed (non-fatal): {e}')


def _open_ticket(oid, doc):
    """The welcome request IS a ticket from the moment it is made: the
    requester and the admins who can decide are its participants, so a
    disagreement is a conversation in the same place as the decision."""
    chats = _deps.get('chats_collection')
    if not _db() or not chats:
        return
    tid = _ticket_id(oid)
    people = sorted(set([doc['requested_by']] + _admins_who_decide()))
    now = _deps['now_iso']()
    _db().collection(chats).document(tid).set({
        'participants': people,
        'topic': 'Welcome post for ' + doc['name'],
        'kind': 'welcome',
        'created_at': now, 'updated_at': now,
        'created_by': doc['requested_by'], 'created_by_name': doc['requested_by_name'],
        'last_body': (plain_preview(doc.get('greeting')) or 'Welcome post prepared.')[:120],
        'last_from': doc['requested_by'],
    }, merge=True)
    _act(oid, 'opened the ticket', doc['requested_by'], doc['requested_by_name'])
    _act(oid, f"prepared a welcome post for {doc['name']}, starting {_day_words(doc['start_date'])}",   # D78-276: days, not stored strings
         doc['requested_by'], doc['requested_by_name'])
    if doc.get('greeting'):
        try:
            _db().collection(f'{chats}/{tid}/messages').add({
                'from': doc['requested_by'], 'from_name': doc['requested_by_name'],
                'body': doc['greeting'], 'topic': 'General', 'reactions': {}, 'created_at': now,
            })
        except Exception:
            pass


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


# D78-2108: each field's limit, and the words its refusal names. A value
# past its limit used to be cut in silence (clean_str) and stored shortened
# behind a 200 (the D78-348 class); it is refused now, and the form keeps
# every word (it waits for the server, D78-261 and D78-1909).
FIELD_CAPS = (('name', 80, 'the name'), ('email', 120, 'the work email'), ('title', 120, 'the title'),
              ('department', 60, 'the department'), ('greeting', 1200, 'the greeting'))


def _too_long(data):
    """The refusal for the first field past its limit, or ''."""
    for field, cap, words in FIELD_CAPS:
        v = data.get(field)
        if isinstance(v, str) and len(v.strip()) > cap:
            return f'Keep {words} to {cap:,} characters.'
    return ''


@onboarding_bp.route('/api/onboarding', methods=['POST'])
def request_onboarding():
    """Leaders and admins: {name, email, title, department, start_date (YYYY-MM-DD), greeting, portrait}."""
    if not _db():
        return _no_db()
    if not _admin():
        return jsonify({'success': False, 'error': 'Leaders and admins prepare welcome posts.'}), 403
    data = request.get_json(silent=True) or {}
    if _too_long(data):
        return jsonify({'success': False, 'error': _too_long(data)}), 400   # D78-2108
    name = clean_str(data.get('name'), 80)
    email = clean_str(data.get('email'), 120).lower()
    start = clean_str(data.get('start_date'), 10)
    start_time = clean_str(data.get('start_time'), 5)
    if start_time and not re.fullmatch(r'\d{2}:\d{2}', start_time):
        return jsonify({'success': False, 'error': 'Pick a time of day for the post, in hours and minutes.'}), 400
    portrait = clean_str(data.get('portrait'), 100000)   # D78-1942: read whole, so the shared rule refuses a link past its cap instead of storing it cut short
    if len(name) < 2:
        return jsonify({'success': False, 'error': 'Give the new teammate a name.'}), 400
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[a-z]+', email):
        return jsonify({'success': False, 'error': 'Add their work email, like first.last@brite.co.'}), 400
    if not _real_day(start):   # D78-1939: a real day, not just its shape
        return jsonify({'success': False, 'error': 'Pick their first day.'}), 400
    # D58-03 (Required: a new hire has the default profile placeholder
    # until an admin or the person uploads a portrait). A welcome may be
    # prepared before anyone has a photo; the
    # stage shows their department placeholder until one arrives.
    if portrait and not _portrait_ok(portrait):
        return jsonify({'success': False, 'error': 'That portrait link is not one we can show.'}), 400
    if portrait:   # D84 FC-1 (the D84-B1 security review, F11): a portrait waits for its preparer's answer to Photos of you
        from backend import faces as _faces_mod
        _fw = _faces_mod.wall(_email(), [portrait])
        if _fw:
            return _fw
    if _breaks_house_rules({'name': name, 'title': data.get('title'), 'department': data.get('department'), 'greeting': data.get('greeting')}):
        return jsonify({'success': False, 'error': HOUSE_RULES_MSG}), 400
    # D78-1944: one welcome, one ticket, one round of notices per new hire
    # (D58-02). A second welcome for the same address while one is waiting,
    # approved or already posted is refused with a door to the first; a
    # declined one may be replaced.
    for osnap in _db().collection(ONBOARDING).stream():
        o = osnap.to_dict() or {}
        if (o.get('email') or '').lower() != email or o.get('status') not in ('pending', 'approved', 'posted'):
            continue
        if _true_admin() or (o.get('requested_by') or '').lower() == _email():
            return jsonify({'success': False, 'error': 'A welcome post for this person is already in the works. Change that one from Welcomes in the works.'}), 409
        return jsonify({'success': False, 'error': 'A welcome post for this person is already in the works, prepared by %s.' % (o.get('requested_by_name') or 'someone else')}), 409
    doc = {
        'name': name, 'email': email, 'title': clean_str(data.get('title'), 120), 'department': clean_str(data.get('department'), 60),
        'start_date': start, 'start_time': start_time, 'greeting': clean_str(data.get('greeting'), 1200), 'portrait': portrait,
        'requested_by': _email(), 'requested_by_name': _user().get('name') or _email(),
        'created_at': _deps['now_iso'](), 'status': 'pending', 'post_id': None,
    }
    _, ref = _db().collection(ONBOARDING).add(doc)
    doc['id'] = ref.id
    _open_ticket(ref.id, doc)
    notify = _deps.get('notify')
    if notify:
        g = _deps.get('groups')
        for ed in _deps.get('admin_emails', lambda: [])():
            # Only the people who can actually decide are asked to (a leader
            # in this list could not act on the notification).
            if g and not g.is_true_admin({'email': ed}):
                continue
            # D78-128: a welcome duty is its own kind,
            # so it files under For admins and its door opens the welcomes
            # list - not the Groups page.
            # D78-277: and it names its own ticket, so the note opens the
            # ticket, where the conversation and every decision live. The
            # link stays for notes written before the ticket id travelled.
            notify(ed, 'welcome', f'{doc["requested_by_name"]} prepared a welcome post for {name} (starts {_day_words(start)}). It needs approval.',
                   None, thread=_ticket_id(ref.id), link='welcome:' + ref.id)
    return jsonify({'success': True, 'item': doc})


@onboarding_bp.route('/api/onboarding/<oid>/decision', methods=['POST'])
def decide(oid):
    """Platform admins: {approve: bool, note}. Approval adds the person to the
    roster (if absent) and schedules the welcome post."""
    if not _db():
        return _no_db()
    if not _true_admin():
        return jsonify({'success': False, 'error': 'Only an admin can decide a welcome post.'}), 403
    ref = _db().collection(ONBOARDING).document(oid)
    snap = ref.get()
    if not snap.exists:
        return jsonify({'success': False, 'error': 'That welcome post is not here any more.'}), 404
    d = snap.to_dict() or {}
    if d.get('status') != 'pending':
        return jsonify({'success': False, 'error': 'That welcome post has already been decided.'}), 409
    data = request.get_json(silent=True) or {}
    approve = data.get('approve')
    if not isinstance(approve, bool):
        # D78-1940: only a real yes or no decides.
        return jsonify({'success': False, 'error': 'That did not save. Try again.'}), 400
    patch = {'status': 'approved' if approve else 'declined', 'decided_by': _email(), 'decided_at': _deps['now_iso'](), 'note': clean_str(data.get('note'), 300)}
    added = False
    if approve:
        get_emp, add_emp = _deps.get('get_employee'), _deps.get('add_employee')
        if get_emp and add_emp and not get_emp(d['email']):
            # D84-B1-PRIVACY (T7): the portrait is the new hire's roster photo only once a photo of them may show (their
            # answer is Yes); until then their own Allow of the welcome portrait sets it (backend/feed.py _hold_release)
            add_emp({'name': d['name'], 'email': d['email'], 'title': d.get('title', ''), 'department': d.get('department', ''),
                     'photo_url': d.get('portrait') if (not d.get('portrait', '').startswith('data:') and _portrait_may_show(d['email'])) else '',
                     'anniversary_month': int(d['start_date'][5:7]), 'anniversary_day': int(d['start_date'][8:10]), 'anniversary_year': int(d['start_date'][:4])})
            added = True
    ref.update(patch)
    # D78-1937: the note ends its sentence on the ticket row and in the notice.
    _note_s = close_sentence(patch['note'])
    _act(oid, ('approved the welcome post' + (f' with a note: {_note_s}' if _note_s else ''))
         if approve else ('did not approve the welcome post' + (f': {_note_s}' if _note_s else '')))
    g_aud = _deps.get('groups')
    if g_aud:
        g_aud.log_action('platform', 'welcome_' + patch['status'], d.get('name') or oid)
    # D78-127: approving words that were changed
    # after publication is the moment the live post is rewritten - never the
    # edit itself, so the feed always carries approved words.
    republished = False
    if approve and d.get('post_id'):
        merged = dict(d)
        merged.update(patch)
        rewrite = _deps.get('rewrite_welcome_post')
        if rewrite and rewrite(d['post_id'], _welcome_body(merged), merged.get('portrait') or '', _who(merged)):
            republished = True
            _act(oid, 'updated the welcome post with the approved words')
        ref.update({'status': 'posted'})
        patch['status'] = 'posted'
    notify = _deps.get('notify')
    if notify and d.get('requested_by'):
        if not approve:
            _text = f'The welcome post for {d["name"]} was not approved.' + (f' Reason: {_note_s}' if _note_s else '')   # D78-1937
        elif republished:
            _text = f'The welcome post for {d["name"]} is approved again, and the feed now carries the new words.'
        else:
            _text = f'The welcome post for {d["name"]} is approved and goes out on {_day_words(d["start_date"])}.'   # D78-276
        # D78-277: the decision opens the ticket it was taken in.
        notify(d['requested_by'], 'welcome', _text.strip(), None, thread=_ticket_id(oid), link='welcome:' + oid)
    if approve and not d.get('post_id'):
        publish_due()
    return jsonify({'success': True, 'status': patch['status'], 'added_to_roster': added,
                    'post_updated': republished})


@onboarding_bp.route('/api/onboarding/<oid>/edit', methods=['POST'])
def edit_onboarding(oid):
    """D58-02 (Required 2026-09-10): a platform admin may edit at any point, and
    the requester is told. The
    requester may edit at any point too, and when the welcome was already
    approved (or already published) their edit sends it BACK to pending and
    the admins are told - the approval was of the old words. Every edit writes
    an action row into the same ticket the request opened, and a published
    post is rewritten in place so the feed never disagrees with the record."""
    if not _db():
        return _no_db()
    email = _email()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in first.'}), 401
    ref = _db().collection(ONBOARDING).document(oid)
    snap = ref.get()
    if not snap.exists:
        return jsonify({'success': False, 'error': 'That welcome post is not here any more.'}), 404
    d = snap.to_dict() or {}
    is_admin = _true_admin()
    is_requester = (d.get('requested_by') or '').lower() == email
    if not (is_admin or is_requester):
        return jsonify({'success': False, 'error': 'Only the admins or the person who prepared it can edit this.'}), 403
    if d.get('status') == 'declined':
        return jsonify({'success': False, 'error': 'This welcome was declined. Prepare a new one instead.'}), 400
    data = request.get_json(silent=True) or {}
    if _too_long(data):
        return jsonify({'success': False, 'error': _too_long(data)}), 400   # D78-2108
    patch, changed = {}, []
    for field, cap, label in (('name', 80, 'the name'), ('title', 120, 'the title'),
                              ('department', 60, 'the department'), ('greeting', 1200, 'the greeting'),
                              ('portrait', 100000, 'the portrait')):   # D78-1942: read whole, judged by media_url_ok
        if field not in data:
            continue
        val = clean_str(data.get(field), cap)
        if field == 'portrait' and val and not _portrait_ok(val):
            return jsonify({'success': False, 'error': 'That portrait link is not one we can show.'}), 400
        if field == 'name' and len(val) < 2:
            return jsonify({'success': False, 'error': 'Give the new teammate a name.'}), 400
        if val != (d.get(field) or ''):
            patch[field] = val
            changed.append(label)
    if 'start_date' in data:
        start = clean_str(data.get('start_date'), 10)
        if not _real_day(start):   # D78-1939
            return jsonify({'success': False, 'error': 'Pick their first day.'}), 400
        if start != d.get('start_date'):
            patch['start_date'] = start
            changed.append('the start date')
    # D78-1755: the posting time is editable like every other field the
    # request took, until the welcome has posted (after that it would change
    # nothing). The same check as the request (HH:MM, empty = first thing).
    if 'start_time' in data:
        start_time = clean_str(data.get('start_time'), 5)
        if start_time and not re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d', start_time):
            return jsonify({'success': False, 'error': 'Pick a time of day for the post, in hours and minutes.'}), 400
        if start_time != (d.get('start_time') or ''):
            if d.get('status') == 'posted':
                return jsonify({'success': False, 'error': 'This welcome has already posted, so its posting time cannot change.'}), 400
            patch['start_time'] = start_time
            changed.append('the posting time')
    # D78-1755: the work email is editable until an admin has decided,
    # because approval adds that address to the roster. After a decision the
    # address belongs to the roster record and is corrected there.
    if 'email' in data:
        new_email = clean_str(data.get('email'), 120).lower()
        if new_email != (d.get('email') or '').lower():
            if d.get('status') != 'pending' or d.get('decided_at'):
                return jsonify({'success': False, 'error': 'The work email is fixed once an admin has decided. Correct it on their roster record instead.'}), 400
            if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[a-z]+', new_email):
                return jsonify({'success': False, 'error': 'Type a work email, like first.last@brite.co.'}), 400
            patch['email'] = new_email
            changed.append('the work email')
    if not changed:
        # D78-2096: a save that changes nothing is refused in words, the
        # D78-1042 rule every other edit door keeps, never answered as a
        # success that wrote nothing. `unchanged` stays on the answer, so the
        # page closes the form with its own Nothing changed note.
        return jsonify({'success': False, 'unchanged': True, 'error': 'Nothing has changed.',
                        'status': d.get('status')}), 400
    if _breaks_house_rules(patch):
        return jsonify({'success': False, 'error': HOUSE_RULES_MSG}), 400
    if patch.get('portrait'):   # D84 FC-1 (the D84-B1 security review, F11): a new portrait waits for Photos of you
        from backend import faces as _faces_mod
        _fw = _faces_mod.wall(email, [patch['portrait']])
        if _fw:
            return _fw
    actor = _user().get('name') or email
    was = d.get('status')
    reapproval = bool(is_requester and not is_admin and was in ('approved', 'posted'))
    if reapproval:
        patch['status'] = 'pending'
        patch['note'] = ''
        patch['reopened_at'] = _deps['now_iso']()
    patch['edited_by'] = email
    patch['edited_at'] = _deps['now_iso']()
    ref.update(patch)
    wording = ', '.join(changed[:-1]) + ' and ' + changed[-1] if len(changed) > 1 else changed[0]
    _act(oid, f'edited {wording}')
    notify = _deps.get('notify')
    if reapproval:
        _act(oid, 'sent it back for approval, because the words changed after it was approved')
        for ed in _admins_who_decide():
            if notify and ed != email:
                notify(ed, 'welcome', f'{actor} changed the welcome post for {patch.get("name", d.get("name"))} after it was approved. It needs approval again.',
                       None, thread=_ticket_id(oid), link='welcome:' + oid)   # D78-277
    elif notify and d.get('requested_by') and d['requested_by'] != email:
        notify(d['requested_by'], 'welcome', f'{actor} edited the welcome post for {patch.get("name", d.get("name"))} ({wording}).',
               None, thread=_ticket_id(oid), link='welcome:' + oid)   # D78-277
    # A published post is rewritten in place, so the feed and the ticket
    # agree. D78-127: an edit that needs approval
    # again leaves the live post alone - the approved words stay on the feed
    # until an admin approves the new ones (decide() rewrites it then). An
    # admin's own edit needs no further approval, so it lands at once.
    updated_post = False
    if d.get('post_id') and not reapproval:
        merged = dict(d)
        merged.update(patch)
        rewrite = _deps.get('rewrite_welcome_post')
        if rewrite:
            updated_post = bool(rewrite(d['post_id'], _welcome_body(merged), merged.get('portrait') or '', _who(merged)))
        if updated_post:
            _act(oid, 'updated the welcome post')
    return jsonify({'success': True, 'status': patch.get('status', was),
                    'needs_approval_again': reapproval, 'post_updated': updated_post,
                    'live_post_held': bool(reapproval and d.get('post_id'))})


def _portrait_may_show(email):
    """D84-B1-PRIVACY (T7): whether a new hire's portrait may stand as their roster photo now: only when their answer to
    Photos of you is Yes. Ask me each time, No, never and no answer yet (Ask, fail closed) wait for their own Allow; a
    store that cannot say is a no."""
    try:
        from backend import faces as _faces_mod
        return _faces_mod.effective_choice(email) == 'yes'
    except Exception:
        return False


def _who(d):
    # CEL-2 (D83-09; Required 2026-10-12): the welcome card's introduction
    # names who introduced the newcomer (the request's author: their name, never their address, which
    # requested_by_name falls back to when they have no name on record, and their email, by which the card
    # reads the roster's name) and their first day (the request's start date, which a past start date does not
    # make the day the post went up). Posts written before carry none of them.
    by_name = d.get('requested_by_name', '') or ''
    return {'name': d.get('name', ''), 'title': d.get('title', ''),
            'department': d.get('department', ''), 'email': d.get('email', ''),
            'introduced_by': '' if '@' in by_name else by_name,
            'introduced_by_email': d.get('requested_by', ''), 'start_date': d.get('start_date', '')}


def _welcome_body(d):
    body = f"Please welcome **{d['name']}**" + (f", our new {d['title']}" if d.get('title') else '') + (f" in {d['department']}" if d.get('department') else '') + '.'
    if d.get('greeting'):
        body += ' ' + d['greeting']
    return body


# D78-2101: publish_due runs from feed reads on every server process (feed.py
# _publish_due_welcomes), from the daily seeder and from an approval, so two
# of them can reach the same welcome in the same moment. Each welcome is
# published under a claim: one small document created atomically (create()
# fails when it exists) in the feed's meta collection. A claim still
# 'running' after WELCOME_CLAIM_STALE_S belongs to a run that died, and is
# let go so the next run publishes the welcome.
WELCOME_CLAIMS = 'feed_meta'   # feed.py FEED_META_COLLECTION; a literal so this module does not import feed.py
WELCOME_CLAIM_STALE_S = 10 * 60


def _claim_welcome(oid):
    """True when this run holds the claim to publish welcome `oid`."""
    import time as _t
    ref = _db().collection(WELCOME_CLAIMS).document('welcome-claim-' + oid)
    try:
        ref.create({'status': 'running', 'at_s': _t.time(), 'at': _deps['now_iso']()})
        return True
    except Exception:
        try:
            c = ref.get().to_dict() or {}
            if c.get('status') == 'running' and _t.time() - float(c.get('at_s') or 0) > WELCOME_CLAIM_STALE_S:
                ref.delete()   # a run that died: the next run claims afresh
        except Exception as e:
            _deps.get('safe_print', lambda *a: None)(f'[ONBOARDING] welcome claim check failed (non-fatal): {e}')
        return False


def publish_due():
    """Called by the seeder, by an approval and (D78-2101) from feed reads at
    most once a minute per process: publish every approved welcome whose day
    and posting time have arrived. Returns how many were posted.

    D78-127: a welcome that is already on the feed
    is never published a second time. Its row goes back to 'posted' keeping
    the post it has, and no second 'published the welcome post' row is
    written; re-approving its words rewrites that post from decide()."""
    if not _db():
        return 0
    now = _deps['now_iso']()
    today, now_hm = now[:10], now[11:16]
    n = 0
    for snap in _db().collection(ONBOARDING).where('status', '==', 'approved').stream():
        d = snap.to_dict() or {}
        if d.get('post_id'):
            snap.reference.update({'status': 'posted'})
            continue
        if (d.get('start_date') or '9999') > today:
            continue
        # A specific posting time (required): on the day itself, wait for it.
        if d.get('start_date') == today and (d.get('start_time') or '') > now_hm:
            continue
        create = _deps.get('create_welcome_post')
        if not create:
            break
        if not _claim_welcome(snap.id):
            continue   # D78-2101: another run is publishing it right now
        # D78-2101: read again under the claim, so a run that streamed the
        # list before another run finished never publishes a second time.
        d = (snap.reference.get().to_dict() or {})
        claim = _db().collection(WELCOME_CLAIMS).document('welcome-claim-' + snap.id)
        if d.get('status') != 'approved' or d.get('post_id'):
            claim.update({'status': 'done'})
            continue
        pid = create(_welcome_body(d), d.get('portrait') or '', f"welcome-{snap.id}", d.get('email') or '', _who(d)) or d.get('post_id')
        if not pid:
            claim.delete()   # D78-2101: nothing was posted, so the next run may try
            continue   # nothing was created and nothing is on record: leave the row for the next run
        snap.reference.update({'status': 'posted', 'post_id': pid, 'posted_at': _deps['now_iso']()})
        claim.update({'status': 'done'})
        _act(snap.id, 'published the welcome post', d.get('requested_by'), d.get('requested_by_name'))
        n += 1
    return n
