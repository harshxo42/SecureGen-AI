$ErrorActionPreference = "Continue"
Write-Host "=== 1. Gitleaks Secret Scan (Tracked Git History & Staged Files) ==="
git ls-files .env --error-unmatch 2>$null
if ($LASTEXITCODE -eq 0) {
    Write-Error ".env is tracked by Git! Aborting."
    exit 1
}
docker run --rm -w /repo -v "${PWD}:/repo:ro" zricethezav/gitleaks:latest git . --config .gitleaks.toml --no-banner --redact
$glGitExit = $LASTEXITCODE

Write-Host "=== 1b. Gitleaks Working-Tree Scan (Excluding gitignored local .env) ==="
docker run --rm -w /repo -v "${PWD}:/repo:ro" zricethezav/gitleaks:latest dir . --config .gitleaks.toml --no-banner --redact
$glDirExit = $LASTEXITCODE

Write-Host "=== 2. Python Dependency Scan (pip-audit) ==="
docker run --rm -v "${PWD}/backend:/work:ro" python:3.12-slim sh -c "pip install --no-cache-dir -q --upgrade pip pip-audit && pip-audit -r /work/requirements.txt"
$pipExit = $LASTEXITCODE

Write-Host "=== 3. Frontend Dependency Scan (npm audit) ==="
npm --prefix frontend audit --audit-level=high
$npmExit = $LASTEXITCODE

Write-Host "=== 4. Trivy Container Scans (CRITICAL ignore-unfixed) ==="
docker run --rm -v "//var/run/docker.sock:/var/run/docker.sock" aquasec/trivy:latest image --severity CRITICAL --ignore-unfixed --exit-code 1 securegenai-backend:latest
$trivyBeExit = $LASTEXITCODE
docker run --rm -v "//var/run/docker.sock:/var/run/docker.sock" aquasec/trivy:latest image --severity CRITICAL --ignore-unfixed --exit-code 1 securegenai-frontend:latest
$trivyFeExit = $LASTEXITCODE

Write-Host "Summary exits: gitleaks-git=$glGitExit gitleaks-dir=$glDirExit pip-audit=$pipExit npm-audit=$npmExit trivy-backend=$trivyBeExit trivy-frontend=$trivyFeExit"
if ($glGitExit -ne 0 -or $glDirExit -ne 0 -or $pipExit -ne 0 -or $npmExit -ne 0 -or $trivyBeExit -ne 0 -or $trivyFeExit -ne 0) {
    exit 1
}
exit 0
