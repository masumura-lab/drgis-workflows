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
- 自動リリース（任意）：呼び出し側で `with: auto_release: true` を指定すると、main への push（PR のマージ）のたびに metadata.yml の `version` を確認し、`v{version}` のタグがまだなければタグとリリースを作って配布ファイルを添付する。リリースノートは CHANGELOG.md の該当版の項目。Zenodo 連携をしていれば新しい版も自動で登録される。version を上げない PR（説明の修正など）ではリリースされない。既定は false（未公開のデータセットが意図せず公開されないように）

## 表データ（CSV）

metadata.yml の `tables` に書いた CSV（UTF-8）も検証・配布します。列ごとに型（string / integer / number / date / url / boolean）と説明を書き、`key` で一意の列、`lat_column` / `lon_column` で緯度経度の列を指定できます。配布時は GeoPackage に非空間テーブルとして入り、Excel で開ける BOM 付き UTF-8 の CSV もリリースに添付されます。

## 派生ファイルの作り直し（scripts/derive.py）

原本の CSV から GeoJSON や集計 CSV を作るデータセット（仮設住宅・仮設施設など、更新が続くもの）は、リポジトリに `scripts/derive.py` を置きます。

- `python scripts/derive.py`：派生ファイルを書き出す
- `python scripts/derive.py --check`：派生ファイルが CSV と一致するか確かめる（一致しなければ終了コード 1）

同じリポジトリのブランチからのプルリクエストでは、ワークフローの `derive` ジョブが `derive.py` を実行し、変わったファイルを PR のブランチにコミットしてから検証します。[地図エディタ（drgis-editor）](https://github.com/masumura-lab/drgis-editor)は CSV だけを書き換えるので、GeoJSON・集計はこれで揃います。push とフォークからの PR では `--check` だけを行います。追加のパッケージが要る場合は `scripts/requirements.txt` に書きます。
このコミットには `[skip ci]` を付けて新しいワークフローを起動させず、作り直した版の検証は同じ実行の `validate` ジョブで行います。

## バージョン管理

データセット側は `@v1` タグで参照します（v1 タグを作るまでは暫定で `@main`）。

## 公開について

このリポジトリは公開です。GitHub では非公開リポジトリのワークフローやアクションを公開リポジトリから呼び出せないため、公開のデータセットリポジトリから使えるよう公開にしています。検証スクリプトとスキーマのみで、秘密情報は含みません（`SITE_DISPATCH_TOKEN` は各データセット側のシークレットです）。互換性を壊さない修正は `v1` タグを付け直すだけで全リポジトリに反映されます。

## 手元での実行

```bash
pip install -r requirements.txt
cd ../drgis-1923-great-kanto-eq-landreadjustment
python ../drgis-workflows/scripts/drgis.py validate
python ../drgis-workflows/scripts/drgis.py meta
python ../drgis-workflows/scripts/drgis.py build
```
