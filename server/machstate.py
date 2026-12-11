"""b651 — Machine running status from ShareIO over MQTT (Rank A machines, breakdown time).

WHAT IT DOES
    ShareIO reads the PLC I/O and publishes it to the Mosquitto broker on the plant LAN.
    This module subscribes, keeps the latest value of every tag in memory, and for every
    machine that has a "running" tag mapped to it writes a run / stop history:

        ms_event   one row per period: run · stop · nosig (no signal), start → end

    A stop that lasts at least `explain_min` minutes is put on the "stops to explain"
    list. Somebody confirms it as a BREAKDOWN or a PLANNED stop (changeover, no product,
    cleaning, break, PM …). Shorter stops are filed as micro-stops by themselves.
    A breakdown is linked to the BD job reported for that machine at about the same time,
    when there is one. Nothing here creates, changes or closes a job.

    No signal is never a stop: when the broker or ShareIO goes quiet (no value for
    `stale_s` seconds) the machine is "nosig" and that time counts as neither run nor stop.

WHAT SHAREIO SENDS (any of these, mixed freely)
    topic shareio/PC/X100       payload 1 / 0 / true / false / on / off / {"v":1}
    topic shareio/PC/all        payload {"X100":1,"X101":0,…}  → tags shareio/PC/all/X100 … and
                                                               shareio/PC/X100 … (both names)
    Fastest with hundreds of I/Os: publish a tag when it CHANGES (retained, QoS 1) plus the
    whole set every ~30 s as a heartbeat. Over the LAN a change arrives in well under 1 s.

SETTINGS  data/machstate.json (System settings › Machine status › Settings, admin)
NEEDS     pip install paho-mqtt   (without it the page says so and nothing else breaks)
"""
import json
import logging
import os
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException, Request

from .auth import user_from
from .config import DATA
from .db import db

log = logging.getLogger("cmms")
router = APIRouter(prefix="/api/ms")

CFG_PATH = os.path.join(DATA, "machstate.json")
DEFAULT_CFG = {
    "enabled": False,
    "host": "",                 # the Mosquitto PC on the LAN, e.g. 192.168.1.20
    "port": 1883,
    "username": "",
    "password": "",
    "topics": ["shareio/#"],    # what to subscribe to
    "client_id": "bfl-smart-factory",
    "explain_min": 5,           # a stop this long or longer goes on "stops to explain"
    "explain_stops": False,     # b655: off — the signal gives running hours only; breakdowns come from BD jobs
    "stale_s": 90,              # no value for this long = no signal (not a stop)
}
VIEW_ROLES = ("admin", "engcenter", "manager", "planner", "technician")
EDIT_ROLES = ("admin", "engcenter", "manager", "planner")
PLANNED_REASONS = ["เปลี่ยนสินค้า · Changeover", "ไม่มีวัตถุดิบ/สินค้า · No material", "ทำความสะอาด · Cleaning",
                   "พักกะ · Break", "ทำ PM · PM", "ไม่มีแผนผลิต · No production plan", "ทดสอบ · Trial", "อื่นๆ · Other"]

# b652: areas the page is grouped by, in this order (key, Thai, English)
GROUPS = [("L1", "ไลน์ผลิต 1", "Process line 1"), ("L2", "ไลน์ผลิต 2", "Process line 2"),
          ("L3", "ไลน์ผลิต 3", "Process line 3"), ("P4", "แพคไลน์ 4", "Pack line 4"),
          ("P68", "แพคไลน์ 6 และ 8", "Pack line 6 & 8"), ("UT", "ยูทิลิตี้", "Utility")]
# the BFLPC Rank A machines, as marked on the plant's list (10 Dec 2026); filled once, then edited in Settings
SEED = {"PC": {
    "UT": "G01ACP01 G01ACP02 G01BLR01 WT1R0S01 WP1BTP01 WP1BTP02 WP1BTP03 WP1BTP04 WP1BTP05 WP1BTP06 WP1BTP07",
    "L1": "ET1CDN01 ET1ETD01 LI1BVP01 LI1BVP01.3 LI1BVP02 LI1BVP03 LI1BVP04 LI1BVP05 LI1BVP06 LI1BVP08 LI1BVP09 "
          "LI1BVP10 LI1LQP01 LI1LQP02 LI1LQP04 LI1LQP05 LI1LQP06 LI1LQP07 LI1LQP08 LI1LQP09 LI1LQP10 BF1APK01 "
          "BF1FBM01 BF1MSC01 BC1BMI01 EP1TFM01 EP1TFM02 EP1TFM03 GD1HMM01 MM1BMI01 MM1SCL01 WG1SCL01 ET1COA01 "
          "ET1DRY01 ET1RTS01 ET1VCL01 AC1ACS37 DG1DGT01 DG1DGT02",
    "L2": "ET2CDN01 ET2ETD01 LI2BVP01 LI2BVP02 LI2BVP04 LI2BVP05 LI2BVP09 LI2BVP10 LI2BVP11 LI2BVP11.1 LI2BVP4.1 "
          "LI2LQP02 LI2LQP03 LI2LQP04 LI2LQP06 LI2LQP08 LI2LQP09 LI2LQP10 BF2APK01 BF2APK2.1 BF2APK2.2 BF2APK2.3 "
          "BF2APK2.4 BF2FBM01 BF2MSC01 GD2HMM01 GD2TBS01 WG2SCL01 ET2COA01 ET2DRY01 ET2RTS01 ET2VCL01",
    "L3": "ET3CDN01 ET3ETD01 LI3LQP02 LI3LQP03 LI3LQP04 BF3APK01 BF3MSC01 WG3SCL01 ET3COA01 ET3DRY01 ET3RTS01 ET3VCL01",
    "P4": "BF4APK01 BF4FBM01 BF4PLZ01",
    "P68": "BF6BGO01 BF6FBM01 BF8APK01"}}
_seeded = set()


def area_by_code(plant, code):
    """b656: the area a Rank A machine with no area yet goes to, from its asset code — the rule the
    BFLPC list was marked by: G0/WP/WT utility · BF4 pack line 4 · BF6/BF8 pack line 6 & 8 ·
    otherwise the line digit (ET1, LI2, GD2, WG3 …). '' = no rule for this plant / code."""
    if plant != "PC":
        return ""
    c = (code or "").upper()
    if c[:2] in ("G0", "WP", "WT"):
        return "UT"
    if c[:3] == "BF4":
        return "P4"
    if c[:3] in ("BF6", "BF8"):
        return "P68"
    return {"1": "L1", "2": "L2", "3": "L3"}.get(c[2:3], "")

_lock = threading.RLock()
_tags = {}                  # tag -> {"v": raw text, "on": 0/1/None, "at": epoch}
_sig = {}                   # tag -> [signal rows]   (only active, mapped signals)
_mstate = {}                # machine_id -> {"state", "since", "ev": event id, "fac", "tag_at"}
_link = {"client": None, "connected": False, "err": "", "since": 0.0, "msgs": 0, "last": 0.0,
         "lib": None, "started": False}
_stop_flag = threading.Event()


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _ts(epoch):
    return datetime.fromtimestamp(epoch).strftime("%Y-%m-%d %H:%M:%S")


def _p(s):
    try:
        return datetime.strptime(str(s)[:19], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- settings
def load_cfg():
    cfg = dict(DEFAULT_CFG)
    try:
        if os.path.exists(CFG_PATH):
            with open(CFG_PATH, encoding="utf-8") as f:
                cfg.update(json.load(f) or {})
    except Exception as e:
        log.error("[machstate] %s unreadable: %s", CFG_PATH, e)
    return cfg


def save_cfg(cfg):
    with open(CFG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------- tables
def ensure(c):
    c.execute("""CREATE TABLE IF NOT EXISTS ms_signal(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, machine_id INTEGER, tag TEXT,
        run_on INTEGER DEFAULT 1, active INTEGER DEFAULT 1, note TEXT DEFAULT '',
        updated_at TEXT DEFAULT '', updated_by TEXT DEFAULT '', UNIQUE(machine_id))""")
    c.execute("""CREATE TABLE IF NOT EXISTS ms_event(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, machine_id INTEGER,
        state TEXT, start_at TEXT, end_at TEXT DEFAULT '', secs INTEGER DEFAULT 0,
        cls TEXT DEFAULT '', reason TEXT DEFAULT '', job_id INTEGER DEFAULT 0,
        by_name TEXT DEFAULT '', by_at TEXT DEFAULT '')""")
    c.execute("CREATE INDEX IF NOT EXISTS ix_ms_ev_m ON ms_event(machine_id, start_at)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_ms_ev_f ON ms_event(factory_id, state, cls, start_at)")
    c.execute("""CREATE TABLE IF NOT EXISTS ms_group(
        machine_id INTEGER PRIMARY KEY, factory_id INTEGER, grp TEXT DEFAULT '')""")
    for code, groups in SEED.items():        # b652: first time only, per plant
        if code in _seeded:
            continue
        _seeded.add(code)
        f = c.execute("SELECT id FROM factories WHERE code=?", (code,)).fetchone()
        if not f or c.execute("SELECT 1 FROM ms_group WHERE factory_id=? LIMIT 1", (f["id"],)).fetchone():
            continue
        n = 0
        for g, codes in groups.items():
            for mc in codes.split():
                m = c.execute("SELECT id FROM machines WHERE factory_id=? AND code=?", (f["id"], mc)).fetchone()
                if m:
                    c.execute("INSERT OR REPLACE INTO ms_group(machine_id, factory_id, grp) VALUES(?,?,?)", (m["id"], f["id"], g))
                    n += 1
        log.info("[machstate] %s: %d machines put in their areas", code, n)
    c.commit()


def _load_signals():
    """(Re)build tag → signals and pick up each machine's open period after a restart."""
    with closing(db()) as c:
        ensure(c)
        rows = [dict(r) for r in c.execute(
            "SELECT s.*, m.code, m.name FROM ms_signal s JOIN machines m ON m.id=s.machine_id WHERE s.active=1")]
        opened = {r["machine_id"]: dict(r) for r in c.execute(
            "SELECT * FROM ms_event WHERE end_at='' ORDER BY id")}
    with _lock:
        _sig.clear()
        for r in rows:
            _sig.setdefault(r["tag"], []).append(r)
        mids = {r["machine_id"] for r in rows}
        for mid in list(_mstate):
            if mid not in mids:
                _mstate.pop(mid, None)
        for r in rows:
            if r["machine_id"] not in _mstate:
                o = opened.get(r["machine_id"])
                _mstate[r["machine_id"]] = {"state": o["state"] if o else "", "since": o["start_at"] if o else "",
                                            "ev": o["id"] if o else 0, "fac": r["factory_id"], "tag_at": 0.0}
    return len(rows)


# ---------------------------------------------------------------- values -> state
def _on_value(raw):
    """1 / 0 / None from whatever ShareIO sent."""
    if isinstance(raw, dict):
        for k in ("v", "value", "val", "state"):
            if k in raw:
                return _on_value(raw[k])
        return None
    if isinstance(raw, bool):
        return 1 if raw else 0
    if isinstance(raw, (int, float)):
        return 1 if raw else 0
    s = str(raw).strip().lower()
    if s in ("1", "true", "on", "run", "running", "high"):
        return 1
    if s in ("0", "false", "off", "stop", "stopped", "low"):
        return 0
    try:
        return 1 if float(s) else 0
    except ValueError:
        return None


def _set_state(c, mid, fac, state, at):
    """Close the machine's open period at `at` and open a new one. Writes only on a change."""
    st = _mstate.get(mid)
    if st is None or st["state"] == state:
        return False
    cfg = load_cfg()
    if st["ev"]:
        o = c.execute("SELECT start_at, state FROM ms_event WHERE id=?", (st["ev"],)).fetchone()
        if o:
            secs = max(0, int((_p(at) - _p(o["start_at"])).total_seconds())) if _p(o["start_at"]) else 0
            cls = ""
            if o["state"] == "stop" and secs < int(cfg.get("explain_min") or 5) * 60:
                cls = "micro"
            c.execute("UPDATE ms_event SET end_at=?, secs=?, cls=CASE WHEN cls='' THEN ? ELSE cls END WHERE id=?",
                      (at, secs, cls, st["ev"]))
    ev = c.insert_id("INSERT INTO ms_event(factory_id, machine_id, state, start_at) VALUES(?,?,?,?)",
                     (fac, mid, state, at))
    st.update(state=state, since=at, ev=ev)
    return True


def _apply(tag, raw, at_epoch):
    on = _on_value(raw)
    with _lock:
        _tags[tag] = {"v": raw if isinstance(raw, (int, float, bool)) else str(raw)[:60], "on": on, "at": at_epoch}
        sigs = _sig.get(tag)
        if not sigs:
            return
        changed = []
        for s in sigs:
            st = _mstate.get(s["machine_id"])
            if st is None:
                continue
            st["tag_at"] = at_epoch
            if on is None:
                continue
            want = "run" if on == int(s["run_on"] if s["run_on"] is not None else 1) else "stop"
            if st["state"] != want:
                changed.append((s["machine_id"], s["factory_id"], want))
        if not changed:
            return
        at = _ts(at_epoch)
        with closing(db()) as c:
            for mid, fac, want in changed:
                _set_state(c, mid, fac, want, at)
            c.commit()


def _ingest(topic, payload, at_epoch):
    txt = payload.decode("utf-8", "replace").strip() if isinstance(payload, (bytes, bytearray)) else str(payload)
    data = None
    if txt[:1] in "{[":
        try:
            data = json.loads(txt)
        except ValueError:
            data = None
    if isinstance(data, dict) and isinstance(data.get("values"), dict):
        # b653: ShareIO's own message — one per route:
        #   {"quality":"good","route":"pc2cmms","source":"BFLPC","ts":"…","values":{"LI1LQP01":true,…}}
        # each entry of "values" is a tag <topic>/<name>; route / source / ts are not tags. A quality
        # other than good refreshes nothing, so those machines go to "no signal" instead of a wrong state.
        if str(data.get("quality") or "good").strip().lower() not in ("good", "ok", "192"):
            return
        base = topic.rsplit("/", 1)[0] if topic.endswith("/all") else ""
        for k, v in data["values"].items():
            _apply(f"{topic}/{k}", v, at_epoch)
            if base:                   # b654: shareio/BFLPC/all → also shareio/BFLPC/LI1LQP01
                _apply(f"{base}/{k}", v, at_epoch)
        return
    if isinstance(data, dict) and not any(k in data for k in ("v", "value", "val", "state")):
        tags = data.get("tags") if isinstance(data.get("tags"), dict) else data
        base = topic.rsplit("/", 1)[0] if "/" in topic else ""
        for k, v in tags.items():
            _apply(f"{topic}/{k}", v, at_epoch)
            if base:                   # shareio/PC/all {"X100":1} also refreshes shareio/PC/X100
                _apply(f"{base}/{k}", v, at_epoch)
        return
    _apply(topic, data if data is not None else txt, at_epoch)


def _watch():
    """Every 5 s: a mapped machine whose tag has gone quiet is 'nosig' from its last value."""
    while not _stop_flag.wait(5):
        try:
            cfg = load_cfg()
            stale = int(cfg["stale_s"] if cfg.get("stale_s") is not None else 90)
            now = time.time()
            down = cfg.get("enabled") and not _link["connected"] and _link["last"] and now - _link["last"] > 30
            with _lock:
                # b653: stale_s 0 = trust the last value while the broker is connected (ShareIO sends on
                # change only); a lost broker link is "no signal" either way
                gone = [(mid, st["fac"], st["tag_at"]) for mid, st in _mstate.items()
                        if st["state"] not in ("nosig", "") and (down or (stale > 0 and (not st["tag_at"] or now - st["tag_at"] > stale)))]
                if gone:
                    with closing(db()) as c:
                        for mid, fac, t in gone:
                            _set_state(c, mid, fac, "nosig", _ts(t) if t else _now())
                        c.commit()
        except Exception:
            log.exception("[machstate] watch")


# ---------------------------------------------------------------- MQTT client
def _client_start():
    cfg = load_cfg()
    _client_stop()
    if not cfg.get("enabled") or not cfg.get("host"):
        _link.update(err="switched off" if not cfg.get("enabled") else "no broker address", connected=False)
        return
    try:
        import paho.mqtt.client as mqtt
    except ImportError:
        _link.update(lib=False, err="paho-mqtt is not installed — run Install requirements.bat", connected=False)
        log.error("[machstate] paho-mqtt not installed")
        return
    _link["lib"] = True
    try:
        cl = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cfg.get("client_id") or "bfl-smart-factory")
    except AttributeError:                       # paho-mqtt 1.x
        cl = mqtt.Client(client_id=cfg.get("client_id") or "bfl-smart-factory")
    if cfg.get("username"):
        cl.username_pw_set(cfg["username"], cfg.get("password") or "")
    cl.reconnect_delay_set(1, 30)

    def on_connect(client, userdata, flags, rc, *a):
        ok = (getattr(rc, "value", rc) == 0)
        _link.update(connected=ok, err="" if ok else f"refused ({rc})", since=time.time() if ok else _link["since"])
        if ok:
            for t in cfg.get("topics") or ["shareio/#"]:
                client.subscribe(t, qos=1)
            log.info("[machstate] connected to %s:%s, topics %s", cfg["host"], cfg.get("port"), cfg.get("topics"))

    def on_disconnect(client, userdata, *a):
        _link.update(connected=False, err="disconnected — retrying")

    def on_message(client, userdata, msg):
        t = time.time()
        _link["msgs"] += 1
        _link["last"] = t
        try:
            _ingest(msg.topic, msg.payload, t)
        except Exception:
            log.exception("[machstate] message on %s", msg.topic)

    cl.on_connect, cl.on_disconnect, cl.on_message = on_connect, on_disconnect, on_message
    try:
        _link.update(client=cl, err="connecting…")
        cl.connect_async(cfg["host"], int(cfg.get("port") or 1883), keepalive=30)
        cl.loop_start()
    except Exception as e:
        _link.update(err=f"cannot connect: {e}", connected=False)


def _client_stop():
    cl = _link.get("client")
    if cl:
        try:
            cl.loop_stop()
            cl.disconnect()
        except Exception:
            pass
    _link.update(client=None, connected=False)


def start():
    if _link["started"]:
        return
    _link["started"] = True
    try:
        _load_signals()
    except Exception:
        log.exception("[machstate] signals")
    threading.Thread(target=_watch, name="machstate-watch", daemon=True).start()
    _client_start()


def stop():
    _stop_flag.set()
    _client_stop()


# ---------------------------------------------------------------- helpers for the API
def _user(req, roles=VIEW_ROLES):
    u = user_from(req)
    if u.get("role") not in roles:
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์ · not allowed"})
    fac = u.get("active_factory") or u.get("factory_id")
    return u, int(fac or 0)


def _clip(ev, a, b, now):
    s, e = _p(ev["start_at"]), _p(ev["end_at"]) if ev["end_at"] else now
    if not s or not e:
        return 0
    s, e = max(s, a), min(e, b)
    return max(0, int((e - s).total_seconds()))


def _rank_a(c, fac):
    # b656: a machine that became Rank A after the areas were filled gets its area from its code
    f = c.execute("SELECT code FROM factories WHERE id=?", (fac,)).fetchone()
    if f and f["code"] in SEED:
        new = [dict(r) for r in c.execute(
            """SELECT m.id, m.code FROM machines m LEFT JOIN ms_group g ON g.machine_id=m.id
               WHERE m.factory_id=? AND m.active=1 AND UPPER(COALESCE(m.criticality,''))='A' AND g.machine_id IS NULL""",
            (fac,))]
        for m in new:
            c.execute("INSERT OR REPLACE INTO ms_group(machine_id, factory_id, grp) VALUES(?,?,?)",
                      (m["id"], fac, area_by_code(f["code"], m["code"])))
        if new:
            c.commit()
            log.info("[machstate] %s: %d new Rank A machine(s) given an area", f["code"], len(new))
    return [dict(r) for r in c.execute(
        """SELECT m.id, m.code, m.name, m.line, COALESCE(s.tag,'') tag, COALESCE(s.run_on,1) run_on,
                  COALESCE(s.active,0) mapped, COALESCE(g.grp,'') grp
           FROM machines m LEFT JOIN ms_signal s ON s.machine_id=m.id LEFT JOIN ms_group g ON g.machine_id=m.id
           WHERE m.factory_id=? AND m.active=1 AND (UPPER(COALESCE(m.criticality,''))='A' OR s.id IS NOT NULL)
           ORDER BY m.line, m.code""", (fac,))]


def _status_link():
    cfg = load_cfg()
    return {"enabled": bool(cfg.get("enabled")), "host": cfg.get("host") or "", "port": cfg.get("port"),
            "connected": bool(_link["connected"]), "err": _link["err"], "msgs": _link["msgs"],
            "last": _ts(_link["last"]) if _link["last"] else "", "lib": _link["lib"],
            "tags": len(_tags)}


# ---------------------------------------------------------------- API
@router.get("/status")
async def status(req: Request):
    """Live: every Rank A machine of this plant, its state now and today's numbers."""
    u, fac = _user(req)
    now = datetime.now()
    d0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    with closing(db()) as c:
        ensure(c)
        ms = _rank_a(c, fac)
        evs = [dict(r) for r in c.execute(
            "SELECT * FROM ms_event WHERE factory_id=? AND (end_at='' OR end_at>=?) ORDER BY start_at",
            (fac, d0.strftime("%Y-%m-%d %H:%M:%S")))]
        pend = c.execute("SELECT COUNT(*) FROM ms_event WHERE factory_id=? AND state='stop' AND cls='' AND end_at<>''"
                         " AND secs>=?", (fac, int(load_cfg().get("explain_min") or 5) * 60)).fetchone()[0] \
            if load_cfg().get("explain_stops") else 0
    by = {}
    for e in evs:
        by.setdefault(e["machine_id"], []).append(e)
    out = []
    for m in ms:
        st = _mstate.get(m["id"], {}) if m["mapped"] else {}
        tv = _tags.get(m["tag"]) if m["tag"] else None
        run = sum(_clip(e, d0, now, now) for e in by.get(m["id"], []) if e["state"] == "run")
        stp = sum(_clip(e, d0, now, now) for e in by.get(m["id"], []) if e["state"] == "stop")
        n = sum(1 for e in by.get(m["id"], []) if e["state"] == "stop" and (e["end_at"] == "" or e["start_at"] >= str(d0)))
        out.append({**m, "state": st.get("state") or ("" if m["mapped"] else "unmapped"), "since": st.get("since") or "",
                    "value": (tv or {}).get("v"), "value_at": _ts(tv["at"]) if tv else "",
                    "run_s": run, "stop_s": stp, "stops": n})
    return {"link": _status_link(), "machines": out, "pending": pend, "now": _now(), "groups": GROUPS,
            "explain_stops": bool(load_cfg().get("explain_stops"))}


@router.get("/stops")
async def stops(req: Request, pending: int = 1, d1: str = "", d2: str = "", mid: int = 0):
    u, fac = _user(req)
    cfg = load_cfg()
    q = ["e.factory_id=?", "e.state='stop'", "e.end_at<>''", "e.secs>=?"]
    p = [fac, int(cfg.get("explain_min") or 5) * 60]
    if pending:
        q.append("e.cls=''")
    if d1:
        q.append("e.start_at>=?"); p.append(d1[:10] + " 00:00:00")
    if d2:
        q.append("e.start_at<=?"); p.append(d2[:10] + " 23:59:59")
    if mid:
        q.append("e.machine_id=?"); p.append(mid)
    with closing(db()) as c:
        ensure(c)
        rows = [dict(r) for r in c.execute(
            f"""SELECT e.*, m.code, m.name, m.line, COALESCE(j.jobid,'') jobid FROM ms_event e
                JOIN machines m ON m.id=e.machine_id LEFT JOIN jobs j ON j.id=e.job_id
                WHERE {' AND '.join(q)} ORDER BY e.start_at DESC LIMIT 500""", p)]
        for r in rows:                 # a BD job reported on this machine around the stop
            if r["cls"] in ("", "bd") and not r["job_id"]:
                s = _p(r["start_at"])
                j = c.execute("""SELECT id, jobid, created_at FROM jobs WHERE machine_id=? AND jobtype='BD'
                                 AND created_at BETWEEN ? AND ? ORDER BY created_at LIMIT 1""",
                              (r["machine_id"], str(s - timedelta(minutes=30)), r["end_at"])).fetchone()
                r["suggest_job"] = dict(j) if j else None
    return {"stops": rows, "reasons": PLANNED_REASONS, "explain_min": cfg.get("explain_min")}


@router.post("/stops/{eid}")
async def classify(eid: int, req: Request):
    """{cls: 'bd'|'planned'|'', reason, job_id} — '' puts it back on the list."""
    u, fac = _user(req, EDIT_ROLES)
    b = await req.json()
    cls = str(b.get("cls") or "")
    if cls not in ("bd", "planned", ""):
        raise HTTPException(400, {"msg": "cls must be bd, planned or empty"})
    with closing(db()) as c:
        e = c.execute("SELECT * FROM ms_event WHERE id=? AND factory_id=?", (eid, fac)).fetchone()
        if not e or e["state"] != "stop":
            raise HTTPException(404, {"msg": "stop not found"})
        jid = int(b.get("job_id") or 0)
        if jid and not c.execute("SELECT 1 FROM jobs WHERE id=? AND machine_id=?", (jid, e["machine_id"])).fetchone():
            raise HTTPException(400, {"msg": "that job is not on this machine"})
        c.execute("UPDATE ms_event SET cls=?, reason=?, job_id=?, by_name=?, by_at=? WHERE id=?",
                  (cls, str(b.get("reason") or "")[:120], jid if cls == "bd" else 0,
                   u.get("name") or "", _now() if cls else "", eid))
        c.commit()
    return {"ok": True}


@router.get("/report")
async def report(req: Request, d1: str = "", d2: str = ""):
    """Per machine for d1..d2: run, stop by kind, no signal, availability, MTBF / MTTR from the signal."""
    u, fac = _user(req)
    now = datetime.now()
    a = _p((d1 or now.strftime("%Y-%m-%d"))[:10] + " 00:00:00")
    b = min(now, _p((d2 or now.strftime("%Y-%m-%d"))[:10] + " 23:59:59") + timedelta(seconds=1))
    if not a or not b or b <= a:
        raise HTTPException(400, {"msg": "bad dates"})
    with closing(db()) as c:
        ensure(c)
        ms = [m for m in _rank_a(c, fac) if m["mapped"]]
        evs = [dict(r) for r in c.execute(
            "SELECT * FROM ms_event WHERE factory_id=? AND start_at<? AND (end_at='' OR end_at>?)",
            (fac, str(b)[:19], str(a)[:19]))]
    by = {}
    for e in evs:
        by.setdefault(e["machine_id"], []).append(e)
    rows, T = [], {"run": 0, "bd": 0, "planned": 0, "micro": 0, "open": 0, "nosig": 0, "bd_n": 0}
    for m in ms:
        x = {"run": 0, "bd": 0, "planned": 0, "micro": 0, "open": 0, "nosig": 0, "bd_n": 0, "stops": 0}
        for e in by.get(m["id"], []):
            s = _clip(e, a, b, now)
            if e["state"] == "run":
                x["run"] += s
            elif e["state"] == "nosig":
                x["nosig"] += s
            elif e["state"] == "stop":
                x["stops"] += 1
                k = e["cls"] if e["cls"] in ("bd", "planned", "micro") else "open"
                x[k] += s
                if k == "bd":
                    x["bd_n"] += 1
        busy = x["run"] + x["bd"] + x["micro"] + x["open"]          # planned stops are not lost time
        x["avail"] = round(100 * x["run"] / busy, 1) if busy else None
        x["mtbf_h"] = round(x["run"] / 3600 / x["bd_n"], 1) if x["bd_n"] else None
        x["mttr_min"] = round(x["bd"] / 60 / x["bd_n"], 1) if x["bd_n"] else None
        rows.append({"id": m["id"], "code": m["code"], "name": m["name"], "line": m["line"], "grp": m["grp"], **x})
        for k in T:
            T[k] += x[k]
    busy = T["run"] + T["bd"] + T["micro"] + T["open"]
    T["avail"] = round(100 * T["run"] / busy, 1) if busy else None
    T["mtbf_h"] = round(T["run"] / 3600 / T["bd_n"], 1) if T["bd_n"] else None
    T["mttr_min"] = round(T["bd"] / 60 / T["bd_n"], 1) if T["bd_n"] else None
    return {"d1": str(a)[:10], "d2": str(b - timedelta(seconds=1))[:10], "rows": rows, "total": T, "groups": GROUPS}


@router.get("/config")
async def get_config(req: Request):
    u, fac = _user(req, ("admin",))
    cfg = load_cfg()
    with closing(db()) as c:
        ensure(c)
        ms = _rank_a(c, fac)
    return {"cfg": {**cfg, "password": "", "has_password": bool(cfg.get("password"))}, "link": _status_link(),
            "machines": ms, "groups": GROUPS,
            "tags": sorted(({"tag": k, "v": v["v"], "on": v["on"], "at": _ts(v["at"])} for k, v in _tags.items()),
                           key=lambda x: x["tag"])[:3000]}


@router.post("/config")
async def set_config(req: Request):
    u, fac = _user(req, ("admin",))
    b = await req.json()
    cfg = load_cfg()
    for k in ("enabled", "explain_stops"):
        if k in b:
            cfg[k] = bool(b[k])
    for k in ("host", "username", "client_id"):
        if k in b:
            cfg[k] = str(b[k] or "").strip()[:120]
    if b.get("password"):
        cfg["password"] = str(b["password"])[:120]
    for k, lo, hi in (("port", 1, 65535), ("explain_min", 1, 240), ("stale_s", 0, 86400)):
        if k in b:
            try:
                cfg[k] = max(lo, min(hi, int(b[k])))
            except (TypeError, ValueError):
                pass
    if "topics" in b:
        t = b["topics"] if isinstance(b["topics"], list) else str(b["topics"]).replace(",", "\n").split("\n")
        cfg["topics"] = [x.strip() for x in t if x.strip()][:20] or ["shareio/#"]
    save_cfg(cfg)
    _client_start()
    return {"ok": True}


@router.post("/signals")
async def set_signals(req: Request):
    """{rows: [{machine_id, tag, run_on, grp}]} — an empty tag removes the machine's signal; grp is its area."""
    u, fac = _user(req, ("admin",))
    b = await req.json()
    n = 0
    with closing(db()) as c:
        ensure(c)
        for r in (b.get("rows") or [])[:2000]:
            mid = int(r.get("machine_id") or 0)
            if not mid or not c.execute("SELECT 1 FROM machines WHERE id=? AND factory_id=?", (mid, fac)).fetchone():
                continue
            if "grp" in r:                         # b652: the machine's area on the page
                g = str(r.get("grp") or "")
                if g and g not in {x[0] for x in GROUPS}:
                    continue
                c.execute("INSERT OR REPLACE INTO ms_group(machine_id, factory_id, grp) VALUES(?,?,?)", (mid, fac, g))
            if "tag" not in r:
                n += 1
                continue
            tag = str(r.get("tag") or "").strip()[:200]
            if not tag:
                c.execute("DELETE FROM ms_signal WHERE machine_id=?", (mid,))
            else:
                run_on = 0 if str(r.get("run_on")) == "0" else 1
                if c.execute("SELECT 1 FROM ms_signal WHERE machine_id=?", (mid,)).fetchone():
                    c.execute("UPDATE ms_signal SET tag=?, run_on=?, active=1, updated_at=?, updated_by=? WHERE machine_id=?",
                              (tag, run_on, _now(), u.get("name") or "", mid))
                else:
                    c.execute("""INSERT INTO ms_signal(factory_id, machine_id, tag, run_on, active, updated_at, updated_by)
                                 VALUES(?,?,?,?,1,?,?)""", (fac, mid, tag, run_on, _now(), u.get("name") or ""))
            n += 1
        c.commit()
    _load_signals()
    with _lock:                         # apply the latest value at once, no need to wait for a change
        for tag, v in list(_tags.items()):
            if tag in _sig:
                _apply(tag, v["v"], v["at"])
    return {"ok": True, "saved": n}


# ---------------------------------------------------------------- b655: monthly review
async def _monthly(req, m):
    """Per Rank A machine with a signal, for month m (YYYY-MM):
    running hours and starts from the signal; BD jobs and BD downtime from the jobs, by the same
    count as the KPI page (kpi.kpi_downtime: Rank A, operating hours, void / excluded jobs left out);
    MTBF = running hours / BD jobs, MTTR = BD downtime / BD jobs, availability = run / (run + BD downtime)."""
    u, fac = _user(req)
    now = datetime.now()
    try:
        a = datetime.strptime((m or now.strftime("%Y-%m"))[:7] + "-01", "%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, {"msg": "month must be YYYY-MM"})
    nxt = (a.replace(day=28) + timedelta(days=4)).replace(day=1)
    b = min(now, nxt)
    if b <= a:
        raise HTTPException(400, {"msg": "that month has not started"})
    with closing(db()) as c:
        ensure(c)
        ms = [x for x in _rank_a(c, fac) if x["mapped"]]
        evs = [dict(r) for r in c.execute(
            "SELECT * FROM ms_event WHERE factory_id=? AND start_at<? AND (end_at='' OR end_at>?)",
            (fac, str(b)[:19], str(a)[:19]))]
        first = c.execute("SELECT MIN(start_at) FROM ms_event WHERE factory_id=?", (fac,)).fetchone()[0]
    from . import kpi
    dt = await kpi.kpi_downtime(req, d_from=str(a)[:10], d_to=str(nxt - timedelta(days=1))[:10], crit="A")
    bd = {x["machine_id"]: x for x in (dt.get("machines") or []) if x.get("machine_id")}
    by = {}
    for e in evs:
        by.setdefault(e["machine_id"], []).append(e)
    span = (b - a).total_seconds()
    rows = []
    T = {"run_h": 0.0, "bd_n": 0, "bd_h": 0.0, "starts": 0}
    for x in ms:
        run = sum(_clip(e, a, b, now) for e in by.get(x["id"], []) if e["state"] == "run")
        seen = sum(_clip(e, a, b, now) for e in by.get(x["id"], []) if e["state"] in ("run", "stop"))
        starts = sum(1 for e in by.get(x["id"], []) if e["state"] == "run" and e["start_at"] >= str(a)[:19])
        j = bd.get(x["id"]) or {}
        n, bmin = int(j.get("bd_count") or 0), float(j.get("total_min") or 0)
        rh, bh = run / 3600, bmin / 60
        rows.append({"id": x["id"], "code": x["code"], "name": x["name"], "grp": x["grp"],
                     "run_h": round(rh, 1), "starts": starts, "cover": round(100 * seen / span) if span else 0,
                     "bd_n": n, "bd_h": round(bh, 1),
                     "mtbf_h": round(rh / n, 1) if n else None, "mttr_h": round(bh / n, 2) if n else None,
                     "avail": round(100 * rh / (rh + bh), 1) if rh + bh else None})
        T["run_h"] += rh; T["bd_n"] += n; T["bd_h"] += bh; T["starts"] += starts
    T = {"run_h": round(T["run_h"], 1), "bd_n": T["bd_n"], "bd_h": round(T["bd_h"], 1), "starts": T["starts"],
         "mtbf_h": round(T["run_h"] / T["bd_n"], 1) if T["bd_n"] else None,
         "mttr_h": round(T["bd_h"] / T["bd_n"], 2) if T["bd_n"] else None,
         "avail": round(100 * T["run_h"] / (T["run_h"] + T["bd_h"]), 1) if T["run_h"] + T["bd_h"] else None}
    return {"month": str(a)[:7], "to": str(b)[:16], "partial": b < nxt, "rows": rows, "total": T,
            "groups": GROUPS, "since": (first or "")[:10], "mapped": len(ms)}


@router.get("/monthly")
async def monthly(req: Request, m: str = ""):
    return await _monthly(req, m)


@router.get("/monthly.xlsx")
async def monthly_xlsx(req: Request, m: str = ""):
    from io import BytesIO
    from fastapi.responses import Response
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    r = await _monthly(req, m)
    gname = {g[0]: g[2] for g in GROUPS}
    wb = Workbook()
    ws = wb.active
    ws.title = "Monthly review " + r["month"]
    ws.append([f"Rank A machines — running hours and breakdowns · {r['month']}" + (f" (to {r['to']})" if r["partial"] else "")])
    ws.append(["Running hours from the machine signal (ShareIO); BD jobs and BD downtime from Smart Factory BD jobs "
               "(same count as the KPI page). MTBF = running h / BD jobs · MTTR = BD downtime / BD jobs · "
               "Availability = run / (run + BD downtime)."])
    ws.append([])
    head = ["Area", "Machine", "Name", "Running h", "Starts", "Signal coverage %", "BD jobs", "BD downtime h",
            "MTBF h", "MTTR h", "Availability %"]
    ws.append(head)
    for x in r["rows"]:
        ws.append([gname.get(x["grp"], ""), x["code"], x["name"], x["run_h"], x["starts"], x["cover"], x["bd_n"],
                   x["bd_h"], x["mtbf_h"], x["mttr_h"], x["avail"]])
    T = r["total"]
    ws.append(["Total", "", "", T["run_h"], T["starts"], "", T["bd_n"], T["bd_h"], T["mtbf_h"], T["mttr_h"], T["avail"]])
    for row in ws.iter_rows():
        for cl in row:
            cl.font = Font(name="Arial", size=10, bold=(cl.row in (1, 4) or cl.row == ws.max_row))
    for cl in ws[4]:
        cl.fill = PatternFill("solid", fgColor="DBEAFE")
    for col, w in zip("ABCDEFGHIJK", (16, 12, 34, 11, 8, 10, 8, 12, 9, 9, 12)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A5"
    bio = BytesIO()
    wb.save(bio)
    return Response(bio.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="rank-a-running-hours-{r["month"]}.xlsx"'})
