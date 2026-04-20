"""Visitor-facing services: catering, parking, lockers.

Each entry is (label, SQL) where the query yields one message per
violation. These are the cross-entity invariants the domain modules
maintain at all times, re-checked after an import inserts its rows
(and available live via ``ops.domain_violations``).
"""

from __future__ import annotations

CHECKS: tuple[tuple[str, str], ...] = (
    (
        "kitchen temperature verdict arithmetic",
        """
        SELECT 'temp log ' || l.id || ' on ' || u.kind || ' unit '
            || u.code || ' verdict ' || l.verdict
            || ' does not match its reading'
        FROM kitchen_temp_logs l
        JOIN kitchen_units u ON u.code = l.unit_code
        WHERE l.verdict != CASE
            WHEN (u.kind = 'fridge' AND l.temp_c BETWEEN 0.0 AND 5.0)
              OR (u.kind = 'freezer' AND l.temp_c <= -18.0)
              OR (u.kind = 'hot-hold' AND l.temp_c >= 63.0)
              OR (u.kind = 'cold-display'
                  AND l.temp_c BETWEEN 0.0 AND 8.0)
              OR (u.kind = 'dry-store'
                  AND l.temp_c BETWEEN 10.0 AND 25.0)
            THEN 'pass' ELSE 'fail' END
        """,
    ),
    (
        "temperature excursion closure evidence",
        """
        SELECT 'excursion action ' || a.id || ' on ' || a.unit_code
            || ' completed without a later in-band reading'
        FROM catering_actions a
        WHERE a.kind = 'temp-excursion' AND a.status = 'completed'
          AND NOT EXISTS (
            SELECT 1 FROM kitchen_temp_logs l
            WHERE l.unit_code = a.unit_code
              AND l.logged_on > a.opened_on
              AND l.verdict = 'pass')
        """,
    ),
    (
        "menu allergen matrix against ingredients",
        """
        SELECT 'ingredient ' || i.ingredient || ' of ' || m.code
            || ' carries an allergen the matrix does not declare'
            || ' or claims free-from'
        FROM menu_ingredients i
        JOIN menu_items m ON m.code = i.menu_code
        WHERE EXISTS (
            SELECT 1 FROM (
                SELECT 'celery' AS a UNION SELECT 'gluten'
                UNION SELECT 'crustaceans' UNION SELECT 'eggs'
                UNION SELECT 'fish' UNION SELECT 'lupin'
                UNION SELECT 'milk' UNION SELECT 'molluscs'
                UNION SELECT 'mustard' UNION SELECT 'nuts'
                UNION SELECT 'peanuts' UNION SELECT 'sesame'
                UNION SELECT 'soya' UNION SELECT 'sulphites'
            ) WHERE instr(',' || i.allergens || ',', ',' || a || ',') > 0
              AND (instr(',' || m.allergens || ',', ',' || a || ',') = 0
                   OR instr(',' || m.free_from || ',', ',' || a || ',') > 0))
        """,
    ),
    (
        "food batch portion arithmetic",
        """
        SELECT 'batch ' || b.code || ' remaining '
            || b.remaining_portions || ' does not follow from '
            || b.portions || ' portions and its events'
        FROM food_batches b
        WHERE b.remaining_portions != b.portions - COALESCE((
            SELECT SUM(e.portions) FROM food_batch_events e
            WHERE e.batch_code = b.code), 0)
           OR EXISTS (
            SELECT 1 FROM food_batch_events e
            WHERE e.batch_code = b.code
              AND ((e.kind = 'serve' AND e.event_on > b.use_by_on)
                   OR e.event_on < b.prepared_on
                   OR e.value_cents != e.portions * b.unit_cost_cents))
        """,
    ),
    (
        "cleaning sign-off clock",
        """
        SELECT 'cleaning schedule ' || s.code || ' last done '
            || COALESCE(s.last_done_on, 'never')
            || ' does not match its sign-offs'
        FROM cleaning_schedules s
        WHERE COALESCE(s.last_done_on, '') != COALESCE((
            SELECT MAX(done_on) FROM cleaning_signoffs
            WHERE schedule_code = s.code), '')
        """,
    ),
    (
        "parking bay kind against session",
        """
        SELECT 'session ' || s.id || ' (' || s.registration
            || ') breaks the rules of ' || b.kind || ' bay '
            || b.code
        FROM parking_sessions s
        JOIN parking_bays b ON b.code = s.bay_code
        WHERE (b.kind = 'accessible' AND s.blue_badge = 0)
           OR (b.kind = 'coach' AND s.vehicle_kind != 'coach')
           OR (s.vehicle_kind = 'coach' AND b.kind != 'coach')
           OR (b.kind = 'staff' AND s.permit_code IS NULL)
        """,
    ),
    (
        "parking overstay arithmetic",
        """
        SELECT 'session ' || s.id || ' overstay '
            || s.overstay_minutes || ' min / charge '
            || s.charge_cents || 'c does not follow from its stay'
        FROM parking_sessions s
        JOIN parking_bays b ON b.code = s.bay_code
        JOIN carpark_zones z ON z.code = b.zone_code
        WHERE s.status = 'departed'
          AND (s.overstay_minutes != MAX(0,
                CAST((julianday(s.departed_on)
                      - julianday(s.parked_on)) * 1440 AS INTEGER)
                + s.departed_minutes - s.parked_minutes
                - s.allowed_minutes)
               OR s.charge_cents != CASE
                    WHEN s.overstay_minutes = 0
                      OR z.overstay_cents_per_hour = 0 THEN 0
                    ELSE ((s.overstay_minutes + 59) / 60)
                         * z.overstay_cents_per_hour END)
        """,
    ),
    (
        "ev charging bay and cost arithmetic",
        """
        SELECT 'charging ' || c.id || ' is not on an EV bay or its'
            || ' cost does not follow from its energy'
        FROM ev_charging_sessions c
        JOIN parking_bays b ON b.code = c.bay_code
        JOIN carpark_zones z ON z.code = b.zone_code
        WHERE b.kind != 'ev'
           OR (c.status = 'finished'
               AND ABS(c.cost_cents
                       - ROUND(c.kwh * z.ev_cents_per_kwh)) > 1)
        """,
    ),
    (
        "coach booking daily capacity",
        """
        SELECT 'coach bookings on ' || visit_on || ' exceed the '
            || 'coach bays in service'
        FROM coach_bookings
        WHERE status IN ('booked', 'arrived')
        GROUP BY visit_on
        HAVING COUNT(*) > (
            SELECT COUNT(*) FROM parking_bays
            WHERE kind = 'coach' AND status = 'in-service')
        """,
    ),
    (
        "parking permit overlap",
        """
        SELECT 'permits ' || a.code || ' and ' || b.code
            || ' overlap for ' || a.registration
        FROM parking_permits a
        JOIN parking_permits b
          ON b.registration = a.registration AND b.code > a.code
        WHERE a.status = 'active' AND b.status = 'active'
          AND a.issued_on <= b.expires_on
          AND b.issued_on <= a.expires_on
        """,
    ),
)
