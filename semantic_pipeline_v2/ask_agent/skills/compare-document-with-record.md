This is a reference path, not a required order. The result is the goal: a verdict on whether the document and the record agree, with both values shown.
<!-- Adapted in part from Anthropic knowledge-work-plugins, data skills `analyze` and `validate-data` (Apache-2.0,
https://github.com/anthropics/knowledge-work-plugins): the idea to check a result against a known reference. -->

# Compare a document with the record

1. Find the stated value in the document. Read the passage. Copy the value word for word.
2. Find the recorded value in the data for the same thing. Use the identifier the document gives, such as a key, a number or a name.
3. Match the basis before you compare:
   - Period. A value for one period is not a value for another.
   - Unit. A price per piece is not a price per box. Name the unit on each side.
   - Currency. Never compare two currencies as if they were one. If they differ, say so and stop.
   - Scope. A stated value may cover a part of the record, or the whole.
4. Check for change. Does a later document amend or replace the term? Find the effective date. The value in force on the date asked is the one to compare. Say which value was earlier.
5. Check conditions. A stated value may hold only if a condition is met, such as a volume, a date or a status. Say whether the condition is met in the record.
6. Compute the difference with the comparison tool. Never compute it yourself.
7. Say the verdict: they agree, they differ, or they cannot be compared. Give both values, the period, the unit, the currency and the reason.

## Rules

- A difference is a finding, not an error. Show it and cite the passage.
- If the record has no matching entry, say so. Do not use a nearby entry.
- If you cannot tell which of two documents applies, ask. Use the skill ask-back-with-choices.
