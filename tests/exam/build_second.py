"""İkinci Türkçe sınav seti: birincisinden ayrı iskelet, etiket, sözcük ve sayı yazımları.

    uv run python -m tests.exam.build_second <klasör>

Birinci setin hataları giderilmeden önce üretildi ve donduruldu (README.md).
"""

from __future__ import annotations

import sys
from html import escape
from pathlib import Path

from tests.samples.invoices import Scenario

from .build import Maker, build
from .documents import SECOND_ANSWERS

LABELS: dict[str, tuple[str, ...]] = {
    "title": (
        "FATURA / INVOICE",
        "TİCARİ FATURA",
        "Elektronik Fatura",
        "MAL SATIŞ FATURASI",
        "FTR",
    ),
    "number": (
        "Fatura No / Invoice No",
        "Ftr. No",
        "Belge Numarası",
        "Fatura Sıra No",
        "FATURA NO",
    ),
    "date": ("Fatura Tarihi / Date", "Belge Tarihi", "Düz. Tarihi", "Kesim Tarihi", "Ftr. Tarihi"),
    "tax_id": ("Vergi Numarası", "VKN/TCKN", "Vergi Kimlik No", "VN", "Tax ID"),
    "currency": ("Para Br.", "Fatura Para Birimi", "Currency", "Döviz Türü"),
    "gross": ("İskontosuz Tutar", "Ara Tutar", "Toplam (Brüt)"),
    "discount": ("İsk. Toplamı", "İskonto Tutarı", "Yapılan İndirim"),
    "subtotal": ("Mal Hizmet Net Tutarı", "Vergisiz Tutar", "KDV'siz Toplam", "Subtotal", "Tutar"),
    "tax_total": ("KDV Tutarı", "KDV", "Toplam Vergi", "VAT", "Katma Değer Vergisi"),
    "total": ("Vergili Toplam", "KDV'li Toplam", "Toplam (KDV Dahil)", "Grand Total", "TOPLAM"),
    "withholding": ("Tevkifat Tutarı", "Alıcı Tarafından Ödenecek KDV", "Tevkif Edilecek KDV"),
    "payable": ("Ödenecek Toplam", "Net Ödenecek", "Ödeme Tutarı", "Amount Due", "Bakiye"),
    "description": ("Hizmet Tanımı", "Ürün / Hizmet", "Item", "Malzeme", "Mal Adı", "Detay"),
    "quantity": ("Mkt.", "Sayı", "Qty", "Adedi", "Miktar / Qty"),
    "unit": ("Birim", "Brm", "Ölçü", "Unit"),
    "unit_price": ("Br. Fiyat", "Birim Tutar", "Unit Price", "Liste Fiyatı", "Fiyatı"),
    "line_total": ("Satır Tutarı", "Amount", "Net", "KDV Hariç Tutar", "Bedel"),
    "rate": ("KDV Orn.", "VAT %", "Vergi %"),
    "line_discount": ("İndirim", "İsk.", "Disc."),
    "index": ("No", "Sn", "Kalem"),
    "code": ("Malzeme No", "SKU", "Barkod", "Ref"),
}
OFFICES = ("Hayaltepe", "Masalköy", "Düşova", "Yokpınar", "Sanalkent Kurumlar")
SKELETONS = ("bant", "ucsutun", "satirbilgi", "altbilgi", "ikitablo", "sagdikey")


class Second(Maker):
    seed = 20270102
    vocabulary = LABELS
    skeletons: tuple[str, ...] = SKELETONS
    suppliers: tuple[str, ...] = (
        "Olmayan Ağaç Ürünleri San. Tic. A.Ş.",
        "Hayâl Gücü Yazılım ve Bilgi İşlem Ltd. Şti.",
        "Yıldıztozu Kimya Sanayi A.Ş.",
        "Gökkuşağı Tekstil İç ve Dış Tic. Ltd. Şti.",
        "Ihlamur Çiçekçilik - Işıl Sınık",
        "Farazi Oto Yedek Parça Paz. A.Ş.",
        "Kâğıttan Gemi Denizcilik ve Taşımacılık A.Ş.",
        "Bulut Ülkesi Eğitim Kurumları A.Ş.",
        "Üç Nokta Kırtasiye ve Büro Gereçleri",
        "Şeffaf Cam Doğrama İnşaat Ltd. Şti.",
    )
    buyers: tuple[str, ...] = (
        "Yansıma Lojistik Depoculuk A.Ş.",
        "Varsayılan Müşteri Gıda San. Ltd. Şti.",
        "Eşdeğer Sağlık Hizmetleri A.Ş.",
    )
    items: tuple[str, ...] = (
        "Meşe parke 14 mm, vernikli",
        "Sunucu kiralama - aylık",
        "Sıvı el sabunu 5 L",
        "Pamuklu kumaş, çizgili, 150 cm en",
        "Fren balatası ön takım",
        "Konteyner elleçleme 20'",
        "Ağırlık sensörü 0-500 kg",
        "Fotokopi kâğıdı A4 80 gr (5'li koli)",
        "Isıcam 4+16+4 mm montajlı",
        "İngilizce kurs paketi, 40 saat",
        "Kırmızı karanfil aranjmanı",
        "Yangın söndürme tüpü 6 kg",
        "Hidrolik hortum 1/2 inç",
        "Sızdırmazlık contası, silikon",
        "Dış cephe ısı yalıtım levhası 5 cm ve yapıştırıcı harcı uygulaması",
        "Yazılım lisansı 2026 yılı yenileme",
    )
    page_rows = (7, 11)
    units: tuple[str, ...] = ("", " Ad.", " KG", " Saat", " M2", " Koli")

    def __init__(self, number: int, scenario: Scenario) -> None:
        super().__init__(number, scenario)
        # Birim çoğu faturada miktardan ayrı sütundadır.
        if self.unit and self.rng.random() < 0.6:
            self.unit_word, self.unit = self.unit.strip(), ""
            self.columns.insert(self.columns.index("quantity") + 1, "unit")

    def supplier(self) -> str:
        rng, invoice = self.rng, self.invoice
        parts = [f'<div class="name">{self.cell("supplier_name", invoice.supplier_name)}</div>']
        parts.append(
            f"<div>Yokyer Mahallesi Hiçlik Bulvarı No: {rng.randint(1, 250)}/{rng.randint(1, 9)}"
            f"</div><div>{rng.choice(('İzmir', 'Bursa', 'Kayseri', 'Muğla'))} / Türkiye</div>"
        )
        office = rng.choice(OFFICES)
        if invoice.supplier_tax_id is not None:
            number = self.cell("supplier_tax_id", invoice.supplier_tax_id)
            label = f"{self.labels['tax_id']}{self.colon or ':'}"
            parts += rng.choice(
                (
                    [f"<div>Vergi Dairesi: {office}</div>", f"<div>{label} {number}</div>"],
                    [f"<div>V.D. / No: {office} V.D. {number}</div>"],
                    [f"<div>VD: {office} &nbsp; {label} {number}</div>"],
                    [f"<div>{office} Vergi Dairesi - {number}</div>"],
                    [f"<div>{label} {number} ({office})</div>"],
                )
            )
        others = [
            f"Ticaret Sicil No: {rng.randint(10_000, 999_999)}",
            f"MERSİS: 0{rng.randint(10**14, 10**15 - 1)}",
            f"Telefon: +90 232 000 {rng.randint(10, 99)} {rng.randint(10, 99)}",
            "e-posta: muhasebe@ornek.invalid",
        ]
        parts += [f"<div>{line}</div>" for line in rng.sample(others, rng.randint(1, 3))]
        return f'<section class="supplier">{"".join(parts)}</section>'

    def buyer(self) -> str:
        rng = self.rng
        heading = rng.choice(("Alıcı Bilgileri", "Bill To / Alıcı", "MÜŞTERİ", "Muhatap", "Kime"))
        tax = rng.choice(
            (
                f"Vergi Dairesi: {rng.choice(OFFICES)}<br>{self.labels['tax_id']}: "
                f"{self.invoice.buyer_tax_id}",
                f"{rng.choice(OFFICES)} V.D. {self.invoice.buyer_tax_id}",
                f"{self.labels['tax_id']}: {self.invoice.buyer_tax_id}",
            )
        )
        return (
            f'<section class="buyer"><div class="k">{heading}</div>'
            f"<div>{escape(self.invoice.buyer_name)}</div>"
            f"<div>Benzetim Sokak No: {rng.randint(1, 99)} Eskişehir</div>"
            f"<div>{tax}</div></section>"
        )

    def meta(self) -> str:
        rng, invoice = self.rng, self.invoice
        rows: list[tuple[str, str]] = []
        if invoice.number is not None:
            rows.append((self.labels["number"], self.cell("invoice_number", invoice.number)))
        if invoice.issue_date is not None:
            rows.append((self.labels["date"], self.cell("issue_date", self.date())))
        others = [
            ("Sevk İrsaliyesi", f"SVK2026{rng.randint(10_000, 99_999)}"),
            ("Müşteri No", f"{rng.randint(100_000, 999_999)}"),
            ("Sipariş Ref.", f"PO/{rng.randint(1_000, 9_999)}"),
            ("Fatura Tipi", "SATIŞ"),
            ("Proje Kodu", f"PRJ-{rng.randint(10, 99)}"),
            ("Saat", f"{rng.randint(8, 18):02d}:{rng.randint(0, 59):02d}"),
        ]
        rows += rng.sample(others, rng.randint(1, 3))
        self.currency_listed = self.mark_side == "none" or rng.random() < 0.3
        if self.currency_listed:
            rows.append((self.labels["currency"], self.cell("currency", self.mark)))
        rng.shuffle(rows)
        if self.skeleton in ("satirbilgi", "ikitablo"):  # başlıklar üstte, değerler altta
            heads = "".join(f"<th>{escape(label)}</th>" for label, _ in rows)
            values = "".join(f"<td>{value}</td>" for _, value in rows)
            inner = f'<table class="info"><tr>{heads}</tr><tr>{values}</tr></table>'
        else:
            inner = "".join(
                f'<div class="pair"><span class="k">{escape(label)}{self.colon}</span> '
                f"<b>{value}</b></div>"
                for label, value in rows
            )
        return f'<section class="meta">{inner}</section>'

    def top(self, title: str, supplier: str, buyer: str, meta: str) -> str:
        return {
            "bant": f'<div class="band">{title}</div><div class="two">{buyer}{supplier}</div>'
            f"{meta}",
            "ucsutun": f'{title}<div class="three">{supplier}{buyer}{meta}</div>',
            "satirbilgi": f'{supplier}<div class="two">{title}{buyer}</div>{meta}',
            "altbilgi": f'<div class="two">{meta}{title}</div><div class="two">{supplier}{buyer}'
            "</div>",
            "ikitablo": f'{meta}<div class="two">{supplier}<div>{title}{buyer}</div></div>',
            "sagdikey": f'<div class="two">{buyer}<div class="right">{title}{supplier}{meta}</div>'
            "</div>",
        }[self.skeleton]

    def css(self) -> str:
        return (
            super().css()
            + """
.band{background:#234;padding:6px 12px}.band h1{color:#fff}
.three{display:flex;gap:14px}.three>*{width:32%}
.right{text-align:right}
.info td,.info th{border:1px solid #888;text-align:center;font-size:.9em}"""
        )


if __name__ == "__main__":
    build(Path(sys.argv[1]), Second, SECOND_ANSWERS)
