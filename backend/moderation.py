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

# Root words; `_WORD_RE` matches whole words, in any case, with repeated
# letters collapsed ("fuuuck") and common leet swaps.
#
# D78-126: the roots come in two families, because
# one suffix group cannot serve both. Words that genuinely inflect keep the
# full group; the short slur roots take a plural 's' and nothing else, so
# "spicy", "spices", "spicier" and "cocky" are everyday words again while
# "spics" and "cocks" are still caught.
_ROOTS_INFLECT = [
    'fuck', 'motherfuck', 'shit', 'bullshit', 'asshole', 'dickhead', 'bitch', 'bastard',
    'whore', 'slut', 'pussy', 'wanker', 'prick', 'jackass', 'dumbass',
    'nigger', 'nigga', 'faggot', 'retard', 'wetback', 'tranny',
    'porn', 'porno', 'hentai', 'blowjob', 'handjob', 'cumshot', 'dildo', 'orgasm', 'nude', 'nudes', 'xxx',
]
_ROOTS_EXACT = ['cunt', 'cock', 'twat', 'fag', 'spic', 'chink', 'kike']
_ROOTS = _ROOTS_INFLECT + _ROOTS_EXACT
_LEET = {'0': 'o', '1': 'i', '3': 'e', '4': 'a', '5': 's', '7': 't', '@': 'a', '$': 's', '!': 'i'}
_WORD_RE = re.compile(
    r'\b(?:(' + '|'.join(re.escape(r) for r in _ROOTS_INFLECT) + r')(?:s|es|ed|ing|er|ers|y|ier|ies)?'
    r'|(' + '|'.join(re.escape(r) for r in _ROOTS_EXACT) + r')s?)\b', re.I)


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
            return (m.group(1) or m.group(2)).lower()
    return ''


def house_rules_refusal(fields):
    """D78-2107: the refusal for words a door is about to store, or ''.

    `fields` is a list of (noun, text) pairs in the order the form shows
    them; the first text whose words break the house rules is named in the
    sentence ("That name breaks the house rules ..."), the D78-1911 grammar
    chat names already speak. Group names and descriptions, the request
    ticket's messages, event names, descriptions and locations, milestone
    titles and descriptions, and reminder titles and messages all ask here,
    so nothing a teammate reads on a group page, an event corner, the
    calendar or the reminders rail skips the check a post and a comment meet."""
    for noun, text in fields:
        if isinstance(text, str) and check_text(text):
            return f'That {noun} breaks the house rules (vulgar or explicit language). Please rephrase.'
    return ''


def reason_for(word):
    return 'Vulgar or explicit language'
