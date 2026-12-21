# Contributing to MyEngineer

Thank you for contributing!

## Development Setup

1. Install dependencies and apply database migrations:
   ```bash
   make install
   make migrate
   ```
2. Build the sandbox image (required for Docker sandbox execution):
   ```bash
   make sandbox-image
   ```
3. Run the backend and frontend dev servers:
   ```bash
   make dev
   ```

## Quality Checks

Before opening a pull request, ensure all checks pass:
```bash
make lint
make typecheck
make test
```

## Commit & PR Conventions

- Use [Conventional Commits](https://www.conventionalcommits.org/): `feat:`, `fix:`, `test:`, `docs:`, `chore:`.
- Keep PRs focused and include unit/integration tests for new behavior.
- Never commit `.env`, API keys, `*.key`, or `data/` files.
