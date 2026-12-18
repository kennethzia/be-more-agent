# =========================================================================
#  Be More Agent - Windows setup (development counterpart of setup.sh)
#  Usage (from the project folder):
#     powershell -ExecutionPolicy Bypass -File .\setup_windows.ps1
#  Puts binaries in the same relative paths the Pi uses, so agent.py and
#  config.json work unchanged on both machines.
# =========================================================================
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # makes Invoke-WebRequest much faster
Set-Location $PSScriptRoot

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Yellow }
function Download($url, $out) {
    if (Test-Path $out) { Write-Host "   exists: $out"; return }
    Write-Host "   downloading $url"
    $tmp = "$out.part"
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $tmp
    Move-Item $tmp $out
}
function ExtractZipTo($zipUrl, $marker, $destDir) {
    # Extract a zip into a temp folder, then copy the folder containing $marker into $destDir
    $tmpDir = Join-Path $env:TEMP ("bma_" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force $tmpDir | Out-Null
    $zip = Join-Path $tmpDir "pkg.zip"
    Write-Host "   downloading $zipUrl"
    Invoke-WebRequest -UseBasicParsing -Uri $zipUrl -OutFile $zip
    Expand-Archive -Path $zip -DestinationPath (Join-Path $tmpDir "x") -Force
    $found = Get-ChildItem -Path (Join-Path $tmpDir "x") -Recurse -Filter $marker | Select-Object -First 1
    if (-not $found) { throw "Could not find $marker in $zipUrl" }
    New-Item -ItemType Directory -Force $destDir | Out-Null
    Copy-Item -Path (Join-Path $found.DirectoryName "*") -Destination $destDir -Recurse -Force
    Remove-Item -Recurse -Force $tmpDir
}

# 1. Python venv ---------------------------------------------------------
Step "[1/6] Python virtual environment"
if (-not (Test-Path "venv\Scripts\python.exe")) { python -m venv venv }
& .\venv\Scripts\python.exe -m pip install --upgrade pip -q
& .\venv\Scripts\python.exe -m pip install -r requirements-windows.txt

# 2. Whisper.cpp (speech-to-text) -----------------------------------------
Step "[2/6] Whisper.cpp"
$whisperBin = "whisper.cpp\build\bin"
if (-not (Test-Path "$whisperBin\whisper-cli.exe")) {
    # Stable tags may ship without binaries; take the newest release that has the Windows CPU build
    $rels = Invoke-RestMethod -UseBasicParsing "https://api.github.com/repos/ggml-org/whisper.cpp/releases?per_page=15"
    $asset = $rels | ForEach-Object { $_.assets } | Where-Object { $_.name -eq "whisper-bin-x64.zip" } | Select-Object -First 1
    if (-not $asset) { throw "whisper-bin-x64.zip not found in recent whisper.cpp releases" }
    ExtractZipTo $asset.browser_download_url "whisper-cli.exe" $whisperBin
} else { Write-Host "   exists: $whisperBin\whisper-cli.exe" }
New-Item -ItemType Directory -Force "whisper.cpp\models" | Out-Null
Download "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin" "whisper.cpp\models\ggml-base.en.bin"

# 3. Piper (text-to-speech) -----------------------------------------------
Step "[3/6] Piper TTS"
if (-not (Test-Path "piper\piper.exe")) {
    ExtractZipTo "https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_windows_amd64.zip" "piper.exe" "piper"
} else { Write-Host "   exists: piper\piper.exe" }

# 4. Voices -----------------------------------------------------------------
Step "[4/6] Voice models"
$hf = "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_GB/semaine/medium"
Download "$hf/en_GB-semaine-medium.onnx"      "piper\en_GB-semaine-medium.onnx"
Download "$hf/en_GB-semaine-medium.onnx.json" "piper\en_GB-semaine-medium.onnx.json"
New-Item -ItemType Directory -Force "voices" | Out-Null
try {
    Download "https://github.com/brenpoly/be-more-agent/releases/latest/download/bmo.onnx"      "voices\bmo-custom.onnx"
    Download "https://github.com/brenpoly/be-more-agent/releases/latest/download/bmo.onnx.json" "voices\bmo-custom.onnx.json"
} catch { Write-Host "   (optional) custom BMO voice not downloaded: $_" -ForegroundColor DarkYellow }
# Recognising who's talking (profiles.py) - ~26 MB WeSpeaker model
try {
    Download "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_resnet34.onnx" "voices\wespeaker_en_voxceleb_resnet34.onnx"
} catch { Write-Host "   (optional) voice-recognition model not downloaded: $_" -ForegroundColor DarkYellow }

# 5. Wake word ----------------------------------------------------------------
Step "[5/6] Wake word"
if (-not (Test-Path "wakeword.onnx")) {
    Download "https://github.com/dscripka/openWakeWord/raw/main/openwakeword/resources/models/hey_jarvis_v0.1.onnx" "wakeword.onnx"
}
# openwakeword needs its shared feature models (melspectrogram / embedding)
& .\venv\Scripts\python.exe -c "import openwakeword.utils as u; u.download_models(model_names=['hey_jarvis'])"

# 6. Ollama models ------------------------------------------------------------
Step "[6/6] Ollama models"
$ollama = (Get-Command ollama -ErrorAction SilentlyContinue).Source
if (-not $ollama) { $ollama = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" }
if (Test-Path $ollama) {
    $cfg = Get-Content config.json -Raw | ConvertFrom-Json
    $models = @($cfg.text_model, $cfg.vision_model)
    if ($cfg.platform_overrides.windows) {
        if ($cfg.platform_overrides.windows.text_model)   { $models[0] = $cfg.platform_overrides.windows.text_model }
        if ($cfg.platform_overrides.windows.vision_model) { $models[1] = $cfg.platform_overrides.windows.vision_model }
    }
    $have = (& $ollama list) -join "`n"
    foreach ($m in ($models | Select-Object -Unique)) {
        if ($have -match [regex]::Escape($m)) { Write-Host "   have $m" } else { & $ollama pull $m }
    }
} else { Write-Host "   Ollama not found - install it from https://ollama.com" -ForegroundColor Red }

Write-Host "`nSetup complete. Start with:  .\start_agent.ps1" -ForegroundColor Green
