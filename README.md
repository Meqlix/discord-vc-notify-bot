# discord-vc-notify-bot

ボイスチャンネル（VC）に最初の1人が入室したときに、指定したテキストチャンネルへ参加可否の投票ボタン付き通知を送信する **複数サーバー対応** Discord Bot です。

## 主な機能

- **複数サーバー & 複数VC 完全対応**: サーバー別・VC別に投票状態や通話セッションを分離して管理します。他のサーバーの通知や投票が混ざることはありません。
- **リアルタイム参加者更新**: VCへの入退室に合わせて、通知メッセージ内の「現在の参加者」を自動更新します。
- **通話終了の自動反映**: VCから全員（Bot除く）が退出すると、通知Embedを通話終了表示（通話時間・最終投票結果つき）に更新し、ボタンを無効化します。
- **誤爆防止機能**:
  - Botの入退室は無視
  - AFKチャンネルは自動除外
  - VCごとのクールダウン（デフォルト60秒、0〜3600秒で設定可能）
  - サーバーごとの除外VCリスト
- **柔軟なメンション設定**: 初期設定は誤通知防止のため `none`（メンションなし）。`/vcnotify mention` で `@here` / `@everyone` / 指定ロール に変更できます。
- **投票ボタン & 取消**: 4段階の時間選択に加え、「✖ 取消」ボタンで投票を取り消せます。

## スラッシュコマンド一覧

| コマンド | 権限 | 説明 |
| --- | --- | --- |
| `/vcnotify channel <channel>` | サーバー管理 | 通知先のテキストチャンネルを設定します |
| `/vcnotify mention <mode> [role]` | サーバー管理 | 通知時のメンション方式（`none` / `here` / `everyone` / `role`）を設定します |
| `/vcnotify exclude <voice_channel>` | サーバー管理 | 指定したVCを通知対象から除外／解除します |
| `/vcnotify cooldown <seconds>` | サーバー管理 | 同一VCの連続通知クールダウン秒数（0〜3600）を設定します |
| `/vcnotify toggle` | サーバー管理 | そのサーバーでの通知を有効／無効に切り替えます |
| `/vcnotify test` | サーバー管理 | 現在の設定でテスト通知を送信します |
| `/vcnotify status` | 全員 | 現在のサーバー設定を自分だけに見えるメッセージで確認します |

## Discord Developer Portal の設定手順

1. [Discord Developer Portal](https://discord.com/developers/applications) でアプリを作成し、**Bot** を追加します。
2. **Bot** タブで **Privileged Gateway Intents** の **SERVER MEMBERS INTENT** を **ON** にします。
3. **Reset Token** からトークンを取得します（`DISCORD_TOKEN` として使用）。
4. **OAuth2 > URL Generator** で以下を選択し、生成されたURLからサーバーに招待します。
   - **Scopes**: `bot`, `applications.commands`
   - **Bot Permissions**: `View Channels`, `Send Messages`, `Embed Links`, `Read Message History`, `Mention Everyone`（`@here`/`@everyone` を使う場合）

## Render（無料枠）でのデプロイ手順

1. このリポジトリを GitHub にプッシュした状態で、[Render](https://render.com/) にログインします。
2. **New > Web Service**（または **Blueprint** で `render.yaml` を利用）でリポジトリを接続します。
3. 以下の設定を確認します。
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `python bot.py`
   - **Environment Variable**: `DISCORD_TOKEN` に Bot のトークンを設定
4. **スリープ防止設定**:
   - Render 無料枠は15分アクセスがないとスリープします。
   - [UptimeRobot](https://uptimerobot.com/) や [cron-job.org](https://cron-job.org/)（無料）で、Render の URL（`/` または `/health`）へ **5〜10分おき** にアクセスするモニターを設定してください。

> **無料枠での注意点**
> - Render の無料プランはディスクが永続化されないため、サービスの再デプロイや再起動時に `guild_settings.json`（各サーバーの設定）と進行中の投票状態はリセットされます。
> - 設定を永続化したい場合は、Render の有料 Disk や外部データベース（Supabase / Upstash Redis 等）の利用をご検討ください。
> - 1つの Bot サービスで複数サーバーを同時に管理できるため、サーバー数が増えても Render の無料枠（月750時間・1サービス）内で運用できます（100サーバーを超える場合のみ Discord 側の認証が必要です）。

## ローカルでの起動方法

```bash
pip install -r requirements.txt
cp .env.example .env
# .env の DISCORD_TOKEN を自分のトークンに書き換える
python bot.py
```

PowerShell の場合:

```powershell
pip install -r requirements.txt
Copy-Item .env.example .env
# .env の DISCORD_TOKEN を編集
python bot.py
```

## テスト実行

```bash
python -m unittest discover -s tests -v
```
