#!/bin/sh
set -eu

# Run the local verification stages in order and stop at the first failure.

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
REPO_ROOT=$(CDPATH='' cd -- "$SCRIPT_DIR/.." && pwd)
cd "$REPO_ROOT"

fail() {
    echo "$1 failed" >&2
    exit 1
}

# The lint, format, type check, coverage, sbom and dependency audit stages use
# the ruff, mypy, coverage, cyclonedx_py and pip_audit modules of the same
# python3 (install them with: pip install -e ".[dev]").
# A missing module fails its stage unless ALLOW_NO_DEV_TOOLS=1 is set, which
# skips it instead.
have_module() {
    python3 -c "import $1" >/dev/null 2>&1
}

missing_tool() {
    if [ "${ALLOW_NO_DEV_TOOLS:-}" = "1" ]; then
        echo "$1 not installed; skipped by ALLOW_NO_DEV_TOOLS=1"
        return 0
    fi
    echo "$2 failed: python3 cannot import $1; run python3 -m pip install -e \".[dev]\" or set ALLOW_NO_DEV_TOOLS=1 to skip" >&2
    exit 1
}

echo "==> unit tests"
# Skip .pyc files: a test edited within the same second at the same size
# would otherwise run from stale bytecode.
if have_module coverage; then
    python3 -m coverage erase || fail "unit tests"
    PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="src${PYTHONPATH:+:$PYTHONPATH}" python3 -m coverage run --parallel-mode -m unittest discover -s tests || fail "unit tests"
else
    PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="src${PYTHONPATH:+:$PYTHONPATH}" python3 -m unittest discover -s tests || fail "unit tests"
fi

echo "==> coverage"
if have_module coverage; then
    # Parallel data files from the test run and its subprocesses are merged
    # first. The threshold is fail_under in pyproject.toml.
    python3 -m coverage combine -q || fail "coverage"
    python3 -m coverage report || fail "coverage"
else
    missing_tool coverage coverage
fi

echo "==> coverage gates"
# Diff coverage (80 percent of changed lines against DIFF_COVERAGE_BASE,
# default origin/main) and full-suite coverage against coverage-baseline.json.
if [ ! -f scripts/coverage_gate.py ]; then
    echo "scripts/coverage_gate.py not present; skipping"
elif have_module coverage; then
    # A shallow clone (the CI checkout) lacks origin/main and the merge base,
    # so fetch the full history of main first. A shallow clone that already
    # has the base and the merge base needs no network.
    base=${DIFF_COVERAGE_BASE:-origin/main}
    if [ "$(git rev-parse --is-shallow-repository 2>/dev/null || true)" = "true" ] &&
        ! git merge-base "$base" HEAD >/dev/null 2>&1; then
        echo "shallow clone; fetching the history of main from origin"
        git fetch --quiet --no-tags --unshallow origin '+refs/heads/main:refs/remotes/origin/main' || fail "coverage gates"
    fi
    report=$(mktemp "${TMPDIR:-/tmp}/coverage-gate.XXXXXX") || fail "coverage gates"
    # Remove the report on any exit, including an interrupt.
    trap 'rm -f "$report"' EXIT
    trap 'exit 1' HUP INT TERM
    if ! python3 -m coverage json -q -o "$report"; then
        rm -f "$report"
        fail "coverage gates"
    fi
    status=0
    python3 scripts/coverage_gate.py "$report" --base "$base" || status=$?
    rm -f "$report"
    trap - EXIT HUP INT TERM
    [ "$status" -eq 0 ] || fail "coverage gates"
else
    missing_tool coverage "coverage gates"
fi

echo "==> lint"
if have_module ruff; then
    python3 -m ruff check . || fail "lint"
else
    missing_tool ruff lint
fi

echo "==> format"
if have_module ruff; then
    # Run "python3 -m ruff format ." to fix a failure.
    python3 -m ruff format --check . || fail "format"
else
    missing_tool ruff format
fi

echo "==> type check"
if have_module mypy; then
    python3 -m mypy || fail "type check"
else
    missing_tool mypy "type check"
fi

echo "==> sbom"
if have_module cyclonedx_py; then
    # A CycloneDX SBOM of the python3 environment, with pyproject.toml as the
    # root component, goes to the ignored build/ folder. The old file is
    # removed first so a generator that writes nothing cannot pass on a stale
    # SBOM. scripts/check_sbom.py checks it lists the package and its extras.
    mkdir -p build || fail "sbom"
    rm -f build/sbom.cdx.json || fail "sbom"
    python3 -m cyclonedx_py environment --pyproject pyproject.toml --output-reproducible -o build/sbom.cdx.json || fail "sbom"
    python3 scripts/check_sbom.py build/sbom.cdx.json || fail "sbom"
else
    missing_tool cyclonedx_py sbom
fi

echo "==> dependency audit"
if have_module pip_audit; then
    # The runtime has no third-party dependencies, so this audits the packages
    # installed for this python3: the dev and test extras and their
    # dependencies after pip install -e ".[dev]". The editable project itself
    # is not on PyPI, so it is skipped.
    python3 -m pip_audit --skip-editable || fail "dependency audit"
else
    missing_tool pip_audit "dependency audit"
fi

echo "==> shell syntax"
sh -n bin/agent-platform || fail "shell syntax"
for f in scripts/*.sh; do
    case "$f" in "scripts/*.sh") continue ;; esac
    sh -n "$f" || fail "shell syntax"
done
if command -v shellcheck >/dev/null 2>&1; then
    # The wrapper uses the intentional 'CDPATH= cd' idiom, which SC1007
    # flags as a possible typo.
    shellcheck --exclude=SC1007 bin/agent-platform || fail "shell syntax"
    for f in scripts/*.sh; do
        case "$f" in "scripts/*.sh") continue ;; esac
        shellcheck "$f" || fail "shell syntax"
    done
else
    echo "shellcheck not installed; skipping"
fi

echo "==> inventory validator"
if [ -f scripts/check_inventories.py ]; then
    python3 scripts/check_inventories.py || fail "inventory validator"
else
    echo "scripts/check_inventories.py not present; skipping"
fi

echo "==> secret scan"
if command -v gitleaks >/dev/null 2>&1; then
    gitleaks dir . --no-banner --redact --exit-code 1 || fail "secret scan"
elif [ "${ALLOW_NO_GITLEAKS:-}" = "1" ]; then
    echo "gitleaks not installed; skipped by ALLOW_NO_GITLEAKS=1"
else
    echo "secret scan failed: gitleaks is not installed; install it or set ALLOW_NO_GITLEAKS=1 to skip" >&2
    exit 1
fi
