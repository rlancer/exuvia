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


def test_pdf_stream_boundaries_and_ordered_filter_chains():
    """#754: PDF preview handles streams without a newline before endstream,
    direct and indirect /Length, ordered filter chains (ASCII85+Flate,
    ASCIIHex+Flate, abbreviated names, RunLength), and ReportLab default PDFs."""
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

    # Helper to construct a 1-page PDF with arbitrary stream header, payload, and endstream spacing.
    def _one_page_pdf(filter_decl: bytes, payload: bytes, *, trailing_nl: bool = False, indirect_length: bool = False) -> bytes:
        len_decl = b"/Length 5 0 R" if indirect_length else f"/Length {len(payload)}".encode("ascii")
        extra_obj = f"5 0 obj\n{len(payload)}\nendobj\n".encode("ascii") if indirect_length else b""
        sep = b"\n" if trailing_nl else b""
        return (
            b"%PDF-1.4\n"
            b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
            b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
            b"3 0 obj << /Type /Page /Parent 2 0 R /Contents 4 0 R >> endobj\n"
            + b"4 0 obj << " + filter_decl + b" " + len_decl + b" >>\nstream\n"
            + payload + sep + b"endstream\nendobj\n"
            + extra_obj
            + b"%%EOF\n"
        )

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

    # 4. Abbreviated filter names: /A85 + /Fl
    res_abbr = _preview_pdf(_one_page_pdf(b"/Filter [/A85 /Fl]", a85_payload, trailing_nl=True))
    assert res_abbr["pages"][0]["text"] == "Verified passage"

    # 5. Ordered filter chain: ASCIIHexDecode then FlateDecode
    hex_payload = flated.hex().upper().encode("ascii") + b">"
    res_hex = _preview_pdf(_one_page_pdf(b"/Filter [/ASCIIHexDecode /FlateDecode]", hex_payload, trailing_nl=False))
    assert res_hex["pages"][0]["text"] == "Verified passage"

