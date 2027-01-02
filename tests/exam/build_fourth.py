"""Dördüncü Türkçe sınav seti: yeni iskeletler ve açıklaması hücreye sığmayan kalem tabloları.

    uv run python -m tests.exam.build_fourth <klasör>

Hücre okuma (S5-1, S5-2) bittikten sonra, sonuç görülmeden üretildi ve donduruldu (README.md).
Üçüncü setten farklı olarak tasarımlar gerçek değildir: açık duran yeni gerçek tasarım bulunamadı.
"""

from __future__ import annotations

import sys
from html import escape
from pathlib import Path

from tests.samples.invoices import Scenario

from .build import build
from .build_second import Second
from .documents import FOURTH_ANSWERS

LABELS: dict[str, tuple[str, ...]] = {
    "title": (
        "e-FATURA",
        "Satış Faturası",
        "FATURA ÖRNEĞİDİR",
        "PERAKENDE SATIŞ FATURASI",
        "FATURA",
    ),
    "number": ("Fatura Nosu", "Belge Sıra No", "Fatura #", "Seri No", "Doküman No"),
    "date": ("Tanzim", "Fatura Düzenleme Tarihi", "Tarih / Date", "Belge Düz. Tarihi"),
    "tax_id": ("VKN / TCKN", "Vergi Sicil No", "Vergi N.", "V. No", "Vergi Kimlik Numarası"),
    "currency": ("PB", "Para Cinsi", "Belge Dövizi", "Kur Türü"),
    "gross": ("Liste Toplamı", "İskonto Öncesi", "Brüt Tutar"),
    "discount": ("Ticari İskonto", "Toplam İndirimler", "İsk."),
    "subtotal": ("Vergiler Hariç", "KDV Öncesi Toplam", "Mal Bedeli", "Matrah Toplamı", "Net"),
    "tax_total": ("Vergiler", "KDV Yekûnu", "Hesap. KDV", "Toplam K.D.V.", "KDV Tutar"),
    "total": ("K.D.V. Dahil", "Brüt Fatura Tutarı", "Vergilerle Toplam", "Genel Yekûn"),
    "withholding": ("Kesilen KDV", "KDV Tevkifat Tutarı", "Sorumlu Sıfatıyla KDV"),
    "payable": ("Ödenmesi Gereken", "Fatura Bedeli", "Cari Hesaba Borç", "Ödenecek"),
    "description": ("Ürün Açıklaması", "Stok Adı", "İşin Tanımı", "Malzeme/Hizmet", "Kalem Adı"),
    "quantity": ("Mik", "Adet/Mik.", "Miktarı", "Mktr"),
    "unit": ("Br", "Cins", "Birimi", "Ö.Br."),
    "unit_price": ("B.Fiyat", "Birim Bedel", "Fiyat (KDV Hariç)", "Br.Fiy."),
    "line_total": ("Toplam Tutar", "Kalem Tutarı", "Net Bedel", "Tutar (KDV'siz)"),
    "rate": ("KDV(%)", "K.D.V.", "Oran"),
    "line_discount": ("İsk. Tut.", "İndirim Tutarı", "Isk."),
    "index": ("S.N.", "Sıra No", "*"),
    "code": ("Stok No", "Ürün Ref.", "Parça No"),
}


class Fourth(Second):
    seed = 20270104
    vocabulary = LABELS
    skeletons: tuple[str, ...] = (
        "defter",
        "serit",
        "cift",
        "ustbilgi",
        "blok",
        "sade",
        "arma",
        "dar",
    )
    suppliers: tuple[str, ...] = (
        "Söylence Pompa ve Vana Sanayi Ticaret Limited Şirketi",
        "MASA BAŞI KURGU YAYINCILIK A.Ş.",
        "Varmış Yokmuş Süt Ürünleri Ltd. Şti.",
        "İkinci Perde Sahne Işık Ses Sistemleri A.Ş.",
        "Öteki Dünya Peyzaj ve Çevre Düzenleme",
        "GÜYA TEKNİK HIRDAVAT SAN. VE TİC. A.Ş.",
        "Sözde Kargo ve Kurye Hizmetleri A.Ş.",
        "Zannederim Yazılım Danışmanlık Ltd. Şti.",
        "Çarşamba Pazarı Düş Oyuncakları A.Ş.",
        "Mışıl Mışıl Yatak ve Ev Tekstili A.Ş.",
    )
    buyers = (
        "Karşı Taraf Market İşletmeciliği A.Ş.",
        "Öbür Uç Madencilik San. ve Tic. Ltd. Şti.",
        "DENEK HOLDİNG ANONİM ŞİRKETİ",
    )
    items = (
        'Paslanmaz çelik küresel vana, tam geçişli, kelebek kollu 1" PN40',
        "Nakliye",
        "Çift kişilik ortopedik yatak 160x200 cm (visko ped dahil)",
        "LED PAR SPOT 54x3W RGBW - DMX KONTROLLÜ",
        "Danışmanlık hizmeti: süreç analizi ve raporlama, Haziran dönemi",
        "Tam yağlı beyaz peynir, teneke 17 kg",
        "Kurye gönderisi",
        "SOMUN M12 GALVANİZ",
        "Ahşap yapboz seti 3+ yaş, 48 parça, kutulu",
        "Otomatik sulama sistemi montajı ve devreye alma işçiliği",
        "Çim tohumu karışımı 10 kg",
        "Kitap baskısı, 240 sayfa, 1. hamur, karton kapak, iplik dikiş",
        "Hdmi kablo 10 m",
        "ELEKTRİKLİ VİDALAMA 18V (ÇİFT AKÜLÜ, ÇANTALI)",
        "Nevresim takımı",
        "Sahne kurulum - söküm",
        "Yıllık bakım sözleşmesi bedeli 01.06.2026 - 31.05.2027",
        "Filtre kartuşu 20 mikron",
    )
    page_rows = (5, 7)
    units = ("", " Adet", "Ad", " kg", "Saat", " Paket", " mt")

    def __init__(self, number: int, scenario: Scenario) -> None:
        super().__init__(number, scenario)
        rng = self.rng
        # Hücre hizası, boşluğu ve sütun genişliği: açıklama çoğu belgede birkaç satıra bölünür.
        self.align = rng.choice(("top", "middle", "middle", "bottom"))
        self.padding = rng.choice((0, 1, 3, 6))
        self.width = rng.choice((16, 20, 26, 34))
        self.text_side = rng.choice(("left",) * 8 + ("center", "right"))

    def top(self, title: str, supplier: str, buyer: str, meta: str) -> str:
        return {
            "defter": f'<div class="two">{title}{meta}</div>{supplier}{buyer}',
            "serit": f'<div class="two">{supplier}{buyer}</div><div class="band">{title}</div>'
            f"{meta}",
            "cift": f'<div class="two"><div>{supplier}{buyer}</div><div>{title}{meta}</div></div>',
            "ustbilgi": f'{meta}{title}<div class="two">{buyer}{supplier}</div>',
            "blok": f'<div class="three">{meta}{supplier}{buyer}</div>{title}',
            "sade": f"{title}{supplier}{meta}{buyer}",
            "arma": f'<div class="center">{title}</div><div class="three">{buyer}{meta}{supplier}'
            "</div>",
            "dar": f'<div class="right">{supplier}</div><div class="two">{buyer}{meta}</div>'
            f"{title}",
        }[self.skeleton]

    def buyer(self) -> str:
        rng = self.rng
        heading = rng.choice(
            ("Cari Hesap", "Sayın Müşterimiz", "ALICI ÜNVANI", "Teslim Alan", "To")
        )
        return (
            f'<section class="buyer"><div class="k">{heading}</div>'
            f"<div>{escape(self.invoice.buyer_name)}</div>"
            f"<div>Hayalet Cad. {rng.randint(1, 199)}/A Samsun</div>"
            f"<div>{self.labels['tax_id']}: {self.invoice.buyer_tax_id}</div></section>"
        )

    def css(self) -> str:
        return (
            super().css()
            + f"""
.items td{{vertical-align:{self.align};padding-top:{self.padding}px;
padding-bottom:{self.padding}px}}
.items .description{{width:{self.width}%;text-align:{self.text_side}}}"""
        )


if __name__ == "__main__":
    build(Path(sys.argv[1]), Fourth, FOURTH_ANSWERS)
