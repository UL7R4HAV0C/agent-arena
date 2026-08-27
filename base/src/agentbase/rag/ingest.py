from pathlib import Path

from langchain_chroma import Chroma
from langchain_core.embeddings import Embeddings
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter

from agentbase.config import settings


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
    """Chunk every .txt/.md file under `path` (or the file itself) and add it to a Chroma collection.

    Returns the number of chunks ingested.
    """
    p = Path(path)
    files = [p] if p.is_file() else sorted(f for f in p.rglob("*") if f.is_file() and f.suffix in {".txt", ".md"})

    splitter = RecursiveCharacterTextSplitter(chunk_size=500, chunk_overlap=50)
    texts: list[str] = []
    metadatas: list[dict] = []
    for file in files:
        content = file.read_text(encoding="utf-8")
        for chunk in splitter.split_text(content):
            texts.append(chunk)
            metadatas.append({"source": str(file)})

    if not texts:
        return 0

    store = get_vectorstore(collection_name, embeddings)
    store.add_texts(texts, metadatas=metadatas)
    return len(texts)
