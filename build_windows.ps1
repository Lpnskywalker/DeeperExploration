$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
$assimpDirectory = Join-Path $projectRoot ".assimp_runtime\Release"

if (-not (Test-Path $python)) {
    throw "Project virtual environment not found. Create .venv and install the project first."
}
if (-not (Get-ChildItem -LiteralPath $assimpDirectory -Filter "assimp*.dll" -ErrorAction SilentlyContinue)) {
    throw "Assimp DLL not found under .assimp_runtime\Release. Run the app once with internet access first."
}

Push-Location $projectRoot
try {
    $env:PATH = "$assimpDirectory;$env:PATH"
    & $python -m pip install -e ".[build]"
    if ($LASTEXITCODE -ne 0) { throw "Installing build dependencies failed." }

    & $python -m PyInstaller --clean --noconfirm --distpath dist --workpath build\pyinstaller DeeperExploration.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

    $packageDirectory = Join-Path $projectRoot "dist\DeeperExploration"
    $archive = Join-Path $projectRoot "dist\DeeperExploration-windows.zip"
    & tar.exe -a -cf $archive -C $packageDirectory .
    if ($LASTEXITCODE -ne 0) { throw "Creating the Windows ZIP failed." }
    Write-Host "Executable: $(Join-Path $packageDirectory 'DeeperExploration.exe')"
    Write-Host "Package:    $archive"
}
finally {
    Pop-Location
}
