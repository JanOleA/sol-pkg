import os

# The tests use the built-in settings, not this machine's /etc/sol-pkg/sol-pkg.toml.
os.environ["SOL_PKG_SETTINGS"] = os.devnull
