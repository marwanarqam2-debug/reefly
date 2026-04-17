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
)
