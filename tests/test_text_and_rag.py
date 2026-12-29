from ai_compliance_agent.rag.bm25 import BM25Index
from ai_compliance_agent.rag.chunking import chunk_text
from ai_compliance_agent.rag.corpus import get_knowledge_retriever, load_reference_clauses
from ai_compliance_agent.rag.embeddings import HashingEmbedder
from ai_compliance_agent.rag.retriever import HybridRetriever, IndexDoc, reciprocal_rank_fusion
from ai_compliance_agent.text_utils import locate_quote, split_sentences, stem, stem_set


def test_stemmer_lines_up_related_forms():
    assert stem("approval") == stem("approved") == stem("approves")
    assert stem("changes") == stem("change")
    assert stem("authorized") == stem("authorization")
    assert "rollback" in stem_set("a roll back plan")


def test_sentences_keep_exact_offsets_and_do_not_split_on_inner_dots():
    text = "Policy (Draft v0.3) applies. See CC8.1 now!\nMail a@b.example today"
    spans = split_sentences(text)
    assert all(text[s.start : s.end] == s.text for s in spans)
    assert spans[0].text == "Policy (Draft v0.3) applies."
    assert spans[1].text == "See CC8.1 now!"


def test_locate_quote_is_tolerant_to_whitespace_and_case_but_not_to_invention():
    document = "Intro. Changes must be approved\nby the CAB before release."
    assert locate_quote("changes must be approved by the CAB", document) == (7, 42)
    assert locate_quote("Changes are approved by the auditor", document) is None
    assert locate_quote("short", document) is None


def test_chunks_preserve_offsets_and_respect_size():
    text = "Heading line\n" + ("A sentence about change control. " * 80) + "\nLast line of the document."
    chunks = chunk_text(text, max_chars=300, overlap=60)
    assert len(chunks) > 3
    assert all(text[c.start : c.end] == c.text for c in chunks)
    assert max(len(c.text) for c in chunks) <= 300
    assert chunk_text("   ") == []


def test_bm25_prefers_documents_with_rare_query_terms():
    index = BM25Index(["rollback plan and testing", "access review for production", "vendor due diligence"])
    assert index.search("rollback testing", 2)[0][0] == 0
    assert index.search("nothing matches here zzz") == []


def test_rrf_rewards_agreement_between_rankers():
    scores = reciprocal_rank_fusion([["a", "b", "c"], ["b", "a", "d"]])
    assert scores["a"] == scores["b"] > scores["c"] > 0
    assert round(scores["a"], 6) == round(1 / 61 + 1 / 62, 6)


def test_hashing_embedder_is_deterministic_and_normalised():
    embedder = HashingEmbedder()
    first, second = embedder.embed(["change approval"]), embedder.embed(["change approval"])
    assert first == second
    assert abs(sum(v * v for v in first[0]) - 1.0) < 1e-9


def test_hybrid_retriever_reports_both_ranks_and_supports_modes():
    retriever = HybridRetriever(
        [IndexDoc("a", "change approval and rollback", {"kind": "x"}), IndexDoc("b", "vendor risk review", {"kind": "y"})]
    )
    hit = retriever.search("rollback approval", 1)[0]
    assert hit.id == "a" and hit.bm25_rank == 1 and hit.vector_rank == 1
    assert retriever.search("vendor", 2, kind="y")[0].id == "b"
    assert retriever.search("vendor", 1, mode="bm25")[0].vector_rank is not None
    retriever.close()


def test_knowledge_base_holds_catalog_and_clauses():
    retriever = get_knowledge_retriever()
    assert len(retriever) == 33 + len(load_reference_clauses())
    top = retriever.search("change approval testing rollback", 3, kind="control")
    assert top[0].id == "CC8.1"
    assert all(clause.control_ids for clause in load_reference_clauses())
