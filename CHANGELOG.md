# Değişiklik Günlüğü

Bu projedeki önemli değişiklikler bu dosyada tutulur. Sürüm numaraları [Anlamsal Sürümleme](https://semver.org/lang/tr/) kuralına uyar.

## [Yayımlanmadı]

## [1.1.0] - 2026-12-27

Uzun sohbetlerde ve küçük modellerde güvenilir yanıtlar, kelimeyle arama, koyu görünüm, telefon düzeni ve çok sayıda güvenlik iyileştirmesi. Verileriniz olduğu gibi kalır. Güncelledikten sonra bir kez yeniden giriş yapmanız gerekir.

### Yeni
- **Koyu görünüm.** Hesap menüsünden Açık, Koyu ya da Sistem seçilir; varsayılan açık görünümdür.
- **Telefon ve tablet düzeni.** Dar ekranda Kaynaklar, Sohbet ve Araçlar ayrı sekmelerde açılır; Ayarlar ve ana sayfa da ekrana uyar.
- **Kelimeyle arama.** Sohbet, araçlar ve raporlar kaynaklarda artık hem anlamca hem kelimeyle arar; özel adlar, terimler ve sayılar kaçmaz. Gömme servisi kapalıyken kelime aramasıyla devam edilir.
- **Bağlam penceresi.** Modelin okuyabildiği uzunluk Ayarlar'dan yazılabilir ya da servisin yanıtından öğrenilir; sığmayan istek kısaltılıp yeniden gönderilir.
- **Modelleri listele** düğmesi, servisteki model adlarını Ayarlar'da gösterir.
- Hata veren ya da yanıtsız kalan sorularda **Yeniden dene** düğmesi.
- Yanıt yazılırken başka sohbete ya da sayfaya geçilebilir; yanıt arka planda sürer.
- Bir projede kaynak sınırı 30'dan 100'e çıktı.
- Unutulan yönetici parolası `./start.sh reset-password` komutuyla değiştirilir; giriş sayfasında "Parolamı unuttum" açıklaması vardır.

### Düzeltmeler
- Uzun sohbetlerde ve çok kaynaklı sorularda "istek çok uzun" hatasıyla yanıtsız kalınması giderildi.
- Hata veren ya da durdurulan yanıtın yazılmış kısmı ve kaynakları artık kaybolmaz; hatanın nedeni arayüz dilinde gösterilir.
- Girişte kullanıcı adının büyük-küçük harfi önemli değildir ("Admin" ile "admin" aynı hesaptır).
- Oturum süresi dolunca istekler hata vermek yerine oturumu kendiliğinden yeniler.
- Model yalnızca "düşünüp" yanıt yazmadığında soru bir kez daha sorulur; hizmet yoğunken (429) kısa süre beklenip yeniden denenir.
- Soru modele iki kez gönderilmez; bağlantı kesilince model çağrısı durdurulur.
- Yeni sohbet düğmesi boş sohbet biriktirmez, var olan boş sohbeti açar.
- Aynı içerikli dosya aynı projeye ikinci kez eklenmez; yarıda kalan yükleme iz bırakmaz.
- İşareti kaldırılan kaynaklar sayfa yenilenince yeniden işaretlenmez.
- Silinen kaynaklar arama sonuçlarında görünmez; yeniden adlandırılan kaynaklar güncel adıyla görünür.

### Hız ve sağlamlık
- Yerel vektör araması bütün kümeleri tarar (kesin sonuç) ve yeni eklenen parçalar hemen diske yazıldığı için belirgin biçimde hızlandı.
- `start.sh` arayüzün hazır derlemesini sunar, kod değişince kendiliğinden yeniden derler; derleme hata verirse önceki sürüm çalışmayı sürdürür. Servisler gerçekten yanıt verene kadar bekler, açılamayan servisin günlüğünü gösterir. Geliştirme için `FRONTEND_DEV=1`.
- Arayüz testleri eklendi (`npm test`) ve GitHub denetimine katıldı.

### Güvenlik
- Adında ters bölü işareti olan bir dosya artık proje klasörünün dışındaki bir dosyayı gösteremez; dosya adının yalnızca son bölümü alınır ve dışarı çıkan kayıtlı yollar reddedilir.
- Web'den gelen sıkıştırılmış yanıtlar küçük parçalar halinde açılır ve boyutu her parçada denetlenir; iç içe sıkıştırılmış yanıtlar reddedilir.
- Web aramasında ve derin araştırmada bulunan PDF'ler artık bellek ve süre sınırlı ayrı süreçte okunur.
- İşlenmesi durdurulan dosyanın ayrıştırma süreci hemen kapatılır; önceden süre sınırına kadar çalışmayı sürdürebiliyordu.
- Çok büyük notlarda arama artık uygulamayı bekletmez; eşleştirme ayrı iş parçacığında ve sınırlı sayıda yapılır.
- Arayüz başka bir sitenin çerçevesi içinde açılamaz (`frame-ancestors`, `X-Frame-Options`).
- Bilinen açığı olan arayüz paketleri (`axios`, `vue-i18n`) güncellendi; gömme ve ses servislerinde `setuptools` artık eski sürüme sabit değil.
- Yüklenen dosyaların, web kaynaklarının ve görsellerin yolları artık yükleme klasörünün dışına çıkamaz (`safe_join`); proje silinirken klasör yolu da aynı şekilde denetlenir.
- Derin araştırma raporlarındaki `[S1, S2]` kaynak işaretlerini çözen düzenli ifade, özel hazırlanmış metinlerde üstel sürede çalışabiliyordu; düzeltildi. Not başlığı ve markdown blok (başlık, liste, tablo) desenleri de geri izlemeye kapalı hale getirildi.
- Oluşturulan yönetici parolası hiçbir durumda günlüğe yazılmaz; parola dosyası yazılamazsa uygulama değişikliği kaydetmeden, açıklayıcı bir hatayla durur.
- Şifre değiştirildiğinde ya da yönetici sıfırladığında kullanıcının eski oturumları (erişim ve yenileme anahtarları) anında geçersiz olur. Bu sürüme geçince herkesin bir kez yeniden giriş yapması gerekir.
- Web kaynağı içe aktarma ve web araması artık yalnızca genel internetteki adresleri indirir; yerel ağ, sunucunun kendisi ve bulut meta veri adresleri (yönlendirmeler dahil) engellenir. Güvenilir tek kullanıcılı kurulumda `WEB_FETCH_ALLOW_PRIVATE=1` ile açılabilir.
- Dosya yüklemelerinde oturum ve boyut sınırı (`MAX_UPLOAD_MB`, varsayılan 500 MB) gövde okunmadan denetlenir; oturum açmamış biri sunucu diskini dolduramaz.
- Açıldığında aşırı büyüyen EPUB/DOCX dosyaları ("zip bombası") işlenmez (`ARCHIVE_MAX_UNCOMPRESSED_MB`, varsayılan 512 MB).
- PDF metni çıkarılmadan önce her sayfanın açılmış içerik boyutu (form nesnelerinin her çizimi dahil) sınırlı açma ile ölçülür; aşırı büyüyen sayfalar atlanır, çok sayfalı, toplamda aşırı büyüyen ya da çok fazla metin üreten PDF'ler işlenmez (`PDF_MAX_PAGES`, `PDF_MAX_PAGE_CONTENT_MB`, `PDF_MAX_CONTENT_MB`, `PDF_MAX_TEXT_MB`). Metin çıkarılırken görseller artık çözülmez; web aramasında ve derin araştırmada okunan PDF'ler de aynı ölçümden geçer.
- PDF, EPUB, DOCX, HTML ve TXT/Markdown ayrıştırma artık ayrı bir süreçte, bellek (`PARSER_MAX_MEMORY_MB`, varsayılan 2048 MB) ve süre (`PARSER_TIMEOUT_SECONDS`, varsayılan 1800 sn) sınırıyla çalışır; sınırı aşan süreç durdurulur, arka uç ve diğer kullanıcılar etkilenmez. PDF ölçümü dolaylı Filter başvurularını, `#xx` ad kaçışlarını ve `Do` öncesi yorumları da hesaba katar.
- İç içe `PageText` kapsayıcıları olan HTML dosyalarında metin bir kez okunur. Web sayfalarından metin çıkarılırken çerez/kenar çubuğu temizliği ve markdown dönüşümü tek geçişte, iç içe derinlikten bağımsız çalışır.
- OCR ile PDF işlenirken sayfa sayısı ve parçalara bölme ayrı, sınırlı süreçte yapılır; parçalar tek tek yazılıp OCR isteğinden hemen sonra silinir (önceden hepsi baştan diske yazılıyordu) ve `PDF_MAX_PAGES` sınırı OCR yolunda da uygulanır. Web sayfalarındaki çok sayıda yazar meta etiketi artık doğrusal sürede okunur.
- Çıkış yapmak artık sunucudaki oturumu da kapatır: o oturumun erişim, yenileme ve önizleme anahtarları hemen geçersiz olur. Yenileme anahtarı her kullanımda değişir; eskisi tekrar kullanılırsa (kopyalanmış anahtar) oturumun tamamı kapatılır. Bu sürüme geçince oturum açmış kullanıcılar bir kez yeniden giriş yapar.
- Aynı yenileme anahtarıyla aynı anda gelen istekler artık tek bir koşullu güncellemeyle karşılanır; yalnızca biri geçer, diğerleri oturumu kapatır. Yükleme koruması da kapatılmış oturumların anahtarlarını reddeder.
- Aynı adla ikinci kez yüklenen dosya ilkinin üzerine yazılmaz; diskte "ad (2).uzantı" olarak ayrı saklanır, listede verilen ad korunur.
- **Davranış değişikliği:** Arayüz artık varsayılan olarak yalnızca bu bilgisayarda açılır (şifresiz HTTP olduğu için). Ağdaki diğer cihazlardan kullanmak için `FRONTEND_HOST=0.0.0.0 ./start.sh restart` (Docker'da `FRONTEND_BIND=0.0.0.0`).
- Docker kurulumunda arka uç bağlantı noktası (8081) artık bilgisayara açılmaz; arayüz API'ye ve `/health`'e nginx üzerinden (8080) ulaşır. Böylece giriş deneme sınırı sahte `X-Forwarded-For` başlığıyla atlatılamaz. Çok etiketli web sayfaları bellek sınırlı ayrı süreçte ayrıştırılır; sesli özet metin temizliği doğrusal sürede çalışır.
- Aynı anda yapılan iki dışa aktarma artık birbirinin dipnotlarını ve kaynaklarını karıştıramaz (her dışa aktarma kendi örneğini kullanır). Web'den içe aktarılan PDF'ler indikçe diske yazılır; bir istek tüm PDF'leri bellekte tutmaz. Görsel modeline gönderilen görseller `VLM_MAX_IMAGE_MB` (varsayılan 20) ile sınırlı. Dosya işleme hatalarında kullanıcıya yalnızca hata türü ya da uygulamanın kendi açıklaması gösterilir; servis yanıtları ve iç adresler gösterilmez.
- Oturum kimliği taşımayan (bu sürümden önce verilmiş) anahtarlar artık hiç kabul edilmez. Word dışa aktarmada Arapça/Latin karışık metin bölmesi doğrusal sürede çalışır ve dışa aktarma ana olay döngüsünü bloklamaz.
- Proje içi aramanın bellek önbelleği sınırlı (`PROJECT_SEARCH_CACHE_MB`, varsayılan 128) ve silinen kaynakları unutuyor. Düşünce bloğundaki `[citation_N-citation_M]` aralıkları arayüzde de en fazla 200 kaynakla sınırlı.
- EPUB'da aynı dosyayı birçok manifest kaydıyla tekrarlayan kitaplar yüklenmeden reddedilir; iç içe tablolar metni her düzeyde yeniden kopyalamaz, blok taraması iç içe derinlikten bağımsız olarak doğrusal çalışır.
- Tek ve çok uzun bir paragraf içeren TXT/Markdown/HTML dosyalarının bölünmesi doğrusal süreye indirildi; kapanmamış `<table`/`<br` etiketleriyle dolu dosyalar artık yavaşlamaya yol açmaz.
- DOCX dışa aktarımında markdown görsel bağlantıları artık sunucudaki dosyaları belgeye gömemez.
- `[citation_0-citation_999999999]` gibi dev atıf aralıkları açılmaz; bellek tükenmesi önlendi.
- Docker Compose: Redis ve Milvus yalnızca `127.0.0.1` üzerinden yayınlanır (parolasız Redis üzerinden kod çalıştırma ve Milvus'a doğrudan erişim engellendi).
- Docker Compose'daki örnek `SECRET_KEY` değeri ve 32 karakterden kısa anahtarlar artık kullanılmaz; yerine kalıcı rastgele bir anahtar üretilir (bu değerle imzalanmış sahte oturumlar engellendi).
- Web sayfası indirirken denetlenen adres ile bağlanılan adres aynıdır; "DNS rebinding" ile yerel ağa erişim engellendi.
- Yükleme denetimi oturumun hâlâ geçerli olduğunu (şifre değişmemiş olmasını) da kontrol eder; yedek geri yükleme gövdesi yalnızca yöneticiden kabul edilir. Yükleme dışındaki istek gövdeleri en fazla 20 MB olabilir (`MAX_REQUEST_MB`). Docker'da nginx yüklemeleri diske biriktirmeden doğrudan iletir.
- Hatalı giriş denemeleri sınırlanır (kullanıcı adı ve adres başına 15 dakikada 10); şifre kontrolü artık diğer istekleri bekletmez.
- Görsel ve ses önizleme adreslerinde oturum anahtarı yerine yalnızca önizlemeleri açabilen, 12 saatlik bir anahtar kullanılır.
- Arayüzdeki HTML temizleyici DOMPurify ile değiştirildi ("mutation XSS" saldırılarına karşı).
- Web atıflarına ve kaynak bağlantılarına tıklandığında yalnızca http/https adresleri açılır; model yanıtına yerleştirilmiş `javascript:` bağlantıları çalışmaz.
- EPUB'ta aynı bölümün tekrar tekrar listelenmesiyle bellek tüketimi engellendi.
- `start.sh` API'yi yalnızca bu bilgisayarda dinletir (`BACKEND_HOST`); yerel gömme ve ses servisleri de varsayılan olarak `127.0.0.1` üzerinde çalışır ve istek boyutlarını sınırlar.
- Giriş deneme sınırı aynı anda gönderilen isteklerle aşılamaz; Docker'daki nginx istemcinin gönderdiği `X-Forwarded-For` başlığını yok sayar (sahte adreslerle sınır atlatılamaz).
- Model yanıtlarındaki görseller ve stiller başka sitelerden içerik yükleyemez (CSS kaçış karakterleriyle gizlenmiş adresler dahil); yönlendirilmiş bir yanıt kaynak metnini görsel adresiyle dışarı sızdıramaz.
- PDF'lerde aynı görsel çok sayıda sayfada kullanılsa da diske bir kez yazılır; belge başına görsel sayısı (1000) ve toplam boyut (500 MB) sınırlandı. Web atıf ipuçlarındaki simgeler ve bağlantı stilleri de başka sitelerden içerik yükleyemez.
- HTML belgelerinde aynı yerel görselin tekrar tekrar kopyalanması ve görsel sayısı/boyutu sınırlandı; düz metinde kapanmayan `<table>` etiketleri artık işlemeyi yavaşlatmaz.
- Yerel gömme ve ses servislerinden CORS kaldırıldı ve tarayıcıdan gelen istekler (Origin başlığı taşıyanlar) reddedilir; bir web sayfası bu servisleri kullanamaz. Gömme servisi yalnızca JSON kabul eder. Gömme servisi büyük istekleri okumadan reddeder ve aynı anda tek hesaplama yapar.
- Veri klasörü (`local-notebook-data`) yalnızca sahibinin erişebileceği izinlerle (700) tutulur; arka uç (Docker dahil) klasörü açılışta kapatır ve oluşturduğu dosyaları yalnızca sahibine açık yazar.
- Bir kullanıcı adı için, adresten bağımsız olarak 15 dakikada en fazla 30 hatalı giriş denemesi yapılabilir (sahte adreslerle sınır atlatılamaz).
- Docker Compose: Redis ve Milvus artık bilgisayarda hiçbir porttan yayınlanmaz, yalnızca yığının kendi kapsayıcıları erişebilir. Büyük görselleri olan PDF'lerde görsel, açılmadan önce piksel sayısına göre denetlenir (en fazla 40 milyon). Oturum başlığı ve görsel açıklama hataları sağlayıcının ham hata metnini göstermez. DOCX dışa aktarımında kapanmayan köşeli parantezler işlemeyi yavaşlatmaz.
- Model yanıtındaki yer tutucuların (`%%CITATION_n%%`) art arda açılmasıyla tarayıcı sekmesinin donması engellendi; HTML etiketi temizleme ve EPUB'ta aynı dosyayı gösteren çok sayıda kimlik artık işlemeyi yavaşlatmaz; aşırı uzun kullanıcı adlarıyla yapılan giriş denemeleri bellekte yer tutmaz.
- Çok sayıda paragraf içeren belgelerin parçalanması artık doğrusal sürede tamamlanır; DOCX dışa aktarımında aşırı büyük tablolar düz metin olarak yazılır.
- Ayarlardaki servis adresleri (kaydederken ve bağlantı testinde) yalnızca `http://` veya `https://` olabilir; içine kullanıcı adı/şifre yazılmış adresler reddedilir. Bağlantı testleri karşı sunucunun ham yanıtını artık göstermez, yalnızca durum kodunu ve servisin kendi hata mesajını gösterir.
- Sohbet ve bağlantı testi hataları kullanıcıya hatanın türüyle (zaman aşımı, bağlantı, API anahtarı, kota, bağlam penceresi…) bildirilir; ayrıntılar yalnızca sunucu günlüğünde kalır. Kimlik doğrulamasız `/health/redis` uç noktası hata metni döndürmez.

## [1.0.0] - 2026-11-19

Local Notebook'un ilk kararlı sürümü: bilgisayarınızda çalışan, yanıtlarını paragraf düzeyinde kaynağına bağlayan bir araştırma not defteri.

### Kaynaklar ve arama
- PDF, DOCX, DOC, TXT, MD, HTML, EPUB, görsel ve ses dosyalarından kaynak ekleme; panodan metin yapıştırma.
- PDF'lerde özgün görünüm ile ayrıştırılmış metin arasında geçiş; formüllerin (KaTeX) bütün olarak gösterilmesi.
- Çok dilli yerel gömme modeli **bge-m3** (uygulama tarafından otomatik başlatılır) veya OpenAI uyumlu bir gömme API'si.
- Büyük-küçük harf, aksan ve harekeden bağımsız arama ("maverdi" → "Mâverdî").
- Kaynak adları için "Yazar - Yıl - Eser" önerisi.
- Web ve akademik arama: hızlı arama (Tam metin / Açık erişim / Yalnızca özet etiketleriyle) ve atıflı derin araştırma raporları.

### Sohbet ve çıktılar
- Her iddianın kaynağındaki paragrafa götüren atıflarla sohbet; otomatik sohbet başlıkları.
- Öğrenme ve analiz araçları (çalışma rehberi, bilgi kartları, sınav, SSS, zihin haritası, zaman çizelgesi, brifing, podcast, karşılaştırmalı analiz ve özel araçlar), kapsamlı raporlar ve notlar.
- Sohbetleri ve raporları Word belgesi olarak dışa aktarma.

### Yönetim ve işletim
- Çok kullanıcılı kullanım ve yönetici için kullanıcı istatistikleri.
- **Ayarlar → Sistem durumu:** model kullanımı, tek tıkla yedek indirme ve geri yükleme, servislerin ve son hataların anlık durumu.
- Gömme modeli değişince vektörlerin metinler ve özetler korunarak otomatik yeniden oluşturulması.
- Güvenilirlik: geçici hatalarda yeniden deneme; gömme hatasında LLM özetlerinin tekrar üretilmemesi; SQLite WAL.
- Güvenli varsayılanlar: rastgele yönetici şifresi, kalıcı gizli anahtar, yerel ağla sınırlı CORS.
- Türkçe, İngilizce ve Çince arayüz.

### Geliştirme
- GitHub Actions'ta arka uç testleri ve arayüz derlemesi; CodeQL ve Dependabot.

Local Notebook, [chatboxai/local-notebook](https://github.com/chatboxai/local-notebook) temel alınarak geliştirilmiştir (Apache-2.0); bkz. [NOTICE](https://github.com/Mehmetbal2/local-notebook/blob/main/NOTICE).

[1.1.0]: https://github.com/Mehmetbal2/local-notebook/releases/tag/v1.1.0
[1.0.0]: https://github.com/Mehmetbal2/local-notebook/releases/tag/v1.0.0
