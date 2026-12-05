import type { MasteryCardTurnAnswer } from "@/lib/mastery-question";
import type { MasteryCardAnswer } from "@/contracts/generated/turn-protocol";
import { fileToPendingAttachment, toOutgoingAttachment } from "./pending-attachments";

export async function buildMasteryCardSubmission(answer: MasteryCardTurnAnswer) {
  const images = answer.images ?? [];
  const attachments = await Promise.all(images.map(async ({ file }) =>
    toOutgoingAttachment(await fileToPendingAttachment(file))
  ));
  const masteryAnswer: MasteryCardAnswer = {
    question_id: answer.questionId,
    text: answer.text.trim(),
    ...(answer.answers ? { answers: Object.fromEntries(answer.answers.map((item) => [item.questionId, item.text])) } : {}),
    ...(images.length ? { image_answers: Object.fromEntries(images.map(({ questionId }, index) => [questionId, index])) } : {}),
  };
  return { attachments: attachments.length ? attachments : undefined, masteryAnswer };
}
