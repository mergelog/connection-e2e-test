# E2E 並列数別ベンチマーク

実施日：2026-12-06（JST）。UI・API・PostgreSQLを接続する同じ50ケースを、1〜9並列で各3回測定した。

ローカルの全体時間の中央値は1並列24.678秒、8並列7.824秒で、8並列が最小だった。1並列比68.3%、既定の4並列比17.2%短縮した。7並列との差は0.127秒（1.6%）と小さく、9並列では8.047秒へ増えた。

![並列数ごとのpytest時間と全体時間](benchmarks/2026-12-06/worker-counts.png)

点は中央値、縦線は最小・最大。[SVG版](benchmarks/2026-12-06/worker-counts.svg)も保存している。

## 測定対象

| 対象 | コミットまたはバージョン |
| --- | --- |
| UI | `fa0a94f0a3d99b9e8e1f9a25169ef0c9ab1e4a20` |
| API | `a04cc5feb79a4b78add4425b048029bfa0f54e7e` |
| E2E | `a01313031cfc86179a7f70c2c8e271222d461267` |
| PostgreSQL | `postgres:18.7` |
| PostgreSQLイメージdigest | `sha256:64c8b0d31e4ab6ea665e8426ea406a94bf52de3c05b3a4a8bf713704eefa9328` |
| Python | 3.11.8 |
| Node.js / npm | 22.22.0 / 10.9.4 |
| Playwright / Chromium | 1.58.0 / 145.0.7632.6 |
| pytest / pytest-xdist | 9.0.2 / 3.8.0 |

## 測定方法

`python scripts/run.py --skip-install --mode parallel --workers N` を使う。1並列も `serial` モードではなく、xdistの1 workerで実行する。配分方式はすべて `worksteal`。

依存関係・Chromium・DBイメージは先に導入し、最初の全件実行をウォームアップとして集計から除く。Angularのコンパイルキャッシュは保持する。測定ごとに本番ビルド、専用PostgreSQL、API、UIを起動し、50ケースの実行後にDB残件数を確認して後片付けする。並列数の条件同士は同時実行しない。

- **pytest時間**：JUnitのtestsuite時間。fixture・ブラウザー・worker起動を含むpytestの経過時間。
- **全体時間**：`timings.json` の `total_seconds`。本番ビルド、DB/API/UI起動、pytest、DB残件数確認、後片付けを含む。初回の依存関係導入や、この資料用のコピー・集計は含まない。
- **正常性**：各回で50件成功、失敗・エラー・スキップ0、プロジェクト・タスク・コメントの残件数0、対象3リポジトリのSHA一致を確認する。

DB起動とUIビルドは並行するため、各stage秒数の合計は全体時間と一致しない。各条件3回の中央値で比較し、全体時間の最小・最大も併記する。

## ローカル環境

Ubuntu 22.04.5 / WSL2、Intel Core i7-14700F、WSLに割り当てられた8論理CPU、メモリ約46GiB。Linuxカーネルは `6.6.87.2-microsoft-standard-WSL2`、Docker Engineは28.3.3。

1〜4、5〜7、8〜9並列を3つのバッチに分け、各バッチでウォームアップを1回行った。バッチ間で3リポジトリのSHA、Python・Node.js・npm、Pythonパッケージ一覧、CPU割当数、DBイメージdigest、測定に関係する環境変数の一致を確認した。バッチ内では並列数の順を入れ替えた。正確な順序と開始時刻は環境JSONとCSVに残している。

## ローカル結果

時間の単位は秒。全27回で50/50成功、DB残件数0。除外したウォームアップ3回も成功した。

| 並列数 | pytest中央値 | 全体中央値 | 全体の最小〜最大 | 全体の1並列比 |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 21.564 | 24.678 | 24.655〜24.830 | 1.000倍 |
| 2 | 11.323 | 14.364 | 14.116〜14.428 | 1.718倍 |
| 3 | 8.100 | 11.137 | 11.065〜11.285 | 2.216倍 |
| 4 | 6.399 | 9.454 | 9.325〜9.580 | 2.610倍 |
| 5 | 5.583 | 8.566 | 8.557〜8.752 | 2.881倍 |
| 6 | 5.173 | 8.236 | 8.112〜8.398 | 2.996倍 |
| 7 | 4.950 | 7.951 | 7.886〜8.208 | 3.104倍 |
| 8 | 4.801 | 7.824 | 7.749〜7.931 | 3.154倍 |
| 9 | 5.055 | 8.047 | 8.030〜8.143 | 3.067倍 |

この環境では8並列の中央値が最小だったが、7並列と8並列の測定範囲は重なる。各3回の結果から小さな差を一般化しない。9並列の全体中央値は8並列より0.223秒（2.9%）長く、9まで増やす効果は確認できなかった。CPU使用率やメモリのピークは計測していないため、増減の原因は断定しない。

以前の[全体時間の改善](e2e-performance.md)にある4論理CPUのPCとは別環境であり、当時の絶対時間との速度比は算出しない。運用の既定値は引き続き4 workers。

## GitHub Actionsでの測定

[Benchmark E2E worker counts](../.github/workflows/benchmark.yml) は、`ubuntu-24.04` の単一ジョブ内でウォームアップ1回と1〜9並列の各3回、計28回を順番に実行する。UI/API/E2Eは上記SHA、PythonとNode.jsも上記バージョンを指定する。

依存関係はジョブの最初に一度導入する。測定対象は各 `run.py` の全体時間で、checkout・ツール準備・インストール・artifact転送を含むCIジョブ全体の時間とは区別する。CIの実際のCPU・メモリ・OSイメージ・依存関係は `environment.json` に記録する。ローカルとCIの測定値は別々に比較する。

測定結果はActionsのサマリーと `benchmark-workers-1-9-RUN_ID-ATTEMPT` artifactに保存する。artifactは30日保持し、各回のJUnit、stage時間、DB残件数、SHA、起動ログを含む。CI結果は完了後にこの節へ記録する。

## 再実行

測定対象のE2Eコミットには今回追加した計測スクリプトがないため、ツール用checkoutを別に用意する。新しい作業ディレクトリに次の構成を作り、測定対象3リポジトリは上記SHAをcheckoutする。

```text
workspace/
  benchmark-tools/          # この資料とscripts/benchmark.pyを含むブランチ
  connection-e2e-angular/   # UIの測定対象SHA
  connection-e2e-python/    # APIの測定対象SHA
  connection-e2e-test/      # E2Eの測定対象SHA
```

親ディレクトリから、Python 3.11の仮想環境を有効にして実行する例：

```bash
# ツール用checkoutがない場合
git clone --branch bench/e2e-workers-1-9 \
  https://github.com/mergelog/connection-e2e-test.git benchmark-tools
python connection-e2e-test/scripts/install.py --with-deps
python benchmark-tools/scripts/benchmark.py --workspace . \
  --output benchmark-results-new \
  --workers 1 2 3 4 5 6 7 8 9 --repeats 3
```

出力先は未作成のディレクトリを指定する。測定対象に追跡済みファイルの変更がある場合は開始前に停止する。1回でも失敗・件数不一致・DB残件数・SHA不一致があればそこで停止し、途中までの結果と証跡を保存する。

GitHub Actionsでは、workflowが既定ブランチに入った後、Actionsの **Benchmark E2E worker counts → Run workflow** から3つの対象refを指定できる。今回の実行用ブランチ `bench/e2e-workers-1-9` では、workflowまたは計測スクリプトのpushでも起動する。資料だけのpushでは再計測しない。

## 保存した測定記録

- [ローカル全30回のCSV](benchmarks/2026-12-06/local/runs.csv)：測定27回と除外したウォームアップ3回。各stage時間、成否、DB残件数、開始時刻を含む。
- [ローカル集計JSON](benchmarks/2026-12-06/local/summary.json)：中央値・最小・最大・速度比。
- [ローカルの各回の証跡](benchmarks/2026-12-06/local/evidence.json)：元のtimings・isolation・versions・JUnitの集計属性。
- ローカル環境：[1〜4並列](benchmarks/2026-12-06/local/environment-workers-1-4.json)、[5〜7並列](benchmarks/2026-12-06/local/environment-workers-5-7.json)、[8〜9並列](benchmarks/2026-12-06/local/environment-workers-8-9.json)。
- [計測スクリプト](../scripts/benchmark.py)。

グラフは `matplotlib==3.11.2` を導入した別環境で `python scripts/plot_worker_benchmark.py` を実行すると再生成できる。描画用の依存関係はE2Eの依存関係に含めない。
