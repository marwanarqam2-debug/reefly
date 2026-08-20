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

MIGRATIONS.append(
    (
        2,
        """
        CREATE TABLE specimens (
            code TEXT PRIMARY KEY,
            species_code TEXT NOT NULL REFERENCES species (code),
            tank_code TEXT REFERENCES tanks (code),
            name TEXT NOT NULL DEFAULT '',
            quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1),
            sex TEXT NOT NULL DEFAULT 'unknown'
                CHECK (sex IN ('male', 'female', 'mixed', 'unknown')),
            life_stage TEXT NOT NULL DEFAULT 'adult'
                CHECK (life_stage IN ('egg', 'larva', 'juvenile', 'subadult',
                                      'adult', 'senior')),
            status TEXT NOT NULL DEFAULT 'resident'
                CHECK (status IN ('resident', 'quarantine', 'deceased',
                                  'transferred-out', 'released')),
            acquired_on TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX specimens_tank_idx ON specimens (tank_code, status);
        CREATE INDEX specimens_species_idx ON specimens (species_code, status);

        CREATE TABLE quarantine_cases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            intake_on TEXT NOT NULL,
            observation_days INTEGER NOT NULL CHECK (observation_days >= 1),
            status TEXT NOT NULL DEFAULT 'observing'
                CHECK (status IN ('observing', 'cleared', 'released',
                                  'rejected')),
            symptoms TEXT NOT NULL DEFAULT '',
            cleared_on TEXT,
            released_on TEXT,
            destination_tank_code TEXT REFERENCES tanks (code),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX quarantine_specimen_idx
            ON quarantine_cases (specimen_code, status);

        CREATE TABLE transfers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            from_tank_code TEXT REFERENCES tanks (code),
            to_tank_code TEXT REFERENCES tanks (code),
            reason TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            at TEXT NOT NULL
        );
        CREATE INDEX transfers_specimen_idx ON transfers (specimen_code);

        CREATE TABLE mortality_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            quantity INTEGER NOT NULL CHECK (quantity >= 1),
            died_on TEXT NOT NULL,
            cause TEXT NOT NULL DEFAULT '',
            necropsy TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            at TEXT NOT NULL
        );
        """,
    )
)

MIGRATIONS.append(
    (
        3,
        """
        CREATE TABLE water_tests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            tested_at TEXT NOT NULL,
            tester TEXT NOT NULL,
            temperature_c REAL,
            ph REAL,
            ammonia_mg_l REAL,
            nitrite_mg_l REAL,
            nitrate_mg_l REAL,
            salinity_ppt REAL,
            alkalinity_dkh REAL,
            calcium_mg_l REAL,
            dissolved_oxygen_mg_l REAL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX water_tests_tank_idx ON water_tests (tank_code, tested_at);

        CREATE TABLE water_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            test_id INTEGER NOT NULL REFERENCES water_tests (id),
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            parameter TEXT NOT NULL,
            value REAL NOT NULL,
            severity TEXT NOT NULL CHECK (severity IN ('warning', 'critical')),
            species_code TEXT REFERENCES species (code),
            message TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'acknowledged', 'resolved')),
            acknowledged_by TEXT,
            acknowledged_at TEXT,
            resolved_by TEXT,
            resolved_at TEXT,
            resolution TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX water_alerts_tank_idx
            ON water_alerts (tank_code, status);
        """,
    )
)

MIGRATIONS.append(
    (
        4,
        """
        CREATE TABLE feed_items (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('pellet', 'flake', 'frozen', 'live',
                                'gel', 'vegetable', 'supplement')),
            stock_grams REAL NOT NULL DEFAULT 0 CHECK (stock_grams >= 0),
            reorder_grams REAL NOT NULL DEFAULT 0
                CHECK (reorder_grams >= 0),
            expires_on TEXT,
            supplier TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE feeding_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            specimen_code TEXT REFERENCES specimens (code),
            feed_code TEXT NOT NULL REFERENCES feed_items (code),
            ration_grams REAL NOT NULL CHECK (ration_grams > 0),
            interval_days INTEGER NOT NULL DEFAULT 1
                CHECK (interval_days >= 1),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'paused', 'ended')),
            starts_on TEXT NOT NULL,
            next_due_on TEXT NOT NULL,
            last_fed_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX feeding_plans_due_idx
            ON feeding_plans (status, next_due_on);
        CREATE INDEX feeding_plans_tank_idx ON feeding_plans (tank_code);

        CREATE TABLE feeding_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id INTEGER NOT NULL REFERENCES feeding_plans (id),
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            feed_code TEXT NOT NULL REFERENCES feed_items (code),
            grams REAL NOT NULL CHECK (grams > 0),
            fed_on TEXT NOT NULL,
            fed_by TEXT NOT NULL,
            deviation_percent REAL NOT NULL DEFAULT 0,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX feeding_events_tank_idx
            ON feeding_events (tank_code, fed_on);
        """,
    )
)

MIGRATIONS.append(
    (
        5,
        """
        CREATE TABLE health_checks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            kind TEXT NOT NULL DEFAULT 'routine'
                CHECK (kind IN ('routine', 'vet', 'intake', 'follow-up',
                                'necropsy-review')),
            condition TEXT NOT NULL
                CHECK (condition IN ('excellent', 'good', 'fair', 'poor',
                                     'critical')),
            checked_on TEXT NOT NULL,
            checked_by TEXT NOT NULL,
            weight_kg REAL CHECK (weight_kg IS NULL OR weight_kg > 0),
            length_cm REAL CHECK (length_cm IS NULL OR length_cm > 0),
            findings TEXT NOT NULL DEFAULT '',
            next_due_on TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX health_checks_specimen_idx
            ON health_checks (specimen_code, checked_on);

        CREATE TABLE medications (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            unit TEXT NOT NULL DEFAULT 'ml'
                CHECK (unit IN ('ml', 'g', 'mg', 'tablets')),
            stock_amount REAL NOT NULL DEFAULT 0
                CHECK (stock_amount >= 0),
            reorder_amount REAL NOT NULL DEFAULT 0
                CHECK (reorder_amount >= 0),
            expires_on TEXT,
            withdrawal_days INTEGER NOT NULL DEFAULT 0
                CHECK (withdrawal_days >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE treatment_courses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            tank_code TEXT REFERENCES tanks (code),
            medication_code TEXT NOT NULL REFERENCES medications (code),
            diagnosis TEXT NOT NULL DEFAULT '',
            dose_basis TEXT NOT NULL
                CHECK (dose_basis IN ('per-litre', 'per-kg', 'flat')),
            dose_rate REAL NOT NULL CHECK (dose_rate > 0),
            dose_amount REAL NOT NULL CHECK (dose_amount > 0),
            interval_days INTEGER NOT NULL DEFAULT 1
                CHECK (interval_days >= 1),
            total_doses INTEGER NOT NULL CHECK (total_doses >= 1),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'completed', 'stopped')),
            starts_on TEXT NOT NULL,
            next_due_on TEXT NOT NULL,
            completed_on TEXT,
            withdrawal_until TEXT,
            stopped_reason TEXT NOT NULL DEFAULT '',
            prescribed_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX treatment_courses_due_idx
            ON treatment_courses (status, next_due_on);
        CREATE INDEX treatment_courses_specimen_idx
            ON treatment_courses (specimen_code, status);

        CREATE TABLE treatment_doses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_id INTEGER NOT NULL
                REFERENCES treatment_courses (id),
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            medication_code TEXT NOT NULL REFERENCES medications (code),
            amount REAL NOT NULL CHECK (amount > 0),
            given_on TEXT NOT NULL,
            given_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX treatment_doses_course_idx
            ON treatment_doses (course_id, given_on);
        """,
    )
)

MIGRATIONS.append(
    (
        6,
        """
        CREATE TABLE equipment (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('pump', 'filter', 'chiller', 'heater',
                                'uv-steriliser', 'skimmer', 'light',
                                'sensor', 'ozone', 'backup-power')),
            tank_code TEXT REFERENCES tanks (code),
            exhibit_code TEXT REFERENCES exhibits (code),
            manufacturer TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'running'
                CHECK (status IN ('running', 'degraded', 'down',
                                  'maintenance', 'decommissioned')),
            critical INTEGER NOT NULL DEFAULT 0 CHECK (critical IN (0, 1)),
            installed_on TEXT NOT NULL,
            maintenance_interval_days INTEGER NOT NULL
                CHECK (maintenance_interval_days >= 1),
            last_maintenance_on TEXT,
            next_maintenance_on TEXT NOT NULL,
            purchase_cost_cents INTEGER
                CHECK (purchase_cost_cents IS NULL
                       OR purchase_cost_cents >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((tank_code IS NULL) != (exhibit_code IS NULL))
        );
        CREATE INDEX equipment_tank_idx ON equipment (tank_code, status);
        CREATE INDEX equipment_due_idx
            ON equipment (status, next_maintenance_on);

        CREATE TABLE equipment_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            equipment_code TEXT NOT NULL REFERENCES equipment (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('flow-lpm', 'pressure-kpa', 'temp-delta-c',
                                'lamp-hours', 'power-w', 'orp-mv')),
            value REAL NOT NULL,
            expected_min REAL,
            expected_max REAL,
            in_band INTEGER NOT NULL CHECK (in_band IN (0, 1)),
            read_on TEXT NOT NULL,
            read_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX equipment_readings_idx
            ON equipment_readings (equipment_code, kind, read_on);

        CREATE TABLE maintenance_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            equipment_code TEXT NOT NULL REFERENCES equipment (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('inspection', 'cleaning', 'media-change',
                                'lamp-change', 'calibration', 'repair',
                                'overhaul')),
            done_on TEXT NOT NULL,
            done_by TEXT NOT NULL,
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            downtime_hours REAL NOT NULL DEFAULT 0
                CHECK (downtime_hours >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX maintenance_records_idx
            ON maintenance_records (equipment_code, done_on);
        """,
    )
)

MIGRATIONS.append(
    (
        7,
        """
        CREATE TABLE ticket_types (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL
                CHECK (category IN ('adult', 'child', 'senior', 'student',
                                    'member-guest', 'carer')),
            price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
            valid_days INTEGER NOT NULL DEFAULT 1
                CHECK (valid_days BETWEEN 1 AND 365),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE membership_plans (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
            duration_days INTEGER NOT NULL CHECK (duration_days >= 1),
            max_household INTEGER NOT NULL CHECK (max_household >= 1),
            guest_passes INTEGER NOT NULL DEFAULT 0
                CHECK (guest_passes >= 0),
            ticket_discount_percent INTEGER NOT NULL DEFAULT 0
                CHECK (ticket_discount_percent BETWEEN 0 AND 100),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE members (
            code TEXT PRIMARY KEY,
            plan_code TEXT NOT NULL REFERENCES membership_plans (code),
            name TEXT NOT NULL,
            email TEXT NOT NULL DEFAULT '',
            household_size INTEGER NOT NULL DEFAULT 1
                CHECK (household_size >= 1),
            joined_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'lapsed', 'suspended',
                                  'cancelled')),
            guest_passes_remaining INTEGER NOT NULL DEFAULT 0
                CHECK (guest_passes_remaining >= 0),
            renewals INTEGER NOT NULL DEFAULT 0 CHECK (renewals >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (expires_on >= joined_on)
        );
        CREATE INDEX members_status_idx ON members (status, expires_on);
        CREATE INDEX members_email_idx ON members (email, status);

        CREATE TABLE ticket_sales (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_type_code TEXT NOT NULL REFERENCES ticket_types (code),
            quantity INTEGER NOT NULL CHECK (quantity >= 1),
            unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents >= 0),
            discount_percent INTEGER NOT NULL DEFAULT 0
                CHECK (discount_percent BETWEEN 0 AND 100),
            total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
            sold_on TEXT NOT NULL,
            valid_from TEXT NOT NULL,
            valid_until TEXT NOT NULL,
            channel TEXT NOT NULL DEFAULT 'walkup'
                CHECK (channel IN ('walkup', 'online', 'box-office',
                                   'group', 'partner')),
            buyer_name TEXT NOT NULL DEFAULT '',
            member_code TEXT REFERENCES members (code),
            status TEXT NOT NULL DEFAULT 'valid'
                CHECK (status IN ('valid', 'partially-used', 'used',
                                  'refunded')),
            redeemed_quantity INTEGER NOT NULL DEFAULT 0
                CHECK (redeemed_quantity >= 0),
            refund_cents INTEGER NOT NULL DEFAULT 0
                CHECK (refund_cents >= 0),
            refund_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (valid_until >= valid_from),
            CHECK (redeemed_quantity <= quantity)
        );
        CREATE INDEX ticket_sales_sold_idx ON ticket_sales (sold_on, status);
        CREATE INDEX ticket_sales_member_idx ON ticket_sales (member_code);

        CREATE TABLE group_bookings (
            code TEXT PRIMARY KEY,
            organisation TEXT NOT NULL,
            contact_name TEXT NOT NULL DEFAULT '',
            contact_email TEXT NOT NULL DEFAULT '',
            exhibit_code TEXT REFERENCES exhibits (code),
            visit_on TEXT NOT NULL,
            adults INTEGER NOT NULL CHECK (adults >= 0),
            children INTEGER NOT NULL DEFAULT 0 CHECK (children >= 0),
            adult_price_cents INTEGER NOT NULL DEFAULT 0
                CHECK (adult_price_cents >= 0),
            child_price_cents INTEGER NOT NULL DEFAULT 0
                CHECK (child_price_cents >= 0),
            total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
            deposit_paid_cents INTEGER NOT NULL DEFAULT 0
                CHECK (deposit_paid_cents >= 0),
            refund_cents INTEGER NOT NULL DEFAULT 0
                CHECK (refund_cents >= 0),
            status TEXT NOT NULL DEFAULT 'enquiry'
                CHECK (status IN ('enquiry', 'confirmed', 'checked-in',
                                  'completed', 'cancelled', 'no-show')),
            actual_party_size INTEGER
                CHECK (actual_party_size IS NULL OR actual_party_size >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (adults + children >= 1),
            CHECK (deposit_paid_cents <= total_cents)
        );
        CREATE INDEX group_bookings_visit_idx
            ON group_bookings (visit_on, status);

        CREATE TABLE admissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL
                CHECK (kind IN ('ticket', 'member', 'group', 'comp')),
            party_size INTEGER NOT NULL CHECK (party_size >= 1),
            admitted_on TEXT NOT NULL,
            admitted_by TEXT NOT NULL,
            sale_id INTEGER REFERENCES ticket_sales (id),
            member_code TEXT REFERENCES members (code),
            group_code TEXT REFERENCES group_bookings (code),
            exhibit_code TEXT REFERENCES exhibits (code),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX admissions_day_idx ON admissions (admitted_on, kind);
        CREATE INDEX admissions_member_idx ON admissions (member_code);

        CREATE TABLE payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL
                CHECK (kind IN ('ticket', 'membership', 'group-deposit',
                                'refund', 'event', 'retail', 'donation')),
            amount_cents INTEGER NOT NULL,
            reference TEXT NOT NULL,
            paid_on TEXT NOT NULL,
            method TEXT NOT NULL
                CHECK (method IN ('cash', 'card', 'online', 'transfer',
                                  'comp')),
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX payments_day_idx ON payments (paid_on, kind);
        CREATE INDEX payments_ref_idx ON payments (reference);
        """,
    )
)

MIGRATIONS.append(
    (
        8,
        """
        CREATE TABLE events (
            code TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('talk', 'feeding-show', 'tour', 'workshop',
                                'encounter', 'late-opening', 'sleepover')),
            exhibit_code TEXT REFERENCES exhibits (code),
            tank_code TEXT REFERENCES tanks (code),
            presenter TEXT NOT NULL DEFAULT '',
            event_date TEXT NOT NULL,
            start_time TEXT NOT NULL,
            duration_minutes INTEGER NOT NULL
                CHECK (duration_minutes BETWEEN 5 AND 1440),
            capacity INTEGER NOT NULL CHECK (capacity >= 1),
            price_cents INTEGER NOT NULL DEFAULT 0 CHECK (price_cents >= 0),
            member_price_cents INTEGER
                CHECK (member_price_cents IS NULL
                       OR member_price_cents >= 0),
            min_age INTEGER NOT NULL DEFAULT 0 CHECK (min_age >= 0),
            description TEXT NOT NULL DEFAULT '',
            series_code TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'cancelled', 'completed')),
            cancel_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX events_day_idx ON events (event_date, status);
        CREATE INDEX events_exhibit_idx ON events (exhibit_code, event_date);
        CREATE INDEX events_presenter_idx ON events (presenter, event_date);

        CREATE TABLE event_bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_code TEXT NOT NULL REFERENCES events (code),
            party_size INTEGER NOT NULL CHECK (party_size >= 1),
            name TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL DEFAULT '',
            member_code TEXT REFERENCES members (code),
            unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents >= 0),
            total_cents INTEGER NOT NULL DEFAULT 0 CHECK (total_cents >= 0),
            status TEXT NOT NULL DEFAULT 'booked'
                CHECK (status IN ('booked', 'waitlisted', 'checked-in',
                                  'cancelled', 'no-show')),
            booked_on TEXT NOT NULL,
            refund_cents INTEGER NOT NULL DEFAULT 0
                CHECK (refund_cents >= 0),
            checked_in_party_size INTEGER
                CHECK (checked_in_party_size IS NULL
                       OR checked_in_party_size >= 1),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX event_bookings_event_idx
            ON event_bookings (event_code, status);
        CREATE INDEX event_bookings_member_idx
            ON event_bookings (member_code);
        """,
    )
)

MIGRATIONS.append(
    (
        9,
        """
        CREATE TABLE breeding_groups (
            code TEXT PRIMARY KEY,
            species_code TEXT NOT NULL REFERENCES species (code),
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            male_specimen_code TEXT REFERENCES specimens (code),
            female_specimen_code TEXT REFERENCES specimens (code),
            group_specimen_code TEXT REFERENCES specimens (code),
            status TEXT NOT NULL DEFAULT 'conditioning'
                CHECK (status IN ('conditioning', 'paired', 'resting',
                                  'retired')),
            rest_days INTEGER NOT NULL DEFAULT 30 CHECK (rest_days >= 0),
            started_on TEXT NOT NULL,
            last_spawned_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((male_specimen_code IS NOT NULL
                    AND female_specimen_code IS NOT NULL
                    AND group_specimen_code IS NULL)
                   OR (male_specimen_code IS NULL
                       AND female_specimen_code IS NULL
                       AND group_specimen_code IS NOT NULL))
        );
        CREATE INDEX breeding_groups_species_idx
            ON breeding_groups (species_code, status);

        CREATE TABLE spawning_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_code TEXT NOT NULL REFERENCES breeding_groups (code),
            spawned_on TEXT NOT NULL,
            method TEXT NOT NULL DEFAULT 'natural'
                CHECK (method IN ('natural', 'induced', 'strip-spawned',
                                  'unknown')),
            egg_count INTEGER CHECK (egg_count IS NULL OR egg_count >= 0),
            fertilisation_percent REAL
                CHECK (fertilisation_percent IS NULL
                       OR fertilisation_percent BETWEEN 0 AND 100),
            incubation_days INTEGER NOT NULL DEFAULT 7
                CHECK (incubation_days >= 0),
            expected_hatch_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'incubating'
                CHECK (status IN ('incubating', 'hatched', 'failed',
                                  'discarded')),
            hatched_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX spawning_group_idx
            ON spawning_events (group_code, spawned_on);
        CREATE INDEX spawning_status_idx
            ON spawning_events (status, expected_hatch_on);

        CREATE TABLE cohorts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            spawning_id INTEGER NOT NULL REFERENCES spawning_events (id),
            species_code TEXT NOT NULL REFERENCES species (code),
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            stage TEXT NOT NULL DEFAULT 'larva'
                CHECK (stage IN ('egg', 'larva', 'fry', 'juvenile',
                                 'graduated', 'lost')),
            initial_count INTEGER NOT NULL CHECK (initial_count >= 1),
            current_count INTEGER NOT NULL CHECK (current_count >= 0),
            hatched_on TEXT NOT NULL,
            stage_changed_on TEXT NOT NULL,
            graduated_specimen_code TEXT REFERENCES specimens (code),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (current_count <= initial_count)
        );
        CREATE INDEX cohorts_stage_idx ON cohorts (stage, species_code);
        CREATE INDEX cohorts_tank_idx ON cohorts (tank_code, stage);

        CREATE TABLE cohort_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cohort_id INTEGER NOT NULL REFERENCES cohorts (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('mortality', 'cull', 'transfer-out',
                                'recount', 'graduation', 'stage')),
            quantity INTEGER NOT NULL,
            count_after INTEGER NOT NULL CHECK (count_after >= 0),
            event_on TEXT NOT NULL,
            actor TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX cohort_events_idx ON cohort_events (cohort_id, id);
        """,
    )
)

MIGRATIONS.append(
    (
        10,
        """
        CREATE TABLE keepers (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'keeper'
                CHECK (role IN ('senior-keeper', 'keeper', 'diver',
                                'educator', 'technician', 'vet-tech',
                                'manager')),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'on-leave', 'inactive')),
            hired_on TEXT NOT NULL,
            dive_cert_level TEXT NOT NULL DEFAULT 'none'
                CHECK (dive_cert_level IN ('none', 'open-water',
                                           'advanced', 'rescue',
                                           'divemaster')),
            dive_cert_expires_on TEXT,
            first_aid_expires_on TEXT,
            max_weekly_hours REAL NOT NULL DEFAULT 40
                CHECK (max_weekly_hours > 0 AND max_weekly_hours <= 80),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((dive_cert_level = 'none'
                    AND dive_cert_expires_on IS NULL)
                   OR (dive_cert_level != 'none'
                       AND dive_cert_expires_on IS NOT NULL))
        );
        CREATE INDEX keepers_status_idx ON keepers (status, role);

        CREATE TABLE keeper_shifts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            shift_date TEXT NOT NULL,
            start_minute INTEGER NOT NULL
                CHECK (start_minute BETWEEN 0 AND 1439),
            end_minute INTEGER NOT NULL
                CHECK (end_minute BETWEEN 1 AND 1440),
            kind TEXT NOT NULL DEFAULT 'day'
                CHECK (kind IN ('day', 'evening', 'night', 'on-call')),
            exhibit_code TEXT REFERENCES exhibits (code),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'completed', 'absent',
                                  'cancelled')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (end_minute > start_minute)
        );
        CREATE INDEX keeper_shifts_keeper_idx
            ON keeper_shifts (keeper_code, shift_date, status);
        CREATE INDEX keeper_shifts_day_idx
            ON keeper_shifts (shift_date, status);

        CREATE TABLE keeper_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'general'
                CHECK (kind IN ('feeding', 'water-test', 'cleaning',
                                'dive', 'maintenance', 'health-check',
                                'education', 'general')),
            priority TEXT NOT NULL DEFAULT 'normal'
                CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'in-progress', 'blocked',
                                  'done', 'cancelled')),
            keeper_code TEXT REFERENCES keepers (code),
            tank_code TEXT REFERENCES tanks (code),
            exhibit_code TEXT REFERENCES exhibits (code),
            due_on TEXT NOT NULL,
            due_minute INTEGER
                CHECK (due_minute IS NULL
                       OR due_minute BETWEEN 0 AND 1439),
            recurrence_days INTEGER
                CHECK (recurrence_days IS NULL
                       OR recurrence_days BETWEEN 1 AND 365),
            blocked_reason TEXT NOT NULL DEFAULT '',
            completed_on TEXT,
            completed_by TEXT REFERENCES keepers (code),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX keeper_tasks_keeper_idx
            ON keeper_tasks (keeper_code, status, due_on);
        CREATE INDEX keeper_tasks_due_idx
            ON keeper_tasks (status, due_on);

        CREATE TABLE dive_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            buddy_code TEXT REFERENCES keepers (code),
            dive_date TEXT NOT NULL,
            start_minute INTEGER NOT NULL
                CHECK (start_minute BETWEEN 0 AND 1439),
            duration_minutes INTEGER NOT NULL DEFAULT 60
                CHECK (duration_minutes BETWEEN 1 AND 240),
            purpose TEXT NOT NULL DEFAULT 'cleaning'
                CHECK (purpose IN ('cleaning', 'inspection', 'feeding',
                                   'repair', 'survey')),
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'completed', 'aborted')),
            visibility_m REAL
                CHECK (visibility_m IS NULL OR visibility_m >= 0),
            water_temp_c REAL,
            findings TEXT NOT NULL DEFAULT '',
            abort_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (buddy_code IS NULL OR buddy_code != keeper_code)
        );
        CREATE INDEX dive_sessions_tank_idx
            ON dive_sessions (tank_code, dive_date, status);
        CREATE INDEX dive_sessions_keeper_idx
            ON dive_sessions (keeper_code, dive_date, status);
        """,
    )
)

MIGRATIONS.append(
    (
        11,
        """
        CREATE TABLE donors (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'individual'
                CHECK (kind IN ('individual', 'household', 'business',
                                'foundation')),
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            anonymous INTEGER NOT NULL DEFAULT 0
                CHECK (anonymous IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'inactive')),
            joined_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE campaigns (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            goal_cents INTEGER NOT NULL CHECK (goal_cents > 0),
            starts_on TEXT NOT NULL,
            ends_on TEXT,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'active', 'closed')),
            purpose TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (ends_on IS NULL OR ends_on >= starts_on)
        );

        CREATE TABLE pledges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            donor_code TEXT NOT NULL REFERENCES donors (code),
            campaign_code TEXT REFERENCES campaigns (code),
            total_cents INTEGER NOT NULL CHECK (total_cents > 0),
            instalment_cents INTEGER NOT NULL
                CHECK (instalment_cents > 0
                       AND instalment_cents <= total_cents),
            frequency TEXT NOT NULL DEFAULT 'monthly'
                CHECK (frequency IN ('monthly', 'quarterly', 'annual')),
            starts_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'completed', 'cancelled',
                                  'defaulted')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX pledges_donor_idx ON pledges (donor_code, status);

        CREATE TABLE sponsorships (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            donor_code TEXT NOT NULL REFERENCES donors (code),
            specimen_code TEXT REFERENCES specimens (code),
            tank_code TEXT REFERENCES tanks (code),
            exhibit_code TEXT REFERENCES exhibits (code),
            monthly_cents INTEGER NOT NULL CHECK (monthly_cents > 0),
            term_months INTEGER NOT NULL
                CHECK (term_months BETWEEN 1 AND 60),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            next_due_on TEXT NOT NULL,
            last_paid_on TEXT,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'lapsed', 'cancelled',
                                  'completed')),
            exclusive INTEGER NOT NULL DEFAULT 0
                CHECK (exclusive IN (0, 1)),
            recognition_name TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((specimen_code IS NOT NULL) + (tank_code IS NOT NULL)
                   + (exhibit_code IS NOT NULL) = 1)
        );
        CREATE INDEX sponsorships_donor_idx
            ON sponsorships (donor_code, status);
        CREATE INDEX sponsorships_due_idx
            ON sponsorships (status, next_due_on);

        CREATE TABLE donations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            receipt_number TEXT NOT NULL UNIQUE,
            donor_code TEXT REFERENCES donors (code),
            campaign_code TEXT REFERENCES campaigns (code),
            pledge_id INTEGER REFERENCES pledges (id),
            sponsorship_id INTEGER REFERENCES sponsorships (id),
            kind TEXT NOT NULL DEFAULT 'one-off'
                CHECK (kind IN ('one-off', 'pledge-instalment',
                                'sponsorship')),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            donated_on TEXT NOT NULL,
            method TEXT NOT NULL DEFAULT 'card'
                CHECK (method IN ('cash', 'card', 'online', 'transfer')),
            status TEXT NOT NULL DEFAULT 'received'
                CHECK (status IN ('received', 'refunded')),
            refund_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX donations_donor_idx
            ON donations (donor_code, status, donated_on);
        CREATE INDEX donations_campaign_idx
            ON donations (campaign_code, status);
        """,
    )
)

MIGRATIONS.append(
    (
        12,
        """
        CREATE TABLE permits (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('animal-collection', 'water-discharge',
                                'food-service', 'fire-safety', 'building',
                                'transport', 'other')),
            authority TEXT NOT NULL,
            reference_number TEXT NOT NULL,
            issued_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'expired',
                                  'revoked')),
            exhibit_code TEXT REFERENCES exhibits (code),
            renewal_lead_days INTEGER NOT NULL DEFAULT 60
                CHECK (renewal_lead_days BETWEEN 0 AND 730),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (expires_on > issued_on),
            UNIQUE (authority, reference_number)
        );
        CREATE INDEX permits_expiry_idx ON permits (status, expires_on);

        CREATE TABLE inspections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL
                CHECK (kind IN ('internal', 'external', 'regulatory',
                                'accreditation')),
            inspector_name TEXT NOT NULL,
            organisation TEXT NOT NULL DEFAULT '',
            scheduled_on TEXT NOT NULL,
            exhibit_code TEXT REFERENCES exhibits (code),
            permit_code TEXT REFERENCES permits (code),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'in-progress', 'completed',
                                  'cancelled')),
            result TEXT
                CHECK (result IS NULL
                       OR result IN ('pass', 'conditional', 'fail')),
            score_percent REAL
                CHECK (score_percent IS NULL
                       OR score_percent BETWEEN 0 AND 100),
            completed_on TEXT,
            summary TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX inspections_schedule_idx
            ON inspections (status, scheduled_on);

        CREATE TABLE inspection_findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            inspection_id INTEGER NOT NULL REFERENCES inspections (id),
            severity TEXT NOT NULL
                CHECK (severity IN ('minor', 'major', 'critical')),
            area TEXT NOT NULL,
            description TEXT NOT NULL,
            tank_code TEXT REFERENCES tanks (code),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'corrected', 'accepted-risk')),
            raised_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            corrected_on TEXT,
            corrected_by TEXT NOT NULL DEFAULT '',
            evidence TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (due_on >= raised_on)
        );
        CREATE INDEX findings_status_idx
            ON inspection_findings (status, severity, due_on);
        CREATE INDEX findings_inspection_idx
            ON inspection_findings (inspection_id, status);

        CREATE TABLE finding_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            finding_id INTEGER NOT NULL REFERENCES inspection_findings (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('raised', 'extension', 'correction',
                                'acceptance')),
            event_on TEXT NOT NULL,
            actor TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX finding_events_idx ON finding_events (finding_id, id);
        """,
    )
)

MIGRATIONS.append(
    (
        13,
        """
        CREATE TABLE products (
            sku TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL
                CHECK (category IN ('retail', 'cafe')),
            price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            stock INTEGER NOT NULL DEFAULT 0 CHECK (stock >= 0),
            reorder_level INTEGER NOT NULL DEFAULT 0
                CHECK (reorder_level >= 0),
            expires_on TEXT,
            perishable INTEGER NOT NULL DEFAULT 0
                CHECK (perishable IN (0, 1)),
            active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX products_category_idx ON products (category, active);
        CREATE INDEX products_expiry_idx ON products (expires_on, active);

        CREATE TABLE stock_adjustments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku TEXT NOT NULL REFERENCES products (sku),
            kind TEXT NOT NULL
                CHECK (kind IN ('restock', 'shrinkage', 'waste',
                                'correction')),
            delta INTEGER NOT NULL CHECK (delta != 0),
            unit_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (unit_cost_cents >= 0),
            stock_after INTEGER NOT NULL CHECK (stock_after >= 0),
            reason TEXT NOT NULL,
            adjusted_on TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX stock_adjustments_sku_idx
            ON stock_adjustments (sku, adjusted_on);
        CREATE INDEX stock_adjustments_kind_idx
            ON stock_adjustments (kind, adjusted_on);

        CREATE TABLE retail_sales (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            receipt_number TEXT NOT NULL UNIQUE,
            sold_on TEXT NOT NULL,
            member_code TEXT REFERENCES members (code),
            discount_percent INTEGER NOT NULL DEFAULT 0
                CHECK (discount_percent BETWEEN 0 AND 50),
            discount_reason TEXT NOT NULL DEFAULT '',
            subtotal_cents INTEGER NOT NULL CHECK (subtotal_cents >= 0),
            discount_cents INTEGER NOT NULL DEFAULT 0
                CHECK (discount_cents >= 0),
            total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            margin_cents INTEGER NOT NULL,
            refund_cents INTEGER NOT NULL DEFAULT 0
                CHECK (refund_cents >= 0),
            method TEXT NOT NULL DEFAULT 'card'
                CHECK (method IN ('cash', 'card', 'online', 'transfer')),
            status TEXT NOT NULL DEFAULT 'completed'
                CHECK (status IN ('completed', 'partially-refunded',
                                  'refunded')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (discount_cents <= subtotal_cents),
            CHECK (total_cents = subtotal_cents - discount_cents),
            CHECK (refund_cents <= total_cents)
        );
        CREATE INDEX retail_sales_day_idx ON retail_sales (sold_on, status);
        CREATE INDEX retail_sales_member_idx ON retail_sales (member_code);

        CREATE TABLE retail_sale_lines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sale_id INTEGER NOT NULL REFERENCES retail_sales (id),
            sku TEXT NOT NULL REFERENCES products (sku),
            category TEXT NOT NULL CHECK (category IN ('retail', 'cafe')),
            quantity INTEGER NOT NULL CHECK (quantity >= 1),
            refunded_quantity INTEGER NOT NULL DEFAULT 0
                CHECK (refunded_quantity >= 0),
            unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents >= 0),
            unit_cost_cents INTEGER NOT NULL CHECK (unit_cost_cents >= 0),
            perishable INTEGER NOT NULL DEFAULT 0
                CHECK (perishable IN (0, 1)),
            expires_on TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (sale_id, sku),
            CHECK (refunded_quantity <= quantity)
        );
        CREATE INDEX retail_lines_sku_idx ON retail_sale_lines (sku);
        CREATE INDEX retail_lines_sale_idx ON retail_sale_lines (sale_id);

        CREATE TABLE retail_refunds (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sale_id INTEGER NOT NULL REFERENCES retail_sales (id),
            refunded_on TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
            units INTEGER NOT NULL CHECK (units >= 1),
            restocked_units INTEGER NOT NULL DEFAULT 0
                CHECK (restocked_units >= 0),
            reason TEXT NOT NULL,
            method TEXT NOT NULL DEFAULT 'card'
                CHECK (method IN ('cash', 'card', 'online', 'transfer')),
            created_at TEXT NOT NULL
        );
        CREATE INDEX retail_refunds_sale_idx ON retail_refunds (sale_id);
        """,
    )
)

MIGRATIONS.append(
    (
        14,
        """
        CREATE TABLE institutions (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('aquarium', 'zoo', 'research', 'breeder',
                                'rescue', 'supplier', 'other')),
            country TEXT NOT NULL DEFAULT '',
            contact_name TEXT NOT NULL DEFAULT '',
            contact_email TEXT NOT NULL DEFAULT '',
            accreditation_expires_on TEXT,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'blocked')),
            status_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX institutions_status_idx ON institutions (status, kind);

        CREATE TABLE acquisitions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE,
            species_code TEXT NOT NULL REFERENCES species (code),
            quantity INTEGER NOT NULL CHECK (quantity >= 1),
            source_kind TEXT NOT NULL
                CHECK (source_kind IN ('purchase', 'donation', 'loan-in',
                                       'exchange', 'rescue',
                                       'confiscation', 'bred')),
            institution_code TEXT REFERENCES institutions (code),
            unit_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (unit_cost_cents >= 0),
            transport_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (transport_cost_cents >= 0),
            status TEXT NOT NULL DEFAULT 'proposed'
                CHECK (status IN ('proposed', 'approved', 'ordered',
                                  'in-transit', 'arrived', 'completed',
                                  'rejected', 'cancelled')),
            proposed_by TEXT NOT NULL,
            proposed_on TEXT NOT NULL,
            rationale TEXT NOT NULL DEFAULT '',
            permit_reference TEXT NOT NULL DEFAULT '',
            destination_tank_code TEXT REFERENCES tanks (code),
            quarantine_tank_code TEXT REFERENCES tanks (code),
            expected_on TEXT,
            decided_by TEXT,
            decided_on TEXT,
            decision_reason TEXT NOT NULL DEFAULT '',
            shipped_on TEXT,
            arrived_on TEXT,
            specimen_code TEXT REFERENCES specimens (code),
            return_due_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX acquisitions_status_idx
            ON acquisitions (status, expected_on);
        CREATE INDEX acquisitions_species_idx
            ON acquisitions (species_code, status);
        CREATE INDEX acquisitions_destination_idx
            ON acquisitions (destination_tank_code, status);

        CREATE TABLE acquisition_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            acquisition_id INTEGER NOT NULL REFERENCES acquisitions (id),
            from_status TEXT NOT NULL DEFAULT '',
            to_status TEXT NOT NULL,
            actor TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            on_date TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX acquisition_events_idx
            ON acquisition_events (acquisition_id, id);

        CREATE TABLE deaccessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE,
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            quantity INTEGER NOT NULL CHECK (quantity >= 1),
            kind TEXT NOT NULL
                CHECK (kind IN ('loan-out', 'transfer-out', 'release',
                                'return')),
            institution_code TEXT REFERENCES institutions (code),
            status TEXT NOT NULL DEFAULT 'proposed'
                CHECK (status IN ('proposed', 'approved', 'scheduled',
                                  'departed', 'completed', 'rejected',
                                  'cancelled', 'returned')),
            proposed_by TEXT NOT NULL,
            proposed_on TEXT NOT NULL,
            reason TEXT NOT NULL,
            permit_reference TEXT NOT NULL DEFAULT '',
            transport_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (transport_cost_cents >= 0),
            decided_by TEXT,
            decided_on TEXT,
            decision_reason TEXT NOT NULL DEFAULT '',
            scheduled_on TEXT,
            departed_on TEXT,
            return_due_on TEXT,
            returned_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX deaccessions_status_idx
            ON deaccessions (status, scheduled_on);
        CREATE INDEX deaccessions_specimen_idx
            ON deaccessions (specimen_code, status);

        CREATE TABLE deaccession_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            deaccession_id INTEGER NOT NULL REFERENCES deaccessions (id),
            from_status TEXT NOT NULL DEFAULT '',
            to_status TEXT NOT NULL,
            actor TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            on_date TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX deaccession_events_idx
            ON deaccession_events (deaccession_id, id);
        """,
    )
)

MIGRATIONS.append(
    (
        15,
        """
        CREATE TABLE incidents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL
                CHECK (kind IN ('animal-escape', 'animal-injury',
                                'staff-injury', 'visitor-injury',
                                'water-leak', 'equipment-failure',
                                'power-outage', 'chemical-spill',
                                'security', 'weather', 'near-miss',
                                'other')),
            severity TEXT NOT NULL
                CHECK (severity IN ('low', 'medium', 'high', 'critical')),
            status TEXT NOT NULL DEFAULT 'reported'
                CHECK (status IN ('reported', 'contained', 'investigating',
                                  'resolved', 'closed')),
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            exhibit_code TEXT REFERENCES exhibits (code),
            tank_code TEXT REFERENCES tanks (code),
            specimen_code TEXT REFERENCES specimens (code),
            equipment_code TEXT REFERENCES equipment (code),
            reported_by TEXT NOT NULL,
            occurred_on TEXT NOT NULL,
            occurred_time TEXT NOT NULL DEFAULT '',
            containment TEXT NOT NULL DEFAULT '',
            contained_on TEXT,
            root_cause TEXT NOT NULL DEFAULT '',
            resolution TEXT NOT NULL DEFAULT '',
            resolved_on TEXT,
            closed_on TEXT,
            animals_affected INTEGER NOT NULL DEFAULT 0
                CHECK (animals_affected >= 0),
            people_affected INTEGER NOT NULL DEFAULT 0
                CHECK (people_affected >= 0),
            estimated_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (estimated_cost_cents >= 0),
            regulatory_required INTEGER NOT NULL DEFAULT 0
                CHECK (regulatory_required IN (0, 1)),
            regulatory_reported_on TEXT,
            follow_up_due_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX incidents_status_idx ON incidents (status, severity);
        CREATE INDEX incidents_occurred_idx ON incidents (occurred_on, kind);
        CREATE INDEX incidents_tank_idx ON incidents (tank_code, status);

        CREATE TABLE incident_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            incident_id INTEGER NOT NULL REFERENCES incidents (id),
            from_status TEXT NOT NULL DEFAULT '',
            to_status TEXT NOT NULL,
            actor TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            on_date TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX incident_events_idx ON incident_events (incident_id, id);

        CREATE TABLE incident_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            incident_id INTEGER NOT NULL REFERENCES incidents (id),
            title TEXT NOT NULL,
            owner_keeper_code TEXT REFERENCES keepers (code),
            owner_name TEXT NOT NULL DEFAULT '',
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'in-progress', 'done',
                                  'cancelled')),
            completed_on TEXT,
            completed_by TEXT NOT NULL DEFAULT '',
            completion_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX incident_actions_idx
            ON incident_actions (incident_id, status);
        CREATE INDEX incident_actions_due_idx
            ON incident_actions (status, due_on);

        CREATE TABLE safety_drills (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL
                CHECK (kind IN ('fire', 'evacuation', 'animal-escape',
                                'power-loss', 'first-aid', 'flood',
                                'chemical-spill')),
            exhibit_code TEXT REFERENCES exhibits (code),
            scheduled_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'completed', 'cancelled')),
            completed_on TEXT,
            participants INTEGER NOT NULL DEFAULT 0
                CHECK (participants >= 0),
            duration_minutes INTEGER CHECK (duration_minutes > 0),
            result TEXT CHECK (result IN ('pass', 'conditional', 'fail')),
            findings TEXT NOT NULL DEFAULT '',
            conducted_by TEXT NOT NULL DEFAULT '',
            next_due_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX safety_drills_kind_idx
            ON safety_drills (kind, status, scheduled_on);

        CREATE TABLE hazards (
            code TEXT PRIMARY KEY,
            exhibit_code TEXT REFERENCES exhibits (code),
            tank_code TEXT REFERENCES tanks (code),
            category TEXT NOT NULL
                CHECK (category IN ('animal', 'water', 'electrical',
                                    'chemical', 'slip-trip', 'height',
                                    'machinery', 'public', 'other')),
            description TEXT NOT NULL,
            likelihood INTEGER NOT NULL CHECK (likelihood BETWEEN 1 AND 5),
            severity INTEGER NOT NULL CHECK (severity BETWEEN 1 AND 5),
            controls TEXT NOT NULL DEFAULT '',
            residual_likelihood INTEGER
                CHECK (residual_likelihood BETWEEN 1 AND 5),
            residual_severity INTEGER
                CHECK (residual_severity BETWEEN 1 AND 5),
            owner_keeper_code TEXT REFERENCES keepers (code),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'mitigated', 'closed')),
            identified_on TEXT NOT NULL,
            review_due_on TEXT NOT NULL,
            last_reviewed_on TEXT,
            closed_on TEXT,
            close_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX hazards_status_idx ON hazards (status, review_due_on);
        """,
    )
)

MIGRATIONS.append(
    (
        16,
        """
        CREATE TABLE water_change_schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            percent REAL NOT NULL CHECK (percent > 0 AND percent <= 100),
            interval_days INTEGER NOT NULL CHECK (interval_days >= 1),
            source_salinity_ppt REAL
                CHECK (source_salinity_ppt IS NULL
                       OR source_salinity_ppt BETWEEN 0 AND 60),
            source_temp_c REAL
                CHECK (source_temp_c IS NULL
                       OR source_temp_c BETWEEN -2 AND 40),
            active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
            last_done_on TEXT,
            next_due_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX water_change_schedules_due_idx
            ON water_change_schedules (active, next_due_on);
        CREATE INDEX water_change_schedules_tank_idx
            ON water_change_schedules (tank_code, active);

        CREATE TABLE water_changes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            schedule_id INTEGER REFERENCES water_change_schedules (id),
            performed_on TEXT NOT NULL,
            performed_by TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'routine'
                CHECK (kind IN ('routine', 'emergency', 'chemistry',
                                'maintenance', 'acclimation')),
            volume_litres REAL NOT NULL CHECK (volume_litres > 0),
            percent REAL NOT NULL CHECK (percent > 0 AND percent <= 100),
            source_salinity_ppt REAL,
            source_temp_c REAL,
            salinity_before_ppt REAL,
            salinity_after_ppt REAL,
            temperature_before_c REAL,
            temperature_after_c REAL,
            nitrate_before_mg_l REAL,
            predicted_nitrate_mg_l REAL,
            salt_kg REAL NOT NULL DEFAULT 0 CHECK (salt_kg >= 0),
            reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX water_changes_tank_idx
            ON water_changes (tank_code, performed_on);
        CREATE INDEX water_changes_day_idx ON water_changes (performed_on);

        CREATE TABLE dosing_products (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            parameter TEXT NOT NULL
                CHECK (parameter IN ('alkalinity', 'calcium', 'magnesium',
                                     'ph', 'salinity', 'nitrate',
                                     'phosphate', 'iodine', 'iron')),
            potency REAL NOT NULL CHECK (potency > 0),
            unit TEXT NOT NULL DEFAULT 'ml'
                CHECK (unit IN ('ml', 'g')),
            stock_amount REAL NOT NULL DEFAULT 0 CHECK (stock_amount >= 0),
            reorder_level REAL NOT NULL DEFAULT 0
                CHECK (reorder_level >= 0),
            expires_on TEXT,
            active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX dosing_products_parameter_idx
            ON dosing_products (parameter, active);

        CREATE TABLE dosing_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            product_code TEXT NOT NULL REFERENCES dosing_products (code),
            target_value REAL NOT NULL,
            dose_amount REAL NOT NULL CHECK (dose_amount > 0),
            interval_days INTEGER NOT NULL DEFAULT 1
                CHECK (interval_days >= 1),
            active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
            last_dosed_on TEXT,
            next_due_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX dosing_plans_due_idx
            ON dosing_plans (active, next_due_on);
        CREATE INDEX dosing_plans_tank_idx ON dosing_plans (tank_code, active);

        CREATE TABLE dosing_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id INTEGER REFERENCES dosing_plans (id),
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            product_code TEXT NOT NULL REFERENCES dosing_products (code),
            parameter TEXT NOT NULL,
            dosed_on TEXT NOT NULL,
            dosed_by TEXT NOT NULL,
            amount REAL NOT NULL CHECK (amount > 0),
            value_before REAL,
            expected_change REAL NOT NULL DEFAULT 0,
            predicted_value REAL,
            measured_after REAL,
            stock_after REAL NOT NULL CHECK (stock_after >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX dosing_events_tank_idx
            ON dosing_events (tank_code, dosed_on);
        CREATE INDEX dosing_events_product_idx
            ON dosing_events (product_code, dosed_on);

        CREATE TABLE salt_stock (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            kg REAL NOT NULL DEFAULT 0 CHECK (kg >= 0),
            reorder_kg REAL NOT NULL DEFAULT 0 CHECK (reorder_kg >= 0),
            updated_at TEXT NOT NULL
        );
        """,
    )
)

MIGRATIONS.append(
    (
        17,
        """
        CREATE TABLE light_fixtures (
            code TEXT PRIMARY KEY,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('led', 'metal-halide', 't5', 'fluorescent',
                                'plasma', 'natural')),
            wattage REAL NOT NULL CHECK (wattage > 0),
            par_at_surface REAL NOT NULL CHECK (par_at_surface >= 0),
            kelvin INTEGER NOT NULL DEFAULT 10000
                CHECK (kelvin BETWEEN 1000 AND 30000),
            installed_on TEXT NOT NULL,
            lamp_life_hours REAL NOT NULL CHECK (lamp_life_hours > 0),
            hours_used REAL NOT NULL DEFAULT 0 CHECK (hours_used >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'failed', 'maintenance',
                                  'retired')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX light_fixtures_tank_idx
            ON light_fixtures (tank_code, status);

        CREATE TABLE light_schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            name TEXT NOT NULL,
            lights_on_minutes INTEGER NOT NULL
                CHECK (lights_on_minutes BETWEEN 0 AND 1439),
            lights_off_minutes INTEGER NOT NULL
                CHECK (lights_off_minutes BETWEEN 0 AND 1439),
            ramp_minutes INTEGER NOT NULL DEFAULT 30
                CHECK (ramp_minutes >= 0),
            peak_percent REAL NOT NULL DEFAULT 100
                CHECK (peak_percent > 0 AND peak_percent <= 100),
            moonlight_percent REAL NOT NULL DEFAULT 0
                CHECK (moonlight_percent >= 0 AND moonlight_percent <= 100),
            seasonal INTEGER NOT NULL DEFAULT 0 CHECK (seasonal IN (0, 1)),
            active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
            effective_from TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX light_schedules_tank_idx
            ON light_schedules (tank_code, active);

        CREATE TABLE light_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            fixture_code TEXT REFERENCES light_fixtures (code),
            measured_on TEXT NOT NULL,
            par REAL NOT NULL CHECK (par >= 0),
            depth_cm REAL NOT NULL DEFAULT 0 CHECK (depth_cm >= 0),
            position TEXT NOT NULL DEFAULT '',
            measured_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX light_readings_tank_idx
            ON light_readings (tank_code, measured_on);

        CREATE TABLE species_light_needs (
            species_code TEXT PRIMARY KEY REFERENCES species (code),
            par_min REAL NOT NULL CHECK (par_min >= 0),
            par_max REAL NOT NULL CHECK (par_max >= par_min),
            photoperiod_min_hours REAL NOT NULL
                CHECK (photoperiod_min_hours >= 0),
            photoperiod_max_hours REAL NOT NULL
                CHECK (photoperiod_max_hours >= photoperiod_min_hours),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE lamp_replacements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fixture_code TEXT NOT NULL REFERENCES light_fixtures (code),
            replaced_on TEXT NOT NULL,
            replaced_by TEXT NOT NULL,
            hours_at_replacement REAL NOT NULL
                CHECK (hours_at_replacement >= 0),
            reason TEXT NOT NULL DEFAULT 'scheduled',
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX lamp_replacements_fixture_idx
            ON lamp_replacements (fixture_code, replaced_on);
        """,
    )
)

MIGRATIONS.append(
    (
        18,
        """
        CREATE TABLE behavior_observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            observed_on TEXT NOT NULL,
            observed_by TEXT NOT NULL,
            behavior TEXT NOT NULL
                CHECK (behavior IN ('feeding', 'swimming', 'resting',
                                    'hiding', 'social', 'aggression',
                                    'stereotypy', 'exploration',
                                    'reproduction', 'other')),
            duration_minutes REAL NOT NULL DEFAULT 0
                CHECK (duration_minutes >= 0),
            intensity INTEGER NOT NULL DEFAULT 3
                CHECK (intensity BETWEEN 1 AND 5),
            context TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX behavior_obs_specimen_idx
            ON behavior_observations (specimen_code, observed_on);
        CREATE INDEX behavior_obs_behavior_idx
            ON behavior_observations (behavior, observed_on);

        CREATE TABLE enrichment_items (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('food-puzzle', 'structure', 'toy', 'scent',
                                'sound', 'visual', 'social',
                                'habitat-change')),
            tank_code TEXT REFERENCES tanks (code),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'damaged', 'retired')),
            introduced_on TEXT NOT NULL,
            rotation_days INTEGER NOT NULL DEFAULT 14
                CHECK (rotation_days >= 1),
            last_rotated_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX enrichment_items_tank_idx
            ON enrichment_items (tank_code, status);

        CREATE TABLE enrichment_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_code TEXT NOT NULL REFERENCES enrichment_items (code),
            specimen_code TEXT REFERENCES specimens (code),
            tank_code TEXT REFERENCES tanks (code),
            session_on TEXT NOT NULL,
            duration_minutes REAL NOT NULL DEFAULT 0
                CHECK (duration_minutes >= 0),
            engagement INTEGER NOT NULL CHECK (engagement BETWEEN 0 AND 5),
            outcome TEXT NOT NULL DEFAULT 'engaged'
                CHECK (outcome IN ('engaged', 'ignored', 'avoided',
                                   'aggressive')),
            recorded_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX enrichment_sessions_item_idx
            ON enrichment_sessions (item_code, session_on);
        CREATE INDEX enrichment_sessions_specimen_idx
            ON enrichment_sessions (specimen_code, session_on);

        CREATE TABLE welfare_assessments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            assessed_on TEXT NOT NULL,
            assessed_by TEXT NOT NULL,
            nutrition INTEGER NOT NULL CHECK (nutrition BETWEEN 1 AND 5),
            environment INTEGER NOT NULL CHECK (environment BETWEEN 1 AND 5),
            health INTEGER NOT NULL CHECK (health BETWEEN 1 AND 5),
            behavior INTEGER NOT NULL CHECK (behavior BETWEEN 1 AND 5),
            mental_state INTEGER NOT NULL CHECK (mental_state BETWEEN 1 AND 5),
            overall REAL NOT NULL,
            grade TEXT NOT NULL CHECK (grade IN ('A', 'B', 'C', 'D', 'E')),
            next_due_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX welfare_assessments_specimen_idx
            ON welfare_assessments (specimen_code, assessed_on);

        CREATE TABLE welfare_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assessment_id INTEGER REFERENCES welfare_assessments (id),
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            title TEXT NOT NULL,
            owner TEXT NOT NULL DEFAULT '',
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'done', 'cancelled')),
            completed_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX welfare_actions_status_idx
            ON welfare_actions (status, due_on);
        """,
    )
)

MIGRATIONS.append(
    (
        19,
        """
        CREATE TABLE utility_meters (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('electricity', 'water', 'gas')),
            unit TEXT NOT NULL,
            exhibit_code TEXT REFERENCES exhibits (code),
            tariff_cents_per_unit REAL NOT NULL DEFAULT 0
                CHECK (tariff_cents_per_unit >= 0),
            emission_kg_per_unit REAL NOT NULL DEFAULT 0
                CHECK (emission_kg_per_unit >= 0),
            dial_digits INTEGER NOT NULL DEFAULT 0
                CHECK (dial_digits BETWEEN 0 AND 12),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'faulty', 'retired')),
            installed_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX utility_meters_kind_idx
            ON utility_meters (kind, status);

        CREATE TABLE utility_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            meter_code TEXT NOT NULL REFERENCES utility_meters (code),
            read_on TEXT NOT NULL,
            value REAL NOT NULL CHECK (value >= 0),
            estimated INTEGER NOT NULL DEFAULT 0 CHECK (estimated IN (0, 1)),
            baseline INTEGER NOT NULL DEFAULT 0 CHECK (baseline IN (0, 1)),
            consumption REAL,
            days INTEGER,
            cost_cents INTEGER,
            co2_kg REAL,
            read_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (meter_code, read_on)
        );
        CREATE INDEX utility_readings_meter_idx
            ON utility_readings (meter_code, read_on);

        CREATE TABLE utility_budgets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL
                CHECK (kind IN ('electricity', 'water', 'gas')),
            year_month TEXT NOT NULL,
            budget_cents INTEGER NOT NULL CHECK (budget_cents >= 0),
            budget_units REAL CHECK (budget_units IS NULL OR budget_units >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (kind, year_month)
        );

        CREATE TABLE utility_tariff_changes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            meter_code TEXT NOT NULL REFERENCES utility_meters (code),
            changed_on TEXT NOT NULL,
            old_tariff_cents REAL NOT NULL,
            new_tariff_cents REAL NOT NULL,
            changed_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX utility_tariff_changes_meter_idx
            ON utility_tariff_changes (meter_code, changed_on);
        """,
    )
)

MIGRATIONS.append(
    (
        20,
        """
        CREATE TABLE air_zones (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('gallery', 'quarantine', 'life-support',
                                'office', 'retail')),
            exhibit_code TEXT REFERENCES exhibits (code),
            volume_m3 REAL NOT NULL CHECK (volume_m3 >= 1),
            temp_min_c REAL NOT NULL,
            temp_max_c REAL NOT NULL,
            rh_min_pct REAL NOT NULL CHECK (rh_min_pct BETWEEN 1 AND 100),
            rh_max_pct REAL NOT NULL CHECK (rh_max_pct BETWEEN 1 AND 100),
            co2_max_ppm REAL NOT NULL CHECK (co2_max_ppm >= 350),
            ammonia_max_ppm REAL NOT NULL CHECK (ammonia_max_ppm > 0),
            ach_target REAL NOT NULL CHECK (ach_target > 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'maintenance', 'closed')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (temp_min_c < temp_max_c),
            CHECK (rh_min_pct < rh_max_pct)
        );
        CREATE INDEX air_zones_exhibit_idx ON air_zones (exhibit_code, status);

        CREATE TABLE air_units (
            code TEXT PRIMARY KEY,
            zone_code TEXT NOT NULL REFERENCES air_zones (code),
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('ahu', 'dehumidifier', 'heater', 'chiller',
                                'fan', 'exhaust')),
            airflow_m3h REAL NOT NULL DEFAULT 0 CHECK (airflow_m3h >= 0),
            capacity_kw REAL NOT NULL DEFAULT 0 CHECK (capacity_kw >= 0),
            filter_grade TEXT NOT NULL DEFAULT 'G4',
            filter_interval_days INTEGER NOT NULL DEFAULT 90
                CHECK (filter_interval_days >= 7),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'failed', 'maintenance',
                                  'retired')),
            installed_on TEXT NOT NULL,
            filter_installed_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX air_units_zone_idx ON air_units (zone_code, status);

        CREATE TABLE air_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            zone_code TEXT NOT NULL REFERENCES air_zones (code),
            read_on TEXT NOT NULL,
            temperature_c REAL,
            rh_pct REAL CHECK (rh_pct IS NULL OR rh_pct BETWEEN 1 AND 100),
            co2_ppm REAL CHECK (co2_ppm IS NULL OR co2_ppm >= 0),
            ammonia_ppm REAL CHECK (ammonia_ppm IS NULL OR ammonia_ppm >= 0),
            dew_point_c REAL,
            absolute_humidity_g_m3 REAL,
            recorded_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (zone_code, read_on)
        );
        CREATE INDEX air_readings_zone_idx ON air_readings (zone_code, read_on);

        CREATE TABLE air_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reading_id INTEGER NOT NULL REFERENCES air_readings (id),
            zone_code TEXT NOT NULL REFERENCES air_zones (code),
            parameter TEXT NOT NULL,
            value REAL NOT NULL,
            limit_value REAL NOT NULL,
            severity TEXT NOT NULL CHECK (severity IN ('warning', 'critical')),
            message TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'acknowledged', 'resolved')),
            acknowledged_by TEXT,
            acknowledged_at TEXT,
            resolved_by TEXT,
            resolved_at TEXT,
            resolution TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX air_alerts_zone_idx ON air_alerts (zone_code, status);

        CREATE TABLE air_filter_changes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_code TEXT NOT NULL REFERENCES air_units (code),
            changed_on TEXT NOT NULL,
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            changed_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX air_filter_changes_unit_idx
            ON air_filter_changes (unit_code, changed_on);
        """,
    )
)

MIGRATIONS.append(
    (
        21,
        """
        CREATE TABLE discharge_points (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('sewer', 'storm', 'sea', 'reuse')),
            permit_ref TEXT NOT NULL DEFAULT '',
            max_daily_litres REAL NOT NULL DEFAULT 0
                CHECK (max_daily_litres >= 0),
            ph_min REAL NOT NULL DEFAULT 6 CHECK (ph_min BETWEEN 0 AND 14),
            ph_max REAL NOT NULL DEFAULT 9 CHECK (ph_max BETWEEN 0 AND 14),
            bod_max_mg_l REAL CHECK (bod_max_mg_l IS NULL OR bod_max_mg_l >= 0),
            tss_max_mg_l REAL CHECK (tss_max_mg_l IS NULL OR tss_max_mg_l >= 0),
            ammonia_max_mg_l REAL
                CHECK (ammonia_max_mg_l IS NULL OR ammonia_max_mg_l >= 0),
            chlorine_max_mg_l REAL
                CHECK (chlorine_max_mg_l IS NULL OR chlorine_max_mg_l >= 0),
            temp_max_c REAL CHECK (temp_max_c IS NULL OR temp_max_c >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'closed')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (ph_min < ph_max)
        );

        CREATE TABLE effluent_tests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            point_code TEXT NOT NULL REFERENCES discharge_points (code),
            tested_on TEXT NOT NULL,
            ph REAL CHECK (ph IS NULL OR ph BETWEEN 0 AND 14),
            bod_mg_l REAL CHECK (bod_mg_l IS NULL OR bod_mg_l >= 0),
            tss_mg_l REAL CHECK (tss_mg_l IS NULL OR tss_mg_l >= 0),
            ammonia_mg_l REAL CHECK (ammonia_mg_l IS NULL OR ammonia_mg_l >= 0),
            chlorine_mg_l REAL
                CHECK (chlorine_mg_l IS NULL OR chlorine_mg_l >= 0),
            temperature_c REAL CHECK (temperature_c IS NULL OR temperature_c >= 0),
            passed INTEGER NOT NULL DEFAULT 1 CHECK (passed IN (0, 1)),
            tested_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX effluent_tests_point_idx
            ON effluent_tests (point_code, tested_on);

        CREATE TABLE effluent_exceedances (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            test_id INTEGER NOT NULL REFERENCES effluent_tests (id),
            point_code TEXT NOT NULL REFERENCES discharge_points (code),
            parameter TEXT NOT NULL,
            value REAL NOT NULL,
            limit_value REAL NOT NULL,
            severity TEXT NOT NULL CHECK (severity IN ('warning', 'critical')),
            message TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'acknowledged', 'resolved')),
            acknowledged_by TEXT,
            acknowledged_at TEXT,
            resolved_by TEXT,
            resolved_at TEXT,
            resolution TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX effluent_exceedances_point_idx
            ON effluent_exceedances (point_code, status);

        CREATE TABLE discharge_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            point_code TEXT NOT NULL REFERENCES discharge_points (code),
            discharged_on TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('water-change', 'backwash', 'cleaning',
                                'storm-overflow', 'other')),
            volume_litres REAL NOT NULL CHECK (volume_litres > 0),
            tank_code TEXT REFERENCES tanks (code),
            recorded_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX discharge_events_point_idx
            ON discharge_events (point_code, discharged_on);

        CREATE TABLE waste_batches (
            code TEXT PRIMARY KEY,
            kind TEXT NOT NULL
                CHECK (kind IN ('general', 'recycling', 'organic',
                                'hazardous', 'medical', 'electronic')),
            weight_kg REAL NOT NULL CHECK (weight_kg > 0),
            exhibit_code TEXT REFERENCES exhibits (code),
            generated_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'stored'
                CHECK (status IN ('stored', 'awaiting-collection',
                                  'collected', 'disposed')),
            contractor TEXT NOT NULL DEFAULT '',
            manifest_ref TEXT NOT NULL DEFAULT '',
            cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
            collected_on TEXT,
            disposed_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX waste_batches_status_idx
            ON waste_batches (status, generated_on);
        """,
    )
)

MIGRATIONS.append(
    (
        22,
        """
        CREATE TABLE research_projects (
            code TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('conservation', 'husbandry', 'veterinary',
                                'ecology', 'education')),
            lead TEXT NOT NULL DEFAULT '',
            institution_code TEXT REFERENCES institutions (code),
            involves_animals INTEGER NOT NULL DEFAULT 1
                CHECK (involves_animals IN (0, 1)),
            budget_cents INTEGER NOT NULL DEFAULT 0 CHECK (budget_cents >= 0),
            status TEXT NOT NULL DEFAULT 'proposed'
                CHECK (status IN ('proposed', 'ethics-review', 'approved',
                                  'active', 'suspended', 'completed',
                                  'cancelled')),
            starts_on TEXT,
            ends_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX research_projects_status_idx
            ON research_projects (status, kind);

        CREATE TABLE research_approvals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_code TEXT NOT NULL REFERENCES research_projects (code),
            body TEXT NOT NULL,
            reference TEXT NOT NULL,
            scope TEXT NOT NULL
                CHECK (scope IN ('observation', 'non-invasive', 'invasive')),
            covers_threatened INTEGER NOT NULL DEFAULT 0
                CHECK (covers_threatened IN (0, 1)),
            approved_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (expires_on > approved_on)
        );
        CREATE INDEX research_approvals_project_idx
            ON research_approvals (project_code, expires_on);

        CREATE TABLE research_samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_code TEXT NOT NULL REFERENCES research_projects (code),
            specimen_code TEXT REFERENCES specimens (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('observation', 'photo-id', 'water', 'faecal',
                                'mucus-swab', 'fin-clip', 'blood', 'tissue',
                                'tagging')),
            quantity REAL NOT NULL DEFAULT 1 CHECK (quantity > 0),
            unit TEXT NOT NULL DEFAULT 'sample',
            supervisor TEXT NOT NULL DEFAULT '',
            sampled_on TEXT NOT NULL,
            sampled_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX research_samples_project_idx
            ON research_samples (project_code, sampled_on);
        CREATE INDEX research_samples_specimen_idx
            ON research_samples (specimen_code, sampled_on);

        CREATE TABLE research_milestones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_code TEXT NOT NULL REFERENCES research_projects (code),
            title TEXT NOT NULL,
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'done', 'dropped')),
            completed_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX research_milestones_project_idx
            ON research_milestones (project_code, status, due_on);

        CREATE TABLE research_expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_code TEXT NOT NULL REFERENCES research_projects (code),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            category TEXT NOT NULL,
            spent_on TEXT NOT NULL,
            recorded_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX research_expenses_project_idx
            ON research_expenses (project_code, spent_on);

        CREATE TABLE research_outputs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_code TEXT NOT NULL REFERENCES research_projects (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('publication', 'report', 'dataset',
                                'presentation', 'thesis')),
            title TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            published_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX research_outputs_project_idx
            ON research_outputs (project_code, published_on);
        """,
    )
)

MIGRATIONS.append(
    (
        23,
        """
        CREATE TABLE pedigree_links (
            specimen_code TEXT PRIMARY KEY REFERENCES specimens (code),
            sire_code TEXT REFERENCES specimens (code),
            dam_code TEXT REFERENCES specimens (code),
            certainty TEXT NOT NULL DEFAULT 'confirmed'
                CHECK (certainty IN ('confirmed', 'probable')),
            recorded_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (sire_code IS NULL OR sire_code <> specimen_code),
            CHECK (dam_code IS NULL OR dam_code <> specimen_code),
            CHECK (sire_code IS NULL OR dam_code IS NULL
                   OR sire_code <> dam_code)
        );
        CREATE INDEX pedigree_sire_idx ON pedigree_links (sire_code);
        CREATE INDEX pedigree_dam_idx ON pedigree_links (dam_code);

        CREATE TABLE population_plans (
            species_code TEXT PRIMARY KEY REFERENCES species (code),
            target_males INTEGER NOT NULL DEFAULT 0
                CHECK (target_males >= 0),
            target_females INTEGER NOT NULL DEFAULT 0
                CHECK (target_females >= 0),
            max_inbreeding REAL NOT NULL DEFAULT 0.125
                CHECK (max_inbreeding >= 0 AND max_inbreeding <= 0.5),
            min_gene_diversity REAL NOT NULL DEFAULT 0.9
                CHECK (min_gene_diversity >= 0 AND min_gene_diversity <= 1),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE breeding_pairings (
            code TEXT PRIMARY KEY,
            species_code TEXT NOT NULL REFERENCES species (code),
            male_code TEXT NOT NULL REFERENCES specimens (code),
            female_code TEXT NOT NULL REFERENCES specimens (code),
            status TEXT NOT NULL DEFAULT 'proposed'
                CHECK (status IN ('proposed', 'approved', 'active',
                                  'ended', 'rejected')),
            expected_inbreeding REAL NOT NULL DEFAULT 0
                CHECK (expected_inbreeding >= 0),
            override_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (male_code <> female_code)
        );
        CREATE INDEX breeding_pairings_species_idx
            ON breeding_pairings (species_code, status);
        CREATE INDEX breeding_pairings_male_idx
            ON breeding_pairings (male_code, status);
        CREATE INDEX breeding_pairings_female_idx
            ON breeding_pairings (female_code, status);
        """,
    )
)

MIGRATIONS.append(
    (
        24,
        """
        CREATE TABLE culture_vessels (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('carboy', 'cone', 'tank', 'bag', 'raceway')),
            volume_litres REAL NOT NULL CHECK (volume_litres > 0),
            location TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'maintenance',
                                  'decommissioned')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE culture_batches (
            code TEXT PRIMARY KEY,
            vessel_code TEXT NOT NULL REFERENCES culture_vessels (code),
            organism TEXT NOT NULL
                CHECK (organism IN ('phytoplankton', 'rotifer', 'artemia',
                                    'copepod', 'infusoria', 'macroalgae')),
            strain TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'growing'
                CHECK (status IN ('growing', 'ready', 'harvesting',
                                  'crashed', 'ended')),
            started_on TEXT NOT NULL,
            inoculum_density REAL NOT NULL DEFAULT 0
                CHECK (inoculum_density >= 0),
            target_density REAL NOT NULL CHECK (target_density > 0),
            volume_litres REAL NOT NULL CHECK (volume_litres > 0),
            feed_code TEXT REFERENCES feed_items (code),
            ended_on TEXT,
            end_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX culture_batches_vessel_idx
            ON culture_batches (vessel_code, status);
        CREATE INDEX culture_batches_status_idx
            ON culture_batches (status, organism);

        CREATE TABLE culture_counts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_code TEXT NOT NULL REFERENCES culture_batches (code),
            counted_on TEXT NOT NULL,
            density_per_ml REAL NOT NULL CHECK (density_per_ml >= 0),
            method TEXT NOT NULL DEFAULT 'haemocytometer'
                CHECK (method IN ('haemocytometer', 'sedgwick-rafter',
                                  'turbidity', 'estimate')),
            counted_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX culture_counts_batch_idx
            ON culture_counts (batch_code, counted_on);

        CREATE TABLE culture_inputs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_code TEXT NOT NULL REFERENCES culture_batches (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('fertiliser', 'feed', 'water-change',
                                'top-up', 'inoculum')),
            amount REAL NOT NULL CHECK (amount > 0),
            unit TEXT NOT NULL DEFAULT 'ml',
            recorded_on TEXT NOT NULL,
            recorded_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX culture_inputs_batch_idx
            ON culture_inputs (batch_code, recorded_on);

        CREATE TABLE culture_harvests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_code TEXT NOT NULL REFERENCES culture_batches (code),
            harvested_on TEXT NOT NULL,
            volume_litres REAL NOT NULL CHECK (volume_litres > 0),
            density_per_ml REAL NOT NULL DEFAULT 0
                CHECK (density_per_ml >= 0),
            estimated_count INTEGER NOT NULL DEFAULT 0
                CHECK (estimated_count >= 0),
            tank_code TEXT REFERENCES tanks (code),
            credit_grams REAL NOT NULL DEFAULT 0
                CHECK (credit_grams >= 0),
            harvested_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX culture_harvests_batch_idx
            ON culture_harvests (batch_code, harvested_on);
        """,
    )
)

MIGRATIONS.append(
    (
        25,
        """
        CREATE TABLE biosecurity_threats (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('parasite', 'bacteria', 'virus', 'fungus',
                                'pest', 'algae')),
            host_scope TEXT NOT NULL DEFAULT 'all'
                CHECK (host_scope IN ('fish', 'coral', 'invertebrate',
                                      'all')),
            severity TEXT NOT NULL DEFAULT 'moderate'
                CHECK (severity IN ('low', 'moderate', 'high', 'critical')),
            fallow_days INTEGER NOT NULL DEFAULT 30
                CHECK (fallow_days >= 0),
            treatment_notes TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE outbreaks (
            code TEXT PRIMARY KEY,
            threat_code TEXT NOT NULL
                REFERENCES biosecurity_threats (code),
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            status TEXT NOT NULL DEFAULT 'suspected'
                CHECK (status IN ('suspected', 'confirmed', 'contained',
                                  'eradicated', 'dismissed')),
            severity TEXT NOT NULL DEFAULT 'moderate'
                CHECK (severity IN ('low', 'moderate', 'high', 'critical')),
            detected_on TEXT NOT NULL,
            closed_on TEXT,
            source TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX outbreaks_tank_idx ON outbreaks (tank_code, status);
        CREATE INDEX outbreaks_threat_idx
            ON outbreaks (threat_code, status);

        CREATE TABLE outbreak_observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            outbreak_code TEXT NOT NULL REFERENCES outbreaks (code),
            observed_on TEXT NOT NULL,
            result TEXT NOT NULL CHECK (result IN ('positive', 'negative')),
            affected_count INTEGER NOT NULL DEFAULT 0
                CHECK (affected_count >= 0),
            specimen_code TEXT REFERENCES specimens (code),
            observer TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX outbreak_observations_idx
            ON outbreak_observations (outbreak_code, observed_on);

        CREATE TABLE outbreak_treatments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            outbreak_code TEXT NOT NULL REFERENCES outbreaks (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('dip', 'medication', 'uv',
                                'manual-removal', 'water-change',
                                'fallow', 'other')),
            product TEXT NOT NULL DEFAULT '',
            dose TEXT NOT NULL DEFAULT '',
            applied_on TEXT NOT NULL,
            applied_by TEXT NOT NULL,
            withdrawal_days INTEGER NOT NULL DEFAULT 0
                CHECK (withdrawal_days >= 0),
            withdrawal_until TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX outbreak_treatments_idx
            ON outbreak_treatments (outbreak_code, applied_on);

        CREATE TABLE fallow_periods (
            code TEXT PRIMARY KEY,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            threat_code TEXT NOT NULL
                REFERENCES biosecurity_threats (code),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'completed', 'abandoned')),
            started_on TEXT NOT NULL,
            required_days INTEGER NOT NULL CHECK (required_days >= 1),
            eligible_on TEXT NOT NULL,
            completed_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX fallow_periods_tank_idx
            ON fallow_periods (tank_code, status);
        """,
    )
)

MIGRATIONS.append(
    (
        26,
        """
        CREATE TABLE transport_containers (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('bag', 'box', 'tank', 'crate')),
            volume_litres REAL NOT NULL CHECK (volume_litres > 0),
            max_animals INTEGER NOT NULL DEFAULT 1
                CHECK (max_animals >= 1),
            oxygen_system TEXT NOT NULL DEFAULT 'air'
                CHECK (oxygen_system IN ('none', 'air', 'oxygen')),
            insulated INTEGER NOT NULL DEFAULT 0
                CHECK (insulated IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'available'
                CHECK (status IN ('available', 'in-use', 'maintenance',
                                  'retired')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX transport_containers_status_idx
            ON transport_containers (status, kind);

        CREATE TABLE transport_shipments (
            code TEXT PRIMARY KEY,
            direction TEXT NOT NULL
                CHECK (direction IN ('outbound', 'return')),
            purpose TEXT NOT NULL
                CHECK (purpose IN ('loan', 'transfer', 'exchange',
                                   'research', 'rescue', 'return')),
            institution_code TEXT NOT NULL REFERENCES institutions (code),
            permit_code TEXT REFERENCES permits (code),
            deaccession_code TEXT REFERENCES deaccessions (code),
            destination_tank_code TEXT REFERENCES tanks (code),
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'packed', 'in-transit',
                                  'arrived', 'acclimating', 'completed',
                                  'cancelled')),
            carrier TEXT NOT NULL DEFAULT '',
            departs_on TEXT NOT NULL,
            expected_arrival_on TEXT NOT NULL,
            departed_on TEXT,
            arrived_on TEXT,
            completed_on TEXT,
            transport_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (transport_cost_cents >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (expected_arrival_on >= departs_on)
        );
        CREATE INDEX transport_shipments_status_idx
            ON transport_shipments (status, expected_arrival_on);
        CREATE INDEX transport_shipments_institution_idx
            ON transport_shipments (institution_code, status);

        CREATE TABLE shipment_animals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shipment_code TEXT NOT NULL
                REFERENCES transport_shipments (code),
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            quantity INTEGER NOT NULL CHECK (quantity >= 1),
            container_code TEXT REFERENCES transport_containers (code),
            packed_on TEXT,
            pack_temperature_c REAL,
            pack_ph REAL,
            pack_salinity_ppt REAL,
            pack_ammonia_mg_l REAL,
            pack_oxygen_mg_l REAL,
            arrival_condition TEXT
                CHECK (arrival_condition IN ('excellent', 'good',
                                             'stressed', 'injured',
                                             'deceased')),
            arrival_notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (shipment_code, specimen_code)
        );
        CREATE INDEX shipment_animals_specimen_idx
            ON shipment_animals (specimen_code);
        CREATE INDEX shipment_animals_container_idx
            ON shipment_animals (container_code);

        CREATE TABLE transport_checkpoints (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shipment_code TEXT NOT NULL
                REFERENCES transport_shipments (code),
            recorded_on TEXT NOT NULL,
            location TEXT NOT NULL,
            temperature_c REAL NOT NULL,
            oxygen_ok INTEGER NOT NULL DEFAULT 1
                CHECK (oxygen_ok IN (0, 1)),
            excursion INTEGER NOT NULL DEFAULT 0
                CHECK (excursion IN (0, 1)),
            recorded_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX transport_checkpoints_idx
            ON transport_checkpoints (shipment_code, recorded_on);

        CREATE TABLE acclimation_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shipment_code TEXT NOT NULL
                REFERENCES transport_shipments (code),
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            recorded_on TEXT NOT NULL,
            bag_temperature_c REAL NOT NULL,
            tank_temperature_c REAL NOT NULL,
            bag_salinity_ppt REAL NOT NULL,
            tank_salinity_ppt REAL NOT NULL,
            minutes INTEGER NOT NULL DEFAULT 0 CHECK (minutes >= 0),
            within_tolerance INTEGER NOT NULL DEFAULT 0
                CHECK (within_tolerance IN (0, 1)),
            recorded_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX acclimation_steps_idx
            ON acclimation_steps (shipment_code, specimen_code, recorded_on);
        """,
    )
)

MIGRATIONS.append(
    (
        27,
        """
        CREATE TABLE entry_slots (
            code TEXT PRIMARY KEY,
            exhibit_code TEXT REFERENCES exhibits (code),
            slot_date TEXT NOT NULL,
            start_minutes INTEGER NOT NULL
                CHECK (start_minutes BETWEEN 0 AND 1439),
            end_minutes INTEGER NOT NULL
                CHECK (end_minutes BETWEEN 1 AND 1440),
            capacity INTEGER NOT NULL CHECK (capacity >= 1),
            member_reserve_percent INTEGER NOT NULL DEFAULT 0
                CHECK (member_reserve_percent BETWEEN 0 AND 90),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed', 'cancelled')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (end_minutes > start_minutes)
        );
        CREATE INDEX entry_slots_day_idx
            ON entry_slots (slot_date, start_minutes, status);
        CREATE INDEX entry_slots_exhibit_idx
            ON entry_slots (exhibit_code, slot_date);

        CREATE TABLE slot_reservations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE,
            slot_code TEXT NOT NULL REFERENCES entry_slots (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('ticket', 'member', 'group', 'comp',
                                'walkup')),
            party_size INTEGER NOT NULL CHECK (party_size >= 1),
            sale_id INTEGER REFERENCES ticket_sales (id),
            member_code TEXT REFERENCES members (code),
            group_code TEXT REFERENCES group_bookings (code),
            contact_name TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'reserved'
                CHECK (status IN ('reserved', 'waitlisted', 'checked-in',
                                  'no-show', 'cancelled')),
            reserved_on TEXT NOT NULL,
            checked_in_party INTEGER
                CHECK (checked_in_party IS NULL OR checked_in_party >= 1),
            admission_id INTEGER REFERENCES admissions (id),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX slot_reservations_slot_idx
            ON slot_reservations (slot_code, status);
        CREATE INDEX slot_reservations_sale_idx
            ON slot_reservations (sale_id, status);
        CREATE INDEX slot_reservations_member_idx
            ON slot_reservations (member_code, status);
        CREATE INDEX slot_reservations_group_idx
            ON slot_reservations (group_code, status);
        """,
    )
)

MIGRATIONS.append(
    (
        28,
        """
        CREATE TABLE emergency_playbooks (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            trigger_kind TEXT NOT NULL
                CHECK (trigger_kind IN ('power-loss', 'pump-failure',
                                        'filter-failure',
                                        'chiller-failure',
                                        'heater-failure', 'leak',
                                        'oxygen-drop',
                                        'temperature-excursion',
                                        'chemical-spill', 'other')),
            severity TEXT NOT NULL DEFAULT 'high'
                CHECK (severity IN ('low', 'medium', 'high',
                                    'critical')),
            response_target_minutes INTEGER NOT NULL DEFAULT 60
                CHECK (response_target_minutes >= 1),
            review_interval_days INTEGER NOT NULL DEFAULT 180
                CHECK (review_interval_days >= 1),
            tank_code TEXT REFERENCES tanks (code),
            exhibit_code TEXT REFERENCES exhibits (code),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            last_reviewed_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (tank_code IS NULL OR exhibit_code IS NULL)
        );
        CREATE INDEX emergency_playbooks_trigger_idx
            ON emergency_playbooks (trigger_kind, status);

        CREATE TABLE playbook_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            playbook_code TEXT NOT NULL
                REFERENCES emergency_playbooks (code),
            seq INTEGER NOT NULL CHECK (seq >= 1),
            title TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'keeper'
                CHECK (role IN ('keeper', 'life-support', 'vet',
                                'duty-manager', 'electrician', 'plumber',
                                'security')),
            due_minutes INTEGER NOT NULL DEFAULT 30
                CHECK (due_minutes >= 0),
            critical INTEGER NOT NULL DEFAULT 0
                CHECK (critical IN (0, 1)),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (playbook_code, seq)
        );
        CREATE INDEX playbook_steps_idx
            ON playbook_steps (playbook_code, seq);

        CREATE TABLE emergency_events (
            code TEXT PRIMARY KEY,
            playbook_code TEXT REFERENCES emergency_playbooks (code),
            trigger_kind TEXT NOT NULL
                CHECK (trigger_kind IN ('power-loss', 'pump-failure',
                                        'filter-failure',
                                        'chiller-failure',
                                        'heater-failure', 'leak',
                                        'oxygen-drop',
                                        'temperature-excursion',
                                        'chemical-spill', 'other')),
            severity TEXT NOT NULL DEFAULT 'high'
                CHECK (severity IN ('low', 'medium', 'high',
                                    'critical')),
            status TEXT NOT NULL DEFAULT 'declared'
                CHECK (status IN ('declared', 'responding',
                                  'stabilised', 'recovered', 'closed')),
            escalation_level INTEGER NOT NULL DEFAULT 0
                CHECK (escalation_level BETWEEN 0 AND 3),
            tank_code TEXT REFERENCES tanks (code),
            equipment_code TEXT REFERENCES equipment (code),
            incident_id INTEGER REFERENCES incidents (id),
            declared_on TEXT NOT NULL,
            declared_time TEXT NOT NULL DEFAULT '',
            stabilised_on TEXT,
            stabilised_time TEXT NOT NULL DEFAULT '',
            recovered_on TEXT,
            recovered_time TEXT NOT NULL DEFAULT '',
            closed_on TEXT,
            animals_at_risk INTEGER NOT NULL DEFAULT 0
                CHECK (animals_at_risk >= 0),
            summary TEXT NOT NULL DEFAULT '',
            review_summary TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX emergency_events_status_idx
            ON emergency_events (status, declared_on);
        CREATE INDEX emergency_events_tank_idx
            ON emergency_events (tank_code, status);

        CREATE TABLE emergency_step_completions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_code TEXT NOT NULL REFERENCES emergency_events (code),
            step_id INTEGER NOT NULL REFERENCES playbook_steps (id),
            outcome TEXT NOT NULL CHECK (outcome IN ('done', 'skipped')),
            completed_by TEXT NOT NULL,
            completed_on TEXT NOT NULL,
            completed_time TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (event_code, step_id)
        );
        CREATE INDEX emergency_step_completions_idx
            ON emergency_step_completions (event_code);

        CREATE TABLE emergency_impacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_code TEXT NOT NULL REFERENCES emergency_events (code),
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            outcome TEXT NOT NULL
                CHECK (outcome IN ('unaffected', 'stressed', 'injured',
                                   'moved', 'deceased')),
            destination_tank_code TEXT REFERENCES tanks (code),
            assessed_by TEXT NOT NULL,
            assessed_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (event_code, specimen_code)
        );
        CREATE INDEX emergency_impacts_idx
            ON emergency_impacts (event_code, outcome);

        CREATE TABLE emergency_review_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_code TEXT NOT NULL REFERENCES emergency_events (code),
            title TEXT NOT NULL,
            owner_keeper_code TEXT REFERENCES keepers (code),
            owner_name TEXT NOT NULL DEFAULT '',
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'done', 'cancelled')),
            completed_on TEXT,
            completed_by TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX emergency_review_actions_idx
            ON emergency_review_actions (status, due_on);
        """,
    )
)

MIGRATIONS.append(
    (
        29,
        """
        CREATE TABLE renovation_projects (
            code TEXT PRIMARY KEY,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            title TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'refurbishment'
                CHECK (kind IN ('refurbishment', 'retheme', 'life-support',
                                'structural', 'substrate', 'other')),
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'decanting', 'works',
                                  'recommissioning', 'restocking',
                                  'complete', 'cancelled')),
            budget_cents INTEGER NOT NULL DEFAULT 0
                CHECK (budget_cents >= 0),
            planned_start_on TEXT NOT NULL,
            planned_end_on TEXT NOT NULL,
            decanting_started_on TEXT,
            works_started_on TEXT,
            recommissioning_started_on TEXT,
            restocking_started_on TEXT,
            completed_on TEXT,
            cancelled_on TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            waiver_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (planned_end_on >= planned_start_on)
        );
        CREATE INDEX renovation_projects_tank_idx
            ON renovation_projects (tank_code, status);
        CREATE INDEX renovation_projects_status_idx
            ON renovation_projects (status, planned_end_on);

        CREATE TABLE renovation_phases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_code TEXT NOT NULL
                REFERENCES renovation_projects (code),
            seq INTEGER NOT NULL CHECK (seq >= 1),
            title TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'works'
                CHECK (kind IN ('decant', 'works', 'recommissioning',
                                'restocking', 'other')),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'in-progress', 'done',
                                  'skipped', 'cancelled')),
            depends_on_phase_id INTEGER
                REFERENCES renovation_phases (id),
            owner_keeper_code TEXT REFERENCES keepers (code),
            budget_cents INTEGER NOT NULL DEFAULT 0
                CHECK (budget_cents >= 0),
            planned_start_on TEXT,
            planned_due_on TEXT,
            started_on TEXT,
            completed_on TEXT,
            skip_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (project_code, seq),
            CHECK (planned_due_on IS NULL OR planned_start_on IS NULL
                   OR planned_due_on >= planned_start_on)
        );
        CREATE INDEX renovation_phases_project_idx
            ON renovation_phases (project_code, seq);
        CREATE INDEX renovation_phases_due_idx
            ON renovation_phases (status, planned_due_on);

        CREATE TABLE decant_moves (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_code TEXT NOT NULL
                REFERENCES renovation_projects (code),
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            from_tank_code TEXT NOT NULL REFERENCES tanks (code),
            holding_tank_code TEXT NOT NULL REFERENCES tanks (code),
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'moved', 'returned',
                                  'waived', 'cancelled')),
            planned_on TEXT,
            moved_on TEXT,
            returned_on TEXT,
            waive_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (project_code, specimen_code),
            CHECK (from_tank_code != holding_tank_code)
        );
        CREATE INDEX decant_moves_project_idx
            ON decant_moves (project_code, status);
        CREATE INDEX decant_moves_holding_idx
            ON decant_moves (holding_tank_code, status);

        CREATE TABLE renovation_costs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_code TEXT NOT NULL
                REFERENCES renovation_projects (code),
            phase_id INTEGER REFERENCES renovation_phases (id),
            commitment_id INTEGER REFERENCES renovation_costs (id),
            entry_kind TEXT NOT NULL
                CHECK (entry_kind IN ('committed', 'spent')),
            category TEXT NOT NULL DEFAULT 'other'
                CHECK (category IN ('contractor', 'materials',
                                    'life-support', 'animals', 'fees',
                                    'other')),
            description TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            incurred_on TEXT NOT NULL,
            supplier TEXT NOT NULL DEFAULT '',
            reference TEXT NOT NULL DEFAULT '',
            override_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (commitment_id IS NULL OR entry_kind = 'spent')
        );
        CREATE INDEX renovation_costs_project_idx
            ON renovation_costs (project_code, entry_kind);
        CREATE INDEX renovation_costs_phase_idx
            ON renovation_costs (phase_id, entry_kind);

        CREATE TABLE recommissioning_checks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_code TEXT NOT NULL
                REFERENCES renovation_projects (code),
            water_test_id INTEGER REFERENCES water_tests (id),
            checked_on TEXT NOT NULL,
            checked_by TEXT NOT NULL,
            outcome TEXT NOT NULL CHECK (outcome IN ('pass', 'fail')),
            failures TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX recommissioning_checks_idx
            ON recommissioning_checks (project_code, checked_on);
        """,
    )
)

MIGRATIONS.append(
    (
        30,
        """
        CREATE TABLE volunteers (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            role TEXT NOT NULL DEFAULT 'guide'
                CHECK (role IN ('guide', 'educator', 'animal-care',
                                'diver', 'gardener', 'retail',
                                'admin', 'other')),
            status TEXT NOT NULL DEFAULT 'applicant'
                CHECK (status IN ('applicant', 'active', 'inactive',
                                  'suspended')),
            joined_on TEXT NOT NULL,
            max_weekly_hours REAL NOT NULL DEFAULT 20
                CHECK (max_weekly_hours > 0 AND max_weekly_hours <= 60),
            emergency_contact TEXT NOT NULL DEFAULT '',
            status_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX volunteers_status_idx ON volunteers (status, role);

        CREATE TABLE volunteer_checks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            volunteer_code TEXT NOT NULL REFERENCES volunteers (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('induction', 'safeguarding',
                                'background-check', 'first-aid',
                                'dive-cert', 'animal-handling',
                                'food-hygiene', 'manual-handling')),
            outcome TEXT NOT NULL DEFAULT 'passed'
                CHECK (outcome IN ('passed', 'failed')),
            completed_on TEXT NOT NULL,
            expires_on TEXT,
            reference TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (expires_on IS NULL OR expires_on > completed_on)
        );
        CREATE INDEX volunteer_checks_idx
            ON volunteer_checks (volunteer_code, kind, completed_on);
        CREATE INDEX volunteer_checks_expiry_idx
            ON volunteer_checks (expires_on, outcome);

        CREATE TABLE volunteer_shift_needs (
            code TEXT PRIMARY KEY,
            role TEXT NOT NULL
                CHECK (role IN ('guide', 'educator', 'animal-care',
                                'diver', 'gardener', 'retail',
                                'admin', 'other')),
            exhibit_code TEXT REFERENCES exhibits (code),
            event_code TEXT REFERENCES events (code),
            supervisor_keeper_code TEXT NOT NULL
                REFERENCES keepers (code),
            shift_date TEXT NOT NULL,
            start_minutes INTEGER NOT NULL
                CHECK (start_minutes BETWEEN 0 AND 1439),
            end_minutes INTEGER NOT NULL
                CHECK (end_minutes BETWEEN 1 AND 1440),
            slots INTEGER NOT NULL DEFAULT 1 CHECK (slots >= 1),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'cancelled')),
            cancel_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (end_minutes > start_minutes),
            CHECK (exhibit_code IS NOT NULL OR event_code IS NOT NULL)
        );
        CREATE INDEX volunteer_needs_day_idx
            ON volunteer_shift_needs (shift_date, status);
        CREATE INDEX volunteer_needs_event_idx
            ON volunteer_shift_needs (event_code, shift_date);

        CREATE TABLE volunteer_shifts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            volunteer_code TEXT NOT NULL REFERENCES volunteers (code),
            need_code TEXT REFERENCES volunteer_shift_needs (code),
            role TEXT NOT NULL
                CHECK (role IN ('guide', 'educator', 'animal-care',
                                'diver', 'gardener', 'retail',
                                'admin', 'other')),
            exhibit_code TEXT REFERENCES exhibits (code),
            event_code TEXT REFERENCES events (code),
            supervisor_keeper_code TEXT NOT NULL
                REFERENCES keepers (code),
            shift_date TEXT NOT NULL,
            start_minutes INTEGER NOT NULL
                CHECK (start_minutes BETWEEN 0 AND 1439),
            end_minutes INTEGER NOT NULL
                CHECK (end_minutes BETWEEN 1 AND 1440),
            status TEXT NOT NULL DEFAULT 'rostered'
                CHECK (status IN ('rostered', 'completed', 'cancelled',
                                  'no-show')),
            hours_logged REAL
                CHECK (hours_logged IS NULL OR hours_logged > 0),
            cancel_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (end_minutes > start_minutes),
            CHECK (exhibit_code IS NOT NULL OR event_code IS NOT NULL),
            CHECK ((status = 'completed') = (hours_logged IS NOT NULL))
        );
        CREATE INDEX volunteer_shifts_volunteer_idx
            ON volunteer_shifts (volunteer_code, shift_date, status);
        CREATE INDEX volunteer_shifts_day_idx
            ON volunteer_shifts (shift_date, status);
        CREATE INDEX volunteer_shifts_need_idx
            ON volunteer_shifts (need_code, status);
        CREATE INDEX volunteer_shifts_supervisor_idx
            ON volunteer_shifts (supervisor_keeper_code, shift_date);

        CREATE TABLE volunteer_recognitions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            volunteer_code TEXT NOT NULL REFERENCES volunteers (code),
            milestone_hours INTEGER NOT NULL CHECK (milestone_hours > 0),
            awarded_on TEXT NOT NULL,
            awarded_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (volunteer_code, milestone_hours)
        );
        CREATE INDEX volunteer_recognitions_idx
            ON volunteer_recognitions (volunteer_code, milestone_hours);
        """,
    )
)

MIGRATIONS.append(
    (
        31,
        """
        CREATE TABLE water_sources (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('municipal', 'ro-di', 'well',
                                'sea-intake', 'rainwater', 'delivered')),
            salinity_ppt REAL NOT NULL DEFAULT 0
                CHECK (salinity_ppt BETWEEN 0 AND 45),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'inactive')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE seawater_storage (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            capacity_litres REAL NOT NULL CHECK (capacity_litres > 0),
            location TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'in-service'
                CHECK (status IN ('in-service', 'cleaning',
                                  'out-of-service')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE seawater_batches (
            code TEXT PRIMARY KEY,
            source_code TEXT NOT NULL REFERENCES water_sources (code),
            storage_code TEXT NOT NULL
                REFERENCES seawater_storage (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('artificial-seawater',
                                'natural-seawater', 'brackish-water',
                                'ro-water', 'freshwater')),
            status TEXT NOT NULL DEFAULT 'mixing'
                CHECK (status IN ('mixing', 'qc-pending', 'released',
                                  'quarantined', 'recalled', 'expired',
                                  'exhausted', 'discarded')),
            target_salinity_ppt REAL NOT NULL
                CHECK (target_salinity_ppt BETWEEN 0 AND 45),
            volume_litres REAL NOT NULL CHECK (volume_litres > 0),
            remaining_litres REAL NOT NULL
                CHECK (remaining_litres >= 0),
            salt_kg_used REAL NOT NULL DEFAULT 0
                CHECK (salt_kg_used >= 0),
            mixed_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            released_on TEXT,
            released_by TEXT NOT NULL DEFAULT '',
            qc_epoch INTEGER NOT NULL DEFAULT 0 CHECK (qc_epoch >= 0),
            status_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (expires_on > mixed_on),
            CHECK (remaining_litres <= volume_litres)
        );
        CREATE INDEX seawater_batches_status_idx
            ON seawater_batches (status, expires_on);
        CREATE INDEX seawater_batches_storage_idx
            ON seawater_batches (storage_code, status);

        CREATE TABLE batch_qc_tests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_code TEXT NOT NULL REFERENCES seawater_batches (code),
            qc_epoch INTEGER NOT NULL DEFAULT 0,
            tested_on TEXT NOT NULL,
            tester TEXT NOT NULL,
            salinity_ppt REAL,
            temperature_c REAL,
            ph REAL,
            ammonia_mg_l REAL,
            nitrite_mg_l REAL,
            nitrate_mg_l REAL,
            alkalinity_dkh REAL,
            calcium_mg_l REAL,
            dissolved_oxygen_mg_l REAL,
            outcome TEXT NOT NULL CHECK (outcome IN ('pass', 'fail')),
            failures TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX batch_qc_tests_idx
            ON batch_qc_tests (batch_code, tested_on);

        CREATE TABLE batch_adjustments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_code TEXT NOT NULL REFERENCES seawater_batches (code),
            kind TEXT NOT NULL CHECK (kind IN ('salt', 'water')),
            amount REAL NOT NULL CHECK (amount > 0),
            reason TEXT NOT NULL,
            adjusted_on TEXT NOT NULL,
            adjusted_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX batch_adjustments_idx
            ON batch_adjustments (batch_code, adjusted_on);

        CREATE TABLE batch_allocations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_code TEXT NOT NULL REFERENCES seawater_batches (code),
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            volume_litres REAL NOT NULL CHECK (volume_litres > 0),
            purpose TEXT NOT NULL DEFAULT 'water-change'
                CHECK (purpose IN ('water-change', 'top-off', 'fill',
                                   'quarantine', 'other')),
            allocated_on TEXT NOT NULL,
            allocated_by TEXT NOT NULL,
            predicted_salinity_ppt REAL,
            recall_flagged INTEGER NOT NULL DEFAULT 0
                CHECK (recall_flagged IN (0, 1)),
            recall_acknowledged_by TEXT NOT NULL DEFAULT '',
            recall_acknowledged_on TEXT,
            recall_action TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX batch_allocations_batch_idx
            ON batch_allocations (batch_code, allocated_on);
        CREATE INDEX batch_allocations_tank_idx
            ON batch_allocations (tank_code, allocated_on);
        CREATE INDEX batch_allocations_recall_idx
            ON batch_allocations (recall_flagged, recall_acknowledged_on);
        """,
    )
)

MIGRATIONS.append(
    (
        32,
        """
        CREATE TABLE training_behaviors (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL
                CHECK (category IN ('husbandry', 'medical', 'enrichment',
                                    'show', 'safety', 'research')),
            species_code TEXT REFERENCES species (code),
            cue TEXT NOT NULL DEFAULT '',
            difficulty INTEGER NOT NULL DEFAULT 3
                CHECK (difficulty BETWEEN 1 AND 5),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX training_behaviors_species_idx
            ON training_behaviors (species_code, status);

        CREATE TABLE training_plans (
            code TEXT PRIMARY KEY,
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            behavior_code TEXT NOT NULL
                REFERENCES training_behaviors (code),
            trainer_code TEXT NOT NULL REFERENCES keepers (code),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'paused', 'mastered',
                                  'ended')),
            current_step INTEGER NOT NULL DEFAULT 1
                CHECK (current_step >= 1),
            criterion_percent REAL NOT NULL DEFAULT 80
                CHECK (criterion_percent BETWEEN 50 AND 100),
            sessions_to_advance INTEGER NOT NULL DEFAULT 3
                CHECK (sessions_to_advance BETWEEN 1 AND 10),
            session_interval_days INTEGER NOT NULL DEFAULT 2
                CHECK (session_interval_days BETWEEN 1 AND 30),
            needs_review INTEGER NOT NULL DEFAULT 0
                CHECK (needs_review IN (0, 1)),
            review_reason TEXT NOT NULL DEFAULT '',
            started_on TEXT NOT NULL,
            next_due_on TEXT NOT NULL,
            last_session_on TEXT,
            mastered_on TEXT,
            status_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX training_plans_specimen_idx
            ON training_plans (specimen_code, status);
        CREATE INDEX training_plans_due_idx
            ON training_plans (status, next_due_on);
        CREATE INDEX training_plans_trainer_idx
            ON training_plans (trainer_code, status);

        CREATE TABLE training_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_code TEXT NOT NULL REFERENCES training_plans (code),
            seq INTEGER NOT NULL CHECK (seq >= 1),
            title TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'current', 'passed')),
            passed_on TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (plan_code, seq)
        );
        CREATE INDEX training_steps_plan_idx
            ON training_steps (plan_code, seq);

        CREATE TABLE training_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_code TEXT NOT NULL REFERENCES training_plans (code),
            step_id INTEGER REFERENCES training_steps (id),
            trainer_code TEXT NOT NULL REFERENCES keepers (code),
            session_on TEXT NOT NULL,
            start_minutes INTEGER NOT NULL
                CHECK (start_minutes BETWEEN 0 AND 1439),
            duration_minutes INTEGER NOT NULL
                CHECK (duration_minutes BETWEEN 1 AND 120),
            trials INTEGER NOT NULL DEFAULT 0 CHECK (trials >= 0),
            successes INTEGER NOT NULL DEFAULT 0 CHECK (successes >= 0),
            success_percent REAL,
            outcome TEXT NOT NULL DEFAULT 'completed'
                CHECK (outcome IN ('completed', 'aborted', 'refused')),
            reward_feed_code TEXT REFERENCES feed_items (code),
            reward_grams REAL NOT NULL DEFAULT 0
                CHECK (reward_grams >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (successes <= trials),
            CHECK (start_minutes + duration_minutes <= 1440)
        );
        CREATE INDEX training_sessions_plan_idx
            ON training_sessions (plan_code, session_on);
        CREATE INDEX training_sessions_trainer_idx
            ON training_sessions (trainer_code, session_on);
        """,
    )
)

MIGRATIONS.append(
    (
        33,
        """
        CREATE TABLE census_sessions (
            code TEXT PRIMARY KEY,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            counter_code TEXT NOT NULL REFERENCES keepers (code),
            verifier_code TEXT REFERENCES keepers (code),
            kind TEXT NOT NULL DEFAULT 'routine'
                CHECK (kind IN ('routine', 'annual', 'spot',
                                'post-incident', 'pre-transfer')),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'submitted', 'reconciled',
                                  'cancelled')),
            scheduled_on TEXT NOT NULL,
            submitted_on TEXT,
            reconciled_on TEXT,
            tolerance_percent REAL NOT NULL DEFAULT 0
                CHECK (tolerance_percent BETWEEN 0 AND 25),
            cancel_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (verifier_code IS NULL
                   OR verifier_code != counter_code),
            CHECK (status != 'reconciled'
                   OR (verifier_code IS NOT NULL
                       AND reconciled_on IS NOT NULL
                       AND submitted_on IS NOT NULL))
        );
        CREATE INDEX census_sessions_tank_idx
            ON census_sessions (tank_code, status, scheduled_on);
        CREATE INDEX census_sessions_counter_idx
            ON census_sessions (counter_code, status);

        CREATE TABLE census_lines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_code TEXT NOT NULL
                REFERENCES census_sessions (code),
            specimen_code TEXT REFERENCES specimens (code),
            species_code TEXT NOT NULL REFERENCES species (code),
            expected_quantity INTEGER NOT NULL
                CHECK (expected_quantity >= 0),
            counted_quantity INTEGER
                CHECK (counted_quantity IS NULL
                       OR counted_quantity >= 0),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'matched', 'variance',
                                  'resolved')),
            resolution TEXT NOT NULL DEFAULT ''
                CHECK (resolution IN ('', 'mortality',
                                      'unrecorded-birth',
                                      'transfer-error', 'escape',
                                      'theft-suspected', 'data-error',
                                      'accepted-variance')),
            resolution_note TEXT NOT NULL DEFAULT '',
            resolved_by TEXT REFERENCES keepers (code),
            resolved_on TEXT,
            adjustment_applied INTEGER NOT NULL DEFAULT 0
                CHECK (adjustment_applied IN (0, 1)),
            created_specimen_code TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (session_code, specimen_code),
            CHECK (status != 'matched'
                   OR counted_quantity = expected_quantity),
            CHECK (status != 'variance'
                   OR (counted_quantity IS NOT NULL
                       AND counted_quantity != expected_quantity)),
            CHECK (status != 'resolved'
                   OR (resolution != '' AND resolved_by IS NOT NULL
                       AND resolved_on IS NOT NULL))
        );
        CREATE INDEX census_lines_session_idx
            ON census_lines (session_code, status);
        CREATE INDEX census_lines_specimen_idx
            ON census_lines (specimen_code);

        CREATE TABLE census_counts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            line_id INTEGER NOT NULL REFERENCES census_lines (id),
            counted_quantity INTEGER NOT NULL
                CHECK (counted_quantity >= 0),
            counted_by TEXT NOT NULL REFERENCES keepers (code),
            method TEXT NOT NULL DEFAULT 'visual'
                CHECK (method IN ('visual', 'photo', 'video', 'net',
                                  'dive')),
            counted_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX census_counts_line_idx
            ON census_counts (line_id, id);
        """,
    )
)

MIGRATIONS.append(
    (
        34,
        """
        CREATE TABLE coral_colonies (
            code TEXT PRIMARY KEY,
            specimen_code TEXT NOT NULL UNIQUE
                REFERENCES specimens (code),
            growth_form TEXT NOT NULL
                CHECK (growth_form IN ('branching', 'plating',
                                       'encrusting', 'massive',
                                       'soft', 'mushroom')),
            max_frags_per_cutting INTEGER NOT NULL DEFAULT 20
                CHECK (max_frags_per_cutting BETWEEN 1 AND 500),
            recovery_days INTEGER NOT NULL DEFAULT 90
                CHECK (recovery_days BETWEEN 7 AND 730),
            health TEXT NOT NULL DEFAULT 'stable'
                CHECK (health IN ('thriving', 'stable', 'stressed',
                                  'diseased')),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            enrolled_on TEXT NOT NULL,
            last_cut_on TEXT,
            next_cut_on TEXT,
            retire_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (next_cut_on IS NULL OR last_cut_on IS NOT NULL),
            CHECK (next_cut_on IS NULL OR next_cut_on > last_cut_on)
        );

        CREATE TABLE frag_batches (
            code TEXT PRIMARY KEY,
            colony_code TEXT NOT NULL REFERENCES coral_colonies (code),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            grow_out_tank_code TEXT NOT NULL REFERENCES tanks (code),
            method TEXT NOT NULL DEFAULT 'bone-cutters'
                CHECK (method IN ('bone-cutters', 'bandsaw', 'dremel',
                                  'scalpel', 'natural-break')),
            plug_type TEXT NOT NULL DEFAULT 'ceramic-plug'
                CHECK (plug_type IN ('ceramic-plug', 'frag-tile',
                                     'live-rock', 'sand-bed', 'none')),
            status TEXT NOT NULL DEFAULT 'healing'
                CHECK (status IN ('healing', 'grow-out', 'closed')),
            cut_on TEXT NOT NULL,
            healing_days INTEGER NOT NULL DEFAULT 21
                CHECK (healing_days BETWEEN 1 AND 180),
            healed_on TEXT NOT NULL,
            ready_size_cm REAL NOT NULL DEFAULT 3
                CHECK (ready_size_cm BETWEEN 0.5 AND 100),
            closed_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (healed_on > cut_on),
            CHECK (status != 'closed' OR closed_on IS NOT NULL)
        );
        CREATE INDEX frag_batches_colony_idx
            ON frag_batches (colony_code, cut_on);
        CREATE INDEX frag_batches_tank_idx
            ON frag_batches (grow_out_tank_code, status);

        CREATE TABLE frags (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_code TEXT NOT NULL REFERENCES frag_batches (code),
            label TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'healing'
                CHECK (status IN ('healing', 'growing', 'ready',
                                  'sold', 'transferred', 'dead',
                                  'discarded')),
            initial_size_cm REAL NOT NULL CHECK (initial_size_cm > 0),
            current_size_cm REAL NOT NULL CHECK (current_size_cm > 0),
            ready_on TEXT,
            disposed_on TEXT,
            sale_price_cents INTEGER
                CHECK (sale_price_cents IS NULL
                       OR sale_price_cents > 0),
            recipient TEXT NOT NULL DEFAULT '',
            disposition_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (batch_code, label),
            CHECK (status != 'sold'
                   OR (sale_price_cents IS NOT NULL
                       AND recipient != '' AND disposed_on IS NOT NULL)),
            CHECK (status NOT IN ('dead', 'discarded')
                   OR (disposition_reason != ''
                       AND disposed_on IS NOT NULL)),
            CHECK (status != 'ready' OR ready_on IS NOT NULL)
        );
        CREATE INDEX frags_batch_idx ON frags (batch_code, status);

        CREATE TABLE frag_observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            frag_id INTEGER NOT NULL REFERENCES frags (id),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            observed_on TEXT NOT NULL,
            size_cm REAL NOT NULL CHECK (size_cm > 0),
            polyp_extension INTEGER NOT NULL DEFAULT 3
                CHECK (polyp_extension BETWEEN 0 AND 5),
            tissue_loss_percent REAL NOT NULL DEFAULT 0
                CHECK (tissue_loss_percent BETWEEN 0 AND 100),
            algae_percent REAL NOT NULL DEFAULT 0
                CHECK (algae_percent BETWEEN 0 AND 100),
            health TEXT NOT NULL DEFAULT 'stable'
                CHECK (health IN ('thriving', 'stable', 'stressed',
                                  'diseased')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX frag_observations_frag_idx
            ON frag_observations (frag_id, observed_on);
        """,
    )
)

MIGRATIONS.append(
    (
        35,
        """
        CREATE TABLE storage_units (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('freezer', 'fridge', 'cold-room',
                                'ultra-low')),
            location TEXT NOT NULL DEFAULT '',
            temp_min_c REAL NOT NULL,
            temp_max_c REAL NOT NULL,
            check_interval_days INTEGER NOT NULL DEFAULT 1
                CHECK (check_interval_days BETWEEN 1 AND 30),
            calibration_interval_days INTEGER NOT NULL DEFAULT 180
                CHECK (calibration_interval_days BETWEEN 7 AND 3650),
            last_calibrated_on TEXT,
            calibration_due_on TEXT,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'maintenance',
                                  'decommissioned')),
            commissioned_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (temp_min_c < temp_max_c)
        );

        CREATE TABLE temperature_excursions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_code TEXT NOT NULL REFERENCES storage_units (code),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'acknowledged', 'resolved')),
            severity TEXT NOT NULL DEFAULT 'warning'
                CHECK (severity IN ('warning', 'critical')),
            started_on TEXT NOT NULL,
            started_minutes INTEGER NOT NULL
                CHECK (started_minutes BETWEEN 0 AND 1439),
            worst_deviation_c REAL NOT NULL
                CHECK (worst_deviation_c > 0),
            reading_count INTEGER NOT NULL DEFAULT 1
                CHECK (reading_count >= 1),
            last_reading_on TEXT NOT NULL,
            acknowledged_by TEXT REFERENCES keepers (code),
            acknowledged_on TEXT,
            resolved_by TEXT REFERENCES keepers (code),
            resolved_on TEXT,
            corrective_action TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'acknowledged'
                   OR (acknowledged_by IS NOT NULL
                       AND acknowledged_on IS NOT NULL)),
            CHECK (status != 'resolved'
                   OR (resolved_by IS NOT NULL
                       AND resolved_on IS NOT NULL
                       AND corrective_action != ''))
        );
        CREATE INDEX excursions_unit_idx
            ON temperature_excursions (unit_code, status);

        CREATE TABLE stored_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_code TEXT NOT NULL REFERENCES storage_units (code),
            item_kind TEXT NOT NULL
                CHECK (item_kind IN ('feed', 'medication', 'other')),
            feed_code TEXT REFERENCES feed_items (code),
            medication_code TEXT REFERENCES medications (code),
            label TEXT NOT NULL,
            quantity REAL NOT NULL CHECK (quantity > 0),
            unit_label TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'stored'
                CHECK (status IN ('stored', 'quarantined',
                                  'discarded', 'removed')),
            stored_on TEXT NOT NULL,
            expires_on TEXT,
            quarantine_excursion_id INTEGER
                REFERENCES temperature_excursions (id),
            decision_reason TEXT NOT NULL DEFAULT '',
            decided_by TEXT REFERENCES keepers (code),
            decided_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((item_kind = 'feed' AND feed_code IS NOT NULL
                    AND medication_code IS NULL)
                   OR (item_kind = 'medication'
                       AND medication_code IS NOT NULL
                       AND feed_code IS NULL)
                   OR (item_kind = 'other' AND feed_code IS NULL
                       AND medication_code IS NULL)),
            CHECK (status != 'quarantined'
                   OR quarantine_excursion_id IS NOT NULL)
        );
        CREATE INDEX stored_items_unit_idx
            ON stored_items (unit_code, status);
        CREATE INDEX stored_items_feed_idx
            ON stored_items (feed_code, status);
        CREATE INDEX stored_items_medication_idx
            ON stored_items (medication_code, status);

        CREATE TABLE temperature_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_code TEXT NOT NULL REFERENCES storage_units (code),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            read_on TEXT NOT NULL,
            read_minutes INTEGER NOT NULL
                CHECK (read_minutes BETWEEN 0 AND 1439),
            temp_c REAL NOT NULL,
            in_range INTEGER NOT NULL CHECK (in_range IN (0, 1)),
            source TEXT NOT NULL DEFAULT 'manual'
                CHECK (source IN ('manual', 'logger', 'alarm')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX readings_unit_idx
            ON temperature_readings (unit_code, read_on, read_minutes);
        """,
    )
)

MIGRATIONS.append(
    (
        36,
        """
        CREATE TABLE species_acoustic_profiles (
            species_code TEXT PRIMARY KEY REFERENCES species (code),
            sensitivity TEXT NOT NULL
                CHECK (sensitivity IN ('low', 'moderate', 'high',
                                       'very-high')),
            max_rms_db REAL NOT NULL
                CHECK (max_rms_db BETWEEN 70 AND 170),
            max_peak_db REAL NOT NULL
                CHECK (max_peak_db BETWEEN 80 AND 200),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (max_peak_db >= max_rms_db)
        );

        CREATE TABLE acoustic_sensors (
            code TEXT PRIMARY KEY,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            name TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'hydrophone'
                CHECK (kind IN ('hydrophone', 'accelerometer',
                                'air-microphone')),
            position TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'maintenance',
                                  'decommissioned')),
            check_interval_days INTEGER NOT NULL DEFAULT 7
                CHECK (check_interval_days BETWEEN 1 AND 365),
            calibration_interval_days INTEGER NOT NULL DEFAULT 365
                CHECK (calibration_interval_days BETWEEN 30 AND 1825),
            installed_on TEXT NOT NULL,
            last_calibrated_on TEXT,
            next_calibration_due_on TEXT NOT NULL,
            status_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (last_calibrated_on IS NULL
                   OR last_calibrated_on >= installed_on),
            CHECK (next_calibration_due_on > installed_on)
        );
        CREATE INDEX acoustic_sensors_tank_idx
            ON acoustic_sensors (tank_code, status);

        CREATE TABLE acoustic_exceedances (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sensor_code TEXT NOT NULL REFERENCES acoustic_sensors (code),
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'acknowledged', 'resolved')),
            severity TEXT NOT NULL DEFAULT 'warning'
                CHECK (severity IN ('warning', 'critical')),
            opened_on TEXT NOT NULL,
            last_reading_on TEXT NOT NULL,
            worst_rms_db REAL NOT NULL,
            worst_peak_db REAL NOT NULL,
            budget_rms_db REAL NOT NULL,
            budget_peak_db REAL NOT NULL,
            reading_count INTEGER NOT NULL DEFAULT 1
                CHECK (reading_count >= 1),
            acknowledged_by TEXT REFERENCES keepers (code),
            acknowledged_on TEXT,
            resolved_by TEXT REFERENCES keepers (code),
            resolved_on TEXT,
            mitigation TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (last_reading_on >= opened_on),
            CHECK (status != 'acknowledged'
                   OR (acknowledged_by IS NOT NULL
                       AND acknowledged_on IS NOT NULL)),
            CHECK (status != 'resolved'
                   OR (resolved_by IS NOT NULL
                       AND resolved_on IS NOT NULL
                       AND mitigation != ''))
        );
        CREATE INDEX acoustic_exceedances_sensor_idx
            ON acoustic_exceedances (sensor_code, status);
        CREATE INDEX acoustic_exceedances_tank_idx
            ON acoustic_exceedances (tank_code, status);

        CREATE TABLE acoustic_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sensor_code TEXT NOT NULL REFERENCES acoustic_sensors (code),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            read_on TEXT NOT NULL,
            read_minutes INTEGER NOT NULL
                CHECK (read_minutes BETWEEN 0 AND 1439),
            rms_db REAL NOT NULL CHECK (rms_db BETWEEN 40 AND 200),
            peak_db REAL NOT NULL CHECK (peak_db BETWEEN 40 AND 220),
            dominant_source TEXT NOT NULL DEFAULT 'unknown'
                CHECK (dominant_source IN ('pump', 'filter', 'chiller',
                                           'visitor', 'construction',
                                           'feeding', 'other',
                                           'unknown')),
            equipment_code TEXT REFERENCES equipment (code),
            budget_rms_db REAL NOT NULL,
            budget_peak_db REAL NOT NULL,
            compliant INTEGER NOT NULL CHECK (compliant IN (0, 1)),
            exceedance_id INTEGER REFERENCES acoustic_exceedances (id),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (peak_db >= rms_db),
            CHECK (compliant = (rms_db <= budget_rms_db
                                AND peak_db <= budget_peak_db)),
            CHECK (compliant = 1 OR exceedance_id IS NOT NULL)
        );
        CREATE INDEX acoustic_readings_sensor_idx
            ON acoustic_readings (sensor_code, read_on, read_minutes);

        CREATE TABLE acoustic_mitigations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            exceedance_id INTEGER NOT NULL
                REFERENCES acoustic_exceedances (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('isolation-mount', 'pump-service',
                                'barrier', 'schedule-change',
                                'equipment-replace', 'other')),
            description TEXT NOT NULL,
            owner_code TEXT NOT NULL REFERENCES keepers (code),
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'done', 'cancelled')),
            completed_by TEXT REFERENCES keepers (code),
            completed_on TEXT,
            cost_cents INTEGER
                CHECK (cost_cents IS NULL OR cost_cents >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'done'
                   OR (completed_by IS NOT NULL
                       AND completed_on IS NOT NULL))
        );
        CREATE INDEX acoustic_mitigations_exceedance_idx
            ON acoustic_mitigations (exceedance_id, status);
        """,
    )
)

MIGRATIONS.append(
    (
        37,
        """
        CREATE TABLE signs (
            code TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('species-panel', 'exhibit-panel',
                                'wayfinding', 'safety', 'interactive',
                                'donor')),
            exhibit_code TEXT REFERENCES exhibits (code),
            tank_code TEXT REFERENCES tanks (code),
            species_code TEXT REFERENCES species (code),
            author_code TEXT NOT NULL REFERENCES keepers (code),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'in-review', 'approved',
                                  'installed', 'damaged', 'missing',
                                  'retired')),
            material TEXT NOT NULL DEFAULT '',
            installed_on TEXT,
            review_interval_days INTEGER NOT NULL DEFAULT 365
                CHECK (review_interval_days BETWEEN 30 AND 1825),
            last_reviewed_on TEXT,
            next_review_due_on TEXT,
            claimed_conservation_status TEXT
                CHECK (claimed_conservation_status IS NULL
                       OR claimed_conservation_status IN (
                           'least-concern', 'near-threatened',
                           'vulnerable', 'endangered',
                           'critically-endangered', 'extinct-in-wild',
                           'data-deficient')),
            claimed_diet TEXT
                CHECK (claimed_diet IS NULL OR claimed_diet IN (
                    'herbivore', 'carnivore', 'omnivore',
                    'planktivore', 'detritivore')),
            claimed_adult_size_cm REAL
                CHECK (claimed_adult_size_cm IS NULL
                       OR claimed_adult_size_cm > 0),
            qr_url TEXT NOT NULL DEFAULT '',
            qr_status TEXT NOT NULL DEFAULT 'unchecked'
                CHECK (qr_status IN ('ok', 'broken', 'unchecked')),
            qr_last_checked_on TEXT,
            replacement_cost_cents INTEGER
                CHECK (replacement_cost_cents IS NULL
                       OR replacement_cost_cents >= 0),
            status_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (kind != 'species-panel' OR species_code IS NOT NULL),
            CHECK (status NOT IN ('installed', 'damaged', 'missing')
                   OR installed_on IS NOT NULL),
            CHECK (qr_url != '' OR qr_status = 'unchecked')
        );
        CREATE INDEX signs_exhibit_idx ON signs (exhibit_code, status);
        CREATE INDEX signs_tank_idx ON signs (tank_code, status);
        CREATE INDEX signs_species_idx ON signs (species_code, status);
        CREATE INDEX signs_review_idx ON signs (status, next_review_due_on);

        CREATE TABLE sign_languages (
            sign_code TEXT NOT NULL REFERENCES signs (code),
            language TEXT NOT NULL,
            translator TEXT NOT NULL DEFAULT '',
            reviewed_on TEXT,
            created_at TEXT NOT NULL,
            PRIMARY KEY (sign_code, language)
        );

        CREATE TABLE sign_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sign_code TEXT NOT NULL REFERENCES signs (code),
            reviewer_code TEXT NOT NULL REFERENCES keepers (code),
            reviewed_on TEXT NOT NULL,
            outcome TEXT NOT NULL
                CHECK (outcome IN ('accurate', 'needs-update',
                                   'inaccurate')),
            findings TEXT NOT NULL DEFAULT '',
            mismatches TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX sign_reviews_sign_idx
            ON sign_reviews (sign_code, reviewed_on);

        CREATE TABLE sign_issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sign_code TEXT NOT NULL REFERENCES signs (code),
            reported_by TEXT NOT NULL REFERENCES keepers (code),
            reported_on TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('damaged', 'missing', 'faded',
                                'qr-broken', 'wrong-info',
                                'obstructed')),
            severity TEXT NOT NULL DEFAULT 'medium'
                CHECK (severity IN ('low', 'medium', 'high')),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'in-progress', 'resolved')),
            description TEXT NOT NULL DEFAULT '',
            resolved_by TEXT REFERENCES keepers (code),
            resolved_on TEXT,
            resolution TEXT NOT NULL DEFAULT '',
            cost_cents INTEGER
                CHECK (cost_cents IS NULL OR cost_cents >= 0),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'resolved'
                   OR (resolved_by IS NOT NULL
                       AND resolved_on IS NOT NULL
                       AND resolution != ''))
        );
        CREATE INDEX sign_issues_sign_idx
            ON sign_issues (sign_code, status);
        """,
    )
)

MIGRATIONS.append(
    (
        38,
        """
        CREATE TABLE chemicals (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            hazard_class TEXT NOT NULL
                CHECK (hazard_class IN ('corrosive-acid',
                                        'corrosive-alkali',
                                        'oxidiser', 'flammable',
                                        'toxic', 'environmental',
                                        'general')),
            signal_word TEXT NOT NULL DEFAULT 'warning'
                CHECK (signal_word IN ('danger', 'warning', 'none')),
            unit TEXT NOT NULL CHECK (unit IN ('litre', 'kg')),
            ppe TEXT NOT NULL DEFAULT '',
            sds_reference TEXT NOT NULL DEFAULT '',
            sds_reviewed_on TEXT,
            sds_review_interval_days INTEGER NOT NULL DEFAULT 365
                CHECK (sds_review_interval_days BETWEEN 30 AND 1825),
            max_storage_temp_c REAL,
            reorder_level REAL NOT NULL DEFAULT 0
                CHECK (reorder_level >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE chemical_storage_areas (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            location TEXT NOT NULL DEFAULT '',
            ventilated INTEGER NOT NULL DEFAULT 0
                CHECK (ventilated IN (0, 1)),
            bunded INTEGER NOT NULL DEFAULT 0
                CHECK (bunded IN (0, 1)),
            max_temp_c REAL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'closed')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE chemical_containers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chemical_code TEXT NOT NULL REFERENCES chemicals (code),
            area_code TEXT NOT NULL
                REFERENCES chemical_storage_areas (code),
            label TEXT NOT NULL DEFAULT '',
            initial_quantity REAL NOT NULL CHECK (initial_quantity > 0),
            quantity REAL NOT NULL CHECK (quantity >= 0),
            received_on TEXT NOT NULL,
            expires_on TEXT,
            opened_on TEXT,
            status TEXT NOT NULL DEFAULT 'in-stock'
                CHECK (status IN ('in-stock', 'in-use', 'empty',
                                  'quarantined', 'disposed')),
            supplier TEXT NOT NULL DEFAULT '',
            cost_cents INTEGER
                CHECK (cost_cents IS NULL OR cost_cents >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (quantity <= initial_quantity),
            CHECK (expires_on IS NULL OR expires_on > received_on),
            CHECK (opened_on IS NULL OR opened_on >= received_on),
            CHECK (status NOT IN ('empty', 'disposed') OR quantity = 0)
        );
        CREATE INDEX chemical_containers_chemical_idx
            ON chemical_containers (chemical_code, status);
        CREATE INDEX chemical_containers_area_idx
            ON chemical_containers (area_code, status);

        CREATE TABLE chemical_movements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            container_id INTEGER NOT NULL
                REFERENCES chemical_containers (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('dispense', 'return', 'transfer',
                                'dispose', 'spill', 'count')),
            quantity REAL NOT NULL CHECK (quantity >= 0),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            moved_on TEXT NOT NULL,
            tank_code TEXT REFERENCES tanks (code),
            equipment_code TEXT REFERENCES equipment (code),
            to_area_code TEXT REFERENCES chemical_storage_areas (code),
            incident_id INTEGER REFERENCES incidents (id),
            method TEXT NOT NULL DEFAULT '',
            variance REAL,
            reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (kind != 'transfer' OR to_area_code IS NOT NULL),
            CHECK (kind != 'spill' OR incident_id IS NOT NULL)
        );
        CREATE INDEX chemical_movements_container_idx
            ON chemical_movements (container_id, moved_on);
        """,
    )
)

MIGRATIONS.append(
    (
        39,
        """
        CREATE TABLE pest_profiles (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL
                CHECK (category IN ('rodent', 'insect', 'arachnid',
                                    'bird', 'mollusc', 'other')),
            risk TEXT NOT NULL DEFAULT 'medium'
                CHECK (risk IN ('low', 'medium', 'high')),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE pest_zones (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            exhibit_code TEXT REFERENCES exhibits (code),
            sensitivity TEXT NOT NULL
                CHECK (sensitivity IN ('animal-area', 'food-area',
                                       'public', 'back-of-house',
                                       'plant-room')),
            location TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'closed')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX pest_zones_exhibit_idx
            ON pest_zones (exhibit_code, status);

        CREATE TABLE pest_monitors (
            code TEXT PRIMARY KEY,
            zone_code TEXT NOT NULL REFERENCES pest_zones (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('snap-trap', 'live-trap', 'glue-board',
                                'bait-station', 'pheromone-trap',
                                'light-trap')),
            installed_on TEXT NOT NULL,
            check_interval_days INTEGER NOT NULL DEFAULT 14
                CHECK (check_interval_days BETWEEN 1 AND 90),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'removed')),
            removed_on TEXT,
            removal_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'removed'
                   OR (removed_on IS NOT NULL AND removal_reason != ''))
        );
        CREATE INDEX pest_monitors_zone_idx
            ON pest_monitors (zone_code, status);

        CREATE TABLE pest_inspections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            monitor_code TEXT NOT NULL REFERENCES pest_monitors (code),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            inspected_on TEXT NOT NULL,
            result TEXT NOT NULL
                CHECK (result IN ('clear', 'catch', 'activity',
                                  'damaged', 'missing')),
            catch_count INTEGER NOT NULL DEFAULT 0
                CHECK (catch_count >= 0),
            pest_code TEXT REFERENCES pest_profiles (code),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (result != 'catch'
                   OR (catch_count >= 1 AND pest_code IS NOT NULL)),
            CHECK (result = 'catch' OR catch_count = 0)
        );
        CREATE INDEX pest_inspections_monitor_idx
            ON pest_inspections (monitor_code, inspected_on);

        CREATE TABLE pest_sightings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            zone_code TEXT NOT NULL REFERENCES pest_zones (code),
            pest_code TEXT REFERENCES pest_profiles (code),
            reported_by TEXT NOT NULL REFERENCES keepers (code),
            reported_on TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'medium'
                CHECK (severity IN ('low', 'medium', 'high', 'critical')),
            description TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'actioned', 'closed')),
            closed_by TEXT REFERENCES keepers (code),
            closed_on TEXT,
            resolution TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'closed'
                   OR (closed_by IS NOT NULL AND closed_on IS NOT NULL
                       AND resolution != ''))
        );
        CREATE INDEX pest_sightings_zone_idx
            ON pest_sightings (zone_code, status);

        CREATE TABLE pest_treatments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            zone_code TEXT NOT NULL REFERENCES pest_zones (code),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            treated_on TEXT NOT NULL,
            method TEXT NOT NULL
                CHECK (method IN ('baiting', 'spraying', 'fumigation',
                                  'proofing', 'trapping', 'sanitation')),
            chemical_code TEXT REFERENCES chemicals (code),
            sighting_id INTEGER REFERENCES pest_sightings (id),
            area_closed INTEGER NOT NULL DEFAULT 0
                CHECK (area_closed IN (0, 1)),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (method NOT IN ('spraying', 'fumigation')
                   OR chemical_code IS NOT NULL),
            CHECK (method IN ('baiting', 'spraying', 'fumigation')
                   OR chemical_code IS NULL)
        );
        CREATE INDEX pest_treatments_zone_idx
            ON pest_treatments (zone_code, treated_on);
        """,
    )
)

MIGRATIONS.append(
    (
        40,
        """
        CREATE TABLE waste_streams (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL
                CHECK (category IN ('general', 'recycling', 'compost',
                                    'food', 'hazardous', 'clinical',
                                    'e-waste', 'scrap-metal')),
            contamination_limit_percent REAL NOT NULL DEFAULT 10
                CHECK (contamination_limit_percent BETWEEN 0 AND 100),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE waste_contractors (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            licence_ref TEXT NOT NULL DEFAULT '',
            licence_expires_on TEXT,
            licensed_hazardous INTEGER NOT NULL DEFAULT 0
                CHECK (licensed_hazardous IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (licensed_hazardous = 0
                   OR (licence_ref != ''
                       AND licence_expires_on IS NOT NULL))
        );

        CREATE TABLE waste_bins (
            code TEXT PRIMARY KEY,
            stream_code TEXT NOT NULL REFERENCES waste_streams (code),
            exhibit_code TEXT REFERENCES exhibits (code),
            location TEXT NOT NULL,
            capacity_kg REAL NOT NULL CHECK (capacity_kg > 0),
            installed_on TEXT NOT NULL,
            collection_interval_days INTEGER NOT NULL DEFAULT 7
                CHECK (collection_interval_days BETWEEN 1 AND 31),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'removed')),
            removed_on TEXT,
            removal_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'removed'
                   OR (removed_on IS NOT NULL AND removal_reason != ''))
        );
        CREATE INDEX waste_bins_stream_idx
            ON waste_bins (stream_code, status);

        CREATE TABLE waste_collections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bin_code TEXT NOT NULL REFERENCES waste_bins (code),
            contractor_code TEXT NOT NULL
                REFERENCES waste_contractors (code),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            collected_on TEXT NOT NULL,
            weight_kg REAL NOT NULL CHECK (weight_kg > 0),
            contamination_percent REAL NOT NULL DEFAULT 0
                CHECK (contamination_percent BETWEEN 0 AND 100),
            outcome TEXT NOT NULL DEFAULT 'accepted'
                CHECK (outcome IN ('accepted', 'rejected')),
            rejection_reason TEXT NOT NULL DEFAULT '',
            manifest_ref TEXT NOT NULL DEFAULT '',
            cost_cents INTEGER
                CHECK (cost_cents IS NULL OR cost_cents >= 0),
            overfill_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (outcome != 'rejected' OR rejection_reason != ''),
            CHECK (outcome != 'accepted' OR rejection_reason = '')
        );
        CREATE INDEX waste_collections_bin_idx
            ON waste_collections (bin_code, collected_on);

        CREATE TABLE waste_goals (
            month TEXT PRIMARY KEY,
            diversion_target_percent REAL NOT NULL
                CHECK (diversion_target_percent BETWEEN 0 AND 100),
            set_by TEXT NOT NULL REFERENCES keepers (code),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """,
    )
)

MIGRATIONS.append(
    (
        41,
        """
        CREATE TABLE lab_analytes (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            unit TEXT NOT NULL,
            sample_kind TEXT NOT NULL
                CHECK (sample_kind IN ('blood', 'tissue', 'swab',
                                       'faecal', 'water', 'urine')),
            method TEXT NOT NULL DEFAULT '',
            turnaround_days INTEGER NOT NULL DEFAULT 3
                CHECK (turnaround_days BETWEEN 0 AND 90),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE lab_reference_ranges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            analyte_code TEXT NOT NULL REFERENCES lab_analytes (code),
            species_code TEXT NOT NULL REFERENCES species (code),
            life_stage TEXT NOT NULL DEFAULT 'any'
                CHECK (life_stage IN ('any', 'egg', 'larva', 'juvenile',
                                      'subadult', 'adult', 'senior')),
            low_value REAL NOT NULL,
            high_value REAL NOT NULL,
            critical_low REAL,
            critical_high REAL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (analyte_code, species_code, life_stage),
            CHECK (low_value < high_value),
            CHECK (critical_low IS NULL OR critical_low < low_value),
            CHECK (critical_high IS NULL OR critical_high > high_value)
        );
        CREATE INDEX lab_ranges_species_idx
            ON lab_reference_ranges (species_code, analyte_code);

        CREATE TABLE lab_orders (
            code TEXT PRIMARY KEY,
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            requested_by TEXT NOT NULL REFERENCES keepers (code),
            kind TEXT NOT NULL DEFAULT 'diagnostic'
                CHECK (kind IN ('diagnostic', 'screening', 'necropsy')),
            priority TEXT NOT NULL DEFAULT 'routine'
                CHECK (priority IN ('routine', 'urgent', 'stat')),
            reason TEXT NOT NULL,
            ordered_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'completed', 'cancelled')),
            completed_on TEXT,
            cancelled_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (due_on >= ordered_on),
            CHECK (status != 'completed' OR completed_on IS NOT NULL),
            CHECK (status != 'cancelled' OR cancelled_reason != '')
        );
        CREATE INDEX lab_orders_specimen_idx
            ON lab_orders (specimen_code, status);
        CREATE INDEX lab_orders_due_idx ON lab_orders (status, due_on);

        CREATE TABLE lab_samples (
            code TEXT PRIMARY KEY,
            order_code TEXT NOT NULL REFERENCES lab_orders (code),
            analyte_code TEXT NOT NULL REFERENCES lab_analytes (code),
            sample_kind TEXT NOT NULL
                CHECK (sample_kind IN ('blood', 'tissue', 'swab',
                                       'faecal', 'water', 'urine')),
            collected_by TEXT NOT NULL REFERENCES keepers (code),
            collected_on TEXT NOT NULL,
            volume_ml REAL CHECK (volume_ml IS NULL OR volume_ml > 0),
            status TEXT NOT NULL DEFAULT 'collected'
                CHECK (status IN ('collected', 'received', 'in_analysis',
                                  'reported', 'rejected', 'cancelled')),
            received_on TEXT,
            received_by TEXT REFERENCES keepers (code),
            analysis_started_on TEXT,
            analysis_by TEXT REFERENCES keepers (code),
            reported_on TEXT,
            rejected_on TEXT,
            rejected_by TEXT REFERENCES keepers (code),
            rejection_reason TEXT NOT NULL DEFAULT '',
            recollect_of TEXT UNIQUE REFERENCES lab_samples (code),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'rejected'
                   OR (rejected_on IS NOT NULL
                       AND rejected_by IS NOT NULL
                       AND rejection_reason != '')),
            CHECK (status != 'reported' OR reported_on IS NOT NULL),
            CHECK (recollect_of IS NULL OR recollect_of != code)
        );
        CREATE INDEX lab_samples_order_idx
            ON lab_samples (order_code, status);
        CREATE INDEX lab_samples_analyte_idx
            ON lab_samples (analyte_code, status);

        CREATE TABLE lab_custody_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sample_code TEXT NOT NULL REFERENCES lab_samples (code),
            event TEXT NOT NULL
                CHECK (event IN ('collected', 'received',
                                 'analysis-started', 'reported',
                                 'rejected', 'cancelled')),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            event_on TEXT NOT NULL,
            location TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX lab_custody_sample_idx
            ON lab_custody_events (sample_code, event_on, id);

        CREATE TABLE lab_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sample_code TEXT NOT NULL UNIQUE
                REFERENCES lab_samples (code),
            value REAL NOT NULL,
            flag TEXT NOT NULL
                CHECK (flag IN ('low', 'normal', 'high', 'critical-low',
                                'critical-high', 'no-range')),
            reference_low REAL,
            reference_high REAL,
            reported_by TEXT NOT NULL REFERENCES keepers (code),
            reported_on TEXT NOT NULL,
            acknowledged_by TEXT REFERENCES keepers (code),
            acknowledged_on TEXT,
            acknowledgement_notes TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK ((acknowledged_by IS NULL)
                   = (acknowledged_on IS NULL)),
            CHECK (acknowledged_by IS NULL
                   OR acknowledged_by != reported_by),
            CHECK (flag NOT IN ('critical-low', 'critical-high')
                   OR reference_low IS NOT NULL
                   OR reference_high IS NOT NULL)
        );
        CREATE INDEX lab_results_flag_idx
            ON lab_results (flag, reported_on);
        """,
    )
)

MIGRATIONS.append(
    (
        42,
        """
        CREATE TABLE dive_cylinders (
            code TEXT PRIMARY KEY,
            size_litres REAL NOT NULL CHECK (size_litres > 0),
            last_visual_on TEXT NOT NULL,
            last_hydro_on TEXT NOT NULL,
            visual_interval_days INTEGER NOT NULL DEFAULT 365
                CHECK (visual_interval_days BETWEEN 30 AND 730),
            hydro_interval_days INTEGER NOT NULL DEFAULT 1825
                CHECK (hydro_interval_days BETWEEN 365 AND 3650),
            status TEXT NOT NULL DEFAULT 'available'
                CHECK (status IN ('available', 'quarantined',
                                  'retired')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE dive_plans (
            code TEXT PRIMARY KEY,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            purpose TEXT NOT NULL
                CHECK (purpose IN ('cleaning', 'inspection', 'feeding',
                                   'repair', 'survey', 'animal-care')),
            planned_on TEXT NOT NULL,
            start_minute INTEGER NOT NULL
                CHECK (start_minute BETWEEN 0 AND 1439),
            planned_duration_minutes INTEGER NOT NULL DEFAULT 45
                CHECK (planned_duration_minutes BETWEEN 5 AND 240),
            max_depth_m REAL NOT NULL DEFAULT 6
                CHECK (max_depth_m > 0 AND max_depth_m <= 40),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'approved', 'in_water',
                                  'completed', 'aborted', 'cancelled')),
            approved_by TEXT REFERENCES keepers (code),
            approved_on TEXT,
            entered_minute INTEGER
                CHECK (entered_minute IS NULL
                       OR entered_minute BETWEEN 0 AND 1439),
            actual_duration_minutes INTEGER
                CHECK (actual_duration_minutes IS NULL
                       OR actual_duration_minutes > 0),
            findings TEXT NOT NULL DEFAULT '',
            visibility_m REAL
                CHECK (visibility_m IS NULL OR visibility_m >= 0),
            water_temp_c REAL,
            abort_reason TEXT NOT NULL DEFAULT '',
            incident_code TEXT REFERENCES incidents (code),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status NOT IN ('approved', 'in_water', 'completed')
                   OR approved_by IS NOT NULL),
            CHECK (status != 'completed'
                   OR actual_duration_minutes IS NOT NULL),
            CHECK (status NOT IN ('aborted', 'cancelled')
                   OR abort_reason != '')
        );
        CREATE INDEX dive_plans_tank_idx
            ON dive_plans (tank_code, planned_on, status);
        CREATE INDEX dive_plans_date_idx
            ON dive_plans (planned_on, status);

        CREATE TABLE dive_team_members (
            plan_code TEXT NOT NULL REFERENCES dive_plans (code),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            role TEXT NOT NULL
                CHECK (role IN ('diver', 'buddy', 'supervisor',
                                'standby')),
            created_at TEXT NOT NULL,
            PRIMARY KEY (plan_code, keeper_code)
        );
        CREATE INDEX dive_team_keeper_idx
            ON dive_team_members (keeper_code, plan_code);

        CREATE TABLE dive_checks (
            plan_code TEXT NOT NULL REFERENCES dive_plans (code),
            item TEXT NOT NULL
                CHECK (item IN ('buddy-check', 'gas-analysis',
                                'weights-and-buoyancy',
                                'exposure-protection', 'communications',
                                'emergency-oxygen', 'surface-cover',
                                'animal-count')),
            checked_by TEXT NOT NULL REFERENCES keepers (code),
            checked_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            PRIMARY KEY (plan_code, item)
        );

        CREATE TABLE dive_cylinder_use (
            plan_code TEXT NOT NULL REFERENCES dive_plans (code),
            cylinder_code TEXT NOT NULL
                REFERENCES dive_cylinders (code),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            start_bar REAL NOT NULL CHECK (start_bar > 0),
            end_bar REAL CHECK (end_bar IS NULL OR end_bar >= 0),
            created_at TEXT NOT NULL,
            PRIMARY KEY (plan_code, keeper_code),
            UNIQUE (plan_code, cylinder_code),
            CHECK (end_bar IS NULL OR end_bar <= start_bar)
        );
        CREATE INDEX dive_cylinder_use_cylinder_idx
            ON dive_cylinder_use (cylinder_code, plan_code);
        """,
    )
)

MIGRATIONS.append(
    (
        43,
        """
        CREATE TABLE enrichment_approvals (
            item_code TEXT NOT NULL REFERENCES enrichment_items (code),
            species_code TEXT NOT NULL REFERENCES species (code),
            status TEXT NOT NULL DEFAULT 'approved'
                CHECK (status IN ('approved', 'suspended')),
            approved_by TEXT NOT NULL REFERENCES keepers (code),
            approved_on TEXT NOT NULL,
            conditions TEXT NOT NULL DEFAULT '',
            suspended_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (item_code, species_code),
            CHECK (status != 'suspended' OR suspended_reason != '')
        );
        CREATE INDEX enrichment_approvals_species_idx
            ON enrichment_approvals (species_code, status);

        CREATE TABLE enrichment_plans (
            code TEXT PRIMARY KEY,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            name TEXT NOT NULL,
            variety_window_days INTEGER NOT NULL DEFAULT 7
                CHECK (variety_window_days BETWEEN 1 AND 90),
            min_kinds INTEGER NOT NULL DEFAULT 3
                CHECK (min_kinds BETWEEN 1 AND 8),
            min_avg_engagement REAL NOT NULL DEFAULT 2.5
                CHECK (min_avg_engagement BETWEEN 0 AND 5),
            starts_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'paused', 'retired')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX enrichment_plans_tank_idx
            ON enrichment_plans (tank_code, status);

        CREATE TABLE enrichment_slots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_code TEXT NOT NULL REFERENCES enrichment_plans (code),
            item_code TEXT NOT NULL REFERENCES enrichment_items (code),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            scheduled_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'done', 'skipped',
                                  'cancelled')),
            session_id INTEGER REFERENCES enrichment_sessions (id),
            completed_on TEXT,
            skip_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'done' OR session_id IS NOT NULL),
            CHECK (status NOT IN ('skipped', 'cancelled')
                   OR skip_reason != '')
        );
        CREATE INDEX enrichment_slots_plan_idx
            ON enrichment_slots (plan_code, scheduled_on, status);
        CREATE INDEX enrichment_slots_item_idx
            ON enrichment_slots (item_code, scheduled_on);

        CREATE TABLE enrichment_item_states (
            item_code TEXT PRIMARY KEY
                REFERENCES enrichment_items (code),
            state TEXT NOT NULL DEFAULT 'available'
                CHECK (state IN ('available', 'needs-cleaning',
                                 'in-repair', 'quarantined')),
            since_on TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            updated_by TEXT NOT NULL REFERENCES keepers (code),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE enrichment_care (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_code TEXT NOT NULL REFERENCES enrichment_items (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('use', 'cleaning', 'repair-flag',
                                'repair-done', 'quarantine', 'release')),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            care_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX enrichment_care_item_idx
            ON enrichment_care (item_code, care_on, id);
        """,
    )
)

MIGRATIONS.append(
    (
        44,
        """
        CREATE TABLE habitat_features (
            code TEXT PRIMARY KEY,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('rockwork', 'substrate-bed', 'planting',
                                'macroalgae-bed', 'hide-refuge',
                                'branching-structure',
                                'coral-structure')),
            material TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'active', 'quarantined',
                                  'removed')),
            planned_on TEXT NOT NULL,
            installed_on TEXT,
            removed_on TEXT,
            footprint_m2 REAL NOT NULL CHECK (footprint_m2 > 0),
            coverage_percent REAL NOT NULL
                CHECK (coverage_percent > 0
                       AND coverage_percent <= 100),
            inspection_interval_days INTEGER NOT NULL DEFAULT 30
                CHECK (inspection_interval_days BETWEEN 7 AND 365),
            next_inspection_on TEXT,
            flagged INTEGER NOT NULL DEFAULT 0
                CHECK (flagged IN (0, 1)),
            flag_reason TEXT NOT NULL DEFAULT '',
            status_changed_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (flagged = 0 OR flag_reason != ''),
            CHECK ((status = 'planned' AND installed_on IS NULL
                    AND removed_on IS NULL
                    AND next_inspection_on IS NULL)
                   OR (status IN ('active', 'quarantined')
                       AND installed_on IS NOT NULL
                       AND removed_on IS NULL
                       AND next_inspection_on IS NOT NULL)
                   OR (status = 'removed' AND installed_on IS NOT NULL
                       AND removed_on IS NOT NULL
                       AND next_inspection_on IS NULL)),
            CHECK (installed_on IS NULL OR installed_on >= planned_on),
            CHECK (removed_on IS NULL OR removed_on >= installed_on)
        );
        CREATE INDEX habitat_features_tank_idx
            ON habitat_features (tank_code, status);
        CREATE INDEX habitat_features_due_idx
            ON habitat_features (status, next_inspection_on);

        CREATE TABLE habitat_inspections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            feature_code TEXT NOT NULL
                REFERENCES habitat_features (code),
            inspected_on TEXT NOT NULL,
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            cover_percent REAL NOT NULL
                CHECK (cover_percent BETWEEN 0 AND 100),
            algae_percent REAL NOT NULL
                CHECK (algae_percent BETWEEN 0 AND 100),
            stability_score REAL NOT NULL
                CHECK (stability_score BETWEEN 0 AND 5),
            condition_score REAL NOT NULL
                CHECK (condition_score BETWEEN 0 AND 5),
            action_required TEXT NOT NULL DEFAULT 'none'
                CHECK (action_required IN ('none', 'monitor', 'prune',
                                           'repair', 'rescape',
                                           'remove')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX habitat_inspections_feature_idx
            ON habitat_inspections (feature_code, inspected_on, id);

        CREATE TABLE habitat_work (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            feature_code TEXT NOT NULL
                REFERENCES habitat_features (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('prune', 'gravel-vacuum', 'rescape',
                                'repair', 'remove')),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'done', 'cancelled')),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            scheduled_on TEXT NOT NULL,
            completed_on TEXT,
            completed_by TEXT REFERENCES keepers (code),
            cancel_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((status = 'done' AND completed_on IS NOT NULL
                    AND completed_by IS NOT NULL)
                   OR (status != 'done' AND completed_on IS NULL)),
            CHECK (status != 'cancelled' OR cancel_reason != ''),
            CHECK (completed_on IS NULL
                   OR completed_on >= scheduled_on)
        );
        CREATE INDEX habitat_work_feature_idx
            ON habitat_work (feature_code, status, scheduled_on);
        """,
    )
)

MIGRATIONS.append(
    (
        45,
        """
        CREATE TABLE education_programmes (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            audience TEXT NOT NULL
                CHECK (audience IN ('school', 'family', 'adult',
                                    'accessibility-group')),
            age_min INTEGER NOT NULL CHECK (age_min BETWEEN 0 AND 120),
            age_max INTEGER NOT NULL CHECK (age_max BETWEEN 0 AND 120),
            capacity INTEGER NOT NULL CHECK (capacity BETWEEN 1 AND 500),
            duration_minutes INTEGER NOT NULL
                CHECK (duration_minutes BETWEEN 15 AND 480),
            fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (fee_cents >= 0),
            max_children_per_adult INTEGER NOT NULL DEFAULT 8
                CHECK (max_children_per_adult BETWEEN 1 AND 30),
            learning_outcomes TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'paused', 'retired')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (age_min <= age_max),
            CHECK (audience != 'adult' OR age_min >= 18),
            CHECK (audience != 'school' OR age_max <= 19)
        );

        CREATE TABLE education_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            programme_code TEXT NOT NULL
                REFERENCES education_programmes (code),
            exhibit_code TEXT NOT NULL REFERENCES exhibits (code),
            tank_code TEXT REFERENCES tanks (code),
            educator_code TEXT REFERENCES keepers (code),
            safeguarding_lead_code TEXT REFERENCES keepers (code),
            session_on TEXT NOT NULL,
            start_minute INTEGER NOT NULL
                CHECK (start_minute BETWEEN 0 AND 1439),
            duration_minutes INTEGER NOT NULL
                CHECK (duration_minutes BETWEEN 15 AND 480),
            capacity INTEGER NOT NULL CHECK (capacity BETWEEN 1 AND 500),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'checked-in', 'completed',
                                  'cancelled')),
            checked_in_on TEXT,
            completed_on TEXT,
            attendance_children INTEGER
                CHECK (attendance_children IS NULL
                       OR attendance_children >= 0),
            attendance_adults INTEGER
                CHECK (attendance_adults IS NULL
                       OR attendance_adults >= 0),
            cancel_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (start_minute + duration_minutes <= 1440),
            CHECK (educator_code IS NULL
                   OR safeguarding_lead_code IS NULL
                   OR educator_code != safeguarding_lead_code),
            CHECK (status != 'completed'
                   OR (completed_on IS NOT NULL
                       AND attendance_children IS NOT NULL
                       AND attendance_adults IS NOT NULL
                       AND educator_code IS NOT NULL)),
            CHECK (status != 'cancelled' OR cancel_reason != '')
        );
        CREATE INDEX education_sessions_programme_idx
            ON education_sessions (programme_code, session_on, status);
        CREATE INDEX education_sessions_educator_idx
            ON education_sessions (educator_code, session_on, status);
        CREATE INDEX education_sessions_day_idx
            ON education_sessions (session_on, status);

        CREATE TABLE education_bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL
                REFERENCES education_sessions (id),
            group_name TEXT NOT NULL,
            contact_email TEXT NOT NULL DEFAULT '',
            children INTEGER NOT NULL DEFAULT 0 CHECK (children >= 0),
            adults INTEGER NOT NULL DEFAULT 0 CHECK (adults >= 0),
            youngest_age INTEGER
                CHECK (youngest_age IS NULL
                       OR youngest_age BETWEEN 0 AND 17),
            oldest_age INTEGER
                CHECK (oldest_age IS NULL
                       OR oldest_age BETWEEN 0 AND 17),
            status TEXT NOT NULL DEFAULT 'booked'
                CHECK (status IN ('booked', 'waitlisted', 'checked-in',
                                  'completed', 'cancelled', 'no-show')),
            fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (fee_cents >= 0),
            booked_on TEXT NOT NULL,
            attended_children INTEGER
                CHECK (attended_children IS NULL
                       OR attended_children >= 0),
            attended_adults INTEGER
                CHECK (attended_adults IS NULL OR attended_adults >= 0),
            cancel_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (children + adults >= 1),
            CHECK ((youngest_age IS NULL) = (oldest_age IS NULL)),
            CHECK (youngest_age IS NULL OR youngest_age <= oldest_age),
            CHECK (children = 0 OR youngest_age IS NOT NULL),
            CHECK (attended_children IS NULL
                   OR attended_children <= children),
            CHECK (attended_adults IS NULL OR attended_adults <= adults),
            CHECK (status != 'cancelled' OR cancel_reason != '')
        );
        CREATE INDEX education_bookings_session_idx
            ON education_bookings (session_id, status, id);

        CREATE TABLE education_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL
                REFERENCES education_sessions (id),
            score INTEGER NOT NULL CHECK (score BETWEEN 1 AND 5),
            comment TEXT NOT NULL DEFAULT '',
            recorded_on TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX education_feedback_session_idx
            ON education_feedback (session_id, recorded_on);
        """,
    )
)

MIGRATIONS.append(
    (
        46,
        """
        CREATE TABLE feedback_cases (
            code TEXT PRIMARY KEY,
            channel TEXT NOT NULL
                CHECK (channel IN ('in-person', 'email', 'phone',
                                   'online', 'social', 'survey')),
            category TEXT NOT NULL
                CHECK (category IN ('exhibit', 'animals', 'staff',
                                    'accessibility', 'safety',
                                    'cleanliness', 'value', 'other')),
            exhibit_code TEXT REFERENCES exhibits (code),
            event_code TEXT REFERENCES events (code),
            visit_on TEXT NOT NULL,
            reported_on TEXT NOT NULL,
            rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
            summary TEXT NOT NULL,
            contact_name TEXT NOT NULL DEFAULT '',
            contact_email TEXT NOT NULL DEFAULT '',
            priority TEXT NOT NULL
                CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
            status TEXT NOT NULL DEFAULT 'new'
                CHECK (status IN ('new', 'triaged', 'in-progress',
                                  'resolved', 'closed')),
            assignee_code TEXT REFERENCES keepers (code),
            sla_due_on TEXT NOT NULL,
            first_response_on TEXT,
            resolved_on TEXT,
            closed_on TEXT,
            reopened_count INTEGER NOT NULL DEFAULT 0
                CHECK (reopened_count >= 0),
            last_reopened_on TEXT,
            escalated INTEGER NOT NULL DEFAULT 0
                CHECK (escalated IN (0, 1)),
            safety_incident_code TEXT REFERENCES incidents (code),
            safety_reference TEXT NOT NULL DEFAULT '',
            compensation_kind TEXT
                CHECK (compensation_kind IS NULL
                       OR compensation_kind IN ('refund', 'voucher')),
            compensation_cents INTEGER NOT NULL DEFAULT 0
                CHECK (compensation_cents BETWEEN 0 AND 20000),
            compensation_approved_by TEXT REFERENCES keepers (code),
            resolution_note TEXT NOT NULL DEFAULT '',
            status_changed_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (reported_on >= visit_on),
            CHECK (status NOT IN ('triaged', 'in-progress', 'resolved',
                                  'closed')
                   OR assignee_code IS NOT NULL),
            CHECK (status NOT IN ('resolved', 'closed')
                   OR (resolved_on IS NOT NULL
                       AND resolution_note != '')),
            CHECK (status != 'closed' OR closed_on IS NOT NULL),
            CHECK ((compensation_kind IS NULL
                    AND compensation_cents = 0)
                   OR (compensation_kind IS NOT NULL
                       AND compensation_cents > 0)),
            CHECK (compensation_cents <= 5000
                   OR compensation_approved_by IS NOT NULL),
            CHECK (compensation_approved_by IS NULL
                   OR compensation_approved_by != assignee_code),
            CHECK (category != 'safety' OR status != 'closed'
                   OR safety_incident_code IS NOT NULL
                   OR safety_reference != '')
        );
        CREATE INDEX feedback_cases_status_idx
            ON feedback_cases (status, priority, sla_due_on);
        CREATE INDEX feedback_cases_exhibit_idx
            ON feedback_cases (exhibit_code, category, reported_on);
        CREATE INDEX feedback_cases_assignee_idx
            ON feedback_cases (assignee_code, status);

        CREATE TABLE feedback_responses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_code TEXT NOT NULL REFERENCES feedback_cases (code),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('acknowledgement', 'update', 'apology',
                                'resolution')),
            body TEXT NOT NULL,
            responded_on TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX feedback_responses_case_idx
            ON feedback_responses (case_code, responded_on, id);

        CREATE TABLE feedback_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_code TEXT NOT NULL REFERENCES feedback_cases (code),
            from_status TEXT NOT NULL DEFAULT '',
            to_status TEXT NOT NULL,
            keeper_code TEXT REFERENCES keepers (code),
            reason TEXT NOT NULL DEFAULT '',
            on_date TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX feedback_events_case_idx
            ON feedback_events (case_code, id);
        """,
    )
)

MIGRATIONS.append(
    (
        47,
        """
        CREATE TABLE hire_spaces (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('gallery', 'theatre', 'classroom',
                                'terrace', 'atrium', 'whole-aquarium')),
            exhibit_code TEXT REFERENCES exhibits (code),
            standing_capacity INTEGER NOT NULL
                CHECK (standing_capacity >= 1),
            seated_capacity INTEGER NOT NULL
                CHECK (seated_capacity >= 1
                       AND seated_capacity <= standing_capacity),
            hourly_rate_cents INTEGER NOT NULL
                CHECK (hourly_rate_cents >= 1),
            min_minutes INTEGER NOT NULL DEFAULT 120
                CHECK (min_minutes BETWEEN 30 AND 720),
            setup_minutes INTEGER NOT NULL DEFAULT 60
                CHECK (setup_minutes BETWEEN 0 AND 240),
            teardown_minutes INTEGER NOT NULL DEFAULT 60
                CHECK (teardown_minutes BETWEEN 0 AND 240),
            after_hours_allowed INTEGER NOT NULL DEFAULT 0
                CHECK (after_hours_allowed IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE hire_bookings (
            code TEXT PRIMARY KEY,
            space_code TEXT NOT NULL REFERENCES hire_spaces (code),
            client_name TEXT NOT NULL,
            client_kind TEXT NOT NULL
                CHECK (client_kind IN ('corporate', 'private', 'charity',
                                       'member', 'school')),
            charity_number TEXT NOT NULL DEFAULT '',
            contact_email TEXT NOT NULL DEFAULT '',
            event_on TEXT NOT NULL,
            start_minutes INTEGER NOT NULL
                CHECK (start_minutes BETWEEN 0 AND 1439),
            end_minutes INTEGER NOT NULL
                CHECK (end_minutes BETWEEN 1 AND 1440
                       AND end_minutes > start_minutes),
            layout TEXT NOT NULL DEFAULT 'standing'
                CHECK (layout IN ('standing', 'seated', 'theatre')),
            guests INTEGER NOT NULL CHECK (guests >= 1),
            status TEXT NOT NULL DEFAULT 'enquiry'
                CHECK (status IN ('enquiry', 'provisional', 'confirmed',
                                  'completed', 'cancelled', 'no-show')),
            hold_expires_on TEXT,
            hire_fee_cents INTEGER NOT NULL CHECK (hire_fee_cents >= 0),
            discount_cents INTEGER NOT NULL DEFAULT 0
                CHECK (discount_cents >= 0
                       AND discount_cents <= hire_fee_cents),
            addons_cents INTEGER NOT NULL DEFAULT 0
                CHECK (addons_cents >= 0),
            total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
            deposit_due_cents INTEGER NOT NULL
                CHECK (deposit_due_cents >= 0),
            deposit_paid_cents INTEGER NOT NULL DEFAULT 0
                CHECK (deposit_paid_cents >= 0),
            balance_paid_cents INTEGER NOT NULL DEFAULT 0
                CHECK (balance_paid_cents >= 0),
            cancellation_charge_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cancellation_charge_cents >= 0),
            refund_cents INTEGER NOT NULL DEFAULT 0
                CHECK (refund_cents >= 0),
            duty_manager_code TEXT REFERENCES keepers (code),
            actual_guests INTEGER CHECK (actual_guests IS NULL
                                         OR actual_guests >= 0),
            completed_on TEXT,
            cancelled_on TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (total_cents
                   = hire_fee_cents - discount_cents + addons_cents),
            CHECK (deposit_due_cents = (total_cents + 3) / 4),
            CHECK (deposit_paid_cents + balance_paid_cents
                   <= total_cents),
            CHECK (refund_cents
                   <= deposit_paid_cents + balance_paid_cents),
            CHECK (client_kind != 'charity' OR charity_number != ''),
            CHECK (status != 'provisional' OR hold_expires_on IS NOT NULL),
            CHECK (status NOT IN ('confirmed', 'completed', 'no-show')
                   OR deposit_paid_cents >= deposit_due_cents),
            CHECK (status != 'completed'
                   OR (actual_guests IS NOT NULL
                       AND completed_on IS NOT NULL
                       AND deposit_paid_cents + balance_paid_cents
                           >= total_cents)),
            CHECK (status NOT IN ('cancelled', 'no-show')
                   OR cancelled_on IS NOT NULL)
        );
        CREATE INDEX hire_bookings_space_idx
            ON hire_bookings (space_code, event_on, start_minutes);
        CREATE INDEX hire_bookings_status_idx
            ON hire_bookings (status, event_on);

        CREATE TABLE hire_addons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            booking_code TEXT NOT NULL REFERENCES hire_bookings (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('catering', 'encounter', 'tour', 'av',
                                'cleaning', 'security')),
            description TEXT NOT NULL DEFAULT '',
            quantity INTEGER NOT NULL CHECK (quantity >= 1),
            unit_cents INTEGER NOT NULL CHECK (unit_cents >= 0),
            total_cents INTEGER NOT NULL
                CHECK (total_cents = quantity * unit_cents),
            keeper_code TEXT REFERENCES keepers (code),
            created_at TEXT NOT NULL,
            CHECK (kind NOT IN ('encounter', 'tour')
                   OR keeper_code IS NOT NULL),
            CHECK (kind != 'encounter' OR quantity <= 20),
            CHECK (kind IN ('catering', 'encounter', 'tour')
                   OR quantity = 1)
        );
        CREATE INDEX hire_addons_booking_idx
            ON hire_addons (booking_code, id);
        """,
    )
)

MIGRATIONS.append(
    (
        48,
        """
        CREATE TABLE media_requests (
            code TEXT PRIMARY KEY,
            outlet TEXT NOT NULL,
            contact_name TEXT NOT NULL DEFAULT '',
            contact_email TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL
                CHECK (kind IN ('news', 'documentary', 'commercial',
                                'social', 'educational', 'photography')),
            purpose TEXT NOT NULL,
            requested_on TEXT NOT NULL,
            shoot_on TEXT NOT NULL CHECK (shoot_on >= requested_on),
            start_minutes INTEGER NOT NULL
                CHECK (start_minutes BETWEEN 0 AND 1439),
            end_minutes INTEGER NOT NULL
                CHECK (end_minutes BETWEEN 1 AND 1440
                       AND end_minutes > start_minutes),
            crew_size INTEGER NOT NULL CHECK (crew_size BETWEEN 1 AND 100),
            exhibit_code TEXT REFERENCES exhibits (code),
            tank_code TEXT REFERENCES tanks (code),
            flash INTEGER NOT NULL DEFAULT 0 CHECK (flash IN (0, 1)),
            night_work INTEGER NOT NULL DEFAULT 0
                CHECK (night_work IN (0, 1)),
            animal_interaction INTEGER NOT NULL DEFAULT 0
                CHECK (animal_interaction IN (0, 1)),
            drone INTEGER NOT NULL DEFAULT 0 CHECK (drone IN (0, 1)),
            fee_cents INTEGER NOT NULL CHECK (fee_cents >= 0),
            fee_waived INTEGER NOT NULL DEFAULT 0
                CHECK (fee_waived IN (0, 1)),
            waiver_reason TEXT NOT NULL DEFAULT '',
            waiver_approved_by TEXT REFERENCES keepers (code),
            paid_cents INTEGER NOT NULL DEFAULT 0 CHECK (paid_cents >= 0),
            refund_cents INTEGER NOT NULL DEFAULT 0
                CHECK (refund_cents >= 0 AND refund_cents <= paid_cents),
            insurance_reference TEXT NOT NULL DEFAULT '',
            insurance_expiry_on TEXT,
            status TEXT NOT NULL DEFAULT 'requested'
                CHECK (status IN ('requested', 'under-review', 'approved',
                                  'declined', 'scheduled', 'completed',
                                  'cancelled')),
            reviewer_code TEXT REFERENCES keepers (code),
            escort_code TEXT REFERENCES keepers (code),
            welfare_approved_by TEXT REFERENCES keepers (code),
            welfare_approved_on TEXT,
            conditions TEXT NOT NULL DEFAULT '',
            decline_reason TEXT NOT NULL DEFAULT '',
            completed_on TEXT,
            cancelled_on TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            footage_due_on TEXT,
            footage_received_on TEXT,
            published_on TEXT,
            published_url TEXT NOT NULL DEFAULT '',
            status_changed_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((insurance_reference = ''
                    AND insurance_expiry_on IS NULL)
                   OR (insurance_reference != ''
                       AND insurance_expiry_on IS NOT NULL)),
            CHECK (fee_waived = 0
                   OR (kind IN ('news', 'educational', 'documentary')
                       AND waiver_reason != ''
                       AND waiver_approved_by IS NOT NULL)),
            CHECK (paid_cents <= fee_cents),
            CHECK (fee_waived = 0 OR paid_cents = 0),
            CHECK (status NOT IN ('approved', 'scheduled', 'completed')
                   OR escort_code IS NOT NULL),
            CHECK (status NOT IN ('approved', 'scheduled', 'completed')
                   OR (flash = 0 AND night_work = 0
                       AND animal_interaction = 0 AND drone = 0)
                   OR welfare_approved_by IS NOT NULL),
            CHECK (welfare_approved_by IS NULL
                   OR (welfare_approved_by != escort_code
                       AND (reviewer_code IS NULL
                            OR welfare_approved_by != reviewer_code))),
            CHECK (status != 'declined' OR decline_reason != ''),
            CHECK (status != 'completed' OR completed_on IS NOT NULL),
            CHECK (status != 'cancelled' OR cancelled_on IS NOT NULL),
            CHECK (footage_received_on IS NULL
                   OR footage_received_on >= shoot_on),
            CHECK (published_on IS NULL OR published_on >= shoot_on)
        );
        CREATE INDEX media_requests_status_idx
            ON media_requests (status, shoot_on);
        CREATE INDEX media_requests_exhibit_idx
            ON media_requests (exhibit_code, shoot_on, start_minutes);
        """,
    )
)

MIGRATIONS.append(
    (
        49,
        """
        CREATE TABLE insurance_policies (
            code TEXT PRIMARY KEY,
            insurer TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('public-liability', 'employer-liability',
                                 'property', 'livestock', 'equipment',
                                 'business-interruption', 'cyber')),
            policy_number TEXT NOT NULL,
            coverage_limit_cents INTEGER NOT NULL
                CHECK (coverage_limit_cents > 0),
            deductible_cents INTEGER NOT NULL DEFAULT 0
                CHECK (deductible_cents >= 0
                       AND deductible_cents < coverage_limit_cents),
            premium_cents INTEGER NOT NULL CHECK (premium_cents > 0),
            installment_count INTEGER NOT NULL DEFAULT 1
                CHECK (installment_count IN (1, 2, 4, 12)),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL CHECK (ends_on > starts_on),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'cancelled')),
            broker TEXT NOT NULL DEFAULT '',
            renews_code TEXT REFERENCES insurance_policies (code),
            cancelled_on TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            status_changed_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'cancelled'
                   OR (cancelled_on IS NOT NULL AND cancel_reason != '')),
            CHECK (renews_code IS NULL OR renews_code != code)
        );
        CREATE INDEX insurance_policies_kind_idx
            ON insurance_policies (kind, status, starts_on, ends_on);
        CREATE TABLE premium_installments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            policy_code TEXT NOT NULL
                REFERENCES insurance_policies (code),
            seq INTEGER NOT NULL CHECK (seq >= 1),
            due_on TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            paid_cents INTEGER NOT NULL DEFAULT 0
                CHECK (paid_cents >= 0 AND paid_cents <= amount_cents),
            paid_on TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (policy_code, seq),
            CHECK (paid_cents < amount_cents OR paid_on IS NOT NULL)
        );
        CREATE INDEX premium_installments_due_idx
            ON premium_installments (due_on, paid_cents);
        CREATE TABLE insurance_claims (
            code TEXT PRIMARY KEY,
            policy_code TEXT NOT NULL
                REFERENCES insurance_policies (code),
            incident_id INTEGER REFERENCES incidents (id),
            loss_kind TEXT NOT NULL
                CHECK (loss_kind IN ('visitor-injury', 'staff-injury',
                                      'property-damage', 'animal-loss',
                                      'equipment-damage',
                                      'business-interruption',
                                      'third-party', 'data-breach')),
            occurred_on TEXT NOT NULL,
            reported_on TEXT NOT NULL
                CHECK (reported_on >= occurred_on),
            description TEXT NOT NULL,
            claimed_cents INTEGER NOT NULL CHECK (claimed_cents > 0),
            approved_cents INTEGER
                CHECK (approved_cents IS NULL OR approved_cents >= 0),
            paid_cents INTEGER NOT NULL DEFAULT 0
                CHECK (paid_cents >= 0),
            status TEXT NOT NULL DEFAULT 'reported'
                CHECK (status IN ('reported', 'under-review', 'approved',
                                  'denied', 'settled', 'withdrawn')),
            handler_code TEXT REFERENCES keepers (code),
            approved_by TEXT REFERENCES keepers (code),
            adjuster TEXT NOT NULL DEFAULT '',
            late_report_reason TEXT NOT NULL DEFAULT '',
            denial_reason TEXT NOT NULL DEFAULT '',
            withdraw_reason TEXT NOT NULL DEFAULT '',
            settled_on TEXT,
            status_changed_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status NOT IN ('approved', 'settled')
                   OR (approved_cents IS NOT NULL
                       AND approved_by IS NOT NULL)),
            CHECK (status != 'denied' OR denial_reason != ''),
            CHECK (status != 'withdrawn' OR withdraw_reason != ''),
            CHECK (status != 'settled'
                   OR (settled_on IS NOT NULL
                       AND paid_cents = approved_cents)),
            CHECK (approved_cents IS NULL
                   OR paid_cents <= approved_cents),
            CHECK (handler_code IS NULL OR approved_by IS NULL
                   OR approved_by != handler_code)
        );
        CREATE INDEX insurance_claims_policy_idx
            ON insurance_claims (policy_code, status);
        CREATE INDEX insurance_claims_incident_idx
            ON insurance_claims (incident_id);
        """,
    )
)

MIGRATIONS.append(
    (
        50,
        """
        CREATE TABLE grants (
            code TEXT PRIMARY KEY,
            funder TEXT NOT NULL,
            title TEXT NOT NULL,
            purpose TEXT NOT NULL
                CHECK (purpose IN ('research', 'conservation',
                                   'education', 'capital',
                                   'operations')),
            requested_cents INTEGER NOT NULL
                CHECK (requested_cents > 0),
            awarded_cents INTEGER
                CHECK (awarded_cents IS NULL OR awarded_cents > 0),
            lead_code TEXT REFERENCES keepers (code),
            reference TEXT NOT NULL DEFAULT '',
            applied_on TEXT NOT NULL,
            starts_on TEXT,
            ends_on TEXT,
            match_percent INTEGER NOT NULL DEFAULT 0
                CHECK (match_percent BETWEEN 0 AND 200),
            report_interval_months INTEGER NOT NULL DEFAULT 6
                CHECK (report_interval_months BETWEEN 1 AND 24),
            returned_cents INTEGER NOT NULL DEFAULT 0
                CHECK (returned_cents >= 0),
            status TEXT NOT NULL DEFAULT 'applied'
                CHECK (status IN ('applied', 'awarded', 'active',
                                  'closed', 'declined', 'withdrawn')),
            decline_reason TEXT NOT NULL DEFAULT '',
            closed_on TEXT,
            status_changed_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (awarded_cents IS NULL
                   OR awarded_cents <= requested_cents),
            CHECK (ends_on IS NULL OR starts_on IS NULL
                   OR ends_on > starts_on),
            CHECK (status NOT IN ('awarded', 'active', 'closed')
                   OR (awarded_cents IS NOT NULL
                       AND starts_on IS NOT NULL
                       AND ends_on IS NOT NULL)),
            CHECK (status != 'closed' OR closed_on IS NOT NULL),
            CHECK (status NOT IN ('declined', 'withdrawn')
                   OR decline_reason != '')
        );
        CREATE INDEX grants_status_idx
            ON grants (status, purpose, applied_on);
        CREATE TABLE grant_milestones (
            grant_code TEXT NOT NULL REFERENCES grants (code),
            code TEXT NOT NULL,
            title TEXT NOT NULL,
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'complete', 'waived')),
            completed_on TEXT,
            evidence TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (grant_code, code),
            CHECK (status = 'pending'
                   OR (completed_on IS NOT NULL AND evidence != ''))
        );
        CREATE INDEX grant_milestones_due_idx
            ON grant_milestones (status, due_on);
        CREATE TABLE grant_tranches (
            grant_code TEXT NOT NULL REFERENCES grants (code),
            seq INTEGER NOT NULL CHECK (seq >= 1),
            due_on TEXT NOT NULL,
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            received_cents INTEGER NOT NULL DEFAULT 0
                CHECK (received_cents >= 0
                       AND received_cents <= amount_cents),
            received_on TEXT,
            milestone_code TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (grant_code, seq),
            FOREIGN KEY (grant_code, milestone_code)
                REFERENCES grant_milestones (grant_code, code),
            CHECK (received_cents < amount_cents
                   OR received_on IS NOT NULL)
        );
        CREATE TABLE grant_expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            grant_code TEXT NOT NULL REFERENCES grants (code),
            category TEXT NOT NULL
                CHECK (category IN ('staff', 'equipment', 'animals',
                                    'fieldwork', 'lab',
                                    'construction',
                                    'education-materials', 'travel',
                                    'overhead', 'other')),
            amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
            match_cents INTEGER NOT NULL DEFAULT 0
                CHECK (match_cents >= 0
                       AND match_cents <= amount_cents),
            spent_on TEXT NOT NULL,
            description TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX grant_expenses_grant_idx
            ON grant_expenses (grant_code, spent_on);
        CREATE TABLE grant_reports (
            grant_code TEXT NOT NULL REFERENCES grants (code),
            seq INTEGER NOT NULL CHECK (seq >= 1),
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'submitted', 'waived')),
            submitted_on TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (grant_code, seq),
            CHECK (status != 'submitted' OR submitted_on IS NOT NULL)
        );
        """,
    )
)

MIGRATIONS.append(
    (
        51,
        """
        CREATE TABLE rescue_cases (
            code TEXT PRIMARY KEY,
            kind TEXT NOT NULL
                CHECK (kind IN ('sea-turtle', 'seal', 'dolphin',
                                'whale', 'seabird', 'shark', 'ray',
                                'other')),
            species_code TEXT REFERENCES species (code),
            found_on TEXT NOT NULL,
            location TEXT NOT NULL,
            condition TEXT NOT NULL
                CHECK (condition IN ('critical', 'poor', 'fair',
                                     'good')),
            cause TEXT NOT NULL DEFAULT 'unknown'
                CHECK (cause IN ('entanglement', 'boat-strike',
                                 'ingestion', 'disease', 'injury',
                                 'orphaned', 'stranding', 'unknown')),
            description TEXT NOT NULL DEFAULT '',
            weight_kg REAL CHECK (weight_kg IS NULL OR weight_kg > 0),
            length_cm REAL CHECK (length_cm IS NULL OR length_cm > 0),
            reported_by TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'reported'
                CHECK (status IN ('reported', 'admitted', 'in-rehab',
                                  'release-ready', 'released',
                                  'transferred', 'non-releasable',
                                  'died', 'euthanised')),
            tank_code TEXT REFERENCES tanks (code),
            lead_code TEXT REFERENCES keepers (code),
            admitted_on TEXT,
            permit_reference TEXT NOT NULL DEFAULT '',
            release_approved_by TEXT REFERENCES keepers (code),
            release_site TEXT NOT NULL DEFAULT '',
            tag_reference TEXT NOT NULL DEFAULT '',
            satellite_tag TEXT NOT NULL DEFAULT '',
            destination TEXT NOT NULL DEFAULT '',
            outcome_reason TEXT NOT NULL DEFAULT '',
            necropsy_done INTEGER
                CHECK (necropsy_done IS NULL
                       OR necropsy_done IN (0, 1)),
            closed_on TEXT,
            status_changed_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (admitted_on IS NULL OR admitted_on >= found_on),
            CHECK (status = 'reported'
                   OR (tank_code IS NOT NULL
                       AND lead_code IS NOT NULL
                       AND admitted_on IS NOT NULL)
                   OR status IN ('died', 'euthanised')),
            CHECK (status NOT IN ('released', 'transferred',
                                  'non-releasable', 'died',
                                  'euthanised')
                   OR closed_on IS NOT NULL),
            CHECK (status != 'released' OR release_site != ''),
            CHECK (status != 'transferred' OR destination != ''),
            CHECK (release_approved_by IS NULL
                   OR lead_code IS NULL
                   OR release_approved_by != lead_code)
        );
        CREATE INDEX rescue_cases_status_idx
            ON rescue_cases (status, kind, found_on);
        CREATE INDEX rescue_cases_tank_idx
            ON rescue_cases (tank_code, status);
        CREATE TABLE rescue_assessments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_code TEXT NOT NULL REFERENCES rescue_cases (code),
            assessed_on TEXT NOT NULL,
            assessor_code TEXT NOT NULL REFERENCES keepers (code),
            body_condition INTEGER NOT NULL
                CHECK (body_condition BETWEEN 0 AND 5),
            mobility INTEGER NOT NULL
                CHECK (mobility BETWEEN 0 AND 5),
            feeding INTEGER NOT NULL
                CHECK (feeding BETWEEN 0 AND 5),
            behaviour INTEGER NOT NULL
                CHECK (behaviour BETWEEN 0 AND 5),
            total INTEGER NOT NULL CHECK (total BETWEEN 0 AND 20),
            weight_kg REAL CHECK (weight_kg IS NULL OR weight_kg > 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (total = body_condition + mobility + feeding
                   + behaviour)
        );
        CREATE INDEX rescue_assessments_case_idx
            ON rescue_assessments (case_code, assessed_on);
        CREATE TABLE rescue_sightings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_code TEXT NOT NULL REFERENCES rescue_cases (code),
            sighted_on TEXT NOT NULL,
            location TEXT NOT NULL,
            condition TEXT NOT NULL DEFAULT 'good'
                CHECK (condition IN ('critical', 'poor', 'fair',
                                     'good')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX rescue_sightings_case_idx
            ON rescue_sightings (case_code, sighted_on);
        """,
    )
)

MIGRATIONS.append(
    (
        52,
        """
        CREATE TABLE partnerships (
            code TEXT PRIMARY KEY,
            partner_name TEXT NOT NULL,
            partner_kind TEXT NOT NULL
                CHECK (partner_kind IN ('university',
                                        'conservation-ngo',
                                        'school-network',
                                        'sister-aquarium', 'company',
                                        'government', 'community',
                                        'other')),
            agreement_kind TEXT NOT NULL
                CHECK (agreement_kind IN ('research', 'conservation',
                                          'education',
                                          'animal-exchange',
                                          'sponsorship', 'services',
                                          'general')),
            title TEXT NOT NULL,
            our_contact_code TEXT REFERENCES keepers (code),
            their_contact TEXT NOT NULL DEFAULT '',
            exclusive INTEGER NOT NULL DEFAULT 0
                CHECK (exclusive IN (0, 1)),
            notice_days INTEGER NOT NULL DEFAULT 90
                CHECK (notice_days BETWEEN 0 AND 730),
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'active', 'suspended',
                                  'expired', 'terminated')),
            starts_on TEXT,
            ends_on TEXT,
            signed_by TEXT REFERENCES keepers (code),
            renews_code TEXT REFERENCES partnerships (code),
            status_reason TEXT NOT NULL DEFAULT '',
            status_changed_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (ends_on IS NULL OR starts_on IS NULL
                   OR ends_on > starts_on),
            CHECK (status = 'draft'
                   OR (starts_on IS NOT NULL AND ends_on IS NOT NULL
                       AND signed_by IS NOT NULL)),
            CHECK (renews_code IS NULL OR renews_code != code)
        );
        CREATE INDEX partnerships_status_idx
            ON partnerships (status, agreement_kind, ends_on);
        CREATE TABLE partnership_obligations (
            partnership_code TEXT NOT NULL
                REFERENCES partnerships (code),
            code TEXT NOT NULL,
            title TEXT NOT NULL,
            owner TEXT NOT NULL
                CHECK (owner IN ('us', 'them', 'joint')),
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'complete', 'waived')),
            completed_on TEXT,
            evidence TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (partnership_code, code),
            CHECK (status = 'pending'
                   OR (completed_on IS NOT NULL AND evidence != ''))
        );
        CREATE INDEX partnership_obligations_due_idx
            ON partnership_obligations (status, due_on);
        CREATE TABLE partnership_contributions (
            partnership_code TEXT NOT NULL
                REFERENCES partnerships (code),
            code TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('cash', 'in-kind')),
            pledged_cents INTEGER NOT NULL
                CHECK (pledged_cents > 0),
            received_cents INTEGER NOT NULL DEFAULT 0
                CHECK (received_cents >= 0
                       AND received_cents <= pledged_cents),
            due_on TEXT NOT NULL,
            received_on TEXT,
            description TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (partnership_code, code),
            CHECK (received_cents < pledged_cents
                   OR received_on IS NOT NULL)
        );
        CREATE TABLE partnership_reviews (
            partnership_code TEXT NOT NULL
                REFERENCES partnerships (code),
            seq INTEGER NOT NULL CHECK (seq >= 1),
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'complete')),
            reviewed_on TEXT,
            score INTEGER CHECK (score IS NULL
                                 OR score BETWEEN 1 AND 5),
            summary TEXT NOT NULL DEFAULT '',
            action_plan TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (partnership_code, seq),
            CHECK (status != 'complete'
                   OR (reviewed_on IS NOT NULL AND score IS NOT NULL
                       AND summary != ''))
        );
        """,
    )
)

MIGRATIONS.append(
    (
        53,
        """
        CREATE TABLE experiences (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('shark-dive', 'snorkel',
                                'animal-encounter',
                                'behind-the-scenes',
                                'keeper-for-a-day',
                                'feeding-experience', 'other')),
            capacity INTEGER NOT NULL
                CHECK (capacity BETWEEN 1 AND 200),
            min_age INTEGER NOT NULL DEFAULT 0
                CHECK (min_age BETWEEN 0 AND 99),
            requirement TEXT NOT NULL DEFAULT 'none'
                CHECK (requirement IN ('none', 'swim',
                                       'diving-cert')),
            guests_per_keeper INTEGER NOT NULL DEFAULT 8
                CHECK (guests_per_keeper BETWEEN 1 AND 50),
            price_cents INTEGER NOT NULL CHECK (price_cents > 0),
            duration_minutes INTEGER NOT NULL DEFAULT 60
                CHECK (duration_minutes BETWEEN 5 AND 1440),
            waiver_required INTEGER NOT NULL DEFAULT 1
                CHECK (waiver_required IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (kind != 'shark-dive'
                   OR requirement = 'diving-cert'),
            CHECK (kind NOT IN ('shark-dive', 'snorkel')
                   OR requirement != 'none')
        );
        CREATE INDEX experiences_status_idx
            ON experiences (status, kind);
        CREATE TABLE experience_sessions (
            code TEXT PRIMARY KEY,
            experience_code TEXT NOT NULL
                REFERENCES experiences (code),
            exhibit_code TEXT REFERENCES exhibits (code),
            tank_code TEXT REFERENCES tanks (code),
            session_date TEXT NOT NULL,
            start_time TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'cancelled',
                                  'completed')),
            cancel_kind TEXT
                CHECK (cancel_kind IS NULL
                       OR cancel_kind IN ('animal-welfare',
                                          'weather', 'other')),
            cancel_reason TEXT NOT NULL DEFAULT '',
            cancelled_on TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'cancelled'
                   OR (cancel_kind IS NOT NULL
                       AND cancel_reason != ''
                       AND cancelled_on IS NOT NULL))
        );
        CREATE INDEX experience_sessions_day_idx
            ON experience_sessions (session_date, status);
        CREATE INDEX experience_sessions_experience_idx
            ON experience_sessions (experience_code, session_date);
        CREATE TABLE experience_session_keepers (
            session_code TEXT NOT NULL
                REFERENCES experience_sessions (code),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            lead INTEGER NOT NULL DEFAULT 0 CHECK (lead IN (0, 1)),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (session_code, keeper_code)
        );
        CREATE UNIQUE INDEX experience_session_lead_idx
            ON experience_session_keepers (session_code)
            WHERE lead = 1;
        CREATE TABLE experience_bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE,
            session_code TEXT NOT NULL
                REFERENCES experience_sessions (code),
            guest_name TEXT NOT NULL,
            party_size INTEGER NOT NULL
                CHECK (party_size BETWEEN 1 AND 200),
            youngest_age INTEGER NOT NULL
                CHECK (youngest_age BETWEEN 0 AND 120),
            requirement_met INTEGER NOT NULL DEFAULT 0
                CHECK (requirement_met IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'reserved'
                CHECK (status IN ('reserved', 'confirmed',
                                  'waitlisted', 'cancelled',
                                  'attended', 'no-show')),
            total_cents INTEGER NOT NULL CHECK (total_cents > 0),
            paid_cents INTEGER NOT NULL DEFAULT 0
                CHECK (paid_cents >= 0
                       AND paid_cents <= total_cents),
            refund_cents INTEGER NOT NULL DEFAULT 0
                CHECK (refund_cents >= 0
                       AND refund_cents <= paid_cents),
            waiver_signed_on TEXT,
            booked_on TEXT NOT NULL,
            cancelled_on TEXT,
            cancel_kind TEXT
                CHECK (cancel_kind IS NULL
                       OR cancel_kind IN ('guest', 'session',
                                          'expired')),
            cancel_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'cancelled'
                   OR (cancelled_on IS NOT NULL
                       AND cancel_kind IS NOT NULL)),
            CHECK (cancel_kind != 'session'
                   OR refund_cents = paid_cents)
        );
        CREATE INDEX experience_bookings_session_idx
            ON experience_bookings (session_code, status, id);
        """,
    )
)

MIGRATIONS.append(
    (
        54,
        """
        CREATE TABLE access_equipment (
            code TEXT PRIMARY KEY,
            kind TEXT NOT NULL
                CHECK (kind IN ('wheelchair', 'stroller',
                                'sensory-kit', 'hearing-loop',
                                'mobility-scooter', 'other')),
            name TEXT NOT NULL,
            deposit_cents INTEGER NOT NULL DEFAULT 0
                CHECK (deposit_cents >= 0),
            exhibit_code TEXT REFERENCES exhibits (code),
            status TEXT NOT NULL DEFAULT 'available'
                CHECK (status IN ('available', 'on-loan',
                                  'maintenance',
                                  'out-of-service', 'lost',
                                  'retired')),
            status_reason TEXT NOT NULL DEFAULT '',
            maintenance_interval_days INTEGER NOT NULL DEFAULT 90
                CHECK (maintenance_interval_days BETWEEN 1
                       AND 3650),
            last_maintenance_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX access_equipment_status_idx
            ON access_equipment (status, kind);
        CREATE TABLE access_loans (
            code TEXT PRIMARY KEY,
            equipment_code TEXT NOT NULL
                REFERENCES access_equipment (code),
            guest_name TEXT NOT NULL,
            loaned_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            returned_on TEXT,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'returned', 'lost')),
            return_condition TEXT
                CHECK (return_condition IS NULL
                       OR return_condition IN ('good', 'damaged',
                                               'lost')),
            deposit_cap_cents INTEGER NOT NULL
                CHECK (deposit_cap_cents >= 0),
            deposit_collected_cents INTEGER NOT NULL DEFAULT 0
                CHECK (deposit_collected_cents >= 0),
            deposit_waived_by TEXT REFERENCES keepers (code),
            damage_cents INTEGER NOT NULL DEFAULT 0
                CHECK (damage_cents >= 0),
            charge_cents INTEGER NOT NULL DEFAULT 0
                CHECK (charge_cents >= 0
                       AND charge_cents <= deposit_cap_cents),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (due_on = loaned_on),
            CHECK (returned_on IS NULL OR returned_on >= loaned_on),
            CHECK (status = 'active'
                   OR (returned_on IS NOT NULL
                       AND return_condition IS NOT NULL)),
            CHECK (status != 'lost' OR return_condition = 'lost'),
            CHECK (deposit_waived_by IS NULL
                   OR deposit_collected_cents = 0)
        );
        CREATE INDEX access_loans_equipment_idx
            ON access_loans (equipment_code, status);
        CREATE INDEX access_loans_due_idx
            ON access_loans (status, due_on);
        CREATE TABLE quiet_sessions (
            code TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            exhibit_code TEXT REFERENCES exhibits (code),
            session_date TEXT NOT NULL,
            start_time TEXT NOT NULL,
            duration_minutes INTEGER NOT NULL DEFAULT 60
                CHECK (duration_minutes BETWEEN 5 AND 1440),
            capacity INTEGER NOT NULL DEFAULT 50
                CHECK (capacity >= 1),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'cancelled',
                                  'completed')),
            status_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'cancelled' OR status_reason != '')
        );
        CREATE INDEX quiet_sessions_day_idx
            ON quiet_sessions (session_date, status);
        CREATE TABLE assistance_requests (
            code TEXT PRIMARY KEY,
            guest_name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('mobility', 'visual', 'hearing',
                                'cognitive', 'other')),
            exhibit_code TEXT REFERENCES exhibits (code),
            requested_on TEXT NOT NULL,
            needed_on TEXT NOT NULL,
            start_time TEXT,
            description TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'assigned',
                                  'in-progress', 'completed',
                                  'cancelled')),
            keeper_code TEXT REFERENCES keepers (code),
            outcome TEXT NOT NULL DEFAULT '',
            status_reason TEXT NOT NULL DEFAULT '',
            completed_on TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status = 'open' OR keeper_code IS NOT NULL
                   OR status = 'cancelled'),
            CHECK (status != 'completed'
                   OR (outcome != '' AND completed_on IS NOT NULL
                       AND keeper_code IS NOT NULL)),
            CHECK (status != 'cancelled' OR status_reason != '')
        );
        CREATE INDEX assistance_status_idx
            ON assistance_requests (status, needed_on);
        CREATE INDEX assistance_keeper_idx
            ON assistance_requests (keeper_code, status);
        """,
    )
)

MIGRATIONS.append(
    (
        55,
        """
        CREATE TABLE welfare_profiles (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            species_code TEXT REFERENCES species (code),
            group_label TEXT NOT NULL DEFAULT '',
            assessment_interval_days INTEGER NOT NULL DEFAULT 30
                CHECK (assessment_interval_days BETWEEN 1 AND 365),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            status_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((species_code IS NOT NULL AND group_label = '')
                   OR (species_code IS NULL AND group_label != ''))
        );
        CREATE INDEX welfare_profiles_species_idx
            ON welfare_profiles (species_code, status);
        CREATE TABLE welfare_profile_indicators (
            profile_code TEXT NOT NULL
                REFERENCES welfare_profiles (code),
            indicator TEXT NOT NULL
                CHECK (indicator IN ('body-condition', 'behaviour',
                                     'appetite',
                                     'social-interaction',
                                     'environment-use')),
            weight REAL NOT NULL CHECK (weight > 0 AND weight <= 10),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (profile_code, indicator)
        );
        CREATE TABLE welfare_indicator_assessments (
            code TEXT PRIMARY KEY,
            profile_code TEXT NOT NULL
                REFERENCES welfare_profiles (code),
            subject_kind TEXT NOT NULL
                CHECK (subject_kind IN ('specimen', 'group')),
            specimen_code TEXT REFERENCES specimens (code),
            species_code TEXT REFERENCES species (code),
            tank_code TEXT REFERENCES tanks (code),
            assessed_on TEXT NOT NULL,
            assessor_code TEXT NOT NULL REFERENCES keepers (code),
            body_condition INTEGER NOT NULL
                CHECK (body_condition BETWEEN 1 AND 5),
            behaviour INTEGER NOT NULL
                CHECK (behaviour BETWEEN 1 AND 5),
            appetite INTEGER NOT NULL
                CHECK (appetite BETWEEN 1 AND 5),
            social_interaction INTEGER NOT NULL
                CHECK (social_interaction BETWEEN 1 AND 5),
            environment_use INTEGER NOT NULL
                CHECK (environment_use BETWEEN 1 AND 5),
            weighted_score REAL NOT NULL
                CHECK (weighted_score BETWEEN 1 AND 5),
            band TEXT NOT NULL
                CHECK (band IN ('good', 'watch', 'concern',
                                'critical')),
            supersedes_code TEXT
                REFERENCES welfare_indicator_assessments (code),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((subject_kind = 'specimen'
                    AND specimen_code IS NOT NULL
                    AND species_code IS NULL AND tank_code IS NULL)
                   OR (subject_kind = 'group'
                       AND specimen_code IS NULL
                       AND species_code IS NOT NULL
                       AND tank_code IS NOT NULL)),
            CHECK (supersedes_code IS NULL
                   OR supersedes_code != code),
            CHECK ((band = 'good' AND weighted_score >= 4.2)
                   OR (band = 'watch' AND weighted_score >= 3.4
                       AND weighted_score < 4.2)
                   OR (band = 'concern' AND weighted_score >= 2.6)
                   OR (band = 'critical'
                       AND weighted_score < 3.4))
        );
        CREATE INDEX welfare_indicator_subject_idx
            ON welfare_indicator_assessments
               (subject_kind, specimen_code, species_code,
                tank_code, assessed_on);
        CREATE INDEX welfare_indicator_band_idx
            ON welfare_indicator_assessments (band, assessed_on);
        CREATE UNIQUE INDEX welfare_indicator_superseder_idx
            ON welfare_indicator_assessments (supersedes_code)
            WHERE supersedes_code IS NOT NULL;
        CREATE TABLE welfare_action_plans (
            code TEXT PRIMARY KEY,
            assessment_code TEXT NOT NULL
                REFERENCES welfare_indicator_assessments (code),
            last_assessment_code TEXT NOT NULL
                REFERENCES welfare_indicator_assessments (code),
            subject_kind TEXT NOT NULL
                CHECK (subject_kind IN ('specimen', 'group')),
            specimen_code TEXT REFERENCES specimens (code),
            species_code TEXT REFERENCES species (code),
            tank_code TEXT REFERENCES tanks (code),
            owner_code TEXT NOT NULL REFERENCES keepers (code),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'in-progress', 'resolved',
                                  'escalated')),
            opened_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            required_actions TEXT NOT NULL,
            outcome TEXT NOT NULL DEFAULT '',
            status_reason TEXT NOT NULL DEFAULT '',
            resolved_on TEXT,
            escalation_count INTEGER NOT NULL DEFAULT 0
                CHECK (escalation_count >= 0),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((subject_kind = 'specimen'
                    AND specimen_code IS NOT NULL
                    AND species_code IS NULL AND tank_code IS NULL)
                   OR (subject_kind = 'group'
                       AND specimen_code IS NULL
                       AND species_code IS NOT NULL
                       AND tank_code IS NOT NULL)),
            CHECK (due_on >= opened_on),
            CHECK (status != 'resolved'
                   OR (outcome != '' AND resolved_on IS NOT NULL)),
            CHECK (status = 'resolved' OR resolved_on IS NULL)
        );
        CREATE UNIQUE INDEX welfare_plan_open_subject_idx
            ON welfare_action_plans (
                subject_kind,
                COALESCE(specimen_code, ''),
                COALESCE(species_code, ''),
                COALESCE(tank_code, ''))
            WHERE status IN ('open', 'in-progress', 'escalated');
        CREATE INDEX welfare_plan_status_idx
            ON welfare_action_plans (status, due_on);
        CREATE INDEX welfare_plan_owner_idx
            ON welfare_action_plans (owner_code, status);
        """,
    )
)

MIGRATIONS.append(
    (
        56,
        """
        CREATE TABLE mortality_reviews (
            code TEXT PRIMARY KEY,
            mortality_id INTEGER NOT NULL UNIQUE
                REFERENCES mortality_records (id),
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            species_code TEXT NOT NULL REFERENCES species (code),
            tank_code TEXT REFERENCES tanks (code),
            reviewer_code TEXT NOT NULL REFERENCES keepers (code),
            classification TEXT NOT NULL
                CHECK (classification IN ('expected', 'unexpected',
                                          'suspicious',
                                          'infectious-suspected')),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'triaged', 'investigating',
                                  'escalated', 'concluded')),
            opened_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            conservation_status TEXT NOT NULL,
            quantity INTEGER NOT NULL CHECK (quantity >= 1),
            cluster_deaths_14d INTEGER NOT NULL DEFAULT 0
                CHECK (cluster_deaths_14d >= 0),
            last_health_condition TEXT NOT NULL DEFAULT '',
            active_treatments INTEGER NOT NULL DEFAULT 0
                CHECK (active_treatments >= 0),
            open_water_alerts INTEGER NOT NULL DEFAULT 0
                CHECK (open_water_alerts >= 0),
            necropsy_findings TEXT NOT NULL DEFAULT '',
            necropsy_on TEXT,
            necropsy_by TEXT REFERENCES keepers (code),
            cause_category TEXT NOT NULL DEFAULT ''
                CHECK (cause_category IN ('', 'disease',
                                          'water-quality', 'trauma',
                                          'aggression', 'senescence',
                                          'nutrition', 'husbandry',
                                          'unknown', 'other')),
            findings TEXT NOT NULL DEFAULT '',
            preventive_action TEXT NOT NULL DEFAULT '',
            preventive_task_id INTEGER REFERENCES keeper_tasks (id),
            concluded_on TEXT,
            concluded_by TEXT REFERENCES keepers (code),
            escalation_count INTEGER NOT NULL DEFAULT 0
                CHECK (escalation_count >= 0),
            escalation_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (due_on >= opened_on),
            CHECK ((status = 'concluded' AND concluded_on IS NOT NULL
                    AND concluded_by IS NOT NULL
                    AND cause_category != '' AND findings != '')
                   OR (status != 'concluded'
                       AND concluded_on IS NULL
                       AND concluded_by IS NULL)),
            CHECK ((necropsy_findings = '' AND necropsy_on IS NULL
                    AND necropsy_by IS NULL)
                   OR (necropsy_findings != ''
                       AND necropsy_on IS NOT NULL
                       AND necropsy_by IS NOT NULL))
        );
        CREATE INDEX mortality_reviews_status_idx
            ON mortality_reviews (status, due_on);
        CREATE INDEX mortality_reviews_species_idx
            ON mortality_reviews (species_code, classification);
        CREATE INDEX mortality_reviews_reviewer_idx
            ON mortality_reviews (reviewer_code, status);
        """,
    )
)

MIGRATIONS.append(
    (
        57,
        """
        ALTER TABLE water_alerts
            ADD COLUMN assigned_keeper_code TEXT
                REFERENCES keepers (code);
        ALTER TABLE water_alerts
            ADD COLUMN escalation_level INTEGER NOT NULL DEFAULT 0
                CHECK (escalation_level BETWEEN 0 AND 3);
        ALTER TABLE water_alerts
            ADD COLUMN escalated_at TEXT;
        ALTER TABLE water_alerts
            ADD COLUMN escalation_reason TEXT NOT NULL DEFAULT '';
        CREATE INDEX water_alerts_assignee_idx
            ON water_alerts (assigned_keeper_code, status);
        CREATE INDEX water_alerts_escalation_idx
            ON water_alerts (escalation_level, status);
        """,
    )
)

MIGRATIONS.append(
    (
        58,
        """
        ALTER TABLE quarantine_cases
            ADD COLUMN extension_days INTEGER NOT NULL DEFAULT 0
                CHECK (extension_days >= 0);
        ALTER TABLE quarantine_cases
            ADD COLUMN extension_reason TEXT NOT NULL DEFAULT '';
        ALTER TABLE quarantine_cases
            ADD COLUMN extended_by TEXT REFERENCES keepers (code);
        CREATE TABLE quarantine_screenings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_id INTEGER NOT NULL REFERENCES quarantine_cases (id),
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            test_kind TEXT NOT NULL
                CHECK (test_kind IN ('visual-exam', 'skin-scrape',
                                     'gill-biopsy', 'fecal-exam',
                                     'bacterial-culture', 'viral-pcr',
                                     'blood-panel')),
            result TEXT NOT NULL
                CHECK (result IN ('negative', 'positive',
                                  'inconclusive')),
            performed_on TEXT NOT NULL,
            performed_by TEXT NOT NULL REFERENCES keepers (code),
            lab_ref TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX quarantine_screenings_case_idx
            ON quarantine_screenings (case_id, test_kind, performed_on);
        CREATE INDEX quarantine_screenings_specimen_idx
            ON quarantine_screenings (specimen_code, result);
        """,
    )
)

MIGRATIONS.append(
    (
        59,
        """
        ALTER TABLE feeding_plans
            ADD COLUMN fasting_weekdays TEXT NOT NULL DEFAULT '';
        ALTER TABLE feeding_plans
            ADD COLUMN missed_escalation_task_id INTEGER
                REFERENCES keeper_tasks (id);
        ALTER TABLE feeding_plans
            ADD COLUMN last_escalated_on TEXT;
        ALTER TABLE feeding_events
            ADD COLUMN override_reason TEXT NOT NULL DEFAULT '';
        ALTER TABLE feeding_events
            ADD COLUMN override_by TEXT REFERENCES keepers (code);
        CREATE INDEX feeding_events_plan_idx
            ON feeding_events (plan_id, fed_on);
        """,
    )
)

MIGRATIONS.append(
    (
        60,
        """
        CREATE TABLE equipment_outages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            equipment_code TEXT NOT NULL REFERENCES equipment (code),
            tank_code TEXT REFERENCES tanks (code),
            went_down_on TEXT NOT NULL,
            restored_on TEXT,
            reason TEXT NOT NULL DEFAULT '',
            task_id INTEGER REFERENCES keeper_tasks (id),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (restored_on IS NULL OR restored_on >= went_down_on)
        );
        CREATE INDEX equipment_outages_unit_idx
            ON equipment_outages (equipment_code, restored_on);
        CREATE UNIQUE INDEX equipment_outages_open_idx
            ON equipment_outages (equipment_code)
            WHERE restored_on IS NULL;
        INSERT INTO equipment_outages (equipment_code, tank_code,
            went_down_on, reason, created_at, updated_at)
        SELECT code, tank_code, substr(updated_at, 1, 10),
               'backfilled at migration 60', updated_at, updated_at
        FROM equipment WHERE status = 'down';
        """,
    )
)

MIGRATIONS.append(
    (
        61,
        """
        CREATE TABLE feed_lots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            feed_code TEXT NOT NULL REFERENCES feed_items (code),
            lot_code TEXT NOT NULL,
            received_on TEXT NOT NULL,
            expires_on TEXT,
            quantity_grams REAL NOT NULL CHECK (quantity_grams > 0),
            remaining_grams REAL NOT NULL CHECK (remaining_grams >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'quarantined', 'recalled',
                                  'depleted')),
            supplier TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            recalled_on TEXT,
            recall_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (feed_code, lot_code),
            CHECK (remaining_grams <= quantity_grams),
            CHECK ((status = 'recalled' AND recalled_on IS NOT NULL
                    AND recall_reason != '')
                   OR (status != 'recalled' AND recalled_on IS NULL
                       AND recall_reason = '')),
            CHECK (status != 'depleted' OR remaining_grams = 0)
        );
        CREATE INDEX feed_lots_feed_idx
            ON feed_lots (feed_code, status, expires_on, received_on);
        CREATE INDEX feed_lots_status_idx ON feed_lots (status, expires_on);
        CREATE TABLE feeding_event_lots (
            event_id INTEGER NOT NULL REFERENCES feeding_events (id),
            lot_id INTEGER NOT NULL REFERENCES feed_lots (id),
            grams REAL NOT NULL CHECK (grams > 0),
            PRIMARY KEY (event_id, lot_id)
        );
        CREATE INDEX feeding_event_lots_lot_idx
            ON feeding_event_lots (lot_id, event_id);
        INSERT INTO feed_lots (feed_code, lot_code, received_on,
            expires_on, quantity_grams, remaining_grams, status,
            supplier, notes, created_at, updated_at)
        SELECT code, 'LEGACY', substr(created_at, 1, 10), expires_on,
               stock_grams, stock_grams, 'active', supplier,
               'backfilled at migration 61', created_at, updated_at
        FROM feed_items WHERE stock_grams > 0;
        """,
    )
)

MIGRATIONS.append(
    (
        62,
        """
        CREATE TABLE keeper_credentials (
            keeper_code TEXT PRIMARY KEY REFERENCES keepers (code),
            pin_hash TEXT NOT NULL,
            salt TEXT NOT NULL,
            iterations INTEGER NOT NULL CHECK (iterations > 0),
            failed_attempts INTEGER NOT NULL DEFAULT 0
                CHECK (failed_attempts >= 0),
            locked_until TEXT,
            set_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """,
    )
)

MIGRATIONS.append(
    (
        63,
        """
        CREATE TABLE tank_cycles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            status TEXT NOT NULL DEFAULT 'setup'
                CHECK (status IN ('setup', 'dosing', 'nitrite-spike',
                                  'nitrate-present', 'cycled',
                                  'failed', 'abandoned')),
            method TEXT NOT NULL
                CHECK (method IN ('fishless-ammonia', 'fish-food',
                                  'seeded-media', 'bottled-bacteria')),
            target_ammonia_mg_l REAL NOT NULL
                CHECK (target_ammonia_mg_l > 0),
            seeded_from_tank_code TEXT REFERENCES tanks (code),
            started_on TEXT NOT NULL,
            cycled_on TEXT,
            closed_on TEXT,
            close_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (seeded_from_tank_code IS NULL
                   OR seeded_from_tank_code != tank_code),
            CHECK (method != 'seeded-media'
                   OR seeded_from_tank_code IS NOT NULL),
            CHECK ((status = 'cycled' AND cycled_on IS NOT NULL
                    AND closed_on IS NULL)
                   OR (status IN ('failed', 'abandoned')
                       AND closed_on IS NOT NULL AND close_reason != ''
                       AND cycled_on IS NULL)
                   OR (status IN ('setup', 'dosing', 'nitrite-spike',
                                  'nitrate-present')
                       AND cycled_on IS NULL AND closed_on IS NULL)),
            CHECK (cycled_on IS NULL OR cycled_on >= started_on),
            CHECK (closed_on IS NULL OR closed_on >= started_on)
        );
        CREATE INDEX tank_cycles_tank_idx
            ON tank_cycles (tank_code, status);
        CREATE UNIQUE INDEX tank_cycles_open_idx
            ON tank_cycles (tank_code)
            WHERE status IN ('setup', 'dosing', 'nitrite-spike',
                             'nitrate-present');
        CREATE TABLE tank_cycle_doses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cycle_id INTEGER NOT NULL REFERENCES tank_cycles (id),
            dosed_on TEXT NOT NULL,
            amount_ml REAL NOT NULL CHECK (amount_ml > 0),
            solution_percent REAL
                CHECK (solution_percent IS NULL
                       OR solution_percent > 0),
            target_mg_l REAL NOT NULL CHECK (target_mg_l > 0),
            source TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX tank_cycle_doses_cycle_idx
            ON tank_cycle_doses (cycle_id, dosed_on);
        CREATE TABLE tank_cycle_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cycle_id INTEGER NOT NULL REFERENCES tank_cycles (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('started', 'phase', 'failed',
                                'abandoned', 'stocking-override')),
            from_status TEXT,
            to_status TEXT,
            on_date TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX tank_cycle_events_cycle_idx
            ON tank_cycle_events (cycle_id, id);
        """,
    )
)

MIGRATIONS.append(
    (
        64,
        """
        CREATE TABLE exposure_traces (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE,
            outbreak_code TEXT NOT NULL REFERENCES outbreaks (code),
            window_days INTEGER NOT NULL CHECK (window_days >= 1),
            window_start_on TEXT NOT NULL,
            traced_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed')),
            closed_on TEXT,
            created_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (window_start_on < traced_on),
            CHECK ((status = 'closed' AND closed_on IS NOT NULL)
                   OR (status = 'open' AND closed_on IS NULL))
        );
        CREATE INDEX exposure_traces_outbreak_idx
            ON exposure_traces (outbreak_code, status);
        CREATE TABLE exposure_contacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trace_id INTEGER NOT NULL REFERENCES exposure_traces (id),
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            exposure_kind TEXT NOT NULL
                CHECK (exposure_kind IN ('direct-resident',
                                         'transferred-out', 'indirect')),
            risk TEXT NOT NULL CHECK (risk IN ('high', 'medium', 'low')),
            recommendation TEXT NOT NULL
                CHECK (recommendation IN ('quarantine', 'test', 'watch',
                                          'no-action')),
            first_exposed_on TEXT NOT NULL,
            last_exposed_on TEXT NOT NULL,
            watch_until TEXT NOT NULL,
            current_tank_code TEXT REFERENCES tanks (code),
            status TEXT NOT NULL DEFAULT 'watching'
                CHECK (status IN ('watching', 'quarantined', 'cleared',
                                  'confirmed', 'dismissed')),
            outcome_on TEXT,
            outcome_reason TEXT NOT NULL DEFAULT '',
            linked_outbreak_code TEXT REFERENCES outbreaks (code),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (trace_id, specimen_code),
            CHECK (first_exposed_on <= last_exposed_on),
            CHECK (watch_until >= last_exposed_on),
            CHECK (status NOT IN ('cleared', 'confirmed', 'dismissed')
                   OR outcome_on IS NOT NULL)
        );
        CREATE INDEX exposure_contacts_trace_idx
            ON exposure_contacts (trace_id, status, risk);
        CREATE INDEX exposure_contacts_specimen_idx
            ON exposure_contacts (specimen_code, status);
        """,
    )
)

MIGRATIONS.append(
    (
        65,
        """
        CREATE TABLE stocking_scenarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            title TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'evaluated', 'approved',
                                  'rejected', 'archived')),
            verdict TEXT
                CHECK (verdict IS NULL
                       OR verdict IN ('ok', 'caution', 'blocked')),
            current_bioload_kg REAL CHECK (current_bioload_kg >= 0),
            projected_bioload_kg REAL CHECK (projected_bioload_kg >= 0),
            projected_count INTEGER CHECK (projected_count >= 0),
            blocker_count INTEGER CHECK (blocker_count >= 0),
            warning_count INTEGER CHECK (warning_count >= 0),
            evaluated_on TEXT,
            decided_by TEXT,
            decided_on TEXT,
            decision_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((status = 'draft' AND verdict IS NULL
                    AND evaluated_on IS NULL)
                   OR status != 'draft'),
            CHECK (status NOT IN ('approved', 'rejected')
                   OR (decided_by IS NOT NULL AND decided_on IS NOT NULL
                       AND verdict IS NOT NULL)),
            CHECK (status != 'approved' OR verdict != 'blocked')
        );
        CREATE INDEX stocking_scenarios_tank_idx
            ON stocking_scenarios (tank_code, status);
        CREATE TABLE stocking_changes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scenario_id INTEGER NOT NULL
                REFERENCES stocking_scenarios (id),
            species_code TEXT NOT NULL REFERENCES species (code),
            action TEXT NOT NULL CHECK (action IN ('add', 'remove')),
            quantity INTEGER NOT NULL CHECK (quantity >= 1),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (scenario_id, species_code, action)
        );
        CREATE INDEX stocking_changes_scenario_idx
            ON stocking_changes (scenario_id, action);
        CREATE TABLE stocking_findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scenario_id INTEGER NOT NULL
                REFERENCES stocking_scenarios (id),
            severity TEXT NOT NULL
                CHECK (severity IN ('blocker', 'warning', 'info')),
            kind TEXT NOT NULL,
            species_code TEXT REFERENCES species (code),
            detail TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX stocking_findings_scenario_idx
            ON stocking_findings (scenario_id, severity);
        """,
    )
)

MIGRATIONS.append(
    (
        66,
        """
        CREATE TABLE preventive_protocols (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE,
            species_code TEXT REFERENCES species (code),
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('vaccination', 'deworming', 'screening',
                                'bloodwork', 'dental', 'eye',
                                'weight-review')),
            interval_days INTEGER NOT NULL
                CHECK (interval_days BETWEEN 1 AND 3650),
            grace_days INTEGER NOT NULL DEFAULT 14
                CHECK (grace_days BETWEEN 0 AND 365),
            initial_offset_days INTEGER NOT NULL DEFAULT 30
                CHECK (initial_offset_days BETWEEN 0 AND 3650),
            priority TEXT NOT NULL DEFAULT 'routine'
                CHECK (priority IN ('routine', 'important', 'critical')),
            requires_vet INTEGER NOT NULL DEFAULT 0
                CHECK (requires_vet IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'paused', 'retired')),
            created_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX preventive_protocols_species_idx
            ON preventive_protocols (species_code, status);
        CREATE TABLE preventive_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            protocol_id INTEGER NOT NULL
                REFERENCES preventive_protocols (id),
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'deferred', 'completed',
                                  'skipped', 'cancelled')),
            defer_until TEXT,
            defer_reason TEXT NOT NULL DEFAULT '',
            defer_count INTEGER NOT NULL DEFAULT 0
                CHECK (defer_count BETWEEN 0 AND 3),
            completed_on TEXT,
            completed_by TEXT,
            health_check_id INTEGER REFERENCES health_checks (id),
            outcome TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'deferred'
                   OR (defer_until IS NOT NULL AND defer_reason != ''
                       AND defer_until > due_on)),
            CHECK (status NOT IN ('completed', 'skipped')
                   OR (completed_on IS NOT NULL
                       AND completed_by IS NOT NULL)),
            CHECK (status != 'skipped' OR outcome != ''),
            CHECK (health_check_id IS NULL OR status = 'completed')
        );
        CREATE UNIQUE INDEX preventive_tasks_open_idx
            ON preventive_tasks (protocol_id, specimen_code)
            WHERE status IN ('scheduled', 'deferred');
        CREATE INDEX preventive_tasks_due_idx
            ON preventive_tasks (status, due_on);
        CREATE INDEX preventive_tasks_specimen_idx
            ON preventive_tasks (specimen_code, status);
        """,
    )
)

MIGRATIONS.append(
    (
        67,
        """
        CREATE TABLE acclimation_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            sensitivity TEXT NOT NULL DEFAULT 'standard'
                CHECK (sensitivity IN ('standard', 'sensitive',
                                       'fragile')),
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'running', 'completed',
                                  'aborted')),
            planned_on TEXT NOT NULL,
            source_salinity_ppt REAL NOT NULL
                CHECK (source_salinity_ppt BETWEEN 0 AND 60),
            source_temperature_c REAL NOT NULL
                CHECK (source_temperature_c BETWEEN -2 AND 40),
            source_ph REAL NOT NULL CHECK (source_ph BETWEEN 0 AND 14),
            target_salinity_ppt REAL NOT NULL
                CHECK (target_salinity_ppt BETWEEN 0 AND 60),
            target_temperature_c REAL NOT NULL
                CHECK (target_temperature_c BETWEEN -2 AND 40),
            target_ph REAL NOT NULL CHECK (target_ph BETWEEN 0 AND 14),
            container_litres REAL NOT NULL
                CHECK (container_litres > 0),
            exchange_multiple REAL NOT NULL
                CHECK (exchange_multiple BETWEEN 1 AND 10),
            required_minutes INTEGER NOT NULL
                CHECK (required_minutes BETWEEN 30 AND 1440),
            extension_minutes INTEGER NOT NULL DEFAULT 0
                CHECK (extension_minutes >= 0),
            extension_reason TEXT NOT NULL DEFAULT '',
            driving_parameter TEXT NOT NULL
                CHECK (driving_parameter IN ('salinity',
                                             'temperature', 'ph')),
            drip_ml_per_min REAL NOT NULL CHECK (drip_ml_per_min > 0),
            planned_by TEXT NOT NULL,
            started_on TEXT,
            started_by TEXT,
            completed_on TEXT,
            completed_by TEXT,
            actual_minutes INTEGER,
            outcome TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (required_minutes + extension_minutes <= 1440),
            CHECK (status NOT IN ('running', 'completed')
                   OR (started_on IS NOT NULL
                       AND started_by IS NOT NULL)),
            CHECK (status != 'completed'
                   OR (completed_on IS NOT NULL
                       AND completed_by IS NOT NULL
                       AND actual_minutes IS NOT NULL
                       AND actual_minutes >= required_minutes
                           + extension_minutes)),
            CHECK (status != 'aborted' OR outcome != ''),
            CHECK (extension_minutes = 0 OR extension_reason != '')
        );
        CREATE UNIQUE INDEX acclimation_open_idx
            ON acclimation_sessions (specimen_code)
            WHERE status IN ('planned', 'running');
        CREATE INDEX acclimation_tank_idx
            ON acclimation_sessions (tank_code, status);
        CREATE TABLE acclimation_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL
                REFERENCES acclimation_sessions (id),
            elapsed_minutes INTEGER NOT NULL
                CHECK (elapsed_minutes >= 0),
            salinity_ppt REAL
                CHECK (salinity_ppt IS NULL
                       OR salinity_ppt BETWEEN 0 AND 60),
            temperature_c REAL
                CHECK (temperature_c IS NULL
                       OR temperature_c BETWEEN -2 AND 40),
            ph REAL CHECK (ph IS NULL OR ph BETWEEN 0 AND 14),
            flagged INTEGER NOT NULL DEFAULT 0
                CHECK (flagged IN (0, 1)),
            flag_reason TEXT NOT NULL DEFAULT '',
            recorded_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (salinity_ppt IS NOT NULL
                   OR temperature_c IS NOT NULL OR ph IS NOT NULL),
            CHECK (flagged = 0 OR flag_reason != '')
        );
        CREATE INDEX acclimation_readings_session_idx
            ON acclimation_readings (session_id, elapsed_minutes);
        """,
    )
)

MIGRATIONS.append(
    (
        68,
        """
        CREATE TABLE growth_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            species_code TEXT NOT NULL REFERENCES species (code),
            linf_cm REAL NOT NULL CHECK (linf_cm > 0),
            k_per_year REAL NOT NULL
                CHECK (k_per_year BETWEEN 0.001 AND 5),
            t0_years REAL NOT NULL DEFAULT 0
                CHECK (t0_years BETWEEN -5 AND 5),
            lw_a REAL NOT NULL CHECK (lw_a > 0),
            lw_b REAL NOT NULL CHECK (lw_b BETWEEN 2 AND 4),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            source TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX growth_profiles_active_idx
            ON growth_profiles (species_code) WHERE status = 'active';
        CREATE TABLE specimen_age_basis (
            specimen_code TEXT PRIMARY KEY
                REFERENCES specimens (code),
            hatch_on TEXT NOT NULL,
            basis TEXT NOT NULL DEFAULT 'known'
                CHECK (basis IN ('known', 'estimated')),
            set_by TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE growth_measurements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            measured_on TEXT NOT NULL,
            length_cm REAL
                CHECK (length_cm IS NULL OR length_cm > 0),
            weight_kg REAL
                CHECK (weight_kg IS NULL OR weight_kg > 0),
            method TEXT NOT NULL DEFAULT 'tape'
                CHECK (method IN ('tape', 'calipers', 'photo',
                                  'scale', 'estimate')),
            health_check_id INTEGER UNIQUE
                REFERENCES health_checks (id),
            recorded_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (length_cm IS NOT NULL OR weight_kg IS NOT NULL)
        );
        CREATE INDEX growth_measurements_specimen_idx
            ON growth_measurements (specimen_code, measured_on);
        """,
    )
)

MIGRATIONS.append(
    (
        69,
        """
        CREATE TABLE identification_marks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('pit-tag', 'external-tag', 'band',
                                'fin-clip', 'photo-id', 'tattoo',
                                'elastomer')),
            code TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'lost', 'removed',
                                  'replaced')),
            applied_on TEXT NOT NULL,
            applied_by TEXT NOT NULL,
            location TEXT NOT NULL DEFAULT '',
            last_verified_on TEXT,
            mismatch_open INTEGER NOT NULL DEFAULT 0
                CHECK (mismatch_open IN (0, 1)),
            replaces_id INTEGER
                REFERENCES identification_marks (id),
            closed_on TEXT,
            close_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status = 'active'
                   OR (closed_on IS NOT NULL AND close_reason != '')),
            CHECK (mismatch_open = 0 OR status = 'active'),
            CHECK (last_verified_on IS NULL
                   OR last_verified_on >= applied_on)
        );
        CREATE UNIQUE INDEX identification_live_code_idx
            ON identification_marks (code) WHERE status = 'active';
        CREATE UNIQUE INDEX identification_live_kind_idx
            ON identification_marks (specimen_code, kind)
            WHERE status = 'active';
        CREATE INDEX identification_specimen_idx
            ON identification_marks (specimen_code, status);
        CREATE TABLE mark_verifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mark_id INTEGER NOT NULL
                REFERENCES identification_marks (id),
            verified_on TEXT NOT NULL,
            read_code TEXT NOT NULL,
            matched INTEGER NOT NULL CHECK (matched IN (0, 1)),
            verified_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX mark_verifications_mark_idx
            ON mark_verifications (mark_id, verified_on);
        """,
    )
)

MIGRATIONS.append(
    (
        70,
        """
        CREATE TABLE anesthesia_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            specimen_code TEXT NOT NULL REFERENCES specimens (code),
            agent TEXT NOT NULL
                CHECK (agent IN ('ms-222', 'clove-oil', 'benzocaine',
                                 'alfaxalone', 'ketamine')),
            route TEXT NOT NULL
                CHECK (route IN ('immersion', 'injection')),
            dose_rate REAL NOT NULL CHECK (dose_rate > 0),
            bath_litres REAL
                CHECK (bath_litres IS NULL OR bath_litres > 0),
            weight_kg REAL CHECK (weight_kg IS NULL OR weight_kg > 0),
            total_dose_mg REAL NOT NULL CHECK (total_dose_mg > 0),
            purpose TEXT NOT NULL
                CHECK (purpose IN ('health-check', 'surgery',
                                   'transport', 'tagging', 'imaging',
                                   'emergency')),
            planned_on TEXT NOT NULL,
            required_fast_hours REAL NOT NULL DEFAULT 24
                CHECK (required_fast_hours >= 0),
            fasted_hours REAL NOT NULL DEFAULT 0
                CHECK (fasted_hours >= 0),
            emergency INTEGER NOT NULL DEFAULT 0
                CHECK (emergency IN (0, 1)),
            emergency_reason TEXT NOT NULL DEFAULT '',
            health_check_id INTEGER REFERENCES health_checks (id),
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'approved',
                                  'in-progress', 'recovering',
                                  'completed', 'cancelled')),
            planned_by TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT,
            started_on TEXT,
            completed_on TEXT,
            recovery_score INTEGER
                CHECK (recovery_score IS NULL
                       OR recovery_score BETWEEN 0 AND 10),
            observation_note TEXT NOT NULL DEFAULT '',
            adverse_open INTEGER NOT NULL DEFAULT 0
                CHECK (adverse_open IN (0, 1)),
            adverse_reason TEXT NOT NULL DEFAULT '',
            adverse_review TEXT NOT NULL DEFAULT '',
            adverse_reviewed_by TEXT NOT NULL DEFAULT '',
            cancel_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (emergency = 0 OR emergency_reason != ''),
            CHECK (route != 'immersion' OR bath_litres IS NOT NULL),
            CHECK (route != 'injection' OR weight_kg IS NOT NULL),
            CHECK (status != 'completed'
                   OR (completed_on IS NOT NULL
                       AND recovery_score IS NOT NULL)),
            CHECK (status != 'cancelled' OR cancel_reason != ''),
            CHECK (adverse_open = 0 OR adverse_reason != '')
        );
        CREATE INDEX anesthesia_specimen_idx
            ON anesthesia_events (specimen_code, status);
        CREATE UNIQUE INDEX anesthesia_open_idx
            ON anesthesia_events (specimen_code)
            WHERE status IN ('planned', 'approved', 'in-progress',
                             'recovering');
        CREATE TABLE anesthesia_vitals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id INTEGER NOT NULL
                REFERENCES anesthesia_events (id),
            elapsed_minutes INTEGER NOT NULL
                CHECK (elapsed_minutes >= 0),
            heart_rate_bpm REAL
                CHECK (heart_rate_bpm IS NULL OR heart_rate_bpm > 0),
            opercular_rate REAL
                CHECK (opercular_rate IS NULL OR opercular_rate >= 0),
            reflex_score INTEGER
                CHECK (reflex_score IS NULL
                       OR reflex_score BETWEEN 0 AND 3),
            adverse INTEGER NOT NULL DEFAULT 0
                CHECK (adverse IN (0, 1)),
            recorded_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (heart_rate_bpm IS NOT NULL
                   OR opercular_rate IS NOT NULL
                   OR reflex_score IS NOT NULL)
        );
        CREATE INDEX anesthesia_vitals_event_idx
            ON anesthesia_vitals (event_id, elapsed_minutes);
        """,
    )
)

MIGRATIONS.append(
    (
        71,
        """
        CREATE TABLE algae_outbreaks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('green-water', 'hair-algae',
                                'cyanobacteria', 'dinoflagellates',
                                'diatoms', 'bubble-algae')),
            detected_on TEXT NOT NULL,
            detected_by TEXT NOT NULL,
            initial_coverage_percent REAL NOT NULL
                CHECK (initial_coverage_percent BETWEEN 0 AND 100),
            current_coverage_percent REAL NOT NULL
                CHECK (current_coverage_percent BETWEEN 0 AND 100),
            initial_severity TEXT NOT NULL
                CHECK (initial_severity IN ('low', 'moderate',
                                            'high', 'critical')),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'treating', 'monitoring',
                                  'resolved')),
            suspected_cause TEXT NOT NULL DEFAULT '',
            previous_id INTEGER REFERENCES algae_outbreaks (id),
            last_assessed_on TEXT NOT NULL,
            monitoring_since TEXT,
            escalated INTEGER NOT NULL DEFAULT 0
                CHECK (escalated IN (0, 1)),
            resolved_on TEXT,
            resolution TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'monitoring'
                   OR monitoring_since IS NOT NULL),
            CHECK (status != 'resolved' OR resolved_on IS NOT NULL),
            CHECK (last_assessed_on >= detected_on)
        );
        CREATE INDEX algae_tank_idx
            ON algae_outbreaks (tank_code, kind, status);
        CREATE UNIQUE INDEX algae_open_idx
            ON algae_outbreaks (tank_code, kind)
            WHERE status != 'resolved';
        CREATE TABLE algae_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            outbreak_id INTEGER NOT NULL
                REFERENCES algae_outbreaks (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('manual-removal', 'water-change',
                                'blackout', 'nutrient-reduction',
                                'grazer-introduction', 'uv',
                                'phosphate-media', 'chemical')),
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'done', 'skipped')),
            planned_on TEXT NOT NULL,
            chemical TEXT NOT NULL DEFAULT '',
            blackout_days INTEGER
                CHECK (blackout_days IS NULL
                       OR blackout_days BETWEEN 1 AND 14),
            approved_by TEXT NOT NULL DEFAULT '',
            planned_by TEXT NOT NULL,
            done_on TEXT,
            done_by TEXT NOT NULL DEFAULT '',
            skip_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (kind != 'chemical'
                   OR (chemical != '' AND approved_by != '')),
            CHECK (kind != 'blackout' OR blackout_days IS NOT NULL),
            CHECK (status != 'done' OR done_on IS NOT NULL),
            CHECK (status != 'skipped' OR skip_reason != '')
        );
        CREATE INDEX algae_actions_outbreak_idx
            ON algae_actions (outbreak_id, status);
        """,
    )
)

MIGRATIONS.append(
    (
        72,
        """
        CREATE TABLE circulation_targets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            turnover_per_hour REAL NOT NULL
                CHECK (turnover_per_hour > 0),
            max_dead_zone_percent REAL NOT NULL DEFAULT 20
                CHECK (max_dead_zone_percent BETWEEN 0 AND 100),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            set_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX circulation_target_active_idx
            ON circulation_targets (tank_code) WHERE status = 'active';
        CREATE TABLE flow_surveys (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            target_id INTEGER NOT NULL
                REFERENCES circulation_targets (id),
            surveyed_on TEXT NOT NULL,
            surveyed_by TEXT NOT NULL,
            return_flow_lph REAL NOT NULL CHECK (return_flow_lph >= 0),
            intank_flow_lph REAL NOT NULL DEFAULT 0
                CHECK (intank_flow_lph >= 0),
            turnover_per_hour REAL NOT NULL
                CHECK (turnover_per_hour > 0),
            verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'fail')),
            verdict_reasons TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (return_flow_lph + intank_flow_lph > 0),
            CHECK (verdict != 'fail' OR verdict_reasons != '')
        );
        CREATE INDEX flow_surveys_tank_idx
            ON flow_surveys (tank_code, surveyed_on);
        CREATE TABLE flow_points (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            survey_id INTEGER NOT NULL REFERENCES flow_surveys (id),
            zone TEXT NOT NULL
                CHECK (zone IN ('surface', 'mid-water', 'bottom',
                                'front', 'back', 'left', 'right',
                                'rockwork', 'open-water')),
            velocity_cm_s REAL NOT NULL
                CHECK (velocity_cm_s BETWEEN 0 AND 300),
            created_at TEXT NOT NULL,
            UNIQUE (survey_id, zone)
        );
        CREATE INDEX flow_points_survey_idx
            ON flow_points (survey_id);
        CREATE TABLE circulation_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            survey_id INTEGER NOT NULL REFERENCES flow_surveys (id),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed')),
            opened_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            work_notes TEXT NOT NULL DEFAULT '',
            closed_on TEXT,
            closed_by_survey_id INTEGER
                REFERENCES flow_surveys (id),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (due_on >= opened_on),
            CHECK (status != 'closed'
                   OR (closed_on IS NOT NULL
                       AND closed_by_survey_id IS NOT NULL))
        );
        CREATE UNIQUE INDEX circulation_action_open_idx
            ON circulation_actions (tank_code) WHERE status = 'open';
        """,
    )
)

MIGRATIONS.append(
    (
        73,
        """
        CREATE TABLE thermal_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            threshold_c REAL NOT NULL
                CHECK (threshold_c BETWEEN -2 AND 45),
            threshold_basis TEXT NOT NULL
                CHECK (threshold_basis IN ('explicit',
                        'derived-species', 'derived-tank')),
            sensitivity TEXT NOT NULL DEFAULT 'standard'
                CHECK (sensitivity IN ('standard', 'sensitive',
                                       'fragile')),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            set_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX thermal_profile_active_idx
            ON thermal_profiles (tank_code) WHERE status = 'active';
        CREATE TABLE thermal_observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            profile_id INTEGER NOT NULL
                REFERENCES thermal_profiles (id),
            observed_on TEXT NOT NULL,
            max_temp_c REAL NOT NULL
                CHECK (max_temp_c BETWEEN -2 AND 45),
            min_temp_c REAL
                CHECK (min_temp_c IS NULL
                       OR min_temp_c BETWEEN -2 AND 45),
            hotspot_c REAL NOT NULL CHECK (hotspot_c >= 0),
            source TEXT NOT NULL DEFAULT 'logger'
                CHECK (source IN ('logger', 'manual', 'water-test')),
            recorded_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (min_temp_c IS NULL OR min_temp_c <= max_temp_c),
            UNIQUE (tank_code, observed_on)
        );
        CREATE INDEX thermal_observations_tank_idx
            ON thermal_observations (tank_code, observed_on);
        CREATE TABLE thermal_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            profile_id INTEGER NOT NULL
                REFERENCES thermal_profiles (id),
            status TEXT NOT NULL
                CHECK (status IN ('watch', 'warning', 'alert',
                                  'severe', 'recovering', 'closed')),
            opened_on TEXT NOT NULL,
            peak_dhw REAL NOT NULL DEFAULT 0 CHECK (peak_dhw >= 0),
            peak_level TEXT NOT NULL
                CHECK (peak_level IN ('watch', 'warning', 'alert',
                                      'severe')),
            peak_on TEXT NOT NULL,
            closed_on TEXT,
            close_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (peak_on >= opened_on),
            CHECK (status != 'closed' OR closed_on IS NOT NULL),
            CHECK (closed_on IS NULL OR closed_on >= opened_on)
        );
        CREATE UNIQUE INDEX thermal_event_open_idx
            ON thermal_events (tank_code) WHERE status != 'closed';
        CREATE TABLE thermal_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id INTEGER NOT NULL REFERENCES thermal_events (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('shade', 'lighting-reduction',
                                'chiller-boost', 'water-change',
                                'feeding-reduction',
                                'relocate-sensitive',
                                'increased-monitoring')),
            status TEXT NOT NULL DEFAULT 'planned'
                CHECK (status IN ('planned', 'done', 'skipped')),
            destination_tank_code TEXT REFERENCES tanks (code),
            planned_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            planned_by TEXT NOT NULL,
            done_on TEXT,
            done_by TEXT NOT NULL DEFAULT '',
            skip_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (due_on >= planned_on),
            CHECK (kind != 'relocate-sensitive'
                   OR destination_tank_code IS NOT NULL),
            CHECK (status != 'done' OR done_on IS NOT NULL),
            CHECK (status != 'skipped' OR skip_reason != '')
        );
        CREATE INDEX thermal_actions_event_idx
            ON thermal_actions (event_id, status);
        CREATE TABLE bleaching_surveys (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id INTEGER NOT NULL REFERENCES thermal_events (id),
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            surveyed_on TEXT NOT NULL,
            surveyed_by TEXT NOT NULL,
            colonies_surveyed INTEGER NOT NULL
                CHECK (colonies_surveyed >= 1),
            colonies_paled INTEGER NOT NULL DEFAULT 0
                CHECK (colonies_paled >= 0),
            colonies_bleached INTEGER NOT NULL DEFAULT 0
                CHECK (colonies_bleached >= 0),
            bleached_percent REAL NOT NULL
                CHECK (bleached_percent BETWEEN 0 AND 100),
            severity_grade TEXT NOT NULL
                CHECK (severity_grade IN ('none', 'mild',
                                          'moderate', 'severe')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (colonies_paled + colonies_bleached
                   <= colonies_surveyed)
        );
        CREATE INDEX bleaching_surveys_event_idx
            ON bleaching_surveys (event_id, surveyed_on);
        """,
    )
)

MIGRATIONS.append(
    (
        74,
        """
        CREATE TABLE structural_panels (
            code TEXT PRIMARY KEY,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            material TEXT NOT NULL
                CHECK (material IN ('acrylic', 'glass',
                                    'polycarbonate')),
            position TEXT NOT NULL
                CHECK (position IN ('front', 'back', 'left',
                                    'right', 'bottom', 'tunnel',
                                    'dome')),
            width_m REAL NOT NULL CHECK (width_m > 0),
            height_m REAL NOT NULL CHECK (height_m > 0),
            thickness_mm REAL NOT NULL CHECK (thickness_mm > 0),
            water_depth_m REAL NOT NULL CHECK (water_depth_m > 0),
            installed_on TEXT NOT NULL,
            manufacturer TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'in-service'
                CHECK (status IN ('in-service', 'replaced',
                                  'removed')),
            successor_of TEXT REFERENCES structural_panels (code),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX panel_position_active_idx
            ON structural_panels (tank_code, position)
            WHERE status = 'in-service';
        CREATE TABLE panel_inspections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            panel_code TEXT NOT NULL
                REFERENCES structural_panels (code),
            inspected_on TEXT NOT NULL,
            inspected_by TEXT NOT NULL,
            crazing INTEGER NOT NULL DEFAULT 0
                CHECK (crazing BETWEEN 0 AND 5),
            scratching INTEGER NOT NULL DEFAULT 0
                CHECK (scratching BETWEEN 0 AND 5),
            seam INTEGER NOT NULL DEFAULT 0
                CHECK (seam BETWEEN 0 AND 5),
            deflection_mm REAL NOT NULL DEFAULT 0
                CHECK (deflection_mm >= 0),
            deflection_limit_mm REAL NOT NULL
                CHECK (deflection_limit_mm > 0),
            leak_signs INTEGER NOT NULL DEFAULT 0
                CHECK (leak_signs IN (0, 1)),
            condition_score INTEGER NOT NULL
                CHECK (condition_score BETWEEN 0 AND 100),
            grade TEXT NOT NULL
                CHECK (grade IN ('sound', 'watch', 'repair',
                                 'urgent')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX panel_inspections_panel_idx
            ON panel_inspections (panel_code, inspected_on);
        CREATE TABLE panel_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            panel_code TEXT NOT NULL
                REFERENCES structural_panels (code),
            inspection_id INTEGER
                REFERENCES panel_inspections (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('polish', 'reseam',
                                'structural-engineer', 'drain-down',
                                'replace-panel')),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed')),
            opened_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            work_notes TEXT NOT NULL DEFAULT '',
            closed_on TEXT,
            closed_by_inspection_id INTEGER
                REFERENCES panel_inspections (id),
            successor_panel_code TEXT
                REFERENCES structural_panels (code),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (due_on >= opened_on),
            CHECK (status != 'closed' OR closed_on IS NOT NULL)
        );
        CREATE UNIQUE INDEX panel_action_open_idx
            ON panel_actions (panel_code) WHERE status = 'open';
        """,
    )
)


MIGRATIONS.append(
    (
        75,
        """
        CREATE TABLE ozone_systems (
            code TEXT PRIMARY KEY,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            capacity_g_h REAL NOT NULL CHECK (capacity_g_h > 0),
            contactor_litres REAL NOT NULL
                CHECK (contactor_litres > 0),
            carbon_polishing INTEGER NOT NULL DEFAULT 1
                CHECK (carbon_polishing IN (0, 1)),
            orp_min_mv REAL NOT NULL,
            orp_max_mv REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'standby'
                CHECK (status IN ('running', 'standby', 'tripped',
                                  'maintenance', 'decommissioned')),
            installed_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (orp_min_mv < orp_max_mv)
        );
        CREATE INDEX ozone_systems_tank_idx
            ON ozone_systems (tank_code, status);
        CREATE TABLE ozone_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            system_code TEXT NOT NULL
                REFERENCES ozone_systems (code),
            read_on TEXT NOT NULL,
            read_by TEXT NOT NULL,
            orp_mv REAL NOT NULL CHECK (orp_mv >= 0),
            residual_mg_l REAL NOT NULL CHECK (residual_mg_l >= 0),
            dose_g_h REAL NOT NULL DEFAULT 0
                CHECK (dose_g_h >= 0),
            dose_mg_l_h REAL NOT NULL DEFAULT 0
                CHECK (dose_mg_l_h >= 0),
            verdict TEXT NOT NULL
                CHECK (verdict IN ('in-band', 'orp-low', 'orp-high',
                                   'residual-high', 'trip')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX ozone_readings_system_idx
            ON ozone_readings (system_code, read_on);
        CREATE TABLE ozone_interlock_tests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            system_code TEXT NOT NULL
                REFERENCES ozone_systems (code),
            tested_on TEXT NOT NULL,
            tested_by TEXT NOT NULL,
            flow_switch INTEGER NOT NULL CHECK (flow_switch IN (0, 1)),
            residual_sensor INTEGER NOT NULL
                CHECK (residual_sensor IN (0, 1)),
            carbon_bed INTEGER NOT NULL CHECK (carbon_bed IN (0, 1)),
            vent_destruct INTEGER NOT NULL
                CHECK (vent_destruct IN (0, 1)),
            passed INTEGER NOT NULL CHECK (passed IN (0, 1)),
            failed_checks TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (passed = (flow_switch AND residual_sensor
                             AND carbon_bed AND vent_destruct))
        );
        CREATE INDEX ozone_tests_system_idx
            ON ozone_interlock_tests (system_code, tested_on);
        CREATE TABLE ozone_incidents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            system_code TEXT NOT NULL
                REFERENCES ozone_systems (code),
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            tripped_on TEXT NOT NULL,
            cause TEXT NOT NULL,
            reading_id INTEGER REFERENCES ozone_readings (id),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed')),
            root_cause TEXT NOT NULL DEFAULT '',
            restarted_on TEXT,
            approved_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'closed'
                   OR (restarted_on IS NOT NULL
                       AND approved_by != ''
                       AND root_cause != '')),
            CHECK (restarted_on IS NULL
                   OR restarted_on >= tripped_on)
        );
        CREATE UNIQUE INDEX ozone_incident_open_idx
            ON ozone_incidents (system_code) WHERE status = 'open';
        """,
    )
)


MIGRATIONS.append(
    (
        76,
        """
        CREATE TABLE uv_units (
            code TEXT PRIMARY KEY,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            lamp_count INTEGER NOT NULL
                CHECK (lamp_count BETWEEN 1 AND 64),
            lamp_watts_each REAL NOT NULL CHECK (lamp_watts_each > 0),
            chamber_litres REAL NOT NULL CHECK (chamber_litres > 0),
            min_flow_lph REAL NOT NULL CHECK (min_flow_lph > 0),
            rated_flow_lph REAL CHECK (rated_flow_lph > 0),
            target_class TEXT NOT NULL
                CHECK (target_class IN ('clarifying', 'disinfection',
                                        'protozoa')),
            target_dose_mj_cm2 REAL NOT NULL
                CHECK (target_dose_mj_cm2 > 0),
            pre_filtration INTEGER NOT NULL DEFAULT 0
                CHECK (pre_filtration IN (0, 1)),
            quartz_sleeve INTEGER NOT NULL DEFAULT 1
                CHECK (quartz_sleeve IN (0, 1)),
            ballast_type TEXT NOT NULL DEFAULT 'electronic'
                CHECK (ballast_type IN ('electronic', 'magnetic')),
            rated_lamp_life_hours INTEGER NOT NULL
                CHECK (rated_lamp_life_hours > 0),
            design_uvt_percent REAL NOT NULL
                CHECK (design_uvt_percent BETWEEN 1 AND 100),
            status TEXT NOT NULL DEFAULT 'standby'
                CHECK (status IN ('running', 'standby', 'degraded',
                                  'tripped', 'maintenance',
                                  'decommissioned')),
            installed_on TEXT NOT NULL,
            lamp_installed_on TEXT NOT NULL,
            lamp_hours REAL NOT NULL DEFAULT 0 CHECK (lamp_hours >= 0),
            last_sleeve_cleaned_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (target_class != 'protozoa' OR pre_filtration = 1)
        );
        CREATE INDEX uv_units_tank_idx ON uv_units (tank_code, status);
        CREATE TABLE uv_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_code TEXT NOT NULL REFERENCES uv_units (code),
            read_on TEXT NOT NULL,
            read_by TEXT NOT NULL,
            flow_lph REAL NOT NULL CHECK (flow_lph >= 0),
            uvt_percent REAL NOT NULL
                CHECK (uvt_percent BETWEEN 1 AND 100),
            lamp_hours REAL NOT NULL CHECK (lamp_hours >= 0),
            lamps_on INTEGER NOT NULL CHECK (lamps_on IN (0, 1)),
            lamp_age_factor REAL NOT NULL
                CHECK (lamp_age_factor BETWEEN 0 AND 1),
            fouling_factor REAL NOT NULL
                CHECK (fouling_factor BETWEEN 0 AND 1),
            delivered_dose_mj_cm2 REAL NOT NULL
                CHECK (delivered_dose_mj_cm2 >= 0),
            target_dose_mj_cm2 REAL NOT NULL
                CHECK (target_dose_mj_cm2 > 0),
            verdict TEXT NOT NULL
                CHECK (verdict IN ('meets', 'marginal', 'under-dosed',
                                   'trip', 'lamps-off')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK ((lamps_on = 0) = (verdict = 'lamps-off'))
        );
        CREATE INDEX uv_readings_unit_idx
            ON uv_readings (unit_code, read_on);
        CREATE TABLE uv_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_code TEXT NOT NULL REFERENCES uv_units (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('sleeve-cleaning', 'lamp-replacement')),
            event_on TEXT NOT NULL,
            event_by TEXT NOT NULL,
            lamp_hours_before REAL NOT NULL
                CHECK (lamp_hours_before >= 0),
            disposal_ref TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (kind != 'lamp-replacement' OR disposal_ref != '')
        );
        CREATE INDEX uv_events_unit_idx ON uv_events (unit_code, event_on);
        CREATE TABLE uv_incidents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_code TEXT NOT NULL REFERENCES uv_units (code),
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('under-dose', 'flow-trip')),
            opened_on TEXT NOT NULL,
            cause TEXT NOT NULL,
            reading_id INTEGER REFERENCES uv_readings (id),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed')),
            resolution TEXT NOT NULL DEFAULT '',
            resolved_on TEXT,
            approved_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'closed'
                   OR (resolved_on IS NOT NULL AND resolution != '')),
            CHECK (status != 'closed' OR kind != 'flow-trip'
                   OR approved_by != ''),
            CHECK (resolved_on IS NULL OR resolved_on >= opened_on)
        );
        CREATE UNIQUE INDEX uv_incident_open_idx
            ON uv_incidents (unit_code) WHERE status = 'open';
        """,
    )
)


MIGRATIONS.append(
    (
        77,
        """
        CREATE TABLE rodi_units (
            code TEXT PRIMARY KEY,
            membrane_class TEXT NOT NULL
                CHECK (membrane_class IN ('tap-water', 'brackish',
                                          'seawater')),
            membrane_count INTEGER NOT NULL
                CHECK (membrane_count BETWEEN 1 AND 64),
            membrane_size_inches REAL NOT NULL
                CHECK (membrane_size_inches BETWEEN 1 AND 12),
            rated_flow_lph REAL NOT NULL CHECK (rated_flow_lph > 0),
            rated_recovery_percent REAL NOT NULL
                CHECK (rated_recovery_percent BETWEEN 5 AND 90),
            sediment_micron REAL NOT NULL
                CHECK (sediment_micron BETWEEN 0.1 AND 100),
            carbon_micron REAL NOT NULL
                CHECK (carbon_micron BETWEEN 0.1 AND 100),
            carbon_volume_litres REAL NOT NULL
                CHECK (carbon_volume_litres > 0),
            resin_volume_litres REAL NOT NULL
                CHECK (resin_volume_litres > 0),
            resin_capacity_eq REAL NOT NULL
                CHECK (resin_capacity_eq > 0),
            resin_consumed_eq REAL NOT NULL DEFAULT 0
                CHECK (resin_consumed_eq >= 0),
            carbon_chlorine_consumed_g REAL NOT NULL DEFAULT 0
                CHECK (carbon_chlorine_consumed_g >= 0),
            storage_capacity_litres REAL NOT NULL
                CHECK (storage_capacity_litres > 0),
            storage_level_litres REAL NOT NULL DEFAULT 0
                CHECK (storage_level_litres >= 0),
            baseline_rejection_percent REAL
                CHECK (baseline_rejection_percent BETWEEN 50 AND 100),
            total_product_litres REAL NOT NULL DEFAULT 0
                CHECK (total_product_litres >= 0),
            status TEXT NOT NULL DEFAULT 'standby'
                CHECK (status IN ('running', 'standby', 'degraded',
                                  'maintenance', 'decommissioned')),
            installed_on TEXT NOT NULL,
            membrane_installed_on TEXT NOT NULL,
            resin_installed_on TEXT NOT NULL,
            prefilter_installed_on TEXT NOT NULL,
            carbon_installed_on TEXT NOT NULL,
            last_sanitized_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (storage_level_litres <= storage_capacity_litres),
            CHECK (membrane_class != 'seawater'
                   OR rated_recovery_percent BETWEEN 25 AND 55),
            CHECK (membrane_class != 'brackish'
                   OR rated_recovery_percent BETWEEN 50 AND 85),
            CHECK (membrane_class != 'tap-water'
                   OR rated_recovery_percent BETWEEN 15 AND 75)
        );
        CREATE INDEX rodi_units_status_idx ON rodi_units (status);
        CREATE TABLE rodi_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_code TEXT NOT NULL REFERENCES rodi_units (code),
            read_on TEXT NOT NULL,
            read_by TEXT NOT NULL,
            feed_tds_ppm REAL NOT NULL CHECK (feed_tds_ppm > 0),
            product_tds_ppm REAL NOT NULL
                CHECK (product_tds_ppm >= 0),
            di_tds_ppm REAL NOT NULL CHECK (di_tds_ppm >= 0),
            feed_pressure_bar REAL NOT NULL
                CHECK (feed_pressure_bar > 0),
            prefilter_pressure_drop_bar REAL
                CHECK (prefilter_pressure_drop_bar >= 0),
            temperature_c REAL NOT NULL
                CHECK (temperature_c BETWEEN 0 AND 45),
            product_flow_lph REAL NOT NULL
                CHECK (product_flow_lph > 0),
            feed_flow_lph REAL CHECK (feed_flow_lph > 0),
            product_volume_litres REAL NOT NULL
                CHECK (product_volume_litres >= 0),
            feed_chlorine_mg_l REAL
                CHECK (feed_chlorine_mg_l >= 0),
            rejection_percent REAL NOT NULL
                CHECK (rejection_percent BETWEEN 0 AND 100),
            normalized_flow_lph REAL NOT NULL
                CHECK (normalized_flow_lph > 0),
            recovery_percent REAL
                CHECK (recovery_percent BETWEEN 0 AND 100),
            resin_consumed_eq REAL NOT NULL
                CHECK (resin_consumed_eq >= 0),
            resin_remaining_percent REAL NOT NULL
                CHECK (resin_remaining_percent BETWEEN 0 AND 100),
            carbon_remaining_percent REAL NOT NULL
                CHECK (carbon_remaining_percent BETWEEN 0 AND 100),
            storage_level_after_litres REAL NOT NULL
                CHECK (storage_level_after_litres >= 0),
            verdict TEXT NOT NULL
                CHECK (verdict IN ('fit', 'marginal',
                                   'resin-breakthrough',
                                   'membrane-failure',
                                   'prefilter-clogged',
                                   'chlorine-breakthrough')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (product_tds_ppm <= feed_tds_ppm),
            CHECK (di_tds_ppm <= product_tds_ppm + 0.5)
        );
        CREATE INDEX rodi_readings_unit_idx
            ON rodi_readings (unit_code, read_on);
        CREATE TABLE rodi_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_code TEXT NOT NULL REFERENCES rodi_units (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('resin-change',
                                'membrane-replacement',
                                'membrane-cleaning',
                                'prefilter-change',
                                'carbon-change',
                                'sanitization')),
            event_on TEXT NOT NULL,
            event_by TEXT NOT NULL,
            normalized_flow_before_lph REAL
                CHECK (normalized_flow_before_lph > 0),
            normalized_flow_after_lph REAL
                CHECK (normalized_flow_after_lph > 0),
            flow_recovery_percent REAL
                CHECK (flow_recovery_percent > 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (kind != 'membrane-cleaning'
                   OR (normalized_flow_before_lph IS NOT NULL
                       AND normalized_flow_after_lph IS NOT NULL
                       AND flow_recovery_percent IS NOT NULL))
        );
        CREATE INDEX rodi_events_unit_idx
            ON rodi_events (unit_code, event_on);
        CREATE TABLE rodi_incidents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_code TEXT NOT NULL REFERENCES rodi_units (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('resin-breakthrough',
                                'membrane-failure',
                                'prefilter-clogged',
                                'chlorine-breakthrough')),
            opened_on TEXT NOT NULL,
            cause TEXT NOT NULL,
            reading_id INTEGER REFERENCES rodi_readings (id),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed')),
            resolution TEXT NOT NULL DEFAULT '',
            resolved_on TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'closed'
                   OR (resolved_on IS NOT NULL AND resolution != '')),
            CHECK (resolved_on IS NULL OR resolved_on >= opened_on)
        );
        CREATE UNIQUE INDEX rodi_incident_open_idx
            ON rodi_incidents (unit_code) WHERE status = 'open';
        CREATE TABLE rodi_draws (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_code TEXT NOT NULL REFERENCES rodi_units (code),
            drawn_on TEXT NOT NULL,
            drawn_by TEXT NOT NULL,
            purpose TEXT NOT NULL
                CHECK (purpose IN ('salt-mixing', 'top-off',
                                   'rinse', 'other')),
            volume_litres REAL NOT NULL CHECK (volume_litres > 0),
            level_after_litres REAL NOT NULL
                CHECK (level_after_litres >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX rodi_draws_unit_idx
            ON rodi_draws (unit_code, drawn_on);
        """,
    )
)

MIGRATIONS.append(
    (
        78,
        """
        CREATE TABLE skimmer_units (
            code TEXT PRIMARY KEY,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('needle-wheel', 'venturi', 'beckett',
                                'air-stone')),
            rated_tank_volume_litres REAL NOT NULL
                CHECK (rated_tank_volume_litres > 0),
            neck_diameter_cm REAL NOT NULL CHECK (neck_diameter_cm > 0),
            body_diameter_cm REAL NOT NULL CHECK (body_diameter_cm > 0),
            pump_flow_lph REAL NOT NULL CHECK (pump_flow_lph > 0),
            rated_air_lph REAL NOT NULL CHECK (rated_air_lph > 0),
            cup_capacity_litres REAL NOT NULL
                CHECK (cup_capacity_litres > 0),
            cup_level_litres REAL NOT NULL DEFAULT 0
                CHECK (cup_level_litres >= 0),
            target_foam_height_cm REAL NOT NULL
                CHECK (target_foam_height_cm > 0),
            status TEXT NOT NULL DEFAULT 'standby'
                CHECK (status IN ('standby', 'running', 'degraded',
                                  'maintenance', 'decommissioned')),
            installed_on TEXT NOT NULL,
            last_cup_emptied_on TEXT NOT NULL,
            last_neck_cleaned_on TEXT NOT NULL,
            last_airline_cleaned_on TEXT NOT NULL,
            last_pump_serviced_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (neck_diameter_cm < body_diameter_cm),
            CHECK (cup_level_litres <= cup_capacity_litres)
        );
        CREATE INDEX skimmer_units_tank_idx
            ON skimmer_units (tank_code);
        CREATE INDEX skimmer_units_status_idx
            ON skimmer_units (status);
        CREATE TABLE skimmer_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_code TEXT NOT NULL REFERENCES skimmer_units (code),
            read_on TEXT NOT NULL,
            read_by TEXT NOT NULL,
            air_lph REAL NOT NULL CHECK (air_lph >= 0),
            water_flow_lph REAL NOT NULL CHECK (water_flow_lph >= 0),
            skimmate_litres REAL NOT NULL CHECK (skimmate_litres >= 0),
            period_days REAL NOT NULL CHECK (period_days > 0),
            salinity_ppt REAL NOT NULL
                CHECK (salinity_ppt BETWEEN 0 AND 60),
            foam_height_cm REAL NOT NULL CHECK (foam_height_cm >= 0),
            target_foam_height_cm REAL NOT NULL
                CHECK (target_foam_height_cm > 0),
            air_water_ratio REAL NOT NULL CHECK (air_water_ratio >= 0),
            turnover_per_day REAL NOT NULL CHECK (turnover_per_day >= 0),
            skimmate_rate_litres_day REAL NOT NULL
                CHECK (skimmate_rate_litres_day >= 0),
            salt_loss_kg REAL NOT NULL CHECK (salt_loss_kg >= 0),
            neck_loading_lph_cm2 REAL NOT NULL
                CHECK (neck_loading_lph_cm2 >= 0),
            air_health_percent REAL NOT NULL
                CHECK (air_health_percent >= 0),
            cup_level_after REAL NOT NULL CHECK (cup_level_after >= 0),
            overflow_litres REAL NOT NULL CHECK (overflow_litres >= 0),
            verdict TEXT NOT NULL
                CHECK (verdict IN ('fit', 'marginal', 'air-loss',
                                   'cup-overflow', 'over-skimming',
                                   'under-skimming')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK ((overflow_litres > 0) = (verdict = 'cup-overflow'))
        );
        CREATE INDEX skimmer_readings_unit_idx
            ON skimmer_readings (unit_code, read_on);
        CREATE TABLE skimmer_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_code TEXT NOT NULL REFERENCES skimmer_units (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('cup-empty', 'neck-clean',
                                'pump-service', 'airline-clean',
                                'adjustment')),
            event_on TEXT NOT NULL,
            event_by TEXT NOT NULL,
            cup_level_before REAL NOT NULL CHECK (cup_level_before >= 0),
            foam_height_after_cm REAL
                CHECK (foam_height_after_cm IS NULL
                       OR foam_height_after_cm > 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (kind != 'adjustment'
                   OR foam_height_after_cm IS NOT NULL)
        );
        CREATE INDEX skimmer_events_unit_idx
            ON skimmer_events (unit_code, event_on);
        CREATE TABLE skimmer_incidents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_code TEXT NOT NULL REFERENCES skimmer_units (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('air-loss', 'cup-overflow',
                                'over-skimming', 'under-skimming')),
            opened_on TEXT NOT NULL,
            cause TEXT NOT NULL,
            reading_id INTEGER REFERENCES skimmer_readings (id),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed')),
            resolution TEXT NOT NULL DEFAULT '',
            resolved_on TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'closed'
                   OR (resolved_on IS NOT NULL AND resolution != '')),
            CHECK (resolved_on IS NULL OR resolved_on >= opened_on)
        );
        CREATE UNIQUE INDEX skimmer_incident_open_idx
            ON skimmer_incidents (unit_code) WHERE status = 'open';
        """,
    )
)

MIGRATIONS.append(
    (
        79,
        """
        CREATE TABLE alkalinity_systems (
            code TEXT PRIMARY KEY,
            tank_code TEXT NOT NULL REFERENCES tanks (code),
            method TEXT NOT NULL
                CHECK (method IN ('calcium-reactor', 'kalkwasser',
                                  'two-part')),
            target_alk_dkh REAL NOT NULL
                CHECK (target_alk_dkh BETWEEN 6 AND 12),
            target_calcium_ppm REAL NOT NULL
                CHECK (target_calcium_ppm BETWEEN 350 AND 500),
            demand_dkh_day REAL NOT NULL CHECK (demand_dkh_day > 0),
            consumable_kind TEXT NOT NULL
                CHECK (consumable_kind IN ('media', 'kalk', 'solution')),
            consumable_unit TEXT NOT NULL
                CHECK (consumable_unit IN ('kg', 'litres')),
            consumable_capacity REAL NOT NULL
                CHECK (consumable_capacity > 0),
            consumable_level REAL NOT NULL CHECK (consumable_level >= 0),
            chamber_volume_litres REAL
                CHECK (chamber_volume_litres IS NULL
                       OR chamber_volume_litres > 0),
            co2_cylinder_kg REAL
                CHECK (co2_cylinder_kg IS NULL OR co2_cylinder_kg > 0),
            co2_remaining_kg REAL
                CHECK (co2_remaining_kg IS NULL
                       OR co2_remaining_kg >= 0),
            evaporation_litres_day REAL
                CHECK (evaporation_litres_day IS NULL
                       OR evaporation_litres_day > 0),
            solution_meq_per_litre REAL
                CHECK (solution_meq_per_litre IS NULL
                       OR solution_meq_per_litre > 0),
            status TEXT NOT NULL DEFAULT 'standby'
                CHECK (status IN ('standby', 'running', 'degraded',
                                  'maintenance', 'decommissioned')),
            installed_on TEXT NOT NULL,
            last_refill_on TEXT NOT NULL,
            last_probe_calibrated_on TEXT NOT NULL,
            last_pump_calibrated_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (consumable_level <= consumable_capacity),
            CHECK (method != 'calcium-reactor'
                   OR (chamber_volume_litres IS NOT NULL
                       AND co2_cylinder_kg IS NOT NULL)),
            CHECK (method != 'kalkwasser'
                   OR evaporation_litres_day IS NOT NULL),
            CHECK (method != 'two-part'
                   OR solution_meq_per_litre IS NOT NULL)
        );
        CREATE INDEX alkalinity_systems_tank_idx
            ON alkalinity_systems (tank_code);
        CREATE INDEX alkalinity_systems_status_idx
            ON alkalinity_systems (status);
        CREATE TABLE alkalinity_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            system_code TEXT NOT NULL REFERENCES alkalinity_systems (code),
            read_on TEXT NOT NULL,
            read_by TEXT NOT NULL,
            alk_dkh REAL NOT NULL CHECK (alk_dkh >= 0),
            calcium_ppm REAL NOT NULL CHECK (calcium_ppm >= 0),
            magnesium_ppm REAL
                CHECK (magnesium_ppm IS NULL OR magnesium_ppm >= 0),
            ph REAL NOT NULL CHECK (ph BETWEEN 5 AND 10),
            effluent_alk_dkh REAL
                CHECK (effluent_alk_dkh IS NULL
                       OR effluent_alk_dkh >= 0),
            effluent_flow_lph REAL
                CHECK (effluent_flow_lph IS NULL
                       OR effluent_flow_lph >= 0),
            chamber_ph REAL
                CHECK (chamber_ph IS NULL
                       OR chamber_ph BETWEEN 4 AND 10),
            co2_bubbles_per_min REAL
                CHECK (co2_bubbles_per_min IS NULL
                       OR co2_bubbles_per_min >= 0),
            dose_litres_day REAL
                CHECK (dose_litres_day IS NULL
                       OR dose_litres_day >= 0),
            period_days REAL NOT NULL CHECK (period_days > 0),
            demand_dkh_day REAL NOT NULL CHECK (demand_dkh_day > 0),
            target_alk_dkh REAL NOT NULL CHECK (target_alk_dkh > 0),
            delivery_dkh_day REAL NOT NULL,
            balance_dkh_day REAL NOT NULL,
            projected_alk_7d_dkh REAL NOT NULL,
            consumable_used REAL NOT NULL CHECK (consumable_used >= 0),
            co2_used_kg REAL NOT NULL CHECK (co2_used_kg >= 0),
            verdict TEXT NOT NULL
                CHECK (verdict IN ('fit', 'marginal', 'under-delivery',
                                   'over-delivery',
                                   'consumable-exhausted', 'ph-risk')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX alkalinity_readings_system_idx
            ON alkalinity_readings (system_code, read_on);
        CREATE TABLE alkalinity_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            system_code TEXT NOT NULL REFERENCES alkalinity_systems (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('refill', 'co2-change',
                                'probe-calibration',
                                'pump-calibration', 'adjustment')),
            event_on TEXT NOT NULL,
            event_by TEXT NOT NULL,
            amount REAL CHECK (amount IS NULL OR amount > 0),
            level_before REAL NOT NULL CHECK (level_before >= 0),
            new_demand_dkh_day REAL
                CHECK (new_demand_dkh_day IS NULL
                       OR new_demand_dkh_day > 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (kind != 'refill' OR amount IS NOT NULL),
            CHECK (kind != 'adjustment'
                   OR new_demand_dkh_day IS NOT NULL)
        );
        CREATE INDEX alkalinity_events_system_idx
            ON alkalinity_events (system_code, event_on);
        CREATE TABLE alkalinity_incidents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            system_code TEXT NOT NULL REFERENCES alkalinity_systems (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('under-delivery', 'over-delivery',
                                'consumable-exhausted', 'ph-risk')),
            opened_on TEXT NOT NULL,
            cause TEXT NOT NULL,
            reading_id INTEGER REFERENCES alkalinity_readings (id),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed')),
            resolution TEXT NOT NULL DEFAULT '',
            resolved_on TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'closed'
                   OR (resolved_on IS NOT NULL AND resolution != '')),
            CHECK (resolved_on IS NULL OR resolved_on >= opened_on)
        );
        CREATE UNIQUE INDEX alkalinity_incident_open_idx
            ON alkalinity_incidents (system_code) WHERE status = 'open';
        """,
    )
)

MIGRATIONS.append(
    (
        80,
        """
        CREATE TABLE generators (
            code TEXT PRIMARY KEY,
            fuel_type TEXT NOT NULL
                CHECK (fuel_type IN ('diesel', 'natural-gas', 'propane')),
            rated_kw REAL NOT NULL CHECK (rated_kw > 0),
            derating_percent REAL NOT NULL DEFAULT 0
                CHECK (derating_percent BETWEEN 0 AND 60),
            nominal_voltage_v REAL NOT NULL CHECK (nominal_voltage_v > 0),
            nominal_frequency_hz REAL NOT NULL
                CHECK (nominal_frequency_hz > 0),
            fuel_capacity_litres REAL
                CHECK (fuel_capacity_litres IS NULL
                       OR fuel_capacity_litres > 0),
            fuel_level_litres REAL
                CHECK (fuel_level_litres IS NULL
                       OR fuel_level_litres >= 0),
            consumption_litres_per_kwh REAL NOT NULL
                CHECK (consumption_litres_per_kwh >= 0),
            ups_kwh REAL NOT NULL DEFAULT 0 CHECK (ups_kwh >= 0),
            run_hours REAL NOT NULL DEFAULT 0 CHECK (run_hours >= 0),
            last_service_run_hours REAL NOT NULL DEFAULT 0
                CHECK (last_service_run_hours >= 0),
            status TEXT NOT NULL DEFAULT 'standby'
                CHECK (status IN ('standby', 'running', 'degraded',
                                  'maintenance', 'decommissioned')),
            installed_on TEXT NOT NULL,
            last_exercised_on TEXT NOT NULL,
            last_fuel_polished_on TEXT NOT NULL,
            battery_installed_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (fuel_level_litres IS NULL
                   OR fuel_capacity_litres IS NULL
                   OR fuel_level_litres <= fuel_capacity_litres),
            CHECK (fuel_type = 'natural-gas'
                   OR fuel_capacity_litres IS NOT NULL)
        );
        CREATE INDEX generators_status_idx ON generators (status);
        CREATE TABLE power_loads (
            code TEXT PRIMARY KEY,
            generator_code TEXT NOT NULL REFERENCES generators (code),
            tank_code TEXT REFERENCES tanks (code),
            name TEXT NOT NULL,
            kw REAL NOT NULL CHECK (kw > 0),
            priority TEXT NOT NULL
                CHECK (priority IN ('critical', 'essential',
                                    'deferrable')),
            on_ups INTEGER NOT NULL DEFAULT 0 CHECK (on_ups IN (0, 1)),
            max_outage_minutes REAL
                CHECK (max_outage_minutes IS NULL
                       OR max_outage_minutes >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX power_loads_generator_idx
            ON power_loads (generator_code);
        CREATE TABLE generator_tests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            generator_code TEXT NOT NULL REFERENCES generators (code),
            tested_on TEXT NOT NULL,
            tested_by TEXT NOT NULL,
            duration_minutes REAL NOT NULL CHECK (duration_minutes > 0),
            load_kw REAL NOT NULL CHECK (load_kw >= 0),
            load_percent REAL NOT NULL CHECK (load_percent >= 0),
            start_seconds REAL NOT NULL CHECK (start_seconds >= 0),
            voltage_v REAL NOT NULL CHECK (voltage_v >= 0),
            frequency_hz REAL NOT NULL CHECK (frequency_hz >= 0),
            coolant_temp_c REAL
                CHECK (coolant_temp_c IS NULL OR coolant_temp_c >= 0),
            oil_pressure_bar REAL
                CHECK (oil_pressure_bar IS NULL
                       OR oil_pressure_bar >= 0),
            fuel_used_litres REAL NOT NULL CHECK (fuel_used_litres >= 0),
            verdict TEXT NOT NULL
                CHECK (verdict IN ('pass', 'marginal', 'fail')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX generator_tests_generator_idx
            ON generator_tests (generator_code, tested_on);
        CREATE TABLE power_outages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            generator_code TEXT NOT NULL REFERENCES generators (code),
            started_on TEXT NOT NULL,
            duration_minutes REAL NOT NULL CHECK (duration_minutes > 0),
            cause TEXT NOT NULL
                CHECK (cause IN ('grid-failure', 'planned',
                                 'equipment-fault', 'storm')),
            generator_started INTEGER NOT NULL
                CHECK (generator_started IN (0, 1)),
            load_served_kw REAL NOT NULL CHECK (load_served_kw >= 0),
            critical_kw REAL NOT NULL CHECK (critical_kw >= 0),
            fuel_used_litres REAL NOT NULL CHECK (fuel_used_litres >= 0),
            outcome TEXT NOT NULL
                CHECK (outcome IN ('served', 'partial', 'failed')),
            recorded_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK ((generator_started = 0) = (outcome = 'failed')),
            CHECK (outcome != 'partial'
                   OR load_served_kw < critical_kw),
            CHECK (outcome != 'served'
                   OR load_served_kw >= critical_kw)
        );
        CREATE INDEX power_outages_generator_idx
            ON power_outages (generator_code, started_on);
        CREATE TABLE power_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            generator_code TEXT NOT NULL REFERENCES generators (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('service', 'fuel-delivery',
                                'fuel-polish', 'battery-replacement',
                                'load-bank-test')),
            event_on TEXT NOT NULL,
            event_by TEXT NOT NULL,
            amount_litres REAL
                CHECK (amount_litres IS NULL OR amount_litres > 0),
            fuel_level_before REAL
                CHECK (fuel_level_before IS NULL
                       OR fuel_level_before >= 0),
            run_hours_at_event REAL NOT NULL
                CHECK (run_hours_at_event >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (kind != 'fuel-delivery'
                   OR amount_litres IS NOT NULL)
        );
        CREATE INDEX power_events_generator_idx
            ON power_events (generator_code, event_on);
        CREATE TABLE power_incidents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            generator_code TEXT NOT NULL REFERENCES generators (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('test-failure', 'failed-start')),
            opened_on TEXT NOT NULL,
            cause TEXT NOT NULL,
            test_id INTEGER REFERENCES generator_tests (id),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed')),
            resolution TEXT NOT NULL DEFAULT '',
            resolved_on TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'closed'
                   OR (resolved_on IS NOT NULL AND resolution != '')),
            CHECK (resolved_on IS NULL OR resolved_on >= opened_on)
        );
        CREATE UNIQUE INDEX power_incident_open_idx
            ON power_incidents (generator_code) WHERE status = 'open';
        """,
    )
)

MIGRATIONS.append(
    (
        81,
        """
        CREATE TABLE work_permits (
            code TEXT PRIMARY KEY,
            kind TEXT NOT NULL
                CHECK (kind IN ('hot-work', 'confined-space',
                                'working-at-height', 'electrical',
                                'chemical-handling', 'excavation')),
            title TEXT NOT NULL,
            exhibit_code TEXT REFERENCES exhibits (code),
            tank_code TEXT REFERENCES tanks (code),
            location TEXT NOT NULL DEFAULT '',
            requested_by TEXT NOT NULL,
            approved_by TEXT,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'approved', 'active',
                                  'suspended', 'closed', 'cancelled')),
            valid_from TEXT NOT NULL,
            valid_to TEXT NOT NULL,
            crew_size INTEGER NOT NULL DEFAULT 1 CHECK (crew_size >= 1),
            fire_watch_minutes INTEGER
                CHECK (fire_watch_minutes IS NULL
                       OR fire_watch_minutes >= 0),
            rescue_plan TEXT NOT NULL DEFAULT '',
            risk_assessment_ref TEXT NOT NULL DEFAULT '',
            activated_on TEXT,
            closed_on TEXT,
            fire_watch_observed_minutes INTEGER
                CHECK (fire_watch_observed_minutes IS NULL
                       OR fire_watch_observed_minutes >= 0),
            close_notes TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (valid_to >= valid_from),
            CHECK (approved_by IS NULL
                   OR approved_by != requested_by),
            CHECK (status = 'draft' OR status = 'cancelled'
                   OR approved_by IS NOT NULL),
            CHECK (kind NOT IN ('confined-space', 'working-at-height')
                   OR rescue_plan != ''),
            CHECK (kind != 'confined-space' OR crew_size >= 2),
            CHECK (kind != 'hot-work'
                   OR COALESCE(fire_watch_minutes, 0) >= 30),
            CHECK (status != 'closed' OR closed_on IS NOT NULL),
            CHECK (activated_on IS NULL
                   OR activated_on BETWEEN valid_from AND valid_to)
        );
        CREATE INDEX work_permits_status_idx
            ON work_permits (status, valid_to);
        CREATE INDEX work_permits_place_idx
            ON work_permits (exhibit_code, tank_code, status);
        CREATE TABLE permit_isolations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            permit_code TEXT NOT NULL REFERENCES work_permits (code),
            point TEXT NOT NULL,
            lock_number TEXT NOT NULL,
            isolated_by TEXT NOT NULL,
            isolated_on TEXT NOT NULL,
            removed_by TEXT,
            removed_on TEXT,
            created_at TEXT NOT NULL,
            CHECK ((removed_on IS NULL) = (removed_by IS NULL)),
            CHECK (removed_on IS NULL OR removed_on >= isolated_on)
        );
        CREATE UNIQUE INDEX permit_lock_open_idx
            ON permit_isolations (lock_number) WHERE removed_on IS NULL;
        CREATE TABLE permit_gas_tests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            permit_code TEXT NOT NULL REFERENCES work_permits (code),
            tested_on TEXT NOT NULL,
            oxygen_percent REAL NOT NULL
                CHECK (oxygen_percent BETWEEN 0 AND 100),
            lel_percent REAL NOT NULL CHECK (lel_percent >= 0),
            h2s_ppm REAL NOT NULL CHECK (h2s_ppm >= 0),
            co_ppm REAL NOT NULL CHECK (co_ppm >= 0),
            verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'fail')),
            tested_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX permit_gas_tests_idx
            ON permit_gas_tests (permit_code, tested_on);
        CREATE TABLE permit_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            permit_code TEXT NOT NULL REFERENCES work_permits (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('requested', 'approved', 'activated',
                                'suspended', 'resumed', 'extended',
                                'closed', 'cancelled')),
            event_on TEXT NOT NULL,
            by_whom TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX permit_events_idx
            ON permit_events (permit_code, id);
        """,
    )
)

MIGRATIONS.append(
    (
        82,
        """
        CREATE TABLE fire_assets (
            code TEXT PRIMARY KEY,
            kind TEXT NOT NULL
                CHECK (kind IN ('extinguisher', 'detector',
                                'alarm-panel', 'sprinkler-zone',
                                'emergency-light', 'fire-door',
                                'hose-reel', 'hydrant', 'smoke-vent',
                                'aed')),
            exhibit_code TEXT REFERENCES exhibits (code),
            location TEXT NOT NULL DEFAULT '',
            spec TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'in-service'
                CHECK (status IN ('in-service', 'impaired',
                                  'out-of-service', 'decommissioned')),
            installed_on TEXT NOT NULL,
            last_inspected_on TEXT NOT NULL,
            interval_days INTEGER NOT NULL CHECK (interval_days >= 1),
            consumable_expires_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (last_inspected_on >= installed_on)
        );
        CREATE INDEX fire_assets_status_idx
            ON fire_assets (status, kind);
        CREATE TABLE fire_inspections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_code TEXT NOT NULL REFERENCES fire_assets (code),
            inspected_on TEXT NOT NULL,
            inspector TEXT NOT NULL,
            inspector_result TEXT NOT NULL
                CHECK (inspector_result IN ('pass', 'fail')),
            reading REAL CHECK (reading IS NULL OR reading >= 0),
            defects_found INTEGER NOT NULL DEFAULT 0
                CHECK (defects_found >= 0),
            verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'fail')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX fire_inspections_idx
            ON fire_inspections (asset_code, inspected_on);
        CREATE TABLE fire_defects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_code TEXT NOT NULL REFERENCES fire_assets (code),
            inspection_id INTEGER REFERENCES fire_inspections (id),
            opened_on TEXT NOT NULL,
            severity TEXT NOT NULL
                CHECK (severity IN ('minor', 'major', 'critical')),
            description TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'rectified')),
            rectified_on TEXT,
            rectified_by TEXT,
            rectification TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((status = 'rectified')
                   = (rectified_on IS NOT NULL)),
            CHECK (rectified_on IS NULL
                   OR rectified_on >= opened_on)
        );
        CREATE INDEX fire_defects_idx
            ON fire_defects (asset_code, status, severity);
        CREATE TABLE fire_impairments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_code TEXT NOT NULL REFERENCES fire_assets (code),
            started_on TEXT NOT NULL,
            reason TEXT NOT NULL,
            fire_watch_by TEXT NOT NULL DEFAULT '',
            restored_on TEXT,
            restored_by TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK ((restored_on IS NULL) = (restored_by IS NULL)),
            CHECK (restored_on IS NULL OR restored_on >= started_on)
        );
        CREATE UNIQUE INDEX fire_impairment_open_idx
            ON fire_impairments (asset_code)
            WHERE restored_on IS NULL;
        """,
    )
)

MIGRATIONS.append(
    (
        83,
        """
        CREATE TABLE vehicles (
            code TEXT PRIMARY KEY,
            kind TEXT NOT NULL
                CHECK (kind IN ('van', 'truck', 'boat', 'forklift',
                                'trailer', 'atv')),
            registration TEXT NOT NULL DEFAULT '',
            capacity_kg REAL NOT NULL DEFAULT 0
                CHECK (capacity_kg >= 0),
            seats INTEGER NOT NULL DEFAULT 1 CHECK (seats >= 0),
            fuel_type TEXT NOT NULL DEFAULT 'diesel'
                CHECK (fuel_type IN ('diesel', 'petrol', 'electric',
                                     'none')),
            meter_value REAL NOT NULL DEFAULT 0
                CHECK (meter_value >= 0),
            expected_consumption_per_100 REAL
                CHECK (expected_consumption_per_100 IS NULL
                       OR expected_consumption_per_100 > 0),
            service_interval_meter REAL NOT NULL
                CHECK (service_interval_meter > 0),
            service_interval_days INTEGER NOT NULL
                CHECK (service_interval_days >= 1),
            last_service_on TEXT NOT NULL,
            last_service_meter REAL NOT NULL
                CHECK (last_service_meter >= 0),
            insurance_expires_on TEXT,
            inspection_expires_on TEXT,
            status TEXT NOT NULL DEFAULT 'in-service'
                CHECK (status IN ('in-service', 'out-of-service',
                                  'decommissioned')),
            acquired_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE drivers (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            licence_categories TEXT NOT NULL,
            licence_expires_on TEXT NOT NULL,
            medical_expires_on TEXT,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'inactive')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE vehicle_trips (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            vehicle_code TEXT NOT NULL REFERENCES vehicles (code),
            driver_code TEXT NOT NULL REFERENCES drivers (code),
            purpose TEXT NOT NULL
                CHECK (purpose IN ('animal-collection', 'feed-run',
                                   'maintenance', 'visitor-shuttle',
                                   'dive-support', 'general')),
            destination TEXT NOT NULL DEFAULT '',
            departed_on TEXT NOT NULL,
            returned_on TEXT,
            start_meter REAL NOT NULL CHECK (start_meter >= 0),
            end_meter REAL CHECK (end_meter IS NULL
                                  OR end_meter >= start_meter),
            distance REAL CHECK (distance IS NULL OR distance >= 0),
            fuel_litres REAL CHECK (fuel_litres IS NULL
                                    OR fuel_litres >= 0),
            consumption_per_100 REAL
                CHECK (consumption_per_100 IS NULL
                       OR consumption_per_100 >= 0),
            consumption_flagged INTEGER NOT NULL DEFAULT 0
                CHECK (consumption_flagged IN (0, 1)),
            load_kg REAL NOT NULL DEFAULT 0 CHECK (load_kg >= 0),
            passengers INTEGER NOT NULL DEFAULT 0
                CHECK (passengers >= 0),
            status TEXT NOT NULL DEFAULT 'out'
                CHECK (status IN ('out', 'returned', 'cancelled')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((status = 'returned') = (returned_on IS NOT NULL)),
            CHECK (returned_on IS NULL
                   OR returned_on >= departed_on)
        );
        CREATE UNIQUE INDEX vehicle_trip_out_idx
            ON vehicle_trips (vehicle_code) WHERE status = 'out';
        CREATE UNIQUE INDEX driver_trip_out_idx
            ON vehicle_trips (driver_code) WHERE status = 'out';
        CREATE TABLE vehicle_checks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            vehicle_code TEXT NOT NULL REFERENCES vehicles (code),
            checked_on TEXT NOT NULL,
            checked_by TEXT NOT NULL,
            failed_items TEXT NOT NULL DEFAULT '',
            verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'fail')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK ((verdict = 'fail') = (failed_items != ''))
        );
        CREATE TABLE vehicle_defects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            vehicle_code TEXT NOT NULL REFERENCES vehicles (code),
            check_id INTEGER REFERENCES vehicle_checks (id),
            opened_on TEXT NOT NULL,
            item TEXT NOT NULL,
            safety_critical INTEGER NOT NULL DEFAULT 0
                CHECK (safety_critical IN (0, 1)),
            description TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'rectified')),
            rectified_on TEXT,
            rectified_by TEXT,
            rectification TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((status = 'rectified')
                   = (rectified_on IS NOT NULL)),
            CHECK (rectified_on IS NULL
                   OR rectified_on >= opened_on)
        );
        CREATE INDEX vehicle_defects_idx
            ON vehicle_defects (vehicle_code, status);
        CREATE TABLE vehicle_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            vehicle_code TEXT NOT NULL REFERENCES vehicles (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('service', 'repair', 'inspection',
                                'insurance-renewal')),
            event_on TEXT NOT NULL,
            meter_value REAL NOT NULL CHECK (meter_value >= 0),
            cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cost_cents >= 0),
            new_expiry_on TEXT,
            provider TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (kind NOT IN ('inspection', 'insurance-renewal')
                   OR new_expiry_on IS NOT NULL)
        );
        CREATE INDEX vehicle_events_idx
            ON vehicle_events (vehicle_code, event_on);
        """,
    )
)


MIGRATIONS.append(
    (
        84,
        """
        CREATE TABLE access_zones (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            sensitivity TEXT NOT NULL DEFAULT 'staff'
                CHECK (sensitivity IN ('public', 'staff',
                                       'restricted', 'critical')),
            exhibit_code TEXT REFERENCES exhibits (code),
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE locks (
            code TEXT PRIMARY KEY,
            zone_code TEXT NOT NULL REFERENCES access_zones (code),
            location TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'mechanical'
                CHECK (kind IN ('mechanical', 'electronic', 'padlock',
                                'cabinet', 'safe')),
            status TEXT NOT NULL DEFAULT 'in-service'
                CHECK (status IN ('in-service', 'faulty',
                                  'rekey-required', 'decommissioned')),
            installed_on TEXT NOT NULL,
            last_rekeyed_on TEXT NOT NULL,
            rekey_interval_days INTEGER NOT NULL
                CHECK (rekey_interval_days >= 30),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (last_rekeyed_on >= installed_on)
        );
        CREATE INDEX locks_zone_idx ON locks (zone_code, status);
        CREATE TABLE key_copies (
            code TEXT PRIMARY KEY,
            level TEXT NOT NULL DEFAULT 'change'
                CHECK (level IN ('change', 'sub-master', 'master',
                                 'grand-master')),
            lock_code TEXT REFERENCES locks (code),
            zone_code TEXT REFERENCES access_zones (code),
            serial TEXT NOT NULL DEFAULT '',
            cabinet_location TEXT NOT NULL DEFAULT 'key cabinet',
            status TEXT NOT NULL DEFAULT 'in-cabinet'
                CHECK (status IN ('in-cabinet', 'issued', 'damaged',
                                  'lost', 'destroyed')),
            cut_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((level = 'change') = (lock_code IS NOT NULL)),
            CHECK ((level != 'change') = (zone_code IS NOT NULL))
        );
        CREATE INDEX key_copies_lock_idx ON key_copies (lock_code, status);
        CREATE TABLE key_issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key_code TEXT NOT NULL REFERENCES key_copies (code),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            issued_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            returned_on TEXT,
            status TEXT NOT NULL DEFAULT 'issued'
                CHECK (status IN ('issued', 'returned', 'lost')),
            purpose TEXT NOT NULL DEFAULT '',
            condition_on_return TEXT
                CHECK (condition_on_return IS NULL
                       OR condition_on_return IN ('ok', 'damaged')),
            issued_by TEXT NOT NULL,
            returned_to TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (due_on >= issued_on),
            CHECK ((status = 'issued') = (returned_on IS NULL)),
            CHECK (returned_on IS NULL OR returned_on >= issued_on)
        );
        CREATE UNIQUE INDEX key_issue_open_idx
            ON key_issues (key_code) WHERE status = 'issued';
        CREATE INDEX key_issues_keeper_idx
            ON key_issues (keeper_code, status);
        CREATE TABLE rekey_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lock_code TEXT NOT NULL REFERENCES locks (code),
            reason TEXT NOT NULL
                CHECK (reason IN ('lost-key', 'scheduled', 'damage',
                                  'staff-departure', 'compromise')),
            opened_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'completed', 'cancelled')),
            completed_on TEXT,
            completed_by TEXT,
            cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cost_cents >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (due_on >= opened_on),
            CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
            CHECK (completed_on IS NULL OR completed_on >= opened_on)
        );
        CREATE UNIQUE INDEX rekey_open_idx
            ON rekey_jobs (lock_code) WHERE status = 'open';
        CREATE TABLE key_audits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            zone_code TEXT REFERENCES access_zones (code),
            audited_on TEXT NOT NULL,
            auditor TEXT NOT NULL,
            expected_count INTEGER NOT NULL CHECK (expected_count >= 0),
            found_count INTEGER NOT NULL CHECK (found_count >= 0),
            missing_keys TEXT NOT NULL DEFAULT '',
            unexpected_keys TEXT NOT NULL DEFAULT '',
            verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'fail')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK ((verdict = 'pass')
                   = (missing_keys = '' AND unexpected_keys = ''))
        );
        CREATE INDEX key_audits_zone_idx
            ON key_audits (zone_code, audited_on);
        """,
    )
)


MIGRATIONS.append(
    (
        85,
        """
        CREATE TABLE found_items (
            code TEXT PRIMARY KEY,
            category TEXT NOT NULL
                CHECK (category IN ('electronics', 'documents',
                                    'cards', 'cash', 'clothing',
                                    'jewellery', 'keys', 'medication',
                                    'perishable', 'other')),
            description TEXT NOT NULL,
            distinguishing_detail TEXT NOT NULL DEFAULT '',
            found_on TEXT NOT NULL,
            found_location TEXT NOT NULL DEFAULT '',
            exhibit_code TEXT REFERENCES exhibits (code),
            found_by TEXT NOT NULL DEFAULT '',
            storage_location TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'stored'
                CHECK (status IN ('stored', 'claimed', 'disposed',
                                  'donated', 'returned-to-issuer',
                                  'destroyed')),
            retention_until TEXT NOT NULL,
            estimated_value_cents INTEGER NOT NULL DEFAULT 0
                CHECK (estimated_value_cents >= 0),
            valuable INTEGER NOT NULL DEFAULT 0
                CHECK (valuable IN (0, 1)),
            disposition TEXT
                CHECK (disposition IS NULL OR disposition IN
                       ('disposed', 'donated', 'returned-to-issuer',
                        'destroyed')),
            disposition_on TEXT,
            disposition_witness TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (retention_until >= found_on),
            CHECK ((disposition IS NULL) = (disposition_on IS NULL)),
            CHECK (status = 'stored' OR status = 'claimed'
                   OR status = disposition),
            CHECK (category != 'cash'
                   OR estimated_value_cents > 0)
        );
        CREATE INDEX found_items_status_idx
            ON found_items (status, category, retention_until);
        CREATE TABLE lost_reports (
            code TEXT PRIMARY KEY,
            category TEXT NOT NULL
                CHECK (category IN ('electronics', 'documents',
                                    'cards', 'cash', 'clothing',
                                    'jewellery', 'keys', 'medication',
                                    'perishable', 'other')),
            description TEXT NOT NULL,
            reporter_name TEXT NOT NULL,
            contact TEXT NOT NULL DEFAULT '',
            lost_on TEXT NOT NULL,
            last_seen_location TEXT NOT NULL DEFAULT '',
            exhibit_code TEXT REFERENCES exhibits (code),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'matched', 'closed',
                                  'expired')),
            matched_item_code TEXT REFERENCES found_items (code),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (status != 'matched'
                   OR matched_item_code IS NOT NULL)
        );
        CREATE INDEX lost_reports_status_idx
            ON lost_reports (status, category);
        CREATE TABLE item_claims (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_code TEXT NOT NULL REFERENCES found_items (code),
            claimant_name TEXT NOT NULL,
            claimed_on TEXT NOT NULL,
            proof_kind TEXT NOT NULL
                CHECK (proof_kind IN ('detail', 'amount', 'id',
                                      'locked')),
            outcome TEXT NOT NULL
                CHECK (outcome IN ('released', 'refused')),
            approved_by TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX item_claims_idx
            ON item_claims (item_code, outcome);
        """,
    )
)


MIGRATIONS.append(
    (
        86,
        """
        CREATE TABLE water_outlets (
            code TEXT PRIMARY KEY,
            kind TEXT NOT NULL
                CHECK (kind IN ('tap', 'shower', 'hose-bib',
                                'drinking-fountain', 'eyewash',
                                'toilet-cistern', 'expansion-vessel',
                                'calorifier')),
            supply TEXT NOT NULL
                CHECK (supply IN ('hot', 'cold', 'mixed')),
            location TEXT NOT NULL,
            exhibit_code TEXT REFERENCES exhibits (code),
            sentinel INTEGER NOT NULL DEFAULT 0
                CHECK (sentinel IN (0, 1)),
            flush_interval_days INTEGER NOT NULL DEFAULT 7
                CHECK (flush_interval_days >= 1),
            status TEXT NOT NULL DEFAULT 'in-service'
                CHECK (status IN ('in-service', 'out-of-use',
                                  'decommissioned')),
            installed_on TEXT NOT NULL,
            last_flushed_on TEXT NOT NULL,
            status_since_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (last_flushed_on >= installed_on)
        );
        CREATE INDEX water_outlets_status_idx
            ON water_outlets (status, sentinel);
        CREATE TABLE outlet_flushes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            outlet_code TEXT NOT NULL REFERENCES water_outlets (code),
            flushed_on TEXT NOT NULL,
            flushed_by TEXT NOT NULL,
            duration_minutes REAL NOT NULL
                CHECK (duration_minutes > 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX outlet_flushes_idx
            ON outlet_flushes (outlet_code, flushed_on);
        CREATE TABLE outlet_temp_checks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            outlet_code TEXT NOT NULL REFERENCES water_outlets (code),
            checked_on TEXT NOT NULL,
            checked_by TEXT NOT NULL,
            temp_c REAL NOT NULL,
            seconds_to_temp INTEGER NOT NULL DEFAULT 0
                CHECK (seconds_to_temp >= 0),
            verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'fail')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX outlet_temp_checks_idx
            ON outlet_temp_checks (outlet_code, checked_on);
        CREATE TABLE outlet_samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            outlet_code TEXT NOT NULL REFERENCES water_outlets (code),
            sampled_on TEXT NOT NULL,
            sampled_by TEXT NOT NULL DEFAULT '',
            lab_reference TEXT NOT NULL DEFAULT '',
            legionella_cfu INTEGER NOT NULL
                CHECK (legionella_cfu >= 0),
            verdict TEXT NOT NULL
                CHECK (verdict IN ('pass', 'monitor', 'fail')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX outlet_samples_idx
            ON outlet_samples (outlet_code, sampled_on);
        CREATE TABLE hygiene_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            outlet_code TEXT NOT NULL REFERENCES water_outlets (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('flush', 'descale', 'disinfect',
                                'replace-valve', 'resample',
                                'investigate', 'remove-outlet')),
            severity TEXT NOT NULL
                CHECK (severity IN ('low', 'medium', 'high',
                                    'critical')),
            reason TEXT NOT NULL,
            opened_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'completed', 'cancelled')),
            completed_on TEXT,
            completed_by TEXT,
            evidence TEXT NOT NULL DEFAULT '',
            cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cost_cents >= 0),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (due_on >= opened_on),
            CHECK ((status = 'completed')
                   = (completed_on IS NOT NULL)),
            CHECK (completed_on IS NULL
                   OR completed_on >= opened_on)
        );
        CREATE INDEX hygiene_actions_idx
            ON hygiene_actions (outlet_code, status, due_on);
        CREATE TABLE hygiene_assessments (
            code TEXT PRIMARY KEY,
            area TEXT NOT NULL,
            exhibit_code TEXT REFERENCES exhibits (code),
            assessor TEXT NOT NULL,
            risk_rating TEXT NOT NULL
                CHECK (risk_rating IN ('low', 'medium', 'high')),
            assessed_on TEXT NOT NULL,
            next_review_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'current'
                CHECK (status IN ('current', 'superseded')),
            findings TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (next_review_on > assessed_on)
        );
        CREATE UNIQUE INDEX hygiene_assessment_current_idx
            ON hygiene_assessments (area) WHERE status = 'current';
        """,
    )
)


MIGRATIONS.append(
    (
        87,
        """
        CREATE TABLE kitchen_units (
            code TEXT PRIMARY KEY,
            kind TEXT NOT NULL
                CHECK (kind IN ('fridge', 'freezer', 'hot-hold',
                                'cold-display', 'dry-store')),
            location TEXT NOT NULL,
            check_interval_days INTEGER NOT NULL DEFAULT 1
                CHECK (check_interval_days >= 1),
            status TEXT NOT NULL DEFAULT 'in-service'
                CHECK (status IN ('in-service', 'out-of-service',
                                  'decommissioned')),
            installed_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE kitchen_temp_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_code TEXT NOT NULL REFERENCES kitchen_units (code),
            logged_on TEXT NOT NULL,
            logged_by TEXT NOT NULL,
            temp_c REAL NOT NULL,
            verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'fail')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX kitchen_temp_logs_idx
            ON kitchen_temp_logs (unit_code, logged_on);
        CREATE TABLE catering_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_code TEXT NOT NULL REFERENCES kitchen_units (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('temp-excursion', 'repair',
                                'discard-stock', 'retrain')),
            severity TEXT NOT NULL
                CHECK (severity IN ('low', 'medium', 'high',
                                    'critical')),
            reason TEXT NOT NULL,
            opened_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'completed', 'cancelled')),
            completed_on TEXT,
            completed_by TEXT,
            evidence TEXT NOT NULL DEFAULT '',
            cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cost_cents >= 0),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (due_on >= opened_on),
            CHECK ((status = 'completed')
                   = (completed_on IS NOT NULL)),
            CHECK (completed_on IS NULL
                   OR completed_on >= opened_on)
        );
        CREATE INDEX catering_actions_idx
            ON catering_actions (unit_code, status, due_on);
        CREATE TABLE menu_items (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL
                CHECK (category IN ('main', 'side', 'dessert',
                                    'drink', 'kids', 'snack')),
            price_cents INTEGER NOT NULL CHECK (price_cents > 0),
            allergens TEXT NOT NULL DEFAULT '',
            free_from TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE menu_ingredients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            menu_code TEXT NOT NULL REFERENCES menu_items (code),
            ingredient TEXT NOT NULL,
            allergens TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (menu_code, ingredient)
        );
        CREATE INDEX menu_ingredients_idx
            ON menu_ingredients (menu_code);
        CREATE TABLE food_batches (
            code TEXT PRIMARY KEY,
            product TEXT NOT NULL,
            menu_code TEXT REFERENCES menu_items (code),
            unit_code TEXT REFERENCES kitchen_units (code),
            prepared_on TEXT NOT NULL,
            use_by_on TEXT NOT NULL,
            portions INTEGER NOT NULL CHECK (portions > 0),
            remaining_portions INTEGER NOT NULL
                CHECK (remaining_portions >= 0),
            unit_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (unit_cost_cents >= 0),
            status TEXT NOT NULL DEFAULT 'in-stock'
                CHECK (status IN ('in-stock', 'exhausted',
                                  'discarded')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (use_by_on >= prepared_on),
            CHECK (remaining_portions <= portions),
            CHECK ((remaining_portions = 0)
                   = (status != 'in-stock'))
        );
        CREATE INDEX food_batches_idx
            ON food_batches (status, use_by_on);
        CREATE TABLE food_batch_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_code TEXT NOT NULL REFERENCES food_batches (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('serve', 'waste', 'discard')),
            portions INTEGER NOT NULL CHECK (portions > 0),
            event_on TEXT NOT NULL,
            event_by TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            value_cents INTEGER NOT NULL DEFAULT 0
                CHECK (value_cents >= 0),
            created_at TEXT NOT NULL,
            CHECK (kind = 'serve' OR reason != '')
        );
        CREATE INDEX food_batch_events_idx
            ON food_batch_events (batch_code, event_on);
        CREATE TABLE cleaning_schedules (
            code TEXT PRIMARY KEY,
            area TEXT NOT NULL,
            task TEXT NOT NULL,
            frequency_days INTEGER NOT NULL
                CHECK (frequency_days >= 1),
            responsible TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'retired')),
            starts_on TEXT NOT NULL,
            last_done_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (last_done_on IS NULL
                   OR last_done_on >= starts_on)
        );
        CREATE TABLE cleaning_signoffs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            schedule_code TEXT NOT NULL
                REFERENCES cleaning_schedules (code),
            done_on TEXT NOT NULL,
            done_by TEXT NOT NULL,
            verified_by TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (verified_by = ''
                   OR LOWER(verified_by) != LOWER(done_by))
        );
        CREATE INDEX cleaning_signoffs_idx
            ON cleaning_signoffs (schedule_code, done_on);
        """,
    )
)


MIGRATIONS.append(
    (
        88,
        """
        CREATE TABLE carpark_zones (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('main', 'overflow', 'staff',
                                'coach', 'drop-off')),
            max_stay_minutes INTEGER NOT NULL
                CHECK (max_stay_minutes >= 15),
            overstay_cents_per_hour INTEGER NOT NULL DEFAULT 0
                CHECK (overstay_cents_per_hour >= 0),
            ev_cents_per_kwh INTEGER NOT NULL DEFAULT 0
                CHECK (ev_cents_per_kwh >= 0),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE parking_bays (
            code TEXT PRIMARY KEY,
            zone_code TEXT NOT NULL REFERENCES carpark_zones (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('standard', 'accessible', 'ev',
                                'coach', 'staff')),
            charger_kw REAL CHECK (charger_kw IS NULL
                                   OR charger_kw > 0),
            status TEXT NOT NULL DEFAULT 'in-service'
                CHECK (status IN ('in-service', 'out-of-service')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((kind = 'ev') = (charger_kw IS NOT NULL))
        );
        CREATE INDEX parking_bays_idx
            ON parking_bays (zone_code, kind, status);
        CREATE TABLE parking_permits (
            code TEXT PRIMARY KEY,
            holder TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('staff', 'annual', 'volunteer',
                                'contractor')),
            registration TEXT NOT NULL,
            issued_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (fee_cents >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'revoked')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (expires_on >= issued_on),
            CHECK (kind != 'staff' OR fee_cents = 0)
        );
        CREATE INDEX parking_permits_idx
            ON parking_permits (registration, status, expires_on);
        CREATE TABLE parking_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bay_code TEXT NOT NULL REFERENCES parking_bays (code),
            registration TEXT NOT NULL,
            vehicle_kind TEXT NOT NULL DEFAULT 'car'
                CHECK (vehicle_kind IN ('car', 'coach',
                                        'motorcycle', 'van')),
            blue_badge INTEGER NOT NULL DEFAULT 0
                CHECK (blue_badge IN (0, 1)),
            permit_code TEXT REFERENCES parking_permits (code),
            parked_on TEXT NOT NULL,
            parked_minutes INTEGER NOT NULL
                CHECK (parked_minutes BETWEEN 0 AND 1439),
            departed_on TEXT,
            departed_minutes INTEGER
                CHECK (departed_minutes IS NULL
                       OR departed_minutes BETWEEN 0 AND 1439),
            allowed_minutes INTEGER NOT NULL
                CHECK (allowed_minutes > 0),
            overstay_minutes INTEGER NOT NULL DEFAULT 0
                CHECK (overstay_minutes >= 0),
            charge_cents INTEGER NOT NULL DEFAULT 0
                CHECK (charge_cents >= 0),
            status TEXT NOT NULL DEFAULT 'parked'
                CHECK (status IN ('parked', 'departed')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((status = 'parked') = (departed_on IS NULL)),
            CHECK ((departed_on IS NULL)
                   = (departed_minutes IS NULL))
        );
        CREATE UNIQUE INDEX parking_session_bay_open_idx
            ON parking_sessions (bay_code) WHERE status = 'parked';
        CREATE UNIQUE INDEX parking_session_vehicle_open_idx
            ON parking_sessions (registration)
            WHERE status = 'parked';
        CREATE TABLE ev_charging_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL
                REFERENCES parking_sessions (id),
            bay_code TEXT NOT NULL REFERENCES parking_bays (code),
            started_on TEXT NOT NULL,
            started_minutes INTEGER NOT NULL
                CHECK (started_minutes BETWEEN 0 AND 1439),
            finished_on TEXT,
            finished_minutes INTEGER
                CHECK (finished_minutes IS NULL
                       OR finished_minutes BETWEEN 0 AND 1439),
            kwh REAL NOT NULL DEFAULT 0 CHECK (kwh >= 0),
            cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cost_cents >= 0),
            status TEXT NOT NULL DEFAULT 'charging'
                CHECK (status IN ('charging', 'finished')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((status = 'charging') = (finished_on IS NULL)),
            CHECK (status = 'charging' OR kwh > 0)
        );
        CREATE UNIQUE INDEX ev_charging_open_idx
            ON ev_charging_sessions (session_id)
            WHERE status = 'charging';
        CREATE TABLE coach_bookings (
            code TEXT PRIMARY KEY,
            operator TEXT NOT NULL,
            visit_on TEXT NOT NULL,
            arrival_minutes INTEGER NOT NULL
                CHECK (arrival_minutes BETWEEN 0 AND 1439),
            passengers INTEGER NOT NULL DEFAULT 0
                CHECK (passengers >= 0),
            contact TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'booked'
                CHECK (status IN ('booked', 'arrived', 'departed',
                                  'no-show', 'cancelled')),
            session_id INTEGER REFERENCES parking_sessions (id),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX coach_bookings_idx
            ON coach_bookings (visit_on, status);
        CREATE TABLE parking_incidents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bay_code TEXT NOT NULL REFERENCES parking_bays (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('accessible-misuse', 'ev-blocking',
                                'staff-bay-misuse', 'overstay',
                                'other')),
            registration TEXT NOT NULL,
            observed_on TEXT NOT NULL,
            observed_by TEXT NOT NULL DEFAULT '',
            repeat_count INTEGER NOT NULL DEFAULT 1
                CHECK (repeat_count >= 1),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'resolved')),
            resolved_on TEXT,
            resolution TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((status = 'resolved')
                   = (resolved_on IS NOT NULL)),
            CHECK (resolved_on IS NULL
                   OR resolved_on >= observed_on)
        );
        CREATE INDEX parking_incidents_idx
            ON parking_incidents (registration, kind, status);
        """,
    )
)


MIGRATIONS.append(
    (
        89,
        """
        CREATE TABLE locker_banks (
            code TEXT PRIMARY KEY,
            location TEXT NOT NULL,
            deposit_cents INTEGER NOT NULL CHECK (deposit_cents > 0),
            overdue_fee_cents_per_hour INTEGER NOT NULL DEFAULT 0
                CHECK (overdue_fee_cents_per_hour >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE lockers (
            code TEXT PRIMARY KEY,
            bank_code TEXT NOT NULL REFERENCES locker_banks (code),
            size TEXT NOT NULL DEFAULT 'medium'
                CHECK (size IN ('small', 'medium', 'large',
                                'family')),
            accessible INTEGER NOT NULL DEFAULT 0
                CHECK (accessible IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'in-service'
                CHECK (status IN ('in-service', 'out-of-service',
                                  'decommissioned')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (accessible = 0 OR size != 'small')
        );
        CREATE INDEX lockers_idx ON lockers (bank_code, status);
        CREATE TABLE locker_rentals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            locker_code TEXT NOT NULL REFERENCES lockers (code),
            renter_name TEXT NOT NULL,
            rented_on TEXT NOT NULL,
            rented_minutes INTEGER NOT NULL
                CHECK (rented_minutes BETWEEN 0 AND 1439),
            returned_on TEXT,
            returned_minutes INTEGER
                CHECK (returned_minutes IS NULL
                       OR returned_minutes BETWEEN 0 AND 1439),
            deposit_cents INTEGER NOT NULL CHECK (deposit_cents > 0),
            fee_cents INTEGER NOT NULL DEFAULT 0
                CHECK (fee_cents >= 0),
            refund_cents INTEGER NOT NULL DEFAULT 0
                CHECK (refund_cents >= 0),
            key_lost INTEGER NOT NULL DEFAULT 0
                CHECK (key_lost IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'returned',
                                  'forced-open', 'abandoned')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((status = 'active') = (returned_on IS NULL)),
            CHECK (fee_cents <= deposit_cents),
            CHECK (refund_cents <= deposit_cents - fee_cents),
            CHECK (status != 'returned'
                   OR refund_cents = deposit_cents - fee_cents)
        );
        CREATE UNIQUE INDEX locker_rental_open_idx
            ON locker_rentals (locker_code) WHERE status = 'active';
        CREATE TABLE locker_contents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rental_id INTEGER NOT NULL
                REFERENCES locker_rentals (id),
            locker_code TEXT NOT NULL REFERENCES lockers (code),
            description TEXT NOT NULL,
            valuable INTEGER NOT NULL DEFAULT 0
                CHECK (valuable IN (0, 1)),
            first_staff TEXT NOT NULL,
            second_staff TEXT NOT NULL,
            reason TEXT NOT NULL,
            opened_on TEXT NOT NULL,
            retention_until TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'held'
                CHECK (status IN ('held', 'claimed', 'disposed')),
            claimed_by TEXT,
            claimed_on TEXT,
            deposit_refund_cents INTEGER NOT NULL DEFAULT 0
                CHECK (deposit_refund_cents >= 0),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (LOWER(first_staff) != LOWER(second_staff)),
            CHECK (retention_until > opened_on),
            CHECK ((status = 'held') = (claimed_on IS NULL))
        );
        CREATE INDEX locker_contents_idx
            ON locker_contents (status, retention_until);
        CREATE TABLE cloakroom_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('coat', 'buggy', 'bag', 'umbrella',
                                'other')),
            description TEXT NOT NULL,
            owner_name TEXT NOT NULL DEFAULT '',
            checked_on TEXT NOT NULL,
            checked_minutes INTEGER NOT NULL
                CHECK (checked_minutes BETWEEN 0 AND 1439),
            status TEXT NOT NULL DEFAULT 'checked-in'
                CHECK (status IN ('checked-in', 'collected',
                                  'disposed')),
            collected_on TEXT,
            collected_minutes INTEGER
                CHECK (collected_minutes IS NULL
                       OR collected_minutes BETWEEN 0 AND 1439),
            released_by TEXT,
            second_staff TEXT,
            retention_until TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((status = 'checked-in')
                   = (collected_on IS NULL)),
            CHECK (second_staff IS NULL
                   OR LOWER(second_staff) != LOWER(released_by)),
            CHECK (retention_until > checked_on)
        );
        CREATE UNIQUE INDEX cloakroom_ticket_open_idx
            ON cloakroom_items (ticket)
            WHERE status = 'checked-in';
        CREATE INDEX cloakroom_idx
            ON cloakroom_items (status, retention_until);
        """,
    )
)


MIGRATIONS.append(
    (
        90,
        """
        CREATE TABLE touch_pools (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            exhibit_code TEXT NOT NULL REFERENCES exhibits (code),
            capacity INTEGER NOT NULL CHECK (capacity BETWEEN 1 AND 60),
            max_session_minutes INTEGER NOT NULL DEFAULT 45
                CHECK (max_session_minutes BETWEEN 15 AND 120),
            rest_minutes_between INTEGER NOT NULL DEFAULT 30
                CHECK (rest_minutes_between BETWEEN 0 AND 240),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed', 'maintenance')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX touch_pools_exhibit_idx
            ON touch_pools (exhibit_code, status);
        CREATE TABLE touch_pool_species (
            pool_code TEXT NOT NULL REFERENCES touch_pools (code),
            species_code TEXT NOT NULL REFERENCES species (code),
            max_handling_minutes_per_day INTEGER NOT NULL DEFAULT 180
                CHECK (max_handling_minutes_per_day BETWEEN 15 AND 720),
            rest_days_per_week INTEGER NOT NULL DEFAULT 2
                CHECK (rest_days_per_week BETWEEN 0 AND 6),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (pool_code, species_code)
        );
        CREATE INDEX touch_pool_species_idx
            ON touch_pool_species (species_code);
        CREATE TABLE touch_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pool_code TEXT NOT NULL REFERENCES touch_pools (code),
            session_on TEXT NOT NULL,
            start_minutes INTEGER NOT NULL
                CHECK (start_minutes BETWEEN 0 AND 1439),
            planned_end_minutes INTEGER NOT NULL
                CHECK (planned_end_minutes BETWEEN 1 AND 1439),
            actual_end_minutes INTEGER
                CHECK (actual_end_minutes IS NULL
                       OR actual_end_minutes BETWEEN 1 AND 1439),
            visitor_count INTEGER NOT NULL CHECK (visitor_count >= 1),
            staff_count INTEGER NOT NULL CHECK (staff_count >= 1),
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK (status IN ('scheduled', 'open', 'closed',
                                  'cancelled')),
            handwash_attested_by TEXT,
            water_checked_minutes INTEGER
                CHECK (water_checked_minutes IS NULL
                       OR water_checked_minutes BETWEEN 0 AND 1439),
            water_temp_c REAL,
            cancel_reason TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (planned_end_minutes > start_minutes),
            CHECK (actual_end_minutes IS NULL
                   OR actual_end_minutes > start_minutes),
            CHECK ((status IN ('open', 'closed'))
                   = (handwash_attested_by IS NOT NULL)),
            CHECK ((status = 'cancelled') = (cancel_reason IS NOT NULL))
        );
        CREATE INDEX touch_sessions_pool_idx
            ON touch_sessions (pool_code, session_on, start_minutes);
        CREATE INDEX touch_sessions_status_idx
            ON touch_sessions (status, session_on);
        CREATE TABLE touch_incidents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL REFERENCES touch_sessions (id),
            kind TEXT NOT NULL
                CHECK (kind IN ('bite', 'scratch', 'slip', 'allergic',
                                'other')),
            severity TEXT NOT NULL
                CHECK (severity IN ('minor', 'moderate', 'serious')),
            description TEXT NOT NULL,
            first_aid_by TEXT NOT NULL,
            reported_on TEXT NOT NULL,
            reported_minutes INTEGER
                CHECK (reported_minutes IS NULL
                       OR reported_minutes BETWEEN 0 AND 1439),
            follow_up_required INTEGER NOT NULL DEFAULT 0
                CHECK (follow_up_required IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'resolved')),
            resolved_by TEXT,
            resolved_on TEXT,
            resolution TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (severity != 'serious' OR follow_up_required = 1),
            CHECK ((status = 'resolved') = (resolved_on IS NOT NULL))
        );
        CREATE INDEX touch_incidents_session_idx
            ON touch_incidents (session_id, status);
        CREATE INDEX touch_incidents_open_idx
            ON touch_incidents (status, follow_up_required, reported_on);
        """,
    )
)


MIGRATIONS.append(
    (
        91,
        """
        CREATE TABLE dock_doors (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            max_vehicle_length_m REAL NOT NULL
                CHECK (max_vehicle_length_m BETWEEN 3 AND 30),
            cold_chain INTEGER NOT NULL DEFAULT 0
                CHECK (cold_chain IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'closed', 'maintenance')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE dock_bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            door_code TEXT NOT NULL REFERENCES dock_doors (code),
            supplier TEXT NOT NULL,
            cargo_kind TEXT NOT NULL
                CHECK (cargo_kind IN ('frozen', 'chilled', 'ambient',
                                      'live-animals', 'chemicals',
                                      'general')),
            vehicle_registration TEXT NOT NULL,
            vehicle_length_m REAL NOT NULL
                CHECK (vehicle_length_m BETWEEN 2 AND 30),
            booked_on TEXT NOT NULL,
            start_minutes INTEGER NOT NULL
                CHECK (start_minutes BETWEEN 0 AND 1439),
            planned_end_minutes INTEGER NOT NULL
                CHECK (planned_end_minutes BETWEEN 1 AND 1439),
            arrived_minutes INTEGER
                CHECK (arrived_minutes IS NULL
                       OR arrived_minutes BETWEEN 0 AND 1439),
            unloading_minutes INTEGER
                CHECK (unloading_minutes IS NULL
                       OR unloading_minutes BETWEEN 0 AND 1439),
            departed_minutes INTEGER
                CHECK (departed_minutes IS NULL
                       OR departed_minutes BETWEEN 0 AND 1439),
            overstay_minutes INTEGER
                CHECK (overstay_minutes IS NULL
                       OR overstay_minutes >= 0),
            driver_name TEXT NOT NULL DEFAULT '',
            seal_number TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'booked'
                CHECK (status IN ('booked', 'arrived', 'unloading',
                                  'completed', 'cancelled',
                                  'no-show')),
            cancel_reason TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (planned_end_minutes > start_minutes),
            CHECK (cargo_kind NOT IN ('live-animals', 'chemicals')
                   OR seal_number != ''),
            CHECK ((status = 'cancelled') = (cancel_reason IS NOT NULL)),
            CHECK ((status IN ('arrived', 'unloading', 'completed'))
                   = (arrived_minutes IS NOT NULL)),
            CHECK ((status = 'completed')
                   = (departed_minutes IS NOT NULL))
        );
        CREATE INDEX dock_bookings_door_idx
            ON dock_bookings (door_code, booked_on, start_minutes);
        CREATE INDEX dock_bookings_status_idx
            ON dock_bookings (status, booked_on);
        CREATE TABLE dock_inspections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            booking_id INTEGER NOT NULL REFERENCES dock_bookings (id),
            inspector TEXT NOT NULL,
            temp_c REAL,
            verdict TEXT CHECK (verdict IS NULL
                                OR verdict IN ('pass', 'fail')),
            quantity_expected INTEGER NOT NULL
                CHECK (quantity_expected >= 0),
            quantity_received INTEGER NOT NULL
                CHECK (quantity_received >= 0),
            quantity_damaged INTEGER NOT NULL DEFAULT 0
                CHECK (quantity_damaged >= 0),
            quantity_rejected INTEGER NOT NULL DEFAULT 0
                CHECK (quantity_rejected >= 0),
            quantity_accepted INTEGER NOT NULL
                CHECK (quantity_accepted >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (quantity_damaged <= quantity_received),
            CHECK (quantity_rejected <= quantity_received),
            CHECK (quantity_accepted
                   = quantity_received - quantity_rejected),
            CHECK (verdict != 'fail' OR quantity_rejected > 0)
        );
        CREATE INDEX dock_inspections_booking_idx
            ON dock_inspections (booking_id);
        """,
    )
)


MIGRATIONS.append(
    (
        92,
        """
        CREATE TABLE garment_types (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL
                CHECK (category IN ('uniform', 'ppe', 'footwear')),
            replacement_charge_cents INTEGER NOT NULL
                CHECK (replacement_charge_cents >= 0),
            max_washes INTEGER NOT NULL DEFAULT 50
                CHECK (max_washes BETWEEN 1 AND 500),
            laundry_cycle_days INTEGER NOT NULL DEFAULT 7
                CHECK (laundry_cycle_days BETWEEN 1 AND 60),
            min_stock_per_size INTEGER NOT NULL DEFAULT 2
                CHECK (min_stock_per_size BETWEEN 0 AND 100),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE garments (
            code TEXT PRIMARY KEY,
            type_code TEXT NOT NULL REFERENCES garment_types (code),
            size TEXT NOT NULL
                CHECK (size IN ('XS', 'S', 'M', 'L', 'XL', 'XXL',
                                'one-size')),
            status TEXT NOT NULL DEFAULT 'in-stock'
                CHECK (status IN ('in-stock', 'issued', 'laundry',
                                  'damaged', 'retired', 'lost')),
            wash_count INTEGER NOT NULL DEFAULT 0
                CHECK (wash_count >= 0),
            laundry_since TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((status = 'laundry') = (laundry_since IS NOT NULL))
        );
        CREATE INDEX garments_type_idx
            ON garments (type_code, size, status);
        CREATE TABLE garment_issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            garment_code TEXT NOT NULL REFERENCES garments (code),
            keeper_code TEXT NOT NULL REFERENCES keepers (code),
            issued_by TEXT NOT NULL,
            issued_on TEXT NOT NULL,
            due_back_on TEXT NOT NULL,
            returned_on TEXT,
            return_condition TEXT
                CHECK (return_condition IS NULL
                       OR return_condition IN ('good', 'damaged',
                                               'lost')),
            charge_cents INTEGER NOT NULL DEFAULT 0
                CHECK (charge_cents >= 0),
            status TEXT NOT NULL DEFAULT 'out'
                CHECK (status IN ('out', 'returned', 'charged',
                                  'waived')),
            waived_by TEXT,
            waive_reason TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (due_back_on > issued_on),
            CHECK (returned_on IS NULL OR returned_on >= issued_on),
            CHECK ((status = 'out') = (returned_on IS NULL)),
            CHECK ((status = 'waived') = (waived_by IS NOT NULL)),
            CHECK (waived_by IS NULL
                   OR LOWER(waived_by) != LOWER(issued_by))
        );
        CREATE UNIQUE INDEX garment_issues_open_idx
            ON garment_issues (garment_code) WHERE status = 'out';
        CREATE INDEX garment_issues_keeper_idx
            ON garment_issues (keeper_code, status);
        """,
    )
)

MIGRATIONS.append(
    (
        93,
        """
        CREATE TABLE sleepover_nights (
            code TEXT PRIMARY KEY,
            exhibit_code TEXT NOT NULL REFERENCES exhibits (code),
            night_date TEXT NOT NULL,
            theme TEXT NOT NULL DEFAULT '',
            capacity INTEGER NOT NULL
                CHECK (capacity BETWEEN 1 AND 1000),
            min_guests INTEGER NOT NULL DEFAULT 20
                CHECK (min_guests BETWEEN 1 AND 1000),
            price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
            deposit_percent INTEGER NOT NULL DEFAULT 25
                CHECK (deposit_percent BETWEEN 0 AND 100),
            balance_due_days_before INTEGER NOT NULL DEFAULT 14
                CHECK (balance_due_days_before BETWEEN 0 AND 180),
            decision_days_before INTEGER NOT NULL DEFAULT 21
                CHECK (decision_days_before BETWEEN 0 AND 365),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'confirmed', 'cancelled',
                                  'completed')),
            decided_on TEXT,
            cancel_reason TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (min_guests <= capacity),
            CHECK ((status = 'open') = (decided_on IS NULL)),
            CHECK ((status = 'cancelled') = (cancel_reason IS NOT NULL))
        );
        CREATE UNIQUE INDEX sleepover_nights_slot_idx
            ON sleepover_nights (exhibit_code, night_date)
            WHERE status IN ('open', 'confirmed');
        CREATE INDEX sleepover_nights_date_idx
            ON sleepover_nights (night_date, status);
        CREATE TABLE sleepover_bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            night_code TEXT NOT NULL REFERENCES sleepover_nights (code),
            group_name TEXT NOT NULL,
            contact_email TEXT NOT NULL DEFAULT '',
            adults INTEGER NOT NULL CHECK (adults BETWEEN 0 AND 500),
            children INTEGER NOT NULL CHECK (children BETWEEN 0 AND 500),
            youngest_age INTEGER
                CHECK (youngest_age IS NULL
                       OR youngest_age BETWEEN 0 AND 17),
            total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
            deposit_due_cents INTEGER NOT NULL
                CHECK (deposit_due_cents >= 0),
            paid_cents INTEGER NOT NULL DEFAULT 0
                CHECK (paid_cents >= 0),
            refund_cents INTEGER NOT NULL DEFAULT 0
                CHECK (refund_cents >= 0),
            status TEXT NOT NULL DEFAULT 'booked'
                CHECK (status IN ('booked', 'waitlisted', 'cancelled',
                                  'checked-in', 'no-show')),
            booked_on TEXT NOT NULL,
            cancelled_on TEXT,
            checked_in_on TEXT,
            dietary_notes TEXT NOT NULL DEFAULT '',
            sleeping_zone TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (adults + children >= 1),
            CHECK ((children > 0) = (youngest_age IS NOT NULL)),
            CHECK (deposit_due_cents <= total_cents),
            CHECK (paid_cents <= total_cents),
            CHECK (refund_cents <= paid_cents),
            CHECK ((status = 'cancelled') = (cancelled_on IS NOT NULL)),
            CHECK ((status = 'checked-in') = (checked_in_on IS NOT NULL))
        );
        CREATE INDEX sleepover_bookings_night_idx
            ON sleepover_bookings (night_code, status);
        CREATE TABLE sleepover_staff (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            night_code TEXT NOT NULL REFERENCES sleepover_nights (code),
            keeper_code TEXT REFERENCES keepers (code),
            volunteer_code TEXT REFERENCES volunteers (code),
            role TEXT NOT NULL
                CHECK (role IN ('lead', 'educator', 'night-warden',
                                'first-aider')),
            created_at TEXT NOT NULL,
            CHECK ((keeper_code IS NULL) != (volunteer_code IS NULL))
        );
        CREATE UNIQUE INDEX sleepover_staff_keeper_idx
            ON sleepover_staff (night_code, keeper_code)
            WHERE keeper_code IS NOT NULL;
        CREATE UNIQUE INDEX sleepover_staff_volunteer_idx
            ON sleepover_staff (night_code, volunteer_code)
            WHERE volunteer_code IS NOT NULL;
        CREATE INDEX sleepover_staff_night_idx
            ON sleepover_staff (night_code, role);
        """,
    )
)

MIGRATIONS.append(
    (
        94,
        """
        CREATE TABLE gift_cards (
            code TEXT PRIMARY KEY,
            kind TEXT NOT NULL DEFAULT 'gift'
                CHECK (kind IN ('gift', 'promotional', 'compensation')),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'frozen', 'exhausted',
                                  'expired', 'replaced', 'cancelled')),
            balance_cents INTEGER NOT NULL DEFAULT 0
                CHECK (balance_cents >= 0),
            issued_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            purchaser_email TEXT NOT NULL DEFAULT '',
            recipient_name TEXT NOT NULL DEFAULT '',
            reference TEXT NOT NULL DEFAULT '',
            replaces_code TEXT REFERENCES gift_cards (code),
            frozen_by TEXT,
            frozen_on TEXT,
            freeze_reason TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (expires_on > issued_on),
            CHECK ((status = 'frozen') = (frozen_by IS NOT NULL)),
            CHECK ((status = 'exhausted') <= (balance_cents = 0)),
            CHECK (status NOT IN ('replaced', 'cancelled', 'expired')
                   OR balance_cents = 0)
        );
        CREATE INDEX gift_cards_status_idx
            ON gift_cards (status, expires_on);
        CREATE TABLE gift_card_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            card_code TEXT NOT NULL REFERENCES gift_cards (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('issue', 'reload', 'redeem',
                                'return-credit', 'refund',
                                'transfer-out', 'transfer-in',
                                'expire', 'reactivate')),
            delta_cents INTEGER NOT NULL,
            balance_after_cents INTEGER NOT NULL
                CHECK (balance_after_cents >= 0),
            context TEXT NOT NULL DEFAULT '',
            reference TEXT NOT NULL DEFAULT '',
            on_date TEXT NOT NULL,
            created_at TEXT NOT NULL,
            CHECK ((kind IN ('issue', 'reload', 'return-credit',
                             'transfer-in', 'reactivate'))
                   = (delta_cents > 0)
                   OR delta_cents = 0)
        );
        CREATE INDEX gift_card_transactions_card_idx
            ON gift_card_transactions (card_code, id);
        """,
    )
)
MIGRATIONS.append(
    (
        95,
        """
        CREATE TABLE solar_arrays (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            location TEXT NOT NULL DEFAULT 'roof'
                CHECK (location IN ('roof', 'carport', 'ground',
                                    'facade')),
            panel_count INTEGER NOT NULL
                CHECK (panel_count BETWEEN 1 AND 100000),
            panel_watt_peak REAL NOT NULL
                CHECK (panel_watt_peak BETWEEN 50 AND 1000),
            inverter_kw REAL NOT NULL CHECK (inverter_kw > 0),
            tilt_deg REAL NOT NULL DEFAULT 35
                CHECK (tilt_deg BETWEEN 0 AND 90),
            azimuth_deg REAL NOT NULL DEFAULT 180
                CHECK (azimuth_deg BETWEEN 0 AND 360),
            installed_on TEXT NOT NULL,
            install_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (install_cost_cents >= 0),
            degradation_percent_per_year REAL NOT NULL DEFAULT 0.5
                CHECK (degradation_percent_per_year BETWEEN 0 AND 5),
            export_tariff_cents_per_kwh REAL NOT NULL DEFAULT 0
                CHECK (export_tariff_cents_per_kwh >= 0),
            meter_code TEXT REFERENCES utility_meters (code),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'faulty', 'retired')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE solar_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            array_code TEXT NOT NULL REFERENCES solar_arrays (code),
            read_on TEXT NOT NULL,
            cumulative_kwh REAL NOT NULL CHECK (cumulative_kwh >= 0),
            cumulative_exported_kwh REAL NOT NULL DEFAULT 0
                CHECK (cumulative_exported_kwh >= 0),
            generation_kwh REAL NOT NULL CHECK (generation_kwh >= 0),
            exported_kwh REAL NOT NULL DEFAULT 0
                CHECK (exported_kwh >= 0),
            expected_kwh REAL NOT NULL DEFAULT 0
                CHECK (expected_kwh >= 0),
            performance_ratio REAL NOT NULL DEFAULT 0
                CHECK (performance_ratio >= 0),
            verdict TEXT NOT NULL DEFAULT 'baseline'
                CHECK (verdict IN ('baseline', 'ok', 'underperforming',
                                   'fault-suspect', 'overperforming')),
            capacity_factor REAL NOT NULL DEFAULT 0
                CHECK (capacity_factor >= 0),
            savings_cents INTEGER NOT NULL DEFAULT 0,
            carbon_avoided_kg REAL NOT NULL DEFAULT 0
                CHECK (carbon_avoided_kg >= 0),
            tariff_cents_per_kwh REAL NOT NULL DEFAULT 0
                CHECK (tariff_cents_per_kwh >= 0),
            created_at TEXT NOT NULL,
            CHECK (exported_kwh <= generation_kwh + 0.001),
            CHECK (cumulative_exported_kwh <= cumulative_kwh + 0.001)
        );
        CREATE INDEX solar_readings_array_idx
            ON solar_readings (array_code, read_on);
        CREATE TABLE solar_faults (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            array_code TEXT NOT NULL REFERENCES solar_arrays (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('inverter-trip', 'string-outage',
                                'soiling', 'shading', 'damage',
                                'grid-outage', 'other')),
            opened_on TEXT NOT NULL,
            resolved_on TEXT,
            resolution TEXT NOT NULL DEFAULT '',
            cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cost_cents >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (resolved_on IS NULL OR resolved_on >= opened_on),
            CHECK ((resolved_on IS NULL) = (resolution = ''))
        );
        CREATE UNIQUE INDEX solar_faults_open_idx
            ON solar_faults (array_code, kind)
            WHERE resolved_on IS NULL;
        CREATE TABLE solar_cleanings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            array_code TEXT NOT NULL REFERENCES solar_arrays (code),
            cleaned_on TEXT NOT NULL,
            method TEXT NOT NULL DEFAULT 'manual-wash'
                CHECK (method IN ('rain-assisted', 'manual-wash',
                                  'robotic', 'pressure-wash')),
            cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cost_cents >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX solar_cleanings_array_idx
            ON solar_cleanings (array_code, cleaned_on);
        """,
    )
)
MIGRATIONS.append(
    (
        96,
        """
        CREATE TABLE cleaning_zones (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('gallery', 'restrooms', 'cafe',
                                'entrance', 'office', 'back-of-house',
                                'outdoor')),
            exhibit_code TEXT REFERENCES exhibits (code),
            area_m2 REAL NOT NULL DEFAULT 0 CHECK (area_m2 >= 0),
            routine_interval_hours REAL NOT NULL DEFAULT 24
                CHECK (routine_interval_hours BETWEEN 0.5 AND 720),
            deep_interval_days INTEGER NOT NULL DEFAULT 30
                CHECK (deep_interval_days BETWEEN 1 AND 365),
            inspection_interval_days INTEGER NOT NULL DEFAULT 7
                CHECK (inspection_interval_days BETWEEN 1 AND 90),
            pass_score INTEGER NOT NULL DEFAULT 80
                CHECK (pass_score BETWEEN 1 AND 100),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'closed')),
            created_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK (kind != 'gallery' OR exhibit_code IS NOT NULL)
        );
        CREATE TABLE cleaning_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            zone_code TEXT NOT NULL REFERENCES cleaning_zones (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('routine', 'deep', 'spill',
                                'biohazard')),
            cleaned_on TEXT NOT NULL,
            cleaned_minutes INTEGER NOT NULL
                CHECK (cleaned_minutes BETWEEN 0 AND 1439),
            keeper_code TEXT REFERENCES keepers (code),
            contractor TEXT NOT NULL DEFAULT '',
            duration_minutes INTEGER NOT NULL
                CHECK (duration_minutes BETWEEN 1 AND 1440),
            consumables_cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (consumables_cost_cents >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK ((keeper_code IS NULL) != (contractor = ''))
        );
        CREATE INDEX cleaning_records_zone_idx
            ON cleaning_records (zone_code, cleaned_on);
        CREATE TABLE cleaning_inspections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            zone_code TEXT NOT NULL REFERENCES cleaning_zones (code),
            inspected_on TEXT NOT NULL,
            inspector TEXT NOT NULL,
            score INTEGER NOT NULL CHECK (score BETWEEN 0 AND 100),
            passed INTEGER NOT NULL CHECK (passed IN (0, 1)),
            findings TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX cleaning_inspections_zone_idx
            ON cleaning_inspections (zone_code, inspected_on);
        CREATE TABLE cleaning_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            zone_code TEXT NOT NULL REFERENCES cleaning_zones (code),
            inspection_id INTEGER NOT NULL
                REFERENCES cleaning_inspections (id),
            opened_on TEXT NOT NULL,
            deadline_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'completed')),
            completed_on TEXT,
            cleaning_id INTEGER REFERENCES cleaning_records (id),
            created_at TEXT NOT NULL,
            CHECK (deadline_on >= opened_on),
            CHECK ((status = 'completed')
                   = (completed_on IS NOT NULL)),
            CHECK ((status = 'completed')
                   = (cleaning_id IS NOT NULL))
        );
        CREATE UNIQUE INDEX cleaning_actions_open_idx
            ON cleaning_actions (zone_code) WHERE status = 'open';
        CREATE TABLE spill_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            zone_code TEXT NOT NULL REFERENCES cleaning_zones (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('spill', 'biohazard',
                                'broken-glass')),
            reported_on TEXT NOT NULL,
            reported_minutes INTEGER NOT NULL
                CHECK (reported_minutes BETWEEN 0 AND 1439),
            target_minutes INTEGER NOT NULL
                CHECK (target_minutes > 0),
            description TEXT NOT NULL DEFAULT '',
            resolved_cleaning_id INTEGER
                REFERENCES cleaning_records (id),
            response_minutes INTEGER
                CHECK (response_minutes IS NULL
                       OR response_minutes >= 0),
            target_met INTEGER CHECK (target_met IS NULL
                                      OR target_met IN (0, 1)),
            created_at TEXT NOT NULL,
            CHECK ((resolved_cleaning_id IS NULL)
                   = (response_minutes IS NULL)),
            CHECK ((resolved_cleaning_id IS NULL)
                   = (target_met IS NULL))
        );
        CREATE INDEX spill_reports_zone_idx
            ON spill_reports (zone_code, reported_on);
        """,
    )
)
MIGRATIONS.append(
    (
        97,
        """
        CREATE TABLE grounds_trees (
            code TEXT PRIMARY KEY,
            species TEXT NOT NULL,
            location TEXT NOT NULL,
            target TEXT NOT NULL DEFAULT 'medium'
                CHECK (target IN ('high', 'medium', 'low')),
            height_m REAL NOT NULL DEFAULT 0 CHECK (height_m >= 0),
            canopy_spread_m REAL NOT NULL DEFAULT 0
                CHECK (canopy_spread_m >= 0),
            condition TEXT NOT NULL DEFAULT 'good'
                CHECK (condition IN ('good', 'fair', 'poor', 'dead')),
            planted_on TEXT NOT NULL,
            last_inspected_on TEXT,
            protected INTEGER NOT NULL DEFAULT 0
                CHECK (protected IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'standing'
                CHECK (status IN ('standing', 'felled', 'removed')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE tree_inspections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tree_code TEXT NOT NULL REFERENCES grounds_trees (code),
            inspected_on TEXT NOT NULL,
            inspector TEXT NOT NULL,
            condition TEXT NOT NULL
                CHECK (condition IN ('good', 'fair', 'poor', 'dead')),
            defects TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX tree_inspections_tree_idx
            ON tree_inspections (tree_code, inspected_on);
        CREATE TABLE nesting_checks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tree_code TEXT NOT NULL REFERENCES grounds_trees (code),
            checked_on TEXT NOT NULL,
            checker TEXT NOT NULL,
            active_nests INTEGER NOT NULL DEFAULT 0
                CHECK (active_nests >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX nesting_checks_tree_idx
            ON nesting_checks (tree_code, checked_on);
        CREATE TABLE tree_work (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tree_code TEXT NOT NULL REFERENCES grounds_trees (code),
            kind TEXT NOT NULL
                CHECK (kind IN ('deadwood-removal', 'crown-lift',
                                'crown-reduction', 'pollard', 'fell',
                                'stump-grind', 'bracing')),
            severity TEXT NOT NULL DEFAULT 'routine'
                CHECK (severity IN ('routine', 'urgent', 'emergency')),
            raised_on TEXT NOT NULL,
            deadline_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'completed', 'cancelled')),
            completed_on TEXT,
            contractor TEXT NOT NULL DEFAULT '',
            cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cost_cents >= 0),
            consent_reference TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (deadline_on >= raised_on),
            CHECK ((status = 'completed')
                   = (completed_on IS NOT NULL))
        );
        CREATE INDEX tree_work_tree_idx
            ON tree_work (tree_code, status);
        CREATE TABLE planting_beds (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            kind TEXT NOT NULL
                CHECK (kind IN ('ornamental', 'drought-tolerant',
                                'wetland', 'lawn', 'woodland')),
            area_m2 REAL NOT NULL CHECK (area_m2 > 0),
            irrigation_zone TEXT NOT NULL DEFAULT '',
            planted_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE watering_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bed_code TEXT NOT NULL REFERENCES planting_beds (code),
            watered_on TEXT NOT NULL,
            litres REAL NOT NULL CHECK (litres > 0),
            source TEXT NOT NULL DEFAULT 'mains'
                CHECK (source IN ('mains', 'rainwater', 'borehole',
                                  'recycled')),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX watering_records_bed_idx
            ON watering_records (bed_code, watered_on);
        CREATE TABLE grounds_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL
                CHECK (kind IN ('leaf-clearance', 'path-gritting',
                                'fence-repair', 'bench-repair',
                                'hedge-trim', 'litter-pick',
                                'signage-repair', 'other')),
            title TEXT NOT NULL,
            location TEXT NOT NULL DEFAULT '',
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'completed', 'cancelled')),
            completed_on TEXT,
            completed_by TEXT NOT NULL DEFAULT '',
            cost_cents INTEGER NOT NULL DEFAULT 0
                CHECK (cost_cents >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK ((status = 'completed')
                   = (completed_on IS NOT NULL))
        );
        """,
    )
)

LATEST_VERSION = MIGRATIONS[-1][0]
