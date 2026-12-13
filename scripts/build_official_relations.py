# -*- coding: utf-8 -*-
"""把官方详情页的「状态 + 本标准代替…」整理成可直接用的关系表。

★ 2026-12-13 用户连发两条：「这些标准你确定现行有效？」「你确定换版的是它？」★
  问题都出在**替代关系是猜的**：
    · GB 5413.21-2010 被标「现行有效」，官方详情页明明写 `<i>废止</i>`
    · GB 5009.92-2016 被标「已替代：GB 5009.120-2016」（丙酸），
      官方原文是「代替 GB/T5009.92—2003、GB5413.21—2010」—— 完全张冠李戴
  CFSA 检索接口不返回状态，只能靠详情页；详情页的「本标准代替 XXX」才是硬依据，
  而且可以**反向**得到「谁替代了我」。

输出 data/official_relations.json：
  {"status":{"GB 5413.21-2010":"废止", ...},
   "replaces":{"GB 5009.92-2016":["GB/T 5009.92-2003","GB 5413.21-2010"], ...},
   "newer":{"GB 5413.21-2010":"GB 5009.92-2016", ...}}
"""
import io
import json
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "data", "official_status.json")
OUT = os.path.join(ROOT, "data", "official_relations.json")

# GB/T5009.92—2003 / GB5413.21—2010 / GB 2762-2017
NO_RE = re.compile(r"(GB(?:/T)?|JJ[FG])\s*(\d+(?:\.\d+)?)\s*[—–\-]\s*(\d{4})")


def norm(m):
    prefix, num, year = m.group(1), m.group(2), m.group(3)
    return "%s %s-%s" % (prefix, num, year)


def main():
    d = json.load(io.open(SRC, encoding="utf-8"))
    status, replaces, newer = {}, {}, {}
    for code, v in d.items():
        st = (v.get("status") or "").strip()
        if st:
            status[code] = st
        txt = (v.get("replaces") or "")
        if not txt:
            continue
        olds = []
        for m in NO_RE.finditer(txt):
            no = norm(m)
            if no == code:                     # 自己"代替"自己（原文常写错），跳过
                continue
            if no not in olds:
                olds.append(no)
        if olds:
            replaces[code] = olds
            for o in olds:
                # 同一个旧版被多个新版"声称"代替时，保留年份最大/最新的那个
                cur = newer.get(o)
                if cur is None:
                    newer[o] = code
                else:
                    try:
                        if int(code[-4:]) > int(cur[-4:]):
                            newer[o] = code
                    except Exception:          # noqa: BLE001
                        pass

    # ★ 2026-12-13 用户：「这个替代的是 5413.21，我们是婴幼儿食品和乳品」★
    #   GB 5413.21-2010 是个「多元素一起测」的老方法，被**多个** GB 5009.x 分项替代
    #   （钙 5009.92 / 铁 5009.90 / 锌 5009.14 / 铜 5009.13 / 锰 5009.242 / 镁 5009.241…），
    #   而 5009.241（镁）的官方原文里**没写** 5413.21（只写了肉制品的 9695.21）。
    #   所以 newer 必须保留**全部**替代者，refgroups 才能反查回 5413.21。
    newer_all = {}
    for code, olds in replaces.items():
        for o in olds:
            newer_all.setdefault(o, [])
            if code not in newer_all[o]:
                newer_all[o].append(code)
    out = {"status": status, "replaces": replaces, "newer": newer,
           "newer_all": newer_all}
    json.dump(out, io.open(OUT, "w", encoding="utf-8", newline="\n"),
              ensure_ascii=False, indent=1)
    print("状态 %d 条 | 代替关系 %d 条 | 反推「被替代」%d 条"
          % (len(status), len(replaces), len(newer)))
    print("已写", OUT)
    for k in ["GB 5413.21-2010", "GB 5413.24-2010", "GB 5413.33-2010",
              "GB 5413.34-2010", "GB 5413.35-2010", "GB 5009.92-2016"]:
        print("  %-18s 状态=%s  代替=%s  被替代=%s"
              % (k, status.get(k, "-"),
                 ",".join(replaces.get(k, [])[:2]) or "-", newer.get(k, "-")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
