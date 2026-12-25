"""Safe local extraction helpers for content-factory uploads."""
import io
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path


def extract_text(data: bytes, name: str) -> str:
    lower = (name or '').lower()
    if lower.endswith('.pdf'):
        try:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            text = '\n'.join((page.extract_text() or '') for page in reader.pages[:30])[:30000]
            if len(text.strip()) >= 40:
                return text
            # Scanned/image PDF: render pages to images and OCR them.
            return ocr_pdf_pages(data) or text
        except Exception:
            # A damaged text layer must not lose a scanned PDF entirely:
            # OCR may still recover readable page images.
            return ocr_pdf_pages(data)
    if lower.endswith('.docx'):
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            raw = z.read('word/document.xml').decode('utf-8', 'ignore')
            raw = raw.replace('</w:p>', '\n')
            return re.sub(r'<[^>]+>', ' ', raw)[:30000]
        except Exception:
            return ''
    if lower.endswith(('.txt', '.md', '.rtf')):
        for encoding in ('utf-8', 'cp1256', 'latin-1'):
            try:
                text = data.decode(encoding)
                if lower.endswith('.rtf'):
                    text = re.sub(r'\\[a-z]+-?\d* ?', '', text)
                    text = re.sub(r'[{}]', '', text)
                return text[:30000]
            except Exception:
                continue
    return ''


def video_frames(data: bytes, name: str = 'video.mp4', max_frames: int = 4) -> list:
    """Extract up to max_frames evenly spaced frames from a video upload.

    Returns JPEG bytes per frame. Best-effort: any failure returns [] so
    audio transcription alone still drives the package.
    """
    suffix = Path(name or 'video.mp4').suffix or '.mp4'
    if suffix.lower() not in ('.mp4', '.mov', '.mkv', '.webm'):
        suffix = '.mp4'
    source = None
    tmpdir = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as handle:
            handle.write(data)
            source = handle.name
        probe = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
             '-of', 'default=noprint_wrappers=1:nokey=1', source],
            capture_output=True, text=True, timeout=30)
        duration = float((probe.stdout or '0').strip() or 0)
        if duration <= 0:
            return []
        tmpdir = tempfile.mkdtemp(prefix='forexin-frames-')
        frames = []
        for index in range(max_frames):
            at = duration * (index + 1) / (max_frames + 1)
            out = str(Path(tmpdir) / f'frame{index}.jpg')
            result = subprocess.run(
                ['ffmpeg', '-y', '-loglevel', 'error', '-ss', f'{at:.2f}',
                 '-i', source, '-frames:v', '1', '-q:v', '3', out],
                capture_output=True, timeout=60)
            if result.returncode == 0 and Path(out).exists():
                frames.append(Path(out).read_bytes())
        return frames
    except Exception:
        return []
    finally:
        if source:
            try:
                Path(source).unlink(missing_ok=True)
            except Exception:
                pass
        if tmpdir:
            try:
                for path in Path(tmpdir).glob('*'):
                    path.unlink(missing_ok=True)
                Path(tmpdir).rmdir()
            except Exception:
                pass


def ocr_pdf_pages(data: bytes, max_pages: int = 12) -> str:
    """OCR a scanned PDF page by page (pdftoppm if available, else '')."""
    source = None
    tmpdir = None
    try:
        with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False) as handle:
            handle.write(data)
            source = handle.name
        tmpdir = tempfile.mkdtemp(prefix='forexin-pdf-')
        prefix = str(Path(tmpdir) / 'page')
        result = subprocess.run(
            ['pdftoppm', '-jpeg', '-r', '200', '-l', str(max_pages), source, prefix],
            capture_output=True, timeout=180)
        if result.returncode != 0:
            return ''
        texts = []
        for page_image in sorted(Path(tmpdir).glob('page*.jpg')):
            text = ocr_image(page_image.read_bytes(), page_image.name)
            if text:
                texts.append(text)
        return '\n'.join(texts)[:30000]
    except Exception:
        return ''
    finally:
        if source:
            try:
                Path(source).unlink(missing_ok=True)
            except Exception:
                pass
        if tmpdir:
            try:
                for path in Path(tmpdir).glob('*'):
                    path.unlink(missing_ok=True)
                Path(tmpdir).rmdir()
            except Exception:
                pass


def ocr_image(data: bytes, name: str = 'upload.jpg') -> str:
    """Extract Persian/English text from an image using the workflow's Tesseract binary."""
    suffix = Path(name or 'upload.jpg').suffix or '.jpg'
    source = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as handle:
            handle.write(data)
            source = handle.name
        for lang in ('fas+eng', 'eng'):
            try:
                result = subprocess.run(
                    ['tesseract', source, 'stdout', '-l', lang, '--psm', '6'],
                    capture_output=True, text=True, timeout=90, check=False)
            except (FileNotFoundError, subprocess.TimeoutExpired):
                return ''
            text = (result.stdout or '').strip()
            if text:
                return text[:30000]
        return ''
    finally:
        if source:
            try:
                Path(source).unlink(missing_ok=True)
            except Exception:
                pass


def classify(name: str, kind: str = '') -> str:
    lower = (name or '').lower()
    if kind == 'photo' or lower.endswith(('.jpg', '.jpeg', '.png', '.webp')):
        return 'image'
    if kind in ('audio', 'voice') or lower.endswith(('.mp3', '.m4a', '.wav', '.ogg')):
        return 'audio'
    if kind == 'video' or lower.endswith(('.mp4', '.mov', '.mkv', '.webm')):
        return 'video'
    if lower.endswith(('.pdf', '.docx', '.txt', '.md', '.rtf')):
        return 'document'
    return 'unknown'
