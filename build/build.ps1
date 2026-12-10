# Build OpenPhoneBackup into dist\OpenPhoneBackup (onedir) and dist\OpenPhoneBackup-<version>.zip.
# Usage (from anywhere):  powershell -ExecutionPolicy Bypass -File build\build.ps1

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Assert-NotRunning {
    $dist = Join-Path $root "dist"
    if (-not (Test-Path $dist)) { return }
    $running = Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith($dist, "OrdinalIgnoreCase") }
    if ($running) {
        $names = ($running | ForEach-Object { "$($_.ProcessName) (PID $($_.Id))" }) -join ", "
        throw "Close OpenPhoneBackup first - it is running from dist\: $names"
    }
}

Assert-NotRunning

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    py -3.13 -m venv .venv
}
$py = Join-Path $root ".venv\Scripts\python.exe"

if (-not (Test-Path "vendor\exiftool\exiftool.exe")) {
    Write-Warning "vendor\exiftool\exiftool.exe not found! Photo dates will fall back to file names unless you place ExifTool 64-bit Windows build in vendor\exiftool\."
}

& $py -m pip install --quiet -r requirements.lock
& $py -m pip install --quiet -e . --no-deps --no-build-isolation
& $py -m pip install --quiet pyinstaller==6.22.3
& $py build\gen_comtypes.py

& $py -m PyInstaller --noconfirm --clean build\openphonebackup.spec --distpath dist --workpath build\work
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

Assert-NotRunning
$version = (& $py -c "import openphonebackup; print(openphonebackup.__version__)").Trim()
$zip = "dist\OpenPhoneBackup-$version.zip"
if (Test-Path $zip) { Remove-Item $zip }
& $py -c "import pathlib, zipfile; root=pathlib.Path('dist/OpenPhoneBackup'); z=zipfile.ZipFile(r'$zip','w',zipfile.ZIP_DEFLATED); [z.write(p, p.relative_to(root)) for p in sorted(root.rglob('*')) if p.is_file()]; z.close()"
$hash = (Get-FileHash -Algorithm SHA256 $zip).Hash.ToLower()
"$hash  OpenPhoneBackup-$version.zip" | Set-Content -Encoding ASCII "dist\SHA256SUMS.txt"
Write-Host "Built dist\OpenPhoneBackup and $zip"
Write-Host "SHA-256: $hash"
