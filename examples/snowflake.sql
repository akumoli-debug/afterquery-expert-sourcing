-- AFTERQUERY ACADEMIC EXPERT SOURCING — ILLUSTRATIVE SNOWFLAKE SCHEMA
-- Design only. This file has not been executed. MCP remains a placeholder.
-- Snowflake represents the expert database; it is not a configured CRM UI.
-- IDs and relationships below require application validation and deduplication.
-- No credentials, connection commands, or live account names are included.

CREATE DATABASE IF NOT EXISTS AFTERQUERY_EXAMPLE;
CREATE SCHEMA IF NOT EXISTS AFTERQUERY_EXAMPLE.ACADEMIC_EXPERTS;

CREATE TABLE IF NOT EXISTS AFTERQUERY_EXAMPLE.ACADEMIC_EXPERTS.EXPERTS (
    expert_id VARCHAR NOT NULL,
    full_name VARCHAR,
    author_identifiers VARIANT,
    identity_status VARCHAR,
    identity_evidence VARIANT,
    current_affiliation VARIANT,
    institution_domain VARIANT,
    historical_affiliations VARIANT,
    research_domains VARIANT,
    research_methods VARIANT,
    professional_contact VARIANT,
    clay_enrichment VARIANT,
    public_openness_signal VARIANT,
    automation_gate VARIANT,
    uncertainties VARIANT,
    research_review_status VARCHAR,
    last_researched_at TIMESTAMP_TZ
);

-- paper_id groups versions; paper_version identifies the exact evidence used.
-- Source identifiers can link a preprint to a later publication when verified.
CREATE TABLE IF NOT EXISTS AFTERQUERY_EXAMPLE.ACADEMIC_EXPERTS.PAPERS (
    paper_id VARCHAR NOT NULL,
    paper_version VARCHAR NOT NULL,
    source_identifiers VARIANT,
    title VARCHAR,
    source_url VARCHAR,
    publication_or_preprint_date DATE,
    paper_type VARCHAR,
    evidence_scope VARCHAR,
    checked_at TIMESTAMP_TZ
);

-- Many-to-many association: evidence about one person's connection to one paper.
CREATE TABLE IF NOT EXISTS AFTERQUERY_EXAMPLE.ACADEMIC_EXPERTS.EXPERT_PAPER_EVIDENCE (
    expert_id VARCHAR NOT NULL,
    paper_id VARCHAR NOT NULL,
    paper_version VARCHAR NOT NULL,
    authorship_evidence VARIANT,
    supported_expertise VARIANT,
    documented_individual_contribution VARCHAR,
    target_expertise_brief VARCHAR,
    alignment_explanation VARCHAR,
    uncertainties VARIANT,
    checked_at TIMESTAMP_TZ
);

-- Keep human-managed recruiting state separate from automated public research.
-- Structured interest/availability retain status, source evidence and dates,
-- project context, conditions, and stated capacity. Unknowns remain unknown.
CREATE TABLE IF NOT EXISTS AFTERQUERY_EXAMPLE.ACADEMIC_EXPERTS.RECRUITING_STATE (
    expert_id VARCHAR NOT NULL,
    recruiter_owner VARCHAR,
    review_stage VARCHAR,
    recruiter_notes VARCHAR,
    outreach_history VARIANT,
    opt_out_or_suppression BOOLEAN,
    human_review_decision VARCHAR,
    availability VARIANT,
    afterquery_interest VARIANT,
    updated_at TIMESTAMP_TZ
);

-- Unknown opt-out status stays NULL; it does not imply permission to contact.
-- Research updates must not replace RECRUITING_STATE records.
-- Contact handoff requires validated Clay-enrichment evidence; connections are
-- placeholders. A completed_mock fixture is never real contact verification.
-- Consulting disclosures and collaboration history do not set confirmed
-- AfterQuery interest or capacity. Supplied direct evidence can support a
-- proposed recruiting-state change for human review, never an automatic write.
-- src/afterquery_sourcing/research_guardrails.py provides an offline local checkpoint prototype.
-- Production adapters must enforce its alias, evidence, review and budget rules
-- against shared production state; this schema does not enable those adapters.
