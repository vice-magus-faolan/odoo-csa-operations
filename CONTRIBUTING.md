# Contributing

Create a focused topic branch from this repository's current default branch:
`main` before the rename, `19.0` after it. Use a Git remote that points to this
repository, not your fork.

```bash
remote=origin  # Use upstream if origin points to your fork.
base=19.0      # Use main while it is still the default.
git fetch "$remote" "$base" && git switch -c my-topic FETCH_HEAD
```

Before submitting, fetch the current base again and check your proposed diff.
If the default changed since you started, update `base` first.

```bash
git fetch "$remote" "$base" && git diff --check FETCH_HEAD...HEAD
```

Open a pull request against that same base branch. Describe the change and
link related issues. For add-on or runtime changes, follow the
[development verifier instructions](docs/development.md).
Use `./scripts/verify.sh --static` for offline checks. In your pull request,
list which checks you ran and which you could not run.
See [repository conventions](AGENTS.md) for add-on design and test expectations.

For suspected security vulnerabilities, follow the
[security policy](SECURITY.md) instead of opening an issue or pull request.
