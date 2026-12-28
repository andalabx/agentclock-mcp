#!/usr/bin/env python3
"""AgentClock in-house analytics report. Reads analytics.jsonl.

Modes:
  summary   - headline numbers (default)
  funnel    - view -> copy -> tool call conversion
  sources   - where visitors came from (HN, direct, search, social)
  tools     - which MCP tools were called and by whom
  countries - approximate geo from IP is NOT done; use tz as a proxy
  raw N     - last N events

Every number comes from the event log. No estimates, no invented open rates.
"""
import sys, json
from collections import Counter, defaultdict
from . import usage_log


def load():
    return usage_log.load_analytics()


def hms(ts):
    import datetime
    return datetime.datetime.fromtimestamp(
        ts, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def summary(rows):
    by_event = Counter(r.get("event", "?") for r in rows)
    clients = {r.get("client", "") for r in rows if r.get("client")}
    sources = Counter(r.get("source", "") or "direct" for r in rows
                      if r.get("event") == "page_view")
    copies = Counter(r.get("target", "?") for r in rows if r.get("event") == "copy_click")
    tools = Counter(r.get("tool", "?") for r in rows if r.get("event") == "tool_call")
    zones = Counter(r.get("tz", "") or "(none)" for r in rows if r.get("event") == "tool_call")
    agents = Counter(r.get("agent", "") or "(not reported)" for r in rows if r.get("event") in ("tool_call", "mcp_init"))
    first = rows[0]["utc"] if rows else "none"
    last = rows[-1]["utc"] if rows else "none"
    lines = [
        "AGENTCLOCK ANALYTICS - SUMMARY",
        "",
        f"Total events: {len(rows)}",
        f"Unique IPs: {len(clients)}",
        f"First event: {first}",
        f"Last event:  {last}",
        "",
        "Events:",
    ]
    for k, v in by_event.most_common():
        lines.append(f"  {v:6}  {k}")
    lines += ["", "Page views by source:"]
    for k, v in sources.most_common():
        lines.append(f"  {v:6}  {k}")
    lines += ["", "Copy clicks by target:"]
    for k, v in copies.most_common():
        lines.append(f"  {v:6}  {k}")
    lines += ["", "Tool calls:"]
    for k, v in tools.most_common():
        lines.append(f"  {v:6}  {k}")
    lines += ["", "Caller timezones (tool calls):"]
    for k, v in zones.most_common(15):
        lines.append(f"  {v:6}  {k}")
    lines += ["", "Agents (self-reported clientInfo):"]
    for k, v in agents.most_common():
        lines.append(f"  {v:6}  {k}")
    return "\n".join(lines)


def funnel(rows):
    views = [r for r in rows if r.get("event") == "page_view"]
    copies = [r for r in rows if r.get("event") == "copy_click"]
    calls = [r for r in rows if r.get("event") == "tool_call"]
    view_ips = {r.get("client") for r in views if r.get("client")}
    copy_ips = {r.get("client") for r in copies if r.get("client")}
    call_ips = {r.get("client") for r in calls if r.get("client")}
    lines = [
        "AGENTCLOCK FUNNEL",
        "",
        f"Page views:       {len(views):6}  (unique IPs: {len(view_ips)})",
        f"Copy clicks:      {len(copies):6}  (unique IPs: {len(copy_ips)})",
        f"MCP tool calls:   {len(calls):6}  (unique IPs: {len(call_ips)})",
        "",
        "IP overlap (same IP seen in both stages):",
        f"  view -> copy:   {len(view_ips & copy_ips)}",
        f"  copy -> call:   {len(copy_ips & call_ips)}",
        f"  view -> call:   {len(view_ips & call_ips)}",
        "",
        "Honest note: an IP overlap is not a confirmed person. NAT, VPNs and",
        "different devices break the chain, and one person may use several IPs.",
        "Treat these as directional, not exact conversion rates.",
    ]
    return "\n".join(lines)


def sources(rows):
    by = defaultdict(Counter)
    for r in rows:
        if r.get("event") == "page_view":
            by[r.get("source", "") or "direct"][r.get("path", "?")] += 1
    lines = ["AGENTCLOCK TRAFFIC SOURCES", ""]
    for src, paths in sorted(by.items(), key=lambda x: -sum(x[1].values())):
        lines.append(f"{src}: {sum(paths.values())} views")
        for p, n in paths.most_common():
            lines.append(f"  {n:6}  {p}")
    hn = [r for r in rows if r.get("source") == "hn"]
    lines += ["", f"Show HN events (all types): {len(hn)}"]
    return "\n".join(lines)


def tools(rows):
    by = defaultdict(Counter)
    for r in rows:
        if r.get("event") == "tool_call":
            by[r.get("tool", "?")][r.get("client", "") or "(unknown)"] += 1
    lines = ["AGENTCLOCK TOOL CALLS", ""]
    total = sum(sum(c.values()) for c in by.values())
    for tool, clients in sorted(by.items(), key=lambda x: -sum(x[1].values())):
        n = sum(clients.values())
        lines.append(f"{tool}: {n} calls from {len(clients)} IPs")
        for ip, c in clients.most_common(10):
            lines.append(f"  {c:6}  {ip}")
    lines += ["", f"Total tool calls: {total}"]
    return "\n".join(lines)


def agents_report(rows):
    by = defaultdict(Counter)
    for r in rows:
        if r.get("event") in ("tool_call", "mcp_init"):
            name = r.get("agent", "") or "(not reported)"
            ver = r.get("agent_version", "") or "(no version)"
            by[name][ver] += 1
    lines = ["AGENTCLOCK CALLING AGENTS", "",
             "Names and versions are self-reported by each MCP client at the",
             "handshake. A client can send a generic SDK name or nothing at all.", ""]
    if not by:
        lines.append("No agent identity recorded yet (events predate this feature).")
    for name, vers in sorted(by.items(), key=lambda x: -sum(x[1].values())):
        n = sum(vers.values())
        lines.append(f"{name}: {n} events")
        for ver, c in vers.most_common():
            lines.append(f"  {c:6}  v{ver}")
    return "\n".join(lines)


def raw(rows, n):
    lines = [f"AGENTCLOCK LAST {n} EVENTS", ""]
    for r in rows[-n:]:
        bits = [r.get("utc", "?"), r.get("event", "?"),
                r.get("target") or r.get("tool") or r.get("path", ""),
                r.get("source", ""), r.get("client", ""), r.get("tz", "")]
        lines.append(" | ".join(str(b) for b in bits if b))
    return "\n".join(lines)


def main():
    rows = load()
    mode = sys.argv[1] if len(sys.argv) > 1 else "summary"
    if mode == "summary":
        print(summary(rows))
    elif mode == "funnel":
        print(funnel(rows))
    elif mode == "sources":
        print(sources(rows))
    elif mode == "tools":
        print(tools(rows))
    elif mode == "agents":
        print(agents_report(rows))
    elif mode == "raw":
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 20
        print(raw(rows, n))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
