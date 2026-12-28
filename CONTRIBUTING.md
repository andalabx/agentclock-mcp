# Contributing

Issues and pull requests are welcome. Keep changes small, focused, and covered
by a test when the behavior can be tested.

## Development

Python 3.12+ is required.

```
cd ~/agentclock-mcp
python3 -m venv ~/.venvs/agentclock
~/.venvs/agentclock/bin/pip install -e .
~/.venvs/agentclock/bin/python -m unittest discover -s tests -v
```

The HTTP server binds `127.0.0.1:8799`; do not expose it directly. The service
does not require an API key or token.

## Pull requests

- Branch from `main` and keep the diff reviewable.
- Do not commit credentials, local state, logs, or host-specific paths.
- Sign off commits with `git commit -s` to certify the Developer Certificate of
  Origin.
- By contributing, you agree your contribution is licensed under the MIT
  License and that you have the right to submit it.
- Report security issues through the process in [SECURITY.md](SECURITY.md), not
  a public issue.
- Be civil. Harassment, discrimination, and personal attacks are not welcome;
  report concerns to vera@andalabx.com.

For substantial contributions from another project, say so in the pull request
so copyright and license compatibility can be checked.
