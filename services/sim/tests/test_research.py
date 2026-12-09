"""Research core: domain grading, quote checking, findings in the evidence gate."""
from worldsim import research
from worldsim.models import Finding

PAGE = ("On 20 March 2023, Türkiye’s Disaster and Emergency Management Presidency (AFAD) reported that the death toll "
        "from the devastating earthquakes on 6 February has increased to 50,783.")


def test_grade_by_domain():
    g = research.grade
    assert g('https://www.who.int/x') == 'government'
    assert g('https://www.cdc.gov/flu') == 'government'
    assert g('https://www.gfdrr.org/en/publication/x') == 'government'  # World Bank-hosted disaster facility
    assert g('https://www.gov.uk/guidance') == 'government'
    assert g('https://www.thelancet.com/journals/x') == 'peer_reviewed'
    assert g('https://arxiv.org/abs/1') == 'other'
    assert g('https://reliefweb.int/report/x') == 'other'
    assert g('https://www.bbc.com/news') == 'other'
    assert g('https://evil-who.int.example.com/x') == 'other'


def test_verify_requires_excerpt_on_page_and_numbers_in_excerpt():
    ex = 'the death toll from the devastating earthquakes on 6 February has increased to 50,783'
    assert research.verify('AFAD: 50,783 deaths', 50783, ex, PAGE)
    assert research.verify('AFAD: 50,783 deaths', 50783, '  The  DEATH toll from the devastating\nearthquakes on 6 February has increased to 50,783', PAGE)
    assert not research.verify('AFAD: 51,000 deaths', 51000, ex, PAGE)           # number not in the excerpt
    # the claim may carry context from elsewhere on the fetched page (a date, the event); the value must be in the quote
    assert research.verify('AFAD: 50,783 deaths by 20 March 2023 from the 6 February quakes', 50783, 'has increased to 50,783', PAGE)
    assert not research.verify('AFAD: 50,783 deaths by 2024', 50783, 'has increased to 50,783', PAGE)  # 2024 is nowhere on the page
    assert not research.verify('AFAD: deaths reached 2023', 2023, 'has increased to 50,783', PAGE)    # value on the page, not in the quote
    assert not research.verify('AFAD: 50,783 deaths', 50783, ex + ' and 9,000 injured', PAGE)  # excerpt not on the page
    assert not research.verify('deaths', None, '', PAGE)                        # nothing quoted


def raw(url='https://www.afad.gov.tr/x', **kw):
    return {'claim': 'AFAD: 50,783 deaths', 'value': 50783, 'unit': 'deaths', 'as_of': '2023-03-20', 'url': url, 'publisher': 'AFAD',
            'excerpt': 'has increased to 50,783', 'iso3': ['TUR'], 'prior_keys': [], 'topic': 'quake deaths', **kw}


def test_make_finding_verified_takes_domain_tier():
    f = research.make_finding(raw(), {'https://www.afad.gov.tr/x': PAGE}, '2026-11-28')
    assert isinstance(f, Finding) and f.verified and f.tier == 'government' and f.id.startswith('f:') and f.applies_to.iso3 == ['TUR']


def test_make_finding_unfetched_url_is_unverified_other():
    f = research.make_finding(raw('https://www.who.int/y'), {'https://www.afad.gov.tr/x': PAGE}, '2026-11-28')
    assert f.verified is False and f.tier == 'other'


def test_excerpt_capped_at_300():
    f = research.make_finding(raw(excerpt='x' * 500), {}, '2026-11-28')
    assert len(f.excerpt) == 300


def finding(verified: bool, claim='Deaths reached 9999', value=9999.0):
    return Finding(id=f'f:{int(verified)}', claim=claim, value=value, url='https://www.who.int/z', publisher='WHO', excerpt='deaths reached 9999',
                   retrieved='2026-11-28', tier='government' if verified else 'other', verified=verified)


def test_unverified_numbers_not_allowed():
    from worldsim.agents import clean_text
    from worldsim.evidence import Evidence
    from worldsim.world import World
    w = World('none', {}, [], {}, [], available=False)
    assert clean_text('About 9999 died.', Evidence(w, findings=[finding(False)]).text()) == ''
    assert clean_text('About 9999 died.', Evidence(w, findings=[finding(True)]).text()) == 'About 9999 died.'


def test_findings_citable_and_searchable():
    from worldsim.evidence import Evidence
    from worldsim.world import World
    ev = Evidence(World('none', {}, [], {}, [], available=False), findings=[finding(False)])
    assert ev.ok(['f:0'])
    hit = ev.search_findings('deaths', None)['items']
    assert hit[0]['id'] == 'f:0' and 'unverified' in hit[0]['source']
    assert 'search_findings' in [t['name'] for t in ev.tools(['search_findings'])]


def test_report_markdown_lists_research():
    from worldsim.report import research_markdown
    md = '\n'.join(research_markdown([finding(True).model_dump(), finding(False).model_dump()]))
    assert '## 13. Research' in md and 'https://www.who.int/z' in md and 'official' in md and 'unverified' in md
    assert research_markdown([]) == []


def test_researcher_brief_carries_the_scope_and_nothing_for_a_whole_world_run():
    """The researcher's user message is scenario_brief: a scoped run names its place there, so the researcher looks into
    that place; a whole-world run without a dossier has neither key, so its inputs (and cached answers) are unchanged."""
    from worldsim import agents
    from worldsim.engine import make_config, prepare
    from worldsim.geo import resolve_scope
    from worldsim.parse import parse_prompt
    from worldsim.world import world
    w = world()
    whole = agents.scenario_brief(prepare(make_config(parse_prompt('A magnitude 7.3 quake hits Tokyo', w), 1, 'w', 'fixture')))
    assert 'scope' not in whole and 'research' not in whole
    scope, _ = resolve_scope('Japan', w)
    scoped = agents.scenario_brief(prepare(make_config(parse_prompt('A magnitude 7.3 quake hits Tokyo', w, scope=scope), 1, 'w', 'fixture')))
    assert scoped['scope'].startswith(scope.label)
