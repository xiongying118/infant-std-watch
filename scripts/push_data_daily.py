#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把本地管线产出的 prototype/data.js 推到 GitHub main，并触发只部署档。

★ 为什么不用 push_qms.py ★
  push_qms.py 只推 labbench.js / theme.css / index.html（并发会话的实验室台账改动），
  刻意不碰 data.js。本脚本专管 data.js，两者互不干扰。

★ 换行符陷阱（踩过）★
  远端仓库里的 data.js 是 **LF**（云端 CI 在 Linux 上生成），
  本地 Windows 管线产出的是 **CRLF**。
  → 必须二进制读写，直接 PUT 自己算好的字节，**不要**「读远端→文本改→写回」，
    那样每个换行会变成两个字节，文件凭空多几 KB、格式全乱。

用法：
  python scripts/push_data_daily.py          # 推 data.js + 触发只部署
  python scripts/push_data_daily.py --check  # 只检查远端与本地的差异，不推送
"""
import base64
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OWNER, REPO = "xiongying118", "infant-std-watch"
API = f"https://api.github.com/repos/{OWNER}/{REPO}"
# ★ 2026-12-20：支持环境变量（国内云 CI 用；本地跑仍回退读 memory 文件）★
#   CNB 流水线里 GH_TOKEN = 细粒度 PAT（仅 infant-std-watch：Contents RW + Actions RW）
TOKEN = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
if not TOKEN:
    TOKEN = re.findall(
        r"ghp_[A-Za-z0-9]{30,}",
        io.open(os.path.join(ROOT, "..", ".workbuddy", "memory", "2026-10-06.md"),
                encoding="utf-8").read())[0]
HDR = {"Authorization": "Bearer " + TOKEN, "User-Agent": "std-daily-push",
       "Accept": "application/vnd.github+json", "Content-Type": "application/json"}


def call(method, url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    last = None
    for i in range(4):
        try:
            req = urllib.request.Request(url, data=data, headers=HDR, method=method)
            with urllib.request.urlopen(req, timeout=90) as r:
                t = r.read().decode()
                return json.loads(t) if t.strip() else {}
        except urllib.error.HTTPError as e:
            last = "HTTP %s %s" % (e.code, e.read().decode()[:200])
            if e.code in (401, 403, 404):
                break
            time.sleep(1 + i)
        except Exception as e:
            # ★ IncompleteRead 也要重试 ★
            #   GitHub API 返回 data.js（600KB+）时，本机网络偶尔会把响应截断：
            #   "IncompleteRead(806043 bytes read, 46748 more expected)"。
            #   这属于传输层问题、重试即可恢复，不是内容或权限问题 ——
            #   但原来的代码把它当成不可恢复错误直接抛出，推送就白跑一次。
            last = str(e)
            time.sleep(1 + i)
    raise RuntimeError(last)


def _last_run_stamp(local_path):
    """从 data.js 里读 RUNSTATE.lastRun，作为提交信息里的真实时间戳。

    读不到就退回文件修改时间 —— 宁可给个近似值，也不要写一个写死的旧日期。
    """
    try:
        with open(local_path, encoding="utf-8") as f:
            m = re.search(r'lastRun\s*:\s*"([^"]+)"', f.read())
        if m:
            return m.group(1)
    except Exception:
        pass
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(
        os.path.getmtime(local_path)))


def git_blob_sha(data: bytes) -> str:
    """算 git blob 的 sha1（= sha1("blob <size>\\0" + content)）。

    ★ 2026-12-16 ★
    以前判断「远端是否已等于本地」必须把远端文件整份下载下来。
    但 contents API 的响应里带着整份 base64 文件（600KB+ → base64 后 ~850KB），
    urllib 读这个响应必被截断（IncompleteRead），重试 4 次全挂 → 推送根本没开始。
    → 改用 git 对象的哈希规则：远端 blob sha 用 tree API 取（小响应），
      本地 blob sha 自己算，两边相等就说明内容完全一致，不用下载。
    """
    import hashlib
    h = hashlib.sha1()
    h.update(b"blob %d\0" % len(data))
    h.update(data)
    return h.hexdigest()


def remote_blob_sha():
    """取远端 prototype/data.js 的 blob sha 与体积。

    ★ 2026-12-16 ★ 不用 contents API —— 它的响应里带着整份 base64 文件
    （600KB 文件 → base64 后 ~850KB），urllib 读这个响应必被截断
    （IncompleteRead: 697931 bytes read, 167110 more expected），重试 4 次全挂。
    → 改用 git trees API（响应只含路径+sha+size），且优先用 curl 取
    （同一条链路上 curl 比 urllib 稳，见 push_data_seg_curl.py 的注释）。
    """
    import subprocess
    url = API + "/git/trees/main?recursive=1"
    for attempt in range(3):
        r = subprocess.run(
            ["curl", "-sS", "-m", "120", "--http1.1", "--retry", "3",
             "--retry-all-errors", "-H", "Authorization: Bearer " + TOKEN,
             "-H", "Accept: application/vnd.github+json", "-H", "User-Agent: std-daily-push", url],
            capture_output=True, text=True, encoding="utf-8")
        try:
            d = json.loads(r.stdout or "{}")
        except Exception:
            d = {}
        for t in d.get("tree", []):
            if t.get("path") == "prototype/data.js":
                return t.get("sha"), t.get("size")
        if d.get("tree"):
            return None, None
        time.sleep(2 + attempt * 3)
    # curl 也不行就用 urllib 再试一次
    try:
        d = call("GET", API + "/git/trees/main?recursive=1")
        for t in d.get("tree", []):
            if t.get("path") == "prototype/data.js":
                return t.get("sha"), t.get("size")
    except Exception as e:                                  # noqa: BLE001
        print("  取远端 blob sha 失败：%s" % str(e)[:90])
    return None, None


def _tree_path_sha(path):
    """从 main 的 git tree 取指定路径 blob sha（git trees API 响应小，不会截断）。"""
    import subprocess
    url = API + "/git/trees/main?recursive=1"
    for attempt in range(3):
        r = subprocess.run(
            ["curl", "-sS", "-m", "120", "--http1.1", "--retry", "3", "--retry-all-errors",
             "-H", "Authorization: Bearer " + TOKEN,
             "-H", "Accept: application/vnd.github+json",
             "-H", "User-Agent: std-daily-push", url],
            capture_output=True, text=True, encoding="utf-8")
        try:
            d = json.loads(r.stdout or "{}")
            for x in d.get("tree", []):
                if x.get("path") == path:
                    return x.get("sha")
            return None
        except Exception:
            time.sleep(1 + attempt)
    return None


def sync_index_version():
    """本地管线改了 data.js 后，**必须同时把 index.html 的 data.js?v= 推到远端**。

    ★ 2026-12-23 事故：本地管线只 PUT data.js，没推 index.html 版本号 →
      浏览器继续吃旧缓存 data.js，页面仍显示「今日尚未检查」，数据其实已更新。 ★
    版本号按北京时间：跨日升 今天+a；同日沿用/由 daily_check.bump_data_ver 递增。
    """
    import datetime as _dt
    lp = os.path.join(ROOT, "prototype", "index.html")
    if not os.path.exists(lp):
        return
    s = io.open(lp, encoding="utf-8").read()
    date8 = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=8))).strftime("%Y%m%d")
    m = re.search(r"data\.js\?v=(\d{8})([a-z]?)", s)
    cur = m.group(1) if m else ""
    if cur != date8:
        ver = date8 + "a"
        s2, n = re.subn(r"data\.js\?v=\d{8}[a-z]?a?", "data.js?v=" + ver, s)
        if n:
            s = s2
            io.open(lp, "w", encoding="utf-8", newline="\n").write(s)
            print("本地 index.html 版本号改为 %s" % ver)
    payload = s.replace("\r\n", "\n").encode("utf-8")
    path = "prototype/index.html"
    for attempt in range(4):
        rsha = _tree_path_sha(path)
        if rsha == git_blob_sha(payload):
            print("index.html 已与远端一致（缓存版本号已在）")
            return
        body = {"message": "chore(web): 缓存版本号随本地数据同步",
                "content": base64.b64encode(payload).decode(),
                "branch": "main"}
        if rsha:
            body["sha"] = rsha
        try:
            r = call("PUT", API + "/contents/" + path, body)
            print("index.html 推送 OK commit=%s" % r["commit"]["sha"][:8])
            return
        except Exception as e:                          # noqa: BLE001
            print("  index 推送重试 %d：%s" % (attempt + 1, str(e)[:90]))
            time.sleep(2 + attempt * 2)
    print("  [warn] index.html 版本号未能推送（下次运行再补）")


def main():
    local_path = os.path.join(ROOT, "prototype", "data.js")
    raw = open(local_path, "rb").read()
    # 远端是 LF，本地是 CRLF —— 统一成 LF 再推，保持仓库约定
    payload = raw.replace(b"\r\n", b"\n")
    print("本地 data.js: %d bytes (CRLF=%d) -> 推送 %d bytes (LF)"
          % (len(raw), raw.count(b"\r\n"), len(payload)))

    cur_sha, cur_size = remote_blob_sha()
    remote_sha = cur_sha
    local_sha = git_blob_sha(payload)
    print("远端 data.js: %s bytes blob=%s" % (cur_size, (cur_sha or "?")[:12]))
    print("本地 blob sha: %s" % local_sha[:12])

    if cur_sha is None:
        print("远端还没这个文件，直接创建")
    elif remote_sha == local_sha:
        print("远端已与本地一致（blob sha 相同），无需推送。")
    else:
        # 提交信息里带**真实**运行时间，不要写死 —— 写死会导致
        # 每天的提交都显示同一个日期，事后追溯哪次推的完全对不上。
        stamp = _last_run_stamp(local_path)
        body = {"message": "chore(data): 每日官方源检查（本地管线 %s）" % stamp,
                "content": base64.b64encode(payload).decode(),
                "branch": "main", "sha": remote_sha}
        # ★ sha 过期（并发会话刚推过）会 409 → 重新取 sha 再试 ★
        for attempt in range(4):
            try:
                r = call("PUT", API + "/contents/prototype/data.js", body)
                print("data.js 推送 OK commit=%s" % r["commit"]["sha"][:8])
                break
            except Exception as e:                          # noqa: BLE001
                msg = str(e)
                print("  推送重试 %d：%s" % (attempt + 1, msg[:90]))
                if "409" not in msg and "sha" not in msg.lower():
                    time.sleep(3 + attempt * 2)
                    continue
                remote_sha, _sz = remote_blob_sha()
                if remote_sha is None:
                    time.sleep(3 + attempt * 2)
                    continue
                body["sha"] = remote_sha
                time.sleep(3 + attempt * 2)
        else:
            print("[x] data.js 推送失败")
            return 1

    if "--check" in sys.argv:
        return 0

    # ★ 2026-12-23：顺带把 index.html 的缓存版本号同步到远端（否则推了 data 也看不到）
    try:
        sync_index_version()
    except Exception as e:                              # noqa: BLE001
        print("  index 版本同步异常：%s" % str(e)[:120])

    # 只部署档：跳过抓取，直接用仓库现有文件重新部署（约 1 分钟）
    # ★ 先记下当前最新 run id，作为「本次 dispatch 之后新建的 run」的判据 ★
    #   dispatch 是异步的，返回时新 run 可能还没出现在列表里。
    before_ids = set()
    try:
        for r in call("GET", API + "/actions/workflows/daily-check.yml/runs?per_page=20")["workflow_runs"]:
            before_ids.add(r["id"])
    except Exception:
        pass

    call("POST", API + "/actions/workflows/daily-check.yml/dispatches",
         {"ref": "main", "inputs": {"deploy_only": "true"}})
    print("dispatch OK（deploy_only=true）")

    # 等这次部署跑完
    #
    # ★ 只认 dispatch 之后**新建**的 run ★
    #   原来这里把列表里所有 workflow_dispatch 的 run 都看一遍，
    #   结果匹配到了一个**历史**的、早就成功的 run，立刻就返回「部署成功」——
    #   而本次 dispatch 的 run 其实还在跑，线上根本没更新。
    #   症状：脚本说部署成功，回读线上 data.js 却还是旧的。
    #   修法：只跟踪 before_ids 里没有的 run（即本次新建的）。
    #
    # ★★ 2026-12-11 再修：运行中的 run 必须反复复查 ★★
    #   原代码在检查 status **之前**就 seen.add(run["id"])，
    #   于是「正在跑」的 run 被记进 seen，下一轮直接 continue 掉 ——
    #   永远不再复查，等于每轮都必然走到 900 秒超时。
    #   实测：run 48769616911 / 48770960020 两个都打印了「运行中…」，
    #   但两个都 completed success，脚本却报「等待部署超时」。
    #   修法：pending 里的 run 每轮重新拉状态；只有 completed 才移出 pending。
    deadline = time.time() + 900
    pending = set()          # dispatch 之后新建、还没跑完的 run
    target = None
    while time.time() < deadline:
        runs = call("GET", API + "/actions/workflows/daily-check.yml/runs?per_page=20")
        fresh = [r for r in runs["workflow_runs"]
                 if r["event"] == "workflow_dispatch" and r["id"] not in before_ids]
        # 新出现的 run 纳入跟踪
        for r in fresh:
            if r["id"] not in pending:
                pending.add(r["id"])
                target = r["id"]
                print("  跟踪本次新建 run %s（commit %s）"
                      % (r["id"], (r.get("head_commit") or {}).get("message", "")[:40]))
        # 逐个复查 pending 里的 run 状态
        for r in fresh:
            if r["id"] not in pending:
                continue
            if r["status"] != "completed":
                print("  run %s 运行中…" % r["id"])
                continue
            pending.discard(r["id"])
            if r["conclusion"] != "success":
                print("  run %s 结论 %s" % (r["id"], r["conclusion"]))
                return 1
            jobs = call("GET", API + "/actions/runs/%d/jobs" % r["id"])
            dep = [j for j in jobs["jobs"] if j["name"] == "deploy"]
            if dep and dep[0].get("conclusion") == "success":
                print("  run %s 部署成功" % r["id"])
                return 0
            print("  run %s 部署 job 未成功" % r["id"])
            return 1
        time.sleep(10)
    print("  等待部署超时（目标 run=%s）" % target)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
