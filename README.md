# drgis-workflows

災害復興GISデータアーカイブの全データセットリポジトリで共通に使う、検証・配布ファイル生成・リリースの仕組みです。

## 構成

| パス | 役割 |
|---|---|
| `.github/workflows/dataset.yml` | 再利用ワークフロー。データセットリポジトリから呼び出す |
| `action.yml` | 複合アクション。Python の準備と drgis.py の実行をまとめたもの |
| `scripts/drgis.py` | 検証（validate）、配布ファイル生成（build）、CITATION.cff と .zenodo.json の生成（meta） |
| `schema/metadata.schema.json` | metadata.yml の必須項目と書式 |

## 動き

- push / プルリクエスト：metadata.yml とデータを検証し、配布ファイルを試しに生成する
- リリース公開時：タグと version の一致を確認し、GeoPackage と GeoJSON（表データがあれば CSV も）をリリースに添付する。`SITE_DISPATCH_TOKEN` があれば dr_gis サイトに再ビルドを通知する

## 表データ（CSV）

metadata.yml の `tables` に書いた CSV（UTF-8）も検証・配布します。列ごとに型（string / integer / number / date / url / boolean）と説明を書き、`key` で一意の列、`lat_column` / `lon_column` で緯度経度の列を指定できます。配布時は GeoPackage に非空間テーブルとして入り、Excel で開ける BOM 付き UTF-8 の CSV もリリースに添付されます。

## バージョン管理

データセット側は `@v1` タグで参照します（v1 タグを作るまでは暫定で `@main`）。

## 非公開のまま使う設定

このリポジトリの Settings → Actions → General → Access で「Accessible from repositories in the 'masumura-lab' organization」を選んで保存します。これで Org 内の非公開リポジトリから、再利用ワークフロー（dataset.yml）とアクション（action.yml）を呼び出せます。トークンの設定は不要です。互換性を壊さない修正は `v1` タグを付け直すだけで全リポジトリに反映されます。

## 手元での実行

```bash
pip install -r requirements.txt
cd ../drgis-kanto1923-landreadjustment
python ../drgis-workflows/scripts/drgis.py validate
python ../drgis-workflows/scripts/drgis.py meta
python ../drgis-workflows/scripts/drgis.py build
```
