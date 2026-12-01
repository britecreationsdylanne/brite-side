/* BriteSide service worker (D44-01). Its first job is to make the app
   INSTALLABLE - Android only offers a real standalone install when a
   fetch-handling worker exists.

   D78-1509: its second job is to open the installed app when the
   connection is down. The network stays the source of truth (the D30-R5
   stale-shell guarantee): the app page and the files under /static/ are
   always fetched fresh first, and only a fetch that FAILS is answered
   from the copy saved on the last good load. So a deploy is still live on
   the next open, and a dropped connection opens BriteSide's own page,
   which says it is offline, instead of the browser's error page (D78-1712:
   it says so with the connection note under the top bar and the feed's
   offline card; the bottom strip D78-1509 first added was retired by
   D78-1561).

   What is never kept: anything under /api/ (the app's data, which says
   honestly that it could not load), any answer that is not a plain 200
   from this server (a redirect to sign-in is never saved as the app), and
   the saved page and the saved files the moment anyone signs in, signs out
   or switches seats: the page carries the signed-in person's name, and
   STATIC-WALL, every file of the app but the sign-in pages' own is for
   signed-in people only (the install pictures carry colleagues' names), so
   a device left signed out never opens them from what it saved, offline or
   not. Signing in and out are navigations this worker sees (SIGNIN_PATHS
   below); the signed-out card and the Local testing seat switch are not, so
   the page deletes the same caches itself before it reloads (sessionExpired,
   and devSwitch since D78-1711, through BriteLink.clearSaved). And a saved
   copy goes the moment the server refuses it (401 or 403): a session that
   ends with no sign-out page (its 30 days, Sign out everywhere, access
   turned off) drops each file on its next ask. */
var SHELL_CACHE = 'briteside-shell-v1';   // index.html's sessionExpired and devSwitch delete this same name
var STATIC_CACHE = 'briteside-static-v1';   // STATIC-WALL: and this one (BriteLink.clearSaved)
var KEEP = [SHELL_CACHE, STATIC_CACHE];
var SHELL_PATHS = { '/': 1, '/entry': 1 };
var SIGNIN_PATHS = /^\/(auth\/|dev\/login)/;

self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (e) {
    e.waitUntil(caches.keys().then(function (names) {
        return Promise.all(names.filter(function (n) { return KEEP.indexOf(n) === -1; }).map(function (n) { return caches.delete(n); }));
    }).then(function () { return self.clients.claim(); }));
});

function savable(resp) {
    return resp && resp.status === 200 && resp.type === 'basic' && !resp.redirected;
}

// STATIC-WALL (the security review of 2026-11-28, finding 2): the server
// refused this person the file or the page, so its saved copy is theirs no
// more; it goes before the refusal is handed on.
function refused(resp) {
    return resp && (resp.status === 401 || resp.status === 403);
}

function networkFirst(req, cacheName, key) {
    return fetch(req).then(function (resp) {
        if (savable(resp)) {
            var copy = resp.clone();
            caches.open(cacheName).then(function (c) { return c.put(key, copy); }).catch(function () {});
        } else if (refused(resp)) {
            return caches.open(cacheName).then(function (c) { return c.delete(key); })
                .catch(function () {}).then(function () { return resp; });
        }
        return resp;
    }).catch(function (err) {
        return caches.open(cacheName).then(function (c) { return c.match(key); }).then(function (hit) {
            if (hit) return hit;
            throw err;   // nothing saved yet: the browser answers as it always did
        });
    });
}

self.addEventListener('fetch', function (e) {
    var req = e.request;
    if (req.method !== 'GET' || req.headers.has('range')) return;   // a partial media read is the browser's own business
    var url;
    try { url = new URL(req.url); } catch (x) { return; }
    if (url.origin !== self.location.origin) return;
    // Signing in, out, or into another seat: the saved page belongs to the
    // person who was signed in, so it goes before the request does, and
    // STATIC-WALL, the saved files with it: only a signed-in person may read
    // them, and the next one to sign in saves them again.
    if (SIGNIN_PATHS.test(url.pathname)) {
        e.waitUntil(Promise.all([caches.delete(SHELL_CACHE), caches.delete(STATIC_CACHE)]).then(function () {
            // SEC-2 (security.md S2): signing out also takes every seat's saved
            // copy of its reads (index.html's bs-data-v1-<seat>), even when no
            // page of the app runs to clear it (a break page's "Use a different
            // account", a stale tab). The server's Clear-Site-Data "cache" on the
            // same answer clears the browser's own cache, never Cache Storage.
            if (url.pathname !== '/auth/logout') return;
            return caches.keys().then(function (names) {
                return Promise.all(names.filter(function (n) { return n.indexOf('bs-data-') === 0; }).map(function (n) { return caches.delete(n); }));
            });
        }));
        return;   // the request itself goes to the network untouched
    }
    if (req.mode === 'navigate' && SHELL_PATHS[url.pathname]) {
        // One saved page per path, whatever the query or the #address.
        e.respondWith(networkFirst(req, SHELL_CACHE, url.pathname));
        return;
    }
    if (url.pathname.indexOf('/static/') === 0) {
        e.respondWith(networkFirst(req, STATIC_CACHE, url.pathname + url.search));
        return;
    }
    // Everything else, the app's data included, goes to the network as normal.
});
