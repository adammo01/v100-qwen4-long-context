#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读：查 de5.net 的 zone id、读 v100-monitor 隧道的当前 ingress。
不写任何东西，不打印 token。"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path("D:/22_CloudFlare")
ENV = ROOT / ".env"
API = "https://api.cloudflare.com/client/v4"
ACCOUNT = "0a9acbf49aa20ad13c56f7110ec5c138"
TUNNEL = "2cf0304f-c504-40a8-8672-b8c118ad3a29"


def load_creds(index=2):
    txt = ENV.read_text(encoding="utf-8", errors="replace")
    emails = re.findall(r"^Cloudflare_Email=(\S+)", txt, re.M)
    keys = re.findall(r"^Global_APIKey=(\S+)", txt, re.M)
    return emails[index - 1], keys[index - 1]


def call(email, key, path):
    req = urllib.request.Request(API + path)
    req.add_header("X-Auth-Email", email)
    req.add_header("X-Auth-Key", key)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def main():
    email, key = load_creds(2)
    print("creds: 第2套（值不打印）")

    z = call(email, key, "/zones?per_page=50")
    zones = [(x["name"], x["id"]) for x in z.get("result", [])]
    print("=== 该账号下 zone ===")
    for n, i in zones:
        print("  %-24s %s" % (n, i))
    de5 = [i for n, i in zones if n == "vidapi.de5.net"]
    if not de5:
        print("!! 账号 2 下没有 vidapi.de5.net，停止")
        return 2
    zone_id = de5[0]
    print("vidapi.de5.net zone_id =", zone_id)

    print("=== 隧道清单（本账号）===")
    t = call(email, key, "/accounts/%s/cfd_tunnel?is_deleted=false" % ACCOUNT)
    for x in t.get("result", []):
        print("  %-20s %s  conns=%s" % (x.get("name"), x.get("id"), len(x.get("connections") or [])))

    print("=== 现有 ingress 配置 ===")
    cfg = call(email, key, "/accounts/%s/cfd_tunnel/%s/configurations" % (ACCOUNT, TUNNEL))
    result = cfg.get("result") or {}
    conf = result.get("config") or {}
    print(json.dumps(conf, ensure_ascii=False, indent=2))

    print("=== vidapi.de5.net 现有 DNS（前 20 条）===")
    d = call(email, key, "/zones/%s/dns_records?per_page=100" % zone_id)
    for r in d.get("result", [])[:20]:
        print("  %-28s %-6s %-45s proxied=%s" % (r["name"], r["type"], str(r.get("content"))[:45], r.get("proxied")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
