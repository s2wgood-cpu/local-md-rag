## Summary
Briefly describe what this PR changes and why.

## Related Issue
Closes #

## Type of Change
- [ ] Bug fix
- [ ] Feature
- [ ] Security hardening
- [ ] Performance / benchmark
- [ ] Documentation / CI / packaging

## Checklist
- [ ] Core runtime remains strictly **zero external dependencies** (`dependencies = []`)
- [ ] Unit tests pass locally (`PYTHONPATH=src python -m unittest discover -s tests -v`)
- [ ] Linting passes (`ruff check src tests benchmarks`)
- [ ] No personal data, private paths, API keys, or local IPs introduced
- [ ] Docs/changelog updated if user-facing behavior changed
- [ ] Tested on affected surface (CLI / MCP / Web UI)
