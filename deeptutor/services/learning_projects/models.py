"""Public learning projects, private answer keys and untrusted planner output."""

from __future__ import annotations

from collections.abc import Sequence
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=800)]
Prompt = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=4000)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ProjectRequest(StrictModel):
    prompt: Prompt
    use_progress: bool = True
    example: bool = False


class Revision(StrictModel):
    revision: int = Field(ge=1, strict=True)


class Replan(Revision):
    update: str = Field(default="", max_length=1200)
    use_progress: bool = True


class Submission(Revision):
    work: str = Field(min_length=1, max_length=12000)
    answer: Name


class Subject(StrictModel):
    name: Name
    starting_point: Text
    role: Text


class ProjectIntent(StrictModel):
    subjects: list[Name] = Field(max_length=8)
    product: Text


class TopicProgress(StrictModel):
    path_id: str
    name: str
    assessed: int
    total: int
    gaps: list[str]


class ProgressSnapshot(StrictModel):
    topics: list[TopicProgress] = Field(default_factory=list)
    journal: list[str] = Field(default_factory=list)
    tasks: list[str] = Field(default_factory=list)
    unavailable: list[Literal["mastery", "journal", "tasks"]] = Field(default_factory=list)


class Assignment(StrictModel):
    title: Name
    subjects: list[Name] = Field(min_length=2, max_length=8)
    connection: Text
    task: Text
    criteria: Text


class Check(StrictModel):
    question: Text
    correct: Name
    distractors: list[Name] = Field(min_length=2, max_length=2)

    @model_validator(mode="before")
    @classmethod
    def unpack_lettered_choices(cls, value):
        """Some providers put the choices and even the solution in the question."""
        if not isinstance(value, dict) or not isinstance(value.get("question"), str):
            return value
        parts = re.split(r"\s+([ABC])[.:：、)）]\s*", value["question"])
        if len(parts) == 1:
            return value
        if len(parts) != 7 or parts[1::2] != ["A", "B", "C"]:
            raise ValueError("Malformed embedded choices")
        options = dict(zip(parts[1::2], parts[2::2], strict=True))
        options["C"] = re.split(r"[\r\n]", options["C"], maxsplit=1)[0]
        key = value.get("correct")
        if isinstance(key, str) and key in options:
            return {
                **value,
                "question": parts[0],
                "correct": options.pop(key),
                "distractors": list(options.values()),
            }
        return {**value, "question": parts[0]}

    @model_validator(mode="after")
    def distinct_options(self) -> Check:
        if re.search(r"正确(?:选项|答案)|答案[:：]|correct answer|answer:", self.question, re.I):
            raise ValueError("Exposed answer")
        if len({item.casefold() for item in [self.correct, *self.distractors]}) != 3:
            raise ValueError("Three distinct choices are required")
        return self


class Draft(StrictModel):
    title: Name
    outcome: Text
    subjects: list[Subject] = Field(min_length=2, max_length=8)
    milestones: list[Assignment] = Field(min_length=1, max_length=8)


class Milestone(Assignment):
    question: Text
    id: str
    choices: list[Name] = Field(min_length=3, max_length=3)


class Attempt(StrictModel):
    milestone_id: str
    title: str
    work: str
    answer: str
    passed: bool
    feedback: Text
    submitted_at: float


class ProjectSummary(StrictModel):
    id: str
    title: Name
    created_at: float
    updated_at: float
    completed: int
    total: int
    archived: bool


class LearningProject(StrictModel):
    id: str
    revision: int = 1
    created_at: float
    updated_at: float
    prompt: Prompt
    update: str = ""
    title: Name
    outcome: Text
    subjects: list[Subject] = Field(min_length=2, max_length=8)
    milestones: list[Milestone] = Field(min_length=2, max_length=8)
    attempts: list[Attempt] = Field(default_factory=list)
    snapshot: ProgressSnapshot
    use_progress: bool
    example: bool
    archived: bool = False

    @model_validator(mode="after")
    def check_plan(self) -> LearningProject:
        validate_links(self.subjects, self.milestones)
        return self

    @property
    def completed(self) -> int:
        return len({attempt.milestone_id for attempt in self.attempts if attempt.passed})

    def summary(self) -> ProjectSummary:
        return ProjectSummary(
            id=self.id,
            title=self.title,
            created_at=self.created_at,
            updated_at=self.updated_at,
            completed=self.completed,
            total=len(self.milestones),
            archived=self.archived,
        )


class StoredProject(StrictModel):
    """Kept out of the public schema, including list and dashboard projections."""

    project: LearningProject
    answer_keys: dict[str, Name]


def validate_links(subjects: list[Subject], milestones: Sequence[Assignment]) -> None:
    """Every subject must participate in one connected sequence of tasks."""
    if len(milestones) < 2:
        raise ValueError("Expected a multi-step project")
    names = {subject.name.casefold() for subject in subjects}
    if len(names) != len(subjects):
        raise ValueError("Duplicate subject")
    if len({step.title.casefold() for step in milestones}) != len(milestones):
        raise ValueError("Duplicate milestone")
    reachable = {subjects[0].name}
    declared = {subject.name for subject in subjects}
    links = [set(step.subjects) for step in milestones]
    for step, group in zip(milestones, links, strict=True):
        if len(group) != len(step.subjects) or not group <= declared:
            raise ValueError("Milestone refers to duplicate or unknown subjects")
    for _ in declared:
        for group in links:
            if reachable & group:
                reachable.update(group)
    if declared != reachable:
        raise ValueError("Disconnected subject")
