# Contributing to Nabla

Thank you for your interest in Nabla. This page explains how a change gets in, what we ask of every commit, and how to build and test the project.

## How a pull request gets merged

This repository is a published copy of the maintainers' development repository. Every commit on `main` here is written by a sync that replaces the whole tree with the latest reviewed state, so pull requests are not merged on GitHub.

1. Open a pull request against `main` as usual. The `ci` workflow runs the guards, the Python suite and the builds of the web app and the chat engine on GitHub-hosted runners.
2. A maintainer reviews it here. When it is accepted, the maintainer brings the commits into the development repository with your authorship and sign-off intact, and the change goes through the same review and tests as every other change.
3. The next sync publishes the change. The maintainer then closes your pull request with a link to the sync commit that contains it.

Please keep a pull request to one topic. Smaller pull requests are reviewed and brought in faster.

## Developer Certificate of Origin

Every commit must carry a `Signed-off-by` line. By adding it you certify the [Developer Certificate of Origin 1.1](https://developercertificate.org/): you wrote the change or otherwise have the right to submit it under the project's license (Apache License 2.0, see `LICENSE`).

```bash
git commit -s -m "Short English title"
```

The name and email in the line must match the commit author. A pull request whose commits are not signed off cannot be brought in. To sign off commits you already made, run `git rebase --signoff main` and push the branch again.

## Code from other projects

Only code under a permissive license (for example MIT or Apache-2.0) can come in, and it needs its attribution in the same pull request: an entry in `THIRD_PARTY_LICENSES.md`, a paragraph in `NOTICE`, and a header comment in the file that names the source, the license and what was changed. Code under copyleft licenses (GPL, AGPL) or with an unknown license cannot be accepted, and neither can the names or logos of other products in the interface.

## Set up

You need Python 3.11 or newer, Node.js 26.13.1 (the version the chat engine runs on), pnpm (`npm install -g pnpm`) and Git.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .\.venv\Scripts\activate
pip install -e .
pip install -r requirements-dev.txt
npm --prefix frontend ci
pnpm -C runtime install --frozen-lockfile
node runtime/apps/server/scripts/cli.ts build
```

[Run](docs/guide/development.md#run) starts the server and the web app from here.

## Test

```bash
python -m pytest -q -n 4 -m "not serial"   # the suite on four workers
python -m pytest -q -m serial              # then the tests that need the machine to themselves
npm --prefix frontend run build            # the web app builds
```

The suite is mocked: it needs no network, no database and no agent accounts. If you change what a screen shows, also update the guide in `docs/guide/` that describes it.

## Style

- Commit titles are short English phrases (about 60 characters).
- Tracked files use LF line endings.
- Never commit API keys, tokens, session cookies or other credentials, not even in tests. Build test values that look like keys at run time.

## Security issues

Do not open a public issue for a vulnerability. See `SECURITY.md`.
