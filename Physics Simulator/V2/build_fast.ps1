# Build the C++ physics extension (fastphysics.cp314-win_amd64.pyd)
# using Zig's C++ compiler - no Visual Studio needed.
# Dev-only tools (ziglang, pybind11) are pip-installed if missing;
# they are NOT runtime dependencies: the resulting .pyd only needs
# the CPython DLL that ships with the user's Python / the exe build.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$ErrorActionPreference = 'Continue'
python -c "import ziglang, pybind11" 2>$null
$needInstall = ($LASTEXITCODE -ne 0)
if ($needInstall) {
    Write-Host "Installing build tools (ziglang, pybind11)..."
    python -m pip install ziglang pybind11
    if ($LASTEXITCODE -ne 0) { throw "pip install of build tools failed" }
}
$ErrorActionPreference = 'Stop'

$zig = (& python -c "import ziglang, pathlib; p = pathlib.Path(ziglang.__file__).parent; c = list(p.rglob('zig.exe')); print(c[0] if c else p / 'zig.exe')").Trim()
if (-not (Test-Path -LiteralPath $zig)) { throw "zig.exe not found under ziglang package: $zig" }
$pyInc = (& python -c "import sysconfig; print(sysconfig.get_paths()['include'])").Trim()
$pybindInc = (& python -c "import pybind11; print(pybind11.get_include())").Trim()
$extSuffix = (& python -c "import sysconfig; print(sysconfig.get_config_var('EXT_SUFFIX'))").Trim()
$pyLibDir = Join-Path (Split-Path (Get-Command python).Source) "libs"
$out = "fastphysics$extSuffix"

Write-Host "Compiling fastphysics with $zig ..."
& $zig c++ -O3 -std=c++17 -shared `
    "-I$pyInc" "-I$pybindInc" `
    "native\fast_engine.cpp" `
    -o $out `
    "-L$pyLibDir" -lpython314
if ($LASTEXITCODE -ne 0) { throw "C++ build failed (see output above)" }

Write-Host "Done: $out"
python -c "import fastphysics; e = fastphysics.Engine(); print('fastphysics import + Engine OK')"
