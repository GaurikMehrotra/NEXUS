# One-time Supabase database setup for NEXUS (Windows PowerShell 5.1 or 7).
#
# Run from the repository root:   .\scripts\setup-supabase.ps1
#
# It asks for two things: the Session pooler URI from Supabase (Connect ->
# Session pooler) and your Supabase database password (typed hidden). Then it
#   1. generates three random passwords for the NEXUS database roles,
#   2. creates the roles            (infrastructure/postgres/provision-roles.sql),
#   3. enables pgvector             (infrastructure/postgres/enable-pgvector.sql),
#   4. runs the migrations          (alembic upgrade head, as nexus_migrator),
#   5. prints the two database URLs to paste into Render.
# Nothing is written to disk. Safe to re-run: it sets new role passwords each time.

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot

function New-Secret {
    $bytes = [byte[]]::new(32)
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    -join ($bytes | ForEach-Object { $_.ToString('x2') })
}

function Invoke-Checked([string]$what, [scriptblock]$command) {
    & $command
    if ($LASTEXITCODE -ne 0) { throw "$what failed (exit code $LASTEXITCODE). See the message above." }
}

# psql on PATH
if (-not (Get-Command psql -ErrorAction SilentlyContinue)) {
    $pgBin = Get-ChildItem 'C:\Program Files\PostgreSQL\*\bin\psql.exe' -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | Select-Object -First 1
    if (-not $pgBin) { throw 'psql not found. Install it with: winget install PostgreSQL.PostgreSQL.17' }
    $env:Path += ";$($pgBin.DirectoryName)"
}

# Inputs
Write-Host "`nIn Supabase: Connect -> Session pooler -> copy the URI (the [YOUR-PASSWORD] part can stay)." -ForegroundColor Cyan
$uriText = (Read-Host 'Paste the Session pooler URI').Trim().Trim('"')
if ($uriText -notmatch '^postgres(ql)?://(?<user>[^:@/]+)(:[^@]*)?@(?<host>[^:/]+):(?<port>\d+)/') {
    throw 'That does not look like a Supabase URI (postgresql://postgres.<ref>:...@<host>:5432/postgres).'
}
$user = $Matches.user; $poolerHost = $Matches.host; $port = $Matches.port
if ($user -notmatch '^postgres\.(?<ref>[a-z0-9]+)$') {
    throw "Expected the user postgres.<project ref>, got '$user'. Copy the Session pooler URI, not Direct connection."
}
$ref = $Matches.ref
if ($port -ne '5432') { throw "Port is $port. Choose 'Session pooler' (port 5432), not 'Transaction pooler'." }

$secure = Read-Host 'Supabase database password (hidden)' -AsSecureString
$dbPassword = [Runtime.InteropServices.Marshal]::PtrToStringBSTR(
    [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
if (-not $dbPassword) { throw 'No password entered.' }

$migrator = New-Secret; $api = New-Secret; $jobs = New-Secret
$admin = "postgresql://${user}@${poolerHost}:${port}/postgres"

try {
    Push-Location $repo
    $env:PGPASSWORD = $dbPassword

    Write-Host "`n[1/3] Creating the NEXUS database roles..." -ForegroundColor Cyan
    Invoke-Checked 'Creating roles' {
        psql $admin -q -v "migrator_password=$migrator" -v "api_password=$api" -v "jobs_password=$jobs" `
            -f infrastructure/postgres/provision-roles.sql
    }

    Write-Host "`n[2/3] Enabling pgvector..." -ForegroundColor Cyan
    Invoke-Checked 'Enabling pgvector' {
        psql $admin -v ON_ERROR_STOP=1 -f infrastructure/postgres/enable-pgvector.sql
    }
    Remove-Item Env:PGPASSWORD

    Write-Host "`n[3/3] Running the migrations as nexus_migrator..." -ForegroundColor Cyan
    $env:NEXUS_MIGRATION_DATABASE_URL = "postgresql+asyncpg://nexus_migrator.${ref}:${migrator}@${poolerHost}:${port}/postgres"
    Push-Location (Join-Path $repo 'backend')
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        Invoke-Checked 'Migrations' { uv run alembic upgrade head }
        Invoke-Checked 'Checking the migration' { uv run alembic current }
    } else {
        Invoke-Checked 'Migrations' { alembic upgrade head }
        Invoke-Checked 'Checking the migration' { alembic current }
    }
    Pop-Location
}
finally {
    Remove-Item Env:PGPASSWORD, Env:NEXUS_MIGRATION_DATABASE_URL -ErrorAction SilentlyContinue
    Pop-Location -ErrorAction SilentlyContinue
}

Write-Host "`nDone. The line above should end with '0010 (head)'." -ForegroundColor Green
Write-Host "Save these in your password manager now, then paste them into Render (step 4)." -ForegroundColor Yellow
Write-Host "They are shown only once; re-running this script sets new ones.`n" -ForegroundColor Yellow
Write-Host "NEXUS_DATABASE_URL        = postgresql+asyncpg://nexus_api.${ref}:${api}@${poolerHost}:${port}/postgres"
Write-Host "NEXUS_WORKER_DATABASE_URL = postgresql+asyncpg://nexus_jobs.${ref}:${jobs}@${poolerHost}:${port}/postgres"
Write-Host "NEXUS_AUTH_ISSUER         = https://${ref}.supabase.co/auth/v1"
Write-Host "NEXUS_AUTH_JWKS_URL       = https://${ref}.supabase.co/auth/v1/.well-known/jwks.json"
Write-Host "NEXUS_S3_ENDPOINT_URL     = https://${ref}.storage.supabase.co/storage/v1/s3`n"
