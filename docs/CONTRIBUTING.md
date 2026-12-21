# Contributing to Zogan

Thanks for helping. Zogan is a safety-adjacent system that may one day run unattended next to a village, so the bar
is: tested, honest about what it does, and never failing silently.

## Where help matters most

- **Field data**: Asian elephant footage (day, IR night, thermal) with permission to train on it. Open an issue
  first; never commit footage or images to git.
- **An Apache-2.0 detector backend** to replace Ultralytics ([ROADMAP](ROADMAP.md), Track A). New runtime model code
  goes through `src/zogan/ai/detector.py`.
- **Alert channels**: implement the `Channel` interface in `src/zogan/alerts/channels.py` (see the README), with
  tests that fake the network.
- **Local-language** SMS and voice templates.
- Issues labelled [good first issue](https://github.com/pritesh-4/Project_Zogan/labels/good%20first%20issue).

## Set up

```bash
git clone https://github.com/pritesh-4/Project_Zogan.git && cd Project_Zogan
python -m venv venv && source venv/bin/activate      # Windows: .\venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

## Before you open a pull request

```bash
ruff check .
ruff format --check .        # fix with: ruff format .
mypy                         # type check (settings in pyproject.toml)
pytest --cov=zogan           # CI fails below 75 % coverage
zogan simulate               # risk-engine scenarios, also a CI gate
```

CI runs the same checks on every pull request.

## Rules of the road

- Branch from `main` (`feat/…`, `fix/…`, `docs/…`) and open a pull request; `main` only changes through PRs.
- Add tests for new logic. Tests never open windows, use webcams, reach the network or touch `logs/`:
  `tests/conftest.py` and `zogan.monitoring.test_doubles` give you fakes.
- New settings go in `src/zogan/config/settings.py`; read them as `config.NAME` at call time.
- Keep the docs honest. If something is simulated, untested in the field or tested only against fakes, say so.
- Never commit secrets (`.env`), real locations, subscriber data, footage or new large weights.
- Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/) (`feat(alerts): …`).

By contributing you agree that your contribution is licensed under Apache-2.0 and that you follow the
[Code of Conduct](../CODE_OF_CONDUCT.md).
