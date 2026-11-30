set -eu

# Existing pytest fixtures own container cleanup on the disposable CI runner.
printf 'TESTCONTAINERS_RYUK_DISABLED=true\n' >> "$GITHUB_ENV"
