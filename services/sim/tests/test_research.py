"""The researcher with a scripted fake client: cited findings only, numbers checked against the cited passages, pause_turn
resumed, searches charged, answers cached, and findings citable by the calibrator (web:<n>) on a scoped run."""
import json
from collections import Counter
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from sse import lines
from worldsim import agents, api, llm
from worldsim.engine import make_config, prepare
from worldsim.geo import resolve_scope
from worldsim.parse import parse_prompt
from worldsim.world import world

URL = 'https://www.bousai.go.jp/report'


def usage(i=2000, o=300, searches=0):
    return NS(input_tokens=i, output_tokens=o, cache_read_input_tokens=0, cache_creation_input_tokens=0, server_tool_use=NS(web_search_requests=searches))


def cite(text, url=URL, title='Cabinet Office disaster report'):
    return NS(type='web_search_result_location', url=url, title=title, cited_text=text, encrypted_index='x')


def text(t, *cites):
    return NS(type='text', text=t, citations=list(cites) or None)


SEARCH = [NS(type='server_tool_use', id='s1', name='web_search', input={'query': 'Japan seismic building code'}),
          NS(type='web_search_tool_result', tool_use_id='s1', content=[NS(type='web_search_result', url=URL, title='report', encrypted_content='e', page_age=None)])]
PAUSED = NS(stop_reason='pause_turn', usage=usage(searches=2), content=SEARCH + [
    text('Japan revised its seismic building standards in 1981, and buildings built since then performed far better in the 1995 Kobe earthquake.',
         cite('the 1981 revision of the Building Standard Law; buildings built after it suffered far less damage in the 1995 earthquake'))])
DONE = NS(stop_reason='end_turn', usage=usage(searches=1), content=[
    text('**Official estimate**\n'),  # a heading without a citation: not a finding
    text('- About 87% of homes met the current seismic standard in 2018.', cite('the seismic retrofit rate of housing reached about 87% in 2018')),
    # the API cites sub-sentence spans: one sentence, two sources; the cited span's number stands although the API
    # trimmed its passage ("18,"), the uncited glue states none
    text(' The new estimate puts deaths at '), text('up to about 18,000', cite('Total deaths would be up to about 18,', url='https://www.nippon.com/a')),
    text(', down from '), text('about 23,000 in 2013', cite('The 2013 worst case was about 23,000 deaths', url='https://www.nippon.com/b')), text('.'),
    # a number in uncited text that no cited passage shows: dropped
    text(' The government plans to '), text('eliminate housing without seismic capacity', cite('the target is to eliminate housing without seismic capacity by 2030')),
    text(' and 95% of homes will comply by 2025.'),
    text('\nHospitals are prepared to treat every casualty.', cite('prepared', url='javascript:alert(1)')),  # not an http(s) source
    # a citation in an empty block after its sentence (the API's marker form) cites the whole sentence
    text('\nEvacuees would reach 4.8 million after two weeks. '), text('', cite('避難者数は2週間後に480万人になる', url='https://www3.nhk.or.jp/news/x')),
    NS(type='web_fetch_tool_result', tool_use_id='f1', content=NS(type='web_fetch_result', url='https://www.mhlw.go.jp/beds', retrieved_at='2026-11-28')),
    text('\nJapan had 12.6 hospital beds per 1,000 people in 2021.',
         NS(type='char_location', document_index=0, document_title='MHLW hospital report', cited_text='12.6 hospital beds per 1,000 population (2021)')),
])
CALIBRATION = {'proposals': [
    {'key': 'theta_shift', 'value': 0.3, 'low': 0.0, 'high': 0.5, 'rationale': 'Post-1981 building standards cover most homes.', 'evidence': ['web:2']},
    {'key': 'depth_km', 'value': 15.0, 'low': None, 'high': None, 'rationale': 'Cites a finding that does not exist.', 'evidence': ['web:99']},
]}


class Fake:
    """Research requests (no output schema) get the research script; calibrator requests get the calibrator's; anything
    else is refused, so the rule-based paths run."""
    def __init__(self, research=(PAUSED, DONE), calibrator=None):
        self.research, self.calibrator = list(research), calibrator
        self.by_role, self.kwargs = Counter(), []
        self.messages = self
        self.beta = NS(messages=self)

    def create(self, **kw):
        self.kwargs.append(kw)
        if 'research one place' in kw['system']:
            assert 'format' not in kw['output_config']  # structured outputs reject citations
            assert {t['type'] for t in kw['tools']} == {'web_search_20250305', 'web_fetch_20250910'}  # the citing versions
            self.by_role['research'] += 1
            return self.research.pop(0)
        if 'calibrator for Worldsim' in kw['system'] and self.calibrator:
            self.by_role['calibrator'] += 1
            return NS(stop_reason='end_turn', usage=usage(), content=[NS(type='text', text=json.dumps(self.calibrator))])
        return NS(stop_reason='refusal', usage=usage(100, 0), content=[])


@pytest.fixture
def fake(monkeypatch, tmp_path):
    monkeypatch.setenv('WORLDSIM_LLM', 'on')
    monkeypatch.setattr(llm, 'CACHE_DIR', tmp_path / 'llm')

    def install(**kw):
        f = Fake(**kw)
        monkeypatch.setattr(llm, '_client', f)
        return f
    return install


def scoped_run(prompt='A magnitude 7.3 quake hits Tokyo', where='Japan'):
    s, _ = resolve_scope(where, world())
    return prepare(make_config(parse_prompt(prompt, world(), scope=s), 1, 'r', 'fixture'))


def test_findings_are_cited_sentences_whose_uncited_numbers_a_passage_shows():
    f = agents.findings_from(llm._cited(PAUSED) + [{'text': '\n', 'citations': []}] + llm._cited(DONE))
    assert [x.id for x in f] == ['web:1', 'web:2', 'web:3', 'web:4', 'web:5']
    assert f[0].claim.startswith('Japan revised') and f[1].claim == 'About 87% of homes met the current seismic standard in 2018.'  # bullet stripped
    assert f[2].claim == 'The new estimate puts deaths at up to about 18,000, down from about 23,000 in 2013.'
    assert [s.url for s in f[2].sources] == ['https://www.nippon.com/a', 'https://www.nippon.com/b']
    assert f[3].claim == 'Evacuees would reach 4.8 million after two weeks.' and f[3].sources[0].url.startswith('https://www3.nhk.or.jp')
    assert f[4].sources[0].url == 'https://www.mhlw.go.jp/beds' and f[4].sources[0].title == 'MHLW hospital report'  # web fetch citation
    assert not any('95%' in x.claim or 'Hospitals' in x.claim or 'Official' in x.claim for x in f)


def test_research_resumes_a_paused_turn_charges_searches_and_caches(fake):
    f = fake()
    b = llm.Budget(max_usd=1.0)
    out = llm.research('You research one place.', 'brief', budget=b)
    assert f.by_role['research'] == 2 and out['searches'] == 3
    second = f.kwargs[1]['messages']
    assert second[-1] == {'role': 'assistant', 'content': PAUSED.content}  # the paused message sent back unchanged
    assert b.usd == pytest.approx(2 * (2000 * 4 + 300 * 20) / 1e6 + 3 * llm.SEARCH_USD)
    again = llm.research('You research one place.', 'brief', budget=b)
    assert again == out and f.by_role['research'] == 2 and b.cache_hits == 1  # from the disk cache, no call


def test_researcher_writes_findings_the_calibrator_can_cite(fake):
    fake(calibrator=CALIBRATION)
    run = scoped_run()
    step, apply = agents.researcher(run, None, [])
    assert step.status == 'done' and step.summary == 'Found 5 cited findings on Japan in 3 web searches.'
    apply(run.config.spec)
    r = run.config.spec.research
    assert r.scope == 'Japan' and [x.id for x in r.findings] == ['web:1', 'web:2', 'web:3', 'web:4', 'web:5']
    brief = json.loads(agents.research_brief(run))
    assert brief['place']['countries'] == ['Japan'] and any(p['key'] == 'theta_shift' for p in brief['open_parameters'])
    assert json.loads(json.dumps(agents.scenario_brief(run)))['research']['findings'][1]['id'] == 'web:2'
    step, apply = agents.calibrator(run, llm.Budget(), [])
    assert step.summary.startswith('Set 1 parameter') and 'discarded 1' in step.summary and step.evidence == ['web:2']
    apply(run.config.spec)
    a = next(a for a in run.config.spec.assumptions if a.id == 'theta_shift')
    assert a.origin == 'llm' and a.tier == 'guess' and 'bousai.go.jp' in a.source  # cited, still AI · unverified


def test_a_whole_world_run_has_no_research_and_unchanged_inputs(fake):
    fake()  # the scripted client refuses intake, so parsing takes the rule-based path
    run = prepare(make_config(parse_prompt('A magnitude 7.3 quake hits Tokyo', world()), 1, 'w', 'fixture'))
    assert 'scope' not in agents.scenario_brief(run) and 'research' not in agents.scenario_brief(run)


def test_scoped_stream_researches_first_and_replays_without_calls(fake, monkeypatch):
    f = fake(calibrator=CALIBRATION)
    c = TestClient(api.app)
    rid = c.post('/runs', json={'prompt': 'A magnitude 7.3 quake hits Tokyo', 'scope': 'Japan'}).json()['run_id']

    def events():
        out, kind = [], None
        with c.stream('GET', f'/runs/{rid}/stream') as s:
            for line in lines(s):
                if line.startswith('event: '):
                    kind = line[7:]
                elif line.startswith('data: '):
                    out.append((kind, json.loads(line[6:])))
        return out
    ev = events()
    roles = [d['agent']['role'] for k, d in ev if k == 'agent' and d['agent']['status'] != 'running']
    assert roles[0] == 'research' and 'calibrator' in roles
    spec = next(d['spec'] for k, d in ev if k == 'spec')
    assert [x['id'] for x in spec['research']['findings']] == ['web:1', 'web:2', 'web:3', 'web:4', 'web:5']
    place = next(d['report'] for k, d in ev if k == 'report')['place']
    assert place['research']['findings'][1]['used_by'] == ['calibrator']
    calls = sum(f.by_role.values())
    api.CACHE.clear()
    events()  # replay from the run file: research and setup are in the spec
    assert sum(f.by_role.values()) == calls
    md = c.get(f'/runs/{rid}/report.md').text
    assert '5 cited findings' in md and URL in md
