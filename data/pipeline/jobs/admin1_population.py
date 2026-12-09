"""State and province populations: Wikidata population (P1082) of the item carrying each Natural Earth admin-1 unit's
ISO 3166-2 code (P300). Joined on the code only, never by name; a code with no population statement is labeled missing."""
from __future__ import annotations

import re

from . import need, prov
from .companies import _sparql

ADMIN1_POP = {
    'id': 'wikidata_admin1_population',
    'name': 'Wikidata populations of states and provinces',
    'source': 'Wikidata',
    'url': 'https://query.wikidata.org/',
    'license': 'CC0 1.0',
    'confidence': 'low',
    'fields': ['iso_3166_2', 'qid', 'population', 'year'],
    'used_for': 'Population of a state or province when a run is limited to one',
    'max_age_days': 180,
    'note': 'Latest non-deprecated P1082 statement (preferred rank first) on the item whose P300 is the unit\'s ISO 3166-2 '
            'code. Crowd-edited and usually sourced to national statistics offices, but not verified here (docs/DATA-AUDIT.md). '
            'Natural Earth placeholder codes (e.g. "XK-X10~") have no ISO code and are skipped.',
}
CODE = re.compile(r'[A-Z]{2}-[A-Z0-9]{1,3}')
CHUNK = 800  # codes per query: a flat VALUES query, aggregated in Python (GROUP BY over large VALUES overflows the service)
POP_Q = '''SELECT ?code ?item ?pop ?date ?rank WHERE {
  VALUES ?code { %s }
  ?item wdt:P300 ?code ; p:P1082 ?st .
  ?st ps:P1082 ?pop ; wikibase:rank ?rank .
  FILTER(?rank != wikibase:DeprecatedRank)
  OPTIONAL { ?st pq:P585 ?date }
}'''


def pick(rows: list[dict]) -> dict[str, dict]:
    """code → the statement to use: preferred rank first, then the latest date (undated last), then the larger item id
    order for a stable tie-break."""
    best: dict[str, tuple] = {}
    for r in rows:
        try:
            pop = float(r['pop'])
        except (KeyError, ValueError):
            continue
        year = int(r['date'][:4]) if r.get('date', '')[:4].isdigit() else None
        key = (r.get('rank', '').endswith('PreferredRank'), year or 0, r['item'])
        if r['code'] not in best or key > best[r['code']][0]:
            best[r['code']] = (key, {'qid': r['item'], 'population': pop, 'year': year})
    return {code: v for code, (_, v) in best.items()}


def run_admin1_population(fetch, ctx: dict) -> dict:
    codes = sorted({c for c in need(ctx, 'admin1_codes', 'ne_admin1_10m') if c and CODE.fullmatch(c)})
    rows: list[dict] = []
    for i in range(0, len(codes), CHUNK):
        part = codes[i:i + CHUNK]
        rows += _sparql(fetch, POP_Q % ' '.join(f'"{c}"' for c in part))
    found = pick(rows)
    as_of = (fetch.retrieved or ctx['run_started'])[:10]
    p = prov(ADMIN1_POP, as_of, fetch.retrieved or ctx['run_started'])
    out = [{'iso_3166_2': c, **found.get(c, {'qid': None, 'population': None, 'year': None}),
            'missing_reason': None if c in found else 'no population statement on the Wikidata item with this ISO 3166-2 code', **p}
           for c in codes]
    return {'tables': {'admin1_population': out}, 'as_of': as_of}
