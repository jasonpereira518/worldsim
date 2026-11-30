# WorldSim research engine: design and build plan

## Context

WorldSim's numbers come from World Bank data, a few official registries and model priors. Its agents (intake, calibrator, actors, crowds, scale assessor, critic) reason over six read-only lookups in `services/sim/worldsim/evidence.py`. The data audit (`docs/DATA-AUDIT.md`) found 47 of 62 model priors are guesses. The 19 past events in `worldsim/analogs.py` are hand-written. Nothing in a run knows what is happening in the world now, and simulated today is pinned at 2026-10-20.

Jason wants one research engine that informs every part of a run and closes four gaps:
1. Runs don't know today (ongoing conflicts, outbreaks, policies, prices).
2. Too many guessed parameter values.
3. Agents work from thin evidence.
4. New kinds of events (floods, cyclones, conflict, elections, finance) have no research behind them.

**Decided with Jason (2026-11-28):**
- **Trust gate.** Per-run research reaches its own run automatically: graded, frozen, and agents still choose only inside code-defined ranges. Changes to shared defaults (parameter values, the event library) reach runs only as a diff Jason reviews.
- **Simulated today follows the snapshot date.** Golden runs and backtests keep their own fixed date.
- **Per-run budget** goes from $1.00 to $1.50, and research gets the extra $0.50.
- **Approach A.** Extend the sim service and the data pipeline. No separate service, no Managed Agents.
- **Daily jobs** run as one command, scheduled by local cron or launchd, until hosting is decided.

**Calls Claude made (marked "my call" below; check these):**
- The tier upgrade for exact matches with a verified finding.
- Unverified findings stay citable, but their numbers don't count as checked.
- Grading by who published something, not which site hosts it.
- Reviewed library entries may move ranges beyond the code's.
- A library change bumps `ENGINE_VERSION`.
- A run whose snapshot is gone replays on LATEST and says so.
- Snapshots are hardlinked and all kept.
- A $2 cap per brief run.
- Each dataset is wired in through its own PR; WUP city populations are a follow-on.

## Design

### Goals
- **Per-run dossier.** Before setup, a researcher agent gathers facts specific to the scenario. Every later role can cite them: calibrator, actors, crowds, scale assessor, critic and report.
- **World-now brief per snapshot.** Current conditions per country, built from official feeds plus graded web research, so intake and setup agents know what is happening now.
- **Reviewed standing library.** Sourced values for guessed priors, plus an event library that replaces the hand-written analogs. Both are produced by research and accepted by review.
- **Simulated today equals the snapshot date.** A run replays on its own snapshot.

### Non-goals
- Hazard models for floods, cyclones, conflict or elections. These are follow-on projects; research supplies their analogs and inputs.
- Research during a run's step loop.
- A vector database or Postgres. Search is keyword scoring for now.
- A review UI. Review happens through git diffs and PRs.
- Licensed data (ACLED, EM-DAT, market prices).

### Anti-goals (a failure even if it works)
- A number written by an LLM reaches the engine without a code check.
- Research breaks exact replay.
- An unverified source is shown as verified.
- Money is spent without a cap. With `WORLDSIM_LLM` off, behavior and golden runs must stay exactly as they are today.

### Approaches considered
- **A: extend the sim service and the pipeline (chosen).** Reuses `llm.agent`, `Budget`, the disk cache, the audit log, the `Evidence` citation gate, snapshots and the test setup with fake clients.
- **B: a separate research service.** A second service in the path of every run, duplicated LLM and budget code, and harder replays.
- **C: Managed Agents.** Hosted loop and schedules, but in beta, billed for session time, and it duplicates a loop the project already owns. Worth revisiting only if library building needs large fan-out.

### The one rule that keeps replay safe
Research never feeds engine numbers directly. It reaches a run in two ways only:
- **Through agent decisions**, which are already frozen into `ScenarioSpec`, so a replay makes no calls.
- **Through reviewed files and data**, versioned by git or by snapshot.

So the dossier and the brief can change freely without affecting replays. The dossier is still stored in the run file, for the report and the audit trail.

### Core: `services/sim/worldsim/research.py`
- **`Finding` model** (Pydantic, in `models.py`, mirrored in `types.ts`):
  - Fields: `id` (`f:` plus a short hash of url, excerpt and value), `claim`, `value: float|None`, `unit`, `as_of`, `url`, `publisher`, `excerpt` (verbatim, at most 300 characters), `retrieved`, `tier: 'government'|'peer_reviewed'|'other'`, `verified: bool`, `applies_to {iso3[], prior_keys[], topic}`, `method: 'feed'|'web'`.
- **Grading in code, never by the model.**
  - `grade(url)` maps the domain to a tier using one checked-in list, `worldsim/library/sources.json`.
  - Government: `.gov`, `.gov.<cc>`, `.go.jp`, `.gouv.fr`, `who.int`, `un.org` family, `worldbank.org`, `imf.org`, `oecd.org`, `europa.eu`, national statistics offices, central banks.
  - Peer-reviewed: the major journal and publisher hosts.
  - Everything else is `other`, which counts as a guess under the audit rule.
  - **Graded by who published it, not by which site hosts it (my call).**
    - Grading uses the final URL after redirects, so a `doi.org` link takes the tier of the page it lands on.
    - Preprint and repository hosts are always `other`: arXiv, medRxiv, bioRxiv, SSRN, Zenodo, ResearchGate.
    - Sites that republish other organisations' work are graded by the original author. For a ReliefWeb report, that's the `source` organisation in its API record; a web page on such a site is `other`. The list of these republishing hosts lives in `sources.json`.
- **Verification.**
  - `verify(finding, page_text)` normalizes whitespace and case, then requires the excerpt to occur in the fetched page text.
  - It also requires the value to occur in the excerpt and every other number in the claim to occur on the fetched page, using `voices.numbers_ok` (changed 2026-11-29 with Jason after the live check: the excerpt-only rule rejected true context such as an event's year).
  - A finding that fails verification is kept with `verified=False` and tier `other`.
  - A finding is only ever shown as G or P when it is verified and its domain grades G or P.
- **The researcher runs on `llm.agent`.** Extend `llm.agent` (`worldsim/llm.py`) with:
  - Server tools passed through without an `fn`: `web_search_20260209` and `web_fetch_20260209`, each with `max_uses`.
  - `pause_turn` handling: keep looping.
  - Capture of `web_fetch_tool_result` documents for verification.
  - Server-tool usage in `cost()`: the per-search fee, checked against the pricing page at build time.
  - The cache entry stores the verified findings, so a cache hit makes no web calls.
- **Unverified findings stay citable, but their numbers never count as checked (my call).**
  - Every finding is registered in `Evidence.seen`, so agents can cite any of them.
  - Only verified findings add their numbers to `Evidence.text()`, which is the allowed-numbers list `clean_text` and `numbers_ok` check prose against. A number the researcher made up therefore can't slip into prose with a citation attached.
  - Unverified items say "unverified" in their `source` text.
- **New lookups in `evidence.py`.** All of them return the same item shape, and the finding id is the citation id, so `Evidence.ok()` works unchanged.
  - `search_findings(query, iso3?)` searches the dossier, the brief and the library.
  - `get_now(iso3)` returns brief items for one country.
  - `search_analogs` keeps its signature and is backed by the event library.
- **Security.** Web pages are untrusted.
  - The researcher has read-only tools only. Its output is checked against a schema and capped in length.
  - Downstream agents get findings as data, and they stay bounded by schemas and code-defined ranges.

### Use 1: per-run dossier
- **`researcher` role** in `agents.ROLES`:
  - Model `MID_MODEL`, effort medium, a $0.50 child budget.
  - Tools: existing lookups plus web search and web fetch.
  - Prompt file `prompts/agent_researcher.md`.
  - Output: up to about 20 findings, aimed at the module's priors, policy menu, behavior dimensions and the origin country.
- **Sequence in `api.setup_events`:** the researcher runs first, under its own time cap `RESEARCH_CAP_S` (90 s). Then the existing parallel roles run.
  - Each later role's `Evidence` is seeded with the dossier, and its user message lists the dossier as ids plus claims.
  - The scale assessor and the critic get the dossier too.
  - If the researcher fails or runs out of time, everything continues exactly as today.
- **Budget:** `WORLDSIM_LLM_MAX_USD` defaults to 1.50, and `max_calls` rises to fit the researcher's turns.
- **Stored** in the run file as `agents.dossier`. A replay never calls the researcher again, and branches inherit the dossier.
- **Tier upgrade (my call):** when a calibrator value exactly equals a cited finding that is verified and graded G or P, the assumption takes that finding's tier instead of `guess`. Every other agent-set value stays "AI · unverified".
- **Visible in the product:**
  - The agent roster shows a summary such as "14 facts: 6 official, 2 peer-reviewed, 6 other".
  - The report gets a Research section (JSON and Markdown) listing each finding with its claim, value, publisher, tier, date and link.
  - The data drawer lists the findings.

### Use 2: today, and the world-now brief
- **Today from the snapshot.**
  - `worldsim.T0` becomes `t0()`: the date of the loaded snapshot, falling back to `2026-10-20` when none exists. Callers: `parse.py`, `agents.run_role`, `api.health`, `modules/launch.py`.
  - The web app reads today from `/api/health` instead of the constant in `apps/web/src/lib/sim/parse.ts`, `TopBar.tsx` and `ChatPanel.tsx`. The mock engine keeps its constant.
- **Replay on the run's own snapshot.** This gap exists today and matters once snapshots change daily: `engine.prepare` uses `load_world(SNAPSHOTS / config.data_snapshot)` when that snapshot differs from the latest one.
  - If the run's snapshot was deleted, the run replays on LATEST and the run says so where you can see it ("replayed on snapshot X; the original Y is gone"). It never does this silently (my call).
- **Version bump for library changes (my call).** A reviewed change to `library/priors.json` or `library/events.jsonl` bumps `ENGINE_VERSION` in the same PR, the same rule that already applies to code changes.
- **The sim notices new snapshots without a restart.** `world()` re-checks LATEST, the way the web store's DuckDB views already re-point.
- **Daily snapshot without refetching everything.**
  - `python -m pipeline run --refresh <job ids>` reruns only those jobs and hardlinks the other tables from LATEST into a new snapshot dated today.
  - Because unchanged tables are hardlinked, a daily snapshot costs only the size of its feed tables (KB, not about 13 MB), so every snapshot can be kept.
  - New feed jobs: ReliefWeb (UN OCHA) disasters and crises, and GDACS (EU JRC) alerts.
  - WHO Disease Outbreak News and USGS move from `feeds.py` into an `events_now` snapshot table that carries provenance. `feeds.py` stays as the live UI feed.
- **Daily job (decided):** one command, `python -m worldsim.research daily`, runs the refresh and then the brief. Jason schedules it with cron or launchd on his Mac, and the docs give the exact line. It moves to CI or a server once hosting is decided.
- **Brief builder:** `python -m worldsim.research brief`, run by the daily job after the refresh.
  - It reads `events_now`, picks hotspot countries plus a few global topics (policy rates, key commodity prices, active conflicts), and researches them with the core.
  - It writes `data/research/<snapshot_id>/brief.jsonl`, which is gitignored like snapshots.
  - Default cap is $2 per brief run, set by `WORLDSIM_BRIEF_MAX_USD` (my call).
- **Consumers:**
  - Intake gets `get_now`. A scenario that collides with a current event gets that context.
  - Setup roles get `get_now` and `search_findings`.

### Use 3: the reviewed standing library
- **Checked-in files**, versioned with the engine:
  - `services/sim/worldsim/library/priors.json`: per prior key, the value, low, high, tier, citation, url, excerpt and retrieval date.
  - `services/sim/worldsim/library/events.jsonl`: event records with the same fields as `ANALOGS`, plus url and tier.
- **Loaders.**
  - `analogs.py` loads `events.jsonl`; the current 19 analogs are migrated into it unchanged.
  - `SOURCE_TIERS` in `models.py` is derived from `priors.json` plus today's dict.
  - Each module's `priors()` applies `priors.json` entries by key: they replace the center, range, source and tier.
  - **A reviewed entry may move the range beyond the code's (my call).** Most code ranges are guesses themselves, and Jason reviews every entry. So the library command edits only `priors.json`, never `modules/*.py`. Agents still can't widen anything.
- **Researching the library.** `python -m worldsim.research library --priors <keys>|--guesses` and `--events <event type>`:
  - The run is restricted to G and P sources: `allowed_domains` comes from `sources.json`.
  - It writes proposed edits to `priors.json`, `events.jsonl` and the affected `DATA-AUDIT.md` rows on a new git branch. Jason reviews it as a PR.
  - Accepting a proposal means regenerating golden runs and rerunning backtests and the scale evaluation, as the 2026-11-24 swaps did.
- **Datasets the audit names**, built as ordinary pipeline jobs because they need no model, in order of impact.
  - **Each one is ingested and wired into the parameter it replaces, in one reviewed PR (my call).** That includes the refit, new golden runs, backtests and the scale evaluation.
  - The exception is UN World Urbanization Prospects city populations. They change persona placement and the web app's `places.json`, so they're a separate follow-on project.
  - The datasets, in order:
  - WDI `ST.INT.ARVL` arrivals for `travel_rate` (one indicator added to the existing job).
  - OxCGRT for policy timing.
  - UN World Urbanization Prospects city populations.
  - UN Comtrade for `product_share` (needs a free API key).
  - OECD TiVA for `multiplier`.

### Jason sets up (accounts and keys; Claude can't create these)
- A ReliefWeb API `appname`, which needs approval in advance; ask early.
- A free UN Comtrade API key (Phase 3).
- Web search turned on for the Anthropic organisation, in Console privacy settings.
- An Anthropic credential the daily job can use unattended.

All four are read from environment variables and documented in the README.

### Left to the builder
- Exact domain lists, prompt wording, finding caps, CLI flags, and the scheduling mechanism.
- How text is extracted from a fetched PDF. If the fetched result has no readable text, the finding stays unverified.
- Which feed APIs to wire first, and keyword-scoring details.

## Build plan (phases in dependency order)

**Phase 0: API spike** (one live call, a few cents; ask Jason first because it spends credit). Confirm three things in one request on Sonnet 5.5:
- `web_search_20260209` and `web_fetch_20260209` work together with `output_config.format` JSON schema, strict client tools and `tool_choice: auto`.
- The shape of `web_fetch_tool_result` and where its text is.
- Where search usage appears in `usage`.

If structured output can't be combined with server tools, the final answer comes through a strict `submit_findings` client tool instead.

**Phase 1: core and per-run dossier**
- `research.py` (Finding, grade, verify), `library/sources.json`.
- Server-tool support in `llm.agent` and `cost()`.
- Researcher role and prompt.
- `search_findings` in `Evidence`, with seeding from the dossier.
- Sequencing in `api.setup_events`, and the budget default of $1.50.
- Run-file storage, the tier upgrade rule, the report Research section, and the data drawer list.
- Contract updates in `types.ts` and `models.py`.

**Phase 2: today**
- `t0()` from the snapshot.
- Replay on the run's own snapshot, with the visible fallback when it's gone.
- `world()` re-checks LATEST.
- `pipeline run --refresh` with hardlinked tables; ReliefWeb, GDACS and `events_now` jobs with `schema.sql` entries and contract tests.
- Web app reads today from health.

These pieces don't depend on Phase 1. After that:
- The brief builder, `get_now`, and the `daily` command with its documented cron line, which need Phase 1.

**Phase 3: standing library**
- Loaders for `priors.json` and `events.jsonl` (migrating the analogs) and the derived `SOURCE_TIERS`. These don't depend on Phase 1.
- Then the `library` research CLI that writes PR branches (needs Phase 1).
- The first pass over the 47 guesses.
- Dataset jobs in the order above.

**Follow-on projects** (separate, after this): flood, cyclone and conflict modules built on the event library and the brief.

## Critical files
- Sim: `services/sim/worldsim/{llm.py, agents.py, evidence.py, api.py, engine.py, models.py, analogs.py, parse.py, report.py, __init__.py, world.py}`, `modules/*.py` (`priors()`), and new `research.py`, `library/`, `prompts/agent_researcher.md`.
- Pipeline: `data/pipeline/{__main__.py, schema.sql, store.py}`, and new `jobs/feeds.py` (ReliefWeb, GDACS, WHO DON, USGS).
- Web: `apps/web/src/lib/sim/types.ts`, `parse.ts`, `components/{TopBar,ChatPanel,DataDrawer}.tsx`, `components/report/ReportView.tsx`.
- Docs: `docs/ARCHITECTURE.md` (a new M7 section), `docs/DATA-AUDIT.md`, and this design committed as `docs/superpowers/specs/2026-11-28-research-engine-design.md`.

## Reuse, don't rebuild
- `llm.agent`, `llm.Budget.child`, the disk cache, `agents.run_role`, `agents.clean_text`, `agents.write_audit`.
- `Evidence._add`, `.ok()` and `.text()`.
- `voices.numbers_ok`.
- `world.load_world(snapshot_dir)`.
- Pipeline `Fetcher` (cache plus stale status), `store.build_snapshot`.
- The `Router` fake client in `tests/test_agents.py`.

## Verification
- **Unit tests with fakes, no network:**
  - `grade()` over a domain table.
  - `verify()`: an excerpt missing from the page and a number missing from the excerpt both fail, and a pass is marked verified.
  - The `llm.agent` loop with a scripted `pause_turn` and server-tool result blocks.
  - The researcher feeds the calibrator, and a cited finding id passes `Evidence.ok()`.
  - The tier upgrade applies only on an exact value match with a verified G or P finding.
  - Failure or timeout of the researcher leaves the run identical to a run without it.
- **Replay:** a run with a dossier replays with zero API calls on its own snapshot after LATEST moves.
- **Unchanged with the LLM off:** `pytest -q` in `services/sim` passes, golden runs are unchanged, and the contract test passes.
- **Pipeline:** `pytest pipeline/tests -q`; `--refresh` creates a dated snapshot with copied tables and new feed tables.
- **Live (with Jason's OK, spends credit):** three scenarios (Istanbul quake, H5N1 in Vietnam, US tariffs). Record cost, time, finding counts by tier and the verified share, and check each run stays under $1.50.
- **Web:** `npm run lint && npm test && npm run build`. In the preview, check the Research section in the report, the findings in the data drawer, and the top bar showing the snapshot date.
