"""FG Stock › Sales2 truck loads (b607) — own-brand loading from the Sales2 "รายงานจัดสินค้าขึ้นรถ"
(ReportPickingOrder) Excel.

Own-brand sales are planned in Sales2. Each morning the checker PC uploads the Sales2 loading report:
one block per truck load (เลขที่เอกสารจัดรถ PL…) with the vehicle, delivery area, ship date and, per
customer, its DO numbers and the products + quantities to load. The loader picks the truck on the phone
and scans pallets; each pallet is booked against the order line of that truck (customer, DO, product),
so the customer / PL / plate are filled in by themselves and the bags loaded are counted against the
bags ordered.

Sales2 product codes (DC11, FT13 …) are not FG codes (FG020000608 …). A matching list (fg_s2_map),
confirmed once per code on the checker PC, turns one into the other; the app suggests matches from the
FG product names. Codes that are not plant products (cat litter, treats, pads …) are marked "not ours"
and stay out of the loading.

Tables: fg_s2_load (one per PL), fg_s2_line (one per customer × product), fg_s2_map (Sales2 code → FG
codes). fg_release gets s2_load_id / s2_line_id.
"""
import asyncio
import datetime
import io
import re
from contextlib import closing

from fastapi import APIRouter, Request, HTTPException

from .fg import ctx, conn, caps_of, _who, _log, nice_name, _num, _today
from .db import now, _table_cols

router = APIRouter(prefix="/api/fg/s2")

COUNTED = ("waiting", "confirmed")      # a release that was rejected by the checker does not count as loaded


def ensure(c):
    c.execute("""CREATE TABLE IF NOT EXISTS fg_s2_load(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, pl_no TEXT, ship_date TEXT DEFAULT '',
        plan_from TEXT DEFAULT '', plan_to TEXT DEFAULT '', area TEXT DEFAULT '', route TEXT DEFAULT '',
        vehicle TEXT DEFAULT '', note TEXT DEFAULT '', printed TEXT DEFAULT '', file_name TEXT DEFAULT '',
        uploaded_at TEXT DEFAULT '', uploaded_by TEXT DEFAULT '', status TEXT DEFAULT 'open',
        done_at TEXT DEFAULT '', done_by TEXT DEFAULT '', UNIQUE(factory_id, pl_no))""")
    c.execute("""CREATE TABLE IF NOT EXISTS fg_s2_line(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, load_id INTEGER, k TEXT DEFAULT '', seq INTEGER DEFAULT 0,
        cust_code TEXT DEFAULT '', cust_name TEXT DEFAULT '', do_no TEXT DEFAULT '', address TEXT DEFAULT '',
        phone TEXT DEFAULT '', s2_code TEXT DEFAULT '', s2_name TEXT DEFAULT '', qty REAL DEFAULT 0,
        unit TEXT DEFAULT '', note TEXT DEFAULT '', note2 TEXT DEFAULT '', removed INTEGER DEFAULT 0)""")
    c.execute("CREATE INDEX IF NOT EXISTS ix_s2_line_load ON fg_s2_line(load_id)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_s2_line_code ON fg_s2_line(factory_id, s2_code)")
    c.execute("""CREATE TABLE IF NOT EXISTS fg_s2_map(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, s2_code TEXT, fg_code TEXT DEFAULT '',
        skip INTEGER DEFAULT 0, by_user TEXT DEFAULT '', at TEXT DEFAULT '', UNIQUE(factory_id, s2_code, fg_code))""")
    rc = _table_cols(c, "fg_release")
    for col in ("s2_load_id", "s2_line_id"):
        if col not in rc:
            c.execute(f"ALTER TABLE fg_release ADD COLUMN {col} INTEGER DEFAULT 0")
    c.execute("CREATE INDEX IF NOT EXISTS ix_fg_rel_s2 ON fg_release(s2_line_id)")


def db():
    c = conn()
    ensure(c)
    return c


def _need(req, *caps):
    """ctx() + one of the capabilities (admin always)."""
    u, fac, fr = ctx(req, "view")
    if not (set(caps) | {"admin"}) & caps_of(u):
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์ (no permission)"})
    return u, fac


# ---------------------------------------------------------------- reading the Sales2 file
def _date(v):
    """'30/11/2026' (or a Buddhist year 2569) -> '2026-11-30'; '' if it is not a date."""
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", str(v or ""))
    if not m:
        return ""
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if y < 100:
        y += 2500 if y > 60 else 2000
    if y > 2400:
        y -= 543
    try:
        return datetime.date(y, mo, d).isoformat()
    except ValueError:
        return ""


def _after(v):
    s = str(v or "")
    return s.split(":", 1)[1].strip() if ":" in s else s.strip()


def parse_picking(data):
    """The Sales2 ReportPickingOrder .xlsx -> [load dict with 'lines']. Raises ValueError if it is not one."""
    import openpyxl
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    except Exception:
        raise ValueError("ไม่ใช่ไฟล์ Excel (.xlsx) — not an Excel workbook")
    loads = []
    for ws in wb.worksheets:
        rows = [[("" if v is None else v) for v in r] for r in ws.iter_rows(values_only=True)]
        col = {}                    # heading -> column index (taken from each heading row)
        cur = cust = None
        for i, r in enumerate(rows):
            r = list(r) + [""] * (16 - len(r))
            txt = [str(v).strip() for v in r]
            pl = next((t for t in txt if "เลขที่เอกสารจัดรถ" in t), "")
            if pl:
                prev = [str(v).strip() for v in (list(rows[i - 1]) + [""] * 16)] if i else [""] * 16
                nxt = [str(v).strip() for v in (list(rows[i + 1]) + [""] * 16)] if i + 1 < len(rows) else [""] * 16
                get = lambda arr, key: _after(next((t for t in arr if t.startswith(key)), ""))
                plan = next((t for t in txt[1:4] if "/" in t), "")
                f, _, t = plan.partition("To")
                cur = {"pl_no": _after(pl), "vehicle": get(txt, "Vehicle"), "area": get(prev, "Delivery Area"),
                       "route": get(prev, "Delivery Route"), "plan_from": _date(f), "plan_to": _date(t),
                       "ship_date": _date(get(nxt, "วันที่จัดส่ง")),
                       "note": next((t for t in nxt[1:3] if t), ""),
                       "printed": next((t for t in txt[8:] if re.search(r"\d+/\d+/\d+", t)), ""), "lines": []}
                if cur["note"].startswith("วันที่จัดส่ง"):
                    cur["note"] = ""
                cur["area"] = "" if cur["area"] == "DeliveryAreaAll" else cur["area"]
                cur["route"] = "" if cur["route"] == "DeliveryRouteAll" else cur["route"]
                loads.append(cur)
                cust = None
                continue
            if "รหัสลูกค้า" in txt and "รหัสสินค้า" in txt:          # the heading row
                col = {t: j for j, t in enumerate(txt) if t}
                continue
            if cur is None or not col:
                continue
            g = lambda name: r[col[name]] if name in col else ""
            code, qty = str(g("รหัสสินค้า")).strip(), g("จำนวน")
            if str(g("รหัสลูกค้า")).strip():
                cust = {"cust_code": str(g("รหัสลูกค้า")).strip(), "cust_name": str(g("ชื่อร้านค้า")).strip(),
                        "do_no": re.sub(r"\s+", " ", str(g("เอกสารเลขที่")).strip())}
            if not code or not isinstance(qty, (int, float)) or cust is None:
                continue
            cur["lines"].append(dict(cust, s2_code=code, s2_name=str(g("ชื่อสินค้า")).strip(), qty=float(qty),
                                     unit=str(g("หน่วย")).strip(), address=str(g("ที่อยู่")).strip(),
                                     phone=str(g("เบอร์โทร")).strip(), note=str(g("หมายเหตุ")).strip(),
                                     note2=str(g("หมายเหตุ2")).strip()))
    loads = [x for x in loads if x["pl_no"]]
    if not loads:
        raise ValueError("ไม่พบใบจัดรถ (เลขที่เอกสารจัดรถ PL…) ในไฟล์นี้ — this is not the Sales2 loading report")
    return loads


def _save_loads(c, fac, loads, fname, who):
    """Insert / update each PL. Lines keep their id when the same customer × product comes again
    (bags already loaded stay booked); a line gone from the new file is deleted, or kept at qty 0
    (removed) when bags were already loaded against it. Sales2 customers join the customer list."""
    t = now()
    res = {"loads_new": 0, "loads_updated": 0, "lines": 0, "customers_new": 0}
    for L in loads:
        old = c.execute("SELECT id FROM fg_s2_load WHERE factory_id=? AND pl_no=?", (fac, L["pl_no"])).fetchone()
        vals = (L["ship_date"], L["plan_from"], L["plan_to"], L["area"], L["route"], L["vehicle"], L["note"][:200],
                L["printed"][:40], fname[:120], t, who)
        if old:
            lid = old["id"]
            c.execute("""UPDATE fg_s2_load SET ship_date=?,plan_from=?,plan_to=?,area=?,route=?,vehicle=?,note=?,printed=?,
                         file_name=?,uploaded_at=?,uploaded_by=? WHERE id=?""", vals + (lid,))
            res["loads_updated"] += 1
        else:
            lid = c.insert_id("""INSERT INTO fg_s2_load(ship_date,plan_from,plan_to,area,route,vehicle,note,printed,file_name,
                                 uploaded_at,uploaded_by,factory_id,pl_no) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                              vals + (fac, L["pl_no"]))
            res["loads_new"] += 1
        have = {r["k"]: r["id"] for r in c.execute("SELECT id,k FROM fg_s2_line WHERE load_id=?", (lid,))}
        seen, cnt = set(), {}
        for n, x in enumerate(L["lines"]):
            base = f'{x["cust_code"]}|{x["s2_code"]}'
            cnt[base] = cnt.get(base, 0) + 1
            k = f"{base}|{cnt[base]}"
            seen.add(k)
            v = (n, x["cust_code"], x["cust_name"][:150], x["do_no"][:200], x["address"][:300], x["phone"][:60],
                 x["s2_code"][:40], x["s2_name"][:200], x["qty"], x["unit"][:20], x["note"][:300], x["note2"][:300])
            if k in have:
                c.execute("""UPDATE fg_s2_line SET seq=?,cust_code=?,cust_name=?,do_no=?,address=?,phone=?,s2_code=?,s2_name=?,
                             qty=?,unit=?,note=?,note2=?,removed=0 WHERE id=?""", v + (have[k],))
            else:
                c.execute("""INSERT INTO fg_s2_line(seq,cust_code,cust_name,do_no,address,phone,s2_code,s2_name,qty,unit,note,note2,
                             factory_id,load_id,k) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", v + (fac, lid, k))
            res["lines"] += 1
        for k, i in have.items():
            if k in seen:
                continue
            if c.execute("SELECT 1 FROM fg_release WHERE s2_line_id=? LIMIT 1", (i,)).fetchone():
                c.execute("UPDATE fg_s2_line SET qty=0, removed=1 WHERE id=?", (i,))
            else:
                c.execute("DELETE FROM fg_s2_line WHERE id=?", (i,))
        for x in {x["cust_code"]: x for x in L["lines"]}.values():          # the Sales2 customers -> customer list
            if not c.execute("SELECT 1 FROM fg_customers WHERE factory_id=? AND code=?", (fac, x["cust_code"])).fetchone():
                c.execute("""INSERT INTO fg_customers(factory_id,code,name,active,src,created_by,created_at,address,phone)
                             VALUES(?,?,?,1,'sales2',?,?,?,?)""", (fac, x["cust_code"], x["cust_name"][:150], who, t,
                                                                  x["address"][:300], x["phone"][:60]))
                res["customers_new"] += 1
    return res


@router.post("/upload")
async def s2_upload(req: Request, name: str = ""):
    """Checker PC: the Sales2 ReportPickingOrder .xlsx as the request body (same way as the Master Data import)."""
    u, fac = _need(req, "check", "master")
    data = await req.body()
    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(400, {"msg": "ไฟล์ใหญ่เกินไป (file too large)"})
    try:
        loads = await asyncio.to_thread(parse_picking, data)
    except ValueError as e:
        raise HTTPException(400, {"msg": str(e)})
    who = _who(u)
    with closing(db()) as c:
        res = _save_loads(c, fac, loads, name or "sales2.xlsx", who)
        _log(c, fac, "sales2", 0, "upload", f"{name} · {len(loads)} PL · {res['lines']} lines", who)
        c.commit()
        todo = _todo_codes(c, fac)
    res.update(ok=True, pls=[x["pl_no"] for x in loads], codes_to_match=todo)
    return res


# ---------------------------------------------------------------- Sales2 code -> FG code
def _maps(c, fac):
    """{s2_code: {"fg": [fg codes], "skip": bool}} — only confirmed codes are in here."""
    out = {}
    for r in c.execute("SELECT s2_code, fg_code, skip FROM fg_s2_map WHERE factory_id=?", (fac,)):
        m = out.setdefault(r["s2_code"], {"fg": [], "skip": False})
        if r["skip"]:
            m["skip"] = True
        elif r["fg_code"]:
            m["fg"].append(r["fg_code"])
    return out


def _todo_codes(c, fac):
    m = _maps(c, fac)
    return len({r["s2_code"] for r in c.execute("SELECT DISTINCT s2_code FROM fg_s2_line WHERE factory_id=?", (fac,))} - set(m))


def _suggest(c, fac, codes):
    """FG products whose name holds the Sales2 code as a whole word (DC11 in "…Mackerel Flavor DC11 7kg."),
    not inside another word (RD21 is NOT in "Bird21%"). Active products first."""
    prods = [dict(r) for r in c.execute("SELECT code, name, active FROM fg_products WHERE factory_id=?", (fac,))]
    try:
        for r in c.execute("""SELECT fg_code code, product_name name, CASE WHEN status='Active' THEN 1 ELSE 0 END active
                              FROM product_master WHERE factory_id=? AND COALESCE(fg_code,'')<>''""", (fac,)):
            if not any(p["code"] == r["code"] for p in prods):
                prods.append(dict(r))
    except Exception:
        pass
    out = {}
    for code in codes:
        rx = re.compile(r"(?<![A-Za-z0-9])" + re.escape(code) + r"(?![A-Za-z0-9])", re.I)
        hits = [p for p in prods if rx.search(p["name"] or "")]
        hits.sort(key=lambda p: (-(p.get("active") or 0), len(p["name"] or "")))
        out[code] = [{"code": p["code"], "name": nice_name(p["name"] or ""), "active": bool(p.get("active"))} for p in hits[:8]]
    return out


@router.get("/map")
async def s2_map_list(req: Request, show: str = "todo", q: str = ""):
    """Every Sales2 code seen in the uploaded loads, with its matching (or suggestions when not matched yet)."""
    u, fac = _need(req, "check", "master")
    with closing(db()) as c:
        m = _maps(c, fac)
        codes = [dict(r) for r in c.execute(
            """SELECT s2_code, MAX(s2_name) s2_name, MAX(unit) unit, COUNT(*) lines, SUM(qty) qty FROM fg_s2_line
               WHERE factory_id=? AND removed=0 GROUP BY s2_code ORDER BY s2_code""", (fac,))]
        names = {r["code"]: nice_name(r["name"] or "") for r in c.execute("SELECT code,name FROM fg_products WHERE factory_id=?", (fac,))}
        todo = [x["s2_code"] for x in codes if x["s2_code"] not in m]
        sug = _suggest(c, fac, todo if show != "all" else [x["s2_code"] for x in codes])
    ql = q.strip().lower()
    rows = []
    for x in codes:
        mm = m.get(x["s2_code"])
        st = "todo" if not mm else ("skip" if mm["skip"] else "ok")
        if show in ("todo", "ok", "skip") and st != show:
            continue
        if ql and ql not in (x["s2_code"] + " " + (x["s2_name"] or "")).lower():
            continue
        rows.append(dict(x, state=st, fg=[{"code": f, "name": names.get(f, "")} for f in (mm or {}).get("fg", [])],
                         suggest=sug.get(x["s2_code"], [])))
    counts = {"todo": sum(1 for x in codes if x["s2_code"] not in m),
              "ok": sum(1 for x in codes if x["s2_code"] in m and not m[x["s2_code"]]["skip"]),
              "skip": sum(1 for x in codes if x["s2_code"] in m and m[x["s2_code"]]["skip"]), "all": len(codes)}
    return {"rows": rows, "counts": counts}


@router.post("/map")
async def s2_map_set(req: Request):
    """{s2_code, fg_codes: [...]} -> matched · {s2_code, skip: true} -> not a plant product · {s2_code, clear: true} -> undo."""
    u, fac = _need(req, "check", "master")
    b = await req.json()
    code = str(b.get("s2_code") or "").strip()
    if not code:
        raise HTTPException(400, {"msg": "s2_code required"})
    fgs = [str(x).strip() for x in (b.get("fg_codes") or []) if str(x).strip()][:10]
    who, t = _who(u), now()
    with closing(db()) as c:
        if fgs:
            known = {r["code"] for r in c.execute(
                f"SELECT code FROM fg_products WHERE factory_id=? AND code IN ({','.join('?' * len(fgs))})", [fac] + fgs)}
            bad = [f for f in fgs if f not in known]
            if bad:
                raise HTTPException(400, {"msg": f"ไม่พบรหัส FG (unknown FG code): {', '.join(bad)}"})
        if not (fgs or b.get("skip") or b.get("clear")):
            raise HTTPException(400, {"msg": "เลือกรหัส FG หรือ 'ไม่ใช่สินค้าโรงงาน' (pick FG code(s) or 'not a plant product')"})
        c.execute("DELETE FROM fg_s2_map WHERE factory_id=? AND s2_code=?", (fac, code))
        if b.get("skip"):
            c.execute("INSERT INTO fg_s2_map(factory_id,s2_code,fg_code,skip,by_user,at) VALUES(?,?,'',1,?,?)", (fac, code, who, t))
        else:
            for f in fgs:
                c.execute("INSERT INTO fg_s2_map(factory_id,s2_code,fg_code,skip,by_user,at) VALUES(?,?,?,0,?,?)", (fac, code, f, who, t))
        _log(c, fac, "sales2", 0, "map", f"{code} -> {'not ours' if b.get('skip') else (', '.join(fgs) or 'cleared')}", who)
        c.commit()
    return {"ok": True}


@router.post("/map/auto")
async def s2_map_auto(req: Request):
    """{kind: 'single'} — confirm every code that has exactly ONE suggested FG product;
    {kind: 'none'} — mark every code with NO suggestion as not a plant product (litter, treats …)."""
    u, fac = _need(req, "check", "master")
    b = await req.json()
    kind = b.get("kind")
    if kind not in ("single", "none"):
        raise HTTPException(400, {"msg": "bad kind"})
    who, t, n = _who(u), now(), 0
    with closing(db()) as c:
        m = _maps(c, fac)
        todo = [r["s2_code"] for r in c.execute("SELECT DISTINCT s2_code FROM fg_s2_line WHERE factory_id=? AND removed=0", (fac,))
                if r["s2_code"] not in m]
        sug = _suggest(c, fac, todo)
        for code in todo:
            s = sug.get(code) or []
            if kind == "single" and len(s) == 1:
                c.execute("INSERT OR IGNORE INTO fg_s2_map(factory_id,s2_code,fg_code,skip,by_user,at) VALUES(?,?,?,0,?,?)",
                          (fac, code, s[0]["code"], who, t))
                n += 1
            elif kind == "none" and not s:
                c.execute("INSERT OR IGNORE INTO fg_s2_map(factory_id,s2_code,fg_code,skip,by_user,at) VALUES(?,?,'',1,?,?)",
                          (fac, code, who, t))
                n += 1
        _log(c, fac, "sales2", 0, "map_auto", f"{kind}: {n} code(s)", who)
        c.commit()
    return {"ok": True, "n": n}


# ---------------------------------------------------------------- truck loads
def _line_rows(c, fac, load_id):
    m = _maps(c, fac)
    names = {r["code"]: nice_name(r["name"] or "") for r in c.execute("SELECT code,name FROM fg_products WHERE factory_id=?", (fac,))}
    got = {r["s2_line_id"]: (r["q"], r["n"]) for r in c.execute(
        f"""SELECT s2_line_id, SUM(qty) q, COUNT(*) n FROM fg_release WHERE factory_id=? AND s2_load_id=?
            AND status IN ({','.join('?' * len(COUNTED))}) GROUP BY s2_line_id""", (fac, load_id) + COUNTED)}
    rows = []
    for r in c.execute("SELECT * FROM fg_s2_line WHERE load_id=? AND factory_id=? ORDER BY seq, id", (load_id, fac)):
        r = dict(r)
        mm = m.get(r["s2_code"])
        r["state"] = "todo" if not mm else ("skip" if mm["skip"] else "ok")
        r["fg"] = [{"code": f, "name": names.get(f, "")} for f in (mm or {}).get("fg", [])]
        q, n = got.get(r["id"], (0, 0))
        r["loaded"], r["pallets"] = _num(q), n
        r["left"] = max(0.0, _num(r["qty"]) - _num(q))
        rows.append(r)
    return rows


def _summary(rows):
    plant = [r for r in rows if r["state"] == "ok" and not r["removed"]]
    return {"lines": len(rows), "plant_lines": len(plant), "todo": sum(1 for r in rows if r["state"] == "todo"),
            "ordered": sum(_num(r["qty"]) for r in plant), "loaded": sum(r["loaded"] for r in rows),
            "done_lines": sum(1 for r in plant if r["left"] <= 0), "customers": len({r["cust_code"] for r in plant})}


@router.get("/loads")
async def s2_loads(req: Request, d: str = "", days: int = 3, status: str = ""):
    """Truck loads around a ship date (default today; ±days), newest first, with progress."""
    u, fac = _need(req, "issue", "check", "master")
    d = (d or _today())[:10]
    try:
        d0 = datetime.date.fromisoformat(d)
    except ValueError:
        d0 = datetime.date.today()
    a, z = (d0 - datetime.timedelta(days=max(0, days))).isoformat(), (d0 + datetime.timedelta(days=1)).isoformat()
    with closing(db()) as c:
        q = "SELECT * FROM fg_s2_load WHERE factory_id=? AND ((ship_date>=? AND ship_date<=?) OR ship_date='')"
        args = [fac, a, z]
        if status in ("open", "done"):
            q += " AND status=?"
            args.append(status)
        out = []
        for L in c.execute(q + " ORDER BY ship_date DESC, pl_no", args).fetchall():
            L = dict(L)
            L.update(_summary(_line_rows(c, fac, L["id"])))
            out.append(L)
    return {"loads": out, "d": d}


@router.get("/loads/{lid}")
async def s2_load(req: Request, lid: int):
    u, fac = _need(req, "issue", "check", "master")
    with closing(db()) as c:
        L = c.execute("SELECT * FROM fg_s2_load WHERE id=? AND factory_id=?", (lid, fac)).fetchone()
        if not L:
            raise HTTPException(404, {"msg": "ไม่พบใบจัดรถ (load not found)"})
        L = dict(L)
        rows = _line_rows(c, fac, lid)
        rel = [dict(r) for r in c.execute(
            """SELECT id,s2_line_id,lot_no,pallet_no,product_id,qty,issue_by,issue_at,status FROM fg_release
               WHERE factory_id=? AND s2_load_id=? ORDER BY id""", (fac, lid))]
    L.update(_summary(rows))
    return {"load": L, "lines": rows, "releases": rel}


@router.post("/loads/{lid}/status")
async def s2_load_status(req: Request, lid: int):
    """{done: true|false} — the truck is loaded (closed) / open again."""
    u, fac = _need(req, "issue", "check", "master")
    b = await req.json()
    done = bool(b.get("done"))
    with closing(db()) as c:
        c.execute("UPDATE fg_s2_load SET status=?, done_at=?, done_by=? WHERE id=? AND factory_id=?",
                  ("done" if done else "open", now() if done else "", _who(u) if done else "", lid, fac))
        _log(c, fac, "sales2", lid, "done" if done else "reopen", "", _who(u))
        c.commit()
    return {"ok": True}


@router.get("/match")
async def s2_match(req: Request, load: int, product: str):
    """After a scan: the order lines of this truck for the scanned FG product (with bags left).
    Also says whether the product is on the truck under a Sales2 code not matched yet."""
    u, fac = _need(req, "issue", "check", "master")
    product = (product or "").strip()
    with closing(db()) as c:
        L = c.execute("SELECT * FROM fg_s2_load WHERE id=? AND factory_id=?", (load, fac)).fetchone()
        if not L:
            raise HTTPException(404, {"msg": "ไม่พบใบจัดรถ (load not found)"})
        rows = _line_rows(c, fac, load)
        lines = [r for r in rows if r["state"] == "ok" and not r["removed"] and any(f["code"] == product for f in r["fg"])]
        todo = sorted({r["s2_code"] for r in rows if r["state"] == "todo"})
    return {"load": dict(L), "lines": lines, "unmatched_codes": todo}


def check_issue_line(c, fac, b, product_id):
    """Called by /issue when the loader books a pallet against a Sales2 order line: the line must be on
    the truck given and must be matched to the scanned product. Returns (load_id, line_id, over_by)."""
    line_id, load_id = int(b.get("s2_line_id") or 0), int(b.get("s2_load_id") or 0)
    if not line_id:
        return 0, 0, 0
    ensure(c)
    r = c.execute("SELECT * FROM fg_s2_line WHERE id=? AND factory_id=?", (line_id, fac)).fetchone()
    if not r or (load_id and r["load_id"] != load_id) or r["removed"]:
        raise HTTPException(400, {"msg": "รายการสั่งนี้ไม่อยู่ในใบจัดรถ (this order line is not on the truck)"})
    m = _maps(c, fac).get(r["s2_code"]) or {}
    if m.get("skip") or product_id not in m.get("fg", []):
        raise HTTPException(400, {"msg": f"สินค้าที่สแกนไม่ตรงกับ {r['s2_code']} ในใบจัดรถ (the scanned product is not {r['s2_code']} on this truck)"})
    got = c.execute(f"SELECT COALESCE(SUM(qty),0) FROM fg_release WHERE s2_line_id=? AND status IN ({','.join('?' * len(COUNTED))})",
                    (line_id,) + COUNTED).fetchone()[0]
    left = _num(r["qty"]) - _num(got)
    return r["load_id"], line_id, left
