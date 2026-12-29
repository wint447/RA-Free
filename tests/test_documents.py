"""임시 문서의 추출, 색인, 원문 재확인과 제외 이력을 검증한다."""
from io import BytesIO
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from ra_free.rag import documents, index, management, scanner, search
from ra_free.rag.hwp import paragraphs
from ra_free.engine import chat
from ra_free.database import repository


def package(parts):
    result = BytesIO()
    with ZipFile(result, "w") as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return result.getvalue()


def pdf(blank=False):
    writer = PdfWriter()
    page = writer.add_blank_page(width=400, height=500)
    if not blank:
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 20 300 Td (project handbook) Tj ET")
        page[NameObject("/Contents")] = writer._add_object(stream)
    data = BytesIO()
    writer.write(data)
    return data.getvalue()


class DocumentTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", base / "logs"))
        self.root = base / "docs"
        self.root.mkdir()
        self.db = base / "test.db"
        self.key = index.register(self.db, str(self.root))

    def test_pdf(self):
        self.assertEqual(documents.extract(pdf(), ".pdf"), "[PDF 1쪽]\nproject handbook")
        with self.assertRaisesRegex(documents.DocumentError, "OCR"):
            documents.extract(pdf(True), ".pdf")

    def test_hwpx(self):
        body = '<hp:section xmlns:hp="test"><hp:p><hp:run><hp:t>안내{}</hp:t></hp:run></hp:p></hp:section>'
        data = package({f"Contents/section{i}.xml": body.format(i) for i in (10, 2, 1)})
        self.assertEqual(documents.extract(data, ".hwpx"), "안내1\n안내2\n안내10")

    def test_hwp_records(self):
        body = ("기준" + chr(9) + "X"*7 + "안내\r").encode("utf-16-le")
        source = struct.pack("<II", (4095 << 20) | 67, len(body)) + body
        self.assertEqual(list(paragraphs(source)), ["기준 안내"])
        with self.assertRaises(ValueError):
            list(paragraphs(source[:-2]))

    @patch.dict("os.environ", OLLAMA_MODEL="demo")
    @patch("ra_free.engine.complete", return_value="답변")
    def test_docx_to_history(self, send):
        body = """<w:document xmlns:w="test"><w:body><w:p><w:r><w:t>업무</w:t><w:t>규정</w:t></w:r></w:p>
            <w:tbl><w:tr><w:tc><w:p><w:r><w:t>출장비 정산</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
            <w:del><w:p><w:t>제거된 내용</w:t></w:p></w:del></w:body></w:document>"""
        file = self.root / "guide.docx"
        file.write_bytes(package({"word/document.xml": body, "word/comments.xml": "비공개"}))
        self.assertEqual(index.refresh(self.db, self.key)["files"], 1)
        with patch.object(documents, "extract", side_effect=AssertionError):
            self.assertEqual(index.refresh(self.db, self.key)["updated"], 0)
        chat("ollama", "demo", "출장비", self.db, project_id=self.key)
        row = repository.history(self.db, "ollama", "demo", "demo", project_id=self.key)[0]
        self.assertEqual(row["sources"][0]["status"], "unchanged")
        self.assertIn("추출문", send.call_args.args[1][-1]["content"])
        preview = management.preview(self.db, self.key, "demo", "demo", row["id"], 1)
        self.assertEqual(preview["content"], "    1  업무규정\n    2  출장비 정산")
        file.write_bytes(b"invalid")
        result = index.refresh(self.db, self.key)
        self.assertEqual(len(result["document_skips"]), 1)
        self.assertFalse(search.find(self.db, self.key, "출장비"))

    def test_invalid_and_retry(self):
        path = self.root / "sample.pdf"
        path.write_bytes(b"invalid")
        (self.root / "ok.txt").write_text("hello", "utf8")
        result = index.refresh(self.db, self.key)
        self.assertEqual((result["files"], len(result["document_skips"])), (1, 1))
        with patch.object(documents, "extract", return_value="restored") as convert:
            index.refresh(self.db, self.key)
            convert.assert_not_called()
            result = index.refresh(self.db, self.key, retry_documents=True)
        self.assertEqual(result["document_skips"], [])
        self.assertEqual(result["files"], 2)
        path.write_bytes(pdf())
        self.assertEqual(index.refresh(self.db, self.key)["updated"], 1)

    def test_limits(self):
        self.assertGreater(scanner.byte_limit("report.PDF"), scanner.MAX_BYTES)
        self.assertEqual(scanner.byte_limit("source.py"), scanner.MAX_BYTES)
        invalid = package({"word/document.xml": "<!DOCTYPE a><a/>"})
        with self.assertRaisesRegex(documents.DocumentError, "DTD"):
            documents.extract(invalid, ".docx")
        (self.root / "~$sample.docx").write_bytes(b"temporary")
        self.assertFalse(scanner.scan(self.root)[0])
