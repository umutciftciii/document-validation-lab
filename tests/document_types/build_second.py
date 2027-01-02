"""Sonraki kapalı tür setleri. Her biri kurallar dondurulduktan sonra, sonuç görülmeden üretildi.

    DOCFLOW_BROWSER=... uv run --with lxml==6.1.3 python -m \\
        tests.document_types.build_second <set> <tasarımlar> <klasör>

40 başka belge ve 54 fatura: 40'ı yeni başlık ve sözcüklerle çizilir, 14'ü gerçek e-Fatura
tasarımlarıyla basılır. On fotoğraf yan çevrilir.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from random import Random

from playwright.sync_api import ViewportSize, sync_playwright

from tests.exam import build_third as designs
from tests.exam.build_fifth import LABELS, Fifth
from tests.exam.documents import checked
from tests.samples.generate import dump
from tests.samples.invoices import Scenario

from .build import KINDS, SCENARIOS, Other, save
from .contents import Content
from .contents_second import SECOND_EXAM
from .contents_third import THIRD_EXAM
from .documents import ANSWERS, INVOICE

DRAWN, PRINTED = 40, 14
COPIES = 2

# Boş başlık: türü yalnızca etiketler söyler.
SECOND_TITLES = (
    *("FATURA", "E-Arşiv Fatura", "SERVİS FATURASI", "Toptan Satış Faturası", "Faturadır"),
    *("İHRACAT FATURASI", "FATURA - İRSALİYE", "HAKEDİŞ FATURASI", "Commercial Invoice", ""),
    *("SALES INVOICE", "Tax Invoice / Fatura", "KONAKLAMA FATURASI", "MÜŞTERİ NÜSHASI"),
    *("Abonelik Faturanız", "FATURA ASLI GİBİDİR"),
)
# Faturada gerçekten bulunan, başka belgeyi çağrıştıran satırlar.
SECOND_REFERENCES = (
    *("", "", "", "", "Proforma Ref: PF-1182", "Teklif No: TK-5520", "İrsaliye yerine geçer."),
    *("Sipariş Formu No: SF-204", "Sözleşme: S-2026/11", "Makbuz karşılığı teslim edilmiştir."),
)
THIRD_TITLES = (
    *("FATURA", "e-Fatura", "PAZARLAMA HİZMETİ FATURASI", "Yedek Parça Satış Faturası"),
    *("DÖVİZLİ FATURA", "KİRA FATURASI", "İrsaliyeli e-Arşiv Fatura", "Fatura (Asıl)"),
    *("Invoice / Rechnung", "SERVICE INVOICE", "", "NAKLİYE FATURASI", "Hizmet Bedeli"),
    *("FATURA - 2. NÜSHA", "İNTERNET SATIŞ FATURASI", "Müşteri Fatura Bilgisi"),
)
THIRD_REFERENCES = (
    *("", "", "", "", "Proforma Tarihi: 04.02.2026", "Sözleşme No: 88", "e-İrsaliye ektedir."),
    *("Sipariş: WEB-3301", "Teklifiniz uyarınca düzenlenmiştir.", "Dekont açıklamasına yazınız."),
)


class Drawn(Fifth):
    seed = 20270403
    vocabulary = LABELS | {
        "title": SECOND_TITLES,
        "number": ("Fatura Numarası", "Ftr No", "Belge No", "No", "Seri / Sıra No", "Inv. No"),
        "date": ("Fatura Tarihi", "Düzenleme", "Tarih", "Tanzim Tarihi", "Date"),
    }
    references = SECOND_REFERENCES
    skeletons: tuple[str, ...] = ("arka", "kolon", "orta", "alt", "yan")
    suppliers: tuple[str, ...] = (
        "Bulut Üstü Otelcilik ve Turizm A.Ş.",
        "TERSİNE DÜNYA MAKİNE SAN. LTD. ŞTİ.",
        "Kayıp Anahtar Çilingir ve Kilit Sistemleri",
        "Sipariş Dünyası Elektronik Ticaret A.Ş.",
        "Hiç Bitmez Temizlik Ürünleri Ltd. Şti.",
        "Masal Perisi Organizasyon Hizmetleri A.Ş.",
    )

    def top(self, title: str, supplier: str, buyer: str, meta: str) -> str:
        reference = self.rng.choice(self.references)
        meta = f"{meta}<div>{reference}</div>"
        return {
            "arka": f'{meta}<div class="two">{buyer}{title}</div>{supplier}',
            "kolon": f'<div class="two"><div>{supplier}{meta}</div><div>{buyer}{title}</div></div>',
            "orta": f'<div class="two">{supplier}{meta}</div><div class="center">{title}</div>'
            f"{buyer}",
            "alt": f'<div class="two">{buyer}{supplier}</div>{meta}{title}',
            "yan": f'<div class="three">{title}{supplier}{meta}</div>{buyer}',
        }[self.skeleton]


class Redrawn(Drawn):
    seed = 20270404
    references = THIRD_REFERENCES
    vocabulary = LABELS | {
        "title": THIRD_TITLES,
        "number": ("Fatura Seri No", "Belge Numarası", "Evrak Sıra No", "FTR NO", "Nr", "Invoice"),
        "date": ("Kesim Tarihi", "Belge Tarihi", "Tarih", "Fatura Günü", "Issued"),
    }
    suppliers: tuple[str, ...] = (
        "Yedi Kat Asansör ve Yürüyen Merdiven A.Ş.",
        "Teklifsiz Dost Kafe İşletmeciliği Ltd. Şti.",
        "GÖLGE OYUNU REKLAM VE TABELA SAN. TİC. A.Ş.",
        "Ters Köşe Spor Malzemeleri",
        "Uçan Halı Nakliyat ve Depolama A.Ş.",
        "Kırk Ambar Kırtasiye Ltd. Şti.",
    )


SETS: dict[str, tuple[tuple[Content, ...], type[Drawn], int]] = {
    "tur-sinav-2": (SECOND_EXAM, Drawn, 1000),
    "tur-sinav-3": (THIRD_EXAM, Redrawn, 2000),
}


def turned(number: int) -> int:
    """Her beş belgeden biri fotoğraftır; fotoğrafların yarısı yan çekilmiştir."""
    return (90 if number % 20 == 2 else 270) if number % 10 == 2 else 0


def main(name: str, source: Path, target: Path) -> None:
    contents, kind, seed = SETS[name]
    folder = target / name
    folder.mkdir(parents=True)
    documents = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ["DOCFLOW_BROWSER"])
        size: ViewportSize = {"width": 794, "height": 1123}  # tasarımın ölçeği pencereye bağlıdır
        page = browser.new_context(java_script_enabled=False, viewport=size).new_page()
        page.route("**/*", lambda route: route.abort())

        def printed(html: str) -> bytes:
            page.set_content(html)
            return page.pdf(prefer_css_page_size=True, print_background=True)

        for number in range(len(contents) * COPIES):
            content = contents[number % len(contents)]
            html = Other(f"{name}/{number}", content, number // len(contents)).html()
            documents.append(
                save(folder, f"d{number:02d}", content.kind, printed(html), number, turned(number))
            )
        for number in range(DRAWN):
            maker = kind(number, SCENARIOS[number % len(SCENARIOS)])
            pdf = printed(maker.html())
            documents.append(save(folder, f"f{number:02d}", INVOICE, pdf, number, turned(number)))
        chosen = Random(name).sample(sorted(designs.DESIGNS), PRINTED)  # noqa: S311
        for number, design in enumerate(chosen, DRAWN):
            style = checked(source / f"{design}.xslt", designs.DESIGNS[design]["sha256"])
            rng, invoice = designs.make_content(seed + number, Scenario("sade", lines=2))
            pdf = designs.render(page, designs.html(style, rng, invoice))
            documents.append(save(folder, f"f{number:02d}", INVOICE, pdf, number, turned(number)))
        browser.close()
    (folder / ANSWERS[name]).write_text(dump({"documents": documents}), encoding="utf-8")
    print(f"{name}: {len(documents)} belge, kalite sırası {len(KINDS)}")


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
