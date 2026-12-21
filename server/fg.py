"""FG Stock — finished-goods receive / issue / checker. Replaces the FG team's Access
database (Stock_FinishedGoods New.accdb) and the paper form F-WI04-WHD01-04.

A third app inside the CMMS login (after CMMS and Warehouse): same server, same users,
same plant chosen at sign-in. Pages: /fg.html. API: /api/fg/*. Tables: fg_*.

THE FLOW
  1. FG Receiver (phone) scans the pallet-slip QR. The pallet's data is read from the
     PACKING record (fg_packing — see "Packing source" below), shown as a checklist:
     every item OK / NG, NG needs a comment (same idea as the PM checklist).
       Approve  -> a row in fg_receive (status 'waiting'), packing record = 'moved_to_fg'
       Reject   -> a row in fg_receive (status 'rejected', never counted),
                   packing record = 'rejected_by_fg' with the comments
  2. FG Issuer (phone) scans a pallet (or types a lot) that is in stock, fills customer /
     release type / qty / plate, ticks the checklist -> a row in fg_release ('waiting').
  3. Checker (PC) sees everything 'waiting' and confirms -> 'confirmed' = posted to stock.
     Send back -> 'sentback' (a received pallet goes back to 'packed' so it can be
     scanned again; an issue line simply stops reserving stock).

STOCK = confirmed receive − (confirmed + waiting release), per product + lot. Waiting
releases already reserve, so the same bags cannot be issued twice while the checker is
away. Nothing is deleted; every change writes fg_log.

PACKING SOURCE. The real packing-room database is not connected yet. Until it is,
fg_packing holds the packing record: a slip QR that is not there yet is added from the
QR's own JSON on first scan (src='qr'), and admins can key a record by hand. When the
packing DB is given, replace packing_lookup() / packing_mark() — nothing else changes.

ACCESS HISTORY. import_access() copies tbl_Product, tbl_Customer, tbl_ProductType,
tbl_Checker, tbl_EMPshift, tbl_Receive_Product and tbl_Release_Product (as 'confirmed',
src='access'). It is keyed on the Access ID, so it can be re-run while the team is still
using Access before go-live — it only adds rows it has not seen. Run:
    python import_fg_access.py --plant PC --csv fg_import        (CSV export)
    python import_fg_access.py --plant PC --accdb "...accdb"      (Windows + Access driver)

ROLES (users.fg_role, set on FG › Users): admin · receiver · issuer · checker.
CMMS admins are always FG admin. users.fg_only = 1 sends the login straight to /fg.html.
"""
import asyncio
import csv
import datetime
import json
import os
import re
import time
from contextlib import closing

from fastapi import APIRouter, Request, HTTPException

from .db import db, now, hash_pw, _table_cols
from .auth import user_from

router = APIRouter(prefix="/api/fg")

FG_ROLES = ("admin", "packing", "packcheck", "receiver", "issuer", "checker", "viewer")
# b570: FG Viewer (read only) — sees only the pages ticked for that person in CMMS › Manage › Users
# (users.fg_pages). Any of these may be ticked; nothing that saves, scans, prints slips or confirms.
VIEW_PAGES = ("home", "shdash", "pkdash", "lotdash", "isrep", "trace", "stock", "card", "hrecv", "hrel", "daily", "rfiles")
CAN = {
    "admin": {"view", "pack", "packcheck", "receive", "issue", "check", "admin", "master"},
    "packing": {"view", "pack"},                 # packing room: make + print the A6 QR slip
    "packcheck": {"view", "packcheck"},          # b497 packing-room checker: scan slip QR -> verify -> approve / reject
    "checker": {"view", "check", "master"},     # b544: + the master pages (not users / Access import / Access archive)
    "receiver": {"view", "receive"},
    "issuer": {"view", "issue"},
    "viewer": {"view"},                          # b570: read only — pages from users.fg_pages
}
PACK_TYPES = ("Finished Goods", "Semi", "WIP")         # b520: "Repack" renamed "Semi"; WIP added
DEFAULT_LISTS = {   # the old VB pallet-slip app's lists — editable in FG › Lists
    "machine": ("Pack 1 - Rovema", "Pack 2 - Form Fill", "Pack 3 - Rotary Pack", "Pack 4 - Statec", "Pack 6 - Chronos",
                "Pack 7 - Manual", "Pack 8 - Formfill Mini"),
    "line": ("Extruder Line 1", "Extruder Line 2", "Extruder Line 3", "Extruder 1 & 2", "Extruder 2 & 3", "Extruder 1 & 3"),
}
RELEASE_TYPES = ("ขาย", "อื่นๆ", "ชำรุด", "Repack")          # sale · other · damaged · repack
GET_TYPES = ("รับเข้าจากแพคกิ้ง", "รับเข้างานรีแพค")          # from packing · from repack


# ---------------------------------------------------------------- schema
def ensure(c):
    c.execute("""CREATE TABLE IF NOT EXISTS fg_products(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, code TEXT, name TEXT DEFAULT '',
        type_id TEXT DEFAULT '', packaging TEXT DEFAULT '', weight REAL DEFAULT 0,
        shelf_life_days INTEGER DEFAULT 0, owner TEXT DEFAULT '', active INTEGER DEFAULT 1,
        updated_at TEXT DEFAULT '', UNIQUE(factory_id, code))""")
    c.execute("""CREATE TABLE IF NOT EXISTS fg_product_types(
        factory_id INTEGER, code TEXT, name TEXT DEFAULT '', PRIMARY KEY(factory_id, code))""")
    c.execute("""CREATE TABLE IF NOT EXISTS fg_customers(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, code TEXT, name TEXT DEFAULT '',
        active INTEGER DEFAULT 1, UNIQUE(factory_id, code))""")
    c.execute("""CREATE TABLE IF NOT EXISTS fg_people(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, kind TEXT, name TEXT,
        active INTEGER DEFAULT 1, UNIQUE(factory_id, kind, name))""")       # kind: checker | leader
    c.execute("""CREATE TABLE IF NOT EXISTS fg_packing(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, pkey TEXT,
        lot_no TEXT DEFAULT '', pallet_no TEXT DEFAULT '', product_code TEXT DEFAULT '',
        product_name TEXT DEFAULT '', packaging TEXT DEFAULT '', qty REAL DEFAULT 0,
        unit TEXT DEFAULT 'กระสอบ', weight_unit REAL DEFAULT 0, mfg TEXT DEFAULT '', exp TEXT DEFAULT '',
        station TEXT DEFAULT '', operator TEXT DEFAULT '', raw_qr TEXT DEFAULT '',
        packed_at TEXT DEFAULT '', src TEXT DEFAULT 'qr',
        status TEXT DEFAULT 'packed', status_at TEXT DEFAULT '', status_by TEXT DEFAULT '',
        note TEXT DEFAULT '', UNIQUE(factory_id, pkey))""")
    pcols = _table_cols(c, "fg_packing")
    for col, typ in (("slip_no", "INTEGER DEFAULT 0"), ("doc_no", "TEXT DEFAULT ''"), ("pack_machine", "TEXT DEFAULT ''"),
                     ("pd_line", "TEXT DEFAULT ''"), ("pack_type", "TEXT DEFAULT ''"), ("bag_weight", "TEXT DEFAULT ''"),
                     ("total_weight", "REAL DEFAULT 0"), ("staff_name", "TEXT DEFAULT ''"),
                     ("pc_status", "TEXT DEFAULT 'approved'"), ("pc_by", "TEXT DEFAULT ''"), ("pc_at", "TEXT DEFAULT ''"),
                     ("pc_note", "TEXT DEFAULT ''"), ("created_by", "TEXT DEFAULT ''"), ("edited_by", "TEXT DEFAULT ''"),
                     ("edited_at", "TEXT DEFAULT ''"), ("legacy_code", "TEXT DEFAULT ''"),
                     ("print_count", "INTEGER DEFAULT 0"), ("printed_at", "TEXT DEFAULT ''"),
                     ("fg_reject_at", "TEXT DEFAULT ''"), ("fixed_at", "TEXT DEFAULT ''"),
                     ("lot_run", "INTEGER DEFAULT 1"), ("scode", "TEXT DEFAULT ''"),
                     ("exp_sfx", "TEXT DEFAULT ''"), ("exp_fmt", "TEXT DEFAULT ''"),
                     # b564: part-pallet issue -> the bags left get a NEW slip (src='split'), linked to the
                     # slip it came from (parent_id), the first slip of the pallet (root_id) and the release (split_rel)
                     ("parent_id", "INTEGER DEFAULT 0"), ("root_id", "INTEGER DEFAULT 0"), ("split_rel", "INTEGER DEFAULT 0"),
                     ("split_printed_at", "TEXT DEFAULT ''"), ("split_print_count", "INTEGER DEFAULT 0"),
                     ("pkg_code", "TEXT DEFAULT ''")):   # b567: packaging code(s) from Master Data, "PK…, PK…"
        if col not in pcols:
            c.execute(f"ALTER TABLE fg_packing ADD COLUMN {col} {typ}")
    c.execute("CREATE INDEX IF NOT EXISTS ix_fg_pack_lot ON fg_packing(factory_id, product_code, lot_no)")
    # b531: short QR code = lot (9 digits) + slip no. (3) + 1 random letter = 13 characters,
    # e.g. 261102001010K. Lot + slip can repeat (a lot packed again as run 2), so the random
    # letter keeps them apart, and the UNIQUE index refuses any repeat. Given out in Python
    # (with a retry), never by the database.
    c.execute("DROP TRIGGER IF EXISTS tr_fg_pack_scode")
    c.execute("DROP INDEX IF EXISTS ux_fg_pack_scode")
    c.execute("UPDATE fg_packing SET scode='' WHERE scode IS NULL OR length(scode)<>13 OR scode GLOB '*[^0-9A-Z]*'")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_fg_pack_scode ON fg_packing(scode) WHERE scode<>''")
    c.execute("CREATE INDEX IF NOT EXISTS ix_fg_pack_scode ON fg_packing(scode)")   # b533: fast look-up (scan / new code)
    _assign_codes(c)
    # b524: Finish lot. A lot can be packed on several machines at once; each machine finishes
    # on its own. When the LAST machine finishes, the packer says whether the lot will come back
    # (paused: numbers continue) or not (closed). Packing a closed lot again either reopens it
    # (numbers continue) or starts a new run (#1 again, run 2 — its own pkey and QR).
    c.execute("""CREATE TABLE IF NOT EXISTS fg_lot(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, product_code TEXT, lot_no TEXT,
        run INTEGER DEFAULT 1, status TEXT DEFAULT 'open', last_slip INTEGER DEFAULT 0,
        finished_at TEXT DEFAULT '', finished_by TEXT DEFAULT '', created_at TEXT DEFAULT '',
        UNIQUE(factory_id, product_code, lot_no, run))""")
    c.execute("""CREATE TABLE IF NOT EXISTS fg_shift_reports(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, d TEXT, shift TEXT, file TEXT DEFAULT '',
        lots INTEGER DEFAULT 0, pallets INTEGER DEFAULT 0, bags REAL DEFAULT 0, kg REAL DEFAULT 0,
        made_at TEXT DEFAULT '', made_by TEXT DEFAULT '', UNIQUE(factory_id, d, shift))""")
    if "fmt" not in _table_cols(c, "fg_shift_reports"):
        c.execute("ALTER TABLE fg_shift_reports ADD COLUMN fmt INTEGER DEFAULT 1")
    c.execute("""CREATE TABLE IF NOT EXISTS fg_shift_pack(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, d TEXT, shift TEXT, lot_no TEXT,
        packs TEXT DEFAULT '', updated_at TEXT DEFAULT '', updated_by TEXT DEFAULT '',
        UNIQUE(factory_id, d, shift, lot_no))""")
    c.execute("""CREATE TABLE IF NOT EXISTS fg_lot_mc(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, product_code TEXT, lot_no TEXT,
        run INTEGER DEFAULT 1, machine TEXT, finished_at TEXT DEFAULT '', finished_by TEXT DEFAULT '',
        UNIQUE(factory_id, product_code, lot_no, run, machine))""")
    c.execute("CREATE INDEX IF NOT EXISTS ix_fg_pack_leg ON fg_packing(factory_id, legacy_code)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_fg_pack_pc ON fg_packing(factory_id, pc_status)")
    c.execute("""CREATE TABLE IF NOT EXISTS fg_receive(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, src TEXT DEFAULT 'app',
        access_id INTEGER, pkey TEXT DEFAULT '', lot_no TEXT DEFAULT '', pallet_no TEXT DEFAULT '',
        product_id TEXT DEFAULT '', product_name TEXT DEFAULT '', packaging TEXT DEFAULT '',
        qty REAL DEFAULT 0, unit TEXT DEFAULT '', weight_unit REAL DEFAULT 0, total_kg REAL DEFAULT 0,
        mfg TEXT DEFAULT '', exp TEXT DEFAULT '', net_weight TEXT DEFAULT '',
        receive_date TEXT DEFAULT '', receive_time TEXT DEFAULT '', receive_man TEXT DEFAULT '',
        receive_type TEXT DEFAULT 'FG', get_type TEXT DEFAULT '', location TEXT DEFAULT '',
        memo TEXT DEFAULT '', target_weight REAL DEFAULT 0, packing_id INTEGER DEFAULT 0,
        checklist TEXT DEFAULT '', recv_by TEXT DEFAULT '', recv_at TEXT DEFAULT '',
        status TEXT DEFAULT 'waiting', checker TEXT DEFAULT '', checked_by TEXT DEFAULT '',
        checked_at TEXT DEFAULT '', note TEXT DEFAULT '', log TEXT DEFAULT '')""")
    c.execute("CREATE INDEX IF NOT EXISTS ix_fg_recv_st ON fg_receive(factory_id, status)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_fg_recv_lot ON fg_receive(factory_id, product_id, lot_no)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_fg_recv_pkey ON fg_receive(factory_id, pkey)")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_fg_recv_acc ON fg_receive(factory_id, src, access_id)")
    c.execute("""CREATE TABLE IF NOT EXISTS fg_release(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, src TEXT DEFAULT 'app',
        access_id INTEGER, release_no TEXT DEFAULT '', lot_no TEXT DEFAULT '', pkey TEXT DEFAULT '',
        receive_id INTEGER DEFAULT 0, product_id TEXT DEFAULT '', product_name TEXT DEFAULT '',
        packaging TEXT DEFAULT '', qty REAL DEFAULT 0, unit TEXT DEFAULT '', total_kg REAL DEFAULT 0,
        release_date TEXT DEFAULT '', release_time TEXT DEFAULT '', release_end TEXT DEFAULT '',
        release_man TEXT DEFAULT '', customer_id TEXT DEFAULT '', release_type TEXT DEFAULT '',
        memo TEXT DEFAULT '', plate TEXT DEFAULT '', checklist TEXT DEFAULT '',
        issue_by TEXT DEFAULT '', issue_at TEXT DEFAULT '', status TEXT DEFAULT 'waiting',
        checker TEXT DEFAULT '', checked_by TEXT DEFAULT '', checked_at TEXT DEFAULT '',
        note TEXT DEFAULT '', log TEXT DEFAULT '')""")
    rcols = _table_cols(c, "fg_release")
    for col, typ in (("issue_mode", "TEXT DEFAULT ''"), ("pallet_bags", "REAL DEFAULT 0"),
                     ("photo", "TEXT DEFAULT ''"), ("photo_at", "TEXT DEFAULT ''"), ("photo_saved_at", "TEXT DEFAULT ''"),
                     ("pallet_no", "TEXT DEFAULT ''"),    # b565: the slip scanned (e.g. "37-1" after a split)
                     ("slip_code", "TEXT DEFAULT ''")):   # b566: QR code of the slip scanned (the "old" code)
        if col not in rcols:
            c.execute(f"ALTER TABLE fg_release ADD COLUMN {col} {typ}")
    c.execute("CREATE INDEX IF NOT EXISTS ix_fg_rel_st ON fg_release(factory_id, status)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_fg_rel_lot ON fg_release(factory_id, product_id, lot_no)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_fg_rel_rid ON fg_release(receive_id)")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_fg_rel_acc ON fg_release(factory_id, src, access_id)")
    # b481 speed: date lookups for history / today counters / stock-cache signature
    for ix, t, cols in (("ix_fg_recv_d", "fg_receive", "factory_id, receive_date"), ("ix_fg_recv_at", "fg_receive", "factory_id, recv_at"),
                        ("ix_fg_recv_ck", "fg_receive", "factory_id, checked_at"), ("ix_fg_rel_d", "fg_release", "factory_id, release_date"),
                        ("ix_fg_rel_at", "fg_release", "factory_id, issue_at"), ("ix_fg_rel_ck", "fg_release", "factory_id, checked_at"),
                        ("ix_fg_recv_stq", "fg_receive", "factory_id, status, product_id, lot_no, qty"),
                        ("ix_fg_rel_stq", "fg_release", "factory_id, status, product_id, lot_no, qty")):
        c.execute(f"CREATE INDEX IF NOT EXISTS {ix} ON {t}({cols})")
    # change counter: any insert / update / delete on receive or release bumps it, so the
    # cached stock balance knows when to recompute (covers the app, the importers and hand edits)
    try:
        c.execute("CREATE TABLE IF NOT EXISTS fg_ver(k TEXT PRIMARY KEY, v INTEGER DEFAULT 0)")
        c.execute("INSERT OR IGNORE INTO fg_ver(k, v) VALUES('stock', 0)")
        for t in ("fg_receive", "fg_release"):
            for ev in ("INSERT", "UPDATE", "DELETE"):
                c.execute(f"""CREATE TRIGGER IF NOT EXISTS tr_{t}_{ev.lower()}_ver AFTER {ev} ON {t}
                              BEGIN UPDATE fg_ver SET v = v + 1 WHERE k = 'stock'; END""")
    except Exception:
        pass
    c.execute("""CREATE TABLE IF NOT EXISTS fg_lists(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER DEFAULT 0, kind TEXT, name TEXT,
        sort INTEGER DEFAULT 0, active INTEGER DEFAULT 1)""")
    if not c.execute("SELECT 1 FROM fg_lists LIMIT 1").fetchone():
        for kind, names in DEFAULT_LISTS.items():
            for i, n in enumerate(names):
                c.execute("INSERT INTO fg_lists(factory_id,kind,name,sort,active) VALUES(0,?,?,?,1)", (kind, n, i))
    # b520: machines added after the lists were first seeded, and the pack type renamed
    for _n in ("Pack 7 - Manual", "Pack 8 - Formfill Mini"):
        if not c.execute("SELECT 1 FROM fg_lists WHERE kind='machine' AND name=?", (_n,)).fetchone():
            _s = c.execute("SELECT COALESCE(MAX(sort),0)+1 FROM fg_lists WHERE kind='machine'").fetchone()[0]
            c.execute("INSERT INTO fg_lists(factory_id,kind,name,sort,active) VALUES(0,'machine',?,?,1)", (_n, _s))
    try:
        c.execute("UPDATE fg_packing SET pack_type='Semi' WHERE pack_type='Repack'")
    except Exception:
        pass
    c.execute("""CREATE TABLE IF NOT EXISTS fg_plants(factory_id INTEGER PRIMARY KEY, enabled INTEGER DEFAULT 1)""")
    c.execute("""CREATE TABLE IF NOT EXISTS fg_log(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, kind TEXT, ref_id INTEGER,
        action TEXT, note TEXT DEFAULT '', user_name TEXT DEFAULT '', created_at TEXT DEFAULT '')""")
    # b502: the whole old Access database, every table and every column, row by row as JSON.
    # b543: it lives in its OWN file now (data/fg_access_archive.db) — 400k rows / ~300 MB made
    # cmms.db 456 MB. A copy left in the main database from before is moved out here, once.
    move_raw_out(c)
    # b497: every pallet-slip print, one row per slip per print, by user (reprint audit)
    c.execute("""CREATE TABLE IF NOT EXISTS fg_print_log(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, packing_id INTEGER, copy_no INTEGER DEFAULT 1,
        reprint INTEGER DEFAULT 0, reason TEXT DEFAULT '', user_id INTEGER DEFAULT 0, user_name TEXT DEFAULT '',
        ip TEXT DEFAULT '', printed_at TEXT DEFAULT '')""")
    c.execute("CREATE INDEX IF NOT EXISTS ix_fg_prl_pk ON fg_print_log(factory_id, packing_id)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_fg_prl_at ON fg_print_log(factory_id, printed_at)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_fg_log_at ON fg_log(factory_id, kind, created_at)")
    # b591: "has this slip been scanned / revived before" is asked by slip (ref_id) on every scan and
    # for every row of the scan history. Without this index each question read the plant's whole
    # packing log — 7 s for one day's history on the server, and the whole app waited behind it.
    c.execute("CREATE INDEX IF NOT EXISTS ix_fg_log_ref ON fg_log(factory_id, kind, ref_id, action)")
    cols = _table_cols(c, "users")
    if "fg_role" not in cols:
        c.execute("ALTER TABLE users ADD COLUMN fg_role TEXT DEFAULT ''")
    if "fg_only" not in cols:
        c.execute("ALTER TABLE users ADD COLUMN fg_only INTEGER DEFAULT 0")
    # b471: one person, several functions. fg_roles = comma list, fg_default = what opens first
    # ('cmms' or one of the roles). fg_role is kept = the first role, for older code.
    if "fg_roles" not in cols:
        c.execute("ALTER TABLE users ADD COLUMN fg_roles TEXT DEFAULT ''")
        c.execute("UPDATE users SET fg_roles=COALESCE(fg_role,'') WHERE COALESCE(fg_role,'')<>''")
    if "fg_default" not in cols:
        c.execute("ALTER TABLE users ADD COLUMN fg_default TEXT DEFAULT ''")
    # b575: customer details (checker PC) + who added it (the loader can add a customer while scanning)
    ccols = _table_cols(c, "fg_customers")
    for col in ("contact", "phone", "address", "note", "src", "created_by", "created_at", "updated_by", "updated_at"):
        if col not in ccols:
            c.execute(f"ALTER TABLE fg_customers ADD COLUMN {col} TEXT DEFAULT ''")
    if "fg_pages" not in cols:       # b570: FG Viewer — comma list of VIEW_PAGES this person may open
        c.execute("ALTER TABLE users ADD COLUMN fg_pages TEXT DEFAULT ''")
    if "fg_packsup" not in cols:     # b553: หัวหน้าแพค (pack supervisor / production manager) — approves scan overrides
        c.execute("ALTER TABLE users ADD COLUMN fg_packsup INTEGER DEFAULT 0")
    # b503: slips made from the Access history were stored with no QR text, so their QR was a
    # code of nothing — it scanned as blank. Give every such slip the same QR a new slip carries.
    try:
        for r in c.execute("SELECT * FROM fg_packing WHERE COALESCE(raw_qr,'')='' AND COALESCE(lot_no,'')<>''"
                           " AND COALESCE(pallet_no,'')<>''").fetchall():
            c.execute("UPDATE fg_packing SET raw_qr=? WHERE id=?", (slip_qr(dict(r)), r["id"]))
    except Exception:
        pass
    try:
        _nice_names(c)        # b567
    except Exception as e:
        print(f"[fg] name case fix skipped: {e}")
    try:
        n = _fill_pkg(c)      # b569
        if n:
            print(f"[fg] PKG code filled on {n} older slip(s) from Master Data")
    except Exception as e:
        print(f"[fg] PKG code fill skipped: {e}")
    try:
        n = _fill_names(c)    # b572
        if n:
            print(f"[fg] product name filled on {n} slip / receive / issue row(s)")
    except Exception as e:
        print(f"[fg] product name fill skipped: {e}")


_READY = False


# ---------------------------------------------------------------- b543 raw Access archive file
ARCHIVE_FILE = "fg_access_archive.db"


def archive_path():
    from .config import DATA
    return os.path.join(DATA, ARCHIVE_FILE)


def aconn():
    """The raw Access archive (its own SQLite file, beside cmms.db)."""
    import sqlite3
    a = sqlite3.connect(archive_path(), timeout=60)
    a.row_factory = sqlite3.Row
    a.execute("""CREATE TABLE IF NOT EXISTS fg_access_raw(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, tbl TEXT, row_key TEXT, sort_key TEXT DEFAULT '',
        data TEXT DEFAULT '', imported_at TEXT DEFAULT '', UNIQUE(factory_id, tbl, row_key))""")
    a.execute("CREATE INDEX IF NOT EXISTS ix_fg_raw_t ON fg_access_raw(factory_id, tbl, sort_key)")
    return a


def move_raw_out(c, log=print):
    """Move fg_access_raw out of the main database into the archive file, then drop it there.
    Copied in batches, checked by count, and only then dropped — nothing is lost if it stops
    half-way (the next start carries on: INSERT OR IGNORE on the same keys)."""
    try:
        if not _table_cols(c, "fg_access_raw"):
            return 0
    except Exception:
        return 0
    n = c.execute("SELECT COUNT(*) FROM fg_access_raw").fetchone()[0]
    moved, last = 0, 0
    if n:
        log(f"[fg] moving {n:,} raw Access rows out of cmms.db into {ARCHIVE_FILE} …")
        with closing(aconn()) as a:
            while True:
                rows = c.execute("SELECT id,factory_id,tbl,row_key,sort_key,data,imported_at FROM fg_access_raw"
                                 " WHERE id>? ORDER BY id LIMIT 5000", (last,)).fetchall()
                if not rows:
                    break
                a.executemany("INSERT OR IGNORE INTO fg_access_raw(id,factory_id,tbl,row_key,sort_key,data,imported_at)"
                              " VALUES(?,?,?,?,?,?,?)", [tuple(r) for r in rows])
                a.commit()
                last = rows[-1][0]
                moved += len(rows)
            # every main row must now be in the archive (same factory + table + key)
            have = a.execute("SELECT COUNT(*) FROM fg_access_raw").fetchone()[0]
        if have < n:
            log(f"[fg] raw Access move NOT finished ({have:,} of {n:,}) — main copy kept")
            return 0
    c.execute("DROP TABLE fg_access_raw")
    c.commit()
    log(f"[fg] raw Access archive moved: {moved:,} rows -> {ARCHIVE_FILE} (run shrink_db.py to give the space back)")
    return moved


def conn():
    global _READY
    c = db()
    if not _READY:
        ensure(c)
        c.commit()
        _READY = True
    return c


# ---------------------------------------------------------------- who
FN_ORDER = ("packing", "packcheck", "receiver", "issuer", "checker", "viewer")


def _clean_roles(v):
    if isinstance(v, str):
        v = v.split(",")
    out = [r.strip() for r in (v or []) if r and r.strip() in FG_ROLES and r.strip() != "admin"]
    return [r for r in FN_ORDER if r in out]


def roles_of(u):
    """All FG roles of a person (admin -> ['admin'])."""
    if u.get("role") == "admin":
        return ["admin"]
    try:
        with closing(conn()) as c:
            r = c.execute("SELECT COALESCE(fg_roles,'') rs, COALESCE(fg_role,'') r FROM users WHERE id=?",
                          (u["id"],)).fetchone()
        if not r:
            return []
        return _clean_roles(r["rs"] or r["r"])
    except Exception:
        return []


def _clean_pages(v):
    if isinstance(v, str):
        v = v.split(",")
    got = {p.strip() for p in (v or []) if p and p.strip()}
    return [p for p in VIEW_PAGES if p in got]


def pages_of(u):
    """b570: the pages an FG Viewer may open ([] for everyone else)."""
    try:
        with closing(conn()) as c:
            r = c.execute("SELECT COALESCE(fg_pages,'') p FROM users WHERE id=?", (u["id"],)).fetchone()
        return _clean_pages(r["p"]) if r else []
    except Exception:
        return []


def ctx_read(req: Request, *pages):
    """b570: a read-only call behind the checker's rights (stock, stock card, history, trace, reports,
    dashboard): open to the checker / admin as before, and to an FG Viewer who has one of `pages` ticked.
    Anything that saves still uses ctx(req, "check") and stays closed to a viewer."""
    u = user_from(req)
    rs = roles_of(u)
    if "check" in caps_of(u, rs) or not ("viewer" in rs and set(pages) & set(pages_of(u))):
        return ctx(req, "check")
    return ctx(req, "view")


def role_of(u):
    """Main FG role ('' = no FG access) — the first of roles_of()."""
    rs = roles_of(u)
    return rs[0] if rs else ""


def fg_default(u):
    if u.get("role") == "admin":
        return "cmms"
    try:
        with closing(conn()) as c:
            r = c.execute("SELECT COALESCE(fg_default,'') d FROM users WHERE id=?", (u["id"],)).fetchone()
        return (r["d"] if r else "") or ""
    except Exception:
        return ""


def can_set(roles):
    out = set()
    for r in roles:
        out |= CAN.get(r, set())
    return out


def fg_only(u):
    if u.get("role") == "admin":
        return False
    try:
        with closing(conn()) as c:
            r = c.execute("SELECT COALESCE(fg_only,0) o FROM users WHERE id=?", (u["id"],)).fetchone()
        return bool(r and r["o"])
    except Exception:
        return False


def plant_on(c, fac):
    """Is FG Stock used in this plant? Set by admin on the app screen; until then a plant
    counts as on when it already holds FG data (today: BFLPC from the Access import)."""
    r = c.execute("SELECT enabled FROM fg_plants WHERE factory_id=?", (fac,)).fetchone()
    if r:
        return bool(r["enabled"])
    return bool(c.execute("SELECT 1 FROM fg_products WHERE factory_id=? LIMIT 1", (fac,)).fetchone()
                or c.execute("SELECT 1 FROM fg_packing WHERE factory_id=? LIMIT 1", (fac,)).fetchone())


def is_sup(u):
    """b553: pack supervisor / production manager tick (FG › Users) — admin always."""
    if u.get("role") == "admin":
        return True
    try:
        with closing(conn()) as c:
            r = c.execute("SELECT COALESCE(fg_packsup,0) s FROM users WHERE id=?", (u["id"],)).fetchone()
        return bool(r and r["s"])
    except Exception:
        return False


def caps_of(u, rs=None):
    out = can_set(rs if rs is not None else roles_of(u))
    if is_sup(u):
        out = out | {"override"}
    return out


def can_loc(u, rs=None):
    """b564: who may set the warehouse storage location on received pallets (Checker queue):
    admin, the FG checker role, or a warehouse manager (department WRH / FGS, CMMS role manager)."""
    if u.get("role") == "admin" or "check" in caps_of(u, rs):
        return True
    try:
        with closing(conn()) as c:
            r = c.execute("SELECT COALESCE(department,'') d, COALESCE(role,'') r FROM users WHERE id=?", (u["id"],)).fetchone()
        return bool(r and r["d"].upper() in ("WRH", "FGS") and r["r"] == "manager")
    except Exception:
        return False


def ctx(req: Request, need="view"):
    u = user_from(req)
    fac = u.get("active_factory") or u.get("factory_id")
    rs = roles_of(u)
    fr = rs[0] if rs else ""
    if need and need not in caps_of(u, rs):
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์ (no permission) — ask the FG admin"})
    if not fac:
        raise HTTPException(400, {"msg": "เลือกโรงงานก่อน (choose a plant at sign-in)"})
    if "admin" not in rs:
        with closing(conn()) as c:
            if not plant_on(c, fac):
                raise HTTPException(403, {"msg": "โรงงานนี้ยังไม่ได้เปิดใช้ FG Stock (FG Stock is not used in this plant)"})
    return u, fac, fr


def _who(u):
    return u.get("name") or u.get("username") or ""


def _log(c, fac, kind, ref, action, note, who):
    c.execute("INSERT INTO fg_log(factory_id,kind,ref_id,action,note,user_name,created_at) VALUES(?,?,?,?,?,?,?)",
              (fac, kind, ref, action, (note or "")[:500], who, now()))


_UNIT = re.compile(r"^(\(?)(\d+(?:\.\d+)?)?(KGS?|G|GM)(\.?)(\)?[.,]?)$")
_CODE = re.compile(r"^\(?[A-Z]{0,4}\d+[A-Z]{0,2}\)?[.,]?$")
_PACK = re.compile(r"^[\(\d\.X\*KGM\)]+[.,]?$")          # (1KG*20) · 40X400G · (0.08KGX150) · (8X1.2KG)


def nice_name(name):
    """b567: an ALL-CAPS product name -> the same style as the rest ("Cat26% Sunny Cat (20 kg)").
    Names that already have small letters are left exactly as they are."""
    t = re.sub(r"\s+", " ", (name or "").strip())
    if not t or re.search(r"[a-z฀-๿]", t) or not re.search(r"[A-Z]", t):
        return t
    out = []
    for w in t.split(" "):
        prev = out[-1] if out else ""
        m = _UNIT.match(w)
        if m and (m.group(2) or re.search(r"\d\)?$", prev)):
            out.append(f"{m.group(1)}{m.group(2) or ''}{m.group(3).lower()}{m.group(4)}{m.group(5)}")
        elif re.search(r"\d", w) and _PACK.match(w) and re.search(r"[KG]", w):
            out.append(w.lower())                                   # pack sizes: 1kg*20, 40x400g
        elif re.search(r"\d", w) and _CODE.match(w) and "%" not in w:
            out.append(w)                                           # FT15, QP10, (8806L) — codes stay
        elif "/" in w and re.search(r"\d", w) and "%" not in w:
            out.append(w)                                           # FT19/FT29/FT39
        elif (prev == "-" or w.startswith("-")) and 2 <= len(re.sub(r"[^A-Z]", "", w)) <= 4:
            out.append(w)                                           # "- PTA", "-POG": customer / market codes
        elif (lambda core: core and len(core) <= 3 and not re.search(r"[AEIOU]", core))(re.sub(r"[^A-Z]", "", w)):
            out.append(w)                                           # SB, BBQ … no vowel = an abbreviation
        else:
            out.append(_cap(w))
    return " ".join(out)


def _cap(w):
    """Cat26% · Chicken&Rice · Puppy-Chicken · K-Kat · (Seafood · Tony's"""
    return re.sub(r"(^|[\s&\-/(+])([a-z])", lambda x: x.group(1) + x.group(2).upper(), w.lower())


def _nice_names(c):
    """b567: product names typed ALL IN CAPITALS (old Access list / Excel) are shown like the others —
    "CAT30% ALLEY OCEAN FLAVOUR (8 KG)" -> "Cat30% Alley Ocean Flavour (8 kg)". Only the case changes.
    FG products and the app's own slips / receive / issue rows; Access history and Master Data stay as they are."""
    n = 0
    for tbl, col, where in (("fg_products", "name", "1=1"), ("fg_packing", "product_name", "src IN ('slip','split','qr')"),
                            ("fg_receive", "product_name", "src='app'"), ("fg_release", "product_name", "src='app'")):
        for r in c.execute(f"SELECT id,{col} v FROM {tbl} WHERE {where} AND {col}=UPPER({col}) AND {col} GLOB '*[A-Z]*'").fetchall():
            v = nice_name(r["v"])
            if v != r["v"]:
                c.execute(f"UPDATE {tbl} SET {col}=? WHERE id=?", (v, r["id"]))
                n += 1
    return n


def _master_name(c, fac, code):
    """b572: the product name for an FG code from Master Data (product_master), Active rows first — '' if none."""
    if not code:
        return ""
    try:
        m = c.execute("""SELECT product_name FROM product_master WHERE factory_id=? AND TRIM(fg_code)=? AND TRIM(COALESCE(product_name,''))<>''
                         ORDER BY CASE status WHEN 'Active' THEN 0 ELSE 1 END, id LIMIT 1""", (fac, code.strip())).fetchone()
    except Exception:
        return ""
    return nice_name(m["product_name"]) if m else ""


def _fill_names(c, fac=None):
    """b572: slips (and the receive / issue rows made from them) saved with an EMPTY product name get it from
    FG › Products, else Master Data, by product code. Only empty names are touched — safe at every start-up and
    after a product's name is saved."""
    known = {}

    def name_for(f, code):
        k = (f, (code or "").strip())
        if k not in known:
            r = c.execute("SELECT name FROM fg_products WHERE factory_id=? AND code=? AND TRIM(COALESCE(name,''))<>''", k).fetchone()
            known[k] = nice_name(r["name"]) if r else _master_name(c, f, k[1])
        return known[k]
    n = 0
    for tbl, codecol, where in (("fg_packing", "product_code", "src IN ('slip','split','qr')"),
                                ("fg_receive", "product_id", "src='app'"), ("fg_release", "product_id", "src='app'")):
        try:
            rows = c.execute(f"""SELECT id, factory_id, {codecol} code FROM {tbl} WHERE {where} AND TRIM(COALESCE(product_name,''))=''
                                 AND COALESCE({codecol},'')<>''""" + (" AND factory_id=?" if fac else ""), (fac,) if fac else ()).fetchall()
        except Exception:
            continue
        for r in rows:
            v = name_for(r["factory_id"], r["code"])
            if v:
                c.execute(f"UPDATE {tbl} SET product_name=? WHERE id=?", (v, r["id"]))
                n += 1
    return n


def _fill_pkg(c):
    """b569: slips made before b567 have no PKG code — copy it from Master Data (product_master.pkg_code,
    codes separated by ",") by FG code, Active rows first. Only slips with an EMPTY pkg_code are touched,
    so it is safe at every start-up and a code typed on a slip is never replaced."""
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='product_master'").fetchone():
        return 0
    pm = {}
    for r in c.execute("""SELECT factory_id, fg_code, pkg_code FROM product_master WHERE COALESCE(fg_code,'')<>'' AND COALESCE(pkg_code,'')<>''
                          ORDER BY CASE status WHEN 'Active' THEN 0 ELSE 1 END, id"""):
        k = (r["factory_id"], str(r["fg_code"]).strip())
        a = pm.setdefault(k, [])
        for x in str(r["pkg_code"]).replace(";", ",").split(","):
            x = x.strip()
            if x.strip("-–— ") and x not in a:
                a.append(x)
    n = 0
    for r in c.execute("""SELECT id, factory_id, product_code FROM fg_packing WHERE COALESCE(pkg_code,'')=''
                          AND src IN ('slip','split','qr')""").fetchall():
        a = pm.get((r["factory_id"], (r["product_code"] or "").strip()))
        if a:
            c.execute("UPDATE fg_packing SET pkg_code=? WHERE id=?", (", ".join(a[:10]), r["id"]))
            n += 1
    return n


def _num(v, default=0.0):
    try:
        return float(str(v).replace(",", "").strip() or default)
    except (TypeError, ValueError):
        return default


def _today():
    return datetime.date.today().isoformat()


# ---------------------------------------------------------------- QR + dates
# b521 — a USB scanner TYPES the QR like a keyboard. Two settings on the PC or the scanner
# can garble it, and we cannot visit every scanner of every brand to fix them, so the text
# is repaired here, whatever screen it came from:
#   · letters case-flipped ("Caps Lock" mode in the scanner, or Caps Lock on the PC):
#       {"iD":28609,"pRODUCT_CODE":...,"lOT_nO":"261102002-pc"}  -> {"Id":...,"Lot_No":"261102002-PC"}
#   · Thai keyboard layout on: ฐ.ณก.ซๅ/…  -> {"Id":1…   (see untai below)
_QR_KEYS = ("Id", "Product_code", "Product_Name", "Lot_No", "Pallet", "Station", "Operator", "weight", "MFG", "EXP")
_FLIP_RE = re.compile('"(?:' + "|".join(re.escape(k.swapcase()) for k in _QR_KEYS if k.swapcase() != k) + ')"\\s*:')


def fix_scan(text):
    t = (text or "").strip()
    if _THAI_RE.search(t) and not re.search(r'"Id"\s*:', t, re.I):
        u = untai(t)
        if u.lstrip().startswith("{"):
            t = u
    # the real keys always start with a capital (or are "weight"): seeing them flipped means
    # EVERY letter was flipped — values included — so the whole text is flipped back
    if _FLIP_RE.search(t) and not re.search(r'"(?:Id|Lot_No|Product_code)"\s*:', t):
        t = t.swapcase()
    return t


# b531: SHORT slip code in the QR — lot 9 digits + slip no. 3 digits + 1 random letter
# (13 characters, e.g. 261102001010K), stored in fg_packing.scode. A tiny QR scans much faster
# than the long JSON; the JSON stays in raw_qr as the reference, and old printed slips with the
# JSON QR still scan.
_SC_RE = re.compile(r"^\d{12}[A-Z]{1,2}$")
_SC_ABC = "ACDEFHJKLMNPRTUVWXY"


def _sc_base(lot, sn):
    d = re.sub(r"\D", "", lot or "")[:9].rjust(9, "0")
    try:
        n = int(float(sn or 0)) % 1000
    except (TypeError, ValueError):
        n = 0
    return f"{d}{n:03d}"


def _new_code(used, lot, sn):
    """used = set of codes already given (checked in memory — fast even for 100,000 slips)."""
    import secrets
    base = _sc_base(lot, sn)
    free = [x for x in _SC_ABC if base + x not in used]
    v = base + secrets.choice(free) if free else None
    while v is None or v in used:    # 19 runs of the same lot + slip no.: 2 letters (14 chars)
        v = base + secrets.choice(_SC_ABC) + secrets.choice(_SC_ABC)
    used.add(v)
    return v


def _assign_codes(c, ids=None):
    """Give a code to every slip that has none (or to these ids, again — after an edit)."""
    if ids:
        for i in ids:
            c.execute("UPDATE fg_packing SET scode='' WHERE id=?", (i,))
    todo = c.execute("SELECT id,lot_no,pallet_no,slip_no FROM fg_packing WHERE scode='' OR scode IS NULL ORDER BY id").fetchall()
    if not todo:
        return
    used = {r[0] for r in c.execute("SELECT scode FROM fg_packing WHERE scode<>''")}
    c.executemany("UPDATE fg_packing SET scode=? WHERE id=?",
                  [(_new_code(used, r["lot_no"], r["slip_no"] or r["pallet_no"]), r["id"]) for r in todo])


def short_id(text):
    """The scanned text as a slip code (Thai keyboard / Caps Lock put right) or None."""
    t = (text or "").strip()
    for v in (t, untai(t) if _THAI_RE.search(t) else t):
        v = re.sub(r"\s+", "", v).upper()
        if _SC_RE.match(v):
            return v
    return None


def looks_short(text):
    t = re.sub(r"\s+", "", untai(text or "") if _THAI_RE.search(text or "") else (text or "")).upper()
    return bool(re.match(r"^\d{6,14}[A-Z]{0,2}$", t)) and not re.match(r"^\d{12,13}$", t)


def qr_text(c, fac, text):
    """A short code is swapped for that slip's full JSON (raw_qr) so every place that reads
    slips (receive, issue, checker) works the same with either kind of QR."""
    i = short_id(text)
    if i is None:
        return text
    r = c.execute("SELECT raw_qr FROM fg_packing WHERE scode=? AND factory_id=?", (i, fac)).fetchone()
    return (r["raw_qr"] if r and r["raw_qr"] else text)


def parse_qr(text):
    """Pallet-slip QR (JSON) -> dict; anything else -> None.
    {"Product_code","Product_Name","Lot_No","No"(bags),"weight","Station","Pallet","Operator"}"""
    t = fix_scan(text)
    if not t.startswith("{"):
        return None
    try:
        d = json.loads(t)
    except Exception:
        return None
    if not isinstance(d, dict):
        return None
    k = {str(a).strip().lower(): (str(b).strip() if b is not None else "") for a, b in d.items()}
    lot, pal = k.get("lot_no", ""), k.get("pallet", "")
    if not lot or not pal:
        return None
    prod = k.get("product_code", "")
    run = int(_num(k.get("run", "") or 1)) or 1
    return {"pkey": pkey_of(prod, lot, pal, run), "lot_no": lot, "pallet_no": pal, "id": k.get("id", ""),
            "product_code": k.get("product_code", ""), "product_name": k.get("product_name", ""),
            "weight": k.get("weight", ""), "qty": _num(re.sub(r"[^\d.]", "", k.get("no", "")) or 0),
            "station": k.get("station", ""), "operator": k.get("operator", ""), "raw_qr": t}


def pkey_of(product, lot, pallet, run=1):
    """A pallet = product + lot + slip number (one lot can carry several products, and the
    slip number restarts per lot + product — same rule as the old packing app).
    b524: a lot packed again as a NEW run restarts at #1, so run 2+ adds "|R2" to stay unique."""
    k = f"{(product or '').strip()}|{(lot or '').strip()}|{str(pallet).strip()}"
    return k + (f"|R{int(run)}" if run and int(run) > 1 else "")


EAN_RE = re.compile(r"^\d{12,13}$")


def mfg_from_lot(lot):
    m = re.match(r"^\s*(\d{2})(\d{2})(\d{2})", lot or "")
    if not m:
        return ""
    try:
        return datetime.date(2000 + int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return ""


def _add_months(d, months):
    y, m = d.year + (d.month - 1 + months) // 12, (d.month - 1 + months) % 12 + 1
    for day in (d.day, 30, 29, 28):
        try:
            return datetime.date(y, m, day)
        except ValueError:
            pass
    return d


def exp_for(mfg, shelf_days):
    if not mfg or not shelf_days:
        return ""
    try:
        return (datetime.date.fromisoformat(mfg) + datetime.timedelta(days=int(shelf_days))).isoformat()
    except ValueError:
        return ""


def _product(c, fac, code):
    r = c.execute("SELECT * FROM fg_products WHERE factory_id=? AND code=?", (fac, code)).fetchone()
    return dict(r) if r else None


def group_of(owner):
    o = (owner or "").strip().lower()
    if o.startswith("brand"):
        return "Brand"
    if o.startswith("oem"):
        return "B2B"
    return "BB" if o in ("bb", "bulk") else ""


# ---------------------------------------------------------------- packing source
def packing_lookup(c, fac, slip, who):
    """The packing record for a scanned slip. TODAY: fg_packing, created from the QR the
    first time it is seen. LATER: read the real packing DB here."""
    r = c.execute("SELECT * FROM fg_packing WHERE factory_id=? AND pkey=?", (fac, slip["pkey"])).fetchone()
    if r:
        return dict(r)
    p = _product(c, fac, slip["product_code"]) or {}
    wt = _num(p.get("weight")) or _num(re.sub(r"[^\d.]", "", slip.get("weight") or ""))
    mfg = mfg_from_lot(slip["lot_no"])
    pid = c.insert_id("""INSERT INTO fg_packing(factory_id,pkey,lot_no,pallet_no,product_code,product_name,
        packaging,qty,unit,weight_unit,mfg,exp,station,operator,raw_qr,packed_at,src,status,status_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'qr','packed',?)""",
        (fac, slip["pkey"], slip["lot_no"], slip["pallet_no"], slip["product_code"],
         slip["product_name"] or p.get("name", ""), p.get("packaging", ""), slip["qty"], "กระสอบ", wt,
         mfg, exp_for(mfg, p.get("shelf_life_days")), slip["station"], slip["operator"],
         slip["raw_qr"], now(), now()))
    _log(c, fac, "packing", pid, "created_from_qr", "", who)
    return dict(c.execute("SELECT * FROM fg_packing WHERE id=?", (pid,)).fetchone())


def packing_mark(c, fac, pid, status, who, note=""):
    """Write the FG decision back to the packing record ('moved_to_fg' / 'rejected_by_fg' /
    'packed'). LATER: also update the real packing DB here."""
    c.execute("UPDATE fg_packing SET status=?,status_at=?,status_by=?,note=? WHERE id=? AND factory_id=?",
              (status, now(), who, (note or "")[:500], pid, fac))
    _log(c, fac, "packing", pid, status, note, who)


# ---------------------------------------------------------------- checklists
def recv_items(pk):
    # b564: "Total weight" and "Packed by" (machine / line / staff) removed from the receiver's checklist
    me = (_fmt_d(pk.get("mfg")) or "-") + " → " + (_fmt_d(pk.get("exp")) or "-")
    return [
        {"id": "type", "th": "ประเภท", "en": "Type", "value": "FG"},
        {"id": "pallet", "th": "เลขพาเลท", "en": "Pallet No.", "value": pk["pallet_no"]},
        {"id": "product", "th": "เบอร์อาหาร", "en": "Product", "value": f'{pk["product_code"]} · {pk["product_name"]}'},
        {"id": "lot", "th": "ล็อต", "en": "Lot No.", "value": pk["lot_no"]},
        {"id": "pack", "th": "บรรจุภัณฑ์", "en": "Packaging", "value": pk.get("packaging") or "-"},
        {"id": "qty", "th": "จำนวน/พาเลท", "en": "Qty / pallet", "value": f'{_n(pk["qty"])} {pk.get("unit") or ""}'},
        {"id": "wt", "th": "น้ำหนัก/หน่วย", "en": "Weight / unit", "value": f'{_n(pk["weight_unit"])} kg'},
        {"id": "mfgexp", "th": "วันผลิต/หมดอายุ บนถุง", "en": "MFG / EXP on bag", "value": me},
        {"id": "loc", "th": "แหล่งจัดเก็บ", "en": "Store to", "value": "คลังสินค้า (Warehouse)"},
    ]


def issue_items(s, b):
    return [
        {"id": "product", "th": "เบอร์อาหาร", "en": "Product", "value": f'{s["product_id"]} · {s["product_name"]}'},
        {"id": "lot", "th": "ล็อต", "en": "Lot No.", "value": s["lot_no"]},
        {"id": "qty", "th": "จำนวนบนพาเลท", "en": "Bags on pallet", "value": f'{_n(b.get("pallet_bags"))} {s.get("unit") or ""}'},
        {"id": "customer", "th": "ลูกค้า", "en": "Customer", "value": b.get("customer_id") or "-"},
        {"id": "type", "th": "ประเภทจ่าย", "en": "Release type", "value": b.get("release_type") or "-"},
        {"id": "plate", "th": "ทะเบียนรถ", "en": "Truck plate", "value": b.get("plate") or "-"},
    ]


def _check(items, checks):
    """checks = {id: {"v": "ok"|"ng", "note": ""}} -> (all_ok, any_ng, ng_missing_note, stored)"""
    out, any_ng, missing = [], False, False
    for it in items:
        ch = (checks or {}).get(it["id"]) or {}
        v = ch.get("v") if ch.get("v") in ("ok", "ng") else ""
        note = (ch.get("note") or "").strip()[:200]
        if v == "ng":
            any_ng = True
            missing = missing or not note
        out.append(dict(it, v=v, note=note))
    all_ok = all(x["v"] == "ok" for x in out)
    return all_ok, any_ng, missing, out


def _n(v):
    f = _num(v)
    return f"{int(f):,}" if f == int(f) else f"{f:,.2f}"


def _fmt_d(s):
    return f"{s[8:10]}/{s[5:7]}/{s[0:4]}" if s and len(s) >= 10 else ""


# ---------------------------------------------------------------- stock maths
BAL_SQL = """
SELECT p, l, SUM(rq) rq, SUM(sq) sq FROM (
  SELECT product_id p, lot_no l, qty rq, 0 sq FROM fg_receive WHERE factory_id=:f AND status='confirmed'
  UNION ALL
  SELECT product_id p, lot_no l, 0 rq, qty sq FROM fg_release WHERE factory_id=:f AND status IN ('confirmed','waiting')
) t {where} GROUP BY p, l"""


_BAL_CACHE = {}   # factory -> (signature, time, rows): the whole-plant balance is re-used until data changes


def _bal_sig(c, fac):
    try:
        return c.execute("SELECT v FROM fg_ver WHERE k='stock'").fetchone()[0]
    except Exception:
        return None   # no counter table -> fall back to the time limit below


def lot_balances(c, fac, product=None, lot=None):
    if not product and not lot:
        sig, now = _bal_sig(c, fac), time.time()
        hit = _BAL_CACHE.get(fac)
        if hit and hit[0] == sig and now - hit[1] < (300 if sig is not None else 20):
            return hit[2]
        rows = _lot_balances(c, fac)
        _BAL_CACHE[fac] = (sig, now, rows)
        return rows
    return _lot_balances(c, fac, product, lot)


def _lot_balances(c, fac, product=None, lot=None):
    # filters go inside both halves of the UNION so SQLite can use the (factory, status, product, lot) indexes
    w, args = "", []
    if product:
        w += " AND product_id=?"
        args.append(product)
    if lot:
        w += " AND lot_no=?"
        args.append(lot)
    sql = f"""SELECT p, l, SUM(rq) rq, SUM(sq) sq FROM (
  SELECT product_id p, lot_no l, qty rq, 0 sq FROM fg_receive WHERE factory_id=? AND status='confirmed'{w}
  UNION ALL
  SELECT product_id p, lot_no l, 0 rq, qty sq FROM fg_release WHERE factory_id=? AND status IN ('confirmed','waiting'){w}
) t GROUP BY p, l"""
    return [dict(r) for r in c.execute(sql, tuple([fac] + args + [fac] + args))]


def pallet_left(c, rid, qty):
    used = c.execute("SELECT COALESCE(SUM(qty),0) s FROM fg_release WHERE receive_id=? AND status IN ('confirmed','waiting')",
                     (rid,)).fetchone()["s"]
    return _num(qty) - _num(used)


# ================================================================ API
@router.get("/me")
async def me(req: Request):
    u, fac, fr = ctx(req, "view")
    with closing(conn()) as c:
        f = c.execute("SELECT code,name FROM factories WHERE id=?", (fac,)).fetchone()
        checkers = [r["name"] for r in c.execute(
            "SELECT name FROM fg_people WHERE factory_id=? AND kind='checker' AND active=1 ORDER BY name", (fac,))]
    rs = roles_of(u)
    return {"id": u["id"], "name": _who(u), "username": u.get("username", ""), "fg_role": fr,
            "fg_roles": rs, "fg_default": fg_default(u), "cmms_role": u.get("role"),
            "slip_form_code": _slip_form_code(), "can": sorted(caps_of(u, rs)), "packsup": is_sup(u), "role_can": {r: sorted(CAN.get(r, set())) for r in FG_ROLES}, "factory_id": fac,
            "factory_code": f["code"] if f else "", "factory_name": f["name"] if f else "",
            "fg_only": fg_only(u), "fg_pages": pages_of(u) if "viewer" in rs else [], "checkers": checkers, "release_types": RELEASE_TYPES, "can_loc": can_loc(u, rs)}


@router.get("/summary")
def summary(req: Request):          # b591: plain def = runs beside other requests, never in front of them
    u, fac, fr = ctx(req, "view")
    d0 = _today()
    with closing(conn()) as c:
        q = lambda sql, *a: c.execute(sql, (fac,) + a).fetchone()[0]
        out = {
            "recv_waiting": q("SELECT COUNT(*) FROM fg_receive WHERE factory_id=? AND status='waiting'"),
            "issue_waiting": q("SELECT COUNT(*) FROM fg_release WHERE factory_id=? AND status='waiting'"),
            "recv_today": q("SELECT COUNT(*) FROM fg_receive WHERE factory_id=? AND src='app' AND status IN ('waiting','confirmed') AND recv_at>=?", d0),
            "issue_today": q("SELECT COUNT(*) FROM fg_release WHERE factory_id=? AND src='app' AND status IN ('waiting','confirmed') AND issue_at>=?", d0),
            "rejected_today": q("SELECT COUNT(*) FROM fg_receive WHERE factory_id=? AND status='rejected' AND recv_at>=?", d0),
            "confirmed_today": q("SELECT COUNT(*) FROM fg_receive WHERE factory_id=? AND status='confirmed' AND checked_at>=?", d0)
                               + q("SELECT COUNT(*) FROM fg_release WHERE factory_id=? AND status='confirmed' AND checked_at>=?", d0),
        }
        mine = []
        rs = roles_of(u)
        if {"receiver", "admin"} & set(rs):
            mine += [dict(r, kind="recv") for r in c.execute(
                """SELECT id,lot_no,pallet_no,product_name,qty,status,recv_at at FROM fg_receive
                   WHERE factory_id=? AND src='app' AND recv_by=? AND recv_at>=? ORDER BY id DESC LIMIT 30""",
                (fac, _who(u), d0))]
        if {"issuer", "admin"} & set(rs):
            mine += [dict(r, kind="issue") for r in c.execute(
                """SELECT id,lot_no,'' pallet_no,product_name,qty,status,issue_at at,customer_id FROM fg_release
                   WHERE factory_id=? AND src='app' AND issue_by=? AND issue_at>=? ORDER BY id DESC LIMIT 30""",
                (fac, _who(u), d0))]
        mine.sort(key=lambda r: r["at"] or "", reverse=True)
        out["access_rows"] = q("SELECT COUNT(*) FROM fg_receive WHERE factory_id=? AND src='access'") + \
            q("SELECT COUNT(*) FROM fg_release WHERE factory_id=? AND src='access'")
        bal = lot_balances(c, fac)
        out["stock_lots"] = sum(1 for b in bal if (b["rq"] or 0) - (b["sq"] or 0) > 0)
        out["mine"] = mine[:30]
    return out


# ---------------------------------------------------------------- receive (phone)
@router.post("/scan/receive")
async def scan_receive(req: Request):
    u, fac, _ = ctx(req, "receive")
    b = await req.json()
    text = (b.get("text") or "").strip()
    with closing(conn()) as c:
        text = qr_text(c, fac, text)
        slip = parse_qr(text)
        if slip:
            pk = packing_lookup(c, fac, slip, _who(u))
            c.commit()
        elif EAN_RE.match(text):
            # an old EAN-13 slip from the VB packing app (imported from PalletSlip)
            r = c.execute("SELECT * FROM fg_packing WHERE factory_id=? AND legacy_code=?", (fac, text[:12])).fetchone()
            if not r:
                raise HTTPException(404, {"msg": "ไม่พบบาร์โค้ดนี้ในข้อมูลแพคกิ้งเดิม (old barcode not found)"})
            pk = dict(r)
        else:
            raise HTTPException(400, {"msg": "ไม่ใช่ QR ใบพาเลท (not a pallet-slip QR)"})
        done = _already_received(c, fac, pk)
        if done:
            return {"packing": pk, "already": done}
        if pk.get("status") == "cancelled":
            raise HTTPException(409, {"msg": "ใบพาเลทนี้ถูกยกเลิก (this slip was cancelled)"})
        if pk.get("pc_status") == "pending":
            raise HTTPException(409, {"msg": "ใบพาเลทยังไม่ผ่าน Checker แพคกิ้ง (waiting for the packing checker)"})
        if pk.get("pc_status") == "rejected":
            raise HTTPException(409, {"msg": "Checker แพคกิ้งไม่อนุมัติ (rejected by the packing checker): " + (pk.get("pc_note") or "")})
        if pk["status"] == "moved_to_fg":
            r = c.execute("SELECT status,recv_by,recv_at FROM fg_receive WHERE factory_id=? AND packing_id=? "
                          "AND status IN ('waiting','confirmed') ORDER BY id DESC", (fac, pk["id"])).fetchone()
            raise HTTPException(409, {"msg": "พาเลทนี้รับเข้า FG แล้ว (already moved to FG)"
                                             + (f" — {r['recv_by']} {r['recv_at'][:16]}" if r else "")})
        prev = None
        if pk["status"] == "rejected_by_fg":
            prev = pk["note"]
    return {"packing": pk, "items": recv_items(pk), "previous_reject": prev}


def _already_received(c, fac, pk):
    """b483: a pallet that is already in FG — received on a phone (waiting / confirmed), or a lot that
    the old Access system already received (the imported history counts as approved). Read-only view."""
    r = c.execute("""SELECT * FROM fg_receive WHERE factory_id=? AND src='app' AND status IN ('waiting','confirmed')
                     AND (packing_id=? OR (pkey<>'' AND pkey=?)) ORDER BY id DESC""",
                  (fac, pk.get("id") or -1, pk.get("pkey") or "")).fetchone()
    if r:
        d = _recv_row(r, _prods(c, fac))
        d["log"] = [dict(x) for x in c.execute(
            "SELECT action,note,user_name,created_at FROM fg_log WHERE factory_id=? AND kind='receive' AND ref_id=? ORDER BY id",
            (fac, d["id"]))]
        return {"src": "app", "rows": [d]}
    sel = "SELECT id,receive_date,receive_time,qty,unit,total_kg,receive_man,get_type,location,checker,status,pallet_no FROM fg_receive"
    rows = [dict(x) for x in c.execute(sel + " WHERE factory_id=? AND src='access' AND packing_id=? AND packing_id>0", (fac, pk.get("id") or -1))]
    if rows:
        return {"src": "access", "rows": rows, "pallet": True}
    rows = [dict(x) for x in c.execute(
        sel + """ WHERE factory_id=? AND src='access' AND status='confirmed' AND product_id=? AND lot_no=?
           ORDER BY receive_date DESC, id DESC LIMIT 30""", (fac, pk.get("product_code") or "", pk.get("lot_no") or ""))]
    if rows:
        return {"src": "access", "rows": rows}
    return None


@router.post("/receive")
async def receive(req: Request):
    u, fac, _ = ctx(req, "receive")
    b = await req.json()
    decision = b.get("decision")
    if decision not in ("approve", "reject"):
        raise HTTPException(400, {"msg": "bad decision"})
    who = _who(u)
    with closing(conn()) as c:
        pk = c.execute("SELECT * FROM fg_packing WHERE id=? AND factory_id=?", (b.get("packing_id"), fac)).fetchone()
        if not pk:
            raise HTTPException(404, {"msg": "ไม่พบข้อมูลแพคกิ้ง (packing record not found)"})
        pk = dict(pk)
        if pk["status"] == "moved_to_fg" or _already_received(c, fac, pk):
            raise HTTPException(409, {"msg": "พาเลทนี้รับเข้า FG แล้ว (already moved to FG)"})
        if pk.get("pc_status") in ("pending", "rejected") or pk["status"] == "cancelled":
            raise HTTPException(409, {"msg": "ใบพาเลทนี้ยังรับเข้าไม่ได้ (slip not approved by packing)"})
        all_ok, any_ng, missing, stored = _check(recv_items(pk), b.get("checks"))
        if decision == "approve" and not all_ok:
            raise HTTPException(400, {"msg": "ต้อง OK ทุกข้อจึงอนุมัติได้ (every item must be OK to approve)"})
        if decision == "reject" and (not any_ng or missing):
            raise HTTPException(400, {"msg": "ไม่อนุมัติ: ต้องมีข้อ NG พร้อมเหตุผล (reject needs an NG item with a comment)"})
        note = (b.get("note") or "").strip()[:300]
        tot = _num(pk["qty"]) * _num(pk["weight_unit"])
        net = ""
        if pk.get("mfg") or pk.get("exp"):
            net = f"MFG {_fmt_d(pk.get('mfg'))}\nEXP {_fmt_d(pk.get('exp'))}"
        rid = c.insert_id("""INSERT INTO fg_receive(factory_id,src,pkey,lot_no,pallet_no,product_id,product_name,
            packaging,qty,unit,weight_unit,total_kg,mfg,exp,net_weight,receive_date,receive_time,receive_man,
            receive_type,get_type,location,memo,packing_id,checklist,recv_by,recv_at,status,note,log)
            VALUES(?,'app',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'FG',?,?,?,?,?,?,?,?,?,?)""",
            (fac, pk["pkey"], pk["lot_no"], pk["pallet_no"], pk["product_code"], pk["product_name"],
             pk.get("packaging", ""), pk["qty"], pk.get("unit") or "กระสอบ", pk["weight_unit"], tot,
             pk.get("mfg", ""), pk.get("exp", ""), net, _today(), now()[11:16],
             " · ".join(x for x in (pk.get("station"), pk.get("operator")) if x),
             GET_TYPES[0], "คลังสินค้า", note, pk["id"], json.dumps(stored, ensure_ascii=False),
             who, now(), "waiting" if decision == "approve" else "rejected", note, now()))
        if decision == "approve":
            packing_mark(c, fac, pk["id"], "moved_to_fg", who)
            _log(c, fac, "receive", rid, "approved_on_phone", note, who)
        else:
            why = "; ".join(f'{x["en"]}: {x["note"]}' for x in stored if x["v"] == "ng")
            packing_mark(c, fac, pk["id"], "rejected_by_fg", who, (why + ("; " + note if note else ""))[:500])
            c.execute("UPDATE fg_packing SET fg_reject_at=?, fixed_at='' WHERE id=?", (now(), pk["id"]))
            _log(c, fac, "receive", rid, "rejected_on_phone", why, who)
        c.commit()
    return {"ok": True, "id": rid, "status": "waiting" if decision == "approve" else "rejected"}


# ---------------------------------------------------------------- issue (phone)
def _stock_hit(c, fac, rec):
    """Stock line for one pallet/lot + FEFO hint (an older lot of the same product)."""
    bal = lot_balances(c, fac, product=rec["product_id"])
    lots = sorted(((b["l"], (b["rq"] or 0) - (b["sq"] or 0)) for b in bal if (b["rq"] or 0) - (b["sq"] or 0) > 0),
                  key=lambda x: mfg_from_lot(x[0]) or x[0])
    this_mfg = mfg_from_lot(rec["lot_no"]) or rec["lot_no"]
    older = [l for l, q in lots if (mfg_from_lot(l) or l) < this_mfg]
    lot_left = next((q for l, q in lots if l == rec["lot_no"]), 0)
    return lot_left, older[:3]


def _split_live_child(c, fac, pid):
    """b564: the newest split slip made from this slip that is not cancelled (or None)."""
    return c.execute("""SELECT * FROM fg_packing WHERE factory_id=? AND parent_id=? AND src='split' AND status<>'cancelled'
                        ORDER BY id DESC LIMIT 1""", (fac, pid)).fetchone()


def _split_root(c, fac, pk):
    """b564: the first slip of a pallet (a split slip points back to it through root_id)."""
    rid = (pk.get("root_id") or 0) if pk else 0
    if rid:
        r = c.execute("SELECT * FROM fg_packing WHERE id=? AND factory_id=?", (rid, fac)).fetchone()
        if r:
            return dict(r)
    return pk


def _split_make(c, fac, sp, left, wt, iid, who):
    """b564: part of a pallet was issued -> a new slip for the bags left on it. Same product / lot /
    MFG / EXP; pallet no. = first slip's no. + "-1", "-2" …; QR is new. The stock stays on the first
    slip's receive row, so the stock card and lot balance do not change."""
    root = _split_root(c, fac, sp)
    k = c.execute("SELECT COUNT(*) FROM fg_packing WHERE factory_id=? AND root_id=?", (fac, root["id"])).fetchone()[0] + 1
    pal = f'{root["pallet_no"]}-{k}'
    while c.execute("SELECT 1 FROM fg_packing WHERE factory_id=? AND pkey=?",
                    (fac, pkey_of(sp["product_code"], sp["lot_no"], pal, sp.get("lot_run") or 1))).fetchone():
        k += 1
        pal = f'{root["pallet_no"]}-{k}'
    t = now()
    cols = ("lot_no", "product_code", "product_name", "packaging", "unit", "weight_unit", "mfg", "exp", "station",
            "operator", "slip_no", "doc_no", "pack_machine", "pd_line", "pack_type", "bag_weight", "staff_name",
            "pc_status", "pc_by", "lot_run", "exp_sfx", "exp_fmt", "legacy_code")
    vals = {k2: sp.get(k2) for k2 in cols}
    vals["legacy_code"] = ""
    vals.update({"factory_id": fac, "pkey": pkey_of(sp["product_code"], sp["lot_no"], pal, sp.get("lot_run") or 1),
                 "pallet_no": pal, "qty": left, "total_weight": left * wt, "packed_at": t, "src": "split",
                 "status": "moved_to_fg", "status_at": t, "status_by": who, "pc_at": "", "created_by": who,
                 "note": f'แบ่งจากพาเลท #{sp["pallet_no"]} (split from #{sp["pallet_no"]}) · release #{iid}',
                 "parent_id": sp["id"], "root_id": root["id"], "split_rel": iid, "raw_qr": ""})
    ks = list(vals)
    cid = c.insert_id(f"INSERT INTO fg_packing({','.join(ks)}) VALUES({','.join('?' * len(ks))})", tuple(vals[x] for x in ks))
    ch = dict(c.execute("SELECT * FROM fg_packing WHERE id=?", (cid,)).fetchone())
    c.execute("UPDATE fg_packing SET raw_qr=? WHERE id=?", (slip_qr(ch), cid))
    _assign_codes(c, [cid])
    _log(c, fac, "packing", cid, "split_child",
         f'{_n(left)} bags left from #{sp["pallet_no"]} (release #{iid}) → new slip #{pal}', who)
    _log(c, fac, "packing", sp["id"], "split_child", f'new slip #{pal} for the {_n(left)} bags left (release #{iid})', who)
    return cid, pal


def _flow_id():
    import random
    return int(time.time() * 1000) * 10 + random.randint(0, 9)


@router.post("/scan/issue")
async def scan_issue(req: Request):
    u, fac, _ = ctx(req, "issue")
    b = await req.json()
    text = (b.get("text") or "").strip()
    who = _who(u)
    with closing(conn()) as c:
        text = qr_text(c, fac, text)
        slip = parse_qr(text)
        rec = None
        if not slip and EAN_RE.match(text):
            pk = c.execute("SELECT product_code,lot_no,pallet_no,pkey,qty FROM fg_packing WHERE factory_id=? AND legacy_code=?",
                           (fac, text[:12])).fetchone()
            if pk:
                slip = {"pkey": pk["pkey"], "product_code": pk["product_code"], "lot_no": pk["lot_no"],
                        "pallet_no": pk["pallet_no"], "qty": _num(pk["qty"])}
        spk = None
        if slip:
            # b564: a split slip -> its stock is on the first slip's receive row; an old slip that was
            # split must not be used any more (the new slip is on the pallet)
            spk = c.execute("SELECT * FROM fg_packing WHERE factory_id=? AND pkey=?", (fac, slip["pkey"])).fetchone()
            spk = dict(spk) if spk else None
            if spk:
                if spk["status"] == "cancelled":
                    raise HTTPException(409, {"msg": "ใบพาเลทนี้ถูกยกเลิกแล้ว (this slip was cancelled)"})
                live = _split_live_child(c, fac, spk["id"])
                if live:
                    raise HTTPException(409, {"msg": f'พาเลทนี้ถูกแบ่งแล้ว — สแกนใบพาเลทใหม่ #{live["pallet_no"]} '
                                                     f'(this pallet was split — scan the new slip #{live["pallet_no"]})'})
            rkey = _split_root(c, fac, spk)["pkey"] if spk and spk.get("src") == "split" else slip["pkey"]
            r = c.execute("""SELECT * FROM fg_receive WHERE factory_id=? AND pkey=? AND status='confirmed'
                             ORDER BY id DESC""", (fac, rkey)).fetchone()
            if r:
                rec = dict(r)
                left = pallet_left(c, rec["id"], rec["qty"])
                if left <= 0:
                    raise HTTPException(409, {"msg": "พาเลทนี้จ่ายออกหมดแล้ว (pallet already fully issued)"})
                pallet = {"receive_id": rec["id"], "pallet_left": left, "src": "app",
                          "packing_id": spk["id"] if spk else 0}
                if spk and spk.get("src") == "split":
                    rec["pallet_no"] = spk["pallet_no"]
            else:
                w = c.execute("SELECT status FROM fg_receive WHERE factory_id=? AND pkey=? ORDER BY id DESC",
                              (fac, slip["pkey"])).fetchone()
                if w and w["status"] in ("waiting", "rejected"):
                    raise HTTPException(404, {"msg": {"waiting": "พาเลทนี้ยังรอ Checker ยืนยันรับเข้า (still waiting for the checker)",
                                                      "rejected": "พาเลทนี้ถูกปฏิเสธตอนรับเข้า (rejected at receive)"}[w["status"]]})
                # b483: received in the old Access system (imported history = approved) -> load from the lot balance
                a2 = c.execute("""SELECT product_id,product_name,lot_no,unit,packaging,MAX(weight_unit) weight_unit,MAX(mfg) mfg,MAX(exp) exp,
                                         MAX(location) location,MAX(receive_date) receive_date FROM fg_receive
                                  WHERE factory_id=? AND lot_no=? AND status='confirmed' AND (product_id=? OR ?='')
                                  GROUP BY product_id,product_name,lot_no,unit,packaging""",
                               (fac, slip.get("lot_no") or "", slip.get("product_code") or "", slip.get("product_code") or "")).fetchone()
                if not a2:
                    raise HTTPException(404, {"msg": "ไม่พบพาเลทนี้ในสต็อก (pallet not in stock)"})
                rec = dict(a2)
                rec["pallet_no"] = slip.get("pallet_no", "")
                pallet = {"receive_id": 0, "pallet_left": None, "slip_qty": _num(slip.get("qty")), "src": "access"}
        else:
            # a typed lot number (Access history has no pallet QR)
            if not text:
                raise HTTPException(400, {"msg": "สแกน QR หรือพิมพ์เลขล็อต (scan a QR or type a lot)"})
            r = c.execute("""SELECT product_id,product_name,lot_no,unit,packaging,MAX(weight_unit) weight_unit,MAX(mfg) mfg,MAX(exp) exp,
                                    MAX(location) location,MAX(receive_date) receive_date
                             FROM fg_receive WHERE factory_id=? AND lot_no=? AND status='confirmed'
                             GROUP BY product_id,product_name,lot_no,unit,packaging""", (fac, text)).fetchall()
            if not r:
                raise HTTPException(404, {"msg": "ไม่พบล็อตนี้ในสต็อก (lot not in stock)"})
            rec = dict(r[0])
            pallet = {"receive_id": 0, "pallet_left": None, "src": "lot"}
        lot_left, older = _stock_hit(c, fac, rec)
        if lot_left <= 0:
            raise HTTPException(409, {"msg": "ล็อตนี้ไม่มีคงเหลือ (no balance left for this lot)"})
        if pallet.get("src") == "app" and rec.get("src") == "access" and pallet["pallet_left"] is not None:
            # Access issues were booked per lot, not per pallet -> never offer more than the lot still has
            pallet["pallet_left"] = min(pallet["pallet_left"], lot_left)
            pallet["src"] = "access"
        p = _product(c, fac, rec["product_id"]) or {}
        custs = [dict(x) for x in c.execute("SELECT code,name FROM fg_customers WHERE factory_id=? AND active=1 ORDER BY code", (fac,))]
        if pallet.get("slip_qty"):
            pallet["slip_qty"] = min(pallet["slip_qty"], lot_left)
        avail = pallet["pallet_left"] if pallet["pallet_left"] else (pallet.get("slip_qty") or lot_left)
        flow = _flow_id()
        _log(c, fac, "issue_flow", flow, "scanned",
             f'{rec["product_id"]} · lot {rec["lot_no"]}' + (f' · P{rec.get("pallet_no")}' if rec.get("pallet_no") else "")
             + f' · {_n(avail)} on pallet · lot balance {_n(lot_left)}' + (" · FEFO: older lots " + ", ".join(older) if older else ""), who)
        c.commit()
    wt = _num(rec.get("weight_unit")) or _num(p.get("weight"))
    return {"flow": flow,
            "stock": {"product_id": rec["product_id"], "product_name": rec["product_name"], "lot_no": rec["lot_no"],
                      "unit": rec.get("unit") or "กระสอบ", "packaging": rec.get("packaging") or p.get("packaging", ""),
                      "weight_unit": wt, "pallet_no": rec.get("pallet_no", ""), "pkey": rec.get("pkey", ""),
                      "mfg": rec.get("mfg", ""), "exp": rec.get("exp", ""), "location": rec.get("location", ""),
                      "receive_date": rec.get("receive_date", ""), "lot_left": lot_left, "avail": avail, **pallet},
            "qty_default": avail, "fefo_older": older, "customers": custs,
            "release_types": RELEASE_TYPES}


ISSUE_STEPS = {"correct": "pallet_correct", "not_correct": "pallet_not_correct", "full": "chose_full_pallet",
               "part": "chose_part_pallet", "photo": "photo_taken", "back": "went_back", "cancel": "cancelled",
               "customer": "chose_customer", "same_customer": "same_customer_as_last"}     # b575


@router.post("/issue-step")
async def issue_step(req: Request):
    """b483 audit trail: every tap of the loader between scan and save (kind issue_flow, ref = flow id)."""
    u, fac, _ = ctx(req, "issue")
    b = await req.json()
    step = ISSUE_STEPS.get(b.get("step"))
    flow = int(b.get("flow") or 0)
    if not step or not flow:
        raise HTTPException(400, {"msg": "bad step"})
    with closing(conn()) as c:
        _log(c, fac, "issue_flow", flow, step, (b.get("note") or "").strip()[:300], _who(u))
        c.commit()
    return {"ok": True}


@router.post("/issue")
async def issue(req: Request):
    u, fac, _ = ctx(req, "issue")
    b = await req.json()
    if b.get("decision") not in ("approve", "cancel"):
        raise HTTPException(400, {"msg": "bad decision"})
    if b["decision"] == "cancel":
        return {"ok": True, "status": "cancelled"}
    s = b.get("stock") or {}
    who = _who(u)
    mode = b.get("mode")
    if mode not in ("full", "part"):
        raise HTTPException(400, {"msg": "เลือก ทั้งพาเลท หรือ บางส่วน (choose full pallet or part)"})
    avail = _num(s.get("pallet_left")) if s.get("pallet_left") is not None else (_num(s.get("slip_qty")) or _num(s.get("lot_left")))
    qty = avail if mode == "full" else _num(b.get("qty"))
    if mode == "part" and qty >= avail:
        raise HTTPException(400, {"msg": "บางส่วนต้องน้อยกว่าที่มีบนพาเลท — ถ้าใช้หมดให้เลือกทั้งพาเลท (part must be less than the pallet — choose full)"})
    if mode == "part" and not (b.get("photo") or "").startswith("data:image/"):
        raise HTTPException(400, {"msg": "ต้องถ่ายรูปหรืออัปโหลดรูปเมื่อจ่ายบางส่วน (a photo is required for a part pallet)"})
    if qty <= 0:
        raise HTTPException(400, {"msg": "จำนวนต้องมากกว่า 0 (qty must be more than 0)"})
    if not b.get("customer_id") or b.get("release_type") not in RELEASE_TYPES:
        raise HTTPException(400, {"msg": "เลือกลูกค้าและประเภทจ่าย (choose customer and release type)"})
    with closing(conn()) as c:
        rid = int(s.get("receive_id") or 0)
        if rid:
            rec = c.execute("SELECT * FROM fg_receive WHERE id=? AND factory_id=? AND status='confirmed'", (rid, fac)).fetchone()
            if not rec:
                raise HTTPException(404, {"msg": "pallet not in stock"})
            rec = dict(rec)
            if qty > pallet_left(c, rid, rec["qty"]) + 1e-9:
                raise HTTPException(400, {"msg": "เกินจำนวนคงเหลือในพาเลท (more than left on the pallet)"})
        else:
            rec = dict(product_id=s.get("product_id"), product_name=s.get("product_name"), lot_no=s.get("lot_no"),
                       unit=s.get("unit"), packaging=s.get("packaging"), weight_unit=s.get("weight_unit"), pkey="")
        bal = lot_balances(c, fac, product=rec["product_id"], lot=rec["lot_no"])
        left = sum((x["rq"] or 0) - (x["sq"] or 0) for x in bal)
        if qty > left + 1e-9:
            raise HTTPException(400, {"msg": f"เกินจำนวนคงเหลือของล็อต (more than the lot balance: {_n(left)})"})
        all_ok, _, _, stored = _check(issue_items(rec, b), b.get("checks"))
        if not all_ok:
            raise HTTPException(400, {"msg": "ต้อง OK ทุกข้อ (every item must be OK)"})
        from . import sales2         # b607: own-brand load booked against a Sales2 truck order line
        s2_load, s2_line, s2_left = sales2.check_issue_line(c, fac, b, rec["product_id"])
        p = _product(c, fac, rec["product_id"]) or {}
        wt = _num(rec.get("weight_unit")) or _num(p.get("weight"))
        t = now()
        b["pallet_bags"] = avail
        iid = c.insert_id("""INSERT INTO fg_release(factory_id,src,release_no,lot_no,pkey,receive_id,product_id,
            product_name,packaging,qty,unit,total_kg,release_date,release_time,release_man,customer_id,release_type,
            memo,plate,checklist,issue_by,issue_at,status,note,log)
            VALUES(?,'app',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'waiting',?,?)""",
            (fac, (b.get("release_no") or "").strip()[:60], rec["lot_no"], rec.get("pkey", ""), rid,
             rec["product_id"], rec["product_name"], rec.get("packaging") or p.get("packaging", ""), qty,
             rec.get("unit") or "กระสอบ", qty * wt, _today(), t[11:16], who, b["customer_id"], b["release_type"],
             (b.get("memo") or "").strip()[:200], (b.get("plate") or "").strip()[:30],
             json.dumps(stored, ensure_ascii=False), who, t, (b.get("memo") or "").strip()[:200], t))
        photo = ""
        child = None
        if mode == "part":
            photo = _save_photo(b["photo"], fac, iid)
            # b564: the bags left get a new slip (printed on A4 by the checker PC)
            pid = int(s.get("packing_id") or 0)
            sp = c.execute("SELECT * FROM fg_packing WHERE id=? AND factory_id=?", (pid, fac)).fetchone() if pid and rid else None
            if sp:
                sp = dict(sp)
                if _split_live_child(c, fac, sp["id"]):
                    raise HTTPException(409, {"msg": "พาเลทนี้ถูกแบ่งแล้ว — สแกนใบพาเลทใหม่ (this pallet was split — scan the new slip)"})
                child = _split_make(c, fac, sp, avail - qty, wt, iid, who)
        scan_pid = int(s.get("packing_id") or 0)
        sc = c.execute("SELECT scode FROM fg_packing WHERE id=? AND factory_id=?", (scan_pid, fac)).fetchone() if scan_pid else None
        c.execute("UPDATE fg_release SET issue_mode=?, pallet_bags=?, photo=?, photo_at=?, photo_saved_at=?, pallet_no=?, slip_code=? WHERE id=?",
                  (mode, avail, photo, (b.get("photo_at") or "")[:19] if photo else "", t if photo else "",
                   str(s.get("pallet_no") or "")[:20], (sc["scode"] if sc else "") or "", iid))
        if s2_line:
            c.execute("UPDATE fg_release SET s2_load_id=?, s2_line_id=? WHERE id=?", (s2_load, s2_line, iid))
            pl = c.execute("SELECT pl_no FROM fg_s2_load WHERE id=?", (s2_load,)).fetchone()
            _log(c, fac, "release", iid, "sales2_line", f"PL {pl['pl_no'] if pl else s2_load} · line {s2_line}"
                 + (f" · OVER the order by {_n(qty - s2_left)}" if qty > s2_left + 1e-9 else ""), who)
        flow = int(b.get("flow") or 0)
        if flow:   # the steps before saving (scan, correct?, full/part, photo) become this release's audit trail
            c.execute("""INSERT INTO fg_log(factory_id,kind,ref_id,action,note,user_name,created_at)
                         SELECT factory_id,'release',?,action,note,user_name,created_at FROM fg_log
                         WHERE factory_id=? AND kind='issue_flow' AND ref_id=? ORDER BY id""", (iid, fac, flow))
        _log(c, fac, "release", iid, "issued_on_phone",
             f"{mode} {_n(qty)} of {_n(avail)} · {b.get('customer_id')} · {b.get('release_type')}"
             + (f" · plate {b.get('plate')}" if b.get("plate") else ""), who)
        c.commit()
    return {"ok": True, "id": iid, "status": "waiting", "qty": qty, "mode": mode,
            "new_slip": {"id": child[0], "pallet_no": child[1], "qty": avail - qty} if child else None}


def _save_photo(data_url, fac, iid):
    """Part-pallet photo (already stamped with date/time on the phone) -> uploads/fg/."""
    import base64
    from .config import UPLOADS
    head, _, b64 = data_url.partition(",")
    ext = "png" if "png" in head else "jpg"
    raw = base64.b64decode(b64 or "")
    if len(raw) > 8 * 1024 * 1024:
        raise HTTPException(400, {"msg": "รูปใหญ่เกินไป (photo too large)"})
    folder = os.path.join(UPLOADS, "fg", datetime.date.today().strftime("%Y-%m"))
    os.makedirs(folder, exist_ok=True)
    name = f"issue-{fac}-{iid}-{datetime.datetime.now().strftime('%H%M%S')}.{ext}"
    with open(os.path.join(folder, name), "wb") as f:
        f.write(raw)
    return "/uploads/fg/" + datetime.date.today().strftime("%Y-%m") + "/" + name


# ---------------------------------------------------------------- my jobs (receiver / issuer)
def _fix_state(r):
    """What happened after FG rejected this pallet: packing fixed it? reprinted? received again?"""
    if r["status"] != "rejected":
        return ""
    ps, fixed, printed = r.get("p_status") or "", r.get("fixed_at") or "", r.get("printed_at") or ""
    if r.get("again"):
        return "received_again"
    if ps == "cancelled":
        return "cancelled"
    if fixed and fixed >= (r["recv_at"] or ""):
        if printed and printed >= fixed:
            return "reprinted_" + (r.get("pc_status") or "pending")
        return "fixed_not_printed"
    return "waiting_packing"


@router.get("/my")
async def my_jobs(req: Request, kind: str = "recv", d1: str = "", d2: str = "", status: str = ""):
    u, fac, fr = ctx(req, "receive" if kind == "recv" else "issue")
    who = _who(u)
    d1 = d1 or (datetime.date.today() - datetime.timedelta(days=6)).isoformat()
    d2 = (d2 or _today()) + " 23:59:59"
    with closing(conn()) as c:
        if kind == "recv":
            rows = [dict(r) for r in c.execute(
                """SELECT r.id,r.lot_no,r.pallet_no,r.product_id,r.product_name,r.qty,r.unit,r.weight_unit,r.total_kg,r.status,r.recv_at,r.note,
                          r.mfg,r.exp,r.receive_man,r.packaging,p.doc_no,p.pack_machine,p.pd_line,p.staff_name,p.pc_by,p.pc_at,p.packed_at,
                          r.checker,r.checked_at,r.packing_id,r.checklist,p.status p_status,p.fixed_at,p.printed_at,p.print_count,
                          p.pc_status,p.note p_note,
                          (SELECT MAX(x.recv_at) FROM fg_receive x WHERE x.packing_id=r.packing_id AND x.id>r.id
                             AND x.status IN ('waiting','confirmed')) again
                   FROM fg_receive r LEFT JOIN fg_packing p ON p.id=r.packing_id
                   WHERE r.factory_id=? AND r.src='app' AND r.recv_by=? AND r.recv_at>=? AND r.recv_at<=?
                   ORDER BY r.recv_at DESC, r.id DESC LIMIT 1000""", (fac, who, d1, d2))]
            for r in rows:
                r["fix"] = _fix_state(r)
                try:
                    r["checklist"] = json.loads(r["checklist"] or "[]")
                except Exception:
                    r["checklist"] = []
        else:
            rows = [dict(r) for r in c.execute(
                """SELECT id,lot_no,product_id,product_name,qty,total_kg,status,issue_at,customer_id,release_type,plate,
                          release_no,issue_mode,pallet_bags,photo,photo_at,checker,checked_at,note,pkey
                   FROM fg_release WHERE factory_id=? AND src='app' AND issue_by=? AND issue_at>=? AND issue_at<=?
                   ORDER BY issue_at DESC, id DESC LIMIT 1000""", (fac, who, d1, d2))]
        if status:
            rows = [r for r in rows if r["status"] == status]
    return {"rows": rows}


# ---------------------------------------------------------------- checker (PC)
def _recv_row(r, prods):
    d = dict(r)
    p = prods.get(d["product_id"]) or {}
    d["group"] = group_of(p.get("owner"))
    d["packaging"] = d.get("packaging") or p.get("packaging", "")
    if not d.get("total_kg"):
        d["total_kg"] = _num(d["qty"]) * _num(p.get("weight"))
    try:
        d["checklist"] = json.loads(d.get("checklist") or "[]")
    except Exception:
        d["checklist"] = []
    return d


def _prods(c, fac):
    return {r["code"]: dict(r) for r in c.execute("SELECT code,owner,packaging,weight,type_id FROM fg_products WHERE factory_id=?", (fac,))}


@router.get("/queue")
async def queue(req: Request, kind: str = "recv"):
    u, fac, _ = ctx(req, "check")
    with closing(conn()) as c:
        prods = _prods(c, fac)
        if kind == "issue":
            rows = c.execute("SELECT * FROM fg_release WHERE factory_id=? AND status='waiting' ORDER BY id DESC", (fac,)).fetchall()
            cust = {r["code"]: r["name"] for r in c.execute("SELECT code,name FROM fg_customers WHERE factory_id=?", (fac,))}
            out = []
            kids = {r["split_rel"]: dict(r) for r in c.execute(
                """SELECT id,split_rel,pallet_no,qty,split_printed_at,split_print_count FROM fg_packing
                   WHERE factory_id=? AND src='split' AND status<>'cancelled' AND split_rel>0""", (fac,))}
            for r in rows:
                d = _recv_row(r, prods)
                d["customer_name"] = cust.get(d["customer_id"], "")
                d["new_slip"] = kids.get(d["id"])     # b564: part issue -> new slip for the bags left
                d["pallet_no"] = d.get("pallet_no") or ((d.get("pkey") or "||").split("|")[2] if (d.get("pkey") or "").count("|") >= 2 else "")
                out.append(d)
        else:
            out = [_recv_row(r, prods) for r in c.execute(
                "SELECT * FROM fg_receive WHERE factory_id=? AND status='waiting' ORDER BY id DESC", (fac,))]
    return {"rows": out}


@router.post("/receive-location")
async def receive_location(req: Request):
    """b564: Checker queue — set the warehouse storage location on many received pallets at once
    (the rows the checker filtered). Only rows still waiting in the queue; every change is logged."""
    u, fac, _ = ctx(req, "view")
    if not can_loc(u):
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์แก้ไขแหล่งจัดเก็บ (no permission to edit the location)"})
    b = await req.json()
    loc = (b.get("location") or "").strip()[:60]
    ids = [int(x) for x in (b.get("ids") or []) if str(x).isdigit()][:3000]
    if not loc:
        raise HTTPException(400, {"msg": "ใส่แหล่งจัดเก็บ (enter a location)"})
    if not ids:
        raise HTTPException(400, {"msg": "ไม่มีรายการ (no rows)"})
    who = _who(u)
    n = 0
    with closing(conn()) as c:
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            rows = c.execute(f"SELECT id, location FROM fg_receive WHERE factory_id=? AND status='waiting' AND id IN ({','.join('?' * len(part))})",
                             (fac, *part)).fetchall()
            for r in rows:
                if (r["location"] or "") == loc:
                    continue
                c.execute("UPDATE fg_receive SET location=? WHERE id=?", (loc, r["id"]))
                _log(c, fac, "receive", r["id"], "location_set", f'{r["location"] or "-"} → {loc}', who)
                n += 1
        c.commit()
    return {"ok": True, "updated": n, "location": loc}


def _rel_codes(c, fac, rows):
    """b566: old QR (the slip scanned) and new QR (the slip made for the bags left) on each release row,
    so a pallet can be traced from either code."""
    ids = [r["id"] for r in rows if r.get("src") == "app"]
    kids = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for k in c.execute(f"""SELECT k.id,k.split_rel,k.pallet_no,k.qty,k.status,k.scode,k.split_printed_at,k.split_print_count,
                                      p.scode parent_code, p.pallet_no parent_no
                               FROM fg_packing k LEFT JOIN fg_packing p ON p.id=k.parent_id
                               WHERE k.factory_id=? AND k.src='split' AND k.split_rel IN ({','.join('?' * len(part))})""", (fac, *part)):
            kids[k["split_rel"]] = dict(k)
    for r in rows:
        k = kids.get(r["id"])
        r["new_slip"] = k
        r["old_code"] = r.get("slip_code") or (k["parent_code"] if k else "")
        r["new_code"] = k["scode"] if k else ""
    return rows


def _code_releases(c, fac, code):
    """b566: every app release of the pallet that carried this QR code (old or new), all dates."""
    i = short_id(code) or (code or "").strip().upper()
    pk = c.execute("SELECT * FROM fg_packing WHERE factory_id=? AND scode=?", (fac, i)).fetchone()
    if not pk:
        return None, []
    root = _split_root(c, fac, dict(pk))
    rec = c.execute("SELECT id FROM fg_receive WHERE factory_id=? AND pkey=? AND status IN ('confirmed','waiting') ORDER BY id DESC",
                    (fac, root["pkey"])).fetchone()
    rows = c.execute("""SELECT * FROM fg_release WHERE factory_id=? AND src='app' AND (receive_id=? OR slip_code=?)
                        ORDER BY issue_at DESC, id DESC""", (fac, rec["id"] if rec else -1, i)).fetchall()
    chain = [dict(x) for x in c.execute("""SELECT id,pallet_no,scode,qty,status,src,parent_id,packed_at FROM fg_packing
                                         WHERE factory_id=? AND (id=? OR root_id=?) ORDER BY id""", (fac, root["id"], root["id"]))]
    return chain, rows


@router.get("/trace")
async def trace(req: Request, code: str = "", lot: str = ""):
    """b566: traceability. code = any pallet-slip QR (old or new, short code or full JSON) -> the pallet:
    every slip it has had (first → in use), packing / packing-check, FG receive (location), every issue
    with old → new QR, and what is still on it. lot = every pallet of that lot with its state."""
    u, fac, _ = ctx_read(req, "trace")
    with closing(conn()) as c:
        if lot.strip() and not code.strip():
            lt = lot.strip()
            pals = []
            for p in c.execute("""SELECT * FROM fg_packing WHERE factory_id=? AND lot_no=? AND src NOT IN ('split','access')
                                  AND status<>'cancelled' ORDER BY product_code, COALESCE(lot_run,1), CAST(pallet_no AS INTEGER), id""", (fac, lt)):
                p = dict(p)
                rec = c.execute("SELECT id,qty,status,location,recv_at FROM fg_receive WHERE factory_id=? AND pkey=? ORDER BY id DESC",
                                (fac, p["pkey"])).fetchone()
                left = pallet_left(c, rec["id"], rec["qty"]) if rec and rec["status"] == "confirmed" else None
                cur = c.execute("""SELECT pallet_no,scode,qty FROM fg_packing WHERE factory_id=? AND root_id=? AND src='split'
                                   AND status<>'cancelled' ORDER BY id DESC LIMIT 1""", (fac, p["id"])).fetchone()
                st = ("issued" if left is not None and left <= 0 else "in_stock" if left is not None
                      else (rec["status"] if rec else ("packing" if p["status"] == "packed" else p["status"])))
                pals.append({"id": p["id"], "product_code": p["product_code"], "product_name": p["product_name"],
                             "pallet_no": p["pallet_no"], "code": p["scode"], "qty": p["qty"], "lot_run": p.get("lot_run") or 1,
                             "packed_at": p["packed_at"], "state": st, "left": left, "location": rec["location"] if rec else "",
                             "received_at": rec["recv_at"] if rec else "",
                             "cur_pallet": cur["pallet_no"] if cur else p["pallet_no"], "cur_code": cur["scode"] if cur else p["scode"]})
            acc = [dict(x) for x in lot_balances(c, fac, lot=lt)]
            return {"mode": "lot", "lot": lt, "pallets": pals, "balance": acc}
        text = qr_text(c, fac, code.strip())
        slip = parse_qr(text)
        pk = None
        if slip:
            pk = c.execute("SELECT * FROM fg_packing WHERE factory_id=? AND pkey=?", (fac, slip["pkey"])).fetchone()
        if not pk:
            i = short_id(code) or code.strip().upper()
            pk = c.execute("SELECT * FROM fg_packing WHERE factory_id=? AND scode=?", (fac, i)).fetchone()
        if not pk:
            raise HTTPException(404, {"msg": "ไม่พบรหัส QR นี้ (QR code not found)"})
        pk = dict(pk)
        root = _split_root(c, fac, pk)
        chain = [dict(x) for x in c.execute("""SELECT id,pallet_no,scode,qty,status,src,parent_id,split_rel,packed_at,
                                                     split_printed_at,split_print_count FROM fg_packing
                                              WHERE factory_id=? AND (id=? OR root_id=?) ORDER BY id""", (fac, root["id"], root["id"]))]
        rec = c.execute("SELECT * FROM fg_receive WHERE factory_id=? AND pkey=? ORDER BY id DESC", (fac, root["pkey"])).fetchone()
        rec = dict(rec) if rec else None
        if rec:
            rec.pop("checklist", None)
            rec.pop("log", None)
        rels = [dict(x) for x in c.execute("""SELECT * FROM fg_release WHERE factory_id=? AND src='app' AND receive_id=?
                                             ORDER BY issue_at, id""", (fac, rec["id"] if rec else -1))]
        for r in rels:
            r.pop("checklist", None)
            r.pop("log", None)
        _rel_codes(c, fac, rels)
        left = pallet_left(c, rec["id"], rec["qty"]) if rec and rec["status"] == "confirmed" else None
        ids = [x["id"] for x in chain]
        events = [dict(x) for x in c.execute(
            f"""SELECT kind,ref_id,action,note,user_name,created_at FROM fg_log WHERE factory_id=? AND kind='packing'
                AND ref_id IN ({','.join('?' * len(ids))}) ORDER BY created_at, id""", (fac, *ids))]
        if rec:
            events += [dict(x) for x in c.execute("""SELECT kind,ref_id,action,note,user_name,created_at FROM fg_log
                                                     WHERE factory_id=? AND kind='receive' AND ref_id=?""", (fac, rec["id"]))]
        for r in rels:
            events += [dict(x) for x in c.execute("""SELECT kind,ref_id,action,note,user_name,created_at FROM fg_log
                                                     WHERE factory_id=? AND kind='release' AND ref_id=? AND action IN
                                                     ('issued_on_phone','confirmed','sentback')""", (fac, r["id"]))]
        events.sort(key=lambda e: (e["created_at"] or "", e["kind"]))
        live = [x for x in chain if x["status"] != "cancelled"]
        state = ("issued" if left is not None and left <= 0 else "in_stock" if left is not None
                 else (rec["status"] if rec else ("packing" if root["status"] == "packed" else root["status"])))
        root_out = {k: root.get(k) for k in ("id", "product_code", "product_name", "lot_no", "pallet_no", "scode", "qty", "unit",
                                             "weight_unit", "mfg", "exp", "pack_machine", "pd_line", "staff_name", "packed_at",
                                             "pc_status", "pc_by", "pc_at", "lot_run", "status")}
        return {"mode": "code", "code": code.strip(), "scanned": {"id": pk["id"], "pallet_no": pk["pallet_no"], "code": pk["scode"],
                                                                  "status": pk["status"], "src": pk["src"]},
                "root": root_out, "chain": chain, "current": live[-1] if live else None, "receive": rec,
                "releases": rels, "left": left, "state": state, "events": events}


@router.get("/issue-report")
async def issue_report(req: Request, d1: str = "", d2: str = "", code: str = ""):
    """b565: FG Issuer report — every issue saved on the phones (src='app') between d1 and d2 (issue
    date), with customer, full / part, photo, checker status and the new slip made for a part pallet."""
    u, fac, _ = ctx_read(req, "pkdash", "isrep")
    d2 = (d2 or _today())[:10]
    d1 = (d1 or d2)[:10]
    with closing(conn()) as c:
        prods = _prods(c, fac)
        cust = {r["code"]: r["name"] for r in c.execute("SELECT code,name FROM fg_customers WHERE factory_id=?", (fac,))}
        rows, chain = [], None
        if code.strip():
            chain, src_rows = _code_releases(c, fac, code)
        else:
            src_rows = c.execute("""SELECT * FROM fg_release WHERE factory_id=? AND src='app' AND issue_at>=? AND issue_at<=?
                                    ORDER BY issue_at DESC, id DESC LIMIT 5000""", (fac, d1, d2 + " 23:59:59")).fetchall()
        for r in src_rows:
            d = _recv_row(r, prods)
            d.pop("checklist", None)
            d.pop("log", None)
            d["customer_name"] = cust.get(d.get("customer_id"), "")
            pk = d.get("pkey") or ""
            d["pallet_no"] = d.get("pallet_no") or (pk.split("|")[2] if pk.count("|") >= 2 else "")
            rows.append(d)
        _rel_codes(c, fac, rows)
    return {"rows": rows, "d1": d1, "d2": d2, "code": code.strip(), "chain": chain}


@router.get("/split-slips")
async def split_slips(req: Request, ids: str = "", rel: str = ""):
    """b564: the new slips made for part pallets (by slip id or by release id) — for printing on A4."""
    u, fac, _ = ctx(req, "view")
    if not ({"check", "issue"} & can_set(roles_of(u))):
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์ (no permission)"})
    col, vals = ("id", ids) if ids else ("split_rel", rel)
    idl = [int(x) for x in (vals or "").split(",") if x.strip().isdigit()][:200]
    if not idl:
        return {"rows": []}
    with closing(conn()) as c:
        rows = []
        for r in c.execute(f"SELECT * FROM fg_packing WHERE factory_id=? AND src='split' AND {col} IN ({','.join('?' * len(idl))})", (fac, *idl)):
            d = _slip_out(r)
            p = c.execute("SELECT pallet_no FROM fg_packing WHERE id=?", (d["parent_id"],)).fetchone()
            rl = c.execute("SELECT qty,customer_id,release_no FROM fg_release WHERE id=?", (d["split_rel"],)).fetchone()
            d["parent_no"] = p["pallet_no"] if p else ""
            d["rel_qty"], d["rel_cust"] = (rl["qty"], rl["customer_id"]) if rl else (0, "")
            rows.append(d)
    return {"rows": rows}


@router.post("/split-printed")
async def split_printed(req: Request):
    u, fac, _ = ctx(req, "check")
    b = await req.json()
    idl = [int(x) for x in (b.get("ids") or []) if str(x).isdigit()][:200]
    with closing(conn()) as c:
        for i in idl:
            c.execute("UPDATE fg_packing SET split_printed_at=?, split_print_count=COALESCE(split_print_count,0)+1 WHERE id=? AND factory_id=? AND src='split'",
                      (now(), i, fac))
            _log(c, fac, "packing", i, "child_printed", "A4", _who(u))
        c.commit()
    return {"ok": True}


@router.post("/confirm")
async def confirm(req: Request):
    u, fac, _ = ctx(req, "check")
    b = await req.json()
    kind, ids = b.get("kind"), [int(x) for x in (b.get("ids") or [])]
    checker = (b.get("checker") or "").strip() or _who(u)
    action = b.get("action") or "confirm"
    if kind not in ("recv", "issue") or not ids or action not in ("confirm", "sendback"):
        raise HTTPException(400, {"msg": "nothing selected"})
    note = (b.get("note") or "").strip()[:300]
    if action == "sendback" and not note:
        raise HTTPException(400, {"msg": "ใส่เหตุผลที่ส่งกลับ (give a reason for sending back)"})
    tbl = "fg_receive" if kind == "recv" else "fg_release"
    done = 0
    with closing(conn()) as c:
        for i in ids:
            r = c.execute(f"SELECT * FROM {tbl} WHERE id=? AND factory_id=? AND status='waiting'", (i, fac)).fetchone()
            if not r:
                continue
            st = "confirmed" if action == "confirm" else "sentback"
            c.execute(f"UPDATE {tbl} SET status=?,checker=?,checked_by=?,checked_at=?,note=CASE WHEN ?<>'' THEN ? ELSE note END WHERE id=?",
                      (st, checker, _who(u), now(), note, note, i))
            if kind == "recv" and st == "sentback" and r["packing_id"]:
                packing_mark(c, fac, r["packing_id"], "packed", _who(u), "sent back by checker: " + note)
            if kind == "issue" and st == "sentback":
                # b564: the issue did not happen -> the new slip made for the bags left is void, the old slip is used again
                for ch in c.execute("SELECT id FROM fg_packing WHERE factory_id=? AND split_rel=? AND src='split' AND status<>'cancelled'",
                                    (fac, i)).fetchall():
                    if _split_live_child(c, fac, ch["id"]):
                        raise HTTPException(409, {"msg": f"ส่งกลับไม่ได้: ใบพาเลทใหม่ของรายการ #{i} ถูกแบ่งต่อแล้ว "
                                                         f"(cannot send back #{i}: its new slip was split again — send that one back first)"})
                    packing_mark(c, fac, ch["id"], "cancelled", _who(u), "issue sent back by checker: " + note)
            _log(c, fac, "receive" if kind == "recv" else "release", i, st, note, _who(u))
            done += 1
        c.commit()
    return {"ok": True, "done": done}


# ---------------------------------------------------------------- history / stock / reports
def _time_cond(tcol, t1, t2):
    """b506: HH:MM range on a time column; '20:00'-'08:00' wraps past midnight (night shift)."""
    ok = lambda t: bool(re.fullmatch(r"\d{1,2}:\d{2}", t or ""))
    t1, t2 = (t1 if ok(t1) else ""), (t2 if ok(t2) else "")
    t1 = t1.zfill(5) if t1 else ""
    t2 = t2.zfill(5) if t2 else ""
    if t1 and t2 and t1 > t2:
        return f"({tcol}>=? OR ({tcol}<=? AND {tcol}<>''))", [t1, t2]
    c, a = [], []
    if t1:
        c.append(f"{tcol}>=?")
        a.append(t1)
    if t2:
        c.append(f"({tcol}<=? AND {tcol}<>'')")
        a.append(t2)
    return (" AND ".join(c), a) if c else ("", [])


@router.get("/history")
async def history(req: Request, kind: str = "recv", d1: str = "", d2: str = "", q: str = "",
                  status: str = "", limit: int = 500, t1: str = "", t2: str = "", product: str = "", lot: str = ""):
    u, fac, _ = ctx_read(req, "shdash", "hrecv", "hrel")
    tbl, dcol = ("fg_receive", "receive_date") if kind == "recv" else ("fg_release", "release_date")
    tcol = ("substr(COALESCE(NULLIF(receive_time,''),substr(recv_at,12,5)),1,5)" if kind == "recv"
            else "substr(COALESCE(NULLIF(release_time,''),substr(issue_at,12,5)),1,5)")
    conds, args = ["factory_id=?"], [fac]
    if d1:
        conds.append(f"{dcol}>=?")
        args.append(d1)
    if d2:
        conds.append(f"{dcol}<=?")
        args.append(d2 + " 23:59:59")
    if status:
        conds.append("status=?")
        args.append(status)
    if q:
        conds.append("(lot_no LIKE ? OR product_id LIKE ? OR product_name LIKE ?)")
        args += ["%" + q + "%"] * 3
    if product.strip():
        conds.append("(product_id LIKE ? OR product_name LIKE ?)")
        args += ["%" + product.strip() + "%"] * 2
    if lot.strip():
        conds.append("lot_no LIKE ?")
        args.append("%" + lot.strip() + "%")
    tc, ta = _time_cond(tcol, t1, t2)
    if tc:
        conds.append(tc)
        args += ta
    limit = max(1, min(int(limit or 500), 5000))
    with closing(conn()) as c:
        prods = _prods(c, fac)
        rows = [_recv_row(r, prods) for r in c.execute(
            f"SELECT * FROM {tbl} WHERE {' AND '.join(conds)} ORDER BY {dcol} DESC, id DESC LIMIT {limit}", tuple(args))]
        for r in rows:
            r.pop("checklist", None)
            r.pop("log", None)
        if kind != "recv":
            _rel_codes(c, fac, rows)     # b566: old / new QR on release history
        n = c.execute(f"SELECT COUNT(*) FROM {tbl} WHERE {' AND '.join(conds)}", tuple(args)).fetchone()[0]
    return {"rows": rows, "total": n}


@router.post("/pdf")
async def table_pdf(req: Request):
    """b506: any FG table as a real PDF file (A4 landscape, Sarabun) — same content as Print A4."""
    import asyncio, io
    from fastapi import Response
    from xml.sax.saxutils import escape as xe
    u, fac, _ = ctx(req, "view")
    b = await req.json()
    head = [str(h) for h in (b.get("head") or [])][:30]
    rows = [[("" if v is None else str(v)) for v in r][:30] for r in (b.get("rows") or [])][:6000]
    right = set(int(i) for i in (b.get("right") or []) if str(i).isdigit())
    title, sub, foot = str(b.get("title") or "FG report")[:200], str(b.get("sub") or "")[:300], str(b.get("foot") or "")[:300]
    fname = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(b.get("file") or "fg-report"))[:80] + ".pdf"
    who = _who(u)
    with closing(conn()) as c:   # b556: factory logo on the left of every report
        fcode = (c.execute("SELECT code FROM factories WHERE id=?", (fac,)).fetchone() or {"code": ""})["code"]

    def build():
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.units import mm
        from reportlab.lib import colors
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, KeepTogether
        from . import reports
        reports._pdf_font()
        k = reports.PDF_SCALE or 1.0
        fs = 7.2 * k
        st = ParagraphStyle("c", fontName="APP", fontSize=fs, leading=fs * 1.15)
        sr = ParagraphStyle("r", parent=st, alignment=2)
        sh = ParagraphStyle("h", fontName="APPB", fontSize=fs, leading=fs * 1.15)
        buf = io.BytesIO()
        W, H = landscape(A4)
        doc = SimpleDocTemplate(buf, pagesize=(W, H), leftMargin=8 * mm, rightMargin=8 * mm, topMargin=8 * mm, bottomMargin=10 * mm,
                                title=title, author=who)
        P = lambda t, s_: Paragraph(xe(t).replace("\n", "<br/>"), s_)
        data = [[P(h, sh) for h in head]] + [[P(v, sr if i in right else st) for i, v in enumerate(r)] for r in rows]
        # column widths from content length, capped, scaled to the page width
        n = max(1, len(head))
        lens = [max([len(head[i])] + [len(r[i]) for r in rows[:400] if i < len(r)]) for i in range(n)]
        lens = [min(max(l, len(head[i]) + 2, 6), 45) for i, l in enumerate(lens)]
        tot = sum(lens) or 1
        cw = [(W - 16 * mm) * l / tot for l in lens]
        t = Table(data, colWidths=cw, repeatRows=1)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.black), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E5E7EB")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 1.2),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 1.2), ("LEFTPADDING", (0, 0), (-1, -1), 2.5), ("RIGHTPADDING", (0, 0), (-1, -1), 2.5)]))
        ts = ParagraphStyle("t", fontName="APPB", fontSize=11 * k, leading=13 * k)
        ss = ParagraphStyle("s", fontName="APP", fontSize=7.5 * k, leading=9 * k)
        head_p = [P(title, ts), P(f"{sub} · printed by {who} {now()[:16]}", ss)]
        story = head_p
        try:
            from reportlab.platypus import Image as RImg
            from reportlab.lib.utils import ImageReader
            from .config import STATIC
            lp = os.path.join(STATIC, _fac_logo_file(fcode))
            iw, ih = ImageReader(lp).getSize()
            lh = 13 * mm
            hb = Table([[RImg(lp, width=lh * iw / ih, height=lh), head_p]], colWidths=[lh * iw / ih + 4 * mm, None])
            hb.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
            story = [hb]
        except Exception:
            pass
        story = story + [Spacer(1, 3 * mm), t]
        end = []
        if foot:
            end.append(Spacer(1, 2 * mm))
            end.append(P(foot, ParagraphStyle("f", fontName="APPB", fontSize=8 * k, leading=10 * k)))
        sg = Table([["..............................\nChecker", "..............................\nApproved by / ผู้ตรวจสอบ"]], colWidths=[(W - 16 * mm) / 2] * 2)
        sg.setStyle(TableStyle([("FONTNAME", (0, 0), (-1, -1), "APP"), ("FONTSIZE", (0, 0), (-1, -1), 8 * k), ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                                ("TOPPADDING", (0, 0), (-1, -1), 8 * mm)]))
        end.append(sg)
        story.append(KeepTogether(end))

        def pn(cv, d):
            cv.saveState()
            cv.setFont("APP", 7 * k)
            cv.drawRightString(W - 8 * mm, 5 * mm, f"{d.page}")
            cv.restoreState()
        doc.build(story, onFirstPage=pn, onLaterPages=pn)
        return buf.getvalue()
    pdf = await asyncio.to_thread(build)
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{fname}"'})


# ════════ b559 — Master Data on the packing PC ════════
# One list only: the CMMS "Production › Master Data" table (product_master, server/master.py),
# kept by the Production team. The packing PC reads the same rows — nothing is copied or uploaded here.
@router.get("/prod-master")
async def prod_master(req: Request):
    from . import master as _md
    u, fac, _ = ctx(req, "view")
    with closing(conn()) as c:
        _md.ensure(c)
        rows = [dict(r) for r in c.execute("SELECT * FROM product_master WHERE factory_id=? ORDER BY no, id", (fac,))]
    return {"items": rows, "cols": [{"k": k, "h": h} for k, h in _md.COLS],
            "can_edit": _md.can_edit(u)}   # b561: Production manager (dept PRD) or admin — same rule as the CMMS page


@router.get("/stock")
async def stock(req: Request, q: str = "", all: int = 0):
    u, fac, _ = ctx_read(req, "stock")
    with closing(conn()) as c:
        prods = {r["code"]: dict(r) for r in c.execute("SELECT * FROM fg_products WHERE factory_id=?", (fac,))}
        names = {r["product_id"]: r["product_name"] for r in c.execute(
            "SELECT product_id, MAX(product_name) product_name FROM fg_receive WHERE factory_id=? GROUP BY product_id", (fac,))}
        types = {r["code"]: r["name"] for r in c.execute("SELECT code,name FROM fg_product_types WHERE factory_id=?", (fac,))}
        rows = []
        for b in lot_balances(c, fac):
            bal = (b["rq"] or 0) - (b["sq"] or 0)
            if not all and bal <= 0:
                continue
            p = prods.get(b["p"]) or {}
            name = p.get("name") or names.get(b["p"], "")
            if q and q.lower() not in (b["p"] + " " + (b["l"] or "") + " " + name).lower():
                continue
            mfg = mfg_from_lot(b["l"])
            rows.append({"product_id": b["p"], "product_name": name, "lot_no": b["l"], "received": b["rq"] or 0,
                         "issued": b["sq"] or 0, "balance": bal, "kg": bal * _num(p.get("weight")),
                         "type": types.get(p.get("type_id"), p.get("type_id", "")), "group": group_of(p.get("owner")),
                         "mfg": mfg, "age_days": (datetime.date.today() - datetime.date.fromisoformat(mfg)).days if mfg else None})
    rows.sort(key=lambda r: (r["mfg"] or r["lot_no"] or "", r["product_id"]), reverse=True)   # b502: newest lot on top
    return {"rows": rows}


@router.get("/stockcard")
async def stockcard(req: Request, product: str, lot: str = ""):
    u, fac, _ = ctx_read(req, "card")
    args = [fac, product]
    lc = ""
    if lot:
        lc = " AND lot_no=?"
        args.append(lot)
    with closing(conn()) as c:
        ev = [dict(r, kind="in") for r in c.execute(
            f"SELECT receive_date d, receive_time t, lot_no, qty, receive_man who, get_type info, id, src FROM fg_receive "
            f"WHERE factory_id=? AND product_id=? AND status='confirmed'{lc}", tuple(args))]
        ev += [dict(r, kind="out") for r in c.execute(
            f"SELECT release_date d, release_time t, lot_no, qty, release_man who, customer_id||' · '||release_type info, id, src, status "
            f"FROM fg_release WHERE factory_id=? AND product_id=? AND status IN ('confirmed','waiting'){lc}", tuple(args))]
        p = _product(c, fac, product) or {}
    ev.sort(key=lambda e: ((e["d"] or "")[:10], 0 if e["kind"] == "in" else 1, e["id"]))
    bal = 0
    for e in ev:
        bal += e["qty"] if e["kind"] == "in" else -e["qty"]
        e["balance"] = bal
    return {"product": p, "rows": ev[-2000:], "total_rows": len(ev)}


@router.get("/daily")
async def daily(req: Request, d1: str = "", d2: str = ""):
    """Daily receive / release totals by product type (bags and kg)."""
    u, fac, _ = ctx_read(req, "daily")
    d2 = d2 or _today()
    d1 = d1 or (datetime.date.fromisoformat(d2) - datetime.timedelta(days=13)).isoformat()
    with closing(conn()) as c:
        prods = _prods(c, fac)
        types = {r["code"]: r["name"] for r in c.execute("SELECT code,name FROM fg_product_types WHERE factory_id=?", (fac,))}
        days = {}
        for kind, tbl, dcol, sts in (("in", "fg_receive", "receive_date", "('confirmed')"),
                                     ("out", "fg_release", "release_date", "('confirmed')")):
            for r in c.execute(f"SELECT substr({dcol},1,10) d, product_id, SUM(qty) q FROM {tbl} WHERE factory_id=? "
                               f"AND status IN {sts} AND {dcol}>=? AND {dcol}<=? GROUP BY substr({dcol},1,10), product_id",
                               (fac, d1, d2 + " 23:59:59")):
                p = prods.get(r["product_id"]) or {}
                t = types.get(p.get("type_id"), p.get("type_id") or "-")
                day = days.setdefault(r["d"], {"d": r["d"], "in_q": 0, "in_kg": 0, "out_q": 0, "out_kg": 0, "types": {}})
                kg = (r["q"] or 0) * _num(p.get("weight"))
                day[kind + "_q"] += r["q"] or 0
                day[kind + "_kg"] += kg
                tt = day["types"].setdefault(t, {"in_kg": 0, "out_kg": 0})
                tt[kind + "_kg"] += kg
    return {"d1": d1, "d2": d2, "days": sorted(days.values(), key=lambda x: x["d"], reverse=True)}


@router.get("/log")
async def log(req: Request, kind: str, ref: int):
    u, fac, _ = ctx(req, "view")
    with closing(conn()) as c:
        return {"rows": [dict(r) for r in c.execute(
            "SELECT action,note,user_name,created_at FROM fg_log WHERE factory_id=? AND kind=? AND ref_id=? ORDER BY id DESC",
            (fac, kind, ref))]}


# ---------------------------------------------------------------- packing (stand-in)
@router.get("/packing")
async def packing_list(req: Request, status: str = "", q: str = ""):
    u, fac, _ = ctx(req, "check")
    conds, args = ["factory_id=?"], [fac]
    if status:
        conds.append("status=?")
        args.append(status)
    if q:
        conds.append("(lot_no LIKE ? OR product_code LIKE ? OR product_name LIKE ?)")
        args += ["%" + q + "%"] * 3
    with closing(conn()) as c:
        _assign_codes(c)
        c.commit()
        rows = [dict(r) for r in c.execute(
            f"SELECT * FROM fg_packing WHERE {' AND '.join(conds)} ORDER BY id DESC LIMIT 500", tuple(args))]
    return {"rows": rows}


@router.post("/packing")
async def packing_add(req: Request):
    """Admin: key a packing record by hand (for testing until the packing DB is linked).
    Returns the slip QR text so a test label can be printed."""
    u, fac, _ = ctx(req, "master")
    b = await req.json()
    lot, pal, code = (b.get("lot_no") or "").strip(), str(b.get("pallet_no") or "").strip(), (b.get("product_code") or "").strip()
    if not lot or not pal or not code:
        raise HTTPException(400, {"msg": "lot, pallet and product are required"})
    with closing(conn()) as c:
        p = _product(c, fac, code)
        if not p:
            raise HTTPException(400, {"msg": "ไม่พบรหัสสินค้า (unknown product code)"})
        qr = json.dumps({"Product_code": code, "Product_Name": p["name"], "Lot_No": lot, "No": str(int(_num(b.get("qty")))),
                         "weight": _n(p["weight"]) + " kg", "Station": b.get("station") or "", "Pallet": pal,
                         "Operator": b.get("operator") or ""}, ensure_ascii=False)
        slip = parse_qr(qr)
        if c.execute("SELECT 1 FROM fg_packing WHERE factory_id=? AND pkey=?", (fac, slip["pkey"])).fetchone():
            raise HTTPException(409, {"msg": "มีพาเลทนี้แล้ว (this lot + pallet already exists)"})
        pk = packing_lookup(c, fac, slip, _who(u))
        c.execute("UPDATE fg_packing SET src='manual' WHERE id=?", (pk["id"],))
        c.commit()
    sc = c2 = None
    with closing(conn()) as c2:
        _assign_codes(c2)
        c2.commit()
        sc = (c2.execute("SELECT scode FROM fg_packing WHERE id=?", (pk["id"],)).fetchone() or {"scode": ""})["scode"]
    return {"ok": True, "id": pk["id"], "qr": sc or qr, "qr_full": qr}



# ================================================================ packing room: A6 QR pallet slips
def bag_kg(text):
    """'20' -> 20 ; '1*20' -> 20 (1 kg x 20 packs in one bag) — same rule as the old app."""
    t = str(text or "").replace("x", "*").replace("X", "*")
    if "*" in t:
        a, _, b = t.partition("*")
        return _num(a) * _num(b)
    return _num(t)


def slip_qr(pk):
    """The text inside the slip QR. Same keys the FG receiver (and the WMS app) already read."""
    return json.dumps({"Id": pk["id"], "Product_code": pk["product_code"], "Product_Name": pk["product_name"],
                       "Lot_No": pk["lot_no"], "Pallet": str(pk["pallet_no"]), "No": _n(pk["qty"]),
                       "weight": _n(pk["weight_unit"]) + " kg", "MFG": pk.get("mfg", ""), "EXP": pk.get("exp", ""),
                       "Station": pk.get("pack_machine") or pk.get("station", ""), "Operator": pk.get("operator", ""),
                       **({"Run": int(pk["lot_run"])} if (pk.get("lot_run") or 1) > 1 else {}),
                       **({"EXP_note": pk["exp_sfx"]} if pk.get("exp_sfx") else {})},
                      ensure_ascii=False, separators=(",", ":"))


def _slip_out(r):
    d = dict(r)
    d["qr_full"] = slip_qr(d)          # the long JSON — kept as the reference
    d["code"] = d.get("scode") or ""
    d["qr"] = d["code"]                 # what is printed in the QR (fast to scan)
    return d


def _lot_run(c, fac, product, lot):
    """Current run of a lot + its status ('open' / 'paused' / 'closed')."""
    r = c.execute("SELECT run,status,last_slip,finished_at,finished_by FROM fg_lot WHERE factory_id=? AND product_code=? AND lot_no=? ORDER BY run DESC LIMIT 1",
                  (fac, product, lot)).fetchone()
    return dict(r) if r else {"run": 1, "status": "open", "last_slip": 0, "finished_at": "", "finished_by": ""}


def _next_slip(c, fac, product, lot, run=None):
    """b572: slips made from the old Access history (src='access') do not count — the next number
    follows the app's own slips only. A number whose pallet key an Access slip already holds is
    skipped, so no two pallets ever share a key / QR. Existing slips are never renumbered."""
    if run is None:
        run = _lot_run(c, fac, product, lot)["run"]
    w = "factory_id=? AND product_code=? AND lot_no=? AND COALESCE(lot_run,1)=? AND COALESCE(src,'')<>'access'"
    r = c.execute(f"SELECT MAX(slip_no) m FROM fg_packing WHERE {w}", (fac, product, lot, run)).fetchone()
    m = r["m"] if r and r["m"] else 0
    # pallets that came in by QR only (no slip_no) still hold their pallet numbers
    for x in c.execute(f"SELECT pallet_no FROM fg_packing WHERE {w}", (fac, product, lot, run)):
        try:
            m = max(m, int(x["pallet_no"]))
        except (TypeError, ValueError):
            pass
    n = m + 1
    while c.execute("SELECT 1 FROM fg_packing WHERE factory_id=? AND pkey=?", (fac, pkey_of(product, lot, n, run))).fetchone():
        n += 1
    return n


def _slip_run(c, fac, product, lot):
    """b572: lot state for new slips. A lot that so far has only Access-made pallets in its current run
    starts a new run, so the app's slips begin at #1 (the run is part of the pallet key / QR, so they
    never clash with the Access pallets). Returns (state, new_run?)."""
    st = _lot_run(c, fac, product, lot)
    run = st["run"]
    w = "factory_id=? AND product_code=? AND lot_no=? AND COALESCE(lot_run,1)=?"
    acc = c.execute(f"SELECT COUNT(*) FROM fg_packing WHERE {w} AND COALESCE(src,'')='access'", (fac, product, lot, run)).fetchone()[0]
    app = c.execute(f"SELECT COUNT(*) FROM fg_packing WHERE {w} AND COALESCE(src,'')<>'access'", (fac, product, lot, run)).fetchone()[0]
    if acc and not app:
        top = c.execute("SELECT MAX(COALESCE(lot_run,1)) FROM fg_packing WHERE factory_id=? AND product_code=? AND lot_no=?",
                        (fac, product, lot)).fetchone()[0] or 1
        return dict(st, run=max(int(top), run) + 1, status="open"), True
    return st, False


def _slip_form_code():
    from .config import SLIP_FORM_CODE
    return SLIP_FORM_CODE


def _slip_fields(c, fac, b):
    code = (b.get("product_code") or "").strip()
    lot = (b.get("lot_no") or "").strip().upper()
    p = _product(c, fac, code)
    if not p or not (p.get("name") or "").strip():
        # b567: a code that is only in Master Data (product_master, the Production team's Excel list)
        # b572: also when FG › Products has the code with an EMPTY name (e.g. a SEMI code added without one)
        mn = _master_name(c, fac, code)
        if p and mn:
            p = dict(p, name=mn)
        elif not p and mn:
            p = {"name": mn, "packaging": "", "weight": 0, "shelf_life_days": 0}
    if not p:
        raise HTTPException(400, {"msg": "ไม่พบรหัสสินค้า (unknown product code) — add it in Products first"})
    if not lot:
        raise HTTPException(400, {"msg": "ใส่เลขล็อต (lot number required)"})
    bags = _num(b.get("bags"))
    if bags <= 0:
        raise HTTPException(400, {"msg": "ใส่จำนวนถุง (total bags required)"})
    bw = (str(b.get("bag_weight") or "").strip()) or _n(p.get("weight"))
    wu = bag_kg(bw)
    if wu <= 0:
        raise HTTPException(400, {"msg": "น้ำหนักต่อถุงไม่ถูกต้อง (bad bag weight)"})
    mfg = (b.get("mfg") or "").strip() or mfg_from_lot(lot)
    exp = (b.get("exp") or "").strip() or exp_for(mfg, p.get("shelf_life_days"))
    for d in (mfg, exp):
        if d:
            try:
                datetime.date.fromisoformat(d)
            except ValueError:
                raise HTTPException(400, {"msg": f"วันที่ไม่ถูกต้อง (bad date) {d}"})
    if not exp:
        raise HTTPException(400, {"msg": "ใส่วันหมดอายุ (expiry date required — no shelf life set for this product)"})
    pt = b.get("pack_type") or PACK_TYPES[0]
    return {"product_code": code, "product_name": nice_name(p["name"]), "packaging": p.get("packaging", ""), "lot_no": lot,
            "qty": bags, "unit": "กระสอบ", "weight_unit": wu, "bag_weight": bw, "total_weight": wu * bags,
            "mfg": mfg, "exp": exp, "exp_sfx": "B." if (b.get("exp_sfx") or "").strip().upper() in ("B", "B.") else "",
            "exp_fmt": b.get("exp_fmt") if b.get("exp_fmt") in ("dd/mm/yy", "dd/mm/yyyy", "yy/mm/dd", "mm/yyyy", "yyyy/mm/dd", "dd mm yyyy") else "",
            "doc_no": _slip_form_code(),   # b503: fixed Document Control number, not typed
            "pack_machine": (b.get("pack_machine") or "").strip()[:60], "pd_line": (b.get("pd_line") or "").strip()[:60],
            "pack_type": pt if pt in PACK_TYPES else PACK_TYPES[0], "staff_name": (b.get("staff_name") or "").strip()[:60]}


@router.get("/lists")
async def lists(req: Request):
    u, fac, _ = ctx(req, "view")
    with closing(conn()) as c:
        rows = [dict(r) for r in c.execute(
            "SELECT * FROM fg_lists WHERE factory_id IN (0,?) ORDER BY kind, sort, name", (fac,))]
    return {"rows": rows, "pack_types": PACK_TYPES}


@router.post("/lists")
async def list_save(req: Request):
    u, fac, _ = ctx(req, "master")
    b = await req.json()
    kind, name = b.get("kind"), (b.get("name") or "").strip()
    if kind not in DEFAULT_LISTS or not name:
        raise HTTPException(400, {"msg": "kind and name required"})
    with closing(conn()) as c:
        r = c.execute("SELECT id FROM fg_lists WHERE factory_id IN (0,?) AND kind=? AND name=?", (fac, kind, name)).fetchone()
        if r:
            c.execute("UPDATE fg_lists SET active=? WHERE id=?", (1 if b.get("active", True) else 0, r["id"]))
        else:
            n = c.execute("SELECT COALESCE(MAX(sort),0)+1 FROM fg_lists WHERE kind=?", (kind,)).fetchone()[0]
            c.execute("INSERT INTO fg_lists(factory_id,kind,name,sort,active) VALUES(?,?,?,?,1)", (fac, kind, name, n))
        c.commit()
    return {"ok": True}


@router.get("/slips-next")
async def slip_next(req: Request, product: str = "", lot: str = ""):
    """Next pallet / slip number for this product + lot (shown on the form before saving)."""
    u, fac, _ = ctx(req, "pack")
    with closing(conn()) as c:
        if not (product and lot):
            return {"next": 1, "run": 1, "status": "open"}
        p, l = product.strip(), lot.strip().upper()
        st, _new = _slip_run(c, fac, p, l)     # b572
        return dict(st, next=_next_slip(c, fac, p, l, st["run"]), machines=_lot_machines(c, fac, p, l, st["run"]))


@router.post("/slips")
async def slip_new(req: Request):
    """Packing: save one or more pallet slips (copies = pallets of the same lot) — returns them
    with their QR text for printing. Slip numbers run per product + lot: 1, 2, 3 …"""
    u, fac, _ = ctx(req, "pack")
    b = await req.json()
    copies = max(1, min(int(_num(b.get("copies") or 1)), 50))
    who = _who(u)
    out = []
    with closing(conn()) as c:
        f = _slip_fields(c, fac, b)
        f["staff_name"] = f["staff_name"] or who
        pkg = _pkg_list(b.get("pkg_code"))
        st, new_run = _slip_run(c, fac, f["product_code"], f["lot_no"])     # b572
        if new_run:
            _lot_row(c, fac, f["product_code"], f["lot_no"], st["run"])
        run = st["run"]
        if st["status"] == "closed":
            raise HTTPException(409, {"msg": "lot_closed", "last_slip": st["last_slip"], "run": run})
        if st["status"] == "paused":
            c.execute("UPDATE fg_lot SET status='open' WHERE factory_id=? AND product_code=? AND lot_no=? AND run=?",
                      (fac, f["product_code"], f["lot_no"], run))
        # this machine is packing the lot (again) -> no longer "finished"
        c.execute("DELETE FROM fg_lot_mc WHERE factory_id=? AND product_code=? AND lot_no=? AND run=? AND machine=?",
                  (fac, f["product_code"], f["lot_no"], run, f["pack_machine"]))
        for _ in range(copies):
            sn = _next_slip(c, fac, f["product_code"], f["lot_no"], run)
            t = now()
            pid = c.insert_id("""INSERT INTO fg_packing(factory_id,pkey,lot_no,pallet_no,slip_no,product_code,product_name,
                packaging,qty,unit,weight_unit,bag_weight,total_weight,mfg,exp,doc_no,pack_machine,pd_line,pack_type,
                station,operator,staff_name,raw_qr,packed_at,src,status,status_at,pc_status,created_by,lot_run)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'',?,'slip','packed',?,'pending',?,?)""",
                (fac, pkey_of(f["product_code"], f["lot_no"], sn, run), f["lot_no"], str(sn), sn, f["product_code"],
                 f["product_name"], f["packaging"], f["qty"], f["unit"], f["weight_unit"], f["bag_weight"],
                 f["total_weight"], f["mfg"], f["exp"], f["doc_no"], f["pack_machine"], f["pd_line"], f["pack_type"],
                 f["pack_machine"], f["staff_name"], f["staff_name"], t, t, who, run))
            c.execute("UPDATE fg_packing SET exp_sfx=?,exp_fmt=?,pkg_code=? WHERE id=?",
                      (f["exp_sfx"], f["exp_fmt"], pkg, pid))   # b538/b539: "B." + date format · b567: PKG code(s)
            r = c.execute("SELECT * FROM fg_packing WHERE id=?", (pid,)).fetchone()
            c.execute("UPDATE fg_packing SET raw_qr=? WHERE id=?", (slip_qr(dict(r)), pid))
            _assign_codes(c)
            _log(c, fac, "packing", pid, "slip_created", f'{f["lot_no"]} #{sn}' + (f" (run {run})" if run > 1 else ""), who)
            out.append(_slip_out(c.execute("SELECT * FROM fg_packing WHERE id=?", (pid,)).fetchone()))
        c.commit()
    return {"ok": True, "slips": out}


# ---------------------------------------------------------------- Access history -> QR slips (b488)
_NW_RE = re.compile(r"MFG\s*(\d{1,2})\D(\d{1,2})\D(\d{4}).*?EXP\s*(\d{1,2})\D(\d{1,2})\D(\d{4})", re.S | re.I)


def _nw_dates(nw):
    """Access 'Net weight' text: 'MFG 14 10 2026\r\nEXP 14 10 2028 B' -> ('2026-10-14', '2028-10-14')."""
    m = _NW_RE.search(nw or "")
    if not m:
        return "", ""
    try:
        a = datetime.date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
        b = datetime.date(int(m.group(6)), int(m.group(5)), int(m.group(4))).isoformat()
        return a, b
    except ValueError:
        return "", ""


def access_to_slips(c, fac, who):
    """One QR pallet slip per pallet received in the old Access system. The slips are packing-approved
    and 'moved to FG' (the Access history counts as approved); the receive row is linked to its slip
    (pkey / pallet_no / packing_id), so scanning it shows the received record and the loader can load
    that pallet. Pallets are numbered 1, 2, 3 … per product + lot in receive order, after any slip
    numbers that lot already has. Stock does not change. Safe to run again: only unlinked rows."""
    rows = c.execute("""SELECT * FROM fg_receive WHERE factory_id=? AND src='access' AND COALESCE(packing_id,0)=0
                        ORDER BY product_id, lot_no, receive_date, receive_time, id""", (fac,)).fetchall()
    prods = {r["code"]: dict(r) for r in c.execute("SELECT code,name,packaging,weight,shelf_life_days FROM fg_products WHERE factory_id=?", (fac,))}
    nxt, made, t = {}, 0, now()
    for r in rows:
        r = dict(r)
        key = (r["product_id"], r["lot_no"])
        if key not in nxt:
            m = c.execute("SELECT MAX(CAST(pallet_no AS INTEGER)) m, MAX(slip_no) s FROM fg_packing WHERE factory_id=? AND product_code=? AND lot_no=?",
                          (fac, key[0], key[1])).fetchone()
            nxt[key] = max(int(m["m"] or 0), int(m["s"] or 0))
        nxt[key] += 1
        pal = nxt[key]
        pkey = pkey_of(key[0], key[1], str(pal))
        while c.execute("SELECT 1 FROM fg_packing WHERE factory_id=? AND pkey=?", (fac, pkey)).fetchone():
            nxt[key] += 1
            pal = nxt[key]
            pkey = pkey_of(key[0], key[1], str(pal))
        p = prods.get(key[0]) or {}
        mfg, exp = (r.get("mfg") or "", r.get("exp") or "")
        if not mfg or not exp:
            a, b = _nw_dates(r.get("net_weight"))
            mfg, exp = mfg or a or mfg_from_lot(key[1]), exp or b or exp_for(mfg or a or mfg_from_lot(key[1]), p.get("shelf_life_days"))
        wu = _num(r.get("weight_unit")) or _num(p.get("weight"))
        at = (r.get("receive_date") or "")[:10] + " " + ((r.get("receive_time") or "")[:8] or "00:00")
        pid = c.insert_id("""INSERT INTO fg_packing(factory_id,pkey,lot_no,pallet_no,slip_no,product_code,product_name,packaging,qty,unit,
            weight_unit,bag_weight,total_weight,mfg,exp,station,operator,staff_name,raw_qr,packed_at,src,status,status_at,status_by,
            pc_status,pc_by,pc_at,pack_type,note,created_by)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'',?,?,'',?,'access','moved_to_fg',?,?,'approved','Access',?,'Finished Goods',?,?)""",
            (fac, pkey, key[1], str(pal), pal, key[0], r.get("product_name") or p.get("name", ""), r.get("packaging") or p.get("packaging", ""),
             _num(r["qty"]), r.get("unit") or "กระสอบ", wu, _n(wu), _num(r.get("total_kg")) or _num(r["qty"]) * wu, mfg, exp,
             r.get("receive_man") or "", r.get("receive_man") or "", at, t, who, at,
             "Access receive #" + str(r.get("access_id") or r["id"]), who))
        c.execute("UPDATE fg_receive SET pkey=?, pallet_no=?, packing_id=?, mfg=CASE WHEN mfg='' THEN ? ELSE mfg END, exp=CASE WHEN exp='' THEN ? ELSE exp END WHERE id=?",
                  (pkey, str(pal), pid, mfg, exp, r["id"]))
        _pk = c.execute("SELECT * FROM fg_packing WHERE id=?", (pid,)).fetchone()      # b503: a real QR, not a blank one
        if _pk:
            c.execute("UPDATE fg_packing SET raw_qr=? WHERE id=?", (slip_qr(dict(_pk)), pid))
        _log(c, fac, "packing", pid, "slip_from_access", f'{key[1]} #{pal} · Access receive {r.get("receive_date", "")[:10]}', who)
        made += 1
    return made


@router.get("/access-slips")
async def access_slips_info(req: Request):
    u, fac, _ = ctx(req, "admin")
    with closing(conn()) as c:
        a = c.execute("SELECT COUNT(*) FROM fg_receive WHERE factory_id=? AND src='access' AND COALESCE(packing_id,0)=0", (fac,)).fetchone()[0]
        b = c.execute("SELECT COUNT(*) FROM fg_packing WHERE factory_id=? AND src='access'", (fac,)).fetchone()[0]
    return {"missing": a, "made": b}


@router.post("/access-slips")
async def access_slips_make(req: Request):
    import asyncio
    u, fac, _ = ctx(req, "admin")

    def run():
        with closing(conn()) as c:
            n = access_to_slips(c, fac, _who(u))
            c.commit()
            return n
    return {"ok": True, "made": await asyncio.to_thread(run)}


@router.get("/slips")
async def slip_list(req: Request, d1: str = "", d2: str = "", q: str = "", pc: str = "", status: str = "",
                    ids: str = "", limit: int = 500, datef: str = "", by: str = ""):
    u, fac, fr = ctx(req, "view")
    if not ({"pack", "check", "packcheck"} & can_set(roles_of(u))):
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์ (no permission)"})
    conds, args = ["factory_id=?"], [fac]
    if not ids:
        conds.append("src<>'split'")    # b564: new slips made by the warehouse for part pallets are not packing's slips
    if ids:
        idl = [int(x) for x in ids.split(",") if x.strip().isdigit()][:200]
        conds.append("id IN (" + ",".join("?" * len(idl)) + ")")
        args += idl
    else:
        dcol = "pc_at" if datef == "pc" else "packed_at"     # b497: approved list filters on approval time
        if d1 and (not status or datef):
            conds.append(dcol + ">=?")
            args.append(d1)
        if d2 and (not status or datef):
            conds.append(dcol + "<=?")
            args.append(d2 + " 23:59:59")
        if by:
            conds.append("pc_by=?")
            args.append(_who(u) if by == "me" else by)
        if pc:
            conds.append("pc_status=?")
            args.append(pc)
        if status:
            conds.append("status=?")
            args.append(status)
        if q:
            conds.append("(lot_no LIKE ? OR product_code LIKE ? OR product_name LIKE ? OR doc_no LIKE ?)")
            args += ["%" + q + "%"] * 4
    limit = max(1, min(int(limit or 500), 3000))
    with closing(conn()) as c:
        _assign_codes(c)
        c.commit()
        rows = [_slip_out(r) for r in c.execute(
            f"SELECT * FROM fg_packing WHERE {' AND '.join(conds)} ORDER BY {'pc_at' if datef == 'pc' else 'packed_at'} DESC, id DESC LIMIT {limit}", tuple(args))]
        cnt = {r["pc_status"]: r["n"] for r in c.execute(
            "SELECT pc_status, COUNT(*) n FROM fg_packing WHERE factory_id=? AND status='packed' GROUP BY pc_status", (fac,))}
        cnt["fg_rejected"] = c.execute("SELECT COUNT(*) FROM fg_packing WHERE factory_id=? AND status='rejected_by_fg'", (fac,)).fetchone()[0]
    return {"rows": rows, "counts": cnt}


@router.post("/slips/{sid}")
async def slip_edit(req: Request, sid: int):
    """Fix a slip before FG has received it. It goes back to the packing checker."""
    u, fac, _ = ctx(req, "pack")
    b = await req.json()
    who = _who(u)
    with closing(conn()) as c:
        r = c.execute("SELECT * FROM fg_packing WHERE id=? AND factory_id=?", (sid, fac)).fetchone()
        if not r:
            raise HTTPException(404, {"msg": "not found"})
        r = dict(r)
        if r["status"] not in ("packed", "rejected_by_fg"):
            raise HTTPException(409, {"msg": "แก้ไขไม่ได้ — FG รับไปแล้วหรือยกเลิกแล้ว (FG already has it, or it is cancelled)"})
        was_fg_reject = r["status"] == "rejected_by_fg"
        f = _slip_fields(c, fac, dict(b, product_code=b.get("product_code") or r["product_code"], lot_no=b.get("lot_no") or r["lot_no"]))
        sn = r["slip_no"] or r["pallet_no"]
        run = r.get("lot_run") or 1
        if (f["product_code"], f["lot_no"]) != (r["product_code"], r["lot_no"]):
            st_, new_run = _slip_run(c, fac, f["product_code"], f["lot_no"])     # b572
            run = st_["run"]
            if new_run:
                _lot_row(c, fac, f["product_code"], f["lot_no"], run)
            sn = _next_slip(c, fac, f["product_code"], f["lot_no"], run)
        c.execute("""UPDATE fg_packing SET lot_run=?,pkey=?,lot_no=?,pallet_no=?,slip_no=?,product_code=?,product_name=?,packaging=?,
            qty=?,weight_unit=?,bag_weight=?,total_weight=?,mfg=?,exp=?,doc_no=?,pack_machine=?,pd_line=?,pack_type=?,
            station=?,operator=?,staff_name=?,pc_status='pending',pc_by='',pc_at='',edited_by=?,edited_at=? WHERE id=?""",
            (run, pkey_of(f["product_code"], f["lot_no"], sn, run), f["lot_no"], str(sn), int(_num(sn)), f["product_code"],
             f["product_name"], f["packaging"], f["qty"], f["weight_unit"], f["bag_weight"], f["total_weight"], f["mfg"],
             f["exp"], f["doc_no"], f["pack_machine"], f["pd_line"], f["pack_type"], f["pack_machine"],
             f["staff_name"] or r["staff_name"], f["staff_name"] or r["staff_name"], who, now(), sid))
        if (f["product_code"], f["lot_no"], str(sn)) != (r["product_code"], r["lot_no"], str(r["slip_no"] or r["pallet_no"])):
            _assign_codes(c, [sid])          # lot / slip no. changed -> new code (old paper stops scanning)
        c.execute("UPDATE fg_packing SET exp_sfx=?,exp_fmt=? WHERE id=?", (f["exp_sfx"], f["exp_fmt"], sid))
        nr = dict(c.execute("SELECT * FROM fg_packing WHERE id=?", (sid,)).fetchone())
        c.execute("UPDATE fg_packing SET raw_qr=? WHERE id=?", (slip_qr(nr), sid))
        if was_fg_reject:
            c.execute("UPDATE fg_packing SET status='packed', status_at=?, status_by=?, fixed_at=? WHERE id=?", (now(), who, now(), sid))
        _log(c, fac, "packing", sid, "slip_fixed_after_fg_reject" if was_fg_reject else "slip_edited", "", who)
        c.commit()
        return {"ok": True, "slip": _slip_out(c.execute("SELECT * FROM fg_packing WHERE id=?", (sid,)).fetchone())}


def _ip(req):
    h = req.headers
    return (h.get("cf-connecting-ip") or (h.get("x-forwarded-for") or "").split(",")[0].strip()
            or (req.client.host if req.client else ""))[:60]


def _last_prints(c, fac, ids):
    """b497: {packing_id: {print_count, last_by, last_at}} for slips that were printed before."""
    out = {}
    for i in ids:
        r = c.execute("SELECT id,lot_no,pallet_no,product_code,product_name,COALESCE(print_count,0) n,printed_at FROM fg_packing WHERE id=? AND factory_id=?",
                      (i, fac)).fetchone()
        if not r or not r["n"]:
            continue
        l = c.execute("SELECT user_name,printed_at FROM fg_print_log WHERE factory_id=? AND packing_id=? ORDER BY id DESC LIMIT 1",
                      (fac, i)).fetchone()
        if not l:   # printed before b497: only fg_log knows who
            l = c.execute("SELECT user_name, created_at printed_at FROM fg_log WHERE factory_id=? AND kind='packing' AND ref_id=? AND action IN ('printed','reprinted') ORDER BY id DESC LIMIT 1",
                          (fac, i)).fetchone()
        out[i] = {"id": i, "lot_no": r["lot_no"], "pallet_no": r["pallet_no"], "product_code": r["product_code"],
                  "product_name": r["product_name"], "print_count": r["n"],
                  "last_by": (l["user_name"] if l else ""), "last_at": (l["printed_at"] if l else r["printed_at"] or "")}
    return out


# b685: the FG team (receiver / issuer / checker / admin) may print a QR label for an old-stock pallet
# (a slip made from the Access history), e.g. when the same lot is packed again and the old pallets need a label.
FG_OLD_PRINT = {"receive", "issue", "check", "admin"}


def _print_ctx(req):
    u, fac, x = ctx(req, "view")
    if not ({"pack"} | FG_OLD_PRINT) & caps_of(u):
        raise HTTPException(403, {"msg": "no print rights"})
    return u, fac, x


@router.post("/slips-print-check")
async def slips_print_check(req: Request):
    """b497: asked before the print window opens — which of these slips were already printed (and by whom)."""
    u, fac, _ = _print_ctx(req)
    b = await req.json()
    ids = [int(x) for x in (b.get("ids") or [])][:200]
    with closing(conn()) as c:
        return {"printed": list(_last_prints(c, fac, ids).values())}


@router.post("/slips-printed")
async def slips_printed(req: Request):
    """The print window opened for these slips. b497: one fg_print_log row per slip (copy no, user, ip);
    a second or later copy is a REPRINT and must carry a reason — written to the audit trail."""
    u, fac, _ = _print_ctx(req)
    fgok = bool(FG_OLD_PRINT & caps_of(u))
    b = await req.json()
    ids = [int(x) for x in (b.get("ids") or [])][:200]
    reason = (b.get("reason") or "").strip()[:300]
    who, uid, ip, t = _who(u), int(u.get("id") or 0), _ip(req), now()
    with closing(conn()) as c:
        for i in ids:
            r = c.execute("SELECT COALESCE(print_count,0) n, src FROM fg_packing WHERE id=? AND factory_id=?", (i, fac)).fetchone()
            # b685: an old-stock (Access) slip is printed only by the FG team; a packing slip only by packing
            if not r or (r["src"] == "access" and not fgok) or (r["src"] != "access" and "pack" not in caps_of(u)):
                continue
            copy = int(r["n"] or 0) + 1
            re_ = copy > 1
            c.execute("UPDATE fg_packing SET print_count=?, printed_at=? WHERE id=? AND factory_id=?", (copy, t, i, fac))
            c.execute("""INSERT INTO fg_print_log(factory_id,packing_id,copy_no,reprint,reason,user_id,user_name,ip,printed_at)
                         VALUES(?,?,?,?,?,?,?,?,?)""", (fac, i, copy, 1 if re_ else 0, reason if re_ else "", uid, who, ip, t))
            _log(c, fac, "packing", i, "reprinted" if re_ else "printed",
                 (f"copy {copy} · " + (reason or "no reason given")) if re_ else "copy 1", who)
        c.commit()
    return {"ok": True}


# ---------------------------------------------------------------- b497 packing checker: scan the printed slip
_TH_KEYS = dict(zip(
    "_ๅ/-ภถุึคตจขชๆไำพะัีรนยบลฃฟหกดเ้่าสวงผปแอิืทมใฝ%+๑๒๓๔ู฿๕๖๗๘๙๐\"ฎฑธํ๊ณฯญฐ,ฅฤฆฏโฌ็๋ษศซ.()ฉฮฺ์?ฒฬฦ",
    "`1234567890-=qwertyuiop[]\\asdfghjkl;'zxcvbnm,./~!@#$%^&*()_+QWERTYUIOP{}|ASDFGHJKL:\"ZXCVBNM<>?"))
_THAI_RE = re.compile("[\u0e00-\u0e7f]")


def untai(t):
    """A USB scanner 'types' the QR. With the Thai keyboard layout on, {"Id":12 arrives as ฐ.ณก.ซๅ/ —
    put the keys back as the English layout would have typed them."""
    return "".join(_TH_KEYS.get(ch, ch) for ch in t)


def find_slip(c, fac, text):
    i = short_id(text)
    if i is not None:
        return c.execute("SELECT * FROM fg_packing WHERE scode=? AND factory_id=?", (i, fac)).fetchone()
    if looks_short(text):          # FG… but not a whole code -> mixed / mis-read
        return None
    t = fix_scan(text)
    # b523: a QR that is not COMPLETE JSON is refused, not guessed at. With several USB
    # scanners on one PC, two scans at the same instant can mix their characters; reading
    # just the "Id" out of such text could open the WRONG pallet.
    if t.startswith("{"):
        try:
            d = json.loads(t)
            if not isinstance(d, dict):
                return None
        except Exception:
            return None
        k = {str(a).strip().lower(): str(b).strip() for a, b in d.items() if b is not None}
        if k.get("id", "").isdigit():
            r = c.execute("SELECT * FROM fg_packing WHERE id=? AND factory_id=?", (int(k["id"]), fac)).fetchone()
            # the lot on the QR must be the lot of that slip
            if r and (not k.get("lot_no") or (r["lot_no"] or "").strip().upper() == k["lot_no"].upper()):
                return r
            if r:
                return None
    tries = [t]
    if _THAI_RE.search(t) and not re.search(r'"Id"\s*:', t, re.I):
        tries.append(untai(t))
    for s in tries:
        m = re.search(r'"Id"\s*:\s*"?(\d+)', s, re.I)
        if m:
            r = c.execute("SELECT * FROM fg_packing WHERE id=? AND factory_id=?", (int(m.group(1)), fac)).fetchone()
            if r:
                return r
        g = lambda k: (re.search(r'"' + k + r'"\s*:\s*"([^"]*)"', s, re.I) or [None, ""])[1]
        code, lot, pal = g("Product_code"), g("Lot_No"), g("Pallet")
        mr = re.search(r'"Run"\s*:\s*"?(\d+)', s, re.I)
        if code and lot and pal:
            r = c.execute("SELECT * FROM fg_packing WHERE factory_id=? AND pkey=?", (fac, pkey_of(code, lot, pal, int(mr.group(1)) if mr else 1))).fetchone()
            if r:
                return r
        if re.fullmatch(r"\d{8,14}", s):   # old VB slip barcode
            r = c.execute("SELECT * FROM fg_packing WHERE factory_id=? AND legacy_code=?", (fac, s)).fetchone()
            if r:
                return r
    return None


@router.post("/slips-scan")
async def slips_scan(req: Request):
    u, fac, _ = ctx(req, "packcheck")
    b = await req.json()
    via = (b.get("via") or "").strip()[:20]
    auto = bool(b.get("approve"))
    dup, approved_now = False, False
    with closing(conn()) as c:
        r = find_slip(c, fac, b.get("text"))
        if not r:
            # b527: failed scans are history too (all devices see them). A short plain text is a
            # lot number typed to look something up, kept as a look-up, not as a failed scan.
            t = fix_scan(b.get("text") or "").strip()
            if t.startswith("{") or len(t) > 20 or looks_short(t):
                bad = "incomplete"
                if t.startswith("{"):
                    try:
                        json.loads(t)
                        bad = "notfound"
                    except Exception:
                        pass
                else:
                    bad = "incomplete" if looks_short(t) and short_id(t) is None else "notfound"
                _log(c, fac, "packing", 0, "checker_scan_failed", f"{bad}|{via}|{t[:160]}", _who(u))
            elif t:
                _log(c, fac, "packing", 0, "checker_lookup", f"{via}|{t[:40]}", _who(u))
            c.commit()
            raise HTTPException(404, {"msg": "ไม่พบใบพาเลทนี้ (pallet slip not found) — สแกนใหม่ (scan again)"})
        # b524: scanning the slip on the pallet IS the check — approved at once, in the same
        # write, so two scanners (or a phone and a PC) can never approve it twice.
        # A slip scanned before — on this device or any other — is a DUPLICATE: alarm.
        rv = c.execute("SELECT MAX(id) FROM fg_log WHERE factory_id=? AND kind='packing' AND ref_id=? AND action='revived'",
                       (fac, r["id"])).fetchone()[0] or 0          # b531: a revived slip starts fresh
        seen = c.execute("SELECT 1 FROM fg_log WHERE factory_id=? AND kind='packing' AND ref_id=? AND action='checker_scanned' AND id>? LIMIT 1",
                         (fac, r["id"], rv)).fetchone()
        dup = bool(seen) or r["pc_status"] == "approved" or r["status"] != "packed"
        if auto and not dup and r["status"] == "packed" and r["pc_status"] in ("pending", "rejected"):
            blk = _interlock(c, fac, r, u, bool(b.get("offline_at")))     # b553: in order + 2 minutes
            if blk:
                _log(c, fac, "packing", r["id"], "checker_blocked", f"{blk['kind']}|{via}|{blk['msg_en']}", _who(u))
                c.commit()
                raise HTTPException(409, {"msg": blk["msg"], "block": blk, "slip": _slip_out(r)})
        if auto and r["status"] == "packed" and r["pc_status"] in ("pending", "rejected"):
            n = c.execute("UPDATE fg_packing SET pc_status='approved',pc_by=?,pc_at=?,pc_note='' WHERE id=? AND factory_id=?"
                          " AND status='packed' AND pc_status IN ('pending','rejected')", (_who(u), now(), r["id"], fac)).rowcount
            if n:
                approved_now = True
                _log(c, fac, "packing", r["id"], "pack_approve", f"verified by scan ({via})", _who(u))
        off = str(b.get("offline_at") or "")[:40]          # b552: scanned while offline, sent later
        if off:
            try:
                off = datetime.datetime.fromisoformat(off.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                off = off[:19]
        _log(c, fac, "packing", r["id"], "checker_scanned", via + (" · DUPLICATE" if dup else "") + (f" · offline scan {off}" if off else ""), _who(u))
        c.commit()
        r = c.execute("SELECT * FROM fg_packing WHERE id=?", (r["id"],)).fetchone()
        log = [dict(x) for x in c.execute(
            "SELECT action,note,user_name,created_at FROM fg_log WHERE factory_id=? AND kind='packing' AND ref_id=? ORDER BY id DESC",
            (fac, r["id"]))]
        prints = [dict(x) for x in c.execute(
            "SELECT copy_no,reprint,reason,user_name,printed_at FROM fg_print_log WHERE factory_id=? AND packing_id=? ORDER BY id DESC",
            (fac, r["id"]))]
        return {"slip": _slip_out(r), "log": log, "prints": prints, "dup": dup, "approved_now": approved_now}


@router.get("/scans")
def scans_day(req: Request, d: str = ""):      # b591: plain def (see summary)
    """b526: the pack checker's scan history for one day, from the server — every PC and phone
    (and admin) sees the same list. One row per slip: last scan time, how many times, who, how."""
    u, fac, _ = ctx(req, "view")
    if not ({"admin", "packcheck", "pack"} & can_set(roles_of(u))):
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์ (no permission)"})
    d = (d or _today())[:10]
    with closing(conn()) as c:
        ev = c.execute("""SELECT ref_id, MIN(created_at) first_at, MAX(created_at) last_at, COUNT(*) n,
                GROUP_CONCAT(DISTINCT user_name) users, MAX(id) mid FROM fg_log
                WHERE factory_id=? AND kind='packing' AND action='checker_scanned' AND created_at>=? AND created_at<=?
                GROUP BY ref_id ORDER BY last_at DESC LIMIT 2000""", (fac, d, d + " 23:59:59")).fetchall()
        out = []
        for e in ev:
            p = c.execute("SELECT * FROM fg_packing WHERE id=? AND factory_id=?", (e["ref_id"], fac)).fetchone()
            if not p:
                continue
            last = c.execute("SELECT note,user_name FROM fg_log WHERE id=?", (e["mid"],)).fetchone()
            before = c.execute("SELECT 1 FROM fg_log WHERE factory_id=? AND kind='packing' AND ref_id=? AND action='checker_scanned' AND created_at<? LIMIT 1",
                               (fac, e["ref_id"], d)).fetchone()
            out.append({"slip": _slip_out(p), "at": e["last_at"], "first_at": e["first_at"],
                        "n": e["n"] + (1 if before else 0), "users": e["users"] or "",
                        "by": last["user_name"] if last else "", "via": ((last["note"] if last else "") or "").split(" ")[0]})
        ev2 = [dict(x) for x in c.execute(
            """SELECT action,note,user_name,created_at FROM fg_log WHERE factory_id=? AND kind='packing'
               AND action IN ('checker_scan_failed','checker_lookup') AND created_at>=? AND created_at<=? ORDER BY id DESC LIMIT 500""",
            (fac, d, d + " 23:59:59"))]
    other = []
    for e in ev2:
        parts = (e["note"] or "").split("|")
        if e["action"] == "checker_scan_failed":
            other.append({"kind": "failed", "why": parts[0], "via": parts[1] if len(parts) > 1 else "",
                          "text": "|".join(parts[2:]), "by": e["user_name"], "at": e["created_at"]})
        else:
            other.append({"kind": "lookup", "via": parts[0], "text": "|".join(parts[1:]), "by": e["user_name"], "at": e["created_at"]})
    return {"d": d, "rows": out, "other": other}


@router.post("/scans-approve")
async def scans_approve(req: Request):
    """b527: slips that WERE scanned but are still waiting (scanned before scan = approve was
    switched on) are approved here — only slips that really have a scan on record."""
    u, fac, _ = ctx(req, "packcheck")
    b = await req.json()
    ids = [int(i) for i in (b.get("ids") or []) if str(i).isdigit()][:2000]
    who, t, n = _who(u), now(), 0
    with closing(conn()) as c:
        for i in ids:
            if not c.execute("SELECT 1 FROM fg_log WHERE factory_id=? AND kind='packing' AND ref_id=? AND action='checker_scanned' LIMIT 1", (fac, i)).fetchone():
                continue
            k = c.execute("UPDATE fg_packing SET pc_status='approved',pc_by=?,pc_at=?,pc_note='' WHERE id=? AND factory_id=?"
                          " AND status='packed' AND pc_status IN ('pending','rejected')", (who, t, i, fac)).rowcount
            if k:
                n += 1
                _log(c, fac, "packing", i, "pack_approve", "verified by scan (approved from scan history)", who)
        c.commit()
    return {"ok": True, "approved": n}


@router.get("/packing-audit")
async def packing_audit(req: Request, d1: str = "", d2: str = "", user: str = "", action: str = "", q: str = ""):
    """b497: who printed / reprinted / scanned / approved / rejected which pallet slip — per user."""
    u, fac, _ = ctx(req, "view")
    if not ({"admin", "packcheck", "master"} & can_set(roles_of(u))):
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์ (no permission)"})
    d1, d2 = d1 or _today(), d2 or _today()
    conds, args = ["l.factory_id=?", "l.kind='packing'", "l.created_at>=?", "l.created_at<=?"], [fac, d1, d2 + " 23:59:59"]
    if user:
        conds.append("l.user_name=?")
        args.append(user)
    if action:
        conds.append("l.action=?")
        args.append(action)
    if q:
        conds.append("(p.lot_no LIKE ? OR p.product_code LIKE ? OR p.product_name LIKE ?)")
        args += ["%" + q + "%"] * 3
    w = " AND ".join(conds)
    with closing(conn()) as c:
        rows = [dict(r) for r in c.execute(
            f"""SELECT l.id,l.ref_id,l.action,l.note,l.user_name,l.created_at,p.lot_no,p.pallet_no,p.product_code,p.product_name,
                       COALESCE(p.print_count,0) print_count,p.pc_status,p.status FROM fg_log l LEFT JOIN fg_packing p ON p.id=l.ref_id
                WHERE {w} ORDER BY l.id DESC LIMIT 3000""", tuple(args))]
        summ = [dict(r) for r in c.execute(
            f"""SELECT l.user_name, l.action, COUNT(*) n FROM fg_log l LEFT JOIN fg_packing p ON p.id=l.ref_id
                WHERE {w} GROUP BY l.user_name, l.action""", tuple(args))]
        users = [r["user_name"] for r in c.execute(
            "SELECT DISTINCT user_name FROM fg_log WHERE factory_id=? AND kind='packing' AND user_name<>'' ORDER BY user_name", (fac,))]
    return {"rows": rows, "summary": summ, "users": users, "d1": d1, "d2": d2}


@router.post("/slips/{sid}/cancel")
async def slip_cancel(req: Request, sid: int):
    # b531: only the PACKING page deletes (voids) a slip — the pack checker no longer can.
    # The slip stays in the register, greyed out with the reason, and can be revived.
    u, fac, _ = ctx(req, "view")
    if not ({"pack", "admin"} & can_set(roles_of(u))):
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์ (no permission)"})
    b = await req.json()
    why = (b.get("note") or "").strip()
    if not why:
        raise HTTPException(400, {"msg": "ใส่เหตุผล (give a reason)"})
    with closing(conn()) as c:
        r = c.execute("SELECT status FROM fg_packing WHERE id=? AND factory_id=?", (sid, fac)).fetchone()
        if not r or r["status"] != "packed":
            raise HTTPException(409, {"msg": "ยกเลิกไม่ได้ — FG รับไปแล้ว (FG already has this pallet)"})
        packing_mark(c, fac, sid, "cancelled", _who(u), why)
        c.commit()
    return {"ok": True}


@router.post("/slips-void")
async def slips_void(req: Request):
    """b531 — Packing page: delete = void. The slip stays (greyed out, "Deleted: reason"),
    is left out of every total, and can be revived later. Not once FG has received it."""
    u, fac, _ = ctx(req, "view")
    if not ({"pack", "admin"} & can_set(roles_of(u))):
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์ (no permission)"})
    b = await req.json()
    ids = [int(x) for x in (b.get("ids") or []) if str(x).isdigit()][:500]
    why = (b.get("note") or "").strip()[:300]
    if not why:
        raise HTTPException(400, {"msg": "ใส่เหตุผล (give a reason)"})
    done, refused = [], []
    with closing(conn()) as c:
        for i in ids:
            r = c.execute("SELECT status,lot_no,pallet_no FROM fg_packing WHERE id=? AND factory_id=?", (i, fac)).fetchone()
            if not r or r["status"] not in ("packed", "rejected_by_fg"):
                refused.append(f'{r["lot_no"]} #{r["pallet_no"]}' if r else str(i))
                continue
            packing_mark(c, fac, i, "cancelled", _who(u), "ลบแล้ว (Deleted): " + why)
            done.append(i)
        c.commit()
    return {"ok": True, "deleted": done, "refused": refused}


@router.post("/slips/{sid}/revive")
async def slip_revive(req: Request, sid: int):
    """b531 — undo a delete: the slip comes back with the SAME slip number and code, waiting for
    the packing check again (print it again and scan it)."""
    u, fac, _ = ctx(req, "view")
    if not ({"pack", "admin"} & can_set(roles_of(u))):
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์ (no permission)"})
    with closing(conn()) as c:
        r = c.execute("SELECT * FROM fg_packing WHERE id=? AND factory_id=?", (sid, fac)).fetchone()
        # b5xx: a slip FG rejected can be revived too (rejected by mistake) — back to Packed,
        # same number and code, waiting for the packing check again
        if not r or r["status"] not in ("cancelled", "rejected_by_fg"):
            raise HTTPException(409, {"msg": "ใบนี้ไม่ได้ถูกลบหรือถูก FG ไม่รับ (this slip is not deleted or rejected by FG)"})
        was_fg_reject = r["status"] == "rejected_by_fg"
        if not was_fg_reject and _interlock_on(c, fac):          # b553: a later slip of the lot already passed -> stays deleted
            later = c.execute("""SELECT pallet_no FROM fg_packing WHERE factory_id=? AND product_code=? AND lot_no=?
                AND COALESCE(lot_run,1)=? AND COALESCE(pack_machine,'')=? AND pc_status='approved' AND status<>'cancelled'
                AND CAST(pallet_no AS INTEGER)>? ORDER BY CAST(pallet_no AS INTEGER) LIMIT 1""",
                              (fac, r["product_code"], r["lot_no"], r["lot_run"] or 1, r["pack_machine"] or "", _pint(r["pallet_no"]))).fetchone()
            if later:
                raise HTTPException(409, {"msg": f"กู้คืนไม่ได้ — สแกน #{later['pallet_no']} ไปแล้ว (cannot revive: #{later['pallet_no']} was already scanned)"})
        c.execute("UPDATE fg_packing SET status='packed',status_at=?,status_by=?,note='',pc_status='pending',pc_by='',pc_at='',pc_note='' WHERE id=?",
                  (now(), _who(u), sid))
        _log(c, fac, "packing", sid, "revived",
             "กู้คืนจาก FG ไม่รับ (revived after FG reject)" if was_fg_reject else "กู้คืน (revived)", _who(u))
        c.commit()
        return {"ok": True, "slip": _slip_out(c.execute("SELECT * FROM fg_packing WHERE id=?", (sid,)).fetchone())}


@router.post("/slips-delete")
async def slips_delete(req: Request):
    """b522 — admin only: remove pallet slips for good (test slips, mistakes). A slip FG has
    already received cannot go — its stock record would be left pointing at nothing. Each
    deletion is written to the log with what the slip was, by whom and why."""
    u, fac, _ = ctx(req, "view")
    if "admin" not in roles_of(u):
        raise HTTPException(403, {"msg": "ลบได้เฉพาะผู้ดูแลระบบ (admin only)"})
    b = await req.json()
    ids = [int(x) for x in (b.get("ids") or []) if str(x).isdigit()][:500]
    why = (b.get("note") or "").strip()[:300]
    if not ids:
        raise HTTPException(400, {"msg": "ไม่ได้เลือกใบพาเลท (no slip selected)"})
    if not why:
        raise HTTPException(400, {"msg": "ใส่เหตุผล (give a reason)"})
    done, refused = [], []
    with closing(conn()) as c:
        for sid in ids:
            r = c.execute("SELECT * FROM fg_packing WHERE id=? AND factory_id=?", (sid, fac)).fetchone()
            if not r:
                continue
            r = dict(r)
            name = f"{r.get('lot_no') or ''} #{r.get('pallet_no') or ''}"
            rcv = c.execute("SELECT 1 FROM fg_receive WHERE factory_id=? AND pkey=? AND COALESCE(status,'')"
                            " NOT IN ('cancelled','rejected')", (fac, r.get("pkey") or "")).fetchone() if r.get("pkey") else None
            if r.get("status") == "moved_to_fg" or rcv:
                refused.append(name + " — FG รับแล้ว (already received by FG)")
                continue
            c.execute("DELETE FROM fg_print_log WHERE factory_id=? AND packing_id=?", (fac, sid))
            c.execute("DELETE FROM fg_packing WHERE id=? AND factory_id=?", (sid, fac))
            _log(c, fac, "packing", sid, "deleted",
                 f"{why} · {r.get('product_code') or ''} {name} · {int(_num(r.get('qty')))} bags", _who(u))
            done.append(name)
        c.commit()
    return {"ok": True, "deleted": done, "refused": refused}


@router.post("/slips-check")
async def slip_check(req: Request):
    """Packing-room checker: approve slips (FG may then receive them) or reject with a reason."""
    u, fac, _ = ctx(req, "packcheck")
    b = await req.json()
    ids, action = [int(x) for x in (b.get("ids") or [])], b.get("action")
    note = (b.get("note") or "").strip()[:300]
    via = (b.get("via") or "").strip()[:20]     # b497: 'usb' / 'camera' / 'typed' = verified by scanning the slip
    if action not in ("approve", "reject") or not ids:
        raise HTTPException(400, {"msg": "nothing selected"})
    if action == "reject" and not note:
        raise HTTPException(400, {"msg": "ใส่เหตุผลที่ไม่อนุมัติ (give a reason)"})
    who, done = _who(u), 0
    with closing(conn()) as c:
        for i in ids:
            r = c.execute("SELECT id FROM fg_packing WHERE id=? AND factory_id=? AND status='packed' AND pc_status IN ('pending','rejected')",
                          (i, fac)).fetchone()
            if not r:
                continue
            c.execute("UPDATE fg_packing SET pc_status=?,pc_by=?,pc_at=?,pc_note=? WHERE id=?",
                      ("approved" if action == "approve" else "rejected", who, now(), note, i))
            _log(c, fac, "packing", i, "pack_" + action, (f"verified by scan ({via})" + (" · " + note if note else "")) if via else note, who)
            done += 1
        c.commit()
    return {"ok": True, "done": done}


# ---------------------------------------------------------------- old PalletSlip (VB app) import
def import_palletslip(c, fac, pallet_rows, warehouse_rows, log=print):
    """Copy PalletForm rows of the old VB packing app (SQL Server PalletSlip) into fg_packing.
    Keyed on the old 12-digit Bar_Code, so it can be re-run. A slip that is also in
    WarehouseData counts as already moved to FG; Approved/Rejected keep the packing check."""
    ensure(c)
    moved = {str(r.get("Bar_Code") or "").strip() for r in warehouse_rows}
    have = {r[0] for r in c.execute("SELECT legacy_code FROM fg_packing WHERE factory_id=? AND legacy_code<>''", (fac,))}
    k = skipped = 0
    for r in pallet_rows:
        bc = str(r.get("Bar_Code") or "").strip()
        if not bc or bc in have:
            skipped += 1
            continue
        code, lot, sn = (r.get("Formula_Code") or "").strip(), (r.get("Lot_No") or "").strip(), str(r.get("Slip_No") or "").strip()
        bags = _num(r.get("Total_Bag_No"))
        wu = bag_kg(r.get("Bag_Weight"))
        pc = "approved" if str(r.get("Approved", "")).lower() == "yes" else ("rejected" if str(r.get("Rejected", "")).lower() == "yes" else "pending")
        st = "moved_to_fg" if bc in moved else "packed"
        d = _d(r.get("Date"))
        t = _t(r.get("Time"))
        pkey = pkey_of(code, lot, sn)
        if c.execute("SELECT 1 FROM fg_packing WHERE factory_id=? AND pkey=?", (fac, pkey)).fetchone():
            pkey = pkey + "|" + bc                      # an old duplicate slip number — keep both
        c.execute("""INSERT INTO fg_packing(factory_id,pkey,lot_no,pallet_no,slip_no,product_code,product_name,qty,unit,
            weight_unit,bag_weight,total_weight,mfg,exp,doc_no,pack_machine,pd_line,pack_type,station,operator,staff_name,
            raw_qr,packed_at,src,status,status_at,status_by,pc_status,pc_by,pc_at,legacy_code,created_by)
            VALUES(?,?,?,?,?,?,?,?,'กระสอบ',?,?,?,?,?,?,?,?,?,?,?,?,'',?,'palletslip',?,?,?,?,?,?,?,'PalletSlip')""",
            (fac, pkey, lot, sn, int(_num(sn)), code, r.get("Formula_Name", ""), bags, wu, r.get("Bag_Weight", ""),
             _num(r.get("TotalWeight")) or wu * bags, _any_date(r.get("MFG_Date")), _any_date(r.get("Expiry_Date")),
             r.get("Document_No", ""), r.get("Pack_No", ""), r.get("PD_Line", ""), r.get("Pack_Type", ""), r.get("Pack_No", ""),
             r.get("Staff_Name", ""), r.get("Staff_Name", ""), (d + " " + t).strip(), st,
             (d + " " + t).strip() if st == "moved_to_fg" else "", "old system" if st == "moved_to_fg" else "",
             pc, r.get("Approved_by") or r.get("Rejected_by") or "", r.get("Approved_DT") or r.get("Rejected_DT") or "", bc))
        have.add(bc)
        k += 1
    c.commit()
    log(f"[fg] PalletSlip import into plant {fac}: +{k} slips ({skipped} skipped, {len(moved)} in WarehouseData)")
    return {"added": k, "skipped": skipped}


def _any_date(s):
    """Old slips typed dates by hand: 14/10/2026, 14 10 2026, 2026-10-14, 10/14/2026 …"""
    s = (s or "").strip()
    if not s:
        return ""
    m = re.match(r"^(\d{4})[-/ .](\d{1,2})[-/ .](\d{1,2})", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.match(r"^(\d{1,2})[-/ .](\d{1,2})[-/ .](\d{2,4})", s)
        if not m:
            return ""
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if mo > 12 and d <= 12:
            d, mo = mo, d
    if y < 100:
        y += 2000
    if y > 2400:
        y -= 543                                          # Thai Buddhist year
    try:
        return datetime.date(y, mo, d).isoformat()
    except ValueError:
        return ""

# ---------------------------------------------------------------- masters
@router.get("/products")
async def products(req: Request, q: str = ""):
    u, fac, _ = ctx(req, "view")
    with closing(conn()) as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM fg_products WHERE factory_id=? ORDER BY code", (fac,))]
        types = [dict(r) for r in c.execute("SELECT code,name FROM fg_product_types WHERE factory_id=? ORDER BY code", (fac,))]
    if q:
        ql = q.lower()
        rows = [r for r in rows if ql in (r["code"] + " " + r["name"]).lower()]
    return {"rows": rows, "types": types}


@router.post("/products")
async def product_save(req: Request):
    u, fac, _ = ctx(req, "master")
    b = await req.json()
    code = (b.get("code") or "").strip()
    if not code:
        raise HTTPException(400, {"msg": "code required"})
    with closing(conn()) as c:
        vals = (nice_name(b.get("name") or ""), (b.get("type_id") or "").strip(), (b.get("packaging") or "").strip(),
                _num(b.get("weight")), int(_num(b.get("shelf_life_days"))), (b.get("owner") or "").strip(),
                1 if b.get("active", True) else 0, now())
        if c.execute("SELECT 1 FROM fg_products WHERE factory_id=? AND code=?", (fac, code)).fetchone():
            c.execute("""UPDATE fg_products SET name=?,type_id=?,packaging=?,weight=?,shelf_life_days=?,owner=?,active=?,
                         updated_at=? WHERE factory_id=? AND code=?""", vals + (fac, code))
        else:
            c.execute("""INSERT INTO fg_products(name,type_id,packaging,weight,shelf_life_days,owner,active,updated_at,
                         factory_id,code) VALUES(?,?,?,?,?,?,?,?,?,?)""", vals + (fac, code))
        try:
            _fill_names(c, fac)     # b572: slips saved while this product had no name get it now
        except Exception:
            pass
        c.commit()
    return {"ok": True}


@router.get("/customers")
async def customers(req: Request):
    u, fac, _ = ctx(req, "view")
    with closing(conn()) as c:
        return {"rows": [dict(r) for r in c.execute("SELECT * FROM fg_customers WHERE factory_id=? ORDER BY code", (fac,))]}


CUST_DETAIL = ("contact", "phone", "address", "note")


@router.post("/customers")
async def customer_save(req: Request):
    """Checker PC / admin: add or edit a customer (b575: + contact, phone, address, note; who / when)."""
    u, fac, _ = ctx(req, "master")
    b = await req.json()
    code = (b.get("code") or "").strip().upper()
    name = (b.get("name") or "").strip()
    if not code:
        raise HTTPException(400, {"msg": "ใส่รหัสลูกค้า (code required)"})
    if not name:
        raise HTTPException(400, {"msg": "ใส่ชื่อลูกค้า (name required)"})
    who, t = _who(u), now()
    det = {k: (str(b.get(k) or "")).strip()[:300] for k in CUST_DETAIL if k in b}
    with closing(conn()) as c:
        old = c.execute("SELECT id, name FROM fg_customers WHERE factory_id=? AND code=?", (fac, code)).fetchone()
        if old and b.get("new"):          # "Add customer" with a code already in use: never overwrite that customer
            raise HTTPException(409, {"msg": f"รหัส {code} มีแล้ว ({old['name']}) — ใช้รหัสอื่น (code already used)"})
        if old:
            # saving a customer the loader added = checked by the checker PC (the "from loader" mark goes)
            sets = ["name=?", "active=?", "updated_by=?", "updated_at=?",
                    "src=CASE WHEN src='loader' THEN 'checked' ELSE src END"] + [f"{k}=?" for k in det]
            c.execute(f"UPDATE fg_customers SET {','.join(sets)} WHERE id=?",
                      [name, 1 if b.get("active", True) else 0, who, t] + list(det.values()) + [old["id"]])
        else:
            cols = ["factory_id", "code", "name", "active", "src", "created_by", "created_at"] + list(det)
            c.execute(f"INSERT INTO fg_customers({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                      [fac, code, name, 1, "master", who, t] + list(det.values()))
        _log(c, fac, "customer", 0, "edit" if old else "add", f"{code} · {name}", who)
        c.commit()
    return {"ok": True, "code": code}


def _cust_code(c, fac, name):
    """b575: a code for a customer added by the loader — like the existing ones (AS0, AS1, BF0 …):
    the first two A–Z letters of the name + the first free number; CU0, CU1 … for a Thai-only name."""
    letters = re.sub(r"[^A-Z]", "", (name or "").upper())
    pre = letters[:2] if len(letters) >= 2 else "CU"
    used = {r["code"] for r in c.execute("SELECT code FROM fg_customers WHERE factory_id=? AND code LIKE ?", (fac, pre + "%"))}
    i = 0
    while f"{pre}{i}" in used:
        i += 1
    return f"{pre}{i}"


@router.post("/customers/quick")
async def customer_quick(req: Request):
    """b575: the FG issuer (loader) adds a customer while scanning: name only (code optional, else made
    for it). A name already in the list (same letters, any case / spacing) gives back that customer
    instead of a duplicate. Marked src='loader' so the checker PC can review it in Customers."""
    u, fac, _ = ctx(req, "view")
    if not ({"issue", "master"} & caps_of(u)):
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์ (no permission)"})
    b = await req.json()
    name = re.sub(r"\s+", " ", (b.get("name") or "").strip())[:120]
    code = (b.get("code") or "").strip().upper()[:20]
    if len(name) < 2:
        raise HTTPException(400, {"msg": "ใส่ชื่อลูกค้า (type the customer name)"})
    key = lambda v: re.sub(r"\s+", "", (v or "").lower())
    with closing(conn()) as c:
        for r in c.execute("SELECT code,name,active FROM fg_customers WHERE factory_id=?", (fac,)).fetchall():
            if key(r["name"]) == key(name) or (code and r["code"].upper() == code):
                if not r["active"]:
                    c.execute("UPDATE fg_customers SET active=1 WHERE factory_id=? AND code=?", (fac, r["code"]))
                    c.commit()
                return {"ok": True, "code": r["code"], "name": r["name"], "existing": True}
        code = code or _cust_code(c, fac, name)
        who = _who(u)
        c.execute("""INSERT INTO fg_customers(factory_id,code,name,active,src,created_by,created_at)
                     VALUES(?,?,?,1,'loader',?,?)""", (fac, code, name, who, now()))
        _log(c, fac, "customer", 0, "add", f"{code} · {name} (added while loading)", who)
        c.commit()
    return {"ok": True, "code": code, "name": name, "existing": False}


@router.get("/people")
async def people(req: Request):
    u, fac, _ = ctx(req, "view")
    with closing(conn()) as c:
        return {"rows": [dict(r) for r in c.execute("SELECT * FROM fg_people WHERE factory_id=? ORDER BY kind,name", (fac,))]}


@router.post("/people")
async def people_save(req: Request):
    u, fac, _ = ctx(req, "master")
    b = await req.json()
    kind, name = b.get("kind"), (b.get("name") or "").strip()
    if kind not in ("checker", "leader") or not name:
        raise HTTPException(400, {"msg": "kind and name required"})
    with closing(conn()) as c:
        if c.execute("SELECT 1 FROM fg_people WHERE factory_id=? AND kind=? AND name=?", (fac, kind, name)).fetchone():
            c.execute("UPDATE fg_people SET active=? WHERE factory_id=? AND kind=? AND name=?",
                      (1 if b.get("active", True) else 0, fac, kind, name))
        else:
            c.execute("INSERT INTO fg_people(factory_id,kind,name,active) VALUES(?,?,?,1)", (fac, kind, name))
        c.commit()
    return {"ok": True}


# ---------------------------------------------------------------- users
@router.get("/users")
async def users(req: Request):
    u, fac, _ = ctx(req, "admin")
    with closing(conn()) as c:
        rows = [dict(r) for r in c.execute(
            "SELECT id,username,name,role,COALESCE(fg_role,'') fg_role,COALESCE(fg_roles,'') fg_roles,"
            "COALESCE(fg_default,'') fg_default,COALESCE(fg_only,0) fg_only,COALESCE(fg_packsup,0) fg_packsup,factory_id,active "
            "FROM users WHERE active=1 AND COALESCE(can_login,1)=1 AND (factory_id=? OR COALESCE(factory_id,0)=0) "
            "ORDER BY (COALESCE(fg_role,'')=''), name", (fac,))]
    return {"users": rows, "roles": FG_ROLES}


@router.get("/users/{uid}")
async def user_get(req: Request, uid: int):
    """FG role of one account — used by CMMS › Manage › Users."""
    u, fac, _ = ctx(req, "admin")
    with closing(conn()) as c:
        r = c.execute("SELECT COALESCE(fg_role,'') fg_role, COALESCE(fg_roles,'') fg_roles, COALESCE(fg_default,'') fg_default,"
                      " COALESCE(fg_only,0) fg_only, COALESCE(fg_pages,'') fg_pages, role FROM users WHERE id=?", (uid,)).fetchone()
    if not r:
        raise HTTPException(404, {"msg": "not found"})
    d = dict(r)
    d["fg_roles"] = _clean_roles(d["fg_roles"] or d["fg_role"])
    d["fg_pages"] = _clean_pages(d["fg_pages"])
    d["view_pages"] = list(VIEW_PAGES)
    return d


@router.post("/users/{uid}")
async def user_set(req: Request, uid: int):
    u, fac, _ = ctx(req, "admin")
    b = await req.json()
    rs = _clean_roles(b["fg_roles"] if "fg_roles" in b else (b.get("fg_role") or ""))
    only = 1 if (b.get("fg_only") and rs) else 0
    dflt = (b.get("fg_default") or "").strip()
    if dflt not in rs and not (dflt == "cmms" and not only):
        dflt = rs[0] if (rs and only) else ("cmms" if not only else "")
    with closing(conn()) as c:
        c.execute("UPDATE users SET fg_role=?, fg_roles=?, fg_default=?, fg_only=? WHERE id=?",
                  (rs[0] if rs else "", ",".join(rs), dflt if rs else "", only, uid))
        if "packsup" in b:
            c.execute("UPDATE users SET fg_packsup=? WHERE id=?", (1 if b.get("packsup") else 0, uid))
        if "fg_pages" in b or "viewer" not in rs:      # b570: the Viewer's pages (cleared when the tick is off)
            c.execute("UPDATE users SET fg_pages=? WHERE id=?",
                      (",".join(_clean_pages(b.get("fg_pages"))) if "viewer" in rs else "", uid))
        c.commit()
    return {"ok": True, "fg_roles": rs, "fg_default": dflt}


@router.post("/users")
async def user_new(req: Request):
    """New FG-only login (goes straight to the FG app). CMMS role 'operator', no CMMS menu."""
    u, fac, _ = ctx(req, "admin")
    b = await req.json()
    un, name, pw = (b.get("username") or "").strip(), (b.get("name") or "").strip(), b.get("password") or ""
    rs = _clean_roles(b.get("fg_roles") or b.get("fg_role") or "")
    r = rs[0] if rs else ""
    if not un or not name or len(pw) < 4 or not rs:
        raise HTTPException(400, {"msg": "username, name, password (4+ chars) and FG role are required"})
    with closing(conn()) as c:
        if c.execute("SELECT 1 FROM users WHERE username=?", (un,)).fetchone():
            raise HTTPException(400, {"msg": "ชื่อผู้ใช้นี้มีแล้ว (username already exists)"})
        uid = c.insert_id("""INSERT INTO users(username,password,name,role,active,factory_id,department,photo,can_login)
                             VALUES(?,?,?,'operator',1,?,'WRH','',1)""", (un, hash_pw(pw), name, fac))
        c.execute("UPDATE users SET fg_role=?, fg_roles=?, fg_default=?, fg_only=1 WHERE id=?", (r, ",".join(rs), r, uid))
        c.commit()
    return {"ok": True, "id": uid}


@router.post("/import-access")
async def import_access_now(req: Request):
    """Admin button: load the Access history (fg_import/*.csv.gz next to run.py) into this plant.
    Safe to press again — only rows with new Access IDs are added."""
    import asyncio
    from .config import BASE
    u, fac, _ = ctx(req, "admin")
    folder = os.path.join(BASE, "fg_import")
    data = read_csv_folder(folder)
    if not data.get("tbl_Receive_Product") and not data.get("tbl_Product"):
        raise HTTPException(404, {"msg": f"ไม่พบไฟล์ใน fg_import (no export files found in {folder})"})

    def run():
        with closing(conn()) as c:
            n = import_access(c, fac, data)
            n["pallet slips"] = access_to_slips(c, fac, _who(u))   # b488: QR slip per received Access pallet
            c.commit()
            return n
    n = await asyncio.to_thread(run)
    return {"ok": True, "added": n}


@router.post("/import-accdb")
async def import_accdb_upload(req: Request, name: str = ""):
    """b499 (admin, while FG is still on Access): upload the Access file itself and load it.

    Body = the file's bytes. Accepts:
      * .accdb / .mdb  — read directly (server needs pyodbc + Microsoft Access Database Engine)
      * .zip           — the Access tables exported as CSV (tbl_Product.csv, tbl_Receive_Product.csv …)
    Rows are keyed on the Access ID, so uploading again only adds what is new."""
    import asyncio, tempfile, zipfile, io, gzip, shutil
    u, fac, _ = ctx(req, "admin")
    body = await req.body()
    if not body:
        raise HTTPException(400, {"msg": "ไม่มีไฟล์ (no file received)"})
    ext = os.path.splitext(name or "")[1].lower()
    tmp = tempfile.mkdtemp(prefix="fgacc_")
    try:
        if ext in (".accdb", ".mdb"):
            path = os.path.join(tmp, "upload" + ext)
            with open(path, "wb") as f:
                f.write(body)
            try:
                data = await asyncio.to_thread(read_accdb, path)
            except ImportError:
                raise HTTPException(400, {"msg": "เซิร์ฟเวอร์อ่านไฟล์ Access ไม่ได้ — ต้องติดตั้ง pyodbc + Microsoft Access Database Engine "
                                                 "(server cannot read .accdb: install pyodbc and the Access Database Engine), "
                                                 "or upload a .zip of the tables exported as CSV"})
            except Exception as e:
                raise HTTPException(400, {"msg": f"อ่านไฟล์ Access ไม่ได้ (cannot read the Access file): {e}. "
                                                 "Check the Microsoft Access Database Engine (same 64/32-bit as Python) is installed, "
                                                 "or upload a .zip of CSV exports instead."})
        elif ext == ".zip" or body[:2] == b"PK":
            try:
                zf = zipfile.ZipFile(io.BytesIO(body))
            except zipfile.BadZipFile:
                raise HTTPException(400, {"msg": "ไฟล์ zip เสีย (bad zip file)"})
            for m in zf.namelist():
                b = os.path.basename(m)
                if b.endswith((".csv", ".csv.gz")):
                    with zf.open(m) as src, open(os.path.join(tmp, b), "wb") as dst:
                        shutil.copyfileobj(src, dst)
            data = read_csv_folder(tmp)
        else:
            raise HTTPException(400, {"msg": "ใช้ไฟล์ .accdb / .mdb หรือ .zip (use an .accdb, .mdb or .zip file)"})
        if not data.get("tbl_Receive_Product") and not data.get("tbl_Product"):
            raise HTTPException(400, {"msg": "ไม่พบตาราง tbl_Product / tbl_Receive_Product ในไฟล์ (FG Access tables not found)"})

        def run():
            with closing(conn()) as c:
                n = import_access(c, fac, data)
                n["pallet slips"] = access_to_slips(c, fac, _who(u))
                _log(c, fac, "import", 0, "access_upload", f"{name}: " + ", ".join(f"{k} +{v}" for k, v in n.items()), _who(u))
                c.commit()
                return n
        n = await asyncio.to_thread(run)
        return {"ok": True, "added": n, "read": {k: len(v) for k, v in data.items()}}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ================================================================ Access import
ACCESS_TABLES = ("tbl_ProductType", "tbl_Product", "tbl_Customer", "tbl_Checker", "tbl_EMPshift",
                 "tbl_Receive_Product", "tbl_Release_Product")


def _open_csv(p):
    import gzip
    op = gzip.open if p.lower().endswith(".gz") else open
    for enc in ("utf-8-sig", "cp874"):            # Access 'Export Text' on a Thai PC writes cp874 (TIS-620)
        try:
            with op(p, "rt", encoding=enc, newline="") as f:
                return list(csv.DictReader(f))
        except UnicodeDecodeError:
            continue
    with op(p, "rt", encoding="utf-8", errors="replace", newline="") as f:
        return list(csv.DictReader(f))


def read_csv_folder(folder):
    """b502: every *.csv / *.csv.gz / *.txt in the folder = one Access table (file name = table name)."""
    out = {}
    if not os.path.isdir(folder):
        return out
    for fn in sorted(os.listdir(folder)):
        low = fn.lower()
        for ext in (".csv.gz", ".csv", ".txt"):
            if low.endswith(ext):
                t = fn[: -len(ext)]
                if t and t not in out:
                    out[t] = _open_csv(os.path.join(folder, fn))
                break
    return out


def read_accdb(path):
    """Read the Access file directly (Windows, Microsoft Access Database Engine + pyodbc)."""
    import pyodbc
    cn = pyodbc.connect(r"DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=" + path + ";")
    out = {}
    cur = cn.cursor()
    names = [r.table_name for r in cur.tables(tableType="TABLE") if not r.table_name.startswith(("MSys", "~"))]  # b502: all tables
    for t in names:
        cur.execute(f"SELECT * FROM [{t}]")
        cols = [d[0] for d in cur.description]
        rows = []
        for r in cur.fetchall():
            rows.append({k: ("" if v is None else (v.strftime("%Y-%m-%d %H:%M:%S") if hasattr(v, "strftime") else str(v)))
                         for k, v in zip(cols, r)})
        out[t] = rows
    cn.close()
    return out


def _d(s):
    s = (s or "").strip()
    if not s:
        return ""
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        y = int(m.group(1))
        return (f"{y - 543:04d}" + s[4:10]) if y > 2400 else s[:10]     # b502: Thai Buddhist year (2569 -> 2026)
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})", s)          # mdb-export default m/d/yy
    if m:
        y = int(m.group(3))
        y = y + 2000 if y < 100 else (y - 543 if y > 2400 else y)
        return f"{y:04d}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    return s[:10]


def _t(s):
    m = re.search(r"(\d{1,2}):(\d{2})", s or "")
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else ""


def import_access(c, fac, data, log=print):
    ensure(c)
    n = {}
    for r in data.get("tbl_ProductType", []):
        c.execute("INSERT OR REPLACE INTO fg_product_types(factory_id,code,name) VALUES(?,?,?)",
                  (fac, r["ProductTpyeID"], r["ProducttypeName"]))
    n["types"] = len(data.get("tbl_ProductType", []))
    k = 0
    for r in data.get("tbl_Product", []):
        if not r.get("ProductID"):
            continue
        if c.execute("SELECT 1 FROM fg_products WHERE factory_id=? AND code=?", (fac, r["ProductID"])).fetchone():
            continue                                   # never overwrite a product edited in the app
        c.execute("""INSERT INTO fg_products(factory_id,code,name,type_id,packaging,weight,shelf_life_days,owner,active,updated_at)
                     VALUES(?,?,?,?,?,?,?,?,?,?)""",
                  (fac, r["ProductID"], r.get("ProductName", ""), r.get("ProductTpyeID", ""), r.get("PackagingName", ""),
                   _num(r.get("Weight")), int(_num(r.get("Shelflife"))), r.get("Owner", ""),
                   0 if str(r.get("Status", "1")).strip().lower() in ("0", "false") else 1, now()))
        k += 1
    n["products"] = k
    k = 0
    for r in data.get("tbl_Customer", []):
        if r.get("CustomerID") and not c.execute("SELECT 1 FROM fg_customers WHERE factory_id=? AND code=?", (fac, r["CustomerID"])).fetchone():
            c.execute("INSERT INTO fg_customers(factory_id,code,name,active) VALUES(?,?,?,1)", (fac, r["CustomerID"], r.get("CustomerName", "")))
            k += 1
    n["customers"] = k
    for kind, t, col in (("checker", "tbl_Checker", "CName"), ("leader", "tbl_EMPshift", "EmpShiftLeader")):
        for r in data.get(t, []):
            if (r.get(col) or "").strip():
                c.execute("INSERT OR IGNORE INTO fg_people(factory_id,kind,name,active) VALUES(?,?,?,1)", (fac, kind, r[col].strip()))
    wt = {r["code"]: _num(r["weight"]) for r in c.execute("SELECT code,weight FROM fg_products WHERE factory_id=?", (fac,))}
    have = {r[0] for r in c.execute("SELECT access_id FROM fg_receive WHERE factory_id=? AND src='access'", (fac,))}
    k = 0
    for r in data.get("tbl_Receive_Product", []):
        aid = int(_num(r.get("ID")))
        if aid in have:
            continue
        q = _num(r.get("Qty"))
        w = wt.get(r.get("ProductID"), 0)
        c.execute("""INSERT INTO fg_receive(factory_id,src,access_id,lot_no,product_id,product_name,qty,unit,weight_unit,total_kg,
                     net_weight,receive_date,receive_time,receive_man,receive_type,get_type,location,memo,target_weight,
                     recv_by,recv_at,status,checker,checked_at,log)
                     VALUES(?,'access',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'confirmed','Access',?,?)""",
                  (fac, aid, r.get("LotNo", ""), r.get("ProductID", ""), r.get("ProductName", ""), q, r.get("Unit", ""),
                   w, q * w, r.get("NetWeight", ""), _d(r.get("ReceiveDate")) or _d(r.get("Log")), _t(r.get("ReceiveTime")),
                   r.get("ReceiveMan", ""), r.get("ReceiveType", "") or "FG", r.get("GetType", ""), r.get("Location", ""),
                   r.get("Memo", ""), _num(r.get("TargetWeight")), r.get("User", ""), r.get("Log", ""), r.get("Log", ""),
                   r.get("Log", "")))
        k += 1
    n["receive"] = k
    have = {r[0] for r in c.execute("SELECT access_id FROM fg_release WHERE factory_id=? AND src='access'", (fac,))}
    k = 0
    for r in data.get("tbl_Release_Product", []):
        aid = int(_num(r.get("ID")))
        if aid in have:
            continue
        q = _num(r.get("Qty"))
        tw = _num(r.get("TotalWeight")) or q * wt.get(r.get("ProductID"), 0)
        c.execute("""INSERT INTO fg_release(factory_id,src,access_id,release_no,lot_no,product_id,product_name,packaging,qty,unit,
                     total_kg,release_date,release_time,release_end,release_man,customer_id,release_type,memo,plate,
                     issue_by,issue_at,status,checker,checked_at,log)
                     VALUES(?,'access',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'confirmed','Access',?,?)""",
                  (fac, aid, r.get("ReleaseNo", ""), r.get("LotNo", ""), r.get("ProductID", ""), r.get("ProductName", ""),
                   r.get("PackagingName", ""), q, r.get("Unit", ""), tw, _d(r.get("ReleaseDate")) or _d(r.get("Log")),
                   _t(r.get("ReleaseTime")), _t(r.get("ReleaseEndtime")), r.get("ReleaseMan", ""), r.get("CustomerID", ""),
                   r.get("ReleaseType", ""), r.get("Memo", ""), r.get("LicencePlate", ""), r.get("User", ""),
                   r.get("Log", ""), r.get("Log", ""), r.get("Log", "")))
        k += 1
    n["release"] = k
    with closing(aconn()) as a:                 # b543: the raw copy goes to its own file
        n["archive (all tables)"] = archive_access(a, fac, data)
        a.commit()
    c.commit()
    log(f"[fg] Access import into plant {fac}: " + ", ".join(f"{a} +{b}" for a, b in n.items()))
    return n


_DATE_COLS = ("ReceiveDate", "ReleaseDate", "Date", "LogDate", "Log", "CreateDate", "UpdateDate", "DocDate")


def _sort_key(r):
    """Newest-first ordering for the archive viewer: a date column if the table has one, else the ID."""
    for k in _DATE_COLS:
        v = _d(r.get(k) or "")
        if v:
            return v + " " + _t(r.get("ReceiveTime") or r.get("ReleaseTime") or r.get("Time") or "") + f" {int(_num(r.get('ID'))):012d}"
    i = r.get("ID") or r.get("Id") or r.get("id")
    return f"{int(_num(i)):012d}" if i not in (None, "") and str(i).strip().lstrip("-").isdigit() else ""


def archive_access(c, fac, data):
    """b502: keep EVERY row of EVERY Access table, all columns, so no old data is lost — even the
    tables and columns the FG app does not use. Keyed on the Access ID (or the row itself when a
    table has no ID), so importing again only adds new rows."""
    import hashlib
    t0, added = now(), 0
    for t, rows in data.items():
        for i, r in enumerate(rows):
            js = json.dumps(r, ensure_ascii=False, sort_keys=True)
            idv = r.get("ID") if "ID" in r else (r.get("Id") if "Id" in r else r.get("id"))
            key = ("id:" + str(idv).strip()) if idv not in (None, "") else ("h:" + hashlib.sha1(js.encode("utf-8")).hexdigest())
            cur = c.execute("INSERT OR IGNORE INTO fg_access_raw(factory_id,tbl,row_key,sort_key,data,imported_at) VALUES(?,?,?,?,?,?)",
                            (fac, t, key, _sort_key(r), js, t0))
            added += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
    return added


@router.get("/access-archive")
async def access_archive_tables(req: Request):
    u, fac, _ = ctx(req, "admin")
    with closing(aconn()) as c:
        rows = [dict(r) for r in c.execute(
            "SELECT tbl, COUNT(*) n, MAX(imported_at) last FROM fg_access_raw WHERE factory_id=? GROUP BY tbl ORDER BY tbl", (fac,))]
    return {"tables": rows}


@router.get("/access-archive/rows")
async def access_archive_rows(req: Request, tbl: str, q: str = "", page: int = 1, size: int = 200, all: int = 0):
    """Rows of one archived Access table, newest first."""
    u, fac, _ = ctx(req, "admin")
    conds, args = ["factory_id=?", "tbl=?"], [fac, tbl]
    if q:
        conds.append("data LIKE ?")
        args.append("%" + q + "%")
    w = " AND ".join(conds)
    size = 100000 if all else max(20, min(int(size or 200), 1000))
    page = max(1, int(page or 1))
    with closing(aconn()) as c:
        total = c.execute(f"SELECT COUNT(*) FROM fg_access_raw WHERE {w}", tuple(args)).fetchone()[0]
        rows = [json.loads(r["data"]) for r in c.execute(
            f"SELECT data FROM fg_access_raw WHERE {w} ORDER BY sort_key DESC, id DESC LIMIT {size} OFFSET {(page - 1) * size}", tuple(args))]
    cols = []
    for r in rows[:500]:
        for k in r:
            if k not in cols:
                cols.append(k)
    return {"rows": rows, "cols": cols, "total": total, "page": page, "size": size}


# ================================================================ dashboard (Warehouse home)
@router.get("/dashboard")
async def dashboard(req: Request, days: int = 30):
    """Numbers for the Warehouse home: stock now, and receive / release over the chosen period.
    Works on the imported Access history and the app's own records alike."""
    u, fac, _ = ctx_read(req, "home")
    days = days if days in (1, 7, 30, 90, 365) else 30
    d2 = _today()
    d1 = (datetime.date.today() - datetime.timedelta(days=days - 1)).isoformat()
    monthly = days == 365
    with closing(conn()) as c:
        prods = {r["code"]: dict(r) for r in c.execute("SELECT code,name,type_id,owner,weight FROM fg_products WHERE factory_id=?", (fac,))}
        types = {r["code"]: r["name"] for r in c.execute("SELECT code,name FROM fg_product_types WHERE factory_id=?", (fac,))}
        first = {(r["p"], r["l"]): r["d"] for r in c.execute(
            "SELECT product_id p, lot_no l, MIN(receive_date) d FROM fg_receive WHERE factory_id=? AND status='confirmed' GROUP BY 1,2", (fac,))}
        names = {r["product_id"]: r["n"] for r in c.execute(
            "SELECT product_id, MAX(product_name) n FROM fg_receive WHERE factory_id=? GROUP BY 1", (fac,))}
        # ---- stock now
        st = {"bags": 0, "kg": 0, "lots": 0}
        by_type, by_group, by_prod = {}, {}, {}
        ages = [["0–30", 0], ["31–90", 0], ["91–180", 0], ["181–365", 0], ["> 365", 0]]
        today = datetime.date.today()
        for b in lot_balances(c, fac):
            bal = (b["rq"] or 0) - (b["sq"] or 0)
            if bal <= 0:
                continue
            p = prods.get(b["p"]) or {}
            kg = bal * _num(p.get("weight"))
            st["bags"] += bal
            st["kg"] += kg
            st["lots"] += 1
            t = types.get(p.get("type_id"), p.get("type_id") or "อื่นๆ")
            by_type[t] = by_type.get(t, 0) + kg
            g = group_of(p.get("owner")) or "Other"
            by_group[g] = by_group.get(g, 0) + kg
            k = b["p"]
            e = by_prod.setdefault(k, {"code": k, "name": p.get("name") or names.get(k, ""), "kg": 0, "bags": 0, "lots": 0})
            e["kg"] += kg
            e["bags"] += bal
            e["lots"] += 1
            born = mfg_from_lot(b["l"]) or (first.get((b["p"], b["l"])) or "")[:10]
            try:
                a = (today - datetime.date.fromisoformat(born)).days
            except ValueError:
                a = None
            if a is not None:
                i = 0 if a <= 30 else 1 if a <= 90 else 2 if a <= 180 else 3 if a <= 365 else 4
                ages[i][1] += kg
        # ---- period
        key = (lambda d: d[:7]) if monthly else (lambda d: d[:10])
        series = {}
        if monthly:
            y, m = today.year, today.month
            for _ in range(12):
                series[f"{y:04d}-{m:02d}"] = {"in": 0, "out": 0}
                m -= 1
                if m == 0:
                    y, m = y - 1, 12
        else:
            for i in range(days):
                series[(today - datetime.timedelta(days=i)).isoformat()] = {"in": 0, "out": 0}
        tin = tout = 0
        for r in c.execute("SELECT receive_date d, SUM(total_kg) kg FROM fg_receive WHERE factory_id=? AND status='confirmed' "
                           "AND receive_date>=? AND receive_date<=? GROUP BY 1", (fac, d1 if not monthly else min(series)[:7] + "-01", d2 + " 23:59:59")):
            k = key(r["d"] or "")
            if k in series:
                series[k]["in"] += r["kg"] or 0
                tin += r["kg"] or 0
        rtypes, custs = {}, {}
        for r in c.execute("SELECT release_date d, release_type t, customer_id cu, SUM(total_kg) kg FROM fg_release WHERE factory_id=? "
                           "AND status='confirmed' AND release_date>=? AND release_date<=? GROUP BY 1,2,3",
                           (fac, d1 if not monthly else min(series)[:7] + "-01", d2 + " 23:59:59")):
            k = key(r["d"] or "")
            if k not in series:
                continue
            kg = r["kg"] or 0
            series[k]["out"] += kg
            tout += kg
            rtypes[r["t"] or "-"] = rtypes.get(r["t"] or "-", 0) + kg
            custs[r["cu"] or "-"] = custs.get(r["cu"] or "-", 0) + kg
        cname = {r["code"]: r["name"] for r in c.execute("SELECT code,name FROM fg_customers WHERE factory_id=?", (fac,))}
        q = lambda sql: c.execute(sql, (fac,)).fetchone()[0]
        waiting = {"recv": q("SELECT COUNT(*) FROM fg_receive WHERE factory_id=? AND status='waiting'"),
                   "issue": q("SELECT COUNT(*) FROM fg_release WHERE factory_id=? AND status='waiting'"),
                   "pack": q("SELECT COUNT(*) FROM fg_packing WHERE factory_id=? AND status='packed' AND pc_status='pending'")}
        last = c.execute("SELECT MAX(receive_date) FROM fg_receive WHERE factory_id=? AND status='confirmed'", (fac,)).fetchone()[0]
    srt = lambda d: sorted(([k, v] for k, v in d.items()), key=lambda x: -x[1])
    return {"days": days, "d1": d1, "d2": d2, "monthly": monthly, "stock": st,
            "by_type": srt(by_type), "by_group": srt(by_group), "ages": ages,
            "top_products": sorted(by_prod.values(), key=lambda x: -x["kg"])[:10],
            "series": [{"k": k, **v} for k, v in sorted(series.items())],
            "period": {"in_kg": tin, "out_kg": tout}, "release_types": srt(rtypes),
            "top_customers": [{"code": k, "name": cname.get(k, ""), "kg": v} for k, v in srt(custs)[:10]],
            "waiting": waiting, "last_receive": (last or "")[:10]}


# ================================================================ plants (app screen)
@router.get("/plants")
async def plants(req: Request):
    """Plants and whether FG Stock is used there — drives the app screen."""
    u = user_from(req)
    with closing(conn()) as c:
        rows = [dict(r) for r in c.execute("SELECT id,code,name FROM factories ORDER BY id")]
        for r in rows:
            r["fg"] = plant_on(c, r["id"])
    return {"plants": rows}


@router.post("/plants")
async def plants_set(req: Request):
    u = user_from(req)
    if u.get("role") != "admin":
        raise HTTPException(403, {"msg": "admin only"})
    b = await req.json()
    fid = int(b.get("factory_id") or 0)
    with closing(conn()) as c:
        if not c.execute("SELECT 1 FROM factories WHERE id=?", (fid,)).fetchone():
            raise HTTPException(404, {"msg": "unknown plant"})
        c.execute("DELETE FROM fg_plants WHERE factory_id=?", (fid,))
        c.execute("INSERT INTO fg_plants(factory_id,enabled) VALUES(?,?)", (fid, 1 if b.get("enabled") else 0))
        c.commit()
    return {"ok": True}


# ================================================================ type-ahead suggestions
@router.get("/suggest")
async def suggest(req: Request, q: str = "", kind: str = "all", product: str = ""):
    """Drop-down suggestions while typing: products (code + name) and lot numbers."""
    u, fac, _ = ctx(req, "view")
    q = (q or "").strip()
    if len(q) < 1 and not (kind == "lot" and product):
        return {"items": []}
    like = "%" + q + "%"
    out, lots = [], []
    per = 7 if kind == "all" else 14
    with closing(conn()) as c:
        if kind in ("all", "product"):
            for r in c.execute("""SELECT code, name FROM fg_products WHERE factory_id=? AND (code LIKE ? OR name LIKE ?)
                                  ORDER BY CASE WHEN code LIKE ? THEN 0 ELSE 1 END, active DESC, code LIMIT ?""",
                               (fac, like, like, q + "%", per)):
                out.append({"v": r["code"], "t": r["code"], "s": r["name"], "k": "product"})
        if kind in ("all", "lot"):
            args = [fac, like]
            pc = ""
            if product:
                pc = " AND product_id=?"
                args.append(product)
            for r in c.execute(f"""SELECT lot_no, MAX(product_name) n, MAX(receive_date) d FROM fg_receive WHERE factory_id=? AND lot_no LIKE ?{pc}
                                   GROUP BY lot_no ORDER BY MAX(receive_date) DESC LIMIT ?""", tuple(args + [per])):
                lots.append({"v": r["lot_no"], "t": r["lot_no"], "s": "Lot · " + (r["n"] or "") + (" · " + r["d"][:10] if r["d"] else ""), "k": "lot"})
        if kind == "packlot":      # b568: lots that have pallet slips (Lot dashboard)
            for r in c.execute("""SELECT lot_no, MAX(product_name) n, MAX(packed_at) d, COUNT(*) k FROM fg_packing WHERE factory_id=?
                                   AND src='slip' AND status<>'cancelled' AND lot_no LIKE ? GROUP BY lot_no ORDER BY MAX(packed_at) DESC LIMIT 14""",
                               (fac, like)):
                lots.append({"v": r["lot_no"], "t": r["lot_no"], "s": f'{r["n"] or ""} · {r["k"]} slips · {(r["d"] or "")[:10]}', "k": "lot"})
    # a lot number starts with digits (YYMMDD…) — show lots first when the typing looks like one
    return {"items": lots + out if q[:1].isdigit() else out + lots}


# ---------------------------------------------------------------- Finish lot (b524)
def _lot_machines(c, fac, product, lot, run):
    """Machines that packed this lot in this run: slips, last no., finished or still packing."""
    fin = {r["machine"]: dict(r) for r in c.execute(
        "SELECT machine,finished_at,finished_by FROM fg_lot_mc WHERE factory_id=? AND product_code=? AND lot_no=? AND run=?",
        (fac, product, lot, run))}
    out = []
    for r in c.execute("""SELECT pack_machine m, COUNT(*) n, MAX(slip_no) last, MAX(packed_at) at FROM fg_packing
            WHERE factory_id=? AND product_code=? AND lot_no=? AND COALESCE(lot_run,1)=? AND status<>'cancelled'
            AND COALESCE(pack_machine,'')<>'' GROUP BY pack_machine ORDER BY pack_machine""", (fac, product, lot, run)):
        f = fin.get(r["m"])
        out.append({"machine": r["m"], "slips": r["n"], "last": r["last"], "at": r["at"],
                    "finished": bool(f), "finished_at": f["finished_at"] if f else "", "finished_by": f["finished_by"] if f else ""})
    return out


def _lot_row(c, fac, product, lot, run):
    if not c.execute("SELECT 1 FROM fg_lot WHERE factory_id=? AND product_code=? AND lot_no=? AND run=?", (fac, product, lot, run)).fetchone():
        c.execute("INSERT INTO fg_lot(factory_id,product_code,lot_no,run,status,created_at) VALUES(?,?,?,?,'open',?)",
                  (fac, product, lot, run, now()))


@router.post("/lot-finish")
async def lot_finish(req: Request):
    """Finish a lot on one or more packing machines. Only when no machine is still packing it
    does the answer to "will you come back to pack this lot?" matter: yes = paused (numbers
    continue next time), no = closed."""
    u, fac, _ = ctx(req, "pack")
    b = await req.json()
    product, lot = (b.get("product_code") or "").strip(), (b.get("lot_no") or "").strip().upper()
    mcs = [str(m).strip() for m in (b.get("machines") or []) if str(m).strip()]
    if not product or not lot or not mcs:
        raise HTTPException(400, {"msg": "product, lot and machine required"})
    who, t = _who(u), now()
    with closing(conn()) as c:
        st = _lot_run(c, fac, product, lot)
        run = st["run"]
        still = [m["machine"] for m in _lot_machines(c, fac, product, lot, run) if not m["finished"] and m["machine"] not in mcs]
        if not still and b.get("come_back") is None:
            raise HTTPException(400, {"msg": "come_back required", "need_come_back": True})
        _lot_row(c, fac, product, lot, run)
        for m in mcs:
            c.execute("""INSERT INTO fg_lot_mc(factory_id,product_code,lot_no,run,machine,finished_at,finished_by) VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(factory_id,product_code,lot_no,run,machine) DO UPDATE SET finished_at=excluded.finished_at, finished_by=excluded.finished_by""",
                      (fac, product, lot, run, m, t, who))
        last = _next_slip(c, fac, product, lot, run) - 1
        status = "open"
        if not still:
            status = "paused" if b.get("come_back") else "closed"
            c.execute("UPDATE fg_lot SET status=?, last_slip=?, finished_at=?, finished_by=? WHERE factory_id=? AND product_code=? AND lot_no=? AND run=?",
                      (status, last, t, who, fac, product, lot, run))
        _log(c, fac, "packing", 0, "lot_finish",
             f"{lot} · {', '.join(mcs)} · #{last}" + (f" (run {run})" if run > 1 else "") +
             {"open": f" · still packing: {', '.join(still)}", "paused": " · will come back", "closed": " · lot closed"}[status], who)
        c.commit()
    if status in ("paused", "closed"):     # b552: lot finished -> PDF + Excel kept on the server
        _thr.Thread(target=_finish_files, args=(fac, product, lot, who), daemon=True).start()
    return {"ok": True, "status": status, "still": still, "last_slip": last, "run": run}


@router.post("/lot-reopen")
async def lot_reopen(req: Request):
    """A closed lot is packed again: mode 'continue' = same run, numbers go on from the last slip;
    mode 'new' = new run, slips start from #1 (QR/pkey carry the run, so nothing repeats)."""
    u, fac, _ = ctx(req, "pack")
    b = await req.json()
    product, lot = (b.get("product_code") or "").strip(), (b.get("lot_no") or "").strip().upper()
    mode = b.get("mode")
    if not product or not lot or mode not in ("continue", "new"):
        raise HTTPException(400, {"msg": "product, lot and mode required"})
    who = _who(u)
    with closing(conn()) as c:
        st = _lot_run(c, fac, product, lot)
        run = st["run"]
        if mode == "continue":
            c.execute("UPDATE fg_lot SET status='open' WHERE factory_id=? AND product_code=? AND lot_no=? AND run=?", (fac, product, lot, run))
            c.execute("DELETE FROM fg_lot_mc WHERE factory_id=? AND product_code=? AND lot_no=? AND run=?", (fac, product, lot, run))
        else:
            run += 1
            _lot_row(c, fac, product, lot, run)
        _log(c, fac, "packing", 0, "lot_reopen", f"{lot} · {'continue' if mode == 'continue' else 'new run ' + str(run)}", who)
        c.commit()
        return {"ok": True, "run": run, "next": _next_slip(c, fac, product, lot, run)}


# ---------------------------------------------------------------- Shift packing report (b532)
SHIFTS = {"m": ("เช้า", "Morning", "08:00", "16:00", 0), "a": ("บ่าย", "Afternoon", "16:00", "00:00", 0),
          "n": ("ดึก", "Night", "00:00", "08:00", 1)}
COMPANY_TH = {"PC": "บริษัท บลูฟาโล่ เพ็ทแคร์ จำกัด", "BFL": "บริษัท บลูฟาโล่ จำกัด", "FP": "บริษัท บลูฟาโล่ ฟู้ด โปรดักส์ จำกัด"}
PACK_REPORT_CODES = {"PC": os.environ.get("PACK_REPORT_CODE_PC", "F-WI07-PRD03-01 Rev.00"),
                     "BFL": os.environ.get("PACK_REPORT_CODE_BFL", "F-WI06-PRD04-01 Rev.05"),
                     "FP": os.environ.get("PACK_REPORT_CODE_FP", "")}


def _shift_window(d, sh):
    """Production day d runs 08:00 d -> 08:00 d+1: morning 08-16, afternoon 16-24, night 00-08 (of d+1)."""
    day = datetime.date.fromisoformat(d)
    if sh == "m":
        a, b = datetime.datetime.combine(day, datetime.time(8)), datetime.datetime.combine(day, datetime.time(16))
    elif sh == "a":
        a = datetime.datetime.combine(day, datetime.time(16))
        b = a + datetime.timedelta(hours=8)
    else:
        a = datetime.datetime.combine(day + datetime.timedelta(days=1), datetime.time(0))
        b = a + datetime.timedelta(hours=8)
    f = "%Y-%m-%d %H:%M:%S"
    return a.strftime(f), b.strftime(f), a


ROWS_PER_PAGE = 20


def _store_short(t):
    t = (t or "").strip().lower()
    return {"finished goods": "FG", "semi": "SEMI", "wip": "WIP"}.get(t, t.upper())


def _mc_short(m):
    x = re.search(r"pack\s*(\d+)", m or "", re.I)
    return f"PACK{x.group(1)}" if x else (m or "")


def _lot_pages(items):
    """One lot -> pages of 20 rows (b538 layout, form F-WI07-PRD03-01): product name, formula
    code, lot, date and shift in the header; packaging, kg per bag, storage and machine once on
    the first row; the pallet slip no. and its bags on every row. No MFG / EXP on the report."""
    p = items[0]
    common = {0: {"pk": p.get("packaging") or "", "kg": _num(p.get("weight_unit")) or "",
                  "st": _store_short(p.get("pack_type")), "rm": _mc_short(p.get("pack_machine"))}}
    pages = [items[i:i + ROWS_PER_PAGE] for i in range(0, len(items), ROWS_PER_PAGE)] or [[]]
    return pages, common


def _shift_rows(fac, d, sh, lot=""):
    t1, t2, start = _shift_window(d, sh)
    q = """SELECT * FROM fg_packing WHERE factory_id=? AND pc_status='approved' AND status<>'cancelled'
           AND pc_at>=? AND pc_at<?""" + (" AND lot_no=?" if lot else "") + """
           ORDER BY lot_no, product_code, COALESCE(lot_run,1), slip_no, CAST(pallet_no AS INTEGER), id"""
    with closing(conn()) as c:
        f = c.execute("SELECT code FROM factories WHERE id=?", (fac,)).fetchone()
        rows = [dict(r) for r in c.execute(q, (fac, t1, t2) + ((lot,) if lot else ()))]
        # b540: เวลาบรรจุ (packing time) — start = when the slip was first printed,
        # stop = when the pack checker's scan read its code
        for r in rows:
            a = c.execute("SELECT MIN(printed_at) FROM fg_print_log WHERE factory_id=? AND packing_id=? AND printed_at<>''",
                          (fac, r["id"])).fetchone()[0] or r.get("printed_at") or ""
            z = c.execute("SELECT MIN(created_at) FROM fg_log WHERE factory_id=? AND kind='packing' AND ref_id=? AND action='checker_scanned'",
                          (fac, r["id"])).fetchone()[0] or r.get("pc_at") or ""
            r["t_start"], r["t_stop"] = (a or "")[11:16], (z or "")[11:16]
            r["_stop_full"] = z or ""
        # b624: pallet 2, 3 … of the same lot on the same packing machine start when the pallet
        # before it was finished (its checker scan); the first pallet keeps its print time
        prev = {}
        for r in (rows if str(d) >= B624_FROM else []):     # older reports stay as they were
            k = (r["lot_no"], r["product_code"], r.get("lot_run") or 1, (r.get("pack_machine") or "").strip())
            p = prev.get(k)
            if p and p <= (r["_stop_full"] or "9"):
                r["t_start"] = p[11:16]
            if r["_stop_full"]:
                prev[k] = r["_stop_full"]
    groups = {}
    for r in rows:
        groups.setdefault((r["lot_no"], r["product_code"]), []).append(r)
    return (f["code"] if f else ""), start, rows, groups


B624_FROM = "2026-12-04"   # b624 start-time chain + head name: production days from this date on


def _lot_head(items, d=""):
    """b624: หัวหน้าหน่วยงานบรรจุ — the name(s) typed on the lot's pallet slips (ผู้แพค), in order."""
    out = []
    if str(d) < B624_FROM:
        return ""
    for s in items:
        n = (s.get("staff_name") or "").strip()
        if n and n not in out:
            out.append(n)
    return ", ".join(out[:3])


def _pkg_list(v):
    """b567: "PK090300010,PK090300011" / "a, b" -> "PK090300010, PK090300011" (max 10 codes)."""
    return ", ".join([x.strip() for x in str(v or "").replace(";", ",").split(",") if x.strip().strip("-–— ")][:10])[:400]


def _lot_pkg(items):
    """b567: the packaging codes saved on the lot's slips (from Master Data when the slip was made)."""
    seen = []
    for s in items:
        for x in str(s.get("pkg_code") or "").split(","):
            x = x.strip()
            if x.strip("-–— ") and x not in seen:
                seen.append(x)
    return seen[:10]


def _shift_packs(fac, d, sh):
    """b542: packaging numbers typed for each lot of a shift (column 2, one per row)."""
    with closing(conn()) as c:
        return {r["lot_no"]: [x.strip() for x in (r["packs"] or "").split(",") if x.strip()]
                for r in c.execute("SELECT lot_no,packs FROM fg_shift_pack WHERE factory_id=? AND d=? AND shift=?", (fac, d, sh))}


def _shift_build(fac, d, sh, lot=""):
    """Packing report (paper form "รายงานการบรรจุอาหารสัตว์"): a separate report for EACH lot
    packed in the shift — from the pallet slips the PACKING CHECKER passed. Common data once,
    one pallet per row, 20 rows a page (more pallets -> more pages). Start / stop time, clean
    check and tank are left empty to be filled by hand. Returns (xlsx bytes, file name, stats)."""
    from io import BytesIO
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, Side
    from .config import STATIC
    fcode, start, rows, groups = _shift_rows(fac, d, sh, lot)
    PK = _shift_packs(fac, d, sh)
    name_th, name_en, h1, h2, _x = SHIFTS[sh]
    thin, med = Side(style="thin", color="000000"), Side(style="medium", color="000000")
    B = Border(left=thin, right=thin, top=thin, bottom=thin)
    F = lambda sz=11, b=False: Font(name="Angsana New", size=sz + 4, bold=b)
    C = Alignment(horizontal="center", vertical="center", wrap_text=True)
    Lf = Alignment(horizontal="left", vertical="center", wrap_text=False)
    logo = _fac_logo_file(fcode, f"{d} 08:00")      # b625
    COLS = "ABCDEFGHIJK"
    W = [8, 38, 16, 12, 9, 10, 10, 8, 8, 10, 20]   # b549: No. + storage narrower, packaging wider
    HEAD = {"A": "ลำดับที่", "B": "ลักษณะบรรจุภัณฑ์", "C": "ตรวจสอบความ\nสะอาดก่อนบรรจุ", "D": "น้ำหนัก/ถุง\n(กิโลกรัม)",
            "E": "ถังบรรจุ", "F": "พาเลทที่", "G": "จำนวนถุง\n/พาเลท", "J": "สถานที่จัดเก็บ", "K": "หมายเหตุ"}
    KEY = {"pk": 1, "kg": 3, "st": 9, "rm": 10}

    def page(ws, items, common, pno, pcount, first_no, lot_items, notes=None):
        for i, w in enumerate(W):
            ws.column_dimensions[COLS[i]].width = w
        p0 = lot_items[0] if lot_items else {}
        try:
            from openpyxl.drawing.image import Image as XImg
            im = XImg(os.path.join(STATIC, logo))
            im.height, im.width = 72, int(72 * im.width / im.height)
            ws.add_image(im, "A1")
        except Exception:
            pass
        ws.merge_cells("C1:H1"); ws["C1"] = COMPANY_TH.get(fcode, "บริษัท บลูฟาโล่")
        ws.merge_cells("C2:H2"); ws["C2"] = "รายงานการบรรจุอาหารสัตว์"
        for a in ("C1", "C2"):
            ws[a].font, ws[a].alignment = F(15, True), C
        ws.merge_cells("I1:K1"); ws["I1"] = PACK_REPORT_CODES.get(fcode, "")   # b549: 3 columns — J got narrower
        ws["I1"].font, ws["I1"].alignment = F(10), Alignment(horizontal="right")
        ws["K2"] = f"หน้า {pno}/{pcount}" if pcount > 1 else ""
        ws["K2"].font, ws["K2"].alignment = F(10), Alignment(horizontal="right")
        # b539: product name + FG code in the middle of the page; lot / date / shift on the right
        ws.merge_cells("B3:H3"); ws["B3"] = "ชื่ออาหาร   " + (p0.get("product_name") or "")
        ws.merge_cells("B4:H4"); ws["B4"] = "รหัสสูตรอาหาร   " + (p0.get("product_code") or "")
        ws.merge_cells("I3:K3"); ws["I3"] = "Lot No.  " + (p0.get("lot_no") or "")
        ws.merge_cells("I4:K4"); ws["I4"] = f"วันที่ {start.strftime('%d/%m/%Y')}   กะ {h1}-{h2}"
        for a, sz in (("B3", 14), ("B4", 14), ("I3", 13), ("I4", 11)):
            ws[a].font = F(sz, True)
            ws[a].alignment = Alignment(horizontal="center" if a[0] == "B" else "left", vertical="center", shrink_to_fit=True)
        ws.row_dimensions[3].height = ws.row_dimensions[4].height = 24
        for r in (5, 6):
            for col in COLS:
                x = ws[f"{col}{r}"]
                x.font, x.alignment = F(11, True), C
                x.border = Border(left=thin, right=thin, top=med if r == 5 else thin, bottom=thin)
        for col, t in HEAD.items():
            ws.merge_cells(f"{col}5:{col}6"); ws[f"{col}5"] = t
        ws.merge_cells("H5:I5"); ws["H5"] = "เวลาบรรจุ"; ws["H6"] = "เริ่ม"; ws["I6"] = "หยุด"
        ws.row_dimensions[5].height = ws.row_dimensions[6].height = 30
        for i in range(ROWS_PER_PAGE):
            rr = 7 + i
            vals = [""] * 11
            vals[0] = first_no + i
            for k, v in common.get(i, {}).items():
                vals[KEY[k]] = v
            pk = PK.get(f'{p0.get("lot_no") or ""}|{p0.get("product_code") or ""}') or PK.get(p0.get("lot_no") or "") or _lot_pkg(lot_items)
            if pk:
                vals[1] = pk[first_no - 1 + i] if first_no - 1 + i < len(pk) else ""
            nt = (notes or {}).get(first_no - 1 + i)        # b553: deleted slip -> remark
            if nt:
                vals[10] = (str(vals[10]) + " · " if vals[10] else "") + nt
            if i < len(items):
                s_ = items[i]
                run = int(s_.get("lot_run") or 1)
                vals[2] = "✓"
                vals[5] = str(s_["pallet_no"]) + (f" (R{run})" if run > 1 else "")
                vals[6] = _num(s_["qty"]) or ""
                vals[7], vals[8] = s_.get("t_start") or "", s_.get("t_stop") or ""
            for j, col in enumerate(COLS):
                x = ws[f"{col}{rr}"]
                x.value = vals[j]
                x.font = F(12, False)
                x.alignment = Alignment(horizontal="left" if j == 1 else "center", vertical="center", shrink_to_fit=True)
                x.border = B
            ws.row_dimensions[rr].height = 21
        fr = 7 + ROWS_PER_PAGE
        ws.merge_cells(f"A{fr}:B{fr}")
        ws[f"A{fr}"] = "หมายเหตุ : / สะอาด   x ไม่สะอาด   ⊗ แก้ไขแล้ว ตรวจซ้ำสะอาด"
        ws[f"A{fr}"].font = F(10)
        ws[f"A{fr}"].alignment = Alignment(horizontal="left", vertical="center", shrink_to_fit=True)
        last = pno == pcount
        kg = sum(_num(s_["total_weight"]) or _num(s_["qty"]) * _num(s_["weight_unit"]) for s_ in lot_items)
        bags = sum(_num(s_["qty"]) for s_ in lot_items)
        # b549: total bags, left of the total weight
        ws[f"C{fr}"] = "จำนวนถุงรวม"
        ws[f"D{fr}"] = bags if last else "ต่อหน้าถัดไป"
        ws[f"E{fr}"] = "ถุง" if last else ""
        for col in "CDE":
            x = ws[f"{col}{fr}"]
            x.font, x.alignment = F(12, True), Alignment(horizontal="center", vertical="center", shrink_to_fit=True)
            x.border = Border(left=med if col == "C" else None, right=med if col == "E" else None, top=med, bottom=med)
        ws[f"D{fr}"].number_format = "#,##0"
        ws.merge_cells(f"F{fr}:G{fr}"); ws[f"F{fr}"] = "ยอดบรรจุรวม"
        ws.merge_cells(f"H{fr}:I{fr}"); ws[f"H{fr}"] = kg if last else "ต่อหน้าถัดไป"
        ws[f"J{fr}"] = "Kg." if last else ""
        for col in "FGHI":
            x = ws[f"{col}{fr}"]
            x.font, x.alignment = F(12, True), C
            x.border = Border(left=med if col == "F" else None, right=med if col == "I" else None, top=med, bottom=med)
        ws[f"H{fr}"].number_format = "#,##0"
        ws[f"J{fr}"].font = F(12, True)
        ws.row_dimensions[fr].height = 22
        sg = fr + 3
        hd = _lot_head(lot_items, d)
        for a, b_ in ((f"A{sg}:D{sg}", f"( {hd} )" if hd else "(........................................)"), (f"A{sg+1}:D{sg+1}", "หัวหน้าหน่วยงานบรรจุ"),
                      (f"H{sg}:K{sg}", "(........................................)"), (f"H{sg+1}:K{sg+1}", "ผู้ตรวจสอบ")):
            ws.merge_cells(a)
            c0 = a.split(":")[0]
            ws[c0] = b_
            ws[c0].font, ws[c0].alignment = F(11), C
        ws.page_setup.paperSize = ws.PAPERSIZE_A4
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = ws.page_setup.fitToHeight = 1
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.print_options.horizontalCentered = ws.print_options.verticalCentered = True
        ws.page_margins.left = ws.page_margins.right = 0.25
        ws.page_margins.top = ws.page_margins.bottom = 0.3

    wb = Workbook()
    wb.remove(wb.active)
    used = set()
    for (lot_no, _pc), items in groups.items():
        pages, common = _lot_pages(items)
        notes = _void_notes(items, _voids_for(fac, d, sh, lot_no, _pc))
        for n, pg_items in enumerate(pages, 1):
            nm = re.sub(r"[\\/*?:\[\]]", "-", lot_no)[:24] or "lot"
            if len(pages) > 1:
                nm = f"{nm} ({n})"
            base, k = nm, 2
            while nm in used:
                nm = f"{base[:22]}_{k}"; k += 1
            used.add(nm)
            page(wb.create_sheet(nm), pg_items, common, n, len(pages), (n - 1) * ROWS_PER_PAGE + 1, items, notes)
    if not groups:
        ws = wb.create_sheet("ไม่มีข้อมูล")
        page(ws, [], {0: {"pk": "— ไม่มีพาเลทที่ผ่าน Checker แพคกิ้งในกะนี้ —"}}, 1, 1, 1, [])
    buf = BytesIO()
    wb.save(buf)
    fname = f"packing-{fcode}-{d}-{name_en.lower()}" + (f"-{re.sub(r'[^0-9A-Za-z-]', '', lot)}" if lot else "") + ".xlsx"
    stats = {"lots": len(groups), "pallets": len(rows), "bags": sum(_num(r["qty"]) for r in rows),
             "kg": sum(_num(r["total_weight"]) or _num(r["qty"]) * _num(r["weight_unit"]) for r in rows)}
    return buf.getvalue(), fname, stats


XLSX_MT = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/shift-report")
async def shift_report(req: Request, d: str = "", shift: str = "m", lot: str = ""):
    """Download a shift report made now (live data)."""
    from fastapi import Response
    u, fac, _ = ctx(req, "view")
    if not ({"pack", "packcheck", "admin", "check"} & can_set(roles_of(u))):
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์ (no permission)"})
    d = (d or _today())[:10]
    sh = shift if shift in SHIFTS else "m"
    data, fname, _ = await asyncio.to_thread(_shift_build, fac, d, sh, lot.strip())
    return Response(data, media_type=XLSX_MT, headers={"Content-Disposition": f'attachment; filename="{fname}"'})


# ---- b534: every shift's report is made by itself at the end of the shift and kept ----
SHIFT_GRACE_MIN = int(os.environ.get("FG_SHIFT_GRACE_MIN", "10"))   # wait for late scans before filing


def _shift_dir(fcode):
    from .config import REPORTS
    p = os.path.join(REPORTS, "FG-shift", fcode or "X")
    os.makedirs(p, exist_ok=True)
    return p


def _shift_file(fac, d, sh, who="auto"):
    """Make (or re-make) one shift report, save the file, record it. Returns the record id."""
    data, fname, st = _shift_build(fac, d, sh)
    with closing(conn()) as c:
        f = c.execute("SELECT code FROM factories WHERE id=?", (fac,)).fetchone()
        path = os.path.join(_shift_dir(f["code"] if f else ""), fname)
        with open(path, "wb") as fh:
            fh.write(data)
        c.execute("""INSERT INTO fg_shift_reports(factory_id,d,shift,file,lots,pallets,bags,kg,made_at,made_by,fmt)
            VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(factory_id,d,shift) DO UPDATE SET file=excluded.file,lots=excluded.lots,
            pallets=excluded.pallets,bags=excluded.bags,kg=excluded.kg,made_at=excluded.made_at,made_by=excluded.made_by,fmt=excluded.fmt""",
                  (fac, d, sh, path, st["lots"], st["pallets"], st["bags"], st["kg"], now(), who, REPORT_FMT))
        c.commit()
        return c.execute("SELECT id FROM fg_shift_reports WHERE factory_id=? AND d=? AND shift=?", (fac, d, sh)).fetchone()["id"]


REPORT_FMT = 5      # b538: bump when the report layout changes -> kept reports are made again in the new layout


def _shift_auto():
    """File every shift that has ended (+ grace) in the last 3 days and is not filed yet —
    so shifts that ended while the server was off are filed when it comes back."""
    nowt = datetime.datetime.now()
    with closing(conn()) as c:
        facs = [r["id"] for r in c.execute("SELECT id FROM factories")]
        done = {(r["factory_id"], r["d"], r["shift"]) for r in c.execute(
            "SELECT factory_id,d,shift FROM fg_shift_reports WHERE d>=?", ((nowt - datetime.timedelta(days=4)).date().isoformat(),))}
        first = c.execute("SELECT MIN(created_at) FROM fg_log WHERE action='checker_scanned'").fetchone()[0]
    made = 0
    with closing(conn()) as c:      # b538: reports kept in an older layout are made again in the new one
        old = [(r["factory_id"], r["d"], r["shift"]) for r in c.execute(
            "SELECT factory_id,d,shift FROM fg_shift_reports WHERE COALESCE(fmt,1)<?", (REPORT_FMT,))]
    for fac_, d_, sh_ in old:
        try:
            _shift_file(fac_, d_, sh_, "auto")
            made += 1
        except Exception as e:
            print(f"[fg] remake {fac_} {d_} {sh_} failed: {e}")
    if not first:
        return made
    for back in range(3, -1, -1):
        d = (nowt.date() - datetime.timedelta(days=back)).isoformat()
        for sh in ("m", "a", "n"):
            t1, t2, _s = _shift_window(d, sh)
            end = datetime.datetime.strptime(t2, "%Y-%m-%d %H:%M:%S")
            if end + datetime.timedelta(minutes=SHIFT_GRACE_MIN) > nowt or t2 < first:
                continue
            for fac in facs:
                if (fac, d, sh) in done:
                    continue
                try:
                    _shift_file(fac, d, sh)
                    made += 1
                except Exception as e:
                    print(f"[fg] shift report {fac} {d} {sh} failed: {e}")
    return made


_SHIFT_SCHED = {"on": False}


@router.on_event("startup")
async def _shift_sched():
    if os.environ.get("FG_SHIFT_AUTO", "1") == "0" or _SHIFT_SCHED["on"]:
        return
    _SHIFT_SCHED["on"] = True          # one loop per server, even if startup runs twice

    async def loop():
        await asyncio.sleep(20)
        while True:
            try:
                n = await asyncio.to_thread(_shift_auto)
                if n:
                    print(f"[fg] filed {n} shift report(s)")
            except Exception as e:
                print(f"[fg] shift scheduler error: {e}")
            await asyncio.sleep(120)
    asyncio.create_task(loop())


def _report_data(fac, d, sh, lot=""):
    """b536/b552: the shift report as data (per lot + FG code, pages of 20)."""
    fcode, start, rows, groups = _shift_rows(fac, d, sh, lot)
    PK = _shift_packs(fac, d, sh)
    th, en, h1, h2, _x = SHIFTS[sh]
    lots = []
    for (lot_no, pc), items in groups.items():
        pages, common = _lot_pages(items)
        lots.append({"lot_no": lot_no, "product_code": pc, "packs": PK.get(f"{lot_no}|{pc}") or PK.get(lot_no, []) or _lot_pkg(items), "product_name": items[0].get("product_name") or "",
                     "common": common, "rows_per_page": ROWS_PER_PAGE,
                     "pages": [[{"pallet_no": s["pallet_no"], "lot_run": s.get("lot_run") or 1, "qty": _num(s["qty"]),
                                "t_start": s.get("t_start") or "", "t_stop": s.get("t_stop") or ""} for s in pg] for pg in pages],
                     "head": _lot_head(items, d),
                     "pallets": len(items), "bags": sum(_num(s["qty"]) for s in items),
                     "kg": sum(_num(s["total_weight"]) or _num(s["qty"]) * _num(s["weight_unit"]) for s in items),
                     "notes": {str(k): v for k, v in _void_notes(items, _voids_for(fac, d, sh, lot_no, pc)).items()}})   # b553
    return {"company": COMPANY_TH.get(fcode, "บริษัท บลูฟาโล่"), "form": PACK_REPORT_CODES.get(fcode, ""), "fcode": fcode,
            "date": start.strftime("%d/%m/%Y"), "shift_th": th, "shift_en": en, "h1": h1, "h2": h2, "lots": lots}


@router.get("/shift-report-data")
async def shift_report_data(req: Request, d: str = "", shift: str = "m", lot: str = ""):
    """b536: the same shift report as data (per lot, pages of 20) — for printing from the page."""
    u, fac, _ = ctx(req, "view")
    if not ({"pack", "packcheck", "admin", "check"} & can_set(roles_of(u))):
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์ (no permission)"})
    d = (d or _today())[:10]
    sh = shift if shift in SHIFTS else "m"
    return await asyncio.to_thread(_report_data, fac, d, sh, lot.strip())


@router.post("/shift-packs")
async def shift_packs_save(req: Request):
    """b542: save the packaging numbers of each lot (kept in the database for every PC and the
    Excel), then make the shift's kept report again so its Excel carries them."""
    u, fac, _ = ctx(req, "view")
    if not ({"pack", "packcheck", "admin"} & can_set(roles_of(u))):
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์ (no permission)"})
    b = await req.json()
    d, sh = (b.get("d") or _today())[:10], b.get("shift") if b.get("shift") in SHIFTS else "m"
    items = b.get("lots") or []
    with closing(conn()) as c:
        for it in items:
            lot_no = (it.get("lot_no") or "").strip()
            if lot_no and (it.get("product_code") or "").strip():   # b549: numbers kept per lot + FG code
                lot_no = f'{lot_no}|{it["product_code"].strip()}'
            packs = ", ".join(x.strip() for x in str(it.get("packs") or "").split(",") if x.strip())[:4000]
            if not lot_no:
                continue
            c.execute("""INSERT INTO fg_shift_pack(factory_id,d,shift,lot_no,packs,updated_at,updated_by) VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(factory_id,d,shift,lot_no) DO UPDATE SET packs=excluded.packs,updated_at=excluded.updated_at,updated_by=excluded.updated_by""",
                      (fac, d, sh, lot_no, packs, now(), _who(u)))
        c.commit()
        kept = c.execute("SELECT 1 FROM fg_shift_reports WHERE factory_id=? AND d=? AND shift=?", (fac, d, sh)).fetchone()
    if kept:
        await asyncio.to_thread(_shift_file, fac, d, sh, _who(u))
    return {"ok": True}


@router.get("/shift-reports")
async def shift_reports(req: Request, d1: str = "", d2: str = ""):
    u, fac, _ = ctx(req, "view")
    if not ({"pack", "packcheck", "admin", "check"} & can_set(roles_of(u))):
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์ (no permission)"})
    d2 = (d2 or _today())[:10]
    d1 = (d1 or (datetime.date.fromisoformat(d2) - datetime.timedelta(days=13)).isoformat())[:10]
    with closing(conn()) as c:
        rows = [dict(r) for r in c.execute(
            """SELECT id,d,shift,lots,pallets,bags,kg,made_at,made_by FROM fg_shift_reports WHERE factory_id=? AND d>=? AND d<=?
               ORDER BY d DESC, CASE shift WHEN 'n' THEN 3 WHEN 'a' THEN 2 ELSE 1 END DESC""", (fac, d1, d2))]
    return {"rows": rows, "d1": d1, "d2": d2}


# ════════ b562 — Packing dashboard (pallet slips passed by the packing checker) ════════
# Production day d = 08:00 d -> 08:00 d+1, shifts as SHIFTS / _shift_window (same as the shift report):
# a pallet counts in the shift when the packing checker passed it (pc_at), status not cancelled.
def _pd_prod_day(t=None):
    t = t or datetime.datetime.now()
    return (t.date() - datetime.timedelta(days=1) if t.hour < 8 else t.date()).isoformat()


# b673: FG and SEMI apart — the type picked on the slip (Finished Goods / Semi / WIP). An empty
# type (old slips) counts as FG. The headline totals are FG; SEMI (+ WIP) is shown on its own.
FG_SQL = "LOWER(TRIM(COALESCE(pack_type,''))) IN ('','finished goods','fg')"


def _ptype(t):
    return _store_short(t) or "FG"


def _pd_shift(c, fac, d, sh, mc, nowt):
    t1, t2, _s = _shift_window(d, sh)
    state = "future" if nowt < t1 else ("running" if nowt < t2 else "done")
    mq, ma = (" AND pack_machine=?", (mc,)) if mc else ("", ())
    rows = [dict(r) for r in c.execute(
        """SELECT product_code, lot_no, product_name, weight_unit, qty, total_weight, pack_machine, pc_at, pack_type
           FROM fg_packing WHERE factory_id=? AND src<>'access' AND pc_status='approved' AND status<>'cancelled'
           AND pc_at>=? AND pc_at<?""" + mq, (fac, t1, t2) + ma)]
    lots = {}
    for r in rows:
        ty = _ptype(r["pack_type"])
        g = lots.setdefault((r["product_code"], r["lot_no"], ty), {
            "code": r["product_code"], "lot": r["lot_no"], "name": r["product_name"], "kgb": _num(r["weight_unit"]), "t": ty,
            "pallets": 0, "bags": 0.0, "kg": 0.0, "mc": [], "first": r["pc_at"], "last": r["pc_at"]})
        g["pallets"] += 1
        g["bags"] += _num(r["qty"])
        g["kg"] += _num(r["total_weight"])
        if r["pack_machine"] and r["pack_machine"] not in g["mc"]:
            g["mc"].append(r["pack_machine"])
        g["first"], g["last"] = min(g["first"], r["pc_at"]), max(g["last"], r["pc_at"])
    waiting = c.execute("""SELECT COUNT(*) FROM fg_packing WHERE factory_id=? AND src<>'access' AND status<>'cancelled' AND pc_status='pending'
                           AND packed_at>=? AND packed_at<?""" + mq, (fac, t1, t2) + ma).fetchone()[0]
    rejected = c.execute("""SELECT COUNT(*) FROM fg_packing WHERE factory_id=? AND fg_reject_at>=? AND fg_reject_at<?""" + mq,
                         (fac, t1, t2) + ma).fetchone()[0]
    blocked = c.execute("""SELECT COUNT(*) FROM fg_log l LEFT JOIN fg_packing p ON p.id=l.ref_id
                           WHERE l.factory_id=? AND l.kind='packing' AND l.action='checker_blocked'
                           AND l.created_at>=? AND l.created_at<?""" + (" AND p.pack_machine=?" if mc else ""),
                        (fac, t1, t2) + ma).fetchone()[0]
    part = lambda fg_: {"pallets": sum(g["pallets"] for g in lots.values() if (g["t"] == "FG") == fg_),
                        "bags": sum(g["bags"] for g in lots.values() if (g["t"] == "FG") == fg_),
                        "kg": round(sum(g["kg"] for g in lots.values() if (g["t"] == "FG") == fg_), 2)}
    return {"state": state, "from": t1[:16], "to": t2[:16], "pallets": len(rows),
            "fg": part(True), "so": part(False),          # b673: FG / SEMI (+WIP) apart
            "bags": sum(g["bags"] for g in lots.values()), "kg": round(sum(g["kg"] for g in lots.values()), 2),
            "lots": sorted(lots.values(), key=lambda g: g["first"]), "waiting": waiting, "rejected": rejected, "blocked": blocked}


def _pd_first(t, today):
    try:
        return _pd_prod_day(datetime.datetime.strptime((t or "")[:16], "%Y-%m-%d %H:%M"))
    except ValueError:
        return today


@router.get("/lot-dash")
async def lot_dash(req: Request, lot: str = ""):
    """b568: Lot dashboard — every pallet slip of one lot (cancelled left out): totals, bags per packing
    machine, per product × machine, pack check / FG state. Without a lot: the recent lots to pick from."""
    u, fac, _ = ctx(req, "view")
    lt = (lot or "").strip().upper()
    with closing(conn()) as c:
        recent = [dict(r) for r in c.execute(
            """SELECT lot_no, MAX(packed_at) last, COUNT(*) n FROM fg_packing WHERE factory_id=? AND src='slip' AND status<>'cancelled'
               GROUP BY lot_no ORDER BY last DESC LIMIT 12""", (fac,))]
        rows = []
        if lt:
            rows = [dict(r) for r in c.execute(
                """SELECT id,lot_no,product_code,product_name,pallet_no,lot_run,qty,total_weight,weight_unit,pack_machine,pd_line,
                          staff_name,pc_status,pc_at,status,packed_at,pkg_code FROM fg_packing
                   WHERE factory_id=? AND lot_no=? AND src='slip' AND status<>'cancelled'
                   ORDER BY product_code, COALESCE(lot_run,1), slip_no, id""", (fac, lt))]
    return {"lot": lt, "rows": rows, "recent": recent}


@router.get("/lot-dash/lots")
async def lot_dash_lots(req: Request):
    """b570: every lot that has pallet slips (cancelled left out), newest first — the Lot dashboard's lot
    drop-down loads this once and filters it in the browser while typing."""
    u, fac, _ = ctx(req, "view")

    def _work():
        with closing(conn()) as c:
            return [{"lot": r["lot_no"], "code": r["pc"] or "", "name": r["pn"] or "", "last": (r["last"] or "")[:16],
                     "n": r["n"], "bags": r["bags"] or 0} for r in c.execute(
                """SELECT lot_no, MAX(product_code) pc, MAX(product_name) pn, MAX(packed_at) last, COUNT(*) n, SUM(qty) bags
                   FROM fg_packing WHERE factory_id=? AND src='slip' AND status<>'cancelled' AND COALESCE(lot_no,'')<>''
                   GROUP BY lot_no ORDER BY last DESC""", (fac,))]
    return {"lots": await asyncio.to_thread(_work)}


@router.get("/lot-dash/month")
async def lot_dash_month(req: Request, ym: str = ""):
    """b578: Lot dashboard main list — every lot of one month as rows (one row per lot + product).
    The month is the lot number's own date (YYMMDD… -> 20YY-MM-DD); a lot number that does not start with a
    date falls back to the day it was first packed. Also returns every month that has lots (for the picker)."""
    u, fac, _ = ctx(req, "view")

    def _d(lot, first):
        m = re.match(r"(\d{2})(\d{2})(\d{2})", lot or "")
        if m:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if 1 <= mo <= 12 and 1 <= d <= 31:
                return f"20{y:02d}-{mo:02d}-{d:02d}"
        return (first or "")[:10]

    def _work():
        with closing(conn()) as c:
            rows = c.execute("""SELECT lot_no, product_code pc, MAX(product_name) pn, COUNT(*) n, SUM(qty) bags,
                       SUM(total_weight) kg, GROUP_CONCAT(DISTINCT pack_machine) mcs, GROUP_CONCAT(DISTINCT pd_line) lines,
                       MAX(pkg_code) pkg, SUM(pc_status='approved') pcok, SUM(COALESCE(pc_status,'pending')='pending') pcw,
                       SUM(pc_status='rejected') pcr, SUM(status='moved_to_fg') fgok, SUM(status='rejected_by_fg') fgr,
                       MIN(packed_at) first, MAX(packed_at) last, MAX(weight_unit) kgb,
                       SUM(CASE WHEN NOT """ + FG_SQL + """ THEN 1 ELSE 0 END) so_n,
                       SUM(CASE WHEN NOT """ + FG_SQL + """ THEN qty ELSE 0 END) so_bags,
                       SUM(CASE WHEN NOT """ + FG_SQL + """ THEN total_weight ELSE 0 END) so_kg
                FROM fg_packing WHERE factory_id=? AND src='slip' AND status<>'cancelled' AND COALESCE(lot_no,'')<>''
                GROUP BY lot_no, product_code""", (fac,)).fetchall()
            # b681: lot state (open / paused / closed) of the newest run of each product + lot
            lst = {}
            for r in c.execute("SELECT product_code, lot_no, run, status, finished_at FROM fg_lot WHERE factory_id=? ORDER BY run",
                               (fac,)):
                lst[(r["product_code"], r["lot_no"])] = (r["status"] or "open", (r["finished_at"] or "")[:16])
        months, out = {}, []
        for r in rows:
            d = _d(r["lot_no"], r["first"])
            if not d:
                continue
            months[d[:7]] = months.get(d[:7], 0) + 1
            out.append({"date": d, "lot": r["lot_no"], "code": r["pc"] or "", "name": r["pn"] or "", "pallets": r["n"],
                        "bags": r["bags"] or 0, "kg": round(r["kg"] or 0, 1), "mc": r["mcs"] or "", "line": r["lines"] or "",
                        "pkg": r["pkg"] or "", "pcok": r["pcok"] or 0, "pcw": r["pcw"] or 0, "pcr": r["pcr"] or 0,
                        "fgok": r["fgok"] or 0, "fgr": r["fgr"] or 0, "first": (r["first"] or "")[:16], "last": (r["last"] or "")[:16],
                        # b681: for the "by lot" view
                        "kgb": _num(r["kgb"]), "so_n": r["so_n"] or 0, "so_bags": r["so_bags"] or 0, "so_kg": round(r["so_kg"] or 0, 1),
                        "lst": lst.get((r["pc"], r["lot_no"]), ("open", ""))[0], "lfin": lst.get((r["pc"], r["lot_no"]), ("open", ""))[1]})
        want = ym if re.match(r"^\d{4}-\d{2}$", ym or "") else (max(months) if months else datetime.date.today().strftime("%Y-%m"))
        sel = sorted((x for x in out if x["date"][:7] == want), key=lambda x: (x["date"], x["lot"]), reverse=True)
        return {"ym": want, "months": [{"ym": k, "n": v} for k, v in sorted(months.items())], "rows": sel}
    return await asyncio.to_thread(_work)


@router.get("/pack-dash")
async def pack_dash(req: Request, d: str = "", mc: str = ""):
    """Packing dashboard: the 3 shifts of one production day (lots, pallets, bags, kg, waiting for the
    packing checker, rejected by FG, checker blocks) + kg per shift for the 5 days up to d."""
    u, fac, _ = ctx(req, "view")
    nowdt = datetime.datetime.now()
    nowt = nowdt.strftime("%Y-%m-%d %H:%M:%S")
    today = _pd_prod_day(nowdt)
    try:
        d = datetime.date.fromisoformat((d or today)[:10]).isoformat()
    except ValueError:
        d = today
    d = min(d, today)
    mc = (mc or "").strip()

    def _work():
        with closing(conn()) as c:
            first = c.execute("SELECT MIN(pc_at) FROM fg_packing WHERE factory_id=? AND src<>'access' AND pc_at<>''", (fac,)).fetchone()[0]
            machines = [r[0] for r in c.execute(
                "SELECT DISTINCT pack_machine FROM fg_packing WHERE factory_id=? AND src NOT IN ('access','split') AND pack_machine<>'' ORDER BY 1", (fac,))]
            shifts = {sh: _pd_shift(c, fac, d, sh, mc, nowt) for sh in ("m", "a", "n")}
            trend = []
            day = datetime.date.fromisoformat(d)
            mq, ma = (" AND pack_machine=?", (mc,)) if mc else ("", ())
            for i in range(4, -1, -1):
                dd = (day - datetime.timedelta(days=i)).isoformat()
                row = {"d": dd}
                for sh in ("m", "a", "n"):
                    t1, t2, _s = _shift_window(dd, sh)
                    if nowt < t1:
                        row[sh] = row[sh + "_o"] = None
                        continue
                    # b673: FG kg on the bars; SEMI (+WIP) kg in the tooltip
                    fgk, allk = c.execute(
                        f"""SELECT COALESCE(SUM(CASE WHEN {FG_SQL} THEN total_weight END),0), COALESCE(SUM(total_weight),0)
                           FROM fg_packing WHERE factory_id=? AND src<>'access' AND pc_status='approved'
                           AND status<>'cancelled' AND pc_at>=? AND pc_at<?""" + mq, (fac, t1, t2) + ma).fetchone()
                    row[sh], row[sh + "_o"] = round(fgk or 0, 2), round((allk or 0) - (fgk or 0), 2)
                trend.append(row)
        return {"d": d, "today": today, "now": nowt[:16], "first": _pd_first(first, today),
                "machines": machines, "mc": mc, "shifts": shifts, "trend": trend}
    return await asyncio.to_thread(_work)


@router.get("/shift-reports/{rid}/file")
async def shift_report_file(req: Request, rid: int):
    from fastapi import Response
    u, fac, _ = ctx(req, "view")
    with closing(conn()) as c:
        r = c.execute("SELECT * FROM fg_shift_reports WHERE id=? AND factory_id=?", (rid, fac)).fetchone()
    if r:
        # b605: rebuild from the slips as they are now, so the download always holds what the preview shows
        try:
            await asyncio.to_thread(_shift_file, fac, r["d"], r["shift"], r["made_by"] or "auto")
            with closing(conn()) as c:
                r = c.execute("SELECT * FROM fg_shift_reports WHERE factory_id=? AND d=? AND shift=?", (fac, r["d"], r["shift"])).fetchone()
        except Exception as e:
            print(f"[fg] shift report {rid}: refresh failed, sending the stored copy: {e}")
    if not r or not os.path.exists(r["file"] or ""):
        raise HTTPException(404, {"msg": "ไม่พบไฟล์ (file not found) — กดสร้างใหม่ (make it again)"})
    with open(r["file"], "rb") as fh:
        data = fh.read()
    return Response(data, media_type=XLSX_MT, headers={"Content-Disposition": f'attachment; filename="{os.path.basename(r["file"])}"'})


@router.post("/shift-reports/remake")
async def shift_report_remake(req: Request):
    """Make a shift's report again (e.g. a pallet was scanned late) — replaces the kept file."""
    u, fac, _ = ctx(req, "view")
    if not ({"pack", "packcheck", "check", "admin"} & can_set(roles_of(u))):
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์ (no permission)"})
    b = await req.json()
    d, sh = (b.get("d") or _today())[:10], b.get("shift") if b.get("shift") in SHIFTS else "m"
    rid = await asyncio.to_thread(_shift_file, fac, d, sh, _who(u))
    return {"ok": True, "id": rid}


# ════════ b552 — PDF copies of the packing report, kept on the server ════════
# A PDF is made (only when the lot has real packaging numbers typed — not just the
# packaging type the form fills in by itself):
#   · when somebody presses Print (the page asks first if that report already has a file)
#   · when a lot is finished (+ the lot's Excel)
#   · at the end of each shift (07:59 · 15:59 · 23:59) for every lot of that shift
# The PDF is drawn by the server PC's own Edge / Chrome (headless) from the same page as
# the Print button, so Thai text looks exactly like the printed form. All files are listed
# in fg_report_files and opened from the "Report files" page.
import html as _html
import base64 as _b64
import shutil as _shutil
import subprocess as _sp
import tempfile as _tmp
import threading as _thr

_PDF_LOCK = _thr.Lock()
HOW = {"print": "พิมพ์", "finish": "จบล็อต", "shift": "สิ้นกะ"}


def _files_ensure(c):
    c.execute("""CREATE TABLE IF NOT EXISTS fg_report_files(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, d TEXT, shift TEXT, lot_no TEXT,
        product_code TEXT DEFAULT '', kind TEXT, how TEXT, path TEXT, name TEXT, size INTEGER DEFAULT 0,
        made_at TEXT DEFAULT '', made_by TEXT DEFAULT '', removed INTEGER DEFAULT 0)""")
    c.execute("CREATE INDEX IF NOT EXISTS ix_fg_rf ON fg_report_files(factory_id, d, shift, lot_no)")
    c.execute("""CREATE TABLE IF NOT EXISTS fg_shift_pdf_done(
        factory_id INTEGER, d TEXT, shift TEXT, made_at TEXT DEFAULT '', PRIMARY KEY(factory_id, d, shift))""")


def _browser():
    """Edge or Chrome on the server PC (FG_PDF_BROWSER overrides)."""
    env = os.environ.get("FG_PDF_BROWSER")
    if env and os.path.exists(env):
        return env
    pf = [os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA") if os.environ.get(k)]
    for base in pf:
        for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            p = os.path.join(base, rel)
            if os.path.exists(p):
                return p
    for n in ("msedge", "google-chrome", "chromium", "chromium-browser", "chrome"):
        p = _shutil.which(n)
        if p:
            return p
    return None


def _real_packs(o):
    """True when at least one packaging number was really typed (not only the packaging
    type, e.g. "Bag", that the form puts in row 1 by itself)."""
    dflt = str(((o.get("common") or {}).get(0) or {}).get("pk") or "").strip().lower()
    return any(str(x).strip() and str(x).strip().lower() != dflt for x in (o.get("packs") or []))


PC_BFL_LOGO_FROM = "2026-12-05 08:00"   # b625: BFLPC prints the BFL logo from this time on


def _fac_logo_file(fcode, at=""):
    """b625: FP -> its own mark (logo only, no text); PC -> the BFL logo for documents from
    5 Dec 2026 08:00 on (older ones keep the BFLPC logo); BFL -> BFL logo."""
    if fcode == "FP":
        return "fac_fp.png"
    if fcode == "PC" and (at or now()) < PC_BFL_LOGO_FROM:
        return "fac_pc.png"
    return "logo.png"


def _logo_uri(fcode, at=""):
    from .config import STATIC
    f = _fac_logo_file(fcode, at)
    try:
        with open(os.path.join(STATIC, f), "rb") as fh:
            return "data:image/png;base64," + _b64.b64encode(fh.read()).decode()
    except Exception:
        return ""


def _report_html(r, lots):
    """Same layout as the Print button in fg.html (shrPrintGo) — keep the two alike."""
    E = lambda v: _html.escape(str(v if v is not None else ""))
    n0 = lambda v: f"{(_num(v) or 0):,.2f}".rstrip("0").rstrip(".")
    _dd = (r.get("date") or "").split("/")
    lg = _logo_uri(r["fcode"], f"{_dd[2]}-{_dd[1]}-{_dd[0]} 08:00" if len(_dd) == 3 else "")
    out = []
    for o in lots:
        pk = o.get("packs") or []
        rpp = o["rows_per_page"]
        pc = len(o["pages"])
        for pno, items in enumerate(o["pages"], 1):
            tr = []
            for i in range(rpp):
                c = (o.get("common") or {}).get(i) or {}
                x = items[i] if i < len(items) else None
                no = (pno - 1) * rpp + i + 1
                pv = (pk[no - 1] if no - 1 < len(pk) else "") if pk else (c.get("pk") or "")
                run = int((x or {}).get("lot_run") or 1)
                tr.append(f"<tr><td>{no}</td><td class='l'>{E(pv)}</td><td class='tk'>{'✓' if x else ''}</td>"
                          f"<td>{n0(c['kg']) if c.get('kg') else ''}</td><td></td>"
                          f"<td>{E(x['pallet_no']) + (f' (R{run})' if run > 1 else '') if x else ''}</td><td>{n0(x['qty']) if x else ''}</td>"
                          f"<td>{E(x.get('t_start')) if x else ''}</td><td>{E(x.get('t_stop')) if x else ''}</td><td>{E(c.get('st'))}</td>"
                          f"<td class='rm'>{E(' · '.join(v for v in (c.get('rm'), (o.get('notes') or {}).get(str(no - 1))) if v))}</td></tr>")
            last = pno == pc
            out.append(f"""<section><div class="h"><img src="{lg}"><div class="t"><b>{E(r['company'])}</b><b>รายงานการบรรจุอาหารสัตว์</b></div>
      <div class="hr"><div>{E(r['form'])}</div><div>{f'หน้า {pno}/{pc}' if pc > 1 else ''}</div></div></div>
     <div class="hd"><div></div><div class="mid"><div><span class="k">ชื่ออาหาร</span> <b>{E(o['product_name'])}</b></div><div><span class="k">รหัสสูตรอาหาร</span> <b class="code">{E(o['product_code'])}</b></div></div>
      <div class="rt"><div><span class="k">Lot No.</span> <b class="lot">{E(o['lot_no'])}</b></div><div><span class="k">วันที่</span> <b>{E(r['date'])}</b> &nbsp; <span class="k">กะ</span> <b>{E(r['h1'])}-{E(r['h2'])}</b></div></div></div>
     <table class="g"><colgroup><col style="width:4%"><col style="width:30%"><col style="width:8%"><col style="width:7%"><col style="width:5%"><col style="width:6%"><col style="width:7%"><col style="width:6%"><col style="width:6%"><col style="width:7%"><col></colgroup>
      <thead><tr><th rowspan="2">ลำดับที่</th><th rowspan="2">ลักษณะบรรจุภัณฑ์</th><th rowspan="2">ตรวจสอบความสะอาด<br>ก่อนบรรจุ</th><th rowspan="2">น้ำหนัก/ถุง<br>(กิโลกรัม)</th><th rowspan="2">ถังบรรจุ</th><th rowspan="2">พาเลทที่</th><th rowspan="2">จำนวนถุง<br>/พาเลท</th><th colspan="2">เวลาบรรจุ</th><th rowspan="2">สถานที่จัดเก็บ</th><th rowspan="2">หมายเหตุ</th></tr><tr><th>เริ่ม</th><th>หยุด</th></tr></thead><tbody>{''.join(tr)}</tbody></table>
     <div class="ft"><span>หมายเหตุ : / สะอาด &nbsp; x ไม่สะอาด &nbsp; ⊗ แก้ไขแล้ว ตรวจซ้ำสะอาด</span>
      <span class="tot"><span>จำนวนถุงรวม <b>{n0(o['bags']) if last else 'ต่อหน้าถัดไป'}</b> {'ถุง' if last else ''}</span><span>ยอดบรรจุรวม <b>{n0(o['kg']) if last else 'ต่อหน้าถัดไป'}</b> {'Kg.' if last else ''}</span></span></div>
     <div class="sg"><div>{'( ' + E(o.get('head')) + ' )' if o.get('head') else '(........................................)'}<br>หัวหน้าหน่วยงานบรรจุ</div><div>(........................................)<br>ผู้ตรวจสอบ</div></div></section>""")
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
   @page{{size:A4 landscape;margin:8mm 9mm}}body{{font-family:'Sarabun','Leelawadee UI','Tahoma',sans-serif;margin:0;color:#000}}
   section{{height:193mm;display:flex;flex-direction:column;page-break-after:always;overflow:hidden}}section:last-child{{page-break-after:auto}}
   .h{{display:flex;align-items:center;gap:10px}}.h img{{height:19mm;width:46mm;object-fit:contain;object-position:left}}.h .t{{flex:1;text-align:center}}.h .t b{{display:block;font-size:15pt;line-height:1.35}}
   .h .hr{{width:46mm;text-align:right;font-size:9.5pt;align-self:flex-start;display:flex;flex-direction:column;gap:4mm}}
   table{{border-collapse:collapse;width:100%}}
   .hd{{display:grid;grid-template-columns:27% 46% 27%;align-items:center;margin:2mm 0 1.5mm;font-size:11.5pt}}.hd .mid{{text-align:center;line-height:1.55}}
   .hd .rt{{line-height:1.55;white-space:nowrap;text-align:right;font-size:10.5pt}}.hd .rt b{{font-size:11.5pt}}.hd .rt .lot{{font-size:13.5pt}}.hd .k{{font-weight:700;margin-right:2mm}}.hd b{{font-size:12.5pt}}.hd .lot,.hd .code{{font-size:14pt}}.g td.tk{{font-size:13pt;font-weight:700}}
   .g{{table-layout:fixed}}.g th,.g td{{border:1px solid #000;text-align:center;font-size:11pt;line-height:1.1;padding:0 3px;white-space:nowrap;overflow:hidden}}
   .g td.l{{text-align:left}}.g td.rm{{font-size:8pt;text-align:left;white-space:normal;line-height:1.05;color:#B91C1C}}.g th{{font-size:10.5pt;font-weight:700;white-space:normal;line-height:1.2;padding:1mm 2px}}.g thead tr:first-child th{{border-top:2px solid #000}}
   .g tbody td{{height:5.3mm}}
   .ft{{display:flex;gap:16px;align-items:center;justify-content:space-between;font-size:10pt;margin-top:2mm}}.tot{{border:2px solid #000;font-size:12pt;display:flex}}.tot>span{{padding:1mm 16px}}.tot>span+span{{border-left:2px solid #000}}.tot b{{margin:0 12px}}
   .sg{{display:flex;justify-content:space-around;text-align:center;font-size:11pt;margin-top:auto;padding-top:5mm;line-height:1.5}}
  </style></head><body>{''.join(out)}</body></html>"""


def _html_to_pdf(html_text, out_path):
    exe = _browser()
    if not exe:
        raise RuntimeError("no Edge / Chrome on the server PC — cannot make PDF")
    with _PDF_LOCK, _tmp.TemporaryDirectory(prefix="fgpdf") as td:
        src = os.path.join(td, "r.html")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(html_text)
        tmp_pdf = os.path.join(td, "r.pdf")
        url = "file:///" + src.replace("\\", "/").lstrip("/")
        shell = "headless-shell" in os.path.basename(exe)
        cmd = [exe] + ([] if shell else ["--headless=new"]) + ["--disable-gpu", "--no-first-run", "--no-default-browser-check",
               "--disable-extensions", "--disable-background-networking", "--disable-sync", "--disable-component-update",
               "--no-pdf-header-footer", "--print-to-pdf-no-header", f"--user-data-dir={os.path.join(td, 'prof')}",
               f"--print-to-pdf={tmp_pdf}", url]
        if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() == 0:
            cmd.insert(1, "--no-sandbox")
        _sp.run(cmd, stdout=_sp.DEVNULL, stderr=_sp.DEVNULL, timeout=90,
                creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0))
        if not os.path.exists(tmp_pdf) or os.path.getsize(tmp_pdf) < 500:
            raise RuntimeError("PDF was not made")
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        _shutil.move(tmp_pdf, out_path)


_SAFE_IMG = re.compile(r'src="/([A-Za-z0-9_.-]+\.png)(?:\?[^"]*)?"')


def _html_clean(h):
    """b556: the browser page sent for a PDF — no scripts / frames / outside links; the app's own
    PNG logos are put in as data so nothing is fetched while the PDF is drawn."""
    from .config import STATIC
    h = re.sub(r"(?is)<(script|iframe|object|embed|frameset|svg|noscript|template)\b.*?</\1\s*>", "", h)
    h = re.sub(r"(?is)</?(script|iframe|object|embed|frame|frameset|link|base|meta|svg|noscript|template)\b[^>]*>", "", h)
    h = re.sub(r"(?i)\son[a-z]+\s*=", " data-x=", h)

    def img(m):
        f = os.path.join(STATIC, m.group(1))
        try:
            with open(f, "rb") as fh:
                return 'src="data:image/png;base64,' + _b64.b64encode(fh.read()).decode() + '"'
        except Exception:
            return 'src=""'
    h = _SAFE_IMG.sub(img, h)
    h = re.sub(r'(?i)(src|href|action|formaction|poster|background)\s*=\s*"(?!data:image/png;base64,)[^"]*"', r'\1=""', h)
    h = re.sub(r"(?i)url\s*\(", "x(", h)
    h = re.sub(r"(?i)@import", "", h)
    return h


@router.post("/html-pdf")
async def html_pdf(req: Request):
    """b556: a printed form (e.g. F-WI04-WHD01-04) as a real PDF file — the same page the Print button prints."""
    from fastapi import Response
    u, fac, _ = ctx(req, "view")
    b = await req.json()
    h = str(b.get("html") or "")
    if not h or len(h) > 3_000_000:
        raise HTTPException(400, {"msg": "ไม่มีข้อมูล (nothing to print)"})
    fname = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(b.get("file") or "fg-form"))[:80] + ".pdf"
    h = _html_clean(h)

    def build():
        with _tmp.TemporaryDirectory(prefix="fghp") as td:
            out = os.path.join(td, "o.pdf")
            _html_to_pdf(h, out)
            with open(out, "rb") as fh:
                return fh.read()
    try:
        pdf = await asyncio.to_thread(build)
    except Exception as e:
        raise HTTPException(500, {"msg": f"สร้าง PDF ไม่ได้ (could not make the PDF): {e}"})
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{fname}"'})


def _files_dir(fcode, d):
    from .config import REPORTS
    p = os.path.join(REPORTS, "FG", d[:4], d[5:7])
    os.makedirs(p, exist_ok=True)
    return p


def _safe(s):
    return re.sub(r"[^0-9A-Za-z._-]", "-", s or "")[:40]


def _record(c, fac, d, sh, lot_no, pc, kind, how, path, who):
    c.execute("""INSERT INTO fg_report_files(factory_id,d,shift,lot_no,product_code,kind,how,path,name,size,made_at,made_by)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (fac, d, sh, lot_no, pc, kind, how, path, os.path.basename(path),
                                             os.path.getsize(path) if os.path.exists(path) else 0, now(), who))


def _existing(c, fac, d, sh, lot_no, pc):
    return [dict(x) for x in c.execute(
        "SELECT id,name,how,made_at,made_by FROM fg_report_files WHERE factory_id=? AND d=? AND shift=? AND lot_no=? AND product_code=?"
        " AND kind='pdf' AND removed=0 ORDER BY id DESC", (fac, d, sh, lot_no, pc))]


def _make_pdfs(fac, d, sh, lot="", how="print", who="", mode="keep", only=None):
    """Make one PDF per lot + FG code that has real packaging numbers. mode: keep (new file
    next to the old) · replace (the old PDFs of that lot are retired) · none (no file).
    only = set of "lot|code" keys to limit to. Returns [{lot_no, product_code, id|skip}]."""
    r = _report_data(fac, d, sh, lot)
    out = []
    if mode == "none":
        return out
    stamp = datetime.datetime.now().strftime("%H%M%S")
    with closing(conn()) as c:
        _files_ensure(c)
        for o in r["lots"]:
            key = f"{o['lot_no']}|{o['product_code']}"
            if only and key not in only:
                continue
            if not _real_packs(o):
                out.append({"lot_no": o["lot_no"], "product_code": o["product_code"], "skip": "no packaging numbers"})
                continue
            name = f"{r['fcode']}_{d}_{sh.upper()}_{_safe(o['lot_no'])}_{_safe(o['product_code'])}_{how}_{stamp}.pdf"
            path = os.path.join(_files_dir(r["fcode"], d), name)
            try:
                _html_to_pdf(_report_html(r, [o]), path)
            except Exception as e:
                print(f"[fg] PDF {name} failed: {e}")
                out.append({"lot_no": o["lot_no"], "product_code": o["product_code"], "skip": str(e)})
                continue
            if mode == "replace":
                for old in _existing(c, fac, d, sh, o["lot_no"], o["product_code"]):
                    c.execute("UPDATE fg_report_files SET removed=1 WHERE id=?", (old["id"],))
            _record(c, fac, d, sh, o["lot_no"], o["product_code"], "pdf", how, path, who)
            fid = c.execute("SELECT MAX(id) FROM fg_report_files").fetchone()[0]
            c.commit()
            out.append({"lot_no": o["lot_no"], "product_code": o["product_code"], "id": fid, "name": name})
    return out


def _shift_of(t=None):
    """(production day, shift) that time t falls in."""
    t = t or datetime.datetime.now()
    if t.hour < 8:
        return (t.date() - datetime.timedelta(days=1)).isoformat(), "n"
    return t.date().isoformat(), ("m" if t.hour < 16 else "a")


def _shift_pdf_auto():
    """End of shift (1 minute before: 07:59 · 15:59 · 23:59): PDFs for every lot of the shift
    that has real packaging numbers. Shifts of the last day missed while the server was off are
    caught up."""
    nowt = datetime.datetime.now()
    made = 0
    with closing(conn()) as c:
        _files_ensure(c)
        c.commit()
        facs = [r["id"] for r in c.execute("SELECT id FROM factories")]
        done = {(r["factory_id"], r["d"], r["shift"]) for r in c.execute("SELECT factory_id,d,shift FROM fg_shift_pdf_done")}
    for back in (1, 0):
        d = (nowt.date() - datetime.timedelta(days=back)).isoformat()
        for sh in ("m", "a", "n"):
            _t1, t2, _s = _shift_window(d, sh)
            end = datetime.datetime.strptime(t2, "%Y-%m-%d %H:%M:%S")
            if nowt < end - datetime.timedelta(minutes=1) or nowt > end + datetime.timedelta(hours=24):
                continue
            for fac in facs:
                if (fac, d, sh) in done:
                    continue
                try:
                    res = _make_pdfs(fac, d, sh, "", "shift", "auto")
                    made += sum(1 for x in res if x.get("id"))
                except Exception as e:
                    print(f"[fg] shift-end PDF {fac} {d} {sh} failed: {e}")
                with closing(conn()) as c:
                    c.execute("INSERT OR IGNORE INTO fg_shift_pdf_done(factory_id,d,shift,made_at) VALUES(?,?,?,?)", (fac, d, sh, now()))
                    c.commit()
    return made


_PDF_SCHED = {"on": False}


@router.on_event("startup")
async def _pdf_sched():
    if os.environ.get("FG_SHIFT_AUTO", "1") == "0" or _PDF_SCHED["on"]:
        return
    _PDF_SCHED["on"] = True

    async def loop():
        await asyncio.sleep(25)
        while True:
            try:
                n = await asyncio.to_thread(_shift_pdf_auto)
                if n:
                    print(f"[fg] shift-end: {n} PDF(s)")
            except Exception as e:
                print(f"[fg] PDF scheduler error: {e}")
            await asyncio.sleep(30)
    asyncio.create_task(loop())


def _finish_files(fac, product, lot, who):
    """Lot finished: PDF (when packaging numbers were typed) + Excel of that lot, for every
    shift of the last 3 days that has passed pallets of it."""
    with closing(conn()) as c:
        _files_ensure(c)
        c.commit()
        ats = [r[0] for r in c.execute(
            "SELECT pc_at FROM fg_packing WHERE factory_id=? AND product_code=? AND lot_no=? AND pc_status='approved'"
            " AND status<>'cancelled' AND pc_at>=?", (fac, product, lot,
                                                    (datetime.datetime.now() - datetime.timedelta(days=3)).strftime("%Y-%m-%d")))]
    shifts = sorted({_shift_of(datetime.datetime.strptime(a[:19], "%Y-%m-%d %H:%M:%S")) for a in ats if a and len(a) >= 19})
    if not shifts:          # nothing passed the checker yet — nothing to file
        return
    for d, sh in shifts:
        try:
            _make_pdfs(fac, d, sh, lot, "finish", who, "keep", {f"{lot}|{product}"})
        except Exception as e:
            print(f"[fg] finish-lot PDF {lot} failed: {e}")
        try:
            data, fname, _st = _shift_build(fac, d, sh, lot)
            with closing(conn()) as c:
                fc = (c.execute("SELECT code FROM factories WHERE id=?", (fac,)).fetchone() or {"code": ""})["code"]
                name = f"{fc}_{d}_{sh.upper()}_{_safe(lot)}_finish_{datetime.datetime.now().strftime('%H%M%S')}.xlsx"
                path = os.path.join(_files_dir(fc, d), name)
                with open(path, "wb") as fh:
                    fh.write(data)
                _record(c, fac, d, sh, lot, product, "xlsx", "finish", path, who)
                c.commit()
        except Exception as e:
            print(f"[fg] finish-lot Excel {lot} failed: {e}")


def _files_role(u):
    if not ({"pack", "packcheck", "admin", "check"} & can_set(roles_of(u))):
        raise HTTPException(403, {"msg": "ไม่มีสิทธิ์ (no permission)"})


@router.get("/report-files")
async def report_files(req: Request, d1: str = "", d2: str = "", kind: str = "", how: str = "", q: str = "", since: int = 0):
    u, fac, _ = ctx(req, "view")
    _files_role(u)
    d1, d2 = (d1 or (datetime.date.today() - datetime.timedelta(days=7)).isoformat())[:10], (d2 or _today())[:10]
    conds, args = ["factory_id=?", "removed=0"], [fac]
    if since:
        conds.append("id>?"); args.append(since)
    else:
        conds += ["d>=?", "d<=?"]; args += [d1, d2]
    if kind in ("pdf", "xlsx"):
        conds.append("kind=?"); args.append(kind)
    if how in HOW:
        conds.append("how=?"); args.append(how)
    if q.strip():
        conds.append("(lot_no LIKE ? OR product_code LIKE ?)"); args += [f"%{q.strip()}%"] * 2
    with closing(conn()) as c:
        _files_ensure(c)
        c.commit()
        rows = [dict(x) for x in c.execute(
            f"SELECT id,d,shift,lot_no,product_code,kind,how,name,size,made_at,made_by FROM fg_report_files WHERE {' AND '.join(conds)}"
            " ORDER BY d DESC, id DESC LIMIT 1000", args)]
    return {"rows": rows, "pdf_ok": bool(_browser())}


@router.get("/report-files/check")
async def report_files_check(req: Request, d: str = "", shift: str = "m", lot: str = ""):
    """Before Print: which lots will get a PDF, and which already have one (the page asks)."""
    u, fac, _ = ctx(req, "view")
    _files_role(u)
    d, sh = (d or _today())[:10], shift if shift in SHIFTS else "m"
    r = await asyncio.to_thread(_report_data, fac, d, sh, lot.strip())
    out = []
    with closing(conn()) as c:
        _files_ensure(c)
        c.commit()
        for o in r["lots"]:
            out.append({"lot_no": o["lot_no"], "product_code": o["product_code"], "real": _real_packs(o),
                        "existing": _existing(c, fac, d, sh, o["lot_no"], o["product_code"])})
    return {"lots": out, "pdf_ok": bool(_browser())}


@router.post("/report-pdf")
async def report_pdf(req: Request):
    """Print pressed: make the PDF(s) on the server. mode keep / replace / none."""
    u, fac, _ = ctx(req, "view")
    _files_role(u)
    b = await req.json()
    d, sh = (b.get("d") or _today())[:10], b.get("shift") if b.get("shift") in SHIFTS else "m"
    mode = b.get("mode") if b.get("mode") in ("keep", "replace", "none") else "keep"
    res = await asyncio.to_thread(_make_pdfs, fac, d, sh, (b.get("lot") or "").strip(), "print", _who(u), mode)
    return {"ok": True, "files": res}


@router.get("/report-files/{fid}")
async def report_file_get(fid: int, req: Request, dl: int = 0):
    from fastapi.responses import FileResponse
    u, fac, _ = ctx(req, "view")
    _files_role(u)
    with closing(conn()) as c:
        _files_ensure(c)
        r = c.execute("SELECT * FROM fg_report_files WHERE id=? AND factory_id=?", (fid, fac)).fetchone()
    if not r or not os.path.exists(r["path"]):
        raise HTTPException(404, {"msg": "ไม่พบไฟล์ (file not found)"})
    if r["kind"] == "xlsx":
        # b605: an Excel saved earlier (e.g. when the lot was PAUSED before lunch) only held the pallets
        # passed up to then, so it did not match the preview. Rebuild it from the slips as they are now
        # and refresh the stored copy. PDFs stay exactly as made (they are the printed / signed record).
        try:
            data, _fn, _st = await asyncio.to_thread(_shift_build, fac, r["d"], r["shift"], r["lot_no"] or "")
            with open(r["path"], "wb") as fh:
                fh.write(data)
            with closing(conn()) as c:
                c.execute("UPDATE fg_report_files SET size=? WHERE id=?", (len(data), fid))
                c.commit()
        except Exception as e:
            print(f"[fg] report file {fid}: Excel refresh failed, sending the stored copy: {e}")
    mt = "application/pdf" if r["kind"] == "pdf" else XLSX_MT
    disp = "attachment" if dl or r["kind"] != "pdf" else "inline"
    return FileResponse(r["path"], media_type=mt, headers={"Content-Disposition": f'{disp}; filename="{r["name"]}"'})


# ════════ b553 — scan interlocks (packing checker) ════════
#  1. In order: inside one lot (same FG code, run and packing machine) the slips are scanned
#     #1, #2, #3 … — a slip is refused while a lower slip of that lot / machine is printed and
#     not scanned yet. Deleted (voided) slips are skipped. Another lot can be scanned any time.
#  2. 2 minutes: the same login cannot pass two slips of the same lot within FG_SCAN_GAP_SEC
#     (default 120 s) — the slip has to be placed on the pallet first.
#  A refused scan is NOT approved and NOT counted as a scan. The checker can ask for an
#  override; only a pack supervisor / production manager (FG › Users tick) approves it.
#  Factories: FG_INTERLOCK_FACS = factory codes, comma list (default "PC" = BFLPC).
SCAN_GAP = int(os.environ.get("FG_SCAN_GAP_SEC", "120"))


def _pint(v):
    try:
        return int(str(v).strip())
    except Exception:
        return 0


def _interlock_on(c, fac):
    codes = {x.strip().upper() for x in os.environ.get("FG_INTERLOCK_FACS", "PC").split(",") if x.strip()}
    f = c.execute("SELECT code FROM factories WHERE id=?", (fac,)).fetchone()
    return bool(f and ((f["code"] or "").upper() in codes or "ALL" in codes))


def _interlock(c, fac, r, u, offline=False):
    if not _interlock_on(c, fac) or (r["src"] or "") == "access":
        return None
    n = _pint(r["pallet_no"])
    base = (fac, r["product_code"], r["lot_no"], r["lot_run"] or 1)
    miss = [x["pallet_no"] for x in c.execute(
        """SELECT pallet_no FROM fg_packing WHERE factory_id=? AND product_code=? AND lot_no=? AND COALESCE(lot_run,1)=?
           AND COALESCE(pack_machine,'')=? AND status='packed' AND pc_status<>'approved' AND COALESCE(src,'')<>'access'
           AND CAST(pallet_no AS INTEGER)<? AND id<>? ORDER BY CAST(pallet_no AS INTEGER)""",
        base + (r["pack_machine"] or "", n, r["id"]))]
    if miss:
        first = miss[0]
        return {"kind": "order", "slip_id": r["id"], "lot_no": r["lot_no"], "pallet_no": r["pallet_no"], "missing": miss[:20],
                "msg": f"ข้ามลำดับ — ต้องสแกน #{first} ก่อน (out of order: scan #{first} first)",
                "msg_en": f"out of order, #{first} not scanned"}
    if offline:          # sent later from a queue: the 2-minute gap was kept at scan time
        return None
    who = _who(u)
    last = c.execute(
        """SELECT MAX(l.created_at) t, MAX(p.pallet_no) pn FROM fg_log l JOIN fg_packing p ON p.id=l.ref_id
           WHERE l.factory_id=? AND l.kind='packing' AND l.action='pack_approve' AND l.user_name=?
           AND p.product_code=? AND p.lot_no=? AND COALESCE(p.lot_run,1)=? AND l.created_at>=?""",
        (fac, who, r["product_code"], r["lot_no"], r["lot_run"] or 1,
         (datetime.datetime.now() - datetime.timedelta(seconds=SCAN_GAP + 5)).strftime("%Y-%m-%d %H:%M:%S"))).fetchone()
    if last and last["t"]:
        try:
            el = (datetime.datetime.now() - datetime.datetime.strptime(last["t"][:19], "%Y-%m-%d %H:%M:%S")).total_seconds()
        except Exception:
            el = SCAN_GAP
        if el < SCAN_GAP:
            left = int(SCAN_GAP - el) + 1
            return {"kind": "wait", "slip_id": r["id"], "lot_no": r["lot_no"], "pallet_no": r["pallet_no"], "wait": left,
                    "last_at": last["t"], "gap": SCAN_GAP,
                    "msg": f"เร็วเกินไป — สแกนได้อีกใน {left // 60}:{left % 60:02d} นาที วางบนพาเลทก่อน (too soon: wait {left} s, place it on the pallet first)",
                    "msg_en": f"too soon, {left}s left"}
    return None


def _ovr_ensure(c):
    c.execute("""CREATE TABLE IF NOT EXISTS fg_override(
        id INTEGER PRIMARY KEY AUTOINCREMENT, factory_id INTEGER, packing_id INTEGER, kind TEXT, detail TEXT DEFAULT '',
        reason TEXT DEFAULT '', note TEXT DEFAULT '', via TEXT DEFAULT '', req_by TEXT DEFAULT '', req_at TEXT DEFAULT '',
        status TEXT DEFAULT 'pending', dec_by TEXT DEFAULT '', dec_at TEXT DEFAULT '', dec_note TEXT DEFAULT '')""")
    c.execute("CREATE INDEX IF NOT EXISTS ix_fg_ovr ON fg_override(factory_id, status)")


@router.post("/override-req")
async def override_req(req: Request):
    """The checker asks the pack supervisor to let a refused scan through."""
    u, fac, _ = ctx(req, "packcheck")
    b = await req.json()
    sid = int(b.get("slip_id") or 0)
    with closing(conn()) as c:
        _ovr_ensure(c)
        r = c.execute("SELECT * FROM fg_packing WHERE id=? AND factory_id=?", (sid, fac)).fetchone()
        if not r:
            raise HTTPException(404, {"msg": "ไม่พบใบพาเลท (slip not found)"})
        old = c.execute("SELECT id FROM fg_override WHERE factory_id=? AND packing_id=? AND status='pending'", (fac, sid)).fetchone()
        if old:
            return {"ok": True, "id": old["id"]}
        oid = c.insert_id("""INSERT INTO fg_override(factory_id,packing_id,kind,detail,reason,note,via,req_by,req_at)
            VALUES(?,?,?,?,?,?,?,?,?)""", (fac, sid, (b.get("kind") or "")[:10], (b.get("detail") or "")[:300],
                                         (b.get("reason") or "")[:60], (b.get("note") or "")[:300], (b.get("via") or "")[:20], _who(u), now()))
        _log(c, fac, "packing", sid, "override_request", f"{b.get('kind')} · {b.get('reason')} {b.get('note') or ''}".strip(), _who(u))
        c.commit()
    return {"ok": True, "id": oid}


@router.get("/override-req/{oid}")
async def override_req_get(req: Request, oid: int):
    u, fac, _ = ctx(req, "packcheck")
    with closing(conn()) as c:
        _ovr_ensure(c)
        r = c.execute("SELECT id,status,dec_by,dec_at,dec_note FROM fg_override WHERE id=? AND factory_id=?", (oid, fac)).fetchone()
    if not r:
        raise HTTPException(404, {"msg": "not found"})
    return dict(r)


@router.get("/overrides")
async def overrides(req: Request, status: str = "pending", d: str = ""):
    u, fac, _ = ctx(req, "override")
    with closing(conn()) as c:
        _ovr_ensure(c)
        c.commit()
        q = "SELECT o.*, p.lot_no, p.pallet_no, p.product_code, p.product_name, p.pack_machine, p.qty, p.status slip_status, p.pc_status FROM fg_override o LEFT JOIN fg_packing p ON p.id=o.packing_id WHERE o.factory_id=?"
        args = [fac]
        if status == "pending":
            q += " AND o.status='pending'"
        else:
            q += " AND o.req_at>=?"
            args.append((d or (datetime.date.today() - datetime.timedelta(days=2)).isoformat())[:10])
        rows = [dict(x) for x in c.execute(q + " ORDER BY o.id DESC LIMIT 300", args)]
        pend = c.execute("SELECT COUNT(*) FROM fg_override WHERE factory_id=? AND status='pending'", (fac,)).fetchone()[0]
    return {"rows": rows, "pending": pend}


@router.post("/overrides/{oid}")
async def override_decide(req: Request, oid: int):
    """Pack supervisor: approve (the slip is passed now, as if scanned) or refuse."""
    u, fac, _ = ctx(req, "override")
    b = await req.json()
    act = b.get("action")
    if act not in ("approve", "refuse"):
        raise HTTPException(400, {"msg": "action?"})
    who, t = _who(u), now()
    with closing(conn()) as c:
        _ovr_ensure(c)
        o = c.execute("SELECT * FROM fg_override WHERE id=? AND factory_id=?", (oid, fac)).fetchone()
        if not o or o["status"] != "pending":
            raise HTTPException(409, {"msg": "คำขอนี้ถูกตัดสินแล้ว (already decided)"})
        note = (b.get("note") or "")[:300]
        c.execute("UPDATE fg_override SET status=?,dec_by=?,dec_at=?,dec_note=? WHERE id=?",
                  ("approved" if act == "approve" else "refused", who, t, note, oid))
        sid = o["packing_id"]
        if act == "approve":
            k = c.execute("UPDATE fg_packing SET pc_status='approved',pc_by=?,pc_at=?,pc_note='' WHERE id=? AND factory_id=?"
                          " AND status='packed' AND pc_status IN ('pending','rejected')", (o["req_by"], t, sid, fac)).rowcount
            if k:
                _log(c, fac, "packing", sid, "pack_approve", f"override by {who} ({o['kind']} · {o['reason']})", o["req_by"])
                _log(c, fac, "packing", sid, "checker_scanned", f"{o['via'] or 'scan'} · override by {who}", o["req_by"])
        _log(c, fac, "packing", sid, "override_" + ("approved" if act == "approve" else "refused"),
             f"{o['kind']} · {o['reason']} · {note}".strip(" ·"), who)
        c.commit()
    return {"ok": True}


@router.get("/hub-sync")
async def hub_sync(req: Request, days: int = 3):
    """b553: PACKBFLPC scan hub — the slips of the last days (+ who passed which lot when), so
    the hub can check scans by itself while the internet is down."""
    u, fac, _ = ctx(req, "packcheck")
    since = (datetime.datetime.now() - datetime.timedelta(days=max(1, min(days, 7)))).strftime("%Y-%m-%d")
    with closing(conn()) as c:
        f = c.execute("SELECT code FROM factories WHERE id=?", (fac,)).fetchone()
        rows = [_slip_out(r) for r in c.execute(
            """SELECT * FROM fg_packing WHERE factory_id=? AND COALESCE(src,'')<>'access'
               AND (packed_at>=? OR status_at>=? OR pc_at>=?)""", (fac, since, since, since))]
        appr = [dict(x) for x in c.execute(
            """SELECT l.user_name, p.product_code, p.lot_no, COALESCE(p.lot_run,1) lot_run, MAX(l.created_at) t
               FROM fg_log l JOIN fg_packing p ON p.id=l.ref_id WHERE l.factory_id=? AND l.kind='packing'
               AND l.action='pack_approve' AND l.created_at>=? GROUP BY l.user_name,p.product_code,p.lot_no,COALESCE(p.lot_run,1)""",
            (fac, (datetime.datetime.now() - datetime.timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")))]
        on = _interlock_on(c, fac)
    return {"at": now(), "factory_code": f["code"] if f else "", "slips": rows, "approvals": appr,
            "interlock": on, "gap": SCAN_GAP}


def _voids_for(fac, d, sh, lot_no, pc):
    """Deleted (voided) slips of a lot, deleted inside the shift — shown in the remark column."""
    t1, t2, _s = _shift_window(d, sh)
    with closing(conn()) as c:
        return [dict(x) for x in c.execute(
            """SELECT pallet_no, COALESCE(lot_run,1) lot_run, qty, total_weight, weight_unit, status_by, status_at FROM fg_packing
               WHERE factory_id=? AND lot_no=? AND product_code=? AND status='cancelled' AND status_at>=? AND status_at<?
               ORDER BY CAST(pallet_no AS INTEGER)""", (fac, lot_no, pc, t1, t2))]


def _void_notes(items, voids):
    """{row index: remark} — each deleted slip goes on the row of the next slip that passed
    (or the first empty row after the last one)."""
    out = {}
    for v in voids:
        vn = _pint(v["pallet_no"])
        idx = next((i for i, x in enumerate(items) if _pint(x.get("pallet_no")) > vn), len(items))
        kg = _num(v.get("total_weight")) or _num(v.get("qty")) * _num(v.get("weight_unit"))
        txt = f"#{v['pallet_no']} ลบโดย {v.get('status_by') or '-'} · {_num(v.get('qty')):g} ถุง · {kg:,.0f} kg ไม่รวมในยอด"
        out[idx] = (out[idx] + " / " if idx in out else "") + txt
    return out
