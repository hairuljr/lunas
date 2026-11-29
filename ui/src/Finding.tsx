import { amount, date, EVIDENCE_KIND, money, quantity } from "./format";
import type { Issue, QueueItem } from "./types";

/** The one thing the reviewer must see first: where the invoice disagrees with our
 * records, drawn from typed fields. Each issue code gets its own comparison. */
export function Finding({ item, issue }: { item: QueueItem; issue: Issue }) {
  switch (issue.code) {
    case "bank_account_mismatch":
      return <BankFinding item={item} />;
    case "price_mismatch":
    case "quantity_exceeds_received":
    case "quantity_exceeds_po":
      return <LineFinding item={item} issue={issue} />;
    case "tax_mismatch":
      return <TaxFinding item={item} />;
    case "payment_terms_mismatch":
      return <TermsFinding item={item} />;
    case "possible_duplicate":
      return <DuplicateFinding item={item} />;
    default:
      return <p className="text-body text-ink-2">{issue.message}</p>;
  }
}

function Compare({
  ours,
  theirs,
  oursLabel,
  theirsLabel,
  note,
  large = false,
}: {
  ours: React.ReactNode;
  theirs: React.ReactNode;
  oursLabel: string;
  theirsLabel: string;
  note?: React.ReactNode;
  large?: boolean;
}) {
  const figure = `num mt-1 text-title font-semibold ${large ? "sm:text-figure" : ""}`;
  return (
    <div>
      <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-md border border-rule bg-rule">
        <div className="bg-surface px-4 py-3">
          <dt className="text-meta text-ink-3">{oursLabel}</dt>
          <dd className={figure}>{ours}</dd>
        </div>
        <div className="bg-diff-bg px-4 py-3">
          <dt className="text-meta text-diff-ink">{theirsLabel}</dt>
          <dd className={`${figure} text-diff-ink`}>{theirs}</dd>
        </div>
      </dl>
      {note && <p className="mt-2 text-meta text-ink-3">{note}</p>}
    </div>
  );
}

/** Account digits, the differing ones marked: a changed account is the commonest fraud. */
function Digits({ value, against }: { value?: string | null; against?: string | null }) {
  if (!value) return <span className="text-ink-3">Not printed</span>;
  return (
    <span className="whitespace-nowrap tracking-wide">
      <span className="text-ink-3">•••• </span>
      {[...value].map((digit, index) => (
        <span
          key={index}
          className={against && against[index] !== digit ? "underline decoration-2 underline-offset-4" : ""}
        >
          {digit}
        </span>
      ))}
    </span>
  );
}

function BankFinding({ item }: { item: QueueItem }) {
  const { bank, vendor } = item;
  return (
    <Compare
      large
      oursLabel={`Vendor master, ${vendor.bank_name}`}
      theirsLabel="Printed on the invoice"
      ours={<Digits value={bank.master_last4} against={null} />}
      theirs={<Digits value={bank.printed_last4} against={bank.master_last4} />}
      note="Approving pays the vendor master account. The account printed on the invoice is never used. Confirm a bank change with the vendor by phone, on the number we hold."
    />
  );
}

function LineFinding({ item, issue }: { item: QueueItem; issue: Issue }) {
  const line = item.lines.find((l) => l.number === issue.line) ??
    item.lines.find((l) => l.issues.includes(issue.code));
  if (!line) return <p className="text-body text-ink-2">{issue.message}</p>;
  if (issue.code === "price_mismatch") {
    const delta = Number(line.invoiced_unit_price) - Number(line.po_unit_price ?? 0);
    return (
      <Compare
        oursLabel={`PO price, ${line.description}`}
        theirsLabel="Invoiced price"
        ours={amount(line.po_unit_price)}
        theirs={amount(line.invoiced_unit_price)}
        note={`${delta > 0 ? "+" : ""}${amount(String(delta))} per unit, ${money(
          String(delta * Number(line.invoiced_quantity)),
        )} over ${quantity(line.invoiced_quantity)} units`}
      />
    );
  }
  const limit = issue.code === "quantity_exceeds_po" ? line.ordered_quantity : line.received_quantity;
  return (
    <Compare
      oursLabel={`${issue.code === "quantity_exceeds_po" ? "Ordered" : "Received"}, ${line.description}`}
      theirsLabel="Invoiced"
      ours={quantity(limit)}
      theirs={quantity(line.invoiced_quantity)}
      note={`Ordered ${quantity(line.ordered_quantity)}, received ${quantity(line.received_quantity)}`}
    />
  );
}

function TaxFinding({ item }: { item: QueueItem }) {
  return (
    <Compare
      oursLabel="11% VAT on the subtotal"
      theirsLabel="Tax on the invoice"
      ours={amount(item.expected_tax)}
      theirs={amount(item.tax)}
      note={`Subtotal ${money(item.subtotal)}`}
    />
  );
}

function TermsFinding({ item }: { item: QueueItem }) {
  const printed =
    item.terms_days ??
    (item.invoice_date && item.due_date
      ? Math.round((Date.parse(item.due_date) - Date.parse(item.invoice_date)) / 86_400_000)
      : null);
  return (
    <Compare
      oursLabel="Agreed terms on file"
      theirsLabel="Invoice asks for"
      ours={item.vendor.terms_days == null ? "–" : `${item.vendor.terms_days} days`}
      theirs={printed == null ? "–" : `${printed} days`}
      note={`Invoice date ${date(item.invoice_date)}, due ${date(item.due_date)}`}
    />
  );
}

function DuplicateFinding({ item }: { item: QueueItem }) {
  const cited = item.diagnoses.find((d) => d.evidence.some((e) => e.kind === "ledger_invoice"));
  const paid = cited?.evidence.find((e) => e.kind === "ledger_invoice");
  return (
    <Compare
      oursLabel={EVIDENCE_KIND.ledger_invoice}
      theirsLabel="This invoice"
      ours={paid?.ref ?? "In the ledger"}
      theirs={item.invoice_number ?? "–"}
      note={
        cited?.evidence_checked
          ? "The paid invoice was cited by the investigation and confirmed in the ledger by code."
          : "Found by the duplicate check: same vendor, a close number and the same total."
      }
    />
  );
}
