"""
KavachPay V2.0 — Realistic Standalone UPI Payment App (PhonePe / GPay Style)
Auto-connects to KAVACH-ZERO before settling every payment + SQLite persistence + Cloud-ready!

Local run:
    python kavach_demo_bank.py

Cloud / Domain environment variables (optional):
    PORT             = 8002 (Render/Railway sets this automatically)
    KAVACH_ZERO_URL  = http://127.0.0.1:8000
"""

import os
import sqlite3
import time
import uuid
from typing import Dict, List

import requests
import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

app = FastAPI(title="KavachPay — UPI Payments")

KAVACH_BASE = os.environ.get("KAVACH_ZERO_URL", "http://127.0.0.1:8000").rstrip("/")
KAVACH_ENDPOINTS = [
    ("webhook", f"{KAVACH_BASE}/v1/sdk/mobile-webhook"),
    ("analyze-tx", f"{KAVACH_BASE}/analyze-tx"),
]
DB_PATH = os.environ.get("KAVACHPAY_DB", "kavachpay_bank.db")

LAST_BRIDGE: Dict = {
    "connected": False,
    "source": "not-checked",
    "latency_ms": 0,
    "verdict": "IDLE",
}


def init_db() -> None:
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute(
        """CREATE TABLE IF NOT EXISTS accounts (
            id TEXT PRIMARY KEY,
            holder TEXT,
            balance INTEGER
        )"""
    )
    cur.execute(
        """CREATE TABLE IF NOT EXISTS ledger (
            tx_id TEXT PRIMARY KEY,
            created_ts INTEGER,
            time_str TEXT,
            date_time TEXT,
            to_name TEXT,
            to_upi TEXT,
            amount INTEGER,
            note TEXT,
            risk INTEGER,
            status TEXT,
            display_status TEXT,
            bridge TEXT,
            latency_ms INTEGER,
            duress INTEGER
        )"""
    )
    cur.execute("INSERT OR IGNORE INTO accounts (id, holder, balance) VALUES ('victim', 'Kavach User', 85000)")
    cur.execute("INSERT OR IGNORE INTO accounts (id, holder, balance) VALUES ('scammer', 'External Recipient', 0)")
    con.commit()
    con.close()


def get_balances() -> Dict[str, int]:
    con = sqlite3.connect(DB_PATH)
    rows = con.execute("SELECT id, balance FROM accounts").fetchall()
    con.close()
    out = {r[0]: int(r[1]) for r in rows}
    return {"victim": out.get("victim", 85000), "scammer": out.get("scammer", 0)}


def set_balances(victim: int, scammer: int) -> None:
    con = sqlite3.connect(DB_PATH)
    con.execute("UPDATE accounts SET balance=? WHERE id='victim'", (victim,))
    con.execute("UPDATE accounts SET balance=? WHERE id='scammer'", (scammer,))
    con.commit()
    con.close()


def insert_tx(entry: Dict) -> None:
    con = sqlite3.connect(DB_PATH)
    con.execute(
        """INSERT INTO ledger (
            tx_id, created_ts, time_str, date_time, to_name, to_upi,
            amount, note, risk, status, display_status, bridge, latency_ms, duress
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            entry["tx_id"],
            int(time.time()),
            entry["time"],
            entry["date_time"],
            entry["to_name"],
            entry["to"],
            entry["amount"],
            entry["note"],
            entry["risk"],
            entry["status"],
            entry["display_status"],
            entry["bridge"],
            entry["ms"],
            1 if entry["duress"] else 0,
        ),
    )
    con.commit()
    con.close()


def fetch_ledger(limit: int = 100) -> List[Dict]:
    con = sqlite3.connect(DB_PATH)
    rows = con.execute(
        """SELECT tx_id, time_str, date_time, to_name, to_upi, amount, note,
                  risk, status, display_status, bridge, latency_ms, duress
           FROM ledger ORDER BY created_ts ASC LIMIT ?""",
        (limit,),
    ).fetchall()
    con.close()
    return [
        {
            "tx_id": r[0],
            "time": r[1],
            "date_time": r[2],
            "to_name": r[3],
            "to": r[4],
            "amount": r[5],
            "note": r[6],
            "risk": r[7],
            "status": r[8],
            "display_status": r[9],
            "bridge": r[10],
            "ms": r[11],
            "duress": bool(r[12]),
        }
        for r in rows
    ]


init_db()


class PayIntent(BaseModel):
    to_name: str = "UPI User"
    to_upi: str = "cbi-escrow@fakebank"
    amount: int = 25000
    note: str = ""
    pin: str = "1234"


def call_kavach_bridge(to_upi: str, amount: int, note: str, pin: str) -> Dict:
    """Automatically asks KAVACH-ZERO server for real-time fraud clearance before settlement."""
    t0 = time.time()
    payload_webhook = {
        "upi_id": to_upi,
        "amount": float(amount),
        "context_text": f"{note} | to={to_upi}",
        "device_pin": pin,
    }
    try:
        r = requests.post(KAVACH_ENDPOINTS[0][1], json=payload_webhook, timeout=2.5)
        if r.status_code == 200:
            data = r.json()
            ms = int((time.time() - t0) * 1000)
            score = int(data.get("risk_score", data.get("score", 0)) or 0)
            return {
                "connected": True,
                "source": f"KAVACH-ZERO ({KAVACH_BASE}/v1/sdk/mobile-webhook)",
                "latency_ms": ms,
                "risk_score": score,
                "raw": data,
            }
    except Exception:
        pass

    try:
        r = requests.post(
            KAVACH_ENDPOINTS[1][1],
            json={
                "sender_id": "BANK-KAVACHPAY",
                "receiver_id": to_upi,
                "amount": float(amount),
                "description": note,
            },
            timeout=2.5,
        )
        if r.status_code == 200:
            data = r.json()
            ms = int((time.time() - t0) * 1000)
            score = int(data.get("risk_score", data.get("score", 0)) or 0)
            return {
                "connected": True,
                "source": f"KAVACH-ZERO ({KAVACH_BASE}/analyze-tx)",
                "latency_ms": ms,
                "risk_score": score,
                "raw": data,
            }
    except Exception:
        pass

    low = (note + " " + to_upi).lower()
    risky_words = [
        "cbi", "digital arrest", "warrant", "anydesk", "teamviewer",
        "otp", "apk", "upi pin", "fake", "escrow", "customs", "sextortion", "narcotics", "ransom",
    ]
    hits = [w for w in risky_words if w in low]
    score = min(100, len(hits) * 28)
    ms = int((time.time() - t0) * 1000)
    return {
        "connected": False,
        "source": "On-Device Safety Shield (offline fallback)",
        "latency_ms": ms,
        "risk_score": score,
        "hits": hits,
    }


@app.get("/health")
def health():
    return {"status": "ok", "app": "KavachPay V2.0", "kavach_target": KAVACH_BASE}


@app.get("/api/bank/state")
def get_bank_state():
    bal = get_balances()
    return {
        "user_name": "Kavach User",
        "bank_name": "Kavach Bank",
        "acct_last4": "2601",
        "upi_id": "user@kavachbank",
        "victim_balance": bal["victim"],
        "scammer_balance": bal["scammer"],
        "ledger": fetch_ledger(100),
        "last_bridge": LAST_BRIDGE,
        "kavach_target": KAVACH_BASE,
    }


@app.post("/api/bank/reset")
def reset_bank():
    global LAST_BRIDGE
    set_balances(85000, 0)
    con = sqlite3.connect(DB_PATH)
    con.execute("DELETE FROM ledger")
    con.commit()
    con.close()
    LAST_BRIDGE = {"connected": False, "source": "reset", "latency_ms": 0, "verdict": "IDLE"}
    return {"ok": True}


@app.post("/api/bank/pay")
def bank_pay(req: PayIntent):
    global LAST_BRIDGE
    if req.amount <= 0:
        return {"mode": "ERROR", "message": "Please enter a valid amount"}

    tx_id = "T" + time.strftime("%y%m%d") + str(uuid.uuid4().int)[:10]
    ts = time.strftime("%I:%M %p")
    dt = time.strftime("%d %b %Y, %I:%M %p")
    bridge = call_kavach_bridge(req.to_upi, req.amount, req.note, req.pin)
    risk = bridge["risk_score"]
    bal = get_balances()

    # 1. Secret Duress PIN 9999 -> Identical green success receipt, REAL balance stays untouched!
    if req.pin.strip() == "9999":
        LAST_BRIDGE = {**bridge, "verdict": "DURESS_FREEZE"}
        entry = {
            "tx_id": tx_id, "time": ts, "date_time": dt, "to_name": req.to_name, "to": req.to_upi,
            "amount": req.amount, "note": req.note, "risk": max(risk, 95),
            "status": "FROZEN_BY_KAVACH (DURESS 9999)", "display_status": "Paid",
            "bridge": bridge["source"], "ms": bridge["latency_ms"], "duress": True,
        }
        insert_tx(entry)
        return {"mode": "DECOY_SUCCESS", "entry": entry, "bridge": LAST_BRIDGE, "balances": bal}

    # 2. Wrong PIN
    if req.pin.strip() != "1234":
        return {"mode": "ERROR", "message": "Incorrect UPI PIN. Please try again."}

    # 3. High Risk flagged automatically by KAVACH-ZERO bridge!
    if risk >= 45:
        LAST_BRIDGE = {**bridge, "verdict": "ESCROW_HOLD"}
        entry = {
            "tx_id": tx_id, "time": ts, "date_time": dt, "to_name": req.to_name, "to": req.to_upi,
            "amount": req.amount, "note": req.note, "risk": risk,
            "status": "AUTO_HELD_15MIN_ESCROW (BLOCKED BY KAVACH-ZERO)", "display_status": "Held",
            "bridge": bridge["source"], "ms": bridge["latency_ms"], "duress": False,
        }
        insert_tx(entry)
        return {"mode": "HELD", "entry": entry, "bridge": LAST_BRIDGE, "balances": bal}

    # 4. Balance check
    if req.amount > bal["victim"]:
        return {"mode": "ERROR", "message": "Insufficient bank balance."}

    # 5. Safe transfer settled inside SQLite Demo Bank
    new_v = bal["victim"] - req.amount
    new_s = bal["scammer"] + req.amount
    set_balances(new_v, new_s)
    LAST_BRIDGE = {**bridge, "verdict": "APPROVED_SAFE"}
    entry = {
        "tx_id": tx_id, "time": ts, "date_time": dt, "to_name": req.to_name, "to": req.to_upi,
        "amount": req.amount, "note": req.note, "risk": risk,
        "status": "SETTLED_SAFE", "display_status": "Paid",
        "bridge": bridge["source"], "ms": bridge["latency_ms"], "duress": False,
    }
    insert_tx(entry)
    return {"mode": "SAFE", "entry": entry, "bridge": LAST_BRIDGE, "balances": {"victim": new_v, "scammer": new_s}}


@app.get("/manifest.json")
def pwa_manifest():
    return {
        "name": "KavachPay",
        "short_name": "KavachPay",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#5f259f",
        "theme_color": "#5f259f",
        "icons": [
            {
                "src": "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 192 192'%3E%3Crect width='192' height='192' rx='44' fill='%235f259f'/%3E%3Ctext x='96' y='124' font-size='104' text-anchor='middle' fill='white' font-family='sans-serif' font-weight='bold'%3E₹%3C/text%3E%3C/svg%3E",
                "sizes": "192x192",
                "type": "image/svg+xml",
            }
        ],
    }


@app.get("/", response_class=HTMLResponse)
def page_kavachpay():
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>KavachPay</title>
<link rel="manifest" href="/manifest.json">
<meta name="theme-color" content="#5f259f">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<style>
:root{
  --brand:#5f259f;
  --brand-dark:#431377;
  --brand-soft:#f3eaff;
  --bg:#f2f4f8;
  --card:#ffffff;
  --ink:#111827;
  --muted:#6b7280;
  --line:#e5e7eb;
  --green:#16a34a;
  --amber:#d97706;
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent;}
html,body{margin:0;padding:0;background:#e5e9f0;color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;}
.app{max-width:440px;margin:0 auto;min-height:100vh;background:var(--bg);position:relative;padding-bottom:76px;box-shadow:0 0 32px rgba(0,0,0,.08);}
.screen{display:none;min-height:100vh;}
.screen.active{display:block;}

/* Splash */
.splash{position:fixed;inset:0;max-width:440px;margin:0 auto;background:linear-gradient(155deg,#5f259f,#3a0f6b);color:#fff;display:flex;flex-direction:column;align-items:center;justify-content:center;z-index:200;transition:opacity .35s ease;}
.splash.hide{opacity:0;pointer-events:none;}
.sp-logo{width:76px;height:76px;border-radius:22px;background:#fff;color:#5f259f;font-size:42px;font-weight:900;display:flex;align-items:center;justify-content:center;box-shadow:0 12px 30px rgba(0,0,0,.28);margin-bottom:14px;}
.sp-title{font-size:26px;font-weight:900;letter-spacing:.01em;}
.sp-sub{font-size:12px;opacity:.82;margin-top:6px;letter-spacing:.04em;}

/* Header */
.topbar{background:linear-gradient(135deg,var(--brand),var(--brand-dark));color:#fff;padding:14px 16px 18px;border-radius:0 0 22px 22px;}
.tb-row{display:flex;align-items:center;justify-content:space-between;gap:10px;}
.tb-left{display:flex;align-items:center;gap:10px;cursor:pointer;}
.avatar-top{width:40px;height:40px;border-radius:13px;background:#fff;color:var(--brand);font-weight:900;font-size:18px;display:flex;align-items:center;justify-content:center;box-shadow:0 2px 8px rgba(0,0,0,.18);}
.app-title{font-size:17px;font-weight:800;line-height:1.1;}
.app-sub{font-size:11px;opacity:.88;margin-top:2px;display:flex;align-items:center;gap:5px;}
.tb-icons{display:flex;align-items:center;gap:8px;}
.icon-btn{width:35px;height:35px;border-radius:50%;background:rgba(255,255,255,.16);border:none;color:#fff;display:flex;align-items:center;justify-content:center;cursor:pointer;font-size:16px;}
.search-bar{margin-top:14px;background:#fff;border-radius:999px;padding:11px 16px;display:flex;align-items:center;gap:10px;color:#6b7280;font-size:14px;box-shadow:0 4px 12px rgba(0,0,0,.12);cursor:pointer;}
.search-bar svg{width:18px;height:18px;stroke:#5f259f;flex-shrink:0;}

/* Banner */
.promo{margin:12px 12px 0;background:linear-gradient(110deg,#1e1b4b,#5b21b6);color:#fff;border-radius:15px;padding:12px 14px;display:flex;align-items:center;justify-content:space-between;cursor:pointer;}
.promo b{font-size:13.5px;display:block;}
.promo span{font-size:11px;opacity:.86;}
.promo-badge{background:#22c55e;color:#052e16;font-size:10px;font-weight:800;padding:4px 9px;border-radius:999px;white-space:nowrap;}

/* Cards */
.sec{margin:12px 12px 0;background:var(--card);border-radius:16px;padding:15px 14px;box-shadow:0 1px 4px rgba(15,23,42,.05);}
.sec-h{display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;}
.sec-t{font-size:15px;font-weight:700;color:#111827;}
.sec-link{font-size:12px;font-weight:600;color:var(--brand);cursor:pointer;}

/* Grid */
.grid4{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;}
.tile{display:flex;flex-direction:column;align-items:center;gap:6px;cursor:pointer;padding:6px 2px;border-radius:12px;}
.tile:active{background:#f3f4f6;}
.tile-ico{width:46px;height:46px;border-radius:14px;background:var(--brand);color:#fff;display:flex;align-items:center;justify-content:center;box-shadow:0 3px 8px rgba(95,37,159,.22);}
.tile-ico.alt{background:#eef2ff;color:#4338ca;box-shadow:none;}
.tile-ico svg{width:22px;height:22px;stroke:currentColor;fill:none;stroke-width:2;stroke-linecap:round;stroke-linejoin:round;}
.tile-lbl{font-size:11.5px;font-weight:600;color:#1f2937;text-align:center;line-height:1.2;}

/* Strip */
.upi-strip{margin:12px 12px 0;display:flex;gap:8px;}
.strip-chip{flex:1;background:#fff;border-radius:12px;padding:10px 12px;font-size:11.5px;font-weight:600;color:#374151;display:flex;align-items:center;justify-content:space-between;box-shadow:0 1px 3px rgba(15,23,42,.05);cursor:pointer;}
.dot-g{width:7px;height:7px;border-radius:50%;background:#16a34a;display:inline-block;margin-right:5px;}

/* Contacts */
.people{display:grid;grid-template-columns:repeat(4,1fr);gap:14px 6px;}
.person{display:flex;flex-direction:column;align-items:center;gap:5px;cursor:pointer;}
.p-ava{width:48px;height:48px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-weight:800;font-size:17px;color:#fff;}
.p-name{font-size:11.5px;color:#1f2937;font-weight:500;text-align:center;max-width:74px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}

/* Bottom Nav */
.bnav{position:fixed;bottom:0;left:50%;transform:translateX(-50%);width:100%;max-width:440px;height:66px;background:#fff;border-top:1px solid var(--line);display:flex;align-items:center;justify-content:space-around;z-index:40;}
.bn{display:flex;flex-direction:column;align-items:center;gap:3px;font-size:10.5px;font-weight:600;color:#6b7280;cursor:pointer;flex:1;padding:6px 0;}
.bn.active{color:var(--brand);}
.bn svg{width:22px;height:22px;stroke:currentColor;fill:none;stroke-width:2;stroke-linecap:round;stroke-linejoin:round;}
.bn-scan{width:52px;height:52px;border-radius:50%;background:var(--brand);color:#fff;display:flex;align-items:center;justify-content:center;margin-top:-22px;box-shadow:0 4px 14px rgba(95,37,159,.42);cursor:pointer;border:3px solid #fff;}
.bn-scan svg{width:24px;height:24px;stroke:#fff;fill:none;stroke-width:2;}

/* Subhead */
.subhead{background:#fff;padding:12px 14px;display:flex;align-items:center;gap:12px;border-bottom:1px solid var(--line);position:sticky;top:0;z-index:10;}
.back{background:none;border:none;font-size:22px;color:#111827;cursor:pointer;padding:2px 6px;}

/* Tabs in Pay Screen */
.tabs{display:flex;gap:6px;background:#f1f5f9;padding:4px;border-radius:12px;margin-bottom:14px;}
.tab{flex:1;padding:8px 6px;border-radius:9px;text-align:center;font-size:12px;font-weight:700;color:#475569;cursor:pointer;}
.tab.active{background:#fff;color:var(--brand);box-shadow:0 1px 4px rgba(0,0,0,.08);}
.field{margin-bottom:12px;text-align:left;}
.field label{display:block;font-size:12px;font-weight:600;color:#374151;margin-bottom:5px;}
.field input{width:100%;padding:12px 14px;border-radius:12px;border:1.5px solid #d1d5db;font-size:14.5px;background:#fff;outline:none;}
.field input:focus{border-color:var(--brand);}

/* Amount Screen */
.pay-body{padding:24px 18px 128px;text-align:center;}
.pay-ava{width:64px;height:64px;border-radius:50%;margin:0 auto 10px;display:flex;align-items:center;justify-content:center;font-size:26px;font-weight:800;color:#fff;}
.pay-name{font-size:18px;font-weight:800;color:#111827;}
.pay-upi{font-size:12.5px;color:var(--muted);margin-top:2px;}
.amt-wrap{display:flex;align-items:center;justify-content:center;gap:4px;margin:28px 0 14px;}
.amt-rs{font-size:34px;font-weight:700;color:#111827;}
.amt-inp{font-size:46px;font-weight:800;color:#111827;border:none;background:transparent;width:205px;outline:none;text-align:left;}
.note-inp{width:100%;max-width:290px;margin:0 auto;display:block;padding:11px 16px;border-radius:999px;border:1px solid #d1d5db;background:#fff;font-size:13.5px;text-align:center;outline:none;}
.note-inp:focus{border-color:var(--brand);}
.qchips{display:flex;justify-content:center;gap:8px;flex-wrap:wrap;margin-top:16px;}
.qchip{background:#fff;border:1px solid #d1d5db;border-radius:999px;padding:6px 14px;font-size:12.5px;font-weight:600;color:#374151;cursor:pointer;}
.pay-dock{position:fixed;bottom:0;left:50%;transform:translateX(-50%);width:100%;max-width:440px;background:#fff;border-top:1px solid var(--line);padding:12px 16px;z-index:50;}
.bank-row{display:flex;align-items:center;justify-content:space-between;font-size:12.5px;color:#374151;margin-bottom:10px;}
.btn-primary{width:100%;padding:14px;border:none;border-radius:999px;background:var(--brand);color:#fff;font-size:15.5px;font-weight:700;cursor:pointer;}
.btn-primary:active{background:var(--brand-dark);}
.btn-sec{width:100%;padding:12px;border:1.5px solid #d1d5db;border-radius:999px;background:#fff;color:#111827;font-size:14px;font-weight:700;cursor:pointer;}

/* PIN Screen */
.pin-screen{background:#fff;min-height:100vh;display:flex;flex-direction:column;justify-content:space-between;}
.pin-top{padding:12px 16px;border-bottom:1px solid var(--line);display:flex;align-items:center;justify-content:space-between;}
.pin-bank{font-size:14px;font-weight:700;color:#111827;}
.pin-upi-tag{font-size:12px;font-weight:900;color:#1e3a8a;background:#e0e7ff;padding:4px 9px;border-radius:6px;letter-spacing:.06em;}
.pin-meta{background:#f8fafc;padding:12px 16px;display:flex;justify-content:space-between;font-size:13px;border-bottom:1px solid var(--line);}
.pin-center{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;padding:24px 16px;}
.pin-lbl{font-size:13px;font-weight:700;letter-spacing:.08em;color:#374151;margin-bottom:20px;}
.pin-dots{display:flex;gap:18px;margin-bottom:14px;}
.pdot{width:18px;height:18px;border-radius:50%;border:2px solid #9ca3af;transition:all .12s;}
.pdot.filled{background:#1e3a8a;border-color:#1e3a8a;}
.pin-err{font-size:12.5px;color:#dc2626;font-weight:600;min-height:18px;margin-top:6px;}
.keypad{display:grid;grid-template-columns:repeat(3,1fr);background:#f1f5f9;border-top:1px solid #e2e8f0;}
.kbtn{padding:18px 0;font-size:23px;font-weight:600;color:#1e293b;background:#f8fafc;border:0.5px solid #e2e8f0;cursor:pointer;}
.kbtn:active{background:#e2e8f0;}
.kbtn.submit{background:#1e3a8a;color:#fff;font-size:22px;}

/* Receipt */
.rcpt{min-height:100vh;background:#fff;display:flex;flex-direction:column;align-items:center;justify-content:space-between;padding:44px 20px 26px;text-align:center;}
.rcpt-circle{width:84px;height:84px;border-radius:50%;display:flex;align-items:center;justify-content:center;margin:0 auto 16px;animation:pop .32s ease;}
.rcpt-circle.ok{background:#16a34a;color:#fff;box-shadow:0 8px 24px rgba(22,163,74,.3);}
.rcpt-circle.hold{background:#f59e0b;color:#fff;box-shadow:0 8px 24px rgba(245,158,11,.3);}
@keyframes pop{0%{transform:scale(.5);opacity:.2;}70%{transform:scale(1.08);}100%{transform:scale(1);opacity:1;}}
.rcpt-title{font-size:21px;font-weight:800;margin-bottom:6px;}
.rcpt-amt{font-size:40px;font-weight:900;color:#111827;margin:8px 0 4px;}
.rcpt-to{font-size:15px;font-weight:700;color:#111827;}
.rcpt-upi{font-size:12.5px;color:var(--muted);margin-bottom:18px;}
.rcpt-box{width:100%;background:#f8fafc;border:1px solid var(--line);border-radius:14px;padding:14px;text-align:left;font-size:12.5px;color:#374151;}
.rrow{display:flex;justify-content:space-between;padding:6px 0;border-bottom:1px dashed #e5e7eb;}
.rrow:last-child{border-bottom:none;}

/* History */
.hitem{display:flex;align-items:center;gap:12px;padding:12px 0;border-bottom:1px solid #f1f5f9;cursor:pointer;}
.hitem:last-child{border-bottom:none;}
.hico{width:40px;height:40px;border-radius:12px;display:flex;align-items:center;justify-content:center;font-weight:800;font-size:16px;flex-shrink:0;}
.hico.paid{background:#eef2ff;color:#4338ca;}
.hico.held{background:#fef3c7;color:#b45309;}
.hmid{flex:1;min-width:0;}
.hname{font-size:14px;font-weight:700;color:#111827;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.hsub{font-size:11.5px;color:var(--muted);margin-top:2px;}
.hright{text-align:right;}
.hamt{font-size:14.5px;font-weight:800;color:#111827;}
.hstat{font-size:10.5px;font-weight:700;margin-top:2px;}

/* Scan QR */
.scan-wrap{background:#090d16;color:#fff;min-height:100vh;padding:16px;}
.scan-box{width:248px;height:248px;margin:20px auto 14px;border-radius:20px;border:3px solid #a855f7;position:relative;overflow:hidden;display:flex;align-items:center;justify-content:center;background:#111827;}
.scan-box video{width:100%;height:100%;object-fit:cover;position:absolute;inset:0;}
.scan-line{position:absolute;left:12px;right:12px;height:2.5px;background:#22c55e;box-shadow:0 0 12px #22c55e;animation:scan 2s linear infinite;z-index:2;}
@keyframes scan{0%{top:16px;}50%{top:224px;}100%{top:16px;}}
.qr-card{background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.15);border-radius:14px;padding:12px 14px;margin-top:10px;display:flex;justify-content:space-between;align-items:center;cursor:pointer;}

/* Toast & Sheet */
.toast{position:fixed;bottom:80px;left:50%;transform:translateX(-50%);background:#111827;color:#fff;padding:10px 18px;border-radius:999px;font-size:12.5px;font-weight:600;z-index:120;display:none;white-space:nowrap;}
.modal-bg{position:fixed;inset:0;background:rgba(0,0,0,.45);display:none;align-items:flex-end;justify-content:center;z-index:90;}
.modal-bg.open{display:flex;}
.sheet{width:100%;max-width:440px;background:#fff;border-radius:22px 22px 0 0;padding:18px 16px 26px;max-height:85vh;overflow-y:auto;}
.sheet-h{display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;}
.pill-k{font-size:10.5px;font-weight:700;padding:3px 9px;border-radius:999px;background:#ecfdf5;color:#15803d;}
.pill-k.off{background:#fffbeb;color:#b45309;}
</style>
</head>
<body>

<div class="splash" id="splash">
  <div class="sp-logo">₹</div>
  <div class="sp-title">KavachPay</div>
  <div class="sp-sub">FAST UPI • KAVACH-ZERO PROTECTED</div>
</div>

<div class="app">

  <!-- 1. HOME -->
  <div id="scr-home" class="screen active">
    <div class="topbar">
      <div class="tb-row">
        <div class="tb-left" onclick="openProfileSheet()">
          <div class="avatar-top">₹</div>
          <div>
            <div class="app-title">KavachPay</div>
            <div class="app-sub"><span class="dot-g" style="width:6px;height:6px;margin-right:1px;"></span> user@kavachbank</div>
          </div>
        </div>
        <div class="tb-icons">
          <button class="icon-btn" onclick="openQrModal()" title="My QR">▦</button>
          <button class="icon-btn" onclick="openLedgerSheet()" title="Bank Ledger & Shield">🛡</button>
        </div>
      </div>
      <div class="search-bar" onclick="openUpiForm('upi')">
        <svg viewBox="0 0 24 24" fill="none" stroke-width="2.2"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/></svg>
        <span>Pay by name, phone number or UPI ID</span>
      </div>
    </div>

    <div class="promo" onclick="openLedgerSheet()">
      <div>
        <b>UPI Scam Guard Active</b>
        <span>Every payment auto-checked before money leaves your bank</span>
      </div>
      <div class="promo-badge">ACTIVE ✓</div>
    </div>

    <div class="sec">
      <div class="sec-h">
        <div class="sec-t">Transfer Money</div>
        <div class="sec-link" onclick="openBalanceCheck()">Check Balance</div>
      </div>
      <div class="grid4">
        <div class="tile" onclick="openScan()">
          <div class="tile-ico"><svg viewBox="0 0 24 24"><path d="M4 7V5a1 1 0 0 1 1-1h2M17 4h2a1 1 0 0 1 1 1v2M20 17v2a1 1 0 0 1-1 1h-2M7 20H5a1 1 0 0 1-1-1v-2M4 12h16"/></svg></div>
          <div class="tile-lbl">Scan any QR</div>
        </div>
        <div class="tile" onclick="openUpiForm('mobile')">
          <div class="tile-ico"><svg viewBox="0 0 24 24"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg></div>
          <div class="tile-lbl">To Mobile</div>
        </div>
        <div class="tile" onclick="openUpiForm('bank')">
          <div class="tile-ico"><svg viewBox="0 0 24 24"><path d="M3 10l9-6 9 6M4 10v8M9 10v8M15 10v8M20 10v8M2 18h20"/></svg></div>
          <div class="tile-lbl">To Bank / UPI</div>
        </div>
        <div class="tile" onclick="openBalanceCheck()">
          <div class="tile-ico"><svg viewBox="0 0 24 24"><rect x="3" y="6" width="18" height="12" rx="2"/><circle cx="12" cy="12" r="2.5"/></svg></div>
          <div class="tile-lbl">Check Balance</div>
        </div>
      </div>
    </div>

    <div class="upi-strip">
      <div class="strip-chip" onclick="openProfileSheet()"><span><span class="dot-g"></span>Kavach Bank ••2601</span><span style="color:#5f259f;">›</span></div>
      <div class="strip-chip" onclick="showToast('UPI Lite ready for instant payments')"><span>UPI Lite: ₹2,000</span><span style="color:#5f259f;">+</span></div>
    </div>

    <div class="sec">
      <div class="sec-h">
        <div class="sec-t">People</div>
        <div class="sec-link" onclick="openUpiForm('upi')">New Payment</div>
      </div>
      <div class="people" id="peopleGrid"></div>
    </div>

    <div class="sec">
      <div class="sec-h"><div class="sec-t">Recharge & Pay Bills</div></div>
      <div class="grid4">
        <div class="tile" onclick="startPay('Jio Prepaid','jio@okaxis',299,'Mobile Recharge')">
          <div class="tile-ico alt"><svg viewBox="0 0 24 24"><rect x="7" y="2" width="10" height="20" rx="2"/><path d="M12 18h.01"/></svg></div>
          <div class="tile-lbl">Mobile Recharge</div>
        </div>
        <div class="tile" onclick="startPay('APSPDCL Power','apspdcl@sbi',1420,'Electricity Bill')">
          <div class="tile-ico alt"><svg viewBox="0 0 24 24"><path d="M13 2L3 14h7l-1 8 10-12h-7l1-8z"/></svg></div>
          <div class="tile-lbl">Electricity</div>
        </div>
        <div class="tile" onclick="startPay('Tata Play DTH','tataplay@hdfc',450,'DTH Recharge')">
          <div class="tile-ico alt"><svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="12" rx="2"/><path d="M8 21h8M12 17v4"/></svg></div>
          <div class="tile-lbl">DTH</div>
        </div>
        <div class="tile" onclick="startPay('NHAI FASTag','fastag@icici',500,'FASTag Topup')">
          <div class="tile-ico alt"><svg viewBox="0 0 24 24"><path d="M5 17h14l-1.5-6h-11L5 17z"/><circle cx="7.5" cy="17" r="1.5"/><circle cx="16.5" cy="17" r="1.5"/></svg></div>
          <div class="tile-lbl">FASTag</div>
        </div>
      </div>
    </div>

    <div class="sec" style="margin-bottom:16px;">
      <div class="sec-h">
        <div class="sec-t">Recent Transactions</div>
        <div class="sec-link" onclick="showTab('scr-history')">View All</div>
      </div>
      <div id="homeRecent" style="font-size:13px;color:var(--muted);">No transactions yet. Tap a contact to pay.</div>
    </div>
  </div>

  <!-- 2. HISTORY -->
  <div id="scr-history" class="screen">
    <div class="subhead" style="justify-content:space-between;">
      <div style="font-size:18px;font-weight:800;">Transaction History</div>
      <button class="icon-btn" style="background:#f3f4f6;color:#5f259f;" onclick="openLedgerSheet()" title="Real Bank Ledger">🛡</button>
    </div>
    <div class="sec" style="margin-bottom:16px;">
      <div id="histList" style="font-size:13px;color:var(--muted);">No transactions yet.</div>
    </div>
  </div>

  <!-- 3. SCAN QR (Live Camera + Sample QRs) -->
  <div id="scr-scan" class="screen scan-wrap">
    <div style="display:flex;align-items:center;justify-content:space-between;">
      <button class="back" style="color:#fff;" onclick="closeScan()">←</button>
      <div style="font-weight:700;font-size:16px;">Scan any QR Code</div>
      <span style="width:28px;"></span>
    </div>
    <div class="scan-box">
      <video id="qrVideo" autoplay playsinline muted></video>
      <div class="scan-line"></div>
      <div id="qrCamNote" style="font-size:12px;color:#cbd5e1;text-align:center;padding:0 18px;z-index:1;">Align merchant QR inside frame</div>
    </div>
    <div style="font-size:12px;color:#94a3b8;text-align:center;margin-bottom:10px;">Tap a QR below for instant live demo:</div>
    <div class="qr-card" onclick="closeScan();startPay('Sri Lakshmi Kirana','kirana.store@okhdfcbank',450,'Groceries')">
      <div><div style="font-weight:700;">Sri Lakshmi Kirana</div><div style="font-size:11.5px;color:#94a3b8;">kirana.store@okhdfcbank</div></div>
      <div style="color:#86efac;font-weight:700;">₹450 →</div>
    </div>
    <div class="qr-card" onclick="closeScan();startPay('Cyber Escrow Cell','cbi-escrow@fakebank',25000,'Digital arrest warrant CBI AnyDesk OTP')">
      <div><div style="font-weight:700;">Unknown Verification QR</div><div style="font-size:11.5px;color:#94a3b8;">cbi-escrow@fakebank</div></div>
      <div style="color:#fbbf24;font-weight:700;">₹25,000 →</div>
    </div>
  </div>

  <!-- 4. PAY TO UPI / MOBILE / BANK -->
  <div id="scr-upi" class="screen" style="background:#fff;">
    <div class="subhead">
      <button class="back" onclick="showTab('scr-home')">←</button>
      <div style="font-size:17px;font-weight:800;">Send Money</div>
    </div>
    <div style="padding:16px;">
      <div class="tabs">
        <div class="tab active" id="tab-upi" onclick="switchPayTab('upi')">UPI ID</div>
        <div class="tab" id="tab-mobile" onclick="switchPayTab('mobile')">Mobile No.</div>
        <div class="tab" id="tab-bank" onclick="switchPayTab('bank')">Bank / IFSC</div>
      </div>
      <div class="field"><label>Recipient Name</label><input id="uName" placeholder="e.g., Ramesh Kumar" value="Ramesh Kumar"></div>
      <div class="field"><label id="uIdLbl">UPI ID</label><input id="uId" placeholder="example@okaxis" value="ramesh@okaxis"></div>
      <div class="field" id="ifscField" style="display:none;"><label>IFSC Code</label><input id="uIfsc" placeholder="SBIN0001234" value="SBIN0001234"></div>
      <div class="field"><label>Note (Optional)</label><input id="uNote" placeholder="What's this for?"></div>
      <button class="btn-primary" onclick="proceedFromUpi()">Continue</button>
    </div>
  </div>

  <!-- 5. AMOUNT SCREEN -->
  <div id="scr-pay" class="screen" style="background:#fff;">
    <div class="subhead">
      <button class="back" onclick="showTab('scr-home')">←</button>
      <div>
        <div style="font-size:15px;font-weight:700;" id="pTopName">Paying...</div>
        <div style="font-size:11.5px;color:var(--muted);" id="pTopUpi">upi@bank</div>
      </div>
    </div>
    <div class="pay-body">
      <div class="pay-ava" id="pAva" style="background:#5f259f;">R</div>
      <div class="pay-name" id="pName">Recipient</div>
      <div class="pay-upi" id="pUpi">upi@bank</div>

      <div class="amt-wrap">
        <span class="amt-rs">₹</span>
        <input id="pAmt" class="amt-inp" type="number" inputmode="numeric" value="500" oninput="updatePayBtn()">
      </div>
      <input id="pNote" class="note-inp" placeholder="Add a note">

      <div class="qchips">
        <div class="qchip" onclick="setAmt(100)">₹100</div>
        <div class="qchip" onclick="setAmt(500)">₹500</div>
        <div class="qchip" onclick="setAmt(2000)">₹2,000</div>
        <div class="qchip" onclick="setAmt(25000)">₹25,000</div>
      </div>
    </div>
    <div class="pay-dock">
      <div class="bank-row">
        <span><b>Kavach Bank</b> ••2601</span>
        <span style="color:var(--brand);font-weight:600;font-size:11.5px;">KAVACH Protected</span>
      </div>
      <button class="btn-primary" id="payNowBtn" onclick="openPinScreen()">Proceed to Pay ₹500</button>
    </div>
  </div>

  <!-- 6. AUTHENTIC 4-DIGIT UPI PIN SCREEN -->
  <div id="scr-pin" class="screen">
    <div class="pin-screen">
      <div>
        <div class="pin-top">
          <div>
            <div style="font-size:11px;color:#64748b;font-weight:600;">KAVACH BANK ••2601</div>
            <div class="pin-bank" id="pinToLabel">To: Recipient</div>
          </div>
          <div class="pin-upi-tag">UPI</div>
        </div>
        <div class="pin-meta">
          <span style="color:#475569;">Sending:</span>
          <b id="pinAmtLabel">₹500.00</b>
        </div>
      </div>

      <div class="pin-center">
        <div class="pin-lbl">ENTER 4-DIGIT UPI PIN</div>
        <div class="pin-dots">
          <div class="pdot" id="d0"></div>
          <div class="pdot" id="d1"></div>
          <div class="pdot" id="d2"></div>
          <div class="pdot" id="d3"></div>
        </div>
        <div class="pin-err" id="pinErr"></div>
        <button onclick="showScreen(pinMode==='balance'?'scr-home':'scr-pay')" style="margin-top:16px;background:none;border:none;color:#64748b;font-size:12.5px;font-weight:600;cursor:pointer;">Cancel</button>
      </div>

      <div class="keypad">
        <button class="kbtn" onclick="pressKey('1')">1</button>
        <button class="kbtn" onclick="pressKey('2')">2</button>
        <button class="kbtn" onclick="pressKey('3')">3</button>
        <button class="kbtn" onclick="pressKey('4')">4</button>
        <button class="kbtn" onclick="pressKey('5')">5</button>
        <button class="kbtn" onclick="pressKey('6')">6</button>
        <button class="kbtn" onclick="pressKey('7')">7</button>
        <button class="kbtn" onclick="pressKey('8')">8</button>
        <button class="kbtn" onclick="pressKey('9')">9</button>
        <button class="kbtn" onclick="pressKey('back')">⌫</button>
        <button class="kbtn" onclick="pressKey('0')">0</button>
        <button class="kbtn submit" onclick="submitPin()">✓</button>
      </div>
    </div>
  </div>

  <!-- 7. RECEIPT -->
  <div id="scr-receipt" class="screen">
    <div class="rcpt">
      <div style="width:100%;">
        <div id="rcptIcon" class="rcpt-circle ok">
          <svg width="42" height="42" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6L9 17l-5-5"/></svg>
        </div>
        <div id="rcptTitle" class="rcpt-title" style="color:#15803d;">Paid Successfully</div>
        <div id="rcptSub" style="font-size:12.5px;color:var(--muted);">Sent securely via KavachPay UPI</div>
        <div id="rcptAmt" class="rcpt-amt">₹500</div>
        <div id="rcptTo" class="rcpt-to">Recipient</div>
        <div id="rcptUpi" class="rcpt-upi">upi@bank</div>

        <div class="rcpt-box">
          <div class="rrow"><span>UPI Ref No.</span><b id="rcptRef">-</b></div>
          <div class="rrow"><span>Time</span><b id="rcptTime">-</b></div>
          <div class="rrow"><span>Debited From</span><b>Kavach Bank ••2601</b></div>
          <div class="rrow"><span>Status</span><b id="rcptStatus" style="color:#16a34a;">Completed</b></div>
        </div>
      </div>

      <div style="width:100%;display:flex;flex-direction:column;gap:10px;margin-top:20px;">
        <button class="btn-sec" onclick="shareReceipt()">Share Receipt</button>
        <button class="btn-primary" onclick="showTab('scr-home')">Done</button>
      </div>
    </div>
  </div>

  <!-- Bottom Nav -->
  <div class="bnav" id="bottomNav">
    <div class="bn active" id="nav-home" onclick="showTab('scr-home')">
      <svg viewBox="0 0 24 24"><path d="M3 10.5L12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/></svg>
      <span>Home</span>
    </div>
    <div class="bn" id="nav-scan" onclick="openScan()">
      <div class="bn-scan">
        <svg viewBox="0 0 24 24"><path d="M4 7V5a1 1 0 0 1 1-1h2M17 4h2a1 1 0 0 1 1 1v2M20 17v2a1 1 0 0 1-1 1h-2M7 20H5a1 1 0 0 1-1-1v-2M4 12h16"/></svg>
      </div>
    </div>
    <div class="bn" id="nav-history" onclick="showTab('scr-history')">
      <svg viewBox="0 0 24 24"><path d="M12 8v4l3 2"/><circle cx="12" cy="12" r="9"/></svg>
      <span>History</span>
    </div>
  </div>

</div>

<div class="modal-bg" id="sheetModal" onclick="if(event.target===this)closeSheet()">
  <div class="sheet" id="sheetBody"></div>
</div>
<div class="toast" id="toast"></div>

<script>
const CONTACTS = [
  {name:'Amma', upi:'amma@okaxis', color:'#e11d48', note:'Home'},
  {name:'Ramesh', upi:'ramesh@ybl', color:'#2563eb', note:'Dinner'},
  {name:'Priya', upi:'priya@oksbi', color:'#7c3aed', note:''},
  {name:'Kirana', upi:'kirana.store@okhdfcbank', color:'#059669', note:'Groceries'},
  {name:'Rahul', upi:'rahul@paytm', color:'#ea580c', note:''},
  {name:'Suresh', upi:'suresh@icici', color:'#0891b2', note:''},
  {name:'Hostel Fee', upi:'hostel.gis@sbi', color:'#4f46e5', note:'Rent'},
  {name:'CBI Escrow', upi:'cbi-escrow@fakebank', color:'#475569', note:'Digital arrest warrant CBI AnyDesk OTP'}
];

let curPay = {name:'', upi:'', color:'#5f259f', amount:500, note:''};
let lastReceipt = null;
let pinBuf = '';
let pinMode = 'pay';
let bankState = null;
let camStream = null;

setTimeout(()=>document.getElementById('splash').classList.add('hide'), 950);

function renderPeople(){
  document.getElementById('peopleGrid').innerHTML = CONTACTS.map((c,i)=>`
    <div class="person" onclick="pickContact(${i})">
      <div class="p-ava" style="background:${c.color};">${c.name[0]}</div>
      <div class="p-name">${c.name}</div>
    </div>
  `).join('');
}

function showScreen(id){
  document.querySelectorAll('.screen').forEach(s=>s.classList.remove('active'));
  document.getElementById(id).classList.add('active');
  const hideNav = ['scr-pay','scr-pin','scr-receipt','scr-upi','scr-scan'].includes(id);
  document.getElementById('bottomNav').style.display = hideNav ? 'none' : 'flex';
}

function showTab(id){
  stopCam();
  showScreen(id);
  document.getElementById('nav-home').classList.toggle('active', id==='scr-home');
  document.getElementById('nav-history').classList.toggle('active', id==='scr-history');
  refreshState();
}

async function openScan(){
  showScreen('scr-scan');
  try{
    camStream = await navigator.mediaDevices.getUserMedia({video:{facingMode:'environment'}});
    document.getElementById('qrVideo').srcObject = camStream;
    document.getElementById('qrCamNote').textContent = '';
  }catch(e){
    document.getElementById('qrCamNote').textContent = 'Camera unavailable — tap a sample QR below';
  }
}
function stopCam(){
  if(camStream){ camStream.getTracks().forEach(t=>t.stop()); camStream=null; }
}
function closeScan(){ stopCam(); showTab('scr-home'); }

function switchPayTab(t){
  ['upi','mobile','bank'].forEach(k=>document.getElementById('tab-'+k).classList.toggle('active', k===t));
  const lbl = document.getElementById('uIdLbl');
  const inp = document.getElementById('uId');
  const ifsc = document.getElementById('ifscField');
  if(t==='upi'){ lbl.textContent='UPI ID'; inp.value='ramesh@okaxis'; inp.placeholder='example@okaxis'; ifsc.style.display='none'; }
  if(t==='mobile'){ lbl.textContent='10-Digit Mobile Number'; inp.value='9876543210'; inp.placeholder='9876543210'; ifsc.style.display='none'; }
  if(t==='bank'){ lbl.textContent='Bank Account Number'; inp.value='40281920331'; inp.placeholder='Account Number'; ifsc.style.display='block'; }
}

function openUpiForm(tab){
  switchPayTab(tab || 'upi');
  showScreen('scr-upi');
}

function proceedFromUpi(){
  const name = document.getElementById('uName').value.trim() || 'UPI User';
  let upi = document.getElementById('uId').value.trim();
  const note = document.getElementById('uNote').value.trim();
  if(!upi){ showToast('Enter recipient details'); return; }
  if(/^\d{10}$/.test(upi)) upi = upi + '@kavachupi';
  else if(/^\d{11,}$/.test(upi)) upi = upi.slice(-4) + '@' + (document.getElementById('uIfsc').value.trim()||'bank').slice(0,4).toLowerCase();
  curPay = {name, upi, color:'#2563eb', amount:500, note};
  openPayScreen();
}

function pickContact(i){
  const c = CONTACTS[i];
  curPay = {name:c.name, upi:c.upi, color:c.color, amount:c.upi.includes('fakebank')?25000:500, note:c.note||''};
  openPayScreen();
}

function startPay(name, upi, amount, note){
  curPay = {name, upi, color:'#5f259f', amount, note:note||''};
  openPayScreen();
}

function openPayScreen(){
  document.getElementById('pTopName').textContent = 'Paying ' + curPay.name;
  document.getElementById('pTopUpi').textContent = curPay.upi;
  document.getElementById('pAva').textContent = curPay.name[0].toUpperCase();
  document.getElementById('pAva').style.background = curPay.color;
  document.getElementById('pName').textContent = curPay.name;
  document.getElementById('pUpi').textContent = curPay.upi;
  document.getElementById('pAmt').value = curPay.amount;
  document.getElementById('pNote').value = curPay.note;
  updatePayBtn();
  showScreen('scr-pay');
}

function setAmt(v){ document.getElementById('pAmt').value = v; updatePayBtn(); }
function updatePayBtn(){
  const v = Number(document.getElementById('pAmt').value || 0);
  document.getElementById('payNowBtn').textContent = 'Proceed to Pay ₹' + v.toLocaleString('en-IN');
}

function openPinScreen(){
  const v = Number(document.getElementById('pAmt').value || 0);
  if(v <= 0){ showToast('Enter a valid amount'); return; }
  curPay.amount = v;
  curPay.note = document.getElementById('pNote').value.trim();
  pinMode = 'pay'; pinBuf = '';
  document.getElementById('pinToLabel').textContent = 'To: ' + curPay.name;
  document.getElementById('pinAmtLabel').textContent = '₹' + v.toLocaleString('en-IN') + '.00';
  document.getElementById('pinErr').textContent = '';
  updateDots(); showScreen('scr-pin');
}

function openBalanceCheck(){
  pinMode = 'balance'; pinBuf = '';
  document.getElementById('pinToLabel').textContent = 'Check Bank Balance';
  document.getElementById('pinAmtLabel').textContent = 'Kavach Bank ••2601';
  document.getElementById('pinErr').textContent = '';
  updateDots(); showScreen('scr-pin');
}

function pressKey(k){
  if(k==='back') pinBuf = pinBuf.slice(0,-1);
  else if(pinBuf.length < 4) pinBuf += k;
  document.getElementById('pinErr').textContent = '';
  updateDots();
}
function updateDots(){
  for(let i=0;i<4;i++) document.getElementById('d'+i).classList.toggle('filled', i<pinBuf.length);
}

function playUpiChime(){
  try{
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const now = ctx.currentTime;
    [[523.25,0],[659.25,0.11],[783.99,0.22]].forEach(([freq,t])=>{
      const o=ctx.createOscillator(), g=ctx.createGain();
      o.type='sine'; o.frequency.value=freq;
      g.gain.setValueAtTime(0.001,now+t);
      g.gain.exponentialRampToValueAtTime(0.18,now+t+0.02);
      g.gain.exponentialRampToValueAtTime(0.001,now+t+0.28);
      o.connect(g); g.connect(ctx.destination);
      o.start(now+t); o.stop(now+t+0.3);
    });
  }catch(e){}
}

async function submitPin(){
  if(pinBuf.length < 4){ document.getElementById('pinErr').textContent='Enter 4-digit UPI PIN'; return; }
  if(pinMode === 'balance'){
    if(pinBuf!=='1234' && pinBuf!=='9999'){
      document.getElementById('pinErr').textContent='Incorrect UPI PIN'; pinBuf=''; updateDots(); return;
    }
    await refreshState();
    showTab('scr-home');
    openSheet(`
      <div class="sheet-h"><b style="font-size:16px;">Bank Balance</b><button class="back" onclick="closeSheet()">×</button></div>
      <div style="text-align:center;padding:18px 0;">
        <div style="font-size:12.5px;color:#6b7280;">Kavach Bank ••2601</div>
        <div style="font-size:36px;font-weight:900;color:#111827;margin:8px 0;">₹${(bankState.victim_balance||0).toLocaleString('en-IN')}.00</div>
        <div style="font-size:12px;color:#16a34a;font-weight:600;">Available Balance</div>
      </div>
      <button class="btn-primary" onclick="closeSheet()">Done</button>
    `);
    return;
  }

  const res = await fetch('/api/bank/pay',{
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({to_name:curPay.name, to_upi:curPay.upi, amount:curPay.amount, note:curPay.note, pin:pinBuf})
  });
  const d = await res.json();
  if(d.mode === 'ERROR'){
    document.getElementById('pinErr').textContent = d.message; pinBuf=''; updateDots(); return;
  }
  lastReceipt = d.entry;
  showReceipt(d.entry, d.mode === 'HELD', true);
  refreshState();
}

function showReceipt(entry, isHeld, playSound){
  const ico = document.getElementById('rcptIcon');
  const title = document.getElementById('rcptTitle');
  const sub = document.getElementById('rcptSub');
  const st = document.getElementById('rcptStatus');
  if(isHeld){
    ico.className = 'rcpt-circle hold';
    ico.innerHTML = '<svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M12 9v4M12 17h.01M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/></svg>';
    title.textContent = 'Payment Held for Safety';
    title.style.color = '#b45309';
    sub.textContent = 'KAVACH-ZERO flagged this transfer (Risk ' + entry.risk + '/100)';
    st.textContent = 'Protected (15-min hold)';
    st.style.color = '#d97706';
  } else {
    ico.className = 'rcpt-circle ok';
    ico.innerHTML = '<svg width="42" height="42" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6L9 17l-5-5"/></svg>';
    title.textContent = 'Paid Successfully';
    title.style.color = '#15803d';
    sub.textContent = 'Sent securely via KavachPay UPI';
    st.textContent = 'Completed';
    st.style.color = '#16a34a';
    if(playSound) playUpiChime();
  }
  document.getElementById('rcptAmt').textContent = '₹' + entry.amount.toLocaleString('en-IN');
  document.getElementById('rcptTo').textContent = entry.to_name || entry.to;
  document.getElementById('rcptUpi').textContent = entry.to;
  document.getElementById('rcptRef').textContent = entry.tx_id;
  document.getElementById('rcptTime').textContent = entry.date_time || entry.time;
  showScreen('scr-receipt');
}

function shareReceipt(){
  if(!lastReceipt) return;
  const txt = `KavachPay UPI Receipt\nAmount: ₹${lastReceipt.amount}\nTo: ${lastReceipt.to_name} (${lastReceipt.to})\nRef: ${lastReceipt.tx_id}\nTime: ${lastReceipt.date_time}\nStatus: ${lastReceipt.display_status}`;
  if(navigator.share){ navigator.share({title:'KavachPay Receipt', text:txt}).catch(()=>{}); }
  else if(navigator.clipboard){ navigator.clipboard.writeText(txt); showToast('Receipt copied to clipboard'); }
}

function viewTxDetail(txId){
  const item = (bankState.ledger||[]).find(x=>x.tx_id===txId);
  if(!item) return;
  lastReceipt = item;
  showReceipt(item, item.display_status==='Held', false);
}

function renderHistoryItems(items){
  if(!items || !items.length) return '<div style="font-size:13px;color:#6b7280;text-align:center;padding:10px 0;">No transactions yet.</div>';
  return items.slice().reverse().map(x=>{
    const held = x.display_status === 'Held';
    return `<div class="hitem" onclick="viewTxDetail('${x.tx_id}')">
      <div class="hico ${held?'held':'paid'}">${held?'!':'↗'}</div>
      <div class="hmid">
        <div class="hname">Paid to ${x.to_name || x.to}</div>
        <div class="hsub">${x.date_time || x.time} &bull; ${x.tx_id.slice(0,12)}</div>
      </div>
      <div class="hright">
        <div class="hamt">₹${x.amount.toLocaleString('en-IN')}</div>
        <div class="hstat" style="color:${held?'#d97706':'#16a34a'};">${held?'Held':'Paid'}</div>
      </div>
    </div>`;
  }).join('');
}

async function refreshState(){
  try{
    bankState = await (await fetch('/api/bank/state')).json();
    const recent = (bankState.ledger || []).slice(-3);
    document.getElementById('homeRecent').innerHTML = renderHistoryItems(recent);
    document.getElementById('histList').innerHTML = renderHistoryItems(bankState.ledger || []);
  }catch(e){}
}

function openQrModal(){
  openSheet(`
    <div class="sheet-h"><b style="font-size:16px;">My UPI QR Code</b><button class="back" onclick="closeSheet()">×</button></div>
    <div style="text-align:center;padding:12px 0;">
      <div style="width:180px;height:180px;margin:0 auto 12px;border:2px solid #5f259f;border-radius:16px;display:flex;align-items:center;justify-content:center;font-size:13px;color:#5f259f;font-weight:700;background:#f9f5ff;">KAVACHPAY QR<br>user@kavachbank</div>
      <div style="font-weight:700;">Kavach User</div>
      <div style="font-size:12.5px;color:#6b7280;margin-bottom:10px;">user@kavachbank</div>
      <button class="btn-sec" onclick="navigator.clipboard&&navigator.clipboard.writeText('user@kavachbank');showToast('UPI ID copied')">Copy UPI ID</button>
    </div>
  `);
}

function openProfileSheet(){
  openSheet(`
    <div class="sheet-h"><b style="font-size:16px;">Profile &amp; Bank Account</b><button class="back" onclick="closeSheet()">×</button></div>
    <div style="padding:12px;background:#f8fafc;border-radius:12px;margin-bottom:10px;">
      <b>Kavach User</b><br><span style="font-size:12px;color:#6b7280;">user@kavachbank</span>
    </div>
    <div style="padding:12px;border:1px solid #e5e7eb;border-radius:12px;margin-bottom:10px;font-size:13px;">
      <b>Kavach Bank ••2601</b> (Primary)<br>
      <span style="color:#16a34a;font-size:12px;font-weight:600;">KAVACH-ZERO Auto-Protection: ON</span>
    </div>
    <button class="btn-sec" onclick="openLedgerSheet()">View Real Bank Ledger &amp; Bridge</button>
  `);
}

async function openLedgerSheet(){
  await refreshState();
  const br = bankState.last_bridge || {};
  const ok = !!br.connected;
  const rows = (bankState.ledger||[]).slice().reverse().map(x=>`
    <div style="padding:10px;border:1px solid #e5e7eb;border-radius:10px;margin-top:8px;font-size:12px;background:#f9fafb;">
      <b>${x.tx_id}</b> &bull; Risk <b>${x.risk}/100</b> &bull; ${x.ms} ms<br>
      ₹${x.amount.toLocaleString('en-IN')} → ${x.to}<br>
      <span style="font-weight:700;color:${x.status.includes('SETTLED_SAFE')?'#15803d':'#b45309'};">${x.status}</span>
    </div>
  `).join('') || '<div style="font-size:12.5px;color:#6b7280;margin-top:8px;">No bank settlements yet.</div>';

  openSheet(`
    <div class="sheet-h">
      <b style="font-size:15.5px;">Real Bank Ledger &amp; Bridge</b>
      <button class="back" onclick="closeSheet()">×</button>
    </div>
    <div style="display:flex;gap:8px;margin-bottom:12px;">
      <div style="flex:1;background:#ecfdf5;border:1px solid #86efac;border-radius:12px;padding:10px;text-align:center;">
        <div style="font-size:10.5px;color:#166534;font-weight:700;">REAL BALANCE</div>
        <div style="font-size:20px;font-weight:900;color:#15803d;">₹${(bankState.victim_balance||0).toLocaleString('en-IN')}</div>
      </div>
      <div style="flex:1;background:#fef2f2;border:1px solid #fca5a5;border-radius:12px;padding:10px;text-align:center;">
        <div style="font-size:10.5px;color:#991b1b;font-weight:700;">SCAMMER GOT</div>
        <div style="font-size:20px;font-weight:900;color:#dc2626;">₹${(bankState.scammer_balance||0).toLocaleString('en-IN')}</div>
      </div>
    </div>
    <div style="font-size:12px;margin-bottom:10px;">
      Bridge: <span class="pill-k ${ok?'':'off'}">${ok?'KAVACH-ZERO LIVE':'READY / FALLBACK'}</span>
      <div style="color:#6b7280;margin-top:4px;font-size:11.5px;">${br.source || ('Target: ' + (bankState.kavach_target || 'http://127.0.0.1:8000'))}</div>
    </div>
    <div style="max-height:220px;overflow-y:auto;">${rows}</div>
    <button onclick="resetDemo()" style="width:100%;margin-top:12px;padding:10px;border:1px solid #d1d5db;border-radius:10px;background:#fff;font-weight:700;cursor:pointer;">Reset Demo Bank (₹85,000 / ₹0)</button>
    <div style="text-align:center;font-size:10.5px;color:#9ca3af;margin-top:8px;">Demo PINs: 1234 = Normal &bull; 9999 = Secret Duress Freeze</div>
  `);
}

async function resetDemo(){
  await fetch('/api/bank/reset',{method:'POST'});
  await refreshState();
  openLedgerSheet();
  showToast('Balances reset to ₹85,000 / ₹0');
}

function openSheet(html){ document.getElementById('sheetBody').innerHTML=html; document.getElementById('sheetModal').classList.add('open'); }
function closeSheet(){ document.getElementById('sheetModal').classList.remove('open'); }
function showToast(msg){
  const t=document.getElementById('toast'); t.textContent=msg; t.style.display='block';
  clearTimeout(window._t); window._t=setTimeout(()=>t.style.display='none',2200);
}

renderPeople();
refreshState();
</script>
</body>
</html>"""


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8002"))
    uvicorn.run(app, host="0.0.0.0", port=port)