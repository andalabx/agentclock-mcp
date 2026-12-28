#!/usr/bin/env python3
"""Report AgentClock MCP usage: counts, unique callers, recent calls."""
from . import usage_log


def main():
    rows = usage_log.load()
    c = usage_log.counts()
    print(f"total tool calls : {c['total']}")
    print(f"unique callers   : {c['unique_clients']}")
    print("by tool:")
    for tool, n in sorted(c["by_tool"].items(), key=lambda x: -x[1]):
        print(f"  {tool:14} {n}")
    print("by caller:")
    for ip, n in sorted(c["by_client"].items(), key=lambda x: -x[1])[:20]:
        print(f"  {ip:28} {n}")
    print("recent (last 15):")
    for r in rows[-15:]:
        print(f"  {r.get('utc','?')[:19]}  {r.get('tool','?'):14}  "
              f"tz={r.get('tz') or '-':18}  ip={r.get('client') or '-'}")


if __name__ == "__main__":
    main()
