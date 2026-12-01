"""BriteCo around the web, kept live: every feature OF BriteCo and its people elsewhere on the web
(FEED-LIVE, D78-3116 to D78-3119). Never brite.co's own pages, no AI and no tokens anywhere.

Required 2026-11-14: the featured web items are live, read with no AI tokens in the app, never outdated, and none is
missed. Required 2026-11-15: the app's operations never affect or skew the statistics of visits to the BriteCo site; only
features of BriteCo elsewhere are shown, never BriteCo's own website content; and the people who count are everyone who
represents BriteCo, and anyone else who brings BriteCo's presence to a piece.

Sources (FEATURED_FEEDS blank: these; 'off': none, as every sandbox and gate runs; otherwise its
comma-separated RSS or Atom addresses are followed beside these, Google Alerts' feeds among them):
    news       Google News' public RSS search, no key: "BriteCo" with the jewelry and insurance words
               (Google matches them in the whole article), and every person on the roster with "BriteCo",
               a few names to a query, built from the employees collection and rebuilt when it changes
    trade      the jewelry and insurance trade press's own RSS (TRADE); a publication whose address does
               not answer as a feed is found again from the alternate link in its own page head
    podcasts   Apple's iTunes Search API (podcastEpisode, no key): "BriteCo", and each roster person
               with "BriteCo" in turn
Slots that switch on by themselves when their key is set: YouTube search for others' videos about
BriteCo (YOUTUBE_API_KEY, every 20 minutes: the Data API's free quota) and PodcastIndex
(PODCASTINDEX_API_KEY and PODCASTINDEX_API_SECRET). Google Alerts' feeds need an account owner to make
them (then FEATURED_FEEDS).

Never BriteCo's own social media accounts (featlive3c; Required 2026-11-15): its YouTube channel, its
Pinterest board, its Facebook Page, its Instagram, its LinkedIn page, its TikTok and its X account
(OWN_ACCOUNTS, each by its hosts and the path it lives under) get the brite.co rule below. No source reads
one (the earlier build's channel feed, its WebSub subscription and the board's feed are gone), and an item
whose page, publisher or YouTube channel is one of them is dropped at every source's door, never stored, the
YouTube search's results by BriteCo's own channel among them; each pass, and each hub's push, that drops any
logs how many (featlive3d). BriteSide stores none of them: the second one-time removal below deletes every
row of them it ever stored.

What counts, by rules (judge), never by AI: an item that names BriteCo with a jewelry or insurance word,
or BriteCo with anyone on the roster; a Google result is trusted for the words Google matched in the whole
article (its query names them); a trade publication's item counts when it names BriteCo or anyone on the
roster (the publication is the context). Another company called Brite or BriteCo (OTHER_BRITECO:
BriteCo Lighting, Brite Co. Ltd and the like) is never a feature, and neither is BriteCo's own site.
Editors hide any item (DELETE /api/featured/<id>); a hidden one stays hidden.

Never brite.co (Required 2026-11-15): no request of this module ever goes to brite.co or any
BriteCo-owned host (OWN_DOMAINS) or to one of BriteCo's own accounts (OWN_ACCOUNTS), checked before any
lookup, on every redirect hop, for every picture and for robots.txt itself; an item whose exact page or
publisher is there is never stored, so it is never shown or linked, and a picture there is never read (the
item keeps no picture). A host is read as the resolver and the browser read it (norm_host: its escapes,
IDNA, so a fullwidth or ideographic-stop spelling of brite.co is brite.co), and a link that only wraps
another page (Google's redirect, a Google News id, Google AMP and the AMP caches, Google Translate's proxy,
a known redirector) is judged by the page it opens (direct). A short link (SHORT_HOSTS) hides where it
goes, so it is never taken: the editors' door refuses one and a synced item on one is set aside. Every
request names the robot by its user agent alone (UA, BriteSideBot/1.0: as required, it carries no contact line, no
address, no mailbox and no URL) and obeys
each host's robots.txt (RFC 9309, read once a day per host): a path it disallows is never read, and the
editors read which source it holds back. Every stored link loses its tracking and affiliate parameters
(TRACKING). The link preview (app.py GET /api/media/og-preview) reads through the same robot.

BriteCo's own tools under brite.co (OWN_TOOLS: BriteShadow on briteshadow.brite.co; TOOLS-EXEMPT, Required 2026-11-16)
are not its website, so BriteSide may link to them, and tool_link
names one for the places that link an address (app.py own_link_refusal: the newsletter's boxes, its issue and its
drafts; the link preview, which takes a tool's address without opening it). A tool is never a feature and nothing reads
one, so this module still holds every tool host as BriteCo's own (is_own, own_link): never asked, never stored, never a
featured card's link, and the editors' door refuses one in words that name it.

Every fetch keeps one wall-clock deadline (FETCH_DEADLINE, robots.txt inside it): the name, the connection
and the headers are read in a worker the caller stops waiting for at the deadline, and the socket is shut
the moment it passes, so a host that drips its answer a byte at a time never holds the poller.

Real time and never missing one: each source is asked again at most a minute apart with its own
validators (a 304 writes nothing), each host at its own polite pace (HOST_GAP, a robots.txt Crawl-delay,
a Retry-After); a feed that names a public WebSub hub for itself pushes once the app has its public address
(PUBLIC_BASE_URL). A new item moves t.featured, so every open feed shows it on its next beat.
A Google News search that was away longer than CATCHUP_AFTER asks for everything since its last success;
each search re-checks its last 30 days once a day (late-indexed items) and reads the past 12 months once,
month by month (each waiting window stored as a map {from, to, kind}: Firestore holds no array directly
inside an array); a window Google answers full (GN_CAP) is cut in two until each half fits. One item per
cleaned link (the document id is a hash of its key), and the same story syndicated on several sites shows
once: a direct page replaces a Google News redirect to it.

Pictures are copied once into BriteSide's own storage (the media bucket, as uploads are, on a server
with Cloud Storage; a folder beside the local store otherwise, served at /api/media/featured/<name>),
through the same wall, at most PICTURE_MAX_BYTES, a still JPEG, PNG or WebP re-encoded by the upload's
own pass; a view never loads a picture from its source.

Exactly one poller (unchanged from featlive2): every serving process starts one waiting thread on its
first request, never at import (the debug reloader's watching parent, a tool importing app.py and
gunicorn's master never poll), and only the lease holder polls: a Firestore transaction on
featured_sync/lease across workers and instances, an OS file lock beside the local store. Cloud
Scheduler's POST /api/jobs/featured-sync runs one pass under the same lease; on Firestore the holder
stamps the lease when it starts a pass (TICK_WRITE), and the job takes over a lease whose holder has not
started one for TAKEOVER_IDLE (an instance whose CPU sleeps between requests). No fetch of the poller runs
in a request. On the local store a pass's writes go out in one batch, so the file is saved once a pass.

A dev tool's run holds the poller still (REL-SMOKE, the zip for Dylanne, 2026-11-21): app.py's POST
/api/dev/featured-poller (DEV_AUTH_MODE and this machine only) calls pause(secs), after which no pass starts
(tick() reads the hold under the pass lock) and which returns once a pass already going has ended and saved, so
nothing of the poller writes the store until resume() or the hold runs out; the tool renews it while it runs, so
one that dies leaves the poller still for minutes, never for good. The log says when the poller holds still
and when it runs again. The smoke suite holds it for its run: on START-HERE's own settings (FEATURED_FEEDS
blank, as on every receiver's copy) the poller rewrites featured_sync/state as it goes, and the suite proves
the store byte for byte.

The one-time removal (Required 2026-11-15): the first pass of a holder on this code
copies the local store's file beside it first (<store>.pre-nobrite1-<stamp>.json; nothing is removed when
the copy fails), then deletes every featured_web row whose link is on a BriteCo-owned host or that came
from the brite.co sources of the earlier build, and the featured_sync documents and state those sources
kept; the rows kept are judged by the rules above, and a row the earlier build read from BriteCo's own
YouTube channel or Pinterest board, or one linking to any of BriteCo's own accounts, is set aside: it keeps
its words and its link, and it is never shown (featlive3c: a stored link to an account loses nothing else).
Those two sources' state goes with the brite.co sources'. featured_sync/migrations records it, so it runs
once, and the synced half of GET /api/featured waits for that record, so no row an earlier build wrote is
ever shown unjudged. The local store takes it in one batch (one save); on Firestore a moved row is written
before its old copy goes, and the counts carry across a rerun after a kill.

The second one-time removal (featlive3d; Required 2026-11-15: BriteSide never opens, stores or links to BriteCo's own
social media accounts, and the stored brite.co rows are removed): right after the first, in the same
pass of the lease holder, every featured_web row whose page, publisher or channel is BriteCo's own (a page on brite.co
or on one of its accounts, a news piece BriteCo's own site published, a row of the earlier build's sources on its
channel and board, a row the first removal set aside as BriteCo's own: _own_row) and every piece entered by hand whose
page is (_own_hand) is deleted through the app's own data layer: the 36 rows of BriteCo's YouTube channel and
Pinterest board the first removal set aside, and the pieces entered by hand on BriteCo's LinkedIn page and on
brite.co. The local store's file is copied beside it first (<store>.pre-noaccounts1-<stamp>.json); nothing changes
when that copy fails (asked again after 10 minutes). featured_sync/migrations.noaccounts1 records it, so it runs once
(the debug reloader's watching parent never polls, so never runs it); the log names the counts and the copy. The local
store takes it in one batch (one save); on Firestore in batches of 400, the counts so far riding in each, so a kill
between two batches and a rerun end with the clean run's counts.

Collections:
    featured_web/{fw<hash>}      one item: status live | hidden (an editor) | rejected (the rules) | dup
                                 (the same story elsewhere)
    featured_sync/state          each source's validators, seen ids, last answer, pending windows
    featured_sync/window         the newest WINDOW live items: GET /api/featured reads them in one read
    featured_sync/hand-pictures  the copies of the pictures named by items entered by hand
    featured_sync/migrations     the one-time removals' records (nobrite1, then noaccounts1)
    featured_sync/lease          the poller's lease (Firestore only)
"""
import atexit
import base64
import contextvars
import hashlib
import hmac
import html as _html
import ipaddress
import json
import os
import re
import shutil
import socket as _socket
import threading
import time
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, unquote, unquote_plus, urlencode, urljoin, urlsplit, urlunsplit

import requests as _http

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - not a Unix: the process lock alone holds the local store
    _fcntl = None

try:
    from google.cloud import firestore as _firestore
except Exception:  # pragma: no cover - firestore is in requirements
    _firestore = None

from backend import devstore

_fx = _firestore if _firestore is not None else devstore

_deps = {}   # firestore_client, safe_print, public_addresses, pinned_adapter, peer_is_public, live, secret_key,
             # public_base, require_job_secret, gcs_client, media_bucket, detect_mime, optimize_image, pixel_refusal,
             # is_animated

WEB = 'featured_web'
STATE = 'featured_sync'
# The robot's name (RFC 9309's product token) and its user agent: one constant each, on every request. The user agent
# is the name alone: no contact line, no brite.co address, no mailbox, no URL (Required 2026-11-15).
BOT = 'BriteSideBot'
UA = BOT + '/1.0'
# BriteCo's own hosts, with every subdomain: never fetched, never stored, never linked (Required 2026-11-15).
# brite.co is BriteCo's only web address (Required 2026-11-15).
OWN_DOMAINS = ('brite.co',)
# BriteCo's own YouTube channel, by its id (YouTube's search names a video's channel by it)
CHANNEL = 'UCrPdDfZ6Sk6H3GqzTCpsyyQ'
# BriteCo's own social media accounts get the brite.co rule (featlive3c; Required 2026-11-15:
# BriteCo has no other web address, and its social media is measured too): never asked, never
# stored, never linked, and no source of the robot reads one. Each: the name an editor reads, its hosts (a pattern on
# the host as norm_host reads it) and the paths it lives under (its first path segments, read without their case; a
# segment 'x_*' is one that starts 'x_', as LinkedIn names a page's post posts/<page>_<words>), and the parameters
# that name it on any of its paths (a YouTube channel's feed and its WebSub topic carry channel_id).
OWN_ACCOUNTS = (
    ("BriteCo's YouTube channel", r'(?:www\.|m\.|music\.)?youtube\.com',
     ('@britecoinsurance', 'channel/' + CHANNEL), (('channel_id', CHANNEL),)),
    ("BriteCo's Pinterest", r'(?:[a-z]{2}\.|www\.)?pinterest\.(?:com|[a-z]{2}|co\.[a-z]{2}|com\.[a-z]{2})',
     ('britecoinsurance',), ()),
    ("BriteCo's Facebook Page", r'(?:www\.|m\.|mbasic\.|web\.|touch\.|mobile\.|business\.)?(?:facebook|fb)\.com',
     ('britecoinsurance', 'pg/britecoinsurance'), ()),
    ("BriteCo's Instagram", r'(?:www\.|m\.)?instagram\.com|(?:www\.)?instagr\.am', ('brite.co',), ()),
    ("BriteCo's LinkedIn page", r'(?:[a-z]{2,3}\.|www\.|m\.)?linkedin\.com', ('company/briteco', 'posts/briteco_*'), ()),
    ("BriteCo's TikTok", r'(?:www\.|m\.)?tiktok\.com', ('@brite.co',), ()),
    ("BriteCo's X account", r'(?:www\.|mobile\.|m\.)?(?:x|twitter)\.com', ('brite_co',), ()),
)
_ACCOUNTS = tuple((name, re.compile(r'^(?:%s)$' % hosts), tuple(tuple(p.lower().split('/')) for p in paths),
                   tuple((k.lower(), v.lower()) for k, v in params)) for name, hosts, paths, params in OWN_ACCOUNTS)
# BriteCo's own TOOLS under brite.co are not its website (TOOLS-EXEMPT; Required 2026-11-16:
# BriteCo's own tools on brite.co, like BriteShadow, may be linked): BriteSide may link to one (tool_link: the newsletter's boxes and links, a profile's door), and
# nothing ever reads one. A tool is never a feature, so to the robot each stays a BriteCo host (is_own, own_link): never
# asked for anything, never stored, never a featured card's link. Each: the name a person reads and its host, every host
# under it included. These are the tools the app already links: BriteShadow, whose Request to shadow door opens
# briteshadow.brite.co (index.html BRITESHADOW_REQUEST_URL). BriteRewards lives on Assembly's own site, outside brite.co;
# BriteAcademy has no address yet and joins this list with the address its door first opens.
OWN_TOOLS = (('BriteShadow', 'briteshadow.brite.co'),)
# A news publisher by these names is BriteCo's own site (its press page), never a feature of it
OWN_NAMES = ('briteco', 'brite co', 'brite.co', 'briteco insurance', 'briteco jewelry insurance', 'briteco news',
             'briteco research', 'briteco blog', 'briteco inc')
ENDPOINTS = {'gnews': 'https://news.google.com/rss/search', 'itunes': 'https://itunes.apple.com/search',
             'ytapi': 'https://www.googleapis.com/youtube/v3/search',
             'podindex': 'https://api.podcastindex.org/api/1.0/search/byperson'}
_EP = dict(ENDPOINTS)          # the harness points these at its stand-in; the product never changes them

EVERY = 60                     # seconds between two asks of a source (the most, while it answers)
EVERY_FAST = 30                # once a source has answered a conditional ask with 304
EVERY_ROTATE = 20              # a source that asks for one roster person at a time
EVERY_YT = 1200                # YouTube search: the Data API's free quota (100 units a search, 10,000 a day)
EVERY_PI = 300                 # PodcastIndex
EVERY_ROBOTS = 3600            # a source its robots.txt holds back is looked at again this often
BACKOFF_MAX = 300              # a failing source is asked again at most this far apart
RETRY_AFTER_MAX = 3600
# Each host's own pace: at least this many seconds between two requests to it (a Crawl-delay or a
# Retry-After can only lengthen it). Google News carries several searches, each still about a minute apart.
HOST_GAP = {'news.google.com': 5.0, 'itunes.apple.com': 15.0, 'www.googleapis.com': 2.0, 'api.podcastindex.org': 4.0}
GAP_DEFAULT = 2.0
ALARM_SECS = 900               # 15 failing or silent minutes, then the editors' alarm
STALE_AFTER = 900              # no answer written for this long: the job itself has stopped
HEARTBEAT = 3600               # a source's answer is written when it changes, else at most this often (the local store,
                               # whose one process answers the editors from its own memory: each write saves the whole file)
HEARTBEAT_SHARED = 120         # on Firestore, where an editor's request may land on a process that is not polling
LEASE_SECONDS = 90
LEASE_RENEW = 30
LEASE_RETRY = 30               # a process without the lease asks for it again this often (a Firestore transaction)
LEASE_RETRY_LOCAL = 2          # on the local store the file lock costs nothing to ask for
WINDOW = 200                   # the newest live items GET /api/featured hands out (the feed's seen ledger holds 200)
SEEN_MAX = 300
GN_CAP = 100                   # Google News answers at most this many items to one search
GN_WORDS = 26                  # words in one people search (Google reads about 32 in all)
CATCHUP_AFTER = 20 * 3600      # a search away longer than this asks for everything since its last success
RECHECK_EVERY = 86400          # each search's last RECHECK_DAYS again, once a day (late-indexed items)
RECHECK_DAYS = 30
BACKFILL_MONTHS = 12           # once: the past year of features, month by month
WINDOWS_MAX = 60               # windows one source keeps waiting at most
STORY_DAYS = 14                # the same story on another site within this many days shows once
ROSTER_TTL = 1800              # the roster is read again at most this often
BUDGET = 20                    # seconds of work in one pass of the thread
JOB_BUDGET = 40                # one pass of the scheduler's job (gunicorn's timeout is 120)
CONNECT_TIMEOUT = 5
READ_TIMEOUT = 10
FETCH_DEADLINE = 20
MAX_HOPS = 3
ROBOTS_HOPS = 5                # RFC 9309: at least five redirects for robots.txt
ROBOTS_CAP = 512 * 1024        # RFC 9309: at least 500 KiB of a robots.txt is read
ROBOTS_TTL = 86400             # RFC 9309: a robots.txt is kept at most a day
ROBOTS_RETRY = 600             # an unreachable robots.txt means no reading at all, asked again this often
JSON_CAP = 2 * 1024 * 1024
HEAD_CAP = 1024 * 1024         # a publication's page head, read to find its feed
PICTURE_MAX_BYTES = 5 * 1024 * 1024
PICTURE_TYPES = ('image/jpeg', 'image/png', 'image/webp')
PICTURES_PER_PASS = 6
PICTURES_EVERY = 30            # the waiting pictures are looked for at most this often when nothing new came
PICTURE_TRIES = 3
PUSH_MAX_BYTES = 256 * 1024    # a WebSub delivery (YouTube's are about 2 KB)
WEBSUB_LEASE = 432000          # five days, asked of the hub; renewed a day before it ends
WEBSUB_WAIT = 600              # a subscription asked for and not verified is asked again after this
URL_MAX = 500                  # an address longer than this is never taken (the card could not open it whole)
PREVIEW_DEADLINE = 10          # a link preview's whole read (app.py GET /api/media/og-preview), robots.txt included
TAKEOVER_IDLE = 45             # Firestore: the scheduler's job takes a lease whose holder started no pass this long
TICK_WRITE = 10                # Firestore: the holder stamps the lease when it starts a pass, at most this often
MIGRATION = 'nobrite1'
# featlive3d: the second one-time removal, of every stored row of BriteCo's own (its accounts and brite.co), the pieces
# entered by hand among them; it runs once, after the first
OWN_MIGRATION = 'noaccounts1'
LEGACY_OWN_SOURCES = ('brite', 'sitemap')   # featlive2's brite.co sources, removed by the one-time removal
# The earlier build's sources on BriteCo's own accounts (featlive3c): their rows are set aside by the first removal and
# deleted by the second (featlive3d), and their state goes
LEGACY_ACCOUNT_SOURCES = {'youtube': "BriteCo's YouTube channel", 'pinterest': "BriteCo's Pinterest"}
# What the first removal wrote as the why of a row it set aside as BriteCo's own: an account's name, or BriteCo's own
# site (a news piece BriteCo's own site published); the second removal deletes those rows (featlive3d)
OWN_WHYS = frozenset([name for name, _h, _p, _k in OWN_ACCOUNTS] + list(LEGACY_ACCOUNT_SOURCES.values())
                     + ["BriteCo's own site"])

# Tracking and affiliate parameters, as one list: every stored link loses them (Required 2026-11-15).
TRACKING_PREFIXES = ('utm_', 'hsa_', 'pk_', 'mtm_', 'piwik_')
TRACKING = frozenset((
    'gclid', 'gclsrc', 'gbraid', 'wbraid', 'gad_source', 'dclid', 'fbclid', 'msclkid', 'yclid', 'ttclid', 'twclid',
    'igshid', 'igsh', 'li_fat_id', 'mc_cid', 'mc_eid', '_hsenc', '_hsmi', '__hstc', '__hssc', '__hsfp', 'hsctatracking',
    'mkt_tok', 'ref', 'ref_src', 'ref_url', 'referrer', 'aff', 'aff_id', 'affid', 'affiliate', 'affiliate_id',
    'irclickid', 'irgwc', 'clickid', 'click_id', 'cjevent', 'cjdata', 'awc', 'sscid', 'partner', 'partner_id', 'ranmid',
    'raneaid', 'ransiteid', '_ga', '_gl', 'oly_anon_id', 'oly_enc_id', 'rb_clickid', 's_cid', 'vero_conv', 'vero_id',
    'wickedid', 'spm', 'si', 'feature', 'oc', 'ved', 'usg', 'ei', 'uo', 'at', 'ct', 'emc', 'cmpid', 'icid', 'ncid',
    'sr_share', 'trk', 'trkcampaign', 'srsltid'))

# The rules' words. BriteCo as a name (a possessive too) or as its address in words; the jewelry and
# insurance context (required: jewelry, insurance, watch, engagement); another company of the name.
BRITECO = re.compile(r"(?<![\w.])brite(?:[\s-]?co|\.co)(?![\w-])", re.I)
CONTEXT = re.compile(r"(?<!\w)(jewel\w*|insur\w*|ring|rings|engagement\w*|diamond\w*|gem|gems|gemstone\w*|watch|watches|"
                     r"timepiece\w*|wedding\w*|bridal|brides?|grooms?|appraisal\w*|carat\w*|karat\w*|heirloom\w*)(?!\w)", re.I)
OTHER_BRITECO = re.compile(r"(?<![\w.])brite[\s-]?co\.?,?\s+(?:lighting|lights?|led|electric(?:al)?|cleaning|cleaners?|painting|"
                           r"painters?|plumbing|construction|builders?|signs?|solar|pools?|windows?|janitorial|computers?|"
                           r"chemicals?|industries|ltd|limited|gmbh|pty|sdn|bhd|pvt|s\.?a\.?(?!\w))(?!\w)", re.I)
# WordPress's line under every post of a site's feed, naming BriteCo's own site: brite.co's own article, reposted
# (a site that pins or reposts BriteCo's blog posts carries it), never a feature (Required 2026-11-15)
REPOST = re.compile(r"\bappeared first on\s+(?:the\s+)?brite(?:[\s-]?co|\.co)(?![\w-])", re.I)
# What a card never shows: a run of hashtags closing a text, and a web address (a link, or a domain with its path)
_HASHTAGS_END = re.compile(r"(?:\s*#[^\W\d_]\w*)+\s*$")
_ADDRESS = re.compile(r"(?:https?://|www\.)\S+|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,6}/\S*", re.I)
_SENT_END = re.compile(r"[.!?\u2026]+(?=\s|$)")
# The Google News search for BriteCo in context: Google reads the words in the whole article.
CONTEXT_QUERY = ('"BriteCo" (jewelry OR jewellery OR jeweler OR insurance OR insurer OR insurtech OR engagement '
                 'OR diamond OR ring OR watch OR wedding)')

# The trade press: (id, name, its page, its feed when known; else the feed its page names is found)
TRADE = (
    ('nationaljeweler', 'National Jeweler', 'https://www.nationaljeweler.com/', ''),
    ('jck', 'JCK', 'https://www.jckonline.com/', 'https://www.jckonline.com/feed/'),
    ('rapaport', 'Rapaport', 'https://rapaport.com/', 'https://rapaport.com/feed/'),
    ('instore', 'InStore', 'https://instoremag.com/', 'https://instoremag.com/feed/'),
    ('watchpro', 'WatchPro', 'https://www.watchpro.com/', 'https://www.watchpro.com/feed/'),
    ('professionaljeweller', 'Professional Jeweller', 'https://www.professionaljeweller.com/',
     'https://www.professionaljeweller.com/feed/'),
    ('insurancejournal', 'Insurance Journal', 'https://www.insurancejournal.com/', ''),
    ('coverager', 'Coverager', 'https://coverager.com/', 'https://coverager.com/feed/'),
)
# Short links hide the page they open (it could be brite.co), so none is ever taken: the editors' door refuses one
# and a synced item on one is set aside (briteside-security, 2026-11-15). youtu.be is read as its video, never asked.
SHORT_HOSTS = frozenset((
    'bit.ly', 'bitly.com', 'j.mp', 't.co', 'ow.ly', 'buff.ly', 'lnkd.in', 'tinyurl.com', 'goo.gl', 'g.co', 'goo.gle',
    'dlvr.it', 'trib.al', 'fb.me', 'is.gd', 'v.gd', 'rebrand.ly', 'cutt.ly', 'rb.gy', 'shorturl.at', 'tiny.cc', 'bl.ink',
    'ift.tt', 'hubs.ly', 'hubs.la', 'mailchi.mp', 'eepurl.com', 'amzn.to', 'a.co', 'apple.co', 'spoti.fi', 'pin.it',
    'smarturl.it', 'lnk.to', 'msft.it', 'qr.ae', 'tr.im', 'su.pr', 'shor.by', 'snip.ly'))
# Redirectors whose address carries the page they open in one parameter (host, path, the parameters; a path of ''
# is any path): the page is what is judged and stored.
REDIRECTORS = (
    (re.compile(r'^(?:l|lm|m|www)\.facebook\.com$'), '/l.php', ('u',)),
    (re.compile(r'^(?:www\.)?linkedin\.com$'), '/redir/redirect', ('url',)),
    (re.compile(r'^(?:[\w-]+\.)?safelinks\.protection\.outlook\.com$'), '/', ('url',)),
    (re.compile(r'^(?:www\.)?youtube\.com$'), '/redirect', ('q',)),
    (re.compile(r'^slack-redir\.net$'), '/link', ('url',)),
    (re.compile(r'^out\.reddit\.com$'), '', ('url',)),
)
# The public WebSub hubs a feed may name for itself (YouTube's, and the two the WordPress WebSub plugin offers).
KNOWN_HUBS = ('pubsubhubbub.appspot.com', 'pubsubhubbub.superfeedr.com', 'websubhub.com')
# Where a feed may redirect beside its own site: the two feed services publications still use.
FEED_HOSTS = ('feeds.feedburner.com', 'feedproxy.google.com')
GROUPS = (('news', 'News'), ('trade', 'Trade press'), ('podcasts', 'Podcasts'), ('alerts', 'Google Alerts'),
          ('more', 'More feeds'), ('ytsearch', 'YouTube search'), ('podindex', 'PodcastIndex'))
# WordPress's own line under every feed excerpt, never a summary
_WP_FOOTER = re.compile(r'\s*The post .{1,300}? appeared first on .{1,120}?\.?\s*$')   # a site's name or its address
_TITLE_SEPS = (' - ', ' | ', ' %s ' % chr(0x2013), ' %s ' % chr(0x2014), ' \u00b7 ', ' : ')   # the dashes built at run time
FEED_ACCEPT = 'application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.1'


def _key(name):
    v = (os.environ.get(name) or '').strip()
    return '' if (not v or '...' in v) else v


def _extra_feeds():
    """FEATURED_FEEDS' own addresses, followed beside the built-in sources (a Google Alerts feed among them)."""
    raw = (os.environ.get('FEATURED_FEEDS') or '').strip()
    if not raw or '...' in raw or raw.lower() in ('off', 'none', 'no', 'false', '0'):
        return []
    out = []
    for url in [u.strip() for u in raw.split(',') if u.strip()][:20]:
        h = host_of(url)
        if not h or urlsplit(url).scheme not in ('http', 'https'):
            continue
        if is_own(h) or site_link(url):
            print('[FEATURED] FEATURED_FEEDS names %s, a BriteCo site: never followed (brite.co is never read)' % h)
            continue
        acct = own_account(url)
        if acct:
            # featlive3c: BriteCo's own accounts are never read (Required 2026-11-15), a feed of one included
            print("[FEATURED] FEATURED_FEEDS names %s, one of BriteCo's own accounts: never followed" % acct)
            continue
        alerts = h == 'www.google.com' and urlsplit(url).path.startswith('/alerts/feeds/')
        out.append({'id': 'x' + hashlib.sha1(url.encode()).hexdigest()[:8], 'group': 'alerts' if alerts else 'more',
                    'name': 'Google Alerts' if alerts else h, 'type': 'feed', 'url': url, 'kind': 'article', 'label': '',
                    'rule': 'query' if alerts else 'text'})
    return out


def _sources_from_env():
    raw = (os.environ.get('FEATURED_FEEDS') or '').strip().lower()
    if raw in ('off', 'none', 'no', 'false', '0'):
        return [], True
    out = [{'id': 'gn-briteco', 'group': 'news', 'name': 'Google News: BriteCo', 'type': 'gnews', 'q': CONTEXT_QUERY,
            'rule': 'query', 'kind': 'article', 'label': ''}]
    out += [{'id': 'trade-' + tid, 'group': 'trade', 'name': name, 'type': 'feed', 'url': feed, 'site': site,
             'rule': 'trade', 'kind': 'article', 'label': name} for tid, name, site, feed in TRADE]
    # featlive3c: no source on BriteCo's own accounts (its YouTube channel and its WebSub subscription, its Pinterest
    # board): they are never read (Required 2026-11-15); the YouTube search for others' videos stays a keyed slot
    out += [{'id': 'apple-briteco', 'group': 'podcasts', 'name': 'Apple Podcasts: BriteCo', 'type': 'itunes',
             'term': 'BriteCo', 'rule': 'text', 'kind': 'podcast', 'label': ''}]
    out += _extra_feeds()
    return out, False


# ---------------------------------------------------------------- plumbing --

def _db():
    return _deps.get('firestore_client')


def _log(text):
    (_deps.get('safe_print') or print)(text)


_SAID = {}


def _log_change(key, text):
    """One log line when something changes, never one per pass."""
    if _SAID.get(key) != text:
        _SAID[key] = text
        _log(text)


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _iso(epoch):
    return datetime.fromtimestamp(float(epoch), timezone.utc).isoformat() if epoch else ''


def _day(epoch):
    return datetime.fromtimestamp(float(epoch), timezone.utc).strftime('%Y-%m-%d')


def _is_firestore(db):
    return bool(_firestore is not None and hasattr(db, 'transaction')
                and type(db).__module__.startswith('google.cloud.firestore'))


def _doc(name):
    return _db().collection(STATE).document(name)


def _get(name):
    snap = _doc(name).get()
    return (snap.to_dict() or {}) if snap.exists else {}


def _merge(name, patch):
    _doc(name).set(patch, merge=True)


def _fs_size(v):
    """A value's size by Firestore's own count (firebase.google.com/docs/firestore/storage-size)."""
    if isinstance(v, str):
        return len(v.encode('utf-8')) + 1
    if v is None or isinstance(v, bool):
        return 1
    if isinstance(v, (int, float)):
        return 8
    if isinstance(v, (bytes, bytearray)):
        return len(v)
    if isinstance(v, dict):
        return sum(len(str(k).encode('utf-8')) + 1 + _fs_size(x) for k, x in v.items())
    if isinstance(v, (list, tuple, set)):
        return sum(_fs_size(x) for x in v)
    return 8


# --------------------------------------------------------- links and hosts --

def norm_host(host):
    """A host as the resolver and the browser read it: its percent escapes read, IDNA applied (Python's idna codec
    folds fullwidth letters and the ideographic full stop U+3002, so a lookalike spelling of brite.co IS brite.co),
    lower case, no trailing dot; '' when it cannot be encoded (such a host is never asked, stored or linked)."""
    h = unquote(str(host or '')).strip()
    if not h:
        return ''
    if h.startswith('[') and h.endswith(']'):
        h = h[1:-1]
    try:
        h = h.encode('idna').decode('ascii')
    except (UnicodeError, ValueError):
        return ''
    h = h.lower().rstrip('.')
    return h if h and not re.search(r'[\s/\\@#?%\x00-\x1f\x7f]', h) else ''


def host_of(url):
    try:
        return norm_host(urlsplit((url or '').strip()).hostname)
    except ValueError:
        return ''


def is_own(host):
    """True for brite.co and every host under it: BriteCo's own, never fetched, stored or linked."""
    h = norm_host(host)
    return bool(h) and any(h == d or h.endswith('.' + d) for d in OWN_DOMAINS)


def _account(url):
    """The name of BriteCo's own social account this one address is on, by its host and path (OWN_ACCOUNTS), else ''.
    No wrapper is peeled here (own_account peels them)."""
    try:
        p = urlsplit((url or '').strip())
    except ValueError:
        return ''
    if p.scheme.lower() not in ('http', 'https'):
        return ''
    h = host_of(url)
    if not h:
        return ''
    segs = [s for s in unquote(p.path or '').lower().split('/') if s]
    params = None
    for name, hosts, paths, keys in _ACCOUNTS:
        if not hosts.match(h):
            continue
        for want in paths:
            if len(segs) >= len(want) and all(s == w or (w.endswith('*') and s.startswith(w[:-1]))
                                               for s, w in zip(segs, want)):
                return name
        if keys:
            if params is None:
                params = {(k.strip().lower(), v.strip().lower()) for k, v in parse_qsl(p.query, keep_blank_values=True)}
            if any(kv in params for kv in keys):
                return name
    return ''


def own_account(url):
    """The name of BriteCo's own social account a link opens, on its own address or through any wrapper that carries
    one (Google's redirect, a redirector, AMP, Translate's proxy), else '' (featlive3c, required 2026-11-15)."""
    return _account(url) or _account(direct(url))


def site_link(url):
    """True when a link opens a page on brite.co (a lookalike spelling or any wrapper included): BriteCo's site alone,
    never one of its accounts (the first removal deletes these rows; the second, featlive3d, an account's)."""
    return is_own(host_of(url)) or is_own(host_of(direct(url)))


def own_url(url):
    """True when this one address (no wrapper peeled) is on brite.co or on one of BriteCo's own accounts."""
    return is_own(host_of(url)) or bool(_account(url))


def _google(h):
    return h in ('google.com', 'www.google.com') or bool(re.fullmatch(r'(?:www\.)?google\.(?:com?\.)?[a-z]{2,3}', h))


def _unwrap(u):
    """The page one wrapper opens, or '' when u wraps nothing (one layer: direct() peels them all)."""
    inside = gn_direct(u)
    if inside:
        return inside
    try:
        p = urlsplit(u)
    except ValueError:
        return ''
    if p.scheme.lower() not in ('http', 'https'):
        return ''
    h = host_of(u)
    path = p.path or ''
    if _google(h) and path == '/url':
        # Google's redirect (www.google.com/url?url= or q=), the link every Google Alerts entry is
        for k, v in parse_qsl(p.query):
            if k in ('url', 'q') and re.match(r'^https?://', v.strip(), re.I):
                return v.strip()
        return ''
    m = re.match(r'^/amp/(s/)?(.+)$', path)
    if _google(h) and m:
        # Google's AMP viewer: www.google.com/amp/s/<host>/<path> (s/ for https)
        return ('https://' if m.group(1) else 'http://') + m.group(2) + ('?' + p.query if p.query else '')
    m = re.match(r'^/(?:c|v|i|r|wp|ii)/(s/)?(.+)$', path)
    if m and (h.endswith('.cdn.ampproject.org') or h == 'cdn.ampproject.org' or h.endswith('.bing-amp.com')):
        # an AMP cache: <x>.cdn.ampproject.org/c/s/<host>/<path>
        return ('https://' if m.group(1) else 'http://') + m.group(2) + ('?' + p.query if p.query else '')
    if h.endswith('.translate.goog'):
        # Google Translate's proxy: <dashed host>.translate.goog, a dash for a dot and two for a dash
        inner = h[:-len('.translate.goog')].replace('--', '\x00').replace('-', '.').replace('\x00', '-')
        q = '&'.join(x for x in p.query.split('&') if x and not x.lower().startswith('_x_tr_'))
        return 'https://' + inner + (path or '/') + ('?' + q if q else '')
    if h == 'youtu.be':
        vid = path.strip('/').split('/')[0]
        if re.fullmatch(r'[A-Za-z0-9_-]{6,20}', vid):
            return 'https://www.youtube.com/watch?v=' + vid
        return ''
    for rx, pre, keys in REDIRECTORS:
        if rx.match(h) and (not pre or path == pre):
            for k, v in parse_qsl(p.query):
                if k in keys and re.match(r'^https?://', v.strip(), re.I):
                    return v.strip()
    return ''


def direct(url):
    """The page a link opens when it only wraps one: a Google News article id of the kind that carries its page
    inside, Google's redirect (www.google.com/url?url= or q=), Google AMP (/amp/s/), an AMP cache, Google
    Translate's proxy (*.translate.goog), youtu.be and a known redirector (REDIRECTORS) each give that page,
    peeled layer by layer; any other link is itself. A featured card opens the page itself, so a wrapper never
    hides where it goes."""
    u = (url or '').strip()
    for _i in range(5):
        inner = _unwrap(u)
        if not inner or inner == u:
            break
        u = inner
    return u


def own_link(url):
    """True when a link opens a BriteCo page, on its own address (a lookalike spelling of it included) or through
    any wrapper that carries one: a page on brite.co or on one of BriteCo's own accounts (OWN_ACCOUNTS)."""
    return own_url(url) or own_url(direct(url))


def tool_of(host):
    """The name of the BriteCo tool a host is (OWN_TOOLS: its own host or one under it), else ''."""
    h = norm_host(host)
    for name, home in OWN_TOOLS:
        if h and (h == home or h.endswith('.' + home)):
            return name
    return ''


def tool_link(url):
    """The name of the BriteCo tool a link opens (OWN_TOOLS) when that tool is the only BriteCo page on its way: the
    address itself and the page any wrapper of it opens are each the tool or no BriteCo page at all, so brite.co itself,
    any other host under it and BriteCo's own accounts answer '' (Required 2026-11-16: tools may be linked). Read
    only where BriteSide LINKS an address (app.py own_link_refusal and the link preview); no fetch, ingest or door of the
    robot reads it, so a tool is never asked for anything and never a feature (TOOLS-EXEMPT)."""
    names = [tool_of(host_of(u)) for u in (url, direct(url)) if own_url(u)]
    return names[-1] if names and all(names) else ''


def _own_channel(channel):
    """True when a YouTube channel id is BriteCo's own (a video's channel, as YouTube's search and feeds name it)."""
    return str(channel or '').strip().lower() == CHANNEL.lower()


def short_link(url):
    """True when a link is a short link (SHORT_HOSTS), itself or inside a wrapper: where it goes cannot be told."""
    return host_of(url) in SHORT_HOSTS or host_of(direct(url)) in SHORT_HOSTS


def _own_name(name):
    n = re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', str(name or '')).lower()).strip(' .')
    return n in OWN_NAMES


def _tracking(name):
    n = unquote_plus(name or '').strip().lower()
    return n.startswith(TRACKING_PREFIXES) or n in TRACKING


def clean_url(url):
    """The link as stored and opened: http(s) only, no credentials, every tracking and affiliate parameter
    dropped, every other parameter kept exactly as it was written; '' when it cannot be a card's door."""
    u = (url or '').strip()
    try:
        p = urlsplit(u)
        port = p.port
    except ValueError:
        return ''
    host = norm_host(p.hostname)
    if p.scheme.lower() not in ('http', 'https') or not host or p.username or p.password or port == 0:
        return ''
    query = '&'.join(x for x in re.split(r'[&;]', p.query) if x and not _tracking(x.split('=', 1)[0]))
    frag = p.fragment
    if frag and _tracking(frag.split('=', 1)[0]):
        frag = ''
    # the host as the browser reads it (a lookalike spelling stored as what it is), its port kept as written
    netloc = ('[%s]' % host if ':' in host else host) + (':%d' % port if port else '')
    out = urlunsplit((p.scheme.lower(), netloc, p.path or '/', query, frag))
    return out if len(out) <= URL_MAX and not re.search(r'[\s"\'<>\\]', out) else ''


def key_of(url):
    """The link's dedupe key: one item per page however it was linked (scheme, www., port 80 or 443, the
    fragment, tracking parameters, the order of the others and a trailing slash dropped)."""
    try:
        p = urlsplit((url or '').strip())
        host = norm_host(p.hostname)
        if p.scheme.lower() not in ('http', 'https') or not host:
            return ''
        port = p.port
    except ValueError:
        return ''
    if host.startswith('www.'):
        host = host[4:]
    if port in (80, 443):
        port = None
    path = re.sub(r'/+$', '', p.path) or '/'
    q = sorted(x for x in re.split(r'[&;]', p.query) if x and not _tracking(x.split('=', 1)[0]))
    return host + (':%d' % port if port else '') + path + ('?' + '&'.join(q) if q else '')


def item_id(key):
    return 'fw' + hashlib.sha1(key.encode('utf-8')).hexdigest()[:16]


def _site(host):
    """A host's site, roughly its registrable domain (www.jckonline.com and jckonline.com are one site)."""
    parts = (host or '').split('.')
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in ('co', 'com', 'org', 'net', 'ac', 'gov', 'edu'):
        return '.'.join(parts[-3:])
    return '.'.join(parts[-2:])


# ------------------------------------------------------------------ sources --

_ROSTER = {'at': -1e9, 'names': None, 'rx': None, 'variants': {}}
_EXTRA_HOSTS = set()


def roster_names():
    """Everyone on the roster (the employees collection, active), each name a few words long."""
    now = time.monotonic()
    if _ROSTER['names'] is not None and now - _ROSTER['at'] < ROSTER_TTL:
        return _ROSTER['names']
    names = set()
    try:
        for snap in _db().collection('employees').stream():
            d = snap.to_dict() or {}
            if d.get('active') is False:
                continue
            n = re.sub(r'[\s"()]+', ' ', unicodedata.normalize('NFKC', str(d.get('name') or ''))).strip()
            if 2 <= len(n.split()) <= 5 and 5 <= len(n) <= 60:
                names.add(n)
    except Exception as e:
        _log_change('roster', '[FEATURED] the roster could not be read for the people searches: %r' % e)
        if _ROSTER['names'] is not None:
            return _ROSTER['names']
    _ROSTER.update(at=now, names=sorted(names), rx=None, variants={})
    return _ROSTER['names']


def _roster_rx():
    names = roster_names()
    if _ROSTER['rx'] is None:
        variants = {}
        for n in names:
            toks = n.lower().split()
            variants[' '.join(toks)] = n
            if len(toks) >= 3:
                variants.setdefault(toks[0] + ' ' + toks[-1], n)   # a middle name left out
        rx = re.compile(r'(?<![\w-])(' + '|'.join(r'\s+'.join(re.escape(t) for t in v.split())
                                                   for v in sorted(variants, key=len, reverse=True)) + r')(?![\w-])',
                        re.I) if variants else False
        _ROSTER.update(rx=rx, variants=variants)
    return _ROSTER['rx'], _ROSTER['variants']


def _people_chunks(names):
    chunks, cur, words = [], [], 0
    for n in names:
        w = len(n.split()) + 1   # its words and the OR before it
        if cur and words + w > GN_WORDS:
            chunks.append(cur)
            cur, words = [], 0
        cur.append(n)
        words += w
    if cur:
        chunks.append(cur)
    return chunks


def _people_sources():
    names = roster_names() if _db() else []
    if not names:
        return []
    chunks = _people_chunks(names)
    out = [{'id': 'gn-people-%d' % (i + 1), 'group': 'news', 'type': 'gnews', 'rule': 'query', 'kind': 'article',
            'label': '', 'name': 'Google News: BriteCo people (%d of %d)' % (i + 1, len(chunks)),
            'q': '(%s) "BriteCo"' % ' OR '.join('"%s"' % n for n in c)} for i, c in enumerate(chunks)]
    out.append({'id': 'apple-people', 'group': 'podcasts', 'type': 'itunes', 'rule': 'text', 'kind': 'podcast',
                'label': '', 'name': 'Apple Podcasts: BriteCo people', 'rotate': True, 'every': EVERY_ROTATE})
    if _key('PODCASTINDEX_API_KEY') and _key('PODCASTINDEX_API_SECRET'):
        out.append({'id': 'pi-people', 'group': 'podindex', 'type': 'podindex', 'rule': 'text', 'kind': 'podcast',
                    'label': '', 'name': 'PodcastIndex: BriteCo people', 'rotate': True, 'every': EVERY_PI})
    return out


def _slot_sources():
    out = []
    if _key('YOUTUBE_API_KEY'):
        out.append({'id': 'yt-search', 'group': 'ytsearch', 'type': 'ytsearch', 'rule': 'text', 'kind': 'video',
                    'label': 'YouTube', 'name': 'YouTube search: BriteCo', 'every': EVERY_YT})
    if _key('PODCASTINDEX_API_KEY') and _key('PODCASTINDEX_API_SECRET'):
        out.append({'id': 'pi-briteco', 'group': 'podindex', 'type': 'podindex', 'rule': 'text', 'kind': 'podcast',
                    'label': '', 'name': 'PodcastIndex: BriteCo', 'term': 'BriteCo', 'every': EVERY_PI})
    return out


def sources():
    """Every source followed now: the built-in and FEATURED_FEEDS' ones, the keyed slots that have their key,
    and the people searches built from the roster. None at all when FEATURED_FEEDS is off."""
    if _OFF:
        return []
    return list(_SOURCES) + _slot_sources() + _people_sources()


def slots():
    """What is not connected, in words an editor reads, each with what it waits for."""
    if _OFF:
        return []
    out = []
    if not _key('YOUTUBE_API_KEY'):
        out.append({'id': 'ytsearch', 'name': 'YouTube search', 'needs': 'a free YouTube key'})
    if not (_key('PODCASTINDEX_API_KEY') and _key('PODCASTINDEX_API_SECRET')):
        out.append({'id': 'podindex', 'name': 'PodcastIndex', 'needs': 'its free key'})
    if not any(s.get('group') == 'alerts' for s in _SOURCES):
        out.append({'id': 'alerts', 'name': 'Google Alerts', 'needs': 'an account owner to make the alerts'})
    # featlive3c: BriteCo's own Facebook, Instagram, LinkedIn, TikTok and X are never a slot to connect: the requirement
    # of 2026-11-15 gives BriteCo's own social media accounts the brite.co rule, so no source ever reads one
    return out


def _source(sid):
    return next((s for s in sources() if s['id'] == sid), None)


def _hosts(src, st=None):
    """The hosts a source's own feed lives on: its address's (and the one found from its page), with and without www."""
    out = set()
    s = ((st or {}).get('sources') or {}).get(src['id']) or {}
    for u in (src.get('url'), src.get('site'), s.get('feed')):
        h = host_of(u)
        if h:
            bare = h[4:] if h.startswith('www.') else h
            out |= {bare, 'www.' + bare}
    return out


def _allowed(host):
    """The link allowlist for a source's ask: a configured source's hosts, its endpoints, a feed found from its
    page, its hub's, and a public WebSub hub (KNOWN_HUBS)."""
    h = (host or '').lower().rstrip('.')
    if h in KNOWN_HUBS or h in _EXTRA_HOSTS:
        return True
    if h in {host_of(u) for u in _EP.values()}:
        return True
    for s in _SOURCES:
        if h in _hosts(s):
            return True
        for k in ('hub', 'topic'):
            if s.get(k) and h == host_of(s[k]):
                return True
    return False


# ------------------------------------------------------------- the robot --

class FetchError(Exception):
    """kind: own | short | blocked | robots | busy | unreachable | timeout | refused | big | unreadable. An 'own' on
    one of BriteCo's own accounts names it (account), so a door says which."""
    def __init__(self, kind, detail='', status=None, retry_after=None, account=''):
        super().__init__('%s %s' % (kind, detail))
        self.kind, self.detail, self.status, self.retry_after, self.account = kind, detail, status, retry_after, account


_PACE = {}     # host -> {at: monotonic of the last request, hold: monotonic until which it waits, delay: Crawl-delay}
_ROBOTS = {}   # 'scheme://host:port' -> {at, rules, mode: rules | allow | deny, delay}
_PACE_LOCK = threading.Lock()


def _gap(host):
    p = _PACE.get(host) or {}
    return max(HOST_GAP.get(host, GAP_DEFAULT), float(p.get('delay') or 0))


def host_wait(host):
    """Seconds until a request to this host keeps its pace (0 when it may go now)."""
    p = _PACE.get(host) or {}
    now = time.monotonic()
    return max(0.0, float(p.get('hold') or 0) - now, float(p.get('at') or -1e9) + _gap(host) - now)


def _hold(host, secs):
    with _PACE_LOCK:
        p = _PACE.setdefault(host, {})
        p['hold'] = max(float(p.get('hold') or 0), time.monotonic() + min(max(1.0, secs), RETRY_AFTER_MAX))


def _paced(host, end):
    """Wait for the host's pace when it is near (never past `end`), else say busy."""
    wait = host_wait(host)
    if wait > 0:
        if wait > 3.0 or time.monotonic() + wait > end:
            raise FetchError('busy', host)
        time.sleep(wait)
    with _PACE_LOCK:
        _PACE.setdefault(host, {})['at'] = time.monotonic()


def parse_robots(text, token=BOT):
    """RFC 9309: the rules of the group naming this robot's product token (every such group, combined),
    else of the '*' groups; [(allow, pattern)] plus a Crawl-delay when one is given (or None)."""
    groups, agents, rules, in_rules = [], [], [], False
    for raw in (text or '').splitlines():
        line = raw.split('#', 1)[0].strip()
        if ':' not in line:
            continue
        k, v = line.split(':', 1)
        k, v = k.strip().lower(), v.strip()
        if k in ('user-agent', 'useragent'):
            if in_rules:
                groups.append((agents, rules))
                agents, rules, in_rules = [], [], False
            agents.append(v.lower())
        elif k in ('allow', 'disallow', 'crawl-delay'):
            in_rules = True
            if not agents:
                continue
            if k == 'crawl-delay':
                try:
                    rules.append(('delay', min(float(v), 60.0)))
                except ValueError:
                    pass
            else:
                rules.append((k == 'allow', v))
    if agents:
        groups.append((agents, rules))
    t = token.lower()
    mine = [r for a, r in groups if any(x == t or x.startswith(t + '/') for x in a)]
    if not mine:
        mine = [r for a, r in groups if '*' in a]
    flat = [x for r in mine for x in r]
    delay = max([d for kind, d in flat if kind == 'delay'] or [0.0]) or None
    return [(kind, pat) for kind, pat in flat if kind != 'delay'], delay


def _robot_len(pattern, path):
    """The pattern's length when it matches the path ('*' any run, '$' the end), else -1."""
    if not pattern:
        return -1
    anchored = pattern.endswith('$')
    pat = pattern[:-1] if anchored else pattern
    rx = '^' + '.*'.join(re.escape(part) for part in pat.split('*')) + ('$' if anchored else '')
    try:
        return len(pattern) if re.match(rx, path) else -1
    except re.error:
        return -1


def robots_allows(rules, path):
    """RFC 9309: the longest matching pattern decides, an allow winning a tie; nothing matching allows."""
    best, allow = -1, True
    for kind, pat in rules:
        n = _robot_len(pat, path)
        if n > best or (n == best and n >= 0 and kind is True):
            best, allow = n, kind
    return allow if best >= 0 else True


def _robots_for(scheme, host, port, end, deadline=None):
    key = '%s://%s:%s' % (scheme, host, port or '')
    r = _ROBOTS.get(key)
    now = time.monotonic()
    if r and now - r['at'] < (ROBOTS_RETRY if r['mode'] == 'deny' else ROBOTS_TTL):
        return r
    url = '%s://%s%s/robots.txt' % (scheme, host, (':%d' % port) if port else '')
    mode, rules, delay, status = 'deny', [], None, None
    try:
        status, body, _h, _u = fetch(url, purpose='robots', cap=ROBOTS_CAP, end=end, partial=True, deadline=deadline)
        if 200 <= status < 300:
            rules, delay = parse_robots(body.decode('utf-8', 'replace'))
            mode = 'rules'
        elif 400 <= status < 500:
            mode = 'allow'     # RFC 9309: an unavailable robots.txt allows every path
    except FetchError as e:
        if e.kind in ('own', 'busy'):
            raise
        # the wall refused the host itself: nothing on it is ever read; unreachable, a timeout or a 5xx: RFC 9309
        # reads it as no reading at all, asked again after ROBOTS_RETRY
        mode, status = ('blocked' if e.kind == 'blocked' else 'deny'), e.kind
    r = {'at': time.monotonic(), 'rules': rules, 'mode': mode, 'delay': delay, 'status': status}
    _ROBOTS[key] = r
    if delay:
        with _PACE_LOCK:
            _PACE.setdefault(host, {})['delay'] = delay
    return r


def _robots_ok(url, end, deadline=None):
    """True when this host's robots.txt lets the robot read the path, False when it disallows it, None while the
    robots.txt cannot be read (nothing is read meanwhile); FetchError('blocked') when the host is walled off."""
    p = urlsplit(url)
    host = host_of(url)
    if p.path == '/robots.txt':
        return True
    r = _robots_for(p.scheme, host, p.port, end, deadline)
    if r['mode'] == 'blocked':
        raise FetchError('blocked', 'not a public address: ' + host)
    if r['mode'] == 'allow':
        return True
    if r['mode'] == 'deny':
        return None
    return robots_allows(r['rules'], (p.path or '/') + ('?' + p.query if p.query else ''))


def _resolve(host, port):
    """Every address the name answers, [] when any one is not public (app.py's one SSRF wall)."""
    fn = _deps.get('public_addresses')
    return fn(host) if fn else []


def _peer_ok(resp):
    fn = _deps.get('peer_is_public')
    return bool(fn(resp)) if fn else False


def _vet(url, purpose, prev_host=''):
    """The wall every hop passes before anything is looked up: http(s), a host, no credentials, never a
    BriteCo host, and for a source's ask a host of a source (a redirect: its own site or a feed service)."""
    try:
        p = urlsplit(url)
        port = p.port
    except ValueError:
        raise FetchError('blocked', 'address')
    if p.scheme not in ('http', 'https'):
        raise FetchError('blocked', 'scheme')
    host = norm_host(p.hostname)      # as the resolver reads it: '' when it cannot be encoded, never asked
    if not host or p.username or p.password:
        raise FetchError('blocked', 'host')
    if is_own(host):
        raise FetchError('own', host)       # brite.co is never asked for anything, robots.txt included
    acct = _account(url)
    if acct:
        # featlive3c: BriteCo's own social accounts are never asked for anything either (Required 2026-11-15)
        raise FetchError('own', host, account=acct)
    if host in SHORT_HOSTS:
        # a short link's own counter may be BriteCo's campaign link: never asked (its page could be brite.co too)
        raise FetchError('short', host)
    if purpose == 'source' and not _allowed(host):
        raise FetchError('blocked', 'not a featured source: ' + host)
    if purpose == 'hop' and not (_allowed(host) or host in FEED_HOSTS or (prev_host and _site(host) == _site(prev_host))):
        raise FetchError('blocked', 'moved to another site: ' + host)
    return p, host, port


class _Watch(object):
    """One fetch's wall clock (briteside-security and briteside-backend, 2026-11-15): the socket of the hop in flight
    is shut the moment FETCH_DEADLINE passes, whatever phase it is in, so a host that drips its answer a byte at a
    time (each read inside READ_TIMEOUT) can never hold the poller; a socket that connects after the deadline is
    shut as it connects."""
    def __init__(self):
        self.lock = threading.Lock()
        self.sock = None
        self.cut = False

    def seen(self, sock):
        with self.lock:
            self.sock = sock
            cut = self.cut
        if cut:
            _shut(sock)

    def kill(self):
        with self.lock:
            self.cut = True
            sock = self.sock
        if sock is not None:
            _shut(sock)


def _shut(sock):
    raw = getattr(sock, 'socket', sock)       # urllib3's TLS-in-TLS wrapper holds the socket inside
    try:
        _socket.socket.shutdown(raw, _socket.SHUT_RDWR)   # the plain socket's own call: the TLS layer's state is left
    except (OSError, ValueError, TypeError, AttributeError):
        pass


def _watched(session, watch):
    """Every connection this session opens tells the watch its socket the moment it is connected (a pool class of
    this session's own, the shared module classes untouched)."""
    for ad in list(session.adapters.values()):
        pm = getattr(ad, 'poolmanager', None)
        if pm is None:
            continue
        pools = {}
        for scheme, pool in pm.pool_classes_by_scheme.items():
            base = pool.ConnectionCls

            def connect(self, _base=base, _w=watch):
                _base.connect(self)
                _w.seen(self.sock)
            conn = type('Watched' + base.__name__, (base,), {'connect': connect})
            pools[scheme] = type('Watched' + pool.__name__, (pool,), {'ConnectionCls': conn})
        pm.pool_classes_by_scheme = pools


def _hop(method, url, headers, data, host, port, watch=None, deadline=None):
    p = urlsplit(url)
    addrs = _resolve(host, port)
    if not addrs:
        raise FetchError('blocked', 'not a public address: ' + host)
    ip = next((a for a in addrs if ':' not in a), addrs[0])
    netloc = ('[%s]' % ip if ':' in ip else ip) + (':%d' % port if port else '')
    pinned = p._replace(netloc=netloc).geturl()
    s = _http.Session()
    s.trust_env = False                       # the address checked is the address used: no proxy
    if p.scheme == 'https' and _deps.get('pinned_adapter'):
        s.mount('https://', _deps['pinned_adapter'](host))
    if watch is not None:
        _watched(s, watch)
    h = {'User-Agent': UA, 'Host': host + (':%d' % port if port else ''), 'Accept-Encoding': 'gzip, deflate'}
    h.update(headers or {})
    # each socket wait is at most what is left of the fetch's deadline
    left = max(0.05, (deadline - time.monotonic()) if deadline is not None else READ_TIMEOUT)
    try:
        resp = s.request(method, pinned, headers=h, data=data, allow_redirects=False, stream=True,
                         timeout=(min(CONNECT_TIMEOUT, left), min(READ_TIMEOUT, left)))
    except _http.exceptions.Timeout:
        s.close()
        raise FetchError('timeout')
    except Exception as e:
        s.close()
        raise FetchError('unreachable', e.__class__.__name__)
    resp._fs_session = s
    return resp


def _hop_in_time(method, url, headers, data, host, port, watch, deadline):
    """The name, the connection and the headers, read in a worker the caller stops waiting for at the deadline: a
    name lookup cannot be cut, a socket can (the watch). An answer that comes after the caller left is closed. The
    worker runs in a copy of the caller's context, so whatever it notes names the request it serves: the link
    preview's Flask request (a sandbox's outside guard notes a refused lookup with its page, QA-NOOUTSIDE-2), the
    scheduler's job request, and no request for the poller's own thread."""
    box = {'done': False, 'left': False}
    lock = threading.Lock()
    ctx = contextvars.copy_context()

    def work():
        try:
            resp, err = _hop(method, url, headers, data, host, port, watch, deadline), None
        except BaseException as e:     # handed to the caller, never raised in this thread
            resp, err = None, e
        with lock:
            late = box['left']
            box.update(done=True, resp=resp, err=err)
        if late and resp is not None:
            _close(resp)
    t = threading.Thread(target=ctx.run, args=(work,), name='briteside-featured-hop', daemon=True)
    t.start()
    t.join(max(0.0, deadline - time.monotonic()))
    with lock:
        if not box['done']:
            box['left'] = True
    if box['left']:
        watch.kill()
        raise FetchError('timeout', 'deadline')
    if box['err'] is not None:
        raise box['err']
    return box['resp']


def _close(resp):
    try:
        resp.close()
    finally:
        s = getattr(resp, '_fs_session', None)
        if s is not None:
            s.close()


def _retry_after(value):
    v = (value or '').strip()
    if not v:
        return None
    if v.isdigit():
        return min(int(v), RETRY_AFTER_MAX)
    try:
        return max(0, min(int(parsedate_to_datetime(v).timestamp() - time.time()), RETRY_AFTER_MAX))
    except (TypeError, ValueError, IndexError):
        return None


# What never travels to another host on a redirect: credentials and validators (requests drops Authorization on
# its own redirects; this hand-written loop drops them all), and a form is never posted again to another host.
_PRIVATE_HEADERS = ('authorization', 'proxy-authorization', 'cookie', 'if-none-match', 'if-modified-since')


def fetch(url, headers=None, cap=None, stop=None, method='GET', data=None, purpose='source', end=None, partial=False,
          deadline=None):
    """(status, body, headers, final url). Every hop: the wall (_vet), robots.txt for a read, the host's pace,
    the SSRF wall on the address and the connected peer, a size cap, and one wall-clock deadline over the
    whole fetch, robots.txt included (FETCH_DEADLINE unless the caller names one). Raises FetchError.
    purpose: source (a source's own ask: its hosts only, a redirect on its site) | image | preview (any host but
    BriteCo's, every hop) | robots."""
    cap = cap or JSON_CAP
    end = end if end is not None else time.monotonic() + 60
    deadline = deadline if deadline is not None else time.monotonic() + FETCH_DEADLINE
    watch = _Watch()
    timer = threading.Timer(max(0.01, deadline - time.monotonic()), watch.kill)
    timer.daemon = True
    timer.start()
    try:
        return _fetch(url, dict(headers or {}), cap, stop, method.upper(), data, purpose, end, partial, deadline, watch)
    except FetchError as e:
        if watch.cut and e.kind in ('unreachable', 'timeout'):
            raise FetchError('timeout', 'deadline')
        raise
    except Exception:
        if watch.cut:
            raise FetchError('timeout', 'deadline')
        raise
    finally:
        timer.cancel()


def _fetch(url, headers, cap, stop, method, data, purpose, end, partial, deadline, watch):
    hops, prev, first = 0, '', ''
    while True:
        if time.monotonic() >= deadline:
            raise FetchError('timeout', 'deadline')
        # a redirect of a source's ask stays on its site (or a feed service); a picture's, a preview's or a
        # robots.txt's may move to any host but BriteCo's (RFC 9309 follows robots.txt across hosts)
        p, host, port = _vet(url, purpose if (hops == 0 or purpose in ('image', 'robots', 'preview')) else 'hop', prev)
        first = first or host
        if host != first:
            headers = {k: v for k, v in headers.items()
                       if k.lower() not in _PRIVATE_HEADERS and not k.lower().startswith('x-auth')}
        if method == 'GET' and purpose != 'robots':
            ok = _robots_ok(url, end, deadline)
            if ok is None:
                raise FetchError('unreachable', 'its robots.txt does not answer')
            if not ok:
                raise FetchError('robots', host)
        _paced(host, end)
        resp = _hop_in_time(method, url, headers, data, host, port, watch, deadline)
        if resp.status_code in (301, 302, 303, 307, 308):
            loc = resp.headers.get('Location', '')
            code = resp.status_code
            _close(resp)
            if not loc or hops >= (ROBOTS_HOPS if purpose == 'robots' else MAX_HOPS):
                raise FetchError('refused', 'redirects', status=code)
            nxt = urljoin(url, loc)
            if code in (303,) or (code in (301, 302) and method == 'POST'):
                method, data = 'GET', None      # RFC 9110 15.4: the form is never sent again
            elif method not in ('GET', 'HEAD') and host_of(nxt) != first:
                raise FetchError('refused', 'a form redirected to another host', status=code)
            url, prev = nxt, host
            hops += 1
            continue
        break
    try:
        if watch.cut:
            raise FetchError('timeout', 'deadline')
        if not _peer_ok(resp):
            raise FetchError('blocked', 'the connected peer is not public')
        status = resp.status_code
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        if status in (429, 503):
            _hold(host, _retry_after(hdrs.get('retry-after')) or 60)
        if status == 304 or method == 'HEAD':
            return status, b'', hdrs, url
        buf = bytearray()
        for chunk in resp.iter_content(chunk_size=16384):
            buf.extend(chunk)
            if stop and stop in bytes(buf[-len(chunk) - len(stop):]).lower():
                break
            if len(buf) > cap:
                if stop or partial:
                    del buf[cap:]
                    break                     # a page's head, or the first ROBOTS_CAP of a robots.txt, is all that is read
                raise FetchError('big', '%d bytes' % len(buf))
            if time.monotonic() > deadline:
                raise FetchError('timeout', 'deadline')
        if watch.cut:
            raise FetchError('timeout', 'deadline')   # the socket was shut at the deadline: what came is not whole
        return status, bytes(buf), hdrs, url
    except _http.exceptions.Timeout:
        raise FetchError('timeout')
    except _http.exceptions.RequestException as e:
        raise FetchError('unreachable', e.__class__.__name__)
    finally:
        _close(resp)


# ------------------------------------------------------------------ parsing --

def _xml(raw, cap):
    from backend.featured import _feed_xml, FeedRefused   # the one guarded parser (SEC-3)
    try:
        return _feed_xml(raw, cap)
    except FeedRefused as e:
        raise FetchError('unreadable', str(e))
    except Exception as e:   # ElementTree's own ParseError
        raise FetchError('unreadable', e.__class__.__name__)


def _local(tag):
    return tag.rsplit('}', 1)[-1] if isinstance(tag, str) else ''


def _kids(el, name):
    return [c for c in list(el) if _local(c.tag) == name]


def _kid(el, name):
    for c in list(el):
        if _local(c.tag) == name:
            return c
    return None


def _txt(el, name):
    c = _kid(el, name)
    return (c.text or '').strip() if c is not None and c.text else ''


def _plain(fragment, n):
    """Text out of an HTML fragment: tags dropped, entities read, spaces collapsed, cut at a word."""
    s = str(fragment or '')
    if '<' in s:
        try:
            from bs4 import BeautifulSoup
            s = BeautifulSoup(s, 'html.parser').get_text(' ')
        except Exception:
            s = re.sub(r'<[^>]+>', ' ', s)
    s = re.sub(r'\s+', ' ', _html.unescape(s)).strip()
    if len(s) <= n:
        return s
    cut = s[:n]
    end = max(cut.rfind('. '), cut.rfind('! '), cut.rfind('? '))
    if end >= n // 2:
        return cut[:end + 1]
    return cut.rsplit(' ', 1)[0].rstrip(',;:')


def _when(value):
    """An aware datetime from an ISO or RFC 822 stamp, or None."""
    s = str(value or '').strip()
    if not s:
        return None
    dt = None
    try:
        dt = datetime.fromisoformat(s.replace('Z', '+00:00'))
    except ValueError:
        try:
            dt = parsedate_to_datetime(s)
        except (TypeError, ValueError, IndexError):
            return None
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _rank(dt):
    return dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ') if dt else ''


def _img_in(fragment):
    m = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', str(fragment or ''), re.I)
    return _html.unescape(m.group(1)) if m else ''


def _good_url(u, base=''):
    u = urljoin(base, (u or '').strip()) if base else (u or '').strip()
    return u if re.match(r'^https?://', u, re.I) and len(u) <= URL_MAX and not re.search(r'[\s"\'<>]', u) else ''


def _varint(b, i):
    n, shift = 0, 0
    while i < len(b):
        c = b[i]
        i += 1
        n |= (c & 0x7f) << shift
        if not c & 0x80:
            return n, i
        shift += 7
    return -1, i


def gn_direct(url):
    """The publisher's own page a Google News link carries inside it (the older article ids hold it in their
    first field), or ''. A newer id holds no address; its Google link still opens the exact article."""
    m = re.match(r'^https?://news\.google\.com/(?:rss/)?articles/([A-Za-z0-9_-]{8,})', url or '')
    if not m:
        return ''
    s = m.group(1)
    try:
        raw = base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))
    except Exception:
        return ''
    if raw[:3] != b'\x08\x13\x22':
        return ''
    n, i = _varint(raw, 3)
    if n <= 0 or i + n > len(raw):
        return ''
    try:
        u = raw[i:i + n].decode('utf-8')
    except UnicodeDecodeError:
        return ''
    return u if _good_url(u) == u else ''


def parse_feed(raw, src):
    """RSS 2.0 or Atom -> (entries newest first, {hub, self, count}). An entry: url, title, summary, text (the
    words the rules read: title, description and the whole content when the feed carries it), image,
    published (datetime or None), source (the publisher, a show or a channel), publisher_host, publisher_url (the
    publisher's own address, an Atom author's too), channel (a YouTube video's channel id), video."""
    root = _xml(raw, src.get('cap') or 0)
    out, meta = [], {}
    for ln in [e for e in root.iter() if _local(e.tag) == 'link' and e.get('rel') in ('hub', 'self')][:6]:
        meta.setdefault(ln.get('rel'), (ln.get('href') or '').strip())
    rss_items = [e for e in root.iter() if _local(e.tag) == 'item']
    gnews = src.get('type') == 'gnews'
    if rss_items:
        meta['count'] = len(rss_items)
        for it in rss_items[:SEEN_MAX]:
            link = next((c.text.strip() for c in _kids(it, 'link') if c.text and c.text.strip()), '') \
                or (_txt(it, 'guid') if re.match(r'^https?://', _txt(it, 'guid')) else '')
            desc = _txt(it, 'description')
            body = _txt(it, 'encoded')
            title = _plain(_txt(it, 'title'), 200) or _plain(desc or body, 120)   # a pin may carry its words only in the description
            pub_el = _kid(it, 'source')
            publisher = (pub_el.text or '').strip() if pub_el is not None and pub_el.text else ''
            purl = (pub_el.get('url') or '').strip()[:URL_MAX] if pub_el is not None else ''
            phost = host_of(purl)
            if publisher:
                for sep in _TITLE_SEPS:
                    if title.endswith(sep + publisher) and len(title) > len(sep + publisher):
                        title = title[:-len(sep + publisher)].rstrip()
                        break
            img = ''
            for e in it.iter():
                if _local(e.tag) in ('content', 'thumbnail', 'enclosure') and (e.get('url') or '') \
                        and (_local(e.tag) == 'thumbnail' or e.get('medium') == 'image'
                             or (e.get('type') or '').startswith('image/')):
                    img = e.get('url')
                    break
            url = _html.unescape(link.strip())
            if gnews:
                url = gn_direct(url) or url
            text = ' '.join(x for x in (title, _plain(desc, 4000), _plain(body, 20000)) if x)
            out.append({'url': url, 'title': title, 'text': text, 'source': publisher[:120], 'publisher_host': phost,
                        'publisher_url': purl,
                        'summary': '' if gnews else _plain(_WP_FOOTER.sub('', _plain(desc or body, 2000)), 400),
                        'image': '' if gnews else _good_url(img or _img_in(desc) or _img_in(body), url),
                        'published': _when(_txt(it, 'pubDate') or _txt(it, 'date'))})
        return out, meta
    entries = [e for e in root.iter() if _local(e.tag) == 'entry']
    meta['count'] = len(entries)
    for en in entries[:SEEN_MAX]:
        link = ''
        for ln in _kids(en, 'link'):
            if ln.get('rel') in (None, '', 'alternate') and ln.get('href'):
                link = ln.get('href').strip()
                break
        title, summary, img, vid = _plain(_txt(en, 'title'), 200), '', '', _txt(en, 'videoId')
        grp = _kid(en, 'group')
        if grp is not None:
            title = title or _plain(_txt(grp, 'title'), 200)
            summary = _plain(_txt(grp, 'description'), 400)
            th = _kid(grp, 'thumbnail')
            img = th.get('url') if th is not None else ''
        content = _plain(_txt(en, 'content'), 20000)
        summary = summary or _plain(_txt(en, 'summary') or content, 400)
        if not img and vid and re.fullmatch(r'[A-Za-z0-9_-]{6,20}', vid):
            img = 'https://i.ytimg.com/vi/%s/hqdefault.jpg' % vid
        author = _kid(en, 'author')
        auri = _txt(author, 'uri')[:URL_MAX] if author is not None else ''
        out.append({'url': link, 'title': title, 'summary': summary, 'image': _good_url(img), 'video': vid,
                    'text': ' '.join(x for x in (title, summary, content) if x), 'publisher_host': host_of(auri),
                    'publisher_url': auri, 'channel': _txt(en, 'channelId')[:64],
                    'source': _txt(author, 'name')[:120] if author is not None else '',
                    'published': _when(_txt(en, 'published') or _txt(en, 'updated'))})
    return out, meta


def parse_deleted(raw):
    """The addresses a WebSub delivery says were removed (Atom tombstones)."""
    try:
        root = _xml(raw, PUSH_MAX_BYTES)
    except FetchError:
        return []
    out = []
    for e in root.iter():
        if _local(e.tag) == 'deleted-entry':
            ln = _kid(e, 'link')
            href = (ln.get('href') if ln is not None else '') or ''
            ref = e.get('ref') or ''
            if not href and ref.startswith('yt:video:'):
                href = 'https://www.youtube.com/watch?v=' + ref[9:]
            if href:
                out.append(href)
    return out


def _json(raw):
    try:
        return json.loads(raw.decode('utf-8', 'replace'))
    except ValueError as e:
        raise FetchError('unreadable', 'JSON: %s' % e)


def parse_itunes(raw):
    """Apple's search answer -> entries: each podcast episode's page on Apple Podcasts, its show, its words."""
    out = []
    for r in (_json(raw).get('results') or [])[:SEEN_MAX]:
        if not isinstance(r, dict) or (r.get('wrapperType') != 'podcastEpisode' and r.get('kind') != 'podcast-episode'):
            continue
        title = _plain(r.get('trackName') or '', 200)
        desc = _plain(r.get('description') or r.get('shortDescription') or '', 4000)
        show = _plain(r.get('collectionName') or '', 120)
        out.append({'url': str(r.get('trackViewUrl') or ''), 'title': title, 'summary': _plain(desc, 400),
                    'text': ' '.join(x for x in (title, desc, show) if x), 'source': show, 'publisher_host': '',
                    'image': _good_url(str(r.get('artworkUrl600') or r.get('artworkUrl160') or '')),
                    'published': _when(r.get('releaseDate')), 'kind': 'podcast'})
    return out


def parse_ytapi(raw):
    """The YouTube Data API's search answer -> (entries, the next page's token)."""
    d = _json(raw)
    out = []
    for r in (d.get('items') or [])[:SEEN_MAX]:
        vid = ((r or {}).get('id') or {}).get('videoId') or ''
        sn = (r or {}).get('snippet') or {}
        if not re.fullmatch(r'[A-Za-z0-9_-]{6,20}', vid or ''):
            continue
        title = _plain(_html.unescape(sn.get('title') or ''), 200)
        desc = _plain(_html.unescape(sn.get('description') or ''), 4000)
        th = (sn.get('thumbnails') or {})
        img = ((th.get('high') or th.get('medium') or th.get('default') or {}).get('url')) or ''
        out.append({'url': 'https://www.youtube.com/watch?v=' + vid, 'title': title, 'summary': _plain(desc, 400),
                    'text': ' '.join(x for x in (title, desc) if x), 'source': _plain(sn.get('channelTitle') or '', 120),
                    'publisher_host': '', 'image': _good_url(img), 'published': _when(sn.get('publishedAt')),
                    # featlive3c: the video's channel, so a video of BriteCo's own channel is set aside
                    'channel': str(sn.get('channelId') or '')[:64], 'kind': 'video', 'video': vid})
    return out, str(d.get('nextPageToken') or '')


def parse_podindex(raw):
    """PodcastIndex's search answer -> entries: each episode's own page, else its page on PodcastIndex."""
    out = []
    for r in (_json(raw).get('items') or [])[:SEEN_MAX]:
        if not isinstance(r, dict):
            continue
        link = _good_url(str(r.get('link') or ''))
        if not link and r.get('feedId') and r.get('id'):
            link = 'https://podcastindex.org/podcast/%d?episode=%d' % (int(r['feedId']), int(r['id']))
        title = _plain(r.get('title') or '', 200)
        desc = _plain(r.get('description') or '', 4000)
        show = _plain(r.get('feedTitle') or '', 120)
        when = None
        try:
            when = datetime.fromtimestamp(int(r.get('datePublished') or 0), timezone.utc) if r.get('datePublished') else None
        except (TypeError, ValueError, OverflowError):
            when = None
        out.append({'url': link, 'title': title, 'summary': _plain(desc, 400), 'source': show, 'publisher_host': '',
                    'text': ' '.join(x for x in (title, desc, show) if x), 'kind': 'podcast',
                    'image': _good_url(str(r.get('image') or r.get('feedImage') or '')), 'published': when})
    return out


def parse_alternates(raw, page_url):
    """The RSS or Atom feeds a page's head names for itself (rel=alternate), its own site's first."""
    found = []
    try:
        from bs4 import BeautifulSoup
        links = BeautifulSoup(raw.decode('utf-8', 'replace'), 'html.parser').find_all('link')
    except Exception:
        links = []
    for ln in links:
        rel = ln.get('rel') or []
        rel = [x.lower() for x in (rel if isinstance(rel, list) else str(rel).split())]
        typ = (ln.get('type') or '').strip().lower()
        if 'alternate' in rel and typ in ('application/rss+xml', 'application/atom+xml') and ln.get('href'):
            u = _good_url(ln.get('href'), page_url)
            if u and u not in found:
                found.append(u)
    site = _site(host_of(page_url))
    own = [u for u in found if _site(host_of(u)) == site and not re.search(r'/comments/feed/?$', u)]
    return own + [u for u in found if u not in own]


# ------------------------------------------------------------------ the rules --

def _norm(s):
    s = unicodedata.normalize('NFKC', str(s or ''))
    s = s.replace('\u2019', "'").replace('\u2018', "'").replace('\u00a0', ' ')
    return re.sub(r'\s+', ' ', s)


def people_in(text):
    """The roster people a text names, in the order it names them (at most six)."""
    rx, variants = _roster_rx()
    if not rx:
        return []
    out = []
    for m in rx.finditer(_norm(text)):
        n = variants.get(' '.join(m.group(1).lower().split()))
        if n and n not in out:
            out.append(n)
    return out[:6]


def judge(src, e):
    """(counts, the rule that admitted it or why not, the roster people it names). Rules, never AI:
       query    a Google search names BriteCo with the context words, or BriteCo with roster people, and Google
                matched them in the whole article: it counts unless what it shows is another BriteCo
       trade    a jewelry or insurance publication: BriteCo named, or anyone on the roster, counts (the plan she was
                shown: "an item kept when it names BriteCo or a spokesperson")
       text     BriteCo named with a jewelry or insurance word, or with anyone on the roster
    Every rule: when each BriteCo it names is another company of the name (BriteCo Lighting, Brite Co. Ltd), it is
    never a feature, and a text carrying WordPress's line naming BriteCo's own site ("The post ... appeared first on
    BriteCo", REPOST) is brite.co's own article reposted, never a feature. BriteCo's own channels are no source any
    more (featlive3c): an item on one of BriteCo's own accounts never reaches the rules (_ingest sets it aside)."""
    text = _norm(' '.join(str(e.get(k) or '') for k in ('title', 'summary', 'text', 'source')))
    if REPOST.search(text):
        return False, "brite.co's own article, reposted", []
    people = people_in(text)
    rule = src.get('rule') or 'text'
    named = [m.start() for m in BRITECO.finditer(text)]
    other = {m.start() for m in OTHER_BRITECO.finditer(text)}
    ours = [i for i in named if i not in other]
    if named and not ours:
        return False, 'another BriteCo', []
    if rule == 'query':
        return True, 'query', people
    if rule == 'trade':
        return (True, 'trade', people) if (ours or people) else (False, 'neither BriteCo nor anyone on the roster is named', [])
    if not ours:
        return False, 'BriteCo is not named', []
    if CONTEXT.search(text):
        return True, 'context', people
    if people:
        return True, 'person', people
    return False, 'no jewelry or insurance word and no one from the roster', []


def _squash(v):
    return re.sub(r'\s+', ' ', str(v or '')).strip()


def _first_sentence(s, lo, hi):
    """The index just past the first sentence end that falls between lo and hi characters, or -1."""
    for m in _SENT_END.finditer(s):
        if m.end() > hi:
            break
        if m.end() >= lo:
            return m.end()
    return -1


def _no_address(s):
    """The text before its first web address, back to its last whole sentence ('' when none is left): a card
    never shows an address, so never one of brite.co (a video's "Get your quote here: https://brite.co/")."""
    m = _ADDRESS.search(s or '')
    if not m:
        return s or ''
    head = s[:m.start()]
    ends = [x.end() for x in _SENT_END.finditer(head)]
    return head[:ends[-1]].strip() if ends else ''


def tidy(e, kind):
    """(title, summary) as a card reads them: a title without the hashtags that close it, a summary without any
    web address or closing hashtags that never repeats its title; a social post's caption (a pin's title is its
    caption, and its summary the same words again) is read once, headed by its first sentence when it is long.
    A title left empty (hashtags alone) means the piece is not shown."""
    title, summary = _squash(e.get('title')), _squash(e.get('summary'))
    tl, sl = title.lower(), summary.lower()
    if kind == 'social':
        caption = title
        if summary and (sl.startswith(tl) or tl.startswith(sl)):
            caption, summary = (summary if len(summary) > len(title) else title), ''
        caption = _HASHTAGS_END.sub('', _no_address(caption)).strip()
        title, rest = caption, ''
        if len(caption) > 100:
            # its first whole sentence heads it, never a cut inside one (a long first sentence stays whole)
            cut = _first_sentence(caption, 20, 200)
            if 0 < cut < len(caption):
                title, rest = caption[:cut].strip(), caption[cut:].strip()
            elif len(caption) > 200:          # no sentence end to head it: cut at a word, the rest read below it
                title = _plain(caption, 200)
                rest = caption[len(title):].lstrip(',;: ').strip() if caption.startswith(title) else ''
        summary = (rest + ' ' + summary).strip()
    else:
        title = _HASHTAGS_END.sub('', title).strip()
    summary = _HASHTAGS_END.sub('', _no_address(summary)).strip()
    sl, tl = summary.lower(), title.lower()
    if summary and (sl == tl or tl.startswith(sl)):
        summary = ''                          # the title again, word for word
    if not re.search(r'[^\W_]', summary):
        summary = ''                          # emoji alone say nothing a card can carry
    if not re.search(r'[^\W_]', title):
        title = ''
    return title[:200], _plain(summary, 400)


def _story(title):
    """A story's key: its title's words (a publisher's name after a dash dropped); '' when too short to tell."""
    t = _norm(title).lower()
    for sep in _TITLE_SEPS:
        if sep in t:
            t = t.split(sep)[0]
    words = re.findall(r'[a-z0-9]+', t)
    return hashlib.sha1(' '.join(words).encode()).hexdigest()[:16] if len(words) >= 5 else ''


# -------------------------------------------------------------------- lease --

_PASS = threading.Lock()
_START = threading.Lock()
_WIN = threading.Lock()
_WAKE = threading.Event()
_RUN = uuid.uuid4().hex[:10]
_HOLD = {'pid': None, 'fd': None, 'until': 0.0, 'since': 0.0}
_STARTED = {'pid': None}
_MEM = {}          # the holder's own schedule and answers: sid -> {next, at, result, words, n, fails}
_ST = {'doc': None, 'at': 0.0, 'window': False, 'tick': 0.0}
_MIGRATED = {'done': False}
_NOACCOUNTS = {'done': False}   # featlive3d: the second one-time removal ran (or its record was read) in this process
# REL-SMOKE: a dev tool's run holds the poller still (pause()): the monotonic time the hold ends, and whether the log
# has said so (one line when it starts holding still, one when it runs again, never one per renewal)
_PAUSE = {'until': 0.0, 'said': False}
_PAUSE_LOCK = threading.Lock()
PAUSE_MAX = 3600               # the longest one hold asks for (a tool renews it while it runs)
PAUSE_WAIT = 300               # how long pause() waits for a pass already going (a pass keeps BUDGET, a fetch FETCH_DEADLINE)


def _me():
    return '%s:%d' % (_RUN, os.getpid())


def _lock_path(db):
    p = getattr(db, '_persist_path', None)
    if p:
        return p + '.featured-lock'
    return None


def _lease(job=False):
    """True while THIS process holds the poller's lease (taken or renewed here). On Firestore the scheduler's job
    (job=True) also takes a lease whose holder has started no pass for TAKEOVER_IDLE: on an instance whose CPU sleeps
    between requests the holder's thread starves, and the job must still run its pass within the minute."""
    db = _db()
    now = time.time()
    if _is_firestore(db):
        if _HOLD['pid'] == os.getpid() and _HOLD['until'] - now > LEASE_SECONDS - LEASE_RENEW:
            return True
        ref = _doc('lease')
        me = _me()

        @_firestore.transactional
        def _tx(tx):
            snap = ref.get(transaction=tx)
            d = (snap.to_dict() or {}) if snap.exists else {}
            if not may_take(d, me, now, job):
                return None
            since = d.get('since') if d.get('owner') == me else now
            tx.set(ref, {'owner': me, 'until': now + LEASE_SECONDS, 'since': since, 'tick': now})
            return since
        try:
            since = _tx(db.transaction())
        except Exception as e:
            _log_change('lease', '[FEATURED] taking the poller lease failed: %r' % e)
            since = None
        if since is None:
            if _HOLD['pid'] == os.getpid():
                _HOLD.update(pid=None, until=0.0)
            return False
        fresh = _HOLD['pid'] != os.getpid()
        _HOLD.update(pid=os.getpid(), until=now + LEASE_SECONDS, since=float(since))
        if fresh:
            _took()
        return True
    if _HOLD['pid'] == os.getpid() and (_HOLD['fd'] is not None or _fcntl is None or not _lock_path(db)):
        return True
    path = _lock_path(db)
    if path and _fcntl is not None:
        try:
            fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        except OSError as e:
            _log_change('lease', '[FEATURED] the poller lock could not be opened: %r' % e)
            return False
        try:
            _fcntl.flock(fd, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        try:
            os.ftruncate(fd, 0)
            os.write(fd, str(os.getpid()).encode())
        except OSError:
            pass
        _HOLD['fd'] = fd
    _HOLD.update(pid=os.getpid(), until=float('inf'), since=now)
    _took()
    return True


def may_take(d, me, now, job=False):
    """Whether the lease document d may be taken by `me` now: it is free (its time ran out) or already mine, or, for
    the scheduler's job, its holder has started no pass for TAKEOVER_IDLE (its 'tick', stamped as it starts one)."""
    if float(d.get('until') or 0) <= now or d.get('owner') == me:
        return True
    return bool(job) and now - float(d.get('tick') or d.get('since') or 0) > TAKEOVER_IDLE


def _took():
    _MEM.clear()                   # a new holder asks every source now
    _ST.update(doc=None, at=0.0, window=False)
    _HOLD['tick_w'] = time.time()
    _log('[FEATURED] the poller runs in process %d' % os.getpid())


def _stamp(now):
    """Firestore: the holder stamps the lease as it starts a pass (at most every TICK_WRITE), and learns there that
    the lease is not its own any more (the scheduler's job took it over), letting go at once."""
    if now - float(_HOLD.get('tick_w') or 0) < TICK_WRITE:
        return True
    ref, me = _doc('lease'), _me()

    @_firestore.transactional
    def _tx(tx):
        snap = ref.get(transaction=tx)
        d = (snap.to_dict() or {}) if snap.exists else {}
        if d.get('owner') != me:
            return False
        tx.set(ref, {'tick': now}, merge=True)
        return True
    try:
        mine = _tx(_db().transaction())
    except Exception as e:
        _log_change('lease', '[FEATURED] stamping the poller lease failed: %r' % e)
        return True
    _HOLD['tick_w'] = now
    if not mine:
        _HOLD.update(pid=None, until=0.0)
        _log('[FEATURED] the poller in process %d let its lease go (another took it over)' % os.getpid())
    return mine


def holding():
    return _HOLD['pid'] == os.getpid()


def _release():
    """A process that ends cleanly hands its Firestore lease back, so the next poller takes over on its next
    ask instead of after LEASE_SECONDS. The local store's file lock goes with the process by itself."""
    db = _db()
    if _HOLD['pid'] != os.getpid() or not _is_firestore(db):
        return
    try:
        ref = _doc('lease')
        snap = ref.get(timeout=2.0)
        if snap.exists and (snap.to_dict() or {}).get('owner') == _me():
            ref.set({'owner': '', 'until': 0, 'since': 0}, timeout=2.0)
    except Exception:
        pass


atexit.register(_release)


# --------------------------------------------------------------- the store --

def _state(now, force=False):
    if force or _ST['doc'] is None or now - _ST['at'] > HEARTBEAT:
        _ST.update(doc=_get('state'), at=now)
    return _ST['doc']


def _src_state(st, sid):
    return st.setdefault('sources', {}).setdefault(sid, {})


def _spatch(ctx, s, sid, **kw):
    """One source's state moved: in this pass's copy and in the patch the pass writes. A value that did not
    change is never written (a pass that learned nothing new leaves the store byte for byte)."""
    kw = {k: v for k, v in kw.items() if s.get(k) != v}
    if kw:
        s.update(kw)
        ctx['patch'].setdefault(sid, {}).update(kw)


def _hand_keys(ctx):
    if ctx.get('hand') is None:
        keys = set()
        for snap in _db().collection('featured_content').stream():
            k = key_of(direct((snap.to_dict() or {}).get('url')))
            if k:
                keys.add(k)
        ctx['hand'] = keys
    return ctx['hand']


def _existing(ids):
    """{id: doc} for the ids the store already holds (one batched read)."""
    if not ids:
        return {}
    refs = [_db().collection(WEB).document(i) for i in ids]
    out = {}
    for snap in _db().get_all(refs):
        if snap.exists:
            out[snap.id] = snap.to_dict() or {}
    return out


def _compact(fid, d):
    return {'id': fid, 'app': d.get('app') or 'briteco', 'title': d.get('title') or '', 'blurb': d.get('blurb') or '',
            'url': d.get('url') or '', 'source': d.get('source') or '', 'kind': d.get('kind') or 'article',
            'image': d.get('image') or '', 'published_at': d.get('published_at') or '', 'rank': d.get('rank') or '',
            'people': list(d.get('people') or [])[:6], 'story': d.get('story') or '', 'key': d.get('key') or '',
            'added_at': d.get('added_at') or '', 'added_by': 'featured-sync'}


def _window_apply(add=(), drop=(), rebuild=False, batch=None):
    """The window doc: the newest WINDOW live items, merged in a transaction (Firestore) or under the process lock
    (the local store), so two writers never lose each other's item. An item added that the store holds as no longer
    live (an editor hid it while the pass read its picture) stays out. With the local store's pass batch, the window
    joins the batch and the batch is committed under the lock: the pass's one save."""
    db = _db()
    ref = _doc('window')
    add = list(add)
    drop = set(drop)

    def merged(cur, gone):
        if rebuild:
            rows = []
            q = db.collection(WEB).order_by('rank', direction=_fx.Query.DESCENDING).limit(WINDOW + 200)
            for snap in q.stream():
                d = snap.to_dict() or {}
                if d.get('status') == 'live' and d.get('rank') and not own_link(d.get('url')) and not short_link(d.get('url')):
                    rows.append(_compact(snap.id, d))
        else:
            rows = [r for r in (cur.get('items') or []) if isinstance(r, dict)]
        by = {r['id']: r for r in rows if r.get('id') not in drop}
        for r in add:
            if r.get('id') not in drop and r.get('id') not in gone:
                by[r['id']] = r
        rows = sorted(by.values(), key=lambda r: r.get('rank') or '', reverse=True)[:WINDOW]
        return {'items': rows, 'at': _now_iso(), 'n': len(rows)}

    def gone_of(snaps):
        return {sn.id for sn in snaps if sn.exists and (sn.to_dict() or {}).get('status') != 'live'}
    refs = [db.collection(WEB).document(r['id']) for r in add if r.get('id')]
    if _is_firestore(db):
        @_firestore.transactional
        def _tx(tx):
            gone = gone_of(list(tx.get_all(refs))) if refs else set()   # reads before the write, as a transaction must
            snap = ref.get(transaction=tx)
            tx.set(ref, merged((snap.to_dict() or {}) if snap.exists else {}, gone))
        _tx(db.transaction())
        if batch is not None:
            batch.commit()
    else:
        with _WIN:
            new = merged(_get('window'), gone_of(db.get_all(refs)) if refs else set())
            if batch is not None:
                batch.set(ref, new)
                batch.commit()
            else:
                ref.set(new)


def _migrated():
    """True once the one-time removal has run on this store (its record in featured_sync/migrations), read until it
    has and then kept in memory: the process that ran it knows at once, any other reads one document a call."""
    if _MIGRATED['done'] or _MIGRATED.get('seen'):
        return True
    try:
        if (_get('migrations').get(MIGRATION) or {}).get('at'):
            _MIGRATED['seen'] = True
            return True
    except Exception as e:
        _log_change('migrated', '[FEATURED] the removal record could not be read: %r' % e)
    return False


def window_items():
    """The synced half of GET /api/featured, in one read; each link served as it is stored now (clean_url: a window
    written by an earlier build may carry a tracking code), never an item on a BriteCo host, one of BriteCo's own
    accounts or a short link, nor brite.co's own article reposted. Nothing until the one-time removal has run on the
    store (featlive3c): a window an earlier build wrote holds rows of BriteCo's own channel and board, whose links (a
    video's watch page, a pin's page) cannot tell, so none of it is served before the removal judges it and draws the
    window again (the seconds after a first boot on this code)."""
    if not _db() or not _migrated():
        return []
    out = []
    for r in (_get('window').get('items') or []):
        if not isinstance(r, dict) or not r.get('title') or not r.get('url'):
            continue
        u = clean_url(direct(r['url']))
        if not u or own_link(u) or short_link(u) or REPOST.search('%s %s' % (r.get('title') or '', r.get('blurb') or '')):
            continue
        out.append(dict(r, url=u) if u != r['url'] else r)
    return out


def _mark():
    lv = _deps.get('live')
    if lv:
        try:
            lv.mark('featured')
        except Exception as e:
            _log('[FEATURED] live stamp skipped (non-fatal): %r' % e)


def _item(src, e, via, rule, people):
    """A live item document."""
    dt = e.get('published')
    now = _now_iso()
    url = e['url']
    img = clean_url(e.get('image') or '')
    if img and own_url(img):
        img = ''
    return {'app': 'briteco', 'title': (e.get('title') or '')[:200], 'blurb': (e.get('summary') or '')[:400],
            'url': url, 'key': key_of(url), 'source': (e.get('source') or src.get('label') or '')[:120],
            'kind': e.get('kind') or src.get('kind') or 'article', 'image': '', 'image_src': img,
            'image_pending': bool(img), 'people': list(people)[:6], 'story': _story(e.get('title')),
            # the instant in UTC, never only its day: a piece out five minutes reads "5m" on the shelf
            'published_at': _rank(dt), 'rank': _rank(dt) or _rank(datetime.now(timezone.utc)),
            'status': 'live', 'origin': src['id'], 'group': src.get('group') or '', 'rule': rule, 'via': via,
            'found_at': now, 'added_at': now, 'added_by': 'featured-sync'}


# ------------------------------------------------------------------ ingest --

def _stories(ctx):
    if ctx.get('stories') is None:
        ctx['stories'] = {r['story']: r for r in (_get('window').get('items') or [])
                          if isinstance(r, dict) and r.get('story')}
    return ctx['stories']


def _within(a, b, days):
    da, db_ = _when(a), _when(b)
    return bool(da and db_) and abs((da - db_).total_seconds()) <= days * 86400


def _ingest(src, entries, via, ctx):
    """Fold entries into the store by the rules. Returns the live items written."""
    cands = []
    for e in entries:
        url = clean_url(direct(e.get('url')))   # a Google redirect is stored as the page it opens
        if not url or not e.get('title'):
            continue
        title, summary = tidy(e, e.get('kind') or src.get('kind') or 'article')
        if not title:
            ctx['out'] += 1                   # hashtags alone: nothing a card could say
            continue
        if own_url(url) or is_own(e.get('publisher_host') or '') or (src.get('group') == 'news' and _own_name(e.get('source'))):
            ctx['own'] += 1                   # BriteCo's own page: never stored, so never shown or linked
            if _account(url):
                ctx['acct'] = ctx.get('acct', 0) + 1   # featlive3d: the log counts the accounts' apart (_log_dropped)
            continue
        if own_link(e.get('publisher_url') or '') or _own_channel(e.get('channel')):
            # featlive3c: a piece BriteCo's own account published (its page is caught above: own_url reads the accounts
            # too), by its publisher's address or its YouTube channel: never stored, from any source
            ctx['own'] += 1
            if _own_channel(e.get('channel')) or own_account(e.get('publisher_url') or ''):
                ctx['acct'] = ctx.get('acct', 0) + 1
            continue
        if short_link(url):
            ctx['out'] += 1                   # a short link: where it goes cannot be told, so it is set aside
            continue
        ok, rule, people = judge(src, e)
        if not ok:
            ctx['out'] += 1
            continue
        k = key_of(url)
        if k:
            cands.append((item_id(k), k, dict(e, url=url, title=title, summary=summary), rule, people))
    if not cands:
        return []
    have = _existing(list({c[0] for c in cands}))
    hand = _hand_keys(ctx)
    stories = _stories(ctx)
    # the local store: into the pass's one batch (one save a pass); otherwise a batch of its own, committed here
    own_batch = ctx.get('batch') is None
    batch, writes, live, gone = (_db().batch() if own_batch else ctx['batch']), 0, [], []
    for fid, k, e, rule, people in cands:
        if fid in ctx['written'] or k in hand:
            continue
        old = have.get(fid)
        if old:
            if old.get('status') == 'live':
                # a later answer carries what an earlier one did not (a summary, a picture, the people)
                patch = {}
                if e.get('summary') and not old.get('blurb'):
                    patch['blurb'] = e['summary'][:400]
                img = clean_url(e.get('image') or '')
                if img and not own_url(img) and not old.get('image') and not old.get('image_src'):
                    patch.update(image_src=img, image_pending=True)
                if people and not old.get('people'):
                    patch['people'] = list(people)[:6]
                if patch:
                    batch.set(_db().collection(WEB).document(fid), patch, merge=True)
                    writes += 1
                    live.append(_compact(fid, dict(old, **patch)))
            continue                          # hidden, set aside or a twin: it stays as it is
        doc = _item(src, e, via, rule, people)
        twin = stories.get(doc['story']) if doc['story'] else None
        if twin and twin.get('id') != fid and _within(twin.get('rank'), doc['rank'], STORY_DAYS):
            if host_of(twin.get('url')) == 'news.google.com' and host_of(e['url']) != 'news.google.com':
                # the publisher's own page replaces Google's redirect to it
                batch.set(_db().collection(WEB).document(twin['id']), {'status': 'dup', 'story_of': fid}, merge=True)
                gone.append(twin['id'])
            else:
                ctx['dups'] += 1
                continue
        batch.set(_db().collection(WEB).document(fid), doc)
        writes += 1
        ctx['written'].add(fid)
        if doc.get('image_pending'):
            ctx['fresh_pics'][fid] = doc      # its picture is copied in this same pass, before the batch goes
        c = _compact(fid, doc)
        live.append(c)
        if doc['story']:
            stories[doc['story']] = c
    if writes and own_batch:
        batch.commit()
    if gone:
        ctx['drop'].extend(gone)
    ctx['live'].extend(live)
    return live


# ---------------------------------------------------------------- pictures --

def picture_dir():
    """The local store's picture folder (a server without Cloud Storage), or ''."""
    p = getattr(_db(), '_persist_path', None)
    return (p + '.featured-media') if p else ''


def picture_path(name):
    if not re.fullmatch(r'[0-9a-f]{64}\.(?:jpg|png|webp)', name or ''):
        return ''
    d = picture_dir()
    p = os.path.join(d, name) if d else ''
    return p if p and os.path.isfile(p) else ''


def _store_picture(data, mime, ext):
    """Into BriteSide's own storage: the media bucket where the server has Cloud Storage (read through the app by
    signed-in people, as every upload, MEDIA-WALL), else the local store's picture folder. Its own address, or ''."""
    name = hashlib.sha256(data).hexdigest() + ext
    gcs, bucket = _deps.get('gcs_client'), _deps.get('media_bucket')
    if gcs and bucket:
        blob = gcs.bucket(bucket).blob('media/featured/' + name)
        blob.upload_from_string(data, content_type=mime)
        return 'https://storage.googleapis.com/%s/media/featured/%s' % (bucket, name)
    d = picture_dir()
    if not d:
        return ''
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, name)
    if not os.path.isfile(path):
        tmp = path + '.tmp-%d' % os.getpid()
        with open(tmp, 'wb') as f:
            f.write(data)
        os.replace(tmp, path)
    return '/api/media/featured/' + name


def copy_picture(src_url, end):
    """(our address, '') or ('', why). A picture is read once, through the same wall, at most
    PICTURE_MAX_BYTES, a still JPEG, PNG or WebP by its own bytes, re-encoded by the upload's own pass."""
    url = clean_url(src_url)
    if not url or own_url(url):
        return '', 'own' if url else 'address'
    try:
        status, body, _h, _u = fetch(url, purpose='image', cap=PICTURE_MAX_BYTES, end=end,
                                     headers={'Accept': 'image/webp,image/jpeg,image/png;q=0.9,*/*;q=0.1'})
    except FetchError as e:
        return '', e.kind
    if status != 200 or not body:
        return '', 'refused %s' % status
    mime = (_deps.get('detect_mime') or (lambda b: ''))(body)
    if mime not in PICTURE_TYPES:
        return '', 'type %s' % (mime or 'unknown')
    refusal = (_deps.get('pixel_refusal') or (lambda b: ''))(body)
    if refusal or (_deps.get('is_animated') or (lambda b, m: False))(body, mime):
        return '', 'pixels' if refusal else 'animated'
    opt = _deps.get('optimize_image')
    if not opt:
        return '', 'no picture pass on this server'
    try:
        data, out_mime, ext = opt(body, mime)
    except Exception as e:
        return '', 'unreadable %s' % e.__class__.__name__
    if not ext or out_mime not in PICTURE_TYPES:
        return '', 'not re-encoded'
    try:
        mine = _store_picture(data, out_mime, ext)
    except Exception as e:
        return '', 'store %s' % e.__class__.__name__
    return (mine, '') if mine else ('', 'no storage on this server')


def _copy_pictures(ctx, end):
    """The waiting pictures, a few a pass, each host at its pace; a transient failure is asked again. Only a live
    item's picture is read: one set aside, hidden or a twin never gets a copy (its wait is simply ended)."""
    if not (_deps.get('gcs_client') and _deps.get('media_bucket')) and not picture_dir():
        return
    batch = ctx.get('batch')

    def put(fid, patch):
        ref = _db().collection(WEB).document(fid)
        if batch is not None:
            batch.set(ref, patch, merge=True)
        else:
            ref.set(patch, merge=True)
    rows = [(fid, d) for fid, d in ctx['fresh_pics'].items()]      # this pass's own items, not yet in the store
    seen = {fid for fid, _d in rows}
    for snap in _db().collection(WEB).where('image_pending', '==', True).limit(PICTURES_PER_PASS * 3).stream():
        if snap.id not in seen:
            rows.append((snap.id, snap.to_dict() or {}))
    done = 0
    for fid, d in rows:
        if d.get('status') != 'live':
            put(fid, {'image_pending': False})   # nothing a card shows: never read
            continue
        if done >= PICTURES_PER_PASS or time.monotonic() > end - 2:
            break
        src = d.get('image_src') or ''
        if host_wait(host_of(src)) > 3:
            continue
        mine, why = copy_picture(src, end)
        if why == 'busy':
            continue
        done += 1
        tries = int(d.get('image_tries') or 0) + 1
        patch = {'image_tries': tries}
        if mine:
            patch.update(image=mine, image_pending=False, image_fail='')
        elif why in ('timeout', 'unreachable') and tries < PICTURE_TRIES:
            pass                              # asked again on a later pass
        else:
            patch.update(image_pending=False, image_fail=why[:80])
        put(fid, patch)
        if fid in ctx['fresh_pics']:
            ctx['fresh_pics'][fid] = dict(d, **patch)
        if mine:
            ctx['pictures'].append(_compact(fid, dict(d, **patch)))
    _copy_hand_pictures(ctx, end)


def _copy_hand_pictures(ctx, end):
    """A picture an editor's hand item names is copied too (its address kept beside it, never in the item)."""
    now = time.monotonic()
    if now - _ST.get('hand_pics', -1e9) < 600:
        return
    _ST['hand_pics'] = now
    have = _get('hand-pictures').get('map') or {}
    add = {}
    for snap in _db().collection('featured_content').stream():
        img = clean_url((snap.to_dict() or {}).get('image') or '')
        k = hashlib.sha1(img.encode()).hexdigest()[:20] if img else ''
        if not img or own_url(img) or k in have or time.monotonic() > end - 2:
            continue
        mine, why = copy_picture(img, end)
        if why in ('busy', 'timeout', 'unreachable'):
            continue
        add[k] = mine or ''
    if add:
        patch = {'map': add, 'at': _now_iso()}
        if ctx.get('batch') is not None:
            ctx['batch'].set(_doc('hand-pictures'), patch, merge=True)
        else:
            _merge('hand-pictures', patch)


def hand_picture(img, cache):
    """The copy of a hand item's picture, or '' (never the source's own address)."""
    u = clean_url(img or '')
    if not u or own_url(u):
        return ''
    if 'map' not in cache:
        cache['map'] = _get('hand-pictures').get('map') or {} if _db() else {}
    return cache['map'].get(hashlib.sha1(u.encode()).hexdigest()[:20]) or ''


# ------------------------------------------------------- the one-time removal --

def _legacy_source(d, account=''):
    """The source an earlier build's row is judged as: one of BriteCo's own accounts (featlive3c: its rows are set
    aside, never judged, and the second removal deletes them, featlive3d), else the earlier build's news search, which
    read "BriteCo" with "insurance" in the whole article."""
    if account:
        origin = d.get('origin') or ''
        return {'id': origin, 'group': d.get('group') or origin, 'rule': '', 'label': '',
                'kind': d.get('kind') or 'article'}
    return {'id': 'gn-briteco', 'group': 'news', 'rule': 'query', 'label': '', 'kind': d.get('kind') or 'article'}


def _backup(db, name=MIGRATION):
    """The local store's file copied beside it before a one-time removal (briteside-backend, 2026-11-15: the rows
    it removes exist nowhere afterwards): <store>.pre-<name>-<stamp>.json (pre-nobrite1, and featlive3d's
    pre-noaccounts1), as /api/dev/restore keeps its pre-restore copy; a rerun in the same second as an earlier try (a
    kill, then a restart) takes the next free name, <stamp>-2 and on, so an earlier copy is never overwritten and the
    rerun is never held back by its name. (True, the copy's path), (True, '') on a store without a file, or (False,
    why)."""
    path = getattr(db, '_persist_path', None)
    if not path:
        return True, ''
    if not os.path.isfile(path):
        return True, ''                       # nothing saved yet: nothing to lose
    stem = path[:-5] if path.endswith('.json') else path
    base = '%s.pre-%s-%s' % (stem, name, datetime.now().strftime('%Y%m%d-%H%M%S'))
    dest = base + '.json'
    for n in range(2, 100):
        if not os.path.exists(dest):
            break
        dest = '%s-%d.json' % (base, n)
    try:
        if os.path.exists(dest):
            raise OSError('%s exists' % dest)
        shutil.copy2(path, dest)
        if os.path.getsize(dest) != os.path.getsize(path):
            raise OSError('the copy is short')
    except OSError as e:
        return False, repr(e)
    return True, dest


def migrate(ctx=None):
    """Required 2026-11-15: once, through the app's own data layer, the rows from brite.co
    and the state its sources kept go; every row kept is judged by the new rules. The local store's file is copied
    beside it first, and nothing is removed when that copy fails. Idempotent: its record in featured_sync/migrations
    stops it, and a second run would find nothing to remove. The local store takes it all in one batch (one save);
    on Firestore (500 writes a batch) a moved row's new copy is written before its old one goes, and the counts
    carry across a rerun after a kill (the progress kept beside the record, in the same batch)."""
    if _MIGRATED['done']:
        return None
    if time.monotonic() < _MIGRATED.get('next', 0.0):
        return None
    mig = _get('migrations')
    if (mig.get(MIGRATION) or {}).get('at'):
        _MIGRATED['done'] = True
        return None
    db = _db()
    prog = mig.get(MIGRATION + '_progress') or {}     # what a run a kill cut short already removed
    final = {}     # every row that stays, by the id it stays under: kept and set aside are counted once each, even on
                   # a rerun that meets a row's new copy beside its old one
    accounts = {}  # featlive3c: the rows set aside as BriteCo's own accounts', by the id they stay under
    sets, gone_own, gone_moved, gone_docs = [], [], [], []
    for snap in db.collection(WEB).stream():
        d = snap.to_dict() or {}
        ref = db.collection(WEB).document(snap.id)
        if site_link(d.get('url')) or d.get('origin') in LEGACY_OWN_SOURCES:
            gone_own.append(ref)
            continue
        # featlive3c: a row the earlier build read from BriteCo's own YouTube channel or Pinterest board, or one whose
        # link is on any of BriteCo's own accounts, is set aside, never shown; the second removal, which runs right
        # after this one in the same pass, deletes it (featlive3d: BriteSide never stores them)
        account = LEGACY_ACCOUNT_SOURCES.get(d.get('origin') or '') or own_account(d.get('url'))
        if d.get('rule') and not account:
            final[snap.id] = d.get('status') or 'live'    # already this build's
            continue
        src = _legacy_source(d, account)
        url = clean_url(direct(d.get('url')))
        e = {'url': url, 'title': d.get('title') or '', 'summary': d.get('blurb') or '', 'source': d.get('source') or '',
             'text': ' '.join(str(d.get(x) or '') for x in ('title', 'blurb'))}
        if account:
            ok, rule, people = False, account, []
        else:
            ok, rule, people = judge(src, e) if url else (False, 'no address', [])
        if ok and short_link(url):
            ok, rule, people = False, 'a short link', []
        if ok and src['group'] == 'news' and _own_name(d.get('source')):
            ok, rule, people = False, "BriteCo's own site", []
        title, blurb = tidy(e, d.get('kind') or src['kind'])
        if ok and not title:
            ok, rule, people = False, 'hashtags alone', []
        img = clean_url(d.get('image') or d.get('image_src') or '')
        if own_url(img):
            img = ''
        new = dict(d)
        if ok:
            new.update(title=title, blurb=blurb)   # read as a new piece is; one set aside keeps its words as they were
        new.update(url=url or d.get('url') or '', key=key_of(url) if url else d.get('key') or '', group=src['group'],
                   people=people, story=_story(title or d.get('title')), image='', image_src=img,
                   # a piece set aside is never shown, so its picture is never read
                   image_pending=bool(img) and ok, rule=rule if ok else '', why='' if ok else rule)
        new.pop('meta', None)
        if not ok:
            new['status'] = 'rejected'
            new.pop('rank', None)
        nid = item_id(new['key']) if new['key'] else snap.id
        final[nid] = new.get('status') or 'live'
        if account:
            accounts[nid] = account
        sets.append((db.collection(WEB).document(nid), new))
        if nid != snap.id:
            gone_moved.append(ref)             # its old copy goes after the new one is written
    for snap in db.collection(STATE).stream():
        if snap.id == 'queue' or snap.id.startswith('queue-') or snap.id.startswith('child-'):
            gone_docs.append(_doc(snap.id))
    rejected = sum(1 for v in final.values() if v == 'rejected')
    kept = len(final) - rejected
    on_accounts = sum(1 for nid in accounts if final.get(nid) == 'rejected')
    # a document some row is written to is never deleted (a row moved onto another's old id keeps its new copy)
    written = {ref.path for ref, _data in sets}
    gone_own = [r for r in gone_own if r.path not in written]
    gone_moved = [r for r in gone_moved if r.path not in written]
    st = _get('state')
    st_new = None
    if st:
        changed = False
        for k in ('sitemaps', 'backfill', 'reconciled_at', 'pending'):
            if k in st:
                st.pop(k)
                changed = True
        for k in ('sources', 'websub'):
            # the brite.co sources' state, and (featlive3c) that of the sources on BriteCo's own accounts
            for sid in LEGACY_OWN_SOURCES + tuple(LEGACY_ACCOUNT_SOURCES):
                if sid in (st.get(k) or {}):
                    st[k].pop(sid)
                    changed = True
        for sid in ('site',) + tuple(LEGACY_ACCOUNT_SOURCES):
            if sid in (st.get('pushes') or {}):
                st['pushes'].pop(sid)
                changed = True
        st_new = st if changed else None
    # every new copy first, then what goes: a kill between two batches never loses a row
    ops = [('set', ref, data, '') for ref, data in sets] + [('delete', ref, None, 'removed') for ref in gone_own] \
        + [('delete', ref, None, 'moved') for ref in gone_moved] + [('delete', ref, None, 'docs') for ref in gone_docs]
    if st_new is not None:
        ops.append(('set', _doc('state'), st_new, ''))
    where = ''
    if ops:
        ok, where = _backup(db)               # the store as it stands, beside it, before anything goes
        if not ok:
            _MIGRATED['next'] = time.monotonic() + 600
            _log_change('migrate', '[FEATURED] one-time removal waits: the store could not be copied first (%s); '
                                   'nothing was removed' % where)
            return None
    base = {k: int(prog.get(k) or 0) for k in ('removed', 'moved', 'docs')}
    total = {'removed': base['removed'] + len(gone_own), 'moved': base['moved'] + len(gone_moved),
             'docs': base['docs'] + len(gone_docs)}
    rec = {'at': _now_iso(), 'removed': total['removed'], 'kept': kept, 'rejected': rejected, 'moved': total['moved'],
           'docs': total['docs'], 'accounts': on_accounts, 'backup': os.path.basename(where) if where else ''}
    removed, docs = total['removed'], total['docs']
    if not _is_firestore(db):
        # one batch, one save: the file holds the store before the removal or after it, never a part of it
        b = db.batch()
        for op, ref, data, _what in ops:
            if op == 'delete':
                b.delete(ref)
            else:
                b.set(ref, data)
        b.set(_doc('migrations'), {MIGRATION: rec}, merge=True)
        b.commit()
        _window_apply(rebuild=True)
    else:
        done = dict(base)
        for i in range(0, len(ops), 400):      # Firestore takes at most 500 writes in one batch
            b = db.batch()
            for op, ref, data, what in ops[i:i + 400]:
                if op == 'delete':
                    b.delete(ref)
                    done[what] += 1
                else:
                    b.set(ref, data)
            # the counts so far ride in the same batch, so a kill between two batches loses none of them
            b.set(_doc('migrations'), {MIGRATION + '_progress': dict(done)}, merge=True)
            b.commit()
        _window_apply(rebuild=True)
        _merge('migrations', {MIGRATION: rec})
    _ST.update(doc=None, at=0.0)
    _MIGRATED['done'] = True
    _log('[FEATURED] one-time removal: %d featured items from brite.co and %d documents its sitemap kept removed; '
         '%d items kept and judged by the new rules, %d of them set aside (%d from BriteCo\'s own accounts, which the '
         'second removal deletes next)%s'
         % (removed, docs, kept + rejected, rejected, on_accounts, ('; the store before it: ' + where) if where else ''))
    if removed or rejected:
        _mark()
    return rec


def _own_row(d):
    """featlive3d: why a stored featured_web row is BriteCo's own, else '': 'brite.co' or the name of the account
    (OWN_ACCOUNTS), by its page (own_account and site_link: a lookalike spelling and any wrapper included), its
    channel (the earlier build's sources on BriteCo's own YouTube channel and Pinterest board, whose rows' links, a
    video's watch page or a pin, cannot tell), its publisher (a news piece BriteCo's own site published) or the why
    the first removal wrote when it set the row aside as BriteCo's own (OWN_WHYS). A row of anyone else, set aside or
    hidden or live, is never one."""
    url = str(d.get('url') or '')
    account = own_account(url)
    if account:
        return account
    if site_link(url):
        return 'brite.co'
    origin = str(d.get('origin') or '')
    if origin in LEGACY_ACCOUNT_SOURCES:
        return LEGACY_ACCOUNT_SOURCES[origin]
    if origin in LEGACY_OWN_SOURCES:
        return 'brite.co'
    why = str(d.get('why') or '')
    if d.get('status') == 'rejected' and why in OWN_WHYS:
        return 'brite.co' if why == "BriteCo's own site" else why
    if d.get('group') == 'news' and _own_name(d.get('source')):
        return 'brite.co'
    return ''


def _own_hand(d):
    """featlive3d: 'brite.co' or the account's name when a piece entered by hand opens a page of BriteCo's own (its
    link, a lookalike spelling and any wrapper included), else ''. Only the link is read: a piece's source is what an
    editor typed (the BriteShadow and BriteAcademy teasers say BriteCo internal and link nowhere)."""
    url = str(d.get('url') or '')
    if not url:
        return ''
    account = own_account(url)
    if account:
        return account
    return 'brite.co' if site_link(url) else ''


def remove_own():
    """featlive3d (Required 2026-11-15: BriteSide never opens, stores or links to BriteCo's own social media accounts, and
    the stored brite.co rows are removed). Once, after the first removal, in the
    lease holder's pass (so the debug reloader's watching parent, which serves nothing, never runs it), every stored
    row of BriteCo's own is deleted through the app's own data layer: each featured_web row whose page, publisher or
    channel is BriteCo's own (_own_row: the 36 rows of its YouTube channel and Pinterest board the first removal set
    aside among them) and each piece entered by hand whose page is (_own_hand: the post on BriteCo's LinkedIn page and
    the pieces on brite.co). Before its first write the local store's file is copied beside it
    (<store>.pre-noaccounts1-<stamp>.json), and nothing changes when that copy fails (asked again after 10 minutes); a
    store with nothing to remove gets its record alone, with nothing to copy. featured_sync/migrations.noaccounts1
    records it, so it never runs again: on the local store in the same batch as the deletes (one save, so the file
    holds the store before or after, never a part); on Firestore after its batches of 400, the counts so far riding in
    each (noaccounts1_progress), so a kill between two batches and a rerun end with the clean run's counts. A deleted
    row still in the window leaves it in the same write. The log names the counts and the copy."""
    if _NOACCOUNTS['done'] or not _MIGRATED['done']:
        return None                           # once, and only after the first removal has judged an earlier build's rows
    if time.monotonic() < _NOACCOUNTS.get('next', 0.0):
        return None
    mig = _get('migrations')
    if (mig.get(OWN_MIGRATION) or {}).get('at'):
        _NOACCOUNTS['done'] = True
        return None
    db = _db()
    prog = mig.get(OWN_MIGRATION + '_progress') or {}   # what a run a kill cut short already removed (Firestore)
    kinds = ('accounts', 'site', 'hand_accounts', 'hand_site')
    gone, ids = [], set()
    for snap in db.collection(WEB).stream():
        why = _own_row(snap.to_dict() or {})
        if why:
            gone.append((db.collection(WEB).document(snap.id), 'site' if why == 'brite.co' else 'accounts'))
            ids.add(snap.id)
    for snap in db.collection('featured_content').stream():
        why = _own_hand(snap.to_dict() or {})
        if why:
            gone.append((db.collection('featured_content').document(snap.id),
                         'hand_site' if why == 'brite.co' else 'hand_accounts'))
    win = [r.get('id') for r in (_get('window').get('items') or []) if isinstance(r, dict) and r.get('id') in ids] \
        if ids else []
    where = ''
    if gone:
        ok, where = _backup(db, OWN_MIGRATION)   # the store as it stands, beside it, before anything goes
        if not ok:
            _NOACCOUNTS['next'] = time.monotonic() + 600
            _log_change('noaccounts', "[FEATURED] the removal of BriteCo's own featured rows waits: the store could not "
                                      "be copied first (%s); nothing was removed" % where)
            return None
    total = {k: int(prog.get(k) or 0) for k in kinds}
    for _ref, what in gone:
        total[what] += 1
    rec = dict(total, at=_now_iso(), backup=os.path.basename(where) if where else '')
    if not _is_firestore(db):
        b = db.batch()
        for ref, _what in gone:
            b.delete(ref)
        b.set(_doc('migrations'), {OWN_MIGRATION: rec}, merge=True)
        if win:
            _window_apply(drop=win, batch=b)  # the window joins the batch, which it commits: one save
        else:
            b.commit()
    else:
        done = {k: int(prog.get(k) or 0) for k in kinds}
        for i in range(0, len(gone), 400):     # Firestore takes at most 500 writes in one batch
            b = db.batch()
            for ref, what in gone[i:i + 400]:
                b.delete(ref)
                done[what] += 1
            # the counts so far ride in the same batch, so a kill between two batches loses none of them
            b.set(_doc('migrations'), {OWN_MIGRATION + '_progress': dict(done)}, merge=True)
            b.commit()
        if win:
            _window_apply(drop=win)
        _merge('migrations', {OWN_MIGRATION: rec})
    _NOACCOUNTS['done'] = True
    rows, hand = total['accounts'] + total['site'], total['hand_accounts'] + total['hand_site']
    if rows or hand:
        _log("[FEATURED] BriteCo's own featured rows removed in process %d, never to be stored again: %d featured %s "
             "(%d from BriteCo's own accounts, %d from brite.co) and %d %s entered by hand (%d on BriteCo's own "
             "accounts, %d on brite.co)%s"
             % (os.getpid(), rows, 'item' if rows == 1 else 'items', total['accounts'], total['site'], hand,
                'piece' if hand == 1 else 'pieces', total['hand_accounts'], total['hand_site'],
                ('; the store before it: ' + where) if where else ''))
        _mark()                               # an editor's open line about the hand pieces moves at once
    else:
        _log("[FEATURED] BriteCo's own featured rows: none stored, nothing removed (process %d)" % os.getpid())
    return rec


# ----------------------------------------------------------------- sources --

def _answer(src, s, result, ctx, words='', n=0, err=None, conditional=None):
    """Record one answer: in memory always, in the store only when its meaning changed or the heartbeat is
    due (a 304 writes nothing). result: new | same | error | robots."""
    now = time.time()
    m = _MEM.setdefault(src['id'], {})
    prev = m.get('result')
    m.update(at=now, result=result, words=words, n=n)
    every = src.get('every') or (EVERY_FAST if (conditional or s.get('conditional')) else EVERY)
    patch = {}
    if conditional and not s.get('conditional'):
        patch['conditional'] = True
    if result == 'robots':
        # its robots.txt asks robots not to read it, or (words 'site') the site turns robots away (401 or 403): the
        # site's own choice, never an outage, so no alarm; looked at again hourly
        m['next'] = time.monotonic() + EVERY_ROBOTS
        m['fails'] = 0
        if not s.get('robots') or s.get('words') != words:
            patch.update(robots=True, fail_streak=0, failing_since='', fail_kind='')
            _log_change('robots-' + src['id'], '[FEATURED] %s: %s' % (src['name'], 'the site turns robots away' if words == 'site'
                                                                       else 'its robots.txt asks robots not to read it'))
    elif result == 'error':
        m['fails'] = int(m.get('fails') or s.get('fail_streak') or 0) + 1
        wait = min(BACKOFF_MAX, every * (2 ** min(m['fails'] - 1, 6)))
        if err is not None and err.retry_after:
            wait = max(wait, err.retry_after)
        m['next'] = time.monotonic() + wait
        kind = 'down' if (err is None or err.kind in ('timeout', 'unreachable')) else 'error'
        if not s.get('failing_since'):
            patch.update(fail_streak=m['fails'], failing_since=_iso(now), fail_kind=kind)
            _log_change('fail-' + src['id'], '[FEATURED] %s is failing (%s): %s' % (src['name'], kind, err.detail if err else ''))
        if s.get('robots'):
            patch['robots'] = False
    else:
        if m.get('fails') or s.get('fail_streak') or s.get('failing_since') or s.get('robots'):
            patch.update(fail_streak=0, failing_since='', fail_kind='', robots=False)
            _log_change('fail-' + src['id'], '[FEATURED] %s answers again' % src['name'])
        m['fails'] = 0
        m['next'] = time.monotonic() + every
        if result == 'new':
            patch['new_at'] = _iso(now)
    beat = now - float(s.get('answer_epoch') or 0) >= (HEARTBEAT_SHARED if _is_firestore(_db()) else HEARTBEAT)
    if patch or beat or (prev != result and result != 'same'):
        patch.update(answer_at=_iso(now), answer_epoch=now, result=result, words=words, n=n)
        if result in ('new', 'same'):
            patch['ok_at'] = _iso(now)   # the last success: a search away longer than a day asks for everything since
        _spatch(ctx, s, src['id'], **patch)


def _validators(hdrs):
    out = {}
    if hdrs.get('etag'):
        out['etag'] = hdrs['etag'][:200]
    if hdrs.get('last-modified'):
        out['last_modified'] = hdrs['last-modified'][:100]
    return out


def _cond_headers(s, accept):
    h = {'Accept': accept}
    if s.get('etag'):
        h['If-None-Match'] = s['etag']
    if s.get('last_modified'):
        h['If-Modified-Since'] = s['last_modified']
    return h


def _fail(src, s, ctx, e):
    if e.kind == 'robots':
        return _answer(src, s, 'robots', ctx, words='robots')
    return _answer(src, s, 'error', ctx, words=e.kind, err=e)


def _fresh(src, s, ctx, entries, via):
    """The entries this source has not listed before, folded in. Its seen list (item ids, newest first) is written
    only when something new came, so an answer with nothing new writes nothing, however its order moved (a search
    asking for one roster person at a time answers differently each time). How many went live."""
    listed = [(item_id(k), e) for k, e in ((key_of(clean_url(direct(e.get('url')))), e) for e in entries) if k]
    seen = list(s.get('seen') or [])
    known = set(seen)
    fresh = [(i, e) for i, e in listed if i not in known]
    items = _ingest(src, [e for _i, e in fresh], via, ctx) if fresh else []
    if fresh:
        _spatch(ctx, s, src['id'], seen=(list(dict.fromkeys(i for i, _e in fresh)) + seen)[:SEEN_MAX])
    return len(items)


def _discover(src, s, ctx, end, force=False):
    """(a publication's feed, as its own page head names it, read at most once a day; '' when none) and the
    FetchError that stopped the read, if one did. The caller answers for the source."""
    if s.get('feed') and not force:
        return s['feed'], None
    if force and time.time() - _epoch(s.get('found_at')) < 86400:
        return s.get('feed') or src.get('url') or '', None
    try:
        status, body, _h, final = fetch(src['site'], headers={'Accept': 'text/html,application/xhtml+xml'},
                                        cap=HEAD_CAP, stop=b'</head>', end=end)
    except FetchError as e:
        return '', e
    links = parse_alternates(body, final) if status == 200 else []
    if not links:
        _spatch(ctx, s, src['id'], found_at=_now_iso())
        return '', FetchError('refused', 'its page names no feed', status)
    _spatch(ctx, s, src['id'], feed=links[0][:URL_MAX], found_at=_now_iso(), etag='', last_modified='', digest='')
    _EXTRA_HOSTS.add(host_of(links[0]))
    return links[0], None


def _moved(src, s, ctx, end, url):
    """A trade feed that stopped answering as itself: True when its page names another feed now (asked next beat)."""
    if not src.get('site'):
        return False
    found, _err = _discover(src, s, ctx, end, force=True)
    return bool(found) and found != url


def _poll_feed(src, st, ctx, end):
    s = _src_state(st, src['id'])
    url = s.get('feed') or src.get('url') or ''
    if not url and src.get('site'):
        url, err = _discover(src, s, ctx, end)
        if not url:
            if err is not None and err.kind != 'busy':
                _fail(src, s, ctx, err)
            return
    try:
        status, body, hdrs, _u = fetch(url, cap=_feed_cap(), headers=_cond_headers(s, FEED_ACCEPT), end=end)
    except FetchError as e:
        if e.kind == 'busy':
            return
        if e.kind in ('blocked', 'refused') and _moved(src, s, ctx, end, url):
            return                             # moved: its new feed is asked on the next beat
        return _fail(src, s, ctx, e)
    if status == 304:
        return _answer(src, s, 'same', ctx, words='same', conditional=True)
    if status in (401, 403):
        return _answer(src, s, 'robots', ctx, words='site')   # a site that turns robots away: its choice, no alarm
    if status in (404, 410) and _moved(src, s, ctx, end, url):
        return
    if status != 200:
        return _answer(src, s, 'error', ctx, words='refused',
                       err=FetchError('refused', str(status), status, _retry_after(hdrs.get('retry-after'))))
    digest = hashlib.sha1(body).hexdigest()
    val = _validators(hdrs)
    if digest == s.get('digest'):
        if val and any(s.get(k) != v for k, v in val.items()):
            _spatch(ctx, s, src['id'], **val)
        return _answer(src, s, 'same', ctx, words='same')
    try:
        entries, meta = parse_feed(body, src)
    except FetchError as e:
        if _moved(src, s, ctx, end, url):
            return
        return _answer(src, s, 'error', ctx, words='unreadable', err=e)
    n = _fresh(src, s, ctx, entries, 'feed')
    patch = dict(val, digest=digest)
    if not src.get('hub'):
        if meta.get('hub') and meta.get('self'):
            patch.update(hub=meta['hub'][:300], topic=meta['self'][:300])   # judged where it is used (_hub_topic)
        elif s.get('hub') or s.get('topic'):
            patch.update(hub='', topic='')   # the feed names no hub any more: no instant updates to claim
    _spatch(ctx, s, src['id'], **patch)
    _answer(src, s, 'new' if n else 'same', ctx, words='new' if n else 'same', n=n)


def _feed_cap():
    from backend.featured import FEED_MAX_BYTES
    return FEED_MAX_BYTES


def _win(w):
    """A waiting window as (from, to, kind), stored as a map {from, to, kind} (Firestore refuses an array directly
    inside an array, briteside-backend 2026-11-15); a list of three, as the first build of this code stored it, is
    read too. None for anything else."""
    if isinstance(w, dict):
        t = (w.get('from'), w.get('to'), w.get('kind'))
    elif isinstance(w, (list, tuple)) and len(w) == 3:
        t = tuple(w)
    else:
        return None
    return t if all(isinstance(x, str) and x for x in t) else None


def _wins(s):
    return [t for t in (_win(w) for w in (s.get('windows') or [])) if t]


def _win_doc(t):
    return {'from': t[0], 'to': t[1], 'kind': t[2]}


def _windows_add(ctx, s, sid, wins, front=False):
    cur = _wins(s)
    for w in wins:
        t = _win(w)
        if t and t not in cur:
            cur = ([t] + cur) if front else (cur + [t])
    _spatch(ctx, s, sid, windows=[_win_doc(t) for t in cur[:WINDOWS_MAX]])


def _plan_windows(src, s, ctx, now):
    """The past year once (month by month, newest first), the last 30 days again every day."""
    if not s.get('backfill_at'):
        today = datetime.fromtimestamp(now, timezone.utc).date()
        wins, hi = [], today + timedelta(days=1)
        for _i in range(BACKFILL_MONTHS):
            lo = (hi - timedelta(days=1)).replace(day=1)
            wins.append((lo.isoformat(), hi.isoformat(), 'backfill'))
            hi = lo
        _windows_add(ctx, s, src['id'], wins)
        _spatch(ctx, s, src['id'], backfill_at=_iso(now), recheck_at=_iso(now))
    elif now - _epoch(s.get('recheck_at')) >= RECHECK_EVERY:
        _windows_add(ctx, s, src['id'], [(_day(now - RECHECK_DAYS * 86400), _day(now + 86400), 'recheck')])
        _spatch(ctx, s, src['id'], recheck_at=_iso(now))


def _split(win):
    lo, hi = datetime.strptime(win[0], '%Y-%m-%d'), datetime.strptime(win[1], '%Y-%m-%d')
    days = (hi - lo).days
    if days <= 1:
        return None
    mid = lo + timedelta(days=days // 2)
    return [(mid.strftime('%Y-%m-%d'), win[1], win[2]), (win[0], mid.strftime('%Y-%m-%d'), win[2])]


def _poll_gnews(src, st, ctx, end, window=None):
    s = _src_state(st, src['id'])
    now = time.time()
    if window is None:
        ok = _epoch(s.get('ok_at'))
        if ok and now - ok > CATCHUP_AFTER:
            # away longer than a day's search holds: everything since the last success, in windows (asked again
            # until it answers, so the last success is now the window's own start)
            _windows_add(ctx, s, src['id'], [(_day(ok - 86400), _day(now + 86400), 'catch-up')], front=True)
            _spatch(ctx, s, src['id'], ok_at=_iso(now))
        q = src['q'] + ' when:1d'
    else:
        q = src['q'] + ' after:%s before:%s' % (window[0], window[1])
    url = _EP['gnews'] + '?' + urlencode({'q': q, 'hl': 'en-US', 'gl': 'US', 'ceid': 'US:en'})
    try:
        status, body, hdrs, _u = fetch(url, cap=_feed_cap(), end=end,
                                       headers=_cond_headers(s, FEED_ACCEPT) if window is None else {'Accept': FEED_ACCEPT})
    except FetchError as e:
        if e.kind == 'busy':
            if window is not None:
                _windows_add(ctx, s, src['id'], [window], front=True)
            return
        if window is not None:
            _windows_add(ctx, s, src['id'], [window], front=True)
        return _fail(src, s, ctx, e)
    if status == 304 and window is None:
        return _answer(src, s, 'same', ctx, words='same', conditional=True)
    if status != 200:
        if window is not None:
            _windows_add(ctx, s, src['id'], [window], front=True)
        return _answer(src, s, 'error', ctx, words='refused',
                       err=FetchError('refused', str(status), status, _retry_after(hdrs.get('retry-after'))))
    try:
        entries, meta = parse_feed(body, src)
    except FetchError as e:
        return _answer(src, s, 'error', ctx, words='unreadable', err=e)
    if window is not None and int(meta.get('count') or 0) >= GN_CAP:
        halves = _split(window)
        if halves:
            _windows_add(ctx, s, src['id'], halves, front=True)   # Google answered full: each half asked
        else:
            _log_change('gn-full-' + src['id'], '[FEATURED] %s: one day holds more than %d results (%s)' % (src['name'], GN_CAP, window[0]))
    if window is None:
        _spatch(ctx, s, src['id'], **_validators(hdrs))
        n = _fresh(src, s, ctx, entries, 'feed')
    else:
        n = len(_ingest(src, entries, window[2], ctx))
    _answer(src, s, 'new' if n else 'same', ctx, words='new' if n else 'same', n=n)


def _rotate_name(src, s, ctx):
    """The next roster person a rotating source asks about (each in turn, the whole roster round). The turn is
    kept in the holder's memory, never written: a new holder starts the round again."""
    names = roster_names()
    if not names:
        return ''
    m = _MEM.setdefault(src['id'], {})
    i = int(m.get('cursor') or 0) % len(names)
    m['cursor'] = i + 1
    return names[i]


def _poll_itunes(src, st, ctx, end):
    s = _src_state(st, src['id'])
    term = (_rotate_name(src, s, ctx) + ' BriteCo') if src.get('rotate') else src.get('term')
    if not term:
        return
    url = _EP['itunes'] + '?' + urlencode({'term': term, 'media': 'podcast', 'entity': 'podcastEpisode',
                                           'limit': 200, 'country': 'US'})
    try:
        status, body, hdrs, _u = fetch(url, cap=JSON_CAP, headers={'Accept': 'application/json'}, end=end)
        if status != 200:
            raise FetchError('refused', str(status), status, _retry_after(hdrs.get('retry-after')))
        entries = parse_itunes(body)
    except FetchError as e:
        if e.kind == 'busy':
            return
        return _fail(src, s, ctx, e)
    n = _fresh(src, s, ctx, entries, 'feed')
    _answer(src, s, 'new' if n else 'same', ctx, words='new' if n else 'same', n=n)


def _poll_ytsearch(src, st, ctx, end, window=None):
    s = _src_state(st, src['id'])
    key = _key('YOUTUBE_API_KEY')
    if not key:
        return
    now = time.time()
    after = window[0] + 'T00:00:00Z' if window else _rank(datetime.fromtimestamp(
        max(_epoch(s.get('ok_at')) - 3600, now - 2 * 86400) if s.get('ok_at') else now - 2 * 86400, timezone.utc))
    params = {'part': 'snippet', 'type': 'video', 'order': 'date', 'maxResults': 50, 'q': 'BriteCo',
              'publishedAfter': after, 'key': key}
    if window:
        params['publishedBefore'] = window[1] + 'T00:00:00Z'
    n, page, pages = 0, '', 0
    while pages < (3 if window else 1):   # a regular ask is one page (50 results in 20 minutes); a window up to three
        q = dict(params, pageToken=page) if page else params
        try:
            status, body, hdrs, _u = fetch(_EP['ytapi'] + '?' + urlencode(q), cap=JSON_CAP, end=end,
                                           headers={'Accept': 'application/json'})
            if status != 200:
                raise FetchError('refused', str(status), status, _retry_after(hdrs.get('retry-after')))
            entries, page = parse_ytapi(body)
        except FetchError as e:
            if e.kind == 'busy':
                if window:
                    _windows_add(ctx, s, src['id'], [window], front=True)
                return
            return _fail(src, s, ctx, e)
        n += len(_ingest(src, entries, window[2] if window else 'feed', ctx))
        pages += 1
        if not page:
            break
    _answer(src, s, 'new' if n else 'same', ctx, words='new' if n else 'same', n=n)


def _poll_podindex(src, st, ctx, end):
    s = _src_state(st, src['id'])
    key, secret = _key('PODCASTINDEX_API_KEY'), _key('PODCASTINDEX_API_SECRET')
    if not (key and secret):
        return
    term = _rotate_name(src, s, ctx) if src.get('rotate') else src.get('term')
    if not term:
        return
    date = str(int(time.time()))
    auth = hashlib.sha1((key + secret + date).encode('utf-8')).hexdigest()
    try:
        status, body, hdrs, _u = fetch(_EP['podindex'] + '?' + urlencode({'q': term, 'max': 200}), cap=JSON_CAP, end=end,
                                       headers={'Accept': 'application/json', 'X-Auth-Date': date, 'X-Auth-Key': key,
                                                'Authorization': auth})
        if status != 200:
            raise FetchError('refused', str(status), status, _retry_after(hdrs.get('retry-after')))
        entries = parse_podindex(body)
    except FetchError as e:
        if e.kind == 'busy':
            return
        return _fail(src, s, ctx, e)
    n = _fresh(src, s, ctx, entries, 'feed')
    _answer(src, s, 'new' if n else 'same', ctx, words='new' if n else 'same', n=n)


def _src_host(src, st):
    t = src.get('type')
    if t == 'gnews':
        return host_of(_EP['gnews'])
    if t == 'itunes':
        return host_of(_EP['itunes'])
    if t == 'ytsearch':
        return host_of(_EP['ytapi'])
    if t == 'podindex':
        return host_of(_EP['podindex'])
    s = ((st.get('sources') or {}).get(src['id'])) or {}
    return host_of(s.get('feed') or src.get('url') or src.get('site'))


def _poll(src, st, ctx, end, window=None):
    t = src.get('type')
    if t == 'gnews':
        return _poll_gnews(src, st, ctx, end, window)
    if t == 'ytsearch':
        return _poll_ytsearch(src, st, ctx, end, window)
    if t == 'itunes':
        return _poll_itunes(src, st, ctx, end)
    if t == 'podindex':
        return _poll_podindex(src, st, ctx, end)
    return _poll_feed(src, st, ctx, end)


# ------------------------------------------------------------------ websub --

def _callback_base():
    """The deployed public https origin (PUBLIC_BASE_URL), or None: a hub cannot call a laptop."""
    pb = _deps.get('public_base')
    if not pb or pb[0] != 'https':
        return None
    host = urlsplit('https://' + pb[1]).hostname or ''
    if host in ('localhost',) or host.endswith('.local'):
        return None
    try:
        a = ipaddress.ip_address(host)
        if not a.is_global:
            return None
    except ValueError:
        pass
    return 'https://' + pb[1]


def websub_secret(sid):
    key = _deps.get('secret_key') or ''
    key = key.encode('utf-8') if isinstance(key, str) else bytes(key)
    return hmac.new(key, ('featured-websub:' + sid).encode(), hashlib.sha256).hexdigest()[:48]


def _hub_topic(src, st):
    """The hub and topic a source subscribes at: its own configured pair, or the pair its feed names for
    itself only when the hub is https on a public WebSub hub (KNOWN_HUBS) or the source's own host and the
    topic is on the source's own host; ('', '') otherwise (briteside-security, 2026-11-14)."""
    if src.get('hub'):
        return src['hub'], src.get('topic') or ''
    s = (st.get('sources') or {}).get(src['id']) or {}
    hub, topic = s.get('hub') or '', s.get('topic') or ''
    try:
        hp, th = urlsplit(hub), host_of(topic)
    except ValueError:
        return '', ''
    hosts = _hosts(src, st)
    hh = host_of(hub)
    ok = hp.scheme == 'https' and hh in set(KNOWN_HUBS) | hosts and th in hosts and not is_own(hh) and not is_own(th) \
        and not own_link(hub) and not own_link(topic)   # featlive3c: never a topic on one of BriteCo's own accounts
    return (hub, topic) if ok else ('', '')


def _websub_due(src, st, ctx, now, end):
    hub, topic = _hub_topic(src, st)
    if not hub or not topic:
        return
    base = _callback_base()
    ws = st.setdefault('websub', {}).get(src['id']) or {}
    if not base:
        if ws.get('state') != 'waiting':
            ctx.setdefault('websub', {})[src['id']] = {'state': 'waiting', 'topic': topic}
        return
    if not _ws_due(ws, topic, now):
        return
    if _is_firestore(_db()):
        # another worker may have answered the hub's verification since this holder read the state (it keeps it
        # for HEARTBEAT): the entry is read fresh before the hub is asked again (briteside-backend, 2026-11-15)
        ws = (_get('state').get('websub') or {}).get(src['id']) or {}
        st['websub'][src['id']] = ws
        if not _ws_due(ws, topic, now):
            return
    form = {'hub.callback': base + '/api/jobs/featured-websub/' + src['id'], 'hub.mode': 'subscribe',
            'hub.topic': topic, 'hub.verify': 'async', 'hub.secret': websub_secret(src['id']),
            'hub.lease_seconds': str(WEBSUB_LEASE)}
    # written BEFORE the ask: a hub may call back to verify before its answer to us has arrived
    asked = {'state': 'asked', 'asked': now, 'topic': topic, 'hub': hub}
    _merge('state', {'websub': {src['id']: asked}})
    st.setdefault('websub', {})[src['id']] = asked
    try:
        status, _b, _h, _u = fetch(hub, method='POST', data=form, cap=64 * 1024, end=end,
                                   headers={'Content-Type': 'application/x-www-form-urlencoded'})
        ok = status in (200, 202, 204)
    except FetchError as e:
        status, ok = e.kind, False
    if not ok:
        failed = dict(asked, state='failed', why=str(status))
        _log_change('ws-' + src['id'], '[FEATURED] the %s hub refused the subscription (%s)' % (src['name'], status))
        ctx.setdefault('websub', {})[src['id']] = failed


def _ws_due(ws, topic, now):
    """True when the hub is to be asked: no subscription on for this topic, or one whose lease ends within a day
    (four fifths of a shorter one), unless an ask is already waiting for its verification (WEBSUB_WAIT)."""
    if ws.get('topic') == topic and ws.get('state') == 'on':
        until = float(ws.get('until') or 0)
        lease = until - float(ws.get('verified') or 0)
        if until - now > min(86400, max(60, lease) / 5):
            return False
    if ws.get('state') in ('asked', 'failed') and now - float(ws.get('asked') or 0) < WEBSUB_WAIT:
        return False
    return True


def websub_verify(sid, args):
    """The hub's GET: the challenge echoed only for a subscription BriteSide asked for. None = refuse."""
    src = _source(sid)
    mode = (args.get('hub.mode') or '').strip()
    topic = (args.get('hub.topic') or '').strip()
    challenge = args.get('hub.challenge') or ''
    if not src or not _db() or not challenge or len(challenge) > 255 or not re.fullmatch(r'[\x21-\x7e]+', challenge):
        return None
    st = _get('state')
    hub, want = _hub_topic(src, st)
    ws = (st.get('websub') or {}).get(sid) or {}
    if not want or topic != want:
        return None
    now = time.time()
    # briteside-security (2026-11-14): a verification is unsigned, so while a subscription is on, one that comes
    # changes nothing; the lease recorded is at most the WEBSUB_LEASE asked for.
    if mode == 'subscribe' and ws.get('state') == 'on':
        return challenge
    if mode == 'subscribe' and ws.get('state') == 'asked':
        try:
            lease = max(60, min(int(args.get('hub.lease_seconds') or WEBSUB_LEASE), WEBSUB_LEASE))
        except ValueError:
            lease = WEBSUB_LEASE
        _merge('state', {'websub': {sid: {'state': 'on', 'until': now + lease, 'verified': now, 'topic': topic,
                                          'hub': hub or ws.get('hub') or ''}}})
        _ST.update(doc=None)
        return challenge
    if mode == 'unsubscribe' and ws.get('state') == 'leaving':
        _merge('state', {'websub': {sid: {'state': 'off', 'verified': now}}})
        _ST.update(doc=None)
        return challenge
    return None


def _sig_ok(secret, raw, header):
    """X-Hub-Signature: method=hex, method one of sha1, sha256, sha384, sha512 (WebSub 5.3)."""
    m = re.fullmatch(r'\s*(sha1|sha256|sha384|sha512)=([0-9a-fA-F]+)\s*', header or '')
    if not m or not secret:
        return False
    want = hmac.new(secret.encode('utf-8'), raw, getattr(hashlib, m.group(1))).hexdigest()
    return hmac.compare_digest(want, m.group(2).lower())


def websub_deliver(sid, raw, signature):
    """The hub's signed POST: its entries are judged and go live at once (no fetch). (code, answer)."""
    src = _source(sid)
    if not src or not _db():
        return 404, {'success': False, 'error': 'That source is not followed here.'}
    if not _sig_ok(websub_secret(sid), raw, signature):
        _log_change('ws-sig-' + sid, '[FEATURED] a %s push arrived without a valid signature and was ignored' % src['name'])
        return 202, {'success': True, 'ignored': True}
    try:
        entries, _meta = parse_feed(raw, dict(src, cap=PUSH_MAX_BYTES))
    except FetchError:
        return 202, {'success': True, 'ignored': True}
    ctx = _ctx()
    live = _ingest(src, entries, 'websub', ctx)
    _log_dropped(ctx, "%s's push" % src['name'])
    gone = [item_id(key_of(u)) for u in parse_deleted(raw) if key_of(u)]
    drop = list(ctx['drop'])
    for fid, d in _existing(gone).items():
        if d.get('status') == 'live' and d.get('origin') == sid:   # a source's tombstone takes off only its own items
            gone_doc = {k: v for k, v in d.items() if k != 'rank'}
            gone_doc.update(status='gone', gone_at=_now_iso())
            _db().collection(WEB).document(fid).set(gone_doc)
            drop.append(fid)
    if live or drop:
        _window_apply(add=live, drop=drop)
        _mark()
    _merge('state', {'pushes': {sid: {'at': _now_iso(), 'n': len(live)}}})
    wake()
    return 202, {'success': True, 'live': len(live)}


# -------------------------------------------------------------------- pass --

def _ctx(batch=None):
    return {'live': [], 'patch': {}, 'own': 0, 'acct': 0, 'out': 0, 'dups': 0, 'written': set(), 'stories': None,
            'hand': None, 'pictures': [], 'drop': [], 'batch': batch, 'fresh_pics': {}}


def _log_dropped(ctx, where='a pass'):
    """featlive3d: what the robot's door dropped, by count (brite.co and BriteCo's own accounts are never stored), one
    line for each pass or hub's push that dropped any."""
    n = int(ctx.get('own') or 0)
    if n:
        a = min(n, int(ctx.get('acct') or 0))
        _log("[FEATURED] %s dropped %d %s at the door, never stored: %d on BriteCo's own accounts, %d on brite.co"
             % (where, n, 'piece' if n == 1 else 'pieces', a, n - a))


def tick(budget=BUDGET, why='thread'):
    """One pass: the lease, the one-time removal, every due source, the windows, the subscriptions, the
    pictures. Never raises."""
    if not _db():
        return {'ran': False, 'reason': 'no store'}
    if _OFF:
        return {'ran': False, 'reason': 'off'}
    if not _PASS.acquire(timeout=budget if why == 'job' else 0.01):
        return {'ran': False, 'reason': 'busy'}
    try:
        # REL-SMOKE: read under the pass lock, so once pause() has had the lock no pass starts until the hold ends
        held = paused()
        if held:
            return {'ran': False, 'reason': 'paused', 'wait': held}
        _hold_ended()
        if not _lease(job=why == 'job'):
            return {'ran': False, 'reason': 'lease'}
        if _is_firestore(_db()) and not _stamp(time.time()):
            return {'ran': False, 'reason': 'lease'}
        return _pass(time.monotonic() + budget)
    except Exception as e:
        _log_change('pass', '[FEATURED] a pass stopped early (non-fatal): %r' % e)
        return {'ran': False, 'reason': 'error'}
    finally:
        _PASS.release()


def _pass(end):
    """One pass. On the local store its writes (the items, their pictures, the sources' state, the window) go out in
    one batch, so the file is saved once a pass (briteside-backend, 2026-11-15); a pass cut short still saves what it
    did, so the store and this holder's memory of it agree."""
    _ST['tick'] = time.monotonic()
    db = _db()
    ctx = _ctx(db.batch() if not _is_firestore(db) and hasattr(db, '_persist_path') else None)
    try:
        return _pass_body(end, ctx)
    finally:
        if ctx['batch'] is not None and not ctx.get('committed'):
            try:
                if ctx['patch']:
                    ctx['batch'].set(_doc('state'), {'sources': ctx['patch'], 'written_at': _now_iso()}, merge=True)
                ctx['batch'].commit()
            except Exception as e:
                _log_change('pass-save', '[FEATURED] a pass cut short could not save what it did: %r' % e)
            # read the state again (it is what the store holds), and draw the window again from the store on the next
            # pass, so a piece this pass saved is never left off the shelf
            _ST.update(doc=None, at=0.0, rebuild=True)


def _pass_body(end, ctx):
    migrate(ctx)
    try:
        remove_own()   # featlive3d: after the first removal, once: every stored row of BriteCo's own goes
    except Exception as e:
        # never holds the sources back (no row of BriteCo's own is ever handed out meanwhile); asked again in 10 minutes,
        # so a removal that keeps failing copies the store at most that often
        _NOACCOUNTS['next'] = time.monotonic() + 600
        _log_change('noaccounts', "[FEATURED] the removal of BriteCo's own featured rows stopped early (non-fatal, asked "
                                  "again in 10 minutes): %r" % e)
    now = time.time()
    st = _state(now)
    srcs = sources()
    for s in (st.get('sources') or {}).values():
        if isinstance(s, dict) and s.get('feed'):
            _EXTRA_HOSTS.add(host_of(s['feed']))
    polled = 0
    # the regular asks, most overdue first, each host at its own pace
    for src in sorted(srcs, key=lambda x: float((_MEM.get(x['id']) or {}).get('next') or 0)):
        if time.monotonic() > end:
            break
        if float((_MEM.get(src['id']) or {}).get('next') or 0) > time.monotonic():
            continue
        if host_wait(_src_host(src, st)) > 3:
            continue
        _poll(src, st, ctx, end)
        polled += 1
    # the windows (the past year once, the last 30 days each day, a catch-up): one per free host
    for src in srcs:
        if time.monotonic() > end:
            break
        if src.get('type') not in ('gnews', 'ytsearch'):
            continue
        s = _src_state(st, src['id'])
        _plan_windows(src, s, ctx, now)
        wins = _wins(s)
        if not wins or host_wait(_src_host(src, st)) > 3:
            continue
        _spatch(ctx, s, src['id'], windows=[_win_doc(t) for t in wins[1:]])
        _poll(src, st, ctx, end, window=wins[0])
        polled += 1
    for src in srcs:
        if time.monotonic() < end:
            try:
                _websub_due(src, st, ctx, now, end)
            except Exception as e:
                _log_change('ws-' + src['id'], '[FEATURED] the %s subscription stopped early: %r' % (src['name'], e))
    # the pictures waiting: when this pass wrote an item, else at most every PICTURES_EVERY (one query each time)
    if time.monotonic() < end - 2 and (ctx['live'] or time.monotonic() - _ST.get('pics_at', -1e9) >= PICTURES_EVERY):
        _ST['pics_at'] = time.monotonic()
        try:
            _copy_pictures(ctx, end)
        except Exception as e:
            _log_change('pictures', '[FEATURED] the pictures stopped early (non-fatal): %r' % e)
    patch = {}
    if ctx['patch']:
        patch['sources'] = ctx['patch']
    if ctx.get('websub'):
        patch['websub'] = ctx['websub']
        st.setdefault('websub', {}).update(ctx['websub'])
    batch = ctx['batch']
    if patch:
        patch['written_at'] = _now_iso()
        patch['poller'] = {'owner': _me(), 'since': _iso(_HOLD['since'])}
        if batch is not None:
            batch.set(_doc('state'), patch, merge=True)
        else:
            _merge('state', patch)
    rebuild = bool(_ST.pop('rebuild', False))
    if not _ST['window']:
        # once per holder: a store whose items are there without their window (a restore) gets it back
        _ST['window'] = True
        if not _get('window') and any(True for _ in _db().collection(WEB).limit(1).stream()):
            rebuild = True
    add = ctx['live'] + ctx['pictures']
    if rebuild or add or ctx['drop']:
        _window_apply(add=add, drop=ctx['drop'], rebuild=rebuild, batch=batch)   # the batch goes out with the window
    elif batch is not None:
        batch.commit()
    ctx['committed'] = True
    if ctx['live'] or ctx['drop'] or rebuild:
        _mark()
    _log_dropped(ctx)   # featlive3d: what this pass dropped at the door, by count
    waits = [float(m.get('next') or 0) - time.monotonic() for m in _MEM.values() if isinstance(m, dict) and 'next' in m]
    pending = sum(len(_wins(((st.get('sources') or {}).get(x['id']) or {}))) for x in srcs)
    return {'ran': True, 'polled': polled, 'live': len(ctx['live']), 'own': ctx['own'], 'out': ctx['out'],
            'dups': ctx['dups'], 'pending': pending, 'more': bool(pending),
            'wait': max(0.5, min(waits)) if waits else 5}


def _epoch(iso):
    dt = _when(iso)
    return dt.timestamp() if dt else 0.0


# ------------------------------------------------------------------ poller --

def wake():
    _WAKE.set()


def paused():
    """REL-SMOKE: the seconds a dev tool's run still holds the poller still, or 0.0."""
    return max(0.0, _PAUSE['until'] - time.monotonic())


def pause(secs, wait=PAUSE_WAIT):
    """REL-SMOKE: hold the poller still for `secs` seconds (at most PAUSE_MAX), for a dev tool's run that proves the
    store byte for byte (app.py's POST /api/dev/featured-poller; the tool renews the hold while it runs). From the
    call on no pass starts, the scheduler's job's included (tick() reads the hold under the pass lock), and it returns
    once a pass already going has ended and saved its batch, so nothing of the poller writes the store until resume()
    or the hold runs out. Returns (settled, seconds waited): settled is False only when a pass was still going after
    `wait` seconds, and the hold stands either way. A server that follows no source (FEATURED_FEEDS off: every sandbox)
    has no poller to hold: nothing is held or said."""
    if _OFF:
        return True, 0.0
    secs = min(float(secs), PAUSE_MAX)
    with _PAUSE_LOCK:
        _PAUSE['until'] = time.monotonic() + secs
        if not _PAUSE['said']:
            _PAUSE['said'] = True
            _log("[FEATURED] the poller holds still for a dev tool's run (%d s at a time, renewed while it runs)" % secs)
    t0 = time.monotonic()
    settled = _PASS.acquire(timeout=wait)
    if settled:
        _PASS.release()
    return settled, time.monotonic() - t0


def resume():
    """REL-SMOKE: the end of a dev tool's hold: the poller runs again at once (its waiting thread is woken)."""
    if _OFF:
        return
    with _PAUSE_LOCK:
        _PAUSE['until'] = 0.0
        if _PAUSE['said']:
            _PAUSE['said'] = False
            _log('[FEATURED] the poller runs again')
    wake()


def _hold_ended():
    """REL-SMOKE: a hold that ran out by itself (its tool stopped renewing it) is said once, as the poller runs again."""
    if _PAUSE['said']:
        with _PAUSE_LOCK:
            if _PAUSE['said'] and not paused():
                _PAUSE['said'] = False
                _log('[FEATURED] the poller runs again (the hold ran out)')


def ensure_started():
    """Start this process's waiting poller thread once (its first request; never at import)."""
    if _STARTED['pid'] == os.getpid() or _OFF or not _db():
        return
    with _START:
        if _STARTED['pid'] == os.getpid():
            return
        _STARTED['pid'] = os.getpid()
        threading.Thread(target=_loop, name='briteside-featured', daemon=True).start()
        _log('[FEATURED] the poller waits for its lease in process %d' % os.getpid())


def _loop():
    while True:
        try:
            res = tick(BUDGET)
        except Exception as e:   # pragma: no cover - tick never raises
            _log_change('loop', '[FEATURED] the poller stumbled (non-fatal): %r' % e)
            res = {}
        if _OFF:
            wait = LEASE_RETRY
        elif res.get('reason') == 'lease':
            wait = LEASE_RETRY if _is_firestore(_db()) else LEASE_RETRY_LOCAL
        elif res.get('reason') in ('error', 'no store'):
            wait = LEASE_RETRY
        elif res.get('more'):
            wait = 1.0
        else:
            wait = float(res.get('wait') or 5)
        _WAKE.wait(max(0.05, min(wait, LEASE_RETRY)))
        _WAKE.clear()


def run_job():
    """POST /api/jobs/featured-sync: one pass under the lease, for the scheduler."""
    res = tick(JOB_BUDGET, 'job')
    return {'ran': bool(res.get('ran')), 'skipped': res.get('reason') or '', 'polled': res.get('polled', 0),
            'live': res.get('live', 0), 'pending': res.get('pending', 0)}


def check_now():
    """An editor's Check now (POST /api/featured/pull): every source is due, the poller is woken."""
    for m in list(_MEM.values()):
        if isinstance(m, dict):
            m['next'] = 0
    wake()


def hide(fid):
    """An editor removed a synced item: it never comes back (its address stays known)."""
    if not _db() or not re.fullmatch(r'fw[0-9a-f]{16}', fid or ''):
        return False
    ref = _db().collection(WEB).document(fid)
    snap = ref.get()
    d = (snap.to_dict() or {}) if snap.exists else {}
    if not d or d.get('status') != 'live':
        return False
    d = {k: v for k, v in d.items() if k != 'rank'}
    d.update(status='hidden', hidden_at=_now_iso())
    ref.set(d)
    _window_apply(drop=[fid])
    return True   # DELETE /api/featured/<id> is a write under /api/featured: the live engine moves t.featured


# ------------------------------------------------------------------ health --

def _member(src, st, now):
    s = (st.get('sources') or {}).get(src['id']) or {}
    m = _MEM.get(src['id']) if holding() else None
    at = (m or {}).get('at') or _epoch(s.get('answer_at'))
    fails = int((m or {}).get('fails') if m and 'fails' in m else (s.get('fail_streak') or 0))
    result = (m or {}).get('result') or s.get('result') or 'never'
    robots = result == 'robots'
    why = ((m or {}).get('words') or s.get('words') or '') if robots else ''
    since = _epoch(s.get('failing_since')) if (fails or s.get('failing_since')) else 0.0
    every = src.get('every') or EVERY
    silent = bool(at) and now - at > ALARM_SECS + every and not robots
    # a source its robots.txt holds back, or whose site turns robots away, is the site's own choice: never the alarm
    alarm = not robots and (bool(since and now - since >= ALARM_SECS) or silent)
    return {'name': src['name'], 'at': at, 'result': result, 'robots': robots, 'why': why, 'alarm': alarm, 'silent': silent,
            'n': int((m or {}).get('n') if m else (s.get('n') or 0)), 'since': since,
            'kind': s.get('fail_kind') or ('down' if fails else ''), 'windows': _wins(s),
            'backfill_at': s.get('backfill_at') or '', 'host': host_of(src.get('url') or src.get('site') or '')}


def health():
    """What an editor reads about the sources (members never get it), one row a family of sources."""
    now = time.time()
    st = _get('state') if _db() else {}
    rows, newest = {}, 0.0
    srcs = sources()
    for src in srcs:
        mb = _member(src, st, now)
        newest = max(newest, mb['at'] or 0.0)
        g = rows.setdefault(src.get('group') or 'more', {'members': []})
        g['members'].append((src, mb))
    out = []
    for gid, gname in GROUPS:
        g = rows.get(gid)
        if not g:
            continue
        ms = [mb for _s, mb in g['members']]
        ats = [mb['at'] for mb in ms if mb['at']]
        down = [mb for mb in ms if mb['alarm']]
        held = [mb['name'] for mb in ms if mb['robots'] and mb['why'] != 'site']
        denied = [mb['name'] for mb in ms if mb['robots'] and mb['why'] == 'site']
        asked = [mb for mb in ms if mb['at'] and not mb['robots']]
        result = 'never' if not asked else ('new' if any(mb['result'] == 'new' for mb in asked) else (
            'error' if all(mb['result'] == 'error' for mb in asked) else 'same'))
        push = ''
        for src, _mb in g['members']:
            hub, topic = _hub_topic(src, st)
            if hub and topic:
                ws = (st.get('websub') or {}).get(src['id']) or {}
                push = 'on' if ws.get('state') == 'on' and float(ws.get('until') or 0) > now else (
                    'asked' if ws.get('state') == 'asked' else 'failed' if ws.get('state') == 'failed' else 'waiting')
        backfill = sum(1 for mb in ms for w in mb['windows'] if w[2] == 'backfill')
        since = min([mb['since'] or mb['at'] for mb in down if (mb['since'] or mb['at'])] or [0.0])
        failing = any(mb['kind'] == 'error' and not mb['silent'] for mb in down)
        out.append({'id': gid, 'name': gname, 'members': len(ms), 'answer_at': _iso(max(ats)) if ats else '',
                    'result': result, 'n': sum(mb['n'] for mb in asked if mb['result'] == 'new'),
                    'alarm': bool(down), 'down': [mb['name'] for mb in down],
                    'failing_since': _iso(since) if since else '',
                    'fail_kind': ('error' if failing else 'down') if down else '',
                    'robots': held, 'denied': denied, 'push': push, 'backfill': backfill})
    stale = bool(srcs) and (not newest or now - newest > STALE_AFTER) and bool(st.get('written_at') or newest)
    if stale and holding() and time.monotonic() - _ST['tick'] < 120:
        stale = False   # this process polls right now (a laptop just woke: its monotonic clock stood still while it slept)
    hand_hidden = hand_short = 0
    # featlive3c: the hand pieces on BriteCo's own accounts, by the account each opens; featlive3d: remove_own deletes
    # those and the ones on brite.co once, so both counts read 0 from then on (a store put back from before it aside)
    hand_accounts = []
    if _db() and srcs:
        for snap in _db().collection('featured_content').stream():
            u = (snap.to_dict() or {}).get('url')
            if site_link(u):
                hand_hidden += 1
            elif own_link(u):
                hand_accounts.append(own_account(u))
            elif short_link(u):
                hand_short += 1
    return {'on': bool(srcs), 'sources': out, 'slots': slots(), 'checked_at': _iso(newest), 'stale': stale,
            'alarm': stale or any(r['alarm'] for r in out), 'items': len(window_items()), 'hand_hidden': hand_hidden,
            'hand_accounts': len(hand_accounts), 'hand_account_names': list(dict.fromkeys(hand_accounts)),
            'hand_short': hand_short,
            'backfill': {'left': sum(r['backfill'] for r in out),
                         'done': bool(srcs) and all(r['backfill'] == 0 for r in out)}}


# The sources, read once at import, at the end of the module: FEATURED_FEEDS' own addresses are judged by the link
# rules above (direct and its Google News reading among them). featlive3c: read where the module began, before those
# rules, a FEATURED_FEEDS naming any address stopped the app at its start with a NameError.
_SOURCES, _OFF = _sources_from_env()
