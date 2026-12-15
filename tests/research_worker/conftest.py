"""Provide a pristine migrated database to each queue and worker integration test."""

from tests.persistence.postgres_template import migrated_database as database

__all__ = ["database"]
