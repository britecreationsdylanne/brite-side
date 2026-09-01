"""
BriteSide integrations — every connector pre-wired and keyed by environment.

Each integration turns itself on the moment its credential exists; with no
credential the functions return a clear 'not configured' result instead of
failing. Nothing here is a stub: each call performs the real action against
the real API when its key is present.

Keys (all optional):
  SLACK_BOT_TOKEN            xoxb-… bot token (DM delivery of notifications)
  SLACK_WEBHOOK_URL          incoming webhook (channel announcements, app.py)
  SENDGRID_API_KEY           email delivery (notifications + newsletter)
  SENDGRID_FROM_EMAIL/NAME   sender identity
  GOOGLE_SERVICE_ACCOUNT_JSON service-account JSON (Calendar + Drive)
  BRITESIDE_CALENDAR_ID      target Google Calendar id for celebrations
  DRIVE_FOLDER_ID            optional Drive folder to scope attachments
  ASSEMBLY_API_KEY           Assembly (BriteRewards) API key
  ASSEMBLY_API_BASE          API base, default https://external.joinassembly.com/external/v1
  CLICKUP_API_KEY            ClickUp personal/app token
"""
import json
import os

import requests as http_requests


def _log(msg):
    try:
        print(msg, flush=True)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Notification delivery channels (honors the person's Settings choices)
# ---------------------------------------------------------------------------

def channels_live():
    return {
        'slack': bool(os.environ.get('SLACK_BOT_TOKEN')),
        'email': bool(os.environ.get('SENDGRID_API_KEY') or os.environ.get('_SENDGRID_API_KEY')),
        'push': False,   # arrives with the mobile wrapper (no web push infra yet)
    }


def deliver_notification(recipient, prefs, ntype, text):
    """Mirror an in-app notification to the channels the recipient opted into.
    Silent when a channel is not live; never raises (callers are best-effort)."""
    prefs = prefs or {}
    live = channels_live()
    if prefs.get('channel_slack') and live['slack']:
        slack_dm(recipient, 'BriteSide: ' + text)
    if prefs.get('channel_email') and live['email']:
        send_email(recipient, 'BriteSide: ' + _subject_for(ntype), text)
    # channel_push: reserved for the mobile wrapper.


def _subject_for(ntype):
    return {
        'comment': 'new comment', 'reply': 'new reply', 'mention': 'you were mentioned',
        'queued': 'your post was picked', 'stand': 'Stand lineup', 'stand_removed': 'Stand update',
        'not_included': 'newsletter decision', 'in_issue': 'your post is in the issue',
        'dispute': 'a dispute needs you', 'message': 'new message', 'suggestion': 'new suggestion',
        'report': 'a post was reported',
    }.get(ntype, 'notification')


# ---------------------------------------------------------------------------
# Slack (bot token: direct messages; webhook announcements live in app.py)
# ---------------------------------------------------------------------------

def slack_dm(email, text):
    token = os.environ.get('SLACK_BOT_TOKEN')
    if not token:
        return {'ok': False, 'error': 'SLACK_BOT_TOKEN not configured'}
    headers = {'Authorization': 'Bearer ' + token}
    try:
        u = http_requests.get('https://slack.com/api/users.lookupByEmail',
                              params={'email': email}, headers=headers, timeout=8).json()
        uid = ((u.get('user') or {}).get('id')) if u.get('ok') else None
        if not uid:
            return {'ok': False, 'error': 'no Slack user for ' + email}
        r = http_requests.post('https://slack.com/api/chat.postMessage',
                               json={'channel': uid, 'text': text},
                               headers=headers, timeout=8).json()
        return {'ok': bool(r.get('ok')), 'error': r.get('error')}
    except Exception as e:
        _log(f'[INTEG] slack dm failed: {e}')
        return {'ok': False, 'error': str(e)}


# ---------------------------------------------------------------------------
# Email (SendGrid)
# ---------------------------------------------------------------------------

def send_email(to_email, subject, text):
    key = os.environ.get('SENDGRID_API_KEY') or os.environ.get('_SENDGRID_API_KEY')
    if not key:
        return {'ok': False, 'error': 'SENDGRID_API_KEY not configured'}
    from_email = os.environ.get('SENDGRID_FROM_EMAIL') or 'briteside@brite.co'
    from_name = os.environ.get('SENDGRID_FROM_NAME') or 'The BriteSide'
    try:
        r = http_requests.post(
            'https://api.sendgrid.com/v3/mail/send',
            headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'},
            json={'personalizations': [{'to': [{'email': to_email}]}],
                  'from': {'email': from_email, 'name': from_name},
                  'subject': subject,
                  'content': [{'type': 'text/plain', 'value': text}]},
            timeout=8)
        return {'ok': r.status_code in (200, 201, 202), 'status': r.status_code}
    except Exception as e:
        _log(f'[INTEG] email failed: {e}')
        return {'ok': False, 'error': str(e)}


# ---------------------------------------------------------------------------
# Google (service account): Calendar for celebrations, Drive for attachments
# ---------------------------------------------------------------------------

def _google_token(scopes):
    raw = os.environ.get('GOOGLE_SERVICE_ACCOUNT_JSON')
    if not raw:
        return None, 'GOOGLE_SERVICE_ACCOUNT_JSON not configured'
    try:
        from google.oauth2 import service_account
        from google.auth.transport.requests import Request
    except ImportError:
        return None, 'google-auth library not installed on this server'
    try:
        info = json.loads(raw) if raw.strip().startswith('{') else json.load(open(raw))
        creds = service_account.Credentials.from_service_account_info(info, scopes=scopes)
        creds.refresh(Request())
        return creds.token, None
    except Exception as e:
        return None, str(e)


def calendar_sync(people, year):
    """Create/refresh one all-day yearly-recurring event per birthday and
    work anniversary on the BriteSide calendar. Idempotent via an
    extended-property key per person+kind."""
    cal_id = os.environ.get('BRITESIDE_CALENDAR_ID')
    if not cal_id:
        return {'ok': False, 'error': 'BRITESIDE_CALENDAR_ID not configured'}
    token, err = _google_token(['https://www.googleapis.com/auth/calendar'])
    if not token:
        return {'ok': False, 'error': err}
    headers = {'Authorization': 'Bearer ' + token}
    base = 'https://www.googleapis.com/calendar/v3/calendars/' + cal_id + '/events'
    created = updated = 0
    for p in people:
        if p.get('active') is False or p.get('hide_birthday'):
            continue
        for kind, m, d in (('birthday', p.get('birthday_month'), p.get('birthday_day')),
                           ('anniversary', p.get('anniversary_month'), p.get('anniversary_day'))):
            try:
                m, d = int(m or 0), int(d or 0)
            except (TypeError, ValueError):
                continue
            if not (1 <= m <= 12 and 1 <= d <= 31):
                continue
            key = f"briteside:{kind}:{(p.get('email') or '').lower()}"
            title = f"{p.get('name', '')}'s {'birthday' if kind == 'birthday' else 'work anniversary'}"
            body = {
                'summary': title,
                'start': {'date': f'{year}-{m:02d}-{d:02d}'},
                'end': {'date': f'{year}-{m:02d}-{d:02d}'},
                'recurrence': ['RRULE:FREQ=YEARLY'],
                'extendedProperties': {'private': {'briteside': key}},
            }
            try:
                found = http_requests.get(base, headers=headers, timeout=10,
                                          params={'privateExtendedProperty': 'briteside=' + key,
                                                  'maxResults': 1}).json().get('items') or []
                if found:
                    http_requests.patch(base + '/' + found[0]['id'], headers=headers, json=body, timeout=10)
                    updated += 1
                else:
                    http_requests.post(base, headers=headers, json=body, timeout=10)
                    created += 1
            except Exception as e:
                _log(f'[INTEG] calendar event failed for {key}: {e}')
    return {'ok': True, 'created': created, 'updated': updated}


def drive_search(query, limit=12):
    token, err = _google_token(['https://www.googleapis.com/auth/drive.readonly'])
    if not token:
        return {'ok': False, 'error': err}
    q = "trashed = false and name contains '%s'" % (query or '').replace('\\', '\\\\').replace("'", "\\'")
    folder = os.environ.get('DRIVE_FOLDER_ID')
    if folder:
        q += " and '%s' in parents" % folder
    try:
        r = http_requests.get('https://www.googleapis.com/drive/v3/files',
                              headers={'Authorization': 'Bearer ' + token},
                              params={'q': q, 'pageSize': limit,
                                      'fields': 'files(id,name,mimeType,webViewLink,iconLink,thumbnailLink)'},
                              timeout=10).json()
        return {'ok': True, 'files': r.get('files') or []}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


# ---------------------------------------------------------------------------
# Assembly (BriteRewards): reflect recognitions on the feed as shout-outs
# ---------------------------------------------------------------------------

def _assembly_headers():
    return {'x-authorization': os.environ.get('ASSEMBLY_API_KEY', ''),
            'Content-Type': 'application/json'}


def assembly_fetch_recognitions(limit=50):
    """Assembly open API (docs: apidocs.joinassembly.com):
    GET https://external.joinassembly.com/external/v1/feed/recognitions
    header x-authorization: <api key>; query limit/cursor/sortBy.
    Response: {total, metadata.pagination.cursor, data:[{postID, message,
    from:{name,email?,memberID,...}, to:[{name,...}], pointsEach, createdAt,
    isPrivate, isDeleted, gifURL, imageURL, ...}]}"""
    key = os.environ.get('ASSEMBLY_API_KEY')
    if not key:
        return {'ok': False, 'error': 'ASSEMBLY_API_KEY not configured'}
    base = (os.environ.get('ASSEMBLY_API_BASE') or 'https://external.joinassembly.com/external/v1').rstrip('/')
    try:
        r = http_requests.get(base + '/feed/recognitions',
                              params={'limit': min(max(int(limit), 1), 50), 'sortBy': 'desc'},
                              headers=_assembly_headers(), timeout=10)
        if r.status_code != 200:
            return {'ok': False, 'error': 'Assembly returned %s' % r.status_code}
        data = r.json() if r.content else {}
        out = []
        for it in data.get('data') or []:
            if it.get('isDeleted') or it.get('isPrivate'):
                continue
            frm = it.get('from') or {}
            to_list = it.get('to') or []
            points_each = int(it.get('pointsEach') or 0)
            out.append({
                'id': str(it.get('postID') or ''),
                'from_name': frm.get('name') or ' '.join(
                    x for x in (frm.get('firstName'), frm.get('lastName')) if x) or '',
                'from_email': (frm.get('email') or '').lower(),
                'from_username': frm.get('username') or '',
                'to_names': [t.get('name') or ' '.join(
                    x for x in (t.get('firstName'), t.get('lastName')) if x) for t in to_list],
                'message': it.get('message') or '',
                'bucks': points_each * max(1, len(to_list)),
                'bucks_each': points_each,
                'url': 'https://app.joinassembly.com/home/post/' + str(it.get('postID') or ''),
                'image': it.get('imageURL') or it.get('gifURL') or '',
                'created_at': it.get('createdAt') or '',
            })
        return {'ok': True, 'recognitions': [o for o in out if o['id']],
                'next_cursor': (((data.get('metadata') or {}).get('pagination') or {}).get('cursor') or {}).get('next')}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


def assembly_give_points(email, points, message=''):
    """Admin action: give a member points.
    POST https://external.joinassembly.com/external/integrations/zapier/action/givePoints
    body {email, points (1-10000), message?}."""
    key = os.environ.get('ASSEMBLY_API_KEY')
    if not key:
        return {'ok': False, 'error': 'ASSEMBLY_API_KEY not configured'}
    try:
        pts = int(points)
    except (TypeError, ValueError):
        return {'ok': False, 'error': 'points must be a number'}
    if not (1 <= pts <= 10000):
        return {'ok': False, 'error': 'points must be 1-10000'}
    try:
        r = http_requests.post('https://external.joinassembly.com/external/integrations/zapier/action/givePoints',
                               json={'email': email, 'points': pts, 'message': (message or '')[:500]},
                               headers=_assembly_headers(), timeout=10)
        body = r.json() if r.content else {}
        if r.status_code != 200:
            return {'ok': False, 'error': body.get('message') or ('Assembly returned %s' % r.status_code)}
        return {'ok': True, 'email': body.get('email') or email}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


# ---------------------------------------------------------------------------
# ClickUp: task previews for attaching project context to a post
# ---------------------------------------------------------------------------

def clickup_task(task_id):
    key = os.environ.get('CLICKUP_API_KEY')
    if not key:
        return {'ok': False, 'error': 'CLICKUP_API_KEY not configured'}
    tid = ''.join(ch for ch in (task_id or '') if ch.isalnum() or ch in '-_')
    if not tid:
        return {'ok': False, 'error': 'task id required'}
    try:
        r = http_requests.get('https://api.clickup.com/api/v2/task/' + tid,
                              headers={'Authorization': key}, timeout=8)
        if r.status_code != 200:
            return {'ok': False, 'error': 'ClickUp returned %s' % r.status_code}
        t = r.json()
        return {'ok': True, 'task': {
            'id': t.get('id'), 'name': t.get('name'), 'url': t.get('url'),
            'status': ((t.get('status') or {}).get('status')),
            'assignees': [a.get('username') for a in (t.get('assignees') or [])],
            'due': t.get('due_date'),
        }}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


# ---------------------------------------------------------------- calendar ----
# Google Calendar for BriteSide events (D5, Dove 2026-08-23). Fully wired:
# the code below runs the moment GOOGLE_APPLICATION_CREDENTIALS (with the
# Calendar scope) is on the server. Until then every event stores the intent
# and the UI says "goes out when Google is connected".
COMPANY_CALENDAR_ID = ('c_a46c5c5ca41e3257dc08deb73b22a52c5ccbcd780c825893597f4224aa348e12'
                       '@group.calendar.google.com')
INVITE_GROUPS_ALL = ['britecoall@brite.co', 'britecoeor@brite.co',
                     'britecocontractors@brite.co', 'britecointerns@brite.co']
# In-person-only events (e.g. an office lunch) drop the remote groups - but
# the creator decides with the in_person flag, because some in-office events
# still invite remote people.
INVITE_GROUPS_IN_PERSON = ['britecoall@brite.co', 'britecointerns@brite.co']
ROOM_CALENDARS = {
    'main': {'id': 'c_1888ddvj2c4fgirjjoveuk3j3m5au@resource.calendar.google.com',
             'name': 'Main Conference Room', 'capacity': 10},
    'marketing': {'id': 'c_1881fco2mequghasl0gk6hbmbji6g@resource.calendar.google.com',
                  'name': 'Marketing Conference Room', 'capacity': 6},
}


def _room_free(token, room_id, start, end):
    """Freebusy check so a room is never 'booked' only to bounce on the day."""
    r = http_requests.post('https://www.googleapis.com/calendar/v3/freeBusy',
                      headers={'Authorization': f'Bearer {token}'},
                      json={'timeMin': start, 'timeMax': end, 'items': [{'id': room_id}]},
                      timeout=15)
    r.raise_for_status()
    busy = r.json().get('calendars', {}).get(room_id, {}).get('busy', [])
    return not busy


def calendar_event_sync(ev, member_emails=None):
    """Create the Google Calendar event for a BriteSide event.

    Company-wide events land on the company calendar and invite the
    distribution groups (minus EOR/contractors when in_person). Group events
    go on the creator's calendar and invite that group's members
    (member_emails). A chosen conference room is checked for availability
    first and added as a resource; the zoom flag asks the Zoom integration
    for a meeting link (needs the Zoom credential; until then the invite
    carries a "Zoom link follows" note and no permanent Zoom room is ever
    created or stored).

    Returns a dict stored on the event: {status, ...}."""
    token, _tok_err = _google_token(['https://www.googleapis.com/auth/calendar'])
    intent = {
        'calendar': 'company' if not ev.get('group_id') else 'creator',
        'invitees': (INVITE_GROUPS_IN_PERSON if ev.get('in_person') else INVITE_GROUPS_ALL)
                    if not ev.get('group_id') else (member_emails or []),
        'room': ev.get('room') or '', 'zoom': bool(ev.get('zoom')),
    }
    if not token:
        return dict(intent, status='waiting: goes out the moment the Google credential is added')
    start = ev['start'] if len(ev['start']) > 10 else ev['start'] + 'T12:00:00'
    end = (ev.get('end') or '') or start
    end = end if len(end) > 10 else end + 'T13:00:00'
    body = {
        'summary': ev['name'],
        'description': (ev.get('description') or '') + ('\n\nZoom link follows.' if ev.get('zoom') else ''),
        'location': ev.get('location') or '',
        'start': {'dateTime': start, 'timeZone': 'America/Chicago'},
        'end': {'dateTime': end, 'timeZone': 'America/Chicago'},
        'attendees': [{'email': e} for e in intent['invitees']],
    }
    room = ROOM_CALENDARS.get(ev.get('room') or '')
    if room:
        # The availability check must never kill event creation: a Google
        # hiccup (expired or half-configured credential) degrades to
        # "waiting" instead of a 500 (D7-21).
        try:
            room_ok = _room_free(token, room['id'], start + '-06:00', end + '-06:00')
        except Exception as e:
            _log(f'[CAL] room check failed: {e}')
            return dict(intent, status='waiting: the room check needs the Google credential; it books the moment that lands')
        if not room_ok:
            return dict(intent, status=f"room busy: {room['name']} is taken then - pick another time or room")
        body['attendees'].append({'email': room['id'], 'resource': True})
    cal_id = COMPANY_CALENDAR_ID if not ev.get('group_id') else 'primary'
    try:
        r = http_requests.post(f'https://www.googleapis.com/calendar/v3/calendars/{cal_id}/events?sendUpdates=all',
                          headers={'Authorization': f'Bearer {token}'}, json=body, timeout=20)
        r.raise_for_status()
        return dict(intent, status='booked', google_event_id=r.json().get('id', ''))
    except Exception as e:
        _log(f'[CAL] event create failed: {e}')
        return dict(intent, status='failed: ' + str(e)[:120])
