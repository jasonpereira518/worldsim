"""Scoped runs: a country, region or state is resolved, simulated alone (trade: shown alone), and leaves whole-world runs
untouched. The exact invariants below fail if containment redirects outside traffic into the scope."""
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from worldsim.api import ScopeError, app, resolve
from worldsim.engine import execute, make_config, prepare, shown_personas
from worldsim.geo import resolve_scope, scope_options
from worldsim.parse import parse_prompt
from worldsim.personas import build_population
from worldsim.world import admin1_units, world

c = TestClient(app)


def scope(text):
    s, _ = resolve_scope(text, world())
    return s


def run_of(prompt, where, horizon=None):
    spec = parse_prompt(prompt, world(), scope=resolve(where, world()))
    if horizon:
        spec.horizon_days = horizon
    run = prepare(make_config(spec, 20261020, 'scoped', 'fixture'))
    execute(run)
    return spec, run


def test_resolve_countries_regions_and_states():
    assert scope('Japan').iso3 == ['JPN'] and scope('jpn').kind == 'country' and scope('japanese').iso3 == ['JPN']
    eu = scope('the EU')
    assert eu.kind == 'region' and eu.label == 'European Union' and len(eu.iso3) == 27 and {'BEL', 'DEU', 'FRA'} <= set(eu.iso3)
    assert scope('Southeast Asia').iso3 == ['THA', 'VNM']  # alias of the snapshot's UN subregion label
    ca = scope('California')
    assert ca.kind == 'admin1' and ca.iso3 == ['USA'] and ca.admin1_id == '1159308415' and scope('us-ca').label == ca.label
    assert resolve_scope('the whole world', world()) == (None, [])
    assert resolve_scope('Atlantis', world()) == (None, [])
    with pytest.raises(ScopeError, match='not a country, region or state'):
        resolve('Atlantis', world())
    with pytest.raises(ScopeError, match='no population figure for Nevada'):  # missing, never guessed
        resolve('Nevada', world())
    opts = [o['label'] for o in scope_options(world())]
    labels = set(opts)
    assert len(opts) == len(labels)  # every label names one place
    assert {'Japan', 'European Union', 'South-Eastern Asia', 'California, United States of America'} <= labels
    assert not any('Nevada' in l for l in labels)
    # two units with one name: the bare name is ambiguous, each disambiguated label resolves
    assert resolve_scope('Twin', world()) == (None, ['Twin (US-T1), United States of America', 'Twin (US-T2), United States of America'])
    assert scope('Twin (US-T2), United States of America').admin1_id == '92'


def test_population_of_a_country_is_its_share_of_the_world():
    key = lambda pop: sorted((p.city, p.segment, round(p.pop, 6)) for p in pop.people)
    whole = build_population(world())
    only = build_population(world(), only={'JPN'})
    assert key(only) == key(type(whole)([], [p for p in whole.people if p.iso3 == 'JPN'], []))


def test_travel_and_contained_gravity_drop_outside_traffic_instead_of_redirecting_it():
    w = world()
    spec = parse_prompt('A novel H5N1 variant begins human-to-human transmission in Vietnam', w)
    full = prepare(make_config(spec, 1, 'a', 'fixture')).ctx
    spec.scope = scope('Southeast Asia')
    part = prepare(make_config(spec, 1, 'b', 'fixture')).ctx
    assert part.iso3 == ['THA', 'VNM']
    idx = [full.c_idx[c] for c in part.iso3]
    np.testing.assert_allclose(part.travel_matrix(0.001), full.travel_matrix(0.001)[np.ix_(idx, idx)], rtol=1e-12)


@pytest.mark.parametrize('prompt,where,horizon,allowed', [
    ('A novel H5N1 variant begins human-to-human transmission in Vietnam', 'Southeast Asia', 60, {'VNM', 'THA'}),
    ('A magnitude 8.1 quake hits Istanbul', 'Turkey', None, {'TUR'}),
    ('Apple launches a $499 AR headset worldwide on Dec 1, 2026', 'Japan', None, {'JPN'}),
    ('Mass protests erupt in Lagos over fuel prices', 'Nigeria', None, {'NGA'}),
])
def test_contained_runs_simulate_only_the_scope(prompt, where, horizon, allowed):
    spec, run = run_of(prompt, where, horizon)
    assert set(run.ctx.iso3) == allowed
    assert {p.location['country_iso3'] for p in shown_personas(run)} <= allowed
    assert run.summary.metrics and all(np.isfinite(m.value) for m in run.summary.metrics)
    assert any(a.id == 'scope' and a.text.startswith('Contained to') for a in spec.assumptions)
    assert run.report['place']['scope']['label'] == spec.scope.label and run.report['place']['contained']


def test_trade_simulates_the_world_and_shows_the_scope():
    spec, run = run_of('The EU imposes a 40% tariff on Chinese EVs', 'Germany')
    assert len(run.ctx.iso3) == len(prepare(make_config(parse_prompt(spec.prompt, world()), 1, 'x', 'fixture')).ctx.iso3)  # the world
    shown = {p.id for p in shown_personas(run)}
    assert shown and all(p.location['country_iso3'] == 'DEU' for p in shown_personas(run) if p.kind == 'people')
    assert all(d.id in shown for f in run.frames for d in f.deltas) and all(b.persona_id in shown for f in run.frames for b in f.bubbles)
    assert {r['iso3'] for r in run.report['geography']['top_by_layer']} <= {'DEU'}
    assert not run.report['place']['contained']


def test_origin_must_lie_inside_the_scope():
    w = world()
    s = parse_prompt('A magnitude 8.1 quake hits Istanbul', w, scope=scope('Japan'))
    assert s.clarifying_question and 'outside Japan' in s.clarifying_question and s.origin is None
    s = parse_prompt('A novel flu strain begins human-to-human transmission', w, scope=scope('Japan'))
    assert s.origin and s.origin.iso3 == 'JPN' and s.clarifying_question is None and any(a.id == 'origin_default' for a in s.assumptions)
    s = parse_prompt('A novel flu strain begins human-to-human transmission', w, scope=scope('Southeast Asia'))
    assert s.origin is None and 'Where in South-Eastern Asia' in s.clarifying_question
    s = parse_prompt('A novel flu strain spreads in Bangkok', w, scope=scope('Southeast Asia'))
    assert s.origin.iso3 == 'THA' and s.clarifying_question is None


def test_a_state_holds_its_own_people_and_its_quake_stays_inside_it():
    w = world()
    ca = admin1_units(w.path)['1159308415']
    spec, run = run_of('A magnitude 7.0 quake hits Los Angeles', 'California')
    assert spec.origin and spec.origin.name == 'Los Angeles'
    assert abs(run.ctx.p_pop.sum() - 39.0e6) < 1.0  # the state's figure, not the country's
    assert all(ca.contains(l.lat, l.lon) or l.name == 'Rest of California' for l in run.ctx.pop.locations)
    assert any(a.id == 'admin1_population' for a in run.ctx.pop.assumptions)
    # reach is measured against the country: a quake that shakes most of California is not "national"
    assert run.ctx.reach_pop[0] == 336e6 and run.scale['measurement']['reach']['distribution'].get('national', 0) == 0
    from worldsim.modules.disaster import exposure
    ex = exposure(run.ctx, 4000.0)
    rest = [i for i, l in enumerate(run.ctx.pop.locations) if not l.urban]
    pts = [(la, lo) for la, lo, loc in zip(ex['lat'], ex['lon'], ex['loc']) if loc in rest]
    assert pts == [(ca.lat, ca.lon)]  # spread over California only, not over Nevada


def test_api_scopes_and_errors():
    opts = c.get('/scopes').json()
    assert {'label': 'Japan', 'kind': 'country'} in opts
    r = c.post('/runs', json={'prompt': 'A magnitude 8.1 quake hits Istanbul', 'scope': 'Atlantis'})
    assert r.status_code == 400 and 'Pick one from the list' in r.json()['error']
    r = c.post('/runs', json={'prompt': 'A magnitude 8.1 quake hits Istanbul', 'scope': 'Turkey'})
    assert r.status_code == 201 and r.json()['spec']['scope']['iso3'] == ['TUR']
    whole = c.post('/runs', json={'prompt': 'A magnitude 8.1 quake hits Istanbul'}).json()
    assert whole['spec']['scope'] is None
    # a branch keeps its parent's scope
    b = c.post('/runs', json={'prompt': 'what if aid arrives on day 2', 'parent_run_id': r.json()['run_id']})
    assert b.status_code == 201 and b.json()['spec']['scope']['label'] == 'Turkey'
    md = c.get(f'/runs/{r.json()["run_id"]}/report.md').text
    assert '## Place and research' in md and 'No research for this run' in md
    json.dumps(c.get(f'/runs/{r.json()["run_id"]}/report').json())  # serializable
