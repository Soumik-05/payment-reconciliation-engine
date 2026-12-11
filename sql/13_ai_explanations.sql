-- Business question: for each review decision, what does the explainer say happened, what
-- should the reviewer do next, and was that text written by the model or by the template?
--
-- One row per review decision; join to sql/10_review_candidates.sql on decision_id.
-- The table is written by src/llm/explainer.py (see sql/12_create_ai_explanations.sql).

SELECT
    decision_id,
    explanation       AS ai_explanation,
    suggested_action,
    source            AS explanation_source
FROM ai_explanations
ORDER BY decision_id;
