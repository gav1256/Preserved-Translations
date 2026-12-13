# Installs or updates a source copy of Preserved Translations on Windows, without git:
# downloads this repo and sefer-scanner (the OCR engine) as zips, sets up .venv, and adds
# what the packaged build bundles: FriBiDi (right-to-left layout for Pillow) and the
# Noto Serif Hebrew fonts. Close the app first.
#   powershell -ExecutionPolicy Bypass -File packaging\windows-source-update.ps1
# FriBiDi comes from MSYS2 (https://www.msys2.org), installed at C:\msys64.
param(
    [string]$Branch = 'claude/project-thread-cb0s42',
    [string]$EngineBranch = 'main'
)
$ErrorActionPreference = 'Stop'
$app = Split-Path $PSScriptRoot -Parent
$engine = Join-Path (Split-Path $app -Parent) 'sefer-scanner'
$tmp = Join-Path $env:TEMP 'pt-update'
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory $tmp | Out-Null

function Get-Repo($repo, $branch, $dest) {
    $zip = Join-Path $tmp "$($repo.Split('/')[1]).zip"
    Write-Host "Downloading $repo ($branch)..."
    Invoke-WebRequest "https://codeload.github.com/$repo/zip/refs/heads/$branch" -OutFile $zip -UseBasicParsing
    $x = Join-Path $tmp ([IO.Path]::GetFileNameWithoutExtension($zip))
    Expand-Archive $zip $x -Force
    $src = (Get-ChildItem $x -Directory | Select-Object -First 1).FullName
    New-Item -ItemType Directory $dest -Force | Out-Null
    # copies over the old code; keeps .venv, lib\ and fonts\
    Copy-Item (Join-Path $src '*') $dest -Recurse -Force
}

Get-Repo 'gav1256/Preserved-Translations' $Branch $app
Get-Repo 'gav1256/sefer-scanner' $EngineBranch $engine

$py = Join-Path $app '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { & py -3.12 -m venv (Join-Path $app '.venv') }
Write-Host 'Installing Python packages...'
& $py -m pip install -q --upgrade pip
& $py -m pip install -q -e $engine
Get-Content (Join-Path $app 'requirements-desktop.txt'), (Join-Path $app 'requirements.txt') |
    Where-Object { $_ -notmatch '^\s*(-r|sefer-ocr @)' } | Set-Content (Join-Path $tmp 'req.txt')
& $py -m pip install -q -r (Join-Path $tmp 'req.txt')

# FriBiDi: Pillow's Windows wheels leave it out; native.py loads preserved_translations\lib\fribidi.dll
$pkg = Join-Path $app 'preserved_translations'
$dll = Join-Path $pkg 'lib\fribidi.dll'
if (-not (Test-Path $dll)) {
    $msys = 'C:\msys64\ucrt64\bin\libfribidi-0.dll'
    if (-not (Test-Path $msys)) {
        if (-not (Test-Path 'C:\msys64\usr\bin\bash.exe')) { throw 'Install MSYS2 (https://www.msys2.org) first, for FriBiDi.' }
        & 'C:\msys64\usr\bin\bash.exe' -lc 'pacman -S --noconfirm --needed mingw-w64-ucrt-x86_64-fribidi'
    }
    New-Item -ItemType Directory (Split-Path $dll) -Force | Out-Null
    Copy-Item $msys $dll
}

# Hebrew fonts, the same ones the packaged build downloads (render.py looks in preserved_translations\fonts)
$fonts = Join-Path $pkg 'fonts'
New-Item -ItemType Directory $fonts -Force | Out-Null
# plus Noto Serif for translations into English (render.py "lregular"/"lbold"; Windows has no Liberation/DejaVu)
foreach ($f in 'NotoSerifHebrew-Regular.ttf', 'NotoSerifHebrew-Bold.ttf', 'NotoSerif-Regular.ttf', 'NotoSerif-Bold.ttf') {
    $t = Join-Path $fonts $f
    if (-not (Test-Path $t)) {
        Invoke-WebRequest "https://github.com/notofonts/notofonts.github.io/raw/main/fonts/$($f.Split('-')[0])/hinted/ttf/$f" -OutFile $t -UseBasicParsing
    }
}

& $py -m preserved_translations.desktop selftest
if ($LASTEXITCODE -ne 0) { throw 'Self-test failed: Hebrew layout is not set up.' }
Write-Host 'Done. Start the app with: .venv\Scripts\pythonw.exe -m preserved_translations app'
