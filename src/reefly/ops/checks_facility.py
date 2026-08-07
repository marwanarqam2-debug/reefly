"""Facility-systems invariant checks.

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
        "cold-chain reading range",
        """
        SELECT 'temperature reading ' || r.id || ' for ' || r.unit_code
            || ' claims in_range=' || r.in_range || ' at ' || r.temp_c
            || 'C against band ' || u.temp_min_c || '..'
            || u.temp_max_c || 'C'
        FROM temperature_readings r
        JOIN storage_units u ON u.code = r.unit_code
        WHERE r.in_range != (r.temp_c BETWEEN u.temp_min_c
                             AND u.temp_max_c)
        """,
    ),
    (
        "cold-chain quarantine severity",
        """
        SELECT 'stored item ' || i.id || ' is quarantined by'
            || ' excursion ' || i.quarantine_excursion_id
            || ' which is only ' || e.severity
        FROM stored_items i
        JOIN temperature_excursions e
          ON e.id = i.quarantine_excursion_id
        WHERE i.status = 'quarantined' AND e.severity != 'critical'
        """,
    ),
    (
        "cold-chain open excursion per unit",
        """
        SELECT 'storage unit ' || unit_code || ' has ' || COUNT(*)
            || ' unresolved excursions'
        FROM temperature_excursions
        WHERE status != 'resolved'
        GROUP BY unit_code
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "cold-chain decommissioned unit",
        """
        SELECT 'storage unit ' || u.code || ' is decommissioned but'
            || ' holds ' || COUNT(i.id) || ' item(s)'
        FROM storage_units u
        JOIN stored_items i ON i.unit_code = u.code
        WHERE u.status = 'decommissioned'
          AND i.status IN ('stored', 'quarantined')
        GROUP BY u.code
        """,
    ),
    (
        "acoustic reading compliance",
        """
        SELECT 'acoustic reading ' || r.id || ' for ' || r.sensor_code
            || ' claims compliant=' || r.compliant || ' at rms '
            || r.rms_db || ' peak ' || r.peak_db || ' against budget '
            || r.budget_rms_db || '/' || r.budget_peak_db
        FROM acoustic_readings r
        WHERE r.compliant != (r.rms_db <= r.budget_rms_db
                              AND r.peak_db <= r.budget_peak_db)
        """,
    ),
    (
        "acoustic open exceedance per sensor",
        """
        SELECT 'acoustic sensor ' || sensor_code || ' has ' || COUNT(*)
            || ' unresolved exceedances'
        FROM acoustic_exceedances
        WHERE status != 'resolved'
        GROUP BY sensor_code
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "acoustic sensitivity cap",
        """
        SELECT 'species ' || species_code || ' is ' || sensitivity
            || ' sensitivity but profiled at ' || max_rms_db
            || ' dB RMS'
        FROM species_acoustic_profiles
        WHERE (sensitivity = 'very-high' AND max_rms_db > 115)
           OR (sensitivity = 'high' AND max_rms_db > 125)
           OR (sensitivity = 'moderate' AND max_rms_db > 135)
           OR (sensitivity = 'low' AND max_rms_db > 145)
        """,
    ),
    (
        "acoustic decommissioned sensor",
        """
        SELECT 'acoustic sensor ' || s.code
            || ' is decommissioned but has ' || COUNT(e.id)
            || ' unresolved exceedance(s)'
        FROM acoustic_sensors s
        JOIN acoustic_exceedances e ON e.sensor_code = s.code
        WHERE s.status = 'decommissioned' AND e.status != 'resolved'
        GROUP BY s.code
        """,
    ),
    (
        "acoustic exceedance tank",
        """
        SELECT 'acoustic exceedance ' || e.id || ' names tank '
            || e.tank_code || ' but sensor ' || e.sensor_code
            || ' sits in ' || s.tank_code
        FROM acoustic_exceedances e
        JOIN acoustic_sensors s ON s.code = e.sensor_code
        WHERE e.tank_code != s.tank_code
        """,
    ),
    (
        "sign language edition",
        """
        SELECT 'sign ' || s.code || ' is ' || s.status
            || ' with no language edition'
        FROM signs s
        WHERE s.status IN ('approved', 'installed', 'damaged')
          AND NOT EXISTS (SELECT 1 FROM sign_languages l
                          WHERE l.sign_code = s.code)
        """,
    ),
    (
        "sign condition issue",
        """
        SELECT 'sign ' || s.code || ' is ' || s.status
            || ' with no open matching issue'
        FROM signs s
        WHERE s.status IN ('damaged', 'missing')
          AND NOT EXISTS (SELECT 1 FROM sign_issues i
                          WHERE i.sign_code = s.code
                            AND i.kind = s.status
                            AND i.status != 'resolved')
        """,
    ),
    (
        "sign open QR issue",
        """
        SELECT 'sign ' || sign_code || ' has ' || COUNT(*)
            || ' open QR issues'
        FROM sign_issues
        WHERE kind = 'qr-broken' AND status != 'resolved'
        GROUP BY sign_code
        HAVING COUNT(*) > 1
        """,
    ),
    (
        "sign tank exhibit",
        """
        SELECT 'sign ' || s.code || ' names exhibit ' || s.exhibit_code
            || ' but tank ' || s.tank_code || ' is in '
            || t.exhibit_code
        FROM signs s
        JOIN tanks t ON t.code = s.tank_code
        WHERE s.exhibit_code IS NOT NULL
          AND s.exhibit_code != t.exhibit_code
        """,
    ),
    (
        "chemical segregation",
        """
        SELECT 'area ' || a.area_code || ' holds incompatible '
            || a.hazard_class || ' and ' || b.hazard_class
        FROM (SELECT DISTINCT cc.area_code, c.hazard_class
              FROM chemical_containers cc
              JOIN chemicals c ON c.code = cc.chemical_code
              WHERE cc.status IN ('in-stock', 'in-use', 'quarantined')) a
        JOIN (SELECT DISTINCT cc.area_code, c.hazard_class
              FROM chemical_containers cc
              JOIN chemicals c ON c.code = cc.chemical_code
              WHERE cc.status IN ('in-stock', 'in-use', 'quarantined')) b
          ON b.area_code = a.area_code AND a.hazard_class < b.hazard_class
        WHERE (a.hazard_class = 'corrosive-acid'
               AND b.hazard_class IN ('corrosive-alkali', 'flammable',
                                      'oxidiser'))
           OR (a.hazard_class = 'flammable'
               AND b.hazard_class = 'oxidiser')
        """,
    ),
    (
        "chemical expired dispense",
        """
        SELECT 'movement ' || m.id || ' dispensed container '
            || m.container_id || ' on ' || m.moved_on
            || ' after it expired on ' || cc.expires_on
        FROM chemical_movements m
        JOIN chemical_containers cc ON cc.id = m.container_id
        WHERE m.kind = 'dispense' AND cc.expires_on IS NOT NULL
          AND m.moved_on > cc.expires_on
        """,
    ),
    (
        "chemical container quantity",
        """
        SELECT 'container ' || id || ' is ' || status || ' holding '
            || quantity || ' of ' || initial_quantity
        FROM chemical_containers
        WHERE quantity > initial_quantity
           OR (status IN ('empty', 'disposed') AND quantity != 0)
        """,
    ),
    (
        "chemical drain disposal",
        """
        SELECT 'movement ' || m.id || ' sent ' || c.hazard_class
            || ' chemical ' || c.code || ' to drain'
        FROM chemical_movements m
        JOIN chemical_containers cc ON cc.id = m.container_id
        JOIN chemicals c ON c.code = cc.chemical_code
        WHERE m.kind = 'dispose' AND m.method = 'diluted-drain'
          AND c.hazard_class != 'general'
        """,
    ),
    (
        "pest inspection catch",
        """
        SELECT 'inspection ' || id || ' is ' || result || ' with catch '
            || catch_count || ' pest ' || COALESCE(pest_code, 'none')
        FROM pest_inspections
        WHERE (result = 'catch'
               AND (catch_count < 1 OR pest_code IS NULL))
           OR (result != 'catch' AND catch_count != 0)
           OR (result IN ('damaged', 'missing')
               AND pest_code IS NOT NULL)
        """,
    ),
    (
        "pest sighting closure",
        """
        SELECT 'sighting ' || id || ' closed by '
            || COALESCE(closed_by, 'nobody') || ' on '
            || COALESCE(closed_on, 'never') || ' reported '
            || reported_on || ' by ' || reported_by
        FROM pest_sightings
        WHERE (status = 'closed'
               AND (closed_by IS NULL OR closed_on IS NULL
                    OR resolution = '' OR closed_on < reported_on
                    OR (severity IN ('high', 'critical')
                        AND closed_by = reported_by)))
           OR (status != 'closed' AND closed_on IS NOT NULL)
        """,
    ),
    (
        "pest treatment chemical",
        """
        SELECT 'treatment ' || t.id || ' (' || t.method || ') names '
            || COALESCE(t.chemical_code, 'no chemical')
        FROM pest_treatments t
        LEFT JOIN chemicals c ON c.code = t.chemical_code
        WHERE (t.method IN ('spraying', 'fumigation')
               AND t.chemical_code IS NULL)
           OR (t.method IN ('proofing', 'trapping', 'sanitation')
               AND t.chemical_code IS NOT NULL)
           OR (t.chemical_code IS NOT NULL
               AND c.hazard_class NOT IN ('toxic', 'environmental',
                                          'general'))
        """,
    ),
    (
        "pest monitor inspection window",
        """
        SELECT 'inspection ' || i.id || ' on ' || i.inspected_on
            || ' is outside monitor ' || m.code || ' life '
            || m.installed_on || ' to '
            || COALESCE(m.removed_on, 'present')
        FROM pest_inspections i
        JOIN pest_monitors m ON m.code = i.monitor_code
        WHERE i.inspected_on < m.installed_on
           OR (m.removed_on IS NOT NULL
               AND i.inspected_on > m.removed_on)
        """,
    ),
    (
        "waste contamination outcome",
        """
        SELECT 'collection ' || c.id || ' accepted at '
            || c.contamination_percent || '% over the '
            || s.contamination_limit_percent || '% limit of '
            || s.code
        FROM waste_collections c
        JOIN waste_bins b ON b.code = c.bin_code
        JOIN waste_streams s ON s.code = b.stream_code
        WHERE c.outcome = 'accepted'
          AND c.contamination_percent
              > s.contamination_limit_percent
        """,
    ),
    (
        "waste manifest and licence",
        """
        SELECT 'collection ' || c.id || ' (' || s.category
            || ') manifest ' || COALESCE(NULLIF(c.manifest_ref, ''),
                                         'missing')
            || ' contractor ' || c.contractor_code
        FROM waste_collections c
        JOIN waste_bins b ON b.code = c.bin_code
        JOIN waste_streams s ON s.code = b.stream_code
        JOIN waste_contractors w ON w.code = c.contractor_code
        WHERE s.category IN ('hazardous', 'clinical')
          AND (c.manifest_ref = '' OR w.licensed_hazardous = 0
               OR (w.licence_expires_on IS NOT NULL
                   AND w.licence_expires_on < c.collected_on))
        """,
    ),
    (
        "waste overfill reason",
        """
        SELECT 'collection ' || c.id || ' weighed ' || c.weight_kg
            || ' kg over bin ' || b.code || ' capacity '
            || b.capacity_kg || ' kg with no overfill reason'
        FROM waste_collections c
        JOIN waste_bins b ON b.code = c.bin_code
        WHERE c.weight_kg > b.capacity_kg AND c.overfill_reason = ''
        """,
    ),
    (
        "waste bin collection window",
        """
        SELECT 'collection ' || c.id || ' on ' || c.collected_on
            || ' is outside bin ' || b.code || ' life '
            || b.installed_on || ' to '
            || COALESCE(b.removed_on, 'present')
        FROM waste_collections c
        JOIN waste_bins b ON b.code = c.bin_code
        WHERE c.collected_on < b.installed_on
           OR (b.removed_on IS NOT NULL
               AND c.collected_on > b.removed_on)
        """,
    ),
    (
        "lab custody order",
        """
        SELECT 'sample ' || code || ' is ' || status || ' collected '
            || collected_on || ' received '
            || COALESCE(received_on, 'never') || ' analysis '
            || COALESCE(analysis_started_on, 'never') || ' reported '
            || COALESCE(reported_on, 'never')
        FROM lab_samples
        WHERE (received_on IS NOT NULL AND received_on < collected_on)
           OR (analysis_started_on IS NOT NULL
               AND (received_on IS NULL
                    OR analysis_started_on < received_on))
           OR (reported_on IS NOT NULL
               AND (analysis_started_on IS NULL
                    OR reported_on < analysis_started_on))
           OR (rejected_on IS NOT NULL AND rejected_on < collected_on)
        """,
    ),
    (
        "lab result sample state",
        """
        SELECT 'sample ' || s.code || ' is ' || s.status
            || ' with result flag ' || COALESCE(r.flag, 'none')
        FROM lab_samples s
        LEFT JOIN lab_results r ON r.sample_code = s.code
        WHERE (s.status = 'reported' AND r.id IS NULL)
           OR (s.status != 'reported' AND r.id IS NOT NULL)
        """,
    ),
    (
        "lab critical acknowledgement",
        """
        SELECT 'result ' || id || ' is ' || flag || ' acknowledged by '
            || COALESCE(acknowledged_by, 'nobody') || ' reported by '
            || reported_by
        FROM lab_results
        WHERE acknowledged_by IS NOT NULL
          AND (acknowledged_by = reported_by
               OR flag NOT IN ('critical-low', 'critical-high')
               OR acknowledged_on < reported_on)
        """,
    ),
    (
        "lab recollection link",
        """
        SELECT 'sample ' || s.code || ' recollects ' || s.recollect_of
            || ' which is ' || o.status || ' for analyte '
            || o.analyte_code || ' on order ' || o.order_code
        FROM lab_samples s
        JOIN lab_samples o ON o.code = s.recollect_of
        WHERE o.status != 'rejected'
           OR o.analyte_code != s.analyte_code
           OR o.order_code != s.order_code
           OR s.collected_on < o.rejected_on
        """,
    ),
    (
        "lab order completion",
        """
        SELECT 'order ' || o.code || ' is ' || o.status || ' with '
            || SUM(CASE WHEN s.status IN ('collected', 'received',
                    'in_analysis') THEN 1 ELSE 0 END) || ' pending and '
            || SUM(CASE WHEN s.status = 'reported' THEN 1 ELSE 0 END)
            || ' reported sample(s)'
        FROM lab_orders o
        JOIN lab_samples s ON s.order_code = o.code
        GROUP BY o.code, o.status
        HAVING (o.status = 'completed'
                AND (SUM(CASE WHEN s.status IN ('collected',
                        'received', 'in_analysis')
                        THEN 1 ELSE 0 END) > 0
                     OR SUM(CASE WHEN s.status = 'reported'
                        THEN 1 ELSE 0 END) = 0))
            OR (o.status = 'cancelled'
                AND SUM(CASE WHEN s.status IN ('in_analysis',
                        'reported') THEN 1 ELSE 0 END) > 0)
        """,
    ),
    (
        "dive plan team shape",
        """
        SELECT 'plan ' || p.code || ' is ' || p.status || ' with '
            || SUM(CASE WHEN m.role = 'diver' THEN 1 ELSE 0 END)
            || ' diver(s), '
            || SUM(CASE WHEN m.role = 'buddy' THEN 1 ELSE 0 END)
            || ' buddy(ies), '
            || SUM(CASE WHEN m.role = 'supervisor' THEN 1 ELSE 0 END)
            || ' supervisor(s)'
        FROM dive_plans p
        LEFT JOIN dive_team_members m ON m.plan_code = p.code
        WHERE p.status IN ('approved', 'in_water', 'completed')
        GROUP BY p.code, p.status
        HAVING SUM(CASE WHEN m.role = 'diver' THEN 1 ELSE 0 END) < 1
            OR SUM(CASE WHEN m.role = 'buddy' THEN 1 ELSE 0 END) < 1
            OR SUM(CASE WHEN m.role = 'supervisor' THEN 1 ELSE 0 END) != 1
        """,
    ),
    (
        "dive team certification",
        """
        SELECT 'keeper ' || m.keeper_code || ' is ' || m.role
            || ' on plan ' || p.code || ' planned ' || p.planned_on
            || ' with cert ' || k.dive_cert_level || ' expiring '
            || COALESCE(k.dive_cert_expires_on, 'never')
        FROM dive_team_members m
        JOIN dive_plans p ON p.code = m.plan_code
        JOIN keepers k ON k.code = m.keeper_code
        WHERE p.status IN ('approved', 'in_water', 'completed')
          AND (k.dive_cert_level = 'none'
               OR k.dive_cert_expires_on IS NULL
               OR k.dive_cert_expires_on < p.planned_on
               OR (m.role = 'supervisor'
                   AND (k.dive_cert_level NOT IN ('rescue', 'divemaster')
                        OR k.first_aid_expires_on IS NULL
                        OR k.first_aid_expires_on < p.planned_on)))
        """,
    ),
    (
        "dive checklist complete",
        """
        SELECT 'plan ' || p.code || ' is ' || p.status || ' with '
            || COUNT(c.item) || ' of 8 checklist items signed'
        FROM dive_plans p
        LEFT JOIN dive_checks c ON c.plan_code = p.code
        WHERE p.status IN ('approved', 'in_water', 'completed')
        GROUP BY p.code, p.status
        HAVING COUNT(c.item) < 8
        """,
    ),
    (
        "dive cylinder pressure",
        """
        SELECT 'plan ' || plan_code || ' keeper ' || keeper_code
            || ' started ' || start_bar || ' bar ended '
            || COALESCE(end_bar, -1) || ' bar'
        FROM dive_cylinder_use
        WHERE start_bar < 180
           OR (end_bar IS NOT NULL AND end_bar > start_bar)
        """,
    ),
    (
        "dive plan approver",
        """
        SELECT 'plan ' || p.code || ' approved by ' || p.approved_by
            || ' who is also its supervisor'
        FROM dive_plans p
        JOIN dive_team_members m ON m.plan_code = p.code
            AND m.role = 'supervisor'
        WHERE p.approved_by IS NOT NULL
          AND p.approved_by = m.keeper_code
        """,
    ),
    (
        "enrichment slot session",
        """
        SELECT 'slot ' || s.id || ' is ' || s.status
            || ' with session ' || COALESCE(s.session_id, -1)
            || ' item ' || COALESCE(es.item_code, 'none')
        FROM enrichment_slots s
        LEFT JOIN enrichment_sessions es ON es.id = s.session_id
        WHERE (s.status = 'done'
               AND (s.session_id IS NULL OR es.item_code != s.item_code))
           OR (s.status != 'done' AND s.session_id IS NOT NULL)
        """,
    ),
    (
        "enrichment variety window",
        """
        SELECT 'plan ' || a.plan_code || ' item ' || a.item_code
            || ' scheduled ' || a.scheduled_on || ' and '
            || b.scheduled_on || ' inside a '
            || p.variety_window_days || '-day window'
        FROM enrichment_slots a
        JOIN enrichment_slots b
          ON b.plan_code = a.plan_code AND b.item_code = a.item_code
         AND b.id > a.id
        JOIN enrichment_plans p ON p.code = a.plan_code
        WHERE a.status IN ('scheduled', 'done')
          AND b.status IN ('scheduled', 'done')
          AND ABS(julianday(a.scheduled_on)
                  - julianday(b.scheduled_on))
              < p.variety_window_days
        """,
    ),
    (
        "enrichment slot approval",
        """
        SELECT 'slot ' || s.id || ' puts item ' || s.item_code
            || ' in tank ' || p.tank_code
            || ' with no approved resident species'
        FROM enrichment_slots s
        JOIN enrichment_plans p ON p.code = s.plan_code
        WHERE s.status = 'scheduled'
          AND NOT EXISTS (
              SELECT 1 FROM enrichment_approvals a
              JOIN specimens sp ON sp.species_code = a.species_code
              WHERE a.item_code = s.item_code
                AND a.status = 'approved'
                AND sp.tank_code = p.tank_code
                AND sp.status IN ('resident', 'quarantine'))
        """,
    ),
    (
        "enrichment slot plan window",
        """
        SELECT 'slot ' || s.id || ' scheduled ' || s.scheduled_on
            || ' before plan ' || p.code || ' starts ' || p.starts_on
        FROM enrichment_slots s
        JOIN enrichment_plans p ON p.code = s.plan_code
        WHERE s.scheduled_on < p.starts_on
        """,
    ),
    (
        "uv incident pairing",
        """
        SELECT 'uv unit ' || u.code || ' is ' || u.status
            || ' with inconsistent open incidents'
        FROM uv_units u
        WHERE (u.status IN ('degraded', 'tripped') AND NOT EXISTS (
                   SELECT 1 FROM uv_incidents i
                   WHERE i.unit_code = u.code AND i.status = 'open'))
           OR (u.status NOT IN ('degraded', 'tripped', 'decommissioned')
               AND EXISTS (
                   SELECT 1 FROM uv_incidents i
                   WHERE i.unit_code = u.code AND i.status = 'open'))
        """,
    ),
    (
        "uv reading dose arithmetic",
        """
        SELECT 'uv reading ' || r.id || ' verdict ' || r.verdict
            || ' dose ' || r.delivered_dose_mj_cm2
            || ' does not match its flow, factors and UVT'
        FROM uv_readings r
        JOIN uv_units u ON u.code = r.unit_code
        WHERE (r.verdict = 'trip')
                != (r.lamps_on = 1 AND r.flow_lph < u.min_flow_lph)
           OR (r.lamps_on = 1 AND r.flow_lph >= u.min_flow_lph AND (
                ABS(r.delivered_dose_mj_cm2
                    - 90.0 * (u.lamp_count * u.lamp_watts_each / 40.0)
                      * (1000.0 / r.flow_lph) * r.lamp_age_factor
                      * r.fouling_factor * (r.uvt_percent / 90.0)) > 0.5
                OR (r.verdict = 'meets')
                     != (r.delivered_dose_mj_cm2 >= r.target_dose_mj_cm2)
                OR (r.verdict = 'under-dosed')
                     != (r.delivered_dose_mj_cm2
                         < r.target_dose_mj_cm2 * 0.8)))
           OR (r.lamps_on = 0 AND r.delivered_dose_mj_cm2 != 0)
        """,
    ),
    (
        "uv incident closure evidence",
        """
        SELECT 'uv incident ' || i.id || ' (' || i.kind
            || ') closed without its evidence'
        FROM uv_incidents i
        JOIN uv_units u ON u.code = i.unit_code
        WHERE i.status = 'closed'
          AND ((i.kind = 'flow-trip' AND NOT EXISTS (
                   SELECT 1 FROM uv_readings r
                   WHERE r.unit_code = i.unit_code
                     AND r.read_on >= i.opened_on
                     AND r.lamps_on = 0
                     AND r.flow_lph >= u.min_flow_lph))
               OR (i.kind = 'under-dose' AND (
                   NOT EXISTS (
                       SELECT 1 FROM uv_readings r
                       WHERE r.unit_code = i.unit_code
                         AND r.read_on >= i.opened_on
                         AND r.verdict = 'meets')
                   OR NOT EXISTS (
                       SELECT 1 FROM uv_readings r
                       WHERE r.unit_code = i.unit_code
                         AND r.read_on >= i.opened_on
                         AND r.verdict = 'meets'
                         AND (EXISTS (
                                  SELECT 1 FROM uv_events e
                                  WHERE e.unit_code = i.unit_code
                                    AND e.event_on >= i.opened_on)
                              OR r.flow_lph < (
                                  SELECT b.flow_lph FROM uv_readings b
                                  WHERE b.id = i.reading_id))))))
        """,
    ),
    (
        "rodi incident pairing",
        """
        SELECT 'rodi unit ' || u.code || ' is ' || u.status
            || ' with inconsistent open incidents'
        FROM rodi_units u
        WHERE (u.status = 'degraded' AND NOT EXISTS (
                   SELECT 1 FROM rodi_incidents i
                   WHERE i.unit_code = u.code AND i.status = 'open'))
           OR (u.status NOT IN ('degraded', 'decommissioned')
               AND EXISTS (
                   SELECT 1 FROM rodi_incidents i
                   WHERE i.unit_code = u.code AND i.status = 'open'))
        """,
    ),
    (
        "rodi reading arithmetic",
        """
        SELECT 'rodi reading ' || r.id || ' verdict ' || r.verdict
            || ' does not match its TDS, flows and consumables'
        FROM rodi_readings r
        JOIN rodi_units u ON u.code = r.unit_code
        WHERE ABS(r.rejection_percent
                  - (1.0 - r.product_tds_ppm / r.feed_tds_ppm)
                    * 100.0) > 0.01
           OR ABS(r.normalized_flow_lph
                  - r.product_flow_lph
                    / pow(1.03, r.temperature_c - 25.0)) > 0.1
           OR ABS(r.resin_consumed_eq
                  - r.product_tds_ppm * r.product_volume_litres
                    / 50000.0) > 0.0001
           OR (r.feed_flow_lph IS NOT NULL
               AND ABS(r.recovery_percent
                       - r.product_flow_lph / r.feed_flow_lph
                         * 100.0) > 0.1)
           OR r.verdict != CASE
                WHEN r.rejection_percent < CASE u.membrane_class
                         WHEN 'seawater' THEN 98.5
                         WHEN 'brackish' THEN 97.0
                         ELSE 95.0 END
                    THEN 'membrane-failure'
                WHEN r.di_tds_ppm > 2.0 THEN 'resin-breakthrough'
                WHEN r.carbon_remaining_percent <= 0
                     AND COALESCE(r.feed_chlorine_mg_l, 0) > 0
                    THEN 'chlorine-breakthrough'
                WHEN COALESCE(r.prefilter_pressure_drop_bar, 0) > 0.7
                    THEN 'prefilter-clogged'
                WHEN r.di_tds_ppm > 1.0
                     OR r.rejection_percent < CASE u.membrane_class
                            WHEN 'seawater' THEN 99.0
                            WHEN 'brackish' THEN 97.5
                            ELSE 95.5 END
                     OR r.resin_remaining_percent < 20.0
                     OR r.carbon_remaining_percent < 20.0
                    THEN 'marginal'
                ELSE 'fit' END
        """,
    ),
    (
        "rodi incident closure evidence",
        """
        SELECT 'rodi incident ' || i.id || ' (' || i.kind
            || ') closed without its evidence'
        FROM rodi_incidents i
        WHERE i.status = 'closed'
          AND (NOT EXISTS (
                   SELECT 1 FROM rodi_readings r
                   WHERE r.unit_code = i.unit_code
                     AND r.read_on >= i.opened_on
                     AND r.verdict = 'fit')
               OR NOT EXISTS (
                   SELECT 1 FROM rodi_events e
                   WHERE e.unit_code = i.unit_code
                     AND e.event_on >= i.opened_on
                     AND ((i.kind = 'resin-breakthrough'
                           AND e.kind = 'resin-change')
                       OR (i.kind = 'membrane-failure'
                           AND e.kind IN ('membrane-cleaning',
                                          'membrane-replacement'))
                       OR (i.kind = 'prefilter-clogged'
                           AND e.kind = 'prefilter-change')
                       OR (i.kind = 'chlorine-breakthrough'
                           AND e.kind = 'carbon-change'))))
        """,
    ),
    (
        "skimmer incident pairing",
        """
        SELECT 'skimmer ' || u.code || ' is ' || u.status
            || ' with inconsistent open incidents'
        FROM skimmer_units u
        WHERE (u.status = 'degraded' AND NOT EXISTS (
                   SELECT 1 FROM skimmer_incidents i
                   WHERE i.unit_code = u.code AND i.status = 'open'))
           OR (u.status NOT IN ('degraded', 'decommissioned')
               AND EXISTS (
                   SELECT 1 FROM skimmer_incidents i
                   WHERE i.unit_code = u.code AND i.status = 'open'))
        """,
    ),
    (
        "skimmer reading arithmetic",
        """
        SELECT 'skimmer reading ' || r.id || ' verdict ' || r.verdict
            || ' does not match its air, skimmate and cup'
        FROM skimmer_readings r
        JOIN skimmer_units u ON u.code = r.unit_code
        JOIN tanks t ON t.code = u.tank_code
        WHERE ABS(r.salt_loss_kg
                  - r.skimmate_litres * r.salinity_ppt / 1000.0) > 0.001
           OR ABS(r.skimmate_rate_litres_day
                  - r.skimmate_litres / r.period_days) > 0.001
           OR ABS(r.air_health_percent
                  - r.air_lph / u.rated_air_lph * 100.0) > 0.1
           OR r.verdict != CASE
                WHEN r.overflow_litres > 0 THEN 'cup-overflow'
                WHEN r.air_health_percent < 55.0 THEN 'air-loss'
                WHEN r.skimmate_rate_litres_day / t.volume_litres
                         * 100.0 > 0.02
                    THEN 'over-skimming'
                WHEN r.skimmate_rate_litres_day / t.volume_litres
                         * 100.0 < 0.0005
                     AND r.foam_height_cm
                         < r.target_foam_height_cm * 0.5
                    THEN 'under-skimming'
                WHEN r.air_health_percent < 75.0
                     OR r.cup_level_after / u.cup_capacity_litres
                            * 100.0 > 80.0
                     OR r.foam_height_cm
                            < r.target_foam_height_cm * 0.5
                     OR r.foam_height_cm
                            > r.target_foam_height_cm * 1.5
                    THEN 'marginal'
                ELSE 'fit' END
        """,
    ),
    (
        "skimmer incident closure evidence",
        """
        SELECT 'skimmer incident ' || i.id || ' (' || i.kind
            || ') closed without its evidence'
        FROM skimmer_incidents i
        WHERE i.status = 'closed'
          AND (NOT EXISTS (
                   SELECT 1 FROM skimmer_readings r
                   WHERE r.unit_code = i.unit_code
                     AND r.read_on >= i.opened_on
                     AND r.verdict = 'fit')
               OR NOT EXISTS (
                   SELECT 1 FROM skimmer_events e
                   WHERE e.unit_code = i.unit_code
                     AND e.event_on >= i.opened_on
                     AND ((i.kind = 'air-loss'
                           AND e.kind IN ('airline-clean',
                                          'pump-service'))
                       OR (i.kind = 'cup-overflow'
                           AND e.kind = 'cup-empty')
                       OR (i.kind = 'over-skimming'
                           AND e.kind = 'adjustment')
                       OR (i.kind = 'under-skimming'
                           AND e.kind IN ('neck-clean',
                                          'adjustment')))))
        """,
    ),
    (
        "alkalinity incident pairing",
        """
        SELECT 'alkalinity system ' || s.code || ' is ' || s.status
            || ' with inconsistent open incidents'
        FROM alkalinity_systems s
        WHERE (s.status = 'degraded' AND NOT EXISTS (
                   SELECT 1 FROM alkalinity_incidents i
                   WHERE i.system_code = s.code AND i.status = 'open'))
           OR (s.status NOT IN ('degraded', 'decommissioned')
               AND EXISTS (
                   SELECT 1 FROM alkalinity_incidents i
                   WHERE i.system_code = s.code AND i.status = 'open'))
        """,
    ),
    (
        "alkalinity reading arithmetic",
        """
        SELECT 'alkalinity reading ' || r.id || ' verdict ' || r.verdict
            || ' does not match its delivery and balance'
        FROM alkalinity_readings r
        JOIN alkalinity_systems s ON s.code = r.system_code
        JOIN tanks t ON t.code = s.tank_code
        WHERE ABS(r.balance_dkh_day
                  - (r.delivery_dkh_day - r.demand_dkh_day)) > 0.001
           OR ABS(r.projected_alk_7d_dkh
                  - (r.alk_dkh + r.balance_dkh_day * 7.0)) > 0.01
           OR ABS(r.delivery_dkh_day - CASE s.method
                WHEN 'calcium-reactor' THEN
                    r.effluent_flow_lph * 24.0
                    * (r.effluent_alk_dkh - r.alk_dkh) * 0.357
                    / (t.volume_litres * 0.357)
                WHEN 'kalkwasser' THEN
                    r.dose_litres_day * 40.0
                    / (t.volume_litres * 0.357)
                ELSE r.dose_litres_day * s.solution_meq_per_litre
                    / (t.volume_litres * 0.357) END) > 0.001
        """,
    ),
    (
        "alkalinity incident closure evidence",
        """
        SELECT 'alkalinity incident ' || i.id || ' (' || i.kind
            || ') closed without its evidence'
        FROM alkalinity_incidents i
        WHERE i.status = 'closed'
          AND (NOT EXISTS (
                   SELECT 1 FROM alkalinity_readings r
                   WHERE r.system_code = i.system_code
                     AND r.read_on >= i.opened_on
                     AND r.verdict = 'fit')
               OR NOT EXISTS (
                   SELECT 1 FROM alkalinity_events e
                   WHERE e.system_code = i.system_code
                     AND e.event_on >= i.opened_on
                     AND ((i.kind = 'under-delivery'
                           AND e.kind IN ('refill', 'co2-change',
                                          'pump-calibration',
                                          'adjustment'))
                       OR (i.kind = 'over-delivery'
                           AND e.kind IN ('adjustment',
                                          'pump-calibration'))
                       OR (i.kind = 'consumable-exhausted'
                           AND e.kind IN ('refill', 'co2-change'))
                       OR (i.kind = 'ph-risk'
                           AND e.kind IN ('adjustment',
                                          'probe-calibration')))))
        """,
    ),
    (
        "power incident pairing",
        """
        SELECT 'generator ' || g.code || ' is ' || g.status
            || ' with inconsistent open incidents'
        FROM generators g
        WHERE (g.status = 'degraded' AND NOT EXISTS (
                   SELECT 1 FROM power_incidents i
                   WHERE i.generator_code = g.code AND i.status = 'open'))
           OR (g.status NOT IN ('degraded', 'decommissioned')
               AND EXISTS (
                   SELECT 1 FROM power_incidents i
                   WHERE i.generator_code = g.code AND i.status = 'open'))
        """,
    ),
    (
        "power committed load within derated capacity",
        """
        SELECT 'generator ' || g.code || ' committed load exceeds'
            || ' derated capacity'
        FROM generators g
        WHERE (SELECT COALESCE(SUM(l.kw), 0) FROM power_loads l
               WHERE l.generator_code = g.code
                 AND l.priority IN ('critical', 'essential'))
              > g.rated_kw * (1.0 - g.derating_percent / 100.0) + 0.001
        """,
    ),
    (
        "generator test verdict arithmetic",
        """
        SELECT 'generator test ' || t.id || ' verdict ' || t.verdict
            || ' does not match its measurements'
        FROM generator_tests t
        JOIN generators g ON g.code = t.generator_code
        WHERE ABS(t.load_percent - t.load_kw
                  / (g.rated_kw * (1.0 - g.derating_percent / 100.0))
                  * 100.0) > 0.1
           OR t.verdict != CASE
                WHEN t.start_seconds > 30.0
                     OR ABS(t.voltage_v - g.nominal_voltage_v)
                            > g.nominal_voltage_v * 0.10
                     OR ABS(t.frequency_hz - g.nominal_frequency_hz)
                            > 2.0
                     OR COALESCE(t.coolant_temp_c, 0) > 105.0
                     OR (t.oil_pressure_bar IS NOT NULL
                         AND t.oil_pressure_bar < 1.5)
                     OR t.load_kw > g.rated_kw
                            * (1.0 - g.derating_percent / 100.0)
                    THEN 'fail'
                WHEN (g.fuel_type = 'diesel' AND t.load_percent < 30.0)
                     OR t.duration_minutes < 30.0
                    THEN 'marginal'
                ELSE 'pass' END
        """,
    ),
    (
        "power incident closure evidence",
        """
        SELECT 'power incident ' || i.id || ' (' || i.kind
            || ') closed without its evidence'
        FROM power_incidents i
        WHERE i.status = 'closed'
          AND (NOT EXISTS (
                   SELECT 1 FROM generator_tests t
                   WHERE t.generator_code = i.generator_code
                     AND t.tested_on >= i.opened_on
                     AND t.verdict = 'pass')
               OR NOT EXISTS (
                   SELECT 1 FROM power_events e
                   WHERE e.generator_code = i.generator_code
                     AND e.event_on >= i.opened_on
                     AND e.kind IN ('service',
                                    'battery-replacement')))
        """,
    ),
    (
        "solar reading generation follows the dial",
        """
        SELECT 'solar reading ' || r.id || ' on ' || r.array_code
            || ' generation disagrees with the cumulative dial'
        FROM solar_readings r
        WHERE ABS(r.generation_kwh - (r.cumulative_kwh - COALESCE((
                SELECT p.cumulative_kwh FROM solar_readings p
                WHERE p.array_code = r.array_code
                  AND (p.read_on < r.read_on
                       OR (p.read_on = r.read_on AND p.id < r.id))
                ORDER BY p.read_on DESC, p.id DESC LIMIT 1), 0))) > 0.01
           OR r.exported_kwh > r.generation_kwh + 0.001
        """,
    ),
    (
        "solar verdict follows performance ratio",
        """
        SELECT 'solar reading ' || r.id || ' verdict ' || r.verdict
            || ' disagrees with ratio ' || r.performance_ratio
        FROM solar_readings r
        WHERE r.verdict != 'baseline'
          AND r.verdict != CASE
            WHEN r.performance_ratio < 0.50 THEN 'fault-suspect'
            WHEN r.performance_ratio < 0.80 THEN 'underperforming'
            WHEN r.performance_ratio > 1.15 THEN 'overperforming'
            ELSE 'ok' END
        """,
    ),
    (
        "solar savings arithmetic",
        """
        SELECT 'solar reading ' || r.id || ' savings disagree'
            || ' with generation, export and tariffs'
        FROM solar_readings r
        JOIN solar_arrays a ON a.code = r.array_code
        WHERE ABS(r.savings_cents - ROUND(
                (r.generation_kwh - r.exported_kwh)
                    * r.tariff_cents_per_kwh
                + r.exported_kwh
                    * a.export_tariff_cents_per_kwh)) > 1
        """,
    ),
    (
        "solar array status follows open faults",
        """
        SELECT 'solar array ' || a.code || ' is ' || a.status
            || ' but its open faults disagree'
        FROM solar_arrays a
        WHERE a.status = 'active' AND EXISTS (
                SELECT 1 FROM solar_faults f
                WHERE f.array_code = a.code
                  AND f.resolved_on IS NULL
                  AND f.kind IN ('inverter-trip', 'string-outage',
                                 'damage'))
        """,
    ),
)
