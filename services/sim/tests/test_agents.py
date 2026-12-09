"""Agents with a scripted fake client: the tool loop, budgets, validation, plausibility, and replay without API calls."""
import json
from collections import Counter
from types import SimpleNamespace

import pytest

from sse import lines
from worldsim import agents, llm
from worldsim.engine import execute, make_config, prepare
from worldsim.parse import parse_prompt
from worldsim.world import world


def usage(i=1000, o=200, cache_read=0, cache_write=0):
    return SimpleNamespace(input_tokens=i, output_tokens=o, cache_read_input_tokens=cache_read, cache_creation_input_tokens=cache_write)


def final(obj, **u):
    return SimpleNamespace(stop_reason='end_turn', usage=usage(**u), content=[SimpleNamespace(type='text', text=json.dumps(obj))])


def tool_call(name, args, call_id='t1'):
    return SimpleNamespace(stop_reason='tool_use', usage=usage(),
                           content=[SimpleNamespace(type='tool_use', id=call_id, name=name, input=args)])


REFUSAL = SimpleNamespace(stop_reason='refusal', usage=usage(100, 0), content=[])


class Router:
    """Plays a script per role, chosen by a phrase in the system prompt; anything else is refused (deterministic path)."""
    def __init__(self, scripts: dict[str, list]):
        self.scripts = {k: list(v) for k, v in scripts.items()}
        self.calls, self.kwargs, self.by_role = 0, [], Counter()
        self.messages = self
        self.beta = SimpleNamespace(messages=self)

    def create(self, **kw):
        self.calls += 1
        self.kwargs.append(kw)
        assert kw['output_config']['format']['type'] == 'json_schema'
        assert kw.get('tool_choice', {'type': 'auto'})['type'] in ('auto', 'none')  # forcing a tool is a 400 on Opus/Sonnet 5.5
        for phrase, script in self.scripts.items():
            if phrase in kw['system']:
                self.by_role[phrase] += 1
                return script.pop(0) if len(script) > 1 else script[0]
        return REFUSAL


@pytest.fixture
def llm_on(monkeypatch, tmp_path):
    monkeypatch.setenv('WORLDSIM_LLM', 'on')
    monkeypatch.setattr(llm, 'CACHE_DIR', tmp_path / 'llm')

    def install(scripts):
        fake = Router(scripts)
        monkeypatch.setattr(llm, '_client', fake)
        return fake
    return install


def test_agent_loop_runs_tools_and_forces_an_answer(llm_on):
    fake = llm_on({'S': [tool_call('echo', {'x': 'a'}), tool_call('echo', {'x': 'b'}, 't2'), final({'done': True})]})
    seen = []
    tools = [{'name': 'echo', 'description': 'd', 'input_schema': {'type': 'object'}, 'fn': lambda x: seen.append(x) or {'got': x}}]
    b = llm.Budget()
    out = llm.agent('S', 'u', {'type': 'object'}, tools, budget=b, max_turns=3)
    assert out == {'done': True} and seen == ['a', 'b'] and fake.calls == 3
    last = fake.kwargs[-1]
    assert last['tool_choice'] == {'type': 'none'}  # last allowed turn must answer
    assert last['tools'][0]['strict'] is True and last['cache_control'] == {'type': 'ephemeral'}
    results = last['messages'][-1]['content']
    assert results[0]['type'] == 'tool_result' and json.loads(results[0]['content']) == {'got': 'b'}
    assert b.calls == 3


def test_tool_errors_go_back_to_the_model(llm_on):
    fake = llm_on({'S': [tool_call('boom', {}), final({'ok': 1})]})
    tools = [{'name': 'boom', 'description': 'd', 'input_schema': {'type': 'object'}, 'fn': lambda: 1 / 0}]
    assert llm.agent('S', 'u', {'type': 'object'}, tools) == {'ok': 1}
    assert fake.kwargs[-1]['messages'][-1]['content'][0]['is_error'] is True


def test_sub_budget_charges_parent_and_bills_cache_tokens(llm_on):
    llm_on({'S': [final({'a': 1}, i=0, o=0, cache_read=1_000_000, cache_write=1_000_000)]})
    run_b = llm.Budget(max_usd=1.0)
    role_b = run_b.child(0.5)
    llm.agent('S', 'u', {'type': 'object'}, model='claude-opus-5-5', budget=role_b)
    assert role_b.usd == pytest.approx(0.20 + 4.0 * 1.25) and run_b.usd == role_b.usd  # cache read $0.20/MTok, write 1.25× input
    assert not role_b.allow()                                                          # over its own cap
    assert not run_b.child(0.5).allow()                                                # parent over its cap blocks every child


def test_refusal_and_out_of_turns_return_none(llm_on):
    llm_on({'S': [REFUSAL]})
    b = llm.Budget()
    assert llm.agent('S', 'u', {'type': 'object'}, budget=b) is None and b.refusals == 1
    llm_on({'S': [tool_call('echo', {'x': 'a'})]})
    tools = [{'name': 'echo', 'description': 'd', 'input_schema': {'type': 'object'}, 'fn': lambda x: x}]
    assert llm.agent('S', 'u2', {'type': 'object'}, tools, max_turns=2) is None


INTAKE = {'event_type': 'disaster', 'origin_place': 'Istanbul', 'is_global': False, 'needs_clarification': False, 'clarifying_question': None,
          'actors': ['AFAD'], 'mechanisms': ['ground shaking', 'collapse of 40% of buildings'], 'title': 'M8.1 earthquake hits Istanbul',
          'plausibility': {'verdict': 'stretched', 'reasons': ['Magnitude 8.1 is near the upper end for the North Anatolian Fault.', 'It would kill 2 million people.'],
                           'adjusted_premise': None}, 'evidence': ['place:1']}


def test_intake_validated(llm_on):
    llm_on({'intake analyst': [final(INTAKE)]})
    spec = parse_prompt('A magnitude 8.1 quake hits Istanbul', world())
    assert spec.parser == 'llm' and spec.plausibility.verdict == 'stretched' and spec.plausibility.generator == 'llm'
    assert spec.plausibility.reasons == ['Magnitude 8.1 is near the upper end for the North Anatolian Fault.']  # invented "2 million" cut
    assert spec.mechanisms == ['ground shaking']  # invented "40%" cut
    assert spec.clarifying_question is None and spec.module == 'disaster'


def test_rules_plausibility_gate_without_llm():
    spec = parse_prompt('A magnitude 11 quake hits Istanbul', world())
    assert next(a.value for a in spec.assumptions if a.id == 'magnitude') == 11.0  # two-digit magnitudes parse
    assert spec.plausibility.verdict == 'impossible' and spec.plausibility.generator == 'rules'
    assert spec.clarifying_question.startswith('This premise looks impossible')
    assert parse_prompt('A magnitude 9.1 quake hits Tokyo', world()).plausibility.verdict == 'stretched'
    assert parse_prompt('A magnitude 7.1 quake hits Tokyo', world()).plausibility is None  # not judged without the agent


def test_physical_limit_outranks_the_agent(llm_on):
    llm_on({'intake analyst': [final({**INTAKE, 'plausibility': {'verdict': 'realistic', 'reasons': [], 'adjusted_premise': None}})]})
    assert parse_prompt('A magnitude 11 quake hits Istanbul', world()).plausibility.verdict == 'impossible'


SCALE = {'reach_expected': 'regional', 'reach_why': 'Shaking stays within the Marmara region. Deaths reach 300,000.',
         'analog_bands': [{'analog_id': 'analog:izmit1999', 'band': 'above', 'why': 'Larger magnitude under a bigger city.'},
                          {'analog_id': 'analog:atlantis', 'band': 'far above', 'why': 'not in the library'}],
         'branches': [{'title': 'Weak building stock', 'path': 'older housing fails', 'trigger': 'code enforcement was poor', 'likelihood': 'possible',
                       'tails': [{'key': 'prior:theta_shift', 'side': 'lower'}, {'key': 'made_up', 'side': 'upper'}]},
                      {'title': 'Untranslatable', 'path': 'x', 'trigger': 'y', 'likelihood': 'likely', 'tails': [{'key': 'nope', 'side': 'upper'}]}],
         'evidence': ['analog:izmit1999']}


def test_scale_assessor_validated(llm_on):
    llm_on({'scale assessor': [tool_call('list_priors', {}), final(SCALE)]})
    run = prepare(make_config(parse_prompt('A magnitude 8.1 quake hits Istanbul', world()), 1, 'sa', 'fixture'))
    audit = []
    hyp = agents.scale_assessor(run, llm.Budget(), audit)
    assert hyp.reach_expected == 'regional' and hyp.reach_why == 'Shaking stays within the Marmara region.'  # invented toll cut
    assert [b.analog_id for b in hyp.analog_bands] == ['izmit1999']                                       # unknown analog dropped
    assert len(hyp.branches) == 1 and [(t.key, t.side) for t in hyp.branches[0].tails] == [('theta_shift', 'lower')]
    assert audit[0]['role'] == 'scale' and audit[0]['ok'] and 'prior:theta_shift' in audit[0]['evidence']
    # the engine sizes the agent's branch and scores the forecast
    run.config.spec.scale = hyp
    execute(run)
    s = run.scale
    assert [b['id'] for b in s['branches']] == [hyp.branches[0].id] and s['branches'][0]['likelihood'] == 'possible'
    assert 'computed_likelihood' in s['branches'][0] and 'forecast' in s['measurement']


def test_stream_sends_scale_and_replays_without_calls(llm_on, monkeypatch):
    from fastapi.testclient import TestClient
    from worldsim import api
    monkeypatch.setattr(api, 'FRAME_DELAY', 0)
    fake = llm_on({'intake analyst': [final(INTAKE)], 'scale assessor': [final(SCALE)]})
    c = TestClient(api.app)
    rid = c.post('/runs', json={'prompt': 'A magnitude 8.1 quake hits Istanbul'}).json()['run_id']

    def scale_events():
        out = []
        with c.stream('GET', f'/runs/{rid}/stream') as s:
            kind = None
            for line in lines(s):
                if line.startswith('event: '):
                    kind = line[7:]
                elif line.startswith('data: ') and kind == 'scale':
                    out.append(json.loads(line[6:])['scale'])
        return out

    first = scale_events()
    assert first[0]['plausibility']['verdict'] == 'stretched'
    assert first[-1]['hypothesis']['reach_expected'] == 'regional'
    saved = c.get(f'/runs/{rid}').json()['spec']
    assert saved['scale']['reach_expected'] == 'regional'
    audit_lines = api.audit_path(rid).read_text().splitlines()
    roles_logged = [json.loads(l)['role'] for l in audit_lines]  # setup roles finish in either order
    assert roles_logged[:2] == ['intake', 'researcher'] and sorted(roles_logged[2:4]) == ['actors', 'calibrator'] and roles_logged[4] == 'scale'
    roles = dict(fake.by_role)
    api.CACHE.clear()  # force a fresh prepare from the saved config
    again = scale_events()
    assert again[0]['hypothesis']['reach_expected'] == 'regional' and dict(fake.by_role) == roles  # forecast came from the spec


CALIBRATION = {'proposals': [
    {'key': 'prior:depth_km', 'value': 12.0, 'low': 10.0, 'high': 20.0, 'rationale': 'Marmara events are shallow crustal ruptures.', 'evidence': ['prior:depth_km']},
    {'key': 'intensity_offset', 'value': 9.0, 'low': -9.0, 'high': 9.0, 'rationale': 'Wider than allowed.', 'evidence': ['prior:intensity_offset']},
    {'key': 'theta_shift', 'value': 0.2, 'low': None, 'high': None, 'rationale': 'No citation.', 'evidence': ['analog:not_retrieved']},
    {'key': 'magnitude', 'value': 7.0, 'low': None, 'high': None, 'rationale': 'The user set this.', 'evidence': ['prior:depth_km']},
    {'key': 'made_up', 'value': 1.0, 'low': None, 'high': None, 'rationale': 'Not a parameter.', 'evidence': ['prior:depth_km']},
]}


def test_cached_answer_keeps_its_evidence(llm_on):
    # a repeated prompt is answered from the disk cache; its tool lookups are replayed so cited values still validate
    fake = llm_on({'calibrator for Worldsim': [tool_call('list_priors', {}), final(CALIBRATION)]})
    steps = []
    for _ in range(2):
        run = prepare(make_config(parse_prompt('A magnitude 8.1 quake hits Istanbul', world()), 1, 'cal', 'fixture'))
        steps.append(agents.calibrator(run, llm.Budget(), [])[0])
    assert fake.by_role['calibrator for Worldsim'] == 2  # tool turn + answer, once: the second run made no calibrator call
    assert steps[1].summary == steps[0].summary and steps[1].summary.startswith('Set 2 parameters')


def test_calibrator_clamps_and_requires_evidence(llm_on):
    llm_on({'calibrator for Worldsim': [tool_call('list_priors', {}), final(CALIBRATION)]})
    from worldsim.engine import apply_llm_assumptions
    run = prepare(make_config(parse_prompt('A magnitude 8.1 quake hits Istanbul', world()), 1, 'cal', 'fixture'))
    audit = []
    step, apply = agents.calibrator(run, llm.Budget(), audit)
    assert step.status == 'done' and step.summary.startswith('Set 2 parameters') and 'discarded 3' in step.summary
    apply(run.config.spec)
    llm_rows = {a.id: a for a in run.config.spec.assumptions if a.origin == 'llm'}
    assert set(llm_rows) == {'depth_km', 'intensity_offset'}  # uncited, user-locked (magnitude) and unknown keys dropped
    att = llm_rows['intensity_offset']
    assert (att.low, att.high, att.value) == (-0.7, 0.7, 0.7)  # cannot widen the code range; value clamped into it
    apply_llm_assumptions(run.priors, run.config.spec, run.overrides)
    depth = next(p for p in run.priors if p.key == 'depth_km')
    assert (depth.value, depth.low, depth.high, depth.origin) == (12.0, 10.0, 20.0, 'llm') and depth.source.startswith('calibrator (AI)')
    assert next(p for p in run.priors if p.key == 'magnitude').origin == 'user'


def test_setup_step_streams_and_replays(llm_on, monkeypatch):
    from fastapi.testclient import TestClient
    from worldsim import api
    monkeypatch.setattr(api, 'FRAME_DELAY', 0)
    fake = llm_on({'calibrator for Worldsim': [tool_call('list_priors', {}), final(CALIBRATION)]})
    c = TestClient(api.app)
    rid = c.post('/runs', json={'prompt': 'A magnitude 8.1 quake hits Istanbul'}).json()['run_id']

    def stream():
        out = []
        with c.stream('GET', f'/runs/{rid}/stream') as s:
            kind = None
            for line in lines(s):
                if line.startswith('event: '):
                    kind = line[7:]
                elif line.startswith('data: ') and kind in ('agent', 'spec', 'frame'):
                    out.append((kind, json.loads(line[6:])))
        return out

    ev = stream()
    kinds = [k for k, _ in ev]
    assert kinds.index('spec') < kinds.index('frame')  # setup finishes before the ensemble streams
    agent_events = [d['agent'] for k, d in ev if k == 'agent']
    assert [(a['role'], a['status']) for a in agent_events[:2]] == [('researcher', 'running'), ('researcher', 'failed')]  # refused: no dossier
    assert [a['status'] for a in agent_events[2:4]] == ['running', 'running']
    assert {a['role']: a['status'] for a in agent_events[4:]} == {'calibrator': 'done', 'actors': 'failed'}  # actors refused: no policies
    spec = next(d['spec'] for k, d in ev if k == 'spec')
    assert any(a['origin'] == 'llm' and a['id'] == 'depth_km' for a in spec['assumptions'])
    saved = json.loads((api.RUNS_DIR / f'{rid}.json').read_text())
    assert saved['agents']['setup_done'] and sorted(st['role'] for st in saved['agents']['steps']) == ['actors', 'calibrator', 'researcher']
    assert 'replan' not in saved['agents']  # nothing to revise without policies
    calls = fake.by_role['calibrator for Worldsim']
    api.CACHE.clear()
    again = [d['agent'] for k, d in stream() if k == 'agent']
    assert sorted(a['status'] for a in again) == ['done', 'failed', 'failed'] and fake.by_role['calibrator for Worldsim'] == calls  # roster replayed, no call
    report = c.get(f'/runs/{rid}/report').json()
    assert any(a['id'] == 'depth_km' and a['origin'] == 'llm' for a in report['appendix']['assumptions'])


ACTORS = {'policies': [
    {'actor': 'AFAD and international partners', 'action': 'aid', 'scope': 'origin', 'threshold': 50.0, 'lag_days': 30.0, 'duration_days': 10.0,
     'rationale': 'Turkey requests international search teams quickly.', 'evidence': ['country:TUR', 'analog:not_retrieved']},
    {'actor': 'UN OCHA', 'action': 'aid', 'scope': 'all', 'threshold': 5.0, 'lag_days': 2.0, 'duration_days': None, 'rationale': 'Same action again.', 'evidence': []},
    {'actor': 'Ministry of Health', 'action': 'lockdown', 'scope': 'origin', 'threshold': 5.0, 'lag_days': 2.0, 'duration_days': 30.0, 'rationale': 'Not on this menu.', 'evidence': []},
]}
REVISED = {'policies': [{**ACTORS['policies'][0], 'threshold': 20.0, 'lag_days': 10.0}]}
ACTORS_PHRASE = 'You decide for the actors'


def quake_run(rid='act'):
    return prepare(make_config(parse_prompt('A magnitude 8.1 quake hits Istanbul', world()), 1, rid, 'fixture'))


def test_actors_menu_scope_and_clamp(llm_on):
    llm_on({ACTORS_PHRASE: [tool_call('get_country', {'iso3': 'TUR'}), final(ACTORS)]})
    from worldsim.engine import refresh_priors
    run = quake_run()
    assert agents.setup_roles(run) == ['calibrator', 'actors']
    step, apply = agents.actors(run, llm.Budget(), [])
    assert step.status == 'done' and step.summary.startswith('1 conditional policy')
    apply(run.config.spec)
    [pol] = run.config.spec.policies  # duplicate (action, scope) and off-menu action dropped
    assert (pol.id, pol.scope, pol.evidence) == ('aid_all', 'all', ['country:TUR'])  # menu scope enforced; unretrieved evidence dropped
    vals = {a.id: a.value for a in run.config.spec.assumptions if a.id.startswith('pol_')}
    assert vals == {'pol_aid_all_threshold': 50.0, 'pol_aid_all_lag': 10.0}  # lag clamped into the menu range; aid has no duration
    refresh_priors(run)
    thr = next(p for p in run.priors if p.key == 'pol_aid_all_threshold')
    assert (thr.value, thr.low, thr.high, thr.origin) == (50.0, 10.0, 10000.0, 'llm')  # agent sets the center; the ensemble keeps the range
    execute(run)
    assert run.traj.decisions and run.traj.decisions[0]['policy'] == 'aid_all'
    d = run.report['decisions']
    assert d['policies'][0]['fired_runs'] == len(run.ensemble) and d['adaptation'] is None


def test_replan_round(llm_on):
    from worldsim.engine import quick_look, refresh_priors
    fake = llm_on({ACTORS_PHRASE: [final(ACTORS), final(REVISED)]})
    run = quake_run('rp')
    agents.actors(run, llm.Budget(), [])[1](run.config.spec)
    refresh_priors(run)
    look = quick_look(run, 4)
    assert look['n'] == 4 and look['fired']['aid_all']['runs'] == 4
    step, apply = agents.replan(run, llm.Budget(), [], look=look)
    assert 'first_look' in fake.kwargs[-1]['messages'][0]['content'] and step.summary == 'Revised 1 and dropped 0 of 1 policies after a first look at 4 runs.'
    apply(run.config.spec)
    [pol] = run.config.spec.policies
    assert pol.id == 'aid_all' and pol.revised  # same id: priors, branches and the report line up across the round


def test_stream_replans_once(llm_on, monkeypatch):
    from fastapi.testclient import TestClient
    from worldsim import api
    monkeypatch.setattr(api, 'FRAME_DELAY', 0)
    monkeypatch.setattr(api, 'REPLAN_N', 4)
    fake = llm_on({ACTORS_PHRASE: [final(ACTORS), final(REVISED)]})
    c = TestClient(api.app)
    rid = c.post('/runs', json={'prompt': 'A magnitude 8.1 quake hits Istanbul'}).json()['run_id']

    def roles():
        with c.stream('GET', f'/runs/{rid}/stream') as s:
            return [json.loads(l[6:])['agent'] for l in lines(s) if l.startswith('data: {"type":"agent"')]
    first = roles()
    assert [a['status'] for a in first if a['role'] == 'replan'] == ['running', 'done']
    saved = json.loads((api.RUNS_DIR / f'{rid}.json').read_text())
    assert saved['agents']['replan']['revised'] and saved['agents']['replan']['first_plan'][0]['threshold'] == 50.0
    assert saved['config']['spec']['policies'][0]['revised']
    report = c.get(f'/runs/{rid}/report').json()
    assert report['decisions']['adaptation']['n'] == 4 and '**Who decided what**' in c.get(f'/runs/{rid}/report.md').text
    calls = fake.by_role[ACTORS_PHRASE]
    api.CACHE.clear()
    again = roles()
    assert [a['role'] for a in again if a['role'] == 'replan'] == ['replan'] and fake.by_role[ACTORS_PHRASE] == calls  # replayed, no call


def test_reporter_and_critic_stored_for_replay(llm_on, monkeypatch):
    from fastapi.testclient import TestClient
    from worldsim import api
    monkeypatch.setattr(api, 'FRAME_DELAY', 0)
    fake = llm_on({'You write two paragraphs': [final({'paragraph': 'It kills 123456 people.', 'scale_paragraph': 'The quake stays within one region.'})],
                   'You review a finished Worldsim run': [final({'flags': [{'kind': 'missing_mechanism', 'text': 'Aftershocks are not modeled.'},
                                                                           {'kind': 'inconsistent', 'text': 'It reaches 77 countries.'}]})]})
    c = TestClient(api.app)
    rid = c.post('/runs', json={'prompt': 'A magnitude 8.1 quake hits Istanbul'}).json()['run_id']
    with c.stream('GET', f'/runs/{rid}/stream') as s:
        report = next(json.loads(l[6:])['report'] for l in lines(s) if l.startswith('data: {"type":"report"'))
    assert report['headline_generator'] == 'template'                       # invented number: the template headline stands
    assert report['scale']['narrative'] == 'The quake stays within one region.'
    assert [f['text'] for f in report['confidence']['flags'] if f['generator'] == 'llm'] == ['Aftershocks are not modeled.']
    saved = json.loads((api.RUNS_DIR / f'{rid}.json').read_text())['agents']
    assert saved['report_text']['scale_narrative'] and saved['voices']  # voice lines kept (empty: the fake refuses them)
    log = [json.loads(l) for l in (api.RUNS_DIR / 'calibration.jsonl').read_text().splitlines()]
    assert any(r['run_id'] == rid and r['measured']['reach']['mode'] and r['truth'] is None for r in log)
    calls = fake.calls
    api.CACHE.clear()  # fresh prepare from the run file: replay
    again = c.get(f'/runs/{rid}/report').json()
    assert again['scale']['narrative'] == report['scale']['narrative'] and fake.calls == calls  # no API call on replay


# --- server tools (web search / web fetch) ---------------------------------------------------------------------
SEARCH_TOOLS = [{'type': 'web_search_20260209', 'name': 'web_search', 'max_uses': 2}, {'type': 'web_fetch_20260209', 'name': 'web_fetch', 'max_uses': 1}]


def fetch_block(url, text):
    """The shape the 2026-11-28 spike recorded: web_fetch_tool_result → content (web_fetch_result) → content (document) → source.data."""
    return SimpleNamespace(type='web_fetch_tool_result', content=SimpleNamespace(
        type='web_fetch_result', url=url, content=SimpleNamespace(type='document', source=SimpleNamespace(type='text', data=text))))


def server_usage(searches=0, fetches=0, **u):
    return SimpleNamespace(**vars(usage(**u)), server_tool_use=SimpleNamespace(web_search_requests=searches, web_fetch_requests=fetches))


def final_with_fetch(obj, url, text, searches=1):
    return SimpleNamespace(stop_reason='end_turn', usage=server_usage(searches, 1),
                           content=[SimpleNamespace(type='server_tool_use', id='s1', name='web_fetch', input={'url': url}),
                                    fetch_block(url, text), SimpleNamespace(type='text', text=json.dumps(obj))])


def test_pause_turn_continues(llm_on):
    pause = SimpleNamespace(stop_reason='pause_turn', usage=usage(), content=[SimpleNamespace(type='server_tool_use', id='s1', name='web_search', input={})])
    fake = llm_on({'S': [pause, final({'ok': 1})]})
    assert llm.agent('S', 'u', {'type': 'object'}, server_tools=SEARCH_TOOLS, max_turns=3) == {'ok': 1}
    assert fake.calls == 2
    assert fake.kwargs[-1]['messages'][-1]['role'] == 'assistant'  # resumed with the paused content, no new user turn
    assert fake.kwargs[0]['tools'][-1] == SEARCH_TOOLS[-1]          # server tools pass through unchanged


def tiny_pdf(text: str) -> bytes:
    """A one-page PDF whose page draws `text` in Helvetica: enough for text extraction."""
    stream = f'BT /F1 12 Tf 72 720 Td ({text}) Tj ET'.encode()
    objs = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
            b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
            b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream', b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    out, offs = b'%PDF-1.4\n', []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b'%d 0 obj\n' % i + o + b'\nendobj\n'
    xref = len(out)
    out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objs) + 1) + b''.join(b'%010d 00000 n \n' % o for o in offs)
    return out + b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objs) + 1, xref)


def test_fetched_pdf_text_is_extracted():
    """WHO and most statistics offices publish PDFs; web_fetch returns them base64, and their text is what verification reads."""
    import base64
    data = base64.b64encode(tiny_pdf('Of these 1 000 cases, 479 were fatal')).decode()
    block = SimpleNamespace(type='web_fetch_tool_result', content=SimpleNamespace(type='web_fetch_result', url='https://who.int/r.pdf',
            content=SimpleNamespace(type='document', source=SimpleNamespace(type='base64', media_type='application/pdf', data=data))))
    assert 'Of these 1 000 cases, 479 were fatal' in llm.fetched_pages([block])['https://who.int/r.pdf']
    bad = SimpleNamespace(type='web_fetch_tool_result', content=SimpleNamespace(type='web_fetch_result', url='https://who.int/x.pdf',
          content=SimpleNamespace(type='document', source=SimpleNamespace(type='base64', media_type='application/pdf', data='bm90IGEgcGRm'))))
    assert llm.fetched_pages([bad]) == {}  # an unreadable PDF is skipped, so its findings stay unverified


def test_budget_counts_searches_and_fetches(llm_on):
    llm_on({'S': [final_with_fetch({'ok': 1}, 'https://who.int/a', 'page text', searches=3)]})
    b = llm.Budget()
    llm.agent('S', 'u', {'type': 'object'}, server_tools=SEARCH_TOOLS, budget=b)
    assert (b.searches, b.fetches) == (3, 1)


def test_fetch_results_captured_and_cached(llm_on):
    fake = llm_on({'S': [final_with_fetch({'ok': 1}, 'https://who.int/a', 'page text')]})
    got = {}
    assert llm.agent('S', 'u', {'type': 'object'}, server_tools=SEARCH_TOOLS, fetched=got) == {'ok': 1}
    assert got == {'https://who.int/a': 'page text'} and fake.calls == 1
    again = {}
    assert llm.agent('S', 'u', {'type': 'object'}, server_tools=SEARCH_TOOLS, fetched=again) == {'ok': 1}
    assert again == got and fake.calls == 1  # the cache hit restores the fetched pages and makes no call


def test_server_search_cost(llm_on):
    llm_on({'S': [SimpleNamespace(stop_reason='end_turn', usage=server_usage(3, 0, i=0, o=0), content=[SimpleNamespace(type='text', text='{}')])]})
    b = llm.Budget()
    llm.agent('S', 'u', {'type': 'object'}, server_tools=SEARCH_TOOLS, budget=b)
    assert abs(b.usd - 3 * llm.WEB_SEARCH_USD) < 1e-12 and llm.WEB_SEARCH_USD == 0.01


# --- researcher and the dossier --------------------------------------------------------------------------------
RESEARCH_PHRASE = 'researcher for Worldsim'
USGS = 'https://earthquake.usgs.gov/x'
USGS_PAGE = 'Hypocenters of large North Anatolian Fault events lie at a depth of about 12 km in the Marmara region.'
RESEARCH = {'findings': [
    {'claim': 'Marmara hypocenters lie at about 12 km depth', 'value': 12.0, 'unit': 'km', 'as_of': None, 'url': USGS, 'publisher': 'USGS',
     'excerpt': 'at a depth of about 12 km in the Marmara region', 'iso3': ['TUR'], 'prior_keys': ['depth_km', 'made_up'], 'topic': 'quake depth'},
    {'claim': 'Istanbul has 99 million people', 'value': 99e6, 'unit': 'people', 'as_of': None, 'url': 'https://blog.example.com/a',
     'publisher': 'A blog', 'excerpt': 'Istanbul has 99 million people', 'iso3': ['TUR'], 'prior_keys': [], 'topic': 'population'},
]}


def researched_run(llm_on, rid='res'):
    llm_on({RESEARCH_PHRASE: [final_with_fetch(RESEARCH, USGS, USGS_PAGE)]})
    run = quake_run(rid)
    step, apply = agents.researcher(run, llm.Budget(), [])
    apply(run.config.spec)
    return run, step


def test_researcher_grades_and_verifies(llm_on):
    run, step = researched_run(llm_on)
    d = agents.dossier(run)
    assert step.status == 'done' and step.summary == '2 facts: 1 official, 0 peer-reviewed, 1 other.'
    usgs, blog = d
    assert usgs.verified and usgs.tier == 'government' and blog.verified is False and blog.tier == 'other'
    assert usgs.applies_to.prior_keys == ['depth_km']  # a key the module does not have is dropped


def calibration_citing(fid, value):
    return {'proposals': [{'key': 'depth_km', 'value': value, 'low': None, 'high': None, 'rationale': 'USGS reports the depth.', 'evidence': [fid]}]}


def test_researcher_findings_feed_calibrator_and_upgrade_tier(llm_on):
    from worldsim.engine import refresh_priors
    run, _ = researched_run(llm_on)
    fid = agents.dossier(run)[0].id
    llm_on({'calibrator for Worldsim': [final(calibration_citing(fid, 12.0))]})
    step, apply = agents.calibrator(run, llm.Budget(), [])
    apply(run.config.spec)
    a = next(a for a in run.config.spec.assumptions if a.id == 'depth_km' and a.origin == 'llm')
    assert step.status == 'done' and fid in step.evidence and a.tier == 'government'
    refresh_priors(run)
    p = next(p for p in run.priors if p.key == 'depth_km')
    assert p.assumption().tier == 'government'  # what the report appendix shows


def test_tier_upgrade_needs_exact_verified_match(llm_on):
    run, _ = researched_run(llm_on)
    fid = agents.dossier(run)[0].id
    llm_on({'calibrator for Worldsim': [final(calibration_citing(fid, 12.12))]})
    _, apply = agents.calibrator(run, llm.Budget(), [])
    apply(run.config.spec)
    assert next(a for a in run.config.spec.assumptions if a.id == 'depth_km' and a.origin == 'llm').tier == 'guess'


def test_dossier_seeds_later_roles_and_unverified_numbers_are_cut(llm_on):
    run, _ = researched_run(llm_on)
    blog = agents.dossier(run)[1]
    bad = {'proposals': [{'key': 'depth_km', 'value': 15.0, 'low': None, 'high': None, 'rationale': 'Istanbul has 99 million people.', 'evidence': [blog.id]}]}
    fake = llm_on({'calibrator for Worldsim': [final(bad)]})
    _, apply = agents.calibrator(run, llm.Budget(), [])
    apply(run.config.spec)
    a = next(a for a in run.config.spec.assumptions if a.id == 'depth_km' and a.origin == 'llm')
    assert a.source.split('Evidence:')[0].strip() == 'calibrator (AI):' and a.tier == 'guess'  # the rationale stating it is cut
    assert 'unverified' in a.source  # the citation itself says what it is
    assert blog.id in fake.kwargs[0]['messages'][0]['content']   # the calibrator was told what was researched


def stream_events(c, rid, kinds=('agent', 'spec', 'frame')):
    out, kind = [], None
    with c.stream('GET', f'/runs/{rid}/stream') as s:
        for line in s.iter_lines():
            if line.startswith('event: '):
                kind = line[7:]
            elif line.startswith('data: ') and kind in kinds:
                out.append((kind, json.loads(line[6:])))
    return out


def test_budget_default_is_1_50():
    b = llm.Budget()
    assert b.max_usd == 1.50 and b.max_calls == 100


def test_research_runs_first_is_saved_and_replays_without_calls(llm_on, monkeypatch):
    from fastapi.testclient import TestClient
    from worldsim import api
    monkeypatch.setattr(api, 'FRAME_DELAY', 0)
    fake = llm_on({RESEARCH_PHRASE: [final_with_fetch(RESEARCH, USGS, USGS_PAGE)]})
    c = TestClient(api.app)
    rid = c.post('/runs', json={'prompt': 'A magnitude 8.1 quake hits Istanbul'}).json()['run_id']
    agents_ev = [d['agent'] for k, d in stream_events(c, rid) if k == 'agent']
    assert [(a['role'], a['status']) for a in agents_ev[:2]] == [('researcher', 'running'), ('researcher', 'done')]  # before the other roles
    saved = json.loads((api.RUNS_DIR / f'{rid}.json').read_text())['agents']
    assert len(saved['dossier']) == 2 and 'researcher' in [st['role'] for st in saved['steps']]
    calls = fake.by_role[RESEARCH_PHRASE]
    api.CACHE.clear()
    stream_events(c, rid)
    assert fake.by_role[RESEARCH_PHRASE] == calls == 1  # replay: no research call
    report = c.get(f'/runs/{rid}/report').json()
    assert [f['url'] for f in report['research']] == [USGS, 'https://blog.example.com/a']
    branch = c.post('/runs', json={'prompt': 'what if relief arrives faster', 'parent_run_id': rid}).json()['run_id']
    assert json.loads((api.RUNS_DIR / f'{branch}.json').read_text())['agents']['dossier'] == saved['dossier']  # branches inherit it


def test_researcher_failure_leaves_setup_as_before(llm_on, monkeypatch):
    from fastapi.testclient import TestClient
    from worldsim import api
    monkeypatch.setattr(api, 'FRAME_DELAY', 0)
    fake = llm_on({'calibrator for Worldsim': [tool_call('list_priors', {}), final(CALIBRATION)]})  # researcher refused
    c = TestClient(api.app)
    rid = c.post('/runs', json={'prompt': 'A magnitude 8.1 quake hits Istanbul'}).json()['run_id']
    agents_ev = [d['agent'] for k, d in stream_events(c, rid) if k == 'agent']
    assert agents_ev[1]['role'] == 'researcher' and agents_ev[1]['status'] == 'failed'
    saved = json.loads((api.RUNS_DIR / f'{rid}.json').read_text())['agents']
    assert saved['dossier'] == []
    cal = next(kw for kw in fake.kwargs if 'calibrator for Worldsim' in kw['system'])
    assert '"research"' not in cal['messages'][0]['content']  # the calibrator saw the same brief as without a researcher


# --- final-review fixes ------------------------------------------------------------------------------------------
def test_research_brief_adds_no_numbers(llm_on):
    """#2/#7: ids, unverified topics and non-official claims in role messages must not widen the allowed numbers."""
    from worldsim.voices import NUM
    run, _ = researched_run(llm_on)
    run.agent_state['dossier'][1]['applies_to']['topic'] = '2023 quake 44 deaths'
    brief = json.dumps(agents.research_brief(run))
    usgs_claim = agents.dossier(run)[0].claim
    assert set(NUM.findall(brief)) == set(NUM.findall(usgs_claim))  # only the verified official claim brings numbers
    assert all(not any(ch.isdigit() for ch in f.id[2:]) for f in agents.dossier(run))


def test_tier_upgrade_needs_the_finding_tagged_for_that_prior(llm_on):
    """#3: a verified official value placed on a prior the finding was not researched for stays unverified."""
    run, _ = researched_run(llm_on)
    run.agent_state['dossier'][0]['applies_to']['prior_keys'] = []
    fid = agents.dossier(run)[0].id
    llm_on({'calibrator for Worldsim': [final(calibration_citing(fid, 12.0))]})
    _, apply = agents.calibrator(run, llm.Budget(), [])
    apply(run.config.spec)
    assert next(a for a in run.config.spec.assumptions if a.id == 'depth_km' and a.origin == 'llm').tier == 'guess'


def test_answer_is_the_last_text_block(llm_on):
    """#4: with server tools the model may narrate before searching; the JSON answer comes last."""
    resp = SimpleNamespace(stop_reason='end_turn', usage=usage(), content=[SimpleNamespace(type='text', text='Let me search.'),
                           SimpleNamespace(type='server_tool_use', id='s1', name='web_search', input={}), SimpleNamespace(type='text', text='{"ok": 2}')])
    llm_on({'S': [resp]})
    assert llm.agent('S', 'u', {'type': 'object'}, server_tools=SEARCH_TOOLS) == {'ok': 2}


def test_fetch_is_capped():
    """#6: one large page must not blow the research budget inside a single call."""
    fetch = next(t for t in agents.SERVER_TOOLS if t['name'] == 'web_fetch')
    assert fetch['max_content_tokens'] == 20000


def test_claims_are_capped():
    from worldsim import research
    f = research.make_finding({'claim': 'x' * 500, 'url': USGS, 'excerpt': 'depth'}, {USGS: USGS_PAGE}, '2026-11-28')
    assert len(f.claim) == research.CLAIM_MAX == 200


def test_research_streams_progress_while_waiting(llm_on, monkeypatch):
    """#5: the stream must not go silent while the researcher works."""
    import time as _t
    from fastapi.testclient import TestClient
    from worldsim import api
    monkeypatch.setattr(api, 'FRAME_DELAY', 0)
    monkeypatch.setattr(api, 'RESEARCH_POLL_S', 0.05)
    fake = llm_on({RESEARCH_PHRASE: [final_with_fetch(RESEARCH, USGS, USGS_PAGE)]})
    slow = fake.create
    fake.create = lambda **kw: (_t.sleep(0.4) if RESEARCH_PHRASE in kw['system'] else None) or slow(**kw)
    c = TestClient(api.app)
    rid = c.post('/runs', json={'prompt': 'A magnitude 8.1 quake hits Istanbul'}).json()['run_id']
    ev = stream_events(c, rid, kinds=('agent', 'progress'))
    kinds = [(k, d.get('agent', {}).get('role') or d.get('label', '')) for k, d in ev]
    first_done = next(i for i, (k, d) in enumerate(ev) if k == 'agent' and d['agent']['status'] != 'running')
    assert any(k == 'progress' and 'Research' in d.get('label', '') for k, d in ev[:first_done]), kinds[:6]
