"""Brite the gem, v4: BriteCo's mascot as a set of animated SVG stickers.

Design notes (this is the craft spec, keep it when editing):
- Brilliant-cut diamond body: table + star facets + bezel facets on the crown,
  a girdle, pavilion facets below; each facet family has its own light value
  so the gem reads as a solid with depth, not a flat pentagon. A soft rim light
  on the outline, a travelling specular glint (clipped to the gem), a
  dispersion "fire" sparkle, and a blurred ground shadow that breathes with
  the body.
- Face: white sclera, navy iris with a gradient, two catchlights, lids that
  blink with easing, independent brows and a mouth per emotion, blurred cheeks.
- Limbs: tapered gradient arms that rotate from the shoulder with spline
  easing (anticipation, overshoot, settle), mitten hands with a thumb, legs
  with shoes that react to bounces.
- Motion rules: every animation is spline-eased (no linear robot motion),
  bounces squash and stretch, each pose has a primary action, a secondary
  motion and a particle or prop layer, and idle breathing runs under all of
  them. Pure SMIL: plays wherever the SVG is shown, no script.
"""

# The pose list lives in backend/feed.py (MASCOT_POSES) - one source only.

# Brand palette used by the gem
TEAL_LIGHT = '#B9F7F0'
TEAL = '#31D7CA'
TEAL_MID = '#18B8AE'
TEAL_DEEP = '#0A8C86'
TEAL_DARK = '#045E5B'
NAVY = '#272D3F'
INK = '#0A2A2A'
ORANGE = '#FC883A'
GOLD = '#FFC94D'
ROSE = '#E85A7A'
SKY = '#6CC6F0'

EASE_OUT = '0.22 1 0.36 1'
EASE_IN_OUT = '0.45 0 0.55 1'
EASE_IN = '0.5 0 0.75 0'
OVERSHOOT = '0.34 1.56 0.64 1'


def _at(kind, values, dur, key=None, spl=None, begin='0s', rep='indefinite'):
    s = (f'<animateTransform attributeName="transform" type="{kind}" additive="sum" '
         f'values="{values}" dur="{dur}s" begin="{begin}" repeatCount="{rep}"')
    if key:
        s += f' keyTimes="{key}"'
    if spl:
        s += f' calcMode="spline" keySplines="{spl}"'
    return s + '/>'


def _an(attr, values, dur, key=None, spl=None, begin='0s', rep='indefinite'):
    s = f'<animate attributeName="{attr}" values="{values}" dur="{dur}s" begin="{begin}" repeatCount="{rep}"'
    if key:
        s += f' keyTimes="{key}"'
    if spl:
        s += f' calcMode="spline" keySplines="{spl}"'
    return s + '/>'


def _pivot(cx, cy, inner, *anims):
    """Apply animations around a pivot point (all additive on one group)."""
    return (f'<g transform="translate({cx} {cy})"><g>{"".join(anims)}'
            f'<g transform="translate({-cx} {-cy})">{inner}</g></g></g>')


# ---------------------------------------------------------------- parts ----

DEFS = (
    '<defs>'
    f'<linearGradient id="gCrown" x1="0" y1="0" x2="0.3" y2="1">'
    f'<stop offset="0" stop-color="{TEAL_LIGHT}"/><stop offset="0.55" stop-color="{TEAL}"/><stop offset="1" stop-color="{TEAL_MID}"/></linearGradient>'
    f'<linearGradient id="gPav" x1="0" y1="0" x2="0.2" y2="1">'
    f'<stop offset="0" stop-color="{TEAL_MID}"/><stop offset="0.6" stop-color="{TEAL_DEEP}"/><stop offset="1" stop-color="{TEAL_DARK}"/></linearGradient>'
    f'<linearGradient id="gArm" x1="0" y1="0" x2="1" y2="1">'
    f'<stop offset="0" stop-color="{TEAL_DEEP}"/><stop offset="1" stop-color="{TEAL_DARK}"/></linearGradient>'
    f'<linearGradient id="gHand" x1="0" y1="0" x2="0" y2="1">'
    f'<stop offset="0" stop-color="{TEAL_LIGHT}"/><stop offset="1" stop-color="{TEAL}"/></linearGradient>'
    f'<radialGradient id="gIris" cx="0.4" cy="0.35" r="0.7">'
    f'<stop offset="0" stop-color="#2B6F6C"/><stop offset="0.7" stop-color="#0F3F3E"/><stop offset="1" stop-color="{INK}"/></radialGradient>'
    f'<linearGradient id="gFire" x1="0" y1="0" x2="1" y2="1">'
    f'<stop offset="0" stop-color="#FF7AA8"/><stop offset="0.5" stop-color="{GOLD}"/><stop offset="1" stop-color="{SKY}"/></linearGradient>'
    '<filter id="fBlur" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="1.6"/></filter>'
    '<filter id="fShadow" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="2.2"/></filter>'
    '<filter id="fGlow" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="2.8"/></filter>'
    '<clipPath id="cGem"><path d="M36 18 L84 18 L102 50 L60 98 L18 50 Z"/></clipPath>'
    '</defs>'
)

GEM = (
    # body: crown and pavilion as two solids with their own light
    '<path d="M36 18 L84 18 L102 50 L18 50 Z" fill="url(#gCrown)"/>'
    '<path d="M18 50 L102 50 L60 98 Z" fill="url(#gPav)"/>'
    # crown facets: table (lightest), star facets, bezel facets
    '<path d="M44 18 L76 18 L80 36 L40 36 Z" fill="#ffffff" opacity="0.42"/>'
    '<path d="M36 18 L44 18 L40 36 L28 50 L18 50 Z" fill="#ffffff" opacity="0.10"/>'
    '<path d="M84 18 L76 18 L80 36 L92 50 L102 50 Z" fill="#000000" opacity="0.07"/>'
    '<path d="M40 36 L80 36 L92 50 L28 50 Z" fill="#ffffff" opacity="0.16"/>'
    '<path d="M40 36 L60 36 L44 50 L28 50 Z" fill="#ffffff" opacity="0.12"/>'
    '<path d="M60 36 L80 36 L92 50 L76 50 Z" fill="#000000" opacity="0.06"/>'
    # pavilion facets: alternate light and dark wedges toward the culet
    '<path d="M18 50 L34 50 L60 98 Z" fill="#ffffff" opacity="0.14"/>'
    '<path d="M34 50 L48 50 L60 98 Z" fill="#000000" opacity="0.10"/>'
    '<path d="M48 50 L72 50 L60 98 Z" fill="#ffffff" opacity="0.08"/>'
    '<path d="M72 50 L86 50 L60 98 Z" fill="#000000" opacity="0.16"/>'
    '<path d="M86 50 L102 50 L60 98 Z" fill="#000000" opacity="0.24"/>'
    # facet edges, fine and bright
    '<path d="M18 50 L102 50 M40 36 L80 36 M44 18 L40 36 L28 50 M76 18 L80 36 L92 50 M60 36 L44 50 M60 36 L76 50 '
    'M34 50 L60 98 M48 50 L60 98 M72 50 L60 98 M86 50 L60 98" stroke="#ffffff" stroke-width="1" opacity="0.55" fill="none" stroke-linejoin="round"/>'
    # rim light and outline
    f'<path d="M36 18 L84 18 L102 50 L60 98 L18 50 Z" fill="none" stroke="{TEAL_DEEP}" stroke-width="2.4" stroke-linejoin="round"/>'
    '<path d="M38 20 L82 20" stroke="#ffffff" stroke-width="1.6" opacity="0.7" stroke-linecap="round"/>'
    '<path d="M21 50 L58 93" stroke="#ffffff" stroke-width="1.2" opacity="0.25" stroke-linecap="round"/>'
    # specular: soft bloom on the table, plus a glint that travels across the gem
    '<ellipse cx="52" cy="27" rx="11" ry="4.5" fill="#ffffff" opacity="0.5" filter="url(#fBlur)"/>'
    '<g clip-path="url(#cGem)"><g transform="rotate(-28 60 58)"><rect x="-30" y="10" width="14" height="110" fill="#ffffff" opacity="0.38">'
    + _at('translate', '-70 0;150 0', 5.2, key='0;1', spl=EASE_IN_OUT) +
    '</rect><rect x="-12" y="10" width="5" height="110" fill="#ffffff" opacity="0.55">'
    + _at('translate', '-70 0;150 0', 5.2, key='0;1', spl=EASE_IN_OUT) +
    '</rect></g></g>'
    # dispersion "fire": a tiny rainbow sparkle that blooms at a facet junction
    '<g transform="translate(80 36)"><g>'
    + _at('scale', '0;1.3;0', 4.4, key='0;0.5;1', spl=f'{OVERSHOOT};{EASE_IN}', begin='1.1s') +
    '<path d="M0 -7 L1.8 -1.8 L7 0 L1.8 1.8 L0 7 L-1.8 1.8 L-7 0 L-1.8 -1.8 Z" fill="url(#gFire)"/></g></g>'
    # the brand spark, orbiting the crown point with a lazy pulse
    f'<g transform="translate(106 14)"><g>'
    + _at('scale', '0.85;1.2;0.85', 2.6, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}') +
    _at('rotate', '0;18;0', 2.6, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}') +
    f'<path d="M0 -7 l1.8 4.3 4.3 1.8 -4.3 1.8 -1.8 4.3 -1.8 -4.3 -4.3 -1.8 4.3 -1.8 Z" fill="{ORANGE}"/></g></g>'
)


def _eye(cx, cy, look_x=0.0, look_y=0.0, open_=1.0, blink=True, size=1.0):
    """Sclera, iris with gradient, pupil, two catchlights, eased blink."""
    r_s = 5.2 * size
    blink_anim = ''
    if blink:
        blink_anim = _at('scale', '1 1;1 1;1 0.08;1 1;1 1', 4.6, key='0;0.86;0.9;0.94;1',
                         spl=f'{EASE_IN_OUT};{EASE_IN};{EASE_OUT};{EASE_IN_OUT}')
    return (f'<g transform="translate({cx} {cy})"><g>{blink_anim}'
            f'<g transform="scale(1 {open_})">'
            f'<ellipse cx="0" cy="0" rx="{r_s}" ry="{r_s * 1.08}" fill="#ffffff"/>'
            f'<ellipse cx="0" cy="0" rx="{r_s}" ry="{r_s * 1.08}" fill="none" stroke="{TEAL_DARK}" stroke-width="0.9" opacity="0.55"/>'
            f'<g transform="translate({look_x} {look_y})">'
            f'<circle cx="0" cy="0.4" r="{3.4 * size}" fill="url(#gIris)"/>'
            f'<circle cx="0" cy="0.5" r="{1.7 * size}" fill="{INK}"/>'
            f'<circle cx="{-1.2 * size}" cy="{-1.2 * size}" r="{1.15 * size}" fill="#ffffff"/>'
            f'<circle cx="{1.3 * size}" cy="{1.4 * size}" r="{0.55 * size}" fill="#ffffff" opacity="0.9"/>'
            '</g></g></g></g>')


def _brow(x, y, tilt=0, arch=-3, width=9):
    return (f'<path d="M{x - width / 2} {y} q{width / 2} {arch} {width} 0" stroke="{INK}" stroke-width="2.2" '
            f'fill="none" stroke-linecap="round" transform="rotate({tilt} {x} {y})"/>')


def _cheeks(opacity=0.5):
    return (f'<circle cx="44" cy="64" r="4" fill="{ORANGE}" opacity="{opacity}" filter="url(#fBlur)"/>'
            f'<circle cx="76" cy="64" r="4" fill="{ORANGE}" opacity="{opacity}" filter="url(#fBlur)"/>')


MOUTHS = {
    'smile': f'<path d="M51 66 q9 8 18 0" stroke="{INK}" stroke-width="2.8" fill="none" stroke-linecap="round"/>',
    'grin': (f'<path d="M49 64 q11 14 22 0 Z" fill="{INK}"/>'
             f'<path d="M50.5 64.5 h19 q-1 3 -3 4.2 h-13 q-2 -1.2 -3 -4.2 Z" fill="#ffffff"/>'
             f'<path d="M54 71 q6 4.5 12 0 q-1 3.4 -6 3.8 q-5 -0.4 -6 -3.8 Z" fill="{ROSE}"/>'),
    'laugh': (f'<path d="M48 63 q12 18 24 0 Z" fill="{INK}"><animate attributeName="d" values="M48 63 q12 18 24 0 Z;M48 63 q12 15 24 0 Z;M48 63 q12 18 24 0 Z" dur="0.46s" repeatCount="indefinite"/></path>'
              f'<path d="M50 63.5 h20 q-1.5 3 -4 4 h-12 q-2.5 -1 -4 -4 Z" fill="#ffffff"/>'
              f'<path d="M53 72 q7 5 14 0 q-1.5 4 -7 4.4 q-5.5 -0.4 -7 -4.4 Z" fill="{ROSE}"/>'),
    'o': (f'<ellipse cx="60" cy="68" rx="4.6" ry="5.8" fill="{INK}">'
          + _an('ry', '5.8;7.2;5.8', 0.9, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}') +
          f'</ellipse><ellipse cx="60" cy="70.5" rx="2.4" ry="1.6" fill="{ROSE}"/>'),
    'frown': f'<path d="M52 70 q8 -7 16 0" stroke="{INK}" stroke-width="2.8" fill="none" stroke-linecap="round"/>',
    'flat': f'<path d="M54 67.5 h12" stroke="{INK}" stroke-width="2.6" fill="none" stroke-linecap="round"/>',
    'smirk': f'<path d="M52 67 q10 6 17 -2" stroke="{INK}" stroke-width="2.8" fill="none" stroke-linecap="round"/>',
    'sleep': (f'<ellipse cx="60" cy="68" rx="2.4" ry="2.6" fill="{INK}">'
              + _an('ry', '2;3.6;2', 3.0, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}') + '</ellipse>'),
    'soft': f'<path d="M53 66.5 q7 5 14 0" stroke="{INK}" stroke-width="2.6" fill="none" stroke-linecap="round"/>',
}


def _joy_eyes():
    return (f'<path d="M46 58 q5 -6.5 10 0" stroke="{INK}" stroke-width="3" fill="none" stroke-linecap="round"/>'
            f'<path d="M64 58 q5 -6.5 10 0" stroke="{INK}" stroke-width="3" fill="none" stroke-linecap="round"/>')


FACES = {
    'smile': _eye(51, 57) + _eye(69, 57) + _brow(51, 48, 0, -2.5) + _brow(69, 48, 0, -2.5) + MOUTHS['smile'] + _cheeks(),
    'joy': _joy_eyes() + _brow(51, 47, -6, -3) + _brow(69, 47, 6, -3) + MOUTHS['grin'] + _cheeks(0.6),
    'laugh': _joy_eyes() + _brow(51, 46, -8, -3.5) + _brow(69, 46, 8, -3.5) + MOUTHS['laugh'] + _cheeks(0.65),
    'love': (f'<g transform="translate(51 56)"><g>' + _at('scale', '1;1.22;1', 0.9, key='0;0.5;1', spl=f'{OVERSHOOT};{EASE_IN}') +
             f'<path d="M-5 -1 a3.2 3.2 0 0 1 5 -1 a3.2 3.2 0 0 1 5 1 q1 4 -5 8 q-6 -4 -5 -8 Z" fill="{ROSE}"/></g></g>'
             f'<g transform="translate(69 56)"><g>' + _at('scale', '1;1.22;1', 0.9, key='0;0.5;1', spl=f'{OVERSHOOT};{EASE_IN}', begin='0.2s') +
             f'<path d="M-5 -1 a3.2 3.2 0 0 1 5 -1 a3.2 3.2 0 0 1 5 1 q1 4 -5 8 q-6 -4 -5 -8 Z" fill="{ROSE}"/></g></g>'
             + _brow(51, 47, -8, -3) + _brow(69, 47, 8, -3) + MOUTHS['soft'] + _cheeks(0.7)),
    'wow': (_eye(51, 57, size=1.15, blink=False) + _eye(69, 57, size=1.15, blink=False)
            + _brow(51, 44, 0, -5) + _brow(69, 44, 0, -5) + MOUTHS['o'] + _cheeks(0.45)),
    'sad': (_eye(51, 58, look_y=1.2, open_=0.85) + _eye(69, 58, look_y=1.2, open_=0.85)
            + _brow(51, 48, 14, -1.5) + _brow(69, 48, -14, -1.5) + MOUTHS['frown'] + _cheeks(0.3)
            + f'<path d="M72 62 q3.5 6 0 8.5 q-3.5 -2.5 0 -8.5" fill="{SKY}">'
            + _at('translate', '0 0;0 4;0 18', 2.0, key='0;0.35;1', spl=f'{EASE_IN_OUT};{EASE_IN}')
            + _an('opacity', '0;1;1;0', 2.0, key='0;0.2;0.75;1') + '</path>'),
    'wink': (_eye(51, 57) + f'<path d="M64 57.5 q5 -5 10 0" stroke="{INK}" stroke-width="3" fill="none" stroke-linecap="round"/>'
             + _brow(51, 48, 0, -2.5) + _brow(69, 46, 6, -3) + MOUTHS['smirk'] + _cheeks()),
    'think': (_eye(51, 57, look_x=1.6, look_y=-1.6) + _eye(69, 57, look_x=1.6, look_y=-1.6)
              + _brow(51, 48, 8, -1.5) + _brow(69, 45, -4, -3.5) + MOUTHS['flat'] + _cheeks(0.25)),
    'sleep': (f'<path d="M46 58 q5 5 10 0 M64 58 q5 5 10 0" stroke="{INK}" stroke-width="3" fill="none" stroke-linecap="round"/>'
              + _brow(51, 50, 0, -1.5) + _brow(69, 50, 0, -1.5) + MOUTHS['sleep'] + _cheeks(0.4)),
    'cool': (f'<g>' + _at('translate', '0 -16;0 0;0 0;0 0', 3.6, key='0;0.22;0.9;1', spl=f'{OVERSHOOT};{EASE_IN_OUT};{EASE_IN_OUT}') +
             f'<rect x="42" y="51" width="16" height="11" rx="4.5" fill="{NAVY}"/><rect x="62" y="51" width="16" height="11" rx="4.5" fill="{NAVY}"/>'
             f'<path d="M58 55.5 h4" stroke="{NAVY}" stroke-width="2.6"/><path d="M40 56 h2 M78 56 h2" stroke="{NAVY}" stroke-width="2.2" stroke-linecap="round"/>'
             '<path d="M45 54 h6" stroke="#ffffff" stroke-width="1.8" opacity="0.7" stroke-linecap="round"/>'
             '<path d="M65 54 h6" stroke="#ffffff" stroke-width="1.8" opacity="0.7" stroke-linecap="round"/></g>'
             + MOUTHS['smirk'] + _cheeks(0.3)),
}


def _hand(x, y, rot=0, scale=1.0):
    """A mitten with a thumb, wrist at the origin, fingers pointing +x."""
    return (f'<g transform="translate({x} {y}) rotate({rot}) scale({scale})">'
            f'<path d="M-2 -6 q10 -3 14 3 q2 5.5 -2.5 8.5 q-7 2.5 -11.5 -1 q-3 -4 0 -10.5 Z" fill="url(#gHand)" stroke="{TEAL_DEEP}" stroke-width="1.5" stroke-linejoin="round"/>'
            f'<path d="M0 -6 q-4.5 -5.5 1.5 -8.5 q5 -0.5 4.5 4.5" fill="url(#gHand)" stroke="{TEAL_DEEP}" stroke-width="1.5" stroke-linejoin="round"/>'
            f'<path d="M4 -4.5 v10 M8 -3.5 v8.5" stroke="{TEAL_DEEP}" stroke-width="1" opacity="0.5" stroke-linecap="round"/>'
            '</g>')


def _arm(side, path_d, hand_x, hand_y, hand_rot, *anims):
    """Arm drawn from the shoulder. `side` picks the shoulder; anims rotate
    the whole arm around it with easing."""
    sx, sy = (24, 52) if side == 'L' else (96, 52)
    inner = (f'<g transform="translate({sx} {sy})"><path d="{path_d}" stroke="url(#gArm)" stroke-width="7.5" fill="none" stroke-linecap="round"/>'
             + _hand(hand_x, hand_y, hand_rot) + '</g>')
    return _pivot(sx, sy, inner, *anims)


LEGS = (
    f'<path d="M51 84 L48 108 M69 84 L72 108" stroke="url(#gArm)" stroke-width="7" stroke-linecap="round" fill="none"/>'
    f'<path d="M40 113 q7 -7 16 -2 q1 3 -1 4 h-14 q-2 -1 -1 -2 Z" fill="{TEAL_DARK}"/>'
    f'<path d="M64 111 q9 -5 16 2 q1 1 -1 2 h-14 q-2 -1 -1 -4 Z" fill="{TEAL_DARK}"/>'
    f'<path d="M43 111 q5 -3 10 -1 M67 110 q5 -2 10 1" stroke="#ffffff" stroke-width="1" opacity="0.35" stroke-linecap="round"/>'
)


def _shadow(anim=''):
    return f'<ellipse cx="60" cy="120" rx="27" ry="5.5" fill="{TEAL_DARK}" opacity="0.22" filter="url(#fShadow)">{anim}</ellipse>'


def _particle(x, y, shape, color, dur, begin, dx=0, dy=-22, spin=0, size=1.0, ease=EASE_OUT):
    """A spawned particle: eased rise/drift, scale-in, fade-out, optional spin."""
    return (f'<g transform="translate({x} {y})"><g>'
            + _at('translate', f'0 0;{dx} {dy}', dur, key='0;1', spl=ease, begin=begin)
            + _at('scale', f'0;{size};{size * 0.6}', dur, key='0;0.25;1', spl=f'{OVERSHOOT};{EASE_IN}', begin=begin)
            + (_at('rotate', f'0;{spin}', dur, key='0;1', spl=EASE_IN_OUT, begin=begin) if spin else '')
            + _an('opacity', '0;1;1;0', dur, key='0;0.15;0.7;1', begin=begin)
            + f'<g fill="{color}">{shape}</g></g></g>')


STAR = '<path d="M0 -4.5 l1.2 3.3 3.3 1.2 -3.3 1.2 -1.2 3.3 -1.2 -3.3 -3.3 -1.2 3.3 -1.2 Z"/>'
HEART = '<path d="M-4 -1 a2.6 2.6 0 0 1 4 -1 a2.6 2.6 0 0 1 4 1 q0.8 3.4 -4 6.5 q-4.8 -3.1 -4 -6.5 Z"/>'
DOT = '<circle r="2.2"/>'
CONFETTI = '<rect x="-2" y="-3" width="4" height="6" rx="1"/>'
NOTE = '<path d="M1 -6 v8 a2.2 2.2 0 1 1 -1.5 -2 v-7 l5 -1.5 v3 z"/>'


# --------------------------------------------------------------- poses ----

def _breathe():
    return _at('scale', '1 1;1.015 0.985;1 1', 3.4, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}')


def _bounce(h=10, dur=0.8):
    """Translate up and down with a hang at the top, plus squash-and-stretch."""
    return (_at('translate', f'0 0;0 -{h};0 0', dur, key='0;0.45;1', spl=f'{EASE_OUT};{EASE_IN}')
            + _at('scale', f'1 1;0.96 1.05;1 1;1.07 0.92;1 1', dur, key='0;0.3;0.55;0.9;1',
                  spl=f'{EASE_OUT};{EASE_IN_OUT};{EASE_IN};{EASE_OUT}'))


def _shadow_breath(dur=0.8):
    return _an('rx', '27;22;27', dur, key='0;0.45;1', spl=f'{EASE_OUT};{EASE_IN}') + \
        _an('opacity', '0.22;0.12;0.22', dur, key='0;0.45;1', spl=f'{EASE_OUT};{EASE_IN}')


def _sway(deg=3, dur=3.2):
    return _at('rotate', f'-{deg};{deg};-{deg}', dur, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}')


def _pose_wave():
    left = _arm('L', 'M0 0 q-8 16 -2 26', -3, 26, 15)
    right = _arm('R', 'M0 0 q12 -14 14 -30', 14, -30, -30,
                 _at('rotate', '0;-32;-6;-30;0', 1.9, key='0;0.25;0.5;0.75;1',
                     spl=f'{OVERSHOOT};{EASE_IN_OUT};{EASE_IN_OUT};{EASE_IN_OUT}'))
    body = _pivot(60, 98, LEGS + GEM + FACES['smile'] + left + right, _sway(3, 3.2), _breathe())
    return _shadow() + body


def _pose_cheer():
    arms = (_arm('L', 'M0 0 q-14 -14 -12 -30', -12, -30, -35,
                 _at('rotate', '0;-10;0', 0.8, key='0;0.45;1', spl=f'{EASE_OUT};{EASE_IN}'))
            + _arm('R', 'M0 0 q14 -14 12 -30', 12, -30, 35,
                   _at('rotate', '0;10;0', 0.8, key='0;0.45;1', spl=f'{EASE_OUT};{EASE_IN}')))
    parts = ''.join(_particle(x, y, s, c, d, b, dx, dy, spin, sz) for x, y, s, c, d, b, dx, dy, spin, sz in (
        (22, 20, STAR, GOLD, 1.5, '0s', -6, -24, 120, 1.2), (98, 16, STAR, ORANGE, 1.7, '0.4s', 6, -26, -140, 1.0),
        (60, 8, STAR, GOLD, 1.3, '0.8s', 0, -18, 90, 1.4), (10, 44, DOT, TEAL, 1.2, '0.2s', -8, -16, 0, 1.0),
        (110, 42, DOT, ROSE, 1.4, '0.6s', 8, -18, 0, 1.0)))
    body = _pivot(60, 98, LEGS + GEM + FACES['joy'] + arms, _bounce(12, 0.8), _breathe())
    return _shadow(_shadow_breath(0.8)) + body + parts


def _pose_clap():
    clap = f'{EASE_IN};{EASE_OUT}'
    left = _arm('L', 'M0 0 q2 18 18 28', 18, 28, -10,
                _at('rotate', '0;-22;0', 0.46, key='0;0.5;1', spl=clap))
    right = _arm('R', 'M0 0 q-2 18 -18 28', -18, 28, 190,
                 _at('rotate', '0;22;0', 0.46, key='0;0.5;1', spl=clap))
    impact = (f'<g transform="translate(60 74)" opacity="0">' + _an('opacity', '0;1;0', 0.46, key='0;0.5;1')
              + _at('scale', '0.4;1.3', 0.46, key='0;1', spl=EASE_OUT)
              + f'<path d="M-7 -6 l-3 -4 M7 -6 l3 -4 M0 -8 v-5 M-9 0 h-4 M9 0 h4" stroke="{ORANGE}" stroke-width="2.4" stroke-linecap="round"/></g>')
    body = _pivot(60, 98, LEGS + GEM + FACES['smile'] + left + right + impact,
                  _at('scale', '1 1;1.02 0.98;1 1', 0.46, key='0;0.5;1', spl=clap), _breathe())
    return _shadow() + body


def _pose_love():
    arms = _arm('L', 'M0 0 q6 18 22 20', 22, 20, -25) + _arm('R', 'M0 0 q-6 18 -22 20', -22, 20, 205)
    heart = (f'<g transform="translate(60 80)"><g>'
             + _at('scale', '1;1.28;1;1.12;1', 1.1, key='0;0.18;0.36;0.5;1', spl=f'{OVERSHOOT};{EASE_IN};{OVERSHOOT};{EASE_IN}')
             + f'<path d="M-9 -2 a5.5 5.5 0 0 1 9 -2 a5.5 5.5 0 0 1 9 2 q1.5 7.5 -9 14.5 q-10.5 -7 -9 -14.5 Z" fill="{ROSE}" stroke="#C22B47" stroke-width="1.5" stroke-linejoin="round"/>'
             '<path d="M-5 -1 q1 -3 4 -3" stroke="#ffffff" stroke-width="1.6" opacity="0.7" stroke-linecap="round" fill="none"/></g></g>')
    parts = ''.join(_particle(x, y, HEART, ROSE, d, b, dx, -26, 0, sz) for x, y, d, b, dx, sz in (
        (18, 34, 2.2, '0s', -5, 1.0), (104, 30, 2.4, '0.7s', 5, 0.85), (30, 16, 2.0, '1.3s', -3, 0.7), (92, 12, 2.3, '1.8s', 4, 0.75)))
    body = _pivot(60, 98, LEGS + GEM + FACES['love'] + arms + heart, _sway(2.5, 2.8), _breathe())
    return _shadow() + body + parts


def _pose_laugh():
    left = _arm('L', 'M0 0 q10 12 22 14', 22, 14, -15,
                _at('rotate', '0;-6;0', 0.46, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}'))
    right = _arm('R', 'M0 0 q12 -8 14 -20', 14, -20, 20,
                 _at('rotate', '0;14;0', 0.46, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}'))
    tears = ''.join(f'<path d="M{x} 52 q{s * 3} 7 {s * -1} 9 q{s * -4} -1 {s * 1} -9" fill="{SKY}">'
                    + _at('translate', f'0 0;{s * 7} 12', 0.9, key='0;1', spl=EASE_IN, begin=b)
                    + _an('opacity', '1;0', 0.9, key='0;1', begin=b) + '</path>'
                    for x, s, b in ((38, -1, '0s'), (82, 1, '0.3s')))
    body = _pivot(60, 98, LEGS + GEM + FACES['laugh'] + left + right + tears,
                  _at('rotate', '-6;6;-6', 0.92, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}'),
                  _at('scale', '1 1;1.03 0.97;1 1', 0.46, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}'))
    ha = ''.join(_particle(x, y, f'<text font-family="Arial, sans-serif" font-weight="800" font-size="{fs}" text-anchor="middle">ha</text>',
                           NAVY, 1.4, b, dx, -20, 0, 1.0) for x, y, fs, b, dx in ((20, 30, 10, '0s', -6), (100, 26, 12, '0.5s', 6), (26, 14, 8, '1.0s', -4)))
    return _shadow() + body + ha


def _pose_wow():
    arms = (_arm('L', 'M0 0 q6 14 14 20', 14, 20, -20, _at('rotate', '0;-18;0;0', 1.3, key='0;0.3;0.6;1', spl=f'{OVERSHOOT};{EASE_IN_OUT};{EASE_IN_OUT}'))
            + _arm('R', 'M0 0 q-6 14 -14 20', -14, 20, 200, _at('rotate', '0;18;0;0', 1.3, key='0;0.3;0.6;1', spl=f'{OVERSHOOT};{EASE_IN_OUT};{EASE_IN_OUT}')))
    body = _pivot(60, 98, LEGS + GEM + FACES['wow'] + arms,
                  _at('translate', '0 0;0 -11;0 0;0 0', 1.3, key='0;0.3;0.6;1', spl=f'{EASE_OUT};{EASE_IN};{EASE_IN_OUT}'),
                  _at('scale', '1 1;0.94 1.08;1.06 0.94;1 1;1 1', 1.3, key='0;0.25;0.62;0.75;1', spl=f'{EASE_OUT};{EASE_IN};{EASE_OUT};{EASE_IN_OUT}'))
    rays = (f'<g transform="translate(60 8)" opacity="0">' + _an('opacity', '0;0.9;0;0', 1.3, key='0;0.3;0.6;1')
            + _at('scale', '0.6;1.25;1.25', 1.3, key='0;0.3;1', spl=f'{EASE_OUT};{EASE_IN_OUT}')
            + f'<path d="M0 -6 v-5 M-8 -3 l-4 -4 M8 -3 l4 -4 M-12 4 h-5 M12 4 h5" stroke="{GOLD}" stroke-width="2.6" stroke-linecap="round"/></g>')
    return _shadow(_an('rx', '27;22;27;27', 1.3, key='0;0.3;0.6;1')) + body + rays


def _pose_sad():
    arms = _arm('L', 'M0 0 q-6 14 -4 26', -4, 26, 8) + _arm('R', 'M0 0 q6 14 4 26', 4, 26, 172)
    cloud = (f'<g transform="translate(60 4)"><g>' + _at('translate', '0 0;0 -3;0 0', 3.4, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}')
             + f'<path d="M-16 6 q-2 -9 8 -8 q4 -8 13 -3 q9 -2 9 7 q4 2 1 6 h-30 q-5 -1 -1 -2 Z" fill="#C9D6DD" opacity="0.9"/>'
             + ''.join(f'<path d="M{x} 10 q1 3 0 5" stroke="{SKY}" stroke-width="2" stroke-linecap="round" opacity="0">'
                       + _at('translate', '0 0;0 14', 1.3, key='0;1', spl=EASE_IN, begin=b) + _an('opacity', '0;1;0', 1.3, key='0;0.3;1', begin=b) + '</path>'
                       for x, b in ((-8, '0s'), (0, '0.45s'), (8, '0.9s'))) + '</g></g>')
    body = _pivot(60, 98, LEGS + GEM + FACES['sad'] + arms,
                  _at('rotate', '0;-4;0', 3.2, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}'),
                  _at('scale', '1 1;1 0.975;1 1', 3.2, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}'))
    return _shadow() + cloud + body


def _pose_thumbs():
    left = _arm('L', 'M0 0 q-4 16 2 26', 2, 26, 12)
    fist = (f'<g transform="translate(14 -18) rotate(-14)">'
            f'<rect x="-9" y="-5" width="18" height="15" rx="6.5" fill="url(#gHand)" stroke="{TEAL_DEEP}" stroke-width="1.5"/>'
            + ''.join(f'<circle cx="7.5" cy="{cy}" r="2.2" fill="url(#gHand)" stroke="{TEAL_DEEP}" stroke-width="1.2"/>' for cy in (-1, 3.5, 8))
            + f'<path d="M-8 -3 q-1.5 -8 3 -10.5 q5.5 -2 6.5 4.5 l-1 4.5 q-4.5 -1 -8.5 1.5 Z" fill="url(#gHand)" stroke="{TEAL_DEEP}" stroke-width="1.5" stroke-linejoin="round"/>'
            '<path d="M-3 -10 q2 -1 3.5 1" stroke="#ffffff" stroke-width="1.2" opacity="0.7" stroke-linecap="round" fill="none"/></g>')
    right = _pivot(96, 52, '<g transform="translate(96 52)">' + f'<path d="M0 0 q12 -6 14 -18" stroke="url(#gArm)" stroke-width="7.5" fill="none" stroke-linecap="round"/>' + fist + '</g>',
                   _at('rotate', '0;-8;3;-8;0', 1.6, key='0;0.3;0.5;0.8;1', spl=f'{OVERSHOOT};{EASE_IN_OUT};{EASE_IN_OUT};{EASE_IN_OUT}'))
    ring = (f'<g transform="translate(110 32)" opacity="0">' + _an('opacity', '0;0.9;0', 1.6, key='0;0.3;0.7')
            + _at('scale', '0.4;1.4', 1.6, key='0;1', spl=EASE_OUT)
            + f'<circle r="9" fill="none" stroke="{GOLD}" stroke-width="2"/></g>')
    body = _pivot(60, 98, LEGS + GEM + FACES['wink'] + left + right + ring, _sway(2, 3.4), _breathe())
    return _shadow() + body


def _pose_think():
    left = _arm('L', 'M0 0 q-2 16 4 26', 4, 26, 10)
    right = _arm('R', 'M0 0 q-2 16 -22 26', -22, 26, 215,
                 _at('rotate', '0;4;0;4;0', 3.0, key='0;0.25;0.5;0.75;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT};{EASE_IN_OUT};{EASE_IN_OUT}'))
    bubbles = ''.join(f'<circle cx="{x}" cy="{y}" r="{r}" fill="#ffffff" stroke="#B8CCD4" stroke-width="1.3" opacity="0">'
                      + _an('opacity', '0;1;1;0', 3.2, key=f'0;{k};0.86;1', spl=f'{EASE_OUT};{EASE_IN_OUT};{EASE_IN}')
                      + _at('translate', '0 3;0 0;0 0;0 -3', 3.2, key=f'0;{k};0.86;1', spl=f'{EASE_OUT};{EASE_IN_OUT};{EASE_IN}') + '</circle>'
                      for x, y, r, k in ((93, 28, 2.4, 0.15), (100, 19, 3.6, 0.3), (110, 7, 6.5, 0.45)))
    qmark = (f'<text x="110" y="11" font-family="Arial, sans-serif" font-weight="800" font-size="9" text-anchor="middle" fill="{TEAL_DEEP}" opacity="0">?'
             + _an('opacity', '0;0;1;1;0', 3.2, key='0;0.45;0.55;0.86;1') + '</text>')
    body = _pivot(60, 98, LEGS + GEM + FACES['think'] + left + right,
                  _at('rotate', '0;2.5;0', 3.0, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}'), _breathe())
    return _shadow() + body + bubbles + qmark


def _pose_sleep():
    arms = _arm('L', 'M0 0 q-2 16 4 26', 4, 26, 10) + _arm('R', 'M0 0 q2 16 -4 26', -4, 26, 170)
    zs = ''.join(f'<text x="{x}" y="{y}" font-family="Arial, sans-serif" font-weight="800" font-size="{fs}" fill="{TEAL}" opacity="0">z'
                 + _at('translate', '0 0;4 -8;9 -18', 2.8, key='0;0.5;1', spl=f'{EASE_OUT};{EASE_IN}', begin=b)
                 + _at('rotate', '0;-12;8', 2.8, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}', begin=b)
                 + _an('opacity', '0;1;1;0', 2.8, key='0;0.2;0.7;1', begin=b) + '</text>'
                 for x, y, fs, b in ((92, 24, 9, '0s'), (99, 16, 12, '0.9s'), (106, 8, 15, '1.8s')))
    body = _pivot(60, 98, LEGS + GEM + FACES['sleep'] + arms,
                  _at('rotate', '0;-3.5;0', 3.6, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}'),
                  _at('scale', '1 1;1.02 0.98;1 1', 3.6, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}'))
    return _shadow() + body + zs


def _pose_coffee():
    left = _arm('L', 'M0 0 q-2 16 4 26', 4, 26, 10)
    cup = (f'<g transform="translate(-22 2)">'
           f'<rect x="-8" y="0" width="16" height="14" rx="3" fill="{NAVY}"/><path d="M8 3 q7 0 7 4.5 q0 4.5 -7 4.5" stroke="{NAVY}" stroke-width="2.6" fill="none"/>'
           f'<rect x="-8" y="0" width="16" height="3.2" fill="{ORANGE}"/>'
           '<path d="M-5 6 h4" stroke="#ffffff" stroke-width="1.2" opacity="0.35" stroke-linecap="round"/>'
           + ''.join(f'<path d="M{x} -2 q2.5 -4 0 -7.5 q-2.5 -3.5 0 -6.5" stroke="#C9D6DD" stroke-width="1.7" fill="none" stroke-linecap="round" opacity="0">'
                     + _at('translate', '0 0;0 -9', 2.0, key='0;1', spl=EASE_OUT, begin=b)
                     + _an('opacity', '0;0.85;0', 2.0, key='0;0.3;1', begin=b) + '</path>' for x, b in ((-3.5, '0s'), (2.5, '0.7s'))) + '</g>')
    # The hand CARRIES the cup (D30-R6, the requirement on the placeholder):
    # wrist behind the cup, fingers wrapping up to the rim, and the cup
    # drawn last so nothing dangles below it.
    right = _pivot(96, 52, '<g transform="translate(96 52)">' + f'<path d="M0 0 q-8 10 -19 12" stroke="url(#gArm)" stroke-width="7.5" fill="none" stroke-linecap="round"/>' + _hand(-19, 12, -90, 0.85) + cup + '</g>',
                   _at('rotate', '0;0;-14;-14;0;0', 4.0, key='0;0.3;0.45;0.7;0.85;1', spl=f'{EASE_IN_OUT};{OVERSHOOT};{EASE_IN_OUT};{EASE_IN_OUT};{EASE_IN_OUT}'))
    body = _pivot(60, 98, LEGS + GEM + FACES['smile'] + left + right, _sway(2, 3.8), _breathe())
    return _shadow() + body


def _pose_party():
    hat = (f'<g transform="translate(60 18) rotate(10)"><g>' + _at('rotate', '0;-4;0;4;0', 0.8, key='0;0.25;0.5;0.75;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT};{EASE_IN_OUT};{EASE_IN_OUT}')
           + f'<path d="M-12 0 L0 -28 L12 0 Z" fill="{ORANGE}"/><path d="M-8 -9 h16 M-4.5 -18 h9" stroke="{GOLD}" stroke-width="2.4" stroke-linecap="round"/>'
           f'<circle cx="0" cy="-29" r="3.6" fill="{TEAL}"/><path d="M-9 -2 q3 -4 8 -4" stroke="#ffffff" stroke-width="1.2" opacity="0.55" fill="none" stroke-linecap="round"/></g></g>')
    left = _arm('L', 'M0 0 q-14 -14 -12 -30', -12, -30, -35, _at('rotate', '0;-12;0', 0.8, key='0;0.45;1', spl=f'{EASE_OUT};{EASE_IN}'))
    horn = (f'<g transform="translate(16 -18) rotate(-38)"><path d="M0 0 L18 -5.5 L18 5.5 Z" fill="{ROSE}"/><rect x="18" y="-4.5" width="4.5" height="9" rx="1" fill="{GOLD}"/>'
            f'<path d="M4 0 L14 -3" stroke="#ffffff" stroke-width="1.2" opacity="0.5" stroke-linecap="round"/></g>')
    right = _pivot(96, 52, '<g transform="translate(96 52)">' + f'<path d="M0 0 q10 -4 16 -18" stroke="url(#gArm)" stroke-width="7.5" fill="none" stroke-linecap="round"/>' + _hand(16, -18, -40) + horn + '</g>',
                   _at('rotate', '0;14;0', 0.8, key='0;0.45;1', spl=f'{EASE_OUT};{EASE_IN}'))
    confetti = ''.join(_particle(x, y, CONFETTI, c, d, b, dx, 34, spin, 1.1, EASE_IN) for x, y, c, d, b, dx, spin in (
        (22, 4, TEAL, 1.6, '0s', -6, 220), (100, 0, GOLD, 1.9, '0.3s', 6, -260), (10, 30, ROSE, 1.4, '0.6s', -4, 180),
        (40, -2, ORANGE, 1.7, '0.9s', 3, -200), (112, 26, SKY, 1.5, '1.2s', 5, 240), (76, -4, ROSE, 1.8, '1.5s', -2, -180)))
    body = _pivot(60, 98, LEGS + GEM + FACES['joy'] + hat + left + right, _bounce(11, 0.8), _breathe())
    return _shadow(_shadow_breath(0.8)) + body + confetti


def _pose_cool():
    arms = _arm('L', 'M0 0 q8 18 30 14', 30, 14, -10) + _arm('R', 'M0 0 q-8 18 -30 14', -30, 14, 190)
    glint = (f'<g transform="translate(50 56)" opacity="0">' + _an('opacity', '0;0;1;0;0', 3.6, key='0;0.3;0.38;0.5;1')
             + _at('scale', '0.5;1.3', 3.6, key='0;1', spl=EASE_OUT)
             + f'<path d="M0 -5 l1.3 3.7 3.7 1.3 -3.7 1.3 -1.3 3.7 -1.3 -3.7 -3.7 -1.3 3.7 -1.3 Z" fill="#ffffff"/></g>')
    body = _pivot(60, 98, LEGS + GEM + FACES['cool'] + arms + glint,
                  _at('rotate', '0;1.5;0;-1.5;0', 3.6, key='0;0.25;0.5;0.75;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT};{EASE_IN_OUT};{EASE_IN_OUT}'),
                  _breathe())
    return _shadow() + body


def _pose_hug():
    left = _arm('L', 'M0 0 q-14 2 -22 -8', -22, -8, 60,
                _at('rotate', '0;-16;0', 2.4, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}'))
    right = _arm('R', 'M0 0 q14 2 22 -8', 22, -8, 120,
                 _at('rotate', '0;16;0', 2.4, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}'))
    hearts = ''.join(_particle(x, y, HEART, ROSE, d, b, dx, -24, 0, sz) for x, y, d, b, dx, sz in (
        (10, 36, 2.2, '0s', -4, 1.0), (108, 32, 2.5, '0.8s', 4, 0.9), (22, 18, 2.1, '1.5s', -2, 0.7), (96, 14, 2.4, '2.0s', 3, 0.8)))
    body = _pivot(60, 98, LEGS + GEM + FACES['smile'] + left + right,
                  _at('scale', '1 1;1.04 0.97;1 1', 2.4, key='0;0.5;1', spl=f'{EASE_IN_OUT};{EASE_IN_OUT}'), _sway(2, 4.0))
    return _shadow() + body + hearts


_BUILDERS = {
    'wave': _pose_wave, 'cheer': _pose_cheer, 'clap': _pose_clap, 'love': _pose_love,
    'laugh': _pose_laugh, 'wow': _pose_wow, 'sad': _pose_sad, 'thumbs': _pose_thumbs,
    'think': _pose_think, 'sleep': _pose_sleep, 'coffee': _pose_coffee, 'party': _pose_party,
    'cool': _pose_cool, 'hug': _pose_hug,
}


def mascot_svg(pose):
    """Return the animated SVG for a pose, or None for an unknown pose."""
    build = _BUILDERS.get(pose)
    if not build:
        return None
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="-4 -14 128 146" width="128" height="146">'
            + DEFS + build() + '</svg>')
