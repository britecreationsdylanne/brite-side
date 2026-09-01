"""In-memory Firestore stand-in, used ONLY in DEV_AUTH_MODE when the real
Firestore client is unavailable. It lets the whole social layer (posts,
reactions, comments, notifications, the seeder) run locally with zero
credentials so the app can be tested end to end. Data lives in process memory
and disappears on restart, which is exactly right for local testing.

It implements just the slice of the Firestore API that backend/feed.py uses:
collections, documents, subcollections, add/get/set/update/delete/create,
where ==/<, order_by, limit, stream, get_all, batch, and the Increment /
ArrayUnion / ArrayRemove sentinels. Never used in production: app.py only
hands feed.py a real client there, and without DEV_AUTH_MODE feed endpoints
keep returning 503 exactly as before.
"""
import itertools
import json
import os
import threading

_id_counter = itertools.count(1)
_lock = threading.RLock()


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


class Query:
    ASCENDING = 'asc'
    DESCENDING = 'desc'


class _Snap:
    def __init__(self, ref, data):
        self.reference = ref
        self._data = dict(data) if data is not None else None

    @property
    def exists(self):
        return self._data is not None

    @property
    def id(self):
        return self.reference.id

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


def _deep_merge(target, data):
    """Firestore's set(merge=True) semantics: nested maps merge key by key
    instead of being replaced wholesale (a shallow update() used to wipe
    other participants' read markers in a thread's `reads` map)."""
    for k, v in data.items():
        if isinstance(v, dict) and isinstance(target.get(k), dict):
            _deep_merge(target[k], v)
        else:
            target[k] = v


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
            self._bucket()[self.id] = dict(data)
            self._db._save()

    def set(self, data, merge=False):
        with _lock:
            if merge and self.id in self._bucket():
                _deep_merge(self._bucket()[self.id], data)
            else:
                self._bucket()[self.id] = dict(data)
            self._db._save()

    def update(self, patch):
        if self.id not in self._bucket():
            raise NotFound(self.path)   # Firestore raises on update() of a missing doc
        with _lock:
            doc = self._bucket().setdefault(self.id, {})
            for key, value in patch.items():
                parts = key.split('.')
                target = doc
                for part in parts[:-1]:
                    target = target.setdefault(part, {})
                leaf = parts[-1]
                # Match sentinels by class name, not isinstance: when the real
                # google-cloud-firestore library is installed but its client
                # can't connect (creds exist on the machine but are unusable),
                # feed.py's _fx is the real module and hands us ITS sentinel
                # objects. Their attrs differ too: real Increment carries
                # .value, ours carries .n.
                kind = type(value).__name__
                if kind == 'Increment':
                    n = value.n if isinstance(value, Increment) else value.value
                    target[leaf] = (target.get(leaf) or 0) + n
                elif kind == 'ArrayUnion':
                    cur = list(target.get(leaf) or [])
                    for v in value.values:
                        if v not in cur:
                            cur.append(v)
                    target[leaf] = cur
                elif kind == 'ArrayRemove':
                    cur = [v for v in (target.get(leaf) or []) if v not in value.values]
                    target[leaf] = cur
                else:
                    target[leaf] = value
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
        with _lock:
            rows = [(doc_id, dict(d)) for doc_id, d in
                    self._db._data.get(self._cpath, {}).items()]
        for field, op, value in self._filters:
            if op == '==':
                rows = [r for r in rows if r[1].get(field) == value]
            elif op == '<':
                rows = [r for r in rows if (r[1].get(field) or '') < value]
            elif op == '>':
                rows = [r for r in rows if (r[1].get(field) or '') > value]
        if self._order:
            field, direction = self._order
            # Accept both our Query.DESCENDING ('desc') and the real
            # library's ('DESCENDING') — see the sentinel note in update().
            rows.sort(key=lambda r: r[1].get(field) or '',
                      reverse=str(direction).lower().startswith('desc'))
        if self._cap is not None:
            rows = rows[:self._cap]
        for doc_id, data in rows:
            yield _Snap(_DocRef(self._db, self._cpath, doc_id), data)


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

    def commit(self):
        for op in self._ops:
            op()
        self._ops = []


class MemDB:
    """persist_path keeps dev data across restarts and hot reloads, so local
    testing never loses its posts mid-session. JSON on disk, dev only."""

    def __init__(self, persist_path=None):
        self._data = {}
        self._persist_path = persist_path
        if persist_path and os.path.exists(persist_path):
            try:
                with open(persist_path) as f:
                    self._data = json.load(f)
                # keep generated ids ahead of anything already stored
                top = 0
                for bucket in self._data.values():
                    for doc_id in bucket:
                        if doc_id.startswith('mem') and doc_id[3:].isdigit():
                            top = max(top, int(doc_id[3:]))
                global _id_counter
                _id_counter = itertools.count(top + 1)
            except Exception as e:
                # Never silently start empty over a damaged file: try the
                # backup, and keep the damaged file aside for recovery.
                print(f'[DEVSTORE] could not load {persist_path}: {e!r}', flush=True)
                bak = persist_path + '.bak'
                try:
                    with open(bak) as f:
                        self._data = json.load(f)
                    print(f'[DEVSTORE] recovered from {bak}', flush=True)
                except Exception:
                    self._data = {}
                try:
                    os.replace(persist_path, persist_path + '.corrupt')
                except OSError:
                    pass

    def _save(self):
        """Atomic: write a temp file then rename it over the store, keeping
        the previous file as .bak. A crash mid-write can no longer truncate
        the store, and a failure is reported instead of swallowed."""
        if not self._persist_path:
            return
        tmp = self._persist_path + '.tmp'
        try:
            with open(tmp, 'w') as f:
                json.dump(self._data, f, default=str)
            if os.path.exists(self._persist_path):
                try:
                    os.replace(self._persist_path, self._persist_path + '.bak')
                except OSError:
                    pass
            os.replace(tmp, self._persist_path)
        except Exception as e:
            print(f'[DEVSTORE] save failed (data kept in memory): {e!r}', flush=True)

    # Snapshot / restore: the smoke test wraps itself in these so the local
    # store is byte-for-byte what it was before the run (Dove's demo-clean
    # rule: test residue must never survive a test).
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
