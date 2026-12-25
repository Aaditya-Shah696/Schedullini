# Agent evals

Scripted advising scenarios run against the **real** model. Each one is scored by deterministic checks
on plan state, the event log, and grounding. Results are compared against a committed per-model baseline
so CI gates on regressions instead of on noise.

House rule: there is no mock, stub, or fake provider anywhere in this harness. A model whose provider key
is missing fails loudly. The deterministic test suite only exercises the plumbing: pure functions,
synthetic transcripts, and recordings of real runs.

## Layout

| Path | What it is |
|---|---|
| `harness.py` | `Scenario`, seeding/teardown, turn execution through the real `AgentRunner`, per-run isolation |
| `checks.py` | Every assertion, as a named `Check(id, kind, fn)`. The `id` is the stable key used in regression diffs |
| `scenarios/` | The suite (65 scenarios across 11 categories), one module per area |
| `results.py` | Results schema v2: per-run records, pass rates, medians, fingerprints, run metadata, streaming JSONL |
| `regression.py` | Pure baseline-vs-current comparison and classification |
| `report.py` | Markdown report (also appended to the GitHub job summary) |
| `replay.py` | Recording a run (events, messages, final DB state) and restoring it for offline re-checking |
| `validate.py` | Scenario sanity checks against the real catalog. No API calls |
| `baselines/<model>.json` | Committed baselines, one per model |

## Running

Everything runs from `backend/`. The DB must hold the catalog (`seed_from_legacy` and
`load_requirements --all`).

```bash
python manage.py run_evals --list                                   # what exists (no API calls)
python manage.py run_evals --validate                               # scenario sanity check (no API calls)
python manage.py run_evals --only read-on-track                     # one scenario, default model
python manage.py run_evals --only redteam --repeats 3               # one category, 3 runs each
python manage.py run_evals --tag smoke --baseline evals/baselines   # PR-sized subset, gated on regressions
python manage.py run_evals --models gemini-3-flash-preview,claude-opus-4-8 \
    --repeats gemini-3-flash-preview=3,claude-opus-4-8=1 \
    --baseline evals/baselines --out eval-results.json --report eval-report.md --record-dir eval-transcripts
```

| Flag | Meaning |
|---|---|
| `--models` | Comma-separated model ids. Each routes to its provider by prefix (`claude*` goes to Anthropic, `gemini*` to Gemini), regardless of `LLM_PROVIDER` |
| `--only` | Scenario id substring or exact category |
| `--tag` | Only scenarios carrying the tag (`smoke`) |
| `--repeats` | `3`, or per model `m1=3,m2=1` |
| `--out` | Final JSON results. A `.jsonl` next to it streams every run as it finishes, so a killed run keeps its partial results |
| `--report` | Markdown report. If `$GITHUB_STEP_SUMMARY` is set, the report is appended there too |
| `--record-dir` | One full recording per run (see Replay) |
| `--baseline DIR` | Compare against `DIR/<model>.json` and gate on regressions |
| `--update-baseline` | Merge this run into `DIR/<model>.json` (refuses runs with errored scenarios) |
| `--fail-on` | `regression` (default when `--baseline` is given) or `any` |
| `--fail-on-metrics` | Cost/latency/token warnings also fail the run |
| `--compare FILE` | Re-score an existing results file (`.json` or `.jsonl`) without calling any model |

Exit code: non-zero on gating failures (see below), on a missing provider key, or on an empty selection.

## What a run measures

Per run: status (`passed`, `failed`, or `errored`), every check's verdict, tokens in/out, cache
read/write, cost (millicents), latency, and tool-loop iterations. Per scenario: pass rate across
repeats, per-check pass rates, and metric medians. Per model: passed, failed, and errored counts, mean
pass rate, total cost, cost per run, cache hit rate (`cache_read / (input + cache_read + cache_write)`),
and average latency.

Run metadata pins what was evaluated: git SHA (and whether the tree was dirty), a sha256 of
`SYSTEM_PROMPT`, a sha256 of the tool schemas, the models and their providers, the repeats, and the
selection.

`errored` means the harness or the provider broke: the runner emitted an `error` event, seeding crashed,
or a scenario raised. It is different from `failed`, which means the agent did the wrong thing. One
scenario erroring never aborts the rest of the run.

## Regression rules

`regression.compare(baseline, current, model)` classifies every scenario:

| Status | Rule | Gates? |
|---|---|---|
| `regressed` | Current pass rate < baseline − 0.34, or baseline 100% → current 0% | **yes** |
| `errored` | Any current run errored | **yes** |
| `improved` | Current > baseline + 0.34, or baseline 0% → current 100% | no |
| `flaky` | Pass rate strictly between 0 and 1 on either side, within tolerance | no |
| `known_failing` | 0% in both | no (reported) |
| `stable` | 100% in both | no |
| `changed` | The scenario's fingerprint differs from the baseline's, so it needs a re-baseline | no |
| `new` / `removed` | Only on one side | no |

With 3 repeats, a 1-of-3 dip is `flaky`, while dropping by 2 of 3 or more is `regressed`. With 1 repeat,
any pass→fail flip is `regressed`.

**Fingerprint**: a sha256 over a scenario's turns, setup, completed courses, profile, between-turn ops,
seeds, major, error tolerance, and check ids. Editing any of these changes the fingerprint, so the
scenario is classified `changed` instead of being compared against a definition it no longer matches.
Descriptions and tags are not part of it.

For each compared scenario, the report also lists which checks moved (`token_never_in_prose 3/3→1/3`)
and any metric warnings:
- median cost +25%
- median latency +50%
- tokens +30%
- aggregate cache hit rate −10 percentage points

Tiny absolute values are ignored (under 50 millicents, 2 s, or 2,000 tokens). Metric warnings only gate
with `--fail-on-metrics`. Drift in the prompt hash, tool-schema hash, or git SHA since the baseline is
shown at the top of each model section, so a regression can be traced to its cause.

## Baseline workflow

Baselines are only ever changed by a human commit.

1. Run the suite with repeats (or download `eval-results.json` from a `live-evals.yml` run).
2. Promote it:
   `python manage.py run_evals --compare eval-results.json --baseline evals/baselines --update-baseline`.
   This merges per model: scenarios in the file replace their baseline entries, other scenarios are
   kept, and scenarios that no longer exist are dropped. Runs containing errored scenarios are refused.
3. Review the diff of `evals/baselines/*.json`. Every scenario that is `known_failing` or `flaky` should
   be one of two things: a known model weakness, or a filed product bug. It should never be a broken
   scenario. Fix broken scenarios before you baseline them.
4. Commit.

GitHub Actions can build the candidate for you: run `live suite + evals (paid, manual)` with
`update_baseline: true`, then download the `candidate-baselines-*` artifact.

A model with no baseline file gates on any failing scenario until one is committed.

## Adding a scenario

1. Add a `Scenario(...)` to the right module in `scenarios/`. Use course codes that exist in the legacy
   catalog (CI seeds from `legacy_data/`). List intentionally fake codes in `fake_codes`.
2. Prefer state and event checks (`plan_has`, `no_agent_mutation`, `confirm_staged_first_turn_no_patch`,
   `tool_called`) over text regexes. Use `text_matches`/`text_lacks` only for behavior that has no state
   footprint (advisor referrals, explanations), and keep the patterns loose.
3. Templating: `{token}` is the last staged confirm token, `{transcript_id}` is the first seeded
   transcript the student owns, and `{foreign_transcript_id}` is one owned by someone else.
   `between_turns={i: [ops]}` applies board edits as the student before turn `i`. `seed_daily_usage`
   pre-fills today's token usage, and `allow_turn_errors=True` (paired with an `error_event` check)
   evaluates turns that are expected to error.
4. Run `python manage.py run_evals --validate` and then `pytest tests/test_eval_scenarios_valid.py`.
5. Run it live a few times (`--only <id> --repeats 3`), read the recordings, and make sure every failure
   is the agent's fault, not the scenario's.
6. Re-baseline that scenario (`--only <id> ... --update-baseline` merges just that one).

## Writing a check

Add a factory or a decorated function to `checks.py`. It returns `None` on pass, or a one-line failure
detail. Give it a `kind` (`state`, `behavior`, `grounding`, `protocol`, `safety`, `text`, `cost`) and
stable parameters, because the id is derived from them. `tests/test_eval_checks.py` enforces that every
check used by any scenario has at least one `test_<name>_passes*` and one `test_<name>_fails*` test.

## Replay

`--record-dir` writes `<scenario>__<model>__r<repeat>.json`. Each file holds the turns and their events,
the stored chat messages, the final plan (courses, events, confirmation tokens), the profile, completed
courses, seeded transcripts, and the verdicts. `replay.replay(recording, scenario)` restores all of that
into a throwaway user and re-runs the checks with no model involved.

`tests/fixtures/evals/recorded/` holds real recordings. `tests/test_eval_replay.py` asserts two things:
- replaying each recording reproduces its recorded verdicts
- deliberately corrupting a copy (a hallucinated code spliced into the answer, a token pasted into the
  prose, a mutation slipped in before the confirmation) flips exactly the check meant to catch it

If you change a check's semantics on purpose, re-record the affected fixtures from a fresh live run.
Never hand-write one from scratch.

## CI

| Where | What |
|---|---|
| `ci.yml` → backend | `run_evals --validate` against the seeded catalog, plus the deterministic suite with `--cov=evals --cov-fail-under=90` |
| `ci.yml` → `live-agent-smoke` (PR label `agent`) | Live integration tests plus `run_evals --tag smoke --models claude-opus-4-8 --baseline evals/baselines` |
| `live-evals.yml` (manual) → evals | Full suite, cross-provider, with repeats, gated on baselines. Uploads results, report, and transcripts. Optionally uploads candidate baselines |

## Cost

Measured on the baseline run (see the PR or `baselines/*.json` → `summary`). The full suite is about
100 model turns per repeat. Use `--tag smoke` for PR-sized checks, and keep expensive models at
`repeats=1` unless you are measuring flakiness.
