"""UN Comtrade: each country's goods exports to the world, in total and for the products the trade module knows."""
from ..fetch import SourceUnavailable
from . import prov

YEAR = 2023
AS_OF = f'{YEAR}-12-31'
BASE = 'https://comtradeapi.un.org/public/v1/preview/C/A/HS'  # public preview: no key, at most 500 records per request
# product id (shared with services/sim/worldsim/modules/trade.py) → HS codes; a reporter files under one HS revision, so a
# product lists its codes across revisions (solar modules split from 854140 in HS 2022)
PRODUCTS = {
    'total': ['TOTAL'],
    'electric_vehicles': ['870380'],
    'steel_aluminum': ['72', '76'],
    'solar_panels': ['854140', '854142', '854143'],
    'semiconductors': ['8542'],
    'motor_vehicles': ['8703'],
    'electronics': ['85'],
    'agriculture': [f'{c:02d}' for c in range(1, 25)],
}
# Comtrade files Taiwan's own reports as "Other Asia, nes" (S19)
ISO3 = {'S19': 'TWN'}
EXPORTS = {
    'id': 'un_comtrade_exports',
    'name': f'UN Comtrade goods exports by product to the world, {YEAR}',
    'source': 'UN Statistics Division, UN Comtrade',
    'url': BASE,
    'license': 'UN Comtrade terms of use (free public preview API)',
    'confidence': 'high',
    'fields': ['iso3', 'product', 'hs_codes', 'year', 'value_usd'],
    'used_for': "Share of each exporter's goods exports that a tariffed product makes up (trade module product_share)",
    'max_age_days': 730,
    'note': 'Exports to all partners as reported by each country, FOB US$. The trade module applies the exporter-wide product mix '
            'to each partner, which is an approximation: bilateral flows are not ingested.',
}


def run(fetch, ctx: dict) -> dict:
    totals: dict[tuple[str, str], float] = {}
    for product, codes in PRODUCTS.items():
        for i in range(0, len(codes), 2):  # ≤2 codes per request keeps ~170 reporters under the 500-record cap
            url = f"{BASE}?cmdCode={','.join(codes[i:i + 2])}&flowCode=X&partnerCode=0&period={YEAR}&includeDesc=true"  # includeDesc adds reporterISO
            data = fetch.json(url) or {}
            if (data.get('count') or 0) >= 500:
                raise SourceUnavailable(f'{url}: hit the 500-record preview cap; split the request')
            for r in data.get('data') or []:
                iso3 = ISO3.get(r.get('reporterISO'), r.get('reporterISO'))
                value = r.get('primaryValue')
                if isinstance(iso3, str) and len(iso3) == 3 and iso3.isalpha() and value is not None:
                    totals[(iso3, product)] = totals.get((iso3, product), 0.0) + float(value)
    if not totals:  # a response without reporter codes parses to nothing: never publish that as 'live'
        raise SourceUnavailable('UN Comtrade returned no usable rows')
    p = prov(EXPORTS, AS_OF, fetch.retrieved)
    rows = [{'iso3': iso3, 'product': product, 'hs_codes': ','.join(PRODUCTS[product]), 'year': YEAR, 'value_usd': v, **p}
            for (iso3, product), v in sorted(totals.items())]
    return {'tables': {'product_exports': rows}, 'as_of': AS_OF}
