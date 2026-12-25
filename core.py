"""Core helpers for the WeChat Channels capture desk.

The app deliberately records what is shown by the official WeChat client. It
does not call private WeChat APIs, download media URLs, or bypass access
controls. A capture becomes a normal, local MP4 that can be handed to an LLM.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import threading
import time
import traceback
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any


APP_DIR = Path(__file__).resolve().parent
CAPTURES_DIR = Path(os.environ.get("WXV_CAPTURES_DIR", APP_DIR / "captures")).resolve()
STATE_DIR = APP_DIR / "runtime"
DEFAULT_MAX_SECONDS = 1800
MAX_SECONDS_CEILING = 7200

TOOL_NAMES = ("adb", "scrcpy", "ffmpeg", "ffprobe")


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _which(name: str) -> str | None:
    env_map = {
        "adb": "WXV_ADB",
        "scrcpy": "WXV_SCRCPY",
        "ffmpeg": "WXV_FFMPEG",
        "ffprobe": "WXV_FFPROBE",
    }
    override = os.environ.get(env_map[name])
    candidates = []
    if override:
        candidates.append(Path(override))
    if name == "adb":
        candidates += [APP_DIR / "bin" / "adb", Path("/opt/homebrew/bin/adb"), Path("/usr/local/bin/adb")]
    elif name == "scrcpy":
        candidates += [Path("/opt/homebrew/bin/scrcpy"), Path("/usr/local/bin/scrcpy")]
    elif name in ("ffmpeg", "ffprobe"):
        candidates += [Path("/opt/homebrew/bin") / name, Path("/usr/local/bin") / name]
    found = shutil.which(name)
    if found:
        candidates.append(Path(found))
    for path in candidates:
        if path and path.exists():
            return str(path)
    return None


def _child_env() -> dict[str, str]:
    env = os.environ.copy()
    extra = []
    for name in TOOL_NAMES:
        p = _which(name)
        if p:
            extra.append(str(Path(p).parent))
    if extra:
        env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
    adb = _which("adb")
    if adb:
        env["ADB"] = adb
    server = APP_DIR / "bin" / "scrcpy-server"
    if server.exists() and "SCRCPY_SERVER_PATH" not in env:
        env["SCRCPY_SERVER_PATH"] = str(server)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _run(cmd: list[str], timeout: float = 30, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        timeout=timeout,
        env=env or _child_env(),
    )


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _fmt_time(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    m = int(seconds // 60)
    s = seconds - m * 60
    return f"{m:02d}:{s:04.1f}"


def _fmt_clock(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _find_font(size: int):
    try:
        from PIL import ImageFont

        for p in (
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ):
            if Path(p).exists():
                return ImageFont.truetype(p, size)
    except Exception:
        pass
    return None


def probe_media(path: str | Path) -> dict[str, Any]:
    ffprobe = _which("ffprobe")
    if not ffprobe:
        raise RuntimeError("找不到 ffprobe（请先安装 ffmpeg）")
    p = _run(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        timeout=20,
    )
    if p.returncode != 0:
        raise RuntimeError(f"ffprobe 无法读取文件：{p.stderr.strip()[-400:]}")
    obj = json.loads(p.stdout or "{}")
    streams = obj.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    duration = _safe_float(obj.get("format", {}).get("duration"))
    if not duration and video:
        duration = _safe_float(video.get("duration"))
    result: dict[str, Any] = {
        "path": str(path),
        "duration": round(duration, 3),
        "size": int(_safe_float(obj.get("format", {}).get("size"))),
        "format": obj.get("format", {}).get("format_name", ""),
        "video": None,
        "audio": None,
    }
    if video:
        result["video"] = {
            "codec": video.get("codec_name"),
            "width": int(video.get("width") or 0),
            "height": int(video.get("height") or 0),
            "avg_frame_rate": video.get("avg_frame_rate"),
            "pix_fmt": video.get("pix_fmt"),
        }
    if audio:
        result["audio"] = {
            "codec": audio.get("codec_name"),
            "sample_rate": int(_safe_float(audio.get("sample_rate"))),
            "channels": int(_safe_float(audio.get("channels"))),
        }
    return result


def _audio_activity(raw: Path, duration: float) -> dict[str, Any]:
    """Find continuous audio/speech clusters using ffmpeg's silence detector.

    The goal is only a useful initial guess. The user can always correct the
    two cut points in the UI before exporting.
    """
    ffmpeg = _which("ffmpeg")
    if not ffmpeg or not duration:
        return {"found": False, "runs": [], "chosen": None}
    p = _run(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(raw),
            "-vn",
            "-af",
            "silencedetect=noise=-38dB:d=0.30",
            "-f",
            "null",
            "-",
        ],
        timeout=80,
    )
    log = p.stderr or ""
    events: list[tuple[str, float]] = []
    for line in log.splitlines():
        m = re.search(r"silence_(start|end):\s*([0-9.]+)", line)
        if m:
            events.append((m.group(1), float(m.group(2))))
    if not events:
        return {"found": False, "runs": [], "chosen": None}
    events.sort(key=lambda x: x[1])
    # Complement of silence intervals = times with something audible.
    audible: list[tuple[float, float]] = []
    cursor = 0.0
    is_silent = False
    silence_start = 0.0
    for kind, t in events:
        t = max(0.0, min(duration, t))
        if kind == "start" and not is_silent:
            if t - cursor > 0.16:
                audible.append((cursor, t))
            is_silent = True
            silence_start = t
        elif kind == "end" and is_silent:
            # A very short "silence" is just speech energy dipping.
            if t - silence_start >= 0.28:
                cursor = t
            is_silent = False
    if not is_silent and duration - cursor > 0.16:
        audible.append((cursor, duration))

    # Merge small speech pauses into one utterance cluster.
    merged: list[list[float]] = []
    for start, end in audible:
        if end - start < 0.16:
            continue
        if merged and start - merged[-1][1] <= 0.80:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    runs = [[round(s, 3), round(e, 3)] for s, e in merged]
    if not runs:
        return {"found": False, "runs": [], "chosen": None}
    # The first long cluster is usually the video's main speech. A replay
    # after end-of-video tends to be a shorter second cluster.
    chosen = max(runs, key=lambda r: (r[1] - r[0], -r[0]))
    return {"found": True, "runs": runs, "chosen": chosen}


def _scene_cuts(raw: Path) -> list[float]:
    ffmpeg = _which("ffmpeg")
    if not ffmpeg:
        return []
    try:
        p = _run(
            [
                ffmpeg,
                "-hide_banner",
                "-i",
                str(raw),
                "-vf",
                "select='gt(scene,0.22)',showinfo",
                "-an",
                "-f",
                "null",
                "-",
            ],
            timeout=90,
        )
    except Exception:
        return []
    out: set[float] = set()
    for m in re.finditer(r"pts_time:([0-9.]+)", p.stderr or ""):
        t = round(float(m.group(1)), 3)
        if t > 0.05:
            out.add(t)
    return sorted(out)[:400]


def suggest_trim(raw: Path, probe: dict[str, Any]) -> dict[str, Any]:
    duration = float(probe.get("duration") or 0)
    result: dict[str, Any] = {
        "start": 0.0,
        "end": round(max(0.0, duration - 0.2), 3),
        "confidence": "low",
        "reason": "未发现清晰的语音起止点，先保留整段录制；请手动确认首尾。",
        "cuts": [],
        "audio_runs": [],
    }
    if duration <= 0.2:
        result["end"] = round(duration, 3)
        return result
    cuts = _scene_cuts(raw)
    activity = _audio_activity(raw, duration)
    result["cuts"] = cuts
    result["audio_runs"] = activity.get("runs") or []
    if not activity.get("found") or not activity.get("chosen"):
        result["start"] = 0.0
        result["end"] = round(duration, 3)
        return result
    speech_start, speech_end = (float(x) for x in activity["chosen"])
    # Snap the start to an earlier visual cut so an intro title card is kept.
    before = [c for c in cuts if speech_start - 2.4 <= c <= speech_start - 0.2]
    start = min(before) if before else max(0.0, speech_start - 0.9)
    # Extend through a visual cut just after the final word, when present.
    after = [c for c in cuts if speech_end + 0.05 <= c <= speech_end + 1.3]
    end = min(after) if after else min(duration, speech_end + 0.45)
    if end - start < 1.0:
        start = max(0.0, speech_start - 0.8)
        end = min(duration, speech_end + 0.8)
    result.update(
        {
            "start": round(max(0.0, min(start, duration)), 3),
            "end": round(max(0.0, min(end, duration)), 3),
            "confidence": "medium",
            "reason": "按第一段较连续的声音活动估算，并向相邻的画面切换点吸附。自动裁切仅为初稿，可在详情里微调。",
        }
    )
    return result


class CountdownTracker:
    """Recognise a shrinking on-screen time remaining and signal near the end.

    WeChat shows a remaining-time label at the lower right of some long videos.
    OCR can occasionally miss a digit or misread a glyph, so one reading is
    never enough: the same position has to count down at least twice before it
    can trigger. If the countdown later jumps back up after having reached the
    end, that is also treated as a loop/restart signal.
    """

    def __init__(self) -> None:
        self.current: dict[str, Any] | None = None
        self.observations = 0

    def observe(self, candidate: dict[str, Any] | None, now: float) -> dict[str, Any] | None:
        if not candidate:
            if self.current and now - self.current["last_seen"] > 6.0:
                self.current = None
            return None
        remaining = int(candidate["remaining"])
        x = float(candidate.get("x", 0.0))
        y = float(candidate.get("y", 0.0))
        if self.current is None or now - self.current["last_seen"] > 6.0 or abs(x - self.current["x"]) > 0.075 or abs(y - self.current["y"]) > 0.075:
            self.current = {
                "remaining": remaining,
                "x": x,
                "y": y,
                "first_seen": now,
                "last_seen": now,
                "decreases": 0,
                "min_remaining": remaining,
                "history": [remaining],
            }
            return None
        cur = self.current
        prev = int(cur["remaining"])
        dt = max(0.05, now - cur["last_seen"])
        cur["last_seen"] = now
        if remaining < prev:
            drop = prev - remaining
            if drop <= max(4, dt * 2.5 + 2):
                cur["remaining"] = remaining
                cur["decreases"] += 1
                cur["min_remaining"] = min(cur["min_remaining"], remaining)
                cur["history"].append(remaining)
                cur["history"] = cur["history"][-12:]
            else:
                self.current = {
                    "remaining": remaining,
                    "x": x,
                    "y": y,
                    "first_seen": now,
                    "last_seen": now,
                    "decreases": 0,
                    "min_remaining": remaining,
                    "history": [remaining],
                }
                return None
        elif remaining > prev:
            # A jump upwards after a trustworthy countdown means the player
            # looped or moved to another video; stop before recording that.
            if cur["decreases"] >= 2 and (cur["min_remaining"] <= 3 or remaining - prev >= 10):
                cur["history"].append(remaining)
                return {
                    "method": "countdown",
                    "signal": "countdown_reset",
                    "remaining": remaining,
                    "previous_remaining": prev,
                    "decreases": cur["decreases"],
                    "readings": cur["history"][-12:],
                }
            self.current = {
                "remaining": remaining,
                "x": x,
                "y": y,
                "first_seen": now,
                "last_seen": now,
                "decreases": 0,
                "min_remaining": remaining,
                "history": [remaining],
            }
            return None
        if cur["decreases"] >= 1 and remaining <= 2:
            return {
                "method": "countdown",
                "signal": "countdown_reached_zero",
                "remaining": remaining,
                "decreases": cur["decreases"],
                "readings": cur["history"][-12:],
            }
        return None


def _parse_ocr_lines(stdout: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw_line in (stdout or "").splitlines():
        parts = raw_line.split("\t", 4)
        if len(parts) != 5:
            continue
        try:
            rows.append(
                {
                    "x": float(parts[0]),
                    "y": float(parts[1]),
                    "w": float(parts[2]),
                    "h": float(parts[3]),
                    "text": parts[4].strip(),
                }
            )
        except Exception:
            continue
    return rows


def _find_countdown_candidates(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Find mm:ss labels in the lower-right player area (not the status clock)."""
    out: list[dict[str, Any]] = []
    for row in rows:
        # The real player label sits just left of the "听/弹" controls near
        # the lower-right corner. Keep this tight: chat lists also contain
        # clock-like strings (e.g. "15:17") at x≈0.46, which are not timers.
        if row["x"] < 0.52 or row["y"] < 0.18 or row["y"] > 0.48:
            continue
        text = row.get("text") or ""
        for m in re.finditer(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)", text):
            minutes = int(m.group(1))
            seconds = int(m.group(2))
            if seconds >= 60 or minutes > 180:
                continue
            out.append(
                {
                    "remaining": minutes * 60 + seconds,
                    "x": float(row["x"]),
                    "y": float(row["y"]),
                    "text": m.group(0),
                    "raw": text,
                }
            )
    # Prefer the rightmost/bottommost label when more than one exists.
    out.sort(key=lambda c: (c["x"], -c["y"]), reverse=True)
    return out


class CaptureEngine:
    def __init__(self, captures_dir: str | Path | None = None):
        self.captures_dir = Path(captures_dir or CAPTURES_DIR).resolve()
        self.captures_dir.mkdir(parents=True, exist_ok=True)
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.active: dict[str, Any] | None = None
        self.processing: set[str] = set()
        self._adb_cache: tuple[float, dict[str, Any]] | None = None
        self._win_cache: tuple[float, dict[str, Any]] | None = None
        self._recover_stale()

    # ------------------------------------------------------------------ paths
    def capture_dir(self, cid: str) -> Path:
        if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[a-f0-9]{4}", cid or ""):
            raise ValueError("无效的收录编号")
        p = (self.captures_dir / cid).resolve()
        if p.parent != self.captures_dir:
            raise ValueError("无效的收录编号")
        return p

    def read_meta(self, cid: str) -> dict[str, Any]:
        p = self.capture_dir(cid) / "metadata.json"
        return _read_json(p) if p.exists() else {}

    def _write_meta(self, cid: str, meta: dict[str, Any]) -> None:
        _write_json(self.capture_dir(cid) / "metadata.json", meta)

    # --------------------------------------------------------------- recovery
    def _recover_stale(self) -> None:
        for p in self.captures_dir.glob("*/metadata.json"):
            try:
                meta = _read_json(p)
                if meta.get("status") in ("starting", "recording", "processing"):
                    meta["status"] = "interrupted"
                    meta["status_message"] = "上次处理被中断；原片仍保留，可以进入详情重新裁切。"
                    meta["stage"] = ""
                    _write_json(p, meta)
            except Exception:
                continue

    # ------------------------------------------------------------- ADB status
    def adb_status(self, fresh: bool = False) -> dict[str, Any]:
        now = time.time()
        with self.lock:
            if not fresh and self._adb_cache and now - self._adb_cache[0] < 2.0:
                return dict(self._adb_cache[1])
        result: dict[str, Any] = {
            "available": False,
            "ok": False,
            "state": "no-adb",
            "serial": "",
            "model": "",
            "android": "",
            "message": "未找到 adb",
        }
        adb = _which("adb")
        if not adb:
            return result
        result["available"] = True
        try:
            p = _run([adb, "devices", "-l"], timeout=8)
            lines = [ln.strip() for ln in (p.stdout or "").splitlines() if ln.strip()]
            rows = [ln for ln in lines[1:] if not ln.startswith("List of devices")]
            chosen = None
            for ln in rows:
                parts = ln.split()
                if len(parts) >= 2 and parts[1] == "device":
                    chosen = parts
                    break
            if chosen is None:
                if rows:
                    parts = rows[0].split()
                    state = parts[1] if len(parts) > 1 else "unknown"
                    result.update(
                        {
                            "state": state,
                            "serial": parts[0] if parts else "",
                            "message": "已检测到手机，但尚未完成 USB 调试授权" if state == "unauthorized" else "手机未处于可用状态",
                        }
                    )
                else:
                    result.update({"state": "none", "message": "未检测到已连接的 Android 手机"})
                with self.lock:
                    self._adb_cache = (now, dict(result))
                return result
            serial = chosen[0]
            props = _run(
                [adb, "-s", serial, "shell", "getprop ro.product.model; getprop ro.build.version.release; wm size | tail -n 1"],
                timeout=10,
            )
            vals = [x.strip() for x in (props.stdout or "").splitlines()]
            model = vals[0] if vals else ""
            android = vals[1] if len(vals) > 1 else ""
            size = ""
            m = re.search(r"(\d+x\d+)", vals[-1] if vals else "")
            if m:
                size = m.group(1)
            result.update(
                {
                    "ok": True,
                    "state": "device",
                    "serial": serial,
                    "model": model,
                    "android": android,
                    "size": size,
                    "message": "已连接",
                }
            )
        except Exception as e:
            result["message"] = f"读取手机状态失败：{e}"
        with self.lock:
            self._adb_cache = (now, dict(result))
        return result

    # ---------------------------------------------------------- desktop windows
    def list_desktop_windows(self, fresh: bool = False) -> list[dict[str, Any]]:
        now = time.time()
        with self.lock:
            if not fresh and self._win_cache and now - self._win_cache[0] < 1.5:
                return list(self._win_cache[1]["windows"])
        helper = APP_DIR / "bin" / "windowlist"
        windows: list[dict[str, Any]] = []
        if helper.exists():
            try:
                p = _run([str(helper)], timeout=6)
                if p.returncode == 0 and p.stdout.strip():
                    raw = json.loads(p.stdout)
                    for w in raw:
                        windows.append(
                            {
                                "id": int(w.get("id") or 0),
                                "title": str(w.get("title") or "未命名窗口"),
                                "width": int(w.get("width") or 0),
                                "height": int(w.get("height") or 0),
                                "x": int(w.get("x") or 0),
                                "y": int(w.get("y") or 0),
                                "area": int(w.get("area") or 0),
                            }
                        )
            except Exception:
                windows = []
        windows = [w for w in windows if w["id"] > 0 and w["width"] >= 160 and w["height"] >= 120]
        data = {
            "available": helper.exists(),
            "running": bool(windows),
            "windows": windows,
        }
        with self.lock:
            self._win_cache = (now, data)
        return windows

    def desktop_status(self, fresh: bool = False) -> dict[str, Any]:
        windows = self.list_desktop_windows(fresh=fresh)
        return {
            "available": (APP_DIR / "bin" / "windowlist").exists(),
            "running": bool(windows),
            "windows": windows,
            "message": "检测到电脑版微信窗口" if windows else "未检测到电脑版微信窗口（请先打开微信）",
        }

    # ------------------------------------------------------------------ status
    def _active_snapshot(self) -> dict[str, Any] | None:
        if not self.active:
            return None
        a = self.active
        return {
            "id": a["id"],
            "source": a["source"],
            "title": a["title"],
            "started_epoch": a["started_epoch"],
            "elapsed": round(time.time() - a["started_epoch"], 2),
            "max_seconds": a["max_seconds"],
            "auto_end": a.get("auto_end", False),
            "watch_remaining": a.get("watch_remaining"),
            "stop_reason": a.get("stop_reason"),
            "auto_limit": a.get("auto_limit", False),
            "window_id": a.get("window_id"),
        }

    def status(self) -> dict[str, Any]:
        with self.lock:
            proc_ids = sorted(self.processing)
            active = self._active_snapshot()
        adb = self.adb_status()
        desktop = self.desktop_status()
        ffmpeg = _which("ffmpeg")
        scrcpy = _which("scrcpy")
        try:
            import importlib.util

            asr_available = bool(importlib.util.find_spec("faster_whisper") and importlib.util.find_spec("numpy"))
        except Exception:
            asr_available = False
        return {
            "ok": True,
            "now": time.time(),
            "active": active,
            "recording": active is not None,
            "processing": proc_ids,
            "busy": active is not None or bool(proc_ids),
            "adb": adb,
            "desktop": desktop,
            "tools": {
                "ffmpeg": bool(ffmpeg),
                "scrcpy": bool(scrcpy),
                "adb": bool(_which("adb")),
                "windowlist": (APP_DIR / "bin" / "windowlist").exists(),
                "auto_end": (APP_DIR / "bin" / "ocr").exists(),
                "asr": asr_available,
                "asr_model": os.environ.get("WXV_WHISPER_MODEL", "medium"),
            },
            "limits": {
                "default_max_seconds": DEFAULT_MAX_SECONDS,
                "max_seconds": MAX_SECONDS_CEILING,
            },
            "server_time": _now_iso(),
        }

    # ------------------------------------------------------------- capture flow
    def _new_id(self) -> str:
        while True:
            cid = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
            if not (self.captures_dir / cid).exists():
                return cid

    def _default_title(self) -> str:
        return "视频号采集 " + datetime.now().strftime("%m月%d日 %H:%M")

    def start_capture(
        self,
        source: str,
        title: str = "",
        window_id: int | None = None,
        max_seconds: int = DEFAULT_MAX_SECONDS,
        auto_finalize: bool = True,
        transcribe: bool = True,
        auto_end: bool = True,
    ) -> dict[str, Any]:
        source = "desktop" if source in ("desktop", "mac", "wechat") else "android"
        title = re.sub(r"\s+", " ", str(title or "")).strip()[:120] or self._default_title()
        max_seconds = max(10, min(MAX_SECONDS_CEILING, int(max_seconds or DEFAULT_MAX_SECONDS)))
        with self.lock:
            if self.active is not None:
                raise RuntimeError("已经有一条录屏在进行中，请先停止它")
            if source == "android":
                adb = self.adb_status(fresh=True)
                if not adb.get("ok"):
                    raise RuntimeError(adb.get("message") or "Android 手机未连接")
                if not _which("scrcpy"):
                    raise RuntimeError("找不到 scrcpy，请先安装 scrcpy")
            else:
                windows = self.list_desktop_windows(fresh=True)
                target = next((w for w in windows if int(w["id"]) == int(window_id or 0)), None)
                if not target:
                    raise RuntimeError("没有找到选中的电脑版微信窗口，请刷新窗口列表后重试")
            cid = self._new_id()
            cdir = self.captures_dir / cid
            cdir.mkdir(parents=True, exist_ok=False)
            raw = cdir / ("raw.mkv" if source == "android" else "raw.mov")
            adb = self.adb_status() if source == "android" else None
            windows = self.list_desktop_windows() if source == "desktop" else []
            target = next((w for w in windows if int(w["id"]) == int(window_id or 0)), None) if source == "desktop" else None
            meta: dict[str, Any] = {
                "schema": 1,
                "id": cid,
                "title": title,
                "source": source,
                "source_label": (
                    f"Android 手机 · {adb.get('model') or 'HUAWEI'} · Android {adb.get('android') or '12'}"
                    if source == "android" and adb
                    else f"电脑版微信窗口 · {target.get('title') if target else '微信'}"
                ),
                "created_at": _now_iso(),
                "status": "starting",
                "status_message": "正在启动录屏…",
                "stage": "starting",
                "raw_file": raw.name,
                "auto_transcribe": bool(transcribe),
                "auto_end": bool(auto_end),
                "device": (
                    {
                        "serial": adb.get("serial") if adb else "",
                        "model": adb.get("model") if adb else "",
                        "android": adb.get("android") if adb else "",
                    }
                    if source == "android"
                    else None
                ),
                "desktop_window": target,
                "notes": "通过官方微信界面播放并录屏；未调用私有接口，未绕过访问控制。",
            }
            _write_json(cdir / "metadata.json", meta)

            adb_path = _which("adb")
            env = _child_env()
            if source == "android":
                scrcpy = _which("scrcpy")
                assert scrcpy and adb_path
                cmd = [
                    scrcpy,
                    "-N",
                    "-n",
                    "--no-control",
                    "--no-window",
                    "--audio-source=output",
                    "--video-bit-rate=12M",
                    "--record=" + raw.name,
                    "--record-format=mkv",
                ]
            else:
                cmd = ["/usr/sbin/screencapture", "-x", "-v", "-l", str(int(window_id or 0)), "-A", str(raw)]

            log_path = cdir / "recording.log"
            log = open(log_path, "ab", buffering=0)
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    cwd=str(cdir),
                    env=env,
                    start_new_session=True,
                )
            finally:
                log.close()

            meta.update({"status": "recording", "status_message": "录屏中", "stage": "recording", "recording_started_at": _now_iso()})
            _write_json(cdir / "metadata.json", meta)
            active = {
                "id": cid,
                "source": source,
                "title": title,
                "proc": proc,
                "started_epoch": time.time(),
                "max_seconds": max_seconds,
                "window_id": int(window_id or 0) if source == "desktop" else None,
                "auto_finalize": bool(auto_finalize),
                "transcribe": bool(transcribe),
                "auto_end": bool(auto_end),
                "adb_serial": (adb or {}).get("serial", "") if source == "android" else "",
                "stop_requested": False,
                "stop_reason": None,
                "stop_detail": {},
                "watch_remaining": None,
                "handled": threading.Event(),
                "auto_limit": False,
                "log_path": log_path,
                "raw_path": raw,
            }
            self.active = active
        threading.Thread(target=self._watch_active, args=(active,), daemon=True).start()
        threading.Thread(target=self._auto_limit, args=(active,), daemon=True).start()
        if active["auto_end"] and (APP_DIR / "bin" / "ocr").exists():
            threading.Thread(target=self._auto_end_watch, args=(active,), daemon=True).start()
        return {"ok": True, "capture_id": cid, "active": self._active_snapshot()}

    def _auto_limit(self, active: dict[str, Any]) -> None:
        deadline = time.time() + float(active["max_seconds"])
        while time.time() < deadline:
            time.sleep(0.5)
            with self.lock:
                if self.active is not active:
                    return
        with self.lock:
            if self.active is active and active["proc"].poll() is None:
                active["auto_limit"] = True
                active["stop_reason"] = active.get("stop_reason") or "max_seconds"
                active["stop_detail"] = active.get("stop_detail") or {"limit_seconds": active["max_seconds"]}
                try:
                    meta = self.read_meta(active["id"])
                    meta["status_message"] = "已达到最长录制时间，正在收尾…"
                    self._write_meta(active["id"], meta)
                except Exception:
                    pass
        try:
            self.stop_capture(reason="max_seconds", detail={"limit_seconds": active["max_seconds"]})
        except Exception:
            pass

    def _watch_image(self, active: dict[str, Any], dest: Path) -> bool:
        """Take one lightweight screenshot of what is being recorded."""
        if active["source"] == "android":
            adb = _which("adb")
            serial = active.get("adb_serial") or ""
            if not adb or not serial:
                return False
            try:
                p = subprocess.run(
                    [adb, "-s", serial, "exec-out", "screencap", "-p"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=9,
                    env=_child_env(),
                )
                if p.returncode != 0 or len(p.stdout) < 1000 or not p.stdout.startswith(b"\x89PNG"):
                    return False
                dest.write_bytes(p.stdout)
                return True
            except Exception:
                return False
        wid = active.get("window_id")
        if not wid:
            return False
        try:
            p = subprocess.run(
                ["/usr/sbin/screencapture", "-x", "-t", "png", "-l", str(int(wid)), str(dest)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=9,
                env=_child_env(),
            )
            return p.returncode == 0 and dest.exists() and dest.stat().st_size > 1000
        except Exception:
            return False

    @staticmethod
    def _ocr_image(image: Path) -> list[dict[str, Any]]:
        ocr = APP_DIR / "bin" / "ocr"
        if not ocr.exists() or not image.exists():
            return []
        try:
            p = _run([str(ocr), str(image)], timeout=12)
            if p.returncode != 0:
                return []
            return _parse_ocr_lines(p.stdout)
        except Exception:
            return []

    def _auto_end_watch(self, active: dict[str, Any]) -> None:
        """Best-effort auto-stop when WeChat shows a remaining-time countdown.

        This only reads a number from the lower-right corner of a screenshot;
        it never sends taps or interacts with WeChat. When there is no such
        countdown, the recording simply continues to the long safety limit.
        """
        cid = active["id"]
        cdir = self.capture_dir(cid)
        watch_dir = cdir / "autostop"
        watch_dir.mkdir(parents=True, exist_ok=True)
        image = watch_dir / "latest.png"
        log_path = watch_dir / "watch.log"
        tracker = CountdownTracker()
        last_remaining = None
        failures = 0

        def log(text: str) -> None:
            try:
                with open(log_path, "a", encoding="utf-8") as f:
                    f.write(f"[{_now_iso()}] {text}\n")
            except Exception:
                pass

        log(f"auto-end watcher started; max_seconds={active['max_seconds']}")
        # Give the recorder a moment to begin, then poll about every 1.4s.
        while True:
            deadline = time.time() + 1.4
            while time.time() < deadline:
                with self.lock:
                    if self.active is not active:
                        log("watcher stopped because recording is no longer active")
                        return
                time.sleep(0.25)
            try:
                if not self._watch_image(active, image):
                    failures += 1
                    if failures in (1, 5, 20) or failures % 50 == 0:
                        log(f"snapshot failed ({failures})")
                    continue
                rows = self._ocr_image(image)
                candidates = _find_countdown_candidates(rows)
                candidate = candidates[0] if candidates else None
                with self.lock:
                    if self.active is not active:
                        return
                    if candidate is not None:
                        active["watch_remaining"] = candidate["remaining"]
                        active["watch_remaining_text"] = candidate["text"]
                now = time.time()
                signal = tracker.observe(candidate, now)
                current = tracker.current
                if current is not None and current.get("remaining") != last_remaining:
                    last_remaining = current.get("remaining")
                    log(f"countdown={last_remaining}s decreases={current.get('decreases')} text={candidate['text'] if candidate else ''}")
                if signal:
                    signal["detected_after_seconds"] = round(now - float(active["started_epoch"]), 2)
                    log("END SIGNAL: " + json.dumps(signal, ensure_ascii=False))
                    with self.lock:
                        if self.active is not active or active.get("stop_reason") is not None:
                            return
                        active["stop_reason"] = "playback_end"
                        active["stop_detail"] = signal
                    try:
                        meta = self.read_meta(cid)
                        meta["status_message"] = "检测到片尾，正在自动收尾…"
                        self._write_meta(cid, meta)
                    except Exception:
                        pass
                    try:
                        self.stop_capture(reason="playback_end", detail=signal)
                    except Exception:
                        pass
                    return
            except Exception as e:
                failures += 1
                if failures in (1, 5, 20) or failures % 50 == 0:
                    log(f"watcher error: {e}")

    def _watch_active(self, active: dict[str, Any]) -> None:
        try:
            rc = active["proc"].wait()
        except Exception:
            rc = -1
        with self.lock:
            if self.active is active:
                self.active = None
        try:
            self._post_record(active, rc)
        finally:
            active["handled"].set()

    def stop_capture(self, reason: str = "manual", detail: dict[str, Any] | None = None) -> dict[str, Any]:
        with self.lock:
            active = self.active
            if active is None:
                raise RuntimeError("当前没有正在进行的录屏")
            active["stop_requested"] = True
            if active.get("stop_reason") is None:
                active["stop_reason"] = reason or "manual"
                active["stop_detail"] = detail or {}
            proc = active["proc"]
        if proc.poll() is None:
            try:
                proc.send_signal(signal.SIGINT)
            except ProcessLookupError:
                pass
            try:
                # scrcpy normally stops on SIGINT, but depending on how the
                # server process was started that first signal may not be
                # acted on. Give it a moment to close the muxer, then ask
                # again politely with SIGTERM so the user never waits long.
                proc.wait(timeout=1.2)
            except subprocess.TimeoutExpired:
                try:
                    proc.terminate()
                    proc.wait(timeout=6)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            active["handled"].wait(timeout=8)
        return {
            "ok": True,
            "capture_id": active["id"],
            "stopped": True,
            "stop_reason": active.get("stop_reason") or "manual",
        }

    def _post_record(self, active: dict[str, Any], rc: int) -> None:
        cid = active["id"]
        cdir = self.capture_dir(cid)
        raw = active["raw_path"]
        meta = self.read_meta(cid)
        meta["recording_ended_at"] = _now_iso()
        meta["record_seconds"] = round(time.time() - float(active["started_epoch"]), 2)
        reason = active.get("stop_reason") or ("max_seconds" if active.get("auto_limit") else "manual")
        meta["stop_reason"] = reason
        meta["auto_stopped"] = reason in ("max_seconds", "playback_end")
        meta["max_limit_reached"] = reason == "max_seconds"
        if active.get("stop_detail"):
            meta["auto_stop_detail"] = active["stop_detail"]
        try:
            probe = probe_media(raw)
            if not probe.get("duration") or not probe.get("video"):
                raise RuntimeError("录屏文件没有可用画面")
            meta.update(
                {
                    "raw_probe": probe,
                    "raw_duration": probe["duration"],
                    "has_audio": bool(probe.get("audio")),
                    "record_rc": rc,
                }
            )
            suggestion = suggest_trim(raw, probe)
            meta["trim"] = {
                "start": suggestion["start"],
                "end": suggestion["end"],
                "auto": suggestion,
                "manually_adjusted": False,
            }
            meta["status"] = "recorded"
            meta["status_message"] = "录屏完成，等待生成交付包"
            meta["stage"] = "recorded"
            self._write_meta(cid, meta)
            if active.get("auto_finalize"):
                self._start_processing(cid, suggestion["start"], suggestion["end"], bool(active.get("transcribe")), manually_adjusted=False)
        except Exception as e:
            meta["status"] = "error"
            meta["stage"] = "error"
            meta["error"] = str(e)
            meta["status_message"] = f"录屏文件处理失败：{e}"
            try:
                log_tail = (cdir / "recording.log").read_text(errors="replace")[-1000:]
                meta["recording_log_tail"] = log_tail
            except Exception:
                pass
            self._write_meta(cid, meta)

    # ------------------------------------------------------------ processing
    def recut(self, cid: str, start: float, end: float, transcribe: bool = True) -> dict[str, Any]:
        meta = self.read_meta(cid)
        if not meta:
            raise RuntimeError("找不到这条收录")
        raw_name = meta.get("raw_file") or "raw.mkv"
        raw = self.capture_dir(cid) / raw_name
        if not raw.exists():
            raise RuntimeError("原片不存在，无法重新裁切")
        probe = probe_media(raw)
        duration = float(probe.get("duration") or 0)
        start = max(0.0, min(float(start), duration))
        end = max(0.0, min(float(end), duration))
        if end - start < 0.5:
            raise RuntimeError("结束时间必须比开始时间至少晚 0.5 秒")
        self._start_processing(cid, round(start, 3), round(end, 3), bool(transcribe), manually_adjusted=True)
        return {"ok": True, "capture_id": cid}

    def _start_processing(self, cid: str, start: float, end: float, transcribe: bool, manually_adjusted: bool) -> None:
        with self.lock:
            if cid in self.processing:
                raise RuntimeError("这条收录正在处理中")
            self.processing.add(cid)
        try:
            meta = self.read_meta(cid)
            meta["status"] = "processing"
            meta["stage"] = "transcoding"
            meta["status_message"] = "正在裁切并转码…"
            meta["error"] = ""
            old_trim = meta.get("trim") or {}
            meta["trim"] = {
                "start": round(start, 3),
                "end": round(end, 3),
                "auto": old_trim.get("auto") or {},
                "manually_adjusted": bool(manually_adjusted),
            }
            meta["auto_transcribe"] = bool(transcribe)
            self._write_meta(cid, meta)
        except Exception:
            with self.lock:
                self.processing.discard(cid)
            raise
        threading.Thread(target=self._build_worker, args=(cid, start, end, transcribe), daemon=True).start()

    def _build_worker(self, cid: str, start: float, end: float, transcribe: bool) -> None:
        cdir = self.capture_dir(cid)
        meta = self.read_meta(cid)
        try:
            ffmpeg = _which("ffmpeg")
            if not ffmpeg:
                raise RuntimeError("找不到 ffmpeg")
            raw = cdir / (meta.get("raw_file") or "raw.mkv")
            video = cdir / "video.mp4"
            for stale in ("video.mp4", "audio.m4a", "contact-sheet.jpg", "cover.jpg", "handoff.md", "handoff.zip", "transcript.md", "transcript.json", "transcript.srt"):
                p = cdir / stale
                if p.exists():
                    p.unlink()
            frames_dir = cdir / "frames"
            if frames_dir.exists():
                shutil.rmtree(frames_dir)
            frames_dir.mkdir()
            has_audio = bool(meta.get("raw_probe", {}).get("audio"))
            args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{start:.3f}", "-i", str(raw), "-t", f"{end - start:.3f}"]
            args += ["-map", "0:v:0?", "-map", "0:a:0?"]
            args += ["-c:v", "libx264", "-preset", "fast", "-crf", "21", "-pix_fmt", "yuv420p"]
            if has_audio:
                args += ["-c:a", "aac", "-b:a", "160k", "-ar", "48000"]
            else:
                args += ["-an"]
            args += ["-movflags", "+faststart", "-metadata", f"title={meta.get('title') or ''}", str(video)]
            p = _run(args, timeout=900)
            if p.returncode != 0 or not video.exists():
                raise RuntimeError("视频转码失败：" + ((p.stderr or "").strip()[-800:]))
            meta["status_message"] = "正在抽取关键帧与音轨…"
            meta["stage"] = "packaging"
            self._write_meta(cid, meta)
            final_probe = probe_media(video)
            duration = float(final_probe.get("duration") or (end - start))
            if has_audio:
                pa = _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(video), "-vn", "-c:a", "aac", "-b:a", "160k", str(cdir / "audio.m4a")], timeout=180)
                # audio.m4a is a convenience file; failure to remux is not fatal.
                if pa.returncode != 0:
                    meta["audio_export_warning"] = (pa.stderr or "")[-400:]
            frame_meta = self._make_visuals(cdir, video, duration)
            transcript_info = {"status": "skipped", "message": "未启用本地转写"}
            if transcribe:
                meta["stage"] = "transcribing"
                meta["status_message"] = "正在用本地 Whisper 转写…"
                self._write_meta(cid, meta)
                transcript_info = self._transcribe_video(cdir, video)
            meta.update(
                {
                    "final_probe": final_probe,
                    "duration": duration,
                    "resolution": {
                        "width": (final_probe.get("video") or {}).get("width", 0),
                        "height": (final_probe.get("video") or {}).get("height", 0),
                    },
                    "has_audio": bool(final_probe.get("audio")),
                    "frames": frame_meta["frames"],
                    "contact_sheet": frame_meta["contact_sheet"],
                    "cover": frame_meta["cover"],
                    "transcript": transcript_info,
                    "llm_prompt": self._llm_prompt(meta.get("title") or title_fallback(cid), duration, transcript_info, frame_meta),
                    "status": "done",
                    "stage": "done",
                    "status_message": "交付包已生成",
                    "finished_at": _now_iso(),
                }
            )
            self._write_meta(cid, meta)
            self._write_handoff(cid, meta)
        except Exception as e:
            meta["status"] = "error"
            meta["stage"] = "error"
            meta["error"] = str(e)
            meta["status_message"] = f"处理失败：{e}"
            meta["error_trace"] = traceback.format_exc()[-2500:]
            self._write_meta(cid, meta)
        finally:
            with self.lock:
                self.processing.discard(cid)

    def _make_visuals(self, cdir: Path, video: Path, duration: float) -> dict[str, Any]:
        from PIL import Image, ImageDraw, ImageFont

        ffmpeg = _which("ffmpeg")
        # Keep a full 4-column grid (8 frames for short clips, 12 for longer ones).
        frame_count = 12 if duration >= 45 else 8
        times = [(i + 0.5) * duration / frame_count for i in range(frame_count)]
        frames_dir = cdir / "frames"
        frames: list[dict[str, Any]] = []
        images: list[tuple[Path, float]] = []
        for i, t in enumerate(times):
            mm = int(t // 60)
            ss = int(t % 60)
            name = f"frame-{i + 1:02d}-{mm:02d}m{ss:02d}s.jpg"
            out = frames_dir / name
            p = _run(
                [
                    ffmpeg,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-ss",
                    f"{t:.3f}",
                    "-i",
                    str(video),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=360:-2",
                    "-q:v",
                    "3",
                    str(out),
                ],
                timeout=60,
            )
            if p.returncode == 0 and out.exists() and out.stat().st_size > 0:
                frames.append({"index": i + 1, "time": round(t, 2), "time_label": _fmt_clock(t), "file": f"frames/{name}"})
                images.append((out, t))
        cover = cdir / "cover.jpg"
        p = _run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{min(duration * 0.08, 1.0):.3f}", "-i", str(video), "-frames:v", "1", "-vf", "scale=600:-2", "-q:v", "3", str(cover)],
            timeout=60,
        )
        if p.returncode != 0 or not cover.exists():
            shutil.copyfile(images[0][0], cover) if images else None
        sheet = cdir / "contact-sheet.jpg"
        if images:
            cols = 4
            rows = (len(images) + cols - 1) // cols
            cell_w = 360
            im0 = Image.open(images[0][0]).convert("RGB")
            cell_h = im0.height
            pad = 10
            label_h = 30
            W = cols * cell_w + (cols + 1) * pad
            H = rows * (cell_h + label_h) + (rows + 1) * pad
            canvas = Image.new("RGB", (W, H), (15, 16, 20))
            draw = ImageDraw.Draw(canvas)
            font = _find_font(20)
            for idx, (path, t) in enumerate(images):
                im = Image.open(path).convert("RGB")
                if im.height != cell_h:
                    im = im.resize((cell_w, cell_h))
                x = pad + (idx % cols) * (cell_w + pad)
                y = pad + (idx // cols) * (cell_h + label_h + pad)
                canvas.paste(im, (x, y + label_h))
                draw.rectangle([x, y, x + cell_w, y + label_h], fill=(24, 27, 32))
                draw.text((x + 8, y + 4), f"{idx + 1:02d}   {_fmt_clock(t)}", fill=(240, 242, 245), font=font)
            canvas.save(sheet, "JPEG", quality=88)
        return {"frames": frames, "contact_sheet": "contact-sheet.jpg" if sheet.exists() else None, "cover": "cover.jpg" if cover.exists() else None}

    def _transcribe_video(self, cdir: Path, video: Path) -> dict[str, Any]:
        try:
            import numpy as np
            from faster_whisper import WhisperModel
        except Exception as e:
            return {"status": "unavailable", "message": f"本地转写不可用：{e}"}
        ffmpeg = _which("ffmpeg")
        if not ffmpeg:
            return {"status": "unavailable", "message": "找不到 ffmpeg"}
        try:
            raw = subprocess.check_output(
                [ffmpeg, "-v", "error", "-i", str(video), "-vn", "-f", "s16le", "-ac", "1", "-ar", "16000", "pipe:1"],
                timeout=300,
                env=_child_env(),
            )
            audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            if audio.size == 0:
                return {"status": "empty", "message": "音轨为空"}
            model_name = os.environ.get("WXV_WHISPER_MODEL", "medium")
            model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=max(2, min(8, os.cpu_count() or 4)))
            lang = os.environ.get("WXV_ASR_LANGUAGE", "zh")
            kwargs: dict[str, Any] = {
                "beam_size": 5,
                "best_of": 5,
                "condition_on_previous_text": False,
                "initial_prompt": "以下为微信视频号的中文口播，可能包含 AI、GPT、OpenAI、Astra、Claude、Gemini、模型等专有名词。",
            }
            if lang and lang != "auto":
                kwargs["language"] = lang
            segments_iter, info = model.transcribe(audio, **kwargs)
            segments = []
            lines_md = []
            lines_srt = []
            for s in segments_iter:
                text = (s.text or "").strip()
                if not text:
                    continue
                seg = {"start": round(float(s.start), 2), "end": round(float(s.end), 2), "text": text}
                segments.append(seg)
                lines_md.append(f"**[{_fmt_clock(seg['start'])}]** {text}")
                lines_srt.append(self._srt_block(len(lines_srt) + 1, seg["start"], seg["end"], text))
            transcript_json = {
                "engine": f"faster-whisper {model_name} / int8 / CPU",
                "language": getattr(info, "language", lang),
                "language_probability": round(float(getattr(info, "language_probability", 0.0) or 0.0), 3),
                "segments": segments,
                "warning": "机器转写。专有名词、数字、同音字可能有误，请以原音频和画面为准。",
            }
            _write_json(cdir / "transcript.json", transcript_json)
            title = self.read_meta(cdir.name).get("title", "")
            md = [
                f"# 转写｜{title}",
                "",
                "> 本地 Whisper 机器转写，可能有同音字或专有名词误识别；请以原音频与画面为准。",
                "",
                "\n\n".join(lines_md) if lines_md else "_没有识别到对白。_",
                "",
            ]
            (cdir / "transcript.md").write_text("\n".join(md), encoding="utf-8")
            (cdir / "transcript.srt").write_text("\n".join(lines_srt), encoding="utf-8")
            return {
                "status": "done",
                "message": "本地 Whisper 转写完成",
                "engine": transcript_json["engine"],
                "language": transcript_json["language"],
                "segments": len(segments),
            }
        except Exception as e:
            return {"status": "error", "message": f"本地转写失败：{e}"}

    @staticmethod
    def _srt_block(idx: int, start: float, end: float, text: str) -> str:
        def ts(t: float) -> str:
            ms = int(round(t * 1000))
            h, ms = divmod(ms, 3600000)
            m, ms = divmod(ms, 60000)
            s, ms = divmod(ms, 1000)
            return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

        return f"{idx}\n{ts(start)} --> {ts(end)}\n{text}\n"

    def _llm_prompt(self, title: str, duration: float, transcript_info: dict[str, Any], frame_meta: dict[str, Any]) -> str:
        return (
            f"请理解这条微信视频号《{title}》（约 {_fmt_clock(duration)}）。"
            "请先看关键帧总览（contact-sheet.jpg）建立画面结构，再读 transcript.md；"
            "需要核对细节时再看 video.mp4 或 frames/ 中对应时间点的单帧。"
            "请输出：1) 视频在讲什么；2) 结构与节奏；3) 3–5 条做得好的表达/创作方法；"
            "4) 可迁移到我的内容里的做法；5) 机器转写中不确定的专有名词或数字。"
            "请把画面事实、口播内容与你的推断分开标注。"
        )

    def _write_handoff(self, cid: str, meta: dict[str, Any]) -> None:
        cdir = self.capture_dir(cid)
        trans_md_path = cdir / "transcript.md"
        transcript = trans_md_path.read_text(encoding="utf-8") if trans_md_path.exists() else ""
        lines = [
            f"# 微信视频号 · 大模型交接包",
            "",
            f"**标题：** {meta.get('title', '')}  ",
            f"**来源：** {meta.get('source_label', '')}  ",
            f"**时长：** {_fmt_clock(meta.get('duration', 0))}  ",
            f"**采集时间：** {meta.get('created_at', '')}  ",
            "",
            "## 文件",
            "",
            "- `video.mp4` — 裁好的可播放视频（H.264，含音轨时带 AAC）",
            "- `contact-sheet.jpg` — 按时间抽出的关键帧总览",
            "- `frames/` — 每个时间点的单帧图片",
            "- `transcript.md` / `.srt` / `.json` — 本地 Whisper 转写（若已启用）",
            "- `audio.m4a` — 单独音轨，便于另行转写",
            "- `metadata.json` — 机器可读的采集信息",
            "",
            "## 建议给大模型的提示词",
            "",
            "> " + (meta.get("llm_prompt") or "").replace("\n", "\n> "),
            "",
            "## 使用说明",
            "",
            "这是一份官方客户端播放画面的录屏。它保留了微信视频号界面，不包含下载的原生媒体文件。",
            "自动裁切时间轴见 metadata.json 的 trim；如要重新裁切，可在取片器详情页调整起止秒数。",
            "",
            "## 本地转写",
            "",
        ]
        lines.append(transcript if transcript else "_未启用本地转写。可查看关键帧或自行转写 audio.m4a。_")
        (cdir / "handoff.md").write_text("\n".join(lines), encoding="utf-8")
        # A self-contained zip for uploading to an LLM-capable tool.
        zpath = cdir / "handoff.zip"
        if zpath.exists():
            zpath.unlink()
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for rel in ["video.mp4", "contact-sheet.jpg", "cover.jpg", "audio.m4a", "transcript.md", "transcript.json", "transcript.srt", "handoff.md", "metadata.json"]:
                p = cdir / rel
                if p.exists():
                    z.write(p, rel)
            for f in meta.get("frames") or []:
                p = cdir / f["file"]
                if p.exists():
                    z.write(p, f["file"])

    # ---------------------------------------------------------------- listings
    def list_captures(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for d in self.captures_dir.iterdir():
            if not d.is_dir():
                continue
            m = d / "metadata.json"
            if not m.exists():
                continue
            try:
                meta = _read_json(m)
            except Exception:
                continue
            cid = meta.get("id") or d.name
            out.append(self._summary(meta, cid, m.stat().st_mtime))
        out.sort(key=lambda x: x.get("sort_mtime") or 0, reverse=True)
        return out

    def _summary(self, meta: dict[str, Any], cid: str, mtime: float) -> dict[str, Any]:
        status = meta.get("status", "")
        mt = int(mtime)
        return {
            "id": cid,
            "title": meta.get("title") or "未命名采集",
            "source": meta.get("source", ""),
            "source_label": meta.get("source_label", ""),
            "status": status,
            "status_message": meta.get("status_message", ""),
            "stage": meta.get("stage", ""),
            "created_at": meta.get("created_at", ""),
            "duration": meta.get("duration") or max(0.0, _safe_float(meta.get("raw_duration"), 0) - _safe_float((meta.get("trim") or {}).get("start"), 0)),
            "has_audio": bool(meta.get("has_audio")),
            "has_video": (self.captures_dir / cid / "video.mp4").exists(),
            "has_transcript": bool((meta.get("transcript") or {}).get("status") == "done"),
            "poster": f"/media/{cid}/{meta.get('cover') or 'cover.jpg'}?v={mt}" if (self.captures_dir / cid / (meta.get("cover") or "cover.jpg")).exists() else "",
            "sort_mtime": mtime,
        }

    def detail(self, cid: str) -> dict[str, Any]:
        cdir = self.capture_dir(cid)
        mp = cdir / "metadata.json"
        if not mp.exists():
            raise KeyError("找不到这条收录")
        meta = _read_json(mp)
        meta.setdefault("id", cid)
        mt = int(mp.stat().st_mtime)
        meta["summary"] = self._summary(meta, cid, mp.stat().st_mtime)
        def url(rel: str) -> str:
            return f"/media/{cid}/{rel}?v={mt}"

        meta["urls"] = {
            "video": url("video.mp4") if (cdir / "video.mp4").exists() else "",
            "audio": url("audio.m4a") if (cdir / "audio.m4a").exists() else "",
            "contact_sheet": url(meta.get("contact_sheet") or "contact-sheet.jpg") if meta.get("contact_sheet") else "",
            "cover": url(meta.get("cover") or "cover.jpg") if meta.get("cover") else "",
            "handoff_md": url("handoff.md") if (cdir / "handoff.md").exists() else "",
            "transcript_md": url("transcript.md") if (cdir / "transcript.md").exists() else "",
            "handoff_zip": url("handoff.zip") if (cdir / "handoff.zip").exists() else "",
        }
        meta["frames"] = [
            dict(f, url=url(f["file"])) for f in (meta.get("frames") or []) if (cdir / f.get("file", "")).exists()
        ]
        if (cdir / "transcript.json").exists():
            try:
                tj = _read_json(cdir / "transcript.json")
                meta["transcript_segments"] = tj.get("segments") or []
            except Exception:
                meta["transcript_segments"] = []
        else:
            meta["transcript_segments"] = []
        for key in ("transcript.md", "handoff.md"):
            p = cdir / key
            meta[key.replace(".", "_")] = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
        return meta

    def delete_capture(self, cid: str) -> dict[str, Any]:
        """Move one capture out of the library and into the macOS Trash."""
        cdir = self.capture_dir(cid)
        if not (cdir / "metadata.json").exists():
            raise FileNotFoundError("找不到这条收录")
        with self.lock:
            if self.active and self.active.get("id") == cid:
                raise RuntimeError("这条收录正在录制中，请先停止录制再删除")
            if cid in self.processing:
                raise RuntimeError("这条收录正在生成交付包，请等处理完成后再删除")
            meta = self.read_meta(cid)
            title = meta.get("title") or "未命名采集"
            deleted_at = _now_iso()
            try:
                size_bytes = sum(p.stat().st_size for p in cdir.rglob("*") if p.is_file())
            except Exception:
                size_bytes = 0
            index = self._load_trash_index()
            index[cid] = {
                "id": cid,
                "title": title,
                "source": meta.get("source", ""),
                "source_label": meta.get("source_label", ""),
                "created_at": meta.get("created_at", ""),
                "duration": meta.get("duration") or meta.get("raw_duration") or 0,
                "has_transcript": bool((meta.get("transcript") or {}).get("status") == "done"),
                "size_bytes": int(size_bytes),
                "deleted_at": deleted_at,
            }
            self._save_trash_index(index)
            try:
                from send2trash import send2trash

                send2trash(str(cdir))
            except Exception as e:
                index.pop(cid, None)
                self._save_trash_index(index)
                raise RuntimeError(f"移入系统废纸篓失败：{e}") from e
            if cdir.exists():
                raise RuntimeError("删除请求没有成功移除这条收录")
            try:
                STATE_DIR.mkdir(parents=True, exist_ok=True)
                with open(STATE_DIR / "deletions.log", "a", encoding="utf-8") as f:
                    f.write(f"[{_now_iso()}] moved_to_trash {cid} {title}\n")
            except Exception:
                pass
        return {
            "ok": True,
            "capture_id": cid,
            "title": title,
            "deleted": True,
            "moved_to_trash": True,
        }

    # ------------------------------------------------------------------- trash
    def _trash_index_path(self) -> Path:
        return STATE_DIR / "trash-index.json"

    def _load_trash_index(self) -> dict[str, dict[str, Any]]:
        p = self._trash_index_path()
        if not p.exists():
            return {}
        try:
            data = _read_json(p)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_trash_index(self, index: dict[str, dict[str, Any]]) -> None:
        _write_json(self._trash_index_path(), index)

    @staticmethod
    def _legacy_deletion_log() -> dict[str, dict[str, Any]]:
        """Recover metadata for items deleted before trash-index.json existed."""
        p = STATE_DIR / "deletions.log"
        out: dict[str, dict[str, Any]] = {}
        if not p.exists():
            return out
        try:
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                m = re.match(r"^\[([^\]]+)\] moved_to_trash ([0-9a-f-]+)\s*(.*)$", line)
                if not m:
                    continue
                cid = m.group(2)
                out[cid] = {
                    "id": cid,
                    "title": m.group(3).strip() or "已删除的视频号收录",
                    "source": "",
                    "source_label": "",
                    "created_at": "",
                    "duration": 0,
                    "has_transcript": False,
                    "size_bytes": 0,
                    "deleted_at": m.group(1),
                    "legacy_index_recovered": True,
                }
        except Exception:
            pass
        return out

    @staticmethod
    def _finder_script(script: str, *args: str) -> subprocess.CompletedProcess:
        return _run(["/usr/bin/osascript", "-e", script, *args], timeout=20)

    def _finder_trash_names(self) -> set[str] | None:
        script = (
            "set AppleScript's text item delimiters to linefeed\n"
            'tell application "Finder" to return (name of every item of trash) as text'
        )
        try:
            p = self._finder_script(script)
            if p.returncode != 0:
                return None
            return {line for line in (p.stdout or "").splitlines() if line}
        except Exception:
            return None

    @staticmethod
    def _finder_auto_empty_enabled() -> bool:
        try:
            p = _run(["/usr/bin/defaults", "read", "com.apple.finder", "FXRemoveOldTrashItems"], timeout=4)
            return p.returncode == 0 and (p.stdout or "").strip().lower() in ("1", "true", "yes")
        except Exception:
            return False

    def list_trash(self) -> dict[str, Any]:
        """List only captures deleted by this app (never unrelated Trash files)."""
        index = self._load_trash_index()
        names = self._finder_trash_names()
        if names is not None:
            # Before the in-app recycle bin existed we only wrote deletions.log.
            # Reconcile those names into the index so already-deleted captures
            # do not disappear from the new UI.
            for name in names:
                if name not in index and re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{4}", name):
                    rec = self._legacy_deletion_log().get(name)
                    if rec:
                        index[name] = rec
            live = {cid: record for cid, record in index.items() if cid in names}
            index = live
            self._save_trash_index(index)
        items = sorted(index.values(), key=lambda r: r.get("deleted_at", ""), reverse=True)
        auto_empty = self._finder_auto_empty_enabled()
        return {
            "ok": True,
            "items": items,
            "count": len(items),
            "auto_empty_enabled": auto_empty,
            "retention_days": 30 if auto_empty else None,
            "verified_in_trash": names is not None,
        }

    def restore_trash_item(self, cid: str) -> dict[str, Any]:
        self.capture_dir(cid)
        with self.lock:
            index = self._load_trash_index()
            if cid not in index:
                raise FileNotFoundError("回收站里找不到这条收录")
            dest = self.captures_dir / cid
            if dest.exists():
                raise RuntimeError("片库里已经有相同编号的收录，不能覆盖")
            names = self._finder_trash_names()
            if names is not None and cid not in names:
                index.pop(cid, None)
                self._save_trash_index(index)
                raise FileNotFoundError("系统废纸篓里已经找不到这条收录")
            script = (
                "on run argv\n"
                "set itemName to item 1 of argv\n"
                "set targetFolder to (POSIX file (item 2 of argv)) as alias\n"
                'tell application "Finder"\n'
                "set theItem to first item of trash whose name is itemName\n"
                "move theItem to targetFolder\n"
                "end tell\n"
                "end run\n"
            )
            p = self._finder_script(script, cid, str(self.captures_dir))
            if p.returncode != 0:
                raise RuntimeError("恢复失败：" + ((p.stderr or p.stdout or "").strip()[-400:]))
            if not (dest / "metadata.json").exists():
                raise RuntimeError("已移回片库，但找不到原来的 metadata.json")
            meta = self.read_meta(cid)
            meta["restored_at"] = _now_iso()
            self._write_meta(cid, meta)
            index.pop(cid, None)
            self._save_trash_index(index)
            return {"ok": True, "capture_id": cid, "restored": True, "title": meta.get("title") or index.get(cid, {}).get("title", "")}

    def purge_trash_item(self, cid: str) -> dict[str, Any]:
        self.capture_dir(cid)
        with self.lock:
            index = self._load_trash_index()
            if cid not in index:
                raise FileNotFoundError("回收站里找不到这条收录")
            script = (
                "on run argv\n"
                "set itemName to item 1 of argv\n"
                'tell application "Finder" to delete (first item of trash whose name is itemName)\n'
                "end run\n"
            )
            p = self._finder_script(script, cid)
            if p.returncode != 0:
                names = self._finder_trash_names()
                if names is not None and cid not in names:
                    index.pop(cid, None)
                    self._save_trash_index(index)
                    return {"ok": True, "capture_id": cid, "purged": True, "already_gone": True}
                raise RuntimeError("永久删除失败：" + ((p.stderr or p.stdout or "").strip()[-400:]))
            index.pop(cid, None)
            self._save_trash_index(index)
            return {"ok": True, "capture_id": cid, "purged": True}

    def empty_trash(self) -> dict[str, Any]:
        index = self._load_trash_index()
        names = self._finder_trash_names()
        targets = sorted(cid for cid in index if names is None or cid in names)
        purged = []
        failures = []
        for cid in targets:
            try:
                self.purge_trash_item(cid)
                purged.append(cid)
            except Exception as e:
                failures.append({"id": cid, "error": str(e)})
        if names is not None:
            self.list_trash()  # prune anything Finder has already removed
        return {"ok": not failures, "purged": purged, "failures": failures}

    # -------------------------------------------------------------- small tasks
    def open_phone_wechat(self) -> dict[str, Any]:
        adb = self.adb_status(fresh=True)
        if not adb.get("ok"):
            raise RuntimeError(adb.get("message") or "手机未连接")
        p = _run([_which("adb"), "-s", adb["serial"], "shell", "input", "keyevent", "KEYCODE_WAKEUP"], timeout=6)
        p2 = _run(
            [_which("adb"), "-s", adb["serial"], "shell", "monkey", "-p", "com.tencent.mm", "-c", "android.intent.category.LAUNCHER", "1"],
            timeout=10,
        )
        if p2.returncode != 0:
            raise RuntimeError("无法启动手机微信：" + ((p2.stderr or p2.stdout or "")[-300:]))
        return {"ok": True, "message": "已请求手机打开微信；请解锁后在微信里进入视频号里的目标视频。"}


def title_fallback(cid: str) -> str:
    return "视频号采集 " + cid
