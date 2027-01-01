# Sınav setleri

Çıkarıcının **tanımadığı** düzenlerde uçtan uca doğru JSON üretip üretmediğini ölçer. İki set vardır:

| Set | Belge | Kaynak |
|---|---|---|
| Türkçe | 40 fatura, 40 ayrı düzen: 20 metin katmanlı PDF, 9 tarama, 8 fotoğraf, 3 temiz görüntü | `build.py`; 31.12.2026'da donduruldu. Dosyalar proje dosyalarında, `sinav-setleri/turkce`; depoda cevapları ve özetleri durur |
| Yabancı | 167 İngilizce fatura: dijital, tarama, fotoğraf, çok sayfalı, el yazısı | InvoiceParser Pro, [Invoice Extraction Benchmark v1](https://huggingface.co/datasets/drew-ipp/invoice-extraction-benchmark), CC BY 4.0. Depoya konmaz, sabit sürümü indirilir |

Public CI'a aktarım kuralı PDF taşımaz; bu yüzden belgeler depoya konmaz. `sinav-setleri/turkce` klasörü `exam/turkce` olarak kopyalanınca belgeyle çalışan testler de çalışır, yoksa atlanır.

## Kurallar
1. Setler çıkarıcı yazılmadan önce donduruldu. Özetler `cevaplar.json` ve `documents.py` içindedir; değişen dosya okunmaz.
2. **S2-5'e kadar hiçbir çıkarıcı bu setlerde çalıştırılmaz.** Yöntem ve ayar seçimi yalnızca `tests/samples` setiyle yapılır.
3. Açıldıktan sonra sonuca bakılarak kural, istem veya eşik değiştirilirse set artık sınav seti değildir; yeni set gerekir.
4. Çıkarıcı kodu, istemi ve testleri bu klasördeki etiketlerden alıntı yapmaz.

**Durum:** İki set 01.01.2027'de S2-5'te açıldı (docs/11). Bundan sonra yalnızca geliştirme seti olarak kullanılabilir.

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
Türkçe seti de bu projeyi yazan taraf üretti; etiketler ve düzenler rastgele birleşse de gerçek belgelerin çeşitliliğini taşımaz. Yabancı set bağımsızdır, ama o da sentetiktir ve hazırlayanı bir fatura okuma ürünü satar.
