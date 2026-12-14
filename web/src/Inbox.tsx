import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { call, type Me, money, type Row } from "./api";
import { Review } from "./Review";

// The most urgent first, for an invoice with several problems.
const PROBLEMS: [string, string][] = [
  ["bank_changed", "New bank account"],
  ["duplicate", "Duplicate"],
  ["not_received", "Not all arrived"],
  ["already_billed", "Billed twice"],
  ["price", "Price too high"],
  ["not_ordered", "Not ordered"],
  ["extra_charge", "Extra charge"],
  ["wrong_supplier", "Wrong supplier"],
  ["wrong_currency", "Wrong currency"],
  ["no_order", "No order"],
  ["possible_duplicate", "Maybe a duplicate"],
  ["unsure_match", "Is it the same item?"],
];

function status(r: Row): { text: string; tone: "bad" | "good" | "soft" } {
  if (r.state === "waiting") return { text: "Reading…", tone: "soft" };
  if (r.state === "unreadable") return { text: "Couldn't read it", tone: "bad" };
  if (r.state === "approved") return { text: "Approved", tone: "soft" };
  if (r.state === "rejected") return { text: "Rejected", tone: "soft" };
  const kinds = r.kinds ?? [];
  const worst = PROBLEMS.find(([kind]) => kinds.includes(kind));
  if (worst) return { text: worst[1] + (kinds.length > 1 ? ` +${kinds.length - 1}` : ""), tone: "bad" };
  return r.doubts ? { text: "Doesn't add up", tone: "bad" } : { text: "Matches", tone: "good" };
}

const closed = (r: Row) => r.state === "approved" || r.state === "rejected";
const GROUPS: [string, (r: Row) => boolean][] = [
  ["Needs a look", (r) => !closed(r) && status(r).tone !== "good"],
  ["Ready to approve", (r) => !closed(r) && status(r).tone === "good"],
  ["Done", closed],
];

export function Inbox({ me }: { me: Me }) {
  const client = useQueryClient();
  const [open, setOpen] = useState<number | null>(null);
  const rows = useQuery({
    queryKey: ["invoices"],
    queryFn: () => call<Row[]>("/invoices"),
    refetchInterval: (q) => (q.state.data?.some((r) => r.state === "waiting") ? 1000 : false),
  });
  const add = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: FormData }) => call<{ id: number }>(path, "POST", body),
    onSuccess: ({ id }) => {
      setOpen(id);
      void client.invalidateQueries({ queryKey: ["invoices"] });
    },
  });
  const send = (file: File | undefined) => {
    if (!file) return;
    const body = new FormData();
    body.append("file", file);
    add.mutate({ path: "/invoices", body });
  };
  const list = rows.data ?? [];
  const shown = open ?? list.find(GROUPS[0]![1])?.id ?? list[0]?.id ?? null;
  const here = new Set(list.map((r) => r.file_name));
  return (
    <main className="inbox">
      <aside aria-label="Invoices">
        <Saved rows={list} />
        {GROUPS.map(([title, keep]) => {
          const group = list.filter(keep);
          if (!group.length) return null;
          return (
            <section key={title}>
              <h2>
                {title} <span className="soft">{group.length}</span>
              </h2>
              {group.map((r) => {
                const s = status(r);
                return (
                  <button
                    key={r.id}
                    className="row"
                    aria-current={r.id === shown ? "true" : undefined}
                    onClick={() => setOpen(r.id)}
                  >
                    <span>{r.supplier ?? r.file_name}</span>
                    <span className="n">{r.total ? money(r.total, r.currency) : ""}</span>
                    <small>{r.number ?? ""}</small>
                    <small className={s.tone}>{s.text}</small>
                  </button>
                );
              })}
            </section>
          );
        })}
        <section className="add">
          <h2>{me.demo ? "Send in another" : "Add an invoice"}</h2>
          {me.demo ? (
            me.samples
              .filter((s) => !here.has(s.name))
              .map((s) => (
                <button
                  key={s.name}
                  className="second"
                  disabled={add.isPending}
                  onClick={() => add.mutate({ path: `/samples/${s.name}` })}
                >
                  {s.about}
                </button>
              ))
          ) : (
            <label className="second">
              Choose a PDF or photo
              <input
                type="file"
                accept="application/pdf,image/png,image/jpeg"
                onChange={(e) => send(e.target.files?.[0])}
              />
            </label>
          )}
          {add.error && (
            <p className="error" role="alert">
              {add.error.message}
            </p>
          )}
        </section>
      </aside>
      {shown !== null && <Review key={`${shown}-${me.id}`} id={shown} me={me} />}
    </main>
  );
}

/** Money not owed: on open invoices, and on approved ones where we paid less than asked. */
function Saved({ rows }: { rows: Row[] }) {
  const sums: Record<string, number> = {};
  for (const r of rows) {
    const cut = r.state === "approved" ? Number(r.total) - Number(r.payable) : r.state === "review" ? Number(r.overcharged) : 0;
    if (cut > 0) sums[r.currency ?? ""] = (sums[r.currency ?? ""] ?? 0) + cut;
  }
  const parts = Object.entries(sums);
  if (!parts.length) return null;
  return (
    <p className="saved">
      <b>{parts.map(([c, v]) => money(String(v), c || null)).join(" + ")}</b> billed but not owed
    </p>
  );
}
