# blog-writing

Claude Code で技術ブログの記事を書くためのスキルです。構成の案から利用者に選んでもらい、書く前に一次資料で確かめ、分量の上限と下限を数え、Qiita には限定共有で送って表示の崩れを数えます。利用者の指摘は SKILL.md の「指摘の記録」に書き足して育てます。

手順はみのるんさんの記事「手書きをやめた途端、ブログが全部AI臭くなったあなたへ！」(https://qiita.com/minorun365/items/faa50b7662b86e1df29c) から取り入れました。

## 置き場所

このリポジトリの中身を `~/.claude/skills/blog-writing/` に置きます。SKILL.md はスクリプトをこの場所で呼びます。

## 一緒に使うスキル

本文は次の 2 つのスキルで書きます。どちらもほかの方が公開しているスキルで、このリポジトリには含みません。

- tsuzuri (https://github.com/MaryCache/tsuzuri): 要件定義書と設計書を決めてから、一文ずつ書く
- yomiyasu (https://github.com/nanaism/yomiyasu): 日本語の推敲と検査

## スクリプト

- `scripts/bounds.py`: 段落の文の数、表の数、本文の字数を数える。Python 3 だけで動く
- `scripts/qiita.py`: Qiita に限定共有で投稿・更新する。送る前に差分を表示し、`--send` を付けたときだけ送る。PyYAML が要る
- `scripts/r2_upload.py`: 原稿のローカル画像を Cloudflare R2 に上げる (qiita.py から呼ぶ)
- `scripts/layout.mjs`: 記事のページを headless Chrome で開き、崩れを数えてスクリーンショットを撮る。Node 22 以降と Chrome が要る

どれも `--selftest` で自己検査できます (layout.mjs を除く)。

## 資格情報

qiita.py と r2_upload.py は、`~/.env.claude-work` から `KEY=VALUE` の形の行を読みます。場所は環境変数 `BLOG_WRITING_ENV_FILE` で変えられます。使うキーは `QIITA_TOKEN`、`R2_ACCOUNT_ID`、`R2_ACCESS_KEY_ID`、`R2_SECRET_ACCESS_KEY`、`R2_BUCKET`、`R2_PUBLIC_BASE_URL` で、値は表示しません。

R2 に上げた画像の URL には`R2_PUBLIC_BASE_URL` のドメインが出ます。

## ライセンス

MIT
