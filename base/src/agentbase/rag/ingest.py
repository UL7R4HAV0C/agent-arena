"""Chroma-backed RAG ingestion: chunk supported files and add them to a collection."""

from collections.abc import Callable
from pathlib import Path

from langchain_chroma import Chroma
from langchain_core.embeddings import Embeddings
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader

from agentbase.config import settings


def _load_pdf(path: Path) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)


# Suffix -> loader function returning the file's text content. Unsupported
# files are counted and reported by ingest_path rather than silently skipped.
LOADERS: dict[str, Callable[[Path], str]] = {
    ".txt": lambda p: p.read_text(encoding="utf-8"),
    ".md": lambda p: p.read_text(encoding="utf-8"),
    ".csv": lambda p: p.read_text(encoding="utf-8"),
    ".json": lambda p: p.read_text(encoding="utf-8"),
    ".pdf": _load_pdf,
}


def _default_embeddings() -> Embeddings:
    return GoogleGenerativeAIEmbeddings(model=settings.agent_embedding_model, google_api_key=settings.gemini_api_key)


def get_vectorstore(collection_name: str, embeddings: Embeddings | None = None) -> Chroma:
    Path(settings.chroma_persist_dir).mkdir(parents=True, exist_ok=True)
    return Chroma(
        collection_name=collection_name,
        embedding_function=embeddings or _default_embeddings(),
        persist_directory=settings.chroma_persist_dir,
    )


def ingest_path(path: str, collection_name: str, embeddings: Embeddings | None = None) -> int:
    """Chunk every supported file under `path` (or the file itself) and add it to a Chroma collection.

    Supported suffixes are the keys of LOADERS (.txt/.md/.csv/.json). Files under `path`
    with any other suffix are counted and reported, not silently ignored.
    Returns the number of chunks ingested.
    """
    p = Path(path)
    if p.is_file():
        files = [p] if p.suffix in LOADERS else []
        skipped_suffixes: list[str] = [] if p.suffix in LOADERS else [p.suffix]
    else:
        all_files = sorted(f for f in p.rglob("*") if f.is_file())
        files = [f for f in all_files if f.suffix in LOADERS]
        skipped_suffixes = [f.suffix for f in all_files if f.suffix not in LOADERS]

    if skipped_suffixes:
        print(f"Skipped {len(skipped_suffixes)} unsupported file(s): {sorted(set(skipped_suffixes))}")

    splitter = RecursiveCharacterTextSplitter(chunk_size=500, chunk_overlap=50)
    texts: list[str] = []
    metadatas: list[dict] = []
    for file in files:
        content = LOADERS[file.suffix](file)
        for chunk in splitter.split_text(content):
            texts.append(chunk)
            metadatas.append({"source": str(file)})

    if not texts:
        return 0

    store = get_vectorstore(collection_name, embeddings)
    store.add_texts(texts, metadatas=metadatas)
    return len(texts)
