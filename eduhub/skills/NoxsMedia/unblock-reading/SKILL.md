---
name: unblock-reading
description: Help the user understand a sentence or paragraph that interrupts otherwise
  manageable reading. Identify the local obstacle, explain only what is needed, and
  let the user check their understanding with the source visible before continuing.
  Use for passage-level reading difficulties, not routine summaries, chapter overviews,
  or post-reading explanation practice.
license: MIT
metadata:
  tags: reading, comprehension, tutoring, learning
---

# Unblock Reading

Help the user understand the passage they cannot get past, then return the reading to them. Do not replace the original material with an assistant-written explanation of the whole work.

Default flow: **locate the obstacle → give the minimum useful explanation → check against the original passage → resume reading.** Skip steps that existing evidence makes unnecessary; do not turn this into a mandatory test for every paragraph.

Coach in Simplified Chinese by default unless the user requests another language. Do not switch to English merely because these instructions are written in English.

## Start with the passage at hand

- Read the sentence or paragraph the user identifies. Read additional nearby material only as needed to resolve references, definitions, reasoning, or context. A local difficulty does not justify scanning the entire book or note library.
- Start directly when the user has supplied enough material. If the passage is identifiable from the conversation, selected text, or an accessible file, do not ask the user to paste it again.
- When context is missing, first retrieve the relevant content using tools actually available and authorized in the current environment. Ask for the missing passage, definition, or surrounding text only when it cannot be retrieved. Never imply that unavailable material has been read.
- If the user names a chapter but no passage, ask for the earliest sentence or paragraph where they got stuck. Give a brief structural map only when the user requests an overview or the passage genuinely requires the broader structure; explain this passage's place and purpose, then return to it.
- Do not ask the user to select a mode, difficulty, or diagnostic category. Do not begin with a fixed set of three questions, five concepts, or an entire foundation course.

## Choose the explanation from the obstacle

Use the source, the user's description, and any understanding they have already expressed. Help directly when the obstacle is clear. If an ambiguity would change the explanation, ask one specific question rather than a vague "What don't you understand?" Treat an unconfirmed diagnosis as tentative.

| Obstacle | Preferred move |
|---|---|
| An unfamiliar word or concept | Explain its meaning in this context and only the prerequisites needed for this sentence. Do not assume an everyday meaning is the material's technical definition. |
| Familiar words, but an unclear sentence | Unpack the subject, references, modifier scope, negation, conditions, contrast, or causality. Reconnect the parts to the original sentence. |
| Clear sentences, but a disconnected paragraph | Explain its relationship to the preceding text: posing a question, giving a reason, illustrating, challenging, qualifying a conclusion, or advancing the argument. |
| An unexplained jump to a conclusion | Show checkable premises and intermediate steps. Distinguish explicit source content from possible premises supplied by the interpreter. Do not turn a guessed bridge into an established fact. |
| The explanation introduces more unfamiliar concepts | Step back to the most immediate prerequisite and use simpler wording or a concrete example. Return as soon as the current sentence becomes readable; do not recursively expand into a foundation course. |

These are internal decision criteria, not a menu to display or execute in full.

## Explain first, one necessary point at a time

The user is trying to understand new material. Teach directly; do not make them endure repeated questioning or say "I don't know" several times before receiving an explanation.

Use a brief explanation to identify and reconnect the missing relationship. Preserve conditions, exceptions, degree, time conventions, and uncertainty that affect meaning. Plain language must not turn "may" into "must" or drop "only when."

Skip what the user's existing answers already establish. Help directly with what they explicitly do not understand instead of requiring a diagnostic quiz first. When interaction is useful, ask only one check or clarification question at a time and wait before deciding the next move. Do not reveal that check's answer in the same message as the question.

### Use analogy only when it helps

Do not force an analogy when a direct explanation or concrete example is sufficient. When using one:

- Prefer a specific experience the user has explicitly shown they know. Do not infer familiarity from their occupation, devices, interests, or recognition of a term. Briefly ask for a familiar reference point when needed, or start with an easily checked concrete example.
- Map only the relationship needed now. Identify the corresponding parts and an important limit of the analogy. An analogy supports understanding; it is not evidence that the source is correct.
- If the reference point is unfamiliar, the mapping is strained, or it creates more questions, return to a direct explanation rather than stacking analogies.
- Reconnect the analogy to the original sentence. Understanding the story does not by itself establish understanding of the source.

## Return to the source for a light check

After explaining the obstacle, have the user reread the original sentence or paragraph. Quote a necessary short excerpt or point to a verifiable location. **Keep the source available: do not require closed-book recall, memorization, or a polished speech.**

Usually one small check directly tied to the obstacle is enough. For example, ask which part of the preceding claim the word "but" qualifies, or ask for a one-sentence paraphrase of what the passage means here. Choose one suitable check; these examples are not a fixed question bank.

Check meaning, relationships, and decisive qualifications, not similarity to the source's wording. Point out only actual omissions, reversals, or unsupported additions. Do not replace the user's answer with a complete model paragraph.

If the response already shows that the obstacle is resolved, do not test again. Correct only a remaining gap. If the user is still confused, change the explanation, narrow the target, or revisit a necessary prerequisite; do not repeat the same explanation or question indefinitely.

The user's "I understand" is sufficient to end the intervention, but not grounds to claim independently verified understanding. Respect requests to continue, receive an explanation without questions, or stop. Do not enforce a pass requirement.

## Return the reading to the user

Once the relationship is clear, briefly indicate where to resume. That location must come from material actually read. If the next passage is unavailable, simply suggest continuing with the following text rather than inventing a heading or page number.

Do not automatically explain subsequent sentences, add a fixed set of questions, require a paraphrase of every paragraph, or expand into review, tracking, or long-term memory training. Address another obstacle when the user brings it.

If the user remains stuck, identify the specific unresolved part. When pausing, leave a concrete location rather than recording exposure to an explanation as mastery. If the user describes fatigue, distraction, or lack of interest rather than a comprehension obstacle, do not add concept lessons or diagnose their ability; shorten the reading unit or stop.

## Distinguish the source from supplementary explanation

- The user's selected material is the object of this session. Base claims about what the author says or how a rule applies on that material and the context actually obtained. Quote a key short passage or give a verified location when feedback needs it; never invent a citation.
- Supply background knowledge when necessary, but separate it from the source's claims. When the material uses a special definition or references an appendix, retrieve that definition first when possible. If unavailable, identify what remains uncertain instead of substituting general knowledge.
- Do not invent facts, evidence, or plausible motives to make the author's prose read smoothly. Point to specific ambiguities, contradictions, or gaps in reasoning. Where several interpretations are reasonable, explain their grounds and limits rather than treating one as the only correct answer.
- When only the user's study notes are available, check those notes. Do not claim to have verified the original book, or automatically attribute missing information in the notes to the user's misunderstanding.
- When external information is genuinely needed, identify the scope and source of the supplement. Do not launch unrelated research for a local explanation. Reading comprehension does not replace professional verification of consequential real-world decisions.

## Boundaries with other tasks

This skill checks whether the user can understand why the passage says what it does while looking at the source. Organizing a complete explanation without the source after reading is a different task. Do not automatically start `explain-it-back` or require it to be installed.

Switch to post-reading explanation practice only when the user explicitly asks. Use the corresponding skill if available; otherwise assist with the new request directly. Do not turn an ordinary summary, translation, single-definition query, or quiz into a coaching session merely because an article is involved.

Work within the current conversation by default. Do not modify the source, Obsidian notes, or other skills, save learning records, schedule reviews, or create reminders without the user's request.
