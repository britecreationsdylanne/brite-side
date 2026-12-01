"""Face DETECTION, never recognition (D84 spec 7.1 and 22, FD-1; Required
2026-10-21).

Where faces sit in a photo or a video, found on the server at the one upload
door (POST /api/upload-media), with OpenCV's YuNet detector
(models/face_detection_yunet_2023mar.onnx, MIT, its licence beside it in
models/LICENSE-yunet.txt, its sha256 pinned below). What is kept is a list
of rectangles on media_index/{sha256}.faces, with face_count beside it:

    [{'b': [x, y, w, h], 's': score}]            a still photo
    [{'b': [x, y, w, h], 's': score, 't': sec}]  a video or a moving picture

on the STORED file's pixels. The detector's five landmark points are dropped
inside _frame_boxes and never leave it; nothing here computes, keeps or
compares a face print, a template or an embedding, and the source scan of
the smoke test (FACE-PRINT) fails the tree if a recogniser ever appears in
it. A face under 24px is found and kept too (the lineup groups the small
faces, spec 15.5), never dropped.

A video and an animated picture are scanned at their first frame and then
one frame a second, at most 30 frames, each frame's rectangles carrying its
time in seconds. A picker GIF or sticker is not an upload and never reaches
this module.

Every scan is bounded (the D84-B1 security review of 2026-11-15, F1 to F3
and F6, and its named verify, d84b3), and a file a bound stops is never half
read: it answers None, the upload goes on and the file counts as one never
read for faces.
  - A frame of more than SCAN_MAX_PIXELS (3840 x 2160) is not read, by the
    header before any decode; a still whose header Pillow cannot read is
    not read either (never decoded whole to find its size).
  - A GIF's canvas and frames are read from its blocks before Pillow opens
    it (gif_canvas, walked as Pillow walks them), since Pillow grows a GIF's
    canvas whenever a later frame passes its header: a canvas grown past
    SCAN_MAX_PIXELS or more than SCAN_MAX_STEPS frames is not read, and the
    canvas is checked again after every frame Pillow moves to.
  - An animated picture is walked at most SCAN_MAX_STEPS frames within
    ANIM_BUDGET_S, each sampled frame detected as it is decoded (shrunk to
    MAX_SIDE), so only its rectangles are kept, never a list of frames.
  - A video is read in a child process (_video_child_run): its address space
    limited to VIDEO_MEMORY where the kernel holds the limit (Linux, the
    deploy's), its own resident size watched against the same number
    everywhere (on Linux the child's own peak since its start, VmHWM, never
    ru_maxrss, which begins at its worker's peak there and once stopped
    every video after a worker had passed VIDEO_MEMORY: LIVE-MEM-2 in the
    register, fixed 2026-12-01), killed with everything it started at
    VIDEO_BUDGET_S, and each frame detected as it is read.
  - A frame keeps at most MAX_BOXES_FRAME faces and a file MAX_BOXES_FILE; a
    file past either is not read (never a list that leaves a found face out).
  - A process keeps at most SCANS_AT_ONCE detectors (_detector_take: a pool
    that a scan takes one from inside its turn and gives it back to when it
    ends; a detector keeps its working memory, about 54 MB at 1200 x 800 and
    120 MB at 1600 x 1600 measured on 2026-11-15, so one a thread would
    multiply by the deploy's 8 threads a worker), and at most SCANS_AT_ONCE
    whole-file scans run in a process; a scan that waits SCAN_WAIT_S for a
    turn answers None ('busy') and the file waits for the backfill. A video
    also needs the server's one video turn (_video_turn: a lock every worker
    process of this app shares), so one video child at a time holds its
    768 MB: measured in the built image on 2026-11-28 (D84-IMAGE), a child
    reading a 10 s 3840 x 2160 clip peaked at 353 MiB resident in H.264 and
    452 MiB in HEVC, and four at once (two scans in each of the two workers)
    would take 1,411 to 1,809 MiB of the deploy's 2 GiB (cloudbuild.yaml),
    where the two workers alone peaked at up to 1,028 MiB each.
  - 'out of memory' (the video child past its limit, or ended by the
    kernel) is not a reason a file is never read again: in the built image
    on arm64 the child's address space reached 647 MiB of its 768 at most
    (a 4K HEVC clip, D84-IMAGE), and until it is measured on the deploy's
    own amd64 a limit set too tight costs a retry by the backfill, never
    the file.

Fails soft: a server without OpenCV (a receiver who has not installed the
requirement yet) or without the model answers None, the upload goes on,
and the log says why once."""
import hashlib
import json
import os
import queue
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time

from backend.common import own_storage_url

_WINDOWS = os.name == 'nt'   # no fcntl, resource, killpg or SIGKILL there (a receiver's own computer)
MODEL_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          'models', 'face_detection_yunet_2023mar.onnx')
MODEL_SHA256 = '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4'
SCORE_MIN = 0.6          # YuNet's own default confidence
NMS = 0.3
TOP_K = 5000             # YuNet's candidates before its own NMS; what a frame KEEPS is MAX_BOXES_FRAME
MAX_SIDE = 1600          # a stored photo is at most this; a larger frame is scaled down for the pass, the boxes back up
MAX_FRAMES = 30          # a video: the first frame, then one a second, at most 30
SMALL_FACE = 24          # spec 15.5: under this many pixels a face is a small face (grouped, never dropped)
# the D84-B1 security review (F1 to F3, F6): the bounds every scan holds
SCAN_MAX_PIXELS = 3840 * 2160      # a frame (a video's, an animation's canvas, a still) larger than 4K UHD is not read
SCAN_MAX_STEPS = 300               # an animated picture: at most this many frames walked
ANIM_BUDGET_S = 10.0               # an animated picture is read within this, or not at all
VIDEO_BUDGET_S = 20.0              # a video's child process is killed at this, and the video is not read
VIDEO_MEMORY = 768 * 1024 * 1024   # the video child's address space (and its watched resident size)
MAX_BOXES_FRAME = 100              # a frame with more faces than this is not read
MAX_BOXES_FILE = 1000              # a file with more rectangles than this is not read
SCANS_AT_ONCE = 2                  # whole-file scans running at once in one process
SCAN_WAIT_S = 5.0                  # how long a scan waits for its turn (and a video for the server's) before answering None ('busy')
# A file not read for one of these reasons stays unread (media_index faces_unread, faces_unread_why), so the
# backfill never fetches it again; one of RETRY_LATER keeps neither and waits for the backfill: 'off' (no finder on
# this server), 'busy' (no turn free) and 'out of memory' (the named verify of d84b2, N2: until the video child's
# address space is measured on the deploy's amd64 too, a limit set too tight costs a retry, never the file).
UNREAD_FOR_GOOD = ('too large', 'too many frames', 'too many faces', 'took too long', 'unreadable')
RETRY_LATER = ('off', 'busy', 'out of memory')

_init_lock = threading.Lock()      # held only while the model is read and checked, once a process; never by a scan
_model = {'buf': None, 'why': None, 'said': False}
_scans = threading.BoundedSemaphore(SCANS_AT_ONCE)
# The detectors of this process (the named verify of d84b2, N1): at most SCANS_AT_ONCE are ever made, each idle one
# waits here, and a scan takes one inside its _scans turn and gives it back before the turn ends, so every detector
# is either here or with a scan that holds a turn.
_pool = queue.LifoQueue()
_pool_made = [0]
_pool_lock = threading.Lock()


class _Unread(Exception):
    """A bound stopped the scan: the file is not read (why says which)."""

    def __init__(self, why):
        Exception.__init__(self, why)
        self.why = why


def _say(msg):
    try:
        print(msg, flush=True)
    except Exception:
        pass


def _model_bytes():
    """The model's bytes, read and checked against MODEL_SHA256 once a
    process; None with the reason kept (and logged once) when the library or
    the model is missing or the model's bytes are not the pinned file. Every
    detector is made from these bytes, never from the file again."""
    if _model['buf'] is not None or _model['why']:
        return _model['buf']
    with _init_lock:
        if _model['buf'] is not None or _model['why']:
            return _model['buf']
        try:
            import cv2  # noqa: F401  (opencv-python-headless)
        except Exception as e:
            _model['why'] = 'OpenCV is not installed (%s)' % e
        else:
            try:
                with open(MODEL_FILE, 'rb') as fh:
                    raw = fh.read()
                digest = hashlib.sha256(raw).hexdigest()
                if digest != MODEL_SHA256:
                    _model['why'] = 'the face model is not the pinned file (sha256 %s)' % digest
                else:
                    _model['buf'] = raw
            except Exception as e:
                _model['why'] = 'the face model could not be read (%s)' % e
        if _model['why'] and not _model['said']:
            _model['said'] = True
            _say('[FACES] detection is off: ' + _model['why'])
        return _model['buf']


def _new_detector():
    """A new YuNet made from the checked model's bytes; None when detection is
    off or OpenCV refuses to make one (logged)."""
    raw = _model_bytes()
    if raw is None:
        return None
    import cv2
    import numpy as np
    try:
        return cv2.FaceDetectorYN.create('onnx', np.frombuffer(raw, np.uint8), np.zeros(0, np.uint8), (320, 320),
                                         SCORE_MIN, NMS, TOP_K)
    except Exception as e:
        _say('[FACES] a detector could not be made (non-fatal): %s' % e)
        return None


def _detector_take(deadline):
    """A detector for one scan, taken inside its _scans turn (the named verify
    of d84b2, N1: a detector keeps its working memory for its life, so a
    process keeps SCANS_AT_ONCE of them, never one a thread): an idle one
    from the pool, else a new one while fewer than SCANS_AT_ONCE exist, else
    the next one given back before `deadline` (time.monotonic()). None when
    detection is off; raises _Unread('busy') when none came free in time.
    Give it back with _detector_give before the turn ends."""
    try:
        return _pool.get_nowait()
    except queue.Empty:
        pass
    with _pool_lock:
        make = _pool_made[0] < SCANS_AT_ONCE
        if make:
            _pool_made[0] += 1
    if make:
        det = _new_detector()
        if det is None:
            with _pool_lock:
                _pool_made[0] -= 1
        return det
    try:
        return _pool.get(timeout=max(0.0, deadline - time.monotonic()))
    except queue.Empty:
        raise _Unread('busy')


def _detector_give(det):
    if det is not None:
        _pool.put(det)


def available():
    return _model_bytes() is not None


# Review R5 (spec 7.1: "picker GIFs and stickers are not uploads and are never scanned"): a GIF picked from the GIF
# search is stored by /api/media/gif-import under this file-name prefix. The D84-B1 security review (F4): the address
# alone decides nothing until it is one of OUR bucket addresses that matches the whole of PICKED_GIF_RE (no query,
# no fragment, the name gif-import mints and nothing else).
PICKED_GIF_PREFIX = 'tenor-'
PICKED_GIF_RE = re.compile(r'https://storage\.googleapis\.com/[^/?#]+/media/\d{4}-\d{2}/tenor-[0-9a-f]{32}\.gif')


def is_picked_gif(url):
    """True for a GIF the GIF search stored (gif-import), never a person's own upload."""
    return isinstance(url, str) and own_storage_url(url) and PICKED_GIF_RE.fullmatch(url) is not None


def counts_as_photo(url):
    """True for an address the photo walls treat as a photo or a video: every
    one of our bucket addresses unless it is a picked GIF by the whole rule
    above, and any other address unless it is a sticker (the app's own art,
    backend/feed.py _is_sticker_url) (security review F4)."""
    if not isinstance(url, str) or not url.strip():
        return False
    if own_storage_url(url):
        return not is_picked_gif(url)
    from backend.feed import _is_sticker_url   # the sticker rule's one home
    return not _is_sticker_url(url)


def _frame_boxes(det, frame, t=None, full=None):
    """The rectangles of one BGR frame: [x, y, w, h] on the pixels of the
    picture it stands for (full = its (width, height) when the frame was
    shrunk from it, else the frame's own), clipped to it, with the score.
    More than MAX_BOXES_FRAME faces is a frame not read (_Unread). The
    landmarks YuNet returns in columns 4 to 13 are never read out of here."""
    import cv2
    h0, w0 = frame.shape[:2]
    if not w0 or not h0:
        return []
    fw, fh = full or (w0, h0)
    if max(w0, h0) > MAX_SIDE:
        s = MAX_SIDE / float(max(w0, h0))
        frame = cv2.resize(frame, (max(1, int(round(w0 * s))), max(1, int(round(h0 * s)))), interpolation=cv2.INTER_AREA)
    h1, w1 = frame.shape[:2]
    det.setInputSize((w1, h1))
    _n, found = det.detect(frame)
    if found is None:
        return []
    if len(found) > MAX_BOXES_FRAME:
        raise _Unread('too many faces')
    sx, sy = fw / float(w1), fh / float(h1)
    out = []
    for row in found:
        x, y, w, h, s = (float(row[0]) * sx, float(row[1]) * sy, float(row[2]) * sx, float(row[3]) * sy, float(row[-1]))
        x0, y0 = max(0, int(round(x))), max(0, int(round(y)))
        x1, y1 = min(fw, int(round(x + w))), min(fh, int(round(y + h)))
        if x1 - x0 < 2 or y1 - y0 < 2:
            continue
        box = {'b': [x0, y0, x1 - x0, y1 - y0], 's': round(s, 3)}
        if t is not None:
            box['t'] = round(float(t), 2)
        out.append(box)
    return out


_GIF_BLOCK = re.compile(b'[!,;]')   # the bytes Pillow acts on between a GIF's blocks: an extension, an image, the end


def gif_canvas(data, deadline=None):
    """(width, height, frames) of a GIF as Pillow's GifImagePlugin (Pillow 11)
    reads it, before Pillow decodes anything (the named verify of d84b2, F1):
    Pillow opens a GIF at its logical screen and grows the canvas whenever a
    frame's x0 + w or y0 + h passes it (GifImageFile._seek), so a 100 x 100
    header can hold a 7990 x 8000 frame that a header check never sees. The
    blocks are walked as Pillow walks them: a byte it does not know skipped
    alone; an extension's first sub-block read, one more for a NETSCAPE2.0
    block before the first image, then sub-blocks skipped to an empty one
    (after an empty first sub-block Pillow skips one chain more, and so does
    this walk); a comment's sub-blocks to their end; an image descriptor
    growing the canvas and counting a frame, its own palette, its code size
    and its data sub-blocks skipped; the walk ended at the trailer (';') or
    the end of the bytes. Where Pillow would stop on a broken block, the walk
    goes on, so it can only find more, never less. None when the bytes are
    not a GIF; raises _Unread('took too long') past `deadline`
    (time.monotonic())."""
    if isinstance(data, memoryview):
        data = data.tobytes()
    if not isinstance(data, (bytes, bytearray)) or len(data) < 13 or data[:3] != b'GIF':
        return None
    end = len(data)
    w, h = data[6] | (data[7] << 8), data[8] | (data[9] << 8)
    fl = data[10]
    i = 13 + ((3 << ((fl & 7) + 1)) if fl & 0x80 else 0)
    frames, steps = 0, [0]

    def tick():
        steps[0] += 1
        if not steps[0] & 0xFFF and deadline is not None and time.monotonic() > deadline:
            raise _Unread('took too long')

    def block(i):
        # Pillow's data(): one sub-block, its length byte then its bytes: (its bytes, or None for an empty one or
        # the end of the file; where the next read starts)
        if i >= end:
            return None, i
        n = data[i]
        return (data[i + 1:i + 1 + n], i + 1 + n) if n else (None, i + 1)

    def chain(i):
        # Pillow's `while self.data(): pass`: sub-blocks to the first empty one (or the end)
        while i < end:
            n = data[i]
            if not n:
                return i + 1
            i += 1 + n
            tick()
        return i

    search = _GIF_BLOCK.search
    while True:
        tick()
        m = search(data, i)
        if m is None:
            break
        i = m.start()
        b = data[i]
        if b == 0x3B:                     # ';' the trailer: Pillow finds no frame past it
            break
        if b == 0x21:                     # '!' an extension: its label, then its sub-blocks
            if i + 1 >= end:
                break
            label = data[i + 1]
            first, i = block(i + 2)
            if label == 0xFE:             # a comment: its sub-blocks to their end, nothing more
                blk = first
                while blk:
                    blk, i = block(i)
                    tick()
                continue
            if label == 0xFF and frames == 0 and first is not None and first.startswith(b'NETSCAPE2.0'):
                _loop, i = block(i)       # the loop count, read before the skip
            i = chain(i)
            continue
        # ',' an image descriptor: x0, y0, width, height, flags; its own palette; its code size; its data
        if i + 9 > end:
            break
        x0, y0 = data[i + 1] | (data[i + 2] << 8), data[i + 3] | (data[i + 4] << 8)
        fw, fh = data[i + 5] | (data[i + 6] << 8), data[i + 7] | (data[i + 8] << 8)
        w, h = max(w, x0 + fw), max(h, y0 + fh)
        frames += 1
        if i + 10 > end:
            break
        fl = data[i + 9]
        i += 10 + ((3 << ((fl & 7) + 1)) if fl & 0x80 else 0)
        if i >= end:
            break
        i = chain(i + 1)
    return w, h, frames


def _header_pixels(data):
    """The picture's own width x height from its header (Pillow reads the
    header alone), or None when Pillow cannot tell."""
    import io
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            w, h = im.size
        return int(w) * int(h)
    except Exception:
        return None


def _still_boxes(det, data):
    import cv2
    import numpy as np
    px = _header_pixels(data)
    if px is None:
        raise _Unread('unreadable')   # the named verify of d84b2, N3: no size known, nothing decoded to learn it
    if px > SCAN_MAX_PIXELS:
        raise _Unread('too large')
    img = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise _Unread('unreadable')
    if img.shape[0] * img.shape[1] > SCAN_MAX_PIXELS:
        raise _Unread('too large')
    return _frame_boxes(det, img)


def _animated_boxes(det, data):
    """The rectangles of a GIF, an animated WebP or an APNG (security review
    F1): a GIF's canvas and frames read from its blocks before Pillow opens
    it (gif_canvas; the named verify of d84b2: a later frame grows Pillow's
    canvas past the header), then the canvas read from the header (more than
    SCAN_MAX_PIXELS is not read) and read again after every frame Pillow
    moves to; its frames walked in order, at most SCAN_MAX_STEPS within
    ANIM_BUDGET_S (past either, not read); the first frame and then the frame
    showing at each next second detected the moment it is decoded, shrunk to
    MAX_SIDE, keeping only its rectangles, each on the canvas the frame was
    drawn on. One sampled frame is a still (no times)."""
    import io
    import numpy as np
    from PIL import Image
    t0 = time.monotonic()
    if data[:3] == b'GIF':
        g = gif_canvas(data, deadline=t0 + ANIM_BUDGET_S)
        if g is None:
            raise _Unread('unreadable')
        if not g[0] or not g[1] or g[0] * g[1] > SCAN_MAX_PIXELS:
            raise _Unread('too large')
        if g[2] > SCAN_MAX_STEPS:
            raise _Unread('too many frames')
    out, sampled, at, next_t = [], 0, 0.0, 0.0
    with Image.open(io.BytesIO(data)) as im:
        cw, ch = im.size
        if not cw or not ch or cw * ch > SCAN_MAX_PIXELS:
            raise _Unread('too large')
        n = 0
        while True:
            if n >= SCAN_MAX_STEPS:
                try:
                    im.seek(n)
                except EOFError:
                    break
                raise _Unread('too many frames')
            if n:
                try:
                    im.seek(n)
                except EOFError:
                    break
                if im.size[0] * im.size[1] > SCAN_MAX_PIXELS:
                    raise _Unread('too large')   # a canvas grown by this frame, before it is decoded
            if time.monotonic() - t0 > ANIM_BUDGET_S:
                raise _Unread('took too long')
            if at >= next_t - 1e-6:
                rgb = im.convert('RGB')
                full = rgb.size
                if max(full) > MAX_SIDE:
                    rgb.thumbnail((MAX_SIDE, MAX_SIDE))
                frame = np.ascontiguousarray(np.asarray(rgb)[:, :, ::-1])
                del rgb
                out.extend(_frame_boxes(det, frame, round(at, 2), full=full))
                del frame
                if len(out) > MAX_BOXES_FILE:
                    raise _Unread('too many faces')
                sampled += 1
                next_t = float(int(at + 1e-6) + 1)   # the next whole second after this frame began
                if sampled >= MAX_FRAMES:
                    break
            at += max(0.0, float(im.info.get('duration') or 100)) / 1000.0
            n += 1
    if sampled == 1:
        for b in out:
            b.pop('t', None)
    return out


_VIDEO_SUFFIX = {'video/mp4': '.mp4', 'video/quicktime': '.mov', 'video/webm': '.webm'}
# The child's environment: no secret of the server's (the child parses an untrusted file with FFmpeg), one thread
# for every library inside it (each would reserve its own stacks and buffers under the address-space limit), and
# OpenCV's and FFmpeg's logs quiet (the child's stderr goes nowhere).
_CHILD_ENV = {'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1', 'MKL_NUM_THREADS': '1', 'MALLOC_ARENA_MAX': '2',
              'OPENCV_LOG_LEVEL': 'ERROR', 'OPENCV_FFMPEG_LOGLEVEL': '-8', 'PYTHONDONTWRITEBYTECODE': '1'}
_CHILD_CODE = ('import sys; sys.path.insert(0, sys.argv[1]); '
               'from backend.faces import _video_child_main; _video_child_main(sys.argv[2:])')


def _end_child(proc):
    """The child and everything in its process group ended and reaped."""
    try:
        if _WINDOWS:
            proc.kill()   # the child alone: there is no group to kill (a venv's launcher ends its own child with it)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.communicate(timeout=10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _video_child_run(path, budget=None, memory=None):
    """The scan of one video file in a child process (security review F2): a
    fresh interpreter in its own process group (python -I, the server's
    environment left out), its memory limited to `memory` (VIDEO_MEMORY), its
    whole life killed at `budget` seconds (VIDEO_BUDGET_S) with everything it
    started. Answers the child's own answer: {'boxes': [...]} or {'why': ...},
    with its 'pid' and the address-space 'limit' the kernel took ('limit' None
    where the kernel refuses one, as macOS does: there its resident size is
    watched against the same number)."""
    budget = float(VIDEO_BUDGET_S if budget is None else budget)
    memory = int(VIDEO_MEMORY if memory is None else memory)
    app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    keep = ('PATH', 'HOME', 'TMPDIR', 'LANG') + (('SYSTEMROOT', 'TEMP', 'TMP') if _WINDOWS else ())
    env = {k: os.environ[k] for k in keep if os.environ.get(k)}   # Windows opens no socket without SYSTEMROOT
    env.update(_CHILD_ENV)
    try:
        proc = subprocess.Popen([sys.executable, '-I', '-B', '-c', _CHILD_CODE, app_dir, path, repr(budget), str(memory)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=env, close_fds=True, start_new_session=True,
                                # out of the reach of a person's Ctrl-C there too
                                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if _WINDOWS else 0)
    except Exception as e:
        return {'why': 'unreadable', 'detail': 'the scan could not start: %s' % e}
    try:
        out, _err = proc.communicate(timeout=budget)
    except subprocess.TimeoutExpired:
        _end_child(proc)
        return {'why': 'took too long', 'pid': proc.pid}
    except BaseException:
        _end_child(proc)
        raise
    _end_child(proc)   # it has exited; nothing it started outlives it
    try:
        ans = json.loads((out or b'').decode('utf-8', 'replace').strip().splitlines()[-1])
    except Exception:
        if _WINDOWS and proc.returncode == 0xC000013A:   # ended with its console (a closed window): a retry too
            return {'why': 'out of memory', 'pid': proc.pid, 'detail': 'the scan was ended with its window'}
        if not _WINDOWS and proc.returncode == -signal.SIGKILL:
            # killed by someone else than this server (which kills only past the budget, answered above): the
            # kernel's answer to memory (Linux's OOM killer, macOS's jetsam), so a retry, never a file lost (N2)
            return {'why': 'out of memory', 'pid': proc.pid, 'detail': 'the scan was killed (signal %d)' % signal.SIGKILL}
        return {'why': 'unreadable', 'pid': proc.pid, 'detail': 'the scan ended with no answer (exit %s)' % proc.returncode}
    if not isinstance(ans, dict):
        return {'why': 'unreadable', 'pid': proc.pid}
    if proc.returncode not in (0, None) and not ans.get('why'):
        ans = {'why': 'unreadable', 'pid': proc.pid}
    return ans


def _clean_boxes(boxes):
    """The child's rectangles as this module writes them, and nothing else (the child read an untrusted file)."""
    out = []
    for b in boxes if isinstance(boxes, list) else []:
        try:
            x, y, w, h = (int(v) for v in b['b'])
            s, t = float(b['s']), float(b.get('t', 0))
        except Exception:
            continue
        if min(x, y) < 0 or w < 2 or h < 2 or not (0.0 <= s <= 1.0) or t < 0:
            continue
        out.append({'b': [x, y, w, h], 's': round(s, 3), 't': round(t, 2)})
    if len(out) > MAX_BOXES_FILE:
        raise _Unread('too many faces')
    return out


def _video_lock_path():
    """The file whose lock is the server's one video turn: in the temp folder,
    named by this app's own folder, so every worker process of one server
    shares it and two servers on one machine never do."""
    app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(tempfile.gettempdir(), 'briteside-face-video-%s.lock' % hashlib.sha1(app_dir.encode('utf-8')).hexdigest()[:12])


def _video_turn(wait):
    """The server's one video turn, taken within `wait` seconds: an open file
    whose exclusive lock (flock) this process holds, or None. The kernel lets
    the lock go with the file or the process, so a worker that dies never
    keeps it."""
    if _WINDOWS:
        import msvcrt
    else:
        import fcntl
    try:
        fd = os.open(_video_lock_path(), os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        return None
    end = time.monotonic() + max(0.0, float(wait))
    while True:
        try:
            if _WINDOWS:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)   # its first byte, let go with the file or the process too
            else:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError:
            if time.monotonic() >= end:
                os.close(fd)
                return None
            time.sleep(0.05)


def _video_turn_end(fd):
    if _WINDOWS:
        import msvcrt
    else:
        import fcntl
    try:
        if _WINDOWS:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        os.close(fd)


def _video_boxes(data, mime):
    fd, path = tempfile.mkstemp(suffix=_VIDEO_SUFFIX.get(mime, '.mp4'), prefix='bs-face-scan-')
    try:
        with os.fdopen(fd, 'wb') as fh:
            fh.write(data)
        ans = _video_child_run(path)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    if ans.get('why'):
        raise _Unread(ans['why'] if ans['why'] in UNREAD_FOR_GOOD or ans['why'] in ('off', 'out of memory') else 'unreadable')
    return _clean_boxes(ans.get('boxes'))


def _windows_peak():
    """Windows: a function answering this process's own peak working set in
    bytes (what ru_maxrss answers on macOS and Linux)."""
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD)] + [
            (n, ctypes.c_size_t) for n in ('PeakWorkingSetSize', 'WorkingSetSize', 'QuotaPeakPagedPoolUsage',
                                           'QuotaPagedPoolUsage', 'QuotaPeakNonPagedPoolUsage',
                                           'QuotaNonPagedPoolUsage', 'PagefileUsage', 'PeakPagefileUsage')]
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    k32.K32GetProcessMemoryInfo.restype = wintypes.BOOL
    me = k32.GetCurrentProcess()

    def peak():
        c = Counters()
        c.cb = ctypes.sizeof(c)
        if not k32.K32GetProcessMemoryInfo(me, ctypes.byref(c), c.cb):
            raise OSError(ctypes.get_last_error(), 'K32GetProcessMemoryInfo')
        return c.PeakWorkingSetSize
    return peak


def _linux_peak():
    """Linux: a function answering this process's own peak resident size in
    bytes, counted from its own start (LIVE-MEM-2). ru_maxrss is not that
    number there: the kernel carries it across exec, so a child's begins at
    the peak of the worker that started it, and a worker that had once passed
    VIDEO_MEMORY ended every video child as 'out of memory' until it
    restarted. VmHWM belongs to the child's own memory, new at exec; where
    /proc does not give it, the resident size of this moment (statm)."""
    page = os.sysconf('SC_PAGE_SIZE')

    def peak():
        try:
            with open('/proc/self/status') as fh:
                for line in fh:
                    if line.startswith('VmHWM:'):
                        return int(line.split()[1]) * 1024
        except (OSError, ValueError, IndexError):
            pass
        with open('/proc/self/statm') as fh:
            return int(fh.read().split()[1]) * page
    return peak


def _watch_memory(limit):
    """The child's own watch on its resident size (every 50 ms), the limit's
    hold where the kernel refuses an address-space limit: past `limit` the
    child answers 'out of memory' and ends at once."""
    if _WINDOWS:
        peak = _windows_peak()
    elif sys.platform.startswith('linux'):
        peak = _linux_peak()
    else:
        import resource
        unit = 1 if sys.platform == 'darwin' else 1024   # ru_maxrss: bytes on macOS, kilobytes elsewhere

        def peak():
            return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit

    def watch():
        while True:
            try:
                if peak() > limit:
                    try:
                        os.write(1, (json.dumps({'pid': os.getpid(), 'why': 'out of memory'}) + '\n').encode())
                    finally:
                        os._exit(3)
            except Exception:
                pass
            time.sleep(0.05)
    threading.Thread(target=watch, daemon=True).start()


def _video_child_main(argv):
    """The child process's whole life (see _video_child_run): its limits first
    (the address space, the CPU, an alarm that ends it if the server is gone),
    then the scan, then one JSON line on stdout."""
    if not _WINDOWS:
        import resource
    t0 = time.monotonic()
    path = argv[0]
    budget = float(argv[1]) if len(argv) > 1 else VIDEO_BUDGET_S
    memory = int(argv[2]) if len(argv) > 2 else VIDEO_MEMORY
    ans = {'pid': os.getpid(), 'limit': None}
    if _WINDOWS:
        # no resource limits and no alarm: the watch holds the memory, and a timer ends a child whose server died
        _watch_memory(memory)
        end = threading.Timer(int(budget) + 2, os._exit, (3,))
        end.daemon = True
        end.start()
    else:
        try:
            resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
            ans['limit'] = resource.getrlimit(resource.RLIMIT_AS)[0]
        except (ValueError, OSError, AttributeError):
            pass   # macOS refuses an address-space limit; the watch below holds the number there
        _watch_memory(memory)
        for lim, val in (('RLIMIT_CPU', (int(budget) + 5, int(budget) + 7)), ('RLIMIT_CORE', (0, 0))):
            try:
                resource.setrlimit(getattr(resource, lim), val)   # CPU: a busy child ends; CORE: a crash writes no memory out
            except (ValueError, OSError, AttributeError):
                pass
    try:
        signal.alarm(int(budget) + 2)   # a child whose server died ends by itself
    except (ValueError, OSError, AttributeError):
        pass
    try:
        ans['boxes'] = _video_scan(path, max(1.0, budget - 1.0), t0)
    except _Unread as e:
        ans['why'] = e.why
    except MemoryError:
        ans['why'] = 'out of memory'
    except Exception as e:
        ans['why'] = 'out of memory' if 'memory' in str(e).lower() else 'unreadable'
        ans['detail'] = str(e)[:200]
    try:
        sys.stdout.write(json.dumps(ans) + '\n')
        sys.stdout.flush()
    finally:
        os._exit(0)


def _video_scan(path, budget, t0):
    """Inside the child: the video's frame size from its header (more than
    SCAN_MAX_PIXELS is not read), then its first frame and one a second, at
    most MAX_FRAMES, each detected the moment it is read and let go."""
    import cv2
    try:
        cv2.setNumThreads(1)
    except Exception:
        pass
    det = _new_detector()   # the child's own, in a process of its own
    if det is None:
        raise _Unread('off')
    params = [cv2.CAP_PROP_N_THREADS, 1] if hasattr(cv2, 'CAP_PROP_N_THREADS') else []
    cap = cv2.VideoCapture(path, cv2.CAP_FFMPEG, params)
    try:
        if not cap.isOpened():
            raise _Unread('unreadable')
        w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        if w * h > SCAN_MAX_PIXELS:
            raise _Unread('too large')
        out, read = [], 0
        for i in range(MAX_FRAMES):
            if time.monotonic() - t0 > budget:
                raise _Unread('took too long')
            cap.set(cv2.CAP_PROP_POS_MSEC, i * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            read += 1
            if frame.shape[0] * frame.shape[1] > SCAN_MAX_PIXELS:
                raise _Unread('too large')
            out.extend(_frame_boxes(det, frame, float(i)))
            del frame
            if len(out) > MAX_BOXES_FILE:
                raise _Unread('too many faces')
        if not read:
            raise _Unread('unreadable')
        return out
    finally:
        cap.release()


def scan(data, mime, animated=False):
    """(rectangles, None) for one stored file (see the module's head; [] when
    it has no face), or (None, why) when it was not read: one of RETRY_LATER
    ('off': no finder on this server; 'busy': no turn or detector free within
    SCAN_WAIT_S; 'out of memory') or one of UNREAD_FOR_GOOD. Never raises."""
    if not data:
        return None, 'unreadable'
    if _model_bytes() is None:
        return None, 'off'
    deadline = time.monotonic() + SCAN_WAIT_S
    if not _scans.acquire(timeout=SCAN_WAIT_S):
        _say('[FACES] a file was not read now: %d scans were already running in this process '
             '(it waits for the backfill)' % SCANS_AT_ONCE)
        return None, 'busy'
    turn = det = None
    try:
        if mime in _VIDEO_SUFFIX:
            turn = _video_turn(deadline - time.monotonic())
            if turn is None:
                _say('[FACES] a video was not read now: another video was being read on this server '
                     '(it waits for the backfill)')
                return None, 'busy'
            boxes = _video_boxes(data, mime)
        else:
            det = _detector_take(deadline)
            if det is None:
                return None, 'off'
            boxes = _animated_boxes(det, data) if (animated or mime == 'image/gif') else _still_boxes(det, data)
        if len(boxes) > MAX_BOXES_FILE:
            raise _Unread('too many faces')
        return boxes, None
    except _Unread as e:
        if e.why in UNREAD_FOR_GOOD:
            _say('[FACES] a file was not read (%s); it counts as one never read for faces' % e.why)
        elif e.why != 'off':
            _say('[FACES] a file was not read now (%s); it waits for the backfill' % e.why)
        return None, e.why
    except MemoryError:
        _say('[FACES] a file was not read now (out of memory); it waits for the backfill')
        return None, 'out of memory'
    except Exception as e:
        _say('[FACES] a file could not be scanned (non-fatal): %s' % e)
        return None, 'unreadable'
    finally:
        _detector_give(det)   # back in the pool before the turn ends, so a turn always finds one
        if turn is not None:
            _video_turn_end(turn)
        _scans.release()


def detect(data, mime, animated=False):
    """The faces of one stored file as rectangles (see the module's head), []
    when there are none, None when detection is off on this server or the
    file was not read. Never raises."""
    return scan(data, mime, animated)[0]


def small(box):
    """True for a face under SMALL_FACE pixels on its shorter side (15.5)."""
    try:
        return min(int(box['b'][2]), int(box['b'][3])) < SMALL_FACE
    except Exception:
        return False


TRACK_GAP = 2.0          # a person missed by the finder in one sampled frame keeps their track for one more second


def _same_place(a, b):
    """Two rectangles [x, y, w, h] in neighbouring sampled frames stand for one
    person when they overlap (a fifth of their union) or their centres sit
    within three quarters of the larger box: by position alone, never a print."""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    union = aw * ah + bw * bh - inter
    if union > 0 and inter / float(union) >= 0.2:
        return True
    dx = (ax + aw / 2.0) - (bx + bw / 2.0)
    dy = (ay + ah / 2.0) - (by + bh / 2.0)
    return (dx * dx + dy * dy) ** 0.5 <= 0.75 * max(aw, ah, bw, bh)


def face_count(boxes):
    """The faces of one file by eye, the number its tile's chip says (spec
    7.2): a photo's faces of at least SMALL_FACE pixels (a small face is the
    lineup's own row, 15.5, never the chip's), and a video's or a moving
    picture's people, a box that stands where a box of the last second or two
    stood being the same person (spec 8.2, R10: one row per person, never one
    per frame). None when the file was never read for faces. Worked out once,
    where the rectangles are written, and kept beside them on media_index
    (security review F3); the open tracks are only those of the last
    TRACK_GAP seconds, so the work follows the faces on screen, never every
    track a file ever made."""
    if not isinstance(boxes, list):
        return None
    big = [b for b in boxes if isinstance(b, dict) and isinstance(b.get('b'), list) and len(b['b']) == 4 and not small(b)]
    if not any('t' in b for b in big):
        return len(big)
    at = {}
    for b in big:
        at.setdefault(float(b.get('t') or 0), []).append(b['b'])
    people, active = 0, []   # active: [last box, last time] of each track seen within TRACK_GAP
    for t in sorted(at):
        active = [tr for tr in active if t - tr[1] <= TRACK_GAP + 1e-6]
        free = list(range(len(active)))   # only tracks of an earlier second: one person, one box a frame
        for bb in at[t]:
            hit = next((k for k in free if _same_place(bb, active[k][0])), None)
            if hit is None:
                active.append([bb, t])
                people += 1
            else:
                free.remove(hit)
                active[hit] = [bb, t]
    return people


def index_fields(boxes, why, now):
    """What media_index keeps of one scan: the rectangles with their count
    (face_count, worked out here once) and the time; for a file a bound
    stopped, faces_unread and its reason, so the backfill never fetches it
    again; nothing when the finder is off or had no turn (the backfill reads
    it later)."""
    if isinstance(boxes, list):
        return {'faces': boxes, 'face_count': face_count(boxes), 'faces_at': now}
    if why in UNREAD_FOR_GOOD:
        return {'faces_unread': True, 'faces_unread_why': why, 'faces_at': now}
    return {}


# ---------------------------------------------------------------------------
# The backfill (spec 7.1, 25.7; security review F9): one pass over media_index
# reads the files from before the finder, at most BACKFILL_MAX a call, never
# starting a file after BACKFILL_BUDGET_S, one pass at a time in a process.
# ---------------------------------------------------------------------------
BACKFILL_MAX = 200
BACKFILL_BUDGET_S = 45.0
BACKFILL_BUSY_MSG = 'A scan is already running. Try again when it ends.'
_backfill_lock = threading.Lock()


def backfill_begin():
    """True when this call may run the pass (taken without waiting), else False (answer 409 BACKFILL_BUSY_MSG)."""
    return _backfill_lock.acquire(blocking=False)


def backfill_end():
    try:
        _backfill_lock.release()
    except RuntimeError:
        pass


def backfill(rows, fetch, read, now, limit=BACKFILL_MAX, budget=None):
    """One pass: rows are media_index snapshots in the store's order; fetch(url)
    answers a stored file's bytes or None; read(bytes) answers (rectangles,
    why) as the upload door would store them; now() the time. A row with
    faces, one marked unread, one with no address and a picked GIF are passed
    over; a GIF of unknown origin (no uploader on its row) is marked unread
    with its reason, never read, and counts in the limit (the named verify of
    d84b2, N6). The pass stops at the first row it may take but must not (the
    limit reached, the budget spent, or no turn free for a scan) and answers
    more: true. A file not read for want of memory keeps nothing on its row
    and counts in unread, so the next pass reads it again (N2)."""
    budget = BACKFILL_BUDGET_S if budget is None else float(budget)
    limit = max(1, min(BACKFILL_MAX, int(limit)))
    t0 = time.monotonic()
    res = {'scanned': 0, 'with_faces': 0, 'unread': 0, 'gifs_unread': 0, 'more': False, 'limit': limit}
    for snap in rows:
        row = snap.to_dict() or {}
        url = row.get('url')
        if isinstance(row.get('faces'), list) or not url or row.get('faces_unread'):
            continue
        if row.get('picked') or is_picked_gif(url):
            continue
        if res['scanned'] + res['unread'] + res['gifs_unread'] >= limit or time.monotonic() - t0 > budget:
            res['more'] = True
            break
        name = str(row.get('filename') or str(url).rsplit('/', 1)[-1])
        if name.lower().endswith('.gif') and not row.get('first_by'):
            snap.reference.set({'faces_unread': True, 'faces_unread_why': 'gif, origin unknown', 'faces_at': now()}, merge=True)
            res['gifs_unread'] += 1
            continue
        raw = fetch(url)
        boxes, why = read(raw) if raw else (None, 'unreadable')
        if why in ('off', 'busy'):
            res['more'] = True
            break
        fields = index_fields(boxes, why, now())
        if fields:
            snap.reference.set(fields, merge=True)
        if isinstance(boxes, list):
            res['scanned'] += 1
            res['with_faces'] += 1 if boxes else 0
        else:
            res['unread'] += 1
    return res


# ---------------------------------------------------------------------------
# The face choice: "Photos of you" (D84 spec 12 and 22, FC-1's core;
# Required 2026-10-21 and 2026-11-07: all three answers are kept).
#
#   face_choice/{email}: {choice: 'yes' | 'ask' | 'no', at,
#                         where: 'first_visit' | 'settings',
#                         changes: [{from, to, at, where}] (the last 100),
#                         shown: [{to, where, at}]}
#
# Its own collection, never the roster row (delete_employee deletes that
# whole; security F7), so a leaver's choice survives /api/employees/remove.
# Read only by the person and the server: no route reads anyone else's.
# Until a person has answered, /api/me says face_choice_needed and every
# route that publishes a photo or a video answers 409 (security C1; wall());
# reading is never locked. A person with no record counts as Ask me each
# time wherever a tag of them acts (fail closed, 12.1). A store that cannot
# be read is never "no record": it answers 503 (security review F8).
# ---------------------------------------------------------------------------
from flask import Blueprint, jsonify, request

faces_bp = Blueprint('faces', __name__)
_deps = {}   # firestore_client, get_current_user, now_iso
CHOICES = ('yes', 'ask', 'no')
WHERES = ('first_visit', 'settings')
CHOICE_NEEDED_MSG = 'Choose what happens to photos of you first, then send it again.'
STORE_DOWN_MSG = 'Saving is unavailable right now. Try again in a moment.'
CHANGES_KEPT = 100       # the dated history keeps its last 100 changes until HR's three-year trim (D84-21) is built


class ChoiceUnavailable(Exception):
    """The store could not be read, so whether the person answered is not known."""


def _already_exists():
    """The store's 'that document already exists' errors (ref.create)."""
    kinds = []
    try:
        from google.api_core import exceptions as _gexc
        kinds += [getattr(_gexc, 'AlreadyExists', None), getattr(_gexc, 'Conflict', None)]
    except Exception:
        pass
    try:
        from backend import devstore
        kinds.append(devstore.AlreadyExists)
    except Exception:
        pass
    return tuple(k for k in kinds if k)


def _db():
    return _deps.get('firestore_client')


def _me():
    u = (_deps['get_current_user']() or {}) if _deps.get('get_current_user') else {}
    return (u.get('email') or '').strip().lower()


def _answered(rec):
    return isinstance(rec, dict) and rec.get('choice') in CHOICES


def choice_of(email):
    """The stored record of one person, or None (never answered). A store that
    cannot be read raises ChoiceUnavailable, never answers None."""
    db = _db()
    email = (email or '').strip().lower()
    if not db or not email:
        return None
    try:
        snap = db.collection('face_choice').document(email).get()
        rec = snap.to_dict() if snap.exists else None
    except Exception as e:
        raise ChoiceUnavailable(str(e))
    return rec if isinstance(rec, dict) and rec else None


def choice_needed(email):
    """True until the person has answered. A server with no store asks
    nothing (there is nothing to keep the answer in). Raises
    ChoiceUnavailable when the store cannot be read."""
    if not _db() or not email:
        return False
    return not _answered(choice_of(email))


def effective_choice(email):
    """What a tag of this person does: their answer, or 'ask' when there is
    none (12.1, fail closed). Raises ChoiceUnavailable when the store cannot
    be read."""
    rec = choice_of(email)
    return rec.get('choice') if _answered(rec) else 'ask'


def needed_answer():
    """The 409 every photo-publishing route gives before an answer."""
    return jsonify({'success': False, 'error': CHOICE_NEEDED_MSG, 'face_choice_needed': True}), 409


def unavailable_answer():
    """The 503 every reader of the choice gives when the store cannot be read."""
    return jsonify({'success': False, 'error': STORE_DOWN_MSG}), 503


def wall(email, media=None, own=None):
    """The answer a door that publishes a photo or a video gives before its
    author has answered Photos of you (the 409), or when the store cannot say
    (the 503), else None. media: the addresses the call publishes (only one
    that counts_as_photo meets the wall; a sticker and a picked GIF pass, and
    so do words alone); None for a door every file of which is a photo or a
    video (the upload door, an event's album).
    D84-B1-PRIVACY (T6, the spec's security C5): a file held for someone in it
    is refused too, 409, at every door that carries it (a new post, an edit, a
    comment, a chat, a group's or an event's picture), whoever sends it, until
    every person it is held for allows it; a file the poster left out or a
    person declined stays refused for good. own: the id of a post whose own
    holds do not refuse it (a scheduled post keeps its held photo until its
    moment)."""
    if not email:
        return None
    if media is not None and not any(counts_as_photo(u) for u in media):
        return None
    try:
        needed = choice_needed(email)
    except ChoiceUnavailable:
        return unavailable_answer()
    if needed:
        return needed_answer()
    return held_answer(email, media, own)


def _view(rec):
    rec = rec or {}
    return {'choice': rec.get('choice') if rec.get('choice') in CHOICES else None,
            'at': rec.get('at') or None, 'where': rec.get('where') or None,
            'changes': list(rec.get('changes') or []), 'shown': list(rec.get('shown') or [])}


@faces_bp.route('/api/me/face-choice', methods=['GET'])
def get_face_choice():
    """The signed-in person's own choice, its history and its showings.
    Nobody else's is ever read here, whatever the query says."""
    email = _me()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    try:
        rec = choice_of(email)
    except ChoiceUnavailable:
        return unavailable_answer()
    return jsonify(dict({'success': True, 'needed': not _answered(rec)}, **_view(rec)))


@faces_bp.route('/api/me/face-choice', methods=['PUT'])
def put_face_choice():
    """{choice: 'yes' | 'ask' | 'no', where: 'first_visit' | 'settings'}.
    The first answer creates the record (201; ref.create, so two first answers
    at once make one record and the later one is a change to it); a later one
    changes it and answers 200 with the change row, appended to its history
    (the last CHANGES_KEPT kept). The same answer again changes nothing (200,
    change null). A store that cannot be read or written answers 503."""
    email = _me()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    db = _db()
    if not db:
        return unavailable_answer()
    data = request.get_json(silent=True) or {}
    choice = data.get('choice') if isinstance(data.get('choice'), str) else ''
    where = data.get('where') if isinstance(data.get('where'), str) else ''
    if choice not in CHOICES:
        return jsonify({'success': False, 'error': 'Choose Yes, post them; Ask me each time; or No, never.'}), 400
    if where not in WHERES:
        return jsonify({'success': False, 'error': 'Say where the choice was made.'}), 400
    now = _deps['now_iso']()
    ref = db.collection('face_choice').document(email)
    try:
        rec = choice_of(email)
        if not _answered(rec):
            first = {'choice': choice, 'at': now, 'where': where, 'changes': [], 'shown': list((rec or {}).get('shown') or [])}
            if rec is None:
                try:
                    ref.create(first)
                    return jsonify(dict({'success': True, 'created': True, 'change': None}, **_view(first))), 201
                except _already_exists():
                    rec = choice_of(email)   # another first answer landed first: this one is a change to it
            if not _answered(rec):
                ref.set(first)
                return jsonify(dict({'success': True, 'created': True, 'change': None}, **_view(first))), 201
        if rec.get('choice') == choice:
            return jsonify(dict({'success': True, 'created': False, 'change': None}, **_view(rec)))
        change = {'from': rec.get('choice'), 'to': choice, 'at': now, 'where': where}
        rec = dict(rec, choice=choice, at=now, where=where,
                   changes=(list(rec.get('changes') or []) + [change])[-CHANGES_KEPT:])
        ref.set(rec)
        return jsonify(dict({'success': True, 'created': False, 'change': change}, **_view(rec)))
    except ChoiceUnavailable:
        return unavailable_answer()
    except Exception as e:
        _say('[FACES] the face choice could not be saved (non-fatal): %s' % e)
        return unavailable_answer()


# ---------------------------------------------------------------------------
# The hold (D84-B1-PRIVACY; the board's rulings R1 to R7 of d84b1f6; the spec's
# security C5, never on the post for a moment; Required 2026-10-21: no photo
# that shows the face of a person who said no, however small, is posted, and the
# rest of the photos are).
#
#   face_holds/{hid}: {pid, author, url, mkey, kind ('photo' | 'video'), i,
#                      caption, dims, dom, focus, person, choice ('no' | 'ask'),
#                      why ('tag' | 'named' | 'choice' | 'claim' | 'self'),
#                      tag_back, state, closed, made_by, at, live_before,
#                      kept: {media_reactions, media_comment_counts},
#                      history: [{act, by, at}]}
#
# One record per photo and person, written BEFORE the post it holds a photo of
# (backend/feed.py's _hold_* helpers write the post without the file, its
# caption, its maps and the person's tag). state: 'held' (a No) and 'asked' (an
# Ask) are open; 'declined' (the person said no) and 'withdrawn' (the poster
# left it out) are closed and still guard the file; 'allowed' is the person's
# Allow on record for that file, read by every later post of the same bytes
# (uploads dedupe by sha256, so the same bytes are the same address);
# 'cancelled' (a schedule cancelled or a post deleted before an answer) guards
# nothing. Read by single-field equality only (pid, url, person, author): the
# dev store has no array_contains. A store that cannot be read raises
# ChoiceUnavailable, so the door answers 503 and writes nothing.
# ---------------------------------------------------------------------------
HOLDS = 'face_holds'
HOLD_OPEN = ('held', 'asked')
HOLD_GUARD = ('held', 'asked', 'declined', 'withdrawn')
HOLD_ID_RE = re.compile(r'[A-Za-z0-9_-]{1,80}')
_VIDEO_RE = re.compile(r'\.(?:mp4|mov|m4v|webm)(?:[?#]|$)', re.I)
HELD_MSG_KNOWN = 'This {kind} is held for someone in it, so it cannot be shared on BriteSide.'   # W1: its poster or its person
HELD_MSG = 'This {kind} cannot be shared on BriteSide.'   # W2: anyone else carrying the same bytes, never told why
ASK_READ_MSG = 'This photo cannot be opened right now. Try again in a moment.'
ASK_NOT_YOURS_MSG = 'This is not yours to answer.'
LEAVE_OUT_REFUSED_MSG = 'Only the person who posted this photo can leave it out.'
ASK_CLOSED_MSG = 'There is nothing to answer here anymore.'


def is_video(url):
    """A video by its address, as the post's renderer reads one (the kinds' words name it)."""
    return isinstance(url, str) and _VIDEO_RE.search(url) is not None


def kind_of(url):
    return 'video' if is_video(url) else 'photo'


def holds_by(field, value):
    """[(hid, record)] of face_holds whose field equals value. Raises ChoiceUnavailable when the store cannot be read."""
    db = _db()
    if not db or not value:
        return []
    try:
        return [(s.id, s.to_dict() or {}) for s in db.collection(HOLDS).where(field, '==', value).stream()]
    except Exception as e:
        raise ChoiceUnavailable(str(e))


def _faces_seen(url):
    """R2: 'face' when the stored copy of the file has a found face (a small one included), 'none' when it was read and
    has none, None when it was never read, has no row, or the lookup failed (an unknown count is never a zero)."""
    db = _db()
    if not db or not url:
        return None
    try:
        for snap in db.collection('media_index').where('url', '==', url).limit(1).stream():
            f = (snap.to_dict() or {}).get('faces')
            if isinstance(f, list):
                return 'face' if any(isinstance(b, dict) for b in f) else 'none'
            return None
    except Exception:
        return None
    return None


def hold_plan(media, tagged, poster, named=None):
    """R2, the one rule every door calls: [{url, i, person, choice, why}], one per counted photo or video of `media`
    (in its order) and person it is held for. A post-level tag of a person whose effective choice is No or Ask holds
    each counted item (counts_as_photo: photos and videos, never a sticker or a picked GIF) with a found face, small
    faces included, or with no reliable count; when no counted item of the post has a found face it holds them all
    (the tag is the poster's word that the person is in the post); faceless items of an album with faced ones go up.
    named: {url: [email]} for faces named in the lineup (D84-B1-LINEUP), which hold their own file only. A person who
    allowed a file has their Allow on record for it, so it is not held for them. Raises ChoiceUnavailable when a choice
    or a hold cannot be read (the door answers 503 and writes nothing)."""
    me = (poster or '').strip().lower()
    counted = [(i, u) for i, u in enumerate(media or []) if isinstance(u, str) and counts_as_photo(u)]
    if not counted:
        return []
    choice_at = {}

    def held_choice(p):
        if p not in choice_at:
            c = effective_choice(p)
            choice_at[p] = c if c in ('no', 'ask') else None
        return choice_at[p]
    people = []
    for t in tagged or []:
        p = t.strip().lower() if isinstance(t, str) else ''
        if p and p != me and p not in [q for q, _c in people] and held_choice(p):
            people.append((p, held_choice(p)))
    names = {}
    for u, ems in (named or {}).items():
        for e in ems or []:
            e = e.strip().lower() if isinstance(e, str) else ''
            if e and held_choice(e):
                names.setdefault(u, []).append(e)
    if not people and not names:
        return []
    seen = dict((u, _faces_seen(u)) for _i, u in counted) if people else {}
    any_face = any(v == 'face' for v in seen.values())
    out, allowed_at = [], {}

    def allowed(u, p):
        if u not in allowed_at:
            allowed_at[u] = set((d.get('person') or '') for _h, d in holds_by('url', u) if d.get('state') == 'allowed')
        return p in allowed_at[u]
    for i, u in counted:
        who = []
        if people and (seen.get(u) != 'none' or not any_face):
            who += [(p, c, 'tag') for p, c in people]
        who += [(e, held_choice(e), 'named') for e in names.get(u, []) if e not in [w[0] for w in who]]
        for p, c, why in who:
            if not allowed(u, p):
                out.append({'url': u, 'i': i, 'person': p, 'choice': c, 'why': why})
    return out


def held_answer(email, media, own=None):
    """T6: the 409 a door gives for a file with a hold that guards it (HOLD_GUARD), unless the hold belongs to the post
    `own`; else None. Its poster and its person are told why (W1); anyone else carrying the same bytes is not (W2: the
    reason would tell a third seat that a person in the photo chose No or Ask)."""
    if not media:
        return None
    me = (email or '').strip().lower()
    for u in dict.fromkeys(u for u in media if isinstance(u, str) and counts_as_photo(u)):
        try:
            rows = holds_by('url', u)
        except ChoiceUnavailable:
            return unavailable_answer()
        guard = [d for _h, d in rows if d.get('state') in HOLD_GUARD and not (own and d.get('pid') == own)]
        if guard:
            known = any(me and me in ((d.get('author') or '').lower(), (d.get('person') or '').lower()) for d in guard)
            msg = (HELD_MSG_KNOWN if known else HELD_MSG).replace('{kind}', kind_of(u))
            return jsonify({'success': False, 'error': msg}), 409
    return None


def _closed_reason(recs, poster):
    """A11: why an ask opened from an old notice has nothing to answer, from that person's records of the post."""
    if not recs:
        return 'The post was deleted, so there is nothing to answer.'
    d = sorted(recs, key=lambda r: r.get('at') or '')[-1]
    st, closed = d.get('state'), d.get('closed') or ''
    if st == 'withdrawn':
        return '%s left this photo out of the post, so there is nothing to answer.' % poster
    if st == 'cancelled' and closed == 'deleted':
        return 'The post was deleted, so there is nothing to answer.'
    if st == 'cancelled' and closed == 'unscheduled':
        return '%s moved this post back to drafts, so there is nothing to answer for now.' % poster
    if st == 'allowed':
        return 'You already allowed this photo.'
    if st == 'declined':
        return 'You already said no to this photo.'
    return ASK_CLOSED_MSG


@faces_bp.route('/api/me/face-asks', methods=['GET'])
def my_face_asks():
    """The signed-in person's own open holds (spec 18), oldest first; ?post=<id> narrows them to one post, and when
    none of that post is open, `closed` says why (A11). Never anyone else's: the store is asked for the person's own."""
    email = _me()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    pid = (request.args.get('post') or '').strip()
    if pid and not HOLD_ID_RE.fullmatch(pid):
        return jsonify({'success': False, 'error': ASK_CLOSED_MSG}), 400
    try:
        rows = holds_by('person', email)
    except ChoiceUnavailable:
        return jsonify({'success': False, 'error': ASK_READ_MSG}), 503
    from backend import feed as _feed
    mine = [(h, d) for h, d in rows if not pid or d.get('pid') == pid]
    asks = []
    for h, d in sorted(mine, key=lambda r: (r[1].get('at') or '', r[1].get('i') or 0)):
        if d.get('state') in HOLD_OPEN:
            v = _feed._hold_ask_view(h, d)
            if v:
                asks.append(v)
    out = {'success': True, 'asks': asks, 'closed': None}
    if pid and not asks:
        out['closed'] = _closed_reason([d for _h, d in mine], _feed._hold_poster_name(mine[0][1]) if mine else '')
    return jsonify(out)


def _answer(hid, to):
    email = _me()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    if not HOLD_ID_RE.fullmatch(hid or ''):
        return jsonify({'success': False, 'error': ASK_NOT_YOURS_MSG}), 403
    db = _db()
    if not db:
        return unavailable_answer()
    try:
        snap = db.collection(HOLDS).document(hid).get()
        d = (snap.to_dict() or {}) if snap.exists else None
    except Exception:
        return unavailable_answer()
    # the desk, an editor and an admin never answer for a person (security 7.2): only the person it is held for
    if not d or (d.get('person') or '').lower() != email:
        return jsonify({'success': False, 'error': ASK_NOT_YOURS_MSG}), 403
    from backend import feed as _feed
    if d.get('state') not in HOLD_OPEN:
        return jsonify({'success': False, 'error': _closed_reason([d], _feed._hold_poster_name(d)), 'closed': True}), 409
    now = _deps['now_iso']()
    try:
        db.collection(HOLDS).document(hid).update({'state': to, 'answered_at': now,
                                                   'history': list(d.get('history') or []) + [{'act': to, 'by': email, 'at': now}]})
    except Exception as e:
        _say('[FACES] an answer could not be saved (non-fatal): %s' % e)
        return unavailable_answer()
    d = dict(d, state=to, answered_at=now)
    out = _feed._hold_answered(hid, d) or {}
    return jsonify(dict({'success': True, 'state': to}, **out))


@faces_bp.route('/api/face-asks/<hid>/allow', methods=['POST'])
def allow_face_ask(hid):
    """Allow this photo: only the person it is held for (403 for anyone else). Once every person a photo is held for
    has allowed it, it returns to its post at its place with its caption, its tags and its reactions (_hold_release)."""
    return _answer(hid, 'allowed')


@faces_bp.route('/api/face-asks/<hid>/decline', methods=['POST'])
def decline_face_ask(hid):
    """Not this one, or Keep it held: only the person it is held for. The photo stays off its post for good and the
    poster is told, with no warning."""
    return _answer(hid, 'declined')


@faces_bp.route('/api/face-holds/<hid>/withdraw', methods=['POST'])
def withdraw_face_hold(hid):
    """The poster's Leave this photo out: the held photo leaves its post for good (every record of it on that post is
    withdrawn, and still guards its file). Only the poster (403 W4); a post the photo would leave with nothing to show
    is refused (409)."""
    email = _me()
    if not email:
        return jsonify({'success': False, 'error': 'Sign in to continue.'}), 401
    if not HOLD_ID_RE.fullmatch(hid or ''):
        return jsonify({'success': False, 'error': LEAVE_OUT_REFUSED_MSG}), 403
    db = _db()
    if not db:
        return unavailable_answer()
    try:
        snap = db.collection(HOLDS).document(hid).get()
        d = (snap.to_dict() or {}) if snap.exists else None
    except Exception:
        return unavailable_answer()
    if not d or (d.get('author') or '').lower() != email:
        return jsonify({'success': False, 'error': LEAVE_OUT_REFUSED_MSG}), 403
    from backend import feed as _feed
    try:
        return _feed._hold_withdraw(hid, d, email)
    except ChoiceUnavailable:
        return unavailable_answer()
