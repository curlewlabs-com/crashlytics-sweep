# Contributing

Keep changes focused on the bucket-to-issue workflow. Include tests for new
behavior and bug fixes. Exercise the Firebase and GitHub response handling
with synthetic data.

From a Python 3.14 virtual environment:

```sh
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m unittest discover -s tests -v
mypy
```

CI also runs the shared [ci-baseline](https://github.com/curlewlabs-com/ci-baseline)
checks, including Ruff and strict Pyright.

## Releasing

A patch or minor release needs no approval: whoever cuts it follows the steps
below in order, on a `main` commit whose required checks have passed. A major
version, a 1.0, or a minor before 1.0 that changes an interface consumers use
needs the maintainer's explicit approval before its tag is pushed.

Create and push a fixed `vMAJOR.MINOR.PATCH` tag, then publish the same tag
through GitHub Releases with notes describing the changes. The release
includes GitHub's source archives.

## License

By submitting a contribution, you agree that it is dual licensed under the
MIT and Apache-2.0 licenses, without any additional terms or conditions.
