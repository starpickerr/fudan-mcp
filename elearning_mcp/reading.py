"""On-demand, bounded reading of authorized course files. No persistent file cache."""
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urljoin
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from . import transfers
from .errors import LoginRequired, SyncCancelled, SyncError
from .utils import TextExtractor

IMAGE = {'.jpg', '.jpeg', '.png'}
PAGE_SIZE = 20000
MAX_TEXT = 4_000_000


def _office(path, check):
    with ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > 100 * 1024 ** 2 or len(z.infolist()) > 10000:
            raise SyncError("课件解压后过大，请下载原件查看。")

        def xml(name):
            data = z.read(name)
            if len(data) > 12 * 1024 ** 2 or b'<!DOCTYPE' in data:
                raise SyncError("无法安全读取课件内容。")
            return ET.fromstring(data)

        def lines(node):
            return '\n'.join(''.join(t.text or '' for t in p.iterfind('.//{*}t'))
                             for p in node.iterfind('.//{*}p'))

        if 'word/document.xml' in z.namelist():
            yield lines(xml('word/document.xml'))
            return
        targets = {e.get('Id'): e.get('Target') for e in xml('ppt/_rels/presentation.xml.rels')}
        for i, slide in enumerate(xml('ppt/presentation.xml').iterfind('.//{*}sldId'), 1):
            check()
            rid = next(v for k, v in slide.attrib.items() if k.endswith('}id'))
            target = targets[rid].removeprefix('/ppt/')
            if not re.fullmatch(r'slides/slide[0-9]+\.xml', target):
                raise SyncError("幻灯片路径无效。")
            text = lines(xml('ppt/'+target))
            yield f"幻灯片 {i}\n" + (text if text.strip() else "本页未提取到文字")


def _ocr(path):
    # Only fixed, locally shipped code runs. Neither paths nor document text become commands.
    if sys.platform == 'darwin':
        if getattr(sys, 'frozen', False):
            command = [str(Path(sys.executable).with_name('course-ocr'))]
        else:
            command = ['/usr/bin/swift', str(Path(__file__).with_name('ocr.swift'))]
    elif os.name == 'nt':
        if getattr(sys, 'frozen', False):
            binary = Path(sys.executable).with_name('course-ocr.exe')
        else:
            from .windows_ocr import compile_helper
            binary = path.with_name('course-ocr.exe')
            compile_helper(binary)
        command = [str(binary)]
    else:
        raise SyncError("当前系统不支持本地图片识别。")
    result = subprocess.run([*command, str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=40, check=True,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    return result.stdout.decode('utf-8-sig').strip()


def extract_text(path, ext, check):
    if ext in IMAGE:
        return _ocr(path)
    if ext in {'.txt', '.md', '.csv'}:
        data = path.read_bytes()
        try:
            return data.decode('utf-8-sig')
        except UnicodeDecodeError:
            return data.decode('gb18030')
    if ext == '.pdf':
        from pypdf import PdfReader
        reader = PdfReader(path)
        if reader.is_encrypted or len(reader.pages) > 2000:
            raise SyncError("加密或超长 PDF 请下载原件查看。")

        def pages():
            for index, page in enumerate(reader.pages, 1):
                check()
                yield f"第 {index} 页\n" + (page.extract_text().strip() or "本页未提取到文字")
        chunks = pages()
    else:
        chunks = _office(path, check)
    parts, size = [], 0
    for text in chunks:
        size += len(text)
        if size > MAX_TEXT:
            raise SyncError("文件正文过长，请下载原件查看。")
        parts.append(text)
    return '\n\n'.join(parts)


def read_file(client, course_id, file_id, check, offset=0, *, image_only=False):
    if type(offset) is not int or offset < 0:
        raise ValueError("offset 必须是非负整数")
    raw = transfers.file_metadata(client, course_id, file_id)
    name = raw.get('display_name') or raw.get('filename') or ''
    ext = Path(name).suffix.lower()
    allowed = IMAGE if image_only else IMAGE | {'.pdf','.pptx','.docx','.txt','.md','.csv'}
    if ext not in allowed or raw['size'] > (8 if ext in IMAGE else 32) * 1024 ** 2:
        raise SyncError("文件过大或暂不支持该格式，请下载原件查看。", code="unsupported_read")
    check()
    with TemporaryDirectory(prefix='course-reader-') as folder:
        path = Path(folder).resolve()/('material'+ext)
        receipt = transfers.download_file(client, course_id, file_id, str(path), check, metadata=raw)
        try:
            text = extract_text(path, ext, check)
        except SyncError:
            raise
        except Exception:
            raise SyncError("读取课件或识别图片失败。", code="read_failed") from None
    check()
    if offset > len(text):
        raise ValueError("offset 超出正文范围")
    end = offset + PAGE_SIZE
    return {"course_id":course_id, "file_id":file_id, "filename":name, "sha256":receipt['sha256'],
            "status":"completed" if text.strip() else "no_text", "text":text[offset:end],
            "next_offset":end if end < len(text) else None,
            "page_url":f"{client.base}/courses/{course_id}/files/{file_id}"}


class _Images(TextExtractor):
    def __init__(self):
        super().__init__()
        self.images = []

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if tag == 'img' and not self.skip:
            row = dict(attrs)
            self.images.append((row.get('data-api-endpoint'), row.get('src')))


def notice_images(client, course_id, html, check):
    parser = _Images()
    parser.feed(html or '')
    used, lines = set(), []
    for refs in parser.images:
        for ref in refs:
            if not ref:
                continue
            try:
                fid = transfers.file_id_from_link(urljoin(client.base, ref), client.base, course_id)
                break
            except ValueError:
                continue
        else:
            continue
        if fid in used:
            continue
        if len(used) >= 4:
            lines.append("其余图片请打开公告查看。")
            break
        used.add(fid)
        try:
            result = read_file(client, course_id, fid, check, image_only=True)
            content = result["text"] or "未识别到文字"
            if result["next_offset"] is not None:
                content += "\n还有后续文字，可按文件 ID 继续读取。"
        except (LoginRequired, SyncCancelled):
            raise
        except SyncError as error:
            if error.code == "school_file_unavailable":
                lines.append(f"公告图片 {fid}：学校端图片不可访问，请查看原公告。")
                continue
            content = "识别失败，请打开原图或稍后重试。"
        lines.append(f"公告图片 {fid}（自动识别，日期和数字请核对原图）\n{content}")
    return '\n\n'.join(lines)
