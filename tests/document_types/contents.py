"""Fatura olmayan belgelerin içerikleri. Geliştirme ve sınav setleri ayrı başlık ve cümle kullanır.

Çoğunda "fatura" sözcüğü geçer: türü ele veren sözcük değil, belgenin ne olduğudur.
`{no}` bir belge numarası, `{tarih}` bir tarih, `{tutar}` bir tutardır.
"""

from __future__ import annotations

from dataclasses import dataclass

ITEMS, PRICED, NONE = "items", "priced", "none"


@dataclass(frozen=True)
class Content:
    kind: str
    titles: tuple[str, ...]
    meta: tuple[str, ...]
    body: tuple[str, ...] = ()
    table: str = NONE
    columns: tuple[str, ...] = ()
    totals: tuple[str, ...] = ()
    language: str = "tr"
    # Başlık basılmaz; belge mektup gibi "Konu" satırıyla başlar.
    subject: bool = False


C = Content
DEVELOPMENT = (
    C(
        "irsaliye",
        ("SEVK İRSALİYESİ", "e-İrsaliye", "TAŞIMA İRSALİYESİ"),
        ("İrsaliye No: {no}", "Sevk Tarihi: {tarih}", "Fatura No: {no}", "Plaka: 00 XX 000"),
        ("Fatura ayrıca düzenlenecektir.", "Teslim eden / Teslim alan imza"),
        ITEMS,
        ("Sıra", "Malın Cinsi", "Miktar"),
    ),
    C(
        "sipariş",
        ("SATIN ALMA SİPARİŞİ", "SİPARİŞ FORMU", "Sipariş Emri"),
        ("Sipariş No: {no}", "Tarih: {tarih}", "Teslim Tarihi: {tarih}", "Ödeme: 30 gün"),
        ("Fatura Adresi: Yokyer Mah. No 5 Ankara", "Faturada sipariş numarası belirtilmelidir."),
        PRICED,
        ("Kod", "Ürün", "Miktar", "Birim Fiyat", "Tutar"),
        ("Ara Toplam", "KDV %20", "Genel Toplam"),
    ),
    C(
        "teklif",
        ("FİYAT TEKLİFİ", "TEKLİF FORMU", "Teklif"),
        ("Teklif No: {no}", "Tarih: {tarih}", "Geçerlilik: 15 gün"),
        ("Fiyatlarımıza KDV dahil değildir.", "Onayınızın ardından fatura düzenlenir."),
        PRICED,
        ("Açıklama", "Adet", "Fiyat", "Toplam"),
        ("Toplam", "KDV", "Genel Toplam"),
    ),
    C(
        "proforma",
        ("PROFORMA FATURA", "Proforma Fatura"),
        ("Proforma No: {no}", "Tarih: {tarih}", "Geçerlilik: {tarih}"),
        ("Bu belge mali değer taşımaz, fatura yerine geçmez.",),
        PRICED,
        ("Mal / Hizmet", "Miktar", "Birim Fiyat", "Tutar"),
        ("Ara Toplam", "KDV", "Toplam"),
    ),
    C(
        "ekstre",
        ("CARİ HESAP EKSTRESİ", "Hesap Ekstresi"),
        ("Dönem: {tarih} - {tarih}", "Cari Kod: {no}"),
        ("Bakiyenize 7 gün içinde itiraz edebilirsiniz.",),
        PRICED,
        ("Tarih", "Fatura No / Açıklama", "Borç", "Bakiye"),
        ("Toplam Borç", "Bakiye"),
    ),
    C(
        "tahsilat",
        ("TAHSİLAT MAKBUZU", "Tahsilat Makbuzu"),
        ("Makbuz No: {no}", "Tarih: {tarih}"),
        (
            "{no} numaralı faturaya istinaden {tutar} nakit olarak tahsil edilmiştir.",
            "Yalnız yazıyla belirtilen tutardır. Tahsil eden: imza",
        ),
    ),
    C(
        "dekont",
        ("DEKONT", "EFT / HAVALE DEKONTU"),
        ("İşlem No: {no}", "İşlem Tarihi: {tarih}", "Tutar: {tutar}", "Masraf: 0,00 TL"),
        ("Gönderen: Örnek Müşteri Ltd.", "Açıklama: {no} nolu fatura ödemesi"),
    ),
    C(
        "sözleşme",
        ("HİZMET SÖZLEŞMESİ", "SATIŞ SÖZLEŞMESİ"),
        ("Sözleşme Tarihi: {tarih}",),
        (
            "1. TARAFLAR. İşbu sözleşme aşağıda unvanları yazılı taraflar arasında yapılmıştır.",
            "2. BEDEL. Aylık hizmet bedeli {tutar} olup KDV hariçtir.",
            "3. ÖDEME. Yüklenici her ay sonunda fatura keser; fatura 30 gün içinde ödenir.",
            "4. SÜRE. Sözleşme bir yıl için geçerlidir.",
            "5. UYUŞMAZLIK. Ankara mahkemeleri yetkilidir.",
        ),
    ),
    C(
        "mutabakat",
        ("MUTABAKAT MEKTUBU", "BA-BS MUTABAKAT FORMU"),
        ("Dönem: {tarih}", "Belge Sayısı: 4"),
        (
            "Kayıtlarımıza göre tarafınıza düzenlenen faturaların KDV hariç toplamı {tutar} dir.",
            "Mutabık olup olmadığınızı bildirmenizi rica ederiz.",
        ),
    ),
    C(
        "yazı",
        ("Fatura iadesi hakkında", "Geciken fatura ödemeleri"),
        ("Tarih: {tarih}", "Sayı: {no}"),
        (
            "Sayın Yetkili,",
            "{tarih} tarihli ve {no} numaralı faturanıza ilişkin itirazımızı "
            "bilgilerinize sunarız.",
            "Faturada belirtilen {tutar} tutarındaki kalem tarafımıza teslim edilmemiştir.",
            "Saygılarımızla",
        ),
        subject=True,
    ),
    C(
        "purchase order",
        ("PURCHASE ORDER", "Purchase Order"),
        ("PO Number: {no}", "Date: {tarih}", "Ship via: Truck"),
        ("Send all invoices to accounts@example.invalid.", "Invoice must quote the PO number."),
        PRICED,
        ("Item", "Qty", "Unit Price", "Amount"),
        ("Subtotal", "Tax", "Total"),
        "en",
    ),
    C(
        "statement",
        ("STATEMENT OF ACCOUNT", "Account Statement"),
        ("Account: {no}", "Statement Date: {tarih}"),
        ("Please pay outstanding invoices within 14 days.",),
        PRICED,
        ("Date", "Invoice", "Amount", "Balance"),
        ("Amount Due",),
        "en",
    ),
    C(
        "delivery note",
        ("DELIVERY NOTE", "Packing Slip"),
        ("Delivery No: {no}", "Date: {tarih}", "Invoice No: {no}"),
        ("Received in good condition. Signature",),
        ITEMS,
        ("No", "Description", "Quantity"),
        language="en",
    ),
)
EXAM = (
    C(
        "irsaliye",
        ("İRSALİYE", "MAL SEVKİYAT BELGESİ", "Sevk Fişi"),
        ("Belge No: {no}", "Çıkış Tarihi: {tarih}", "Bağlı Fatura: {no}"),
        ("Şoför: Hayali Kişi", "Malzemeler sayılarak teslim alınmıştır."),
        ITEMS,
        ("Stok", "Tanım", "Koli"),
    ),
    C(
        "sipariş",
        ("SİPARİŞ ONAYI", "Müşteri Sipariş Fişi", "ALIM TALEBİ"),
        ("Sipariş Kodu: {no}", "Onay Tarihi: {tarih}", "Fatura Türü: e-Fatura"),
        ("Siparişiniz hazırlanıyor. Faturanız kargo ile birlikte gönderilecektir.",),
        PRICED,
        ("Ürün Adı", "Adet", "Fiyat", "Tutar"),
        ("Ürünler Toplamı", "KDV", "Sipariş Toplamı"),
    ),
    C(
        "teklif",
        ("TEKLİFİMİZ", "KEŞİF VE BÜTÇE ÖZETİ", "Fiyat Çalışması"),
        ("Ref: {no}", "Tarih: {tarih}"),
        ("Fatura kesim tarihindeki kur geçerlidir.", "İşin süresi 20 iş günüdür."),
        PRICED,
        ("Yapılacak İş", "Miktar", "B. Fiyat", "Tutar"),
        ("Ara Toplam", "KDV", "Teklif Toplamı"),
    ),
    C(
        "proforma",
        ("PROFORMA", "PROFORMA INVOICE / PROFORMA FATURA"),
        ("No: {no}", "Tarih: {tarih}"),
        ("Banka onayı için hazırlanmıştır.",),
        PRICED,
        ("Ürün", "Miktar", "Fiyat", "Toplam"),
        ("Toplam", "KDV", "Genel Toplam"),
    ),
    C(
        "ekstre",
        ("MÜŞTERİ HESAP DÖKÜMÜ", "Açık Fatura Listesi"),
        ("Rapor Tarihi: {tarih}", "Müşteri: {no}"),
        ("Vadesi geçen faturalar koyu yazılmıştır.",),
        PRICED,
        ("Vade", "Fatura", "Tutar", "Kalan"),
        ("Toplam Kalan",),
    ),
    C(
        "serbest meslek",
        ("SERBEST MESLEK MAKBUZU", "e-Serbest Meslek Makbuzu"),
        ("Sıra No: {no}", "Tarih: {tarih}", "Vergi No: 0000000000"),
        ("Hukuki danışmanlık hizmeti", "Fatura yerine geçen belgelerdendir."),
        NONE,
        totals=("Brüt Ücret", "Stopaj", "KDV", "Net Tahsil Edilen"),
    ),
    C(
        "gider pusulası",
        ("GİDER PUSULASI", "MASRAF BİLDİRİM FORMU"),
        ("No: {no}", "Tarih: {tarih}"),
        ("Faturası olmayan harcamalar için düzenlenmiştir. Onaylayan: imza",),
        PRICED,
        ("Harcama", "Adet", "Birim", "Tutar"),
        ("Toplam",),
    ),
    C(
        "tutanak",
        ("TESLİM TESELLÜM TUTANAĞI", "İş Kabul Tutanağı"),
        ("Tarih: {tarih}",),
        (
            "Aşağıdaki malzemeler eksiksiz teslim edilmiştir. "
            "Bu tutanak {no} sayılı faturanın ekidir.",
            "Teslim Eden            Teslim Alan",
        ),
        ITEMS,
        ("No", "Malzeme", "Miktar"),
    ),
    C(
        "poliçe",
        ("İŞYERİ SİGORTA POLİÇESİ", "Nakliyat Sigorta Sertifikası"),
        ("Poliçe No: {no}", "Başlangıç: {tarih}", "Bitiş: {tarih}", "Prim: {tutar}"),
        (
            "Sigorta konusu emtianın değeri ticari fatura bedeli üzerinden hesaplanır.",
            "Hasar hâlinde fatura aslı ibraz edilir.",
        ),
    ),
    C(
        "yazı",
        ("e-Fatura sistemine geçişimiz", "Fiyat güncellemesi"),
        ("Tarih: {tarih}",),
        (
            "Değerli iş ortağımız,",
            "{tarih} itibarıyla faturalarımız elektronik ortamda düzenlenecektir.",
            "Fatura almak istediğiniz e-posta adresini bize bildirmenizi rica ederiz.",
            "Muhasebe Müdürlüğü",
        ),
        subject=True,
    ),
    C(
        "alacak dekontu",
        ("ALACAK DEKONTU", "FİYAT FARKI BORÇ DEKONTU"),
        ("Dekont No: {no}", "Tarih: {tarih}", "İlgili Fatura: {no}"),
        ("{no} numaralı faturadaki fiyat farkı cari hesabınıza işlenmiştir.",),
        NONE,
        totals=("Tutar", "KDV", "Toplam"),
    ),
    C(
        "quotation",
        ("QUOTATION", "Estimate", "Sales Order Confirmation"),
        ("Reference: {no}", "Date: {tarih}", "Valid for 30 days"),
        ("This is not an invoice. Final invoice follows on delivery.",),
        PRICED,
        ("Description", "Quantity", "Rate", "Amount"),
        ("Subtotal", "VAT", "Total"),
        "en",
    ),
    C(
        "receipt",
        ("PAYMENT RECEIPT", "Remittance Advice"),
        ("Receipt No: {no}", "Date: {tarih}", "Amount: {tutar}"),
        ("Payment received for invoice {no}. Thank you.",),
        language="en",
    ),
    C(
        "agreement",
        ("SERVICE AGREEMENT", "Terms and Conditions of Sale"),
        ("Effective Date: {tarih}",),
        (
            "1. Services. The Supplier shall provide the services described in Schedule A.",
            "2. Fees. The Supplier shall invoice the Customer monthly in arrears.",
            "3. Late payment. Interest accrues on any overdue invoice at 2% per month.",
            "4. Term. This agreement continues for twelve months.",
        ),
        language="en",
    ),
)
