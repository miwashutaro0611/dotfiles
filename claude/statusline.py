#!/usr/bin/env python3
"""Pattern 4: Fine-grained progress bar with true color gradient"""
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

BLOCKS = ' ▏▎▍▌▋▊▉█'
R = '\033[0m'
DIM = '\033[2m'
CYAN = '\033[36m'
GREEN = '\033[32m'
FIXED_JST = timezone(timedelta(hours=9), name='JST')
METRIC_GROUPS = (
    ('Context', None),
    ('5h', '5h Reset'),
    ('7d', '7d Reset'),
)
try:
    from zoneinfo import ZoneInfo
except ImportError:
    JST = FIXED_JST
else:
    try:
        JST = ZoneInfo('Asia/Tokyo')
    except Exception:
        JST = FIXED_JST


def as_dict(value):
    return value if isinstance(value, dict) else {}


def valid_percentage(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return min(max(value, 0), 100)


def load_input():
    try:
        value = json.load(sys.stdin)
    except (json.JSONDecodeError, TypeError, ValueError):
        return {}
    return as_dict(value)

def gradient(pct):
    if pct < 50:
        r = int(pct * 5.1)
        return f'\033[38;2;{r};200;80m'
    else:
        g = int(200 - (pct - 50) * 4)
        return f'\033[38;2;255;{max(g,0)};60m'

def bar(pct, width=10):
    pct = min(max(pct, 0), 100)
    filled = pct * width / 100
    full = int(filled)
    frac = int((filled - full) * 8)
    b = '█' * full
    if full < width:
        b += BLOCKS[frac]
        b += '░' * (width - full - 1)
    return b

def fmt(label, pct):
    p = round(pct)
    return f'{label} {gradient(pct)}{bar(pct)} {p}%{R}'

def fmt_reset(resets_at):
    if not resets_at:
        return ''
    try:
        ts = int(resets_at)
        remaining = ts - int(time.time())
        reset_dt = datetime.fromtimestamp(ts)
        today = datetime.fromtimestamp(time.time()).date()
        fmt_str = '%m/%d %H:%M' if reset_dt.date() != today else '%H:%M'
        clock = reset_dt.strftime(fmt_str)
        if remaining <= 0:
            return f' {DIM}({clock}){R}'
        h, m = divmod(remaining // 60, 60)
        d, h = divmod(h, 24)
        if d > 0:
            rel = f'{d}d{h}h'
        elif h > 0:
            rel = f'{h}h{m}m'
        else:
            rel = f'{m}m'
        return f' {DIM}{clock} ({rel}){R}'
    except (TypeError, ValueError):
        return ''

def get_git_branch(cwd):
    try:
        result = subprocess.run(
            ['git', 'branch', '--show-current'],
            cwd=cwd, capture_output=True, text=True, timeout=3,
            env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0'}
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return None

def get_github_pr(cwd):
    try:
        result = subprocess.run(
            ['gh', 'pr', 'view', '--json', 'number,state', '--jq', r'"\(.number)|\(.state)"'],
            cwd=cwd, capture_output=True, text=True, timeout=5,
            env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0'}
        )
        if result.returncode == 0:
            parts = result.stdout.strip().split('|', 1)
            if len(parts) == 2:
                return {'number': parts[0], 'state': parts[1]}
    except Exception:
        pass
    return None


def percentage_metric(title, value):
    return {
        'title': title,
        'formattedValue': f'{value:g}%',
        'normalizedValue': round(value / 100, 4),
    }


def format_runcat_reset(resets_at):
    if isinstance(resets_at, bool) or not isinstance(resets_at, (int, float)):
        return None
    if isinstance(resets_at, float) and not math.isfinite(resets_at):
        return None
    if resets_at < 0:
        return None
    try:
        return datetime.fromtimestamp(resets_at, JST).strftime('%m/%d %H:%M')
    except (OverflowError, OSError, ValueError):
        return None


def build_runcat_snapshot(
    model,
    context,
    five_hour,
    seven_day,
    five_hour_reset=None,
    seven_day_reset=None,
):
    metrics = [{'title': 'Model', 'formattedValue': model}]
    if context is not None:
        metrics.append(percentage_metric('Context', context))
    for title, value, resets_at in (
        ('5h', five_hour, five_hour_reset),
        ('7d', seven_day, seven_day_reset),
    ):
        if value is None:
            continue
        metrics.append(percentage_metric(title, value))
        formatted_reset = format_runcat_reset(resets_at)
        if formatted_reset is not None:
            metrics.append({
                'title': f'{title} Reset',
                'formattedValue': formatted_reset,
            })

    snapshot = {
        'title': 'Claude Code',
        'symbol': 'staroflife',
        'metrics': metrics,
        'lastUpdatedDate': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
    }
    if context is not None:
        snapshot['metricsBarValue'] = f'{context:g}%'
    return snapshot


def atomic_write_json(output_path, value):
    parent_dir = os.path.dirname(output_path) or '.'
    os.makedirs(parent_dir, exist_ok=True)
    fd = None
    temp_path = None
    try:
        fd, temp_path = tempfile.mkstemp(prefix='.runcat-', dir=parent_dir)
        output_file = os.fdopen(fd, 'w', encoding='utf-8')
        fd = None
        with output_file:
            json.dump(value, output_file, ensure_ascii=False, allow_nan=False)
            output_file.write('\n')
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


def snapshot_has_usage(snapshot):
    metrics = snapshot.get('metrics') if isinstance(snapshot, dict) else None
    if not isinstance(metrics, list):
        return False
    return any(
        isinstance(metric, dict)
        and metric.get('title') in ('Context', '5h', '7d')
        for metric in metrics
    )


def load_existing_snapshot(output_path):
    try:
        with open(output_path, encoding='utf-8') as snapshot_file:
            snapshot = json.load(snapshot_file)
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        return None
    return snapshot if isinstance(snapshot, dict) else None


def existing_snapshot_has_usage(output_path):
    return snapshot_has_usage(load_existing_snapshot(output_path))


def snapshot_metric_groups(snapshot):
    metrics = snapshot.get('metrics') if isinstance(snapshot, dict) else None
    if not isinstance(metrics, list):
        return {}

    metrics_by_title = {
        metric.get('title'): metric
        for metric in metrics
        if isinstance(metric, dict) and isinstance(metric.get('title'), str)
    }
    groups = {}
    for percentage_title, reset_title in METRIC_GROUPS:
        percentage_metric_value = metrics_by_title.get(percentage_title)
        if percentage_metric_value is None:
            continue
        group = [percentage_metric_value]
        if reset_title is not None and reset_title in metrics_by_title:
            group.append(metrics_by_title[reset_title])
        groups[percentage_title] = group
    return groups


def merge_usage_groups(snapshot, existing_snapshot):
    new_groups = snapshot_metric_groups(snapshot)
    existing_groups = snapshot_metric_groups(existing_snapshot)
    merged_snapshot = dict(snapshot)
    merged_metrics = [snapshot['metrics'][0]]
    for percentage_title, _ in METRIC_GROUPS:
        merged_metrics.extend(
            new_groups.get(percentage_title)
            or existing_groups.get(percentage_title, ())
        )
    merged_snapshot['metrics'] = merged_metrics

    if 'Context' not in new_groups and 'Context' in existing_groups:
        if 'metricsBarValue' in existing_snapshot:
            merged_snapshot['metricsBarValue'] = existing_snapshot['metricsBarValue']
    return merged_snapshot


def write_runcat_snapshot(snapshot):
    output_path = os.environ.get('RUNCAT_OUT_FILE') or os.path.expanduser(
        '~/.claude/runcat-usage.json'
    )
    existing_snapshot = load_existing_snapshot(output_path)
    if not snapshot_has_usage(snapshot) and snapshot_has_usage(existing_snapshot):
        return
    if snapshot_has_usage(snapshot) and snapshot_has_usage(existing_snapshot):
        snapshot = merge_usage_groups(snapshot, existing_snapshot)
    atomic_write_json(output_path, snapshot)


def main():
    data = load_input()
    workspace = as_dict(data.get('workspace'))
    cwd = workspace.get('current_dir') or data.get('cwd', os.getcwd())
    branch = get_git_branch(cwd)
    pr_info = get_github_pr(cwd) if branch else None

    model_value = as_dict(data.get('model')).get('display_name')
    valid_model = isinstance(model_value, str) and bool(model_value)
    terminal_model = model_value if valid_model else 'Claude'
    snapshot_model = model_value if valid_model else 'Claude Code'
    header_parts = [terminal_model]
    if branch:
        header_parts.append(f'{CYAN}{branch}{R}')
    if pr_info:
        state_color = GREEN if pr_info['state'].upper() == 'OPEN' else DIM
        header_parts.append(f'{state_color}PR#{pr_info["number"]}{R}')

    header = ' '.join(header_parts)
    lines = [f' {header} ']

    context = valid_percentage(
        as_dict(data.get('context_window')).get('used_percentage')
    )
    if context is not None:
        lines.append(f' {fmt("ctx", context)} ')

    rate_limits = as_dict(data.get('rate_limits'))
    five_data = as_dict(rate_limits.get('five_hour'))
    five_hour = valid_percentage(five_data.get('used_percentage'))
    if five_hour is not None:
        lines.append(
            f' {fmt("5h", five_hour)}{fmt_reset(five_data.get("resets_at"))} '
        )

    week_data = as_dict(rate_limits.get('seven_day'))
    seven_day = valid_percentage(week_data.get('used_percentage'))
    if seven_day is not None:
        lines.append(
            f' {fmt("7d", seven_day)}{fmt_reset(week_data.get("resets_at"))} '
        )

    try:
        snapshot = build_runcat_snapshot(
            snapshot_model,
            context,
            five_hour,
            seven_day,
            five_data.get('resets_at'),
            week_data.get('resets_at'),
        )
        write_runcat_snapshot(snapshot)
    except Exception:
        pass

    print('\n'.join(lines), end='')


if __name__ == '__main__':
    main()
