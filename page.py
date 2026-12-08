"""大阪府中央卸売市場の日報(青果のExcel)から「買い時の野菜5つ」のページ(index.html)を作る。"""
import datetime
import html
import io
import re
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

SITE = "https://osakafu-ichiba.jp"
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
DAYS = 11  # 最新の1日 + くらべる10開市日
JST = datetime.timezone(datetime.timedelta(hours=9))


def get(url):
    """URLの中身を返す。無いページは None。"""
    time.sleep(1)  # 相手のサーバーに負担をかけない
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        return urllib.request.urlopen(req, timeout=60).read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def read_xls(data):
    """古い形式(.xls)の1枚目を、行ごとの {列: 文字} にする。"""
    try:
        import xlrd
    except ImportError:  # 無ければその場で入れる
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "xlrd==2.0.2"], check=True)
        import xlrd
    book = xlrd.open_workbook(file_contents=data)
    sheet = book.sheet_by_index(0)
    for r in range(sheet.nrows):
        cells = {}
        for c, cell in enumerate(sheet.row(r)[:26]):
            value = cell.value
            if cell.ctype == xlrd.XL_CELL_DATE:
                d = xlrd.xldate_as_datetime(value, book.datemode)
                value = f"令和{d.year - 2018}年{d.month}月{d.day}日"
            if str(value).strip():
                cells[chr(ord("A") + c)] = str(value).strip()
        yield cells


def read_cells(data):
    """Excelの1枚目を、行ごとの {列: 文字} にする。"""
    if not data.startswith(b"PK"):
        yield from read_xls(data)
        return
    book = zipfile.ZipFile(io.BytesIO(data))
    shared = []
    if "xl/sharedStrings.xml" in book.namelist():
        for si in ET.fromstring(book.read("xl/sharedStrings.xml")).findall(NS + "si"):
            parts = si.findall(NS + "t") + si.findall(f"{NS}r/{NS}t")  # ふりがなは除く
            shared.append("".join(t.text or "" for t in parts))
    sheet = sorted(n for n in book.namelist() if n.startswith("xl/worksheets/sheet"))[0]
    for row in ET.fromstring(book.read(sheet)).iter(NS + "row"):
        cells = {}
        for c in row.findall(NS + "c"):
            v = c.find(NS + "v")
            if c.get("t") == "inlineStr":
                value = "".join(t.text or "" for t in c.iter(NS + "t"))
            elif v is None or v.text is None:
                continue
            else:
                value = shared[int(v.text)] if c.get("t") == "s" else v.text
            cells[c.get("r").rstrip("0123456789")] = value.strip()
        yield cells


def number(text):
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


def parse(data):
    """青果の日報なら (日付, {(品名, 単位): (中値, 産地)}) を返す。ほかのExcelは None。"""
    rows = list(read_cells(data))
    head = " ".join(v for row in rows[:3] for v in row.values())
    date = re.search(r"令和(\d+)年(\d+)月(\d+)日", head)
    if "市場日報" not in head or not date:
        return None
    items, in_vegetables = {}, False
    for row in rows:
        name = row.get("A", "")
        if name.startswith("〔"):
            in_vegetables = name == "〔野菜〕"
            continue
        if not in_vegetables or not name:
            continue
        high, mid, low = (number(row.get(col, "")) for col in "EGI")
        if mid is None and high is not None and low is not None:
            mid = (high + low) / 2
        if mid:
            origin = "・".join(w for w in row.get("K", "").split() if w != "他")
            items[(name, row.get("D", ""))] = (mid, origin)
    if not items:
        return None  # 水産の日報など
    year, month, day = (int(x) for x in date.groups())
    return datetime.date(2018 + year, month, day), items


def collect():
    """新しい月のページから順に、青果の日報を DAYS 日分集める。"""
    top = get(f"{SITE}/statistics/").decode("utf-8", "replace")
    keys = [int(k) for k in re.findall(r"index\.cgi\?key=(\d+)", top)]
    if not keys:
        sys.exit("統計ページに月のリンクが見つかりません")
    reports = {}
    for key in range(max(keys), max(max(keys) - 30, 0), -1):
        page = get(f"{SITE}/statistics/index.cgi?key={key}")
        if page is None:
            continue
        names = set(re.findall(rf"products_{key:06d}_\d+\.xlsx?", page.decode("utf-8", "replace")))
        for name in sorted(names, key=lambda n: int(n.split("_")[-1].split(".")[0]), reverse=True):
            data = get(f"{SITE}/CMS/data/img/{name}")
            found = parse(data) if data else None
            if found:
                reports[found[0]] = found[1]
                print("読んだ:", found[0], len(found[1]), "品目", flush=True)
            if len(reports) >= DAYS:
                return reports
    return reports


def main():
    reports = collect()
    if len(reports) < 4:
        sys.exit(f"日報が足りません({len(reports)}日分)")
    days = sorted(reports)[-DAYS:]
    latest, past = days[-1], days[:-1]

    # 同じ品名で、同じ単位の値段どうしを比べる
    ranking = []
    for key, (now, origin) in reports[latest].items():
        before = [reports[d][key][0] for d in past if key in reports[d]]
        if len(before) >= 3 and now <= statistics.mean(before) * 0.99:  # 1%以上安いものだけ
            ranking.append((now / statistics.mean(before), key[0], now, origin, key[1]))
    ranking.sort()

    today = datetime.datetime.now(JST).date()
    days_old = (today - latest).days
    print("データの最新日:", latest, f"({days_old}日前)")

    lines = []
    for ratio, name, now, origin, unit in ranking[:5]:
        drop = round((1 - ratio) * 100)
        print(f"  {name}: 直前の平均より {drop}% 安い({origin}産 {unit}で {now:,.0f}円)")
        lines.append(f"<li><b>{html.escape(name)}</b> {drop}%安い<br>"
                     f"<small>{html.escape(origin)}産 {html.escape(unit)}で{now:,.0f}円</small></li>")

    old = f"<p><b>注意: データが{days_old}日前のものです。</b></p>" if days_old > 7 else ""
    page = f"""<!doctype html>
<html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>今日の買い時の野菜</title>
<style>body{{font-family:sans-serif;max-width:32em;margin:auto;padding:1em}}li{{margin:1em 0;font-size:1.3em}}</style>
<h1>買い時の野菜 ベスト5</h1>
<p>{latest} の大阪府中央卸売市場の卸売価格(店の値段ではありません)</p>
{old}<ol>{"".join(lines)}</ol>
<p><small>出典: 大阪府中央卸売市場日報(大阪府中央卸売市場管理センター)を加工して作成</small></p>
</html>"""
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(page)
    print("index.html を作りました")


if __name__ == "__main__":
    main()
