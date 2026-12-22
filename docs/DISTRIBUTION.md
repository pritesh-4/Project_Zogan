# Distribution: one-command install

**Status: built** (0.10.0). The installers use the wheel on the GitHub release, so they work without PyPI. `uvx zogan`
and `pip install zogan` work once the owner has done the [one-time PyPI setup](#one-time-pypi-setup-owner-only). The
landing page is live at <https://zogan-landing.vercel.app/> (its own repository).

## What a new user runs

```bash
# Linux / macOS
curl -LsSf https://raw.githubusercontent.com/pritesh-4/Project_Zogan/main/install.sh | sh
# Windows (PowerShell)
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/pritesh-4/Project_Zogan/main/install.ps1 | iex"
# Already have uv
uvx zogan demo
```

The installers get [uv](https://docs.astral.sh/uv/) if it is missing, install Zogan into its own environment with
Python 3.11 and CPU PyTorch (`uv tool install --python 3.11 --torch-backend cpu`, about 1 GB), then run
`zogan demo`. Everything is free: PyPI, GitHub Releases and uv. `uv tool uninstall zogan` removes it.

`zogan demo` checks the requirements, gets the model, detects the elephant in a bundled sample photo and runs the
whole pipeline on a generated clip (tracking, a drawn VILLAGE zone, risk, alerts logged only in `zogan-demo/`).
It exits 0 when all four steps pass.

## Decisions

- **PyPI + uv, not an npm/npx wrapper.** `uvx zogan` is the Python equivalent of `npx`. An npm package would need
  Node.js and would still have to install Python, PyTorch and OpenCV underneath; it would be a second package to
  release with nothing gained.
- **The model is downloaded, not bundled.** The wheel stays small and Apache-2.0. On first use an installed copy
  fetches `elephant_v2.pt` (AGPL-3.0 weights) from the GitHub release of its own version (`MODEL_DOWNLOAD_URL`) into
  `~/.zogan/models/`, keeps it only if it matches `CUSTOM_MODEL_SHA256`, and reuses it offline afterwards. It is
  never downloaded when `CUSTOM_MODEL_PATH` points elsewhere. The person model for privacy blurring (`yolo26n.pt`)
  is fetched the same way (`PRIVACY_PERSON_MODEL_URL`, `PRIVACY_PERSON_MODEL_SHA256`).
- **CPU PyTorch by default.** On Linux the default PyPI PyTorch is the ~2.5 GB CUDA build; `--torch-backend cpu`
  gets the CPU one. A GPU user can install with `--torch-backend auto`.
- Installed users run `zogan` from one folder, which holds `logs/`, `config/device.yaml` and `.env`. Linux needs
  `libgl1 libglib2.0-0` for OpenCV; the shell installer says so.

## Releasing a version

`.github/workflows/release.yml` runs on a tag `vX.Y.Z` that matches `pyproject.toml`, `src/zogan/__init__.py`
(and `CITATION.cff`, and the wheel address in `install.sh` and `install.ps1`; `tests/test_release_version.py` checks
that they agree):

1. builds the wheel and sdist, `twine check`s them, and runs `zogan demo` from the built wheel in a clean folder;
2. creates the GitHub release with the wheel, `elephant_v2.pt` and `yolo26n.pt` (notes from `docs/releases/vX.Y.Z.md` if it
   exists, else generated);
3. publishes to PyPI with Trusted Publishing.

The GitHub release goes first, so a version is never installable before its model can be downloaded. A version
number published to PyPI can never be reused.

### One-time PyPI setup (owner only)

1. Create an account at <https://pypi.org/account/register/> and turn on two-factor authentication.
2. Go to <https://pypi.org/manage/account/publishing/> → **Add a new pending publisher**:
   PyPI project name `zogan`, owner `pritesh-4`, repository `Project_Zogan`, workflow `release.yml`,
   environment `pypi`.
3. On GitHub: **Settings → Environments → New environment** named `pypi` (optionally require your approval).
4. Tag and push: `git tag vX.Y.Z && git push origin vX.Y.Z`.

If a tag was pushed before steps 1–3, the release workflow still creates the GitHub release (with the model the
first run downloads), and only its `pypi` job fails. Finish steps 1–3, then open that run under **Actions** and
press **Re-run failed jobs**. Do this for 1.0.1 or later only: re-running the failed 1.0.0 run would publish the bugs
that 1.0.1 fixes.

## How to verify a build locally

```bash
uv build --out-dir dist-test
UV_TOOL_DIR=/tmp/zt UV_TOOL_BIN_DIR=/tmp/zt/bin uv tool install --python 3.11 --torch-backend cpu dist-test/zogan-*.whl
mkdir /tmp/empty && cd /tmp/empty && /tmp/zt/bin/zogan demo
```

0.10.0 was checked this way on Windows (Python 3.11, PyTorch 2.16 CPU): the model downloaded and verified, and all
four demo steps passed.
