"""Read-only health checks for the Forexin ecosystem.

The script never publishes content and never changes secrets. It optionally sends
only a short summary to the configured admin Telegram chat.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

SITE_URL = os.getenv('SITE_URL', 'https://mbms-1356.github.io/forexin-site-/').rstrip('/')
TELEGRAM_TOKEN = os.getenv('TOKEN_SIGNALS', '').strip()
ADMIN_CHAT_ID = os.getenv('CONTENT_ADMIN_CHAT_ID', '').strip() or '227491135'


def get(url, timeout=15, headers=None):
    request = urllib.request.Request(url, headers=headers or {'User-Agent': 'ForexinHealthCheck/1.0'})
    started = time.time()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(2048)
            return {'ok': 200 <= response.status < 400, 'status': response.status,
                    'ms': round((time.time() - started) * 1000), 'bytes': len(body)}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {'ok': False, 'error': str(exc)[:160], 'ms': round((time.time() - started) * 1000)}


def check_telegram():
    if not TELEGRAM_TOKEN:
        return {'ok': None, 'skipped': True, 'reason': 'TOKEN_SIGNALS is not configured'}
    return get(f'https://api.telegram.org/bot{TELEGRAM_TOKEN}/getMe')


def run_checks():
    return {
        'site': get(SITE_URL + '/'),
        'chart': get(SITE_URL + '/chart.html'),
        'sitemap': get(SITE_URL + '/sitemap.xml'),
        'github_api': get('https://api.github.com/repos/Mbms-1356/site-bot', headers={'User-Agent': 'ForexinHealthCheck/1.0', 'Accept': 'application/vnd.github+json'}),
        'telegram': check_telegram(),
        'nobitex': get('https://api.nobitex.ir/market/stats?srcCurrency=usdt&dstCurrency=rls'),
    }


def send_alert(text):
    if not TELEGRAM_TOKEN:
        return False
    payload = json.dumps({'chat_id': ADMIN_CHAT_ID, 'text': text, 'disable_web_page_preview': True}).encode()
    request = urllib.request.Request(
        f'https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage', data=payload,
        headers={'Content-Type': 'application/json', 'User-Agent': 'ForexinHealthCheck/1.0'})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return 200 <= response.status < 300
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def format_report(results):
    labels = {'site': 'سایت', 'chart': 'چارت', 'sitemap': 'Sitemap', 'github_api': 'GitHub',
              'telegram': 'Telegram', 'nobitex': 'Nobitex'}
    lines = ['🩺 گزارش سلامت Forexin', '']
    failures = []
    critical_failures = []
    critical = {'site', 'chart', 'sitemap', 'github_api', 'telegram'}
    for key, result in results.items():
        state = '✅ سالم' if result.get('ok') is True else ('⏭ رد شد' if result.get('skipped') else '❌ مشکل')
        lines.append(f"{state} {labels[key]} — {result.get('ms', '?')}ms")
        if result.get('ok') is False:
            failures.append(key)
            if key in critical:
                critical_failures.append(key)
    lines.extend(['', 'بروزرسانی: ' + time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())])
    return '\n'.join(lines), failures, critical_failures


if __name__ == '__main__':
    checks = run_checks()
    report, failures, critical_failures = format_report(checks)
    print(json.dumps({'checks': checks, 'failures': failures,
                      'critical_failures': critical_failures, 'report': report},
                     ensure_ascii=False, indent=2))
    if failures and os.getenv('HEALTH_ALERT', '1') == '1':
        send_alert(report)
    # External market APIs can be temporarily unreachable; report them but do
    # not make the entire monitoring workflow fail. Core availability failures
    # still produce a failed Workflow for dependable alerting.
    sys.exit(1 if critical_failures else 0)
