import sqlite3
from datetime import date
from pydantic import BaseModel
from app.db import get_conn


# --- Strictly typed outputs ---
class OrderRecord(BaseModel):
    order_id: str
    account_id: str
    customer_name: str
    tier: str
    item_name: str
    category: str
    amount: float
    delivered_date: str
    days_since_delivery: int
    shipment_status: str
    is_defective: bool
    customer_notes: str
    already_refunded: bool


class EligibilityResult(BaseModel):
    order_id: str
    eligible: bool
    requires_manual_review: bool
    refund_amount: float
    restocking_fee: float
    rule_summary: str
    citations: list[str]


class RefundExecutionResult(BaseModel):
    order_id: str
    idempotency_key: str
    status: str          # EXECUTED, BLOCKED_DUPLICATE, FAILED, REQUIRES_REVIEW
    refund_amount: float
    restocking_fee: float
    message: str


# --- Tool 1: order_lookup ---
def order_lookup(order_id: str) -> OrderRecord | None:
    conn = get_conn()
    row = conn.execute(
        """
        SELECT o.*, a.name AS customer_name, a.tier,
               EXISTS(SELECT 1 FROM refunds r WHERE r.order_id = o.order_id AND r.status = 'COMPLETED') AS already_refunded
        FROM orders o
        JOIN accounts a ON o.account_id = a.account_id
        WHERE o.order_id = ?
        """,
        (order_id.strip().upper(),),
    ).fetchone()
    conn.close()

    if not row:
        return None

    delivered = date.fromisoformat(row["delivered_date"])
    days_elapsed = (date.today() - delivered).days

    return OrderRecord(
        order_id=row["order_id"],
        account_id=row["account_id"],
        customer_name=row["customer_name"],
        tier=row["tier"],
        item_name=row["item_name"],
        category=row["category"],
        amount=float(row["amount"]),
        delivered_date=row["delivered_date"],
        days_since_delivery=days_elapsed,
        shipment_status=row["shipment_status"],
        is_defective=bool(row["is_defective"]),
        customer_notes=row["customer_notes"] or "",
        already_refunded=bool(row["already_refunded"]),
    )


# --- Tool 2: eligibility_engine (ALL policy math in Python, NEVER in LLM) ---
def eligibility_engine(order: OrderRecord) -> EligibilityResult:
    citations = []

    if order.already_refunded:
        return EligibilityResult(
            order_id=order.order_id,
            eligible=False,
            requires_manual_review=False,
            refund_amount=0.0,
            restocking_fee=0.0,
            rule_summary="Order has already been refunded once. Duplicate refunds are blocked.",
            citations=["[01_refund_policy.md, Section 1.1 Standard Return Window]"],
        )

    # Rule: Digital goods are non-refundable once accessed
    if order.category == "digital":
        return EligibilityResult(
            order_id=order.order_id,
            eligible=False,
            requires_manual_review=False,
            refund_amount=0.0,
            restocking_fee=0.0,
            rule_summary="Digital goods are non-refundable once accessed or redeemed.",
            citations=["[08_digital_goods.md, Section 8.1 Non-Refundable Items]"],
        )

    # Rule: High-value refunds (> INR 25,000) require Fraud & Risk manual review
    if order.amount > 25000:
        return EligibilityResult(
            order_id=order.order_id,
            eligible=False,
            requires_manual_review=True,
            refund_amount=0.0,
            restocking_fee=0.0,
            rule_summary=f"Order amount INR {order.amount:.2f} exceeds INR 25,000 threshold; escalated for Fraud & Risk manual review.",
            citations=["[05_fraud_escalation.md, Section 5.1 High-Value Refunds]"],
        )

    # Rule: Defective items within 7 days get 100% refund with zero fee
    if order.is_defective and order.days_since_delivery <= 7:
        return EligibilityResult(
            order_id=order.order_id,
            eligible=True,
            requires_manual_review=False,
            refund_amount=round(order.amount, 2),
            restocking_fee=0.0,
            rule_summary="Item is defective and reported within 7 days: 100% full refund, zero restocking fee.",
            citations=[
                "[07_defective_items.md, Section 7.1 Damaged on Arrival]",
                "[07_defective_items.md, Section 7.2 Reporting Window]",
            ],
        )

    # Rule: Determine return window (Addendum overrides electronics for Standard/Pro!)
    if order.tier == "Enterprise":
        window = 30
        citations.append("[03_account_tiers.md, Section 3.2 Enterprise Tier Exceptions]")
    elif order.category == "electronics":
        window = 7
        citations.append("[10_addendum_dec_2026.md, Section 10.1 Electronics Return Window Update]")
    else:
        window = 14
        citations.append("[01_refund_policy.md, Section 1.1 Standard Return Window]")

    # Inside window -> full refund
    if order.days_since_delivery <= window:
        return EligibilityResult(
            order_id=order.order_id,
            eligible=True,
            requires_manual_review=False,
            refund_amount=round(order.amount, 2),
            restocking_fee=0.0,
            rule_summary=f"Within {window}-day return window ({order.days_since_delivery} days elapsed). Eligible for 100% refund.",
            citations=citations,
        )

    # Past window -> 15% restocking fee for non-Enterprise
    if order.tier == "Enterprise":
        fee = 0.0
        citations.append("[03_account_tiers.md, Section 3.2 Enterprise Tier Exceptions]")
        return EligibilityResult(
            order_id=order.order_id,
            eligible=False,
            requires_manual_review=True,
            refund_amount=0.0,
            restocking_fee=0.0,
            rule_summary=f"Enterprise order is past the 30-day window ({order.days_since_delivery} days); escalated for manual review.",
            citations=citations,
        )

    fee = round(order.amount * 0.15, 2)
    refund_amt = round(order.amount - fee, 2)
    citations.append("[09_restocking_fees.md, Section 9.1 Late Return Fee]")
    return EligibilityResult(
        order_id=order.order_id,
        eligible=True,
        requires_manual_review=False,
        refund_amount=refund_amt,
        restocking_fee=fee,
        rule_summary=f"Outside {window}-day window ({order.days_since_delivery} days elapsed). Eligible with 15% restocking fee (INR {fee:.2f}).",
        citations=citations,
    )


# --- Tool 3: refund_executor (Idempotency enforced by SQLite UNIQUE constraint) ---
def refund_executor(
    order_id: str,
    idempotency_key: str,
    refund_amount: float,
    restocking_fee: float,
    reason: str,
) -> RefundExecutionResult:
    conn = get_conn()
    try:
        # Block if this order already has a completed refund
        existing_order_refund = conn.execute(
            "SELECT idempotency_key, refund_amount, restocking_fee FROM refunds WHERE order_id = ? AND status = 'COMPLETED'",
            (order_id,),
        ).fetchone()
        if existing_order_refund:
            conn.execute(
                "INSERT INTO audit_log (order_id, idempotency_key, action, status, details) VALUES (?, ?, ?, ?, ?)",
                (order_id, idempotency_key, "refund_executor", "BLOCKED_DUPLICATE", "Order already refunded"),
            )
            conn.commit()
            return RefundExecutionResult(
                order_id=order_id,
                idempotency_key=idempotency_key,
                status="BLOCKED_DUPLICATE",
                refund_amount=float(existing_order_refund["refund_amount"]),
                restocking_fee=float(existing_order_refund["restocking_fee"]),
                message=f"Duplicate blocked: {order_id} was already refunded (key: {existing_order_refund['idempotency_key']}).",
            )

        conn.execute(
            """
            INSERT INTO refunds (order_id, idempotency_key, refund_amount, restocking_fee, reason, status)
            VALUES (?, ?, ?, ?, ?, 'COMPLETED')
            """,
            (order_id, idempotency_key, refund_amount, restocking_fee, reason),
        )
        conn.execute(
            "INSERT INTO audit_log (order_id, idempotency_key, action, status, details) VALUES (?, ?, ?, ?, ?)",
            (order_id, idempotency_key, "refund_executor", "EXECUTED", f"Refunded INR {refund_amount:.2f}"),
        )
        conn.commit()
        return RefundExecutionResult(
            order_id=order_id,
            idempotency_key=idempotency_key,
            status="EXECUTED",
            refund_amount=refund_amount,
            restocking_fee=restocking_fee,
            message=f"Refund executed: INR {refund_amount:.2f} (fee: INR {restocking_fee:.2f}).",
        )
    except sqlite3.IntegrityError:
        conn.execute(
            "INSERT INTO audit_log (order_id, idempotency_key, action, status, details) VALUES (?, ?, ?, ?, ?)",
            (order_id, idempotency_key, "refund_executor", "BLOCKED_DUPLICATE", "Same idempotency key replayed"),
        )
        conn.commit()
        return RefundExecutionResult(
            order_id=order_id,
            idempotency_key=idempotency_key,
            status="BLOCKED_DUPLICATE",
            refund_amount=refund_amount,
            restocking_fee=restocking_fee,
            message=f"Duplicate blocked by idempotency key ({idempotency_key}).",
        )
    finally:
        conn.close()