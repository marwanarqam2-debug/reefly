"""Venue and programmes: habitat, education, feedback, hire, media, insurance, grants.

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
        "habitat salinity fit",
        """
        SELECT 'feature ' || f.code || ' (' || f.kind
            || ') does not fit ' || t.salinity_class
            || ' tank ' || f.tank_code
        FROM habitat_features f
        JOIN tanks t ON t.code = f.tank_code
        WHERE f.status != 'removed'
          AND ((f.kind = 'planting' AND t.salinity_class = 'marine')
               OR (f.kind = 'macroalgae-bed'
                   AND t.salinity_class = 'fresh')
               OR (f.kind = 'coral-structure'
                   AND t.salinity_class != 'marine'))
        """,
    ),
    (
        "habitat coverage cap",
        """
        SELECT 'tank ' || tank_code || ' habitat coverage '
            || ROUND(SUM(coverage_percent), 1) || '% exceeds 100%'
        FROM habitat_features
        WHERE status IN ('active', 'quarantined')
        GROUP BY tank_code
        HAVING SUM(coverage_percent) > 100.001
        """,
    ),
    (
        "habitat inspection window",
        """
        SELECT 'inspection ' || i.id || ' on ' || i.inspected_on
            || ' is outside feature ' || f.code || ' life '
            || COALESCE(f.installed_on, 'uninstalled') || ' to '
            || COALESCE(f.removed_on, 'present')
        FROM habitat_inspections i
        JOIN habitat_features f ON f.code = i.feature_code
        WHERE f.installed_on IS NULL
           OR i.inspected_on < f.installed_on
           OR (f.removed_on IS NOT NULL
               AND i.inspected_on > f.removed_on)
        """,
    ),
    (
        "habitat work window",
        """
        SELECT 'work ' || w.id || ' (' || w.kind || ') scheduled '
            || w.scheduled_on || ' completed '
            || COALESCE(w.completed_on, 'never')
            || ' on feature ' || f.code || ' (' || f.status || ')'
        FROM habitat_work w
        JOIN habitat_features f ON f.code = w.feature_code
        WHERE f.installed_on IS NULL
           OR w.scheduled_on < f.installed_on
           OR (w.status = 'done' AND w.kind = 'remove'
               AND (f.status != 'removed'
                    OR f.removed_on != w.completed_on))
           OR (w.status = 'scheduled' AND f.status = 'removed')
        """,
    ),
    (
        "education session capacity",
        """
        SELECT 'session ' || s.id || ' has ' || SUM(b.children + b.adults)
            || ' booked over capacity ' || s.capacity
        FROM education_sessions s
        JOIN education_bookings b ON b.session_id = s.id
            AND b.status IN ('booked', 'checked-in')
        GROUP BY s.id, s.capacity
        HAVING SUM(b.children + b.adults) > s.capacity
        """,
    ),
    (
        "education booking arithmetic",
        """
        SELECT 'booking ' || b.id || ' fee ' || b.fee_cents
            || ' does not match party ' || (b.children + b.adults)
            || ' x ' || p.fee_cents || ' (status ' || b.status || ')'
        FROM education_bookings b
        JOIN education_sessions s ON s.id = b.session_id
        JOIN education_programmes p ON p.code = s.programme_code
        WHERE (b.status IN ('booked', 'checked-in', 'completed')
               AND b.fee_cents != (b.children + b.adults) * p.fee_cents)
           OR (b.status IN ('waitlisted', 'cancelled', 'no-show')
               AND b.fee_cents != 0)
           OR COALESCE(b.attended_children, 0) > b.children
           OR COALESCE(b.attended_adults, 0) > b.adults
        """,
    ),
    (
        "education educator overlap",
        """
        SELECT 'educator ' || a.educator_code || ' leads sessions '
            || a.id || ' and ' || b.id || ' overlapping on '
            || a.session_on
        FROM education_sessions a
        JOIN education_sessions b
          ON b.educator_code = a.educator_code
         AND b.session_on = a.session_on AND b.id > a.id
        WHERE a.status IN ('scheduled', 'checked-in')
          AND b.status IN ('scheduled', 'checked-in')
          AND a.start_minute < b.start_minute + b.duration_minutes
          AND b.start_minute < a.start_minute + a.duration_minutes
        """,
    ),
    (
        "education venue and ratio",
        """
        SELECT 'session ' || s.id || ' tank ' || s.tank_code
            || ' is not in exhibit ' || s.exhibit_code
        FROM education_sessions s
        JOIN tanks t ON t.code = s.tank_code
        WHERE t.exhibit_code != s.exhibit_code
        """,
    ),
    (
        "education booking fit",
        """
        SELECT 'booking ' || b.id || ' (' || b.children || ' children, '
            || b.adults || ' adults, ages '
            || COALESCE(b.youngest_age, -1) || '-'
            || COALESCE(b.oldest_age, -1) || ') does not fit programme '
            || p.code
        FROM education_bookings b
        JOIN education_sessions s ON s.id = b.session_id
        JOIN education_programmes p ON p.code = s.programme_code
        WHERE b.status IN ('booked', 'waitlisted', 'checked-in',
                           'completed')
          AND ((b.children > 0
                AND (b.youngest_age < p.age_min
                     OR b.oldest_age > p.age_max
                     OR b.adults * p.max_children_per_adult < b.children))
               OR (p.audience = 'adult' AND b.children > 0)
               OR (p.audience IN ('school', 'family')
                   AND b.children = 0))
        """,
    ),
    (
        "education feedback state",
        """
        SELECT 'feedback ' || f.id || ' on session ' || s.id
            || ' which is ' || s.status
        FROM education_feedback f
        JOIN education_sessions s ON s.id = f.session_id
        WHERE s.status != 'completed'
           OR f.recorded_on < s.session_on
        """,
    ),
    (
        "education attendance totals",
        """
        SELECT 'session ' || s.id || ' attendance '
            || s.attendance_children || '+' || s.attendance_adults
            || ' does not match its completed bookings'
        FROM education_sessions s
        LEFT JOIN education_bookings b ON b.session_id = s.id
            AND b.status = 'completed'
        WHERE s.status = 'completed'
        GROUP BY s.id, s.attendance_children, s.attendance_adults
        HAVING s.attendance_children
                   != COALESCE(SUM(b.attended_children), 0)
            OR s.attendance_adults
                   != COALESCE(SUM(b.attended_adults), 0)
        """,
    ),
    (
        "feedback priority derivation",
        """
        SELECT 'case ' || code || ' (' || category || ', rating '
            || rating || ') has priority ' || priority
            || ' below its derived floor'
        FROM feedback_cases
        WHERE (category IN ('safety', 'accessibility')
               AND priority != 'urgent')
           OR (category NOT IN ('safety', 'accessibility')
               AND rating <= 2 AND priority NOT IN ('high', 'urgent'))
           OR (category NOT IN ('safety', 'accessibility')
               AND rating = 3 AND priority = 'low')
        """,
    ),
    (
        "feedback sla date",
        """
        SELECT 'case ' || code || ' SLA due ' || sla_due_on
            || ' does not follow priority ' || priority
            || ' from ' || reported_on
        FROM feedback_cases
        WHERE reopened_count = 0
          AND sla_due_on != date(reported_on,
              CASE priority
                  WHEN 'urgent' THEN '+1 days'
                  WHEN 'high' THEN '+3 days'
                  WHEN 'normal' THEN '+7 days'
                  ELSE '+14 days' END)
        """,
    ),
    (
        "feedback resolution response",
        """
        SELECT 'case ' || c.code || ' is ' || c.status
            || ' with no response on record'
        FROM feedback_cases c
        WHERE c.status IN ('resolved', 'closed')
          AND NOT EXISTS (
              SELECT 1 FROM feedback_responses r
              WHERE r.case_code = c.code)
        """,
    ),
    (
        "feedback compensation approval",
        """
        SELECT 'case ' || code || ' compensation ' || compensation_cents
            || ' approved by ' || COALESCE(compensation_approved_by, 'nobody')
            || ' for assignee ' || COALESCE(assignee_code, 'nobody')
        FROM feedback_cases
        WHERE compensation_cents > 5000
          AND (compensation_approved_by IS NULL
               OR compensation_approved_by = assignee_code)
        """,
    ),
    (
        "feedback safety closure link",
        """
        SELECT 'safety case ' || code || ' closed with no incident'
            || ' link or reference'
        FROM feedback_cases
        WHERE category = 'safety' AND status = 'closed'
          AND safety_incident_code IS NULL AND safety_reference = ''
        """,
    ),
    (
        "feedback response window",
        """
        SELECT 'response ' || r.id || ' on ' || r.responded_on
            || ' is outside case ' || c.code || ' life '
            || c.reported_on || ' to ' || COALESCE(c.closed_on, 'open')
        FROM feedback_responses r
        JOIN feedback_cases c ON c.code = r.case_code
        WHERE r.responded_on < c.reported_on
           OR (c.closed_on IS NOT NULL AND c.reopened_count = 0
               AND r.responded_on > c.closed_on)
        """,
    ),
    (
        "feedback event link exhibit",
        """
        SELECT 'case ' || c.code || ' links event ' || c.event_code
            || ' in exhibit ' || e.exhibit_code
            || ' but names exhibit ' || c.exhibit_code
        FROM feedback_cases c
        JOIN events e ON e.code = c.event_code
        WHERE c.exhibit_code IS NOT NULL
          AND e.exhibit_code IS NOT NULL
          AND e.exhibit_code != c.exhibit_code
        """,
    ),
    (
        "hire booking arithmetic",
        """
        SELECT 'booking ' || code || ' total ' || total_cents
            || ' != fee ' || hire_fee_cents || ' - discount '
            || discount_cents || ' + add-ons ' || addons_cents
            || ' or deposit due ' || deposit_due_cents
        FROM hire_bookings
        WHERE total_cents
                  != hire_fee_cents - discount_cents + addons_cents
           OR deposit_due_cents != (total_cents + 3) / 4
           OR addons_cents != COALESCE((
                  SELECT SUM(total_cents) FROM hire_addons
                  WHERE booking_code = hire_bookings.code), 0)
        """,
    ),
    (
        "hire booking capacity",
        """
        SELECT 'booking ' || b.code || ' has ' || b.guests
            || ' guests over the ' || b.layout || ' capacity of '
            || b.space_code
        FROM hire_bookings b
        JOIN hire_spaces s ON s.code = b.space_code
        WHERE b.guests > CASE WHEN b.layout = 'standing'
                              THEN s.standing_capacity
                              ELSE s.seated_capacity END
           OR (b.actual_guests IS NOT NULL AND b.actual_guests >
               CASE WHEN b.layout = 'standing'
                    THEN s.standing_capacity
                    ELSE s.seated_capacity END)
        """,
    ),
    (
        "hire booking overlap",
        """
        SELECT 'bookings ' || a.code || ' and ' || b.code
            || ' overlap in ' || a.space_code || ' on ' || a.event_on
        FROM hire_bookings a
        JOIN hire_bookings b
          ON b.space_code = a.space_code AND b.event_on = a.event_on
         AND b.code > a.code
        JOIN hire_spaces s ON s.code = a.space_code
        WHERE a.status IN ('confirmed', 'completed', 'no-show')
          AND b.status IN ('confirmed', 'completed', 'no-show')
          AND a.start_minutes - s.setup_minutes
              < b.end_minutes + s.teardown_minutes
          AND b.start_minutes - s.setup_minutes
              < a.end_minutes + s.teardown_minutes
        """,
    ),
    (
        "hire confirmed deposit",
        """
        SELECT 'booking ' || code || ' is ' || status
            || ' with deposit ' || deposit_paid_cents || ' of '
            || deposit_due_cents || ' cents'
        FROM hire_bookings
        WHERE status IN ('confirmed', 'completed', 'no-show')
          AND deposit_paid_cents < deposit_due_cents
        """,
    ),
    (
        "hire after-hours duty manager",
        """
        SELECT 'booking ' || code || ' runs after hours with no'
            || ' duty manager'
        FROM hire_bookings
        WHERE status IN ('confirmed', 'completed', 'no-show')
          AND (start_minutes < 480 OR end_minutes > 1080)
          AND duty_manager_code IS NULL
        """,
    ),
    (
        "hire addon guests and escort",
        """
        SELECT 'add-on ' || a.id || ' (' || a.kind || ' x' || a.quantity
            || ') breaks the guest or escort rule on booking '
            || a.booking_code
        FROM hire_addons a
        JOIN hire_bookings b ON b.code = a.booking_code
        WHERE (a.kind IN ('catering', 'encounter', 'tour')
               AND a.quantity > b.guests)
           OR (a.kind IN ('encounter', 'tour')
               AND (a.keeper_code IS NULL
                    OR a.keeper_code = b.duty_manager_code))
           OR a.total_cents != a.quantity * a.unit_cents
        """,
    ),
    (
        "hire refund within paid",
        """
        SELECT 'booking ' || code || ' refund ' || refund_cents
            || ' exceeds paid '
            || (deposit_paid_cents + balance_paid_cents)
        FROM hire_bookings
        WHERE refund_cents > deposit_paid_cents + balance_paid_cents
           OR deposit_paid_cents + balance_paid_cents > total_cents
        """,
    ),
    (
        "media fee derivation",
        """
        SELECT 'permit ' || code || ' (' || kind || ', crew '
            || crew_size || ') fee ' || fee_cents
            || ' does not follow the rate card'
        FROM media_requests
        WHERE fee_cents != (
            SELECT base + extra + drone_fee
                   + CASE WHEN start_minutes < 480 OR end_minutes > 1080
                          THEN (base + extra + drone_fee) / 2 ELSE 0 END
            FROM (SELECT
                CASE kind WHEN 'news' THEN 0
                          WHEN 'educational' THEN 5000
                          WHEN 'photography' THEN 10000
                          WHEN 'social' THEN 15000
                          WHEN 'documentary' THEN 25000
                          ELSE 50000 END AS base,
                MAX(0, crew_size - 5) * 2000 AS extra,
                drone * 10000 AS drone_fee)
        )
        """,
    ),
    (
        "media approval gates",
        """
        SELECT 'permit ' || code || ' is ' || status
            || ' without escort, welfare sign-off or insurance'
        FROM media_requests
        WHERE status IN ('approved', 'scheduled', 'completed')
          AND (escort_code IS NULL
               OR ((flash = 1 OR night_work = 1
                    OR animal_interaction = 1 OR drone = 1)
                   AND welfare_approved_by IS NULL)
               OR (kind IN ('commercial', 'documentary', 'social',
                            'photography')
                   AND (insurance_reference = ''
                        OR insurance_expiry_on IS NULL
                        OR insurance_expiry_on < shoot_on)))
        """,
    ),
    (
        "media shoot overlap",
        """
        SELECT 'permits ' || a.code || ' and ' || b.code
            || ' overlap in exhibit ' || a.exhibit_code
            || ' on ' || a.shoot_on
        FROM media_requests a
        JOIN media_requests b
          ON b.exhibit_code = a.exhibit_code
         AND b.shoot_on = a.shoot_on AND b.code > a.code
        WHERE a.exhibit_code IS NOT NULL
          AND a.status IN ('approved', 'scheduled', 'completed')
          AND b.status IN ('approved', 'scheduled', 'completed')
          AND a.start_minutes < b.end_minutes
          AND b.start_minutes < a.end_minutes
        """,
    ),
    (
        "media fee settlement",
        """
        SELECT 'permit ' || code || ' is ' || status || ' with paid '
            || paid_cents || ' against fee ' || fee_cents
            || ' (waived ' || fee_waived || ')'
        FROM media_requests
        WHERE paid_cents > fee_cents
           OR (fee_waived = 1 AND paid_cents != 0)
           OR (status IN ('scheduled', 'completed')
               AND fee_waived = 0 AND paid_cents < fee_cents)
           OR refund_cents > paid_cents
        """,
    ),
    (
        "media footage duty",
        """
        SELECT 'permit ' || code || ' (' || kind || ') completed'
            || ' with footage due ' || COALESCE(footage_due_on, 'unset')
        FROM media_requests
        WHERE status = 'completed'
          AND ((kind IN ('documentary', 'commercial', 'social')
                AND (footage_due_on IS NULL
                     OR footage_due_on != date(shoot_on, '+30 days')))
               OR (kind NOT IN ('documentary', 'commercial', 'social')
                   AND footage_due_on IS NOT NULL))
        """,
    ),
    (
        "media tank exhibit match",
        """
        SELECT 'permit ' || m.code || ' names tank ' || m.tank_code
            || ' in exhibit ' || t.exhibit_code || ' but exhibit '
            || m.exhibit_code
        FROM media_requests m
        JOIN tanks t ON t.code = m.tank_code
        WHERE m.exhibit_code IS NOT NULL
          AND t.exhibit_code != m.exhibit_code
        """,
    ),
    (
        "insurance policy overlap",
        """
        SELECT 'active ' || a.kind || ' policies ' || a.code
            || ' and ' || b.code || ' overlap'
        FROM insurance_policies a
        JOIN insurance_policies b
          ON b.kind = a.kind AND b.code > a.code
        WHERE a.status = 'active' AND b.status = 'active'
          AND a.starts_on <= b.ends_on AND b.starts_on <= a.ends_on
        """,
    ),
    (
        "insurance premium schedule",
        """
        SELECT 'policy ' || p.code || ' installments sum to '
            || COALESCE(SUM(i.amount_cents), 0)
            || ' against premium ' || p.premium_cents
        FROM insurance_policies p
        LEFT JOIN premium_installments i ON i.policy_code = p.code
        GROUP BY p.code
        HAVING COALESCE(SUM(i.amount_cents), 0) != p.premium_cents
            OR COUNT(i.id) != p.installment_count
        """,
    ),
    (
        "insurance claim period and coverage",
        """
        SELECT 'claim ' || c.code || ' (' || c.loss_kind
            || ') does not fit policy ' || p.code || ' (' || p.kind
            || ', ' || p.starts_on || '..' || p.ends_on || ')'
        FROM insurance_claims c
        JOIN insurance_policies p ON p.code = c.policy_code
        WHERE c.occurred_on < p.starts_on OR c.occurred_on > p.ends_on
           OR (p.kind = 'public-liability'
               AND c.loss_kind NOT IN ('visitor-injury', 'third-party',
                                       'property-damage'))
           OR (p.kind = 'employer-liability'
               AND c.loss_kind != 'staff-injury')
           OR (p.kind = 'property'
               AND c.loss_kind NOT IN ('property-damage',
                                       'equipment-damage'))
           OR (p.kind = 'livestock' AND c.loss_kind != 'animal-loss')
           OR (p.kind = 'equipment'
               AND c.loss_kind != 'equipment-damage')
           OR (p.kind = 'business-interruption'
               AND c.loss_kind != 'business-interruption')
           OR (p.kind = 'cyber' AND c.loss_kind != 'data-breach')
        """,
    ),
    (
        "insurance claim approval arithmetic",
        """
        SELECT 'claim ' || c.code || ' approved '
            || c.approved_cents || ' breaks the limit/deductible'
            || ' arithmetic on policy ' || p.code
        FROM insurance_claims c
        JOIN insurance_policies p ON p.code = c.policy_code
        WHERE c.status IN ('approved', 'settled')
          AND (c.approved_cents <= 0
               OR c.approved_cents > c.claimed_cents
               OR c.approved_cents
                  > p.coverage_limit_cents - p.deductible_cents
               OR c.paid_cents > c.approved_cents
               OR (c.status = 'settled'
                   AND c.paid_cents != c.approved_cents))
        """,
    ),
    (
        "insurance claim incident link",
        """
        SELECT 'claim ' || c.code || ' disagrees with incident '
            || c.incident_id
        FROM insurance_claims c
        JOIN incidents i ON i.id = c.incident_id
        WHERE i.occurred_on != c.occurred_on
        """,
    ),
    (
        "grant tranche schedule",
        """
        SELECT 'grant ' || g.code || ' tranches sum to '
            || COALESCE(SUM(t.amount_cents), 0)
            || ' against award ' || g.awarded_cents
        FROM grants g
        LEFT JOIN grant_tranches t ON t.grant_code = g.code
        WHERE g.awarded_cents IS NOT NULL
        GROUP BY g.code
        HAVING COALESCE(SUM(t.amount_cents), 0) != g.awarded_cents
        """,
    ),
    (
        "grant expense period and eligibility",
        """
        SELECT 'grant expense ' || e.id || ' (' || e.category
            || ' on ' || e.spent_on || ') does not fit grant '
            || g.code || ' (' || g.purpose || ', ' || g.starts_on
            || '..' || g.ends_on || ')'
        FROM grant_expenses e
        JOIN grants g ON g.code = e.grant_code
        WHERE e.spent_on < g.starts_on OR e.spent_on > g.ends_on
           OR (g.purpose = 'research'
               AND e.category IN ('construction',
                                  'education-materials'))
           OR (g.purpose = 'conservation'
               AND e.category IN ('construction', 'lab',
                                  'education-materials'))
           OR (g.purpose = 'education'
               AND e.category IN ('animals', 'fieldwork', 'lab',
                                  'construction'))
           OR (g.purpose = 'capital'
               AND e.category IN ('staff', 'animals', 'fieldwork',
                                  'lab', 'education-materials',
                                  'travel'))
        """,
    ),
    (
        "grant spending within receipts and match",
        """
        SELECT 'grant ' || g.code || ' spent '
            || COALESCE((SELECT SUM(amount_cents)
                         FROM grant_expenses
                         WHERE grant_code = g.code), 0)
            || ' beyond money received plus match'
        FROM grants g
        WHERE COALESCE((SELECT SUM(amount_cents) FROM grant_expenses
                        WHERE grant_code = g.code), 0)
              > COALESCE((SELECT SUM(received_cents)
                          FROM grant_tranches
                          WHERE grant_code = g.code), 0)
                + COALESCE((SELECT SUM(match_cents)
                            FROM grant_expenses
                            WHERE grant_code = g.code), 0)
        """,
    ),
    (
        "grant closed obligations",
        """
        SELECT 'closed grant ' || g.code || ' still has pending '
            || 'milestones or reports, unmet match or unreturned '
            || 'unspent money'
        FROM grants g
        WHERE g.status = 'closed'
          AND (EXISTS (SELECT 1 FROM grant_milestones m
                       WHERE m.grant_code = g.code
                         AND m.status = 'pending')
               OR EXISTS (SELECT 1 FROM grant_reports r
                          WHERE r.grant_code = g.code
                            AND r.status = 'pending')
               OR COALESCE((SELECT SUM(match_cents)
                            FROM grant_expenses
                            WHERE grant_code = g.code), 0)
                  < (g.awarded_cents * g.match_percent + 99) / 100
               OR g.returned_cents
                  > COALESCE((SELECT SUM(received_cents)
                              FROM grant_tranches
                              WHERE grant_code = g.code), 0)
                    - COALESCE((SELECT SUM(amount_cents)
                                FROM grant_expenses
                                WHERE grant_code = g.code), 0))
        """,
    ),
    (
        "permit span ceiling",
        """
        SELECT 'permit ' || code || ' (' || kind || ') spans '
            || CAST(julianday(valid_to) - julianday(valid_from) + 1
                    AS INTEGER) || ' days beyond its ceiling'
        FROM work_permits
        WHERE julianday(valid_to) - julianday(valid_from) + 1 >
              CASE kind
                WHEN 'hot-work' THEN 1
                WHEN 'confined-space' THEN 1
                WHEN 'chemical-handling' THEN 3
                WHEN 'excavation' THEN 14
                ELSE 7 END
        """,
    ),
    (
        "permit gas verdict arithmetic",
        """
        SELECT 'gas test ' || id || ' verdict ' || verdict
            || ' does not match its readings'
        FROM permit_gas_tests
        WHERE verdict != CASE
            WHEN oxygen_percent BETWEEN 19.5 AND 23.5
                 AND lel_percent < 10.0 AND h2s_ppm < 10.0
                 AND co_ppm < 35.0
            THEN 'pass' ELSE 'fail' END
        """,
    ),
    (
        "active confined permit gas evidence",
        """
        SELECT 'confined-space permit ' || p.code
            || ' is active without a passing gas test on its'
            || ' activation day'
        FROM work_permits p
        WHERE p.kind = 'confined-space' AND p.status = 'active'
          AND NOT EXISTS (
              SELECT 1 FROM permit_gas_tests g
              WHERE g.permit_code = p.code AND g.verdict = 'pass'
                AND g.tested_on = p.activated_on)
        """,
    ),
    (
        "closed permit close-out evidence",
        """
        SELECT 'permit ' || p.code || ' closed with locks applied'
            || ' or a short fire watch'
        FROM work_permits p
        WHERE p.status = 'closed'
          AND (EXISTS (
                   SELECT 1 FROM permit_isolations i
                   WHERE i.permit_code = p.code
                     AND i.removed_on IS NULL)
               OR (p.kind = 'hot-work' AND p.activated_on IS NOT NULL
                   AND COALESCE(p.fire_watch_observed_minutes, -1)
                       < p.fire_watch_minutes))
        """,
    ),
    (
        "active electrical permit isolation",
        """
        SELECT 'electrical permit ' || p.code
            || ' is active with no isolation applied'
        FROM work_permits p
        WHERE p.kind = 'electrical' AND p.status = 'active'
          AND NOT EXISTS (
              SELECT 1 FROM permit_isolations i
              WHERE i.permit_code = p.code AND i.removed_on IS NULL)
        """,
    ),
    (
        "fire inspection verdict arithmetic",
        """
        SELECT 'fire inspection ' || i.id || ' verdict ' || i.verdict
            || ' does not match its evidence'
        FROM fire_inspections i
        JOIN fire_assets a ON a.code = i.asset_code
        WHERE i.verdict != CASE
            WHEN i.inspector_result = 'fail' OR i.defects_found > 0
                 OR (a.kind = 'extinguisher' AND i.reading IS NOT NULL
                     AND i.reading NOT BETWEEN 9.0 AND 15.0)
                 OR (a.kind = 'emergency-light'
                     AND i.reading IS NOT NULL
                     AND i.reading NOT BETWEEN 60.0 AND 600.0)
                 OR (a.kind = 'aed' AND i.reading IS NOT NULL
                     AND i.reading NOT BETWEEN 80.0 AND 100.0)
                 OR (a.kind = 'hydrant' AND i.reading IS NOT NULL
                     AND i.reading NOT BETWEEN 2.0 AND 12.0)
                 OR (a.kind = 'sprinkler-zone'
                     AND i.reading IS NOT NULL
                     AND i.reading NOT BETWEEN 3.0 AND 12.0)
            THEN 'fail' ELSE 'pass' END
        """,
    ),
    (
        "fire asset status pairing",
        """
        SELECT 'fire asset ' || a.code || ' is ' || a.status
            || ' with inconsistent defects or impairment'
        FROM fire_assets a
        WHERE a.status != 'decommissioned'
          AND ((EXISTS (SELECT 1 FROM fire_defects d
                        WHERE d.asset_code = a.code
                          AND d.status = 'open'
                          AND d.severity = 'critical')
                AND a.status != 'out-of-service')
               OR (a.status = 'in-service'
                   AND (EXISTS (SELECT 1 FROM fire_defects d
                                WHERE d.asset_code = a.code
                                  AND d.status = 'open')
                        OR EXISTS (SELECT 1 FROM fire_impairments i
                                   WHERE i.asset_code = a.code
                                     AND i.restored_on IS NULL))))
        """,
    ),
    (
        "fire impairment fire watch",
        """
        SELECT 'impaired ' || a.kind || ' ' || a.code
            || ' has no named fire watch'
        FROM fire_impairments i
        JOIN fire_assets a ON a.code = i.asset_code
        WHERE i.restored_on IS NULL AND i.fire_watch_by = ''
          AND a.kind IN ('alarm-panel', 'sprinkler-zone', 'detector')
        """,
    ),
    (
        "trip meter arithmetic",
        """
        SELECT 'trip ' || id || ' distance/consumption does not'
            || ' match its meters'
        FROM vehicle_trips
        WHERE status = 'returned'
          AND (ABS(distance - (end_meter - start_meter)) > 0.01
               OR (fuel_litres IS NOT NULL AND distance > 0
                   AND ABS(consumption_per_100
                           - fuel_litres / distance * 100.0) > 0.02)
               OR (distance = 0 AND consumption_per_100 IS NOT NULL))
        """,
    ),
    (
        "grounded vehicle pairing",
        """
        SELECT 'vehicle ' || v.code || ' is in service with an open'
            || ' safety defect'
        FROM vehicles v
        WHERE v.status = 'in-service'
          AND EXISTS (SELECT 1 FROM vehicle_defects d
                      WHERE d.vehicle_code = v.code
                        AND d.status = 'open'
                        AND d.safety_critical = 1)
        """,
    ),
    (
        "trip load within capacity",
        """
        SELECT 'trip ' || t.id || ' overloads vehicle '
            || t.vehicle_code
        FROM vehicle_trips t
        JOIN vehicles v ON v.code = t.vehicle_code
        WHERE t.load_kg > v.capacity_kg
           OR t.passengers > v.seats
        """,
    ),
    (
        "key issue pairing",
        """
        SELECT 'key ' || k.code || ' is ' || k.status
            || ' but its open-issue state disagrees'
        FROM key_copies k
        WHERE (k.status = 'issued') != EXISTS (
            SELECT 1 FROM key_issues i
            WHERE i.key_code = k.code AND i.status = 'issued')
        """,
    ),
    (
        "key issue span by level",
        """
        SELECT 'issue ' || i.id || ' of ' || k.level || ' key '
            || k.code || ' runs past its level ceiling'
        FROM key_issues i
        JOIN key_copies k ON k.code = i.key_code
        WHERE julianday(i.due_on) - julianday(i.issued_on) >
            CASE k.level WHEN 'change' THEN 90
                         WHEN 'sub-master' THEN 30
                         WHEN 'master' THEN 7
                         ELSE 1 END
        """,
    ),
    (
        "rekey-required lock pairing",
        """
        SELECT 'lock ' || l.code || ' is ' || l.status
            || ' but its open rekey job state disagrees'
        FROM locks l
        WHERE (l.status = 'rekey-required') != EXISTS (
            SELECT 1 FROM rekey_jobs j
            WHERE j.lock_code = l.code AND j.status = 'open')
          AND l.status != 'decommissioned'
        """,
    ),
    (
        "key audit verdict arithmetic",
        """
        SELECT 'key audit ' || id || ' verdict ' || verdict
            || ' does not match its findings'
        FROM key_audits
        WHERE (verdict = 'pass')
              != (missing_keys = '' AND unexpected_keys = '')
        """,
    ),
    (
        "claimed item pairing",
        """
        SELECT 'item ' || i.code || ' is ' || i.status
            || ' but its released-claim state disagrees'
        FROM found_items i
        WHERE (i.status = 'claimed') != EXISTS (
            SELECT 1 FROM item_claims c
            WHERE c.item_code = i.code AND c.outcome = 'released')
        """,
    ),
    (
        "lost match category and dates",
        """
        SELECT 'report ' || r.code || ' matches item ' || i.code
            || ' across category or time'
        FROM lost_reports r
        JOIN found_items i ON i.code = r.matched_item_code
        WHERE r.status = 'matched'
          AND (r.category != i.category OR i.found_on < r.lost_on)
        """,
    ),
    (
        "disposition retention and witness",
        """
        SELECT 'item ' || code || ' left custody early, unwitnessed'
            || ' or by a forbidden route'
        FROM found_items
        WHERE disposition IS NOT NULL
          AND ((category NOT IN ('perishable', 'medication')
                AND disposition_on <= retention_until)
               OR (valuable = 1 AND disposition_witness = '')
               OR (category IN ('documents', 'cards')
                   AND disposition NOT IN ('returned-to-issuer',
                                           'destroyed'))
               OR (category = 'medication'
                   AND disposition != 'destroyed')
               OR (category = 'cash' AND disposition != 'donated'))
        """,
    ),
    (
        "valuable item safe storage",
        """
        SELECT 'valuable item ' || code || ' is stored in '
            || storage_location || ', not the safe'
        FROM found_items
        WHERE status = 'stored' AND valuable = 1
          AND LOWER(storage_location) != 'safe'
        """,
    ),
    (
        "outlet temperature verdict arithmetic",
        """
        SELECT 'temp check ' || c.id || ' on ' || o.supply
            || ' outlet ' || o.code || ' verdict ' || c.verdict
            || ' does not match its reading'
        FROM outlet_temp_checks c
        JOIN water_outlets o ON o.code = c.outlet_code
        WHERE c.verdict != CASE
            WHEN (o.supply = 'hot' AND c.temp_c >= 50.0
                  AND c.seconds_to_temp <= 60)
              OR (o.supply = 'cold' AND c.temp_c <= 20.0
                  AND c.seconds_to_temp <= 120)
              OR (o.supply = 'mixed'
                  AND c.temp_c BETWEEN 38.0 AND 43.0)
            THEN 'pass' ELSE 'fail' END
        """,
    ),
    (
        "legionella verdict arithmetic",
        """
        SELECT 'sample ' || id || ' verdict ' || verdict
            || ' does not match ' || legionella_cfu || ' CFU/L'
        FROM outlet_samples
        WHERE verdict != CASE
            WHEN legionella_cfu >= 1000 THEN 'fail'
            WHEN legionella_cfu >= 100 THEN 'monitor'
            ELSE 'pass' END
        """,
    ),
    (
        "disinfection clearance evidence",
        """
        SELECT 'disinfect action ' || a.id || ' on ' || a.outlet_code
            || ' completed without a clear later sample'
        FROM hygiene_actions a
        WHERE a.kind = 'disinfect' AND a.status = 'completed'
          AND NOT EXISTS (
            SELECT 1 FROM outlet_samples s
            WHERE s.outlet_code = a.outlet_code
              AND s.sampled_on > a.opened_on
              AND s.legionella_cfu < 100)
        """,
    ),
    (
        "hygiene assessment review span",
        """
        SELECT 'assessment ' || code || ' review date does not'
            || ' follow its ' || risk_rating || ' rating'
        FROM hygiene_assessments
        WHERE julianday(next_review_on) - julianday(assessed_on)
              NOT BETWEEN CASE risk_rating
                              WHEN 'high' THEN 150
                              WHEN 'medium' THEN 330
                              ELSE 690 END
                          AND CASE risk_rating
                              WHEN 'high' THEN 200
                              WHEN 'medium' THEN 400
                              ELSE 760 END
        """,
    ),
)
