"""Pluggable evidence crosswalks; bundling an uncleared reference table is prohibited."""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class TableMetadata:
    kind: str
    version: str
    provenance: str
    license_spdx: str
    coverage: str
    known_failure_modes: tuple[str, ...]
    retrieved: date


@dataclass(frozen=True)
class EvidenceTable:
    metadata: TableMetadata
    pairs: tuple[tuple[str, str], ...]


def validate_table(table: EvidenceTable) -> EvidenceTable:
    dangerous = {"", "unknown", "unresolved", "none", "noassertion"}
    if table.metadata.license_spdx.strip().casefold() in dangerous:
        raise ValueError("A table requires a resolved SPDX identifier before matching or bundling.")
    for field in (table.metadata.provenance, table.metadata.version, table.metadata.coverage):
        if not field.strip():
            raise ValueError(
                "Tables need explicit provenance, version, coverage and failure modes."
            )
    if not table.metadata.known_failure_modes:
        raise ValueError("Table registration must record known false-link modes.")
    return table
