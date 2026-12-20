"""quiet_audit.py の回帰テスト。

使い方: quiet_audit.py と同じディレクトリに置き、`pytest -q`。
期待値は実装ではなく、これまでのレビューで決めた仕様から取っている。
"""
import json

from quiet_audit import main

NOW = "2026-12-20T09:00:00+00:00"
OLD = "2026-12-20T07:00:00+00:00"


def mk(i, task="patrol", **over):
    """正常な1件。i番目で cursor と時刻が連続する。"""
    t = f"2026-12-20T08:{i:02d}:00+00:00"
    r = {
        "task": task,
        "run_id": f"r{i}",
        "observed_at": t,
        "completed_at": t,
        "status": "ok",
        "verdict": "quiet",
        "attempted": 12,
        "succeeded": 12,
        "found": 0,
        "backlog": 0,
        "oldest_backlog_at": None,
        "cursor_before": 100 + 10 * i,
        "cursor_after": 110 + 10 * i,
        "expect_hours": 24,
    }
    r.update(over)
    return r


def found(i, **over):
    """backlog を扱うテスト用。quiet だと quiet+backlog の整合性が鳴るので found にする。"""
    return mk(i, verdict="found", found=1, **over)


def drop(rec, *keys):
    for k in keys:
        rec.pop(k, None)
    return rec


def run(tmp_path, capsys, records, *args, now=NOW, name="records.jsonl"):
    p = tmp_path / name
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")
    argv = [str(p), "--now", now, *args]
    code = main(argv)
    return code, capsys.readouterr().out


# ---- 全クリア ----

def test_clean_is_silent_and_exit_0(tmp_path, capsys):
    code, out = run(tmp_path, capsys, [mk(0), mk(1), mk(2)], "--check")
    assert code == 0
    assert "静けさは測れている" in out


# ---- backlog ----

def test_backlog_unknown_after_stagnation_fires(tmp_path, capsys):
    recs = [found(0, backlog=3, oldest_backlog_at=OLD),
            found(1, backlog=3, oldest_backlog_at=OLD),
            drop(found(2), "backlog")]
    _, out = run(tmp_path, capsys, recs)
    assert "backlog不明" in out


def test_backlog_unknown_after_genuine_clear_is_silent(tmp_path, capsys):
    recs = [found(0, backlog=3, oldest_backlog_at=OLD),
            found(1, backlog=0),
            drop(found(2), "backlog")]
    _, out = run(tmp_path, capsys, recs)
    assert "backlog不明" not in out


def test_task_without_backlog_never_fires_backlog_unknown(tmp_path, capsys):
    recs = [drop(mk(i), "backlog", "oldest_backlog_at") for i in range(4)]
    code, out = run(tmp_path, capsys, recs, "--check")
    assert "backlog不明" not in out
    assert code == 0


def test_flat_backlog_with_missing_oldest_fires_with_reason(tmp_path, capsys):
    recs = [found(i, backlog=3, oldest_backlog_at=None) for i in range(3)]
    _, out = run(tmp_path, capsys, recs)
    assert "backlog滞留" in out
    assert "理由" in out


def test_shrinking_backlog_with_moving_oldest_is_silent(tmp_path, capsys):
    recs = [found(0, backlog=10, oldest_backlog_at="2026-12-20T07:00:00+00:00"),
            found(1, backlog=5, oldest_backlog_at="2026-12-20T07:30:00+00:00"),
            found(2, backlog=2, oldest_backlog_at="2026-12-20T08:00:00+00:00")]
    _, out = run(tmp_path, capsys, recs)
    assert "backlog滞留" not in out


def test_backlog_increase_fires(tmp_path, capsys):
    recs = [found(0, backlog=2, oldest_backlog_at=OLD),
            found(1, backlog=5, oldest_backlog_at=OLD)]
    _, out = run(tmp_path, capsys, recs)
    assert "backlog滞留" in out


def test_backlog_oldest_in_future_fires(tmp_path, capsys):
    recs = [found(0, backlog=2, oldest_backlog_at="2026-12-21T09:00:00+00:00")]
    _, out = run(tmp_path, capsys, recs)
    assert "時刻異常" in out


# ---- quiet の整合性 ----

def test_quiet_partial_success_fires(tmp_path, capsys):
    _, out = run(tmp_path, capsys, [mk(0, attempted=12, succeeded=5)])
    assert "部分成功" in out


def test_quiet_with_zero_succeeded_is_missing_not_partial(tmp_path, capsys):
    _, out = run(tmp_path, capsys, [mk(0, attempted=12, succeeded=0)])
    assert "記入漏れ" in out
    assert "部分成功" not in out



def test_quiet_with_bad_status_fires(tmp_path, capsys):
    _, out = run(tmp_path, capsys, [mk(0, status="failed")])
    assert "status異常" in out


def test_missing_verdict_fires(tmp_path, capsys):
    _, out = run(tmp_path, capsys, [drop(mk(0), "verdict")])
    assert "記入漏れ" in out and "verdict=欠落" in out


def test_found_without_count_fires(tmp_path, capsys):
    _, out = run(tmp_path, capsys, [mk(0, verdict="found", found=0)])
    assert "不整合" in out


def test_quiet_streak_fires_at_threshold(tmp_path, capsys):
    _, out = run(tmp_path, capsys, [mk(i) for i in range(5)])
    assert "静けさの連続" in out


# ---- cursor ----

def test_cursor_hole_fires(tmp_path, capsys):
    recs = [mk(0), mk(1, cursor_before=999, cursor_after=1009)]
    _, out = run(tmp_path, capsys, recs)
    assert "カーソルの穴" in out


def test_missing_cursor_after_does_not_double_notify(tmp_path, capsys):
    recs = [mk(0), drop(mk(1), "cursor_after"), mk(2)]
    _, out = run(tmp_path, capsys, recs)
    assert "cursor_after=欠落" in out
    assert "カーソルの穴" not in out


def test_cursor_retreat_fires(tmp_path, capsys):
    _, out = run(tmp_path, capsys, [mk(0, cursor_before=100, cursor_after=50)])
    assert "カーソル後退" in out


# ---- 時刻・記録の欠落 ----

def test_same_timestamp_is_not_out_of_order(tmp_path, capsys):
    t = "2026-12-20T08:00:00+00:00"
    recs = [mk(0, completed_at=t, observed_at=t), mk(1, completed_at=t, observed_at=t)]
    _, out = run(tmp_path, capsys, recs)
    assert "順序崩れ" not in out


def test_out_of_order_fires(tmp_path, capsys):
    recs = [mk(0, completed_at="2026-12-20T08:30:00+00:00"),
            mk(1, completed_at="2026-12-20T08:10:00+00:00")]
    _, out = run(tmp_path, capsys, recs)
    assert "順序崩れ" in out


def test_broken_tail_time_fires_even_if_older_rows_are_fine(tmp_path, capsys):
    recs = [mk(0), mk(1), mk(2, completed_at="garbage", observed_at="garbage")]
    _, out = run(tmp_path, capsys, recs)
    assert "時刻不明" in out


def test_naive_tail_time_is_reported_as_tz_missing(tmp_path, capsys):
    recs = [mk(0), mk(1, completed_at="2026-12-20T08:01:00", observed_at="2026-12-20T08:01:00")]
    _, out = run(tmp_path, capsys, recs)
    assert "tzなし" in out


def test_stale_record_fires_missing_record(tmp_path, capsys):
    _, out = run(tmp_path, capsys, [mk(0)], now="2026-12-25T09:00:00+00:00")
    assert "記録の欠落" in out


def test_future_record_fires(tmp_path, capsys):
    _, out = run(tmp_path, capsys, [mk(0)], now="2026-12-19T09:00:00+00:00")
    assert "時刻が未来" in out


def test_expect_hours_unset_fires(tmp_path, capsys):
    recs = [drop(mk(0), "expect_hours")]
    _, out = run(tmp_path, capsys, recs)
    assert "期待間隔未設定" in out


def test_expect_hours_zero_in_record_is_unset(tmp_path, capsys):
    _, out = run(tmp_path, capsys, [mk(0, expect_hours=0)])
    assert "期待間隔未設定" in out


def test_cli_expect_hours_fills_in(tmp_path, capsys):
    recs = [drop(mk(0), "expect_hours")]
    _, out = run(tmp_path, capsys, recs, "--expect-hours", "24")
    assert "期待間隔未設定" not in out


# ---- 入力そのもの ----

def test_empty_file_fires_and_check_returns_1(tmp_path, capsys):
    p = tmp_path / "empty.jsonl"
    p.write_text("", encoding="utf-8")
    code = main([str(p), "--now", NOW, "--check"])
    out = capsys.readouterr().out
    assert "記録なし" in out
    assert code == 1


def test_missing_input_file_check_returns_1(tmp_path, capsys):
    code = main([str(tmp_path / "nope.jsonl"), "--now", NOW, "--check"])
    out = capsys.readouterr().out
    assert "入力ファイル欠落" in out
    assert code == 1


def test_parse_error_fires(tmp_path, capsys):
    p = tmp_path / "bad.jsonl"
    p.write_text(json.dumps(mk(0)) + "\n{not json\n", encoding="utf-8")
    main([str(p), "--now", NOW])
    out = capsys.readouterr().out
    assert "パース失敗" in out


def test_missing_task_fires(tmp_path, capsys):
    _, out = run(tmp_path, capsys, [drop(mk(0), "task")])
    assert "task欠落" in out


def test_naive_now_is_rejected_with_exit_2(tmp_path, capsys):
    p = tmp_path / "r.jsonl"
    p.write_text(json.dumps(mk(0)) + "\n", encoding="utf-8")
    assert main([str(p), "--now", "2026-12-20T09:00:00"]) == 2


def test_nonpositive_expect_hours_arg_is_rejected(tmp_path, capsys):
    p = tmp_path / "r.jsonl"
    p.write_text(json.dumps(mk(0)) + "\n", encoding="utf-8")
    assert main([str(p), "--now", NOW, "--expect-hours", "0"]) == 2


# ---- exit code と --state ----

def test_check_returns_1_when_issue(tmp_path, capsys):
    code, _ = run(tmp_path, capsys, [mk(0, attempted=12, succeeded=5)], "--check")
    assert code == 1


def test_default_exit_is_0_even_with_issue(tmp_path, capsys):
    code, _ = run(tmp_path, capsys, [mk(0, attempted=12, succeeded=5)])
    assert code == 0


def test_state_all_suppressed_is_not_all_clear(tmp_path, capsys):
    state = str(tmp_path / "state.json")
    recs = [mk(0, attempted=12, succeeded=5)]
    run(tmp_path, capsys, recs, "--state", state)
    code, out = run(tmp_path, capsys, recs, "--state", state, "--check")
    assert "未解決1件" in out
    assert "静けさは測れている" not in out
    assert code == 1


def test_state_partial_suppression_reports_count(tmp_path, capsys):
    state = str(tmp_path / "state.json")
    first = [mk(0, attempted=12, succeeded=5), mk(1)]
    run(tmp_path, capsys, first, "--state", state)
    second = first + [mk(2, attempted=12, succeeded=5)]
    _, out = run(tmp_path, capsys, second, "--state", state)
    assert "抑制中 1件" in out


def test_state_resolved_issue_renotifies_on_recurrence(tmp_path, capsys):
    state = str(tmp_path / "state.json")
    bad = [mk(0, attempted=12, succeeded=5)]
    good = [mk(0)]
    run(tmp_path, capsys, bad, "--state", state)
    run(tmp_path, capsys, good, "--state", state)
    _, out = run(tmp_path, capsys, bad, "--state", state)
    assert "部分成功" in out


def test_corrupt_state_is_reported(tmp_path, capsys):
    state = tmp_path / "state.json"
    state.write_text("{broken", encoding="utf-8")
    _, out = run(tmp_path, capsys, [mk(0)], "--state", str(state))
    assert "state読み込み失敗" in out


# ---- 第9回レビュー（Claude） ----

def test_quiet_streak_suppressed_on_repeat(tmp_path, capsys):
    state = str(tmp_path / "state.json")
    recs = [mk(i) for i in range(6)]
    run(tmp_path, capsys, recs, "--state", state)
    code, out = run(tmp_path, capsys, recs, "--state", state, "--check")
    assert "静けさの連続" not in out
    assert "未解決" in out


def test_require_task_absent_fires(tmp_path, capsys):
    _, out = run(tmp_path, capsys, [mk(0)], "--require-task", "other")
    assert "task不在" in out


def test_expect_hours_cannot_be_overridden_by_record(tmp_path, capsys):
    _, out = run(tmp_path, capsys, [mk(0, expect_hours=99999)],
                 "--expect-hours", "1", now="2026-12-20T12:00:00+00:00")
    assert "記録の欠落" in out


def test_backlog_old_increase_does_not_keep_firing(tmp_path, capsys):
    recs = [found(0, backlog=2, oldest_backlog_at=OLD),
            found(1, backlog=5, oldest_backlog_at=OLD),
            found(2, backlog=3, oldest_backlog_at=OLD),
            found(3, backlog=1, oldest_backlog_at=OLD)]
    _, out = run(tmp_path, capsys, recs)
    assert "backlog滞留" not in out


def test_empty_cursor_after_fires(tmp_path, capsys):
    _, out = run(tmp_path, capsys, [mk(0, cursor_after="")])
    assert "記入漏れ" in out or "cursor_after" in out


def test_found_with_failed_status_fires(tmp_path, capsys):
    _, out = run(tmp_path, capsys, [mk(0, verdict="found", found=1, status="failed")])
    assert "status" in out


def test_duplicate_run_id_fires(tmp_path, capsys):
    recs = [mk(0), mk(1, run_id="r0")]
    _, out = run(tmp_path, capsys, recs)
    assert "run_id重複" in out


def test_multi_task_only_stale_fires(tmp_path, capsys):
    recs = [mk(0, task="a"), mk(0, task="b", completed_at="2026-12-20T08:30:00+00:00",
                                  observed_at="2026-12-20T08:30:00+00:00")]
    _, out = run(tmp_path, capsys, recs, now="2026-12-22T09:00:00+00:00")
    assert "task=a" in out

def test_backlog_worsening_renotifies(tmp_path, capsys):
    state = str(tmp_path / "state.json")
    first = [found(0, backlog=3, oldest_backlog_at=OLD),
             found(1, backlog=3, oldest_backlog_at=OLD)]
    run(tmp_path, capsys, first, "--state", state)
    second = first + [found(2, backlog=300, oldest_backlog_at=OLD)]
    _, out = run(tmp_path, capsys, second, "--state", state)
    assert "backlog滞留" in out
