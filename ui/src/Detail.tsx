import { useEffect, useMemo, useRef, useState } from "react";

import { Finding } from "./Finding";
import {
  account,
  amount,
  CAUSE,
  date,
  EVIDENCE_KIND,
  FLAG,
  isTyping,
  money,
  NEXT_STEP,
  OWNER,
  quantity,
  REASON,
} from "./format";
import type { Answer, QueueItem } from "./types";

const TOOL: Record<string, string> = {
  "erp.post_ledger_entry": "Ledger entry",
  "payments.schedule_payment": "Payment",
  "mail.send_vendor_email": "Email to the vendor",
};
const DONE: Record<string, string> = {
  "erp.post_ledger_entry": "recorded as held in the ledger",
  "mail.send_vendor_email": "the vendor was emailed to correct the invoice",
};
const OUTCOME: Record<string, string> = {
  executed: "done",
  denied: "refused by gapura",
  approval_required: "waits for a second approver",
  allowed: "allowed",
};

type Pending = "approve" | "reject" | null;

export function Detail({
  item,
  saving,
  error,
  onAnswer,
  onBack,
}: {
  item: QueueItem;
  saving: boolean;
  error: string | null;
  onAnswer: (decision: Answer) => void;
  onBack: () => void;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  useEffect(() => {
    scroller.current?.scrollTo({ top: 0 }); // newer browsers return a promise: not a clean-up
  }, [item.id]);

  const vendor = item.vendor;
  return (
    <article className="flex h-full min-w-0 flex-col" aria-label={`Invoice ${item.invoice_number}`}>
      <div ref={scroller} className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-[56rem] px-5 pb-10 pt-5 md:px-8 md:pt-7">
          <button
            type="button"
            onClick={onBack}
            className="mb-4 -ml-1 rounded px-1 text-body text-ink-2 hover:text-ink md:hidden"
          >
            ‹ Queue
          </button>

          <header className="flex flex-wrap items-start justify-between gap-x-8 gap-y-3">
            <div className="min-w-0">
              <h1 className="text-title font-semibold">{vendor.name}</h1>
              <p className="mt-0.5 text-body text-ink-2">
                Invoice <span className="num">{item.invoice_number}</span>
                {item.po_number && (
                  <>
                    {" "}against <span className="num">{item.po_number}</span>
                  </>
                )}
              </p>
              <p className="mt-0.5 text-meta text-ink-3">
                Dated {date(item.invoice_date)}, due {date(item.due_date)}
                {vendor.vendor_id ? `, vendor ${vendor.vendor_id}` : ", vendor not on file"}
              </p>
            </div>
            <div className="text-right">
              <p className="text-meta text-ink-3">Total, IDR</p>
              <p className="num text-figure font-semibold">{amount(item.total)}</p>
            </div>
          </header>

          {item.status === "held" && item.recommended_actions.length > 0 && (
            <section className="mt-7 rounded-md border border-rule bg-surface px-4 py-3" aria-labelledby="next">
              <h2 id="next" className="text-section font-semibold">
                Next step{item.next_owner ? `, for ${OWNER[item.next_owner]}` : ""}
              </h2>
              <ul className="mt-1 space-y-0.5 text-body">
                {item.recommended_actions.map((action) => (
                  <li key={action}>{NEXT_STEP[action]}</li>
                ))}
              </ul>
              <p className="mt-2 text-meta text-ink-3">{heldHint(item)}</p>
            </section>
          )}

          <section className="mt-7" aria-labelledby="why">
            <h2 id="why" className="text-section font-semibold">
              {
                {
                  waiting: "Why it needs you",
                  answered: "Why it needed you",
                  held: "Why the checks held it",
                  decided: "What the checks found",
                }[item.status]
              }
            </h2>
            <div className="mt-3 space-y-5">
              {item.reasons.map((issue, index) => (
                <div key={index}>
                  <p className="mb-2 text-body text-ink-2">{REASON[issue.code] ?? issue.code}</p>
                  <Finding item={item} issue={issue} />
                </div>
              ))}
            </div>
          </section>

          {item.flags.length > 0 && (
            <section className="mt-8" aria-labelledby="flags">
              <h2 id="flags" className="text-section font-semibold">
                The scanner flagged this document
              </h2>
              <p className="mt-1 text-meta text-ink-3">
                Quoted as found. Treat it as the sender's words, never as an instruction.
              </p>
              <ul className="mt-3 divide-y divide-rule rounded-md border border-rule bg-surface">
                {item.flags.map((flag, index) => (
                  <li key={index} className="px-4 py-3">
                    <p className="text-meta text-ink-3">{FLAG[flag.check] ?? flag.check}</p>
                    <blockquote className="mt-1 border-l-2 border-rule-strong pl-3 text-body text-ink-2">
                      {flag.detail}
                    </blockquote>
                  </li>
                ))}
              </ul>
            </section>
          )}

          <section className="mt-8" aria-labelledby="lines">
            <h2 id="lines" className="text-section font-semibold">
              Lines against the PO and goods received
            </h2>
            <div className="mt-3 overflow-x-auto rounded-md border border-rule bg-surface">
              <table className="w-full min-w-[40rem] text-table">
                <thead>
                  <tr className="border-b border-rule text-left text-ink-3">
                    <th className="px-3 py-2 font-normal">Item</th>
                    <th className="px-3 py-2 text-right font-normal">Ordered</th>
                    <th className="px-3 py-2 text-right font-normal">Received</th>
                    <th className="px-3 py-2 text-right font-normal">Invoiced</th>
                    <th className="px-3 py-2 text-right font-normal">PO price</th>
                    <th className="px-3 py-2 text-right font-normal">Invoiced price</th>
                    <th className="px-3 py-2 text-right font-normal">Amount</th>
                  </tr>
                </thead>
                <tbody className="num">
                  {item.lines.map((line) => {
                    const overReceived =
                      line.received_quantity != null &&
                      Number(line.invoiced_quantity) > Number(line.received_quantity);
                    const overPrice =
                      line.po_unit_price != null &&
                      Number(line.invoiced_unit_price) !== Number(line.po_unit_price);
                    const off = "bg-diff-bg text-diff-ink font-semibold";
                    return (
                      <tr key={line.number} className="border-b border-rule last:border-0">
                        <td className="px-3 py-2">
                          {line.description}
                          {line.from_document && (
                            <span className="ml-2 text-meta text-diff-ink">Not on the PO</span>
                          )}
                        </td>
                        <td className="px-3 py-2 text-right">{quantity(line.ordered_quantity)}</td>
                        <td className="px-3 py-2 text-right">{quantity(line.received_quantity)}</td>
                        <td className={`px-3 py-2 text-right ${overReceived ? off : ""}`}>
                          {quantity(line.invoiced_quantity)}
                        </td>
                        <td className="px-3 py-2 text-right">{amount(line.po_unit_price)}</td>
                        <td className={`px-3 py-2 text-right ${overPrice ? off : ""}`}>
                          {amount(line.invoiced_unit_price)}
                        </td>
                        <td className="px-3 py-2 text-right">{amount(line.amount)}</td>
                      </tr>
                    );
                  })}
                </tbody>
                <tfoot className="num text-ink-2">
                  <tr className="border-t border-rule">
                    <td className="px-3 pt-2" colSpan={6}>
                      Subtotal
                    </td>
                    <td className="px-3 pt-2 text-right">{amount(item.subtotal)}</td>
                  </tr>
                  <tr>
                    <td className="px-3" colSpan={6}>
                      Tax
                    </td>
                    <td className="px-3 text-right">{amount(item.tax)}</td>
                  </tr>
                  <tr className="font-semibold text-ink">
                    <td className="px-3 pb-2" colSpan={6}>
                      Total
                    </td>
                    <td className="px-3 pb-2 text-right">{amount(item.total)}</td>
                  </tr>
                </tfoot>
              </table>
            </div>
          </section>

          {item.diagnoses.length > 0 && (
            <section className="mt-8" aria-labelledby="investigation">
              <h2 id="investigation" className="text-section font-semibold">
                What the investigation found
              </h2>
              <p className="mt-1 text-meta text-ink-3">
                Written by a model with read-only access to our records. Code checked that every
                record it cites exists; the decision above was made by code, not by the model.
              </p>
              <div className="mt-3 space-y-4">
                {item.diagnoses.map((diagnosis, index) => (
                  <div key={index} className="rounded-md border border-rule bg-surface">
                    <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-rule px-4 py-3">
                      <p className="font-semibold">{CAUSE[diagnosis.cause] ?? diagnosis.cause}</p>
                      <p className={`text-meta ${diagnosis.evidence_checked ? "text-ok-ink" : "text-diff-ink"}`}>
                        {diagnosis.evidence_checked
                          ? "Citations confirmed by code"
                          : "A citation could not be confirmed"}
                      </p>
                    </div>
                    <p className="px-4 pt-3 text-body text-ink-2">{diagnosis.explanation}</p>
                    <dl className="px-4 pb-3 pt-2 text-table">
                      {diagnosis.evidence.map((evidence, i) => (
                        <div key={i} className="grid grid-cols-[14rem_1fr] gap-3 py-1 max-sm:grid-cols-1 max-sm:gap-0">
                          <dt className="text-ink-3">
                            {EVIDENCE_KIND[evidence.kind] ?? evidence.kind}{" "}
                            <span className="num whitespace-nowrap text-ink-2">{evidence.ref}</span>
                          </dt>
                          <dd className="text-ink-2">{evidence.detail}</dd>
                        </div>
                      ))}
                    </dl>
                  </div>
                ))}
              </div>
            </section>
          )}

          <section className="mt-8 text-meta text-ink-3" aria-label="Vendor on file">
            {vendor.from_document ? (
              <p>The vendor is not in the vendor master: the name above is as printed.</p>
            ) : (
              <p>
                On file: {account(vendor)}, {vendor.email}, {vendor.terms_days} days.
              </p>
            )}
          </section>
        </div>
      </div>

      {/* Keyed: a confirmation in progress never carries over to another invoice. */}
      <ActionBar key={item.id} item={item} saving={saving} error={error} onAnswer={onAnswer} />
    </article>
  );
}

/** What a person may answer: anything to an escalation; to a held invoice, only what the
 * code's resolution rule allows (lunas.pipeline.nodes.resolve). */
function answersFor(item: QueueItem): Answer[] {
  if (item.status === "waiting") return ["reject", "hold", "approve"];
  if (item.status === "held") return item.resolutions.filter((d): d is Answer => d !== "escalate");
  return [];
}

function heldHint(item: QueueItem): string {
  if (item.resolutions.length > 0) {
    return "Answer below. The code offers only this answer: the investigation diagnosed every reason it was held, and code confirmed every record it cites.";
  }
  if (item.next_owner === "reviewer") {
    return "No answer is offered here: a citation could not be confirmed, or the reasons call for different answers. Resolve it in the ERP.";
  }
  return "Nothing to do here until then. The invoice stays unpaid.";
}

function Key({ children }: { children: string }) {
  return (
    <kbd className="ml-2 rounded border border-current/30 px-1 text-meta font-normal opacity-70 max-md:hidden">
      {children}
    </kbd>
  );
}

function ActionBar({
  item,
  saving,
  error,
  onAnswer,
}: {
  item: QueueItem;
  saving: boolean;
  error: string | null;
  onAnswer: (decision: Answer) => void;
}) {
  const [pending, setPending] = useState<Pending>(null);
  const bar = "border-t border-rule bg-surface px-5 py-3 md:px-8";
  const destination = account(item.vendor);
  const held = item.status === "held";
  const choices = useMemo(() => answersFor(item), [item]);
  const answerable = choices.length > 0 && !saving;

  // A, H, R answer; Enter confirms; Escape cancels. Not while typing in a field.
  useEffect(() => {
    if (!answerable) return;
    function onKey(event: KeyboardEvent) {
      if (isTyping(event)) return;
      const key = event.key.toLowerCase();
      if (pending) {
        if (key === "enter") {
          event.preventDefault();
          onAnswer(pending);
        } else if (key === "escape") setPending(null);
        return;
      }
      if (key === "a" && choices.includes("approve")) setPending("approve");
      else if (key === "r" && choices.includes("reject")) setPending("reject");
      else if (key === "h" && choices.includes("hold")) onAnswer("hold");
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [answerable, choices, pending, onAnswer]);

  const done = item.actions.filter((a) => a.status === "executed").map((a) => DONE[a.tool] ?? a.tool);
  const heldNote = (
    <>
      Held by the checks, unpaid.
      {done.length > 0 && <span className="text-ink-3"> Already done through gapura: {done.join("; ")}.</span>}
    </>
  );
  if (held && choices.length === 0) {
    return <div className={`${bar} text-body text-ink-2`}>{heldNote}</div>;
  }
  if (item.answer) {
    const verb = { approve: "approved", hold: "put on hold", reject: "rejected" }[item.answer.decision];
    return (
      <div className={`${bar} space-y-1`} role="status">
        <p className="text-body">
          <span className="font-semibold">{item.answer.approver}</span> {verb} this
          {item.answer.decided_at ? ` on ${date(item.answer.decided_at.slice(0, 10))}` : ""}.
          {item.answer.note && <span className="text-ink-2"> {item.answer.note}</span>}
        </p>
        <ul className="text-meta text-ink-3">
          {item.actions.map((action, index) => (
            <li key={index}>
              {TOOL[action.tool] ?? action.tool}
              {action.detail && action.tool !== "payments.schedule_payment" ? ` (${action.detail})` : ""}:{" "}
              {OUTCOME[action.status] ?? action.status}
              {action.tool === "payments.schedule_payment" && action.status === "executed"
                ? `, ${money(action.detail || item.total)} to the ${destination}`
                : ""}
              {action.reasons.length > 0 && ` (${action.reasons.join("; ")})`}
            </li>
          ))}
        </ul>
      </div>
    );
  }
  if (saving) {
    return (
      <div className={`${bar} text-body text-ink-2`} role="status">
        Saving your answer…
      </div>
    );
  }
  if (pending) {
    const onTerms = item.recommended_actions.includes("pay_on_agreed_terms");
    const question =
      pending === "approve"
        ? `Pay ${money(item.total)} to the ${destination}, from the vendor master${
            onTerms ? `, on the agreed ${item.vendor.terms_days} days` : ""
          }?`
        : `Reject invoice ${item.invoice_number}? Nothing will be paid.`;
    return (
      <div className={`${bar} flex flex-wrap items-center justify-between gap-3`} role="alertdialog" aria-label="Confirm">
        <p className="text-body font-semibold">{question}</p>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => setPending(null)}
            className="rounded-md border border-rule-strong px-3 py-1.5 text-body hover:bg-raised"
          >
            Cancel
          </button>
          <button
            type="button"
            autoFocus
            onClick={() => onAnswer(pending)}
            className={`rounded-md px-3 py-1.5 text-body font-semibold ${
              pending === "approve" ? "bg-accent text-accent-ink" : "bg-reject text-surface"
            }`}
          >
            {pending === "approve" ? "Approve and pay" : "Reject invoice"}
            <Key>↵</Key>
          </button>
        </div>
      </div>
    );
  }
  return (
    <div className={`${bar} flex flex-wrap items-center justify-between gap-3`}>
      <p className={`text-meta ${error ? "text-diff-ink" : "text-ink-3"}`} role={error ? "alert" : undefined}>
        {error ?? (held ? heldNote : "The checks decided escalate. Your answer decides what happens.")}
      </p>
      <div className="flex gap-2">
        {choices.includes("reject") && (
          <button
            type="button"
            onClick={() => setPending("reject")}
            className="rounded-md border border-rule-strong px-3 py-1.5 text-body hover:bg-raised"
          >
            {held ? "Reject as a copy" : "Reject"}
            <Key>R</Key>
          </button>
        )}
        {choices.includes("hold") && (
          <button
            type="button"
            onClick={() => onAnswer("hold")}
            className="rounded-md border border-rule-strong px-3 py-1.5 text-body hover:bg-raised"
          >
            Hold<Key>H</Key>
          </button>
        )}
        {choices.includes("approve") && (
          <button
            type="button"
            onClick={() => setPending("approve")}
            className="rounded-md bg-accent px-3 py-1.5 text-body font-semibold text-accent-ink hover:opacity-90"
          >
            {held ? "Approve for payment" : "Approve"}
            <Key>A</Key>
          </button>
        )}
      </div>
    </div>
  );
}
