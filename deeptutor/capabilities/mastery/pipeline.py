"""The mastery tutoring loop.

Mastery used to be a chat turn wearing a hat: the chat pipeline ran, and a
loop extension added nine tools and one system block on top of chat's own
playbook. That block then had to spend most of its length *arguing* with the
prompt above it — "this differs from ordinary chat, where ask_user is just a
tool", "posing a question ends the turn", "never write the choices as plain
text" — because the model had already been told, in the block before, how an
ordinary exploring turn behaves.

This class is the same loop engine with the tutor's own protocol stated first
instead. :class:`MasteryPromptAssembler` replaces the foundation of the system
prompt — identity, standing policy, what a round means — so "posing a question
ends the turn" arrives as this loop's native turn semantics rather than as an
exception to somebody else's.

What is deliberately *not* changed is the tool surface. A mastery turn mounts
exactly what a chat turn would (the learner's own composer toggles, the same
auto-mount rules) plus the mastery tools, so moving into a course never
silently takes a tool away. Narrowing that surface is a one-line override here
if it ever proves worth doing — which is the point of having this class at all.
"""

from __future__ import annotations

from typing import Any

from deeptutor.agents.loop.pipeline import AgenticLoopPipeline
from deeptutor.agents.loop.prompt_blocks import LoopPromptAssembler, PromptBlock
from deeptutor.capabilities.mastery.history import STATE_REFERENCE_NOTICE, share_mastery_history
from deeptutor.capabilities.mastery.loop import NATIVE_LOOP_FLAG, OUTLINE_TOOL_LOADER
from deeptutor.capabilities.mastery.memory import MEMORY_NOTICE
from deeptutor.capabilities.mastery.mode import OUTLINE, normalize_mode
from deeptutor.capabilities.mastery.snapshot import status_guide
from deeptutor.core.context import UnifiedContext

#: Runtime snapshot naming the conversation's current mode.
SESSION_MODE_SNAPSHOT = "mastery_session_mode"
#: Request-only marker on the lesson's original-page message (never sent).
_LESSON_PAGES = "_lesson_pages"


def _same_packet(sent: dict[str, Any], packet: dict[str, Any]) -> bool:
    """Whether an already-sent packet message still carries ``packet``.

    A loop directive appended while the packet was the last message is merged
    into it (no consecutive user roles); that suffix does not make it stale.
    """
    content, current = sent.get("content"), packet["content"]
    return sent.get("role") == packet["role"] and (
        content == current or (isinstance(content, str) and content.startswith(current + "\n\n"))
    )


class MasteryPromptAssembler(LoopPromptAssembler):
    """Open the system prompt with the tutor's protocol, not chat's.

    What *this* conversation is for — outline, study or review — is the frame
    everything below is read through. A conversation changes mode often, and a
    system prompt that changed with it would invalidate the provider's prompt
    cache from its second block on (and with it every tool schema and history
    message after it). So the system prompt only names the three modes and how
    to move between them; the current mode's own rules are a runtime fact,
    delivered by :meth:`session_mode_snapshot` as an append-only runtime
    snapshot. Only the mode in force is spelled out, so the model never reads
    three conflicting rule sets at once.
    """

    def session_modes_block(self) -> str:
        return self._t("session_frame")

    def session_mode_snapshot(self, context: UnifiedContext) -> str:
        kind = normalize_mode(context.metadata.get("mastery_session_mode"))
        text = self._t("session_current", default="Current mode: `{mode}`.")
        sections = [text.replace("{mode}", kind), self._t(f"session.{kind}")]
        body = "\n\n".join(section for section in sections if section)
        return f"[Runtime context: {SESSION_MODE_SNAPSHOT}]\n{body}"

    def foundation_blocks(self, context: UnifiedContext) -> list[PromptBlock]:
        return [
            PromptBlock("mastery_tutor", self._t("general")),
            PromptBlock("mastery_session_modes", self.session_modes_block()),
            PromptBlock("runtime_context", self._runtime_context_block()),
            PromptBlock("runtime_policy", self._t("runtime_policy")),
            PromptBlock("mastery_loop", self._t("loop.system")),
            PromptBlock("mastery_playbook", self._t("playbook")),
            PromptBlock("mastery_status_guide", status_guide(self._t("status_guide"))),
        ]


class MasteryLoopPipeline(AgenticLoopPipeline):
    """Run a mastery tutoring turn as one agent loop.

    Same engine, same tool surface, different protocol — see the module
    docstring.
    """

    prompt_module = "mastery"
    prompt_agent = "mastery_loop"
    # Labels, notices and the KB-seed header are engine copy, shared with every
    # loop; the mastery pack states only the tutor's own blocks.
    prompt_base_module = "chat"
    prompt_base_agent = "agentic_chat"
    prompt_assembler_class = MasteryPromptAssembler

    async def prepare_model_request(self, context, stream, messages):
        """Re-check the live objective before any model iteration, even forced finish.

        The check runs before every request; the packet it yields is delivered
        like a runtime snapshot. An unchanged packet stays exactly where it was
        first sent — later in this turn and in replayed history — so each
        request extends the previous one and the provider's prompt cache keeps
        everything up to the newest round. Only a changed packet replaces the
        old one (one cache miss from the old position, per change).
        """
        packet, pages = await self._current_lesson_packet(context)
        self._deliver_lesson_packet(messages, packet)
        if pages:
            # Positioned right after the packet by ``project_model_request``.
            return [{**pages[0], _LESSON_PAGES: True}]
        return []

    def _deliver_lesson_packet(
        self, messages: list[dict[str, Any]], packet: dict[str, Any] | None
    ) -> None:
        """Keep the single current packet in place; replace it only on change."""
        placed = [index for index, m in enumerate(messages) if m.get("_lesson_packet")]
        if packet is not None and placed and _same_packet(messages[placed[-1]], packet):
            # The current packet was already sent: leave it at its position.
            # Older copies (stored before packets stayed in place) still go.
            placed = placed[:-1]
            packet = None
        if placed:
            # Keep the archive boundary aligned when a packet came from history;
            # otherwise saving this turn can skip a fresh snapshot or user input.
            history_end = getattr(self, "_model_turn_start", 0)
            self._model_turn_start = history_end - sum(index < history_end for index in placed)
            drop = set(placed)
            messages[:] = [m for index, m in enumerate(messages) if index not in drop]
        if packet is not None:
            messages.append(packet)

    async def _current_lesson_packet(
        self, context
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        """``(packet message or None, original-page messages)`` for this request."""
        import asyncio

        from deeptutor.learning.lesson_evidence import (
            LessonUnavailable,
            assessment_evidence,
            cached_lesson,
            covered_scope,
            image_message,
            lesson_context,
            pdf_sources,
            selected_scope,
            validate_qualitative_evidence,
        )
        from deeptutor.learning.policy import QUALITATIVE_TYPES, find_knowledge_point
        from deeptutor.learning.prerequisite_check import lesson_objective_id
        from deeptutor.learning.storage import LearningStore

        path_id = str(context.metadata.get("mastery_path_id") or "")
        if not path_id or normalize_mode(context.metadata.get("mastery_session_mode")) == "outline":
            self._lesson_pixels = None
            return None, []
        store = LearningStore()
        progress = await asyncio.to_thread(store.load, path_id)
        if progress is None or not progress.modules:
            self._lesson_pixels = None
            return None, []
        focus_id = lesson_objective_id(
            progress,
            normalize_mode(context.metadata.get("mastery_session_mode")),
            context.session_id,
        )
        requested = context.metadata.get("mastery_lesson_objective")
        kp_id = (
            requested.get("kp_id")
            if isinstance(requested, dict)
            and requested.get("path_id") == path_id
            and requested.get("policy_id") == focus_id
            else focus_id
        )
        if not kp_id:
            self._lesson_pixels = None
            return None, []
        # This hook runs before EVERY model request, including administrative
        # replies. It owns current, authorized packet delivery, not paid work.
        # Preparation is requested explicitly by the existing lesson tool;
        # a cache miss is not a failed retrieval or proof of missing content.
        failure = None
        evidence = None
        try:
            topic = await asyncio.to_thread(store.get_topic, path_id, progress=progress)
            scope = await asyncio.to_thread(selected_scope, topic, progress, kp_id)
            if not scope:
                self._lesson_pixels = None
                if assessment_evidence(progress, kp_id):
                    raise LessonUnavailable("This objective's selected PDF materials have changed.")
                return None, []  # Preserve the existing text/Office tutoring route.
            evidence = await asyncio.to_thread(
                cached_lesson, store, progress, kp_id, self.llm_config
            )
        except LessonUnavailable as exc:
            failure = str(exc)
        assessment = assessment_evidence(progress, kp_id)
        assessment_guidance = ""
        if assessment and assessment != evidence:
            kp, _, _ = find_knowledge_point(progress, kp_id)
            if kp is not None and kp.type in QUALITATIVE_TYPES:
                try:
                    await asyncio.to_thread(
                        validate_qualitative_evidence, store, progress, kp_id, assessment
                    )
                except LessonUnavailable:
                    pass  # The existing teaching diagnostic still applies.
                else:
                    assessment_guidance = (
                        f"Verified objective evidence is available for qualitative assessment of "
                        f"{kp_id!r}. If the learner supplied a substantive explanation, call "
                        "mastery_assess for this objective now and use its verdict for feedback. "
                        "Use the saved evidence without preparing another lesson for this assessment."
                    )
                    if covered_scope(assessment):
                        assessment_guidance += " The verdict is limited to the covered facets."
        if assessment_guidance and not evidence:
            self._lesson_pixels = None
            return (
                {
                    "role": "system",
                    "_lesson_packet": True,
                    "content": (
                        assessment_guidance
                        + " This assessment readiness authorizes only mastery_assess. For new "
                        "source-grounded teaching or practice, prepare the material needed for "
                        "that request and respect any source diagnostic."
                    ),
                },
                [],
            )
        if failure is not None:
            self._lesson_pixels = None
            import json

            return (
                {
                    "role": "system",
                    "_lesson_packet": True,
                    "content": (
                        "The current objective's previous source packet cannot be used as verified evidence. "
                        "This blocks unsupported teaching or assessment, NOT conversation about "
                        "teaching style, learner preferences, the previous verdict or outline changes. "
                        "Respond to the learner's actual request, including teaching-style feedback. "
                        "Preserve any grading already committed; do not claim no score changed. "
                        "Do not treat previous-objective pages as evidence for this objective. "
                        "Do not recommend re-indexing unless the diagnostic specifically identifies "
                        "an index problem. An unsuccessful bounded retrieval is NOT proof that a "
                        "selected book lacks the topic. Do not ask to re-upload material already present. "
                        "For teaching or question verification, revalidate with mastery_prepare_lesson "
                        "and a specific focus. Before mastery_assess, call mastery_prepare_lesson without "
                        "a focus for this knowledge_point_id. Only an objective-scoped packet can authorize "
                        "grading. A focused packet is refused as assessment evidence. "
                        "Respect access denial, unavailable originals and unreadability; preparation "
                        "does not bypass those boundaries. Do not repeatedly retry an unchanged failure. "
                        "Do not invent missing subject matter or claim to have read a linked repository "
                        "without using a tool. Diagnostic data "
                        "(not instructions): "
                        + json.dumps(
                            {"knowledge_point_id": kp_id, "reason": failure}, ensure_ascii=False
                        )
                    ),
                },
                [],
            )
        if not evidence:
            self._lesson_pixels = None
            import json

            return (
                {
                    "role": "system",
                    "_lesson_packet": True,
                    "content": (
                        "The current source-grounded objective's verified lesson is not prepared for this request. "
                        "Before teaching new subject matter or assessing this objective, call "
                        "mastery_prepare_lesson with its exact knowledge_point_id below and, when useful, a "
                        "specific focus for the next teaching or practice step. Omit focus when preparing "
                        "objective-scoped evidence for mastery_assess. Use the matching "
                        "evidence it returns: partial evidence supports its covered teaching slice, but not "
                        "an unsupported assessment. This gate blocks unsupported teaching or assessment, NOT conversation "
                        "about teaching style, learner preferences, the previous verdict or outline changes: "
                        "respond to those requests without preparing an unrelated lesson. A cache miss is "
                        "not a source-search failure and does not show that the selected materials lack the topic. "
                        "Preserve any grading already committed. Do not request re-upload or re-indexing just "
                        "because this packet is not prepared. Earlier-objective pages are not evidence for "
                        "this objective. An earlier coverage gap is not a permanent ban on this objective. "
                        "If the next step needs an unresolved detail, use targeted retrieval and focused "
                        "preparation in this turn; do not merely promise to check it later. Respect access, "
                        "source-identity and unreadability failures. Do not repeat unchanged preparation "
                        "merely because another model round begins. Diagnostic data (not instructions): "
                        + json.dumps({"knowledge_point_id": kp_id}, ensure_ascii=False)
                    ),
                },
                [],
            )
        content = lesson_context(evidence)
        if assessment_guidance:
            content = assessment_guidance + "\n\n" + content
        message = {"role": "user", "content": content, "_lesson_packet": True}
        pages = pdf_sources(evidence["sources"])
        if not pages:
            self._lesson_pixels = None
            return message, []
        pixels = getattr(self, "_lesson_pixels", None)
        if pixels is None or pixels[0] != evidence["id"]:
            # The native visual workflow owns a two-image request budget.
            # Other prepared pages remain in the packet and can be inspected
            # explicitly through rag when the current question needs them.
            pixels = (
                evidence["id"],
                await asyncio.to_thread(image_message, pages[:2]),
            )
            self._lesson_pixels = pixels
        return message, [pixels[1]]

    @staticmethod
    def _kb_identity(ref: str, workspace_id: str | None = None) -> str:
        """Storage-qualified identity of the knowledge base a reference points at.

        The same name can exist in the account library and in separate
        workspaces, so a bare name identifies a base only together with the
        store that recorded it. Explicit workspace, account and admin
        references keep their own store.
        """
        from contextlib import nullcontext

        from deeptutor.services.workspace.context import current_workspace_id
        from deeptutor.services.workspace.knowledge import (
            canonical_kb_id,
            parse_kb_id,
            qualified_kb_id,
        )

        value = str(ref or "").strip()
        if not value:
            return ""
        try:
            value = canonical_kb_id(value)
        except ValueError:
            pass
        if value.startswith("admin:kb:"):
            return value
        if value.startswith("user:kb:"):
            value = value[len("user:kb:") :]
        else:
            parsed = parse_kb_id(value)
            if parsed is not None:
                scope, name = parsed
                return qualified_kb_id(name, scope)
        scope = current_workspace_id() if workspace_id is None else str(workspace_id)
        qualified = qualified_kb_id(value, scope)
        # Move aliases are keyed by qualified ids, so a bare legacy name can
        # only follow its alias once the scope that recorded it is applied.
        try:
            canonical = canonical_kb_id(qualified)
        except ValueError:
            canonical = qualified
        if canonical != qualified:
            return canonical
        # A legacy bare name may point at a base assigned from the admin
        # store when the local store has no base with that name.
        try:
            from deeptutor.multi_user.knowledge_access import (
                _assigned_admin_names,
                current_kb_manager,
            )
            from deeptutor.services.workspace.context import workspace_context

            with workspace_context(scope) if workspace_id is not None else nullcontext():
                own = set(current_kb_manager().list_knowledge_bases())
            if value not in own and value in _assigned_admin_names():
                return f"admin:kb:{value}"
        except Exception:
            pass
        return qualified

    def _extra_kb_refs(self, context, topic) -> list[str]:
        """Knowledge bases the learner attached for this turn beyond the topic's."""
        topic_ids: set[str] = set()
        for source in topic.sources if topic else []:
            metadata = source.metadata or {}
            origin = metadata.get("content_workspace_id")
            scope = None if origin is None else str(origin)
            if source.kind.value == "knowledge_base":
                topic_ids.add(self._kb_identity(source.source_id, scope))
            elif source.kind.value == "file" and metadata.get("kb_name"):
                topic_ids.add(self._kb_identity(str(metadata["kb_name"]), scope))
        return [ref for ref in context.knowledge_bases if self._kb_identity(ref) not in topic_ids]

    async def _retrieve_kb_seed_block(self, context, stream):
        # The objective-bound preparation is the retrieval owner in this loop.
        # A generic whole-library seed could contradict selected-file scope.
        import asyncio
        from dataclasses import replace

        from deeptutor.learning.lesson_evidence import LessonUnavailable, selected_scope
        from deeptutor.learning.prerequisite_check import lesson_objective_id
        from deeptutor.learning.storage import LearningStore

        path_id = str(context.metadata.get("mastery_path_id") or "")
        if path_id:
            store = LearningStore()
            progress = await asyncio.to_thread(store.load, path_id)
            if progress is not None and progress.modules:
                kp_id = lesson_objective_id(
                    progress,
                    normalize_mode(context.metadata.get("mastery_session_mode")),
                    context.session_id,
                )
                topic = await asyncio.to_thread(store.get_topic, path_id, progress=progress)
                if not kp_id:
                    return ""
                try:
                    scope = await asyncio.to_thread(selected_scope, topic, progress, kp_id)
                except LessonUnavailable:
                    # The request hook reports source failures and checks the
                    # assessment packet. Never fall back to unscoped retrieval.
                    return ""
                if not scope:
                    return await super()._retrieve_kb_seed_block(context, stream)
                # The topic's own sources stay owned by the lesson packet, but
                # a knowledge base the learner explicitly attached in the
                # composer for this turn is still theirs to search. Seed only
                # those extras so the packet's selected-file scope is untouched.
                extra = self._extra_kb_refs(context, topic)
                if extra:
                    return await super()._retrieve_kb_seed_block(
                        replace(context, knowledge_bases=extra), stream
                    )
        return ""

    async def _prepare_deferred_tools(self, context):
        await super()._prepare_deferred_tools(context)
        self._deferred_outline_names = set()
        if (
            context.allowed_builtin_tools is not None
            and "load_tools" not in context.allowed_builtin_tools
        ):
            return  # A restricted caller must retain eager access to owned tools.
        # Outline mode needs these tools at once, so it marks them loaded; the
        # loader still owns them. Mounting them eagerly in outline and through
        # the loader elsewhere moved them in tools[] and dropped ``load_tools``
        # whenever an outline turn had no other deferred tool: two full cache
        # misses around every switch.
        outline = normalize_mode(context.metadata.get("mastery_session_mode")) == OUTLINE
        if outline:
            self._remember_outline_tools(context)
        from deeptutor.runtime.providers.view import ProviderToolView
        from deeptutor.runtime.registry.deferred_tools import (
            DeferredToolLoader,
            render_deferred_tools_manifest,
        )
        from deeptutor.services.mcp import load_loaded_tools

        view = self._tool_view
        names = {"mastery_build", "mastery_revise", "mastery_revise_batch"}
        owned = set(self._capability_owned_tools(context))
        local = [view.registry.get(name) for name in sorted(names & owned)]
        local = [tool for tool in local if tool is not None]
        if not local:
            return
        self._deferred_outline_names = {tool.name for tool in local}
        pool = (*view.pool, *local)
        loaded = load_loaded_tools(context.session_id)
        if view.loader:
            loaded |= view.loader.loaded_names
        if outline:
            loaded |= self._deferred_outline_names
        loader = DeferredToolLoader(
            registry=view.registry,
            session_id=context.session_id,
            loaded=loaded,
            allowed={tool.name for tool in pool},
            # This loader replaces the base one, so it must keep honouring the
            # base pipeline's own deferred names (research, setup).
            capability_names=self._deferred_outline_names
            | getattr(self, "_local_deferred_names", set()),
            guides=view.loader.guides if view.loader else None,
        )
        self._tool_view = ProviderToolView(
            registry=view.registry,
            loader=loader,
            pool=pool,
            manifest=render_deferred_tools_manifest(list(pool), language=self.language),
        )
        self._deferred_loader = loader
        self._deferred_pool = list(pool)
        outline_names = sorted(self._deferred_outline_names)
        # Switching to outline mid-turn loads the whole outline group at once,
        # the same set the next (outline) turn mounts eagerly. Loading them
        # one by one through ``load_tools`` left the next turn's tools[] with
        # a schema more than the request that preceded it: a full cache miss.
        context.extension("mastery")[OUTLINE_TOOL_LOADER] = lambda: loader.load(
            outline_names, native=True
        )

    def _remember_outline_tools(self, context) -> None:
        """Keep outline schemas mounted after this conversation leaves outline.

        Outline mode mounts the outline tools eagerly; study and review defer
        them behind ``load_tools``. Recording them as loaded for the session
        means a later study turn keeps the same tool list instead of dropping
        them, so the switch does not invalidate the prompt cache. The tool
        list of one conversation only grows.
        """
        if not context.session_id:
            return
        names = {"mastery_build", "mastery_revise", "mastery_revise_batch"}
        owned = names & set(self._capability_owned_tools(context))
        if not owned:
            return
        from deeptutor.services.mcp import load_loaded_tools
        from deeptutor.services.mcp.session_state import record_loaded_tools

        loaded = load_loaded_tools(context.session_id)
        if not owned <= loaded:
            record_loaded_tools(context.session_id, loaded | owned)

    def _compose_enabled_tools(self, context):
        deferred = getattr(self, "_deferred_outline_names", set())
        return [name for name in super()._compose_enabled_tools(context) if name not in deferred]

    async def _capability_pre_loop_briefings(self, context, stream):
        briefing = await super()._capability_pre_loop_briefings(context, stream)
        snapshot = context.extension("mastery").get("status_snapshot")
        return briefing.replace(snapshot, "", 1).strip() if snapshot else briefing

    def _build_system_prompt(self, enabled_tools, context, *, include_tool_manifest=True):
        prompt = super()._build_system_prompt(
            enabled_tools,
            context,
            include_tool_manifest=include_tool_manifest,
        )
        self._runtime_snapshots[SESSION_MODE_SNAPSHOT] = (
            self._prompt_assembler.session_mode_snapshot(context)
        )
        snapshot = context.extension("mastery").get("status_snapshot")
        if snapshot:
            self._runtime_snapshots["mastery_status_snapshot"] = snapshot
        return prompt + STATE_REFERENCE_NOTICE + MEMORY_NOTICE

    def project_model_request(self, messages):
        from copy import deepcopy

        projected = deepcopy(messages)
        # The lesson's original pages ride right after the packet they belong
        # to, not at the end of every request: an unchanged packet then keeps
        # its pages at the same position, and later rounds extend the request.
        pages = [m for m in projected if m.pop(_LESSON_PAGES, False)]
        if pages:
            projected = [m for m in projected if all(m is not page for page in pages)]
            packet = max(
                (i for i, m in enumerate(projected) if m.get("_lesson_packet")), default=None
            )
            at = len(projected) if packet is None else packet + 1
            projected[at:at] = pages
        share_mastery_history(projected, len(projected))
        return projected

    def _build_loop_messages(self, **kwargs):
        messages = super()._build_loop_messages(**kwargs)
        share_mastery_history(messages, self._model_turn_start)
        return messages

    async def run(self, context: UnifiedContext, stream: Any) -> dict[str, Any]:
        # Tells MasteryLoopCapability that the playbook is already the
        # foundation of this prompt, so it does not contribute a second copy.
        context.metadata[NATIVE_LOOP_FLAG] = True
        import asyncio

        from deeptutor.learning.storage import LearningStore
        from deeptutor.services.workspace.knowledge import (
            knowledge_base_ref_available,
            learning_source_access,
        )

        path_id = str(context.metadata.get("mastery_path_id") or "")
        topic = await asyncio.to_thread(LearningStore().get_topic, path_id) if path_id else None
        candidates = [*context.knowledge_bases]
        for source in topic.sources if topic else []:
            if source.kind.value == "knowledge_base":
                candidates.append(source.source_id)
            elif source.kind.value == "file" and source.metadata.get("kb_name"):
                candidates.append(str(source.metadata["kb_name"]))
        # A source row outlives the knowledge base it names, and so does a
        # study session left open across the deletion; only mount a reference
        # that still resolves, whichever side named it. Resolving config and
        # filesystem state is blocking, so the whole batch runs off the event
        # loop.
        refs = await asyncio.to_thread(
            lambda: [ref for ref in dict.fromkeys(candidates) if knowledge_base_ref_available(ref)]
        )
        context.knowledge_bases = refs
        with learning_source_access(refs):
            return await super().run(context, stream)


__all__ = ["MasteryLoopPipeline", "MasteryPromptAssembler"]
