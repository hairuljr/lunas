import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useAnswer, useQueue } from "./api/client";
import { Detail } from "./Detail";
import { amount, HELD_GROUP, headline, isTyping } from "./format";
import type { Answer, QueueItem } from "./types";

// "decided" (the code approved or rejected on its own) never reaches the queue.
type View = Exclude<QueueItem["status"], "decided">;
type Theme = "system" | "light" | "dark";

const VIEWS: { name: View; label: string }[] = [
  { name: "waiting", label: "Waiting" },
  { name: "answered", label: "Answered" },
  { name: "held", label: "Held" },
];
const ANSWERED_LABEL: Record<Answer, string> = { approve: "Approved", hold: "On hold", reject: "Rejected" };
// Not signed in yet: the API takes the approver from the request (see CLAUDE.md).
const APPROVER = "finance.reviewer";
const NO_ITEMS: QueueItem[] = [];

export default function App() {
  const queue = useQueue();
  const answering = useAnswer();
  const items = queue.data ?? NO_ITEMS;
  const [view, setView] = useState<View>("waiting");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [showDetail, setShowDetail] = useState(false); // narrow screens: list or detail
  const [theme, setTheme] = useTheme();
  const list = useRef<HTMLUListElement>(null);

  const counts = useMemo(
    () => Object.fromEntries(VIEWS.map(({ name }) => [name, items.filter((i) => i.status === name).length])),
    [items],
  );
  const shown = useMemo(() => {
    const words = query.trim().toLowerCase();
    const matching = items.filter(
      (i) =>
        i.status === view &&
        [i.vendor.name, i.invoice_number, i.po_number, i.vendor.vendor_id].some((field) =>
          field?.toLowerCase().includes(words),
        ),
    );
    // Held: the ones that need the reviewer first, in the order the list draws them.
    const rank = (i: QueueItem) => (i.held_group ? HELD_GROUP[i.held_group].rank : 0);
    return view === "held" ? [...matching].sort((a, b) => rank(a) - rank(b)) : matching;
  }, [items, view, query]);
  // The selection survives an answer (the invoice leaves "waiting" but stays on screen);
  // switching tabs clears it.
  const current = items.find((i) => i.id === selected) ?? shown[0];

  const select = useCallback((id: string) => {
    setSelected(id);
    setShowDetail(true);
  }, []);

  // J / K or arrow keys move through the queue, from anywhere but a text field. One
  // listener for the page's life; it reads the latest list through a ref.
  const position = useRef({ shown, current });
  position.current = { shown, current };
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (isTyping(event)) {
        if (event.key === "Escape" && event.target instanceof HTMLInputElement) event.target.blur();
        return;
      }
      const { shown, current } = position.current;
      const step = { j: 1, arrowdown: 1, k: -1, arrowup: -1 }[event.key.toLowerCase()];
      if (step && shown.length) {
        event.preventDefault();
        const index = Math.max(0, shown.findIndex((i) => i.id === current?.id));
        const next = shown[Math.min(shown.length - 1, Math.max(0, index + step))];
        setSelected(next.id);
        list.current?.querySelector(`[data-id="${CSS.escape(next.id)}"]`)?.scrollIntoView({ block: "nearest" });
      } else if (event.key === "/") {
        event.preventDefault();
        document.getElementById("search")?.focus();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const { mutate } = answering;
  const answer = useCallback(
    (decision: Answer) => {
      if (!current) return;
      setSelected(current.id);
      mutate({ id: current.id, decision, approver: APPROVER });
    },
    [current, mutate],
  );

  return (
    <div className="flex h-full flex-col">
      <header className="flex h-12 shrink-0 items-center justify-between gap-4 border-b border-rule bg-surface px-4">
        <div className="flex items-baseline gap-3">
          <span className="text-section font-semibold tracking-tight">lunas</span>
          <span className="text-body text-ink-2 max-sm:hidden">Accounts payable review</span>
        </div>
        <div className="flex items-center gap-3">
          <span className="text-meta text-ink-3 max-sm:hidden">Reviewing as {APPROVER}</span>
          <button
            type="button"
            onClick={() => setTheme(theme === "dark" ? "light" : theme === "light" ? "system" : "dark")}
            className="rounded-md border border-rule px-2 py-1 text-meta text-ink-2 hover:bg-raised"
            title="Switch theme"
          >
            {theme === "system" ? "System theme" : theme === "dark" ? "Dark" : "Light"}
          </button>
        </div>
      </header>

      <div className="flex min-h-0 flex-1">
        <nav
          aria-label="Review queue"
          className={`flex w-full shrink-0 flex-col border-r border-rule bg-surface md:w-[22rem] ${
            showDetail ? "max-md:hidden" : ""
          }`}
        >
          <div className="space-y-3 border-b border-rule p-3">
            <div className="grid grid-cols-3 gap-1 rounded-md bg-raised p-1" role="tablist">
              {VIEWS.map(({ name, label }) => (
                <button
                  key={name}
                  type="button"
                  role="tab"
                  aria-selected={view === name}
                  onClick={() => {
                    setView(name);
                    setSelected(null);
                  }}
                  className={`flex items-center justify-between gap-1 rounded px-2 py-1.5 text-meta ${
                    view === name ? "bg-surface font-semibold shadow-[0_0_0_1px_var(--rule)]" : "text-ink-2 hover:text-ink"
                  }`}
                >
                  <span className="truncate">{label}</span>
                  <span className="num text-ink-3">{counts[name]}</span>
                </button>
              ))}
            </div>
            <label className="block">
              <span className="mb-1 block text-meta text-ink-2 max-md:sr-only">Search the queue</span>
              <span className="relative block">
              <svg aria-hidden viewBox="0 0 16 16" className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-ink-3">
                <circle cx="7" cy="7" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
                <path d="m10.5 10.5 3 3" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
              <input
                id="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Vendor, invoice or PO"
                className="w-full rounded-md border border-rule bg-paper py-1.5 pl-8 pr-8 text-body placeholder:text-ink-3 focus:border-accent focus:outline-none"
              />
              <kbd className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 rounded border border-rule px-1 text-meta text-ink-3 max-md:hidden">
                /
              </kbd>
              </span>
            </label>
          </div>

          <ul ref={list} className="min-h-0 flex-1 overflow-y-auto">
            {shown.map((item, index) => {
              const done = item.answer?.decision;
              const active = item.id === current?.id;
              const group = item.held_group;
              const startsGroup = !!group && (index === 0 || shown[index - 1].held_group !== group);
              return (
                <li key={item.id} data-id={item.id}>
                  {startsGroup && (
                    <p className="sticky top-0 z-10 border-b border-rule bg-raised px-3 py-1.5 text-meta font-semibold text-ink-2">
                      {HELD_GROUP[group!].title}
                    </p>
                  )}
                  <button
                    type="button"
                    onClick={() => select(item.id)}
                    aria-current={active ? "true" : undefined}
                    className={`block w-full border-b border-l-2 border-b-rule px-3 py-2.5 text-left ${
                      active ? "border-l-accent bg-accent-soft" : "border-l-transparent hover:bg-raised"
                    }`}
                  >
                    <span className="flex items-baseline justify-between gap-3">
                      <span className="truncate font-semibold">{item.vendor.name}</span>
                      <span className="num shrink-0 text-table">{amount(item.total)}</span>
                    </span>
                    <span className="mt-0.5 flex items-baseline justify-between gap-3 text-meta text-ink-3">
                      <span className="truncate">
                        {done ? `${ANSWERED_LABEL[done]}, ${headline(item).toLowerCase()}` : headline(item)}
                        {item.flags.length > 0 && !done && <span className="text-diff-ink">, flagged</span>}
                      </span>
                      <span className="num shrink-0">{item.invoice_number}</span>
                    </span>
                  </button>
                </li>
              );
            })}
            {queue.isPending && <QueueSkeleton />}
            {queue.isError && (
              <li className="px-4 py-10 text-center" role="alert">
                <p className="font-semibold">The queue did not load</p>
                <p className="mt-1 text-meta text-ink-3">Check that the API is running (uv run lunas serve).</p>
                <button type="button" onClick={() => queue.refetch()} className="mt-3 text-body font-semibold text-accent">
                  Load the queue again
                </button>
              </li>
            )}
            {queue.isSuccess && shown.length === 0 && (
              <li className="px-4 py-10 text-center">
                <p className="font-semibold">{query ? "No invoice matches" : EMPTY[view].title}</p>
                <p className="mt-1 text-meta text-ink-3">
                  {query ? "Search by vendor name, invoice number or PO number." : EMPTY[view].body}
                </p>
                {query && (
                  <button type="button" onClick={() => setQuery("")} className="mt-3 text-body font-semibold text-accent">
                    Clear search
                  </button>
                )}
              </li>
            )}
          </ul>
          <p className="border-t border-rule px-3 py-2 text-meta text-ink-3 max-md:hidden">
            <kbd>J</kbd> <kbd>K</kbd> to move, <kbd>A</kbd> approve, <kbd>H</kbd> hold, <kbd>R</kbd> reject
          </p>
        </nav>

        <main className={`min-w-0 flex-1 ${showDetail ? "" : "max-md:hidden"}`}>
          {current ? (
            <Detail
              item={current}
              saving={answering.isPending && answering.variables?.id === current.id}
              error={answering.isError && answering.variables?.id === current.id ? answering.error.message : null}
              onAnswer={answer}
              onBack={() => setShowDetail(false)}
            />
          ) : (
            <div className="grid h-full place-items-center text-ink-3">
              {queue.isPending ? "" : "Select an invoice"}
            </div>
          )}
        </main>
      </div>
    </div>
  );
}

const EMPTY: Record<View, { title: string; body: string }> = {
  waiting: { title: "Nothing waits for you", body: "Escalated invoices appear here as `lunas run` processes them." },
  answered: { title: "No answers yet", body: "Invoices you approve, hold or reject move here." },
  held: { title: "Nothing is held", body: "Invoices the checks hold for the vendor to fix appear here." },
};

/** Shown while the queue loads (over a second on a cold start). */
function QueueSkeleton() {
  return (
    <>
      {Array.from({ length: 6 }, (_, index) => (
        <li key={index} className="border-b border-rule px-3 py-3" aria-hidden>
          <div className="h-3.5 w-2/3 rounded bg-raised" />
          <div className="mt-2 h-3 w-1/3 rounded bg-raised" />
        </li>
      ))}
    </>
  );
}

function useTheme(): [Theme, (theme: Theme) => void] {
  const [theme, setTheme] = useState<Theme>(() => {
    try {
      return (localStorage.getItem("theme") as Theme) || "system";
    } catch {
      return "system";
    }
  });
  useEffect(() => {
    const root = document.documentElement;
    if (theme === "system") root.removeAttribute("data-theme");
    else root.setAttribute("data-theme", theme);
    try {
      localStorage.setItem("theme", theme);
    } catch {
      // private mode: the choice lasts for this page only
    }
  }, [theme]);
  return [theme, setTheme];
}
