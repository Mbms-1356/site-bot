"""TradingView chart screenshot -> Persian Telegram trade-report caption.

Native implementation of the user's master prompt. Safety rules kept:
- the admin's corrected levels (in the photo caption) always win over the
  vision reading; numbers are never invented;
- every derived value is recomputed here with exact arithmetic;
- ambiguous levels produce an "ask" report instead of a caption;
- output is a private review draft only: nothing is ever published by the bot.

Pure functions (no I/O, no Telegram, no GitHub): callers fetch the vision
reading / caption corrections and pass parsed levels in.
"""
import re
import time

DISCLAIMER = ('⚠️ سلب مسئولیت: این محتوا آموزشی است و توصیه مالی نیست. '
              'معاملات فارکس ریسک دارند و ممکن است موجب از دست رفتن سرمایه شوند.')
SEP = '━' * 12
GOLD_LINE = '🟠' + '═' * 16 + '🟠'
SLOGANS = (
    '✨ «انضباط در مدیریت، تفاوتِ تریدر و قمارباز است.»',
    '✨ «نظم شما، رمزگشایی من از بازار.»',
    '✨ «بازار به صبورها پاداش می‌دهد؛ به عجول‌ها، درس.»',
    '✨ «سود، پاداشِ انضباط است؛ نه نتیجهٔ هیجان.»',
    '✨ «تریدر حرفه‌ای، ریسک را قبل از سود می‌بیند.»',
)
# IMPORTANT (admin rule, 2026-12-27): NO social links/handles in the
# trade-report caption. The admin clarified that platform icons/links
# belong at the start of each OTHER output type (Instagram output starts
# with the Instagram symbol, YouTube with the YouTube symbol, ...), which
# is handled in content_package.platforms — never here. This caption is
# beauty + slogan + levels only, and must stay free of '@' handles and
# URLs. The self-check below enforces this.
PRINCIPLES = ('🟡 اصول: LIT و ساختار بازار | نقدینگی و ورود به‌موقع | مدیریت ریسک و انضباط\n'
              'انضباط بر احساس؛ مدیریت ریسک بر طمع')
# Telegram photo captions allow 1024 chars; keep a safety margin so the
# caption can never be truncated mid-disclaimer. Without any link block
# the caption is far shorter, so the margin is now generous.
CAPTION_MAX_CHARS = 900


def fmt_price(value):
    """Exactly 3 decimals, Latin digits, dot as thousands separator."""
    return f'{float(value):,.3f}'


def fmt_signed(value, unit=' پوینت'):
    sign = '+' if value >= 0 else '−'
    return f'{sign}{abs(float(value)):.2f}{unit}'


def _num(raw):
    if raw is None or raw == '':
        return None
    try:
        return float(str(raw).replace(',', '').replace('٬', '').strip())
    except (TypeError, ValueError):
        return None


def _norm_key(key):
    return re.sub(r'[^a-z]', '', str(key or '').lower())


_LEVEL_ALIASES = {
    'entry': ('entry', 'enter', 'open', 'ورود'),
    'sl': ('sl', 'stop', 'stoploss', 'stoplossprice', 'حدضرر'),
    'tp': ('tp', 'target', 'takeprofit', 'هدف'),
    'live': ('live', 'current', 'price', 'bid', 'قیمتفعلی', 'قیمت'),
}


def extract_levels(payload):
    """Pull Entry/SL/TP/Live (plus symbol/timeframe/direction) from a payload.

    Accepts dicts with English or Persian keys, nested under levels/trade,
    or a flat mapping. Missing values stay None (never guessed).
    """
    if not isinstance(payload, dict):
        return {}
    merged = {}
    for container in (payload, payload.get('levels') or {}, payload.get('trade') or {}):
        if isinstance(container, dict):
            for key, value in container.items():
                merged.setdefault(_norm_key(key), value)
    out = {}
    for field, aliases in _LEVEL_ALIASES.items():
        for alias in aliases:
            if _norm_key(alias) in merged:
                out[field] = _num(merged[_norm_key(alias)])
                break
    for extra in ('symbol', 'timeframe', 'direction', 'close_price'):
        if extra in merged:
            out[extra] = merged[extra]
    return out


_CORRECTION_RE = re.compile(
    r'(?:ورود|entry|enter|open|حد\s*ضرر|استاپ|sl|stop|هدف|تارگت|tp|target|قیمت\s*فعلی|قیمت|live|current)'
    r'\s*[:=]?\s*([0-9][0-9,٬.]*)', re.IGNORECASE)


def parse_corrections(text):
    """Parse admin-typed corrections from a photo caption, e.g. 'ورود: 3657.901 حد ضرر: 3666.091'.

    Persian labels win; English aliases accepted. Only returns fields that
    were explicitly typed, so an empty caption means "no corrections".
    """
    if not text:
        return {}
    found = {}
    for match in _CORRECTION_RE.finditer(str(text)):
        label = re.sub(r'\s+', '', match.group(0).split(':')[0].split('=')[0]).lower()
        value = _num(match.group(1))
        if value is None:
            continue
        if any(k in label for k in ('ورود', 'entry', 'enter', 'open')):
            found.setdefault('entry', value)
        elif any(k in label for k in ('حدضرر', 'استاپ', 'sl', 'stop')):
            found.setdefault('sl', value)
        elif any(k in label for k in ('هدف', 'تارگت', 'tp', 'target')):
            found.setdefault('tp', value)
        elif any(k in label for k in ('قیمتفعلی', 'قیمت', 'live', 'current')):
            found.setdefault('live', value)
    return found


def resolve_levels(vision_levels, corrections):
    """Merge vision reading with admin corrections. Corrections always win.

    A correction within ~0.5 points of an axis value is the same line read
    at higher precision (per master prompt) and is used as-is.
    """
    resolved = dict(vision_levels or {})
    for key, value in (corrections or {}).items():
        if value is not None:
            resolved[key] = value
    return resolved


def infer_direction(entry, sl, tp):
    """SELL when SL is above Entry and TP below; BUY the reverse. Else None."""
    if entry is None or sl is None or tp is None:
        return None
    if sl > entry and tp < entry:
        return 'SELL'
    if sl < entry and tp > entry:
        return 'BUY'
    return None


def compute_trade(levels):
    """Exact arithmetic only. Returns derived values or {'error': ...}."""
    entry, sl, tp, live = levels.get('entry'), levels.get('sl'), levels.get('tp'), levels.get('live')
    direction = infer_direction(entry, sl, tp)
    if entry is None or sl is None or tp is None:
        return {'error': 'missing_levels', 'missing': [k for k in ('entry', 'sl', 'tp') if levels.get(k) is None]}
    if direction is None:
        return {'error': 'geometry_mismatch', 'direction': None}
    risk = abs(entry - sl)
    reward = abs(tp - entry)
    if risk == 0:
        return {'error': 'zero_risk'}
    rr = reward / risk
    out = {
        'direction': direction, 'entry': entry, 'sl': sl, 'tp': tp, 'live': live,
        'risk_points': risk, 'reward_points': reward, 'rr': rr,
        'status': 'live' if live is not None else 'levels_only',
    }
    if rr < 1.0:
        out['warning'] = 'rr_below_1_recheck_levels'
    if live is not None:
        open_pl = (live - entry) if direction == 'BUY' else (entry - live)
        out['open_pl_points'] = open_pl
        out['open_pl_r'] = open_pl / risk
        out['distance_to_tp'] = abs(tp - live)
        out['distance_to_sl'] = abs(sl - live)
        if reward:
            out['progress_pct'] = (open_pl / reward * 100) if direction == 'BUY' else (open_pl / reward * 100)
    return out


def _dot(level):
    return level.get('dot') or ''


def render_caption(trade, symbol='', timeframe='', post_type='live', slogan=0,
                   entry_dot='🔵', sl_dot='🟥', tp_dot='🔵', live_dot='🟡'):
    """Render the fixed channel caption. post_type: live | update | final."""
    symbol = (symbol or trade.get('symbol') or 'XAUUSD').upper()
    timeframe = timeframe or trade.get('timeframe') or '5m'
    direction = trade.get('direction') or 'SELL'
    dir_row = ('🔴 فروش' if direction == 'SELL' else '🟢 خرید') + f' | {symbol} | {timeframe}'
    if post_type == 'update':
        header = '📊 به‌روزرسانی معامله'
    elif post_type == 'final':
        header = '🏁 نتیجه نهایی معامله'
    else:
        header = '📊 گزارش معامله'
    # First line of the channel format: one-line trade summary (the admin's
    # own sample starts every caption with it).
    if post_type == 'final':
        state_word = 'نتیجه نهایی'
    elif post_type == 'update':
        state_word = 'آپدیت معامله'
    else:
        state_word = 'معامله باز'
    summary_line = f'🟡 {symbol} | {direction} | {timeframe} — {state_word}'
    lines = [
        '✨ FOREXIN.TURKASLANI ✨',
        '🟠 نقدینگی، انضباط، ریسک‌مندی 🟠',
        SEP,
        summary_line,
        f'{header} | تحلیل: استراتژی LIT',
        SEP, '',
        dir_row,
        SEP,
        f'• {entry_dot} ورود: {fmt_price(trade["entry"])}',
        f'• {sl_dot} حد ضرر: {fmt_price(trade["sl"])}',
        f'• {tp_dot} هدف: {fmt_price(trade["tp"])}',
        f'• 🎯 ریسک به ریوارد: 1:{trade["rr"]:.2f}',
    ]
    if post_type != 'final' and trade.get('live') is not None:
        lines.append(f'• {live_dot} قیمت فعلی: {fmt_price(trade["live"])}')
    if post_type == 'live' and trade.get('open_pl_points') is not None:
        lines.append(f'• سود باز: {fmt_signed(trade["open_pl_points"])} ({fmt_signed(trade["open_pl_r"], "R")})')
    if post_type == 'update':
        if trade.get('progress_pct') is not None:
            lines.append(f'• پیشرفت به هدف: {trade["progress_pct"]:.1f}٪')
        if trade.get('distance_to_tp') is not None:
            lines.append(f'• فاصله تا هدف: {trade["distance_to_tp"]:.2f} پوینت')
    if post_type == 'final':
        close = trade.get('close_price')
        if close is not None:
            lines.append(f'• بسته شد: {fmt_price(close)}')
        result_pts = trade.get('result_points')
        if result_pts is not None:
            lines.append(f'• نتیجه: {fmt_signed(result_pts)} | RR = 1:{trade["rr"]:.2f}')
    lines += ['• 🛡️ ریسک برنامه‌ریزی‌شده: ۱٪', SEP]
    if post_type == 'live':
        lines += ['⏳ معامله در جریان است', SEP]
    elif post_type == 'update':
        lines += ['⏳ معامله همچنان در جریان است', SEP]
    else:
        outcome = trade.get('outcome_text') or '🟠 «خروج دستی؛ مدیریت ریسک طبق برنامه»'
        lines += [outcome, SEP]
    lines += [PRINCIPLES,
              SLOGANS[slogan] if 0 <= slogan < len(SLOGANS) else SLOGANS[0],
              GOLD_LINE,
              '⬛ FOREXIN.TURKASLANI — 🟡 نقدینگی، انضباط، ریسک‌مندی',
              f'#FOREX #LIT #LIQUIDITY #{symbol}',
              '',
              DISCLAIMER]
    return '\n'.join(lines)


def self_check(trade, caption):
    """Pre-publish checks from the master prompt. Returns list of problems."""
    problems = []
    direction = trade.get('direction')
    if direction == 'SELL' and not (trade['sl'] > trade['entry'] and trade['tp'] < trade['entry']):
        problems.append('direction_geometry')
    if direction == 'BUY' and not (trade['sl'] < trade['entry'] and trade['tp'] > trade['entry']):
        problems.append('direction_geometry')
    if trade.get('rr', 0) < 1.0:
        problems.append('rr_below_1')
    if len(caption) > CAPTION_MAX_CHARS:
        problems.append('caption_too_long')
    if '**' in caption:
        problems.append('double_asterisk')
    if not any(slogan in caption for slogan in SLOGANS):
        problems.append('missing_slogan')
    # Admin rule: no social links/handles anywhere in this caption.
    if '@' in caption or 'http' in caption.lower() or '.com' in caption.lower():
        problems.append('social_link_in_caption')
    if DISCLAIMER not in caption:
        problems.append('missing_disclaimer')
    return problems


def is_trade_report_caption(text):
    return 'گزارش معامله' in (text or '') or 'به‌روزرسانی معامله' in (text or '')


def detect_post_type(caption_text='', vision_payload=None):
    """Classify live | update | final from the admin caption / vision notes.

    The admin sometimes resends the chart as an update (still open, or the
    market closed and price continued) or as the final result (TP/SL hit).
    Keywords in the photo caption win; otherwise stay 'live'. Never claim
    TP/SL was hit without the admin's words or a close_price reading.
    """
    text = (caption_text or '') + ' ' + str((vision_payload or {}).get('notes') or '')
    lowered = text.lower()
    if any(w in text for w in ('آپدیت', 'به‌روزرسانی', 'بروزرسانی', 'update')) or 'update' in lowered:
        return 'update'
    if any(w in text for w in ('تی‌پی خورد', 'تی پی خورد', 'تارگت خورد', 'هدف خورد',
                                'حد ضرر خورد', 'استاپ خورد', 'خارج شد', 'بسته شد',
                                'tp hit', 'sl hit', 'take profit', 'stop loss hit',
                                'نتیجه', 'نهایی', 'فاینال', 'final')) or 'final' in lowered:
        return 'final'
    return 'live'


def _final_outcome(levels, caption_text=''):
    """Outcome block + close/result fields for a final post (master prompt §8C)."""
    text = (caption_text or '')
    entry, sl, tp = levels.get('entry'), levels.get('sl'), levels.get('tp')
    close = levels.get('close_price')
    direction = infer_direction(entry, sl, tp)
    if close is None and direction and tp is not None and sl is not None:
        live = levels.get('live')
        if live is not None:
            if direction == 'SELL':
                if live <= tp:
                    close = tp
                elif live >= sl:
                    close = sl
            else:
                if live >= tp:
                    close = tp
                elif live <= sl:
                    close = sl
    if any(w in text for w in ('تی‌پی خورد', 'تارگت خورد', 'هدف خورد', 'tp hit', 'take profit')):
        outcome = '🟢 «تارگت با موفقیت فعال شد»'
        close = tp if close is None else close
    elif any(w in text for w in ('حد ضرر خورد', 'استاپ خورد', 'sl hit', 'stop loss hit')):
        outcome = '🔴 «حد ضرر فعال شد؛ معامله طبق برنامه بسته شد.»'
        close = sl if close is None else close
    elif any(w in text for w in ('سر به سر', 'سربه‌سر', 'break even')):
        outcome = '🟡 «حفظ سرمایه و مدیریت موقعیت در اولویت»'
    elif any(w in text for w in ('بخشی', 'partial')):
        outcome = '🔵 «بخشی از موقعیت با سود بسته شد»'
    else:
        outcome = '🟠 «خروج دستی؛ مدیریت ریسک طبق برنامه»'
    result_points = None
    if close is not None and entry is not None and direction:
        result_points = (close - entry) if direction == 'BUY' else (entry - close)
    return close, result_points, outcome


def build_report(vision_payload, caption_text='', post_type='live', slogan=0,
                 dots=None):
    """End-to-end: vision levels + admin corrections -> caption or ask-report.

    Returns dict with status: 'caption' | 'ask' | 'error', caption text,
    computed trade, problems, and a log-ready record (never auto-published).
    """
    vision = extract_levels(vision_payload or {})
    corrections = parse_corrections(caption_text or '')
    levels = resolve_levels(vision, corrections)
    # Symbol/timeframe may also be typed in the caption like 'XAUUSD 5m'.
    if not levels.get('symbol'):
        m = re.search(r'\b([A-Z]{3,6}USD|[A-Z]{3,6})\b', caption_text or '')
        if m:
            levels['symbol'] = m.group(1)
    if not levels.get('timeframe'):
        m = re.search(r'\b(\d{1,3}m|\d{1,2}h|1d|4h)\b', (caption_text or '').lower())
        if m:
            levels['timeframe'] = m.group(1)
    trade = compute_trade(levels)
    base = {
        'generated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'post_type': post_type,
        'corrections_applied': sorted(corrections.keys()),
        'vision_levels': {k: vision.get(k) for k in ('entry', 'sl', 'tp', 'live')},
    }
    if trade.get('error'):
        lines = ['📊 گزارش معامله — سطح‌ها کامل خوانده نشد؛ کپشن ساخته نمی‌شود.']
        if trade.get('missing'):
            names = {'entry': 'ورود (Entry)', 'sl': 'حد ضرر (SL)', 'tp': 'هدف (TP)'}
            lines.append('موارد نامشخص: ' + '، '.join(names.get(m, m) for m in trade['missing']))
        if trade.get('error') == 'geometry_mismatch':
            lines.append('هندسهٔ سطح‌ها با جهت معامله جور نیست (احتمالاً جابه‌جایی خطوط). مقادیر دقیق Entry/SL/TP را در کپشن عکس بنویسید.')
        lines.append('مقادیر کاندید خوانده‌شده: ' +
                     ' | '.join(f"{k}={v}" for k, v in vision.items() if isinstance(v, (int, float))) or 'هیچ سطح قطعی خوانده نشد')
        return {**base, 'status': 'ask', 'trade': trade, 'caption': '', 'problems': [trade['error']],
                'admin_message': '\n'.join(lines)}
    trade.update({'symbol': levels.get('symbol'), 'timeframe': levels.get('timeframe')})
    if post_type == 'final':
        _close, _result_pts, _outcome = _final_outcome(levels, caption_text or '')
        if _close is not None:
            trade['close_price'] = _close
        if _result_pts is not None:
            trade['result_points'] = _result_pts
        trade['outcome_text'] = _outcome
    dots = dots or {}
    caption = render_caption(trade, post_type=post_type, slogan=slogan,
                             entry_dot=dots.get('entry', '🔵'), sl_dot=dots.get('sl', '🟥'),
                             tp_dot=dots.get('tp', '🔵'), live_dot=dots.get('live', '🟡'))
    problems = self_check(trade, caption)
    log = {'symbol': trade.get('symbol'), 'direction': trade['direction'],
           'entry': trade['entry'], 'sl': trade['sl'], 'tp': trade['tp'],
           'rr': round(trade['rr'], 2), 'post_type': post_type,
           'date': time.strftime('%Y-%m-%d', time.gmtime())}
    return {**base, 'status': 'caption' if not problems else 'error', 'trade': trade,
            'caption': caption, 'problems': problems, 'log_record': log,
            'char_count': len(caption)}


VISION_PROMPT = (
    'این تصویر نمودار TradingView است. همه‌چیز فقط از خودِ همین عکس خوانده می‌شود؛ هیچ قیمتی از بیرون عکس (صرافی، اینترنت یا حدس) گرفته نمی‌شود. '
    'فقط چیزهایی را که واقعاً روی نمودار دیده می‌شود استخراج کن و JSON برگردان:\n'
    '{"symbol":"...","timeframe":"...","entry":عدد یا null,"sl":عدد یا null,"tp":عدد یا null,"live":عدد یا null,'
    '"entry_dot":"🔵|🟢|🟡|🟠|🔴|","sl_dot":"...","tp_dot":"...","live_dot":"...","notes":"بخش‌های ناخوانا"}\n'
    'قواعد: برچسب‌های روی خود نمودار (SL/Stop، ENTER/Open، TP/Target) اولویت اول‌اند. جهت از هندسه مشخص می‌شود: '
    'SELL یعنی SL بالای Entry و TP پایین آن؛ BUY برعکس. مقدار هر سطح، برچسب محور قیمتی است که دقیقاً روی همان خط کشیده‌شده نشسته است؛ '
    'سطوح شبکه، High/Low سشن و برچسب سفید/Ask را نادیده بگیر. جعبه ابزار پوزیشن (Stop/Open/Target و Risk/reward) فقط برای بررسی متقابل است و '
    'هرگز به‌عنوان سطح معامله استفاده نمی‌شود. قیمت فعلی = برچسب محوری که هم‌رنگ آخرین کندل است (سبز/زرد). '
    'اگر سطحی خوانا نیست null بگذار و در notes بنویس؛ عدد را حدس نزن. رنگ ایموجی هر سطح = رنگ خط و برچسب محور همان سطح؛ اگر نامشخص است رشته خالی بگذار.'
    'مهم: ممکن است هر سه خط (ورود/استاپ/هدف) هم‌رنگ باشند؛ در این صورت فقط جای خط نسبت به برچسب متنی روی نمودار ملاک است، نه رنگ. '
    'برچسب محور هر سطح دقیقاً هم‌رنگ همان خط است و روی امتداد همان خط نشسته؛ مقدار سطح را از همان برچسب هم‌رنگ بخوان. '
    'جعبه ابزار پوزیشن (Stop: x، Target: y، Risk/reward ratio) را فقط برای کنترل متقابل گزارش کن و هرگز به‌جای سطح خطوط استفاده نکن. '
    'نماد از سربرگ نمودار و واترمارک پس‌زمینه خوانده می‌شود (مثل BTCUSDT یا XAUUSD). '
    'روش سه خط (دقیقاً همین، بدون هیچ منبع دیگری): روی نمودار فقط سه خط افقی کشیده شده است — یکی SL، یکی ENTER (ورود) و یکی TP. '
    '۱) جای و رنگ هر سه خط را پیدا کن: خط ENTER معمولاً آبی، خط SL معمولاً قرمز و خط TP معمولاً سبز یا آبی روشن است؛ برچسب متنی روی خود خط (SL/ENTER/TP) اسم همان خط را تأیید می‌کند. '
    '۲) روی محور قیمت سمت راست، عدد هر خط همان برچسبی است که دقیقاً با همان رنگِ همان خط نوشته شده و روی امتداد همان خط نشسته است؛ '
    'پس عدد ENTER = برچسب هم‌رنگ خط ENTER، عدد SL = برچسب هم‌رنگ خط SL و عدد TP = برچسب هم‌رنگ خط TP؛ هرگز عدد یک خط را برای خط دیگر استفاده نکن و اعداد با رنگ‌های دیگر (سفید، خاکستری، شبکه و High/Low سشن) را نادیده بگیر. '
    '۳) قیمت لایو هم فقط از خود عکس است: رنگ آخرین کندل را ببین؛ اگر کندل آخر نزولی/قرمز است برچسب قرمزِ محور، اگر صعودی/سبز است برچسب سبز و اگر زرد است برچسب زرد را به‌عنوان live برگردان؛ برچسب سفید و Ask را نادیده بگیر. '
    '۴) رنگ ایموجی هر سطح در خروجی = رنگ همان خط و برچسب محور آن (آبی=🔵، قرمز=🟥، سبز=🟢، زرد=🟡). '
    'مثال تأییدشده از نمودار واقعی: در یک نمودار BTCUSDT فروش، خط ENTER آبی است و عدد آبی هم‌رنگ آن روی محور 50,281.50 است پس entry=50281.50؛ '
    'خط SL قرمز است و عدد قرمز هم‌رنگ آن 50,819.83 است پس sl=50819.83؛ خط TP سبز/آبی روشن است و عدد هم‌رنگ آن 46,546.16 است پس tp=46546.16؛ '
    'جهت فروش است چون SL بالای ورود و TP پایین ورود قرار دارد. '
    'اگر رنگ دو خط یکی بود، فقط برچسب متنی روی خود نمودار (SL/ENTER/TP) مشخص می‌کند هر خط کدام سطح است. '
    'قیمت لایو را از هیچ صرافی یا منبعی بیرون عکس نگیر؛ فقط برچسب هم‌رنگ کندل آخر روی همین عکس ملاک است.'
)
