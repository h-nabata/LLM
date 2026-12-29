# 手元のモデルで測定する

この配布版はローカルで起動したChat Completions互換のHTTPサーバーを利用します。オフラインで再採点するだけならこの準備は不要です。以下はLinuxのシェル例です。

## クライアント

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
cp -n servers.example.json servers.json
```

[設定例](servers.example.json)をコピーした `servers.json` を編集します。`base_url` はループバックの `/v1` まで、`model` は各サーバーの公開モデル名です。`key_env` には認証情報を入れる環境変数の名前を記載します。認証が不要ならその変数を未設定にします。設定ファイルと実行記録はGitの除外対象です。

各サーバーは `POST /v1/chat/completions` のストリーミング、使用量の返却、終端の `[DONE]` に対応している必要があります。seed、max_tokens、reasoning_effort、Qwen4のchat_template_kwargs、Museのtop_kやmin_pなどの対応状況を確認してください。モデル設定の省略や未対応パラメーターの自動除去は行いません。

## 参照環境

元の測定はIntel Arc Pro B70を2枚使用し、1サーバー1スロット、TP=1、DFlash-2有効、プレフィックスキャッシュ無効で実施しています。単独測定時は対象モデルのみを起動しています。

|項目|Q|M|
|---|---|---|
|モデル|Qwen4-35B-A3B|Muse Glimmer 1.5 30B|
|文脈長|34,816|147,456|
|温度|0|1|
|KV|bf16|int4|
|推論エンジン|B-Line|B-Line|

[参照設定](reference/models.json)にエンジンのコミット、各重みの識別子とリビジョン、生成条件、起動引数を記録しています。重み、推論エンジン、ドライバーは含めていません。必要に応じて各モデルと互換性のある版を別途用意してください。元のMuseの計測にはカウンターを追加したビルドを使いました。

## B-Lineの起動例

既に動いている互換サーバーを使う場合はこの手順を省けます。B-Lineを使う場合、対応するドライバーと実行環境を準備し、実行ファイルと重みのディレクトリを手元のパスに置き換えます。GPUの番号は各環境で確認します。以下の `--show` はコマンドと環境変数を表示するだけです。確認したら `--show` を外し、別々のターミナルで起動します。

```bash
python3 -B serve.py Q --device 0 --exe ./bin/qwen-server \
  --model-dir ./weights/Q/int4 --draft-dir ./weights/Q/DFlash2 --show

python3 -B serve.py M --device 1 --exe ./bin/muse-server \
  --model-dir ./weights/M/W4-g32 --draft-dir ./weights/M/DBlaze-P8 \
  --qat-dir ./weights/M/QAT-g256 --qsa-dir ./weights/M/KVQSA-13Global --show
```

`--port` を変更する場合は接続設定も合わせてください。認証を利用する場合はリポジトリ外のファイルを `--key-file` で指定し、クライアント側にも対応する環境変数を設定してください。出力されるコマンドには手元のパスが含まれるため、そのまま公開しないでください。

## 再開と比較の範囲

同じ条件で同じコマンドを再実行すると、確定済みの行を再利用します。出力先ごとに1プロセスで実行してください。構成、モデル、問題、指示、コードを変更した場合は `--output` で別のフォルダーに記録してください。モデルが同じ名前でも、バックエンドの設定や重みの変更は自動検出できません。

配布ランナーの対象は、出題、配信、役割分担、合意や失効の規則、採点です。GPUの排他制御、起動切替、暖機、ハードウェアカウンターの取得は測定者が別途管理します。元実験のハードウェア監視用プロセスや生ログは配布していません。所要時間を比較するときは、同じサーバー条件で負荷を揃え、ウォームアップ、GPU配置、バックエンドの版、並行処理数を記録してください。

## 第4回の委譲と取消

別サーバーのQwen4は `python3 -B serve.py Q2 --device 1 --exe ./bin/qwen-server --model-dir ./weights/Q/int4 --draft-dir ./weights/Q/DFlash2 --show` で起動条件を確認できます。2枚で試す場合は2枚目を使うMとQ2の割り当てを切り替えます。

委譲には `tools` とストリーミングの `tool_calls` が必要です。モデルが使える関数は分析担当に要点を渡す `delegate` だけです。割り込みは独立した非同期HTTP要求で投入します。取消は旧版の応答を無効にし、クライアント側の処理を中止します。

取消時は対象サーバーの `/metrics` で実行中・待機中の件数を照合し、双方が0になった後に5秒観測します。対応カウンターが得られない場合は `observed=false` になり、取消成功には数えません。サーバー側での実際の計算停止をこのフラグだけで判断しないでください。
