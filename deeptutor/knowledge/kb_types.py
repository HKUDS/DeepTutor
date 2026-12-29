"""Compatibility exports for the shared knowledge-base entry discriminators."""

from deeptutor.core.kb_types import (
    CONNECTED_KB_TYPES,
    IMA_KB_TYPE,
    KIWIX_KB_TYPE,
    LIGHTRAG_SERVER_KB_TYPE,
    LINKED_KB_TYPE,
    MARGINNOTE4_KB_TYPE,
    MCP_KB_TYPE,
    NON_RETRIEVABLE_KB_TYPES,
    OBSIDIAN_KB_TYPE,
    SUBAGENT_KB_TYPE,
    WEKNORA_KB_TYPE,
    external_root_of,
    is_connected_kb,
    normalize_mcp_mount,
    supports_local_raw_files,
    supports_rag_retrieval,
)

__all__ = [
    "OBSIDIAN_KB_TYPE",
    "LINKED_KB_TYPE",
    "SUBAGENT_KB_TYPE",
    "LIGHTRAG_SERVER_KB_TYPE",
    "IMA_KB_TYPE",
    "WEKNORA_KB_TYPE",
    "MARGINNOTE4_KB_TYPE",
    "KIWIX_KB_TYPE",
    "MCP_KB_TYPE",
    "CONNECTED_KB_TYPES",
    "NON_RETRIEVABLE_KB_TYPES",
    "normalize_mcp_mount",
    "is_connected_kb",
    "supports_local_raw_files",
    "supports_rag_retrieval",
    "external_root_of",
]
