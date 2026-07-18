#!/usr/bin/env python3
"""Export Codex token usage for RunCat Neo."""

import json
import math
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone


FIXED_JST = timezone(timedelta(hours=9), name="JST")
try:
    from zoneinfo import ZoneInfo
except ImportError:
    JST = FIXED_JST
else:
    try:
        JST = ZoneInfo("Asia/Tokyo")
    except Exception:
        JST = FIXED_JST


def as_dict(value):
    return value if isinstance(value, dict) else {}


def finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return value if math.isfinite(value) else None
    except (OverflowError, TypeError, ValueError):
        return None


def valid_percentage(value):
    value = finite_number(value)
    if value is None:
        return None
    return min(max(value, 0), 100)


def load_hook_input():
    try:
        return as_dict(json.load(sys.stdin))
    except (json.JSONDecodeError, TypeError, ValueError):
        return {}


def latest_token_count(transcript_path):
    if not isinstance(transcript_path, str) or not transcript_path:
        return None

    latest = None
    try:
        with open(transcript_path, encoding="utf-8", errors="replace") as transcript:
            for line in transcript:
                try:
                    event = as_dict(json.loads(line))
                except (json.JSONDecodeError, TypeError, ValueError):
                    continue
                payload = as_dict(event.get("payload"))
                if payload.get("type") == "token_count":
                    latest = payload
    except (OSError, UnicodeError):
        return None
    return latest


def percentage_metric(title, value):
    return {
        "title": title,
        "formattedValue": f"{value:g}%",
        "normalizedValue": round(value / 100, 4),
    }


def context_percentage(token_count):
    info = as_dict(as_dict(token_count).get("info"))
    last_usage = as_dict(info.get("last_token_usage"))
    total_tokens = finite_number(last_usage.get("total_tokens"))
    context_window = finite_number(info.get("model_context_window"))
    if total_tokens is None or context_window is None or context_window <= 0:
        return None
    try:
        return valid_percentage(total_tokens / context_window * 100)
    except (ArithmeticError, OverflowError):
        return None


def window_title(window_minutes):
    window_minutes = finite_number(window_minutes)
    if window_minutes is None or window_minutes <= 0:
        return None
    if window_minutes % 1440 == 0:
        return f"{window_minutes / 1440:g}d"
    if window_minutes % 60 == 0:
        return f"{window_minutes / 60:g}h"
    return f"{window_minutes:g}m"


def format_reset(resets_at):
    resets_at = finite_number(resets_at)
    if resets_at is None or resets_at < 0:
        return None
    try:
        return datetime.fromtimestamp(resets_at, JST).strftime("%m/%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return None


def build_snapshot(model, token_count):
    metrics = [{"title": "Model", "formattedValue": model}]
    context = context_percentage(token_count)
    if context is not None:
        metrics.append(percentage_metric("Context", context))

    seen_titles = {metric["title"] for metric in metrics}
    rate_limits = as_dict(as_dict(token_count).get("rate_limits"))
    for rate_limit in ("primary", "secondary"):
        data = as_dict(rate_limits.get(rate_limit))
        title = window_title(data.get("window_minutes"))
        percentage = valid_percentage(data.get("used_percent"))
        if title is None or percentage is None or title in seen_titles:
            continue
        metrics.append(percentage_metric(title, percentage))
        reset = format_reset(data.get("resets_at"))
        if reset is not None:
            metrics.append({"title": f"{title} Reset", "formattedValue": reset})
        seen_titles.add(title)

    snapshot = {
        "title": "Codex",
        "symbol": "camera.aperture",
        "metrics": metrics,
        "lastUpdatedDate": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    if context is not None:
        snapshot["metricsBarValue"] = f"{context:g}%"
    return snapshot


def atomic_write_json(output_path, value):
    parent_dir = os.path.dirname(output_path) or "."
    os.makedirs(parent_dir, exist_ok=True)
    fd = None
    temp_path = None
    try:
        fd, temp_path = tempfile.mkstemp(prefix=".runcat-", dir=parent_dir)
        output_file = os.fdopen(fd, "w", encoding="utf-8")
        fd = None
        with output_file:
            json.dump(value, output_file, ensure_ascii=False, allow_nan=False)
            output_file.write("\n")
            output_file.flush()
            os.fsync(output_file.fileno())
        os.replace(temp_path, output_path)
        temp_path = None
    finally:
        if fd is not None:
            os.close(fd)
        if temp_path is not None:
            try:
                os.unlink(temp_path)
            except OSError:
                pass


def main():
    try:
        hook_input = load_hook_input()
        model_value = hook_input.get("model")
        model = model_value.strip() if isinstance(model_value, str) else ""
        if not model:
            model = "Codex"
        token_count = latest_token_count(hook_input.get("transcript_path"))
        snapshot = build_snapshot(model, token_count)
        output_path = os.environ.get("RUNCAT_OUT_FILE") or os.path.expanduser(
            "~/.codex/runcat-usage.json"
        )
        atomic_write_json(output_path, snapshot)
    except Exception as error:
        print(f"RunCat Codex hook: {error}", file=sys.stderr)
    print("{}")


if __name__ == "__main__":
    main()
