# Security

Report vulnerabilities to **vera@andalabx.com**. Please do not open a public
issue for an active exploit. Include the affected endpoint or file, a
reproduction, and the impact you observed.

## Scope

In scope: the AgentClock HTTP MCP endpoint, the stdio MCP server, the daemon,
the clock core, rate limiting, logging/privacy controls, and the deployment
units in this repository.

Out of scope: the public NTP servers, Cloudflare's edge, the hosting provider,
and third-party MCP clients. Please test against a local checkout rather than
degrading the public service.

## Supported versions

The `main` branch and the current public deployment are supported. There is no
long-term-support branch.

## Process

We aim to acknowledge a report within 3 business days and provide an initial
assessment within 7. There is no bug bounty. Do not include passwords, tokens,
or third-party personal data in a report. We will coordinate disclosure with
you after a fix is available.
