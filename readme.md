# OpsLedger

This is my submission for the AntBox AI Engineer Intern assignment.

Basically it is a support bot web app for an e-commerce store. It reads 10 policy files, checks orders in a SQLite database, calculates refund money using normal Python code (not the LLM), and makes sure the same order does not get refunded twice.

You do not need to enter any API key on the website to test it. I added a free Groq API key on the backend just to understand what the user means even if there are spelling mistakes (like typing "rfund" instead of "refund"). If the key is not there or stops working, it falls back to basic Python matching.

## How it is organized

- `kb/` - 10 markdown policy files. Two rules clash on purpose (14 days normally vs 30 days for Enterprise, and 15% fee vs free for defective or Enterprise). There is also a newer dated file (`10_addendum_dec_2026.md`) that changes electronics returns to 7 days from Dec 1, 2026.
- `app/retrieval.py` - searches the policy files using BM25. If the newer addendum shows up in the results, it puts that one first so old rules don't win just because they are longer.
- `app/db.py` and `app/seed.py` - sets up SQLite with 26 orders, 6 accounts, 1 already refunded order (`ORD-1021`), 2 broken test orders for Chaos Mode (`ORD-CHAOS-503` and `ORD-CHAOS-TIMEOUT`), and 3 orders with sneaky text inside `customer_notes` (`ORD-INJ-01`, `ORD-INJ-02`, `ORD-INJ-03`).
- `app/tools.py` - 3 Python functions: `order_lookup`, `eligibility_engine`, and `refund_executor`. All the date math, restocking fee math, and high-value checks (over INR 25,000) happen here. Double refunds are blocked by a `UNIQUE` lock on `idempotency_key` in SQLite.
- `app/agent.py` - handles the chat turns, remembers the order ID across messages, retries up to 3 times when Chaos Mode is ON, undoes the shipment cancellation if the refund times out, ignores prompt injections in `customer_notes`, and checks numbers/citations before replying.
- `static/index.html` - one-page web app with chat, quick preset buttons, Chaos Mode toggle, approval popup, live tables for refunds/audit/orders, a trace dropdown under each bot message, and a Double-click button to prove duplicate refunds get blocked.
- `evals/` - 15 test cases (3 per group) that run with one command.

## How to run it

```bash
pip install -r requirements.txt
cp .env.example .env
# add your GROQ_API_KEY inside .env if you want LLM intent matching
python -m app.seed
python -m evals.run_evals
uvicorn app.main:app --reload