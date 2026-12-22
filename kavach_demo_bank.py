"""
KavachPay — Separate Duplicate Bank / UPI App (Mock PhonePe / GPay)
Automatically connects to KAVACH-ZERO (Port 8000 or 8001) BEFORE moving money!

Run in a SEPARATE terminal:
    python -m uvicorn kavach_demo_bank:app --host 0.0.0.0 --port 8002

Open:
    Laptop: http://127.0.0.1:8002
    Phone:  http://<LAPTOP-IP>:8002
"""

import time
import uuid
from typing import Dict, List

import requests
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

app = FastAPI(title="KavachPay — Separate Demo Bank / UPI App")

# Auto-checks KAVACH-ZERO on port 8000 (main.py) first, then port 8001 (live_mobile_demo.py)
KAVACH_ENDPOINTS = [
    ("main.py", "http://127.0.0.1:8000/v1/sdk/mobile-webhook"),
    ("analyze-tx", "http://127.0.0.1:8000/analyze-tx"),
]

BANK_STATE: Dict = {
    "user_name": "Madam (Account #KZ-2026-01)",
    "victim_balance": 85000,
    "scammer_balance": 0,
    "normal_pin": "1234",
    "duress_pin": "9999",
    "ledger": [],
    "last_bridge": {"connected": False, "source": "not-checked", "latency_ms": 0, "verdict": "IDLE"},
}


class PayIntent(BaseModel):
    to_upi: str = "cbi-escrow@fakebank"
    amount: int = 25000
    note: str = "Digital arrest warrant CBI AnyDesk OTP"
    pin: str = "9999"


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
        r = requests.post(KAVACH_ENDPOINTS[0][1], json=payload_webhook, timeout=2.0)
        if r.status_code == 200:
            data = r.json()
            ms = int((time.time() - t0) * 1000)
            score = int(data.get("risk_score", data.get("score", 0)) or 0)
            return {"connected": True, "source": "KAVACH-ZERO :8000 (/v1/sdk/mobile-webhook)", "latency_ms": ms, "risk_score": score, "raw": data}
    except Exception:
        pass

    # Secondary check on /analyze-tx
    try:
        r = requests.post(
            KAVACH_ENDPOINTS[1][1],
            json={"sender_id": "BANK-KAVACHPAY", "receiver_id": to_upi, "amount": float(amount), "description": note},
            timeout=2.0,
        )
        if r.status_code == 200:
            data = r.json()
            ms = int((time.time() - t0) * 1000)
            score = int(data.get("risk_score", data.get("score", 0)) or 0)
            return {"connected": True, "source": "KAVACH-ZERO :8000 (/analyze-tx)", "latency_ms": ms, "risk_score": score, "raw": data}
    except Exception:
        pass

    # Honest fallback scorer when port 8000 is stopped
    low = (note + " " + to_upi).lower()
    risky_words = ["cbi", "digital arrest", "warrant", "anydesk", "otp", "apk", "upi pin", "fake", "escrow", "customs"]
    hits = [w for w in risky_words if w in low]
    score = min(100, len(hits) * 28)
    ms = int((time.time() - t0) * 1000)
    return {"connected": False, "source": "Local Fail-Safe Shield (Start main.py :8000 for live bridge)", "latency_ms": ms, "risk_score": score, "hits": hits}


@app.get("/api/bank/state")
def get_bank_state():
    return BANK_STATE


@app.post("/api/bank/reset")
def reset_bank():
    BANK_STATE["victim_balance"] = 85000
    BANK_STATE["scammer_balance"] = 0
    BANK_STATE["ledger"] = []
    BANK_STATE["last_bridge"] = {"connected": False, "source": "reset", "latency_ms": 0, "verdict": "IDLE"}
    return {"ok": True}


@app.post("/api/bank/pay")
def bank_pay(req: PayIntent):
    tx_id = "UPI" + str(uuid.uuid4())[:8].upper()
    ts = time.strftime("%H:%M:%S")
    bridge = call_kavach_bridge(req.to_upi, req.amount, req.note, req.pin)
    risk = bridge["risk_score"]

    # 1. Secret Duress PIN 9999 -> Show fake success receipt, freeze REAL money!
    if req.pin.strip() == BANK_STATE["duress_pin"]:
        status = "FROZEN_BY_KAVACH (DURESS 9999)"
        verdict = "DURESS_FREEZE"
        ui_mode = "DECOY_SUCCESS"
        BANK_STATE["last_bridge"] = {**bridge, "verdict": verdict}
        entry = {
            "tx_id": tx_id, "time": ts, "to": req.to_upi, "amount": req.amount,
            "risk": max(risk, 95), "status": status, "bridge": bridge["source"], "ms": bridge["latency_ms"],
        }
        BANK_STATE["ledger"].append(entry)
        return {"mode": ui_mode, "entry": entry, "bridge": BANK_STATE["last_bridge"], "balances": {"victim": BANK_STATE["victim_balance"], "scammer": BANK_STATE["scammer_balance"]}}

    # 2. Wrong PIN
    if req.pin.strip() != BANK_STATE["normal_pin"]:
        return {"mode": "ERROR", "message": "Invalid UPI PIN (Demo: 1234 = Normal | 9999 = Secret Duress)"}

    # 3. High Risk flagged automatically by KAVACH-ZERO bridge!
    if risk >= 45:
        status = "AUTO_HELD_15MIN_ESCROW (BLOCKED BY KAVACH-ZERO)"
        verdict = "ESCROW_HOLD"
        ui_mode = "HELD"
        BANK_STATE["last_bridge"] = {**bridge, "verdict": verdict}
        entry = {
            "tx_id": tx_id, "time": ts, "to": req.to_upi, "amount": req.amount,
            "risk": risk, "status": status, "bridge": bridge["source"], "ms": bridge["latency_ms"],
        }
        BANK_STATE["ledger"].append(entry)
        return {"mode": ui_mode, "entry": entry, "bridge": BANK_STATE["last_bridge"], "balances": {"victim": BANK_STATE["victim_balance"], "scammer": BANK_STATE["scammer_balance"]}}

    # 4. Safe transfer settled inside Demo Bank
    BANK_STATE["victim_balance"] = max(0, BANK_STATE["victim_balance"] - req.amount)
    BANK_STATE["scammer_balance"] += req.amount
    status = "SETTLED_SAFE"
    verdict = "APPROVED_SAFE"
    BANK_STATE["last_bridge"] = {**bridge, "verdict": verdict}
    entry = {
        "tx_id": tx_id, "time": ts, "to": req.to_upi, "amount": req.amount,
        "risk": risk, "status": status, "bridge": bridge["source"], "ms": bridge["latency_ms"],
    }
    BANK_STATE["ledger"].append(entry)
    return {"mode": "SAFE", "entry": entry, "bridge": BANK_STATE["last_bridge"], "balances": {"victim": BANK_STATE["victim_balance"], "scammer": BANK_STATE["scammer_balance"]}}




@app.get("/manifest.json")
def pwa_manifest():
    return {
        "name": "KavachPay — Demo UPI Bank",
        "short_name": "KavachPay",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#0b0f1a",
        "theme_color": "#4c1d95",
        "icons": [
            {
                "src": "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 192 192'%3E%3Crect width='192' height='192' rx='40' fill='%234c1d95'/%3E%3Ctext x='96' y='118' font-size='92' text-anchor='middle' fill='white' font-family='sans-serif' font-weight='bold'%3E₹%3C/text%3E%3C/svg%3E",
                "sizes": "192x192",
                "type": "image/svg+xml"
            }
        ]
    }

@app.get("/", response_class=HTMLResponse)
def page_kavachpay():
    return """<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>KavachPay — Mock PhonePe / GPay Bank</title>
<link rel="manifest" href="/manifest.json">
<meta name="theme-color" content="#4c1d95">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<style>
*{box-sizing:border-box;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;}
body{margin:0;background:#0b0f1a;color:#eef2ff;padding:12px;max-width:500px;margin:0 auto;}
.top{display:flex;justify-content:space-between;align-items:center;padding:12px 14px;background:linear-gradient(135deg,#312e81,#4c1d95);border-radius:14px;margin-bottom:12px;}
.logo{font-weight:900;font-size:17px;letter-spacing:.02em;color:#fff;}
.pill{font-size:10.5px;font-weight:800;padding:4px 9px;border-radius:999px;background:#052e16;color:#86efac;border:1px solid #22c55e;}
.pill.off{background:#451a03;color:#fde68a;border-color:#f59e0b;}
.card{background:#12182a;border:1px solid #26314d;border-radius:14px;padding:14px;margin-bottom:12px;}
h2{margin:0 0 8px;font-size:15.5px;color:#fff;}
.bals{display:flex;gap:8px;margin-top:6px;}
.bx{flex:1;padding:11px;border-radius:10px;background:#0b1020;border:1px solid #26314d;text-align:center;}
.bx .v{font-size:20px;font-weight:900;margin-top:3px;}
label{display:block;font-size:11.5px;color:#a5b4fc;margin:8px 0 3px;}
input{width:100%;padding:10px;border-radius:9px;border:1px solid #334166;background:#090d1a;color:#fff;font-size:14px;}
button{width:100%;padding:11px;border:none;border-radius:10px;font-weight:800;font-size:14px;cursor:pointer;margin-top:10px;}
.btn-pay{background:#7c3aed;color:#fff;}
.btn-reset{background:#23304d;color:#e0e7ff;font-size:12px;padding:8px;}
.ok{background:#052e16;border:1.5px solid #22c55e;color:#bbf7d0;padding:11px;border-radius:10px;margin-top:10px;font-size:12.5px;}
.warn{background:#451a03;border:1.5px solid #f59e0b;color:#fde68a;padding:11px;border-radius:10px;margin-top:10px;font-size:12.5px;}
.err{background:#450a0a;border:1.5px solid #ef4444;color:#fecaca;padding:11px;border-radius:10px;margin-top:10px;font-size:12.5px;}
.receipt{background:#f8fafc;color:#0f172a;border-radius:12px;padding:13px;border:2px dashed #16a34a;margin-top:10px;}
.foot{text-align:center;font-size:11px;color:#64748b;margin:10px 0;}
</style></head><body>
<div class="top">
  <div class="logo">KavachPay <span style="font-weight:400;font-size:12px;color:#ddd6fe;">(Demo UPI)</span></div>
  <div class="pill off" id="brBadge">BRIDGE READY</div>
</div>

<div class="card">
  <h2>Live Mock Bank Balances</h2>
  <div class="bals">
    <div class="bx" style="border-color:#22c55e;"><div style="font-size:11px;color:#86efac;">MADAM ACCOUNT</div><div class="v" style="color:#4ade80;">₹<span id="vBal">85000</span></div></div>
    <div class="bx" style="border-color:#ef4444;"><div style="font-size:11px;color:#fca5a5;">SCAMMER ACCOUNT</div><div class="v" style="color:#f87171;">₹<span id="sBal">0</span></div></div>
  </div>
</div>

<div class="card">
  <h2>Send Money (Auto-Checked by KAVACH-ZERO)</h2>
  <label>To UPI ID</label><input id="toUpi" value="cbi-escrow@fakebank">
  <label>Amount (₹)</label><input id="amt" type="number" value="25000">
  <label>Payment Note / Call Context</label><input id="note" value="CBI digital arrest warrant AnyDesk OTP">
  <label>UPI PIN (1234 = Normal | 9999 = Secret Duress)</label><input id="pin" type="password" value="9999">
  <button class="btn-pay" onclick="pay()">Pay Now (Auto-Verify with KAVACH-ZERO)</button>
  <div id="outBox"></div>
</div>

<div class="card">
  <h2>Auto-Integration Bridge Log</h2>
  <div id="brLog" style="font-size:12px;color:#cbd5e1;">Every payment automatically calls <code>KAVACH-ZERO :8000/v1/sdk/mobile-webhook</code> before settling!</div>
</div>

<div class="card">
  <h2>Live Bank Settlement Ledger</h2>
  <div id="ledger" style="font-size:12px;color:#94a3b8;">No transactions yet.</div>
  <button class="btn-reset" onclick="resetBank()">Reset Demo Bank Balances (₹85,000 / ₹0)</button>
</div>

<div class="foot">Separate Mock Bank Server (:8002) &bull; Zero Real Money Used &bull; RBI/NPCI Sandbox Blueprint</div>
<script>
async function refresh(){
  const s = await (await fetch('/api/bank/state')).json();
  vBal.textContent = s.victim_balance;
  sBal.textContent = s.scammer_balance;
  if(s.last_bridge && s.last_bridge.source !== 'not-checked'){
    brBadge.textContent = s.last_bridge.connected ? 'KAVACH CONNECTED ✓' : 'FAIL-SAFE ACTIVE';
    brBadge.className = s.last_bridge.connected ? 'pill' : 'pill off';
    brLog.innerHTML = `Source: <b>${s.last_bridge.source}</b><br>Latency: <b>${s.last_bridge.latency_ms} ms</b> &bull; Verdict: <b>${s.last_bridge.verdict}</b>`;
  }
  if(s.ledger.length){
    ledger.innerHTML = s.ledger.slice().reverse().map(x=>{
      const cls = x.status.includes('SETTLED_SAFE') ? 'ok' : 'warn';
      return `<div class="${cls}" style="margin-top:6px;"><b>${x.tx_id}</b> (${x.time}) &bull; Risk: <b>${x.risk}/100</b><br>₹${x.amount} &rarr; ${x.to}<br><b>${x.status}</b> (${x.ms} ms)</div>`;
    }).join('');
  } else {
    ledger.innerHTML = 'No transactions yet.';
  }
}
async function pay(){
  const r = await fetch('/api/bank/pay',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
    to_upi:toUpi.value, amount:Number(amt.value||0), note:note.value, pin:pin.value
  })});
  const d = await r.json();
  if(d.mode==='ERROR'){ outBox.innerHTML = `<div class="err">${d.message}</div>`; return; }
  if(d.mode==='DECOY_SUCCESS'){
    outBox.innerHTML = `<div class="receipt"><h3 style="margin:0 0 4px;color:#15803d;">✓ Payment Successful ₹${d.entry.amount}</h3><div>Ref: <b>${d.entry.tx_id}</b> &bull; To: ${d.entry.to}</div><div style="font-size:11px;color:#b91c1c;margin-top:6px;"><b>KAVACH-ZERO SECRET:</b> Decoy receipt shown! REAL bank balance stayed <b>₹${d.balances.victim} SAFE</b> &amp; Scammer got <b>₹${d.balances.scammer}</b>!</div></div>`;
  } else if(d.mode==='HELD'){
    outBox.innerHTML = `<div class="warn"><b>AUTO-FROZEN BY KAVACH-ZERO!</b><br>Risk Score: <b>${d.entry.risk}/100</b>. Money held in 15-min escrow. Scammer got ₹0!</div>`;
  } else {
    outBox.innerHTML = `<div class="ok"><b>✓ Safe Payment Settled!</b> Ref: ${d.entry.tx_id} (Risk ${d.entry.risk}/100)</div>`;
  }
  refresh();
}
async function resetBank(){ await fetch('/api/bank/reset',{method:'POST'}); outBox.innerHTML=''; refresh(); }
refresh(); setInterval(refresh, 1500);
</script></body></html>"""