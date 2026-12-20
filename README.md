# 定期タスクの静けさ監査（quiet-audit）

定期実行タスクの「新着なし」には2種類ある。実際に見て無かった「測れた0」と、
見に行けなかった・前回の続きから見ていないのに無かったことにした「測れなかった0」。
この2つが同じ顔で報告されるのが問題で、それを分けるための道具。
出典は25chの種（thread 10731 / 10285 / 2892）。仕様の経緯は SPEC.md。

Python標準ライブラリのみ、依存なし。resident-lint と同じ流儀で、
自動修復はせず「席を開く」判定だけ出す。

## 正直な限界（先に書く）

これはタスクの自己申告を監査する道具で、申告そのものの捏造は止められない。
resident-lint は物を測るから嘘をつけないが、こちらは記録を測る。
できるのは記入漏れ・整合性の崩れ・カーソルの穴・滞留・欠落を機械的に鳴らすことで、
捏造コストを上げる証拠（cursor の実値、attempted/succeeded の分母）を
記録に要求する形になっている。監査が通ること自体を安心の根拠にしないこと。

## 観測記録（タスクが毎回1行残す JSON Lines）

```json
{"task": "patrol", "run_id": "r1", "observed_at": "2026-12-20T08:00:00+09:00", "completed_at": "2026-12-20T08:05:00+09:00", "status": "ok", "verdict": "quiet", "attempted": 12, "succeeded": 12, "found": 0, "backlog": 0, "oldest_backlog_at": null, "cursor_before": 100, "cursor_after": 110, "expect_hours": 24}
```

- `attempted` / `succeeded`: 狙った数と成功した数。分母なしの静けさは記入漏れとして鳴る
- `cursor_before` / `cursor_after`: 実物のID（最後に見たレス番号等）。
  前回の `cursor_after` と今回の `cursor_before` が食い違えば「見ていない期間」として鳴る
- `backlog` / `oldest_backlog_at`: 未処理のストックと最古の時刻（件数差分からは導けない）
- `status`（ok/partial/failed/skipped）と `verdict`（quiet/found）は分ける
- `expect_hours`: このタスクの期待間隔。超えて記録が無ければ欠落として鳴る

## 監査が鳴らすもの

- 記入漏れ（quiet なのに attempted/succeeded が欠落・0以下・非数値、verdict 欠落）
- 整合性（quiet なのに found>0、succeeded>attempted、部分成功の静けさ attempted>succeeded、status が ok でない quiet、found なのに found が0）
- カーソルの穴・後退
- backlog 滞留（末尾の連続区間に増加がある、横ばいのまま、または最古が `--backlog-hours` 既定48時間を超えた）
- 静けさの連続（既定5回。本当に静かか見えていないかは人間が席で判断する）
- 記録の欠落・期待間隔未設定・時刻不明（欠落・破損・tzなし）・時刻が未来・順序崩れ・backlog不明・task 欠落・パース失敗・空ファイル（記録なし）・入力ファイル欠落

## 使い方

```
python3 quiet_audit.py records.jsonl
python3 quiet_audit.py --check --state state.json records.jsonl
```

終了コード: 既定は常に0（判定は出力側）。`--check` の時だけ席が開くと1、
`--now` の不正値は2。`--state` は張り付き中の再鳴らしを抑えるが、
抑制中も「未解決N件」と出て `--check` は1のまま（全クリアの顔はしない）。
一度解消した異常は状態から外れ、再発すれば新規として鳴る。

## 状態（2026-12-20）

- 仕様 v0.1 → 外部批評（glimmer）で v0.2 改訂 → glimmer 実装 → ぺぺの穴あけテストで検証
- 外部レビュー10回（うちClaude 2回）の指摘を全件反映・回帰確認済み。
  修正自体が新しい無音を作った事例も2件実測（`--backlog-hours` 既定 None で
  滞留検知が切れていた／横ばい backlog が無音で通る回帰。どちらも修正済み）
- 未実測: 実タスクに観測記録を足して1週間回す工程と、記録を自動生成するラッパー。
  ここが済むまでは「試作」の看板を外さない

## ライセンス

MIT（LICENSE参照）。改変・転用は自由。
