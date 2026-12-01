"""The newsletter's moving art (D79-10), drawn in code from the brand palette.

Why code and not supplied files: the art must pass the hue law on every
frame and be rebuildable by a stranger from the specification. Character art
(Brite the mascot) is the exception by law and never appears here, and so is
the logo (D78-2832): the masthead's house is the approved render, cut by
local-only/tools/brand_kit.py into static/email/, and is never drawn here.

Every GIF this module writes (D79-09, the lessons of the email reels 5
and 6: one moving thing per place, a finished still on the first frame):
  - is flat solid colour, drawn three times larger and downsampled for
    clean edges;
  - is quantized once to ONE shared palette, so frames never flicker;
  - writes every pixel that did not change as transparent, so the file
    carries only what moves;
  - holds each anchor colour (the ground it sits on, white, the fire) at
    its EXACT hex, so the art's ground is the very colour of the block
    around it and no square shows at its edge;
  - opens and closes on the same finished still (the last frame is the
    first), so a client that shows only frame one (classic Outlook with
    animation off) and a reader who arrives after it stopped both see the
    finished composition;
  - eases (easeInOutCubic), never moves linearly, and stops for good
    within four seconds (WCAG 2.2.2);
  - keeps every colour it derives out of the hue band 55 to 168 at the
    uicheck floors (the no-greens requirement), whatever colours it is given.

Command line (from the repository root):
    python -m backend.email_art build static/email   write the brand set
    python -m backend.email_art check static/email   exit 1 if the files on
                                                     disk are not what this
                                                     generator draws now
"""
import colorsys
import hashlib
import io
import math
import os
import random
import re
import sys

from PIL import Image, ImageChops, ImageDraw

SS = 3  # supersampling factor

BRAND = {
    'navy': '#272D3F', 'teal': '#008182', 'aqua': '#31D7CA', 'steel': '#7DA3AF',
    'orange': '#FC883A', 'slate': '#466F88', 'mist': '#A9C1CB', 'fog': '#E1E7EF',
    'ice': '#F4F7FC', 'white': '#FFFFFF', 'gold': '#D9A94E', 'deepteal': '#00585A',
    'blush': '#FFE5D9',
}

# The three looks of the one template: (band, highlight). Only the retired
# hero's door below reads them now (the live look table is backend/newsletter.py's).
LOOKS = {
    'classic': ('#272D3F', '#31D7CA'),
    'teal': ('#00585A', '#31D7CA'),
    'playful': ('#272D3F', '#FC883A'),
}

# The hue law, at exactly the floors uicheck's HUE BAN holds the source to.
HUE_BAN_LO, HUE_BAN_HI = 55, 168
HUE_BAN_MIN_SAT, HUE_BAN_LO_L, HUE_BAN_HI_L = 25, 12, 88

# The committed brand set: each GIF with its first-frame PNG.
STATIC_GIFS = ('confetti-birthdays.gif', 'icon-anniversaries.gif', 'icon-game.gif', 'icon-punchline.gif')
STATIC_NAMES = frozenset(STATIC_GIFS + tuple(n[:-4] + '.png' for n in STATIC_GIFS))

# The computed family. Lower-case hex only: one spelling per picture.
BAND_RE = re.compile(r'^band-([0-9a-f]{6})\.png$')
# D78-2832: the gem hero is gone (it carried the old mark's star and dot), but an
# issue already sent keeps its address in the HTML it went out with: those names
# answer with the house, never a broken picture (retired_hero_band, app.py's route).
RETIRED_HERO_RE = re.compile(r'^hero-(classic|teal|playful)(?:-([0-9a-f]{6})-[0-9a-f]{6})?\.(?:gif|png)$')


def _source_version():
    """A short fingerprint of this file: it changes whenever the drawing
    changes, so a cached render from an older generator is never served."""
    try:
        with open(os.path.abspath(__file__), 'rb') as fh:
            return hashlib.sha1(fh.read()).hexdigest()[:10]
    except OSError:
        return 'unknown'


VERSION = _source_version()


# ---------------------------------------------------------------- helpers
def hx(h):
    h = h.lstrip('#')
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def mix(a, b, t):
    a, b = hx(a), hx(b)
    return '#%02X%02X%02X' % tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def ease(t):
    """easeInOutCubic, never linear."""
    return 4 * t * t * t if t < 0.5 else 1 - pow(-2 * t + 2, 3) / 2


def rot(p, c, a):
    s, co = math.sin(a), math.cos(a)
    x, y = p[0] - c[0], p[1] - c[1]
    return (c[0] + x * co - y * s, c[1] + x * s + y * co)


def star4(d, cx, cy, r, fill, thin=0.22):
    """A four-point sparkle: two slim rhombi. Confetti's tiny specks and nothing
    else (D81-02): a star on a tile is the old mark, so no icon ever draws one."""
    if r <= 0.4:
        return
    w = r * thin
    d.polygon([(cx, cy - r), (cx + w, cy), (cx, cy + r), (cx - w, cy)], fill=fill)
    d.polygon([(cx - r, cy), (cx, cy - w), (cx + r, cy), (cx, cy + w)], fill=fill)


def glint(d, cx, cy, r, fill):
    """A small round catch of light."""
    if r > 0.4:
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill)


def banned(rgb):
    """True when a colour falls in the hue law's band at uicheck's floors."""
    h, l, s = colorsys.rgb_to_hls(*(v / 255.0 for v in rgb))
    return (HUE_BAN_LO <= h * 360 <= HUE_BAN_HI and s * 100 >= HUE_BAN_MIN_SAT
            and HUE_BAN_LO_L <= l * 100 <= HUE_BAN_HI_L)


def _calm(rgb):
    """A derived colour that strayed into the banned band keeps its hue and
    lightness and drops under the saturation floor (a quiet grey tone)."""
    h, l, _s = colorsys.rgb_to_hls(*(v / 255.0 for v in rgb))
    return tuple(int(round(v * 255)) for v in colorsys.hls_to_rgb(h, l, (HUE_BAN_MIN_SAT - 5) / 100.0))


def _eq_mask(plane, value):
    """An 'L' mask, 255 where the 8-bit plane holds exactly value."""
    return plane.point([255 if v == value else 0 for v in range(256)])


# ---------------------------------------------------------------- encoding
def encode_gif(frames, durations, loops=None, colors=48, anchors=None):
    """Encode RGB frames as one GIF; return (gif_bytes, first_frame_png_bytes).

    One shared palette for every frame (no flicker); every pixel whose
    palette index did not change since the previous frame is written as
    the reserved transparent index, over a do-not-dispose frame, so the file
    carries only what moves. Each anchor keeps its own palette entry at its
    exact hex and every source pixel of exactly that colour is written with
    it. Every palette entry that is not an anchor is held out of the hue
    law's band. loops=None writes no loop block: the GIF plays once and
    stops; loops=1 plays it twice. The first-frame PNG is the GIF's own
    first frame, pixel for pixel."""
    w, h = frames[0].size
    anchors = [hx(a) for a in (anchors or [])]
    anchors = [a for i, a in enumerate(anchors) if a not in anchors[:i]]
    # the shared palette: median cut over a strip of up to 12 frames, less
    # the entries the anchors and the transparent index will take
    pick = frames[::max(1, len(frames) // 12)][:12]
    strip = Image.new('RGB', (w, h * len(pick)))
    for i, f in enumerate(pick):
        strip.paste(f, (0, h * i))
    room = max(2, colors - 1 - len(anchors))
    q = strip.quantize(colors=room, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    used = [rgb for _n, rgb in (q.convert('RGB').getcolors(1 << 16) or [])]
    entries = []
    for rgb in used:
        rgb = tuple(rgb)
        if banned(rgb):
            rgb = _calm(rgb)
        if rgb not in entries and rgb not in anchors:
            entries.append(rgb)
    entries += anchors
    tr = len(entries)                         # the reserved transparent index
    flat = [v for rgb in entries for v in rgb] + [0, 0, 0]
    pal_img = Image.new('P', (1, 1))
    pal_img.putpalette(flat)
    planes = []
    for f in frames:
        idx = f.quantize(palette=pal_img, dither=Image.Dither.NONE)
        plane = Image.frombytes('L', (w, h), idx.tobytes())
        # a colour the nearest-colour search sent past the real entries is
        # brought back to the nearest real one, never left transparent
        if max(plane.getextrema()) >= tr:
            data = bytearray(plane.tobytes())
            for k, v in enumerate(data):
                if v >= tr:
                    data[k] = _nearest(entries, f.getpixel((k % w, k // w)))
            plane = Image.frombytes('L', (w, h), bytes(data))
        # anchors land on their own entry, exactly
        if anchors:
            r, g, b = f.split()
            for j, a in enumerate(anchors):
                m = ImageChops.darker(ImageChops.darker(_eq_mask(r, a[0]), _eq_mask(g, a[1])), _eq_mask(b, a[2]))
                if m.getbbox():
                    plane.paste(tr - len(anchors) + j, mask=m)
        planes.append(plane)
    out = []
    for i, plane in enumerate(planes):
        if i:
            same = _eq_mask(ImageChops.difference(plane, planes[i - 1]), 0)
            plane = plane.copy()
            plane.paste(tr, mask=same)
        im = Image.frombytes('P', (w, h), plane.tobytes())
        im.putpalette(flat)
        out.append(im)
    kw = dict(format='GIF', save_all=True, append_images=out[1:], duration=list(durations),
              optimize=False, disposal=1, transparency=tr)
    if loops is not None:
        kw['loop'] = loops
    buf = io.BytesIO()
    out[0].save(buf, **kw)
    gif = buf.getvalue()
    # the encoder merges a frame identical to the one before it; the art's
    # timing is designed frame by frame, so a merge is a defect, not a saving
    n = Image.open(io.BytesIO(gif)).n_frames
    if n != len(frames):
        raise ValueError('the GIF has %d frames, the art drew %d' % (n, len(frames)))
    first = Image.frombytes('P', (w, h), planes[0].tobytes())
    first.putpalette(flat[:3 * tr])
    pbuf = io.BytesIO()
    first.save(pbuf, format='PNG', optimize=True)
    return gif, pbuf.getvalue()


def _nearest(entries, rgb):
    return min(range(len(entries)), key=lambda i: sum((entries[i][c] - rgb[c]) ** 2 for c in range(3)))


def save_gif(frames, durations, path, loops=None, colors=48, anchors=None):
    """Write path (.gif) and its first-frame .png beside it; return the GIF's size."""
    gif, png = encode_gif(frames, durations, loops=loops, colors=colors, anchors=anchors)
    with open(path, 'wb') as fh:
        fh.write(gif)
    with open(path[:-4] + '.png', 'wb') as fh:
        fh.write(png)
    return len(gif)


def _close_on_still(frames):
    """The last frame IS the first: the art rests where it opened."""
    frames[-1] = frames[0].copy()
    return frames


# ---------------------------------------------------------------- the icons
def _gem(d, S, t, sp):
    """A white gem outline; a round glint blooms at its shoulder, a smaller one answers."""
    ink = sp['ink']
    u = S / 96
    top = [(30 * u, 34 * u), (66 * u, 34 * u), (76 * u, 46 * u), (48 * u, 78 * u), (20 * u, 46 * u)]
    d.polygon(top, fill=None, outline=ink, width=int(3.4 * u))
    d.line([(20 * u, 46 * u), (76 * u, 46 * u)], fill=ink, width=int(3 * u))
    for a, b in (((30, 34), (38, 46)), ((48, 34), (38, 46)), ((48, 34), (58, 46)), ((66, 34), (58, 46)),
                 ((38, 46), (48, 78)), ((58, 46), (48, 78))):
        d.line([(a[0] * u, a[1] * u), (b[0] * u, b[1] * u)], fill=ink, width=int(2.2 * u))
    # each lifts a touch as it blooms: a dot this small cannot show its size change on every frame
    s = math.sin(math.pi * t / 0.6) if t < 0.6 else 0
    glint(d, 72 * u, (26 - 2 * ease(min(t / 0.6, 1))) * u, 3 * u * s, BRAND['white'])
    s2 = math.sin(math.pi * (t - 0.4) / 0.6) if 0.4 <= t <= 1 else 0
    glint(d, 22 * u, (30 - 1.5 * ease(max(0, t - 0.4) / 0.6)) * u, 2 * u * s2, BRAND['white'])


def _qmark(d, S, t, sp):
    """The question mark tips 12 degrees, swings back past upright and settles."""
    ink = sp['ink']
    u = S / 96
    c = (48 * u, 48 * u)
    keys = ((0.0, 0.0), (0.3, 12.0), (0.6, -5.0), (0.8, 2.0), (1.0, 0.0))
    deg = 0.0
    for (t0, a0), (t1, a1) in zip(keys, keys[1:]):
        if t0 <= t <= t1:
            deg = a0 + (a1 - a0) * ease((t - t0) / (t1 - t0))
            break
    im2 = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    d2 = ImageDraw.Draw(im2)
    # the hook and the stem are ONE stroke with rounded joints and ends, so
    # no notch shows where the curve meets the straight
    stroke = 7 * u
    r_mid = 14 * u                                   # the hook's centre line
    d2.arc([48 * u - r_mid - stroke / 2, 36 * u - r_mid - stroke / 2, 48 * u + r_mid + stroke / 2, 36 * u + r_mid + stroke / 2],
           180, 45, fill=ink, width=int(stroke))
    start = (48 * u - r_mid, 36 * u)
    turn = (48 * u + r_mid * math.cos(math.radians(45)), 36 * u + r_mid * math.sin(math.radians(45)))
    path = [turn, (48 * u, 53 * u), (48 * u, 60 * u)]
    d2.line(path, fill=ink, width=int(stroke), joint='curve')
    for x, y in [start] + path:
        d2.ellipse([x - stroke / 2, y - stroke / 2, x + stroke / 2, y + stroke / 2], fill=ink)
    d2.ellipse([43.5 * u, 66 * u, 52.5 * u, 75 * u], fill=ink)
    im2 = im2.rotate(-deg, center=c, resample=Image.BICUBIC)
    d._image.paste(im2, (0, 0), im2)


def _bubble(d, S, t, sp):
    """A speech bubble in outline at the gem's stroke; three dots rest inside it and
    pop in turn, so every frame, the first and the last among them, is the whole glyph."""
    ink = sp['ink']
    u = S / 96
    w = int(3.4 * u)
    top, foot = 24 * u, 64 * u
    d.rounded_rectangle([20 * u, top, 76 * u, foot], radius=13 * u, outline=ink, width=w)
    # the tail is one stroke out of the bubble's lower edge, its ends and tip rounded
    # like the question mark's, so no notch shows where it leaves the outline
    mid = foot - w / 2
    root_l, tip, root_r = (34 * u, mid), (32 * u, 77 * u), (50 * u, mid)
    d.rectangle([root_l[0], foot - w, root_r[0], foot], fill=sp['bg'])
    d.line([root_l, tip, root_r], fill=ink, width=w, joint='curve')
    for x, y in (root_l, tip, root_r):
        d.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=ink)
    for n, x in enumerate((34, 48, 62)):
        p = min(1.0, max(0.0, (t - 0.04 - 0.24 * n) / 0.44))
        glint(d, x * u, (top + foot) / 2, 3.8 * u * (1 + 0.55 * math.sin(math.pi * p)), sp['acc'])


ICONS = {
    'anniversaries': dict(bg='#008182', ink='#FFFFFF', acc='#31D7CA', draw=_gem, frames=14, ms=90, loops=1),
    'game':          dict(bg='#31D7CA', ink='#272D3F', acc='#FFFFFF', draw=_qmark, frames=14, ms=90, loops=None),
    'punchline':     dict(bg='#272D3F', ink='#31D7CA', acc='#FFFFFF', draw=_bubble, frames=12, ms=90, loops=1),
}


def icon(kind, n=96):
    """A 48px glyph tile (drawn at 96 for 2x screens) for a section header."""
    spec = ICONS[kind]
    frames = []
    for i in range(spec['frames']):
        t = i / (spec['frames'] - 1)
        im = Image.new('RGB', (n * SS, n * SS), spec['bg'])
        spec['draw'](ImageDraw.Draw(im), n * SS, t, spec)
        frames.append(im.resize((n, n), Image.LANCZOS))
    return dict(frames=_close_on_still(frames), durations=[spec['ms']] * len(frames), loops=spec['loops'],
                colors=48, anchors=[spec['bg'], spec['ink']])


# ---------------------------------------------------------------- confetti
def confetti(ground='#FFE5D9', w=638, h=84, frames=22, ms=90):
    """The birthday panel's top band: brand confetti that drifts down, sways
    and turns, easing in and out, and settles back into its opening scatter.
    Each piece falls exactly one wrap of its own lane per play, so the play
    ends on the opening frame and the second play follows without a jump."""
    rnd = random.Random(9)
    cols = [BRAND['orange'], BRAND['aqua'], BRAND['gold'], BRAND['navy'], BRAND['teal'], BRAND['white']]
    bits = []
    for k in range(52):
        lane = h + rnd.uniform(18, 52)          # the fall per play: the strip plus a stretch out of sight
        bits.append(dict(x=rnd.uniform(0.02, 0.98) * w, y=rnd.uniform(0, lane), lane=lane, c=cols[k % len(cols)],
                         kind=k % 3, s=rnd.uniform(4.5, 8), a=rnd.uniform(0, math.pi), spin=rnd.choice((-1, 1)),
                         ph=rnd.uniform(0, 1)))
    out = []
    for i in range(frames):
        t = i / (frames - 1)
        p = 0.5 * t + 0.5 * ease(t)             # eased drift: slow at rest, lively mid-way
        im = Image.new('RGB', (w * SS, h * SS), ground)
        d = ImageDraw.Draw(im)
        for b in bits:
            y = (b['y'] + b['lane'] * p) % b['lane'] - 9
            x = b['x'] + 4 * math.sin(2 * math.pi * (2 * p + b['ph']))
            a = b['a'] + b['spin'] * 2 * math.pi * p
            s = b['s'] * SS
            cx, cy = x * SS, y * SS
            if b['kind'] == 0:      # a ribbon chip
                pts = [rot((cx + dx, cy + dy), (cx, cy), a) for dx, dy in ((-s, -s * 0.35), (s, -s * 0.35), (s, s * 0.35), (-s, s * 0.35))]
                d.polygon(pts, fill=b['c'])
            elif b['kind'] == 1:    # a dot
                r = s * 0.55
                d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=b['c'])
            else:                   # a tiny sparkle
                star4(d, cx, cy, s * 1.1, b['c'], thin=0.3)
        out.append(im.resize((w, h), Image.LANCZOS))
    return dict(frames=_close_on_still(out), durations=[ms] * frames, loops=1, colors=24, anchors=[ground] + cols)


# ---------------------------------------------------------------- the band
def band_png(hex6):
    """A 1x1 PNG of the band colour: the Gmail apps never recolour an image,
    so a band cell carrying it as its background image stays that colour in
    their dark mode."""
    buf = io.BytesIO()
    Image.new('RGB', (1, 1), '#' + hex6).save(buf, format='PNG')
    return buf.getvalue()


# ---------------------------------------------------------------- by name
def art_for(name):
    """The art a valid name stands for, as encode_gif's arguments, or None.
    Covers the brand set (not band-*.png)."""
    stem = name[:-4]
    if name in STATIC_NAMES:
        if stem == 'confetti-birthdays':
            return confetti()
        return icon(stem[5:])
    return None


def retired_hero_band(name):
    """The band a retired hero name stood on, as '#RRGGBB', else None."""
    m = RETIRED_HERO_RE.match(name)
    if not m:
        return None
    return '#' + m.group(2).upper() if m.group(2) else LOOKS[m.group(1)][0]


def is_valid(name):
    return name in STATIC_NAMES or bool(BAND_RE.match(name))


def render(name):
    """{name: bytes} for a valid name: a GIF name and its first-frame PNG
    come from one render, so both are returned together; a band PNG alone.
    Raises KeyError for a name outside the families."""
    m = BAND_RE.match(name)
    if m:
        return {name: band_png(m.group(1))}
    art = art_for(name)
    if art is None:
        raise KeyError(name)
    gif, png = encode_gif(art['frames'], art['durations'], loops=art['loops'], colors=art['colors'], anchors=art['anchors'])
    return {name[:-4] + '.gif': gif, name[:-4] + '.png': png}


def asset_url(base_url, name):
    """The absolute URL of any picture of the families. The ?v= fingerprint
    changes with the generator, so a mail client's year-long cache never
    shows an older drawing under a newer design."""
    return '%s/email-art/%s?v=%s' % (base_url.rstrip('/'), name, VERSION)


def build(outdir):
    """Write the brand set into outdir; return {name: bytes written}."""
    os.makedirs(outdir, exist_ok=True)
    sizes = {}
    for name in STATIC_GIFS:
        for fname, data in render(name).items():
            with open(os.path.join(outdir, fname), 'wb') as fh:
                fh.write(data)
            sizes[fname] = len(data)
    return sizes


def check(outdir):
    """Names in outdir that differ from what the generator draws now."""
    stale = []
    for name in STATIC_GIFS:
        for fname, data in render(name).items():
            path = os.path.join(outdir, fname)
            try:
                with open(path, 'rb') as fh:
                    same = fh.read() == data
            except OSError:
                same = False
            if not same:
                stale.append(fname)
    return stale


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] not in ('build', 'check'):
        print('usage: python -m backend.email_art build|check static/email')
        sys.exit(2)
    if sys.argv[1] == 'build':
        for fname, n in build(sys.argv[2]).items():
            print('%-26s %7d bytes' % (fname, n))
    else:
        stale = check(sys.argv[2])
        for fname in stale:
            print('stale: %s' % fname)
        print('EMAIL ART: %s' % ('clean' if not stale else '%d stale' % len(stale)))
        sys.exit(1 if stale else 0)
