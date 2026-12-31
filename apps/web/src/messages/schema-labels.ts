/**
 * Şema alanlarının görünen adları. Faturaya özel bilgi arayüzde yalnızca buradadır.
 * Listede olmayan alan, şemadaki adından okunur bir başlık alır.
 */
const labels: Record<string, Record<string, string>> = {
  invoice: {
    supplier_name: "Satıcı",
    supplier_tax_id: "Satıcı vergi numarası",
    invoice_number: "Fatura numarası",
    issue_date: "Düzenlenme tarihi",
    currency: "Para birimi",
    subtotal: "Vergi hariç toplam",
    tax_total: "Vergi toplamı",
    total: "Vergiler dahil toplam",
    withholding_total: "Tevkifat",
    payable_total: "Ödenecek tutar",
    line_items: "Kalemler",
    "line_items.description": "Mal / hizmet",
    "line_items.quantity": "Miktar",
    "line_items.unit_price": "Birim fiyat",
    "line_items.line_total": "Tutar",
  },
};

const documentTypes: Record<string, string> = { invoice: "Fatura", other: "Diğer" };

function readable(name: string): string {
  const words = name.replaceAll("_", " ");
  return words.charAt(0).toLocaleUpperCase("tr-TR") + words.slice(1);
}

export function fieldLabel(schema: string, name: string, table?: string): string {
  return labels[schema]?.[table === undefined ? name : `${table}.${name}`] ?? readable(name);
}

export function documentTypeLabel(type: string | null): string {
  return type === null ? "–" : (documentTypes[type] ?? readable(type));
}
