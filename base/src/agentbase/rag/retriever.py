from langchain_core.embeddings import Embeddings

from agentbase.rag.ingest import get_vectorstore


def retrieve(query: str, collection_name: str, k: int = 5, embeddings: Embeddings | None = None) -> list[dict]:
    """Return up to k chunks most relevant to `query` from a Chroma collection."""
    store = get_vectorstore(collection_name, embeddings)
    docs = store.similarity_search(query, k=k)
    return [{"text": d.page_content, "metadata": d.metadata} for d in docs]
