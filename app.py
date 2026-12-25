#!/usr/bin/env python3
"""Local web UI and API for 视频号取片器."""

from __future__ import annotations

import argparse
import os
import traceback
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file, send_from_directory

from core import APP_DIR, CaptureEngine, DEFAULT_MAX_SECONDS


STATIC_DIR = APP_DIR / "static"
app = Flask(__name__, static_folder=None)
app.json.ensure_ascii = False
engine = CaptureEngine()


def payload() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def as_bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "no", "off", "")
    return bool(value)


@app.get("/")
def index():
    return send_file(STATIC_DIR / "index.html", mimetype="text/html", conditional=False, max_age=0)


@app.get("/assets/<path:name>")
def assets(name: str):
    return send_from_directory(STATIC_DIR, name, conditional=False, max_age=0)


@app.get("/favicon.ico")
def favicon():
    p = STATIC_DIR / "favicon.svg"
    if p.exists():
        return send_file(p, mimetype="image/svg+xml", conditional=False, max_age=3600)
    abort(404)


@app.get("/api/health")
def health():
    return jsonify({"ok": True, "name": "wx-video-capture", "version": 2})


@app.get("/api/status")
def api_status():
    try:
        return jsonify(engine.status())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.get("/api/desktop/windows")
def api_windows():
    try:
        d = engine.desktop_status(fresh=True)
        return jsonify({"ok": True, **d})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.get("/api/captures")
def api_captures():
    try:
        return jsonify(
            {
                "ok": True,
                "items": engine.list_captures(),
                "deletion_supported": True,
            }
        )
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.get("/api/captures/<cid>")
def api_capture(cid: str):
    try:
        return jsonify({"ok": True, "capture": engine.detail(cid)})
    except (KeyError, FileNotFoundError, ValueError) as e:
        return jsonify({"ok": False, "error": str(e) or "找不到这条收录"}), 404
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.post("/api/phone/start")
def api_phone_start():
    d = payload()
    try:
        r = engine.start_capture(
            "android",
            title=d.get("title") or "",
            max_seconds=int(d.get("max_seconds") or DEFAULT_MAX_SECONDS),
            auto_finalize=as_bool(d.get("auto_finalize"), True),
            transcribe=as_bool(d.get("transcribe"), True),
            auto_end=as_bool(d.get("auto_end"), True),
        )
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.post("/api/desktop/start")
def api_desktop_start():
    d = payload()
    try:
        wid = int(d.get("window_id") or 0)
        if not wid:
            raise ValueError("请先选择一个电脑版微信窗口")
        r = engine.start_capture(
            "desktop",
            title=d.get("title") or "",
            window_id=wid,
            max_seconds=int(d.get("max_seconds") or DEFAULT_MAX_SECONDS),
            auto_finalize=as_bool(d.get("auto_finalize"), True),
            transcribe=as_bool(d.get("transcribe"), True),
            auto_end=as_bool(d.get("auto_end"), True),
        )
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.post("/api/stop")
def api_stop():
    try:
        r = engine.stop_capture()
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.delete("/api/captures/<cid>")
def api_capture_delete(cid: str):
    """Delete one capture. The folder is moved to the macOS Trash."""
    try:
        return jsonify(engine.delete_capture(cid))
    except (KeyError, FileNotFoundError, ValueError):
        return jsonify({"ok": False, "error": "找不到这条收录"}), 404
    except RuntimeError as e:
        return jsonify({"ok": False, "error": str(e)}), 409
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.get("/api/trash")
def api_trash():
    try:
        return jsonify(engine.list_trash())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.post("/api/trash/<cid>/restore")
def api_trash_restore(cid: str):
    try:
        return jsonify(engine.restore_trash_item(cid))
    except (KeyError, FileNotFoundError, ValueError):
        return jsonify({"ok": False, "error": "回收站里找不到这条收录"}), 404
    except RuntimeError as e:
        return jsonify({"ok": False, "error": str(e)}), 409
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.delete("/api/trash/<cid>")
def api_trash_purge(cid: str):
    try:
        return jsonify(engine.purge_trash_item(cid))
    except (KeyError, FileNotFoundError, ValueError):
        return jsonify({"ok": False, "error": "回收站里找不到这条收录"}), 404
    except RuntimeError as e:
        return jsonify({"ok": False, "error": str(e)}), 409
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.post("/api/trash/empty")
def api_trash_empty():
    try:
        return jsonify(engine.empty_trash())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.post("/api/phone/open")
def api_phone_open():
    try:
        return jsonify(engine.open_phone_wechat())
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.post("/api/captures/<cid>/trim")
def api_capture_trim(cid: str):
    d = payload()
    try:
        start = float(d.get("start"))
        end = float(d.get("end"))
        r = engine.recut(cid, start, end, transcribe=as_bool(d.get("transcribe"), True))
        return jsonify(r)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.get("/media/<cid>/<path:rel>")
def media(cid: str, rel: str):
    try:
        cdir = engine.capture_dir(cid)
        target = (cdir / rel).resolve()
        if cdir != target and cdir not in target.parents:
            abort(404)
        if not target.is_file():
            abort(404)
        return send_file(target, conditional=True, max_age=0)
    except (ValueError, FileNotFoundError):
        abort(404)


@app.errorhandler(404)
def not_found(e):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "接口或收录不存在"}), 404
    return "Not found", 404


@app.errorhandler(500)
def server_error(e):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "服务器内部错误"}), 500
    return "Server error", 500


def main():
    parser = argparse.ArgumentParser(description="视频号取片器 local server")
    parser.add_argument("--host", default=os.environ.get("WXV_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("WXV_PORT", "18762")))
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    print(f"视频号取片器 → http://{args.host}:{args.port}", flush=True)
    app.run(host=args.host, port=args.port, debug=args.debug, use_reloader=False, threaded=True)


if __name__ == "__main__":
    main()
