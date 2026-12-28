import os
import re
import struct
import zipfile
import tempfile
import xml.etree.ElementTree as ET
from pypdf import PdfReader, PdfWriter
import olefile


OOXML_EXTENSIONS = (
    '.docx',
    '.xlsx',
    '.pptx',
    '.docm',
    '.xlsm',
    '.pptm',
    '.dotx',
    '.xltx',
    '.potx',
    '.vsdx',
)
ODF_EXTENSIONS = (
    '.odt',
    '.ods',
    '.odp',
    '.odg',
    '.odf',
    '.ott',
    '.ots',
    '.otp',
)
OLE2_EXTENSIONS = (
    '.doc',
    '.xls',
    '.ppt',
    '.vsd',
    '.msg',
)
SUPPORTED_DOCUMENT_EXTENSIONS = (
    ('.pdf', '.rtf', '.svg', '.html', '.htm', '.epub')
    + OOXML_EXTENSIONS
    + ODF_EXTENSIONS
    + OLE2_EXTENSIONS
)

EMPTY_OOXML_CORE = (
    b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    b'<cp:coreProperties '
    b'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
    b'xmlns:dc="http://purl.org/dc/elements/1.1/" '
    b'xmlns:dcterms="http://purl.org/dc/terms/" '
    b'xmlns:dcmitype="http://purl.org/dc/dcmitype/" '
    b'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"/>'
)
EMPTY_OOXML_APP = (
    b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    b'<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"/>'
)
EMPTY_OOXML_CUSTOM = (
    b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    b'<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/custom-properties"/>'
)
EMPTY_ODF_META = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<office:document-meta '
    b'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    b'office:version="1.2"><office:meta/></office:document-meta>'
)
OLE_METADATA_STREAMS = {'\x05SummaryInformation', '\x05DocumentSummaryInformation'}
EPOCH_ZIP_DATE = (1980, 1, 1, 0, 0, 0)


def _strip_pdf_metadata(path):
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(dir=directory, suffix='.pdf')
    os.close(fd)
    try:
        reader = PdfReader(path)
        if reader.is_encrypted:
            try:
                if reader.decrypt('') == 0:
                    os.remove(tmp_path)
                    return False
            except Exception:
                os.remove(tmp_path)
                return False
        writer = PdfWriter()
        for page in reader.pages:
            if '/Metadata' in page:
                del page['/Metadata']
            writer.add_page(page)
        if '/Metadata' in writer.root_object:
            del writer.root_object['/Metadata']
        writer.add_metadata({
            '/Producer': '',
            '/Creator': '',
            '/Author': '',
            '/Title': '',
            '/Subject': '',
            '/Keywords': '',
        })
        with open(tmp_path, 'wb') as f:
            writer.write(f)
        os.replace(tmp_path, path)
        return True
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _strip_ooxml_metadata(path):
    directory = os.path.dirname(os.path.abspath(path))
    ext = os.path.splitext(path)[1].lower()
    fd, tmp_path = tempfile.mkstemp(dir=directory, suffix=ext)
    os.close(fd)
    replacements = {
        'docprops/core.xml': EMPTY_OOXML_CORE,
        'docprops/app.xml': EMPTY_OOXML_APP,
        'docprops/custom.xml': EMPTY_OOXML_CUSTOM,
    }
    try:
        with zipfile.ZipFile(path, 'r') as zin, zipfile.ZipFile(tmp_path, 'w') as zout:
            zout.comment = b''
            for item in zin.infolist():
                lower_name = item.filename.lower()
                data = replacements[lower_name] if lower_name in replacements else zin.read(item.filename)
                info = zipfile.ZipInfo(item.filename, date_time=EPOCH_ZIP_DATE)
                info.compress_type = item.compress_type
                info.comment = b''
                info.extra = b''
                zout.writestr(info, data)
        os.replace(tmp_path, path)
        return True
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _strip_odf_metadata(path):
    directory = os.path.dirname(os.path.abspath(path))
    ext = os.path.splitext(path)[1].lower()
    fd, tmp_path = tempfile.mkstemp(dir=directory, suffix=ext)
    os.close(fd)
    try:
        with zipfile.ZipFile(path, 'r') as zin, zipfile.ZipFile(tmp_path, 'w') as zout:
            zout.comment = b''
            items = zin.infolist()
            mimetype_items = [i for i in items if i.filename == 'mimetype']
            other_items = [i for i in items if i.filename != 'mimetype']
            for item in mimetype_items:
                info = zipfile.ZipInfo('mimetype', date_time=EPOCH_ZIP_DATE)
                info.compress_type = zipfile.ZIP_STORED
                info.comment = b''
                info.extra = b''
                zout.writestr(info, zin.read(item.filename))
            for item in other_items:
                lower_name = item.filename.lower()
                data = EMPTY_ODF_META if lower_name == 'meta.xml' else zin.read(item.filename)
                info = zipfile.ZipInfo(item.filename, date_time=EPOCH_ZIP_DATE)
                info.compress_type = item.compress_type
                info.comment = b''
                info.extra = b''
                zout.writestr(info, data)
        os.replace(tmp_path, path)
        return True
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _build_empty_ole_property_set(size):
    header = struct.pack('<HHI16sI', 0xFFFE, 0, 0, b'\x00' * 16, 0)
    if size <= len(header):
        return b'\x00' * size
    return header + b'\x00' * (size - len(header))


def _strip_ole2_metadata(path):
    if not olefile.isOleFile(path):
        return False
    write_ops = []
    with olefile.OleFileIO(path) as ole:
        root_sectors = None
        for entry in ole.direntries:
            if entry is None:
                continue
            if entry.entry_type != olefile.STGTY_STREAM:
                continue
            if entry.name not in OLE_METADATA_STREAMS:
                continue
            size = entry.size
            if size <= 0:
                continue
            payload = _build_empty_ole_property_set(size)
            payload_pos = 0
            if size >= ole.minisectorcutoff:
                sect = entry.isectStart
                remaining = size
                while remaining > 0 and 0 <= sect < len(ole.fat) and sect < 0xFFFFFFFA:
                    file_offset = (sect + 1) * ole.sectorsize
                    chunk_len = min(remaining, ole.sectorsize)
                    write_ops.append((file_offset, payload[payload_pos:payload_pos + chunk_len]))
                    payload_pos += chunk_len
                    remaining -= chunk_len
                    sect = ole.fat[sect]
            else:
                if ole.minifat is None:
                    ole.loadminifat()
                if root_sectors is None:
                    root_sectors = []
                    rsect = ole.root.isectStart
                    while 0 <= rsect < len(ole.fat) and rsect < 0xFFFFFFFA:
                        root_sectors.append(rsect)
                        rsect = ole.fat[rsect]
                msect = entry.isectStart
                remaining = size
                while remaining > 0 and 0 <= msect < len(ole.minifat) and msect < 0xFFFFFFFA:
                    mini_offset = msect * ole.minisectorsize
                    root_idx = mini_offset // ole.sectorsize
                    within_sector = mini_offset % ole.sectorsize
                    if root_idx >= len(root_sectors):
                        break
                    file_offset = (root_sectors[root_idx] + 1) * ole.sectorsize + within_sector
                    chunk_len = min(remaining, ole.minisectorsize)
                    write_ops.append((file_offset, payload[payload_pos:payload_pos + chunk_len]))
                    payload_pos += chunk_len
                    remaining -= chunk_len
                    msect = ole.minifat[msect]
    if not write_ops:
        return True
    with open(path, 'r+b') as f:
        for file_offset, chunk in write_ops:
            f.seek(file_offset)
            f.write(chunk)
    return True


def _remove_rtf_group(text, prefix):
    result = []
    i = 0
    n = len(text)
    prefix_len = len(prefix)
    while i < n:
        if text[i:i + prefix_len] == prefix and (i + prefix_len >= n or not text[i + prefix_len].isalpha()):
            depth = 1
            i += prefix_len
            while i < n and depth > 0:
                ch = text[i]
                if ch == '\\' and i + 1 < n:
                    i += 2
                    continue
                if ch == '{':
                    depth += 1
                elif ch == '}':
                    depth -= 1
                i += 1
        else:
            result.append(text[i])
            i += 1
    return ''.join(result)


def _strip_rtf_metadata(path):
    with open(path, 'r', encoding='latin-1') as f:
        content = f.read()
    cleaned = _remove_rtf_group(content, '{\\info')
    cleaned = _remove_rtf_group(cleaned, '{\\*\\generator')
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(dir=directory, suffix='.rtf')
    try:
        with os.fdopen(fd, 'w', encoding='latin-1') as f:
            f.write(cleaned)
        os.replace(tmp_path, path)
        return True
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _local_tag(tag):
    return tag.split('}', 1)[1] if '}' in tag else tag


def _strip_svg_metadata(path):
    tree = ET.parse(path)
    root = tree.getroot()
    drop_tags = {'metadata', 'title', 'desc'}
    editor_ns_keywords = ('inkscape', 'sodipodi', 'adobe', 'sketch', 'serif.com')
    for parent in root.iter():
        for child in list(parent):
            if _local_tag(child.tag).lower() in drop_tags:
                parent.remove(child)
        for attr in list(parent.attrib.keys()):
            attr_lower = attr.lower()
            if any(k in attr_lower for k in editor_ns_keywords):
                del parent.attrib[attr]
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(dir=directory, suffix='.svg')
    os.close(fd)
    try:
        tree.write(tmp_path, encoding='utf-8', xml_declaration=True)
        os.replace(tmp_path, path)
        return True
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _strip_html_metadata(path):
    with open(path, 'r', encoding='utf-8', errors='surrogateescape') as f:
        content = f.read()
    cleaned = re.sub(r'<!--.*?-->', '', content, flags=re.DOTALL)
    cleaned = re.sub(
        r'<meta\b[^>]*\bname\s*=\s*["\']?(?:author|creator|generator|publisher|copyright|application-name)["\']?[^>]*>',
        '',
        cleaned,
        flags=re.IGNORECASE,
    )
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(dir=directory, suffix='.html')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', errors='surrogateescape') as f:
            f.write(cleaned)
        os.replace(tmp_path, path)
        return True
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _clean_opf_metadata(data):
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return data
    drop_dc = {'creator', 'contributor', 'publisher', 'description', 'source', 'rights', 'date'}
    for elem in root.iter():
        if _local_tag(elem.tag).lower() == 'metadata':
            for child in list(elem):
                tag_name = _local_tag(child.tag).lower()
                if tag_name in drop_dc:
                    elem.remove(child)
                elif tag_name == 'meta':
                    prop = (child.attrib.get('property') or child.attrib.get('name') or '').lower()
                    if any(k in prop for k in ('author', 'creator', 'generator', 'calibre', 'modified', 'contributor')):
                        elem.remove(child)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def _strip_epub_metadata(path):
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(dir=directory, suffix='.epub')
    os.close(fd)
    try:
        with zipfile.ZipFile(path, 'r') as zin, zipfile.ZipFile(tmp_path, 'w') as zout:
            zout.comment = b''
            items = zin.infolist()
            mimetype_items = [i for i in items if i.filename == 'mimetype']
            other_items = [i for i in items if i.filename != 'mimetype']
            for item in mimetype_items:
                info = zipfile.ZipInfo('mimetype', date_time=EPOCH_ZIP_DATE)
                info.compress_type = zipfile.ZIP_STORED
                info.comment = b''
                info.extra = b''
                zout.writestr(info, zin.read(item.filename))
            for item in other_items:
                data = zin.read(item.filename)
                if item.filename.lower().endswith('.opf'):
                    data = _clean_opf_metadata(data)
                info = zipfile.ZipInfo(item.filename, date_time=EPOCH_ZIP_DATE)
                info.compress_type = item.compress_type
                info.comment = b''
                info.extra = b''
                zout.writestr(info, data)
        os.replace(tmp_path, path)
        return True
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def strip_document_metadata(path):
    try:
        ext = os.path.splitext(path)[1].lower()
        if ext == '.pdf':
            return _strip_pdf_metadata(path)
        if ext in OOXML_EXTENSIONS:
            return _strip_ooxml_metadata(path)
        if ext in ODF_EXTENSIONS:
            return _strip_odf_metadata(path)
        if ext in OLE2_EXTENSIONS:
            return _strip_ole2_metadata(path)
        if ext == '.rtf':
            return _strip_rtf_metadata(path)
        if ext == '.svg':
            return _strip_svg_metadata(path)
        if ext in ('.html', '.htm'):
            return _strip_html_metadata(path)
        if ext == '.epub':
            return _strip_epub_metadata(path)
        return False
    except Exception as e:
        print(f'Strip document metadata error {path}: {e}')
        return False
