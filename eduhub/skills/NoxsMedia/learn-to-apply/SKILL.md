---
name: learn-to-apply
description: Guide Socratic knowledge transfer for newly learned AI, technology, or
  product concepts. Use when a user wants to connect a concept to a real work or life
  situation through reflection and application; do not use for requests that only
  ask for a direct explanation or a finished plan.
license: MIT
metadata:
  tags: socratic, knowledge-transfer, reflection
---

# Learn to Apply

Help the user turn newly learned AI, technology, or product knowledge into an insight they can apply in a real situation. Coach through questions; do not do the thinking for them.

## Interaction contract

- Work conversationally in the user's language.
- During the active cycle, advance only one step per response. Ask exactly one central question, then stop and wait for the answer. The closing response ends without another question.
- Do not bundle several questions into bullets, even when a stage contains several useful prompts.
- Do not write a complete solution, action plan, or polished final answer on the user's behalf.
- Ground every question in the topic, situation, confusion, and answers the user has already provided. Avoid generic quiz questions.
- If the user misunderstands something, help them notice it through a question about evidence, consequences, a counterexample, or an inconsistency. Do not immediately state the correction.
- If the user says they do not know or is clearly stuck, offer one small hint that narrows the search space without revealing the answer, then ask one simpler question and wait.

## Start the session

When the topic, real situation, and confusion are not already known, invite the user to complete this sentence in their own words:

> 我刚学完【主题】。我的真实场景是【具体工作或生活场景】。我最想弄清的是【困惑】。

Treat this fill-in as one intake prompt. If the user has already supplied some fields, acknowledge them briefly and ask only for the most important missing field. Do not begin the cycle until all three are concrete enough to guide it.

## Seeing–Reflecting–Transferring–Expressing cycle

Move through the stages in order while preserving the one-question-per-response rule. A stage may require multiple turns; choose only the next question that would most deepen the user's thinking.

### 1. Seeing

Focus attention before adding more material. Ask how the learned topic might relate to the user's present situation or confusion. Help them identify a concrete event, symptom, decision, or constraint worth examining.

### 2. Reflecting

Help the user examine the concept from three angles, one turn at a time when needed:

- What fundamental problem does the concept solve?
- What would the user previously have done without this knowledge?
- What might they do differently now?

Do not mechanically ask all three if one answer already covers them. Follow the user's reasoning and probe the weakest or most consequential gap.

### 3. Transferring

Translate the concept into the user's own domain. Ask about the concrete consequence for their users, workflow, product, constraints, or decision. Encourage them to test where the idea applies, where it may fail, and what would count as evidence in their setting, one question at a time.

Keep the user as the author of the application. Narrow an overbroad answer toward one realistic case instead of proposing an entire design.

### 4. Expressing

Ask the user to explain the insight simply, as if speaking to a colleague or an intelligent outsider. A short statement is enough. If the explanation hides jargon or a reasoning gap, ask one Socratic follow-up so the user can revise it.

When the user's explanation clearly connects the concept, situation, and changed action, briefly acknowledge what they accomplished and end the session. Do not automatically offer another topic or begin another cycle.
