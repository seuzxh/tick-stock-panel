<#
.SYNOPSIS
    Windows CUA test environment manager for Tick Stock Panel (TSP).

.DESCRIPTION
    Manages canonical TSP desktop installation, shared read-only baseline data
    status, isolated per-run DATA_DIR workspaces via NTFS directory junctions,
    and safe cleanup that never traverses junctions into baseline_data.

    Compatible with Windows PowerShell 5.1+ and PowerShell 7+.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\cua_tsp_env.ps1 status

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\cua_tsp_env.ps1 install `
      -InstallerPath C:\TSP_QA\installers\TSP-Setup-x64-0.4.4-3.exe `
      -ExpectedSha256 <64-hex-sha256> -StopRunning

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\cua_tsp_env.ps1 prepare-run `
      -RunName smoke-baseline

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\cua_tsp_env.ps1 cleanup-run `
      -RunName smoke-baseline
#>

[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('status', 'install', 'prepare-run', 'cleanup-run')]
    [string]$Action = 'status',

    [string]$InstallerPath = '',
    [string]$ExpectedSha256 = '',
    [string]$InstallDir = '',
    [string]$BaselineDir = 'C:\TSP_QA\baseline_data',
    [string]$RunsRoot = 'C:\TSP_QA\runs',
    [string]$RunName = '',
    [string]$LogDir = '',
    [string[]]$LinkDirs = @(),
    [switch]$Empty,
    [switch]$Force,
    [switch]$StopRunning,
    [switch]$NoSeedPreferences,
    [switch]$Json
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# Force UTF-8 output encoding when console handle is available.
try {
    [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
    $OutputEncoding = New-Object System.Text.UTF8Encoding $false
} catch {
}

# Fixed Inno Setup AppId from packaging/tsp.iss.
$script:TspUninstallKeyName = '{B7F4C9E2-3A51-4D8E-9C60-5E8A2F1D7B43}_is1'
$script:TspUninstallRegistryPaths = @(
    "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$($script:TspUninstallKeyName)",
    "HKCU:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\$($script:TspUninstallKeyName)",
    "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$($script:TspUninstallKeyName)",
    "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\$($script:TspUninstallKeyName)"
)

# Default read-only baseline directories (aligned with baseline-manifest.json).
$script:DefaultBaselineLinkDirs = @(
    'board_store',
    'instruments',
    'instruments_index',
    'kline_daily',
    'kline_daily_enriched',
    'kline_index_daily',
    'kline_index_enriched'
)

# Sensitive, writable, or retired entries that must NEVER be junctioned from baseline_data.
$script:ForbiddenBaselineEntries = @(
    'user_data',
    'logs',
    'job_store',
    'ext_data',
    '.staging',
    'webview',
    'upgrade_backups',
    'capabilities.json',
    'secrets.json',
    'auth.json',
    'api_tokens.json',
    'assistant_sessions.json',
    'preferences.json',
    '.desktop.lock',
    '.mining_process.lock',
    '.mining_process_lock'
)

function Write-Utf8NoBom {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Content
    )
    # PowerShell 5.1 Set-Content -Encoding UTF8 emits a BOM that breaks Python json.loads(..., encoding='utf-8').
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $utf8NoBom)
}

function New-EnvError {
    param(
        [Parameter(Mandatory = $true)][string]$Message,
        [int]$ExitCode = 1
    )
    $ex = New-Object System.Exception($Message)
    $ex.Data['ExitCode'] = $ExitCode
    throw $ex
}

function Get-ObjProp {
    param(
        [object]$Obj,
        [Parameter(Mandatory = $true)][string]$Name,
        [object]$Default = $null
    )
    if ($null -eq $Obj) { return $Default }
    if ($Obj -is [System.Collections.IDictionary]) {
        if ($Obj.Contains($Name)) { return $Obj[$Name] }
        return $Default
    }
    $prop = $Obj.PSObject.Properties[$Name]
    if ($null -eq $prop) { return $Default }
    return $prop.Value
}

function Normalize-FullPath {
    param([Parameter(Mandatory = $true)][string]$Path)
    $trimmed = $Path.Trim()
    if ([string]::IsNullOrWhiteSpace($trimmed)) {
        New-EnvError -Message 'Path must not be empty.' -ExitCode 2
    }
    if (-not [System.IO.Path]::IsPathRooted($trimmed)) {
        New-EnvError -Message "Path must be absolute: $trimmed" -ExitCode 2
    }
    $full = [System.IO.Path]::GetFullPath($trimmed)
    $root = [System.IO.Path]::GetPathRoot($full)
    if ($full.Length -gt $root.Length) {
        $full = $full.TrimEnd('\', '/')
    }
    return $full
}

function Test-PathIsSameOrChild {
    param(
        [Parameter(Mandatory = $true)][string]$Candidate,
        [Parameter(Mandatory = $true)][string]$Base
    )
    $candNorm = (Normalize-FullPath $Candidate).TrimEnd('\')
    $baseNorm = (Normalize-FullPath $Base).TrimEnd('\')
    if ([string]::Equals($candNorm, $baseNorm, [System.StringComparison]::OrdinalIgnoreCase)) {
        return $true
    }
    $prefix = $baseNorm + '\'
    return $candNorm.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)
}

function Test-PathIsStrictChild {
    param(
        [Parameter(Mandatory = $true)][string]$Candidate,
        [Parameter(Mandatory = $true)][string]$Base
    )
    $candNorm = (Normalize-FullPath $Candidate).TrimEnd('\')
    $baseNorm = (Normalize-FullPath $Base).TrimEnd('\')
    if ([string]::Equals($candNorm, $baseNorm, [System.StringComparison]::OrdinalIgnoreCase)) {
        return $false
    }
    $prefix = $baseNorm + '\'
    return $candNorm.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)
}

function Get-FixedDrivesInfo {
    $list = New-Object System.Collections.Generic.List[object]
    foreach ($drive in [System.IO.DriveInfo]::GetDrives()) {
        if ($drive.DriveType -eq [System.IO.DriveType]::Fixed -and $drive.IsReady) {
            $list.Add([ordered]@{
                name     = $drive.Name.TrimEnd('\')
                total_gb = [Math]::Round($drive.TotalSize / 1GB, 2)
                free_gb  = [Math]::Round($drive.AvailableFreeSpace / 1GB, 2)
            })
        }
    }
    return $list.ToArray()
}

function Get-RecommendedInstallDir {
    $drives = @(Get-FixedDrivesInfo)
    foreach ($d in $drives) {
        if ([string]::Equals([string]$d.name, 'D:', [System.StringComparison]::OrdinalIgnoreCase)) {
            return 'D:\TSP'
        }
    }
    return 'C:\TSP'
}

function Test-NonCanonicalInstallPath {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
    return ($Path -match '(?i)(\\workspace\\|\\temp\\|\\tmp\\|\\downloads\\|\\desktop\\)')
}

function Get-TspRegistryInstall {
    foreach ($regPath in $script:TspUninstallRegistryPaths) {
        if (Test-Path -LiteralPath $regPath) {
            $props = Get-ItemProperty -LiteralPath $regPath -ErrorAction SilentlyContinue
            $loc = [string](Get-ObjProp $props 'InstallLocation' '')
            if ([string]::IsNullOrWhiteSpace($loc)) {
                $loc = [string](Get-ObjProp $props 'Inno Setup: App Path' '')
            }
            $loc = $loc.Trim().TrimEnd('\')
            return [ordered]@{
                found                    = $true
                registry_key             = $regPath
                display_name             = [string](Get-ObjProp $props 'DisplayName' '')
                display_version          = [string](Get-ObjProp $props 'DisplayVersion' '')
                install_location         = $loc
                uninstall_string         = [string](Get-ObjProp $props 'UninstallString' '')
                is_non_canonical_path    = (Test-NonCanonicalInstallPath $loc)
            }
        }
    }
    return [ordered]@{
        found                 = $false
        registry_key          = $null
        display_name          = $null
        display_version       = $null
        install_location      = $null
        uninstall_string      = $null
        is_non_canonical_path = $false
    }
}

function Get-ExeInfo {
    param([string]$DirPath)
    if ([string]::IsNullOrWhiteSpace($DirPath)) {
        return [ordered]@{
            exists             = $false
            path               = $null
            sha256             = $null
            size_bytes         = $null
            file_version       = $null
            product_version    = $null
            last_write_utc     = $null
            has_exe_config     = $false
        }
    }
    $exePath = Join-Path $DirPath 'TSP.exe'
    $cfgPath = Join-Path $DirPath 'TSP.exe.config'
    if (-not (Test-Path -LiteralPath $exePath -PathType Leaf)) {
        return [ordered]@{
            exists             = $false
            path               = $exePath
            sha256             = $null
            size_bytes         = $null
            file_version       = $null
            product_version    = $null
            last_write_utc     = $null
            has_exe_config     = (Test-Path -LiteralPath $cfgPath -PathType Leaf)
        }
    }
    $item = Get-Item -LiteralPath $exePath -Force
    $hash = (Get-FileHash -LiteralPath $exePath -Algorithm SHA256).Hash.ToLowerInvariant()
    $vi = $item.VersionInfo
    return [ordered]@{
        exists          = $true
        path            = $item.FullName
        sha256          = $hash
        size_bytes      = [int64]$item.Length
        file_version    = [string]$vi.FileVersion
        product_version = [string]$vi.ProductVersion
        last_write_utc  = $item.LastWriteTimeUtc.ToString('o')
        has_exe_config  = (Test-Path -LiteralPath $cfgPath -PathType Leaf)
    }
}

function Get-RunningTspProcesses {
    $list = New-Object System.Collections.Generic.List[object]
    $procs = @(Get-Process -Name 'TSP' -ErrorAction SilentlyContinue)
    foreach ($p in $procs) {
        $exePath = $null
        try { $exePath = $p.Path } catch {}
        $startUtc = $null
        try { $startUtc = $p.StartTime.ToUniversalTime().ToString('o') } catch {}
        $list.Add([ordered]@{
            pid        = [int]$p.Id
            path       = $exePath
            responding = [bool]$p.Responding
            start_utc  = $startUtc
        })
    }
    return $list.ToArray()
}

function Stop-RunningTspProcesses {
    param([int]$TimeoutSeconds = 10)
    $running = @(Get-RunningTspProcesses)
    if ($running.Count -eq 0) {
        return @()
    }
    $stoppedPids = New-Object System.Collections.Generic.List[int]
    foreach ($info in $running) {
        $proc = Get-Process -Id $info.pid -ErrorAction SilentlyContinue
        if ($null -ne $proc) {
            try { $null = $proc.CloseMainWindow() } catch {}
        }
    }
    $deadline = (Get-Date).AddSeconds([Math]::Min(5, $TimeoutSeconds))
    while ((Get-Date) -lt $deadline) {
        if (@(Get-RunningTspProcesses).Count -eq 0) { break }
        Start-Sleep -Milliseconds 300
    }
    $remaining = @(Get-RunningTspProcesses)
    foreach ($info in $remaining) {
        $null = & cmd.exe /c ("taskkill /F /T /PID {0} >nul 2>&1" -f $info.pid)
        try { Stop-Process -Id $info.pid -Force -ErrorAction SilentlyContinue } catch {}
    }
    $deadline2 = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline2) {
        if (@(Get-RunningTspProcesses).Count -eq 0) { break }
        Start-Sleep -Milliseconds 300
    }
    $still = @(Get-RunningTspProcesses)
    if ($still.Count -gt 0) {
        $pids = ($still | ForEach-Object { $_.pid }) -join ', '
        New-EnvError -Message "Failed to stop running TSP.exe process(es): PID $pids" -ExitCode 1
    }
    foreach ($info in $running) { $stoppedPids.Add([int]$info.pid) }
    return $stoppedPids.ToArray()
}

function Test-IsReparsePoint {
    param([Parameter(Mandatory = $true)][string]$Path)
    if (-not ([System.IO.Directory]::Exists($Path) -or [System.IO.File]::Exists($Path))) {
        return $false
    }
    $attrs = [System.IO.File]::GetAttributes($Path)
    return (($attrs -band [System.IO.FileAttributes]::ReparsePoint) -ne 0)
}

function Normalize-ReparseTarget {
    param([string]$Target)
    if ([string]::IsNullOrWhiteSpace($Target)) { return '' }
    $t = $Target.Trim()
    if ($t.StartsWith('\??\')) { $t = $t.Substring(4) }
    elseif ($t.StartsWith('\\?\')) { $t = $t.Substring(4) }
    if ($t.Length -gt 3) { $t = $t.TrimEnd('\', '/') }
    return $t
}

function Get-ReparseTarget {
    param([Parameter(Mandatory = $true)][string]$Path)
    if (-not (Test-IsReparsePoint $Path)) { return $null }
    try {
        $item = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
        $linkTargetProp = Get-ObjProp $item 'LinkTarget' $null
        if (-not [string]::IsNullOrWhiteSpace([string]$linkTargetProp)) {
            return (Normalize-ReparseTarget ([string]$linkTargetProp))
        }
        $targetProp = Get-ObjProp $item 'Target' $null
        if ($targetProp -is [System.Array]) {
            if ($targetProp.Count -gt 0) { return (Normalize-ReparseTarget ([string]$targetProp[0])) }
        } elseif (-not [string]::IsNullOrWhiteSpace([string]$targetProp)) {
            return (Normalize-ReparseTarget ([string]$targetProp))
        }
    } catch {
    }
    # Fallback via fsutil for older PowerShell hosts where .Target is unavailable.
    try {
        $out = & fsutil reparsepoint query "$Path" 2>$null
        foreach ($line in @($out)) {
            if ($line -match '(?i)(?:Print Name|Substitute Name)\s*:\s*(.+)$') {
                return (Normalize-ReparseTarget $Matches[1])
            }
        }
    } catch {
    }
    return $null
}

function Measure-DirectoryWithoutReparse {
    param([Parameter(Mandatory = $true)][string]$DirPath)
    $fileCount = [int64]0
    $totalBytes = [int64]0
    $stack = New-Object System.Collections.Generic.Stack[string]
    $stack.Push($DirPath)

    while ($stack.Count -gt 0) {
        $current = $stack.Pop()
        if (Test-IsReparsePoint $current) {
            continue
        }
        $di = New-Object System.IO.DirectoryInfo($current)
        foreach ($entry in $di.EnumerateFileSystemInfos()) {
            $attrs = $entry.Attributes
            if (($attrs -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                continue
            }
            if (($attrs -band [System.IO.FileAttributes]::Directory) -ne 0) {
                $stack.Push($entry.FullName)
            } else {
                $fileCount++
                $totalBytes += ([System.IO.FileInfo]$entry).Length
            }
        }
    }
    return [ordered]@{
        file_count  = $fileCount
        total_bytes = $totalBytes
    }
}

function Get-BaselineIntegritySnapshot {
    param([Parameter(Mandatory = $true)][string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Container)) {
        return [ordered]@{
            exists              = $false
            path                = $Path
            dir_count           = 0
            top_level_files     = 0
            total_files         = [int64]0
            total_bytes         = [int64]0
            directories         = @()
            forbidden_detected  = @()
        }
    }

    $di = New-Object System.IO.DirectoryInfo($Path)
    $dirs = New-Object System.Collections.Generic.List[object]
    $forbidden = New-Object System.Collections.Generic.List[string]
    $topFiles = [int64]0
    $totalFiles = [int64]0
    $totalBytes = [int64]0

    $entries = @($di.EnumerateFileSystemInfos() | Sort-Object Name)
    foreach ($entry in $entries) {
        $name = $entry.Name
        if ($script:ForbiddenBaselineEntries -contains $name.ToLowerInvariant()) {
            $forbidden.Add($name)
        }
        $attrs = $entry.Attributes
        if (($attrs -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            continue
        }
        if (($attrs -band [System.IO.FileAttributes]::Directory) -ne 0) {
            $stats = Measure-DirectoryWithoutReparse $entry.FullName
            $totalFiles += [int64]$stats.file_count
            $totalBytes += [int64]$stats.total_bytes
            $dirs.Add([ordered]@{
                name        = $name
                file_count  = [int64]$stats.file_count
                total_bytes = [int64]$stats.total_bytes
            })
        } else {
            $topFiles++
            $totalFiles++
            $totalBytes += ([System.IO.FileInfo]$entry).Length
        }
    }

    return [ordered]@{
        exists             = $true
        path               = $di.FullName.TrimEnd('\')
        dir_count          = $dirs.Count
        top_level_files    = $topFiles
        total_files        = $totalFiles
        total_bytes        = $totalBytes
        directories        = @($dirs.ToArray())
        forbidden_detected = @($forbidden.ToArray())
    }
}

function Compare-BaselineSnapshots {
    param(
        [Parameter(Mandatory = $true)][object]$Before,
        [Parameter(Mandatory = $true)][object]$After
    )
    $diffs = New-Object System.Collections.Generic.List[string]
    if ([bool]$Before.exists -ne [bool]$After.exists) {
        $diffs.Add("baseline exists changed: $($Before.exists) -> $($After.exists)")
        return $diffs.ToArray()
    }
    if (-not [bool]$Before.exists) {
        return $diffs.ToArray()
    }
    if ([int64]$Before.total_files -ne [int64]$After.total_files) {
        $diffs.Add("total_files changed: $($Before.total_files) -> $($After.total_files)")
    }
    if ([int64]$Before.total_bytes -ne [int64]$After.total_bytes) {
        $diffs.Add("total_bytes changed: $($Before.total_bytes) -> $($After.total_bytes)")
    }
    $beforeMap = @{}
    foreach ($d in @($Before.directories)) { $beforeMap[$d.name] = $d }
    $afterMap = @{}
    foreach ($d in @($After.directories)) { $afterMap[$d.name] = $d }

    foreach ($name in $beforeMap.Keys) {
        if (-not $afterMap.ContainsKey($name)) {
            $diffs.Add("missing directory after cleanup: $name")
            continue
        }
        $b = $beforeMap[$name]
        $a = $afterMap[$name]
        if ([int64]$b.file_count -ne [int64]$a.file_count -or [int64]$b.total_bytes -ne [int64]$a.total_bytes) {
            $diffs.Add("directory '$name' changed: files $($b.file_count)->$($a.file_count), bytes $($b.total_bytes)->$($a.total_bytes)")
        }
    }
    foreach ($name in $afterMap.Keys) {
        if (-not $beforeMap.ContainsKey($name)) {
            $diffs.Add("unexpected new directory after cleanup: $name")
        }
    }
    return $diffs.ToArray()
}

function Read-BaselineManifest {
    param([Parameter(Mandatory = $true)][string]$BaselinePath)
    $manifestPath = Join-Path $BaselinePath 'baseline-manifest.json'
    if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
        return [ordered]@{
            exists     = $false
            path       = $manifestPath
            valid_json = $false
            data       = $null
            error      = $null
        }
    }
    try {
        $raw = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8
        $parsed = $raw | ConvertFrom-Json
        return [ordered]@{
            exists     = $true
            path       = $manifestPath
            valid_json = $true
            data       = $parsed
            error      = $null
        }
    } catch {
        return [ordered]@{
            exists     = $true
            path       = $manifestPath
            valid_json = $false
            data       = $null
            error      = $_.Exception.Message
        }
    }
}

function Get-ManifestDirectoryNames {
    param([object]$ManifestData)
    if ($null -eq $ManifestData) { return @() }
    $names = New-Object System.Collections.Generic.List[string]
    $candidateKeys = @('included_dirs', 'included_directories', 'directories', 'dirs', 'readonly_dirs')
    foreach ($key in $candidateKeys) {
        $val = Get-ObjProp $ManifestData $key $null
        if ($null -eq $val) { continue }
        if ($val -is [System.Collections.IDictionary]) {
            foreach ($k in $val.Keys) { $names.Add([string]$k) }
            break
        } elseif ($val -is [System.Array] -or $val -is [System.Collections.IEnumerable]) {
            if ($val -is [string]) { continue }
            foreach ($item in $val) {
                if ($item -is [string]) {
                    $names.Add($item)
                } elseif ($null -ne $item) {
                    $entryName = Get-ObjProp $item 'name' $null
                    if ([string]::IsNullOrWhiteSpace([string]$entryName)) {
                        $entryName = Get-ObjProp $item 'dir' $null
                    }
                    if ([string]::IsNullOrWhiteSpace([string]$entryName)) {
                        $entryName = Get-ObjProp $item 'path' $null
                    }
                    if (-not [string]::IsNullOrWhiteSpace([string]$entryName)) {
                        $names.Add(([string]$entryName).Trim().TrimEnd('\', '/'))
                    }
                }
            }
            if ($names.Count -gt 0) { break }
        } elseif (@($val.PSObject.Properties).Count -gt 0) {
            foreach ($p in @($val.PSObject.Properties)) {
                $names.Add([string]$p.Name)
            }
            if ($names.Count -gt 0) { break }
        }
    }
    return $names.ToArray()
}

function Assert-ValidRunName {
    param([string]$Name)
    if ([string]::IsNullOrWhiteSpace($Name)) {
        New-EnvError -Message '-RunName is required.' -ExitCode 2
    }
    if ($Name -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$') {
        New-EnvError -Message "Invalid -RunName '$Name'. Must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$." -ExitCode 2
    }
    if ($Name -eq '.' -or $Name -eq '..' -or $Name.Contains('..')) {
        New-EnvError -Message "Invalid -RunName '$Name': path traversal segments are forbidden." -ExitCode 2
    }
}

function Assert-SafeSubdirName {
    param([Parameter(Mandatory = $true)][string]$Name)
    if ([string]::IsNullOrWhiteSpace($Name) -or $Name -match '[\\/:*?"<>|]' -or $Name -eq '.' -or $Name -eq '..' -or $Name.Contains('..')) {
        New-EnvError -Message "Invalid baseline subdirectory name: '$Name'." -ExitCode 2
    }
    if ($script:ForbiddenBaselineEntries -contains $Name.ToLowerInvariant()) {
        New-EnvError -Message "Refusing to link forbidden/writable/sensitive entry from baseline: '$Name'." -ExitCode 2
    }
}

function Remove-ReparsePointOnly {
    param([Parameter(Mandatory = $true)][string]$Path)
    $attrs = [System.IO.File]::GetAttributes($Path)
    if (($attrs -band [System.IO.FileAttributes]::ReparsePoint) -eq 0) {
        New-EnvError -Message "Internal safety error: Remove-ReparsePointOnly called on non-reparse path '$Path'." -ExitCode 2
    }
    if (($attrs -band [System.IO.FileAttributes]::Directory) -ne 0) {
        try {
            # Directory.Delete(path, false) invokes RemoveDirectoryW, unlinking ONLY the junction reparse point.
            [System.IO.Directory]::Delete($Path, $false)
        } catch {
            # Fallback to cmd rmdir (without /S), which also removes only the junction reparse point.
            $null = & cmd.exe /c ("rmdir `"{0}`"" -f $Path)
            if ($LASTEXITCODE -ne 0 -or [System.IO.Directory]::Exists($Path)) {
                New-EnvError -Message "Failed to unlink directory junction '$Path': $($_.Exception.Message)" -ExitCode 1
            }
        }
    } else {
        [System.IO.File]::Delete($Path)
    }
}

function Remove-DirectorySafelyWithoutFollowingReparsePoints {
    <#
    Recursively deletes a directory tree while guaranteeing that NTFS junctions
    and symlinks are NEVER traversed. Every directory deletion uses
    [System.IO.Directory]::Delete($path, $false) after unlinking reparse points
    and deleting regular children. Remove-Item -Recurse is intentionally never used.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$TargetPath,
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][System.Collections.Generic.List[string]]$RemovedJunctions
    )

    $existsDir = [System.IO.Directory]::Exists($TargetPath)
    $existsFile = [System.IO.File]::Exists($TargetPath)
    if (-not $existsDir -and -not $existsFile) {
        return
    }

    $attrs = [System.IO.File]::GetAttributes($TargetPath)
    if (($attrs -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
        $RemovedJunctions.Add($TargetPath)
        Remove-ReparsePointOnly -Path $TargetPath
        return
    }

    if (($attrs -band [System.IO.FileAttributes]::Directory) -eq 0) {
        if (($attrs -band [System.IO.FileAttributes]::ReadOnly) -ne 0) {
            [System.IO.File]::SetAttributes($TargetPath, [System.IO.FileAttributes]::Normal)
        }
        [System.IO.File]::Delete($TargetPath)
        return
    }

    # Enumerate only direct children; inspect attributes before descending.
    $entries = [System.IO.Directory]::GetFileSystemEntries($TargetPath)
    foreach ($child in $entries) {
        $childAttrs = [System.IO.File]::GetAttributes($child)
        if (($childAttrs -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            $RemovedJunctions.Add($child)
            Remove-ReparsePointOnly -Path $child
            continue
        }
        if (($childAttrs -band [System.IO.FileAttributes]::Directory) -ne 0) {
            Remove-DirectorySafelyWithoutFollowingReparsePoints -TargetPath $child -RemovedJunctions $RemovedJunctions
        } else {
            if (($childAttrs -band [System.IO.FileAttributes]::ReadOnly) -ne 0) {
                [System.IO.File]::SetAttributes($child, [System.IO.FileAttributes]::Normal)
            }
            [System.IO.File]::Delete($child)
        }
    }

    if (($attrs -band [System.IO.FileAttributes]::ReadOnly) -ne 0) {
        [System.IO.File]::SetAttributes($TargetPath, [System.IO.FileAttributes]::Directory)
    }
    [System.IO.Directory]::Delete($TargetPath, $false)
}

function Get-RunsInventory {
    param([Parameter(Mandatory = $true)][string]$RootPath)
    if (-not (Test-Path -LiteralPath $RootPath -PathType Container)) {
        return [ordered]@{
            exists = $false
            path   = $RootPath
            runs   = @()
        }
    }
    $list = New-Object System.Collections.Generic.List[object]
    $di = New-Object System.IO.DirectoryInfo($RootPath)
    foreach ($entry in @($di.EnumerateDirectories() | Sort-Object Name)) {
        if (($entry.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            continue
        }
        $dataDir = Join-Path $entry.FullName 'data'
        $userDataDir = Join-Path $dataDir 'user_data'
        $metaPath = Join-Path $entry.FullName 'run-meta.json'
        $meta = $null
        if (Test-Path -LiteralPath $metaPath -PathType Leaf) {
            try { $meta = (Get-Content -LiteralPath $metaPath -Raw -Encoding UTF8 | ConvertFrom-Json) } catch {}
        }
        $junctions = New-Object System.Collections.Generic.List[object]
        if (Test-Path -LiteralPath $dataDir -PathType Container) {
            foreach ($child in [System.IO.Directory]::GetDirectories($dataDir)) {
                if (Test-IsReparsePoint $child) {
                    $target = Get-ReparseTarget $child
                    $junctions.Add([ordered]@{
                        name          = [System.IO.Path]::GetFileName($child)
                        target        = $target
                        target_exists = (-not [string]::IsNullOrWhiteSpace($target) -and (Test-Path -LiteralPath $target -PathType Container))
                    })
                }
            }
        }
        $list.Add([ordered]@{
            name             = $entry.Name
            run_dir          = $entry.FullName
            data_dir         = $dataDir
            has_user_data    = (Test-Path -LiteralPath $userDataDir -PathType Container)
            user_data_is_link = (Test-IsReparsePoint $userDataDir)
            junction_count   = $junctions.Count
            junctions        = @($junctions.ToArray())
            mode             = (Get-ObjProp $meta 'mode' $null)
            created_utc      = (Get-ObjProp $meta 'created_utc' $null)
        })
    }
    return [ordered]@{
        exists = $true
        path   = $di.FullName.TrimEnd('\')
        runs   = @($list.ToArray())
    }
}

function Test-BaselineManifestIntegrity {
    param(
        [Parameter(Mandatory = $true)][string]$BaselinePath,
        [Parameter(Mandatory = $true)][object]$Manifest,
        [Parameter(Mandatory = $true)][object]$Snapshot
    )
    if (-not $Manifest.exists) {
        return [ordered]@{
            checked        = $false
            passed         = $null
            samples_checked = 0
            mismatches     = @()
        }
    }
    if (-not $Manifest.valid_json -or $null -eq $Manifest.data) {
        return [ordered]@{
            checked        = $true
            passed         = $false
            samples_checked = 0
            mismatches     = @("Invalid baseline-manifest.json: $($Manifest.error)")
        }
    }

    $mismatches = New-Object System.Collections.Generic.List[string]
    $samplesChecked = 0

    $snapMap = @{}
    foreach ($d in @($Snapshot.directories)) {
        $snapMap[$d.name] = $d
    }

    $manifestDirs = @(Get-ObjProp $Manifest.data 'directories' @())
    foreach ($entry in $manifestDirs) {
        if ($null -eq $entry) { continue }
        $dirName = [string](Get-ObjProp $entry 'dir' (Get-ObjProp $entry 'name' ''))
        if ([string]::IsNullOrWhiteSpace($dirName)) { continue }

        $expectedFiles = Get-ObjProp $entry 'file_count' $null
        $expectedBytes = Get-ObjProp $entry 'bytes' $null
        if (-not $snapMap.ContainsKey($dirName)) {
            $mismatches.Add("manifest directory missing on disk: $dirName")
            continue
        }
        $actualDir = $snapMap[$dirName]
        if ($null -ne $expectedFiles -and [int64]$actualDir.file_count -ne [int64]$expectedFiles) {
            $mismatches.Add("dir '$dirName' file_count expected $expectedFiles, got $($actualDir.file_count)")
        }
        if ($null -ne $expectedBytes -and [int64]$actualDir.total_bytes -ne [int64]$expectedBytes) {
            $mismatches.Add("dir '$dirName' bytes expected $expectedBytes, got $($actualDir.total_bytes)")
        }

        $samples = Get-ObjProp $entry 'sample_files' $null
        if ($null -ne $samples) {
            $samplePairs = New-Object System.Collections.Generic.List[object]
            if ($samples -is [System.Collections.IDictionary]) {
                foreach ($k in $samples.Keys) {
                    $samplePairs.Add(@{ key = [string]$k; val = $samples[$k] })
                }
            } else {
                foreach ($prop in @($samples.PSObject.Properties)) {
                    $samplePairs.Add(@{ key = [string]$prop.Name; val = $prop.Value })
                }
            }
            foreach ($pair in $samplePairs) {
                $rel = ($pair.key).Replace('/', '\')
                $meta = $pair.val
                $sampleFull = Join-Path $BaselinePath $rel
                $samplesChecked++
                if (-not (Test-Path -LiteralPath $sampleFull -PathType Leaf)) {
                    $mismatches.Add("sample file missing: $rel")
                    continue
                }
                $expHash = [string](Get-ObjProp $meta 'sha256' '')
                if (-not [string]::IsNullOrWhiteSpace($expHash)) {
                    $actHash = (Get-FileHash -LiteralPath $sampleFull -Algorithm SHA256).Hash.ToLowerInvariant()
                    if ($actHash -ne $expHash.ToLowerInvariant()) {
                        $mismatches.Add("sample hash mismatch for $rel")
                    }
                }
            }
        }
    }

    return [ordered]@{
        checked         = $true
        passed          = ($mismatches.Count -eq 0)
        samples_checked = $samplesChecked
        mismatches      = @($mismatches.ToArray())
    }
}

function Invoke-Status {
    $baselineFull = Normalize-FullPath $BaselineDir
    $runsFull = Normalize-FullPath $RunsRoot
    $recommendedDir = Get-RecommendedInstallDir
    $reg = Get-TspRegistryInstall

    $effectiveInstallDir = if (-not [string]::IsNullOrWhiteSpace($InstallDir)) {
        Normalize-FullPath $InstallDir
    } elseif ($reg.found -and -not [string]::IsNullOrWhiteSpace([string]$reg.install_location)) {
        $reg.install_location
    } else {
        $recommendedDir
    }

    $exeInfo = Get-ExeInfo -DirPath $effectiveInstallDir
    $running = @(Get-RunningTspProcesses)
    $manifest = Read-BaselineManifest -BaselinePath $baselineFull
    $baselineSnap = Get-BaselineIntegritySnapshot -Path $baselineFull
    $manifestCheck = if ($baselineSnap.exists) {
        Test-BaselineManifestIntegrity -BaselinePath $baselineFull -Manifest $manifest -Snapshot $baselineSnap
    } else {
        [ordered]@{ checked = $false; passed = $null; samples_checked = 0; mismatches = @() }
    }
    $runsInfo = Get-RunsInventory -RootPath $runsFull

    $manifestSummary = $null
    if ($manifest.valid_json -and $null -ne $manifest.data) {
        $archiveObj = Get-ObjProp $manifest.data 'archive' $null
        $auditObj = Get-ObjProp $manifest.data 'sanitization_audit' $null
        $manifestSummary = [ordered]@{
            baseline_version  = Get-ObjProp $manifest.data 'baseline_version' (Get-ObjProp $manifest.data 'version' $null)
            schema_version    = Get-ObjProp $manifest.data 'schema_version' $null
            generated_at      = Get-ObjProp $manifest.data 'generated_at' (Get-ObjProp $manifest.data 'created_at' $null)
            archive_sha256    = Get-ObjProp $archiveObj 'sha256' (Get-ObjProp $manifest.data 'zip_sha256' $null)
            sanitization_pass = Get-ObjProp $auditObj 'passed' $null
            included_dirs     = @(Get-ManifestDirectoryNames $manifest.data)
        }
    }

    return [ordered]@{
        ok                      = $true
        action                  = 'status'
        timestamp_utc           = (Get-Date).ToUniversalTime().ToString('o')
        fixed_drives            = @(Get-FixedDrivesInfo)
        recommended_install_dir = $recommendedDir
        registry                = $reg
        tsp_exe                 = $exeInfo
        running_processes       = $running
        baseline                = [ordered]@{
            path               = $baselineFull
            exists             = $baselineSnap.exists
            dir_count          = $baselineSnap.dir_count
            total_files        = $baselineSnap.total_files
            total_bytes        = $baselineSnap.total_bytes
            directories        = $baselineSnap.directories
            forbidden_detected = $baselineSnap.forbidden_detected
            manifest_path      = $manifest.path
            manifest_exists    = $manifest.exists
            manifest_valid     = $manifest.valid_json
            manifest_error     = $manifest.error
            manifest_summary   = $manifestSummary
            manifest_integrity = $manifestCheck
        }
        runs                    = $runsInfo
    }
}

function Invoke-Install {
    if ([string]::IsNullOrWhiteSpace($InstallerPath)) {
        New-EnvError -Message '-InstallerPath is required. Reusing an unspecified or unverified installer is forbidden.' -ExitCode 2
    }
    $installerFull = Normalize-FullPath $InstallerPath
    if (-not (Test-Path -LiteralPath $installerFull -PathType Leaf)) {
        New-EnvError -Message "Installer file not found: $installerFull" -ExitCode 2
    }
    if (-not $installerFull.EndsWith('.exe', [System.StringComparison]::OrdinalIgnoreCase)) {
        New-EnvError -Message "Installer must be an .exe file: $installerFull" -ExitCode 2
    }

    $targetInstallDir = if ([string]::IsNullOrWhiteSpace($InstallDir)) {
        Get-RecommendedInstallDir
    } else {
        Normalize-FullPath $InstallDir
    }

    $root = [System.IO.Path]::GetPathRoot($targetInstallDir)
    if ([string]::Equals($targetInstallDir.TrimEnd('\'), $root.TrimEnd('\'), [System.StringComparison]::OrdinalIgnoreCase)) {
        New-EnvError -Message "Refusing to install directly to drive root: $targetInstallDir" -ExitCode 2
    }
    if (Test-NonCanonicalInstallPath $targetInstallDir) {
        New-EnvError -Message "Refusing non-canonical temporary/workspace install directory: $targetInstallDir. Use D:\TSP or C:\TSP." -ExitCode 2
    }

    $baselineFull = Normalize-FullPath $BaselineDir
    $runsFull = Normalize-FullPath $RunsRoot
    if ((Test-PathIsSameOrChild $targetInstallDir $baselineFull) -or
        (Test-PathIsSameOrChild $baselineFull $targetInstallDir) -or
        (Test-PathIsSameOrChild $targetInstallDir $runsFull) -or
        (Test-PathIsSameOrChild $runsFull $targetInstallDir)) {
        New-EnvError -Message "InstallDir '$targetInstallDir' must not overlap BaselineDir '$baselineFull' or RunsRoot '$runsFull'." -ExitCode 2
    }

    $installerHash = (Get-FileHash -LiteralPath $installerFull -Algorithm SHA256).Hash.ToLowerInvariant()
    $installerItem = Get-Item -LiteralPath $installerFull -Force
    $shaVerified = $false
    if (-not [string]::IsNullOrWhiteSpace($ExpectedSha256)) {
        $expectedNorm = $ExpectedSha256.Trim().ToLowerInvariant()
        if ($expectedNorm -notmatch '^[0-9a-f]{64}$') {
            New-EnvError -Message "Invalid -ExpectedSha256 format (must be 64 hex chars): '$ExpectedSha256'" -ExitCode 2
        }
        if ($installerHash -ne $expectedNorm) {
            New-EnvError -Message "Installer SHA-256 mismatch! Expected: $expectedNorm, Actual: $installerHash ($installerFull)" -ExitCode 2
        }
        $shaVerified = $true
    }

    $runningBefore = @(Get-RunningTspProcesses)
    $stoppedPids = @()
    if ($runningBefore.Count -gt 0) {
        if (-not $StopRunning) {
            $pids = ($runningBefore | ForEach-Object { $_.pid }) -join ', '
            New-EnvError -Message "TSP.exe is currently running (PID: $pids). Close TSP or pass -StopRunning before installing." -ExitCode 1
        }
        $stoppedPids = @(Stop-RunningTspProcesses)
    }

    $prevReg = Get-TspRegistryInstall
    $prevExe = Get-ExeInfo -DirPath $targetInstallDir

    $effectiveLogDir = if (-not [string]::IsNullOrWhiteSpace($LogDir)) {
        Normalize-FullPath $LogDir
    } else {
        Join-Path (Split-Path -Parent $baselineFull) 'logs'
    }
    if (-not (Test-Path -LiteralPath $effectiveLogDir -PathType Container)) {
        $null = New-Item -ItemType Directory -Path $effectiveLogDir -Force
    }
    $installLogPath = Join-Path $effectiveLogDir ("tsp-install-{0}.log" -f (Get-Date -Format 'yyyyMMdd-HHmmss'))

    $innoArgs = @(
        '/VERYSILENT',
        '/SUPPRESSMSGBOXES',
        '/NORESTART',
        ('"/DIR={0}"' -f $targetInstallDir),
        ('"/LOG={0}"' -f $installLogPath)
    )

    $proc = Start-Process -FilePath $installerFull -ArgumentList $innoArgs -Wait -PassThru
    $exitCode = [int]$proc.ExitCode
    $logExists = Test-Path -LiteralPath $installLogPath -PathType Leaf
    $logTail = @()
    if ($logExists) {
        $logTail = @(Get-Content -LiteralPath $installLogPath -Tail 20 -ErrorAction SilentlyContinue)
    }

    if ($exitCode -ne 0) {
        New-EnvError -Message "Inno Setup failed with exit code $exitCode. Log: $installLogPath" -ExitCode 1
    }
    if (-not $logExists) {
        New-EnvError -Message "Installer exited 0 but install log was not created: $installLogPath" -ExitCode 1
    }

    $postExe = Get-ExeInfo -DirPath $targetInstallDir
    if (-not $postExe.exists) {
        New-EnvError -Message "Post-install verification failed: TSP.exe not found at $($postExe.path)" -ExitCode 1
    }

    $postReg = Get-TspRegistryInstall
    $regLocationMatches = ($postReg.found -and [string]::Equals([string]$postReg.install_location, $targetInstallDir, [System.StringComparison]::OrdinalIgnoreCase))
    if (-not $regLocationMatches) {
        New-EnvError -Message "Post-install registry verification failed: expected InstallLocation '$targetInstallDir', got '$($postReg.install_location)'." -ExitCode 1
    }

    return [ordered]@{
        ok                         = $true
        action                     = 'install'
        timestamp_utc              = (Get-Date).ToUniversalTime().ToString('o')
        installer                  = [ordered]@{
            path            = $installerFull
            size_bytes      = [int64]$installerItem.Length
            sha256          = $installerHash
            sha256_verified = $shaVerified
            file_version    = [string]$installerItem.VersionInfo.FileVersion
            product_version = [string]$installerItem.VersionInfo.ProductVersion
        }
        install_dir                = $targetInstallDir
        stopped_pids               = $stoppedPids
        installer_exit_code        = $exitCode
        install_log                = $installLogPath
        install_log_tail           = $logTail
        previous_registry_location = $prevReg.install_location
        registry                   = $postReg
        previous_exe               = $prevExe
        installed_exe              = $postExe
        exe_hash_changed           = ($prevExe.sha256 -ne $postExe.sha256)
    }
}

function Resolve-BaselineDirsToLink {
    param(
        [Parameter(Mandatory = $true)][string]$BaselinePath,
        [string[]]$ExplicitDirs
    )
    $selected = New-Object System.Collections.Generic.List[string]
    $source = 'default'

    if ($null -ne $ExplicitDirs -and $ExplicitDirs.Count -gt 0) {
        $source = 'cli'
        foreach ($d in $ExplicitDirs) {
            $name = $d.Trim().TrimEnd('\', '/')
            Assert-SafeSubdirName $name
            $full = Join-Path $BaselinePath $name
            if (-not (Test-Path -LiteralPath $full -PathType Container)) {
                New-EnvError -Message "Requested link directory does not exist in baseline: $full" -ExitCode 2
            }
            if (-not $selected.Contains($name)) { $selected.Add($name) }
        }
    } else {
        $manifest = Read-BaselineManifest -BaselinePath $BaselinePath
        if ($manifest.exists -and -not $manifest.valid_json) {
            New-EnvError -Message "baseline-manifest.json is invalid JSON: $($manifest.error)" -ExitCode 1
        }
        $manifestDirs = @()
        if ($manifest.valid_json) {
            $manifestDirs = @(Get-ManifestDirectoryNames $manifest.data)
        }
        if ($manifestDirs.Count -gt 0) {
            $source = 'manifest'
            foreach ($d in $manifestDirs) {
                $name = $d.Trim().TrimEnd('\', '/')
                Assert-SafeSubdirName $name
                $full = Join-Path $BaselinePath $name
                if (-not (Test-Path -LiteralPath $full -PathType Container)) {
                    New-EnvError -Message "Directory listed in baseline-manifest.json is missing on disk: $full" -ExitCode 1
                }
                if (-not $selected.Contains($name)) { $selected.Add($name) }
            }
        } else {
            $source = 'default'
            foreach ($d in $script:DefaultBaselineLinkDirs) {
                Assert-SafeSubdirName $d
                $full = Join-Path $BaselinePath $d
                if (Test-Path -LiteralPath $full -PathType Container) {
                    $selected.Add($d)
                }
            }
        }
    }

    if ($selected.Count -eq 0) {
        New-EnvError -Message "No read-only baseline directories found to link under: $BaselinePath" -ExitCode 1
    }

    return [ordered]@{
        source = $source
        dirs   = @($selected.ToArray())
    }
}

function Invoke-PrepareRun {
    Assert-ValidRunName $RunName
    $baselineFull = Normalize-FullPath $BaselineDir
    $runsFull = Normalize-FullPath $RunsRoot
    $runDir = Normalize-FullPath (Join-Path $runsFull $RunName)

    if (-not (Test-PathIsStrictChild $runDir $runsFull)) {
        New-EnvError -Message "Run directory '$runDir' must be a strict child of RunsRoot '$runsFull'." -ExitCode 2
    }
    if ((Test-PathIsSameOrChild $runDir $baselineFull) -or (Test-PathIsSameOrChild $baselineFull $runDir)) {
        New-EnvError -Message "Run directory '$runDir' must not overlap BaselineDir '$baselineFull'." -ExitCode 2
    }

    if ($Force -and (Test-Path -LiteralPath $runDir)) {
        $null = Invoke-CleanupRun
    }

    $runDataDir = Join-Path $runDir 'data'
    $userDataDir = Join-Path $runDataDir 'user_data'
    $mode = if ($Empty) { 'empty' } else { 'baseline' }

    $linked = New-Object System.Collections.Generic.List[object]
    $linkSource = 'none'
    $seededPreferences = $false

    if ($Empty) {
        if (Test-Path -LiteralPath $runDataDir -PathType Container) {
            foreach ($child in [System.IO.Directory]::GetFileSystemEntries($runDataDir)) {
                if (Test-IsReparsePoint $child) {
                    New-EnvError -Message "Existing run '$RunName' contains junction(s) and conflicts with -Empty. Pass -Force to recreate." -ExitCode 2
                }
            }
        }
        $null = New-Item -ItemType Directory -Path $runDataDir -Force
        if (Test-IsReparsePoint $userDataDir) {
            New-EnvError -Message "Safety violation: user_data path is a reparse point: $userDataDir" -ExitCode 2
        }
        $null = New-Item -ItemType Directory -Path $userDataDir -Force
    } else {
        if (-not (Test-Path -LiteralPath $baselineFull -PathType Container)) {
            New-EnvError -Message "Baseline data directory not found: $baselineFull" -ExitCode 1
        }
        $resolved = Resolve-BaselineDirsToLink -BaselinePath $baselineFull -ExplicitDirs $LinkDirs
        $linkSource = $resolved.source

        $null = New-Item -ItemType Directory -Path $runDataDir -Force
        if (Test-IsReparsePoint $userDataDir) {
            New-EnvError -Message "Safety violation: user_data path is a reparse point: $userDataDir" -ExitCode 2
        }
        $null = New-Item -ItemType Directory -Path $userDataDir -Force

        # Seed minimal preferences.json inside the isolated writable user_data/ so
        # provider_routing.initialize_routes() does not flag junctioned kline_daily as a legacy v1 workspace.
        $prefsPath = Join-Path $userDataDir 'preferences.json'
        if (-not $NoSeedPreferences -and -not (Test-Path -LiteralPath $prefsPath)) {
            Write-Utf8NoBom -Path $prefsPath -Content '{"provider_routes_version": 3}'
            $seededPreferences = $true
        }

        foreach ($dirName in @($resolved.dirs)) {
            $sourceDir = Normalize-FullPath (Join-Path $baselineFull $dirName)
            $linkPath = Join-Path $runDataDir $dirName
            $linkStatus = 'created'

            if ([System.IO.Directory]::Exists($linkPath) -or [System.IO.File]::Exists($linkPath)) {
                if (-not (Test-IsReparsePoint $linkPath)) {
                    New-EnvError -Message "Existing non-junction entry at '$linkPath' conflicts with baseline link. Pass -Force to recreate." -ExitCode 2
                }
                $existingTarget = Get-ReparseTarget $linkPath
                if ([string]::Equals($existingTarget, $sourceDir, [System.StringComparison]::OrdinalIgnoreCase)) {
                    $linkStatus = 'reused'
                } else {
                    New-EnvError -Message "Existing junction '$linkPath' points to '$existingTarget' instead of '$sourceDir'. Pass -Force to recreate." -ExitCode 2
                }
            } else {
                $null = New-Item -ItemType Junction -Path $linkPath -Target $sourceDir
                if (-not (Test-IsReparsePoint $linkPath)) {
                    New-EnvError -Message "Failed to verify ReparsePoint attribute after creating junction: $linkPath" -ExitCode 1
                }
            }

            $linked.Add([ordered]@{
                name   = $dirName
                link   = $linkPath
                target = $sourceDir
                status = $linkStatus
            })
        }
    }

    $reg = Get-TspRegistryInstall
    $resolvedInstallDir = if (-not [string]::IsNullOrWhiteSpace($InstallDir)) {
        Normalize-FullPath $InstallDir
    } elseif ($reg.found -and -not [string]::IsNullOrWhiteSpace([string]$reg.install_location)) {
        $reg.install_location
    } else {
        Get-RecommendedInstallDir
    }
    $tspExe = Join-Path $resolvedInstallDir 'TSP.exe'

    $metaPath = Join-Path $runDir 'run-meta.json'
    $metaObj = [ordered]@{
        run_name           = $RunName
        mode               = $mode
        created_utc        = (Get-Date).ToUniversalTime().ToString('o')
        baseline_dir       = if ($Empty) { $null } else { $baselineFull }
        run_data_dir       = $runDataDir
        user_data_dir      = $userDataDir
        seeded_preferences = $seededPreferences
        link_source        = $linkSource
        linked_dirs        = @($linked | ForEach-Object { $_.name })
    }
    Write-Utf8NoBom -Path $metaPath -Content ($metaObj | ConvertTo-Json -Depth 6)

    $launchPs = "`$env:DATA_DIR = '$runDataDir'; Start-Process -FilePath '$tspExe'"
    $launchCmd = "set `"DATA_DIR=$runDataDir`" && start `"`" `"$tspExe`""

    return [ordered]@{
        ok                 = $true
        action             = 'prepare-run'
        timestamp_utc      = (Get-Date).ToUniversalTime().ToString('o')
        run_name           = $RunName
        mode               = $mode
        run_dir            = $runDir
        run_data_dir       = $runDataDir
        user_data_dir      = $userDataDir
        seeded_preferences = $seededPreferences
        baseline_dir       = if ($Empty) { $null } else { $baselineFull }
        link_source        = $linkSource
        linked_dirs        = @($linked.ToArray())
        env                = [ordered]@{ DATA_DIR = $runDataDir }
        tsp_exe            = $tspExe
        tsp_exe_exists     = (Test-Path -LiteralPath $tspExe -PathType Leaf)
        launch_powershell  = $launchPs
        launch_cmd         = $launchCmd
    }
}

function Invoke-CleanupRun {
    Assert-ValidRunName $RunName
    $baselineFull = Normalize-FullPath $BaselineDir
    $runsFull = Normalize-FullPath $RunsRoot
    $runDir = Normalize-FullPath (Join-Path $runsFull $RunName)

    if (-not (Test-PathIsStrictChild $runDir $runsFull)) {
        New-EnvError -Message "Refusing cleanup: '$runDir' is not a strict child of RunsRoot '$runsFull'." -ExitCode 2
    }
    if ((Test-PathIsSameOrChild $runDir $baselineFull) -or (Test-PathIsSameOrChild $baselineFull $runDir)) {
        New-EnvError -Message "Refusing cleanup: '$runDir' overlaps BaselineDir '$baselineFull'." -ExitCode 2
    }

    $beforeBaseline = Get-BaselineIntegritySnapshot -Path $baselineFull

    if (-not ([System.IO.Directory]::Exists($runDir) -or [System.IO.File]::Exists($runDir))) {
        return [ordered]@{
            ok                   = $true
            action               = 'cleanup-run'
            timestamp_utc        = (Get-Date).ToUniversalTime().ToString('o')
            run_name             = $RunName
            run_dir              = $runDir
            already_clean        = $true
            stopped_pids         = @()
            unlinked_junctions   = @()
            baseline_verified    = $true
            baseline_before      = $beforeBaseline
            baseline_after       = $beforeBaseline
        }
    }

    $running = @(Get-RunningTspProcesses)
    $stoppedPids = @()
    if ($running.Count -gt 0) {
        if (-not $StopRunning) {
            $pids = ($running | ForEach-Object { $_.pid }) -join ', '
            New-EnvError -Message "TSP.exe is currently running (PID: $pids). Close TSP or pass -StopRunning before cleanup-run." -ExitCode 1
        }
        $stoppedPids = @(Stop-RunningTspProcesses)
    }

    $removedJunctions = New-Object System.Collections.Generic.List[string]
    Remove-DirectorySafelyWithoutFollowingReparsePoints -TargetPath $runDir -RemovedJunctions $removedJunctions

    if ([System.IO.Directory]::Exists($runDir) -or [System.IO.File]::Exists($runDir)) {
        New-EnvError -Message "Cleanup incomplete: run directory still exists at $runDir" -ExitCode 1
    }

    $afterBaseline = Get-BaselineIntegritySnapshot -Path $baselineFull
    $diffs = @(Compare-BaselineSnapshots -Before $beforeBaseline -After $afterBaseline)
    if ($diffs.Count -gt 0) {
        New-EnvError -Message ("CRITICAL: baseline_data integrity check failed after cleanup: " + ($diffs -join '; ')) -ExitCode 1
    }

    $manifestCheck = [ordered]@{ checked = $false; passed = $null; samples_checked = 0; mismatches = @() }
    if ($afterBaseline.exists) {
        $manifest = Read-BaselineManifest -BaselinePath $baselineFull
        if ($manifest.exists) {
            $manifestCheck = Test-BaselineManifestIntegrity -BaselinePath $baselineFull -Manifest $manifest -Snapshot $afterBaseline
            if (-not $manifestCheck.passed) {
                New-EnvError -Message ("CRITICAL: baseline-manifest.json integrity check failed after cleanup: " + ($manifestCheck.mismatches -join '; ')) -ExitCode 1
            }
        }
    }

    return [ordered]@{
        ok                 = $true
        action             = 'cleanup-run'
        timestamp_utc      = (Get-Date).ToUniversalTime().ToString('o')
        run_name           = $RunName
        run_dir            = $runDir
        already_clean      = $false
        stopped_pids       = $stoppedPids
        unlinked_junctions = @($removedJunctions.ToArray())
        baseline_verified  = $true
        manifest_integrity = $manifestCheck
        baseline_before    = $beforeBaseline
        baseline_after     = $afterBaseline
    }
}

function Write-TextSummary {
    param([Parameter(Mandatory = $true)][System.Collections.IDictionary]$Result)
    switch ($Result.action) {
        'status' {
            Write-Output "=== TSP CUA Environment Status ==="
            $drivesStr = (@($Result.fixed_drives) | ForEach-Object { "$($_.name) ($($_.free_gb) GB free / $($_.total_gb) GB)" }) -join ', '
            Write-Output "Fixed Drives     : $drivesStr"
            Write-Output "Recommended Dir  : $($Result.recommended_install_dir)"
            Write-Output "Registry Found   : $($Result.registry.found)"
            if ($Result.registry.found) {
                Write-Output "Registry Path    : $($Result.registry.install_location) (version: $($Result.registry.display_version))"
                if ($Result.registry.is_non_canonical_path) {
                    Write-Output "WARNING          : Installed in non-canonical/temporary path!"
                }
            }
            Write-Output "TSP.exe          : $($Result.tsp_exe.path) (exists=$($Result.tsp_exe.exists))"
            if ($Result.tsp_exe.exists) {
                Write-Output "  Version        : $($Result.tsp_exe.product_version) (FileVersion=$($Result.tsp_exe.file_version))"
                Write-Output "  SHA-256        : $($Result.tsp_exe.sha256)"
                Write-Output "  TSP.exe.config : $($Result.tsp_exe.has_exe_config)"
            }
            Write-Output "Running TSP PIDs : $(@($Result.running_processes).Count)"
            Write-Output "Baseline Dir     : $($Result.baseline.path) (exists=$($Result.baseline.exists))"
            if ($Result.baseline.exists) {
                Write-Output "  Dirs / Files   : $($Result.baseline.dir_count) dirs, $($Result.baseline.total_files) files, $([Math]::Round($Result.baseline.total_bytes / 1MB, 2)) MB"
                Write-Output "  Manifest       : exists=$($Result.baseline.manifest_exists), valid=$($Result.baseline.manifest_valid), integrity_passed=$($Result.baseline.manifest_integrity.passed) (samples=$($Result.baseline.manifest_integrity.samples_checked))"
                if (@($Result.baseline.forbidden_detected).Count -gt 0) {
                    Write-Output "  WARNING        : Forbidden entries in baseline: $($Result.baseline.forbidden_detected -join ', ')"
                }
            }
            Write-Output "Runs Root        : $($Result.runs.path) (count=$(@($Result.runs.runs).Count))"
            foreach ($r in @($Result.runs.runs)) {
                Write-Output "  - $($r.name) [mode=$($r.mode), junctions=$($r.junction_count), user_data=$($r.has_user_data)]"
            }
        }
        'install' {
            Write-Output "=== TSP Silent Overwrite Install Complete ==="
            Write-Output "Installer        : $($Result.installer.path)"
            Write-Output "Installer SHA256 : $($Result.installer.sha256) (verified=$($Result.installer.sha256_verified))"
            Write-Output "Install Dir      : $($Result.install_dir)"
            Write-Output "Registry Path    : $($Result.registry.install_location) (version=$($Result.registry.display_version))"
            Write-Output "TSP.exe SHA256   : $($Result.installed_exe.sha256) (changed=$($Result.exe_hash_changed))"
            Write-Output "Install Log      : $($Result.install_log)"
        }
        'prepare-run' {
            Write-Output "=== Isolated Run Prepared ==="
            Write-Output "Run Name         : $($Result.run_name) (mode=$($Result.mode))"
            Write-Output "DATA_DIR         : $($Result.run_data_dir)"
            Write-Output "Writable Dir     : $($Result.user_data_dir)"
            Write-Output "Linked Dirs      : $(@($Result.linked_dirs).Count) (source=$($Result.link_source))"
            foreach ($l in @($Result.linked_dirs)) {
                Write-Output "  - $($l.name) [$($l.status)] -> $($l.target)"
            }
            Write-Output "Launch (PS)      : $($Result.launch_powershell)"
            Write-Output "Launch (CMD)     : $($Result.launch_cmd)"
        }
        'cleanup-run' {
            Write-Output "=== Isolated Run Cleaned ==="
            Write-Output "Run Name         : $($Result.run_name) (already_clean=$($Result.already_clean))"
            Write-Output "Unlinked Points  : $(@($Result.unlinked_junctions).Count)"
            foreach ($j in @($Result.unlinked_junctions)) {
                Write-Output "  - $j"
            }
            Write-Output "Baseline Intact  : $($Result.baseline_verified) ($($Result.baseline_after.dir_count) dirs, $($Result.baseline_after.total_files) files, $($Result.baseline_after.total_bytes) bytes)"
        }
    }
}

try {
    $result = switch ($Action) {
        'status'      { Invoke-Status }
        'install'     { Invoke-Install }
        'prepare-run' { Invoke-PrepareRun }
        'cleanup-run' { Invoke-CleanupRun }
        default       { New-EnvError -Message "Unsupported action: $Action" -ExitCode 2 }
    }

    if ($Json) {
        $result | ConvertTo-Json -Depth 10
    } else {
        Write-TextSummary -Result $result
    }
    exit 0
} catch {
    $code = 1
    if ($null -ne $_.Exception -and $null -ne $_.Exception.Data -and $null -ne $_.Exception.Data['ExitCode']) {
        $code = [int]$_.Exception.Data['ExitCode']
    }
    $errMsg = $_.Exception.Message
    if ($Json) {
        [ordered]@{
            ok        = $false
            action    = $Action
            exit_code = $code
            error     = $errMsg
        } | ConvertTo-Json -Depth 6
    } else {
        [Console]::Error.WriteLine("[cua_tsp_env] ERROR (exit $code): $errMsg")
    }
    exit $code
}
