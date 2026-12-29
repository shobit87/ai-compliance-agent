# Windows task runner.  Usage:  .\tasks.ps1 install | run | test | lint | check | streamlit | docker
param([Parameter(Position = 0)][string]$Task = "run")

$py = ".\.venv\Scripts\python.exe"

switch ($Task) {
    "install" {
        python -m venv .venv
        & $py -m pip install --upgrade pip
        & $py -m pip install -e ".[dev,prod]"
        if (-not (Test-Path .env)) { Copy-Item .env.example .env }
    }
    "run"       { & $py -m uvicorn ai_compliance_agent.server:app --port 8000 }
    "test"      { & $py -m pytest }
    "lint"      { & $py -m ruff check src tests }
    "check"     { & $py scripts\check_setup.py }
    "streamlit" { & $py -m streamlit run src\ai_compliance_agent\streamlit_app.py }
    "docker"    { docker compose up --build }
    default     { Write-Host "Unknown task '$Task'. Use install, run, test, lint, check, streamlit or docker." }
}
