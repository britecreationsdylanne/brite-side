"""The local dev server's supervisor (D78-2083). Never used in production.

`python app.py` with FLASK_DEBUG=true (the .env.example default, and the way
START-HERE step 4 runs the app) serves through werkzeug's reloader: a reloader
parent holds the port and starts a serving child again whenever a file
changes. When that child ends with anything but the reloader's own "start me
again" code (a syntax error saved mid-edit, a crash on boot, a kill), the
parent exits with it and the server is gone for good: saving the fix brings
nothing back. Dove's launcher hid this behind its restart loop; a receiver
runs app.py bare and met a dead server.

So app.py hands its first process to supervise(), which runs the real server
as a child (marked BRITESIDE_SUPERVISED=1, so it serves instead of supervising)
in a process group of its own, and reads each exit:

- 0, or a stop signal (Ctrl-C, SIGTERM, SIGHUP when the window closes, a kill
  of the processes that hold the port): a person stopped it, so the
  supervisor stops too;
- a refusal, the one-server guard's own code (app.py EXIT_ALREADY_RUNNING:
  another server holds the port) or the configuration refusal's (EX_CONFIG,
  app.py EXIT_CONFIG_REFUSED: a setting the server will not start with,
  named on its [FATAL] line): the server has said why, and starting it again
  could never succeed, so the code is returned at once, however long the
  server ran, and never retried. REL-BOOT: a refused setting lives in .env or
  the environment, never in a .py file, so the wait below for a saved .py
  file never ended, and a value the supervisor itself started with reaches
  every server it starts again unchanged (dotenv never overrides a variable
  already set), so a fixed .env reaches only a server started afresh;
- killed by any other signal (a SIGKILL, a crash signal): start it again
  right away, up to KILLS_PER_MINUTE times a minute;
- any other exit after a healthy run of RUN_OK_SECS or more: start it again
  right away;
- any other exit sooner (a syntax error, an import error, a crash on boot),
  or kills past the limit: wait until a .py file the server runs changes,
  then start it again, so a mistake waits for its fix instead of
  crash-looping.

Every stop signal the supervisor receives is passed on to the whole server
group, and whatever is left of a group after its server exits (a serving
child orphaned by a killed reloader parent would keep the port) is removed
before the next start.
"""
import os
import signal
import subprocess
import sys
import time

RUN_OK_SECS = 10.0
KILLS_PER_MINUTE = 3
POLL_SECS = 1.0
EX_CONFIG = 78   # app.py EXIT_CONFIG_REFUSED (D78-2989): sysexits.h's configuration error, never retried (REL-BOOT)
WATCH_DIRS = ('backend', 'config')
_POSIX = hasattr(os, 'killpg')
_STOP_SIGNALS = {signal.SIGINT, signal.SIGTERM} | ({signal.SIGHUP} if hasattr(signal, 'SIGHUP') else set())


def _code_state(root):
    """Modification times of the Python files the server runs."""
    paths = [os.path.join(root, 'app.py')]
    for d in WATCH_DIRS:
        for dirpath, dirnames, filenames in os.walk(os.path.join(root, d)):
            dirnames[:] = [n for n in dirnames if n != '__pycache__']
            paths.extend(os.path.join(dirpath, f) for f in filenames if f.endswith('.py'))
    state = {}
    for p in paths:
        try:
            state[p] = os.stat(p).st_mtime_ns
        except OSError:
            pass
    return state


def _signal_of(rc):
    """The signal that ended the server, or None. A process killed by a
    signal reports -N; werkzeug's reloader parent passes its own child's -N on
    through sys.exit(-N), which the operating system reports as 256 - N; a
    shell wrapper reports 128 + N."""
    if rc < 0:
        return -rc
    if 192 <= rc <= 255:
        return 256 - rc
    if 128 < rc < 192:
        return rc - 128
    return None


def _signal_group(proc, sig):
    """Send sig to the server's whole process group (POSIX), or to the server."""
    try:
        if _POSIX:
            os.killpg(proc.pid, sig)
        elif proc.poll() is None:
            proc.terminate()
    except (OSError, ValueError):
        pass


def _windows_job():
    """Windows has no process groups that can be signalled, so there a job holds
    this supervisor and everything started under it. Answers a function that
    ends every process of the job but this one (what a SIGKILL of the group
    does elsewhere); the system itself ends them all when this process ends,
    however it ends. None when Windows refuses the job."""
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64),
                    ('LimitFlags', wintypes.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t),
                    ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD),
                    ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD), ('SchedulingClass', wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [('Basic', Basic), ('IoInfo', ctypes.c_uint64 * 6), ('ProcessMemoryLimit', ctypes.c_size_t),
                    ('JobMemoryLimit', ctypes.c_size_t), ('PeakProcessMemoryUsed', ctypes.c_size_t),
                    ('PeakJobMemoryUsed', ctypes.c_size_t)]

    class Pids(ctypes.Structure):
        _fields_ = [('Assigned', wintypes.DWORD), ('InList', wintypes.DWORD), ('Ids', ctypes.c_size_t * 1024)]

    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    k32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
    k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return None
    limits = Extended()
    limits.Basic.LimitFlags = 0x2000 | 0x800   # KILL_ON_JOB_CLOSE; BREAKAWAY_OK: a child that asks to leave still may
    if not (k32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            and k32.AssignProcessToJobObject(job, k32.GetCurrentProcess())):
        k32.CloseHandle(job)
        return None

    def end_the_rest():
        for _again in range(5):   # a process may start another while this ends it
            pids = Pids()
            if (not k32.QueryInformationJobObject(job, 3, ctypes.byref(pids), ctypes.sizeof(pids), None)
                    and ctypes.get_last_error() != 234):   # ERROR_MORE_DATA: the list holds the first 1,024
                return
            rest = [p for p in pids.Ids[:pids.InList] if p != os.getpid()]
            if not rest:
                return
            for p in rest:
                h = k32.OpenProcess(0x101001, False, p)   # SYNCHRONIZE, TERMINATE, QUERY_LIMITED_INFORMATION
                if not h:
                    continue
                ours = wintypes.BOOL()   # Windows reuses numbers: end it only if this very process is in the job
                if k32.IsProcessInJob(h, job, ctypes.byref(ours)) and ours.value:
                    k32.TerminateProcess(h, 1)
                    k32.WaitForSingleObject(h, 5000)
                k32.CloseHandle(h)
    return end_the_rest


def _job_or_none():
    """_windows_job, and None (said in one line) when anything about it fails: the server starts either way."""
    try:
        job = _windows_job()
    except Exception as e:
        job, why = None, '%s: %s' % (type(e).__name__, e)
    else:
        why = 'Windows refused it'
    if job is None:
        print('[APP] No job object for this server (%s). If a part of it is ended, another part may keep the port.' % why, flush=True)
    return job


def supervise(app_path, argv, already_running_code):
    """Run app.py under supervision until a person stops it; return the exit code."""
    root = os.path.dirname(os.path.abspath(app_path))
    env = dict(os.environ, BRITESIDE_SUPERVISED='1')
    state = {'proc': None, 'stop': False}
    end_the_rest = _job_or_none() if os.name == 'nt' else None

    def _on_stop(signum, _frame):
        state['stop'] = True
        if state['proc'] is not None:
            _signal_group(state['proc'], signum)

    for sig in _STOP_SIGNALS - {signal.SIGINT}:
        try:
            signal.signal(sig, _on_stop)
        except (ValueError, OSError):
            pass

    def _finish(proc):
        """Wait for a stopping server (10 s), then clear its group."""
        try:
            proc.wait(timeout=10)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            pass
        if _POSIX:
            _signal_group(proc, signal.SIGKILL)
        elif proc.poll() is None:
            proc.kill()
        if end_the_rest:
            end_the_rest()
        return 0

    while True:
        started = time.time()
        before = _code_state(root)
        proc = subprocess.Popen([sys.executable, os.path.abspath(app_path)] + list(argv), env=env,
                                start_new_session=_POSIX)
        state['proc'] = proc
        try:
            rc = proc.wait()
        except KeyboardInterrupt:
            _signal_group(proc, signal.SIGINT)
            return _finish(proc)
        if _POSIX:
            _signal_group(proc, signal.SIGKILL)   # an orphaned serving child would keep the port
        if end_the_rest:
            end_the_rest()
        if state['stop'] or rc == 0:
            return 0
        if rc in (already_running_code, EX_CONFIG):
            # A refusal: the server printed why, and no start could change it (REL-BOOT: a configuration
            # refusal used to fall through to the wait for a saved .py file below, and hang for good).
            return rc
        sig = _signal_of(rc)
        if sig in _STOP_SIGNALS:
            print('[APP] BriteSide was stopped (signal %d), so its supervisor stops too.' % sig, flush=True)
            return 0
        now = time.time()
        if sig is not None:
            # Killed (SIGKILL, a crash signal): not a mistake in the code, so it
            # starts again at once, however soon after its own start it came.
            # More than KILLS_PER_MINUTE in a minute is a loop, and waits.
            kills = [t for t in state.get('kills', []) if now - t < 60] + [now]
            state['kills'] = kills
            if len(kills) <= KILLS_PER_MINUTE:
                print('[APP] BriteSide was killed (signal %d). Starting it again.' % sig, flush=True)
                time.sleep(POLL_SECS)
                continue
        elif now - started >= RUN_OK_SECS:
            print('[APP] BriteSide stopped unexpectedly (exit code %d). Starting it again.' % rc, flush=True)
            time.sleep(POLL_SECS)
            continue
        print('[APP] BriteSide stopped with an error (exit code %d). Fix the file named above and save it: '
              'the server starts again by itself. Press Ctrl-C to quit. If it says "No module named" and the name is '
              'that of a library (not of a file of BriteSide, and not a misspelling), that library is missing: press '
              'Ctrl-C and ask Claude to install requirements.lock into the virtual environment (START-HERE, Step 4), '
              'then start app.py again.' % rc, flush=True)
        try:
            while _code_state(root) == before:
                if state['stop']:
                    return 0
                time.sleep(POLL_SECS)
        except KeyboardInterrupt:
            return 0
        print('[APP] A file changed. Starting BriteSide again.', flush=True)
