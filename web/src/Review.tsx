import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { call, count, type Data, type Finding, type Invoice, type Me, money, type Place } from "./api";

const FIELDS: [keyof Data, string, string][] = [
  ["supplier", "Supplier", "text"],
  ["invoice_number", "Invoice number", "text"],
  ["po_number", "Order number", "text"],
  ["invoice_date", "Date", "date"],
  ["due_date", "Due", "date"],
  ["bank_account", "Bank account", "text"],
  ["subtotal", "Before tax", "number"],
  ["tax", "Tax", "number"],
  ["total", "Total", "number"],
];

/** Where on the page each kind of finding shows. */
const FIELD_OF: Record<string, string> = {
  duplicate: "invoice_number",
  possible_duplicate: "total",
  bank_changed: "bank_account",
  extra_charge: "shipping",
  no_order: "po_number",
  wrong_supplier: "supplier",
};
const CELL_OF: Record<string, string> = { price: "unit_price", not_received: "quantity", already_billed: "quantity" };

function placeOf(f: Finding): string | null {
  return f.line === null ? (FIELD_OF[f.kind] ?? null) : `lines.${f.line}.${CELL_OF[f.kind] ?? "description"}`;
}

function nameOf(field: string): string {
  if (field.startsWith("lines")) return "charges";
  return FIELDS.find(([f]) => f === field)?.[1].toLowerCase() ?? field.replace("_", " ");
}

type Point = (field: string | null) => void;
const pointing = (point: Point, field: string | null) => ({
  onMouseEnter: () => point(field),
  onMouseLeave: () => point(null),
});

interface Change {
  what: string;
  method?: string;
  body: object;
}

export function Review({ id, me }: { id: number; me: Me }) {
  const client = useQueryClient();
  const [spot, point] = useState<string | null>(null);
  const query = useQuery({
    queryKey: ["invoice", id],
    queryFn: () => call<Invoice>(`/invoices/${id}`),
    refetchInterval: (q) => (q.state.data?.state === "waiting" ? 700 : false),
  });
  const act = useMutation({
    mutationFn: ({ what, method = "POST", body }: Change) =>
      call(`/invoices/${id}${what}`, method, { version: query.data!.version, ...body }),
    onSettled: () => client.invalidateQueries(),
  });
  const v = query.data;
  if (!v) return <div className="review" />;
  const error = act.error?.message;
  return (
    <div className="review">
      <Paper v={v} spot={spot ? v.places?.[spot] : undefined} />
      <div className="facts">
        {v.state === "waiting" && <p className="card">Reading the invoice…</p>}
        {v.state === "unreadable" && <p className="card bad">{v.problem}</p>}
        {v.data && v.match && (
          <>
            <Decision key={v.version} v={v} me={me} busy={act.isPending} act={act.mutate} />
            {error && (
              <p className="card error" role="alert">
                {error}
              </p>
            )}
            <Findings v={v} point={point} busy={act.isPending} act={act.mutate} />
            <Lines v={v} point={point} />
            <Fields
              key={`fields-${v.version}`}
              v={v}
              point={point}
              busy={act.isPending}
              save={(data) => act.mutate({ what: "", method: "PUT", body: { data } })}
            />
          </>
        )}
        <History v={v} />
      </div>
    </div>
  );
}

function Paper({ v, spot }: { v: Invoice; spot: Place | undefined }) {
  const mark = useRef<HTMLDivElement>(null);
  useEffect(() => {
    mark.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [spot]);
  // Once a photo has been read it is shown straightened, so ask for the picture again.
  const ready = v.state === "waiting" ? 0 : 1;
  const [loaded, setLoaded] = useState<Record<string, boolean>>({});
  return (
    <div className="paper">
      {Array.from({ length: v.pages }, (_, n) => (
        <div key={`${n}-${ready}`} className="page">
          <img
            src={`/api/invoices/${v.id}/pages/${n}?ready=${ready}`}
            alt={`Page ${n + 1} of ${v.file_name}`}
            onLoad={() => setLoaded((x) => ({ ...x, [`${n}-${ready}`]: true }))}
          />
          {spot?.page === n && loaded[`${n}-${ready}`] && (
            <div
              ref={mark}
              className="mark"
              style={{
                left: `${spot.box[0] * 100}%`,
                top: `${spot.box[1] * 100}%`,
                width: `${(spot.box[2] - spot.box[0]) * 100}%`,
                height: `${(spot.box[3] - spot.box[1]) * 100}%`,
              }}
            />
          )}
        </div>
      ))}
    </div>
  );
}

interface Parts {
  v: Invoice;
  busy: boolean;
  act: (change: Change) => void;
}

function Decision({ v, me, busy, act }: Parts & { me: Me }) {
  const [asking, setAsking] = useState<"owed" | "all" | "reject" | null>(null);
  const [reason, setReason] = useState("");
  const data = v.data!;
  const found = v.match!;
  const cash = (x: string | null) => money(x, data.currency);
  if (v.state !== "review") {
    return (
      <section className="card">
        <h1>{v.state === "approved" ? `Approved: pay ${cash(v.payable)}` : "Rejected"}</h1>
        {v.state === "approved" && Number(v.payable) < Number(data.total) && (
          <p className="soft">They asked for {cash(data.total)}.</p>
        )}
      </section>
    );
  }
  const over = Number(found.overcharged) > 0;
  const none = Number(found.payable) <= 0;
  const unclear = found.findings.length > 0 || !!v.doubts?.length;
  const title = none
    ? "Don't pay this"
    : over
      ? `You owe ${cash(found.payable)}`
      : unclear
        ? "Check this before paying"
        : "Matches the order";
  return (
    <section className="card decision">
      <h1>{title}</h1>
      <p className="soft">
        They asked for {cash(data.total)}
        {over && !none && `, which is ${cash(found.overcharged)} too much`}.
      </p>
      {me.role === "clerk" ? (
        <p>You can correct what was read. An approver decides what to pay.</p>
      ) : asking ? (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            act(
              asking === "reject"
                ? { what: "/reject", body: { reason } }
                : { what: "/approve", body: { pay: asking, reason } },
            );
          }}
        >
          <label>
            Why? <input value={reason} onChange={(e) => setReason(e.target.value)} minLength={5} required autoFocus />
          </label>
          <button className="main" disabled={busy}>
            {asking === "reject" ? "Reject" : `Approve ${cash(asking === "all" ? data.total : found.payable)}`}
          </button>
          <button type="button" className="plain" onClick={() => setAsking(null)}>
            Cancel
          </button>
        </form>
      ) : (
        <div className="actions">
          {!none && (
            <button
              className="main"
              disabled={busy}
              onClick={() =>
                v.needs_reason ? setAsking("owed") : act({ what: "/approve", body: { pay: "owed", reason: "" } })
              }
            >
              Approve {cash(found.payable)}
            </button>
          )}
          {over && !none && (
            <button className="second" onClick={() => setAsking("all")}>
              Pay it all
            </button>
          )}
          <button className="second" onClick={() => setAsking("reject")}>
            Reject
          </button>
        </div>
      )}
    </section>
  );
}

function Findings({ v, point, busy, act }: Parts & { point: Point }) {
  const found = v.match!.findings;
  if (!found.length && !v.doubts?.length) return null;
  const ask = v.state === "review" && found.some((f) => f.kind !== "bank_changed" && f.kind !== "unsure_match");
  return (
    <section className="card">
      <h2>What we found</h2>
      <ul className="findings">
        {found.map((f, n) => (
          <li key={n} {...pointing(point, placeOf(f))}>
            <span>{f.message}</span>
            {Number(f.amount) > 0 && <b className="n">{money(f.amount, v.data!.currency)}</b>}
            {f.kind === "unsure_match" && v.state === "review" && (
              <button
                className="second"
                disabled={busy}
                onClick={() => act({ what: "/same-item", body: { line: f.line, order_line: f.order_line } })}
              >
                Yes, and remember it
              </button>
            )}
          </li>
        ))}
        {v.doubts?.map((d) => (
          <li key={d.field} {...pointing(point, d.field)}>
            <span>
              Check the {nameOf(d.field)}: {d.why}.
            </span>
          </li>
        ))}
      </ul>
      {ask && <Letter id={v.id} />}
    </section>
  );
}

function Letter({ id }: { id: number }) {
  const write = useMutation({
    mutationFn: () => call<{ to: string | null; subject: string; body: string }>(`/invoices/${id}/letter`, "POST"),
  });
  const x = write.data;
  if (!x) {
    return (
      <>
        <button className="second" disabled={write.isPending} onClick={() => write.mutate()}>
          Write to the supplier
        </button>
        {write.error && <p className="error">{write.error.message}</p>}
      </>
    );
  }
  const link = `mailto:${x.to ?? ""}?subject=${encodeURIComponent(x.subject)}&body=${encodeURIComponent(x.body)}`;
  return (
    <div className="letter">
      <b>{x.subject}</b>
      <pre>{x.body}</pre>
      <a className="second" href={link}>
        Open in my email
      </a>
    </div>
  );
}

function Lines({ v, point }: { v: Invoice; point: Point }) {
  const data = v.data!;
  const found = v.match!;
  return (
    <section className="card">
      <h2>Charges {v.order_number && <span className="soft">against {v.order_number}</span>}</h2>
      <div className="scroll">
        <table>
          <thead>
            <tr>
              <th>Item</th>
              <th className="n">Billed</th>
              <th className="n">Arrived</th>
              <th className="n">Price</th>
              <th className="n">Agreed</th>
              <th className="n">Amount</th>
            </tr>
          </thead>
          <tbody>
            {data.lines.map((l, n) => {
              const want = v.order_lines.find((o) => o.id === found.pairs[n]);
              const tone = (kind: string) =>
                found.findings.some((f) => f.line === n && f.kind === kind) ? "n bad" : "n";
              return (
                <tr key={n} {...pointing(point, `lines.${n}.description`)}>
                  <td>{l.description}</td>
                  <td className={tone("already_billed")}>{count(l.quantity)}</td>
                  <td className={tone("not_received")}>{want ? count(want.received) : "–"}</td>
                  <td className={tone("price")}>{money(l.unit_price, data.currency)}</td>
                  <td className="n">{want ? money(want.unit_price, data.currency) : "–"}</td>
                  <td className="n">{money(l.amount, data.currency)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

interface FieldsProps {
  v: Invoice;
  point: Point;
  busy: boolean;
  save: (data: Data) => void;
}

function Fields({ v, point, busy, save }: FieldsProps) {
  const [data, setData] = useState(v.data!);
  const changed = JSON.stringify(data) !== JSON.stringify(v.data);
  return (
    <section className="card">
      <h2>What the AI read</h2>
      <form
        className="fields"
        onSubmit={(e) => {
          e.preventDefault();
          save(data);
        }}
      >
        {FIELDS.map(([field, name, type]) => (
          <label key={field} {...pointing(point, field)}>
            {name}
            <input
              type={type}
              step="0.01"
              disabled={v.state !== "review"}
              required={field === "tax"}
              value={(data[field] as string | null) ?? ""}
              onFocus={() => point(field)}
              onBlur={() => point(null)}
              onChange={(e) => setData({ ...data, [field]: e.target.value || null })}
            />
          </label>
        ))}
        {changed && (
          <button className="main" disabled={busy}>
            Save and check again
          </button>
        )}
      </form>
    </section>
  );
}

const DID: Record<string, string> = {
  added: "sent this in",
  corrected: "corrected it",
  matched: "confirmed an item",
  approved: "approved",
  rejected: "rejected it",
};

function History({ v }: { v: Invoice }) {
  return (
    <section className="card">
      <h2>History</h2>
      <ol className="history">
        {v.events.map((e, n) => (
          <li key={n}>
            {e.person && `${e.person} ${DID[e.what] ?? e.what}`}
            {!e.person && (e.what === "read" ? "Read and checked" : "Could not be read")}
            {e.what === "approved" && ` ${money(String(e.detail.amount), v.data?.currency ?? null)}`}
            {e.person && typeof e.detail.reason === "string" && `: “${e.detail.reason}”`}
            <time className="soft" dateTime={e.at}>
              {new Date(e.at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}
            </time>
          </li>
        ))}
      </ol>
    </section>
  );
}
