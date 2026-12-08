"""豊洲市場の日報CSVから「今日の買い時の野菜5つ」のページ(index.html)を作る。"""
import csv
import datetime
import html
import io
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict

BASE = "https://www.shijou-nippo.metro.tokyo.lg.jp/SN"
MARKET = "豊洲"
DAYS = 11  # 最新の1日 + くらべる10開市日
JST = datetime.timezone(datetime.timedelta(hours=9))


def fetch(base, day):
    """その日のCSVの文字列を返す。休みの日などで無ければ None。取った分は cache に残す。"""
    path = os.path.join("cache", f"{day:%Y%m%d}.csv")
    if os.path.exists(path):
        with open(path, "rb") as f:
            data = f.read()
    else:
        url = f"{base}/{day:%Y%m}/{day:%Y%m%d}/Sei/Sei_K1.csv"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        time.sleep(1)  # 相手のサーバーに負担をかけない
        try:
            data = urllib.request.urlopen(req, timeout=30).read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise
        except urllib.error.URLError as e:
            if isinstance(e.reason, FileNotFoundError):  # 手元テスト用
                return None
            raise
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp932", "replace")
    if "品名" not in text:
        return None
    if not os.path.exists(path):
        os.makedirs("cache", exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
    return text


def number(text):
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


def parse(text):
    """野菜の行を (品名, 販売方法, 品種, 産地, 単位, 値段) にして返す。

    日報は、同じ品名・販売方法が続く行では欄が空になるので、直前の値を引き継ぐ。
    """
    in_vegetables = False
    name = method = ""
    for cells in csv.reader(io.StringIO(text)):
        if not cells:
            continue
        if "単位：キロ" in cells[0]:
            in_vegetables = cells[0].startswith("野菜")
            name = method = ""
            continue
        if not in_vegetables or len(cells) < 10 or cells[0] == "品名":
            continue
        if cells[0]:
            name, method = cells[0], ""
        if cells[2]:
            method = cells[2]
        high, mid, low = (number(c) for c in cells[7:10])
        if mid is None and high is not None and low is not None:
            mid = (high + low) / 2  # 中値が空なら高値と安値の真ん中
        if mid:
            yield name, method, cells[4], cells[5], cells[6], mid


def diagnose():
    """日報に届かないとき、どのデータ元なら届くかを調べて表示する。"""
    urls = [
        "https://www.shijou-nippo.metro.tokyo.lg.jp/",
        "https://www.opendata.metro.tokyo.lg.jp/shijyou/2026/result_price_fresh.csv",
        "https://www.maff.go.jp/j/tokei/syohi/oroshi_kakaku/",
        "https://www.seisen.maff.go.jp/seisen/bs04b040md001/BS04B040UC020SC998-Evt001.do",
        "https://www.shijou.city.osaka.jp/sikyo/nippou/syurui.html",
        "https://www.osakafu-ichiba.jp/statistics/",
    ]
    print("===== 接続テスト =====")
    for url in urls:
        start = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            res = urllib.request.urlopen(req, timeout=60)
            result = f"届いた {res.status}"
        except Exception as e:
            result = f"失敗 {e}"
        print(f"{result} ({time.time() - start:.0f}秒) {url}", flush=True)


def main():
    base = sys.argv[1] if len(sys.argv) > 1 else BASE
    today = datetime.datetime.now(JST).date()

    reports = {}
    for back in range(40):
        day = today - datetime.timedelta(days=back)
        try:
            text = fetch(base, day)
        except (urllib.error.URLError, TimeoutError) as e:
            print("日報に接続できません:", e, flush=True)
            diagnose()
            sys.exit(1)
        if text:
            reports[day] = list(parse(text))
            print("読んだ:", day, len(reports[day]), "行")
        if len(reports) == DAYS:
            break
    if not reports:
        sys.exit("日報が1日分も取れませんでした")

    latest = max(reports)
    past = [d for d in reports if d != latest]

    # 同じ「品名・品種・産地・単位」の相対(あいたい)の値段どうしで比べる
    history = defaultdict(dict)
    for day, rows in reports.items():
        for name, method, kind, origin, unit, price in rows:
            if method == "相対":
                history[(name, kind, origin, unit)][day] = price

    items = defaultdict(list)
    for (name, kind, origin, unit), by_date in history.items():
        before = [by_date[d] for d in past if d in by_date]
        if name.startswith("その他") or name == "小計" or latest not in by_date or len(before) < 3:
            continue
        now = by_date[latest]
        items[name].append((now / statistics.mean(before), now, origin, unit))

    ranking = []
    for name, found in items.items():
        ratio = statistics.median(f[0] for f in found)
        if ratio < 1:
            # 表示する例は、割合が真ん中に一番近いもの(極端な値を見せない)
            sample = min(found, key=lambda f: abs(f[0] - ratio))
            ranking.append((ratio, name, sample[1], sample[2], sample[3]))
    ranking.sort()

    days_old = (today - latest).days
    print("データの最新日:", latest, f"({days_old}日前)")

    lines = []
    for ratio, name, now, origin, unit in ranking[:5]:
        drop = round((1 - ratio) * 100)
        print(f"  {name}: 直前の平均より {drop}% 安い({origin}産 {unit}kgで {now:,.0f}円)")
        lines.append(f"<li><b>{html.escape(name)}</b> {drop}%安い<br>"
                     f"<small>{html.escape(origin)}産 {html.escape(unit)}kgで{now:,.0f}円</small></li>")

    old = f"<p><b>注意: データが{days_old}日前のものです。</b></p>" if days_old > 7 else ""
    page = f"""<!doctype html>
<html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>今日の買い時の野菜</title>
<style>body{{font-family:sans-serif;max-width:32em;margin:auto;padding:1em}}li{{margin:1em 0;font-size:1.3em}}</style>
<h1>買い時の野菜 ベスト5</h1>
<p>{latest} の{MARKET}市場の卸売価格(店の値段ではありません)</p>
{old}<ol>{"".join(lines)}</ol>
<p><small>出典: 東京都中央卸売市場日報を加工して作成</small></p>
</html>"""
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(page)
    print("index.html を作りました")


if __name__ == "__main__":
    main()
