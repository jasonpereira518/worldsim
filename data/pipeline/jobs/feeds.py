"""Current events → `events_now`: GDACS alerts, ReliefWeb disasters, WHO Disease Outbreak News, USGS significant quakes.
One row per (event, affected country) where the source names countries; otherwise one row with iso3 NULL. Country
names inside free text (WHO titles, USGS place strings) are not parsed into codes: that would be a guess."""
from __future__ import annotations

import os
import re
import urllib.parse
from datetime import datetime, timezone

from ..fetch import SourceUnavailable
from . import prov


def _meta(id_, name, source, url, license_, confidence, note):
    return {'id': id_, 'name': name, 'source': source, 'url': url, 'license': license_, 'confidence': confidence,
            'fields': ['id', 'source_id', 'title', 'event_type', 'iso3', 'lat', 'lon', 'started_at', 'updated_at',
                       'alert_level', 'severity', 'magnitude', 'url'],
            'used_for': 'World-now brief: what is happening today, for scenario context', 'max_age_days': 1, 'note': note}


GDACS_API = 'https://www.gdacs.org/gdacsapi/api/events/geteventlist/MAP'
GDACS_TYPES = {'EQ': 'earthquake', 'TC': 'tropical_cyclone', 'FL': 'flood', 'VO': 'volcano', 'DR': 'drought', 'WF': 'wildfire'}
RELIEFWEB_API = 'https://api.reliefweb.int/v2/disasters'
WHO_DON_API = 'https://www.who.int/api/news/diseaseoutbreaknews?$orderby=PublicationDate%20desc&$top=10'  # as services/sim/worldsim/feeds.py
USGS_API = 'https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/significant_month.geojson'

GDACS = _meta('gdacs_events', 'GDACS current disaster alerts (EU JRC)', 'GDACS (European Commission JRC)', GDACS_API,
              'GDACS terms of use (attribution: European Union, GDACS)', 'medium',
              'Current earthquakes, tropical cyclones, floods, volcanoes, droughts and wildfires. Alert levels and '
              'severities are automatic model estimates, revised as an event develops (medium confidence). Queried per event '
              'type; a type that does not answer marks the job partial.')
GDACS['timeout'] = 45  # GDACS often stalls under load (connection-pool timeouts); fail over to the cache sooner
RELIEFWEB = _meta('reliefweb_disasters', 'ReliefWeb disasters (alert and ongoing)', 'ReliefWeb (UN OCHA)', RELIEFWEB_API,
                  'ReliefWeb terms (attribution to ReliefWeb and the original source)', 'high',
                  'Editorially curated disasters with status alert or current. Needs an approved appname in RELIEFWEB_APPNAME; '
                  'without it the job is unavailable. lat/lon are left empty: ReliefWeb gives country centroids, not event locations.')
WHO_DON = _meta('who_don', 'WHO Disease Outbreak News', 'World Health Organization', WHO_DON_API,
                'WHO terms of use (attribution)', 'high',
                'The 10 most recent outbreak notices. The country is only in the title text, so iso3 is empty.')
USGS = _meta('usgs_significant', 'USGS significant earthquakes, past 30 days', 'U.S. Geological Survey', USGS_API,
             'Public domain (USGS)', 'high',
             'alert_level is the PAGER impact alert where USGS has issued one. No country field; iso3 is empty.')


def _ts(value) -> str | None:
    """ISO text (naive = UTC, as GDACS sends it) or epoch milliseconds → 'YYYY-MM-DDTHH:MM:SSZ'."""
    if value in (None, ''):
        return None
    if isinstance(value, (int, float)):
        t = datetime.fromtimestamp(value / 1000, timezone.utc)
    else:
        t = datetime.fromisoformat(value)
        t = t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)
    return t.strftime('%Y-%m-%dT%H:%M:%SZ')


def _iso3s(codes) -> list[str | None]:
    out = sorted({c.upper() for c in codes if c and re.fullmatch('[A-Za-z]{3}', c)})
    return out or [None]


def _row(meta, fetch, *, id_, source_id, title, event_type, iso3, started, updated=None, lat=None, lon=None,
         alert_level=None, severity=None, magnitude=None, url=None) -> dict:
    return {'id': f'{source_id}:{id_}', 'source_id': source_id, 'title': title, 'event_type': event_type, 'iso3': iso3,
            'lat': lat, 'lon': lon, 'started_at': started, 'updated_at': updated,
            'alert_level': alert_level.lower() if alert_level else None, 'severity': severity, 'magnitude': magnitude, 'url': url,
            **prov(meta, (updated or started)[:10], fetch.retrieved)}


def run_gdacs(fetch, ctx: dict) -> dict:
    events, answered = {}, 0
    for code, kind in GDACS_TYPES.items():
        try:
            payload = fetch.json(f'{GDACS_API}?eventtype={code}')
        except SourceUnavailable:
            fetch.status = 'partial'
            continue
        answered += 1
        for f in (payload or {}).get('features', []):
            p = f['properties']
            if f['geometry']['type'] == 'Point':  # each event also comes as an impact polygon; the point is its centroid
                events[(code, p['eventid'])] = (kind, f['geometry']['coordinates'], p)
    if not answered:
        raise SourceUnavailable('gdacs_events: no event type answered and none is cached')
    rows = []
    for (code, eid), (kind, (lon, lat, *_), p) in sorted(events.items()):
        sev = p.get('severitydata') or {}
        for iso3 in _iso3s(c.get('iso3') for c in p.get('affectedcountries') or []):
            rows.append(_row(GDACS, fetch, id_=f'{code}{eid}', source_id='gdacs', title=p['name'], event_type=kind, iso3=iso3,
                             started=_ts(p['fromdate']), updated=_ts(p.get('datemodified')), lat=lat, lon=lon,
                             alert_level=p.get('alertlevel'), severity=(sev.get('severitytext') or '').strip() or None,
                             magnitude=sev.get('severity') if code == 'EQ' else None, url=p['url']['report']))
    return {'tables': {'events_now': rows}, 'as_of': fetch.retrieved[:10]}


def run_reliefweb(fetch, ctx: dict) -> dict:
    app = os.environ.get('RELIEFWEB_APPNAME')
    if not app:
        raise SourceUnavailable('RELIEFWEB_APPNAME is not set; request an approved appname at https://apidoc.reliefweb.int/#appname')
    query = urllib.parse.urlencode([
        ('appname', app), ('limit', 200), ('sort[]', 'date.changed:desc'),
        ('filter[field]', 'status'), ('filter[value][]', 'alert'), ('filter[value][]', 'current'),
        *[('fields[include][]', f) for f in ('name', 'status', 'date', 'country', 'type', 'url_alias', 'glide')],
    ])
    rows = []
    for d in fetch.json(f'{RELIEFWEB_API}?{query}')['data']:
        f = d['fields']
        date = f.get('date') or {}
        types = f.get('type') or [{'name': 'other'}]
        kind = next((t['name'] for t in types if t.get('primary')), types[0]['name'])
        for iso3 in _iso3s(c.get('iso3') for c in f.get('country', [])):
            rows.append(_row(RELIEFWEB, fetch, id_=d['id'], source_id='reliefweb', title=f['name'],
                             event_type=re.sub(r'\W+', '_', kind.lower()).strip('_'), iso3=iso3,
                             started=_ts(date.get('event') or date.get('created')), updated=_ts(date.get('changed')),
                             url=f.get('url_alias') or f"https://reliefweb.int/node/{d['id']}"))
    return {'tables': {'events_now': rows}, 'as_of': fetch.retrieved[:10]}


def run_who_don(fetch, ctx: dict) -> dict:
    rows = [_row(WHO_DON, fetch, id_=v.get('DonId') or v['Id'], source_id='who_don', title=v.get('OverrideTitle') or v['Title'],
                 event_type='disease_outbreak', iso3=None, started=_ts(v['PublicationDate']), updated=_ts(v.get('LastModified')),
                 url=f"https://www.who.int/emergencies/disease-outbreak-news/item/{v['UrlName']}" if v.get('UrlName') else None)
            for v in fetch.json(WHO_DON_API)['value']]
    return {'tables': {'events_now': rows}, 'as_of': fetch.retrieved[:10]}


def run_usgs(fetch, ctx: dict) -> dict:
    payload = fetch.json(USGS_API)
    rows = []
    for f in payload['features']:
        p, (lon, lat, *_) = f['properties'], f['geometry']['coordinates']
        rows.append(_row(USGS, fetch, id_=f['id'], source_id='usgs', title=p['title'], event_type='earthquake', iso3=None,
                         started=_ts(p['time']), updated=_ts(p.get('updated')), lat=lat, lon=lon, alert_level=p.get('alert'),
                         magnitude=p.get('mag'), url=p.get('url')))
    return {'tables': {'events_now': rows}, 'as_of': _ts(payload['metadata']['generated'])[:10]}
