# Local-Notebook - Windows tek tık başlatıcı (Local-Notebook.command'ın karşılığı)
# Çift tıklamak için Local-Notebook.bat dosyasını kullanın.

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$Root = $PSScriptRoot
Set-Location -LiteralPath $Root
$Host.UI.RawUI.WindowTitle = 'Local-Notebook'

$Start = Join-Path $Root 'start.ps1'

function Get-EnvValue([string]$Name, [string]$Default) {
    $envFile = Join-Path $Root '.env'
    if (Test-Path -LiteralPath $envFile) {
        foreach ($line in [IO.File]::ReadAllLines($envFile)) {
            if ($line -match "^\s*$Name\s*=\s*([^#]+)") { $v = $Matches[1].Trim().Trim('"', "'"); if ($v) { return $v } }
        }
    }
    return $Default
}
# Portlar start.ps1 çalıştıktan sonra yeniden okunur: port doluysa start.ps1 boş bir porta geçip .env'e yazar.
function Update-Ports {
    $script:FrontendPort = [int](Get-EnvValue 'FRONTEND_PORT' '8080')
    $script:BackendPort  = [int](Get-EnvValue 'BACKEND_PORT' '8081')
    $script:Url = "http://localhost:$($script:FrontendPort)"
}
function Test-LanOn { return ((Get-EnvValue 'LOCAL_NOTEBOOK_LAN' '0') -eq '1') -or ((Get-EnvValue 'BIND_HOST' '') -eq '0.0.0.0') }
Update-Ports

$DataDir = Get-EnvValue 'LOCAL_NOTEBOOK_DATA_DIR' './local-notebook-data'
if ($DataDir -notmatch '^[A-Za-z]:[\\/]') { $DataDir = Join-Path $Root ($DataDir -replace '^\.[\\/]', '') }
$LogDir = Join-Path $DataDir 'logs'

function Read-NewText([string]$Path, [ref]$Offset) {
    if (-not (Test-Path -LiteralPath $Path)) { return '' }
    $fs = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete)
    try {
        if ($fs.Length -lt $Offset.Value) { $Offset.Value = 0 }
        if ($fs.Length -eq $Offset.Value) { return '' }
        [void]$fs.Seek($Offset.Value, [IO.SeekOrigin]::Begin)
        $buf = New-Object byte[] ($fs.Length - $Offset.Value)
        $n = $fs.Read($buf, 0, $buf.Length)
        $Offset.Value += $n
        return [System.Text.Encoding]::UTF8.GetString($buf, 0, $n)
    } finally { $fs.Dispose() }
}

# Logları canlı izler; Q, Esc ya da Ctrl+C ile menüye döner.
function Watch-Logs {
    $files = @((Join-Path $LogDir 'backend.log'), (Join-Path $LogDir 'frontend.log'))
    $offsets = @{}
    foreach ($f in $files) {
        $offsets[$f] = 0
        if (Test-Path -LiteralPath $f) {
            Get-Content -LiteralPath $f -Tail 20 -Encoding UTF8
            $offsets[$f] = (Get-Item -LiteralPath $f).Length
        }
    }
    $old = [Console]::TreatControlCAsInput
    [Console]::TreatControlCAsInput = $true
    try {
        while ($true) {
            foreach ($f in $files) {
                $o = $offsets[$f]
                $text = Read-NewText $f ([ref]$o)
                $offsets[$f] = $o
                if ($text) { Write-Host -NoNewline $text }
            }
            while ([Console]::KeyAvailable) {
                $k = [Console]::ReadKey($true)
                $isCtrlC = ($k.Key -eq 'C' -and ($k.Modifiers -band [ConsoleModifiers]::Control))
                if ($k.Key -eq 'Q' -or $k.Key -eq 'Escape' -or $isCtrlC) { return }
            }
            Start-Sleep -Milliseconds 400
        }
    } finally { [Console]::TreatControlCAsInput = $old }
}

# start.ps1'i aynı konsolda ayrı bir PowerShell sürecinde çalıştırır (çıktısı ve renkleri doğrudan görünür).
function Invoke-Start([string[]]$Arguments) {
    $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $Start + '"')) + $Arguments
    # -Wait kullanılmıyor: Windows PowerShell'de -Wait, arka planda kalan servis süreçlerini de bekler.
    $p = Start-Process -FilePath 'powershell.exe' -ArgumentList $argList -NoNewWindow -PassThru
    $null = $p.Handle   # çıkış kodunun okunabilmesi için
    $p.WaitForExit()
    return ($p.ExitCode -eq 0)
}

Clear-Host
Write-Host '================================================='
Write-Host '        Local-Notebook başlatılıyor...           '
Write-Host '================================================='
Write-Host ''
if (-not (Test-Path -LiteralPath (Join-Path $Root '.venv-win\Scripts\python.exe'))) {
    Write-Host 'İlk çalıştırma: Python, Node.js ve paketler proje klasörüne kurulacak.' -ForegroundColor Yellow
    Write-Host 'İnternet bağlantınıza göre birkaç dakika sürebilir; pencereyi kapatmayın.' -ForegroundColor Yellow
    Write-Host ''
}

if (-not (Invoke-Start @('up', '-d'))) {
    Write-Host ''
    Write-Host 'Local-Notebook başlatılamadı. Yukarıdaki mesajlara ve local-notebook-data\logs klasörüne bakın.' -ForegroundColor Red
    Read-Host 'Kapatmak için Enter''a basın' | Out-Null
    exit 1
}

Update-Ports
Write-Host "Tarayıcı açılıyor: $Url"
Start-Process $Url

function Show-Menu {
    Write-Host ''
    Write-Host '================================================='
    Write-Host '  Local-Notebook çalışıyor!' -ForegroundColor Green
    Write-Host "  Web arayüzü: $Url"
    Write-Host "  Backend API: http://localhost:$BackendPort"
    Write-Host '================================================='
    if (Test-LanOn) { Invoke-Start @('lan', 'status') | Out-Null }
    $lanState = 'KAPALI'; if (Test-LanOn) { $lanState = 'AÇIK' }
    Write-Host ''
    Write-Host 'İşlem menüsü:'
    Write-Host "  [1] Tarayıcıyı aç ($Url)"
    Write-Host '  [2] Canlı logları izle (geri dönmek için Q)'
    Write-Host '  [3] Servisleri yeniden başlat'
    Write-Host '  [4] Servisleri tamamen durdur ve çık'
    Write-Host "  [5] Ağdaki diğer cihazlardan erişim: $lanState (açmak/kapatmak için seçin)"
    Write-Host '  [6] Yönetici şifresini sıfırla (unuttuysanız)'
    Write-Host '  [7] Bu pencereyi kapat (servisler arka planda çalışır)'
    Write-Host ''
}
Show-Menu

while ($true) {
    $choice = Read-Host 'Seçiminiz [1-5]'
    switch ($choice) {
        '1' { Start-Process $Url }
        '2' {
            Write-Host 'Canlı loglar açılıyor... (menüye dönmek için Q ya da Ctrl+C)'
            Start-Sleep -Milliseconds 300
            Watch-Logs
            Write-Host ''
            Write-Host 'Menüye dönüldü.'
        }
        '3' {
            Write-Host 'Yeniden başlatılıyor...'
            if (Invoke-Start @('restart')) { Update-Ports; Start-Process $Url }
        }
        '4' {
            Write-Host 'Tüm servisler durduruluyor...'
            Invoke-Start @('down') | Out-Null
            Write-Host 'Kapandı. İyi çalışmalar!'
            Start-Sleep -Seconds 1
            exit 0
        }
        '5' {
            if (Test-LanOn) {
                Invoke-Start @('lan', 'off') | Out-Null
            } else {
                Write-Host ''
                Write-Host 'Ağ erişimi açılınca aynı Wi-Fi/ağdaki telefon, tablet ve bilgisayarlar Local-Notebook''u'
                Write-Host 'tarayıcıdan açabilir (giriş yine kullanıcı adı ve şifreyle yapılır).'
                $ok = Read-Host 'Açılsın mı? [e/H]'
                if ($ok -match '^(e|evet|y|yes)$') { Invoke-Start @('lan', 'on') | Out-Null }
            }
            Update-Ports
            Show-Menu
        }
        '6' {
            Write-Host ''
            Invoke-Start @('reset-password') | Out-Null
            Write-Host ''
        }
        { $_ -in @('7', 'q', 'Q') } {
            Write-Host 'Servisler arka planda çalışmaya devam ediyor.'
            Write-Host 'Durdurmak için "Durdur.bat" dosyasını çift tıklayın.'
            Start-Sleep -Seconds 2
            exit 0
        }
        default { Write-Host 'Geçerli bir seçenek girin (1-7).' }
    }
}
