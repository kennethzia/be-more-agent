# Packs this project into one file to copy to the Jetson (USB stick or scp).
# Leaves out Windows-only and bulky folders the Jetson rebuilds itself (venv, piper.exe,
# whisper build, the 3 GB wake-word training data).
#
#   powershell -ExecutionPolicy Bypass -File jetson\pack_for_jetson.ps1
# On the Jetson:   tar -xzf be-more-agent-jetson.tar.gz && cd be-more-agent-main && bash jetson/setup_jetson.sh
$ErrorActionPreference = "Stop"
$src    = Split-Path -Parent $PSScriptRoot
$parent = Split-Path -Parent $src
$name   = Split-Path -Leaf $src
$out    = Join-Path ([Environment]::GetFolderPath("Desktop")) "be-more-agent-jetson.tar.gz"

$exclude = @(
  "*/venv", "*/venv-jetson", "*/__pycache__", "*/games",
  "*/whisper.cpp/build", "*/whisper.cpp/build-jetson", "*/whisper.cpp/source",
  "*/wakeword_training/data", "*/wakeword_training/cache", "*/wakeword_training/clips",
  "*/piper/*.exe", "*/piper/*.dll", "*/piper/pkgconfig", "*/piper/espeak-ng-data", "*/piper/*.ort",
  "*.log", "*/input.wav", "*/current_image.jpg", "*.bak", "*/jetson/install.log"
)
$tarArgs = @("-czf", $out)
foreach ($e in $exclude) { $tarArgs += "--exclude=$e" }
$tarArgs += @("-C", $parent, $name)

Write-Host "Packing $src -> $out (OneDrive may download cloud-only files first)..."
& tar.exe @tarArgs
if ($LASTEXITCODE -ne 0) { throw "tar failed ($LASTEXITCODE)" }
$mb = [math]::Round((Get-Item $out).Length / 1MB, 1)
Write-Host "Done: $out ($mb MB)"
Write-Host "Copy it to the Jetson, then:  tar -xzf be-more-agent-jetson.tar.gz && cd $name && bash jetson/setup_jetson.sh"
