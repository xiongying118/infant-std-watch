#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CFSA（食品安全国家标准数据检索平台）可达性探测（共享、带缓存）。

★ 2026-12-20 实测（用户截图「有官方源没查到：SRC-05」）★
  GitHub Actions 的海外 runner：
    · DNS 能解析 sppt.cfsa.net.cn → 106.120.116.36
    · 8086（https/http）、443、IP 直连全部 TCP 连接超时（curl exit 28）
    · 用 12 个海外节点（check-host）探测同样全失败
    · 而国内本机 0.6 秒返回 200
  → 这个源**只允许中国大陆 IP 访问**。云端每天抓 SRC-05 必然失败（沿用上一版）。

  后果不只是「抓不到」：crawler 的 health_check 20 秒就跳过了 SRC-05，但后面
    fetch_ref_details / fill_replacements / fetch_by_date×3 仍各自拿
    requests 去试（120~240 秒超时）→ 云端一天白烧约 15 分钟。
  这里统一探活（连接超时 6 秒），结果写 data/_cfsa_probe.json 缓存 30 分钟，
  同一轮 daily_check 里所有脚本共享一次结果，只探一次；不可达就让调用方直接跳过。
"""
import json
import os
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.normpath(os.path.join(BASE_DIR, "..", "data"))
CACHE = os.path.join(DATA, "_cfsa_probe.json")
PROBE_URL = "https://sppt.cfsa.net.cn:8086/db"
TTL_S = 1800      # 30 分钟内复用同一结果
TIMEOUT_S = 6.0   # 连接超时（国内 0.6 秒返回；海外 6 秒判死）


def _probe() -> bool:
    try:
        import requests
        import urllib3
        urllib3.disable_warnings()
        # ★ 2026-12-20：配了 CFSA_RELAY（国内中转应用）→ 探中转；超时放宽到 15 秒（多一跳）
        from cfsa_relay import wrap, enabled
        url = wrap(PROBE_URL) if enabled() else PROBE_URL
        tmo = 15.0 if enabled() else TIMEOUT_S
        r = requests.post(
            url, data={"task": "index"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=tmo, verify=False)
        return r.status_code < 500
    except Exception:                                  # noqa: BLE001
        return False


def reachable(force: bool = False) -> bool:
    """CFSA 现在能不能连上（带 30 分钟缓存）。"""
    now = time.time()
    if not force:
        try:
            c = json.load(open(CACHE, encoding="utf-8"))
            if now - float(c.get("t", 0)) < TTL_S:
                return bool(c.get("ok"))
        except Exception:                              # noqa: BLE001
            pass
    ok = _probe()
    try:
        os.makedirs(DATA, exist_ok=True)
        with open(CACHE, "w", encoding="utf-8") as f:
            json.dump({"t": now, "ok": ok}, f)
    except Exception:                                  # noqa: BLE001
        pass
    return ok


if __name__ == "__main__":
    t0 = time.time()
    r = reachable(force=True)
    print("CFSA reachable=%s (%.1fs)" % (r, time.time() - t0))
