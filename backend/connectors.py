"""
BriteSide integrations - every connector pre-wired and keyed by environment.

Each integration turns itself on the moment its credential exists; with no
credential the functions return a clear 'not configured' result instead of
failing. Nothing here is a stub: each call performs the real action against
the real API when its key is present.

Keys (all optional):
  SLACK_BOT_TOKEN            xoxb-… bot token (DM delivery of notifications)
  SLACK_WEBHOOK_URL          incoming webhook (channel announcements, app.py)
  SENDGRID_API_KEY           email delivery (notifications + newsletter)
  SENDGRID_FROM_EMAIL/NAME   sender identity (blank: SENDGRID_CONFIG's, the newsletter's own)
  GOOGLE_SERVICE_ACCOUNT_JSON service-account JSON (Calendar + Drive)
  BRITESIDE_CALENDAR_ID      target Google Calendar id for celebrations
  DRIVE_FOLDER_ID            optional Drive folder to scope attachments
  ASSEMBLY_API_KEY           Assembly (BriteRewards) API key
  ASSEMBLY_API_BASE          API base, default https://external.joinassembly.com/external/v1
  CLICKUP_API_KEY            ClickUp personal/app token
"""
import json
import os

from backend.common import emails_lower   # EMAIL-LOWER2: the one reading of an address in typed words


def _real_key(name):
    """A credential from the environment - or None when the value is the
    .env.example placeholder shape (anything carrying '...'). A receiver's
    verbatim template must never read as configured (D30-R1)."""
    v = os.environ.get(name)
    return v if v and '...' not in v else None

import requests as http_requests


def _log(msg):
    try:
        print(msg, flush=True)
    except Exception:
        pass


def slack_escape(text):
    """D78-1879: words written into a Slack message post exactly as typed.
    Slack reads &, < and > as its own markup (a link, a mention, a
    '<!channel>' that pings everyone), and its API asks for those three to be
    sent as &amp;, &lt; and &gt;. Everything else stays as it is."""
    return str(text or '').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


# ---------------------------------------------------------------------------
# Notification delivery channels (honors the person's Settings choices)
# ---------------------------------------------------------------------------

def channels_live():
    return {
        'slack': bool(_real_key('SLACK_BOT_TOKEN')),
        'email': bool(_real_key('SENDGRID_API_KEY')),
        'push': False,   # arrives with the mobile wrapper (no web push infra yet)
    }


def deliver_notification(recipient, prefs, ntype, text):
    """Mirror an in-app notification to the channels the recipient opted into.
    Silent when a channel is not live; never raises (callers are best-effort).
    EMAIL-LOWER2: an email address the words quote (a post's, a comment's, a
    message's) goes out in small letters, as the bell shows it; the stored
    notification keeps the words as typed."""
    prefs = prefs or {}
    text = emails_lower(text)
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
        'report': 'a post was reported', 'reaction': 'a new reaction',
        'cheer': 'someone cheered you', 'group': 'group news',
        'reminder': 'a reminder', 'welcome': 'a warm welcome',
        'feedback': 'new app feedback',
        # D79-44: a question to a leader reaches them on the channels they
        # chose, under a subject that says what it is; the other desk kinds too.
        'desk': 'news about a desk ticket', 'desk_ask': 'your decision is needed',
        'desk_answer': 'an answer on a desk ticket', 'desk_reminder': 'a desk ticket reminder',
        'photo_removed': 'a photo update',   # D79-13: a photo you added to an event was taken down
    }.get(ntype, 'notification')


# ---------------------------------------------------------------------------
# Slack (bot token: direct messages; webhook announcements live in app.py)
# ---------------------------------------------------------------------------

def slack_dm(email, text):
    token = _real_key('SLACK_BOT_TOKEN')
    if not token:
        return {'ok': False, 'error': 'Slack direct messages are not connected yet.'}   # D78-2094: internal, still a sentence
    headers = {'Authorization': 'Bearer ' + token}
    try:
        u = http_requests.get('https://slack.com/api/users.lookupByEmail',
                              params={'email': email}, headers=headers, timeout=8).json()
        uid = ((u.get('user') or {}).get('id')) if u.get('ok') else None
        if not uid:
            return {'ok': False, 'error': 'No Slack account uses ' + email + '.'}
        # D78-1879: a notification quotes people's own words, so they are
        # escaped for Slack's markup the way the announcement is.
        r = http_requests.post('https://slack.com/api/chat.postMessage',
                               json={'channel': uid, 'text': slack_escape(text)},
                               headers=headers, timeout=8).json()
        return {'ok': bool(r.get('ok')), 'error': r.get('error')}
    except Exception as e:
        _log(f'[INTEG] slack dm failed: {e}')
        return {'ok': False, 'error': str(e)}


# ---------------------------------------------------------------------------
# Email (SendGrid)
# ---------------------------------------------------------------------------

def send_email(to_email, subject, text):
    key = _real_key('SENDGRID_API_KEY')
    if not key:
        return {'ok': False, 'error': 'Email notifications are not connected yet.'}   # D78-2094
    # REL-DEV (the zip's dry rehearsal, finding 35): one default sender for every
    # mail BriteSide sends, the newsletter's (config/briteside_config.py
    # SENDGRID_CONFIG, as app.py's send reads it). It used to be briteside@brite.co
    # here, an address SendGrid refuses unless it has been verified too.
    from config.briteside_config import SENDGRID_CONFIG
    from_email = os.environ.get('SENDGRID_FROM_EMAIL') or SENDGRID_CONFIG['from_email']
    from_name = os.environ.get('SENDGRID_FROM_NAME') or SENDGRID_CONFIG['from_name']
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
    raw = _real_key('GOOGLE_SERVICE_ACCOUNT_JSON')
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
    extended-property key per person+kind. A hidden birthday hides the
    birthday alone; the person's work anniversary still goes out, as it does
    in the calendar feed (D78-1022)."""
    from datetime import date as _date, timedelta as _td
    cal_id = os.environ.get('BRITESIDE_CALENDAR_ID')
    if not cal_id:
        # D78-361: the person reads the outcome, never the variable name.
        return {'ok': False, 'error': 'The BriteSide calendar is not connected yet.'}
    token, err = _google_token(['https://www.googleapis.com/auth/calendar'])
    if not token:
        # D78-1881: the calendar's sibling of the Drive refusal. The
        # service account's variable name stays in the log.
        # D78-1938: the same people sentence as the missing calendar id above.
        # The token's own reason (a variable name, a library's complaint about
        # a malformed key) goes to the server log, never to the page.
        _log(f'[INTEG] calendar sync not connected: {err}')
        return {'ok': False, 'error': 'The BriteSide calendar is not connected yet.'}
    headers = {'Authorization': 'Bearer ' + token}
    base = 'https://www.googleapis.com/calendar/v3/calendars/' + cal_id + '/events'
    created = updated = 0
    for p in people:
        if p.get('active') is False:
            continue
        for kind, m, d in (('birthday', p.get('birthday_month'), p.get('birthday_day')),
                           ('anniversary', p.get('anniversary_month'), p.get('anniversary_day'))):
            # D78-1022: only the birthday is hidden; skipping the whole person
            # dropped their work anniversary too.
            if kind == 'birthday' and p.get('hide_birthday'):
                continue
            try:
                m, d = int(m or 0), int(d or 0)
            except (TypeError, ValueError):
                continue
            if not (1 <= m <= 12 and 1 <= d <= 31):
                continue
            # D78-1022: an all-day end date is EXCLUSIVE in Google Calendar,
            # so the event ends the day after it starts (31 December ends on
            # 1 January). A day the year lacks (29 February) starts in the
            # next year that has it, and the yearly rule carries it on.
            y0 = year
            if kind == 'anniversary':
                # D78-1025: the first anniversary is a year after the join.
                try:
                    y0 = max(year, int(p.get('anniversary_year') or 0) + 1)
                except (TypeError, ValueError):
                    pass
            while True:
                try:
                    first = _date(y0, m, d)
                    break
                except ValueError:
                    y0 += 1
                    if y0 > year + 8:
                        first = None
                        break
            if first is None:
                continue
            key = f"briteside:{kind}:{(p.get('email') or '').lower()}"
            title = f"{p.get('name', '')}'s {'birthday' if kind == 'birthday' else 'work anniversary'}"
            body = {
                'summary': title,
                'start': {'date': first.isoformat()},
                'end': {'date': (first + _td(days=1)).isoformat()},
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


# D78-1881: what a person reads when Drive is not set up or does not answer.
# The service account's variable name and Google's own error words stay in
# the server log, the way the calendar, Assembly and ClickUp already speak.
DRIVE_OFF = 'Google Drive is not connected yet.'
DRIVE_DOWN = 'Google Drive did not answer. Try again in a moment.'


def drive_search(query, limit=12):
    token, err = _google_token(['https://www.googleapis.com/auth/drive.readonly'])
    if not token:
        _log(f'[INTEG] drive search not connected: {err}')   # D78-1938: one voice with calendar_sync
        return {'ok': False, 'error': DRIVE_OFF if not _real_key('GOOGLE_SERVICE_ACCOUNT_JSON') else DRIVE_DOWN}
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
        _log(f'[INTEG] drive search failed: {e}')   # D78-1938
        return {'ok': False, 'error': DRIVE_DOWN}   # D78-1881


# ---------------------------------------------------------------------------
# Assembly (BriteRewards): reflect recognitions on the feed as shout-outs
# ---------------------------------------------------------------------------

def _assembly_headers():
    return {'x-authorization': _real_key('ASSEMBLY_API_KEY') or '',
            'Content-Type': 'application/json'}


# D78-2094: the sentence an editor reads when Assembly cannot be reached.
ASSEMBLY_DOWN = 'Assembly did not answer just now. Try again in a moment.'


def assembly_fetch_recognitions(limit=50):
    """Assembly open API (docs: apidocs.joinassembly.com):
    GET https://external.joinassembly.com/external/v1/feed/recognitions
    header x-authorization: <api key>; query limit/cursor/sortBy.
    Response: {total, metadata.pagination.cursor, data:[{postID, message,
    from:{name,email?,memberID,...}, to:[{name,...}], pointsEach, createdAt,
    isPrivate, isDeleted, gifURL, imageURL, ...}]}"""
    key = _real_key('ASSEMBLY_API_KEY')
    if not key:
        return {'ok': False, 'error': 'Assembly is not connected yet.'}   # D78-361
    base = (os.environ.get('ASSEMBLY_API_BASE') or 'https://external.joinassembly.com/external/v1').rstrip('/')
    try:
        r = http_requests.get(base + '/feed/recognitions',
                              params={'limit': min(max(int(limit), 1), 50), 'sortBy': 'desc'},
                              headers=_assembly_headers(), timeout=10)
        if r.status_code != 200:
            # D78-2094: the service's status goes to the log; the editor reads a sentence.
            _log(f'[INTEG] assembly recognitions answered {r.status_code}')
            return {'ok': False, 'error': ASSEMBLY_DOWN}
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
        _log(f'[INTEG] assembly recognitions failed: {e}')   # D78-2094
        return {'ok': False, 'error': ASSEMBLY_DOWN}


def assembly_give_points(email, points, message=''):
    """Admin action: give a member points.
    POST https://external.joinassembly.com/external/integrations/zapier/action/givePoints
    body {email, points (1-10000), message?}."""
    key = _real_key('ASSEMBLY_API_KEY')
    if not key:
        return {'ok': False, 'error': 'Assembly is not connected yet.'}   # D78-361
    try:
        pts = int(points)
    except (TypeError, ValueError):
        return {'ok': False, 'error': 'Type the amount as a number.'}
    if not (1 <= pts <= 10000):
        return {'ok': False, 'error': 'Pick an amount between 1 and 10000.'}
    try:
        r = http_requests.post('https://external.joinassembly.com/external/integrations/zapier/action/givePoints',
                               json={'email': email, 'points': pts, 'message': (message or '')[:500]},
                               headers=_assembly_headers(), timeout=10)
        body = r.json() if r.content else {}
        if r.status_code != 200:
            # D78-2094: Assembly's own words go to the log with its status.
            _log(f'[INTEG] assembly give answered {r.status_code}: {body.get("message") or ""}')
            return {'ok': False, 'error': 'Assembly did not take those points. Check the person and the amount, then try again.'}
        return {'ok': True, 'email': body.get('email') or email}
    except Exception as e:
        _log(f'[INTEG] assembly give failed: {e}')   # D78-2094
        return {'ok': False, 'error': ASSEMBLY_DOWN}


# ---------------------------------------------------------------------------
# ClickUp: task previews for attaching project context to a post
# ---------------------------------------------------------------------------

def clickup_task(task_id):
    key = _real_key('CLICKUP_API_KEY')
    if not key:
        return {'ok': False, 'error': 'ClickUp is not connected yet.'}   # D78-361
    tid = ''.join(ch for ch in (task_id or '') if ch.isalnum() or ch in '-_')
    if not tid:
        return {'ok': False, 'error': 'Paste the ClickUp task link first.'}
    try:
        r = http_requests.get('https://api.clickup.com/api/v2/task/' + tid,
                              headers={'Authorization': key}, timeout=8)
        if r.status_code != 200:
            # D78-2094: the status goes to the log; the person reads a sentence.
            _log(f'[INTEG] clickup task {tid} answered {r.status_code}')
            return {'ok': False, 'error': ('That ClickUp task was not found. Check the link.' if r.status_code == 404
                                           else 'ClickUp did not answer just now. Try again in a moment.')}
        t = r.json()
        return {'ok': True, 'task': {
            'id': t.get('id'), 'name': t.get('name'), 'url': t.get('url'),
            'status': ((t.get('status') or {}).get('status')),
            'assignees': [a.get('username') for a in (t.get('assignees') or [])],
            'due': t.get('due_date'),
        }}
    except Exception as e:
        _log(f'[INTEG] clickup task failed: {e}')   # D78-2094
        return {'ok': False, 'error': 'ClickUp did not answer just now. Try again in a moment.'}


# ---------------------------------------------------------------- calendar ----
# Google Calendar for BriteSide events (D5, Required 2026-08-23). Fully wired:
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


def _chicago_offset(local_iso):
    """The real UTC offset ('-05:00' or '-06:00') for a Chicago-local
    datetime - DST-aware, so freeBusy never asks about the wrong hour
    (D30-R1 F8: the hardcoded -06:00 was wrong from March to November)."""
    try:
        from zoneinfo import ZoneInfo
        from datetime import datetime
        dt = datetime.fromisoformat(local_iso[:16]).replace(tzinfo=ZoneInfo('America/Chicago'))
        off = dt.utcoffset()
        total = int(off.total_seconds())
        sign = '-' if total < 0 else '+'
        total = abs(total)
        return f'{sign}{total // 3600:02d}:{(total % 3600) // 60:02d}'
    except Exception:
        return '-06:00'


def _room_free(token, room_id, start, end):
    """Freebusy check so a room is never 'booked' only to bounce on the day."""
    r = http_requests.post('https://www.googleapis.com/calendar/v3/freeBusy',
                      headers={'Authorization': f'Bearer {token}'},
                      json={'timeMin': start, 'timeMax': end, 'items': [{'id': room_id}]},
                      timeout=15)
    r.raise_for_status()
    busy = r.json().get('calendars', {}).get(room_id, {}).get('busy', [])
    return not busy


def event_times(ev):
    """D78-1022: the Google Calendar start and end for a BriteSide event, and
    the window the room check asks about.

    - A timed event sends its local time with seconds ('2026-10-01T17:00:00')
      and names America/Chicago beside it. With no end it lasts one
      hour, counted from the real start (the old string surgery gave every
      end-less timed event a length of zero).
    - An all-day event stays all-day, the way the calendar feed carries it:
      {'date': ...}, with the end date EXCLUSIVE (the day after its last
      day), so a one-day event is not an empty range and Dec 31 ends Jan 1.
    """
    from datetime import date, datetime, timedelta
    st = (ev.get('start') or '')[:19]
    en = (ev.get('end') or '')[:19]
    if len(st) > 10:
        s_dt = datetime.fromisoformat(st)
        if len(en) > 10:
            e_dt = datetime.fromisoformat(en)
        elif len(en) == 10:
            # a timed start with a day-only end runs to the end of that day
            e_dt = datetime.fromisoformat(en + 'T23:59:00')
        else:
            e_dt = s_dt + timedelta(hours=1)
        if e_dt <= s_dt:
            e_dt = s_dt + timedelta(hours=1)
        fmt = '%Y-%m-%dT%H:%M:%S'
        return {'start': {'dateTime': s_dt.strftime(fmt), 'timeZone': 'America/Chicago'},
                'end': {'dateTime': e_dt.strftime(fmt), 'timeZone': 'America/Chicago'},
                'busy_from': s_dt.strftime(fmt), 'busy_to': e_dt.strftime(fmt)}
    d0 = date.fromisoformat(st[:10])
    d1 = date.fromisoformat(en[:10]) if len(en) >= 10 else d0
    if d1 < d0:
        d1 = d0
    after = d1 + timedelta(days=1)
    return {'start': {'date': d0.isoformat()}, 'end': {'date': after.isoformat()},
            'busy_from': d0.isoformat() + 'T00:00:00', 'busy_to': after.isoformat() + 'T00:00:00'}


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
        # CAL-FORMS: whose invite this is, so an edit that moves the corner
        # to another group (or to everyone) books it anew for its new people.
        'group_id': ev.get('group_id') or '',
    }
    if not token:
        return dict(intent, status='waiting: goes out once BriteSide is connected to Google Calendar')   # D78-1933
    when = event_times(ev)
    body = {
        'summary': ev['name'],
        'description': (ev.get('description') or '') + ('\n\nZoom link follows.' if ev.get('zoom') else ''),
        'location': ev.get('location') or '',
        'start': when['start'],
        'end': when['end'],
        'attendees': [{'email': e} for e in intent['invitees']],
    }
    room = ROOM_CALENDARS.get(ev.get('room') or '')
    if room:
        # The availability check must never kill event creation: a Google
        # hiccup (expired or half-configured credential) degrades to
        # "waiting" instead of a 500 (D7-21).
        try:
            room_ok = _room_free(token, room['id'], when['busy_from'] + _chicago_offset(when['busy_from']),
                                 when['busy_to'] + _chicago_offset(when['busy_to']))
        except Exception as e:
            _log(f'[CAL] room check failed: {e}')
            return dict(intent, status='waiting: the room is checked and booked once Google Calendar answers')   # D78-1933
        if not room_ok:
            return dict(intent, status=f"room busy: {room['name']} is taken then. Pick another time or room")
        body['attendees'].append({'email': room['id'], 'resource': True})
    # D78-1022: a group event books the CREATOR's calendar, by address. The
    # literal 'primary' named the service account's own calendar, which no
    # person ever opens.
    cal_id = COMPANY_CALENDAR_ID if not ev.get('group_id') else (ev.get('created_by') or 'primary')
    try:
        from urllib.parse import quote as _q
        r = http_requests.post(f'https://www.googleapis.com/calendar/v3/calendars/{_q(cal_id, safe="")}/events?sendUpdates=all',
                          headers={'Authorization': f'Bearer {token}'}, json=body, timeout=20)
        r.raise_for_status()
        # D79-37: the calendar the invite lives on is kept beside its id, so
        # an edit or a cancel later reaches the same Google event.
        return dict(intent, status='booked', google_event_id=r.json().get('id', ''), calendar_id=cal_id)
    except Exception as e:
        _log(f'[CAL] event create failed: {e}')
        return dict(intent, status='failed: ' + str(e)[:120])


# D79-37 and D79-05 (the two-way law, the half that sends): an edit or a
# cancel in BriteSide reaches the Google invite that went out for the event.
# The fields a person notices in their own calendar (the name, the start,
# the end, the place) go out with sendUpdates=all, so every invitee gets
# Google's own "event updated" notice, exactly as when the organizer edits
# the event in Google Calendar; a change to the description alone updates
# the invite quietly (sendUpdates=none), the way Google lets an organizer
# skip the email for a small fix. The other half of the law (changes made
# in Google coming back to BriteSide) is a pull of its own, built apart.
# CAL-FORMS: the invite's own choices are changes a person notices too (who
# is invited when it becomes in person only, the Zoom note, the room).
CAL_NOTICE_FIELDS = ('name', 'start', 'end', 'location', 'in_person', 'zoom', 'room')
CAL_WAITING_CHANGE = 'waiting: the change goes out once BriteSide is connected to Google Calendar'
CAL_WAITING_CANCEL = 'waiting: the cancellation goes out once BriteSide is connected to Google Calendar'
CAL_WAITING_ROOM = 'waiting: the room is checked and booked once Google Calendar answers'


def _event_calendar_id(ev, cal):
    """D79-37: the Google calendar an event's invite was booked on: the one
    stored at booking, or, for invites booked before it was stored, the
    same choice calendar_event_sync makes (the company calendar for a
    company event, the creator's own calendar for a group event)."""
    if cal.get('calendar_id'):
        return cal['calendar_id']
    if cal.get('calendar') == 'company' or not ev.get('group_id'):
        return COMPANY_CALENDAR_ID
    return ev.get('created_by') or 'primary'


def _google_when(part):
    """D79-37: an event_times start or end as a PATCH body names it. A PATCH
    merges nested fields, so the other form is cleared with null: moving an
    all-day event to a time (or back) would otherwise leave both a 'date'
    and a 'dateTime' on the Google event, which Google refuses."""
    if 'date' in part:
        return {'date': part['date'], 'dateTime': None, 'timeZone': None}
    return {'dateTime': part['dateTime'], 'timeZone': part.get('timeZone') or 'America/Chicago', 'date': None}


def _invite_moved(ev, cal):
    """CAL-FORMS: true when the invite that went out is for other people than
    the event is for now: its corner moved to another group or to everyone
    (the calendar or the group stored with the invite differs from the
    event's), or such a move is still owed to Google (`rebook`)."""
    if cal.get('rebook'):
        return True
    if cal.get('calendar') and cal['calendar'] != ('company' if not ev.get('group_id') else 'creator'):
        return True
    return 'group_id' in cal and (cal.get('group_id') or '') != (ev.get('group_id') or '')


def _invite_rebook(ev, cal, token, member_emails):
    """CAL-FORMS: an invite whose corner moved goes to its new people. The one
    that went out is cancelled for everyone it reached (DELETE with
    sendUpdates=all, Google's own notice, as calendar_event_cancel sends it)
    on the calendar it lives on, then calendar_event_sync books the event
    for its new group or for everyone, on the calendar that goes with it,
    the room checked again. When the old invite cannot be cancelled nothing
    new is booked: the status says the change did not reach the invite and
    `rebook` keeps the move owed to the next edit, so one event never holds
    two live invites."""
    from urllib.parse import quote as _q
    old_cal = cal.get('calendar_id') or (COMPANY_CALENDAR_ID if cal.get('calendar') != 'creator'
                                         else (ev.get('created_by') or 'primary'))
    try:
        r = http_requests.delete(
            'https://www.googleapis.com/calendar/v3/calendars/%s/events/%s?sendUpdates=all'
            % (_q(old_cal, safe=''), _q(cal['google_event_id'], safe='')),
            headers={'Authorization': f'Bearer {token}'}, timeout=20)
        if r.status_code not in (404, 410):   # already gone in Google counts as done
            r.raise_for_status()
    except Exception as e:
        _log(f'[CAL] moving the invite: cancelling the old one failed: {e}')
        return dict(cal, status='update failed: ' + str(e)[:120], rebook=True)
    return calendar_event_sync(ev, member_emails=member_emails)


def calendar_event_update(ev, changed=None, member_emails=None):
    """D79-37: keep the Google invite in step with an edited BriteSide event.

    `ev` is the event as stored after the edit (its `calendar` dict holds
    what calendar_event_sync stored); `changed` names the fields the edit
    really changed. Returns the new `calendar` dict to store, never raises
    past its own guard (the edit itself never fails on the calendar, D7-21):

    - Never booked (no google_event_id: created before the credential was
      on the server, a room that was taken, a failed first try): the edit is
      the moment to book it, through calendar_event_sync, so a new time can
      also free a room that was taken. Without the credential that answers
      the same waiting intent it stored at creation (CAL-FORMS: the edited
      in person, Zoom, room and group choices included).
    - Booked, no credential: the invite is kept and the status says the
      change goes out once Google Calendar is connected (a move to another
      group is kept owed, `rebook`).
    - Booked, its corner moved to another group or to everyone (CAL-FORMS,
      _invite_moved): booked anew for its new people (_invite_rebook).
    - Booked with the credential: PATCH the Google event (summary, start,
      end, location, and the description with its Zoom note) on the calendar
      it lives on. A booked room stays an attendee, so Google itself checks
      the room at the new time, as it does for an edit made in Google.
      CAL-FORMS: when the edit changes who is invited (a company event made
      in person only, or no longer) or the room, the invite's guests are read
      first and only the ones BriteSide manages move (the distribution groups
      and the room resources), so every reply and every guest an organizer
      added in Google stays; a new room is checked free first (_room_free) and
      joins only then. A room that is taken leaves the invite with no room and
      says so (`room busy`, the invite kept); a check Google does not answer
      leaves it waiting (CAL_WAITING_ROOM). The stored `invitees` and `room`
      say what the invite holds, so the next edit tries again.
    """
    cal = dict(ev.get('calendar') or {}) if isinstance(ev.get('calendar'), dict) else {}
    changed = set(changed or CAL_NOTICE_FIELDS)
    g_id = cal.get('google_event_id')
    if not g_id:
        return calendar_event_sync(ev, member_emails=member_emails)
    token, tok_err = _google_token(['https://www.googleapis.com/auth/calendar'])
    if not token:
        _log(f'[CAL] event update waiting, not connected: {tok_err}')
        out = dict(cal, status=CAL_WAITING_CHANGE)
        if 'group_id' in changed:
            out['rebook'] = True
        return out
    if 'group_id' in changed or _invite_moved(ev, cal):
        return _invite_rebook(ev, cal, token, member_emails)
    notice = 'all' if changed & set(CAL_NOTICE_FIELDS) else 'none'
    try:
        from urllib.parse import quote as _q
        url = ('https://www.googleapis.com/calendar/v3/calendars/%s/events/%s'
               % (_q(_event_calendar_id(ev, cal), safe=''), _q(g_id, safe='')))
        auth = {'Authorization': f'Bearer {token}'}
        when = event_times(ev)
        body = {
            'summary': ev.get('name') or '',
            'location': ev.get('location') or '',
            'description': (ev.get('description') or '') + ('\n\nZoom link follows.' if ev.get('zoom') else ''),
            'start': _google_when(when['start']),
            'end': _google_when(when['end']),
        }
        out = dict(cal)
        room_status = ''
        want_inv = None if ev.get('group_id') else list(INVITE_GROUPS_IN_PERSON if ev.get('in_person') else INVITE_GROUPS_ALL)
        want_room = ev.get('room') or ''
        room_moves = want_room != (cal.get('room') or '')
        if room_moves or (want_inv is not None and sorted(want_inv) != sorted(cal.get('invitees') or [])):
            r0 = http_requests.get(url, headers=auth, timeout=20)
            if r0.status_code in (404, 410):
                _log(f'[CAL] event update found no Google event {g_id}: {r0.status_code}')
                return dict(cal, status='gone: the Google Calendar event was deleted there')
            r0.raise_for_status()
            rooms = set(rc['id'] for rc in ROOM_CALENDARS.values())
            keep_room = ROOM_CALENDARS[want_room]['id'] if (want_room in ROOM_CALENDARS and not room_moves) else ''
            guests = []
            for a in ((r0.json() or {}).get('attendees') or []):
                em = str((a or {}).get('email') or '').lower()
                if em in rooms and em != keep_room:
                    continue
                if want_inv is not None and em in INVITE_GROUPS_ALL and em not in want_inv:
                    continue
                guests.append(a)
            there = set(str((a or {}).get('email') or '').lower() for a in guests)
            guests += [{'email': em} for em in (want_inv or []) if em not in there]
            room_on = want_room if keep_room else ''
            room = ROOM_CALENDARS.get(want_room) if room_moves else None
            if room:
                try:
                    free = _room_free(token, room['id'], when['busy_from'] + _chicago_offset(when['busy_from']),
                                      when['busy_to'] + _chicago_offset(when['busy_to']))
                except Exception as e:
                    _log(f'[CAL] room check failed on an edit: {e}')
                    free = None
                if free:
                    guests.append({'email': room['id'], 'resource': True})
                    room_on = want_room
                elif free is False:
                    room_status = f"room busy: {room['name']} is taken then. Pick another time or room"
                else:
                    room_status = CAL_WAITING_ROOM
            body['attendees'] = guests
            out['invitees'] = want_inv if want_inv is not None else cal.get('invitees')
            out['room'] = room_on
            notice = 'all'
        r = http_requests.patch(url + '?sendUpdates=' + notice, headers=auth, json=body, timeout=20)
        if r.status_code in (404, 410):
            # Someone deleted the invite in Google Calendar. It is never
            # quietly re-created (that would re-invite everyone to an event
            # an organizer removed on purpose); the status says so.
            _log(f'[CAL] event update found no Google event {g_id}: {r.status_code}')
            return dict(cal, status='gone: the Google Calendar event was deleted there')
        r.raise_for_status()
        out.update(status=room_status or 'booked', updated_at=_utc_stamp(), zoom=bool(ev.get('zoom')),
                   group_id=ev.get('group_id') or '')
        return out
    except Exception as e:
        _log(f'[CAL] event update failed: {e}')
        return dict(cal, status='update failed: ' + str(e)[:120])


def calendar_event_cancel(ev):
    """D78-2155: cancelling a BriteSide event cancels its Google invite for
    everyone (DELETE with sendUpdates=all, Google's own cancellation
    notice). Cancelling used to leave the invite standing in every
    invitee's calendar, so people could still turn up to a gathering that
    was called off. Returns the `calendar` dict to store, or None when no
    invite ever went out (nothing to take back)."""
    cal = dict(ev.get('calendar') or {}) if isinstance(ev.get('calendar'), dict) else {}
    g_id = cal.get('google_event_id')
    if not g_id:
        return None
    token, tok_err = _google_token(['https://www.googleapis.com/auth/calendar'])
    if not token:
        _log(f'[CAL] event cancel waiting, not connected: {tok_err}')
        return dict(cal, status=CAL_WAITING_CANCEL)
    try:
        from urllib.parse import quote as _q
        r = http_requests.delete(
            'https://www.googleapis.com/calendar/v3/calendars/%s/events/%s?sendUpdates=all'
            % (_q(_event_calendar_id(ev, cal), safe=''), _q(g_id, safe='')),
            headers={'Authorization': f'Bearer {token}'}, timeout=20)
        if r.status_code not in (404, 410):   # already gone in Google counts as done
            r.raise_for_status()
        return dict(cal, status='cancelled', updated_at=_utc_stamp())
    except Exception as e:
        _log(f'[CAL] event cancel failed: {e}')
        return dict(cal, status='cancel failed: ' + str(e)[:120])


def _utc_stamp():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
