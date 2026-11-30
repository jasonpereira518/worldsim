"""Reference sets used by modules, and the places a run can be limited to. Membership lists are institutional facts,
not model numbers."""
from __future__ import annotations

EU27 = ['AUT', 'BEL', 'BGR', 'HRV', 'CYP', 'CZE', 'DNK', 'EST', 'FIN', 'FRA', 'DEU', 'GRC', 'HUN', 'IRL', 'ITA', 'LVA', 'LTU',
        'LUX', 'MLT', 'NLD', 'POL', 'PRT', 'ROU', 'SVK', 'SVN', 'ESP', 'SWE']
WORLD = ('', 'world', 'whole world', 'the world', 'global', 'everywhere', 'worldwide')
NOT_REGIONS = ('Antarctica', 'Seven seas (open ocean)')
# common names for snapshot region labels (Natural Earth UN subregions, World Bank regions)
REGION_ALIASES = {'southeast asia': 'South-Eastern Asia', 'south east asia': 'South-Eastern Asia', 'east asia': 'Eastern Asia',
                  'south asia': 'Southern Asia', 'middle east': 'Western Asia', 'latin america': 'Latin America & Caribbean',
                  'north africa': 'Northern Africa', 'eu': 'European Union', 'the eu': 'European Union', 'west africa': 'Western Africa'}


def regions(w) -> dict[str, list[str]]:
    """Region label → member ISO3 codes, from the snapshot's continents, UN subregions and World Bank regions, plus the
    EU. A World Bank label that repeats a continent ("North America") gets a suffix."""
    out: dict[str, set[str]] = {'European Union': set(EU27) & set(w.countries)}
    natural_earth = {getattr(c, a) for c in w.countries.values() for a in ('continent', 'subregion')}
    for attr in ('continent', 'subregion', 'wb_region'):
        for c in w.countries.values():
            label = getattr(c, attr)
            if label and label not in NOT_REGIONS:
                key = label + ' (World Bank)' if attr == 'wb_region' and label in natural_earth else label
                out.setdefault(key, set()).add(c.iso3)
    return {k: sorted(v) for k, v in out.items() if len(v) > 1}


def admin1_labels(w) -> dict[str, str]:
    """Unit id → picker label, unique: "Zagreb, Croatia" names both the city and the county, so a repeated name carries
    its ISO 3166-2 code ("Zagreb (HR-21), Croatia"), or its Natural Earth id when the code repeats too."""
    from .world import admin1_units
    cached = getattr(w, '_admin1_labels', None)
    if cached is not None:
        return cached
    country = lambda u: w.countries[u.iso3].name if u.iso3 in w.countries else u.iso3
    units = admin1_units(w.path).values()
    count: dict[tuple, int] = {}
    for u in units:
        count[(u.iso3, u.name)] = count.get((u.iso3, u.name), 0) + 1
        count[(u.iso3, u.name, u.code)] = count.get((u.iso3, u.name, u.code), 0) + 1
    w._admin1_labels = {u.id: f'{u.name}, {country(u)}' if count[(u.iso3, u.name)] == 1 else
                        f'{u.name} ({u.code}), {country(u)}' if u.code and count[(u.iso3, u.name, u.code)] == 1 else f'{u.name} ({u.id}), {country(u)}'
                        for u in units}
    return w._admin1_labels


def _admin1_label(u, w) -> str:
    return admin1_labels(w)[u.id]


def scope_options(w) -> list[dict]:
    """Everything the "Where" picker offers: countries, regions, and the states and provinces with a population figure."""
    from .world import admin1_units
    placed = {x.iso3 for x in w.cities}
    opts = [{'label': c.name, 'kind': 'country'} for c in sorted(w.countries.values(), key=lambda c: c.name) if c.population or c.iso3 in placed]
    opts += [{'label': k, 'kind': 'region'} for k in sorted(regions(w))]
    opts += sorted(({'label': _admin1_label(u, w), 'kind': 'admin1'} for u in admin1_units(w.path).values() if u.population), key=lambda o: o['label'])
    seen: set[str] = set()  # one option per label: a label must resolve to one place
    return [o for o in opts if not (o['label'] in seen or seen.add(o['label']))]


def resolve_scope(text: str | None, w):
    """(Scope | None, candidates). An exact picker label wins ("Georgia" is the country); otherwise a country alias, a
    region alias, an ISO 3166-2 code or a unique state name. An ambiguous or unknown name returns no scope and the
    labels it could mean. The whole world is (None, [])."""
    from .models import Scope
    from .parse import DEMONYMS
    from .world import admin1_units
    t = (text or '').strip()
    low = t.lower()
    if low in WORLD:
        return None, []
    regs = regions(w)
    units = admin1_units(w.path)
    by_name = {c.name.lower(): c for c in w.countries.values()}
    if low in by_name or t.upper() in w.countries:
        c = by_name.get(low) or w.countries[t.upper()]
        return Scope(kind='country', label=c.name, iso3=[c.iso3]), []
    region = next((k for k in regs if k.lower() == low), None) or REGION_ALIASES.get(low)
    if region in regs:
        return Scope(kind='region', label=region, iso3=regs[region]), []
    iso3 = DEMONYMS.get(low)
    if iso3 and iso3 in w.countries and low not in ('eu', 'the eu', 'european union'):
        return Scope(kind='country', label=w.countries[iso3].name, iso3=[iso3]), []
    hits = [u for u in units.values() if _admin1_label(u, w).lower() == low or (u.code and u.code.lower() == low)]
    if not hits:
        hits = [u for u in units.values() if u.name.lower() == low]
    if len(hits) == 1:
        u = hits[0]
        return Scope(kind='admin1', label=_admin1_label(u, w), iso3=[u.iso3], admin1_id=u.id), []
    if hits:
        return None, sorted(_admin1_label(u, w) for u in hits)
    close = [o['label'] for o in scope_options(w) if low and low in o['label'].lower()][:8]
    return None, close
