"""Document loading for the LlamaIndex RAG pipeline.

Parser-backed files (PDF / Office / e-book) are converted through the shared
document-parse bridge (``deeptutor/services/parsing``), so the engine the user
picked in Settings → Document Parsing (text-only, MinerU, Docling, markitdown,
PyMuPDF4LLM) owns extraction. This is the same seam LightRAG and GraphRAG use;
routing LlamaIndex through it too means the parse-engine choice is honored by
every local retrieval engine, and image-capable engines' extracted images flow
into the multimodal ``ImageNode`` path below.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
import logging
import mimetypes
from pathlib import Path
from typing import Any, Callable, Iterable

from llama_index.core import Document
from llama_index.core.schema import ImageNode

from deeptutor.services.config.runtime_settings import (
    DOCUMENT_PARSING_ENGINE_LITEPARSE,
    DOCUMENT_PARSING_ENGINE_TEXT_ONLY,
)
from deeptutor.services.embedding import get_embedding_client
from deeptutor.services.llm.image_caption_batch import ImageCaptionBatcher
from deeptutor.services.llm.image_caption_cache import complete_image_caption
from deeptutor.services.llm.image_description import get_image_description_client
from deeptutor.services.rag.source_pages import SourcePageError, raw_document_key
from deeptutor.services.rag.visual_assets import (
    VisualAssetCandidate,
    collect_markdown_visuals,
    collect_visual_assets,
)
from deeptutor.utils.document_validator import DocumentValidator
from deeptutor.utils.file_types import FileTypeRouter

from .config import image_description_batch_size, image_description_limits

IMAGE_DESCRIPTION_SYSTEM_PROMPT = (
    "You describe images for a retrieval-augmented knowledge base. "
    "Be factual, concise, and include any visible text, labels, diagrams, "
    "tables, logos, or important visual relationships. Do not invent details."
)

IMAGE_DESCRIPTION_PROMPT = (
    "Describe this image so that a text-only answer generator can understand "
    "and cite it later. Include visible text/OCR if present, the main subject, "
    "and any educational or technical meaning. Keep the answer under 180 words."
)

# LiteParse is the only automatic fallback candidate: it performs local OCR,
# has no model download, and can run without changing the user's global parser.
_PDF_OCR_FALLBACK_ENGINE = DOCUMENT_PARSING_ENGINE_LITEPARSE

# Figure metadata that stays on the node for citations and pixel delivery but is
# kept out of the embedded/LLM text. The caption is already in the document
# text, and the splitter subtracts metadata tokens from every chunk, so a long
# caption plus ids and paths could exceed the chunk size and fail indexing.
_VISUAL_METADATA_EXCLUDED_FROM_TEXT = (
    "file_path",
    "visual_asset_id",
    "source_document_id",
    "bbox",
    "caption",
    "source_locator",
)


@dataclass(frozen=True)
class _ImageSource:
    """An image to embed as an ``ImageNode``, plus the document it came from.

    ``path`` is the image file on disk (what gets embedded and served).
    ``origin`` is the document it belongs to: the image itself for a standalone
    image file, or the source PDF/e-book for an image extracted during parsing —
    so retrieval cites the source document rather than an opaque cache asset.
    """

    path: Path
    origin: Path
    visual: VisualAssetCandidate | None = None


class LlamaIndexDocumentLoader:
    """Convert source files into LlamaIndex ``Document`` / ``ImageNode`` objects."""

    def __init__(self, logger=None, image_concurrency: int = 6) -> None:
        self.logger = logger or logging.getLogger(__name__)
        self.image_concurrency = max(1, int(image_concurrency))
        self._pdf_documents: dict[str, list[Any]] = {}
        self._failed_parses: set[str] = set()

    async def load(
        self,
        file_paths: Iterable[str],
        image_progress_callback: Callable[[int, int], None] | None = None,
        *,
        kb_dir: Path | None = None,
        visual_candidates: list[VisualAssetCandidate] | None = None,
    ) -> list[Any]:
        documents: list[Any] = []
        image_sources: list[_ImageSource] = []
        classification = FileTypeRouter.classify_files(list(file_paths))

        for file_path_str in classification.parser_files:
            file_path = Path(file_path_str)
            self.logger.info(f"Parsing document: {file_path.name}")
            # MinerU cloud parsing blocks end to end (upload + 300s polling +
            # archive download) on a synchronous httpx.Client — running it on
            # the event loop stalls every other request for the whole PDF
            # (same class of bug as upstream #761/#777). Hand it to a thread.
            try:
                text, extracted_images, parse_engine = await asyncio.to_thread(
                    self._parse_document, file_path, kb_dir=kb_dir
                )
                primary_failed = str(file_path) in self._failed_parses
                self._failed_parses.discard(str(file_path))
                scanned_pdf_needs_ocr = (
                    not primary_failed
                    and file_path.suffix.lower() == ".pdf"
                    and not text.strip()
                    and parse_engine != _PDF_OCR_FALLBACK_ENGINE
                )
                if scanned_pdf_needs_ocr:
                    fallback = await asyncio.to_thread(
                        self._parse_document,
                        file_path,
                        None,
                        _PDF_OCR_FALLBACK_ENGINE,
                        kb_dir=kb_dir,
                        ocr_fallback=True,
                    )
                    if fallback[0].strip() or fallback[1]:
                        text, extracted_images, parse_engine = fallback
                        scanned_pdf_needs_ocr = False
                    else:
                        self._log_scanned_pdf_without_ocr(
                            file_path,
                            parse_engine,
                            len(extracted_images),
                        )
            except SourcePageError as exc:
                # Parsing can succeed while the original PDF is unreadable.
                # Keep that document's failure isolated and visible (#1982).
                from deeptutor.knowledge.indexing_run import current_run

                self._pdf_documents.pop(str(file_path), None)
                self.logger.warning("Skipped %s: %s", file_path.name, exc)
                if run := current_run():
                    run.document(file_path, "failed", reason="invalid_source", detail=str(exc))
                continue
            if not scanned_pdf_needs_ocr:
                page_documents = self._pdf_documents.pop(str(file_path), [])
                if page_documents:
                    documents.extend(page_documents)
                else:
                    self._append_if_nonempty(
                        documents,
                        file_path,
                        text,
                        parse_engine=parse_engine,
                        extracted_image_count=len(extracted_images),
                    )
                image_sources.extend(extracted_images)
                self._append_visual_documents(documents, extracted_images, visual_candidates)

        for file_path_str in classification.text_files:
            file_path = Path(file_path_str)
            self.logger.info(f"Parsing text: {file_path.name}")
            text = await FileTypeRouter.read_text_file(str(file_path))
            self._append_if_nonempty(documents, file_path, text)
            if kb_dir is not None and file_path.suffix.lower() in {".md", ".markdown"}:
                visuals = await asyncio.to_thread(collect_markdown_visuals, text, file_path, kb_dir)
                images = [_ImageSource(path=v.path, origin=file_path, visual=v) for v in visuals]
                image_sources.extend(images)
                self._append_visual_documents(documents, images, visual_candidates)

        for file_path_str in classification.image_files:
            path = Path(file_path_str)
            from deeptutor.services.parsing import get_parse_service

            parse_service = get_parse_service()
            supports = getattr(parse_service, "supports", lambda _path, **_kw: False)
            kb_engine = self._kb_parse_engine()
            if supports(path, **({"engine": kb_engine} if kb_engine else {})):
                self.logger.info(f"Parsing image with active document parser: {path.name}")
                text, extracted_images, parse_engine = await asyncio.to_thread(
                    self._parse_document, path, parse_service, kb_dir=kb_dir
                )
                if text.strip() or extracted_images:
                    self._append_if_nonempty(
                        documents,
                        path,
                        text,
                        parse_engine=parse_engine,
                        extracted_image_count=len(extracted_images),
                    )
                    image_sources.extend(extracted_images)
                    self._append_visual_documents(documents, extracted_images, visual_candidates)
                else:
                    # Preserve the pre-parser behavior when an image-capable
                    # engine fails or yields no usable IR.
                    image_sources.append(_ImageSource(path=path, origin=path))
            else:
                image_sources.append(_ImageSource(path=path, origin=path))

        legacy_image_sources = [source for source in image_sources if source.visual is None]
        if legacy_image_sources:
            documents.extend(
                await self._load_image_nodes(
                    legacy_image_sources, image_progress_callback=image_progress_callback
                )
            )

        for file_path_str in classification.unsupported:
            self.logger.warning(f"Skipped unsupported file: {Path(file_path_str).name}")

        from deeptutor.knowledge.indexing_run import current_run

        paths = {doc.metadata["file_path"] for doc in documents}
        if kb_dir is not None:
            raw = (kb_dir / "raw").resolve()
            keys = {path: raw_document_key(Path(path), raw) for path in paths}
            for doc in documents:
                key = keys[doc.metadata["file_path"]]
                if key and "document_key" not in doc.metadata:
                    doc.metadata["document_key"] = key
                    doc.excluded_embed_metadata_keys.append("document_key")
                    doc.excluded_llm_metadata_keys.append("document_key")

        if run := current_run():
            accepted = {str(Path(path).resolve()) for path in paths}
            embedding, unusable = [], []
            for name in (
                classification.parser_files + classification.text_files + classification.image_files
            ):
                source = Path(name)
                if str(source.resolve()) in accepted:
                    embedding.append(source)
                elif (
                    run.data["documents"].get(run.source_key(source), {}).get("status") != "failed"
                ):
                    unusable.append(source)
            # One journal rewrite per status instead of one per source (#3046).
            run.documents(embedding, "embedding")
            run.documents(
                unusable,
                "failed",
                reason="invalid_output",
                detail="No usable document content.",
            )
        return documents

    @staticmethod
    def _kb_parse_engine() -> str | None:
        from .indexing_params import active_params

        params = active_params()
        return params.parse_engine if params is not None else None

    def _parse_document(
        self,
        file_path: Path,
        parse_service=None,  # noqa: ANN001
        engine: str | None = None,
        *,
        kb_dir: Path | None = None,
        ocr_fallback: bool = False,
    ) -> tuple[str, list[_ImageSource], str]:
        """Parse a document through the shared, engine-pluggable parse layer.

        Returns ``(text, extracted_images, engine)``. A parse failure (engine
        unavailable, unsupported format for the active engine, or models not
        ready) is logged and the file is skipped — matching the sibling
        LightRAG/GraphRAG pipelines — rather than aborting the whole batch.
        """
        from deeptutor.services.parsing import ParserError, get_parse_service

        requested_engine = engine if engine is not None else self._kb_parse_engine()
        try:
            parsed = (parse_service or get_parse_service()).parse(
                file_path, engine=requested_engine
            )
        except ParserError as exc:
            if ocr_fallback:
                self.logger.warning(
                    "Automatic OCR fallback failed for %s with the %s engine: %s",
                    file_path.name,
                    requested_engine,
                    exc,
                )
            elif requested_engine:
                self._failed_parses.add(str(file_path))
                self.logger.warning(
                    "Skipped %s: the '%s' document-parsing engine could not handle it (%s). "
                    "Install/configure it in Settings → Document Parsing or switch this KB's parser.",
                    file_path.name,
                    requested_engine,
                    exc,
                )
            else:
                self._failed_parses.add(str(file_path))
                self.logger.warning(
                    f"Skipped {file_path.name}: the active document-parsing engine could "
                    f"not handle it ({exc}). Change the engine in Settings → Document Parsing."
                )
            return "", [], ""

        text = parsed.markdown.strip() or self._text_from_blocks(parsed.blocks)
        if kb_dir is not None and file_path.suffix.lower() == ".pdf":
            import pymupdf

            from deeptutor.services.rag.source_pages import build_pdf_documents

            try:
                pages = build_pdf_documents(file_path, parsed, kb_dir)
            except (pymupdf.FileDataError, OSError) as exc:
                raise SourcePageError(f"Cannot read PDF page evidence: {exc}") from exc
            # Text-only extraction emits page headers and image markers even for
            # scans. Use the physical pages to decide whether to try local OCR.
            if (
                parsed.engine == DOCUMENT_PARSING_ENGINE_TEXT_ONLY
                and pages
                and all(page.metadata.get("page_status") == "needs_ocr" for page in pages)
            ):
                text = ""
            else:
                self._pdf_documents[str(file_path)] = pages
        images = self._collect_asset_images(parsed.asset_dir, origin=file_path)
        if kb_dir is not None:
            from deeptutor.services.rag.visual_coverage import record_coverage

            candidates = collect_visual_assets(parsed, file_path, kb_dir)
            record_coverage(parsed, file_path, kb_dir, candidates)
            by_path = {candidate.path.resolve(): candidate for candidate in candidates}
            images = [
                _ImageSource(
                    path=image.path, origin=image.origin, visual=by_path[image.path.resolve()]
                )
                for image in images
                if image.path.resolve() in by_path
            ]
        return text, images, str(parsed.engine or "")

    @staticmethod
    def _append_visual_documents(
        documents: list[Any],
        images: list[_ImageSource],
        candidates: list[VisualAssetCandidate] | None,
    ) -> None:
        for image in images:
            if image.visual is None:
                continue
            record = image.visual.record
            if candidates is not None:
                candidates.append(image.visual)
            caption = record["caption"] or "Source figure"
            context = record["context"]
            text = f"[Source visual] {image.origin.name}: {caption}"
            if context:
                text += f"\nContext: {context}"
            if record.get("table_html"):
                text += f"\nStructured table: {record['table_html']}"
            if record.get("section"):
                text += f"\nSection: {record['section']}"
            documents.append(
                Document(
                    text=text,
                    metadata={
                        "file_name": image.origin.name,
                        "file_path": str(image.origin),
                        "content_type": "source_visual",
                        "visual_asset_id": record["asset_id"],
                        "source_document_id": record["source_document_id"],
                        "page": record["page_number"] or "",
                        "bbox": record["bbox"],
                        "caption": record["caption"],
                        "source_locator": record["source_locator"],
                    },
                    excluded_embed_metadata_keys=list(_VISUAL_METADATA_EXCLUDED_FROM_TEXT),
                    excluded_llm_metadata_keys=list(_VISUAL_METADATA_EXCLUDED_FROM_TEXT),
                )
            )

    def _log_scanned_pdf_without_ocr(
        self,
        file_path: Path,
        parse_engine: str,
        extracted_image_count: int,
    ) -> None:
        engine_label = parse_engine or "the active parser"
        self.logger.warning(
            "Skipped scanned PDF: %s. The %s engine extracted %d image(s) but no text, "
            "and no usable local OCR fallback was available. Install LiteParse under "
            "Settings, Document Parsing, or switch to an OCR-capable engine with OCR enabled.",
            file_path.name,
            engine_label,
            extracted_image_count,
        )

    @staticmethod
    def _text_from_blocks(blocks: list[dict] | None) -> str:
        """Fall back to concatenating block text when an engine emits no markdown."""
        if not blocks:
            return ""
        parts = [
            str(block.get("text") or block.get("content") or "").strip()
            for block in blocks
            if isinstance(block, dict)
        ]
        return "\n\n".join(part for part in parts if part)

    def _collect_asset_images(self, asset_dir: Path | None, *, origin: Path) -> list[_ImageSource]:
        """Gather images the parse engine extracted into ``asset_dir``.

        Engines that don't extract images (text-only, markitdown) leave
        ``asset_dir`` empty, so this returns nothing and the document is indexed
        as text alone.
        """
        if not asset_dir or not Path(asset_dir).is_dir():
            return []
        images = [
            _ImageSource(path=child, origin=origin)
            for child in sorted(Path(asset_dir).iterdir())
            if child.is_file() and child.suffix.lower() in FileTypeRouter.IMAGE_EXTENSIONS
        ]
        if images:
            self.logger.info(
                f"Extracted {len(images)} image(s) from {origin.name} for multimodal indexing"
            )
        return images

    async def _load_image_nodes(
        self,
        sources: list[_ImageSource],
        *,
        image_progress_callback: Callable[[int, int], None] | None = None,
    ) -> list[ImageNode]:
        try:
            embedding_client = get_embedding_client()
        except Exception as exc:
            self._log_skipped_images(sources, f"embedding client is unavailable ({exc})")
            return []
        if not embedding_client.supports_multimodal_contents():
            self._log_skipped_images(
                sources,
                "embedding provider/model does not support multimodal contents "
                f"(binding={embedding_client.config.binding}, "
                f"model={embedding_client.config.model})",
            )
            return []

        # Resolve the LLM only after the embedding prerequisite passes. This
        # keeps text-only embedding setups independent of LLM configuration and
        # reuses one client for the whole image batch.
        try:
            llm_client = get_image_description_client()
        except Exception as exc:
            self._log_skipped_images(sources, f"LLM client is unavailable ({exc})")
            return []
        if not llm_client.supports_multimodal_images():
            self._log_skipped_images(
                sources,
                "LLM provider/model does not support multimodal image input "
                f"(binding={llm_client.config.binding}, model={llm_client.config.model})",
            )
            return []

        embedded: list[_ImageSource] = []
        descriptions: list[str] = []
        contents: list[dict[str, str]] = []
        completed = 0
        total = len(sources)
        concurrency, timeout_seconds = image_description_limits()
        semaphore = asyncio.Semaphore(concurrency)

        async def _describe_one(
            source: _ImageSource,
        ) -> tuple[_ImageSource, str, dict[str, str]] | None:
            nonlocal completed
            result: tuple[_ImageSource, str, dict[str, str]] | None = None
            try:
                try:
                    async with semaphore:
                        image_payload = self._load_image_payload(source.path)
                        description = await asyncio.wait_for(
                            self._describe_image(
                                llm_client,
                                source.path,
                                image_payload["base64"],
                                image_payload["mimetype"],
                            ),
                            timeout=timeout_seconds,
                        )
                except asyncio.TimeoutError:
                    self.logger.error(
                        "Image description timed out after %ss: %s",
                        timeout_seconds,
                        source.path.name,
                    )
                except OSError as exc:
                    self.logger.error(f"Failed to read image {source.path.name}: {exc}")
                except Exception as exc:
                    self.logger.error(
                        "Failed to describe image %s with configured multimodal LLM "
                        "(binding=%s, model=%s): %s",
                        source.path.name,
                        llm_client.config.binding,
                        llm_client.config.model,
                        exc,
                    )
                else:
                    if not description:
                        self.logger.warning(
                            "Skipped image because the configured multimodal LLM "
                            f"returned no description: {source.path.name}"
                        )
                    else:
                        result = (
                            source,
                            description,
                            {"image": image_payload["data_uri"]},
                        )
            finally:
                completed += 1
                if image_progress_callback:
                    try:
                        image_progress_callback(completed, total)
                    except Exception as exc:
                        self.logger.warning(
                            "Image progress callback failed (completed=%s, total=%s): %s",
                            completed,
                            total,
                            exc,
                        )
            return result

        # gather preserves input order, so embedded/descriptions/contents stay
        # aligned regardless of completion order.
        batch_size = image_description_batch_size()
        if batch_size == 1:
            results = await asyncio.gather(*(_describe_one(source) for source in sources))
        else:
            batcher = ImageCaptionBatcher(
                llm_client,
                prompt=IMAGE_DESCRIPTION_PROMPT,
                system_prompt=IMAGE_DESCRIPTION_SYSTEM_PROMPT,
            )

            async def _describe_group(group: list[_ImageSource]):
                nonlocal completed
                prepared = []
                try:
                    async with semaphore:
                        if batcher.halted:
                            return []
                        for source in group:
                            try:
                                payload = await asyncio.to_thread(
                                    self._load_image_payload, source.path
                                )
                            except OSError:
                                self.logger.warning(
                                    "Failed to read caption image: %s", source.path.name
                                )
                                continue
                            prepared.append((source, {**payload, "filename": source.path.name}))
                        descriptions = await asyncio.wait_for(
                            batcher.describe([payload for _, payload in prepared]),
                            timeout=timeout_seconds,
                        )
                        return [
                            (source, caption, {"image": payload["data_uri"]})
                            for (source, payload), caption in zip(prepared, descriptions)
                            if caption
                        ]
                except asyncio.TimeoutError:
                    self.logger.warning(
                        "Image caption batch exceeded its %ss deadline", timeout_seconds
                    )
                    return []
                except Exception as exc:  # noqa: BLE001 - captions are best-effort
                    # Every other image failure here skips and logs; a raising
                    # group must not abort the whole document ingest.
                    self.logger.warning(
                        "Image caption group failed (%s: %s); skipping %s image(s)",
                        type(exc).__name__,
                        exc,
                        len(group),
                    )
                    return []
                finally:
                    for _ in group:
                        completed += 1
                        if image_progress_callback:
                            try:
                                image_progress_callback(completed, total)
                            except Exception:
                                pass

            groups = await asyncio.gather(
                *(
                    _describe_group(sources[start : start + batch_size])
                    for start in range(0, len(sources), batch_size)
                )
            )
            results = [result for group in groups for result in group]
        for result in results:
            if result is None:
                continue
            embedded.append(result[0])
            descriptions.append(result[1])
            contents.append(result[2])

        if not contents:
            return []

        try:
            embeddings = await embedding_client.embed_contents(contents)
        except Exception as exc:
            self.logger.error(
                "Failed to embed image contents with configured multimodal embedding "
                "provider/model (binding=%s, model=%s): %s",
                embedding_client.config.binding,
                embedding_client.config.model,
                exc,
            )
            return []
        nodes: list[ImageNode] = []
        for source, description, embedding in zip(embedded, descriptions, embeddings):
            mimetype = mimetypes.guess_type(source.path.name)[0] or "application/octet-stream"
            nodes.append(
                ImageNode(
                    text=f"[Image] {source.origin.name}\n\n{description}",
                    image_path=str(source.path),
                    image_mimetype=mimetype,
                    metadata={
                        "file_name": source.origin.name,
                        "file_path": str(source.origin),
                        "content_type": "image",
                        "image_description": description,
                    },
                    embedding=embedding,
                )
            )
            self.logger.info(f"Loaded image: {source.path.name} ({len(embedding)}D vector)")
        return nodes

    def _log_skipped_images(self, sources: list[_ImageSource], reason: str) -> None:
        for source in sources:
            self.logger.warning(
                "Skipped image because image indexing requires both multimodal "
                f"embedding and multimodal LLM support; {reason}: {source.path.name}"
            )

    async def _describe_image(
        self, llm_client: Any, file_path: Path, image_base64: str, mimetype: str
    ) -> str:
        response = await complete_image_caption(
            llm_client,
            IMAGE_DESCRIPTION_PROMPT,
            system_prompt=IMAGE_DESCRIPTION_SYSTEM_PROMPT,
            image_data=image_base64,
            image_mime_type=mimetype,
            image_filename=file_path.name,
        )
        return response.strip()

    def _load_image_payload(self, file_path: Path) -> dict[str, str]:
        size = file_path.stat().st_size
        if size > DocumentValidator.MAX_FILE_SIZE:
            raise OSError(
                f"image file too large: {size} bytes; "
                f"maximum allowed: {DocumentValidator.MAX_FILE_SIZE} bytes"
            )
        mimetype = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        encoded = base64.b64encode(file_path.read_bytes()).decode("ascii")
        return {
            "base64": encoded,
            "data_uri": f"data:{mimetype};base64,{encoded}",
            "mimetype": mimetype,
        }

    def _append_if_nonempty(
        self,
        documents: list[Any],
        file_path: Path,
        text: str,
        *,
        parse_engine: str = "",
        extracted_image_count: int = 0,
    ) -> None:
        if text.strip():
            documents.append(
                Document(
                    text=text,
                    metadata={
                        "file_name": file_path.name,
                        "file_path": str(file_path),
                    },
                )
            )
            self.logger.info(f"Loaded: {file_path.name} ({len(text)} chars)")
        else:
            if file_path.suffix.lower() == ".pdf" and extracted_image_count:
                engine_label = parse_engine or "the active parser"
                self.logger.warning(
                    "Skipped empty document: %s. The %s engine extracted %d image(s) "
                    "but no text. This is usually a scanned PDF; use an OCR-capable "
                    "parsing engine such as MinerU or Docling with OCR enabled. "
                    "Change the engine in Settings, Document Parsing.",
                    file_path.name,
                    engine_label,
                    extracted_image_count,
                )
            else:
                self.logger.warning(f"Skipped empty document: {file_path.name}")
