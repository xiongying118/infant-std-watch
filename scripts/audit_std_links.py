# -*- coding: utf-8 -*-
"""全量体检标准清单的官方链接（找出点开 404 的 staticPages 死链）。

★ 2026-12-22 背景（用户截图：点「官方页」出 CFSA 404 File not found, sorry!）★
  CFSA 检索接口返回的 ID 有一部分（约 49 条，2022 年后的新版居多）并没有
  对应的 staticPages/<ID>.html 页面（实测 HTTP 404 / 占位页 File not found）；
  另有 general_refs 来的标准只有 `db?task=index&keyword=<号>` 假链接
  （实测 Vue 不读 keyword，打开只是首页）。
  → 修复表：data/link_fixes.json（标准号 → 可用链接；无静态页的用
    db?type=2&guid=<GUID>，前端 offLink 会转成官方检索首页并提示输入标准号）。
  → 防错：sync_std_to_proto.py 生成 rows 时强制套 link_fixes；
          pre_push_check.py [8] 拦截 keyword 假链 / dead GUID / 与表不一致。

本脚本用于事后人工复核 / 刷新修复表（本机直连 CFSA 执行，不走云端）：
    python scripts/audit_std_links.py            # 只报告
    python scripts/audit_std_links.py --json out.json
"""
import argparse
import io
import json
import os
import re
import subprocess
import sys
import concurrent.futures as cf

import requests
import urllib3

urllib3.disable_warnings()
sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATAJS = os.path.join(ROOT, "prototype", "data.js")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120 Safari/537.36"}


def load_std():
    code = ("global.window={};require(process.argv[1]);const d=window.STDWATCH_DATA;"
            "console.log(JSON.stringify(d.STD.map(s=>({no:s.no,title:s.title,cat:s.cat,url:s.url}))))")
    r = subprocess.run(["node", "-e", code, DATAJS], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        raise SystemExit("node 解析 data.js 失败：" + r.stderr[:300])
    return json.loads(r.stdout)


def check(s):
    u = (s.get("url") or "").strip()
    if not u:
        return (s, "EMPTY", 0, "")
    if "type=2&guid=" in u:
        return (s, "OK", 0, "")          # 前端 offLink 会转成官方检索首页（不是直开）
    try:
        resp = requests.get(u, headers=UA, timeout=25, verify=False, allow_redirects=True)
        t = resp.text or ""
        low = t[:4000].lower()
        if ("file not found" in low or "页面不存在" in t[:4000]
                or resp.status_code >= 400):
            return (s, "404" if resp.status_code == 404 or "file not found" in low else ("HTTP%d" % resp.status_code),
                    resp.status_code, t[:80])
        if "keyword=" in u and "sppt.cfsa.net.cn" in u:
            # keyword 深链实测只打开首页（没有检索结果）
            return (s, "KWHOME", resp.status_code, "")
        return (s, "OK", resp.status_code, "")
    except Exception as e:                              # noqa: BLE001
        return (s, "ERR:" + type(e).__name__, 0, str(e)[:80])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default="")
    a = ap.parse_args()
    std = load_std()
    bad = []
    with cf.ThreadPoolExecutor(max_workers=10) as ex:
        for s, st, code, extra in ex.map(check, std):
            if st != "OK":
                bad.append({"no": s["no"], "cat": s["cat"], "verdict": st,
                            "code": code, "url": s.get("url", ""),
                            "title": s.get("title", ""), "extra": extra})
                print("BAD", s["no"], st, code, (s.get("url") or "")[:90], "|", s.get("title", "")[:36], flush=True)
    print("DONE total %d bad %d" % (len(std), len(bad)))
    if a.json:
        io.open(a.json, "w", encoding="utf-8").write(json.dumps(bad, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
