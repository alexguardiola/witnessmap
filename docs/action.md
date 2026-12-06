# Run Witnessmap on a schedule with GitHub Actions

The action in this repository generates the map, writes the numbers to the job summary, builds the site and, if you
ask for it, keeps one issue up to date with the open drift and what to change.

Status: the action is checked for syntax in this repository's CI and its steps are the same commands the test suite
runs, but it has not yet been exercised from a second repository. Pin it to a commit and read the first run's log.

```yaml
name: Map
on:
  schedule: [{cron: "30 6 * * 1-5"}]
  push: {branches: [main]}
  workflow_dispatch:
permissions:
  contents: read
  issues: write          # only for drift-issue

jobs:
  map:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@<commit>            # the repository that holds witnessmap.yaml and the exports
      - id: map
        uses: alexguardiola/witnessmap@<commit>
        with:
          config: witnessmap.yaml
          strict: "false"                          # "true" fails the job on open drift
          drift-issue: "true"
          github-token: ${{ github.token }}
      - uses: actions/upload-pages-artifact@<commit>   # optional: publish the site and report.html with Pages
        with:
          path: ${{ steps.map.outputs.site-path }}
```

Outputs: `exit-code`, `open-drift`, `fact-pct`, `explained-pct`, `site-path`.

The job fails when the model is rejected (exit 3: schema, invariants or the secrets gate; nothing is published), when
a source failed (exit 2) and, with `strict`, when there is open drift (exit 1).

## Before you run it on pull requests

The action reads what `witnessmap.yaml` points at, with the permissions of the job, and a pull request can change
that file. By default it runs `generate --confine "$GITHUB_WORKSPACE"`: a path, a glob or a link that leads outside
the checkout fails its source and nothing is published. Set `confine: "false"` only when the config has to read
files elsewhere on the runner. Confinement limits which files are read; it is not a sandbox. Run the action on
`pull_request`, not `pull_request_target`, for changes from forks, give that job no secrets and no write
permissions, and do not run it for untrusted pull requests on self-hosted runners. The drift issue is for the scheduled run on your default
branch.

## Where the inputs come from

Witnessmap reads saved files. The schedule that refreshes them is yours: a step before the action that runs, with
credentials you control, commands such as `crontab -l`, `kubectl get ... -o yaml`, `terraform show -json`,
`hubble observe -o json` or a `curl` to your tracing backend, and writes the result where `witnessmap.yaml` expects it.
Keep those credentials read-only and out of the files you commit.

## Letting an agent propose the fixes

`witnessmap suggest --json` lists, for every open drift entry, the edit to `witnessmap.yaml` and whether it is the
single right one (`"choice": "exact"`) or a decision (`"choice": "choose"`). An agent can apply the exact ones on a
branch and open a pull request; a second workflow that runs this action with `strict: "true"` on pull requests is the
judge. The agent proposes, the deterministic run decides, a person merges.
