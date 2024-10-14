"""Animals, money, people, census and coral propagation.

Each entry is (label, SQL) where the query yields one message per
violation. These are the cross-entity invariants the domain modules
maintain at all times, re-checked after an import inserts its rows
(and available live via ``ops.domain_violations``). Deliberately
absent: rules that are only true at placement time and can
legitimately become false later -- species incompatibilities
discovered after co-residence, minimum group size after a death, a
tank entering maintenance with residents, an expired dive cert after
a dive. Rejecting those would break round-tripping a real database,
which is the point of the exercise.
"""

from __future__ import annotations

CHECKS: tuple[tuple[str, str], ...] = (
    (
        "specimen tank fit",
        """
        SELECT 'specimen ' || sp.code || ' (' || sp.species_code
            || ') does not fit tank ' || sp.tank_code
        FROM specimens sp
        JOIN species s ON s.code = sp.species_code
        JOIN tanks t ON t.code = sp.tank_code
        WHERE sp.status IN ('resident', 'quarantine')
          AND (s.salinity_class != t.salinity_class
               OR s.temp_min_c < t.temp_min_c
               OR s.temp_max_c > t.temp_max_c)
        """,
    ),
    (
        "tank bioload capacity",
        """
        SELECT 'tank ' || t.code || ' bioload '
            || ROUND(SUM(s.bioload_kg * sp.quantity), 2)
            || ' kg exceeds capacity ' || t.bioload_capacity_kg || ' kg'
        FROM tanks t
        JOIN specimens sp ON sp.tank_code = t.code
            AND sp.status IN ('resident', 'quarantine')
        JOIN species s ON s.code = sp.species_code
        GROUP BY t.code, t.bioload_capacity_kg
        HAVING SUM(s.bioload_kg * sp.quantity)
            > t.bioload_capacity_kg + 0.001
        """,
    ),
    (
        "event capacity",
        """
        SELECT 'event ' || e.code || ' has '
            || SUM(b.party_size) || ' booked seats over capacity '
            || e.capacity
        FROM events e
        JOIN event_bookings b ON b.event_code = e.code
            AND b.status IN ('booked', 'checked-in')
        GROUP BY e.code, e.capacity
        HAVING SUM(b.party_size) > e.capacity
        """,
    ),
    (
        "event booking arithmetic",
        """
        SELECT 'event booking ' || id || ' total ' || total_cents
            || ' does not match ' || party_size || ' x '
            || unit_price_cents || ' (status ' || status || ')'
        FROM event_bookings
        WHERE (status IN ('booked', 'checked-in', 'no-show')
               AND total_cents != party_size * unit_price_cents)
           OR (status = 'waitlisted' AND total_cents != 0)
           OR refund_cents > total_cents
           OR COALESCE(checked_in_party_size, 0) > party_size
        """,
    ),
    (
        "ticket sale arithmetic",
        """
        SELECT 'ticket sale ' || id || ' total ' || total_cents
            || ' does not match ' || quantity || ' x '
            || unit_price_cents || ' at ' || discount_percent
            || '% discount'
        FROM ticket_sales
        WHERE ABS(total_cents
                  - unit_price_cents * quantity
                    * (100 - discount_percent) / 100.0) > 0.51
           OR refund_cents > total_cents
           OR redeemed_quantity > quantity
           OR valid_until < valid_from
        """,
    ),
    (
        "retail sale arithmetic",
        """
        SELECT 'retail sale ' || id || ' arithmetic does not add up'
            || ' (subtotal ' || subtotal_cents || ', discount '
            || discount_cents || ', total ' || total_cents
            || ', refund ' || refund_cents || ')'
        FROM retail_sales
        WHERE total_cents != subtotal_cents - discount_cents
           OR ABS(discount_cents
                  - subtotal_cents * discount_percent / 100.0) > 0.51
           OR refund_cents > total_cents
        """,
    ),
    (
        "retail line arithmetic",
        """
        SELECT 'retail sale ' || s.id || ' subtotal '
            || s.subtotal_cents || ' does not match its lines ('
            || SUM(l.quantity * l.unit_price_cents) || ')'
        FROM retail_sales s
        JOIN retail_sale_lines l ON l.sale_id = s.id
        GROUP BY s.id, s.subtotal_cents
        HAVING s.subtotal_cents != SUM(l.quantity * l.unit_price_cents)
            OR SUM(l.refunded_quantity > l.quantity) > 0
        """,
    ),
    (
        "group booking arithmetic",
        """
        SELECT 'group booking ' || code || ' total ' || total_cents
            || ' does not match its party prices, or deposit/refund'
            || ' exceeds it'
        FROM group_bookings
        WHERE total_cents != adults * adult_price_cents
                             + children * child_price_cents
           OR deposit_paid_cents > total_cents
           OR refund_cents > deposit_paid_cents
        """,
    ),
    (
        "seawater volume accounting",
        """
        SELECT 'seawater batch ' || b.code || ' allocated '
            || ROUND(COALESCE(SUM(a.volume_litres), 0), 2)
            || ' L plus remaining ' || b.remaining_litres
            || ' L exceeds its volume ' || b.volume_litres || ' L'
        FROM seawater_batches b
        LEFT JOIN batch_allocations a ON a.batch_code = b.code
        GROUP BY b.code, b.remaining_litres, b.volume_litres
        HAVING COALESCE(SUM(a.volume_litres), 0) + b.remaining_litres
            > b.volume_litres + 0.001
        """,
    ),
    (
        "entry slot capacity",
        """
        SELECT 'entry slot ' || s.code || ' has '
            || SUM(r.party_size) || ' reserved over capacity '
            || s.capacity
        FROM entry_slots s
        JOIN slot_reservations r ON r.slot_code = s.code
            AND r.status IN ('reserved', 'checked-in')
        GROUP BY s.code, s.capacity
        HAVING SUM(r.party_size) > s.capacity
        """,
    ),
    (
        "volunteer shift hours",
        """
        SELECT 'volunteer shift ' || id || ' logged '
            || hours_logged || ' hours over its '
            || (end_minutes - start_minutes) / 60.0 || ' hour shift'
        FROM volunteer_shifts
        WHERE hours_logged > (end_minutes - start_minutes) / 60.0 + 0.001
        """,
    ),
    (
        "keeper shift overlap",
        """
        SELECT 'keeper ' || a.keeper_code || ' has overlapping'
            || ' shifts ' || a.id || ' and ' || b.id || ' on '
            || a.shift_date
        FROM keeper_shifts a
        JOIN keeper_shifts b
          ON b.keeper_code = a.keeper_code
         AND b.shift_date = a.shift_date AND b.id > a.id
        WHERE a.status IN ('scheduled', 'completed')
          AND b.status IN ('scheduled', 'completed')
          AND a.start_minute < b.end_minute
          AND b.start_minute < a.end_minute
        """,
    ),
    (
        "volunteer shift overlap",
        """
        SELECT 'volunteer ' || a.volunteer_code || ' has overlapping'
            || ' shifts ' || a.id || ' and ' || b.id || ' on '
            || a.shift_date
        FROM volunteer_shifts a
        JOIN volunteer_shifts b
          ON b.volunteer_code = a.volunteer_code
         AND b.shift_date = a.shift_date AND b.id > a.id
        WHERE a.status IN ('rostered', 'completed')
          AND b.status IN ('rostered', 'completed')
          AND a.start_minutes < b.end_minutes
          AND b.start_minutes < a.end_minutes
        """,
    ),
    (
        "sponsorship exclusivity",
        """
        SELECT 'exclusive sponsorship conflict on '
            || COALESCE(specimen_code, tank_code, exhibit_code)
        FROM sponsorships
        WHERE status = 'active'
        GROUP BY specimen_code, tank_code, exhibit_code
        HAVING COUNT(*) > 1 AND SUM(exclusive) > 0
        """,
    ),
    (
        "quarantine timing",
        """
        SELECT 'quarantine case ' || id || ' for ' || specimen_code
            || ' cleared/released before its observation period ended'
        FROM quarantine_cases
        WHERE (cleared_on IS NOT NULL
               AND cleared_on < date(intake_on,
                   '+' || observation_days || ' days'))
           OR (released_on IS NOT NULL AND cleared_on IS NOT NULL
               AND released_on < cleared_on)
        """,
    ),
    (
        "member guest passes",
        """
        SELECT 'member ' || m.code || ' has '
            || m.guest_passes_remaining || ' guest passes over plan '
            || m.plan_code || ' allowance ' || p.guest_passes
        FROM members m
        JOIN membership_plans p ON p.code = m.plan_code
        WHERE m.guest_passes_remaining > p.guest_passes
           OR m.expires_on <= m.joined_on
        """,
    ),
    (
        "cohort counts",
        """
        SELECT 'cohort ' || id || ' current count ' || current_count
            || ' exceeds initial ' || initial_count
        FROM cohorts
        WHERE current_count > initial_count
        """,
    ),
    (
        "training reward outcome",
        """
        SELECT 'training session ' || id || ' paid a food reward on'
            || ' a ' || outcome || ' session'
        FROM training_sessions
        WHERE reward_grams > 0 AND outcome != 'completed'
        """,
    ),
    (
        "training daily caps",
        """
        SELECT 'specimen ' || p.specimen_code || ' trained '
            || COUNT(*) || ' sessions / ' || SUM(s.duration_minutes)
            || ' minutes on ' || s.session_on
            || ', over the daily welfare caps'
        FROM training_sessions s
        JOIN training_plans p ON p.code = s.plan_code
        GROUP BY p.specimen_code, s.session_on
        HAVING COUNT(*) > 3 OR SUM(s.duration_minutes) > 90
        """,
    ),
    (
        "training plan steps",
        """
        SELECT 'training plan ' || p.code || ' (' || p.status
            || ') step state is inconsistent: current_step '
            || p.current_step || ', ' || COUNT(st.id) || ' step(s), '
            || COALESCE(SUM(st.status = 'current'), 0) || ' current, '
            || COALESCE(SUM(st.status = 'passed'), 0) || ' passed'
        FROM training_plans p
        LEFT JOIN training_steps st ON st.plan_code = p.code
        WHERE EXISTS (SELECT 1 FROM training_steps)
        GROUP BY p.code, p.status, p.current_step
        HAVING COUNT(st.id) = 0
            OR p.current_step > COUNT(st.id)
            OR (p.status IN ('active', 'paused')
                AND COALESCE(SUM(st.status = 'current'), 0) != 1)
            OR (p.status = 'mastered'
                AND COALESCE(SUM(st.status = 'passed'), 0) != COUNT(st.id))
        """,
    ),
    (
        "census sign-off",
        """
        SELECT 'census ' || s.code || ' is reconciled but has '
            || COUNT(l.id) || ' uncounted or unresolved line(s)'
        FROM census_sessions s
        JOIN census_lines l ON l.session_code = s.code
        WHERE s.status = 'reconciled'
          AND l.status IN ('pending', 'variance')
        GROUP BY s.code
        """,
    ),
    (
        "census separation of duties",
        """
        SELECT 'census line ' || l.id || ' was resolved by its own'
            || ' counter ' || l.resolved_by
        FROM census_lines l
        JOIN census_sessions s ON s.code = l.session_code
        WHERE l.resolved_by IS NOT NULL
          AND l.resolved_by = s.counter_code
        """,
    ),
    (
        "census count attempts",
        """
        SELECT 'census line ' || l.id || ' counted '
            || l.counted_quantity || ' but its latest count attempt'
            || ' says ' || c.counted_quantity
        FROM census_lines l
        JOIN census_counts c ON c.line_id = l.id
        WHERE c.id = (SELECT MAX(id) FROM census_counts
                      WHERE line_id = l.id)
          AND l.counted_quantity IS NOT NULL
          AND c.counted_quantity != l.counted_quantity
        """,
    ),
    (
        "census live session per tank",
        """
        SELECT 'tank ' || tank_code || ' has ' || COUNT(*)
            || ' live census sessions'
        FROM census_sessions
        WHERE status IN ('open', 'submitted')
        GROUP BY tank_code
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "frag readiness timing",
        """
        SELECT 'frag ' || f.batch_code || '/' || f.label
            || ' was ready/disposed on '
            || COALESCE(f.ready_on, f.disposed_on)
            || ' before its batch healed on ' || b.healed_on
        FROM frags f
        JOIN frag_batches b ON b.code = f.batch_code
        WHERE (f.ready_on IS NOT NULL AND f.ready_on < b.healed_on)
           OR (f.status IN ('sold', 'transferred')
               AND f.disposed_on < b.healed_on)
        """,
    ),
    (
        "frag batch closure",
        """
        SELECT 'frag batch ' || b.code || ' is ' || b.status
            || ' but has ' || COUNT(f.id) || ' live frag(s)'
        FROM frag_batches b
        JOIN frags f ON f.batch_code = b.code
        WHERE b.status = 'closed'
          AND f.status IN ('healing', 'growing', 'ready')
        GROUP BY b.code, b.status
        """,
    ),
    (
        "colony cutting cap",
        """
        SELECT 'frag batch ' || b.code || ' cut ' || COUNT(f.id)
            || ' frags over colony ' || b.colony_code || ' cap '
            || c.max_frags_per_cutting
        FROM frag_batches b
        JOIN coral_colonies c ON c.code = b.colony_code
        JOIN frags f ON f.batch_code = b.code
        GROUP BY b.code, b.colony_code, c.max_frags_per_cutting
        HAVING COUNT(f.id) > c.max_frags_per_cutting
        """,
    ),
    (
        "frag observation order",
        """
        SELECT 'frag observation ' || o.id || ' predates its batch'
            || ' cut date ' || b.cut_on
        FROM frag_observations o
        JOIN frags f ON f.id = o.frag_id
        JOIN frag_batches b ON b.code = f.batch_code
        WHERE o.observed_on < b.cut_on
        """,
    ),
)
