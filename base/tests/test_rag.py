from langchain_core.embeddings import Embeddings

from agentbase.rag.ingest import get_vectorstore, ingest_path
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


def test_ingest_supports_csv_and_json_and_skips_unsupported(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CHROMA_PERSIST_DIR", str(tmp_path / "chroma"))
    import agentbase.config as config_module
    monkeypatch.setattr(config_module, "settings", config_module.Settings())
    import agentbase.rag.ingest as ingest_module
    monkeypatch.setattr(ingest_module, "settings", config_module.settings)

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "notes.csv").write_text("name,note\nAsha Rao,lost her job\n")
    (data_dir / "notes.json").write_text('{"borrower": "Asha Rao", "note": "cannot pay this week"}')
    (data_dir / "ignored.pdf").write_text("not really a pdf, just unsupported")

    embeddings = FakeEmbeddings()
    chunk_count = ingest_path(str(data_dir), "test_collection_csv_json", embeddings=embeddings)

    assert chunk_count == 2

    captured = capsys.readouterr()
    assert "Skipped 1 unsupported file(s)" in captured.out
    assert ".pdf" in captured.out


def test_ingest_path_on_single_unsupported_file_does_not_crash(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CHROMA_PERSIST_DIR", str(tmp_path / "chroma"))
    import agentbase.config as config_module
    monkeypatch.setattr(config_module, "settings", config_module.Settings())
    import agentbase.rag.ingest as ingest_module
    monkeypatch.setattr(ingest_module, "settings", config_module.settings)

    unsupported = tmp_path / "note.pdf"
    unsupported.write_text("not really a pdf, just unsupported")

    embeddings = FakeEmbeddings()
    chunk_count = ingest_path(str(unsupported), "test_collection_single_unsupported", embeddings=embeddings)

    assert chunk_count == 0

    captured = capsys.readouterr()
    assert "Skipped 1 unsupported file(s)" in captured.out
    assert ".pdf" in captured.out


def test_get_vectorstore_default_embeddings_construct_without_network(tmp_path, monkeypatch):
    """get_vectorstore(collection_name) with no explicit `embeddings` should build a real
    GoogleGenerativeAIEmbeddings without hitting the network — construction only validates
    that *some* API key string is present, it doesn't call out to Google. We can't test this
    with no key at all (the provider validates non-empty at construction time), so this uses
    a dummy key value and just confirms Chroma/embeddings wiring doesn't raise before any
    actual embedding call is made."""
    monkeypatch.setenv("CHROMA_PERSIST_DIR", str(tmp_path / "chroma"))
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-not-a-real-key")
    import agentbase.config as config_module
    monkeypatch.setattr(config_module, "settings", config_module.Settings())
    import agentbase.rag.ingest as ingest_module
    monkeypatch.setattr(ingest_module, "settings", config_module.settings)

    store = get_vectorstore("default_embeddings_test_collection")

    assert store is not None
