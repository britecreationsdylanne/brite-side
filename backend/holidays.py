"""National holidays, computed on the server (D79-18).

One source for every surface that shows a holiday: the feed, a person's
profile and hover card, the calendar grid and the ICS subscription. It
wraps python-holidays (MIT, about 250 countries): public holidays only,
observed days included, English names, lunar and Islamic dates computed
(those marked estimated). The client keeps no holiday table.

- resolve_country(text): a person's free-text Country field to the name
  this module uses ("usa", "US", "USA", "America" -> "United States";
  "UK", "Britain", "England" -> "United Kingdom"; "PH" -> "Philippines";
  any ISO code written in capitals, "ZA" or "ZAF" -> "South Africa"; a
  value that does not match whole is tried on its last comma part, so
  "Cape Town, South Africa" counts). Blank is not resolved here: a blank Country means the United States,
  and team_countries() applies that rule (D42-05).
- canonical_country(text): what a Country writer stores: the resolved
  name, or the words as typed when they do not resolve (never refused).
- team_countries(employees): {country name: [emails]} for the ACTIVE
  roster. A value that does not resolve contributes no holidays.
- holidays_between(start, end, employees): the team's holidays in a date
  range, merged by (date, name) across countries, sorted by date then name;
  a name that is another plus " Day" on the same date is the same holiday
  ("Christmas" and "Christmas Day": one row, the longer name).
- supported_countries(): every country with public holidays, sorted, for
  the Country picker.

Names: "(observed)" reads ", observed" ("Independence Day, observed"); a
name marked "(estimated)" drops the mark and carries estimated: true; two
holidays the library joins on one day ("A; B") are two holidays; a spaced
hyphen between two names becomes a comma (the product's separator law).
The countries the library names only in their own language (Italy) are
given their English names here.

Holidays are computed once per (country, year) per process and cached.
When the library is missing (an environment that has not installed
requirements.txt yet) AVAILABLE is False: the holiday routes say so, and
the calendar and the ICS feed simply carry no holidays. Importing this
module never fails and has no side effects.
"""
import re
import threading
from datetime import date

try:
    import holidays as _lib   # python-holidays (requirements.txt, D79-18)
    if not hasattr(_lib, 'country_holidays'):   # never this module itself
        _lib = None
except Exception:   # pragma: no cover - an environment without the package
    _lib = None

AVAILABLE = _lib is not None
DEFAULT_COUNTRY = 'United States'
MAX_RANGE_DAYS = 400

# D79-18: the registry's module names, title-cased, are the country names
# ("south_africa" -> "South Africa"). These are the ones plain title-casing
# would spell wrong.
_NAME_FIXES = {
    'hongkong': 'Hong Kong',
    'dr_congo': 'DR Congo',
    'guinea_bissau': 'Guinea-Bissau',
    'timor_leste': 'Timor-Leste',
    'heard_island_and_mcdonald_islands': 'Heard Island and McDonald Islands',
    'syrian_arab_republic': 'Syria',
    'bonaire_sint_eustatius_and_saba': 'Bonaire, Sint Eustatius and Saba',
    'saint_helena_ascension_and_tristan_da_cunha': 'Saint Helena, Ascension and Tristan da Cunha',
}
_LOWER_WORDS = {'and', 'of', 'the', 'da'}

# D79-18: the short alias table. Keys are compared after lower-casing,
# dropping dots and a leading "the", and collapsing spaces.
_ALIASES = {
    'usa': 'United States', 'us': 'United States', 'america': 'United States',
    'united states of america': 'United States', 'u s': 'United States', 'u s a': 'United States',
    'uk': 'United Kingdom', 'britain': 'United Kingdom', 'great britain': 'United Kingdom',
    'england': 'United Kingdom', 'scotland': 'United Kingdom', 'wales': 'United Kingdom',
    'northern ireland': 'United Kingdom',
    'ph': 'Philippines', 'republic of the philippines': 'Philippines',
    'korea': 'South Korea', 'republic of korea': 'South Korea',
    'uae': 'United Arab Emirates', 'emirates': 'United Arab Emirates',
    'holland': 'Netherlands', 'czech republic': 'Czechia',
    'turkiye': 'Turkey', 'türkiye': 'Turkey',
    'cote d\'ivoire': 'Ivory Coast', 'côte d\'ivoire': 'Ivory Coast',
    'cape verde': 'Cabo Verde', 'swaziland': 'Eswatini', 'burma': 'Myanmar',
    'macedonia': 'North Macedonia', 'east timor': 'Timor-Leste',
    'drc': 'DR Congo', 'democratic republic of the congo': 'DR Congo',
    'republic of the congo': 'Congo', 'vatican': 'Vatican City',
    'hong kong sar': 'Hong Kong', 'macao': 'Macau', 'syria': 'Syria',
    'russian federation': 'Russia', 'viet nam': 'Vietnam',
}

# D79-18: the countries python-holidays names only in their own language.
# Every other country has English names (en_US where offered).
_ENGLISH_NAMES = {
    'IT': {
        'Capodanno': "New Year's Day",
        'Epifania del Signore': 'Epiphany',
        'Pasqua di Resurrezione': 'Easter Sunday',
        "Lunedì dell'Angelo": 'Easter Monday',
        'Festa della Liberazione': 'Liberation Day',
        'Festa dei Lavoratori': 'Labor Day',
        'Festa della Repubblica': 'Republic Day',
        'Assunzione della Vergine': 'Assumption Day',
        'Tutti i Santi': "All Saints' Day",
        'Immacolata Concezione': 'Immaculate Conception',
        'Natale': 'Christmas Day',
        'Santo Stefano': "Saint Stephen's Day",
        "San Francesco d'Assisi": "Saint Francis of Assisi's Day",
    },
}

_lock = threading.Lock()
_cache = {}          # (code, year) -> [(date, name, estimated)]
_registry = None     # (by_key {folded text: (name, code)}, names {code: name}, codes {ISO code: (name, code)})
_supported = None    # sorted names with public holidays


def _fold(text):
    t = (text or '').strip().lower().replace('.', ' ')
    t = re.sub(r'\s+', ' ', t).strip()
    if t.startswith('the '):
        t = t[4:]
    return t


def _display_name(module_name):
    if module_name in _NAME_FIXES:
        return _NAME_FIXES[module_name]
    words = module_name.split('_')
    return ' '.join(w if (i and w in _LOWER_WORDS) else w.capitalize() for i, w in enumerate(words))


def _load_registry():
    global _registry
    if _registry is not None:
        return _registry
    by_key, names, codes = {}, {}, {}
    if AVAILABLE:
        try:
            countries = _lib.registry.COUNTRIES
        except Exception:
            countries = {}
        for module_name, entry in countries.items():
            try:
                code2, code3 = entry[1], entry[2]
            except (IndexError, TypeError):
                continue
            name = _display_name(module_name)
            names[code2] = name
            for key in (name, module_name.replace('_', ' ')):
                by_key.setdefault(_fold(key), (name, code2))
            # An ISO code counts when it is written as one, in capitals
            # ("ZA", "ZAF"), so a stray word like "no" never reads as Norway.
            for key in (code2, code3):
                codes.setdefault(key, (name, code2))
        by_name = {v[0]: v for v in by_key.values()}
        for alias, target in _ALIASES.items():
            if target in by_name:
                by_key[_fold(alias)] = by_name[target]
    _registry = (by_key, names, codes)
    return _registry


def _lookup(text):
    """(name, code) for a Country value, or None. A value that does not
    match whole is tried on its last comma part, so "Cape Town, South
    Africa" still counts."""
    by_key, _names, codes = _load_registry()

    def one(part):
        found = by_key.get(_fold(part))
        if found is None:
            found = codes.get(re.sub(r'[\s.]', '', part or ''))
        return found
    hit = one(text)
    if hit is None and ',' in (text or ''):
        hit = one(text.rsplit(',', 1)[1])
    return hit


def resolve_country(text):
    """The canonical country name for a typed Country value, or '' when it
    does not resolve (or is blank)."""
    if not (text or '').strip():
        return ''
    hit = _lookup(text)
    return hit[0] if hit else ''


def canonical_country(text):
    """D79-18: what the Country writers store: the resolved name ("usa" is
    saved as "United States"), or the words exactly as typed when they do
    not resolve. Blank stays blank (it means the United States)."""
    text = (text or '').strip()
    return resolve_country(text) or text


def _code_for(name):
    hit = _lookup(name)
    return hit[1] if hit else ''


def _language_for(code):
    try:
        langs = tuple(_lib.country_holidays(code).supported_languages or ())
    except Exception:
        return None
    if 'en_US' in langs:
        return 'en_US'
    for lang in langs:
        if lang.startswith('en'):
            return lang
    return None


def _clean_name(code, raw):
    """(name, estimated) in the product's words."""
    name = (raw or '').strip()
    estimated = False
    m = re.search(r'\s*\(([^)]*)\)\s*$', name)
    if m:
        marks = [p.strip() for p in m.group(1).split(',')]
        if 'estimated' in marks or 'observed' in marks:
            estimated = 'estimated' in marks
            base = name[:m.start()].strip()
            name = base + (', observed' if 'observed' in marks else '')
    base_part, sep, tail = name.partition(', observed')
    base_part = _ENGLISH_NAMES.get(code, {}).get(base_part, base_part)
    name = base_part + sep + tail
    name = re.sub(r'\s+-\s+', ', ', name)   # the separator law: no spaced hyphen
    return name, estimated


def _year_holidays(code, year):
    key = (code, year)
    with _lock:
        if key in _cache:
            return _cache[key]
    rows = []
    if AVAILABLE and code:
        try:
            cal = _lib.country_holidays(code, years=year, language=_language_for(code),
                                        categories=('public',), observed=True)
            for day in sorted(cal.keys()):
                for raw in cal.get_list(day):
                    name, est = _clean_name(code, raw)
                    if name:
                        rows.append((day, name, est))
        except Exception:
            rows = []
    with _lock:
        _cache[key] = rows
    return rows


def team_countries(employees):
    """D79-18: {country name: [emails]} for the active roster. Blank means
    the United States (D42-05); a value that does not resolve counts for
    no country. Countries are ordered by headcount, largest first."""
    out = {}
    for e in employees or []:
        if e.get('active') is False:
            continue
        email = (e.get('email') or '').strip().lower()
        if not email:
            continue
        raw = (e.get('country') or '').strip()
        name = resolve_country(raw) if raw else DEFAULT_COUNTRY
        if name:
            out.setdefault(name, []).append(email)
    ordered = sorted(out.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    return {k: sorted(v) for k, v in ordered}


def holidays_between(start, end, employees=None, countries=None):
    """D79-18: the team's public holidays from `start` to `end` (dates,
    both included), merged by (date, name): [{date, name, countries,
    estimated}], sorted by date then name. A holiday's countries follow the
    team's headcount order. `countries` (a team_countries() answer) may be
    passed in to save a second roster pass."""
    if not AVAILABLE or not start or not end or end < start:
        return []
    team = countries if countries is not None else team_countries(employees)
    order = {name: i for i, name in enumerate(team)}
    merged = {}
    for name in team:
        code = _code_for(name)
        if not code:
            continue
        for year in range(start.year, end.year + 1):
            for day, hname, est in _year_holidays(code, year):
                if day < start or day > end:
                    continue
                row = merged.setdefault((day, hname), {'date': day.isoformat(), 'name': hname,
                                                       'countries': [], 'estimated': False})
                if name not in row['countries']:
                    row['countries'].append(name)
                row['estimated'] = row['estimated'] or est
    # One holiday under two names: the library calls India's "Christmas" and
    # the United States' "Christmas Day". On one day, a name that is another
    # plus " Day" (", observed" kept apart) is the same holiday: one row in the
    # longer name, naming every country (FEED-2, the review of 2026-11-07).
    for day, hname in sorted(merged, key=lambda k: (k[0], len(k[1]))):
        base, sep, tail = hname.partition(', observed')
        longer = (day, base + ' Day' + sep + tail)
        if longer in merged and (day, hname) in merged:
            row, into = merged.pop((day, hname)), merged[longer]
            for c in row['countries']:
                if c not in into['countries']:
                    into['countries'].append(c)
            into['estimated'] = into['estimated'] or row['estimated']
    for row in merged.values():
        row['countries'].sort(key=lambda c: order.get(c, 1 << 20))
    return [merged[k] for k in sorted(merged, key=lambda k: (k[0], k[1]))]


def supported_countries():
    """D79-18: every country python-holidays knows that has public
    holidays, by name, sorted: the Country picker's list."""
    global _supported
    if _supported is not None:
        return list(_supported)
    names = _load_registry()[1]
    year = date.today().year
    keep = []
    for code, name in names.items():
        if _year_holidays(code, year) or _year_holidays(code, year + 1):
            keep.append(name)
    _supported = sorted(set(keep))
    return list(_supported)


def countries_phrase(countries):
    """D79-18: the countries inside an ICS summary's brackets: one to three
    are named ("United States, South Africa and Philippines"), more are
    counted ("8 countries")."""
    countries = list(countries or [])
    if len(countries) > 3:
        return '%d countries' % len(countries)
    if len(countries) <= 1:
        return countries[0] if countries else ''
    return ', '.join(countries[:-1]) + ' and ' + countries[-1]

