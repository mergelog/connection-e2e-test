# Mixed-workload E2E運用レビュー（2026-12-06 JST）

## 目的と追加内容

機能の充実そのものではなく、異なる実行時間・障害・状態の競合がE2E運用でどう扱われるかを検証するための機能追加。既存50件を保持し、100件を追加した。Angularのプロジェクト詳細→「プロジェクトの運用」に集約した。

| パターン | 件数 | 主な確認 |
| --- | ---: | --- |
| 外部連携の成功 | 12 | 空・多件数・多言語・HTML文字列・フィールド対応 |
| 外部連携の失敗 | 10 | 401/403/404/429/500/503、不正JSON・形状・重複・過大応答、部分保存なし |
| 手動再試行 | 3 | 429/500/503からの回復、エラー表示解消 |
| 長時間処理 | 4 | 3秒成功、5秒期限、画面離脱・再送、送信ボタン無効化 |
| 再取込 | 3 | 同じsourceの重複作成防止 |
| 外部連携の分離 | 2 | project/source単位の再試行回数と保存 |
| CSV往復 | 10 | アップロード→DB→ダウンロード、引用符・改行・BOM・最大長・日付 |
| CSV不正・原子性 | 10 | 中間行の不正でも全件取り消し、101件拒否 |
| 一括更新 | 9 | 3種類の状態×1/2/3件、非選択行の保持 |
| 一括更新の拒否 | 5 | 他project・欠損ID・空・重複・不正状態を同一origin APIで確認 |
| メモの保存 | 8 | 空・最大長・HTML文字列・改行・多言語・空白 |
| 更新競合 | 3 | 二画面、下書き保持、再取得して回復 |
| 即時処理 | 8 | ローカル入力検査、不要なPOSTなし |
| 遷移 | 3 | 詳細から・直接再読込・戻る |
| 同時外部取込 | 2 | 二画面から同一sourceを送っても保存は1回 |
| メモのライフサイクル | 3 | クリア・他project分離・下書き破棄 |
| CSV上限 | 1 | 100件の保存と一覧表示 |
| CSVの構文不正 | 3 | 欠落列・壊れた引用符・長すぎる説明 |
| CSVの分離 | 1 | 他projectのデータを出力しない |
| **追加合計** | **100** | **全体150件** |

mockは独立した所有HTTPプロセスで、バックエンドの外側に配置する。AngularやAPIをmockせず、実HTTP・DBトランザクションを検証する。sourceは毎回UUIDで分離する。失敗時の即時自動再試行で障害を隠す実装にはしない。

## 機能実装中に見つけた不具合

- 同一トランザクションの多件挿入ではcreated_atが同じになり、UUID順が表示順となる。先頭が取込元の0番であるというテストの誤った仮定を除いた。
- Angularのメモ本文を通常プロパティにすると、同じversionの再取得では画面が更新されない。本文をsignalに変更し、再取得・下書き破棄ケースで確認した。

## 敵対レビューの観点

1. 全体設計: 新サービス常駐・専用ジョブ管理基盤は必要か。mockの生存期間、DBの分離、通常と長時間ケースの調査動線は十分か。
2. 実装: 期限はHTTP全体に適用されるか。失敗・中断の途中結果が残るか。追加テーブルが残件検査対象になるか。ダウンロードが本番と同じ経路を通るか。
3. 副作用: 計測と追加検査のコスト、並列数増加時の負荷、timeout割り込みによるteardownへの影響、実行順変更による依存の隠蔽を確認する。

## 再現済みの指摘

- socketの無通信timeoutをHTTP全体の期限として扱っていた。slow-drip実HTTPで0.6秒の指定に対して1.803秒を要した。
- serve_uiのAPIプロキシがContent-Dispositionを転送しなかった。download属性だけのテストでは見逃す。
- runnerの残件検査は元の3テーブル固定で、追加2テーブルについて明示した証拠がなかった（現在のFK設計では親0なら連鎖削除されるが、今後の独立テーブルを見落とす）。
- pytestの標準出力は通常実行の成果物に残らず、スイート途中の中断では実行中ケース・途中経過が追えない。
- スイート全体の300秒期限だけで、1件の停止がその時間を占有できる。長時間ケースと無限待機を区別できない。
- slow/instantのマーカーがあってもrunnerから選択できず、全件の再実行や個別ID列挙が必要。
- 遅いケースが末尾に配分されると他workerが待つ。標準xdist workstealを保ち、slowケースの先行実行が有益か実測する。

## 比較条件

追加100件の機能版を3リポジトリでcommitして固定。worker=1/4/8、各3測定＋8workersでwarmup1回、同一ホストで直列実施、依存導入時間を除外。各試行はUIビルド・新規DB/API/UI/mock・150件・回収を含む。順番は反転・ローテーションし、未コミット変更なし、SHA/非変更/成果物/件数を検査する。

最初の修正後計測で待機不備を検出したため修正し、新しい出力先で最終9測定を完了した。

## 採用した運用改善

- 外部HTTPを `httpx.AsyncClient.stream` と `asyncio.timeout(5)` に変更し、少しずつ届くbodyも含めて全体を制限した。0.6秒設定の再現では修正後0.602秒で期限となった。[HTTPXのstream](https://www.python-httpx.org/async/#streaming-responses)と[Pythonのtimeout](https://docs.python.org/3.11/library/asyncio-task.html#asyncio.timeout)を参照。
- pytest-timeout 2.4.0を追加し、各ケースはfixture込み30秒のthread方式、pytest全体は従来どおり300秒。SIGALRM方式では実ブラウザー待機中の割り込みから復帰できず約40秒待機し、runnerのSIGTERM回収が必要だったため却下した。thread方式はfixture teardownやJUnitの完成を保証しないが、停止とrunnerの所有リソース回収を確認できた。[方式と副作用の公式説明](https://pypi.org/project/pytest-timeout/2.4.0/)も参照。
- 通常の端末出力を維持して `pytest.log` に保存し、controller側でケース開始・各phase結果を `case-events.jsonl` へ逐次保存。正常終了時にはworkerとsetup/call/teardown別のJSONを生成する。中断時に最終JSONやJUnitを捏造しない。
- publicスキーマの全テーブルを列挙して残件検査する。追加テーブルの残件・欠落した検査結果・重複したケースID・欠けたphase・欠けた診断ログをベンチマークの有効試行から除く。旧runnerの証拠形式は従来の必須3テーブルで引き続き検査する。
- `--workload slow/instant` と共通workflowの同入力を追加。全件が既定で、部分選択を受け入れ判定の代用にしない。Verify shared E2Eの手動実行でも選択可能。
- CSVのContent-Dispositionをプロキシで保持し、実HTTPの基盤回帰テストを追加。ファイル読込中の送信を禁止し、選択解除・別ファイル選択のあとで古いread結果を反映しない。100KB超は読み込み前に拒否する。
- router間の循環importを解消し、共通入力型とDBヘルパーのみdomain.pyへ移した。通常機能の挙動は既存50件で確認する。

## 採用しなかった変更

- 単純なslow-first並べ替え。現在のworkstealは最初に連続したケースのまとまりをworkerへ配るため、遅いケースを1台に集中させる副作用がある。独自schedulerや過去の時間DBを導入するほどの必要性は今回の実測から認めない。
- 常駐mock/API/DB、追加の実行管理サービス、ビルド省略、成功するまでの自動テスト再試行は追加しない。再現性と所有リソース回収を維持する。
- ローカル8workersの最速結果だけでCI共通既定を増やさない。8CPU affinityの今回のホストとCIの実行環境は同一ではない。

## 障害注入と調査操作（修正後）

| 操作 | 終了 | 全体wall秒 | 証拠・回収 |
| --- | ---: | ---: | --- |
| 5秒待機するケースに2秒のケース期限 | 1 | 9.060 | pytest tests段階約2.2秒で停止。stack/逐次event保持。fixture中断でproject1件を実数記録し、そのDBを削除 |
| 2workersの実workerに2秒のケース期限 | 1 | 9.514 | worker停止をJUnitのerror1件として記録、途中event保持、所有DB回収 |
| pytest全体の期限0.5秒 | 1 | 4.043 | 途中ログ保持、専用コンテナ削除、全ポート閉鎖 |
| 実ケースsetup後にrunnerへSIGTERM | 130 | 9.115 | 専用コンテナ削除、全ポート閉鎖 |
| 所有mockのPIDだけをSIGKILL | 1 | 9.516 | 1件の失敗をJUnit・スクリーンショット・traceへ記録、5テーブル残件0、回収成功 |
| --last-failed --fail-fast | 0 | 10.866 | 上記の失敗1件だけ再実行、成功、5テーブル残件0 |
| --workload instant | 0 | 5.443 | 8件成功、全POSTなしを確認するケース群、5テーブル残件0 |
| --workload slow | 0 | 12.623 | 5件成功、5テーブル残件0 |
| slowケースIDとinstant選択の組み合わせ | 1 | 0.735 | 対象0件をDB/build前に検出し終了 |

9実行とも開始/終了のソース状態一致、cleanupエラーなし、コンテナ削除、API/UI/mockの全ポート閉鎖を照合した。wall秒はPython起動や結果照合も含むprobe側の時間で、ベンチマークのrunner全体とは区別する。回収には実行中のAPIを停止する時間も含まれるため、ケース期限2秒と全体9秒は矛盾しない。

CSVの非同期競合は、実際のFile.textを保留して、選択解除・新旧ファイルの読込完了順逆転・100KB超の3probeを実施し、3件成功、5テーブル残件0を確認した。これらはベンチマークの150ケースと別枠である。

最初の修正後計測（mixed-workloads-after）はwarmup成功後、1workerで二画面取込の待機不備が発生し、無効試行として停止した。クリック直後に古い「有効なボタン」を拾う場合があったため、最終結果の文言を待つように修正した。全150件のID・入力・操作は維持し、この待機assertionのみを変更して新しい出力先で再計測する。修正した二画面の同時取込は、別枠のstress probeで30回連続成功した。前後の比較は運用改善全体の差であり、個々の変更の速度改善率には使わない。失敗試行は削除しない。

## ローカル証拠と再実行

workspaceの `benchmarks/mixed-workloads-before/` と `mixed-workloads-after-fixed/` にenvironment、各runのcommand/result、全artifact、summaryを保存する。`mixed-workloads-probes/` には期限とヘッダーの前後JSON、障害注入のoperational-results.json、再実行スクリプト、CSV競合のprobeと結果を保存した。repo内の `artifacts/mixed-case-timeout/` は却下したSIGALRM案の失敗記録である。workspace側のbenchmarksはGit pushに含まれない。

```bash
# workspaceから実行。3リポジトリの内容を計測中に変更しない
connection-e2e-test/.venv/bin/python benchmarks/mixed-workloads-probes/operational_probes.py
connection-e2e-test/.venv/bin/python benchmarks/mixed-workloads-probes/browser_probes.py
# E2Eリポジトリから、新しい未作成の出力先へ
.venv/bin/python scripts/benchmark.py --output ../benchmarks/mixed-workloads-new --workers 1 4 8 --repeats 3
```

ブラウザーprobeスクリプトは専用の一時テストファイルを排他的に作成し、runner終了後に削除する。対象外の既存ファイルを上書きしない。基盤回帰はE2E依存導入済みのPythonで21件成功。依存未導入の標準Pythonではpytest-timeoutを使う1件をskipし、残りを検証する。

GitHub Actionsでの今回の150件・CI速度は未計測。既存の50件のActions成功結果を今回の根拠として流用しない。今回の追加機能については、下記の互換性と反映順を使い、3つのrefを明示した統合検証を行う必要がある。


## 最終ベンチマークと判断

| Workers | 変更前 中央値秒 | 変更後 中央値秒 | 差分秒 | 変更前 min–max秒 | 変更後 min–max秒 |
| ---: | ---: | ---: | ---: | --- | --- |
| 1 | 83.150 | 82.942 | -0.208 | 82.478–83.701 | 82.874–83.098 |
| 4 | 27.431 | 27.364 | -0.067 | 27.321–27.594 | 27.145–27.663 |
| 8 | 19.750 | 20.101 | +0.351 | 19.674–19.759 | 19.995–20.403 |

各値はwarmupを除く3測定。runner全体であり、依存導入やCIジョブ全体の時間ではない。前後各9測定＋各warmup1回、計20実行を照合し、毎回150件成功、失敗/エラー/skip 0、ソースclean・実行中非変更、cleanup成功を確認した。前は既定3テーブルの残件0、後はpublicの全5テーブルの残件0。JUnitのcase ID集合が20実行で同一であることも確認した。初回の修正後無効試行は別ディレクトリに保持し、集計から除外した。

1/4 workersの小差は測定範囲が重なるため速度改善の根拠にしない。8 workersは中央値+0.351秒（約1.78%）となった。記録・期限・HTTP全体の制限を追加した運用変更全体の結果であり、各機構への寄与を分離した実験ではない。全件速度を目的とする最適化とは評価しない。

今回の8CPUホストでは全件調査時に8workersを明示する価値はある。一方、瞬時に終わる操作のケースにもブラウザー・fixtureの準備費用があり、並列増加で各ケースの準備時間は増える。CIは今回未計測であるため共通既定4を維持する。調査時はinstant8件/slow5件/失敗1件に対象を絞り、PR・受け入れではall150件を使用する。

構成としては、run専用DB/API/UI/mock、ケース専用データ、ケースごとのブラウザーcontext、xdist workstealを維持してよい。新しい常駐サービスや独自schedulerを増やさず、期限による停止・途中証拠・全テーブル回収検査を追加する方が今回の運用価値に合う。強制停止でfixture/JUnitが完成しない制約は逐次ログとrun全体の回収で補い、無効な実行を成功と扱わない。

比較JSON/Markdownと照合スクリプトはworkspaceの `benchmarks/mixed-workloads-comparison.{json,md,py}` に保存した。測定したコードSHAは次のとおり。最終結果を記載する後続コミットは文書だけの変更である。

| 対象 | 変更前 SHA | 変更後 SHA |
| --- | --- | --- |
| ui | `5e4d3824ab99de9e4b1cc3acfcc37e36731a93bb` | `d3c189bd7280d0dbbf5ddbc3f74e5545b1b32408` |
| api | `0b8519bd96959a4ce021b13ea1981c3b1cd58a15` | `8fb4430c879eb35f35534641168ad818feeecc6b` |
| e2e | `d4f968baf9a8653e608056b497312a58559e1a2e` | `04644a8f67cf2cdb81f708464b01b1b273c9eac2` |


## 3リポジトリへの反映順

今回の100ケースは新しいUI/API双方を要求するため、旧引き継ぎの基盤変更に対する「E2E先行」を機械的に適用しない。E2Eを先にmainへ入れると、相手が旧mainであるUI/APIの必須チェックが失敗し、取り込みを進めにくくなる。

機能追加を含むAPIと旧UI、および機能追加を含むUIと旧APIを、それぞれ別worktreeで既存50ケースに対して確認した。

| 組み合わせ | 結果 | runner全体秒 | 残件 |
| --- | --- | ---: | --- |
| 新API + 旧UI（91cdbce） | 50成功 | 10.410 | public全5テーブル0 |
| 新UI + 旧API（028a47b） | 50成功 | 9.999 | public全3テーブル0 |

どちらもソース非変更とcleanup成功を照合し、専用worktreeは検証後に削除した。新しい150件を持つrunnerから、変更していない `tests/test_e2e.py` の50件だけを `PYTEST_ADDOPTS=tests/test_e2e.py` で指定したローカル互換性検証であり、GitHubの必須チェック成功を表すものではない。再実行スクリプトと結果はworkspaceの `benchmarks/mixed-workloads-probes/rollout_compatibility.py` / `rollout-compatibility/results.json` にある。

反映する場合は、先に3つの変更refを明示した150件のCI統合検証を行い、追加API→追加UI→150件を含むE2Eの順に反映する。API/UIは旧50件との互換性を保ち、新しい共通workflow入力を必須にしていない。最後に各mainの組み合わせで150件のActionsと成果物を確認する。PR作成・push・mainへの反映は今回実施していない。
