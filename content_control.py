"""Small, GitHub-backed content control center used by the content agent."""
import json
import time
from typing import Any, Dict, List

INDEX_PATH = 'content-control/index.json'
DRAFT_DIR = 'content-control/drafts/'
ARCHIVE_PATH = 'content-control/archive/index.json'
KNOWLEDGE_PATH = 'content-control/knowledge/index.json'
CONTENT_STATUSES = ('received', 'analyzing', 'draft_ready', 'draft', 'waiting_for_approval',
                    'needs_edit', 'approved', 'rendering', 'published', 'archived', 'rejected', 'failed')


def draft_path(package_id: str) -> str:
    return DRAFT_DIR + package_id + '.json'


def load_index(fetch_json) -> List[Dict[str, Any]]:
    raw = fetch_json(INDEX_PATH)
    if not raw:
        return []
    try:
        return json.loads(raw)
    except Exception:
        return []


def save_package(package: Dict[str, Any], fetch_json, put_json) -> None:
    package_id = package['id']
    package['updated_at'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    put_json(draft_path(package_id), package, 'Save content package draft')
    index = load_index(fetch_json)
    index = [item for item in index if item.get('id') != package_id]
    index.insert(0, {'id': package_id, 'slug': package.get('slug'), 'title': package.get('article', {}).get('title'),
                     'status': package.get('status', 'draft'), 'score': package.get('quality', {}).get('score', 0),
                     'updated_at': package['updated_at'],
                     'last_error': package.get('last_error', '')})
    put_json(INDEX_PATH, index[:300], 'Update content control index')
    # Drafts stay only in the draft index. Approved packages are the only
    # records allowed into the durable asset archive and assistant knowledge.
    if package.get('status') in ('approved', 'published'):
        archive = _load_list(fetch_json, ARCHIVE_PATH)
        archive = [item for item in archive if item.get('id') != package_id]
        archive.insert(0, {
            'id': package_id, 'slug': package.get('slug'),
            'title': package.get('article', {}).get('title', ''),
            'status': package.get('status'),
            'category': package.get('article', {}).get('category', 'آموزش'),
            'keywords': package.get('article', {}).get('keywords', []),
            'source': package.get('source', {}),
            'visuals': package.get('visuals', {}),
            'platforms': package.get('platforms', {}),
            'article_path': 'articles/' + package.get('slug', package_id) + '.html',
            'updated_at': package['updated_at'],
        })
        put_json(ARCHIVE_PATH, archive[:500], 'Update approved content archive')
        knowledge = _load_list(fetch_json, KNOWLEDGE_PATH)
        knowledge = [item for item in knowledge if item.get('id') != package_id]
        article = package.get('article', {})
        knowledge.insert(0, {
            'id': package_id, 'title': article.get('title', ''),
            'category': article.get('category', 'آموزش'),
            'keywords': article.get('keywords', []),
            'text': ('\n'.join(str(x) for x in article.get('body', [])) + '\n' + str(article.get('excerpt', '')))[:20000],
            'source_url': package.get('source', {}).get('url', ''),
            'status': package.get('status'),
            'safe_for_assistant': True,
            'updated_at': package['updated_at'],
        })
        put_json(KNOWLEDGE_PATH, knowledge[:500], 'Update approved assistant knowledge')


def _load_list(fetch_json, path: str) -> List[Dict[str, Any]]:
    raw = fetch_json(path)
    if not raw:
        return []
    try:
        value = json.loads(raw)
        return value if isinstance(value, list) else []
    except Exception:
        return []


MIN_APPROVAL_SCORE = 90
REQUIRED_APPROVAL_CHECKS = frozenset({
    'risk_notice', 'keywords', 'body', 'hook_strength', 'cta',
    'platform_captions', 'cover', 'subtitle_safe_frame', 'not_duplicate', 'video_technical',
})


def quality_gate_passed(package: Dict[str, Any]) -> bool:
    quality = package.get('quality') or {}
    audit = quality.get('audit') or {}
    checks = audit.get('checks')
    score = quality.get('score')
    return (
        quality.get('blocked') is False
        and quality.get('needs_review') is False
        and audit.get('passed') is True
        and audit.get('blocked') is False
        and isinstance(score, (int, float))
        and not isinstance(score, bool)
        and score >= MIN_APPROVAL_SCORE
        and isinstance(checks, dict)
        and REQUIRED_APPROVAL_CHECKS.issubset(checks)
        and all(checks.get(key) is True for key in REQUIRED_APPROVAL_CHECKS)
        and all(value is True for value in checks.values())
    )


def set_status(package: Dict[str, Any], status: str, reviewer: str = '') -> Dict[str, Any]:
    if status not in CONTENT_STATUSES:
        raise ValueError('invalid content status')
    if status == 'approved' and not quality_gate_passed(package):
        raise ValueError('quality gate incomplete or blocked approval')
    previous = package.get('status', 'draft')
    package['status'] = status
    package.setdefault('status_history', []).append({
        'from': previous, 'to': status, 'by': reviewer or 'system',
        'at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    })
    if status == 'approved':
        package.setdefault('publishing', {})['approved_by'] = reviewer or None
        package['publishing']['approved_at'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()) if reviewer else None
    return package


def summary(index: List[Dict[str, Any]]) -> str:
    counts = {s: sum(1 for x in index if x.get('status') == s) for s in CONTENT_STATUSES}
    return ('📊 مرکز کنترل محتوا\n\n'
            f"📥 دریافتی: {counts['received']} | 🔎 درحال تحلیل: {counts['analyzing']}\n"
            f"📝 پیش‌نویس: {counts['draft'] + counts['draft_ready']} | ⏳ منتظر تأیید: {counts['waiting_for_approval']}\n"
            f"✅ تأییدشده: {counts['approved']} | 🚀 منتشرشده: {counts['published']}\n"
            f"✏️ نیازمند اصلاح: {counts['needs_edit']} | ❌ خطا: {counts['failed']}\n\n"
            'انتشار شبکه‌های اجتماعی فعلاً فقط پس از تأیید مدیر انجام می‌شود.\n'
            '🗂 آرشیو دارایی‌ها و نمایه دانش با هر بسته به‌روزرسانی می‌شوند.')
