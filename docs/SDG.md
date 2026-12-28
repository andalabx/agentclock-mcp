# SDG relevance

AgentClock is a free, open-source time service for AI agents. It provides a
public infrastructure input: an NTP-anchored clock that an agent can query over
MCP instead of guessing elapsed time.

## Primary goal

**SDG 9: Industry, Innovation and Infrastructure**, target 9.c: significantly
increase access to information and communications technology and strive to
provide universal and affordable access to the Internet in least developed
countries by 2020. AgentClock does not itself provide Internet access. It is a
zero-cost, no-account, open-source API and a small, self-hostable service; it
lowers the cost of building agents that need a reliable clock.

## Supporting goal

**SDG 17: Partnerships for the Goals**, target 17.6: enhance North-South,
South-South and triangular regional and international cooperation on and access
to science, technology and innovation, and enhance knowledge sharing on
mutually agreed terms. The implementation, tests, standards mapping, and
operational notes are public under MIT so other projects and organisations can
inspect, reuse, and self-host the same service.

## Evidence and limits

The service removes a common source of error in agent runtimes: an agent's
inability to check real elapsed time. It is infrastructure, not a measured
outcome. We do not yet have independent impact metrics tying AgentClock to a
particular SDG target; this page states the intended contribution and the
mechanism, not a claim of demonstrated development impact. Use cases include
long-running agent tasks, deadline-aware workflows, and reproducible timing in
research and education.

The open-source repository, public endpoint, privacy notice, and tests are the
evidence for the contribution.
