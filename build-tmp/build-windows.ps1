$ErrorActionPreference = 'Stop'
Set-Location E:\tsp-build
$log = 'E:\tsp-build\build-windows.log'
$ver = (Get-Content frontend\package.json -Raw | ConvertFrom-Json).version

Start-Transcript -Path $log -Force | Out-Null
$failed = $null
try {
    "STEP version $ver"
    python scripts\sync_versions.py

    "STEP frontend"
    Push-Location frontend
    pnpm install --frozen-lockfile 2>&1 | Select-Object -Last 3
    if ($LASTEXITCODE) { throw "pnpm install failed" }
    pnpm build 2>&1 | Select-Object -Last 4
    if ($LASTEXITCODE) { throw "pnpm build failed" }
    Pop-Location

    "STEP backend deps"
    Push-Location backend
    uv sync --frozen --no-editable --no-dev --extra desktop --extra open-data --extra legacy-cpu --python 3.12 2>&1 | Select-Object -Last 3
    if ($LASTEXITCODE) { throw "uv sync failed" }
    uv pip install "pyinstaller==6.22.3" 2>&1 | Select-Object -Last 2
    if ($LASTEXITCODE) { throw "pyinstaller install failed" }
    Pop-Location

    "STEP engine wheels"
    $wheelhouse = 'E:\tsp-build-wheelhouse'
    New-Item -ItemType Directory -Force -Path $wheelhouse | Out-Null
    Push-Location backend
    foreach ($package in 'tivelo-contracts', 'tivelo-data', 'tivelo-market-cn', 'tivelo-backtest', 'tivelo-extensions') {
        uv build --wheel --out-dir $wheelhouse "..\packages\$package" 2>&1 | Select-Object -Last 1
        if ($LASTEXITCODE) { throw "wheel build failed: $package" }
    }
    $wheels = @(Get-ChildItem $wheelhouse -Filter *.whl)
    "wheel count: $($wheels.Count)"
    if ($wheels.Count -ne 5) { throw "expected 5 engine wheels" }
    uv run --no-sync python -c "import subprocess, sys, pathlib; wheels = sorted(pathlib.Path(r'$wheelhouse').glob('*.whl')); subprocess.run(['uv', 'pip', 'install', '--python', sys.executable, '--no-deps', '--reinstall', *map(str, wheels)], check=True)"
    if ($LASTEXITCODE) { throw "engine wheel install failed" }
    Pop-Location

    "STEP pyinstaller"
    Push-Location backend
    $env:TIVELO_DESKTOP_WHEELHOUSE = $wheelhouse
    uv run --no-sync pyinstaller ..\packaging\tsp.spec --noconfirm 2>&1 | Select-Object -Last 3
    if ($LASTEXITCODE) { throw "pyinstaller failed" }
    Pop-Location

    "STEP manifest"
    $packageRoot = 'backend\dist\TSP\_internal'
    uv run --no-project python scripts\generate_manifest.py --root $packageRoot --output "$packageRoot\app\upgrade_manifest.json" --version $ver
    if ($LASTEXITCODE) { throw "manifest failed" }

    "STEP polars runtimes"
    foreach ($runtime in '_polars_runtime_32\_polars_runtime.pyd', '_polars_runtime_compat\_polars_runtime.pyd') {
        if (-not (Test-Path (Join-Path $packageRoot $runtime))) { throw "missing polars runtime: $runtime" }
    }

    "STEP installer"
    $iscc = @('C:\Program Files (x86)\Inno Setup 6\ISCC.exe', 'C:\Program Files\Inno Setup 6\ISCC.exe') | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $iscc) { throw "ISCC.exe not found" }
    & $iscc "/DMyAppVersion=$ver" packaging\tsp.iss 2>&1 | Select-Object -Last 4
    if ($LASTEXITCODE) { throw "ISCC failed" }
    $setup = "packaging\Output\TSP-Setup-$ver.exe"
    if (-not (Test-Path $setup)) { throw "installer not produced: $setup" }

    "STEP self-check"
    $check = 'E:\tsp-build-check'
    New-Item -ItemType Directory -Force -Path $check | Out-Null
    $dataDir = Join-Path $check 'data'
    $envFile = Join-Path $check 'empty.env'
    if (-not (Test-Path $envFile)) { New-Item -ItemType File -Path $envFile | Out-Null }
    $exe = 'E:\tsp-build\backend\dist\TSP\TSP.exe'
    $env:NUMBA_NUM_THREADS = '4'
    $env:DATA_DIR = $dataDir
    $env:TSP_ENV_FILE = $envFile
    & $exe --check-market-sources *> (Join-Path $check 'sources.log')
    if ($LASTEXITCODE) { throw "market source check failed" }
    & $exe --engine --report (Join-Path $check 'engine-status.json') status *> (Join-Path $check 'status.log')
    if ($LASTEXITCODE) { throw "engine status failed" }
    & $exe --engine --report (Join-Path $check 'engine-check.json') check *> (Join-Path $check 'check.log')
    if ($LASTEXITCODE) { throw "engine check failed" }

    $status = Get-Content (Join-Path $check 'engine-status.json') -Raw | ConvertFrom-Json
    if ($status.compatibility_lock.workbench -ne $ver) { throw "engine workbench version mismatch" }
    $result = Get-Content (Join-Path $check 'engine-check.json') -Raw | ConvertFrom-Json
    if (-not ($result.prices.qfq.filled_orders -gt 0 -and $result.prices.hfq.filled_orders -gt 0)) { throw "engine price check failed" }
    "STEP done"
    Set-Content -Path E:\tsp-build-ok.txt -Value "ok $ver"
}
catch {
    $failed = $_
    "FAILED: $($_.Exception.Message)"
    $_.ScriptStackTrace
    Set-Content -Path E:\tsp-build-failed.txt -Value $_.Exception.Message
}
finally {
    Stop-Transcript | Out-Null
}
