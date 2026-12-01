"""The server's own break pages (D79-03, D79-52) and the link preview (D79-51).

Before this module an address the server did not know answered with Flask's
plain "Not Found" page, a page that failed answered a line of plain text, and
the two sign-in pages were navy boxes with an orange headline that belonged to
no other design. Every page the server draws itself now wears the break family
of index.html (BRK, D79-03): the same anatomy at page size, the same words,
the BriteSide mark centred 20px from the top, the app's own tokens for both
themes, Gilroy from /static/fonts/, and the tab named "<title without its
stop> · BriteSide". A page is self-contained (no script or style of the app is
loaded), so it draws when the app cannot.

    render(kind, status, **words)   one page, as a Flask Response: a 404, a
                                    405, a 500, GET /offline, the OAuth
                                    callback's failure, the wrong-domain refusal,
                                    an account Google does not vouch for (SEC-2)
    preview()                       the public page a link-preview fetch gets
                                    (D79-51): its title, picture and
                                    description, and nothing a signed-out
                                    reader could not see
    preview_tags()                  the same tags, for any public page
    is_preview_fetch(request)       whether a signed-out GET is a link
                                    unfurler's (Slack, Messenger, iMessage, X,
                                    LinkedIn, Discord, Telegram, WhatsApp,
                                    Teams, Google Chat, BriteSide's own link
                                    cards) or any other fetch that is not a
                                    person's navigation

BriteSide's own words are set to both edges here too (DS-JUSTIFY, Required
2026-11-29): the same engine as the app's, taken word for word from
index.html (words_script), and the one list of this module's stylesheet
(WORDS_STYLE). A page whose engine cannot be read keeps its plain right edge.

The theme follows the app's own rule (index.html's first script, D78-1253):
bs_theme 'dark' is dark, 'system' follows the device, anything else is light,
so a page the app hands over never flips the theme on the way. The pose art, once
it is in static/mascot/, stands in for the disc and icon exactly as
it does in the app (the mascot law: the drawn SVG is never the final art; the
server page draws the circle and line icon until then). _deps['mascot_art']
is app.py's own _mascot_break_art (its _mascot_art_file, or that pose's 512px
cut from static/mascot/cut/ while the master is unchanged, ART-HD), so the
two never disagree on which file is the art.
"""
import os
import re
from html import escape as _esc

from flask import Response, has_request_context, request

from backend.brand_strings import FAVICON_PNG_DATA_URI, MARK_HTML, PREVIEW_MARK_HTML   # D78-2833: the kit's strings, generated from the approved art; a break page fetches nothing, and the preview's art is the bare house at 72px, never a teal disc under a teal house

_deps = {}

# The catalogue, word for word index.html's BRK for the kinds the server draws.
# tone colours the icon only; {address} and {until} are filled escaped; b0 is
# the body when that value is missing.
KINDS = {
    'page-missing': {'tone': 'neutral', 'icon': 'notfound', 'pose': 'think',
                     't': 'This page does not exist.',
                     'b': 'The link may be mistyped, or the page may have moved.',
                     'p': ('Open BriteSide', '/')},
    'server': {'tone': 'caution', 'icon': 'server', 'pose': 'sad',
               't': 'Something went wrong on our side.',
               'b': 'It is not something you did. Try again in a moment, and if it keeps happening, tell us.',
               'p': ('Try again', 'reload'), 's': ('Open BriteSide', '/')},
    'offline': {'tone': 'caution', 'icon': 'offline', 'pose': 'sleep',
                't': 'You are offline.',
                'b': 'This page was not saved on this device, so it loads as soon as you are back online.',
                'p': ('Try again', 'probe')},
    'signin-failed': {'tone': 'caution', 'icon': 'server', 'pose': 'sad',
                      't': 'We could not finish signing you in.',
                      'b': 'Nothing is wrong with your account. Try again, and if it keeps happening, tell BriteCo IT so they can check the sign-in setup.',
                      'p': ('Try signing in again', '/auth/login')},
    'wrong-account': {'tone': 'neutral', 'icon': 'noaccess', 'pose': 'cool',
                      't': 'BriteSide is for BriteCo accounts.',
                      'b': 'You signed in as {address}. Sign in with your @brite.co address instead.',
                      'b0': 'Sign in with your @brite.co address instead.', 'need': 'address',
                      'p': ('Use a different account', '/auth/logout?switch=1')},   # D78-2990: Google's account chooser
    # D78-2990 (SEC-1): the one kind only the server draws. A person the roster
    # has turned off meets it at sign-in (Google's callback, the dev sign-in);
    # in the app a refused session reads as signed out (the 401), so
    # index.html's BRK has no copy. /auth/logout?switch=1 clears the browser's
    # session and opens the right sign-in door for the mode: Google's account
    # chooser on a live server (SEC1-R3), the dev picker on a dev one.
    'access-off': {'tone': 'neutral', 'icon': 'noaccess', 'pose': 'sad',
                   't': 'Your BriteSide access is turned off.',
                   'b': 'This account was turned off on BriteSide, so it cannot sign in. If you think that is a mistake, ask your manager or BriteCo IT.',
                   'p': ('Use a different account', '/auth/logout?switch=1')},
    # SEC-2 (SEC2-R2): server-only too. An address that ends in @brite.co but
    # that Google does not vouch for as a BriteCo Workspace account (no hd, or
    # another one, or an address Google has not verified) meets it at the
    # callback; 'wrong-account' would tell that person to use the very address
    # they used. If GOOGLE_HOSTED_DOMAIN is set wrong, every employee reads
    # this one, which sends them to BriteCo IT.
    'not-workspace': {'tone': 'neutral', 'icon': 'noaccess', 'pose': 'sad',
                      't': 'BriteSide is for BriteCo accounts.',
                      'b': 'You signed in as {address}, but Google does not list it as a BriteCo work account. Sign in with your BriteCo work account, or ask BriteCo IT.',
                      'b0': 'Google does not list this account as a BriteCo work account. Sign in with your BriteCo work account, or ask BriteCo IT.',
                      'need': 'address',
                      'p': ('Use a different account', '/auth/logout?switch=1')},
}

# The 24px line icons of the family (stroke 1.8, round caps), the app's own.
_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">%s</svg>'
ICONS = {
    'notfound': _SVG % '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/><path d="m13.5 8.5-5 5"/><path d="m8.5 8.5 5 5"/>',
    'noaccess': _SVG % '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/><path d="M12 15v2"/>',
    'server': _SVG % '<circle cx="12" cy="12" r="9.5"/><path d="M12 7.5v5.5"/><path d="M12 16.4v.1"/>',
    'offline': _SVG % '<path d="M2 2l20 20"/><path d="M8.5 16.5a5 5 0 0 1 7 0"/><path d="M5 12.9a10 10 0 0 1 5.2-2.8"/><path d="M19 12.9a10 10 0 0 0-2.3-1.6"/><path d="M2 8.8a15 15 0 0 1 4.2-2.6"/><path d="M22 8.8a15 15 0 0 0-11.3-3.8"/><path d="M12 20h.01"/>',
}

# What a pasted BriteSide link shows wherever it is pasted (D79-51): the app's
# name, its picture and one sentence. Never anything a signed-out reader could
# not see, so every address unfurls the same.
PREVIEW_TITLE = 'BriteSide'
PREVIEW_DESCRIPTION = "BriteCo's internal social platform: the feed, groups, events and messages."
PREVIEW_IMAGE = 'static/icons/share-card.png'
PREVIEW_IMAGE_SIZE = (1200, 630)

# Link unfurlers, by the words their user agents carry (lower case).
PREVIEW_AGENTS = ('slackbot', 'facebookexternalhit', 'facebot', 'twitterbot', 'linkedinbot', 'discordbot',
                  'telegrambot', 'whatsapp', 'skypeuripreview', 'google-pagerenderer', 'embedly', 'iframely',
                  'pinterestbot', 'redditbot', 'mattermost', 'briteside-preview')

# DS-JUSTIFY: index.html's section 12 (Words), for a page that loads none of the app: the list of BriteSide's own words
# on the pages the server draws, and what the engine's marks mean. A note an admin typed (.brk-note) is on no list.
WORDS_STYLE = """
:where(.bs-words, .brk-b) { --bs-words: 1; }
@media screen {
    [data-just] { text-align: justify !important; text-align-last: start; }
    [data-just="mid"] { text-align-last: center; }
    :where([data-just] > *) { text-align: start; text-align-last: auto; }
    :where([data-just="mid"] > *) { text-align: center; }
    [data-fit="tight"] { letter-spacing: -0.012em; }
    [data-fit="loose"] { letter-spacing: 0.012em; }
    [data-fit="close"] { letter-spacing: -0.018em; word-spacing: -0.015em; }
    [data-fit="open"] { letter-spacing: 0.02em; }
}
"""

# The app's own tokens, both themes, for a page that loads none of the app.
_STYLE = """
@font-face { font-family: 'Gilroy'; src: url('/static/fonts/Gilroy-Regular.otf') format('opentype'); font-weight: 400; font-style: normal; font-display: swap; }
@font-face { font-family: 'Gilroy'; src: url('/static/fonts/Gilroy-Semibold.otf') format('opentype'); font-weight: 600 900; font-style: normal; font-display: swap; }
:root { --canvas: #F4F7FC; --surface-2: #F7F9FB; --line: #E1E7EF; --navy: #272D3F; --ink: #272D3F; --ink-soft: #5b6470; --ink-faint: #647080;
  --teal-deep: #016a6b; --focus-ring: #018181; --brk-neutral: #466F88; --brk-caution: #B8511B; --brk-calm: #016a6b;
  --la: #5CE8DA; --lb: #12ADA8; --lglow: rgba(18,173,168,0.62); --lrim: rgba(255,255,255,0.62); --l-ink: #172033;
  --btn-s-bg: rgba(39,45,63,0.07); --btn-s-bg-hover: rgba(39,45,63,0.12); --btn-s-bg-press: rgba(39,45,63,0.17);
  --q-line: rgba(39,45,63,0.13); --q-spec: rgba(255,255,255,0.80); --mark-brite: #282D3E; --mark-side: #008182; }
html.dark { --canvas: #0E1322; --surface-2: #1F2839; --line: rgba(255,255,255,0.10); --navy: #EDF1F8; --ink: #EDF1F8; --ink-soft: #A8B2C6; --ink-faint: #93A0B8;
  --teal-deep: #3FCDBF; --focus-ring: #4FE0D2; --brk-neutral: #A9C1CB; --brk-caution: #F0A469; --brk-calm: #4FE0D2;
  --la: #9FF7EC; --lb: #3ED9CC; --lglow: rgba(62,217,204,0.60); --lrim: rgba(255,255,255,0.70); --focus-ring: #5FE4D6;
  --btn-s-bg: rgba(255,255,255,0.12); --btn-s-bg-hover: rgba(255,255,255,0.19); --btn-s-bg-press: rgba(255,255,255,0.25);
  --q-line: rgba(255,255,255,0.26); --q-spec: rgba(255,255,255,0.26); --mark-brite: #FFFFFF; --mark-side: #31D7CA; }
* { box-sizing: border-box; margin: 0; padding: 0; }
html { -webkit-text-size-adjust: 100%; }
body { font-family: 'Gilroy', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif; font-weight: 400; font-synthesis: style; font-synthesis-weight: none;
  background: var(--canvas); color: var(--ink); min-height: 100vh; min-height: 100dvh; display: flex; flex-direction: column; -webkit-font-smoothing: antialiased; }
.mark { position: absolute; top: calc(20px + env(safe-area-inset-top, 0px)); left: 50%; transform: translateX(-50%); display: inline-flex; align-items: center;
  text-decoration: none; white-space: nowrap; border-radius: 8px; }
.mark .bs-word { display: block; flex: none; }
.mark .brite { fill: var(--mark-brite); }
.mark .side { fill: var(--mark-side); }
.mark:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
main { flex: 1; display: flex; align-items: center; justify-content: center; padding: calc(72px + env(safe-area-inset-top, 0px)) 16px calc(40px + env(safe-area-inset-bottom, 0px)); }
@keyframes brkIn { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: none; } }
.brk { display: flex; flex-direction: column; align-items: center; text-align: center; max-width: 440px; width: 100%; padding: 56px 0 40px; animation: brkIn 0.26s cubic-bezier(0.22, 0.9, 0.3, 1) both; --brk-ink: var(--brk-neutral); }
.brk.k-caution { --brk-ink: var(--brk-caution); }
.brk.k-calm { --brk-ink: var(--brk-calm); }
.brk-art { width: 96px; height: 96px; border-radius: 50%; background: var(--surface-2); box-shadow: inset 0 0 0 1px var(--line); display: grid; place-items: center; margin: 0 0 20px; color: var(--brk-ink); flex-shrink: 0; }
.brk-art svg { width: 44px; height: 44px; display: block; }
.brk-art.brk-pose { width: auto; height: auto; background: none; box-shadow: none; border-radius: 0; }
.brk-art.brk-pose img { width: 144px; height: 144px; display: block; }
.brk-art.brk-mark { background: transparent; box-shadow: none; }
.brk-t { font-size: 22px; line-height: 1.25; font-weight: 600; color: var(--navy); letter-spacing: -0.005em; overflow-wrap: anywhere; }
.brk-t:focus { outline: none; }
.brk-b { font-size: 15px; line-height: 1.55; color: var(--ink-soft); margin: 8px 0 0; max-width: 40ch; overflow-wrap: anywhere; }
.brk-note { font-size: 14px; line-height: 1.55; color: var(--ink-faint); margin: 8px 0 0; max-width: 40ch; overflow-wrap: anywhere; }
/* EMAIL-WHOLE: an address in one piece, index.html's own two rules (personEmailHtml): one line where it fits, else
   broken once, before the @, never inside a word (the body's overflow-wrap: anywhere broke it wherever its line ended) */
.person-word { display: inline-block; max-width: 100%; }
span.person-mail { display: inline-block; max-width: 100%; margin: 0; white-space: normal; word-break: normal; overflow-wrap: break-word; text-decoration: inherit; }
.person-mail > .person-word { display: inline-block; max-width: 100%; margin: 0; text-decoration: inherit; }
.brk-acts { display: flex; gap: 10px; flex-wrap: wrap; justify-content: center; margin-top: 22px; }
/* DS-A4 (the button system of 2026-10-14): the app's own two kinds, as index.html draws them. The lit action is
   a pill of coloured glass lit from within in the ground's light (teal by day, mint in the dark theme): its face,
   its rim, the specular inside its top edge and its own glow; under the pointer it lifts 1px, its glow widens and
   the light at its base rises; pressed it settles. Quiet glass is the ground's ink tint with its hairline. */
@property --l-rise { syntax: '<number>'; inherits: false; initial-value: 0; }
.bs-btn { position: relative; display: inline-flex; align-items: center; justify-content: center; gap: 8px; height: 40px; padding: 0 18px; border-radius: 999px; border: 0;
  font-family: inherit; font-size: 14px; font-weight: 600; line-height: 1; white-space: nowrap; cursor: pointer; text-decoration: none; box-shadow: none; touch-action: manipulation;
  -webkit-tap-highlight-color: transparent; transition: background-color 0.2s cubic-bezier(0.2, 0, 0, 1), transform 0.16s cubic-bezier(0.2, 0, 0, 1),
  box-shadow 0.2s cubic-bezier(0.2, 0, 0, 1), filter 0.2s cubic-bezier(0.2, 0, 0, 1), --l-rise 0.25s cubic-bezier(0.2, 0, 0, 1); }
.bs-primary { background: radial-gradient(60% 80% at 50% 110%, rgba(255,255,255,var(--l-rise)), rgba(255,255,255,0) 70%), radial-gradient(70% 90% at 50% 128%, rgba(255,255,255,0.58), rgba(255,255,255,0) 72%), linear-gradient(180deg, var(--la) 0%, var(--lb) 100%) var(--lb);
  color: var(--l-ink); box-shadow: inset 0 0 0 1px var(--lrim), inset 0 2px 0 rgba(255,255,255,0.78), inset 0 -1px 0 rgba(0,0,0,0.08), 0 10px 22px -10px var(--lglow), 0 0 0 1px rgba(255,255,255,0), 0 1px 2px rgba(0,0,0,0.08); }
.bs-secondary { background: var(--btn-s-bg); color: var(--ink); box-shadow: inset 0 0 0 1px var(--q-line), inset 0 2px 0 var(--q-spec); }
@media (hover: hover) {
  .bs-primary:hover { --l-rise: 0.55; transform: translateY(-1px); box-shadow: inset 0 0 0 1px var(--lrim), inset 0 2px 0 rgba(255,255,255,0.9), inset 0 -1px 0 rgba(0,0,0,0.06), 0 16px 30px -12px var(--lglow), 0 0 0 1px rgba(255,255,255,0.1), 0 1px 2px rgba(0,0,0,0.08); }
  .bs-secondary:hover { background: var(--btn-s-bg-hover); transform: translateY(-1px); }
}
.bs-primary:active { transform: scale(0.985); filter: brightness(0.95); transition-duration: 0.06s; box-shadow: inset 0 0 0 1px var(--lrim), inset 0 2px 0 rgba(255,255,255,0.5), inset 0 -1px 0 rgba(0,0,0,0), 0 6px 14px -8px var(--lglow), 0 0 0 1px rgba(255,255,255,0), 0 1px 2px rgba(0,0,0,0); }
.bs-secondary:active { background: var(--btn-s-bg-press); transform: scale(0.985); }
.bs-btn:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.bs-btn[aria-busy="true"] { color: transparent; pointer-events: none; }
@keyframes bsSpin { to { transform: rotate(360deg); } }
.bs-btn[aria-busy="true"]::after { content: ''; position: absolute; width: 16px; height: 16px; border-radius: 50%; border: 2px solid var(--ink); border-right-color: transparent; animation: bsSpin 0.9s cubic-bezier(0.45, 0.05, 0.55, 0.95) infinite; }
.bs-primary[aria-busy="true"]::after { border-color: var(--l-ink); border-right-color: transparent; }
/* TOUR-WIDE (Required 2026-11-29): a tablet and a computer give the words their room, index.html's own block; a phone keeps its width */
@media (min-width: 768px) {
  .brk { max-width: 640px; }
  .brk-b, .brk-note { max-width: none; }
}
@media (max-width: 767px) {
  .brk-acts { flex-direction: column; align-self: stretch; }
  .brk-acts .bs-btn { width: 100%; height: 48px; font-size: 15px; }
}
@media (prefers-reduced-motion: reduce) {
  .brk { animation: none; }
  .bs-btn { transition: none; }
  .bs-btn:active, .bs-btn:hover { transform: none; }
  .bs-btn[aria-busy="true"]::after { animation-duration: 1.6s; }
}
"""

# index.html's own theme line (D78-1253), so the page never flips the theme.
_THEME_SCRIPT = ("<script>try { var _bt = localStorage.getItem('bs_theme'); if (_bt === 'dark' || (_bt === 'system' && window.matchMedia && "
                 "matchMedia('(prefers-color-scheme: dark)').matches)) document.documentElement.classList.add('dark'); } catch (e) {}</script>")

# The offline page keeps asking for the server itself (the link's own
# schedule: 2, 4, 8, 15, then every 30 seconds, each plus or minus 20 percent;
# at once when the device comes online, on focus, on return to the tab and on
# Try again) and goes home the moment /health answers.
_OFFLINE_SCRIPT = """<script>
(function () {
  var btn = document.getElementById('brkTry'), delays = [2000, 4000, 8000, 15000], n = 0, busy = false, timer = null;
  function next() { var d = n < delays.length ? delays[n] : 30000; n += 1; clearTimeout(timer); timer = setTimeout(probe, d * (0.8 + Math.random() * 0.4)); }
  function probe() {
    if (busy) return;
    busy = true;
    if (btn) btn.setAttribute('aria-busy', 'true');
    var ctl = (typeof AbortController === 'function') ? new AbortController() : null;
    var t = ctl ? setTimeout(function () { ctl.abort(); }, 4000) : null;
    fetch('/health', { cache: 'no-store', signal: ctl ? ctl.signal : undefined }).then(function (r) {
      if (!r.ok) throw new Error('down');
      location.replace('/');
    }).catch(function () {
      busy = false;
      if (btn) btn.removeAttribute('aria-busy');
      next();
    }).then(function () { if (t) clearTimeout(t); });
  }
  if (btn) btn.addEventListener('click', function () { n = 0; clearTimeout(timer); probe(); });
  addEventListener('online', function () { n = 0; clearTimeout(timer); probe(); });
  addEventListener('focus', function () { probe(); });
  document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'visible') probe(); });
  next();
})();
</script>"""

_FOCUS_SCRIPT = "<script>(function () { var t = document.querySelector('.brk-t'); if (t) { try { t.focus({ preventScroll: true }); } catch (e) { t.focus(); } } })();</script>"


_words_js = (0, '')   # index.html's own time when its engine was read, and the engine


def words_script():
    """The app's own words engine (index.html's bsWords, between its first line and the line that says where it ends), as
    a script, read once for each index.html: one engine, one home. '' while index.html cannot be read, so a page still
    draws without it."""
    global _words_js
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'index.html')
    try:
        at = os.stat(path).st_mtime_ns
        if _words_js[0] != at:
            with open(path, encoding='utf-8') as fh:
                src = fh.read()
            i = src.index('    var bsWords = (function() {')
            _words_js = (at, '<script>' + src[i:src.index('})();   // bsWords ends here', i)] + '})();</script>')
    except (OSError, ValueError):
        return ''
    return _words_js[1]


def _url_root():
    """The origin a link unfurler must use for the picture (absolute), from
    the request when there is one (ProxyFix carries Cloud Run's https)."""
    if has_request_context():
        try:
            return request.url_root
        except Exception:
            return '/'
    return '/'


def preview_tags():
    """The link-preview tags (D79-51) for any page the server draws: Open
    Graph for Slack, Facebook, Messenger, iMessage, LinkedIn, Discord,
    Telegram and WhatsApp, the Twitter card for X, and a plain description.
    The picture's address is absolute, as every unfurler requires."""
    root = _url_root()
    image = root + PREVIEW_IMAGE
    return ''.join((
        '<meta name="description" content="%s">' % _esc(PREVIEW_DESCRIPTION),
        '<meta property="og:type" content="website">',
        '<meta property="og:site_name" content="%s">' % _esc(PREVIEW_TITLE),
        '<meta property="og:title" content="%s">' % _esc(PREVIEW_TITLE),
        '<meta property="og:description" content="%s">' % _esc(PREVIEW_DESCRIPTION),
        '<meta property="og:url" content="%s">' % _esc(root),
        '<meta property="og:image" content="%s">' % _esc(image),
        '<meta property="og:image:width" content="%d">' % PREVIEW_IMAGE_SIZE[0],
        '<meta property="og:image:height" content="%d">' % PREVIEW_IMAGE_SIZE[1],
        '<meta property="og:image:alt" content="%s">' % _esc(PREVIEW_TITLE),
        '<meta name="twitter:card" content="summary_large_image">',
        '<meta name="twitter:title" content="%s">' % _esc(PREVIEW_TITLE),
        '<meta name="twitter:description" content="%s">' % _esc(PREVIEW_DESCRIPTION),
        '<meta name="twitter:image" content="%s">' % _esc(image),
    ))


def is_preview_agent(req):
    """A link unfurler, by its user agent. It is never a person, so it gets
    the preview page whether or not a session rides along (a local test
    server hands every loopback request the stand-in identity)."""
    if req.method not in ('GET', 'HEAD'):
        return False
    ua = (req.headers.get('User-Agent') or '').lower()
    return any(a in ua for a in PREVIEW_AGENTS)


def is_preview_fetch(req):
    """A signed-out GET that is not a person's navigation: a link unfurler by
    its user agent, or any fetch that sends no Sec-Fetch-Mode (every browser
    navigation does) and does not ask for text/html. A person's browser gets
    the sign-in redirect it always got; these get the preview page."""
    if req.method not in ('GET', 'HEAD'):
        return False
    if is_preview_agent(req):
        return True
    if req.headers.get('Sec-Fetch-Mode'):
        return False
    return 'text/html' not in (req.headers.get('Accept') or '').lower()


def _pose_art(pose):
    """The public address of the art for a pose, or '' (the drawn disc
    stands until the PNG is in static/mascot/, the mascot law)."""
    fn = _deps.get('mascot_art')
    if not fn or not pose:
        return ''
    try:
        found = fn(pose)
    except Exception:
        found = None
    if not found:
        return ''
    # ART-HD (D78-2762): app.py hands the pose's 512px cut (static/mascot/cut/) while it is current.
    sub = 'cut/' if os.path.basename(os.path.dirname(found[0])) == 'cut' else ''
    return '/static/mascot/' + sub + os.path.basename(found[0])


def _page(title_tab, body_html, status, extra_head='', scripts='', theme_meta=True):
    html = ''.join((
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">',
        '<title>%s</title>' % _esc(title_tab),
        '<meta name="robots" content="noindex">',
        '<meta name="theme-color" content="#F4F7FC">' if theme_meta else '',
        '<link rel="icon" type="image/png" href="%s">' % FAVICON_PNG_DATA_URI,
        preview_tags(),
        extra_head,
        '<style>%s</style>' % (_STYLE + WORDS_STYLE),
        _THEME_SCRIPT,
        '</head><body>', MARK_HTML, '<main>', body_html, '</main>', scripts, words_script(), '</body></html>',
    ))
    resp = Response(html, status=status, mimetype='text/html')
    resp.headers['Cache-Control'] = 'no-store'
    return resp


def _button(label, target, primary, element_id=''):
    cls = 'bs-btn ' + ('bs-primary' if primary else 'bs-secondary')
    idattr = (' id="%s"' % element_id) if element_id else ''
    if target == 'reload':
        return '<button type="button" class="%s"%s onclick="location.reload()">%s</button>' % (cls, idattr, _esc(label))
    if target == 'probe':
        return '<button type="button" class="%s"%s>%s</button>' % (cls, idattr, _esc(label))
    return '<a class="%s"%s href="%s">%s</a>' % (cls, idattr, _esc(target), _esc(label))


def email_whole_html(addr):
    """EMAIL-WHOLE: an email address as the markup index.html's personEmailHtml writes, the server's one twin of it
    (Required 2026-11-15, on emails and the org tree cards: an address is never warped, never cut and never
    hidden behind a tooltip; where it cannot fit on one line it breaks only before the @). Its two parts are two
    .person-word inline-blocks in one .person-mail: the part before the last @, then the @ and the rest, each escaped,
    a <wbr> after every dot and underscore of the first part that is not its last character and before every dot of
    the domain, so a part wider than the whole line breaks at its own joints. Words with no @ before them come back
    escaped and nothing more; the text is untouched (copy and a screen reader get the address whole)."""
    s = '' if addr is None else str(addr)
    at = s.rfind('@')
    if at < 1:
        return _esc(s)
    first = re.sub(r'([._])(?=.)', r'\1<wbr>', _esc(s[:at]))
    rest = _esc(s[at + 1:]).replace('.', '<wbr>.')
    return ('<span class="person-mail"><span class="person-word">%s</span><span class="person-word">@%s</span></span>'
            % (first, rest))


def render(kind, status, **words):
    """One break page: `kind` from KINDS, `status` the HTTP status it answers
    with, `words` the values its sentences take (address, note). The title is
    the tab's name without its full stop, then the ruled middle dot and
    BriteSide; the title takes the keyboard on load (the route-focus law)."""
    k = KINDS.get(kind) or KINDS['server']
    vals = {n: (words.get(n) or '') for n in ('address', 'until')}
    missing = k.get('need') and not vals.get(k['need'])
    body = (k.get('b0') if missing and k.get('b0') else k['b'])
    body = body.replace('{address}', email_whole_html(vals['address'])).replace('{until}', _esc(vals['until']))   # EMAIL-WHOLE
    art_src = _pose_art(k.get('pose'))
    if art_src:
        # ART-HD (D78-2764): the pose stands on the page itself, nothing drawn around it (Required 2026-10-23).
        art = '<div class="brk-art brk-pose" aria-hidden="true"><img src="%s" alt="" width="144" height="144"></div>' % _esc(art_src)
    else:
        art = '<div class="brk-art" aria-hidden="true">%s</div>' % ICONS[k['icon']]
    acts = ''
    if k.get('p'):
        acts += _button(k['p'][0], k['p'][1], True, 'brkTry' if k['p'][1] in ('reload', 'probe') else '')
    if k.get('s'):
        acts += _button(k['s'][0], k['s'][1], False)
    note = words.get('note') or ''
    block = ''.join((
        '<div class="brk k-%s" data-brk="%s" role="region" aria-labelledby="brkT">' % (k['tone'], _esc(kind)),
        art,
        '<h1 class="brk-t" id="brkT" tabindex="-1">%s</h1>' % _esc(k['t']),
        '<p class="brk-b">%s</p>' % body,
        ('<p class="brk-note">%s</p>' % _esc(note)) if note else '',
        ('<div class="brk-acts">%s</div>' % acts) if acts else '',
        '</div>',
    ))
    tab = k['t'].rstrip('.!?') + ' · BriteSide'
    scripts = _FOCUS_SCRIPT + (_OFFLINE_SCRIPT if kind == 'offline' else '')
    return _page(tab, block, status, scripts=scripts)


def preview():
    """The page a link-preview fetch gets (D79-51): the mark, the app's name
    and its one sentence, carrying the tags an unfurler reads. A person who
    somehow lands on it has one door, Open BriteSide, which signs them in."""
    block = ''.join((
        '<div class="brk k-neutral" data-brk="preview" role="region" aria-labelledby="brkT">',
        '<div class="brk-art brk-mark" aria-hidden="true">', PREVIEW_MARK_HTML, '</div>',
        '<h1 class="brk-t" id="brkT" tabindex="-1">%s</h1>' % _esc(PREVIEW_TITLE),
        '<p class="brk-b">%s</p>' % _esc(PREVIEW_DESCRIPTION),
        '<div class="brk-acts">%s</div>' % _button('Open BriteSide', '/', True),
        '</div>',
    ))
    return _page(PREVIEW_TITLE, block, 200)
