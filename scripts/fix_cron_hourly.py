# -*- coding: utf-8 -*-
"""把远端 workflow 的 cron 改成「每小时一次」，靠 job 内的当日去重保证每天只抓一次。

★ 为什么（2026-12-12）★
  昨天把 cron 挪到 UTC 22:07 / 00:07（北京 06:07 / 08:07）错峰，
  结果 12-12 一整天**一次都没触发**（GitHub 侧连 run 记录都没有，
  workflow state 仍是 active）—— 说明单点 cron 只要丢一次，当天就全空。
  改成每小时一个触发点：任意一次触达就能跑，跑过之后其余 23 次在
  30 秒内被 `dup` 步骤跳过，额度代价约 +12 分钟/天。
"""
import base64
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

import yaml

sys.stdout.reconfigure(encoding="utf-8")
TOK = os.environ["GITHUB_TOKEN"]
B = "https://api.github.com/repos/xiongying118/infant-std-watch"
PATH = ".github/workflows/daily-check.yml"


def sh(a):
    return subprocess.run(a, capture_output=True, text=True, encoding="utf-8")


def curl_get(url, accept="application/vnd.github.raw"):
    return sh(["curl", "-sL", "--max-time", "90", "--retry", "3", "--retry-all-errors",
               "-H", "Authorization: Bearer " + TOK, "-H", "Accept: " + accept, url])


def main():
    raw = curl_get(B + "/contents/" + PATH).stdout
    if "schedule:" not in raw:
        print("[x] 取 workflow 失败")
        return 1

    new = raw
    old_block = re.search(r"  schedule:\n(?:    #.*\n)*    - cron: '7 22 \* \* \*'\n"
                          r"    - cron: '7 0 \* \* \*'\n", new)
    if old_block:
        new = new.replace(old_block.group(0),
                          "  schedule:\n"
                          "    # 2026-12-12：单点 cron 丢一次就整天不跑（实测 12-12 零触发），\n"
                          "    # 改为每小时一个触发点；抓到过之后其余时段由 job 里的\n"
                          "    # 「当日去重」步骤 30 秒内跳过，不重复烧额度。\n"
                          "    - cron: '7 * * * *'\n")
    else:
        # 兜底：直接换掉所有 cron 行
        new = re.sub(r"(  schedule:\n)(?:    - cron: .*\n)+",
                     "  schedule:\n    - cron: '7 * * * *'\n", new, count=1)

    if new == raw:
        print("[!] 没变化，检查 cron 行是否还是旧值")
        return 1

    d = yaml.safe_load(new)
    trig = d.get(True) or d.get("on")
    crons = [c["cron"] for c in trig["schedule"]]
    print("YAML 合法 ✓ cron:", crons)
    if crons != ["7 * * * *"]:
        print("[x] cron 未按预期写入")
        return 1

    sha = re.search(r'"sha"\s*:\s*"([0-9a-f]{40})"',
                    curl_get(B + "/contents/" + PATH, "application/vnd.github+json").stdout)
    if not sha:
        print("[x] 取 sha 失败")
        return 1
    body = json.dumps({
        "message": "ci: cron 改每小时触发（单点 cron 丢一次就整天不跑）+ 保留当日去重",
        "content": base64.b64encode(new.encode("utf-8")).decode(),
        "branch": "main", "sha": sha.group(1),
    }).encode()
    for k in range(5):
        try:
            req = urllib.request.Request(B + "/contents/" + PATH, data=body, method="PUT",
                                         headers={"Authorization": "Bearer " + TOK,
                                                  "Accept": "application/vnd.github+json",
                                                  "Content-Type": "application/json",
                                                  "User-Agent": "wf"})
            res = json.loads(urllib.request.urlopen(req, timeout=90).read().decode())
            print("已推送 workflow →", res["content"]["sha"][:12])
            return 0
        except Exception as e:                              # noqa: BLE001
            print("  重试 %d：%s" % (k + 1, str(e)[:70]))
            time.sleep(3)
    return 1


if __name__ == "__main__":
    sys.exit(main())
