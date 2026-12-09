# WorldSim: plan to make every layer technically advanced and realistic (M7–M11)

## Context

WorldSim turns a typed event into an ensemble over ~7,300 population segments, animated on a monochrome map with a report. M0–M6 are on `main` (b25e82b, `ENGINE_VERSION` worldsim-0.2).

Three branches are unmerged:
- **Research engine phase 1:** `claude/research-engine-architecture-cabbf3`, commit 2da4419.
- **Scoped runs plus USGS PAGER country curves:** `claude/country-region-effects-plan-d189e9`, now at merge commit 9d63146 with main merged in.
- **PR #1, daily `--refresh` snapshots and `events_now` feeds:** `claude/compassionate-golick-17cadb`, commit a7a5787.

Two earlier plans cover the research engine (`typed-crescent`, phases 0–3) and scoped runs (`cozy-hare`). This plan places both and covers everything else.

Decided with Jason (2026-11-30):
- **Priorities:** all four. Calibrated accuracy, more event types, cascading effects, richer presentation.
- **Run budget:** minutes per run on a background worker is fine. Heavy physics is still precomputed offline.
- **LLM spend:** the ~$1.50 per-run cap stays. Deeper research goes to shared daily and library jobs.
- **Data:** open data plus free sources that need a key. No paid data. Non-commercial (NC) and share-alike (SA) sources are kept apart from outputs that can be redistributed.

How this plan was made:
1. Nine read-only agents mapped the code and researched the state of the art.
2. Five agents planned the layers and one integrated them into this roadmap.
3. Two adversarial critics reviewed it: one for risk, one for realism.

All claims below were checked against the code.

## Diagnosis: what is wrong today

1. **Replay is broken.**
   - Runs always load the LATEST snapshot (`engine.py:31-33,65`; `api.py:74-80`). All 46 saved runs now replay on 2026-11-30 data.
   - Rebuilding a snapshot id deletes the old one (`store.py:57-60`).
   - `places.json` and the gazetteer live outside the snapshot, fetched from an unpinned `master`.
   - `ENGINE_VERSION` was never bumped after five model commits.
2. **Nothing measures accuracy.**
   - The only backtests are six earthquakes, fitted and tested on the same events, and they skip in CI.
   - `confidence()` is a heuristic.
   - 47 of 62 priors are guesses.
3. **Orders-of-magnitude errors.**
   - Every outbreak uses flu priors: SARS, Ebola and cholera each give about 3B infections.
   - The importation term scales with the destination's population (`epidemiology.py:214`).
   - "I buy a prada bag" reports 403M affected.
   - A Suez blockage returns NaN, and a US ban on Russian oil becomes a $0.33B tariff.
   - A $999 iPhone sells about 1M units.
4. **Understanding is a first-match regex** (`parse.py:188`).
   - "Computer virus" routes to the epidemic model, and the Fed rate cut goes to generic.
   - User numbers are silently dropped (Mw 7.8, "from 10% to 50%").
   - Modules re-parse the prompt themselves, and institutions are hard-coded per module.
5. **One module per run.** No cascades (quake → tsunami → ports → supply chain).
6. **Space is coarse.** 77% of people sit on one point per country; Rest of India alone is 1.225B. Networks (air, trade) are gravity guesses, not data.
7. **Ensemble statistics overstate what they show.**
   - Pinning a prior skips its draw, which breaks branch pairing (`base.py:42-46`).
   - The map, geography, compare and chat all show one member chosen on its final value.
   - Sensitivity is one-at-a-time on one seed, and the causal graphs are hand-drawn.
   - Days and steps are mixed (`iv.day == t`).
8. **Everything runs in the request path.** The serial 24-member loop recomputes every time a run is opened, and intake blocks `POST /runs` for 5–13 s.

## Invariants (kept, and tightened)

- **Replay key:** `(seed, spec, overrides, snapshot, engine_version, ensemble_size)`.
  - Git is tagged at every `ENGINE_VERSION`.
  - A run whose engine version or snapshot differs is served from its stored outputs. If none exist, it is recomputed under a visible banner ("recomputed with engine X / snapshot Y").
  - Old specs are upgraded on load: `Intervention.day` goes from steps to days.
- **Branches inherit** the parent's snapshot and engine version.
- **Provenance and tier on every value.**
  - `license_class` propagates as the most restrictive class of a row's inputs.
  - NC and by_terms rows never reach LLM evidence, analogs, exports or the client.
- **Agents choose inside code-defined ranges and never state outcomes.**
  - The LLM is off by default, and every path has a deterministic version.
  - The official track record comes from the LLM-off path.
  - Every user premise is used or explicitly questioned, never dropped.
- **Version gate:** every number-changing PR bumps the patch version and regenerates goldens.
  - Each new module or trigger code adds a golden case.
  - It also adds one coupled case and one scoped case.
- **Ponytail rules:**
  - Copy equations from papers instead of importing GPL/AGPL code (OpenQuake, CLIMADA, BoARIO, AgentTorch).
  - At runtime the sim stays numpy + duckdb; heavy GIS work runs offline in `data/gis/`.
  - Each step leaves one runnable check.

## Foundations (contracts every layer builds on)

### F1. Replay-safe, licensed snapshots
- **Loading:** `world_for(snapshot_id)` (`lru_cache(4)`) is used by `prepare`, `get_run`, branches and `population_for`.
- **Pinning:** `RunConfig.data_snapshot_sha` records the snapshot, mirrored in `types.ts`.
- **Immutable snapshots:**
  - A rebuild gets a new id, `<id>.2`, and files are made read-only (`chmod a-w`) after publish.
  - The manifest holds a sha256 per file, a `content_sha256`, and the raw inputs as `[url, sha256]` pairs.
  - Raw payloads are archived at `data/raw/<sha>.json.gz` (gitignored), and `pipeline verify <id>` re-hashes them.
- **Licensing:**
  - `license_class` is recorded per table in the catalog, and per row only in mixed tables.
  - SA and NC tables live in `<id>/private/`, which `--refresh` carries forward.
  - Each run records `private_tables_used`.
- **Retention:** a snapshot or raw blob referenced by any run or eval is kept, and `pipeline gc` removes the rest.
- **Observations vs parameters:** observations of the world live in the snapshot. Model parameters (PAGER θ/β, pathogens, contact matrices, priors, mechanisms) live in checked-in `worldsim/library/*.json`, each entry with source, tier and retrieval date.

### F2. Deterministic engine on a background worker
- **Sampling:**
  - `Prior.sample` always draws exactly once, as `quantile(rng.random())`.
  - A Latin hypercube design gives each prior its own random stream, `[seed, fnv1a(key), 5]`.
  - quick_look, counterfactuals and branches index into the stored N-member design, so any subset is a stable prefix.
- **One member loop:** `engine.simulate_members(run, idx)` runs on a spawn `ProcessPool`, with BLAS threads pinned to 1 per worker. The detail rerun also happens in a worker.
- **Day clock:** `ctx.step_of(day)`; `Intervention.day` always means days.
- **Jobs:**
  - `POST /runs` returns at once.
  - A job registry keyed by run_id (separate from the 12-entry run cache) runs the stages in order: understand → setup → ensemble → analysis → frames → finish.
  - Outputs are written atomically to `runs/<id>.out.npz` and `runs/<id>.frames.jsonl.gz`.
  - Reopening a run makes 0 simulate calls.
- **Memory:** store quantiles, not per-member layers.
  - The worker reduces its output to float32 weekly per-country quantiles (p5/p25/p50/p75/p95 plus exceedance), scalar outcomes per member, and the full layers of the representative member only.
  - The API memory-maps the `.npz`.
  - Peak RSS stays ≤ 2 GB with 12 runs of N=200 open.
- **Ensemble size:** N=200 by default on the worker; tests stay at 8.

### F3. Accuracy harness
- **Corpus:** `evals/backtests.jsonl`, chosen by hazard, not by outcome. Each row holds the observed outcome, source, `license_class` and a frozen split. NC rows go in a gitignored `backtests_nc.jsonl`.
  - **Quakes:** every ComCat M≥6 shallow event onshore or near-shore. Deaths come from the NOAA NCEI Significant Earthquake Database (public domain), with 0 where NOAA has no record.
  - **Outbreaks:** include ones that fizzled, not only famous ones.
  - **Losses:** deflated to constant USD.
- **Splits:**
  - Train is everything up to 2016, and validation is a random slice of train.
  - Test is the events after 2017-01-10. That is the PAGER-vintage cut: PAGER's published curves already saw earlier events.
  - The validation split gates CI. The test split runs only at milestone exits, and `evals/looks.json` counts every look at it.
- **Historical exposure:** `load_world(path, year_max)` scales population by the WPP ratio for that year and uses WDI GDP from 1960, so a 1999 quake hits 1999's world.
- **Scoring:** `worldsim/score.py` computes:
  - Ensemble CRPS on log10(1+x).
  - 50% and 90% coverage, and the PIT.
  - CRPSS against a reference-class climatology: the empirical distribution of the outcome over train events of the same hazard and magnitude bin.
  - For quakes, PAGER's published alert bins as an outside benchmark.
- **Discrepancy prior:** each headline outcome gets a `disc_<outcome>` multiplicative prior (log-normal). Its σ is fitted on train so the coverage is honest. It is applied after the physics and listed in the drivers as "model error".
- **CI:**
  - `evals/scores.json` records the engine version and snapshot sha; CI fails if its version ≠ `ENGINE_VERSION`.
  - `confidence()` reads `scores.json`.
- **Understanding eval:** `evals/parse_gold.jsonl` holds ~200 prompts, with floors that ratchet up as accuracy improves.
- **Wording:** outputs say "k of N runs" until a module's test-split 90% coverage lies in [0.8, 0.95]. Only then do IPCC likelihood words appear, and only for that module.

### F4. Typed scenario IR
- **Types:**
  - `Site{role, kind point|area|line, iso3[], lat/lon, admin1, company, offshore}`, resolved by code only.
  - `Trigger{code, module, sites, onset_day, phases}`.
  - `Edge{id, src, dst, fields}`.
  - `clarify{slot, question, options}`.
- **Compatibility:** `legacy(spec)` derives `module`, `origin` and `event_type`, so goldens and the web app don't move.
- **Trigger codes:** `library/codes.json` holds native `ws:*` codes, with an optional `hips` column for the UNDRR code where one exists. It replaces `RULES` and `MODULE_FOR`.
- **Numbers** exist only as unit-checked Assumptions keyed to prior keys. A grep test asserts no module reads `spec.prompt`.

### F5. Coupled state on a day clock
- **`base.FIELDS`:** capital_loss_usd, displaced, labor_supply_drop, consumption_drop, port_capacity, import_price_change and commodity_price_change. Each is a daily array keyed by a global ISO3 index, so scoped modules map onto it.
- **Module contract:** modules declare `reads` and `writes`. `Trajectory.c_layers` (T+1, C) is computed in both detail modes and feeds both the bus and the map.
- **Coupler:** `Coupled(Module)` runs triggers in edge order. The primary module keeps `[seed,i,1]`; consumer modules get `[seed,i,4,k]` and namespaced priors.
- Lock-step feedback waits until a real feedback loop needs it.

## Landing the three branches (start of M7, one serial session) — done 2026-12-09

Landed by merge on `claude/project-improvement-plan-84dd6c` (no branch rewritten): PR #1, cabbf3, then d189e9 with its duplicate research model removed. Snapshot `2026-12-09.2` holds every table, including `events_now` and `admin1_population`.

1. **PR #1 (compassionate-golick).**
   - Rebase onto main, add `un.CITIES → ['city_populations']` to JOBS, and keep main's `decode(r.read())`.
   - Fix the duplicate source ids in the 2026-11-30 `catalog.parquet` and the failing `store.test.ts` staleness test.
   - Check: `pytest data/pipeline/tests` passes, and `--refresh` hardlinks tables.
2. **cabbf3 (research phase 1).**
   - Rebase, and take main's θ and DATA-AUDIT text. This adds `pypdf` (BSD).
   - Its `Finding` model wins: hash ids, code-graded tier, verified flag, `applies_to`.
   - The Phase-0 API spike costs a few cents and needs Jason's OK. It gates only the live web path.
3. **d189e9 (scoped runs + PAGER).**
   - Merge, don't rebase: 9d63146 holds real conflict resolutions and the PAGER refit on UN cities.
   - Delete its duplicate research model (`ResearchFinding`, `llm.research`, the `research` role, `spec.research`). The cabbf3 researcher receives `spec.scope` instead.
   - Remove the duplicated sentence left in ARCHITECTURE.md and DATA-AUDIT.md.
   - Check: both test suites pass, `types.ts` has one finding type, and only the quake golden changes.
   - Note: its `PAGER_SHIFT` fit used events that now fall in the test split, so it is refit on train in M7.

## Milestones

Each milestone has data, understanding, simulation and presentation items. Parallel lanes own disjoint files. One contract PR per milestone (models.py and types.ts) merges before the lanes fork.

### M7: Trustworthy runs (foundation)

**Data:**
- Branch landing.
- F1 in full.
- `jobs/unwpp.py`: WPP 2024 population by age and sex, 1950–2100 (CC BY 3.0 IGO). It supplies Taiwan and the backtest years.
- WDI GDP back to 1960, and a US CPI deflator for constant USD.

**Understanding:**
- The LLM cache key includes the snapshot id.
- `NUMBER_WORDS` gets the singular forms.
- Analogs match whole words.
- `runClient` sends `answers[slot]`.
- Intake charges the run budget.
- `Budget.allow` reserves a worst-case cost per call and settles it in `record()`, so concurrent roles can't overshoot the cap.
- The cap table is rebuilt from `agents.ROLES`, including replan and reporter.
- `parse_gold.jsonl` with a rules-only baseline.
- Research Phase 2: `t0()` comes from the snapshot, and the web app reads today's date from `/api/health`.

**Simulation:**
- F2 in full: the pairing fix, then LHS, the day clock and `simulate_members`. Epidemiology's G becomes a sparse per-country matrix instead of a dense L×L one.
- Importation fix: `lam_import = (inf_c·(1−drop)) @ travel`, seeded at the named origin.
- F3 harness in full:
  - The hazard-chosen corpus, the vintage split, historical exposure, the CRPSS reference and the discrepancy priors.
  - `PAGER_SHIFT` refit on train only.

**Presentation:**
- Remove stale copy: hard-coded 2026-10-20, the "M0 mock engine" text, hash-noise trait meters.
- Stop rebuilding GeoJSON every frame and drop the O(T²) store copies.
- Accessibility quick wins: timeline ticks as buttons, tab roles, `<dialog>` compare, a motion toggle.
- Render data that is already streamed: per-metric sparklines, policy ticks, flow kinds.

**Exit criteria:**
- **Replay:**
  - `test_replay`: a fixture run on snapshot A is unchanged after LATEST moves to B.
  - Branches pin the parent's snapshot.
  - `pipeline verify` passes.
- **Determinism:**
  - `test_design`: pinning a prior moves no other draw.
  - Parallel runs equal serial runs on macOS and in Docker.
  - Reopening a run makes 0 simulate calls.
- **Budget:** a test fires concurrent fake calls and the budget never overshoots.
- **Accuracy:** the harness runs, and the splits are frozen. Baseline CRPS, CRPSS and coverage on validation are recorded as baselines, not thresholds.
- **Speed:** an N=200 outbreak run takes ≤ 2 min on 8 processes.
- **Version:** worldsim-0.3.

**Lanes:** A pipeline · B engine/api/world · C evals · D web.

### M8: Understood prompts, realistic outbreaks and launches, cyclones, an honest map

Research Phase 3 loaders land here (`library/priors.json`, `events.jsonl`).

**Data:**
- OxCGRT → `policy_timeline` (CC BY 4.0).
- `air_seats` from OurAirports (public domain) plus WDI `IS.AIR.PSGR` and `ST.INT.ARVL`. AeroSCOPE is not used: it is GPL and its inputs are academic-only.
- CEPII BACI at HS4 → `trade_flows`, loaded straight from Parquet (Etalab 2.0; verify the license).
- `country_codes` crosswalk with one stated policy for PSE, XKX, Somaliland and TWN.
- `places` and `gazetteer` move into the snapshot, pinned to Natural Earth v5.1.2.
- FX rates from WDI `PA.NUS.FCRF`.
- IBTrACS → `tc_tracks` (cyclones run on current country/city exposure until the M9 grid lands).

**Understanding:**
- The F4 contract with `legacy()` (no behavior change), then `codes.json`.
- `premises()`: no silent drops; USGS depth classes, units, currencies, dates relative to `t0()`.
- `find_places`: sites with roles, the first-mentioned origin, company HQ, offshore sites, and areas through `resolve_scope`.
- `parse_branch`: country-scoped interventions and "what if X instead". A branch that changes nothing is refused.
- Citation relevance: a cited item must share a country, a prior key or an analog family with the IR.
- When a required slot (origin, magnitude, pathogen) is missing, ask one question instead of guessing.

**Simulation:**
- `c_layers` in all five modules.
- **Outcome definitions** follow the Sendai Framework indicators: deaths and missing (A-1), people affected (B-1) and direct economic loss (C-1). Each module says which ones it models.
- **Outbreaks:**
  - `library/pathogens.json`: about 12 cited pathogens. Each has route, R0, serial interval, age IFR, dispersion k, presymptomatic share, and onset-to-isolation and onset-to-death delays.
  - Each pathogen also has a default policy set (isolation, tracing, borders), so the LLM-off path is complete.
  - Controllability follows Fraser 2004 and Lloyd-Smith 2005. Isolation removes only post-symptom transmission. Take-off probability comes from dispersion k, so small seeds can fizzle.
  - Delays are Erlang-staged compartments, not exponential.
  - Prem 2021 setting contact matrices with a single β fitted to R0, not normalized per country.
  - Air seats replace the gravity guess, and OxCGRT fits the `pol_*` thresholds and lags.
- **Launches:**
  - The successor's demand is drawn from the installed base of the product it replaces, so a new iPhone starts from iPhone owners.
  - A generalized Bass model includes price.
- **Trade:**
  - BACI baseline.
  - Quantity bans with a leakage prior.
  - A stopgap chokepoint share, so there is no more NaN.
- **`modules/reference.py` replaces generic:**
  - Events with no physics module get an empirical reference-class outcome from `events.jsonl` analogs, scaled by exposure.
  - With no analog it says "not modeled" instead of inventing a number. Spillover runs only for finance, supply-chain and corporate events.
- **Cyclones:**
  - Holland 2008 wind field with forward-motion asymmetry.
  - Emanuel 2011 damage, with v_half refit on train.
  - A surge proxy on low coastal areas.
- **Constants:** magic constants become cited priors.
- **Statistics:**
  - The representative member is chosen by modified band depth on the key series.
  - Monte Carlo error on the bands; per-country p5/p50/p95 and exceedance.
  - PRCC sensitivity on the members.
  - Paired counterfactuals and branches. Frames before `branch_at` are copied from the parent only when every change is an intervention on or after that day.
  - A plausibility gate that flags outliers but does not block.

**Presentation:**
- Ensemble choropleth from all members:
  - Fixed class breaks, signed diverging grays, counts as circles, NaN unfilled.
  - Uncertainty is shown by hatch or dot density, a second channel, because grayscale lightness can't carry both value and uncertainty.
- Graded fan chart and one-dot-per-run dotplots.
- Paired compare with a difference map.
- A PAGER-style impact card: alert-bin histogram and exceedance curve, labeled "share of simulated runs".
- **Honesty panel:**
  - A track-record panel per module from `scores.json`.
  - A "not modeled" banner listing what this run leaves out.
  - A validity-horizon note ("beyond day N the model has no feedback from policy or markets").
- Voices are restricted to modeled state: the LLM picks a `line_id` from an enum, so there are no unmodeled anecdotes.
- An admin-1 layer for quakes.

**Exit criteria:**
- **Parse gold (rules only):**
  - Code accuracy ≥ 0.85.
  - Origin ≥ 0.9.
  - Premise recall ≥ 0.95, with zero silent drops.
  - Intervention F1 ≥ 0.8.
  - All 7 known misroutes fixed.
- **Outbreaks** (rules path, arrivals for the right year):
  - SARS, Ebola and H1N1 deaths within 3× of record.
  - H1N1 arrival-order Spearman ρ ≥ 0.6.
  - A 1-case seed of a k=0.1 pathogen fizzles in a plausible share of runs.
- **Trade:** a US ban on Russian oil gives $10–25B, and no outcome is NaN.
- **Reference module:** "prada bag" gives "not modeled" or p95 < 1,000 affected.
- **Launch:** a $999 iPhone gives ≥ 50M units in year 1.
- **Cyclones:** validation CRPSS > 0 against climatology.
- **Map:** an identical-spec branch gives paired differences of exactly 0.
- **Priors:** guessed priors ≤ 38 of 62.

**Lanes:** A understanding · B epidemiology · C pipeline jobs · D trade/reference/launch · E cyclones · F statistics + web.

### M9: Spatial world, asset exposure, floods and better ground motion

**Data:**
- `data/gis/`: offline tooling (rasterio, h3) under a docker-compose `offline` profile. The sim's dependencies stay unchanged.
- Gridded population and buildings:
  - GHS-POP and GHS-BUILT-S epochs (1975–2030, CC BY 4.0) plus GHS-SMOD.
  - Aggregated to H3 res 5, keyed by `(h3, iso3)`, and raked to WPP margins.
  - The epochs give backtests the right year's exposure.
- **Asset exposure:**
  - GHS-BUILT-S floor area × Huizinga 2017 replacement cost per m².
  - Scaled to PWT capital stock per country.
- **Flood protection:** FLOPROS standards and WRI Aqueduct return-period flood maps; JRC flood maps where Aqueduct is coarse.
  - Stored as `h3_flood(h3, iso3, rp, depth_band, pop, assets)`, computed at pixel level.
- **Admin units:** Natural Earth admin-1, plus geoBoundaries ADM1/ADM2 only where a boundary is CC BY or public domain. ODbL boundaries are skipped.
- USGS Vs30 → `h3_site` (CC0).
- Copernicus GLO-90 DEM for surge and tsunami.
- **Hazard events:**
  - `hazard_events` from GDACS, ComCat and IBTrACS.
  - USGS ShakeMap grids for backtest quakes.
  - EM-DAT is optional, NC and eval-only.
- `Value` gains confidence, license_class and year. Runs record `ctx.lineage` before any private table is read.

**Understanding:**
- Intake v2:
  - Code accepts a premise only if its text span is in the prompt.
  - `verify()` checks physical limits and dry-runs one member, with at most 2 cached repair turns.
- An `understand` stage on the worker:
  - It checks `events_now` within ±30 days.
  - The researcher runs in a narrow mode, and only when a key field is still ambiguous. Research then informs routing, not just setup.
- Analog search over `events.jsonl` and `hazard_events`.

**Simulation:**
- **Locations:**
  - UN WUP cities directly, plus "Rest of <ADM1>" at population-weighted centroids.
  - At most 3,000 locations and 12,000 personas.
- **Exposure:**
  - Population and assets are read from grid cells.
  - Scoped-run populations become cell sums, replacing Wikidata.
- **Quakes:**
  1. ShakeMap ingestion first, so backtests use observed shaking and the vulnerability side is tested on its own.
  2. For new scenarios, BSSA14 + Worden 2012 PGV→MMI with the Vs30 term.
  3. A subduction GMPE (BC Hydro 2016 via Slab2) only if the subduction test events fail.
  4. PAGER economic loss (Jaiswal & Wald 2013), checked against the asset exposure, gives capital loss per country.
- **Cyclones on the grid:**
  - Peduzzi 2012 mortality regression (exposure, wind, vulnerability).
  - Synthetic tracks perturbed from IBTrACS for the ensemble.
- **River floods** (`modules/hazards.py`, dispatched by trigger code):
  - Depth by return period, net of FLOPROS protection.
  - Huizinga 2017 depth-damage curves on assets.
  - Jongman 2015 mortality.

**Presentation:**
- A `Num` popover on every number: interval, k of N runs, drivers with tiers, datasets with as-of date and license.
- A model card per module and a snapshot datasheet.
- Admin and H3 hazard layers via PMTiles.
- MapLibre globe projection; no deck.gl.

**Exit criteria:**
- **Grid:** per-country sums within 5% of WPP, including border countries.
- **Locations:** city share of world population ≥ 40% (22.7% today), and no location above 50M people.
- **Quake:**
  - Test-split CRPS ≥ 20% better than the M7 baseline, with 90% coverage ≥ 0.7.
  - CRPSS > 0 against climatology, and alert-bin accuracy no worse than PAGER's own.
  - Against ShakeMap MMI: bias < 0.3 and RMSE < 0.8.
- **Spatial:** for test quakes with admin-1 records, the Spearman rank correlation of modeled vs reported deaths is ≥ 0.5.
- **Cyclones and floods:** on test events, CRPSS > 0, ≥ 70% within 10× on deaths, and ≥ 70% within 3× on deflated losses.
- **Understanding:** LLM-path code accuracy ≥ 0.93, and ≤ 30% of gold prompts route to the reference module.
- **Scale eval:** floors rise to 9/11 (reach) and 8/10 (within 10×).
- **Priors:** guessed priors ≤ 30.

### M10: Cascades

**Data:**
- OECD ICIO 2025, aggregated offline to ≤ 20 regions × ~10 sectors.
- IMF PortWatch (by_terms, so it goes in `private/`) and the NGA World Port Index (public domain).
- Macro baselines from World Bank series, not IMF WEO (IMF's terms don't allow it).
- Commodity price baselines from the World Bank Pink Sheet (CC BY 4.0).

**Understanding:**
- `library/mechanisms.json`: 10–15 edges. Each has a code-evaluated condition, the fields it couples, a lag prior and evidence ids.
- The LLM may only pick edges whose source trigger is present.

**Simulation:**
- The F5 coupler.
- `worldsim/economy.py`: ARIO with partially binding Leontief production (Hallegatte 2008/2014, Pichler 2022), about 150 lines of numpy.
- **Tariffs:** structural gravity in exact-hat form (Yotov 2016) with Fontagné 2022 elasticities.
- **Chokepoints:** a rerouting cost plus an ARIO inventory delay, which writes `commodity_price_change` for oil, grain and LNG.
- **Tsunami:** Abe run-up with Koshimura fragility on the DEM.
- **Horizon contract:** ARIO gives the short-run path (days to ~2 years). The gravity general-equilibrium result is a long-run steady state, shown as a separate "long-run" number and never blended into the daily series.

**Presentation:**
- **Mechanism waterfall:**
  - Paired leave-one-out deltas per mechanism, drawn as a waterfall with a computed impact chain.
  - It replaces the hand-drawn causal graphs.
  - Interaction is shown as a residual bar, with no Shapley.
- Timeline lanes per module, using `SimEvent.module` and `caused_by`.
- CSV and Parquet exports, filtered by license.

**Exit criteria:**
- **Coupling:** the primary module is bit-identical alone and coupled, including a scoped Taiwan quake feeding chip trade.
- **Economy:** Katrina indirect loss within 30% of Hallegatte's estimate.
- **Tariffs:** the held-out tariff wave within 10 points of Fajgelbaum et al. 2020.
- **Chokepoints:** the 2021 Suez blockage gives a price and delay signal of the right order.
- **Tsunami:** Tōhoku and 2004 Indian Ocean deaths within 3×.
- **Understanding:** the Taiwan quake → tsunami → chip prompt gives 2–3 triggers and 2 edges.
- **Speed:** a coupled run takes ≤ 10 min on 8 processes.
- **Priors:** guessed priors ≤ 25.

### M11: Calibrated and broader

**Data:**
- UCDP GED (needs a token).
- ACLED is optional; its terms bar use in LLM systems, so it stays eval-only.
- FAOSTAT and Ember for food and energy.

**Understanding:**
- A claim judge (Haiku) that sees only the cited snippets.
- Pastcasts pinned to daily snapshots.
- Fault-line sites from Qfaults and Slab2.

**Simulation:**
- **Calibration:**
  - Start with rejection ABC on 1–3 parameters per module.
  - Posteriors go to `priors.json` as tier `fit`, through reviewed PRs.
  - Discrepancy σ is refit after calibration.
- Offline Morris and Sobol' sensitivity.
- **New modules:**
  - Conflict and displacement (UCDP base rates, UNHCR shares).
  - Food security.
  - Energy and grid.
- **Epidemic extras:** hospital and ICU occupancy, awareness-fatigue behavior, a variant layer.
- USGS ground-failure models (landslide, liquefaction) for quakes.

**Presentation:**
- A scenario tree.
- A scrollytelling report pinned to map states, with the linear report kept for print.
- Olli-style accessible chart navigation.

**Exit criteria:**
- **Calibration:** quake and outbreak test-split 90% coverage in [0.8, 0.95], with CRPSS > 0.
- **Conflict:** Ukraine 2022 refugees at month 3 within 2×.
- **Coverage of event types:** guessed priors ≤ 15, and ≤ 10% of gold prompts route to the reference module.

## Owner setup and spend

- **Keys (all free):**
  - Anthropic web search turned on in the Console, plus a credential that can run unattended for library jobs.
  - ReliefWeb appname (ask early).
  - Optional: UN Comtrade key, EM-DAT registration.
  - Later: UCDP token, NASA FIRMS and Earthdata.
- **Spend:**
  - Phase-0 spike: a few cents.
  - Gold-set LLM pass: ~$25 (M9).
  - Per-run cap stays at $1.50.
  - The daily brief is deferred until after M8.
- **Licenses to verify before classifying rows:** GHS, BACI, OECD ICIO, Aqueduct, FLOPROS, JRC flood maps, Huizinga curves, PortWatch, and each geoBoundaries boundary.

## Skipped on purpose (add only when a named check fails)

- **Infrastructure:** Postgres/PostGIS, DuckLake, Dagster, Redis; embeddings and full-text search; scipy and Numba in the sim; deck.gl.
- **LLM machinery:** intake k=3 voting and debate critics; value-of-information question selection (ask only when a required slot is missing); calibrated LLM elicitation and Iman-Conover rank correlation; per-persona LLM agents and persona/institution state.
- **Taxonomy:** the full HIPs/PLOVER formalism (native `ws:*` codes with an optional `hips` column cover it).
- **Data:** WorldPop age-sex grids (GHS epochs plus WPP age structure cover it); AeroSCOPE.
- **Modeling extras:** radiation-model commuting; ETAS aftershocks; more GMPE ports before ShakeMap ingestion shows a need; correlated ground-motion residuals; duplicate structural variants (keep whichever scores better on train).
- **Exports and attribution:** as-of snapshots beyond the `year_max` filter; PROV-JSON and hubverse exports; full Shapley attribution.

## Critical files

- **Sim service:**
  - `services/sim/worldsim/{engine.py, api.py, world.py, personas.py, parse.py, agents.py, llm.py, evidence.py, models.py, report.py}`.
  - `modules/{base.py, epidemiology.py, disaster.py, trade.py, generic.py → reference.py, launch.py}`.
  - New: `score.py`, `economy.py`, `modules/hazards.py`, `library/*.json`.
- **Pipeline:** `data/pipeline/{store.py, fetch.py, __main__.py, schema.sql}`, new `jobs/*`, and `data/gis/`.
- **Web:** `apps/web/src/lib/sim/types.ts`, `components/{MapView, BandChart, CompareView, ReportView, ChatPanel, DataDrawer}.tsx`, `lib/map/style.ts`, `lib/store.ts`.
- **Evals:** `evals/{backtests.jsonl, parse_gold.jsonl, scores.json, looks.json}`.

**Reuse:**
- **Agents:** `llm.agent`, `Budget.child`, the disk cache, and the `Router` fake LLM client in tests.
- **Evidence and voices:** `Evidence._add` and `.ok()`, `voices.numbers_ok`.
- **Model:** `Prior.quantile`, `fire_policies`.
- **Pipeline:** the `Fetcher` cache, `store.build_snapshot`.
- **Tests:** `test_scale_eval`'s ratcheting floors.
- **From the branches:** `geo.resolve_scope` (d189e9); `research.grade` and `research.verify` (cabbf3).

## Verification

Every PR runs:
- `cd services/sim && pytest -q`
- `cd data && pytest pipeline/tests -q`
- `cd apps/web && npm run lint && npm test && npm run build`

Number-changing PRs also:
- Bump the version and regenerate goldens.
- Rerun backtests (validation split) and the scale eval against the pinned snapshot, then commit `evals/scores.json`.

Each milestone ends with:
- Its exit criteria above, including a single counted look at the test split.
- A preview check of 4 reference prompts with the LLM off: Tokyo quake, H5N1 Vietnam, US–China tariffs, Miami hurricane.
- One LLM-on run under the $1.50 cap, after Jason's OK.
