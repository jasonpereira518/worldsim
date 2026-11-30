# Research engine, Phase 1 (core and per-run dossier): implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Before setup, a researcher agent gathers graded, verified facts about the scenario. Every later agent can cite them, and the report and the data drawer show them.

**Architecture:**
- A new `worldsim/research.py` holds the finding record, domain grading and quote checking.
- `llm.agent` learns Anthropic server tools: web search and web fetch.
- A `researcher` role runs first in `api.setup_events`. Its dossier is saved in the run file and seeded into each later role's `Evidence`.

**Tech stack:** Python 3.13, Pydantic, Anthropic SDK (`anthropic==1.15.0`), pytest with the `Router` fake client. On the web side: TypeScript and React.

**Spec:** `docs/superpowers/specs/2026-11-28-research-engine-design.md` (sections "Core" and "Use 1").

## Global constraints
- With `WORLDSIM_LLM` off, nothing changes: golden runs are identical, and no new call is made.
- An LLM-written number never reaches the engine without a code check. Agents still only choose inside code-defined ranges.
- Run budget defaults to `WORLDSIM_LLM_MAX_USD` = 1.50. The researcher's child cap is 0.50, and its time cap is `RESEARCH_CAP_S` = 90 s (env `WORLDSIM_RESEARCH_CAP_S`).
- Tiers: `government`, `peer_reviewed`, `other`. A finding is G or P only when `verified` is true and its domain grades G or P.
- Excerpts are verbatim, at most 300 characters. There are at most 20 findings per dossier.
- Server tools: `{'type': 'web_search_20260209', 'name': 'web_search', 'max_uses': 8}` and `{'type': 'web_fetch_20260209', 'name': 'web_fetch', 'max_uses': 6}`.
- Replays and branches make zero researcher calls; the dossier comes from the run file.
- Commit only when Jason asks.

## Review focus
1. The researcher returns findings citing URLs it never fetched. Those stay `verified=False` and tier `other` (test in Task 1).
2. A finding's value or claim states a number not present in its excerpt. It must not verify (Task 1).
3. An unverified finding's number appears in calibrator prose. `clean_text` must cut it (Task 3).
4. The researcher times out or is refused. Setup proceeds exactly as with no researcher, with the AgentStep marked failed (Task 5).
5. A cached researcher answer is replayed. Verification reruns against the cached fetched pages, and no web call is made (Task 2).

---

### Task 0: API spike (live; needs Jason's OK, a few cents)

**Files:** a scratch script only, under the session scratchpad. Nothing goes in the repo.

- [ ] **Step 1:** One `client.beta.messages.create` call on `claude-sonnet-5-5` with both server tools, `output_config.format` json_schema `{findings:[{claim,url,excerpt}]}`, `tool_choice auto`, and a question like "Türkiye 2023 earthquake deaths, AFAD".
- [ ] **Step 2:** Record:
  - whether the request is accepted;
  - the block types in `content`;
  - where the `web_fetch_tool_result` text lives;
  - the `usage.server_tool_use` fields;
  - whether `stop_reason` can be `pause_turn`.
- [ ] **Step 3:** If structured output is rejected alongside server tools, switch Task 2 to a strict client tool `submit_findings` whose input is the final answer. Write down the shapes for Task 2's fakes.

### Task 1: Finding model, grading, verification

**Files:**
- Create: `worldsim/research.py`, `worldsim/library/sources.json`, `tests/test_research.py`
- Modify: `worldsim/models.py` (add `Finding`, `AppliesTo`)

**Interfaces (produces):**
- `class AppliesTo(BaseModel)`: `iso3: list[str] = []`, `prior_keys: list[str] = []`, `topic: str = ''`
- `class Finding(BaseModel)`: `id`, `claim`, `value: float|None`, `unit=''`, `as_of: str|None`, `url`, `publisher`, `excerpt`, `retrieved`, `tier: Literal['government','peer_reviewed','other']`, `verified: bool`, `applies_to: AppliesTo`, `method: Literal['feed','web']`
- `grade(url: str) -> Literal['government','peer_reviewed','other']`
- `verify(claim: str, value: float|None, excerpt: str, page_text: str) -> bool`
- `make_finding(raw: dict, pages: dict[str, str], retrieved: str) -> Finding`. Here `raw` is the model's item; `pages` maps fetched url to text. It sets `id = 'f:' + sha256(url|excerpt|value)[:12]` and `excerpt = raw['excerpt'][:300]`, and the tier is `grade(url)` only if verified, otherwise `other`.
- `sources.json`: `{"government": [...], "peer_reviewed": [...], "never": [arxiv.org, medrxiv.org, biorxiv.org, ssrn.com, zenodo.org, researchgate.net], "republishers": [reliefweb.int]}`. A host matches if it equals an entry or ends with `.` + entry. Entries starting with `.` are suffixes (for example `.gov` and `.gov.uk`).

- [ ] **Step 1:** Write the failing tests in `tests/test_research.py`:
  - `test_grade_by_domain`: `who.int/x` → government, `www.cdc.gov` → government, `www.gov.uk` → government, `www.thelancet.com` → peer_reviewed, `arxiv.org/abs/1` → other, `reliefweb.int/report/x` → other, `bbc.com` → other, `evil-who.int.example.com` → other.
  - `test_verify_requires_excerpt_on_page_and_numbers_in_excerpt`:
    - excerpt not on page → False;
    - claim "50,783 deaths", excerpt containing "50,783" on the page → True;
    - claim "51,000 deaths", excerpt "50,783" → False;
    - whitespace and case differences between excerpt and page are ignored.
  - `test_make_finding_unfetched_url_is_unverified_other`: a url not in `pages` gives `verified is False` and `tier == 'other'`, even for `who.int`.
- [ ] **Step 2:** Run `.venv/bin/python -m pytest tests/test_research.py -q`. Expected: FAIL (import error).
- [ ] **Step 3:** Implement `research.py` and `sources.json`. Number checks reuse `voices.numbers_ok(claim + ' ' + f'{value:g}', excerpt)`. Normalize text by casefolding and collapsing whitespace.
- [ ] **Step 4:** Run the same command. Expected: PASS.

### Task 2: Server tools in `llm.agent`

**Files:** modify `worldsim/llm.py`; add `tests/test_llm_server_tools.py` (reuse the `Router` and `llm_on` fixtures from `tests/test_agents.py`).

**Interfaces:**
- `agent(..., server_tools: list[dict] | None = None, fetched: dict[str, str] | None = None)`.
  - `server_tools` are appended to `kwargs['tools']` unchanged (no `strict`, no `fn`) and are included in the cache key.
  - When `fetched` is given, the url and text of every `web_fetch_tool_result` are written into it. On a cache hit, the entry's `_fetched` is written into it.
- `stop_reason == 'pause_turn'` appends the assistant content and continues without adding a user message. This counts as a turn.
- `cost()` adds `usage.server_tool_use.web_search_requests * WEB_SEARCH_USD`, with `WEB_SEARCH_USD = 0.01`; check it against the pricing page at build time.
- Cache entries with server tools store `{'_out', '_tool_calls', '_fetched'}`.

- [ ] **Step 1:** Write the failing tests:
  - `test_pause_turn_continues`: script pause_turn, then final, gives the result; calls == 2.
  - `test_fetch_results_captured_and_cached`: a fake response with a `web_fetch_tool_result` block fills `fetched`. A second identical `agent` call makes 0 API calls and refills `fetched` from the cache.
  - `test_server_search_cost`: usage with `server_tool_use.web_search_requests=3` adds 0.03 to `Budget.usd`.
  - Use the block shapes recorded in Task 0.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement. Keep the existing tool-use branch unchanged for client tools.
- [ ] **Step 4:** Run `pytest tests/test_llm_server_tools.py tests/test_agents.py tests/test_llm.py -q`. Expected: PASS.

### Task 3: Findings in `Evidence`

**Files:** modify `worldsim/evidence.py`; test in `tests/test_research.py`.

**Interfaces:**
- `Evidence(world, spec=None, priors=None, findings: list[Finding] | None = None)` registers every finding in `seen` as an item with:
  - `id = finding.id`, `title = finding.claim`, `value = finding.value`, `unit`, `year = None`;
  - `source = f'{publisher} · {tier}' + ('' if verified else ' · unverified')`;
  - `text = excerpt`, and `_verified` set to `finding.verified`.
- `text()` skips items whose `_verified` is False. The `_verified` key is absent for non-finding items, which count as verified.
- New tool `search_findings(query: str, iso3: str | None)`: keyword score over claim, excerpt and topic, filtered by iso3. Add it to `SPECS` (iso3 is a nullable string).

- [ ] **Step 1:** Write the failing tests:
  - `test_unverified_numbers_not_allowed`: with an unverified finding "deaths 9999", `agents.clean_text('About 9999 died.', ev.text()) == ''`. With a verified one, the sentence is kept.
  - `test_findings_citable`: `ev.ok([finding.id])` is True without any tool call.
- [ ] **Step 2:** Run. Expected: FAIL. Then implement, and run again. Expected: PASS.

### Task 4: Researcher role

**Files:** create `worldsim/prompts/agent_researcher.md` (with a version header like the others); modify `worldsim/agents.py`; test in `tests/test_agents.py`.

**Interfaces:**
- `ROLES['researcher'] = {'model': llm.MID_MODEL, 'effort': 'medium', 'prompt': 'agent_researcher', 'tools': ['get_country', 'search_analogs', 'list_priors'], 'cap': 0.50, 'turns': 8}`, and `RUNNING['researcher'] = 'Researching the scenario on the web'`.
- `RESEARCHER_SCHEMA`: `{findings: [{claim, value: number|null, unit, as_of: string|null, url, publisher, excerpt, iso3: [str], prior_keys: [str], topic}]}`.
- `run_role(role, user, schema, ev, budget, audit, server_tools=None, fetched=None)` passes the two new arguments to `llm.agent`.
- `researcher(run, budget, audit) -> Setup`:
  - The user message is `scenario_brief(run)` plus the open prior keys and texts, the policy menu labels and the behavior dimensions.
  - It calls `run_role` with the server tools and a `fetched` dict, then runs `make_finding` per item (capped at 20). `prior_keys` not among `run.priors` are dropped.
  - It writes `run.agent_state['dossier'] = [f.model_dump() for f in findings]` directly (it runs alone, before the other roles) and returns `(step, None)`.
  - Summary: `'{n} facts: {g} official, {p} peer-reviewed, {o} other.'`
- `dossier(run) -> list[Finding]` = `[Finding(**f) for f in run.agent_state.get('dossier', [])]`.
- `calibrator`, `actors`, `replan`, `crowds`, `scale_assessor` and `critic` build `Evidence(..., findings=dossier(run))`. The setup roles add `'research': [{id, claim, tier}]` to their user JSON when the dossier is non-empty.
- **Tier upgrade** in `calibrator`: if an accepted value equals, within `1e-9` relative, the `value` of a cited finding with `verified` true and tier G or P, set `Assumption(tier=that tier)`. Otherwise leave it as is (the validator gives `guess`).

- [ ] **Step 1:** Write the failing tests (Router script keyed by a phrase from the researcher prompt):
  - `test_researcher_findings_feed_calibrator`: the researcher returns one finding with its URL fetched. The calibrator cites `f:…` for `r0` with a value equal to the finding's. The assumption has `tier == 'peer_reviewed'` (thelancet.com).
  - `test_tier_upgrade_needs_exact_verified_match`: a value 1% off gives `tier == 'guess'`.
  - `test_researcher_unknown_prior_keys_dropped`.
- [ ] **Step 2:** Run. Expected: FAIL. Then implement, and run again. Expected: PASS.

### Task 5: Setup sequencing, storage and budget

**Files:** modify `worldsim/api.py` (`setup_events`, `create`), `worldsim/llm.py` (Budget defaults `max_usd=1.50`, `max_calls=100`) and `README.md` (cap text); test in `tests/test_agents.py`.

**Interfaces:**
- In `setup_events`, before submitting the other roles, when `'dossier'` is not in `run.agent_state`:
  - Submit `agents.run_setup('researcher', run, run.budget)`. Yield the running event, wait up to `RESEARCH_CAP_S`, and yield the done or failed step.
  - On a timeout, store `dossier = []`.
  - Then run the existing parallel roles, which read the dossier through `dossier(run)`. Save it with `save_config` alongside the steps.
- Branches inherit the dossier: in `api.create`, copy the parent run file's `agents.dossier` into the branch's agent state.

- [ ] **Step 1:** Write the failing tests:
  - `test_researcher_failure_leaves_run_unchanged`: the researcher is refused, and the run's priors and spec equal those of a run without the researcher.
  - `test_replay_makes_no_research_calls`: after one streamed setup, a new `Run` from the same run file streams with 0 API calls and the same dossier.
  - `test_budget_default_is_1_50`.
- [ ] **Step 2:** Run. Expected: FAIL. Then implement, and run again. Expected: PASS.

### Task 6: Report Research section, contract, web display

**Files:**
- Modify `worldsim/report.py` (`build_report` gets `'research': dossier dicts`; `to_markdown` gets a "Research" section: claim, value and unit, publisher, tier, as_of, url).
- Modify `apps/web/src/lib/sim/types.ts` (`Finding`, `AppliesTo`, and `Report.research?: Finding[]`) and `tests/test_contract.py` (add `Finding` and `AppliesTo` to the compared names).
- Modify `apps/web/src/components/report/ReportView.tsx` (a Research section with a tier label; unverified items get the dashed style used for unverified assumption chips).
- Modify `apps/web/src/components/DataDrawer.tsx` (a "Research" list from the report).

- [ ] **Step 1:** Write the failing tests:
  - `test_report_lists_research` (Python): the Markdown contains the finding's publisher and url.
  - The contract test is parametrised with `Finding`.
- [ ] **Step 2:** Implement. Run `pytest -q` in `services/sim`, and `npm run lint && npm test && npm run build` in `apps/web`. Expected: all pass, with golden runs unchanged.
- [ ] **Step 3:** Update `docs/ARCHITECTURE.md` with an M7 section: researcher role, findings, budget.

### Task 7: Live check (needs Jason's OK, spends credit)
- [ ] Run three scenarios with `WORLDSIM_LLM=on`: Istanbul quake, H5N1 in Vietnam, US tariffs. Record cost, seconds, findings by tier and the verified share. Each run must be under $1.50.
- [ ] In the browser preview, check the Research section in the report, the drawer list, and the agent roster summary.
