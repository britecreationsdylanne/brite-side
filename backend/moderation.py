"""System moderation (D4-21): vulgar or explicit words are caught the moment a
post or comment is written, in-process, with no delay and no external call.

- A hit hides the POST for everyone except its author, who sees it marked
  "Hidden: <reason>"; comments with a hit are refused outright (400) so the
  author can rephrase.
- Every system catch is written to `post_reports` with `source 'system'`
  and every editor is notified; an editor can dismiss the report, which
  restores the post (the record stays), or mark it actioned (stays hidden).
- Images and gestures cannot be judged here: that needs an external vision
  service (pass 4). The word list is deliberately conservative: it targets
  slurs and explicit sexual or violent vulgarity, not everyday language, so
  false positives are rare and admins rarely need to act after the fact.
"""
import re

# Root words; `_WORD_RE` matches whole words with common suffixes, in any
# case, with repeated letters collapsed ("fuuuck") and common leet swaps.
_ROOTS = [
    'fuck', 'motherfuck', 'shit', 'bullshit', 'cunt', 'asshole', 'dickhead', 'bitch', 'bastard',
    'whore', 'slut', 'cock', 'pussy', 'twat', 'wanker', 'prick', 'jackass', 'dumbass',
    'nigger', 'nigga', 'faggot', 'fag', 'retard', 'spic', 'chink', 'kike', 'wetback', 'tranny',
    'porn', 'porno', 'hentai', 'blowjob', 'handjob', 'cumshot', 'dildo', 'orgasm', 'nude', 'nudes', 'xxx',
]
_LEET = {'0': 'o', '1': 'i', '3': 'e', '4': 'a', '5': 's', '7': 't', '@': 'a', '$': 's', '!': 'i'}
_WORD_RE = re.compile(r'\b(' + '|'.join(re.escape(r) for r in _ROOTS) + r')(s|es|ed|ing|er|ers|y|ier|ies)?\b', re.I)


def _normalize(text):
    t = ''.join(_LEET.get(c, c) for c in (text or ''))
    t = re.sub(r'(.)\1{2,}', r'\1', t)          # fuuuuck -> fuck
    t = re.sub(r'[\*\.\-_]+(?=\w)', '', t)       # f*ck / f.u.c.k -> fck / fuck (partial)
    t = re.sub(r'\b(?:\w )+\w\b', lambda m: m.group(0).replace(' ', ''), t)   # f u c k -> fuck
    return t


def check_text(text):
    """Return the first offending word (lowercased root) or '' when clean."""
    if not text:
        return ''
    for candidate in (text, _normalize(text)):
        m = _WORD_RE.search(candidate)
        if m:
            return m.group(1).lower()
    return ''


def reason_for(word):
    return 'Vulgar or explicit language'
