# Sınav setleri

Çıkarıcının **tanımadığı** düzenlerde uçtan uca doğru JSON üretip üretmediğini ölçer. Altı set vardır:

| Set | Belge | Kaynak |
|---|---|---|
| Türkçe | 40 fatura, 40 ayrı düzen: 20 metin katmanlı PDF, 9 tarama, 8 fotoğraf, 3 temiz görüntü | `build.py`; 31.12.2026'da donduruldu. Dosyalar proje dosyalarında, `sinav-setleri/turkce.tar.gz`; depoda cevapları ve özetleri durur |
| Türkçe 2 | 40 fatura, birinciden ayrı 6 iskelet, etiket, firma ve kalem sözcükleri; aynı kalite dağılımı. Başlığı üstte bilgi tablosu, ayrı birim sütunu, iki dilli etiket, vergi dairesiyle bitişik VKN | `build_second.py`; 01.01.2027'de, Sprint 3 düzeltmeleri başlamadan donduruldu. `sinav-setleri/turkce-2.tar.gz`, cevaplar `cevaplar-2.json` |
| Türkçe 3 | 40 fatura: internette açık duran 34 gerçek e-Fatura/e-Arşiv tasarımı (Gelir İdaresi'ninki ve entegratörlerinkiler), uydurma verilerle; aynı kalite dağılımı | `build_third.py`, `ubl.py`; 01.01.2027'de donduruldu. Tasarımların adresleri `tasarimlar.json`, kopyaları `sinav-setleri/turkce-3-tasarimlar.tar.gz`; belgeler `turkce-3.tar.gz`, cevaplar `cevaplar-3.json` |
| Türkçe 4 | 40 fatura: 8 yeni iskelet, yeni etiket, firma ve kalem sözcükleri; açıklamalar uzun, sütunları dar, hücre hizası ve boşluğu değişken; aynı kalite dağılımı | `build_fourth.py`; 01.01.2027'de, S5-1 ve S5-2 bittikten sonra, sonuç görülmeden donduruldu. Açık duran yeni gerçek tasarım bulunamadığı için düzenleri bu projenin yazarı çizdi. `sinav-setleri/turkce-4.tar.gz`, cevaplar `cevaplar-4.json` |
| Türkçe 5 | 40 fatura: 8 yeni iskelet, yeni etiket, firma ve kalem sözcükleri; hücre hizası, boşluğu ve sütun genişliği dördüncü setle aynı dağılımda; aynı kalite dağılımı | `build_fifth.py`; 02.01.2027'de, S5-7..S5-9 bittikten sonra, sonuç görülmeden donduruldu. Düzenleri bu projenin yazarı çizdi. `sinav-setleri/turkce-5.tar.gz`, cevaplar `cevaplar-5.json` |
| Yabancı | 167 İngilizce fatura: dijital, tarama, fotoğraf, çok sayfalı, el yazısı | InvoiceParser Pro, [Invoice Extraction Benchmark v1](https://huggingface.co/datasets/drew-ipp/invoice-extraction-benchmark), CC BY 4.0. Depoya konmaz, sabit sürümü indirilir |

Public CI'a aktarım kuralı PDF taşımaz; bu yüzden belgeler depoya konmaz. `sinav-setleri/` içindeki `turkce.tar.gz`, `turkce-2.tar.gz`, `turkce-3.tar.gz`, `turkce-4.tar.gz` ve `turkce-5.tar.gz` `exam/` altında açılınca belgeyle çalışan testler de çalışır, yoksa atlanır. Arşiv kullanılır, çünkü proje dosyaları klasörü tek tek konan görsellere üst veri ekler ve özetleri bozar.

## Kurallar
1. Türkçe ve Yabancı set çıkarıcı yazılmadan, Türkçe 2 doğruluk düzeltmeleri yapılmadan, Türkçe 3 ise son hâliyle ürün ölçülmeden önce donduruldu. Özetler `cevaplar.json`, `cevaplar-2.json`, `cevaplar-3.json`, `cevaplar-4.json`, `cevaplar-5.json` ve `documents.py` içindedir; değişen dosya okunmaz.
2. Kapalı bir set hiçbir okuyucuya veya çıkarıcıya verilmez ve yalnızca bir kez ölçülür. Düzeltmeler `tests/samples` ve açılmış setlerle yapılır.
3. Açıldıktan sonra sonuca bakılarak kural, istem veya eşik değiştirilirse set artık sınav seti değildir; yeni set gerekir.
4. Çıkarıcı kodu, istemi ve testleri bu klasördeki etiketlerden alıntı yapmaz.

**Durum:** Kapalı set kalmadı. Türkçe ve Yabancı S2-5'te (docs/11), Türkçe 2 S3-4'te (docs/12), Türkçe 3 S4-11'de (docs/16), Türkçe 4 S5-3'te (docs/17) 01.01.2027'de, Türkçe 5 S5-10'da (docs/18) 02.01.2027'de açıldı. Bunlar artık yalnızca geliştirme setidir; sonuçları başarı ölçüsü olarak gösterilmez.

**Türkçe 4'te puanlanmayan iki belge:** `12-blok-sade.jpg` ve `18-cift-uc-oran.jpg` iki sayfaya taşmış, fotoğrafları yalnızca ilk sayfadan üretilmiş. Hata ölçüm sırasında görüldü; set değiştirilmedi, `documents.py` içindeki `FAULTY` bu ikisini ölçüm dışı bırakır.

## Ölçüt
- **Tam doğru belge:** Bütün alanlar ve bütün kalemler doğru, fazla kalem yok, belgede olmayan değer boş. Tek harf hatası belgeyi düşürür.
- **Alanları tam doğru belge:** Aynısı, kalemler hariç.
- Yanlış dolu ve uydurma değerler ayrıca sayılır.
- Uyarısız hata: Değeri hatalı veya eksik olduğu hâlde ürünün doğrulama kurallarından hiçbir uyarı almayan belge. Otomatik onayın önündeki asıl engel budur.

## Türkçe 3'ün kuralları (sonuç görülmeden)
- Tasarımın basmadığı değer cevapta boştur. Birden çok KDV oranı olan faturada tasarım toplam KDV'yi basmıyorsa `tax_total` boştur; ürün oranları toplayıp yazarsa uydurma sayılır, çünkü ürünün ilkesi belgede basılı değeri vermektir.
- Dövizli faturada beklenen değer faturanın kendi para birimindedir; yanında basılan TL karşılığı değildir.
- Logo, imza, mühür, betik, gerçek firma ve banka bilgisi çıkarıldı. Karekod, yerini ayıran tasarımlara uydurma içerikle kondu.
- Gerçek bir firmanın bilgisi tasarımın içine gömülü olanlar ve bozuk basılanlar sete alınmadı; ürünün sonucuna bakılarak seçim yapılmadı.
- Alıcının vergi numarası, üründe olduğu gibi kiracının kendi numarası olarak doğrulama kurallarına verilir.

## Çalıştırma
```
make exam-engines
uv run python -m tests.exam.run answer --set turkce --ocr-models modeller/models
uv run python -m tests.exam.run report --sets turkce
```
Yabancı set public CI'daki `Sprint exam` iş akışında parçalara bölünür (`--shard i/n`). Ürünün okuyucusu, çıkarıcısı ve model imajı kullanılır; ayarları aynıdır.

## Kapsam kararı (sonuç görülmeden)
Yabancı setteki 181 belgeden 14'ü ölçülmez: 10 alacak dekontu, 2 hesap özeti, 2 çoklu fatura dosyası; ürün şeması bunları kapsamıyor. El yazısı (8 belge) ayrı satırda raporlanır. Bu sette vergi numarası, tevkifat, ödenecek tutar, miktar ve birim fiyat cevabı yoktur.

## Sınırı
Türkçe setleri bu projeyi yazan taraf üretti; Türkçe 2, birinci setin hataları bilinirken hazırlandı. Etiketler ve düzenler rastgele birleşse de gerçek belgelerin çeşitliliğini taşımaz. Türkçe 3'ün düzenleri bağımsızdır ve gerçekte kullanılır; içeriği, taraması ve fotoğrafı yine üretilmiştir, kâğıt matbu faturayı ve tasarım sıklığını temsil etmez. Yabancı set bağımsızdır, ama o da sentetiktir ve hazırlayanı bir fatura okuma ürünü satar.
