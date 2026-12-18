# Ledger input shapes

Save JSON locally and invoke the matching command with `--json-file path.json`. Do not submit these examples as real learner data.

Actual learner attempt:

```json
{"id":"attempt-001","learner":"learner-a","concept":"source-checking","session":"session-001","assistance":0,"correct":true,"transfer":true,"reasoning":"The learner's actual reasoning","origin":"learner","evidence_file":"/absolute/path/to/private-attempt.md"}
```

Operational improvement:

```json
{"id":"improvement-001","claim":"A specific observed improvement","scope":"The tested lesson type","state":"adopted","evidence_file":"/absolute/path/to/comparison.md","tests":[{"case":"original","baseline":60,"candidate":80,"critical_pass":true},{"case":"transfer","baseline":80,"candidate":80,"critical_pass":true}]}
```

Registered local source (stores its path and hash, not its contents):

```json
{"id":"selected-course-map","path":"/absolute/path/to/course-map.md"}
```

The program verifies score structure and evidence integrity. It cannot judge whether the submitted reasoning, grading or consent is truthful. Inspect those before writing. Durable mastery uses a minimum one-day interval; adapt the pedagogical review schedule to the subject.
