"""Research core: findings the model proposes, graded and checked by code.

A finding is official ('government') or 'peer_reviewed' only when its excerpt occurs on a page the researcher actually
fetched and carries its value, every other number its claim states occurs on that page, and its publisher's domain grades that way
(library/sources.json). Everything else is 'other', which the data audit counts as a guess."""
from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from .models import AppliesTo, Finding
from .voices import numbers_ok

SOURCES = Path(__file__).parent / 'library' / 'sources.json'
EXCERPT_MAX = 300
CLAIM_MAX = 200
_LETTERS = str.maketrans('0123456789', 'ghijklmnop')  # ids without digits: they sit in prose-checked text


@lru_cache(maxsize=1)
def _sources() -> dict:
    return json.loads(SOURCES.read_text())


def _matches(host: str, entry: str) -> bool:
    return host.endswith(entry) if entry.startswith('.') else host == entry or host.endswith('.' + entry)


def grade(url: str) -> str:
    host = (urlparse(url).hostname or '').lower()
    s = _sources()
    if not host or any(_matches(host, e) for e in s['never'] + s['republishers']):
        return 'other'
    for tier in ('government', 'peer_reviewed'):
        if any(_matches(host, e) for e in s[tier]):
            return tier
    return 'other'


def _norm(text: str) -> str:
    return ' '.join((text or '').casefold().split())


def _num_text(value: float | None) -> str:
    if value is None:
        return ''
    return str(int(value)) if float(value).is_integer() else f'{value:.10g}'


def verify(claim: str, value: float | None, excerpt: str, page_text: str) -> bool:
    """The excerpt is on the page (case and whitespace aside) and carries the value; every other number the claim states
    (a date, the event's magnitude) occurs somewhere on that fetched page. Ruled 2026-11-29: the strict rule (all claim
    numbers in the excerpt) verified 4 of 10 live findings, each failing only on context like 'the 2025 Mw 6.2 quake'."""
    ex = _norm(excerpt)
    return bool(ex) and ex in _norm(page_text) and numbers_ok(_num_text(value), excerpt) and numbers_ok(claim, page_text)


def make_finding(raw: dict, pages: dict[str, str], retrieved: str) -> Finding:
    """raw: one item of the researcher's answer. pages: url → text of every page it fetched."""
    excerpt = (raw.get('excerpt') or '')[:EXCERPT_MAX]
    url = raw.get('url') or ''
    value = raw.get('value')
    page = pages.get(url)
    ok = page is not None and verify(raw.get('claim', ''), value, excerpt, page)
    fid = 'f:' + hashlib.sha256(f'{url}|{excerpt}|{value}'.encode()).hexdigest()[:12].translate(_LETTERS)
    return Finding(id=fid, claim=(raw.get('claim') or '')[:CLAIM_MAX], value=value, unit=raw.get('unit') or '', as_of=raw.get('as_of'), url=url,
                   publisher=raw.get('publisher') or (urlparse(url).hostname or ''), excerpt=excerpt, retrieved=retrieved,
                   tier=grade(url) if ok else 'other', verified=ok,
                   applies_to=AppliesTo(iso3=[i.upper() for i in raw.get('iso3') or []], prior_keys=list(raw.get('prior_keys') or []),
                                        topic=raw.get('topic') or ''))


def counts(findings: list[Finding]) -> dict[str, int]:
    return {t: sum(f.tier == t for f in findings) for t in ('government', 'peer_reviewed', 'other')}


_WORD = re.compile(r'[a-z0-9]+')


def search(findings: list[Finding], query: str, iso3: str | None = None, k: int = 8) -> list[Finding]:
    """Keyword overlap over claim, excerpt and topic; optional country filter. ponytail: linear scan, fine to ~10k findings."""
    q = set(_WORD.findall(query.lower()))
    scored = []
    for f in findings:
        if iso3 and f.applies_to.iso3 and iso3.upper() not in f.applies_to.iso3:
            continue
        s = len(q & set(_WORD.findall(f'{f.claim} {f.excerpt} {f.applies_to.topic}'.lower())))
        if s or not q:
            scored.append((s, f))
    return [f for _, f in sorted(scored, key=lambda x: -x[0])[:k]]
