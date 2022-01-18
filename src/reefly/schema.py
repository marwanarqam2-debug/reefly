"""Append-only schema migrations.

Rules: never edit a released migration; add a new one. Every migration
must apply cleanly on top of all earlier versions, and new tables use
foreign keys so referential integrity is enforced by SQLite itself.
"""

from __future__ import annotations

MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
        CREATE TABLE audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            at TEXT NOT NULL,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            entity TEXT NOT NULL,
            entity_code TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX audit_log_entity_idx ON audit_log (entity, entity_code);
        CREATE INDEX audit_log_at_idx ON audit_log (at);

        CREATE TABLE exhibits (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            theme TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed', 'maintenance')),
            visitor_capacity INTEGER NOT NULL DEFAULT 0
                CHECK (visitor_capacity >= 0),
            opened_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE tanks (
            code TEXT PRIMARY KEY,
            exhibit_code TEXT NOT NULL REFERENCES exhibits (code),
            name TEXT NOT NULL,
            volume_litres REAL NOT NULL CHECK (volume_litres > 0),
            salinity_class TEXT NOT NULL
                CHECK (salinity_class IN ('fresh', 'brackish', 'marine')),
            temp_min_c REAL NOT NULL,
            temp_max_c REAL NOT NULL,
            bioload_capacity_kg REAL NOT NULL CHECK (bioload_capacity_kg > 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'quarantine', 'maintenance',
                                  'decommissioned')),
            commissioned_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (temp_min_c < temp_max_c)
        );
        CREATE INDEX tanks_exhibit_idx ON tanks (exhibit_code);

        CREATE TABLE species (
            code TEXT PRIMARY KEY,
            common_name TEXT NOT NULL,
            scientific_name TEXT NOT NULL UNIQUE,
            salinity_class TEXT NOT NULL
                CHECK (salinity_class IN ('fresh', 'brackish', 'marine')),
            temp_min_c REAL NOT NULL,
            temp_max_c REAL NOT NULL,
            ph_min REAL NOT NULL,
            ph_max REAL NOT NULL,
            salinity_min_ppt REAL NOT NULL,
            salinity_max_ppt REAL NOT NULL,
            diet TEXT NOT NULL
                CHECK (diet IN ('herbivore', 'carnivore', 'omnivore',
                                'planktivore', 'detritivore')),
            temperament TEXT NOT NULL
                CHECK (temperament IN ('peaceful', 'semi-aggressive',
                                       'aggressive', 'territorial')),
            adult_size_cm REAL NOT NULL CHECK (adult_size_cm > 0),
            conservation_status TEXT NOT NULL DEFAULT 'least-concern'
                CHECK (conservation_status IN (
                    'least-concern', 'near-threatened', 'vulnerable',
                    'endangered', 'critically-endangered', 'extinct-in-wild',
                    'data-deficient')),
            min_group_size INTEGER NOT NULL DEFAULT 1
                CHECK (min_group_size >= 1),
            bioload_kg REAL NOT NULL DEFAULT 0.1 CHECK (bioload_kg > 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (temp_min_c < temp_max_c),
            CHECK (ph_min < ph_max),
            CHECK (salinity_min_ppt <= salinity_max_ppt)
        );

        CREATE TABLE species_incompatibilities (
            species_a TEXT NOT NULL REFERENCES species (code),
            species_b TEXT NOT NULL REFERENCES species (code),
            reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            PRIMARY KEY (species_a, species_b),
            CHECK (species_a < species_b)
        );
        """,
    ),
]

LATEST_VERSION = MIGRATIONS[-1][0]
