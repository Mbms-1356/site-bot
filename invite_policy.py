import hashlib
import hmac


def is_admin_user(user_id, configured_admin_id):
    """Authorize only an explicitly configured numeric admin; never bootstrap from /start."""
    if configured_admin_id is None:
        return False
    try:
        return int(user_id) == int(configured_admin_id)
    except (TypeError, ValueError):
        return False


def record_unique_invitee(record, inviter_id, invited_user_id, secret):
    """Count a referral once without persisting the invitee's raw Telegram ID."""
    if not isinstance(record, dict) or not secret:
        return False
    try:
        if int(inviter_id) == int(invited_user_id):
            return False
        count = max(0, int(record.get('count', 0)))
    except (TypeError, ValueError):
        return False
    if record.get('ok') or count >= 2:
        return False

    digest = hmac.new(
        str(secret).encode('utf-8'),
        str(int(invited_user_id)).encode('ascii'),
        hashlib.sha256,
    ).hexdigest()
    hashes = record.setdefault('member_hashes', [])
    if not isinstance(hashes, list):
        hashes = record['member_hashes'] = []
    if digest in hashes:
        return False

    hashes.append(digest)
    record['count'] = count + 1
    return True
