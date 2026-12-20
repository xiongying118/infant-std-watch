# -*- coding: utf-8 -*-
"""按发布日期补齐漏收的标准（2026-12-01 那批 21 项）。

★ 背景（2026-12-13 用户：「就按第 2 条来，把缺的 21 项补上」）★
  卫健委原文写「关于发布《食品中污染物限量》(GB 2762-2026) 等 23 项食品安全国家标准
  和修改单」，但库里只入库了 GB 2762-2026 / GB 5009.3-2026 两条 —— 另 21 项一直没进。
  卫健委站有瑞数反爬（HTTP 412），走 CFSA 检索库按 PDATE 筛即可：它收录了同一天的
  全部标准条目（含 GB 1886.x 添加剂质量规格、GB 1903.x 营养强化剂、GB 31604.27 检测方法）。

用法：python scripts/fetch_by_date.py 2026-12-01 [--apply]
"""
import argparse
import io
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SNAP = os.path.join(ROOT, "data", "snapshots")
ALL = os.path.join(ROOT, "data", "_cfsa_all.json")

from sources import guess_category  # noqa: E402

# 只要"标准本体"：标准号里不带逗号、标题不是解读材料/公告
STD_RE = re.compile(r"^(GB(?:/T)?\s*\d+(?:\.\d+)?-\d{4})$")

# ★ 2026-12-13 用户：「我要的是与婴幼儿奶粉、乳粉与调制乳粉相关的标准」★
#   第一版把当天公告的 23 项全补进来（明胶/果胶/糕点面包/熟肉/食用盐…），
#   与婴配粉业务无关，用户要求删掉。以后补漏先过这张白名单。
RELEVANT_RE = re.compile(
    r"^GB\s*(?:"
    r"1076[567]|19644|25191|19301|19302|25190|19645|5420|25192|19646|13102"
    r"|11674|25595|31637|31638|31639|2716|15196"            # 婴配/乳粉/原料产品
    r"|5009(?:\.\d+)?"                                    # 理化检测
    r"|4789(?:\.\d+)?"                                    # 微生物检测
    r"|5413(?:\.\d+)?"                                    # 婴幼儿食品和乳品检测
    r"|2760|2761|2762|2763|29921|31607|14880|26687|9685|4806\.1"
    r"|7718|28050|13432|29924|31650"                        # 通用标准
    r")")


def main():
    # ★ 2026-12-20：CFSA 不可达（云端海外访问不到）→ 立刻返回，不等 120 秒超时
    from cfsa_probe import reachable
    if not reachable():
        print("  CFSA 不可达（当前网络访问不到 sppt.cfsa.net.cn），跳过按日期补漏")
        return 0

    ap = argparse.ArgumentParser()
    ap.add_argument("date", help="发布日期，如 2026-12-01")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()

    if not os.path.exists(ALL) or os.path.getsize(ALL) < 100000:
        print("本地无 CFSA 全量缓存，现抓一次…")
        import requests
        import urllib3
        urllib3.disable_warnings()
        from cfsa_relay import wrap as _wrap
        r = requests.get(_wrap("https://sppt.cfsa.net.cn:8086/db?task=indexSearch"
                               "&isLength=9999&num_tn=99&standard_type=&keyword="),
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=120, verify=False)
        r.raise_for_status()
        json.dump(r.json(), io.open(ALL, "w", encoding="utf-8", newline="\n"),
                  ensure_ascii=False)
    rows = json.load(io.open(ALL, encoding="utf-8"))
    picked, skipped = [], []
    for x in rows:
        if not (x.get("PDATE") or "").startswith(a.date):
            continue
        code = (x.get("CODE") or "").strip()
        title = (x.get("TITLE") or "").strip()
        m = STD_RE.match(code)
        if not m:
            continue                      # 公告 / 解读材料 / 多个号并列的行
        if "解读" in title or "公告" in title:
            continue
        if not RELEVANT_RE.match(m.group(1)):
            skipped.append(m.group(1))
            continue
        picked.append({"no": m.group(1), "title": title,
                       "pub": x.get("PDATE"), "imp": x.get("SSRQ"),
                       "id": x.get("ID")})

    print("%s 发布的标准本体 %d 条：" % (a.date, len(picked)))
    for p in picked:
        print("  %-22s %-6s→%-6s %s" % (p["no"], p["pub"], p["imp"], p["title"][:36]))

    # 与现有快照比对
    p = os.path.join(SNAP, "SRC-05_latest.json")
    snap = json.load(io.open(p, encoding="utf-8"))
    have = {k.replace(" ", "") for k in snap}
    missing = [x for x in picked if x["no"].replace(" ", "") not in have]
    if skipped:
        print("\n（按「与婴配/乳粉相关」白名单跳过 %d 项：%s%s）"
              % (len(skipped), "、".join(skipped[:6]), "…" if len(skipped) > 6 else ""))
    print("\n库里已有 %d 条，缺 %d 条" % (len(picked) - len(missing), len(missing)))
    for x in missing:
        print("  + %s %s" % (x["no"], x["title"][:40]))

    if a.apply and missing:
        for x in missing:
            no = x["no"]
            snap[no] = {
                "std_no": no, "title": x["title"],
                "status": "即将实施",
                "category": guess_category(no, x["title"]),
                "publish_date": x["pub"] or "", "implement_date": x["imp"] or "",
                "official_url": ("https://sppt.cfsa.net.cn:8086/staticPages/%s.html"
                                 % x["id"]) if x["id"] else "",
                "download_allowed": False,
            }
        json.dump(snap, io.open(p, "w", encoding="utf-8", newline="\n"),
                  ensure_ascii=False, indent=1)
        print("\n已写入 %s（%d 条）" % (os.path.basename(p), len(snap)))
    elif missing:
        print("\n（加 --apply 才会写库）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
