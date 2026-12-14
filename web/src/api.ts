// Amounts arrive as text so they keep every cent, and are only turned into numbers to show them.
export type Money = string | null;

export interface Me {
  id: number;
  name: string;
  role: "clerk" | "approver" | "manager";
  company_name: string;
  demo: boolean;
  samples: { name: string; about: string }[];
}

export type State = "waiting" | "unreadable" | "review" | "approved" | "rejected";

export interface Row {
  id: number;
  state: State;
  file_name: string;
  supplier: string | null;
  number: string | null;
  currency: string | null;
  total: Money;
  payable: Money;
  overcharged: Money;
  doubts: number;
  kinds: string[] | null;
}

export interface Line {
  code: string | null;
  description: string;
  quantity: Money;
  unit_price: Money;
  amount: string;
}

export interface Data {
  document_type: string;
  supplier: string | null;
  invoice_number: string | null;
  po_number: string | null;
  invoice_date: string | null;
  due_date: string | null;
  currency: string | null;
  bank_account: string | null;
  subtotal: Money;
  discount: string;
  shipping: string;
  tax: string;
  total: Money;
  lines: Line[];
}

export interface Finding {
  kind: string;
  message: string;
  line: number | null;
  order_line: number | null;
  amount: string;
}

export interface OrderLine {
  id: number;
  code: string | null;
  description: string;
  quantity: string;
  unit_price: string;
  received: string;
  billed: string;
}

export interface Place {
  page: number;
  box: [number, number, number, number];
}

export interface Invoice {
  id: number;
  state: State;
  version: number;
  pages: number;
  file_name: string;
  problem: string | null;
  data: Data | null;
  match: { findings: Finding[]; pairs: Record<string, number>; overcharged: string; payable: Money } | null;
  payable: Money;
  order_number: string | null;
  order_lines: OrderLine[];
  places?: Record<string, Place>;
  doubts?: { field: string; why: string }[];
  needs_reason?: boolean;
  events: { what: string; detail: Record<string, unknown>; at: string; person: string | null }[];
}

export interface Order {
  id: number;
  number: string;
  supplier: string;
  currency: string;
  lines: OrderLine[];
}

export class ApiError extends Error {
  readonly status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export async function call<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const form = body instanceof FormData;
  const response = await fetch(`/api${path}`, {
    method,
    headers: body && !form ? { "content-type": "application/json" } : {},
    body: form ? body : body ? JSON.stringify(body) : null,
  });
  if (!response.ok) {
    const detail = await response.json().then((x) => x.detail, () => null);
    throw new ApiError(typeof detail === "string" ? detail : "That didn't work. Try again.", response.status);
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export function money(value: Money, currency: string | null): string {
  if (value === null) return "–";
  const options = currency ? { style: "currency" as const, currency } : { minimumFractionDigits: 2 };
  return new Intl.NumberFormat("en-US", options).format(Number(value));
}

export const count = (value: Money): string => (value === null ? "" : String(Number(value)));
