#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给现有隧道追加一条 ingress + 建 DNS CNAME（默认 dry-run）。

为什么不用 ops/cf-tunnel-create.py：那个工具是「新建隧道」用的，它写 ingress 是
整体覆盖（只含本次传入的 host + 404），拿它改现有隧道会把 v100.vidapi.de5.net
一起冲掉。这里改成读-改-写，并在写之前把旧配置落盘备份。

用法：
  python cf_route_ai.py            # dry-run，只打印将要写入的配置
  python cf_route_ai.py --apply    # 真正写入
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path("D:/22_CloudFlare")
ENV = ROOT / ".env"
API = "https://api.cloudflare.com/client/v4"
ACCOUNT = "0a9acbf49aa20ad13c56f7110ec5c138"
ZONE_ID = "82233376591363d75fe3b3a1fd155b00"          # vidapi.de5.net
TUNNEL = "2cf0304f-c504-40a8-8672-b8c118ad3a29"       # v100-monitor
HOST = "ai.vidapi.de5.net"
SERVICE = "http://127.0.0.1:8085"
BACKUP = Path(__file__).resolve().parent / "backups"


def load_creds(index=2):
    txt = ENV.read_text(encoding="utf-8", errors="replace")
    emails = re.findall(r"^Cloudflare_Email=(\S+)", txt, re.M)
    keys = re.findall(r"^Global_APIKey=(\S+)", txt, re.M)
    if len(emails) < index or len(keys) < index:
        raise SystemExit("凭据不足：.env 里找不到第 %d 套" % index)
    return emails[index - 1], keys[index - 1]


class CF:
    def __init__(self, email, key):
        self.email, self.key = email, key

    def call(self, path, method="GET", data=None):
        body = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(API + path, data=body, method=method)
        req.add_header("X-Auth-Email", self.email)
        req.add_header("X-Auth-Key", self.key)
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:400]
            raise SystemExit("CF API %s %s -> %s %s" % (method, path, e.code, detail))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    email, key = load_creds(2)
    cf = CF(email, key)

    cur = cf.call("/accounts/%s/cfd_tunnel/%s/configurations" % (ACCOUNT, TUNNEL))
    conf = (cur.get("result") or {}).get("config") or {}
    old_ingress = conf.get("ingress") or []
    print("=== 现有 ingress ===")
    print(json.dumps(old_ingress, ensure_ascii=False, indent=2))

    if any(r.get("hostname") == HOST for r in old_ingress):
        print("\n%s 已存在，不改 ingress" % HOST)
        new_ingress = old_ingress
    else:
        new_ingress = [r for r in old_ingress if r.get("service") != "http_status:404"]
        new_ingress.append({"hostname": HOST, "service": SERVICE})
        new_ingress.append({"service": "http_status:404"})
        print("\n=== 写入后的 ingress ===")
        print(json.dumps(new_ingress, ensure_ascii=False, indent=2))

    print("\n=== DNS 现状 ===")
    recs = cf.call("/zones/%s/dns_records?type=CNAME&name=%s" % (ZONE_ID, HOST)).get("result") or []
    print("  已存在 %d 条 %s" % (len(recs), HOST))
    for r in recs:
        print("   ", r["name"], r["type"], r["content"], "proxied=", r.get("proxied"))

    if not args.apply:
        print("\n[dry-run] 未写入。确认无误后加 --apply")
        return 0

    BACKUP.mkdir(parents=True, exist_ok=True)
    import time
    tag = time.strftime("%Y%m%d-%H%M%S")
    (BACKUP / ("tunnel-config.%s.%s.json" % (TUNNEL, tag))).write_text(
        json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n已备份原 config ->", BACKUP)

    payload = {"config": {"ingress": new_ingress,
                          "warp-routing": conf.get("warp-routing") or {"enabled": False}}}
    r = cf.call("/accounts/%s/cfd_tunnel/%s/configurations" % (ACCOUNT, TUNNEL), "PUT", payload)
    print("ingress 写入:", r.get("success"))

    back = cf.call("/accounts/%s/cfd_tunnel/%s/configurations" % (ACCOUNT, TUNNEL))
    got = ((back.get("result") or {}).get("config") or {}).get("ingress") or []
    print("回读 ingress:", json.dumps(got, ensure_ascii=False))

    if not recs:
        payload_dns = {
            "type": "CNAME", "name": HOST,
            "content": "%s.cfargotunnel.com" % TUNNEL,
            "proxied": True, "ttl": 1, "comment": "vLLM API via 1Cat-vLLM gateway :8085",
        }
        r = cf.call("/zones/%s/dns_records" % ZONE_ID, "POST", payload_dns)
        print("DNS 创建:", r.get("success"), (r.get("result") or {}).get("name"))
    else:
        print("DNS 已存在，跳过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
