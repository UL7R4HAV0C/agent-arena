import io

from langchain_core.embeddings import Embeddings

from agentbase.rag.ingest import get_vectorstore, ingest_path
from agentbase.rag.retriever import retrieve


def _minimal_pdf_bytes(text: str) -> bytes:
    """Hand-build the smallest valid single-page PDF containing `text`, so tests
    can exercise real PDF text extraction without a reportlab/fpdf dependency."""
    stream = f"BT /F1 12 Tf 72 712 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> "
        b"/MediaBox [0 0 612 792] /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = [0]
    for i, body in enumerate(objs, start=1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref_offset = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n".encode())
    out.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF".encode())
    return out.getvalue()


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
    (data_dir / "ignored.docx").write_text("not a real docx, just unsupported")

    embeddings = FakeEmbeddings()
    chunk_count = ingest_path(str(data_dir), "test_collection_csv_json", embeddings=embeddings)

    assert chunk_count == 2

    captured = capsys.readouterr()
    assert "Skipped 1 unsupported file(s)" in captured.out
    assert ".docx" in captured.out


def test_ingest_path_on_single_unsupported_file_does_not_crash(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CHROMA_PERSIST_DIR", str(tmp_path / "chroma"))
    import agentbase.config as config_module
    monkeypatch.setattr(config_module, "settings", config_module.Settings())
    import agentbase.rag.ingest as ingest_module
    monkeypatch.setattr(ingest_module, "settings", config_module.settings)

    unsupported = tmp_path / "note.docx"
    unsupported.write_text("not a real docx, just unsupported")

    embeddings = FakeEmbeddings()
    chunk_count = ingest_path(str(unsupported), "test_collection_single_unsupported", embeddings=embeddings)

    assert chunk_count == 0

    captured = capsys.readouterr()
    assert "Skipped 1 unsupported file(s)" in captured.out
    assert ".docx" in captured.out


def test_ingest_supports_pdf(tmp_path, monkeypatch):
    monkeypatch.setenv("CHROMA_PERSIST_DIR", str(tmp_path / "chroma"))
    import agentbase.config as config_module
    monkeypatch.setattr(config_module, "settings", config_module.Settings())
    import agentbase.rag.ingest as ingest_module
    monkeypatch.setattr(ingest_module, "settings", config_module.settings)

    doc = tmp_path / "note.pdf"
    doc.write_bytes(_minimal_pdf_bytes("Borrower Asha Rao lost her job and cannot pay this week."))

    embeddings = FakeEmbeddings()
    chunk_count = ingest_path(str(doc), "test_collection_pdf", embeddings=embeddings)

    assert chunk_count == 1

    results = retrieve("Asha Rao job loss", "test_collection_pdf", k=1, embeddings=embeddings)

    assert len(results) == 1
    assert "Asha Rao" in results[0]["text"]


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
