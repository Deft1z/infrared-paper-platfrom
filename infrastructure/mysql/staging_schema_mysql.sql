-- Permissive candidate storage. This database is not a published scientific dataset.
CREATE DATABASE IF NOT EXISTS infrared_staging
  CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE infrared_staging;

CREATE TABLE IF NOT EXISTS extraction_run (
  Run_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  Run_Key CHAR(64) NOT NULL COMMENT 'Deterministic content identity for idempotent import',
  Paper_ID VARCHAR(64) NOT NULL,
  Pipeline_Version VARCHAR(64) NOT NULL,
  Contract_Version VARCHAR(64) NOT NULL,
  Prompt_Version VARCHAR(64),
  Model_Name VARCHAR(255),
  Run_Status VARCHAR(32) NOT NULL,
  Source_Run_Dir TEXT NOT NULL,
  Started_At DATETIME,
  Finished_At DATETIME,
  Imported_At DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (Run_ID),
  UNIQUE KEY uq_staging_run_key (Run_Key),
  KEY idx_staging_run_paper (Paper_ID),
  CONSTRAINT chk_staging_run_status CHECK
    (Run_Status IN ('candidate', 'needs_review', 'ready_for_publish', 'published', 'rejected'))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS candidate_entity (
  Entity_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  Run_ID BIGINT UNSIGNED NOT NULL,
  Entity_Type VARCHAR(16) NOT NULL,
  Temporary_ID VARCHAR(64) NOT NULL,
  Aliases_JSON JSON NOT NULL,
  Description TEXT NOT NULL,
  Entity_Status VARCHAR(32) NOT NULL,
  Object_Type VARCHAR(40) NOT NULL DEFAULT 'other',
  Inclusion_Status VARCHAR(24) NOT NULL DEFAULT 'unresolved',
  Source_State VARCHAR(32) NOT NULL DEFAULT 'uncertain',
  Source_State_Reason TEXT,
  Source_State_Evidence_JSON JSON,
  Linked_Entity_ID BIGINT UNSIGNED,
  Link_Status VARCHAR(32),
  PRIMARY KEY (Entity_ID),
  UNIQUE KEY uq_staging_entity (Run_ID, Temporary_ID),
  CONSTRAINT fk_staging_entity_run FOREIGN KEY (Run_ID)
    REFERENCES extraction_run (Run_ID) ON DELETE CASCADE,
  CONSTRAINT fk_staging_entity_link FOREIGN KEY (Linked_Entity_ID)
    REFERENCES candidate_entity (Entity_ID) ON DELETE SET NULL,
  CONSTRAINT chk_staging_entity_type CHECK (Entity_Type IN ('sample', 'device')),
  CONSTRAINT chk_staging_entity_object_type CHECK
    ((Entity_Type = 'sample' AND Object_Type IN ('material_sample', 'epitaxial_layer', 'substrate', 'buffer_layer', 'comparison_object', 'simulation_object', 'other')) OR
     (Entity_Type = 'device' AND Object_Type IN ('detector', 'detector_array', 'test_diode', 'tunnel_test_structure', 'tunnel_contact', 'comparison_object', 'simulation_object', 'other'))),
  CONSTRAINT chk_staging_entity_inclusion CHECK
    (Inclusion_Status IN ('include', 'context_only', 'exclude', 'unresolved')),
  CONSTRAINT chk_staging_entity_source_state CHECK
    (Source_State IN ('original_experiment', 'review_background', 'cited_literature', 'simulation', 'design_target', 'uncertain'))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS candidate_record (
  Candidate_Record_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  Run_ID BIGINT UNSIGNED NOT NULL,
  Entity_ID BIGINT UNSIGNED NOT NULL,
  Source_Task_ID VARCHAR(64) NOT NULL,
  Source_Record_Temp_ID VARCHAR(64) NOT NULL,
  Target_Domain VARCHAR(16) NOT NULL,
  Target_Table VARCHAR(128) NOT NULL,
  Record_Status VARCHAR(40) NOT NULL,
  Eligibility_Status VARCHAR(40) NOT NULL,
  Publication_Ready TINYINT(1) NOT NULL DEFAULT 0,
  Publication_Gate_Status VARCHAR(24) NOT NULL DEFAULT 'not_run',
  Source_Scope VARCHAR(32) NOT NULL,
  Paper_Map_Source_State VARCHAR(32) NOT NULL,
  Source_State VARCHAR(32) NOT NULL,
  Source_State_Reason TEXT,
  Publication_Blocked TINYINT(1) NOT NULL DEFAULT 1,
  Cross_Task_FK_Status VARCHAR(24) NOT NULL DEFAULT 'unverified',
  Cross_Task_FK_Issues_JSON JSON,
  Missing_Core_Fields_JSON JSON NOT NULL,
  Conflict_Fields_JSON JSON NOT NULL,
  PRIMARY KEY (Candidate_Record_ID),
  UNIQUE KEY uq_staging_record (Run_ID, Source_Task_ID, Source_Record_Temp_ID),
  KEY idx_staging_record_target (Target_Domain, Target_Table),
  CONSTRAINT fk_staging_record_run FOREIGN KEY (Run_ID)
    REFERENCES extraction_run (Run_ID) ON DELETE CASCADE,
  CONSTRAINT fk_staging_record_entity FOREIGN KEY (Entity_ID)
    REFERENCES candidate_entity (Entity_ID) ON DELETE CASCADE,
  CONSTRAINT chk_staging_record_domain CHECK (Target_Domain IN ('material', 'device')),
  CONSTRAINT chk_staging_record_ready CHECK (Publication_Ready IN (0, 1)),
  CONSTRAINT chk_staging_publication_gate_status CHECK
    (Publication_Gate_Status IN ('not_run', 'blocked', 'ready')),
  CONSTRAINT chk_staging_source_state CHECK
    (Source_State IN ('original_experiment', 'review_background', 'cited_literature', 'simulation', 'design_target', 'uncertain')),
  CONSTRAINT chk_staging_paper_map_source_state CHECK
    (Paper_Map_Source_State IN ('original_experiment', 'review_background', 'cited_literature', 'simulation', 'design_target', 'uncertain')),
  CONSTRAINT chk_staging_cross_task_fk_status CHECK
    (Cross_Task_FK_Status IN ('verified', 'needs_review', 'unverified')),
  CONSTRAINT chk_staging_publication_blocked CHECK (Publication_Blocked IN (0, 1)),
  CONSTRAINT chk_staging_source_publish_gate CHECK
    (Publication_Ready = 0 OR (Publication_Blocked = 0 AND Source_State = 'original_experiment'))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS candidate_field (
  Candidate_Field_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  Candidate_Record_ID BIGINT UNSIGNED NOT NULL,
  Field_Name VARCHAR(255) NOT NULL,
  Qualified_Field_Name VARCHAR(512) NOT NULL,
  Field_Status VARCHAR(32) NOT NULL,
  Raw_Value TEXT,
  Raw_Unit VARCHAR(128),
  Normalized_Value_JSON JSON,
  Normalized_Unit VARCHAR(128),
  Confidence DOUBLE,
  Missing_Reason TEXT,
  Normalization_Note TEXT,
  Source_State VARCHAR(32) NOT NULL DEFAULT 'uncertain',
  Source_State_Reason TEXT,
  Source_Row_ID VARCHAR(128),
  PRIMARY KEY (Candidate_Field_ID),
  UNIQUE KEY uq_staging_field (Candidate_Record_ID, Field_Name),
  CONSTRAINT fk_staging_field_record FOREIGN KEY (Candidate_Record_ID)
    REFERENCES candidate_record (Candidate_Record_ID) ON DELETE CASCADE,
  CONSTRAINT chk_staging_field_confidence CHECK
    (Confidence IS NULL OR (Confidence >= 0 AND Confidence <= 1)),
  CONSTRAINT chk_staging_field_source_state CHECK
    (Source_State IN ('original_experiment', 'review_background', 'cited_literature', 'simulation', 'design_target', 'uncertain'))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS candidate_evidence (
  Candidate_Evidence_ID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  Candidate_Record_ID BIGINT UNSIGNED NOT NULL,
  Candidate_Field_ID BIGINT UNSIGNED,
  Evidence_ID VARCHAR(64) NOT NULL,
  Evidence_Role VARCHAR(24) NOT NULL,
  PRIMARY KEY (Candidate_Evidence_ID),
  KEY idx_staging_evidence_id (Evidence_ID),
  CONSTRAINT fk_staging_evidence_record FOREIGN KEY (Candidate_Record_ID)
    REFERENCES candidate_record (Candidate_Record_ID) ON DELETE CASCADE,
  CONSTRAINT fk_staging_evidence_field FOREIGN KEY (Candidate_Field_ID)
    REFERENCES candidate_field (Candidate_Field_ID) ON DELETE CASCADE,
  CONSTRAINT chk_staging_evidence_role CHECK
    (Evidence_Role IN ('applicability', 'primary', 'supporting', 'contradicting', 'context'))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS candidate_numeric_evidence (
  Candidate_Field_ID BIGINT UNSIGNED NOT NULL,
  Scalar_Method VARCHAR(32) NOT NULL,
  Value_Qualifier VARCHAR(32) NOT NULL,
  Lower_Value DOUBLE,
  Upper_Value DOUBLE,
  Uncertainty_Minus DOUBLE,
  Uncertainty_Plus DOUBLE,
  Representative_Value DOUBLE,
  Reported_Statistic_JSON JSON,
  PRIMARY KEY (Candidate_Field_ID),
  CONSTRAINT fk_numeric_evidence_field FOREIGN KEY (Candidate_Field_ID)
    REFERENCES candidate_field (Candidate_Field_ID) ON DELETE CASCADE
) ENGINE=InnoDB;
