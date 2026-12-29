"""PDF, DOCX, HWPX, HWP 5 본문을 줄 번호가 고정된 일반 텍스트로 변환한다."""
from io import BytesIO
from pathlib import Path
import re
import subprocess
import sys
from xml.etree import ElementTree as ET
from zipfile import ZipFile

FORMATS = {".pdf", ".docx", ".hwpx", ".hwp"}
MAX_FILE = 10 * 1024 * 1024
MAX_XML = 16 * 1024 * 1024
MAX_TEXT = 1024 * 1024
NO_TEXT = "본문 없음 · 이미지 문서는 OCR 필요"


class DocumentError(ValueError):
    """화면에 표시해도 되는 고정된 오류 사유만 전달한다."""


class BodyBuilder(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise DocumentError("문서 형식 정의(DTD) 제외")


def xml_body(data, suffix):
    """본문 XML만 메모리에서 읽는다. 외부 참조와 매크로는 실행하지 않는다."""
    if data.startswith(b"\xd0\xcf\x11\xe0"):
        raise PermissionError
    with ZipFile(BytesIO(data)) as archive:
        if len(archive.infolist()) > 5000:
            raise DocumentError("문서 내부 항목 수 초과")
        if suffix == ".docx":
            names = ["word/document.xml"]
        else:
            names = [name for name in archive.namelist() if re.fullmatch(r"Contents/section\d+\.xml", name)]
            names.sort(key=lambda name: int(re.search(r"\d+", name)[0]))
        if not names or len(names) > 512 or len(set(names)) != len(names):
            raise DocumentError("잘못된 본문 구역")
        remaining = MAX_XML
        for name in names:
            info = archive.getinfo(name)
            if info.flag_bits & 1:
                raise PermissionError
            if info.file_size > remaining:
                raise DocumentError("압축 해제 한도 초과")
            remaining -= info.file_size
            parser = ET.XMLParser(target=BodyBuilder())
            root = ET.fromstring(archive.read(info), parser=parser)
            # 표 내부의 중첩 문단도 한 번씩만 방문한다.
            line = []
            for event, element in walk(root):
                tag = element.tag.rpartition("}")[2]
                if event == "start" and tag == "t" and element.text:
                    line.append(element.text)
                if event == "start" and tag in ("tab", "lineBreak", "br", "cr"):
                    line.append(" ")
                if event == "end" and tag in ("tab", "lineBreak", "br", "cr") and element.tail:
                    line.append(element.tail)
                if event == "end" and tag == "p":
                    yield "".join(line)
                    line.clear()


def walk(node):
    """삭제된 변경 이력 및 문서 필드 명령을 본문에서 뺀다."""
    if node.tag.rpartition("}")[2] in ("del", "moveFrom", "instrText"):
        return
    yield "start", node
    for child in node:
        yield from walk(child)
    yield "end", node


def pdf_body(data):
    from pypdf import PdfReader
    reader = PdfReader(BytesIO(data))
    if reader.is_encrypted:
        raise PermissionError
    if len(reader.pages) > 500:
        raise DocumentError("PDF 500쪽 초과")
    for number, page in enumerate(reader.pages, 1):
        body = page.extract_text() or ""
        if body.strip():
            yield f"[PDF {number}쪽]"
            yield body


def parse(data, suffix):
    """출처 표시와 색인에서 동일한 정규화 규칙을 사용한다."""
    if suffix == ".pdf":
        lines = pdf_body(data)
    elif suffix in (".docx", ".hwpx"):
        lines = xml_body(data, suffix)
    elif suffix == ".hwp":
        if sys.platform != "win32":
            raise DocumentError("HWP 5는 Windows에서 지원")
        from .hwp import extract
        lines = extract(data)
    else:
        raise DocumentError("지원하지 않는 형식")
    result, size = [], 0
    for paragraph in lines:
        for line in paragraph.replace("\x00", "").splitlines():
            line = line.strip()
            if not line:
                continue
            size += len(line.encode("utf8")) + 1
            if size > MAX_TEXT or len(result) >= 30000:
                raise DocumentError("추출 본문 한도 초과")
            result.append(line)
    if not result:
        raise DocumentError(NO_TEXT)
    return "\n".join(result)


def extract(data, suffix):
    """파서 오류나 장시간 처리가 대화 프로세스에 전파되지 않게 한다."""
    if suffix not in FORMATS or len(data) > MAX_FILE:
        raise DocumentError("문서 형식 또는 크기 제한")
    try:
        job = subprocess.run([sys.executable, "-B", "-m", "ra_free.rag.documents", suffix],
                             cwd=Path(__file__).resolve().parents[2], input=data,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise DocumentError("문서 추출 시간 초과") from None
    except OSError:
        raise DocumentError("문서 추출기 시작 실패") from None
    if job.returncode:
        raise DocumentError(job.stdout.decode("utf8") if job.returncode == 2 and job.stdout else "문서 추출 실패")
    return job.stdout.decode("utf8")


if __name__ == "__main__":
    try:
        content = parse(sys.stdin.buffer.read(MAX_FILE + 1), sys.argv[1])
    except Exception as exc:
        message = "문서 손상 또는 지원하지 않는 형식"
        if isinstance(exc, DocumentError):
            message = str(exc)
        elif isinstance(exc, PermissionError):
            message = "암호 또는 보호 문서 제외"
        elif isinstance(exc, ImportError):
            message = "문서 추출 라이브러리 설치 필요"
        sys.stdout.buffer.write(message.encode("utf8"))
        sys.exit(2)
    sys.stdout.buffer.write(content.encode("utf8"))
