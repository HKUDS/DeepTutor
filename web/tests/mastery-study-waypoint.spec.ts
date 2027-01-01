import { describe, expect, it } from "vitest";

import type { MapKnowledgePoint, MasteryEvent, MasteryTopic } from "@/lib/learning-api";
import { masteryStudyWaypoint } from "@/lib/mastery-study-waypoint";
import { manualTopic } from "./fixtures/mastery-manual";

const [reviewPoint, firstOpenPoint] = manualTopic.map.modules[0].knowledge_points;
const taughtPoint = { ...firstOpenPoint, id: "kp3", name: "Logical implication" };
const masteredPoint = { ...reviewPoint, status: "mastered" } as const;
const dueTopic: MasteryTopic = {
  ...manualTopic,
  next: { ...manualTopic.next, action: "review", status: "mastered" },
  reviews: [{
    id: "review-1",
    knowledge_point_id: masteredPoint.id,
    knowledge_point_name: masteredPoint.name,
    knowledge_type: "concept",
    due_at: 1,
    due: true,
    priority: 1,
    forgetting_risk: 0.8,
    reason: "",
    stability: 1,
    retrievability: 0.8,
    desired_retention: 0.9,
    lapse_count: 0,
    recent_failure: false,
  }],
  map: {
    ...manualTopic.map,
    modules: [{
      ...manualTopic.map.modules[0],
      knowledge_points: [
        masteredPoint,
        firstOpenPoint,
        taughtPoint,
      ],
    }],
  },
};

describe("learner-selected prerequisite focus", () => {
  it("uses the accepted session's focus without altering another session's Study or Review route", () => {
    const topic: MasteryTopic = {
      ...dueTopic,
      prerequisite_check: {
        check_id: "check-1",
        status: "checking",
        origin_id: firstOpenPoint.id,
        origin_name: firstOpenPoint.name,
        prerequisite_id: masteredPoint.id,
        prerequisite_name: masteredPoint.name,
        focus_id: masteredPoint.id,
        origin_session_id: "study",
        check_session_id: "study",
        return_session_id: "",
      },
    };
    expect(masteryStudyWaypoint(topic, "Logic", "study", "study", [])).toEqual({ id: masteredPoint.id, name: masteredPoint.name });
    expect(masteryStudyWaypoint(topic, "Logic", "study", "other", [])).toEqual({ id: firstOpenPoint.id, name: firstOpenPoint.name });
    expect(masteryStudyWaypoint(topic, "Logic", "review", "study", [])).toEqual({ id: reviewPoint.id, name: reviewPoint.name });
    const unbound = { ...topic, prerequisite_check: { ...topic.prerequisite_check!, check_session_id: "" } };
    expect(masteryStudyWaypoint(unbound, "Logic", "study", "study", [])).toEqual({ id: firstOpenPoint.id, name: firstOpenPoint.name });
    const returning = {
      ...topic,
      prerequisite_check: { ...topic.prerequisite_check!, status: "returning" as const, focus_id: firstOpenPoint.id, return_session_id: "study" },
    };
    expect(masteryStudyWaypoint(returning, "Logic", "study", "study", [explanation(2, "study", taughtPoint.id)])).toEqual({ id: firstOpenPoint.id, name: firstOpenPoint.name });
    const pending = { ...topic, next: { ...topic.next, action: "answer_pending", knowledge_point_id: taughtPoint.id, session_id: "study" } };
    expect(masteryStudyWaypoint(pending, "Logic", "study", "study", [])).toEqual({ id: taughtPoint.id, name: taughtPoint.name });
  });
});

function withPending(point: MapKnowledgePoint, sessionId: string): MasteryTopic {
  return {
    ...dueTopic,
    next: {
      ...dueTopic.next,
      action: "answer_pending",
      status: point.status,
      knowledge_point_id: point.id,
      knowledge_point_name: point.name,
      session_id: sessionId,
      pending_question: { question_id: "pending" },
    },
  };
}

function explanation(id: number, sessionId: string, pointId: string): MasteryEvent {
  return {
    id,
    revision: id,
    event_type: "objective.explained",
    payload: { knowledge_point_id: pointId },
    session_id: sessionId,
    turn_id: `turn-${id}`,
    created_at: id,
  };
}

describe("the current mastery waypoint", () => {
  it("uses the latest objective explained in this learning session while review is due", () => {
    const events = [
      explanation(1, "study", reviewPoint.id),
      explanation(2, "study", taughtPoint.id),
      explanation(3, "another-session", firstOpenPoint.id),
    ];

    expect(masteryStudyWaypoint(dueTopic, "Logic", "study", "study", events))
      .toEqual({ id: taughtPoint.id, name: taughtPoint.name });
  });

  it("falls back to the first unmastered objective when the session has no usable explanation", () => {
    for (const event of [
      explanation(1, "another-session", taughtPoint.id),
      explanation(1, "study", reviewPoint.id),
      explanation(1, "study", "removed-objective"),
    ]) {
      expect(masteryStudyWaypoint(dueTopic, "Logic", "study", "study", [event]))
        .toEqual({ id: firstOpenPoint.id, name: firstOpenPoint.name });
    }
  });

  it("prefers an available objective to a deferred objective when no lesson has started", () => {
    const region = dueTopic.map.modules[0];
    const topic = {
      ...dueTopic,
      map: {
        ...dueTopic.map,
        modules: [{
          ...region,
          knowledge_points: [
            region.knowledge_points[0],
            { ...firstOpenPoint, deferred: true },
            taughtPoint,
          ],
        }],
      },
    };

    expect(masteryStudyWaypoint(topic, "Logic", "study", null, []))
      .toEqual({ id: taughtPoint.id, name: taughtPoint.name });
  });

  it("moves Study to the next available objective when the most recent lesson is deferred", () => {
    const region = dueTopic.map.modules[0];
    const topic = {
      ...dueTopic,
      map: {
        ...dueTopic.map,
        modules: [{
          ...region,
          knowledge_points: [masteredPoint, firstOpenPoint, { ...taughtPoint, deferred: true }],
        }],
      },
    };
    const events = [explanation(1, "study", taughtPoint.id)];

    expect(masteryStudyWaypoint(dueTopic, "Logic", "study", "study", events))
      .toEqual({ id: taughtPoint.id, name: taughtPoint.name });
    expect(masteryStudyWaypoint(topic, "Logic", "study", "study", events))
      .toEqual({ id: firstOpenPoint.id, name: firstOpenPoint.name });
    expect(masteryStudyWaypoint(dueTopic, "Logic", "study", "study", events))
      .toEqual({ id: taughtPoint.id, name: taughtPoint.name });
  });

  it("falls back to the first unmastered objective when all are deferred", () => {
    const region = dueTopic.map.modules[0];
    const topic = {
      ...dueTopic,
      map: {
        ...dueTopic.map,
        modules: [{
          ...region,
          knowledge_points: [masteredPoint, { ...firstOpenPoint, deferred: true }, { ...taughtPoint, deferred: true }],
        }],
      },
    };

    expect(masteryStudyWaypoint(topic, "Logic", "study", "study", [
      explanation(1, "study", taughtPoint.id),
    ])).toEqual({ id: firstOpenPoint.id, name: firstOpenPoint.name });
  });

  it("keeps the due objective in Review and ordinary recommendations in Learn", () => {
    const events = [explanation(1, "study", taughtPoint.id)];
    const recommended = { id: reviewPoint.id, name: reviewPoint.name };

    expect(masteryStudyWaypoint(dueTopic, "Logic", "review", "study", events)).toEqual(recommended);
    expect(masteryStudyWaypoint(manualTopic, "Logic", "study", "study", events)).toEqual(recommended);
  });

  it("shows the due review when switching modes with this session's learning question still open", () => {
    const topic = withPending(taughtPoint, "study");

    expect(masteryStudyWaypoint(topic, "Logic", "study", "study", []))
      .toEqual({ id: taughtPoint.id, name: taughtPoint.name });
    expect(masteryStudyWaypoint(topic, "Logic", "review", "study", []))
      .toEqual({ id: masteredPoint.id, name: masteredPoint.name });
  });

  it.each(["another-session", "study"])(
    "keeps learning focused on the taught point when a review question is pending in %s",
    (owningSession) => {
      const topic = withPending(masteredPoint, owningSession);
      const events = [explanation(1, "study", taughtPoint.id)];

      expect(masteryStudyWaypoint(topic, "Logic", "study", "study", events))
        .toEqual({ id: taughtPoint.id, name: taughtPoint.name });
    },
  );

  it("uses an owned review question while ignoring review questions owned by other sessions", () => {
    const topic = withPending(masteredPoint, "review");
    const nextDue = { ...dueTopic.reviews[0], due: false };
    const pendingOnly = { ...topic, reviews: [nextDue] };

    expect(masteryStudyWaypoint(pendingOnly, "Logic", "review", "review", []))
      .toEqual({ id: masteredPoint.id, name: masteredPoint.name });
    expect(masteryStudyWaypoint(pendingOnly, "Logic", "review", "another-session", []))
      .toEqual({ id: "", name: "Logic" });
  });

  it("keeps the previous learning objective on returning from a more recent review explanation", () => {
    const events = [
      explanation(1, "study", taughtPoint.id),
      explanation(2, "study", masteredPoint.id),
    ];
    const ordinary = {
      ...dueTopic,
      next: {
        ...dueTopic.next,
        action: "probe",
        status: firstOpenPoint.status,
        knowledge_point_id: firstOpenPoint.id,
        knowledge_point_name: firstOpenPoint.name,
      },
      reviews: [],
    };

    expect(masteryStudyWaypoint(dueTopic, "Logic", "review", "study", events))
      .toEqual({ id: masteredPoint.id, name: masteredPoint.name });
    for (const topic of [dueTopic, ordinary]) {
      expect(masteryStudyWaypoint(topic, "Logic", "study", "study", events))
        .toEqual({ id: taughtPoint.id, name: taughtPoint.name });
    }
  });

  it("shows the completion label when only a due review remains", () => {
    const region = dueTopic.map.modules[0];
    const topic = {
      ...dueTopic,
      map: {
        ...dueTopic.map,
        complete: true,
        modules: [{ ...region, knowledge_points: [region.knowledge_points[0]] }],
      },
    };

    expect(masteryStudyWaypoint(topic, "All complete", "study", null, []))
      .toEqual({ id: "", name: "All complete" });
  });
});
