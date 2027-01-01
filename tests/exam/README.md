# Sınav setleri

Çıkarıcının **tanımadığı** düzenlerde uçtan uca doğru JSON üretip üretmediğini ölçer. Üç set vardır:

| Set | Belge | Kaynak |
|---|---|---|
| Türkçe | 40 fatura, 40 ayrı düzen: 20 metin katmanlı PDF, 9 tarama, 8 fotoğraf, 3 temiz görüntü | `build.py`; 31.12.2026'da donduruldu. Dosyalar proje dosyalarında, `sinav-setleri/turkce.tar.gz`; depoda cevapları ve özetleri durur |
| Türkçe 2 | 40 fatura, birinciden ayrı 6 iskelet, etiket, firma ve kalem sözcükleri; aynı kalite dağılımı. Başlığı üstte bilgi tablosu, ayrı birim sütunu, iki dilli etiket, vergi dairesiyle bitişik VKN | `build_second.py`; 01.01.2027'de, Sprint 3 düzeltmeleri başlamadan donduruldu. `sinav-setleri/turkce-2.tar.gz`, cevaplar `cevaplar-2.json` |
| Yabancı | 167 İngilizce fatura: dijital, tarama, fotoğraf, çok sayfalı, el yazısı | InvoiceParser Pro, [Invoice Extraction Benchmark v1](https://huggingface.co/datasets/drew-ipp/invoice-extraction-benchmark), CC BY 4.0. Depoya konmaz, sabit sürümü indirilir |

Public CI'a aktarım kuralı PDF taşımaz; bu yüzden belgeler depoya konmaz. `sinav-setleri/turkce.tar.gz` ve `turkce-2.tar.gz` `exam/` altında açılınca belgeyle çalışan testler de çalışır, yoksa atlanır. Arşiv kullanılır, çünkü proje dosyaları klasörü tek tek konan görsellere üst veri ekler ve özetleri bozar.

## Kurallar
1. Türkçe ve Yabancı set çıkarıcı yazılmadan, Türkçe 2 doğruluk düzeltmeleri yapılmadan önce donduruldu. Özetler `cevaplar.json`, `cevaplar-2.json` ve `documents.py` içindedir; değişen dosya okunmaz.
2. Kapalı bir set hiçbir okuyucuya veya çıkarıcıya verilmez ve yalnızca bir kez ölçülür. Düzeltmeler `tests/samples` ve açılmış setlerle yapılır.
3. Açıldıktan sonra sonuca bakılarak kural, istem veya eşik değiştirilirse set artık sınav seti değildir; yeni set gerekir.
4. Çıkarıcı kodu, istemi ve testleri bu klasördeki etiketlerden alıntı yapmaz.

**Durum:** Kapalı set kalmadı. Türkçe ve Yabancı S2-5'te (docs/11), Türkçe 2 S3-4'te (docs/12) 01.01.2027'de açıldı. Üçü de artık yalnızca geliştirme setidir; sonuçları başarı ölçüsü olarak gösterilmez.

## Ölçüt
- **Tam doğru belge:** Bütün alanlar ve bütün kalemler doğru, fazla kalem yok, belgede olmayan değer boş. Tek harf hatası belgeyi düşürür.
- **Alanları tam doğru belge:** Aynısı, kalemler hariç.
- Yanlış dolu ve uydurma değerler ayrıca sayılır.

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
Türkçe setleri bu projeyi yazan taraf üretti; Türkçe 2, birinci setin hataları bilinirken hazırlandı. Etiketler ve düzenler rastgele birleşse de gerçek belgelerin çeşitliliğini taşımaz. Yabancı set bağımsızdır, ama o da sentetiktir ve hazırlayanı bir fatura okuma ürünü satar.
