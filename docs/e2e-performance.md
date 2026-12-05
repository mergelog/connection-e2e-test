# E2E並列実行と全体時間の改善

実施日：2026-12-05（JST）。対象はUI・API・PostgreSQLを接続する50ケース。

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

同じローカルPC（4論理CPU）、同じ50ケース、インストール済みの依存関係・Chromium・PostgreSQLイメージで比較する。どちらも専用DB・API・UIを毎回起動し、全件成功とDB残件数0を確認する。

「全体」はrun.pyの開始から後片付け完了まで。「pytest」はpytestが出力する時間。全体には本番ビルド、起動待ち、DB残件数の確認、コンテナ・プロセスの停止も含む。ローカルの --skip-install 計測なので、依存関係の初回ダウンロードの改善率は含まない。

| 条件 | 並列数 | pytest | 全体 | 結果 |
| --- | ---: | ---: | ---: | --- |
| 改善前 | 2 | 93.326秒 | 122.395秒 | 50/50成功 |
| 改善後・標準 | 4 | 71.162秒 | 87.723秒 | 50/50成功 |

全体は **122.4秒 → 87.7秒、28.3%短縮**。改善後も終了時のプロジェクト・タスク・コメントはすべて0件。

改善後を2 workersにそろえた対照実行でも50/50成功（pytest 70.443秒、全体 87.100秒、DB残件数0）。旧2 workersの122.395秒に対して約28.8%短縮した。今回のPCでは改善後2 workersと4 workersの差は1%未満で、worker増加だけによる改善は確認できていない。CPU負荷が高い場合は --workers 2 を選べる。

測定の控えは artifacts/performance/baseline-2/ 、optimized-4/、optimized-2/ に保存。

初回ダウンロード、CPU負荷、キャッシュの有無で時間は変動する。単発測定値であり、すべての環境に同じ短縮率を保証するものではない。各施策単独の寄与率は測定していない。

## GitHub Actions

- UI/APIのPRは、取得時点の最新mainにある共通workflow・E2Eを呼び、既定の4並列で全件実行する。
- 手動実行はmodeとworkersを指定でき、初期値はparallel・4。直列・個別は調査用。
- E2Eリポジトリ自身のPRも `Verify shared E2E` で最新UI/API mainとの50ケースを4並列で検証する。
- ChromiumキャッシュはOS・CPUアーキテクチャ・requirements.txtのhash、AngularキャッシュはOS・CPUアーキテクチャ・package-lock.jsonとangular.jsonのhashで分離する。
- キャッシュがあってもPlaywrightの `install --with-deps chromium` を実行し、LinuxのOS依存ライブラリを準備する。キャッシュミスでも通常どおり導入できる。
- npm・pipのキャッシュは従来のsetup-node/setup-pythonを継続する。DBイメージは各ランナーで取得し、専用DBデータをキャッシュしない。
- CIジョブ全体にはcheckout、ツール準備、キャッシュ復元・保存、成果物アップロードも含まれる。run.pyの全体時間と区別する。

CIの検証結果は、共通E2E更新後の実行結果として本資料へ追記する。旧15ケースのCI時間とは比較しない。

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
- [GitHub公式cache action](https://github.com/actions/cache)
- [Playwright公式CI手順](https://playwright.dev/python/docs/ci)
- 起動・計時：scripts/run.py
- 依存関係の並行導入：scripts/install.py
- 本番ビルドの配信・API転送：scripts/serve_ui.py
- ケース単位fixture：tests/conftest.py
