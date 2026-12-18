# Speaks a test sentence with each Piper voice and plays it, so you can compare them.
#   powershell -ExecutionPolicy Bypass -File tools\sample_voice.ps1                  # every voice found
#   powershell -ExecutionPolicy Bypass -File tools\sample_voice.ps1 voices\en-gb-southern_english_female-low.onnx
# WAV files are kept in voices\samples\ so you can replay them.
param([string]$Voice = "", [string]$Text = "Hello! I'm your robot friend. Shall we play a game, or would you like to hear a fun fact about cheetahs?")
$ErrorActionPreference = "Stop"
$root  = Split-Path -Parent $PSScriptRoot
$piper = Join-Path $root "piper\piper.exe"
if (-not (Test-Path $piper)) { throw "piper\piper.exe not found" }
$out = Join-Path $root "voices\samples"; New-Item -ItemType Directory -Force $out | Out-Null

if ($Voice) { $models = @(Get-Item (Join-Path $root $Voice)) }
else { $models = @(Get-ChildItem (Join-Path $root "voices"), (Join-Path $root "piper") -Filter *.onnx -ErrorAction SilentlyContinue) }

foreach ($m in $models) {
  if (-not (Test-Path "$($m.FullName).json")) { Write-Host "Skipping $($m.Name) (no .onnx.json)"; continue }
  $wav = Join-Path $out ($m.BaseName + ".wav")
  Write-Host "`n>> $($m.BaseName)"
  $sw = [Diagnostics.Stopwatch]::StartNew()
  # piper logs to stderr; under "Stop" PS 5.1 would treat that as a fatal error
  $ErrorActionPreference = "Continue"
  $Text | & $piper --model $m.FullName --output_file $wav 2>$null
  $ErrorActionPreference = "Stop"
  if (-not (Test-Path $wav)) { Write-Host "   piper failed for $($m.Name)"; continue }
  Write-Host ("   made in {0:N1}s -> {1}" -f $sw.Elapsed.TotalSeconds, $wav)
  (New-Object System.Media.SoundPlayer $wav).PlaySync()
}
Write-Host "`nTo use one, set `"voice_model`" in config.json, e.g. `"voices/en-gb-southern_english_female-low.onnx`""
