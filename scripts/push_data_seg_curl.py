# -*- coding: utf-8 -*-
"""段推送兜底（网络层不稳）：curl 多源下载远端 data.js → 替换指定段 → API 上传。

urllib 直连 contents API 在这条链路上反复 IncompleteRead（读到一半断），
curl 走同一 CDN 正常，所以下载交给 curl，上传用 API。
下载源依次尝试：raw.githubusercontent → github.com/raw → jsDelivr。
"""
import base64
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOK = os.environ.get("GITHUB_TOKEN", "")
B = "https://api.github.com/repos/xiongying118/infant-std-watch"
SOURCES = [
    "https://raw.githubusercontent.com/xiongying118/infant-std-watch/main/prototype/data.js",
    "https://github.com/xiongying118/infant-std-watch/raw/main/prototype/data.js",
    "https://cdn.jsdelivr.net/gh/xiongying118/infant-std-watch@main/prototype/data.js",
]

spec = importlib.util.spec_from_file_location(
    "pds", os.path.join(ROOT, "scripts", "push_data_seg.py"))
pds = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pds)


def sh(args):
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8")


def download(cache):
    for u in SOURCES:
        print("  尝试", u.split("/")[2])
        r = sh(["curl", "-sL", "--max-time", "150", "--retry", "3",
                "--retry-all-errors", u, "-o", cache])
        if r.returncode == 0 and os.path.exists(cache) and os.path.getsize(cache) > 200000:
            raw = open(cache, "rb").read().decode("utf-8", "ignore")
            if "STDWATCH_DATA" in raw:
                print("  下载成功 %d 字节" % os.path.getsize(cache))
                return True
        print("  失败/不完整")
    return False


def put(content_bytes, msg):
    r = sh(["curl", "-sL", "--max-time", "90", "--retry", "3", "--retry-all-errors",
            "-H", "Authorization: Bearer " + TOK,
            "-H", "Accept: application/vnd.github+json",
            B + "/contents/prototype/data.js"])
    m = re.search(r'"sha"\s*:\s*"([0-9a-f]{40})"', r.stdout or "")
    if not m:
        print("[x] 取 sha 失败")
        return False
    body = json.dumps({
        "message": msg,
        "content": base64.b64encode(content_bytes).decode(),
        "branch": "main", "sha": m.group(1),
    }).encode()
    for k in range(5):
        try:
            req = urllib.request.Request(B + "/contents/prototype/data.js", data=body, method="PUT",
                                         headers={"Authorization": "Bearer " + TOK,
                                                  "Accept": "application/vnd.github+json",
                                                  "Content-Type": "application/json",
                                                  "User-Agent": "seg-curl"})
            res = json.loads(urllib.request.urlopen(req, timeout=120).read().decode())
            print("已推送 →", res["content"]["sha"][:12])
            return True
        except Exception as e:                              # noqa: BLE001
            print("  上传重试 %d：%s" % (k + 1, str(e)[:70]))
            time.sleep(3)
    return False


def main():
    keys = sys.argv[1:] or ["STD"]
    # ★ 2026-12-13 用户：「同样的错误你不能设置规则避免重复犯吗」★
    #   推送前强制自检，任何一条不过直接中止，不再靠"下次注意"。
    chk = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "pre_push_check.py"),
                          "--strict"], capture_output=True, text=True, encoding="utf-8")
    print(chk.stdout.strip()[-1500:])
    if chk.returncode != 0:
        print("[x] 自检未通过，已中止推送")
        return 1
    cache = os.path.join(ROOT, "prototype", "_remote_data.js")
    if not download(cache):
        return 1
    remote = open(cache, "rb").read().decode("utf-8", "ignore")
    local = open(os.path.join(ROOT, "prototype", "data.js"), "rb").read().decode("utf-8")

    merged = remote
    for key in keys:
        ls = pds.seg(local, key)
        rs = pds.seg(merged, key)
        if not ls or not rs:
            print("[x] 缺段", key, bool(ls), bool(rs))
            return 1
        merged = merged[:rs[0]] + local[ls[0]:ls[1]] + merged[rs[1]:]
        print("  %s：%d → %d 字符" % (key, rs[1] - rs[0], ls[1] - ls[0]))

    out = os.path.join(ROOT, "prototype", "_merged_data.js")
    open(out, "wb").write(merged.encode("utf-8"))
    chk = ("global.window={};require(%r);const d=global.window.STDWATCH_DATA;"
           "if(!d||!d.STD){console.error('FAIL');process.exit(1);}"
           "const bad=d.STD.filter(s=>/indexSearch/.test(s.url||'')).length;"
           "console.log('OK STD='+d.STD.length+' 残留接口链接='+bad);" % out)
    r = sh(["node", "-e", chk])
    print(r.stdout.strip() or r.stderr.strip())
    if r.returncode != 0:
        return 1
    return 0 if put(open(out, "rb").read(),
                    "data: 官方链接从 indexSearch 接口改为可读检索页（task=index）") else 1


if __name__ == "__main__":
    sys.exit(main())
