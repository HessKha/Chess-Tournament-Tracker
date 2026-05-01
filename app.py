"""
FFE Tournament Tracker — Flask backend
Run: python app.py
Then open http://localhost:5000
"""
import json
import threading
from flask import Flask, jsonify, request, render_template
from scraper import scrape_tournament

app = Flask(__name__, template_folder='templates')

# Simple in-process cache: {ref: data}
_cache = {}
_cache_lock = threading.Lock()

# ── Notification module (optional — safe to run without .env) ──
try:
    from config import CONFIG
    from notifications import init_notif, detect_and_notify, flush_pending_queue
    from notifications.routes import notif_bp
    app.register_blueprint(notif_bp)
    init_notif(CONFIG)
    _notif_enabled = True
except Exception as _notif_err:
    _notif_enabled = False
    import sys
    print(f'[WARN] Notifications disabled: {_notif_err}', file=sys.stderr)


@app.route('/')
def index():
    return render_template('index.html')


@app.route('/api/tournament/<ref>')
def api_tournament(ref):
    """
    GET /api/tournament/<ref>
    Optional query param: ?refresh=1 to bypass cache.
    """
    refresh = request.args.get('refresh', '0') == '1'
    with _cache_lock:
        if not refresh and ref in _cache:
            return jsonify(_cache[ref])

    try:
        data = scrape_tournament(ref)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

    with _cache_lock:
        _cache[ref] = data

    # ── Notifications (only on explicit refresh, never blocking) ──
    if _notif_enabled and refresh and CONFIG.get('flush_on_refresh'):
        try:
            detect_and_notify(ref, data)
            flush_pending_queue()
        except Exception as e:
            app.logger.error(f'Notification pipeline error: {e}')

    return jsonify(data)


@app.route('/api/cache/clear')
def clear_cache():
    with _cache_lock:
        _cache.clear()
    return jsonify({'ok': True})


if __name__ == '__main__':
    print("FFE Tournament Tracker")
    print("Open http://localhost:5000 in your browser")
    app.run(debug=False, host='0.0.0.0', port=5000)
