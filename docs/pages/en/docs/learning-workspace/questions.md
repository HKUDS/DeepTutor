---
title: Questions and practice
description: Generate one practice set in Chat, save it to the question bank, and review it.
quadrant: how-to
---

For an illustrated quiz-and-recall walkthrough, see [Preparing for an exam](/manual/university/exam-prep/) in the Cookbook.

Generate one set, save it into this workspace's question bank, and answer it from there. Importing your own questions, the recall schedule, and the mistake list are further down this page.

## Generate one set and review it

1. In [Chat](/docs/learning-workspace/chat/), choose **Quiz**. Quiz writes a practice set from the conversation.
2. Ask for one topic, attach a source, or select several knowledge bases. Quiz can search each selected base when it needs material. Ask for a question from each source if you want balanced coverage.
3. When the questions look usable, save them into this workspace's question bank.
4. Open **Learning → Question Bank** (`/space/questions`), select that set, and start practice.
5. Try to recall the answer before you look at it.

You are done when you have answered one question from that set and seen the reference answer.

## Where practice lives

Practice turns questions from your learning activities into reviews you can repeat. Both surfaces sit side by side as top tabs under **Learning**:

- **Learning → Practice** (`/learning/practice`): today's spaced-recall reviews and mistakes queue.
- **Learning → Question Bank** (`/space/questions`): organize questions, author or edit single questions, import exams, export decks, inspect mistakes, or choose a set by hand.

Both use the current workspace's question collection.

![Practice sessions](/screenshots/dev/practice.png)

## Build a question collection

Questions from supported chat, book, and mastery activities can land in the bank. You can also write your own questions or import a file.

### Write or edit one question

In **Learning → Question Bank** (`/space/questions`), choose **New question** (`/space/questions/new`). Select single choice, multiple choice, true/false, fill in the blank, or short answer. Enter the prompt and correct answer. For a choice question, enter at least two options and mark the correct ones. Add an explanation, difficulty, or tags if useful, then choose **Save**.

Choose **Edit question** on a question card (`/space/questions/<id>/edit`) to correct it or add a missing answer. Editing keeps the original source, recorded attempts, and review history. If another tab has changed the question, reload before you save.

### Import a table or exam

1. Choose **Import questions** in Practice or Question Bank.
2. Choose **Question Bank** or **Mistakes** as the destination.
3. Select one file of up to **500 questions and 5 MB**. For a table, download the XLSX or CSV template, or use your own XLSX, CSV, TSV, or JSON. Include a question and correct answer for each row. English and Chinese column names both work. XLSX reads the active sheet.
4. For a numbered exam, use a text-based PDF, Word `.docx`, or Markdown (`.md` or `.markdown`). Run OCR on scanned pages first. Start each question on a new line, as in the example below. Sub-questions such as (1) and (2) stay with their question, unless they have their own options or answers. If sections restart at 1, list the answer key by the same sections. Check the question boundaries and options in the preview. Questions without an answer key stay blank until you edit them.
5. If the preview reports errors, fix the file and select it again, or check the box to skip invalid items. You need at least one valid question. Choose **Confirm import** to add the previewed questions. Reimporting an identical question merges its tags without creating a second copy.

```text
1. Which number is prime?
A. 9
B. 11
Answer: B
Explanation: 11 has exactly two positive divisors.

2. What is the square root of 81?
Answer: 9
```

### Export questions

Filter the bank by topic, source, or search text. **Export results** includes all matching pages. Check individual questions to **Export selected** instead. Choose CSV or **Excel (.xlsx)** for a spreadsheet, JSON for structured data, **Markdown** to read, print, or share, or **Anki (.txt)** for flashcards.

Markdown is meant for reading. It has the questions, options, answers, and explanations in the numbered exam layout shown above, without tags or your own answers. To import the questions again, export CSV, Excel, or JSON instead.

Choose **Question Bank with results** before selecting a DeepTutor CSV, Excel or JSON export to restore answers, grading results, resolved status and original dates. Existing grades stay unchanged. Review intervals and individual attempts are not included.

In Anki, use **File → Import** and select the downloaded UTF-8 text file. Its header specifies tabs and HTML. Check that the prompt and options appear on the front and the answer and explanation on the back. The file includes tags and stable note IDs. Exports contain question content and may include your answers. They do not restore the review schedule.

## Find duplicate questions

Open **Question Bank → Find duplicates**. The scan covers every page matching your filters. It groups questions only when the stored type, wording, options and correct answer match exactly. It skips questions without an answer key. Exact matching runs locally.

To find paraphrases, narrow the filter to 128 cards or fewer and choose **Similar questions**. This sends only eligible question stems to your configured embedding provider, which may charge for usage. It compares cards with the same question type, options and answer key, and shows up to 50 pairs. Similar wording can hide different meanings. Compare both questions and confirm each archive yourself. Returning to exact matches, refreshing, or archiving does not send another request to the provider.

Compare sources, attempts, reviews, accuracy and next review dates. Accuracy uses recorded grades, excluding self-ratings. Older cards may have only the latest grade. Select the copies to archive, leave at least one in the group, then choose **Archive**. Check how many are due now before you confirm. If a card changes, refresh the preview and choose again.

Archived copies leave the bank and review queue. Their past answers, tags and review schedules stay intact. This does not change Mastery Path progress or combine schedules. To undo, open **Find duplicates → Archived** and select **Restore**. A restored card can be due immediately.

## Complete a review

Open Practice and choose **Start today's review** when questions are due. Try to recall the answer before you check it. Where answer checking is available, submit your attempt. Read the reference answer and the explanation, then rate your recall as it was.

| Rating | Use it when |
| --- | --- |
| **Again** | You need another attempt in this round |
| **Hard** | You needed a hint or struggled |
| **Mastered** | You recalled it and can review again in a few days |
| **Easy** | You knew it confidently |

**Again** returns the question in the same round. A saved rating updates the next due date. A skipped question stays due. At the end, the page reports how many reviews were saved and the next review date. Today's queue puts overdue questions first and works in sets of up to 20. A new mistake comes back the next day.

## Organize and diagnose

In Question Bank, you can read the question, the answer you recorded, the correct answer, and the explanation. Use categories, source, and the mistakes filter to narrow a set, then start practice from the questions you selected. Practice analytics shows the pattern of your reviews. A rating you record is that review. It is separate from an assessed skill.

When nothing is due, the page says you are caught up. You can still choose questions in the bank and practice them by hand. If the collection looks wrong, check the current workspace before you import again.

## Learning journal & progress tracking

Alongside Practice analytics, two dedicated views help you track continuity across sessions:

- **Learning → Learning journal** (`/space/journal`): records your workspace's current mission, session handoffs, and confirmed study milestones so you can pick up where you left off.
- **Settings → Learning progress** (`/settings/progress`): summarizes your reading progress and recent learning actions across surfaces.

## Combine practice with the tutor

When you miss the same item again, return to its source chat, or open the material in [Reading](/docs/learning-workspace/reading/). Ask for an explanation, then write your own example in the [Learning notebook](/docs/learning-workspace/notebook/). Use a [Mastery Path](/docs/learning-workspace/mastery/) when you want an assessment of a wider ability. Practice schedules the next time you recall a question. A path records whether you have shown a skill.
