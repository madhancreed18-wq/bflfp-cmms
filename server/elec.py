# -*- coding: utf-8 -*-
"""b413 — Central Engineering (electrical) PM.

The plants' PM checklists carry two kinds of point. Most are the plant technicians'
work. The points the master workbook fills YELLOW are electrical — tightening motor
terminals, megger tests, control cabinets — and they belong to Central Engineering
(users.team = 'CE'), a group-level electrical team that covers BFL and BFLPC.

One PM job, two crews. Nothing extra is raised: the same PRM job carries both parts.

* The plant technician answers the plant points; the electrical ones are locked for
  him. His Stop needs only his own points (pm.checklist_block).
* A CE technician sees only the electrical points of that job, on his own screen, with
  his own start time and his own Submit — he does not touch the job's timer, so two
  crews on one job can never stop each other's clock.
* The job is accepted (Done) and its PM record printed only when EVERY point is
  answered. A job whose points are all electrical is closed by CE's Submit.

The electrical programme starts on ELEC_START for both plants. Work that was already
overdue on the day this build was installed ("ce:count-from") is shown but not counted
against the CE team — the team cannot be late for work that was late before it existed.
"""
from contextlib import closing
from datetime import date, timedelta

from fastapi import APIRouter, Request, HTTPException

from .db import db, now, today, job_row, log_status, set_stage, user_names, state_get
from .auth import user_from, require_role
from . import pm

router = APIRouter(prefix="/api/elec")

ELEC_START = "2026-09-17"          # user decision, 2026-10-05: BFL and BFLPC both
CE = "CE"


def is_ce(u):
    # b691: a technician ticked "Central Electrical" in Users › Technician teams counts too
    if (u.get("team") or "") == CE:
        return True
    return u.get("role") == "technician" and "CE" in teams_of(u, fallback=False)


# ── b691: a technician may be in several teams at once ─────────────────────────────────
# users.teams = comma list of M (plant crew / mechanical), CE (Central Electrical), AC (air-con),
# IT, AU (automation). users.team stays the PRIMARY team (menus, planner scope) and is kept in
# step: CE when ticked Electrical without plant crew, AC when only air-con, else ''.
TEAM_CODES = ("M", "CE", "AC", "IT", "AU")
_TEAMS_OK = [False]


def team_sql(code):
    """SQL test: this users row is in team `code`."""
    return "(','||COALESCE(teams,'')||',' LIKE '%%,%s,%%')" % code


def teams_of(u, fallback=True):
    got = {x for x in str(u.get("teams") or "").split(",") if x in TEAM_CODES}
    if not got and fallback:
        t = (u.get("team") or "")
        got = {t} if t in ("CE", "AC", "IT") else {"M"}
    return got


def primary_team(codes):
    if "M" in codes:
        return ""
    if "CE" in codes:
        return "CE"
    if "AC" in codes:
        return "AC"
    if "IT" in codes:                              # b694: IT is a service team now
        return "IT"
    return ""


def sync_teams(c, uid):
    """b691: the user editor's single Team choice (Plant / Central Electrical / Air-con) written
    into users.teams too, keeping the IT / Automation ticks."""
    ensure_teams(c)
    r = c.execute("SELECT role, COALESCE(team,'') team, COALESCE(teams,'') teams FROM users WHERE id=?",
                  (uid,)).fetchone()
    if not r or r["role"] != "technician":
        return
    got = teams_of(dict(r), fallback=False) - {"M", "CE", "AC", "IT"}
    got.add({"CE": "CE", "AC": "AC", "IT": "IT"}.get(r["team"], "M"))
    c.execute("UPDATE users SET teams=? WHERE id=?", (",".join(x for x in TEAM_CODES if x in got), uid))


def ensure_teams(c):
    if _TEAMS_OK[0]:
        return
    try:
        c.execute("SELECT teams FROM users LIMIT 1")
    except Exception:
        try:
            c.execute("ALTER TABLE users ADD COLUMN teams TEXT DEFAULT ''")
            c.commit()
        except Exception:
            pass
    try:
        if state_get(c, "teams:seed") != "done":
            for r in c.execute("SELECT id, COALESCE(team,'') team FROM users"
                               " WHERE role='technician' AND COALESCE(teams,'')=''").fetchall():
                c.execute("UPDATE users SET teams=? WHERE id=?",
                          ({"CE": "CE", "AC": "AC"}.get(r["team"], "M"), r["id"]))
            from .db import state_set
            state_set(c, "teams:seed", "done")
            c.commit()
        # b709: hor plans for the plant (Mechanical) AND the air-con team on one login
        if state_get(c, "depts:hor") != "done":
            c.execute("UPDATE users SET teams='M,AC' WHERE username='hor' AND role='planner'"
                      " AND COALESCE(teams,'') IN ('','M')")
            from .db import state_set as _ss
            _ss(c, "depts:hor", "done")
            c.commit()
        _TEAMS_OK[0] = True
    except Exception:
        pass


def count_from(c):
    return state_get(c, "ce:count-from", "") or today()


def _fac(u):
    return u.get("active_factory") or u.get("factory_id")


def ensure(c):
    """Column + table. Called from pm._ensure, so every PM path has them."""
    try:
        c.execute("SELECT elec FROM pm_items LIMIT 1")
    except Exception:
        try:
            c.execute("ALTER TABLE pm_items ADD COLUMN elec INTEGER DEFAULT 0")
        except Exception:
            pass
    c.execute("""CREATE TABLE IF NOT EXISTS pm_elec(
        job_id INTEGER PRIMARY KEY, factory_id INTEGER, tech INTEGER,
        assigned_by INTEGER, assigned_at TEXT DEFAULT '', started_at TEXT DEFAULT '',
        done_at TEXT DEFAULT '', done_by INTEGER)""")
    try:                                              # b659: electrical part sent back by a rejection
        c.execute("ALTER TABLE pm_elec ADD COLUMN reopened_at TEXT DEFAULT ''")
    except Exception:
        pass
    try:
        ensure_ac(c)                                  # b599: Central Air Conditioning
    except Exception:
        pass
    ensure_teams(c)                                   # b691


def remap_person(c, pid, acc):
    """b430 — a plant technician moved to Central signs in as his login (acc); his old
    person record (pid) is switched off. Everything still ahead points at the login:
    open jobs (lead and helper) and the crews on the boards from today on. Finished
    jobs and past days keep the old record — that is history."""
    from .db import today
    OPEN = "('Reported','WaitingApproval','WaitingAssignment','Assigned','Released','InProgress','Paused','Hold','Rework')"
    sw = lambda csv: ",".join(dict.fromkeys(str(acc) if x.strip() == str(pid) else x.strip()
                                            for x in str(csv or "").split(",") if x.strip()))
    n = 0
    c.execute("UPDATE jobs SET lead_tech=? WHERE lead_tech=? AND status IN " + OPEN, (acc, pid))
    for r in c.execute("SELECT id, helpers FROM jobs WHERE status IN " + OPEN +
                       " AND ','||COALESCE(helpers,'')||',' LIKE ?", (f"%,{pid},%",)).fetchall():
        c.execute("UPDATE jobs SET helpers=? WHERE id=?", (sw(r["helpers"]), r["id"]))
        n += 1
    td = today()
    # every saved crew, not only today's on: a board with no crew saved for its day
    # carries the last saved one forward, so an older day's crew is still "ahead"
    for r in c.execute("SELECT id, lead, members FROM plan_teams WHERE (lead=? OR ','||COALESCE(members,'')||',' LIKE ?)",
                       (pid, f"%,{pid},%")).fetchall():
        c.execute("UPDATE plan_teams SET lead=?, members=? WHERE id=?",
                  (acc if r["lead"] == pid else r["lead"], sw(r["members"]), r["id"]))
    try:
        c.execute("UPDATE OR IGNORE plan_lends SET tech=? WHERE tech=?", (acc, pid))
    except Exception:
        pass
    return n


def ensure_board(c):
    """b430 — which board gave a corrective job its crew: 'ce' (Central Electrical board)
    or '' (the plant's board). Since b428 a Central technician can be put on a job by
    either planner, so "led by a Central technician" no longer says whose job it is.

    One-off backfill: open non-PM jobs led by a Central technician were the CE board's —
    except those of a technician who was MOVED to Central (his old person record is
    switched off and linked to his login): that work came with him from the plant."""
    try:                                    # the column itself comes from db.py's migration list
        from .db import state_get, state_set
        if state_get(c, "jobs:board-backfill") != "done":
            moved = {r["login_id"] for r in c.execute(
                "SELECT login_id FROM users WHERE active=0 AND login_id IS NOT NULL AND role='technician'")}
            for r in c.execute("""SELECT j.id, j.lead_tech FROM jobs j JOIN users u ON u.id=j.lead_tech
                    WHERE COALESCE(u.team,'')='CE' AND UPPER(COALESCE(j.jobtype,''))<>'PM'
                      AND j.status NOT IN ('Done','Cancelled','Rejected')""").fetchall():
                if r["lead_tech"] not in moved:
                    c.execute("UPDATE jobs SET board='ce' WHERE id=?", (r["id"],))
            state_set(c, "jobs:board-backfill", "done")
            c.commit()
        if state_get(c, "users:central-plant") != "done":
            # b433: a move to Central used to file the login under ALL plants; it takes the
            # plant the technician was filed under (all plants stays all plants)
            for r in c.execute("""SELECT p.factory_id pf, a.id acc FROM users p JOIN users a ON a.id=p.login_id
                    WHERE p.active=0 AND p.role='technician' AND COALESCE(p.can_login,1)=0
                      AND COALESCE(a.team,'')='CE'""").fetchall():
                c.execute("UPDATE users SET factory_id=? WHERE id=?", (r["pf"] or 0, r["acc"]))
            state_set(c, "users:central-plant", "done")
            c.commit()
        if state_get(c, "users:central-remap") != "done":
            # technicians moved to Central before b430: point what is ahead at their login
            for r in c.execute("""SELECT p.id pid, a.id acc FROM users p JOIN users a ON a.id=p.login_id
                    WHERE p.active=0 AND p.role='technician' AND COALESCE(p.can_login,1)=0
                      AND COALESCE(a.team,'')='CE' AND a.active=1""").fetchall():
                remap_person(c, r["pid"], r["acc"])
            state_set(c, "users:central-remap", "done")
            c.commit()
        if state_get(c, "jobs:lead-not-tech") != "done":
            # b450: a planner/admin set as a job's "technician" (a project task given to its
            # planner) made a board column nobody can save into. Work not started yet goes
            # back to the pool; work somebody already started is left alone.
            c.execute("""UPDATE jobs SET lead_tech=NULL WHERE lead_tech IN
                    (SELECT id FROM users WHERE role<>'technician')
                  AND status IN ('Reported','WaitingAssignment','WaitingApproval','Assigned')""")
            c.execute("""UPDATE pm_elec SET tech=NULL WHERE tech IN
                    (SELECT id FROM users WHERE role<>'technician')
                  AND COALESCE(started_at,'')='' AND COALESCE(done_at,'')=''""")
            state_set(c, "jobs:lead-not-tech", "done")
            c.commit()
    except Exception:
        pass


def elec_items(c, ids):
    """The subset of these pm_items ids that are electrical."""
    ids = [int(i) for i in ids if i]
    out = set()
    for k in range(0, len(ids), 400):
        ch = ids[k:k + 400]
        if not ch:
            continue
        for r in c.execute("SELECT id FROM pm_items WHERE COALESCE(elec,0)=1 AND id IN (%s)"
                           % ",".join("?" * len(ch)), ch):
            out.add(r["id"])
    return out


def counts(c, fac):
    """{(template_id, freq): (all, electrical)} over the active checklist of one plant."""
    out = {}
    for r in c.execute("""SELECT i.template_id tid, i.freq freq, COUNT(*) n,
                SUM(CASE WHEN COALESCE(i.elec,0)=1 THEN 1 ELSE 0 END) e
            FROM pm_items i JOIN pm_templates t ON t.id=i.template_id
            WHERE t.factory_id=? AND COALESCE(i.active,1)=1 GROUP BY i.template_id, i.freq""", (fac,)):
        out[(r["tid"], r["freq"])] = (r["n"] or 0, r["e"] or 0)
    return out


def plant_has_elec(c, fac):
    r = c.execute("""SELECT 1 FROM pm_items i JOIN pm_templates t ON t.id=i.template_id
        WHERE t.factory_id=? AND COALESCE(i.elec,0)=1 AND COALESCE(i.active,1)=1 LIMIT 1""",
                  (fac,)).fetchone()
    return bool(r)


def state_of(c, jid):
    r = c.execute("SELECT * FROM pm_elec WHERE job_id=?", (jid,)).fetchone()
    if not r:
        return None
    d = dict(r)
    nm = user_names(c)
    d["tech_name"] = nm.get(str(d.get("tech") or ""), "")
    d["done_name"] = nm.get(str(d.get("done_by") or ""), "")
    return d


def open_points(c, job):
    """How many electrical points of this job are still unanswered (0 = nothing owed)."""
    try:
        cl = pm.job_checklist(c, job)
    except Exception:
        cl = None
    return (cl or {}).get("el_missing_n", 0)


def accept_block(c, job):
    """Why a PM job may not be accepted yet — '' when it may."""
    if (job.get("jobtype") or "") != "PM":
        return ""
    n = open_points(c, job)
    if n:
        return ("รอช่างไฟฟ้า (วิศวกรรมส่วนกลาง) ตรวจอีก %d ข้อ — ยังตรวจรับไม่ได้ / waiting for "
                "Central Electrical: %d electrical point(s) not answered yet" % (n, n))
    try:                                              # b659: sent back, not submitted again yet
        r = c.execute("SELECT COALESCE(reopened_at,'') ro, COALESCE(done_at,'') d FROM pm_elec WHERE job_id=?",
                      (job["id"],)).fetchone()
        if r and r["ro"] and not r["d"]:
            return ("ส่วนไฟฟ้าถูกตีกลับ — รอช่างไฟฟ้าส่วนกลางส่งงานใหม่ / the electrical part was sent back —"
                    " waiting for Central Electrical to submit it again")
    except Exception:
        pass
    return ""


def parts(c, job, cl=None):
    """b422 — the two halves of one PM job, as the planner needs to see them.

    mechanical: the plant crew's points; finished when the plant crew pressed Stop
                (status ServiceCompleted/Done) — or there are none.
    electrical: Central Electrical's points; finished when every one is answered.
    The PM record can be signed only when both are finished."""
    if (job.get("jobtype") or "") != "PM":
        return None
    if cl is None:
        cl = pm.job_checklist(c, job)
    if not cl:
        return None
    items = cl.get("items") or []
    gen = [i for i in items if not i.get("elec")]
    m_total, e_total = len(gen), cl.get("el_total", 0)
    m_done = sum(1 for i in gen if i.get("result") in ("OK", "NG"))
    m_ok = (job.get("status") in ("ServiceCompleted", "Done")) or m_total == 0
    e_done = cl.get("el_done", 0)
    st = cl.get("elec_state") or {}
    return {"m_total": m_total, "m_done": m_done, "m_ok": bool(m_ok),
            "e_total": e_total, "e_done": e_done, "e_ok": e_done >= e_total,
            "ce_name": st.get("done_name") or st.get("tech_name") or "",
            "ce_done_at": st.get("done_at") or "", "ce_started_at": st.get("started_at") or ""}


def _ce_techs(c, fac=None):
    ensure_teams(c)
    q = ("SELECT id,name,username FROM users WHERE active=1 AND role='technician'"
         " AND (COALESCE(team,'')='CE' OR " + team_sql("CE") + ")")         # b691
    a = ()
    if fac is not None:
        q += " AND (factory_id=? OR COALESCE(factory_id,0)=0)"
        a = (fac,)
    return [{"id": r["id"], "name": r["name"] or r["username"], "username": r["username"]}
            for r in c.execute(q + " ORDER BY name", a)]


def _jobs_for(c, fac, frm, to):
    """PM jobs on these days, by (machine_id, day) — the key _make_pm_job dedups on."""
    out = {}
    for r in c.execute("""SELECT j.id,j.jobid,j.status,j.machine_id,j.planned_date,j.due_date,j.pm_freq
            FROM jobs j JOIN machines m ON m.id=j.machine_id
            WHERE j.jobtype='PM' AND m.factory_id=? AND j.status NOT IN ('Cancelled','Rejected')
              AND ((j.planned_date>=? AND j.planned_date<=?) OR (j.due_date>=? AND j.due_date<=?))""",
                       (fac, frm, to, frm, to)):
        for d in {(r["planned_date"] or "")[:10], (r["due_date"] or "")[:10]}:
            if d:
                out.setdefault((r["machine_id"], d), dict(r))
                # b682: the same PM moved to another day of its period is still that
                # occurrence's job — keyed by (machine, freq, period) as a fallback
                out.setdefault((r["machine_id"], r["pm_freq"] or "", _period(r["pm_freq"], d)), dict(r))
    return out


def _period(freq, d):
    """The week (weekly) or month (everything longer) a PM day belongs to."""
    try:
        dd = date.fromisoformat(d[:10])
    except Exception:
        return d
    if (freq or "") in ("", "weekly", "w"):
        return "W" + (dd - timedelta(days=dd.weekday())).isoformat()
    return "M" + d[:7]


_STUCK_DONE = False


def reopen_stuck(c):
    """b682 — all-electrical PMs sent back before b659 (or with the plant part only) kept
    their electrical part marked done: the electrical screen said "Completed", there is no
    plant technician on them, so nobody could ever finish them again. Reopen their
    electrical part so the CE technician can redo it (and sign it). Once a server start."""
    global _STUCK_DONE
    if _STUCK_DONE:
        return
    _STUCK_DONE = True
    try:
        n = 0
        for r in c.execute("""SELECT j.id FROM jobs j JOIN pm_elec e ON e.job_id=j.id
                WHERE j.jobtype='PM' AND j.status='Rework' AND COALESCE(e.done_at,'')<>''""").fetchall():
            j = job_row(c, r["id"])
            cl = pm.job_checklist(c, j) or {}
            if cl.get("el_total") and cl.get("total") == cl.get("el_total"):
                c.execute("UPDATE pm_elec SET done_at='', done_by=NULL, reopened_at=? WHERE job_id=?", (now(), r["id"]))
                c.execute("UPDATE jobs SET sign_elec='' WHERE id=?", (r["id"],))
                n += 1
        # rows written without a plant: take it from the job's machine
        c.execute("""UPDATE pm_elec SET factory_id=(SELECT m.factory_id FROM jobs j JOIN machines m ON m.id=j.machine_id
                     WHERE j.id=pm_elec.job_id) WHERE factory_id IS NULL OR factory_id=0""")
        c.commit()
        if n:
            import logging
            logging.getLogger("cmms").info("[elec] b682: %d sent-back electrical PM(s) reopened", n)
    except Exception as e:
        import logging
        logging.getLogger("cmms").warning("[elec] reopen_stuck: %s", e)


@router.get("/plan")
async def plan(req: Request, d_from: str = "", d_to: str = ""):
    """The electrical PM programme of the plant the caller is in: every PM occurrence that
    holds at least one electrical point, with the job (if raised) and the CE technician."""
    u = require_role(req, "planner", "admin", "manager", "technician")
    fac = _fac(u)
    td = today()
    frm = (d_from or ELEC_START)[:10]
    to = (d_to or (date.fromisoformat(td) + timedelta(days=31)).isoformat())[:10]
    frm = max(frm, ELEC_START)
    with closing(db()) as c:
        pm._ensure(c)
        cf = count_from(c)
        occ = pm._occurrences(c, fac, date.fromisoformat(frm), date.fromisoformat(to)) if frm <= to else []
        m2t = pm._match_all(c, fac)
        tname = {r["id"]: r["machine_type"] for r in c.execute(
            "SELECT id,machine_type FROM pm_templates WHERE factory_id=?", (fac,))}
        items = {}
        for r in c.execute("""SELECT i.template_id tid,i.freq,i.seq,i.item FROM pm_items i
                JOIN pm_templates t ON t.id=i.template_id WHERE t.factory_id=? AND COALESCE(i.elec,0)=1
                AND COALESCE(i.active,1)=1 ORDER BY i.seq""", (fac,)):
            items.setdefault((r["tid"], r["freq"]), []).append([r["seq"], r["item"]])
        cnt = counts(c, fac)
        reopen_stuck(c)
        jobs = _jobs_for(c, fac, frm, to)
        # b682: by the job, whatever plant the pm_elec row was written with — a row written
        # by a send-back (factory_id taken from the job, often empty) was not found, and the
        # technician given that part showed as "— none —" again on the plan
        _ids = sorted({j["id"] for j in jobs.values()}) or [0]
        st = {}
        for k in range(0, len(_ids), 500):
            _ch = _ids[k:k + 500]
            for r in c.execute("SELECT * FROM pm_elec WHERE job_id IN (%s)" % ",".join("?" * len(_ch)), _ch):
                st[r["job_id"]] = dict(r)
        names = user_names(c)
        days, summ = {}, {"due": 0, "done": 0, "late": 0, "not_counted": 0}
        for o in occ:
            if o.get("cm"):
                continue
            tid = m2t.get(o["machine_id"])
            el = items.get((tid, o["freq"]))
            if not el:
                continue
            j = jobs.get((o["machine_id"], o["date"])) or jobs.get((o["machine_id"], o["freq"], _period(o["freq"], o["date"])))
            cl = None
            if j:
                try:
                    cl = pm.job_checklist(c, job_row(c, j["id"]))
                except Exception:
                    cl = None
            s = st.get(j["id"]) if j else None
            el_left = (cl or {}).get("el_missing_n", len(el)) if j else len(el)
            done = bool(j) and el_left == 0
            counted = o["date"] >= cf
            row = {"machine_id": o["machine_id"], "code": o["code"], "name": o["name"],
                   "group": tname.get(tid, ""), "freq": o["freq"],
                   "freq_label": pm.FREQ_LABEL.get(o["freq"], o["freq"]),
                   "n_all": (cnt.get((tid, o["freq"])) or (0, 0))[0], "n_el": len(el), "el": el,
                   "el_left": el_left, "done": done, "counted": counted,
                   "line": o.get("line") or "", "floor": o.get("floor") or "",
                   "job": ({"id": j["id"], "jobid": j["jobid"], "status": j["status"]} if j else None),
                   "tech": (s or {}).get("tech"), "tech_name": names.get(str((s or {}).get("tech") or ""), ""),
                   "started_at": (s or {}).get("started_at") or "", "done_at": (s or {}).get("done_at") or ""}
            days.setdefault(o["date"], []).append(row)
            if not counted:
                summ["not_counted"] += 1
            elif o["date"] <= td:
                summ["due"] += 1
                if done:
                    summ["done"] += 1
                elif o["date"] < td:
                    summ["late"] += 1
        techs = _ce_techs(c, fac)
    return {"factory_id": fac, "start": ELEC_START, "count_from": cf, "from": frm, "to": to,
            "days": days, "summary": summ, "techs": techs, "has_elec": bool(items)}


@router.post("/assign")
async def assign(req: Request):
    """Give the electrical part of one PM occurrence to a CE technician. Raises the PM job
    when nobody has yet — the same job the plant's planner would raise, on the same day."""
    u = require_role(req, "planner", "admin")
    b = await req.json()
    fac = _fac(u)
    try:
        mid, freq, d = int(b.get("machine_id")), str(b.get("freq") or ""), str(b.get("date") or "")[:10]
    except (TypeError, ValueError):
        raise HTTPException(400, "machine_id, freq and date are required")
    tech = b.get("tech")
    tech = int(tech) if str(tech or "").isdigit() else None
    from .teams import _make_pm_job
    with closing(db()) as c:
        pm._ensure(c)
        if tech and tech not in ce_ids(c):                                  # b691: + ticked CE
            raise HTTPException(400, "เลือกได้เฉพาะช่างทีมไฟฟ้าส่วนกลาง / only a Central Electrical technician")
        m2t = pm._match_all(c, fac)
        tname = {r["id"]: r["machine_type"] for r in c.execute(
            "SELECT id,machine_type FROM pm_templates WHERE factory_id=?", (fac,))}
        jid = b.get("job_id") or _make_pm_job(c, fac, mid, freq, u["id"], d, m2t, tname)
        if not jid:
            raise HTTPException(400, "เครื่องนี้ไม่มีเช็คลิสต์ / this machine has no checklist")
        ex = c.execute("SELECT job_id FROM pm_elec WHERE job_id=?", (jid,)).fetchone()
        if ex:
            c.execute("UPDATE pm_elec SET tech=?, assigned_by=?, assigned_at=? WHERE job_id=?",
                      (tech, u["id"], now(), jid))
        else:
            c.execute("INSERT INTO pm_elec(job_id,factory_id,tech,assigned_by,assigned_at) VALUES(?,?,?,?,?)",
                      (jid, fac, tech, u["id"], now()))
        try:
            from .chat import log_job_event
            who = user_names(c).get(str(tech or ""), "")
            log_job_event(c, jid, u["id"], ("⚡ งานไฟฟ้า → %s / electrical part → %s" % (who, who)) if tech
                          else "⚡ งานไฟฟ้า — ยกเลิกการมอบหมาย / electrical part unassigned")
        except Exception:
            pass
        c.commit()
        if tech:
            try:
                from .push import notify_users
                j = job_row(c, jid)
                notify_users([tech], "⚡ งาน PM ไฟฟ้า / Electrical PM", f"{j['jobid']} {j.get('mcode') or ''}",
                             f"/?elec={jid}")
            except Exception:
                pass
    return {"ok": True, "job_id": jid}


@router.get("/mine")
async def mine(req: Request):
    """A CE technician's list in the plant he is signed into: what he was given, then
    the electrical work nobody has been given yet (from the start of the programme)."""
    u = require_role(req, "technician", "planner", "admin")
    fac = _fac(u)
    td = today()
    with closing(db()) as c:
        pm._ensure(c)
        reopen_stuck(c)
        cf = count_from(c)
        rows = c.execute("""SELECT j.id FROM jobs j JOIN machines m ON m.id=j.machine_id
            WHERE j.jobtype='PM' AND m.factory_id=? AND j.status NOT IN ('Cancelled','Rejected','Done')
              AND COALESCE(NULLIF(j.planned_date,''),j.due_date) >= ?
              AND COALESCE(NULLIF(j.planned_date,''),j.due_date) <= ?
            ORDER BY COALESCE(NULLIF(j.planned_date,''),j.due_date), j.id""",
                         (fac, ELEC_START, (date.fromisoformat(td) + timedelta(days=7)).isoformat())).fetchall()
        st = {r["job_id"]: dict(r) for r in c.execute("SELECT * FROM pm_elec WHERE factory_id=?", (fac,))}
        names = user_names(c)
        mineL, freeL, doneL = [], [], []
        me = u["id"]
        for r in rows:
            j = job_row(c, r["id"])
            cl = pm.job_checklist(c, j)
            if not cl or not cl.get("el_total"):
                continue
            s = st.get(j["id"]) or {}
            d = (j.get("planned_date") or j.get("due_date") or "")[:10]
            row = {"id": j["id"], "jobid": j["jobid"], "status": j["status"], "date": d,
                   "mcode": j.get("mcode") or "", "mname": j.get("mname") or "",
                   "freq": cl["freq"], "label": cl["label"], "el_total": cl["el_total"],
                   "el_left": cl["el_missing_n"], "gen_total": cl["total"] - cl["el_total"],
                   "tech": s.get("tech"), "tech_name": names.get(str(s.get("tech") or ""), ""),
                   "started_at": s.get("started_at") or "", "late": d < td, "counted": d >= cf,
                   # b5xx: the technician's 3-tab job list shows these beside his CM / BD /
                   # PM work, grouped by day and floor, with the machine's class
                   "machine_id": j.get("machine_id"), "pm_freq": j.get("pm_freq") or "",
                   "priority": j.get("priority"), "created_at": j.get("created_at") or "",
                   "mcrit": (c.execute("SELECT COALESCE(criticality,'') k FROM machines WHERE id=?",
                                       (j.get("machine_id"),)).fetchone() or {"k": ""})["k"]}
            if s.get("done_at"):
                continue                     # stopped: listed under Completed below
            if not cl["el_missing_n"] and not s.get("started_at"):
                continue                     # answered before Central Electrical existed
            if s.get("tech") == me:
                mineL.append(row)
            elif not s.get("tech"):
                freeL.append(row)
        # b423: the CE technician's Completed tab — his stopped electrical parts, waiting
        # for the planner (job not accepted yet), plus the last 7 days of accepted ones
        wk = (date.fromisoformat(td) - timedelta(days=7)).isoformat()
        mon = td[:7] + "-01"
        kpi = {"done": 0, "ontime": 0, "late": 0, "open_late": sum(1 for r in mineL if r["late"] and r["counted"])}
        for s in c.execute("""SELECT e.*, j.jobid, j.status, j.planned_date, j.due_date, j.pm_freq,
                    m.code mcode, m.name mname, j.machine_id, j.priority, j.created_at jcreated,
                    COALESCE(m.criticality,'') mcrit
                FROM pm_elec e JOIN jobs j ON j.id=e.job_id JOIN machines m ON m.id=j.machine_id
                WHERE m.factory_id=? AND COALESCE(e.done_at,'')<>'' AND (e.done_by=? OR e.tech=?)
                ORDER BY e.done_at DESC""", (fac, me, me)):
            s = dict(s)
            d = (s.get("planned_date") or s.get("due_date") or "")[:10]
            on = s["done_at"][:10] <= d if d else True
            if s["done_at"][:10] >= mon and d >= cf:
                kpi["done"] += 1
                kpi["ontime" if on else "late"] += 1
            if s["status"] == "Done" and s["done_at"][:10] < wk:
                continue
            doneL.append({"id": s["job_id"], "jobid": s["jobid"], "status": s["status"], "date": d,
                          "mcode": s.get("mcode") or "", "mname": s.get("mname") or "",
                          "freq": s.get("pm_freq") or "", "done_at": s["done_at"], "ontime": on,
                          "accepted": s["status"] == "Done", "plant_done": s["status"] in ("ServiceCompleted", "Done"),
                          "machine_id": s.get("machine_id"), "priority": s.get("priority"),
                          "created_at": s.get("jcreated") or "", "mcrit": s.get("mcrit") or ""})
    return {"mine": mineL, "open": freeL, "done_today": doneL, "completed": doneL, "kpi": kpi, "count_from": cf}


@router.post("/{jid}/start")
async def start(jid: int, req: Request):
    """The CE technician is at the machine. Only now can the electrical points be ticked —
    the same rule the plant technician's Start applies to his."""
    u = user_from(req)
    if u["role"] not in ("technician", "planner", "admin") or (u["role"] == "technician" and not is_ce(u)):
        raise HTTPException(403, "เฉพาะช่างไฟฟ้าส่วนกลาง / Central Electrical technicians only")
    with closing(db()) as c:
        pm._ensure(c)
        from .jobs import _job_in_factory
        j = _job_in_factory(c, jid, u)
        if (j.get("jobtype") or "") != "PM":
            raise HTTPException(400, "not a PM job")
        if j["status"] in ("Done", "Rejected", "Cancelled"):
            raise HTTPException(409, "งานนี้ปิดแล้ว / this job is closed")
        fac = c.execute("SELECT factory_id FROM machines WHERE id=?", (j["machine_id"],)).fetchone()
        fac = fac["factory_id"] if fac else _fac(u)
        s = c.execute("SELECT * FROM pm_elec WHERE job_id=?", (jid,)).fetchone()
        if s and s["tech"] and s["tech"] != u["id"] and u["role"] == "technician":
            who = user_names(c).get(str(s["tech"]), "")
            raise HTTPException(409, f"งานไฟฟ้านี้มอบหมายให้ {who} / this electrical part is assigned to {who}")
        if s:
            c.execute("UPDATE pm_elec SET tech=COALESCE(tech,?), started_at=CASE WHEN COALESCE(started_at,'')='' THEN ? ELSE started_at END WHERE job_id=?",
                      (u["id"], now(), jid))
        else:
            c.execute("INSERT INTO pm_elec(job_id,factory_id,tech,assigned_by,assigned_at,started_at) VALUES(?,?,?,?,?,?)",
                      (jid, fac, u["id"], u["id"], now(), now()))
        try:
            from .chat import log_job_event
            log_job_event(c, jid, u["id"], "⚡ เริ่มตรวจงานไฟฟ้า / electrical check started — "
                          + (user_names(c).get(str(u["id"]), u.get("name") or "")))
        except Exception:
            pass
        c.commit()
    return {"ok": True}


@router.post("/{jid}/done")
async def done(jid: int, req: Request):
    """Submit the electrical part. Every electrical point answered, a remark on every NG.
    When the job has no plant points at all, this closes the job (ServiceCompleted)."""
    u = user_from(req)
    if u["role"] not in ("technician", "planner", "admin") or (u["role"] == "technician" and not is_ce(u)):
        raise HTTPException(403, "เฉพาะช่างไฟฟ้าส่วนกลาง / Central Electrical technicians only")
    with closing(db()) as c:
        pm._ensure(c)
        from .jobs import _job_in_factory
        j = _job_in_factory(c, jid, u)
        cl = pm.job_checklist(c, j)
        if not cl or not cl.get("el_total"):
            raise HTTPException(400, "งานนี้ไม่มีข้อไฟฟ้า / this job has no electrical points")
        if cl["el_missing"]:
            raise HTTPException(409, "ยังตรวจไม่ครบ ข้อ %s / not answered yet: no. %s"
                                % (", ".join(map(str, cl["el_missing"])), ", ".join(map(str, cl["el_missing"]))))
        if cl["el_ng_no_remark"]:
            raise HTTPException(409, "ข้อที่ NG ต้องใส่หมายเหตุ — ข้อ %s / an NG needs a remark — no. %s"
                                % (", ".join(map(str, cl["el_ng_no_remark"])), ", ".join(map(str, cl["el_ng_no_remark"]))))
        # b682: the electrical part is signed by the one who did it before it counts as done —
        # PMs were sent back for "no performer signature" because Stop never asked for one
        _sg = c.execute("SELECT COALESCE(sign_elec,'') s FROM jobs WHERE id=?", (jid,)).fetchone()
        if not (_sg and _sg["s"]):
            raise HTTPException(409, "กรุณาเซ็นชื่อก่อนหยุดงานไฟฟ้า / sign the electrical part before Stop")
        fac = c.execute("SELECT factory_id FROM machines WHERE id=?", (j["machine_id"],)).fetchone()
        fac = fac["factory_id"] if fac else _fac(u)
        if c.execute("SELECT 1 FROM pm_elec WHERE job_id=?", (jid,)).fetchone():
            c.execute("UPDATE pm_elec SET done_at=?, done_by=?, tech=COALESCE(tech,?), reopened_at='' WHERE job_id=?",
                      (now(), u["id"], u["id"], jid))
        else:
            c.execute("INSERT INTO pm_elec(job_id,factory_id,tech,assigned_by,assigned_at,started_at,done_at,done_by)"
                      " VALUES(?,?,?,?,?,?,?,?)", (jid, fac, u["id"], u["id"], now(), now(), now(), u["id"]))
        names = user_names(c)
        who = names.get(str(u["id"]), u.get("name") or "")
        from .chat import log_job_event
        el_ng = sum(1 for i in cl["items"] if i.get("elec") and i["result"] == "NG")
        log_job_event(c, jid, u["id"], f"⚡ งานไฟฟ้าเสร็จ / electrical part done — {who} · "
                                       f"OK {cl['el_total'] - el_ng} · NG {el_ng}")
        closed = False
        # all-electrical job: the CE Submit is the job's finish
        if cl["total"] == cl["el_total"] and j["status"] not in ("ServiceCompleted", "Done"):
            c.execute("UPDATE jobs SET status='ServiceCompleted', progress=100, done_at=COALESCE(done_at,?),"
                      " started_at=COALESCE(started_at,?) WHERE id=?", (now(), now(), jid))
            rec = f"{j.get('mcode') or j['jobid']}_{now()[:10]}"
            note = f"PM {cl['label']} · {cl['total']} รายการ · OK {cl['total'] - cl['ng']} · NG {cl['ng']}"
            c.execute("UPDATE jobs SET report_name=?, solution=? WHERE id=?", (rec[:120], note, jid))
            # an all-electrical PM has no plant technician: its performer's signature is the
            # electrical one, so the sheet's "ช่างผู้ทำงาน" box is not left empty
            c.execute("UPDATE jobs SET sign_tech=CASE WHEN COALESCE(sign_tech,'')='' THEN sign_elec ELSE sign_tech END,"
                      " lead_tech=COALESCE(lead_tech,?) WHERE id=?", (u["id"], jid))
            log_status(c, jid, "ServiceCompleted", u["id"])
            set_stage(c, jid)
            closed = True
        c.commit()
        # whoever accepts PM in this plant is told when the job is now ready to accept
        row = job_row(c, jid)
        if row["status"] == "ServiceCompleted":
            try:
                from .push import notify_users
                pl = [r["id"] for r in c.execute(
                    "SELECT id FROM users WHERE role IN ('planner','admin') AND active=1 AND COALESCE(team,'')<>'CE'"
                    " AND (factory_id=? OR COALESCE(factory_id,0)=0)", (fac,))]
                if pl:
                    notify_users(pl, "PM completed - please accept", f"{row['jobid']} {row.get('mcode') or ''}",
                                 f"/?job={jid}")
            except Exception:
                pass
    return {"ok": True, "closed": closed}


# ── b417: what a Central Electrical PLANNER works from ───────────────────────────
# Decided with the plant 2026-10-05: the CE planner's Jobs page and CM Plan show the
# work whose trade is Electrical, Other or not yet known — the plant and CE planners
# both see "Other / unknown" and whoever gives it a crew first has it — plus the PM
# jobs that carry an electrical point. Mechanical, Instrument and Process stay with the
# plant.
CE_TRADES = ("Electrical", "Other", "")

# b594: the departments a planner can give a job. Two of them are the old trade names under a
# new label; everything that compares trades (CE routing, KPI, colours) uses the old name.
DEPARTMENTS = ("Mechanical", "Electrical & Control", "Automation", "IT", "Air Conditioning",
               "Civil", "Utility", "Other")
_CANON = {"Electrical & Control": "Electrical", "Air Conditioning": "Air Condition"}


def canon_trade(t):
    t = (t or "").strip()
    return _CANON.get(t, t)


def job_trade(j, pt_cat=""):
    """The job's trade: the planner's department if one was set, else the problem type's."""
    return canon_trade(j.get("trade")) or pt_cat or (j.get("fault_category") or "")


def is_ce_planner(u):
    return is_ce(u) and u.get("role") == "planner"


def ce_ids(c, fac=None):
    """Central technicians — with `fac`, only those filed under that plant or all plants
    (b433: a Central technician filed under BFLPC is not offered on the BFL board)."""
    ensure_teams(c)
    _w = "(COALESCE(team,'')='CE' OR %s)" % team_sql("CE")      # b691: + ticked Central Electrical
    if fac is None:
        return {r["id"] for r in c.execute(
            "SELECT id FROM users WHERE " + _w + " AND role='technician'")}
    return {r["id"] for r in c.execute(
        "SELECT id FROM users WHERE " + _w + " AND role='technician' AND active=1"
        " AND (factory_id=? OR COALESCE(factory_id,0)=0)", (fac,))}


class CeFilter:
    """ok(job) — does this job belong on a CE planner's screens? Caches per plant."""

    def __init__(self, c):
        self.c = c
        self._pt, self._cnt, self._m2t, self._mf = {}, {}, {}, {}

    def _fac_of(self, j):
        mid = j.get("machine_id")
        if mid:
            if mid not in self._mf:
                r = self.c.execute("SELECT factory_id FROM machines WHERE id=?", (mid,)).fetchone()
                self._mf[mid] = r["factory_id"] if r else None
            return self._mf[mid]
        return j.get("factory_id")

    def trade(self, j):
        fac = self._fac_of(j)
        if fac not in self._pt:
            self._pt[fac] = {r["name"]: (r["category"] or "") for r in self.c.execute(
                "SELECT name,category FROM problem_types WHERE factory_id=?", (fac,))}
        return job_trade(j, self._pt[fac].get(j.get("problem_type") or ""))      # b594

    def pm_elec(self, j):
        fac = self._fac_of(j)
        if fac not in self._cnt:
            self._cnt[fac] = counts(self.c, fac)
            from . import pm as _pm
            self._m2t[fac] = _pm._match_all(self.c, fac)
        tid = self._m2t[fac].get(j.get("machine_id"))
        return (self._cnt[fac].get((tid, (j.get("pm_freq") or "weekly"))) or (0, 0))

    def ok(self, j):
        if (j.get("jobtype") or "").upper() == "PM":
            return self.pm_elec(j)[1] > 0
        return self.trade(j) in CE_TRADES


# ── b421: the other side — the plants' own planners ───────────────────────────────
# Decided 2026-10-07: on BFL and BFLPC (the plants Central Electrical covers) the
# plant's planners and managers see every job EXCEPT corrective work whose trade is
# Electrical — that is Central Electrical's. Other / unknown stays visible to both.
# PM jobs stay: the plant crew still does their plant points.
# b657 (2026-12-11): BFLFP too — all three plants. Electrical CM / BD leaves the plant's planning
# (Jobs, CM plan, crew board) wherever it is, and goes to Central Electrical.
CE_PLANTS = (1, 2, 3)


def plant_ok(f, j):
    if (j.get("jobtype") or "").upper() == "PM":
        return True
    if f._fac_of(j) not in CE_PLANTS:
        return True
    return f.trade(j) != "Electrical"


def on_crew(job, u):
    """b428 — is this login on the job's PLANT crew (lead or helper)? A Central technician
    the plant planner put on a job works it like the plant crew does: the whole sheet,
    on the job's own Start/Stop."""
    try:
        from .db import db as _db
        from contextlib import closing as _cl
        from .jobs import _tech_ids
        with _cl(_db()) as _c:
            mine = set(_tech_ids(_c, u))          # this login and the people booked through it
    except Exception:
        mine = {int(u.get("id") or 0)}
    me = int(u.get("id") or 0)
    ids = {int(job.get("lead_tech") or 0)} | {int(x) for x in str(job.get("helpers") or "")
                                             .replace(";", ",").split(",") if x.strip().isdigit()}
    return bool(me) and bool(ids & mine)


def all_elec(f, j):
    """b423 — a PM job with ONLY electrical points (e.g. PRM-2609-626, one point: tighten
    the motor terminals). The plant crew has nothing to do on it, so it is not theirs to
    carry in My jobs or in their open-job count; Central Electrical's Stop closes it."""
    if (j.get("jobtype") or "").upper() != "PM":
        return False
    d = (j.get("planned_date") or j.get("due_date") or "")[:10]
    if d and d < ELEC_START:
        return False
    n, e = f.pm_elec(j)
    return n > 0 and n == e


# ── b599: CENTRAL AIR CONDITIONING (users.team = 'AC') ──────────────────────────────
# Decided 2026-11-25: like Central Electrical, but for whole machines and on all three
# plants. An AC job is
#   * a PM job on a machine whose PM sheet (pm_templates) is the air-conditioning team's
#     (pm_templates.team = 'AC' — seeded once from the sheet names: AIR CONDITIONER …,
#     คอยเย็นแอร์), or
#   * corrective work whose department is Air Conditioning.
# The AC planner's lists, calendar and board show only those; every other planner and
# manager stops seeing them. AC technicians are the only ones offered on the AC board.
AC = "AC"
AC_TRADE = "Air Condition"
AC_TRADES = (AC_TRADE, "Utility")     # b664: Utility work goes to the air-con team too
import re as _re
_AC_NAME = _re.compile(r"AIR\s*CON|แอร์|เครื่องปรับอากาศ", _re.I)   # b602: + เครื่องปรับอากาศ (BFLFP)


# b694: SERVICE TEAMS — central teams that own whole departments of work, each with its own
# planner, board, menu and dashboard. Air-con (b599) was the first; IT follows the same rules.
#   code: (departments it owns, board key offset, its PM sheets' pm_templates.team)
SVC = {"AC": ((AC_TRADE, "Utility"), 1000), "IT": (("IT",), 2000)}
SVC_ALL_TRADES = tuple(t for v in SVC.values() for t in v[0])


def svc_team(u):
    t = (u.get("team") or "")
    return t if t in SVC else None


def svc_of_trade(trade):
    """The service team that owns this (canonical) department, or None."""
    for k, v in SVC.items():
        if trade in v[0]:
            return k
    return None


def is_ac(u):
    # b694: any service team (Air-con, IT) — "not the plant, not Central Electrical"
    return svc_team(u) is not None


def is_ac_planner(u):
    return is_ac(u) and u.get("role") == "planner"


# ── b709: DEPARTMENTS — Mechanical (the plant planner), Electrical (Central Electrical),
# Air-con, IT. Decided 2026-12-24, one fixed rule for every planner:
#   * FULL on his own team's department — plus any extra ticked on his account (users.teams,
#     planners only: hor = Mechanical + Air-con);
#   * every OTHER department's Jobs list is VIEW ONLY — he can open a job and read it, but
#     nothing he sends there may change anything (any request other than GET is refused);
#   * the other departments' Planning / PM / CM / Dashboard / Reports are not in his menu.
# Admin and Engineering Center keep everything.
DEPT_TEAM = {"M": "", "E": "CE", "A": "AC", "I": "IT"}
_CODE2D = {"M": "M", "": "M", "CE": "E", "AC": "A", "IT": "I"}
_PARAM_D = (("ac", "A"), ("it", "I"), ("ce", "E"), ("mech", "M"))
DEPT_NAME = {"M": "Mechanical (Mech-Plan)", "E": "Electrical (Elec-Plan)",
             "A": "Air-con (Air-Con Plan)", "I": "IT (IT-Plan)"}


def depts_of(u):
    """The departments this login may CHANGE work in."""
    if u.get("role") in ("admin", "engcenter"):
        return {"M", "E", "A", "I"}
    s = {_CODE2D.get(u.get("team") or "", "M")}
    if u.get("role") == "planner":
        for x in str(u.get("teams") or "").split(","):
            x = x.strip()
            if x and x in _CODE2D:
                s.add(_CODE2D[x])
    return s


def _view_only_msg(d):
    n = DEPT_NAME.get(d, d)
    return ("ดูได้อย่างเดียว — งานของแผนก %s แก้ไขจากบัญชีนี้ไม่ได้ / view only — %s work"
            " can't be changed from this login" % (n, n))


def as_ac(req, u):
    """b601: an admin working in the ❄️ Air-con Planning menu (?ac=1) sees the screens the
    AC planner sees. Only for deciding WHAT to show — never for permissions.
    b660 / b663 / b694: …likewise ⚡ Electrical (?ce=1), Mechanical (?mech=1), 💻 IT (?it=1).
    b709: a planner may use the same switches for his OWN extra departments (full), and for
    any other department to READ its jobs — anything but a GET is refused."""
    try:
        want = next((d for p, d in _PARAM_D if req.query_params.get(p) == "1"), None)
    except Exception:
        return u
    if not want:
        return u
    role = u.get("role")
    if role == "admin":
        return dict(u, team=DEPT_TEAM[want], role="planner")
    if role != "planner":
        return u
    if want not in depts_of(u) and (getattr(req, "method", "GET") or "GET").upper() != "GET":
        raise HTTPException(403, _view_only_msg(want))
    return dict(u, team=DEPT_TEAM[want], role="planner", teams="")


def job_depts(c, j):
    """The departments a job belongs to. A PM with electrical points is Mechanical AND
    Electrical, and so is other / unknown corrective work — both lists show it."""
    j = dict(j)
    if j.get("factory_id") is None:
        r = c.execute("SELECT COALESCE(m.factory_id, x.factory_id) f FROM jobs x LEFT JOIN machines m"
                      " ON m.id=x.machine_id WHERE x.id=?", (j.get("id"),)).fetchone()
        j["factory_id"] = r["f"] if r else None
    for t, d in (("AC", "A"), ("IT", "I")):
        try:
            if AcFilter(c, t).ok(j):
                return {d}
        except Exception:
            pass
    f, s = CeFilter(c), set()
    try:
        if plant_ok(f, j):
            s.add("M")
        if f.ok(j):
            s.add("E")
    except Exception:
        s.add("M")
    return s or {"M"}


def dept_guard(c, u, jid):
    """b709: refuse a planner's change to another department's job — it is view only."""
    if u.get("role") != "planner":
        return
    own = depts_of(u)
    if own >= {"M", "E", "A", "I"}:
        return
    r = c.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    if not r:
        return
    d = job_depts(c, r)
    if not (d & own):
        raise HTTPException(403, _view_only_msg(sorted(d)[0]))


def ac_ids(c, fac=None, team="AC"):
    """Technicians of a service team (b694: team = 'AC' or 'IT'; None = of any)."""
    ensure_teams(c)
    if team is None:
        out = set()
        for k in SVC:
            out |= ac_ids(c, fac, k)
        return out
    team = team if team in SVC else "AC"
    q = ("SELECT id FROM users WHERE (COALESCE(team,'')='%s' OR %s)"       # b691: + ticked in the matrix
         " AND role='technician' AND active=1") % (team, team_sql(team))
    if fac is None:
        return {r["id"] for r in c.execute(q)}
    return {r["id"] for r in c.execute(q + " AND (factory_id=? OR COALESCE(factory_id,0)=0)", (fac,))}


def ensure_ac(c):
    """pm_templates.team + the one-off seeding of the air-conditioning sheets."""
    try:
        c.execute("SELECT team FROM pm_templates LIMIT 1")
    except Exception:
        try:
            c.execute("ALTER TABLE pm_templates ADD COLUMN team VARCHAR(8) DEFAULT ''")
        except Exception:
            pass
    from .db import state_set
    if state_get(c, "ac:seed2") != "done":       # b602: re-run once with the wider name list
        for r in c.execute("SELECT id, machine_type FROM pm_templates").fetchall():
            if _AC_NAME.search(r["machine_type"] or ""):
                c.execute("UPDATE pm_templates SET team='AC' WHERE id=?", (r["id"],))
        state_set(c, "ac:seed2", "done")
        c.commit()


def svc_filter(c, u):
    """b694: (job filter, is a service planner). A service planner (Air-con / IT, or the admin
    in that menu) gets HIS team's work; everyone else the filter of ALL service work, to leave out."""
    p = is_ac_planner(u)
    return AcFilter(c, svc_team(u) if p else None), p


def plant_crew_ids(c):
    """b694: technicians ticked plant crew (or with no ticks at all)."""
    ensure_teams(c)
    return {r["id"] for r in c.execute(
        "SELECT id FROM users WHERE role='technician' AND (COALESCE(teams,'')='' OR %s)" % team_sql("M"))}


def ac_templates(c, fac, team="AC"):
    try:
        if team is None:                          # b694: any service team's sheets
            return {r["id"] for r in c.execute(
                "SELECT id FROM pm_templates WHERE factory_id=? AND COALESCE(team,'') IN (%s)"
                % ",".join("'%s'" % k for k in SVC), (fac,))}
        return {r["id"] for r in c.execute(
            "SELECT id FROM pm_templates WHERE factory_id=? AND COALESCE(team,'')=?", (fac, team))}
    except Exception:
        return set()


class AcFilter:
    """ok(job) — is this a service team's job? team='AC' / 'IT' for one team; team=None for
    ANY service team (what the plant and Central Electrical lists leave out). b694"""

    def __init__(self, c, team="AC"):
        self.c, self.f = c, CeFilter(c)
        self.team = team if (team is None or team in SVC) else "AC"
        self.trades = SVC_ALL_TRADES if self.team is None else SVC[self.team][0]
        self._tpl, self._m2t = {}, {}

    def ac_machine(self, fac, mid):
        if fac not in self._tpl:
            self._tpl[fac] = ac_templates(self.c, fac, self.team)
            self._m2t[fac] = pm._match_all(self.c, fac) if self._tpl[fac] else {}
        return bool(mid) and self._m2t[fac].get(mid) in self._tpl[fac]

    def ok(self, j):
        if (j.get("jobtype") or "").upper() == "PM":
            return self.ac_machine(self.f._fac_of(j), j.get("machine_id"))
        return self.f.trade(j) in self.trades          # b664: + Utility · b694: + IT


def scope_of(c, u):
    """The job filter a user's lists go through, or None for no filter."""
    role = u.get("role")
    if role == "technician" and not is_ce(u):
        f = CeFilter(c)
        return lambda j: not all_elec(f, j)
    if is_ac_planner(u):                           # b599 · b694: its own service team
        return AcFilter(c, svc_team(u)).ok
    if is_ce_planner(u):
        f, a = CeFilter(c), AcFilter(c, None)
        return lambda j: f.ok(j) and not a.ok(j)
    if role in ("planner", "manager") and not is_ce(u) and not is_ac(u):
        f, a = CeFilter(c), AcFilter(c, None)
        return lambda j: plant_ok(f, j) and not a.ok(j)
    return None


# ── b604: the ❄️ Air-con dashboard — the plant dashboard read over AC work only ─────────
import time as _time
_ACS = {}


def ac_scope_ids(c, team="AC"):
    """(service-team job ids, machine ids) across all plants — cached a minute per team."""
    _e = _ACS.get(team)
    if _e and _time.time() - _e[0] < 60:
        return _e[1]
    f = AcFilter(c, team)
    mids = set()
    for fac in [r["id"] for r in c.execute("SELECT id FROM factories")]:
        tp = ac_templates(c, fac, team)
        if tp:
            m2t = pm._match_all(c, fac)
            mids |= {m for m, t in m2t.items() if t in tp}
    jids = set()
    for r in c.execute("""SELECT j.id, j.jobtype, j.machine_id, j.problem_type, j.fault_category, j.trade,
                                 COALESCE(m.factory_id, j.factory_id) factory_id
                            FROM jobs j LEFT JOIN machines m ON m.id = j.machine_id"""):
        d = dict(r)
        if (d.get("jobtype") or "").upper() == "PM":
            if d.get("machine_id") in mids:
                jids.add(d["id"])
        elif f.ok(d):
            jids.add(d["id"])
    _ACS[team] = (_time.time(), (jids, mids))
    return _ACS[team][1]


_CES = {"t": 0.0, "v": None}


def ce_scope_ids(c):
    """b670: (Central Electrical job ids, machine ids) across all plants — cached a minute.
    Jobs: what the CE planner's lists show (electrical / other / unknown CM-BD of the CE
    plants, and PMs with electrical points), air-con work left out. Machines: those whose
    PM checklist has an electrical point."""
    if _CES["v"] is not None and _time.time() - _CES["t"] < 60:
        return _CES["v"]
    f, a = CeFilter(c), AcFilter(c, None)
    mids = set()
    for fac in [r["id"] for r in c.execute("SELECT id FROM factories")]:
        tids = {r["tid"] for r in c.execute(
            """SELECT DISTINCT i.template_id tid FROM pm_items i JOIN pm_templates t ON t.id=i.template_id
               WHERE t.factory_id=? AND COALESCE(i.elec,0)=1 AND COALESCE(i.active,1)=1""", (fac,))}
        if tids:
            m2t = pm._match_all(c, fac)
            mids |= {m for m, t in m2t.items() if t in tids}
    jids = set()
    for r in c.execute("""SELECT j.id, j.jobtype, j.machine_id, j.problem_type, j.fault_category, j.trade,
                                 j.pm_freq, j.factory_id FROM jobs j"""):
        d = dict(r)
        try:
            if f.ok(d) and not a.ok(d):
                jids.add(d["id"])
        except Exception:
            pass
    _CES.update(t=_time.time(), v=(jids, mids))
    return _CES["v"]


def install_ac_scope(app):
    """Dashboard / KPI calls of the AC planner, or of an admin in the ❄️ menu (?ac=1), read
    the database through the AC team's jobs and machines (database.SCOPE). The plant's own
    dashboard is untouched: AC work stays in the plant's numbers."""
    from .database import SCOPE

    @app.middleware("http")
    async def _ac_scope(request, call_next):
        p = request.url.path
        if not (p.startswith("/api/kpi") or p == "/api/dashboard"):
            return await call_next(request)
        try:
            u = user_from(request)
        except Exception:
            return await call_next(request)
        try:
            uu = as_ac(request, u)
        except HTTPException as ex:
            from fastapi.responses import JSONResponse
            return JSONResponse({"detail": ex.detail}, status_code=ex.status_code)
        if is_ac_planner(uu):
            _t = svc_team(uu)
            _ids = lambda c: ac_scope_ids(c, _t)       # b694: Air-con or IT
        elif is_ce_planner(uu):                    # b670: ⚡ Elec-Plan › Dashboard
            _ids = ce_scope_ids
        else:
            return await call_next(request)
        with closing(db()) as c:
            ids = _ids(c)
        tok = SCOPE.set(ids)
        try:
            return await call_next(request)
        finally:
            SCOPE.reset(tok)


# ── b603: the ❄️ Air-con asset list ─────────────────────────────────────────────────
_AC_LOOK = _re.compile(r"แอร์|AIR\s*CON|VRF|FCU|แฟนคอยล์|คอยล์เย็น|คอยเย็น|CHILLER|ชิลเลอร์|เครื่องปรับอากาศ|\bAHU\b|ห้องเย็น", _re.I)
_AC_NOT = _re.compile(r"ดราย|ล็อค|ลอค|ล็อก|คอมเพรส|COMPRESS|DRYER|AIR\s*LOCK|FILTER|ปั๊มลม", _re.I)


@router.get("/ac-assets")
async def ac_assets(req: Request):
    """Every air-conditioning machine of the three plants: the ones whose PM checklist group
    belongs to Central Air Conditioning, and the ones that LOOK like air-con (name / asset
    group) but are not in it yet — a new unit with no checklist group, a chiller, a cold
    room — so the list can be checked for completeness."""
    u = require_role(req, "planner", "admin", "manager", "engcenter")
    if not (u.get("role") in ("admin", "engcenter") or is_ac(u)):
        raise HTTPException(403, "for the air-conditioning team")
    out = []
    with closing(db()) as c:
        pm._ensure(c)
        facs = {r["id"]: r["code"] for r in c.execute("SELECT id, code FROM factories ORDER BY id")}
        for fac, fcode in facs.items():
            m2t = pm._match_all(c, fac)
            tpl = {r["id"]: (r["machine_type"] or "", r["team"] or "") for r in c.execute(
                "SELECT id, machine_type, COALESCE(team,'') team FROM pm_templates WHERE factory_id=?", (fac,))}
            fq = pm._machine_freqs(c, fac)
            name = {"FP": "BFLFP", "PC": "BFLPC"}.get((fcode or "").upper(), fcode or "BFL")
            for m in c.execute("SELECT id, code, name, asset_group, line, floor, criticality, department"
                               " FROM machines WHERE factory_id=? AND COALESCE(active,1)=1 ORDER BY code", (fac,)):
                tn, team = tpl.get(m2t.get(m["id"]), ("", ""))
                pend = (not tn) or tn.startswith("PENDING")
                in_ac = team == AC
                txt = " ".join([m["name"] or "", m["asset_group"] or "", tn])
                looks = bool(_AC_LOOK.search(txt)) and not _AC_NOT.search(txt)
                if not (in_ac or looks or "AIR CONDITION" in (m["asset_group"] or "").upper()):
                    continue
                if in_ac:
                    st, why = "ac", ""
                elif pend:
                    st, why = "nogroup", "no PM checklist group yet — put it in the air-con group"
                elif "ห้องเย็น" in txt:
                    st, why = "check", "cold room — AC team or plant?"
                elif "chiller" in txt.lower():
                    st, why = "check", "chiller — AC team or plant?"
                else:
                    st, why = "check", "PM group is not an air-con group"
                out.append({"plant": name, "factory_id": fac, "id": m["id"], "code": m["code"],
                            "name": m["name"] or "", "group": m["asset_group"] or "",
                            "line": m["line"] or "", "floor": m["floor"] or "",
                            "crit": m["criticality"] or "", "dept": m["department"] or "",
                            "pm_group": "" if pend else tn,
                            "freq": [pm.FREQ_LABEL.get(f, f) for f in sorted((fq.get(m["id"]) or {}).get("freqs", []), key=lambda f: ["weekly", "monthly", "q3m", "m6", "yearly"].index(f) if f in ("weekly", "monthly", "q3m", "m6", "yearly") else 9)],
                            "status": st, "why": why})
    return {"rows": out}


# ── b691: Users › Technician teams — who is in which team, ticked in one matrix ─────────
def _tech_groups(c):
    """One row per PERSON: a login account and the person records filed under it with the
    same name are one technician (auum the login + auum the person)."""
    rows = [dict(r) for r in c.execute(
        """SELECT u.id, u.name, u.username, COALESCE(u.can_login,1) can_login, u.login_id,
                  u.factory_id, f.code fcode, COALESCE(u.team,'') team, COALESCE(u.teams,'') teams
             FROM users u LEFT JOIN factories f ON f.id=u.factory_id
            WHERE u.role='technician' AND u.active=1""")]
    by = {r["id"]: r for r in rows}
    groups, seen = [], set()
    for r in sorted(rows, key=lambda x: (x["can_login"] == 0, x["id"])):
        if r["id"] in seen:
            continue
        nm = (r["name"] or r["username"] or "").strip().lower()
        ids = [r["id"]]
        for o in rows:
            if o["id"] in seen or o["id"] == r["id"]:
                continue
            on = (o["name"] or o["username"] or "").strip().lower()
            if on == nm and (o.get("login_id") == r["id"] or r.get("login_id") == o["id"]
                             or o.get("login_id") == r.get("login_id") and o.get("login_id")):
                ids.append(o["id"])
        seen |= set(ids)
        mem = [by[i] for i in ids]
        # b692: a name with no phone login behind it can be given no work — leave it out
        if all(m["can_login"] == 0 and not m.get("login_id") for m in mem):
            continue
        codes = set()
        for m in mem:
            codes |= teams_of(m)
        fac = next((m["fcode"] for m in mem if m["fcode"]), "")
        fid = next((m["factory_id"] for m in mem if m["factory_id"]), None)
        # b693: which records the row stands for — the phone login(s) it reaches
        _ph = sorted({by[m["login_id"]]["username"] for m in mem if m.get("login_id") in by}
                     | {m["username"] for m in mem if m["can_login"] != 0})
        groups.append({"key": min(ids), "ids": sorted(ids), "name": (r["name"] or r["username"] or "").strip(),
                       "phones": _ph,
                       "plant": fac, "factory_id": fid, "teams": sorted(codes, key=TEAM_CODES.index)})
    groups.sort(key=lambda g: (g["plant"] or "~", g["name"].lower()))
    return groups


@router.get("/tech-teams")
async def tech_teams(req: Request):
    u = require_role(req, "admin", "planner", "manager", "engcenter")
    with closing(db()) as c:
        ensure_teams(c)
        return {"codes": list(TEAM_CODES), "rows": _tech_groups(c), "edit": u.get("role") == "admin"}


@router.post("/tech-teams")
async def tech_teams_save(req: Request):
    """{ids:[...], teams:["M","AC",...]} — one technician (all his records)."""
    u = require_role(req, "admin")
    b = await req.json()
    ids = [int(x) for x in (b.get("ids") or []) if str(x).isdigit()]
    codes = [x for x in (b.get("teams") or []) if x in TEAM_CODES]
    if not ids:
        raise HTTPException(400, "no technician")
    val = ",".join(sorted(set(codes), key=TEAM_CODES.index))
    with closing(db()) as c:
        ensure_teams(c)
        ph = ",".join("?" * len(ids))
        n = c.execute("SELECT COUNT(*) n FROM users WHERE role='technician' AND id IN (%s)" % ph, ids).fetchone()["n"]
        if n != len(ids):
            raise HTTPException(400, "not technicians")
        c.execute("UPDATE users SET teams=?, team=? WHERE id IN (%s)" % ph,
                  [val, primary_team(set(codes))] + ids)
        c.commit()
    import logging as _lg; _lg.getLogger("cmms").info("[teams] %s -> %r by %s", ids, val, u.get("username"))
    _CES.update(t=0.0)
    return {"ok": True, "teams": val.split(",") if val else [], "team": primary_team(set(codes))}
