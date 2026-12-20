"""Owner's question box in Sinhala and English (3.4) - intelligence layer.

Answers plain questions from the shop's own data: sales, profit, what to
reorder and how much money it needs, low stock, expiring and expired stock,
money owed, best sellers. Questions written in Sinhala get Sinhala answers.

This is a keyword-based assistant that works offline on the till PC - it
does not use an online AI model, so nothing leaves the shop. It only
understands the kinds of questions listed in HELP; anything else falls back
to the existing English question box (rag_insights.answer_question).
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from .. import money as m

SINHALA = re.compile(r"[\u0D80-\u0DFF]")

# (intent, English phrases, Sinhala phrases) - first match wins, so the
# more specific intents come first.
INTENTS = [
    ("reorder_cash", ("next week", "money do i need", "money will i need", "cash do i need", "how much money",
                      "reorder", "order next", "need to order"),
                     ("ලබන සතිය", "සල්ලි", "මුදල් කීය", "ඇණවුම්", "ඕඩර්", "ගන්න ඕන", "ගන්න ඕනෙ", "මිලදී ගන්න")),
    ("expired", ("expired",), ("කල් ඉකුත් වූ", "ඉකුත් වුණ", "එක්ස්පයර් වුණ")),
    ("expiring", ("expire", "expiring", "expiry"), ("කල් ඉකුත්", "එක්ස්පයර්", "ඉකුත් වෙන")),
    ("low_stock", ("low stock", "running out", "out of stock", "run out"), ("අඩු තොග", "තොග අඩු", "ඉවර", "ඉවරයි")),
    ("owed", ("owe", "owes", "owed", "owing", "credit customers", "debt", "outstanding"), ("ණය", "හිඟ", "ගෙවන්න තියෙන")),
    ("profit", ("profit", "margin"), ("ලාභ",)),
    ("sales_today", ("sales today", "sell today", "sold today", "today's sales", "takings"),
                    ("අද විකුණුම්", "අද විකිණුව", "අද විකුණපු", "විකුණුම්")),
    ("best_sellers", ("best seller", "best selling", "fast moving", "selling well", "top products"),
                     ("වැඩිපුරම", "හොඳට යන", "වැඩියෙන්ම විකුණ")),
    ("greeting", ("hello", "hi ", "good morning"), ("ආයුබෝවන්", "හලෝ", "සුබ උදෑසනක්")),
]

HELP = {
    "en": ("Try: 'What should I reorder next week and how much money will I need?', 'How much did I sell today?', "
           "'What is my profit this week?', 'What is low on stock?', 'What expires soon?', 'Who owes me money?', "
           "'What are my best sellers?'"),
    "si": ("උදාහරණ: 'ලබන සතියට ගන්න ඕන මොනවද, සල්ලි කීයක් ඕනද?', 'අද විකුණුම් කීයද?', 'මේ සතියේ ලාභය කීයද?', "
           "'අඩු තොග මොනවද?', 'ඉක්මනින් කල් ඉකුත් වෙන්නේ මොනවද?', 'ණය ගෙවන්න තියෙන්නේ කාටද?', "
           "'වැඩිපුරම විකුණෙන්නේ මොනවද?'"),
}


def _lang(question: str) -> str:
    return "si" if SINHALA.search(question or "") else "en"


def classify(question: str) -> str | None:
    q = (question or "").lower().strip()
    for intent, en, si in INTENTS:
        if any(re.search(r"\b" + re.escape(p.strip()) + r"\b", q) for p in en) or any(p in q for p in si):
            return intent
    return None


def _name(row, lang) -> str:
    try:
        if lang == "si" and row["name_si"]:
            return row["name_si"]
    except (IndexError, KeyError):
        pass
    return row["name_en"]


def _rs(x) -> str:
    return f"රු. {float(x):,.2f}"


def _lkr(x) -> str:
    return f"LKR {float(x):,.2f}"


def _sales(conn, start: str, end: str) -> tuple[float, int]:
    r = conn.execute("SELECT COALESCE((SUM(net_total_cents)/100.0),0), COUNT(*) FROM invoices WHERE voided=0 AND datetime >= ? "
                     "AND datetime < ?", (start, end)).fetchone()
    return float(r[0]), int(r[1])


def _profit(conn, start: str, end: str) -> float:
    r = conn.execute(
        """SELECT COALESCE(SUM(ii.line_total - ii.qty * COALESCE(b.cost_price, p.cost_price)),0)
           FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id JOIN products p ON p.id=ii.product_id
           LEFT JOIN stock_batches b ON b.id=ii.batch_id
           WHERE i.voided=0 AND i.datetime >= ? AND i.datetime < ?""", (start, end)).fetchone()
    return float(r[0])


def answer(conn, question: str, as_of: date | None = None, *, purchase_list: list[dict] | None = None) -> dict:
    """{"intent", "lang", "text"}."""
    lang = _lang(question)
    intent = classify(question)
    today = as_of or date.today()
    t0, t1 = today.isoformat(), (today + timedelta(days=1)).isoformat()
    si = lang == "si"

    if intent == "sales_today":
        total, n = _sales(conn, t0, t1)
        text = f"අද විකුණුම්: {_rs(total)} (බිල්පත් {n})." if si else f"Sales today: {_lkr(total)} from {n} bill(s)."
    elif intent == "profit":
        week0 = (today - timedelta(days=6)).isoformat()
        pw, pd = _profit(conn, week0, t1), _profit(conn, t0, t1)
        text = (f"අද දළ ලාභය: {_rs(pd)}. පසුගිය දින 7 දළ ලාභය: {_rs(pw)}. (වියදම් අඩු කර නැත.)" if si else
                f"Gross profit today: {_lkr(pd)}. Last 7 days: {_lkr(pw)} (before expenses).")
    elif intent == "reorder_cash":
        from . import insights_ext
        plan = insights_ext.reorder_cash_plan(conn, 7, purchase_list)
        if not plan["lines"]:
            text = ("ලබන සතියට අලුතින් ඇණවුම් කළ යුතු දෙයක් නැත." if si else
                    "Nothing needs reordering for the next 7 days.")
        else:
            names = {r["id"]: r for r in conn.execute("SELECT id, name_en, name_si FROM products")}
            top = plan["lines"][:8]
            items = "\n".join(f"- {_name(names[r['product_id']], lang) if r['product_id'] in names else r['name']}: "
                              f"{r['qty']:g} ({_rs(r['value']) if si else _lkr(r['value'])})" for r in top)
            sups = "\n".join(f"- {s}: {_rs(v) if si else _lkr(v)}" for s, v in list(plan["by_supplier"].items())[:5])
            text = (f"ලබන දින 7 සඳහා භාණ්ඩ {len(plan['lines'])}ක් ඇණවුම් කළ යුතුයි. අවශ්‍ය මුදල: {_rs(plan['total'])}.\n"
                    f"{items}\nසැපයුම්කරුවන් අනුව:\n{sups}" if si else
                    f"Reorder {len(plan['lines'])} item(s) for the next 7 days. Money needed: {_lkr(plan['total'])}.\n"
                    f"{items}\nBy supplier:\n{sups}")
    elif intent in ("expiring", "expired"):
        from .. import waste
        gone = waste.expired_stock(conn, t0)
        soon = waste.expiring_soon(conn, 7, t0)
        names = {r["id"]: r for r in conn.execute("SELECT id, name_en, name_si FROM products")}
        if si:
            parts = []
            if gone:
                parts.append(f"කල් ඉකුත් වූ තොග {len(gone)}ක් තවමත් කඩේ ඇත - රාක්කවලින් ඉවත් කරන්න: " +
                             ", ".join(sorted({_name(names[g['product_id']], lang) for g in gone})[:8]) + ".")
            if soon and intent == "expiring":
                parts.append(f"දින 7ක් ඇතුළත කල් ඉකුත් වන තොග {len(soon)}ක්: " +
                             ", ".join(f"{_name(names[s['product_id']], lang)} ({s['expiry_date']})" for s in soon[:8]) + ".")
            text = " ".join(parts) or "කල් ඉකුත් වීමේ ගැටලු නැත."
        else:
            parts = []
            if gone:
                parts.append(f"{len(gone)} expired batch(es) are still in the shop - take them off the shelf: " +
                             ", ".join(sorted({g["name_en"] for g in gone})[:8]) + ".")
            if soon and intent == "expiring":
                parts.append(f"{len(soon)} batch(es) expire within 7 days: " +
                             ", ".join(f"{s['name_en']} ({s['expiry_date']})" for s in soon[:8]) + ".")
            text = " ".join(parts) or "Nothing expired or expiring soon."
    elif intent == "low_stock":
        rows = conn.execute(
            """SELECT p.id, p.name_en, p.name_si, p.reorder_level,
                      COALESCE((SELECT SUM(qty_remaining) FROM stock_batches b WHERE b.product_id=p.id AND b.qty_remaining>0),0) q
               FROM products p WHERE p.active=1""").fetchall()
        low = sorted([r for r in rows if r["q"] <= (r["reorder_level"] or 0)], key=lambda r: r["q"])
        if not low:
            text = "අඩු තොග ඇති භාණ්ඩ නැත." if si else "Nothing is below its reorder level."
        else:
            listing = ", ".join(f"{_name(r, lang)} ({r['q']:g})" for r in low[:10])
            text = (f"අඩු තොග ඇති භාණ්ඩ {len(low)}ක්: {listing}." if si else
                    f"{len(low)} item(s) at or below reorder level: {listing}.")
    elif intent == "owed":
        r = conn.execute("SELECT COALESCE((SUM(credit_balance_cents)/100.0),0), COUNT(*) FROM customers WHERE credit_balance > 0.004").fetchone()
        s = conn.execute("SELECT COALESCE((SUM(payable_balance_cents)/100.0),0) FROM suppliers WHERE payable_balance > 0.004").fetchone()[0]
        top = conn.execute("SELECT name, credit_balance FROM customers WHERE credit_balance > 0.004 "
                           "ORDER BY credit_balance DESC LIMIT 5").fetchall()
        who = ", ".join(f"{t['name']} ({_rs(t['credit_balance']) if si else _lkr(t['credit_balance'])})" for t in top)
        text = (f"පාරිභෝගිකයින් {r[1]} දෙනෙක් ඔබට {_rs(r[0])} ක් ගෙවිය යුතුයි{': ' + who if who else ''}. "
                f"ඔබ සැපයුම්කරුවන්ට ගෙවිය යුතු මුදල: {_rs(s)}." if si else
                f"{r[1]} customer(s) owe you {_lkr(r[0])}{': ' + who if who else ''}. You owe suppliers {_lkr(s)}.")
    elif intent == "best_sellers":
        rows = conn.execute(
            """SELECT p.id, p.name_en, p.name_si, SUM(ii.qty) q FROM invoice_items ii JOIN invoices i ON i.id=ii.invoice_id
               JOIN products p ON p.id=ii.product_id WHERE i.voided=0 AND i.datetime >= ?
               GROUP BY p.id ORDER BY q DESC LIMIT 8""", ((today - timedelta(days=30)).isoformat(),)).fetchall()
        listing = ", ".join(f"{_name(r, lang)} ({r['q']:g})" for r in rows)
        text = ((f"පසුගිය දින 30 තුළ වැඩිපුරම විකුණුණු භාණ්ඩ: {listing}." if listing else "පසුගිය දින 30 තුළ විකුණුම් නැත.")
                if si else (f"Best sellers in the last 30 days: {listing}." if listing else "No sales in the last 30 days."))
    elif intent == "greeting":
        text = ("ආයුබෝවන්! මට ඔබේ කඩයේ විකුණුම්, ලාභය, ඇණවුම් සහ තොග ගැන කියන්න පුළුවන්. " + HELP["si"] if si else
                "Hello! I can tell you about sales, profit, reordering and stock. " + HELP["en"])
    else:
        if not si:
            from .. import rag_insights
            res = rag_insights.answer_question(conn, question, today)
            if res.get("intent"):
                return {"intent": res["intent"], "lang": "en", "text": res["text"]}
            return {"intent": None, "lang": "en", "text": "I didn't understand that. " + HELP["en"]}
        text = "සමාවන්න, මට එය තේරුණේ නැහැ. " + HELP["si"]
        return {"intent": None, "lang": "si", "text": text}
    return {"intent": intent, "lang": lang, "text": text}
