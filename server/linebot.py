"""System settings › LINE (b613) — alerts to a LINE group through the LINE Messaging API.

LINE Notify closed on 31 March 2025; its replacement is a LINE Official Account with the Messaging API.
Set-up (once):
  1. LINE Official Account Manager › Settings › Messaging API › Enable (creates the channel).
  2. LINE Developers Console › that channel › Messaging API tab: issue a long-lived Channel access token;
     Basic settings tab: copy the Channel secret. Paste both here (System settings › LINE).
  3. Same Messaging API tab: Webhook URL = https://<your public address>/api/line/webhook, Use webhook ON.
     In Official Account Manager › Settings: allow the account to join groups and multi-person chats.
  4. Invite the Official Account into the LINE group. LINE sends a "join" event here: the group ID is saved
     and the bot answers in the group (a reply — free). Pick that group as the target here, press Test.

Cost: the free Thai plan has a small monthly quota and a PUSH to a group counts once PER MEMBER. This page
shows this month's usage. send() is the one call other parts of the app use; it never blocks or raises.
Settings live in data/line.json (not in the database, so a database copy never carries the token).
"""
import base64
import datetime
import hashlib
import hmac
import json
import logging
import os
import threading
import urllib.error
import urllib.request

from fastapi import APIRouter, Request, HTTPException

from .auth import require_role
from .config import DATA

router = APIRouter(prefix="/api/line")
_log = logging.getLogger("cmms")
CFG = os.path.join(DATA, "line.json")
API = "https://api.line.me/v2/bot"
_lock = threading.Lock()


def _load():
    try:
        with open(CFG, encoding="utf-8") as f:
            d = json.load(f) or {}
    except Exception:
        d = {}
    d.setdefault("token", "")
    d.setdefault("secret", "")
    d.setdefault("target", "")
    d.setdefault("target_name", "")
    d.setdefault("enabled", False)
    d.setdefault("seen", [])            # chats the bot is in (from webhook events): {id, type, name, at}
    d.setdefault("last", {})            # last send: {at, ok, msg}
    d.setdefault("hook", {})            # b616: last call FROM LINE: {at, result, events}
    d.setdefault("public_url", "")      # b617: the app's public address (for the "open dashboard" button)
    d.setdefault("report", {})          # b617: daily packing report {on, time, fac, last_day, last_at, last_ok, last_msg}
    r = d["report"]
    r.setdefault("on", False)
    r.setdefault("time", "08:15")
    r.setdefault("fac", 0)
    return d


def _save(d):
    with _lock:
        tmp = CFG + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, CFG)


def _call(method, path, token, body=None, timeout=10):
    """LINE API call with the standard library. Returns (status, json-or-text)."""
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            return r.status, (json.loads(raw) if raw.strip().startswith("{") else raw)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw
    except Exception as e:                      # no internet, DNS, timeout …
        return 0, str(e)


def _err_text(st, res):
    if st == 0:
        return f"cannot reach LINE ({res})"
    msg = res.get("message") if isinstance(res, dict) else str(res)[:200]
    if st == 401:
        return "token is wrong or expired (401) — issue a new channel access token"
    if st == 429:
        return "monthly free messages used up, or too many requests (429)"
    if st == 400 and "to" in str(msg).lower():
        return f"the target is wrong — invite the Official Account into the group again ({msg})"
    return f"LINE answered {st}: {msg}"


def _texts(text):
    """One LINE message = up to 5000 characters; up to 5 message objects per request (still counted once per person)."""
    t = str(text or "").strip()
    parts = [t[i:i + 4900] for i in range(0, len(t), 4900)][:5] or ["(empty)"]
    return [{"type": "text", "text": p} for p in parts]


def send(text, wait=False):
    """Push `text` to the chosen LINE group. Never raises; returns True/False when wait=True.
    Use it for important events only — every push costs (members of the group) messages."""
    d = _load()
    if not (d["enabled"] and d["token"] and d["target"]):
        return False

    def run():
        st, res = _call("POST", "/message/push", d["token"], {"to": d["target"], "messages": _texts(text)})
        ok = st == 200
        if not ok:
            _log.error("[line] push failed: %s", _err_text(st, res))
        dd = _load()
        dd["last"] = {"at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "ok": ok,
                      "msg": "" if ok else _err_text(st, res)}
        _save(dd)
        return ok
    if wait:
        return run()
    threading.Thread(target=run, daemon=True).start()
    return True


def _admin(req):
    return require_role(req, "admin")


def _mask(s):
    return ("●●●● " + s[-4:]) if s else ""


@router.get("")
async def line_info(req: Request):
    _admin(req)
    d = _load()
    quota = used = None
    if d["token"]:
        st, q = _call("GET", "/message/quota", d["token"], timeout=6)
        if st == 200 and isinstance(q, dict):
            quota = q.get("value") if q.get("type") == "limited" else -1
        st, u = _call("GET", "/message/quota/consumption", d["token"], timeout=6)
        if st == 200 and isinstance(u, dict):
            used = u.get("totalUsage")
    return {"token": _mask(d["token"]), "secret": _mask(d["secret"]), "has_token": bool(d["token"]),
            "has_secret": bool(d["secret"]), "target": d["target"], "target_name": d["target_name"],
            "enabled": d["enabled"], "seen": d["seen"][-20:], "last": d["last"], "hook": d.get("hook") or {},
            "quota": quota, "used": used, "report": d["report"], "public_url": d["public_url"], "plants": _plants()}


@router.post("")
async def line_set(req: Request):
    """{token?, secret?, target?, target_name?, enabled?} — blank token / secret = keep the saved one."""
    _admin(req)
    b = await req.json()
    d = _load()
    for k in ("token", "secret"):
        v = str(b.get(k) or "").strip()
        if v:
            d[k] = v
    if "target" in b:
        d["target"] = str(b.get("target") or "").strip()[:80]
        d["target_name"] = str(b.get("target_name") or "").strip()[:80]
    if "enabled" in b:
        d["enabled"] = bool(b["enabled"])
    if b.get("forget_seen"):
        d["seen"] = []
    pu = str(b.get("public_url") or "").strip().rstrip("/")
    if pu.startswith("https://"):
        d["public_url"] = pu[:200]
    rp = b.get("report")
    if isinstance(rp, dict):
        r = d["report"]
        if "on" in rp:
            r["on"] = bool(rp["on"])
        t = str(rp.get("time") or "").strip()
        if t:
            try:
                hh, mm = [int(x) for x in t.split(":")[:2]]
                assert 0 <= hh < 24 and 0 <= mm < 60
            except Exception:
                raise HTTPException(400, {"msg": "เวลาไม่ถูกต้อง (bad time) — e.g. 08:15"})
            r["time"] = f"{hh:02d}:{mm:02d}"
        if "fac" in rp:
            r["fac"] = int(rp.get("fac") or 0)
    _save(d)
    return {"ok": True}


@router.post("/test")
async def line_test(req: Request):
    u = _admin(req)
    d = _load()
    if not d["token"]:
        raise HTTPException(400, {"msg": "ใส่ Channel access token ก่อน (save the channel access token first)"})
    if not d["target"]:
        raise HTTPException(400, {"msg": "เลือกกลุ่มก่อน — เชิญบัญชี LINE OA เข้ากลุ่ม แล้วเลือกที่นี่ (choose the group first)"})
    st, res = _call("POST", "/message/push", d["token"], {"to": d["target"], "messages": _texts(
        f"✅ BFL Smart Factory → LINE ทดสอบ / test\nโดย (by) {u.get('name') or u.get('username') or ''}\n"
        f"{datetime.datetime.now().strftime('%d/%m/%Y %H:%M')}")})
    d["last"] = {"at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "ok": st == 200,
                 "msg": "" if st == 200 else _err_text(st, res)}
    _save(d)
    if st != 200:
        raise HTTPException(400, {"msg": _err_text(st, res)})
    return {"ok": True}


@router.post("/webhook")
async def line_webhook(req: Request):
    """LINE calls this (no login). Checked with the channel secret (X-Line-Signature). Saves the group / room /
    user the event came from, and answers a 'join' in the group with a free reply."""
    body = await req.body()
    d = _load()
    sig = req.headers.get("x-line-signature", "")
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not d["secret"]:
        d["hook"] = {"at": now, "result": "no_secret", "events": 0}
        _save(d)
        return {"ok": True}          # not set up yet — LINE's "Verify" button still gets a 200
    good = base64.b64encode(hmac.new(d["secret"].encode(), body, hashlib.sha256).digest()).decode()
    if not hmac.compare_digest(good, sig):
        # b616: shown on the page — the channel secret saved here is not the one of the channel LINE is calling from
        d["hook"] = {"at": now, "result": "bad_signature" if sig else "no_signature", "events": 0}
        _save(d)
        _log.warning("[line] webhook refused: %s", d["hook"]["result"])
        raise HTTPException(401, "bad signature")
    try:
        events = json.loads(body.decode("utf-8")).get("events", [])
    except Exception:
        events = []
    d["hook"] = {"at": now, "result": "ok", "events": len(events),
                 "types": sorted({str(e.get("type")) for e in events})[:5]}
    changed = False
    for ev in events:
        src = ev.get("source") or {}
        typ = src.get("type")
        cid = src.get("groupId") or src.get("roomId") or src.get("userId")
        if not cid:
            continue
        name = ""
        if typ == "group" and d["token"]:
            st, s = _call("GET", f"/group/{cid}/summary", d["token"], timeout=6)
            if st == 200 and isinstance(s, dict):
                name = s.get("groupName", "")
        d["seen"] = [x for x in d["seen"] if x.get("id") != cid] + [{"id": cid, "type": typ, "name": name, "at": now}]
        changed = True
        if ev.get("type") == "join" and ev.get("replyToken") and d["token"]:
            _call("POST", "/message/reply", d["token"], {"replyToken": ev["replyToken"], "messages": _texts(
                "🔗 เชื่อมต่อกับ BFL Smart Factory แล้ว — ผู้ดูแลเลือกกลุ่มนี้ได้ที่ ตั้งค่าระบบ › LINE\n"
                "Connected to BFL Smart Factory — the admin can now pick this group in System settings › LINE")}, timeout=6)
    d["seen"] = d["seen"][-20:]
    _save(d)
    return {"ok": True}


# ════════ b617 — daily packing report to the LINE group (a Flex card) ════════
# Every morning at the set time (default 08:15) the card for the production day that ended at 08:00 is
# pushed: total, the three shifts, each packing machine, top products, problems, change vs the day before,
# and a button to the Packing dashboard. Same numbers as the dashboard (fg._pd_shift: pallets passed by the
# packing checker, by pc_at). One push = one message per group member.
def _plants():
    from .fg import conn
    try:
        from contextlib import closing
        with closing(conn()) as c:
            rows = [dict(r) for r in c.execute("SELECT id, code, name FROM factories ORDER BY id")]
            from .fg import plant_on
            return [r for r in rows if plant_on(c, r["id"])]
    except Exception:
        return []


def _kg(v):
    v = float(v or 0)
    return f"{v / 1000:,.1f} t" if v >= 1000 else f"{v:,.0f} kg"


def pack_report_data(fac, d):
    """The production day d (08:00 d → 08:00 d+1) of plant fac, as plain numbers."""
    from contextlib import closing
    from . import fg
    nowt = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with closing(fg.conn()) as c:
        f = c.execute("SELECT code, name FROM factories WHERE id=?", (fac,)).fetchone()
        shifts = {sh: fg._pd_shift(c, fac, d, sh, "", nowt) for sh in ("m", "a", "n")}
        t1 = fg._shift_window(d, "m")[0]
        t2 = fg._shift_window(d, "n")[1]
        base = """FROM fg_packing WHERE factory_id=? AND src<>'access' AND pc_status='approved' AND status<>'cancelled'
                  AND pc_at>=? AND pc_at<?"""
        mcs = [dict(r) for r in c.execute(
            f"""SELECT COALESCE(NULLIF(pack_machine,''),'-') m, COUNT(*) pallets, SUM(qty) bags, SUM(total_weight) kg,
                COUNT(DISTINCT product_code) products {base} GROUP BY 1 ORDER BY kg DESC""", (fac, t1, t2))]
        top = [dict(r) for r in c.execute(
            f"""SELECT product_code code, MAX(product_name) name, COUNT(*) pallets, SUM(total_weight) kg
                {base} GROUP BY product_code ORDER BY kg DESC LIMIT 5""", (fac, t1, t2))]
        prev = datetime.date.fromisoformat(d) - datetime.timedelta(days=1)
        p1, p2 = fg._shift_window(prev.isoformat(), "m")[0], fg._shift_window(prev.isoformat(), "n")[1]
        prev_kg = c.execute(f"SELECT COALESCE(SUM(total_weight),0) {base}", (fac, p1, p2)).fetchone()[0] or 0
    tot = {k: sum(_num(sh[k]) for sh in shifts.values()) for k in ("pallets", "bags", "kg", "waiting", "rejected", "blocked")}
    tot["lots"] = sum(len(sh["lots"]) for sh in shifts.values())
    for k in ("pallets", "bags", "kg"):       # b673: the total stays FG + SEMI; the two parts are shown in brackets
        tot["fg_" + k] = sum(_num(sh["fg"][k]) for sh in shifts.values())
        tot["so_" + k] = sum(_num(sh["so"][k]) for sh in shifts.values())
    try:                                   # b650: what is in the packing bins PK01–PK06 right now (Auto Route)
        from .autoroute import bins_now
        bins = bins_now(fac)
    except Exception:
        _log.exception("[line] packing bins")
        bins = None
    return {"d": d, "plant": dict(f) if f else {"code": "", "name": ""}, "shifts": shifts, "machines": mcs, "top": top,
            "total": tot, "prev_kg": prev_kg, "bins": bins,
            "bins_at": datetime.datetime.now().strftime("%H:%M")}


def _num(v):
    try:
        return float(v or 0)
    except Exception:
        return 0.0


def pack_report_flex(r, url=""):
    """Flex bubble (LINE's own card layout) + alt text for the notification line."""
    T = r["total"]
    dd = datetime.date.fromisoformat(r["d"])
    day = dd.strftime("%d/%m/%Y")
    chg = ""
    if r["prev_kg"]:
        p = (T["kg"] - r["prev_kg"]) / r["prev_kg"] * 100
        chg = f"{'▲' if p >= 0 else '▼'} {abs(p):.0f}% vs {(dd - datetime.timedelta(days=1)).strftime('%d/%m')}"
    txt = lambda t, **k: dict({"type": "text", "text": str(t) if str(t) else " ", "wrap": True}, **k)
    row = lambda a, b, c="", col="#1E293B", bold=False: {"type": "box", "layout": "horizontal", "spacing": "sm", "contents": [
        txt(a, size="sm", color="#475569", flex=5), txt(b, size="sm", color=col, align="end", flex=3, weight="bold" if bold else "regular"),
        txt(c or " ", size="xs", color="#94A3B8", align="end", flex=3)]}
    sep = {"type": "separator", "margin": "md"}
    head = lambda t: txt(t, size="sm", weight="bold", color="#0F172A", margin="md")
    SN = {"m": "เช้า Morning 08-16", "a": "บ่าย Afternoon 16-24", "n": "ดึก Night 00-08"}
    body = [head("กะ · Shifts")]          # b618: the total now sits first, in the orange header
    for sh in ("m", "a", "n"):
        x = r["shifts"][sh]
        body.append(row(SN[sh], _kg(x["kg"]), f"{x['pallets']} pal"))
        if x.get("so", {}).get("pallets"):     # b673: (FG … + SEMI …) under the shift
            body.append(txt(f"(FG {_kg(x['fg']['kg'])} + SEMI {_kg(x['so']['kg'])})", size="xxs", color="#94A3B8", align="end"))
    if r["machines"]:
        body += [sep, head("เครื่องแพค · Machines")]
        for m in r["machines"][:8]:
            body.append(row(m["m"], _kg(m["kg"]), f"{m['pallets']} pal"))
    if r["top"]:
        body += [sep, head("สินค้าสูงสุด · Top products")]
        for t in r["top"][:5]:
            body.append(row(t["name"] or t["code"], _kg(t["kg"]), f"{t['pallets']} pal"))
    issues = [("รอ Checker แพค · waiting check", T["waiting"]), ("FG ไม่รับ · rejected by FG", T["rejected"]),
              ("Checker บล็อก · checker blocks", T["blocked"])]
    body += [sep, head("ปัญหา · Issues")]
    for name, n in issues:
        body.append(row(name, f"{n:,.0f}", "", "#DC2626" if n else "#16A34A", True))
    B = r.get("bins")                      # b650: packing bins now — only the plant Auto Route belongs to
    if B:
        body += [sep, head(f"ถังบรรจุ · Packing bins (ตอนนี้ now {r.get('bins_at') or ''})")]
        if not B.get("ok"):
            body.append(txt("ไม่มีข้อมูลจาก Auto Route · no data from Auto Route", size="xs", color="#94A3B8"))
        else:
            for b in B["bins"]:
                mc = " + ".join(b.get("machines") or []) or "ไม่มีเครื่องแพค · no packing machine"
                prod = (b.get("product") or b.get("formula_name") or b.get("formula_code") or "-") if b.get("running") else "ว่าง · idle"
                body.append({"type": "box", "layout": "horizontal", "spacing": "sm", "contents": [
                    txt(b["bin"], size="sm", weight="bold", color="#1E3A8A" if b.get("running") else "#94A3B8", flex=2),
                    {"type": "box", "layout": "vertical", "flex": 7, "contents": [
                        txt(prod, size="sm", color="#1E293B" if b.get("running") else "#94A3B8"),
                        txt(("→ " + mc) + (f" · {b['production_no']}" if b.get("running") and b.get("production_no") else ""),
                            size="xxs", color="#94A3B8")]}]})
    bubble = {"type": "bubble", "size": "mega",
              "header": {"type": "box", "layout": "vertical", "backgroundColor": "#F97316", "paddingAll": "14px", "spacing": "xs", "contents": [
                  txt(f"ยอดแพครวม · Total packed  {r['plant'].get('code') or ''} · {day}", color="#FFEDD5", size="xs"),
                  txt(_kg(T["kg"]), color="#FFFFFF", weight="bold", size="3xl"),
                  txt(f"(FG {_kg(T['fg_kg'])} + SEMI {_kg(T['so_kg'])})", color="#FFFFFF", size="md", weight="bold"),
                  txt(f"{T['pallets']:,.0f} pallets · {T['bags']:,.0f} bags · {T['lots']} lots", color="#FFFFFF", size="sm"),
                  txt(chg or "—", color="#FFFFFF", size="xs", weight="bold"),
                  txt("📦 รายงานแพคกิ้ง · Packing report (08:00 → 08:00)", color="#FFEDD5", size="xxs")]},
              "body": {"type": "box", "layout": "vertical", "spacing": "sm", "contents": body}}
    if url.startswith("https://"):
        bubble["footer"] = {"type": "box", "layout": "vertical", "contents": [{"type": "button", "style": "primary", "color": "#1B75BC",
                            "height": "sm", "action": {"type": "uri", "label": "เปิดแดชบอร์ด · Open dashboard", "uri": url + "/fg.html#pkdash"}}]}
    alt = (f"📦 {_kg(T['kg'])} (FG {_kg(T['fg_kg'])} + SEMI {_kg(T['so_kg'])}) · {T['pallets']:,.0f} pallets — Packing {r['plant'].get('code') or ''} {day}"
           + (f" · {chg}" if chg else "") + (f" · ⚠ {T['rejected']:,.0f} rejected" if T["rejected"] else ""))[:390]
    return {"type": "flex", "altText": alt, "contents": bubble}


def _report_day(now=None):
    """The production day that ended at 08:00 today."""
    now = now or datetime.datetime.now()
    return (now.date() - datetime.timedelta(days=1)).isoformat()


def send_pack_report(d=None, fac=None, who="auto"):
    """Build + push the card. Returns (ok, message)."""
    cfg = _load()
    fac = int(fac or cfg["report"].get("fac") or 0)
    if not fac:
        ps = _plants()
        fac = ps[0]["id"] if ps else 0
    if not (cfg["token"] and cfg["target"]):
        return False, "LINE is not set up (token / group)"
    if not fac:
        return False, "no plant with FG Stock"
    d = d or _report_day()
    msg = pack_report_flex(pack_report_data(fac, d), cfg.get("public_url") or "")
    st, res = _call("POST", "/message/push", cfg["token"], {"to": cfg["target"], "messages": [msg]})
    ok = st == 200
    cfg = _load()
    cfg["report"].update(last_day=d, last_at=datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), last_ok=ok,
                         last_msg="" if ok else _err_text(st, res), last_by=who)
    cfg["last"] = {"at": cfg["report"]["last_at"], "ok": ok, "msg": cfg["report"]["last_msg"]}
    _save(cfg)
    if not ok:
        _log.error("[line] packing report %s failed: %s", d, cfg["report"]["last_msg"])
    else:
        _log.info("[line] packing report %s sent (%s)", d, who)
    return ok, cfg["report"]["last_msg"]


@router.get("/report/preview")
async def line_report_preview(req: Request, d: str = "", fac: int = 0):
    """The card's numbers + the Flex JSON, for the page's preview (nothing is sent)."""
    import asyncio
    _admin(req)
    cfg = _load()
    fac = int(fac or cfg["report"].get("fac") or 0) or ((_plants() or [{"id": 0}])[0]["id"])
    d = (d or _report_day())[:10]
    try:
        datetime.date.fromisoformat(d)
    except ValueError:
        raise HTTPException(400, {"msg": "bad date"})
    r = await asyncio.to_thread(pack_report_data, fac, d)
    return {"data": r, "flex": pack_report_flex(r, cfg.get("public_url") or ""), "fac": fac}


@router.get("/report/card")
async def line_report_card(req: Request, d: str = ""):
    """b701: the daily LINE card for the Packing dashboard's LINE preview — any FG user who can view
    the dashboard, for the plant they are in; read only, nothing is sent."""
    import asyncio
    from .fg import ctx
    u, fac, _ = ctx(req, "view")
    cfg = _load()
    last = _report_day()
    d = (d or last)[:10]
    try:
        datetime.date.fromisoformat(d)
    except ValueError:
        raise HTTPException(400, {"msg": "bad date"})
    r = await asyncio.to_thread(pack_report_data, fac, d)
    return {"d": d, "last": last, "flex": pack_report_flex(r, cfg.get("public_url") or "")}


@router.post("/report/send")
async def line_report_send(req: Request):
    """{d?, fac?} — push the card now (the admin's "Send now")."""
    import asyncio
    u = _admin(req)
    b = await req.json()
    ok, msg = await asyncio.to_thread(send_pack_report, (b.get("d") or "")[:10] or None, b.get("fac"),
                                      u.get("name") or u.get("username") or "admin")
    if not ok:
        raise HTTPException(400, {"msg": msg})
    return {"ok": True}


def _claim_day(d):
    """b628: the daily card goes out ONCE, however many copies of the server are running.
    The JSON flag (auto_day) is read and written by each copy on its own, so two servers
    — the Windows service plus a second one started by hand or from VS Code — both saw
    "not sent yet" in the same minute and both pushed the card. Creating a claim file is
    atomic on the disk: only the first copy succeeds, the other skips the day."""
    path = os.path.join(DATA, f"line-report-{d}.claim")
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    except Exception as e:                      # cannot write the claim: fall back to sending once
        _log.warning("[line] report claim %s: %s", d, e)
        return True
    try:
        os.write(fd, f"{os.getpid()} {datetime.datetime.now():%Y-%m-%d %H:%M:%S}".encode())
    finally:
        os.close(fd)
    # tidy claims older than two weeks
    try:
        cut = (datetime.date.today() - datetime.timedelta(days=14)).isoformat()
        for f in os.listdir(DATA):
            if f.startswith("line-report-") and f.endswith(".claim") and f[12:22] < cut:
                os.remove(os.path.join(DATA, f))
    except Exception:
        pass
    return True


@router.on_event("startup")
async def _report_loop():
    """Checks once a minute; sends once per day at/after the set time (a server that was off at that
    time sends when it starts, until 23:59 of the same day)."""
    import asyncio
    if os.environ.get("CMMS_LINE_REPORT", "1") == "0":
        return

    async def loop():
        await asyncio.sleep(30)
        while True:
            try:
                cfg = _load()
                r = cfg["report"]
                now = datetime.datetime.now()
                hh, mm = [int(x) for x in (r.get("time") or "08:15").split(":")[:2]]
                due = now.hour * 60 + now.minute >= hh * 60 + mm
                d = _report_day(now)
                if (r.get("on") and cfg["enabled"] and cfg["token"] and cfg["target"] and due
                        and r.get("auto_day") != d and _claim_day(d)):      # b628: one copy only
                    ok, _m = await asyncio.to_thread(send_pack_report, d, None, "auto")
                    cfg = _load()
                    cfg["report"]["auto_day"] = d          # once a day, even when it failed (the page shows why)
                    _save(cfg)
            except Exception as e:
                _log.error("[line] report loop: %s", e)
            await asyncio.sleep(60)
    asyncio.create_task(loop())
