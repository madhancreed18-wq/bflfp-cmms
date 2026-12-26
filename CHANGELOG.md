# Changelog — BFLFP CMMS
All notable changes. Format: version · date · changes. Newest on top.

## CMMS b710 — 2026-12-24 (Department menus named, not "Jobs 👁 view only")
- A planner's view-only menu items now read as the department: **🔧 Mech-Plan**, **⚡ Elec-Plan**, **❄️ Air-Con Plan**, **💻 IT-Plan** (was "Jobs 👁 view only" three times). Mech-Plan gets its 🔧 icon everywhere, like the other three.
- Files: static/index.html, static/sw.js.

## CMMS b709 — 2026-12-24 (Departments: full on your own, view only on the others)
- One fixed rule for every **planner**, across the four departments — Mechanical (Mech-Plan), Electrical (⚡ Elec-Plan), Air-con (❄️ Air-Con Plan), IT (💻 IT-Plan):
  - **Full** on your own team's department (plant planner = Mechanical, Central Electrical = Electrical, AC = Air-con, IT = IT).
  - Every **other** department gets one menu item, **"Jobs 👁 view only"**: the list, and a job can be opened and read. A grey "View only" bar says so. Assign, approve, plan, cancel, change department and the assign board are refused — in the page before anything is sent, and on the server.
  - The other departments' Planning / PM / CM / Dashboard / Reports stay hidden.
- **hor** (`hor`, BFL) gets **Mechanical + Air-con** in full on one login (set once on start-up: users.teams = 'M,AC'). `hor2` is left as it is.
- Jobs that belong to two departments today (a PM with electrical points, other / unknown corrective work) stay changeable by both, as before.
- Admin and Engineering Center keep everything; technicians and managers are unchanged.
- Server: `/api/me` returns `depts`; the ?mech / ?ce / ?ac / ?it switches work for planners (GET only for a department that is not theirs); job changes (PATCH job, plan, department, reissue, KPI exclude, "seen it") and the assign board check the job's department.
- Files: server/elec.py, server/jobs.py, server/teams.py, server/auth.py, static/index.html, static/sw.js. **Restart the server.**

## CMMS b708 — 2026-12-23 (Dashboard: rank machines by jobs / repair hours / total hours; ⑥ problem type; ⑦ data checks)
- **⑤ Machines with the most issues** has **Rank by: Jobs · Repair hours · Total hours**.
  - *Repair hours* = hands-on time from the job timers (overlapping timers counted once) — where technicians spend their time.
  - *Total hours* = report → closed, including waiting; open jobs count up to now — what is stuck waiting.
  - **Suspect timers**: a job with more than 12 h hands-on is left out of the repair-hours ranking and named in a yellow note (click to open it).
- **New ⑥ What goes wrong — problem type**: CM + BD jobs by the problem type picked when raising the job, top 8 + the rest; warns when "Other" / none is 30 % or more. Click a row for its jobs.
- **New ⑦ Can we trust these numbers?**: jobs with no machine, problem type "Other", suspect timers, CM / BD open 7+ days (oldest named), no problem written, closed with nothing written for what was done. Red / amber when there is something to fix, green ✓ at zero; click a box for the jobs.
- All follow the **Machines** drop-down and the dates at the top (same jobs as the Corrective closed ring). One pop-up for all: summary (jobs, BD, CM, still open, hands-on repair, average report → done, repeats), then each job with hands-on time and report → closed; machine column when the list spans machines.
- **③ Breakdown Pareto** grows with the card beside it and stays centred (Top 15 no longer leaves it small at the top).
- Server: `GET /api/kpi/cmtop?d_from&d_to&crit` (plain def, runs beside other requests).
- Files: server/kpi.py, static/index.html, static/sw.js. **Restart the server.**

## CMMS b707 — 2026-12-23 (Breakdown loss: × 10,000, target below 1)
- The **Breakdown (BD) loss** ring is now BD hours ÷ (machines × 24 h × working days) **× 10,000** (BD hours per 10,000 machine-hours), was × 100,000 (b697). Shown with 2 decimals.
- Target **below 1** — the same level as the old "below 10 per 100,000". Green under target, red over.
- Fix: the BD loss number showed a **%** sign (e.g. "2466.3%") although it is a rate per 10,000 h, not a percent.
- Files: static/index.html, static/sw.js.

## CMMS b706 — 2026-12-23 (Users: Replace with new person)
- New **⇄ Replace with new person** button on a user. A new user is made with the same role, plant, department, team, week hours and plant permissions; the old user is **switched off and signed out**, and **all their history keeps their name** (finished jobs, time logs, signatures, events — nothing is renamed or moved).
- From **today** on, the new person takes the old one's place: open (not finished) jobs they lead or help on, team places today and later, open electrical PM, lent work today and later. Each moved job gets a history line "kanya replaced by …".
- A login account can **keep its username** (and password, or set a new one) so a phone signed in with it carries on — the old row is renamed `<login>.old<id>`; or the new person gets their own login. People signing in through the account can be switched off and handed over in the same step (ticked by default).
- Server: `POST /api/admin/users/{id}/replace`; the delete preview also returns `behind` and `teams_ahead`.
- Files: server/admin.py, static/index.html, static/sw.js. **Restart the server.**

## CMMS b705 — 2026-12-23 (Delete user: shows what will move before it moves)
- The **Delete** dialog now counts, before anything changes: open jobs they lead (and how many on Hold), finished jobs they led, jobs they helped on / reported / approved, time logs, signatures, history lines and messages, team places, and people signing in with the account.
- When there is past history, a warning says it will show the new name in old reports, with a **Switch off instead** button (deactivates and signs the account out everywhere; history keeps their name).
- Server: `GET /api/admin/users/{id}/delete-preview`.
- Files: server/admin.py, static/index.html, static/sw.js. **Restart the server.**

## CMMS b704 — 2026-12-23 (Assign board: paused work can be handed to another crew)
- **Bug:** when a technician left, the planner dragged their jobs to other crews and saved — but on reopening the day the old technician's column and some of the jobs were back. Those were jobs the technician had **started and put on Hold**: the board allowed the drag, the save silently kept them on the old person ("already started, left with its crew"), and the board rebuilds a column for every technician who still has work.
- Now a job on **Hold or Rework** that the planner drags onto a crew with a different lead is **handed over**: the new lead takes it, status / started time / history stay as they are, and the new lead resumes it from Hold. They get the "new work in your plan" notice. The save message says how many were handed over.
- Work actually in progress (timer running) is still never moved.
- Files: server/teams.py, static/index.html, static/sw.js. **Restart the server.**

## CMMS b703 — 2026-12-23 (Dashboard: top machines by CM + BD, with a pop-up per machine; ⑤ age and ④ calendar removed)
- Removed from the analysis panel: **⑤ Open CM / BD by age** and **④ Calendar — PM done on time % per day**.
- New **⑤ Machines with the most issues — top 10 / 15** (beside ③ Breakdown Pareto): one bar per machine, BD red + CM orange, total, how often it had an issue ("every 4 days") and how many are still open; a line saying what share of all CM + BD jobs these machines are. It follows the **Machines** drop-down (A / B / C / A & B / All jobs) and the dates at the top — the same jobs as the Corrective closed ring.
- Click a machine → **pop-up** with its jobs in the period: jobs / BD / CM / still open / average time to fix (report → done) / repeat problems, then every job with problem, what was done, time to fix, status and lead. "↻ repeat" marks the same problem (same wording) more than once. Click a row to open the job; **Machine history →** opens the asset history page. Close with ✕, Esc or a click outside.
- Server: `/api/kpi/cmjobs` returns `top` (15 machines with the most CM + BD jobs, same criticality and search filter as the list).
- Files: server/kpi.py, static/index.html, static/sw.js. **Restart the server.**

## CMMS b702 — 2026-12-23 (LINE button: official LINE icon)
- The Packing dashboard's LINE button and the LINE message preview title show LINE's official icon file `static/line-icon.png` (unaltered) instead of the drawn chat bubble.
- Changed: `static/fg.html`, `static/sw.js`; new `static/line-icon.png`. Previous files in `Claude outputs/b702-backup`.

## CMMS b701 — 2026-12-23 (Packing dashboard: LINE message preview with copy as image)
- Packing dashboard: the "updates every minute" status moved next to the page title.
- New LINE button (next to PDF / Print) opens the daily LINE packing report card exactly as the LINE OA sends it, for any production day — ‹ › or pick a date (today's unfinished day is marked). 📋 Copy image copies a sharp picture of the card only (paste into LINE with Ctrl+V; needs the https link, else it downloads), ⬇ Download saves the PNG, 📤 Share opens the phone share sheet. Nothing is sent and no LINE message is counted.
- New read-only `GET /api/line/report/card?d=` for any FG user who can view the dashboard (their current plant); the admin preview in System settings is unchanged.
- Changed: `server/linebot.py`, `static/fg.html`, `static/sw.js`. Previous files in `Claude outputs/b701-backup`.

## CMMS b700 — 2026-12-23 (LINE daily packing report: copy / download / share the preview as a picture)
- System settings › LINE › Daily packing report: under Preview, three new buttons — 📋 Copy image (paste into a LINE chat with Ctrl+V; needs the https link), ⬇ Download image (PNG) and 📤 Share (phone share sheet → LINE). For sending the report by hand while the LINE OA monthly message quota is used up; nothing is sent by the server and no LINE message is counted.
- Changed: `static/index.html`, `static/sw.js`. Previous files in `Claude outputs/b700-backup`.

## CMMS b699 — 2026-12-23 (Packing bins from the middleware only; bin cards in Report mode too)
- Report mode of the Packing dashboard now shows the same storage tank (BG23–BG46) and buffer tank (PK01–PK06) bin cards as Executive mode, in place of the old "packing bins now" card. Choosing a packing machine in the filter outlines its PK bin.
- Every bin box has the same size whether it is filled, empty, cleaning or blocked.
- Time in bin: no more "6 h 60 min"; a state older than 30 days shows its date ("since 22/12/25") instead of hundreds of days.
- PK01–PK06 now come from the middleware only: new `pk_source` in `data/autoroute.json` (default "middleware"). A push from the Auto Route PC (autoroute-push.ps1) is accepted but no longer used; set `"pk_source": "autoroute"` to go back.
- Changed: `server/autoroute.py`, `static/fg.html`, `static/sw.js`. Previous files in `Claude outputs/b699-backup`.

## CMMS b698 — 2026-12-23 (Packing dashboard: Report / Executive switch, all 30 packing bins from the middleware)
- Packing dashboard (BFLPC): a **รายงาน / ผู้บริหาร (Report / Executive)** switch at the top right. Report is the page as before. Executive is a management view of all 30 packing bins, refreshed every 5 s: storage stock (t, against 24 h ago), storage bins in use, packing lines fed, items needing attention; stock by product; storage use by set; packing line status; the attention list (blocked bins, product in a storage bin over 36 h, a PK bin feeding a line empty over 30 min); then every bin — BG23–BG46 by set with product, lot, kg, time in bin and fill bar, and PK01–PK06 with their machines. The choice is remembered per browser; the switch only shows where the data exists.
- Data: `tools/middleware-push.ps1` on the middleware server now also sends every bin's latest `pk_bin_log` row (status, product, lot, kg, since) and the storage kg 24 h ago, in the same push. Its SQL login needs SELECT on `dbo.pk_bins` too. The PK01–PK06 card keeps working as before.
- New `GET /api/autoroute/overview`; limits `aging_hours` (36) and `pk_empty_minutes` (30) in `data/autoroute.json`. The fill bar shows when `pk_bins.capacity_kg` is set.
- Changed: `server/autoroute.py`, `static/fg.html`, `static/sw.js`, `tools/middleware-push.ps1`. Previous files in `Claude outputs/b698-backup`.

## CMMS b697 — 2026-12-23 (Breakdown loss: × 100,000, target below 10)
- Breakdown (BD) loss ring: BD hours ÷ (machines × 24 h × working days) × 100,000 (BD hours per 100,000 machine-hours, 1 decimal) instead of × 100 %. Target below 10 (green / ✓ under 10). The ring arc is full at 20 so the target sits half way. stdRing takes unit / arcMax.

## CMMS b696 — 2026-12-22 (Breakdown Pareto: machine names, click → breakdown history)
- ③ Breakdown Pareto: each column is labelled with the machine code and its name (shortened, full name in the hover card).
- Clicking a column, bar or label opens that machine's breakdown history (the same view as Top 5 breakdown assets). The pareto rows carry the machine id (kpi.py).

## CMMS b695 — 2026-12-22 (Move job: technicians filed under all plants can be chosen)
- ⇄ Move job listed only accounts filed under the plant being viewed, so a technician filed under ALL plants (toey, raja, the Central Electrical logins) was missing from 'Move it to' (and his name blank under 'Move the job away from'). The technician list now adds the plant's technicians from bootstrap techs (all-plant accounts included).

## CMMS b694 — 2026-12-22 (💻 IT-Plan: the IT team works like Air-con)
- Service teams generalised (elec.SVC): Air-con (Air Conditioning, Utility) and now IT (department IT). Each has its own planner (users.team = 'IT'), board (crews under -(2000+plant)), menu, dashboard and lists; ?it=1 is the admin's view (as_ac).
- Department IT on a CM / BD: off a crew that is not ticked IT (not started), IT planners told; started → the crew finishes. Mechanical (and Central Electrical) lists, boards and calendars leave IT work out, like air-con work.
- Menus: 💻 IT-Plan beside ❄️ Air-Con Plan for admin (Jobs · Project · Planning · CM Plan · PM plan · Assigned jobs · Dashboard · Reports); an IT planner gets only that menu. User editor: Team → 💻 IT team.
- IT technicians = ticked IT in Users › Technician teams (b691). Tested on a copy: แกรน ticked IT is the BFLPC IT crew; a plant job made IT went back to Reported for the IT team.

## CMMS b693 — 2026-12-22 (Technician teams: each row says which phone and records it is)
- Under each name: 📱 the phone login(s) the person signs in with, and the record numbers the row stands for (e.g. madhan — 📱 tech5 · #179, #181), so a name seen twice shows why.

## CMMS b692 — 2026-12-22 (Technician teams: only people who can get work; banded rows)
- A person record with no phone login behind it (no work can reach it — Frong, Jack, Riw today) is left out of the matrix.
- Rows are banded white / light blue-grey like an Excel table, restarting under each plant; plant headings dark.

## CMMS b691 — 2026-12-22 (a technician in several teams: Users › Technician teams)
- New users.teams (M plant crew / CE Central Electrical / AC air-con / IT / AU automation), filled once from users.team (CE → CE, AC → AC, everyone else → plant crew). users.team stays the primary team and is kept in step.
- Users › Technician teams (admin): one row per person (a login and the person records under it with the same name), plant filter, search, counts per team; a tick saves at once (POST /api/elec/tech-teams).
- Air-con / Central Electrical ticks put the technician on that team's board and let it be given that team's work (ce_ids / ac_ids); a technician ticked Central Electrical answers electrical PM points and uses the electrical PM pages (is_ce, ISCE).
- Plant crew tick = on the plant's Assigned jobs board (plant board lists plant crew only).
- IT / Automation ticks: when assigning a job whose Department is IT / Automation (or Air-con, Electrical), the ticked technicians are listed first and marked ✓.
- b690 refined: a job does not leave a central technician who is ticked plant crew as well.
- The user editor's single Team choice writes teams too (keeps IT / Automation ticks).

## CMMS b690 — 2026-12-22 (Department back to the plant takes the job off the central technician)
- A CM / BD that a Central Electrical or Air-con technician has, changed to a plant department (Mechanical, Automation, IT, Civil): not started → taken off that technician (back to Reported, no lead, no board), the technician is told it is no longer his, and the plant planners of that plant are told there is a job to assign. Already started → the central technician finishes it; the plant planners are told it is in progress.
- "Other" still moves nobody (shared by both teams). Same rule the other way as before (b657 Electrical, b664 Air-con / Utility).
- Tested on a copy of the 21 Dec backup: Assigned → Mechanical released (HRM-2612-009); → Other unchanged; started (Hold) → IT kept with a notice; a plant technician's job → Mechanical unchanged.

## CMMS b689 — 2026-12-22 (Machines drop-down: C only)
- The dashboard's **Machines** drop-down has **C only** (A only · B only · C only · A & B · All jobs). It works on the analysis charts and on the PM compliance and Corrective closed rings, and "open the list" opens on C machines.
- Server: `/api/kpi/analysis?crit=C` and `/api/kpi?rcrit=C`.
- Files: server/kpi.py, static/index.html, static/sw.js. **Restart the server.**

## CMMS b688 — 2026-12-22 (PM compliance and Corrective closed rings follow the Machines drop-down)
- The **Machines** drop-down (A only / B only / A & B / All jobs) now also sets the **PM compliance** and **Corrective closed** rings: percent and counts are for jobs on machines of that rank. Each ring shows a yellow tag saying which (e.g. "A & B machines"). "All jobs" = every job, including jobs with no machine — the same figures as before.
- "Open the list" under those two rings opens on the same machines (A & B is a new list filter).
- Breakdown (BD) loss % and Machine availability are unchanged (they keep the BD: A machines / All switch). The Report PDF is unchanged (all jobs).
- Server: `/api/kpi?rcrit=A|B|AB|ALL` (default ALL); `/api/kpi/pmjobs` and `/api/kpi/cmjobs` accept `crit=AB`.
- Files: server/kpi.py, static/index.html, static/sw.js. **Restart the server.**

## CMMS b687 — 2026-12-22 (Dashboard: two analysis charts and the PM-vs-repair card removed; Show works on Ⓐ)
- Removed from the dashboard: **Ⓑ Planned vs reactive work**, **Ⓒ Machine by machine**, and the **PM done vs corrective work (CM + BD)** card (last week / this week / 12-week trend / "PM that did not hold"). Their code is left in place, unused.
- **Show** in the analysis panel now has **All** (default) and filters Ⓐ: All = PM, CM and BD lines; PM / CM / BD = that line only (it changed nothing on Ⓐ before). The month charts (① running total / ② weekly / daily, ④ calendar) show one kind at a time — PM when All is picked.
- Files: static/index.html, static/sw.js.

## FG Stock b686 — 2026-12-22 (Slip print: choose A6 or A4)
- The print confirm dialog for pallet slips has a **paper size** choice: **A6** (148 × 105 mm, as before) or **A4** (the slip enlarged on the top half of an A4 portrait sheet with a cut line, the same layout as the split-slip print). Each PC remembers its last choice.
- Works for every slip print: Packing, Pallet slips, the slip preview, and the old-stock labels from b685.
- `static/fg.html`, `static/sw.js`.

## FG Stock b685 — 2026-12-22 (FG team can print QR labels for old-stock pallets)
- Slips made from the old Access stock (ยอดยกมา, src `access`) could not be printed at all (b515). The warehouse needs a label for an old-stock pallet, e.g. when the same lot is packed again (lot 261021118-PC).
- Now the **FG team** (receiver, issuer, checker, admin) can print them from the slip preview, the Packing register and Pallet slips. The slip shows a **"ยอดยกมา / OLD STOCK"** box in the header. The print is logged like any slip; a second print is a REPRINT that needs a reason.
- Packing-only users still can't print old-stock slips (they get a message that only the FG team can). Packing slips are unchanged.
- Scanning the label to issue works as before: an old-stock pallet issues from the lot balance.
- `server/fg.py` (`FG_OLD_PRINT`, `_print_ctx`), `static/fg.html`, `static/sw.js`.

## CMMS b684 — 2026-12-19 (Assign-work board: the hover card says which machine and what is wrong)
- Resting the mouse on a card on the Assign-work board now shows, above the tag explanations:
  🏭 Machine — code · name; 📍 Location — floor · line · department · group.
- For any job that is not a PM (BD / CM / IMP / PRJ) it also shows ⚠️ Problem (symptom · fault
  category) and 📝 Details (the reporter's full description, up to 6 lines).
- The card now shows for every job on the board, not only ones with a tag to explain.
- Server: the undated-jobs list of the board also sends problem_type / fault_category.
- Files: server/teams.py; static/index.html, static/sw.js. Needs a server restart (teams.py).
- (Merged 2026-12-21: first numbered b677, which was already used by "Analysis chart: which number is which" — renumbered b684.)

## CMMS b683 — 2026-12-17 (Electrical PM: sign one already stopped)
- Electrical parts stopped before b682 (no signature asked) and not yet accepted show **✍ Sign now** on the electrical screen — the same pad, the technician's registered signature in one tap. On an all-electrical PM that signature also fills the sheet's ช่างผู้ทำงาน box.
- Files: server/jobs.py, static/index.html, static/sw.js.

## CMMS b682 — 2026-12-17 (Electrical PM: signature, stuck sent-back PMs, plan assignments)
- **The electrical technician signs.** Pressing ⚡ **Stop — submit electrical** now opens the signature pad first (own registered signature in one tap, as elsewhere); Stop is refused without it. The signature is the job's own `sign_elec` (new column, added on start-up). On an all-electrical PM it also fills the sheet's **ช่างผู้ทำงาน** box (and the job's lead) — those PMs were being sent back for "no performer signature". On a two-part PM it is a separate **⚡ ช่างไฟฟ้า** box on the job page and on the printed PM report. Sending the electrical part back clears it, so the redo is signed again.
- **Sent-back electrical PMs could not be finished.** All-electrical PMs sent back before b659 (or with the plant part only) kept their electrical part marked done: the electrical screen said "Completed", there is no plant technician on them, so nobody could ever close them. On the first electrical list / plan after start-up those are reopened for the CE technician to redo and sign.
- **Electrical plan showed "— none —" for parts already given to a technician.** The plan only read assignments written with its plant, and a send-back wrote them with none — now read by job, and the plant is repaired. A PM moved to another day inside its week / month is still matched to its occurrence (it fell back to "no job" before, and assigning again could raise a second PM).
- Files: server/db.py, server/jobs.py, server/elec.py, server/pmreport.py, static/index.html, static/sw.js.

## FG Stock b681 — 2026-12-17 (Lot dashboard: "by lot" view)
- The Lot dashboard month list has a new **view** switch: **▦ By lot** (now the default) and **▤ Table** (the list as before). The choice is remembered on that PC.
- **By lot:** one coloured header bar per lot showing lot no., number of FG codes, running no. (#058), date, EXT line, packing machine, packed total (t + pallets), FG received x/y, SEMI bags, and 🔒 Lot closed / ⏸ Paused. The bar turns green when the lot is closed.
- Under it, one row per FG code: date and line/machine, FG code, name, kg/bag, PKG, bags and kg packed, a bar of pallets passed by the packing checker, chips (printed / passed / waiting / rejected / FG received / FG rejected / SEMI), first–last packed, and a status (Packing / Paused / Packed / Done). "Pallets ›" opens the lot.
- **Lot no. skipped:** a red bar under a lot when the running no. before it is missing from the month (e.g. 056 → 058: 057). Checked against every lot of the month, so a filter does not cause a false warning. Gaps over 10 are not shown.
- Search, filters, month and day picker work in both views. 30 lots at a time, then "Show more".
- Not included yet (no data in the app): order quantity per lot and packaging issue/return.
- `server/fg.py` (`/api/fg/lot-dash/month`: kg/bag, SEMI, lot state), `static/fg.html`, `static/sw.js`.

## CMMS b680 — 2026-12-16 (Analysis charts: normal-size text on wide screens)
- The analysis charts were drawn 1200 units wide and stretched to the card, so on a wide screen every label came out ~1.6× too big. The full-width charts (Ⓐ, ① / ② / daily, ④ calendar) are now drawn at the width they are shown at — text stays at its real size — and redraw when the window is resized. The half-width charts (Ⓑ, Ⓒ, ③, ⑤) are no longer stretched past their own size, and sit two to a row on a wide screen.
- Files: static/index.html, static/sw.js.

## CMMS b679 — 2026-12-16 (Analysis: one month control — the dates at the top)
- The analysis panel's own **Month** box is gone. The From / To dates at the top of the dashboard decide the month for everything: the month of the **To** date (kept inside the months the system has data for). The panel shows which month it is using ("Month: Oct 2026 (from the dates at the top)").
- Ⓐ boxes now compare **the selected month with the month before it** (e.g. dates in October → Sep → Oct), marked when either is a part month; the CM trend box still covers all full months.
- The selected month is highlighted in Ⓐ (yellow band) and Ⓑ (outlined bar); ① running total / ② weekly / daily, ③ Pareto and ④ calendar use it as before.
- Files: static/index.html, static/sw.js.

## CMMS b678 — 2026-12-16 (Analysis chart: CM and BD as lines)
- Ⓐ Is PM working?: CM and BD are now **lines** too (orange CM, red BD, left axis) beside the blue PM on-time line (right axis), one point per month, each labelled (CM 33, BD 6, PM 90%) with its ▲ / ▼ against the month before. A part month is a hollow point on a dashed segment. **📈 Lines / 📊 Bars** switches back to bars; the choice is remembered.
- Files: static/index.html, static/sw.js.

## CMMS b677 — 2026-12-16 (Analysis chart: which number is which)
- Ⓐ Is PM working?: every bar label now says what it is — **CM 33**, **BD 6** — and the line's labels say **PM 90%**. Axis titles added: left = CM / BD jobs (or per 100 machines) for the bars, right = PM on time % for the line.
- Files: static/index.html, static/sw.js.

## CMMS b676 — 2026-12-16 (fix: Assign-work board — saved jobs went back to the waiting list)
- The board's waiting list shows every job nobody is on, **whatever day it is planned for** (so a planner can pull work forward). The save only took this day's, earlier days' and undated jobs — a job planned for a **later** day that was dragged onto a crew was skipped without a word, and after the save it sat in the waiting list again ("I planned and saved, and it went back to the left"). Seen on BFLPC: next-day PM jobs in today's waiting list.
- Save now takes those too; assigning one re-dates it to the board's day (as dragging it there means).
- Never silent again: any job on a column the save still cannot take (closed or moved meanwhile) is named in the "Saved" message with a ⚠, instead of disappearing.
- Files: server/teams.py, static/index.html, static/sw.js.

## CMMS b675 — 2026-12-14 (Electrical PM: its own two photos)
- The **⚡ Electrical PM** screen had no photo section, so the electrical technician could not attach a picture the way the mechanical team does on the job page. It now has **⚡ Electrical photos — 2 slots** (camera or gallery, same stamped caption as the other photos).
- The slots are the electrical part's own (`img_elec1`, `img_elec2` on the PM job), apart from the mechanical team's before / after photos — **neither team can overwrite the other's**.
- Who: the electrical technician (CE team, or the one the part is assigned to / who stopped it) adds and changes them until the planner approves the PM; after that only admin. Others see them read-only.
- Shown on the electrical screen, the technician's job page and the planner's job page (marked ⚡ Electrical), and printed on the PM report under the mechanical photos — only when an electrical photo was taken.
- Files: server/db.py (2 new columns, added on start-up), server/jobs.py, server/pmreport.py, static/index.html, static/sw.js.

## CMMS b674 — 2026-12-14 (Dashboard: Maintenance analysis — is PM working?)
- The **Completion %** card on the dashboard opens on a new **📊 Analysis** view; the old PM % / CM % line chart is one click away (**📈 Trend %**). The choice is remembered.
- Selectors that work together: **Machines** A only (default) · B only · A & B · All jobs (incl. jobs with no machine), **Month** (follows the period picked at the top until another is chosen) and **Show** PM / CM / BD. Plant = the plant being worked in.
- **Ⓐ Is PM working?** CM and BD raised per month as bars, PM on time % as a line (target 95%), month on month. Boxes compare the two newest full months: PM on time, CM, BD (and BD time), CM per 100 PM done, plus the CM trend over all full months (% a month).
- **▲ / ▼ arrows** on every change against the month (or week) before — green when it moves the right way (PM up, CM / BD down), red when not. Part months (the month the system started, the current month) are hatched and not compared.
- **Ⓑ Planned vs reactive** (PM done ÷ PM + CM + BD, target 80%), **Ⓒ machine by machine** (PM on time vs CM raised over the last three full months — red = PM done but CM still high: review the checklist / how the PM is done), **① running total / ② weekly + % / daily bars** for the month (Sundays hidden unless ticked), **③ BD Pareto** for the month, **⑤ open CM / BD by age**, **④ calendar** of the month.
- Counted like the rings: PM on its due date, on time = by the end of its week / month; CM / BD on the day raised; Cancelled / Rejected and KPI-excluded jobs left out. BD time here is clock time report → done (the rings use operating hours), so it reads higher.
- A warning shows how many CM / BD jobs have no machine attached (they cannot be counted under A / B).
- New endpoint `GET /api/kpi/analysis?crit=A|B|AB|ALL` in `server/kpi.py`; `static/index.html`, `static/sw.js`.

## CMMS b673 — 2026-12-14 (Packing dashboard + LINE card: FG and SEMI apart)
- The packing totals are now **FG only**; **SEMI** (and WIP) is counted on its own, from the type picked on the pallet slip (Finished Goods / Semi / WIP). Old slips with no type count as FG.
- **Packing dashboard:** the tiles show FG lots, FG pallets, FG bags and FG kg, plus a new **SEMI (แยก)** tile (kg, pallets, bags, lots). Shift cards show FG kg, with a "+ SEMI" line when there is any. The 5-day chart shows FG kg; the tooltip also gives SEMI. The lot table has a type column (FG / SEMI), FG lots first, and separate FG and SEMI total rows.
- **LINE daily card:** the total stays FG + SEMI as before; the two parts are shown in brackets under it, **(FG … + SEMI …)**, and under each shift that has SEMI. Also in the notification text.
- `server/fg.py` (`FG_SQL`, `_ptype`, `_pd_shift` returns `fg` / `so`), `server/linebot.py`, `static/fg.html`, `static/sw.js`.

## CMMS b672 — 2026-12-12 (FG / Packing on a phone)
- The phone's bottom bar only carried a fixed short list of pages, so Packing (and other FG functions) showed just "Pallet slips" and its dashboards, reports, override requests and Master Data could not be reached on a phone. Now: up to 5 pages show; with more, 4 plus a ☰ More button that lists every page (fg.html botMore).
- Date boxes on phones: From / To sit side by side in two equal columns and never run off the screen (Pallet slips, report bars, Packing dashboard day picker).

## CMMS b671 — 2026-12-12 (phone check after the menu changes)
- Phone UI tested for operator, technician, CE / AC technician, planner, CE / AC planner, manager, admin (390 px, empty data): every role builds its menu and home page with no script error.
- Fix: an admin's phone More page listed three sets of the same names (Jobs, Planning, …) once team names were dropped (b670) — each now starts with its menu: "Mech-Plan · Jobs", "⚡ Elec-Plan · Jobs", "❄️ Air-Con Plan · Jobs". Single-team users see plain names.

## CMMS b670 — 2026-12-12 (Elec / Air-Con menus complete, plain names; chart month fix)
- ⚡ Elec-Plan gets Dashboard (new: every KPI counted over Central Electrical's jobs and machines — elec.ce_scope_ids through the same middleware as the air-con dashboard) and Reports. ❄️ Air-Con Plan gets Project and Reports. Built by one list (teamPages) for admin, the CE planner and the AC planner.
- Items inside the team menus have plain names (Jobs, Project, Planning, CM Plan, PM plan, Assigned jobs, Dashboard, Reports) — the menu name says the team.
- Reports and Project are the plant's shared pages (not split by team yet).
- Completion % chart: a typed range of 27+ days (e.g. 1–30 Nov) draws monthly points; the picked period is the last point wholly inside From–To (Nov, not the week starting Mon 30 Nov), so the comparison reads Oct → Nov.

## CMMS b669 — 2026-12-12 (three team menus, one layout)
- Top menus renamed: Mech-Plan, ⚡ Elec-Plan, ❄️ Air-Con Plan, side by side. Each opens with its Jobs list, then a divider, then in this order (where the team has the page): Project · Planning · CM plan · PM plan · Assigned jobs · Dashboard · Reports. Air-Con Plan keeps its Asset list at the end. Same in the side menu.
- A fixed order (NAVTEAM) applied after any saved menu layout. The divider above Planning (b662) is gone.

## CMMS b668 — 2026-12-12 (Completion % chart follows the period picked at the top)
- The chart's own Weekly / Monthly switch is gone. Today / Week (or a typed range up to 31 days) draws weekly points; Month / Quarter / Half year / Year (or a longer range) draws monthly points.
- History is still drawn (since the system started); the picked period is shaded, and the comparison boxes and the PM % / CM % figures beside the legend are for the picked period against the one before it (not always the latest).

## CMMS b667 — 2026-12-12 (CM filter: 60 days + every unfinished CM)
- All jobs (default window, no own From date) now also fetches CM jobs from the last 60 days and every UNFINISHED CM whatever its age (?cmx=1, rows marked _cmx). They stay hidden until the CM type chip is ticked, so the normal 30-day list and the other chips are unchanged; the CM chip's count includes them.
- Works in Mechanical › Jobs, ⚡ Electrical jobs and ❄️ Air-con jobs (each still filtered to its own team).
- Found by the stuck-jobs check: PRD-2611-002 / -011 / -015 (Reported, no technician, Nov) were in no planner list.

## CMMS b666 — 2026-12-12 (who may change a job photo)
- AFTER photos: the technician on the job (lead / helper) may change them while working AND after finishing, until the job is approved (status ServiceCompleted added). Done / cancelled / rejected: admin only.
- BEFORE photos: the reporter may change them only ONCE (first picture + one change), before work starts. Counted from photo_meta (one row per upload); a slot filled before photo_meta counts as one.
- Answer: the time stamped on a photo is the server's clock at upload, not the picture's EXIF. EXIF DateTimeOriginal is stored (photo_meta.exif_dt) and used to print "taken N days before the job" when it is a day or more older than the report.

## CMMS b665 — 2026-12-12 (Back returns to the right menu tab)
- Mechanical › Jobs → open a job → Back lit up ❄️ Air-con Planning. Jobs, ⚡ Electrical jobs and ❄️ Air-con jobs are all drawn by the same page function, and Back looked the tab up by function, finding Air-con jobs first. Each remembered screen now keeps the tab it was drawn under (RSTACK call .i), and Back returns to that tab and restores its view (navViewFlags: ?ac=1 / ?ce=1 / ?mech=1).

## CMMS b664 — 2026-12-11 (Utility jobs go to the air-con team)
- Corrective work (CM / BD / Improve) whose Department is **Utility** now belongs to the Central Air Conditioning team, like Air Conditioning: it shows in ❄️ Air-con Planning (Air-con jobs, CM Plan, board) and leaves the mechanical planners' / Central Electrical's lists (elec.AC_TRADES).
- Setting a job's Department to Utility or Air Conditioning: if a plant crew has it and nobody has started it, it is taken off that crew (back to Reported, no lead) and the crew is told; started work stays with the crew to finish and the AC planners are told (same rule as Electrical, b657).
- PMs unchanged (an AC PM is still one on an air-con PM sheet).

## CMMS b663 — 2026-12-11 (admin's Mechanical › Jobs shows mechanical work only)
- An admin's Jobs list had no filter, so electrical CM / BD jobs (Central Electrical's, e.g. HRM-2612-003/004) showed under Mechanical. Now in Mechanical › Jobs, Assigned jobs, Planning and CM Plan the admin's screens ask with ?mech=1 and the server (elec.as_ac) answers what a plant planner sees: electrical CM / BD at the Central Electrical plants and air-con work are left out. PMs stay (shared plant + electrical points).
- Electrical jobs stay in ⚡ Electrical Planning › Electrical jobs; air-con in ❄️ Air-con Planning.

## CMMS b662 — 2026-12-11 (Jobs menu → Mechanical, Planning inside it)
- The Jobs group's heading reads **Mechanical** (TH: งานช่างกล). Its dropdown: Jobs · Assigned jobs · Reports · Dashboard, a divider, then Planning · PM plan · CM Plan · Project.
- The separate top-level **Planning** group is gone; a saved menu order is overridden so Planning always sits inside Mechanical. Side menu shows the same.
- Electrical Planning and Air-con Planning: unchanged.

## CMMS b661 — 2026-12-11 (Jobs and Planning are the mechanical planner's only)
- Central Electrical planner: the top-level **Jobs**, **Assigned jobs**, **Planning** (Plan, PM plan, CM Plan, Project) are gone from his menu. He works inside ⚡ Electrical Planning; ⚡ Electrical jobs is his home page (phone bar: Electrical jobs · Electrical Planning · Chat · More).
- Air-con planner: the same — Jobs and Planning are replaced by the ❄️ Air-con Planning group (Air-con jobs, Plan, PM plan, CM Plan, Assigned jobs, Asset list), same pages as the admin's group; Air-con jobs is the home page.
- Mechanical planners and admin: unchanged.

## CMMS b660 — 2026-12-11 (⚡ Electrical jobs inside Electrical Planning)
- The menu groups are per team: Planning = the mechanical planners', ⚡ Electrical Planning = Central Electrical's, ❄️ Air-con Planning = the air-con planners'. Air-con Planning already had its own jobs pages; Electrical Planning only had PM plan, CM Plan and Project, so its electrical CM / BD jobs (b657) could not be reached from it.
- Electrical Planning now also has **⚡ Electrical jobs** and **⚡ Electrical assigned jobs** — for the Central Electrical planner and for admin. They show what the CE planner's Jobs list shows: electrical / other / unknown corrective work and the PMs with electrical points. An admin there sees the CE planner's view (?ce=1, like ?ac=1 for Air-con) — for what is shown only, never for permissions.
- Files: server/elec.py, static/index.html, static/sw.js.

## CMMS b659 — 2026-12-11 (Rejecting a PM: choose which part goes back)
- Before: rejecting a PM always sent it back to the plant crew only. Central Electrical's part stayed "Completed — electrical part stopped", so an electrical point that was the reason for the rejection could not be redone (e.g. PRM-2610-910).
- Now, on a PM with plant AND electrical points, Reject asks **which part goes back**: Plant part (as before) · ⚡ Electrical part · Both. A reason is still required.
  - Electrical part: Central Electrical's part reopens (answers kept, can be changed) and their technician + planners are told, with the reason. The job stays waiting for acceptance, and acceptance is blocked until Central Electrical submits again. The plant crew is not disturbed.
  - Plant part / Both: the job goes to Rework for the plant crew as before (and, for Both, the electrical part reopens too).
  - An all-electrical PM has only Central Electrical's part: a rejection reopens it and goes to them, not to the plant crew.
- New column pm_elec.reopened_at (added on start).
- Files: server/jobs.py, server/elec.py, static/index.html, static/sw.js.

## CMMS b658 — 2026-12-11 (fix: Central Electrical could not answer the cleaning point on an electrical-only PM)
- On a PM with only electrical points (e.g. PRM-2612-483, EP1CTC10 control cabinet) the common cleaning point is Central Electrical's (b643) and shows on the ⚡ electrical page, and Submit needs it — but saving it was refused with "this point is the plant technicians'" (ERR-30CA), because the save read the point's own flag instead of the job's checklist. The job could never be closed ("not answered yet: no. 4").
- Saving now decides whose point it is from the job's checklist, the same rule the screens and Submit use. Nothing else changes: plant points stay the plant's, electrical points Central Electrical's.
- Files: server/pm.py. No database change.

## CMMS b657 — 2026-12-11 (Electrical CM / BD goes to Central Electrical on all three plants)
- BFLFP (wet food) now works like BFL and BFLPC: a CM / BD job whose department is Electrical & Control leaves the plant planners' and managers' lists, the CM plan and the plant crew board, and is Central Electrical's. PM is unchanged (the plant crew still does the plant points; the electrical points are Central Electrical's as before).
- Setting a job to Electrical & Control when a PLANT crew already has it: not started (Reported / Waiting assignment / Assigned, never started) → it is taken off that crew (back to Reported, no lead, no board), so it lands on Central Electrical's list; the crew is told. Already started → it stays with the crew that began it, and the CE planners' notification says it is in progress with the plant crew. A job the CE board already gave its crew is not touched.
- Central Electrical users can now switch to BFLFP with the plant chips (before: BFL and BFLPC only). The save message says when a job was taken off the plant crew, or stays with it because it was already started.
- Files: server/elec.py, server/jobs.py, static/index.html, static/sw.js. No database change.

## CMMS b656 — 2026-12-11 (Machine status: new Rank A machines get their area by themselves)
- After the A/B/C import, a BFLPC machine that is Rank A but has no area yet is filed by its asset code, the same rule the plant list was marked by: G0 / WP / WT → Utility · BF4 → Pack line 4 · BF6 / BF8 → Pack line 6 & 8 · otherwise the line digit (ET1, LI2, GD2, WG3 …) → Process line 1 / 2 / 3. Areas already set (by the seed or by hand) are never changed; Settings › Area still overrides.
- Files: server/machstate.py.

## CMMS b655 — 2026-12-11 (Machine status: running hours + monthly review)
- The machine signal is used for running hours and history only. Breakdowns stay with the BD jobs. "Stops to explain" is switched off (Settings › "Ask to explain stops" brings it back); the run / stop history is still kept.
- New tab Monthly review: per Rank A machine with a signal — running hours and starts (signal), signal coverage %, BD jobs and BD downtime (from the BD jobs, by the same count as the KPI page: kpi_downtime, Rank A, operating hours), MTBF = running h ÷ BD jobs, MTTR = BD downtime ÷ BD jobs, availability = run ÷ (run + BD downtime). Grouped by area, with plant totals and an Excel download for the monthly meeting.
- Files: server/machstate.py, static/index.html, static/sw.js.

## CMMS b654 — 2026-12-11 (ShareIO route topic …/all)
- ShareIO publishes a route's values on <topic>/all (seen live: shareio/BFLPC/all). Each value is now filed under both names, shareio/BFLPC/all/LI1LQP01 and shareio/BFLPC/LI1LQP01, so the tags in the CMMS mapping sheet work as typed.
- Files: server/machstate.py.

## CMMS b653 — 2026-12-11 (Machine status reads ShareIO's own message format)
- ShareIO publishes one JSON message per route: {"quality","route","source","ts","values":{tag: value,…}}. Each entry of "values" is now a tag named <topic>/<tag> (e.g. route topic shareio/BFLPC → shareio/BFLPC/LI1LQP01). route / source / ts are no longer listed as tags. A quality other than "good" refreshes nothing, so those machines fall to "no signal".
- "No value for (s)" may now be 0: a machine keeps its last state as long as the broker is connected — for ShareIO routes that publish on change only. Losing the broker for 30 s is "no signal" either way.
- Files: server/machstate.py, static/index.html, static/sw.js.

## CMMS b652 — 2026-12-11 (Machine status: grouped by area, side-by-side lists)
- Live view is now one vertical list per area, the areas side by side: Process line 1 · Process line 2 · Process line 3 · Pack line 4 · Pack line 6 & 8 · Utility (and "Other" for a machine with no area). Each list has its own Running / Stopped count; stopped machines come first, machines without a tag last (faded). All Rank A machines show, with or without a tag.
- BFLPC's 100 Rank A machines are filed into those areas once, on first start, from the plant's marked-up list (new table ms_group). ET1VCL01 (Cooler line 1) was not marked and went to Process line 1.
- Settings: a new Area column per machine (change it and Save tags and areas). Report: rows grouped under the area headers.
- Files: server/machstate.py, static/index.html, static/sw.js. No change to existing tables.

## CMMS b651 — 2026-12-10 (Machine status: running / stopped from ShareIO over MQTT)
- New page **Machine status** (สถานะเครื่องจักร), after Dashboard, for admin, Engineering Center, managers, planners and technicians. It shows the Rank A machines of the plant you are in.
  - Live: a tile per machine — Running / Stopped / No signal, for how long, today's run % and stops. Refreshes every 5 s.
  - Stops to explain: every stop of 5 min or more (setting). A manager / planner / admin marks it **Breakdown** (linked to the BD job reported on that machine around then, when there is one) or **Planned** with a reason (changeover, no material, cleaning, break, PM …). Shorter stops are filed as micro-stops by themselves.
  - Report: per machine for a date range — run, breakdown, planned, micro, unexplained and no-signal hours, availability, MTBF and MTTR from the signal.
  - Settings (admin): the Mosquitto broker (address, port, user, password, topics), which tag means "running" for each Rank A machine (1 or 0 = running), and the tags received so far.
- server/machstate.py subscribes to the broker (paho-mqtt, reconnects by itself) and writes a run / stop row only when a machine changes. No signal for 90 s (setting) = "no signal", which is never counted as a stop. Nothing creates, changes or closes a job.
- ShareIO may send one topic per tag (shareio/PC/X100 → 1 / 0 / true / false / {"v":1}) or a JSON batch (shareio/PC/all → {"X100":1,…}, filed as shareio/PC/X100 and shareio/PC/all/X100, so a JSON heartbeat keeps the single-tag topics alive). See docs/shareio-mqtt.md.
- New tables ms_signal and ms_event (made on start). New file data/machstate.json (off until set up). requirements.txt: paho-mqtt — run Install requirements.bat once.
- Files: server/machstate.py (new), server/app.py, static/index.html, static/sw.js, requirements.txt, docs/shareio-mqtt.md (new).

## CMMS b650 — 2026-12-09 (LINE packing card: what is in the packing bins)
- The daily packing card in the LINE group keeps everything it had and gets one new section at the bottom: ถังบรรจุ · Packing bins — PK01–PK06, the product now running into each bin (from Auto Route, the same live data as the Packing dashboard), the packing machine(s) it feeds and the production number. An idle bin shows "ว่าง · idle".
- It is what is in the bins when the card is sent (08:15 by default), so the heading carries that time. Only on the plant Auto Route belongs to (BFLPC); if the Auto Route PC has not pushed for 30 s the section says "no data from Auto Route".
- The Packing dashboard's bins come from the same function now (autoroute.bins_now) — no change there.
- System settings › LINE › Preview: nested boxes keep their width (needed for the new rows).
- Files: server/autoroute.py, server/linebot.py, static/index.html, static/sw.js. No database change.

## CMMS b649 — 2026-12-09 (fix: Cleaning-point review "To" date)
- Between midnight and 07:00 the review page's "To" date showed yesterday (it used UTC). It now uses the local date.
- Files: static/index.html, static/sw.js.

## CMMS b648 — 2026-12-09 (fix: Add asset layout)
- b647 closed one box too many in the Add new asset pop-up, so only Asset ID and Name were laid out and the rest floated outside. Fixed.
- Files: static/index.html, static/sw.js.

## CMMS b647 — 2026-12-09 (Add asset: duplicate Asset ID blocked)
- Add new asset warns in red under Asset ID as soon as you type an ID that already exists in this plant (active or retired; capitals and spaces ignored), and **Add asset** refuses to save it. The server checks the same way, so it cannot get in from another screen either. The same ID in another plant is allowed.
- Files: server/pm.py, static/index.html, static/sw.js.

## CMMS b646 — 2026-12-09 (Add asset pop-up stays open)
- Assets › **Add new asset** (and the Delete asset pop-up) no longer closes when you click outside it — only ✕ or Cancel close it, so nothing typed is lost.
- Files: static/index.html, static/sw.js.

## CMMS b645 — 2026-12-09 (Cleaning-point review for old PMs — admin)
- New admin page **System settings › ทบทวนจุดทำความสะอาด (PM เก่า)**. It lists finished PMs whose cleaning row is still empty (date range, 90 days by default). Tick them (or tick all) → **✓ ยืนยันที่เลือก** → confirm pop-up.
- A confirmed row shows **✓ OK** on the sheet and the PDF and counts in the totals (e.g. รวม 7 · OK 7). The technician's own answers (pm_results) are not touched.
- Who confirmed it, when and from which PC is kept in the new table `pm_retro` and in the **Audit log** (area "PM results"). The **ยืนยันแล้ว** tab lists every confirmation and can undo it; an undo is logged too.
- Files: server/pm.py, server/db.py, server/audit.py, static/index.html, static/sw.js.

## CMMS b644 — 2026-12-09 (PM sheet total counts the cleaning row)
- "รวม N รายการ" on the printed PM sheet now counts every row listed, the cleaning row included — an old weekly with 5 points plus the cleaning row reads **รวม 6 รายการ · OK 5 · NG 0**. The job's checklist view says "done 5/6" the same way. OK and NG count only what was answered.
- `server/pmreport.py`, `static/index.html`, `static/sw.js`.

## CMMS b643 — 2026-12-09 (Cleaning point: one common point, not two)
- The cleaning point is **one point common to both teams**. At the next server start the electrical copies b639 added (e.g. #13 on AIR COMPRESSOR and EXTRUDER) are switched off — not deleted — and logged in each checklist's History as "system (b643)". Every sheet keeps its single common point.
- On a PM: if the PM has plant (mechanical) points, the plant technician answers it; on an electrical-only PM, Central Electrical answers it. Old PM reports show the one empty cleaning row (b640) on every PM, mechanical or electrical.
- `server/db.py`, `server/pm.py`.

## CMMS b642 — 2026-12-08 (Packing dashboard: Auto Route bins PK01–PK06, BFLPC)
- New card **ถังบรรจุ PK01–PK06 ตอนนี้ / packing bins now** on the Packing dashboard (BFLPC only): for each bin the product now coming from the Auto Route batching system (`c_temp2`), production no, source bin and start time, the packing machine(s) it feeds, and a live / no-data badge. Refreshes every 5 s. Picking a packing machine in the filter outlines its bin.
- Bin → machine: PK01 Pack 1 - Rovema + Pack 8 - Formfill Mini · PK02 Pack 2 - Form Fill · PK03 Pack 3 - Rotary Pack · PK04 Pack 4 - Statec · PK05 no packing machine · PK06 Pack 6 - Chronos (`machines` in `data/autoroute.json`).
- The Auto Route PC (BLUEFALO2, SQL Server 2014, `auto_route.thaisia.openbin_running`) is behind a firewall, so the server does not read it: `tools/autoroute-push.ps1` runs on that PC (plain Windows PowerShell, nothing to install), reads the RUNNING rows every 5 s and POSTs them out to `/api/autoroute/push` over the public link. A row is in bin PK0n when `c_location_end` (else `c_location_start`, `c_dest_bin`) reads BAGGING 0n. Read only — nothing is written to Auto Route.
- `/api/autoroute/push` needs no login; it is checked with the token in `data/autoroute.json` (random, made on first start). No push for 30 s = the card says no data.
- On the Auto Route PC the script runs as the Windows service **BFL Smart Pack** (`BFLSmartPack`, Automatic delayed start, restarts itself): `tools/install-bfl-smart-pack.ps1` builds it with the C# compiler already in Windows — nothing downloaded.
- Setup: `docs/autoroute-push-setup.md`.
- New `server/autoroute.py`, `tools/autoroute-push.ps1`, `tools/install-bfl-smart-pack.ps1`, `docs/autoroute-push-setup.md`; `server/app.py`, `static/fg.html`, `static/sw.js`. Backups of the previous files in `Claude outputs/b642-backup`.

## CMMS b641 — 2026-12-08 (Checklist sheet marks the electrical points)
- The checklist sheet now shows **⚡ ไฟฟ้า / Electrical** beside every point Central Electrical answers. Without it, the two cleaning points added by b639 — one for the plant crew, one for electrical — looked like the same line twice.
- `server/pm.py`, `static/index.html`, `static/sw.js`.

## CMMS b640 — 2026-12-08 (Old PM reports: empty cleaning row)
- Finished PMs that were never asked the cleaning point now show it as an **empty row at the end** of the checklist — no OK, no NG, no note — on the printed PM sheet and in the job's checklist view, so old and new reports have the same layout. All three plants; the electrical copy only on PMs that had electrical points.
- The row is never ticked and is not counted: "รวม N รายการ", OK and NG stay what the technician was given and answered. Nothing is written to the database.
- PDFs already filed in the report archive keep their old copy until printed again.
- `server/pm.py`, `server/pmreport.py`, `static/index.html`, `static/sw.js`.

## CMMS b639 — 2026-12-08 (Cleaning point on every checklist, mechanical and electrical)
- At the next server start, once: **การเคลียร์สิ่งแปลกปลอม/ความสะอาดก่อนส่งมอบทุกครั้งหลังเสร็จงาน** (every run, method เช็ค/ทำ) is added at the end of every checklist that does not have it — all 50 BFL sheets, and the few BFLFP / BFLPC sheets that missed it. A sheet with electrical points also gets an **electrical copy**, so Central Electrical confirms cleaning after its own work. Each addition is in the checklist's change history as "system (b639)".
- On a PM, each team is asked only for its own copy: a mechanical-only PM gets the mechanical one, an electrical-only PM the electrical one, a PM with both gets both. An answer already given is always kept.
- Tested on a copy of the database: 122 points added (BFL 50 + 33 electrical, BFLFP 2, BFLPC 1 + 36 electrical); mixed, mechanical-only and electrical-only PMs each showed the right copies.
- Finished PM records are not changed.
- `server/db.py`, `server/pm.py`.

## CMMS b638 — 2026-12-08 (Checklist-group picker lists every group)
- The checklist-group dropdown (PM › Checklists, and the sheet opened from Assets / the PM calendar) offered only the machine's own group and up to 10 whose names look alike — for AC1ACS01 just AIR COMPRESSOR, AIR CONDITIONER SYSTEM, AIR DRYER, AIR LOCK, CONDITIONER, RO SYSTEM. It now lists **Suggested for this machine** first, then **All checklist groups** of the plant, A–Z. The "not yet grouped" placeholder is left out.
- Picking a group still waits for Save and the confirm pop-up (b635).
- `server/pm.py`, `static/index.html`, `static/sw.js`.

## CMMS b637 — 2026-12-08 (Unsaved-changes pop-up: wider, buttons in one row)
- The pop-up is wider (up to 640 px) so **Stay on this page · Leave without saving · Save and continue** sit side by side in one row; on a phone they still wrap.
- `static/index.html`, `static/sw.js`.

## CMMS b636 — 2026-12-08 (Checklist sheet: a pop-up whenever you leave with unsaved changes)
- Leaving a checklist sheet that has unsaved changes — any menu item, Apps, Sign out, switching plant, the ‹ back button, another machine (search, Prev / Next) — now opens a pop-up listing the unsaved changes, with **บันทึกแล้วไปต่อ / Save and continue**, **ออกโดยไม่บันทึก / Leave without saving** and **อยู่หน้านี้ / Stay on this page**.
- Closing or reloading the browser tab with unsaved changes shows the browser's own "Leave site?" warning.
- No pop-up when nothing has changed.
- `static/index.html`, `static/sw.js`.

## CMMS b635 — 2026-12-08 (Checklists page: group dropdown waits for Save too)
- b633 covered the sheet opened from Assets / the PM calendar, but **PM › Checklists** has its own group dropdown at the top, and it still re-linked the machine the moment a group was picked. It now works like the rest: the change waits under the orange bar, and **Save** shows the confirm list.
- Moving to another machine (search box, Prev / Next) with unsaved changes asks first.
- Under the sheet header a short line now says that frequency and group changes are only saved after Save and confirm, so nobody expects them to save by themselves.
- `static/index.html`, `static/sw.js`.

## CMMS b634 — 2026-12-08 (Reports: search after you finish typing)
- The search boxes on the Reports page (issued reports, and the PM reports list) filtered on every key press — the list redrew under you and Thai typing broke mid-word. They now search once you stop typing for 0.8 s, or straight away on **Enter**; while the Thai keyboard is still composing a character nothing happens. The cursor stays in the box.
- `static/index.html`, `static/sw.js`.

## CMMS b633 — 2026-12-08 (Checklist sheet: Save button and a confirm list)
- On a machine's checklist sheet, clicking a frequency box (Week / 1M / 3M / 6M / 1Y), clicking the coloured number, or picking another checklist for the machine used to save **immediately**, with nothing to catch a slip. These changes now wait on the page under an orange bar "✎ N unsaved changes" with **Discard** and **💾 Save**.
- **Save** opens a confirm pop-up listing every change — "#7 … Frequency: Weekly → 1 month", "ET1ETD01 uses the checklist: SEWING MACHINE → EXTRUDER" — and, when a frequency changes on a checklist shared by several machines, how many and which. Nothing is written until **Confirm and save**.
- Leaving the sheet with unsaved changes asks first.
- Re-linking a machine to another checklist is now recorded in the asset log, table `asset_log`, action `pm_sheet` — readable in System settings › Database (who, when, from which checklist to which) — a wrong link changes every PM the machine gets, so it must be traceable.
- The full **Edit checklist** mode already worked this way and is unchanged.
- `server/pm.py`, `static/index.html`, `static/sw.js`.

## CMMS b632 — 2026-12-08 (PM sheet: blank rows numbered after the last point)
- The grey blank rows under the checklist on the printed PM sheet were numbered from the count of points, so a PM with points 1-5 and 7 printed a second, grey "7". They now carry on from the highest point number (8, 9 …).
- `server/pmreport.py`.

## CMMS b631 — 2026-12-08 (withdrawn)
- The "missed" line on old PM records was tried and taken out the same day: old PM records show exactly what was recorded, as before. Only b630 stays — "every run" points are on every PM from now on.

## CMMS b630 — 2026-12-08 ("Every run" checklist points now reach every PM)
- A checklist point marked **ทุกครั้งที่ปฏิบัติงาน / every run** — e.g. การเคลียร์สิ่งแปลกปลอม/ความสะอาดก่อนส่งมอบทุกครั้งหลังเสร็จงาน — was only asked by an "every run" PM job, which the plan never raises, so it never appeared on a technician's checklist. It is now added to **every PM job of that machine, whatever its frequency** (weekly, monthly, 3/6-month, yearly).
- It goes with whoever does the PM: on a PM whose own points are all electrical, Central Electrical answers it; otherwise the plant technician does.
- PMs already started or finished keep the list they were worked from — their records are not changed. Jobs not started yet pick the point up automatically.
- `server/pm.py`.

## CMMS b629 — 2026-12-08 (Checklist header: the right company per plant)
- The PM checklist sheet on screen (Assets › PM sheet, and PM › "+ New group") had BFLFP's name written in — "บริษัท บลูฟาโล่ ฟู้ด โปรดักส์ จำกัด" — so BFLPC and BFL sheets showed the wrong company. The header now follows the plant you are working in: BFL "บริษัท บลูฟาโล่ จำกัด", BFLFP "บริษัท บลูฟาโล่ ฟู้ด โปรดักส์ จำกัด", BFLPC "บริษัท บลูฟาโล่ เพ็ทแคร์ จำกัด" — the same names the printed PM / repair forms already used.
- `static/index.html`, `static/sw.js`.

## CMMS b628 — 2026-12-06 (LINE packing card sent twice)
- The daily LINE packing card could arrive twice. Its once-a-day flag (`auto_day` in line.json) is checked by every copy of the server on its own, so when two copies run at once — the Windows service plus one started by hand or from VS Code — both found "not sent yet" in the same minute and both pushed it. The day is now claimed with a file created atomically on disk (`data/line-report-<day>.claim`); only the first copy sends, the other skips. Claims older than 14 days are removed.
- "Send now" on the LINE page is not affected — it always sends when pressed.
- `server/linebot.py`.

## CMMS b627 — 2026-12-04 (One language switch, everywhere)
- **CMMS header** now has the language button (EN / ไทย) next to Apps, like the FG, PR and Warehouse apps. Before, the CMMS only had it in the footer and the More menu, so people went back to the Apps screen to change it.
- **Every app follows the same choice.** The language is kept in the browser and shared by CMMS, FG Stock, PR and Warehouse; an app already open in another tab switches as soon as it is changed in any of them.
- The header title and the Sign out button follow the language too; the Warehouse button now reads EN / ไทย like the others.
- `static/index.html`, `static/fg.html`, `static/pr.html`, `static/wms.html`, `static/sw.js`.

## CMMS b626 — 2026-12-04 (Apps screen fits the screen; Users and System settings on it)
- **Apps screen on a notebook / PC:** the plants share the screen height and each plant's apps sit in one row across the full width, so all three plants show without scrolling (checked at 1280×650, 1366×768, 1920×1080). Icons and labels scale with the window height. Phones keep the 3-column scrolling layout.
- **Users** and **System settings** buttons in the Apps top bar (admin only). They are set up once for every app and plant, so they no longer need a trip through the CMMS menu: each opens the CMMS straight on that page.
- `static/index.html`, `static/sw.js`.

## CMMS b625 — 2026-12-04 (Logos: BFLPC uses the BFL logo, BFLFP mark only)
- **CMMS, now and for every report (old ones too):** BFLPC shows the **BFL logo** (header, app-choice screen, login plant tile). Reports on **BFLFP** print the BFLFP mark only, with no "Bluefalo" text: daily report, maintenance form, job form, PM sheet, daily work plan, PM checklist sheet and the QR labels. BFL is unchanged.
- **FG and Packing on BFLPC:** the BFL logo from **5 Dec 2026 08:00**: pallet slips packed from then, packing reports from production day 5 Dec, and stock cards, receive/issue records and printed lists printed from then. Older slips and reports keep the BFLPC logo (`PC_BFL_LOGO_FROM` in `server/fg.py`, `PCBFL` in `static/fg.html`). BFLFP keeps its mark (no text).
- `server/fg.py`, `server/reports.py`, `server/pmreport.py`, `server/jobform.py`, `server/planreport.py`, `static/fg.html`, `static/index.html`, `static/sw.js`. Backups of the previous files in `Claude outputs/b625-backup`.

## CMMS b624 — 2026-12-04 (Packing report: start time chain + pack head name)
- **เวลาบรรจุ เริ่ม (start)**: pallet 2, 3 … of a lot now start when the pallet before it on the same packing machine was finished (its packing-checker scan). The first pallet still starts at its first print time. Stop is unchanged (checker scan). Before, slips printed together all showed the same start.
- **หัวหน้าหน่วยงานบรรจุ**: the signature line now shows the name typed on the lot's pallet slips (ผู้แพค), up to 3 names. Empty slips leave the dotted line.
- Only for production days from **4 Dec 2026** on (`B624_FROM`). Older reports, also when downloaded again, keep the old times and the dotted line.
- Same in the Excel file, the on-screen preview/print and the saved report. `server/fg.py`, `static/fg.html`, `static/sw.js`.

## CMMS b623 — 2026-12-04 (BFLFP machine criticality A/B/C)
- BFLFP machine criticality from `PM_Template_Complete_v2.xlsx` (sheet 1_Asset Register, column Criticality): 151 machines set once at server start — **42 A · 82 B · 27 C** — by asset code, criticality only. Data in `server/seed/bflfp_criticality.json`.
- Not in the list, so unchanged: W01OT02–07 (toilets, water and steam piping) and the test row `werty`. In the list but not in the CMMS: W01MI14.
- The BFL seed (b619) and this one now share one loop in `server/db.py`, each with its own run-once flag. BFL is not re-applied.
- With this, BFLFP's dashboard breakdown figures (Rank A only, b621) fill in.

## CMMS b622 — 2026-12-04 (KPI targets from the ENG monthly report)
- Dashboard targets now match the ENG KPI report: **availability ≥ 98%** (was 90), **PM compliance ≥ 95%** (was 90), **MTTR ≤ 45 min** (was 4 h), and **MTBF ≥ 140 h** (new — the MTBF card shows the target and turns green/red). Utility ≤ 425 kWh/t is recorded with the targets but not measured in the CMMS.
- "Machines below target" on the availability ring now counts against 98%.
- `server/kpi.py`, `static/index.html`, `static/sw.js`.

## CMMS b621 — 2026-12-04 (Breakdown figures on Rank A machines, all 3 plants)
- Dashboard breakdown figures now count **Rank A machines only** on BFL, BFLFP and BFLPC: Fleet MTTR, Machine down per BD (eng/prod split), Fleet MTBF and its worst list, availability ring and worst list, BD count, BD loss %, and the Downtime panel. The same applies to the dashboard PDF report.
- A switch on the dashboard (**BD: A machines | All**) shows every machine for comparison; the choice is remembered on that browser.
- A line above the MTTR card says which machines the figures stand on ("Rank A machines only (N of M)"). A plant with no A machines yet (BFLFP today) shows "—" and says so.
- Unchanged: job totals, PM compliance, CM/PM completion, OEE and the per-machine list keep every machine.
- `server/kpi.py` (`/api/kpi` and `/api/kpi/downtime` take `crit=A` by default, `crit=all`), `static/index.html`, `static/sw.js`.

## CMMS b620 — 2026-12-04 (Assets: "No checklist group" save now sticks)
- Putting an asset on a checklist (one row or ticked rows) saved, but the asset stayed in **No checklist group** showing PENDING. The machine → checklist map is cached, and its change-check only counted the pins; a move from PENDING to a real checklist removes one pin and adds one, so the count never changed and the old map was served (to the PM calendar too). The check now also sees which sheet each machine is on, and saving an asset clears the cache. Server only: `server/pm.py`.

## CMMS b619 — 2026-12-04 (Fleet MTTR units in Thai)
- Fleet MTTR and its target now show the same units in Thai and English: `2m`, `4h 00m`. Thai used to mix them ("4ชม 0m").
- BFL machine criticality A/B/C from the engineering machine list SD-SP-ENG02-01 Rev.02 (master 17.11.69): 655 machines set once at server start (184 A · 339 B · 132 C), by asset code, criticality only. Data in `server/seed/bfl_criticality.json`; the 61 BFL machines not in the list keep B. Review sheet: `docs/BFL_criticality_review.xlsx`.

## CMMS b618 — 2026-12-03 (LINE packing card: total first)
- The day's total (t, pallets, bags, lots, change vs the day before) now opens the card, big, in the orange header;
  the phone notification line starts with it too ("📦 60.3 t · 120 pallets — Packing PC 02/12/2026 …").

## CMMS b617 — 2026-12-03 (daily packing report to the LINE group)
- System settings › LINE alerts › "Daily packing report → LINE": every morning at the set time (default 08:15)
  a LINE card (Flex message) for the production day that just ended (08:00 → 08:00) goes to the chosen group:
  total t / pallets / bags / lots with the change vs the day before, the three shifts, each packing machine,
  top 5 products, issues (waiting packing check, rejected by FG, checker blocks) and an "Open dashboard" button.
  Same numbers as the Packing dashboard (fg._pd_shift). One card = one message per group member.
- Preview on the page (drawn the way LINE shows it), Send now for any production day, plant choice, last result.
  A server that was off at the set time sends when it starts (same day). CMMS_LINE_REPORT=0 turns the loop off.
- linebot.py: pack_report_data / pack_report_flex / send_pack_report, /api/line/report/preview, /report/send.

## CMMS b616 — 2026-12-03 (LINE alerts: "last call from LINE" on the page)
- The webhook records the last call it got from LINE (time, accepted / refused and why, events) and the page shows
  it under step 2: nothing yet = LINE cannot reach the address (Use webhook off / Verify fails / tunnel blocks it);
  refused = the Channel secret is not the one of the channel LINE calls from; received · join = the group is in.

## CMMS b615 — 2026-12-03 (LINE alerts page opens again once the token is saved)
- With a working token saved, the page showed this month's usage through n0(), a helper that exists in FG Stock
  but not in the CMMS page — so the page stopped opening. It now uses the CMMS page's own n0f().

## CMMS b614 — 2026-12-03 (LINE alerts page: real error text, Test saves first)
- A refused Save / Test showed only "api". The page now shows the server's own reason (e.g. "save the channel
  access token first", "token is wrong or expired", "choose the group first").
- "Send a test" saves what is typed first. The token / secret boxes no longer take the browser's saved login
  password (autocomplete new-password), and are checked before saving: the long-lived token is ~170 characters,
  the channel secret 32 characters (0-9 a-f).

## CMMS b613 — 2026-12-03 (System settings › LINE alerts)
- LINE Notify closed (31 Mar 2025). New admin page ตั้งค่าระบบ › แจ้งเตือน LINE / LINE alerts sends to a LINE group
  through a LINE Official Account (Messaging API): paste the Channel access token + Channel secret, put the
  webhook URL shown on the page into LINE (https, public address), allow the account to join groups, invite it
  into the group — the group appears on the page (the bot answers "connected" in the group, a free reply).
  Pick it, switch on, Save, Send a test. The page shows this month's usage against the plan's quota.
- New server/linebot.py: /api/line (settings, admin), /api/line/test, /api/line/webhook (no login, checked with
  the channel secret signature). linebot.send(text) is the one call for future alerts — never blocks or raises;
  the last result (OK / why it failed) is shown on the page. Settings in data/line.json (not in the database).
- Cost note on the page: one push to a group counts once PER MEMBER against the free monthly quota.

## CMMS b612 — 2026-12-02 (server manager: quieter service button, public-link reason)
- The red "Remove the Windows service" button is now a grey "Service options ▾" menu: Open Windows
  Services · Remove the Windows service... (still asks to confirm and for administrator).
- Public link: when it is not reachable the panel says why (e.g. HTTP 502, timed out, TLS error);
  it is rechecked every 16 s, so right after a start it can take ~20 s to turn "reachable".
- File: tools/smartfactory/BFLSmartFactory.cs — run build.bat again.

## CMMS b611 — 2026-12-02 (server manager: public-link check works)
- "Public link: tunnel running but the link does not answer yet" while the link worked: the panel's check
  used .NET Framework's default TLS 1.0, which Cloudflare refuses. It now uses TLS 1.2.
- File: tools/smartfactory/BFLSmartFactory.cs — run build.bat again.

## CMMS b610 — 2026-12-02 (server manager: correct status when the CMMS runs as the Windows service)
- Running as the service (SYSTEM account), the panel showed Memory 0 MB, no uptime and "Public tunnel: NOT
  running": Windows hides another account's process paths / command lines from a normal user, so the
  CMMS's processes were not found. They are now also found as the children of the service process.
- "Public link" is now checked for real: the panel asks <public link>/api/health every ~16 s and says
  reachable / not reachable (instead of only looking for the tunnel process).
- "The CMMS stopped by itself" is no longer reported while the Windows service is running or starting it
  (e.g. right after installing the service, when the old VS Code copy is stopped).
- Errors only no longer shows the tunnel's normal "context canceled / request ended abruptly" lines.
- build.bat builds BFLSmartFactory.new.exe and swaps it in (the exe is in use by the panel and the service):
  stops the service a few seconds, closes the panel, replaces the file, starts the service and the panel.
- Files: tools/smartfactory/BFLSmartFactory.cs, tools/smartfactory/build.bat — run build.bat again.

## CMMS b609 — 2026-12-02 (BFLSmartFactory.exe — Windows service + server manager)
- One real Windows program, BFLSmartFactory.exe (built on the PC by tools\smartfactory\build.bat with the
  C# compiler inside Windows; no Visual Studio, nothing to download):
  * the control panel: status (running / starting / stopped, version, uptime, memory, public tunnel),
    Start / Stop / Restart, Open CMMS / public link / folders, live log with "Errors only", tray icon,
    "open at Windows log-on", close = keep in tray, a "BFL Smart Factory" desktop icon;
  * the Windows service "BFL Smart Factory (CMMS)" (BFLSmartFactory.exe --service): runs python run.py
    hidden, starts with the PC (delayed auto, before anyone logs in), restarts the CMMS if it stops
    (5 s, backing off to 60 s), Windows restarts the service itself on failure; output to
    data\logs\server-console.log (rotated at 20 MB).
  * "Install as Windows service" / "Remove the Windows service" in the panel — asks for administrator
    once; the service is set so any signed-in user can start / stop it from the panel afterwards.
- Without the service it still works (starts the CMMS as a hidden background program).
- Supersedes the PowerShell panel of b608 (kept in tools\ but no longer needed).
- Files: tools/smartfactory/BFLSmartFactory.cs, tools/smartfactory/build.bat.

## CMMS b608 — 2026-12-02 (Server Control Panel — start / stop / restart without VS Code)
- New Windows app "BFL Smart Factory - Server Control Panel" (tools\CMMS-Control-Panel.ps1; open it with
  "CMMS Control Panel.bat" or the "BFL Smart Factory" desktop icon it makes on first run).
  Status (running / starting / stopped, version, uptime, memory, public tunnel), Start / Stop / Restart,
  Open CMMS / public link / folders, live server log with an "Errors only" switch (errors and tracebacks
  in red), tray icon with Start / Stop / Restart, and options: start the server when the panel opens,
  restart it if it stops by itself, start with Windows (at log-on, in the tray), close = keep in tray.
- The server it starts runs hidden; its output goes to data\logs\server-console.log (rotated at 20 MB).
  Panel events go to data\logs\control-panel.log. Settings: data\control-panel.json.
- Also: Start CMMS.bat (minimized window, no pip install, refuses to start twice), Stop CMMS.bat (stops
  only the CMMS folder's processes, whole tree incl. tunnel), Restart CMMS.bat, Install requirements.bat.
- No install needed: Windows PowerShell 5.1 + WinForms.

## FG Stock b607 — 2026-11-30 (Sales2 truck loads: own-brand loading from the Sales2 file)
- Own-brand sales come from Sales2. Checker PC › ใบจัดรถ Sales2 / Sales2 truck loads: upload the Sales2
  "รายงานจัดสินค้าขึ้นรถ" (ReportPickingOrder .xlsx) — every truck load (PL…) is read with its vehicle, area,
  plan / ship dates, note, and per customer the DO numbers and the products + quantities. Uploading the same
  file again updates it (bags already loaded stay booked). Sales2 customers join the customer list.
  Test file 29/11: 27 truck loads, 1,690 lines, 121 customers, 372 Sales2 codes.
- Checker PC › จับคู่รหัส Sales2 / Sales2 code matching: each Sales2 code (DC11) is matched ONCE to its FG
  code(s) (FG020000608 — several allowed, e.g. a customer variant) or marked "not a plant product" (litter,
  treats, pads …). Suggestions come from FG product names (whole word: RD21 is not taken from "Bird21%").
  Bulk: accept every single suggestion · mark every code with no suggestion as not a plant product.
- Pallet Loader (phone): "🚚 Load a Sales2 truck" → choose the PL (kept 24 h on the phone). Each scanned pallet
  is matched to that truck's order line for the product: one customer → automatic, several → the loader taps
  the customer (bags left shown). Customer, PL no., plate and DO numbers are filled in; ordered / loaded / left
  are shown, with a warning (and a question) when the pallet is more than what is left. A product not on the
  truck: don't load, or load it for another customer. Truck list (progress per customer) and "truck loaded".
  No truck chosen = OEM / other customer, exactly as before (customer popup).
- Server: new server/sales2.py (/api/fg/s2/…: upload, loads, loads/{id}, match, map, map/auto, status);
  fg_release gets s2_load_id / s2_line_id; /issue checks the line is on the truck and is the scanned product.
  Loading more than ordered is allowed but logged ("OVER the order by …"). Bags rejected by the checker do not count.

## FG Stock b605 — 2026-11-29 (Report files: Excel always matches the preview)
- An Excel in Report files was a snapshot taken when it was saved. "Finish lot" saves one also when the lot is
  PAUSED ("will come back"), so a lot paused before lunch kept an Excel with only the morning pallets
  (e.g. 261123121-PC: file 20–30 / 330 bags, preview 20–37 / 540 bags · 6,480 kg).
- Downloading an Excel from Report files now rebuilds it from the slips as they are now (same date, shift and lot)
  and refreshes the stored copy. PDFs are not touched — they stay exactly as printed / signed.
- Same for the shift Excel on Shift packing reports (made at shift end / Remake): the download is rebuilt first,
  and the page's pallet / bag / kg numbers are refreshed with it. Preview and Excel read the same data
  (_shift_rows), so a downloaded Excel now always holds what the preview shows.

## CMMS b606 — 2026-11-29 (Backup: database only by default)
- System settings › Backup › new setting "What to back up": Database only (default) or Database + photos
  + reports. Database only = cmms.db (+ fg_access_archive.db when present) and the small settings files
  (pm_plan.json, vapid_private.pem); data\uploads and data\Report are left for the plant's own copy job.
  On the test copy: 190 MB database -> 23 MB zip in 2 s (the full zip was 3.11 GB).
- A database-only zip is named cmms-backup-YYYYMMDD-HHMMSS-db.zip.
- The "Also copy to" example now shows its backslashes (D:\CMMS-Backup, \\NAS\backup\cmms).
- Files: server/backup.py, static/index.html, static/sw.js.

## CMMS b604 — 2026-11-25 (❄️ Air-con dashboard — AC team reviewed on its own, still counted in the plants)
- Admin › ❄️ Air-con Planning › "Air-con dashboard": the normal dashboard (PM compliance, CM closed, BD %,
  availability, weekly PM/CM %, PM daily, downtime, report extras) counted over the Central Air
  Conditioning team's jobs and machines only, for the plant picked. A blue banner says so.
- The AC planner's own Dashboard is the AC dashboard.
- The plant's dashboard is unchanged: AC work stays in the plant's numbers.
- How: those dashboard / KPI calls run with a per-request read scope (database.SCOPE) that reads `jobs`
  and `machines` through the AC team's job / machine ids (elec.ac_scope_ids, cached 1 min). SELECTs
  only, that request only. Checked on the copy: BFL machines 716 -> 39, PM planned 830 -> 34.
- Files: server/database.py, elec.py, app.py; static/index.html, static/sw.js.

## CMMS b603 — 2026-11-25 (❄️ Air-con asset list page)
- New page "Air-con asset list" — in the admin's ❄️ Air-con Planning menu, and in the AC planner's menu
  after Assets. Every air-con machine of all 3 plants: plant, code, name, location · floor, class, PM
  checklist group, PM frequency, AC team ✓ / No checklist group / Check, and what to check.
- Lists the machines in the AC team's checklist groups AND the ones that look like air-con but are not in
  the team yet (a new unit with no checklist group, a chiller, a cold room), so the list can be checked.
- Filters: plant (All / BFL / BFLFP / BFLPC) and All / In AC team / To check; search; download as CSV
  (opens in Excel). API: GET /api/elec/ac-assets (admin, Engineering Center, AC team).
- Files: server/elec.py, static/index.html, static/sw.js.

## CMMS b602 — 2026-11-25 (BFLFP "เครื่องปรับอากาศ" checklist group joins Central Air Conditioning)
- The AC checklist groups are found by name; "เครื่องปรับอากาศ" (BFLFP, 6 split units) was missed. The
  name list now has it and is applied once more on start ("ac:seed2"). Chiller and cold-room groups are
  NOT included — the plant decides. File: server/elec.py.

## CMMS b601 — 2026-11-25 (admin menu: ❄️ Air-con Planning)
- Admins get a "❄️ Air-con Planning" menu beside "⚡ Electrical Planning": Plan calendar, PM plan, CM Plan,
  Jobs and Assigned jobs of the Central Air Conditioning team — the same screens the AC planner sees,
  on the plant picked (BFL / BFLFP / BFLPC). The assign board opened from there is the AC board.
- Leaving the menu (any other page) goes back to the plant's own screens.
- How: the page adds ?ac=1 to its list / calendar / board / manpower calls while in that menu; the
  server honours it for admins only (elec.as_ac) and only to decide what to show.
- Files: server/elec.py, jobs.py, pm.py, teams.py, manpower.py; static/index.html, static/sw.js.

## CMMS b600 — 2026-11-25 (air-conditioning symptoms for the report screen)
- 15 new symptoms, category Air Condition, on all three plants (added once at start-up; one an admin later
  deletes stays deleted). With the 6 already there, the list has 21. Each one routes the job to Central
  Air Conditioning (b599):
  weak/uneven cooling · weak airflow / filter clogged · compressor not running · compressor cutting out ·
  indoor fan coil not running · outdoor condensing fan not running · ice on coil/pipe · refrigerant leak /
  low gas · drain pump / tray overflowing · bad smell · error code · breaker tripped · thermostat /
  temperature setting · coil dirty, needs cleaning · VRF system down (several units).
- File: server/db.py.

## CMMS b599 — 2026-11-25 (Central Air Conditioning team — PM, CM and planning, all 3 plants)
- New team in Users › edit: "❄️ Central Air Conditioning" (users.team = 'AC'), beside Central Engineering
  – Electrical. Tag the AC planner(s) and AC technicians and file them under ALL plants.
- What is AC work: PM on a machine whose PM sheet is an air-conditioning sheet (pm_templates.team = 'AC',
  seeded once from the sheet names — BFL "AIR CONDITIONER", BFLFP "คอยเย็นแอร์", BFLPC "AIR CONDITIONER
  SYSTEM"), and corrective work whose Department is Air Conditioning (b594 picker).
- AC planner: Jobs list, PM calendar, Assign-work board and Manpower show ONLY AC work and AC technicians,
  on whichever plant is picked (BFL / BFLFP / BFLPC). Crews are kept apart from the plant's crews.
- Plant planners / managers (and the Central Electrical planner) no longer see AC work on any of those.
- Setting a job's Department to Air Conditioning notifies the AC planners ("❄️ New air-conditioning job").
- Also scoped: the calendar's day numbers, the PM "To assign" side list, Assigned jobs (Now / Week / List)
  and the board's day count. Not yet: Dashboard / KPI split by team (they show the whole plant).
- Files: server/elec.py, teams.py, pm.py, jobs.py, admin.py, manpower.py; static/index.html, static/sw.js.

## CMMS b598 — 2026-11-25 (PM checklist opens in a pop-up)
- Clicking the "📋 Checklist" bar on a PM job now opens the checklist in a pop-up (job number, PM title,
  machine, done x/y, then the table of points with result / remark / who / when) instead of
  unfolding inside the card. Close with the button, Esc or a click outside. File: static/index.html.

## CMMS b597 — 2026-11-25 (PM job: checklist instead of one long paragraph)
- b596's side-by-side Two-part PM / Progress is undone — the job page is laid out as before.
  (Department stays hidden on PM jobs.)
- PM job › Reported issue: the description used to be the whole checklist run together as one
  paragraph. It now shows the title (e.g. "PM · Weekly · CRANE") and a "📋 Checklist · 5 points ·
  done 3/5" bar; click it to open the points as a table — No., point (⚡ = electrical point), method,
  normal value, result (✓ OK / ✗ NG / waiting), remark, who and when. Click again to close.
  Read live from the job's own PM sheet; a job with no sheet lists the points from its description.
- Files: static/index.html, static/sw.js.

## CMMS b596 — 2026-11-25 (job page: Two-part PM and Progress side by side)
- On a PM job that has an electrical part, "Two-part PM" (left) and "Progress" (right) sit in one row
  instead of two stacked cards — the whole stage of the work reads in one line. One column again on a
  narrow screen / phone. Jobs without the two-part card are unchanged.
- The Department picker (b594) is not shown on PM jobs — the PM sheet already splits plant / electrical.
- Files: static/index.html, static/sw.js.

## CMMS b595 — 2026-11-25 (blink only the job number — page no longer slows down)
- Late / due-today jobs no longer blink the whole row (or the whole card on phones). The row / card keeps
  a still colour (light red = late, light yellow = due today) and only the JOB NUMBER blinks.
- The blink now changes the badge background only, which the graphics card animates by itself: with 118
  late rows on screen the page spent ~1.3 s of every 5 s redrawing blinking rows; now ~0.
- "Blink off" still stops it (the number stays red). Files: static/index.html, static/sw.js.

## CMMS b594 — 2026-11-25 (job Department — planner can set it; Electrical & Control goes to Central Electrical)
- "Trade" is now "Department" (แผนก (ช่าง)) on the job page, the jobs table column and its filter.
  Departments: Mechanical · Electrical & Control · Automation · IT · Air Conditioning · Civil · Utility · Other.
- When a job is saved the department is still worked out from the symptom (problem type). If it comes
  out as Other / unknown, the planner sees a picker on the job page; the Save button appears only when
  the choice changes. Once saved it shows the department with ✏️ beside it to change it again.
- Electrical & Control sends a corrective job to Central Electrical (its planners get a notification);
  any other department returns it to the plant. Works the same whoever sets it (plant or CE planner).
- The planner's choice wins everywhere the trade is used: CE / plant job lists and boards, KPI by trade,
  manpower "needed by type", the printed plan.
- New columns jobs.trade / trade_by / trade_at (added on start). API: POST /api/jobs/{id}/trade.
- Files: server/jobs.py, elec.py, db.py, database.py, kpi.py, manpower.py, planreport.py, teams.py, pm.py;
  static/index.html, static/sw.js.

## CMMS b593 — 2026-11-25 (Jobs table: 200 jobs per page)
- Jobs › Table shows 200 jobs per page (100 / 200 / 500 can be picked; the choice is remembered).
  Pager above and below the table: « ‹ 1 2 3 … 7 › » and "201–400 of 1,058 jobs".
- Filters, chips, search and sort still run over EVERY job in the date range (1,200+ a month) first;
  only the finished list is cut into pages. Chip counts and Export Excel use the whole filtered list,
  not just the page on screen. A new filter, plant or date range starts again at page 1.
- Replaces b592's "first 120 rows, then the rest": the browser now only ever lays out one page.
- Tree view is unchanged. File: static/index.html (+ sw.js).

## CMMS b592 — 2026-11-25 (Jobs page: switching plant takes ~5 s)
- Measured on a copy of the live data (admin, Jobs › table, BFL -> BFLFP -> BFLPC): the job list is ~1,000
  rows x 66 columns (2 MB), and the table is ~30,000 cells the browser must lay out before it shows
  anything. On the plant server / PC these add up to the ~5 s.
- /api/jobs: rows are written straight to JSON instead of through FastAPI's per-value encoder —
  ~160 ms -> ~90 ms on the test copy (about 45 % less server time), and it now runs beside other
  requests instead of holding them up.
- Jobs table: the first 120 rows are drawn at once and the rest added right after, so the page appears
  in ~0.2 s instead of waiting for the whole table (~1.2 s on the test PC). Nothing is hidden: every row
  is there a moment later, and Export Excel / search / filters still use the full list.
- Files: server/jobs.py, static/index.html, static/sw.js.

## CMMS b591 — 2026-11-25 (whole app slow when changing pages — packing scan history)
- System health showed 600+ "server lag" stalls and slow calls led by FG packing: /api/fg/scans 7 s on
  average (15 s worst), /api/fg/slips-scan 8 s, /api/fg/summary 6.6 s. The server answers one request at
  a time on its main loop, so while one of these ran every other page in every browser waited — that was
  the "every page is slow".
- Cause: "was this slip scanned / revived before" is asked per slip, and fg_log had no index by slip, so
  each question read the plant's whole packing log (63,000 rows). New index fg_log(factory_id, kind,
  ref_id, action) — one day's scan history: 1.7 s -> 0.01 s on the test copy; each scan also faster.
- /api/fg/scans and /api/fg/summary now run beside other requests instead of in front of them.
- The index is built once when the server starts (a few seconds). File: server/fg.py.

## CMMS b590 — 2026-11-25 (plan all day · only new work goes to the technician)
- The 12:00 cut-off is gone: today can be planned and assigned all day (Assign-work board, Issue plan,
  calendar double-click). Only a day that has already passed is closed ("This day has passed — plan today").
- Save & assign on a day that already has a plan: a job that was already Assigned to that crew's lead on
  that day is the same assignment — it keeps its planned time and is NOT sent again. Only work new to a
  crew (or a person newly put on a job / crew) is announced: "📋 New work in your plan · Team A · 1 new job:
  PRM-2611-630". Re-saving a plan nobody changed sends nothing. The save message says how many new jobs
  were sent.
- Today's plan sheet is brought up to date on every Save & assign, all day (same plan number).
- Files: server/teams.py, server/planreport.py, static/index.html, static/sw.js.

## CMMS b589 — 2026-11-23 (admin login stuck on a white login page — PR app tile)
- Admins (and anyone with a PR role who gets the "choose an app" screen) were left on the login form with
  a white background after pressing Login. Since the PR app was added, fnbar.js lists 'pr' as an app, but
  the Apps screen had no name or icon for it and crashed half-way (it had already removed the blue login
  background, but never drew the app grid).
- Apps screen: a "Purchase Request (PR)" tile in every plant (shown whether FG Stock is on or off); opening
  it goes to /pr.html. An app with no name no longer crashes the screen.
- sw.js cache bumped so phones and PCs drop their saved copy. Files: static/index.html, static/sw.js.

## CMMS b588 — 2026-11-23 (Assets: put many machines on a PM checklist at once)
- Assets: tick rows → the blue bar now has "PM sheet: [checklist] Apply" — puts every ticked machine on
  that checklist (e.g. WG3SCF01–12 → SCREW DISCHARGER); they leave "No checklist group" and get that
  checklist's PM from their next due date. The PENDING placeholder is not offered.
- Editing one row: the PM sheet (and every suggestion box) empties when clicked so the whole list shows —
  a box holding "PENDING …" only suggested PENDING. Leave it empty and the old value comes back.
- index.html only (includes b587). Login footer now shows the real build (UIBUILD had stayed at b547).

## CMMS b587 — 2026-11-22 (asset import: new machines wait for a checklist · criticality count)
- Assets › Import: a machine the import ADDS no longer joins a PM checklist by name match. It waits as
  "pending checklist" in PM › "+ New group" (or the planner pins it to an existing group). Until then it
  has no PM and does not move anyone else's PM day. Name matching sent 18 liquid VALVES to the liquid
  AGITATOR checklist. Machines the import UPDATES keep the group they already have.
- The import message now says how many machines changed criticality (A/B/C) and how many new machines
  are waiting for a checklist.
- Criticality is read live everywhere (KPI by class, critical-machine list, job list, hover card), so
  after an import old periods are reported under the new class too; PM plan and jobs do not use it.
- Files: server/asset_import.py, static/index.html.

## CMMS b586 — 2026-11-20 (minutes shown as "m" in Thai)
- MTTR and every other figure drawn by fmin (dashboard KPI cards, machine KPI / history, targets)
  now read "1 m" / "1ชม 5m" in Thai as well as English, instead of "1 น".
- index.html only.

## CMMS b585 — 2026-11-20 (Manpower: technicians available vs hours the work needs)
- Assign-work board (desk and phone): a live bar under the pool chips —
  "👷 Available 30 h · 4 technicians (1 off) · Needed 34 h · 12 jobs · SHORT 4 h ≈ 1 technician"
  (green = enough, amber = over 85 %, red = short, grey = day off). It moves as jobs are put on crews.
  Needed = the day's own work + anything placed on a crew; overdue work from earlier days is listed
  separately until it is put on a crew. "Needed by type" splits PM / Mechanical / Electrical / …
- 👥 Who's in: untick a technician who is off that day (leave, sick, training) — planner / admin.
- ⏱ on every job card = estimated man-hours: planner's own figure (click ⏱ to type one, empty = back
  to the estimate) → median real time of past jobs of the same kind on that machine (PM: same
  frequency) → median for the job type → starting figure (PM 1 h, CM 2 h, BD 2 h, IMP 4 h).
- Plan calendar: a 👷 need/available line on each working day from today on, red with −hours when short.
- Dashboard: "Manpower — next 14 days" — available vs needed per day, short days counted, overdue noted.
- A technician's day = their weekly hours (Admin → Users, 45 if not set) ÷ the plant's working days.
- Server: new server/manpower.py (/api/manpower/board, /off, /est, /range); new tables mp_off, mp_est
  (created automatically). app.py registers it.
- Files: static/index.html, server/manpower.py (new), server/app.py.

## CMMS b584 — 2026-11-20 (phone: hide PM jobs for managers outside Engineering)
- Phone view for planner / manager (All jobs, To accept, Stages): new "PM" chip beside the title —
  "🚫 PM 20 · hidden" or "👁 PM 20". One tap shows or hides every PM job; the counts and filters
  above the list follow it. The choice is remembered on that phone, per user.
- Default: PM jobs HIDDEN for a manager whose department is not ENG (production, warehouse, QA …);
  shown for the planner, the engineering manager and admin.
- index.html only.

## CMMS b583 — 2026-11-20 (System settings › Database — read-only viewer, admin)
- New admin page System settings › Database, laid out like SQL Server Management Studio:
  · left: cmms.db size / WAL / SQLite version, every table and view with its row count, find box
  · Data: the table's rows (newest first), search across every column, click a header to sort,
    50–500 rows a page, ⬇ CSV of the whole table (opens in Excel)
  · Columns: name, type, primary key, NOT NULL, default · Indexes & SQL: indexes + CREATE statement
  · Query: run one SELECT / WITH / PRAGMA / EXPLAIN (Ctrl+Enter), up to 1,000 rows, examples
- READ-ONLY: the server opens cmms.db in read-only mode with query_only, refuses anything but a
  single read statement, and stops a query after 15 s (on a worker thread, so the app stays fast).
- Passwords / hashes / tokens / keys show as •••••. Every query and export is written to the log.
- Files: static/index.html, server/dbview.py (new), server/app.py.

## CMMS b582 — 2026-11-20 (job page: who set the due date)
- Due date box on the job page now reads "set by the planner · <name>".
- Every change of a due date (creating a job, the assign dialog / board, the job page's Planner action,
  any PATCH) writes a line into the job's timeline: "📅 กำหนดเสร็จ / due date: old → new (by name)".
  The job page shows the name from the latest such line.
- Jobs whose due date was set before this build: the planner (or admin) who last assigned the job is
  shown; if none, no name.
- Files: static/index.html, server/jobs.py.

## CMMS b581 — 2026-11-20 (job page: issue + report side by side · root cause on Complete)
- Job page: "Reported issue" and "Technician report" are one compact card, side by side (stacks on a
  phone). Left: the issue in bold, then Symptom, Machine (or 🏷 Not listed + what was typed), Reported by.
  Right: Problem and Root cause (shown only when filled in), Solution / report, Fault, Action. Empty
  values are a grey dash; one line says when the technician has not written anything yet.
- Technician's Complete dialog (CM and BD jobs): new "Root cause" box. Suggestions to tap: causes
  already written for this machine, then for the same reported symptom (with how often), then a short
  starter list for the trade (mechanical / electrical / instrument / general). Tapping fills the box;
  the technician can edit or type their own. Optional.
- Server: Complete no longer wipes problem / root cause / fault fields it was not sent (it wrote '' into
  all of them before, so Root cause was always empty). New GET /api/jobs/{id}/cause-suggest.
- Files: static/index.html, server/jobs.py.

## CMMS b580 — 2026-11-20 (hover card: what the colours and tags on a job mean)
- Rest the mouse on a job (All jobs table, History table, job cards, planner cards, Assign-work board)
  and a small card appears with the job number as its title, explaining only what is shown on that job:
  · blinking red ↔ yellow = past due (N days late) · blinking yellow = due today · steady amber = planned
    day passed, no due date · grey = acknowledged today
  · the ✓ next to the due date (acknowledge — stops the blink for everyone, today only) / "✓ seen" (undo)
  · ↻N in Planned (moved N times, first planned date) · green ✓ in Completed (accepted, when)
  · 🏷 Not listed (machine not in the asset register)
  · board tags: → date (planned for a later day, not late), ↤ date (left over, still open), purple
    no-date tag, DUE · freq (PM due by its cycle, dashed card), 🔒 started
- Nothing to explain = no card. Mouse only (phones have no hover); hides on click, drag, scroll or keys.
- index.html only.

## FG Stock b579 — 2026-11-19 (lot dashboard: month calendar · filter menu · one search row)
- Month is now one button ("📅 Oct 2026 · 21 lots") that opens a month-only calendar: ‹ year ›, 12 months
  in a 3×4 grid with the lot count under each; months with no lots are greyed out.
- Month, search bar, lot-day drop-down (YYMMDD) and refresh sit on one row.
- The search bar has a "Filter" button (like the CMMS): pick a column (Product, Packing M/C, Line, PKG,
  Pack check, Accepted by FG), tick one or more values (with counts). Each filter shows as a chip under
  the bar — click to change, ✕ to remove, "Clear all". Search words apply on top of the filters.
- fg.html only.

## FG Stock b578 — 2026-11-19 (lot month table · lot confirm before save · packing dashboard print/image)
- Lot dashboard opens on a month table of every lot (Excel-style column sort/filter): Year + Jan–Dec
  month picker (lot count per month), Production-day drop-down of unique dates (YYMMDD, running
  number dropped), centre search where every typed word must match (lot, product, FG code, machine,
  line, PKG), totals tiles. Clicking a lot opens its dashboard, which has a "‹ All lots" button back.
  New server endpoint GET /api/fg/lot-dash/month?ym=YYYY-MM.
- Save slip now asks "Confirm the lot number" (lot, product, MFG → EXP, next slip #) on every save;
  only after Yes does it ask how many slips to make.
- Packing dashboard: "PDF / Print" (whole page on one A4 landscape, no side menu/buttons) and
  "Image" (PNG download of the full page) using the selected date/shift/machine.

## FG Stock ui b577 — 2026-11-19 (side menu stays put · one icon per page)
- PC side menu no longer moves when the page is scrolled: it stays under the top bar and, when it is
  longer than the screen, scrolls on its own (scrolling the menu does not scroll the page either).
- Every side-menu page has its own icon (dashboard, clock, chart, layers, report, route, QR, list,
  clipboard, scan, inbox/outbox, receive/release history, warehouse, ledger, calendar, sheet, folder,
  database, unlock, printer, gear, tag, building, people …) instead of the same few repeated.
  The phone's bottom bar uses the same icons.

## BFL Smart Factory b576 — 2026-11-19 (new app icon)
- App icon: the orange tile with the Bluefalo mark now reads SMART / FACTORY instead of CMMS (home-screen,
  installed app, browser tab). All sizes rebuilt from the same design: Logo180/192/256/512/1024, the two
  maskable icons (content inside the safe area), apple-touch-icon, icon-192/512 and favicon.ico (mark only —
  text is unreadable that small). The stray sparkle in the old artwork's corner is gone.
- Icon links and manifest carry ?v=576 so browsers fetch the new icons; FG Stock pages now name the icon too.
  Manifest description: "BFL Smart Factory — Bluefalo Group maintenance (CMMS), FG stock and production".
- The old icons are kept in "Claude outputs\old-cmms-icons" (copy them back into static\ to undo).

## FG Stock b575 — 2026-11-19 (loader: customer asked once per load · Customers page with details)
- FG issuer (Pallet Loader): right after a pallet is scanned, a popup asks the customer. First pallet: a list to
  tap (type to filter); not listed → type the name → "Add new customer" (saved to the Customer list at once,
  code made like the others: AS2, CU0 …; a name already in the list is reused, never doubled). Next pallets:
  "Same customer: …" in one tap (keeps the release type too) or "Different customer". The load-details screen
  shows the customer with a Change button instead of the typing box. The phone keeps the last customer 16 h.
- Checker PC / admin › Customers: search, Add customer, Edit with contact, phone, address / delivery place and
  note, switch off / on (off = not shown to the loader). Customers the loader added are marked "from loader"
  with who / when; saving one on the checker PC confirms it. "Add" refuses a code already used.
- Server: fg_customers gets contact, phone, address, note, src, created_by/at, updated_by/at; new
  POST /api/fg/customers/quick (issuer or checker); every add / edit goes into the FG log.

## ui b574 — 2026-11-19 (operator report: Repair or Improvement)
- New report (operator): pressing Save first asks "What kind of job is this?" —
  🔧 Repair (CM): the usual checks and "Can this machine still run?" → CM or BD, as before.
  💡 Improvement (IMP): saved as an IMP job (IMP-YYMM-###), no symptom and no stopped question;
  it needs a title or description saying what to improve. It goes to the planner's queue like any report.
- Editing a saved report keeps its type and does not ask again.

## CMMS b573 — 2026-11-17 (System settings › Backup)
- New admin page ตั้งค่าระบบ › สำรองข้อมูล / System settings › Backup. "Back up now" makes ONE zip in data\backups
  on the server: cmms.db (+ fg_access_archive.db) copied with SQLite's online backup — safe while people keep
  working — plus uploads/, Report/, pm_plan.json, vapid_private.pem and a RESTORE.txt with the steps back.
- Automatic backup every night at a chosen hour (off until switched on), keep the newest N (default 14),
  optional second folder (USB / NAS / share as the server PC sees it) that gets a copy of each backup.
- Download or delete any backup from the list. Admin only; file names are checked (no path tricks).
  Refuses when the disk has less than 2x the database free. PostgreSQL set-ups are told to use pg_dump.
- New server/backup.py (GET/POST /api/admin/backup, /settings, /file/{name}); CMMS_AUTO_BACKUP=0 turns the
  nightly loop off.

## FG Stock b572 — 2026-11-15 (Access pallets no longer count for new slip numbers)
- New pallet slips are numbered from the app's own slips only. Slips made from the old Access history
  (src='access') are no longer counted, so they don't push a new lot to #2.
- A lot that so far has only Access pallets starts a new run when the first app slip is made: the app's slips
  are #1, #2 … with "RUN 2" on the slip (the run is part of the pallet key and QR, so they never clash with
  the Access pallets). Same mechanism as packing a lot again (b524).
- If the next number's pallet key is already held by an Access slip in the same run, that number is skipped.
- Existing slips are not renumbered or changed. Applies to Save slip, the 'Next slip #' preview and slip edit.

## FG Stock b572 — 2026-11-16 (SEMI product name blank on the slip)
- A code in FG › Products with an EMPTY name (e.g. SEMI 98-CT30CVBS-NA) gave slips with no ชื่อสินค้า / Formula
  name — the Master Data fallback (b567) only ran when the code was missing from Products. Now the name is taken
  from Master Data whenever the Products name is blank — on the preview and on save.
- Slips already saved with an empty name (and the receive / issue rows made from them) are filled at start-up
  from Products, else Master Data, by product code — and again whenever a product is saved in FG › Products.
  Only empty names are touched. Reprint the slip if the paper one went out blank.

## FG Stock b571 — 2026-11-16 (product name on the slip preview)
- Pallet slips (QR): the A6 preview showed an empty ชื่อสินค้า / Formula name for a product that is only in
  Master Data (not in FG › Products), e.g. FG010000684. The preview now takes the name from Products, then
  Master Data, then the ชื่อสูตร box — the same order the server already used on save, so saved / printed slips
  were never affected (no saved slip has an empty name).

## FG Stock b570 — 2026-11-13 (FG Viewer: read-only FG access, pages chosen per person)
- CMMS › Manage › Users › Extra functions: new tick ดูข้อมูล FG อย่างเดียว / FG Viewer (read only). When ticked, a
  list of FG pages appears under it — tick the pages this person may open (Dashboard, Shift summary, Packing
  dashboard, Lot dashboard, FG Issuer report, Pallet trace, Stock balance, Stock card, Receive / Release history,
  Daily report, Report files). Change the ticks any time; the person sees the change on their next page load.
- The viewer's menu shows only the ticked pages. The server checks the same list: stock, stock card, history,
  trace, issuer report, daily report and the dashboard open for a viewer only when that page is ticked, and every
  save / scan / confirm / print-slip / master-data call stays closed (viewer rights = view only).
- New column users.fg_pages (added at start-up). Unticking the Viewer clears its pages. Admins don't get a Viewer tile.

## FG Stock b570 — 2026-11-13 (Lot dashboard: all lots in the lot box)
- Clicking the เลขล็อต / lot no. box opens a drop-down of EVERY lot packed till date (newest first) — lot no.,
  product, FG code, last slip time, pallets and bags. Typing filters it at once (lot no., FG code or product
  name; several words must all match). ↑ ↓ Enter Esc work; the lot on screen is marked. The recent-lot chips stay.
- New GET /api/fg/lot-dash/lots (slips only, cancelled left out); the old 14-result type-ahead is no longer used here.

## FG Stock ui b571 — 2026-11-13 (drop-down lists can be scrolled)
- Every type-ahead drop-down (product name, FG code, lot …): scrolling the list with the mouse wheel or
  its scrollbar no longer closes it. Before, any scroll closed the list, so items below the first 4–5
  (e.g. a newly added Master Data product at the end) could not be reached.
- Product-name search matches every typed word in any order: "tuna fish 20kg" finds
  "Cat26% Tuna Rich Cat Food Fish Mix (20KG)".

## FG Stock ui b570 — 2026-11-13 (new Master Data rows show on the slip form without a reload)
- Pallet slip form: the product-name and FG-code drop-downs re-read Master Data and the FG product list while
  the packer types (at most every 20 s). Before, both lists were read once when the page opened, so a row the
  Production manager added later did not show on a packing PC until the page was reloaded.
- Master Data rows count as usable unless their status is Disable / Inactive (was: exactly "Active").
- Typing an FG code also finds codes that are only in Master Data.
- Rows with no FG code in Master Data still can't be picked — the slip needs an FG code.

## FG Stock b569 — 2026-11-12 (PKG code on older slips)
- Slips made before b567 get their PKG code from Master Data (by FG code, Active rows first, codes joined
  with ", "). Runs at start-up and only fills slips whose PKG code is EMPTY — a code already on a slip is never
  changed; a product added to Master Data later is picked up at the next start. On the live export: 2,409 of
  2,497 slips filled; 4 products have no PKG code in Master Data.
- Packing reports and the Lot dashboard show these codes for older lots too (numbers typed in a report still win).

## FG Stock b568 — 2026-11-12 (Lot dashboard)
- New page แดชบอร์ดล็อต / Lot dashboard on the packing and packing-check PCs (built from the approved preview).
  Type a lot (drop-down of lots that have slips) or click a recent lot. Tiles: products, pallets, bags packed,
  total kg, passed pack check (+ waiting), accepted by FG. Lot info: product(s), first – last slip, machines /
  lines, PKG code. Bags packed by each machine (bars with bags · pallets · %), machine detail (pallets, bags,
  kg, first–last, lines, staff), bags per product × machine (when a lot has several products), and every slip
  of the lot (filterable). Cancelled slips are left out.
- New GET /api/fg/lot-dash?lot=; /api/fg/suggest?kind=packlot.

## FG Stock b567 — 2026-11-12 (PKG code from Master Data · product name style)
- Pallet slip form (packing PC): typing a product NAME now searches Master Data (CMMS › Production ›
  Master Data, the Excel list) first, then the FG product list. Picking one fills the FG code AND the new
  field "Packaging code(s) (PKG)" from the Master Data PKG code column (codes separated by ","). Typing an FG
  code fills the PKG codes too. The field can be changed by hand.
- The PKG codes are saved on every slip when it is saved / printed (fg_packing.pkg_code). The shift packing
  report ("enter the packaging numbers?" boxes, preview, print and the auto-filed Excel) uses them for the
  lot when nothing was typed for that report; numbers typed there still win.
- An FG code that is only in Master Data (not in FG › Products) can now be used on a slip (name from Master Data).
- Product names typed ALL IN CAPITALS are shown like the others ("CAT30% ALLEY OCEAN FLAVOUR (8 KG)" →
  "Cat30% Alley Ocean Flavour (8 kg)"): FG products and the app's own slips / receive / issue rows are fixed
  once at start-up and new names are stored that way. Codes (FT15, PTA, SB …) and pack sizes (1kg*20) are kept.
  Access history and Master Data are not changed.
- Preview only (not built yet): previews/lot-dashboard-preview.html — Lot dashboard.

## FG Stock b566 — 2026-11-12 (traceability: old QR → new QR, pallet trace)
- Every issue saved on the phone keeps the QR code of the slip scanned (fg_release.slip_code, the "old" code).
  Release history and FG Issuer report show "QR scanned (old)" and "New QR" (with pallet no.), also in CSV,
  so a pallet split by a few-bags issue can be traced back from either code.
- FG Issuer report: "Trace by QR code (old or new)" — all dates: the chain of slips (first → in use,
  cancelled ones marked) and every issue of that pallet.
- New page ติดตามพาเลท (Traceability) / Pallet trace (Warehouse menu): scan or type any QR code (old or new)
  or a lot number. Pallet: product / lot / MFG / EXP, state (in stock with bags left and location · fully
  issued · waiting receive · at packing), slips first → in use (old slips "not valid", warning when an old
  code is scanned, 🖨 A4 for new slips), packing + packing check, FG receive (receiver, checker, location),
  every issue with old → new QR and photo, and a time line of every step. Lot: every pallet of the lot with
  the slip in use, state, bags left, location, received time, and Trace per pallet.
- "Trace" buttons on Stock balance (by lot), Release history and FG Issuer report rows.
- New GET /api/fg/trace?code= | lot=; /api/fg/issue-report?code=.

## FG Stock b565 — 2026-11-12 (Warehouse menu: FG Issuer report)
- Warehouse (checker PC) menu: "Packing dashboard" and "Shift packing reports" removed — they stay on the
  packing and packing-check PCs only.
- New page รายงาน FG Issuer (จ่ายออก) / FG Issuer report (checker PC): every issue saved on the issuer phones,
  From / To + Today · 7 days · 30 days. Tiles: issued (lines, bags, kg) · whole pallet · few bags (+ new
  slips) · new slips not printed · waiting checker / sent back. Table with column filters: date / time,
  issuer, pallet, product, lot, whole / few (bags of pallet), qty, kg, customer / type, plate, checker status,
  photo, new slip (QR) with "🖨 A4" (print count) and log. Tick rows → "Print selected new slips (A4)". CSV.
- New GET /api/fg/issue-report?d1=&d2=. fg_release gets pallet_no (the slip actually scanned, e.g. "37-1").
- Also in this build (outside the app): run.py refuses a second copy before it opens a tunnel; start_tunnel.py
  never takes api.trycloudflare.com as the tunnel address.

## FG Stock b564 — 2026-11-12 (location bulk edit · receiver checklist · part-pallet issue with new slip)
- Checker queue › Receive: "📍 Set location (N)" in the footer. Enabled once the list is filtered (column
  filter or date / time); the location typed is saved on the filtered rows only (rows still waiting).
  Admin, FG checker role, or a warehouse manager (department WRH / FGS, role manager). Each change is
  logged (location_set). New POST /api/fg/receive-location; /me returns can_loc.
- FG receiver checklist: "Total weight" and "Packed by" (machine / line / staff) removed.
- FG issuer (phone): pallet details → Issue / Cancel at the bottom ("Not the right pallet?" kept) → popup
  Whole pallet / Only a few bags (bags + photo, as before) → customer, type, plate → save.
- Few bags: the bags left get a NEW pallet slip (src='split', pallet no. "37-1", "37-2" …, new QR), linked
  to the slip it came from (parent_id), the first slip (root_id) and the release (split_rel). Stock stays on
  the first slip's receive row, so stock / stock card / lot balance are unchanged by the split. The old slip
  can no longer be scanned for issue ("scan the new slip #37-1"). If the checker sends the release back,
  the new slip is cancelled and the old slip works again (blocked if the new slip was split again).
- Checker queue › Issue: part rows show "New slip #37-1 · bags" + "🖨 A4" — prints the slip on the top half
  of an A4 sheet (marked "SPLIT FROM #37"); print count kept. New GET /api/fg/split-slips, POST /api/fg/split-printed.
- Split slips are not counted as packing slips (Pallet slips page, Packing dashboard, shift report).
- New fg_packing columns: parent_id, root_id, split_rel, split_printed_at, split_print_count (added at start-up).

## FG Stock ui b563 — 2026-11-11 (Pallet slips: status boxes follow the whole flow)
- Pallet slips (QR) boxes: Pending pack check (รอ Checker แพค — incl. slips sent back by the pack
  checker) · Waiting FG check (รอ FG ตรวจ — passed the pack checker, FG not yet scanned) · Accepted by FG
  (FG รับแล้ว — moved to FG) · Rejected by FG (FG ไม่รับ) · Total bags. The 4 status boxes now add up to
  the total ("/ 186"); before, slips already received by FG were in no box, so "Accepted" (pack checker)
  looked like the only pallets sent to FG.
- Status chips match the boxes; "FG rejected — to fix (all dates)" chip kept.

## FG Stock ui b562 — 2026-11-11 (Packing dashboard)
- New page แดชบอร์ดการบรรจุ / Packing dashboard on the packing PC, packing-check PC and Warehouse
  (checker) menus: production date (‹ › to change day), shift chips (all day / morning / afternoon / night),
  packing machine filter; 6 tiles (lots, pallets confirmed, bags, total kg, waiting for the packing
  checker, rejected by FG + checker blocks); the day's 3 shift cards (click = its lots); kg per shift for
  the last 5 days; lots table (FG code, product, kg/bag, pallets, bags, kg, share, machine, first–last scan).
- Same rule as the shift packing report: production day 08:00 → 08:00, a pallet counts in the shift its
  pc_at (packing-checker pass) falls in, cancelled slips excluded; old Access rows (src='access') left out.
  Refreshes every minute while today is shown.
- New GET /api/fg/pack-dash?d=&mc= (needs "view").

## ui b561 — 2026-11-11 (Master Data: pages + Production manager on the packing PC)
- Master Data (CMMS and packing PC): rows per page 100 / 200 / 300 / 400 / 500 / 600 (kept on that
  PC, default 100) and page numbers under the table ("201–300 of 1162"). Search, filter, tab or
  sort goes back to page 1. Replaces b559's "draw every row".
- Packing PC Master Data: a Production manager (department PRD, role manager) or admin gets
  Import Excel, Add product and the edit form (with history) — the same /api/master calls and
  the same rule as the CMMS page, so both screens change the one list. Others read only.
  GET /api/fg/prod-master now also returns can_edit.

## FG Stock ui b560 — 2026-11-11
- Pallet slips: From / To dates moved under the page title (left), with Today · 7 days · 30 days ·
  All dates beside them (40 px / 14 px like other filter rows). "Pallet slip management" caption
  removed; Shift report (Excel) stays top-right. Default is still Today.
- Form F-WI04-WHD01-04: product name (เบอร์อาหาร) wraps onto two lines (9 pt) instead of being cut.
  Page number moved to the bottom-right of every sheet; "continued" text removed.

## ui b559 — 2026-11-11 (Master Data: one list, one screen)
- FG Stock (packing PC) › Master Data now reads the SAME list as CMMS › Production › Master Data
  (table product_master). b557's separate copy (fg_prod_master, its own Excel upload and the
  auto-load from "Production Data") is removed — the Production team keeps one list in the CMMS.
  The old fg_prod_master table is left in the database unused (nothing deleted).
- The packing-PC page is the CMMS screen: Active / Disable / All tabs, search, column filters,
  sort, export. Read-only there (add / edit / import stay in the CMMS).
- CMMS Master Data: every row is drawn — it stopped at 600 ("showing 600"), so 1,162 Active
  looked like ~600 by the No. column. Header tabs and buttons now the same height (36 px).
- GET /api/fg/prod-master returns product_master rows; POST /api/fg/prod-master/upload removed.

## FG Stock ui b558 — 2026-11-11 (filter rows: one control size)
- Every control in a filter row is now 40 px high with 14 px text: inputs, selects, buttons,
  tabs and filter chips (44 px on a phone). New class .chips for filter-button groups.
- Fixed where they did not match: Master production data (line chips were 30 px), Shift summary
  (tabs 42 px), Report files (type / made-by chips 30 px, captions now the same as other field
  labels), Pallet slips (date boxes 34 px, register chips 30 px / 12.5 px text, search 38 px,
  shift-report button 34 px). Inputs text 14.5 -> 14 px to match the buttons.
- Small buttons inside table rows (View, Edit, A6, Excel) stay small on purpose.

## FG Stock ui b557 — 2026-11-11 (master production data on the packing PC)
- New page "Master production data" (ข้อมูลหลักการผลิต) in the Packing menu, after Report files:
  the R&D / Odoo "LIST OF MASTER FORMULA" (F-SP-RDP01-06) — FG code, product, packing line,
  pack size, PKG codes, colours, group, kibble mix, customer, order detail, registration no.
  Search box, Active / Disable filter, packing-line chips, column filters, Excel (CSV).
- Read-only. First open in a plant loads the newest "...Master...<plant>...xlsx" from the
  "Production Data" folder (PC -> "Odoo-Product Master List BFLPC (29-09-2026) 00.xlsx",
  1,234 products). An FG admin / master user can load a newer workbook from the page.
- New tables fg_prod_master + fg_prod_master_info; GET /api/fg/prod-master, POST /api/fg/prod-master/upload.

## FG Stock ui b556 — 2026-11-11 (warehouse corrections, round 2)
- Checker queue › new "Form PDF" button: the F-WI04-WHD01-04 form as a real PDF file, drawn by
  the server PC's Edge from the same page as Print (POST /api/fg/html-pdf — scripts, frames and
  outside links are stripped; only the app's own PNG logos are put in). Old "PDF" renamed
  "PDF per pallet".
- The printed form fills the A4 sheet: 5 products × 3 lines, every row 8.6 mm, empty blocks drawn.
- Print form now prints from a hidden frame — no extra Chrome window.
- Factory logo (Petcare for PC) at the top-left of the form, every Print A4 report (history,
  stock, daily), the stock card and every table PDF (server, reportlab).
- Time boxes (checker queue, receive / release history) are 24-hour HH:MM text boxes; the
  browser's own time box showed AM/PM on an English Windows. Typing 830 → 08:30.

## FG Stock ui b555 — 2026-11-11 (warehouse corrections)
- Checker queue › Print form (F-WI04-WHD01-04) is now summarised per product + lot, like the
  paper form: pallets first ↓ last, FG code, MFG / EXP, and the bag count as
  full pallet × count + part pallet (e.g. 30×18+9 = 549 กส.). 5 products per sheet.
- Checker queue: new "summary by product" table under the pallet list (receive and issue tabs).
- Shift packing reports › "Make now (current shift)" now files the current shift's report
  straight away (data up to now) instead of opening the pick-a-shift dialog. The end-of-shift
  run still replaces it. Warehouse checker may now use it (server: remake allows "check").
- New page "Shift summary" (สรุปกะ) for the warehouse checker: pick production day + shift
  (defaults to the current one) — packing passed, received, released, waiting checker,
  packed-not-received, by product / lot, and received kg per hour.
- PDF and Excel (CSV) of the queue are unchanged (still one line per pallet).

## v3.0.2 — 2026-08-27 (the planner, on a phone)
Built from the Planner-on-a-Phone design. Desktop planner untouched — every screen
below only renders under 900px, and a wide tablet still gets the two-pane version.
- Jobs: today's three counters (Not assigned · In progress · To accept) double as
  filters, an "Assign today · N waiting" button, search, filter chips and day-grouped
  cards showing machine, job no, symptom, who and how long it has been sitting.
- Assign: the two-pane drag board becomes a full-screen list — jobs needing a crew,
  each with "Give to a crew", then a card per crew with its members, its phone and its
  work. A bottom sheet picks the crew; the drag is gone.
- The sheet's hint says only what the board can prove: who already has that machine
  today, or who is carrying the least. It does not guess at the trade.
- Stages: the whole plant by where each job has got to — Reported / Assigned / In
  progress / On hold / To accept / Sent back — with counts and ages.
- Saving an assignment now returns to the screen you were on, not always the calendar.
- Plan calendar already reflows to 7 columns on a phone and was left as it is.

## v3.0.1 — 2026-08-27 (live updates: the screens keep up on their own)
Reported job PRD-2608-006 reached the technician's screen 32 seconds after it was
created, while the push notification was instant. Traced in data/logs/cmms.log.
- Server-sent events REMOVED (/api/live). The tunnel in front of the app buffers the
  stream: the server wrote a ping every 8s and the phone heard nothing, reopening the
  connection every 25s. The hang-up never came back either, so dead streams stayed
  open — and one open stream was enough to hold a restart on "waiting for connections
  to close" with the site down.
- Replaced by a held-open ordinary request: GET /api/pulse?wait=25&v=<token>. The
  answer is simply withheld until the token moves. Update lands in about a second;
  an idle screen sends one request per 25s and nothing else.
- run.py: timeout_graceful_shutdown=5 — a restart can never hang again.
- Web Push now goes out with Urgency: high and ttl=300. At normal urgency Apple and
  Google batch the delivery to save battery, which is why alerts arrived late; TTL 0
  also meant a push was dropped if the phone was briefly offline.
- Tab lamps read their own tab's list, not whatever list is on screen (Reports kept
  its lamp on Approved and lost it on Pending). Own actions no longer light a lamp.
- Front-end build stamp (ui bNNN) shown beside the version, and the service worker
  now refreshes itself — a stale phone can be told apart from a real bug.
- Every screen listening is logged with how long it waited and what it carried.
- Sessions now live in a `sessions` table instead of a dictionary in the server's
  memory, so a restart no longer signs out every phone on the floor. Only the token,
  the person and the plant they chose are stored; name, role and permissions are read
  fresh from `users` on the first request after a restart. Logout and a disabled
  account delete the row; expired rows are swept at boot.
- A 401 after a restart no longer files a browser error report from every phone.

## v3.0.0 — 2026-08-05 (MAJOR: production database schema — SCHEMA ONLY)
Approved table design from the role-based workflow document + external review.
App logic unchanged — screens/modules will wire to these tables one by one.
- 13 NEW tables (26 total): checklist_templates, checklist_items,
  job_checklist (pass/fail/na + measured value + verify), escalations,
  job_attachments (many photos/videos per job, storage keys, checksums),
  job_status_history (real audit trail), job_assignments (assignment history),
  pm_plans (multiple PM cycles per machine, calendar or meter based),
  meter_readings, machine_downtime (true downtime windows),
  production_calendar (honest planned time for OEE), machine_part_bom,
  evidence_rules (photo requirements per job type)
- jobs: lifecycle timestamps split — released/started/service_completed/
  downtime_restored/user_confirmed(+wait reason)/prod_release/closed(+by),
  plus approval_required, estimated/actual_cost, safety_risk, failure_mode
- machines: mgroup (machine group → which checklists apply)
- requisitions: full purchase loop fields · shiftlogs: kpi_class-specific fields
- Auto-migration in create_schema(): adds missing columns on any engine,
  append-only, idempotent, old data untouched (verified on simulated v2 DB)
- /api/health reports table count; smoke 54 checks

## v2.3.1 — 2026-08-05 (login: factory logo tiles)
- Factory selection is now 3 tappable logo tiles: BFL / BFLFP / BFLPC
  (each factory's own logo, selected tile highlighted in blue)
- Removed the big heading logo from the login page (per design feedback)
- No database or API change — same factory_id sent to the server

## v2.3.0 — 2026-08-05 (full bilingual Thai / English)
- Every screen now renders fully in Thai OR English — login, operator,
  technician, planner, detail, chat, dashboard, machines, admin, dialogs
- Language picker on the login screen (ไทย / English pills); also in อื่นๆ/More
- Choice remembered on the device (localStorage) — survives restarts
- Job statuses translated in Thai mode (Reported→แจ้งแล้ว, Done→เสร็จสิ้น …)
- Help guides written natively in both languages (not machine-mixed)
- Bottom navigation labels, empty-states, alerts, placeholders all switch
- Shift values stored canonically (เช้า/บ่าย/ดึก) regardless of display language
  — KPI queries unaffected
- Default language: Thai

## v2.2.0 — 2026-08-05 (new UI shell: login + navigation)
- New login screen (user's design): navy full-screen, Bluefalo logo,
  Welcome Back, rounded CMMS Login card, password eye toggle
- Factory selector on login (BFL / Wet Food / Petcare): operators/techs/
  planners must pick their own factory; admin & manager may enter any.
  Active factory stored in session, shown in header + /api/me
- Remember me: checked = 30-day session + username prefilled next time;
  unchecked = 1-day session (username only — password never stored)
- Whole app rebranded to Bluefalo blue/green; real logo in the header
- Mobile bottom navigation per role (LINE/app style tabs)
- Operator split into 3 tabs: 📢 แจ้งซ่อม / 📋 ของฉัน / 📊 ผลผลิต
- New "อื่นๆ (More)" screen: profile, help, TH/EN, logout, version
- Old demo role-card quick login removed (production login behaviour)
- Smoke suite grown to 53 checks (5 new factory-selector checks)

## v2.1.0 — 2026-08-04 (security: login protection)
- Captcha after 2 failed passwords — generated locally with Pillow
  (no Google, works on LAN with no internet, single-use, 5-min expiry)
- IP-level tracking: rotating usernames from one IP still hits captcha (4 fails)
- Temporary lockout: 10 fails/user or 20/IP → 15-minute block (HTTP 429)
- 0.4 s delay on every failed attempt (slows automated guessing)
- Real client IP read via CF-Connecting-IP / X-Forwarded-For (tunnel-correct)
- Successful login clears counters (shared factory NAT stays usable)
- Login screen shows the captcha box automatically when demanded
- Smoke suite grown to 48 checks (6 new brute-force checks)

## v2.0.0 — 2026-08-04 (MAJOR: database foundation)
- SQLAlchemy engine layer (`server/database.py`): SQLite for dev/pilot,
  PostgreSQL for production via one setting (`DATABASE_URL`) — no code changes
- Full schema defined in one place, with server-side defaults
- New tables (approved architecture): factories (BFL/FP/PC), spare_parts,
  part_moves, requisitions
- New job fields: production_impact (delta #2), accepted_at (delta #10)
- New machine fields: kpi_class OEE/BATCH/AVAIL + kpi_approved (delta #1),
  factory_id, brand_model, serial_no, year_install, last_pm_date
- Removed all SQLite-only SQL (julianday, date(), ON CONFLICT, INSERT OR
  IGNORE, lastrowid) — portable across both engines
- FIXED delta #5: PM compliance denominator now includes overdue open PMs
- Smoke suite: 42/42 green on the new layer
- Note: PostgreSQL runtime verification pending on a machine with PG installed
  (sandbox has no PG server); Alembic migrations planned at PG cutover

## v1.0.0 — 2026-08-03
First complete version. Modules:
- Work orders: PRD numbering, full status machine, approval/rework/re-issue
- PM auto-generation by machine cycle + compliance tracking
- Time segments engine (one open per tech, pause reasons)
- Photos + signatures + repair-form PDF (F-SP-ENG02-03) + daily report PDF
- Chatter: channels, threads, job discussion, notes, activities, @mentions
- Web push notifications (VAPID, self-issued)
- Shift log + KPI engine: OEE / MTBF / MTTR / FTFR / planned-ratio / backlog
- Fault codes (ISO 14224-lite) + top-failure analytics
- Admin: machines + users CRUD, hashed passwords (PBKDF2)
- PWA install, TH/EN toggle, /api/health, smoke test harness (42 checks)

Fixed during v1.0.0 hardening:
- 404 instead of crash on missing job (found by smoke test design)
- rework_count returned stale in PATCH response (caught by smoke test)

## b356 — 2026-09-25
- Assigned jobs → new **Day timeline** tab (🕒 ไทม์ไลน์รายวัน). One shift day (08:00 → 08:00, Morning 08–20 / Night 20–08) per technician: planned jobs, jobs finished, work time logged, first start / last finish, a 24-hour bar of the time segments worked (coloured by job type), stopped/waiting gaps, finish ticks, and a per-hour chart of when jobs were finished. Click a technician for the job-by-job list.
- New API `GET /api/teams/timeline?d=YYYY-MM-DD` (planner / manager / admin). Time counts for the job's lead and every helper, same rule as the Now tab. A timer still running is shown but not added to work time.

## b357 — 2026-09-25
- Assignment board (Plan calendar day popup): a technician login with nobody attached (BFLFP tech2 = Kanya) is now a technician in its own right — pickable as lead/member, shown by name instead of "#4", and saved like any crew member.
- Work booked to a login that exactly ONE person uses (Choke → tech1, Mark → tech3) now sits in that person's crew instead of a "PHONE ACCT" column that came back every time it was deleted. Crews saved with the handset in them show the person. Same rule in the Day timeline.

## b358 — 2026-09-25
- Lists (Assigned jobs: Now / Week / List): a login used by exactly one person is shown under that person — one row per technician instead of "Choke" + "choke · PHONE ACCT". Display only; no job is rewritten.
- Assignment board: lends ("+ Choke" on a job of another crew) are now RECORDED when saved (new table plan_lends; plan_days.lends marks days saved this way). A helper left over from an earlier crew is no longer shown as lent nor written back on the next save. Days saved before b358 are read exactly as before, so plans already issued do not change.
- Crew save no longer writes the crew's phone over a technician's OWN login (same-name person/account pair, e.g. mark → tech3), even on BFLFP where not every technician has one.

## b359 — 2026-09-25
- Daily plan sheet: work booked to a login that exactly one person uses (BFLFP tech1 = Choke, tech2 = kanya, tech3 = mark) now prints under that person's crew instead of "— ไม่มีทีม". Old crews saved with the login in them are read the same way. Only sheets issued from now on change; sheets already issued are untouched files.

## b360 — 2026-09-25
- Day timeline accuracy: a time segment belongs to the technician who pressed Start when that person is not on the job's current crew (job re-planned or taken over later). Audit 19–25 Sept, all 3 plants: 80 segments / 352 of 5,460 logged minutes (6.4%) had been credited to the wrong name.
- "Work time logged" tile counts each minute once, not once per crew member.
- Verified against an independent recount from the raw time logs: minutes, finished jobs and planned counts match 100% for every technician on every day checked.

## b361 — 2026-09-25
- Assigned jobs → List (sheet, phone cards and Excel export) and Day timeline job list: a technician's jobs are ordered BD, then CM, then PM (then IMP / project), latest first inside each type (finished, else started, else planned day). Clicking a column title still sorts by that column. All three plants.

## b362 — 2026-09-25
- Day timeline → technician's job list: each job now shows the **issue reported** (reporter's description / problem; for PM the first line — frequency and machine type) and the **technician's solution** (root cause → solution as written at finish; for PM the checklist summary OK/NG + note). "Not written yet" when empty.

## b363 — 2026-09-25
- Job photos, all plants — who may REMOVE or REPLACE (enforced on the server, buttons shown only when allowed):
  - BEFORE photos: only the reporter, and only until work starts. Technicians never. After start: admin only.
  - AFTER photos: only a technician on the job (lead/helper) while working (InProgress / Paused / Hold / Rework). Once completed, awaiting acceptance or accepted: read-only; admin only.
  - Admin: always.
- Delete and Change ask for confirmation first ("cannot be undone"). Adding a photo to an empty slot is unchanged.

## b364 — 2026-09-25
- Jobs → All jobs (tree, table and Excel export), all plants: newest day first; inside each day BD, then CM, then PM (then improvement / project); newest job first inside each type. The day is the job's planned day, or the day it was reported when it has none (unchanged rule).

## b365 — 2026-09-25
- Assigned jobs → new **📊 Dashboard** tab (แดชบอร์ด), all plants. One shift day (08:00 → 08:00, Both / Morning / Night), same data as the Day timeline: tiles (jobs finished, technicians who logged work, planned-but-nothing-logged, timer left on >4 h on one job, finished without a solution), jobs finished per technician stacked BD/CM/PM with the planned count as a black line, a technician × hour grid of when jobs were finished, and a summary table (planned, finished, % of plan, work, first/last, things to check). Clicking a technician opens his jobs in the Day timeline.

## b366 — 2026-09-25
- Jobs → All jobs → TABLE (and its Excel export): grouped by the day the job was CREATED (the date in the first column), newest day first; inside each day BD → CM → IMP → PM, job number from highest down. b364 grouped the table by planned day, which put jobs created on different days side by side and made the Created column look shuffled.
- Tree view keeps its planned-day grouping, with the same BD → CM → IMP → PM, highest number first, order inside each day.
- Assigned jobs List / Day timeline / its Excel: IMP now sits between CM and PM (BD → CM → IMP → PM).

## b367 — 2026-09-26
- **QR labels** (Assets → 🏷 QR labels), all plants. QR = https://cmms.bflgroup.workers.dev/?asset=<PLANT>-<ASSET ID> (plant code inside the QR only, never printed). Label prints asset ID, machine name, location, floor (department optional), colour stripe by criticality / floor / none. Sizes: A4 24/sheet (70×37), A4 12/sheet (105×48), sticker 50×30, sticker 70×40. Filters: search, floor, never printed, needs reprint, missing data (with warning). Print / PDF (browser print window), scan test with the device camera.
- Print history: every print run recorded (qr_prints); what each label said is kept (qr_labels) and an asset whose name, location or floor changes afterwards is flagged "↻ reprint".
- Scanning a label with any phone camera opens the machine page after sign-in: details, Report a problem (machine pre-filled; operators and planners), open jobs; technicians/planners also see next / last PM and the last 5 repairs (problem → solution); planners see this month's BD/CM count. A label of another plant says whose it is; all-plant users are switched to that plant.
- The in-app scanner (Report a problem) reads the new links, PLANT-ID and old bare-ID labels; a label from another plant is refused with a message.
- New endpoints: GET /api/assets/qr, POST /api/assets/qr/print, GET /api/assets/scan. New file static/vendor/qrcode.js (MIT).
- FIX: b366 shipped an EMPTY static/sw.js (phone offline cache). Restored.

## b368 — 2026-09-26
- QR labels: space for cutting after laminating. New A4 layouts for laminating — 21 per sheet (60×35 mm) and 10 per sheet (90×48 mm) — and a gap choice for every A4 layout (none / 3 / 5 / 8 mm) with dashed cut lines. The grid is refitted to A4 with at least 5 mm at the edges and the count per sheet is shown. Choosing a laminating layout sets a 5 mm gap. Gap is remembered per browser.

## b369 — 2026-09-26
- QR labels: asset ID and machine name printed larger (about +20–25% on every size, name bold), criticality moved to a small corner badge so the asset ID keeps the full width, "scan to report" line smaller and on one line. QR sizes unchanged except 21-per-sheet (24 mm) and 50×30 sticker (21 mm).

## b370 — 2026-09-26
- QR labels: QR enlarged to nearly the full label height on every size (70×37: 33 mm, 105×48: 44 mm, 60×35: 31 mm, 90×48: 44 mm, sticker 50×30: 27 mm, 70×40: 36 mm). The asset ID shrinks only as far as needed to stay on one line; machine name up to 3 lines.
- New layout for hanging on machines: A4 for laminating · 8 per sheet, big QR (95×68 mm, QR 62 mm), 5 mm cutting gap.

## b371 — 2026-09-26
- QR labels: the cutting gap is ON by default (5 mm) and the default size is "A4 for laminating · 10 per sheet". Laminating sizes are listed first. The 24- and 12-per-sheet layouts are now named as pre-cut A4 sticker sheets and never get a gap (their cuts are on the paper). Size and gap remembered under new keys, so an old "no gap" setting from b368 no longer applies.

## b372 — 2026-09-26
- **One person, two roles** (technician who also reports). Admin → Users → edit a technician → tick "แจ้งซ่อมได้ด้วย (Can also report problems)". That person's phone gets a switch in the top bar: ช่าง (Technician) | ผู้แจ้ง (Reporter). Reporter mode shows exactly the operator screens (report a problem, my reports, to accept) with the same login and name. Remembered per person on that phone.
- Rule: nobody accepts their own repair. If the person who raised a CM/BD also worked on it (lead, helper or logged time — including the names linked to their login), it is not in their "to accept" list and the server refuses their signature; it goes to the plant's planner / admin queue instead.
- Server: new column users.can_report (added automatically on start, default 0 — nobody changes until an admin ticks it). The phone sends X-Act-As: operator in reporter mode; the server honours it only for a technician with can_report. Existing jobs, plans and accounts are untouched.

## b373 — 2026-09-26
- The reporter can correct their report — priority included — until the work STARTS: Reported, waiting, and also Assigned as long as nobody has pressed Start (no timer ever run). From In progress / Paused / Hold / Rework / Completed on, nothing changes (existing rule); the planner can still change priority at any time.
- Before: the priority buttons showed on the reporter's edit screen but the change was silently dropped, and a report was locked as soon as a crew was given it.
- A priority change is written in the job history (⚑ old → new, by whom). Raised to High → planner / manager / engcenter notified. Already given to a crew → the crew is notified "Report updated".
- An assigned job's times are left alone when its report is corrected (only a still-unassigned report takes the correction time as its report time, as before).

## b374 — 2026-09-26
- Technician ⇄ operator switch redrawn as a small on/off toggle (50×26): orange with "T" = technician, green with "O" = operator (reporter). The whole switch is the button. The top-bar title now gives way instead of being covered by it.

## b375 — 2026-09-26
- Crew phone retired. Every technician in all three plants has their own login, and a job always went to the account of the person it is given to, so the team "📱 phone" picker, its auto-fill (Team A → first login …), the "no phone linked" warnings and the login name printed beside a team (e.g. "เอฟ · techpc1") are gone from the assignment popup, the phone planner and the printed plan.
- A team save no longer writes a crew handset over any person's login link, and no longer clears links of people taken off a team. The person ↔ own-account link is set in Admin only. (Closes a gap: a person whose account is filed under another plant — ตุ่ม on BFL — could have had their link overwritten by a crew phone.)
- plan_teams.login_id is kept in the database but no longer written (saved as empty). Nothing else changes; existing plans, teams and jobs untouched.

## b376 — 2026-09-26
- **Operator and technician phones, all three plants (BFL · BFLFP · BFLPC):** one header on every screen — ☰ · Bluefalo logo · BFL Group - CMMS. The old black bar ("BFLFP - CMMS" + logout) and the bottom tab bar (My reports / Output / Chat / More) are gone.
- ☰ menu holds everything the role has — Pages (operator: My reports, Output, Chat · technician: My jobs, Chat) and Tools: **Scan QR code** (opens the machine's page, same as its label), Daily maintenance report, Enable notifications, How to use / Help, Language, Logout, version. The "More" page is folded into it.
- On a screen with somewhere to go back to (new report, job detail, a scanned machine) the ☰ becomes ←.
- The name / role and 💬 button are off the header. In their place, for a technician allowed to report (Admin → can_report), the slider switch: **T** (technician, orange) ⇄ **R** (reporter, green).
- The plant chip moves from the header to beside the page title (All Jobs · My jobs · Output · Chat).
- Planner, manager, engcenter and admin screens unchanged. No server change.

## b377 — 2026-09-26
- Login page on Android: the 👁 (show password) sat outside the password box. Android gives an input a fixed minimum width inside a row; the box now lets the input shrink so the eye stays inside, on every phone width.

## b378 — 2026-09-27 (the machine page after a QR scan)
- One page for every role (was different per role). Order: ✕ Close · + Add New Request (requester, technician in R mode, planner, manager, admin — not technician in T mode) · machine (code, A/B/C, plant, name, description, location) · Open now · 1 History · 2 PM · 3 Spare parts.
- Open now includes jobs waiting for acceptance (were hidden, so a fixed fault could be reported again).
- History split Breakdown / Corrective / Preventive, each line What · When · Who (lead + helpers) · Fix; last 5 per type, "Show more"; a job closed without notes says "no solution written".
- PM: previous PM (what, when, who, result) and next PM (date, start time if set, red "Overdue N days", "Not assigned to a crew yet — the planner will assign it before this date").
- Spare parts: read-only table marked DEMO — the spare-part register is still empty; rows are examples only.
- A retired machine says so and has no Add New Request.
- ✕ Close and the phone's Back go to the person's home page (operator My reports, technician My jobs, planner/manager Jobs, admin Manage).
- Fixed: admin scanning another plant's machine switched plant but landed on the Jobs list. Fixed: a live update redrew the home page over the machine page (planner's first scan after login).
- Server: GET /api/assets/scan returns the same data for every role (n = history lines per type). No database change.

## b392 — 2026-09-30 (Central Engineering – Electrical: the team field)
- Manage → Users → edit a user: new **Team** field — Plant maintenance (default) or ⚡ Central Engineering – Electrical.
- Users rail: new ⚡ Central Engineering group with its count; the team's rows carry a ⚡ Central badge.
- Server: new column users.team ('' or 'CE'), added automatically on start. The sign-in and /me answers carry it, ready for the electrical PM screens.
- No screen changes for anyone yet: planners, technicians and plant PM plans are exactly as before. BFLFP untouched.

## b393 — 2026-09-30 (symptom required · Daily Work Plan details)
- Report a problem (operator) and + New job (planner, CM): the symptom must be picked from the list. Not in the list → pick "Other"; only then the description box opens, and it must be filled.
- If anything is missing, one popup lists all of it (machine/place, symptom, description for "Other"). The server refuses such a CM/BD too, so an older cached page cannot file one. PM / IMP / PRJ unchanged.
- Daily Work Plan: a job on a machine/place that is not in the register prints the typed name under MACHINE (was blank); an "Other" job prints the description instead of the word "Other".
- The planner's + New job now saves a typed place as the job's asset text (as the operator's form already did).

## b394 — 2026-09-30 (plan number with the plant in front)
- Every Daily Work Plan issued from now has its own number: BFL-PLAN-YYMMDD-NN, FP-PLAN-…, PC-PLAN-… (NN counts the plans issued for that day in that plant).
- Printed top-right on the sheet ("เลขที่แผน / Plan no."), shown under the plan name on the Reports shelf (and found by the search box), and used as the saved file name.
- Save & assign that replaces the day's plan keeps the same number. Plans issued before b394 keep no number; job numbers do not change.


## b395 — 2026-09-30 (removed crew member stays removed)
- Assign work: a person taken off a crew came back. The change was saved on that day only — a day already planned ahead kept its own copy of the old crew, and every day after it carried that copy on. The crew's jobs also still listed the person as a helper.
- Now a member removed from (or added to) a crew is also changed on the same crew on every later day already planned. Someone who LEADS unfinished work booked on that later day is kept there, and the save message names them.
- The removed person is taken out of the helpers of that crew's not-started jobs (today's, and carried work left on its own day). Work already started or finished keeps its people; a per-job lend stays.

## b396 — 2026-09-30 (a crew change never moves work already given)
- Taking a person off a crew no longer takes them off jobs they were already given. Earlier-day work stays exactly where it was — lead or helper — and so does work already started.
- The crew change itself still runs from the day saved into every later day (b395), until changed again. Only the day's own not-started work, rewritten by Save & assign, follows the new crew.
- Replaces b395 (do not deploy b395).

## b397 — 2026-10-01 (dashboard lists: criticality, filters, whole-list counts)
- The lists behind the three dashboard rings (PM compliance, Corrective closed, Machine availability) now show each machine's criticality: A critical · B important · C normal.
- A / B / C cards at the top give the ring's figure for each criticality; clicking one filters the list.
- The counts at the top are for the WHOLE list (they were "on this page", so page 1 could read 0 on time under a 479/587 ring). PM states the sum: on time + done late + still open = counted, plus not-due-yet listed but not counted.
- Tabs with counts (PM: Needs action · Open · Late · On time · Not due yet · All; CM: All · Still open · Closed), a search box, and sortable columns. It opens on Needs action, sorted open first, then A → C, oldest due first.
- One scrolling list with Load more instead of 13 pages. Export downloads the filtered list as CSV (opens in Excel with Thai intact).
- Corrective list: ServiceCompleted shows amber (waiting approval); the header says how many jobs have no machine.
- Server: /api/kpi/pmjobs and /api/kpi/cmjobs take verdict, crit, q and sort and return counts and crit_stats; /api/kpi adds criticality to the worst-machine list and crit_count. No database change.

## b398 — 2026-10-01 (PM verdicts: carried over / overdue)
- PM compliance list: a PM done after its planned day but still inside its own week / month is now labelled **carried over N days** (orange). It still counts as on time.
- A PM done after its week / month ended is now **overdue N days** (red) — was "Nd late" (amber).
- A PM still open after its period shows **still open · overdue N days** (red).
- New tab **Carried over** with its count; the header sum reads "on time (incl. N carried over) + overdue + still open". The ring's foot says "overdue (done after its period)" in red.
- Export adds "Days overdue" and "Days carried over" columns. No change to how the % is counted. No database change.

## b399 — 2026-10-01 (Week = Monday → Sunday)
- Dashboard **Week** is now the plan week, Monday → Sunday — the same week a weekly PM is judged by — instead of the last 7 days. The PM list and the PM % now always describe the same days.
- ‹ › beside it step back to earlier weeks (e.g. Mon 21 Sep – Sun 27 Sep) and forward again; the current week runs Monday → today.
- Today, Month, Quarter, Half year, Year and typed dates are unchanged. No database change.

## b400 — 2026-10-01 (dashboard: PM planned vs completed, Top N, swapped rows)
- New **PM planned vs completed** line chart under the three rings: Running total (the shaded gap is the PM backlog carried forward) or Per day. Follows the page period. New endpoint /api/kpi/pmdaily.
- **Top 5 / 8 / 10 / 15** selector on "Top breakdown assets" and "Top machines · work time" (one setting, remembered on the device).
- Rows swapped as the plant asked: Top breakdown assets + Technician workload now sit above the Downtime hours chart; Top machines · work time + Work hours per tech moved below it.
- Top machines · work time: jobs with no machine ("—") are no longer ranked as a machine — shown as a line under the list. Work hours per tech sorted by hours (was by job count) and labelled crew hours.
- No database change.

## b401 — 2026-10-02 (tunnel blips: 530 no longer a red error)
- "530 GET /api/teams/now" (and 502/503/504/520–530) come from the Cloudflare tunnel in front of the server — the tunnel had no live link to the server PC at that moment; the request never reached the app. Measured on a copy of the real data, /api/teams/now and /api/teams/timeline answer in under 0.1 s, so the page itself is not slow.
- The app now retries a READ quietly twice (after 1 s and 3 s) before saying anything. Saves are never repeated automatically.
- If it still fails: a plain "The link to the server dropped for a moment" panel (Thai + English), no ERR reference. Background refreshes (the Now tab's 60-second update) stay silent.
- Each such failure is written to the server log as "gateway 530 GET …" so IT can see how often the tunnel drops.

## b402 — 2026-10-02 (admin / planner / manager can scan a machine QR)
- QR labels → "Scan test": a label that reads correctly now opens the machine page (open jobs, BD / CM / PM history, previous and next PM, parts) instead of only a "✓ QR reads" message. A label of another plant still shows the warning.
- "Scan QR code" added at the top of the ☰ menu for every role (it was only in the operator / technician menu).
- No database change.

## b403 — 2026-10-02 (PC: open a machine page by typing)
- On a PC the top of the ☰ menu reads "Open machine page": type the machine code or name, pick it, and the same page a QR scan opens appears (open jobs, BD / CM / PM history, PM, parts). A "Use a webcam instead" button stays for a PC with a camera.
- On a phone the menu keeps "Scan QR code".
- No database change.

## b404 — 2026-10-02 (the person who raised an IMP job accepts it)
- IMP (improvement) jobs now follow the CM / BD rule: whoever raised the job accepts and signs it, whatever their role — operator, planner or manager. It used to be operator-only, so a planner who raised an IMP could never accept it ("only operator may approve or reject completed work").
- The planner's and manager's "To accept" list and badge now include their own IMP jobs.
- Admin keeps the override (written into the job's history). No database change.

## b405 — 2026-10-02 (accept + sign straight from the repair form)
- Reports shelf: when the person opening a finished job's repair form is the one who must accept it (e.g. a planner opening the CM he raised), the "can't sign yet" box no longer tells him to wait for himself. It says "คุณคือผู้ต้องตรวจรับงานนี้ / You are the one who accepts this job" and offers a green "✓ ตรวจรับ + เซ็น ตอนนี้ / Accept + sign now" button.
- After accepting, a planner or admin goes straight to the Approver sign box of the same form.
- Everyone else still sees the old message. No database change.

## b406 — 2026-10-02 (signatures: register once, sign sideways, print clearly)
- Signatures printed pale because a 960 px pad with a 2.6 px pen was squeezed into a 34 mm box (a ~0.09 mm line, stretched out of shape). Every report (repair form, PM sheet) now prints a clear copy: cut to the ink, a 0.4 mm pen-width line, dark ink, real proportions. Works for every signature already given — nobody re-signs; the stored files are not changed.
- ☰ → "ลายเซ็นของฉัน / My signature" for every role: register once on a full-screen pad. On a phone held upright the pad turns sideways (Android also locks the screen to landscape); the signature is saved upright, cut to the ink.
- Every sign point (technician finish, accept, job-page boxes, PM sign) opens the same pad, and a registered signature is already in the box — "use my signature" is one tap, "sign by hand instead" stays. Not registered yet: "keep as my signature for next time" is ticked.
- The browser sends "reg:<id>" and the server copies the file itself, so nobody can send someone else's signature.
- Department (shared) logins — 21 area / HR accounts ticked once — never hold one signature: "ใครเป็นผู้เซ็น / Who is signing?" picks a linked person (their own signature) or a typed name; that name prints under the signature and is written in the job history.
- Manage → Users: "Department login" tick, signature status, admin ↻ reset.
- Database (automatic on first start): users.sig_path, users.sig_at, users.shared_login, table sig_signers. Nothing existing is changed.

## b407 — 2026-10-02 (menu: Dashboard under Reports, Checklists and Import under Assets)
- ☰ menu: Dashboard is now a sub-item of Reports; "Machine list" is renamed "เช็คลิสต์ / Checklists" and sits under Assets, with Import assets. Applied on top of any menu order saved before, so every role sees it without re-arranging.
- PM compliance list: tab "ต้องดำเนินการ / Action must be taken", column "เสร็จเมื่อ / Action taken" (Excel column "Action taken").
- No database change.

## b408 — 2026-10-02 (one machine page: Asset history)
- PC ☰ menu: "Open machine page" is removed for roles that have Asset history (admin, planner) — Asset history already has the search and Scan QR, plus the full record.
- Phone ☰ "Scan QR code" (admin, planner) now opens Asset history for the scanned machine, as does Asset history's own Scan QR. A label from another plant switches to that plant when the account may work there (it used to say "not a machine of this plant").
- Operators, technicians, managers and engineering center keep the short machine page. Scanning a label with the phone camera (outside the app) still opens the short page for everyone.
- No database change.

## b409 — 2026-10-02 (download vs share; plant-named report files)
- PC: Download saves straight to the computer — the Windows share window no longer opens.
- Phone: Download saves to the phone (a short "saved" note confirms the name); a new green "↗ แชร์ / Share" button next to it sends the file to LINE, mail, WhatsApp… (iPhone Home-Screen app: Download opens the share sheet, where "Save to Files" is — iOS allows nothing else).
- File names carry the plant and the date: BFLFP_Daily-Report_2026-10-01_2359.pdf (shelf rows, with the issue time), BFLFP_Daily-Report_2026-10-01.pdf (daily report dialog), BFLFP_Daily-Reports_5.pdf / BFLFP_PM_3.pdf for bundles. Repair forms keep the name the server gives them (ใบแจ้งซ่อม + job no.) instead of "report.pdf".
- No database change.

## b410 — 2026-10-02 (report file names: FP_DR_DATE)
- Daily report files are named PLANT_DR_DATE: FP_DR_2026-10-01.pdf, PC_DR_2026-10-01.pdf, BFL_DR_2026-10-01.pdf (shelf rows and the daily report popup alike).
- Several daily reports opened together: FP_DR_2026-09-28_2026-10-01.pdf (first and last day); several repair forms: FP_RF_3.pdf; PM sheets: FP_PM_3.pdf.
- No database change.

## b411 — 2026-10-05 (dashboard "Daily report PDF" button)
- The button was a bare link to TODAY's daily report in a new tab. A day with no finished work yet (every morning) answered with raw text "no completed work on that day", so the PDF looked broken; on a phone app it also left the app.
- It now opens the same daily-report window as the Reports page, on the last day of the dashboard's period (never later than today): job counts for the day, ‹ › to change day, Open / Download (FP_DR_DATE.pdf) / Share on phones. A day with no finished work says so instead of failing.
- No database change.

## b412 — 2026-10-05 (dashboard Report PDF — weekly / monthly)
- The dashboard button is now "🖨 รายงาน PDF / Report PDF": the dashboard printed for the period chosen above (Week, Month, Quarter, Half year, Year, or From → To). It opens in its own tab with the browser's print window — choose "Save as PDF". Default file name FP_KPI_<from>_<to> (PC_ / BFL_).
- Thai + English. The three rings (PM compliance, Corrective closed, Machine availability) repeat as the header of every page and read exactly what the dashboard's rings read.
- Sections: PM planned vs completed (running totals + per week by verdict), Top 10 breakdowns by machine downtime, Top 10 corrective jobs by logged repair time, downtime engineering vs production, reliability (MTTR, down per BD, MTBF), work by type per week (CM+BD, IMP), throughput, crew hours per technician.
- New read-only endpoint GET /api/kpi/report-extra (top CM jobs, weekly counts, throughput, crew hours). The daily report stays on the Reports page.
- No database change.

## b413 — 2026-10-05 (Central Engineering — Electrical PM)
- Electrical points: an item cell filled YELLOW in the master workbook (SD-SP-ENG02-01) is an electrical point. The upload reads the colour (any printed copy of the list) and marks the item (pm_items.elec). BFL Rev.01: 93 points in 34 groups. BFLPC: none until its file is marked yellow and uploaded again.
- Fix: the Rev.01 workbook names its register "MList (2)". It was read as a machine group (709 asset names as check items). Sheet names ending "(n)" are now matched by their base name.
- One PM job, two crews. Plant technicians answer the plant points; electrical points are locked for them (🔒 ⚡ Central Electrical) and do not block their Stop. CE technicians (users.team='CE') answer only the electrical points on their own screen with Start check / Submit electrical — they never touch the job's timer.
- The job can be accepted (signoff, PM shelf sign) only when every point is answered. The PM shelf shows "⚡ waiting electrical (n)" and skips those sheets. A job whose points are all electrical is closed by CE's Submit.
- CE planner menu = Electrical PM only (plus chat / more): month calendar of machines with electrical points for BFL / BFLPC, tiles due / done / overdue / not counted, assign a CE technician per machine (raises the PM job if nobody has yet). CE technician menu: Electrical PM list first (assigned to me / not assigned — tap to take), then the normal job list. CE admin gets the page too.
- Programme starts 2026-09-17 (BFL and BFLPC). KPI counts from the day this build first runs (app_state ce:count-from); earlier overdue work is shown but not counted.
- Plant day board: an all-electrical PM is not offered to plant crews.
- DB: adds pm_items.elec and table pm_elec automatically; sets app_state ce:count-from once. No existing job, answer or plan is changed.

## b414 — 2026-10-05 (Electrical PM easy to find)
- A menu order the admin saved earlier does not know the new "⚡ Electrical PM" item, so it fell to the very bottom of the sidebar (under Error log / Chat). It now always sits near the top: 2nd for a Central admin, 1st for a Central planner / technician.
- No database change.

## b415 — 2026-10-05 (planner screen no longer flashes white)
- Cause: the live "has anything changed?" check is one token for all three plants, so any Start/Stop at BFL or BFLPC also redrew the BFLFP planner's Jobs page — 580 rows, 2.2 MB of HTML, rebuilt every time (≈0.4–0.5 s here, longer on an office PC). The page went white on each rebuild. Reports first replaced the page with a "Loading…" card, then redrew it.
- Fix: a live refresh now leaves the screen alone when the page it built is the same as the one shown, and never blanks the page with a "Loading…" card — the old screen stays until the new one is ready. Opening a page is still always drawn fresh; a real change still shows.
- Switching plant (BFL / BFLPC buttons) now also renames the sidebar heading.
- No database change.

## b416 — 2026-10-05 (Electrical PM as a planner calendar)
- On a PC the Central Electrical planner's "⚡ Electrical PM" is now the same PM calendar the plant planners use — Monthly / Weekly, By floor / By area / Assets, ‹ › Today, frequency colours, day panel grouped by room — cut down to machine-days that have electrical (yellow) points. Each cell ends "⚡ n machines · ✓done".
- Tiles: machines with electrical points, weekly/monthly load, machines per working day, and for the month on screen: due (counted), done, overdue, before counting (not counted).
- Day panel: each machine with ⚡ electrical/total points and a CE technician picker (or ✓ who did it). Picking raises the PM job if the plant has not yet, same as before.
- Read-only for the plant plan: no drag, no Stop PM / Issue plan / Holidays / Add task, no double-click crew board. BFL / BFLPC buttons only.
- Phones keep the simple Electrical PM list. Plant planners' PM calendar is unchanged.
- GET /api/pm/planned?elec=1 (read-only). No database change.

## b417 — 2026-10-05 (Central Electrical planner: own menu, jobs, CM plan, crew board)
- CE planner menu: Jobs · ⚡ Electrical Planning (PM plan, CM Plan) · Chat · More. The plant's Planning (PM / CM) is not on it. Plant bar shows BFL and BFLPC only.
- Jobs page and CM Plan for a CE planner show work whose Trade is Electrical, Other or empty, plus PM jobs that carry an electrical point. Mechanical / Instrument / Process stay with the plant. Counts on the tabs match.
- Crew board (double-click a day on the Electrical PM calendar, or "Plan calendar"): CE crews of CE technicians. Electrical PM cards give the PM job's ELECTRICAL part to the crew lead (the plant crew on the same job is untouched; a card with no job yet raises it). CM / BD jobs are given to the CE crew outright.
- Both planners see Other / empty jobs; whoever gives a crew first has it — a job with a CE crew leaves the plant board, a job with a plant crew is not on the CE board.
- CE crews are stored apart from the plant's (plan_teams under the plant's negative id) so the two boards never mix or carry into each other.
- No database change.

## b418 — 2026-10-05 (admins: Electrical Planning with PM + CM sub-menus)
- Every admin now has "⚡ Electrical Planning" with two sub-menus — Electrical PM plan and Electrical CM Plan — beside the plant's Planning (PM plan / CM Plan / Project). The general plans are unchanged.
- Electrical CM Plan = the CM plan calendar cut to Trade Electrical / Other / empty, with BFL / BFLPC buttons.
- Opening an electrical page while in BFLFP moves to BFL (Central Electrical covers BFL and BFLPC only) — it no longer shows an empty BFLFP calendar.
- CE planner's CM Plan uses the same electrical view. No database change.

## b419 — 2026-10-05 (Breakdown closed ring)
- Dashboard Headline KPIs: a 4th ring, "Breakdown closed" (BD closed ÷ BD raised in the period), between Corrective closed and Machine availability. Same period chips (Today / Week / Month / …), same rule as the corrective ring (closed = Done), marked INTERNAL. Opens the corrective list.
- Report PDF header carries the same BD ring.
- No database change.

## b420 — 2026-10-06 (rings box + Week = last week)
- Dashboard: Corrective closed and Breakdown closed share one box in the middle (dashed divider; stacked on a phone). PM compliance left, Machine availability right.
- "Week" now opens on the last complete week, Monday → Sunday before this one (e.g. on Tue 6 Oct: Mon 28 Sep – Sun 4 Oct). ‹ goes further back, › steps into the current week (to today). Report PDF follows the chosen week.
- No database change.

## b421 — 2026-10-07 (plant planners: no electrical corrective work)
- On BFL and BFLPC, the plant's planners and managers (not Central) no longer see CM / BD / IMP jobs whose Trade is Electrical — on the Jobs page (and its counts), the CM Plan and the day crew board. Those are Central Electrical's.
- Unchanged: Other / empty-trade jobs (both teams see them; first crew wins), all PM jobs (plant crews do their plant points), jobs a plant crew was already given, admins (see everything), BFLFP (no Central Electrical there).
- No database change.
