"""Run lifecycle shared by api, triggers and engine (engine-design.md "Packages").

This package must not import api, engine or triggers (import-linter contract). It works on the
connection it is given; the caller decides the database role.
"""

from autoworkflows.runs.creation import RunCreationError, create_run

__all__ = ["RunCreationError", "create_run"]
