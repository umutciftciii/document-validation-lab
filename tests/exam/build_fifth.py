"""Beşinci Türkçe sınav seti: yeni iskeletler, etiketler, firmalar ve kalemler.

    uv run python -m tests.exam.build_fifth <klasör>

Taraf, unvan ve kalem düzeltmeleri (S5-7..S5-9) bittikten sonra, sonuç görülmeden üretildi ve
donduruldu (README.md). Hücre hizası, boşluğu ve sütun genişliğinin dağılımı dördüncü setle aynıdır.
"""

from __future__ import annotations

import sys
from html import escape
from pathlib import Path

from .build import build
from .build_fourth import Fourth
from .build_second import OFFICES
from .documents import FIFTH_ANSWERS

LABELS: dict[str, tuple[str, ...]] = {
    "title": ("Fatura", "e-Arşiv Fatura", "SATIŞ BELGESİ", "HİZMET FATURASI", "Proforma Değildir"),
    "number": ("No", "Fatura Kodu", "Evrak No", "Belge No / Document No", "Fatura Numarası"),
    "date": ("Evrak Tarihi", "Düzenlenme Tarihi", "Tarih", "Kesildiği Gün", "Issue Date"),
    "tax_id": ("Vergi Hesap No", "VKN", "V.D. Sicil", "Mükellef No", "Vergi/TC No"),
    "currency": ("Birim Para", "Döviz Cinsi", "Para Birimi", "Kur"),
    "gross": ("Kalemler Toplamı", "Toplam Bedel", "Ham Tutar"),
    "discount": ("İndirim", "Düşülen İskonto", "Kampanya İndirimi"),
    "subtotal": ("KDV Matrahı", "Ara Toplam", "Vergi Öncesi", "Net Tutar", "Hizmet Bedeli"),
    "tax_total": ("Eklenen KDV", "Hesaplanan Katma Değer Vergisi", "KDV Toplamı", "Vergi Tutarı"),
    "total": ("Genel Toplam", "Vergi Dahil Tutar", "Toplam Fatura Bedeli", "Yekûn"),
    "withholding": ("Alıcı Sorumluluğundaki KDV", "Tevkifat", "Tevkif Edilen Vergi"),
    "payable": ("Tahsil Edilecek", "Ödenecek Net", "Son Tutar", "Borcunuz"),
    "description": ("Açıklama", "Ürün Adı ve Özellikleri", "Yapılan İş", "Cinsi", "Hizmetin Adı"),
    "quantity": ("Adet", "Mikt.", "Sayısı", "Miktar"),
    "unit": ("Ölçü Br.", "Birim", "Tür", "B."),
    "unit_price": ("Birim Fiyatı", "Tek Fiyat", "Fiyat", "B. Tutar"),
    "line_total": ("Tutarı", "Satır Toplamı", "Mal Hizmet Tutarı", "Toplam"),
    "rate": ("KDV", "Vergi Oranı", "KDV Or."),
    "line_discount": ("İskonto", "Düşülen", "Kampanya"),
    "index": ("#", "Sıra", "Kl."),
    "code": ("Kod", "Ürün Kodu", "Model"),
}


class Fifth(Fourth):
    seed = 20270105
    vocabulary = LABELS
    skeletons: tuple[str, ...] = (
        "pano",
        "cerceve",
        "merdiven",
        "imza",
        "yatay",
        "ortaad",
        "ciftband",
        "sutunlu",
    )
    suppliers: tuple[str, ...] = (
        "Kaf Dağı Madeni Yağlar Üretim ve Pazarlama Ltd. Şti.",
        "RÜZGÂR GÜLÜ ENERJİ SİSTEMLERİ A.Ş.",
        "Ayna Ayna Kuaför Malzemeleri Tic. Ltd. Şti.",
        "Nermin Hayalî Mimarlık Ofisi",
        "Saman Yolu Turizm Seyahat Acentası A.Ş.",
        "Bir Varmış Oto Kiralama Hizmetleri Anonim Şirketi",
        "Pamuk İpliği Konfeksiyon Sanayi A.Ş.",
        "ÜÇÜNCÜ GÖZ GÜVENLİK TEKNOLOJİLERİ LTD. ŞTİ.",
        "Tek Boynuz Veteriner Kliniği ve Pet Ürünleri",
        "Görünmez Kaza Sigorta Aracılık Hizmetleri Ltd. Şti.",
    )
    buyers = (
        "Mış Gibi Perakende Ticaret A.Ş.",
        "Falanca İnşaat Taahhüt San. ve Tic. Ltd. Şti.",
        "FİLANCA TARIM ÜRÜNLERİ ANONİM ŞİRKETİ",
    )
    items = (
        "Sentetik motor yağı 10W40, 20 litrelik bidon",
        "Mimari proje çizimi ve ruhsat takip hizmeti",
        "Kiralık araç, dizel, otomatik - 7 gün",
        "IP KAMERA 4 MP GECE GÖRÜŞLÜ (METAL KASA)",
        "Saç boyası 60 ml, açık kumral",
        "Kedi maması, kısırlaştırılmış, 15 kg çuval",
        "Gidiş dönüş uçak bileti, İzmir - Trabzon",
        "Fason dikim",
        "Güneş paneli bağlantı seti (4'lü) alüminyum",
        "İşyeri yangın ve hırsızlık poliçesi, yıllık",
        "Alarm santrali 16 bölge, GSM modüllü",
        "Montaj",
        "Pamuklu tişört, baskılı, karışık beden",
        "Aşı uygulaması ve muayene",
        "RÜZGÂR TÜRBİNİ KANAT BAKIMI",
        "3+1 daire iç mekân görselleştirme, 8 kare",
        "Dijital kayıt cihazı 8 kanal 2 TB disk dahil",
        "Otel konaklaması, 2 gece, oda kahvaltı",
    )
    units = ("", " Adet", " Lt", " Gün", "Set", " Kg", "Kutu")

    def top(self, title: str, supplier: str, buyer: str, meta: str) -> str:
        return {
            "pano": f'<div class="three">{buyer}{supplier}{meta}</div>{title}',
            "cerceve": f'<div class="box">{title}{supplier}</div><div class="two">{meta}{buyer}'
            "</div>",
            "merdiven": f'{buyer}<div class="shift">{supplier}</div>{title}{meta}',
            "imza": f'<div class="two">{title}{buyer}</div>{meta}{supplier}',
            "yatay": f'{title}{meta}<div class="two">{supplier}{buyer}</div>',
            "ortaad": f'<div class="center">{supplier}</div>{title}{buyer}{meta}',
            "ciftband": f'<div class="band">{title}</div>{meta}<div class="two">{supplier}{buyer}'
            "</div>",
            "sutunlu": f'<div class="two"><div>{title}{buyer}</div><div>{supplier}{meta}</div>'
            "</div>",
        }[self.skeleton]

    def buyer(self) -> str:
        rng = self.rng
        heading = rng.choice(("Kesilen", "Firma", "Müşteri Unvanı", "SAYIN", "Customer", "Adres"))
        office = rng.choice(("", f"{rng.choice(OFFICES)} V.D. "))
        return (
            f'<section class="buyer"><div class="k">{heading}</div>'
            f"<div>{escape(self.invoice.buyer_name)}</div>"
            f"<div>Masal Bulvarı {rng.randint(1, 199)}. Blok Kat {rng.randint(1, 9)} Adana</div>"
            f"<div>{self.labels['tax_id']}: {office}{self.invoice.buyer_tax_id}</div></section>"
        )

    def css(self) -> str:
        return (
            super().css()
            + """
.box{border:1px solid #444;padding:6px 10px}.shift{margin-left:38%}
.yatay .meta{display:flex;flex-wrap:wrap;gap:4px 20px}
.ciftband .meta{border-top:2px solid #234;border-bottom:2px solid #234}"""
        )


if __name__ == "__main__":
    build(Path(sys.argv[1]), Fifth, FIFTH_ANSWERS)
