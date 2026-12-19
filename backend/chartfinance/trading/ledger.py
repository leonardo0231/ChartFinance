import json
import sqlite3
from contextlib import contextmanager
from hashlib import sha256
from time import time
from uuid import uuid4

from .broker import CHANGE_FIELDS, MAGIC, WORKING, TradeError, change_target


def encode(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False)


def ident():
    return uuid4().hex


def utc_now():
    return int(time())


def order_payload(row):
    order = dict(row)
    for field in ("idempotency_key", "request_hash", "account_key"):
        order.pop(field)
    order["quote"] = json.loads(order.pop("quote_json"))
    if change := order.pop("change_json"):
        order["change"] = {key: value for key, value in json.loads(change).items() if key != "baseline"}
    return order


class Ledger:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def query(self, sql, values=()):
        with self.db() as conn:
            return [dict(row) for row in conn.execute(sql, values)]

    def write(self, sql, values=()):
        with self.db() as conn:
            return conn.execute(sql, values).rowcount

    @staticmethod
    def audit(conn, kind, correlation_id, **details):
        conn.execute("INSERT INTO audit_event(kind, correlation_id, details_json, created_at) VALUES (?,?,?,?)",
                     (kind, correlation_id, encode(details), utc_now()))

    def log(self, kind, correlation_id, **details):
        with self.db() as conn:
            self.audit(conn, kind, correlation_id, **details)

    def recover(self):
        with self.db() as conn:
            conn.execute("UPDATE order_intent SET status='CANCELED', reason='Service restarted before send.', updated_at=? "
                         "WHERE status IN ('QUEUED', 'VALIDATING')", (utc_now(),))
            conn.execute("UPDATE order_intent SET status='UNKNOWN', reason='Service restarted during send. Awaiting reconciliation.', updated_at=? "
                         "WHERE status='SUBMITTING'", (utc_now(),))

    def get(self, key):
        rows = self.query("SELECT * FROM order_intent WHERE id=?", (key,))
        return rows[0] if rows else None

    def demo_limits(self, account, deployment):
        return self.query("SELECT o.*,s.bar_time FROM order_intent o JOIN signal_event s ON s.id=o.signal_id "
                          "WHERE o.account_key=? AND s.deployment_id=? AND s.source='demo-limit' "
                          "AND o.change_json IS NULL ORDER BY o.rowid DESC", (account, deployment))

    def idempotent(self, key, body):
        request_hash = sha256(encode(body).encode()).hexdigest()
        existing = self.query("SELECT * FROM order_intent WHERE idempotency_key=?", (key,))
        if existing and existing[0]["request_hash"] != request_hash:
            raise TradeError("IDEMPOTENCY_CONFLICT", "That idempotency key was used for a different order request.")
        return existing[0] if existing else None

    def reserve(self, intent, mode, account, key, body, signal_id=None):
        intent_id, stamp = ident(), utc_now()
        vals = (intent_id, key, sha256(encode(body).encode()).hexdigest(), mode, account, intent["symbol"], intent["side"],
                intent["lots"], intent.get("sl"), intent.get("tp"), intent.get("close_ticket"), encode(intent["quote"]),
                signal_id, stamp, stamp, encode(intent["change"]) if "change" in intent else None)
        with self.db() as conn:
            conn.execute("INSERT INTO order_intent(id,idempotency_key,request_hash,mode,account_key,symbol,side,lots,sl,tp,"
                         "close_ticket,status,quote_json,signal_id,created_at,updated_at,change_json) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?,?,'QUEUED',?,?,?,?,?)", vals)
            self.audit(conn, "order.queued", intent_id, mode=mode, symbol=intent["symbol"], signal_id=signal_id)
        return self.get(intent_id)

    def begin_attempt(self, intent_id, comment, request, quote):
        stamp = utc_now()
        with self.db() as conn:
            changed = conn.execute("UPDATE order_intent SET status='SUBMITTING', submitted_at=?, updated_at=?, quote_json=? "
                                   "WHERE id=? AND status='VALIDATING'", (stamp, stamp, encode(quote), intent_id)).rowcount
            if not changed:
                raise TradeError("DISARMED", "The order was canceled before it reached MetaTrader.")
            conn.execute("INSERT INTO order_attempt(intent_id, broker_comment, request_json, quote_json, started_at) "
                         "VALUES (?,?,?,?,?)", (intent_id, comment, encode(request), encode(quote), stamp))
            self.audit(conn, "order.submitting", intent_id, symbol=request["symbol"])

    def result(self, intent_id, status, reason=None, result=None, **fields):
        stamp = utc_now()
        permitted = {"fill_lots", "fill_price", "order_ticket", "deal_ticket", "position_ticket", "request_id", "retcode", "binding_error", "filled_at"}
        changes = {key: value for key, value in fields.items() if key in permitted}
        with self.db() as conn:
            changes.update(status=status, reason=reason, updated_at=stamp)
            columns = ",".join(f"{key}=?" for key in changes)
            changed = conn.execute(f"UPDATE order_intent SET {columns} WHERE id=? AND status NOT IN ('CANCELED','FILLED','APPLIED','REJECTED','EXPIRED')",
                                   (*changes.values(), intent_id)).rowcount
            if changed:
                if result is not None:
                    conn.execute("UPDATE order_attempt SET result_json=? WHERE intent_id=?", (encode(result), intent_id))
                self.audit(conn, f"order.{status.lower()}", intent_id, reason=reason, retcode=fields.get("retcode"))

    def working(self, account, symbol=None):
        if symbol is None:
            return self.query("SELECT * FROM order_intent WHERE account_key=? AND status IN (?,?,?,?)", (account, *WORKING))
        return self.query("SELECT * FROM order_intent WHERE account_key=? AND status IN (?,?,?,?) AND symbol=?",
                          (account, *WORKING, symbol))

    def persist_reconciliation(self, account, state):
        with self.db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = {row["ticket"] for row in conn.execute("SELECT ticket FROM position_snapshot WHERE account_key=?", (account,))}
            positions = {str(p["ticket"]): encode(p) for p in state["positions"]}
            conn.executemany("DELETE FROM position_snapshot WHERE account_key=? AND ticket=?",
                             ((account, ticket) for ticket in existing - positions.keys()))
            conn.executemany("INSERT INTO position_snapshot(account_key,ticket,payload_json) VALUES (?,?,?) "
                             "ON CONFLICT(account_key,ticket) DO UPDATE SET payload_json=excluded.payload_json "
                             "WHERE payload_json<>excluded.payload_json",
                             ((account, ticket, payload) for ticket, payload in positions.items()))
            for table, records in (("broker_order", state["orders"] + state["history_orders"]), ("broker_deal", state["deals"])):
                conn.executemany(f"INSERT INTO {table}(account_key,ticket,payload_json) VALUES (?,?,?) "
                                 "ON CONFLICT(account_key,ticket) DO UPDATE SET payload_json=excluded.payload_json "
                                 "WHERE payload_json<>excluded.payload_json",
                                 ((account, str(row["ticket"]), encode(row)) for row in records))
            confirmed = conn.execute("SELECT id,order_ticket,deal_ticket FROM order_intent WHERE account_key=? AND created_at>? AND change_json IS NULL "
                                     "AND (order_ticket IS NOT NULL OR deal_ticket IS NOT NULL)", (account, utc_now() - 7 * 86400))
            deal_by_ticket = {str(deal["ticket"]): deal for deal in state["deals"]}
            position_by_identifier = {p["identifier"]: p for p in state["positions"]}
            for row in confirmed:
                if row["order_ticket"]:
                    conn.execute("UPDATE broker_order SET intent_id=? WHERE account_key=? AND ticket=? AND intent_id IS NULL",
                                 (row["id"], account, row["order_ticket"]))
                if not row["deal_ticket"]:
                    continue
                conn.execute("UPDATE broker_deal SET intent_id=? WHERE account_key=? AND ticket=? AND intent_id IS NULL",
                             (row["id"], account, row["deal_ticket"]))
                deal = deal_by_ticket.get(row["deal_ticket"])
                if deal:
                    position = position_by_identifier.get(deal.get("position_id"))
                    conn.execute("UPDATE order_intent SET filled_at=?,position_ticket=COALESCE(?,position_ticket) "
                                 "WHERE id=? AND (filled_at IS NOT ? OR (? IS NOT NULL AND position_ticket IS NOT ?))",
                                 (deal.get("time_msc", 0) // 1000, str(position["ticket"]) if position else None, row["id"],
                                  deal.get("time_msc", 0) // 1000, str(position["ticket"]) if position else None,
                                  str(position["ticket"]) if position else None))

    def reconcile_pending(self, account, state, pending):
        self.persist_reconciliation(account, state)
        attempts = self.query("SELECT intent_id,broker_comment FROM order_attempt JOIN order_intent ON intent_id=id "
                              "WHERE account_key=? AND status IN (?,?,?,?)", (account, *WORKING))
        comments = {row["intent_id"]: row["broker_comment"] for row in attempts}
        for intent in pending:
            if intent["change_json"]:
                self.reconcile_change(intent, state)
                continue
            intent_id = intent["id"]
            comment = comments.get(intent_id)
            order_ticket, deal_ticket = intent["order_ticket"], intent["deal_ticket"]

            def owned(row):
                return (comment and row.get("magic") == MAGIC and row.get("symbol") == intent["symbol"]
                        and isinstance(row.get("comment"), str) and row["comment"] == comment)

            orders = [row for row in state["orders"] + state["history_orders"]
                      if str(row["ticket"]) == order_ticket or owned(row)]
            order_ids = {str(row["ticket"]) for row in orders}
            if order_ticket:
                order_ids.add(order_ticket)
            deals = [row for row in state["deals"] if str(row["ticket"]) == deal_ticket
                     or str(row.get("order")) in order_ids or owned(row)]
            unique_order_ids = order_ids | {str(row["order"]) for row in deals if row.get("order")}
            if len(unique_order_ids) > 1 or not (orders or deals):
                continue
            orders.sort(key=lambda row: row.get("time_done_msc", 0))
            deals.sort(key=lambda row: (row.get("time_msc", 0), row["ticket"]))
            volume = round(sum(row["volume"] for row in deals), 10)
            price = sum(row["price"] * row["volume"] for row in deals) / volume if volume >= intent["fill_lots"] and volume else intent["fill_price"]
            latest_order = orders[-1] if orders else {}
            latest_deal = deals[-1] if deals else {}
            position_id = latest_deal.get("position_id") or latest_order.get("position_id")
            position = next((p for p in state["positions"] if p.get("identifier") == position_id), None)
            terminal_state = {2: "CANCELED", 5: "REJECTED", 6: "EXPIRED"}.get(latest_order.get("state"))
            if volume >= intent["lots"] - 1e-9:
                status = "FILLED"
            elif terminal_state:
                status = terminal_state
            elif volume or intent["fill_lots"]:
                status = "PARTIAL"
            elif latest_order.get("state") in (4, 7, 8, 9):
                status = intent["status"]
            else:
                status = "PLACED"
            reconciled_order = next(iter(unique_order_ids), None)
            updates = {"fill_lots": max(volume, intent["fill_lots"]), "fill_price": price,
                       "order_ticket": reconciled_order, "deal_ticket": str(latest_deal["ticket"]) if latest_deal else deal_ticket,
                       "position_ticket": str(position["ticket"]) if position else intent["position_ticket"],
                       "filled_at": latest_deal["time_msc"] // 1000 if latest_deal else intent["filled_at"]}
            with self.db() as conn:
                if reconciled_order:
                    conn.execute("UPDATE broker_order SET intent_id=? WHERE account_key=? AND ticket=?", (intent_id, account, reconciled_order))
                conn.executemany("UPDATE broker_deal SET intent_id=? WHERE account_key=? AND ticket=?",
                                 ((intent_id, account, str(deal["ticket"])) for deal in deals))
            if status != intent["status"] or any(intent[key] != value for key, value in updates.items()):
                self.result(intent_id, status, "Matched to MetaTrader order and deal history.", **updates)

    def reconcile_change(self, intent, state):
        if intent["status"] == "SUBMITTING":
            return
        change = json.loads(intent["change_json"])
        operation, ticket = change["operation"], change["ticket"]
        target = change_target(state, change, intent["symbol"])
        if operation == "pending_cancel":
            confirmed = target is None and any(str(row["ticket"]) == ticket and row["state"] == 2
                                                for row in state["history_orders"])
        else:
            confirmed = target is not None and all((target.get(source) or 0) == change["resolved"][field]
                                                   for field, source in CHANGE_FIELDS[operation].items())
        if confirmed:
            ticket_field = "position_ticket" if operation == "position_levels" else "order_ticket"
            self.result(intent["id"], "APPLIED", "Requested state confirmed in MetaTrader.", **{ticket_field: ticket})
