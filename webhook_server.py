import importlib
import os

from flask import Flask, jsonify, request

SERVICE = os.environ.get('SERVICE', 'signals').strip().lower()
WEBHOOK_SECRET = os.environ.get('WEBHOOK_SECRET', '').strip()
MODULE = {'signals': 'bot', 'site': 'bot2'}.get(SERVICE)
if not MODULE:
    raise RuntimeError('SERVICE must be signals or site')
if not WEBHOOK_SECRET:
    raise RuntimeError('WEBHOOK_SECRET is required')

module = importlib.import_module(MODULE)
bot = module.bot
app = Flask(__name__)


@app.get('/healthz')
def healthz():
    return jsonify(ok=True, service=SERVICE), 200


@app.post('/telegram/<secret>')
def telegram(secret):
    if secret != WEBHOOK_SECRET:
        return jsonify(ok=False), 404
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(ok=False, error='invalid json'), 400
    try:
        update = module.types.Update.de_json(payload)
        bot.process_new_updates([update])
        return jsonify(ok=True), 200
    except Exception:
        module.log.exception('webhook update failed service=%s', SERVICE)
        return jsonify(ok=False), 500


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', '8080')))
