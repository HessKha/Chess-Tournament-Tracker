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
