-- Business question: for each review decision, what plain-English explanation and next step
-- can a reviewer be shown, and can that text be trusted?
--
-- Creates the table written by src/llm/explainer.py: one row per review decision (payments
-- that share a possible order, as in sql/08). It sits beside the matcher's tables and never
-- changes them: the model only writes text, it does not match or change amounts.
-- The model is asked only about a stratified sample of decisions (in_sample); all others
-- show the template explanation (source = template, guardrail_result = not_in_sample).
-- Dropped and recreated on every run. Standard SQL types only (portable to PostgreSQL).

DROP TABLE IF EXISTS ai_explanations;
CREATE TABLE ai_explanations (
    decision_id        VARCHAR(30)    NOT NULL,  -- smallest settlement id in the decision
    settlement_ids     VARCHAR(400)   NOT NULL,  -- the payments in the decision
    review_reasons     VARCHAR(100)   NOT NULL,  -- their sub_reason values from review_queue
    evidence           VARCHAR        NOT NULL,  -- the JSON evidence packet the model was given
    rule_action        VARCHAR(30)    NOT NULL,  -- the action the review reason implies (fixed rule)
    first_rule_action  VARCHAR(30)    NOT NULL,  -- the same rule before it was refined (for before/after agreement)
    model_explanation  VARCHAR,                  -- the model's text, kept even if rejected
    model_action       VARCHAR(30),              -- the model's suggested action
    model_claims       VARCHAR(100),             -- the model's true/false claims, as JSON
    explanation        VARCHAR        NOT NULL,  -- shown to the reviewer
    suggested_action   VARCHAR(30)    NOT NULL,  -- the rule's action since the action guardrail (older
                                                 -- saved rows may hold the model's); sql/13 shows rule_action
    source             VARCHAR(10)    NOT NULL,  -- model, or template when the model's answer was not used
    guardrail_result   VARCHAR(30)    NOT NULL,  -- passed, unknown_number_or_id, claim_contradicts_evidence, too_long, invalid_reply,
                                                 -- model_unavailable, not_in_sample
    rejected_items     VARCHAR(200),             -- numbers, IDs or claims the evidence does not support
    model              VARCHAR(60),
    from_cache         BOOLEAN,                  -- answer taken from the local cache (no API call this run)
    api_attempts       INTEGER,                  -- API requests for this answer, including retries
    prompt_tokens      INTEGER,
    completion_tokens  INTEGER,                  -- includes the model's thinking tokens
    api_seconds        DECIMAL(8,3),             -- time waiting for the API, including retry waits
    tier               VARCHAR(20)    NOT NULL,  -- as in sql/08 and sql/14
    channels           VARCHAR(30)    NOT NULL,
    stratum            VARCHAR(120)   NOT NULL,  -- tier | channels | review reasons: the sample group
    in_sample          BOOLEAN        NOT NULL   -- in the stratified sample sent to the model
);
