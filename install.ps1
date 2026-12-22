# Install Zogan and try it, on Windows. Free and open source; needs only an internet connection.
#   powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/pritesh-4/Project_Zogan/main/install.ps1 | iex"
# It installs uv (https://docs.astral.sh/uv/) if missing, then Zogan with its own Python 3.11 and CPU PyTorch in an
# isolated environment, then runs `zogan demo`. Remove it all with: uv tool uninstall zogan
# $env:ZOGAN_SPEC picks what to install, e.g. "zogan==1.0.1" (from PyPI) or a wheel file.
$ErrorActionPreference = "Stop"
$Spec = if ($env:ZOGAN_SPEC) { $env:ZOGAN_SPEC } else { "zogan @ https://github.com/pritesh-4/Project_Zogan/releases/download/v1.0.1/zogan-1.0.1-py3-none-any.whl" }

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Output "==> Installing uv, the Python installer Zogan uses"
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}

Write-Output "==> Installing $Spec (Python 3.11 and CPU PyTorch are downloaded if needed; about 1 GB)"
uv tool install --python 3.11 --torch-backend cpu --force $Spec
if ($LASTEXITCODE -ne 0) { throw "Installing $Spec failed (exit code $LASTEXITCODE)." }
uv tool update-shell | Out-Null

Write-Output "==> Trying it: zogan demo"
& (Join-Path (uv tool dir --bin) "zogan.exe") demo
Write-Output "==> Done. Open a new terminal and run 'zogan' to see every command."
