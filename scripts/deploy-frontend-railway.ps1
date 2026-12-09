# Deploy Next.js UI only — NEVER `railway up` from repo root for the frontend service.
# Without --path-as-root, Railway uploads the monorepo root and builds the Python API image.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:RAILWAY_CALLER = "skill:use-railway@1.8.0"
$msg = if ($args.Count -gt 0) { $args[0] } else { "MI-LAB frontend Next.js" }
railway up ./frontend --path-as-root --service frontend --environment production --detach -m $msg