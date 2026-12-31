# -*- coding: utf-8 -*-
"""推送前自检：把 2026-12-11~13 踩过的坑，全部变成硬断言。

★ 为什么要有这个（用户原话：「同样的错误你不能设置规则避免重复犯吗」）★
  这两天同一个数据被反复改坏、我又反复手工修：
    1) 抓取不全 → 清单从 382 掉到 363，两条新标准 + 1 条勘误消失
    2) 今日更新把「总局公告」当成「新增标准」
    3) 「已替代」跨对象串组（钙下面写丙酸、蛋白质下面写 α-淀粉酶）
    4) 「已替代」列一堆 2003 年的老版本
    5) theme.css 改了没升 ?v= → 页面样式塌成竖排
  → 这些都不该靠"下次注意"，全部写死成检查，任何一条不过就不许推。

用法：
  python scripts/pre_push_check.py            # 只看
  python scripts/pre_push_check.py --strict   # 有失败就 exit 1（推送脚本用它）
"""
import argparse
import io
import json
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "prototype", "data.js")
HTML = os.path.join(ROOT, "prototype", "index.html")

# 基线（2026-12-13 稳定后的真实值）。只许涨，不许悄悄跌。
# 2026-12-18：剔除 5 条废止 + 团标自然变动后稳定在 376
BASELINE_STD = 328  # 2026-12-22 剔除 49 条无关标准（非婴幼儿食品/乳品相关）后
BASELINE_ERATA = 63  # 2026-12-31 起为 63（含 GB 5009.22-2026 的 12-22 勘误）
STD_NO_RE = re.compile(r"^(?:GB|GB/T|JJF|JJG)\s*\d")

fails, warns = [], []


def bad(msg):
    fails.append(msg)
    print("  ✗ " + msg)


def ok(msg):
    print("  ✓ " + msg)


def warn(msg):
    warns.append(msg)
    print("  ! " + msg)


def load():
    ns = {}
    src = io.open(DATA, encoding="utf-8").read()
    # 用 node 更稳（data.js 是 JS 字面量）
    import subprocess
    r = subprocess.run(
        ["node", "-e",
         "global.window={};require(process.argv[1]);"
         "const d=global.window.STDWATCH_DATA||{};"
         "console.log(JSON.stringify({n:(d.STD||[]).length,"
         "e:(d.ERATA||[]).length,g:(d.REFGROUPS||[]).length,"
         "today:(d.RUNSTATE&&d.RUNSTATE.today)||null,"
         "erata:(d.ERATA||[]).map(x=>[x.no,x.erataDate,x.stdName||'']),"
         "refs:(d.REFGROUPS||[]).map(g=>[g.g,(g.items||[]).map(i=>[i.no,i.olds||'',i.validity||'',i.altsSoon||''])]),"
         "std:(d.STD||[]).map(s=>[s.no,s.status,s.impState,s.imp])}))",
         DATA],
        capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        raise SystemExit("data.js 解析失败：" + (r.stderr or "")[:300])
    return json.loads(r.stdout)


def check_size(d):
    print("\n[1] 体量（防抓取不全导致缩水）")
    if d["n"] >= BASELINE_STD:
        ok("STD = %d（基线 %d）" % (d["n"], BASELINE_STD))
    else:
        bad("STD 只有 %d，低于基线 %d —— 抓取不全，禁止推送" % (d["n"], BASELINE_STD))
    if d["e"] >= BASELINE_ERATA:
        ok("ERATA = %d（基线 %d）" % (d["e"], BASELINE_ERATA))
    else:
        bad("ERATA 只有 %d，低于基线 %d" % (d["e"], BASELINE_ERATA))


def check_today(d):
    print("\n[2] 今日更新只能是真标准（公告不算 / 必须当前在册）")
    t = d.get("today") or {}
    news = t.get("new") or []
    bads = [x.get("no", "") for x in news if not STD_NO_RE.match(str(x.get("no", "")).strip())]
    if bads:
        bad("today.new 里有非标准号：%s" % "、".join(bads[:3]))
    else:
        ok("today.new %d 条，全部是标准号" % len(news))
    # ★ 2026-12-21 用户：「这些标准都过期了，新增什么啊？」★
    #   GB 5413.18-2010 / 5413.20-2013 / 5413.30-2010 / 5413.31-2013 / 5420-2010
    #   是被新版替代的旧版，快照里状态仍写「现行」→ 被报成今日新增；
    #   可它们根本不在 STD 里。硬断言：today 的每一条都必须是当前 STD 在册标准。
    std_set = {str(x[0]).replace(" ", "") for x in d.get("std", [])}
    ghost = [x.get("no", "") for x in news
             if str(x.get("no", "")).replace(" ", "") not in std_set]
    if ghost:
        bad("today.new 里有不在现行清单 STD 的旧版/废止标准 %d 条：%s"
            % (len(ghost), "、".join(ghost[:5])))
    else:
        ok("today.new 全部在现行清单 STD 内")
    ghost2 = [x.get("no", "") for x in (t.get("changed") or [])
              if str(x.get("no", "")).replace(" ", "") not in std_set
              and x.get("to") != "废止"]
    if ghost2:
        bad("today.changed 里有不在现行清单 STD 的条目：%s" % "、".join(ghost2[:5]))
    else:
        ok("today.changed 全部在现行清单 STD 内（或为废止变更）")
    # ★ 2026-12-16 用户：「这个是什么啊，是今天更新的吗」★
    #   chg 里出现 from==to（现行→现行）说明状态归一没做，弹窗会把"没变"当"更新"。
    chg = t.get("changed") or []
    same = [x for x in chg if (x.get("from") or "") == (x.get("to") or "")
            and "实施日期" not in (x.get("detail") or "") and x.get("from")]
    if same:
        bad("today.changed 有「同值变更」%d 条（from==to，应归一化排除）：%s"
            % (len(same), "、".join("%s %s→%s" % (x.get("no"), x.get("from"), x.get("to"))
                                  for x in same[:3])))
    else:
        ok("today.changed %d 条，无同值假变更" % len(chg))


def check_erata_recent(d):
    print("\n[3] 勘误近 20 天不该为空（有就显示）")
    import datetime as dt
    today = dt.date.today()
    near = [x for x in d["erata"]
            if x[1] and (today - dt.date.fromisoformat(x[1][:10])).days <= 20]
    if near:
        ok("近 20 天勘误 %d 条，如 %s（%s）" % (len(near), near[0][0], near[0][1]))
    else:
        warn("近 20 天没有勘误 —— 若快照里其实有，就是 KPI 口径出问题了")


def check_erata_vs_snapshot(d):
    """快照里有近 20 天勘误 → data.js 里必须也有。

    ★ 2026-12-13 真实事故：远端 ERATA 段被覆盖成 61 条（少了 12-01 的修改单），
      而本地快照 62 条 —— 页面「20 天内勘误」从 1 变 0，用户直接看到"勘误不见了"。
      只检查"ERATA >= 60"是拦不住的，必须跟快照逐条对齐。
    """
    print("\n[3b] 勘误段与快照对齐")
    import datetime as dt
    snap_p = os.path.join(ROOT, "data", "snapshots", "erata_latest.json")
    try:
        snap = json.load(io.open(snap_p, encoding="utf-8"))
    except Exception:                                   # noqa: BLE001
        warn("读不到 erata_latest.json，跳过")
        return
    today = dt.date.today()
    def near(lst, key):
        out = []
        for x in lst:
            dv = x.get(key) or ""
            try:
                if (today - dt.date.fromisoformat(dv[:10])).days <= 20:
                    out.append(x.get("no"))
            except Exception:                           # noqa: BLE001
                continue
        return out
    sn = near(snap, "erataDate")
    dn = near([{"no": x[0], "erataDate": x[1]} for x in d["erata"]], "erataDate")
    if len(dn) < len(sn):
        bad("快照近 20 天有 %d 条勘误，data.js 只有 %d 条 —— 段被旧版覆盖了" % (len(sn), len(dn)))
    else:
        ok("近 20 天勘误 快照 %d 条 / data.js %d 条，一致" % (len(sn), len(dn)))


def check_erata_vs_before(d):
    """与「抓取前那一版 data.js」对齐：勘误/修改单只能增，不能悄悄少。

    ★ 2026-12-31 事故：云端 crawl_erata 在「修改单返回 0 条 → 沿用旧快照」分支里
      引用了未定义的 counts → NameError → 整个 crawl_erata 中断，
      _erata_fresh.json / erata_latest.json 都没写 → build_erata_js 拿仓库里 11-05
      的旧快照（187 条）重建 → ERATA 63→62：GB 5009.22-2026 的 12-22 勘误消失，
      首页「20 天内勘误/修改单」从 1 变 0。
      原有 [3b] 只比「本次快照」—— 快照本身也旧 → 拦不住。
      → 必须跟上一版 data.js 比：上版有的勘误/修改单，这版不许少。
    """
    print("\n[3c] 勘误段与上一版 data.js 对齐（不许悄悄少条目）")
    prev = os.environ.get("STDWATCH_PREV_DATA") or "/tmp/data_before.js"
    if not os.path.exists(prev):
        warn("找不到上一版 data.js（%s），跳过" % prev)
        return
    import subprocess
    r = subprocess.run(
        ["node", "-e",
         "global.window={};require(process.argv[1]);"
         "const d=global.window.STDWATCH_DATA||{};"
         "console.log(JSON.stringify((d.ERATA||[]).map(x=>[x.no,x.erataDate,x.sec||''])))",
         prev],
        capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        warn("上一版 data.js 解析失败，跳过")
        return
    old = json.loads(r.stdout)
    cur = {(x[0], x[1]) for x in d["erata"]}
    missing = [x for x in old if (x[0], x[1]) not in cur]
    if missing:
        bad("比上一版少了 %d 条勘误/修改单：%s" % (
            len(missing),
            "；".join("%s %s %s" % (m[0], m[1], m[2]) for m in missing[:5])))
    else:
        ok("上一版 %d 条勘误/修改单 / 这一版 %d 条，无缺失" % (len(old), len(d["erata"])))


def check_olds(d):
    print("\n[4] 「已替代」必须有依据、且只留一条、不串对象")
    pooled = os.path.join(ROOT, "data", "official_relations.json")
    try:
        rel = json.load(io.open(pooled, encoding="utf-8"))
    except Exception:                                   # noqa: BLE001
        rel = {}
    repl = rel.get("replaces") or {}
    newer_all = rel.get("newer_all") or {}
    try:
        man = json.load(io.open(os.path.join(ROOT, "data", "manual_relations.json"),
                                encoding="utf-8")).get("replaces") or {}
    except Exception:                                   # noqa: BLE001
        man = {}
    man_keys = {k.replace(" ", "") for k in man}

    cnt = 0
    for gname, items in d["refs"]:
        for it in items:
            no, olds, validity = it[0], it[1], it[2]
            if not olds:
                continue
            cnt += 1
            parts = [p for p in re.split(r"[、,]", olds) if p.strip()]
            if len(parts) > 1:
                bad("%s 的已替代列了 %d 个（应只留最近一条）" % (no, len(parts)))
            for o in parts:
                o = o.strip()
                backed = (o in (repl.get(no) or [])
                          or no.replace(" ", "") in [x.replace(" ", "") for x in (newer_all.get(o) or [])]
                          or no.replace(" ", "") in man_keys)
                # 同主号、年份更早 → 这是 build_refgroups 的兜底规则，属合法依据
                mm = re.match(r"^(.*)-(\d{4})$", o.strip())
                mn = re.match(r"^(.*)-(\d{4})$", no.strip())
                if (mm and mn and mm.group(1).replace(" ", "") == mn.group(1).replace(" ", "")
                        and int(mm.group(2)) < int(mn.group(2))):
                    backed = True
                if not backed:
                    bad("%s 的已替代「%s」没有任何官方/人工依据（跨对象串组）" % (no, o))
    ok("带已替代的条目 %d 条，已逐条核对依据" % cnt if cnt else "无已替代条目")


def check_versions():
    print("\n[5] 资源版本号（防缓存导致样式/数据不更新）")
    html = io.open(HTML, encoding="utf-8").read()
    import time
    for asset in ("theme.css", "data.js"):
        m = re.search(r'%s\?v=(\d{8}[a-z]?)' % re.escape(asset), html)
        fp = os.path.join(ROOT, "prototype", asset)
        if not m or not os.path.exists(fp):
            bad("index.html 未引用 %s 的版本号" % asset)
            continue
        ver = m.group(1)
        # ★★ 2026-12-23 事故：云端 checkout 会把**所有文件**的 mtime 刷成今天，
        #   theme.css 没改动也被判「版本号 20261220a 早于文件修改日期 20261223」
        #   → 新加的 --strict 步骤把今天所有运行全拦死（页面显示「今日尚未检查」）★
        #   区分：CI（GITHUB_ACTIONS=true）看 git 是否真的改了该文件；本机看 mtime。
        if os.environ.get("GITHUB_ACTIONS") == "true":
            import subprocess as _sp
            import datetime as _dt
            r = _sp.run(["git", "status", "--porcelain", "--", "prototype/" + asset],
                        cwd=ROOT, capture_output=True, text=True)
            dirty = bool((r.stdout or "").strip())
            today8 = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=8))).strftime("%Y%m%d")
            if not dirty:
                ok("%s?v=%s（本次未改动，跳过 mtime 比对）" % (asset, ver))
            elif ver[:8] < today8:
                bad("%s 本次有改动但版本号 %s 早于今天 %s —— 浏览器会吃缓存" % (asset, ver, today8))
            else:
                ok("%s?v=%s（本次有改动，版本号已到 %s）" % (asset, ver, today8))
            continue
        mtime = time.strftime("%Y%m%d", time.localtime(os.path.getmtime(fp)))
        if ver[:8] < mtime:
            bad("%s 版本号 %s 早于文件修改日期 %s —— 浏览器会吃缓存" % (asset, ver, mtime))
        else:
            ok("%s?v=%s（文件 %s）" % (asset, ver, mtime))


def check_kpi(d):
    print("\n[6] KPI 与数据实算一致（防口径打架）")
    import datetime as dt
    today = dt.date.today()
    # 与页面 kpiRefNos() 同口径：items ∪ altsSoon ∪ 通用标准(general)
    refs = set()
    for _, items in d["refs"]:
        for it in items:
            refs.add(str(it[0]).replace(" ", ""))
            if len(it) > 3 and it[3]:
                for m in re.findall(r"GB\/?T?\s*[\d.]+-\d{4}", str(it[3])):
                    refs.add(m.replace(" ", ""))
    # （已撤：通用标准不属「通则引用标准 67 项」范围内）
    soon = []
    for no, st, impstate, imp in d["std"]:
        if impstate != "即将实施" or not imp:
            continue
        try:
            days = (dt.date.fromisoformat(imp[:10]) - today).days
        except Exception:                               # noqa: BLE001
            continue
        if 0 <= days <= 365 and no.replace(" ", "") in refs:
            soon.append(no)
    print("     一年内换版（通则范围）实算 = %d" % len(soon))
    print("     （页面 KPI 卡应显示同一个数；不等就是口径又分叉了）")
    if len(soon) == 0:
        warn("通则范围内一年内换版为 0 —— 与 6 条的实际不符就说明范围/数据异常")


def check_scope(d):
    print("\n[7] 范围：与婴幼儿食品/乳品无关的标准不得进入清单")
    import json as _json
    ex_p = os.path.join(ROOT, "data", "scope_exclude.json")
    try:
        ex = _json.load(io.open(ex_p, encoding="utf-8"))
    except Exception:                                   # noqa: BLE001
        ex = {}
    if not isinstance(ex, dict) or not ex:
        warn("读不到 data/scope_exclude.json，跳过范围检查")
        return
    hit = [str(x[0]) for x in d.get("std", []) if str(x[0]) in ex]
    if hit:
        bad("STD 里有排除名单内的无关标准 %d 条：%s" % (len(hit), "、".join(hit[:5])))
    else:
        ok("STD %d 条，无排除名单内的无关标准（名单 %d 条）" % (len(d.get("std", [])), len(ex)))


def check_links(d):
    print("\n[8] 官方链接：不许再出现点开 404 / 打不开的 cfsa 假链接")
    import json as _json
    p = os.path.join(ROOT, "data", "link_fixes.json")
    try:
        fixes = _json.load(io.open(p, encoding="utf-8"))
    except Exception:                                   # noqa: BLE001
        fixes = {}
    if not isinstance(fixes, dict) or not fixes:
        warn("读不到 data/link_fixes.json，跳过链接检查")
        return
    # 没静态页的 GUID：link_fixes 里修成 db?type=2&guid=… 的
    dead_guids = set()
    for v in fixes.values():
        m = re.search(r"type=2&guid=([0-9A-Fa-f-]+)", str(v))
        if m:
            dead_guids.add(m.group(1).upper())
    bads = []
    # 重新从 data.js 取 url（load() 的 std 没带 url）
    import subprocess
    r = subprocess.run(["node", "-e",
        "global.window={};require(process.argv[1]);const d=window.STDWATCH_DATA;"
        "console.log(JSON.stringify((d.STD||[]).map(s=>[s.no,s.url||''])))", DATA],
        capture_output=True, text=True, encoding="utf-8")
    rows = json.loads(r.stdout or "[]")
    for no, u in rows:
        if "sppt.cfsa.net.cn" not in u:
            continue
        if "task=indexSearch" in u:
            bads.append("%s 还是 indexSearch 数据接口" % no); continue
        if "keyword=" in u:
            bads.append("%s 是搜不出标准的 keyword 假链接" % no); continue
        m = re.search(r"/staticPages/([0-9A-Fa-f-]+)\.html", u)
        if m and m.group(1).upper() in dead_guids:
            bads.append("%s 的 staticPages/%s 实测 404" % (no, m.group(1)))
        if no in fixes and u != fixes[no]:
            bads.append("%s 链接与 link_fixes.json 不一致" % no)
    if bads:
        bad("官方链接异常 %d 条：%s" % (len(bads), "；".join(bads[:4])))
    else:
        ok("cfsa 链接全部为可用形态（静态详情页 / POST 型转官方检索页），无 404 链接")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--strict", action="store_true")
    a = ap.parse_args()
    print("== 推送前自检 ==")
    d = load()
    check_size(d)
    check_today(d)
    check_erata_recent(d)
    check_erata_vs_snapshot(d)
    check_erata_vs_before(d)
    check_olds(d)
    check_versions()
    check_kpi(d)
    check_scope(d)
    check_links(d)

    print()
    if fails:
        print("[x] 有 %d 项不通过，**禁止推送**：" % len(fails))
        for x in fails:
            print("    - " + x)
        return 1 if a.strict else 0
    print("[OK] 全部通过%s" % ("（%d 条提示）" % len(warns) if warns else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
