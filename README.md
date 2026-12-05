# connection-e2e-test

Python版Playwright・pytest・pytest-xdistによる、UI/API/PostgreSQLのE2Eテストです。UI・API双方のGitHub Actionsから `.github/workflows/e2e.yml` を再利用します。

## 実行

Python 3.11、Node.js 22、Dockerを準備し、UI/API/E2Eの3リポジトリを同じ親ディレクトリに配置します。

```bash
python3 -m venv .venv
source .venv/bin/activate
python scripts/run.py --mode parallel
python scripts/run.py --skip-install --mode serial
python scripts/run.py --skip-install --mode individual --test tests/test_e2e.py::test_create_task
```

- 初回は依存関係・Chromium・npmパッケージも準備します。LinuxでChromiumのOS依存ライブラリがない場合は `python -m playwright install --with-deps chromium` も実行してください。
- `--ui-dir` / `--api-dir` で隣接以外の配置を指定できます。
- `--workers 2` で並列数を指定します。既定は2です。
- 実行専用のPostgreSQLコンテナとAPI/UIを起動し、起動確認後にテストします。
- PostgreSQLのバージョンは `runtime.json` に固定しています。
- 結果は `artifacts/` に出力します。終了時は専用コンテナとプロセスを削除します。
- 各fixtureはケース単位です。UUID付きプロジェクトを用意し、他テストと共有せず、teardownで専用プロジェクトのみ削除します。
- ブラウザー/Playwright本体はpytestプラグインで共有しますが、コンテキストとページはケースごとに新しくなります。

## 15ケース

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

## 共通ワークフロー

- 必須inputs: `ui_ref`、`api_ref`、`e2e_ref`。
- 任意inputs: `mode`（既定 `parallel`）、`test`（個別ノードID）。
- 任意secret: `REPOS_READ_TOKEN`（別の非公開リポジトリを読む場合）。
- checkoutは取得元リポジトリを3つとも明示します。
- UI/API側では `main` 向けPRの作成・更新時に実行し、起動元はPRの変更をマージ先へ仮に取り込んだコミット、相手側は取得時点の最新 `main` を使用します。
- 呼び出し元の共通ワークフローは `uses: mergelog/connection-e2e-test/.github/workflows/e2e.yml@main`、E2Eコードは `e2e_ref: main` で最新 `main` に追従します。
- 実際に取得した3リポジトリのSHAは実行サマリーと `artifacts/versions.json` に記録します。
- 結果は呼び出し元リポジトリのActions画面に表示されます。
- CIではChromiumのOS依存ライブラリも導入し、ローカルと同じスクリプトを呼び出します。

## マージ条件と自動マージ

UI・APIリポジトリの `main` では、GitHub Actionsの `e2e / e2e` を必須チェックにし、マージ先の最新状態での成功を管理者にも要求しています。同じリポジトリ内の非Draft PRは、自動マージのworkflowで設定され、必須E2Eの成功後にマージコミットで取り込まれます。Draftはレビュー準備完了後に設定し、forkからのPRはメンテナーが対応します。

このE2EリポジトリのPRには、この自動マージ設定を適用していません。ここでの共通workflowはUI・API側から呼び出されます。
