$ErrorActionPreference = 'Stop'
& py -3 (Join-Path $PSScriptRoot 'package_windows.py')
if ($LASTEXITCODE -ne 0) { throw 'Gradnja ni uspela.' }
