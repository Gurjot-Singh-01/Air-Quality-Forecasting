#Requires -Version 5.1
<#
    Launch the Streamlit app. A stub until P8 builds app/streamlit_app.py.
#>
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$app = Join-Path $root 'app\streamlit_app.py'

if (-not (Test-Path $app)) {
    Write-Host 'The Streamlit app does not exist yet: it is built in P8.'
    Write-Host "Expected entry point: $app"
    exit 1
}

$python = Join-Path $root '.venv\Scripts\python.exe'
Write-Host '> .venv\Scripts\python.exe -m streamlit run app\streamlit_app.py'
& $python -m streamlit run $app
