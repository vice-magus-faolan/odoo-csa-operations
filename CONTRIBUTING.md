# Contributing

Create a focused topic branch from `main` and open a pull request against
`main`. Describe the change and link related issues.

Run `git diff --check main...HEAD` before submitting. For add-on or runtime
changes, follow the [development verifier instructions](docs/development.md).
Use `./scripts/verify.sh --static` for offline checks. In your pull request,
list which checks you ran and which you could not run.
See [repository conventions](AGENTS.md) for add-on design and test expectations.

For suspected security vulnerabilities, follow the
[security policy](SECURITY.md) instead of opening an issue or pull request.
