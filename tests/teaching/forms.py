"""İrsaliye ve başvuru formu tasarımları. Cevap, basılan `data-k` işaretinin yerinden ölçülür."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from html import escape
from random import Random

from docflow_contracts.types import DocumentSchema

from .schemas import FORM, WAYBILL

# Sayfa genişliği A4'tür; yazdırılırken de aynı yerleşim kalır.
MEASURE = """() => { const W=794, H=1123, out={};
 for (const e of document.querySelectorAll('[data-k]')) {
  const range=document.createRange(); range.selectNodeContents(e);
  const r=range.getBoundingClientRect(), p=Math.floor(r.top/H);
  out[e.dataset.k]=[p+1,r.left/W,(r.top-p*H)/H,r.right/W,(r.bottom-p*H)/H].map(Number);
 } return out; }"""
CSS = """@page{size:794px 1123px;margin:0}*{box-sizing:border-box}
body{margin:0;width:794px;height:1123px;padding:42px 46px;font:13px 'Liberation Sans',Arial;color:#111;
position:relative;overflow:hidden}
table{border-collapse:collapse;width:100%}td,th{padding:5px 7px;text-align:left;vertical-align:top}
.g td,.g th{border:1px solid #555}.s{font-size:9px;color:#444}.r{text-align:right}.c{text-align:center}
.f{display:flex;gap:16px}.f>*{flex:1}.k{display:inline-block;width:11px;height:11px;border:1px solid #111;
font-size:10px;line-height:9px;text-align:center;margin:0 5px 0 0}.h i{display:inline-block;width:17px;
height:20px;border:1px solid #666;text-align:center;font-style:normal;line-height:19px;margin-right:-1px}
.foot{position:absolute;bottom:22px;left:0;width:100%;text-align:center;font-size:8px;color:#555}"""
FOOTER = "SENTETİK TEST BELGESİ - HUKUKİ DEĞERİ YOKTUR"
FIRST = ("Defne", "Kuzey", "Aybüke", "Çağrı", "İlkay", "Şule", "Ömer Faruk", "Gülizar", "Tuğra")
LAST = ("Örnekoğlu", "Kurmacı", "Taslak", "Hayalî", "Yokyazar", "Misalci", "Uydurgan", "Benzetgil")
COMPANIES = (
    "Masalköy Un Sanayi ve Ticaret A.Ş.",
    "HAYALİ YAPI MARKET LTD. ŞTİ.",
    "Olmayan Ada Su Ürünleri A.Ş.",
    "KURGU PLASTİK AMBALAJ SAN. VE TİC. LTD. ŞTİ.",
    "Bulutüstü Tekstil Dış Ticaret A.Ş.",
    "Varsayım Ecza Deposu A.Ş.",
    "DÜŞÇINARI ORMAN ÜRÜNLERİ LTD. ŞTİ.",
)
CARRIERS = ("Yel Değirmeni Lojistik A.Ş.", "UÇANHALI NAKLİYAT LTD. ŞTİ.", "Tez Canlı Taşımacılık")
GOODS = (
    "Buğday unu tip 650, 50 kg çuval",
    "Seramik yapıştırıcı gri",
    "PVC boru 100'lük 3 metre",
    "Dondurulmuş levrek fileto",
    "STREÇ FİLM 50 CM 300 METRE",
    "Pamuklu kumaş ham, 150 cm",
    "Serum fizyolojik 500 ml",
    "MDF levha 18 mm 210x280",
    "Alçı levha 12,5 mm",
    "Bant 45x100 koli, şeffaf",
)
UNITS = ("Adet", "Çuval", "Koli", "Palet", "Kg", "Mt")
STREETS = ("Papatya Sok.", "Masal Cad.", "Kuğulu Bulvarı", "Zümrüt Sok.", "Eski Değirmen Yolu")
TOWNS = (
    "Çankaya / ANKARA",
    "Bornova / İZMİR",
    "Nilüfer / BURSA",
    "Meram / KONYA",
    "Ortahisar / TRABZON",
)
BRANCHES = ("Kızılay", "Alsancak", "Görükle", "Zafer", "Meydan", "Çarşı")
ACCOUNTS = ("Vadesiz Hesap", "Vadeli Hesap", "Katılma Hesabı", "Yatırım Hesabı")


@dataclass
class Filled:
    schema: DocumentSchema
    html: str = ""
    rows: int = 0
    # alan → (basılan yazı, doğru değer); ikisi de boşsa belgede yoktur
    values: dict[str, tuple[str | None, str | None]] = field(default_factory=dict)

    def put(self, key: str, raw: str | None, value: str | None = None) -> str:
        self.values[key] = (raw, value or raw)
        return f'<span data-k="{key}">{escape(raw)}</span>' if raw else ""

    def day(self, key: str, when: date, style: str = "%d.%m.%Y") -> str:
        return self.put(key, when.strftime(style), when.isoformat())


def person(rng: Random) -> str:
    return f"{rng.choice(FIRST)} {rng.choice(LAST)}"


def identity(rng: Random) -> str:
    return f"0{rng.randint(10**9, 10**10 - 1)}"  # gerçek kimlik numarası sıfırla başlamaz


def phone(rng: Random) -> str:
    return f"0500 000 {rng.randint(10, 99)} {rng.randint(10, 99)}"


def address(rng: Random) -> str:
    return (
        f"Kurgu Mah. {rng.choice(STREETS)} No: {rng.randint(1, 180)} D: {rng.randint(1, 24)} "
        f"{rng.choice(TOWNS)}"
    )


def when(rng: Random) -> date:
    return date(2026, 1, 5) + timedelta(rng.randrange(350))


def plate(rng: Random) -> str:
    return f"{rng.randint(1, 81):02d} {''.join(rng.choices('ABCDEFHKLMN', k=3))} {rng.randint(100, 999)}"


def thousands(value: int) -> tuple[str, str]:
    return f"{value:,}".replace(",", ".") + ",00", str(value)


def page(out: Filled, body: str, css: str = "") -> Filled:
    out.html = (
        f"<!doctype html><meta charset=utf-8><style>{CSS}{css}</style>"
        f'<body>{body}<div class="foot">{FOOTER}</div>'
    )
    return out


@dataclass(frozen=True)
class Shipment:
    """Bir firmanın matbu irsaliyesi: gönderen sabittir, gerisi belgeden belgeye değişir."""

    out: Filled
    p: dict[str, str]
    goods: list[dict[str, str]]


def shipment(rng: Random, sender: str, sender_id: str, prefix: str, style: str) -> Shipment:
    out = Filled(WAYBILL)
    made = when(rng)
    order = f"SA-{rng.randint(1000, 99999)}" if rng.random() < 0.6 else None
    buyer = rng.choice([name for name in COMPANIES if name != sender])
    p = {
        "no": out.put("irsaliye_no", f"{prefix}{rng.randint(1, 999999):06d}"),
        "day": out.day("duzenleme_tarihi", made, style),
        "ship": out.day("sevk_tarihi", made + timedelta(rng.randint(1, 3)), style),
        "from": out.put("gonderen", sender),
        "from_id": out.put("gonderen_vergi_no", sender_id),
        "to": out.put("alici", buyer),
        "to_id": out.put("alici_vergi_no", f"00{rng.randint(10**7, 10**8 - 1)}"),
        "carrier": out.put("tasiyici", rng.choice(CARRIERS)),
        "plate": out.put("plaka", plate(rng)),
        "trailer": plate(rng),
        "driver": out.put("sofor", person(rng)),
        "order": out.put("siparis_no", order),
        "address": escape(address(rng)),
        "receiver": person(rng),
    }
    goods = []
    out.rows = rng.randint(2, 7)
    for n, name in enumerate(rng.sample(GOODS, out.rows)):
        amount = rng.randint(2, 480)
        goods.append(
            {
                "n": str(n + 1),
                "code": out.put(f"kalemler.{n}.kod", f"M{rng.randint(1000, 9999)}"),
                "name": out.put(f"kalemler.{n}.ad", name),
                "count": out.put(f"kalemler.{n}.miktar", str(amount)),
                "unit": out.put(f"kalemler.{n}.birim", rng.choice(UNITS)),
                "packs": str(rng.randint(1, 20)),
                "lot": f"L{rng.randint(100, 999)}",
            }
        )
    return Shipment(out, p, goods)


def lines(goods: list[dict[str, str]], *keys: str) -> str:
    return "".join(
        "<tr>" + "".join(f"<td>{item[key]}</td>" for key in keys) + "</tr>" for item in goods
    )


def waybill_a(rng: Random) -> Filled:
    """Matbu form: etiketler küçük ve değerin üstünde, üç taraf yan yana."""
    s = shipment(rng, COMPANIES[0], "0012300456", "MU", "%d.%m.%Y")
    p = s.p
    return page(
        s.out,
        f"""<div class=f><div><b style="font-size:17px">{p["from"]}</b><div class=s>Değirmen Yolu
 No: 4 Konya &nbsp; V.N. {p["from_id"]}</div></div><div class=r><b>SEVK İRSALİYESİ</b><br>
 <span style="color:#a11;font-size:17px">{p["no"]}</span></div></div><br>
<table class=g><tr><td width=45%><div class=s>SAYIN</div>{p["to"]}<br>{p["address"]}<br>
<span class=s>V.D. / NO</span> Kurgu V.D. {p["to_id"]}</td><td><div class=s>TANZİM T.</div>{p["day"]}
</td><td><div class=s>FİİLİ SEVK T.</div>{p["ship"]}</td><td><div class=s>SİP. REF.</div>{p["order"]}
</td></tr></table><br><table class=g><tr><th>Stok<th>Cinsi<th>Koli<th>Miktar<th>Br.</tr>
{lines(s.goods, "code", "name", "packs", "count", "unit")}</table>
<div style="position:absolute;bottom:70px;left:46px;right:46px"><table class=g><tr>
<td><div class=s>NAKLİYECİ</div>{p["carrier"]}</td><td><div class=s>ÇEKİCİ / DORSE</div>{p["plate"]}
&nbsp;/&nbsp; {p["trailer"]}</td><td><div class=s>TESLİM EDEN</div>{p["driver"]}</td>
<td><div class=s>TESLİM ALAN</div>{p["receiver"]}</td></tr></table></div>""",
    )


def waybill_b(rng: Random) -> Filled:
    """Etiketler solda sütun hâlinde; gönderen yalnızca en altta, kaşede yazar."""
    s = shipment(rng, COMPANIES[3], "0098700123", "KP-2026-", "%d/%m/%Y")
    p = s.p
    return page(
        s.out,
        f"""<h2 class=c>İRSALİYE</h2><div class=f><table><tr><td>Müşteri<td>: {p["to"]}<tr><td>Teslim
yeri<td>: {p["address"]}<tr><td>Müşteri VKN<td>: {p["to_id"]}<tr><td>P.O.<td>: {p["order"]}</table>
<table style="flex:.7"><tr><td>Seri / Sıra<td>: {p["no"]}<tr><td>Tarih<td>: {p["day"]}<tr><td>Çıkış
<td>: {p["ship"]}</table></div><hr><table><tr><th>#<th>Malzeme<th>Kod<th>Parti<th>Mik.<th>Birim</tr>
{lines(s.goods, "n", "name", "code", "lot", "count", "unit")}</table><hr>
<p>Araç {p["plate"]} ({p["trailer"]}) &nbsp; Sürücü {p["driver"]} &nbsp; Nakliye: {p["carrier"]}</p>
<div style="margin-top:50px;text-align:right">{p["from"]}<br>Sanayi Sitesi 7. Blok, Kocaeli<br>
Körfez V.D. {p["from_id"]}<br><br><span class=s>Kaşe / İmza</span></div>""",
    )


def waybill_c(rng: Random) -> Filled:
    """Kutulu bant başlık; taraflar alt alta, ad etiketi yok."""
    s = shipment(rng, COMPANIES[5], "0045600789", "VE", "%d-%m-%Y")
    p = s.p
    return page(
        s.out,
        f"""<div style="background:#1c3d5a;color:#fff;padding:10px 14px" class=f><b>TAŞIMA VE SEVK
BELGESİ</b><span class=r>{p["no"]}</span></div><div class=f style="margin-top:12px"><div>
<div class=s>ÇIKIŞ NOKTASI</div><b>{p["from"]}</b><br>Ecza Sok. 12 Ankara<br>{p["from_id"]}</div><div>
<div class=s>VARIŞ NOKTASI</div><b>{p["to"]}</b><br>{p["address"]}<br>{p["to_id"]}</div></div><br>
<table class=g><tr class=s><td>Belge<td>Yükleme<td>Talep No<td>Firma<td>Araç<td>Römork<td>Görevli</tr>
<tr><td>{p["day"]}<td>{p["ship"]}<td>{p["order"]}<td>{p["carrier"]}<td>{p["plate"]}<td>{p["trailer"]}
<td>{p["driver"]}</tr></table><br><table><tr style="border-bottom:2px solid"><th>Miktar<th>Birim<th>
Ürün<th>Ürün No<th>Lot</tr>{lines(s.goods, "count", "unit", "name", "code", "lot")}</table>
<p style="margin-top:40px">Teslim alan: {p["receiver"]}</p>""",
    )


def waybill_d(rng: Random) -> Filled:
    """Dar kenar sütunu: taşıma bilgileri solda, mallar sağda."""
    s = shipment(rng, COMPANIES[6], "0033300654", "DO/", "%d.%m.%y")
    p = s.p
    return page(
        s.out,
        f"""<div class=f><div style="flex:0 0 190px;border-right:2px solid #363;padding-right:10px">
<b>{p["from"]}</b><div class=s>{p["from_id"]}</div><br><div class=s>Nr</div>{p["no"]}<br><br>
<div class=s>Kesim</div>{p["day"]}<br><br><div class=s>Yola Çıkış</div>{p["ship"]}<br><br>
<div class=s>Nakliyeci</div>{p["carrier"]}<br><br><div class=s>Kamyon</div>{p["plate"]}<br>
<div class=s>Dorse</div>{p["trailer"]}<br><br><div class=s>Kaptan</div>{p["driver"]}<br><br>
<div class=s>Depo Sorumlusu</div>{p["receiver"]}</div><div><h3>Mal Sevk Fişi</h3>
<p>{p["to"]}<br>{p["address"]}<br>V.K.N. {p["to_id"]}<br>Siparişiniz: {p["order"]}</p>
<table class=g><tr><th>Ürün<th>Adedi<th>Ölçü</tr>"""
        + "".join(
            f"<tr><td>{g['code']}<br>{g['name']}</td><td class=r>{g['count']}</td>"
            f"<td>{g['unit']}</td></tr>"
            for g in s.goods
        )
        + "</table></div></div>",
    )


def application(rng: Random, style: str) -> tuple[Filled, dict[str, str]]:
    out = Filled(FORM)
    income = thousands(rng.randrange(18, 190) * 500)
    guarantor = rng.random() < 0.6
    chosen = rng.choice(ACCOUNTS)
    number = identity(rng)
    other = identity(rng)
    boxed = "".join(f"<i>{digit}</i>" for digit in number)
    p = {
        "no": out.put("basvuru_no", f"B{rng.randint(100000, 999999)}"),
        "day": out.day("basvuru_tarihi", when(rng), style),
        "branch": out.put("sube", rng.choice(BRANCHES)),
        "name": out.put("ad_soyad", person(rng)),
        "id": out.put("kimlik_no", number),
        "id_boxes": f'<span class=h data-k="kimlik_no">{boxed}</span>',
        "born": out.day("dogum_tarihi", date(1960, 1, 1) + timedelta(rng.randrange(16000)), style),
        "phone": out.put("telefon", phone(rng)),
        "address": out.put("adres", address(rng)),
        "income": out.put("aylik_gelir", *income),
        "g_name": out.put("kefil_ad_soyad", person(rng) if guarantor else None),
        "g_id": out.put("kefil_kimlik_no", other if guarantor else None),
        "g_phone": phone(rng) if guarantor else "",
        "officer": person(rng),
        "mother": rng.choice(LAST),
    }
    out.put("hesap_turu", chosen)
    p["accounts"] = " &nbsp; ".join(
        f"<span class=k>{'X' if name == chosen else '&nbsp;'}</span>"
        + (f'<span data-k="hesap_turu">{name}</span>' if name == chosen else name)
        for name in ACCOUNTS
    )
    return out, p


def form_a(rng: Random) -> Filled:
    """Kutulu banka formu: küçük etiketler, kutu kutu kimlik numarası, yan yana kefil."""
    out, p = application(rng, "%d.%m.%Y")
    return page(
        out,
        f"""<div class=f><div><b style="color:#0a5c50;font-size:18px">ÖRNEK KATILIM</b><br>Müşteri Kabul
Formu</div><div class=r>{p["no"]}<br><span class=s>ŞUBE</span> {p["branch"]}</div></div><br>
<table class=g><tr><td colspan=2><b>A. MÜŞTERİ</b><td colspan=2><b>B. KEFİL</b></tr><tr><td class=s>
Adı Soyadı<td>{p["name"]}<td class=s>Adı Soyadı<td>{p["g_name"]}</tr><tr><td class=s>T.C. Kimlik No<td>
{p["id_boxes"]}<td class=s>T.C. Kimlik No<td>{p["g_id"]}</tr><tr><td class=s>Doğum T.<td>{p["born"]}
<td class=s>Cep Tel.<td>{p["g_phone"]}</tr><tr><td class=s>Cep Tel.<td>{p["phone"]}<td><td></tr><tr>
<td class=s>İkametgâh<td style="width:250px">{p["address"]}<td class=s>Anne Kızlık<td>{p["mother"]}
</tr></table><p><b>C. TALEP</b></p><p>{p["accounts"]}</p><p>Aylık net gelirim {p["income"]} TL'dir.</p>
<p style="margin-top:60px" class=f><span>Tarih: {p["day"]}</span><span>Müşteri imzası</span><span>
Yetkili: {p["officer"]}</span></p>""",
    )


def form_b(rng: Random) -> Filled:
    """Noktalı satırlar; etiketler değerin altında."""
    out, p = application(rng, "%d/%m/%Y")

    def under(value: str, label: str, wide: str = "1") -> str:
        return (
            f'<div style="flex:{wide};margin-top:16px"><div style="border-bottom:1px dotted #333;'
            f'min-height:19px">{value}</div><div class=s>{label}</div></div>'
        )

    return page(
        out,
        f"""<h2 class=c>BAŞVURU DİLEKÇESİ</h2><p class=r>{p["branch"]} Şubesi, {p["day"]}</p>
<p>Kayıt: {p["no"]}</p><div class=f>{under(p["name"], "başvuranın adı soyadı")}
{under(p["id"], "kimlik numarası")}</div><div class=f>{under(p["born"], "doğum günü")}
{under(p["phone"], "telefonu")}{under(p["income"], "eline geçen aylık")}</div>
<div class=f>{under(p["address"], "oturduğu adres")}</div><p>{p["accounts"]}</p>
<div class=f>{under(p["g_name"], "kefil olanın adı soyadı")}{under(p["g_id"], "kimlik numarası")}
{under(p["g_phone"], "telefonu")}</div><p style="margin-top:50px">Teslim alan memur: {p["officer"]}</p>""",
    )


def form_c(rng: Random) -> Filled:
    """Sigorta teklif formu: iki dilli etiketler, kefil önce gelir."""
    out, p = application(rng, "%d-%m-%Y")
    return page(
        out,
        f"""<div style="border:2px solid #7a1f3d;padding:12px"><div class=f><b>FARAZİ SİGORTA</b><span
class=r>Teklif / Quote {p["no"]}</span></div><p class=s>{p["day"]} &nbsp; | &nbsp; {p["branch"]}</p>
<table class=g><tr><th colspan=4>KEFİL / GUARANTOR</tr><tr><td>Ad / Name<td>{p["g_name"]}<td>Kimlik / ID
<td>{p["g_id"]}</tr><tr><th colspan=4>SİGORTALI / INSURED</tr><tr><td>Ad / Name<td>{p["name"]}<td>Kimlik
/ ID<td>{p["id"]}</tr><tr><td>D. Tarihi / DOB<td>{p["born"]}<td>GSM<td>{p["phone"]}</tr><tr><td>Adres /
Address<td colspan=3>{p["address"]}</tr><tr><td>Gelir / Income<td>{p["income"]}<td>Kefil GSM<td>
{p["g_phone"]}</tr></table><p>Ürün / Product</p><p>{p["accounts"]}</p></div>
<p>Acente yetkilisi {p["officer"]}</p>""",
    )


def form_d(rng: Random) -> Filled:
    """Kutulu rakamlar ve etiketsiz üst bilgi; iki sütun."""
    out, p = application(rng, "%d.%m.%Y")
    return page(
        out,
        f"""<div class=f><div><h3>HAYALİ HAVAYOLLARI<br>Kart Başvurusu</h3></div><div class=r>
{p["branch"]}<br>{p["day"]}<br>{p["no"]}</div></div><div class=f><div><p class=s>1 KART SAHİBİ</p>
<p>{p["name"]}</p><p>{p["id_boxes"]}</p><p>{p["born"]}</p><p>{p["phone"]}</p></div><div>
<p class=s>2 EK KART SAHİBİ (KEFİL)</p><p>{p["g_name"]}</p><p>{p["g_id"]}</p><p>{p["g_phone"]}</p></div>
</div><p class=s>3 YAZIŞMA ADRESİ</p><p style="width:300px">{p["address"]}</p><p class=s>4 KAZANÇ
(AYLIK)</p><p>{p["income"]}</p><p class=s>5 BAĞLANACAK HESAP</p><p>{p["accounts"]}</p>
<p style="margin-top:60px">İşlemi yapan: {p["officer"]}</p>""",
    )


type Maker = Callable[[Random], Filled]
WAYBILLS: dict[str, Maker] = {"a": waybill_a, "b": waybill_b, "c": waybill_c, "d": waybill_d}
FORMS: dict[str, Maker] = {"a": form_a, "b": form_b, "c": form_c, "d": form_d}
