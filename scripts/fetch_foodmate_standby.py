#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""云端 SRC-05 替补：CFSA 只允许大陆 IP，GitHub 海外 runner 连不到它。
→ 用国内可访问的食品伙伴网（down.foodmate.net）发现「新发布的食品安全国家标准」。

★ 为什么要有这个脚本（2026-12-20 用户：「你出方案解决啊」「不要用什么内网，我电脑又不经常开机」）★
  实测：GitHub Actions 海外 runner 到 sppt.cfsa.net.cn 的 8086/443 全部 TCP 超时
  （只有大陆 IP 能访问）；而 down.foodmate.net 从同一 runner 访问 200（国内外都通）。
  → 云端每天 CFSA 抓不到时（cfsa_probe.reachable() == False）改走伙伴网：
     抓「国家标准」列表前几页（按收录时间倒序）→ 标题为「食品安全国家标准」且
     在婴配/乳粉白名单（RELEVANT_RE）内 → 与 SRC-05 快照比对 → 库中没有的就是新标准。
  只做「新增发现」，不改已有条目的状态/替代关系（那些仍以 CFSA 官方为准，本地跑时补）。
  写入 SRC-05 快照时带 `_via: "foodmate"` 标记，来源可追溯。

  用法：
    python scripts/fetch_foodmate_standby.py            # CFSA 可达时自动跳过
    python scripts/fetch_foodmate_standby.py --force    # 强制跑（测试用）
    python scripts/fetch_foodmate_standby.py --pages 4
"""
import argparse
import html as _html
import io
import json
import os
import re
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SNAP_DIR = os.path.join(ROOT, "data", "snapshots")
SNAP_05 = os.path.join(SNAP_DIR, "SRC-05_latest.json")
LOG = os.path.join(ROOT, "data", "foodmate_standby.json")

BASE = "https://down.foodmate.net/standard/sort/3/"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

# 列表页每条：<A title="GB xxxx-yyyy 名称" href=".../sort/3/<id>.html"...><img src=".../<状态>.gif" ... class="bz_xxzt"/>
ITEM_RE = re.compile(
    r'<A\s+title="([^"]+)"\s+href="([^"]*?/standard/sort/3/(\d+)\.html)"[^>]*>'
    r'\s*<img[^>]+src="[^"]*/([a-z]+)\.gif"[^>]*class="bz_xxzt"', re.I)
PUB_RE = re.compile(r"发布日期[:：]\s*(\d{4}-\d{2}-\d{2})")
IMP_RE = re.compile(r"实施日期[:：]\s*(\d{4}-\d{2}-\d{2})")
# 标准号开头 + 「食品安全国家标准」
STD_HEAD_RE = re.compile(r"^(GB\s*\d+(?:\.\d+)?-\d{4})\s+(.*)$")
# 伙伴网状态图标 → 我们的状态口径
STATUS_MAP = {"xxyx": "现行", "jjss": "即将实施", "yjfz": "废止", "jjfz": "即将废止"}


def _fetch(url: str, tries: int = 3) -> str | None:
    import requests
    for k in range(tries):
        try:
            r = requests.get(url, timeout=30,
                             headers={"User-Agent": UA,
                                      "Accept-Language": "zh-CN,zh;q=0.9"})
            if r.status_code == 200 and r.content:
                return r.content.decode("gbk", errors="ignore")
        except Exception as e:                          # noqa: BLE001
            print("  请求失败 %s：%s" % (url.rsplit("/", 1)[-1], str(e)[:60]))
        time.sleep(2 + k * 2)
    return None


def parse_list(html: str) -> list[dict]:
    out = []
    for m in ITEM_RE.finditer(html):
        title, href, fid, st = m.group(1).strip(), m.group(2), m.group(3), m.group(4)
        hm = STD_HEAD_RE.match(title)
        if not hm:
            continue
        no, name = hm.group(1), _html.unescape(hm.group(2).strip())
        if "食品安全国家标准" not in name:
            continue
        tail = html[m.end():m.end() + 600]
        pm, im = PUB_RE.search(tail), IMP_RE.search(tail)
        out.append({"no": no, "name": name, "fid": fid,
                    "status": STATUS_MAP.get(st, st),
                    "pub": pm.group(1) if pm else "",
                    "imp": im.group(1) if im else ""})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=4, help="扫列表前 N 页（每页约 30 条）")
    ap.add_argument("--force", action="store_true", help="CFSA 可达也跑（测试）")
    a = ap.parse_args()

    if not a.force:
        from cfsa_probe import reachable
        if reachable():
            print("  CFSA 可达 → 不需要伙伴网替补，跳过")
            return 0

    from sources import guess_category
    from fetch_by_date import RELEVANT_RE

    snap = json.load(io.open(SNAP_05, encoding="utf-8"))
    have = {k.replace(" ", "") for k in snap}

    seen, scanned, rel = set(), 0, []
    for pg in range(1, a.pages + 1):
        url = BASE if pg == 1 else BASE + "index-%d.html" % pg
        html = _fetch(url)
        if not html:
            print("  第 %d 页抓不到，停止翻页" % pg)
            break
        items = parse_list(html)
        scanned += len(items)
        if not items:
            # 这些页如果都是非食安国标也可能空；继续翻页但最多 N 页
            continue
        for it in items:
            key = it["no"].replace(" ", "")
            if key in seen:
                continue
            seen.add(key)
            if RELEVANT_RE.match(it["no"]):
                rel.append(it)
        time.sleep(1.0)

    cand = [it for it in rel if it["no"].replace(" ", "") not in have]
    print("  伙伴网列表 %d 页共 %d 条食安国标，白名单相关 %d 条，库里没有的新标准 %d 条"
          % (a.pages, scanned, len(rel), len(cand)))

    added = []
    for it in cand:
        no = it["no"]
        if it["status"] in ("废止", "即将废止"):
            print("   跳过（伙伴网标%s）：%s" % (it["status"], no))
            continue
        key = no.replace(" ", "")
        snap[key] = {
            "std_no": no,
            "title": "食品安全国家标准 " + re.sub(r"^食品安全国家标准\s*", "", it["name"]),
            "category": guess_category(no, it["name"]),
            "status": it["status"] or "现行",
            "publish_date": it["pub"],
            "implement_date": it["imp"],
            "official_url": "",
            "download_allowed": False,
            "source_code": "SRC-05",
            "_via": "foodmate",
        }
        added.append(it)
        print("   新增 %-18s %s 发布 %s 实施 %s | %s"
              % (no, it["status"], it["pub"], it["imp"], it["name"][:40]))

    if added:
        json.dump(snap, io.open(SNAP_05, "w", encoding="utf-8", newline="\n"),
                  ensure_ascii=False, indent=1)
        print("  已写入 SRC-05 快照 → %d 条（原 %d）" % (len(snap), len(have)))

    try:
        json.dump({"at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                   "pages": a.pages, "scanned": scanned, "relevant": len(rel),
                   "added": [{"no": x["no"], "title": x["name"], "pub": x["pub"],
                              "imp": x["imp"], "status": x["status"]} for x in added]},
                  io.open(LOG, "w", encoding="utf-8", newline="\n"),
                  ensure_ascii=False, indent=1)
    except Exception:                                   # noqa: BLE001
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
