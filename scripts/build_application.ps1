param(
    [ValidateSet("app", "setup", "all")]
    [string]$Target = "app",
    [string]$Python = ".\environment\app\.venv\Scripts\python.exe"
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $repoRoot
if (-not (Test-Path -LiteralPath $Python)) { throw "Không tìm thấy Python build: $Python" }

& $Python -m pip show pyinstaller | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Cài PyInstaller trước: $Python -m pip install pyinstaller" }

$buildRoot = Join-Path $repoRoot "build_application"
$distRoot = Join-Path $buildRoot "release"
New-Item -ItemType Directory -Force -Path $distRoot | Out-Null

if ($Target -in @("app", "all")) {
    & $Python -m PyInstaller --noconfirm --clean --onefile --windowed --name translatevideo `
        --icon (Join-Path $repoRoot "video_translator\assets\translanguage_icon.ico") `
        --add-data "$(Join-Path $repoRoot 'video_translator');video_translator" `
        --distpath $distRoot --workpath (Join-Path $buildRoot "work_app") `
        --specpath $buildRoot (Join-Path $repoRoot "scripts\translatevideo_launcher.py")
    if ($LASTEXITCODE -ne 0) { throw "Build translatevideo.exe thất bại" }
}

if ($Target -in @("setup", "all")) {
    & $Python -m PyInstaller --noconfirm --clean --onefile --console --name setup `
        --add-data "$(Join-Path $repoRoot 'pyproject.toml');." `
        --distpath $distRoot --workpath (Join-Path $buildRoot "work_setup") `
        --specpath $buildRoot (Join-Path $repoRoot "scripts\translatevideo_setup.py")
    if ($LASTEXITCODE -ne 0) { throw "Build setup.exe thất bại" }
}

$releaseDirectories = [ordered]@{
    extension = "extension"
    huong_dan_su_dung = "huong_dan_su_dung"
    reference = "reference"
    tools = "tool"
}
foreach ($name in $releaseDirectories.Keys) {
    $source = Join-Path $repoRoot $name
    $destination = Join-Path $distRoot $releaseDirectories[$name]
    New-Item -ItemType Directory -Force -Path $destination | Out-Null
    Get-ChildItem -LiteralPath $source -Force | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $destination -Recurse -Force
    }
}
Copy-Item -LiteralPath (Join-Path $repoRoot "api_keys.env.example") -Destination (Join-Path $distRoot "api_keys.env.example") -Force
New-Item -ItemType Directory -Force -Path (Join-Path $distRoot "models") | Out-Null
Write-Host "Đã cập nhật $Target tại $distRoot"
