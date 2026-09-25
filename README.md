# Reefly

Public aquarium operations from the command line: exhibits, tanks,
species profiles, specimens, quarantine, water chemistry, feeding,
health, life-support equipment, animal census, visitor
operations, keeper
operations, giving, compliance, retail/cafe and reporting --
in one stdlib-only Python CLI backed by SQLite.

Reefly is built for the people who keep animals alive: aquarists,
life-support technicians, vets and duty managers. Rules that matter for
animal welfare are enforced by the tool, not by convention -- a species
cannot be placed in a tank whose salinity class or temperature band it
cannot tolerate, a tank cannot exceed its bioload capacity, quarantine
releases respect observation periods, and every change is written to an
audit log naming who made it.

## Install

Requires Python 3.10+. No runtime dependencies.

```bash
pip install .
reefly --version
```

## Quick start

```bash
export REEFLY_DB=/var/lib/reefly/reefly.db
export REEFLY_ACTOR=keeper-ana

reefly init
reefly exhibit create REEF --name "Coral Reef Gallery" --visitor-capacity 400
reefly tank create REEF-1 --exhibit REEF --name "Main Reef Tank" \
    --volume-litres 120000 --salinity-class marine \
    --temp-min-c 23 --temp-max-c 27 --bioload-capacity-kg 250
reefly species create CLOWN --common-name "Ocellaris Clownfish" \
    --scientific-name "Amphiprion ocellaris" --salinity-class marine \
    --temp-min-c 24 --temp-max-c 26 --ph-min 7.9 --ph-max 8.4 \
    --salinity-min-ppt 30 --salinity-max-ppt 36 --diet omnivore \
    --temperament semi-aggressive --adult-size-cm 11 --min-group-size 2
reefly water record REEF-1 --temperature 25 --ph 8.1 --ammonia 0 --salinity 34
reefly water alerts --status open
reefly water assign 1 --keeper ANA
reefly water alert-due
reefly water escalate-overdue
reefly water alert-report
reefly quarantine list --status observing
reefly quarantine screen CLOWNS-Q --kind skin-scrape --result negative --keeper ANA
reefly quarantine due
reefly quarantine report
reefly feed create PELLET --name "Marine pellet" --kind pellet --stock-grams 5000 --lot LOT-A
reefly feed restock PELLET --grams 2000 --lot LOT-B --expires-on 2027-01-01
reefly feeding plan --tank REEF-1 --feed PELLET --ration-grams 120
reefly feeding due
reefly feeding lots --feed PELLET
reefly feeding quarantine-lot PELLET LOT-B --reason "suspect contamination"
reefly feeding release-lot PELLET LOT-B
reefly feeding exposure PELLET LOT-A
reefly feeding recall PELLET LOT-A --by ANA --reason "supplier recall"
reefly feeding escalate-overdue
reefly feeding compliance --days 30
reefly health-check due
reefly health-check protocol-create DEWORM --name Deworming --kind deworming --interval-days 180 --species CLOWN
reefly health-check preventive-generate --horizon-days 30
reefly health-check preventive-due
reefly health-check preventive-complete 1 --condition good
reefly health-check preventive-report
reefly health-check acclimation-plan --specimen CLOWNS-1 --tank REEF-1 --source-salinity 30 --source-temperature 24 --source-ph 8.0 --container-litres 10
reefly health-check acclimation-start 1
reefly health-check acclimation-reading 1 --elapsed-minutes 60 --salinity 32
reefly health-check acclimation-complete 1 --elapsed-minutes 120 --final-salinity 34 --final-temperature 25 --final-ph 8.2
reefly health-check acclimation-report
reefly health-check growth-profile-create --species CLOWN --linf-cm 12 --k-per-year 0.8 --lw-a 0.02 --lw-b 3.0
reefly health-check growth-age-basis CLOWN-1 --hatch-on 2024-12-25
reefly health-check growth-measure --specimen CLOWN-1 --length-cm 9.8 --weight-kg 0.019
reefly health-check growth-due
reefly health-check growth-report
reefly health-check mark-apply --specimen CLOWN-1 --kind pit-tag --code PIT-1
reefly health-check mark-verify 1 --read-code PIT-1
reefly health-check mark-lookup PIT-1
reefly health-check mark-due
reefly health-check mark-report
reefly health-check anesthesia-plan --specimen SHARK-1 --agent ms-222 --dose-rate 100 --purpose health-check --bath-litres 50 --fasted-hours 30
reefly health-check anesthesia-approve 1 --approver VET-1
reefly health-check anesthesia-start 1
reefly health-check anesthesia-vitals 1 --elapsed-minutes 0 --heart-rate 60 --reflex-score 3
reefly health-check anesthesia-recover 1
reefly health-check anesthesia-complete 1 --recovery-score 9
reefly health-check anesthesia-report
reefly algae detect --tank REEF-1 --kind cyanobacteria --coverage-percent 30
reefly algae action-plan 1 --kind manual-removal
reefly algae action-done 1
reefly algae reassess 1 --coverage-percent 8
reefly algae resolve 1
reefly algae due
reefly algae report
reefly circulation target-set --tank REEF-1 --turnover-per-hour 10
reefly circulation survey --tank REEF-1 --return-flow-lph 60000 --intank-flow-lph 40000 --point surface:12 --point mid-water:10 --point bottom:6 --point rockwork:4
reefly circulation surveys --tank REEF-1
reefly circulation actions --status open
reefly circulation due
reefly circulation report
reefly thermal profile-set --tank REEF-1
reefly thermal observe --tank REEF-1 --max-temp-c 29.2
reefly thermal events --status alert
reefly thermal action-plan 1 --kind shade
reefly thermal survey 1 --colonies-surveyed 40 --colonies-bleached 12
reefly thermal due
reefly thermal report
reefly structure panel-create PANEL-1 --tank REEF-1 --material acrylic --position front --width-m 4 --height-m 2 --thickness-mm 80 --water-depth-m 2
reefly structure inspect PANEL-1 --crazing 1 --seam 1 --deflection-mm 4
reefly structure panels --tank REEF-1
reefly structure actions --status open
reefly structure due
reefly structure report
reefly ozone system-create OZ-1 --tank REEF-1 --capacity-g-h 5 --contactor-litres 2000
reefly ozone status OZ-1 running
reefly ozone reading OZ-1 --orp-mv 350 --residual-mg-l 0.01 --dose-g-h 2
reefly ozone dose-plan OZ-1
reefly ozone interlock-test OZ-1 --flow-switch pass --residual-sensor pass --carbon-bed pass --vent-destruct pass
reefly ozone due
reefly ozone report
reefly uv unit-create UV-1 --tank REEF-1 --lamp-count 4 --lamp-watts 40 --chamber-litres 80 --min-flow-lph 2000 --pre-filtration
reefly uv status UV-1 running
reefly uv reading UV-1 --flow-lph 5000 --uvt-percent 90 --lamp-hours 1200
reefly uv dose-plan UV-1
reefly uv clean-sleeve UV-1
reefly uv due
reefly uv report
reefly rodi unit-create RO-1 --membrane-count 2 --membrane-size-inches 4 --rated-flow-lph 800 --rated-recovery-percent 50 --carbon-volume-litres 10 --resin-volume-litres 20 --storage-capacity-litres 5000
reefly rodi status RO-1 running
reefly rodi reading RO-1 --feed-tds-ppm 400 --product-tds-ppm 8 --di-tds-ppm 0.2 --feed-pressure-bar 4 --temperature-c 25 --product-flow-lph 800 --product-volume-litres 1000
reefly rodi draw RO-1 --purpose salt-mixing --volume-litres 250
reefly rodi plan RO-1
reefly rodi due
reefly rodi report
reefly skimmer unit-create SK-1 --tank REEF-1 --rated-tank-volume-litres 150000 --neck-diameter-cm 30 --body-diameter-cm 60 --pump-flow-lph 10000 --rated-air-lph 6000 --cup-capacity-litres 200
reefly skimmer status SK-1 running
reefly skimmer reading SK-1 --air-lph 5700 --water-flow-lph 10000 --skimmate-litres 14 --salinity-ppt 35 --foam-height-cm 10 --period-days 7
reefly skimmer plan SK-1
reefly skimmer due
reefly skimmer report
reefly alkalinity system-create CR-1 --tank REEF-1 --method calcium-reactor --demand-dkh-day 1.0 --consumable-capacity 200 --chamber-volume-litres 100 --co2-cylinder-kg 30
reefly alkalinity status CR-1 running
reefly alkalinity reading CR-1 --alk-dkh 8.0 --calcium-ppm 420 --ph 8.1 --effluent-alk-dkh 25 --effluent-flow-lph 294 --chamber-ph 6.6 --period-days 7
reefly alkalinity plan CR-1
reefly alkalinity due
reefly alkalinity report
reefly power generator-create GEN-1 --rated-kw 200 --derating-percent 10 --fuel-capacity-litres 2000 --fuel-level-litres 1600 --ups-kwh 20
reefly power load-add GEN-1 PUMPS --name "Life-support pumps" --kw 80 --priority critical --tank REEF-1 --on-ups
reefly power test GEN-1 --duration-minutes 60 --load-kw 120 --start-seconds 8 --voltage-v 400 --frequency-hz 50
reefly power plan GEN-1
reefly power due
reefly power report
reefly work-permit create PTW-1 --kind hot-work --title "Weld sump bracket" --requested-by ana --valid-from 2026-02-01 --valid-to 2026-02-01 --tank REEF-1 --location "filter room"
reefly work-permit approve PTW-1 --approved-by manager-max
reefly work-permit activate PTW-1 --on 2026-02-01
reefly work-permit close PTW-1 --on 2026-02-01 --area-restored --fire-watch-observed-minutes 45
reefly work-permit due
reefly work-permit report
reefly fire asset-create EXT-1 --kind extinguisher --exhibit REEF --location "gallery door" --spec "6 kg ABC powder"
reefly fire inspect EXT-1 --inspector ana --reading 12.5
reefly fire coverage
reefly fire due
reefly fire report
reefly fleet vehicle-create VAN-1 --kind van --registration ABC-123 --capacity-kg 800 --seats 3 --meter-value 50000 --insurance-expires-on 2027-01-01
reefly fleet driver-create ANA --name "Ana Keeper" --licence-categories B,BE --licence-expires-on 2028-01-01
reefly fleet check VAN-1 --checked-by ana
reefly fleet trip-start VAN-1 --driver ANA --purpose feed-run
reefly fleet due
reefly fleet report
reefly keys zone-create PLANT --name "Life-support plant" --sensitivity restricted --exhibit REEF
reefly keys lock-create PLANT-DOOR --zone PLANT --location "plant room door"
reefly keys key-create K-PLANT-1 --lock PLANT-DOOR --serial SN-1
reefly keys issue K-PLANT-1 --keeper ANA --due-on 2026-02-01
reefly keys due
reefly keys report
reefly lost-property found LP-1 --category electronics --description "smartphone with cracked screen" --detail "red panda lock screen" --storage safe --value 300.00
reefly lost-property lost LR-1 --category electronics --description "smartphone cracked screen" --reporter "Sam Visitor"
reefly lost-property matches LR-1
reefly lost-property claim LP-1 --claimant "Sam Visitor" --detail "red panda lock screen"
reefly lost-property due
reefly lost-property report
reefly hygiene outlet-create TAP-1 --kind tap --supply hot --location "keeper kitchen" --exhibit REEF --sentinel
reefly hygiene flush TAP-1 --flushed-by ana --duration-minutes 3
reefly hygiene temp-check TAP-1 --checked-by ana --temp-c 56 --seconds-to-temp 30
reefly hygiene sample TAP-1 --legionella-cfu 20 --lab-reference LAB-1
reefly hygiene due
reefly hygiene report
reefly catering unit-create FRIDGE-1 --kind fridge --location "cafe kitchen"
reefly catering temp-log FRIDGE-1 --logged-by ana --temp-c 3.5
reefly catering menu-create SOUP --name "Tomato soup" --category main --price 6.50 --allergens celery --free-from gluten,milk,nuts,peanuts
reefly catering batch-create B-1 --product "Tomato soup" --portions 20 --use-by-on 2026-01-03 --menu SOUP --unit FRIDGE-1
reefly catering batch-serve B-1 --portions 5 --served-by ana
reefly catering cleaning-create CLEAN-1 --area "cafe kitchen" --task "degrease hood" --frequency-days 7
reefly catering due
reefly catering report
reefly parking zone-create MAIN --name "Main car park" --max-stay-minutes 240 --overstay-charge-per-hour 5.00 --ev-price-per-kwh 0.50
reefly parking bay-create A-1 --zone MAIN
reefly parking bay-create EV-1 --zone MAIN --kind ev --charger-kw 22
reefly parking permit-create P-1 --holder "Ana Keeper" --kind staff --registration STAFF1 --expires-on 2026-12-31
reefly parking park A-1 --registration ABC123 --parked-at 09:00
reefly parking sessions --status parked
reefly parking depart 1 --departed-at 14:30
reefly parking coach-book CB-1 --operator "Seaside Tours" --visit-on 2026-01-06 --passengers 40
reefly parking due
reefly parking report
reefly lockers bank-create MAIN --location "entrance hall" --deposit 10.00 --overdue-fee-per-hour 2.00
reefly lockers locker-create L-1 --bank MAIN
reefly lockers rent L-1 --renter "Sam Visitor" --rented-at 10:00
reefly lockers rentals --status active
reefly lockers return 1 --returned-at 16:00
reefly lockers cloakroom-in T-101 --kind buggy --description "blue folding buggy"
reefly lockers cloakroom-collect T-101 --released-by ana
reefly lockers due
reefly lockers report
reefly touchpool pool-create TOUCH-1 --name "Rockpool Shore" --exhibit REEF --capacity 20
reefly touchpool stock TOUCH-1 CLOWN --max-handling-minutes-per-day 180 --rest-days-per-week 2
reefly touchpool schedule TOUCH-1 --session-on 2026-01-05 --start-at 10:00 --visitors 12 --staff 1
reefly touchpool open 1 --handwash-attested-by ana --water-checked-at 09:30 --water-temp-c 25.0
reefly touchpool close 1 --ended-at 10:30
reefly touchpool due
reefly touchpool report
reefly dock door-create DOOR-1 --name "Cold-chain door" --max-vehicle-length-m 12 --cold-chain
reefly dock book DOOR-1 --supplier "OceanFeed Ltd" --cargo frozen --vehicle "AB12 CDE" --vehicle-length-m 10 --booked-on 2026-01-05 --start-at 08:00
reefly dock arrive 1 --arrived-at 08:05
reefly dock inspect 1 --inspector ana --expected 100 --received 100 --temp-c -20.0
reefly dock complete 1 --departed-at 08:50
reefly dock due
reefly dock report
reefly uniform type-create POLO --name "Keeper polo" --category uniform --replacement-charge 40.00 --max-washes 10
reefly uniform garment-add POLO-1 --type POLO --size M
reefly uniform issue POLO-1 --keeper BEN --issued-on 2026-01-05
reefly uniform return 1 --returned-on 2026-01-20
reefly uniform launder POLO-1
reefly uniform due
reefly uniform report
reefly sleepover night-create SHARK --exhibit REEF --date 2026-03-14 --capacity 40 --min-guests 20 --price 60.00
reefly sleepover book SHARK --group Scouts --adults 2 --children 16 --youngest-age 10
reefly sleepover pay 1 --amount 270.00
reefly sleepover staff-add SHARK --role lead --keeper ANA
reefly sleepover confirm SHARK
reefly sleepover due
reefly sleepover report
reefly gift-card issue GC-1 --amount 100.00 --purchaser-email buyer@example.org
reefly gift-card redeem GC-1 --amount 30.00 --context retail
reefly gift-card redeem-sleepover GC-1 --booking 1
reefly gift-card freeze GC-1 --reason "reported lost"
reefly gift-card expire
reefly gift-card due
reefly gift-card report
reefly solar array-create ROOF --name "Main roof" --panels 250 --inverter-kw 90 --meter GRID --install-cost 120000.00
reefly solar reading ROOF --cumulative-kwh 33400 --cumulative-exported-kwh 7400 --read-on 2026-07-01
reefly solar fault-open ROOF --kind inverter-trip
reefly solar cleaning ROOF --cost 600.00
reefly solar due
reefly solar report
reefly housekeeping zone-create REEF-GAL --name "Reef gallery" --kind gallery --exhibit REEF --area-m2 800
reefly housekeeping clean REEF-GAL --keeper ANA --duration-minutes 90
reefly housekeeping inspect WC-MAIN --score 62 --inspector "Mia Manager"
reefly housekeeping spill-report REEF-GAL --kind broken-glass --reported-at 11:00
reefly housekeeping due
reefly housekeeping report
reefly grounds tree-create OAK-1 --species "English oak" --location "entrance plaza" --target high --protected
reefly grounds tree-inspect OAK-1 --condition poor --inspector "Arborist Ann" --work-kind deadwood-removal --work-severity urgent
reefly grounds nesting-check OAK-1 --checker Ecologist --active-nests 0
reefly grounds bed-create DRY-1 --name "Mediterranean bed" --kind drought-tolerant --area-m2 50
reefly grounds watering DRY-1 --litres 300 --source rainwater
reefly grounds due
reefly grounds report
reefly equipment create PUMP-1 --name "Return pump" --kind pump --tank REEF-1
reefly equipment risk
reefly equipment redundancy
reefly equipment outages
reefly ticket-type create ADULT --name "Adult" --category adult --price 25.00
reefly ticket sell --type ADULT --quantity 2
reefly visitor summary
reefly visitor revenue
reefly event create FEED-1 --title "Reef feeding" --kind feeding-show \
    --date 2026-07-10 --start-time 11:00 --exhibit REEF --presenter Ana
reefly event upcoming
reefly breeding groups
reefly cohort list
reefly breeding report
reefly keeper create BEN --name "Ben Diver" --role diver \
    --dive-cert-level rescue --dive-cert-expires-on 2027-01-01
REEFLY_NEW_PIN='correct-horse-7' reefly keeper set-pin BEN
reefly keeper pin-status BEN
REEFLY_PIN='correct-horse-7' reefly water assign 1 --keeper BEN
reefly shift schedule --keeper BEN --date 2026-07-10 \
    --start-time 08:00 --end-time 16:00 --exhibit REEF
reefly task create --title "Scrub reef glass" --kind dive \
    --keeper BEN --tank REEF-1 --due-on 2026-07-10 --recurrence-days 7
reefly task overdue
reefly dive plan --tank REEF-1 --keeper BEN --buddy ANA \
    --date 2026-07-10 --start-time 10:00
reefly dive report
reefly donor create PAT --name "Pat Patron"
reefly campaign create REEF26 --name "Save the Reef" --goal 10000.00
reefly campaign status REEF26 active
reefly donation record --amount 100.00 --donor PAT --campaign REEF26
reefly pledge create --donor PAT --total 600.00 --instalment 100.00
reefly sponsorship create --donor PAT --monthly 25.00 --tank REEF-1
reefly giving report
reefly permit create ZOO-1 --name "Zoo licence" --kind animal-collection \
    --authority "City Council" --reference CC-1 \
    --issued-on 2026-01-01 --expires-on 2027-01-01
reefly permit expiring
reefly inspection schedule --kind regulatory --inspector "Dr Rao" \
    --date 2026-07-15 --permit ZOO-1
reefly finding overdue
reefly compliance status
reefly product create PLUSH --name "Clownfish plush" --price 20.00 --cost 8.00 --stock 25
reefly product create SANDWICH --name "Tuna sandwich" --category cafe --price 9.50 --cost 4.00 --stock 12 --expires-on 2026-07-11
reefly sale create --line PLUSH:1 --line SANDWICH:2
reefly retail report
reefly retail low-stock
reefly retail expiring --days 3
reefly tank show REEF-1
reefly --json exhibit list
reefly backup create /var/backups/reefly.db
reefly backup verify /var/backups/reefly.db
reefly export --output reefly-export.json
reefly import reefly-export.json --dry-run
reefly validate
reefly audit list --actor keeper-ana --since 2026-07-01
reefly audit summary
reefly institution create BAYAQ --name "Bay Aquarium"
reefly acquisition propose --species CLOWN --quantity 4 --institution BAYAQ --unit-cost 25.00 --destination-tank REEF-1 --quarantine-tank QT-1
reefly acquisition approve 1
reefly acquisition receive 1 --specimen CLOWNS-2
reefly deaccession propose --specimen CLOWNS-1 --kind loan-out --institution BAYAQ --reason "breeding loan" --return-due-on 2026-12-01
reefly collection report
reefly collection overdue-loans
reefly incident report --kind water-leak --severity high --title "Seam leak" --tank REEF-1
reefly incident contain 1 --containment "isolated the seam"
reefly incident action-add 1 --title "Re-seal seam" --due-on 2026-07-20 --owner-keeper BEN
reefly incident overdue
reefly drill schedule --kind animal-escape --on 2026-07-15
reefly drill compliance
reefly hazard create HZ-WET --category slip-trip --description "Wet floor by touch pool" --likelihood 3 --severity 2
reefly safety report
reefly salt restock --kg 2000 --reorder-kg 200
reefly water-change schedule --tank REEF-1 --percent 10 --interval-days 7 --source-salinity 35
reefly water-change calculate --tank REEF-1 --percent 20 --source-salinity 35 --nitrate 40
reefly water-change record --tank REEF-1 --schedule 1
reefly water-change due
reefly dosing product-create ALK-PLUS --name "Alkalinity buffer" --parameter alkalinity --potency 0.1 --stock 50000
reefly dosing calculate --tank REEF-1 --product ALK-PLUS --current 7.0 --target 8.5
reefly dosing plan-create --tank REEF-1 --product ALK-PLUS --target 8.5 --dose-amount 6000
reefly dosing record --plan 1 --value-before 8.0
reefly watercare report
reefly lighting fixture-create LED-1 --tank REEF-1 --name "Reef LED bar" --wattage 200 --par 400
reefly lighting schedule-create --tank REEF-1 --name "Reef day" --lights-on 08:00 --lights-off 20:00 --moonlight-percent 2
reefly lighting species-need CLOWN --par-min 50 --par-max 500 --photoperiod-min 10 --photoperiod-max 14
reefly lighting reading --tank REEF-1 --par 180 --depth-cm 50 --fixture LED-1
reefly lighting audit REEF-1
reefly lighting fixtures --lamp-due
reefly lighting report
reefly welfare observe CLOWNS-1 --behavior feeding --duration-minutes 10
reefly welfare behavior-summary CLOWNS-1 --days 30
reefly welfare item-create PUZZLE-1 --name "Feeding puzzle" --kind food-puzzle --tank REEF-1 --rotation-days 7
reefly welfare session --item PUZZLE-1 --specimen CLOWNS-1 --engagement 4
reefly welfare assess CLOWNS-1 --nutrition 4 --environment 4 --health 5 --behavior 4 --mental-state 4
reefly welfare overdue-assessments
reefly welfare report
reefly utility meter-create ELEC-1 --name "Main electricity" --kind electricity --tariff-cents 15 --initial-reading 1000
reefly utility reading ELEC-1 --value 1600
reefly utility budget-set --kind electricity --month 2026-07 --budget 5000.00
reefly utility anomaly ELEC-1
reefly utility report --month 2026-07
reefly air zone-create REEF-AIR --name "Reef gallery air" --exhibit REEF --volume-m3 2000 --ach-target 6
reefly air unit-create AHU-1 --zone REEF-AIR --name "Main AHU" --airflow-m3h 13000
reefly air reading REEF-AIR --temperature 22 --rh 50 --co2 650
reefly air audit REEF-AIR
reefly air filters-due
reefly air report
reefly effluent point-create SEWER-1 --name "Main sewer outfall" --permit-ref PERMIT-2026-114 --max-daily-litres 50000 --bod-max 300 --ammonia-max 50
reefly effluent test SEWER-1 --ph 7.4 --bod 180 --ammonia 12
reefly effluent discharge SEWER-1 --volume-litres 8000 --kind water-change --tank REEF-1
reefly effluent compliance SEWER-1
reefly effluent batch-create HAZ-1 --kind hazardous --weight-kg 42.5
reefly effluent report
reefly research project-create GENE-1 --title "Clownfish genetics" --lead "Dr. Rana" --budget 10000.00
reefly research approval GENE-1 --body "University ethics board" --reference ETH-2026-31 --scope non-invasive
reefly research project-status GENE-1 ethics-review
reefly research project-status GENE-1 approved
reefly research project-status GENE-1 active
reefly research sample GENE-1 --kind mucus-swab --specimen CLOWNS-A
reefly research report
reefly genetics parents KID-M --sire SIRE-1 --dam DAM-1
reefly genetics kinship KID-M KID-F
reefly genetics plan-set CLOWN --target-males 2 --target-females 3
reefly genetics assess KID-M NEW-F
reefly genetics pairing-create PAIR-1 --male KID-M --female NEW-F
reefly genetics population CLOWN
reefly genetics report
reefly culture vessel-create CONE-1 --name "Rotifer cone 1" --volume-litres 100
reefly culture batch-start ROT-1 --vessel CONE-1 --organism rotifer --inoculum-density 10 --target-density 200
reefly culture count ROT-1 --density 220
reefly culture forecast ROT-1
reefly culture harvest ROT-1 --volume-litres 40 --tank REEF-1
reefly culture demand
reefly culture report
reefly tank cycle start CYC-1 --tank REEF-2 --method fishless-ammonia
reefly tank cycle dose-calc --volume-litres 120000 --solution-percent 10
reefly tank cycle dose CYC-1 --solution-percent 10
reefly tank cycle evaluate CYC-1
reefly tank cycle show CYC-1
reefly tank cycle due
reefly biosecurity threat-create ICH --name "Marine ich" --kind parasite --host-scope fish --fallow-days 30
reefly biosecurity outbreak OB-1 --threat ICH --tank REEF-1
reefly biosecurity observe OB-1 --result positive --affected 3
reefly biosecurity outbreak-status OB-1 confirmed
reefly biosecurity treat OB-1 --kind medication --product "copper sulfate" --withdrawal-days 14
reefly biosecurity check-tank REEF-1
reefly biosecurity trace TR-1 --outbreak OB-1
reefly biosecurity contacts TR-1
reefly biosecurity contact-status TR-1 MOVED-1 quarantined
reefly biosecurity trace-due
reefly biosecurity report
reefly stocking simulate REEF-1 --add TANG:3 --remove CLOWN:2
reefly stocking create PLAN-A --tank REEF-1 --title "Add tangs"
reefly stocking change PLAN-A add TANG 3
reefly stocking evaluate PLAN-A
reefly stocking decide PLAN-A approved
reefly stocking compare PLAN-A PLAN-B
reefly stocking report
reefly transport container-create BOX-1 --name "Insulated box" --volume-litres 40 --max-animals 4 --oxygen-system oxygen --insulated
reefly transport plan SHIP-1 --direction outbound --purpose loan --institution BAYAQ --departs-on 2026-07-10 --expected-arrival-on 2026-07-11 --transport-cost 120.50
reefly transport add SHIP-1 CLOWNS-1
reefly transport pack SHIP-1 CLOWNS-1 --container BOX-1 --temperature 25 --ph 8.1 --salinity 34
reefly transport packed SHIP-1
reefly transport depart SHIP-1 --on 2026-07-10
reefly transport checkpoint SHIP-1 --location "Cairo airport" --temperature 25.5
reefly transport arrive SHIP-1 --on 2026-07-11
reefly transport condition SHIP-1 CLOWNS-1 --condition good
reefly transport complete SHIP-1 --on 2026-07-11
reefly transport report
reefly timed-entry slot-generate SAT --date 2026-07-10 --first-start 09:00 --last-start 16:00 --capacity 100 --exhibit REEF --member-reserve-percent 20
reefly timed-entry reserve RES-A --slot SAT-1000 --kind ticket --sale 1 --party-size 2 --reserved-on 2026-07-09
reefly timed-entry slots --date 2026-07-10
reefly timed-entry check-in RES-A --on 2026-07-10 --at-time 10:05
reefly timed-entry no-shows --as-of 2026-07-11
reefly timed-entry report --from-date 2026-07-10 --to-date 2026-07-10
reefly emergency playbook-create PB-PUMP --name "Pump failure response" --trigger pump-failure --response-target-minutes 60 --last-reviewed-on 2026-07-01
reefly emergency step-add PB-PUMP --seq 1 --title "Start backup pump" --role life-support --due-minutes 15 --critical
reefly emergency step-add PB-PUMP --seq 2 --title "Check oxygen and flow" --due-minutes 30 --critical
reefly emergency declare EM-1 --trigger pump-failure --tank REEF-1 --equipment PUMP-1 --on 2026-07-10 --at-time 10:00
reefly emergency respond EM-1
reefly emergency step-done EM-1 1 --on 2026-07-10 --at-time 10:10
reefly emergency overdue-steps --as-of 2026-07-10 --at-time 10:20
reefly emergency stabilise EM-1 --on 2026-07-10 --at-time 10:40
reefly emergency recover EM-1 --on 2026-07-10 --restore-equipment
reefly emergency impact EM-1 CLOWNS-1 --outcome stressed --on 2026-07-10
reefly emergency action-add EM-1 --title "Fit flow alarm" --due-on 2026-07-20 --owner-keeper BEN
reefly emergency report
reefly renovation create REN-1 --tank REEF-1 --title "Reef retheme" --budget 50000.00 --planned-start-on 2026-08-01 --planned-end-on 2026-10-01
reefly renovation phase-add REN-1 --seq 1 --title "Catch and decant" --kind decant --planned-due-on 2026-08-05
reefly renovation decant-plan REN-1 CLOWNS-1 --holding-tank HOLD-1
reefly renovation decant-coverage REN-1
reefly renovation start-decanting REN-1 --on 2026-08-01
reefly renovation decant-move 1 --on 2026-08-02
reefly renovation start-works REN-1 --on 2026-08-06
reefly renovation cost REN-1 --kind committed --description "Rockwork contractor" --amount 18000.00 --category contractor
reefly renovation start-recommissioning REN-1 --on 2026-08-21
reefly renovation recommissioning-check REN-1 --on 2026-08-26
reefly renovation start-restocking REN-1 --on 2026-08-27
reefly renovation decant-return 1 --on 2026-08-28
reefly renovation overdue-phases
reefly renovation report
reefly volunteer create VOL-1 --name "Val Guide" --role guide --joined-on 2026-07-01
reefly volunteer check-record VOL-1 --kind induction --completed-on 2026-07-15
reefly volunteer check-record VOL-1 --kind safeguarding --completed-on 2026-07-15 --expires-on 2027-08-01
reefly volunteer check-record VOL-1 --kind background-check --completed-on 2026-07-15 --expires-on 2027-08-01
reefly volunteer status VOL-1 active --on 2026-07-20
reefly volunteer need-create NEED-1 --role guide --supervisor BEN --date 2026-08-03 --start-time 09:00 --end-time 13:00 --exhibit REEF --slots 2
reefly volunteer roster VOL-1 --supervisor BEN --date 2026-08-03 --start-time 09:00 --end-time 13:00 --exhibit REEF --need NEED-1
reefly volunteer shift-complete 1 --hours 4
reefly volunteer expiring-checks --within-days 30
reefly volunteer needs --unfilled
reefly volunteer report
reefly seawater source-create RO-1 --name "RO unit" --kind ro-di --salinity-ppt 0.1
reefly seawater storage-create MIX-1 --name "Mixing vessel" --capacity-litres 5000 --location "plant room"
reefly seawater mix SW-1 --source RO-1 --storage MIX-1 --kind artificial-seawater --volume-litres 4000 --target-salinity-ppt 35
reefly seawater qc-record SW-1 --salinity 35.1 --ph 8.1 --ammonia 0 --nitrite 0 --nitrate 5 --alkalinity 8.5 --calcium 420 --dissolved-oxygen 7
reefly seawater release SW-1
reefly seawater batches --usable
reefly seawater allocate SW-1 REEF-1 --volume-litres 1000
reefly seawater allocations --batch SW-1
reefly seawater expire-sweep
reefly seawater report
reefly training behavior-create STATION --name Stationing --category husbandry --species CLOWN
reefly training plan-create PLAN-1 --specimen CLOWNS-1 --behavior STATION --trainer ANA --step Target --step Hold
reefly training session-record PLAN-1 --trials 10 --successes 9 --reward-feed PELLET --reward-grams 20
reefly training plans --needs-review
reefly training due --within-days 7
reefly training report --days 30
reefly census create CEN-1 --tank REEF-1 --counter ANA --scheduled-on 2026-08-03
reefly census count CEN-1 --specimen CLOWNS-1 --counted 6 --on 2026-08-03
reefly census found CEN-1 --species GOBY --counted 2 --on 2026-08-03
reefly census submit CEN-1 --on 2026-08-03
reefly census variances --threatened-only
reefly census resolve CEN-1 --specimen GOBY-1 --resolution mortality --resolved-by BEN --note "remains found" --on 2026-08-04
reefly census reconcile CEN-1 --verifier BEN --on 2026-08-04
reefly census due --interval-days 90
reefly census report --days 365
reefly coral colony-create MOTHER-1 --specimen ACRO-1 --growth-form branching
reefly coral cut BATCH-1 --colony MOTHER-1 --keeper ANA --grow-out-tank FRAG-1 --frags 10
reefly coral observe 1 --keeper ANA --size-cm 3.5 --polyp-extension 4
reefly coral ready --batch BATCH-1
reefly coral dispose 1 --disposition sold --keeper ANA --price 30.00 --recipient "Reef Shop"
reefly coral colonies --cuttable-only
reefly coral due
reefly coral report
reefly coldchain unit-create FREEZER-1 --name "Feed freezer" --kind freezer --temp-min-c -25 --temp-max-c -18
reefly coldchain store --unit FREEZER-1 --kind feed --feed MYSIS --quantity 2000 --unit-label g
reefly coldchain reading --unit FREEZER-1 --keeper ANA --temp-c -20
reefly coldchain excursions --status open
reefly coldchain items --status quarantined
reefly coldchain decide 1 --decision discard --keeper BEN --reason "thawed through"
reefly coldchain due
reefly coldchain report
reefly acoustic profile-set SEAHORSE --sensitivity very-high --max-rms-db 112 --max-peak-db 140
reefly acoustic budget REEF-1
reefly acoustic sensor-create HYD-1 --tank REEF-1 --name "Reef hydrophone"
reefly acoustic reading --sensor HYD-1 --keeper ANA --rms-db 118 --peak-db 145 --source pump --equipment PUMP-1
reefly acoustic exceedances --status open
reefly acoustic mitigation-add 1 --kind isolation-mount --description "Mounts under chiller" --owner ANA --due-on 2026-08-10
reefly acoustic due
reefly acoustic report
reefly sign create SIGN-CLOWN --title "Ocellaris Clownfish" --kind species-panel --author ANA --tank REEF-1 --species CLOWN --claimed-conservation-status least-concern --claimed-diet omnivore --claimed-adult-size-cm 11 --qr-url https://example.org/clownfish
reefly sign language-add SIGN-CLOWN --language en
reefly sign status SIGN-CLOWN in-review
reefly sign status SIGN-CLOWN approved --keeper BEN
reefly sign status SIGN-CLOWN installed
reefly sign review SIGN-CLOWN --reviewer BEN --outcome accurate
reefly sign issue SIGN-CLOWN --kind damaged --reporter ANA --severity high --description "cracked acrylic"
reefly sign issues --status open
reefly sign due
reefly sign report
reefly chemical area-create STORE-A --name "Acid store" --ventilated --bunded --max-temp-c 25
reefly chemical create HCL --name "Hydrochloric acid 10%" --hazard-class corrosive-acid --unit litre --signal-word danger --sds-reviewed-on 2026-08-03 --reorder-level 5
reefly chemical receive --chemical HCL --area STORE-A --quantity 20 --expires-on 2027-08-03
reefly chemical dispense 1 --keeper ANA --quantity 2.5 --tank REEF-1
reefly chemical spill 1 --keeper ANA --quantity 6 --description "drum knocked over"
reefly chemical clear-quarantine 1 --keeper BEN --reason "inspected, drum sound"
reefly chemical count 1 --keeper ANA --counted 11 --reason "decanting losses"
reefly chemical due
reefly chemical report
reefly pest profile-create RAT --name "Brown rat" --category rodent --risk high
reefly pest zone-create PLANT --name "Plant room" --sensitivity plant-room
reefly pest monitor-create BAIT-1 --zone PLANT --kind bait-station --installed-on 2026-08-03
reefly pest inspect BAIT-1 --keeper ANA --result catch --on 2026-08-04 --catch-count 2 --pest RAT
reefly pest sighting-report --zone PLANT --keeper ANA --description "droppings by the sump" --severity high --pest RAT --on 2026-08-03
reefly pest treat --zone PLANT --keeper ANA --method baiting --on 2026-08-04 --sighting 1
reefly pest due
reefly pest report
reefly waste stream-create CARD --name "Cardboard and paper" --category recycling --contamination-limit-percent 10
reefly waste contractor-create CITY --name "City Waste Co"
reefly waste bin-create BIN-CARD --stream CARD --location "back dock" --capacity-kg 500 --installed-on 2026-08-03
reefly waste collect BIN-CARD --contractor CITY --keeper ANA --weight-kg 300 --on 2026-08-05 --contamination-percent 3 --cost-cents 4500
reefly waste goal-set --month 2026-08 --diversion-target-percent 60 --keeper ANA
reefly waste due
reefly waste report
reefly lab analyte-create GLU --name Glucose --unit mmol/L --sample-kind blood
reefly lab range-set --analyte GLU --species CLOWN --low 2 --high 5 --critical-low 1 --critical-high 9
reefly lab order-create ORD-1 --specimen CLOWNS-1 --keeper ANA --reason "off feed" --priority urgent
reefly lab sample-add SMP-1 --order ORD-1 --analyte GLU --keeper ANA --volume-ml 0.5
reefly lab sample-receive SMP-1 --keeper BEN
reefly lab sample-start SMP-1 --keeper BEN
reefly lab result-report SMP-1 --value 0.8 --keeper BEN
reefly lab results --unacknowledged-critical
reefly lab result-ack 1 --keeper ANA
reefly lab due
reefly lab report
reefly diveplan cylinder-create CYL-1 --size-litres 12 --last-visual-on 2026-06-01 --last-hydro-on 2025-06-01
reefly diveplan plan-create DIVE-1 --tank REEF-1 --purpose cleaning --on 2026-08-10 --start-time 10:00
reefly diveplan team-add DIVE-1 --keeper ANA --role diver
reefly diveplan team-add DIVE-1 --keeper BEN --role buddy
reefly diveplan team-add DIVE-1 --keeper DAN --role supervisor
reefly diveplan check DIVE-1 --item buddy-check --keeper DAN
reefly diveplan cylinder-assign DIVE-1 --cylinder CYL-1 --keeper ANA --start-bar 220
reefly diveplan approve DIVE-1 --keeper EVE
reefly diveplan enter DIVE-1
reefly diveplan cylinder-end DIVE-1 --keeper ANA --end-bar 90
reefly diveplan complete DIVE-1 --duration-minutes 40 --findings "glass scrubbed"
reefly diveplan due
reefly diveplan report
reefly enrichment approve PUZZLE-1 --species CLOWN --keeper ANA
reefly enrichment plan-create PLAN-1 --tank REEF-1 --name "Reef rotation" --variety-window-days 7 --min-kinds 3
reefly enrichment schedule PLAN-1 --item PUZZLE-1 --keeper ANA --on 2026-08-03
reefly enrichment complete 1 --keeper ANA --engagement 4
reefly enrichment care PUZZLE-1 --kind cleaning --keeper BEN
reefly enrichment item-states
reefly enrichment due
reefly enrichment report
reefly habitat create ROCK-1 --tank REEF-1 --name "Main rockwork" --kind rockwork --material "live rock" --footprint-m2 12.5 --coverage-percent 40
reefly habitat install ROCK-1 --keeper ANA
reefly habitat inspect ROCK-1 --keeper ANA --cover-percent 80 --algae-percent 20 --stability-score 4.5 --condition-score 4
reefly habitat work-schedule ROCK-1 --kind repair --keeper ANA --on 2026-08-25
reefly habitat work-complete 1 --keeper BEN --on 2026-08-25
reefly habitat list --tank REEF-1
reefly habitat due
reefly habitat report
reefly education programme-create REEF-SCHOOL --name "Reef explorers" --audience school --age-min 7 --age-max 11 --capacity 30 --duration-minutes 60 --fee-cents 500
reefly education session-schedule REEF-SCHOOL --exhibit REEF --tank REEF-1 --on 2026-08-10 --start-time 10:00 --educator ANA --safeguarding-lead BEN
reefly education book 1 --group "Elm School" --children 16 --adults 2 --youngest-age 8 --oldest-age 10
reefly education session-check-in 1 --on 2026-08-10
reefly education booking-check-in 1
reefly education booking-attend 1 --attended-children 15 --attended-adults 2
reefly education session-complete 1 --on 2026-08-10
reefly education feedback 1 --score 5
reefly education due
reefly education report
reefly feedback create FB-1 --channel email --category cleanliness --rating 2 --summary "dirty glass" --visit-on 2026-08-09 --exhibit REEF
reefly feedback assign FB-1 --keeper ANA
reefly feedback triage FB-1
reefly feedback start FB-1
reefly feedback respond FB-1 --keeper ANA --kind apology --body "sorry, cleaning now"
reefly feedback compensate FB-1 --kind voucher --amount-cents 2500
reefly feedback resolve FB-1 --resolution-note "deep cleaned"
reefly feedback close FB-1
reefly feedback due
reefly feedback report
reefly hire space-create REEF-GAL --name "Reef Gallery" --kind gallery --standing-capacity 200 --seated-capacity 120 --hourly-rate-cents 12000 --exhibit REEF --after-hours
reefly hire create HIRE-1 --space REEF-GAL --client "Acme Ltd" --client-kind corporate --event-on 2026-10-20 --start-time 19:00 --end-time 22:00 --guests 100
reefly hire hold HIRE-1
reefly hire addon HIRE-1 --kind catering --quantity 100 --unit-cents 2500
reefly hire duty-manager HIRE-1 --keeper BEN
reefly hire pay HIRE-1 --kind deposit --amount-cents 71500
reefly hire confirm HIRE-1
reefly hire pay HIRE-1 --kind balance --amount-cents 214500
reefly hire complete HIRE-1 --actual-guests 112
reefly hire due
reefly hire report
reefly media create MED-1 --outlet "Ocean Films" --kind documentary --purpose "reef restoration segment" --shoot-on 2026-09-15 --start-time 10:00 --end-time 13:00 --crew-size 4 --exhibit REEF --insurance-reference PL-100 --insurance-expiry-on 2027-01-01
reefly media review MED-1 --reviewer BEN
reefly media escort MED-1 --keeper ANA
reefly media approve MED-1
reefly media pay MED-1 --amount-cents 25000
reefly media schedule MED-1
reefly media complete MED-1 --on 2026-09-15
reefly media footage MED-1 --on 2026-09-20
reefly media due
reefly media report
reefly policy create PL-2026 --insurer "Harbour Mutual" --kind public-liability --policy-number HM-1001 --coverage-limit 1000000.00 --deductible 5000.00 --premium 24000.00 --installments 4 --starts-on 2026-01-01 --ends-on 2026-12-31
reefly policy pay-premium PL-2026 --seq 1 --amount 6000.00
reefly claim create CLM-1 --policy PL-2026 --loss-kind visitor-injury --occurred-on 2026-03-10 --description "Visitor slipped by the ray pool" --claimed 20000.00
reefly claim review CLM-1
reefly claim approve CLM-1 --approved-by MAX
reefly claim pay CLM-1 --amount 15000.00
reefly policy due
reefly policy report
reefly grant create GR-1 --funder "Ocean Trust" --title "Reef genetics" --purpose research --requested 120000.00 --lead ANA
reefly grant award GR-1 --awarded 100000.00 --starts-on 2026-02-01 --ends-on 2027-01-31 --tranches 2 --match-percent 10
reefly grant activate GR-1 --on 2026-02-01
reefly grant milestone GR-1 --milestone MS-1 --title "Baseline survey" --due-on 2026-07-01
reefly grant gate GR-1 --seq 2 --milestone MS-1
reefly grant receive GR-1 --seq 1 --amount 50000.00
reefly grant expense GR-1 --category lab --amount 40000.00 --description sequencing --match-amount 5000.00
reefly grant due
reefly grant report
reefly rescue report-case RC-1 --kind sea-turtle --found-on 2026-03-01 --location "North beach" --condition poor --cause entanglement
reefly rescue admit RC-1 --tank HOLD-1 --lead ANA --permit-reference PERMIT-9
reefly rescue assess RC-1 --assessor ANA --body-condition 5 --mobility 5 --feeding 5 --behaviour 5
reefly rescue release-ready RC-1 --approved-by MAX
reefly rescue release RC-1 --site "North beach" --tag TAG-77
reefly rescue due
reefly rescue report
reefly partner create PS-1 --partner-name "Harbour University" --partner-kind university --agreement-kind research --title "Joint reef research" --our-contact ANA --their-contact "Dr. Lee"
reefly partner activate PS-1 --starts-on 2026-02-01 --ends-on 2028-01-31 --signed-by MAX
reefly partner obligation PS-1 --obligation OB-1 --title "Deliver samples" --owner us --due-on 2026-06-01
reefly partner contribution PS-1 --contribution CT-1 --kind cash --pledged 50000.00 --due-on 2026-06-01
reefly partner due
reefly partner report
reefly experience create PENGUIN --name "Penguin Encounter" --kind animal-encounter --capacity 4 --price 50.00 --min-age 6 --guests-per-keeper 2
reefly experience session PENGUIN --session SES-1 --date 2026-02-01 --start-time 10:00 --exhibit REEF
reefly experience book SES-1 --booking BK-1 --guest-name Sam --party-size 2 --youngest-age 10
reefly experience waiver BK-1
reefly experience assign-keeper SES-1 --keeper ANA --lead
reefly experience confirm BK-1
reefly experience due
reefly experience report
reefly access equipment WC-1 --kind wheelchair --name "Wheelchair 1" --deposit 50.00 --exhibit REEF
reefly access loan WC-1 --loan LN-1 --guest-name Sam
reefly access return LN-1
reefly access quiet Q-1 --title "Sensory-friendly hour" --date 2026-02-02 --start-time 09:00 --exhibit REEF
reefly access assistance AS-1 --guest-name Jo --kind mobility --needed-on 2026-02-02 --description "Escort to gallery"
reefly access assign AS-1 --keeper EVE
reefly access due
reefly access report
reefly welfare profile-create CLOWN-W --name "Clownfish welfare" --species CLOWN --weights appetite=2
reefly welfare indicator-assess WA-1 --profile CLOWN-W --assessor ANA --specimen CLOWNS-1 --body-condition 4 --behaviour 4 --appetite 4 --social-interaction 4 --environment-use 4
reefly welfare plan-list --overdue
reefly welfare due
reefly welfare report
reefly mortality unreviewed
reefly mortality open MR-1 --mortality-id 1 --reviewer EVE
reefly mortality triage MR-1
reefly mortality due
reefly mortality clusters
reefly mortality report
reefly doctor
reefly digest today
reefly digest week --days 7
reefly health
```

## Conventions

- Global options come first: `--db`, `--actor`, `--json`.
- Mutations require an actor (`--actor` or `$REEFLY_ACTOR`) for the
  audit trail. The database file is created with `0600` permissions.
- A tank with a nitrogen-cycle case (`tank cycle start`) refuses
  stocking until the cycle evaluates `cycled` from its recorded
  water tests, unless a senior-keeper/manager overrides with
  `--cycle-override-by`/`--cycle-override-reason` (recorded).
  Tanks without a cycle case are unaffected.
- Keeper PINs are opt-in: once a keeper enrols (`keeper set-pin`,
  new PIN in `$REEFLY_NEW_PIN`), actions gated on that keeper require
  the PIN in `$REEFLY_PIN` -- PINs are environment variables only,
  never arguments. Keepers without a PIN are unaffected. Five wrong
  PINs lock the credential for 15 minutes; a manager can reset or
  clear it (`keeper clear-pin --manager CODE`). PIN hashes are
  excluded from export/import; see `SECURITY.md`.
- Money is integer USD cents internally; amounts are entered as
  decimals (`12.50`).
- Exit codes: `0` answered, `1` negative answer (not found / failed
  check), `2` unusable input. Errors carry stable machine-readable
  codes, e.g. `error [tank_occupied]: ...`.
- Schema migrations are append-only; old databases upgrade in place.
- A forced import that wipes a non-empty database first writes a
  verified pre-import backup beside it (`<db>.pre-import-<time>.bak`
  with manifest) and reports its path.

## Upgrading

Schema migrations are append-only and run automatically when a
database is opened, so upgrading is: install the new version,
then run any command against the existing database. Take a
backup first (`reefly backup create`) -- migrations never
rewrite history, but a backup is cheaper than regret. Export
files carry a format version and import refuses a newer format
than it understands; keeper PINs never travel in an export and
are re-enrolled after import.

## Troubleshooting

- `error [actor_required]`: mutating commands need `--actor` or
  `REEFLY_ACTOR`; the audit log always names who changed what.
- `error [database_permissions]`: the database file (and its
  `-wal`/`-shm` sidecars) must be mode 0600; Reefly refuses to
  open a world-readable database rather than quietly fixing it.
  `chmod 600` the file, or run `reefly doctor` for a full check.
- Exit code 1 is a negative answer (not found, failed check),
  not a crash; exit code 2 is unusable input. Add `--json` for
  machine-readable output including the stable error code.
- A locked database means another Reefly process is writing;
  mutations serialise with `BEGIN IMMEDIATE`, so retry once the
  other command finishes.

## Development

```bash
pip install ".[dev]"
ruff check src tests
ruff format src tests
mypy src
python -m pytest -q --cov=src/reefly --cov-fail-under=90
```

See `docs/ARCHITECTURE.md` for the module map and design rules, and
`CHANGELOG.md` for release history.

## License

MIT, Copyright (c) 2022 Marwan Othman.
