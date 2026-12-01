"""The secure local address (D79-49): BriteSide installs as a real app on a phone over the Wi-Fi.

Chrome installs a web app only from a secure (https) address, and the local
test server answers on plain http://<computer>:5002, so a phone on the Wi-Fi
could only ever make a browser shortcut. This module gives the local server a
second door into the SAME Flask app, https://<computer>:5443 by default, with
a certificate from a private BriteSide CA that this computer makes for itself:

- One process, one store. The listener is a daemon thread of the serving
  process, so the in-memory store, the build and the one-server port guard are
  the ones the plain door uses, and request.remote_addr stays the phone's real
  address (a forwarding front would turn every phone into 127.0.0.1 and open
  the loopback-only dev doors, D78-952, to the whole Wi-Fi).
- The CA can only ever vouch for private addresses. Its nameConstraints
  extension (critical, permitted only: 10/8, 172.16/12, 192.168/16, 127/8,
  169.254/16 and the DNS names under .local and localhost) is enforced by
  Chrome for a locally trusted root (Chrome 112 and later) and by Android, so
  the certificate a phone trusts once cannot vouch for a public site, even if
  its key ever leaked.
- The files live in .lan-ca/ at the project root (gitignored, dockerignored,
  never zipped): ca.key and server.key are written owner-only (0600), and only
  the public CA certificate is ever served (GET /dev/ca as DER, GET
  /dev/ca.mobileconfig as an iPhone profile). The server certificate names
  every private IPv4 address of this computer, 127.0.0.1, localhost and
  <hostname>.local, lasts 397 days and is made again at boot when an address
  changed, when fewer than 30 days remain, or when the CA changed.

The listener stands where the server stands. arm() wraps
werkzeug.serving.run_simple, which Flask.run calls, so the listener binds the
very host the plain server binds: 0.0.0.0 for the launcher, loopback for the
QA harness, whose sandboxes force the plain server onto 127.0.0.1. app.py
arms it only with phone testing on (DEV_LAN=true, REL-DEV): without it a dev
server answers this computer alone, opens no secure port and makes no CA at
boot (the three /dev doors still answer this computer, and the certificate
door makes one when it is asked). It starts
in the serving process only (with the debug reloader that is the child, never
the reloader parent), so a reload brings it back with the new code, and a
second `python app.py` is refused by the port guard at the top of app.py
before it could ever reach this code.

LAN_HTTPS_PORT chooses the port: unset or blank means 5443, opened only when
the server listens beyond loopback (a phone cannot reach a loopback server
anyway, and a QA sandbox must never take the port Dove's own server uses);
0 turns it off; any other number opens that port wherever the server binds.
A port another program holds never stops the server: the plain door keeps
working and the console says so in one line.

Built with the cryptography package (already installed with authlib). Never
imported by the production server: app.py reaches it only under DEV_AUTH_MODE,
and arms the listener only with phone testing on (DEV_LAN).
"""
import datetime
import hashlib
import ipaddress
import os
import plistlib
import re
import socket
import ssl
import subprocess
import sys
import threading
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CA_DIR = os.path.join(ROOT, '.lan-ca')
DEFAULT_PORT = 5443
CA_NAME = 'BriteSide Local Testing CA (this computer only)'
CA_SHORT = 'BriteSide Local Testing CA'
CA_FILENAME = 'BriteSide-Local-Testing-CA.crt'
PROFILE_FILENAME = 'BriteSide-Local-Testing-CA.mobileconfig'
PERMITTED_NETS = ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.0/8', '169.254.0.0/16')
PERMITTED_DNS = ('local', 'localhost')
CA_DAYS = 3650
SERVER_DAYS = 397      # inside Apple's 398-day ceiling for a TLS server certificate
RENEW_DAYS = 30
HANDSHAKE_SECS = 10    # a connection that never finishes its handshake is dropped, never held

# What this process knows about its own listener: the port it serves on (None
# while it is not serving), the host it bound, and the reason it could not open.
state = {'port': None, 'host': None, 'error': ''}
_lock = threading.Lock()


# --------------------------------------------------------------------------
# Which port, and whether at all
# --------------------------------------------------------------------------

def _loopback(host):
    h = (host or '').strip().lower()
    return h in ('localhost', '::1') or h.startswith('127.')


def wanted_port(host):
    """The port the listener opens beside a server bound to `host`, or None.
    Unset or blank: 5443, only when the server listens beyond loopback. 0: off.
    A number: that port, wherever the server binds. Anything else: off."""
    raw = os.environ.get('LAN_HTTPS_PORT')
    if raw is None or not raw.strip():
        return None if _loopback(host) else DEFAULT_PORT
    try:
        port = int(raw.strip())
    except ValueError:
        return None
    if port <= 0 or port > 65535:
        return None
    return port


# --------------------------------------------------------------------------
# This computer's private addresses
# --------------------------------------------------------------------------

def _private(ip):
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.version == 4 and not a.is_loopback and any(a in ipaddress.ip_network(n) for n in PERMITTED_NETS)


def lan_addresses():
    """Every private IPv4 address of this computer, the one that leads outward
    first. Nothing is sent: a UDP socket's connect only picks a route."""
    found = []

    def add(ip):
        if ip and _private(ip) and ip not in found:
            found.append(ip)
    for target in ('192.0.2.1', '10.255.255.255'):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect((target, 9))
                add(s.getsockname()[0])
            finally:
                s.close()
        except OSError:
            pass
    if sys.platform != 'win32':
        try:
            out = subprocess.run(['ifconfig'], capture_output=True, text=True, timeout=3).stdout
            for ip in re.findall(r'\binet (?:addr:)?(\d+\.\d+\.\d+\.\d+)', out):
                add(ip)
        except Exception:
            pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            add(info[4][0])
    except Exception:
        pass
    return found


def _local_name():
    """<hostname>.local as a DNS name the CA may vouch for, or ''."""
    name = (socket.gethostname() or '').strip().lower()
    if name.endswith('.local'):
        name = name[:-6]
    name = re.sub(r'[^a-z0-9-]+', '-', name.split('.')[0]).strip('-')[:63]
    return (name + '.local') if name else ''


# --------------------------------------------------------------------------
# The CA and the server certificate
# --------------------------------------------------------------------------

def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _after(cert):
    t = getattr(cert, 'not_valid_after_utc', None)
    if t is None:
        t = cert.not_valid_after.replace(tzinfo=datetime.timezone.utc)
    return t


def _write(path, data, private):
    """Atomic, and owner-only for a key: the key is never readable by anyone
    else for a single moment, and a reader never meets half a file."""
    tmp = '%s.tmp-%d' % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if private else 0o644)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    os.replace(tmp, path)


def _paths():
    return {k: os.path.join(CA_DIR, k) for k in ('ca.key', 'ca.pem', 'server.key', 'server.pem')}


def _load(p_key, p_cert):
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    try:
        with open(p_key, 'rb') as f:
            key = serialization.load_pem_private_key(f.read(), password=None)
        with open(p_cert, 'rb') as f:
            cert = x509.load_pem_x509_certificate(f.read())
        return key, cert
    except (OSError, ValueError):
        return None, None


def ensure_ca():
    """(key, certificate) of this computer's BriteSide CA, made on first use."""
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    p = _paths()
    with _lock:
        key, cert = _load(p['ca.key'], p['ca.pem'])
        if key is not None and _after(cert) > _now():
            return key, cert
        os.makedirs(CA_DIR, mode=0o700, exist_ok=True)
        try:
            os.chmod(CA_DIR, 0o700)
        except OSError:
            pass
        key = ec.generate_private_key(ec.SECP256R1())
        host = re.sub(r'[^A-Za-z0-9 .-]+', '', socket.gethostname() or '')[:60] or 'this computer'
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, CA_NAME),
                          x509.NameAttribute(NameOID.ORGANIZATION_NAME, 'BriteSide'),
                          x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, host)])
        now = _now()
        permitted = [x509.IPAddress(ipaddress.ip_network(n)) for n in PERMITTED_NETS] + [x509.DNSName(d) for d in PERMITTED_DNS]
        cert = (x509.CertificateBuilder()
                .subject_name(name).issuer_name(name)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=CA_DAYS))
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                             data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                             crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
                .add_extension(x509.NameConstraints(permitted_subtrees=permitted, excluded_subtrees=None), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                .sign(key, hashes.SHA256()))
        _write(p['ca.key'], key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()), True)
        _write(p['ca.pem'], cert.public_bytes(serialization.Encoding.PEM), False)
        return key, cert


def wanted_names():
    """(ip addresses, dns names) the server certificate must carry today."""
    ips = lan_addresses() + ['127.0.0.1']
    dns = ['localhost'] + ([_local_name()] if _local_name() else [])
    return ips, dns


def _server_ok(cert, ca_cert, ips, dns):
    from cryptography import x509
    from cryptography.hazmat.primitives.asymmetric import ec
    try:
        if cert.issuer != ca_cert.subject:
            return False
        ca_cert.public_key().verify(cert.signature, cert.tbs_certificate_bytes, ec.ECDSA(cert.signature_hash_algorithm))
        if _after(cert) - _now() < datetime.timedelta(days=RENEW_DAYS):
            return False
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        have_ip = set(str(a) for a in san.get_values_for_type(x509.IPAddress))
        have_dns = set(san.get_values_for_type(x509.DNSName))
        return set(ips) <= have_ip and set(dns) <= have_dns
    except Exception:
        return False


def ensure_server():
    """Paths (certificate, key) of a server certificate that is current for
    this computer's addresses, made again when it is not."""
    from cryptography import x509
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    ca_key, ca_cert = ensure_ca()
    p = _paths()
    ips, dns = wanted_names()
    with _lock:
        key, cert = _load(p['server.key'], p['server.pem'])
        if key is not None and _server_ok(cert, ca_cert, ips, dns):
            return p['server.pem'], p['server.key']
        key = ec.generate_private_key(ec.SECP256R1())
        now = _now()
        san = [x509.IPAddress(ipaddress.ip_address(i)) for i in ips] + [x509.DNSName(d) for d in dns]
        # The common name is a phrase, never a host name, so no verifier reads
        # it as a name the constraints would have to cover; the names are in
        # the subjectAltName.
        cert = (x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'BriteSide on this computer')]))
                .issuer_name(ca_cert.subject)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=SERVER_DAYS))
                .add_extension(x509.SubjectAlternativeName(san), critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                             data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                             crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
                .sign(ca_key, hashes.SHA256()))
        _write(p['server.key'], key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                  serialization.NoEncryption()), True)
        _write(p['server.pem'], cert.public_bytes(serialization.Encoding.PEM), False)
        return p['server.pem'], p['server.key']


def ca_der():
    """The CA certificate as DER, the public half only (GET /dev/ca)."""
    from cryptography.hazmat.primitives import serialization
    return ensure_ca()[1].public_bytes(serialization.Encoding.DER)


def mobileconfig():
    """The CA certificate wrapped as an iPhone configuration profile (GET
    /dev/ca.mobileconfig). Its identifiers come from the certificate's own
    fingerprint, so downloading it again replaces the same profile."""
    der = ca_der()
    fp = hashlib.sha256(der).hexdigest()
    ns = uuid.UUID('6b1f4c3e-2d0a-4f9e-9c61-0b7e3a5d2f11')
    payload = {
        'PayloadCertificateFileName': CA_FILENAME,
        'PayloadContent': der,
        'PayloadDescription': 'Lets this iPhone trust BriteSide on your own Wi-Fi.',
        'PayloadDisplayName': CA_SHORT,
        'PayloadIdentifier': 'co.brite.briteside.local-ca.' + fp[:16],
        'PayloadType': 'com.apple.security.root',
        'PayloadUUID': str(uuid.uuid5(ns, 'cert-' + fp)).upper(),
        'PayloadVersion': 1,
    }
    profile = {
        'PayloadContent': [payload],
        'PayloadDescription': 'Lets this iPhone open the secure address of a BriteSide test server on your Wi-Fi. '
                              'It is trusted for private network addresses only, never for a website.',
        'PayloadDisplayName': CA_SHORT,
        'PayloadIdentifier': 'co.brite.briteside.local-ca',
        'PayloadOrganization': 'BriteSide',
        'PayloadRemovalDisallowed': False,
        'PayloadType': 'Configuration',
        'PayloadUUID': str(uuid.uuid5(ns, 'profile-' + fp)).upper(),
        'PayloadVersion': 1,
    }
    return plistlib.dumps(profile, fmt=plistlib.FMT_XML)


# --------------------------------------------------------------------------
# The listener
# --------------------------------------------------------------------------

def _server_class():
    from werkzeug.serving import ThreadedWSGIServer, WSGIRequestHandler

    class _Handler(WSGIRequestHandler):
        def setup(self):
            # The handshake runs here, in this connection's own thread and with
            # a deadline, never inside accept(): a client that connects and
            # says nothing (a port scan, a phone that gave up) can never hold
            # the door shut for everyone else.
            conn = self.request
            conn.settimeout(HANDSHAKE_SECS)
            conn.do_handshake()
            conn.settimeout(None)
            super().setup()

    class _Server(ThreadedWSGIServer):
        def handle_error(self, request, client_address):
            # A phone that does not trust the certificate yet ends the
            # handshake with an alert; that is the phone setup page's own
            # trust check working, not a server fault worth a traceback.
            if isinstance(sys.exc_info()[1], (ssl.SSLError, OSError)):
                return
            return super().handle_error(request, client_address)

    return _Server, _Handler


def _port_free(host, port):
    """Whether host:port can be bound, asked with a socket of our own first:
    werkzeug's server answers a taken port by printing its own two lines and
    calling sys.exit, which would take the whole dev server down with it. On
    Windows a port whose holder shares it can be bound a second time, so there
    it is also asked whether anyone answers on it."""
    if os.name == 'nt':
        for h in ([host] if host not in ('', '0.0.0.0') else ['127.0.0.1'] + lan_addresses()):
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as c:
                    c.settimeout(0.5)
                    if c.connect_ex((h, port)) == 0:
                        return False
            except OSError:   # a name that is no IPv4 address: the bind below answers for it
                pass
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def start(app, host, port):
    """Open the secure door on host:port for `app`, in a daemon thread. Returns
    True when it is serving; on any failure records why and returns False."""
    if not _port_free(host, port):
        state.update(port=None, host=host, error='in use')
        return False
    try:
        cert, key = ensure_server()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        try:
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        except (AttributeError, ValueError):
            pass
        ctx.load_cert_chain(cert, key)
        try:
            ctx.set_alpn_protocols(['http/1.1'])
        except (NotImplementedError, AttributeError):
            pass
        server_cls, handler = _server_class()
        srv = server_cls(host, port, app, handler=handler)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
        srv.ssl_context = ctx   # werkzeug reads it for wsgi.url_scheme 'https'
    except SystemExit:
        # werkzeug's own answer to a port taken between the question above and
        # its bind: an exit. The secure door never ends the server.
        state.update(port=None, host=host, error='in use')
        return False
    except OSError as e:
        state.update(port=None, host=host, error='in use' if getattr(e, 'errno', None) in (48, 98, 10048) else str(e))
        return False
    except Exception as e:
        state.update(port=None, host=host, error='%s: %s' % (type(e).__name__, e))
        return False
    threading.Thread(target=srv.serve_forever, name='briteside-lan-https', daemon=True).start()
    state.update(port=port, host=host, error='')
    return True


def addresses_lines(http_port, port):
    """The console's phone lines: the plain address, then the secure one."""
    ips = lan_addresses()
    if not ips:
        return ['  Phone testing: connect this computer to the same Wi-Fi as the phone.']
    ip = ips[0]
    lines = ['  Phone testing: http://%s:%s' % (ip, http_port)]
    if port:
        lines.append('  Install on a phone (secure): https://%s:%s' % (ip, port))
        lines.append('  The first time on a phone, open http://%s:%s/dev/phone-setup there.' % (ip, http_port))
    return lines


def arm(say=None):
    """Wrap werkzeug.serving.run_simple once, so Flask.run's own call opens the
    secure door beside the plain one, on the plain server's own host (called by
    app.py only with phone testing on, REL-DEV)."""
    import werkzeug.serving as ws
    say = say or (lambda line: print(line, flush=True))
    orig = ws.run_simple
    if getattr(orig, '_briteside_lan', False):
        return

    def run_simple(hostname, port, application, *a, **kw):
        try:
            use_reloader = kw.get('use_reloader', a[0] if a else False)
            child = ws.is_running_from_reloader()
            lan = wanted_port(hostname)
            if not child and not _loopback(hostname):
                # Said once, by the process the person started (the reloader
                # parent, or the only process): which addresses a phone uses.
                for line in addresses_lines(port, lan):
                    say(line)
            if lan and (not use_reloader or child):
                if not start(application, hostname, lan):
                    if state['error'] == 'in use':
                        say('  [LAN] The secure address could not open: another program is using port %d. '
                            'Phones can still test over plain http.' % lan)
                    else:
                        say('  [LAN] The secure address could not open (%s). Phones can still test over plain http.'
                            % state['error'])
        except Exception as e:   # the secure door never takes the plain one down with it
            say('  [LAN] The secure address could not open (%s: %s).' % (type(e).__name__, e))
        return orig(hostname, port, application, *a, **kw)
    run_simple._briteside_lan = True
    ws.run_simple = run_simple


# --------------------------------------------------------------------------
# The phone setup page (GET /dev/phone-setup)
# --------------------------------------------------------------------------

_ICON_PHONE = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
               'stroke-linejoin="round" aria-hidden="true" focusable="false"><rect x="6" y="2" width="12" height="20" rx="2.5"/>'
               '<path d="M11 18h2"/><path d="m9.5 10.5 2 2 3.5-3.5"/></svg>')
_ICON_OK = ('<svg class="ps-i ps-i-ok" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
            'stroke-linejoin="round" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="9.5"/><path d="m8 12.5 2.8 2.8L16.5 9.5"/></svg>')
_ICON_NO = ('<svg class="ps-i ps-i-no" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
            'stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M12 3 4.5 6v5.5c0 4.6 3.1 8.2 7.5 9.5 4.4-1.3 7.5-4.9 7.5-9.5V6z"/>'
            '<path d="M12 8.5v4.5"/><path d="M12 16.2v.1"/></svg>')
_ICON_WAIT = ('<svg class="ps-i ps-i-wait" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
              'aria-hidden="true" focusable="false"><path d="M12 3a9 9 0 1 0 9 9"/></svg>')

_SETUP_STYLE = """<style>
.ps { max-width: 480px; }
@media (min-width: 768px) { .ps { max-width: 640px; } }   /* TOUR-WIDE: on a computer the steps take the break pages' room */
.ps .brk-art { color: var(--brk-calm); }
.ps-trust { display: inline-flex; align-items: center; gap: 8px; margin: 18px 0 0; padding: 8px 14px 8px 12px; border-radius: 999px;
  background: var(--surface-2); box-shadow: inset 0 0 0 1px var(--line); font-size: 14px; font-weight: 600; line-height: 1.35; color: var(--ink); text-align: left; }
.ps-i { width: 18px; height: 18px; flex: none; display: none; }
.ps-trust[data-state="ok"] .ps-i-ok { display: block; color: var(--brk-calm); }
.ps-trust[data-state="no"] .ps-i-no, .ps-trust[data-state="off"] .ps-i-no { display: block; color: var(--brk-caution); }
.ps-trust[data-state="checking"] .ps-i-wait { display: block; color: var(--brk-neutral); animation: psSpin 0.9s cubic-bezier(0.45, 0.05, 0.55, 0.95) infinite; }
@keyframes psSpin { to { transform: rotate(360deg); } }
.ps-lead { align-self: stretch; }
.ps-os { align-self: stretch; text-align: left; margin-top: 28px; }
.ps-h { font-size: 17px; line-height: 1.3; font-weight: 600; color: var(--navy); margin: 0 0 14px; }
.ps-steps { list-style: none; counter-reset: ps; display: flex; flex-direction: column; gap: 14px; }
.ps-steps li { counter-increment: ps; position: relative; padding-left: 38px; font-size: 15px; line-height: 1.55; color: var(--ink); overflow-wrap: anywhere; }
.ps-steps li::before { content: counter(ps); position: absolute; left: 0; top: -1px; width: 26px; height: 26px; border-radius: 50%;
  background: var(--surface-2); box-shadow: inset 0 0 0 1px var(--line); color: var(--navy); font-size: 13px; font-weight: 600;
  display: flex; align-items: center; justify-content: center; }
.ps-steps b { font-weight: 600; color: var(--navy); }
.ps-steps .ps-sub { display: block; margin-top: 4px; font-size: 14px; color: var(--ink-soft); }
.ps .brk-acts { justify-content: flex-start; margin-top: 20px; }
.ps-other { align-self: stretch; text-align: left; margin-top: 28px; border-top: 1px solid var(--line); }
.ps-other > summary { list-style: none; cursor: pointer; display: flex; align-items: center; gap: 8px; min-height: 48px; padding-top: 4px;
  font-size: 15px; font-weight: 600; color: var(--teal-deep); border-radius: 8px; -webkit-tap-highlight-color: transparent; }
.ps-other > summary::-webkit-details-marker { display: none; }
.ps-other > summary svg { width: 16px; height: 16px; transition: transform 0.16s cubic-bezier(0.2, 0, 0, 1); }
.ps-other[open] > summary svg { transform: rotate(90deg); }
.ps-other > summary:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.ps-other .ps-os { margin-top: 8px; }
.ps .brk-note { align-self: stretch; text-align: left; margin-top: 28px; max-width: none; }
@media (prefers-reduced-motion: reduce) { .ps-trust[data-state="checking"] .ps-i-wait { animation-duration: 1.8s; } .ps-other > summary svg { transition: none; } }
</style>"""

_CHEVRON = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
            'stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="m9 6 6 6-6 6"/></svg>')

# The trust check: a request to the secure address's /health resolves only when
# the TLS handshake succeeded, which is exactly "this phone trusts BriteSide".
# no-cors: the answer itself is never read, only whether the connection stood.
_SETUP_SCRIPT = """<script>
(function () {
  var port = %(port)s, el = document.getElementById('psTrust'), words = document.getElementById('psTrustT'), busy = false;
  var say = { ok: 'This phone trusts BriteSide.', no: 'This phone does not trust BriteSide yet.', checking: 'Checking whether this phone trusts BriteSide.' };
  // Trusted, the way forward is the secure address, so it becomes the primary.
  function lead(ok) {
    [].forEach.call(document.querySelectorAll('.ps-os .brk-acts'), function (row) {
      var dl = row.querySelector('[data-ps="dl"]'), go = row.querySelector('[data-ps="go"]');
      if (!dl || !go) return;
      dl.classList.toggle('bs-primary', !ok); dl.classList.toggle('bs-secondary', ok);
      go.classList.toggle('bs-primary', ok); go.classList.toggle('bs-secondary', !ok);
      if (ok) row.insertBefore(go, dl); else row.insertBefore(dl, go);
    });
  }
  function set(s) { if (el.getAttribute('data-state') === s) return; el.setAttribute('data-state', s); words.textContent = say[s]; lead(s === 'ok'); }
  // iPadOS asks for a desktop site, so it is told apart from a Mac by its touch screen and gets its own steps first.
  if (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1) {
    var box = document.getElementById('psLead'), fold = document.querySelector('details.ps-other');
    var now = box && box.querySelector('.ps-os'), want = fold && fold.querySelector('.ps-os[data-os="ios"]');
    if (now && want) {
      fold.replaceChild(now, want); box.appendChild(want);
      fold.querySelector('.ps-sw').textContent = 'Setting up an Android phone instead';
    }
  }
  if (!port || !el) return;
  if (location.protocol === 'https:') { set('ok'); return; }
  function check() {
    if (busy) return;
    busy = true;
    var ctl = (typeof AbortController === 'function') ? new AbortController() : null;
    var t = ctl ? setTimeout(function () { ctl.abort(); }, 5000) : null;
    fetch('https://' + location.hostname + ':' + port + '/health', { mode: 'no-cors', cache: 'no-store', signal: ctl ? ctl.signal : undefined })
      .then(function () { set('ok'); }, function () { set('no'); })
      .then(function () { busy = false; if (t) clearTimeout(t); });
  }
  check();
  addEventListener('focus', check);
  document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'visible') check(); });
})();
</script>"""


def _steps(os_name, secure):
    if os_name == 'android':
        open_step = ('Come back here and tap <b>Open the secure address</b>. On the More page that opens, tap '
                     '<b>Install the app</b>.') if secure else ''
        items = ['Tap <b>Download the certificate</b> below.',
                 'Open Settings, search for <b>CA certificate</b>, tap it, choose <b>Install anyway</b> and pick the file you '
                 'downloaded.<span class="ps-sub bs-words">On a Samsung phone it is under Security and privacy, More security settings, '
                 'Install from device storage.</span>']
        title, dl = 'Android, in Chrome', ('Download the certificate', '/dev/ca')
    else:
        open_step = ('Tap <b>Open the secure address</b>, then the Share button and <b>Add to Home Screen</b>.') if secure else ''
        items = ['Tap <b>Download the profile</b> and allow it.',
                 'Open Settings, tap <b>Profile Downloaded</b>, then <b>Install</b>, and enter your passcode.',
                 'Open Settings, General, About, Certificate Trust Settings, and turn on <b>%s</b>.' % CA_SHORT]
        title, dl = 'iPhone, in Safari', ('Download the profile', '/dev/ca.mobileconfig')
    if open_step:
        items.append(open_step)
    return title, items, dl


def setup_page(host, port, user_agent=''):
    """The phone setup page (D79-49, live-resilient 4.7.2): the break family's
    shell (backend/breakpage.py), the steps for this phone first and the other
    kind folded below, and a live check of whether this phone trusts the CA.
    `host` is the address the phone used; `port` the secure port, or None
    while the secure address is not running."""
    from backend import breakpage as bp
    secure = ('https://%s:%d/#more' % (host, port)) if port else ''
    ios = bool(re.search(r'iPhone|iPad|iPod', user_agent or ''))

    def block(os_name):
        title, items, dl = _steps(os_name, bool(port))
        acts = bp._button(dl[0], dl[1], True).replace('<a ', '<a data-ps="dl" ', 1)
        if secure:
            acts += bp._button('Open the secure address', secure, False).replace('<a ', '<a data-ps="go" ', 1)
        return ('<section class="ps-os" data-os="%s" aria-label="%s"><h2 class="ps-h">%s</h2><ol class="ps-steps">%s</ol>'
                '<div class="brk-acts">%s</div></section>') % (
            os_name, bp._esc(title), bp._esc(title), ''.join('<li class="bs-words">%s</li>' % i for i in items), acts)

    if port:
        trust = ('<p class="ps-trust" id="psTrust" role="status" aria-live="polite" data-state="checking">%s%s%s'
                 '<span id="psTrustT" class="bs-words">Checking whether this phone trusts BriteSide.</span></p>') % (_ICON_OK, _ICON_NO, _ICON_WAIT)
    else:
        trust = ('<p class="ps-trust" id="psTrust" role="status" data-state="off">%s<span id="psTrustT" class="bs-words">The secure address is not '
                 'running on this computer. Start BriteSide with its launcher, then open this page again.</span></p>') % _ICON_NO
    first, other = ('ios', 'android') if ios else ('android', 'ios')
    body = ''.join((
        '<div class="brk k-calm ps" data-brk="phone-setup" role="region" aria-labelledby="brkT">',
        '<div class="brk-art" aria-hidden="true">%s</div>' % _ICON_PHONE,
        '<h1 class="brk-t" id="brkT" tabindex="-1">Set up this phone</h1>',
        '<p class="brk-b">Do this once on each phone. After that, BriteSide installs like any other app.</p>',
        trust,
        '<div id="psLead" class="ps-lead">%s</div>' % block(first),
        '<details class="ps-other"><summary>%s<span class="ps-sw">%s</span></summary>%s</details>'
        % (_CHEVRON, 'Setting up an Android phone instead' if ios else 'Setting up an iPhone instead', block(other)),
        '<p class="brk-note bs-words">The certificate works only for addresses on your own network, never for a website. If your '
        'phone then says the network may be monitored, that note is about this certificate.</p>',
        '</div>',
    ))
    scripts = bp._FOCUS_SCRIPT + (_SETUP_SCRIPT % {'port': int(port) if port else 'null'})
    return bp._page('Set up this phone · BriteSide', body, 200, extra_head=_SETUP_STYLE, scripts=scripts)
