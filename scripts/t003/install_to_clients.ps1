#Requires -Version 5.1
<#
.SYNOPSIS
Preview or install the public SIMPACK skill and create private stdio snippets.
.DESCRIPTION
The default is a read-only preview. Only -Apply creates files. Existing client
settings are never edited. Keep the bundle and the selected profile in place.
.EXAMPLE
./scripts/t003/install_to_clients.ps1 -DryRun -Clients Orca,Codex
.EXAMPLE
./scripts/t003/install_to_clients.ps1 -Apply -PythonPath $python -ProfilePath $profileFile
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [Alias('Install')][switch]$Apply,
    [string]$TargetRoot = $HOME,
    [Alias('SkillRoot')][string]$SkillsRoot,
    [Alias('OutputDir')][string]$OutputDirectory,
    [Alias('Python')][string]$PythonPath = $env:SIMPACK_PYTHON,
    [Alias('Config', 'Profile')][string]$ProfilePath,
    [Alias('Client')][string[]]$Clients = @('All'),
    [Alias('SkipSkill')][switch]$ConfigOnly,
    [switch]$SkillOnly,
    [switch]$AsJson
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$utf8 = [System.Text.UTF8Encoding]::new($false)
$windowsHost = [System.IO.Path]::DirectorySeparatorChar -eq '\'
if ($Apply -and $DryRun) { throw 'Choose either -DryRun or -Apply.' }
if ($SkillOnly -and $ConfigOnly) { throw 'Choose either -SkillOnly or -ConfigOnly.' }

function Get-LocalFullPath([string]$Value) {
    if ([string]::IsNullOrWhiteSpace($Value) -or $Value -match '^[\\/]{2}|[\x00-\x1f]' -or
        ($windowsHost -and ($Value -replace '^[a-zA-Z]:[\\/]', '') -match ':')) {
        throw 'Expected a local filesystem path.'
    }
    if (-not [System.IO.Path]::IsPathRooted($Value)) {
        $Value = Join-Path -Path (Get-Location).ProviderPath -ChildPath $Value
    }
    return [System.IO.Path]::GetFullPath($Value)
}

function Assert-PlainPath([string]$FullPath, [switch]$Destination) {
    $volume = [System.IO.Path]::GetPathRoot($FullPath)
    if (-not $volume -or $FullPath -match '^[\\/]{2}') { throw 'Network paths are disabled.' }
    $parts = $FullPath.Substring($volume.Length).Split([System.IO.Path]::DirectorySeparatorChar,
        [System.StringSplitOptions]::RemoveEmptyEntries)
    if ($windowsHost) {
        if ($Destination -and (
            $volume[0] -in 'Y','Z' -or
            ($volume[0] -eq 'L' -and $parts.Count -and $parts[0] -eq 'Codex') -or
            ($parts.Count -ge 2 -and $parts[0] -eq 'Program Files' -and $parts[1] -like 'Simpack-*')
        )) { throw 'Read-only destination.' }
        if ([System.IO.DriveInfo]::new($volume).DriveType -eq [System.IO.DriveType]::Network) {
            throw 'Network drives are disabled.'
        }
    }
    $current = $volume
    foreach ($part in $parts) {
        if ($windowsHost -and ($part -match '[. ]$|^(con|prn|aux|nul|com\d|lpt\d)(\.|$)')) {
            throw 'Unsafe filesystem component.'
        }
        $current = [System.IO.Path]::Combine($current, $part)
        if (Test-Path -LiteralPath $current) {
            $item = Get-Item -LiteralPath $current -Force
            if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
                throw 'Refusing links and junctions.'
            }
            if (-not $item.PSIsContainer -and $current -ne $FullPath) {
                throw 'A parent is not a directory.'
            }
        }
    }
}

$repo = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
$source = Join-Path $repo 'packages/simpack-skill'
$launcher = Join-Path $repo 'packages/simpack-mcp/run_server.py'
$target = Get-LocalFullPath $TargetRoot
if (-not $SkillsRoot) { $SkillsRoot = Join-Path $target '.agents/skills' }
if (-not $OutputDirectory) { $OutputDirectory = Join-Path $target '.simpack-mcp/clients' }
$skill = Join-Path (Get-LocalFullPath $SkillsRoot) 'simpack-skill'
$output = Get-LocalFullPath $OutputDirectory

$plan = [ordered]@{}
$snippets = [ordered]@{}
$skillFiles = @(
    'SKILL.md', 'profiles/public.example.json', 'profiles/local.template.json',
    'references/01_topology_and_markers.md', 'references/02_elements_and_forces.md',
    'references/03_flexible_bodies_fbi.md', 'references/04_solvers_and_debugging.md',
    'references/05_qtscript_sjs_patterns.md', 'references/06_cosim_cse_fmu_and_ur.md',
    'references/07_rail_and_drivetrain.md', 'references/08_version_migration_2021x_to_2027.md',
    'references/09_common_errors_and_diagnostics.md'
)
if (-not $ConfigOnly) {
    foreach ($relative in $skillFiles) {
        $file = Join-Path $source $relative
        Assert-PlainPath $file
        if (-not [System.IO.File]::Exists($file) -or [System.IO.FileInfo]::new($file).Length -gt 131072) {
            throw "Missing or oversized Skill file: $relative"
        }
        $plan[(Join-Path $skill $relative)] = [System.IO.File]::ReadAllBytes($file)
    }
}

if (-not $SkillOnly) {
    $supported = @('Orca', 'Codex', 'Gemini', 'Grok', 'Antigravity')
    $selected = @($Clients -split ',' | ForEach-Object { $_.Trim() } | Select-Object -Unique)
    foreach ($client in $selected) {
        if ($client -ne 'All' -and $client -notin $supported) { throw 'Unknown client.' }
    }
    if ('All' -in $selected) { $selected = $supported }
    if (-not $selected.Count) { throw 'Choose at least one client.' }
    if (-not $ProfilePath) { $ProfilePath = Join-Path $source 'profiles/public.example.json' }
    $profileFile = Get-LocalFullPath $ProfilePath
    foreach ($inputFile in $launcher, $profileFile) {
        Assert-PlainPath $inputFile
        if (-not [System.IO.File]::Exists($inputFile)) { throw 'Missing server launcher or profile.' }
    }
    if (-not $PythonPath) { $PythonPath = 'python' }
    if ($PythonPath -match '[\\/]') {
        $pythonExe = Get-LocalFullPath $PythonPath
    } else {
        if ($PythonPath -notmatch '^[\w.-]+$') { throw 'Pass only a Python executable.' }
        $command = Get-Command -Name $PythonPath -CommandType Application -ErrorAction SilentlyContinue |
            Select-Object -First 1
        $pythonExe = if ($command) { $command.Source } else { $PythonPath }
    }
    if ($Apply) {
        if (-not [System.IO.File]::Exists($pythonExe) -or $pythonExe -match '[\\/]WindowsApps[\\/]python.*\.exe$') {
            throw 'Specify an installed Python 3.12+ with -PythonPath.'
        }
        # Preview must not start a process. On apply, check prerequisites before any writes.
        $requirements = @'
import sqlite3
import sys
if sys.version_info < (3, 12):
    sys.exit(1)
db = sqlite3.connect(':memory:')
db.execute('CREATE VIRTUAL TABLE probe USING fts5(value)')
db.close()
'@
        & $pythonExe -B -I -c $requirements
        if ($LASTEXITCODE -ne 0) { throw 'Python 3.12+ with SQLite FTS5 is required.' }
        $probe = & $pythonExe -B -I $launcher --config $profileFile --client-json
        if ($LASTEXITCODE -ne 0) { throw 'Profile or Python validation failed.' }
        $server = ($probe -join [Environment]::NewLine | ConvertFrom-Json).mcpServers.simpack
    } else {
        $server = [ordered]@{ command = $pythonExe; args = @('-B', $launcher, '--config', $profileFile) }
    }
    $json = ConvertTo-Json -InputObject ([ordered]@{ mcpServers = @{ simpack = $server } }) -Depth 8
    # JSON basic string escaping is also valid for these TOML string/array values.
    $toml = @(
        '[mcp_servers.simpack]'
        ('command = ' + (ConvertTo-Json -InputObject $server.command -Compress))
        ('args = ' + (ConvertTo-Json -InputObject $server.args -Compress))
    ) -join [Environment]::NewLine
    if ('Orca' -in $selected) { $snippets['orca.mcp.json'] = $json }
    if ('Codex' -in $selected) { $snippets['codex.config.toml'] = $toml }
    if ('Gemini' -in $selected) { $snippets['gemini.settings.json'] = $json }
    if ('Grok' -in $selected) {
        $snippets['grok.config.toml'] = $toml
        $snippets['grok.mcp.json'] = $json
    }
    if ('Antigravity' -in $selected) { $snippets['antigravity.mcp_config.json'] = $json }
    foreach ($name in $snippets.Keys) {
        $plan[(Join-Path $output $name)] = $utf8.GetBytes($snippets[$name] + [Environment]::NewLine)
    }
}

# Preflight the entire plan. Never overwrite files or recursively copy a working tree.
$actions = foreach ($path in $plan.Keys) {
    Assert-PlainPath $path -Destination
    $state = 'create'
    if (Test-Path -LiteralPath $path) {
        $state = 'conflict'
        if ([System.IO.File]::Exists($path) -and [System.IO.FileInfo]::new($path).Length -eq $plan[$path].Length) {
            $same = [System.Linq.Enumerable]::SequenceEqual(
                [System.IO.File]::ReadAllBytes($path), [byte[]]$plan[$path])
            if ($same) { $state = 'unchanged' }
        }
    }
    [pscustomobject]@{ path = $path; state = $state }
}
if ($Apply) {
    if ('conflict' -in @($actions | ForEach-Object { $_.state })) {
        throw 'An existing file differs. Review the preview or select a different destination.'
    }
    foreach ($action in $actions) {
        if ($action.state -eq 'unchanged') { continue }
        $path = $action.path
        Assert-PlainPath $path -Destination
        [void][System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($path))
        Assert-PlainPath $path -Destination
        $stream = [System.IO.File]::Open($path, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write)
        try { $stream.Write($plan[$path], 0, $plan[$path].Length) } finally { $stream.Dispose() }
        $action.state = 'created'
    }
}

if ($AsJson) {
    [pscustomobject]@{ dryRun = (-not $Apply); files = @($actions); snippets = $snippets } |
        ConvertTo-Json -Depth 8
} else {
    if ($Apply) { Write-Output 'Applied. Client settings were left untouched.' }
    else { Write-Output 'DRY RUN - no files written. Use -Apply to create the listed files.' }
    foreach ($action in $actions) { Write-Output "$($action.state)  $($action.path)" }
    if ($snippets.Count) { Write-Output 'Private snippets contain local paths. Merge only the chosen entry.' }
}
