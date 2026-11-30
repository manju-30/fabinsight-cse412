-- ============================================================================
-- FabInsight — Phase 2: ER-to-Relational Schema (PostgreSQL)
-- CSE 412, Group: Manjunadha Reddy Konda, Jacob Northcote, Kieran Lynch
--
-- Translates the 9-entity ER diagram from the Phase 1 proposal into
-- PostgreSQL DDL. Mapping rules used:
--   - Strong entities  -> their own table, PK = the entity's key.
--   - ISA/specialization (disjoint, total) -> FK-as-PK pattern: each
--     subclass table's PK is also a FK back to its superclass table, so a
--     component's "type" is whichever subtype table it has a row in.
--   - Weak entities -> owner's key is embedded as a NOT NULL FK, and the
--     weak entity's partial key is combined with it in a UNIQUE constraint
--     (the true composite key from the ER diagram); a surrogate BIGSERIAL
--     is added only so other tables don't need a wide composite FK.
--   - M:N relationship (Routes) -> its own associative table carrying the
--     relationship attribute (step_number).
-- ============================================================================

DROP TABLE IF EXISTS run_log CASCADE;
DROP TABLE IF EXISTS transducer_reading CASCADE;
DROP TABLE IF EXISTS process_unit_state CASCADE;
DROP TABLE IF EXISTS routes CASCADE;
DROP TABLE IF EXISTS machine CASCADE;
DROP TABLE IF EXISTS station CASCADE;
DROP TABLE IF EXISTS transducer CASCADE;
DROP TABLE IF EXISTS process_unit CASCADE;
DROP TABLE IF EXISTS component CASCADE;
DROP TABLE IF EXISTS experiment CASCADE;

-- ----------------------------------------------------------------------------
-- Experiment (strong entity)
-- One row per simulated demand-profile run (folder e.g. 0-6-0-235).
-- Pa/Pb/Tw and total_steps are genuinely small non-negative counts, so
-- INTEGER is the correct (and sufficient) PostgreSQL type here -- unlike the
-- timing columns below, these can never need fractional or infinite values.
-- ----------------------------------------------------------------------------
CREATE TABLE experiment (
    experiment_id   SERIAL PRIMARY KEY,
    folder_name     TEXT    NOT NULL UNIQUE,
    demand_pa       INTEGER NOT NULL CHECK (demand_pa >= 0),
    demand_pb       INTEGER NOT NULL CHECK (demand_pb >= 0),
    demand_tw       INTEGER NOT NULL CHECK (demand_tw >= 0),
    total_steps     INTEGER NOT NULL CHECK (total_steps > 0),
    has_runlog      BOOLEAN NOT NULL DEFAULT FALSE
);

-- ----------------------------------------------------------------------------
-- Component (strong entity, superclass of the Component ISA hierarchy)
-- Generalizes every model component: machines, coordinator stations, and
-- transducers. component_code is the literal CSV file prefix (a1, ab1, tr, ...).
-- ----------------------------------------------------------------------------
CREATE TABLE component (
    component_id    SERIAL PRIMARY KEY,
    component_code  TEXT NOT NULL UNIQUE,
    display_name    TEXT NOT NULL,
    segment         TEXT CHECK (segment IN ('Diffusion', 'Implantation', 'Lithography')),
    stage           SMALLINT CHECK (stage IN (1, 2))
);

-- ----------------------------------------------------------------------------
-- ProcessUnit : ISA Component (disjoint, total with Transducer)
-- Components that process/queue wafer lots; superclass of Machine/Station.
-- ----------------------------------------------------------------------------
CREATE TABLE process_unit (
    component_id    INTEGER PRIMARY KEY REFERENCES component(component_id) ON DELETE CASCADE
);

-- ----------------------------------------------------------------------------
-- Transducer : ISA Component (disjoint, total with ProcessUnit)
-- Data-collection components (tr, trd, tri, trl); no effect on simulated
-- behavior, read-only instrumentation.
-- ----------------------------------------------------------------------------
CREATE TABLE transducer (
    component_id     INTEGER PRIMARY KEY REFERENCES component(component_id) ON DELETE CASCADE,
    transducer_type  TEXT NOT NULL CHECK (transducer_type IN ('tr', 'trd', 'tri', 'trl'))
);

-- ----------------------------------------------------------------------------
-- Machine : ISA ProcessUnit (disjoint, total with Station)
-- A-G machines performing load/process/unload/transport phases.
-- ----------------------------------------------------------------------------
CREATE TABLE machine (
    component_id    INTEGER PRIMARY KEY REFERENCES process_unit(component_id) ON DELETE CASCADE,
    machine_letter  CHAR(1) NOT NULL CHECK (machine_letter IN ('A','B','C','D','E','F','G'))
);

-- ----------------------------------------------------------------------------
-- Station : ISA ProcessUnit (disjoint, total with Machine)
-- Coordinator stations (AB, CD, EE) that route wafer lots to machines.
-- ----------------------------------------------------------------------------
CREATE TABLE station (
    component_id    INTEGER PRIMARY KEY REFERENCES process_unit(component_id) ON DELETE CASCADE,
    station_group   TEXT NOT NULL CHECK (station_group IN ('AB','CD','EE'))
);

-- ----------------------------------------------------------------------------
-- Routes : M:N relationship between Station and Machine
-- Attribute: step_number (which of steps 1-6 the routing covers).
-- A station like AB feeds two machines (A and B); in the cascade model a
-- machine can be fed by more than one station across stages, hence M:N.
-- ----------------------------------------------------------------------------
CREATE TABLE routes (
    station_id   INTEGER  NOT NULL REFERENCES station(component_id) ON DELETE CASCADE,
    machine_id   INTEGER  NOT NULL REFERENCES machine(component_id) ON DELETE CASCADE,
    step_number  SMALLINT NOT NULL CHECK (step_number BETWEEN 1 AND 6),
    PRIMARY KEY (station_id, machine_id, step_number)
);

-- ----------------------------------------------------------------------------
-- ProcessUnitState : weak entity owned by ProcessUnit ("Has State", 1:N,
-- identifying) and dependent on Experiment ("During", N:1).
-- Composite/natural key = (component_id, experiment_id, time_step); a
-- surrogate state_id is added only for convenient referencing elsewhere.
--
-- sigma/t_last/t_next are DOUBLE PRECISION (not INTEGER) on purpose: the raw
-- simulation output legitimately contains the value "Infinity" for an idle
-- unit's next-event time, which only a floating-point type can store --
-- INTEGER would reject those rows outright. Same reasoning applies to every
-- *_time column below (fractional simulation-clock values).
-- ----------------------------------------------------------------------------
CREATE TABLE process_unit_state (
    state_id           BIGSERIAL PRIMARY KEY,
    component_id       INTEGER NOT NULL REFERENCES process_unit(component_id) ON DELETE CASCADE,
    experiment_id      INTEGER NOT NULL REFERENCES experiment(experiment_id) ON DELETE CASCADE,
    time_step          INTEGER NOT NULL CHECK (time_step >= 0),
    phase              TEXT,
    sigma              DOUBLE PRECISION,
    t_last             DOUBLE PRECISION,
    t_next             DOUBLE PRECISION,
    load_time          DOUBLE PRECISION,
    unload_time        DOUBLE PRECISION,
    transport_time     DOUBLE PRECISION,
    processing_time_1  DOUBLE PRECISION,
    processing_time_2  DOUBLE PRECISION,
    queue_count_1      INTEGER,
    queue_count_2      INTEGER,
    UNIQUE (component_id, experiment_id, time_step)
);

CREATE INDEX idx_pus_component_exp ON process_unit_state (component_id, experiment_id);
CREATE INDEX idx_pus_phase ON process_unit_state (phase);

-- ----------------------------------------------------------------------------
-- TransducerReading : weak entity owned by Transducer ("Has Reading", 1:N,
-- identifying) and dependent on Experiment ("During", N:1).
-- "About" (N:1, optional) identifies which Machine/Station a reading
-- measures; the whole-fab 'tr' transducer's rows have no single target, so
-- about_component_id is nullable.
--
-- The wide transducer CSVs (trd1, trd2, tri1, tri2, trl1, trl2) report
-- several named sub-metrics per row (e.g. one column set for machine A, a
-- different set for machine B, in the same CSV row). Each sub-metric is
-- unpivoted into its own TransducerReading row during ETL so "About" stays
-- a simple N:1 foreign key instead of repeating groups of columns.
--
-- turnaround/throughput are loaded from the CSVs' compute_TA_*/compute_Thru_*
-- columns rather than their TurnAround*/Thruput* columns: inspecting the raw
-- data showed the latter are DEVS output-port values that only appear once,
-- on the single row where that port fires (and are wrapped in literal
-- "{ value}" braces), while compute_TA_*/compute_Thru_* hold the same metric
-- as a continuously updated running value on every row -- which is what a
-- "trend over time" or "average across the run" query actually needs.
-- arrived_lot/solved_lot are similarly raw: their source columns (ariv*,
-- solved*) hold the arriving/completed lot's tag (e.g. "Pb0"), not a count,
-- so they're stored as TEXT rather than coerced into a misleading INTEGER.
-- ----------------------------------------------------------------------------
CREATE TABLE transducer_reading (
    reading_id         BIGSERIAL PRIMARY KEY,
    component_id       INTEGER NOT NULL REFERENCES transducer(component_id) ON DELETE CASCADE,
    experiment_id      INTEGER NOT NULL REFERENCES experiment(experiment_id) ON DELETE CASCADE,
    time_step          INTEGER NOT NULL CHECK (time_step >= 0),
    about_component_id INTEGER REFERENCES component(component_id),
    about_label        TEXT NOT NULL,
    phase              TEXT,
    sigma              DOUBLE PRECISION,
    t_last             DOUBLE PRECISION,
    t_next             DOUBLE PRECISION,
    arrived_lot        TEXT,
    solved_lot         TEXT,
    turnaround         DOUBLE PRECISION,
    throughput         DOUBLE PRECISION,
    unprocessed_jobs   INTEGER,
    demand_pa          INTEGER,
    demand_pb          INTEGER,
    demand_tw          INTEGER,
    clock              DOUBLE PRECISION,
    UNIQUE (component_id, experiment_id, time_step, about_label)
);

CREATE INDEX idx_tr_component_exp ON transducer_reading (component_id, experiment_id);
CREATE INDEX idx_tr_about ON transducer_reading (about_component_id);

-- ----------------------------------------------------------------------------
-- RunLog : weak entity owned by Experiment ("Logs", 1:N, identifying).
-- Summary statistics parsed from each experiment's log.txt (only the
-- experiments whose dataset folder actually included a log.txt have rows
-- here -- 5 of the 18 provided experiments).
-- ----------------------------------------------------------------------------
CREATE TABLE run_log (
    log_id          BIGSERIAL PRIMARY KEY,
    experiment_id   INTEGER NOT NULL REFERENCES experiment(experiment_id) ON DELETE CASCADE,
    log_seq         INTEGER NOT NULL CHECK (log_seq >= 0),
    section         TEXT NOT NULL,
    component_label TEXT,
    arrived_jobs    INTEGER,
    solved_jobs     INTEGER,
    avg_turnaround  DOUBLE PRECISION,
    throughput      DOUBLE PRECISION,
    UNIQUE (experiment_id, log_seq)
);

CREATE INDEX idx_runlog_experiment ON run_log (experiment_id);
