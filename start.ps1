# Local-Notebook - Windows başlatıcısı (start.sh'in PowerShell karşılığı)
#
# Kullanım (PowerShell'de, proje klasöründe):
#   .\start.ps1 install                 Python, Node.js ve paketleri kurar/günceller
#   .\start.ps1 up [-d] [--build] [--with-embedding]
#   .\start.ps1 down | restart | status | logs [-f]
#   .\start.ps1 lan on | lan off | lan     Ağdaki diğer cihazlardan erişimi aç / kapat / göster
#   .\start.ps1 reset-password [kullanıcı]  Unutulan şifreyi sıfırlar (yönetici varsayılan)
#
# Çift tıklamak için: Local-Notebook.bat
#
# Her şey proje klasörünün içine kurulur (sisteme kurulum yapılmaz):
#   .tools\uv        uv paket yöneticisi
#   .tools\python    uv'nin indirdiği Python 3.12
#   .venv-win        Windows sanal ortamı (Mac'teki .venv'e dokunulmaz)
#   .node-win        taşınabilir Node.js (sistemde Node 20+ yoksa)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch {}

$Root = $PSScriptRoot
Set-Location -LiteralPath $Root

$PythonVersion = '3.12'
$ToolsDir = Join-Path $Root '.tools'
$UvDir    = Join-Path $ToolsDir 'uv'
$VenvDir  = Join-Path $Root '.venv-win'
$NodeDir  = Join-Path $Root '.node-win'
$Python   = Join-Path $VenvDir 'Scripts\python.exe'
$Utf8NoBom = New-Object System.Text.UTF8Encoding $false

# ── Yardımcılar ─────────────────────────────────────────────────────────────

function Write-Step([string]$Text) { Write-Host "==> $Text" -ForegroundColor Cyan }
function Write-Warn([string]$Text) { Write-Host "UYARI: $Text" -ForegroundColor Yellow }

function Resolve-ProjectPath([string]$Path) {
    if ([string]::IsNullOrWhiteSpace($Path)) { return $null }
    $p = $Path.Trim()
    if ($p -match '^[A-Za-z]:[\\/]' -or $p.StartsWith('\\')) { return [IO.Path]::GetFullPath($p) }
    if ($p.StartsWith('./') -or $p.StartsWith('.\')) { $p = $p.Substring(2) }
    return [IO.Path]::GetFullPath((Join-Path $Root $p))
}

function To-Slash([string]$Path) { return $Path -replace '\\', '/' }

function Get-TextHash([string]$Text) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = $sha.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($Text))
        return ([BitConverter]::ToString($bytes) -replace '-', '').ToLowerInvariant()
    } finally { $sha.Dispose() }
}

function Get-FilesHash([string[]]$Paths) {
    $parts = foreach ($p in $Paths) {
        if (Test-Path -LiteralPath $p) { (Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash } else { 'missing' }
    }
    return Get-TextHash ($parts -join '|')
}

function Test-Stamp([string]$StampFile, [string]$Value) {
    if (-not (Test-Path -LiteralPath $StampFile)) { return $false }
    return ((Get-Content -LiteralPath $StampFile -Raw).Trim() -eq $Value)
}

function Set-Stamp([string]$StampFile, [string]$Value) {
    [IO.File]::WriteAllText($StampFile, $Value, $Utf8NoBom)
}

# Çıktı Out-Host'a gider; aksi halde fonksiyonların dönüş değerine karışır.
function Invoke-Native([string]$Exe, [string[]]$Arguments, [string]$What) {
    & $Exe @Arguments | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "$What başarısız oldu (çıkış kodu $LASTEXITCODE)." }
}

function Test-NativeQuiet([string]$Exe, [string[]]$Arguments) {
    $ErrorActionPreference = 'Continue'
    try {
        & $Exe @Arguments *> $null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

# Bir komut satırını gizli cmd.exe'de çalıştırır ve çıkış kodunu döndürür
# (PowerShell 5.1'in yerel komutlara tırnak aktarma hatalarından kaçınmak için).
function Invoke-CmdLine([string]$Line) {
    $p = Start-Process -FilePath $env:ComSpec -ArgumentList ('/d /s /c "' + $Line + '"') -WindowStyle Hidden -PassThru
    $null = $p.Handle
    $p.WaitForExit()
    return $p.ExitCode
}

function Expand-Zip([string]$Zip, [string]$Destination) {
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    $tar = Join-Path $env:SystemRoot 'System32\tar.exe'
    if (Test-Path -LiteralPath $tar) {
        & $tar -xf $Zip -C $Destination | Out-Null
        if ($LASTEXITCODE -eq 0) { return }
    }
    Expand-Archive -LiteralPath $Zip -DestinationPath $Destination -Force
}

function Get-Arch {
    $a = $env:PROCESSOR_ARCHITEW6432
    if (-not $a) { $a = $env:PROCESSOR_ARCHITECTURE }
    if ($a -eq 'ARM64') { return 'arm64' }
    return 'x64'
}

# ── .env ve ortam değişkenleri ──────────────────────────────────────────────

function Import-DotEnv([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return }
    foreach ($line in [IO.File]::ReadAllLines($Path, [System.Text.Encoding]::UTF8)) {
        $t = $line.Trim()
        if ($t -eq '' -or $t.StartsWith('#')) { continue }
        if ($t.StartsWith('export ')) { $t = $t.Substring(7).Trim() }
        $i = $t.IndexOf('=')
        if ($i -lt 1) { continue }
        $key = $t.Substring(0, $i).Trim()
        $val = $t.Substring($i + 1).Trim()
        if ($val.Length -ge 2 -and (($val.StartsWith('"') -and $val.EndsWith('"')) -or ($val.StartsWith("'") -and $val.EndsWith("'")))) {
            $val = $val.Substring(1, $val.Length - 2)
        } elseif ($val -match '^(.*?)\s+#') {
            $val = $Matches[1].Trim()
        }
        Set-Item -Path "Env:$key" -Value $val
    }
}

$EnvFile = Join-Path $Root '.env'
Import-DotEnv $EnvFile

function EnvOr([string]$Name, [string]$Default) {
    $v = [Environment]::GetEnvironmentVariable($Name, 'Process')
    if ([string]::IsNullOrWhiteSpace($v)) { return $Default }
    return $v
}

$DataDir   = Resolve-ProjectPath (EnvOr 'LOCAL_NOTEBOOK_DATA_DIR' './local-notebook-data')
$UploadRaw = EnvOr 'UPLOAD_DIR' ''
if ([string]::IsNullOrWhiteSpace($UploadRaw)) { $UploadDir = Join-Path $DataDir 'uploads' } else { $UploadDir = Resolve-ProjectPath $UploadRaw }
$LogDir    = Join-Path $DataDir 'logs'
$RunDir    = Join-Path $DataDir 'run'
$ModelsDir = Join-Path $DataDir 'models'

foreach ($d in @($DataDir, $UploadDir, $LogDir, $RunDir,
                 (Join-Path $ModelsDir 'huggingface'), (Join-Path $ModelsDir 'modelscope'), (Join-Path $ModelsDir 'torch'),
                 (Join-Path $Root '.cache\uv'), (Join-Path $Root '.cache\npm'))) {
    New-Item -ItemType Directory -Force -Path $d | Out-Null
}

$MilvusRaw = EnvOr 'MILVUS_URI' (Join-Path $DataDir 'milvus.db')
if ($MilvusRaw -notmatch '^(https?|unix|tcp|grpc)://') { $MilvusRaw = To-Slash (Resolve-ProjectPath $MilvusRaw) }

$env:LOCAL_NOTEBOOK_DATA_DIR = $DataDir
$env:UPLOAD_DIR       = $UploadDir
$env:DATABASE_URL     = 'sqlite+aiosqlite:///' + (To-Slash (Join-Path $DataDir 'local_notebook.db'))
$env:MILVUS_URI       = $MilvusRaw
$env:REDIS_URL        = EnvOr 'REDIS_URL' 'memory://'
$env:HF_HOME          = EnvOr 'HF_HOME' (Join-Path $ModelsDir 'huggingface')
$env:MODELSCOPE_CACHE = EnvOr 'MODELSCOPE_CACHE' (Join-Path $ModelsDir 'modelscope')
$env:TORCH_HOME       = EnvOr 'TORCH_HOME' (Join-Path $ModelsDir 'torch')
$env:UV_CACHE_DIR     = EnvOr 'UV_CACHE_DIR' (Join-Path $Root '.cache\uv')
$env:UV_PYTHON_INSTALL_DIR = Join-Path $ToolsDir 'python'
$env:UV_LINK_MODE     = 'copy'
$env:NPM_CONFIG_CACHE = EnvOr 'NPM_CONFIG_CACHE' (Join-Path $Root '.cache\npm')
$env:PYTHONPATH       = (Join-Path $Root 'backend') + ';' + (Join-Path $Root 'backend\packages')
# Türkçe/Arapça dosya adları ve loglar için Python'u UTF-8 moduna al (Windows varsayılanı cp1254).
$env:PYTHONUTF8       = '1'
$env:PYTHONIOENCODING = 'utf-8'

$BackendPort   = [int](EnvOr 'BACKEND_PORT' '8081')
$FrontendPort  = [int](EnvOr 'FRONTEND_PORT' '8080')
$EmbeddingPort = [int](EnvOr 'EMBEDDING_PORT' '8001')
$SearxngPort   = [int](EnvOr 'SEARXNG_PORT' '8888')
# Ağ erişimi: varsayılan olarak kapalı, Local-Notebook yalnızca bu bilgisayardan açılır.
# Açmak/kapatmak için: .\start.ps1 lan on | lan off (ya da başlatıcı menüsünde [5]).
# Açıkken yalnızca arayüz (vite) ağa açılır; backend her zaman 127.0.0.1'de kalır ve
# arayüz /api isteklerini ona iletir. (Eski BIND_HOST=0.0.0.0 ayarı da ağ erişimi sayılır.)
# start.sh'teki FRONTEND_HOST=0.0.0.0 ayarı da ağ erişimi sayılır.
$LanEnabled    = ((EnvOr 'LOCAL_NOTEBOOK_LAN' '0') -eq '1') -or ((EnvOr 'BIND_HOST' '') -eq '0.0.0.0') -or ((EnvOr 'FRONTEND_HOST' '') -eq '0.0.0.0')
$FrontendHost  = '127.0.0.1'
if ($LanEnabled) { $FrontendHost = '0.0.0.0' }
$BackendHost   = EnvOr 'BACKEND_HOST' (EnvOr 'BACKEND_BIND_HOST' '127.0.0.1')
# FRONTEND_DEV=1: arayüzü derlemeden, kaynak dosyalardan sunar (geliştirme için; değişiklikler anında görünür).
$FrontendDev   = (EnvOr 'FRONTEND_DEV' '0') -eq '1'
$FirewallRuleName = 'Local-Notebook'
$StartSearxng  = (EnvOr 'LOCAL_NOTEBOOK_SEARXNG' '1') -eq '1'
$SearxngCompose = Join-Path $Root 'services\searxng\docker-compose.yml'
$env:SEARXNG_PORT = "$SearxngPort"

$BackendPid   = Join-Path $RunDir 'backend.pid'
$FrontendPid  = Join-Path $RunDir 'frontend.pid'
$EmbeddingPid = Join-Path $RunDir 'embedding.pid'
$EmbeddingPortFile = Join-Path $RunDir 'embedding.port'

# ── Kurulum ─────────────────────────────────────────────────────────────────

function Get-Uv {
    $local = Join-Path $UvDir 'uv.exe'
    if (Test-Path -LiteralPath $local) { return $local }
    $cmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }

    Write-Step 'uv paket yöneticisi indiriliyor...'
    $target = 'x86_64-pc-windows-msvc'
    if ((Get-Arch) -eq 'arm64') { $target = 'aarch64-pc-windows-msvc' }
    $zip = Join-Path $env:TEMP "uv-$target.zip"
    Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/astral-sh/uv/releases/latest/download/uv-$target.zip" -OutFile $zip
    $tmp = Join-Path $ToolsDir 'uv-tmp'
    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }
    Expand-Zip $zip $tmp
    $exe = Get-ChildItem -LiteralPath $tmp -Recurse -Filter 'uv.exe' | Select-Object -First 1
    if (-not $exe) { throw 'uv.exe indirilen arşivde bulunamadı.' }
    New-Item -ItemType Directory -Force -Path $UvDir | Out-Null
    Get-ChildItem -LiteralPath $exe.DirectoryName -Filter '*.exe' | Copy-Item -Destination $UvDir -Force
    Remove-Item -LiteralPath $tmp -Recurse -Force
    Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
    return $local
}

function Install-PythonEnv([bool]$WithEmbedding) {
    $uv = Get-Uv
    if (-not (Test-Path -LiteralPath $Python)) {
        Write-Step "Python $PythonVersion sanal ortamı oluşturuluyor (.venv-win)..."
        Invoke-Native $uv @('venv', $VenvDir, '--python', $PythonVersion, '--python-preference', 'only-managed', '--seed') 'Sanal ortam oluşturma'
    }

    $req = Join-Path $Root 'backend\requirements.txt'
    $stamp = Join-Path $VenvDir '.requirements.sha256'
    $hash = Get-FilesHash @($req)
    if (-not (Test-Stamp $stamp $hash)) {
        Write-Step 'Python paketleri kuruluyor (ilk seferde birkaç dakika sürebilir)...'
        # Windows kullanımdaki .pyd/.dll dosyalarının üzerine yazdırmaz; önce Python servislerini durdur.
        Stop-Background 'Backend' $BackendPid
        Stop-Background 'Embedding' $EmbeddingPid
        Invoke-Native $uv @('pip', 'install', '--python', $Python, '-r', $req) 'Python paketlerinin kurulumu'
        Set-Stamp $stamp $hash
    }

    if ($WithEmbedding) {
        $ereq = Join-Path $Root 'services\embedding\requirements.txt'
        $estamp = Join-Path $VenvDir '.embedding.sha256'
        $ehash = Get-FilesHash @($ereq)
        if (-not (Test-Stamp $estamp $ehash)) {
            Write-Step 'Yerel embedding servisi paketleri kuruluyor (PyTorch büyük bir indirmedir)...'
            Stop-Background 'Backend' $BackendPid
            Stop-Background 'Embedding' $EmbeddingPid
            Invoke-Native $uv @('pip', 'install', '--python', $Python, '-r', $ereq) 'Embedding paketlerinin kurulumu'
            Set-Stamp $estamp $ehash
        }
    }
}

function Get-Node {
    $local = Join-Path $NodeDir 'node.exe'
    if (Test-Path -LiteralPath $local) { return $local }

    $cmd = Get-Command node -ErrorAction SilentlyContinue
    if ($cmd) {
        $ver = ''
        try { $ver = [string](& $cmd.Source --version) } catch {}
        if ($ver -match '^v(\d+)\.' -and [int]$Matches[1] -ge 20) { return $cmd.Source }
    }

    Write-Step 'Taşınabilir Node.js (LTS) indiriliyor...'
    $arch = Get-Arch
    $releases = Invoke-RestMethod -UseBasicParsing -Uri 'https://nodejs.org/dist/index.json'
    $rel = $releases | Where-Object { $_.lts -and ($_.files -contains "win-$arch-zip") } | Select-Object -First 1
    if (-not $rel) { throw 'Uygun bir Node.js sürümü bulunamadı.' }
    $name = "node-$($rel.version)-win-$arch"
    $zip = Join-Path $env:TEMP "$name.zip"
    Invoke-WebRequest -UseBasicParsing -Uri "https://nodejs.org/dist/$($rel.version)/$name.zip" -OutFile $zip
    $tmp = Join-Path $ToolsDir 'node-tmp'
    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }
    Expand-Zip $zip $tmp
    if (Test-Path -LiteralPath $NodeDir) { Remove-Item -LiteralPath $NodeDir -Recurse -Force }
    Move-Item -LiteralPath (Join-Path $tmp $name) -Destination $NodeDir
    Remove-Item -LiteralPath $tmp -Recurse -Force
    Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
    return $local
}

function Get-NpmCli([string]$Node) {
    $cli = Join-Path (Split-Path -Parent $Node) 'node_modules\npm\bin\npm-cli.js'
    if (-not (Test-Path -LiteralPath $cli)) { throw "npm bulunamadı: $cli" }
    return $cli
}

function Install-FrontendDeps([string]$Node) {
    $fe = Join-Path $Root 'frontend'
    $nm = Join-Path $fe 'node_modules'
    $stamp = Join-Path $nm '.local-notebook-win.sha256'
    $hash = Get-TextHash ((Get-FilesHash @((Join-Path $fe 'package-lock.json'), (Join-Path $fe 'package.json'))) + "|win-$(Get-Arch)")
    $vite = Join-Path $nm 'vite\bin\vite.js'
    if ((Test-Stamp $stamp $hash) -and (Test-Path -LiteralPath $vite)) { return }

    # Mac'ten kopyalanan node_modules macOS'a özgü ikili dosyalar (esbuild, rollup) içerir; npm ci baştan kurar.
    Write-Step 'Arayüz paketleri kuruluyor (npm ci)...'
    # Çalışan arayüz node_modules içindeki dosyaları (esbuild.exe vb.) kilitler; önce durdur.
    Stop-Background 'Arayüz' $FrontendPid
    $npm = Get-NpmCli $Node
    Push-Location -LiteralPath $fe
    try {
        Invoke-Native $Node @($npm, 'ci', '--no-audit', '--no-fund') 'Arayüz paketlerinin kurulumu'
    } finally { Pop-Location }
    Set-Stamp $stamp $hash
}

function Test-LongPaths {
    try {
        $v = (Get-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem' -Name LongPathsEnabled -ErrorAction Stop).LongPathsEnabled
        if ($v -eq 1) { return }
    } catch {}
    if ($Root.Length -gt 60) {
        Write-Warn "Windows uzun dosya yolu desteği kapalı ve proje yolu uzun ($($Root.Length) karakter)."
        Write-Host  '        Uzun adlı belgelerde 260 karakter sınırına takılabilirsiniz. Çözüm: projeyi kısa bir yola'
        Write-Host  '        taşıyın (ör. C:\Local-Notebook) ya da yönetici PowerShell''de şunu çalıştırın:'
        Write-Host  '        Set-ItemProperty HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem LongPathsEnabled 1'
    }
}

function Install-All([bool]$WithEmbedding) {
    Test-LongPaths
    Install-PythonEnv $WithEmbedding
    $node = Get-Node
    Install-FrontendDeps $node
    return $node
}

# ── Süreç yönetimi ──────────────────────────────────────────────────────────

# PID dosyasındaki süreç hâlâ çalışıyorsa PID'i döndürür. start.ps1 servisleri cmd.exe üzerinden
# başlatır; yerel embedding servisini backend de doğrudan (python.exe) başlatabilir.
function Get-RunningPid([string]$PidFile) {
    if (-not (Test-Path -LiteralPath $PidFile)) { return $null }
    $raw = (Get-Content -LiteralPath $PidFile -Raw).Trim()
    $procId = 0
    if (-not [int]::TryParse($raw, [ref]$procId)) { return $null }
    $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if ($p -and ($p.ProcessName -eq 'cmd' -or $p.ProcessName -like 'python*')) { return $procId }
    return $null
}

# 10 MB'ı aşan log dosyasını .1 olarak kenara alır (loglar artık eklenerek yazılıyor).
function Rotate-Log([string]$LogFile) {
    try {
        if ((Test-Path -LiteralPath $LogFile) -and ((Get-Item -LiteralPath $LogFile).Length -gt 10MB)) {
            Move-Item -LiteralPath $LogFile -Destination "$LogFile.1" -Force
        }
    } catch {}
}

# ── Port çakışmaları ────────────────────────────────────────────────────────
# Windows, bir program 0.0.0.0:8080'i dinlerken başka bir programın 127.0.0.1:8080'e bağlanmasına
# izin verir. O zaman iki program aynı portta çalışır ve "localhost" yanlış programa gidebilir
# (ör. llama.cpp'nin llama-server'ı da varsayılan olarak 8080'i kullanır). Bu yüzden dinleyen
# süreçlere tek tek bakılır ve gerekirse boş bir porta geçilir.

# Portu dinleyen süreçlerin PID'leri; Get-NetTCPConnection yoksa $null.
function Get-PortOwners([int]$Port) {
    try {
        $c = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop)
        return @($c | ForEach-Object { [int]$_.OwningProcess } | Sort-Object -Unique)
    } catch {
        if ($_.CategoryInfo.Category -eq 'ObjectNotFound') { return @() }
        return $null
    }
}

function Test-PortAnswers([string]$Address, [int]$Port) {
    $client = $null
    try {
        $family = ([System.Net.IPAddress]::Parse($Address)).AddressFamily
        $client = New-Object System.Net.Sockets.TcpClient -ArgumentList $family
        $ar = $client.BeginConnect($Address, $Port, $null, $null)
        if ($ar.AsyncWaitHandle.WaitOne(300) -and $client.Connected) { return $true }
        return $false
    } catch { return $false } finally { if ($client) { $client.Close() } }
}

function Get-ProcessTree([int]$RootPid) {
    $tree = @{}
    $tree[$RootPid] = $true
    try {
        $all = @(Get-CimInstance Win32_Process -Property ProcessId, ParentProcessId -ErrorAction Stop)
        $added = $true
        while ($added) {
            $added = $false
            foreach ($p in $all) {
                if ($tree.ContainsKey([int]$p.ParentProcessId) -and -not $tree.ContainsKey([int]$p.ProcessId)) {
                    $tree[[int]$p.ProcessId] = $true; $added = $true
                }
            }
        }
    } catch {}
    return $tree
}

function Get-ProcessLabel([int]$ProcId) {
    $p = Get-Process -Id $ProcId -ErrorAction SilentlyContinue
    if ($p) { return $p.ProcessName }
    return "PID $ProcId"
}

# Porttaki "yabancı" (bizim başlatmadığımız) dinleyicinin adı; yoksa $null.
function Get-ForeignListener([int]$Port, [string]$PidFile) {
    $ours = Get-RunningPid $PidFile
    $owners = Get-PortOwners $Port
    if ($null -ne $owners) {
        $tree = @{}
        if ($ours) { $tree = Get-ProcessTree $ours }
        foreach ($o in $owners) {
            if (-not $tree.ContainsKey($o)) { return (Get-ProcessLabel $o) }
        }
    }
    if (-not $ours) {
        if ((Test-PortAnswers '127.0.0.1' $Port) -or (Test-PortAnswers '::1' $Port)) { return 'başka bir program' }
    } elseif (Test-PortAnswers '::1' $Port) {
        # Bizimki yalnızca IPv4'te dinler; ::1'de yanıt veren başka bir programdır.
        return 'başka bir program'
    }
    return $null
}

function Test-PortFree([int]$Port) {
    $owners = Get-PortOwners $Port
    if ($owners -and $owners.Count -gt 0) { return $false }
    return -not ((Test-PortAnswers '127.0.0.1' $Port) -or (Test-PortAnswers '::1' $Port))
}

function Find-FreePort([int]$From, [int[]]$Exclude) {
    for ($p = $From + 1; $p -le $From + 200; $p++) {
        if ($Exclude -contains $p) { continue }
        if (Test-PortFree $p) { return $p }
    }
    throw "$From portundan sonra boş port bulunamadı."
}

# .env içindeki bir değeri günceller ya da ekler (UTF-8, BOM'suz, mevcut satır sonları korunur).
function Set-EnvValue([string]$Key, [string]$Value) {
    $text = ''
    if (Test-Path -LiteralPath $EnvFile) { $text = [IO.File]::ReadAllText($EnvFile, [System.Text.Encoding]::UTF8) }
    $nl = "`n"; if ($text.Contains("`r`n")) { $nl = "`r`n" }
    $pattern = '(?m)^[ \t]*' + [regex]::Escape($Key) + '[ \t]*=.*$'
    if ([regex]::IsMatch($text, $pattern)) {
        $text = [regex]::Replace($text, $pattern, ($Key + '=' + $Value).Replace('$', '$$'))
    } else {
        if ($text.Length -gt 0 -and -not $text.EndsWith("`n")) { $text += $nl }
        $text += "$Key=$Value$nl"
    }
    [IO.File]::WriteAllText($EnvFile, $text, $Utf8NoBom)
    Set-Item -Path "Env:$Key" -Value $Value
}

# Port başka bir programdaysa boş bir port seçer ve .env'e kaydeder.
function Resolve-ServicePort([string]$Name, [string]$Key, [int]$Port, [string]$PidFile, [int[]]$Exclude) {
    $foreign = Get-ForeignListener $Port $PidFile
    if (-not $foreign) { return $Port }
    if (Get-RunningPid $PidFile) { Stop-Background $Name $PidFile }
    $new = Find-FreePort $Port $Exclude
    Write-Warn "$Port portunu '$foreign' kullanıyor. $Name $new portuna taşındı ($Key=$new olarak .env'e kaydedildi)."
    Set-EnvValue $Key "$new"
    return $new
}

function Quote-Arg([string]$a) {
    if ($a -match '[\s"&|<>^()]' -or $a -eq '') { return '"' + ($a -replace '"', '\"') + '"' }
    return $a
}

# Bir süreci gizli pencerede başlatır; stdout+stderr log dosyasına gider.
# cmd.exe üzerinden başlatılır, böylece "down" tüm süreç ağacını (taskkill /T) durdurabilir.
function Start-Background([string]$Name, [string]$Exe, [string[]]$Arguments, [string]$WorkDir, [string]$LogFile, [string]$PidFile) {
    $existing = Get-RunningPid $PidFile
    if ($existing) { Write-Host "$Name zaten çalışıyor (PID $existing)."; return }
    Rotate-Log $LogFile
    $inner = ((@($Exe) + $Arguments) | ForEach-Object { Quote-Arg $_ }) -join ' '
    $cmdLine = '/d /s /c "' + $inner + ' >> "' + $LogFile + '" 2>&1"'
    $p = Start-Process -FilePath $env:ComSpec -ArgumentList $cmdLine -WorkingDirectory $WorkDir -WindowStyle Hidden -PassThru
    [IO.File]::WriteAllText($PidFile, "$($p.Id)", $Utf8NoBom)
}

function Stop-Background([string]$Name, [string]$PidFile) {
    $procId = Get-RunningPid $PidFile
    if ($procId) {
        Write-Host "$Name durduruluyor (PID $procId)..."
        Test-NativeQuiet 'taskkill.exe' @('/PID', "$procId", '/T', '/F') | Out-Null
    }
    Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
}

function Wait-Http([string]$Url, [int]$Seconds, [string]$PidFile) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $r = Invoke-WebRequest -UseBasicParsing -Uri $Url -TimeoutSec 2
            if ($r.StatusCode -lt 500) { return $true }
        } catch {}
        if ($PidFile -and -not (Get-RunningPid $PidFile)) { return $false }
        Start-Sleep -Milliseconds 700
    }
    return $false
}

# ── SearXNG (Docker) ────────────────────────────────────────────────────────

function Test-DockerCli { return [bool](Get-Command docker -ErrorAction SilentlyContinue) }
function Test-DockerReady { return (Test-NativeQuiet 'docker' @('info')) }
function Test-SearxngEnabled { return ($StartSearxng -and (Test-Path -LiteralPath $SearxngCompose) -and (Test-DockerCli)) }

function Start-Searxng([bool]$Reload) {
    if (-not (Test-SearxngEnabled)) {
        if ($StartSearxng -and -not (Test-DockerCli)) {
            Write-Host 'SearXNG atlandı: Docker Desktop kurulu değil (web araması kullanılamaz).'
        }
        return
    }
    if (-not (Test-DockerReady)) {
        $dd = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
        if (Test-Path -LiteralPath $dd) {
            Write-Host 'Docker Desktop başlatılıyor...'
            Start-Process -FilePath $dd -WindowStyle Minimized | Out-Null
        }
        for ($i = 0; $i -lt 60; $i++) {
            if (Test-DockerReady) { break }
            Start-Sleep -Seconds 1
        }
    }
    if (-not (Test-DockerReady)) {
        Write-Host 'SearXNG atlandı: Docker çalışmıyor (Docker Desktop''ı açıp yeniden başlatın).'
        return
    }
    if ([string]::IsNullOrWhiteSpace($env:SEARXNG_SECRET)) {
        $bytes = New-Object byte[] 32
        $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        $rng.GetBytes($bytes); $rng.Dispose()
        $env:SEARXNG_SECRET = ([BitConverter]::ToString($bytes) -replace '-', '').ToLowerInvariant()
        [IO.File]::AppendAllText($EnvFile, "`n# SearXNG secret (generated by start.ps1)`nSEARXNG_SECRET=$($env:SEARXNG_SECRET)`n", $Utf8NoBom)
    }
    Write-Host "SearXNG başlatılıyor: http://127.0.0.1:$SearxngPort ..."
    $log = Join-Path $LogDir 'searxng.log'
    Rotate-Log $log
    $code = Invoke-CmdLine ('docker compose -f "' + $SearxngCompose + '" up -d >> "' + $log + '" 2>&1')
    if ($code -ne 0) { Write-Host "SearXNG başlatılamadı; ayrıntı: $log"; return }
    if ($Reload) {
        Write-Host 'SearXNG ayarları yeniden yükleniyor...'
        Test-NativeQuiet 'docker' @('compose', '-f', $SearxngCompose, 'restart') | Out-Null
    }
}

function Stop-Searxng {
    if ((Test-SearxngEnabled) -and (Test-DockerReady)) {
        $ErrorActionPreference = 'Continue'
        $ids = (& docker compose -f $SearxngCompose ps -q 2>$null)
        if ($ids) {
            Write-Host 'SearXNG durduruluyor...'
            Test-NativeQuiet 'docker' @('compose', '-f', $SearxngCompose, 'stop') | Out-Null
        }
    }
}

function Test-SearxngRunning {
    if (-not ((Test-SearxngEnabled) -and (Test-DockerReady))) { return $false }
    $ErrorActionPreference = 'Continue'
    $ids = (& docker compose -f $SearxngCompose ps -q --status running 2>$null)
    return [bool]$ids
}

# ── Ağ erişimi (lan on / off / status) ──────────────────────────────────────

function Get-LanAddresses {
    $ips = @()
    try {
        $cfg = @(Get-NetIPConfiguration -ErrorAction Stop | Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq 'Up' })
        foreach ($c in $cfg) { foreach ($a in @($c.IPv4Address)) { if ($a.IPAddress) { $ips += [string]$a.IPAddress } } }
    } catch {}
    if ($ips.Count -eq 0) {
        try {
            $ips = @([System.Net.Dns]::GetHostAddresses([System.Net.Dns]::GetHostName()) |
                Where-Object { $_.AddressFamily -eq 'InterNetwork' } | ForEach-Object { $_.ToString() } |
                Where-Object { -not $_.StartsWith('127.') -and -not $_.StartsWith('169.254.') })
        } catch {}
    }
    return @($ips | Sort-Object -Unique)
}

function Get-LanUrls {
    $urls = @(Get-LanAddresses | ForEach-Object { "http://$($_):$FrontendPort" })
    if ($env:COMPUTERNAME) { $urls += "http://$($env:COMPUTERNAME.ToLowerInvariant()):$FrontendPort" }
    return $urls
}

function Show-LanStatus {
    if ($LanEnabled) {
        Write-Host 'Ağ erişimi: AÇIK. Aynı ağdaki telefon/bilgisayarlardan şu adreslerle açılır:' -ForegroundColor Green
        $urls = @(Get-LanUrls)
        if ($urls.Count -eq 0) { Write-Host '  (Bu bilgisayarın ağ adresi bulunamadı; ağa bağlı olduğundan emin olun.)' }
        foreach ($u in $urls) { Write-Host "  $u" }
        Write-Host 'Kapatmak için: .\start.ps1 lan off'
    } else {
        Write-Host 'Ağ erişimi: KAPALI (Local-Notebook yalnızca bu bilgisayardan açılır). Açmak için: .\start.ps1 lan on'
    }
}

function Test-IsAdmin {
    try {
        $id = [Security.Principal.WindowsIdentity]::GetCurrent()
        return (New-Object Security.Principal.WindowsPrincipal $id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch { return $false }
}

# Komutları yönetici olarak çalıştırır (gerekirse Windows onay penceresi açılır).
function Invoke-Elevated([string]$Script) {
    $Script = '$ErrorActionPreference = ''Stop''; ' + $Script
    if (Test-IsAdmin) {
        try { & ([scriptblock]::Create($Script)); return $true } catch { return $false }
    }
    $b64 = [Convert]::ToBase64String([System.Text.Encoding]::Unicode.GetBytes($Script))
    try {
        $p = Start-Process -FilePath 'powershell.exe' -Verb RunAs -WindowStyle Hidden -PassThru `
            -ArgumentList "-NoProfile -ExecutionPolicy Bypass -EncodedCommand $b64"
        $null = $p.Handle
        $p.WaitForExit()
        return ($p.ExitCode -eq 0)
    } catch { return $false }   # kullanıcı onay penceresini reddetti
}

function Set-LanFirewall([bool]$Enable) {
    $existing = $null
    try { $existing = @(Get-NetFirewallRule -DisplayName $FirewallRuleName -ErrorAction Stop) } catch {}
    if ($Enable) {
        if ($existing) {
            $ports = @($existing | Get-NetFirewallPortFilter | ForEach-Object { [string]$_.LocalPort })
            if ($ports -contains "$FrontendPort") { return }
        }
        Write-Host "Güvenlik duvarına $FrontendPort portu için izin kuralı ekleniyor (Windows yönetici onayı isteyecek)..."
        $s = "Remove-NetFirewallRule -DisplayName '$FirewallRuleName' -ErrorAction SilentlyContinue; " +
             "New-NetFirewallRule -DisplayName '$FirewallRuleName' -Description 'Local-Notebook arayuzune yerel agdan erisim' " +
             "-Direction Inbound -Action Allow -Protocol TCP -LocalPort $FrontendPort -Profile Private,Domain | Out-Null"
        if (Invoke-Elevated $s) { Write-Host 'Güvenlik duvarı kuralı eklendi (yalnızca Özel ve Etki alanı ağları).' }
        else {
            Write-Warn 'Güvenlik duvarı kuralı eklenemedi. Diğer cihazlar bağlanamazsa Windows''un "Erişime izin ver"'
            Write-Host '        uyarısında izin verin ya da bu komutu yeniden çalıştırıp yönetici onayı verin.'
        }
    } else {
        if (-not $existing) { return }
        Write-Host 'Güvenlik duvarı kuralı kaldırılıyor (Windows yönetici onayı isteyecek)...'
        if (-not (Invoke-Elevated "Remove-NetFirewallRule -DisplayName '$FirewallRuleName'")) {
            Write-Warn "Kural kaldırılamadı. Windows Defender Güvenlik Duvarı'nda '$FirewallRuleName' kuralını elle silebilirsiniz."
        }
    }
}

function Test-PublicNetwork {
    try {
        $pub = @(Get-NetConnectionProfile -ErrorAction Stop | Where-Object { [string]$_.NetworkCategory -eq 'Public' })
        if ($pub.Count -gt 0) {
            Write-Warn "Bağlı olduğunuz ağ ('$($pub[0].Name)') Ortak (Public) olarak işaretli; güvenlik duvarı kuralı bu ağda geçerli değil."
            Write-Host '        Evinizin/işyerinizin ağıysa: Ayarlar > Ağ ve İnternet > Wi-Fi (ya da Ethernet) > ağın adı >'
            Write-Host '        Ağ profili türü: Özel ağ. Kafe, otel gibi ortak ağlarda ağ erişimini açmayın.'
        }
    } catch {}
}

# Ağa açmadan önce: yönetici şifresi hâlâ varsayılan 'admin' ise yenisini iste.
function Protect-ForLan {
    # Varsayılan SECRET_KEY'i backend kendisi değiştirir (local-notebook-data\secret_key).
    # Yönetici şifresini de ilk açılışta değiştirir; bu denetim yine de bir güvenlik ağıdır.
    if (-not (Test-Path -LiteralPath $Python)) {
        Write-Warn 'Yönetici şifresi denetlenemedi (Python ortamı henüz kurulmamış). Önce uygulamayı bir kez başlatın.'
        return $false
    }
    $tool = Join-Path $Root 'backend\scripts\admin_password.py'
    $state = [string](& $Python $tool check)
    $user = EnvOr 'ADMIN_USERNAME' 'admin'
    if ($state.Trim() -ne 'default') { return $true }

    Write-Warn "Yönetici hesabının ('$user') şifresi hâlâ varsayılan 'admin'. Ağdaki herkes bununla girip"
    Write-Host '        ayarlardaki API anahtarlarınızı görebilir. Ağa açmadan önce yeni bir şifre belirleyin.'
    if (-not (Invoke-ResetPassword @($user))) { Write-Warn 'Şifre değiştirilmedi.'; return $false }
    return $true
}

# Bir hesabın şifresini sıfırlar (backend\scripts\reset_password.py; şifre iki kez sorulur, ekranda görünmez).
function Invoke-ResetPassword([string[]]$Arguments) {
    if (-not (Test-Path -LiteralPath $Python)) { throw 'Python ortamı kurulu değil; önce uygulamayı bir kez başlatın.' }
    if (-not $env:LC_MESSAGES) { $env:LC_MESSAGES = 'tr_TR.UTF-8' }   # betiğin iletileri Türkçe olsun
    $script = Join-Path $Root 'backend\scripts\reset_password.py'
    $argList = @('"' + $script + '"') + @($Arguments | ForEach-Object { Quote-Arg $_ })
    # Doğrudan bu konsolda çalışır: şifre girişi (getpass) konsolu kullanır ve çıktısı
    # bu fonksiyonun dönüş değerine karışmaz.
    $p = Start-Process -FilePath $Python -ArgumentList $argList -NoNewWindow -PassThru -WorkingDirectory (Join-Path $Root 'backend')
    $null = $p.Handle
    $p.WaitForExit()
    return ($p.ExitCode -eq 0)
}

function Restart-IfRunning {
    if ((Get-RunningPid $BackendPid) -or (Get-RunningPid $FrontendPid)) {
        Write-Step 'Servisler yeni ayarla yeniden başlatılıyor...'
        Stop-Services $true
        Start-Services @('-d')
    }
}

function Invoke-Lan([string[]]$Flags) {
    $action = 'status'
    if ($Flags.Count -gt 0) { $action = $Flags[0].ToLowerInvariant() }
    switch ($action) {
        'on' {
            if (-not (Protect-ForLan)) { Write-Host 'Ağ erişimi açılmadı.'; return }
            Set-EnvValue 'LOCAL_NOTEBOOK_LAN' '1'
            $script:LanEnabled = $true
            $script:FrontendHost = '0.0.0.0'
            Set-LanFirewall $true
            Test-PublicNetwork
            Restart-IfRunning
            Write-Host ''
            Show-LanStatus
        }
        'off' {
            Set-EnvValue 'LOCAL_NOTEBOOK_LAN' '0'
            if ((EnvOr 'BIND_HOST' '') -eq '0.0.0.0') { Set-EnvValue 'BIND_HOST' '127.0.0.1' }
            if ((EnvOr 'FRONTEND_HOST' '') -eq '0.0.0.0') { Set-EnvValue 'FRONTEND_HOST' '127.0.0.1' }
            $script:LanEnabled = $false
            $script:FrontendHost = '127.0.0.1'
            Set-LanFirewall $false
            Restart-IfRunning
            Write-Host ''
            Show-LanStatus
        }
        default { Show-LanStatus }
    }
}

# ── Yerel embedding servisi (start.sh ile aynı kurallar) ────────────────────

# Ayarlar tablosundan bir değer okur; veritabanı ya da anahtar yoksa boş döner.
function Read-Setting([string]$Key) {
    $db = Join-Path $DataDir 'local_notebook.db'
    if (-not (Test-Path -LiteralPath $db) -or -not (Test-Path -LiteralPath $Python)) { return '' }
    $code = "import sqlite3,sys;r=sqlite3.connect(sys.argv[1]).execute('select value from settings where key=? limit 1',(sys.argv[2],)).fetchone();print(r[0] if r and r[0] is not None else '')"
    $ErrorActionPreference = 'Continue'
    try { return ([string](& $Python -c $code $db $Key 2>$null)).Trim() } catch { return '' }
}

# Backend yerel embedding servisine Ayarlar'daki adresten (embedding_local_url) bağlanır;
# aynı portu kullan ki ikisi ayrışmasın. EMBEDDING_PORT yalnızca kayıtlı adres yoksa geçerlidir.
function Resolve-EmbeddingPort {
    $url = Read-Setting 'embedding_local_url'
    if ($url -match '^https?://(localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0)(:(\d+))?(/.*)?$' -and $Matches[3]) {
        $port = [int]$Matches[3]
        if ($port -ne $script:EmbeddingPort) {
            Write-Host "Embedding portu Ayarlar'dan alındı: $port (EMBEDDING_PORT $($script:EmbeddingPort) idi)."
            $script:EmbeddingPort = $port
        }
    }
}

# START_EMBEDDING: 0 = hiç başlatma, 1 = her zaman başlat, auto (varsayılan) = yerel model kuruluysa
# ve Ayarlar'da gömme kaynağı "yerel" ise başlat.
function Test-EmbeddingEnabled([bool]$Forced) {
    $mode = EnvOr 'START_EMBEDDING' 'auto'
    if ($Forced) { $mode = '1' }
    if ($mode -eq '0') { return $false }
    $hasModel = (-not [string]::IsNullOrWhiteSpace($env:MODEL)) -or (Test-Path -LiteralPath (Join-Path $ModelsDir 'bge-m3\config.json'))
    if (-not $hasModel) { return $false }
    if ($mode -eq '1') { return $true }
    if (-not (Test-Path -LiteralPath (Join-Path $DataDir 'local_notebook.db'))) { return $true }
    $src = Read-Setting 'embedding_source'
    return ($src -eq '' -or $src -eq 'local')
}

# ── Komutlar ────────────────────────────────────────────────────────────────

# ── Arayüzün derlenmesi ─────────────────────────────────────────────────────

# Arayüz hiç derlenmediyse ya da son derlemeden sonra bir kaynak dosyası değiştiyse $true.
function Test-FrontendBuildOutdated {
    $fe = Join-Path $Root 'frontend'
    $built = Join-Path $fe 'dist\index.html'
    if (-not (Test-Path -LiteralPath $built)) { return $true }
    $stamp = (Get-Item -LiteralPath $built).LastWriteTimeUtc
    foreach ($dir in @('src', 'public')) {
        $d = Join-Path $fe $dir
        if (Test-Path -LiteralPath $d) {
            $newer = Get-ChildItem -LiteralPath $d -Recurse -File -ErrorAction SilentlyContinue |
                Where-Object { $_.LastWriteTimeUtc -gt $stamp } | Select-Object -First 1
            if ($newer) { return $true }
        }
    }
    foreach ($f in @('index.html', 'vite.config.ts', 'package-lock.json')) {
        $x = Join-Path $fe $f
        if ((Test-Path -LiteralPath $x) -and (Get-Item -LiteralPath $x).LastWriteTimeUtc -gt $stamp) { return $true }
    }
    return $false
}

# Ayrı bir klasöre derleyip yerine koyar; derleme başarısız olursa çalışan son arayüz yerinde kalır.
function Build-FrontendBundle([string]$Node) {
    $fe = Join-Path $Root 'frontend'
    $dist = Join-Path $fe 'dist'
    $new = Join-Path $fe 'dist.new'
    Write-Step 'Arayüz derleniyor (bir dakika kadar sürebilir)...'
    # Çalışan arayüz dist klasörünü sunar; Windows kullanımdaki klasörün değiştirilmesine izin vermez.
    Stop-Background 'Arayüz' $FrontendPid
    if (Test-Path -LiteralPath $new) { Remove-Item -LiteralPath $new -Recurse -Force }
    $ok = $false
    Push-Location -LiteralPath $fe
    try {
        & $Node 'node_modules\vite\bin\vite.js' 'build' '--outDir' 'dist.new' '--emptyOutDir' '--logLevel' 'warn' | Out-Host
        $ok = ($LASTEXITCODE -eq 0)
    } finally { Pop-Location }
    if ($ok -and (Test-Path -LiteralPath (Join-Path $new 'index.html'))) {
        if (Test-Path -LiteralPath $dist) { Remove-Item -LiteralPath $dist -Recurse -Force }
        Rename-Item -LiteralPath $new -NewName 'dist'
        return
    }
    if (Test-Path -LiteralPath $new) { Remove-Item -LiteralPath $new -Recurse -Force -ErrorAction SilentlyContinue }
    if (Test-Path -LiteralPath (Join-Path $dist 'index.html')) {
        Write-Warn 'Arayüz derlenemedi; önceki derleme kullanılıyor.'
        return
    }
    throw 'Arayüz derlenemedi (yukarıdaki iletilere bakın).'
}

# Belge ayrıştırma korumasının (ayrı süreç, bellek ve süre sınırı) bu bilgisayarda çalıştığını
# dener. Başarılı olunca koruma kodu değişene kadar yeniden denenmez.
function Test-ParserIsolation {
    if (@('0', 'false', 'no', 'off') -contains "$($env:PARSER_ISOLATION)".Trim().ToLowerInvariant()) { return }
    $files = @('backend\workers\parsers\isolation.py', 'backend\utils\win_job.py', 'backend\scripts\isolation_check.py') |
        ForEach-Object { Join-Path $Root $_ }
    $hash = Get-FilesHash $files
    $stamp = Join-Path $VenvDir '.isolation-check'
    if (Test-Stamp $stamp $hash) { return }
    Write-Step 'Belge koruması deneniyor...'
    $log = Join-Path $LogDir 'isolation_check.log'
    Push-Location -LiteralPath (Join-Path $Root 'backend')
    try { $ok = Test-NativeQuiet $Python @('-m', 'scripts.isolation_check', $log) } finally { Pop-Location }
    if ($ok) {
        Set-Stamp $stamp $hash
        Write-Host 'Belge koruması çalışıyor.' -ForegroundColor Green
    } elseif ($LASTEXITCODE -eq 2) {
        Write-Warn "Belge korumasının sınırlarından biri uygulanamadı (ayrıntı: $log)."
    } else {
        # Ayrı süreç hiç çalışmıyorsa belge yükleme de çalışmaz; bu açılışta eski davranışa dönülür.
        $env:PARSER_ISOLATION = '0'
        Write-Warn "Belge koruması çalışmadı ve kapatıldı; belgeler eskisi gibi işlenecek (ayrıntı: $log)."
    }
}

function Start-Services([string[]]$Flags) {
    $detach = $false; $build = $false; $forceEmbedding = $false
    $reloadSearxng = $false
    foreach ($f in $Flags) {
        switch ($f) {
            { $_ -in @('-d', '--detach', '-Detach') } { $detach = $true }
            '--build' { $build = $true }
            '--with-embedding' { $forceEmbedding = $true }
            '--reload-searxng' { $reloadSearxng = $true }
        }
    }

    $node = Install-All $false
    Test-ParserIsolation
    $withEmbedding = Test-EmbeddingEnabled $forceEmbedding
    if ($withEmbedding) {
        Install-PythonEnv $true
        Resolve-EmbeddingPort
    }
    $fe = Join-Path $Root 'frontend'

    # Arayüz varsayılan olarak derlenmiş hâliyle (frontend\dist) sunulur ve kaynak değiştiğinde
    # kendiliğinden yeniden derlenir. --build ayrıca tip denetimi yapar ve derlemeyi zorlar.
    if (-not $FrontendDev) {
        if ($build) {
            Write-Step 'Tip denetimi (vue-tsc)...'
            Push-Location -LiteralPath $fe
            try { Invoke-Native $node @('node_modules\vue-tsc\bin\vue-tsc.js', '-b') 'Tip denetimi' } finally { Pop-Location }
        }
        if ($build -or (Test-FrontendBuildOutdated)) { Build-FrontendBundle $node }
    }

    Start-Searxng $reloadSearxng

    $script:BackendPort = Resolve-ServicePort 'Backend' 'BACKEND_PORT' $BackendPort $BackendPid @($FrontendPort, $SearxngPort, $EmbeddingPort)
    $frontendBefore = $FrontendPort
    $script:FrontendPort = Resolve-ServicePort 'Arayüz' 'FRONTEND_PORT' $FrontendPort $FrontendPid @($BackendPort, $SearxngPort, $EmbeddingPort)
    if ($FrontendPort -ne $frontendBefore -and $LanEnabled) { Set-LanFirewall $true }

    if ($withEmbedding) {
        if (Get-RunningPid $EmbeddingPid) {
            Write-Host "Yerel embedding servisi zaten çalışıyor (PID $(Get-RunningPid $EmbeddingPid))."
        } else {
            Write-Host "Yerel embedding servisi başlatılıyor: http://localhost:$EmbeddingPort ..."
            $env:PORT = "$EmbeddingPort"
            Start-Background 'Embedding' $Python @('server.py') (Join-Path $Root 'services\embedding') `
                (Join-Path $LogDir 'embedding.log') $EmbeddingPid
            [IO.File]::WriteAllText($EmbeddingPortFile, "$EmbeddingPort", $Utf8NoBom)
        }
    }

    Write-Host "Backend başlatılıyor: http://localhost:$BackendPort ..."
    $env:PORT = "$BackendPort"
    Start-Background 'Backend' $Python @('-m', 'uvicorn', 'main:app', '--host', $BackendHost, '--port', "$BackendPort") `
        (Join-Path $Root 'backend') (Join-Path $LogDir 'backend.log') $BackendPid

    Write-Host "Arayüz başlatılıyor: http://localhost:$FrontendPort ..."
    # Node 18+ "localhost"u önce IPv6 (::1) olarak çözer; backend 127.0.0.1'de dinlediği için açık adres verilir.
    $env:VITE_PROXY_TARGET = "http://127.0.0.1:$BackendPort"
    # Ağdan bilgisayar adıyla (ör. http://masaustu:8080) açılabilmesi için vite'ın izin verdiği adlar.
    if ($env:COMPUTERNAME) { $cn = $env:COMPUTERNAME.ToLowerInvariant(); $env:VITE_ALLOWED_HOSTS = "$cn,$cn.local" }
    # "preview" derlenmiş arayüzü sunar ve /api isteklerini geliştirme sunucusu gibi backend'e iletir.
    $viteMode = 'preview'
    if ($FrontendDev) { $viteMode = 'dev' }
    Start-Background 'Frontend' $node @('node_modules\vite\bin\vite.js', $viteMode, '--host', $FrontendHost, '--port', "$FrontendPort", '--strictPort') `
        $fe (Join-Path $LogDir 'frontend.log') $FrontendPid

    Write-Host 'Backend''in hazır olması bekleniyor...'
    if (-not (Wait-Http "http://127.0.0.1:$BackendPort/health" 120 $BackendPid)) {
        Write-Warn 'Backend yanıt vermedi. Son log satırları:'
        $bl = Join-Path $LogDir 'backend.log'
        if (Test-Path -LiteralPath $bl) { Get-Content -LiteralPath $bl -Tail 25 -Encoding UTF8 | ForEach-Object { Write-Host "  $_" } }
        throw 'Backend başlatılamadı.'
    }
    if (-not (Wait-Http "http://127.0.0.1:$FrontendPort/" 60 $FrontendPid)) {
        $fl = Join-Path $LogDir 'frontend.log'
        if (Get-RunningPid $FrontendPid) {
            Write-Warn "Arayüz henüz yanıt vermiyor; hâlâ açılıyor olabilir. Log: $fl"
        } else {
            Write-Warn 'Arayüz açılırken durdu. Son log satırları:'
            if (Test-Path -LiteralPath $fl) { Get-Content -LiteralPath $fl -Tail 15 -Encoding UTF8 | ForEach-Object { Write-Host "  $_" } }
            throw 'Arayüz başlatılamadı.'
        }
    }

    Write-Host ''
    Write-Host 'Local-Notebook çalışıyor:' -ForegroundColor Green
    Write-Host "  Arayüz:   http://localhost:$FrontendPort"
    if ($LanEnabled) {
        foreach ($u in Get-LanUrls) { Write-Host "  Ağdan:    $u" -ForegroundColor Green }
    }
    Write-Host "  Backend:  http://localhost:$BackendPort/health"
    if (Test-SearxngRunning) { Write-Host "  SearXNG:  http://127.0.0.1:$SearxngPort" }
    if ($withEmbedding) { Write-Host "  Embedding: http://localhost:$EmbeddingPort/health" }
    Write-Host "  Loglar:   $LogDir"

    # Backend, varsayılan 'admin' şifresini ilk açılışta rastgele bir şifreyle değiştirip bu dosyaya yazar.
    $pwFile = Join-Path $DataDir 'admin_password.txt'
    if (Test-Path -LiteralPath $pwFile) {
        $pw = ''
        try { $pw = ([IO.File]::ReadAllText($pwFile)).Trim() } catch {}
        Write-Host ''
        Write-Host "Yönetici girişi: kullanıcı adı '$(EnvOr 'ADMIN_USERNAME' 'admin')', şifre: $pw" -ForegroundColor Yellow
        Write-Host '  Giriş yaptıktan sonra şifrenizi değiştirin (Yönetim sayfası ya da .\start.ps1 reset-password) ve şu dosyayı silin:'
        Write-Host "  $pwFile"
    }

    if (-not $detach) {
        Write-Host 'Logları izlemeyi bırakmak için Ctrl+C (servisler çalışmaya devam eder; durdurmak için: .\start.ps1 down).'
        Show-Logs @('-f')
    }
}

function Stop-Services([bool]$KeepSearxng) {
    Stop-Background 'Arayüz' $FrontendPid
    Stop-Background 'Backend' $BackendPid
    Stop-Background 'Embedding' $EmbeddingPid
    Remove-Item -LiteralPath $EmbeddingPortFile -Force -ErrorAction SilentlyContinue
    if (-not $KeepSearxng) { Stop-Searxng }
    Write-Host 'Tüm Local-Notebook servisleri durduruldu.'
}

function Show-Status {
    foreach ($item in @(@('Backend', $BackendPid, "http://localhost:$BackendPort/health"),
                        @('Frontend', $FrontendPid, "http://localhost:$FrontendPort"),
                        @('Embedding', $EmbeddingPid, "http://localhost:$EmbeddingPort/health"))) {
        $procId = Get-RunningPid $item[1]
        if ($procId) { Write-Host "  [ÇALIŞIYOR] $($item[0]) (PID $procId) -> $($item[2])" -ForegroundColor Green }
        else { Write-Host "  [DURDU]     $($item[0])" }
    }
    if (Test-SearxngRunning) { Write-Host "  [ÇALIŞIYOR] SearXNG -> http://127.0.0.1:$SearxngPort" -ForegroundColor Green }
    else { Write-Host '  [DURDU]     SearXNG' }
    Write-Host ''
    Show-LanStatus
}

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

function Show-Logs([string[]]$Flags) {
    $files = @((Join-Path $LogDir 'backend.log'), (Join-Path $LogDir 'frontend.log'))
    foreach ($f in $files) {
        if (Test-Path -LiteralPath $f) {
            Write-Host "==> $(Split-Path -Leaf $f) <==" -ForegroundColor DarkGray
            Get-Content -LiteralPath $f -Tail 30 -Encoding UTF8
        }
    }
    if ($Flags -notcontains '-f') { return }
    $offsets = @{}
    foreach ($f in $files) { $offsets[$f] = 0; if (Test-Path -LiteralPath $f) { $offsets[$f] = (Get-Item -LiteralPath $f).Length } }
    while ($true) {
        foreach ($f in $files) {
            $o = $offsets[$f]
            $text = Read-NewText $f ([ref]$o)
            $offsets[$f] = $o
            if ($text) { Write-Host -NoNewline $text }
        }
        Start-Sleep -Milliseconds 500
    }
}

$Command = 'up'
$Rest = @()
if ($args.Count -gt 0) { $Command = [string]$args[0]; if ($args.Count -gt 1) { $Rest = @($args[1..($args.Count - 1)] | ForEach-Object { [string]$_ }) } }

switch ($Command.ToLowerInvariant()) {
    { $_ -in @('up', 'start') } { Start-Services $Rest }
    'install' { [void](Install-All ($Rest -contains '--with-embedding')); Write-Host 'Kurulum tamam.' -ForegroundColor Green }
    { $_ -in @('down', 'stop') } { Stop-Services $false }
    'restart' {
        Stop-Services $true
        Start-Services (@('-d', '--reload-searxng') + $Rest)
    }
    { $_ -in @('status', 'ps') } { Show-Status }
    'logs' { Show-Logs $Rest }
    'lan' { Invoke-Lan $Rest }
    'reset-password' { if (Invoke-ResetPassword $Rest) { exit 0 } else { exit 1 } }
    default {
        Write-Host 'Kullanım: .\start.ps1 [install | up [-d] [--build] [--with-embedding] | down | restart | status | logs [-f] | lan [on|off] | reset-password [kullanıcı]]'
        exit 1
    }
}
