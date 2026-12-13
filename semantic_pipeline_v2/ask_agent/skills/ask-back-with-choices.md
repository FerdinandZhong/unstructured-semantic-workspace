This is a reference path, not a required order. The result is the goal: a question back that the person can answer with one click.
<!-- Written for this loop. The ambiguity checks follow the same idea as the clarifying steps of Anthropic
knowledge-work-plugins `analyze` (Apache-2.0, https://github.com/anthropics/knowledge-work-plugins). -->

# Ask back with choices

Ask only when a real choice by the person changes the answer. Search first. Ask when what you find still leaves two or more readings.

1. Name what is unclear in one short question, in the person's language.
2. Get the choices from tools: the definitions found, the values a field holds, the documents that match. Never invent a choice.
3. Offer at least two. One choice is no choice: answer instead, or refuse with the reason.
4. Each choice has a short label and a reply that completes the question by itself.
5. Offer only choices the reader can see. A choice that shows a masked or withheld value is not a choice.

## When not to ask

- A missing date for a record kept per date: code reads the latest date and says so. Do not ask.
- A value that a later document has amended: answer with the value in force, and name the earlier one.
- A question the data cannot answer at all: refuse and say why. Do not offer unrelated choices.
- Something you could settle with one more tool call. Make the call.
