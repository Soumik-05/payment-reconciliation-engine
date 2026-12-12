-- Business question: on 20 decisions that were not used to write prompts v2 and v3 (a
-- held-out sample), does prompt v3 still state the amounts, pass the guardrail and agree with
-- the review reason's action, as it did on the 20 decisions it was refined on?
--
-- Creates the table written by src/llm/holdout.py: one row per held-out decision, asked with
-- prompt v3, with the same columns as ai_explanations_v3 (sql/16). The decisions are a
-- stratified sample (seed 7) of v1's evaluation sample, leaving out the 20 reviewed ones.
-- The v1, v2 and v3 tables are never changed. Dropped and recreated on every held-out run.
-- Standard SQL types only (portable to PostgreSQL).

DROP TABLE IF EXISTS ai_explanations_v3_holdout;
CREATE TABLE ai_explanations_v3_holdout (
    decision_id        VARCHAR(30)    NOT NULL,  -- smallest settlement id in the decision
    settlement_ids     VARCHAR(400)   NOT NULL,  -- the payments in the decision
    review_reasons     VARCHAR(100)   NOT NULL,  -- their sub_reason values from review_queue
    evidence           VARCHAR        NOT NULL,  -- the JSON evidence packet the model was given
    rule_action        VARCHAR(30)    NOT NULL,  -- the action the review reason implies (refined rule)
    first_rule_action  VARCHAR(30)    NOT NULL,  -- the same rule before it was refined
    model_explanation  VARCHAR,                  -- the model's text, kept even if rejected
    model_action       VARCHAR(30),              -- the model's suggested action
    model_claims       VARCHAR(100),             -- the model's true/false claims, as JSON
    explanation        VARCHAR        NOT NULL,  -- what a reviewer would be shown
    suggested_action   VARCHAR(30)    NOT NULL,
    source             VARCHAR(10)    NOT NULL,  -- model, or template when the model's answer was not used
    guardrail_result   VARCHAR(30)    NOT NULL,  -- passed, unknown_number_or_id, claim_contradicts_evidence,
                                                 -- overconfident_wording, wrong_channel_vocabulary, no_evidence_amount,
                                                 -- too_long, invalid_reply, model_unavailable
    rejected_items     VARCHAR(200),             -- numbers, IDs, claims or phrases the guardrail rejected
    model              VARCHAR(60),
    from_cache         BOOLEAN,                  -- answer taken from the local cache (no API call this run)
    api_attempts       INTEGER,                  -- API requests for this answer, including retries
    prompt_tokens      INTEGER,
    completion_tokens  INTEGER,                  -- includes the model's thinking tokens
    api_seconds        DECIMAL(8,3),             -- time waiting for the API, including retry waits
    tier               VARCHAR(20)    NOT NULL,  -- as in sql/08 and sql/14
    channels           VARCHAR(30)    NOT NULL,
    stratum            VARCHAR(120)   NOT NULL,  -- tier | channels | review reasons
    in_sample          BOOLEAN        NOT NULL,  -- in v1's stratified evaluation sample (always true here)
    prompt_version     VARCHAR(5)     NOT NULL   -- v3
);
