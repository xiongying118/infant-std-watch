#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CFSA 抓取请求经「国内中转应用」（WorkBuddy 云端）转发。

★ 2026-12-20 ★
  CFSA（sppt.cfsa.net.cn:8086，食品安全国家标准数据检索平台）只允许中国大陆 IP：
  GitHub Actions 的海外 runner DNS 能解析但 8086/443 全超时（实测）。
  把 WorkBuddy 云端（国内节点）的 Python 中转应用地址配进环境变量 CFSA_RELAY：
      CFSA_RELAY = https://cfsa-relay.app.workbuddy.host/fwd?sharecode=<sc>&k=<key>&u=
  所有「抓取用」的 CFSA 官方 URL 会被包成中转地址（/fwd?…&u=<urlencoded 官方 URL>）。
  没配 CFSA_RELAY 时原样直连（本地/大陆环境不受影响）。

  ★ 只替换抓取请求的 URL；页面上给用户点的「官方链接」仍指向 sppt.cfsa.net.cn（保持原样）。
"""
import os
import urllib.parse

RAW = "https://sppt.cfsa.net.cn:8086"


def relay_prefix() -> str:
    return (os.environ.get("CFSA_RELAY") or "").strip()


def enabled() -> bool:
    return bool(relay_prefix())


def wrap(url: str) -> str:
    """CFSA 官方 URL + 配了 CFSA_RELAY → 包成国内中转地址；其余原样返回。"""
    p = relay_prefix()
    if not p or not url or not url.startswith(RAW):
        return url
    return p + urllib.parse.quote(url, safe="")
