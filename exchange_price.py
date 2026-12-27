"""Free live-price lookup for trade reports (no API key, no paid plan).

The chart's printed Bid label is only as fresh as the screenshot. When the
symbol maps to a public ticker we prefer the exchange's current price;
otherwise callers keep the chart reading. Everything here is best-effort:
any failure returns None and the caller falls back to the chart.

Sources (all free, no key required):
- Binance public ticker for USDT pairs (e.g. BTCUSDT, ETHUSDT) and other
  Binance symbols: https://api.binance.com/api/v3/ticker/price
- Stooq daily-close CSV as a last resort for mapped symbols
  (e.g. XAUUSD -> XAUUSD, EURUSD -> EURUSD): https://stooq.com/q/l/
"""
import json
import re
import urllib.request

_BINANCE_TICKER = 'https://api.binance.com/api/v3/ticker/price?symbol={symbol}'
_STOOQ_QUOTE = 'https://stooq.com/q/l/?s={symbol}&f=sd2t2ohlcv&h&e=csv'
_SYMBOL_RE = re.compile(r'^[A-Z0-9]{3,12}$')

# Symbols Stooq can quote directly (already in Stooq's naming).
_STOOQ_SYMBOLS = {
    'XAUUSD': 'xauusd', 'XAGUSD': 'xagusd', 'EURUSD': 'eurusd',
    'GBPUSD': 'gbpusd', 'USDJPY': 'usdjpy', 'AUDUSD': 'audusd',
    'USDCAD': 'usdcad', 'USDCHF': 'usdchf', 'NZDUSD': 'nzdusd',
    'WTIUSD': 'cl.f', 'USOIL': 'cl.f', 'BRENT': 'cb.f',
    'SPX500': 'spx500', 'US30': 'dji', 'NAS100': 'ndq',
    'BTCUSD': 'btcusd', 'ETHUSD': 'ethusd',
}

_TIMEOUT = 8


def _get_text(url):
    request = urllib.request.Request(url, headers={'User-Agent': 'ForexinTradeReport/1.0'})
    with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
        return response.read().decode('utf-8', 'replace')


def _binance_price(symbol):
    try:
        payload = json.loads(_get_text(_BINANCE_TICKER.format(symbol=symbol)))
        price = float(payload.get('price'))
        return price if price > 0 else None
    except Exception:
        return None


def _stooq_price(symbol):
    stooq_symbol = _STOOQ_SYMBOLS.get(symbol)
    if not stooq_symbol:
        return None
    try:
        text = _get_text(_STOOQ_QUOTE.format(symbol=stooq_symbol))
        lines = [ln for ln in text.strip().splitlines() if ln.strip()]
        if len(lines) < 2:
            return None
        columns = lines[1].split(',')
        header = lines[0].split(',')
        close_idx = header.index('Close') if 'Close' in header else 5
        price = float(columns[close_idx])
        return price if price > 0 else None
    except Exception:
        return None


def fetch_live_price(symbol):
    """Return the current exchange price for a chart symbol, or None.

    Binance is tried first for symbols it lists (all *USDT pairs and other
    Binance symbols); Stooq covers forex/metals/indices. Unknown symbols
    return None so the caller keeps the price printed on the chart.
    """
    cleaned = re.sub(r'[^A-Za-z0-9]', '', str(symbol or '')).upper()
    if not cleaned or not _SYMBOL_RE.match(cleaned):
        return None
    price = _binance_price(cleaned)
    if price is None:
        price = _stooq_price(cleaned)
    return price
