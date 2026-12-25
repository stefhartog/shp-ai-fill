<#
SHP AI Fill installer for Windows (current user, no administrator rights).

    irm https://github.com/stefhartog/shp-ai-fill/releases/latest/download/install.ps1 | iex

With options (a specific release, your ComfyUI folder and its seam node, a Desktop shortcut, no launch at the end):

    & ([scriptblock]::Create((irm https://github.com/stefhartog/shp-ai-fill/releases/latest/download/install.ps1))) -Version v0.5.4 -ComfyDir D:\ComfyUI_windows_portable -InstallNode -Desktop -NoLaunch

Quit AI Fill from its tray menu and run it again to update to the newest release. It:
  1. checks for the WebView2 runtime (the desktop window);
  2. installs uv for the current user if it is missing;
  3. downloads the release's source into the install folder (default %LOCALAPPDATA%\Programs\shp-ai-fill);
  4. installs Python 3.13 and the locked dependencies with uv;
  5. writes launcher.json if there is none, and with -ComfyUrl / -ComfyDir records your ComfyUI there;
     -InstallNode copies the seam-color-correct node into that ComfyUI (never replacing an existing one);
  6. adds a Start Menu shortcut (never replacing an existing one) and starts AI Fill.
ComfyUI itself, its other custom nodes and the models are not installed (see MODELS.md).
Settings, presets and results live in %LOCALAPPDATA% / %APPDATA%\shp-ai-fill and survive updates.
#>
[CmdletBinding()]
param(
    [string]$Version = $(if ($env:AIFILL_VERSION) { $env:AIFILL_VERSION } else { "latest" }),
    [string]$InstallDir = $(if ($env:AIFILL_INSTALL_DIR) { $env:AIFILL_INSTALL_DIR } else { Join-Path $env:LOCALAPPDATA "Programs\shp-ai-fill" }),
    [string]$ComfyUrl,
    [string]$ComfyDir,
    [switch]$InstallNode,
    [switch]$Desktop,
    [switch]$NoLaunch,
    # Development: install from a local checkout (its tracked files via git) instead of a GitHub release.
    [string]$SourceDir,
    [string]$SourceRef = "HEAD"
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Repo = "stefhartog/shp-ai-fill"
$Marker = ".shp-ai-fill-install"

function Step($text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Warn($text) { Write-Host "    $text" -ForegroundColor Yellow }
function Fail($text) { Write-Host "ERROR: $text" -ForegroundColor Red; throw $text }

function Test-WebView2 {
    $id = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    foreach ($key in "HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\$id", "HKLM:\SOFTWARE\Microsoft\EdgeUpdate\Clients\$id", "HKCU:\SOFTWARE\Microsoft\EdgeUpdate\Clients\$id") {
        $pv = (Get-ItemProperty -Path $key -Name pv -ErrorAction SilentlyContinue).pv
        if ($pv -and $pv -ne "0.0.0.0") { Write-Host "    WebView2: $pv"; return }
    }
    Fail "The Microsoft Edge WebView2 Runtime is missing. Install the Evergreen runtime from https://developer.microsoft.com/microsoft-edge/webview2/ and run this again."
}

function Get-Uv {
    $uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
    if ($uv) { return $uv }
    $local = Join-Path $HOME ".local\bin\uv.exe"
    if (-not (Test-Path $local)) {
        Step "Installing uv for the current user"
        Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    }
    if (-not (Test-Path $local)) { Fail "uv was not installed to $local." }
    $env:Path = "$(Split-Path $local);$env:Path"
    return $local
}

function Resolve-Tag {
    if ($SourceDir) { return "local-" + (& git -C $SourceDir rev-parse --short $SourceRef) }
    if ($Version -ne "latest") { return $Version }
    $release = Invoke-RestMethod -Headers @{ "User-Agent" = "shp-ai-fill-installer" } "https://api.github.com/repos/$Repo/releases/latest"
    return $release.tag_name
}

function Stop-IfRunning {
    $running = Get-CimInstance Win32_Process -Filter "Name like 'python%'" -ErrorAction SilentlyContinue |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($InstallDir, [StringComparison]::OrdinalIgnoreCase) }
    if ($running) { Fail "SHP AI Fill is running from $InstallDir. Let any generation finish, choose Quit in its tray menu, then run this again." }
}

function Install-Source($tag) {
    $temp = Join-Path ([IO.Path]::GetTempPath()) ("shp-ai-fill-" + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $temp | Out-Null
    try {
        $zip = Join-Path $temp "source.zip"
        if ($SourceDir) {
            Step "Packing the local checkout $SourceDir"
            & git -C $SourceDir archive --format=zip --prefix=local/ -o $zip $SourceRef
            if ($LASTEXITCODE -ne 0) { Fail "git archive failed in $SourceDir." }
        } else {
            Step "Downloading SHP AI Fill $tag"
            Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/$Repo/archive/refs/tags/$tag.zip" -OutFile $zip
        }
        Expand-Archive -Path $zip -DestinationPath (Join-Path $temp "x")
        $source = @(Get-ChildItem (Join-Path $temp "x") -Directory)
        if ($source.Count -ne 1 -or -not (Test-Path (Join-Path $source[0].FullName "pyproject.toml"))) { Fail "Unexpected archive layout for $tag." }
        if (Test-Path $InstallDir) {
            if (-not (Test-Path (Join-Path $InstallDir $Marker))) {
                if (@(Get-ChildItem -Force $InstallDir).Count -gt 0) { Fail "$InstallDir exists and was not made by this installer. Choose another folder with -InstallDir." }
            }
            Stop-IfRunning
            # Replace the previous release's files; keep the environment so uv only applies the differences.
            Get-ChildItem -Force $InstallDir | Where-Object { $_.Name -ne ".venv" } | Remove-Item -Recurse -Force
        } else {
            New-Item -ItemType Directory -Path $InstallDir | Out-Null
        }
        Get-ChildItem -Force $source[0].FullName | Copy-Item -Destination $InstallDir -Recurse -Force
        Set-Content -Path (Join-Path $InstallDir $Marker) -Value $tag -Encoding ascii
    } finally {
        Remove-Item -Recurse -Force $temp -ErrorAction SilentlyContinue
    }
}

function Invoke-Uv {
    & $script:Uv --directory $InstallDir @args
    if ($LASTEXITCODE -ne 0) { Fail "uv $($args -join ' ') failed (exit $LASTEXITCODE)." }
}

if (-not [Environment]::Is64BitOperatingSystem) { Fail "SHP AI Fill needs 64-bit Windows." }
if ($InstallNode -and -not $ComfyDir) { Fail "-InstallNode needs -ComfyDir (the ComfyUI folder to put the node in)." }
$InstallDir = [IO.Path]::GetFullPath($InstallDir)
if ($ComfyDir) { $ComfyDir = [IO.Path]::GetFullPath($ComfyDir) }

Step "Checking the system"
Test-WebView2
$script:Uv = Get-Uv
$tag = Resolve-Tag
Install-Source $tag

Step "Installing Python 3.13 and dependencies"
& $script:Uv python install 3.13 --no-bin   # managed Python only; no python3.13 shim on PATH
if ($LASTEXITCODE -ne 0) { Fail "uv python install 3.13 failed." }
Invoke-Uv sync --locked

$configPath = Join-Path $env:APPDATA "shp-ai-fill\launcher.json"
Step "Configuring $configPath"
$configureArgs = @("--config", $configPath)
if ($ComfyUrl) { $configureArgs += @("--comfy", $ComfyUrl) }
if ($ComfyDir) { $configureArgs += @("--comfy-dir", $ComfyDir) }
if ($InstallNode) { $configureArgs += "--install-node" }
& $script:Uv --directory $InstallDir run --no-sync python -m shp_ai_fill.configure @configureArgs
if ($LASTEXITCODE -ne 0) { Warn "The ComfyUI settings above were not completed; AI Fill is installed anyway. Fix the folder and run this again, or edit launcher.json." }
if (-not $ComfyDir -and -not $env:AIFILL_COMFY_DIR -and -not (Test-Path (Join-Path $HOME "ComfyUI"))) {
    Warn "No ComfyUI folder given. To let AI Fill start ComfyUI and install its seam node, run this again with -ComfyDir <folder> -InstallNode."
}

Step "Adding the Start Menu shortcut"
$shortcutArgs = @("scripts/install_windows_shortcut.py", "--repo", $InstallDir, "--config", $configPath)
if ($Desktop) { $shortcutArgs += "--desktop" }
& $script:Uv --directory $InstallDir run --no-sync python @shortcutArgs
if ($LASTEXITCODE -ne 0) { Warn "An existing shortcut was kept. If it points to another copy, remove it and run this again." }

Write-Host ""
Write-Host "SHP AI Fill $tag is installed in $InstallDir" -ForegroundColor Green
$pythonw = Join-Path $InstallDir ".venv\Scripts\pythonw.exe"
if (-not $NoLaunch) {
    Step "Starting SHP AI Fill"
    Start-Process -FilePath $pythonw -ArgumentList @("-m", "shp_ai_fill.launcher", "--config", "`"$configPath`"") -WorkingDirectory $InstallDir
}
Write-Host "Open Settings & Info in AI Fill to see which ComfyUI nodes and models are still missing (MODELS.md lists them)."
