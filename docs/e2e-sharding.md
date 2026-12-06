# GitHub ActionsでのE2Eシャーディングと設定の管理

作成日: 2026-12-06 JST。

**毎回同じ分割数でよければ、E2E側だけの変更で実運用できます。** UI/APIから起動するE2Eも、共通workflowの内部でシャーディングできるためです。UI/API側の変更が必要になるのは、それぞれの手動実行画面で「今回は何分割にするか」を選べるようにする場合です。

`feature/e2e-sharding-poc` でE2E側だけにシャーディングを実装しました。共通workflowは既定2分割、各シャード4 workersです。UI/API側は変更していません。UI/APIが参照するE2Eのmainへの反映は別途必要です。ローカル実行は従来どおり既定1分割・4 workersです。

## シャーディングと現在の並列実行

シャーディングは、テスト全体をいくつかの組に分け、それぞれを別のrunnerで実行する方法です。GitHub Actionsではmatrixで複数のジョブを作れますが、どのテストを各ジョブが担当するかは、テスト側に分割処理を追加する必要があります。[GitHub公式のmatrix説明](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/run-job-variations)

| 設定 | 意味 | 例 |
| --- | --- | --- |
| workers | 1台のrunner内のpytest並列数 | 現在の既定は4 |
| shards | テストを何組に分けてrunnerに割り当てるか | 共通workflowの既定は2 |

174件を2分割し、各runnerで4 workersを使う例は次のとおりです。87件ずつという配分は説明用であり、件数が同じでも処理時間が均等になるとは限りません。

```mermaid
flowchart TD
    A[全174件のE2E] --> B[シャード1 担当87件]
    A --> C[シャード2 担当87件]
    B --> D[runner 1 内で4 workers]
    C --> E[runner 2 内で4 workers]
    D --> F[全シャードの結果を確認]
    E --> F
```

この例では、runnerを同時に確保できれば最大8ケースを並列実行します。各runnerにUI・API・PostgreSQL・外部API mockを用意し、担当ケースの実行後に回収します。現在の専用環境の起動・回収処理を各runnerで再利用できる構成です。

## E2E側だけの変更で運用できる理由

現在、UI/APIのどちらのリポジトリも、自分のActionsから次の共通workflowを呼び出しています。

```text
mergelog/connection-e2e-test/.github/workflows/e2e.yml@main
```

E2Eリポジトリの `Verify shared E2E` も、同じリポジトリ内の共通workflowを呼び出します。テスト実行の仕組みはE2E側に集約されています。

**共通workflowの内部に「2分割で実行する」という設定と分割処理を実装すれば、UI/API側は今までどおり呼び出すだけで2分割されます。** UIから起動した場合も、APIから起動した場合も、UI・APIを組み合わせた同じE2E一式が対象です。UI用テストとAPI用テストに分ける意味ではありません。

| 起動する場所 | 共通workflow側を2分割にした後の動き | UI/API側の変更 |
| --- | --- | --- |
| UIリポジトリのActions | 共通workflowが2分割して実行 | 不要 |
| APIリポジトリのActions | 共通workflowが2分割して実行 | 不要 |
| E2EリポジトリのActions | 共通workflowが2分割して実行 | 不要 |

分割数を2から4に変えたくなった場合も、E2E側の共通設定を変更すれば各呼び出し元に反映できます。「同じ分割数」とは、各実行が共通設定に従うという意味であり、将来も数を変更できないという意味ではありません。

この運用では、呼び出し元が新しい必須入力を渡さなくても動く設計にします。分割数を共通workflowの内部で決めるか、任意入力を設けて既定値を共通管理すれば、既存の呼び出し方を維持できます。

### UI/API側を変更しない場合に選べないこと

UI/APIの `Actions → Connection E2E → Run workflow` 画面には、シャード数の入力欄がありません。E2E側だけを変更しても、この画面から「今回は1分割」「今回は4分割」と選ぶことはできません。

例えば共通設定が2分割なら、UI側で手動実行しても2分割、API側で手動実行しても2分割です。シャーディングの利用自体はできます。

## UI/APIの実行画面で毎回選ぶ場合

実行ごとに分割数を選びたい場合は、UI/APIの手動実行画面に `shards` などの入力欄を追加し、その値を共通workflowへ渡します。[GitHub公式の再利用workflowへの入力の渡し方](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows#passing-inputs-and-secrets-to-a-reusable-workflow)

追加後の画面の例です。

```text
mode:     parallel
workers:  4
shards:   2        ← 新しく追加する入力欄
```

例えば「普段は2分割、分割数の比較では4分割、失敗調査では1分割」と選べます。この操作をUI/APIの両方の画面で提供する場合に、3リポジトリの変更が必要になります。

| リポジトリ | 追加する役割 |
| --- | --- |
| connection-e2e-angular | 手動実行の入力欄を追加し、選んだ数を共通workflowへ渡す |
| connection-e2e-python | 手動実行の入力欄を追加し、選んだ数を共通workflowへ渡す |
| connection-e2e-test | 入力を検査し、runnerへの割り当て・テスト分割・結果確認を実行する |

PRやmain更新時の自動実行には入力画面がないため、自動実行で使う既定値も決めます。個別テストや直列実行を選んだときに分割をどう扱うかも明示します。例えば個別テストは1分割に限定すれば、空のシャードを作らず調査できます。

UI/APIの業務コードを変更する必要は基本的にありません。どちらか一方の画面にだけ指定欄を設けるなら、その呼び出し元とE2Eの2リポジトリが変更対象です。

## 今の実行時間で期待できる効果

2026-12-06 JSTのmain反映後に確認した174件・4 workersの記録は次のとおりです。

| 起動元 | テスト実行段階 | run.py全体 |
| --- | ---: | ---: |
| [共通E2E](https://github.com/mergelog/connection-e2e-test/actions/runs/47552434856) | 45.809秒 | 53.614秒 |
| [UI](https://github.com/mergelog/connection-e2e-angular/actions/runs/47552437263) | 45.398秒 | 54.363秒 |
| [API](https://github.com/mergelog/connection-e2e-python/actions/runs/47552440003) | 58.583秒 | 67.784秒 |

run.py全体にはビルド・起動・テスト・回収が含まれます。上記CIでは依存導入をrun.pyの前に行うため、その時間やcheckout・artifact転送・runner待ちは含まれません。集計の根拠はworkspaceの `benchmarks/main-merge-20261206/result.json` に保存しています。このファイルはリポジトリのコミットには含まれません。

共通E2Eの約46秒を完全に均等な2組へ分けられれば、テスト部分は理想上約23秒になります。ただし、各runnerで準備を行い、最後に結果を集約するため、Actions全体の完了時間が半分になるとは限りません。シャード間の負荷の偏りやrunner待ちも影響します。これは計算上の例です。

待ち時間を短縮できても、各runnerで準備を繰り返すため、合計のrunner使用時間は増える場合があります。比較では利用者が待つ完了時間と、全runnerの使用時間を分けて見ます。

数十分かかる状況を用意しなくてもPoCはできます。今の174件でも分割の正しさ・結果確認・追加の準備時間を評価できます。速度の効果は、既存の4並列でもテスト部分に数分かかる規模になると比較しやすくなります。待ち時間だけを追加するより、実際に想定する操作や処理の比率を保った負荷を使います。

## ローカル実行との関係

同じPC内でシャードを増やしても、PCのCPUやメモリは増えません。現在のpytestによる並列実行で資源を使えているなら、さらにシャードを分けても速度の効果は限られます。環境を重複して起動すると負荷が増える場合もあります。

ローカルでシャードを指定する機能は、CIで失敗した組だけを再現する用途には役立ちます。現在は同じE2E/UI作業ツリーでの同時実行をロックで拒否するため、複数シャードを同じPCで同時に動かす場合はE2E/UIそれぞれ別のworktreeが必要です。

## GitHub Actionsで実測した結果

同じ変更後コードで1・2分割を各3回測定したところ、Actions全体の中央値は145秒から122秒、テスト段階の最大時間の中央値は44.298秒から26.647秒になりました。全ジョブの実行時間の合計の中央値は136秒から195秒に増えました。

導入前mainの参考測定は全体117秒（1回）でした。今の174件では、比較測定の中央値は導入前より短くなりませんでした。必須チェック名を維持した版の最終正常実行は全体108秒でしたが、これは別SHAでの1回の確認で、上記の各3回の集計には含めていません。条件、各実行、中央値の範囲、証拠は[Actions測定結果](e2e-sharding-poc.md)を参照してください。

## 導入時に追加する処理と確認

共通workflowにmatrixだけを追加すると、各runnerが全174件を繰り返してしまいます。今回の実装は以下の分割と照合を行います。

1. **ケースを分割する。** 全対象のケースIDを収集し、決定的なルールで各シャードへ割り当てます。件数の均等化から始め、実行時間の偏りが問題になったら配分方法を見直します。
2. **同じソースを使う。** 全シャードでUI/API/E2Eそれぞれ同じSHAを使います。各runnerが変動するmainを別々に取得して異なる版にならないよう、実行対象のSHAを確定して共有します。
3. **成果物を分ける。** artifact名にシャード番号を含め、JUnit・ログ・ケースID・SHA・DB残件数・cleanup結果をシャードごとに保存します。
4. **全体の成功を判定する。** 実行したケースIDの和集合が全対象と一致し、シャード間の重複がなく、割り当てた各ケースのsetup/call/teardownが成功したことを確認します。全174件の受入ではskipも0件とし、シャード欠落・キャンセル・成果物不足を全体成功にしません。DB残件数0とcleanup成功も全シャードで確認します。
5. **分割なしと比較する。** 同じ3ソースのSHA・workers・テスト集合を使い、1分割と2分割を複数回測ります。Actions全体の完了時間、準備時間、テスト時間、集約時間、合計runner使用時間を記録します。

分割数の正の整数検査、シャード番号の範囲検査、空シャードの扱いも決めます。既定値を持つ場合も、0などの不正入力を黙って既定値へ置き換えずエラーにします。

## 実装した設定と再実行方法

共通workflowの `shards` は1〜16の整数を受け取り、省略時は2です。直列モードまたは個別テストの指定時は、共通workflowが実効分割数を1にします。各シャードのworkersは既存の `workers` 入力に従います。

E2Eリポジトリの `Actions → Verify shared E2E → Run workflow` で対象ブランチとUI/APIのSHA、`shards`（1・2・4）を選択できます。`experiment` は実行名に付ける任意の比較ラベルです。UI/APIの画面に分割数の入力欄は追加していません。

ローカルで特定シャードだけを再現する例です。各コマンドは順番に実行します。

```bash
.venv/bin/python scripts/run.py --skip-install --workers 4 \
  --shard-total 2 --shard-index 1 --artifacts-dir artifacts/shard-1
.venv/bin/python scripts/run.py --skip-install --workers 4 \
  --shard-total 2 --shard-index 2 --artifacts-dir artifacts/shard-2
```

ケースIDをソートして交互に配分します。各workerは起動前に保存した `shard-manifest.json` と再収集結果が一致することを確認します。空シャードは起動前にエラーとし、複数シャードと `--last-failed` や個別指定との併用はローカルrunnerで拒否します。

CIは `plan → shard群 → e2e（全体判定）` の3段階です。最後のジョブ名はUI/APIが必須にしている `e2e / e2e` を維持します。planが失敗した場合も全体判定を実行し、チェックを成功扱いにしません。

planで3ソースのrefをSHAに確定し、全シャードで共有します。各シャードの成果物と `e2e-acceptance-*` の `shard-summary.json` に照合結果が残ります。準備・集約ジョブの追加時間も含めて速度を評価します。

このPoCは同じrun_attemptの成果物を照合するため、再実行には **Re-run all jobs** を使います。失敗ジョブだけ・個別ジョブだけの再実行は対応範囲に含めていません。`e2e_ref` には `scripts/sharding.py` を含むシャーディング対応版を指定します。

### 共通workflowを反映する順序

UI/APIは共通workflowを `@main` で参照します。E2E側だけで変更する場合も、UI/APIから新しい動作を使うには、共通workflowをE2Eのmainへ反映する必要があります。

UI/APIの手動入力 `e2e_ref` はcheckoutするE2Eコードのrefです。この値を開発ブランチにしても、呼び出す共通workflowは `@main` のままです。変更したworkflow自体のPoCは、E2E側の `Verify shared E2E` を対象ブランチから起動して行えます。

UI/APIにも指定欄を追加する場合は、既存呼び出しと互換性のある任意入力をE2E側で先に受けられるようにしてから、UI/APIの受け渡しを反映します。未対応の共通workflowへ新しい入力を渡す順序は避けます。

## 現在の実装と関連資料

- [共通workflow](../.github/workflows/e2e.yml) と [E2E側の起動workflow](../.github/workflows/verify.yml)
- [ローカルとCIで使用するrunner](../scripts/run.py)
- [UI側の起動workflow 確認時点の版](https://github.com/mergelog/connection-e2e-angular/blob/b14b967c8b9d8cb2e13eea54576d3e6ab58d00e1/.github/workflows/e2e.yml)
- [API側の起動workflow 確認時点の版](https://github.com/mergelog/connection-e2e-python/blob/ca508ced246aca45c78367f4ac9e4ca30891a0a2/.github/workflows/e2e.yml)
- [並列数別ベンチマーク](e2e-worker-benchmark.md) と [全体時間の改善](e2e-performance.md)
- [E2E実装自体の失敗観点](e2e-failure-scenarios.md)
