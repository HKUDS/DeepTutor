/**
 * The message a practice question hands to the chat tutor (CoCo fork).
 *
 * Before the reveal the learner is stuck mid-problem, so the message asks for a
 * hint and carries what they have written. After the reveal they have read the
 * solution and still do not follow it, so the message asks for it explained.
 */
export interface TutorPromptInput {
  question: string;
  options?: Record<string, string>;
  answer: string;
  revealed: boolean;
  reference?: string;
  explanation?: string;
}

function optionLines(options: Record<string, string> | undefined): string {
  const entries = Object.entries(options ?? {});
  return entries.length ? `\n${entries.map(([key, text]) => `${key}. ${text}`).join("\n")}` : "";
}

function workLine(answer: string, hasOptions: boolean): string {
  const work = answer.trim();
  if (!work) return "我还没想出怎么下手。";
  return hasOptions ? `我选的是：${work}` : `我写到这里：\n${work}`;
}

export function buildTutorPrompt(input: TutorPromptInput): string {
  const hasOptions = Object.keys(input.options ?? {}).length > 0;
  const question = `题目：\n${input.question.trim()}${optionLines(input.options)}`;
  const work = workLine(input.answer, hasOptions);
  if (!input.revealed) {
    return [
      "我在做练习题，卡住了。请一步一步提示我，先不要直接告诉我答案。",
      question,
      work,
    ].join("\n\n");
  }
  const solution = [
    input.reference?.trim() ? `参考答案：${input.reference.trim()}` : "",
    input.explanation?.trim() ? `解析：${input.explanation.trim()}` : "",
  ].filter(Boolean);
  return [
    "这道练习题我看了参考答案和解析，还是不太懂。请一步一步讲给我听，看看我哪里想错了。",
    question,
    work,
    ...solution,
  ].join("\n\n");
}
