# -*- coding: utf-8 -*-
"""食品伙伴网（down.foodmate.net）作为第三核对源。

★ 为什么（2026-12-13 用户：「不是打算，是现在就列入核对来源之一」）★
  CFSA 只给元数据（检索接口无状态），详情页能看状态但 2022 年后的新标准没有页面；
  食品伙伴网有**人工维护的"现行有效 XX 系列汇总"**，正好补这块。

口径：
  · 伙伴网页面上的「现行有效」清单 = 该系列当前应执行的标准号全集
  · 与库内比对：
      库里标"现行有效"但清单里没有 → **可疑**（可能已废止/被替代，需人工看）
      清单里有、库里没有           → **漏收**
  · 只做"差异报告"，不自动改数据 —— 伙伴网也可能滞后，不能拿它盖官方。

用法：python scripts/verify_foodmate.py [--write]
输出：data/foodmate_checks.json（抓取时间 + 各清单 + 差异）
"""
import argparse
import io
import json
import os
import re
import sys
import time

import requests

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "foodmate_checks.json")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120 Safari/537.36"}

# 伙伴网「食品标准」专题汇总（moduleid=25），这些页面由站方人工维护
PAGES = {
    "现行有效的5009系列": "https://down.foodmate.net/wap/index.php?moduleid=25&itemid=3414",
    "2026年9月实施汇总": "https://down.foodmate.net/wap/index.php?moduleid=25&itemid=44171",
}

NO_RE = re.compile(r"GB(?:/T)?\s*\d+(?:\.\d+)?-\d{4}")


def fetch(url):
    try:
        r = requests.get(url, headers=UA, timeout=30)
        r.encoding = r.apparent_encoding or "utf-8"
        return r.text
    except Exception as e:                              # noqa: BLE001
        print("  抓取失败 %s：%s" % (url, str(e)[:60]))
        return ""


def norm(no):
    return re.sub(r"\s+", " ", no.strip()).replace("GB/T", "GB/T ").replace("  ", " ")


def lib_std():
    """从 data.js 读清单（只取 no/status/cat）。"""
    s = io.open(os.path.join(ROOT, "prototype", "data.js"), encoding="utf-8").read()
    out = {}
    for m in re.finditer(r'\{no:"([^"]+)"[^}]*?status:"([^"]*)"', s):
        no, st = m.group(1).strip(), m.group(2).strip()
        if no.startswith(("GB", "JJ")):
            out[no] = st
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()

    lib = lib_std()
    print("库内清单 %d 条" % len(lib))

    collected, report = {}, {}
    for name, url in PAGES.items():
        print("抓取：%s" % name)
        html = fetch(url)
        if not html:
            continue
        nos = []
        for x in NO_RE.findall(html):
            x = norm(x)
            if x not in nos:
                nos.append(x)
        collected[name] = nos
        print("   %s：%d 个标准号" % (name, len(nos)))
        time.sleep(1)

    # ---- 比对：同主号最高年份（这才是对婴配实验室有意义的比法）----
    #   ★ 第一版比法太蠢：拿「伙伴网 5009 全系列清单」跟「库内婴配子集」直接做差集，
    #     结果 104 条"伙伴网有库里没有"全是 GB/T 5009.10-2003 这类跟我们无关的老标准，
    #     12 条"库里现行清单没有"全是 2026-12 才发布的新版（伙伴网清单 6 月更新，早于它们）。
    #     真正要看的是：**同一个主号，两边认的最高年份是不是同一版**。
    def main_no(no):
        m = re.match(r"^(GB(?:/T)?\s*\d+(?:\.\d+)?)-\d{4}$", no.strip())
        return m.group(1).replace(" ", "") if m else None

    def best_by_main(nos):
        d = {}
        for x in nos:
            k = main_no(x)
            if not k:
                continue
            y = int(x.strip()[-4:])
            if k not in d or y > d[k][0]:
                d[k] = (y, x)
        return d

    fm = collected.get("现行有效的5009系列") or []
    if fm:
        fmb = best_by_main(fm)
        lib5009 = {k: v for k, v in lib.items()
                   if re.match(r"GB\s*5009\.", k) and "现行" in v}
        libb = best_by_main(list(lib5009))
        behind, weird = [], []
        for k, (y, no) in sorted(libb.items()):
            if k not in fmb:
                continue
            fy, fno = fmb[k]
            if fy > y:
                behind.append((no, fno))
        report["5009系列"] = {
            "伙伴网条数": len(fm),
            "库内现行条数": len(lib5009),
            "同主号伙伴网版本更新": [{"库内": a, "伙伴网": b} for a, b in behind],
        }
        print()
        print("== 5009 系列（同主号最高年份比对）==")
        print("   库内现行 %d 条 / 伙伴网清单 %d 条" % (len(lib5009), len(fm)))
        print("   伙伴网版本比我们新的：%d 个主号" % len(behind))
        for a, b in behind[:20]:
            print("     ↑", a, "→", b)
        if not behind:
            print("     ✓ 两边版本一致")

    out = {"抓取时间": time.strftime("%Y-%m-%d %H:%M"), "清单": collected, "比对": report}
    if a.write:
        json.dump(out, io.open(OUT, "w", encoding="utf-8", newline="\n"),
                  ensure_ascii=False, indent=1)
        print("\n已写", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
