import type { SchemaVersion } from "@/lib/contract";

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

const LONGEST_LABEL = 60;
let defined: Record<string, string> = {};

/** Kullanıcının tanımladığı türde alanın görünen adı, şemadaki kısa açıklamasıdır. */
export function learnLabels(schemas: SchemaVersion[]): void {
  const found: Record<string, string> = {};
  const learn = (key: string, text: string | undefined) => {
    if (text !== undefined && text !== "" && text.length <= LONGEST_LABEL) found[key] ??= text;
  };
  for (const { definition } of schemas) {
    learn(definition.document_type, definition.description);
    for (const field of definition.fields) {
      learn(`${definition.name}/${field.name}`, field.description);
    }
    for (const table of definition.tables) {
      learn(`${definition.name}/${table.name}`, table.description);
      for (const column of table.columns) {
        learn(`${definition.name}/${table.name}.${column.name}`, column.description);
      }
    }
  }
  defined = found;
}

function readable(name: string): string {
  const words = name.replaceAll("_", " ");
  return words.charAt(0).toLocaleUpperCase("tr-TR") + words.slice(1);
}

export function fieldLabel(schema: string, name: string, table?: string): string {
  const path = table === undefined ? name : `${table}.${name}`;
  return labels[schema]?.[path] ?? defined[`${schema}/${path}`] ?? readable(name);
}

export function documentTypeLabel(type: string | null): string {
  return type === null ? "–" : (documentTypes[type] ?? defined[type] ?? readable(type));
}
