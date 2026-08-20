"""Visitor-facing and dock services: catering, parking, lockers,
touch pools, loading dock, uniforms, sleepovers, gift cards, housekeeping, grounds.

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
    (
        "locker rental settlement arithmetic",
        """
        SELECT 'rental ' || r.id || ' fee ' || r.fee_cents
            || 'c / refund ' || r.refund_cents
            || 'c does not settle its deposit'
        FROM locker_rentals r
        JOIN lockers l ON l.code = r.locker_code
        JOIN locker_banks b ON b.code = l.bank_code
        WHERE r.status = 'returned'
          AND r.fee_cents != MIN(r.deposit_cents,
                CASE WHEN CAST((julianday(r.returned_on)
                                - julianday(r.rented_on)) * 1440
                               AS INTEGER)
                          + r.returned_minutes - r.rented_minutes
                          <= 480 THEN 0
                     ELSE ((CAST((julianday(r.returned_on)
                                   - julianday(r.rented_on)) * 1440
                                  AS INTEGER)
                            + r.returned_minutes - r.rented_minutes
                            - 480 + 59) / 60)
                          * b.overdue_fee_cents_per_hour END
                + CASE WHEN r.key_lost = 1 THEN 1500 ELSE 0 END)
        """,
    ),
    (
        "forced opening two staff and locker state",
        """
        SELECT 'contents ' || c.id || ' from locker '
            || c.locker_code || ' was not a two-staff opening of'
            || ' a forced-open rental'
        FROM locker_contents c
        JOIN locker_rentals r ON r.id = c.rental_id
        WHERE LOWER(c.first_staff) = LOWER(c.second_staff)
           OR r.status != 'forced-open'
           OR r.locker_code != c.locker_code
        """,
    ),
    (
        "held contents keep locker out of service",
        """
        SELECT 'locker ' || l.code || ' is in service while'
            || ' holding inventoried contents'
        FROM lockers l
        WHERE l.status = 'in-service'
          AND EXISTS (SELECT 1 FROM locker_contents c
                      WHERE c.locker_code = l.code
                        AND c.status = 'held')
        """,
    ),
    (
        "contents and cloakroom retention spans",
        """
        SELECT 'contents ' || id || ' retention does not follow'
            || ' its valuable flag'
        FROM locker_contents
        WHERE julianday(retention_until) - julianday(opened_on)
              != CASE WHEN valuable = 1 THEN 90 ELSE 30 END
        UNION ALL
        SELECT 'cloakroom ticket ' || ticket
            || ' retention is not thirty days'
        FROM cloakroom_items
        WHERE julianday(retention_until) - julianday(checked_on) != 30
        """,
    ),
    (
        "cloakroom lost-ticket release evidence",
        """
        SELECT 'cloakroom ticket ' || ticket
            || ' released by ' || released_by
            || ' with the same second staff member'
        FROM cloakroom_items
        WHERE second_staff IS NOT NULL
          AND LOWER(second_staff) = LOWER(released_by)
        """,
    ),
    (
        "touch session capacity, length and staffing",
        """
        SELECT 'session ' || s.id || ' breaks pool ' || p.code
            || ' capacity, length or staffing rules'
        FROM touch_sessions s
        JOIN touch_pools p ON p.code = s.pool_code
        WHERE s.status != 'cancelled'
          AND (s.visitor_count > p.capacity
               OR s.planned_end_minutes - s.start_minutes
                  > p.max_session_minutes
               OR s.staff_count * 15 < s.visitor_count)
        """,
    ),
    (
        "touch session overlap including rest buffer",
        """
        SELECT 'sessions ' || a.id || ' and ' || b.id
            || ' overlap in pool ' || a.pool_code
        FROM touch_sessions a
        JOIN touch_sessions b
          ON b.pool_code = a.pool_code AND b.id > a.id
         AND b.session_on = a.session_on
        JOIN touch_pools p ON p.code = a.pool_code
        WHERE a.status IN ('scheduled', 'open')
          AND b.status IN ('scheduled', 'open')
          AND a.start_minutes < b.planned_end_minutes
                                 + p.rest_minutes_between
          AND b.start_minutes < a.planned_end_minutes
                                 + p.rest_minutes_between
        """,
    ),
    (
        "touch pool stocked species are handleable",
        """
        SELECT 'species ' || ps.species_code || ' is '
            || s.temperament || ' but stocked in ' || ps.pool_code
        FROM touch_pool_species ps
        JOIN species s ON s.code = ps.species_code
        WHERE s.temperament IN ('aggressive', 'territorial')
        """,
    ),
    (
        "touch session opening evidence",
        """
        SELECT 'session ' || s.id || ' opened without fresh'
            || ' in-band water evidence'
        FROM touch_sessions s
        WHERE s.status IN ('open', 'closed')
          AND (s.water_checked_minutes IS NULL
               OR s.start_minutes - s.water_checked_minutes
                  NOT BETWEEN 0 AND 120
               OR EXISTS (
                    SELECT 1 FROM touch_pool_species ps
                    JOIN species sp ON sp.code = ps.species_code
                    WHERE ps.pool_code = s.pool_code
                      AND (s.water_temp_c < sp.temp_min_c
                           OR s.water_temp_c > sp.temp_max_c)))
        """,
    ),
    (
        "touch incident follow-up evidence",
        """
        SELECT 'incident ' || id || ' serious follow-up evidence'
            || ' is incomplete'
        FROM touch_incidents
        WHERE (severity = 'serious' AND follow_up_required = 0)
           OR (status = 'resolved' AND severity = 'serious'
               AND LOWER(resolved_by) = LOWER(first_aid_by))
           OR (status = 'resolved' AND resolved_on < reported_on)
        """,
    ),
    (
        "dock booking door fit and cold chain",
        """
        SELECT 'booking ' || b.id || ' breaks door ' || d.code
            || ' length or cold-chain rules'
        FROM dock_bookings b
        JOIN dock_doors d ON d.code = b.door_code
        WHERE b.status != 'cancelled'
          AND (b.vehicle_length_m > d.max_vehicle_length_m
               OR (b.cargo_kind IN ('frozen', 'chilled')
                   AND d.cold_chain = 0))
        """,
    ),
    (
        "dock door overlap and cargo segregation",
        """
        SELECT 'bookings ' || a.id || ' and ' || b.id
            || ' overlap or break segregation'
        FROM dock_bookings a
        JOIN dock_bookings b
          ON b.id > a.id AND b.booked_on = a.booked_on
        WHERE a.status IN ('booked', 'arrived', 'unloading')
          AND b.status IN ('booked', 'arrived', 'unloading')
          AND a.start_minutes < b.planned_end_minutes
          AND b.start_minutes < a.planned_end_minutes
          AND (a.door_code = b.door_code
               OR (a.cargo_kind = 'chemicals'
                   AND b.cargo_kind IN ('frozen', 'chilled',
                                        'live-animals'))
               OR (b.cargo_kind = 'chemicals'
                   AND a.cargo_kind IN ('frozen', 'chilled',
                                        'live-animals')))
        """,
    ),
    (
        "dock inspection verdict and quantities",
        """
        SELECT 'inspection ' || i.id || ' verdict or quantities'
            || ' do not add up'
        FROM dock_inspections i
        JOIN dock_bookings b ON b.id = i.booking_id
        WHERE i.quantity_accepted
              != i.quantity_received - i.quantity_rejected
           OR (b.cargo_kind IN ('frozen', 'chilled', 'live-animals')
               AND i.temp_c IS NULL)
           OR i.verdict != CASE
                WHEN b.cargo_kind = 'frozen'
                    THEN CASE WHEN i.temp_c BETWEEN -40.0 AND -18.0
                              THEN 'pass' ELSE 'fail' END
                WHEN b.cargo_kind = 'chilled'
                    THEN CASE WHEN i.temp_c BETWEEN 0.0 AND 5.0
                              THEN 'pass' ELSE 'fail' END
                WHEN b.cargo_kind = 'live-animals'
                    THEN CASE WHEN i.temp_c BETWEEN 15.0 AND 25.0
                              THEN 'pass' ELSE 'fail' END
                ELSE i.verdict END
           OR (i.verdict = 'fail' AND i.quantity_rejected = 0)
        """,
    ),
    (
        "dock completion evidence and overstay",
        """
        SELECT 'booking ' || b.id || ' completed without inspection'
            || ' or with wrong overstay'
        FROM dock_bookings b
        WHERE b.status = 'completed'
          AND ((b.cargo_kind IN ('frozen', 'chilled', 'live-animals')
                AND NOT EXISTS (SELECT 1 FROM dock_inspections i
                                WHERE i.booking_id = b.id))
               OR b.overstay_minutes != MAX(0, b.departed_minutes
                                              - b.planned_end_minutes)
               OR b.departed_minutes <= b.arrived_minutes)
        """,
    ),
    (
        "garment wash life and status",
        """
        SELECT 'garment ' || g.code || ' is ' || g.status
            || ' past its wash limit'
        FROM garments g
        JOIN garment_types t ON t.code = g.type_code
        WHERE g.wash_count > t.max_washes
           OR (g.status IN ('in-stock', 'issued')
               AND g.wash_count >= t.max_washes)
        """,
    ),
    (
        "garment issue matches garment status",
        """
        SELECT 'garment ' || g.code || ' is ' || g.status
            || ' but its open issue disagrees'
        FROM garments g
        WHERE (g.status = 'issued') != EXISTS (
                SELECT 1 FROM garment_issues i
                WHERE i.garment_code = g.code AND i.status = 'out')
        """,
    ),
    (
        "garment hold limits per keeper",
        """
        SELECT 'keeper ' || i.keeper_code || ' holds too many '
            || t.category || ' items'
        FROM garment_issues i
        JOIN garments g ON g.code = i.garment_code
        JOIN garment_types t ON t.code = g.type_code
        WHERE i.status = 'out'
        GROUP BY i.keeper_code, t.category
        HAVING COUNT(*) > CASE t.category
            WHEN 'uniform' THEN 5
            WHEN 'ppe' THEN 3
            ELSE 2 END
        """,
    ),
    (
        "garment charge arithmetic and waiver",
        """
        SELECT 'issue ' || i.id || ' charge does not follow'
            || ' condition or waiver rules'
        FROM garment_issues i
        JOIN garments g ON g.code = i.garment_code
        JOIN garment_types t ON t.code = g.type_code
        WHERE (i.return_condition = 'good' AND i.charge_cents != 0)
           OR (i.return_condition = 'lost'
               AND i.charge_cents != t.replacement_charge_cents)
           OR (i.status = 'waived'
               AND LOWER(i.waived_by) = LOWER(i.issued_by))
           OR (i.status = 'charged' AND i.charge_cents = 0)
        """,
    ),
    (
        "sleepover capacity and viability bounds",
        """
        SELECT 'night ' || n.code || ' holds ' || COALESCE(SUM(
            b.adults + b.children), 0) || ' guests over capacity '
            || n.capacity
        FROM sleepover_nights n
        LEFT JOIN sleepover_bookings b ON b.night_code = n.code
            AND b.status IN ('booked', 'checked-in', 'no-show')
        GROUP BY n.code, n.capacity
        HAVING COALESCE(SUM(b.adults + b.children), 0) > n.capacity
        """,
    ),
    (
        "sleepover booking money arithmetic",
        """
        SELECT 'booking ' || b.id || ' money does not follow'
            || ' price, deposit or refund rules'
        FROM sleepover_bookings b
        JOIN sleepover_nights n ON n.code = b.night_code
        WHERE b.total_cents != n.price_cents * (b.adults + b.children)
           OR b.deposit_due_cents != (b.total_cents
                * n.deposit_percent + 99) / 100
           OR b.paid_cents > b.total_cents
           OR b.refund_cents > b.paid_cents
           OR (b.status = 'checked-in' AND b.paid_cents != b.total_cents)
        """,
    ),
    (
        "sleepover chaperone ratio and minimum age",
        """
        SELECT 'booking ' || b.id || ' breaks chaperone or age rules'
        FROM sleepover_bookings b
        WHERE b.children > 0
          AND (b.youngest_age < 6
               OR b.adults * CASE WHEN b.youngest_age < 8
                    THEN 5 ELSE 8 END < b.children)
        """,
    ),
    (
        "sleepover confirmed night staffing",
        """
        SELECT 'night ' || n.code || ' confirmed without safe staffing'
        FROM sleepover_nights n
        WHERE n.status IN ('confirmed', 'completed')
          AND (NOT EXISTS (
                SELECT 1 FROM sleepover_staff s
                WHERE s.night_code = n.code AND s.role = 'lead'
                  AND s.keeper_code IS NOT NULL)
               OR NOT EXISTS (
                SELECT 1 FROM sleepover_staff s
                WHERE s.night_code = n.code
                  AND s.role = 'first-aider')
               OR (SELECT COUNT(*) FROM sleepover_staff s
                   WHERE s.night_code = n.code)
                  < MAX(2, ((SELECT COALESCE(SUM(adults + children), 0)
                        FROM sleepover_bookings b
                        WHERE b.night_code = n.code
                          AND b.status IN ('booked', 'checked-in',
                                           'no-show')) + 19) / 20))
        """,
    ),
    (
        "sleepover volunteer safeguarding on the night",
        """
        SELECT 'volunteer ' || s.volunteer_code
            || ' staffs night ' || n.code
            || ' without live safeguarding checks'
        FROM sleepover_staff s
        JOIN sleepover_nights n ON n.code = s.night_code
        WHERE s.volunteer_code IS NOT NULL
          AND EXISTS (
            SELECT 1 FROM (SELECT 'safeguarding' AS kind
                           UNION SELECT 'background-check') k
            WHERE NOT EXISTS (
                SELECT 1 FROM volunteer_checks c
                WHERE c.volunteer_code = s.volunteer_code
                  AND c.kind = k.kind AND c.outcome = 'passed'
                  AND c.completed_on <= n.night_date
                  AND (c.expires_on IS NULL
                       OR c.expires_on >= n.night_date)
                  AND NOT EXISTS (
                    SELECT 1 FROM volunteer_checks f
                    WHERE f.volunteer_code = s.volunteer_code
                      AND f.kind = k.kind AND f.outcome = 'failed'
                      AND f.completed_on >= c.completed_on
                      AND f.completed_on <= n.night_date)))
        """,
    ),
    (
        "sleepover night and booking status consistency",
        """
        SELECT 'booking ' || b.id || ' is ' || b.status
            || ' on ' || n.status || ' night ' || n.code
        FROM sleepover_bookings b
        JOIN sleepover_nights n ON n.code = b.night_code
        WHERE (n.status = 'completed'
               AND b.status IN ('booked', 'waitlisted'))
           OR (n.status = 'cancelled' AND b.status != 'cancelled')
           OR (b.status = 'checked-in'
               AND n.status NOT IN ('confirmed', 'completed'))
           OR (b.status = 'no-show' AND n.status != 'completed')
        """,
    ),
    (
        "gift card balance follows its ledger",
        """
        SELECT 'gift card ' || c.code || ' balance '
            || c.balance_cents || ' disagrees with its ledger'
        FROM gift_cards c
        WHERE c.balance_cents != COALESCE((
                SELECT SUM(t.delta_cents)
                FROM gift_card_transactions t
                WHERE t.card_code = c.code), 0)
           OR c.balance_cents != COALESCE((
                SELECT t.balance_after_cents
                FROM gift_card_transactions t
                WHERE t.card_code = c.code
                ORDER BY t.id DESC LIMIT 1), 0)
        """,
    ),
    (
        "gift card kind rules and caps",
        """
        SELECT 'gift card ' || c.code || ' breaks ' || c.kind
            || ' kind rules'
        FROM gift_cards c
        WHERE c.balance_cents > 100000
           OR (c.kind = 'promotional' AND EXISTS (
                SELECT 1 FROM gift_card_transactions t
                WHERE t.card_code = c.code
                  AND (t.kind IN ('reload', 'refund')
                       OR (t.kind = 'issue'
                           AND t.delta_cents > 10000))))
           OR (c.kind = 'gift' AND EXISTS (
                SELECT 1 FROM gift_card_transactions t
                WHERE t.card_code = c.code AND t.kind = 'issue'
                  AND t.delta_cents > 50000))
           OR (c.kind = 'compensation' AND c.reference = '')
        """,
    ),
    (
        "gift card return credit within spend",
        """
        SELECT 'gift card ' || c.code
            || ' credited back more than it spent'
        FROM gift_cards c
        WHERE COALESCE((SELECT SUM(t.delta_cents)
                FROM gift_card_transactions t
                WHERE t.card_code = c.code
                  AND t.kind = 'return-credit'), 0)
            > COALESCE((SELECT -SUM(t.delta_cents)
                FROM gift_card_transactions t
                WHERE t.card_code = c.code
                  AND t.kind = 'redeem'), 0)
        """,
    ),
    (
        "gift card replacement and cancellation evidence",
        """
        SELECT 'gift card ' || c.code || ' is ' || c.status
            || ' without the movement that proves it'
        FROM gift_cards c
        WHERE (c.status = 'replaced' AND NOT EXISTS (
                SELECT 1 FROM gift_cards s
                WHERE s.replaces_code = c.code))
           OR (c.status = 'cancelled' AND NOT EXISTS (
                SELECT 1 FROM gift_card_transactions t
                WHERE t.card_code = c.code AND t.kind = 'refund'))
           OR (c.status = 'expired' AND c.balance_cents != 0)
        """,
    ),
    (
        "cleaning inspection verdict follows pass score",
        """
        SELECT 'inspection ' || i.id || ' on ' || i.zone_code
            || ' verdict disagrees with score ' || i.score
        FROM cleaning_inspections i
        JOIN cleaning_zones z ON z.code = i.zone_code
        WHERE i.passed != (i.score >= z.pass_score)
        """,
    ),
    (
        "cleaning action evidence follows failed inspection",
        """
        SELECT 'cleaning action ' || a.id || ' on ' || a.zone_code
            || ' lacks valid reclean evidence'
        FROM cleaning_actions a
        WHERE a.status = 'completed'
          AND NOT EXISTS (
            SELECT 1 FROM cleaning_records c
            WHERE c.id = a.cleaning_id
              AND c.zone_code = a.zone_code
              AND c.kind IN ('routine', 'deep')
              AND c.cleaned_on >= a.opened_on)
        """,
    ),
    (
        "spill response arithmetic and target",
        """
        SELECT 'spill report ' || r.id || ' response arithmetic'
            || ' or target verdict disagrees'
        FROM spill_reports r
        JOIN cleaning_records c ON c.id = r.resolved_cleaning_id
        WHERE c.zone_code != r.zone_code
           OR c.kind != CASE WHEN r.kind = 'biohazard'
                THEN 'biohazard' ELSE 'spill' END
           OR r.response_minutes != CAST(
                (julianday(c.cleaned_on) - julianday(r.reported_on))
                    * 1440 + c.cleaned_minutes - r.reported_minutes
                AS INTEGER)
           OR r.target_met != (r.response_minutes <= r.target_minutes)
        """,
    ),
    (
        "cleaning action deadline follows failure",
        """
        SELECT 'cleaning action ' || a.id || ' deadline '
            || a.deadline_on || ' is not the day after failure'
        FROM cleaning_actions a
        WHERE a.deadline_on != date(a.opened_on, '+1 day')
        """,
    ),
    (
        "tree work deadline follows severity",
        """
        SELECT 'tree work ' || w.id || ' deadline ' || w.deadline_on
            || ' disagrees with ' || w.severity || ' severity'
        FROM tree_work w
        WHERE w.deadline_on != date(w.raised_on, '+' || CASE w.severity
                WHEN 'routine' THEN 180
                WHEN 'urgent' THEN 30
                ELSE 2 END || ' days')
        """,
    ),
    (
        "protected tree work carries consent",
        """
        SELECT 'tree work ' || w.id || ' on protected tree '
            || w.tree_code || ' completed without consent'
        FROM tree_work w
        JOIN grounds_trees t ON t.code = w.tree_code
        WHERE w.status = 'completed' AND t.protected = 1
          AND w.kind != 'deadwood-removal'
          AND w.consent_reference = ''
        """,
    ),
    (
        "nesting season work had a clear check",
        """
        SELECT 'tree work ' || w.id || ' on ' || w.tree_code
            || ' completed in nesting season without a clear check'
        FROM tree_work w
        WHERE w.status = 'completed' AND w.kind != 'stump-grind'
          AND CAST(strftime('%m', w.completed_on) AS INTEGER)
              BETWEEN 3 AND 8
          AND NOT EXISTS (
            SELECT 1 FROM nesting_checks n
            WHERE n.tree_code = w.tree_code
              AND n.checked_on <= w.completed_on
              AND n.checked_on >= date(w.completed_on, '-14 days')
              AND n.active_nests = 0
              AND NOT EXISTS (
                SELECT 1 FROM nesting_checks later
                WHERE later.tree_code = w.tree_code
                  AND later.checked_on > n.checked_on
                  AND later.checked_on <= w.completed_on
                  AND later.active_nests > 0))
        """,
    ),
    (
        "felled tree follows fell work",
        """
        SELECT 'tree ' || t.code || ' is felled without completed'
            || ' fell work'
        FROM grounds_trees t
        WHERE t.status = 'felled'
          AND NOT EXISTS (
            SELECT 1 FROM tree_work w
            WHERE w.tree_code = t.code AND w.kind = 'fell'
              AND w.status = 'completed')
        """,
    ),
)
