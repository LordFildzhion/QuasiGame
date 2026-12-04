[CmdletBinding()]
param(
    [string]$Root = '',
    [string]$Folder = 'launch'
)

$ErrorActionPreference = 'Stop'

if ($Root -eq '') {
    $candidate = Split-Path -Parent $PSScriptRoot
    if (Test-Path -LiteralPath (Join-Path $candidate 'bin\quickStimulus.exe') -PathType Leaf) {
        $Root = $candidate
    } else {
        throw 'Cannot locate the Resonance distribution root. Pass -Root with the path to the Resonance folder.'
    }
}
$rootPath = [IO.Path]::GetFullPath($Root)
if (-not (Test-Path -LiteralPath (Join-Path $rootPath 'bin') -PathType Container)) {
    throw "Not a distribution root (no bin\ inside): $rootPath"
}
$launchPath = Join-Path $rootPath $Folder
New-Item -ItemType Directory -Force -Path $launchPath | Out-Null

$builtInIcons = @{ configurator = 101; recorder = 102; messagesender = 103; generator = 103 }

function Find-Executable([string]$name) {
    $direct = Join-Path $rootPath "bin\$name.exe"
    if (Test-Path -LiteralPath $direct -PathType Leaf) { return $direct }
    foreach ($sub in Get-ChildItem -LiteralPath (Join-Path $rootPath 'bin') -Directory) {
        $nested = Join-Path $sub.FullName "$name.exe"
        if (Test-Path -LiteralPath $nested -PathType Leaf) { return $nested }
    }
    return $null
}

$shell = New-Object -ComObject WScript.Shell
$written = New-Object System.Collections.Generic.List[string]
$withoutIcon = New-Object System.Collections.Generic.List[string]

foreach ($launcher in Get-ChildItem -LiteralPath $rootPath -Filter '*.bat' -File | Sort-Object Name) {
    $text = Get-Content -LiteralPath $launcher.FullName -Raw
    if ($text -match '(?im)^\s*rem\s+launchbar\s*:\s*hide\b') { continue }

    $icon = $null
    if ($text -match '(?i)--builtIn\s+([A-Za-z0-9_]+)') {
        $exe = Find-Executable 'quickStimulus'
        $id = $builtInIcons[$matches[1].ToLowerInvariant()]
        if ($exe) {
            if ($id) { $icon = "$exe,-$id" } else { $icon = "$exe,0" }
        }
    } elseif ($text -match '(?i)([A-Za-z0-9_.\-]+)\.exe\b') {
        $exe = Find-Executable $matches[1]
        if ($exe) { $icon = "$exe,0" }
    } else {
        continue
    }

    $name = $launcher.BaseName
    $shortcut = $shell.CreateShortcut((Join-Path $launchPath "$name.lnk"))
    $shortcut.TargetPath = $launcher.FullName
    $shortcut.WorkingDirectory = $rootPath
    $shortcut.Description = "Resonance: $name.bat"
    $shortcut.WindowStyle = 7
    if ($icon) { $shortcut.IconLocation = $icon } else { $withoutIcon.Add($name) }
    $shortcut.Save()
    $written.Add("$name.lnk")
}

Get-ChildItem -LiteralPath $launchPath -Filter '*.lnk' -File |
    Where-Object { -not $written.Contains($_.Name) } |
    ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force }

Write-Host "$($written.Count) launcher shortcuts in $launchPath"
if ($withoutIcon.Count -gt 0) {
    Write-Warning ("No executable found for: " + ($withoutIcon -join ', ') +
                   " -- those shortcuts wear the default icon")
}
