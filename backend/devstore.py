"""In-memory Firestore stand-in, used ONLY in DEV_AUTH_MODE when the real
Firestore client is unavailable. It lets the whole social layer (posts,
reactions, comments, notifications, the seeder) run locally with zero
credentials so the app can be tested end to end. Data lives in process memory
and, when app.py passes persist_path, is written through to a JSON store file
so local data survives restarts.

It implements just the slice of the Firestore API that backend/feed.py uses:
collections, documents, subcollections, add/get/set/update/delete/create,
where ==/<, order_by, limit, stream, get_all, batch, and the Increment /
ArrayUnion / ArrayRemove sentinels. Never used in production: app.py only
hands feed.py a real client there, and without DEV_AUTH_MODE feed endpoints
keep returning 503 exactly as before.

REL-DEV: LocalStorage (at the end) is the same kind of stand-in for Cloud
Storage: a dev server on this store, with no real bucket, keeps its photos,
saved newsletter drafts and archived issues as files beside the store file.
"""
import atexit
import copy
import itertools
import json
import os
import re
import shutil
import threading
import time

_id_counter = itertools.count(1)
_lock = threading.RLock()
# On Windows a file another program has open for a moment (a backup, a sync, a virus check) cannot be replaced: the
# replacement is tried again for about a second, and a save that still meets it is tried again by itself.
_REPLACE_TRIES = 12 if os.name == 'nt' else 1
_SAVE_AGAIN_SECS, _SAVE_AGAIN_MAX = 2.0, 30
# D78-2379: while a batch commits, saves are held and made once at its end.


def _replace(src, dst):
    """os.replace, waiting out a holder of `dst` where the system refuses for one (_REPLACE_TRIES)."""
    for n in range(_REPLACE_TRIES):
        try:
            return os.replace(src, dst)
        except PermissionError:
            if n + 1 >= _REPLACE_TRIES:
                raise
            time.sleep(0.015 * (n + 1))


_HELD = [0]
_DIRTY = []

# D78-386: the real client reads every update() key as a FIELD PATH, whose
# unquoted segments hold only letters, digits and underscores. A key built
# from user data ('acks.<an email>') raises there and the route answers 500,
# while this stand-in used to swallow it happily and hide the defect until
# it reached the real store. The stand-in now fails the same way.
_FIELD_SEGMENT = re.compile(r'[A-Za-z0-9_]+')


def _check_field_path(key):
    for part in str(key).split('.'):
        if not _FIELD_SEGMENT.fullmatch(part):
            raise ValueError('Path %r not consumed, residue: %r. A field path segment '
                             'holds only letters, digits and underscores; key a map by '
                             'a digest, never by user data.' % (key, part))


def _field(doc, field):
    """D78-1915: a query names a nested field by its dotted path
    ('stand.queued'), and Firestore reads the path through the maps. The
    stand-in used to read only a top-level key of that literal name, so a
    dotted filter matched nothing here while it worked on the real store."""
    if field in doc or '.' not in str(field):
        return doc.get(field)
    cur = doc
    for part in str(field).split('.'):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


class NotFound(Exception):
    pass


class AlreadyExists(Exception):
    pass


class Increment:
    def __init__(self, n):
        self.n = n


class ArrayUnion:
    def __init__(self, values):
        self.values = list(values)


class ArrayRemove:
    def __init__(self, values):
        self.values = list(values)


class _DeleteField:
    """The real library's firestore.DELETE_FIELD: an update() key given this
    value is removed from the document (D67 retires a photo's entries)."""
    def __repr__(self):
        return 'Sentinel: Value used to delete a field in a document.'


DELETE_FIELD = _DeleteField()


class Query:
    ASCENDING = 'asc'
    DESCENDING = 'desc'


class _Snap:
    # D78-1021: a snapshot is DETACHED from the store, the way the real
    # client's is. A shallow dict() handed out the store's own nested lists
    # and maps, so appending to a list read back from to_dict() edited the
    # store in place and the next unrelated write saved it: a bug invisible
    # here and real only on the live store. Stored documents are JSON by
    # contract (_save writes them), so a deep copy is total. Do not
    # "optimise" this back to dict().
    def __init__(self, ref, data, detached=False):
        self.reference = ref
        if data is None:
            self._data = None
        else:
            self._data = data if detached else copy.deepcopy(data)

    @property
    def exists(self):
        return self._data is not None

    @property
    def id(self):
        return self.reference.id

    def to_dict(self):
        # D78-1021: every call hands out its own copy, so two readers of one
        # snapshot never share a list either.
        return copy.deepcopy(self._data) if self._data is not None else None


def _put(target, leaf, value):
    """Write one field the way the real store does, sentinels included.
    D78-2380: set(merge=True) honours Increment, ArrayUnion, ArrayRemove and
    DELETE_FIELD exactly as update() does (the real client applies them in
    both); the stand-in used to store the sentinel object itself, so a merge
    carrying a counter wrote a value no reader could use. Sentinels are
    matched by class name, not isinstance: when the real
    google-cloud-firestore library is installed but its client can't connect
    (creds exist on the machine but are unusable), feed.py's _fx is the real
    module and hands us ITS sentinel objects. Their attrs differ too: real
    Increment carries .value, ours carries .n."""
    kind = type(value).__name__
    if kind == 'Increment':
        n = value.n if isinstance(value, Increment) else value.value
        target[leaf] = (target.get(leaf) or 0) + n
    elif kind == 'ArrayUnion':
        cur = list(target.get(leaf) or [])
        for v in value.values:
            if v not in cur:
                cur.append(copy.deepcopy(v))   # D78-1943
        target[leaf] = cur
    elif kind == 'ArrayRemove':
        cur = [v for v in (target.get(leaf) or []) if v not in value.values]
        target[leaf] = cur
    elif kind == '_DeleteField' or (kind == 'Sentinel' and 'delete' in repr(value).lower()):
        target.pop(leaf, None)   # firestore.DELETE_FIELD (the real one is a Sentinel)
    else:
        target[leaf] = copy.deepcopy(value)   # D78-1943: the store keeps its own copy


def _deep_merge(target, data):
    """Firestore's set(merge=True) semantics: nested maps merge key by key
    instead of being replaced wholesale (a shallow update() used to wipe
    other participants' read markers in a thread's `reads` map)."""
    for k, v in data.items():
        if isinstance(v, dict):
            if not isinstance(target.get(k), dict):
                target[k] = {}
            _deep_merge(target[k], v)
        else:
            _put(target, k, v)   # D78-2380: sentinels apply, never stored


class _DocRef:
    def __init__(self, db, collection_path, doc_id):
        self._db = db
        self._cpath = collection_path
        self.id = doc_id

    @property
    def path(self):
        return f'{self._cpath}/{self.id}'

    def _bucket(self):
        return self._db._data.setdefault(self._cpath, {})

    def get(self):
        with _lock:
            return _Snap(self, self._bucket().get(self.id))

    def create(self, data):
        with _lock:
            if self.id in self._bucket():
                raise AlreadyExists(self.path)
            # D78-1943: the write-side twin of D78-1021. The real client
            # serialises a document when it is written, so a caller editing
            # its own dict (or a list inside it) afterwards never edits the
            # stored row. A shallow dict() kept the caller's nested lists and
            # maps. Stored documents are JSON by contract, so a deep copy is
            # total.
            self._bucket()[self.id] = copy.deepcopy(dict(data))
            self._db._save()

    def set(self, data, merge=False):
        with _lock:
            if merge and self.id in self._bucket():
                _deep_merge(self._bucket()[self.id], data)
            else:
                fresh = {}
                _deep_merge(fresh, dict(data))   # D78-1943 copy; D78-2380 sentinels resolved
                self._bucket()[self.id] = fresh
            self._db._save()

    def update(self, patch):
        with _lock:
            if self.id not in self._bucket():
                raise NotFound(self.path)   # Firestore raises on update() of a missing doc
            doc = self._bucket().setdefault(self.id, {})
            for key, value in patch.items():
                _check_field_path(key)   # D78-386: the stand-in refuses what the real store refuses
                parts = key.split('.')
                target = doc
                for part in parts[:-1]:
                    target = target.setdefault(part, {})
                _put(target, parts[-1], value)   # the sentinels, one home (D78-2380)
            self._db._save()

    def delete(self):
        with _lock:
            self._bucket().pop(self.id, None)
            self._db._save()

    def collection(self, name):
        return _Collection(self._db, f'{self._cpath}/{self.id}/{name}')


class _Query:
    def __init__(self, db, cpath, filters=None, order=None, cap=None):
        self._db = db
        self._cpath = cpath
        self._filters = filters or []
        self._order = order
        self._cap = cap

    def where(self, field, op, value):
        return _Query(self._db, self._cpath, self._filters + [(field, op, value)],
                      self._order, self._cap)

    def order_by(self, field, direction=Query.ASCENDING):
        return _Query(self._db, self._cpath, self._filters, (field, direction), self._cap)

    def limit(self, n):
        return _Query(self._db, self._cpath, self._filters, self._order, n)

    def stream(self):
        # D78-1021: rows are deep-copied under the lock (a copy taken while
        # another request writes the same document could read it half done),
        # so what a caller streams is detached from the store.
        with _lock:
            rows = [(doc_id, copy.deepcopy(d)) for doc_id, d in
                    self._db._data.get(self._cpath, {}).items()]
        for field, op, value in self._filters:
            if op == '==':
                rows = [r for r in rows if _field(r[1], field) == value]
            elif op == '<':
                rows = [r for r in rows if (_field(r[1], field) or '') < value]
            elif op == '>':
                rows = [r for r in rows if (_field(r[1], field) or '') > value]
            elif op == '>=':
                rows = [r for r in rows if (_field(r[1], field) or '') >= value]
            elif op == '<=':
                rows = [r for r in rows if (_field(r[1], field) or '') <= value]
            elif op == '!=':
                rows = [r for r in rows if _field(r[1], field) != value]
            elif op == 'in':
                rows = [r for r in rows if _field(r[1], field) in (value or [])]
            else:
                # D42 (the 22-posts-today lie): an operator this store does
                # not know must FAIL, never silently skip the filter - a
                # wrong count shipped to the UI for days because '>=' fell
                # through to "no filter at all".
                raise ValueError(f'MemDB where() does not support operator {op!r}')
        if self._order:
            field, direction = self._order
            # Accept both our Query.DESCENDING ('desc') and the real
            # library's ('DESCENDING') - see the sentinel note in update().
            rows.sort(key=lambda r: _field(r[1], field) or '',
                      reverse=str(direction).lower().startswith('desc'))
        if self._cap is not None:
            rows = rows[:self._cap]
        for doc_id, data in rows:
            yield _Snap(_DocRef(self._db, self._cpath, doc_id), data, detached=True)


class _Collection(_Query):
    def document(self, doc_id=None):
        if doc_id is None:
            doc_id = f'mem{next(_id_counter)}'
        return _DocRef(self._db, self._cpath, doc_id)

    def add(self, data):
        ref = self.document()
        ref.set(data)
        return None, ref


class _Batch:
    def __init__(self):
        self._ops = []

    def set(self, ref, data, merge=False):
        self._ops.append(lambda: ref.set(data, merge=merge))

    def update(self, ref, patch):
        self._ops.append(lambda: ref.update(patch))

    def delete(self, ref):
        self._ops.append(lambda: ref.delete())

    def commit(self, **_kw):
        """D78-2379: a batch writes the store file ONCE. Every operation used
        to save the whole store on its own, so the live engine's one batch of
        personal stamps for a 30-member group chat wrote the file 30 times.
        The lock is held across the batch (it is re-entrant), so no other
        writer can save half of it; `_kw` takes the real client's deadline
        arguments, which an in-memory store has no use for."""
        with _lock:
            _HELD[0] += 1
            try:
                for op in self._ops:
                    op()
            finally:
                _HELD[0] -= 1
                self._ops = []
                if not _HELD[0]:
                    dirty = list(_DIRTY)
                    _DIRTY.clear()
                    for db in dirty:
                        db._save()


def is_store(data):
    """D78-2086: a store is a dict of collections, each a dict of document
    dicts (the rule /api/dev/restore applies to what it is sent)."""
    return isinstance(data, dict) and all(
        isinstance(v, dict) and all(isinstance(doc, dict) for doc in v.values()) for v in data.values())


def _load_store(path):
    """Read a store file, or raise: bad JSON, or JSON that is not a store."""
    with open(path) as f:
        data = json.load(f)
    if not is_store(data):
        raise ValueError('not a store: the file holds %s, not an object of collections of documents'
                         % type(data).__name__ if not isinstance(data, dict) else
                         'not a store: these keys are not collections of documents: %s'
                         % ', '.join(sorted(k for k, v in data.items() if not isinstance(v, dict)
                                            or any(not isinstance(d, dict) for d in v.values()))[:5]))
    return data


class MemDB:
    """persist_path keeps dev data across restarts and hot reloads, so local
    testing never loses its posts mid-session. JSON on disk, dev only."""

    def __init__(self, persist_path=None):
        self._data = {}
        self._persist_path = persist_path
        if persist_path:
            # D78-2080: the store's folder is created, never assumed. START-HERE
            # made local-only/ part of an optional step, and without it every
            # write answered 200 while the save failed, so the next reload lost
            # everything written since boot.
            try:
                os.makedirs(os.path.dirname(os.path.abspath(persist_path)), exist_ok=True)
            except OSError as e:
                print(f'[DEVSTORE] could not create the folder for {persist_path}: {e!r}', flush=True)
        if persist_path and os.path.exists(persist_path):
            try:
                self._data = _load_store(persist_path)
            except Exception as e:
                # Never silently start empty over a damaged file: try the
                # backup, and keep the damaged file aside for recovery.
                # D78-2086: a file that reads as JSON but is not a store (a
                # list, a collection that is not an object) is damaged too.
                # It used to be swapped for an empty store without a word,
                # and its bytes were gone at the second save.
                print(f'[DEVSTORE] could not load {persist_path}: {e!r}', flush=True)
                bak = persist_path + '.bak'
                try:
                    self._data = _load_store(bak)
                    print(f'[DEVSTORE] recovered from {bak}', flush=True)
                except Exception:
                    self._data = {}
                    self._keep_aside(bak)   # D78-1020: no later save may overwrite it
                    print(f'[DEVSTORE] starting EMPTY: neither {persist_path} nor its backup is a readable store', flush=True)
                # D78-2086: the damaged file goes aside under a stamped name too.
                # A fixed '.corrupt' name let the next damaged file replace the
                # first one, the only copy of whatever it held.
                self._keep_aside(persist_path, 'corrupt')
        elif persist_path and os.path.exists(persist_path + '.bak'):
            # D78-1020: the store file is gone but its backup is there (a
            # crash, or a hand deletion). This used to boot EMPTY without a
            # word, and the second write after that boot replaced the backup
            # with the empty store: the last copy of the data. The backup is
            # now loaded, loudly; one that will not read is moved aside under
            # a stamped name, so no save can ever overwrite it.
            bak = persist_path + '.bak'
            try:
                self._data = _load_store(bak)   # D78-2086: a store, not just JSON
                print(f'[DEVSTORE] {persist_path} is missing; recovered from {bak}', flush=True)
            except Exception as e:
                print(f'[DEVSTORE] {persist_path} is missing and {bak} will not load: {e!r}', flush=True)
                self._data = {}
                self._keep_aside(bak)
        if not isinstance(self._data, dict):
            self._data = {}
        if persist_path:
            # D78-2080: say which file this server reads and writes, every boot.
            print(f'[DEVSTORE] store -> {os.path.abspath(persist_path)} ({len(self._data)} collections)', flush=True)
        # Keep generated ids ahead of anything already stored, whichever file
        # the data came from: a recovered store must not re-mint mem<N> ids
        # (D78-1020; the counter used to advance on the main file alone).
        top = 0
        for bucket in self._data.values():
            if not isinstance(bucket, dict):
                continue
            for doc_id in bucket:
                if doc_id.startswith('mem') and doc_id[3:].isdigit():
                    top = max(top, int(doc_id[3:]))
        global _id_counter
        _id_counter = itertools.count(top + 1)

    @staticmethod
    def _keep_aside(path, label='unreadable'):
        """D78-1020: move a store copy that would not read to a stamped name
        beside it, so it survives for a person to recover by hand.

        D78-2086: the stamp carries microseconds and a name already taken is
        never reused, so a second damaged copy in the same second cannot
        replace the first (os.replace overwrites whatever holds the name)."""
        if not os.path.exists(path):
            return
        stamp = time.strftime('%Y%m%d-%H%M%S') + '-%06d' % (int(time.time() * 1e6) % 1000000)
        aside = '%s.%s-%s' % (path, label, stamp)
        n = 1
        while os.path.exists(aside):
            n += 1
            aside = '%s.%s-%s-%d' % (path, label, stamp, n)
        try:
            os.replace(path, aside)
            print(f'[DEVSTORE] kept the unreadable copy as {aside}', flush=True)
        except OSError as e:
            print(f'[DEVSTORE] could not move {path} aside: {e!r}', flush=True)

    def _save_again(self):
        """One later try of a save that failed, and at the end of the process one more: what is only in memory is
        never left there for want of a moment."""
        if getattr(self, '_owed', None) is not None or getattr(self, '_failed', 0) >= _SAVE_AGAIN_MAX:
            return
        self._failed = getattr(self, '_failed', 0) + 1
        if not getattr(self, '_at_exit', False):
            self._at_exit = True
            atexit.register(lambda: self._owed is not None and self._save())

        def later():
            with _lock:
                self._owed = None
                self._save()
        self._owed = threading.Timer(_SAVE_AGAIN_SECS, later)
        self._owed.daemon = True
        try:
            self._owed.start()
        except RuntimeError:   # the process is ending: no thread starts any more
            self._owed = None

    def _save(self):
        """Atomic: write a temp file then rename it over the store, keeping
        the previous file as .bak. A crash mid-write can no longer truncate
        the store, and a failure is reported instead of swallowed.

        D78-1020: the previous file is COPIED to .bak (a hard link where the
        disk allows one, a byte copy otherwise) and never moved, so the store
        file is never absent for an instant. Moving it aside first left a
        window in which a crash kept only the backup."""
        if not self._persist_path:
            return
        if _HELD[0]:
            if self not in _DIRTY:   # D78-2379: a committing batch saves once, at its end
                _DIRTY.append(self)
            return
        tmp = self._persist_path + '.tmp'
        try:
            with open(tmp, 'w') as f:
                json.dump(self._data, f, default=str)
            if os.path.exists(self._persist_path):
                bak = self._persist_path + '.bak'
                bak_tmp = bak + '.tmp'
                try:
                    if os.path.exists(bak_tmp):
                        os.remove(bak_tmp)
                    try:
                        os.link(self._persist_path, bak_tmp)
                    except OSError:
                        shutil.copy2(self._persist_path, bak_tmp)
                    _replace(bak_tmp, bak)
                except OSError as e:
                    print(f'[DEVSTORE] could not refresh the backup (store still saved): {e!r}', flush=True)
            _replace(tmp, self._persist_path)
            self._owed, self._failed = None, 0
        except Exception as e:
            print(f'[DEVSTORE] save failed (data kept in memory, tried again by itself): {e!r}', flush=True)
            self._save_again()

    # Snapshot / restore: the smoke test wraps itself in these so the local
    # store is byte-for-byte what it was before the run (the demo-clean
    # requirement: test residue must never survive a test).
    def snapshot(self):
        return json.loads(json.dumps(self._data, default=str))

    def restore(self, data):
        self._data = json.loads(json.dumps(data, default=str))
        self._save()

    def collection(self, name):
        return _Collection(self, name)

    def get_all(self, refs):
        return [ref.get() for ref in refs]

    def batch(self):
        return _Batch()


# ---------------------------------------------------------------------------
# REL-DEV: the dev server's file storage
# ---------------------------------------------------------------------------
# On the live site photos and videos, saved newsletter drafts, Build it for me
# and the newsletter archive live in Cloud Storage. A dev server on the local
# store above keeps the same objects as plain files beside its store file, one
# folder per bucket (<store file>.storage/<bucket>/<object name>), so every one
# of them works on a copy with no cloud credentials: a receiver's, and Dove's
# own. This is the slice of google.cloud.storage's client that app.py's routes
# use (Client.bucket, Bucket.blob, get_blob, list_blobs and copy_blob, Blob's
# uploads, reads with a byte range, exists, delete, size and etag), answering
# as it does: a missing object is absent, and reading one raises NotFound. A
# name that is not a plain object name (it could climb out of the folder, or
# would not be a file on every system) can never be stored and is absent to
# every read. app.py builds one only under DEV_AUTH_MODE, on this store, when
# no real storage client was built; the address of an object stays the bucket's
# own (https://storage.googleapis.com/<bucket>/<name>), exactly as the live
# server writes it into a record, and MEDIA-WALL's media_out and media_file
# (backend/common.py, app.py) are the only door a page reads a file through.

_BUCKET_NAME = re.compile(r'[a-z0-9][a-z0-9._-]{1,220}[a-z0-9]')
_OBJECT_PART = re.compile(r"[A-Za-z0-9_~@+=,'!-](?:[A-Za-z0-9._~@+=,'!-]*[A-Za-z0-9_~@+=,'!-])?")
_WINDOWS_NAMES = ({'CON', 'PRN', 'AUX', 'NUL'} | {'COM%d' % n for n in range(10)} | {'LPT%d' % n for n in range(10)})
_TMP_DIR = '.tmp'   # beside the buckets; a bucket name never starts with a dot
_tmp_count = itertools.count(1)


def local_object_parts(name):
    """The parts of an object name a local file can hold, or None: a name of at
    most 1024 characters whose parts between the slashes are each made of
    letters, digits and . _ ~ @ + = , ' ! - and neither start nor end with a
    dot, which no system reserves (Windows' CON and the like). '..', '.', an
    empty part, a backslash and a leading slash can never be one."""
    if not isinstance(name, str) or not name or len(name) > 1024:
        return None
    parts = name.split('/')
    for part in parts:
        if not _OBJECT_PART.fullmatch(part) or part.split('.')[0].upper() in _WINDOWS_NAMES:
            return None
    return parts


class _LocalBlob(object):
    def __init__(self, bucket, name):
        self.bucket = bucket
        self.name = name
        self.content_type = None

    def _path(self):
        return self.bucket._path(self.name)

    def _stat(self):
        p = self._path()
        try:
            st = os.stat(p) if p else None
        except OSError:
            return None
        return st if st is not None and os.path.isfile(p) else None

    def exists(self, *a, **kw):
        return self._stat() is not None

    def _missing(self):
        return NotFound('No such object: %s/%s' % (self.bucket.name, self.name))

    def upload_from_string(self, data, content_type=None, *a, **kw):
        """Written whole or not at all: the bytes go to a temporary file first
        and are moved into place, so a reader never meets half an object and
        the last of two writers of one name wins, as in Cloud Storage."""
        path = self._path()
        if path is None:
            raise ValueError('not a name the local storage can hold: %r' % (self.name,))
        raw = data.encode('utf-8') if isinstance(data, str) else bytes(data)
        tmp_dir = os.path.join(self.bucket.client.root, _TMP_DIR)
        os.makedirs(tmp_dir, exist_ok=True)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = os.path.join(tmp_dir, '%d-%d-%d' % (os.getpid(), threading.get_ident(), next(_tmp_count)))
        try:
            with open(tmp, 'wb') as f:
                f.write(raw)
            _replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        self.content_type = content_type

    def upload_from_file(self, fobj, content_type=None, *a, **kw):
        self.upload_from_string(fobj.read(), content_type=content_type)

    def download_as_bytes(self, client=None, start=None, end=None, *a, **kw):
        """The whole object, or the bytes from start to end (both counted, as
        Cloud Storage counts them; end None reads to the last one)."""
        path = self._path()
        try:
            if path is None:
                raise FileNotFoundError(self.name)
            with open(path, 'rb') as f:
                if start:
                    f.seek(start)
                return f.read() if end is None else f.read(max(0, end - (start or 0) + 1))
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError, PermissionError):
            raise self._missing()

    download_as_string = download_as_bytes

    def download_as_text(self, encoding='utf-8', *a, **kw):
        return self.download_as_bytes().decode(encoding)

    def delete(self, *a, **kw):
        path = self._path()
        try:
            if path is None:
                raise FileNotFoundError(self.name)
            os.remove(path)
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            raise self._missing()

    def make_public(self, *a, **kw):
        return None

    def reload(self, *a, **kw):
        return None

    @property
    def size(self):
        st = self._stat()
        return st.st_size if st is not None else None

    @property
    def etag(self):
        st = self._stat()
        return '%x-%x' % (st.st_size, st.st_mtime_ns) if st is not None else None

    @property
    def public_url(self):
        return 'https://storage.googleapis.com/%s/%s' % (self.bucket.name, self.name)


class _LocalBucket(object):
    def __init__(self, client, name):
        if not isinstance(name, str) or not _BUCKET_NAME.fullmatch(name) or '..' in name:
            raise ValueError('not a bucket name: %r' % (name,))
        self.client = client
        self.name = name

    def _root(self):
        return os.path.join(self.client.root, self.name)

    def _path(self, name):
        """The file an object name stands for, at its own real path (nothing
        reached through a link is an object of the bucket, so a link in media/
        never opens a draft), or None."""
        parts = local_object_parts(name)
        if parts is None:
            return None
        root = self._root()
        path = os.path.join(root, *parts)
        real_root = os.path.realpath(root)
        return path if os.path.normcase(os.path.realpath(path)) == os.path.normcase(os.path.join(real_root, *parts)) else None

    def blob(self, name, *a, **kw):
        return _LocalBlob(self, name)

    def get_blob(self, name, *a, **kw):
        b = _LocalBlob(self, name)
        return b if b.exists() else None

    def list_blobs(self, prefix='', *a, **kw):
        """Every object whose name starts with prefix, in name order. Only the
        folder the prefix names is walked."""
        prefix = prefix or ''
        base = self._root()
        start = base
        head = prefix.rsplit('/', 1)[0] if '/' in prefix else ''
        if head:
            parts = local_object_parts(head)
            if parts is None:
                return []
            start = os.path.join(base, *parts)
        found = []
        for dirpath, dirnames, filenames in os.walk(start):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith('.'))
            for fn in filenames:
                rel = os.path.relpath(os.path.join(dirpath, fn), base).replace(os.sep, '/')
                if rel.startswith(prefix) and local_object_parts(rel) is not None:
                    found.append(_LocalBlob(self, rel))
        return sorted(found, key=lambda b: b.name)

    def copy_blob(self, blob, dest_bucket, new_name=None, *a, **kw):
        dst = dest_bucket.blob(new_name or blob.name)
        dst.upload_from_string(blob.download_as_bytes(), content_type=blob.content_type)
        return dst

    def exists(self, *a, **kw):
        return True


class LocalStorage(object):
    """A dev server's file storage, in a folder beside its store file (app.py:
    the store file's path plus '.storage'). The folder is made by the first
    write, never at boot, so the dev supervisor, the reloader's parent and its
    serving child may each build one with no effect on disk."""

    local = True

    def __init__(self, root):
        self.root = os.path.abspath(root)

    def bucket(self, name, *a, **kw):
        return _LocalBucket(self, name)

    get_bucket = bucket

    def list_blobs(self, bucket_or_name, prefix='', *a, **kw):
        b = bucket_or_name if isinstance(bucket_or_name, _LocalBucket) else self.bucket(bucket_or_name)
        return b.list_blobs(prefix=prefix)
