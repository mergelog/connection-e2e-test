# E2E並列実行と全体時間の改善

実施日：2026-12-05（JST）。対象はUI・API・PostgreSQLを接続する50ケース。

## 1〜5並列の実測（2026-12-05 JST）

ユーザー依頼により、同じ50ケースをローカルとGitHub Actionsで1・2・3・4・5並列にして実行した。比較表の全10条件で50/50成功、失敗・エラー・スキップ0、終了後のプロジェクト・タスク・コメント残件数0。同じ50件のテスト名と3リポジトリのSHAも照合済み。

「全体」は `scripts/run.py` の開始からビルド・DB/API/UI起動・テスト・分離確認・後片付け完了まで。Actionsの「ジョブ全体」はcheckout・依存関係導入・キャッシュ処理・成果物アップロードなども含む `started_at`〜`completed_at` で、キュー待ちは含まない。pytest列はJUnitのsuite時間。

| 並列数 | ローカル pytest | ローカル全体 | Actions pytest | Actions全体 | Actionsジョブ全体 | 実行ログ |
| ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | 80.122秒 | 98.529秒 | 25.324秒 | 30.297秒 | 87秒 | [Actions](https://github.com/mergelog/connection-e2e-angular/actions/runs/47524999013) |
| 2 | 70.302秒 | 90.912秒 | 15.615秒 | 20.985秒 | 90秒 | [Actions](https://github.com/mergelog/connection-e2e-angular/actions/runs/47524428971) |
| 3 | 75.363秒 | 92.419秒 | 15.608秒 | 21.021秒 | 73秒 | [Actions](https://github.com/mergelog/connection-e2e-angular/actions/runs/47524606857) |
| 4 | 78.862秒 | 97.336秒 | 16.315秒 | 21.934秒 | 61秒 | [Actions](https://github.com/mergelog/connection-e2e-angular/actions/runs/47524740381) |
| 5 | 79.757秒 | 99.200秒 | 21.250秒 | 27.946秒 | 72秒 | [Actions](https://github.com/mergelog/connection-e2e-angular/actions/runs/47524853095) |

今回の単回計測では、ローカル全体の最短は2並列の90.912秒、ActionsのE2E全体の最短も2並列の20.985秒だった。Actionsジョブ全体の最短は4並列の61秒。ジョブ全体にはテスト以外の処理も含まれ、worker数だけの効果として扱うことはできない。2・3並列のActions全体差は0.036秒で、繰り返し測定による優位性は未確認。既定の4並列は変更していない。

### 計測条件

- 各環境内では同時に複数のE2E実行を重ねず、ローカルとActionsの処理だけを並行して進めた。ローカルは1→2→3→4→5、Actionsはキャッシュ未取得の1を予備測定として実行し、2→3→4→5→1の順で比較用データを取得した。表の各条件は1回分。
- 全条件で `--mode parallel --workers N` とxdistの `worksteal` を使用。1並列もxdistの1 workerであり、`--mode serial` の計測ではない。
- ローカルはmacOS 12.7.6 / Intel x86_64 / 4論理CPU / 8 GiB、Node.js 22.22.0、Python 3.11.8、Docker Server 29.2.1。依存関係・Chromium・DBイメージを準備済みで `--skip-install` を使用。
- ActionsはUIリポジトリの手動実行から共通E2E workflowを呼び出した。Ubuntu 24.04、Node.js 22.23.5、Python 3.11.18。表の全5条件でnpm・pip・Chromium・Angularのキャッシュヒットをログで確認した。依存関係導入後に共通の `run.py --skip-install` を実行。
- DBは各実行で専用の `postgres:18.7` コンテナを作成し、終了時に削除。ケース単位fixtureを維持した。

対象SHAは以下で統一した。

- UI: `fa0a94f0a3d99b9e8e1f9a25169ef0c9ab1e4a20`
- API: `a04cc5feb79a4b78add4425b048029bfa0f54e7e`
- E2E: `a01313031cfc86179a7f70c2c8e271222d461267`

### Actionsの手動入力への対応

最初のmainでの手動起動は、並列数が文字列として共通workflowのnumber入力に渡り、`Unexpected value '1'` でテスト開始前に失敗した。REST APIでJSON数値を直接指定する方法も422になったため、計測用ブランチで呼び出し側を `workers: ${{ fromJSON(inputs.workers || '4') }}` に修正した。

修正はUIの [benchmark/parallel-workers-20261205](https://github.com/mergelog/connection-e2e-angular/tree/benchmark/parallel-workers-20261205) のみ（commit `34864cd8f80373f0400c0caeebcfcb2f4c74cf28`）。mainには未反映。アプリ・テストの変更はなく、明示したui_ref/api_refとE2Eのversions.jsonで上記SHAを確認した。

キャッシュ未取得の予備測定は [1並列の初回成功](https://github.com/mergelog/connection-e2e-angular/actions/runs/47524248406) で、pytest 25.226秒、全体32.170秒、ジョブ全体103秒、50/50成功。表の1並列はキャッシュ条件をそろえた再測定を採用した。これらは別ランナーの単回実行であり、キャッシュ単独の効果量は算出しない。

### 証跡と再実行

`artifacts/performance/workers-1-5-20261205/` に `local-summary.json`・`github-summary.json`・`environment.json`・`commits.json`・`cache-observations.json` と、各workersのJUnit・timings・isolation・versionsを保存した。Actionsにはrun/jobs/requestのJSONとダウンロードした成果物も保存。予備測定は `github/previous-workers-1-run-47524248406/`、型エラーの失敗は `github/failed-workers-1-string-input/` に分離した。artifactsはGit管理対象外。

ローカルの再実行例（Nを1〜5に変更。通常のartifacts直下は毎回上書きされる）：

```bash
.venv/bin/python scripts/run.py --skip-install --mode parallel --workers 2
```

Actionsは計測用ブランチの `Connection E2E` を手動実行し、mode=parallel、workers=1〜5、ui_ref/api_refに上記SHAを指定する。E2E側はmainを取得するため、再現時は実際の `versions.json` を確認する。CPU負荷やランナー差、キャッシュの状態で秒数は変動する。

## 通常の実行方法

ローカルとGitHub Actionsは、全50ケースを4並列で実行する。ローカルでは仮想環境を有効にした `connection-e2e-test` ディレクトリで実行する。

```bash
# 初回：Python・Chromium・npm・DBイメージの準備も実行
python scripts/run.py
# 準備済み：標準の4並列
python scripts/run.py --skip-install
# 並列数を明示
python scripts/run.py --skip-install --mode parallel --workers 4
# メモリやCPUに余裕のない環境
python scripts/run.py --skip-install --workers 2
```

直列・個別実行は調査用として維持する。`--mode serial`、または `--mode individual --test tests/test_e2e.py::test_scroll_last_task_edit` を指定する。

## 実施した施策

| 施策 | 以前 | 改善後 |
| --- | --- | --- |
| テストの並列数 | 既定2 workers | ローカル・共通workflowの既定4 workers。UI/APIのPRも4 workers |
| テストの配分 | xdistのload | workstealで、早く終了したworkerへ残りを再配分 |
| UIの配信 | 本番ビルド後、ng serveでも開発ビルド | 本番ビルドを1回だけ実行し、同じ成果物をThreadingHTTPServerで配信 |
| APIへの接続 | Angular開発サーバーのproxy | 配信用サーバーが /api を実APIへ転送。DB保存まで検証 |
| 起動の待ち合わせ | ビルド → DB → API起動待ち → UI起動待ち | DB起動と本番ビルドを同時に開始。UI/APIのHTTP起動確認も並行実行 |
| fixtureの準備 | 初期タスク・スクロール用データを1件ずつAPIで作成 | ケース専用DB接続のトランザクションで準備。長い一覧はexecutemanyで一括挿入 |
| 依存関係の導入 | Python → Chromium → npmの直列処理 | Python＋Chromium、npm、DBイメージ取得の3系統を並行実行 |
| npm | 毎回通常のnpm ci | npm ci --prefer-offline --no-audit --no-fund。lockfileによる固定は維持 |
| CIキャッシュ | npm・pipのダウンロードキャッシュ | 加えてChromium本体とAngularコンパイルキャッシュを保存 |
| 古いPRの実行 | 新しいpush後も以前のE2Eを継続 | PR単位のconcurrencyで古い実行をキャンセル |
| 時間の可視化 | pytestの実行時間のみ | 準備・ビルド・起動・テスト・分離確認・後片付けをtimings.jsonへ保存 |

fixtureはすべてケース単位のままで、プロジェクト・タスク・コメントやブラウザーコンテキストを別ケースと共有しない。API経由の作成・更新・削除は、UI操作のテストで引き続き検証する。fixtureで指定するcreated_atにはケース内で異なる値を使い、作成順の検証を安定させる。

本番ビルドの配信用サーバーはE2E専用。SPAの直接URL・再読み込みに対応し、実APIの4xxもそのまま返す。通常のUI開発には従来どおり `npm start` を使う。

## 計測方法と結果

同じローカルPC（Node.js 22.22.0、Python 3.11.8、4論理CPU）、同じ50ケース、インストール済みの依存関係・Chromium・PostgreSQLイメージで比較する。どちらも専用DB・API・UIを毎回起動し、全件成功とDB残件数0を確認する。

「全体」はrun.pyの開始から後片付け完了まで。「pytest」はpytestが出力する時間。全体には本番ビルド、起動待ち、DB残件数の確認、コンテナ・プロセスの停止も含む。ローカルの --skip-install 計測なので、依存関係の初回ダウンロードの改善率は含まない。

| 条件 | 並列数 | pytest | 全体 | 結果 |
| --- | ---: | ---: | ---: | --- |
| 改善前 | 2 | 93.326秒 | 122.395秒 | 50/50成功 |
| 改善後・標準 | 4 | 71.162秒 | 87.723秒 | 50/50成功 |

全体は **122.4秒 → 87.7秒、28.3%短縮**。改善後も終了時のプロジェクト・タスク・コメントはすべて0件。

改善後を2 workersにそろえた対照実行でも50/50成功（pytest 70.443秒、全体 87.100秒、DB残件数0）。旧2 workersの122.395秒に対して約28.8%短縮した。今回のPCでは改善後2 workersと4 workersの差は1%未満で、worker増加だけによる改善は確認できていない。CPU負荷が高い場合は --workers 2 を選べる。

測定の控えは artifacts/performance/baseline-2/、optimized-4/、optimized-2/ に保存。ローカル計測は各作業ツリーで実施しており、versions.jsonのSHAには未コミット差分は含まれない。

初回ダウンロード、CPU負荷、キャッシュの有無で時間は変動する。単発測定値であり、すべての環境に同じ短縮率を保証するものではない。各施策単独の寄与率は測定していない。

## GitHub Actions

- UI/APIのPRは、取得時点の最新mainにある共通workflow・E2Eを呼び、既定の4並列で全件実行する。
- 手動実行はmodeとworkersを指定でき、初期値はparallel・4。直列・個別は調査用。
- E2Eリポジトリ自身のPRも `Verify shared E2E` で最新UI/API mainとの50ケースを4並列で検証する。
- ChromiumキャッシュはOS・CPUアーキテクチャ・requirements.txtのhash、AngularキャッシュはOS・CPUアーキテクチャ・package-lock.jsonとangular.jsonのhashで分離する。Angular側のcli.cache.environmentをallにし、CIでもキャッシュを生成する。
- キャッシュがあってもPlaywrightの `install --with-deps chromium` を実行し、LinuxのOS依存ライブラリを準備する。キャッシュミスでも通常どおり導入できる。
- npm・pipのキャッシュは従来のsetup-node/setup-pythonを継続する。DBイメージは各ランナーで取得し、専用DBデータをキャッシュしない。
- CIジョブ全体にはcheckout、ツール準備、キャッシュ復元・保存、成果物アップロードも含まれる。run.pyの全体時間と区別する。

| 起動元 | 実行 | 並列数 | pytest | run.py全体 | CIジョブ全体 | 結果 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| 共通E2E PR | [実行ログ](https://github.com/mergelog/connection-e2e-test/actions/runs/47513654190/attempts/1) | 4 | 12.537秒 | 19.097秒 | 57秒 | 50/50成功・DB残件数0 |
| UI PR | [実行ログ](https://github.com/mergelog/connection-e2e-angular/actions/runs/47513855883) | 4 | 15.158秒 | 23.156秒 | 65秒 | 50/50成功・DB残件数0 |
| API PR | [実行ログ](https://github.com/mergelog/connection-e2e-python/actions/runs/47513857465) | 4 | 18.020秒 | 27.630秒 | 81秒 | 50/50成功・DB残件数0 |
| 共通E2E再実行（Chromium復元あり） | [実行ログ](https://github.com/mergelog/connection-e2e-test/actions/runs/47513654190/attempts/2) | 4 | 16.135秒 | 23.258秒 | 84秒 | 50/50成功・DB残件数0 |

共通E2E PRの初回はChromium・Angularのキャッシュ未復元でも成功し、終了後にChromiumを保存した。Angularの保存確認は、後述のUI PR #6で行った。CIジョブ全体はジョブのstarted_atからcompleted_atまでで、キュー待ちは含めない。旧15ケースのCI時間との改善率や、異なるPCとの速度比は算出しない。

Chromiumのキャッシュ復元はログで確認できたが、再実行のジョブ全体は57秒から84秒となった。checkout・依存関係導入なども遅く、キャッシュ単独の短縮効果はこの単発比較では確認できない。Angularは初回確認時にCIの既定設定で無効だったため、environment: allを追加してCIで再確認した。

Angularの設定は [UI PR #6](https://github.com/mergelog/connection-e2e-angular/pull/6) でmainへ反映した。[CI実行](https://github.com/mergelog/connection-e2e-angular/actions/runs/47514266159/attempts/1)は50/50・4 workersで成功し、Angular/Chromiumの両方のキャッシュ保存を確認した。[同じ実行のattempt 2](https://github.com/mergelog/connection-e2e-angular/actions/runs/47514266159/attempts/2)ではAngular/Chromium両方のキャッシュヒットと復元後の50/50成功を確認した。

## 追加の動作確認

- コメント履歴のスクロールを個別実行し、成功（1/1、DB残件数0）。ダイアログの表示を待ってからEscapeを送る。
- 本番ビルドを意図的に失敗させ、終了コード1・timings.json保存・DBコンテナの削除を確認。
- ビルド中にSIGTERMを送り、終了コード130・timings.json保存・DBコンテナと起動プロセス群の停止を確認。

## 確認用ファイル

| ファイル | 内容 |
| --- | --- |
| artifacts/timings.json | モード、worker数、各処理の秒数、後片付け込み全体秒数、終了コード |
| artifacts/junit.xml | 全50件の成功・失敗・スキップとpytest時間 |
| artifacts/isolation.json | remaining_projects・remaining_tasks・remaining_commentsがすべて0 |
| artifacts/versions.json | 検証したUI/API/E2EのSHAとDBイメージ |
| artifacts/api.log・ui.log・postgres.log | 起動・実行ログ |
| artifacts/playwright/ | 失敗時のスクリーンショット・トレース |

DB起動とビルドのように並行する処理があるため、timings.jsonのstage秒数の合計は全体秒数と一致しない。--skip-installではinstall stageは存在しない。CIで先行実行する依存関係導入時間はActionsのstep時間を参照する。

## 実装・仕様の参照

- [pytest-xdistのworksteal](https://pytest-xdist.readthedocs.io/en/latest/distribution.html)
- [Angular公式ディスクキャッシュとCI環境設定](https://angular.dev/cli/cache)
- [GitHub公式cache action](https://github.com/actions/cache)
- [Playwright公式CI手順](https://playwright.dev/python/docs/ci)
- 起動・計時：scripts/run.py
- 依存関係の並行導入：scripts/install.py
- 本番ビルドの配信・API転送：scripts/serve_ui.py
- ケース単位fixture：tests/conftest.py
