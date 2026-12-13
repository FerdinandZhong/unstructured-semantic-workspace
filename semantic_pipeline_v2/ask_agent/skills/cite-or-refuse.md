This is a reference path, not a required order. The result is the goal: every claim from a document is cited word for word, or the answer is a refusal.
<!-- Written for this loop from the plan of 11 December 2026. The habit of checking claims against evidence follows
Anthropic knowledge-work-plugins `validate-data` (Apache-2.0, https://github.com/anthropics/knowledge-work-plugins). -->

# Cite or refuse

## Cite

1. Cite only passages that a tool returned in this run. Use the passage id it gave.
2. Copy the quote exactly. Do not fix spelling, change numbers or join two passages.
3. Cite the passage that holds the value you state. Cite each document the question names.
4. If a later document amends the one you read, read it too and cite both.
5. If a named document has no passage that states the answer, say so in the answer.

## Numbers

Every number in your answer must come from the question or from a tool result. If you need a new number, such as a difference or a ratio, get it from the comparison tool first.

## Refuse

Refuse when no tool returned a supporting value or passage, when the period lies outside the data, or when the source that answers is withheld.

- Give the reason in plain words.
- For a withheld source, say that the source that answers is withheld for this account. Do not give its name, its id or any of its content.
- Do not guess, and do not answer a nearby question instead.
