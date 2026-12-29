"""Tests for versioned source files of any type, safe previews, and downloads (#737)."""

from __future__ import annotations

import hashlib
import io
import struct
import textwrap
import time
import zipfile
from email.message import EmailMessage
from pathlib import Path

from fastapi.testclient import TestClient

from exuvia.server import create_app, create_hub_app
from tests.test_render import Browser, chrome  # noqa: F401 - the fixture


def _make_pdf(pages: list[str]) -> bytes:
    """Build a minimal valid multi-page PDF with real BT/ET text streams."""
    objs: list[bytes] = []
    # 1: Catalog, 2: Pages, 3: Font
    page_ids = [4 + i * 2 for i in range(len(pages))]
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [ {kids} ] /Count {len(pages)} >>".encode())
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, text in enumerate(pages):
        pid = 4 + i * 2
        cid = pid + 1
        esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 72 720 Td ({esc}) Tj ET\n".encode("latin-1")
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 3 0 R >> >> "
            f"/MediaBox [0 0 612 792] /Contents {cid} 0 R >>".encode()
        )
        objs.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for idx, body in enumerate(objs, 1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode())
        out.extend(body)
        out.extend(b"\nendobj\n")
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode())
    out.extend(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode())
    return bytes(out)


def _make_xlsx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets>'
            '<sheet name="Summary" sheetId="1" r:id="rId1"/>'
            '<sheet name="Details" sheetId="2" r:id="rId2"/>'
            '</sheets></workbook>',
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Target="worksheets/sheet2.xml"/>'
            '</Relationships>',
        )
        zf.writestr(
            "xl/sharedStrings.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<si><t>Metric</t></si><si><t>Value</t></si><si><t>Revenue</t></si>'
            '</sst>',
        )
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
            '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>42500</v></c></row>'
            '</sheetData></worksheet>',
        )
        zf.writestr(
            "xl/worksheets/sheet2.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            '<row r="1"><c r="A1" t="inlineStr"><is><t>Note</t></is></c></row>'
            '<row r="3"><c r="B3" t="inlineStr"><is><t>TargetCell</t></is></c></row>'
            '</sheetData></worksheet>',
        )
    return buf.getvalue()


def _make_docx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
            '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Audit Report</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>Finding 42 verified against raw ledger.</w:t></w:r></w:p>'
            '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Item</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>Status</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
            '</w:body></w:document>',
        )
    return buf.getvalue()


def _make_pptx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, (title, body) in enumerate([
            ("Q1 Overview", "Key highlights"),
            ("Unit Economics", "Margin expanded by 4%"),
            ("Risks", "Supply chain watch"),
        ], 1):
            zf.writestr(
                f"ppt/slides/slide{i}.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                '<p:cSld><p:spTree>'
                '<p:sp><p:nvSpPr><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
                f'<p:txBody><a:p><a:r><a:t>{title}</a:t></a:r></a:p></p:txBody></p:sp>'
                '<p:sp><p:nvSpPr><p:nvPr/></p:nvSpPr>'
                f'<p:txBody><a:p><a:r><a:t>{body}</a:t></a:r></a:p></p:txBody></p:sp>'
                '</p:spTree></p:cSld></p:sld>',
            )
    return buf.getvalue()


def _make_eml(att_bytes: bytes) -> bytes:
    msg = EmailMessage()
    msg["From"] = "analyst@example.com"
    msg["To"] = "reviewer@example.com"
    msg["Subject"] = "Quarterly Evidence Package"
    msg.set_content("Please inspect the attached evidence file.")
    msg.add_alternative("<html><body><script>alert(1)</script><p>Safe text</p></body></html>", subtype="html")
    msg.add_attachment(att_bytes, maintype="text", subtype="csv", filename="evidence.csv")
    return msg.as_bytes()


def _make_minimal_msg(subject: str, body: str, att_name: str, att_bytes: bytes) -> bytes:
    """Build a valid minimal OLE2/CFB Outlook .msg binary with one attachment."""
    sec_size = 512
    # Streams (each stored in full sectors >= 4096 cutoff? Set mini_cutoff = 0 so every stream uses regular FAT!)
    streams = [
        ("__substg1.0_0037001F", subject.encode("utf-16-le")),
        ("__substg1.0_1000001F", body.encode("utf-16-le")),
        ("__substg1.0_0C1A001F", "sender@example.com".encode("utf-16-le")),
        ("__substg1.0_3707001F", att_name.encode("utf-16-le")),
        ("__substg1.0_37010102", att_bytes),
    ]
    # Sector layout:
    # 0: FAT sector
    # 1..2: Directory sectors (8 entries max -> 2 sectors = 1024 bytes)
    # 3..: Stream sectors
    fat = [0xFFFFFFFF] * 128
    fat[0] = 0xFFFFFFFD  # FATSECT
    fat[1] = 2
    fat[2] = 0xFFFFFFFE  # ENDOFCHAIN for directory

    next_sec = 3
    stream_meta: list[tuple[str, int, int]] = []
    stream_sectors: list[bytes] = []
    for name, data in streams:
        start = next_sec
        nsecs = max(1, (len(data) + sec_size - 1) // sec_size)
        for i in range(nsecs):
            chunk = data[i * sec_size:(i + 1) * sec_size].ljust(sec_size, b"\x00")
            stream_sectors.append(chunk)
            fat[next_sec] = (next_sec + 1) if i + 1 < nsecs else 0xFFFFFFFE
            next_sec += 1
        stream_meta.append((name, start, len(data)))

    def dir_entry(name: str, obj_type: int, left: int, right: int, child: int, start: int, size: int) -> bytes:
        nbytes = (name + "\x00").encode("utf-16-le") if name else b""
        buf = bytearray(128)
        buf[:len(nbytes)] = nbytes
        struct.pack_into("<H", buf, 64, len(nbytes))
        buf[66] = obj_type
        buf[67] = 1  # black
        struct.pack_into("<III", buf, 68, left, right, child)
        struct.pack_into("<I", buf, 116, start)
        struct.pack_into("<Q", buf, 120, size)
        return bytes(buf)

    NO = 0xFFFFFFFF
    # Directory entries:
    # 0: Root Entry (child=1)
    # 1: __substg1.0_0037001F (left=2, right=3)
    # 2: __substg1.0_1000001F (left=4, right=NO)
    # 3: __attach_version1.0_#00000000 (type=1 storage, child=5)
    # 4: __substg1.0_0C1A001F
    # 5: __substg1.0_3707001F (right=6)
    # 6: __substg1.0_37010102
    entries = [
        dir_entry("Root Entry", 5, NO, NO, 1, 0xFFFFFFFE, 0),
        dir_entry(stream_meta[0][0], 2, 2, 3, NO, stream_meta[0][1], stream_meta[0][2]),
        dir_entry(stream_meta[1][0], 2, 4, NO, NO, stream_meta[1][1], stream_meta[1][2]),
        dir_entry("__attach_version1.0_#00000000", 1, NO, NO, 5, 0, 0),
        dir_entry(stream_meta[2][0], 2, NO, NO, NO, stream_meta[2][1], stream_meta[2][2]),
        dir_entry(stream_meta[3][0], 2, NO, 6, NO, stream_meta[3][1], stream_meta[3][2]),
        dir_entry(stream_meta[4][0], 2, NO, NO, NO, stream_meta[4][1], stream_meta[4][2]),
        bytes(128),
    ]
    dir_bytes = b"".join(entries)

    header = bytearray(512)
    header[0:8] = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    struct.pack_into("<H", header, 24, 0x003E)  # minor
    struct.pack_into("<H", header, 26, 0x0003)  # major v3
    struct.pack_into("<H", header, 28, 0xFFFE)  # little-endian
    struct.pack_into("<H", header, 30, 9)       # sector shift 512
    struct.pack_into("<H", header, 32, 6)       # mini sector shift 64
    struct.pack_into("<I", header, 44, 1)       # 1 FAT sector
    struct.pack_into("<I", header, 48, 1)       # first dir sector = 1
    struct.pack_into("<I", header, 56, 0)       # mini_cutoff = 0 (all in regular FAT)
    struct.pack_into("<I", header, 60, 0xFFFFFFFE)
    struct.pack_into("<I", header, 64, 0)
    struct.pack_into("<I", header, 68, 0xFFFFFFFE)
    struct.pack_into("<I", header, 72, 0)
    difat = [0] + [0xFFFFFFFF] * 108
    struct.pack_into("<109I", header, 76, *difat)

    fat_bytes = struct.pack("<128I", *fat)
    return bytes(header) + fat_bytes + dir_bytes + b"".join(stream_sectors)


def _wait_fresh(client: TestClient, prefix: str = "/api", headers: dict[str, str] | None = None) -> None:
    deadline = time.time() + 10.0
    while time.time() < deadline:
        nodes = client.get(f"{prefix}/project", headers=headers or {}).json()["nodes"]
        if all(n.get("state") == "fresh" for n in nodes):
            return
        time.sleep(0.05)


def test_source_files_all_formats_roundtrip_and_versioning(tmp_path: Path):
    # Prepare tricky raw bytes:
    # 1. CSV with preamble lines, duplicate headers, Windows CRLF and UTF-8 BOM.
    raw_csv = b"\xef\xbb\xbf# Exported by Legacy ERP\r\n# Period: Q1\r\nid,amount,amount\r\n1,100,105\r\n2,200,210\r\n"
    # 2. Unknown binary format with all byte values 0..255.
    raw_bin = bytes(range(256)) + b"\xde\xad\xbe\xef"
    raw_pdf = _make_pdf(["Page one intro", "Page two details", "Page three critical finding 42"])
    raw_xlsx = _make_xlsx()
    raw_docx = _make_docx()
    raw_pptx = _make_pptx()
    att_csv = b"k,v\nalpha,1\n"
    raw_eml = _make_eml(att_csv)
    raw_msg = _make_minimal_msg("Outlook Subject", "Hello from MSG body", "nested.txt", b"MSG attachment bytes")
    raw_svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script><circle r="5"/></svg>'
    bad_pdf = b"%PDF-1.4\nnot actually valid"

    # Stage fixture files in tmp_path/inputs so a Python node can attach them.
    inp = tmp_path / "inputs"
    inp.mkdir()
    fixtures = {
        "erp.csv": raw_csv,
        "blob.custombin": raw_bin,
        "report.pdf": raw_pdf,
        "model.xlsx": raw_xlsx,
        "audit.docx": raw_docx,
        "deck.pptx": raw_pptx,
        "mail.eml": raw_eml,
        "outlook.msg": raw_msg,
        "icon.svg": raw_svg,
        "broken.pdf": bad_pdf,
    }
    for fn, raw in fixtures.items():
        (inp / fn).write_bytes(raw)

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "nodes").mkdir()
    (proj / "nodes" / "evidence.py").write_text(
        textwrap.dedent(f"""
        from pathlib import Path
        import pandas as pd
        import exuvia

        @exuvia.node
        def evidence():
            base = Path({str(inp)!r})
            rows = []
            for name in {list(fixtures)!r}:
                ref = exuvia.attach_file(base / name, source_key=name)
                rows.append({{"source_key": name, "source_id": ref.id, "filename": ref.filename, "size": ref.size}})
            return pd.DataFrame(rows)
        """),
        encoding="utf-8",
    )
    (proj / "nodes" / "secret_docs.py").write_text(
        textwrap.dedent("""
        import exuvia

        @exuvia.node
        def secret_docs():
            return exuvia.attach_file(b"top secret", filename="secret.txt")
        """),
        encoding="utf-8",
    )

    with TestClient(create_app(proj)) as client:
        assert client.post("/api/nodes/evidence/run", json={}).status_code == 200
        assert client.post("/api/nodes/secret_docs/run", json={}).status_code == 200
        _wait_fresh(client)

        # Create a view that reads ONLY evidence (not secret_docs).
        assert client.put(
            "/api/views/audit",
            json={"title": "Audit", "reads": ["evidence"]},
        ).status_code == 200
        assert client.put(
            "/api/views/audit/files/App.tsx",
            json={"source": "export default function App() { return <div>Audit</div>; }\n"},
        ).status_code == 200

        data = client.get("/api/views/audit/data/evidence").json()
        cols = [c["name"] for c in data["columns"]]
        by_key = {dict(zip(cols, row, strict=True))["source_key"]: dict(zip(cols, row, strict=True))["source_id"] for row in data["rows"]}

        # 1. Byte-for-byte round-trip for CSV with preamble & duplicate headers + unknown binary!
        for fname in ("erp.csv", "blob.custombin", "report.pdf", "model.xlsx", "audit.docx", "deck.pptx", "mail.eml", "outlook.msg"):
            fid = by_key[fname]
            meta = client.get(f"/api/views/audit/source-files/{fid}").json()
            assert meta["filename"] == fname
            assert meta["size"] == len(fixtures[fname])
            assert meta["sha256"] == hashlib.sha256(fixtures[fname]).hexdigest()

            dl = client.get(f"/api/views/audit/source-files/{fid}/download")
            assert dl.status_code == 200
            assert dl.content == fixtures[fname]
            assert dl.headers.get("x-content-type-options") == "nosniff"
            assert fname in dl.headers.get("content-disposition", "")

        # 2. CSV preview preserves preamble & duplicate headers!
        p_csv = client.get(f"/api/views/audit/source-files/{by_key['erp.csv']}/preview").json()["preview"]
        assert p_csv["kind"] == "spreadsheet"
        assert p_csv["sheets"][0]["rows"][0][0] == "# Exported by Legacy ERP"
        assert p_csv["sheets"][0]["rows"][2] == ["id", "amount", "amount"]

        # 3. Unknown binary -> fallback preview with download still intact!
        p_bin = client.get(f"/api/views/audit/source-files/{by_key['blob.custombin']}/preview").json()["preview"]
        assert p_bin["kind"] == "fallback"

        # 4. PDF preview extracts page 3 text AND never modifies original bytes!
        p_pdf = client.get(f"/api/views/audit/source-files/{by_key['report.pdf']}/preview").json()["preview"]
        assert p_pdf["kind"] == "pdf"
        assert p_pdf["page_count"] == 3
        assert "critical finding 42" in p_pdf["pages"][2]["text"]
        assert client.get(f"/api/views/audit/source-files/{by_key['report.pdf']}/download").content == raw_pdf

        # 5. XLSX preview extracts both sheets & cell B3!
        p_xlsx = client.get(f"/api/views/audit/source-files/{by_key['model.xlsx']}/preview").json()["preview"]
        assert p_xlsx["kind"] == "spreadsheet"
        assert [s["name"] for s in p_xlsx["sheets"]] == ["Summary", "Details"]
        assert p_xlsx["sheets"][0]["rows"][1] == ["Revenue", "42500"]
        assert p_xlsx["sheets"][1]["rows"][2][1] == "TargetCell"

        # 6. DOCX preview extracts heading, paragraph, and table!
        p_docx = client.get(f"/api/views/audit/source-files/{by_key['audit.docx']}/preview").json()["preview"]
        assert p_docx["kind"] == "word"
        assert p_docx["headings"][0]["text"] == "Audit Report"
        assert any("Finding 42" in b.get("text", "") for b in p_docx["blocks"])
        assert any(b["type"] == "table" for b in p_docx["blocks"])

        # 7. PPTX preview extracts 3 slides in order!
        p_pptx = client.get(f"/api/views/audit/source-files/{by_key['deck.pptx']}/preview").json()["preview"]
        assert p_pptx["kind"] == "presentation"
        assert p_pptx["slide_count"] == 3
        assert p_pptx["slides"][1]["title"] == "Unit Economics"
        assert "Margin expanded by 4%" in p_pptx["slides"][1]["blocks"]

        # 8. EML preview extracts headers, safe body (no script!), and nested attachment preview + byte-for-byte download!
        p_eml = client.get(f"/api/views/audit/source-files/{by_key['mail.eml']}/preview").json()["preview"]
        assert p_eml["kind"] == "email"
        assert p_eml["headers"]["subject"] == "Quarterly Evidence Package"
        assert "<script>" not in p_eml["body"]
        assert len(p_eml["attachments"]) == 1
        att_id = p_eml["attachments"][0]["id"]
        att_prev = client.get(f"/api/views/audit/source-files/{by_key['mail.eml']}/attachments/{att_id}/preview").json()
        assert att_prev["preview"]["kind"] == "spreadsheet"
        att_dl = client.get(f"/api/views/audit/source-files/{by_key['mail.eml']}/attachments/{att_id}/download")
        assert att_dl.status_code == 200
        assert att_dl.content == att_csv

        # 9. Outlook MSG preview extracts subject, body, and nested attachment byte-for-byte!
        p_msg = client.get(f"/api/views/audit/source-files/{by_key['outlook.msg']}/preview").json()["preview"]
        assert p_msg["kind"] == "email"
        assert p_msg["format"] == "msg"
        assert p_msg["headers"]["subject"] == "Outlook Subject"
        assert "Hello from MSG body" in p_msg["body"]
        assert len(p_msg["attachments"]) == 1
        msg_att_id = p_msg["attachments"][0]["id"]
        msg_att_dl = client.get(f"/api/views/audit/source-files/{by_key['outlook.msg']}/attachments/{msg_att_id}/download")
        assert msg_att_dl.status_code == 200
        assert msg_att_dl.content == b"MSG attachment bytes"

        # 10. SVG is NEVER returned as active image (returns safe text source instead).
        p_svg = client.get(f"/api/views/audit/source-files/{by_key['icon.svg']}/preview").json()["preview"]
        assert p_svg["kind"] == "text"

        # 11. View CANNOT access source files from secret_docs (not in view.reads)!
        secret_id = client.get("/api/nodes/secret_docs/data").json()["value"]["id"]
        assert client.get(f"/api/source-files/{secret_id}").status_code == 200
        assert client.get(f"/api/views/audit/source-files/{secret_id}").status_code == 403
        assert client.get(f"/api/views/audit/source-files/{secret_id}/download").status_code == 403

        # 12. Missing version -> 404 (never silently substitutes latest).
        assert client.get("/api/views/audit/source-files/exf_0000000000000000").status_code == 404

        # 13. Replaced version: update erp.csv, re-run evidence -> old ID STILL resolves to v1 bytes, new ID resolves to v2!
        v1_id = by_key["erp.csv"]
        v2_csv = b"id,amount\n99,999\n"
        (inp / "erp.csv").write_bytes(v2_csv)
        assert client.post("/api/nodes/evidence/run", json={"force": True}).status_code == 200
        _wait_fresh(client)
        data2 = client.get("/api/views/audit/data/evidence").json()
        by_key2 = {dict(zip(cols, row, strict=True))["source_key"]: dict(zip(cols, row, strict=True))["source_id"] for row in data2["rows"]}
        v2_id = by_key2["erp.csv"]
        assert v2_id != v1_id
        assert client.get(f"/api/views/audit/source-files/{v1_id}/download").content == raw_csv
        assert client.get(f"/api/views/audit/source-files/{v2_id}/download").content == v2_csv

        # 14. Expire superseded runs via retention (#742) -> v1 returns 410 Gone (never substitutes v2!), v2 still 200!
        r = client.post(
            "/api/storage/retention/apply",
            json={"policy": {"keep_versions": 1, "max_age_days": None}},
        )
        assert r.status_code == 200, r.text
        assert client.get(f"/api/views/audit/source-files/{v1_id}").status_code == 410
        assert client.get(f"/api/views/audit/source-files/{v1_id}/download").status_code == 410
        assert client.get(f"/api/views/audit/source-files/{v2_id}/download").content == v2_csv


def test_push_publisher_source_files_and_app_reader_scoping(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.delenv("EXUVIA_API_TOKEN", raising=False)
    monkeypatch.setenv("EXUVIA_ADMINS", "alice")
    alice = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
    bob = {"X-Forwarded-User": "bob", "X-Forwarded-Email": "bob@example.com"}

    with TestClient(create_hub_app(tmp_path)) as client:
        for h in (alice, bob):
            assert client.get("/api/me", headers=h).status_code == 200
        pid = client.post("/api/projects", json={"name": "fileshub"}, headers=alice).json()["id"]
        assert client.patch(f"/api/projects/{pid}/sharing", json={"general": "private"}, headers=alice).status_code == 200

        assert client.put(
            f"/p/{pid}/api/nodes/raw_docs",
            json={"source": "import exuvia\n\n@exuvia.node(push=True)\ndef raw_docs():\n    ...\n"},
            headers=alice,
        ).status_code == 200
        assert client.put(
            f"/p/{pid}/api/nodes/other_docs",
            json={"source": "import exuvia\n\n@exuvia.node(push=True)\ndef other_docs():\n    ...\n"},
            headers=alice,
        ).status_code == 200

        # Create a scoped publisher token ONLY for raw_docs (#740).
        tok = client.post(
            f"/api/projects/{pid}/publishers",
            json={"kind": "token", "name": "Doc Bot", "nodes": ["raw_docs"]},
            headers=alice,
        ).json()["token"]
        pub_hdr = {"Authorization": f"Bearer {tok}"}

        raw_bytes = b"\x00\x01\x02arbitrary-binary-v1"
        # Publisher CAN upload to raw_docs and CANNOT upload to other_docs!
        assert client.post(
            f"/p/{pid}/api/nodes/other_docs/files?filename=x.bin",
            content=raw_bytes,
            headers={**pub_hdr, "Content-Type": "application/octet-stream"},
        ).status_code == 403

        r1 = client.post(
            f"/p/{pid}/api/nodes/raw_docs/files?filename=doc_v1.bin&source_key=doc-1",
            content=raw_bytes,
            headers={**pub_hdr, "Content-Type": "application/octet-stream"},
        )
        assert r1.status_code == 201, r1.text
        fid_v1 = r1.json()["file"]["id"]

        # Create a view and grant bob app-scoped access (#739).
        assert client.put(
            f"/p/{pid}/api/views/viewer",
            json={"title": "Viewer", "reads": ["raw_docs"]},
            headers=alice,
        ).status_code == 200
        assert client.put(
            f"/p/{pid}/api/views/viewer/files/App.tsx",
            json={"source": "export default function App() { return <div>Viewer</div>; }\n"},
            headers=alice,
        ).status_code == 200
        bob_uid = client.get("/api/me", headers=bob).json()["user"]["uid"]
        assert client.post(
            f"/api/projects/{pid}/apps/viewer/access/grants",
            json={"kind": "user", "user": bob_uid, "reads": ["raw_docs"]},
            headers=alice,
        ).status_code == 201

        # Bob can download v1 while it is the current approved output.
        dl = client.get(f"/p/{pid}/api/views/viewer/source-files/{fid_v1}/download", headers=bob)
        assert dl.status_code == 200
        assert dl.content == raw_bytes

        # Publisher pushes v2: bob can read v2, and is blocked (403) from superseded v1!
        raw_v2 = b"\x00\x01\x02arbitrary-binary-v2"
        r2 = client.post(
            f"/p/{pid}/api/nodes/raw_docs/files?filename=doc_v2.bin&source_key=doc-1",
            content=raw_v2,
            headers={**pub_hdr, "Content-Type": "application/octet-stream"},
        )
        assert r2.status_code == 201
        fid_v2 = r2.json()["file"]["id"]
        assert client.get(f"/p/{pid}/api/views/viewer/source-files/{fid_v2}/download", headers=bob).content == raw_v2
        assert client.get(f"/p/{pid}/api/views/viewer/source-files/{fid_v1}/download", headers=bob).status_code == 403

        # Whereas owner alice can still download v1 by its exact versioned ID.
        assert client.get(f"/p/{pid}/api/views/viewer/source-files/{fid_v1}/download", headers=alice).content == raw_bytes


def _build_pdf_from_objects(objs: list[bytes]) -> bytes:
    """Assemble a spec-valid PDF 1.4 byte stream with xref table and trailer."""
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for idx, body in enumerate(objs, 1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    return bytes(out)


def _assert_no_control_chars(text: str) -> None:
    """Assert that text contains no C0/C1 control characters outside \\n, \\r, \\t."""
    bad = [ch for ch in text if (ord(ch) < 32 and ch not in "\n\r\t") or 0x7F <= ord(ch) <= 0x9F]
    assert not bad, f"unexpected control characters in extracted text: {bad!r} ({text!r})"


def test_pdf_stream_boundaries_and_ordered_filter_chains():
    """#754: PDF preview handles streams without a newline before endstream,
    direct and indirect /Length, ordered filter chains (ASCII85+Flate,
    ASCIIHex+Flate, RunLength), and ReportLab default PDFs."""
    import base64
    import zlib

    from exuvia.source_files import _preview_pdf

    # 1. Actual two-page PDF generated by ReportLab 5.2.0 with default settings
    # (pageCompression=1, useA85=True, invariant=1): /Filter [/ASCII85Decode /FlateDecode]
    # and no newline before `endstream`.
    reportlab_default_pdf = base64.b64decode(
        "JVBERi0xLjMKJZOMi54gUmVwb3J0TGFiIEdlbmVyYXRlZCBQREYgZG9jdW1lbnQgKG9wZW5zb3VyY2Up"
        "CjEgMCBvYmoKPDwKL0YxIDIgMCBSCj4+CmVuZG9iagoyIDAgb2JqCjw8Ci9CYXNlRm9udCAvSGVsdmV0"
        "aWNhIC9FbmNvZGluZyAvV2luQW5zaUVuY29kaW5nIC9OYW1lIC9GMSAvU3VidHlwZSAvVHlwZTEgL1R5"
        "cGUgL0ZvbnQKPj4KZW5kb2JqCjMgMCBvYmoKPDwKL0NvbnRlbnRzIDggMCBSIC9NZWRpYUJveCBbIDAg"
        "MCA1OTUuMjc1NiA4NDEuODg5OCBdIC9QYXJlbnQgNyAwIFIgL1Jlc291cmNlcyA8PAovRm9udCAxIDAg"
        "UiAvUHJvY1NldCBbIC9QREYgL1RleHQgL0ltYWdlQiAvSW1hZ2VDIC9JbWFnZUkgXQo+PiAvUm90YXRl"
        "IDAgL1RyYW5zIDw8Cgo+PiAKICAvVHlwZSAvUGFnZQo+PgplbmRvYmoKNCAwIG9iago8PAovQ29udGVu"
        "dHMgOSAwIFIgL01lZGlhQm94IFsgMCAwIDU5NS4yNzU2IDg0MS44ODk4IF0gL1BhcmVudCA3IDAgUiAv"
        "UmVzb3VyY2VzIDw8Ci9Gb250IDEgMCBSIC9Qcm9jU2V0IFsgL1BERiAvVGV4dCAvSW1hZ2VCIC9JbWFn"
        "ZUMgL0ltYWdlSSBdCj4+IC9Sb3RhdGUgMCAvVHJhbnMgPDwKCj4+IAogIC9UeXBlIC9QYWdlCj4+CmVu"
        "ZG9iago1IDAgb2JqCjw8Ci9QYWdlTW9kZSAvVXNlTm9uZSAvUGFnZXMgNyAwIFIgL1R5cGUgL0NhdGFs"
        "b2cKPj4KZW5kb2JqCjYgMCBvYmoKPDwKL0F1dGhvciAoYW5vbnltb3VzKSAvQ3JlYXRpb25EYXRlIChE"
        "OjIwMDAwMTAxMDAwMDAwKzAwJzAwJykgL0NyZWF0b3IgKGFub255bW91cykgL0tleXdvcmRzICgpIC9N"
        "b2REYXRlIChEOjIwMDAwMTAxMDAwMDAwKzAwJzAwJykgL1Byb2R1Y2VyIChSZXBvcnRMYWIgUERGIExp"
        "YnJhcnkgLSBcKG9wZW5zb3VyY2VcKSkgCiAgL1N1YmplY3QgKHVuc3BlY2lmaWVkKSAvVGl0bGUgKHVu"
        "dGl0bGVkKSAvVHJhcHBlZCAvRmFsc2UKPj4KZW5kb2JqCjcgMCBvYmoKPDwKL0NvdW50IDIgL0tpZHMg"
        "WyAzIDAgUiA0IDAgUiBdIC9UeXBlIC9QYWdlcwo+PgplbmRvYmoKOCAwIG9iago8PAovRmlsdGVyIFsg"
        "L0FTQ0lJODVEZWNvZGUgL0ZsYXRlRGVjb2RlIF0gL0xlbmd0aCAxMDAKPj4Kc3RyZWFtCkdhcFFoMEU9"
        "RiwwVVxIM1RccE5ZVF5RS2s/dGM+SVAsO1cjVTFeMjNpaFBFTV8/Q1c0S0lTaTg8QTY/YzpeRzBDZC1y"
        "XF0vTG5xOy9fPHItYVxpRGwhXCUrLCFXXllJJmpjfj5lbmRzdHJlYW0KZW5kb2JqCjkgMCBvYmoKPDwK"
        "L0ZpbHRlciBbIC9BU0NJSTg1RGVjb2RlIC9GbGF0ZURlY29kZSBdIC9MZW5ndGggMTEwCj4+CnN0cmVh"
        "bQpHYXBRaDBFPUYsMFVcSDNUXHBOWVReUUtrP3RjPklQLDtXI1UxXjIzaWhQRU1fP0NXNEtJU2k4PEE2"
        "P2M6XkcwQ2NqMzhyYiJUdVA5aTM8MC8xc1trOlhyRE1hXGlEbCFia0toIVdbYE0nY2R+PmVuZHN0cmVh"
        "bQplbmRvYmoKeHJlZgowIDEwCjAwMDAwMDAwMDAgNjU1MzUgZiAKMDAwMDAwMDA2MSAwMDAwMCBuIAow"
        "MDAwMDAwMDkyIDAwMDAwIG4gCjAwMDAwMDAxOTkgMDAwMDAgbiAKMDAwMDAwMDQwMiAwMDAwMCBuIAow"
        "MDAwMDAwNjA1IDAwMDAwIG4gCjAwMDAwMDA2NzMgMDAwMDAgbiAKMDAwMDAwMDkzNCAwMDAwMCBuIAow"
        "MDAwMDAwOTk5IDAwMDAwIG4gCjAwMDAwMDExODkgMDAwMDAgbiAKdHJhaWxlcgo8PAovSUQgCls8MWMx"
        "NzgxOThmYmRmYTUxYjI1OTk1ZDg5ZDQxMDIwNDM+PDFjMTc4MTk4ZmJkZmE1MWIyNTk5NWQ4OWQ0MTAy"
        "MDQzPl0KJSBSZXBvcnRMYWIgZ2VuZXJhdGVkIFBERiBkb2N1bWVudCAtLSBkaWdlc3QgKG9wZW5zb3Vy"
        "Y2UpCgovSW5mbyA2IDAgUgovUm9vdCA1IDAgUgovU2l6ZSAxMAo+PgpzdGFydHhyZWYKMTM4OQolJUVP"
        "Rgo="
    )
    rl_res = _preview_pdf(reportlab_default_pdf)
    assert rl_res["page_count"] == 2
    assert "Overview" in rl_res["pages"][0]["text"]
    assert "Verified passage" in rl_res["pages"][1]["text"]

    # Helper to construct a spec-valid 1-page PDF with arbitrary stream header, payload, and endstream spacing.
    def _one_page_pdf(filter_decl: bytes, payload: bytes, *, trailing_nl: bool = False, indirect_length: bool = False) -> bytes:
        len_decl = b"/Length 6 0 R" if indirect_length else f"/Length {len(payload)}".encode("ascii")
        sep = b"\n" if trailing_nl else b""
        objs = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 5 0 R >> >> /MediaBox [0 0 612 792] /Contents 4 0 R >>",
            b"<< " + filter_decl + b" " + len_decl + b" >>\nstream\n" + payload + sep + b"endstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        ]
        if indirect_length:
            objs.append(f"{len(payload)}".encode("ascii"))
        return _build_pdf_from_objects(objs)

    stream_plain = b"BT /F1 12 Tf (Verified passage) Tj ET"
    flated = zlib.compress(stream_plain)

    # 2. Flate-only without trailing newline before endstream (direct and indirect /Length)
    for ind in (False, True):
        res = _preview_pdf(_one_page_pdf(b"/Filter /FlateDecode", flated, trailing_nl=False, indirect_length=ind))
        assert res["pages"][0]["text"] == "Verified passage"

    # 3. Ordered filter chain: ASCII85Decode then FlateDecode (with whitespace & ~> marker)
    a85_payload = base64.a85encode(flated, wrapcol=20) + b"~>"
    res_a85 = _preview_pdf(_one_page_pdf(b"/Filter [/ASCII85Decode /FlateDecode]", a85_payload, trailing_nl=False))
    assert res_a85["pages"][0]["text"] == "Verified passage"

    # 4. Ordered filter chain: ASCIIHexDecode then FlateDecode
    hex_payload = flated.hex().upper().encode("ascii") + b">"
    res_hex = _preview_pdf(_one_page_pdf(b"/Filter [/ASCIIHexDecode /FlateDecode]", hex_payload, trailing_nl=False))
    assert res_hex["pages"][0]["text"] == "Verified passage"

    # 5. RunLengthDecode stream
    rl_payload = bytes([len(stream_plain) - 1]) + stream_plain + bytes([128])
    res_rl = _preview_pdf(_one_page_pdf(b"/Filter /RunLengthDecode", rl_payload, trailing_nl=True))
    assert res_rl["pages"][0]["text"] == "Verified passage"


def test_pdf_preview_chrome_printed(chrome):  # noqa: F811
    """#850, #896: Real Chrome-printed PDFs (Type0 Identity-H fonts with /ToUnicode CMaps)
    extract readable text with 100% word recall and zero control characters.
    Uses the shared CDP Chrome fixture so Windows shutdown does not hang on --print-to-pdf."""
    import base64
    import re
    from urllib.parse import quote

    from exuvia import render
    from exuvia.source_files import extract_preview

    html = (
        "<!doctype html><html><body>"
        "<h1>Quarterly report</h1>"
        "<p>Revenue rose 12% across North America and Europe in the third quarter.</p>"
        "</body></html>"
    )
    with Browser(chrome) as b:
        page = render._Page(b, 800, 600, 1)
        page.cmd("Page.navigate", {"url": f"data:text/html;charset=utf-8,{quote(html)}"})
        deadline = time.monotonic() + 30.0
        while not page.eval("document.readyState === 'complete' && (document.body?.innerText || '').includes('Quarterly')"):
            assert time.monotonic() < deadline, "page did not finish loading before printToPDF"
            time.sleep(0.02)
        raw = base64.b64decode(page.cmd("Page.printToPDF", {})["data"])

    preview = extract_preview(raw, "quarterly.pdf", "application/pdf")
    assert preview["kind"] == "pdf"
    assert preview["page_count"] == 1
    text = preview["pages"][0]["text"]
    _assert_no_control_chars(text)
    assert not preview["pages"][0].get("unreadable")

    expected_words = {"quarterly", "report", "revenue", "rose", "across", "north", "america", "europe", "third", "quarter"}
    extracted_words = set(re.findall(r"[a-z]{4,}", text.lower()))
    assert expected_words <= extracted_words, f"missing words: {expected_words - extracted_words} in {text!r}"
    assert "12%" in text


def test_pdf_preview_latex_tj_kerning_spacing():
    """#850: LaTeX-style TJ arrays use negative kerning offsets for word spaces;
    extracted text must preserve spaces between words instead of running them together."""
    from exuvia.source_files import extract_preview

    stream = (
        b"BT /F1 12 Tf 72 720 Td "
        b"[(Provided) -333 (proper) -333 (attribution) -333 (is) -333 (provided,) "
        b"-333 (Google) -333 (hereby) -333 (grants) -333 (permission)] TJ ET"
    )
    raw = _build_pdf_from_objects([
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 5 0 R >> >> /MediaBox [0 0 612 792] /Contents 4 0 R >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ])
    preview = extract_preview(raw, "paper.pdf", "application/pdf")
    assert preview["kind"] == "pdf"
    text = preview["pages"][0]["text"]
    _assert_no_control_chars(text)
    assert "Provided proper attribution is provided, Google hereby grants permission" in text
    assert "Providedproperattribution" not in text


def test_pdf_preview_type0_tounicode_cmap():
    """#850: Type0 / Identity-H fonts with a /ToUnicode CMap decode 2-byte glyph IDs
    into readable Unicode text rather than raw latin-1 glyph bytes."""
    from exuvia.source_files import extract_preview

    tounicode = (
        b"/CIDInit /ProcSet findresource begin\n"
        b"12 dict begin\n"
        b"begincmap\n"
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        b"/CMapName /Adobe-Identity-UCS def\n"
        b"/CMapType 2 def\n"
        b"1 begincodespacerange\n"
        b"<0000> <FFFF>\n"
        b"endcodespacerange\n"
        b"14 beginbfchar\n"
        b"<0001> <0051>\n"  # Q
        b"<0002> <0075>\n"  # u
        b"<0003> <0061>\n"  # a
        b"<0004> <0072>\n"  # r
        b"<0005> <0074>\n"  # t
        b"<0006> <0065>\n"  # e
        b"<0007> <006C>\n"  # l
        b"<0008> <0079>\n"  # y
        b"<0009> <0020>\n"  # space
        b"<000A> <0070>\n"  # p
        b"<000B> <006F>\n"  # o
        b"<000C> <20AC>\n"  # €
        b"<000D> <0031>\n"  # 1
        b"<000E> <0032>\n"  # 2
        b"endbfchar\n"
        b"endcmap\n"
        b"CMapName currentdict /CMap defineresource pop\n"
        b"end\n"
        b"end"
    )
    # "Quarterly report €12"
    hex_glyphs = (
        b"<0001000200030004000500060004000700080009"
        b"00040006000A000B000400050009000C000D000E>"
    )
    stream = b"BT /F1 12 Tf 72 720 Td " + hex_glyphs + b" Tj ET"
    raw = _build_pdf_from_objects([
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 5 0 R >> >> /MediaBox [0 0 612 792] /Contents 4 0 R >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type0 /BaseFont /SubsetSans /Encoding /Identity-H /DescendantFonts [6 0 R] /ToUnicode 7 0 R >>",
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /SubsetSans /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> >>",
        f"<< /Length {len(tounicode)} >>\nstream\n".encode("ascii") + tounicode + b"\nendstream",
    ])
    preview = extract_preview(raw, "type0.pdf", "application/pdf")
    assert preview["kind"] == "pdf"
    text = preview["pages"][0]["text"]
    _assert_no_control_chars(text)
    assert text == "Quarterly report €12"
    assert not preview["pages"][0].get("unreadable")


def test_pdf_preview_undecodable_pages_no_control_chars():
    """#850: Pages whose text cannot be decoded (Type0 lacking /ToUnicode or control bytes)
    never return control characters and instead report a clear undecodable notice,
    while genuinely blank pages remain clean empty strings."""
    from exuvia.source_files import extract_preview

    # 1. Type0 / Identity-H WITHOUT /ToUnicode emitting low glyph IDs (control chars)
    stream_low_gid = b"BT /F1 12 Tf 72 720 Td <00010002000300040005000600140015> Tj ET"
    pdf_low_gid = _build_pdf_from_objects([
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 5 0 R >> >> /MediaBox [0 0 612 792] /Contents 4 0 R >>",
        f"<< /Length {len(stream_low_gid)} >>\nstream\n".encode("ascii") + stream_low_gid + b"\nendstream",
        b"<< /Type /Font /Subtype /Type0 /BaseFont /NoMap /Encoding /Identity-H /DescendantFonts [6 0 R] >>",
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /NoMap /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> >>",
    ])
    p1 = extract_preview(pdf_low_gid, "nomap1.pdf", "application/pdf")
    assert p1["kind"] == "pdf"
    _assert_no_control_chars(p1["pages"][0]["text"])
    assert p1["pages"][0].get("unreadable") is True
    assert "could not be decoded" in p1["pages"][0]["text"].lower()

    # 2. Type0 / Identity-H WITHOUT /ToUnicode emitting Chrome-like shifted glyph IDs
    stream_shifted = b"BT /F1 12 Tf 72 720 Td <0034005800440055005700480055004F005C0003005500480053005200550057> Tj ET"
    pdf_shifted = _build_pdf_from_objects([
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 5 0 R >> >> /MediaBox [0 0 612 792] /Contents 4 0 R >>",
        f"<< /Length {len(stream_shifted)} >>\nstream\n".encode("ascii") + stream_shifted + b"\nendstream",
        b"<< /Type /Font /Subtype /Type0 /BaseFont /NoMap /Encoding /Identity-H /DescendantFonts [6 0 R] >>",
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /NoMap /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> >>",
    ])
    p2 = extract_preview(pdf_shifted, "nomap2.pdf", "application/pdf")
    assert p2["kind"] == "pdf"
    _assert_no_control_chars(p2["pages"][0]["text"])
    assert p2["pages"][0].get("unreadable") is True
    assert "4XDUWHUO" not in p2["pages"][0]["text"]
    assert "could not be decoded" in p2["pages"][0]["text"].lower()

    # 3. Multi-page PDF: page 1 readable, page 2 control bytes, page 3 genuinely blank, page 4 readable
    stream_ok1 = b"BT /F1 12 Tf 72 720 Td (First readable page) Tj ET"
    stream_ctrl = b"BT /F1 12 Tf 72 720 Td (\\000\\001\\002\\003\\004\\005\\006\\007\\010\\013\\014\\016\\017) Tj ET"
    stream_blank = b""
    stream_ok4 = b"BT /F1 12 Tf 72 720 Td (Fourth readable page) Tj ET"
    pdf_mixed = _build_pdf_from_objects([
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [4 0 R 6 0 R 8 0 R 10 0 R] /Count 4 >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 3 0 R >> >> /MediaBox [0 0 612 792] /Contents 5 0 R >>",
        f"<< /Length {len(stream_ok1)} >>\nstream\n".encode("ascii") + stream_ok1 + b"\nendstream",
        b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 3 0 R >> >> /MediaBox [0 0 612 792] /Contents 7 0 R >>",
        f"<< /Length {len(stream_ctrl)} >>\nstream\n".encode("ascii") + stream_ctrl + b"\nendstream",
        b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 3 0 R >> >> /MediaBox [0 0 612 792] /Contents 9 0 R >>",
        f"<< /Length {len(stream_blank)} >>\nstream\n".encode("ascii") + stream_blank + b"\nendstream",
        b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 3 0 R >> >> /MediaBox [0 0 612 792] /Contents 11 0 R >>",
        f"<< /Length {len(stream_ok4)} >>\nstream\n".encode("ascii") + stream_ok4 + b"\nendstream",
    ])
    pm = extract_preview(pdf_mixed, "mixed.pdf", "application/pdf")
    assert pm["kind"] == "pdf"
    assert pm["page_count"] == 4
    for pg in pm["pages"]:
        _assert_no_control_chars(pg["text"])
    assert pm["pages"][0]["text"] == "First readable page"
    assert not pm["pages"][0].get("unreadable")
    assert pm["pages"][1].get("unreadable") is True
    assert "could not be decoded" in pm["pages"][1]["text"].lower()
    assert pm["pages"][2]["text"] == ""
    assert not pm["pages"][2].get("unreadable")
    assert pm["pages"][3]["text"] == "Fourth readable page"
    assert not pm["pages"][3].get("unreadable")


def test_pdf_preview_encrypted_corrupt_and_limits(monkeypatch):
    """#850: Encrypted PDFs decrypt cleanly when user password is empty, return a
    fallback notice when password-protected, corrupt/non-PDFs fall back cleanly,
    and MAX_PREVIEW_PAGES / MAX_PREVIEW_TEXT_CHARS caps are enforced."""
    import pypdf

    import exuvia.source_files as sf

    base_pdf = _make_pdf(["Page one alpha", "Page two beta", "Page three gamma", "Page four delta"])

    # 1. Encrypted with empty user password (permissions-only lock) -> decrypts and extracts text
    w_empty = pypdf.PdfWriter()
    w_empty.append(pypdf.PdfReader(io.BytesIO(base_pdf)))
    w_empty.encrypt("", "owner-pass")
    buf_empty = io.BytesIO()
    w_empty.write(buf_empty)
    p_empty = sf.extract_preview(buf_empty.getvalue(), "locked_perms.pdf", "application/pdf")
    assert p_empty["kind"] == "pdf"
    assert p_empty["page_count"] == 4
    assert "Page two beta" in p_empty["pages"][1]["text"]

    # 2. Password-protected with non-empty user password -> clean fallback notice
    w_pwd = pypdf.PdfWriter()
    w_pwd.append(pypdf.PdfReader(io.BytesIO(base_pdf)))
    w_pwd.encrypt("secret-pass", "owner-pass")
    buf_pwd = io.BytesIO()
    w_pwd.write(buf_pwd)
    p_pwd = sf.extract_preview(buf_pwd.getvalue(), "secret.pdf", "application/pdf")
    assert p_pwd["kind"] == "fallback"
    assert "password" in (p_pwd.get("reason") or "").lower()

    # 3. Non-PDF and corrupt PDF -> fallback preview
    assert sf.extract_preview(b"plain text pretending to be pdf", "fake.pdf", "application/pdf")["kind"] == "fallback"
    assert sf.extract_preview(b"%PDF-1.4\nnot actually valid", "corrupt.pdf", "application/pdf")["kind"] == "fallback"

    # 4. MAX_PREVIEW_PAGES cap
    monkeypatch.setattr(sf, "MAX_PREVIEW_PAGES", 2)
    p_pages = sf.extract_preview(base_pdf, "four.pdf", "application/pdf")
    assert p_pages["kind"] == "pdf"
    assert p_pages["page_count"] == 2
    assert len(p_pages["pages"]) == 2
    assert p_pages["truncated"] is True

    # 5. MAX_PREVIEW_TEXT_CHARS cap
    monkeypatch.setattr(sf, "MAX_PREVIEW_PAGES", 200)
    monkeypatch.setattr(sf, "MAX_PREVIEW_TEXT_CHARS", 22)
    p_chars = sf.extract_preview(base_pdf, "four.pdf", "application/pdf")
    assert p_chars["kind"] == "pdf"
    assert p_chars["truncated"] is True
    assert sum(len(pg["text"]) for pg in p_chars["pages"]) <= 22


# ---------------------------------------------------------------------------
# Reading upstream source files in nodes (#852): exuvia.open_file / read_file
# ---------------------------------------------------------------------------


def test_open_file_and_read_file_outside_node_and_upstream_python_nodes(tmp_path: Path):
    """#852: Downstream Python nodes read upstream attached files via open_file()
    (seekable binary context manager) and read_file() (bytes), accepting both
    exf_... ID strings and SourceFile/dict references; outside a node run both
    raise RuntimeError."""
    import asyncio
    import json

    import pytest

    import exuvia
    from exuvia.workspace import Workspace

    with pytest.raises(RuntimeError, match="inside a node run"):
        exuvia.open_file("exf_0123456789abcdef")
    with pytest.raises(RuntimeError, match="inside a node run"):
        exuvia.read_file("exf_0123456789abcdef")

    pdf_bytes = _make_pdf(["Quarterly revenue reached 42M", "Operating margin 31%"])
    bin_bytes = bytes(range(256))
    (tmp_path / "sample.pdf").write_bytes(pdf_bytes)
    (tmp_path / "blob.bin").write_bytes(bin_bytes)

    nodes = tmp_path / "nodes"
    nodes.mkdir()
    (nodes / "docs_table.py").write_text(
        textwrap.dedent(
            """
            from pathlib import Path
            import pandas as pd
            import exuvia

            @exuvia.node()
            def docs_table():
                sf = exuvia.attach_file(Path("sample.pdf"), filename="report.pdf", media_type="application/pdf")
                return pd.DataFrame([{"name": "report.pdf", "file_id": sf.id}])
            """
        ).lstrip(),
        encoding="utf-8",
    )
    (nodes / "blob_ref.py").write_text(
        textwrap.dedent(
            """
            from pathlib import Path
            import exuvia

            @exuvia.node()
            def blob_ref():
                return exuvia.attach_file(Path("blob.bin"), filename="blob.bin")
            """
        ).lstrip(),
        encoding="utf-8",
    )
    (nodes / "consumer.py").write_text(
        textwrap.dedent(
            """
            import hashlib
            import pypdf
            import exuvia

            @exuvia.node()
            def consumer(docs_table, blob_ref):
                fid = docs_table.iloc[0]["file_id"]
                with exuvia.open_file(fid) as f:
                    head = f.read(5)
                    f.seek(0)
                    reader = pypdf.PdfReader(f)
                    pages = [p.extract_text() or "" for p in reader.pages]
                raw_blob = exuvia.read_file(blob_ref)
                raw_by_key = exuvia.read_file({"$exuvia_file": blob_ref["id"]})
                assert raw_blob == raw_by_key
                # Invalid references raise ValueError / TypeError
                errors = []
                for bad in ("", "   ", {}, {"id": ""}):
                    try:
                        exuvia.open_file(bad)
                    except ValueError:
                        errors.append("value")
                try:
                    exuvia.read_file(123)
                except TypeError:
                    errors.append("type")
                return {
                    "head": head.decode("ascii"),
                    "pages": pages,
                    "blob_len": len(raw_blob),
                    "blob_sha256": hashlib.sha256(raw_blob).hexdigest(),
                    "validation_errors": errors,
                }
            """
        ).lstrip(),
        encoding="utf-8",
    )

    ws = Workspace(tmp_path)
    try:
        async def _run():
            ws.bus.bind(asyncio.get_running_loop())
            return await ws.run(["consumer"], cascade=False)

        finals = asyncio.run(_run())
        assert finals["consumer"]["status"] == "success", finals["consumer"].get("error")
        out_path = tmp_path / finals["consumer"]["artifact_path"]
        data = json.loads(out_path.read_text(encoding="utf-8"))
        assert data["head"] == "%PDF-"
        assert "Quarterly revenue reached 42M" in data["pages"][0]
        assert "Operating margin 31%" in data["pages"][1]
        assert data["blob_len"] == 256
        assert data["blob_sha256"] == hashlib.sha256(bin_bytes).hexdigest()
        assert data["validation_errors"] == ["value", "value", "value", "value", "type"]
    finally:
        ws.executor.close()


def test_push_node_file_upload_cascades_without_race(tmp_path: Path):
    """#852: Both standalone POST /api/nodes/{name}/files (cascade=True) and
    staged upload + POST /api/nodes/{name}/push?attach_files=... commit the
    source_files row BEFORE downstream cascade starts so downstream nodes can
    immediately read the uploaded bytes via open_file()/read_file()."""
    pdf_bytes = _make_pdf(["Uploaded invoice total 995 USD"])
    csv_bytes = b"sku,qty\nA1,7\nB2,11\n"

    nodes = tmp_path / "nodes"
    nodes.mkdir()
    (nodes / "inbox.py").write_text(
        "import exuvia\n\n@exuvia.node(push=True)\ndef inbox():\n    pass\n",
        encoding="utf-8",
    )
    (nodes / "parse_inbox.py").write_text(
        textwrap.dedent(
            """
            import hashlib
            import pypdf
            import exuvia

            @exuvia.node()
            def parse_inbox(inbox):
                with exuvia.open_file(inbox) as f:
                    text = " ".join(p.extract_text() or "" for p in pypdf.PdfReader(f).pages)
                raw = exuvia.read_file(inbox["id"])
                return {
                    "filename": inbox["filename"],
                    "text": text,
                    "sha256": hashlib.sha256(raw).hexdigest(),
                }
            """
        ).lstrip(),
        encoding="utf-8",
    )
    (nodes / "catalog.py").write_text(
        "import exuvia\n\n@exuvia.node(push=True)\ndef catalog():\n    pass\n",
        encoding="utf-8",
    )
    (nodes / "sum_catalog.py").write_text(
        textwrap.dedent(
            """
            import pandas as pd
            import exuvia

            @exuvia.node()
            def sum_catalog(catalog):
                total = 0
                for fid in catalog["file_id"]:
                    with exuvia.open_file(fid) as f:
                        df = pd.read_csv(f)
                    total += int(df["qty"].sum())
                return {"total_qty": total}
            """
        ).lstrip(),
        encoding="utf-8",
    )

    with TestClient(create_app(tmp_path)) as client:
        # 1. Standalone push_file with cascade=True: parse_inbox must succeed on automatic cascade.
        r_up = client.post(
            "/api/nodes/inbox/files",
            params={"filename": "invoice.pdf", "media_type": "application/pdf", "cascade": "true"},
            content=pdf_bytes,
        )
        assert r_up.status_code == 201, r_up.text
        up = r_up.json()
        assert up["ok"] is True
        assert "parse_inbox" in up["run"]["cascade"]

        deadline = time.time() + 15.0
        parsed_run = None
        while time.time() < deadline:
            runs = client.get("/api/nodes/parse_inbox/runs").json()
            if runs and runs[0]["status"] in ("success", "failed"):
                parsed_run = runs[0]
                break
            time.sleep(0.05)
        assert parsed_run is not None
        assert parsed_run["status"] == "success", parsed_run.get("error")
        parsed_out = client.get("/api/nodes/parse_inbox/data").json()["value"]
        assert parsed_out["filename"] == "invoice.pdf"
        assert "Uploaded invoice total 995 USD" in parsed_out["text"]
        assert parsed_out["sha256"] == hashlib.sha256(pdf_bytes).hexdigest()

        # 2. Staged upload + push(..., attach_files=[fid], cascade=True)
        import pandas as pd

        r_stage = client.post(
            "/api/nodes/catalog/files",
            params={"filename": "batch.csv", "media_type": "text/csv", "stage": "true"},
            content=csv_bytes,
        )
        assert r_stage.status_code == 201, r_stage.text
        staged_fid = r_stage.json()["file"]["id"]
        pq_buf = io.BytesIO()
        pd.DataFrame([{"batch": 1, "file_id": staged_fid}]).to_parquet(pq_buf, index=False)
        r_push = client.post(
            "/api/nodes/catalog/push",
            params={"cascade": "true", "attach_files": staged_fid},
            headers={"Content-Type": "application/vnd.apache.parquet"},
            content=pq_buf.getvalue(),
        )
        assert r_push.status_code == 200, r_push.text
        assert "sum_catalog" in r_push.json()["cascade"]

        deadline = time.time() + 15.0
        sum_run = None
        while time.time() < deadline:
            runs = client.get("/api/nodes/sum_catalog/runs").json()
            if runs and runs[0]["status"] in ("success", "failed"):
                sum_run = runs[0]
                break
            time.sleep(0.05)
        assert sum_run is not None
        assert sum_run["status"] == "success", sum_run.get("error")
        sum_out = client.get("/api/nodes/sum_catalog/data").json()["value"]
        assert sum_out == {"total_qty": 18}


def test_open_file_scoping_superseded_expired_and_partitioned(tmp_path: Path):
    """#852 security & scoping:
    - Unrelated node cannot open another node's file ID or arbitrary filesystem paths.
    - Superseded run's file on a non-partitioned upstream is not readable.
    - Expired file is not readable.
    - Partitioned upstream node exposes files from earlier still-active runs
      alongside newly added partitions, but never unbound staged-* placeholders.
    """
    import asyncio
    import json

    from exuvia.workspace import Workspace

    nodes = tmp_path / "nodes"
    nodes.mkdir()
    (tmp_path / "version.txt").write_text("v1", encoding="utf-8")

    (nodes / "secret_src.py").write_text(
        textwrap.dedent(
            """
            from pathlib import Path
            import exuvia

            @exuvia.node()
            def secret_src():
                ver = Path("version.txt").read_text(encoding="utf-8").strip()
                return exuvia.attach_file(f"secret-{ver}".encode("utf-8"), filename=f"{ver}.txt")
            """
        ).lstrip(),
        encoding="utf-8",
    )
    (nodes / "reader.py").write_text(
        textwrap.dedent(
            """
            from pathlib import Path
            import exuvia

            @exuvia.node()
            def reader(secret_src):
                target = Path("target_fid.txt").read_text(encoding="utf-8").strip()
                return {"bytes": exuvia.read_file(target).decode("utf-8")}
            """
        ).lstrip(),
        encoding="utf-8",
    )
    (nodes / "snooper.py").write_text(
        textwrap.dedent(
            """
            from pathlib import Path
            import exuvia

            @exuvia.node()
            def snooper():
                target = Path("target_fid.txt").read_text(encoding="utf-8").strip()
                return {"bytes": exuvia.read_file(target).decode("utf-8")}
            """
        ).lstrip(),
        encoding="utf-8",
    )
    (nodes / "part_docs.py").write_text(
        textwrap.dedent(
            """
            from pathlib import Path
            import pandas as pd
            import exuvia

            @exuvia.node(partition_by="day")
            def part_docs():
                day = Path("day.txt").read_text(encoding="utf-8").strip()
                sf = exuvia.attach_file(f"payload-{day}".encode("utf-8"), filename=f"{day}.txt")
                return pd.DataFrame([{"day": day, "file_id": sf.id}])
            """
        ).lstrip(),
        encoding="utf-8",
    )
    (nodes / "part_reader.py").write_text(
        textwrap.dedent(
            """
            import exuvia

            @exuvia.node()
            def part_reader(part_docs):
                out = {}
                for row in part_docs.itertuples():
                    out[row.day] = exuvia.read_file(row.file_id).decode("utf-8")
                return out
            """
        ).lstrip(),
        encoding="utf-8",
    )

    ws = Workspace(tmp_path)
    try:
        def _run(targets, force=None):
            async def _go():
                ws.bus.bind(asyncio.get_running_loop())
                return await ws.run(targets, force=force, cascade=False)

            return asyncio.run(_go())

        # 1. Run secret_src v1
        r1 = _run(["secret_src"])
        assert r1["secret_src"]["status"] == "success"
        fid1 = json.loads((tmp_path / r1["secret_src"]["artifact_path"]).read_text(encoding="utf-8"))["id"]

        # Unrelated snooper (no declared dep on secret_src) cannot open fid1 OR an arbitrary host path
        (tmp_path / "target_fid.txt").write_text(fid1, encoding="utf-8")
        rs = _run(["snooper"], force={"snooper"})
        assert rs["snooper"]["status"] == "failed"
        assert "FileNotFoundError" in (rs["snooper"].get("error") or "")

        (tmp_path / "target_fid.txt").write_text(str(tmp_path / "version.txt"), encoding="utf-8")
        rs_path = _run(["snooper"], force={"snooper"})
        assert rs_path["snooper"]["status"] == "failed"
        assert "FileNotFoundError" in (rs_path["snooper"].get("error") or "")

        # Declared reader CAN read fid1
        (tmp_path / "target_fid.txt").write_text(fid1, encoding="utf-8")
        rr1 = _run(["reader"], force={"reader"})
        assert rr1["reader"]["status"] == "success", rr1["reader"].get("error")
        assert json.loads((tmp_path / rr1["reader"]["artifact_path"]).read_text()) == {"bytes": "secret-v1"}

        # 2. Run secret_src v2 -> fid1 is superseded, only fid2 is readable
        (tmp_path / "version.txt").write_text("v2", encoding="utf-8")
        r2 = _run(["secret_src"], force={"secret_src"})
        assert r2["secret_src"]["status"] == "success"
        fid2 = json.loads((tmp_path / r2["secret_src"]["artifact_path"]).read_text(encoding="utf-8"))["id"]
        assert fid2 != fid1

        (tmp_path / "target_fid.txt").write_text(fid1, encoding="utf-8")
        rr_old = _run(["reader"], force={"reader"})
        assert rr_old["reader"]["status"] == "failed"
        assert "FileNotFoundError" in (rr_old["reader"].get("error") or "")

        (tmp_path / "target_fid.txt").write_text(fid2, encoding="utf-8")
        rr2 = _run(["reader"], force={"reader"})
        assert rr2["reader"]["status"] == "success"
        assert json.loads((tmp_path / rr2["reader"]["artifact_path"]).read_text()) == {"bytes": "secret-v2"}

        # 3. Expire fid2 -> no longer readable
        ws.store._q(
            "update source_files set expired_at=? where project=? and id=?",
            (time.time(), ws.store.scope, fid2),
        )
        rr_exp = _run(["reader"], force={"reader"})
        assert rr_exp["reader"]["status"] == "failed"
        assert "FileNotFoundError" in (rr_exp["reader"].get("error") or "")

        # 4. Partitioned upstream: files from earlier active runs remain readable alongside new partitions
        (tmp_path / "day.txt").write_text("2026-01-01", encoding="utf-8")
        assert _run(["part_docs"], force={"part_docs"})["part_docs"]["status"] == "success"
        (tmp_path / "day.txt").write_text("2026-01-02", encoding="utf-8")
        assert _run(["part_docs"], force={"part_docs"})["part_docs"]["status"] == "success"

        # Insert an unbound staged-* placeholder for part_docs and verify it is NOT exposed
        staged_path = tmp_path / ".exuvia" / "artifacts" / "part_docs" / "files" / "0000000000000000.txt"
        staged_path.parent.mkdir(parents=True, exist_ok=True)
        staged_path.write_bytes(b"unbound-staged")
        ws.store.add_source_files([{
            "id": "exf_aaaaaaaaaaaaaaaa",
            "run_id": "staged-exf_aaaaaaaaaaaaaaaa",
            "node": "part_docs",
            "params_key": "",
            "source_key": None,
            "filename": "staged.txt",
            "media_type": "text/plain",
            "size": 14,
            "sha256": hashlib.sha256(b"unbound-staged").hexdigest(),
            "rel_path": ".exuvia/artifacts/part_docs/files/0000000000000000.txt",
            "created_at": time.time(),
        }])
        ws.reload()
        pr = _run(["part_reader"], force={"part_reader"})
        assert pr["part_reader"]["status"] == "success", pr["part_reader"].get("error")
        out = json.loads((tmp_path / pr["part_reader"]["artifact_path"]).read_text(encoding="utf-8"))
        assert out == {"2026-01-01": "payload-2026-01-01", "2026-01-02": "payload-2026-01-02"}

        # Confirm the unbound staged-* file is NOT in source_files_for_node
        allowed_ids = {r["id"] for r in ws.store.source_files_for_node("part_docs", "")}
        assert "exf_aaaaaaaaaaaaaaaa" not in allowed_ids
    finally:
        ws.executor.close()


def test_open_file_and_read_file_remote_executor(tmp_path: Path, monkeypatch):
    """#852: RemoteExecutor uploads upstream input_files to executor_service and
    the remote node reads them via exuvia.open_file() and exuvia.read_file()."""
    import asyncio
    import json
    import socket
    import threading

    import httpx
    import uvicorn

    from exuvia.executor import RemoteExecutor
    from exuvia.executor_service import create_executor_app
    from exuvia.workspace import Workspace

    token = "remote-sf-token"
    exec_dir = tmp_path / "exec_scratch"
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    monkeypatch.setenv("EXUVIA_EXECUTOR_TOKEN", token)
    monkeypatch.setenv("EXUVIA_EXECUTOR_DIR", str(exec_dir))

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_executor_app(), host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    try:
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.05)
        exec_url = f"http://127.0.0.1:{port}"

        # Validate executor_service auth & file_id checks on PUT /v1/runs/{id}/input-files/{fid}
        r_unauth = httpx.put(f"{exec_url}/v1/runs/r1/input-files/exf_0123456789abcdef", content=b"hi")
        assert r_unauth.status_code == 401
        r_bad = httpx.put(
            f"{exec_url}/v1/runs/r1/input-files/not-valid",
            headers={"Authorization": f"Bearer {token}"},
            content=b"hi",
        )
        assert r_bad.status_code == 400

        monkeypatch.setenv("EXUVIA_EXECUTOR_URL", exec_url)
        pdf_bytes = _make_pdf(["Remote executor PDF text"])
        (proj_dir / "doc.pdf").write_bytes(pdf_bytes)
        nodes = proj_dir / "nodes"
        nodes.mkdir()
        (nodes / "producer.py").write_text(
            textwrap.dedent(
                """
                from pathlib import Path
                import exuvia

                @exuvia.node()
                def producer():
                    return exuvia.attach_file(Path("doc.pdf"), filename="doc.pdf", media_type="application/pdf")
                """
            ).lstrip(),
            encoding="utf-8",
        )
        (nodes / "remote_reader.py").write_text(
            textwrap.dedent(
                """
                import hashlib
                import pypdf
                import exuvia

                @exuvia.node()
                def remote_reader(producer):
                    with exuvia.open_file(producer) as f:
                        pages = [p.extract_text() or "" for p in pypdf.PdfReader(f).pages]
                    raw = exuvia.read_file(producer["id"])
                    return {"pages": pages, "sha256": hashlib.sha256(raw).hexdigest()}
                """
            ).lstrip(),
            encoding="utf-8",
        )

        ws = Workspace(proj_dir)
        try:
            assert isinstance(ws.executor, RemoteExecutor)

            async def _go():
                ws.bus.bind(asyncio.get_running_loop())
                return await ws.run(["remote_reader"], cascade=False)

            finals = asyncio.run(_go())
            assert finals["remote_reader"]["status"] == "success", finals["remote_reader"].get("error")
            out = json.loads((proj_dir / finals["remote_reader"]["artifact_path"]).read_text(encoding="utf-8"))
            assert "Remote executor PDF text" in out["pages"][0]
            assert out["sha256"] == hashlib.sha256(pdf_bytes).hexdigest()
        finally:
            ws.executor.close()
    finally:
        server.should_exit = True
        t.join(timeout=10)


def test_open_file_and_read_file_desktop_runner(tmp_path: Path, monkeypatch):
    """#852: DesktopRunner downloads SHA-256-verified upstream input_files from
    GET /api/runners/jobs/{job_id}/input-files/{file_id} so runs_on nodes can
    use exuvia.open_file() and exuvia.read_file(), and cleans up afterwards."""
    import socket
    import threading

    import httpx
    import uvicorn

    from exuvia.desktop import DesktopRunner

    token = "runner-sf-token"
    monkeypatch.setenv("EXUVIA_API_TOKEN", token)
    proj_dir = tmp_path / "proj"
    nodes = proj_dir / "nodes"
    nodes.mkdir(parents=True)
    (nodes / "inbox.py").write_text(
        "import exuvia\n\n@exuvia.node(push=True)\ndef inbox():\n    pass\n",
        encoding="utf-8",
    )
    (nodes / "desk_reader.py").write_text(
        textwrap.dedent(
            """
            import hashlib
            import pypdf
            import exuvia

            @exuvia.node(runs_on="desk")
            def desk_reader(inbox):
                with exuvia.open_file(inbox) as f:
                    pages = [p.extract_text() or "" for p in pypdf.PdfReader(f).pages]
                raw = exuvia.read_file(inbox["id"])
                return {
                    "filename": inbox["filename"],
                    "pages": pages,
                    "size": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                }
            """
        ).lstrip(),
        encoding="utf-8",
    )

    app = create_app(proj_dir)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    try:
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.05)
        url = f"http://127.0.0.1:{port}"
        api = httpx.Client(base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=30)
        runner = DesktopRunner(
            url,
            ["desk"],
            name="laptop",
            folder=tmp_path / "runner_home",
            allow_http=True,
            token=token,
            interactive=True,
            log=lambda _: None,
            confirm=lambda _: True,
        )
        try:
            pdf_bytes = _make_pdf(["Desktop runner PDF payload"])
            r_up = api.post(
                "/api/nodes/inbox/files",
                params={"filename": "desk.pdf", "media_type": "application/pdf", "cascade": "false"},
                content=pdf_bytes,
            )
            assert r_up.status_code == 201, r_up.text
            fid = r_up.json()["file"]["id"]

            # Trigger runs_on node
            r_run = api.post("/api/nodes/desk_reader/run", json={})
            assert r_run.status_code == 200 and r_run.json()["ok"]

            # Verify runner claims, downloads input file, verifies sha256, executes, and reports ok
            res = runner.run_once(wait=10)
            assert res is not None and res["ok"], res

            # Wait for hub to record success
            deadline = time.time() + 10.0
            done = None
            while time.time() < deadline:
                runs = api.get("/api/nodes/desk_reader/runs").json()
                if runs and runs[0]["status"] in ("success", "failed"):
                    done = runs[0]
                    break
                time.sleep(0.05)
            assert done is not None and done["status"] == "success", done
            out = api.get("/api/nodes/desk_reader/data").json()["value"]
            assert out["filename"] == "desk.pdf"
            assert "Desktop runner PDF payload" in out["pages"][0]
            assert out["size"] == len(pdf_bytes)
            assert out["sha256"] == hashlib.sha256(pdf_bytes).hexdigest()

            # Verify input files dir was cleaned up on the runner
            for p in (tmp_path / "runner_home" / "projects").glob("*/in"):
                assert not p.exists()

            # Verify input-files endpoint rejects unheld/finished job (410) and bad file_id (400)
            r_gone = api.get(
                f"/api/runners/jobs/{done['id']}/input-files/{fid}",
                params={"token": "bogus"},
                headers={"X-Exuvia-Runner": "laptop"},
            )
            assert r_gone.status_code == 410
            r_bad_fid = api.get(
                f"/api/runners/jobs/{done['id']}/input-files/bad",
                params={"token": "bogus"},
                headers={"X-Exuvia-Runner": "laptop"},
            )
            assert r_bad_fid.status_code == 400
        finally:
            runner.close()
            api.close()
    finally:
        server.should_exit = True
        t.join(timeout=10)


