# Welcome to BriteSide

This folder is the complete BriteSide project, traveling between Dove
(dove@brite.co) and Dylanne (dylanne.crugnale@brite.co). Whoever receives it
can set it up and RUN THE WHOLE PLATFORM on their own computer with Claude
Code - no GitHub, no cloud credentials, no coding experience needed.

BriteSide today is BriteCo's internal social platform: a live feed with
posts, reactions, comments and celebrations; groups, events, messages and
notifications; a team directory with an org tree; and the newsletter, which
editors now curate straight from the feed.

## How this handoff works

This copy is the newest BriteSide. If any part of it does not fit how your
own setup works (your backend, your services or the way your code is
organized), the copy is not changed to fit the older setup: bringing your
setup up to this copy is the first job for your Claude, and every step it
needs is in this file. The one exception is a mistake on our side: a file
that does not work on your computer, something we missed or got wrong, or a
setup step we forgot to tell your Claude. That is ours to fix, so tell the
person who sent you this zip and it will be put right.

## If you already have BriteSide

Your computer may already hold an earlier BriteSide folder (the copy sent on
9 September 2026). Bring it up to this one in six steps; Claude can do each
of them for you.

1. First stop BriteSide if it is running (close the window it runs in, or
   ask Claude to stop it).
2. Keep your own things: the `local-only` folder (your data and notes) and
   the `.env` file (your settings) inside your current `brite-side` folder.
   Copy both somewhere safe first. Never drag the new folder onto the old
   one and choose Replace: on a Mac that deletes the old folder's
   `local-only` and `.env` along with everything else, and on Windows it
   mixes the two, and leaves old files and old libraries among the new.
3. Rename the old folder `brite-side-old`, put this zip's `brite-side`
   folder where it was, and copy your `local-only` folder and your `.env`
   back into the new one.
4. Ask Claude to make a fresh virtual environment in the new folder and to
   install `requirements.lock` into it with
   `pip install --require-hashes -r requirements.lock`, as Step 4 says. This
   version uses five new libraries (cryptography, google-auth,
   opencv-python-headless, numpy and holidays) and newer releases of others
   that fix security faults, and an older virtual environment still starts
   the app, but without the face finder, the national holidays and those
   fixes, and nothing tells you so.
5. Add the twelve settings this version reads to your `.env`, each with the
   value `.env.example` gives it (what each one does is written beside it
   there). On your own computer they stay exactly like this:

   ```
   GOOGLE_HOSTED_DOMAIN=brite.co
   RATE_LIMIT_PROXY_HOPS=
   PUBLIC_BASE_URL=
   SESSION_MAX_DAYS=60
   DEV_LAN=
   LAN_HTTPS_PORT=
   BRITESIDE_DEV_USE_CLOUD=
   BRITESIDE_DEV_STORAGE=
   BRITESIDE_DRIVE_ID=
   YOUTUBE_API_KEY=
   PODCASTINDEX_API_KEY=
   PODCASTINDEX_API_SECRET=
   ```

6. Start the app as Step 4 says. On its first start it brings your data up
   to this version by itself, keeping a copy of your data file from just
   before, beside it: it removes the featured items an earlier version had
   copied from brite.co or from BriteCo's own social media accounts, and
   writes one job title (Senior Underwriter, Team Lead) with its comma.
   Your posts, people and everything else stay as they are.

For the live site, the settings and scheduled jobs this version needs are
under "Before the next deploy to Cloud Run" below.

## Step 1 - Save the folders in the right place

Unzip the one file you were sent. Inside are two folders:

- **`brite-side`** - the platform itself. Move this whole folder
  somewhere easy to find: `Documents\brite-side` on Windows, your home
  folder or `Documents/brite-side` on a Mac. On Windows keep it near the
  top like that: the folder's own path (`C:\Users\...\brite-side`) may be
  at most 85 characters, because Windows stops the library install at
  files whose whole path is longer than 259.
- **`extras`** - the demo data, the manual, the presentation gallery and
  the verifier. Keep it next to the project or anywhere you like; the
  optional steps below tell you when to reach into it.

Keep everything inside each folder together - don't pull individual
files out.

## Step 2 - Get Claude Code

1. Go to **https://claude.com/claude-code** and download the **desktop app**
   (easiest option - there are also terminal and VS Code versions).
2. Sign in with a Claude account (create one at claude.ai if you don't have
   one; Claude Code needs a paid plan).

## Step 3 - Open this project in Claude Code

Claude Code works on one folder at a time:

1. Open the Claude Code app. When it starts (or when you begin a new
   session), it asks which folder you want to work in.
2. Click **Open folder** / **Browse**, go to **Documents**, click the
   **brite-side** folder *once* so it's highlighted, then click
   **Select Folder** (or **Open**).

**How to know it worked:** ask Claude *"What files are in this folder?"* -
if it lists things like `START-HERE.md` and `app.py`, you're in the right
place.

## Step 4 - Run the whole platform locally

**What your computer needs.** On each of these, every library installs from a
ready-made file, so nothing has to be built from source:

- A Mac with Apple silicon, or an Intel Mac, on macOS 13 (Ventura) or later;
  or a Windows 10 or 11 PC with an Intel or AMD processor. A Windows 11 PC
  with an Arm processor works too with the 64-bit Python ("Windows installer
  (64-bit)"), never the ARM64 one.
- Python 3.9 to 3.13, the newer the better (of the 3.9 ones, 3.9.2 or
  newer: 3.9.0 and 3.9.1 are too old for the libraries): a newer one takes
  newer releases
  of many of the libraries. With none on the computer yet, install
  Python 3.13 from python.org's Downloads page (on Windows, tick "Add
  python.exe to PATH"). The big button on that page gives a newer Python
  than BriteSide can use. On a Mac take a 3.13 release from the list
  further down that page; on Windows take this file:
  https://www.python.org/ftp/python/3.13.17/python-3.13.17-amd64.exe
  A window that was already open, Claude's too, does not find the new
  Python until it is closed and opened again; until then Claude uses its
  full path, `AppData\Local\Programs\Python\Python313\python.exe` in your
  own user folder. A Mac has one of its own too: the Mac's own `python3`
  is Python 3.9, and BriteSide runs on it as well. The first time it is used,
  macOS may offer to install Apple's command line tools: say yes. Nothing
  else is needed (no Homebrew).
- Not Python 3.14 or later yet: some libraries have no ready-made file for
  them, so the install would have to build them from source. Claude checks
  `python3 --version` first (`py --version` on Windows), and if it says 3.14
  or later, installs Python 3.13 beside it, or on a Mac uses the Mac's own
  `/usr/bin/python3`.

Paste this as your first message and Claude does the rest:

> Read START-HERE.md. Then set this project up to run locally: create a
> Python virtual environment, install requirements.lock into it with
> pip install --require-hashes -r requirements.lock, create a folder
> named local-only in the project root, copy .env.example to .env and in
> the .env set DEV_AUTH_MODE=true and give FLASK_SECRET_KEY any local
> value. Do not put any real API keys or secrets in it. Then start app.py
> and open http://localhost:5002 in my browser.

`requirements.lock` holds the exact version of every library, each one
checked against its published fingerprint, so one Python on one kind of
computer always gets the same versions. The whole app was run and tested on
a Mac on the sets for Python 3.13, for Python 3.11, the one the live site
runs, and for the Mac's own Python 3.9. `requirements.txt` is the short human
list it is made from.

If the terminal prints a few warnings while starting (about OpenSSL,
Python versions, or features "not configured"), that is normal on the Mac's
own Python 3.9 - the app is telling you which cloud features are off, not
that anything is wrong. If they bother you, ask Claude to use Python 3.11,
3.12 or 3.13 from python.org for the virtual environment (never 3.14 or
later yet).

BriteSide opens at http://localhost:5002 as you, **Dylanne Crugnale**, an
editor. To see it as anyone else, use the **Local testing** box at the foot
of the side menu (Dove, a contributor, or **Anyone...** on the roster), or
open http://localhost:5002/dev/login. Everything runs: the feed, reactions,
comments, messages, groups, events, notifications, the directory and org
tree, settings, and the editor tools, the newsletter builder's saved drafts,
**Build it for me**, its archive and its preview included.

Your copy opens at http://localhost:5002 (http://127.0.0.1:5002 is the
same) and at no other name, so a page on another website that points at
your computer, or a tunnel, gets one line saying so and nothing else. It
answers only your computer. To test on a phone, set `DEV_LAN=true` in
`.env` and start app.py again: the server then listens on your Wi-Fi, and
anyone on that Wi-Fi can open the sign-in page and pick any seat, so turn
it on only on a network you trust, and never in a container or behind a
proxy or a tunnel. A phone opens the address the server prints, or your
computer's own name ending in .local.

All data stays on your machine, in `local-only/.devdata-app.json` and,
beside it, in `local-only/.devdata-app.json.storage/` (photos, videos, saved
drafts and issues). That holds even on a computer signed in to Google: the
local server only reaches the real Google Cloud when
`BRITESIDE_DEV_USE_CLOUD` in `.env` names a service, and the terminal prints
which data file it uses when it starts.

Three things do reach the internet from your local copy, and none of them
ever reaches brite.co or one of BriteCo's own social media accounts:

- **The featured shelf's robot** follows public news, the jewelry and
  insurance trade press's own feeds and Apple's podcast search, asking each
  at most once a minute under the name `BriteSideBot/1.0`, and adds what it
  finds to the shelf. `FEATURED_FEEDS=off` in `.env` stops it.
- **A link an editor adds to the newsletter's media box** (an article or a
  YouTube video) is read once, from the article's own page or from YouTube,
  to fill in its title and picture.
- **The BritePulse feedback button**, which BriteSide has had from the
  start, loads from the BritePulse service each time BriteSide is opened
  and tells it the person you are signed in as.

The server looks after itself while you work. It reloads when a file
changes, and if you save a file with a mistake in it, it stops and waits:
save the fix and it starts again on its own. If a setting in `.env` is
missing or wrong, it does not start: the terminal prints one line that
begins `[FATAL] BriteSide refuses to start` and says what to set, and
app.py ends there. Put that setting right in `.env`, then start app.py
again.

**Optional - start with the demo content:** `extras/demo-data/` holds
TWO data stores, and they matter:

- `.devdata-app.json` (a hidden file - note the leading dot) is the
  living mock store: the same world Dove's own copy shows on the day this
  zip was made, a full year of realistic office activity across every
  feature, so the platform opens looking alive. Copy this file
  into the project's `local-only` folder (create the folder first if it
  is not there yet), keeping its exact name, BEFORE starting the app. If
  the zip also holds a folder named `.devdata-app.json.storage` or
  `.devdata-app.json.featured-media` beside it (that world's own photos,
  saved drafts and featured pictures), copy it beside the file, keeping its
  name too.
- `devdata-clean-for-live.json` is the opposite: every collection empty,
  the store you would start the REAL deployment from. On its first start
  the app fills in its built-in roster (the 52 people in
  `config/briteside_config.py`) so someone can sign in, and it makes
  one group for each department the first time the groups are opened; the
  Google roster sync keeps the people current from then on. Nobody's
  posts, messages or other content are ever added; only the featured shelf
  fills itself from the web, as described above, unless
  `FEATURED_FEEDS=off`. To rehearse a clean launch, copy it into
  `local-only` renamed to `.devdata-app.json` instead.

Two things to know. There is deliberately NO reset button inside the
app - resetting is simply copying your chosen pristine file from
`extras/demo-data/` over `local-only/.devdata-app.json` again while the
app is stopped (the folder `local-only/.devdata-app.json.storage` holds the
photos and drafts your copy has made since; delete it then to lose those
too). And if you change how data is shaped (a new field, a
renamed collection), apply the change to BOTH stores in `extras`, so the
demo world and the clean launch store never drift apart.

**Optional - read or show off the product:** `extras/` also holds
`MANUAL.html` (the complete manual - double-click it, screenshots
included) and a `presentation/` folder: a gallery of every corner of the
platform, captured from the live app, ready to walk anyone through.

**Optional - prove it all works:** `extras/verify/smoke_e2e.py` is the
proof (keep it beside the two files it reads there, `route_matrix.json` and
`devdata-mock-everything.json`). It walks the demo content, so copy the
demo store in first, as above. With the app running, ask Claude to run it
from this project folder with the project's Python. Your copy keeps its
files beside its data, so the whole suite runs, and it puts them back as it
found them. It walks every route of the app as each role and must end with
`0 failures` (the call count grows as the product does - it prints its own
total), and it proves the data is left byte for byte as it found it.

Only the true cloud features stay quiet without real credentials (real
email sending, Slack posting, Google sign-in and the BigQuery roster sync),
and that is deliberate. Never put real keys in a local `.env`.

**Before the next deploy to Cloud Run:** FLASK_SECRET_KEY and JOB_SECRET
must both be set on the Cloud Build trigger (`_FLASK_SECRET_KEY` and
`_JOB_SECRET`), and FLASK_SECRET_KEY must be at least 32 characters
(`python3 -c "import secrets; print(secrets.token_hex(32))"` makes one,
`py -c` in place of `python3 -c` on Windows),
because a new revision with either one blank, or a shorter key, refuses to
start and says why in its log, and the old revision keeps serving;
SESSION_MAX_DAYS is optional, the days a sign-in lasts before Google is
asked again, 60 unless set, from 1 to 365.

**The settings this version added, for the live site.** The twelve are new
since the copy sent on 9 September 2026; every other setting is as it was,
and `.env.example` explains each one.

- Set when they apply: `PUBLIC_BASE_URL` (the site's one address, such as
  `https://briteside.brite.co`; set it on the service once the address is
  known), `GOOGLE_HOSTED_DOMAIN` (only if BriteCo's Google Workspace is not
  registered as brite.co, as the next part says) and `BRITESIDE_DRIVE_ID`
  (the event photo folders, below).
- Optional: `SESSION_MAX_DAYS` (above), `YOUTUBE_API_KEY`,
  `PODCASTINDEX_API_KEY` and `PODCASTINDEX_API_SECRET` (the featured
  searches, below), and `RATE_LIMIT_PROXY_HOPS`: leave it blank on Cloud
  Run, where it counts the one proxy Cloud Run puts in front of the app for
  the write limiter's log lines, or set it to 2 when the service sits behind
  a Google load balancer.
- Never set on the service, since they belong to a local copy only:
  `DEV_LAN`, `LAN_HTTPS_PORT`, `BRITESIDE_DEV_USE_CLOUD` and
  `BRITESIDE_DEV_STORAGE` (and, as before, `DEV_AUTH_MODE` stays `false`
  there).

**The deploy, step by step.** Set `_FLASK_SECRET_KEY` and `_JOB_SECRET` on
the Cloud Build trigger (and `_EDITOR_EMAILS` when the editors are not
Dylanne and Dove: it may name several, separated by commas), and on the
service any setting above that applies, then run the trigger. Check the new revision before anyone is told: its log
holds no `[FATAL]` line, `https://<service>/health` answers 200, signing in
works and a picture opens. If a check fails, send every visit back to the
revision before it: `gcloud run revisions list --service the-briteside --region us-central1`
names it, and
`gcloud run services update-traffic the-briteside --region us-central1 --to-revisions=<the revision before>=100`
does it at once. Three Cloud Scheduler jobs keep the site running, each
calling `POST https://<service>` with the header `X-Job-Secret: <JOB_SECRET>`:
`/api/jobs/sync-users` every night, and `/api/jobs/drive-sync` and
`/api/jobs/featured-sync` every minute (both explained below).

**The live server's memory:** this deploy gives the service 2 GiB of memory
by itself (`--memory=2Gi` in `cloudbuild.yaml`; the copy you were sent in
September named none, so yours runs at Cloud Run's 512 MiB unless someone
set more by hand), so there is nothing to set. Leave it at 2 GiB, and leave
the `MALLOC_ARENA_MAX=2` line in the `Dockerfile`: in tests with half that
memory the server cut off most of the photos and videos sent, and without
that line 2 GiB is not enough. It costs more only while the server is
working on requests. If someone lowered the service's CPU below 1, put it
back to 1 before the deploy, or Google refuses the deploy and the old
revision keeps serving.

**Also before that deploy (security part two):** sign-in now takes only an
account of BriteCo's Google Workspace whose address Google has verified (the
ID token's `hd` must be `brite.co`); if the Workspace is registered under
another domain, set GOOGLE_HOSTED_DOMAIN to it on the service first, or
nobody can sign in. The write limiter keeps small counters in the Firestore
collection `rate_counters`: turn on a TTL policy for them with
`gcloud firestore fields ttls update expires_at --collection-group=rate_counters --enable-ttl`.

**At go-live, the one setting to change on the bucket (photos and files for
signed-in people only):** BriteSide no longer makes any bucket public. Every
photo, video and roster face opens only for someone signed in with a BriteCo
account, through BriteSide itself (`/api/media/file/`), and a sent
newsletter's pictures open in any inbox through their own signed addresses
(`/email-art/photo/`). Once the new revision is serving, take the public's
access off the media bucket (`GCS_MEDIA_BUCKET`, or `brite-side-drafts` when
that is blank): in the Cloud Console's Cloud Storage, open the bucket's
Permissions and remove every `allUsers` principal (and `allAuthenticatedUsers`
if there is one), or run
`gcloud storage buckets remove-iam-policy-binding gs://<media bucket> --member=allUsers --role=<each role it holds>`.
Then confirm a picture still opens in BriteSide and in a test send of the
newsletter, and that `curl -I https://storage.googleapis.com/<media bucket>/<any file>`
(`curl.exe -I` in Windows PowerShell)
answers 403; the boot log warns while any bucket of BriteSide's is still
public. An issue mailed before this step points at the bucket itself, so its
pictures stop loading in inboxes once the bucket is private; every issue sent
from then on keeps its pictures. Those addresses are signed with
FLASK_SECRET_KEY, so keep that key as it is: a new key stops the pictures of
every issue already sent.

**BriteCo around the web, live (featured items):** the featured shelf now
fills itself with features of BriteCo and its people across the web, never
a page of brite.co, with no key and no AI: leave `FEATURED_FEEDS` blank.
It follows Google News (BriteCo with the jewelry and insurance words, and
every person on the roster with BriteCo), the jewelry and insurance trade
press's own feeds and Apple's podcast search, each asked again at most a
minute apart by a robot that names itself (`BriteSideBot/1.0`, with no
contact line) and obeys robots.txt; it never requests anything from
brite.co or from BriteCo's own social media accounts, so BriteCo's visit
stats are untouched. On Cloud Run two things make it real time:
1. A Cloud Scheduler job that calls `POST https://<service>/api/jobs/featured-sync`
   every minute with the header `X-Job-Secret: <JOB_SECRET>` (the same
   secret as the Drive sync), because Cloud Run sleeps between requests.
2. `PUBLIC_BASE_URL` set on the service: a publication whose feed names a
   public WebSub hub then pushes its new pieces the moment they are
   published.

Its pictures are copied once into the media bucket (`GCS_MEDIA_BUCKET`,
under `media/featured/`), never loaded from their source on a view. On
the first boot of this version the app removes, by itself, the featured
rows an earlier version had copied from brite.co or from BriteCo's own
social media accounts.

Optional, free keys switch on two more searches: `YOUTUBE_API_KEY` (a
YouTube Data API key: others' videos about BriteCo, every 20 minutes,
inside the free daily quota) and `PODCASTINDEX_API_KEY` with
`PODCASTINDEX_API_SECRET` (podcast episodes about BriteCo and its people).
Google Alerts feeds need an account owner: create the alerts with
"Deliver to: RSS feed" and put their feed addresses in `FEATURED_FEEDS`
(comma-separated).

BriteCo's own social media accounts (its YouTube channel, its Pinterest
board, its Facebook Page, its Instagram, its LinkedIn page, its TikTok and
its X account) are never read, stored or linked: BriteCo tracks their
visits as it tracks brite.co's, so by the requirement of 2026-11-15 BriteSide
never opens them, and there is nothing to connect for them. A piece one of
them published is never featured, wherever it is found.

**Event photo folders, live:** every event can keep its photos in a folder
of BriteSide's shared drive on Google Drive. Set `BRITESIDE_DRIVE_ID` on
the service to that shared drive's id (the last part of its address,
`drive.google.com/drive/folders/<id>`) and add the service's own account to
the shared drive as a Content manager; no key file is needed. Then a second
Cloud Scheduler job calls `POST https://<service>/api/jobs/drive-sync`
every minute with the header `X-Job-Secret: <JOB_SECRET>`, so Drive and
BriteSide stay in step even when nobody has an event open.

## Step 5 - Make your changes

Tell Claude what you want in plain English. This is your own local copy, so
you can't break anything for anyone else - experiment freely, and ask
Claude to show you any page in the browser as you go.

## Step 6 - Send your changes back

When you're done, paste this into Claude Code:

> I'm finished with my changes. Zip up this entire project folder so I can
> send it back. Name it brite-side-back-YYYY-MM-DD.zip with today's date,
> save it to my Desktop, and exclude any local-only folder, any .git
> folder, any .claude folder, any __pycache__ folders, any .DS_Store
> files, any .env file, any .lan-ca folder and any virtual environment
> folder (.venv, venv, env or any other folder holding a pyvenv.cfg).
> Then tell me exactly where the zip is.

Then send the zip back to whoever sent you this one (if your email says
the file is too large, share it from Google Drive instead). Send the whole
zip even if you only changed a few things - both sides have tools that
spot exactly what changed.

**Never send a `.env` file or a `.lan-ca` folder** - the `.env` holds your
local settings, and the `.lan-ca` folder holds the private key of the
certificate your own computer made so your phone can install BriteSide.
Both stay with you; the zip instruction above leaves them out, along with
the virtual environment, which is large and is made again from
`requirements.lock` on any computer.

## If you get stuck

Ask Claude Code - really. "I'm not technical, explain what just happened"
or "undo my last change" both work. And the person who sent you this zip
is one message away.

One thing that looks wrong and is not: a phone or computer that installed
BriteSide as an app keeps the icon it was installed with. Remove the app
and add it again to see the new logo.
