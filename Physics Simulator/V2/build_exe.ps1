# Build a shareable onedir exe:  dist\PhysicsSandboxV2\PhysicsSandboxV2.exe
# Zip the whole dist\PhysicsSandboxV2 folder to send it - recipients need
# no Python. (Unsigned exe: Windows SmartScreen may show a warning.)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

# NOTE: $ErrorActionPreference='Stop' turns native-command stderr (pip
# notices etc.) into terminating errors, so probe/install with 'Continue'.
$ErrorActionPreference = 'Continue'
python -c "import PyInstaller" 2>$null
$needInstall = ($LASTEXITCODE -ne 0)
if ($needInstall) {
    Write-Host "Installing PyInstaller..."
    python -m pip install pyinstaller
    if ($LASTEXITCODE -ne 0) { throw "pip install pyinstaller failed" }
}
$ErrorActionPreference = 'Stop'

python -m PyInstaller --noconfirm --clean --onedir --windowed `
    --name PhysicsSandboxV2 `
    --distpath dist `
    --workpath build `
    --hidden-import PyQt6.QtOpenGL `
    --hidden-import PyQt6.QtOpenGLWidgets `
    main.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }

Write-Host ""
Write-Host "Done: dist\PhysicsSandboxV2\PhysicsSandboxV2.exe"
Write-Host "Zip the whole dist\PhysicsSandboxV2 folder to share it."
