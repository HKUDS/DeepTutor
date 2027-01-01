"""Localized display metadata for built-in tools and capabilities."""

from __future__ import annotations

_CAPABILITY_DESCRIPTIONS: dict[str, dict[str, str]] = {
    "chat": {
        "en": "Default agentic chat with tools, retrieval, memory, and attachments.",
        "zh": "默认智能聊天，支持工具、检索、记忆和附件。",
        "es": "Chat inteligente predeterminado con herramientas, recuperación, memoria y adjuntos.",
    },
    "deep_solve": {
        "en": "Multi-step problem solving with planning, reasoning, and final writing.",
        "zh": "多步骤解题，包含规划、推理和最终作答。",
        "es": (
            "Resolución de problemas en varios pasos: planificación, razonamiento y "
            "respuesta final."
        ),
    },
    "deep_question": {
        "en": "Generate high-quality questions from templates, sources, or learning goals.",
        "zh": "基于模板、资料或学习目标生成高质量题目。",
        "es": (
            "Genera preguntas de calidad a partir de plantillas, fuentes u objetivos de "
            "aprendizaje."
        ),
    },
    "deep_research": {
        "en": "Iterative deep research that decomposes a topic and writes a report.",
        "zh": "迭代式深度研究，分解主题并生成研究报告。",
        "es": "Investigación profunda iterativa que descompone un tema y redacta un informe.",
    },
    "math_animator": {
        "en": "Generate math animations or storyboard images with Manim.",
        "zh": "使用 Manim 生成数学动画或分镜图。",
        "es": "Genera animaciones matemáticas o guiones gráficos con Manim.",
    },
    "video_lesson": {
        "en": "Generate an animated video lesson (Remotion) that plays in the browser.",
        "zh": "生成可在浏览器中播放的讲解动画视频（Remotion）。",
        "es": "Genera una lección en vídeo animada (Remotion) que se reproduce en el navegador.",
    },
    "mastery_path": {
        "en": "Structured mastery-based learning with spaced repetition.",
        "zh": "结构化掌握式学习，结合间隔复习。",
        "es": "Aprendizaje estructurado por dominio con repetición espaciada.",
    },
    "visualize": {
        "en": "Create visual explanations such as SVG, charts, Mermaid, HTML, or Manim.",
        "zh": "生成 SVG、图表、Mermaid、HTML 或 Manim 等可视化讲解。",
        "es": "Crea explicaciones visuales en SVG, gráficos, Mermaid, HTML o Manim.",
    },
    "immersive_reading": {
        "en": "Read a document with the assistant, cited page by page.",
        "zh": "与助手一起阅读文档，逐页标明出处。",
        "es": "Lee un documento con el asistente, con citas página a página.",
    },
}

_TOOL_DESCRIPTIONS: dict[str, dict[str, str]] = {
    "brainstorm": {
        "en": "Explore ideas broadly and organize them with rationale.",
        "zh": "广泛发散想法，并按理由组织结果。",
        "es": "Explora ideas con amplitud y organízalas con su justificación.",
    },
    "exec": {
        "en": "Run source code or shell scripts inside an isolated workspace.",
        "zh": "在隔离工作区中运行源码或 shell 脚本。",
        "es": "Ejecuta código fuente o scripts de terminal en un espacio de trabajo aislado.",
    },
    "kb_files": {
        "en": "List the documents a knowledge base holds, with the total count.",
        "zh": "列出知识库中的文档清单与总数。",
        "es": "Enumera los documentos de una base de conocimiento y su número total.",
    },
    "paper_search": {
        "en": "Search arXiv preprints and return paper metadata.",
        "zh": "搜索 arXiv 预印本并返回论文元数据。",
        "es": "Busca prepublicaciones en arXiv y devuelve sus metadatos.",
    },
    "zotero_search": {
        "en": "Search a user-supplied Zotero library for references.",
        "zh": "搜索用户提供的 Zotero 文献库。",
        "es": "Busca referencias en una biblioteca de Zotero proporcionada por el usuario.",
    },
    "reason": {
        "en": "Use a dedicated reasoning model call for hard reasoning tasks.",
        "zh": "调用专门的推理模型处理高难度推理任务。",
        "es": "Usa un modelo de razonamiento específico para tareas complejas.",
    },
    "web_search": {
        "en": "Search the web and return sourced results.",
        "zh": "联网搜索并返回带来源的结果。",
        "es": "Busca en la web y devuelve resultados con sus fuentes.",
    },
    "imagegen": {
        "en": "Generate images from a text prompt with the configured model.",
        "zh": "用已配置的模型，根据文字描述生成图片。",
        "es": "Genera imágenes a partir de una descripción con el modelo configurado.",
    },
    "videogen": {
        "en": "Generate short videos from a text prompt with the configured model.",
        "zh": "用已配置的模型，根据文字描述生成短视频。",
        "es": "Genera vídeos cortos a partir de una descripción con el modelo configurado.",
    },
}


def capability_description_i18n(name: str, fallback: str = "") -> dict[str, str]:
    values = _CAPABILITY_DESCRIPTIONS.get(name)
    if values:
        return dict(values)
    return {"en": fallback, "zh": fallback, "es": fallback}


def tool_description_i18n(name: str, fallback: str = "") -> dict[str, str]:
    values = _TOOL_DESCRIPTIONS.get(name)
    if values:
        return dict(values)
    return {"en": fallback, "zh": fallback, "es": fallback}


def localized_description(values: dict[str, str], language: str) -> str:
    lang = (language or "en").lower().replace("_", "-").split("-", 1)[0]
    return values.get(lang) or values.get("en") or values.get("zh") or ""


__all__ = [
    "capability_description_i18n",
    "localized_description",
    "tool_description_i18n",
]
