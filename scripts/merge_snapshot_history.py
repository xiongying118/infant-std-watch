# -*- coding: utf-8 -*-
"""把某源的历史快照合并成「并集」，补回本次抓取漏掉的条目。

★ 为什么（2026-12-13）★
  今天 08:28 的云端抓取 + 11:34 的本机抓取都**漏掉了 GB 2762-2026 /
  GB 5009.3-2026**（CFSA 检索页分页/状态筛选变化），sync 照单全收 →
  线上清单从 382 掉到 363，新发布的两项标准和 1 条勘误从页面消失。

  「抓取不全」无法完全避免（对方站点改版、限流、分页上限），
  但**历史快照里明明有** —— 只要抓完做一次并集，就不会静默丢条目。
  已被替代/废止的旧版不受影响：它们的 status 是废止，sync 仍会过滤掉。

用法：python scripts/merge_snapshot_history.py [--code SRC-05] [--apply]
      --apply 才写回 _latest.json；不加只报告会补回多少条。
"""
import argparse
import glob
import io
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SNAP = os.path.join(ROOT, "data", "snapshots")


def load(p):
    try:
        return json.load(io.open(p, encoding="utf-8"))
    except Exception:                                   # noqa: BLE001
        return None


def key_of(rec):
    """给 list 形态的快照记录算一个稳定的去重键。

    勘误池（erata_latest.json）是 **list**，不是 dict —— 早期版本按 dict 处理，
    一跑就炸 `TypeError: unhashable type: 'dict'`，
    于是「补回历史漏项」这一步对勘误**每天都在崩、每天都等于没跑**。
    """
    if not isinstance(rec, dict):
        return json.dumps(rec, ensure_ascii=False, sort_keys=True)
    no = rec.get("std_no") or rec.get("stdNo") or rec.get("no") or ""
    return "|".join([str(no),
                     str(rec.get("section") or ""),
                     str(rec.get("erata_date") or rec.get("date") or "")])


def to_dict(obj):
    """把快照统一成 {去重键: 记录}。"""
    if isinstance(obj, dict):
        return {str(k): v for k, v in obj.items()}
    if isinstance(obj, list):
        out = {}
        for r in obj:
            out[key_of(r)] = r
        return out
    return {}


def merge(code, apply):
    hist_dir = os.path.join(SNAP, code)
    if not os.path.isdir(hist_dir):
        print("  %s 无历史目录" % code)
        return 0
    files = sorted(glob.glob(os.path.join(hist_dir, "*.json")))
    if not files:
        print("  %s 无历史快照" % code)
        return 0
    merged = {}
    for fp in files:
        d = load(fp)
        if not d:
            continue
        merged.update(to_dict(d))                        # 后者覆盖前者（时间序）

    latest_p = os.path.join(SNAP, "%s_latest.json" % code)
    cur_raw = load(latest_p) or {}
    is_list = isinstance(cur_raw, list)
    cur = to_dict(cur_raw)

    if is_list:
        # list 形态（勘误池）只在「上一次快照 vs 这一次」之间找漏项。
        # 用全历史并集会把早已被官方撤下的旧勘误重新灌回库里 ——
        # 那是把「官方已撤」当成「本次漏抓」，方向反了。
        candidates = to_dict(load(files[-1]))
    else:
        candidates = merged
    added = [k for k in candidates if k not in cur]
    missing_now = [k for k in cur if k not in merged]

    print("  %s：历史 %d 个文件，并集 %d 条；当前 %d 条 → 可补回 %d 条"
          % (code, len(files), len(merged), len(cur), len(added)))
    if added:
        names = [candidates[k].get("std_no") or k if isinstance(candidates[k], dict)
                 else k for k in added[:10]]
        print("     补回：" + "、".join(names) + ("…" if len(added) > 10 else ""))
    if missing_now:
        print("     （当前有、历史没有：%d 条，保留当前）" % len(missing_now))

    if apply and added:
        if is_list:
            # 保持 list 形态与原有顺序：当前在前，补回的追加在后
            vals = list(cur.values()) + [candidates[k] for k in added]
            json.dump(vals, io.open(latest_p, "w", encoding="utf-8", newline="\n"),
                      ensure_ascii=False, indent=1)
        else:
            # 以并集为底，再用当前覆盖（当前抓取到的字段更新）
            out = dict(merged)
            out.update(cur)
            for k in added:                              # 只补回缺失的
                out[k] = candidates[k]
            json.dump(out, io.open(latest_p, "w", encoding="utf-8", newline="\n"),
                      ensure_ascii=False, indent=1)
        print("     已写回 %s（%d 条）" % (os.path.basename(latest_p),
                                         len(cur) + len(added)))
    return len(added)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", default="SRC-05")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    n = merge(a.code, a.apply)
    # 勘误/公告也顺手做（同一目录结构）
    if a.code == "SRC-05":
        for c in ("erata",):
            merge(c, a.apply)
    return 0


if __name__ == "__main__":
    sys.exit(main())
