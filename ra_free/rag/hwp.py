"""Windows 구조화 저장소에서 HWP 5 본문만 읽는다. 한글 앱은 실행하지 않는다."""
from contextlib import contextmanager
import ctypes as c
import struct
import zlib

PTR = c.c_void_p
DWORD = c.c_uint32
MAX_STREAM = 16 * 1024 * 1024


def _call(obj, slot, types, *args):
    """COM 인터페이스의 지정된 메서드를 호출하고 HRESULT를 검사한다."""
    table = c.cast(obj, c.POINTER(c.POINTER(PTR))).contents
    hr = c.WINFUNCTYPE(c.c_int32, PTR, *types)(table[slot])(obj, *args)
    if hr < 0:
        raise OSError(hr)


@contextmanager
def _owned(obj):
    try:
        yield obj
    finally:
        _call(obj, 2, ())  # IUnknown.Release


@contextmanager
def storage(data):
    """메모리 사본을 읽기 전용 IStorage로 연다."""
    ole = c.OleDLL("ole32")
    memory, root = PTR(), PTR()
    ole.CreateILockBytesOnHGlobal(None, True, c.byref(memory))
    with _owned(memory):
        written = DWORD()
        _call(memory, 4, (c.c_uint64, PTR, DWORD, PTR), 0, data, len(data), c.byref(written))
        if written.value != len(data):
            raise ValueError
        ole.StgOpenStorageOnILockBytes(memory, None, 0x10, None, 0, c.byref(root))
        with _owned(root):
            yield root


def _stream(folder, name, limit):
    stream = PTR()
    _call(folder, 4, (c.c_wchar_p, PTR, DWORD, DWORD, PTR), name, None, 0x10, 0, c.byref(stream))
    with _owned(stream):
        parts = bytearray()
        buf, size = c.create_string_buffer(65536), DWORD()
        while True:
            _call(stream, 3, (PTR, DWORD, PTR), buf, len(buf), c.byref(size))
            parts.extend(buf.raw[:size.value])
            if len(parts) > limit:
                raise ValueError("stream too large")
            if size.value < len(buf):
                return bytes(parts)


def paragraphs(raw):
    """본문 레코드에서 문단 텍스트와 탭, 줄바꿈만 읽는다."""
    pos = 0
    while pos < len(raw):
        header, = struct.unpack_from("<I", raw, pos)
        pos += 4
        size = header >> 20
        if size == 4095:
            size, = struct.unpack_from("<I", raw, pos)
            pos += 4
        start, pos = pos, pos + size
        if pos > len(raw):
            raise ValueError
        if header & 1023 != 67:
            continue
        text = raw[start:pos].decode("utf-16-le", "replace")
        i, result = 0, []
        while i < len(text):
            code = ord(text[i])
            if code >= 32:
                result.append(text[i])
            elif code in (9, 10, 30, 31):
                result.append("\n" if code == 10 else " ")
            i += 8 if 1 <= code <= 23 and code not in (10, 13) else 1
        yield "".join(result)


def extract(data):
    """압축 또는 비압축 HWP 5의 BodyText를 구역 순서로 읽는다."""
    with storage(data) as root:
        header = _stream(root, "FileHeader", 4096)
        if not header.startswith(b"HWP Document File") or header[35] != 5:
            raise ValueError
        flags = int.from_bytes(header[36:40], "little")
        if flags & (2 | 4 | 16 | 256 | 1024):
            raise PermissionError
        body = PTR()
        _call(root, 6, (c.c_wchar_p, PTR, DWORD, PTR, DWORD, PTR),
              "BodyText", None, 0x10, None, 0, c.byref(body))
        remaining = MAX_STREAM
        with _owned(body):
            for section in range(512):
                try:
                    raw = _stream(body, f"Section{section}", MAX_STREAM)
                except OSError as exc:
                    if section and exc.args[0] == -2147287038:
                        return
                    raise
                if flags & 1:
                    inflater = zlib.decompressobj(-15)
                    raw = inflater.decompress(raw, remaining + 1)
                    if not inflater.eof:
                        raise ValueError
                remaining -= len(raw)
                if remaining < 0:
                    raise ValueError
                yield from paragraphs(raw)
            raise ValueError
