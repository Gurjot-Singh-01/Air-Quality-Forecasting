#Requires -Version 5.1
<#
    Launch the Streamlit app (P8).

    The app is offline: it reads the committed artefacts under data/app/ and
    reports/final/, and needs no API key and no network. Bound to loopback, because
    the browser preview is on this machine and binding to 0.0.0.0 would make Windows
    Firewall prompt.
#>
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$app = Join-Path $root 'app\streamlit_app.py'

if (-not (Test-Path $app)) {
    Write-Host "The Streamlit app entry point is missing: $app"
    exit 1
}

$python = Join-Path $root '.venv\Scripts\python.exe'
Write-Host '> .venv\Scripts\python.exe -m streamlit run app\streamlit_app.py --server.address 127.0.0.1'
& $python -m streamlit run $app --server.address 127.0.0.1
