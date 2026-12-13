$ErrorActionPreference='Stop'
$studioRoot=$PSScriptRoot
$studioPython=Join-Path $studioRoot '.venv\Scripts\pythonw.exe'
if (!(Test-Path -LiteralPath $studioPython)) {
    throw 'Please run setup.ps1 first.'
}
Start-Process -FilePath $studioPython -ArgumentList ('"'+(Join-Path $studioRoot 'run_studio.py')+'"') -WorkingDirectory $studioRoot -WindowStyle Hidden
