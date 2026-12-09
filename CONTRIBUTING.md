# Contributing

Create a focused topic branch from `main` and open a pull request against
`main`. Describe the change, link related issues, and report the checks you
actually ran, including anything you could not run.

Run `git diff --check main...HEAD` before submitting. For add-on or runtime
changes, follow the [development and verification guide](docs/development.md)
and run the applicable checks in the configured Odoo 19 Community development
environment. Do not assume the verifier runs from a fresh checkout. See
[repository conventions](AGENTS.md) for add-on design and test expectations.

For suspected security vulnerabilities, follow the
[security policy](SECURITY.md) instead of opening an issue or pull request.
