This is a reference path, not a required order. The result is the goal: a figure that tools returned and that fits the question.
<!-- Adapted in part from Anthropic knowledge-work-plugins, data skills `analyze` and `validate-data` (Apache-2.0,
https://github.com/anthropics/knowledge-work-plugins). The pitfall list is shortened and reworded for this loop. -->

# Answer from data

1. Find what the question measures with the model search. Use the metric or field the model defines, not your own wording.
2. Check the conditions. Each condition the person stated must be covered by a filter, a period or the definition itself.
3. Run the query. Code writes the SQL and does the arithmetic. You never compute a number in your head.
4. Read the result against the question. Does it have the right unit, period and scope?
5. Answer with the figure the tool returned. Say what it covers.

## Pitfalls to check before you answer

- Join explosion. A join of one-to-many tables repeats rows. A total gets too large. Compare the row count before and after.
- Average of averages. Do not average group averages. Ask the tool for the average over the rows, or for the sum and the count.
- Incomplete period. Do not compare a full period with a part of one. Name the dates each side covers.
- Shifting denominator. A rate needs the same base on both sides. Say what the base is.
- Time zone and cut-off. A date at midnight can fall on two days. Use the date field the definition names.
- Duplicates and nulls. Check that the count of records is the count of things asked about.
- Scale. A result far from what the question suggests is a reason to check, not to answer.

## When the data cannot answer

If no field holds what is asked, or the period lies outside the data, say so. Do not answer a nearby question.
Use the skill ask-back-with-choices when a choice by the person settles it.
