---
description: 現在の変更を commit・push し、PR を作成する一連の流れを実行する
allowed-tools: Bash(git:*), Bash(gh:*), Bash(cat:*), Bash(ls:*), Bash(test:*), Bash(find:*), Read, Glob
argument-hint: [追加の指示があれば任意で]
---

## あなたのタスク

現在の作業ブランチの変更を、以下の流れで **commit → push → PR 作成** まで一気に処理してください。各ステップの結果は簡潔に報告しながら進めます。長いコマンド出力をそのまま貼り付けず、要点だけ伝えてください。

---

### ステップ 1: 現在の状態を確認

並列で以下を実行してください（依存関係がないので 1 メッセージ内でまとめて呼ぶ）。

- `git status --short` で変更ファイル一覧
- `git diff` でステージング前の変更
- `git diff --cached` でステージング済みの変更
- `git log -n 10 --oneline` で直近のコミットスタイル
- `git branch --show-current` で現在のブランチ名
- `git remote -v` でリモートを確認

**変更がまったくない場合**は「コミットすべき変更がありません」と報告してそこで終了してください。

---

### ステップ 2: コミットメッセージの作成と commit

- 既存コミットのスタイル（prefix の付け方、日本語 / 英語、Conventional Commits 形式かどうか）を踏襲してください。
- 変更内容を分析し、「なぜ」その変更を行ったかが伝わる簡潔なメッセージを 1〜2 文で書いてください。
- 機密情報を含むファイル（`.env`、認証情報、トークンを含む json 等）が紛れていないか確認してください。含まれていれば commit せずユーザーに警告してください。
- `git add` ではファイルを **明示的に指定** してください（`git add .` や `git add -A` は使わない）。
- コミットメッセージは HEREDOC で渡してください。
- Co-Authored-By 行は **付けない** でください（プロジェクト既存コミットに合わせる）。明示的に付けるよう指示された場合のみ追加します。

例:

```bash
git commit -m "$(cat <<'EOF'
feat: ヒーローセクションに音声入力を追加
EOF
)"
```

pre-commit hook で失敗した場合は、原因を修正してから **新しいコミット** を作り直してください（`--amend` や `--no-verify` は使わない）。

---

### ステップ 3: リモートへ push

- `git status -sb` や `git rev-parse --abbrev-ref --symbolic-full-name @{u}` で upstream を確認します。
- upstream が無ければ `git push -u origin <branch>` で push してください。
- upstream があれば `git push` で push してください。
- **main / master / develop など保護ブランチへ直接 push されそうな場合**は、push する前に必ずユーザーに確認してください。
- `--force` / `--force-with-lease` はユーザーから明示的に指示がない限り使わないでください。

---

### ステップ 4: PR の target branch を必ず確認

`AskUserQuestion` を使って、PR の base ブランチを **毎回必ず** 確認してください。

- リポジトリの慣習（例: `develop` がメイン作業ブランチなど）を踏まえ、推測した branch を先頭に「(推奨)」として提示します。
- 主要候補（`develop`、`main`、`master` のうち存在するもの）を選択肢に含めてください。
- 候補は `git branch -a` や `gh repo view --json defaultBranchRef` で確認できます。

---

### ステップ 5: PR テンプレートの確認

以下の場所に PR テンプレートが存在するかを **順に Glob で探索** してください。

- `.github/PULL_REQUEST_TEMPLATE.md`
- `.github/pull_request_template.md`
- `.github/PULL_REQUEST_TEMPLATE/*.md`（複数テンプレートがある場合は内容を見てユーザーに選ばせる）
- `docs/pull_request_template.md`
- `PULL_REQUEST_TEMPLATE.md`（リポジトリ直下）

**テンプレートが見つかった場合**：

- そのテンプレートの構造（見出し、項目、チェックボックスなど）を尊重して PR 本文を作成してください。
- 既存項目を勝手に削除せず、空欄部分を実際の変更内容で埋めてください。
- 言語はテンプレートの言語に合わせてください（日本語テンプレなら日本語、英語なら英語）。

**テンプレートが見つからなかった場合**：

以下の構成で **日本語の PR 本文** を作成してください。

```markdown
## 概要

<このブランチで何を、なぜ変更したのかを 2〜4 行で>

## 変更内容

- <主な変更点を箇条書きで>
- <ファイル単位ではなく機能・意図単位で>

## 動作確認

- [ ] <動作確認した内容、または確認すべき項目>

## 補足

<レビュアーが知っておくと良い背景・トレードオフ・残課題があれば。なければセクションごと省略可>
```

---

### ステップ 6: PR の作成

- **base branch との diff 全体** を踏まえて本文を作成してください。最新コミット 1 件だけを見て書かないこと。
  - `git log <base>..HEAD --oneline` および `git diff <base>...HEAD --stat` を確認します。
- タイトルは **70 文字以内** で、内容を端的に表すものにしてください。
  - 言語はリポジトリの過去 PR（`gh pr list --state all --limit 10`）に合わせるのが基本です。判断が付かなければ日本語で書いてください。
- 本文は HEREDOC で渡してください（改行や記号が崩れないように）。
- 以下の形で作成してください。

```bash
gh pr create \
  --base <target> \
  --title "<title>" \
  --body "$(cat <<'EOF'
<body>
EOF
)"
```

- 作成後は **PR の URL をユーザーに必ず伝えてください**。

---

### 注意事項（厳守）

- `git config` を絶対に変更しない。
- `git push --force` / `git reset --hard` / `git checkout --` などの破壊的操作はユーザーから明示的に指示がない限り使わない。
- `--no-verify` / `--no-gpg-sign` などのフック・署名 skip フラグはユーザーから明示的に指示がない限り使わない。pre-commit hook が失敗したら根本原因を直す。
- 既にコミット済みの履歴を `--amend` で書き換えない（新しいコミットを積む）。
- 機密ファイル（`.env`、秘密鍵、認証情報等）はコミットしない。万一ステージされていればユーザーに警告して止まる。

---

### 追加指示

$ARGUMENTS
