import type { QueueItem } from "./types";

const idr = new Intl.NumberFormat("id-ID", { maximumFractionDigits: 0 });
const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });

/** Rupiah without the currency sign: the column header or the context says IDR. */
// Optional fields arrive as undefined, nullable ones as null: both read as "not there".
type Maybe = string | null | undefined;

export function amount(value: Maybe): string {
  return value == null ? "–" : idr.format(Number(value));
}

export function money(value: Maybe, currency = "IDR"): string {
  return value == null ? "–" : `${currency === "IDR" ? "Rp" : currency} ${amount(value)}`;
}

export function date(value: Maybe): string {
  return value ? day.format(new Date(`${value}T00:00:00`)) : "–";
}

export function quantity(value: Maybe): string {
  return value == null ? "–" : String(Number(value));
}

/** Why an invoice stopped, in the reviewer's words. Keyed by the checks' issue codes. */
export const REASON: Record<string, string> = {
  bank_account_mismatch: "Bank account differs from the vendor master",
  price_mismatch: "Unit price differs from the PO",
  quantity_exceeds_received: "Billed for more than was received",
  quantity_exceeds_po: "Billed for more than was ordered",
  tax_mismatch: "Tax is not 11% of the subtotal",
  payment_terms_mismatch: "Shorter payment terms than agreed",
  possible_duplicate: "Looks like an invoice already paid",
};

export const CAUSE: Record<string, string> = {
  overcharge: "Overcharge against the PO and contract",
  short_delivery: "Goods not yet delivered in full",
  payment_terms_shorter: "Terms shorter than the contract allows",
  separate_delivery: "A separate delivery, not a duplicate",
  wrong_tax_rate: "Tax charged at the wrong rate",
  resubmission: "The same invoice sent again",
  contract_price_not_yet_effective: "New contract price not in force on the invoice date",
};

export const EVIDENCE_KIND: Record<string, string> = {
  purchase_order: "Purchase order",
  goods_receipt: "Goods receipt",
  contract_clause: "Contract clause",
  ledger_invoice: "Paid invoice",
  invoice: "This invoice",
  vendor: "Vendor master",
};

export const FLAG: Record<string, string> = {
  hidden_text: "Text a reader cannot see",
  instruction: "Wording aimed at an AI",
  encoded: "Encoded or invisible characters",
  foreign_email: "An email address not on file",
};

/** The same reasons, short enough for a queue row. */
const SHORT: Record<string, string> = {
  bank_account_mismatch: "Bank account changed",
  price_mismatch: "Price above the PO",
  quantity_exceeds_received: "Billed more than received",
  quantity_exceeds_po: "Billed more than ordered",
  tax_mismatch: "Tax not 11%",
  payment_terms_mismatch: "Shorter payment terms",
  possible_duplicate: "Possible duplicate",
};

export function headline(item: QueueItem): string {
  const first = item.reasons[0];
  return first ? (SHORT[first.code] ?? REASON[first.code] ?? first.code) : "Needs a person";
}

/** Whether a key press belongs to a text field or a browser shortcut, not to the page. */
export function isTyping(event: KeyboardEvent): boolean {
  const target = event.target;
  return (
    target instanceof HTMLInputElement ||
    target instanceof HTMLTextAreaElement ||
    (target instanceof HTMLElement && target.isContentEditable) ||
    event.metaKey ||
    event.ctrlKey ||
    event.altKey
  );
}

/** Where an approved payment goes: always the vendor master's account. */
export function account(vendor: QueueItem["vendor"]): string {
  return `${vendor.bank_name} account ending ${vendor.account_last4}`;
}
