# Starts Neo4j (Docker Desktop must be running) and the app on http://127.0.0.1:8100
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) { uv venv --python 3.12; uv pip install -r requirements.txt }
docker compose up -d
if ($LASTEXITCODE -ne 0) { Write-Error "Start Docker Desktop first."; exit 1 }
foreach ($i in 1..60) {
  try { Invoke-WebRequest http://127.0.0.1:7474 -UseBasicParsing -TimeoutSec 2 | Out-Null; break } catch { Start-Sleep 2 }
}
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8100
