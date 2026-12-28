"""Lightweight HTTP server for keeping Render web services awake."""

import os
from threading import Event, Thread

from flask import Flask, jsonify

app = Flask(__name__)
discord_ready = Event()


@app.route("/")
def home():
    return "ok"


@app.route("/health")
def health():
    return jsonify({"status": "ok"})


@app.route("/ready")
def ready():
    connected = discord_ready.is_set()
    return jsonify({
        "status": "ready" if connected else "disconnected",
        "revision": os.getenv("RENDER_GIT_COMMIT", "")[:12],
    }), 200 if connected else 503


def run():
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port, use_reloader=False)


def keep_alive():
    t = Thread(target=run, daemon=True)
    t.start()
