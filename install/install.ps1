# Rose installer for Windows 10 and 11.
# From a clone:   powershell -ExecutionPolicy Bypass -File install\install.ps1
# One line:       irm https://raw.githubusercontent.com/aryank2212/Rose/main/install/install.ps1 | iex
$ErrorActionPreference = "Stop"
function Say($t) { Write-Host "Rose: $t" -ForegroundColor Magenta }
function Ask($q) { $a = Read-Host "$q [Y/n]"; return ($a -eq "" -or $a -match "^[Yy]") }

$Repo = if ($env:ROSE_REPO) { $env:ROSE_REPO } else { "https://github.com/aryank2212/Rose.git" }
$Data = Join-Path $env:LOCALAPPDATA "Rose"
$Venv = Join-Path $Data "venv"
$Conf = Join-Path $env:APPDATA "Rose"
New-Item -ItemType Directory -Force -Path $Data, $Conf | Out-Null

# 1. Source: this clone, or clone it.
$Src = if ($PSScriptRoot) { Split-Path $PSScriptRoot -Parent } else { "" }
if (-not $Src -or -not (Test-Path (Join-Path $Src "pyproject.toml"))) {
    $Src = Join-Path $Data "src"
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        if (Ask "Git is needed to download Rose. Install it with winget?") { winget install -e --id Git.Git } else { exit 1 }
        $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
    }
    if (Test-Path (Join-Path $Src ".git")) { git -C $Src pull --ff-only } else { git clone --depth 1 $Repo $Src }
}

# 2. Python 3.11 or newer.
$Py = $null
foreach ($v in "3.13", "3.12", "3.11") {
    try { & py "-$v" -c "import sys" 2>$null; if ($LASTEXITCODE -eq 0) { $Py = @("py", "-$v"); break } } catch {}
}
if (-not $Py) {
    if (Ask "Rose needs Python 3.12. Install it with winget?") {
        winget install -e --id Python.Python.3.12
        $Py = @("py", "-3.12")
    } else { Say "Install Python 3.11 or newer, then run this again."; exit 1 }
}

# 3. ffmpeg is used for the webcam (only if you switch it on).
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    if (Ask "Install ffmpeg (only needed for the webcam) with winget?") { winget install -e --id Gyan.FFmpeg }
}

# 4. Rose's own environment.
Say "Setting up Rose in $Venv"
& $Py[0] $Py[1] -m venv $Venv
$Pip = Join-Path $Venv "Scripts\pip.exe"
& $Pip install --quiet --upgrade pip
& $Pip install --quiet $Src
if (Ask "Install voice ID (Rose only obeys your voice; adds about 100 MB)?") {
    & $Pip install --quiet "$Src[voiceid]"
    if ($LASTEXITCODE -ne 0) { Say "Voice ID didn't install; Rose works without it." }
}
$RoseExe = Join-Path $Venv "Scripts\rose.exe"

# 5. Settings, keys and the English voice.
if (-not (Test-Path (Join-Path $Conf "settings.toml"))) { Copy-Item (Join-Path $Src "config.example.toml") (Join-Path $Conf "settings.toml") }
if (-not (Test-Path (Join-Path $Conf "secrets.env"))) {
    Copy-Item (Join-Path $Src "secrets.env.example") (Join-Path $Conf "secrets.env")
    # Only you can read your keys.
    icacls (Join-Path $Conf "secrets.env") /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null
}
Say "Downloading the English voice"
& $RoseExe voice

# 6. A 'rose' command, and start on login.
$BinDir = Join-Path $Data "bin"
New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
Set-Content -Path (Join-Path $BinDir "rose.cmd") -Value "@echo off`r`n`"$RoseExe`" %*" -Encoding ASCII
$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($UserPath -notlike "*$BinDir*") { [Environment]::SetEnvironmentVariable("Path", "$UserPath;$BinDir", "User") }
if (Ask "Start Rose automatically when you sign in?") {
    $Startup = [Environment]::GetFolderPath("Startup")
    $Shell = New-Object -ComObject WScript.Shell
    $Link = $Shell.CreateShortcut((Join-Path $Startup "Rose.lnk"))
    $Link.TargetPath = Join-Path $Venv "Scripts\pythonw.exe"
    $Link.Arguments = "-m rose"
    $Link.WorkingDirectory = $Data
    $Link.Save()
}
Say "Done. Open a new terminal, then run: rose settings  (add your Gemini key), rose check, rose"
