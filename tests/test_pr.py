"""PR module (purchase requests) — end-to-end checks.

    python tests/test_pr.py

Starts the app on port 8768 with a THROWAWAY data folder (your real data/ is untouched),
then walks one request through the whole flow with the five PR roles. Exit code 0 = pass.
"""
import base64, io, json, os, subprocess, sys, tempfile, time, urllib.request, urllib.error

PORT = 8768
BASE = f"http://127.0.0.1:{PORT}"   # not "localhost": Windows tries IPv6 first and waits 2 s per call
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(("  ✓ " if cond else "  ✗ ") + name + (f"  [{detail}]" if detail and not cond else ""))


class Client:
    def __init__(self):
        self.cookie = None

    def req(self, method, path, body=None, raw=False):
        r = urllib.request.Request(BASE + path, method=method, headers={"Content-Type": "application/json"})
        if self.cookie:
            r.add_header("Cookie", self.cookie)
        data = json.dumps(body).encode() if body is not None else None
        try:
            with urllib.request.urlopen(r, data=data, timeout=30) as resp:
                ck = resp.headers.get("Set-Cookie")
                if ck:
                    self.cookie = ck.split(";")[0]
                payload = resp.read()
                return resp.status, payload if raw else (json.loads(payload) if payload else {})
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except Exception:
                return e.code, {}

    def login(self, u, pw="1234"):
        return self.req("POST", "/api/login", {"username": u, "password": pw})


def msg(r):
    d = r.get("detail") if isinstance(r, dict) else None
    return (d or {}).get("msg", "") if isinstance(d, dict) else str(d or r)


def main():
    tmp = tempfile.mkdtemp(prefix="bflfp_pr_")
    env = {**os.environ, "BFLFP_DATA": tmp, "PORT": str(PORT), "CMMS_PM_SCHED": "0", "CMMS_AUTO_DAILY": "0"}
    env.pop("DATABASE_URL", None)
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "server.app:create_app", "--factory",
                             "--port", str(PORT)], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(BASE + "/api/health", timeout=1)
                break
            except Exception:
                time.sleep(0.5)
        run()
    finally:
        proc.terminate()
    bad = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed")
    sys.exit(1 if bad else 0)


def thai_text_checks():
    """Thai read from PDFs / OCR comes back in the standard spelling."""
    sys.path.insert(0, ROOT)
    from server.pr_scanner import fix_thai, garbage_ratio, parse_quotation
    for raw, want in (("บริษัท จ\u0e4d\u0e32กัด", "บริษัท จำกัด"), ("น\u0e4d\u0e49\u0e32ดื่ม", "น้ำดื่ม"),
                      ("เเผ่น", "แผ่น"), ("ก\u0e48\u0e35", "กี่"), ("ศักด\u0e4c\u0e34", "ศักดิ์"),
                      ("ป\uf70b\u0e32ย", "ป้าย"), ("ท\uf713\u0e35", "ที่")):
        check(f"Thai fixed: {want}", fix_thai(raw) == want, repr(fix_thai(raw)))
    check("Thai font glyphs no longer count as garbage", garbage_ratio(fix_thai("ป\uf70bาย ท\uf713ี")) == 0)
    r = parse_quotation("ใบเสนอราคา\nลำดับ รายการ จำนวน ราคา จำนวนเงิน\n"
                        "1 ป\uf70bายช\u0e37\u0e48อ   2   150.00   300.00\nรวมเป็นเงิน 300.00")
    r2 = parse_quotation("ลำดับ รายการ จำนวน ราคา จำนวนเงิน\n1 สายพาน กว้าง 30 ซม.   1   1,250.00   1,250.00")
    check("Thai abbreviation dot kept", r2["items"] and r2["items"][0]["description"] == "สายพาน กว้าง 30 ซม.",
          r2["items"][:1])
    check("scanned item keeps correct Thai", r["items"] and r["items"][0]["description"] == "ป้ายชื่อ",
          r["items"][:1])
    # a hand-filled quotation form (dotted lines), as OCR reads it
    form = ("ใบเสนอราคา\n"
            "วันที่ .27.. เดือน ... พฤศจิกายน .... พ . ศ ...2569...\n"
            "บริษัทห้างร้าน ...... ร้านคอมแอนด์โมบายเซอร์วิส ....... เลขที ...291.... ถนน\n"
            "ขอเสนอราคา ... ซ่อมปรินเตอร์ดังมีรายการต่อไปนี\n"
            "ที่ รายการ จำนวน ราคาหน่วยละ จำนวนเงิน\n"
            "Canon 6030w แก้ไข 1 เครื่อง\n"
            "ชุดความร้อน 1,500 1,500\n"
            "รวมเป็นเงินทังสิน .........1 500................... บาท\n"
            "4 vat 4 y\n")
    r = parse_quotation(form)
    check("form: dotted date read", r["request_date"] == "2026-11-27", r["request_date"])
    check("form: total on a dotted line with a split thousands", r["grand_total"] == "1500.00", r["grand_total"])
    check("form: stray 'vat' in OCR noise is no VAT", r["vat_included"] == "0", r["vat_included"])
    check("form: seller name without the form label and dots", r["supplier_name"] == "ร้านคอมแอนด์โมบายเซอร์วิส",
          r["supplier_name"])
    check("form: model row joined to the priced row below",
          r["items"] and r["items"][0]["description"] == "Canon 6030w แก้ไข - ชุดความร้อน", r["items"][:1])
    r = parse_quotation("ที่ รายการ จำนวน ราคาหน่วยละ จำนวนเงิน\nล้างหัวพิมพ์ 1.200 1.200\n"
                        "รวมเป็นเงินทังสิน .........1.200................. บาท")
    check("form: dot read for a thousands comma", r["items"] and r["items"][0]["unit_price"] == "1200.00"
          and r["grand_total"] == "1200.00", (r["items"][:1], r["grand_total"]))
    # OCR that loses decimal points: "8.00 ตัว 900 72.00" is 8 x 9.00; "800 ตัว 900" is 8 x 9.00 too
    r = parse_quotation("ลำดับ รายการ จำนวน ราคา จำนวนเงิน\n5 สามทางฉาก PVC   8.00 ตัว   900   72.00\n"
                        "6 ต่อตรงลด PVC   800 ตัว   900   72.00\n12 ท่อ PVC ฟ้า   4.00 เส้น   7500   300.00\n"
                        "รวม / Total 444.00")
    check("lost decimal points repaired", [(i["quantity"], i["unit_price"]) for i in r["items"]]
          == [("8.00", "9.00"), ("8.00", "9.00"), ("4.00", "75.00")], r["items"])
    r = parse_quotation("ลำดับ รายการ จำนวน ราคา จำนวนเงิน\n1 งานติดตั้ง   2 ชุด   1500   3,000.00\nรวม 3,000.00")
    check("a real whole-number price is not divided", r["items"] and r["items"][0]["unit_price"] == "1500.00",
          r["items"])


def numbered_pending_checks():
    """ensure(): on the first start that makes pr_signs, a request that already has a PR number but is
    still pending becomes approved; after that it never runs again."""
    import sqlite3
    sys.path.insert(0, ROOT)
    from server import pr
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, name TEXT)")
    pr.ensure(c)
    c.execute("DROP TABLE pr_signs")          # as before that start
    for code, num, st, ps in (("A", "PR2611-0042", "pending_approval", "pending_approval"),
                              ("B", "", "pending_approval", "pending_approval"),
                              ("C", "PR2611-0043", "cancelled", "cancelled"),
                              ("D", "PR2611-0044", "pending_approval", "cancelled")):
        c.execute("INSERT INTO pr_requests(doc_code,pr_number,status,pr_status) VALUES(?,?,?,?)", (code, num, st, ps))
    pr.ensure(c)
    got = {r["doc_code"]: (r["status"], r["pr_status"]) for r in c.execute("SELECT * FROM pr_requests")}
    check("numbered pending request -> approved", got["A"] == ("approved", "approved"), got["A"])
    check("unnumbered request stays pending", got["B"][0] == "pending_approval", got["B"])
    check("cancelled requests untouched", got["C"][0] == "cancelled" and got["D"][0] == "pending_approval",
          (got["C"], got["D"]))
    c.execute("UPDATE pr_requests SET status='pending_approval' WHERE doc_code='A'")
    pr.ensure(c)
    a = c.execute("SELECT status FROM pr_requests WHERE doc_code='A'").fetchone()["status"]
    check("the start-up approval runs only once", a == "pending_approval", a)


def backup_ocr_checks():
    """Tesseract reads a scan first; OpenThai reads it too only when Tesseract misses the items,
    the total or the date, or its lines do not add up, and the better reading wins.
    The engines are stand-ins here."""
    sys.path.insert(0, ROOT)
    from server import pr_scanner as ps
    good = "ใบเสนอราคา วันที่ 27/11/2026\nรายการ จำนวน ราคา\nสายพาน 2 500.00 1,000.00\nรวมทั้งสิ้น 1,000.00"
    no_total = "ใบเสนอราคา วันที่ 27/11/2026\nรายการ จำนวน ราคา\nสายพาน"
    no_date = "รายการ จำนวน ราคา\nสายพาน 2 500.00 1,000.00\nรวมทั้งสิ้น 1,000.00"
    calls = []
    keep = ps._ocr_with_retry, ps._openthai_text

    def run_with(openthai, tesseract, primary=""):
        calls.clear()

        def fake_tesseract(images, cmd):
            calls.append("tesseract")
            if tesseract is None:
                raise ps.ScannerUnavailable("no tesseract")
            return tesseract, []

        ps._ocr_with_retry = fake_tesseract
        ps._openthai_text = lambda images: calls.append("openthai") or openthai
        os.environ["PR_OCR_PRIMARY"] = primary
        try:
            return ps._read_scan([], "")
        finally:
            ps._ocr_with_retry, ps._openthai_text = keep
            os.environ.pop("PR_OCR_PRIMARY", None)

    # run_with(openthai_reading, tesseract_reading); Tesseract reads first
    text, method, _ = run_with(good, good)
    check("Tesseract is the main OCR; OpenThai not run when it reads everything",
          method == "ocr" and calls == ["tesseract"], (method, calls))
    text, method, _ = run_with(good, no_total)
    check("OpenThai backup wins when Tesseract misses the total", method == "ocr_openthai", method)
    text, method, _ = run_with(no_total, no_date)
    check("Tesseract kept, with OpenThai's date line", method == "ocr"
          and ps.parse_quotation(text)["request_date"] == "2026-11-27", (method, text[-40:]))
    text, method, _ = run_with(no_total, no_total)
    check("tie keeps the main OCR (Tesseract)", method == "ocr", method)
    short = good.replace("รวมทั้งสิ้น 1,000.00", "รวมทั้งสิ้น 1,500.00")
    text, method, _ = run_with(good, short)
    check("OpenThai wins when Tesseract's lines do not add up to the total", method == "ocr_openthai", method)
    text, method, _ = run_with("", no_total)
    check("OpenThai not installed -> Tesseract reading kept", method == "ocr" and text == no_total, method)
    text, method, _ = run_with(good, None)
    check("Tesseract not installed -> OpenThai", method == "ocr_openthai", method)
    try:
        run_with("", None)
        check("no OCR at all -> ScannerUnavailable", False)
    except ps.ScannerUnavailable:
        check("no OCR at all -> ScannerUnavailable", True)
    text, method, _ = run_with(good, good, primary="openthai")
    check("PR_OCR_PRIMARY=openthai puts OpenThai first", method == "ocr_openthai" and calls == ["openthai"],
          (method, calls))


def photo_checks(u, rid):
    """Several phone photos of one quotation: read together in page order, joined into one PDF."""
    sys.path.insert(0, ROOT)
    from server import pr_scanner as ps
    from PIL import Image
    import pypdfium2 as pdfium
    seen = []
    keep = ps._read_scan
    ps._read_scan = lambda images, cmd: seen.append([im.size for im in images]) or ("", "ocr", [])
    jpgs = []
    for w in (30, 40, 50):
        b = io.BytesIO(); Image.new("RGB", (w, 20), "white").save(b, "JPEG"); jpgs.append(b.getvalue())
    try:
        ps.extract_photos(jpgs)
    finally:
        ps._read_scan = keep
    check("photos are read together, in page order", seen == [[(30, 20), (40, 20), (50, 20)]], seen)
    pdf = ps.photos_to_pdf(jpgs)
    check("photos joined into one PDF, a page each", pdf.startswith(b"%PDF") and len(pdfium.PdfDocument(pdf)) == 3)

    png = {"name": "p.png", "data": "data:image/png;base64," + base64.b64encode(tiny_png()).decode()}
    st, r = u.req("POST", "/api/pr/photos-pdf", {"files": [png, png]})
    ok = st == 200 and r["file"]["name"] == "quotation-2-pages.pdf" and r["file"]["data"].startswith("data:application/pdf;base64,")
    check("/photos-pdf joins 2 photos", ok, msg(r))
    st, _ = u.req("POST", "/api/pr/photos-pdf", {"files": [png] * 6})
    check("more than 5 photos refused", st == 400)
    st, _ = u.req("POST", "/api/pr/scan", {"files": [png] * 6})
    check("scan: more than 5 photos refused", st == 400)
    st, _ = u.req("POST", "/api/pr/scan", {"files": [png, {"name": "q.pdf", "data": base64.b64encode(PDF).decode()}]})
    check("scan: a PDF among the photos refused", st == 400)
    st, _ = u.req("POST", "/api/pr/photos-pdf", {"files": []})
    check("no photos refused", st == 400)
    if ok:
        st, d = u.req("POST", f"/api/pr/requests/{rid}/files/quotation", r["file"])
        check("joined PDF attaches as the quotation", st == 200, msg(d))
        st, raw = u.req("GET", f"/api/pr/requests/{rid}/files/quotation", raw=True)
        check("joined PDF downloads", st == 200 and raw.startswith(b"%PDF"))


def tiny_png():
    """A valid 1x1 PNG."""
    import struct, zlib
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00\x00")) + chunk(b"IEND", b""))


def import_form_checks(adm, u):
    """The import form test page: the exported workbook is the template with new rows."""
    import re, warnings, zipfile
    from openpyxl import load_workbook
    tpl = os.path.join(ROOT, "server", "pr_import_template.xlsx")
    if not os.path.exists(tpl):          # *.xlsx is not in git: copied to each machine by hand
        print("  - import form checks skipped: server/pr_import_template.xlsx is not here")
        return
    url = "/api/pr/import-form"
    st, _ = u.req("GET", url)
    check("import form: super admin only", st == 403, st)
    st, f = adm.req("GET", url)
    check("import form: lists come from the template", st == 200 and len(f["columns"]) == 19
          and "Kgs" in f["lists"]["uom"] and "lot" not in f["lists"] and f["counts"]["product"] > 1000, f.get("counts"))
    st, r = adm.req("GET", url + "/find/product?q=01fi001-1000000")
    check("import form: product search, exact code first", st == 200 and r["rows"][:1] == ["01FI001-1000000"], r)

    def cells(src):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ws = load_workbook(src)["Purchase Request"]
        return [[(c.value, c.font.color and c.font.color.rgb, c.fill.fgColor.rgb, c.alignment.horizontal)
                 for c in row] for row in ws.iter_rows(max_col=19)]
    form = {"pr_no": "PR2610-0001", "pr_date": "2026-10-01", "pr_time": "14:01:59", "person": "62063",
            "req_date": "2026-10-01", "pr_type": "วัตถุดิบ", "receive": "RMS", "department": "rms",
            "remark": "วัตถุดิบซิ้อจากเพ็ทแคร์ ใช้ระหว่างวันที่ 19/10/69-31/12/69 (ปรับราคา3รายการ)",
            "items": [{"product": p, "uom": "Kgs", "qty": "200,000"}
                      for p in ("01FI001-1000000", "01FI009-1000000", "01PT004-2000000")]}
    st, raw = adm.req("POST", url + "/export", form, raw=True)
    check("import form: the template's example exports cell for cell", st == 200
          and [r[1:7] + r[9:] for r in cells(io.BytesIO(raw))]
          == [r[1:7] + r[9:] for r in cells(tpl)], st)   # all but P/R No. and the departments
    check("import form: P/R No. and CMMS departments on every row, styled as in the template",
          [[r[0], r[7], r[8]] for r in cells(io.BytesIO(raw))[1:]]
          == [[("PR2610-0001",) + r[0][1:], ("RMS",) + r[7][1:], ("RMS",) + r[8][1:]] for r in cells(tpl)[1:]])
    core = [d["code"] for d in adm.req("GET", "/api/pr/me")[1]["departments"]]
    check("import form: departments are the CMMS ones", core and f["lists"]["department"] == f["lists"]["receive"] == core
          and [d["code"] for d in f["departments"]] == core and f["departments"][0]["name_th"], core)
    with zipfile.ZipFile(tpl) as a, zipfile.ZipFile(io.BytesIO(raw)) as b:
        diff = [n for n in a.namelist() if a.read(n) != b.read(n)]
        rules = [re.sub(r"<sheetData>.*</sheetData>", "", z.read("xl/worksheets/sheet2.xml").decode("utf-8"))
                 for z in (a, b)]
        check("import form: only the rows change, drop-down lists kept", a.namelist() == b.namelist()
              and len(diff) == 2 and rules[0] == rules[1] and "Lookup!$B$2" in rules[1], diff)
    line = {"product": "01FI001-1000000", "uom": "Kgs", "qty": "1.5"}
    odd = "a & <b> \"q\" _x0041_"
    st, raw = adm.req("POST", url + "/export", {**form, "remark": odd, "items": [
        {**line, "lot": "PKG220804003", "lot_qty": "1", "lot_remark": "x"}]}, raw=True)
    got = [c[0] for c in cells(io.BytesIO(raw))[1]] if st == 200 else []
    check("import form: lot columns filled", got[13:] == ["1.5000", None, "1", "PKG220804003", "1.0000", "x"], got[13:])
    check("import form: special characters kept", b"a &amp; &lt;b&gt;" in zipfile.ZipFile(io.BytesIO(raw))
          .read("xl/sharedStrings.xml") and got[9:10] == [odd], got[9:10])
    st, raw = adm.req("POST", url + "/export", {**form, "items": [{**line, "product": "ลูกลอย  AUTO 3M"}]}, raw=True)
    check("import form: a product name instead of a code", st == 200
          and cells(io.BytesIO(raw))[1][11][0] == "ลูกลอย AUTO 3M", st)
    # a quotation read into the form: a PDF with a text layer
    rows = ["QUOTATION", "Date : 11/03/2026", "No Description Qty Unit Price Amount", "1 Bearing SKF 6204 3 EA 100.00 300.00",
            "2 Timing Belt 2 SET 250.00 500.00", "3 Grease tube 1 blob 40.00 40.00", "Total 840.00"]
    draw = ("BT /F1 12 Tf 40 780 Td 20 TL " + " ".join(f"({r}) Tj T*" for r in rows) + " ET").encode()
    pdf = (b"%%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
           b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj\n"
           b"4 0 obj<</Length %d>>stream\n%s\nendstream endobj\n"
           b"5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\ntrailer<</Root 1 0 R>>\n%%%%EOF\n" % (len(draw), draw))
    body = {"name": "q.pdf", "data": "data:application/pdf;base64," + base64.b64encode(pdf).decode()}
    st, r = adm.req("POST", url + "/scan", body)
    check("import form scan: date, names, quantities", st == 200
          and r["request_date"] == "2026-03-11" and [(x["description"], x["quantity"]) for x in r["items"]]
          == [("Bearing SKF 6204", "3.00"), ("Timing Belt", "2.00"), ("Grease tube", "1.00")], r)
    from concurrent.futures import ThreadPoolExecutor
    from server.pr_scanner import extract_text
    with ThreadPoolExecutor(8) as ex:            # without the lock PDFium ends the process
        same = set(ex.map(lambda _: extract_text(pdf, ".pdf")[1], range(80)))
    check("PDFs read at the same time do not crash", same == {"text_layer"}, same)
    check("import form scan: super admin only", u.req("POST", url + "/scan", body)[0] == 403)
    st, r = u.req("POST", "/api/pr/scan", body)
    check("the PR form's scan still reads it", st == 200 and len(r["items"]) == 3 and r["grand_total"] == "840.00", r)
    st, r2 = adm.req("POST", url + "/export", {**form, "items": [{**line, "price": "98765.43"}]}, raw=True)
    check("import form: prices never reach the file", st == 200 and b"98765" not in
          zipfile.ZipFile(io.BytesIO(r2)).read("xl/sharedStrings.xml"), st)
    for name, bad in (("no department", {"department": ""}),
                      ("a department code the CMMS does not have", {"department": "D203"}), ("no product", {"items": [{**line, "product": " "}]}),
                      ("zero quantity", {"items": [{**line, "qty": "0"}]}), ("no lines", {"items": []}),
                      ("lot quantity without a lot", {"items": [{**line, "lot_qty": "5"}]}),
                      ("bad time", {"pr_time": "25:00:00"}), ("no PR number", {"pr_no": "PR2610-"}),
                      ("PR number not PRYYMM-XXXX", {"pr_no": "Temp"}), ("PR number month 13", {"pr_no": "PR2613-0001"})):
        st, x = adm.req("POST", url + "/export", {**form, **bad})
        check(f"import form refuses: {name}", st == 400 and msg(x), st)


def full_name_checks(adm, u, ap, ids):
    """ชื่อ-นามสกุล: set on the PR users page, shown in the PR app instead of the CMMS name."""
    mid = ids["manager1"]
    st, x = adm.req("POST", f"/api/pr/users/{mid}", {"full_name": "  สมศรี   ใจดี "})
    check("full name saved (spaces tidied)", st == 200 and x["full_name"] == "สมศรี ใจดี", x)
    st, us = adm.req("GET", "/api/pr/users")
    row = next(r for r in us["users"] if r["id"] == mid)
    check("full name listed, PR role unchanged", row["full_name"] == "สมศรี ใจดี" and row["pr_role"] == "approver", row)
    st, x = adm.req("POST", f"/api/pr/users/{mid}", {"pr_role": "approver"})
    st, us = adm.req("GET", "/api/pr/users")
    check("changing the role keeps the full name",
          next(r for r in us["users"] if r["id"] == mid)["full_name"] == "สมศรี ใจดี")
    st, me = ap.req("GET", "/api/pr/me")
    check("/me name is the full name", me["name"] == "สมศรี ใจดี", me["name"])
    st, x = u.req("POST", f"/api/pr/users/{mid}", {"full_name": "x"})
    check("only PR user admins set full names", st == 403)
    adm.req("POST", f"/api/pr/users/{mid}", {"full_name": ""})
    st, me = ap.req("GET", "/api/pr/me")
    check("empty full name -> the CMMS name again", me["name"] != "สมศรี ใจดี" and me["name"], me["name"])
    # รหัสพนักงาน
    url = "/api/pr/users/"
    emp = lambda uid: next(r for r in adm.req("GET", "/api/pr/users")[1]["users"] if r["id"] == uid)["emp_code"]
    st, x = adm.req("POST", f"{url}{mid}", {"emp_code": " 062063 "})
    check("employee code saved as text (leading zero kept)", st == 200 and x["emp_code"] == emp(mid) == "062063", x)
    adm.req("POST", f"{url}{mid}", {"full_name": ""})
    check("other edits keep the employee code", emp(mid) == "062063")
    st, x = adm.req("POST", f"{url}{ids['tech1']}", {"emp_code": "062063"})
    check("an employee code belongs to one person", st == 400 and msg(x) and emp(ids["tech1"]) == "", x)
    check("employee code over 30 characters refused", adm.req("POST", f"{url}{mid}", {"emp_code": "1" * 31})[0] == 400)
    check("only PR user admins set employee codes", u.req("POST", f"{url}{mid}", {"emp_code": "1"})[0] == 403)
    adm.req("POST", f"{url}{mid}", {"emp_code": ""})
    check("employee code can be cleared", emp(mid) == "")


def password_checks(adm, ap, ids):
    """Super admin sets a user's sign-in password; a CMMS admin's only by a CMMS admin."""
    t2 = ids["tech2"]
    st, x = ap.req("POST", f"/api/pr/users/{t2}", {"password": "abcd99"})
    check("approver cannot change passwords", st == 403)
    st, x = adm.req("POST", f"/api/pr/users/{t2}", {"password": "ab"})
    check("too short a password refused", st == 400)
    victim = Client(); victim.login("tech2")
    st, x = adm.req("POST", f"/api/pr/users/{t2}", {"password": "abcd99"})
    check("super admin changes a password", st == 200 and x["password_changed"], msg(x))
    st, _ = victim.req("GET", "/api/me")
    check("the old sign-in is ended", st == 401, st)
    st, _ = Client().login("tech2", "1234")
    check("old password no longer works", st != 200, st)
    st, _ = Client().login("tech2", "abcd99")
    check("new password works", st == 200, st)
    st, us = adm.req("GET", "/api/pr/users")
    check("role kept when only the password changes",
          next(r for r in us["users"] if r["id"] == t2)["pr_role"] == "po_admin")
    # a PR super admin who is not a CMMS admin may not change a CMMS admin's password
    adm.req("POST", f"/api/pr/users/{ids['planner1']}", {"pr_role": "super_admin"})
    sa = Client(); sa.login("planner1")
    st, x = sa.req("POST", f"/api/pr/users/{ids['admin1']}", {"password": "hijack1"})
    check("PR super admin cannot change a CMMS admin's password", st == 403, msg(x))
    st, x = sa.req("POST", f"/api/pr/users/{ids['tech1']}", {"password": "tech1new"})
    check("PR super admin changes a normal user's password", st == 200, msg(x))
    adm.req("POST", f"/api/pr/users/{ids['planner1']}", {"pr_role": "pr_admin"})


def run():
    thai_text_checks()
    backup_ocr_checks()
    numbered_pending_checks()
    adm = Client()
    st, me = adm.login("admin1")
    check("admin login", st == 200)
    check("CMMS admin is PR super_admin", me.get("pr_role") == "super_admin", me.get("pr_role"))

    # people: technician = requester, planner = PR admin, manager = approver, tech2 = PO admin
    st, us = adm.req("GET", "/api/pr/users")
    ids = {u["username"]: u["id"] for u in us.get("users", [])}
    for name, role in (("tech1", "user"), ("planner1", "pr_admin"), ("manager1", "approver"), ("tech2", "po_admin")):
        st, _ = adm.req("POST", f"/api/pr/users/{ids[name]}", {"pr_role": role})
        check(f"admin gives {name} PR role {role}", st == 200)
    op = Client(); op.login("op1")
    st, _ = op.req("GET", "/api/pr/requests")
    check("no PR role -> 403", st == 403)
    st, r = op.req("GET", "/api/me")
    check("/api/me carries pr_role ('' for op1)", r.get("pr_role") == "", r.get("pr_role"))

    u = Client(); u.login("tech1")
    st, m = u.req("GET", "/api/pr/me")
    check("requester /me", st == 200 and m["pr_role"] == "user" and m["companies"], st)
    company = m["company"] or m["companies"][0]["code"]

    # supplier added from the form by a plain user
    st, s = u.req("POST", "/api/pr/suppliers", {"company_name": "SMEC Engineering", "phone": "02-000-0000"})
    check("user adds a supplier", st == 200 and s.get("id"), msg(s))
    sid = s.get("id")
    st, s2 = u.req("POST", "/api/pr/suppliers", {"company_name": "smec engineering"})
    check("duplicate supplier refused", st == 400)

    body = {"company": company, "department": "ENG", "request_date": "2026-11-20", "purpose": "Repair",
            "reason": "Mixer paddle spare", "supplier_id": sid, "vat_included": True,
            "items": [{"description": "Paddle", "quantity": "2", "unit_price": "1500.50"},
                      {"description": "Bolt set", "quantity": "1", "unit_price": "99.99", "note": "M12"},
                      {"description": "", "quantity": "", "unit_price": ""}]}
    st, d = u.req("POST", "/api/pr/requests", body)
    check("create request", st == 200, msg(d))
    rid = d.get("id")
    code = d.get("doc_code", "")
    check("document code DEPT-COMPANY-YYMM-001", code == f"ENG-{company}-2611-001", code)
    check("totals: 3100.99 + VAT 217.07 = 3318.06",
          (d.get("subtotal"), d.get("vat"), d.get("net_total")) == ("3100.99", "217.07", "3318.06"),
          (d.get("subtotal"), d.get("vat"), d.get("net_total")))
    check("empty item row skipped", len(d.get("items", [])) == 2)
    check("new request starts pending_approval", d.get("status") == "pending_approval", d.get("status"))
    st, d2 = u.req("POST", "/api/pr/requests", {**body, "items": []})
    check("second request same month -> 002, no amount allowed", st == 200 and d2["doc_code"].endswith("-002")
          and d2["amount_entered"] == 0, msg(d2))
    st, bad = u.req("POST", "/api/pr/requests", {**body, "items": [{"description": "x", "quantity": "1.234", "unit_price": "1"}]})
    check("3-decimal quantity refused", st == 400)
    st, bad = u.req("POST", "/api/pr/requests", {**body, "reason": ""})
    check("empty reason refused", st == 400)
    check("payment fields empty by default", (d.get("payment_method"), d.get("pay_by")) == ("", ""),
          (d.get("payment_method"), d.get("pay_by")))
    st, bad = u.req("POST", "/api/pr/requests", {**body, "payment_method": "bitcoin"})
    check("unknown payment method refused", st == 400)
    st, bad = u.req("POST", "/api/pr/requests", {**body, "pay_by": "31/12/2026"})
    check("bad pay-by date refused", st == 400)
    st, x = u.req("PUT", f"/api/pr/requests/{d2['id']}", {**body, "items": [], "payment_method": "petty_cash",
                                                         "pay_by": "2026-11-30"})
    check("payment method + pay-by saved", st == 200 and (x.get("payment_method"), x.get("pay_by"))
          == ("petty_cash", "2026-11-30"), msg(x) or (x.get("payment_method"), x.get("pay_by")))

    # paper form: เล่มที่/เลขที่, 4th company, requester picked from a list, project name
    smec = [c for c in m["companies"] if c["code"] == "SMEC"]
    check("/me lists SMEC with its Thai name", smec and "สยามแมค" in smec[0]["name_th"], m["companies"])
    check("the requester is the signed-in user", d.get("requester_id") == ids["tech1"], d.get("requester_id"))
    st, x = u.req("PUT", f"/api/pr/requests/{d2['id']}", {**body, "items": [], "book_no": "242", "sheet_no": "12073",
                                                         "requester_id": ids["planner1"], "purpose": "Project",
                                                         "purpose_other": "Line 3"})
    check("book/sheet no and project saved; a sent requester is ignored", st == 200 and (
        x.get("book_no"), x.get("sheet_no"), x.get("requester_id"), x.get("purpose_other"))
        == ("242", "12073", ids["tech1"], "Line 3"), msg(x))
    st, x = adm.req("PUT", f"/api/pr/requests/{d2['id']}", {**body, "items": [], "book_no": "242", "sheet_no": "12073"})
    check("someone else's edit keeps the requester", st == 200 and x.get("requester_id") == ids["tech1"], x.get("requester_id"))
    check("no signing data in a request or /me", "signs" not in x and "signers" not in m and "sign_slots" not in m)
    for method, path in (("POST", f"/api/pr/requests/{d2['id']}/sign/approver"), ("GET", "/api/pr/my-signature"),
                         ("GET", "/api/pr/my-tasks")):
        st, _ = u.req(method, path)
        check(f"signing API removed: {path.rsplit('/', 1)[1]}", st in (404, 405), st)

    b64 = base64.b64encode(PDF).decode()
    st, bad = u.req("POST", f"/api/pr/requests/{rid}/files/quotation", {"name": "q.pdf", "data": base64.b64encode(b"hello").decode()})
    check("fake PDF refused (content check)", st == 400)
    st, d = u.req("POST", f"/api/pr/requests/{rid}/files/quotation", {"name": "Q-SMEC 69-11-24.pdf", "data": b64})
    check("attach quotation keeps pending_approval", st == 200 and d["status"] == "pending_approval", d.get("status"))
    st, raw = u.req("GET", f"/api/pr/requests/{rid}/files/quotation", raw=True)
    check("download quotation", st == 200 and raw.startswith(b"%PDF"))
    photo_checks(u, rid)
    st, _ = u.req("POST", f"/api/pr/requests/{rid}/status", {"status": "approved"})
    check("requester cannot approve (403)", st == 403)

    ap = Client(); ap.login("manager1")
    st, x = ap.req("POST", f"/api/pr/requests/{rid}/status", {"status": "approved"})
    check("approver cannot approve: the PR number does", st == 400, msg(x))
    st, x = adm.req("POST", f"/api/pr/requests/{rid}/status", {"status": "approved"})
    check("nor can the super admin", st == 400, msg(x))
    st, x = ap.req("POST", f"/api/pr/requests/{rid}/status", {"status": "cancelled"})
    check("cancel without reason refused", st == 400)
    full_name_checks(adm, u, ap, ids)

    pa = Client(); pa.login("planner1")
    st, x = u.req("POST", f"/api/pr/requests/{rid}/tracking/pr", {"number": "2611-0012"})
    check("requester cannot enter a PR number (403)", st == 403)
    st, x = pa.req("POST", f"/api/pr/requests/{rid}/tracking/pr", {"number": "2611-0012"})
    check("PR admin types YYMM-XXXX, stored PRYYMM-XXXX", st == 200 and x["pr_number"] == "PR2611-0012"
          and x["pr_status"] == "approved" and x["pr_date"], (x.get("pr_number"), x.get("pr_status")))
    check("the PR number approves the request", x["status"] == "approved" and x["status_by"], x.get("status"))
    st, x = u.req("PUT", f"/api/pr/requests/{rid}", body)
    check("approved request locked for requester", st == 403)
    st, x = ap.req("PUT", f"/api/pr/requests/{rid}", {**body, "reason": "Mixer paddle spare (urgent)"})
    check("approver edits an approved request: it stays approved", st == 200 and x["status"] == "approved",
          msg(x) or x.get("status"))
    today = time.strftime("%Y-%m-%d")
    st, x = pa.req("POST", f"/api/pr/requests/{rid}/tracking/pr", {"number": "PR2611-0012", "date": "2020-01-01"})
    check("PR date is filled in on save (typed date ignored)", st == 200 and x["pr_date"] == today, x.get("pr_date"))
    st, x = pa.req("POST", f"/api/pr/requests/{rid}/tracking/pr", {"number": "PR2613-0001"})
    check("bad PR month refused", st == 400)
    st, x = pa.req("POST", f"/api/pr/requests/{rid}/tracking/pr", {"number": "PR2611-AB12"})
    check("letters in the PR number refused", st == 400, x)
    st, x = pa.req("POST", f"/api/pr/requests/{d2['id']}/tracking/pr", {"number": "PR2611-0012"})
    check("same PR number twice refused", st == 400)
    st, x = pa.req("POST", f"/api/pr/requests/{rid}/tracking/po", {"number": "2611-5678"})
    check("PR admin cannot set PO (403)", st == 403)

    po = Client(); po.login("tech2")
    prefix = next(c["po_prefix"] for c in m["companies"] if c["code"] == company)
    st, x = po.req("POST", f"/api/pr/requests/{rid}/tracking/po", {"number": "1234-5678"})
    check("PO number with a bad month refused", st == 400)
    st, x = po.req("POST", f"/api/pr/requests/{rid}/tracking/po", {"number": "2611-AB12"})
    check("letters in the PO number refused", st == 400)
    st, x = po.req("POST", f"/api/pr/requests/{rid}/tracking/po", {"number": f"{prefix}-PO2611-5678"})
    check("PO number typed in full accepted", st == 200 and x["po_number"] == f"{prefix}-PO2611-5678", x.get("po_number"))
    st, x = po.req("POST", f"/api/pr/requests/{rid}/tracking/po", {"number": "2611-5678", "status": "sent_to_supplier"})
    check("PO admin enters PO number with plant prefix", st == 200 and x["po_number"] == f"{prefix}-PO2611-5678",
          x.get("po_number"))
    st, x = po.req("POST", f"/api/pr/requests/{rid}/files/po", {"name": "po.pdf", "data": b64})
    check("PO admin attaches PO PDF", st == 200 and "po" in x["files"])
    st, x = po.req("PUT", f"/api/pr/suppliers/{sid}", {"company_name": "SMEC Engineering Co., Ltd."})
    check("PO admin edits supplier", st == 200)
    st, x = u.req("PUT", f"/api/pr/suppliers/{sid}", {"company_name": "nope"})
    check("requester cannot edit supplier (403)", st == 403)

    st, d3 = u.req("POST", "/api/pr/requests", {**body, "reason": "PR number rules",
                                                 "items": [{"description": "Gear", "quantity": "1", "unit_price": "500"}]})
    r3 = d3["id"]
    u.req("POST", f"/api/pr/requests/{r3}/files/quotation", {"name": "q.pdf", "data": b64})
    st, w = u.req("GET", "/api/pr/requests?stage=pr_wait")
    check("PR waiting: an open request with no PR number", r3 in [r["id"] for r in w["rows"]]
          and w["total"] == w["pr_waiting"], (w.get("total"), w.get("pr_waiting")))
    st, x = pa.req("POST", f"/api/pr/requests/{r3}/tracking/pr", {"number": "pr2611-0034"})
    st, w = u.req("GET", "/api/pr/requests?stage=po_wait")
    check("PO waiting: a PR number but no PO number", r3 in [r["id"] for r in w["rows"]]
          and w["total"] == w["po_waiting"], (w.get("total"), w.get("po_waiting")))
    check("PR number typed with PR prefix accepted; it approves the request",
          st == 200 and x["pr_number"] == "PR2611-0034" and x["status"] == "approved", (x.get("pr_number"), x.get("status")))
    st, x = pa.req("POST", f"/api/pr/requests/{r3}/tracking/pr", {"number": "2611-0034", "status": "pending_approval"})
    check("pending with a PR number refused", st == 400)
    st, x = pa.req("POST", f"/api/pr/requests/{r3}/tracking/pr", {"number": "", "status": "approved"})
    check("approved without a PR number refused", st == 400)
    st, x = adm.req("POST", f"/api/pr/requests/{r3}/status", {"status": "reopen"})
    check("reopen refused while the request has a PR number", st == 400, msg(x))
    st, x = ap.req("PUT", f"/api/pr/requests/{r3}", {**body, "reason": "PR number rules (edited)",
                                                    "items": [{"description": "Gear", "quantity": "1", "unit_price": "500"}]})
    check("editing an approved request with a PR number keeps it approved", st == 200 and x["status"] == "approved",
          x.get("status"))
    st, x = pa.req("POST", f"/api/pr/requests/{r3}/tracking/pr", {"number": ""})
    check("clearing the PR number sends the request back to waiting", st == 200 and x["status"] == "pending_approval"
          and x["pr_status"] == "pending_approval" and not x["pr_date"], (x.get("status"), x.get("pr_status"), x.get("pr_date")))
    st, x = pa.req("POST", f"/api/pr/requests/{r3}/tracking/pr", {"status": "cancelled", "cancel_reason": "wrong"})
    st, x = pa.req("POST", f"/api/pr/requests/{r3}/tracking/pr", {"number": "2611-0035"})
    check("a PR number on a cancelled request refused", st == 400, msg(x))
    st, x = ap.req("POST", f"/api/pr/requests/{r3}/status", {"status": "reopen"})
    check("reopen puts the request and its PR status back to waiting", st == 200
          and (x["status"], x["pr_status"]) == ("pending_approval", "pending_approval"), msg(x))
    st, x = pa.req("POST", f"/api/pr/requests/{r3}/tracking/pr", {"number": "2611-0035"})
    check("a reopened request takes a PR number", st == 200 and x["status"] == "approved", msg(x))
    adm.req("DELETE", f"/api/pr/requests/{r3}")    # keep the later counts as they were
    st, x = pa.req("POST", f"/api/pr/requests/{d2['id']}/tracking/pr", {"status": "cancelled", "cancel_reason": "duplicate"})
    check("cancelling PR number cancels the request", st == 200 and x["status"] == "cancelled", x.get("status"))

    st, ls = u.req("GET", "/api/pr/requests?q=bolt")
    check("search finds by item description", st == 200 and ls["total"] == 1, ls.get("total"))
    st, ls = u.req("GET", f"/api/pr/requests?status=approved&company={company}&sort=total&dir=asc")
    check("filter by status + company", st == 200 and ls["total"] == 1)
    check("list carries PO status counts", ls.get("po_counts") == {"sent_to_supplier": 1}, ls.get("po_counts"))
    check("list carries PR-approved and PO-issued counts", (ls.get("pr_approved"), ls.get("po_issued")) == (1, 1),
          (ls.get("pr_approved"), ls.get("po_issued")))
    check("PR/PO waiting counts (all have a PR number, the one with it has a PO)",
          (ls.get("pr_waiting"), ls.get("po_waiting")) == (0, 0), (ls.get("pr_waiting"), ls.get("po_waiting")))
    st, x = u.req("GET", "/api/pr/requests?has_po=1")
    check("filter: has a PO number", st == 200 and x["total"] == 1, x.get("total"))
    st, x = u.req("GET", "/api/pr/requests?pr_status=approved")
    check("filter: PR approved", st == 200 and x["total"] == 1, x.get("total"))
    st, ls = u.req("GET", "/api/pr/requests?po_status=sent_to_supplier")
    check("PO count matches PO status filter", st == 200 and ls["total"] == 1, ls.get("total"))
    st, sm = u.req("GET", "/api/pr/summary?year=2026")
    check("dashboard: cancelled not counted", st == 200 and sm["count"] == 1 and sm["total"] == "3318.06",
          (sm.get("count"), sm.get("total")))
    check("dashboard: monthly November", sm.get("month", [0] * 12)[10] == "3318.06")
    st, raw = u.req("GET", "/api/pr/export.csv", raw=True)
    check("CSV export", st == 200 and "ENG-" in raw.decode("utf-8-sig"))
    st, lg = u.req("GET", "/api/pr/log")
    check("activity log closed to requester", st == 403)
    st, lg = ap.req("GET", "/api/pr/log")
    check("approver reads activity log", st == 200 and lg["total"] >= 6, lg.get("total"))
    st, x = ap.req("DELETE", f"/api/pr/requests/{d2['id']}")
    check("approver cannot delete (super admin only)", st == 403)
    st, x = adm.req("DELETE", f"/api/pr/requests/{d2['id']}")
    check("super admin deletes", st == 200)
    import_form_checks(adm, u)
    st, x = adm.req("POST", f"/api/pr/users/{ids['tech1']}", {"pr_role": ""})
    st, _ = u.req("GET", "/api/pr/requests")
    check("role removed -> access gone at once", st == 403)
    password_checks(adm, ap, ids)


if __name__ == "__main__":
    main()
