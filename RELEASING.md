# Releasing

The owner decides when to release. Stop at the first failure and fix its cause.

## Version

Before 1.0, a breaking change or a new feature raises the minor version and a fix
raises the patch version.

## Prepare, on a branch

```bash
uv run python scripts/bump_version.py X.Y.Z
uv run python scripts/sync_plugins.py
uv sync
```

`bump_version.py` also dates `CITATION.cff` today; run it again if the release
slips. Write the `CHANGELOG.md` section by hand, breaking changes first, with
credit to reporters.

## Check

```bash
uv sync --locked
uv run pytest -q
uv run mypy src && uv run ruff check . && uv run black --check .
uv run pip-audit
uv build
scripts/pre_release_smoke.sh --version X.Y.Z --allow-dirty
uv run python scripts/release_preflight.py --version X.Y.Z --allow-dirty
claude plugin validate .
```

`pre_release_smoke.sh` installs the built wheel in a clean environment and drives
the server over stdio with fake credentials. It catches missing dependencies and
startup failures that `--version` does not.

Open the pull request and wait for CI.

## Publish

After the owner approves and the pull request is merged:

```bash
git checkout main && git pull
uv run python scripts/release_preflight.py --version X.Y.Z
git tag vX.Y.Z && git push origin vX.Y.Z
gh release create vX.Y.Z --title "vX.Y.Z" --notes-file NOTES --latest
```

Publishing the GitHub release starts `publish.yml`, which uploads to PyPI and then
updates the MCP Registry. Both use GitHub's identity token; there are no stored
keys. PyPI needs a trusted publisher for repository `panmorphic/zulipchat-mcp`,
workflow `publish.yml`, environment `pypi`.

The plugin marketplaces read `main`, and the plugins pin the new version, so
between the merge and the PyPI upload a fresh plugin install fails. Tag right
after merging.

## Verify

```bash
uvx --refresh-package zulipchat-mcp zulipchat-mcp --version
curl -s "https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.panmorphic/zulipchat-mcp"
```

Then comment on the issues the release fixes.

If PyPI succeeded and the registry step failed, rerun only the failed job.
