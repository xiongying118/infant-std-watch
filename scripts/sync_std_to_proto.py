#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把真实抓取快照同步到原型的 STD 数组。"""
import json
import io
import os
import re
import urllib.parse
from collections import Counter

BASE = os.path.dirname(os.path.abspath(__file__))
PROTO = os.path.join(BASE, "..", "prototype", "index.html")
DATAJS = os.path.join(BASE, "..", "prototype", "data.js")


def _strip_wrapper(literal: str) -> str:
    """从 "const XXX = [...]" 里取出纯数组字面量。

    ★ 两个坑都踩过（2026-10-06）★
      1. 别用 lstrip("const ") 之类的链式 strip —— str.lstrip(chars)
         按**字符集**匹配，会连不该吃的字符一起吃。
      2. 别用 rindex("]") 找结尾 —— literal 是从拼接串里截出来的，
         它后面还跟着 REFGROUPS / ERATA / ALERTS / ... 整块数据，
         rindex 会一路找到**全文最后一个 ]**，把中间所有数组
         都当成 STD 的一部分切掉（实测一刀砍掉 87 KB）。

    正确做法：从第一个 '[' 开始，**按括号配平**找对应的 ']'。
    """
    i = literal.index("[")
    depth = 0
    for k in range(i, len(literal)):
        if literal[k] == "[":
            depth += 1
        elif literal[k] == "]":
            depth -= 1
            if depth == 0:
                return literal[i:k + 1]
    raise ValueError("数组括号不配平")


def _replace_literal(js: str, name: str, literal: str) -> str:
    """把 data.js 里 `  /* ---- NAME ---- */\n  NAME: [...]` 整段换掉。

    用「注释锚点 + 括号配平」定位，不找裸 `];`——
    数组记录里也会有 `],`，按裸标记切会切在半条记录上。
    """
    anchor = "  /* ---- %s ---- */" % name
    if anchor not in js:
        raise SystemExit("[x] data.js 里找不到锚点 %s" % anchor)
    start = js.index(anchor)
    key = "\n  %s: " % name
    i = js.index(key, start) + len(key)
    while js[i] in " \n":
        i += 1
    if js[i] != "[":
        raise SystemExit("[x] %s 的值不是数组（实际是 %r）" % (name, js[i:i + 20]))
    depth = 0
    end = None
    for k in range(i, len(js)):
        if js[k] == "[":
            depth += 1
        elif js[k] == "]":
            depth -= 1
            if depth == 0:
                end = k + 1
                break
    if end is None:
        raise SystemExit("[x] %s 数组括号不配平" % name)
    # 数组后面**原本就有逗号**（对象属性分隔符），保留它即可。
    # 之前踩过两次相反的错：
    #   · 把逗号吃掉 → "Unexpected identifier 'REFGROUPS'"（缺分隔符）
    #   · 再补一个 → "Unexpected token ','"（双逗号）
    return js[:i] + _strip_wrapper(literal) + js[end:]


def _node_check(js_text: str, require_key: str = "STD"):
    """用 node 校验这段 data.js 文本能否被解析。返回 (ok, err)。

    require_key=None 时只验语法、不验字段（给单段字面量自检用）。
    """
    import subprocess
    import tempfile
    node = os.environ.get("STDWATCH_NODE", "node")
    fd, tmp = tempfile.mkstemp(suffix=".js")
    body = "global.window={};require(process.argv[1]);"
    if require_key:
        body += ("const d=window.STDWATCH_DATA;"
                 "if(!d.%s)throw new Error('%s 缺失');" % (require_key, require_key))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(js_text)
        r = subprocess.run([node, "-e", body, tmp],
                           capture_output=True, text=True, encoding="utf-8")
        if r.returncode == 0:
            return True, ""
        return False, ((r.stdout or "") + (r.stderr or ""))
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _count_std(js: str) -> int:
    """数现有 data.js 里的 STD 条数（按 `{no:` 记录数，不靠解析）。"""
    lit = _extract_old(js, "STD")
    return lit.count('{no:"') if lit else 0


def _extract_old(js: str, name: str) -> str:
    """取出 data.js 里某个键当前的数组字面量（用于长度核对）。"""
    anchor = "  /* ---- %s ---- */" % name
    if anchor not in js:
        return ""
    i = js.index("\n  %s: " % name, js.index(anchor)) + len("\n  %s: " % name)
    while js[i] in " \n":
        i += 1
    depth = 0
    for k in range(i, len(js)):
        if js[k] == "[":
            depth += 1
        elif js[k] == "]":
            depth -= 1
            if depth == 0:
                return js[i:k + 1]
    return ""


def _write_to_datajs(std_lit: str, laws_lit: str, cats_lit: str,
                      rows, dead) -> int:
    """外置形态：更新 data.js 里的 STD / LAWS / CATS。

    三段字面量由调用方**直接传入**，不在这里做二次字符串切割——
    之前靠 `body.index("\n];\n")` 从拼接串里反解，测试串一旦格式不同
    就 substring not found。传参更直白，也更好测。
    """
    js = io.open(DATAJS, encoding="utf-8").read()
    orig_len = len(js)

    # 切 LAWS 会连带吃掉后面的 CATS（两段在同一区间里），
    # 所以先切后面的 CATS，再切前面的 LAWS，避免越界。
    js2 = _replace_literal(js, "CATS", cats_lit)
    js2 = _replace_literal(js2, "LAWS", laws_lit)
    js2 = _replace_literal(js2, "STD", std_lit)

    for key in ("STD", "LAWS", "CATS"):
        if key not in js2:
            raise SystemExit("[x] 写入后 data.js 里 %s 丢失，未写盘" % key)
    # 长度守卫：不能砍掉与本次替换无关的内容。
    #
    # 逐段算"该变长多少 / 该变短多少"，再和实际净变化比。
    # ★ 不能用 abs(总差) ★
    #   团标恢复那次 STD 变长 11 KB，其他段几乎不动。
    #   如果把「变长」和「变短」都取绝对值再相加，
    #   预期就成了 +11009，而实际净变化是 -11009（因为旧文件本来更大），
    #   一比差两倍 —— 守卫把**正确**的写入拦了（2026-10-06 踩过）。
    #
    # 正确做法：净变化应当等于「变长 - 变短」。
    grew = shrank = 0
    for key, new in (("STD", std_lit), ("LAWS", laws_lit), ("CATS", cats_lit)):
        d = len(new) - len(_extract_old(js, key))
        if d > 0:
            grew += d
        else:
            shrank += -d
    actual_net = len(js2) - orig_len
    expected_net = grew - shrank
    tol = max(300, (grew + shrank) // 10)
    if abs(actual_net - expected_net) > tol:
        raise SystemExit(
            "[x] 长度变化与预期不符（原 {} → 新 {}，实际净变化 {:+}，"
            "预期 {:+}），疑似切到相邻数据块，未写盘".format(
                orig_len, len(js2), actual_net, expected_net))
        raise SystemExit(
            "[x] 长度变化与预期不符（原 {} → 新 {}，实际减少 {}，预期减少 {}），"
            "疑似切到相邻数据块，未写盘".format(
                orig_len, len(js2), actual_delta, expected_delta))

    # 逐个确认**不该动**的数据块原样还在。
    # 这比"总长度不能掉一半"可靠：STD 本身占全文 2/3，
    # 换成小得多的新内容时掉一半以上完全正常（2026-10-06 误报过）。
    untouched = ["REFGROUPS", "ERATA", "ALERTS", "SUBS", "KWS",
                 "SRCS", "HIST", "RUNSTATE", "SOONPOOL",
                 # CNAS 独立键（2026-10-07 新增）。这两个块由
                 # inject_refdata.py 负责写，本脚本只改 STD/LAWS/CATS，
                 # 必须一并断言没被动过 —— 否则区块整体被替换掉时
                 # 只有这里能发现。
                 "CNASDOCS", "CNASKINDS"]
    for key in untouched:
        a = _extract_old(js, key)
        b = _extract_old(js2, key)
        if a != b:
            raise SystemExit("[x] 数据块 {} 被意外改动（{} → {} 字符），未写盘"
                             .format(key, len(a), len(b)))

    # ★ 落盘前必须让 node 真解析一遍 ★
    #   长度和逐块比对都只能证明「没切坏」，证明不了「内容是合法 JS」。
    #   2026-10-06 踩过：内容里的引号被上游转义掉一次，
    #   生成出 `{no:/X/}/n]`，node 报 SyntaxError——
    #   而当时脚本已经把坏文件写进 data.js 了，只能靠 git checkout 回滚。
    ok, err = _node_check(js2)
    if not ok:
        raise SystemExit("[x] 替换后 data.js 不是合法 JS，未写盘：\n" + err[:400])

    # ★ 条数断崖守卫（2026-10-06）★
    #   上面所有检查都只保证「没切坏」，不保证「内容对」。
    #   实测事故：SRC-08（全国团体标准）某次抓取返回 0 条，
    #   快照被写成空 {}，重建data.js 时 33 条团标就此永久消失，
    #   而脚本全程没报任何错。
    #
    #   这跟sanity_guard.py 防的是同一类风险，但层次不同：
    #     sanity_guard —— 抓取完看条数有没有崩（每日管线里跑）
    #     本守卫      —— 重建前看新旧差多少（写盘最后一道）
    #   两道都要有：源崩了守卫会拦住，但源只崩一半（比如团标源挂、
    #   主源正常）时，只有"新旧对比"才看得出来。
    old_n = _count_std(js)
    new_n = len(rows)
    if old_n and new_n < old_n * 0.75:
        raise SystemExit(
            "[x] 条数断崖：现有 {} 条 → 本次只有 {} 条（跌 {}/{}）。"
            "多半是某个源抓空了（团标/公告类源尤其容易返回 0）。\n"
            "    先跑 scripts/crawler.py --run 确认快照，再重跑本脚本。\n"
            "    已写盘的文件未改动。".format(
                old_n, new_n, old_n - new_n, old_n))

    io.open(DATAJS, "w", encoding="utf-8").write(js2)

    hist = os.path.join(BASE, "..", "data", "superseded.json")
    json.dump([{"std_no": n, "replaced_by": r, "title": t} for n, r, t in sorted(dead)],
              io.open(hist, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print("已写入 data.js：%d 条（现行有效）" % len(rows))
    print("  分类:", dict(Counter(r["cat"] for r in rows)))
    print("  过滤掉失效 %d 条 → data/superseded.json" % len(dead))
    return 0


def _load_official():
    """官方详情页核对结果（verify_official_status.py + build_official_relations.py 产出）。

    ★ 2026-12-13 起，状态与替代关系**以官方详情页为准** ★
      之前全靠推断：没替代记录的旧标准一律当"现行"（GB 5413.21-2010 早废止了还在清单里），
      "谁替代我"用的字段还张冠李戴（GB 5009.92 被写成 5009.120）。
      官方原文「本标准代替 XXX」是硬依据，且可反向得到「谁替代了我」。
    """
    p = os.path.join(BASE, "..", "data", "official_relations.json")
    if not os.path.exists(p):
        return {}, {}, {}
    try:
        d = json.load(io.open(p, encoding="utf-8"))
        return d.get("status") or {}, d.get("replaces") or {}, d.get("newer") or {}
    except Exception:                                   # noqa: BLE001
        return {}, {}, {}


def load():
    std = {}
    # ★ SRC-06/07/08 是公告与团标类源（2026-10-03 接入）★
    #   SRC-06 市场监管总局公告 —— 食品补充检验方法（BJS）、生产许可审查细则
    #   SRC-07 工信部行业公告     —— 轻工/乳制品相关部级文件
    #   SRC-08 全国团体标准     —— T/CAB 等团标（只作参考，不作判定依据）
    # 三者的 std_no 是「总局公告 2026年第34号」这类**非标准号**，
    # 与 GB 标准号天然不冲突，但走同一套有效性管道也没问题
    # （它们 status 都是"现行"，不会被过滤）。
    for code in ("SRC-05", "SRC-02", "SRC-01", "SRC-06", "SRC-07", "SRC-08"):
        p = os.path.join(BASE, "..", "data", "snapshots", f"{code}_latest.json")
        if not os.path.exists(p):
            continue
        d = json.load(io.open(p, encoding="utf-8"))
        for key, v in d.items():
            no = v.get("std_no")
            if not no:
                continue
            # 同一标准多源时保留字段更全的那条
            if no not in std or len(v) > len(std[no]):
                std[no] = v
    gp = os.path.join(BASE, "..", "data", "general_refs.json")
    if os.path.exists(gp):
        g = json.load(io.open(gp, encoding="utf-8"))
        for no, meta in (g.get("details") or {}).items():
            if no not in std:
                std[no] = dict(meta)

    # ★★★ 2026-12-19 防缩水兜底 ★★★
    #   今天云端抓取只回 358 条（关键词表被脏词占位 + 上限截断），sync 后清单
    #   从 376 掉到 351/359，页面 KPI 全乱。抓取不全是常态，**上一版已上线的清单
    #   就是最可靠的基线**：凡上一版里有的标准，本次快照缺的，原样并入（标记 _prev）。
    #   之后 rows 构建时 _prev 条目跳过"被审计推翻"，除非官方状态明确废止。
    try:
        import subprocess
        js = os.path.join(BASE, "..", "prototype", "data.js")
        if os.path.exists(js):
            r = subprocess.run(
                ["node", "-e",
                 "global.window={};require(process.argv[1]);"
                 "const d=global.window.STDWATCH_DATA||{};"
                 "console.log(JSON.stringify((d.STD||[]).map(x=>({no:x.no,title:x.title,"
                 "cat:x.cat,status:x.status,impState:x.impState,pub:x.pub,imp:x.imp,url:x.url}))))",
                 js], capture_output=True, text=True, encoding="utf-8")
            prev = json.loads(r.stdout or "[]") if r.returncode == 0 else []
            # ★★ 2026-12-21 同一文件的重复标识去重 ★★
            #   市场监管总局同一份公告在官网会以两种标识出现：
            #   「总局公告 2026年第39号」（公告号式）与「总局公告 2026-11-23」（日期式），
            #   **指向同一个 official_url、同一份文件**。
            #   快照（SRC-06）只收录公告号式；日期式是上一版 data.js 里带进来的，
            #   于是「防缩水兜底」每次都把它并回来 → 清单里同一条公告挂两条，永远消不掉。
            #   （12-20 的 376 条基线里是干净的一条。）
            #   → 兜底并入时，凡是「标题 + 官方链接」都与现有条目完全一致的，跳过。
            #   只用「标题+链接」双条件，不单看链接 —— 不同标准可能共用同一个检索页 URL。
            #   ★ 并且**只对公告类条目生效**（no 里含「公告」）★
            #     → GB/团标永远不走这条规则，绝不会被误删；
            #       公告类条目本身就是同一份文件的多个标识，去重才是对的。
            def _is_notice(no):
                return "公告" in no

            dup_sig = {}
            for no, v in std.items():
                if not _is_notice(no):
                    continue
                u = (v.get("official_url") or "").strip()
                t = (v.get("title") or "").strip()
                if u and t:
                    dup_sig.setdefault((t, u), []).append(no)

            n_back = 0
            n_dup = 0
            for x in prev:
                no = x.get("no") or ""
                if not no or no in std:
                    continue
                t = (x.get("title") or "").strip()
                u = (x.get("url") or "").strip()
                if _is_notice(no) and t and u and (t, u) in dup_sig:
                    n_dup += 1
                    continue
                st = x.get("status") or ""
                std[no] = {
                    "std_no": no, "title": x.get("title") or "",
                    "status": "现行" if st in ("现行有效", "现行") else
                              ("即将实施" if st == "即将实施" else "现行"),
                    "category": x.get("cat") or "assoc",
                    "publish_date": x.get("pub") or "",
                    "implement_date": x.get("imp") or "",
                    "official_url": x.get("url") or "",
                    "download_allowed": False, "_prev": True,
                }
                n_back += 1
            if n_back:
                print("   兜底：上一版 data.js 并入 %d 条（本次抓取缺的）" % n_back)
            if n_dup:
                print("   兜底去重：跳过 %d 条同一文件的重复标识（标题+官方链接重复）" % n_dup)
    except Exception as e:                              # noqa: BLE001
        print("   兜底跳过：%s" % str(e)[:60])

    # ★★ 2026-12-31 全链路审计：同一份公告出现两种标识 → 统一保留「公告号式」★★
    #   市场监管总局同一份公告有两种 no：
    #     「总局公告 2026年第39号」（公告号式，主栏目解析得到）
    #     「总局公告 2026-11-23」（日期式，子栏目没有文号列，只能用日期兜底）
    #   抓取时主/子栏目谁有数据不一定 → 云端与本地在两种标识间来回漂：
    #   12-22 本地写 39号、云端写 11-23，每天都翻一次面，用户看到"名单又变了"。
    #   口径：标题+官方链接相同 = 同一份文件 → 有公告号式就留公告号式，
    #         没有公告号式（只有日期式）才留日期式；同类多个按字典序取第一个，
    #         保证云端/本地跑出来永远是同一个 no。
    def _norm_notice(std: dict) -> None:
        import re as _re
        groups: dict[tuple, list] = {}
        for no, v in list(std.items()):
            if "公告" not in str(no):
                continue
            t = (v.get("title") or "").strip()
            u = (v.get("official_url") or "").strip()
            if t and u:
                groups.setdefault((t, u), []).append(no)
        n_drop = 0
        for (_t, _u), nos in groups.items():
            if len(nos) < 2:
                continue
            doc = [n for n in nos
                   if _re.search(r"第\s*\d+\s*号|〔\s*\d{4}\s*〕", n)]
            keep = sorted(doc)[0] if doc else sorted(nos)[0]
            for n in nos:
                if n != keep and n in std:
                    del std[n]
                    n_drop += 1
        if n_drop:
            print("   公告标识归一：合并 %d 条同文件重复标识（保留公告号式）" % n_drop)

    _norm_notice(std)
    return std


def esc(s):
    return (str(s or "").replace("\\", "\\\\").replace('"', '\\"')
            .replace("\n", " ").replace("\r", " "))


def audit_validity(std: dict) -> dict:
    """核对有效性与实施状态。

    ★ 用 verify_validity2（跨标准号版）★
    旧版 verify_validity 只在同号内找新版，会漏掉整类替代关系：
        GB 5413.14-2010（维生素B12）  →  GB 5009.285-2022
    不同标准号、不同编号段，测的是同一个东西，源站两边状态都写"现行"。

    ★ 也不能用源站的 state 字段 ★
    实测 sppt 对已被替代的历史版本也标"现行"。
    """
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import verify_validity2 as V

    # 全库一起判 —— 跨标准号替代必须看到全库
    allstd = [{"std_no": no, "title": v.get("title", ""),
               "implement_date": v.get("implement_date", ""),
               "publish_date": v.get("publish_date", "")}
              for no, v in std.items()]
    res = V.audit(allstd)
    return {r["std_no"]: {
        "validity": r["validity"],
        "newer": r.get("newer") or "",
        "implement_state": r["implement_state"],
        "implement_desc": r["implement_desc"],
    } for r in res}


# ★ 二级细分规则独立在 detect_rules.py ★
#  之前内嵌在 sync 里，规则顺序被反复追加搞乱过（117 条落到其它检测方法）。
#  拆出去之后：规则集中一处、每条有注释说明为什么在这个位置、
#  改完必须跑 test_detect_rules.py 的 83 条回归用例。
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from detect_rules import sub_category      # noqa: E402


def _laws_js() -> str:
    """把法律法规与体系清单输出成 JS 数组（内嵌形态用，仍保留给旧路径）。"""
    laws_lit, cats_lit = _laws_literals()
    return ("\n/* ===== 体系标准与法律法规（静态清单，人工核对，"
            "仅给官方查询入口，不存条文）===== */\nconst LAWS = "
            + laws_lit + "\n/* 一级分类：按标准性质分；每个一级下还有二级细分"
              "（规则见 detect_rules.py） */\nconst CATS = "
            + cats_lit + "\n")


def _laws_literals():
    """返回 (LAWS 数组字面量, CATS 数组字面量)，两者都**不带** `const X =` 前缀。

    拆成独立函数是为了让外置路径能直接拿到两段纯数组，
    不必再从拼接串里反解位置。
    """
    import laws
    rows = []
    for x in laws.ALL:
        rows.append(
            '  {{no:"{no}",title:"{t}",cat:"sys",sub:"{k} · {s}",'
            'status:"现行有效",impState:"日期待定",newer:"",pub:"{pub}",imp:"",dead:"",'
            'replace:"",by:"",url:"{url}",dl:false,level:"{lv}",org:"{org}",'
            'note:"{note}",scene:"{scene}"}},'.format(
                no=esc(x["no"]), t=esc(x["org"] + " " + x["no"]),
                k=esc(laws.KIND_NAMES.get(x["kind"], x["kind"])),
                s=esc(x["scene"]), lv=esc(x["level"]), pub=esc(x.get("pub") or ""),
                url=esc(x["url"]), org=esc(x["org"]), note=esc(x["note"]),
                scene=esc(x["scene"])))
    laws_lit = "[\n" + "\n".join(rows) + "\n]"
    # ★ 2026-12-11 按官方四大类（用户提供口径）★
    #   通用标准 / 产品标准 / 生产经营规范标准 / 检验方法与规程标准
    #   体系标准、关联标准保留（用户「这两个不用改」）。
    cats_lit = ("[\n"
                '  {k:"all",name:"全部"},\n'
                '  {k:"general",name:"通用标准"},\n'
                '  {k:"product",name:"产品标准"},\n'
                '  {k:"prod",name:"生产经营规范标准"},\n'
                '  {k:"test",name:"检验方法与规程标准"},\n'
                '  {k:"sys",name:"体系标准"},\n'
                '  {k:"assoc",name:"关联标准"}\n]')
    return laws_lit, cats_lit


def official_url_for(no: str, title: str = "") -> str:
    """给没有 official_url 的标准补一个**能落到该标准**的链接。

    ★ 为什么需要这个函数 ★
      标准清单里有一部分标准**不是**从 SRC-05 快照来的 ——
      它们是解析产品通则正文里的「规范性引用文件」抽出来的（general_refs.json），
      库里没有 cfsa 的 guid，所以 official_url 是空的。

      原来的兜底是写死 `https://sppt.cfsa.net.cn:8086/db`（站点首页），
      检测员点进去面对一整个标准列表，还得自己再搜一遍标准号 ——
      2026-10-21 截图报的就是这个链接（首页 GET 又只回一个
      自动提交的空壳，于是浏览器里也可能表现为 404/异常）。

    ★ 办法：用检索页把标准号直接带过去 ★
      cfsa 的检索接口是 `db?task=indexSearch&keyword=<标准号>`，
      浏览器打开会直接列出该标准的检索结果 —— 比落到首页强得多。
      比自己编 guid 靠谱：编出来的 guid 只会得到一个空壳页。
    """
    q = re.sub(r"\s+", "", no or "")
    if not q:
        return "https://sppt.cfsa.net.cn:8086/db?task=index"
    # ★ 2026-12-22 又踩：`db?task=index&keyword=<号>` 实测浏览器打开只是首页
    #   （Vue 不读 keyword 参数）→ 不再假称「直达检索结果」，统一给官方检索首页；
    #   前端 offLink 对 cfsa 检索首页补 title「在检索框输入 <标准号> 即可」。
    #   有真实 GUID 的走 data/link_fixes.json / 快照里的 staticPages 详情页。
    return "https://sppt.cfsa.net.cn:8086/db?task=index"


def _link_fixes():
    """人工/审计确认过的官方链接修正：标准号 → 可用链接。

    ★ 2026-12-22 用户截图：点「官方页」出 CFSA 404（File not found, sorry!）★
      CFSA 检索接口给的 ID 有一部分（49 条，多为 2022 年后新版）**没有**
      对应的 staticPages/<ID>.html（实测 HTTP 404）；
      另有 14 条来自 general_refs 的标准只有 keyword 假链接。
      → 审计脚本 scripts/audit_std_links.py 全量实测后，把 63 条改成：
         · 有可开静态页的 → staticPages/<GUID>.html（10 条）
         · 没有静态页但详情接口有数据的 → db?type=2&guid=<GUID>
           （前端 offLink 识别为 cfsa POST 型 → 跳官方检索首页并提示标准号，绝不再 404）
      这张表在每次 sync 生成 rows 时强制覆盖，源里再带旧链接也顶不掉。
    """
    try:
        d = json.load(io.open(os.path.join(BASE, "..", "data", "link_fixes.json"),
                              encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:                                    # noqa: BLE001
        return {}


LINK_FIXES = _link_fixes()


# 库里已有的、但**不带任何定位信息**的 cfsa 链接（=站点首页）
_UselessUrl = re.compile(r"^https?://sppt\.cfsa\.net\.cn(?::\d+)?/db"
                         r"(?:\?task=index)?$")
# ★ 返回 JSON 的接口地址也算「等于没给」（2026-12-11）★
_BadJsonUrl = re.compile(r"/db\?task=indexSearch")


def pick_official_url(no: str, title: str, stored: str = "") -> str:
    """挑一个能落到该标准的官方链接。

    ★ 为什么要专门判「无效链接」 ★
      `stored or official_url_for(...)` 这种写法挡不住脏数据 ——
      库里这21 条存的就是 `.../db?task=index`（非空字符串），
      `or` 判定为「有值」→ 直接沿用首页，兜底逻辑永远不执行。
      实测正是如此（改了函数但链接数没变）。
      → 必须用正则识别「这个值虽然非空，但等于没给」。
    """
    s = (stored or "").strip()
    if no in LINK_FIXES:
        return LINK_FIXES[no]
    if s and not _UselessUrl.match(s) and not _BadJsonUrl.search(s):
        return s
    return official_url_for(no, title)


def _version_index(std: dict):
    """主号 → [(年份, 完整标准号)]，用于推断「被代替」的旧版。

    ★ 2026-12-12 用户：「这里的换版影响有很多都不是首版的啊，它有旧版的」★
      页面上「被代替」列一直是空的 → 前端统一显示「首次发布，无旧版」，
      连 GB 7718-2025（代替 GB 7718-2011）、GB 2762-2026（代替 2762-2025）
      这种明确换版的标准也被标成"首次发布"。
      根因：sync 的模板把 `replace:""` **写死**，从来没填过；
      CFSA 列表接口也不返回 replaces 字段。
      → 用库内同主号的历史版本推断：同主号、年份更早、取最新的一版。
    """
    idx: dict[str, list] = {}
    for no in std:
        m = re.match(r"^(.*)-(\d{4})$", (no or "").strip())
        if not m:
            continue
        base = m.group(1).replace(" ", "")
        idx.setdefault(base, []).append((int(m.group(2)), no))
    return idx


def _pick_replace(v: dict, no: str, idx: dict) -> str:
    """被代替标准：源站有就用源站的，否则按同主号旧版推断。

    ★ 空列表也是"没有" ★ 快照里大量条目存的是 `"replaces": []`，
      原来写成 `(v.get("replaces") or [""])[0]` →
      `[] or [""]` 得到 [""]，取 [0] 就是空串，**永远不会落到推断分支**，
      实测 382 条里只有 17 条带上被代替。
    """
    r = v.get("replaces")
    if isinstance(r, list):
        r = next((x for x in r if x), "")
    r = (r or "").strip()
    return r or _prev_version(no, idx)


def _prev_version(no: str, idx: dict) -> str:
    m = re.match(r"^(.*)-(\d{4})$", (no or "").strip())
    if not m:
        return ""
    base = m.group(1).replace(" ", "")
    y = int(m.group(2))
    older = [x for x in idx.get(base, []) if x[0] < y]
    return max(older)[1] if older else ""


def main():
    std = load()
    audit = audit_validity(std)

    # ★ 清单只放"现行有效"的 ★
    # 用户要求：标准清单里失效的不要放上来了。
    # 失效版本继续留在库里做 diff 基准（改了才知道），但不再进清单 ——
    # 清单是给检测员"现在该执行哪一版"用的，塞满已废止版本反而会照着错版本做。
    OFF_STATUS, OFF_REPLACES, OFF_NEWER = _load_official()
    # ★ 2026-12-22 用户：「这个与婴幼儿食品有关吗？无关的不要放进入」★
    #   清单范围 = 婴幼儿食品（配方/辅食/特膳/特医）与乳及乳制品。
    #   水产品/贝类/肉蛋/酒类/饮料/调味品/粮食/果蔬/蜂产品等「其它食品基质」专项
    #   检测方法、以及非食品类团标（托育、纺织、日化、医疗…）不进清单。
    #   名单在 data/scope_exclude.json（no → 原因），每次重建都跳过 →
    #   抓取源再抓回来也进不去（防「改了又回来」）。
    try:
        _ex = json.load(io.open(os.path.join(BASE, "..", "data", "scope_exclude.json"),
                                encoding="utf-8"))
        EXCL = _ex if isinstance(_ex, dict) else {}
    except Exception:                                    # noqa: BLE001
        EXCL = {}
    excluded = []
    dead = []
    rows = []
    vidx = _version_index(std)
    for no, v in std.items():
        if no in EXCL:
            excluded.append(no)
            continue
        a = audit.get(no, {})
        validity = a.get("validity") or (v.get("status") or "现行")
        # ★ 源站明确写「废止」的，直接出局 ★
        #
        # audit_validity 只判**替代关系**（谁取代了谁），
        # 它不看源站的 status 字段 —— 因为 sppt 对已被替代的历史版本
        # 也标「现行」（见 audit_validity 的注释），不能盲信。
        #
        # 但**平台自己标废止**是另一回事：那不是推断，是源站的事实陈述。
        # 实测 2026-11-08：SRC-08 团标平台详情接口返回 standardStatusName=废止
        # （statusName=已废止 / 注销废止），而 audit 判它「现行有效」——
        # 因为没有新版取代它，替代关系判不出来。
        # 结果：一条官方已废止的团标仍留在「现行有效」清单里，
        # 检测员可能照着它做检测。**这比漏报更危险**。
        #
        # 安全边界：只在源站 status 明确为「废止」时出局，
        # 不动「现行/即将实施」的判断（那两种仍走原有替代逻辑）。
        src_status = (v.get("status") or "").strip()
        if src_status == "废止":
            validity = "已废止"
        # ★ 官方详情页写的「废止」是硬事实，优先于推断 ★
        off_st = (OFF_STATUS.get(no) or "").strip()
        if "废止" in off_st:
            validity = "已废止"
        # ★ _prev（上一版兜底并入）的条目：审计可能因"新版本刚出现"误判替代 → 跳过
        #   除非官方状态明确废止
        if v.get("_prev") and "废止" not in (OFF_STATUS.get(no) or ""):
            validity = "现行有效"
        if validity in ("已被替代", "已废止"):
            dead.append((no, a.get("newer") or "", v.get("title") or ""))
            continue
        cat = v.get("category") or "assoc"
        rows.append({
            "no": no,
            "title": v.get("title") or "",
            "cat": cat,
            "sub": sub_category(no, v.get("title") or "", cat),
            "status": validity,
            "impState": a.get("implement_state") or "日期待定",
            # 官方「本标准代替 XXX」反推出的替代者优先；推断值只在没有官方依据时兜底
            "newer": OFF_NEWER.get(no) or a.get("newer") or "",
            "pub": v.get("publish_date") or "",
            "imp": v.get("implement_date") or "",
            "url": pick_official_url(no, v.get("title") or "",
                                       v.get("official_url") or ""),
            # 被代替：源站给了就用源站的，否则按同主号旧版推断
            "replace": (",".join(OFF_REPLACES.get(no, [])[:3])
                        or _pick_replace(v, no, vidx)),
        })
    rows.sort(key=lambda x: (x["cat"], x["sub"], x["no"]))

    lines = []
    for r in rows:
        lines.append(
            '  {{no:"{no}",title:"{title}",cat:"{cat}",sub:"{sub}",status:"{st}",'
            'impState:"{impState}",newer:"{newer}",pub:"{pub}",imp:"{imp}",dead:"",'
            'replace:"{replace}",by:"",url:"{url}",dl:false,chg:"",why:"",acts:[]}},'.format(
                no=esc(r["no"]), title=esc(r["title"]), cat=r["cat"],
                sub=esc(r["sub"]),
                st=esc(r["status"]), impState=esc(r["impState"]),
                newer=esc(r["newer"]), pub=r["pub"], imp=r["imp"], url=r["url"],
                replace=esc(r.get("replace") or "")))
    std_lit = "[\n" + "\n".join(lines) + "\n]"
    laws_lit, cats_lit = _laws_literals()
    body = ("const STD = " + std_lit + "\n"
            "/* ===== 体系标准与法律法规（静态清单，人工核对，"
            "仅给官方查询入口，不存条文）===== */\nconst LAWS = " + laws_lit
            + "\n/* 一级分类：按标准性质分；每个一级下还有二级细分"
              "（规则见 detect_rules.py） */\nconst CATS = " + cats_lit + "\n")

    # ★ 数据外置（2026-10-04起）★
    #   index.html 里的 `const STD = [...]` 已变成
    #   `const STD = (window.STDWATCH_DATA && window.STDWATCH_DATA.STD) || [];`
    #   真数据在 prototype/data.js 里。
    #   本脚本原来只认内嵌形态，遇到外置形态会：
    #     · 找不到 "const STD = [" → 走"首次注入"分支
    #     · 往页面里塞一份**第二份**字面量 STD
    #     · 然后完整性守卫发现 const CATS/ERATA 等（外置后是 || [] 形态，
    #       不含 `[`）不在 → 中止
    #   表现出来就是「改了分类规则重跑也没效果」——
    #   2026-10-06 用户截图对比发现"生产规范 5 本只显示 2 本"，
    #   根因就是它一直没写到真正的数据文件。
    #   现在：外置形态下改 data.js 里的 STD / LAWS / CATS 三段。
    #   判据用"window.STDWATCH_DATA" 全文出现，而不是只看开头 400 字——
    #   data.js 头部有约 580 字的长注释（生成命令、为什么外置等），
    #   限定开头会判错形态（踩过）。
    if os.path.exists(DATAJS) and \
            "window.STDWATCH_DATA" in io.open(DATAJS, encoding="utf-8").read():
        _rc = _write_to_datajs(std_lit, laws_lit, cats_lit, rows, dead)
        print("  按范围排除（与婴幼儿食品/乳品无关）%d 条" % len(excluded))
        return _rc

    s = io.open(PROTO, encoding="utf-8").read()
    # ★ 替换区间必须按"明确的注释锚点"切，不能找 "\n];" ★
    #   两次踩坑：
    #     1) s.index("\n];") 命中数组里某条记录的结尾 → 每跑一次多留一段旧数据，
    #        实测累积出 7 份 const LAWS，页面报 Identifier 已声明。
    #     2) 改用锚点后手工清理重复块，区间切太宽，把中间的
    #        const CATS 一起切掉了 → 标准清单整页空白（renderList 报
    #        "CATS is not defined"）。所以下面必须做完整性守卫。
    anchor = "/* ===== 通则引用标准"
    if "const STD = [" in s:
        a = s.index("const STD = [")
        b = s.index(anchor, a)
    else:
        # 首次注入：插在通则引用标准注释之前
        a = b = s.index(anchor)
    new_html = s[:a] + body + "\n" + s[b:]

    # ---- 完整性守卫：切区间可能切掉邻居，先验后写 ----
    required = ["const STD = [", "const CATS = [", "const LAWS = [",
                "const REFGROUPS = ", "const ERATA = [", "const ALERTS = [",
                "const SUBS = [", "const KWS = [", "const SRCS = [",
                "const LOGS = [", "const HIST = [",
                "function renderList", "function renderLaw", "function catName",
                "function route("]
    missing = [k for k in required if k not in new_html]
    if missing:
        print("✗ 中止：替换后缺少 {} —— 不写盘".format("、".join(missing)))
        print("  原文件保持不变。请检查替换区间。")
        raise SystemExit(1)

    io.open(PROTO, "w", encoding="utf-8").write(new_html)

    # 失效清单另存，供"标准换版历史"查询，不进界面
    hist = os.path.join(BASE, "..", "data", "superseded.json")
    json.dump([{"std_no": n, "replaced_by": r, "title": t} for n, r, t in
               sorted(dead)],
              io.open(hist, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print("已写入 {} 条（现行有效）到原型".format(len(rows)))
    print("  分类:", dict(Counter(r["cat"] for r in rows)))
    print("  实施状态:", dict(Counter(r["impState"] for r in rows)))
    print("  过滤掉失效 {} 条 → data/superseded.json".format(len(dead)))
    print("  按范围排除（与婴幼儿食品/乳品无关）{} 条".format(len(excluded)))
    for n, r, t in sorted(dead)[:6]:
        print("    {} → {}".format(n, r or "（无替代者）"))


if __name__ == "__main__":
    main()
