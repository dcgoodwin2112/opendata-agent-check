# A local DKAN to run the tool against

A DKAN 4 site of its own under ddev, loaded with the sample federal catalogue (`tools/fed_sample.py`: an invented department, 20 datasets, one for each edge case). Loopback only. It pulls packages with Composer.

## Site

In a new directory beside this repository (here `../oac-dkan`):

```bash
ddev config --project-name=oac-dkan --project-type=drupal11 --docroot=docroot --php-version=8.3 --database=mysql:8.0
ddev start
```

`composer.json`: `drupal/core-recommended` ^11.1, `drupal/core-composer-scaffold` (web root `docroot/`), `drupal/dkan` ^4.1.1, `drush/drush` ^13.7, `npm-asset/select2` (repository `https://asset-packagist.org`, with `oomphinc/composer-installers-extender`), and `drupal/dkan_mcp_server`. Its release 1.0.0-alpha7 asks for a version of `mcp/sdk` that Composer blocks for a security advisory; until a newer release, take the `1.0.x` branch (`"drupal/dkan_mcp_server": "1.0.x-dev"`, with a `vcs` repository at `https://git.drupalcode.org/project/dkan_mcp_server.git`).

```bash
ddev composer install
ddev drush site:install standard --account-name=admin -y
ddev drush en -y dkan dkan_common dkan_datastore dkan_metastore dkan_harvest dkan_mcp_server dkan_query_tools
```

## Sample

```bash
python3 tools/dkan_fed_sample.py ../oac-dkan https://oac-dkan.ddev.site            # --replace to load again
```

It writes the public datasets' files under the site's public files and the catalogue in `oac-sample/` beside `docroot` (not served; the non-public dataset's file is written nowhere a visitor can read), makes the 18 data dictionaries, harvests the catalogue, runs the import queues, archives the non-public dataset, and installs `oac_test`: a module of two pages (a home page an anonymous visitor can read, and `/dataset/ID` rendered on the server; the site has no front end). No password is used: every step is a `ddev drush` command.

DKAN's dataset schema takes a publisher's `subOrganizationOf` as a name, where DCAT-US 1.1 takes an organisation. Neither form is valid to both, so the loader leaves the parent out.

## Run

```bash
opendata-agent-check check https://oac-dkan.ddev.site/ --allow-private --ca-file "$(mkcert -CAROOT)/rootCA.pem" \
  --interval 0.2 --sample 19 --max-requests 300 --validate --out results
```

Expected of the sample as loaded (each a seeded case, named in `manifest.json` beside the files): 18 of 19 with a licence, 17 of 19 with a dictionary link, 18 of 19 with a distribution, 18 of 21 distributions in the datastore.

## States

`tools/dkan_state.py` changes one thing at a time, so that two runs differ by a known change:

```bash
python3 tools/dkan_state.py ../oac-dkan robots=closed-api llms=off api-link=off json-ld=off
opendata-agent-check check ... --out before
opendata-agent-check suggest before --platform dkan --base-path / --out drafts
python3 tools/dkan_state.py ../oac-dkan robots=closed-api robots=drafts/robots-draft.txt llms=drafts/llms-draft.txt api-link=on json-ld=on
opendata-agent-check check ... --out after
opendata-agent-check compare before after
```

`robots=closed-api` adds the `Disallow: /api/` a stock CKAN ships, so the first run stops at the API and `suggest` has lines to draft. The script's own help lists every state.

## DCAT-US 3.0

`drupal/dkan_dcatus3_bridge` (^1.0) makes a DCAT-US 3.0 catalogue of the site's 1.1 metadata, without changing what is stored. Add it with Composer and enable it; then `dcat=3.0` serves it at `/data.json` (1.1 moves to `/v1-1-data.json`) and `dcat=1.1` puts DKAN's own back:

```bash
python3 tools/dkan_state.py ../oac-dkan dcat=3.0
```

On 12 December 2026, with release 1.0.5 and the sample as loaded: the catalogue declares `https://resources.data.gov/dcat-us/3.0.0`, and all 19 datasets are valid against the 3.0 schema (`--validate`). The other catalogue checks read the 3.0 form and find what they find in 1.1.

## What the states cover

What to run in which state, and what each run should find: [test-plan.md](test-plan.md).

`--clean` on either loader loads the sample without its edge cases, for the run in which the checks they fail pass. `tools/coverage_table.py RUN_DIR ...` reads a set of runs and lists the checks that never passed or never failed in any of them.

Ten runs of the two sites on 12 December 2026 (as loaded, API closed, after `suggest`'s drafts, with MCP, clean): every check passed in one of them but three, which no state of either platform passes: `access.markdown`, `api.error-names-columns`, `mcp.error-names-columns`. Thirty-two checks failed in none: a working install does not fail them. Their failing cases are the loopback fixtures' (`tests/`), not these sites'.

## MCP server

The module's endpoint is `/mcp`; a visitor needs the permission `access mcp server`. Over stdio, `drush mcp:server ACCOUNT` runs the server as that account. Give either to an account that holds no write permission of the module's: here the anonymous role for the endpoint, and an account `mcp_reader` whose one role holds that permission alone. Run from the site's directory, so that `ddev` finds it:

```bash
opendata-agent-check check https://oac-dkan.ddev.site/ ... --mcp https://oac-dkan.ddev.site/mcp --profile dkan_mcp_server
opendata-agent-check check https://oac-dkan.ddev.site/ ... --mcp-command ddev --mcp-arg drush --mcp-arg mcp:server --mcp-arg mcp_reader --profile dkan_mcp_server
```

Remove the site with `ddev delete -O oac-dkan`.
