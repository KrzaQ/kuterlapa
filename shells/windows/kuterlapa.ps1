# Kuterlapa's tasks on Windows: what the root Makefile's targets do on
# macOS, for `make` on Windows (shells/windows/windows.mk calls this script).
#
#   kuterlapa.ps1 <task> [arguments]
#
# Tasks: help <makefiles...>, build, test, install, run, stop, logs,
# push <remotes...>, hooks, check-private, clean.
#
# Windows ignores case in file names, so the core (kuterlapa.exe) lives in
# a core\ folder next to the app (Kuterlapa.exe).

param(
    [Parameter(Position = 0)][string]$Task = "help",
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA "Programs\Kuterlapa"),
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest = @()
)

$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$Build = Join-Path $Repo "build\windows"
$Home_ = if ($env:HOME) { $env:HOME } else { $env:USERPROFILE }
$State = Join-Path $(if ($env:XDG_STATE_HOME) { $env:XDG_STATE_HOME } else { Join-Path $Home_ ".local\state" }) "kuterlapa"
$Data = Join-Path $(if ($env:XDG_DATA_HOME) { $env:XDG_DATA_HOME } else { Join-Path $Home_ ".local\share" }) "kuterlapa"
$Config = Join-Path $(if ($env:XDG_CONFIG_HOME) { $env:XDG_CONFIG_HOME } else { Join-Path $Home_ ".config" }) "kuterlapa"
$BinDir = Join-Path $Home_ ".local\bin"
$RunKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"

# rustup puts cargo on the PATH only of windows opened after it ran.
$CargoBin = Join-Path $Home_ ".cargo\bin"
if ((Test-Path $CargoBin) -and -not (($env:PATH -split ";") -contains $CargoBin)) {
    $env:PATH = "$CargoBin;$env:PATH"
}

# Runs a program and stops the task when it fails.
function Invoke([string]$Program, [string[]]$Arguments, [string]$Folder = $Repo) {
    Write-Host "> $Program $($Arguments -join ' ')"
    Push-Location $Folder
    try {
        & $Program @Arguments
        if ($LASTEXITCODE -ne 0) { throw "$Program failed ($LASTEXITCODE)" }
    } finally {
        Pop-Location
    }
}

# One request to one of Kuterlapa's sockets: on Windows the socket file
# holds a port and a token (docs/protocol.md). $null when nothing answers.
function Request([string]$Socket, [string]$Line) {
    $path = Join-Path $State $Socket
    if (-not (Test-Path $path)) { return $null }
    try {
        $port, $token = (Get-Content $path -Raw).Trim() -split " "
        $client = New-Object System.Net.Sockets.TcpClient
        $client.Connect("127.0.0.1", [int]$port)
        $client.ReceiveTimeout = 5000
        $stream = $client.GetStream()
        $bytes = [System.Text.Encoding]::UTF8.GetBytes("$token`n$Line`n")
        $stream.Write($bytes, 0, $bytes.Length)
        $reader = New-Object System.IO.StreamReader($stream)
        $answer = $reader.ReadToEnd().Trim()
        $client.Close()
        return $answer
    } catch {
        return $null
    }
}

function Running { @(Get-Process -Name Kuterlapa -ErrorAction SilentlyContinue).Count -gt 0 }

function Help([string[]]$Makefiles) {
    $rows = foreach ($file in $Makefiles) {
        Select-String -Path (Join-Path $Repo $file) -Pattern '^([a-zA-Z0-9_-]+):.*?## (.*)$' |
            ForEach-Object { [pscustomobject]@{ Name = $_.Matches[0].Groups[1].Value; Text = $_.Matches[0].Groups[2].Value } }
    }
    $rows = @($rows | Sort-Object Name -Unique)
    $width = [Math]::Max(12, ($rows | ForEach-Object { $_.Name.Length } | Measure-Object -Maximum).Maximum)
    foreach ($row in $rows) { Write-Host ("  " + $row.Name.PadRight($width) + "  " + $row.Text) }
}

function Build {
    if (-not (Test-Path (Join-Path $Repo "lejce\Cargo.toml"))) { Invoke git @("submodule", "update", "--init", "lejce") }
    Invoke cargo @("build", "--release") (Join-Path $Repo "core")
    Invoke dotnet @("publish", "shells\windows\Kuterlapa", "-c", "Release", "-r", "win-x64", "--self-contained", "false",
        "-o", $Build, "-nologo", "-v", "q")
    New-Item -ItemType Directory -Force (Join-Path $Build "core") | Out-Null
    Copy-Item (Join-Path $Repo "core\target\release\kuterlapa.exe") (Join-Path $Build "core\kuterlapa.exe")
}

function Test {
    Invoke cargo @("test") (Join-Path $Repo "core")
    Invoke dotnet @("build", "shells\windows\Kuterlapa", "-c", "Release", "-nologo", "-v", "q", "-o", (Join-Path $Repo "build\test"))
    foreach ($provider in "speech", "voice", "embed") {
        Invoke uv @("run", "--no-project", "python", "-c",
            "import pathlib; [compile(p.read_text(encoding='utf-8'), str(p), 'exec') for p in pathlib.Path('src').rglob('*.py')]") (Join-Path $Repo "providers\$provider")
    }
    Invoke uv @("run", "--no-project", "python", "-c",
        "import pathlib; [compile(p.read_text(encoding='utf-8'), str(p), 'exec') for p in pathlib.Path('.').glob('*/*.py')]") (Join-Path $Repo "tools")
}

# Quits the app and waits until it is gone (the core and the providers stop
# with it). A dictation that runs now would be lost: first wait for it to
# end, at most two minutes, and a moment more for its text to be typed.
function Stop {
    if (-not (Running)) { return }
    for ($i = 0; $i -lt 240; $i++) {
        # Not $state: PowerShell ignores case in names, and Request reads
        # $State, the state folder, through this function's scope.
        $dictation = Request "speech.sock" "status"
        if (-not $dictation -or $dictation -eq "idle") {
            if ($i -gt 0) { Start-Sleep -Seconds 2 }
            break
        }
        if ($i -eq 0) { Write-Host "waiting for the dictation to end ($dictation)" }
        Start-Sleep -Milliseconds 500
    }
    $answer = Request "shell.sock" "quit"
    for ($i = 0; $i -lt 150; $i++) {
        if (-not (Running)) { return }
        Start-Sleep -Milliseconds 200
    }
    # An older build without "quit", or one that hangs.
    Write-Host "Kuterlapa did not quit ($answer); stopping it"
    Stop-Process -Name Kuterlapa -ErrorAction SilentlyContinue
}

function Run {
    $app = Join-Path $InstallDir "Kuterlapa.exe"
    if (-not (Test-Path $app)) { throw "$app is missing: run make install first" }
    # An app that is still quitting would make the new one exit at once
    # (one Kuterlapa at a time): wait for it to be gone.
    for ($i = 0; $i -lt 150 -and (Running); $i++) { Start-Sleep -Milliseconds 200 }
    # Through Explorer, as from the Start menu: a program started from this
    # one would stay in its job object, and the program that ran make (an
    # editor, an assistant's terminal) may close that job and end
    # Kuterlapa with it.
    Start-Process -FilePath "explorer.exe" -ArgumentList ('"' + $app + '"')
}

function Install {
    Build
    $wasRunning = Running
    Stop
    New-Item -ItemType Directory -Force $InstallDir, $BinDir | Out-Null
    # /MIR: files of an older version that this one no longer has go too.
    robocopy $Build $InstallDir /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "robocopy failed ($LASTEXITCODE)" }
    # The command-line client, next to the providers that uv installs.
    Copy-Item (Join-Path $InstallDir "core\kuterlapa.exe") (Join-Path $BinDir "kuterlapa.exe") -Force
    # The providers' environments go outside AppData. A packaged (MSIX) app,
    # such as an assistant whose terminal runs make, writes to
    # AppData\Roaming in its own private copy of that folder. uv's default
    # folder for tools is there, and a Kuterlapa started at login would not
    # find the Python that the providers' programs point to.
    $env:UV_TOOL_DIR = Join-Path $Home_ ".local\share\uv\tools"
    # The voice provider waits: it has no backend for Windows yet.
    Invoke uv @("tool", "install", "--force", "--reinstall", ".\providers\speech")
    Invoke uv @("tool", "install", "--force", "--reinstall", ".\providers\embed")
    $tools = Join-Path $Data "tools"
    New-Item -ItemType Directory -Force $tools | Out-Null
    # Site packs that a newer version no longer has go too.
    $sites = Join-Path $tools "sites"
    if (Test-Path $sites) { Remove-Item -Recurse -Force $sites }
    Copy-Item (Join-Path $Repo "tools\windows\*") $tools -Recurse -Force
    Copy-Item (Join-Path $Repo "tools\shared\*") $tools -Recurse -Force
    # The Chrome extension's native host: Chrome finds its manifest through
    # this key. The user loads the extension itself (tools\chrome\extension)
    # in each Chrome profile.
    $chromeHost = "HKCU:\Software\Google\Chrome\NativeMessagingHosts\kuterlapa.chrome"
    New-Item -Force $chromeHost | Out-Null
    Set-ItemProperty -Path $chromeHost -Name "(default)" -Value (Join-Path $tools "chrome\kuterlapa.chrome.json")
    New-Item -ItemType Directory -Force $Config | Out-Null
    foreach ($f in "config.toml", "mapping.json", "profiles.json", "submit.json", "speech.toml", "embed.toml",
        "dictionary.txt", "replacements.txt") {
        $target = Join-Path $Config $f
        # config\windows holds the examples that differ on Windows (key
        # names, application names).
        $example = Join-Path $Repo "config\windows\$f.example"
        if (-not (Test-Path $example)) { $example = Join-Path $Repo "config\$f.example" }
        if (-not (Test-Path $target)) { Copy-Item $example $target }
    }
    # Start at login, as the macOS app's login item does.
    Set-ItemProperty -Path $RunKey -Name "Kuterlapa" -Value ('"' + (Join-Path $InstallDir "Kuterlapa.exe") + '"')
    Write-Host "Installed in $InstallDir; it starts at login."
    if ($wasRunning) { Run }
}

function Logs {
    Get-Content (Join-Path $State "kuterlapa.log") -Tail 40 -Wait -Encoding UTF8
}

function Push([string[]]$Remotes) {
    if ($Remotes.Count -eq 0) { $Remotes = @("origin") }
    foreach ($remote in $Remotes) { Invoke git @("push", $remote, "main") }
}

# The pre-commit hook. Windows has no symlinks without developer mode, so
# the hook is a small script that runs the repository's one.
function Hooks {
    $hooks = (& git -C $Repo rev-parse --git-path hooks).Trim()
    $hook = Join-Path $Repo (Join-Path $hooks "pre-commit")
    $text = "#!/usr/bin/env bash`nexec scripts/check-private.sh `"`$@`"`n"
    [System.IO.File]::WriteAllText($hook, $text)
    Write-Host "Installed $hook"
}

# scripts/check-private.sh with Git's bash: the bash.exe on the PATH may be
# WSL's.
function CheckPrivate {
    $git = (& git --exec-path).Trim()
    $bash = Join-Path (Split-Path (Split-Path (Split-Path $git))) "bin\bash.exe"
    Invoke $bash @("scripts/check-private.sh")
}

function Clean {
    foreach ($dir in "build\windows", "build\test", "core\target", "shells\windows\Kuterlapa\bin", "shells\windows\Kuterlapa\obj") {
        $path = Join-Path $Repo $dir
        if (Test-Path $path) { Remove-Item -Recurse -Force $path }
    }
}

switch ($Task) {
    "help" { Help $Rest }
    "build" { Build }
    "test" { Test }
    "install" { Install }
    "run" { Run }
    "stop" { Stop }
    "logs" { Logs }
    "push" { Push $Rest }
    "hooks" { Hooks }
    "check-private" { CheckPrivate }
    "clean" { Clean }
    default { Write-Host "unknown task $Task"; exit 2 }
}
