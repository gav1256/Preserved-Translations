# Daflingo setup for Windows, run by INSTALL.bat from the unzipped download:
#   1. copies the app (the "app" folder beside this file) to %LOCALAPPDATA%\Daflingo\app
#   2. adds Daflingo to the Desktop and the Start menu
#   3. installs Tesseract OCR with Hebrew if it is missing (winget; one admin prompt
#      to add the Hebrew model to Tesseract's folder)
#   4. asks for your Claude and/or OpenAI API key and keeps it in the Windows
#      Credential Manager (the same place as the app's Settings > API keys)
# Run it again to update: your books and settings are kept (they live elsewhere).
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$src = Join-Path $here 'app'
$dest = Join-Path $env:LOCALAPPDATA 'Daflingo\app'
$exe = Join-Path $dest 'Preserved Translations.exe'
$cli = Join-Path $dest 'pt-mcp.exe'

Write-Host '============================================'
Write-Host '  Daflingo setup'
Write-Host '============================================'
if (-not (Test-Path (Join-Path $src 'Preserved Translations.exe'))) {
    throw "The 'app' folder is missing. Unzip the whole download first, then run INSTALL.bat from the unzipped folder."
}

Write-Host "[1/4] Copying Daflingo to $dest ..."
Get-Process 'Preserved Translations', 'pt-mcp' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
if (Test-Path $dest) { Remove-Item $dest -Recurse -Force }
New-Item -ItemType Directory $dest -Force | Out-Null
Copy-Item (Join-Path $src '*') $dest -Recurse -Force

Write-Host '[2/4] Adding Daflingo to the Desktop and the Start menu...'
$shell = New-Object -ComObject WScript.Shell
foreach ($dir in @([Environment]::GetFolderPath('Desktop'), (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'))) {
    $lnk = $shell.CreateShortcut((Join-Path $dir 'Daflingo.lnk'))
    $lnk.TargetPath = $exe
    $lnk.WorkingDirectory = $dest
    $lnk.IconLocation = "$exe,0"
    $lnk.Description = 'Daflingo: translate scanned books'
    $lnk.Save()
}

Write-Host '[3/4] Checking Tesseract OCR (it reads the pages)...'
function Find-Tesseract {
    $cmd = Get-Command tesseract -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($p in @("$env:ProgramFiles\Tesseract-OCR\tesseract.exe", "${env:ProgramFiles(x86)}\Tesseract-OCR\tesseract.exe", "$env:LOCALAPPDATA\Programs\Tesseract-OCR\tesseract.exe")) {
        if ($p -and (Test-Path $p)) { return $p }
    }
    return $null
}
$tess = Find-Tesseract
if (-not $tess) {
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Write-Host '      Installing Tesseract OCR with winget (Windows may ask you to agree and to allow it)...'
        winget install -e --id UB-Mannheim.TesseractOCR
        $tess = Find-Tesseract
    }
    if (-not $tess) {
        Write-Host '      Tesseract OCR is not installed. Install it from https://github.com/UB-Mannheim/tesseract/wiki'
        Write-Host '      (tick Hebrew under "Additional language data"), then run INSTALL.bat again.'
    }
}
if ($tess) {
    $langs = (& $tess --list-langs 2>&1) -join "`n"
    if ($langs -notmatch '(?m)^heb\s*$') {
        $tessdata = Join-Path (Split-Path $tess -Parent) 'tessdata'
        Write-Host "      Adding the Hebrew model to $tessdata (Windows will ask to allow it)..."
        $tmp = Join-Path $env:TEMP 'heb.traineddata'
        Invoke-WebRequest 'https://github.com/tesseract-ocr/tessdata_best/raw/main/heb.traineddata' -OutFile $tmp -UseBasicParsing
        Start-Process powershell -Verb RunAs -Wait -ArgumentList '-NoProfile', '-Command', "Copy-Item -LiteralPath '$tmp' -Destination '$tessdata' -Force"
    }
    Write-Host "      Tesseract: $tess"
}

Write-Host '[4/4] Your AI key'
Write-Host '      Daflingo translates with your own key, and you pay the provider only for what you use.'
Write-Host '      Paste a key and press Enter, or just press Enter to skip (you can add keys later in'
Write-Host '      the app under Settings > API keys; other services such as Gemini are there too).'
foreach ($k in @(@{ name = 'anthropic'; label = 'Claude (Anthropic) key, starts with sk-ant-' },
                 @{ name = 'openai'; label = 'OpenAI (ChatGPT) key, starts with sk-' })) {
    $secure = Read-Host "      $($k.label)" -AsSecureString
    $plain = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
    if ($plain.Trim()) {
        $out = $plain.Trim() | & $cli set-key $k.name
        Write-Host "      $out"
    }
    $plain = $null
}

Write-Host ''
Write-Host '============================================'
Write-Host '  Done. Open Daflingo from the Desktop icon,'
Write-Host '  import a book and press Read pages.'
Write-Host '============================================'
Start-Process $exe -WorkingDirectory $dest
