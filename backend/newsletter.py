"""The BriteSide issue (D79-10): ONE template, three looks, every block built here.

The three template files the builder used to choose between were one anatomy
painted three ways, and every sibling that drifted (a heading left of its
centred neighbours, a pipe between a date and a department, a heading that
was a span) drifted because the same thing was written three times. Now
`templates/briteside-email.html` is a skeleton with one placeholder per block
and this module builds each block once:

    Masthead, Opener, Media, the eight movable sections (each a whole
    tr[data-sec] or nothing), Punchline, Footer.

A look (Classic, Teal, Playful) is a token set, nothing else. The builder's
picker still stores the old file names, so every saved draft and published
issue resolves: TEMPLATE_LOOKS maps each name to its look.

Colours the editor chooses are guarded, never trusted (_guard_colours): the
band's ink turns navy when white would fall under 4.5:1, the accent is
darkened until it reads on white and lightened until it reads on the dark
panel, and the highlight falls back to the band's ink wherever it would be
text that does not read.

The dark palette is written three times from one list (DARK_RULES): inside
prefers-color-scheme (Apple Mail, iOS Mail, Outlook for Mac, Thunderbird,
Samsung), under html.bs-dark (the app's own viewer and preview), and as the
[data-ogsc] / [data-ogsb] twins Outlook.com and the new Outlook read.

issue_plaintext(html) reads a rendered issue back as plain text, in its sent
order, for the send's plain-text part.

Nothing here imports app.py: the app's own escaping and link helpers are
handed in by render_email (see build_issue).
"""
import colorsys
import html as _html
import math
import re
import unicodedata
from html.parser import HTMLParser

try:
    from backend import email_art
except Exception:   # D79-10: Pillow missing: the issue still renders, its art URLs built by hand (app.py's route answers 503)
    email_art = None

FONT = "Gilroy, 'Avenir Next', Avenir, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
QUOTE = "Georgia, 'Times New Roman', serif"
SEP = ' · '   # D79-10 (templates-sw-07): the ruled spaced middle dot, the one separator in the issue

MONTHS = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August',
          'September', 'October', 'November', 'December')

# The issue month's traditional stone, words only (no stone colours, so no
# colour ever lands in the banned hue band).
BIRTHSTONES = {1: 'garnet', 2: 'amethyst', 3: 'aquamarine', 4: 'diamond', 5: 'emerald', 6: 'pearl',
               7: 'ruby', 8: 'peridot', 9: 'sapphire', 10: 'opal', 11: 'topaz', 12: 'turquoise'}

# The picker's stored values, kept so every saved draft and published issue
# still resolves; each names a look, never a file.
TEMPLATE_LOOKS = {
    'briteside-email.html': 'classic',
    'briteside-email-teal.html': 'teal',
    'briteside-email-playful.html': 'playful',
}

LOOKS = {
    'classic': dict(name='Classic', canvas='#E1E7EF', band='#272D3F', highlight='#31D7CA', tile='#333B52',
                    edge='0', edge_dark=None, foot_soft='#5B6470'),
    'teal': dict(name='Teal', canvas='#31D7CA', band='#00585A', highlight='#31D7CA', tile='#0B6567',
                 edge='0', edge_dark=None, foot_soft='#272D3F'),   # soft fails on the teal canvas (3.34), so both footer lines are ink
    'playful': dict(name='Playful', canvas='#FFF4EC', band='#272D3F', highlight='#FC883A', tile='#333B52',
                    edge='2px dashed #FFC7A6', edge_dark='#4A3A33', foot_soft='#5B6470'),
}

# What the builder sends when the editor never touched a colour: the brand's
# own triple. A value equal to it means "the look's own colour".
BRAND_DEFAULTS = {'header': '#272d3f', 'accent': '#018181', 'highlight': '#31d7ca'}

# The light tokens (inline, so a client that drops <style> still shows them)
# and their dark twins (the rules below).
L = dict(panel='#FFFFFF', ink='#272D3F', tx='#3D4452', soft='#5B6470', rule='#EDF1F6', inner='#F4F7FC',
         slate='#466F88', band_soft='#C9D7DE', edge='#C9D3DF')
D = dict(canvas='#0E1322', panel='#182032', ink='#EDF1F8', tx='#D5DCE8', soft='#A8B2C6', rule='#232C40',
         slate='#A9C1CB', edge='#3A4560')

# kind: (eyebrow ink light, eyebrow ink dark, wash light, wash dark, wash ink light, wash ink dark)
KINDS = {
    'birthdays': ('#B8511B', '#FFA870', '#FFF4EE', '#2E2426', '#B8511B', '#FFA870'),
    'anniversaries': ('#007173', '#4FE0D2', None, None, None, None),
    'welcome': ('#466F88', '#A9C1CB', '#F4F7FC', '#1F2A3A', '#466F88', '#A9C1CB'),
    'spotlight': ('#466F88', '#A9C1CB', None, None, None, None),
    'updates': ('#466F88', '#A9C1CB', None, None, None, None),
    'shoutouts': ('#466F88', '#A9C1CB', '#F4F7FC', '#1F2A3A', '#466F88', '#A9C1CB'),
    'game': ('#466F88', '#A9C1CB', '#E3F5F4', '#15313A', '#007173', '#4FE0D2'),
    'special': ('#466F88', '#A9C1CB', None, None, None, None),
    'media': ('#466F88', '#A9C1CB', None, None, None, None),
}


def _dark_rules():
    """The dark palette as (selector, declarations): the one list every
    dark surface is written from."""
    r = [
        ('.canvas', 'background-color:%s !important' % D['canvas']),
        ('.card', 'background-color:%s !important' % D['panel']),
        ('.ink', 'color:%s !important' % D['ink']),
        ('.tx', 'color:%s !important' % D['tx']),
        ('.soft', 'color:%s !important' % D['soft']),
        ('.rule', 'border-color:%s !important' % D['rule']),
        ('.btn-s', 'border-color:%s !important' % D['edge']),
        ('.tile-img', 'box-shadow:0 0 0 1px %s !important' % D['edge']),
    ]
    for k, v in KINDS.items():
        r.append(('.k-%s-ink' % k, 'color:%s !important' % v[1]))
        if v[2]:
            r.append(('.k-%s-wash' % k, 'background-color:%s !important' % v[3]))
            r.append(('.k-%s-washink' % k, 'color:%s !important' % v[5]))
    return r


DARK_RULES = _dark_rules()

# The count words the copy spells out (a sentence never starts on a digit).
_NUM = ('zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven',
        'twelve', 'thirteen', 'fourteen', 'fifteen', 'sixteen', 'seventeen', 'eighteen', 'nineteen', 'twenty')
_MILESTONES = (5, 10, 15, 20, 25, 30, 35, 40)


def _word(n):
    return _NUM[n] if 0 <= n < len(_NUM) else str(n)


def e(s):
    return _html.escape(str(s), quote=True)


def txt(v):
    """D78-1866: a value read as text: a string as written, a number as its
    digits, anything else (a list, an object, true/false) as nothing."""
    if isinstance(v, str):
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return str(v)
    return ''


def _int(v, lo, hi):
    try:
        n = int(str(v).strip()) if not isinstance(v, bool) else None
    except (TypeError, ValueError):
        return None
    return n if n is not None and lo <= n <= hi else None


# ------------------------------------------------------------------ colour
def _rgb(h):
    h = h.lstrip('#')
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def _hex(rgb):
    return '#%02X%02X%02X' % tuple(max(0, min(255, round(c * 255))) for c in rgb)


def _lum(h):
    def ch(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(c) for c in _rgb(h))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _mix(a, b, t):
    ra, rb = _rgb(a), _rgb(b)
    return _hex(tuple(x + (y - x) * t for x, y in zip(ra, rb)))


def _step_l(h, delta):
    r, g, b = _rgb(h)
    hh, ll, ss = colorsys.rgb_to_hls(r, g, b)
    return _hex(colorsys.hls_to_rgb(hh, max(0.0, min(1.0, ll + delta)), ss))


def _hex_ok(v):
    return isinstance(v, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', v) is not None


def _guard_colours(template_colors, look):
    """D79-10: the editor's Header, Accent and Highlight, guarded.

    Header paints the band and the punchline panel; its
    ink is white, or navy when white would fall under 4.5:1. Accent paints
    links and quote marks, darkened in 4% lightness steps until it reads at
    4.5:1 on white, with a dark twin lightened until it reads on the dark
    panel. Highlight paints the subtitle, the milestone and
    portrait rings; as text on the band it falls back to the band's ink when
    it would not read. The wordmark on the band is guarded too (D78-2832):
    "brite" takes the band's ink, and "side" keeps BriteSide's teal while
    that reads at 3:1, the floor for a word this large; on a band where it
    would not, the whole word takes the band's ink, from a file the kit cuts
    from the same word. word_file names the picture, word_side what "side"
    is painted, so the reading room's cover says the same. A value that is
    not #RRGGBB, or is the brand's own default, is the look's own colour."""
    tc = template_colors if isinstance(template_colors, dict) else {}
    lk = LOOKS[look]

    def pick(slot, own):
        v = tc.get(slot)
        if _hex_ok(v) and v.lower() != BRAND_DEFAULTS[slot]:
            return v.upper()
        return own

    band = pick('header', lk['band'])
    highlight = pick('highlight', lk['highlight'])
    accent = pick('accent', '#018181')
    band_ink = '#FFFFFF' if contrast('#FFFFFF', band) >= 4.5 or contrast('#FFFFFF', band) >= contrast(L['ink'], band) else L['ink']
    band_soft = L['band_soft'] if contrast(L['band_soft'], band) >= 4.5 else band_ink
    tile = lk['tile'] if band == lk['band'] else _mix(band, band_ink, 0.08)
    tile_ink = band_ink if contrast(band_ink, tile) >= 3 else ('#FFFFFF' if contrast('#FFFFFF', tile) > contrast(L['ink'], tile) else L['ink'])
    tile_label = L['band_soft'] if contrast(L['band_soft'], tile) >= 4.5 else tile_ink
    subtitle = highlight if contrast(highlight, band) >= 4.5 else band_ink
    band_aqua = '#31D7CA' if contrast('#31D7CA', band) >= 4.5 else band_ink
    word_side, word_file, word_ink = (('#31D7CA', 'wordmark-dark.png', 'wordmark-ink-white.png') if band_ink == '#FFFFFF'
                                      else ('#008182', 'wordmark-light.png', 'wordmark-ink-navy.png'))
    if contrast(word_side, band) < 3:
        word_side, word_file = band_ink, word_ink
    acc = accent
    for _ in range(26):
        if contrast(acc, '#FFFFFF') >= 4.5:
            break
        acc = _step_l(acc, -0.04)
    # D78-2326: a link inside an inner block (a shout-out, a new face) sits on the
    # pale #F4F7FC, where the brand teal measures 4.39:1: that one ground
    # gets its own step darker, so every link reads wherever it lands.
    acc_inner = acc
    for _ in range(26):
        if contrast(acc_inner, L['inner']) >= 4.5:
            break
        acc_inner = _step_l(acc_inner, -0.02)
    if accent == '#018181':
        acc_dark = '#4FE0D2'
    else:
        acc_dark = acc
        for _ in range(26):
            if contrast(acc_dark, D['panel']) >= 4.5:
                break
            acc_dark = _step_l(acc_dark, 0.04)
    return dict(band=band, band_ink=band_ink, band_soft=band_soft, tile=tile, tile_ink=tile_ink,
                tile_label=tile_label, subtitle=subtitle, band_aqua=band_aqua, word_file=word_file, word_side=word_side, highlight=highlight,
                accent=acc, accent_inner=acc_inner, accent_dark=acc_dark)


# ------------------------------------------------------------------ people
# D57-05 (required): a person's identifying colour is their DEPARTMENT's colour,
# everywhere, the newsletter's avatar circles included. The slots and the
# avatar shade below mirror DEPT_SLOTS / mkDeptColor in index.html exactly
# (moved here verbatim from app.py); the hashed palette survives only for
# people off the roster.
_DEPT_SLOTS = {
    'Executive': (224, 'deep', None, 30),
    'Product & Engineering': (224, 'base', None, 46),
    'Administrative': (196, 'base', None, 39),
    'Underwriting': (206, 'deep', None, 33),
    'Agent': (300, 'deep', None, 38),
    'Claims': (178, 'deep', None, 30),
    'G&A': (22, 'base', 22, 38),
    'Sales': (45, 'deep', 40, 30),
    'Customer Success': (268, 'base', None, 43),
    'Marketing': (334, 'deep', 330, 40),
}
# Off-roster fallback only. D78-711: every fill carries white bold initials
# at 3:1 or better (the large-text floor).
# D78-2501: the fourth slot is the app's deeper pink (white initials 5.3:1).
_AVATAR_COLORS = ['#0B6E70', '#5B6CF7', '#B45309', '#B63F74', '#8B5CF6', '#527FA3', '#EC4899']


def _hsl_hex(h, s, l):
    r, g, b = colorsys.hls_to_rgb((h % 360) / 360.0, l / 100.0, s / 100.0)
    return '#%02X%02X%02X' % (round(r * 255), round(g * 255), round(b * 255))


def _dept_avatar_hex(dept):
    slot = _DEPT_SLOTS.get(txt(dept).strip())   # D78-1866
    if not slot:
        return None
    hue, depth, vivid, av_light = slot
    deep = depth == 'deep'
    return _hsl_hex(vivid or hue, 58 if deep else 46, av_light or (30 if deep else 40))


def _initials(name):
    parts = [p for p in txt(name).strip().split() if p]
    if not parts:
        return '?'
    if len(parts) == 1:
        return parts[0][0].upper()
    return (parts[0][0] + parts[-1][0]).upper()


# ------------------------------------------------------------------ initials
# OT-AV (D78-3025, the email's own faces; Required 2026-10-23: initials sit
# centred in their disc, everywhere). The letters' INK stands on
# the painted disc's middle, as the app's faces do. No script runs in a mail
# client, so the issue works every number out here, from the brand face's own
# glyphs, and the cell carries them (_ini_fit):
# - The baseline belongs to the cell, never to the letters' face: the cell's
#   own text is 0px (an empty strut, alike in every face and every client) and
#   its line box is the letters' px rounded up to even, so the baseline sits
#   half of it below the cell's top padding. The letters ride that baseline in
#   an inline-block of no height (line-height 0), so no face's ascent or
#   descent moves it: Gilroy and its fallbacks (Avenir Next, Segoe UI, Roboto,
#   Arial) differ only by their caps, 0.700 to 0.716 em. The old cell centred
#   the face's line box instead, which put Gilroy's caps 2 to 3.5px high.
# - Down: the baseline goes to the half px (a device row at 2x) that sets the
#   pair's ink box nearest the disc's middle: the top padding carries the whole
#   px (Blink on a Mac draws a line's baseline on whole CSS px) and a translate
#   the rest: one device row at 2x in both engines, which move letters by rows
#   (Blink to the nearest, WebKit up to the next: so 0.5px, or 0.3px where one
#   row at 3x stands nearer than two). A client that drops the translate keeps
#   the whole px, half a px off at most.
# - Across: Blink draws letters where layout puts them; WebKit draws each letter
#   on the device px at or left of its place (measured: every face of the bench
#   within 0.09px of that model). So each letter's origin is put ON a device px
#   at 2x, the first by the cell's side padding, the second by a letter-spacing
#   of at most half a px that moves it onto one, and both engines then draw
#   the same ink: a pair's middle lands within 0.125px of the disc's, a single
#   letter's within 0.25px. text-align stays centre, so a fallback face (wider
#   or narrower than Gilroy) is still centred by the browser. The run's width is
#   known from the face's advances and kerning (_INI_KERN, the font's own), as
#   the engines lay it out (to a 64th of a px, rounded up).
# - A Mac draws a letter a little bolder upward (its font smoothing, measured:
#   0.3 device px at 2x in WebKit, 0.13 to 0.41 in Blink by the letters' shapes):
#   _INI_SMOOTH is that rise in CSS px, the row chosen for the ink as drawn.
# Each disc's letter px is data: _INI_SIZES, the design seat's sizes per disc
# (OT-AVSIZE, D78-3064, the design call b of 2026-11-11: 18px in the 56px
# rows, 31px in the 96px portrait; any other disc the letter nearest 0.325 of
# it, never under 10px), as the app's faces take them.
_INI_SIZES = {56: 18, 96: 31}
_INI_SMOOTH = 0.15
_INI_EDGE = 0.03   # how far right of its device px a letter's origin is put: layout's 64ths never round it left, and
                   # Blink's glyph places (quarter device px, rounded: measured) round it back onto the device px
# Gilroy Semibold's capitals (static/fonts/Gilroy-Semibold.otf), in thousandths
# of an em: the ink's top and bottom (up from the baseline), its left and right
# side bearings, the advance. Read from the font file; av-MAIL's proof reads
# them again.
_INI_INK = {
    'A': (700, 0, 5, 5, 655), 'B': (700, 0, 70, 30, 610), 'C': (713, -13, 35, 30, 732), 'D': (700, 0, 70, 35, 715),
    'E': (700, 0, 70, 35, 530), 'F': (700, 0, 70, 38, 518), 'G': (713, -13, 35, 35, 786), 'H': (700, 0, 70, 70, 670),
    'I': (700, 0, 70, 70, 255), 'J': (700, -13, 35, 63, 564), 'K': (700, 0, 70, 5, 603), 'L': (700, 0, 70, 15, 485),
    'M': (700, 0, 70, 70, 810), 'N': (700, 0, 70, 70, 675), 'O': (713, -13, 35, 35, 796), 'P': (700, 0, 70, 30, 590),
    'Q': (713, -41, 35, 40, 801), 'R': (700, 0, 70, 18, 613), 'S': (713, -13, 33, 29, 581),
    'T': (700, 0, 15, 15, 540), 'U': (700, -13, 63, 62, 655), 'V': (700, 0, 5, 5, 634), 'W': (700, 0, 20, 20, 999),
    'X': (700, 0, 15, 15, 600), 'Y': (700, 0, 5, 5, 613), 'Z': (700, 0, 38, 27, 530), 'À': (900, 0, 5, 5, 655),
    'Á': (900, 0, 5, 5, 655), 'Â': (900, 0, 5, 5, 655), 'Ã': (905, 0, 5, 5, 655), 'Ä': (878, 0, 5, 5, 655),
    'Å': (878, 0, 5, 5, 655), 'Æ': (700, 0, 0, 35, 880), 'Ç': (713, -218, 35, 30, 732), 'È': (900, 0, 70, 35, 530),
    'É': (900, 0, 70, 35, 530), 'Ê': (900, 0, 70, 35, 530), 'Ë': (878, 0, 70, 35, 530), 'Ì': (900, 0, -7, 52, 255),
    'Í': (900, 0, 58, -13, 255), 'Î': (900, 0, -37, -33, 255), 'Ï': (878, 0, -27, -28, 255),
    'Ð': (700, 0, 25, 35, 745), 'Ñ': (905, 0, 70, 70, 675), 'Ò': (905, -13, 35, 35, 796),
    'Ó': (905, -13, 35, 35, 796), 'Ô': (905, -13, 35, 35, 796), 'Õ': (910, -13, 35, 35, 796),
    'Ö': (883, -13, 35, 35, 796), 'Ø': (713, -13, 43, 35, 804), 'Ù': (900, -13, 63, 62, 655),
    'Ú': (900, -13, 63, 62, 655), 'Û': (900, -13, 63, 62, 655), 'Ü': (878, -13, 63, 62, 655),
    'Ý': (900, 0, 5, 5, 613), 'Þ': (700, 0, 70, 30, 590), 'Ā': (859, 0, 5, 5, 655), 'Ă': (892, 0, 5, 5, 655),
    'Ą': (700, -213, 5, 5, 655), 'Ć': (905, -13, 35, 30, 732), 'Ċ': (903, -13, 35, 30, 732),
    'Č': (905, -13, 35, 30, 732), 'Ď': (900, 0, 70, 35, 715), 'Đ': (700, 0, 25, 35, 745), 'Ē': (859, 0, 70, 35, 530),
    'Ė': (898, 0, 70, 35, 530), 'Ę': (700, -213, 70, 35, 530), 'Ě': (900, 0, 70, 35, 530),
    'Ğ': (897, -13, 35, 35, 786), 'Ġ': (903, -13, 35, 35, 786), 'Ģ': (713, -255, 35, 35, 786),
    'Ħ': (700, 0, 30, 30, 715), 'Ī': (859, 0, -12, -13, 255), 'Į': (700, -213, 44, 47, 255),
    'İ': (899, 0, 57, 56, 255), 'Ķ': (700, -255, 70, 5, 603), 'Ĺ': (900, 0, 70, 15, 485),
    'Ļ': (700, -255, 70, 15, 485), 'Ľ': (700, 0, 70, 15, 485), 'Ł': (700, 0, 30, 15, 505),
    'Ń': (900, 0, 70, 70, 675), 'Ņ': (700, -255, 70, 70, 675), 'Ň': (900, 0, 70, 70, 675),
    'Ŋ': (700, -201, 70, 70, 675), 'Ō': (864, -13, 35, 35, 796), 'Ő': (900, -13, 35, 35, 796),
    'Œ': (713, -13, 35, 35, 916), 'Ŕ': (900, 0, 70, 18, 613), 'Ŗ': (700, -255, 70, 18, 613),
    'Ř': (900, 0, 70, 18, 613), 'Ś': (905, -13, 33, 29, 581), 'Ş': (713, -218, 33, 29, 581),
    'Š': (905, -13, 33, 29, 581), 'Ţ': (700, -255, 15, 15, 540), 'Ť': (900, 0, 15, 15, 540),
    'Ŧ': (700, 0, 15, 15, 540), 'Ū': (859, -13, 63, 62, 655), 'Ů': (938, -13, 63, 62, 655),
    'Ű': (895, -13, 63, 62, 655), 'Ų': (700, -213, 63, 62, 655), 'Ŵ': (900, 0, 20, 20, 999),
    'Ŷ': (900, 0, 5, 5, 613), 'Ÿ': (878, 0, 5, 5, 613), 'Ź': (900, 0, 38, 27, 530), 'Ż': (899, 0, 38, 27, 530),
    'Ž': (900, 0, 38, 27, 530), 'Ș': (713, -255, 33, 29, 581), 'Ț': (700, -255, 15, 15, 540),
    '?': (713, -12, 40, 55, 546),
}
_INI_FLAT = (700, 0, 0, 0, 600)   # a letter the brand face does not hold and that has no base letter in it
# The face's pair kerning (its GPOS 'kern'), in thousandths of an em, for the
# capitals A to Z; an accented letter kerns as its base letter, the letters
# with no base as the look-alike below (on the left, on the right), and G with
# a breve, a dot or a cedilla by the row under 'Ğ' (else as G).
_INI_KERN = {
    'AA': 5, 'AC': -26, 'AG': -26, 'AO': -26, 'AQ': -26, 'AS': -18, 'AT': -50, 'AU': -20, 'AV': -40, 'AW': -40,
    'AY': -90, 'BJ': -20, 'BS': -10, 'BT': -20, 'BU': -6, 'BV': -16, 'BW': -16, 'BX': -10, 'BY': -31, 'BZ': -10,
    'CA': -10, 'CB': -5, 'CC': -10, 'CD': -5, 'CE': -5, 'CF': -5, 'CG': -10, 'CH': -5, 'CI': -5, 'CJ': -25, 'CK': -5,
    'CL': -5, 'CM': -5, 'CN': -5, 'CO': -10, 'CP': -5, 'CQ': -10, 'CR': -5, 'CS': -5, 'CT': -10, 'CU': -5, 'CV': -10,
    'CW': -10, 'CX': -10, 'CY': -21, 'CZ': -10, 'DA': -26, 'DJ': -55, 'DS': -26, 'DT': -40, 'DU': -6, 'DV': -30,
    'DW': -30, 'DX': -35, 'DY': -50, 'DZ': -25, 'EA': 10, 'EC': -6, 'EG': -6, 'EJ': -5, 'EO': -6, 'EQ': -6,
    'FA': -30, 'FJ': -70, 'FS': -10, 'GA': -26, 'GJ': -55, 'GS': -26, 'GT': -40, 'GU': -6, 'GV': -30, 'GW': -30,
    'GX': -35, 'GY': -50, 'GZ': -25, 'HJ': -5, 'HS': -10, 'IJ': -5, 'IS': -10, 'JA': -20, 'JJ': -40, 'JX': -10,
    'JY': -10, 'KA': 15, 'KC': -60, 'KG': -60, 'KJ': -20, 'KO': -60, 'KQ': -60, 'KS': -40, 'KU': -30, 'LA': 20,
    'LC': -45, 'LG': -45, 'LJ': -10, 'LO': -45, 'LQ': -45, 'LS': -15, 'LT': -70, 'LU': -10, 'LV': -60, 'LW': -60,
    'LY': -90, 'MJ': -5, 'MS': -10, 'NJ': -5, 'NS': -10, 'OA': -26, 'OJ': -55, 'OS': -26, 'OT': -40, 'OU': -6,
    'OV': -30, 'OW': -30, 'OX': -35, 'OY': -50, 'OZ': -25, 'PA': -70, 'PC': -6, 'PG': -6, 'PJ': -130, 'PO': -6,
    'PQ': -6, 'PS': -20, 'PT': -15, 'PV': -10, 'PW': -10, 'PX': -30, 'PY': -20, 'PZ': -20, 'QA': -26, 'QJ': -55,
    'QS': -26, 'QT': -40, 'QU': -6, 'QV': -30, 'QW': -30, 'QX': -35, 'QY': -50, 'QZ': -25, 'RC': -5, 'RG': -5,
    'RJ': -26, 'RO': -5, 'RQ': -5, 'RS': -10, 'RT': -16, 'RU': -6, 'RV': -10, 'RW': -10, 'RY': -20, 'SA': -10,
    'SB': -6, 'SC': -6, 'SD': -6, 'SE': -6, 'SF': -6, 'SG': -6, 'SH': -6, 'SI': -6, 'SJ': -20, 'SK': -6, 'SL': -6,
    'SM': -6, 'SN': -6, 'SO': -6, 'SP': -6, 'SQ': -6, 'SR': -6, 'SS': -23, 'ST': -26, 'SV': -20, 'SW': -20,
    'SX': -20, 'SY': -30, 'SZ': -10, 'TA': -50, 'TC': -40, 'TG': -40, 'TJ': -110, 'TO': -40, 'TQ': -40, 'TS': -20,
    'UA': -20, 'UJ': -40, 'UX': -10, 'UY': -10, 'VA': -40, 'VC': -30, 'VG': -30, 'VJ': -90, 'VO': -30, 'VQ': -30,
    'VS': -20, 'VZ': -10, 'WA': -40, 'WC': -30, 'WG': -30, 'WJ': -90, 'WO': -30, 'WQ': -30, 'WS': -20, 'WZ': -10,
    'XC': -35, 'XG': -35, 'XJ': -25, 'XO': -35, 'XQ': -35, 'XS': -30, 'XU': -10, 'YA': -90, 'YC': -50, 'YG': -50,
    'YJ': -155, 'YO': -50, 'YQ': -50, 'YS': -40, 'YU': -10, 'YY': 5, 'YZ': -10, 'ZA': 3, 'ZC': -26, 'ZG': -26,
    'ZJ': -11, 'ZO': -26, 'ZQ': -26, 'ZS': -20, 'ĞA': 0, 'ĞJ': 0, 'ĞS': 0, 'ĞT': -20, 'ĞU': 0, 'ĞV': -16, 'ĞW': -16,
    'ĞX': -10, 'ĞY': -30, 'ĞZ': 0,
}
_INI_KERN_LEFT = {'Ğ': 'Ğ', 'Ġ': 'Ğ', 'Ģ': 'Ğ', 'Æ': 'E', 'Ð': 'D', 'Ø': 'D', 'Þ': 'D', 'Đ': 'D', 'Ħ': 'H', 'Ł': 'L',
                  'Ŋ': 'H', 'Œ': 'E', 'Ŧ': 'H'}
_INI_KERN_RIGHT = {'Æ': 'J', 'Ð': 'B', 'Ø': 'C', 'Þ': 'B', 'Đ': 'B', 'Ħ': 'B', 'Ł': 'B', 'Ŋ': 'B', 'Œ': 'C', 'Ŧ': 'B'}
# The letters' edges as drawn: a pointed or open edge (A, V, W, X, Y, the legs of
# K and R, the ends of C and S) shows its ink a little inside its outline once
# the browser smooths it, a stem's edge does not. Measured on 512 faces in
# Chrome and WebKit at 2x with uicheck's INK reader (left and right, in
# hundredths of a CSS px at 2x; C's right, W's right and Q's left, which that
# bench did not hold, from a render of the outlines scaled to it). It picks
# which of the device-px places a pair takes; it never moves a letter itself.
_INI_SEEN = {'A': (8, 6), 'C': (2, 8), 'E': (0, 3), 'J': (6, 0), 'K': (0, 10), 'O': (2, -2), 'Q': (1, 0), 'R': (0, 7),
             'S': (5, 2), 'T': (0, 2), 'V': (10, 8), 'W': (8, 7), 'X': (9, 7), 'Y': (14, 13), 'Z': (0, -2)}


def _ini_px(size):
    """The letters' px for a disc of `size` px: _INI_SIZES, else the letter
    nearest 0.325 of the disc, never under 10px (OT-AVSIZE)."""
    return _INI_SIZES.get(size) or max(10, int(round(size * 0.325)))


def _ini_glyph(ch):
    """One letter's ink and advance (top, bottom, left, right, advance). A
    letter the brand face lacks takes its base letter's, with an accent
    above reaching 900 and one below -213 (the face's own accented
    capitals); any other is a flat capital."""
    g = _INI_INK.get(ch)
    if g:
        return g
    parts = unicodedata.normalize('NFD', ch)
    g = _INI_INK.get(parts[:1])
    if not g:
        return _INI_FLAT
    top, bot = g[0], g[1]
    for mark in parts[1:]:
        if unicodedata.combining(mark) == 230:
            top = max(top, 900)
        elif unicodedata.combining(mark):
            bot = min(bot, -213)
    return (top, bot, g[2], g[3], g[4])


def _ini_kern(a, z):
    """The face's kerning between two capitals, in thousandths of an em."""
    a = _INI_KERN_LEFT.get(a) or unicodedata.normalize('NFD', a)[:1]
    z = _INI_KERN_RIGHT.get(z) or unicodedata.normalize('NFD', z)[:1]
    if a == 'Ğ' and a + z not in _INI_KERN:
        a = 'G'
    return _INI_KERN.get(a + z, 0)


def _ini_len(v, places=2):
    """A length for the markup: '15px', '0.55px', '-0.31px', or '0'."""
    v = round(v, places)
    return '0' if abs(v) < 0.5 * 10 ** -places else ('%gpx' % v)


def _ini_fit(letters, size, rim=0):
    """Where initials stand in a disc of `size` px (the fill; a ring of `rim`
    px stands outside it): (letter px, line px, padding top, right, bottom,
    left, lift, letter-spacing), the paddings from the fill's edges and the
    lift and letter-spacing in CSS px. The pair's ink: the highest top and
    the lowest bottom of its letters, from the first letter's left side
    bearing to the last one's right."""
    fs = _ini_px(size)
    gs = [_ini_glyph(ch) for ch in letters] or [_INI_FLAT]
    top, bot = max(g[0] for g in gs), min(g[1] for g in gs)
    line = fs + fs % 2
    # down: the baseline, from the outer top (the ink's middle stands (top + bottom) / 2 above it), on the nearest
    # half px: the whole px by the top padding, the half by the translate
    want = rim + size / 2.0 + (top + bot) / 2000.0 * fs + _INI_SMOOTH
    half = math.floor(2 * want + 0.5) / 2.0
    pt = max(0, int(math.floor(half)) - rim - line // 2)
    pb = max(0, size - pt - line)
    lift = half - (rim + pt + line // 2)
    if lift == 0.5 and math.floor(3 * want + 0.5) - 3 * (rim + pt + line // 2) <= 1:
        lift = 0.3   # still one row at 2x in both engines, and one row (not two) at 3x where that is nearer
    lift = round(lift, 2)
    # across, from the fill's left edge: each letter's origin on a half px, nearest the disc's middle; the ink as
    # drawn (_INI_SEEN) stands (seen left - seen right) / 2 right of the outline's
    s, mid = fs / 1000.0, size / 2.0
    adv = [g[4] * s for g in gs]
    kern = [_ini_kern(letters[i], letters[i + 1]) * s for i in range(len(letters) - 1)] if len(gs) == len(letters) else []
    seen = ((_INI_SEEN.get(unicodedata.normalize('NFD', letters[0])[:1], (0, 0))[0]
             - _INI_SEEN.get(unicodedata.normalize('NFD', letters[-1])[:1], (0, 0))[1]) / 200.0) if letters else 0.0
    spacing = 0.0
    if len(gs) == 2 and kern:
        gap = adv[0] + kern[0]   # where layout puts the second letter
        best = None
        for g2 in (math.floor(2 * gap) / 2.0, math.floor(2 * gap) / 2.0 + 0.5):
            ink = (gs[0][2] * s + g2 + adv[1] - gs[1][3] * s) / 2.0   # the ink's middle from the first origin
            org = math.floor(2 * (mid - ink - seen) + 0.5) / 2.0
            key = (round(abs(org + ink + seen - mid), 6), abs(g2 - gap))
            if best is None or key < best[0]:
                best = (key, g2, org)
        _key, g2, org = best
        spacing = g2 - gap
        run = adv[0] + kern[0] + adv[1] + 2 * spacing   # the engines add the spacing after each letter
    else:
        ink = (gs[0][2] * s + sum(adv) + sum(kern) - gs[-1][3] * s) / 2.0 + seen
        org = math.floor(2 * (mid - ink) + 0.5) / 2.0 if len(gs) == 1 else mid - ink
        run = sum(adv) + sum(kern)
    width = math.ceil(run * 64 - 1e-6) / 64.0
    side = 2 * (org + _INI_EDGE) - size + width   # the left padding less the right, which centres the run there
    return fs, line, pt, max(0.0, -side), pb, max(0.0, side), lift, spacing


# NL-ACCOUNTS: one anchor of the app's link pass (app.py email_linkify: a bare
# address or a [label](address), each written exactly so), its address and the
# words it wraps.
_LINK_PASS = re.compile(r'<a href="([^"]*)" target="_blank" rel="noopener noreferrer" style="[^"]*">(.*?)</a>', re.S)


class _Ctx(object):
    """One render's state: the base URL, the look, the guarded colours,
    the roster lookups and the app's own helpers."""

    def __init__(self, base_url, look, colours, roster, helpers):
        self.base = base_url.rstrip('/')
        self.look = look
        self.lk = LOOKS[look]
        self.c = colours
        self._by_name = {}
        for emp in roster or []:
            if isinstance(emp, dict):
                key = txt(emp.get('name')).strip().lower()
                if key and key not in self._by_name:
                    self._by_name[key] = emp
        self.linkify_raw = helpers['linkify']
        self.safe_url_raw = helpers['safe_url']
        self.basic_html = helpers['basic_html']
        self.pos_y = helpers['pos_y']
        # NL-ACCOUNTS: the app's judge of an address (app.py own_link_refusal), '' for one BriteSide may link
        self.own = helpers.get('own') or (lambda u: '')

    def safe_url(self, url):
        """The app's safe_url, and NL-ACCOUNTS (Required 2026-11-15: BriteSide never opens, stores or links to brite.co or
        BriteCo's own social media accounts): every address the issue links or loads passes here, and one on brite.co
        or one of BriteCo's own accounts answers '', so the issue never links to it or loads it."""
        if isinstance(url, str) and self.own(url):
            return ''
        return self.safe_url_raw(url)

    def art(self, name):
        if email_art is None:
            return '%s/email-art/%s' % (self.base, name)
        return email_art.asset_url(self.base, name)

    def link(self, fragment):
        return e(self.base + '/#' + fragment)

    def linkify(self, escaped, inner=False):
        """The app's link pass (D78-771), its anchors wearing the guarded
        accent (its inner-block step on a pale inner block) and the
        dark-mode class. NL-ACCOUNTS: an address in the words that opens
        brite.co or one of BriteCo's own accounts stays the words it was
        written as, never a link."""
        out = _LINK_PASS.sub(lambda m: m.group(2) if self.own(_html.unescape(m.group(1))) else m.group(0),
                             self.linkify_raw(escaped))
        return out.replace('rel="noopener noreferrer" style="color: #018181;',
                           'rel="noopener noreferrer" class="accent" style="color: %s;'
                           % self.c['accent_inner' if inner else 'accent'])

    def person(self, p):
        """(name, email, department, colour) for a row, filling what the
        payload lacks from the roster by name (D57: a NAME must resolve too)."""
        name = txt(p.get('name')).strip()
        emp = self._by_name.get(name.lower()) or {}
        email = txt(p.get('email')).strip() or txt(emp.get('email')).strip()
        dept = txt(p.get('department')).strip() or txt(emp.get('department')).strip()
        colour = (_dept_avatar_hex(dept)
                  or _AVATAR_COLORS[(sum(ord(ch) for ch in name) if name else 0) % len(_AVATAR_COLORS)])
        return name, email.lower(), dept, colour


# ------------------------------------------------------------------ pieces
TABLE = '<table role="presentation" cellspacing="0" cellpadding="0" border="0"'
# NL-SIZE (wave1b-NL-2's worst issue under its 90,000-byte budget, which keeps the email clear of Gmail's 102 KB
# clip): a person row's face and badge are written once per person, so they carry only what draws them. Each is a
# table of one cell whose padding is written inline on all four sides, which overrides cellpadding (an attribute is
# only a hint beneath any style), and a table with no border attribute has no border, all that border="0" said:
# TILE, the date and years badges. The initials disc is aria-hidden="true" as well, so no screen reader meets it and
# a role says nothing: DISC. Both draw what TABLE drew there, pixel for pixel (proof nlsize1-NL-SIZE). TABLE itself
# stays as written: the reading room's patterns (_SHOWN_EMPTY_BLOCK) find it in the issues already sent.
TILE = '<table role="presentation" cellspacing="0"'
DISC = '<table aria-hidden="true" cellspacing="0"'


def _p(cls, style, inner, tag='p'):
    """One text block; an empty class writes no class attribute (NL-SIZE)."""
    return '<%s%s style="%s">%s</%s>' % (tag, (' class="%s"' % cls) if cls else '', style, inner, tag)


def _avatar(ctx, p, size=56, ring=None):
    """A photo, or initials on the department colour. A photo carries its
    person's name and sits on the department colour, so a picture that
    fails to load still leaves a coloured disc and a name. A ring stands
    outside the face, a photo's and the initials' alike (OT-AV: the
    initials' table is as wide as the face and its ring, so its fill is the
    face's size and round), and the initials are centred by _ini_fit. The
    initials' table opens with DISC (NL-SIZE: the bytes the budget holds)."""
    name, _email, _dept, colour = ctx.person(p)
    img = ctx.safe_url(txt(p.get('image_url')).strip())
    rim = 3 if ring else 0
    border = 'border:%dpx solid %s;' % (rim, ring) if ring else ''
    if img:
        return ('<img src="%s" width="%d" height="%d" alt="%s" style="display:block;width:%dpx;height:%dpx;'
                'border-radius:50%%;object-fit:cover;background-color:%s;%s">'
                % (img, size, size, e(name) or 'Photo', size, size, colour, border))
    ini = _initials(name)
    fs, line, pt, pr, pb, pl, lift, spacing = _ini_fit(ini, size, rim)
    out = size + 2 * rim
    return ('%s width="%d" height="%d" style="width:%dpx;height:%dpx;border-radius:50%%;background-color:%s;%s">'
            '<tr><td align="center" valign="top" style="padding:%s %s %s %s;font-size:0;line-height:%dpx;font-weight:600;color:#FFFFFF;">'
            '<span style="display:inline-block;font-size:%dpx;line-height:0;%s%s">%s</span></td></tr></table>'
            % (DISC, out, out, out, out, colour, border, _ini_len(pt), _ini_len(pr, 3), _ini_len(pb), _ini_len(pl, 3), line, fs,
               ('letter-spacing:%s;' % _ini_len(spacing, 3)) if _ini_len(spacing, 3) != '0' else '',
               ('transform:translateY(%s);' % _ini_len(lift)) if _ini_len(lift) != '0' else '', e(ini)))


def _eyebrow_head(ctx, kind, eyebrow, title, intro=None, tile=None):
    """The only section header: an eyebrow and an h2 (D79-10,
    templates-sw-04 and -11: every section heading is an h2 in the same
    left-aligned block). A section with no imagery of its own adds its one
    animated glyph tile."""
    head = (_p('k-%s-ink' % kind, 'margin:0 0 4px 0;font-size:12px;line-height:16px;font-weight:600;letter-spacing:1.4px;'
               'text-transform:uppercase;color:%s;' % KINDS[kind][0], e(eyebrow))
            + '<h2 class="ink h2" style="margin:0;font-size:26px;line-height:32px;font-weight:600;color:%s;">%s</h2>' % (L['ink'], e(title)))
    if tile:
        head = ('%s width="100%%"><tr><td width="48" valign="middle" style="width:48px;padding:0 16px 0 0;">'
                '<img class="tile-img" src="%s" width="48" height="48" alt="" style="display:block;width:48px;height:48px;border-radius:12px;"></td>'
                '<td valign="middle">%s</td></tr></table>' % (TABLE, ctx.art(tile), head))
    if intro:
        head += _p('soft', 'margin:14px 0 0 0;font-size:16px;line-height:25px;color:%s;' % L['soft'], intro)
    return head


def _card(ctx, sec, inner, top=None, pad='32px 32px 30px 32px'):
    """A panel: white, radius 20, no border and no shadow (depth is the tone
    step from the canvas). `sec` makes it one movable tr[data-sec]."""
    band = ''
    if top:
        band = ('<tr><td style="padding:0;line-height:0;font-size:0;border-radius:19px 19px 0 0;">'
                '<img src="%s" width="638" alt="" class="fluid" style="display:block;width:100%%;max-width:638px;height:auto;'
                'border:0;border-radius:19px 19px 0 0;"></td></tr>' % ctx.art(top))
        pad = '24px 32px 30px 32px'
    edge = ctx.lk['edge']
    return ('<tr%s><td class="gap" style="padding:16px 0 0 0;">'
            '%s width="100%%" class="card card-in" style="border-collapse:separate;background-color:#FFFFFF;%sborder-radius:20px;">'
            '%s<tr><td class="pad" style="padding:%s;">%s</td></tr></table></td></tr>'
            % (' data-sec="%s"' % sec if sec else '', TABLE, ('border:%s;' % edge) if edge != '0' else '', band, pad, inner))


def _button(ctx, label, href, kind='secondary', filled=False):
    """One recipe per kind, built bulletproof (a td holding a padded a, so
    the whole button is the link in every client), radius 12, no pill."""
    if kind == 'primary':
        return ('%s style="margin:0;"><tr><td class="btn-p" bgcolor="#FC883A" style="border-radius:12px;background-color:#FC883A;">'
                '<a href="%s" target="_blank" style="display:inline-block;padding:14px 24px;font-size:16px;line-height:20px;'
                'font-weight:600;color:#FFFFFF;text-decoration:none;border-radius:12px;">%s</a></td></tr></table>'
                % (TABLE, href, e(label)))
    return ('%s style="margin:0;"><tr><td class="btn-s%s" style="border-radius:12px;border:1.5px solid %s;%s">'
            '<a class="ink" href="%s" target="_blank" style="display:inline-block;padding:12px 20px;font-size:15px;line-height:20px;'
            'font-weight:600;color:%s;text-decoration:none;border-radius:12px;">%s</a></td></tr></table>'
            % (TABLE, ' card' if filled else '', L['edge'], 'background-color:#FFFFFF;' if filled else '', href, L['ink'], e(label)))


def _spacer(h):
    return '<div style="height:%dpx;line-height:%dpx;font-size:1px;">&nbsp;</div>' % (h, h)


def _person_row(ctx, p, meta, badge, first, plain):
    """Avatar 56, the name (a door to the profile when the email is known),
    the meta line and a right badge; a rule between rows only. `plain` is
    the row as issue_plaintext reads it."""
    name, email, _dept, _c = ctx.person(p)
    shown = e(name)
    av = _avatar(ctx, p)
    if email:
        href = ctx.link('profile:' + email)
        shown = '<a class="ink" href="%s" target="_blank" style="color:%s;text-decoration:none;">%s</a>' % (href, L['ink'], shown)
        av = '<a href="%s" target="_blank" style="text-decoration:none;">%s</a>' % (href, av)
    meta_html = _p('soft', 'margin:2px 0 0 0;font-size:14px;line-height:20px;color:%s;' % L['soft'], meta) if meta else ''
    return ('<tr data-pt="%s"><td class="rule" style="padding:14px 0;%s">%s width="100%%"><tr>'
            '<td width="56" valign="middle" style="width:56px;">%s</td>'
            '<td valign="middle" style="padding:0 12px 0 14px;">%s%s</td>'
            '%s</tr></table></td></tr>'
            % (e(plain), '' if first else 'border-top:1px solid %s;' % L['rule'], TABLE, av,
               _p('ink', 'margin:0;font-size:17px;line-height:22px;font-weight:600;color:%s;' % L['ink'], shown), meta_html,
               ('<td width="56" align="right" valign="middle" style="width:56px;">%s</td>' % badge) if badge else ''))


def _date_badge(mon, day):
    """The date as a designed object: the month's capitals over the day."""
    return ('%s width="56" class="k-birthdays-wash" style="width:56px;border-collapse:separate;border-radius:12px;background-color:#FFF4EE;"><tr>'
            '<td align="center" style="padding:7px 0 6px 0;">%s%s</td></tr></table>'
            % (TILE, _p('k-birthdays-washink', 'margin:0;font-size:11px;line-height:13px;font-weight:600;letter-spacing:1px;color:#B8511B;', e(mon.upper())),
               _p('ink', 'margin:1px 0 0 0;font-size:22px;line-height:24px;font-weight:600;color:%s;' % L['ink'], e(day))))


def _years_badge(ctx, n):
    """The years on a teal block; a milestone wears the highlight ring."""
    ring = 'border:2px solid %s;' % ctx.c['highlight'] if n in _MILESTONES else ''
    return ('%s width="56" style="width:56px;border-collapse:separate;border-radius:12px;background-color:#008182;%s"><tr>'
            '<td align="center" style="padding:6px 0;">%s%s</td></tr></table>'
            % (TILE, ring, _p('', 'margin:0;font-size:22px;line-height:24px;font-weight:600;color:#FFFFFF;', str(n)),
               _p('', 'margin:0;font-size:11px;line-height:13px;font-weight:600;letter-spacing:.6px;color:#FFFFFF;', 'YEAR' if n == 1 else 'YEARS')))


def _rows(rows, top=18):
    return '%s width="100%%" style="margin:%dpx 0 0 0;">%s</table>' % (TABLE, top, ''.join(rows))


def _group_label(text):
    return ('<tr><td style="padding:22px 0 4px 0;">%s</td></tr>'
            % _p('k-birthdays-ink', 'margin:0;font-size:12px;line-height:16px;font-weight:600;letter-spacing:1.4px;'
                 'text-transform:uppercase;color:#B8511B;', e(text)))


# ------------------------------------------------------------------ issue data
def _norm(data):
    """The request, read defensively (the D78 input guards): every list or
    object field that arrives as another type, or as null, is absent."""
    d = data if isinstance(data, dict) else {}

    def obj(k):
        v = d.get(k)
        return v if isinstance(v, dict) else {}

    def lst(k):
        v = d.get(k)
        return v if isinstance(v, list) else []
    return d, obj, lst


def _month_num_of(month_name):
    name = txt(month_name).strip().lower()
    for i, m in enumerate(MONTHS):
        if m.lower() == name or (len(name) >= 3 and m.lower().startswith(name)):
            return i + 1
    return 0


class _Issue(object):
    """Everything the blocks need, computed once from the payload."""

    def __init__(self, data, ctx):
        d, obj, lst = _norm(data)
        self.ctx = ctx
        month = txt(d.get('month')).strip()
        self.month = month.capitalize() if month else ''
        self.year = txt(d.get('year')).strip()
        mn = _int(d.get('month_num'), 1, 12) or _month_num_of(self.month)
        self.month_num = mn
        if not self.month and mn:
            self.month = MONTHS[mn - 1]
        # joke: setup | punchline (D78-208: ' ... ' is the older separator)
        raw = txt(d.get('joke'))
        setup, punch = raw.strip(), ''
        cut, skip = raw.find('|'), 1
        if cut == -1:
            cut, skip = raw.find(' ... '), 5
        if cut != -1:
            setup, punch = raw[:cut].strip(), raw[cut + skip:].strip()
        self.setup, self.punch = setup, punch
        # birthdays, grouped: the issue month first, then each other month
        self.bheads = obj('birthday_headings')
        self.birthdays = [b for b in lst('birthdays') if isinstance(b, dict) and txt(b.get('name')).strip()]
        self.anniversaries = ([a for a in lst('anniversaries') if isinstance(a, dict) and txt(a.get('name')).strip()]
                              if d.get('anniversaries_enabled', True) else [])
        self.welcome = ([h for h in lst('welcome_hires') if isinstance(h, dict) and txt(h.get('name')).strip()]
                        if d.get('welcome_enabled', False) else [])
        sps = [s for s in lst('spotlights') if isinstance(s, dict) and txt(s.get('name')).strip()]
        if not sps:
            one = obj('spotlight')
            sps = [one] if txt(one.get('name')).strip() else []
        self.spotlights = sps
        ups = []
        if d.get('updates_enabled', True):
            for u in lst('updates')[:5]:
                if isinstance(u, dict) and (txt(u.get('title')).strip() or txt(u.get('body')).strip()):
                    ups.append(u)
        self.updates = ups
        self.shoutouts = ([s for s in lst('shoutouts') if isinstance(s, dict) and txt(s.get('text')).strip()]
                          if d.get('shoutouts_enabled', True) else [])
        self.special = obj('special_section')
        self.special_more = [x for x in lst('special_sections')[1:] if isinstance(x, dict)]
        self.game = obj('game')
        self.media = obj('media')

    def counts(self):
        """The month in numbers, in the tile order, only what the issue holds."""
        out = []
        for n, one, many in ((len(self.birthdays), 'birthday', 'birthdays'),
                             (len(self.anniversaries), 'anniversary', 'anniversaries'),
                             (len(self.welcome), 'new face', 'new faces'),
                             (len(self.updates), 'update', 'updates'),
                             (len(self.shoutouts), 'shout-out', 'shout-outs')):
            if n:
                out.append((n, one if n == 1 else many))
        return out

    def next_month(self):
        return MONTHS[self.month_num % 12] if self.month_num else ''

    def issue_hash(self):
        y = _int(self.year, 1900, 2200)
        if y and self.month_num:
            return 'issues:%04d-%02d' % (y, self.month_num)
        return 'issues'


# ------------------------------------------------------------------ blocks
def _stat_tiles(iss):
    """Up to four real numbers, never invented (D34, reel 4): four are one
    row on a computer and two rows of two on a phone; three are one row of
    three; two one row of two; fewer than two, no row. Every tile the same
    width, every gap 8px (table-layout fixed shares the width equally)."""
    c = iss.ctx.c
    items = iss.counts()[:4]
    if len(items) < 2:
        return ''

    def tile(n, label):
        return ('<td class="tile" valign="top" data-pt="%d %s">%s width="100%%" style="border-collapse:separate;border-radius:12px;background-color:%s;">'
                '<tr><td style="padding:12px 14px;">%s%s</td></tr></table></td>'
                % (n, e(label), TABLE, c['tile'],
                   _p('', 'margin:0;font-size:26px;line-height:28px;font-weight:600;color:%s;' % c['tile_ink'],
                      '<span class="gm-scr"><span class="gm-dif">%d</span></span>' % n),
                   _p('', 'margin:2px 0 0 0;font-size:13px;line-height:17px;color:%s;' % c['tile_label'],
                      '<span class="gm-scr"><span class="gm-dif">%s</span></span>' % e(label))))

    gap = '<td class="gap8" width="8" style="width:8px;font-size:0;line-height:0;">&nbsp;</td>'

    def row(xs):
        return ('%s width="100%%" style="table-layout:fixed;"><tr>%s</tr></table>'
                % (TABLE, gap.join(tile(n, l) for n, l in xs)))
    if len(items) == 4:
        inner = ('%s width="100%%" style="table-layout:fixed;"><tr>'
                 '<td class="half half-a" valign="top">%s</td>%s<td class="half" valign="top">%s</td></tr></table>'
                 % (TABLE, row(items[:2]), gap.replace('gap8', 'gap8 halfgap'), row(items[2:])))
    else:
        inner = row(items)
    return '<div class="rise d2 stats" style="margin:22px 0 0 0;">%s</div>' % inner


def band_is_teal(band):
    """D78-2832: the one rule for the logo on a band (Required 2026-10-24: no teal
    emblem on a teal ground): a band whose hue lies in 150
    to 200 degrees with saturation of at least 0.15 is teal, and takes the approved
    dark render as a tile, which brings its own navy ground. Any other band
    takes the transparent house. The approved art is never recoloured."""
    v = (band or '').lstrip('#')
    if not re.fullmatch(r'[0-9a-fA-F]{6}', v):
        return False
    h, _, s = colorsys.rgb_to_hls(*(int(v[i:i + 2], 16) / 255.0 for i in (0, 2, 4)))
    return s >= 0.15 and 150.0 <= h * 360.0 <= 200.0


def house_file(band):
    """The house in a SQUARE picture for this band: the reading room's cover and
    a sent issue's old hero slot, both square frames."""
    return 'house-3d-dark-440.png' if band_is_teal(band) else 'house-3d-448.png'


def _masthead(iss):
    ctx, c = iss.ctx, iss.ctx.c
    band_png = ctx.art('band-%s.png' % c['band'].lstrip('#').lower())
    if band_is_teal(c['band']):
        art = '<img class="hero" src="%s/static/email/house-3d-dark-440.png" width="220" height="220" alt="" style="display:block;width:220px;height:220px;border:0;border-radius:20px;">' % e(ctx.base)
    else:
        art = '<img class="hero" src="%s/static/email/house-3d-440.png" width="234" height="224" alt="" style="display:block;width:234px;height:224px;border:0;">' % e(ctx.base)
    wm = lambda s: '<span class="gm-scr"><span class="gm-dif">%s</span></span>' % s   # noqa: E731
    return (
        '<tr><td class="band" bgcolor="%s" style="background-color:%s;background-image:url(%s);border-radius:20px;padding:26px 32px 30px 32px;">'
        '%s width="100%%"><tr>'
        # the file carries 4 px of clear space at its left: the ink lines up with the word and the subtitle under it;
        # NL-ACCOUNTS (Required 2026-11-15: BriteSide never links to brite.co): the mark is BriteCo's name, never a link
        '<td align="left" valign="middle"><img src="%s/static/briteco-logo-white.png" width="92" height="22" alt="BriteCo" style="display:block;width:92px;height:auto;border:0;margin-left:-4px;"></td>'
        '<td align="right" valign="middle" style="font-size:13px;line-height:18px;font-weight:600;letter-spacing:.4px;color:%s;">%s</td>'
        '</tr></table>'
        '%s width="100%%"><tr>'
        '<td class="stack mast-text" valign="middle" style="padding:26px 12px 0 0;">'
        # D78-2832: the title is BriteCo's own wordmark as a picture, still the issue's one heading (its alt reads where pictures are off and in the plain part)
        '<h1 class="rise" style="margin:0;"><img src="%s/static/email/%s" width="205" height="41" alt="BriteSide" style="display:block;width:205px;height:41px;border:0;font-size:32px;line-height:41px;font-weight:600;color:%s;"></h1>'
        '<p class="rise d1" style="margin:14px 0 0 0;font-size:18px;line-height:24px;font-weight:600;color:%s;">%s</p>'
        '</td>'
        '<td class="stack mast-art" width="236" valign="middle" align="right" style="width:236px;padding:18px 0 0 0;">'
        '%s</td>'
        '</tr></table>%s</td></tr>'
        % (c['band'], c['band'], band_png, TABLE, e(ctx.base), c['band_soft'],
           wm(e(('%s %s' % (iss.month, iss.year)).strip())), TABLE, e(ctx.base), c['word_file'], c['band_ink'],
           c['subtitle'], wm(e('The %s issue' % iss.month) if iss.month else 'This month&rsquo;s issue'),
           art, _stat_tiles(iss))
    )


def _opener(iss):
    if not iss.setup:
        return ''
    ctx = iss.ctx
    tease = (_p('soft', 'margin:14px 0 0 0;font-size:14px;line-height:20px;color:%s;' % L['soft'],
                'The punchline is waiting at the end of this issue.') if iss.punch else '')
    return _card(ctx, None,
                 '<p class="accent" aria-hidden="true" style="margin:0;font-family:%s;font-size:64px;line-height:40px;color:%s;">&ldquo;</p>'
                 '%s%s' % (QUOTE, ctx.c['accent'],
                           _p('ink joke', 'margin:6px 0 0 0;font-size:24px;line-height:32px;font-weight:600;color:%s;' % L['ink'], e(iss.setup)),
                           tease),
                 pad='28px 32px 26px 32px')


def _media(iss):
    """The optional intro add-on (the old _build_media_html, restyled): an
    image, a YouTube card or a news card, in its own panel."""
    ctx, media = iss.ctx, iss.media
    if not media or not media.get('enabled'):
        return ''

    def s(v):   # D78-1866: every text the block reads is text or nothing
        return v.strip() if isinstance(v, str) else ''
    kind = s(media.get('type')).lower()
    if not kind:
        return ''
    og = media.get('og')   # D78-370: a null or non-object og is an absent one
    og = og if isinstance(og, dict) else {}
    alt = e(s(media.get('alt_text'))) or e(s(og.get('title'))) or 'Featured media'
    link_url = s(media.get('link_url'))
    source_url = s(og.get('source_url')) or s(og.get('url'))
    header = s(media.get('header'))
    intro = s(media.get('intro_text'))
    head = ''
    if header:
        head += _p('k-media-ink', 'margin:0 0 10px 0;font-size:12px;line-height:16px;font-weight:600;letter-spacing:1.4px;'
                   'text-transform:uppercase;color:%s;' % KINDS['media'][0], e(header))
    if intro:
        head += _p('tx', 'margin:0 0 16px 0;font-size:16px;line-height:25px;color:%s;' % L['tx'], e(intro))
    img_style = 'display:block;width:100%;max-width:574px;height:auto;border:0;border-radius:12px;'

    def img(src):
        return '<img src="%s" alt="%s" width="574" class="fluid" style="%s">' % (src, alt, img_style)
    if kind in ('image', 'gif', 'meme', 'social'):
        src = ctx.safe_url(s(media.get('image_url')))
        if not src:
            return ''
        href = ctx.safe_url(link_url or source_url)
        body = ('<a href="%s" target="_blank" style="text-decoration:none;">%s</a>' % (href, img(src))) if href else img(src)
    elif kind == 'youtube':
        thumb = ctx.safe_url(s(og.get('image')))
        yt = ctx.safe_url(source_url)
        if not thumb or not yt:
            return ''
        title = e(s(og.get('title')) or 'A video worth watching')
        body = ('<a href="%s" target="_blank" style="text-decoration:none;">%s</a>'
                % (yt, img(thumb))
                + _p('ink', 'margin:14px 0 0 0;font-size:18px;line-height:25px;font-weight:600;color:%s;' % L['ink'], title)
                + _spacer(14) + _button(ctx, 'Watch on YouTube', yt))
    elif kind == 'news':
        title = e(s(og.get('title')))
        url = ctx.safe_url(source_url)
        if not url or not title:
            return ''
        pic = ctx.safe_url(s(og.get('image')))
        site = e(s(og.get('site_name')))
        desc = e(s(og.get('description'))[:200])
        body = (('<a href="%s" target="_blank" style="text-decoration:none;">%s</a>' % (url, img(pic)) + _spacer(14) if pic else '')
                + (_p('soft', 'margin:0 0 4px 0;font-size:13px;line-height:18px;font-weight:600;color:%s;' % L['soft'], site) if site else '')
                + _p('ink', 'margin:0;font-size:18px;line-height:25px;font-weight:600;color:%s;' % L['ink'], title)
                + (_p('tx', 'margin:6px 0 0 0;font-size:15px;line-height:23px;color:%s;' % L['tx'], desc) if desc else '')
                + _spacer(14) + _button(ctx, 'Read more', url))
    else:
        return ''
    return _card(ctx, None, head + body)


def _birthdays(iss):
    ctx = iss.ctx
    if not iss.birthdays:
        return ''
    primary, others = [], {}
    for b in iss.birthdays:
        m = _int(b.get('month_num'), 1, 12) or iss.month_num
        if not iss.month_num or m == iss.month_num:
            primary.append(b)
        else:
            others.setdefault(m, []).append(b)

    def rows_for(group, mnum):
        full = MONTHS[mnum - 1] if mnum else iss.month
        out = []
        for i, b in enumerate(group):
            name, _em, dept, _c = ctx.person(b)
            day = txt(b.get('birthday_day')).strip()
            badge = _date_badge(full[:3], day) if (full and day) else ''
            plain = ', '.join(x for x in (name, dept, ('%s %s' % (full, day)) if (full and day) else '') if x)
            out.append(_person_row(ctx, b, e(dept), badge, i == 0, plain))
        return out
    body = []
    user_primary = txt(iss.bheads.get('primary')).strip()[:500]
    user_secondary = txt(iss.bheads.get('secondary')).strip()[:500]
    if primary:
        rows = rows_for(primary, iss.month_num)
        if others and user_primary:
            rows.insert(0, _group_label(user_primary))
        body.append(_rows(rows))
    for k, mnum in enumerate(sorted(others)):
        label = (user_secondary if (k == 0 and user_secondary) else 'Also celebrating in %s' % MONTHS[mnum - 1])
        body.append(_rows([_group_label(label)] + rows_for(others[mnum], mnum), top=4 if primary else 18))
    n = len(primary)
    intro = []
    if n:
        intro.append('%s a candle this month.' % ('One teammate adds' if n == 1 else '%s teammates add' % _word(n).capitalize()))
    if iss.month_num:
        intro.append('%s&rsquo;s birthstone is the %s.' % (e(MONTHS[iss.month_num - 1]), BIRTHSTONES[iss.month_num]))
    inner = (_eyebrow_head(ctx, 'birthdays', 'Birthdays', 'Happy birthday!', ' '.join(intro) or None)
             + ''.join(body) + _spacer(18) + _button(ctx, 'Send your wishes in BriteSide', ctx.link('feed')))
    return _card(ctx, 'birthdays', inner, top='confetti-birthdays.gif')


def _anniversaries(iss):
    ctx = iss.ctx
    if not iss.anniversaries:
        return ''
    y_issue = _int(iss.year, 1900, 2200)
    rows, milestones = [], []
    for i, a in enumerate(iss.anniversaries):
        name, _em, dept, _c = ctx.person(a)
        mnum = _int(a.get('anniversary_month'), 1, 12) or iss.month_num
        mon = MONTHS[mnum - 1] if mnum else iss.month
        day = txt(a.get('anniversary_day')).strip()
        since = _int(a.get('anniversary_year'), 1900, 2200)
        yrs = _int(a.get('years'), 1, 99)
        if not yrs and since and y_issue and y_issue > since:
            yrs = y_issue - since
        when = ('%s %s' % (mon[:3], day)) if (mon and day) else ''
        meta_bits = [e(dept)] if dept else []
        if since and when:
            meta_bits.append('since %s, %d' % (e(when), since))
        elif when:
            meta_bits.append(e(when))
        badge = _years_badge(ctx, yrs) if yrs else ''
        if yrs in _MILESTONES:
            milestones.append((name.split()[0] if name else name, yrs))
        plain = ', '.join(x for x in (name, dept, ('%d year%s' % (yrs, '' if yrs == 1 else 's')) if yrs else '',
                                      ('since %s %s, %d' % (mon, day, since)) if (since and mon and day)
                                      else (('%s %s' % (mon, day)) if (mon and day) else '')) if x)
        rows.append(_person_row(ctx, a, SEP.join(meta_bits), badge, i == 0, plain))
    intro = 'Thank you for every one of them.'
    if len(milestones) == 1:
        intro += ' %s reaches %s years this month.' % (e(milestones[0][0]), _word(milestones[0][1]))
    elif milestones:
        names = [e(m[0]) for m in milestones]
        intro += ' %s and %s reach milestone years this month.' % (', '.join(names[:-1]), names[-1])
    inner = (_eyebrow_head(ctx, 'anniversaries', 'Work anniversaries', 'Another year at BriteCo', intro, tile='icon-anniversaries.gif')
             + _rows(rows) + _spacer(18) + _button(ctx, 'Celebrate them in BriteSide', ctx.link('feed')))
    return _card(ctx, 'anniversaries', inner)


def _welcome(iss):
    ctx = iss.ctx
    if not iss.welcome:
        return ''
    items = []
    for i, h in enumerate(iss.welcome):
        name, _em, dept, _c = ctx.person(h)
        role = txt(h.get('role')).strip()
        fact = ctx.linkify(e(txt(h.get('fun_fact')).strip()), inner=True)   # D78-771
        line = SEP.join(e(x) for x in (role, dept) if x)
        items.append(
            '<tr data-pt="%s"><td style="padding:%s 0 0 0;">%s width="100%%" class="k-welcome-wash" style="border-collapse:separate;border-radius:12px;background-color:%s;">'
            '<tr><td style="padding:18px 20px;">%s width="100%%"><tr><td width="56" valign="top" style="width:56px;">%s</td>'
            '<td valign="top" style="padding:0 0 0 14px;">%s%s%s</td></tr></table></td></tr></table></td></tr>'
            % (e(', '.join(x for x in (name, role, dept, ('Fun fact: ' + txt(h.get('fun_fact')).strip()) if fact else '') if x)),
               '18px' if i == 0 else '12px', TABLE, L['inner'], TABLE, _avatar(ctx, h),
               _p('ink', 'margin:0;font-size:17px;line-height:22px;font-weight:600;color:%s;' % L['ink'], e(name)),
               _p('k-welcome-washink', 'margin:2px 0 0 0;font-size:14px;line-height:20px;font-weight:600;color:%s;' % L['slate'], line) if line else '',
               _p('tx', 'margin:10px 0 0 0;font-size:15px;line-height:23px;color:%s;' % L['tx'], 'Fun fact: ' + fact) if fact else ''))
    inner = (_eyebrow_head(ctx, 'welcome', 'New faces', 'Welcome to the team', 'Say hello when you see them in BriteSide.')
             + '%s width="100%%">%s</table>' % (TABLE, ''.join(items)))
    return _card(ctx, 'welcome', inner)


def _spotlight(iss):
    ctx = iss.ctx
    if not iss.spotlights:
        return ''
    parts = []
    for k, sp in enumerate(iss.spotlights):
        name, _em, dept, _c = ctx.person(sp)
        title = txt(sp.get('title')).strip()
        blurb = ctx.linkify(e(txt(sp.get('blurb')).strip()))   # D78-771
        facts = ctx.linkify(e(txt(sp.get('fun_facts')).strip()))
        qa = []
        for pair in (sp.get('qa') if isinstance(sp.get('qa'), list) else []):
            if not isinstance(pair, dict):
                continue   # D78-762
            q, a = e(txt(pair.get('q')).strip()), ctx.linkify(e(txt(pair.get('a')).strip()))
            if q and a:
                qa.append('<tr><td class="rule" style="padding:14px 0;border-top:1px solid %s;">%s%s</td></tr>'
                          % (L['rule'], _p('k-spotlight-ink', 'margin:0;font-size:14px;line-height:20px;font-weight:600;color:%s;' % L['slate'], q),
                             _p('ink', 'margin:4px 0 0 0;font-size:17px;line-height:26px;color:%s;' % L['ink'], a)))
        role = SEP.join(e(x) for x in (title, dept) if x)
        head = (_eyebrow_head(ctx, 'spotlight', 'Employee spotlight', name) if k == 0 else
                '<h2 class="ink h2" style="margin:0;font-size:26px;line-height:32px;font-weight:600;color:%s;">%s</h2>' % (L['ink'], e(name)))
        block = (head
                 + '%s width="100%%" style="margin:22px 0 0 0;"><tr>'
                   '<td width="104" valign="top" class="stack sp-av" style="width:104px;padding:0 20px 0 0;">%s</td><td valign="top" class="stack">%s%s</td></tr></table>'
                 % (TABLE, _avatar(ctx, sp, 96, ring=ctx.c['highlight']),
                    _p('soft', 'margin:0;font-size:14px;line-height:20px;font-weight:600;color:%s;' % L['soft'], role) if role else '',
                    _p('ink', 'margin:%s 0 0 0;font-size:20px;line-height:30px;color:%s;' % ('10px' if role else '0', L['ink']), blurb) if blurb else '')
                 + ('%s width="100%%" style="margin:18px 0 0 0;">%s</table>' % (TABLE, ''.join(qa)) if qa else '')
                 + (_p('soft', 'margin:%s 0 0 0;font-size:15px;line-height:23px;color:%s;' % ('4px' if qa else '16px', L['soft']), 'Fun fact: ' + facts) if facts else ''))
        if k:
            block = '<div class="rule" style="margin:28px 0 0 0;padding:28px 0 0 0;border-top:1px solid %s;">%s</div>' % (L['rule'], block)
        parts.append(block)
    return _card(ctx, 'spotlight', ''.join(parts))


def _photos(ctx, u, title):
    raw = u.get('photos')
    photos = [s for s in (ctx.safe_url(p) for p in (raw if isinstance(raw, list) else [])) if s]   # D78-1866 / D78-1867
    n = len(photos)
    if n == 1:
        # D78-1869 / D78-1873: the editor's own crop (the builder's drag to
        # position), as the digits of a number from 0 to 100 or the centre.
        pos = u.get('photo_positions')
        pos_y = ctx.pos_y(pos[0] if isinstance(pos, list) and pos else 50)
        return ('<img src="%s" width="574" alt="%s" class="fluid" style="display:block;width:100%%;height:242px;object-fit:cover;'
                'object-position: center %s%%;border-radius:12px;margin:14px 0 0 0;border:0;">'
                % (photos[0], ('Photo: ' + title) if title else 'Update photo', pos_y))
    if n >= 2:
        cells = []
        for i, src in enumerate(photos):
            if i and i % 2 == 0:
                cells.append('</tr><tr>')
            last_odd = (i == n - 1 and i % 2 == 0)
            alt = ('Photo %d of %d: %s' % (i + 1, n, title)) if title else ('Update photo %d of %d' % (i + 1, n))   # D78-940
            cells.append('<td%s width="%s" valign="top" style="padding:0 %s 8px %s;"><img src="%s" width="283" alt="%s" '
                         'style="display:block;width:100%%;height:auto;border-radius:12px;border:0;"></td>'
                         % (' colspan="2"' if last_odd else '', '100%' if last_odd else '50%',
                            '4px' if (i % 2 == 0 and not last_odd) else '0', '4px' if i % 2 == 1 else '0', src, alt))
        return '%s width="100%%" style="margin:14px 0 0 0;"><tr>%s</tr></table>' % (TABLE, ''.join(cells))
    return ''


def _updates(iss):
    ctx = iss.ctx
    if not iss.updates:
        return ''
    items = []
    last = len(iss.updates) - 1
    for i, u in enumerate(iss.updates):
        title = e(txt(u.get('title')).strip())
        body = ctx.linkify(e(txt(u.get('body')))).replace('\n', '<br>')   # D78-771
        who = e(txt(u.get('from')).strip())   # D78-1866
        pid = txt(u.get('post_id')).strip()
        # D79-10 (templates-sw-12): every item pads the same (18px above the
        # first, 20px above the rest, 20px below) and the last closes on the
        # panel's own 30px, so two updates end like three.
        pad = '%s 0 %s 0' % ('18px' if i == 0 else '20px', '0' if i == last else '20px')
        credit = ''
        if who or pid:
            credit = _p('soft', 'margin:12px 0 0 0;font-size:14px;line-height:20px;color:%s;' % L['soft'],
                        (('From %s' % who) if who else '')
                        + (SEP if (who and pid) else '')
                        + (('<a class="accent" href="%s" target="_blank" style="color:%s;text-decoration:underline;">Read the post in BriteSide</a>'
                            % (ctx.link('post:' + pid), ctx.c['accent'])) if pid else ''))
        items.append('<tr><td class="rule" style="padding:%s;%s">%s%s%s%s%s</td></tr>'
                     % (pad, '' if i == 0 else 'border-top:1px solid %s;' % L['rule'],
                        _p('k-updates-ink', 'margin:0;font-size:13px;line-height:16px;font-weight:600;letter-spacing:1px;color:%s;' % L['slate'], '%02d' % (i + 1)),
                        ('<h3 class="ink" style="margin:6px 0 0 0;font-size:20px;line-height:27px;font-weight:600;color:%s;">%s</h3>' % (L['ink'], title)) if title else '',
                        _p('tx', 'margin:8px 0 0 0;font-size:16px;line-height:26px;color:%s;' % L['tx'], body) if body.strip() else '',
                        _photos(ctx, u, title), credit))
    inner = (_eyebrow_head(ctx, 'updates', 'Company updates', 'What is new at BriteCo')
             + '%s width="100%%">%s</table>' % (TABLE, ''.join(items)))
    return _card(ctx, 'updates', inner)


def _shoutouts(iss):
    ctx = iss.ctx
    if not iss.shoutouts:
        return ''
    items = []
    for s in iss.shoutouts:
        words = ctx.linkify(e(txt(s.get('text')).strip()), inner=True).replace('\n', '<br>')   # D78-771, D78-1866
        who = e(txt(s.get('from')).strip())
        pid = txt(s.get('post_id')).strip()
        tail = []
        if who:
            tail.append('From %s' % who)
        if pid:
            tail.append('<a class="accent" href="%s" target="_blank" style="color:%s;text-decoration:underline;">See it in BriteSide</a>'
                        % (ctx.link('post:' + pid), ctx.c['accent_inner']))
        items.append(
            '<tr><td style="padding:18px 0 0 0;">%s width="100%%" class="k-shoutouts-wash" style="border-collapse:separate;border-radius:12px;background-color:%s;">'
            '<tr><td style="padding:18px 22px;">'
            '<p class="accent" aria-hidden="true" style="margin:0;font-family:%s;font-size:44px;line-height:28px;color:%s;">&ldquo;</p>%s%s'
            '</td></tr></table></td></tr>'
            % (TABLE, L['inner'], QUOTE, ctx.c['accent'],
               _p('ink', 'margin:4px 0 0 0;font-size:17px;line-height:27px;color:%s;' % L['ink'], words),
               _p('k-shoutouts-washink', 'margin:10px 0 0 0;font-size:14px;line-height:20px;font-weight:600;color:%s;' % L['slate'],
                  SEP.join(tail)) if tail else ''))
    inner = (_eyebrow_head(ctx, 'shoutouts', 'Shout-outs', 'Credit where it is due')
             + '%s width="100%%">%s</table>' % (TABLE, ''.join(items)))
    return _card(ctx, 'shoutouts', inner)


def _game(iss):
    ctx, g = iss.ctx, iss.game
    content = ctx.basic_html(g.get('content', '')) if isinstance(g.get('content', ''), str) else ''   # D78-866
    pic = ctx.safe_url(g.get('image_url', ''))
    if not content and not pic:
        return ''
    last = e(txt(g.get('previous_answer')).strip())
    winner = e(txt(g.get('previous_winner')).strip())
    inner = _eyebrow_head(ctx, 'game', 'Brain teaser', 'Can you crack it?', tile='icon-game.gif')
    if pic:
        inner += ('<img src="%s" width="574" alt="The brain teaser puzzle" class="fluid" style="display:block;width:100%%;max-width:574px;'
                  'height:auto;border-radius:12px;margin:18px 0 0 0;border:0;">' % pic)
    if content:
        inner += _p('ink', 'margin:18px 0 0 0;font-size:19px;line-height:28px;font-weight:600;color:%s;' % L['ink'], content)
    inner += (_spacer(20) + _button(ctx, 'Email Dove your answer', 'mailto:dove@brite.co?subject=Brain%20teaser%20answer', 'primary')
              + _p('soft', 'margin:12px 0 0 0;font-size:14px;line-height:20px;color:%s;' % L['soft'], 'The winner gets 100 BriteCo Bucks.'))
    if last:
        inner += ('%s width="100%%" class="k-game-wash" style="margin:20px 0 0 0;border-collapse:separate;border-radius:12px;background-color:#E3F5F4;">'
                  '<tr><td style="padding:16px 20px;">%s%s%s</td></tr></table>'
                  % (TABLE,
                     _p('k-game-washink', 'margin:0;font-size:12px;line-height:16px;font-weight:600;letter-spacing:1.4px;text-transform:uppercase;color:#007173;',
                        'Last month&rsquo;s answer'),
                     _p('ink', 'margin:4px 0 0 0;font-size:17px;line-height:24px;font-weight:600;color:%s;' % L['ink'], last),
                     _p('tx', 'margin:4px 0 0 0;font-size:15px;line-height:22px;color:%s;' % L['tx'], '%s won 100 BriteCo Bucks.' % winner) if winner else ''))
    return _card(ctx, 'game', inner)


def _special_image(ctx, url, title):
    """D78-764: each section's image is announced with ITS OWN title. A
    Google Drive share link becomes its direct-view address."""
    u = url.strip() if isinstance(url, str) else ''
    m = (re.search(r'drive\.google\.com/file/d/([A-Za-z0-9_-]+)', u)
         or re.search(r'drive\.google\.com/(?:open|uc)\?[^#]*id=([A-Za-z0-9_-]+)', u))
    if m:
        u = 'https://drive.google.com/uc?export=view&id=%s' % m.group(1)
    src = ctx.safe_url(u)
    if not src:
        return ''
    return ('<img src="%s" width="574" alt="%s" class="fluid" style="display:block;width:100%%;max-width:574px;height:auto;'
            'border-radius:12px;margin:16px 0 0 0;border:0;">' % (src, title or 'A picture for this section'))


def _special(iss):
    """Also this month: the first section under the eyebrow, every further
    section under a rule with its own h2 (each image announced with its own
    title, D78-764)."""
    ctx = iss.ctx
    entries = []
    for x in [iss.special] + iss.special_more:
        raw_title = txt(x.get('title')).strip()
        t = e(raw_title)
        b = ctx.linkify(e(txt(x.get('body')))).replace('\n', '<br>')   # D78-771
        img = _special_image(ctx, x.get('image_url', ''), t)
        if t or b.strip() or img:
            entries.append((raw_title, b, img))
    if not entries:
        return ''
    blocks = []
    for k, (raw_title, b, img) in enumerate(entries):
        body = (_p('tx', 'margin:14px 0 0 0;font-size:16px;line-height:26px;color:%s;' % L['tx'], b) if b.strip() else '') + img
        if k == 0:
            blocks.append(_eyebrow_head(ctx, 'special', 'Also this month', raw_title or 'More from BriteCo') + body)
        else:
            head = ('<h2 class="ink h2" style="margin:0;font-size:26px;line-height:32px;font-weight:600;color:%s;">%s</h2>'
                    % (L['ink'], e(raw_title or 'More from BriteCo')))
            blocks.append('<div class="rule" style="margin:28px 0 0 0;padding:28px 0 0 0;border-top:1px solid %s;">%s%s</div>'
                          % (L['rule'], head, body))
    return _card(ctx, 'special', ''.join(blocks))


def _punchline(iss):
    if not (iss.setup and iss.punch):
        return ''
    c = iss.ctx.c
    return ('<tr><td class="gap" style="padding:16px 0 0 0;">'
            '%s width="100%%" class="band-card card-in" bgcolor="%s" style="border-collapse:separate;background-color:%s;background-image:url(%s);border-radius:20px;">'
            '<tr><td align="center" style="padding:30px 32px 34px 32px;">'
            '<img src="%s" width="48" height="48" alt="" style="display:block;margin:0 auto;width:48px;height:48px;border-radius:12px;">'
            '<p style="margin:14px 0 0 0;font-size:12px;line-height:16px;font-weight:600;letter-spacing:1.4px;text-transform:uppercase;color:%s;">The punchline</p>'
            '<p style="margin:10px 0 0 0;font-size:15px;line-height:22px;color:%s;">%s</p>'
            '<p class="punch" style="margin:8px 0 0 0;font-size:26px;line-height:34px;font-weight:600;color:%s;"><span class="gm-scr"><span class="gm-dif">%s</span></span></p>'
            '</td></tr></table></td></tr>'
            % (TABLE, c['band'], c['band'], iss.ctx.art('band-%s.png' % c['band'].lstrip('#').lower()),
               iss.ctx.art('icon-punchline.gif'), c['band_aqua'], c['band_soft'], e(iss.setup), c['band_ink'], e(iss.punch)))


def _footer(iss):
    ctx = iss.ctx
    soft = ctx.lk['foot_soft']
    nxt = iss.next_month()
    return ('<tr><td align="center" style="padding:30px 24px 8px 24px;">'
            '%s%s'
            '%s class="foot-row" style="margin:18px auto 0 auto;"><tr>'
            '<td class="stack foot-btn" align="center" style="padding:0 5px 10px 5px;">%s</td>'
            '<td class="stack foot-btn" align="center" style="padding:0 5px 10px 5px;">%s</td>'
            '</tr></table>%s</td></tr>'
            % (_p('ink', 'margin:0;font-size:20px;line-height:24px;font-weight:600;color:%s;' % L['ink'], 'BriteSide'),
               _p('soft', 'margin:8px auto 0 auto;max-width:440px;font-size:14px;line-height:21px;color:%s;' % soft,
                  'BriteSide is where BriteCo shares its news, and this issue was put together from it.'),
               TABLE,
               _button(ctx, 'Read this issue in BriteSide', ctx.link(iss.issue_hash()), filled=True),
               _button(ctx, ('Post something for %s' % nxt) if nxt else 'Post something for next month', ctx.link('compose'), filled=True),
               _p('soft', 'margin:10px 0 0 0;font-size:13px;line-height:19px;color:%s;' % soft,
                  'Sent to everyone at BriteCo, because you work here.')))


# ------------------------------------------------------------------ CSS
def _css_dark(scope):
    out = []
    for sel, decl in DARK_RULES:
        out.append('%s %s{%s}' % (scope, sel, decl))
    return ''.join(out)


def _css_og():
    ogsc = ''.join('[data-ogsc] %s{%s}' % (s, d) for s, d in DARK_RULES if d.startswith('color:'))
    ogsb = ''.join('[data-ogsb] %s{%s}' % (s, d) for s, d in DARK_RULES if d.startswith('background-color:'))
    return ogsc, ogsb


def _minify(doc):
    """Gmail clips an issue over 102 KB: drop every HTML comment except the
    Outlook conditional blocks, and the whitespace between tags."""
    doc = re.sub(r'<!--(?!\[if)(?!<!\[endif).*?-->', '', doc, flags=re.S)
    doc = re.sub(r'>\s*\n\s*<', '><', doc)
    return doc.strip() + '\n'


def _template_text(path):
    with open(path, 'r', encoding='utf-8') as fh:
        return fh.read()


def build_issue(data, base_url, template_path, template_key, roster, helpers):
    """(html, meta) for one issue.

    data: the render-email payload (read defensively); base_url: the host
    the pictures, the fonts and the doors point at; template_path: the one
    skeleton; template_key: the picker's value (a look key); roster: the
    employee list (names resolve to a department and a profile);
    helpers: the app's own linkify, safe_url, basic_html and pos_y."""
    look = TEMPLATE_LOOKS.get(template_key, 'classic')
    d = data if isinstance(data, dict) else {}
    colours = _guard_colours(d.get('template_colors'), look)
    ctx = _Ctx(base_url, look, colours, roster, helpers)
    iss = _Issue(d, ctx)
    counts = iss.counts()
    if iss.setup:
        pre = iss.setup[:100]
    elif counts:
        words = ['%s %s' % (_word(n), label) for n, label in counts[:4]]
        pre = 'BriteSide for %s: %s.' % (iss.month or 'this month',
                                           words[0] if len(words) == 1 else ', '.join(words[:-1]) + ' and ' + words[-1])
    else:
        pre = ('BriteSide for %s.' % iss.month) if iss.month else 'BriteSide for this month.'
    sections = {
        'SEC_BIRTHDAYS': _birthdays(iss), 'SEC_ANNIVERSARIES': _anniversaries(iss), 'SEC_WELCOME': _welcome(iss),
        'SEC_SPOTLIGHT': _spotlight(iss), 'SEC_UPDATES': _updates(iss), 'SEC_SHOUTOUTS': _shoutouts(iss),
        'SEC_GAME': _game(iss), 'SEC_SPECIAL': _special(iss),
    }
    ogsc, ogsb = _css_og()
    edge_dark = ctx.lk['edge_dark']
    tokens = {
        'MONTH': e(iss.month), 'YEAR': e(iss.year), 'PREHEADER': e(pre),
        'LABEL': e(('BriteSide, %s %s' % (iss.month, iss.year)).strip().rstrip(',')),
        'CANVAS': ctx.lk['canvas'], 'CANVAS_DARK': D['canvas'], 'FONT_URL': e(ctx.base + '/static/fonts/'),
        'ACCENT': colours['accent'], 'ACCENT_DARK': colours['accent_dark'], 'HIGHLIGHT': colours['highlight'],
        'BAND': colours['band'], 'BAND_INK': colours['band_ink'],
        'DARK_MEDIA': _css_dark(':root:not(.bs-light)'), 'DARK_APP': _css_dark('html.bs-dark'),
        'DARK_OGSC': ogsc, 'DARK_OGSB': ogsb,
        # Playful's dashed card edge darkens with the page (its look only).
        'EDGE_DARK': ('.card{border-color:%s !important}' % edge_dark) if edge_dark else '',
        'MASTHEAD': _masthead(iss), 'OPENER': _opener(iss), 'MEDIA_SECTION': _media(iss),
        'PUNCHLINE': _punchline(iss), 'FOOTER': _footer(iss),
    }
    tokens.update(sections)
    if edge_dark:
        tokens['EDGE_DARK_MEDIA'] = ':root:not(.bs-light) ' + tokens['EDGE_DARK']
        tokens['EDGE_DARK_APP'] = 'html.bs-dark ' + tokens['EDGE_DARK']
    else:
        tokens['EDGE_DARK_MEDIA'] = tokens['EDGE_DARK_APP'] = ''
    # ONE pass: a value holding a literal {{TOKEN}} (an update that mentions
    # {{MONTH}}) is never itself expanded. Unknown placeholders stay.
    doc = re.sub(r'\{\{(\w+)\}\}', lambda m: tokens.get(m.group(1), m.group(0)), _template_text(template_path))
    doc = _minify(doc)
    meta = {
        'month': d.get('month') or iss.month, 'year': d.get('year') or iss.year,
        'look': look,
        # D78-949: meta reports what the markup carries, read from the same
        # lists that decide each section.
        'birthday_count': len(iss.birthdays),
        'update_count': len(iss.updates),
        'has_spotlight': bool(sections['SEC_SPOTLIGHT']),
        'has_special_section': bool(sections['SEC_SPECIAL']),
        'bytes': len(doc.encode('utf-8')),
    }
    return doc, meta


# ------------------------------------------------------------------ the archive
# D79-10 (the newsletter spec 4.9): the Newsletters page shows every sent issue
# as a cover, and a cover says what the issue held and wears its look.
_WORDS_TENS = ('', '', 'twenty', 'thirty', 'forty', 'fifty', 'sixty', 'seventy', 'eighty', 'ninety')


def _count_words(n):
    """A count spelled out (a sentence never starts on a digit): 'three',
    'twenty-one'; digits from a hundred up."""
    if n < len(_NUM):
        return _NUM[n]
    if n < 100:
        return _WORDS_TENS[n // 10] + ('-' + _NUM[n % 10] if n % 10 else '')
    return str(n)


def _archive_payload(issue):
    """A stored issue as the render payload that made it: the payload a send
    keeps beside the draft (D78-094), or, for an issue archived before that
    was kept, its draft fields read under the names the builder's payload
    gives them (a switched-off section counts nothing)."""
    issue = issue if isinstance(issue, dict) else {}
    p = issue.get('payload')
    if isinstance(p, dict):
        return p
    d = issue

    def on(key, default):
        v = d.get(key)
        return v if isinstance(v, bool) else default
    sps = []
    for s in (d.get('spotlights') if isinstance(d.get('spotlights'), list) else [d.get('spotlight')]):
        if isinstance(s, dict):
            emp = s.get('employee') if isinstance(s.get('employee'), dict) else {}
            name = txt(s.get('name')).strip() or txt(emp.get('name')).strip()
            if name:
                sps.append({'name': name})
    g = d.get('game') if isinstance(d.get('game'), dict) else {}
    game = {}
    if g.get('enabled') and (g.get('data') or g.get('imageUrl') or g.get('content') or g.get('image_url')):
        game = {'content': 'x'}
    sp = d.get('specialSection') if isinstance(d.get('specialSection'), dict) else {}
    special = sp if sp.get('enabled') else {}
    return {
        'month': d.get('month'), 'year': d.get('year'), 'joke': d.get('joke'),
        'birthdays': d.get('birthdays'),
        'anniversaries': d.get('anniversaries'), 'anniversaries_enabled': on('anniversariesEnabled', True),
        'welcome_hires': d.get('welcomeHires'), 'welcome_enabled': on('welcomeEnabled', False),
        'spotlights': sps,
        'updates': d.get('updates'), 'updates_enabled': on('updatesEnabled', True),
        'shoutouts': d.get('shoutouts'), 'shoutouts_enabled': on('shoutoutsEnabled', True),
        'game': game,
        'special_section': special,
        # specialSections holds the first section too (the payload's own shape)
        'special_sections': [x for x in (d.get('specialSections') if isinstance(d.get('specialSections'), list) else []) if isinstance(x, dict)] if special else [],
        'template': d.get('template'), 'template_colors': d.get('template_colors'),
    }


def archive_inside(issue):
    """What one sent issue held, as the cover's sentence: 'Three birthdays,
    three work anniversaries, a new teammate, a spotlight, three updates, a
    shout-out and a brain teaser.' Counted from the same lists that decide
    each section (so it never names a section the issue did not carry, D34);
    '' when it held none of them."""
    iss = _Issue(_archive_payload(issue), None)   # the lists only: no block is drawn, so no context is needed
    g = iss.game
    has_game = bool(txt(g.get('content')).strip() or txt(g.get('image_url')).strip())
    specials = [x for x in [iss.special] + iss.special_more
                if txt(x.get('title')).strip() or txt(x.get('body')).strip() or txt(x.get('image_url')).strip()]
    parts = []
    for n, one, many in ((len(iss.birthdays), 'a birthday', 'birthdays'),
                         (len(iss.anniversaries), 'a work anniversary', 'work anniversaries'),
                         (len(iss.welcome), 'a new teammate', 'new teammates'),
                         (len(iss.spotlights), 'a spotlight', 'spotlights'),
                         (len(iss.updates), 'an update', 'updates'),
                         (len(iss.shoutouts), 'a shout-out', 'shout-outs'),
                         (1 if has_game else 0, 'a brain teaser', 'brain teasers'),
                         (len(specials), 'a special section', 'special sections')):
        if n:
            parts.append(one if n == 1 else '%s %s' % (_count_words(n), many))
    if not parts:
        return ''
    line = parts[0] if len(parts) == 1 else ', '.join(parts[:-1]) + ' and ' + parts[-1]
    return line[0].upper() + line[1:] + '.'


def archive_cover(issue):
    """How a sent issue's cover is dressed: its look (the picker's stored
    value and the look it names), the band it went out with (an editor's
    Header, guarded exactly as the issue guarded it) with the band's ink, the
    colour of the word's "side" and the subtitle colour that read on it, the
    house for that band (an address on this host, D78-2832), and the sentence of what it
    held (stored at publish; an older issue's is counted now)."""
    issue = issue if isinstance(issue, dict) else {}
    p = _archive_payload(issue)
    key = issue.get('template') if isinstance(issue.get('template'), str) else p.get('template')
    key = key if key in TEMPLATE_LOOKS else 'briteside-email.html'
    look = TEMPLATE_LOOKS[key]
    tc = issue.get('template_colors') if isinstance(issue.get('template_colors'), dict) else p.get('template_colors')
    c = _guard_colours(tc, look)
    art = '/static/email/' + house_file(c['band'])
    inside = issue.get('inside')
    if not isinstance(inside, str):
        inside = archive_inside(issue)
    return {'template': key, 'look': look, 'header': c['band'], 'band_ink': c['band_ink'], 'side': c['word_side'],
            'subtitle': c['subtitle'], 'art': art, 'inside': inside}


# ------------------------------------------------------------- the reading room
# READROOM: the parts of a stored issue's HTML the reading pass reads, in order: a comment (an Outlook conditional one
# included) or a style or script block, each kept whole exactly as stored, or one tag: whether it ends an element, its
# name and its attributes as written (a quoted value may hold a '>', as the browser reads it). NL-SENDPASS, since every
# send and every filed issue is read here: the attributes are taken once, as a whole (a lookahead, then its own text
# again: Python 3.9 has no atomic group), never tried again shorter, so a tag that never ends costs a fraction of it.
_SHOWN_ATTRS = r'(?=(?P<attrs>(?:[^>"\']+|"[^"]*"|\'[^\']*\')*))(?P=attrs)'
_SHOWN_PART = re.compile(r'<!--.*?(?:-->|\Z)|<(style|script)\b[^>]*>.*?(?:</\1\s*>|\Z)'
                         r'|<(/?)([a-zA-Z][a-zA-Z0-9:-]*)' + _SHOWN_ATTRS + '>', re.S | re.I)
_SHOWN_ATTR = re.compile(r'''([^\s"'>/=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?''')
# a button as _button writes it: a table of one cell (btn-p, btn-s) holding one link and nothing but its label
_SHOWN_BUTTON = re.compile(r'<table\b[^>]*>\s*<tr\b[^>]*>\s*<td\b[^>]*\bclass="btn-[^"]*"[^>]*>\s*<a\b' + _SHOWN_ATTRS
                           + r'>[^<]*</a\s*>\s*</td\s*>\s*</tr\s*>\s*</table\s*>', re.I)
# a link that is nothing but words, and a line that is nothing but words
_SHOWN_WORDS_LINK = re.compile(r'<a\b' + _SHOWN_ATTRS + r'>([^<]*)</a\s*>', re.I)
_SHOWN_WORDS_LINE = re.compile(r'<p\b[^>]*>([^<]*)</p\s*>', re.I)
# what a browser drops around an address: the control characters and the space
_SHOWN_AROUND = ''.join(map(chr, range(33)))
# the end of a picture's own frame (a div or a link that held the picture and nothing else), and the end of a link
_SHOWN_FRAME_END = re.compile(r'\s*</(div|a)\s*>', re.I)
_SHOWN_LINK_END = re.compile(r'\s*</a\s*>', re.I)
# the room _spacer keeps between two blocks of a card: the one over a button that goes, or under a picture that goes,
# goes with it
_SHOWN_SPACER = r'<div style="height:\d+px;line-height:\d+px;font-size:1px;">&nbsp;</div\s*>'
_SHOWN_SPACER_NEXT = re.compile(r'\s*' + _SHOWN_SPACER, re.I)
_SHOWN_SPACER_LAST = re.compile(_SHOWN_SPACER + r'\s*\Z', re.I)
# a media block left with nothing in it once its one picture went, in each shape BriteSide wrote one: _card's (the
# media card has no data-sec) since D79-10, and before it app.py's media wrap, its D78-950 shape and its day-zero
# one. BriteSide never sent such a block empty, so only the reading pass ever finds one.
_SHOWN_EMPTY_BLOCK = re.compile(
    r'<tr><td class="gap"[^>]*>' + re.escape(TABLE) + r'[^>]*\bclass="card card-in"[^>]*>'
    r'<tr><td class="pad"[^>]*>\s*</td></tr></table></td></tr>'
    r'|<tr style="display: table-row;"><td>' + re.escape(TABLE) + r' width="100%"><tr><td style="padding: 8px 40px 0 40px;" '
    r'class="mobile-padding">' + re.escape(TABLE) + r' width="100%"><tr><td style="height:2px;[^"]*">&nbsp;</td></tr></table>'
    r'</td></tr><tr><td style="padding: 28px 40px 28px 40px;" class="mobile-padding">\s*</td></tr></table></td></tr>'
    r'|<tr style="display: table-row;"><td style="padding: 8px 40px 16px 40px;" class="mobile-padding">' + re.escape(TABLE)
    + r' width="100%" style="margin:0 0 20px 0;"><tr><td style="height:2px;[^"]*">&nbsp;</td></tr></table>'
    + re.escape(TABLE) + r' width="100%"><tr><td>\s*</td></tr></table></td></tr>')


def _shown_attrs(raw):
    """A tag's attributes as the browser reads them: the first of each name (in small letters), its value with its
    character references read."""
    out = {}
    for m in _SHOWN_ATTR.finditer(raw or ''):
        k = m.group(1).lower()
        if k not in out:
            v = m.group(2) if m.group(2) is not None else m.group(3) if m.group(3) is not None else m.group(4)
            out[k] = _html.unescape(v or '')
    return out


def _shown_opens(addr):
    """NL-SENDPASS: an address as it opens. A browser and a mail client drop a tab or a line break inside it and the
    spaces and control characters around it, read a backslash before its ? or # as a slash, and take whatever slashes
    follow http: or https: for two, so https:///brite.co/blog and https://brite.co\\blog (a slip of the keyboard the
    issue links as typed) both open brite.co. An address with nothing of that comes back as it was written."""
    a = re.sub(r'[\t\n\r]', '', addr).strip(_SHOWN_AROUND)
    m = re.search(r'[?#]', a)
    k = m.start() if m else len(a)
    head = a[:k].replace('\\', '/')
    m = re.match(r'(?:(https?):/*|//+)', head, re.I)
    return '%s://%s%s' % (m.group(1) or 'https', head[m.end():], a[k:]) if m else addr


def _door_words(words):
    """True for a label that only points on to its link: 'Read more &rarr;', 'Watch on YouTube &rarr;' (the arrow
    every card of an issue sent before D79-10 ends on)."""
    return _html.unescape(words or '').strip().endswith('→')


def _drop_tail(out, rx):
    """Take off the end of the parts written so far whatever rx finds there (a spacer and the blank space after it)."""
    tail = ''.join(out[-6:])
    m = rx.search(tail)
    if not m:
        return
    k = len(tail) - m.start()
    while k > 0 and out:
        last = out.pop()
        if len(last) > k:
            out.append(last[:len(last) - k])
            break
        k -= len(last)


def shown_issue(html_text, own):
    """READROOM (Required 2026-11-15: BriteSide never opens, stores or links to
    brite.co or BriteCo's own accounts): a sent issue's stored HTML as BriteSide shows it (app.py load_published: the
    reading room's viewer and the builder's look at a sent issue), so an issue sent before nlaccounts1 neither links to
    nor loads such an address, while the stored file is never rewritten. `own` is the app's judge of one address
    (app.py own_link_refusal, which reads backend/featured_sync.py's one list: BriteSide's own host and BriteCo's own
    tools are never refused): '' for an address BriteSide may link or load.

    - A link to an address `own` refuses loses its two tags and keeps what it held: words stay as plain words (as a
      new issue writes such an address), the masthead's BriteCo mark stays the picture it was.
    - A door's own label goes with its door (Required 2026-11-11: nothing that looks pressable does nothing): a
      button _button wrote whose link is refused (with the spacer over it), a refused link that is only an arrowed
      label, and inside a refused link a line that only named it ('Read more &rarr;', the last line of each card of an
      issue sent before D79-10).
    - A picture at an address `own` refuses is never loaded: its tag goes, as a new issue leaves such a picture out;
      with it a div or a link that framed that picture and nothing else, or a refused link that held nothing else,
      the spacer under it, and a media block it leaves with nothing in it (_SHOWN_EMPTY_BLOCK).

    Every other part is the stored text exactly, comments, styles and scripts included. Pictures are the img tags of
    every issue BriteSide has written (a style's url() names only BriteSide's own art). Returns (html, n): n the links
    and pictures it changed, and with n 0 the very string it was given.

    NL-SENDPASS: the same pass reads an issue's HTML on its other ways out (app.py _issue_pass): the send, the test to
    oneself and its plain part included, and the copy publish-draft files, so none ever carries such a link."""
    if not isinstance(html_text, str) or '<' not in html_text:
        return html_text, 0
    said = {}

    def refused(addr):
        a = (addr or '').strip()
        if not a:
            return False
        if a not in said:
            try:
                said[a] = bool(own(a)) or bool(own(_shown_opens(a)))   # NL-SENDPASS: as written and as it opens
            except Exception:   # the judge never raises; an address it cannot read is never BriteCo's
                said[a] = False
        return said[a]

    out, pos, n, end = [], 0, 0, len(html_text)
    cut = None       # inside a refused link: where its words start in out (its end tag is left out too)
    frame = None     # (index in out, name) of a kept div or link start tag nothing has followed but blank space
    while pos < end:
        m = _SHOWN_PART.search(html_text, pos)
        if not m:
            out.append(html_text[pos:])
            break
        gap = html_text[pos:m.start()]
        out.append(gap)
        if gap.strip():
            frame = None
        pos = m.end()
        name = (m.group(3) or '').lower()
        if not name:                                   # a comment, a style or a script block
            out.append(m.group(0))
            frame = None
            continue
        if m.group(2):                                 # an end tag
            if name == 'a':
                if cut is None:
                    out.append(m.group(0))
                cut = None
            else:
                out.append(m.group(0))
            frame = None
            continue
        if name == 'table':
            b = _SHOWN_BUTTON.match(html_text, m.start())
            if b and refused(_shown_attrs(b.group(1)).get('href')):
                _drop_tail(out, _SHOWN_SPACER_LAST)
                pos, n, frame = b.end(), n + 1, None
                if cut is not None:
                    cut = min(cut, len(out))
                continue
        elif name == 'a':
            # a new link ends an open one, as the browser reads it
            if refused(_shown_attrs(m.group(4)).get('href')):
                w = _SHOWN_WORDS_LINK.match(html_text, m.start())
                n, frame = n + 1, None
                if w and _door_words(w.group(2)):
                    pos, cut = w.end(), None
                else:
                    cut = len(out)
                continue
            cut = None
        elif name == 'img':
            if refused(_shown_attrs(m.group(4)).get('src')):
                n += 1
                gone = False
                f = _SHOWN_FRAME_END.match(html_text, pos) if frame else None
                if f and f.group(1).lower() == frame[1]:
                    out[frame[0]] = ''
                    pos, gone = f.end(), True
                elif cut is not None and not ''.join(out[cut:]).strip():
                    f = _SHOWN_LINK_END.match(html_text, pos)
                    if f:                              # a refused link that held this picture and nothing else
                        pos, cut, gone = f.end(), None, True
                if gone:
                    s = _SHOWN_SPACER_NEXT.match(html_text, pos)
                    if s:
                        pos = s.end()
                frame = None
                continue
        elif name == 'p' and cut is not None:
            w = _SHOWN_WORDS_LINE.match(html_text, m.start())
            if w and _door_words(w.group(1)):
                pos, frame = w.end(), None
                continue
        out.append(m.group(0))
        frame = (len(out) - 1, name) if name in ('div', 'a') else None
    if not n:
        return html_text, 0
    return _SHOWN_EMPTY_BLOCK.sub('', ''.join(out)), n


# ------------------------------------------------------------------ plain text
class _Plain(HTMLParser):
    """The issue as plain text, in its sent order: headings in capitals,
    each person row as one line (its data-pt), links as `words (url)`,
    decorative and hidden content left out."""
    BLOCK = {'p', 'div', 'h1', 'h2', 'h3', 'tr', 'br', 'table'}
    SKIP = {'style', 'title', 'head', 'script'}

    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.out = []
        self.skip = []        # [tag, depth] while inside something left out
        self.heading = None
        self.buf = []
        self.href = None
        self.link_text = []

    def _flush(self):
        line = re.sub(r'[ \t ‌͏]+', ' ', ''.join(self.buf)).strip()
        self.buf = []
        if line:
            self.out.append(line.upper() if self.heading else line)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.skip:
            if tag == self.skip[-1][0]:
                self.skip[-1][1] += 1
            return
        style = (a.get('style') or '').replace(' ', '').lower()
        if tag in self.SKIP or a.get('aria-hidden') == 'true' or 'display:none' in style:
            self.skip.append([tag, 1])
            return
        if a.get('data-pt') is not None:
            self._flush()
            if a.get('data-pt'):
                self.out.append(a.get('data-pt'))
            self.skip.append([tag, 1])
            return
        if tag in self.BLOCK:
            self._flush()
        cls = (a.get('class') or '').split()
        if 'card' in cls and tag == 'table' or 'band-card' in cls or (tag == 'td' and 'rule' in cls):
            self.out.append('')
        if tag in ('h1', 'h2', 'h3'):
            self.heading = tag
        if tag == 'img' and self.heading and a.get('alt'):
            self.buf.append(a.get('alt'))   # D78-2832: the masthead's title is a picture; its heading still reads
        if tag == 'a':
            self.href = a.get('href') or ''
            self.link_text = []

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip[-1][0]:
                self.skip[-1][1] -= 1
                if not self.skip[-1][1]:
                    self.skip.pop()
            return
        if tag == 'a' and self.href is not None:
            words = ''.join(self.link_text).strip()
            if words and self.href and self.href != words:
                self.buf.append(' (%s)' % self.href)
            self.href = None
        if tag in self.BLOCK:
            self._flush()
        if tag in ('h1', 'h2', 'h3'):
            self.heading = None

    def handle_startendtag(self, tag, attrs):
        if tag == 'br' and not self.skip:
            self._flush()

    def handle_data(self, data):
        if self.skip:
            return
        self.buf.append(data)
        if self.href is not None:
            self.link_text.append(data)


def issue_plaintext(html):
    """The plain-text part of a send, read from the sent HTML (D79-10), so
    the issue reads in a text-only client and scores better with spam
    filters. Empty for anything that is not text."""
    if not isinstance(html, str) or not html.strip():
        return ''
    p = _Plain()
    try:
        p.feed(html)
        p.close()
        p._flush()
    except Exception:
        return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', html)).strip()
    lines, prev = [], None
    for line in p.out:
        if line == '' and prev == '':
            continue
        lines.append(line)
        prev = line
    return '\n'.join(lines).strip() + '\n'
