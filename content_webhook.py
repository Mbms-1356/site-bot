import os

from flask import Flask, jsonify, request

import content_agent

WEBHOOK_SECRET = os.environ.get('WEBHOOK_SECRET', '').strip()
if not WEBHOOK_SECRET:
    raise RuntimeError('WEBHOOK_SECRET is required')

app = Flask(__name__)


@app.get('/healthz')
def healthz():
    return jsonify(ok=True, service='content'), 200


@app.post('/telegram/<secret>')
def telegram(secret):
    if secret != WEBHOOK_SECRET:
        return jsonify(ok=False), 404
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(ok=False, error='invalid json'), 400
    try:
        # process_once acknowledges callback queries before slow GitHub, RSS,
        # OCR, or LLM operations.
        content_agent.process_once([payload])
        return jsonify(ok=True), 200
    except Exception as exc:
        print('content-webhook-failed:', content_agent.safe_error(exc))
        return jsonify(ok=False), 500


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', '8080')))
