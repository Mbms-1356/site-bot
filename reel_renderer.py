"""Deterministic 9:16 educational reel renderer with audio-synced Persian captions."""
import re
import subprocess
import tempfile
from pathlib import Path


def _srt_timestamp(seconds: float) -> str:
    ms = int(max(0, seconds) * 1000)
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def _audio_duration(path: Path) -> float:
    try:
        result = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
             '-of', 'default=noprint_wrappers=1:nokey=1', str(path)],
            check=True, capture_output=True, text=True, timeout=20)
        value = float(result.stdout.strip())
        return value if value > 0 else 0.0
    except (OSError, ValueError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return 0.0


def _caption_chunks(text: str):
    clean = re.sub(r'[\r\n]+', ' ', text or '').strip()
    clean = re.sub(r'\s+', ' ', clean)
    if not clean:
        return []
    # Keep sentence boundaries so Persian captions do not cut a thought in half.
    sentences = [x.strip() for x in re.split(r'(?<=[.!؟؛])\s+', clean) if x.strip()]
    chunks = []
    for sentence in sentences:
        words = sentence.split()
        current = ''
        for word in words:
            candidate = (current + ' ' + word).strip()
            if current and len(candidate) > 42:
                chunks.append(current)
                current = word
            else:
                current = candidate
        if current:
            chunks.append(current)
    return chunks


def _srt_text(text: str, duration: float) -> str:
    chunks = _caption_chunks(text)
    if not chunks:
        return ''
    # Allocate time by visible character count, not by a fixed 45-second grid.
    weights = [max(1, len(x.replace(' ', ''))) for x in chunks]
    total = sum(weights)
    cursor = 0.0
    blocks = []
    for i, (chunk, weight) in enumerate(zip(chunks, weights)):
        end = duration if i == len(chunks) - 1 else cursor + duration * weight / total
        blocks.append(f'{i + 1}\n{_srt_timestamp(cursor)} --> {_srt_timestamp(end)}\n{chunk}\n')
        cursor = end
    return '\n'.join(blocks) + '\n'


def render_image_reel(image_bytes: bytes, audio_bytes: bytes, caption_text: str = ''):
    """Render the complete narration; never truncate it to an arbitrary duration."""
    if not image_bytes or not audio_bytes:
        return None
    # Brand the source still with the circular logo (top-right safe corner,
    # clear of the bottom subtitle area) before rendering.
    try:
        import brand_logo as _brand
        image_bytes = _brand.branded_reel_image_bytes(image_bytes)
    except Exception:
        pass
    with tempfile.TemporaryDirectory() as tmp:
        image = Path(tmp) / 'image.jpg'
        audio = Path(tmp) / 'audio.mp3'
        srt = Path(tmp) / 'captions.srt'
        output = Path(tmp) / 'reel.mp4'
        image.write_bytes(image_bytes)
        audio.write_bytes(audio_bytes)
        duration = _audio_duration(audio)
        if duration <= 0:
            return None
        if caption_text:
            srt.write_text(_srt_text(caption_text, duration), encoding='utf-8')
        subtitle_filter = ''
        if caption_text:
            font = 'Noto Naskh Arabic' if subprocess.run(
                ['fc-match', '-f', '%{family}', 'Noto Naskh Arabic'],
                capture_output=True, text=True, check=False).stdout.strip() else 'DejaVu Sans'
            subtitle_filter = (",subtitles='" + str(srt).replace("'", "\\'") +
                               "':force_style='FontName=" + font +
                               ",FontSize=28,PrimaryColour=&H00FFFFFF,"
                               "OutlineColour=&H00000000,BorderStyle=3,Outline=2,"
                               "Alignment=2,MarginV=76,WrapStyle=2'")
        vf = ("scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,"
              "zoompan=z='min(zoom+0.0007,1.08)':x='iw/2-(iw/zoom/2)':"
              "y='ih/2-(ih/zoom/2)':d=1:s=720x1280:fps=30,format=yuv420p" + subtitle_filter)
        cmd = [
            'ffmpeg', '-y', '-loglevel', 'error', '-loop', '1', '-i', str(image), '-i', str(audio),
            '-map', '0:v:0', '-map', '1:a:0', '-vf', vf, '-c:v', 'libx264', '-preset', 'veryfast',
            '-crf', '27', '-c:a', 'aac', '-b:a', '128k', '-t', f'{duration:.3f}',
            '-movflags', '+faststart', str(output),
        ]
        try:
            subprocess.run(cmd, check=True, timeout=max(180, int(duration * 4)))
            return output.read_bytes() if output.exists() else None
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            return None
