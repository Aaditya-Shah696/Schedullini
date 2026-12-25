# Schedullini

A degree planner for University of Illinois students that runs on your own
computer. Enter your major and the courses you've finished, and it fills in the
remaining semesters and checks prerequisites, credit limits and requirements as
you drag courses around. It's free to run, needs no account, and keeps your plan
in a file on your machine.

There is also an optional AI advisor you can chat with. It's the only part that
needs an API key, and it's off until you add one.

## Run it

You need [Node.js](https://nodejs.org) 22 or newer, and either
[uv](https://docs.astral.sh/uv/) or [Python](https://www.python.org/downloads/)
3.12 or newer. On macOS or Linux:

```bash
./start.sh
```

The first run installs everything into this folder and takes a minute or two on
a normal connection. Then it opens <http://localhost:8000>, which only your
computer can reach. Press Ctrl+C to stop. If port 8000 is taken, use
`PORT=8001 ./start.sh`.

On Windows, run it inside [WSL](https://learn.microsoft.com/windows/wsl/install).

**Open my planner** is yours: fill in **My details**, save, then press **Generate
plan**. You can add completed courses by hand or read them from a transcript PDF,
which is processed on your computer when the advisor is off. **Try the demo**
opens a throwaway sample student instead.

**What if…**, above the board, shows what a failed course, a term off or a lighter
load would do: when you'd finish and which courses would move. It keeps as much
of your plan as it can and never changes the board.

Your plan lives in `backend/db.sqlite3`. To back it up, stop the app and copy
every file starting with that name; delete them to start over.

### What needs a key

| | Without a key | With a key |
|---|---|---|
| Generating and editing plans, what-if, undo, PDF export | yes | yes |
| Prerequisite, credit and requirement checks | yes | yes |
| Course search | yes | yes |
| Transcript reading | standard layouts | unusual layouts too |
| Chatting with the advisor | no | yes |

To turn the advisor on, make a file called `backend/.env` containing
`GEMINI_API_KEY=your-key` and restart. Google offers a free tier through
[AI Studio](https://aistudio.google.com/apikey), with a small daily limit and
terms that may let it use your messages for training. If billing is turned on for
your Google project, chatting costs money. `start.sh` ignores keys set anywhere
else on your computer, so it never uses one by accident.

## Architecture

The agent runs in-process in Django behind an SSE chat endpoint: a plain async
view drains an `asyncio.Queue` fed by a provider-neutral manual tool-calling
loop in a worker thread (one `Provider` interface, Gemini/Anthropic adapters).
~10 typed tools wrap the deterministic core; every mutation flows
through one `PlanService` — hard violations reject atomically, soft violations
apply-with-warning, every applied batch is one undoable `PlanEvent` and one
`plan_patch` frame to the board. Profile + board state are injected into each
turn's `<context>` block so most turns need 0–1 tool calls. Confirmation for
destructive changes is enforced server-side: the confirm token goes only to
the UI, never into model context. Full design: `.docs/agentic-conversion-plan-v2.md`
(local scratch, not committed).

## Development

Two servers, so changes show up as you save. Backend (Python 3.13):

```bash
cd backend
python3.13 -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python manage.py migrate
python manage.py seed_from_legacy        # offline catalog from legacy_data/
python manage.py load_requirements --all
DJANGO_DEBUG=1 DEV_AUTH_BYPASS=1 DEMO_MODE=1 python manage.py runserver 8000
```

Frontend (Node 22):

```bash
cd frontend
npm ci
echo "VITE_DEV_USER_ID=11111111-1111-4111-8111-111111111111" > .env.local
npm run dev                              # http://localhost:5173, proxies /api to :8000
```

Both dev ports are overridable: the frontend proxy target is `VITE_API_TARGET`
(defaults to `http://127.0.0.1:8000`, set it in `.env.local` if the backend
runs elsewhere — e.g. `.claude/launch.json` configs). Cypress mirrors this
with `CYPRESS_BASE_URL` (frontend origin, default `http://localhost:5173`) and
`CYPRESS_API_URL` (backend origin, default `http://127.0.0.1:8000`) — set both
as plain env vars (not `--config`) when either dev server is on a non-default
port.

With `DEV_AUTH_BYPASS=1` (backend) and `VITE_DEV_USER_ID` (frontend) you are
signed in without Supabase; `start.sh` uses the same switch. Real auth: create a Supabase project, set
`SUPABASE_URL` (+ `VITE_SUPABASE_URL` / `VITE_SUPABASE_ANON_KEY` at build) —
supabase-js is used for auth only; all data flows through the Django API.

The agent is **model-agnostic**. The LLM provider is a **server-side** choice
(`LLM_PROVIDER`, never a user setting), defaulting to **Gemini**; Anthropic is
selectable. Set the key for whichever provider you select — `GEMINI_API_KEY`
(default) or `ANTHROPIC_API_KEY` (`LLM_PROVIDER=anthropic`). Without the
selected provider's key, chat fails loudly with `provider_not_configured` — by
design, the model is never mocked. Model ids default per provider
(`gemini-3-flash-preview` / `claude-opus-4-8`) and are overridable via
`AGENT_MODEL`. `gemini-3-flash-preview` runs on a free-tier AI Studio key; the
Gemini pro flagship (`gemini-3.1-pro-preview`) needs a paid key. Every backend
setting is documented in `backend/.env.example`.

## Supported majors

Only **Computer Science** and **Computer Science + Mathematics** have their own
curated requirements, for catalog year 2024. The other 14 CS + X files in
`backend/requirements_data/` just inherit plain CS, so those majors are hidden
until someone adds their real requirements.

Some rules can't be checked, such as the language requirement or LAS's advanced
hours. Those are marked "?" and the plan is never called complete while any
remain, so confirm them with an advisor and the official degree audit.

## Demo mode

`DEMO_MODE=1`, which `start.sh` sets, adds **Try the demo** to the home page: a
throwaway sample student with a generated plan. Demo sessions can only reach the
planner and catalog, never the chat or transcript uploads. Sample students are
deleted after `DEMO_SESSION_HOURS` (default 24).

## Testing

| Suite | Command | Needs API key |
|---|---|---|
| Deterministic backend (incl. `test_real_data.py`, seeded from `backend/legacy_data`) | `cd backend && pytest` | no |
| Live agent integration (§9.2: grounding, confirm protocol, injection red-team, cache regression) | `pytest -m live_llm tests/test_live_agent.py` | **yes — fails loudly without** |
| Eval scenarios (65 scripted, cross-provider, gated on committed baselines) | `python manage.py run_evals --baseline evals/baselines --repeats 3` | **yes** |
| Eval scenario validation (real catalog, no API calls) | `python manage.py run_evals --validate` | no |
| Frontend types + units | `cd frontend && npx tsc -p tsconfig.json && npm run test` | no |
| Frontend lint | `cd frontend && npm run lint` | no |
| End-to-end in a browser (chat specs skip themselves) | `cd frontend && npx cypress install && npm run cy:run` (both dev servers up) | no |
| E2E chat loop | `CYPRESS_LIVE_LLM=1 npm run cy:run -- --spec cypress/e2e/chat-loop.cy.ts` | yes (backend) |

`test_real_data.py` is a normal (non-`live_llm`) pytest module marked
`real_data`: it seeds the legacy catalog and requirement YAML into the test DB
via a session fixture and exercises `generate_into_plan`/`undo`/`coverage` on
real course data, so it runs by default with `pytest` — no separate command.

House rule enforced throughout: no mocked/stubbed LLM anywhere. The live
suites cost money, so they only run when someone starts `live-evals.yml` by hand
or labels a PR `agent`; a missing key fails the job rather than skipping.

The eval harness (regression rules, baseline workflow, adding scenarios and
checks, replaying recorded runs) is documented in
[`backend/evals/README.md`](backend/evals/README.md).

## Data pipelines

```bash
python manage.py sync_catalog --term FA2026   # Course Explorer sweep (rate-limited)
python manage.py sync_geneds --csv path.csv   # gened category export
python manage.py sync_gpa                     # Wade Fagen-Ulmschneider GPA dataset
python manage.py load_requirements --check-only --all   # YAML referential gate (CI)
```

These use free public data and need no key. Run them in `backend/` with the
virtual environment active. `sync_gpa` adds average grades to the courses in the
catalog. `sync_catalog` depends on Course Explorer accepting automated requests,
which it was refusing in December 2026 (it answers 202 with no data).

`seed_from_legacy` exists so a fresh checkout works offline; live syncs
overwrite it with authoritative data.

## Hosting

This is meant to run locally, and nothing is deployed. The `Dockerfile` still
builds a single container (uvicorn plus the built page) with Supabase sign-in if
you ever want to host it; `backend/.env.example` lists every setting.

## Security

- `start.sh` listens on `127.0.0.1` only and has no sign-in: anyone using your
  computer can open your plan. Don't use its settings on a public server.
- CI runs gitleaks on every push (`.gitleaks.toml`); secrets live only in the
  environment / GitHub secrets. `.env` files are gitignored; only
  `.env.example` (empty values) is tracked.
- Confirm-gating for destructive plan changes is enforced server-side: the
  token is single-use, bound to the plan + a hash of the exact payload, and
  expires after 10 minutes. It is never returned to the model in a tool
  result — only the UI receives it (`confirm_request` SSE event) — and after
  the student clicks Accept it is carried back in the next *user* turn, not
  injected into model context out of band. It is unobtainable without that
  UI click.
