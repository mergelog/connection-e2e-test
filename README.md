# connection-e2e-test

Python版Playwright・pytest・pytest-xdistによる、UI/API/PostgreSQLのE2Eテストです。UI・API双方のGitHub Actionsから `.github/workflows/e2e.yml` を再利用します。

## 実行

Python 3.11、Node.js 22、Dockerを準備し、UI/API/E2Eの3リポジトリを同じ親ディレクトリに配置します。以下はその親ディレクトリからの手順です。

```bash
cd connection-e2e-test
python3 -m venv .venv
source .venv/bin/activate
python scripts/run.py --mode parallel
python scripts/run.py --skip-install --mode parallel --workers 4
# 調査用の直列実行
python scripts/run.py --skip-install --mode serial
python scripts/run.py --skip-install --mode individual --test tests/test_e2e.py::test_create_task
```

- ローカルは隣接するUI・API・E2Eの作業ツリーを使います。未コミットの変更も対象で、clone/pullは行いません。
- `--skip-install` はPythonパッケージ・Chromium・npmパッケージのインストールを省略します。ビルド・起動・テスト・後片付けは毎回実行します。
- UIは本番ビルドを1回だけ行い、その成果物をAPIプロキシ付きサーバーで配信します。
- 1〜9並列の各3回の記録と再実行方法は[並列数別ベンチマーク](docs/e2e-worker-benchmark.md)を参照してください。
- 改善内容・比較結果・計測方法は[全体時間の改善](docs/e2e-performance.md)を参照してください。`artifacts/timings.json`で各段階と全体の秒数を確認できます。
- CIは共通workflow内で既定2分割し、各シャードを4 workersで実行します。ローカルは既定1分割・4 workersです。[シャーディングと設定の管理](docs/e2e-sharding.md)に、E2E側だけで運用できる理由と検証方法を記載しています。
- [シャーディングのActions測定結果](docs/e2e-sharding-poc.md)に、1・2分割各3回の全体時間、テスト時間、ジョブ実行時間の合計と証拠を記載しています。
- 初回は依存関係・Chromium・npmパッケージも準備します。LinuxでChromiumのOS依存ライブラリがない場合は `python -m playwright install --with-deps chromium` も実行してください。
- `--ui-dir` / `--api-dir` で隣接以外の配置を指定できます。
- `--workers 4` で並列数を指定します。既定はparallel・4 workersです。
- 実行専用のPostgreSQLコンテナとAPI/UIを起動し、起動確認後にテストします。
- PostgreSQLのバージョンは `runtime.json` に固定しています。
- 結果は `artifacts/` に出力します。終了時は専用コンテナとプロセスを削除します。
- 各fixtureはケース単位です。UUID付きプロジェクトを用意し、他テストと共有せず、teardownで専用プロジェクトのみ削除します。
- teardownは専用DBへ直接接続して行い、API障害時にも後片付けできます。UI/API操作そのものの検証内容は維持しています。
- ブラウザー/Playwright本体はpytestプラグインで共有しますが、コンテキストとページはケースごとに新しくなります。

## 既存50ケース

| ケース | 検証 |
| --- | --- |
| `test_project_list` | APIのプロジェクトをUIに表示 |
| `test_create_project` | UIで作成し、DB保存を確認 |
| `test_project_name_required` | 空白の必須項目を拒否 |
| `test_navigate_to_project` | 詳細画面への遷移・一覧へ戻る |
| `test_create_task` | 説明・期限を含めて作成しDB保存を確認 |
| `test_edit_task` | タイトル・説明の更新とDB確認 |
| `test_change_status` | ステータス更新とDB確認 |
| `test_change_priority` | 優先度更新とDB確認 |
| `test_delete_task` | 削除とDB確認 |
| `test_search_tasks` | 検索・該当なし・解除 |
| `test_filter_status` | ステータス絞り込み |
| `test_filter_priority` | 優先度絞り込み |
| `test_sort_tasks` | タイトル順・作成順・優先度順 |
| `test_persist_after_reload` | 再読み込み後の保存内容確認 |
| `test_cancel_delete` | 削除キャンセルとDB保持 |
| `test_task_name_required` | タスク名の空白入力を拒否しDB件数を保持 |
| `test_cancel_create_task` | タスク作成をキャンセルし未保存を確認 |
| `test_cancel_edit_task` | タスク編集をキャンセルしDB保持を確認 |
| `test_close_editor_button` | 閉じるボタンで編集を破棄 |
| `test_escape_dialog_restores_focus` | Escapeで閉じて呼び出し元へフォーカス復帰 |
| `test_dialog_traps_keyboard_focus` | Tab・Shift+Tabのフォーカスをダイアログ内に保持 |
| `test_editor_resets_draft` | 再度開いた新規フォームの下書き・初期値を確認 |
| `test_clear_due_date` | 期限の設定・解除とDB保存 |
| `test_combine_task_filters` | 検索・ステータス・優先度を組み合わせて絞り込み |
| `test_reset_task_filters` | 絞り込みと並び順を一括リセット |
| `test_search_case_insensitive` | 大文字・小文字を区別しない検索 |
| `test_navigate_task_detail` | タスク一覧から詳細画面へ遷移し内容表示 |
| `test_task_detail_reload` | タスク詳細URLの直接表示・再読み込み |
| `test_task_detail_back` | タスク詳細から一覧へ戻る |
| `test_missing_task` | 存在しないタスクのエラー・一覧への復帰 |
| `test_missing_project` | 存在しないプロジェクトのエラー・一覧への復帰 |
| `test_navigate_project_settings` | プロジェクト設定への遷移・既存値の表示 |
| `test_rename_project` | プロジェクト名を更新し詳細・一覧・DBに反映 |
| `test_update_project_description` | プロジェクト説明の保存・再読み込み・DB確認 |
| `test_settings_name_required` | 設定画面の必須項目エラー・DB保持 |
| `test_cancel_project_delete` | プロジェクト削除のキャンセル・フォーカス復帰 |
| `test_delete_project_cascades` | プロジェクト削除でタスク・コメントもDBから削除 |
| `test_settings_back_discards_changes` | 設定から戻り未保存の変更を破棄 |
| `test_add_comment_persists` | コメント追加・入力欄クリア・DB保存・再読み込み |
| `test_comment_required` | 空白コメントを拒否しDBに未保存 |
| `test_delete_comment` | コメント削除の確認ダイアログとDB確認 |
| `test_cancel_comment_delete` | コメント削除をキャンセルしDB保持 |
| `test_comment_renders_plain_text` | コメントのHTMLを文字として表示しDB内容も確認 |
| `test_task_detail_project_isolation` | 別プロジェクト経由のタスク・コメント取得/追加/削除を拒否 |
| `test_scroll_last_task_edit` | 画面外の末尾タスクへ縦スクロールし編集・DB保存 |
| `test_scroll_last_task_delete` | 画面外の末尾タスクへ縦スクロールし削除・DB確認 |
| `test_scroll_to_page_top` | 長い一覧の末尾からページ先頭へ戻る |
| `test_horizontal_scroll_mobile` | モバイル幅で表を横スクロールして編集・DB保存 |
| `test_dialog_scroll_small_viewport` | 小さい画面のダイアログをスクロールして保存・背景位置保持 |
| `test_comment_history_scroll` | コメント履歴を内側でスクロールしダイアログ終了後の位置・フォーカス保持 |

長い一覧は各ケース専用の36タスク、コメント履歴は18コメントをfixtureで作成します。スクロール検証は固定時間のsleepを使わず、表示領域・スクロール位置・DB保存結果を確認します。終了後は `isolation.json` でプロジェクト・タスク・コメントがすべて0件か確認します。

## 共通ワークフロー

- 必須inputs: `ui_ref`、`api_ref`、`e2e_ref`。
- 任意inputs: `mode`（既定 `parallel`）、`workers`（既定4）、`test`（個別ノードID）。
- `shards` は共通workflowの任意input（既定2、1〜16）。E2E側の手動実行では1・2・4分割を選べます。UI/API側の呼び出しは変更せず、共通の既定値を使います。直列・個別テストは1分割で実行します。
- 全シャードの対象ケースID、全phase、JUnit、ソースSHAと非変更、DB残件数、cleanupを最後の `e2e` ジョブで照合します。UI/APIの必須チェック名 `e2e / e2e` を維持し、準備失敗や一部シャードの欠落・失敗は全体成功になりません。
- 任意secret: `REPOS_READ_TOKEN`（別の非公開リポジトリを読む場合）。
- checkoutは取得元リポジトリを3つとも明示します。
- UI/API側では `main` 向けPRの作成・更新時に実行し、起動元はPRの変更をマージ先へ仮に取り込んだコミット、相手側は取得時点の最新 `main` を使用します。
- 呼び出し元の共通ワークフローは `uses: mergelog/connection-e2e-test/.github/workflows/e2e.yml@main`、E2Eコードは `e2e_ref: main` で最新 `main` に追従します。
- 実際に取得した3リポジトリのSHAは実行サマリーと `artifacts/versions.json` に記録します。
- 結果は呼び出し元リポジトリのActions画面に表示されます。
- UI/API/E2Eのmain pushでも、取り込み後の組み合わせを検証します。その他のブランチのフルE2EはPR・手動実行で行います。
- CIではChromiumのOS依存ライブラリも導入し、ローカルと同じスクリプトを呼び出します。

## マージ条件と自動マージ

UI・APIリポジトリの `main` では、GitHub Actionsの `e2e / e2e` を必須チェックにし、マージ先の最新状態での成功を管理者にも要求しています。同じリポジトリ内の非Draft PRは、自動マージのworkflowで設定され、必須E2Eの成功後にマージコミットで取り込まれます。Draftはレビュー準備完了後に設定し、forkからのPRはメンテナーが対応します。

このE2EリポジトリのPRには、自動マージ設定を適用していません。PRと手動実行では `Verify shared E2E` が、この変更のE2Eと最新mainのUI/APIを4並列で検証します。共通workflowはUI・API側からも呼び出されます。

## 日常の調査・基盤の検証

```bash
# 失敗ケースだけを再実行。履歴なしならDB/build前に失敗として終了
python scripts/run.py --skip-install --last-failed --fail-fast
# 個別指定は先に収集し、存在しないケースならDB/buildを開始しない
python scripts/run.py --skip-install --mode individual --test 'tests/test_e2e.py::test_create_task[chromium]'
# 結果を別の場所へ保存し、待機上限を明示
python scripts/run.py --skip-install --artifacts-dir artifacts/investigation \
  --command-timeout 600 --startup-timeout 60 --test-timeout 300
# ブラウザー・DB・Python外部パッケージを使わない基盤回帰テスト
python -m unittest discover -s scripts/tests -v
```

同じE2E/UI作業ツリーの同時実行は、dist・pytest cache・成果物を共有するため即時拒否します。並行調査にはE2E/UIそれぞれ別のworktreeを使います。APIツリーは起動時に書き換えません。`--artifacts-dir`だけを変えても共有ビルドの競合は解消しません。

`--command-timeout`はinstall/buildそれぞれ、`--startup-timeout`はDBとHTTP起動確認それぞれ、`--test-timeout`はpytest全体の期限です。cleanupには別の短い期限があります。`--fail-fast`では既に実行中のworkerのケースは完了し得ます。直列・個別モードは環境の`PYTEST_ADDOPTS`に並列指定があっても直列にします。

`versions.json`には開始/終了時のSHA・未コミット/未追跡状態と内容のhash、実DB image ID/digestを記録します。ソースが実行中に変わった結果は失敗扱いです。hashは変更を識別するためのもので、未コミット内容の復元用バックアップではありません。install/buildの出力は`install.log` / `ui_build.log`、個別収集は`collection.log`で確認できます。準備前の入力・環境エラーはstderrへ出し、既存成果物を変更しません。

UI/APIの手動workflowの`e2e_ref`はrunnerコードを指定し、共通workflow自体は`@main`です。共通workflowの変更は、このE2Eリポジトリで変更ブランチの **Verify shared E2E** を手動実行し、`ui_ref` / `api_ref`へ対象SHAを指定して確認します。実行後はartifactの3つのSHAを照合します。

ベンチマークは3リポジトリが未追跡ファイルも含めてcleanな状態で実行します。出力先は対象リポジトリ外へ置きます。新runnerでは試行ごとに専用成果物を出力し、旧runnerの固定SHA計測では従来の成果物をコピーします。収集件数・成功・分離・SHA・開始/終了状態・計測値を検査し、不正な試行は理由とともに記録して停止します。warmup・導入時間は比較に含めません。

常駐サービス、追加の実行管理サーバー、workerの自動増加、ビルド成果物の無検証再利用は導入していません。既存測定ではCIとローカルで適切な並列数が異なるため、既定4を維持します。[10ループの指摘・判断・検証記録](docs/e2e-adversarial-review.md)を参照してください。

## 異なる処理時間・外部連携を含む追加100ケース

既存50ケース、`tests/test_operations.py` の100ケース、`tests/test_workbench.py` の24ケースを合わせて174ケースです。外部HTTP成功/エラー/不正データ/再試行、3秒の処理、5秒の応答期限、画面離脱中の処理と再送、二画面からの同時取込、CSVファイル入出力と原子性、一括変更、共有メモの更新競合、HTTP送信なしの即時入力検査を含みます。

`scripts/mock_external.py` をrunnerの所有プロセスとして起動し、Angular→API→実際のHTTP→mock→DBを検証します。sourceはケースごとのUUID付きで、再試行回数はproject/sourceごとに分離します。mockログは `external.log`、URLは `timings.json` のresourcesに残ります。実在する外部サービス・インターネット接続は使用しません。成功/失敗の固定sleepでUIを待つテストはなく、意図した遅延はmock側だけにあります。


### 遅延・即時ケースの調査と停止期限

```bash
# 全174件が既定。部分実行は受け入れ判定の代わりにしません
.venv/bin/python scripts/run.py --skip-install --workload instant
.venv/bin/python scripts/run.py --skip-install --workload slow
# ケース全体（fixtureを含む）とpytest全体を別々に制限
.venv/bin/python scripts/run.py --skip-install --case-timeout 30 --test-timeout 300
```

既定のケース期限は30秒です。pytest-timeoutのthread方式で停止するため、期限超過時はそのpytestプロセス/workerを終了します。SIGALRM方式はPlaywrightの同期処理で復帰不能になる実例があったため使用しません。並列時はxdistが未実行ケースを別workerで続行する場合があります。停止したケースのfixture teardown・JUnit・trace完了は保証せず、runnerが所有DBとプロセス群を最終回収します。回収前の残件を検査できた場合はその実数を記録し、残件を0へ偽装しません。

`pytest.log` は通常の端末出力と同じ内容を保存します。`case-events.jsonl` は開始/phase完了を逐次保存し、中断時も実行中ケースが分かります。正常終了時の `case-results.json` には各ケースのworker、setup/call/teardown、slow/instant/standard別の集計を出力します。並列のphase合計は経過時間とは異なります。スイートが強制終了して最終JSON/JUnitがない場合は、逐次ログと `timings.json` を確認してください。

終了時の残件検査は専用DBのpublicスキーマにある全テーブルを対象とし、`checked_tables` と各残件数を保存します。ベンチマークではこれらに加え、全ケースの3 phase完了、重複IDなし、診断ログの存在も検査します。

共通workflowの任意入力 `workload=all/slow/instant` と `case_timeout` にも対応します。**Verify shared E2E** の手動実行ではworkloadを選択できます。UI/APIからの通常実行とPR/mainの検証は引き続きallです。

[追加100件の内訳・敵対レビュー・修正前後のベンチマーク](docs/e2e-mixed-workloads-review.md)を参照してください。

## E2E実装の失敗観点

[抽象観点→実験機能→E2E→解決・事前注意](docs/e2e-failure-scenarios.md)に、今回の高度なタスク作業画面と失敗観点を記録しています。`tests/test_workbench.py` は実API/DBを使い、応答の配信順、時計、画面・contextを制御します。通常の全件実行に含まれます。

```bash
# 追加画面の検証に絞る（受け入れ判定は全件で行う）
PYTEST_ADDOPTS=tests/test_workbench.py .venv/bin/python scripts/run.py --skip-install --workers 4
# 別UI worktreeに故意の不具合を入れ、テストの検出力を確認
.venv/bin/python scripts/probe_failure_scenarios.py --output artifacts/failure-probes-new
```

probeは狙ったassertion失敗を期待し、build/setup/timeout失敗を検出成功に数えません。正常なアプリの受け入れ結果とは別に記録します。
