# 3. Run, deploy and roll back

## Run it locally

Easiest is Docker:

```sh
docker compose up --build
```

Then open http://localhost:8000. Postgres is on host port 5433.

Without Docker you need Postgres 16, Python 3.12 and Node 22. The steps, plus how to set
up your own Google and Microsoft sign-in apps for local use, are in the
[README, Run it yourself](../../README.md#run-it-yourself).

## Run the tests

```sh
cd backend
export TEST_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/access_dashboard_test
pytest
```

The tests use a normal database role, not a superuser, so RLS is really tested. The
most important ones are the isolation tests (`test_rls.py`, `test_pentest_isolation.py`):
company A must never see company B.

To run one file or one test while fixing: `pytest tests/test_saml.py -k name`.

## How a change goes live

1. Work on a branch, open a pull request on GitHub.
2. CI runs: backend tests, frontend build, Docker build. All must be green.
3. Merge to `main`.
4. Render auto-deploys `main` to `tenant-access-dashboard`. This is on (checked
   2026-11-28). You do not need to deploy by hand.
5. On start, `start.sh` runs the preflight check and then migrations if needed.
6. Changes in `cloudflare/edge/` deploy by themselves through Cloudflare Workers Builds.

After a deploy, the edge Worker may serve the old public pages for one more visit. The
visit after that gets the new copy.

### Commit and merge habits

- Plain commit messages that say what changed.
- No AI attribution lines (no `Co-Authored-By: Claude` or similar) in commits. When
  squash-merging on GitHub, check the generated message does not add one.
- Merge pull requests that are ready and green. Henrik gave a standing OK for this on
  2026-11-07.

### Writing a migration

Migrations must keep the previous version of the app working, because a rollback runs
the old code on the new database:

- Add tables, columns with defaults, and enum values.
- Rename or drop only in a later release, after nothing uses the old name.
- Number the file after the last one (`039_...` after `038_ended_sessions`).
- A new tenant table needs RLS turned on and forced, and a policy on `tenant_id`. Copy
  an existing migration. `test_rls.py` checks this for every table with a `tenant_id`.
- If possible, deploy a migration while you can watch the Render deploy log.

## Check that a deploy worked

- Render dashboard, `tenant-access-dashboard`, **Events**: the deploy says live.
- Logs: look for `start.sh: starting the server` and no traceback after it.
- `https://tenantaccess.me/health/db` returns OK (it checks the database; plain `/health`
  only says the server is up).
- Sign in, open Overview. If you changed sign-in or apps, open Grafana through the
  dashboard too.

## Roll back

1. Render dashboard, `tenant-access-dashboard`, **Events**, find the last good deploy,
   **Rollback**.
2. **Rollback turns auto-deploy off** on Render. Turn it back on under Settings once the
   fix is merged, or the next merge will not go live.
3. Versions from 2026-11-03 on start fine on a newer database. If an older version
   stops with `Can't locate revision`, see the runbook
   [Deploy migrated, then the app will not start](04-runbooks.md#deploy-migrated-then-the-app-will-not-start).
4. Rolling back to a version before `037_ai_request_app` (December 2026): first reject the
   waiting requests under AI tools. The older code treats every waiting request as
   "deactivate this person", also one that asked to give access to an app.
5. Fix forward with a new pull request rather than reverting migrations.

For the edge Worker, the quickest rollback is to remove its routes in Cloudflare.
Render serves the same pages itself.

## Back up the database

Neon's free plan only keeps a short restore window. Before anything risky (a big
migration, a data fix by hand), take a dump with the owner connection:

```sh
pg_dump "$MIGRATION_DATABASE_URL" -Fc -f tenant-access-YYYY-MM-DD.dump
```

Keep the dump off the repo and somewhere private. It contains personal data.
