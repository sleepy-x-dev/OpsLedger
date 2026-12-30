from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.agent import OpsLedgerAgent, execute_refund_with_chaos
from app.db import get_conn, init_db
from app.seed import seed_db

app = FastAPI(title="OpsLedger")
agent = OpsLedgerAgent()

# Ensure DB exists and is seeded on startup (great for free hosting cold starts)
init_db()
conn = get_conn()
if conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0:
    conn.close()
    seed_db(reset=False)
else:
    conn.close()

app.mount("/static", StaticFiles(directory="static"), name="static")


class ChatRequest(BaseModel):
    session_id: str
    message: str
    chaos_mode: bool = False


class ApproveRefundRequest(BaseModel):
    order_id: str
    idempotency_key: str
    refund_amount: float
    restocking_fee: float
    reason: str
    chaos_mode: bool = False


@app.get("/")
def serve_ui():
    return FileResponse("static/index.html")


@app.post("/api/chat")
def chat(req: ChatRequest):
    return agent.handle_message(req.session_id, req.message, chaos_mode=req.chaos_mode)


@app.post("/api/approve-refund")
def approve_refund(req: ApproveRefundRequest):
    return execute_refund_with_chaos(
        order_id=req.order_id,
        idempotency_key=req.idempotency_key,
        refund_amount=req.refund_amount,
        restocking_fee=req.restocking_fee,
        reason=req.reason,
        chaos_mode=req.chaos_mode,
    )


@app.get("/api/state")
def get_state():
    conn = get_conn()
    orders = [
        dict(row)
        for row in conn.execute(
            """
            SELECT o.order_id, a.name AS customer_name, a.tier, o.item_name,
                   o.category, o.amount, o.delivered_date, o.shipment_status, o.is_defective
            FROM orders o
            JOIN accounts a ON o.account_id = a.account_id
            ORDER BY o.order_id
            """
        ).fetchall()
    ]
    refunds = [
        dict(row)
        for row in conn.execute(
            "SELECT * FROM refunds ORDER BY refund_id DESC"
        ).fetchall()
    ]
    audit = [
        dict(row)
        for row in conn.execute(
            "SELECT * FROM audit_log ORDER BY log_id DESC LIMIT 20"
        ).fetchall()
    ]
    conn.close()
    return {"orders": orders, "refunds": refunds, "audit": audit}