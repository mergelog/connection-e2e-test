# E2E実装自体の失敗観点と実験用機能

作成日: 2026-12-06 JST。今回の目的は、E2E実装の誤検知・見逃し・不安定さを具体的に検証すること。アプリの不具合とテストの不具合を区別する。

## 1. 抽象的な難所の列挙

1. 非同期処理: debounce、即時完了、応答順の逆転、古い成功表示、処理途中の追加入力。
2. 更新と永続化: 楽観更新、自動保存、同時更新、再送、通信失敗後の状態、UIとDBの不一致。
3. 表示とDOM: 仮想スクロール、遅延描画、ページング、DOM再利用、画面外要素。
4. 操作対象: 同名ボタン、重複タイトル、dialog/overlay、フォーカス、背面の操作可能性。
5. ブラウザー状態: localStorage/sessionStorage、複数タブ、context分離、再読込、権限・保存失敗。
6. ライフサイクル: 遷移確認、破棄後のtimer/HTTP、戻る進む、ルート引数のみの変更、強制終了。
7. 外部境界: mockの過剰な成功応答、実HTTPとの差、HTTPエラーと接続断、共有mock状態。
8. 実行・証拠: fixture、並列分離、期限、後片付け、部分実行、skip、trace/JUnit/実行SHAと成功判定。
9. 認証・権限: セッション期限、複数利用者、SSO、権限変更、401/403からの復帰。
10. リアルタイム・接続: WebSocket/SSE、offline、再接続、イベントの欠落・再生・重複。
11. 入力・ブラウザー境界: upload/download、popup、iframe、Shadow DOM、drag、IME、clipboardや権限。
12. 環境差: 日付・timezone・言語、viewport、フォント、animation、Chromium以外のブラウザー。

## 2. 段階的な具体化

| 抽象的な難所 | 実験する業務動作 | Angular実装 | E2Eで確認する根拠 |
| --- | --- | --- | --- |
| 非同期・応答順 | タスクを入力検索 | 250ms debounce、入力世代で旧応答を無視、検索中は前の一覧を維持 | 入力に対応する完了文言・対象ID。旧応答を後から返しても最新結果を維持 |
| 自動保存・永続化 | 共有メモを編集 | 400ms debounce、送信を直列化、処理中の追加入力を保存、版による409 | 保存済みの版と当該projectのDB本文・版を照合 |
| DOMにない対象 | 多件タスクから対象を編集 | 64px固定行の仮想一覧、表示窓8件、IDで追跡 | viewportをスクロールし、対象IDの行内で操作。総数とDOM件数を区別 |
| 同名操作・モーダル | 一覧の対象タスクを編集 | 複数の「編集」、画面/ダイアログ両方に「保存する」、native dialog | rowとdialogにscopeを絞り、対象IDだけがDBで更新されたことを確認 |
| 保存状態・画面間同期 | 説明表示設定を保存 | project別localStorage key、storage event、保存不可時も操作継続 | 同一contextの別tabで同期、別project/別contextは独立、reload後の値 |
| 画面破棄 | 未保存メモを残して移動 | canDeactivateで確認、破棄時にtimerとsubscriptionを解除 | dismissで留まりacceptで移動。時計を進めても遷移前の保存が発生しない |

既存API（tasks、notes）を再利用し、今回APIやDB schemaは変更しない。HTTP保留の試験も原則 `route.fetch()` で実API/DBの応答を取得し、ブラウザーへの配信順だけを制御する。エラー注入とmutationは、その試験だけの明示的な例外。

## 3. 失敗観点

P0=誤成功やデータ破壊につながる、P1=不安定な失敗や調査・分離の欠陥、P2=今回未検証の拡張観点。検証状態・証拠は末尾に記載する。

| ID / 優先度 | 発生条件 → E2E実装の誤り → 症状 | 再現・確認方法 | 正しく待つ／確認する根拠・事前注意 |
| --- | --- | --- | --- |
| F01 P0 | 前の検索結果が残る → 件数や可視性だけで完了と判定 → 今回の検索が壊れても成功 | 次の応答を保留し旧一覧が残る状態を検査 | 今回のqueryの完了文言と対象ID。aria-busyだけで内容の正しさは証明しない |
| F02 P0 | 新しい検索が先に完了 → 後着する旧応答を返す前に終了 → 逆転バグを見逃す | A/B両要求を保留しB→Aで配信、旧成功/旧エラー双方を確認 | 両応答の配信と描画処理後にもBの結果・完了状態を維持 |
| F03 P1 | debounce中に追加入力 → 実時間sleepで発火を仮定 → CI負荷で不安定 | ブラウザー時計を制御して確定入力だけのrequestを確認 | 時計制御はブラウザーのtimerのみ。サーバーの時間を進めたと解釈しない |
| F04 P0 | 保存中に本文を変更 → 最初の成功やボタン有効化だけを見る → 最終本文の保存漏れ | 最初のPUT応答を保留して追加入力し、2回の版・DB本文を確認 | 送信した本文と現在の本文は別。最後の本文とDBの一致が必要 |
| F05 P0 | 既に保存済み表示がある → 次の編集直後に同じ表示を確認 → 未送信を成功扱い | 次の保存を保留、旧版や旧成功判定が不十分なことを確認 | 入力後の未保存/保存中→対応する版・本文の保存済み |
| F06 P0 | 別画面が更新済み → 409を汎用成功mockで覆う → lost updateを見逃す | 実APIで先に版を進め、古い画面から自動保存 | 未保存本文を維持・競合表示・DBの他者本文を保護。無条件再試行しない |
| F07 P1 | PUTが失敗 → retryで通った結果だけ残す → 初回失敗や重複を隠す | 1要求だけ503、利用者が保存ボタンで明示再試行 | 失敗時DB不変、未保存表示、再試行後のDB本文と版 |
| F08 P1 | 対象が仮想一覧の外 → 全項目がDOMにある前提 → selector timeout | 80件中の末尾を探す。先頭のDOMにないことも確認 | viewport自体をscrollしIDで探す。DOM8件は総数8件ではない |
| F09 P0 | 重複タイトル・同名ボタン → first()/nth()に依存 → 別taskや背面メモを更新 | 同じタイトル2件を用意し、片方をdialogで編集 | project ID/task ID→row→dialogとscopeを限定、非対象DB行不変 |
| F10 P1 | native modalで背面がinert → force clickやDOM click → 利用者ができない操作で成功 | Escape、Tab、キャンセル、openerへのfocus復帰を確認 | 通常のclickとrole locatorを使用。DOM操作はscroll・障害注入に限定 |
| F11 P1 | storageが残る/共有される → tabとcontextを混同 → 順序・並列依存 | 同context別tab、別project、別context、reloadで比較 | tab追加はcontext内、別利用者はnew_context。project単位keyとfixture単位context |
| F12 P1 | storage API利用不可 → 常に成功する環境だけ試す → 初期化例外を見逃す | init scriptでgetItem/setItemを例外化 | 保存不能でも表示設定の画面内操作を継続 |
| F13 P0 | 未保存のまま遷移 → dialog handlerを後で登録 → native confirm待ちで停止 | 操作前にdismiss/accept handlerを登録 | dismiss時のURLと入力、accept時の遷移完了と後続PUT不在 |
| F14 P1 | 遷移後にdebounce発火 → UI消失だけを確認 → 破棄後保存やfixture cleanup競合 | timerを保留して移動、時計を進め要求台帳・DB確認 | timer解除とsubscription解除。送信済み更新はabortしてもサーバーcommitを取り消せない |
| F15 P0 | mockを成功固定 → アプリの世代/版チェックを壊しても通る → テストが無効 | 世代チェック・保存の追従・storage同期等を一時的に破壊して検出 | mutationの失敗理由が狙ったassertionか確認。非zeroだけでは証拠不足 |
| F16 P1 | cleanup漏れ・部分実行 → 緑のJUnitだけを見る → 不完全な受入判定 | 全件serial/parallel、基盤テスト、成果物照合 | SHA、非変更、件数/skip/phase、全テーブル残件0、cleanupを併せて確認 |

## 4. 未検証の拡張候補

次は仮説であり、この追加機能による確認済み範囲に含めない。

- WebSocket/SSE、再接続、切断中イベントの再生・重複・順序（F02のHTTP検証で代用しない）。
- iframe、Shadow DOM、ドラッグ&ドロップ、IME変換途中、モバイル・他ブラウザー。
- 認証期限、権限変更、Service Worker/cache、offline復帰、サーバーの楽観応答。
- 同一componentのroute paramだけの変更、ブラウザー戻る進む、reload/タブ終了での未保存保護。canDeactivateはSPA内遷移が対象。
- 多数の項目を実際にはサーバーでpagingする一覧。今回の仮想化はAPIから全件取得した後のDOMのみ。
- SIGKILL/ホスト停止でfinallyが走らない場合。過去のrunner資料の制約を引き継ぐ。
- 別contextを故意に失敗させた場合のtrace回収。今回のcontext分離テストは `browser.new_context()` を使用し、追加contextの失敗traceは未検証。pytest-playwrightの `new_context` fixtureを使い、recorderを経由して回収できるかを確認すべき観点として残す。

## 5. テスト設計の根拠

[Playwrightのauto-wait](https://playwright.dev/python/docs/actionability)はクリック可能性の確認であり、当該業務処理の完了を意味しない。[assertion](https://playwright.dev/python/docs/test-assertions)の再評価も、条件自体が古い値で成立すれば誤成功する。[Clock](https://playwright.dev/python/docs/clock)でdebounceを制御し、[route.fetch/fulfill](https://playwright.dev/python/docs/api/class-route)で実応答の配信順を固定する。Angular側では[破棄時の購読解除](https://angular.dev/api/core/rxjs-interop/takeUntilDestroyed)を使用する。

## 6. 検証記録

追加E2Eは24件、既存150件と合わせて174件。ローカルの基盤テストは21件成功。Actionsの依存導入前の基盤検査は20件成功・1件skip（pytest-timeout未導入による既定動作）。**全件E2Eのskipは0件**。

初回の受け入れ検証は、ローカル4並列174件・30.098秒、直列174件・101.119秒、[GitHub Actions 47549469565](https://github.com/mergelog/connection-e2e-test/actions/runs/47549469565)で174件・63.675秒。いずれもrunner全体であり、CIジョブ全体や速度改善率ではない。3実行でケースID集合・setup/call/teardown成功・全5テーブル残件0・ソースclean/非変更・cleanup成功を照合した。

初回の検証SHAはUI `f26ee3849453cbd8282dca15d577996c99d9047c`、API `8fb4430c879eb35f35534641168ad818feeecc6b`、E2E `5ccfe1f47f8c1880b783c70d3037cd7446b44a95`。さらに応答配信helperを、ヘッダー受信に加えてbodyの完了を待つよう強化した。配信後はブラウザーの描画frameを経由し、業務内容をassertする。ネットワーク応答の到着だけをAngularの描画完了とは扱わない。最終版の受け入れ結果は下に追記する。

### 観点と実際の検証状態

| 観点 | 状態・主なテスト |
| --- | --- |
| F01 | 確認済み。`test_search_old_visible_result_is_not_completion` で応答保留中にも弱い可視性・件数assertionが成立 |
| F02 | 確認済み。`test_search_reversed_responses` の旧成功/旧503。世代チェックを外すmutationも検出 |
| F03 | 確認済み。`test_search_debounce_uses_final_input` と `test_autosave_coalesces_input`。実時間sleepなし |
| F04–F05 | 確認済み。`test_autosave_edits_during_inflight_save`、`test_autosave_previous_success_does_not_prove_current_save`。追加入力消失mutationも検出 |
| F06 | 確認済み。`test_autosave_conflict_preserves_both_authors` は実APIの409とDB本文を確認 |
| F07 | 確認済み。`test_autosave_failure_requires_explicit_retry` の503/接続断。検索失敗・初期メモ読込失敗の復旧も確認 |
| F08 | 確認済み。`test_virtual_list_off_dom_target` は80件中の末尾を編集。初期DOM8件・末尾DOM不在を先に確認 |
| F09 | 確認済み。`test_duplicate_titles_and_save_buttons_are_scoped`。誤task ID mutationも検出 |
| F10 | 確認済み。`test_dialog_keyboard_cancel_restores_focus`、`test_dialog_validation_and_server_failure` |
| F11–F12 | 確認済み。`test_storage_reload_and_same_context_tab_sync`、`test_storage_isolated_by_project_and_context`、`test_storage_unavailable_keeps_view_usable`。同期削除mutationも検出 |
| F13–F14 | 確認済み。`test_unsaved_navigation_and_timer_cleanup` のstay/discard。確認削除mutationも検出。未送信timerが対象で、送信済みHTTPのrollbackは対象外 |
| F15 | 下記5mutationで検出力を確認。網羅性の証明ではない |
| F16 | 全件ローカル直列/4並列・Actions、件数/phase/SHA/回収を照合。基盤の全故障注入を今回再実施した意味ではない |

「確認済み」は表に記載した条件での再現・検証を意味する。自然発生したE2E不具合、弱いassertionが成立する実験、アプリへの人工的な故障注入を混同しない。今回、正常実装の174件に自然発生の失敗はなかった。過去に実際に発生したボタン有効化の待機不備はworkspaceの引き継ぎを参照。

### 故障注入で確認した検出力

`scripts/probe_failure_scenarios.py` は独自の一時UI worktreeに変更し、元のUIを変更しない。5件ともsetup/teardown成功、callで狙ったassertionが失敗した。build/setup/timeout失敗を検出成功に数えていない。

| mutation | 実際に失敗した根拠 | 優先して防ぐ問題 |
| --- | --- | --- |
| 世代チェック削除 | 最新Bを期待したのに旧Aの検索完了表示 | 旧応答を返す前にテストを終えない |
| 保存中の追加入力を旧本文へ戻す | 第二保存の「保存中」を期待したのに「保存済み」 | 最後の入力とDBの照合 |
| 編集時に先頭task IDを送る | 指定IDのDB本文が「同名タスク」のまま | titleや配列位置をidentityに使わない |
| storage同期削除 | 別tabのcheckboxがcheckedのまま | 同context tabと別contextの区別 |
| 遷移確認削除 | native confirmが0件のまま遷移 | 操作前にhandlerを登録し、確認の発生も検査 |

5実行とも全5テーブル残件0・回収成功。正常全件2実行と合わせたローカル7実行では、所有コンテナの消失・UI/API/mockポート閉鎖・サーバーPID消失も確認した。probeは初回E2E SHAに対する実験であり、正常な受け入れ実行の成功件数には含めない。

### 証拠と再現

コミットに含む要約は [evidence/e2e-failure-scenarios.json](evidence/e2e-failure-scenarios.json)。全artifactはworkspaceの `benchmarks/failure-scenarios/` とE2E repoの `artifacts/failure-*` に保存する。Actions ZIPはAPIのsha256 digestと照合済み。Actions artifactは14日保存なので、将来の追跡にはコミットした要約と必要なZIPの別途保存を使う。

```bash
# E2E repoから。出力先は未使用のものに変える
.venv/bin/python -m unittest discover -s scripts/tests -v
.venv/bin/python scripts/run.py --skip-install --mode serial --artifacts-dir artifacts/failure-serial-new
.venv/bin/python scripts/run.py --skip-install --workers 4 --artifacts-dir artifacts/failure-parallel-new
.venv/bin/python scripts/probe_failure_scenarios.py --output artifacts/failure-mutations-new
```

Actionsは `Verify shared E2E` を変更ブランチから実行し、UI/APIのSHAを明示、workloadはall。変更ブランチの共通workflowとE2Eコードが同じSHAであることも確認する。初回の機能実装・検証ではUI/API呼び出し元workflowの再検証・PR・main反映は対象外だった。機能の反映順は前回と同じAPI→UI→E2Eで、事前に3つの変更refによる統合検証を行う。

初期組立で対象テストファイル未作成の選択実行が0件・exit5になった記録は `artifacts/failure-scenarios-dev/` に保持し、成功に含めない。部分検証・dirty sourceでの開発実行も、上記のcleanな全件受け入れ結果とは分けている。


### 最終版の受け入れ結果

レスポンスbody完了待機を含む最終版でも、以下がすべて成功した。

| 環境 | モード | 成功 / 失敗 / error / skip | runner全体秒 |
| --- | --- | --- | ---: |
| local | 4並列 | 174 / 0 / 0 / 0 | 30.348 |
| local | 直列 | 174 / 0 / 0 / 0 | 100.317 |
| [Actions 47550048442](https://github.com/mergelog/connection-e2e-test/actions/runs/47550048442) | 4並列 | 174 / 0 / 0 / 0 | 64.619 |

最終版の検証SHAはUI `2582701f2dc0c1c857786b0027654cea2f648a5b`、API `4fb551eecd830e6e7bef7482ad726192beb1259f`、E2E `16900cb9b3006e03edfd9b788508584edcb32ec9`。その後のE2E変更は結果資料のみ。UI/APIは初回検証後にREADMEの件数だけを更新した。

3実行の174件のID集合・全phase成功・全5テーブル残件0・ソースclean/非変更・cleanup成功を再照合し、初回検証ともケース集合が一致する。Actions ZIP digestは `sha256:69db71811c09bb99af40bf926236ab9c9553f8fb03f9b37245fa585fc388de67` と一致。最終ローカル2実行でもコンテナ・ポート・PIDの回収を確認した。受け入れは固定sleepや成功するまでの自動再試行を追加せず完了した。

最終成果物は `artifacts/failure-final-parallel/`、`artifacts/failure-final-serial/`、workspaceの `benchmarks/failure-scenarios/final/`。共通ブランチ `feature/e2e-failure-scenarios` を3リポジトリでpush済み。この機能実装・検証時点ではPR作成・main反映は行っていない。


## 7. 後続依頼によるmainへの反映

2026-12-06 JST、ユーザーから3リポジトリすべてをmainへマージする依頼を受けた。反映するPRは [API #5](https://github.com/mergelog/connection-e2e-python/pull/5) → [UI #7](https://github.com/mergelog/connection-e2e-angular/pull/7) → [E2E #5](https://github.com/mergelog/connection-e2e-test/pull/5) の順。API/UIの反映中に実行する現行E2Eの50件は互換性確認であり、全件174件の受け入れ結果と区別する。

反映後は3つのmainのSHAを明示して共通workflow・UI呼び出し元・API呼び出し元から174件を検証する。マージ済みPR・main SHA・Actions・artifact照合の最終記録はworkspaceの `benchmarks/main-merge-20261206/` とworkspace共通 `AGENTS.md` に保存する。本資料の前節とコミット済みJSONはブランチ時点の検証記録として保持する。
