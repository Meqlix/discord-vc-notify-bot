# discord-vc-notify-bot

ボイスチャンネル（VC）に最初の1人が入室したときに、指定したテキストチャンネルへ参加可否の投票ボタン付き通知を自動送信する Discord Bot です。

## 🚀 サーバーに招待する

以下のリンクをクリックして、導入したい Discord サーバーに Bot を追加するだけで使えます。

**[➕ Botをサーバーに招待する](https://discord.com/oauth2/authorize?client_id=1416675839575330838&permissions=216064&integration_type=0&scope=bot+applications.commands)**

## ✨ 主な機能

- **VC入室の自動通知**: 空のVCに最初の1人が入室したときだけ、指定したテキストチャンネルへ通知を送ります。
- **投票ボタン & 取消**: 通知メッセージのボタンから「① 今すぐ(15分以内)」「② 15分〜1時間後」「③ 1〜3時間後」「④ 3時間以上後」を選べます。「✖ 取消」ボタンで投票を取り消すことも可能です。
- **リアルタイム参加者更新**: VCへの入退室に合わせて、通知メッセージ内の「現在の参加者」を自動で更新します。
- **通話終了の自動反映**: VCから全員（Bot除く）が退出すると、通知を通話終了表示（通話時間・最終投票結果つき）に更新し、ボタンを無効化します。
- **誤爆防止機能**:
  - Botの入退室は無視
  - AFKチャンネルは自動除外
  - VCごとの連続通知クールダウン（初期設定60秒、0〜3600秒で変更可能）
  - サーバーごとの除外VCリスト
- **柔軟なメンション設定**: 初期設定は誤通知防止のため `none`（メンションなし）。`/vcnotify mention` で `@here` / `@everyone` / 指定ロール に変更できます。

## 📖 かんたん使い方

### 1. サーバーに Bot を追加する
上記の **[招待リンク](https://discord.com/oauth2/authorize?client_id=1416675839575330838&permissions=216064&integration_type=0&scope=bot+applications.commands)** から、自分のサーバーに Bot を招待します。

### 2. 初期設定をする（サーバー管理者）
サーバー内のテキストチャンネルで以下のコマンドを実行します。

1. `/vcnotify channel [channel]` — 通知を送るチャンネルを指定（省略するとコマンドを実行したチャンネルを自動選択）
2. `/vcnotify mention here` — 必要に応じてメンション方式を設定（`none` / `here` / `everyone` / `role`）
3. `/vcnotify test` — テスト通知が届けば準備完了！

設定は通常 `CONFIG_PATH`（未指定時は `guild_settings.json`）の JSON ファイルに保存されます。Render 無料プランでは再デプロイ後にこのファイルが失われます。永続化する場合は、設定専用の**非公開** GitHub リポジトリを用意し、指定ブランチに `guild_settings.json` を `{}` で作成してください。Render の環境変数には `CONFIG_GITHUB_REPO=所有者/非公開リポジトリ名`、`CONFIG_GITHUB_BRANCH=main`、`CONFIG_GITHUB_TOKEN=トークン` を設定します。トークンは設定用リポジトリだけを選び、Contents の Read and write 権限を付与します。Bot は設定ファイルを起動時に読み込み、設定変更時に更新します。ファイルを読めない場合は設定なしで起動せず、エラーにします。`CONFIG_GITHUB_BRANCH` の既定値は `bot-config` です。既に失われた設定は復元できないため、設定後に `/vcnotify channel` と `/vcnotify mention` を再実行してください。

### 3. 普段の使い方（全員）
- 誰かが **空のVCに1人目で入室** すると、自動で「📞 通話はじまったよ！」の通知が届きます。
- 通知を見た人はボタンでいつ来れるか投票できます。
- 全員がVCから退出すると、自動で「📴 通話が終了しました」に更新されます。

## 🛠️ スラッシュコマンド一覧

| コマンド | 権限 | 説明 |
| --- | --- | --- |
| `/vcnotify channel [channel]` | サーバー管理 | 通知先のテキストチャンネルを設定します（省略時は実行したチャンネルを自動選択） |
| `/vcnotify mention <mode> [role]` | サーバー管理 | 通知時のメンション方式（`none` / `here` / `everyone` / `role`）を設定します |
| `/vcnotify exclude <voice_channel>` | サーバー管理 | 指定したVCを通知対象から除外／解除します |
| `/vcnotify cooldown <seconds>` | サーバー管理 | 同一VCの連続通知クールダウン秒数（0〜3600）を設定します |
| `/vcnotify toggle` | サーバー管理 | このサーバーでの通知を有効／無効に切り替えます |
| `/vcnotify test` | サーバー管理 | 現在の設定でテスト通知を送信します |
| `/vcnotify status` | 全員 | 現在のサーバー設定を自分だけに見えるメッセージで確認します |

