# discord-vc-notify-bot

Discordのボイスチャンネル（VC）に最初の1人が入室したとき、指定したテキストチャンネルに通知を送るBotです。

通知から参加予定を投票でき、VCの参加者や通話状況も確認できます。

## 導入

[Botをサーバーに追加](https://discord.com/oauth2/authorize?client_id=1416675839575330838&permissions=216064&integration_type=0&scope=bot+applications.commands)

サーバーの管理者は、以下のコマンドで設定してください。

1. `/vcnotify channel [channel]` — 通知先を指定（省略すると実行したチャンネル）
2. `/vcnotify mention here` — 必要に応じてメンションを設定（初期設定はなし）
3. `/vcnotify test` — テスト通知を送信

## 機能

- 空のVCに最初の1人が入室したときに通知
- 参加予定の投票（15分以内、15分〜1時間後、1〜3時間後、3時間以上後）と取消
- VCの入退室に合わせた参加者の表示更新
- 全員が退出したときに通話時間と最終投票結果を表示し、投票を終了
- Botの入退室とAFKチャンネルを除外
- サーバーごとの通知先、メンション、除外VC、VCごとのクールダウンの設定（初期値60秒）

## コマンド

| コマンド | 権限 | 説明 |
| --- | --- | --- |
| `/vcnotify channel [channel]` | サーバー管理 | 通知先の設定 |
| `/vcnotify mention <mode> [role]` | サーバー管理 | メンションの設定（`none` / `here` / `everyone` / `role`） |
| `/vcnotify exclude <voice_channel>` | サーバー管理 | VCの除外・解除 |
| `/vcnotify cooldown <seconds>` | サーバー管理 | 同じVCで再通知するまでの間隔（0〜3600秒） |
| `/vcnotify toggle` | サーバー管理 | 通知の有効・無効を切り替え |
| `/vcnotify test` | サーバー管理 | テスト通知 |
| `/vcnotify status` | 全員 | 現在の設定を自分だけに表示 |

## 設定の保存（自分でホストする場合）

設定は通常、`CONFIG_PATH` で指定したJSONファイルに保存されます（既定値は `guild_settings.json`）。

Renderの無料プランでは再デプロイ時にローカルファイルが失われるため、GitHubの非公開リポジトリを保存先に指定できます。

1. 設定専用の非公開リポジトリを作成し、使用するブランチに `guild_settings.json` を作成して内容を `{}` にします。
2. そのリポジトリだけに Contents の Read and write 権限を持つトークンを作成します。
3. Renderの環境変数を設定します。

| 環境変数 | 値 |
| --- | --- |
| `CONFIG_GITHUB_REPO` | 所有者/非公開リポジトリ名 |
| `CONFIG_GITHUB_BRANCH` | 使用するブランチ（例：`main`、既定値：`bot-config`） |
| `CONFIG_GITHUB_TOKEN` | GitHubトークン |

Botは起動時に設定を読み込み、設定変更時に保存します。ファイルを読み込めない場合は起動時にエラーとなります。既に失われた設定は復元できないため、保存先の設定後に `/vcnotify channel` と `/vcnotify mention` を再実行してください。
