#!/usr/bin/env python3
import argparse
import json
import math
import os
import sys
from datetime import datetime, timezone

VALID_VERDICTS = {"quiet", "found"}
FUTURE_TOLERANCE_HOURS = 5.0 / 60.0


def parse_dt_raw(value):
    if not isinstance(value, str) or not value.strip():
        return None
    s = value.strip()
    try:
        if s.endswith("Z") or s.endswith("z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt


def parse_dt(value):
    dt = parse_dt_raw(value)
    if dt is None or dt.tzinfo is None:
        return None
    return dt


def _elapsed_hours(dt, now):
    try:
        if dt is None or now is None:
            return None
        if dt.tzinfo is None or now.tzinfo is None:
            return None
        return (now - dt).total_seconds() / 3600.0
    except Exception:
        return None


def _oldest_status(oldest, now):
    """Return (dt_or_None, elapsed_hours_or_None, reason_or_None)."""
    if not isinstance(oldest, str) or not oldest.strip():
        return None, None, "oldest_backlog_atが欠落/不正のため経過判定不能"
    raw_dt = parse_dt_raw(oldest)
    if raw_dt is None:
        return None, None, "oldest_backlog_atがパース不能のため経過判定不能"
    if raw_dt.tzinfo is None:
        return None, None, "oldest_backlog_atがtzなしのため経過判定不能（偽陽性になり得る）"
    return raw_dt, _elapsed_hours(raw_dt, now), None


def _normalize_for_compare(value):
    if is_number(value):
        return ("num", to_number(value))
    return ("str", str(value))


def is_number(value):
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return False
        if "_" in s:
            return False
        low = s.lower()
        if low in ("nan", "+nan", "-nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"):
            return False
        try:
            v = float(s)
        except ValueError:
            return False
        return math.isfinite(v)
    return False


def to_number(value):
    if not is_number(value):
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        s = value.strip()
        if "." in s or "e" in s.lower():
            try:
                v = float(s)
            except ValueError:
                return None
            return v if math.isfinite(v) else None
        try:
            return int(s)
        except ValueError:
            try:
                v = float(s)
            except ValueError:
                return None
            return v if math.isfinite(v) else None
    return None


def fmt_num(value):
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def normalize_task(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return str(value)
        return fmt_num(value) if isinstance(value, float) else str(value)
    if isinstance(value, (list, dict)):
        try:
            return json.dumps(value, ensure_ascii=False, sort_keys=True)
        except Exception:
            return str(value)
    return str(value)


def normalize_run_id(value, line_no):
    if value is None or (isinstance(value, str) and value == ""):
        return f"line{line_no}"
    if isinstance(value, (list, dict)):
        try:
            return json.dumps(value, ensure_ascii=False, sort_keys=True)
        except Exception:
            return str(value)
    return value


def load_state(path):
    if not path:
        return {}, None
    if not os.path.exists(path):
        return {}, None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data, None
        return {}, f"stateがdictではありません path={path}"
    except OSError as e:
        return {}, f"{type(e).__name__}: {e}"
    except Exception as e:
        return {}, f"{type(e).__name__}: {e}"


def save_state(path, state):
    if not path:
        return None
    tmp_path = f"{path}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8", errors="replace") as f:
            json.dump(state, f, ensure_ascii=False, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
        return None
    except Exception as e:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
        return f"{type(e).__name__}: {e}"


def _best_time(rec):
    """Return (raw_value, tz-aware datetime or None) preferring a parseable field."""
    for field in ("completed_at", "observed_at"):
        v = rec.get(field)
        if isinstance(v, str) and v.strip():
            dt = parse_dt(v)
            if dt is not None:
                return v, dt
    return None, None


def _is_valid_cursor(value, present=True):
    if not present:
        return False
    if value is None:
        return False
    if isinstance(value, bool) or isinstance(value, (list, dict)):
        return False
    if isinstance(value, str) and not value.strip():
        return False
    return True


def _parse_ack(spec, now):
    """Parse 'key@deadline' or 'key=deadline'. Return (key, deadline_dt) or None."""
    if not isinstance(spec, str) or not spec.strip():
        return None
    spec = spec.strip()
    if "@" in spec:
        key, _, deadline_s = spec.rpartition("@")
    elif "=" in spec:
        key, _, deadline_s = spec.rpartition("=")
    else:
        return None
    if not key or not deadline_s:
        return None
    dt = parse_dt(deadline_s)
    if dt is None:
        return None
    if dt <= now:
        return None
    return key, dt


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("path")
    parser.add_argument("--quiet-streak", type=int, default=5)
    parser.add_argument("--now", default=None)
    parser.add_argument("--state", default=None)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--expect-hours", type=float, default=None)
    parser.add_argument("--backlog-hours", type=float, default=48.0)
    parser.add_argument("--grace-hours", type=float, default=1.0)
    parser.add_argument("--require-task", action="append", default=[])
    parser.add_argument("--ack", action="append", default=[])
    args = parser.parse_args(argv)

    if not isinstance(args.quiet_streak, int) or isinstance(args.quiet_streak, bool) or args.quiet_streak <= 0:
        print(f"[席] --quiet-streak は1以上の整数にしてください value={args.quiet_streak}", file=sys.stderr)
        return 2
    if args.expect_hours is not None and not math.isfinite(args.expect_hours):
        print(f"[席] --expect-hours の値が不正 value={args.expect_hours}", file=sys.stderr)
        return 2
    if args.expect_hours is not None and args.expect_hours <= 0:
        print(f"[席] --expect-hours は0より大きくしてください value={args.expect_hours}", file=sys.stderr)
        return 2
    if args.backlog_hours is not None and not math.isfinite(args.backlog_hours):
        print(f"[席] --backlog-hours の値が不正 value={args.backlog_hours}", file=sys.stderr)
        return 2
    if args.backlog_hours is not None and args.backlog_hours <= 0:
        print(f"[席] --backlog-hours は0より大きくしてください value={args.backlog_hours}", file=sys.stderr)
        return 2
    if args.grace_hours is not None and not math.isfinite(args.grace_hours):
        print(f"[席] --grace-hours の値が不正 value={args.grace_hours}", file=sys.stderr)
        return 2
    if args.grace_hours is not None and args.grace_hours < 0:
        print(f"[席] --grace-hours は0以上にしてください value={args.grace_hours}", file=sys.stderr)
        return 2

    if args.now is not None:
        raw_dt = parse_dt_raw(args.now)
        if raw_dt is None:
            print(f"[席] --now の値が不正（時刻としてパース不能） value={args.now}", file=sys.stderr)
            return 2
        if raw_dt.tzinfo is None:
            print(f"[席] --now の値が不正（tzなし） value={args.now}", file=sys.stderr)
            return 2
        now = raw_dt
    else:
        now = datetime.now(timezone.utc)

    acks = {}
    for spec in args.ack or []:
        parsed = _parse_ack(spec, now)
        if parsed:
            acks[parsed[0]] = parsed[1]

    issues = []

    def add(key, metric, line):
        issues.append({"key": str(key), "metric": metric, "line": line})

    try:
        with open(args.path, "r", encoding="utf-8", errors="replace") as f:
            raw_lines = f.readlines()
    except OSError as e:
        print(f"[席] 入力ファイル欠落 path={args.path} error={type(e).__name__}")
        return 1 if args.check else 0

    if not raw_lines or all(not ln.strip() for ln in raw_lines):
        add("empty_file", 1, f"[席] 記録なし path={args.path}")
        records = []
    else:
        records = []
        for idx, raw in enumerate(raw_lines, start=1):
            if not raw.strip():
                continue
            if "\ufffd" in raw:
                add(
                    f"invalid_encoding:{idx}",
                    1,
                    f"[席] 文字化け（U+FFFD） line={idx}",
                )
            try:
                obj = json.loads(raw)
            except Exception:
                add(f"parse_error:{idx}", 1, f"[席] パース失敗 line={idx}")
                continue
            if not isinstance(obj, dict):
                add(f"parse_error:{idx}", 1, f"[席] パース失敗 line={idx}")
                continue
            obj["_line"] = idx
            records.append(obj)

    usable_records = []
    for rec in records:
        raw_task = rec.get("task")
        if "task" not in rec or raw_task is None or (isinstance(raw_task, str) and not raw_task.strip()):
            add(
                f"missing_task:line={rec['_line']}",
                1,
                f"[席] task欠落 line={rec['_line']}",
            )
        else:
            usable_records.append(rec)

    by_task = {}
    task_order = []
    for rec in usable_records:
        task = normalize_task(rec.get("task"))
        if task not in by_task:
            by_task[task] = []
            task_order.append(task)
        by_task[task].append(rec)

    for req in args.require_task or []:
        req_task = normalize_task(req)
        if req_task not in by_task:
            add(
                f"require_task:{req_task}",
                1,
                f"[席] task不在 task={req_task} --require-task",
            )

    seen_run_ids = {}
    for rec in records:
        raw_task = rec.get("task")
        has_task = "task" in rec and raw_task is not None and not (isinstance(raw_task, str) and not raw_task.strip())
        task = normalize_task(raw_task) if has_task else "欠落"
        uniq = normalize_run_id(rec.get("run_id"), rec["_line"])
        line_no = rec["_line"]
        run_key = f"run={uniq}:line={line_no}"
        verdict = rec.get("verdict")
        attempted = rec.get("attempted")
        succeeded = rec.get("succeeded")
        found = rec.get("found")

        raw_run_id = rec.get("run_id")
        if "run_id" in rec and raw_run_id is not None and not (isinstance(raw_run_id, str) and not raw_run_id.strip()):
            bucket = seen_run_ids.setdefault(task, set())
            dedup_key = json.dumps(uniq, ensure_ascii=False, sort_keys=True, default=str)
            if dedup_key in bucket:
                add(
                    f"run_id_duplicate:task={task}:run={uniq}",
                    1,
                    f"[席] run_id重複 task={task} run_id={uniq} line={line_no}",
                )
            else:
                bucket.add(dedup_key)

        if "verdict" not in rec or not isinstance(verdict, str) or verdict not in VALID_VERDICTS:
            v_disp = verdict if "verdict" in rec and verdict is not None else "欠落"
            add(
                f"missing_verdict:task={task}:{run_key}",
                1,
                f"[席] 記入漏れ task={task} run_id={uniq} verdict={v_disp}",
            )

        quiet_missing = False
        if verdict == "quiet":
            attempted_num = to_number(attempted) if is_number(attempted) else None
            succeeded_num = to_number(succeeded) if is_number(succeeded) else None
            if (
                attempted_num is None
                or attempted_num <= 0
                or succeeded_num is None
                or succeeded_num <= 0
            ):
                quiet_missing = True
                a_disp = attempted if attempted is not None else "欠落"
                s_disp = succeeded if succeeded is not None else "欠落"
                add(
                    f"missing:task={task}:{run_key}",
                    1,
                    f"[席] 記入漏れ task={task} run_id={uniq} verdict=quiet attempted={a_disp} succeeded={s_disp}",
                )

        if verdict in ("quiet", "found"):
            if not _is_valid_cursor(rec.get("cursor_after"), "cursor_after" in rec):
                ca_disp = rec.get("cursor_after") if "cursor_after" in rec and rec.get("cursor_after") is not None else "欠落"
                add(
                    f"missing_cursor_after:task={task}:{run_key}",
                    1,
                    f"[席] 記入漏れ task={task} run_id={uniq} verdict={verdict} cursor_after={ca_disp}",
                )
            if not _is_valid_cursor(rec.get("cursor_before"), "cursor_before" in rec):
                cb_disp = rec.get("cursor_before") if "cursor_before" in rec and rec.get("cursor_before") is not None else "欠落"
                add(
                    f"missing_cursor_before:task={task}:{run_key}",
                    1,
                    f"[席] 記入漏れ task={task} run_id={uniq} verdict={verdict} cursor_before={cb_disp}",
                )

        if verdict == "quiet" and is_number(found) and to_number(found) > 0:
            add(
                f"consistency_found:task={task}:{run_key}",
                to_number(found),
                f"[席] 整合性 task={task} run_id={uniq} verdict=quiet found={fmt_num(to_number(found))}",
            )

        if verdict == "found":
            if not is_number(found) or to_number(found) <= 0:
                f_disp = found if found is not None else "欠落"
                add(
                    f"consistency_found_missing:task={task}:{run_key}",
                    1,
                    f"[席] 不整合 task={task} run_id={uniq} verdict=found found={f_disp}",
                )

        if verdict == "quiet" and not quiet_missing and is_number(attempted) and is_number(succeeded):
            a_num = to_number(attempted)
            s_num = to_number(succeeded)
            if a_num > 0 and 0 < s_num < a_num:
                add(
                    f"quiet_partial:task={task}:{run_key}",
                    1,
                    f"[席] 部分成功 task={task} run_id={uniq} verdict=quiet attempted={fmt_num(a_num)} succeeded={fmt_num(s_num)}",
                )

        if verdict in ("quiet", "found") and rec.get("status") != "ok":
            s_disp = rec.get("status") if rec.get("status") is not None else "欠落"
            add(
                f"status:task={task}:{run_key}",
                1,
                f"[席] status異常 task={task} run_id={uniq} verdict={verdict} status={s_disp}",
            )

        if is_number(succeeded) and is_number(attempted):
            if to_number(succeeded) > to_number(attempted):
                add(
                    f"consistency_succeeded:task={task}:{run_key}",
                    to_number(succeeded) - to_number(attempted),
                    f"[席] 整合性 task={task} run_id={uniq} succeeded={fmt_num(to_number(succeeded))} attempted={fmt_num(to_number(attempted))}",
                )

        cb = rec.get("cursor_before")
        ca = rec.get("cursor_after")
        if _is_valid_cursor(cb, "cursor_before" in rec) and _is_valid_cursor(ca, "cursor_after" in rec) and is_number(cb) and is_number(ca):
            if to_number(ca) < to_number(cb):
                add(
                    f"cursor_retreat:task={task}:{run_key}",
                    1,
                    f"[席] カーソル後退 task={task} run_id={uniq} cursor_before={fmt_num(to_number(cb))} cursor_after={fmt_num(to_number(ca))}",
                )

    for task in task_order:
        prev_after = None
        prev_seen = False
        for rec in by_task[task]:
            uniq = normalize_run_id(rec.get("run_id"), rec["_line"])
            cb = rec.get("cursor_before")
            ca = rec.get("cursor_after")
            cb_valid = _is_valid_cursor(cb, "cursor_before" in rec)
            ca_valid = _is_valid_cursor(ca, "cursor_after" in rec)
            if prev_seen:
                if not cb_valid or prev_after is None or _normalize_for_compare(cb) != _normalize_for_compare(prev_after):
                    cb_disp = cb if cb_valid else "欠落"
                    prev_disp = prev_after if prev_after is not None else "欠落"
                    detail = f"cursor_before={cb_disp} previous_cursor_after={prev_disp} expected={prev_disp} actual={cb_disp}"
                    if is_number(cb) and is_number(prev_after):
                        diff = to_number(cb) - to_number(prev_after)
                        detail += f" 差分={fmt_num(diff)} (actual-expected={fmt_num(diff)})"
                    elif cb_valid and prev_after is not None:
                        detail += f" 差分=不一致 expected={prev_disp} actual={cb_disp}"
                    else:
                        detail += " 差分=欠落/不明"
                    add(
                        f"cursor_hole:task={task}:run={uniq}:line={rec['_line']}",
                        1,
                        f"[席] カーソルの穴 task={task} run_id={uniq} {detail}",
                    )
            if ca_valid:
                prev_after = ca
                prev_seen = True
            else:
                prev_after = None
                prev_seen = False

    for task in task_order:
        recs = by_task[task]

        trailing = []
        backlog_unknown_recs = []
        for rec in recs:
            if is_number(rec.get("backlog")) and to_number(rec.get("backlog")) > 0:
                trailing.append((to_number(rec.get("backlog")), rec.get("oldest_backlog_at")))
            elif not is_number(rec.get("backlog")):
                if trailing:
                    backlog_unknown_recs.append(rec)
                trailing = []
            else:
                trailing = []

        for rec in backlog_unknown_recs:
            uniq = normalize_run_id(rec.get("run_id"), rec["_line"])
            b_disp = rec.get("backlog") if "backlog" in rec and rec.get("backlog") is not None else "欠落"
            add(
                f"backlog_unknown:task={task}:run={uniq}:line={rec['_line']}",
                1,
                f"[席] backlog不明 task={task} run_id={uniq} backlog={b_disp}",
            )

        streak = 0
        streak_segment = []
        for rec in recs:
            if (
                rec.get("status") == "ok"
                and rec.get("verdict") == "quiet"
                and is_number(rec.get("attempted"))
                and is_number(rec.get("succeeded"))
                and to_number(rec.get("attempted")) > 0
                and to_number(rec.get("succeeded")) == to_number(rec.get("attempted"))
            ):
                streak += 1
                streak_segment.append(rec)
            else:
                streak = 0
                streak_segment = []
        if args.quiet_streak > 0 and streak >= args.quiet_streak:
            no_progress = 0
            for rec in streak_segment:
                cb = rec.get("cursor_before")
                ca = rec.get("cursor_after")
                if _is_valid_cursor(cb, "cursor_before" in rec) and _is_valid_cursor(ca, "cursor_after" in rec):
                    if _normalize_for_compare(cb) == _normalize_for_compare(ca):
                        no_progress += 1
            extra = ""
            if no_progress:
                extra = f" cursor_before==cursor_after連続={no_progress} cursor停滞={no_progress}"
            add(
                f"quiet_streak:task={task}",
                1,
                f"[席] 静けさの連続 task={task} 連続={streak}{extra}",
            )

        if trailing:
            last_val, last_oldest = trailing[-1]
            odt, elapsed_h, unknown_reason = _oldest_status(last_oldest, now)
            if odt is not None and elapsed_h is not None and elapsed_h < -FUTURE_TOLERANCE_HOURS:
                add(
                    f"backlog_oldest_future:task={task}",
                    1,
                    f"[席] 時刻異常 task={task} oldest_backlog_at={last_oldest} 経過={elapsed_h:.1f}h（未来）",
                )
            else:
                recent = trailing[-3:]
                has_increase = any(recent[i][0] > recent[i - 1][0] for i in range(1, len(recent)))
                should_notify = False
                if odt is None:
                    should_notify = True
                elif has_increase:
                    should_notify = True
                elif len(trailing) >= 2:
                    prev_val, prev_oldest = trailing[-2]
                    if last_val == prev_val or _normalize_for_compare(last_oldest) == _normalize_for_compare(prev_oldest):
                        if elapsed_h is not None and elapsed_h > float(args.backlog_hours):
                            should_notify = True
                elif elapsed_h is not None and elapsed_h > float(args.backlog_hours):
                    should_notify = True
                if should_notify:
                    elapsed_str = ""
                    if last_oldest is not None:
                        if elapsed_h is not None:
                            elapsed_str = f" oldest_backlog_at={last_oldest} 経過={elapsed_h:.1f}h"
                        else:
                            elapsed_str = f" oldest_backlog_at={last_oldest}"
                            if unknown_reason:
                                elapsed_str += f" 理由={unknown_reason}"
                    elif unknown_reason:
                        elapsed_str = f" 理由={unknown_reason}"
                    add(
                        f"backlog:task={task}",
                        last_val,
                        f"[席] backlog滞留 task={task} 連続={len(trailing)}{elapsed_str}",
                    )

        if recs:
            best_rec = None
            best_raw = None
            best_dt = None
            for rec in recs:
                raw_v, dt_v = _best_time(rec)
                if dt_v is not None and (best_dt is None or dt_v >= best_dt):
                    best_rec, best_raw, best_dt = rec, raw_v, dt_v
            last = recs[-1]
            last_raw, last_dt = _best_time(last)
            if (
                best_rec is not None
                and best_rec is not last
                and last_dt is not None
                and best_dt is not None
                and best_dt > last_dt
            ):
                add(
                    f"order:task={task}",
                    1,
                    f"[席] 順序崩れ task={task} 末尾行より時刻が新しい記録あり 最新={best_raw} 末尾line={last['_line']} 最新line={best_rec['_line']}",
                )
            candidates = []
            raw_expect = last.get("expect_hours")
            if is_number(raw_expect) and to_number(raw_expect) > 0:
                candidates.append(to_number(raw_expect))
            if args.expect_hours is not None:
                candidates.append(args.expect_hours)
            if candidates:
                expect = min(candidates)
                expect_valid = True
            else:
                expect = raw_expect
                expect_valid = False
            if not expect_valid:
                e_disp = expect if expect is not None else "欠落"
                add(
                    f"expect_hours_unset:task={task}",
                    1,
                    f"[席] 期待間隔未設定 task={task} expect_hours={e_disp} --expect-hours=未設定",
                )
            if last_dt is None:
                naive_raw = None
                any_raw = None
                for field in ("completed_at", "observed_at"):
                    v = last.get(field)
                    if v:
                        if any_raw is None:
                            any_raw = v
                        raw_dt = parse_dt_raw(v) if isinstance(v, str) else None
                        if raw_dt is not None and raw_dt.tzinfo is None and naive_raw is None:
                            naive_raw = v
                expect_disp = fmt_num(to_number(expect)) if expect_valid else (expect if expect is not None else "欠落")
                if naive_raw is not None:
                    add(
                        f"missing_record_unknown_time:task={task}",
                        1,
                        f"[席] 時刻不明(tzなし) task={task} 最終={naive_raw} expect_hours={expect_disp}",
                    )
                elif any_raw is not None:
                    add(
                        f"missing_record_unknown_time:task={task}",
                        1,
                        f"[席] 時刻不明 task={task} 最終={any_raw} expect_hours={expect_disp}",
                    )
                else:
                    add(
                        f"missing_record_unknown_time:task={task}",
                        1,
                        f"[席] 時刻不明 task={task} 最終=欠落 expect_hours={expect_disp}",
                    )
            elif expect_valid:
                elapsed_h = _elapsed_hours(last_dt, now)
                if elapsed_h is not None and elapsed_h < -FUTURE_TOLERANCE_HOURS:
                    add(
                        f"missing_record_future:task={task}",
                        1,
                        f"[席] 時刻が未来 task={task} 最終={last_raw} 経過={elapsed_h:.1f}h expect_hours={fmt_num(to_number(expect))}",
                    )
                elif elapsed_h is not None and elapsed_h > float(to_number(expect)) + float(args.grace_hours):
                    expect_num = to_number(expect)
                    metric = int(elapsed_h / expect_num) if expect_num else 1
                    add(
                        f"missing_record:task={task}",
                        metric,
                        f"[席] 記録の欠落 task={task} 最終={last_raw} 経過={elapsed_h:.1f}h expect_hours={fmt_num(expect_num)}",
                    )

    old_state = {}
    state_load_error = None
    if args.state:
        old_state, state_load_error = load_state(args.state)

    emitted = []
    for issue in issues:
        if args.state and not state_load_error:
            prev = old_state.get(issue["key"])
            if isinstance(prev, dict):
                prev_metric = prev.get("metric")
                if is_number(prev_metric) and is_number(issue["metric"]) and issue["metric"] <= to_number(prev_metric):
                    continue
            elif is_number(prev) and is_number(issue["metric"]) and issue["metric"] <= to_number(prev):
                continue
        emitted.append(issue)

    save_error = None
    if args.state:
        new_state = {}
        for issue in issues:
            new_state[issue["key"]] = {"metric": issue["metric"]}
        save_error = save_state(args.state, new_state)

    has_state_error = state_load_error is not None or save_error is not None
    if state_load_error:
        print(f"[席] state読み込み失敗 path={args.state} error={state_load_error}")
    if save_error:
        print(f"[席] state書き込み失敗 path={args.state} error={save_error}")

    if acks and emitted:
        acked = [iss for iss in emitted if iss["key"] in acks]
        unacked = [iss for iss in emitted if iss["key"] not in acks]
        if acked and not unacked:
            print(f"[席] 確認済み {len(acked)}件（--ack期限内）")
            return 0
        if acked:
            emitted = unacked
            if not emitted:
                print(f"[席] 確認済み {len(acked)}件（--ack期限内）")
                return 0

    if emitted:
        for issue in emitted:
            print(issue["line"])
        suppressed = len(issues) - len(emitted)
        if suppressed > 0:
            print(f"[席] 抑制中 {suppressed}件（未解決{len(issues)}件）")
        return 1 if (args.check and issues) else 0

    if issues:
        print(f"[席] 未解決{len(issues)}件（--state抑制中）")
        return 1 if args.check else 0

    if has_state_error:
        return 1 if args.check else 0

    print("静けさは測れている")
    return 0


if __name__ == "__main__":
    sys.exit(main())
