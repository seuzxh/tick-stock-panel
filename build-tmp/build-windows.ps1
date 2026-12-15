$ErrorActionPreference = 'Stop'
Set-Location E:\tsp-build
$log = 'E:\tsp-build\build-windows.log'
$ver = (Get-Content frontend\package.json -Raw | ConvertFrom-Json).version
$resumeFromInstaller = [bool](Test-Path 'backend\dist\TSP\TSP.exe') -and -not (Test-Path 'E:\tsp-build-full-rebuild')

Start-Transcript -Path $log -Force | Out-Null
$failed = $null
try {
    if (-not $resumeFromInstaller) {
        "STEP version $ver"
        python scripts\sync_versions.py

        "STEP frontend"
        Push-Location frontend
        cmd /c "pnpm install --frozen-lockfile > ..\build-tmp\pnpm-install.log 2>&1"
        if ($LASTEXITCODE) { throw "pnpm install failed" }
        cmd /c "pnpm build > ..\build-tmp\pnpm-build.log 2>&1"
        $frontExit = $LASTEXITCODE
        Get-Content ..\build-tmp\pnpm-build.log -Tail 5
        if ($frontExit) { throw "pnpm build failed with exit $frontExit" }
        if (-not (Test-Path dist\index.html)) { throw "frontend dist missing" }
        Pop-Location

        "STEP backend deps"
        Push-Location backend
        cmd /c "uv sync --frozen --no-editable --no-dev --extra desktop --extra open-data --extra legacy-cpu --python 3.12 > ..\build-tmp\uv-sync.log 2>&1"
        if ($LASTEXITCODE) { Get-Content ..\build-tmp\uv-sync.log -Tail 15; throw "uv sync failed" }
        cmd /c "uv pip install pyinstaller==6.22.3 > ..\build-tmp\uv-pyinstaller.log 2>&1"
        if ($LASTEXITCODE) { Get-Content ..\build-tmp\uv-pyinstaller.log -Tail 15; throw "pyinstaller install failed" }
        Pop-Location

        "STEP engine wheels"
        $wheelhouse = 'E:\tsp-build-wheelhouse'
        New-Item -ItemType Directory -Force -Path $wheelhouse | Out-Null
        Push-Location backend
        foreach ($package in 'tivelo-contracts', 'tivelo-data', 'tivelo-market-cn', 'tivelo-backtest', 'tivelo-extensions') {
            cmd /c "uv build --wheel --out-dir $wheelhouse ..\packages\$package > ..\build-tmp\wheel-$package.log 2>&1"
            if ($LASTEXITCODE) { Get-Content "..\build-tmp\wheel-$package.log" -Tail 12; throw "wheel build failed: $package" }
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
        cmd /c "uv run --no-sync pyinstaller ..\packaging\tsp.spec --noconfirm > ..\build-tmp\pyinstaller.log 2>&1"
        $pyExit = $LASTEXITCODE
        Get-Content ..\build-tmp\pyinstaller.log -Tail 4
        if ($pyExit) { throw "pyinstaller failed with exit $pyExit" }
        Pop-Location

    } else { "STEP resume: reusing built frontend, dependencies and backend\dist\TSP" }

    "STEP manifest"
    $packageRoot = 'backend\dist\TSP\_internal'
    uv run --no-project python scripts\generate_manifest.py --root $packageRoot --output "$packageRoot\app\upgrade_manifest.json" --version $ver
    if ($LASTEXITCODE) { throw "manifest failed" }

    "STEP polars runtimes"
    foreach ($runtime in '_polars_runtime_32\_polars_runtime.pyd', '_polars_runtime_compat\_polars_runtime.pyd') {
        if (-not (Test-Path (Join-Path $packageRoot $runtime))) { throw "missing polars runtime: $runtime" }
    }

    if (Test-Path "packaging\Output\TSP-Setup-$ver.exe") {
        "STEP installer: reusing compiled installer"
    } else {
        "STEP installer"
        $iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe', 'C:\Program Files\Inno Setup 6\ISCC.exe') | Where-Object { Test-Path $_ } | Select-Object -First 1
        if (-not $iscc) { throw "ISCC.exe not found" }
        & $iscc "/DMyAppVersion=$ver" packaging\tsp.iss *> build-tmp\iscc.log
        $isccExit = $LASTEXITCODE
        Get-Content build-tmp\iscc.log -Tail 5
        if ($isccExit) { throw "ISCC failed with exit $isccExit" }
        $setup = "packaging\Output\TSP-Setup-$ver.exe"
        if (-not (Test-Path $setup)) { throw "installer not produced: $setup" }

    }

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
    foreach ($step in @(
        @{ Name = 'sources'; Args = @('--check-market-sources') },
        @{ Name = 'engine-status'; Args = @('--engine', '--report', (Join-Path $check 'engine-status.json'), 'status') },
        @{ Name = 'engine-check'; Args = @('--engine', '--report', (Join-Path $check 'engine-check.json'), 'check') }
    )) {
        $stdout = Join-Path $check ($step.Name + '.log')
        $process = Start-Process -FilePath $exe -ArgumentList $step.Args -NoNewWindow -Wait -PassThru -RedirectStandardOutput $stdout -RedirectStandardError ($stdout + '.err')
        if ($process.ExitCode) { Get-Content $stdout, ($stdout + '.err') -Tail 15; throw "self-check failed: $($step.Name) exit $($process.ExitCode)" }
    }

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
