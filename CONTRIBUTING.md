# Contributing

Create a focused topic branch from `main` and open a pull request against
`main`. Describe the change and link related issues.

Run `git diff --check main...HEAD` before submitting. For add-on or runtime
changes, see the [Cycle 4 development runtime](docs/operations/cycle-4-runtime.md)
for prerequisites. If you have the configured Odoo 19 Community development
environment, run the applicable checks using the
[canonical verifier instructions](docs/development.md#verification-and-retention).
In the pull request, list which checks you ran and which you could not run,
including any verifier checks you could not run without that environment.
See [repository conventions](AGENTS.md) for add-on design and test expectations.

For suspected security vulnerabilities, follow the
[security policy](SECURITY.md) instead of opening an issue or pull request.
