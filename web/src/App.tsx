import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { call, count, type Me, money, type Order } from "./api";
import { Inbox } from "./Inbox";

const ROLES = { clerk: "Maya, clerk", approver: "Tom, approver", manager: "Priya, manager" };

export function App() {
  const client = useQueryClient();
  const me = useQuery({ queryKey: ["me"], queryFn: () => call<Me>("/me"), staleTime: Infinity });
  const [tab, setTab] = useState<"invoices" | "orders">("invoices");
  const change = useMutation({
    mutationFn: (path: string) => call(path, "POST"),
    onSuccess: () => client.resetQueries(),
  });
  if (me.isPending) return null;
  if (!me.data) return <Welcome />;
  return (
    <>
      <header className="bar">
        <b>Invoice Matching</b>
        <nav>
          {(["invoices", "orders"] as const).map((t) => (
            <button key={t} className="tab" aria-current={tab === t ? "page" : undefined} onClick={() => setTab(t)}>
              {t === "invoices" ? "Invoices" : "Orders"}
            </button>
          ))}
        </nav>
        <span className="grow" />
        {me.data.demo ? (
          <label className="role">
            You are
            <select value={me.data.role} onChange={(e) => change.mutate(`/demo/${e.target.value}`)}>
              {Object.entries(ROLES).map(([role, label]) => (
                <option key={role} value={role}>
                  {label}
                </option>
              ))}
            </select>
          </label>
        ) : (
          <span className="soft">{me.data.name}</span>
        )}
        <button className="plain" onClick={() => change.mutate("/sign-out")}>
          Leave
        </button>
      </header>
      {tab === "invoices" ? <Inbox me={me.data} /> : <Orders />}
    </>
  );
}

function Welcome() {
  const client = useQueryClient();
  const [form, setForm] = useState(false);
  const enter = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) => call(path, "POST", body),
    onSuccess: () => client.resetQueries(),
  });
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    enter.mutate({ path: "/sign-in", body: Object.fromEntries(new FormData(e.currentTarget)) });
  };
  return (
    <main className="welcome">
      <b>Invoice Matching</b>
      <h1>Check every bill before you pay it</h1>
      <p>
        Suppliers' invoices often don't match what was ordered or delivered. This reads each one, compares it with
        the order and the delivery, and shows you what you really owe.
      </p>
      <button className="main" disabled={enter.isPending} onClick={() => enter.mutate({ path: "/demo" })}>
        {enter.isPending && !form ? "Setting up your copy…" : "Try it with a sample company"}
      </button>
      <p className="soft">No sign-up. You get your own copy, with made-up invoices.</p>
      {form ? (
        <form onSubmit={submit}>
          <label>
            Email <input name="email" type="email" autoComplete="username" required autoFocus />
          </label>
          <label>
            Password <input name="password" type="password" autoComplete="current-password" required />
          </label>
          <button className="second">Sign in</button>
        </form>
      ) : (
        <button className="plain" onClick={() => setForm(true)}>
          I have an account
        </button>
      )}
      {enter.error && (
        <p className="error" role="alert">
          {enter.error.message}
        </p>
      )}
    </main>
  );
}

function Orders() {
  const orders = useQuery({ queryKey: ["orders"], queryFn: () => call<Order[]>("/orders") });
  return (
    <main className="orders">
      <h1>What was ordered, and what arrived</h1>
      {orders.data?.map((o) => (
        <section key={o.id} className="card">
          <h2>
            {o.number} <span className="soft">{o.supplier}</span>
          </h2>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Item</th>
                  <th className="n">Price</th>
                  <th className="n">Ordered</th>
                  <th className="n">Arrived</th>
                  <th className="n">Approved</th>
                </tr>
              </thead>
              <tbody>
                {o.lines.map((l) => (
                  <tr key={l.id}>
                    <td>{l.description}</td>
                    <td className="n">{money(l.unit_price, o.currency)}</td>
                    <td className="n">{count(l.quantity)}</td>
                    <td className={Number(l.received) < Number(l.quantity) ? "n bad" : "n"}>{count(l.received)}</td>
                    <td className="n">{count(l.billed)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ))}
    </main>
  );
}
