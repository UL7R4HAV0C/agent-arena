from langchain_core.embeddings import Embeddings

from agentbase.rag.ingest import ingest_path
from agentbase.rag.retriever import retrieve


class FakeEmbeddings(Embeddings):
    """Deterministic, hash-based fake embeddings — same text always maps to the same vector."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[float((hash(t) + i) % 97) for i in range(8)] for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


def test_ingest_and_retrieve_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("CHROMA_PERSIST_DIR", str(tmp_path / "chroma"))
    import agentbase.config as config_module
    monkeypatch.setattr(config_module, "settings", config_module.Settings())
    import agentbase.rag.ingest as ingest_module
    monkeypatch.setattr(ingest_module, "settings", config_module.settings)

    doc = tmp_path / "note.txt"
    doc.write_text("Borrower Asha Rao lost her job and cannot pay this week.")

    embeddings = FakeEmbeddings()
    chunk_count = ingest_path(str(doc), "test_collection", embeddings=embeddings)

    assert chunk_count == 1

    results = retrieve("Asha Rao job loss", "test_collection", k=1, embeddings=embeddings)

    assert len(results) == 1
    assert "Asha Rao" in results[0]["text"]
    assert results[0]["metadata"]["source"] == str(doc)
