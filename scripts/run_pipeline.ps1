#Requires -Version 5.1
<#
    End-to-end pipeline. A stub until P4, when the vertical slice works:
    collect -> clean -> features -> forecast -> figures.
#>
$ErrorActionPreference = 'Stop'

Write-Host 'run_pipeline.ps1 is not implemented yet.'
Write-Host 'P4 is the phase that makes `python -m airquality forecast` produce a real 24-hour'
Write-Host 'forecast from raw data. Until then this script deliberately does nothing.'
exit 1
