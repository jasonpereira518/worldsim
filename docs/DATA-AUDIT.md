# Data and parameter audit

2026-11-24, snapshot 2026-10-23, engine worldsim-0.2. Every dataset, model prior, model constant and analog the simulator uses, sorted by where its value comes from.

**Rule.** A value is *verified* when it comes from a government or intergovernmental body (World Bank, UN, WHO, national agencies, regulators) or from peer-reviewed research. Anything else counts as a guess and must be replaced or clearly labeled.

Tiers used below:

| Tier | Meaning |
|---|---|
| **G** | Government or intergovernmental source; the value is taken as published |
| **P** | Peer-reviewed study; the value or range is taken from it |
| **Fit** | Our fit of a published functional form to verified records (the six earthquake backtests) |
| **Partial** | A verified source sets the form or the plausible range; the central value is our pick |
| **Guess** | No source, or a source that does not meet the rule (company, industry, community, our judgment) |

## Summary

| | Verified (G, P) | Fit or Partial | Guess | Total |
|---|---|---|---|---|
| Datasets | 6 | – | 6 | 12 |
| Model priors | 9 | 4 | 48 | 61 |
| Model constants | 2 | – | 4 | 6 |
| Analogs (past events) | 17 | – | 2 | 19 |

Three quarters of the model priors are guesses. Most carry wide ranges and low confidence, which the ensemble propagates, but the product does not yet tell a reader which numbers are guesses. User-stated values (price, magnitude, tariff rate) are the scenario's premise and are not audited.

## Datasets

| Dataset | Publisher | Tier | Used for | Note |
|---|---|---|---|---|
| World Development Indicators | World Bank | G | Population, 5-year age bands, GDP per capita, Gini, internet use, hospital beds, physicians, merchandise exports (WTO data) | |
| Country classification | World Bank | G | Income group, region | |
| EDGAR XBRL company facts | U.S. SEC | G | Company financials, supplier revenue shares | |
| Legal Entity Identifiers | GLEIF | G | Company legal identity, headquarters | GLEIF is overseen by a committee of public regulators (FSB / G20 mandate) |
| Empirical earthquake fatality curves (PAGER v2.2) | USGS | G | Earthquake death rate by shaking intensity, θ and β per country | `worldsim/pager_fatality.json` from usgs/pager `fatality.xml` (commit 759a98a, 2017); method in Jaiswal, Wald & Hearne (2009, USGS OFR 2009-1136) and Jaiswal & Wald (2010, peer-reviewed). 26 countries fitted on their own earthquakes, the rest on their region's |
| Admin-0 countries, 1:50m | Natural Earth | Guess | Country keys, boundaries, centroids | Community cartography (public domain). Geometry is fine in practice; it is still not a qualifying source |
| Admin-1 provinces, 1:10m | Natural Earth | Guess | Province areas: rural population spread, quake exposure | Same |
| World Urbanization Prospects 2025, cities | UN DESA Population Division | G | **City populations** for persona placement and quake exposure: 982 of 1,228 map places take the population of the UN city (Degree of Urbanisation, 2025) within 40 km in their country; 22 places inside another place's UN city are merged into it | CC BY 3.0 IGO. Cities from GHSL population grids, so this also covers the GHSL step |
| Populated places, 1:50m | Natural Earth | Guess | Map places (names, coordinates, hub and capital flags); populations only for the 246 places with no UN city in range, all under 0.7M | Each run's appendix states the split (`city_pop_un`, `city_pop_ne`) |
| Populated places, 1:10m (gazetteer) | Natural Earth | Guess | Place lookup; persona cities of a state-scoped run | `pop_max` sets city sizes only when a run is limited to a state or province (1:50m has too few cities there, and the UN cities are not matched to these places yet) |
| Company profiles | Wikidata | Guess | Company selection, sector, headcount, headquarters | Community-edited. SEC and GLEIF cover the same companies where they file |
| State and province populations (`admin1_population`) | Wikidata | Guess | Population of a state-scoped run | P1082 on the item carrying the unit's ISO 3166-2 code, latest statement (preferred rank first). Usually sourced to national statistics offices but crowd-edited and of mixed vintage (some censuses predate 2015). 3,605 of 4,304 codes covered on 2026-11-28; a unit without a figure cannot be picked. Age, income and urban shares stay national |

## Model priors

`tier` is the tier of the central value; ranges are in the code (`worldsim/modules/*.py`, `priors()`).

### Launch (18 model priors: 2 verified, 16 guesses)

| Prior | Tier | Source or reason |
|---|---|---|
| `bass_p`, `bass_q` | P | Sultan, Farley & Lehmann (1990), meta-analysis of 213 Bass applications |
| `market_ceiling`, `spend_share`, `ecosystem_share`, `awareness_rate` | Guess | Analyst priors. These four drive most of the unit spread |
| `capacity_initial_k`, `capacity_max_k`, `ramp_weeks` | Guess | Analyst priors |
| `wave2_weeks`, `wave3_weeks`, `china_delay_weeks`, `eu_delay_weeks` | Guess | Analyst priors |
| `competitor_trigger_m`, `competitor_cut`, `competitor_effect` | Guess | Analyst priors |
| `bom_assembly`, `bom_chips` | Guess | Analyst priors (supplier revenue comes from SEC filings; the shares of the device price do not) |

### Epidemiology (15 model priors: 3 verified, 2 partial, 10 guesses)

| Prior | Tier | Source or reason |
|---|---|---|
| `r0` | P | Biggerstaff et al. (2014), systematic review of influenza reproduction numbers |
| `latent_days`, `infectious_days` | G | CDC and WHO pandemic-planning assumptions |
| `severity` | Partial | Range spans recorded pandemics (2009 H1N1, Dawood et al. 2012, to 1918); no human-transmissible H5N1 exists to fix the center |
| `vaccine_day` | Partial | 2009 H1N1 timeline (WHO); first doses about six months after detection |
| `behavior_max` | Guess | Cites Google Community Mobility Reports (a company) |
| `travel_rate` | Guess | Gravity form; no flight or arrivals data |
| `hosp_per_death`, `surge_bed_share`, `overflow_mult` | Guess | Analyst priors (bed counts themselves are WDI, G) |
| `domestic_mixing`, `ascertainment`, `report_lag`, `seed`, `vaccine_rate` | Guess | Analyst priors |
| Policy menu ranges (lockdown, border closure) | Guess | Cites the Oxford COVID-19 Government Response Tracker (Hale et al. 2021, peer-reviewed), but thresholds and lags are not fitted to it |

### Disaster: earthquakes (13 model priors: 2 verified, 1 fit, 10 guesses)

| Prior | Tier | Source or reason |
|---|---|---|
| `rupture_factor` | P | Wells & Coppersmith (1994) subsurface rupture length; the 0.7–1.6 factor is ours |
| `pager_shift` | Fit | +0.75 MMI added before each country's PAGER curve (fitted on ShakeMap intensities), fitted by us to six historical death tolls from national agencies (mean \|log10 error\| 0.28). Replaced on 2026-11-29 the GDP-based `theta_rich`, `theta_drop` and `beta` (mean \|log10 error\| 0.48) |
| `theta_shift` | Guess | ±0.5 MMI around each country's PAGER θ: our range for its uncertainty; the retrofit counterfactual sets +1 |
| `intensity_offset` | P | Allen, Wald & Worden (2012), rupture-distance intensity prediction equation (coefficients as implemented in OpenQuake); the ±0.7 MMI range is its standard deviation. Replaced an uncited relation that shook distant sites 0.4–0.7 MMI harder |
| `depth_km`, `urban_density` | Guess | Analyst priors |
| `injury_ratio`, `displacement`, `capital_ratio` | Guess | Analyst priors |
| `restore_days`, `return_days`, `aid_days`, `report_days` | Guess | Analyst priors |
| Relief policy range | Guess | Cites UN INSARAG (G) timelines in general terms; values are ours |

### Trade (10 model priors: 2 verified, 1 partial, 7 guesses)

| Prior | Tier | Source or reason |
|---|---|---|
| `passthrough` | P | Amiti, Redding & Weinstein (2019) |
| `elasticity` | P | Broda & Weinstein (2006); Imbs & Mejean (2015) |
| `export_share` | Partial | Fallback only: each exporter's goods exports are WDI merchandise exports (WTO data, G) for 206 of 226 countries; the 0.22 share of GDP covers the rest |
| `product_share` | Guess | No bilateral product data |
| `adjust_weeks`, `diversion`, `multiplier` | Guess | Analyst priors |
| `retaliation_prob`, `retaliation_week`, `retaliation_share` | Guess | Analyst priors (the 2018–2019 rounds inform them only loosely) |

### Generic fallback (5 model priors: all guesses)

`reach_km`, `spread_rate`, `hub_coupling`, `recovery_days`, `peak_share` come from an event-class table (`modules/generic.py`, `CLASS`), nudged by the closest analog when one exists. This is by design: generic runs are always labeled low confidence.

## Model constants (not sampled)

| Constant | Tier | Note |
|---|---|---|
| Income distribution per country | G | Lognormal fitted to WDI GDP per capita and Gini (σ from Gini is exact for a lognormal) |
| Age fatality curve | P | Verity et al. (2020) infection fatality ratio by decade, weighted by each country's WDI 5-year age bands (G); `severity` scales it (world IFR 0.62% at 1×) |
| `vulnerability()` (building fragility from GDP per capita) | Guess | Our log-linear mapping between $1,000 and $60,000; since 2026-11-29 it sets damage, displacement and outages only (deaths use the PAGER curves) |
| `STANCE_BANDS` (crowd behavior multipliers) | Guess | Our bands per label |
| Scale thresholds (100 people, 0.01%, 25%, 25 countries on 3 continents) | Guess | Definitions, not estimates; they should be labeled as conventions |
| Generic `CLASS` table | Guess | As above |

LLM-set values (origin `llm`, the calibrator, actor and crowd agents) are bounded by the ranges above and cite evidence ids from the datasets above. The range they move within keeps its tier, but the value an agent picks is labeled unverified ("AI · unverified"): it is not the source's value.

**Place research.** On a scoped run the researcher (web search and fetch) adds cited findings (`web:<n>`) the agents can cite as evidence. A finding is a sentence the API attached a web citation to, and any number outside the cited text must appear in the cited passage; but the source can be anything the search returns, so a value set from a finding is still "AI · unverified"; its source string carries the URL. Findings are listed in the report's "Place and research" section with the roles that used them.

**In the product.** Every assumption carries this tier (`Assumption.tier`, set from `models.SOURCE_TIERS`; keys not listed there are unverified). Assumption chips show it, with a dashed border when unverified; the data drawer and `/assumptions` list it; the report appendix adds a Basis column and the count of unverified assumptions. Update `SOURCE_TIERS` together with this audit.

## Analogs (past events used for comparison)

17 of 19 are verified:
- **WHO:** COVID-19, SARS, H1N1, Ebola.
- **National agencies:** Japan's National Police Agency and Cabinet Office, Türkiye's AFAD, the governments of Nepal and China, the U.S. Bureau of Labor Statistics, the Bank of England, the European Commission.
- **Peer-reviewed studies:** Kolbe et al. 2010 (Haiti), Dawood et al. 2012 (H1N1), Amiti et al. 2019 (tariffs).
- **Company-reported figures filed with the SEC:** Apple for the iPhone, Tesla for the Model 3.

Two are guesses:
- **Vision Pro 2024:** an IDC estimate (an industry analyst), not company-reported.
- **Suez blockage 2021:** a Lloyd's List estimate (a trade publication).

## Gaps, by impact on headline numbers

1. **Label tiers in the product.** Add a tier to every prior and assumption, and show "unverified" on assumption chips and in the report appendix. This satisfies "clearly labeled" for all 48 guesses at once and is the cheapest step.
2. ~~**City populations.**~~ Done 2026-11-30: UN World Urbanization Prospects 2025 (Degree of Urbanisation cities, built on GHSL grids) for 982 of 1,228 places; θ refit to 13.4. Open: the same GHSL grids summed over admin-1 polygons would replace the Wikidata state populations.
3. ~~**Epidemiology fatality curve.**~~ Done 2026-11-24: Verity et al. (2020) by decade, weighted by WDI age bands.
4. ~~**Quick verified swaps.**~~ Done 2026-11-24: WDI merchandise exports per country; Allen, Wald & Worden (2012) intensity with θ refit to 13.2 (13.4 after the UN city populations) (deaths: five of six within 4×, Gorkha 25×; scale reach 8/11, down from 10/11).
5. **Earthquake site amplification and fire.** Done 2026-11-29: deaths use USGS PAGER's country curves (see `pager_shift`). Still open: a site-amplification term (USGS global Vs30 proxy, Wald & Allen 2007) in place of the uniform shift, which leaves a quake under Tokyo at about a quarter of the government's collapse-death estimate; and fire following earthquakes, about two-thirds of that estimate's deaths.
6. **Trade inputs:**
   - `product_share`: UN Comtrade (UN Statistics Division).
   - `multiplier`: OECD Trade in Value Added.
7. **Travel:** UN Tourism international arrivals in place of the uncalibrated `travel_rate`.
8. **Policy timing:** fit lockdown and border-closure thresholds and lags to the OxCGRT data rather than citing it.
9. **Analogs:** drop or mark the IDC and Lloyd's List estimates.
10. **No verified source expected:** launch behavior (awareness, capacity, competitor moves), recovery time constants, crowd bands. Keep these as labeled scenario assumptions after step 1.
