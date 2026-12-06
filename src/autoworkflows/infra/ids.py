"""Primary key generation. Every primary key is a UUIDv7 made in the app, never a DB default."""

import uuid

import uuid6


def new_id() -> uuid.UUID:
    """Return a new UUIDv7 as a stdlib UUID (uuid6 returns a subclass)."""
    return uuid.UUID(bytes=uuid6.uuid7().bytes)
