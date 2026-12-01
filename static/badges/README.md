# The 25 achievements (their art and their manifest)

BriteSide's achievements are 25 pieces, each one small glass object with a light inside, in five families (the colour of
the glass says the family). Each grows through five steps, the same five for every piece so they are learned once:
First light, Glow, Crystal, Opal and Radiant (Settled in too: its five are its five first steps). Required 2026-10-12:
25 achievements in all, each with its tiers, the existing ones included; so the five ladders of D79-39 and their 41 medals are gone; the 25 carry their counts on.

Everything in this folder is written by one tool on Dove's Mac, `local-only/tools/badge_art.py`, the 25's one home
(their names, families, deeds, the thresholds of their steps, and the drawing of every object at every step); the zip
for Dylanne carries what it wrote, never the tool:

    local-only/.venv/bin/python local-only/tools/badge_art.py            writes this folder
    local-only/.venv/bin/python local-only/tools/badge_art.py --sheet F  writes a review sheet of all 25 at five steps

Never edit these files by hand: the tool rewrites them every time it runs (and removes any SVG it no longer writes),
so a change goes into the tool on Dove's Mac.

## The files

- `<key>-<n>.svg`: one object at step n (1 to 5), 125 in all, each a NEW OBJECT of its
  achievement (the 2026-10-16 tiers ruling: five objects, never one object with more trim). Each is drawn on one stage,
  viewBox 0 0 240 250 with the floor at y 208 and the centre at x 120, so the five steps stand on one floor at one scale
  (the cabinet's ladder), and carries `data-fit="x y w h"`, its own box plus 14 units of air, the viewBox it takes where it
  stands alone (the grid, the profile's box, the chip). The group that carries the First light piece's motif inside a
  later object has `data-motif`. Each has a `<title>` naming it ("Picture this, Crystal"). Every id in it starts with
  `ACHP`, a placeholder the app replaces with a prefix of its own each time it puts the object on a page, so two objects
  never share an id. The groups the motion uses carry `o-*` classes (the stage: o-halo, o-floor, o-back, o-obj, o-front;
  a piece: o-glass, o-core, o-fire, o-glint; Radiant: o-float, the part that floats on its column of light, o-crown, and the
  act's light: o-road, o-path, o-beams, o-throw, o-jet, o-arc, o-ring, o-bell, o-rise, o-firefly, o-ship and their kin);
  the app's stylesheet moves them.
- `ladders.json`: the manifest the server reads and serves at `/api/media/achievements`:
  `{version: 2, rev, steps, families: [{key, name, colour, ink, well}], achievements: [{key, name, family, object, deed,
  how, unit: [one, many], own_only, steps: [{n, name, at, art, line, object_name, fit, heart, ms}]}]}`: `object_name`
  is the object at that step ("The cottage"), `fit` its data-fit box, and from step 2 `heart` ([scale, dx, dy], where the
  held piece settles inside the new object as the step-up plays) and `ms` (the step-up's length: 1100, 1600, 2200, 3000). `rev` changes whenever any object's drawing
  changes, so the browser can keep the art for a year and still never show an old one.

The app reads the art through `/api/media/achievements/art?s=<stem>,<stem>&v=<rev>` (any set of objects in one
compressed answer) and, for one object as an image, `/api/media/badge/<key>-<n>.svg`.

## The 25

| Family | Achievement | The object | Steps (First light to Radiant) |
|---|---|---|---|
| Sharing your work (aqua) | Speaking up | a drop of light on a nib | 1, 10, 30, 75, 150 posts |
| | Picture this | a lens | 1, 10, 40, 100, 250 photos |
| | Good question | a keyhole | 1, 3, 8, 18, 35 questions |
| | In print | an open book | 1, 3, 6, 12, 24 features in the newsletter |
| | On the stand | a microphone | 1, 3, 6, 12, 25 posts at the Friday Stand |
| Talking together (azure) | Joining in | a chair | 1, 10, 40, 120, 300 comments on colleagues' posts |
| | Back and forth | a loop that never ends | 1, 4, 10, 20, 40 colleagues you trade replies with |
| | Good answer | a lighthouse | 1, 5, 15, 35, 70 colleagues' questions answered |
| | Wide circle | a ring of lights | 3, 10, 20, 35, 50 colleagues you talked with |
| | Across teams | a bridge | 2, 4, 6, 8 departments, then every department |
| Cheering each other on (rose) | Bright sparks | a globe of sparks | 1, 10, 40, 120, 300 reactions to colleagues' posts |
| | Well deserved | a wreath holding one light | 1, 5, 15, 40, 100 shout-outs |
| | Best wishes | a candle in its holder | 1, 6, 20, 50, 100 wishes on birthdays and work anniversaries |
| | Warm welcome | a home with its doorway lit | 1, 3, 8, 15, 25 new colleagues welcomed |
| | First cheer | a new shoot | 1, 3, 7, 14, 28 colleagues' first posts cheered |
| Being there (violet) | Showing up | a ticket | 1, 3, 8, 16, 30 gatherings |
| | Gather round | a campfire | 1, 2, 5, 10, 18 gatherings organised for your club |
| | Memory keeper | a jar of lights | 1, 6, 20, 50, 110 photos in gatherings' albums |
| | Found your people | a club's banner | 1, 2, 3, 5, 8 clubs |
| | Come on in | a lantern | 1, 4, 9, 17, 30 new club members welcomed |
| Making it home (deep blue) | Settled in | a lamp | 1, 2, 3, 4, 5 first steps (a photo, a cover, the tour, a hello, a post shared with a club) |
| | Every room | a compass star | 2, 4, 6, 7, 8 parts of BriteSide |
| | Week by week | a flight of steps | 4, 12, 26, 52, 104 weeks taking part (never needing to be in a row) |
| | Bright idea | a prism | 1, 3, 6, 12, 25 ideas (only you ever see this one) |
| | Years together | an hourglass | 1, 2, 3, 5, 10 years at BriteCo |

## The steps: five objects

Each step is a different kind of object, the same grammar for all 25 (the materials ride along):

1. First light, the piece: today's drawing, one small object of clear lit glass on a plain polished gold foot, a bead on top.
2. Glow, the grown piece: the object in its grown-up form, a new silhouette of the same thing (the house becomes the
   cottage, the lens the camera), a beaded gold foot or a gold mount, a soft light behind.
3. Crystal, the set: the thing with its first companions or multiplied (the lane of three houses, the camera on its
   tripod), cut crystal, a wide beaded foot, the prism pool on the floor and sparkles on the facets.
4. Opal, the scene: a place made of the thing (the village square, the gallery), opal glass with the family's own fire on
   a terrace of opal, motes of light in the air.
5. Radiant, the monument: a landmark made of the thing (the town on its hill, the projection) on a three-tier gold dais,
   one part floating on a column of light, rays behind its summit and its own act drawn in light.

The family colour is the glass at every step, and the First light piece is inside every later object (the house at the
foot of the hill town, the lens as the projector's lens). Every pair of neighbouring steps differs in silhouette at 40 px.
The 125 objects' names are `OBJECT_NAMES` in the tool.

No colour in any object sits in the banned band, hue 55 to 168 (uicheck's ACH law scans every colour each file draws), and no
rendered pixel does either: the teal and blue families' light is white where it meets their glass, and their gold sits on a
navy seam.
