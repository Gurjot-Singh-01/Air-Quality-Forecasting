#Requires -Version 5.1
<#
    Create the virtual environment and install the pinned dependencies.
    No administrator rights are needed; nothing outside this folder is touched.
#>
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $root '.venv\Scripts\python.exe'

if (-not (Test-Path $python)) {
    Write-Host '> python -m venv .venv'
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'venv creation failed' }
}

Write-Host '> .venv\Scripts\python.exe -m pip install --upgrade pip'
& $python -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw 'pip upgrade failed' }

Write-Host '> .venv\Scripts\python.exe -m pip install -r requirements.txt'
& $python -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'dependency installation failed' }

# Editable install so `python -m airquality` and the `airquality` script work
# without setting PYTHONPATH. Dependencies are already pinned above.
Write-Host '> .venv\Scripts\python.exe -m pip install -e . --no-deps'
& $python -m pip install -e . --no-deps
if ($LASTEXITCODE -ne 0) { throw 'editable install failed' }

Write-Host ''
Write-Host 'Done. Next:'
Write-Host '  .\.venv\Scripts\Activate.ps1'
Write-Host '  python -m airquality validate'
Write-Host '  python -m pytest -q'
