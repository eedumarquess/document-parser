# Sobe MongoDB, RabbitMQ e MinIO e abre a API e o worker em dois terminais, com reload ao salvar.
[CmdletBinding()]
param([string]$EnvFile = '.env')

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$uv = if (Get-Command uv -ErrorAction SilentlyContinue) { 'uv' } else { 'python -m uv' }
if (-not (Test-Path $EnvFile)) {
  Write-Host "[start-dev] '$EnvFile' nao existe; usando '.env.example'."
  $EnvFile = '.env.example'
}

$infra = @('compose', 'up', '-d', '--wait', 'mongodb', 'rabbitmq', 'minio')
if (Get-Command docker -ErrorAction SilentlyContinue) {
  & docker @infra
} else {
  & wsl docker @infra
}
if ($LASTEXITCODE -ne 0) { throw 'docker compose up falhou.' }

Invoke-Expression "$uv sync"
if ($LASTEXITCODE -ne 0) { throw 'uv sync falhou. Instale o uv: https://docs.astral.sh/uv/' }

foreach ($service in 'api', 'worker') {
  $command = "`$Host.UI.RawUI.WindowTitle = 'Document Parser $service'; " +
    "$uv run --env-file '$EnvFile' watchfiles document_parser.$service.__main__.main src"
  Start-Process powershell.exe -WorkingDirectory $PSScriptRoot -ArgumentList '-NoExit', '-Command', $command
}

Write-Host '[start-dev] Interface: http://localhost:3000 | API: http://localhost:3000/docs'
Write-Host '[start-dev] RabbitMQ: http://localhost:15672 | MinIO: http://localhost:9001'
