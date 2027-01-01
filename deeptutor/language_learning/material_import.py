"""Adapters for optional document sources used as language materials."""

from pathlib import PurePosixPath

from deeptutor.modules.catalog import require_module

from .models import MATERIAL_TEXT_LIMIT, CoWriterMaterialInput, Material, MaterialInput
from .storage import LanguageLearningStore, RecordNotFound

DOCX_UPLOAD_LIMIT = 20 * 1024 * 1024


class MaterialImportError(ValueError):
    pass


def _material_input(title: str, text: str, language: str | None) -> MaterialInput:
    text = text.strip()
    if not text:
        raise MaterialImportError("The document has no text to import.")
    if len(text) > MATERIAL_TEXT_LIMIT:
        raise MaterialImportError(
            f"Writing materials support up to {MATERIAL_TEXT_LIMIT:,} characters. "
            "Copy the passage you need and use Paste material."
        )
    return MaterialInput(title=title, text=text, language=language)


def import_cowriter(store: LanguageLearningStore, data: CoWriterMaterialInput) -> Material:
    require_module("co-writer")
    from deeptutor.co_writer.storage import get_co_writer_storage

    document = get_co_writer_storage().load_document(data.document_id)
    if document is None:
        raise RecordNotFound
    material = _material_input(
        document.title.strip()[:200] or "Untitled", document.content, data.language
    )
    return store.create_material(material, source_kind="cowriter", source_ref=document.id)


def import_docx(
    store: LanguageLearningStore, filename: str, data: bytes, language: str | None
) -> Material:
    require_module("co-writer")
    from deeptutor.co_writer.docx_converter import DocxConversionError, docx_to_markdown

    name = PurePosixPath(filename.replace("\\", "/")).name
    path = PurePosixPath(name)
    if path.suffix.lower() != ".docx":
        raise MaterialImportError("Only .docx files can be imported.")
    try:
        text = docx_to_markdown(data, name)
    except DocxConversionError as exc:
        raise MaterialImportError(str(exc)) from exc
    material = _material_input(path.stem.strip()[:200] or "Untitled", text, language)
    return store.create_material(material, source_kind="docx")
