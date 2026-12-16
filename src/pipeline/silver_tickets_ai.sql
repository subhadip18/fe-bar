-- SILVER (GenAI): label free-text support tickets with ai_query + structured output.
--
-- Design decisions:
--  * STREAMING TABLE, not a materialized view: each ticket is sent to the LLM exactly once.
--    Later batch runs only label new tickets, and an MV full refresh would re-pay for all of them.
--  * One ai_query call returns category, sentiment and cancel_intent together (half the calls of
--    ai_classify + ai_analyze_sentiment), with a JSON schema so the output always parses.
--  * Endpoint ${ticket_llm}: on this workspace only gpt-oss-120b accepts a JSON-schema responseFormat.
--  * failOnError => false: an LLM error never fails the pipeline. The row is kept with ai_error set
--    and counted by the ai_labeled expectation.
--  * Empty descriptions skip the LLM (CASE) and are dropped by the has_text expectation.

CREATE OR REFRESH STREAMING TABLE silver.tickets_enriched (
  CONSTRAINT has_text EXPECT (description IS NOT NULL AND description <> '') ON VIOLATION DROP ROW,
  CONSTRAINT ai_labeled EXPECT (ai_category IS NOT NULL)
)
COMMENT 'Support tickets with LLM-derived category, sentiment and cancel intent (ai_query, structured output)'
AS SELECT
  ticket_id, subscriber_id, CAST(created_at AS TIMESTAMP) AS created_at, channel, description,
  ai.category AS ai_category, ai.sentiment AS ai_sentiment, ai.cancel_intent AS ai_cancel_intent,
  raw.errorMessage AS ai_error
FROM (
  SELECT *, from_json(raw.result, 'category STRING, sentiment STRING, cancel_intent BOOLEAN') AS ai
  FROM (
    SELECT *, CASE WHEN description <> '' THEN ai_query(
      '${ticket_llm}',
      concat('You label telco customer support tickets. Return JSON only. ',
             'category: network (coverage, signal, dropped calls, speed), billing (charges, invoices, fees, payments), ',
             'device (handset, SIM, eSIM), plan (plan features, pricing, add-ons), ',
             'cancellation (wants to cancel, port out, close account), general (anything else). ',
             'sentiment: negative if frustrated or complaining, else neutral. ',
             'cancel_intent: true only if the customer wants to leave or close a line. Ticket: ', description),
      responseFormat => '{"type":"json_schema","json_schema":{"name":"ticket","schema":{"type":"object","properties":{"category":{"type":"string","enum":["network","billing","device","plan","cancellation","general"]},"sentiment":{"type":"string","enum":["negative","neutral"]},"cancel_intent":{"type":"boolean"}},"required":["category","sentiment","cancel_intent"]}}}',
      failOnError => false) END AS raw
    FROM STREAM(bronze.tickets)
  )
);
