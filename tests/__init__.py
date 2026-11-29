import os

# The tests use the built-in settings, not this machine's /etc/sol-pkg/sol-pkg.toml,
# and never this machine's install records.
os.environ["SOL_PKG_SETTINGS"] = os.devnull
os.environ["SOL_PKG_STATE"] = "/nonexistent/sol-pkg-tests"
