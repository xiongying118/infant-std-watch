# -*- coding: utf-8 -*-
"""云端 workflow 配置自检（防止修复被旧版本覆盖回去）。

★ 2026-12-18 用户：「把那些bug全部修复啊，自己检查下还有哪些bug，全部修复它」★
  这两天反复出问题，很多是"改对了又被后续 PUT 覆盖成旧版"：
    · 抓取失败不阻断（continue-on-error）被覆盖 → 失败就整天不更新
    · 日志 always() 被覆盖 → 失败原因全黑箱
    · 去重只对 schedule 生效 → 外部 cron 每小时重复全量抓
  把这几条写成断言，每次推送 workflow 前跑一遍。

用法：python scripts/audit_workflow.py [--file .github/workflows/daily-check.yml]
"""
import argparse
import io
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT = os.path.join(ROOT, ".github", "workflows", "daily-check.yml")

# 期望：北京时间 00:30 主点 = UTC 16:30；+ 3 个凌晨兜底
EXPECT_CRON = "30 16,17,19,22 * * *"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=DEFAULT)
    a = ap.parse_args()
    if not os.path.exists(a.file):
        print("找不到 workflow 文件：", a.file)
        return 2
    s = io.open(a.file, encoding="utf-8").read()
    bad = []

    def need(cond, msg):
        if cond:
            print("  ✓ " + msg)
        else:
            bad.append(msg)
            print("  ✗ " + msg)

    print("== workflow 配置自检 ==")
    need(("cron: '%s'" % EXPECT_CRON) in s,
         "cron = %s（北京时间 00:30 + 凌晨兜底）" % EXPECT_CRON)
    need("timeout-minutes: 70" in s, "check job timeout ≥ 70 分钟（云端抓取慢）")
    need('STDWATCH_FETCH_BUDGET_S: "2400"' in s, "抓取预算 2400 秒")
    need("continue-on-error: true" in s, "抓取失败不阻断后续（continue-on-error）")
    need("id: fetch" in s, "抓取步骤有 id: fetch")
    need("always() &&" in s, "日志上传 always()")
    need("!inputs.force" in s, "保留 force 输入（手动强制跑一次，绕过当日去重）")
    need(re.search(r"steps\.dup\.outputs\.skip != 'true'", s) is not None,
         "后续步骤依赖 dup.skip 判断")
    need("github.event_name == 'schedule' || (github.event_name == 'workflow_dispatch'"
         in s, "去重覆盖 schedule + workflow_dispatch（非 deploy_only）")
    need("merge_snapshot_history.py --apply" in s, "自愈步骤：历史并集")
    need("build_refgroups.py" in s and "inject_refdata.py" in s,
         "自愈步骤补全 refgroups / inject")
    need("build_runstate.py" in s, "自愈步骤补 build_runstate")
    need("deploy_only" in s, "保留 deploy_only 输入")
    need("git push" in s, "有提交并推送步骤")
    need("id: precheck" in s and "pre_push_check.py --strict" in s,
         "推送前硬自检 --strict 在正常路径也跑（断言不过不提交/不部署）")
    need("git add prototype/data.js prototype/index.html" in s,
         "提交同时带 data.js + index.html（缓存版本号回仓）")

    print()
    if bad:
        print("[x] %d 项不通过：" % len(bad))
        for x in bad:
            print("    - " + x)
        return 1
    print("[OK] workflow 配置全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
