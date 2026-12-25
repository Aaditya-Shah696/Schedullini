# Schedullini

An agentic degree-planning assistant for University of Illinois students. An
LLM-powered advisor (model-agnostic — Gemini by default, Anthropic optional)
converses with the student while a semester board UI mirrors every change; a
deterministic core (catalog, requirement engine, validator, CP-SAT generator)
owns all facts and math, and the LLM only orchestrates and narrates.

- `backend/` — Django + a model-agnostic agent (`agentchat/providers`).
- `frontend/` — Vite/React SPA.

## Architecture (one paragraph)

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

## Local development

Backend (Python 3.13):

```bash
cd backend
python -m venv .venv && . .venv/Scripts/activate   # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python manage.py migrate
python manage.py seed_from_legacy        # offline catalog bootstrap from legacy_data/
python manage.py load_requirements --all
DEV_AUTH_BYPASS=1 python manage.py runserver 8000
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
signed in without Supabase. Real auth: create a Supabase project, set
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

## Public demo

Set `DEMO_MODE=1` on the backend and the home page offers **Try the demo**: each
visitor gets a throwaway sample student with a solver-generated plan, can drag
courses, switch between the two supported majors and regenerate. No sign-up, Supabase
project or LLM key is needed, because demo sessions can only reach the planner
and catalog, never the chat or transcript uploads. Sample students are deleted
after `DEMO_SESSION_HOURS` (default 24).

To run it locally from a seeded backend:

```bash
DJANGO_DEBUG=1 DEMO_MODE=1 python manage.py runserver 8000
cd ../frontend && npm run dev     # leave VITE_DEV_USER_ID unset
```

A deployed copy needs its database seeded once: `migrate`, `createcachetable`,
`seed_from_legacy`, then `load_requirements --all`. The rate limiter expects one
proxy in front of it; set `TRUSTED_PROXY_COUNT` if your host differs.

### Host the demo

`fly.toml` runs the demo on one small [Fly.io](https://fly.io) machine that sleeps
when nobody is using it. The image carries its own seeded SQLite database, so
there is nothing else to set up. With `flyctl` installed and signed in:

```bash
fly apps create schedullini    # if the name is taken, pick another and edit fly.toml
fly secrets set --stage DJANGO_SECRET_KEY="$(openssl rand -base64 48)"
fly deploy --ha=false          # one machine: each would have its own database
```

Deploying again resets the database, which only affects sample students. Fly has
no hard spending cap, so set a spend alert under Billing in its dashboard.

## Testing

| Suite | Command | Needs API key |
|---|---|---|
| Deterministic backend (incl. `test_real_data.py`, seeded from `backend/legacy_data`) | `cd backend && pytest` | no |
| Live agent integration (§9.2: grounding, confirm protocol, injection red-team, cache regression) | `pytest -m live_llm tests/test_live_agent.py` | **yes — fails loudly without** |
| Eval scenarios (65 scripted, cross-provider, gated on committed baselines) | `python manage.py run_evals --baseline evals/baselines --repeats 3` | **yes** |
| Eval scenario validation (real catalog, no API calls) | `python manage.py run_evals --validate` | no |
| Frontend types + units | `cd frontend && npx tsc -p tsconfig.json && npm run test` | no |
| Frontend lint | `cd frontend && npm run lint` | no |
| E2E board loop (no LLM) | `npm run cy:run -- --spec cypress/e2e/board-loop.cy.ts` (both dev servers up) | no |
| E2E chat loop | `CYPRESS_LIVE_LLM=1 npm run cy:run -- --spec cypress/e2e/chat-loop.cy.ts` | yes (backend) |

`test_real_data.py` is a normal (non-`live_llm`) pytest module marked
`real_data`: it seeds the legacy catalog and requirement YAML into the test DB
via a session fixture and exercises `generate_into_plan`/`undo`/`coverage` on
real course data, so it runs by default with `pytest` — no separate command.

House rule enforced throughout: no mocked/stubbed LLM anywhere. Live suites
run nightly and on PRs labeled `agent` (`.github/workflows/`); a missing key
fails the job rather than skipping.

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

`seed_from_legacy` exists so a fresh checkout works offline; live syncs
overwrite it with authoritative data.

## Deployment

Single container (uvicorn ASGI + whitenoise serving the built SPA):

```bash
docker build -t schedullini -f Dockerfile .
docker run -p 8000:8000 --env-file backend/.env schedullini
```

Runtime env: `DJANGO_SECRET_KEY`, `DATABASE_URL` (Supabase Postgres),
`LLM_PROVIDER` + the selected provider's key (`GEMINI_API_KEY` by default, or
`ANTHROPIC_API_KEY`), `SUPABASE_URL` (or JWKS/secret), `DJANGO_ALLOWED_HOSTS`.
Fly.io/Railway/Render all fit — one container, port 8000, no sidecars.

## Security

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
