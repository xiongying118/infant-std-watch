# -*- coding: utf-8 -*-
"""逐条核对库内标准的官方状态（CFSA 详情页）。

★ 为什么必须做（2026-12-13）★
  用户发现 GB 5413.21-2010 / 5413.24-2010 被标成「现行有效」，实际早已废止。
  根因：CFSA 的**检索接口**（db?task=indexSearch）只返回 CODE/TITLE/日期/ID，
  **不含状态**；我们的 audit_validity 只能靠"有没有新版替代"推断，
  没有替代记录的旧标准一律当成"现行" → 大批 2010 版检测方法被误标现行。

  详情页 `staticPages/<ID>.html` 里明确写着 `<i>废止</i>` / `<i>现行</i>`，
  还有"本标准代替 …" 的原文 —— 这才是可核对的依据。

用法：
  python scripts/verify_official_status.py            # 只核对、出报告
  python scripts/verify_official_status.py --write    # 写 data/official_status.json
"""
import argparse
import concurrent.futures as cf
import io
import json
import os
import re
import sys
import urllib.parse

import requests

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALL_JSON = os.path.join(ROOT, "data", "_cfsa_all.json")
OUT = os.path.join(ROOT, "data", "official_status.json")
BASE = "https://sppt.cfsa.net.cn:8086"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120 Safari/537.36"}


def load(p):
    return json.load(io.open(p, encoding="utf-8"))


def fetch_all():
    """全库检索（一次拿全，4 秒左右）。"""
    if os.path.exists(ALL_JSON) and os.path.getsize(ALL_JSON) > 100000:
        return load(ALL_JSON)
    u = BASE + "/db?task=indexSearch&isLength=9999&num_tn=99&standard_type=&keyword="
    r = requests.get(u, headers=UA, timeout=120, verify=False)
    r.raise_for_status()
    d = r.json()
    json.dump(d, io.open(ALL_JSON, "w", encoding="utf-8", newline="\n"),
              ensure_ascii=False)
    return d


STATUS_RE = re.compile(r'<div class="bz_tit_a">[\s\S]{0,400}?<i>([^<]{1,10})</i>')
REPLACED_BY_RE = re.compile(r'被[^<]{0,10}?代替|替代标准[：:]\s*([^<\s]{4,30})')
REPLACES_RE = re.compile(r'本标准代替\s*([^<]{4,120})')


def check_one(code, guid):
    u = "%s/staticPages/%s.html" % (BASE, guid)
    try:
        r = requests.get(u, headers=UA, timeout=25, verify=False)
        html = r.text
    except Exception as e:                              # noqa: BLE001
        return {"code": code, "guid": guid, "status": "", "err": str(e)[:60]}
    m = STATUS_RE.search(html)
    st = (m.group(1).strip() if m else "")
    rep = REPLACES_RE.search(html)
    return {
        "code": code, "guid": guid,
        "status": st,
        "replaces": (rep.group(1).strip() if rep else ""),
        "abolished": ("废止" in st),
        "url": u,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()

    allrows = fetch_all()
    by_code = {}
    for x in allrows:
        c = (x.get("CODE") or "").strip()
        if c:
            by_code[c] = x
    print("CFSA 全库 %d 条，其中可定位 %d 条" % (len(allrows), len(by_code)))

    std = load(os.path.join(ROOT, "prototype", "data.js")) if False else None
    # 从 data.js 取清单（node 不适合，这里用正则粗取 no 列表）
    src = io.open(os.path.join(ROOT, "prototype", "data.js"), encoding="utf-8").read()
    nos = sorted(set(re.findall(r'\{no:"([^"]+)"', src)))
    print("data.js 清单 %d 条" % len(nos))

    targets = []
    miss = []
    for no in nos:
        key = no.strip()
        row = by_code.get(key) or by_code.get(key.replace(" ", ""))
        if not row:
            # 模糊匹配：去空格比较
            for c, x in by_code.items():
                if c.replace(" ", "") == key.replace(" ", ""):
                    row = x
                    break
        if row and row.get("ID"):
            targets.append((key, row["ID"]))
        else:
            miss.append(key)
    print("可核对 %d 条，CFSA 库里没有 %d 条" % (len(targets), len(miss)))
    if a.limit:
        targets = targets[:a.limit]

    results = {}
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for i, r in enumerate(ex.map(lambda t: check_one(*t), targets), 1):
            results[r["code"]] = r
            if i % 50 == 0:
                print("  已核对 %d/%d" % (i, len(targets)))

    import urllib3
    urllib3.disable_warnings()

    no_status = [k for k, v in results.items() if not v.get("status")]
    abolished = [k for k, v in results.items() if v.get("abolished")]
    print()
    print("== 核对结果 ==")
    print("   有状态 %d 条，拿不到状态 %d 条" % (len(results) - len(no_status), len(no_status)))
    print("   官方「废止」%d 条" % len(abolished))
    if abolished:
        print("   其中清单里仍在显示「现行有效」的：")
        shown = src
        for k in abolished[:40]:
            print("     ", k, "|", results[k]["status"],
                  "|", (results[k].get("replaces") or "")[:40])
    if no_status[:10]:
        print("   拿不到状态示例：", no_status[:10])

    if a.write:
        json.dump(results, io.open(OUT, "w", encoding="utf-8", newline="\n"),
                  ensure_ascii=False, indent=1)
        print("已写 %s（%d 条）" % (OUT, len(results)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
