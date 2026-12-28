param(
    [Parameter(Mandatory)][string]$Destination,
    [string]$Trials,
    [string]$Bench
)
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path "$PSScriptRoot/../..").Path
if (Test-Path $Destination) { throw "Use an unused release directory" }
if (!(Test-Path "$repo/apps/workbench-web/dist/index.html")) { throw "Build the writable web client first" }
New-Item -ItemType Directory "$Destination/apps/workbench-web","$Destination/apps/workbench-api" | Out-Null
Copy-Item "$repo/apps/workbench-api/*.py","$repo/apps/workbench-api/*.sql" "$Destination/apps/workbench-api" -Exclude "test*"
Copy-Item "$repo/apps/workbench-web/dist" "$Destination/apps/workbench-web" -Recurse
New-Item -ItemType Directory "$Destination/scripts" | Out-Null
Copy-Item "$repo/scripts/deepseek_ontology.py","$repo/scripts/phase2.py","$repo/scripts/phase3*.py" "$Destination/scripts"
Copy-Item "$repo/apps/workbench-api/requirements.txt" "$Destination/apps/workbench-api"
Copy-Item "$repo/src","$repo/configs" $Destination -Recurse
uv venv --python 3.14 "$Destination/env"
if ($LASTEXITCODE) { throw "venv failed" }
$python = "$Destination/env/Scripts/python.exe"
uv pip install --link-mode copy --python $python -r "$repo/apps/workbench-api/requirements.txt"
if ($LASTEXITCODE) { throw "dependency installation failed" }
if ($Trials) {
    if (!$Bench) { $Bench = "$Destination/bench" }
    & $python -B -X utf8 "$PSScriptRoot/seed.py" $Destination $Trials $Bench
    if ($LASTEXITCODE) { throw "evidence copy failed" }
}
