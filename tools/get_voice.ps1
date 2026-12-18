# Downloads a British English female Piper voice into voices\ (Windows).
#   powershell -ExecutionPolicy Bypass -File tools\get_voice.ps1            # cori (default)
#   powershell -ExecutionPolicy Bypass -File tools\get_voice.ps1 jenny      # jenny_dioco, to compare
param([string]$Which = "cori")
$ErrorActionPreference = "Stop"
$voices = @{
  "cori"  = "cori/medium/en_GB-cori-medium"
  "jenny" = "jenny_dioco/medium/en_GB-jenny_dioco-medium"
  "alba"  = "alba/medium/en_GB-alba-medium"
}
if (-not $voices.ContainsKey($Which)) { throw "Choose one of: $($voices.Keys -join ', ')" }
$root = Split-Path -Parent $PSScriptRoot
$dir  = Join-Path $root "voices"; New-Item -ItemType Directory -Force $dir | Out-Null
$name = Split-Path -Leaf $voices[$Which]
foreach ($ext in "onnx", "onnx.json") {
  $url = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/$($voices[$Which]).$ext"
  Write-Host "Downloading $name.$ext ..."
  Invoke-WebRequest -Uri $url -OutFile (Join-Path $dir "$name.$ext")
}
Write-Host "Done. In config.json set:  `"voice_model`": `"voices/$name.onnx`""
