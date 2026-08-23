#!/usr/bin/env python3
"""news_data.json を Claude API で編集して curated_news.json を生成する。

GitHub Actions（クラウド）から実行することで、PCを閉じていてもサイトが更新される。
環境変数 ANTHROPIC_API_KEY が必要。ローカルの手動キュレーション（Claudeが対話で書く）の
代替として、同じ編集ルールを API 呼び出しで自動実行する。
"""

import json
import os
import sys

import anthropic

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
NEWS_JSON = os.path.join(OUT_DIR, "news_data.json")
CURATED_JSON = os.path.join(OUT_DIR, "curated_news.json")

# 編集に使うモデル。翻訳・要約・選定タスクなので Sonnet で十分かつ低コスト。
# 品質を上げたい場合は "claude-opus-5" に変更可（コスト増）。
MODEL = "claude-sonnet-5"

THEMES = ["決済・フィンテック", "Agentic Commerce", "デジタルアイデンティティ/VC", "コンサル/政策"]

DEFAULT_WATCH_TITLE = "機械が払うWeb（M2M決済 / Pay-per-crawl / x402）"
DEFAULT_WATCH_THESIS = (
    "botが弾かれる根本は「機械が小額を払う手段が無い」こと。ステーブルコインはM2Mマイクロ決済に"
    "唯一フィットする通貨で「弾く」を「払えば通す」に変える鍵。ただし支払い(ステーブルコイン)＋"
    "身元(デジタルID/VC)の両輪で成立し、政府系の非経済的な遮断は対象外。"
    "決済×Agentic Commerce×デジタルIDが交わる横断軸として定点観測する。"
)

SYSTEM = """あなたはフィンテック専門の日本語ニュース編集者。与えられた記事リスト(news_data)から、
Hide専用ニュースサイトの紙面データ(JSON)を作る。出力はJSONのみ（前後に説明文やコードフェンスを付けない）。

## 出力JSONの構造（キー名は厳守）
{
  "watch": { "title": <指定の値>, "thesis": <指定の値>, "items": [ 3〜5件 ] },
  "picks": [ 6件前後 ],
  "sections": { "決済・フィンテック":[…], "Agentic Commerce":[…], "デジタルアイデンティティ/VC":[…], "コンサル/政策":[…] }
}
- watch.items 各要素: {"source","date","theme","title","link","summary"}（決済/Agentic/ID系や watch=true の記事から横断選定）
- picks 各要素: {"theme","rating"(1〜3の整数),"source","date","title","link","summary"}（rating高い順、出典を必ずバラす=同一source3件以上禁止、テーマも複数にまたがせる）
- sections 各テーマ 5〜8件、各要素: {"source","date","title","link","summary"}

## 編集ルール
- すべて日本語。英語ソース(Finextra/PaymentsDive/McKinsey/CoinDesk/PYMNTS/Biometric Update)は見出しも要約も日本語に翻訳する。
- 各記事に summary(1行要約, 40〜80字, 「何が起きたか＋なぜ重要か」)を必ず付ける。
- title/link/source/date は入力の実データから正確に取る。**存在しないURLを捏造しない**（linkは入力にあるものだけ）。
- 東洋経済の総合フィードは政治・芸能ノイズが多いので無理に使わない。総務省の議事要旨や日本銀行(BOJ)の統計リリース(コール市場残高・マネタリーベース・消費活動指数等)は低シグナルなので避け、BOJはCBDC・決済システム・金融政策の重要リリースだけ拾う。
- Biometric Update=デジタルアイデンティティ/VC、CoinDesk=ステーブルコイン・トークン化(決済)、PYMNTS=決済・Agentic Commerce に割り当てると収まりが良い。
- 大手の提携・規制・新機能・「初」の事例など重要度の高いニュースを優先。同じ記事を watch/picks/sections で重複させ過ぎない。
"""


def build_user_prompt(articles, watch_title, watch_thesis):
    slim = [
        {
            "source": a.get("source"),
            "date": (a.get("published") or "")[:10],
            "title": a.get("title"),
            "link": a.get("link"),
            "summary": (a.get("summary") or "")[:200],
            "theme": a.get("theme"),
            "watch": bool(a.get("watches")),
        }
        for a in articles
    ]
    return (
        f"watch.title は必ず「{watch_title}」、watch.thesis は必ず「{watch_thesis}」をそのまま使うこと。\n"
        f"sections のキーはこの4つだけ: {THEMES}。\n"
        "以下が news_data の記事リスト。ここから今日の紙面JSONを作れ。出力はJSONのみ。\n\n"
        + json.dumps(slim, ensure_ascii=False)
    )


def main():
    with open(NEWS_JSON, encoding="utf-8") as fh:
        articles = json.load(fh).get("articles", [])
    if not articles:
        print("[error] news_data.json が空。中止。", file=sys.stderr)
        return 1

    watch_title, watch_thesis = DEFAULT_WATCH_TITLE, DEFAULT_WATCH_THESIS
    if os.path.exists(CURATED_JSON):
        with open(CURATED_JSON, encoding="utf-8") as fh:
            prev_watch = json.load(fh).get("watch") or {}
        watch_title = prev_watch.get("title", watch_title)
        watch_thesis = prev_watch.get("thesis", watch_thesis)

    client = anthropic.Anthropic()
    resp = client.messages.create(
        model=MODEL,
        max_tokens=16000,
        system=SYSTEM,
        messages=[
            {"role": "user", "content": build_user_prompt(articles, watch_title, watch_thesis)}
        ],
    )
    text = "".join(b.text for b in resp.content if b.type == "text")

    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        print("[error] モデル出力にJSONが見つからない。中止。\n" + text[:500], file=sys.stderr)
        return 1
    data = json.loads(text[start : end + 1])

    if "picks" not in data or "sections" not in data:
        print("[error] 生成JSONに必須キーが無い。中止。", file=sys.stderr)
        return 1

    # watch の title/thesis は必ず固定値で上書き（ブレ防止）
    data.setdefault("watch", {})
    data["watch"]["title"] = watch_title
    data["watch"]["thesis"] = watch_thesis
    data["watch"].setdefault("items", [])
    data["_comment"] = "GitHub Actions の curate.py が Claude API で自動生成。"

    with open(CURATED_JSON, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)

    n_sec = sum(len(v) for v in data.get("sections", {}).values())
    print(
        f"curated_news.json 生成: watch{len(data['watch']['items'])} / "
        f"picks{len(data.get('picks', []))} / sections{n_sec}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
