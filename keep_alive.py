"""Lightweight HTTP server for keeping Render web services awake."""

import os
from threading import Thread

from flask import Flask, jsonify

app = Flask(__name__)


@app.route("/")
def home():
    return "ok"


@app.route("/health")
def health():
    return jsonify({"status": "ok"})


def run():
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port, use_reloader=False)


def keep_alive():
    t = Thread(target=run, daemon=True)
    t.start()
