"""Durable, private-repository queue for Telegram content intake updates."""
import copy
import json
import time

QUEUE_PATH = 'content-control/intake-queue.json'
MAX_QUEUE_ITEMS = 500
MAX_QUEUE_BYTES = 750_000
MAX_ATTEMPTS = 3


def _stamp(timestamp=None):
    value = time.time() if timestamp is None else timestamp
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(value))


def _load(fetch_json):
    raw = fetch_json(QUEUE_PATH)
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError('private intake queue is not valid JSON') from exc
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ValueError('private intake queue has an invalid shape')
    return value


def _save(items, put_json, message):
    # Never discard unfinished jobs. Keep only the newest completed audit rows.
    items = list(items)
    while (len(items) > MAX_QUEUE_ITEMS
           or len(json.dumps(items, ensure_ascii=False, indent=2).encode('utf-8')) > MAX_QUEUE_BYTES):
        completed_index = next((i for i, item in enumerate(items)
                                if item.get('status') == 'completed'), None)
        if completed_index is None:
            raise RuntimeError('private intake queue is full; refusing to acknowledge new content')
        items.pop(completed_index)
    put_json(QUEUE_PATH, items, message)


def enqueue(update, kind, fetch_json, put_json, now=None):
    """Persist one Telegram update privately; repeated update IDs are no-ops."""
    if not isinstance(update, dict) or update.get('update_id') is None:
        raise ValueError('Telegram update_id is required for durable intake')
    update_id = str(update['update_id'])
    try:
        numeric_update_id = int(update_id)
    except (TypeError, ValueError) as exc:
        raise ValueError('Telegram update_id must be an integer') from exc
    if numeric_update_id < 0:
        raise ValueError('Telegram update_id must be non-negative')
    items = _load(fetch_json)
    for item in items:
        if str(item.get('update_id')) == update_id:
            return False
    items.append({
        'update_id': update_id,
        'kind': str(kind),
        'update': copy.deepcopy(update),
        'status': 'pending',
        'attempts': 0,
        'created_at': _stamp(now),
    })
    items.sort(key=lambda item: int(item.get('update_id', 0)))
    _save(items, put_json, 'Queue private Telegram intake update')
    return True


def recover_interrupted(fetch_json, put_json, now=None):
    """Quarantine a job interrupted mid-processing; never blindly replay it."""
    items = _load(fetch_json)
    changed = False
    quarantined = []
    for item in items:
        if item.get('status') == 'processing':
            item['status'] = 'needs_review'
            item['last_error'] = 'Worker stopped during processing; inspect the private draft before retrying.'
            item['interrupted_at'] = _stamp(now)
            quarantined.append(copy.deepcopy(item))
            changed = True
    if changed:
        _save(items, put_json, 'Quarantine interrupted private intake jobs')
    return quarantined


def claim_next(fetch_json, put_json, now=None, force_due=False):
    """Durably claim the oldest ready job before performing external work."""
    timestamp = time.time() if now is None else now
    items = _load(fetch_json)
    for item in items:
        status = item.get('status')
        if status == 'processing':
            return None
        if status not in ('pending', 'retry_pending'):
            continue
        due_at = float(item.get('retry_at', 0) or 0)
        if not force_due and due_at > timestamp:
            return None
        item['status'] = 'processing'
        item['attempts'] = int(item.get('attempts', 0)) + 1
        item['started_at'] = _stamp(timestamp)
        _save(items, put_json, 'Claim private Telegram intake update')
        return copy.deepcopy(item)
    return None


def complete(update_id, result, fetch_json, put_json, now=None):
    items = _load(fetch_json)
    for item in items:
        if str(item.get('update_id')) == str(update_id):
            if item.get('status') != 'processing':
                return False
            item['status'] = 'completed'
            item['completed_at'] = _stamp(now)
            item['result'] = str(result or '')[:160]
            item.pop('update', None)
            item.pop('retry_at', None)
            item.pop('last_error', None)
            _save(items, put_json, 'Complete private Telegram intake update')
            return True
    return False


def quarantine(update_id, safe_error, fetch_json, put_json, now=None):
    """Stop automatic retry when an external side effect may already have happened."""
    items = _load(fetch_json)
    for item in items:
        if str(item.get('update_id')) != str(update_id):
            continue
        if item.get('status') != 'processing':
            return None
        item['status'] = 'needs_review'
        item['last_error'] = str(safe_error or 'external side effect outcome is unknown')[:240]
        item['quarantined_at'] = _stamp(now)
        _save(items, put_json, 'Quarantine private intake with unknown delivery outcome')
        return copy.deepcopy(item)
    return None


def fail(update_id, safe_error, fetch_json, put_json, now=None):
    timestamp = time.time() if now is None else now
    items = _load(fetch_json)
    for item in items:
        if str(item.get('update_id')) == str(update_id):
            if item.get('status') != 'processing':
                return None
            attempts = int(item.get('attempts', 0))
            item['last_error'] = str(safe_error or 'processing failed')[:240]
            if attempts >= MAX_ATTEMPTS:
                item['status'] = 'failed'
                item.pop('retry_at', None)
            else:
                item['status'] = 'retry_pending'
                item['retry_at'] = timestamp + min(60, 5 * (2 ** max(0, attempts - 1)))
            item['failed_at'] = _stamp(timestamp)
            _save(items, put_json, 'Record private Telegram intake retry state')
            return copy.deepcopy(item)
    return None


def seconds_until_next_retry(fetch_json, now=None):
    timestamp = time.time() if now is None else now
    items = _load(fetch_json)
    for item in items:
        status = item.get('status')
        if status == 'processing':
            return None
        if status == 'pending':
            return 0
        if status == 'retry_pending':
            return max(0, float(item.get('retry_at', 0) or 0) - timestamp)
    return None
