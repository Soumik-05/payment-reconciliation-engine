-- Business question: after a person reviewed 20 explanations from prompt v1, does prompt v2
-- (stricter wording, channel vocabulary, clearer overpayment rule) explain the same decisions
-- better?
--
-- Creates the table written by src/llm/review_rerun.py: one row per re-asked decision, with
-- the same columns as ai_explanations (sql/12) plus prompt_version. v1's table is never
-- changed; the two are compared on decision_id. Dropped and recreated on every run.
-- guardrail_result adds two v2 rules: overconfident_wording ("confirmed", "is linked to",
-- "correct match") and wrong_channel_vocabulary ("bank narration" for a non-bank payment).
-- Standard SQL types only (portable to PostgreSQL).

DROP TABLE IF EXISTS ai_explanations_v2;
CREATE TABLE ai_explanations_v2 (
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
                                                 -- overconfident_wording, wrong_channel_vocabulary, too_long,
                                                 -- invalid_reply, model_unavailable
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
    in_sample          BOOLEAN        NOT NULL,  -- in v1's stratified evaluation sample
    prompt_version     VARCHAR(5)     NOT NULL   -- v2
);
