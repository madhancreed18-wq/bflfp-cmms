"""b642 — Auto Route bins PK01–PK06 on the Packing dashboard (BFLPC).

The BFLPC batching system (Auto Route, SQL Server 2014 on 192.168.101.1, database
auto_route, PC "BLUEFALO2") writes every bin transfer to thaisia.openbin_running. A row
with c_status = RUNNING and c_location_end = "BAGGING 0n" is the product now going into
packing bin PK0n; c_temp2 holds the product name in that bin.

That PC sits behind a firewall on its own network: this server cannot open a connection
to it. So the data is PUSHED out: tools/autoroute-push.ps1 runs on the Auto Route PC
(plain Windows PowerShell, nothing to install), reads the RUNNING rows every few seconds
and POSTs them to /api/autoroute/push — over the public link if the LAN is closed, the
same way LINE reaches /api/line/webhook. No login there; the push carries a token kept in
data/autoroute.json (made on first start, gitignored with the rest of data/).

The Packing dashboard asks GET /api/autoroute/pk-bins and draws the six bins. Nothing is
ever written to Auto Route.
"""
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from contextlib import closing

from fastapi import APIRouter, HTTPException, Request

from .config import DATA
from .db import db

log = logging.getLogger("cmms")
router = APIRouter(prefix="/api/autoroute")

CFG_PATH = os.path.join(DATA, "autoroute.json")
DEFAULT_CFG = {
    "enabled": True,
    "plant": "PC",                       # factories.code the bins belong to (BFLPC)
    "token": "",                         # filled with a random key on first start
    "stale_seconds": 30,                 # no push for this long = shown as "no data"
    "pk_source": "middleware",           # b699: who may update PK01–PK06: "middleware" (middleware-push.ps1)
                                         #       or "autoroute" (autoroute-push.ps1 on the Auto Route PC)
    "aging_hours": 36,                   # b698 Executive view: product in a storage bin longer = flagged
    "pk_empty_minutes": 30,              # b698 Executive view: a PK bin that feeds a line, empty longer = flagged
    # which packing machine(s) each bin feeds — names as in FG › Lists › machine
    "machines": {
        "PK01": ["Pack 1 - Rovema", "Pack 8 - Formfill Mini"],
        "PK02": ["Pack 2 - Form Fill"],
        "PK03": ["Pack 3 - Rotary Pack"],
        "PK04": ["Pack 4 - Statec"],
        "PK05": [],                      # no packing machine on this bin
        "PK06": ["Pack 6 - Chronos"],
    },
}
BINS = ("PK01", "PK02", "PK03", "PK04", "PK05", "PK06")
BIN_COLUMNS = ("c_location_end",)       # the packing bin is ALWAYS c_location_end ("BAGGING 0n")

_state = {"at": 0.0, "at_txt": "", "src": "", "bins": {}, "rows": 0, "agent_msg": ""}
# b698: all 30 packing bins (BG23–BG46 storage, PK01–PK06 buffer) from the middleware's pk_bin_log,
# sent by tools/middleware-push.ps1 in the same push as "bins"; drives the Executive view.
_tank = {"at": 0.0, "at_txt": "", "src": "", "bins": [], "yesterday_kg": None, "agent_msg": ""}
TANK_STATUS = ("FILLED", "EMPTY", "CLEANING", "BLOCKED")
_lock = threading.Lock()


# ---------------------------------------------------------------- settings
def load_cfg():
    cfg = dict(DEFAULT_CFG)
    try:
        if os.path.exists(CFG_PATH):
            with open(CFG_PATH, encoding="utf-8") as f:
                cfg.update(json.load(f) or {})
    except Exception as e:
        log.error("[autoroute] %s unreadable: %s", CFG_PATH, e)
        return dict(cfg, enabled=False)
    if not cfg.get("token"):             # first start: make the key the push script must send
        cfg["token"] = secrets.token_urlsafe(24)
        try:
            with open(CFG_PATH, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            log.info("[autoroute] settings written to %s — copy the token into autoroute-push.ps1", CFG_PATH)
        except Exception as e:
            log.warning("[autoroute] could not write %s: %s", CFG_PATH, e)
    return cfg


# ---------------------------------------------------------------- rows -> bins
def pk_of(v):
    """'BAGGING 01' / 'Bagging01' / 'BAGGING_1' / 'PK01' -> 'PK01'; anything else -> None."""
    if v is None:
        return None
    s = re.sub(r"[\s_\-.]", "", str(v).upper())
    m = re.match(r"^(?:BAGGING|BAG|PK)0*([1-6])$", s)
    return f"PK0{m.group(1)}" if m else None


def ts(v):
    """'20221031 151046' -> '2022-10-31 15:10:46' (anything else returned as text)."""
    s = ("" if v is None else str(v)).strip()
    m = re.match(r"^(\d{4})(\d{2})(\d{2})\s*(\d{2})(\d{2})(\d{2})?$", s)
    return f"{m[1]}-{m[2]}-{m[3]} {m[4]}:{m[5]}:{m[6] or '00'}" if m else s


def _txt(v):
    return "" if v is None else str(v).strip()[:200]


def _num(v):
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


def to_bins(rows, cols):
    """RUNNING rows (any order) -> {PK0n: job}. The latest start claims a bin."""
    rows = sorted((r for r in rows if isinstance(r, dict)),
                  key=lambda r: _txt(r.get("c_starttime_act")), reverse=True)
    bins = {}
    for r in rows:
        # Auto Route writes RUNNING01, RUNNING02 … (RUNNING + a step number) while a job is on
        if not _txt(r.get("c_status")).upper().startswith("RUNNING"):
            continue
        for col in cols:
            b = pk_of(r.get(col))
            if b:
                if b not in bins:
                    bins[b] = {
                        "product": _txt(r.get("c_temp2")),
                        "production_no": _txt(r.get("c_production_no")),
                        "formula_code": _txt(r.get("c_formula_code")),
                        "formula_name": _txt(r.get("c_formula_name")),
                        "formula_type": _txt(r.get("c_formula_type")),
                        "status": _txt(r.get("c_status")),
                        "source_bin": _txt(r.get("c_source_bin")),
                        "location": _txt(r.get(col)),
                        "start": ts(r.get("c_starttime_act")),
                        "last_update": ts(r.get("c_lastupdate")),
                        "batch_kg": _num(r.get("n_batchwt_act")),
                        "batch_count": _num(r.get("n_batch_count")),
                        "total_batch": _num(r.get("n_totalbatch")),
                        "operator": _txt(r.get("c_operator")),
                        "shift": _txt(r.get("c_shift_code")),
                    }
                break
    return bins


# ---------------------------------------------------------------- API
@router.post("/push")
async def push(req: Request):
    """Called by tools/autoroute-push.ps1 on the Auto Route PC. No login: the token decides."""
    cfg = load_cfg()
    if not cfg.get("enabled"):
        raise HTTPException(403, {"msg": "Auto Route link is switched off (data/autoroute.json)"})
    tok = req.headers.get("x-autoroute-token") or ""
    if not hmac.compare_digest(tok.encode(), str(cfg.get("token") or "").encode()):
        raise HTTPException(401, {"msg": "wrong token"})
    try:
        b = await req.json()
    except Exception:
        raise HTTPException(400, {"msg": "body must be JSON"})
    if not isinstance(b, dict):
        raise HTTPException(400, {"msg": "body must be a JSON object"})
    tank = b.get("bins")
    if isinstance(tank, list):                       # b698: middleware sends all 30 bins too
        if len(tank) > 200:
            raise HTTPException(400, {"msg": "bins: up to 200"})
        _tank_set(tank, b, req)
        if "rows" not in b:
            return {"ok": True, "tank": len(tank)}
    if str(cfg.get("pk_source") or "middleware").lower() == "middleware" and not isinstance(tank, list):
        # b699: PK01–PK06 now come from the middleware; a push from the Auto Route PC is accepted but not used
        return {"ok": True, "ignored": "pk_source is middleware", "bins": []}
    rows = b.get("rows")
    if not isinstance(rows, list) or len(rows) > 500:
        raise HTTPException(400, {"msg": "rows: a list of up to 500 rows"})
    bins = to_bins(rows, BIN_COLUMNS)
    with _lock:
        changed = {k: v.get("production_no") for k, v in bins.items()} != \
                  {k: v.get("production_no") for k, v in _state["bins"].items()}
        _state.update(at=time.time(), at_txt=time.strftime("%Y-%m-%d %H:%M:%S"),
                      src=_txt(b.get("host")) or (req.client.host if req.client else ""),
                      bins=bins, rows=len(rows), agent_msg=_txt(b.get("error")))
    if changed:
        log.info("[autoroute] bins now: %s", ", ".join(f"{k} {v['production_no']} {v['product']}"
                                                       for k, v in sorted(bins.items())) or "all idle")
    return {"ok": True, "bins": sorted(bins)}


def _tank_set(items, b, req):
    """b698: keep the latest middleware snapshot of every packing bin (one dict per bin)."""
    out = []
    for x in items:
        if not isinstance(x, dict):
            continue
        code = _txt(x.get("bin_code")).upper()[:10]
        if not re.match(r"^(BG\d{2}|PK0[1-6])$", code):
            continue
        st = _txt(x.get("status")).upper()
        out.append({
            "bin": code,
            "area": "BUFFER" if code.startswith("PK") else "STORAGE",
            "set_no": int(_num(x.get("set_no")) or 0) or None,
            "bin_no": int(_num(x.get("bin_no")) or 0) or None,
            "capacity_kg": _num(x.get("capacity_kg")),
            "status": st if st in TANK_STATUS else "EMPTY",
            "product_code": _txt(x.get("product_code")),
            "product_name": _txt(x.get("product_name")),
            "lot_no": _txt(x.get("lot_no")),
            "weight_kg": _num(x.get("weight_kg")),
            "updated_at": _txt(x.get("updated_at"))[:19],
            "since": _txt(x.get("since"))[:19],
            "note": _txt(x.get("note")),
        })
    out.sort(key=lambda r: (r["area"] != "STORAGE", r["bin"]))
    with _lock:
        _tank.update(at=time.time(), at_txt=time.strftime("%Y-%m-%d %H:%M:%S"),
                     src=_txt(b.get("host")) or (req.client.host if req.client else ""),
                     bins=out, yesterday_kg=_num(b.get("yesterday_storage_kg")),
                     agent_msg=_txt(b.get("error")))


def _plant_id(code):
    with closing(db()) as c:
        r = c.execute("SELECT id FROM factories WHERE code=?", (code,)).fetchone()
    return r[0] if r else None


def bins_now(fac):
    """b650: what is running into PK01–PK06 now, for plant fac (None = not the Auto Route plant).
    Used by the Packing dashboard (below) and the daily LINE card."""
    cfg = load_cfg()
    if not cfg.get("enabled") or fac != _plant_id(cfg.get("plant") or "PC"):
        return None
    with _lock:
        st = json.loads(json.dumps(_state))
    age = time.time() - st["at"] if st["at"] else None
    stale = int(cfg.get("stale_seconds") or 30)
    if age is None:
        ok, msg = False, "no data from the Auto Route PC yet (autoroute-push.ps1 not running?)"
    elif age > stale:
        ok, msg = False, f"no data for {int(age)} s — last at {st['at_txt'][11:]}"
    elif st["agent_msg"]:
        ok, msg = False, st["agent_msg"]
    else:
        ok, msg = True, ""
    mc = cfg.get("machines") or {}
    out = []
    for b in BINS:
        x = st["bins"].get(b) if ok else None
        out.append({"bin": b, "machines": mc.get(b) or [], "running": bool(x), **(x or {})})
    return {"show": True, "ok": ok, "msg": msg, "at": st["at_txt"], "src": st["src"], "bins": out}


@router.get("/pk-bins")
async def pk_bins(req: Request):
    """What is running into PK01–PK06 now. Only answered for the plant Auto Route belongs to."""
    from .fg import ctx
    u, fac, _ = ctx(req, "view")
    return bins_now(fac) or {"show": False}


@router.get("/overview")
async def overview(req: Request):
    """b698 Executive view of the Packing dashboard: all 30 bins as the middleware last sent them.
    Totals and alerts are worked out in the page; this only adds the limits and the bin → machine map."""
    from .fg import ctx
    u, fac, _ = ctx(req, "view")
    cfg = load_cfg()
    if not cfg.get("enabled") or fac != _plant_id(cfg.get("plant") or "PC"):
        return {"show": False}
    with _lock:
        st = json.loads(json.dumps(_tank))
    age = time.time() - st["at"] if st["at"] else None
    stale = int(cfg.get("stale_seconds") or 30)
    if age is None:
        ok, msg = False, "no data from the middleware yet (middleware-push.ps1 not running?)"
    elif age > stale:
        ok, msg = False, f"no data for {int(age)} s — last at {st['at_txt'][11:]}"
    elif st["agent_msg"]:
        ok, msg = False, st["agent_msg"]
    else:
        ok, msg = True, ""
    mc = cfg.get("machines") or {}
    for x in st["bins"]:
        x["machines"] = mc.get(x["bin"]) or []
    return {"show": True, "ok": ok, "msg": msg, "at": st["at_txt"], "src": st["src"],
            "now": time.strftime("%Y-%m-%d %H:%M:%S"), "bins": st["bins"],
            "yesterday_kg": st["yesterday_kg"],
            "aging_hours": float(cfg.get("aging_hours") or 36),
            "pk_empty_minutes": float(cfg.get("pk_empty_minutes") or 30)}


# make data/autoroute.json (with its token) as soon as the server starts, not on the first request
try:
    load_cfg()
except Exception:
    pass
