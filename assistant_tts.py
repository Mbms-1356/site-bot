"""Small Persian TTS helper shared by the signal and site bots."""
import asyncio
import html
import io
import re


def _speech_text(value):
    text = html.unescape(str(value or '')).strip()
    if not text:
        return ''
    text = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', text)
    text = re.sub(r'[*_#`]+', '', text)
    text = re.sub(r'https?://\S+', ' لینک ', text)
    for source, spoken in (
        ('Forex', 'فارکس'), ('forex', 'فارکس'), ('LIT', 'ال آی تی'),
        ('POI', 'پی او آی'), ('BOS', 'بی او اس'), ('CHOCH', 'چنج آو کاراکتر'),
        ('FOMO', 'فومو'), ('R:R', 'ریسک به بازده'), ('%', ' درصد '), ('$',' دلار '),
    ):
        text = text.replace(source, spoken)
    text = text.translate(str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹'))
    text = re.sub(r'\s+', ' ', text)
    text = re.sub(r'\s*([.!؟؛])\s*', r'\1 ', text)
    return text.strip()


def synthesize_fa(text: str):
    text = _speech_text(text)
    if not text:
        return None
    try:
        import edge_tts

        async def render():
            output = io.BytesIO()
            communicate = edge_tts.Communicate(
                text,
                'fa-IR-DilaraNeural',
                rate='-4%',
                pitch='+1Hz',
            )
            async for chunk in communicate.stream():
                if chunk.get('type') == 'audio':
                    output.write(chunk['data'])
            output.seek(0)
            return output

        return asyncio.run(render())
    except Exception:
        return None
