# Distribution: one-command install and landing page

**Status: planned, not built.** Decided 2026-12-16; to be built later.

## Goal

Developers, students and researchers can install Zogan without cloning the repository, and find it through a
small landing page. A desktop app or setup screen for non-technical users is not part of this plan.

## Decision: publish to PyPI

```bash
uv tool install zogan      # or: pipx install zogan
zogan health
```

(These commands do not work yet.)

Rejected:

- **`npx` wrapper**: a second package to release, needs Node.js, and still has to install the Python package.
- **Install from GitHub only**: a long command that needs Git and follows `main` unless a tag is pinned.

## What blocks it today

The wheel has no model weights. An installed copy does not find `elephant_v2` and falls back to the
general-purpose COCO model.

## Steps

1. **Model download on first run.** In `src/zogan/ai/model_manager.py`, when the default weights are missing,
   fetch `elephant_v2` from a GitHub release into `~/.zogan/models/`.
   - Verify it against `CUSTOM_MODEL_SHA256` before using it; leave no partial file.
   - Say what is being downloaded and that the weights are AGPL-3.0.
   - Offline: keep today's fallback and log a warning.
   - Downloaded, not bundled, so the package stays Apache-2.0.
2. **Publishable package.** Version 0.10.0 and a changelog entry, absolute links and images in the README (PyPI
   cannot resolve relative ones), an install section, and `.github/workflows/release.yml` using PyPI Trusted
   Publishing. Installed users run `zogan` from one folder, which holds `logs/`, `config/device.yaml` and `.env`;
   Linux still needs `libgl1`.
3. **Release.** Check that the name `zogan` is free on PyPI (not yet checked), create the PyPI account, attach the
   weights to a GitHub release, tag. A published version number cannot be reused.
4. **Landing page**, designed after the install works. A private repository deployed with Vercel (GitHub Pages
   needs a paid plan for private repositories), with "Get started" (quick start) and "Install" (the command to
   copy) buttons, linked from this repository.

## How to verify

Install the built wheel into a fresh virtual environment and, from an empty folder, run `zogan health`,
`zogan detect` and `zogan run` on a short video. Run them again offline to confirm the downloaded model is reused.
