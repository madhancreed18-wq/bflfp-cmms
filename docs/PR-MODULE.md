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
| `pr_admin` | Everything `user` can, plus the PR number, PR status and PR PDF |
| `po_admin` | Everything `user` can, plus the PO number, PO status and PO PDF, and editing or deleting suppliers |
| `approver` | Everything `user` can, plus approve by signing, cancel (a reason is required) and reopen. Can edit approved requests. Can read the activity log. The New PR, Supplier and Activity log menus are hidden for this role (the rights stay). |
| `super_admin` | Everything above, plus deleting requests and setting PR roles |

The rights live in `CAN` in `server/pr.py`. The page only hides buttons. **The server is what refuses an action.**

## Flow and statuses
1. **Create.** The requester picks company, department, date, purpose, reason, an optional supplier, item lines and VAT 7 % yes/no.
   The document code is `DEPT-COMPANY-YYMM-NNN`, e.g. `ENG-BFL-2611-001`. Numbering runs across the whole month, the same as the old app.
   A new request is `pending_approval` (`waiting_quotation` is only a label for old rows).
2. **Checker and approver are picked on the form** (required) from active PR approvers and CMMS admins; the
   requester may be neither, and they must be two people. Saving a request you are the requester of signs the
   requester box with your saved signature. Then each signer is told in turn by phone push (`push.notify_users`,
   the CMMS subscriptions) and sees it under 🔔 (`GET /api/pr/my-tasks`): the checker once the requester has signed,
   the approver once the checker has, and the requester when it is approved. Only the picked person signs a box.
   **E-sign, then approve.** Each person saves a signature once (menu ลายเซ็นของฉัน). The boxes are signed in order:
   requester (the request's own requester), checker (`user`, `approver` or `super_admin`, not the requester), approver
   (`approve` right, not the checker). **The approver's signature approves the request**; it needs an amount and a
   quotation. Only the super admin may approve without signing (`POST /status`). Cancelling needs a reason.
   An approved or cancelled request is locked for everyone except the approver and super admin. Editing a request
   clears its signatures; an approved one goes back to `pending_approval`, unless it has a PR number.
3. **PR number** (PR Admin): `PRYYMM-XXXX`, digits only, YYMM filled in from today. It can only be entered on an
   approved request and does not approve by itself. While it is there, the request cannot be reopened and the
   approver's signature cannot be taken off. Cancelling the PR number cancels the request.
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
