# Belge türü setleri

Ürün, fatura olmayan belgeyi faturadan ayırabiliyor mu? Ayrıca fatura olan belgeyi yanlışlıkla reddediyor mu?

| Set | Belge | Rolü |
|---|---|---|
| `tur` | 39 belge: irsaliye, sipariş, teklif, proforma, ekstre, makbuz, dekont, sözleşme, mutabakat, yazı; 3'ü İngilizce tür | Geliştirme |
| `turkce` … `turkce-5` | 198 fatura (`tests/exam`, açılmış setler) | Geliştirme |
| `tur-sinav` | 42 fatura olmayan belge (14 tür; yedisi geliştirmede yok, başlıkların tümü yeni) ve alışılmadık başlıklı 20 fatura | Yöntem dondurulduktan sonra 01.01.2027'de bir kez ölçüldü (docs/13); artık açık |
| `yabanci` | 167 İngilizce fatura, 10 alacak dekontu, 2 hesap özeti; kaynağı ve lisansı `tests/exam/README.md` | Aynı gün bir kez ölçüldü; artık açık. Faturaları çıkarım için daha önce açılmıştı, tür için ilk ölçümdü |
| `tur-sinav-2` | 40 fatura olmayan belge (20 tür, başlıkların tümü yeni) ve 54 fatura: 40'ı yeni başlıklı, 14'ü gerçek e-Fatura tasarımı. On fotoğraf yan çevrili | S5-16'nın ilk kuralları dondurulduktan sonra üretildi, 02.01.2027'de bir kez ölçüldü (docs/21); kurallar sonuca göre değişti, artık açık |
| `tur-sinav-3` | Aynı yapıda, yeni başlık, cümle, firma ve etiketlerle 94 belge | S5-16'nın son kuralı dondurulduktan sonra, sonuç görülmeden üretildi; aynı gün bir kez ölçüldü (docs/21) |

Belgelerin çoğunda "fatura" sözcüğü bilerek geçer. Kalite: metin katmanlı PDF, tarama, fotoğraf, temiz görüntü.

## Kurallar
1. `tur` ve `tur-sinav` 01.01.2027'de, yöntem yazılmadan donduruldu. Dosyalar proje dosyalarında, `sinav-setleri/tur.tar.gz` ve `tur-sinav.tar.gz`; `exam/` altında açılır. Depoda cevaplar ve özetler durur.
2. Kapalı set kalmadı. Sonuca bakılarak kural değişirse yeni set gerekir.
3. Proforma, alacak dekontu ve serbest meslek makbuzu fatura sayılmaz; iade faturası ve irsaliyeli fatura faturadır. Bu karar ölçümden önce verildi.

## Ölçüt
"Fatura reddedildi" en pahalı hatadır: belgeden alan çıkarılmaz. "Başka belge fatura sanıldı" kişinin önüne anlamsız alanlar getirir. Kararsız belge fatura gibi işlenir ve kişi türü denetler (TEC-30); doğru sayılmaz.

## Çalıştırma
```
make exam-engines
uv run python -m tests.document_types.run answer --sets tur turkce turkce-2 --ocr-models modeller/models
uv run python -m tests.document_types.run report --sets tur turkce turkce-2
```

## Sınırı
Belgeler sentetiktir; `tur` ve `tur-sinav` setlerini yöntemi yazan taraf üretti. Gerçek belge doğruluğunu göstermez.
