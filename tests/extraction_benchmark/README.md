# Yerel çıkarım karşılaştırması

Aynı belgeler, aynı okunmuş metin ve aynı puanlama ile yöntemleri ölçer. Ürün kodunu (`docflow_worker.layers.extraction`) kullanır; yalnızca aday modellerin soruları ve modelsiz aday buradadır.

| Yöntem | Ne yapar |
|---|---|
| `etiket-sozlugu` | Bilinen etiketleri arar (Sprint 1'in kuralları) |
| `duzen-aritmetik` | Etiket okumaz; konum ve miktar × fiyat = tutar eşitliği |
| `<model>-metin` | Sayfa düzenini koruyan metni modele verir, yanıtı belgeye bağlar |
| `<model>-goruntu` | Sayfa görüntüsünü modele verir, yanıtı belgeye bağlar |
| `<model>-hibrit` | `metin` + uzun tabloyu konumla tamamlama + aritmetik denetim |

Modellerin hepsi Apache 2.0:

| Dosya | Kaynak (Hugging Face) | Sürüm |
|---|---|---|
| `NuExtract3-Q4_K_M.gguf`, `mmproj-NuExtract3-BF16.gguf` (yerelde `mmproj-NuExtract3-Q4_K_M.gguf` adıyla) | numind/NuExtract3-GGUF | `28a1aae6` |
| `Qwen3.5-4B-Q4_K_M.gguf` | unsloth/Qwen3.5-4B-GGUF | `e87f1764` |
| `Qwen3.5-2B-Q4_K_M.gguf` | unsloth/Qwen3.5-2B-GGUF | `f6d5376b` |

Çalıştırıcı, `llama-cpp-python` 0.3.38 kaynağındaki llama.cpp'den derlenen `llama-server`'dır; yolu `LLAMA_SERVER` ile verilir.

```bash
uv run python -m tests.ocr_benchmark.run --engines urun-200dpi --output ocr-sonuc
uv run python -m tests.extraction_benchmark.run --text ocr-sonuc/urun-200dpi.text.json --models modeller --set tuning --details
```

## Kurallar
- Yöntem, istem ve eşik yalnızca `--set tuning` sonucuna bakılarak seçilir. `--set blind` seçimden sonra, bütün yöntemler için bir kez çalıştırılır; hatalarına bakılarak bir şey değiştirilmez.
- Sınav setleri (`tests/exam`) burada kullanılmaz.
- CI'da çalışmaz; modeller büyüktür ve süre makineye bağlıdır.
