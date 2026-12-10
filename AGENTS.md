# SAIL — agent guide

SAIL (in-app name MARS) is an electronic library of military literature: book catalogue, reading
lists and comments, plus Ukrainian-language semantic search (hybrid BM25 + pgvector RAG) over the
books' text. Product overview: [README.md](README.md). Its stack table and setup steps are out of
date (no SQL Server, Gemini or Tesseract any more); trust this file and the code.

Detailed per-part specs (Ukrainian, written for the Antigravity IDE) live in `.agents/`:
[`.agents/AGENTS.md`](.agents/AGENTS.md) and `.agents/skills/mars-{backend,frontend,ai-microservice}/SKILL.md`.
Read the matching one before larger changes to a part. Code comments and UI text are Ukrainian.
`.claude/skills/mars-*` are relative symlinks to those skill folders, so Claude Code loads them too;
edit the originals in `.agents/skills/`, and symlink any new skill there the same way (`git add -f`
if `.claude/` is excluded locally). On Windows they check out as plain files unless `core.symlinks`
is on.

`.mcp.json` is a symlink to `.agents/mcp_config.json` (same `mcpServers` format), so Claude Code
offers the same MCP servers: `supabase`, `supabase-db` and `railway`. They point at **production**
(Supabase project, its database, Railway) and read `SUPABASE_PROJECT_REF`, `SUPABASE_ACCESS_TOKEN`,
`SUPABASE_DB_URL` and `RAILWAY_API_TOKEN` from your `~/.zshrc`; without them they don't work.
An interactive Claude Code asks before it enables them, but a `claude -p` run can start them
without asking. `supabase` runs with `--read-only` and `supabase-db` only runs read-only queries,
but `railway` can deploy and change services: treat anything done through it as a production write.
No token is stored in the config; keep it that way.

## How the parts fit

| Part | What | Stack |
|---|---|---|
| `api/` | Gateway: auth (Identity + JWT, roles), CRUD, file storage, rate limits, proxies AI calls and the SSE stream `/api/ai/rag/ask` | ASP.NET Core 8, EF Core 8 + Npgsql + Pgvector |
| `api.Tests/` | NUnit + Moq tests, **currently broken** (see Pitfalls) | net9.0 |
| `frontend/` | React 19 PWA, MUI 7, "terminal" theme in `src/theme.ts` | Create React App, TypeScript 4.9 |
| `ai/` | FastAPI: PDF → Markdown (OpenDataLoader), metadata extraction, hierarchical chunking + embeddings, RAG answers | Python 3.11, async SQLAlchemy + asyncpg, OpenRouter |
| `benchmark/` | Offline RAG evaluation scripts (LLM-as-judge via Gemini) against a running AI service | Python |
| `docker-compose.local.example.yml` | Local stack: `db` (pgvector pg16, :5432), `api` (:8080), `ai-service` (:8000), `frontend` (:3000) | |

- frontend → api only, at `REACT_APP_BASE_URL` (see Configuration). api → ai through the named `HttpClient` `"AiService"`
  (`AI_SERVICE_URL`, default `http://localhost:8000`). ai → api to fetch a book's PDF:
  `GET {MAIN_API_URL}/api/Book/{id}/download`.
- api and ai share one Postgres. **api owns the schema**: EF migrations in `api/Migrations/` run
  automatically at startup (`db.Database.Migrate()` in `Program.cs`), with snake_case names
  (`UseSnakeCaseNamingConvention`). `ai/app/db/models.py` maps the same tables (`books`,
  `book_markdowns`, `document_chunks`, `tags`, `authors`, `ai_tasks`): change a column in a migration first, then
  mirror it there. Embeddings are `vector(2560)`.
- Production: api and ai on Railway, DB on Supabase (via `SUPABASE_SESSION_POOLER`, PgBouncer), files
  on Backblaze B2, frontend on Netlify.

## Configuration

Names only; values live in untracked `.env` files and deploy secrets. Never commit a value.

- **api**: `DotEnv.Load()` loads `.env` from the working directory into the process environment,
  overwriting variables already set. It runs after `WebApplication.CreateBuilder`, so
  `ASPNETCORE_ENVIRONMENT` must come from the real environment or `launchSettings.json`, not `.env`.
  Unset means `Production` (the Docker image's default). The environment decides the wiring:
  `Production` → `SUPABASE_SESSION_POOLER` + `CloudFileService` (B2, `Backblaze__*`); anything
  else → `DB_CONNECTION_LOCAL` + `LocalFileService` (writes under `wwwroot/`, e.g.
  `wwwroot/Books/Images`). `JWT__Issuer`, `JWT__Audience` and `JWT__SigningKey` are required. Also
  `AllowedOrigins` (comma-separated, default `http://localhost:3000`), `AI_SERVICE_URL`, and for
  mail `RESEND_API_KEY` (or `RESEND_KEY`), `RESEND_FROM_EMAIL`, `SMTP_*` (or `GMAIL_APP_PASSWORD`)
  and `FEEDBACK_RECIPIENT_EMAIL`. `EmailService` tries Resend first (sender `RESEND_FROM_EMAIL`,
  default `onboarding@resend.dev`), then SMTP (sender `SMTP_USER`, default the project's Gmail
  address). With no Resend key (`RESEND_API_KEY`/`RESEND_KEY`) and no SMTP password
  (`SMTP_PASS`/`GMAIL_APP_PASSWORD`) it only logs the feedback. The
  recipient defaults to the project's real Gmail inbox, so a local test with any mail key set and
  no `FEEDBACK_RECIPIENT_EMAIL` mails the real inbox.
- **ai**: `app/core/config.py` (pydantic-settings, reads `.env` from the **current directory**, so
  start ai from `ai/`: from the repo root it reads the api's root `.env`, which may hold the
  production pooler): `SUPABASE_SESSION_POOLER`,
  else `DATABASE_URL` (URL or ADO.NET-style string). **The pooler wins**: if it is set anywhere,
  `DATABASE_URL` is ignored and ai talks to Supabase. Also `OPENROUTER_API_KEY`, `MAIN_API_URL`,
  `OLLAMA_API_BASE`, `ENVIRONMENT`. `MAIN_API_URL` defaults to `http://localhost:8080` (the
  container port); against a `dotnet run` api set it to `http://localhost:5102`. The engine is
  built at import time, so even importing
  `app.main` needs a DB URL set; it does not connect until a request needs it.
- **frontend**: `src/config.ts` reads `REACT_APP_BASE_URL`, else `REACT_APP_API_URL`, else
  `http://localhost:8080`; baked in at build time. Against a `dotnet run` api set it to
  `http://localhost:5102`. `frontend/.env` is gitignored; `.env.example` files in `api/`, `ai/` and
  `frontend/` list each part's names.

## Commands

Run from the repo root unless a `cd` is shown. "✓" means it was run on 2026-10-23 and worked.

### api

```bash
cd api && dotnet build                         # ✓ (in the mcr.microsoft.com/dotnet/sdk:8.0 container)
docker build -t sail-api ./api                 # ✓ the deploy image (port 8080)
cd api && dotnet run                           # http://localhost:5102, Swagger at /swagger
cd api && dotnet ef migrations add <Name>      # new migration; applied on next start
```

`dotnet run` was not run directly (no .NET SDK on that machine). The equivalent was ✓: the
`sail-api` image against a fresh `pgvector/pgvector:pg16` container applied all migrations (9 at the time) and
answered `/swagger` and `GET /api/book` with 200. `dotnet ef` was not run (needs the `dotnet-ef`
tool and a DB).

### api.Tests

```bash
dotnet test api.Tests                          # ✗ does not compile, see Pitfalls
```

### frontend

```bash
cd frontend && npm ci                          # ✓
cd frontend && CI=false npm run build          # ✓ same as the Netlify workflow; output in build/
cd frontend && npm start                       # dev server on :3000
cd frontend && CI=true npm test -- --watchAll=false   # ✗ fails, see Pitfalls
```

`npm start` was not run (a long-running dev server; it compiles the same code as the build).

### ai

```bash
cd ai && python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt   # ✓
cd ai && .venv/bin/uvicorn app.main:app --reload --port 8000                     # ✓ GET / → 200
```

Debug endpoints: `GET /debug/db-tags`, `POST /debug/glossary-detect`, `POST /debug/query-rewrite`.
OpenDataLoader runs Java, so the AI service needs a JRE (`ai/Dockerfile` installs `default-jre`).

### benchmark

```bash
cd benchmark && pip install -r requirements.txt
cd benchmark && python generate_dataset_clean.py      # reads data/raw_docs, writes data/output/testset.csv
cd benchmark && python 04_eval_models.py --name <run-name> [--no-hybrid] [--rewrite] [--thinking]
```

Run them from `benchmark/`: the scripts resolve `data/...` and `.env` against the current
directory. Not run: needs the AI service at the hard-coded `http://0.0.0.0:8000`, `GEMINI_API_KEY`
for the generator and `GOOGLE_API_KEY` for the Gemini judge.

### Whole stack

```bash
cp docker-compose.local.example.yml docker-compose.local.yml   # gitignored; fill in the values
docker compose -f docker-compose.local.yml up --build
```

The example validates (`docker compose -f docker-compose.local.example.yml config -q` ✓); a full
`up` was not run (needs real keys). Its services wire to each other (`DATABASE_URL` → `db`,
`MAIN_API_URL=http://api:8080`, `AI_SERVICE_URL=http://ai-service:8000`), and `frontend` sets
`REACT_APP_BASE_URL=http://localhost:8080`, which beats any `frontend/.env`, so a local stack
talks to the local api, not production. `api/` and `ai/` have a `.dockerignore` excluding `.env*`
(and `bin/`/`obj/`, `.venv/`), so their images don't pick up local `.env` values. `frontend` is
not built: it bind-mounts `./frontend` and runs `npm start`, so it does read `frontend/.env` for
every `REACT_APP_*` compose doesn't set.

## Branches and PRs

**Never push to `main`.** All work goes on a `feature/<short-desc>` or `fix/<short-desc>` branch
cut from `main` and lands through a PR to `main` on GitHub (`8ctag8ne/SAIL`). Merging is the
owner's call. The next section explains why: `main` is production.

## CI/CD (`.github/workflows`)

- `deploy-frontend.yml`: every push to `main`/`master` touching `frontend/**` or the workflow file
  itself builds and deploys to Netlify production, so merging a PR that touches either is a
  production deploy. It can
  also be run by hand (`workflow_dispatch`), and its `production-branch` is the branch it runs
  on, so **a manual run from a feature branch deploys that branch to production**. The build gets
  the API URL from the secret `REACT_APP_API_URL` (the `config.ts` fallback).
- `health-check.yml`: cron `0 0,12 * * *` (its comment's "every 5 days" is wrong) curls
  `${RAILWAY_API_URL}/health` so Supabase doesn't auto-pause. Keep `HealthController`'s `/health`
  route working.
- No workflow builds or tests `api/` or `ai/`; they deploy through Railway, not from this repo.

## Conventions

- api layers: `Controllers/` → services → `ApplicationDbContext`. Domain services live in
  `api/Data/Services/{Interfaces,Implementations}`, infrastructure services (files, PDF, email,
  tokens, RAG quota) in `api/Services/{Interfaces,Implementations}`; register new ones in
  `Program.cs`. Entities in `Models/Entities`, DTOs per area in `Models/DTOs/<Area>/`, static mapping
  extension methods in `Mappers/`, filter objects in `Helpers/*QueryObject.cs`.
- Namespaces are mixed: most code is `MilLib.*`, but `Program.cs`, migrations and some DTOs and
  helpers use `api.*`. Follow the neighbouring files in the same folder.
- Rate-limit policies (`AuthRateLimiter`, `AiRateLimiter`, `HealthCheckLimiter`,
  `FeedbackRateLimiter`) are defined in `Program.cs` and applied with `[EnableRateLimiting]`.
- Roles: `User`, `Librarian`, `Admin`, seeded at startup by `RoleHelper.SeedRolesAndAdmin`
  (`Helpers/RoleSeeder.cs`). On a database with no admin it creates user `admin` with a
  hard-coded password: change it on any new environment.
- frontend: API wrappers live in `src/api/`, most going through the shared axios instance in
  `src/api/axios.ts` (it adds the JWT). The exceptions use raw `fetch` with their own token
  handling: `src/api/markdownApi.ts` and the RAG stream in `src/pages/RagSearchPage.tsx`. A change
  to the axios interceptor doesn't reach them. Build new UI from
  `src/components/ui/` and the `theme.ts` tokens, not one-off styles.
- ai: HTTP routes in `app/main.py`, logic in `app/services/` (parsers, chunking strategies behind
  base classes, `rag_service.py`, `llm_service.py`, `query_service.py` with `glossary.json`). Long
  jobs run in-process as `BackgroundTasks`; their status lives in the `ai_tasks` table
  (`task_service.py`). A restart kills in-flight jobs and nothing resets their rows, which stay
  `processing`.

## Pitfalls

- `frontend/.env` was tracked until commit 74e817f, so its old values remain in git history.
  It is gitignored now; never commit a `.env` or print one's contents.
- `api.Tests` does not compile: `UnitTest1.cs` tests a removed `IBookRepository` /
  `MilLib.Repositories` API. (It also targets net9.0, so it needs SDK 9; that is not the compile
  error.) Its `bin/` and `obj/` are committed despite `.gitignore`. Its failure is not caused by
  your change.
- The frontend tests fail: Jest (CRA 5) can't resolve `react-router-dom` v7, and `App.test.tsx` is
  the CRA boilerplate ("learn react"). Check frontend changes with `npm run build`.
- The deploy workflow sets `CI: false` so ESLint warnings don't fail the build; a local build with
  `CI=true` can fail on warnings production ignores.
- `api/.gitignore` ignores `*.csv`, `*.log`, `wwwroot/` and more under `api/`; use `git add -f` when
  such a file must be tracked. Its lines with a trailing `# comment` (`appsettings.*.json`, `*.db`,
  `*.json`) match nothing, since git reads `#` as a comment only at the start of a line. So
  `appsettings.Development.json` is tracked and new `*.json`/`*.db` files under `api/` are not
  ignored: check `git status` before committing.
- Missing JWT settings don't stop the api from starting. Program.cs only logs "Issues with JWT or
  role seeding", roles and the admin aren't seeded, and the first login or authenticated request
  fails. Read that log line on startup.
