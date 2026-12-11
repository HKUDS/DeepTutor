# Production docs deployment

`docs.deeptutor.info` serves the Astro/Starlight static build through Cloudflare Workers Static Assets. GitHub Pages serves pull request and fork previews through [the docs workflow](../.github/workflows/docs.yml). An opt-in path can publish those previews to a dedicated Worker instead; see [PR preview Worker setup](#pr-preview-worker-setup).

## Build a release

Use Node.js 22 and run these commands from the repository root. Build from the release tag, with the production origin and root base.

```bash
(
  set -e
  python3 -X utf8 docs/scripts/check_docs.py
  cd docs
  npm ci
  DOCS_SITE=https://docs.deeptutor.info DOCS_BASE=/ DOCS_NOINDEX=0 \
    ASTRO_TELEMETRY_DISABLED=1 npm run build
  cd ..
  DOCS_BASE=/ python3 -X utf8 docs/scripts/check_docs.py dist
)
```

Astro writes the English and Chinese pages and their assets to `docs/dist/`.

## Wrangler configuration and credentials

Production deployment uses [docs/wrangler.toml](./wrangler.toml) (Worker `deeptutor-docs`, Cloudflare Workers Static Assets from `./dist`). Account ID and API token stay out of git and are provided through the `docs-production` GitHub Environment (or your local shell for manual deploys).

| Environment variable | Purpose |
| --- | --- |
| `CLOUDFLARE_API_TOKEN` | Deploy and roll back Workers in the production Cloudflare account. Store it in the `docs-production` GitHub Environment for CD. |
| `CLOUDFLARE_ACCOUNT_ID` | Selects the account that owns the production Worker. Store it in the `docs-production` GitHub Environment for CD. |

## Automatic deployment on Release

[The deploy workflow](../.github/workflows/docs-cd.yml) automatically builds, validates, and deploys `docs/` to Cloudflare Workers whenever a non-draft, non-prerelease GitHub Release is published. It also supports `workflow_dispatch` for docs-only updates. PR checks continue to run in [the docs workflow](../.github/workflows/docs.yml) without Cloudflare credentials.

To migrate the live domain from `docs.deeptutor.info` to `deeptutor.info` once the new landing site launches:

1. Detach `deeptutor.info` from the legacy landing Worker in Cloudflare (keep `eduhub.deeptutor.info` and Email Routing DNS records intact).
2. Update `pattern` in `docs/wrangler.toml` to `deeptutor.info` and set `DOCS_SITE=https://deeptutor.info` in the `docs-production` environment (and `docs/astro.config.mjs`).
3. Add a Cloudflare Zone Redirect Rule: `docs.deeptutor.info/*` → `301 https://deeptutor.info/$1`.

## Deploy and verify

With the confirmed production configuration and credentials, switch to `docs/` and set `WRANGLER_VERSION` to the exact version agreed for production.

```bash
npx --yes --package="wrangler@${WRANGLER_VERSION:?Set the approved Wrangler version}" \
  wrangler deployments list --config wrangler.toml
```

Record the active Worker version ID before deploying.

```bash
npx --yes --package="wrangler@${WRANGLER_VERSION:?Set the approved Wrangler version}" \
  wrangler deploy --config wrangler.toml
```

Record the release tag and the new Worker version ID. Open the English and Chinese home pages, then check a documentation page and its images or styles.

For automatic production deployment, publish a release from a tag that contains the docs and the planned `docs-cd.yml`. Add the workflow to the default branch before using `workflow_dispatch` for docs-only fixes. See [GitHub Actions workflow events](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#release). PR checks and previews continue to use `docs.yml` without Cloudflare credentials.

## Roll back

Restore the recorded previous Worker version in the Cloudflare dashboard, or run the following from `docs/` with the production credentials. Set `PREVIOUS_VERSION_ID` to the known-good Worker version.

```bash
npx --yes --package="wrangler@${WRANGLER_VERSION:?Set the approved Wrangler version}" \
  wrangler rollback "${PREVIOUS_VERSION_ID:?Set the known-good Worker version}" --config wrangler.toml
```

Verify both locales and reload a documentation page to check its assets. If Cloudflare no longer retains the version, rebuild from the last known-good tag and deploy that build using the confirmed production settings.

See the Cloudflare [Static Assets configuration](https://developers.cloudflare.com/workers/static-assets/binding/) and [Workers rollback procedure](https://developers.cloudflare.com/workers/versions-and-deployments/rollbacks/).

## PR preview Worker setup

This integration is opt-in and stays off until someone fills in the settings below and flips the repository variable. Until then pull requests keep using the GitHub Pages previews described in [the docs README](./README.md#pr-previews-github-pages).

The preview Worker is separate from the production `deeptutor-docs` Worker. It holds only built static files under a reserved `pr-<number>` preview namespace, and it must not inherit production bindings, routes, or secrets.

Nothing on the Cloudflare side builds the site. GitHub Actions builds `docs/dist/` in the `Docs` workflow and stores it as an artifact; the preview workflow downloads that artifact and uploads the finished files with `wrangler preview`. The Worker only serves them. Do **not** connect the Worker to a Git repository or enable Workers Builds for it: that would make Cloudflare run the build on its own, which is the path this integration exists to avoid.

### Prerequisite

`.github/workflows/docs-worker-preview.yml` listens for `workflow_run` and a schedule, and both events only fire for workflow files that exist on the **default branch**. The docs site and `docs.yml` live on `feat/public-docs`, which is not the default branch yet, so the preview workflow cannot run at all before the docs branch lands on the default branch. Do the setup below once, then enable it after that merge.

### Values to fill in

Everything here is a placeholder today: the workflows read these names, but none of them exists in the repository or the Cloudflare account.

| Setting | Where | What to fill in |
| --- | --- | --- |
| `docs-preview` | GitHub → Settings → Environments | The environment name. Create it, then add the three variables and one secret below to it. Restrict **Deployment branches** to the default branch. |
| `DOCS_PREVIEW_WORKER` | `docs-preview` environment variable | The dedicated assets-only Worker name, for example `deeptutor-docs-preview`. Must not be `deeptutor-docs`. |
| `DOCS_PREVIEW_ACCOUNT_ID` | `docs-preview` environment variable | The Cloudflare account ID that owns that Worker. Use a preview account if the production account is not appropriate. |
| `DOCS_PREVIEW_COMPATIBILITY_DATE` | `docs-preview` environment variable | A `YYYY-MM-DD` date for the preview Worker, at or after the Workers runtime date the build needs. |
| `DOCS_PREVIEW_API_TOKEN` | `docs-preview` environment secret | A Workers API token that can edit Workers **in that account only**. It is used to publish, list, and delete previews, so a production deploy token with more scope is the wrong value. |
| `DOCS_WORKER_PREVIEWS` | GitHub → Settings → Secrets and variables → Actions → Variables | The repository variable. Set it to `true` only after every row above is in place; any other value and unset both mean "use GitHub Pages". |

The Worker name does not have to exist beforehand: a Preview can be created for a Worker that has never been deployed, and the workflow's upload creates it on first use. Just keep the name reserved for this purpose, because the `pr-<number>` previews under it are what the cleanup job tracks. If you follow Cloudflare's [Worker Previews guide](https://developers.cloudflare.com/workers/previews/get-started/), stop before the Workers Builds section: connecting the repository there hands the build to Cloudflare, and the upload step here replaces it.

### Enable and check

1. Fill in the table above, keeping `DOCS_WORKER_PREVIEWS` unset for now. There is nothing to build or deploy by hand: the first pull-request build creates the Worker and its first Preview.
2. Merge this branch into the default branch so the workflow file is available there.
3. Confirm the token can reach the account before turning anything on:

```bash
curl -s -H "Authorization: Bearer $DOCS_PREVIEW_API_TOKEN" \
  "https://api.cloudflare.com/client/v4/accounts/$DOCS_PREVIEW_ACCOUNT_ID/workers/scripts"
```

A successful response has `"success": true`. An authentication or permission error here means the token or account ID is wrong; fix that before enabling anything. Listing the previews for a specific Worker is not a useful check before the first build, because the Worker does not exist yet.

4. Set `DOCS_WORKER_PREVIEWS=true` and open or push to a docs pull request from a fork with Pages disabled.
5. Follow the [fork preview acceptance checks](README.md#upstream-worker-previews-for-docs-prs), including updating the preview twice, comparing against the previous revision, and verifying removal of the preview and its revision URLs.

### Turn it off

The manual entry point only acts on closed pull requests: dispatching **Docs Worker preview** with a `pr` number cleans up that closed PR, and dispatching it with the input empty sweeps every `pr-<number>` preview under the Worker and cleans up the closed ones. Previews belonging to pull requests that are still open are left alone, so close those pull requests first, or delete their previews by hand.

1. Close or merge the pull requests that still have previews, then dispatch **Docs Worker preview** once with an empty `pr` input and confirm the `pr-<number>` previews are gone.
2. Set `DOCS_WORKER_PREVIEWS` to `false`. Pull requests fall back to the GitHub Pages preview on the next build.
3. Only then delete the `docs-preview` environment and revoke `DOCS_PREVIEW_API_TOKEN`. Deleting the token first leaves any remaining previews with nothing able to remove them.
