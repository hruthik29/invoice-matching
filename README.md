# Invoice Matching

Checks supplier invoices against what was ordered and what arrived, before anyone pays them.

![An invoice bills for 24 boxes of tomatoes but 18 arrived, so you owe $640.07 and not $721.15](docs/screenshot.png)

The invoice bills for 24 boxes and 18 arrived. The app works out what you owe, shows where on the page the number came from, and can write the email to the supplier.

## At a glance

| | |
|---|---|
| **Problem** | Invoices arrive with wrong prices, missing goods, repeats and changed bank details, and checking them by hand is slow |
| **Approach** | AI finds things on the page, plain code reads and compares the numbers, and a person approves |
| **Built with** | Python, FastAPI, Postgres, React, TypeScript, Docker, and any model with an OpenAI-style API |
| **Tested on** | 355 automated tests, which include the whole app on a real Postgres, and 90 made-up invoices |

## Why the AI never decides

A language model can return a number that isn't on the page. So here it only points: it copies the short facts and says which rows and columns hold the charges. The rest is ordinary code.

```mermaid
flowchart LR
    F[PDF or photo] --> W[Words and their<br/>places on the page]
    W --> M[Model points at<br/>facts and columns]
    M --> C[Code reads the values,<br/>finds them on the page,<br/>checks the sums]
    C --> X[Code compares with<br/>order and delivery]
    X --> P{Person}
    P -- approve --> L[Locked, checked again,<br/>recorded]
    P -- question --> E[Email to the supplier]
```

A value that isn't on the page, or a total that doesn't add up, is marked for a person to check.

## What it catches

| Problem | What happens |
|---|---|
| Price higher than agreed | Shows the difference, and what you owe without it |
| Billed for goods that didn't arrive, or were already billed | Only the part you owe can be approved without a reason |
| The same invoice again, even as a phone photo | Says don't pay. The database also refuses a second approved copy |
| A new bank account, a common fraud | Only a manager can approve, and the app never asks about it by email, since the fraudster may be reading |
| Delivery charges or items nobody ordered | Listed with their cost |
| Sums that don't add up | Nobody can approve it without writing a reason |

![A photo of an invoice that was already approved, marked "Don't pay this"](docs/duplicate.png)

This one is a tilted phone photo of an invoice that was approved earlier.

## Safe to use with money

| Choice | What it prevents |
|---|---|
| Approving locks the order and runs every check again | Two people paying for the same delivery at the same moment |
| Each screen carries a version number | Approving something that changed while you were looking |
| Whoever corrects an invoice can't approve it | One person changing an amount and paying it |
| Postgres keeps each company's rows apart | A forgotten filter in the code showing another company's data |
| The history table refuses edits | Quietly changing what happened |
| The reading queue is a Postgres table with timed leases | Losing an invoice when the server stops halfway |

There are tests for each of these.

## Results

I made 90 practice invoices in several layouts, currencies and date styles. 25 are distorted to look like phone photos, and 10 have totals that don't add up.

| | |
|---|---|
| Every value read correctly | 90 of 90 |
| Passed with no doubts | 79, all correct |
| Wrong totals noticed | 10 of 10 |

I built the reader using these same invoices, so this shows that it works on them. **It is not a measure of accuracy on real invoices**, and I haven't tested it on any. The model was `gemini-3.5-flash-lite`. Counts are in [`results/practice.json`](results/practice.json).

## Try it

```sh
docker build -t invoice-matching .
docker run -p 8000:8000 invoice-matching
```

Open http://localhost:8000 and choose the sample company. The sample invoices were read by the model in advance, so the demo needs no key and sends nothing anywhere. Switch between clerk, approver and manager at the top right.

## Use your own invoices

1. Copy `.env.example` to `.env` and set the model's address, name and key. The text of each invoice is sent to that service, so choose one you trust with it. A model on your own machine works too.
2. Start it with a database that is kept: `docker compose up --build`
3. Describe your company as in [`company.example.json`](company.example.json), then load it. This prints a password for each person:

```sh
docker compose cp company.json app:/tmp/company.json
docker compose exec app python -m invoice_matching /tmp/company.json
```

## Limits

- Suppliers, orders and deliveries come from that one file. There is no screen to edit them and no link to accounting software.
- It records approvals. It doesn't send payments.
- An invoice is checked against one order.
- Handwriting and poor photos may not be readable.

## Development

```sh
uv sync && uv run pytest              # starts its own Postgres
cd web && npm ci && npm run build     # the page
uv run python bench/dev.py            # everything, on port 8000
```

| Path | What it does |
|---|---|
| [`src/invoice_matching/pages.py`](src/invoice_matching/pages.py) | Gets words and their places from PDFs and photos, and straightens photos |
| [`src/invoice_matching/reading.py`](src/invoice_matching/reading.py) | Asks the model, reads the values and checks them |
| [`src/invoice_matching/values.py`](src/invoice_matching/values.py) | Turns text into amounts, dates and currencies |
| [`src/invoice_matching/matching.py`](src/invoice_matching/matching.py) | Compares invoice, order and delivery |
| [`src/invoice_matching/store.py`](src/invoice_matching/store.py) | Approvals, sign-in and everything that changes data |
| [`src/invoice_matching/worker.py`](src/invoice_matching/worker.py) | Reads waiting invoices in the background |
| [`src/invoice_matching/schema.sql`](src/invoice_matching/schema.sql) | Tables, and the rules Postgres enforces |
| [`web/src/`](web/src/) | The page |
| [`bench/`](bench/) | Makes the practice invoices and scores the reading |
