# PR app (b587): purchase requests (ใบขอซื้อ)

This replaces the stand-alone **PR Document Tracking** app (Flask, its own users, `pr_tracker.sqlite`).
It is the fourth app in the Smart Factory login, after CMMS, Warehouse and FG Stock.

| | |
|---|---|
| Page | `/pr.html` (one file, no build, same look as `fg.html`) |
| API | `/api/pr/*` (`server/pr.py`) |
| Quotation reader | `server/pr_scanner.py` (moved unchanged from the old `quotation_scanner.py`) |
| Tables | `pr_requests`, `pr_items`, `pr_files`, `pr_suppliers`, `pr_log`, plus the column `users.pr_role` |
| Files | `data/pr/` (inside `data/`, so the normal backup covers them) |
| Tests | `python tests/test_pr.py` (full flow, 47 checks) · `tests/smoke.py` has a short PR section |
| Old data | `python tools/import_pr_tracker.py --src "E:\github-projects\PR-Document-Tracking"` |

## Who can do what (`users.pr_role`)
Roles are set in **CMMS › Manage › Users** (the "Purchase requests (PR) — role" box) or in **PR › PR users**.
An empty role means no PR access, and the PR tile and tab are not shown. CMMS admins are always Super Admin.

| Role | Can |
|---|---|
| `user` | Create requests. Edit requests that are not approved or cancelled. Attach the quotation. Add a supplier. |
| `pr_admin` | Everything `user` can, plus the PR number (which approves the request), PR status and PR PDF |
| `po_admin` | Everything `user` can, plus the PO number, PO status and PO PDF, and editing or deleting suppliers |
| `approver` | Everything `user` can, plus cancel (a reason is required) and reopen. Can edit approved requests. Can read the activity log. The New PR, Supplier and Activity log menus are hidden for this role (the rights stay). |
| `super_admin` | Everything above, plus deleting requests and setting PR roles |

The rights live in `CAN` in `server/pr.py`. The page only hides buttons. **The server is what refuses an action.**

## Flow and statuses
1. **Create.** The requester picks company, department, date, purpose, reason, an optional supplier, item lines and VAT 7 % yes/no.
   The document code is `DEPT-COMPANY-YYMM-NNN`, e.g. `ENG-BFL-2611-001`. Numbering runs across the whole month, the same as the old app.
   A new request is `pending_approval` (`waiting_quotation` is only a label for old rows).
2. **PR number = approved** (PR Admin): `PRYYMM-XXXX`, digits only, YYMM filled in from today. It can be entered as soon
   as the request is saved, and saving it approves the request. Clearing it sends the request back to
   `pending_approval`; cancelling it cancels the request. There is no signing, checker or approver step.
3. **Cancel / reopen** (approver role, super admin). Cancelling needs a reason. A cancelled request must be reopened
   before it takes a PR number; a request with a PR number cannot be reopened. An approved or cancelled request is
   locked for everyone except the approver role and super admin, and their edit does not change its status.
   The requester is whoever created the request.
   E-sign was removed: the tables `pr_signs`, `pr_user_signs` and the columns `checker_*`, `approver_*` are kept
   for their old data but are not used.
4. **PO number** (PO Admin): `<plant>-POXXXX-XXXX`. The plant prefix (`BFL`, `FP` or `PC`) is added from the company.
   Status is "sent to supplier" or "not sent to supplier".

Companies come from `factories`: BFL → `BFL`, FP → `BFLFP`, PC → `BFLPC` (`COMPANY_OF_PLANT`).
Departments come from the core `departments` table.
Money is stored as text (`"1234.50"`) and added up with `Decimal`, never float.

## Quotation scan
`POST /api/pr/scan` reads a PDF from its text layer. Scanned PDFs and photos need Tesseract OCR **with Thai** on the
server. Install it to `C:\Program Files\Tesseract-OCR`, or set `TESSERACT_CMD`. Without Tesseract, text PDFs still read.
Python packages: `pypdfium2` and `pytesseract` (in `requirements.txt`).

**Phone photos, several pages.** On the form, 📷 takes one photo per page (or 🖼️ picks several), up to 5
(`MAX_SCAN_PAGES`). The phone shrinks each to a 2400 px JPEG before sending. The pages can be reordered or removed.
`POST /api/pr/scan` with `{files: [{name, data}, ...]}` reads them as one quotation (`pr_scanner.extract_photos`:
the pages' text joined in order) and returns `pages` plus `file`, the photos joined into one PDF
(`photos_to_pdf`), which is attached as the quotation when the request is saved. When the photos were not read,
the page joins them on save with `POST /api/pr/photos-pdf`. A PDF quotation is read up to 5 pages (`MAX_OCR_PAGES`).

**Main OCR: Tesseract**, with **OpenThai OCR Text** (iApp, Apache-2.0, CPU only, about 15 MB) as its backup.
Tesseract reads a scan first. When its reading misses the items, the total or the date, or its lines do not add up
to the total, OpenThai reads the page too and the better reading is used (Tesseract on a tie; the scan message then
says "OCR · OpenThai"). A date line only the other reader found is added, because OpenThai skips hand-filled dotted
lines. Set `PR_OCR_PRIMARY=openthai` to put OpenThai first. Without OpenThai installed, Tesseract reads alone.
To install OpenThai, in the app folder with the app's `.venv`:

```
pip install openvino opencv-python-headless pyclipper numpy huggingface_hub
python -c "from huggingface_hub import snapshot_download; snapshot_download('iapp/OpenThai2.2-OCR-Text-20261127', local_dir='models/OpenThai-OCR-Text')"
```

Or put the model elsewhere and set `OPENTHAI_OCR_DIR`. Restart the app.
Use **OpenVINO, not onnxruntime**: OpenThai is only loaded when OpenVINO is installed, because onnxruntime
crashes the process on Windows with an old Visual C++ runtime (14.28 on the office PC).
The model folder `models/OpenThai-OCR-Text` is not in `.gitignore`; keep it out of commits.

## Employee code (รหัสพนักงาน)
Set on the PR users page (`users.pr_emp_code`, added by `ensure()`): text, at most 30 characters, optional,
one active user per code. Listed and searchable there; not used anywhere else yet.

## Import form (TEST page, `/pr.html#import`)
Super Admin only (`import_test`). The form of "PR-Template to import.xlsx": fill it in, export, and get
the same workbook with new rows. **Nothing is saved**: no table, no log; a refresh clears the form.
- Template: `server/pr_import_template.xlsx`. `*.xlsx` is in .gitignore, so **copy it to the server by hand**.
  To update the codes, replace this file (same sheets and headers); it is read again when it changes.
- Codes come from its hidden sheet `Lookup`. Department and Def.Receive Dep. are the **CMMS
  departments** instead (code in the file, e.g. `ENG`); those codes are not in the template's `Lookup`, so check
  that the target system takes them. P/R Type has no list there, so it is free text.
- **Quotation scan** (`POST /import-form/scan`, same reader and body as `/scan`): fills P/R Date (the quotation's),
  the time (of the scan), Product and P/R Qty., and replaces the lines. Uom. is chosen by hand. Quotations have no product codes, so
  Product gets the seller's product name; any text is accepted there, so check that the target system takes it.
- Unit price, VAT 7% and the totals are on the page only (the scan fills the price and the VAT box); they are
  not sent to the export. The total VAT is 7% of the total, so it can differ by satang from the lines' sum.
- Def.Receive Dep., Oth.Ref.No. and the Lot boxes are not shown on the page; the file keeps their columns, empty.
  The export endpoint still accepts them.
- Book no., sheet no., company, payment and purpose (Project / Other ask for details) are as on the new PR form.
  The template has no columns for them, so they stay on the page.
- One Remark for the whole request (column Remark). Remark-Product and Remark-Lot stay empty.
- P/R No. is `PRYYMM-XXXX`, like the PR number (the template's example has `Temp`, which is refused).
- Every value is text, as in the template: dates `DD/MM/YYYY HH:MM:SS`, quantities with 4 decimals. The
  head (A-J) repeats on every line. One line has at most one lot. Red headers are required (Lot: only
  when the line uses one).
- The export edits the sheet XML itself: openpyxl would drop the template's drop-down lists.

## Developing the PR app: rules
- Change only `server/pr.py`, `server/pr_scanner.py`, `static/pr.html` and `tests/test_pr.py`.
  The core touch points are listed below. Change them only in a reviewed PR.
- Schema changes **only add**. New columns go into `ensure()` as `ALTER TABLE … ADD COLUMN` behind a `_table_cols` check.
  Never rename or drop a column.
- Do not import other modules (`fg`, `jobs`, …). Read core tables (`users`, `departments`, `factories`) or go through `db.py`.
- Every write calls `_log()`.
- API answers may gain fields, but never lose or change one.
- Before merging, run `python tests/test_pr.py` (must be all green) and `python tests/smoke.py`.
  Then add a CHANGELOG line, `CMMS bNNN — … (PR: …)`.

### Core touch points (b587)
| File | What |
|---|---|
| `server/app.py` | `pr.ensure()` at start-up. `pr.router` registered. |
| `server/auth.py` | `_pr_flags()` adds `pr_role` to `/api/me` and the login answer |
| `static/fnbar.js` | the `pr` function (shown when `me.pr_role`), `FnBar.url()` |
| `static/index.html` | Apps tile and icon (`APPIC.pr`), app names, the PR role box in Manage › Users (`UPRR`), `hasApps()` |

## Next steps (not built yet)
- **CMMS job → PR link.** `pr_requests.job_id` already exists. Next: a "Raise PR" button on a job that is on Hold
  waiting for parts, and the PR / PO status shown on the job page.
- The paper form F-SP-PUR02-04 print (book / sheet numbers) and the P/R entry screen with LOT lines from the old app.
- Tasks on a request (the old `request_tasks` table was empty, so it was not carried over).
- Saved filters per user.
