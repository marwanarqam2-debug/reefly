"""Animal care and safety invariant checks.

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
        "rescue tank isolation",
        """
        SELECT 'tank ' || a.tank_code || ' holds live rescue cases '
            || a.code || ' and ' || b.code
        FROM rescue_cases a
        JOIN rescue_cases b
          ON b.tank_code = a.tank_code AND b.code > a.code
        WHERE a.status IN ('admitted', 'in-rehab', 'release-ready')
          AND b.status IN ('admitted', 'in-rehab', 'release-ready')
        """,
    ),
    (
        "rescue release readiness",
        """
        SELECT 'rescue case ' || c.code || ' is ' || c.status
            || ' without a qualifying assessment or permit'
        FROM rescue_cases c
        WHERE c.status IN ('release-ready', 'released')
          AND (c.release_approved_by IS NULL
               OR c.release_approved_by = c.lead_code
               OR (c.kind IN ('sea-turtle', 'seal', 'dolphin',
                              'whale')
                   AND c.status = 'released'
                   AND c.permit_reference = '')
               OR NOT EXISTS (
                   SELECT 1 FROM rescue_assessments a
                   WHERE a.case_code = c.code AND a.total >= 16
                     AND a.body_condition >= 3 AND a.mobility >= 3
                     AND a.feeding >= 3 AND a.behaviour >= 3))
        """,
    ),
    (
        "rescue sighting after release",
        """
        SELECT 'sighting ' || s.id || ' predates release of case '
            || s.case_code
        FROM rescue_sightings s
        JOIN rescue_cases c ON c.code = s.case_code
        WHERE c.status != 'released' OR s.sighted_on < c.closed_on
        """,
    ),
    (
        "partnership exclusivity",
        """
        SELECT 'exclusive ' || a.agreement_kind || ' partnerships '
            || a.code || ' and ' || b.code || ' overlap'
        FROM partnerships a
        JOIN partnerships b
          ON b.agreement_kind = a.agreement_kind AND b.code > a.code
        WHERE a.exclusive = 1 AND b.exclusive = 1
          AND a.status IN ('active', 'suspended')
          AND b.status IN ('active', 'suspended')
          AND a.starts_on <= b.ends_on AND b.starts_on <= a.ends_on
        """,
    ),
    (
        "partnership obligation and contribution term",
        """
        SELECT 'partnership ' || p.code || ' has an obligation or '
            || 'contribution outside its term'
        FROM partnerships p
        WHERE EXISTS (SELECT 1 FROM partnership_obligations o
                      WHERE o.partnership_code = p.code
                        AND (o.due_on < p.starts_on
                             OR o.due_on > p.ends_on))
           OR EXISTS (SELECT 1 FROM partnership_contributions c
                      WHERE c.partnership_code = p.code
                        AND (c.due_on < p.starts_on
                             OR c.due_on > p.ends_on))
        """,
    ),
    (
        "partnership renewal chain",
        """
        SELECT 'partnership ' || p.code || ' renews ' || p.renews_code
            || ' but does not start the day after it ends'
        FROM partnerships p
        JOIN partnerships old ON old.code = p.renews_code
        WHERE p.starts_on != date(old.ends_on, '+1 day')
           OR p.partner_name != old.partner_name
        """,
    ),
    (
        "experience session capacity and supervision",
        """
        SELECT 'session ' || s.code || ' holds more guests than'
            || ' capacity or its keepers can supervise'
        FROM experience_sessions s
        JOIN experiences e ON e.code = s.experience_code
        WHERE COALESCE((SELECT SUM(party_size)
                        FROM experience_bookings b
                        WHERE b.session_code = s.code
                          AND b.status IN ('reserved',
                                           'confirmed')), 0)
                > e.capacity
           OR COALESCE((SELECT SUM(party_size)
                        FROM experience_bookings b
                        WHERE b.session_code = s.code
                          AND b.status = 'confirmed'), 0)
                > (SELECT COUNT(*)
                   FROM experience_session_keepers k
                   WHERE k.session_code = s.code)
                  * e.guests_per_keeper
        """,
    ),
    (
        "experience booking eligibility and waiver",
        """
        SELECT 'booking ' || b.code || ' breaks eligibility or'
            || ' was confirmed without a waiver'
        FROM experience_bookings b
        JOIN experience_sessions s ON s.code = b.session_code
        JOIN experiences e ON e.code = s.experience_code
        WHERE b.status != 'cancelled'
          AND (b.youngest_age < e.min_age
               OR (e.requirement != 'none'
                   AND b.requirement_met = 0)
               OR (b.status IN ('confirmed', 'attended',
                                'no-show')
                   AND e.waiver_required = 1
                   AND b.waiver_signed_on IS NULL)
               OR (b.status IN ('confirmed', 'attended',
                                'no-show')
                   AND b.paid_cents < b.total_cents))
        """,
    ),
    (
        "experience cancelled session refunds",
        """
        SELECT 'cancelled session ' || s.code || ' still has a'
            || ' live or under-refunded booking'
        FROM experience_sessions s
        JOIN experience_bookings b ON b.session_code = s.code
        WHERE s.status = 'cancelled'
          AND (b.status IN ('reserved', 'confirmed', 'waitlisted')
               OR (b.cancel_kind = 'session'
                   AND b.refund_cents < b.paid_cents))
        """,
    ),
    (
        "experience session overlap",
        """
        SELECT 'sessions ' || a.code || ' and ' || b.code
            || ' overlap in the same place'
        FROM experience_sessions a
        JOIN experience_sessions b
          ON b.session_date = a.session_date AND b.code > a.code
        JOIN experiences ea ON ea.code = a.experience_code
        JOIN experiences eb ON eb.code = b.experience_code
        WHERE a.status = 'scheduled' AND b.status = 'scheduled'
          AND ((a.tank_code IS NOT NULL
                AND a.tank_code = b.tank_code)
               OR (a.exhibit_code IS NOT NULL
                   AND a.exhibit_code = b.exhibit_code))
          AND time(a.start_time)
              < time(b.start_time,
                     '+' || eb.duration_minutes || ' minutes')
          AND time(b.start_time)
              < time(a.start_time,
                     '+' || ea.duration_minutes || ' minutes')
        """,
    ),
    (
        "access loan and equipment state",
        """
        SELECT 'equipment ' || e.code || ' is ' || e.status
            || ' but its active loans disagree'
        FROM access_equipment e
        WHERE (e.status = 'on-loan'
               AND (SELECT COUNT(*) FROM access_loans l
                    WHERE l.equipment_code = e.code
                      AND l.status = 'active') != 1)
           OR (e.status != 'on-loan'
               AND EXISTS (SELECT 1 FROM access_loans l
                           WHERE l.equipment_code = e.code
                             AND l.status = 'active'))
           OR EXISTS (SELECT 1 FROM access_loans l
                      WHERE l.equipment_code = e.code
                        AND l.charge_cents > l.deposit_cap_cents)
        """,
    ),
    (
        "quiet session clash",
        """
        SELECT 'quiet session ' || q.code || ' overlaps ' || x
        FROM quiet_sessions q
        JOIN (
            SELECT code AS x, event_date AS d, start_time AS t,
                   duration_minutes AS m, exhibit_code AS ex
            FROM events WHERE status = 'scheduled'
            UNION ALL
            SELECT s.code, s.session_date, s.start_time,
                   e.duration_minutes, s.exhibit_code
            FROM experience_sessions s
            JOIN experiences e ON e.code = s.experience_code
            WHERE s.status = 'scheduled'
            UNION ALL
            SELECT code, session_date, start_time,
                   duration_minutes, exhibit_code
            FROM quiet_sessions WHERE status = 'scheduled'
        ) ON d = q.session_date AND x != q.code
        WHERE q.status = 'scheduled'
          AND (q.exhibit_code IS NULL OR ex IS NULL
               OR q.exhibit_code = ex)
          AND time(q.start_time) < time(t, '+' || m || ' minutes')
          AND time(t) < time(q.start_time,
                             '+' || q.duration_minutes
                             || ' minutes')
        """,
    ),
    (
        "welfare profile indicators and scope",
        """
        SELECT 'welfare profile ' || p.code || ' does not carry'
            || ' exactly the five indicators or one scope'
        FROM welfare_profiles p
        WHERE (SELECT COUNT(*) FROM welfare_profile_indicators i
               WHERE i.profile_code = p.code) != 5
           OR (p.species_code IS NULL) = (p.group_label = '')
           OR (p.status = 'active' AND EXISTS (
               SELECT 1 FROM welfare_profiles q
               WHERE q.code != p.code AND q.status = 'active'
                 AND ((p.species_code IS NOT NULL
                       AND q.species_code = p.species_code)
                      OR (p.group_label != ''
                          AND lower(q.group_label)
                              = lower(p.group_label)))))
        """,
    ),
    (
        "welfare indicator assessment band and subject",
        """
        SELECT 'indicator assessment ' || a.code || ' band '
            || a.band || ' disagrees with score '
            || a.weighted_score || ' or its profile species'
        FROM welfare_indicator_assessments a
        JOIN welfare_profiles p ON p.code = a.profile_code
        LEFT JOIN specimens sp ON sp.code = a.specimen_code
        WHERE (a.band = 'good' AND (a.weighted_score < 4.2
               OR min(a.body_condition, a.behaviour, a.appetite,
                      a.social_interaction, a.environment_use) <= 1))
           OR (a.band = 'watch' AND (a.weighted_score < 3.4
               OR a.weighted_score >= 4.2
               OR min(a.body_condition, a.behaviour, a.appetite,
                      a.social_interaction, a.environment_use) <= 1))
           OR (a.band = 'concern' AND a.weighted_score < 2.6)
           OR (a.band = 'critical' AND a.weighted_score >= 2.6)
           OR (p.species_code IS NOT NULL
               AND p.species_code != COALESCE(sp.species_code,
                                              a.species_code))
           OR (a.supersedes_code IS NOT NULL AND NOT EXISTS (
               SELECT 1 FROM welfare_indicator_assessments o
               WHERE o.code = a.supersedes_code
                 AND o.profile_code = a.profile_code
                 AND o.subject_kind = a.subject_kind
                 AND COALESCE(o.specimen_code, '')
                     = COALESCE(a.specimen_code, '')
                 AND COALESCE(o.species_code, '')
                     = COALESCE(a.species_code, '')
                 AND COALESCE(o.tank_code, '')
                     = COALESCE(a.tank_code, '')
                 AND o.assessed_on <= a.assessed_on))
        """,
    ),
    (
        "welfare action plan singularity and outcome",
        """
        SELECT 'welfare plan ' || code || ' is ' || status
            || ' without its outcome, or duplicates a live plan'
        FROM welfare_action_plans
        WHERE (status = 'resolved'
               AND (outcome = '' OR resolved_on IS NULL))
           OR (status != 'resolved' AND resolved_on IS NOT NULL)
           OR (status IN ('open', 'in-progress', 'escalated')
               AND (SELECT COUNT(*) FROM welfare_action_plans q
                    WHERE q.subject_kind
                          = welfare_action_plans.subject_kind
                      AND COALESCE(q.specimen_code, '')
                          = COALESCE(
                              welfare_action_plans.specimen_code, '')
                      AND COALESCE(q.species_code, '')
                          = COALESCE(
                              welfare_action_plans.species_code, '')
                      AND COALESCE(q.tank_code, '')
                          = COALESCE(
                              welfare_action_plans.tank_code, '')
                      AND q.status IN ('open', 'in-progress',
                                       'escalated')) > 1)
        """,
    ),
    (
        "mortality review conclusion and necropsy",
        """
        SELECT 'mortality review ' || r.code || ' is ' || r.status
            || ' (' || r.classification || ', '
            || r.conservation_status || ', cluster '
            || r.cluster_deaths_14d || ') without the necropsy,'
            || ' four-eyes conclusion or preventive action it needs,'
            || ' or its snapshot disagrees with the death record'
        FROM mortality_reviews r
        JOIN mortality_records m ON m.id = r.mortality_id
        JOIN specimens sp ON sp.code = r.specimen_code
        WHERE sp.species_code != r.species_code
           OR m.specimen_code != r.specimen_code
           OR m.quantity != r.quantity
           OR r.opened_on < m.died_on
           OR (r.status = 'concluded'
               AND (r.concluded_on < r.opened_on
                    OR ((r.classification IN ('suspicious',
                                               'infectious-suspected')
                         OR r.conservation_status IN
                            ('vulnerable', 'endangered',
                             'critically-endangered',
                             'extinct-in-wild')
                         OR r.cluster_deaths_14d >= 3)
                        AND (r.necropsy_findings = ''
                             OR r.concluded_by = r.reviewer_code))
                    OR (r.cause_category = 'unknown'
                        AND r.classification IN
                            ('suspicious', 'infectious-suspected')
                        AND r.preventive_action = '')))
           OR (r.preventive_task_id IS NOT NULL
               AND r.preventive_action = '')
        """,
    ),
    (
        "water alert escalation state",
        """
        SELECT 'water alert ' || id || ' is ' || status
            || ' at escalation level ' || escalation_level
            || ' without the escalation record it needs, or a'
            || ' resolved alert still carries an open escalation'
        FROM water_alerts
        WHERE (escalation_level > 0
               AND (escalated_at IS NULL OR escalation_reason = ''))
           OR (escalation_level = 0 AND escalated_at IS NOT NULL)
        """,
    ),
    (
        "quarantine screening state",
        """
        SELECT 'quarantine case ' || q.id || ' for ' || q.specimen_code
            || ' is ' || q.status || ' but its latest ' || s.test_kind
            || ' screening is ' || s.result || ', or it carries an'
            || ' extension without the reason/keeper it needs'
        FROM quarantine_cases q
        LEFT JOIN quarantine_screenings s ON s.case_id = q.id
            AND s.test_kind IN ('visual-exam', 'fecal-exam',
                                'skin-scrape', 'bacterial-culture',
                                'viral-pcr', 'gill-biopsy')
            AND NOT EXISTS (SELECT 1 FROM quarantine_screenings s2
                            WHERE s2.case_id = q.id
                              AND s2.test_kind = s.test_kind
                              AND (s2.performed_on > s.performed_on
                                   OR (s2.performed_on = s.performed_on
                                       AND s2.id > s.id)))
        WHERE (q.status IN ('cleared', 'released')
               AND s.result IN ('positive', 'inconclusive'))
           OR (q.extension_days > 0
               AND (q.extension_reason = '' OR q.extended_by IS NULL))
           OR (q.extension_days = 0 AND q.extended_by IS NOT NULL)
        """,
    ),
    (
        "feeding override and fasting state",
        """
        SELECT 'feeding event ' || e.id || ' carries an override'
            || ' reason without the keeper, or a keeper without the'
            || ' reason'
        FROM feeding_events e
        WHERE (e.override_reason != '' AND e.override_by IS NULL)
           OR (e.override_reason = '' AND e.override_by IS NOT NULL)
        UNION ALL
        SELECT 'feeding plan ' || p.id || ' declares fasting weekdays'
            || ' ' || p.fasting_weekdays || ' on a non-daily interval'
            || ' or an escalation without its date'
        FROM feeding_plans p
        WHERE (p.fasting_weekdays != '' AND p.interval_days != 1)
           OR (p.missed_escalation_task_id IS NOT NULL
               AND p.last_escalated_on IS NULL)
           OR (p.missed_escalation_task_id IS NULL
               AND p.last_escalated_on IS NOT NULL)
        """,
    ),
    (
        "equipment outage state",
        """
        SELECT 'equipment ' || e.code || ' is ' || e.status
            || ' but its outage record disagrees (open outage: '
            || COALESCE(CAST(o.id AS TEXT), 'none') || ')'
        FROM equipment e
        LEFT JOIN equipment_outages o ON o.equipment_code = e.code
            AND o.restored_on IS NULL
        WHERE (e.status = 'down' AND o.id IS NULL)
           OR (e.status IN ('running', 'degraded', 'decommissioned')
               AND o.id IS NOT NULL)
        """,
    ),
    (
        "feed lot stock state",
        """
        SELECT 'feed ' || f.code || ' stock ' || f.stock_grams
            || 'g does not match its lots ('
            || COALESCE(SUM(l.remaining_grams), 0) || 'g remaining)'
        FROM feed_items f
        LEFT JOIN feed_lots l ON l.feed_code = f.code
        GROUP BY f.code, f.stock_grams
        HAVING ABS(f.stock_grams
                   - COALESCE(SUM(l.remaining_grams), 0)) > 0.001
        UNION ALL
        SELECT 'feed lot ' || lot_code || ' of ' || feed_code
            || ' is ' || status || ' with ' || remaining_grams
            || 'g remaining, or its recall record disagrees'
        FROM feed_lots
        WHERE (status = 'depleted' AND remaining_grams != 0)
           OR (status = 'active' AND remaining_grams = 0)
           OR remaining_grams > quantity_grams
           OR (status = 'recalled'
               AND (recalled_on IS NULL OR recall_reason = ''))
           OR (status != 'recalled'
               AND (recalled_on IS NOT NULL OR recall_reason != ''))
        UNION ALL
        SELECT 'feeding event ' || e.id || ' allocations sum to '
            || SUM(a.grams) || 'g but the event fed ' || e.grams
            || 'g, or a lot was fed after its recall'
        FROM feeding_events e
        JOIN feeding_event_lots a ON a.event_id = e.id
        JOIN feed_lots l ON l.id = a.lot_id
        GROUP BY e.id, e.grams
        HAVING ABS(SUM(a.grams) - e.grams) > 0.001
            OR SUM(CASE WHEN l.recalled_on IS NOT NULL
                         AND e.fed_on > l.recalled_on
                        THEN 1 ELSE 0 END) > 0
            OR SUM(CASE WHEN l.feed_code != e.feed_code
                        THEN 1 ELSE 0 END) > 0
        """,
    ),
    (
        "keeper credential state",
        """
        SELECT 'keeper credential for ' || c.keeper_code
            || ' is inconsistent (orphan, malformed hash/salt, '
            || 'non-positive iterations, negative failures or a '
            || 'malformed lockout timestamp)'
        FROM keeper_credentials c
        LEFT JOIN keepers k ON k.code = c.keeper_code
        WHERE k.code IS NULL
           OR length(c.pin_hash) != 64
           OR length(c.salt) != 32
           OR c.iterations < 1
           OR c.failed_attempts < 0
           OR (c.locked_until IS NOT NULL
               AND (length(c.locked_until) != 20
                    OR c.failed_attempts < 5))
        """,
    ),
    (
        "assistance assignment state",
        """
        SELECT 'assistance request ' || code || ' is ' || status
            || ' without the keeper or outcome it needs'
        FROM assistance_requests
        WHERE (status IN ('assigned', 'in-progress')
               AND keeper_code IS NULL)
           OR (status = 'completed'
               AND (keeper_code IS NULL OR outcome = ''
                    OR completed_on IS NULL))
           OR (status = 'open' AND keeper_code IS NOT NULL)
        """,
    ),
    (
        "tank cycle state",
        """
        SELECT 'tank cycle ' || code || ' is ' || status
            || ' with inconsistent dates or seed tank'
        FROM tank_cycles
        WHERE (status = 'cycled' AND (cycled_on IS NULL
               OR cycled_on < started_on))
           OR (status IN ('failed', 'abandoned')
               AND (closed_on IS NULL OR close_reason = ''))
           OR (method = 'seeded-media'
               AND seeded_from_tank_code IS NULL)
           OR seeded_from_tank_code = tank_code
        """,
    ),
    (
        "tank cycle dose timing",
        """
        SELECT 'tank cycle dose ' || d.id || ' predates cycle '
            || c.code || ' start'
        FROM tank_cycle_doses d
        JOIN tank_cycles c ON c.id = d.cycle_id
        WHERE d.dosed_on < c.started_on
        """,
    ),
    (
        "uncycled tank stocked without override",
        """
        SELECT 'specimen ' || sp.code || ' lives in tank '
            || sp.tank_code || ' whose latest cycle ' || c.code
            || ' is ' || c.status || ' with no stocking override'
        FROM specimens sp
        JOIN tank_cycles c ON c.tank_code = sp.tank_code
        WHERE sp.status IN ('resident', 'quarantine')
          AND c.status != 'cycled'
          AND c.id = (SELECT MAX(id) FROM tank_cycles
                      WHERE tank_code = sp.tank_code)
          AND NOT EXISTS (
              SELECT 1 FROM tank_cycle_events e
              WHERE e.cycle_id = c.id
                AND e.kind = 'stocking-override'
                AND e.detail LIKE sp.code || ' %')
        """,
    ),
    (
        "exposure contact watch window",
        """
        SELECT 'exposure contact ' || c.specimen_code || ' in trace '
            || t.code || ' has an inconsistent watch window'
        FROM exposure_contacts c
        JOIN exposure_traces t ON t.id = c.trace_id
        WHERE c.first_exposed_on > c.last_exposed_on
           OR c.watch_until < c.last_exposed_on
           OR c.last_exposed_on > t.traced_on
           OR (c.status = 'cleared' AND c.outcome_on < c.watch_until)
        """,
    ),
    (
        "exposure trace closure",
        """
        SELECT 'exposure trace ' || t.code || ' is closed with '
            || COUNT(c.id) || ' open contacts'
        FROM exposure_traces t
        JOIN exposure_contacts c ON c.trace_id = t.id
            AND c.status IN ('watching', 'quarantined')
        WHERE t.status = 'closed'
        GROUP BY t.code
        """,
    ),
    (
        "stocking scenario verdict consistency",
        """
        SELECT 'stocking scenario ' || sc.code || ' is ' || sc.status
            || ' with verdict ' || COALESCE(sc.verdict, 'none')
            || ' but ' || COUNT(f.id) || ' blocker findings'
        FROM stocking_scenarios sc
        LEFT JOIN stocking_findings f
          ON f.scenario_id = sc.id AND f.severity = 'blocker'
        WHERE sc.status IN ('evaluated', 'approved', 'rejected')
        GROUP BY sc.id
        HAVING (sc.verdict = 'blocked') != (COUNT(f.id) > 0)
            OR sc.blocker_count != COUNT(f.id)
        """,
    ),
    (
        "stocking scenario decision state",
        """
        SELECT 'stocking scenario ' || code || ' is ' || status
            || ' without a coherent decision record'
        FROM stocking_scenarios
        WHERE (status IN ('approved', 'rejected')
               AND (decided_by IS NULL OR decided_on IS NULL
                    OR verdict IS NULL))
           OR (status = 'approved' AND verdict = 'blocked')
           OR (status = 'draft' AND verdict IS NOT NULL)
        """,
    ),
    (
        "preventive task species match",
        """
        SELECT 'preventive task ' || t.id || ' applies protocol '
            || p.code || ' for ' || p.species_code || ' to specimen '
            || t.specimen_code || ' of species ' || sp.species_code
        FROM preventive_tasks t
        JOIN preventive_protocols p ON p.id = t.protocol_id
        JOIN specimens sp ON sp.code = t.specimen_code
        WHERE p.species_code IS NOT NULL
          AND p.species_code != sp.species_code
        """,
    ),
    (
        "preventive task health check link",
        """
        SELECT 'preventive task ' || t.id || ' links health check '
            || t.health_check_id || ' recorded for another specimen'
        FROM preventive_tasks t
        JOIN health_checks hc ON hc.id = t.health_check_id
        WHERE hc.specimen_code != t.specimen_code
           OR t.status != 'completed'
        """,
    ),
    (
        "preventive open task uniqueness",
        """
        SELECT 'specimen ' || specimen_code || ' has ' || COUNT(*)
            || ' open tasks for protocol ' || protocol_id
        FROM preventive_tasks
        WHERE status IN ('scheduled', 'deferred')
        GROUP BY protocol_id, specimen_code
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "acclimation open session uniqueness",
        """
        SELECT 'specimen ' || specimen_code || ' has ' || COUNT(*)
            || ' open acclimation sessions'
        FROM acclimation_sessions
        WHERE status IN ('planned', 'running')
        GROUP BY specimen_code
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "acclimation destination salinity class",
        """
        SELECT 'acclimation session ' || s.id || ' moves '
            || s.specimen_code || ' (' || sp.salinity_class
            || ') into ' || s.tank_code || ' (' || tk.salinity_class
            || ')'
        FROM acclimation_sessions s
        JOIN specimens sm ON sm.code = s.specimen_code
        JOIN species sp ON sp.code = sm.species_code
        JOIN tanks tk ON tk.code = s.tank_code
        WHERE sp.salinity_class != tk.salinity_class
        """,
    ),
    (
        "acclimation completed duration",
        """
        SELECT 'acclimation session ' || id || ' completed in '
            || actual_minutes || ' of '
            || (required_minutes + extension_minutes)
            || ' planned minutes'
        FROM acclimation_sessions
        WHERE status = 'completed'
          AND actual_minutes < required_minutes + extension_minutes
        """,
    ),
    (
        "growth active profile uniqueness",
        """
        SELECT 'species ' || species_code || ' has ' || COUNT(*)
            || ' active growth profiles'
        FROM growth_profiles
        WHERE status = 'active'
        GROUP BY species_code
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "growth measurement health check link",
        """
        SELECT 'growth measurement ' || gm.id || ' links health'
            || ' check ' || gm.health_check_id
            || ' recorded for another specimen or date'
        FROM growth_measurements gm
        JOIN health_checks hc ON hc.id = gm.health_check_id
        WHERE hc.specimen_code != gm.specimen_code
           OR hc.checked_on != gm.measured_on
        """,
    ),
    (
        "growth age basis order",
        """
        SELECT 'specimen ' || ab.specimen_code || ' hatched '
            || ab.hatch_on || ' after acquisition '
            || sp.acquired_on
        FROM specimen_age_basis ab
        JOIN specimens sp ON sp.code = ab.specimen_code
        WHERE ab.hatch_on > sp.acquired_on
        """,
    ),
    (
        "identification live code uniqueness",
        """
        SELECT 'mark code ' || code || ' is live on ' || COUNT(*)
            || ' marks'
        FROM identification_marks
        WHERE status = 'active'
        GROUP BY code
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "identification replacement chain",
        """
        SELECT 'mark ' || m.id || ' replaces mark ' || m.replaces_id
            || ' of another specimen or kind, or one not replaced'
        FROM identification_marks m
        JOIN identification_marks old ON old.id = m.replaces_id
        WHERE old.specimen_code != m.specimen_code
           OR old.kind != m.kind
           OR old.status != 'replaced'
        """,
    ),
    (
        "identification individual marks",
        """
        SELECT 'mark ' || m.id || ' (' || m.kind || ') identifies'
            || ' group specimen ' || m.specimen_code || ' of '
            || sp.quantity
        FROM identification_marks m
        JOIN specimens sp ON sp.code = m.specimen_code
        WHERE m.kind != 'photo-id' AND sp.quantity != 1
        """,
    ),
    (
        "anesthesia open event uniqueness",
        """
        SELECT 'specimen ' || specimen_code || ' has ' || COUNT(*)
            || ' open anesthesia events'
        FROM anesthesia_events
        WHERE status IN ('planned', 'approved', 'in-progress',
                         'recovering')
        GROUP BY specimen_code
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "anesthesia dose arithmetic",
        """
        SELECT 'anesthesia event ' || id || ' dose ' || total_dose_mg
            || ' mg does not match its rate and basis'
        FROM anesthesia_events
        WHERE (route = 'immersion'
               AND ABS(total_dose_mg - dose_rate * bath_litres) > 0.01)
           OR (route = 'injection'
               AND ABS(total_dose_mg - dose_rate * weight_kg) > 0.01)
        """,
    ),
    (
        "anesthesia vitals timeline",
        """
        SELECT 'anesthesia vitals ' || a.id || ' and ' || b.id
            || ' share elapsed minute ' || a.elapsed_minutes
            || ' on event ' || a.event_id
        FROM anesthesia_vitals a
        JOIN anesthesia_vitals b
          ON b.event_id = a.event_id AND b.id > a.id
         AND b.elapsed_minutes = a.elapsed_minutes
        """,
    ),
    (
        "algae open outbreak uniqueness",
        """
        SELECT 'tank ' || tank_code || ' has ' || COUNT(*)
            || ' open ' || kind || ' outbreaks'
        FROM algae_outbreaks
        WHERE status != 'resolved'
        GROUP BY tank_code, kind
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "algae recurrence chain",
        """
        SELECT 'outbreak ' || o.id || ' recurs from outbreak '
            || o.previous_id || ' of another tank or kind, or one'
            || ' not resolved before it'
        FROM algae_outbreaks o
        JOIN algae_outbreaks prev ON prev.id = o.previous_id
        WHERE prev.tank_code != o.tank_code
           OR prev.kind != o.kind
           OR prev.status != 'resolved'
           OR prev.resolved_on > o.detected_on
        """,
    ),
    (
        "algae chemical approval",
        """
        SELECT 'algae action ' || id || ' is chemical without a'
            || ' named chemical and approver'
        FROM algae_actions
        WHERE kind = 'chemical'
          AND (chemical = '' OR approved_by = '')
        """,
    ),
    (
        "circulation active target uniqueness",
        """
        SELECT 'tank ' || tank_code || ' has ' || COUNT(*)
            || ' active circulation targets'
        FROM circulation_targets
        WHERE status = 'active'
        GROUP BY tank_code
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "circulation turnover arithmetic",
        """
        SELECT 'flow survey ' || s.id || ' turnover '
            || s.turnover_per_hour || ' does not match its flows'
            || ' and tank volume'
        FROM flow_surveys s
        JOIN tanks t ON t.code = s.tank_code
        WHERE ABS(s.turnover_per_hour
                  - (s.return_flow_lph + s.intank_flow_lph)
                    / t.volume_litres) > 0.01
        """,
    ),
    (
        "circulation action closure evidence",
        """
        SELECT 'circulation action ' || a.id || ' closed by survey '
            || a.closed_by_survey_id || ' which is not a passing'
            || ' survey of the same tank'
        FROM circulation_actions a
        JOIN flow_surveys s ON s.id = a.closed_by_survey_id
        WHERE a.status = 'closed'
          AND (s.tank_code != a.tank_code OR s.verdict != 'pass')
        """,
    ),
    (
        "thermal active profile uniqueness",
        """
        SELECT 'tank ' || tank_code || ' has ' || COUNT(*)
            || ' active thermal profiles'
        FROM thermal_profiles
        WHERE status = 'active'
        GROUP BY tank_code
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "thermal hotspot arithmetic",
        """
        SELECT 'thermal observation ' || o.id || ' hotspot '
            || o.hotspot_c || ' does not match its maximum and'
            || ' profile threshold'
        FROM thermal_observations o
        JOIN thermal_profiles p ON p.id = o.profile_id
        WHERE ABS(o.hotspot_c
                  - MAX(0, o.max_temp_c - p.threshold_c)) > 0.01
           OR p.tank_code != o.tank_code
        """,
    ),
    (
        "thermal event closure evidence",
        """
        SELECT 'thermal event ' || e.id || ' closed without a'
            || ' bleaching survey since its peak, or with planned'
            || ' actions outstanding'
        FROM thermal_events e
        WHERE e.status = 'closed'
          AND (NOT EXISTS (
                   SELECT 1 FROM bleaching_surveys s
                   WHERE s.event_id = e.id
                     AND s.surveyed_on >= e.peak_on)
               OR EXISTS (
                   SELECT 1 FROM thermal_actions a
                   WHERE a.event_id = e.id
                     AND a.status = 'planned'))
        """,
    ),
    (
        "bleaching survey arithmetic",
        """
        SELECT 'bleaching survey ' || id || ' percent '
            || bleached_percent || ' does not match its counts'
        FROM bleaching_surveys
        WHERE ABS(bleached_percent
                  - 100.0 * colonies_bleached
                    / colonies_surveyed) > 0.11
        """,
    ),
    (
        "panel open action uniqueness",
        """
        SELECT 'panel ' || panel_code || ' has ' || COUNT(*)
            || ' open corrective actions'
        FROM panel_actions
        WHERE status = 'open'
        GROUP BY panel_code
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "panel inspection score arithmetic",
        """
        SELECT 'panel inspection ' || id || ' score '
            || condition_score || ' does not match its grades'
        FROM panel_inspections
        WHERE ABS(condition_score - MAX(0, MIN(100,
              100 - crazing * 8 - seam * 10 - scratching * 3
              - CASE WHEN deflection_mm > deflection_limit_mm
                     THEN MIN(25, 25 * (deflection_mm
                          / deflection_limit_mm - 1))
                     ELSE 0 END
              - leak_signs * 40))) > 1
           OR (leak_signs = 1 AND grade != 'urgent')
        """,
    ),
    (
        "panel action closure evidence",
        """
        SELECT 'panel action ' || a.id || ' closed without'
            || ' evidence'
        FROM panel_actions a
        WHERE a.status = 'closed'
          AND ((a.kind != 'replace-panel' AND NOT EXISTS (
                   SELECT 1 FROM panel_inspections i
                   WHERE i.id = a.closed_by_inspection_id
                     AND i.panel_code = a.panel_code
                     AND i.grade IN ('sound', 'watch')))
               OR (a.kind = 'replace-panel' AND NOT EXISTS (
                   SELECT 1 FROM structural_panels p
                   WHERE p.code = a.successor_panel_code
                     AND p.successor_of = a.panel_code)))
        """,
    ),
    (
        "ozone trip incident pairing",
        """
        SELECT 'ozone system ' || s.code || ' is ' || s.status
            || ' with inconsistent open incidents'
        FROM ozone_systems s
        WHERE (s.status = 'tripped' AND NOT EXISTS (
                   SELECT 1 FROM ozone_incidents i
                   WHERE i.system_code = s.code
                     AND i.status = 'open'))
           OR (s.status NOT IN ('tripped', 'decommissioned')
               AND EXISTS (
                   SELECT 1 FROM ozone_incidents i
                   WHERE i.system_code = s.code
                     AND i.status = 'open'))
        """,
    ),
    (
        "ozone reading verdict arithmetic",
        """
        SELECT 'ozone reading ' || r.id || ' verdict ' || r.verdict
            || ' does not match its residual and ORP'
        FROM ozone_readings r
        JOIN ozone_systems s ON s.code = r.system_code
        WHERE (r.verdict = 'trip') != (r.residual_mg_l > 0.10
              OR r.orp_mv > s.orp_max_mv + 50)
           OR r.dose_g_h > s.capacity_g_h
        """,
    ),
    (
        "ozone restart evidence",
        """
        SELECT 'ozone incident ' || i.id || ' closed without a'
            || ' passed interlock test and safe reading since the'
            || ' trip'
        FROM ozone_incidents i
        WHERE i.status = 'closed'
          AND (NOT EXISTS (
                   SELECT 1 FROM ozone_interlock_tests t
                   WHERE t.system_code = i.system_code
                     AND t.passed = 1
                     AND t.tested_on >= i.tripped_on)
               OR NOT EXISTS (
                   SELECT 1 FROM ozone_readings r
                   WHERE r.system_code = i.system_code
                     AND r.read_on >= i.tripped_on
                     AND r.residual_mg_l <= 0.05
                     AND r.dose_g_h = 0))
        """,
    ),
)
