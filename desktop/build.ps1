# Run from the repository root in an environment containing PyInstaller, pandas and psutil.
param([string]$Destination = "dist/desktop", [string]$Scratch = "build/desktop")
$ErrorActionPreference = "Stop"
$target = Join-Path $Destination "FrameSprout.exe"
if (Test-Path -LiteralPath $target) { throw "Choose a new output folder to preserve the previous build." }
python -I -B -m PyInstaller --windowed --onefile --noupx --name FrameSprout --log-level WARN --paths src --distpath $Destination --workpath $Scratch --specpath $Scratch --add-data "$((Resolve-Path 'src/framesprout/review.css').Path);framesprout" desktop/start.py
if ($LASTEXITCODE -ne 0) { throw "Desktop build failed." }
Get-FileHash -Algorithm SHA256 -LiteralPath $target
