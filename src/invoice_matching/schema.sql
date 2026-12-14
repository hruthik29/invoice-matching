-- Every table carries its company, and row level security keeps companies apart even if a query forgets to.

create table company (
  id bigint generated always as identity primary key,
  name text not null,
  approval_limit numeric(14,2) not null default 1000,  -- above this, only a manager can approve
  demo boolean not null default false,
  created timestamptz not null default now()
);

create table person (
  id bigint generated always as identity primary key,
  company bigint not null references company on delete cascade,
  name text not null,
  email text not null unique,
  role text not null check (role in ('clerk', 'approver', 'manager')),
  password text not null
);

create table session (
  token bytea primary key,  -- a hash, so a leaked table can't be used to sign in
  person bigint not null references person on delete cascade,
  expires timestamptz not null
);

create table supplier (
  id bigint generated always as identity primary key,
  company bigint not null references company on delete cascade,
  name text not null,
  email text,
  bank_account text,
  unique (company, name)
);

create table purchase_order (
  id bigint generated always as identity primary key,
  company bigint not null references company on delete cascade,
  supplier bigint not null references supplier,
  number text not null,
  currency char(3) not null,
  shipping numeric(14,2) not null default 0,
  unique (company, number)
);

create table order_line (
  id bigint generated always as identity primary key,
  company bigint not null references company on delete cascade,
  purchase_order bigint not null references purchase_order on delete cascade,
  code text,
  description text not null,
  quantity numeric(14,3) not null check (quantity > 0),
  unit_price numeric(14,4) not null check (unit_price >= 0),
  received numeric(14,3) not null default 0 check (received >= 0)
);

create table invoice (
  id bigint generated always as identity primary key,
  company bigint not null references company on delete cascade,
  state text not null default 'waiting'
    check (state in ('waiting', 'unreadable', 'review', 'approved', 'rejected')),
  file_name text not null,
  file bytea not null,
  sha256 text not null,
  pages int not null default 1,
  turns double precision[] not null default '{}',
  reading jsonb,          -- exactly what was read, never changed
  data jsonb,             -- the same with any corrections
  match jsonb,
  supplier bigint references supplier,
  purchase_order bigint references purchase_order,
  number_key text,        -- INV-00042 and inv 42 share a key
  total numeric(14,2),
  payable numeric(14,2),  -- agreed at approval
  edited_by bigint references person,
  version int not null default 1,
  problem text,
  created timestamptz not null default now(),
  unique (company, sha256)
);
create index on invoice (company, state, created desc);
-- The last defence against paying twice: the database refuses a second approved copy.
create unique index paid_once on invoice (company, supplier, number_key) where state = 'approved';

create table charge (  -- what approved invoices have used up
  invoice bigint not null references invoice on delete cascade,
  company bigint not null references company on delete cascade,
  order_line bigint not null references order_line,
  quantity numeric(14,3) not null,
  primary key (invoice, order_line)
);
create index on charge (order_line);

create table wording (  -- "this supplier's X is our Y", confirmed by a person
  company bigint not null references company on delete cascade,
  supplier bigint not null references supplier on delete cascade,
  words text not null,
  item text not null,
  primary key (supplier, words)
);

create table job (
  invoice bigint primary key references invoice on delete cascade,
  attempts int not null default 0,
  run_at timestamptz not null default now()
);
create index on job (run_at);

create table event (
  id bigint generated always as identity primary key,
  company bigint not null references company on delete cascade,
  invoice bigint references invoice on delete cascade,
  person bigint references person on delete cascade,
  what text not null,
  detail jsonb not null default '{}',
  at timestamptz not null default now()
);
create index on event (invoice, id);

create function no_rewriting() returns trigger language plpgsql as $$
begin raise exception 'history cannot be changed'; end $$;
create trigger keep_history before update on event for each row execute function no_rewriting();

do $$ begin
  if not exists (select from pg_roles where rolname = 'invoice_app') then create role invoice_app nologin; end if;
end $$;
grant select, insert, update on all tables in schema public to invoice_app;
grant usage on all sequences in schema public to invoice_app;
revoke update on event from invoice_app;
revoke all on company, person, session, job from invoice_app;
grant select on company, person to invoice_app;
grant insert on job to invoice_app;

do $$ declare t text; begin
  foreach t in array array['person', 'supplier', 'purchase_order', 'order_line', 'invoice', 'charge', 'wording', 'event'] loop
    execute format('alter table %I enable row level security', t);
    execute format('create policy own on %I to invoice_app using (company = current_setting(''app.company'')::bigint)', t);
  end loop;
end $$;
alter table company enable row level security;
create policy own on company to invoice_app using (id = current_setting('app.company')::bigint);
