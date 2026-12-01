# static/reactions: the twelve reactions' painted art

These were painted with an image tool on 2026-10-14 (set A: nine single
pictures; set B: two 3x3 sheets), and on 2026-10-21 the HD sticker pack
(`BriteSide-HD-Stickers/03-reactions/`) repainted seven of them: like, heart,
celebrate, laugh, wow, sad and angry are cut from the HD pack since ART-HD
(2026-10-23, D78-2765), and care, sparkle, fire, idea and clap keep the
earlier art (the pack's own `03-reactions/clap.png` is withdrawn and never
used: the image tool cannot draw clapping hands, 2026-10-21). The
originals stay where they were put on Dove's Mac,
`local-only/review-inputs/ArtistBuilds/`, unedited, never committed and never
in the zip; this folder holds only the cuts the app serves (RX-3, D78-2688).

Each reaction has two files, both square with a transparent background:

- `<key>.webp`, 256 px, for the picker on a dense screen and the photo
  viewer's bloom;
- `<key>-128.webp`, 128 px, for everything small (the React button, the
  summary line, a comment's chip, a chat pill, who reacted, a notification).

The server lists what is on disk in the page's boot script
(`window.RX_ART`, `app.py` `_reaction_art`), and `index.html` reads every
reaction icon through `rxIcon`. A key whose files are missing falls back to
its drawn icon, so deleting a file never leaves a hole.

| key | name | from | why this one |
|---|---|---|---|
| like | Like | the HD pack, `03-reactions/like.png` (ART-HD, 2026-10-23) | Her HD repaint of the set B thumb, one rendering with the other six HD faces. Before: sheet 1 ("Glowing glass spirit reaction sheet-1.png"), row 1, column 1. |
| heart | Love | the HD pack, `03-reactions/heart.png` (ART-HD) | Her HD repaint. Before: sheet 1, row 1, column 2. |
| care | Care | sheet 1, row 3, column 1 | Only set B paints it. Each hand has a thumb and four fingers. |
| laugh | Laugh | the HD pack, `03-reactions/laugh.png` (ART-HD) | Her HD repaint. Before: sheet 1, row 2, column 2. |
| wow | Wow | the HD pack, `03-reactions/wow.png` (ART-HD) | Her HD repaint. Before: sheet 1, row 2, column 3. |
| sad | Sad | the HD pack, `03-reactions/sad.png` (ART-HD) | Her HD repaint. Before: sheet 1, row 3, column 2. |
| angry | Angry | the HD pack, `03-reactions/angry.png` (ART-HD) | Her HD repaint. Before: sheet 1, row 3, column 3. |
| celebrate | Celebrate | the HD pack, `03-reactions/celebrate.png` (ART-HD) | Her HD repaint. Before: sheet 1, row 1, column 3. |
| clap | Applaud | sheet 1, row 2, column 1 | Only set B paints it; nine fingertips show and the tenth is hidden behind the front hand, as a clap is drawn. The HD pack's clap is withdrawn. |
| sparkle | Star | set A, "Luminous fuchsia glass star-7.png" | Only set A paints it. |
| fire | Fire | set A, "Translucent coral flame emoji-8.png" | Only set A paints it. |
| idea | Idea | set A, "Honey amber glass idea bulb-9.png" | Only set A paints it. |

Every B pick came from sheet 1, so the nine shared one rendering of rim,
glass and scale (care and clap still do); sheet 2 repeats sheet 1 with small differences, and its
popper carries the stray line named above. No picture had an anatomy mistake.

How each cut was made (nothing repainted): a sheet is cut on its grid, at
the middle of each empty gutter; alpha under 8 of 255 is cleared, and so is a
faint pixel (alpha under 40) farther than 3 px from the solid art (alpha 64
and up), the halo an image tool leaves; an island under 60 source pixels is
a stray speck and is removed with its faint rim (confetti, sparkles and the
applause lines are hundreds to thousands of pixels and stay); her glass is
drawn at alpha 250 to 254 inside every shape, which is made fully opaque;
then the picture is trimmed to its subject and centred on a square with 4
percent padding on each side, resized with Lanczos on premultiplied alpha,
and saved as WebP at quality 95 with lossless alpha (method 6). The HD seven
were cut the same way from their single pictures (no grid). The twelve pairs
weigh about 415 KB together, the small set about 114 KB.
