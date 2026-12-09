"""Loader and pure-logic tests. No network: synthetic rows into a temporary snapshot root."""
import json
import os
from pathlib import Path

import duckdb
import pytest

from pipeline.__main__ import refresh_set
from pipeline.fetch import SourceUnavailable
from pipeline.jobs import feeds
from pipeline.jobs.companies import pick, slug
from pipeline.jobs.naturalearth import centroid, iso3_of
from pipeline.store import build_snapshot, latest, parquet

# Trimmed recordings of the live APIs (2026-11-28). ReliefWeb's is shaped after its API docs, not recorded:
# the recording needs an approved appname.
FEEDS = json.loads((Path(__file__).parent / 'fixtures' / 'feeds.json').read_text())

P = {'source': 'test', 'as_of': '2026-10-08', 'confidence': 'high', 'license': 'CC BY 4.0', 'retrieved': '2026-10-20T12:00:00Z'}
SQUARE = {'type': 'Polygon', 'coordinates': [[[0, 0], [2, 0], [2, 2], [0, 2], [0, 0]]]}


def country(**kw):
    return {'iso3': 'VNM', 'iso2': 'VN', 'name': 'Vietnam', 'name_long': None, 'formal_name': None, 'ne_type': 'Sovereign country',
            'sovereign_iso3': 'VNM', 'continent': 'Asia', 'subregion': None, 'centroid_lat': 16.0, 'centroid_lon': 106.0,
            'label_lat': None, 'label_lon': None, 'geometry': json.dumps(SQUARE), **P, **kw}


def indicator(**kw):
    return {'iso3': 'VNM', 'indicator': 'SP.POP.TOTL', 'key': 'population', 'name': 'Population, total', 'unit': 'people',
            'year': 2025, 'value': 101598527.0, **P, **kw}


def test_loader_round_trips_rows_with_provenance(tmp_path):
    snap = build_snapshot('t1', {'countries': [country()], 'indicators': [indicator()]}, {'job': {'status': 'live'}}, root=tmp_path)
    assert latest(tmp_path) == snap
    assert json.loads((snap / 'manifest.json').read_text())['tables']['indicators'] == 1
    row = duckdb.sql(f"SELECT iso3, value, source, CAST(as_of AS VARCHAR), license, retrieved FROM read_parquet('{parquet(snap, 'indicators')}')").fetchone()
    assert row[:5] == ('VNM', 101598527.0, 'test', '2026-10-08', 'CC BY 4.0')
    assert str(row[5]) == '2026-10-20 12:00:00'
    assert (snap / 'company_financials.parquet').exists()  # every schema table is published, even when empty


@pytest.mark.parametrize('bad', [
    country(iso3='vn'),            # ISO3 must be three upper-case letters
    country(license=None),         # provenance is mandatory
    country(confidence='certain'),
    country(centroid_lat=95),
])
def test_loader_rejects_contract_violations(tmp_path, bad):
    with pytest.raises(ValueError, match='countries'):
        build_snapshot('bad', {'countries': [bad]}, {}, root=tmp_path)
    assert latest(tmp_path) is None  # nothing published


def test_financial_rows_need_a_value_or_a_reason(tmp_path):
    row = {'company_id': 'x', 'metric': 'revenue', 'value': None, 'unit': None, 'period_start': None, 'period_end': None,
           'form': None, 'concept': None, 'missing_reason': None, **P}
    with pytest.raises(ValueError):
        build_snapshot('bad', {'company_financials': [row]}, {}, root=tmp_path)
    build_snapshot('ok', {'company_financials': [{**row, 'missing_reason': 'not an SEC filer'}]}, {}, root=tmp_path)


def test_admin1_population_picks_the_preferred_then_latest_statement(tmp_path):
    from pipeline.jobs.admin1_population import pick
    R = lambda code, item, pop, date='', rank='ontology#NormalRank': {'code': code, 'item': item, 'pop': pop, 'date': date, 'rank': rank}
    got = pick([R('US-CA', 'Q99', '39538223', '2020-04-01T00:00:00Z'), R('US-CA', 'Q99', '37253956', '2010-04-01T00:00:00Z'),
                R('JP-13', 'Q1490', '14047594', '2020-10-01T00:00:00Z'), R('JP-13', 'Q1490', '13000000', '2015-01-01T00:00:00Z', 'ontology#PreferredRank'),
                R('XX-1', 'Q5', 'not a number')])
    assert got['US-CA'] == {'qid': 'Q99', 'population': 39538223.0, 'year': 2020}
    assert got['JP-13']['population'] == 13000000.0  # preferred rank wins over a newer normal-rank value
    assert 'XX-1' not in got
    row = {'iso_3166_2': 'US-NV', 'qid': None, 'population': None, 'year': None, 'missing_reason': None, **P}
    with pytest.raises(ValueError, match='admin1_population'):  # a value or a reason
        build_snapshot('bad', {'admin1_population': [row]}, {}, root=tmp_path)
    build_snapshot('ok', {'admin1_population': [{**row, 'missing_reason': 'no population statement'}]}, {}, root=tmp_path)


def test_centroid():
    assert centroid(SQUARE) == (1.0, 1.0)
    holed = {'type': 'Polygon', 'coordinates': [SQUARE['coordinates'][0], [[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]}
    assert centroid(holed) == (round(7 / 6, 4), round(7 / 6, 4))  # hole in the lower-left quarter pulls it up-right
    fiji = {'type': 'MultiPolygon', 'coordinates': [[[[178, -18], [180, -18], [180, -16], [178, -16], [178, -18]]],
                                                    [[[-180, -18], [-178, -18], [-178, -16], [-180, -16], [-180, -18]]]]}
    lat, lon = centroid(fiji)
    assert lat == -17.0 and abs(abs(lon) - 180) < 1e-6  # on the antimeridian, not at 0°


def test_iso3_fixes():
    assert iso3_of({'ISO_A3': '-99', 'ISO_A3_EH': 'FRA', 'ADM0_A3': 'FRA'}) == 'FRA'
    assert iso3_of({'ISO_A3': '-99', 'ISO_A3_EH': '-99', 'ADM0_A3': 'KOS'}) == 'XKX'
    assert iso3_of({'ISO_A3': '-99', 'ISO_A3_EH': 'AUS', 'ADM0_A3': 'ATC'}) is None  # Ashmore is not Australia
    assert iso3_of({'ISO_A3': '-99', 'ISO_A3_EH': '-99', 'ADM0_A3': 'SOL'}) is None


def test_slug():
    assert slug('Apple Inc.') == 'apple'
    assert slug('Volkswagen Group') == 'volkswagen'
    assert slug('Toyota Motor Corporation') == 'toyota-motor'
    assert slug('Nestlé S.A.') == 'nestle'


def test_edgar_pick_latest_annual_in_reporting_currency():
    def fy(start, end, val, form='10-K'):
        return {'start': start, 'end': end, 'val': val, 'form': form, 'filed': '2025-01-01'}
    facts = {'us-gaap': {'Revenues': {'units': {
        'USD': [fy('2023-01-01', '2023-12-31', 1), fy('2024-01-01', '2024-12-31', 2), fy('2024-10-01', '2024-12-31', 99),
                fy('2025-01-01', '2025-12-31', 3, '10-Q')],
        'EUR': [fy('2024-01-01', '2024-12-31', 7)],
    }}}}
    v = pick(facts, 'duration', [('us-gaap', 'Revenues')])
    assert (v['value'], v['unit'], v['period_end'], v['concept']) == (2, 'USD', '2024-12-31', 'us-gaap:Revenues')
    assert pick({}, 'duration', [('us-gaap', 'Revenues')]) is None


class Recorded:
    """Stands in for Fetcher: answers URLs containing a known key, and fails the rest like a dead source with no cache."""

    def __init__(self, answers: dict):
        self.answers, self.status, self.retrieved, self.errors = answers, 'live', '2026-11-28T12:00:00Z', []

    def json(self, url, **_):
        for key, payload in self.answers.items():
            if key in url:
                return payload
        raise SourceUnavailable(url)


def feed_rows(monkeypatch) -> tuple[list[dict], Recorded]:
    monkeypatch.setenv('RELIEFWEB_APPNAME', 'worldsim-test')
    gdacs = Recorded({f'eventtype={t}': v for t, v in FEEDS['gdacs'].items()})  # TC, VO, DR, WF do not answer
    rows = feeds.run_gdacs(gdacs, {})['tables']['events_now']
    for job, key, url in [(feeds.run_reliefweb, 'reliefweb', 'reliefweb.int'), (feeds.run_who_don, 'who_don', 'who.int'),
                          (feeds.run_usgs, 'usgs', 'usgs.gov')]:
        rows += job(Recorded({url: FEEDS[key]}), {})['tables']['events_now']
    return rows, gdacs


def events(snap, where='true'):
    return duckdb.sql(f"""SELECT id, iso3, event_type, CAST(started_at AS VARCHAR), alert_level, magnitude, lat
                          FROM read_parquet('{parquet(snap, 'events_now')}') WHERE {where} ORDER BY id, iso3""").fetchall()


def test_feeds_load_into_events_now(tmp_path, monkeypatch):
    rows, gdacs = feed_rows(monkeypatch)
    snap = build_snapshot('f', {'events_now': rows}, {}, root=tmp_path)
    assert gdacs.status == 'partial'  # four GDACS event types did not answer
    counts = dict(duckdb.sql(f"SELECT source_id, count(*) FROM read_parquet('{parquet(snap, 'events_now')}') GROUP BY 1").fetchall())
    assert counts == {'gdacs': 3, 'reliefweb': 2, 'who_don': 2, 'usgs': 2}
    # the GDACS impact polygon is dropped, the centroid point kept; naive GDACS times are UTC
    assert events(snap, "id = 'gdacs:EQ1579362'") == [('gdacs:EQ1579362', 'IDN', 'earthquake', '2026-11-26 09:08:40', 'green', 5.5, -10.5618)]
    assert events(snap, "id = 'gdacs:FL1104216'")[0][1:3] == ('BRA', 'flood')
    assert [r[1] for r in events(snap, "title LIKE '%N.Z.%'")] == [None]  # GDACS names no affected country offshore
    # one row per affected country; ReliefWeb's lower-case ISO3 and +00:00 offsets are normalised
    assert events(snap, "source_id = 'reliefweb'") == [('reliefweb:52345', 'MOZ', 'flood', '2026-11-18 00:00:00', None, None, None),
                                                       ('reliefweb:52345', 'MWI', 'flood', '2026-11-18 00:00:00', None, None, None)]
    assert all(r[1] is None and r[2] == 'disease_outbreak' for r in events(snap, "source_id = 'who_don'"))
    usgs = events(snap, "source_id = 'usgs'")
    assert all(r[2] == 'earthquake' and r[5] > 4 and r[1] is None for r in usgs)
    prov = duckdb.sql(f"SELECT DISTINCT source, license, confidence FROM read_parquet('{parquet(snap, 'events_now')}') WHERE source_id = 'gdacs'").fetchall()
    assert prov == [(feeds.GDACS['source'], feeds.GDACS['license'], 'medium')]


def test_reliefweb_without_appname_is_unavailable(monkeypatch):
    monkeypatch.delenv('RELIEFWEB_APPNAME', raising=False)
    with pytest.raises(SourceUnavailable, match='RELIEFWEB_APPNAME is not set'):
        feeds.run_reliefweb(Recorded({}), {})


def test_gdacs_with_no_answer_is_unavailable():
    with pytest.raises(SourceUnavailable):
        feeds.run_gdacs(Recorded({}), {})


@pytest.mark.parametrize('change', [{'source_id': 'twitter'}, {'id': 'usgs:x'}, {'lon': None}, {'alert_level': 'purple'},
                                    {'started_at': None}, {'iso3': 'mz'}, {'retrieved': None}])
def test_events_now_contract(tmp_path, monkeypatch, change):
    row = next(r for r in feed_rows(monkeypatch)[0] if r['source_id'] == 'gdacs')
    with pytest.raises(ValueError, match='events_now'):
        build_snapshot('bad', {'events_now': [{**row, **change}]}, {}, root=tmp_path)


def catalog_entry(id_, **kw):
    return {'id': id_, 'name': id_, 'source': 'test', 'url': 'https://example.org', 'as_of': '2026-11-24',
            'retrieved': '2026-11-24T12:00:00Z', 'license': 'CC0', 'confidence': 'high', 'fields': ['x'], 'used_for': 'tests',
            'note': None, 'fetch_status': 'live', 'max_age_days': 1, 'rows': 1, 'error': None, **kw}


def test_refresh_hardlinks_carried_tables(tmp_path, monkeypatch):
    first = build_snapshot('2026-11-24', {'countries': [country()], 'indicators': [indicator()],
                                          'catalog': [catalog_entry('ne_admin0_50m'), catalog_entry('usgs_significant')]},
                           {'ne_admin0_50m': {'status': 'live'}, 'usgs_significant': {'status': 'live'}}, root=tmp_path)
    rows = feed_rows(monkeypatch)[0]
    refresh = {'events_now': rows, 'catalog': [catalog_entry('usgs_significant', as_of='2026-11-28', rows=len(rows))]}
    second = build_snapshot('2026-11-28', refresh, {'usgs_significant': {'status': 'live', 'rows': len(rows)}}, root=tmp_path, carry=True)
    assert latest(tmp_path) == second
    for t in ('countries', 'indicators', 'company_financials'):
        assert os.stat(second / f'{t}.parquet').st_ino == os.stat(first / f'{t}.parquet').st_ino, t
    assert os.stat(second / 'events_now.parquet').st_ino != os.stat(first / 'events_now.parquet').st_ino
    m = json.loads((second / 'manifest.json').read_text())
    assert m['refreshed'] == ['catalog', 'events_now'] and m['carried']['countries'] == '2026-11-24'
    assert m['tables']['indicators'] == 1 and m['tables']['events_now'] == len(rows)
    assert m['jobs']['ne_admin0_50m'] == {'status': 'live', 'carried_from': '2026-11-24'} and 'carried_from' not in m['jobs']['usgs_significant']
    cat = dict(duckdb.sql(f"SELECT id, CAST(as_of AS VARCHAR) FROM read_parquet('{parquet(second, 'catalog')}')").fetchall())
    assert cat == {'ne_admin0_50m': '2026-11-24', 'usgs_significant': '2026-11-28'}  # carried entry copied, refreshed one replaced

    # a second refresh the same day replaces LATEST in place, and carried tables still name the snapshot that built them
    again = build_snapshot('2026-11-28', refresh, {}, root=tmp_path, carry=True)
    assert json.loads((again / 'manifest.json').read_text())['carried']['countries'] == '2026-11-24'
    assert duckdb.sql(f"SELECT iso3 FROM read_parquet('{parquet(again, 'countries')}')").fetchall() == [('VNM',)]


def test_refresh_needs_a_published_snapshot(tmp_path):
    with pytest.raises(ValueError, match='nothing to carry'):
        build_snapshot('x', {'events_now': []}, {}, root=tmp_path, carry=True)


def test_refresh_set_widens_to_groups():
    assert refresh_set(['feeds']) == {'gdacs_events', 'reliefweb_disasters', 'who_don', 'usgs_significant'}
    assert refresh_set(['who_don']) == refresh_set(['feeds'])  # events_now has four writers
    assert refresh_set(['wb_wdi']) == {'wb_wdi'}
    assert 'wikidata_companies' in refresh_set(['gleif_lei'])
    with pytest.raises(SystemExit):
        refresh_set(['nope'])
