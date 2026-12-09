"""Regenerates worldsim/pager_fatality.json: USGS PAGER's empirical fatality curve per country (theta, beta, and whether
it was fitted on the country's own earthquakes or on its region's), keyed by ISO3 through a data snapshot.

  python scripts/pager_fatality.py <fatality.xml> <snapshot>/countries.parquet

fatality.xml: github.com/usgs/pager, losspager/data/fatality.xml (`gh api repos/usgs/pager/contents/losspager/data/fatality.xml
-H "Accept: application/vnd.github.raw"`). PAGER codes that are not countries (XF, XG… sub-national regions) are skipped."""
import json
import re
import sys
from datetime import date
from pathlib import Path

import duckdb

SHA = '759a98a0f5e5100207749487f1946ec0724fde57'  # last commit to fatality.xml, 2017-01-10
xml, countries = Path(sys.argv[1]).read_text(), sys.argv[2]
iso3 = dict(duckdb.sql(f"SELECT DISTINCT iso2, iso3 FROM read_parquet('{countries}')").fetchall())
models = re.findall(r'<model ccode="(\w+)" theta="([\d.]+)" fform="lognormal" beta="([\d.]+)".*?status="(\w+)"', xml)
curves = {iso3[c]: [float(t), float(b), s] for c, t, b, s in models if c in iso3}
out = {
    'source': 'USGS PAGER empirical fatality model, v2.2 (Jaiswal, Wald & Hearne 2009, USGS Open-File Report 2009-1136; Jaiswal & Wald 2010, Earthquake Spectra 26:1017)',
    'url': f'https://github.com/usgs/pager/blob/{SHA}/losspager/data/fatality.xml',
    'license': 'Public domain (U.S. government work)',
    'retrieved': date.today().isoformat(),
    'note': 'Fatality rate = Φ(ln(MMI/θ)/β). status InCountry: fitted on the country\'s own earthquakes; InGroup: on its PAGER region\'s. '
            'Fitted against ShakeMap intensities.',
    'countries': dict(sorted(curves.items())),
}
(Path(__file__).resolve().parents[1] / 'worldsim' / 'pager_fatality.json').write_text(json.dumps(out, indent=1, ensure_ascii=False) + '\n')
print(f'{len(curves)} countries ({sum(v[2] == "InCountry" for v in curves.values())} fitted in-country); '
      f'skipped PAGER codes: {sorted({c for c, *_ in models} - set(iso3))}; snapshot countries without a curve: {sorted(set(iso3.values()) - set(curves))}')
