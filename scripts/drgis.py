#!/usr/bin/env python3
"""災害復興GISデータアーカイブ 共通ツール

データセットリポジトリのルートで実行する。

    python drgis.py validate          # metadata.yml とデータの検証
    python drgis.py build             # dist/ に配布ファイル（GPKG / GeoJSON）を生成
    python drgis.py meta              # CITATION.cff・.zenodo.json・README の説明欄を metadata.yml から生成
    python drgis.py meta --check      # 生成済みファイルが最新か確認（CI用）
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio
import yaml
from jsonschema import Draft202012Validator

HERE = Path(__file__).resolve().parent
SCHEMA_PATH = HERE.parent / "schema" / "metadata.schema.json"
ZENODO_COMMUNITY = "drgis-archive"  # Zenodoコミュニティ作成後に確定させる
SITE_BASE = "https://masumura-lab.jp/dr_gis/datasets"


def load_metadata(root: Path) -> dict:
    with open(root / "metadata.yml", encoding="utf-8") as f:
        return yaml.safe_load(f)


# ---------------------------------------------------------------- validate
def validate(root: Path) -> int:
    errors: list[str] = []
    warnings: list[str] = []
    md = load_metadata(root)

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    for e in sorted(Draft202012Validator(schema).iter_errors(md), key=str):
        loc = "/".join(str(p) for p in e.absolute_path) or "(root)"
        errors.append(f"metadata.yml {loc}: {e.message}")
    if errors:
        return report(errors, warnings)

    if not md["id"].startswith(f"drgis-{md['event']}-"):
        errors.append(f"id {md['id']} が event {md['event']} と一致しません（drgis-{md['event']}-テーマ の形にしてください）")
    if root.name != md["id"]:
        warnings.append(f"リポジトリ名 {root.name} と metadata の id {md['id']} が一致しません")

    documented = {a["name"] for a in md.get("attributes", [])}
    for spec in md["files"]:
        path = root / spec["path"]
        if not path.exists():
            errors.append(f"{spec['path']}: ファイルがありません")
            continue
        gdf = gpd.read_file(path)
        label = spec["path"]
        if len(gdf) == 0:
            errors.append(f"{label}: 地物が0件です")
        if gdf.crs is None:
            errors.append(f"{label}: 座標系が設定されていません")
        elif gdf.crs.to_epsg() != md["crs"]:
            warnings.append(f"{label}: 座標系 EPSG:{gdf.crs.to_epsg()} が metadata の crs {md['crs']} と異なります")
        invalid = (~gdf.geometry.is_valid).sum()
        if invalid:
            errors.append(f"{label}: 不正なジオメトリが {invalid} 件あります（make_valid で修正してください）")
        empty = gdf.geometry.is_empty.sum() + gdf.geometry.isna().sum()
        if empty:
            errors.append(f"{label}: 空のジオメトリが {empty} 件あります")
        gtypes = set(gdf.geom_type.dropna().unique())
        expected = spec.get("geometry_type")
        if expected and not gtypes <= {expected, "Multi" + expected}:
            errors.append(f"{label}: ジオメトリ型が {sorted(gtypes)} です（metadata では {expected}）")
        cols = set(gdf.columns) - {"geometry"}
        if missing := sorted(cols - documented):
            errors.append(f"{label}: metadata の attributes に説明がない列: {missing}")
        if unused := sorted(documented - cols):
            warnings.append(f"{label}: metadata にあるがデータにない列: {unused}")
        print(f"OK {label}: {len(gdf)} 件, CRS={gdf.crs.to_string() if gdf.crs else None}, 型={sorted(gtypes)}")

    for spec in md.get("tables", []):
        validate_table(root, spec, errors, warnings)

    return report(errors, warnings)


DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def check_value(value: str, kind: str) -> bool:
    if value == "":
        return True
    try:
        if kind == "integer":
            int(value)
        elif kind == "number":
            float(value)
        elif kind == "date":
            return bool(DATE_RE.match(value))
        elif kind == "url":
            return value.startswith(("https://", "http://"))
        elif kind == "boolean":
            return value.lower() in {"true", "false", "1", "0"}
    except ValueError:
        return False
    return True


def read_table(path: Path) -> pd.DataFrame:
    """CSV を文字列のまま読む（UTF-8。BOM 付きも可）"""
    return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")


def validate_table(root: Path, spec: dict, errors: list[str], warnings: list[str]) -> None:
    label = spec["path"]
    path = root / label
    if not path.exists():
        errors.append(f"{label}: ファイルがありません")
        return
    raw = path.read_bytes()
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError as e:
        errors.append(f"{label}: UTF-8 として読めません（{e}）")
        return
    df = read_table(path)
    if len(df) == 0:
        errors.append(f"{label}: 行が0件です")
    cols = list(df.columns)
    documented = [c["name"] for c in spec["columns"]]
    if missing := [c for c in cols if c not in documented]:
        errors.append(f"{label}: columns に説明がない列: {missing}")
    if unused := [c for c in documented if c not in cols]:
        errors.append(f"{label}: columns にあるがデータにない列: {unused}")
    for c in spec["columns"]:
        if c["name"] not in df.columns:
            continue
        bad = [v for v in df[c["name"]] if not check_value(v, c["type"])]
        if bad:
            errors.append(f"{label}: 列 {c['name']} に型 {c['type']} でない値が {len(bad)} 件あります（例: {bad[0]!r}）")
    if key := spec.get("key"):
        dup = df.duplicated(subset=key).sum()
        if dup:
            errors.append(f"{label}: キー {key} が重複している行が {dup} 件あります")
    lat, lon = spec.get("lat_column"), spec.get("lon_column")
    if lat and lon and lat in df.columns and lon in df.columns:
        xy = df[(df[lat] != "") & (df[lon] != "")]
        bad = xy[~(xy[lat].astype(float).between(20, 46) & xy[lon].astype(float).between(122, 154))]
        if len(bad):
            errors.append(f"{label}: 日本の範囲外の緯度経度が {len(bad)} 件あります")
    print(f"OK {label}: {len(df)} 行, {len(cols)} 列")


def report(errors: list[str], warnings: list[str]) -> int:
    for w in warnings:
        print(f"::warning::{w}")
    for e in errors:
        print(f"::error::{e}")
    print(f"検証結果: エラー {len(errors)} 件, 警告 {len(warnings)} 件")
    return 1 if errors else 0


# ------------------------------------------------------------------- build
def build(root: Path, out: Path) -> int:
    md = load_metadata(root)
    out.mkdir(parents=True, exist_ok=True)
    gpkg = out / f"{md['id']}.gpkg"
    if gpkg.exists():
        gpkg.unlink()
    for spec in md["files"]:
        gdf = gpd.read_file(root / spec["path"])
        layer = spec["id"]
        # GeoPackage: 正本の座標系のまま、ファイル単位でレイヤーにする
        gdf.to_file(gpkg, layer=layer, driver="GPKG")
        # GeoJSON: RFC 7946 に合わせて WGS84 (EPSG:4326) で出力
        gj = out / f"{md['id']}_{layer}.geojson"
        gdf.to_crs(4326).to_file(gj, driver="GeoJSON", RFC7946="YES", COORDINATE_PRECISION=7)
        print(f"built {gj.name}")
    for spec in md.get("tables", []):
        df = read_table(root / spec["path"])
        # GeoPackage: 非空間テーブルとして追加（数値の列は数値型にする）
        typed = df.copy()
        for c in spec["columns"]:
            if c["type"] in ("integer", "number") and c["name"] in typed.columns:
                num = pd.to_numeric(typed[c["name"]].replace("", None))
                typed[c["name"]] = num.astype("Int64") if c["type"] == "integer" else num.astype(float)
        pyogrio.write_dataframe(typed, gpkg, layer=spec["id"], driver="GPKG")
        # CSV: Excel でも文字化けしないよう BOM 付き UTF-8 で出力
        csv_out = out / f"{md['id']}_{spec['id']}.csv"
        df.to_csv(csv_out, index=False, encoding="utf-8-sig", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
        print(f"built {csv_out.name}")
    n_layers = len(md["files"]) + len(md.get("tables", []))
    print(f"built {gpkg.name} ({n_layers} layers)")
    (out / "metadata.json").write_text(json.dumps(md, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return 0


# -------------------------------------------------------------------- meta
def citation_cff(md: dict) -> str:
    authors = []
    for c in md["creators"]:
        a = {"name": c["name"]} if "family_name" not in c else {
            "family-names": c["family_name"], "given-names": c["given_name"]}
        if c.get("affiliation"):
            a["affiliation"] = c["affiliation"]
        if c.get("orcid"):
            a["orcid"] = f"https://orcid.org/{c['orcid']}"
        authors.append(a)
    cff = {
        "cff-version": "1.2.0",
        "message": "このデータを利用する場合は、以下のとおり引用してください。",
        "type": "dataset",
        "title": md["title"]["ja"],
        "abstract": md["description"]["ja"].strip(),
        "authors": authors,
        "version": md["version"],
        "date-released": str(md["release_date"]),
        "license": md["license"],
        "keywords": md.get("keywords", []),
        "url": f"{SITE_BASE}/{md['id']}/",
        "repository-code": f"https://github.com/masumura-lab/{md['id']}",
    }
    if md.get("concept_doi"):
        cff["doi"] = md["concept_doi"]
    header = "# このファイルは metadata.yml から自動生成されます。直接編集しないでください。\n"
    return header + yaml.safe_dump(cff, allow_unicode=True, sort_keys=False)


def zenodo_json(md: dict) -> str:
    creators = []
    for c in md["creators"]:
        name = f"{c['family_name']}, {c['given_name']}" if "family_name" in c else c["name"]
        z = {"name": name}
        if c.get("affiliation"):
            z["affiliation"] = c["affiliation"]
        if c.get("orcid"):
            z["orcid"] = c["orcid"]
        creators.append(z)
    def paras(text: str) -> str:
        return "".join(f"<p>{line.strip()}</p>" for line in text.strip().splitlines() if line.strip())

    desc = paras(md["description"]["ja"])
    if md["description"].get("en"):
        desc += paras(md["description"]["en"])
    srcs = "".join(f"<li>{s['text']}</li>" for s in md.get("sources", []))
    if srcs:
        desc += f"<h4>出典資料 / Sources</h4><ul>{srcs}</ul>"
    related = [{"identifier": f"https://doi.org/{s['doi']}", "relation": "isDerivedFrom", "resource_type": "publication"}
               for s in md.get("sources", []) if s.get("doi")]
    related.append({"identifier": f"{SITE_BASE}/{md['id']}/", "relation": "isDocumentedBy", "resource_type": "other"})
    z = {
        "upload_type": "dataset",
        "title": f"{md['title']['ja']} / {md['title']['en']}",
        "description": desc,
        "creators": creators,
        "license": md["license"].lower(),
        "keywords": md.get("keywords", []),
        "language": "jpn",
        "communities": [{"identifier": ZENODO_COMMUNITY}],
        "related_identifiers": related,
    }
    return json.dumps(z, ensure_ascii=False, indent=2) + "\n"


README_START = "<!-- drgis:metadata:start -->"
README_END = "<!-- drgis:metadata:end -->"
EVENTS = {"1923-great-kanto-eq": "関東大震災（1923年）", "1945-ww2": "第二次世界大戦（戦災）",
          "2011-great-east-japan-eq": "東日本大震災（2011年）", "2016-kumamoto-eq": "熊本地震（2016年）", "2026-kumamoto-eq": "熊本地震（2026年）",
          "2018-hokkaido-iburi-eq": "平成30年北海道胆振東部地震（2018年）", "2020-july-heavy-rain": "令和2年7月豪雨（2020年）",
          "2024-noto-peninsula-eq": "令和6年能登半島地震（2024年）"}
TYPES = {"string": "文字列", "integer": "整数", "number": "数値", "date": "日付", "url": "URL", "boolean": "真偽値"}


def readme_block(md: dict) -> str:
    def cell(v) -> str:
        return str(v).replace("|", "\\|").replace("\n", " ").strip()

    def creator(c: dict) -> str:
        n = c.get("name") or f"{c['family_name']}{c['given_name']}"
        return f"{n}（{c['affiliation']}）" if c.get("affiliation") else n

    def paras(text: str) -> str:
        return "\n\n".join(line.strip() for line in text.strip().splitlines() if line.strip())

    L = [README_START, "<!-- この範囲は metadata.yml から自動生成されます。直接編集せず、metadata.yml を直して `drgis.py meta` を実行してください。 -->", ""]
    L += ["## データの概要", "", paras(md["description"]["ja"]), ""]
    L += ["| 項目 | 内容 |", "|---|---|",
          f"| 対象災害 | {EVENTS.get(md['event'], md['event'])} |",
          f"| 対象地域 | {'、'.join(md['regions'])} |"]
    if md.get("period"):
        L.append(f"| 対象時期 | {md['period']} |")
    L += [f"| 座標系（正本・GeoPackage） | EPSG:{md['crs']}（GeoJSON は EPSG:4326） |",
          f"| 版 | {md['version']} |",
          f"| 作成者 | {'、'.join(creator(c) for c in md['creators'])} |",
          f"| ライセンス | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.ja) |"]
    if md.get("concept_doi"):
        L.append(f"| DOI | [{md['concept_doi']}](https://doi.org/{md['concept_doi']}) |")
    L.append("")
    L += ["### ファイル", "", "| ファイル | 内容 | ジオメトリ |", "|---|---|---|"]
    for f in md["files"]:
        L.append(f"| `{md['id']}.gpkg` のレイヤー `{f['id']}` / `{md['id']}_{f['id']}.geojson` | {cell(f['title'])} | {f.get('geometry_type', '')} |")
    for tb in md.get("tables") or []:
        L.append(f"| `{md['id']}.gpkg` のテーブル `{tb['id']}` / `{md['id']}_{tb['id']}.csv` | {cell(tb['title'])} | 表（CSV） |")
    for a in md.get("extra_assets") or []:
        if a.get("url"):
            continue
        L.append(f"| `{a['name']}` | {cell(a['description'])} | ラスタ |")
    L.append("")
    separate = [a for a in md.get("extra_assets") or [] if a.get("url")]
    if separate:
        L += ["### 別の条件で提供するファイル", "", "次のファイルは CC BY 4.0 ではなく、それぞれの利用条件で提供しています。リリースや Zenodo には含みません。", ""]
        for a in separate:
            size = f"（{a['size']}）" if a.get("size") else ""
            L.append(f"- [{a['name']}]({a['url']}){size}：{a['description']}")
            if a.get("terms"):
                L.append(f"  - 利用条件：{a['terms'].strip()}")
        L.append("")
    L += ["## 元のデータ（出典資料）", ""]
    for src in md["sources"]:
        link = f" https://doi.org/{src['doi']}" if src.get("doi") else (f" {src['url']}" if src.get("url") else "")
        L.append(f"- {src['text']}{link}")
    L += ["", "## データ作成方法", "", paras(md["method"]), ""]
    if md.get("accuracy"):
        L += ["### 精度・利用上の注意", "", paras(md["accuracy"]), ""]
    tables = md.get("tables") or []
    L += ["## 属性の定義", ""]
    for tb in tables:
        L += [f"### 表「{tb['title']}」（`{tb['id']}`）の列", ""]
        if tb.get("description"):
            L += [paras(tb["description"]), ""]
        if tb.get("key"):
            L += [f"行を一意に識別する列：{'、'.join(f'`{k}`' for k in tb['key'])}", ""]
        L += ["| 列名 | 型 | 説明 |", "|---|---|---|"]
        for c in tb["columns"]:
            unit = f"（単位：{c['unit']}）" if c.get("unit") else ""
            L.append(f"| `{c['name']}` | {TYPES.get(c['type'], c['type'])} | {cell(c['description'])}{unit} |")
        L.append("")
    if tables:
        # 表があるときは、空間データの属性を表の後にファイル名つきの見出しで置く
        fs = md["files"]
        label = f"{fs[0]['title']}（`{fs[0]['id']}`）" if len(fs) == 1 else "空間データ（" + "、".join(f"`{f['id']}`" for f in fs) + "）"
        L += [f"### {label}の属性", ""]
    L += ["| 列名 | 型 | 説明 |", "|---|---|---|"]
    for a in md["attributes"]:
        unit = f"（単位：{a['unit']}）" if a.get("unit") else ""
        L.append(f"| `{a['name']}` | {TYPES.get(a['type'], a['type'])} | {cell(a['description'])}{unit} |")
    L.append("")
    if md.get("related_maps") or md.get("related_publications"):
        L += ["## 関連情報", ""]
        L += [f"- 地図：[{m['title']}]({m['url']})" for m in md.get("related_maps") or []]
        L += [f"- 文献：{r['text']}" for r in md.get("related_publications") or []]
        L.append("")
    cite = md.get("citation_text", "")
    L += ["## 引用", "", f"出典として{cite}と記載してください。論文等では CITATION.cff（GitHub の「Cite this repository」）または DOI を使ってください。" if cite else "CITATION.cff を参照してください。", "", README_END]
    return "\n".join(L) + "\n"


def readme_text(root: Path, md: dict) -> str:
    path = root / "README.md"
    cur = path.read_text(encoding="utf-8") if path.exists() else f"# {md['title']['ja']}\n\n"
    block = readme_block(md)
    if README_START in cur and README_END in cur:
        head, rest = cur.split(README_START, 1)
        tail = rest.split(README_END, 1)[1].lstrip("\n")
        return head + block + ("\n" + tail if tail else "")
    return cur.rstrip("\n") + "\n\n" + block


def meta(root: Path, check: bool) -> int:
    md = load_metadata(root)
    targets = {root / "CITATION.cff": citation_cff(md), root / ".zenodo.json": zenodo_json(md),
               root / "README.md": readme_text(root, md)}
    stale = []
    for path, content in targets.items():
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current != content:
            if check:
                stale.append(path.name)
            else:
                path.write_text(content, encoding="utf-8")
                print(f"wrote {path.name}")
    if stale:
        print(f"::error::{', '.join(stale)} が metadata.yml と一致しません（README は自動生成欄のみ）。`python drgis.py meta` を実行してコミットしてください")
        return 1
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["validate", "build", "meta"])
    p.add_argument("--root", default=".", type=Path)
    p.add_argument("--out", default="dist", type=Path)
    p.add_argument("--check", action="store_true")
    a = p.parse_args()
    root = a.root.resolve()
    if a.command == "validate":
        return validate(root)
    if a.command == "build":
        return build(root, a.out)
    return meta(root, a.check)


if __name__ == "__main__":
    sys.exit(main())
