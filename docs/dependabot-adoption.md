# Dependabot導入指南：単体テスト → E2E → 自動マージ

作成日: 2026-12-06 JST。対象: `mergelog/connection-e2e-angular`（UI）、`mergelog/connection-e2e-python`（API）。

本書は導入手順と設定例です。この資料の追加では、Dependabot・テスト・workflow・GitHubのリポジトリ設定を変更していません。設定例は、後述する単体テストの整備後に適用してください。

## 1. 実現する動作

Dependabotがmain向けPRを作成すると、変更したリポジトリの単体テストを実行し、成功した場合だけ共通E2Eを実行します。両方が成功し、GitHubのマージ条件をすべて満たしたら自動マージします。PRへの追加push・rebaseでも検証し直します。

```text
Dependabot PR作成 / 更新
  └─ UI: Jestなどの単体テスト / API: pytestの単体テスト
       ├─ 失敗 → E2Eを実行せず、マージを止める
       └─ 成功 → 共通E2E（現在174件、4 workers）
                  ├─ 失敗・中断 → マージを止める
                  └─ 成功 → 必須チェック・その他の条件を満たしたら自動マージ
```

UIのPRでは「UIのPRマージ予定コミット + API main + E2E main」、APIのPRでは「UI main + APIのPRマージ予定コミット + E2E main」を検証します。別リポジトリで同時に開いている2つのPRを組み合わせる仕組みではありません。

本書の基本案は、更新のmajor/minor/patchを問わず、すべてのDependabot PRを同じ検証条件で自動マージする構成です。majorだけ人が判断する運用にする場合は、セクション6の追加条件を適用します。

## 2. 現状と追加するもの

以下のローカルコミットを確認して作成しました。GitHubの現在のSettings・組織ポリシー・secretの登録内容は本書作成時には再確認していません。

| 対象 | 確認したコミット | 現状 | 導入時の作業 |
| --- | --- | --- | --- |
| UI | `b14b967c8b9d8cb2e13eea54576d3e6ab58d00e1` | npm、package-lockあり。`test` script・Jest依存・Angularのtest targetなし | 単体テスト環境とテストを追加 |
| API | `ca508ced246aca45c78367f4ac9e4ca30891a0a2` | requirements.txtあり。APIリポジトリ内の単体テスト・pytest依存なし | pytest環境とテストを追加 |
| E2E | `6d15094d0164a33d0a09d8f085082c411b4d180c` | UI/APIから共通workflowを再利用。174ケース | 原則変更不要 |

UI/APIの `.github/workflows/e2e.yml` は既にPR作成・更新で起動します。`.github/workflows/auto-merge.yml` も既にあり、同一リポジトリ内の非Draft PRに `gh pr merge --auto --merge --match-head-commit` を設定します。Dependabot専用の別E2E基盤は不要です。

単体テストが未整備である点が、今回の構成で最も大きな追加作業です。E2E側がpytestで動いていても、それはAPI単体テストを実施したことにはなりません。

## 3. 単体テストを先に整備する

### UI

Jestを採用するなら、Angular 21・TypeScript・ESMに対応するJestとAngular用presetの組み合わせを選定し、設定と実際のテストをコミットします。現在のプロジェクトに `npm test` だけを追加しても動きません。Jestは必須ではなく、採用するランナーが決まったら以下のCIコマンドを合わせます。

- `npm run test:ci` で非watch実行できるようにする。Jestならscriptの例は `jest --ci --runInBand`。
- 検索条件・CSV処理・表示設定など、依存更新で壊れると困るロジックを実際に検証する。
- テスト0件を成功にする `--passWithNoTests` は使わない。
- `npm ci` → `npm run test:ci` → `npm run build` がローカルで成功することを確認する。
- `package.json` と `package-lock.json` を同時に更新する。単体テストは原則として実API/DBに依存させない。

### API

API内に `tests/unit/` を作り、入力検証・ドメイン処理・例外処理などをpytestで検証します。HTTP層を検証する場合はDBや外部HTTPへの依存を差し替えます。実DBが必要なテストは単体テストと区別し、専用の準備・後片付けを設計します。

- 新しく `requirements-dev.txt` を作り、`-r requirements.txt` と、選定・検証した固定バージョンのpytestおよび必要なテスト依存を記載する。
- `python -m pip install -r requirements-dev.txt` → `python -m pytest tests/unit -q --strict-markers` が成功することを確認する。
- テスト0件の終了コード5を握りつぶさない。`|| true` や `continue-on-error: true` を設定しない。
- 新しいdev依存ファイルもDependabotの更新結果に含まれることを初回PRで確認する。

## 4. 既存E2E workflowに単体テストの依存関係を加える

別workflowの完了を監視する仕組みを増やさず、UI/APIそれぞれの既存 `.github/workflows/e2e.yml` に `unit` ジョブを追加し、既存の `e2e` ジョブに `needs: unit` を付けます。

既存の `on`、`workflow_dispatch` の全inputs、`permissions: contents: read`、`concurrency`、`e2e` の全with/secretは維持します。以下は **jobs配下へ反映する断片** です。ファイル全体を置き換える例ではありません。

### UIのunitジョブ

```yaml
jobs:
  unit:
    name: ui-unit
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@v6
        with:
          ref: ${{ inputs.ui_ref || github.sha }}
          persist-credentials: false
      - uses: actions/setup-node@v6
        with:
          node-version: '22'
          cache: npm
          cache-dependency-path: package-lock.json
      - run: npm ci
      - run: npm run test:ci
      - run: npm run build
  e2e:
    needs: unit
    # ここから下は既存のuses / with / secretsを維持する
    uses: mergelog/connection-e2e-test/.github/workflows/e2e.yml@main
    # with: ...
    # secrets: ...
```

### APIのunitジョブ

```yaml
jobs:
  unit:
    name: api-unit
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@v6
        with:
          ref: ${{ inputs.api_ref || github.sha }}
          persist-credentials: false
      - uses: actions/setup-python@v6
        with:
          python-version: '3.11'
          cache: pip
          cache-dependency-path: |
            requirements.txt
            requirements-dev.txt
      - run: python -m pip install -r requirements-dev.txt
      - run: python -m pytest tests/unit -q --strict-markers
  e2e:
    needs: unit
    # ここから下は既存のuses / with / secretsを維持する
    uses: mergelog/connection-e2e-test/.github/workflows/e2e.yml@main
    # with: ...
    # secrets: ...
```

PR実行の `github.sha` はmainへ仮マージしたコミットです。単体テストとE2Eの起動元refを揃えています。手動実行で `ui_ref` / `api_ref` を指定した場合も、単体テストが同じ対象を取得します。

`needs` による順序付けとは別に、セクション6で **unitとE2Eの両方** を必須チェックにします。unit失敗でE2Eがskipになった場合、E2Eだけを必須にすると意図したマージ制約になりません。pathsやDependabot判定でテストを省略しないでください。

UIのbuildは共通E2E側でも実行するため、例では重複します。単体テストジョブでbuildまで早期検出する構成です。依存導入やbuild成果物をジョブ間で再利用する変更は本導入には含めません。

## 5. Dependabot設定とsecret

### 設定ファイル

UIの `.github/dependabot.yml` に以下を配置します。

```yaml
version: 2
updates:
  - package-ecosystem: npm
    directory: /
    schedule:
      interval: weekly
      day: monday
      time: '09:00'
      timezone: Asia/Tokyo
    open-pull-requests-limit: 3
    groups:
      angular:
        patterns:
          - '@angular/*'
```

APIの `.github/dependabot.yml` は以下です。

```yaml
version: 2
updates:
  - package-ecosystem: pip
    directory: /
    schedule:
      interval: weekly
      day: monday
      time: '09:30'
      timezone: Asia/Tokyo
    open-pull-requests-limit: 3
```

まずアプリの依存関係を対象にします。UIのAngularパッケージは関連更新を1つのPRにまとめます。グループ化されたPRでは複数依存をまとめて検証・マージします。GitHub Actions自体の更新も対象にする場合は、各リポジトリに別の `package-ecosystem: github-actions` エントリーを追加します。

これらは定期的なversion updateの設定です。脆弱性に応じたsecurity updateも必要なら、SettingsのDependabot alerts / security updatesを別途確認・有効化します。上のPR数制限はversion update用で、security updateの同時PR数を制限するものではありません。設定の仕様は[Dependabot options reference](https://docs.github.com/en/code-security/reference/supply-chain-security/dependabot-options-reference)を参照してください。

### 別リポジトリのcheckout

共通E2Eは3リポジトリをcheckoutし、`secrets.REPOS_READ_TOKEN || github.token` を使います。非公開の別リポジトリを取得する場合、起動元だけを読める `GITHUB_TOKEN` では不足します。

Dependabot起動のworkflowが参照するのは **Dependabot secrets** です。通常のActions secretsに値があっても、自動では使われません。UI/APIそれぞれのSettings → Secrets and variables → Dependabotに、同名の `REPOS_READ_TOKEN` を登録するか、組織secretの対象リポジトリに両方を含めます。

トークンは対象3リポジトリのContents読み取りに絞ります。既存の呼び出し元は同名secretを共通workflowへ明示的に渡すため、名前を揃えれば呼び出し形式を変える必要はありません。全リポジトリを認証なしで取得できる場合は追加tokenは不要です。非公開共通workflowの利用許可はSettings → Actions側でも確認します。

この読み取りtokenは自動マージ用には使いません。テスト対象の依存コードを実行するジョブに書き込みtokenを追加しないでください。[Dependabot起動時の権限とsecret](https://docs.github.com/en/code-security/reference/supply-chain-security/dependabot-on-actions)が仕様の根拠です。

## 6. 自動マージを「全検証成功」に結び付ける

### GitHub Settings

UI/APIそれぞれで、既存の設定を確認して不足分を追加します。既存の保護設定を丸ごと置き換えないでください。

1. Settings → Generalで **Allow auto-merge** とmerge commit方式を許可する。
2. mainのbranch protectionまたはrulesetでPR経由の変更を要求する。
3. 必須チェックにUIでは `ui-unit` と既存の `e2e / e2e`、APIでは `api-unit` と既存の `e2e / e2e` を設定する。名前は実際のPR実行結果を見て選択し、可能なら発行元もGitHub Actionsに限定する。
4. **Require branches to be up to date before merging** を維持する。管理者・自動化を含め、検証を迂回するマージ権限を与えない。
5. 人の承認を必須にしている場合、検証成功だけではマージされない。無人運用との整合を決める。組織が承認を要求するならその条件を維持し、必要な承認が揃うまで待たせる。

GitHubではskipped/neutralのチェックも必須チェックを満たし得ます。unit自体を条件付きskipにせず、失敗を成功へ変換しない設計が必要です。[保護ブランチの仕様](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)を参照してください。

### 既存auto-merge workflowを流用する

現在のUI/APIの `.github/workflows/auto-merge.yml` は、既に次の権限とコマンドを持っています。

```yaml
permissions:
  contents: write
  pull-requests: write
```

```bash
gh pr merge "$PR_NUMBER" --auto --merge --match-head-commit "$PR_HEAD_SHA"
```

`--auto` はマージ条件が揃ったときのマージを予約します。**予約ジョブの成功は、テスト成功の証明ではありません。** 最後に止めるのはmainの必須チェックです。`--admin` で迂回しないでください。

Dependabotの `GITHUB_TOKEN` は既定では読み取り専用ですが、[GitHub公式の自動化例](https://docs.github.com/en/code-security/tutorials/secure-your-dependencies/automate-dependabot-with-actions)では `pull_request` と明示的な書き込みpermissionsを使っています。既存workflowはこの形式なので、Dependabotには必ず別tokenや `pull_request_target` が必要、と決めつけずに、まず実際のPRで既存設定を検証します。組織ポリシーで拒否された場合は、その制約に合わせて対応を決めます。

既存workflowは同一リポジトリの通常PRも自動マージ対象にしています。その動作を保つ基本案では、Dependabotのために条件変更する必要はありません。Dependabotだけに限定する運用へ変更する場合は、既存の非Draft・同一リポジトリ条件に以下を追加します。

```yaml
github.event.pull_request.user.login == 'dependabot[bot]'
```

major更新を手動にする場合は、`dependabot/fetch-metadata` の更新種別を確認して自動マージ予約を絞ります。その際、既存の「同一リポジトリ全PRを予約するジョブ」がDependabotにも予約してしまわないよう除外し、bot用の条件を一か所に集約します。metadata Actionは検証したコミットSHAへ固定します。PRタイトル・ラベルだけで更新種別を判定しないでください。

### マージ後のmain検証

既存のmain push用E2Eが自動マージ後にも起動するか、初回導入時に確認します。`GITHUB_TOKEN` による操作は後続workflowの起動を抑止する場合があり、**PR検証の成功とマージ後の検証は別の確認事項**です。

マージ後の実行が起動しない場合、まず既存の `workflow_dispatch` でUI/API/E2Eのrefを明示して検証します。継続して自動実行する必要があるなら、マージ専用ジョブに限って適切なGitHub App tokenを使うか、明示的なdispatchを設計します。E2Eジョブへ書き込み権限を渡す方法は採用しません。[GITHUB_TOKENのイベント起動制約](https://docs.github.com/en/actions/concepts/security/github_token)を参照してください。

## 7. 導入順序と受け入れ確認

1. UI/APIに単体テストを追加し、人のPRで実行コマンドが成立することを確認する。
2. 既存E2E workflowにunitと `needs: unit` を追加する。PR・手動実行の両方で検証対象refが一致することを確認する。
3. GitHub SettingsでunitとE2Eの両方を必須にする。既存のE2E保護を外さない。
4. 必要なDependabot secretを準備する。
5. Dependabot設定をmainへ反映し、実際のDependabot PRで以下を確認する。bot固有の権限・secretは人のPRだけでは確認できない。

| 確認条件 | 期待結果 |
| --- | --- |
| 正常なUI依存更新 | ui-unit → 全件E2E → 自動マージ |
| 正常なAPI依存更新 | api-unit → 全件E2E → 自動マージ |
| 単体テストを意図的に失敗させた検証用PR | unit失敗、E2Eはskip、マージ不可 |
| 単体テスト成功・E2Eを意図的に失敗させた検証用PR | E2E失敗、マージ不可 |
| PRの追加push / rebase | 新しいコミットのチェックが必要、古い成功だけでマージされない |
| テスト0件・依存導入失敗・キャンセル | 成功扱いにせず、マージ不可 |
| mainが先に更新された | 最新mainへの追従と再検証が必要 |
| Dependabotの3リポジトリcheckout | secret不足やアクセス拒否がない |
| 自動マージ後 | mainの検証起動有無と実際の検証SHAを確認 |

故障を入れる検証用PRはDraftにしてからauto-mergeを無効化し、検証中もDraftを維持します。予約解除だけでは追加pushで既存workflowが予約し直すためです。検証後はマージせず閉じます。通常PRとbot PRでsecretの扱いが異なるため、正常系は実際のbot PRを使います。E2E成果物では174件成功・3ソースのSHA・cleanup結果を確認し、単にworkflowがgreenだったことと区別します。ケースを追加した場合は期待件数も更新します。

## 8. 運用と停止方法

- unit失敗ならそのリポジトリのログ、E2E失敗なら既存artifactの `pytest.log`・trace・`versions.json`・`timings.json` を確認する。通るまで無条件に再実行しない。
- 同じPRの古い実行は既存concurrency設定でキャンセルされる。別PR同士は並行実行され得るため、Actions消費時間はversion updateのPR数制限などで調整する。
- UI/APIのmainは独立して進むため、互いの同時PRの組み合わせまでPR検証が保証するわけではない。連動更新は人がrefを揃えて確認する。
- 個別PRを止める場合はauto-mergeを無効化する。Dependabotの設定ファイルを消すだけでは、開いているPRのマージ予約は解除されない。
- 全体を止める場合はauto-merge予約workflowを停止し、既存PRの予約も解除する。必須チェックは維持する。定期version updateの新規PRを止めるには `open-pull-requests-limit: 0` を使えるが、security updateの停止とは別である。

本書の設定例は導入案であり、実際のDependabot PRでの実行・自動マージを検証済みという記録ではありません。
