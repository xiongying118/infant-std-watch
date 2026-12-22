#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从真实抓取记录生成页面运行状态，并注入原型。

================================================================
★ 为什么必须有这个脚本 ★
2026-10-04 用户问"今天怎么没看到自动检查" —— 查下来是：

  1. **调度器从来没常驻运行**。scheduler_loop() 只写在代码里，
     没有任何东西拉起它，进程列表里也没有。快照最新的是
     SRC-08（昨天 21:24 手动跑的），今天 0 次。
  2. **页面在硬编码"假装检查过"**：
       - 侧栏「上次检查：今天 07:00 / 下次检查：明天 07:00」是写死的字符串
       - LOGS 那一串抓取日志是 10-03 12:xx 的历史记录，写死在 JS 里
       - SRCS 的 cnt（386 / 176 / 56 …）是当时手写的
     所以用户看到"今天 07:00 检查过"，实际根本没这回事。

  **这是比"功能缺失"更严重的问题：它在骗用户。**
  实验室会以为"今天没有变更"= "查过了，确实没变更"，
  实际是"根本没查"。

================================================================
所以本脚本做两件事：
  A. 读真实的快照/基线/日志文件，算出「上次/下次检查」与各源条数
  B. 把页面里写死的假数据换成真实的，并在**没跑过**时明确显示

设计原则：**宁可显示"未运行"，也不显示假的"已检查"**。
"""
import glob
import io
import json
import os
import time
import re
import sys
from datetime import datetime, timedelta

sys.stdout.reconfigure(encoding="utf-8")

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DATA = os.path.join(ROOT, "data")
SNAP = os.path.join(DATA, "snapshots")
PROTO = os.path.join(ROOT, "prototype", "index.html")
OUT = os.path.join(DATA, "_runstate.js")
DATAJS = os.path.join(ROOT, "prototype", "data.js")

# ---------------------------------------------------------------- 定时配置
# ★ 这里的每一个值都必须和 .github/workflows/daily-check.yml 里的
#   cron 表达式一致。改 cron 忘了改这里，页面就会显示错的频率 ——
#   2026-10-07 就踩过：cron 早改成每天一次（'7 1 * * *'），
#   但 SCHEDULE 文案和 _CRON_HOURS 还写着 09:07/17:07，
#   页面显示「每日 09:07 / 17:07」，用户以为跑两次。
#
# 真实 cron（2026-10-06 改为每天一次，省 Actions 额度）：
#   '7 1 * * *'  = UTC 01:07 = **北京时间 09:07**
#
# 如需改回一天两次：cron 改 '7,17 1,9 * * *'，
# _CRON_HOURS 改 [1, 9]，SCHEDULE 改 "每日 09:07 / 17:07"。
# 三处必须一起改。
# ★ 2026-12-11 错峰：UTC 22:07 / 00:07 = 北京 06:07 / 08:07 ★
#   原来 UTC 01:07（北京 09:07）撞全球 Actions 高峰期，实测触发延迟逐日累积
#   （11-27 09:32 → 12-10 15:11 UTC，晚 14 小时）。cron 已同步改为
#   '7 22 * * *' + '7 0 * * *'（兜底那次若当天已跑过会在 job 里跳过）。
# ★ 2026-12-14 起 cron 是 `7 * * * *`（每小时一次，UTC :07 = 北京 :07）★
#   单点 cron 丢一次就整天不跑（12-12 实测零触发），改每小时多给 24 次机会；
#   抓到过之后其余时段由 job 内的「当日去重」30 秒跳过。
# ★ 2026-12-16 用户：「改为北京时间 0:30」+ 今天 17:00 那次**没触发**（单点丢第二次）★
#   主点北京时间 00:30 = UTC 16:30；再挂 3 个凌晨兜底点（UTC 17:30/19:30/22:30 = 北京
#   01:30/03:30/06:30），dup 步骤按「当天是否已检查」判，补跑成功后其余点 30 秒跳过。
_CRON_HOURS = [16, 17, 19, 22]    # UTC 小时（分钟统一 :30）
_CRON_MINUTE = 30
_CRON_UTC_OFFSET = 8      # UTC+8

# 文案由上面两个常量拼出来，不再单独手写 —— 杜绝改了 cron 忘改文案
_CRON_CN_HOURS = sorted((h + _CRON_UTC_OFFSET) % 24 for h in _CRON_HOURS)
SCHEDULE = ("每日 00:30（漏了凌晨自动补）" if _CRON_HOURS[:1] == [16] and len(_CRON_HOURS) > 1 else
            "每小时 :%02d（当天抓过就空跑跳过）" % _CRON_MINUTE
            if len(_CRON_CN_HOURS) > 2
            else ("每日 " + " / ".join("%02d:%02d" % (h, _CRON_MINUTE)
                                       for h in _CRON_CN_HOURS)
                  if len(_CRON_CN_HOURS) > 1
                  else "每日 %02d:%02d" % (_CRON_CN_HOURS[0], _CRON_MINUTE)))

# 源 → 快照文件（与 sources.py 的 ADAPTERS 对应）
SRC_FILES = {
    "SRC-01": "SRC-01_latest.json",
    "SRC-02": "SRC-02_latest.json",
    "SRC-05": "SRC-05_latest.json",
    "SRC-06": "SRC-06_latest.json",
    "SRC-07": "SRC-07_latest.json",
    "SRC-08": "SRC-08_latest.json",
    "SRC-11": "SRC-11_latest.json",
}
EXTRA_FILES = {
    "公告": "notice_latest.json",
    "勘误与修改单": "erata_latest.json",
}

# 快照文件 → 抓取日志文案
LOG_TEXT = {
    "SRC-01_latest.json": "[SRC-01] 全国标准信息公共服务平台 gbQueryPage 抓取 %d 条",
    "SRC-02_latest.json": "[SRC-02] 国家标准全文公开系统 openstd 抓取 %d 条",
    "SRC-05_latest.json": "[SRC-05] 食品安全国家标准数据检索平台 抓取 %d 条",
    "SRC-06_latest.json": "[SRC-06] 市场监管总局公告 抓取 %d 条（BJS 补充检验方法等）",
    "SRC-07_latest.json": "[SRC-07] 工信部行业公告 抓取 %d 条（该源常为 0，属正常）",
    "SRC-08_latest.json": "[SRC-08] 全国团体标准 抓取 %d 条（仅作参考）",
    "SRC-11_latest.json": "[SRC-11] CNAS 实验室认可规范 抓取 %d 条（非国标，标准委不收录）",
    "notice_latest.json": "[公告] 收录 %d 条发布公告",
    "erata_latest.json": "[勘误] 收录 %d 条标准勘误 / 修改单",
}
# 各源快照写入时间 → 用来判断"这次跑了哪些源"


def now_cn():
    """当前时间，同样换算到**北京时间基准**（必须与 mtime() 同一时基）。

    ★ 这里踩过坑 ★
      原来直接`datetime.now()`，想着"本机显示的就是本地时间"。
      但 mtime() 已经把文件时间换算成北京时间了，而云端 runner 是 UTC：
          now_cn()   -> UTC 04:22   （未换算）
          mtime()    -> 11:22       （已 +8）
          相减       -> **负数** -7 小时，页面直接显示「-7.7 小时前」
      用户看到的是"刚抓的数据，却显示负数时间"，比不显示更糟。

      所以 now 也必须走同样的换算：
          云端（偏移0）-> datetime.now() + 8h  = 北京时间
          本机（偏移8）-> datetime.now() + 0h  = 已是北京时间
    """
    return datetime.now() + timedelta(
        hours=_CRON_UTC_OFFSET - _local_utc_offset_hours())


def _local_utc_offset_hours():
    """本机当前 UTC 偏移小时数（东八区机器返回 8，UTC 机器返回 0）。

    用 time.timezone 而不是 datetime.utcnow()：
    后者在 3.12+ 已弃用，会在每次运行时刷DeprecationWarning。
    """
    import time
    return int(round(-time.timezone / 3600))


def mtime(p):
    """取文件修改时间，统一换算成北京时间。

    ★ 为什么必须换算★
      抓取分两处跑：
        - 本机（Windows，东八区）—— 早期的手动/计划任务
        - GitHub Actions runner（**UTC**）—— 现在的定时任务

      两者写下的 mtime 时基不同。不换算的话，云端抓的时间会显示成
      UTC 原值：UTC 01:18 抓的显示成 "01:18"，用户下午看会以为
      "这是凌晨跑的、今天没跑" —— **连日期都会看错一天**。

    ★ 换算量必须自适应，不能写死+8★
      写死 +8 在本机跑就错了（本机已经是东八区，会多算8 小时）。
      所以先探测本机偏移：
        本机偏移 8（东八区）→ 文件 mtime 已是本地时间，加 0
        云端偏移 0（UTC）    → 文件 mtime 是 UTC，要加 8
      这样同一个脚本在两边跑都对。
    """
    try:
        t = datetime.fromtimestamp(os.path.getmtime(p))
    except OSError:
        return None
    return t + timedelta(hours=_CRON_UTC_OFFSET - _local_utc_offset_hours())


def _failed_sources_recent(window_h: float = 36.0) -> list[tuple[str, str]]:
    """最近窗口内抓取失败的源（读 crawler 写的 source_health.json）。

    ★ 为什么必须有这个（2026-11-14 实测）★
    原来 healthy 只看「快照文件的 mtime」：
      - 上次抓取在 36 小时内 → healthy = true
      - 下次 cron 没过期 → healthy = true
    于是出现假阳性：**某个源整个挂掉**，它的快照还是上次那版（mtime 早就旧了，
    但只要别的源今天更新过，latest 就是今天的 → healthy 仍为 true）。
    更隐蔽的是：抓取失败时别的脚本（fetch_wanted 合并点名标准）
    还会**改动那个源的快照文件**，把 mtime 刷成今天 —— 
    2026-11-14 就是这样：CFSA 全站 502，页面却显示「健康 正常」。

    页面显示的「健康」是给实验室看的承诺：
    「查过了，确实没变更」≠「根本没查成」。
    所以只要有源在最近 36 小时内抓取失败，就必须如实标出来。
    """
    p = os.path.join(DATA, "source_health.json")
    if not os.path.exists(p):
        return []
    try:
        h = json.load(io.open(p, encoding="utf-8"))
    except Exception:                                # noqa: BLE001
        return []
    out = []
    now = now_cn()
    for code, st in (h or {}).items():
        try:
            fails = int(st.get("fails", 0))
            ts = st.get("last_fail", "")
        except Exception:                            # noqa: BLE001
            continue
        if fails < 1 or not ts:
            continue
        try:
            d = datetime.fromisoformat(ts)
        except ValueError:
            continue
        # source_health 存的是本机时间（naive），now_cn() 也是北京时间基准
        if d.tzinfo is not None:
            d = d.replace(tzinfo=None)
        if (now - d).total_seconds() / 3600 <= window_h:
            out.append((code, ts))
    return sorted(out)


def _snap_files(code):
    d = os.path.join(SNAP, code)
    if not os.path.isdir(d):
        return []
    return sorted(glob.glob(os.path.join(d, "*.json")))


def _jload(p):
    try:
        return json.load(io.open(p, encoding="utf-8"))
    except Exception:                                    # noqa: BLE001
        return None


def _std_index(path=None):
    """当前清单 STD 段：去空格标准号 → {no,title,imp,pub}。

    ★ 2026-12-21 用户：「这些标准都过期了，新增什么啊？」★
      GB 5413.18-2010 / 5413.20-2013 / 5413.30-2010 / 5413.31-2013 / 5420-2010
      是被新版替代的旧版，但 CFSA 检索索引仍把它们的状态标成「现行」→ 进入
      SRC-05 快照；sync_std_to_proto 按「已被替代」把它们挡在 STD 之外。
      today_delta 只比快照、不看 STD，就把「根本没进清单的旧版」报成今日新增。
      口径：today.new 必须是**当前 STD 里真正在册**的标准。
    """
    p = path or DATAJS
    try:
        s = io.open(p, encoding="utf-8", errors="ignore").read()
    except Exception:                                    # noqa: BLE001
        return {}
    a = s.find("  STD: [")
    if a < 0:
        return {}
    b = s.find("\n  ],", a)
    if b < 0:
        return {}
    out = {}

    def _un(x):
        return x.replace('\\"', '"').replace("\\\\", "\\")

    def _fld(line, k):
        mm = re.search(k + r':"((?:[^"\\]|\\.)*)"', line)
        return _un(mm.group(1)) if mm else ""

    for line in s[a:b].splitlines():
        m = re.search(r'no:"((?:[^"\\]|\\.)*)"', line)
        if not m:
            continue
        raw = _un(m.group(1))
        out[raw.replace(" ", "")] = {
            "no": raw, "title": _fld(line, "title"),
            "imp": _fld(line, "imp"), "pub": _fld(line, "pub")}
    return out


def _std_set(path=None):
    return set(_std_index(path))


def today_delta(latest=None):
    """最近一次抓取 vs 上一次：新增标准 / 状态变更 / 新增勘误。

    ★ 为什么要它（2026-12-11 用户要求）★
      「有换版或新版发布更新的提醒，我需要的是当天能实时知道有没更新」——
      页面原来只有「未来 90 天 / 一年内」这种倒计时卡，
      而当天刚发布、刚入库的标准在倒计时里看不见。
      快照本来就按天存档（data/snapshots/SRC-xx/YYYYMMDD_HHMMSS.json），
      直接比最近两份就有答案，不需要额外维护历史。

    ★ 口径 ★
      new     = 本次快照有、上次没有的标准号（今天新入库/新发布）
      changed = 两次都在，但 status / 实施日期 / 标题 变了
      erata   = 勘误快照新增条目（按 标准号+章节+日期 去重）
    """
    out = {"date": "", "at": "", "nNew": 0, "nChanged": 0, "nErata": 0,
           "new": [], "changed": [], "erata": []}
    if latest:
        out["date"] = latest.strftime("%Y-%m-%d")
        out["at"] = latest.strftime("%Y-%m-%d %H:%M")

    # ★ 2026-12-13 用户：「这个都什么时候的了，你跟我说是今天更新的」★
    #   SRC-06/07 是**公告类**源（"总局公告 2026年第34号"这类非标准号），
    #   首次入库不等于今天发布 —— 2026-09-30 的公告被抓进来时被当成「今日新增标准」。
    #   「今日更新」只认真正的标准号（GB / GB/T / JJF / JJG）。
    std_no_re = re.compile(r"^(?:GB|GB/T|JJF|JJG)\s*\d")

    new_items, chg_items = [], []
    for code in ("SRC-05", "SRC-01", "SRC-02", "SRC-06", "SRC-07"):
        fs = _snap_files(code)
        if len(fs) < 2:
            continue
        a, b = _jload(fs[-2]), _jload(fs[-1])
        if not isinstance(a, dict) or not isinstance(b, dict):
            continue
        for k in sorted(set(b) - set(a)):
            v = b[k] if isinstance(b[k], dict) else {}
            if not std_no_re.match(str(v.get("std_no") or k).strip()):
                continue          # 公告 / 部委文件 / 团标：不算标准新增
            new_items.append({
                "no": v.get("std_no") or k, "title": v.get("title", ""),
                "imp": v.get("implement_date", ""), "pub": v.get("publish_date", ""),
                "src": code})
        for k in set(a) & set(b):
            va, vb = a[k], b[k]
            if not isinstance(va, dict) or not isinstance(vb, dict):
                continue
            if not std_no_re.match(str(vb.get("std_no") or k).strip()):
                continue
            # ★ 2026-12-16 用户：「这个是什么啊，是今天更新的吗」★
            #   弹窗列了「GB 5009.292-2023 现行→现行」「5009.303-2025 现行→现行」——
            #   同名状态换个写法（"现行"↔"现行有效"）也被当成了变更，页面还挂"今日有更新：2 项"。
            #   状态先归一；归一后三元组没变的**不算更新**。
            def _norm_st(x):
                x = (x or "").strip()
                if x in ("现行", "现行有效", "有效"):
                    return "现行"
                if x in ("即将实施", "待实施"):
                    return "即将实施"
                if x in ("废止", "已废止", "作废"):
                    return "废止"
                return x
            ta = (_norm_st(va.get("status")), (va.get("implement_date") or "")[:10],
                  (va.get("title") or "").strip())
            tb = (_norm_st(vb.get("status")), (vb.get("implement_date") or "")[:10],
                  (vb.get("title") or "").strip())
            # ★★ 只报「状态」或「实施日期」真的变了 ★★
            #   2026-12-16 现场：5009.292-2023 / 5009.303-2025 只是标题里少/多一个空格，
            #   ta != tb 成立 → 记成"变更 2 项" → 首页挂"今日有更新"，弹窗写"现行→现行"。
            #   标题措辞改动不算「今天更新」—— 不进 chg，最多作为内部日志。
            if ta[0] != tb[0] or ta[1] != tb[1]:
                chg_items.append({
                    "no": vb.get("std_no") or k,
                    "from": ta[0], "to": tb[0],
                    "imp": tb[1],
                    "detail": ("实施日期 %s → %s" % (ta[1], tb[1])
                               if ta[1] != tb[1] else "状态 %s → %s" % (ta[0], tb[0]))})

    # 同一标准号可能在多个源出现 → 去重（保留先出现的）
    def dedup(items):
        seen, res = set(), []
        for x in items:
            if x["no"] in seen:
                continue
            seen.add(x["no"])
            res.append(x)
        return res

    new_items = dedup(new_items)

    # ★ 2026-12-18 用户：「这两个不是今天新增更新的」★
    #   GB 2762-2026 / GB 5009.3-2026 是 12-11 就入库的，今天却被报「今日有更新：新增 2 项」。
    #   根因：today_delta 只比"最近两份快照"；前两天有几次抓取不全/失败，前一份快照里正好缺它们，
    #   今天恢复后一对比就成"新增"。改为：**历史上任何一份快照里出现过的，都不算今天新增**。
    _hist = set()
    try:
        for code in ("SRC-05", "SRC-01", "SRC-02"):
            fs = _snap_files(code)
            for fp in fs[:-1]:                    # 除最新那份以外的全部历史
                dd = _jload(fp)
                if isinstance(dd, dict):
                    for kk in dd:
                        _hist.add(str(kk).replace(" ", ""))
    except Exception:                             # noqa: BLE001
        pass
    # ★ 2026-12-20：云端仓库的**快照历史不完整**（workflow 只提交 data.js，不提交快照：
    #   云端 history 36 个文件 vs 本机 71 个）→ 云端一跑就把 10 个旧标准
    #   （GB 2762-2026、GB 5413.18-2010、GB 5420-2010…）报成「今日新增」。
    #   上一版 data.js 的 STD 就是最可靠的「此前已知标准」全集：
    #   workflow 在抓取前把它拷到 /tmp/data_before.js（环境变量可覆盖路径），这里并进 _hist。
    try:
        _prev = os.environ.get("STDWATCH_PREV_DATA") or "/tmp/data_before.js"
        if os.path.exists(_prev):
            _txt = io.open(_prev, encoding="utf-8", errors="ignore").read()
            _n0 = len(_hist)
            for _m in re.finditer(r'no:\s*"((?:[^"\\]|\\.)*)"', _txt):
                _hist.add(_m.group(1).replace(" ", ""))
            if len(_hist) > _n0:
                print("   today_delta: 上一版 data.js 并入 %d 个已知标准号到历史集"
                      % (len(_hist) - _n0))
    except Exception:                             # noqa: BLE001
        pass
    if _hist:
        _before = len(new_items)
        new_items = [x for x in new_items
                     if str(x.get("no", "")).replace(" ", "") not in _hist]
        if len(new_items) != _before:
            print("   today_delta: 历史快照已出现过的 %d 条不算今日新增"
                  % (_before - len(new_items)))

    # ★★ 2026-12-21 用户：「这些标准都过期了，新增什么啊？」★★
    #   抓取快照里带着大量被替代的旧版（CFSA 索引状态仍写「现行」），
    #   它们进不了 STD，却因为没在历史快照里出现过被当成「今日新增」。
    #   硬口径：today.new 必须**在当前 STD 在册**；today.changed 也必须在册
    #   （唯一例外：原来在册、本次被标为废止 → 这是真更新，保留）。
    _std_now = _std_index()
    _std_prev = {}
    if _std_now:
        _before = len(new_items)
        new_items = [x for x in new_items
                     if str(x.get("no", "")).replace(" ", "") in _std_now]
        if len(new_items) != _before:
            print("   today_delta: 不在现行清单（旧版/已替代）的 %d 条不算今日新增"
                  % (_before - len(new_items)))
        _prev = os.environ.get("STDWATCH_PREV_DATA") or "/tmp/data_before.js"
        _std_prev = _std_index(_prev) if os.path.exists(_prev) else {}
        _before = len(chg_items)
        chg_items = [x for x in chg_items
                     if str(x.get("no", "")).replace(" ", "") in _std_now
                     or (x.get("to") == "废止"
                         and str(x.get("no", "")).replace(" ", "") in _std_prev)]
        if len(chg_items) != _before:
            print("   today_delta: 不在现行清单的 %d 条变更不算今日更新"
                  % (_before - len(chg_items)))

        # ★★ 2026-12-21 晚补漏（「确保明天的检查不要再错」）★★
        #   `fetch_by_date.py`（按发布日期补漏）和 `fetch_foodmate_standby.py`（伙伴网替补）
        #   只写 `SRC-05_latest.json`，**不写 `SRC-05/<时间戳>.json` 快照历史** →
        #   快照 diff 看不到它们当天补进来的新标准：标准进了清单，今日更新却是 0。
        #   补报口径：**本次 STD 有、上一版 data.js 的 STD 没有、历史快照也没出现过**
        #   的真标准号 → 计入今日新增。旧版/废止进不了 STD，天然不会混进来。
        if _std_prev and len(_std_prev) >= max(80, len(_std_now) * 6 // 10):
            _known = set(_std_prev) | _hist
            _extra = []
            for _k, _v in sorted(_std_now.items()):
                if _k in _known or not std_no_re.match(str(_v.get("no") or "").strip()):
                    continue
                _extra.append({"no": _v["no"], "title": _v.get("title", ""),
                               "imp": _v.get("imp", ""), "pub": _v.get("pub", ""),
                               "src": "STD"})
            if _extra:
                print("   today_delta: 本次新进 STD 但快照 diff 看不到的 %d 条补报今日新增"
                      % len(_extra))
                new_items = dedup(new_items + _extra)
    chg_items = dedup(chg_items)

    ef = sorted(glob.glob(os.path.join(SNAP, "erata", "*.json")))
    erata_items = []
    if len(ef) >= 2:
        a, b = _jload(ef[-2]) or [], _jload(ef[-1]) or []
        key = lambda x: (x.get("no"), x.get("sec"), x.get("erataDate"))   # noqa: E731
        ka = {key(x) for x in a if isinstance(x, dict)}
        # ★ 2026-12-21 晚补：翻页/索引抖动把**旧勘误**挤进本次抓取 → 别当「今日新增勘误」。
        #   只看 erataDate 在 120 天内的（新勘误的发布日期就是当前）；无日期的保留。
        _base = latest.date() if latest else None
        _old = 0
        for x in b:
            if isinstance(x, dict) and key(x) not in ka:
                _d = str(x.get("erataDate") or "")[:10]
                try:
                    if (_base and _d and
                            (_base - datetime.strptime(_d, "%Y-%m-%d").date()).days > 120):
                        _old += 1
                        continue
                except Exception:                        # noqa: BLE001
                    pass
                erata_items.append({"no": x.get("no", ""), "sec": x.get("sec", ""),
                                    "date": x.get("erataDate", ""), "kind": x.get("kind", "")})
        if _old:
            print("   today_delta: 日期早于 120 天的旧勘误 %d 条不算今日新增" % _old)
        erata_items = erata_items[:12]

    out["new"] = new_items[:12]
    out["changed"] = chg_items[:12]
    out["erata"] = erata_items
    out["nNew"], out["nChanged"], out["nErata"] = len(new_items), len(chg_items), len(erata_items)
    return out


def collect():
    """读真实文件，算出运行状态。返回可直接注入页面的 dict。"""
    out = {"schedule": SCHEDULE, "sources": [], "extras": [],
           "lastRun": "", "nextRun": "", "everRan": False,
           "lastRunDetail": "", "healthy": True, "failedSources": [],
           "standby": None}

    # ---- 各源快照 ----
    latest = None
    for code, fn in SRC_FILES.items():
        p = os.path.join(SNAP, fn)
        t = mtime(p)
        n = 0
        if t:
            try:
                d = json.load(io.open(p, encoding="utf-8"))
                n = len(d) if hasattr(d, "__len__") else 0
            except Exception:                            # noqa: BLE001
                n = -1                                    # 文件坏了
        out["sources"].append({
            "code": code, "file": fn, "count": n,
            "mtime": t.strftime("%Y-%m-%d %H:%M") if t else "",
        })
        if t and (latest is None or t > latest):
            latest = t

    # ---- 公告 / 勘误 ----
    for label, fn in EXTRA_FILES.items():
        p = os.path.join(SNAP, fn)
        t = mtime(p)
        n = 0
        if t:
            try:
                d = json.load(io.open(p, encoding="utf-8"))
                n = len(d) if hasattr(d, "__len__") else 0
            except Exception:                            # noqa: BLE001
                n = -1
        out["extras"].append({
            "label": label, "file": fn, "count": n,
            "mtime": t.strftime("%Y-%m-%d %H:%M") if t else "",
        })
        if t and (latest is None or t > latest):
            latest = t

    out["srcCount"] = {}
    for fn in list(SRC_FILES.values()) + list(EXTRA_FILES.values()):
        p = os.path.join(SNAP, fn)
        if os.path.exists(p):
            try:
                d = json.load(io.open(p, encoding="utf-8"))
                out["srcCount"][fn] = len(d) if hasattr(d, "__len__") else 0
            except Exception:                            # noqa: BLE001
                out["srcCount"][fn] = -1
        else:
            out["srcCount"][fn] = 0

    # ---- 上次 / 下次 ----
    # 判定"是否真的按时跑过"：最近一次要落在最近 36 小时内
    # now 与 mtime() 同为北京时间基准，才能直接相减
    now = now_cn()
    if latest:
        # ★ 时区修正（关键）★
        # `latest` 来自快照文件的 mtime，而**云端 GitHub Actions runner 用 UTC**，
        # 本机是东八区。两者直接比会差8 小时：
        #   实际 UTC 01:18 抓的→ 页面显示 "01:18"
        #   用户在北京时间下午看，会以为"这是凌晨跑的、今天没跑"，
        #   实际是今天上午 09:18 跑的。**显示的日期都可能差一天。**
        #
        # 修法：把mtime 一律当UTC 处理，再转成北京时间展示。
        # 这样无论脚本跑在本机还是云端，输出都对得上真实时刻。
        latest_cn = latest          # mtime() 里已统一换算成北京时间
        # ★ 2026-12-17：daily_check 正常结束会写 _lastcheck.json；
        #   数据无变化（没写新快照）时也以它为准，否则页面误报「今日尚未检查」。
        try:
            _lc = json.load(io.open(os.path.join(DATA, "_lastcheck.json"), encoding="utf-8"))
            _at = datetime.strptime(_lc.get("at", ""), "%Y-%m-%d %H:%M")
            # at 是北京时间；_lastcheck 与 latest_cn 同为北京时区口径
            if _at > latest_cn:
                latest_cn = _at
        except Exception:                               # noqa: BLE001
            pass
        out["lastRun"] = latest_cn.strftime("%Y-%m-%d %H:%M")
        out["everRan"] = True
        age_h = (now - latest_cn).total_seconds() / 3600
        out["lastRunDetail"] = "{} 小时前".format(round(age_h, 1))
        if age_h > 36:
            out["healthy"] = False

        # ★ 2026-12-20：今天已检查过 → 今天剩下的兜底点（01:30/03:30/06:30）
        #   都会被「当日去重」跳过，下次真正抓取是**明天主点 00:30**。
        #   原来从 lastRun 往后推得到「下次 01:30」—— 一小时后又跑一遍是假的。
        nxt = _next_run_cn(latest_cn.strftime("%Y-%m-%d"))
        out["nextRun"] = nxt.strftime("%Y-%m-%d %H:%M")
        if nxt < now:
            out["nextRun"] = "已逾期（原定 {}）".format(nxt.strftime("%Y-%m-%d %H:%M"))
            out["healthy"] = False
    else:
        out["lastRun"] = "从未运行"
        out["lastRunDetail"] = "无任何快照文件"
        out["nextRun"] = "需先手动执行一次"
        out["healthy"] = False

    # ---- 源抓取失败 → 如实标为不健康 ----
    #   「健康」的含义是「所有官方源都按时查过了」。
    #   任何一个源挂掉，剩下的源查得再干净也不能算健康：
    #   实验室看到「正常」会以为「查过了，确实没变更」，
    #   而实际是那个源根本没查成 —— 这正是本项目最危险的失败模式。
    # 最近一次抓取带来的变化（新增标准 / 变更 / 新勘误）
    # ★ 2026-12-17：今天跑过（_lastcheck 已写）但快照没新增（数据无变化）时，
    #   today_delta(latest) 会拿着**昨天**的快照日期 → 页面「今日更新」显示成昨天的。
    #   只要 lastRun 落在今天，today 的 date/at 就必须是今天（无变化 = 全 0）。
    out["today"] = today_delta(latest)
    # ★ 2026-12-22 晚修：云端 runner 是 UTC，time.strftime 的「今天」会比北京晚一天
    #   → 统一用 now_cn()（北京时间），否则零点后的 today 日期/兜底判断错位。
    _today_cn = now_cn().strftime("%Y-%m-%d")
    if str(out.get("lastRun", "")).startswith(_today_cn) \
            and not str(out["today"].get("date", "")).startswith(_today_cn):
        out["today"] = {"date": _today_cn,
                        "at": out.get("lastRun", ""),
                        "nNew": 0, "nChanged": 0, "nErata": 0,
                        "new": [], "changed": [], "erata": []}

    failed = _failed_sources_recent()
    if failed:
        out["failedSources"] = [{"code": c, "lastFail": t} for c, t in failed]
        out["healthy"] = False
        # ★ 2026-12-20：CFSA 不可达时用食品伙伴网替补（fetch_foodmate_standby.py 写此日志）
        try:
            _sb = json.load(io.open(os.path.join(DATA, "foodmate_standby.json"),
                                    encoding="utf-8"))
            if str(_sb.get("at", "")).startswith(now_cn().strftime("%Y-%m-%d")):
                out["standby"] = {"via": "食品伙伴网",
                                  "added": len(_sb.get("added") or []),
                                  "at": _sb.get("at") or ""}
        except Exception:                               # noqa: BLE001
            pass
    return out


def _next_run_cn(last_check_day: str):
    """从「现在」（北京时间）推下一次**真正会执行抓取**的时间。

    与 workflow 的「当日去重」口径一致：
      · 今天已检查过 → 今天剩余的 cron 点都会被去重跳过
      · 今天还没检查 → 下一个 cron 点就是真正抓取时间
    """
    now_ = now_cn()                # 北京时间（云端 UTC 也换算过）
    cn_hours = sorted(set((h + _CRON_UTC_OFFSET) % 24 for h in _CRON_HOURS))
    today = now_.strftime("%Y-%m-%d")
    for day in (0, 1, 2):
        d = (now_ + timedelta(days=day)).date()
        if day == 0 and last_check_day == today:
            continue
        for bh in cn_hours:
            c = datetime(d.year, d.month, d.day, bh, _CRON_MINUTE)
            if c > now_:
                return c
    return now_ + timedelta(days=1)


def _next_cron_cn(latest_cn):
    """按真实 cron 推下一次运行时间（返回北京时间）。

    cron 是 UTC `7,17 1,9 * * *`，即 UTC 01:07 / 09:07，
    换算成北京时间是 09:07 / 17:07。
    """
    # ★ 2026-12-11：先换算成**北京小时**再构造 datetime ★
    #   原来直接 h+8，UTC 22 时变成 30 → ValueError: hour must be in 0..23。
    #   现在 _CRON_HOURS 有 [22, 0] 两个 UTC 点，必须先取模。
    cn_hours = sorted(set((h + _CRON_UTC_OFFSET) % 24 for h in _CRON_HOURS))
    for day in (0, 1, 2):
        d = (latest_cn + timedelta(days=day)).date()
        for bh in cn_hours:
            c = datetime(d.year, d.month, d.day, bh, _CRON_MINUTE)
            if c > latest_cn:
                return c
    return latest_cn + timedelta(days=1)


def build_logs(st) -> list:
    """从各快照文件的**真实修改时间**生成抓取日志。

    ★ 为什么不用硬编码日志 ★
      原来 LOGS 是 10-03 12:xx 手写的一串，之后每跑一次抓取都不同步。
      用户看不到"今天这次检查抓了什么、哪个源落后了"。
      现在每条日志都挂在真实文件的 mtime 上，跑过就有、没跑就没有。
    """
    rows = []
    now = now_cn()
    # ★ 失败源排最前面 ★
    #   页面日志是用户判断「今天到底查没查」的依据。
    #   失败信息必须排在成功信息前面，否则用户看到一堆 ok，
    #   就会以为「今天全查过了，没变更」—— 而实际有个源根本没查成。
    for f in st.get("failedSources", []):
        # failedSources 里是 dict（code/lastFail），不是元组
        code = f.get("code", "")
        ts = (f.get("lastFail", "") or "").replace("T", " ")[:19]
        rows.append([ts, "er",
                     "[%s] 本次抓取失败，该源数据沿用上一版（不是「官方没有变更」）" % code])
    for code, fn in SRC_FILES.items():
        p = os.path.join(SNAP, fn)
        t = mtime(p)
        if not t:
            rows.append(["—", "wr", "[%s] 无快照文件，该源从未成功抓取" % code])
            continue
        n = st["srcCount"].get(fn, 0)
        # ★ 时间戳要带日期，且统一按北京时间 ★
        #   只用 HH:MM:SS 排序时，"昨天 21:24" 会排在 "13:23" 后面 ——
        #   跨天就没法比了。日志表是给用户看"最新在哪"的，顺序错了就失去意义。
        #
        #   时区：mtime 来自文件写入时刻。**云端 runner 是 UTC**，
        #   不换算的话日志会整体差 8 小时，用户看"今天"的日志会看到昨天的。
        rows.append([t.strftime("%Y-%m-%d %H:%M:%S"), "ok", LOG_TEXT[fn] % n])
    for label, fn in EXTRA_FILES.items():
        p = os.path.join(SNAP, fn)
        t = mtime(p)
        if not t:
            rows.append(["—", "wr", "[%s] 无快照文件，从未成功抓取" % label])
            continue
        n = st["srcCount"].get(fn, 0)
        rows.append([t.strftime("%Y-%m-%d %H:%M:%S"), "ok", LOG_TEXT[fn] % n])
    # 排序：**失败行固定置顶**，其余按时间倒序，"—"（无快照）排最后
    #   失败行必须置顶：它的时间戳比本轮成功行早（失败发生在抓取开始时），
    #   按时间排就会被压到一堆 ok 下面，用户扫一眼只看到"今天全 ok"，
    #   正好错过最关键的那条信息。
    failed = [r for r in rows if r[1] == "er"]
    normal = [r for r in rows if r[1] != "er"]
    normal.sort(key=lambda r: (r[0] == "—", r[0]))
    normal = normal[::-1]
    return (failed + normal)[:20]


def esc(s) -> str:
    return str(s).replace("\\", "\\\\").replace('"', '\\"')


def render(st) -> str:
    """渲染成页面里的 JS 常量。

    ★ 不用 str.format ★
      JS 对象字面量里全是 { }，format 会把它们当占位符 → KeyError '{schedule}'。
      改用 %s 占位。
    """
    srcs = ",\n".join(
        '  {code:"%s", file:"%s", count:%d, mtime:"%s"}' % (
            esc(x["code"]), esc(x["file"]),
            x["count"] if x["count"] >= 0 else -1, esc(x["mtime"]))
        for x in st["sources"])
    exs = ",\n".join(
        '  {label:"%s", file:"%s", count:%d, mtime:"%s"}' % (
            esc(x["label"]), esc(x["file"]),
            x["count"] if x["count"] >= 0 else -1, esc(x["mtime"]))
        for x in st["extras"])
    logs = ",".join(
        '["%s","%s","%s"]' % (esc(r[0]), r[1], esc(r[2]))
        for r in st.get("logs", []))
    td = st.get("today") or {}
    failed = ",".join(
        '{code:"%s", lastFail:"%s"}' % (esc(x["code"]), esc(x["lastFail"]))
        for x in st.get("failedSources", []))
    _sb = st.get("standby") or None
    stand = ('{via:"%s", added:%d, at:"%s"}' % (esc(_sb["via"]),
             int(_sb.get("added") or 0), esc(_sb.get("at") or ""))) if _sb else "null"
    head = (
        "/* ===== 运行状态（由 scripts/build_runstate.py 从真实快照生成）=====\n"
        "   ★ 不要手改 ★ 每次抓取后跑：\n"
        "       python scripts/fetch_new_sources.py\n"
        "       python scripts/crawler.py --run\n"
        "       python scripts/build_runstate.py\n"
        "   字段全部来自 data/snapshots/*.json 的**文件修改时间**与条数，\n"
        "   不是页面上写死的字符串。跑没跑、跑了多少条，页面上看得见。 */\n"
    )
    body = (
        "const RUNSTATE = {\n"
        '  schedule:"%s",\n'
        '  lastRun:"%s",\n'
        '  lastRunDetail:"%s",\n'
        '  nextRun:"%s",\n'
        "  everRan:%s,\n"
        "  healthy:%s,\n"
        "  failedSources:[%s],\n"
        "  standby:%s,\n"
        "  sources:[\n%s\n  ],\n"
        "  today:{\n"
        "  date:\"%s\", at:\"%s\", nNew:%d, nChanged:%d, nErata:%d,\n"
        "  new:[%s],\n"
        "  changed:[%s],\n"
        "  erata:[%s]\n"
        "  },\n"
        "  extras:[\n%s\n  ],\n"
        "  logs:[%s]\n"
        "};\n"
    ) % (
        esc(st["schedule"]), esc(st["lastRun"]), esc(st["lastRunDetail"]),
        esc(st["nextRun"]),
        "true" if st["everRan"] else "false",
        "true" if st["healthy"] else "false",
        failed,
        stand,
        srcs,
        esc(td.get("date", "")), esc(td.get("at", "")),
        td.get("nNew", 0), td.get("nChanged", 0), td.get("nErata", 0),
        ",\n".join('    {no:"%s", title:"%s", imp:"%s", pub:"%s", src:"%s"}' % (
            esc(x.get("no", "")), esc(x.get("title", "")), esc(x.get("imp", "")),
            esc(x.get("pub", "")), esc(x.get("src", ""))) for x in td.get("new", [])),
        ",\n".join('    {no:"%s", from:"%s", to:"%s", imp:"%s"}' % (
            esc(x.get("no", "")), esc(x.get("from", "")), esc(x.get("to", "")),
            esc(x.get("imp", ""))) for x in td.get("changed", [])),
        ",\n".join('    {no:"%s", sec:"%s", date:"%s", kind:"%s"}' % (
            esc(x.get("no", "")), esc(x.get("sec", "")), esc(x.get("date", "")),
            esc(x.get("kind", ""))) for x in td.get("erata", [])),
        exs, logs,
    )
    return head + body


def _literal_of(s: str, name: str):
    """从页面切出 `const <name> = <字面量>;`。找不到返回 None。"""
    m = re.search(r"^const " + name + r"\s*=\s*", s, re.M)
    if not m:
        return None
    i = m.end()
    if i >= len(s) or s[i] not in "[{":
        return None
    oc, cc = s[i], ("]" if s[i] == "[" else "}")
    depth = 0
    for k in range(i, len(s)):
        if s[k] == oc:
            depth += 1
        elif s[k] == cc:
            depth -= 1
            if depth == 0:
                return s[m.start():k + 1]
    return None


def inject(js: str) -> int:
    """把 RUNSTATE 写进页面或 data.js。

    ★ 2026-10-04：数据已外置到 data.js ★
      页面里的常量现在是 `const RUNSTATE = (window.STDWATCH_DATA && ...)`。
      原来这个函数往页面里塞字面量 —— 每次跑都把页面改回"未抽取"形态，
      和外置改造打架（extract_data.py 的幂等判据因此反复失效）。
      所以：**页面已引用 data.js 时改 data.js，否则才动页面。**

      返回 2 = 只改了 data.js；1 = 改了页面；0 = 没改成。
    """
    s = io.open(PROTO, encoding="utf-8").read()
    body = js[js.index("const RUNSTATE = "):].rstrip().rstrip(";")
    lit = body[body.index("{"):body.rindex("}") + 1]

    # ---- 情形一：页面已外置 → 只更新 data.js 里的 RUNSTATE ----
    if "window.STDWATCH_DATA" in s and os.path.exists(DATAJS):
        d = io.open(DATAJS, encoding="utf-8").read()
        m = re.search(r"^\s*RUNSTATE\s*:\s*", d, re.M)
        if m:
            st = d.index("{", m.end() - 1)
            depth = 0
            for k in range(st, len(d)):
                if d[k] == "{":
                    depth += 1
                elif d[k] == "}":
                    depth -= 1
                    if depth == 0:
                        break
            d = d[:st] + lit + d[k + 1:]
            io.open(DATAJS, "w", encoding="utf-8").write(d)
            return 2

    # ---- 情形二：页面仍是内嵌字面量 → 替换它 ----
    old = _literal_of(s, "RUNSTATE")
    if old:
        st = s.index(old)
        s = s[:st] + body + s[st + len(old):]
        io.open(PROTO, "w", encoding="utf-8").write(s)
        return 1

    # ---- 情形三：页面里没有（首次）→ 插到 LOGS 之前 ----
    anchor = "const LOGS ="
    if anchor in s:
        i = s.index(anchor)
        s = s[:i] + js + "\n" + s[i:]
        io.open(PROTO, "w", encoding="utf-8").write(s)
        return 1
    return 0


def main() -> int:
    st = collect()
    st["logs"] = build_logs(st)
    io.open(OUT, "w", encoding="utf-8").write(render(st))
    where = inject(render(st))
    print("  注入位置  {}".format(
        "data.js（数据已外置）" if where == 2 else "index.html"))

    print("运行状态：")
    print("  上次检查  {}".format(st["lastRun"]
                                   + "（{}）".format(st["lastRunDetail"])))
    print("  下次检查  {}".format(st["nextRun"]))
    print("  健康      {}".format("正常" if st["healthy"] else "★ 有源抓取失败/未按时检查"))
    for x in st.get("failedSources", []):
        print("    ✗ {:<10} 最近失败 {} —— 该源数据沿用上一版"
              .format(x["code"], x["lastFail"]))
    print("  各源：")
    for x in st["sources"]:
        n = x["count"]
        tag = "文件损坏" if n < 0 else ("{} 条".format(n) if n else "0 条")
        print("    {} {:<10} {:<26} {}".format(
            x["code"], tag, x["file"], x["mtime"] or "无快照"))
    for x in st["extras"]:
        n = x["count"]
        print("    {:<8} {:<10} {:<26} {}".format(
            x["label"], "{} 条".format(n) if n >= 0 else "损坏",
            x["file"], x["mtime"] or "无快照"))
    if st.get("failedSources"):
        print()
        print("  ⚠ 页面会显示「有官方源没查到」——")
        print("    这不是调度问题，是那个源本身访问不到（宕机/限流/改接口）。")
        print("    该源的数据沿用上一版，期间的新标准/换版/勘误可能漏了。")
        print("    修好源之后重跑一次即可：python scripts/daily_check.py")
    elif not st["healthy"]:
        print()
        print("  ⚠ 页面会显示「未按时检查」。要恢复每日自动检查，见 README：")
        print("    python scripts/daily_check.py          （计划任务每天 07:00 调它）")
        print("    常驻模式：python scripts/crawler.py --serve")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())