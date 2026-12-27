# Local-Notebook'u Windows'ta çalıştırma

## Başlatma

**`Local-Notebook.bat`** dosyasını çift tıklayın. Tarayıcıda Local-Notebook açılır (bu kurulumda
http://localhost:8090) ve pencerede bir işlem menüsü görünür (tarayıcıyı aç, canlı loglar, yeniden
başlat, durdur, ağ erişimi, şifre sıfırlama).

- **`Yeniden Başlat.bat`**: servisleri yeniden başlatır.
- **`Durdur.bat`**: servislerin hepsini durdurur.

İlk çalıştırmada her şey proje klasörünün içine kurulur, sisteme hiçbir şey kurulmaz.
Bu işlem internet hızınıza göre birkaç dakika sürer:

| Klasör | İçerik |
| --- | --- |
| `.tools\uv`, `.tools\python` | uv paket yöneticisi ve onun indirdiği Python 3.12 |
| `.venv-win` | Windows sanal ortamı (Mac'teki `.venv` olduğu gibi kalır) |
| `.node-win` | Taşınabilir Node.js LTS (sistemde Node 20+ varsa o kullanılır) |
| `frontend\node_modules` | Windows için yeniden kurulan arayüz paketleri |

Sonraki açılışlarda yalnızca `backend\requirements.txt` ya da `frontend\package-lock.json`
değiştiyse paketler güncellenir.

Arayüz derlenmiş hâliyle (`frontend\dist`) sunulur. Bir güncellemeden sonra kaynak dosyaları
değiştiyse başlatıcı arayüzü kendiliğinden yeniden derler (bir dakika kadar sürer); derleme
başarısız olursa önceki arayüz kullanılmaya devam eder. Geliştirme yaparken değişikliklerin
anında görünmesi için `.env` dosyasına `FRONTEND_DEV=1` yazabilirsiniz.

## İlk giriş

Uygulama, varsayılan `admin` şifresini ilk açılışta rastgele bir şifreyle değiştirir ve
`local-notebook-data\admin_password.txt` dosyasına yazar. Başlatıcı bu şifreyi pencerede
gösterir. Giriş yaptıktan sonra şifrenizi Yönetim sayfasından değiştirin ve o dosyayı silin.

Şifrenizi unutursanız menüde **[6]**'yı seçin ya da `.\start.ps1 reset-password` çalıştırın
(başka bir kullanıcı için: `.\start.ps1 reset-password kullanici-adi`). Yeni şifre iki kez
sorulur ve yazarken ekranda görünmez; hesabın açık oturumları kapatılır.

## Komut satırından

PowerShell'de proje klasöründe:

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1 up -d     # arka planda başlat
powershell -ExecutionPolicy Bypass -File .\start.ps1 status    # durum
powershell -ExecutionPolicy Bypass -File .\start.ps1 logs -f   # canlı loglar
powershell -ExecutionPolicy Bypass -File .\start.ps1 restart
powershell -ExecutionPolicy Bypass -File .\start.ps1 down
powershell -ExecutionPolicy Bypass -File .\start.ps1 install   # yalnızca kurulum
powershell -ExecutionPolicy Bypass -File .\start.ps1 lan on    # ağ erişimini aç (off: kapat)
powershell -ExecutionPolicy Bypass -File .\start.ps1 reset-password   # yönetici şifresini sıfırla
```

`up` şu seçenekleri de alır: `--build` (arayüzü `frontend\dist`'e derler),
`--with-embedding` (yerel embedding servisini her durumda kurar ve başlatır).

Yerel embedding servisi (bge-m3) `local-notebook-data\models\bge-m3` klasöründe model varsa ve
Ayarlar'da gömme kaynağı "yerel" seçiliyse otomatik başlar; gereken paketler (PyTorch dahil,
büyük bir indirme) o zaman kurulur. Uzak bir gömme API'si kullanıyorsanız kurulmaz.

## Mac'ten taşınan veriler

`local-notebook-data` klasörü (veritabanı, yüklenen belgeler, vektör veritabanı `milvus.db`)
Windows'ta olduğu gibi kullanılır; belgeleri yeniden yüklemek ya da dizinlemek gerekmez.
Vektör veritabanı Milvus Lite 3.x ile tutulur; bu sürüm saf Python'dur ve Windows'ta çalışır.

## Web araması (SearXNG)

Web araması için [Docker Desktop](https://www.docker.com/products/docker-desktop/) gerekir.
Kuruluysa başlatıcı Docker Desktop'ı açar ve SearXNG'yi başlatır. Docker yoksa uygulama
web araması olmadan çalışır. Kapatmak için `.env` dosyasına `LOCAL_NOTEBOOK_SEARXNG=0` yazın.

## Notlar

- Güvenlik: Belgeler, bellek ve süre sınırı olan ayrı bir süreçte ayrıştırılır; bozuk ya da aşırı
  ağır bir dosya yalnızca kendi yüklemesini başarısız kılar. Sınırlar `.env` içinden değiştirilebilir:
  `PARSER_MAX_MEMORY_MB` (varsayılan 2048), `PARSER_TIMEOUT_SECONDS` (varsayılan 1800).
  Başlatıcı korumanın çalıştığını dener; sonuç `local-notebook-data\logs\isolation_check.log`
  dosyasına yazılır. Koruma süreci hiç çalışmazsa uyarı gösterilir ve belgeler korumasız, eskisi gibi
  işlenir.

- Portlar `.env` içinde (`FRONTEND_PORT`, `BACKEND_PORT`). Bir port başka bir programdaysa
  (ör. llama.cpp'nin llama-server'ı da 8080'i kullanır) başlatıcı programın adını söyler, boş bir
  porta geçer ve yeni portu `.env`'e yazar.
- Tarayıcıda Local-Notebook yerine başka bir uygulama görünüyorsa, o adresi daha önce başka bir
  program kullanmış ve tarayıcı onu önbellekten gösteriyordur: Ctrl+Shift+R ile yenileyin ya da
  adres çubuğundaki simge > Site ayarları > Verileri sil.

## Ağdaki diğer cihazlardan erişim (telefon, tablet, başka bilgisayar)

Varsayılan olarak kapalıdır: Local-Notebook yalnızca bu bilgisayardan açılır. Açmak için
başlatıcı menüsünde **[5]**'i seçin ya da `.\start.ps1 lan on` çalıştırın. Bu işlem:

1. Yönetici şifresi hâlâ `admin` ise yeni bir şifre ister; şifre belirlenmeden ağ erişimi açılmaz.
   (Oturum anahtarını uygulama kendisi güvenli bir değerle değiştirir.)
2. Windows Güvenlik Duvarı'na yalnızca arayüz portu için, yalnızca Özel ve Etki alanı ağlarında
   geçerli bir izin kuralı ekler (Windows yönetici onayı ister).
3. Ağınız "Ortak" olarak işaretliyse uyarır.
4. Servisleri yeniden başlatır ve diğer cihazlarda açılacak adresleri gösterir
   (ör. `http://192.168.1.23:8090` ya da `http://bilgisayar-adi:8090`).

Yalnızca arayüz ağa açılır; backend her zaman bu bilgisayarda (`127.0.0.1`) kalır. Kapatmak
için menüde yine **[5]** ya da `.\start.ps1 lan off` (güvenlik duvarı kuralı da kaldırılır).
Durum: `.\start.ps1 lan`.
- Windows'ta dosya yolları varsayılan olarak 260 karakterle sınırlıdır. Proje çok uzun bir
  yoldaysa başlatıcı uyarır; projeyi kısa bir yola (ör. `C:\Local-Notebook`) taşıyabilir ya da
  uzun yol desteğini açabilirsiniz.
- Loglar: `local-notebook-data\logs\backend.log` ve `frontend.log`.
- Mac'e özgü dosyalar (`*.command`, `start.sh`, `.venv`, `.node`) Windows'ta kullanılmaz;
  silinmeleri gerekmez.
