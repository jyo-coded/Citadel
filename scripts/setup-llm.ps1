<#
.SYNOPSIS
  Picks, downloads and checks the evaluation model that fits this laptop's GPU.

.DESCRIPTION
  Detects GPU memory with nvidia-smi, chooses the largest Qwen2.5-Coder model and context window
  that fit entirely in VRAM (partial CPU offload is 5-20x slower), pulls it with Ollama and prints
  the settings for .env.

  Fairness: every laptop that runs FINAL evaluations for one event must run the same model.
  Citadel pins the model digest at the first final evaluation and only lets matching laptops
  take the rest, so pick one tier for all evaluator laptops (the smallest GPU decides).

.EXAMPLE
  .\scripts\setup-llm.ps1
  .\scripts\setup-llm.ps1 -VramMB 4096 -NoPull
#>
param(
  [int]$VramMB = -1,
  [switch]$NoPull,
  [string]$OllamaUrl = "http://127.0.0.1:11434"
)
$ErrorActionPreference = "Stop"

function Get-VramMB {
  $smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
  if (-not $smi) { return 0 }
  $out = & nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>$null | Select-Object -First 1
  if ($out -match '^\s*(\d+)') { return [int]$Matches[1] }
  return 0
}

# Minimum VRAM (MiB), model, context window, note. Sizes are Q4_K_M weights plus KV cache.
$tiers = @(
  @{ Min = 22000; Model = "qwen2.5-coder:32b";  Ctx = 8192;  Note = "24 GB class GPU" },
  @{ Min = 14000; Model = "qwen2.5-coder:14b";  Ctx = 16384; Note = "16 GB class GPU" },
  @{ Min = 11000; Model = "qwen2.5-coder:14b";  Ctx = 8192;  Note = "12 GB class GPU" },
  @{ Min = 7500;  Model = "qwen2.5-coder:7b";   Ctx = 16384; Note = "8 GB class GPU" },
  @{ Min = 5500;  Model = "qwen2.5-coder:3b";   Ctx = 16384; Note = "6 GB class GPU" },
  @{ Min = 3500;  Model = "qwen2.5-coder:3b";   Ctx = 8192;  Note = "4 GB class GPU (for example RTX 3050 laptop)" },
  @{ Min = 0;     Model = "qwen2.5-coder:1.5b"; Ctx = 8192;  Note = "No usable GPU: runs on CPU, use quick depth" }
)

if ($VramMB -lt 0) { $VramMB = Get-VramMB }
$tier = $tiers | Where-Object { $VramMB -ge $_.Min } | Select-Object -First 1
Write-Host ""
Write-Host ("GPU memory : {0} MiB" -f $VramMB)
Write-Host ("Model tier : {0}, context {1} tokens ({2})" -f $tier.Model, $tier.Ctx, $tier.Note)

if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
  Write-Host ""
  Write-Host "Ollama is not installed. Install it from https://ollama.com/download and run this script again." -ForegroundColor Yellow
  exit 1
}
try {
  $version = (Invoke-RestMethod -Uri "$OllamaUrl/api/version" -TimeoutSec 5).version
  Write-Host ("Ollama     : {0} at {1}" -f $version, $OllamaUrl)
} catch {
  Write-Host "Ollama is installed but not running. Start the Ollama app and run this script again." -ForegroundColor Yellow
  exit 1
}

if (-not $NoPull) {
  Write-Host ""
  Write-Host "Downloading $($tier.Model) (once; later runs reuse it)..."
  & ollama pull $tier.Model
  if ($LASTEXITCODE -ne 0) { throw "ollama pull failed" }
}

$digest = ""
try {
  $models = (Invoke-RestMethod -Uri "$OllamaUrl/api/tags" -TimeoutSec 10).models
  $digest = ($models | Where-Object { $_.name -eq $tier.Model } | Select-Object -First 1).digest
} catch { }

Write-Host ""
Write-Host "Add these lines to .env (production) or backend\.env (development):" -ForegroundColor Cyan
Write-Host "  CITADEL_LLM_MODEL=$($tier.Model)"
Write-Host "  CITADEL_LLM_NUM_CTX=$($tier.Ctx)"
if ($digest) { Write-Host ("Model digest: {0}  (every evaluator laptop must show the same digest)" -f $digest.Substring(0, 12)) }
Write-Host ""
Write-Host "Recommended for small GPUs (then restart Ollama):"
Write-Host '  setx OLLAMA_FLASH_ATTENTION 1'
Write-Host '  setx OLLAMA_KV_CACHE_TYPE q8_0'
Write-Host ""
Write-Host "Check speed on this laptop:  python -m app.cli llm-check   and   python -m app.cli llm-bench --repo <a git repo>"
