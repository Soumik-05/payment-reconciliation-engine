-- Business question: for each review decision, what does the explainer say happened, what
-- should the reviewer do next, did the model suggest a different action, and was the text
-- written by the model or by the template?
--
-- One row per review decision; join to sql/10_review_candidates.sql on decision_id.
-- The table is written by src/llm/explainer.py (see sql/12_create_ai_explanations.sql).
--
-- Action guardrail (every prompt version, same check as guardrail.action_check): the
-- suggested action is always the rule's, and a row that shows the model's text but whose
-- model suggested another action is marked 'model disagreed' (a rejected answer shows the
-- template, which follows the rule, so it is not marked). It is applied here, on reading,
-- because the saved answers (data/ai/ai_explanations.csv) were made before this guardrail
-- and are kept as they are.

SELECT
    decision_id,
    explanation       AS ai_explanation,
    rule_action       AS suggested_action,
    CASE
        WHEN source = 'model' AND model_action <> rule_action THEN 'model disagreed'
    END               AS action_check,
    source            AS explanation_source
FROM ai_explanations
ORDER BY decision_id;
