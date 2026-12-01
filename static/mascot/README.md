# The Guardians: the mascot art

The fourteen app poses of The Guardians, one file per pose, named exactly:

wave.png  cheer.png  clap.png  love.png  laugh.png  wow.png  sad.png
thumbs.png  think.png  sleep.png  coffee.png  party.png  cool.png  hug.png

They are the HD sticker pack (2026-10-21, installed 2026-10-23, ART-HD),
kept on Dove's Mac in
`local-only/review-inputs/ArtistBuilds/BriteSide-HD-Stickers/01-app-poses/`
(the zip for Dylanne carries only the files in this folder), 1254 px square
with a transparent background: her own pixels, never repainted.
Three install steps, each scripted:

- `clap.png` is the pack's `02-themed-stickers/celebrations/trophy.png`, byte
  for byte (Required 2026-10-21: the image tool cannot draw clapping hands). The
  pack's own `01-app-poses/clap.png` and `03-reactions/clap.png` are withdrawn
  and never used.
- `party.png` is scaled uniformly to 94 percent and recentred on its canvas
  (its glow touched the edge); the themed sticker `reassurance` gets the same
  step in `cut/`.
- `laugh.png` has the grey speck at x98 y1194 (12 px, alpha up to 83) cleared.

A pose dropped in later: a transparent PNG, square, 1024 px or larger.
Animated WebP or GIF with the same names also work (`wave.webp`, `wave.gif`).
The app picks up each file by itself: the sticker picker, comments, chats,
the empty panes and the break pages switch from the drawn placeholder to the
art, and each pose keeps its own move in an empty pane (the bounce, the sway,
the beat, the squash). A post takes no sticker (Required 2026-10-24, ART-HD2).
The tour draws its own line icons and shows no pose.

## cut/

What the server actually sends. Every sticker the picker offers (the 14 poses,
its first set, The Guardians, and the pack's 51 other themed stickers in its 13
sets; the trophy is offered once, as `clap`) is cut at three sizes, all square
WebP with a transparent background:

- `<key>.webp`, 512 px: the picker's two-by-two cover, a break page;
- `<key>-256.webp`, 256 px: the picker's tiles and its set tabs (each set's
  tab one whole sticker at 44 px, never a crop: The Guardians' is `peace`, the
  two of them together), a comment, a chat, an empty pane at 128 px and under;
- `<key>-128.webp`, 128 px: anything smaller.

`manifest.json` keeps each cut's source in the pack, every file's sha256 and,
for a pose, the sha256 of the master it was cut from. `GET
/api/media/mascot/<key>` answers with the cut (`?s=256` or `?s=128` for the
small sizes, 512 otherwise); a pose's cut is sent only while
`static/mascot/<pose>.png` is still the master it was cut from, so a pose
dropped in later wins at once (sent whole until it is cut again), and an
animated drop-in always wins. The keys are the catalogue's
(`backend/feed.py` `STICKER_SETS`), which is the whole allowlist: no path is
ever built from what a request sends.

How each cut was made (the same recipe as `static/reactions/README.md`,
nothing repainted): alpha under 8 of 255 is cleared, and so is a faint pixel
(alpha under 40) farther than 3 px from the solid art (alpha 64 and up), the
halo an image tool leaves; an island (8-connected) holding under 60 pixels of
alpha 40 or more is a stray speck and goes with its faint rim (confetti,
sparkles and streamers are hundreds of pixels and stay); her glass is drawn
at alpha 250 to 254 inside every shape, which is made fully opaque, and the
colour under alpha 0 is zeroed; then the picture is trimmed to its subject and
centred on a square with 4 percent padding on each side, resized with Lanczos
on premultiplied alpha, and saved as WebP at quality 95 with lossless alpha
(method 6). The same inputs give the same bytes, which `manifest.json` holds.
